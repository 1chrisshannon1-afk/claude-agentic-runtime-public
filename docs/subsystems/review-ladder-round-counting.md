# Review ladder: round counting, Phase 4.1 and the counting gaps

Sibling of `docs/subsystems/review-ladder.md`, kept in its own file because that file is at its byte budget.
Relocated verbatim from its section "The review-round ceiling" on 2026-10-26 (OtherApp #nnnn, Phase 4.1; integration with
#nnnn). The parent keeps a heading stub for each block, so citations of the headings still resolve. Order here:
the Phase 4.1 section first, then the gap sections and the replay section in their original order.

## At a glance

How `record_review.py` derives a review round after Phase 4.1, in the order its code applies D4, D2, D5 and D6, and
where the D1 log line is written.

```mermaid
flowchart TD
    A["record_review.py call with --paths"] --> B["paths brought to one repo-relative spelling (D4)"]
    B --> C["keep rows on the same boundary:<br/>half of the union shared (D2)"]
    C --> E["drop rows a later commit landed (D5)"]
    E --> F["group by overlapping paths,<br/>the largest group is the chain (D6)"]
    F --> G["round = chain size + 1"]
    G --> H["decide() and the ledger write"]
    H --> I["log line with outcome= (D1)<br/>LOG-ONLY: nothing refuses"]
```

### The first watch failed; the counting was rebuilt and the watch restarted (Phase 4.1, 2026-10-23)

The first 7-day watch (2026-09-23 to 2026-10-09) classified 15 of its 21
`total-round-cap-would-refuse` lines (71.4%) as true same-boundary loops, short of the 90% the rule
above requires. The plan's own rule for that outcome ("the counting is fixed first, in its own
reviewed change, and the watch restarts") is what this change does. **The watch restarts from the
first call after it lands: lines logged before it are not comparable with lines after it and must
not be pooled into the new window's percentage.** The gate is still LOG-ONLY; nothing refuses and
there is no `--extend-round-cap`. Six artefacts inflated or mislabelled rounds, each pinned by at
least one test that fails on the old code and passes on the new
(`hooks/tests/test_record_review_round_counting.py`; checked 2026-10-24 against a pristine copy of the
pre-fix hooks: every D1-D6 group has red tests, and the ones that pass on both are the tests of what
must NOT change, such as a true loop still reaching round 6):

| id | artefact | now |
|---|---|---|
| D1 | the cap line was written before, and blind to, the call's own outcome: 10 of the 21 were the `--clean` that CLOSED the chain, and an aborted or retried call logged too | the line is written after `decide()` and after the ledger write has succeeded, only for a call that records something (a write that fails closed on the admission lock logs nothing, and its retry logs exactly one); a clean is `round-tripwire-closing-clean` / `total-round-cap-closing-clean`, never a would-refuse; every line carries `outcome=` |
| D2 | union overlap chained independent boundaries through one shared file | a row continues the chain only if it is the same boundary: the two path sets share at least half of their union (`same_round_boundary`) |
| D3 | `paths=` keeps the first 12 paths in caller order, and the log kept `paths[:20]` | a wide call also writes the next 48 as `paths_more=`; the log line keeps up to 200 paths and the true `paths_n` |
| D4 | an absolute, `//`, `/./`, `/../` or cwd-relative spelling did not match its repo-relative one (an absolute-path clean never closed its chain) | both sides are brought to one repo-relative spelling before comparing. A call's relative `--paths` resolve against the directory it ran in; a row's against its own `paths_cwd=` (the writer records it for a call that ran below the repo root, so a loop recorded from a subdirectory still counts as one). A row with no `paths_cwd=` (recorded at the root, or before the field existed) is read as typed |
| D5 | a commit that landed the boundary did not end its chain | a row is dropped once a later non-merge commit touched at least half of its paths (one bounded `git log`; any git failure keeps the row counted) |
| D6 | parallel dispatches over disjoint slices, splits and merges counted as sequential rounds | the counted rows are grouped by overlapping paths and the LARGEST group is the chain (round = its size + 1); one digest on several rows counts once |

**Replay of the 21 flagged lines under the new rule** (read-only, against the live ledger as it
stood at each call; D5 was also replayed with a commit cutoff at the call time and changed
nothing): 14 still derive round 6 or more (5 of those are closing cleans and would now be logged as
`total-round-cap-closing-clean`), and 7 fall below it. Six of the seven reproduce a named artefact:
an absolute-path clean that never closed its chain (D4); two calls on three tracker documents that
shared one file with six 12-path reviews (D2); two wide calls chained through small reviews on
shared files (D2); one narrow call chained to two wide reviews on two shared files (D2). The
seventh (10-09 17:15) is the replay's own lossy input, not the rule: the old log kept 20 of that
call's 34 paths, and with the 31 paths the ledger rows do show the new rule still derives round 6
for it. The hand classification of the first watch is not in the repo, so the match between those
six and its six non-loops is by count and by reason, not by name.

**Direction of the change, stated exactly.** The half-union boundary test, the chain grouping, the
digest dedupe, the landed-commit drop and the broad closing (D2, D5, D6) can only LOWER a derived
round against the old union walk. D3 (`paths_more=`) and D4 (canonical spelling, `paths_cwd=`) can
RAISE one, by design: they expose real same-boundary rows the old spelling or the 12-path
truncation hid. Example: two `--blockers` rows stored with absolute paths, then a call on the
relative spelling of the same file, derived round 1 before this change and derive round 3 now. So
a restarted watch, or a later enforcement, is not guaranteed to refuse less than the old rule did.

**Accepted, documented gaps in the new counting** (each safe for a LOG-ONLY ceiling because each
can only lower a round, which is a statement about these gaps, not about D3/D4): a clean on ANY overlapping path still closes the chain (so a shared hot
file can end an unrelated open chain, which then restarts at 1); a legacy row cut at 12 paths
before `paths_more=` existed is matched on its stored sample only; a legacy row recorded from a
subdirectory before `paths_cwd=` existed is matched on its stored spelling only; there is still no
rename following; a directory-scoped row continues a call on a file beneath it (the ledger carries nothing
that could say otherwise); a single-file chain `{a}` followed by a fix round `{a, helper, test}` shares
1 of 3 paths and restarts at round 1 (Low, undercounts).

**Known gap, not fixed here, a PRECONDITION of enforcement (decided 2026-10-24): the extra-files
dodge.** The half-union boundary rule counts every path in `--paths`, including paths with no diff.
Adding unchanged (or diff-less, for example nonexistent) paths to `--paths` can reset the derived
round to 1, and the commit-gate key (the digest of `git diff HEAD -- paths` plus untracked files)
does not notice, because such a path adds nothing to the diff. Example: five `--blockers` rows on `a.py`, then a call on
`[a.py, x.py, y.py]` derives round 1, where `[a.py]` derives 6. That is a self-granted reset, the
kind of caller-settable override the plan forbids, and it is harmless only while the gate is
LOG-ONLY. It must be closed (count only paths with a non-empty diff toward the size of the call)
before enforcement (Phase 4.1.2) ships; the restarted watch measures precision, not evasion, so it
cannot detect this.

### The path-spelling gap — FIXED for the common spellings in Phase 4.1 (D4); the history is kept

**Status since Phase 4.1:** both sides (the call's `--paths` and every ledger row's paths) are
canonicalized before comparing: sanitized, `//` collapsed, relativized against the repo root (and
its realpath), relative paths resolved against the directory they were typed in (the call's against
the directory it ran in; a row's against its own `paths_cwd=`, which the writer adds only for a
call that ran below the repo root), then `posixpath.normpath`. An absolute path outside the repo
stays absolute and never matches. A row recorded from a subdirectory before `paths_cwd=` existed
carries no directory and is matched on its stored spelling only. The
bullets below are the state before that fix. What still undercounts: a glob, a `:/` magic
pathspec, case variance, a backslash separator, whitespace padding.

`--paths` is both SANITIZED (`_safe_path_component`, matching how a ledger entry's own `paths=`
field was written) and NORMALIZED (`file_claims.normalize_path`, stripping a leading `./` and a
trailing `/`) before `paths_overlap` sees it. Both are required and they are not alternatives: an
earlier cut sanitized only, and because `paths_overlap` is a pure string-prefix predicate, one
boundary then derived DIFFERENT rounds by spelling — `hooks/record_review.py` gave round 2 while
`./hooks/record_review.py` and `hooks/` gave round 1, with `stopped_at_clean` disagreeing for the
same directory.

**Normalization is not canonicalization, and five spellings still break the chain:** `hooks//x.py`,
`hooks/./x.py`, an ABSOLUTE path, `../x/hooks/x.py`, and `hooks/../hooks/x.py`. `normalize_path`
does not collapse `//`, resolve `.`/`..`, or relativize an absolute path against the repo root.
Absolute paths are the realistic case — 2 of 4,749 live ledger lines (~0.04%) — and a mixed
absolute/relative chain silently **undercounts**.

Undercounting is the same safe failure direction as the rename gap, and the enumeration above is
NOT exhaustive — at least eleven further spellings undercount (`.//x`, `.././x`, `hooks/.`,
whitespace-padded, backslash separator, case variance, `.`, `./`, a glob, the `:/` magic pathspec).
The RULE, rather than the list: **normalization is not canonicalization.**

### Overcount is also reachable (the unsafe direction) — largely FIXED in Phase 4.1

**Status since Phase 4.1:** a shared hot file, two wide reviews that share a few files, a slice or
a merge of parallel reviews and a bridge entry no longer chain independent boundaries (D2, D6). Two
shapes remain by design: a directory-scoped row still continues a call on a file beneath it, and a
clean on any overlapping path still closes the chain (the safe direction). The analysis below is
the state before the fix.

The undercount gaps above are the safe direction. The unsafe direction is real too: `paths_overlap`
has union semantics, evaluated in BOTH directions against the recorded `paths=` telemetry, so ANY
shared path merges chains, and a derived round can exceed the true round. It is reachable from the
caller's pathspec (a shared hot file such as `README.md`, a directory-scoped commit that overlaps
every sibling chain beneath it, a multi-path commit spanning two open chains) and from the recorded
side (a directory-scoped pathspec in an earlier entry captures every later single-file call beneath
it; a multi-path "bridge" entry transitively merges two chains that never shared a path). Because
both sides are evaluated, no fix that inspects only the caller's pathspec can be complete. This is
why the feature is log-only and why this must be resolved before enforcement. The reproductions, the
live-ledger replay figures and the earlier claim this page had to retract are in History.

### A third UNDERCOUNT shape, alongside the rename and wide-commit gaps

A clean entry covering only PART of a multi-path commit resets the whole count:
`blockers[a.py]`, `blockers[b.py]`, `clean[a.py, b.py]`, then a call of `['b.py']` derives 1 — even
though b.py's own chain was never individually cleared. Safe direction, reachability proven,
incidence unmeasured.

This is why the feature is LOG-ONLY. It **must** be resolved before enforcement, since enforcement
is gated on an observation window this corrupts by construction. Tracked on #nnnn.

#### Reproducing these numbers — `scripts/replay_review_rounds.py`

The figures in the **table below** are regenerable by the flags in their row. The older figures
earlier in this section (the 19-tripwire census, the 48 directory-shaped paths, the peak-6 case)
**predate this tool and no flag combination reproduces them** — they measure the currently shipped
`paths_overlap` predicate's own defects, not the candidate, and were counted by hand. Do not read
the claim below as covering them:

```
python3 ~/.claude/scripts/replay_review_rounds.py    # the ADOPTED rule (see flags below)
python3 ~/.claude/scripts/replay_review_rounds.py --self-test  # needs NO ledger
python3 ~/.claude/scripts/replay_review_rounds.py --json
```

Read-only: it never writes the ledger, touches git, or calls the network. Since Phase 4.1 the
default candidate is the `share` rule production now runs (`--predicate share`, with `--components`
on); the replay does not model the landed-commit check (D5, which needs `git log`) or `own_key`, and
it has no live caller: each entry stands in for the call with its own stored paths, resolved against
its own `paths_cwd=`. It is quadratic in the replayable entries and takes a few minutes on the 2026-10-23
ledger.

**Population matters more than the totals.** The ledger holds ~4,758 lines, of which only **2,555**
are replayable (precommit-keyed, carrying `paths=`, with a clean/blockers outcome). Quote the
replayable count, never the raw line count.

**The output is PER REPO, deliberately.** The first attempt at the predicate fix replayed
`~/.claude` alone — 317 entries, 12% of the corpus — found no movement, and reported it as the
whole ledger. The per-repo split is what refutes that.

**Every figure below names the flags that produce it** — the defaults changed once already, and a
figure quoted without its variant is how the original error happened:

| variant | flags | ExampleApp changed (up) | ExampleApp ≥3 | ExampleApp peak | Product peak | verdict |
|---|---|---|---|---|---|---|
| pure subset (rejected) | `--predicate subset --reset-predicate same --trunc-fallback none --no-components` | 172 (103↑) | 76→**93** | 7→6 | 7→**9** | NOT monotone |
| half-sample subset (the pre-4.1 candidate, superseded) | `--predicate subset --no-components` *(reset `overlap`, fallback `half-sample`)* | 58 (**0**↑) | 76→58 | 7→6 | 7→7 | **MONOTONE** |
| **adopted in Phase 4.1** (measured 2026-10-23, 9,243 replayable entries) | *(defaults)* `--predicate share --components --reset-predicate overlap` | 119 (**0**↑) | 114→75 | 7→6 | 8→8 | **MONOTONE** |

The first two rows were measured on 2,555 replayable entries; the third on the ledger as it stood on
2026-10-23 (9,243), so its counts are not comparable with theirs. Across all repos it changed 279
entries, 0 of them up.

**What the "0 up / MONOTONE" figure does and does not measure.** `load_entries` canonicalizes every
stored path and merges `paths_more=` before BOTH the old column and the new column are computed, so
the replay isolates the predicate and grouping change (D2, D6) and says nothing about D3 or D4. Those
two can raise a round, and no replay figure here bounds that. Do not cite "0 up" as proof that the
restarted watch, or a later enforcement, can only refuse less than the old rule; the pin for the
raise direction is `test_d3_d4_can_raise_a_round_by_exposing_hidden_same_boundary_rows` in
`hooks/tests/test_record_review_round_counting.py`.

The rejected variant's *rising* ExampleApp tripwire population (76→93) and **Product's** peak of 9 — into
the ≥8 band the master plan refuses with no escape — are what ruled it out. Note the peak columns
are per repo: ExampleApp's peak falls under both variants, so a single "peak" column would have
attributed Product's 9 to ExampleApp. The adopted rule moves every figure downward and the tool **exits 1** if any rule it is asked
to replay manufactures a higher round.

Two directions, read differently: an **UP** move is the risk direction (a round rises when a CLEAN
entry stops closing the chain, manufacturing a false-high round); a **DOWN** move is the intended
correction. The tool prints both counts and says which is which.

`--self-test` checks the predicate shape table without a ledger, but it does **not** cover ledger
parsing or the chain walk — both blockers found in review lived there. `hooks/tests/test_replay_review_rounds.py`
carries the differential test that keeps `derive()` faithful to `derive_review_round`.

### The wide-commit gap — FIXED going forward in Phase 4.1 (D3); legacy rows stay truncated

**Status since Phase 4.1:** a call naming more than 12 paths also writes the next
`_MAX_PATHS_MORE = 48` (caller order, `#`-joined, sanitized) as `paths_more=`, right after
`paths_n=`. The round walk reads `paths=` plus `paths_more=`; no other reader does (`--rekey` and
the audit tools still see `paths=` and `paths_n=` unchanged), and anything past 60 stays visible
only as `paths_n=`. Rows written before this change stay truncated and are matched on their stored
sample only (an accepted gap). The text below is the state before the fix.

`_paths_field` records at most `_MAX_PATHS_IN_FIELD = 12` paths per ledger entry. A commit touching
more than twelve stores only the first twelve, so a later round of the SAME boundary that names only
path #13 or beyond finds no overlapping predecessor and derives round 1. This is reachable: gate 3's
own sweep ceiling is 30 paths, so a 13-to-30-path commit is permitted and undercounts.

Same safe direction as the rename gap, same accepted-for-v1 standing, same requirement that it be
understood before enforcement reads these numbers as truth.
