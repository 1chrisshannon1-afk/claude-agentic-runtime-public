# Operator surface helper (`scripts/operator_surface.py`)

*Reference for the one script that reads and writes a repo's operator surface when that surface is a
labelled set of GitHub issues (`operator_input.kind == "github_issues"`). The script's module
docstring is the short form; this page is the mechanics, the contracts and the measured costs.*

## What it is for

A repo's manifest (`.claude/oversight/manifest.json`) names where the operator's questions, approvals
and tasks live. Two kinds read a file (`decisions_json`, `decisions_markdown`) and every skill that
needs them carries an inline card reader. The third kind, `github_issues`, is the set of issues
carrying one label (for example `board: operator`). This helper is the single implementation of
"find, create, update, resolve and search" for that kind, so `lane-start`, `lane-cleanup` (its
earlier-card search, its card procedure and its hold search) and the GTM clarify step all behave the
same way.

It handles ONLY `github_issues`. For any other kind it exits 4 and the skill's existing branch for
that kind stays authoritative.

```mermaid
flowchart TD
    K["a skill: lane-start, lane-cleanup<br/>or the GTM clarify step"] --> O["python3 scripts/operator_surface.py<br/>--repo, the main checkout"]
    O --> H{"the repo's manifest tracked<br/>and identical to HEAD?"}
    H -- no --> E1["exit 1 manifest-uncommitted"]
    H -- yes --> G["scripts/repo_manifest.py get operator_input"]
    G --> N{"kind is github_issues?"}
    N -- no --> E4["exit 4: the skill's own branch<br/>for that kind decides"]
    N -- yes --> C["the subcommand: gh calls, plus the committed<br/>issue helper as python3 -I for create, append, resolve"]
    C --> J["one JSON object on stdout<br/>(search-rulings: lines)"]
```

## Invocation

```
python3 ~/.claude/scripts/operator_surface.py --repo <main-checkout> <subcommand> ...
```

- `--repo` is the repo's main checkout (a lane worktree is not the manifest's home).
- The helper reads `operator_input` (and `github.repo`, lazily) with
  `python3 <runtime>/scripts/repo_manifest.py get ... --repo <main>`. It never reads the manifest file
  itself and never edits `repo_manifest.py`. The runtime script is taken from
  `$CLAUDE_DIR/scripts/` when `CLAUDE_DIR` is set and the file exists there, else from beside the
  helper, else from `~/.claude/scripts/`.
- `get` does not anchor the paths inside a dict value, so the helper anchors `operator_input.path`
  to `<main>` itself (`~` is expanded first; an absolute path is kept).
- **The manifest must be committed** (see [Trust: HEAD only](#trust-head-only)). Every subcommand,
  `search-rulings` and `open-url` included, first checks that `.claude/oversight/manifest.json` is
  tracked and identical to HEAD, and exits 1 `manifest-uncommitted` otherwise.
- No shell is used anywhere: `gh` and the issue helper run from list arguments with no stdin.

### Manifest keys it uses

| Key | Used by | Notes |
|---|---|---|
| `operator_input.kind` | every command | must be `github_issues`, else exit 4 |
| `operator_input.label` | listing, create, search | the surface's label |
| `operator_input.issue_helper` | create, append, resolve | split with `shlex`; must be exactly `python3 <repo-relative file>` and that file must be tracked and identical to HEAD; run with `cwd=<main>` |
| `operator_input.path` | search-rulings | REQUIRED for `search-rulings`: the JSON archive; relative paths anchored to `<main>`. Absent is exit 1 `manifest-incomplete`, never an issues-only search |
| `operator_input.project_owner`, `project_number` | open-url | |
| `github.repo` | everything that calls `gh` | `owner/name` |

A missing required key exits 1 with `{"error":"manifest-incomplete","detail":"operator_input.<key>"}`.

## Trust: HEAD only

`operator_input.issue_helper` names a command this script runs, and `manifest.json` is an ordinary
tracked file any session can edit. Without a check, an uncommitted edit to it could make
`operator_surface.py` run an arbitrary command in a place no Bash gate inspects. So:

1. **The manifest.** Before any subcommand uses `operator_input` the helper checks
   `.claude/oversight/manifest.json` against HEAD by REAL CONTENT, not by git's index bookkeeping:
   - no component of the path inside `<main>` is a symlink on disk;
   - `git ls-tree HEAD -- <path>` shows a regular file (mode 100644 or 100755, never 120000 or a tree);
   - `git hash-object --no-filters -- <path>` equals that blob's id.

   (`git diff HEAD` is not used: it calls an untracked file unchanged and trusts the
   `assume-unchanged` / `skip-worktree` flags, under which an edited file reads clean.) An
   untracked, deleted, edited or flag-hidden manifest exits 1
   `{"error":"manifest-uncommitted","detail":"... is untracked (not at HEAD)|modified since HEAD|deleted since HEAD ..."}`;
   a symlink, or a path that is not a regular file, exits 1 `manifest-invalid`. This happens before
   `repo_manifest.py` or `gh` is ever called. Commit the manifest as a regular file, then retry.
2. **The issue helper.** Before `create`, `append` or `resolve` runs it, its `shlex` argv must be
   exactly `["python3", <rel>]` with `<rel>` repo-relative: not absolute, no `..` segment, no leading
   `-` (before or after normalisation), and resolving (realpath) to a path inside `<main>`.
   Otherwise exit 1 `manifest-invalid`. `<rel>` then gets the same content check as the manifest:
   untracked, modified or deleted is exit 1 `helper-uncommitted`; a symlink (the file or any
   directory above it) or a non-regular file is `manifest-invalid`.
3. **The helper runs isolated.** The manifest value stays `python3 <rel>`, but the process is started
   as `python3 -I <rel>`: isolated mode keeps the script's own directory off `sys.path` and ignores
   `PYTHON*` variables. Without it `python3 scripts/gh_issue.py` would import an untracked
   `scripts/json.py` (or anything on `PYTHONPATH`) ahead of the standard library, which no HEAD check
   of the helper file can see. The issue helper must therefore import only the standard library
   (Product's `gh_issue.py` does: argparse, json, re, subprocess, sys, typing).
4. **Every git call** drops all inherited `GIT_*` variables and runs with `core.fsmonitor=false` and
   `core.hooksPath=/dev/null`, so a calling hook's `GIT_DIR` cannot aim the check at another
   repository.
5. **A git failure** while checking either (not a repository, no HEAD, git cannot start) exits 1
   `unreadable`. It is never read as "clean".

The commands that never run the issue helper (`find`, `refs-add`, `refs-remove`, `search-rulings`,
`open-url`, `replace`) still require the committed manifest, and do not inspect the helper file.

`python3 ~/.claude/scripts/repo_manifest.py validate` checks these keys ahead of time for `kind: github_issues`:
- `label` and `issue_helper` must be non-blank strings, and `issue_helper` must `shlex.split` to exactly
  `python3 <repo-relative existing file>` (no `..`, no leading `-`, inside the repo). This helper enforces
  the same shape itself at run time, and additionally runs the file as `python3 -I <file>`.
- `project_owner` must match the same pattern this helper uses.
- `project_number` must be a positive int.
- `path` and `archive_open_path` must exist.

`get` returns `archive_path` and `archive_open_path` anchored to the repo root.

## Subcommands

Every subcommand prints one JSON object on stdout, except `search-rulings` (lines, below).

| Subcommand | Behavior | Output | Exit |
|---|---|---|---|
| `find --exact-title T` / `--title-prefix P` / `--ref '#m'` / `--title-contains '#n'` `[--state open\|all] [--created-after ISO8601]` | OPEN issues only by default (dedupe semantics); `--state all` also returns closed ones. `--created-after` keeps only issues whose `createdAt` is strictly later than the given instant (both parsed as timestamps; a trailing `Z` is UTC, a timestamp with no offset is read as UTC; an unparsable value is exit 1 `bad-timestamp`). Exactly one selector. `--exact-title` compares after stripping. `--title-contains` is token-bounded: the needle must not touch a letter, digit or underscore on either side, so `#12` never matches `#123` | `{"matches":[{"number","title","refs":[...],"url","state":"open\|closed","createdAt","closedAt":<ts or null>}]}`, ascending by number | 0 (empty list allowed), 1 |
| `create --title T --body-file F --type question\|task [--refs '#a,#b']` | under the lock: exact-title search; an open match is returned; otherwise run the issue helper's `create --title=T --body="<F>\n\nRefs: ..." --labels "<label>,<type>" --force-new`, parse the number from the URL it prints, require that URL's `owner/name` to equal `github.repo` (case-insensitive, else exit 1 `created-elsewhere` with the url), and confirm the label with `gh issue view N --repo R --json state,labels` | `{"number","url","created":true\|false}` | 0; 1 gh failure; 2 refused |
| `append N --body-file F` | under the lock: confirm the issue is OPEN and carries the label (`gh issue view N --repo R --json state,labels`, else exit 1 `not-found`), then issue helper `comment N --body=<F>` | `{"number","ok":true}` | 0, 1 |
| `refs-add N '#a'` / `refs-remove N '#a'` | under the lock: read the OPEN labelled issue's body, edit the Refs line, `gh issue edit N --repo R --body-file <tmp>`. No edit when nothing changes | `{"number","refs":[...],"empty":bool}` | 0, 1 |
| `replace N --body-file F --refs '#a,#b'` | under the lock: the same open-and-labelled check (else `not-found`), then body becomes F plus a new Refs line (refs replaced, not preserved) | `{"number","refs":[...]}` | 0, 1 |
| `resolve N --resolution-file F` | under the lock: the same open-and-labelled check (else `not-found`), then issue helper `close N --resolution=<F>` (posts `Resolution: ...`, closes, moves the card to Done) | `{"number","closed":true}` | 0, 1 |
| `search-rulings` | lane-cleanup's hold search over every labelled issue in every state with all its comments, plus the archive | `CANDIDATE` lines and one `SEARCHED` line | 0, 1 |
| `open-url` | the project URL from `project_owner` / `project_number` | `{"url":"https://github.com/orgs/<owner>/projects/<n>"}` | 0, 1 |

### Exit codes

| Code | Meaning |
|---|---|
| 0 | success (an empty `find` is success) |
| 1 | UNREADABLE or a gh failure: gh, GraphQL, manifest, file or lock error; a truncated listing; a short or malformed page; `not-found` (gh reported the target missing, or it is closed or unlabelled); `unreadable` when `gh issue view` merely failed (any non-zero exit other than gh's own not-found, or output that is not JSON); `created-elsewhere`; `manifest-incomplete`; `manifest-uncommitted`, `manifest-invalid` and `helper-uncommitted` (the HEAD checks above); `unreadable` when git could not answer them. Never to be read as "no match" or "no hold" |
| 2 | `create` only: the issue helper refused, or the arguments were refused. argparse usage errors also exit 2 |
| 4 | the repo's kind is not `github_issues`: `{"error":"not-this-helper-kind","kind":<kind or null>}` |

On any error the JSON object `{"error": ..., "detail": ...}` goes to stdout and one line to stderr
(`UNREADABLE <detail>` for exit 1 unreadables). For `search-rulings` an exit-1 failure is the line
`UNREADABLE <root>: <detail>` on stdout instead, the shape `lane-cleanup` already prints.

`create` maps the issue helper's exit codes onto its own: the helper's 1 (a bad argument or its
duplicate refusal) becomes 2, and its 2 (a gh failure) becomes 1. Any other non-zero code is 1. After a
`created-unparsable`, `created-elsewhere` or `label-unconfirmed` error the card may exist (for `created-elsewhere`, in the other repo): look for it with `find` before
running `create` again.

## Refs

A card's body ends with exactly one line `Refs: #a, #b` (comma-space separated), or `Refs:` when empty.
It is parsed with `^Refs:(?: (#\d+(?:, #\d+)*))?$` and refs are compared as exact tokens.

- `create` and `replace` write the Refs line after the body file's text (trailing whitespace of the
  file is dropped). The body file must not carry its own Refs line.
- `refs-add` and `refs-remove` replace the last-line Refs line, or append one when the body has none.
- `empty` is true when the card's Refs line is empty after the call. A body with no Refs line at all
  is never reported empty (it is not tracked by refs, and `lane-cleanup` resolves a card on
  `empty:true`). `empty` is exactly `new refs is empty and the body has a Refs line`. A line that is already `Refs:` stays empty on a repeated `refs-remove`, so an
  interrupted remove-then-resolve can be repeated, but only until `resolve` completes: once the card is
  closed, `refs-remove` (and every other write) exits 1 `not-found`.

## Listing and truncation

`find`, `create` and the refs commands make ONE list call:

```
gh issue list --repo R --label L --state open --limit 5000 --json number,title,body,state,createdAt,closedAt
```

`find --state all` makes the same call with `--state all` and the same 5000 truncation guard.

`find` (default) and `create` keep only issues whose `state` is `open`, and a closed issue with the same title
never blocks a `create`. The refs commands select the card by number from the same list. A result of
5000 issues is treated as truncated and exits 1 with `UNREADABLE truncated`. The issue URL is built
from `github.repo` when the list result carries none.

## `search-rulings`

It reads every labelled issue WITH every comment before matching, so a hold word that appears only in
a closing `Resolution:` comment is found.

### Reads

- Outer pages: `repository(owner: $owner, name: $name) { issues(labels: [$label], states: [OPEN, CLOSED],
  first: 50, after: $c) { totalCount pageInfo nodes { number title body state createdAt closedAt url
  comments(first: 100) { totalCount pageInfo nodes { body createdAt url } } } } }`.
- Inner pages, for an issue whose first 100 comments end with `hasNextPage`:
  `repository(owner: $owner, name: $name) { issue(number: $n) { comments(first: 100, after: $c) { ... } } }`.
- `owner`, `name` and the label are passed as raw-string variables (`-f`), never interpolated into the
  query text and never `-F`; the cursor is `-f`; only the issue number `n` is `-F` (it is an Int).
  **The plan's text said `-F` for `owner`/`name`; the code uses `-f` on purpose.** `-F` types its value
  (a numeric-looking or `@file` value is coerced or read from disk), `-f` never does.
- `gh api` has no `--repo` flag, so the repo always comes from those `owner`/`name` variables. The
  `{owner}`/`{repo}` placeholders (which fill in from the cwd) are never used.

### What counts as UNREADABLE (exit 1)

Any GraphQL error or non-zero `gh`; a null repository; a page whose `hasNextPage` is not a boolean;
a page that is short (fewer nodes than asked) while `hasNextPage` is true; an oversized page; a
`hasNextPage` without an `endCursor`; a cursor that does not advance; a `totalCount` the nodes do not
add up to; an archive that cannot be read or has no `archived_cards` list; a manifest with no `operator_input.path` (`manifest-incomplete`: the archive holds the pre-migration rulings, so an issues-only search would be a half-searched surface). It is never reported as
"no match".

### Matching

lane-cleanup's triad, copied verbatim: the `lane`, `ship` and `hold` regular expressions must ALL match.
An archive card matches when all three match its text (`title`, `summary_md`, `body_md`, `resolution_md`,
each flattened). An issue is searched PIECE by piece, its body and then each comment, and a piece is a
candidate when:

- the HOLD word is in the piece itself (for the body, the title counts as the first line of the piece), and
- the LANE and SHIP words are found in the title, the body or the piece.

So an issue titled "Lane question" with the body "Do we merge now?" and the comment "Operator: wait, hold
it." yields one candidate, from the comment, dated by the comment. A comment with no hold word of its own
is never a candidate, however lane- and ship-heavy the rest of the thread is. The line shows the title
plus that one piece (whitespace runs collapsed), cut at 700 characters; the other pieces are not shown. The archive is read from `archived_cards`, never `open_cards`.

### Output

```
CANDIDATE <root> #<n> <open|closed>: created=<ts> closed=<ts|-> ruling=<ts> | <first 700 chars of title + piece>
CANDIDATE <root> #<n> archived: date=<YYYY-MM-DD | YYYY-MM-DD (from resolution) | unknown> | <first 700 chars of text>
SEARCHED <root> (github_issues <owner/repo>[<label>] + <archive path>): <issues + archive cards> cards; <CANDIDATE lines> candidates
```

An issue prints one `CANDIDATE` line per matching piece, so one issue can appear several times, each line
with its own `ruling=`. `created=` and `closed=` are the issue's. The `SEARCHED` card count is issues plus
archive cards (not pieces); its candidate count is the number of `CANDIDATE` lines.

The `CANDIDATE <root> #<n> <state>:` prefix and the `SEARCHED` tail are the shapes `lane-cleanup`
reads. A hit shows only the first 700 characters of the title plus that one piece, so read the card
itself whenever its scope may lie past that. An open issue is reported as `open`: it is not a ruling, but it is the same
question, and `lane-cleanup`'s rule is to refer to it.

### Ordering

All hits, issues and archive cards together, are sorted strictly by the ruling's own date, newest
first. Ties break by batch number (archive cards; issues count as 0), then by card number.

- Issue piece (body or comment, open or closed alike): that piece's own `createdAt`. The body is dated
  by the issue's `createdAt`; a `Resolution: ` comment by its own `createdAt`. A hold commented today on
  an old issue is therefore today's ruling and sorts above older rulings.
- Archive card: the first real ISO date (`YYYY-MM-DD`, not part of a longer digit run) found anywhere in
  its `batch_label` (for example `Operator answers, 2026-10-06`), printed `date=2026-10-06`. Failing that,
  the first in its `resolution_md`, printed `date=2026-10-03 (from resolution)`: that text may merely
  MENTION a date, so a reader treats it as weaker evidence than a label date (it may establish a hold,
  not lift one, the same as `date=unknown`). An impossible date such as `2026-13-45` is skipped. An
  archive date has no time of day and counts as 00:00:00.
- Archive card with no date in either: printed `date=unknown`. Such cards sort AFTER every dated line,
  whatever their batch number, then by batch number and card number.

Among equal timestamps, a later piece of the same issue sorts before an earlier one.

Issue rulings go back to 2026-08-23, before the hub froze, so an archive card can be newer than an
issue ruling; a number is never a date.

## Locking

`create`, `append`, `resolve`, `refs-add`, `refs-remove` and `replace` run under an exclusive `flock` on
`$CLAUDE_DIR/.operator_surface/<github.repo with / as __>.lock` (`CLAUDE_DIR` defaults to `~/.claude`;
the directory is created 0700, the lock file 0600). The lock covers every find-then-create, every
body read-modify-write and every open-and-labelled check followed by a write, for that repo across processes. A waiter polls and gives up after 600 seconds
with exit 1 (`lock-timeout`). Closing the lock file's descriptor releases it, so a crashed holder
never leaves it held. `find`, `search-rulings` and `open-url` take no lock.

## Measured cost

Measured 2026-10-16 against a product repo with 194 labelled issues (all states), none with more than
100 comments, and a 397-card archive, from a cwd outside any repo:

| Command | Calls | Wall time |
|---|---|---|
| `find --title-contains '#<n>'` | one `gh issue list` | 2.6 s |
| `search-rulings` | 4 outer GraphQL pages (50 issues each), 0 inner comment pages | 7.6 s, 8.6 s, 8.9 s (three runs) |

`search-rulings` costs about one `gh api graphql` call per 50 labelled issues plus one per issue with
more than 100 comments. Its result was identical between runs. The repo's own manifest named the old
`decisions_json` kind when this was measured, so the live run used a scratch manifest (a throwaway
directory holding only `.claude/oversight/manifest.json`, pointing at the real repo and the real
archive, read-only) and the repo's own `--repo` run reported exit 4 as designed. The dry run of
`lane-cleanup`'s hold search against the real manifest waits for the manifest flip.

## Tests

`hooks/tests/test_operator_surface.py` runs the helper against fake `gh` and issue-helper executables
on `PATH` that record their arguments and return canned JSON, with `CLAUDE_DIR` pointed at a temp
directory. Its throwaway "main" repo is a real git repo whose manifest and stub issue helper are
committed (the fixture re-commits the manifest after every `set_operator_input`), so the HEAD checks
run for real; `commit=False` leaves an edit uncommitted. It covers: an uncommitted, staged, untracked,
deleted, `assume-unchanged`/`skip-worktree`-hidden or symlinked manifest on every subcommand (each with
recovery once committed); a modified, untracked, staged, flag-hidden, symlinked or malformed issue helper
(each malformed shape asserting its exact error); an untracked `json.py` beside the helper and a
`PYTHONPATH` shadow, neither of which may run; an inherited `GIT_DIR`; per-piece rulings (dates, the
700-char cut, the candidate count, a hold that exists only as a comment); and archive dates (mid-label,
resolution only, none). It also covers every subcommand, the `#12`-vs-`#123` token rule, dedupe against closed issues,
refs round trips, lock contention between two processes, the 5000 guard, comment pagination, the
GraphQL error and short-page failures, the exit-code mappings, the wrong-kind exit 4, and that every
`gh issue` call carries `--repo` and every `gh api graphql` call carries `owner`/`name` variables
matching `github.repo`, run from a cwd inside a different fake repo.

## Shipping

`scripts/operator_surface.py` is cited by the lane skills and the GTM text once they use it.
`hooks/bundle_parity.py` rule (d) then expects it to be in `.mirror/config.json`'s `include` list and
tracked at HEAD. Add it to `include` only after the dry-run pre-check in
[mirror-sync.md](mirror-sync.md) comes back clean. The script and this page are written to contain no
product or personal names, so the mirror's forbidden-pattern gate has nothing to find in them.

## Limits worth knowing

- `search-rulings` is a keyword search: most candidates are unrelated. Read each one.
- An archive card dated from its `resolution_md` carries the first date written there, which may be a
  date the text mentions rather than the day of the ruling: it is a better date than none, not proof.
- The HEAD checks stop an UNCOMMITTED edit, not a committed one: a manifest or helper committed to the
  repo is trusted as the repo's own code. They run before the helper starts, not atomically with it: a
  file swapped in the instant between the check and the launch is not caught.
- `create` can only dedupe against issues the label query returns; a card filed in the same instant by
  a process that does not use this helper is not seen.
- Every write that targets an existing card (`append`, `replace`, `resolve`, `refs-add`,
  `refs-remove`) acts only on an OPEN issue that carries the surface's label, checked under the lock
  (`not-found` otherwise), so a mistyped number can never comment on, edit or close an unrelated issue.
- A repo whose surface exceeds 5000 labelled issues in one state fails closed (exit 1) rather than
  returning a partial list.
