"""GTM mission convergence evaluator — GTM-CONV-01/02/03.

Mechanically decides whether a GTM (go-to-market marketing/sales department) mission's current
round has converged, by reading the dissent ledger the `marketing-director` agent writes (the
repo manifest's `gtm.missions_dir` (`python3 ~/.claude/scripts/repo_manifest.py get
gtm.missions_dir`), file `gtm_reviewed.jsonl`; schema documented in
`~/.claude/tools/gtm/MISSION_SCHEMA.md`) — never by trusting an agent's own claim of consensus.

**NOT the estimate loop's evaluator.** This module lives at `~/.claude/tools/gtm/exit_contract.py`
deliberately outside any product repo's own estimate-engine test tree — a product repo may carry
its own, separate ESTIMATE loop evaluator, with different semantics under the same-looking short
assertion names (bare `CONV-01`/`CONV-02`/`CONV-03`). Assertion identifiers in THIS module are
always the fully-qualified `GTM-CONV-01`, `GTM-CONV-02`, `GTM-CONV-03` — the bare `CONV-0N` form is
FORBIDDEN in every GTM-department artifact (module output, docstrings, test names) because an
estimate loop may already own that bare namespace with unrelated meaning in its own repo. Do not
reuse code from that module either; the two ledgers have different shapes and different
convergence rules.

## The three assertions

- **GTM-CONV-01** — zero blocker-severity DISTINCT RECURRING `cause_key`s in the window (window=1:
  just the current round). "Recurring" means the same `cause_key` appears as an open blocker-
  severity DISSENT in more than one round within the window; since the window is fixed at 1 for
  this evaluator, this reduces to: zero blocker-severity cause_keys with more than one open
  DISSENT row *for different artifact_id/judge pairs* inside the current round, OR — more simply
  and more usefully — zero blocker-severity OPEN dissents at all whose cause_key recurs across
  rounds up to and including the current one. See `_zero_recurring_blocker_causes` for the exact
  computation and the rationale for treating "recurring" as "seen as an open blocker in more than
  one round the ledger has data for, up to the current round."
- **GTM-CONV-02** — zero fix-caused regressions: no `(artifact_id, judge)` pair that recorded
  CONCUR in round N-1 has a NEW DISSENT recorded against it in round N.
- **GTM-CONV-03** — every mandated judge returned a verdict for every in-scope artifact in the
  current round, AND zero OPEN DISSENT pairs remain across the whole ledger for this mission (an
  open pair = a DISSENT with no LATER CONCUR for the same `(artifact_id, judge)` pair). This is
  the assertion the #nnnn-shaped bug (a DIFFERENT evaluator, for an estimate loop, once reported
  "3 of 3 met" over a ledger with 9 open dissents because it never read verdict fields) is named
  after — this evaluator MUST fail this leg whenever any open dissent exists, unconditionally.

## Failure semantics — UNEVALUABLE, never a silent "met"

A missing ledger file, an empty ledger file, a ledger containing any line that fails to parse
as valid JSON, is missing a required field, carries a DISSENT verdict with no resolvable
`evidence` field, carries a blocker-severity DISSENT with no `cause_key`, or — once parsed — has
ZERO rows for the requested `mission_id`, makes the WHOLE evaluation `UNEVALUABLE: <reason>` —
never a silent "met" for any assertion. This is the load-bearing anti-regression case this module
exists to prevent (see the #nnnn class in `~/.claude/tools/gtm/MISSION_SCHEMA.md`).

## Mission isolation — the ledger is ONE SHARED FILE across every mission

`gtm_reviewed.jsonl` accumulates rows for every GTM mission the department has ever run, appended
in a single shared file (per `MISSION_SCHEMA.md`'s "Dissent ledger" section) — never one file per
mission. `evaluate()` therefore REQUIRES a `mission_id` argument and filters every row to that
mission_id immediately after parsing, before any assertion helper runs. `round`, `judge`, and
`artifact_id` are NOT globally unique across missions, so without this filter a wholly unrelated
concurrent or historical mission's rows could silently flip this mission's convergence verdict —
exactly the #nnnn failure class this module exists to prevent, just via a different mechanism
(cross-mission contamination rather than ignoring verdict fields).

## Mechanical termination — no self-report, ledger-derived only

Nothing else tells a mission to STOP, so `EvaluationResult` carries ledger-derived stop fields,
computed from the ledger and never accepted from the caller:

- `round_count` — the round actually evaluated (`current_round` after its default-to-max
  resolution).
- `consecutive_clean_rounds` — the trailing streak of rounds, counting backwards from
  `round_count`, where the round was BOTH fully converged (all three assertions met at that round,
  GTM-CONV-03's zero-open-dissents-anywhere check included) AND held zero open dissent pairs as of
  that round. The streak stops at the first round (walking backwards) that fails either test, that
  has no ledger rows, or that has no mandated judges (see "Mandated judges" below).
- `snowball` — True when the open-dissent-pair count as of `round_count` is STRICTLY GREATER than
  the count as of `round_count - 1`. False when there is no prior round (`round_count <= 1`).
- `halt` / `halt_reason` — three stop knobs, checked in this order (`_resolve_halt`):
  1. `snowball` when `snowball` is True — the most actionable signal, always wins.
  2. `max_rounds` when `round_count >= max_rounds` (caller-supplied, default `DEFAULT_MAX_ROUNDS`).
  3. `converged` when `consecutive_clean_rounds >= min_clean_rounds` (default
     `DEFAULT_MIN_CLEAN_ROUNDS`). Checked last, so a mission both converged and at the cap reports
     the cap. Otherwise `halt=False, halt_reason=None`.
  A HALT is a legitimate outcome of the mechanism, not a failure; `main()` prints it verbatim.

`EvaluationResult.converged` is a SEPARATE fact from `halt_reason`: it is `consecutive_clean_rounds
>= min_clean_rounds and not snowball`, computed without `_resolve_halt`'s order. A mission that
converges AT the round cap has `halt_reason == "max_rounds"` and `converged == True`; the PRESENT
line below reads `converged`, never `halt_reason`, so the cap cannot hide a real convergence.

## The PRESENT line, the posture and the gate

Every evaluable run prints exactly one `PRESENT:` line (the last line of stdout) saying whether the
mission's output may be presented, and how to label it:

| Condition | PRESENT line |
|---|---|
| converged | `PRESENT: CONVERGED (3 of 3, K clean rounds)` |
| not converged, HALT (snowball or max_rounds), valid operator acceptance | `PRESENT: NOT CONVERGED, OPERATOR-ACCEPTED (<surface> card <id>, round R, N of 3; verify the card before relying on it)` |
| not converged, HALT, no valid acceptance | `PRESENT: NOT CONVERGED (HALT <reason>, N of 3). Label this presentation NOT CONVERGED.` |
| CONTINUE | `PRESENT: NOT READY (CONTINUE, N of 3, round R)` |

` · DEGRADED-GROUNDING` is appended when grounding is degraded, then ` · SCOPE inferred`,
` · SCOPE legacy` or ` · SCOPE inferred/legacy` when the scope fell back (the sources whose rounds
decided the verdict, `SCOPE:` line above).

**Posture.** (`repo_manifest.py get` prints a string raw and every other value as JSON, and HEAD has
no mode that tells the two apart, so a manifest STRING `"null"` reads the same as a JSON null. Neither
is read as an absent key or as the lenient default: both exit 3, see below.) `gtm.present_gate` in the manifest of the repo that holds the LEDGER is `report` (the
default when the key, or the whole manifest, is absent) or `enforce`; any other value exits 3
(`unreadable: UNREADABLE present_gate: <value>`), a JSON null or the string `"null"` included
(omit the key for the `report` default). When the ledger is outside any repo, or in a repo
other than the cwd's, the cwd repo's posture is read too and the stricter one applies (`enforce`
beats `report`; no manifest counts as `report`). Under `report` every evaluable result exits 0 and
the PRESENT line is the label. Under `enforce`, or with `--require-converged` (which forces the same
gate for one run), the gate is active:

- the result is computed for the ledger's highest round of the mission only, from the default
  mission file only, and with the default round cap only (`DEFAULT_MAX_ROUNDS`; a larger one would
  turn a max_rounds HALT back into CONTINUE); a different `--round`, a `--mission-file` that is not
  the default file, or a different `--max-rounds` is refused: stdout `PRESENT: NOT READY (gate
  refuses --round/--mission-file/--max-rounds override)`, exit 5, nothing evaluated and nothing
  logged. `--max-rounds` below 1 is a usage error everywhere (argparse, exit 2);
- a result whose PRESENT line is NOT CONVERGED (without a valid acceptance) or NOT READY exits 5;
  CONVERGED and OPERATOR-ACCEPTED exit 0.

**Operator acceptance** is `presentation.operator_acceptance` in the mission file:
`{surface, card_id, answer_verbatim, answer_source, round, met_count_accepted, recorded_by, ts}`.
The evaluator checks SHAPE only (it cannot prove who wrote it; the dispatching session verifies the
card before presenting, see MISSION_SCHEMA.md). It is valid only when `surface` equals the ledger
repo's CURRENT `operator_input.kind`; `card_id` fits that kind (`github_issues` and
`decisions_json`: `#<digits>`; `decisions_markdown`: any non-empty string); `answer_verbatim` is
non-empty; `round` and `met_count_accepted` equal the current result (an acceptance goes stale the
moment either moves); `recorded_by == "dispatching-session"`; and `answer_source` is `"resolution"`
or (`github_issues` only) the URL of a comment on that same issue number in the ledger repo's
`github.repo` (an unreadable `github.repo` invalidates a URL source). It only ever applies to a
HALT that is not converged.

## Round validation — `current_round` is never trusted blindly

`current_round` (explicit or defaulted) must satisfy `1 <= current_round <= max round in the
mission's ledger rows`. An out-of-range value (`0`, a negative, one past the data) is refused
UNEVALUABLE naming the value and the valid range. Without this every round-scoped helper degraded
silently to "no rows -> clean", so `--round 0` could launder a real snowball HALT into a false
CONTINUE.

## Mission-scope enforcement — refuse without proof of scope

GTM-CONV-03's per-artifact/per-judge coverage half is useless if nothing supplies the mission's
scope: a one-seat, one-CONCUR ledger would report "3 of 3 met" over a sliver of the real scope.
`evaluate()` therefore REFUSES (UNEVALUABLE) unless the caller proves scope, via `mission_file` (a
path to the mission's own `<mission_id>.json`) or both `mandated_judges` and `artifact_ids`.
`require_scope` defaults to True. Pass `require_scope=False` only for deliberate isolation testing
of a single assertion; it is a greppable, nameable opt-out, never a silent default. The CLI always
passes a mission file (see below), so its coverage leg is never dead code.

### Mandated judges — one judge set PER ROUND

`artifact_ids` is `artifacts[].artifact_id` (a mission's artifact set does not vary per round).
The judge set is resolved PER ROUND, because the streak walks backwards and a round must be judged
against the seats that were actually mandated for THAT round, not the current round's. For each
round R the first applicable source wins:

1. `rounds[].mandated_judges` for R — a non-empty list of non-empty strings, written at round start
   by the dispatching session (never by the director, which holds no Write tool). An empty list or a
   JSON null counts as absent. A present-but-malformed value (not a list, or a non-string/blank
   entry) refuses the whole mission file rather than silently falling back to a weaker source.
2. Dispatches with `phase == "converge"` and `round == R` ("inferred").
3. Legacy rule: dispatches with `round == R`, plus dispatches carrying no `round` ("legacy").

Directly supplied `mandated_judges` (library callers) apply to every round, and a `mission_file`
takes precedence over them. A round with no judges under any source is never clean; if the CURRENT
round has none the result is UNEVALUABLE.

Sources 2 and 3 are fallbacks. `EvaluationResult.scope_fallbacks` records which of the rounds that
decided the verdict (the current round plus every counted streak round) fell back, and
`scope_line()` renders it as `SCOPE: inferred rounds [2, 3]; legacy rounds [1]` (either part is
omitted when empty; no line when nothing fell back), so a reader can see the convergence verdict
rested on an inferred judge set.

**Deliberate limit:** a fallback round that ENDS the streak (the first round walking backwards that
is not clean) is not named. That round only shortened the streak, so its judge set can make the
verdict more conservative but never more lenient; naming it would flag a fallback that did not
help the mission converge. The unsafe direction -- a fallback set that let a round count as clean
-- is always named.

## Eval log

`evaluate(eval_log_path=...)` appends one JSON line per call to that path: a real verdict logs
`status="evaluated"` with `mission_id`, `round`, `met_count`, `open_pairs`, `snowball`, `halt`,
`halt_reason`, `ts`; an UNEVALUABLE refusal logs `status="UNEVALUABLE"` with `mission_id`, `round`
(None when no round was resolved yet), `reason`, `ts`, and the verdict-only fields null. **The
library default is `eval_log_path=None`: library callers never log.** `now` is injectable so tests
need no real clock.

## Ledger path resolution (CLI only)

The CLI (`main`, below) takes the ledger path as `--ledger <path>`, never a positional argument
and never a hardcoded product-repo default. When `--ledger` is omitted, the CLI resolves it at
runtime by shelling out to `python3 ~/.claude/scripts/repo_manifest.py get gtm.missions_dir` (from
the caller's cwd) and appending `gtm_reviewed.jsonl` — never a literal path baked into this module.
A manifest-resolution failure (no manifest, no `gtm.missions_dir` key, cwd not inside a repo) is
fail-loud: the CLI prints the resolver's own stderr and exits non-zero rather than guessing a
path. `evaluate()` itself is unaffected by any of this — it always takes an explicit `ledger_path`
string and never resolves anything on its own; only `main()`'s argument parsing knows about the
manifest.

**Cwd independence (B1, 2026-09-09):** `repo_manifest.py get` already anchors a path-typed key
like `gtm.missions_dir` to the repo root, not the caller's cwd, before returning it — so the
resolved ledger path is correct regardless of which directory inside the repo the CLI is invoked
from. `_resolve_default_ledger_path` additionally re-anchors the returned value itself to `git
rev-parse --show-toplevel` if it is ever not already absolute, as a belt-and-braces guard against
a caller whose resolver path returns a still-relative value.

## CLI resolution order, flags and the eval log

Flags: `--ledger`, `--mission-id` (required), `--round`, `--mission-file`, `--max-rounds`
(default `DEFAULT_MAX_ROUNDS`), `--eval-log PATH`, `--require-converged`. Resolution runs in this order, so a failure at an
earlier step is reported before a later one is tried:

1. **The ledger** — `--ledger`, else the manifest default above (failure exits 3).
2. **The ledger's repo root and manifest** — `git -C <ledger dir> rev-parse --show-toplevel`, run
   with the repository-redirecting `GIT_*` variables scrubbed (so a git hook's `GIT_DIR` cannot
   point it at another repo) and the locale pinned to `LC_ALL=C LANG=C` (so git's message is the
   English one this step recognises, whatever locale the caller runs in). ONLY git's discovery
   failure, `not a git repository (or any of the parent directories)` (or `(or any parent up to
   mount point ...)`), means "the ledger is outside any repository". EVERY other git failure — a
   timeout, git missing, "dubious ownership", a bare repo, a broken worktree whose `.git` file
   points at a missing gitdir (`not a git repository: <gitdir>`) — exits 3 `unreadable`, because an
   indeterminate repository must not quietly drop the manifest settings that govern the run. The
   manifest there governs `gtm.eval_log_path` and `gtm.present_gate`, read with `python3 -I
   ~/.claude/scripts/repo_manifest.py get <key> --repo <root>` (isolated mode, so the caller's
   `PYTHON*` environment and user site cannot change what a policy key reads as). A ledger outside any repo, or a repo
   with no manifest or no such key, simply has no configured eval log. A manifest that EXISTS but
   cannot be read, or a key whose value is not a non-empty string, exits 3 with a message starting
   `unreadable`; it is never silently treated as "no manifest".
3. **The mission file** — `--mission-file`, else `<ledger dir>/<mission_id>.json` (the layout every
   existing mission follows). A missing or unreadable file is UNEVALUABLE (exit 2), never a skipped
   coverage check. A `--mission-id` that is empty or could name a path outside the ledger's
   directory (`../x`, `a/b`) cannot name that default file: with no `--mission-file` it is refused
   as UNEVALUABLE too (exit 2, logged when logging is on).

Eval log: `--eval-log` wins over the manifest's `gtm.eval_log_path`, which is anchored to the
ledger's repo root when relative. With neither, nothing is logged. UNEVALUABLE refusals are logged
too when logging is on. Before any verdict is computed, an eval-log path that IS the ledger (same
file by inode, so a symlink, hardlink or different spelling counts) is refused with exit 3
`unreadable: eval-log path is the ledger` — an eval-log line has no `artifact_id`/`judge`/`verdict`,
so appending one would make the dissent ledger unparseable for every later reader. An eval-log path
that is the mission file (the effective one: `--mission-file`, else the default) is refused the same
way, `unreadable: eval-log path is the mission file`, because a log line would corrupt the mission
JSON. A path that cannot be written exits 3 as well, rather than crashing mid-evaluation. The bare
word `null` is never taken as a path and never as "logging off": `--eval-log null` exits 3
(`unreadable: --eval-log was given the bare word null`), and a manifest `gtm.eval_log_path` that is
JSON null or the string `"null"` exits 3 too (`repo_manifest.py get` prints both as `null`, so the
two cannot be told apart). To turn logging off, omit the flag and remove the manifest key; to log to
a file really named `null`, write `./null`.

### Output order

On an evaluated result `main()` prints these lines to stdout, in this order, each only when it
applies: (1) `GTM convergence: N of 3 assertions met`; (2) `DEGRADED-GROUNDING: ...`; (3) the
`SCOPE: ...` line; (4) the `HALT (<reason>): ...` or `CONTINUE: ...` line; (5) the one `PRESENT: ...`
line (always, on every evaluable result), last so it is the final word. The summary line is
always first (callers match on `GTM convergence:` / `UNEVALUABLE:` leading stdout), and the SCOPE
line deliberately precedes the halt line: it qualifies the assertion count above it, so a reader
sees the caveat before the verdict it applies to. Both are built in `_output_lines`, the one place
output lines are assembled.

## Exit codes (CLI only; `evaluate()` itself never exits the process)

- **0** — the ledger was evaluated. This is returned regardless of how many of the 3 assertions
  were met, and whether or not the mission HALTed — check the printed `GTM convergence: N of 3
  assertions met` and halt lines for the actual verdict; exit 0 is "the evaluator ran," never
  "convergence was reached." Under the `report` posture (the default) every evaluable result is 0.
- **2** — `UNEVALUABLE`: the ledger was missing, empty, contained a malformed line, held zero
  rows for the given `--mission-id`, the `--mission-id` cannot name a mission file next to the
  ledger (and no `--mission-file` was given), the round was out of range, or the mission file was
  missing, malformed, for a different mission, or mandated no judges for the round. The reason is
  printed to stdout (as `UNEVALUABLE: <reason>`) AND to stderr, so an un-evaluable verdict can never
  be mistaken for success by a caller that only checks the exit status.
- **4** — the default ledger could not be resolved because `repo_manifest.py` reported
  `manifest-invalid` (its own exit 4), relayed verbatim with its stderr (only when `--ledger` is
  omitted; see `_resolve_default_ledger_path`).
- **5** — refused by the PRESENT gate (`enforce` posture or `--require-converged`): the PRESENT line
  is NOT CONVERGED without a valid acceptance, or NOT READY, or the run tried to override `--round`,
  `--mission-file` or `--max-rounds`. Distinct from 2 (the ledger could not be evaluated) and 3
  (set-up failure).
- **3** — the evaluation could not be SET UP. Distinct from exit 2: this is a failure to locate or
  configure the evaluation, not a failure of ledger content. These are all of its causes (a usage
  error in the arguments themselves is separate: argparse exits 2):
  - the default ledger could not be resolved (no manifest, no gtm.missions_dir key, or cwd not
    inside a git repository) — including an empty/whitespace-only gtm.missions_dir value (B1,
    2026-09-09, see `_resolve_default_ledger_path`);
  - the repo_manifest.py resolver could not run;
  - git could not determine the ledger's repository (step 2 above);
  - git could not determine the cwd's repository (read for the stricter `gtm.present_gate`);
  - the ledger repo's manifest (or the cwd repo's) is unreadable;
  - gtm.eval_log_path is not a non-empty string, or gtm.present_gate is neither report nor enforce;
  - gtm.present_gate is JSON null or the string "null", which cannot be told apart (it must be report or enforce; omit the key for the default);
  - --eval-log was given an empty path;
  - the eval-log path is the bare word null (--eval-log null, or a gtm.eval_log_path that is JSON null or the string "null", which cannot be told apart);
  - the eval-log path is the ledger or the mission file;
  - the eval log cannot be written.

  `EXIT_3_CAUSES` holds these exact phrases, `--help` is built from it, and a test pins that this
  docstring names each one.

  **Exit-code mapping from the resolver subprocess (B2, 2026-09-09):** `repo_manifest.py get`'s
  own contract only ever exits 3 or 4 on failure (see that script's `_resolve_repo`/`cmd_get`).
  Only those two codes are relayed verbatim (with the resolver's own stderr). Every other
  non-zero code the subprocess could produce — a missing/unexecutable script (the interpreter's
  own "can't open file" exit 2), a killed/signaled process, 127, or anything else that is not the
  resolver's own contract — is mapped to exit 3 here, with stderr `resolver-failed (<original
  code>): <stderr tail>`. This mapping exists specifically so a missing `repo_manifest.py` (which
  makes the interpreter exit 2) can never be relayed as this CLI's own exit 2, which is reserved
  for UNEVALUABLE (a ledger-content failure) and must never be confused with a resolver failure.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# Assertion identifiers — ALWAYS fully-qualified. Never emit the bare `CONV-0N` form anywhere in
# this module's output, docstrings, or the tests that exercise it.
GTM_CONV_01 = "GTM-CONV-01"
GTM_CONV_02 = "GTM-CONV-02"
GTM_CONV_03 = "GTM-CONV-03"
ASSERTION_IDS = (GTM_CONV_01, GTM_CONV_02, GTM_CONV_03)

# Mechanical termination — see the module docstring's "Mechanical termination" section.
DEFAULT_MAX_ROUNDS = 4
# The trailing streak of fully-converged, zero-open-dissent rounds (`_clean_streak_rounds`)
# required before a mission halts as "converged" instead of burning rounds until the cap or a
# snowball. A fixed module constant, not a CLI flag.
DEFAULT_MIN_CLEAN_ROUNDS = 2

HALT_SNOWBALL = "snowball"
HALT_MAX_ROUNDS = "max_rounds"
HALT_CONVERGED = "converged"

# Where a round's mandated-judge set came from — see "Mandated judges" in the module docstring.
# DECLARED/DIRECT are explicit proof of scope; INFERRED/LEGACY are fallbacks the SCOPE line names.
SCOPE_DECLARED = "declared"  # rounds[].mandated_judges
SCOPE_INFERRED = "inferred"  # dispatches with phase == "converge" for that round
SCOPE_LEGACY = "legacy"  # dispatches for that round, plus dispatches with no round
SCOPE_DIRECT = "direct"  # supplied by a library caller
SCOPE_NONE = "none"  # no judges under any source — the round is never clean
SCOPE_FALLBACK_SOURCES = (SCOPE_INFERRED, SCOPE_LEGACY)

# CLI exit codes. Everything that chooses an exit code goes through `_exit_code` / `main`.
EXIT_EVALUATED = 0
EXIT_UNEVALUABLE = 2
EXIT_RESOLVER_FAILURE = 3
EXIT_PRESENT_REFUSED = 5

# `gtm.present_gate` postures (see the module docstring's "PRESENT line, posture and gate").
PRESENT_GATE_REPORT = "report"
PRESENT_GATE_ENFORCE = "enforce"
PRESENT_GATE_VALUES = (PRESENT_GATE_REPORT, PRESENT_GATE_ENFORCE)

# What the PRESENT line says (`PresentVerdict.status`).
PRESENT_CONVERGED = "converged"
PRESENT_ACCEPTED = "operator-accepted"
PRESENT_NOT_CONVERGED = "not-converged"
PRESENT_NOT_READY = "not-ready"
# Printed (stdout) when the gate refuses a `--round` / `--mission-file` override; exit 5.
PRESENT_OVERRIDE_REFUSAL = (
    "PRESENT: NOT READY (gate refuses --round/--mission-file/--max-rounds override)"
)

# EVERY cause of exit 3, in the exact words the module docstring's "Exit codes" section and the
# CLI's `--help` both use (`--help` is built from this tuple; a test pins that the docstring names
# each one too). Add a new exit-3 path -> add it here and to the docstring, or that test fails.
EXIT_3_CAUSES = (
    "the default ledger could not be resolved (no manifest, no gtm.missions_dir key, or cwd not "
    "inside a git repository)",
    "the repo_manifest.py resolver could not run",
    "git could not determine the ledger's repository",
    "git could not determine the cwd's repository",
    "the ledger repo's manifest (or the cwd repo's) is unreadable",
    "gtm.eval_log_path is not a non-empty string, or gtm.present_gate is neither report nor enforce",
    'gtm.present_gate is JSON null or the string "null", which cannot be told apart (it must be report or enforce; omit the key for the default)',
    "--eval-log was given an empty path",
    'the eval-log path is the bare word null (--eval-log null, or a gtm.eval_log_path that is JSON null or the string "null", which cannot be told apart)',
    "the eval-log path is the ledger or the mission file",
    "the eval log cannot be written",
)

VALID_VERDICTS = {"CONCUR", "DISSENT"}
VALID_SEVERITIES = {"blocker", "major", "minor"}
REQUIRED_FIELDS = ("mission_id", "round", "artifact_id", "judge", "verdict", "severity", "ts")

DEGRADED_GROUNDING_THRESHOLD = 0.50  # >50% of DISSENTs with unresolvable-shaped evidence → DEGRADED

# "Looks like a real citation" heuristic (README's own worked example:
# "marketing/website/templates/index.html:384-546 cites the pre-09-04 ladder"). This is
# DELIBERATELY a separate, softer test from `_is_resolvable_evidence` (which only guards the
# hard parse-time reject of a truly empty evidence field). A DISSENT's `evidence` string is
# non-empty-resolvable (passes the parser) but may still be UNRESOLVABLE-SHAPED for
# DEGRADED-GROUNDING purposes when it reads as unattributed prose rather than something a human
# could actually go open and check — e.g. "this looks wrong" is non-empty but points at nothing
# checkable. A citation is considered "resolvable-shaped" when it contains at least one of:
#   - a URL (http:// or https://)
#   - a file-path-with-locator shape: a path segment containing "/" or a dotted extension,
#     optionally followed by ":<line>" or ":<line>-<line>" (matches the README's own example)
#   - a quoted excerpt attributed to a named source (a quoted span followed by an em/en-dash or
#     hyphen and a trailing source name, e.g. `"exact excerpt" - source_name`)
_URL_RE = re.compile(r"https?://\S+")
_FILE_LOCATOR_RE = re.compile(
    r"""
    (?:                                   # a plausible path segment
        [\w.\-]+/[\w./\-]+                # has at least one path separator, e.g. dir/file.ext
        | [\w\-]+\.[A-Za-z]{1,10}         # or a bare dotted filename, e.g. index.html
    )
    (?::\d+(?:-\d+)?)?                    # optional :line or :line-line locator
    """,
    re.VERBOSE,
)
_QUOTED_ATTRIBUTED_RE = re.compile(r"""["“][^"”]{3,}["”]\s*[-–—]\s*\S+""")


def _looks_like_resolvable_citation(evidence: str) -> bool:
    """Softer DEGRADED-GROUNDING heuristic — see module-level comment above. Called only on
    evidence strings that already passed `_is_resolvable_evidence` (i.e. are non-empty)."""
    return bool(
        _URL_RE.search(evidence)
        or _FILE_LOCATOR_RE.search(evidence)
        or _QUOTED_ATTRIBUTED_RE.search(evidence)
    )


class LedgerError(Exception):
    """Raised internally when the ledger cannot be evaluated; caught by evaluate() and turned
    into an UNEVALUABLE result. Never escapes to a caller as an uncaught exception during normal
    evaluate() use."""


class MissionFileError(Exception):
    """Raised internally when a mission file cannot be loaded or does not prove the scope needed
    to evaluate GTM-CONV-03's coverage check — a missing file, invalid JSON, a mission_id
    mismatch against the ledger's mission_id, a mission JSON missing its required
    `artifacts`/`dispatches` keys, or a malformed `rounds[].mandated_judges`. Caught by
    evaluate() and turned into an UNEVALUABLE result, same as LedgerError; never escapes to a
    caller as an uncaught exception during normal evaluate() use."""


class ResolverError(Exception):
    """Raised by the CLI's repo/manifest/eval-log helpers when the evaluation cannot be set up.
    `main()` prints the message to stderr and exits `EXIT_RESOLVER_FAILURE` (3). Every message it
    carries starts with `unreadable`. (The default-ledger resolver, `_resolve_default_ledger_path`,
    does NOT raise this: it prints its own `manifest-missing` / `key-missing` / `not-a-repo` /
    `resolver-failed` message and exits 3 itself.)"""


@dataclass
class LedgerRow:
    mission_id: str
    round: int
    artifact_id: str
    judge: str
    verdict: str
    severity: str
    ts: str
    cause_key: str | None = None
    evidence: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass
class EvaluationResult:
    evaluable: bool
    reason: str | None = None  # set when evaluable is False (the UNEVALUABLE reason)
    assertions: dict[str, bool] = field(default_factory=dict)  # GTM-CONV-0N -> met?
    degraded_grounding: bool = False
    degraded_grounding_ratio: float | None = None
    met_count: int = 0
    # Mechanical termination — always ledger-derived, never self-reported. All of these are
    # None/False/empty on an UNEVALUABLE result (there is no round to report a streak/halt about).
    round_count: int | None = None
    consecutive_clean_rounds: int | None = None
    snowball: bool = False
    halt: bool = False
    halt_reason: str | None = None
    # Rounds (ascending) whose judge set was a FALLBACK, keyed by source: {"inferred": [..],
    # "legacy": [..]}. Covers the current round plus every counted streak round. Empty when every
    # round used declared or directly supplied judges.
    scope_fallbacks: dict[str, list[int]] = field(default_factory=dict)
    # The stop knob `converged` is judged against; copied from `evaluate(min_clean_rounds=...)`.
    min_clean_rounds: int = DEFAULT_MIN_CLEAN_ROUNDS
    # `presentation.operator_acceptance` exactly as written in the mission file (None when absent
    # or when no mission file was used). Unvalidated: `_acceptance_is_valid` checks its shape.
    operator_acceptance: object = None

    @property
    def converged(self) -> bool:
        """`consecutive_clean_rounds >= min_clean_rounds and not snowball`, computed on its own,
        never read off `halt_reason` (which reports the round cap over a convergence that lands on
        it). False on an UNEVALUABLE result."""
        return (
            self.evaluable
            and (self.consecutive_clean_rounds or 0) >= self.min_clean_rounds
            and not self.snowball
        )

    def summary_line(self) -> str:
        if not self.evaluable:
            return f"UNEVALUABLE: {self.reason}"
        return f"GTM convergence: {self.met_count} of {len(ASSERTION_IDS)} assertions met"

    def halt_line(self) -> str:
        """The verbatim halt/continue line `main()` prints alongside `summary_line()` for an
        evaluable result. A HALT is a legitimate outcome of the mechanism, never reported quietly."""
        if not self.evaluable:
            return ""
        if self.halt:
            return (
                f"HALT ({self.halt_reason}): round {self.round_count}, "
                f"{self.consecutive_clean_rounds} consecutive clean round(s), "
                f"snowball={self.snowball}"
            )
        return (
            f"CONTINUE: round {self.round_count}, "
            f"{self.consecutive_clean_rounds} consecutive clean round(s), "
            f"snowball={self.snowball}"
        )

    def scope_line(self) -> str:
        """`SCOPE: inferred rounds [2, 3]; legacy rounds [1]` — names the rounds whose judge set
        fell back, by source; a part is omitted when it has no rounds. Empty string when nothing
        fell back (or the result is UNEVALUABLE)."""
        if not self.evaluable:
            return ""
        parts = [
            f"{source} rounds {sorted(self.scope_fallbacks[source])}"
            for source in SCOPE_FALLBACK_SOURCES
            if self.scope_fallbacks.get(source)
        ]
        return f"SCOPE: {'; '.join(parts)}" if parts else ""


def _parse_ledger_lines(lines: list[str]) -> list[LedgerRow]:
    """Parse every non-blank line as a ledger row. Raises LedgerError on the first problem found
    (malformed JSON, missing required field, invalid verdict/severity, a DISSENT with no
    resolvable evidence field, or a blocker-severity DISSENT with no `cause_key`) — this module
    never silently skips a bad line and continues as if the ledger were clean; a malformed line
    makes the whole evaluation UNEVALUABLE.
    """
    rows: list[LedgerRow] = []
    for i, raw_line in enumerate(lines, start=1):
        line = raw_line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError as exc:
            raise LedgerError(f"ledger line {i} is not valid JSON: {exc}") from exc
        if not isinstance(obj, dict):
            raise LedgerError(f"ledger line {i} is not a JSON object")
        missing = [f for f in REQUIRED_FIELDS if f not in obj]
        if missing:
            raise LedgerError(f"ledger line {i} missing required field(s): {', '.join(missing)}")
        verdict = obj["verdict"]
        if verdict not in VALID_VERDICTS:
            raise LedgerError(f"ledger line {i} has invalid verdict {verdict!r}")
        severity = obj["severity"]
        if severity not in VALID_SEVERITIES:
            raise LedgerError(f"ledger line {i} has invalid severity {severity!r}")
        evidence = obj.get("evidence")
        # Evidence-or-refuse (the schema's binding rule): a DISSENT with no resolvable evidence
        # field is rejected at parse time — never silently counted as a valid dissent.
        if verdict == "DISSENT" and not _is_resolvable_evidence(evidence):
            raise LedgerError(
                f"ledger line {i} is a DISSENT with no resolvable evidence field "
                "(evidence must be a non-empty string)"
            )
        cause_key = obj.get("cause_key")
        # cause_key-or-refuse for blocker-severity DISSENTs only: GTM-CONV-01's recurrence check
        # (_zero_recurring_blocker_causes) can only ever see a blocker as "recurring" via its
        # cause_key — a blocker DISSENT with no cause_key is invisible to that check and would
        # silently downgrade a real recurring blocker to a false "not recurring". Major/minor
        # severities and CONCUR verdicts are unaffected; they never feed that check.
        if (
            verdict == "DISSENT"
            and severity == "blocker"
            and not (isinstance(cause_key, str) and cause_key.strip())
        ):
            raise LedgerError(
                f"ledger line {i} is a blocker-severity DISSENT with no cause_key "
                "(required so GTM-CONV-01's recurrence check can see it)"
            )
        try:
            round_no = int(obj["round"])
        except (TypeError, ValueError) as exc:
            raise LedgerError(f"ledger line {i} has a non-integer round: {obj['round']!r}") from exc
        rows.append(
            LedgerRow(
                mission_id=str(obj["mission_id"]),
                round=round_no,
                artifact_id=str(obj["artifact_id"]),
                judge=str(obj["judge"]),
                verdict=verdict,
                severity=severity,
                ts=str(obj["ts"]),
                cause_key=cause_key,
                evidence=evidence,
                raw=obj,
            )
        )
    if not rows:
        raise LedgerError("ledger contains no parseable rows (empty after parsing)")
    return rows


def _is_resolvable_evidence(evidence: Any) -> bool:
    return isinstance(evidence, str) and evidence.strip() != ""


def _load_ledger_rows(ledger_path: str) -> list[LedgerRow]:
    if not os.path.exists(ledger_path):
        raise LedgerError(f"ledger file does not exist: {ledger_path}")
    with open(ledger_path, encoding="utf-8") as f:
        content = f.read()
    if content.strip() == "":
        raise LedgerError(f"ledger file is empty: {ledger_path}")
    return _parse_ledger_lines(content.splitlines())


def _open_dissent_pairs(rows: list[LedgerRow]) -> set[tuple[str, str]]:
    """Return the set of (artifact_id, judge) pairs whose LATEST row (by round, then ledger
    order within a round) is a DISSENT — i.e. currently open. A pair with no later CONCUR after
    its most recent DISSENT is open; a pair whose latest row is CONCUR is closed (whether or not
    it ever dissented earlier)."""
    latest_by_pair: dict[tuple[str, str], LedgerRow] = {}
    # Rely on stable input ordering (ledger append order) as the tiebreak within a round; sort
    # primarily by round so a later round's row always wins over an earlier one regardless of
    # file order.
    for idx, row in enumerate(rows):
        key = (row.artifact_id, row.judge)
        row._order = idx  # type: ignore[attr-defined]
        existing = latest_by_pair.get(key)
        if existing is None:
            latest_by_pair[key] = row
        else:
            existing_order = getattr(existing, "_order", -1)
            if (row.round, idx) >= (existing.round, existing_order):
                latest_by_pair[key] = row
    return {key for key, row in latest_by_pair.items() if row.verdict == "DISSENT"}


def _zero_recurring_blocker_causes(rows: list[LedgerRow], current_round: int) -> bool:
    """GTM-CONV-01: zero blocker-severity DISTINCT RECURRING cause_keys, window=1 (the current
    round only, but "recurring" is judged against the ledger's round history up to and including
    the current round — a cause_key that was open-blocker in an earlier round AND is still an
    open blocker dissent in the current round is "recurring"; a cause_key appearing as a blocker
    for the first time in the current round is not yet "recurring").

    Concretely: for every cause_key that has an OPEN (per _open_dissent_pairs, evaluated against
    rows up to `current_round`) blocker-severity dissent as of the current round, check whether
    that same cause_key also had an open blocker-severity dissent in some STRICTLY EARLIER round.
    If any cause_key satisfies both, GTM-CONV-01 is NOT met (a recurring blocker exists in the
    window). A cause_key with no recorded value (None) never counts as "the same" as another None
    — an un-clustered finding cannot recur by construction.
    """
    rows_upto = [r for r in rows if r.round <= current_round]
    open_pairs = _open_dissent_pairs(rows_upto)
    open_blocker_rows = [
        r
        for r in rows_upto
        if (r.artifact_id, r.judge) in open_pairs
        and r.verdict == "DISSENT"
        and r.severity == "blocker"
    ]
    # For each open blocker pair, take its OWN latest DISSENT row's round (the round the currently
    # open blocker was most recently reasserted) and cause_key.
    latest_open_blocker_by_pair: dict[tuple[str, str], LedgerRow] = {}
    for idx, row in enumerate(open_blocker_rows):
        key = (row.artifact_id, row.judge)
        row._order = idx  # type: ignore[attr-defined]
        existing = latest_open_blocker_by_pair.get(key)
        if existing is None or (row.round, idx) > (existing.round, getattr(existing, "_order", -1)):
            latest_open_blocker_by_pair[key] = row

    # Now, for cause_key recurrence: gather, per cause_key, the set of rounds in which it appeared
    # as an open-as-of-current-round blocker dissent (using the pair-level latest row's round as
    # "when this pair's open blocker was last asserted" is not enough alone — recurrence means the
    # SAME cause_key was already flagged blocker in an earlier round too, possibly via a different
    # artifact/judge pair or the same pair re-dissenting).
    cause_rounds: dict[str, set[int]] = {}
    for r in rows_upto:
        if r.verdict == "DISSENT" and r.severity == "blocker" and r.cause_key:
            cause_rounds.setdefault(r.cause_key, set()).add(r.round)

    currently_open_causes = {
        r.cause_key for r in latest_open_blocker_by_pair.values() if r.cause_key
    }
    for cause_key in currently_open_causes:
        rounds_seen = cause_rounds.get(cause_key, set())
        earlier_rounds = {rd for rd in rounds_seen if rd < current_round}
        if earlier_rounds:
            return False  # recurring blocker cause_key found
    return True


def _zero_fix_caused_regressions(rows: list[LedgerRow], current_round: int) -> bool:
    """GTM-CONV-02: no (artifact_id, judge) pair that recorded CONCUR in round N-1 has a NEW
    DISSENT recorded against it in round N (N = current_round)."""
    prev_round = current_round - 1
    if prev_round < 1:
        return True  # no prior round exists; nothing could have regressed
    concurred_prev: set[tuple[str, str]] = {
        (r.artifact_id, r.judge) for r in rows if r.round == prev_round and r.verdict == "CONCUR"
    }
    dissented_current: set[tuple[str, str]] = {
        (r.artifact_id, r.judge)
        for r in rows
        if r.round == current_round and r.verdict == "DISSENT"
    }
    regressions = concurred_prev & dissented_current
    return len(regressions) == 0


def _mandated_judges_and_zero_open(
    rows: list[LedgerRow],
    current_round: int,
    mandated_judges: AbstractSet[str] | None,
    artifact_ids: AbstractSet[str] | None,
) -> bool:
    """GTM-CONV-03: every mandated judge returned a verdict for every in-scope artifact in the
    current round, AND zero open DISSENT pairs remain anywhere in the ledger.

    If `mandated_judges` or `artifact_ids` is None/empty, that half of the check is skipped (the
    caller did not specify a scope) — but the zero-open-dissents half ALWAYS applies regardless,
    since it is the #nnnn-shaped guarantee and must never be bypassable by omitting scope
    parameters.
    """
    if mandated_judges and artifact_ids:
        current_round_rows = [r for r in rows if r.round == current_round]
        covered: set[tuple[str, str]] = {(r.artifact_id, r.judge) for r in current_round_rows}
        for artifact_id in artifact_ids:
            for judge in mandated_judges:
                if (artifact_id, judge) not in covered:
                    return False

    open_pairs = _open_dissent_pairs(rows)
    return len(open_pairs) == 0


def _degraded_grounding(rows: list[LedgerRow], current_round: int) -> tuple[bool, float | None]:
    """Compute the DEGRADED-GROUNDING flag for the current round: a round is DEGRADED-GROUNDING
    when strictly more than 50% of its DISSENT rows carry evidence that is non-empty (so it
    passed the hard parse-time evidence-or-refuse gate) but does not look like a resolvable
    citation — see `_looks_like_resolvable_citation` for the exact shape test (a URL, a
    file-path-with-locator, or a quoted excerpt attributed to a named source).

    This is DELIBERATELY a two-tier evidence bar: "a DISSENT with no resolvable evidence is
    refused at parse time" refers to the HARD floor — a truly empty/blank evidence field, still
    enforced unchanged by `_parse_ledger_lines`. "A round with >50% of DISSENTs lacking resolvable
    evidence is marked DEGRADED-GROUNDING" refers to this SOFTER bar — evidence that exists and
    parses fine, but reads as unattributed prose ("this looks off") rather than something a reader
    could actually go open and check. Because the hard floor and the soft bar are different tests,
    a normally parsed ledger (via `_parse_ledger_lines`, which never accepts empty evidence) can
    still genuinely trip this flag on the soft bar."""
    current_round_dissents = [
        r for r in rows if r.round == current_round and r.verdict == "DISSENT"
    ]
    if not current_round_dissents:
        return False, None
    unresolvable = sum(
        1
        for r in current_round_dissents
        if not (_is_resolvable_evidence(r.evidence) and _looks_like_resolvable_citation(r.evidence))
    )
    ratio = unresolvable / len(current_round_dissents)
    return ratio > DEGRADED_GROUNDING_THRESHOLD, ratio


def _open_pairs_count_as_of(rows: list[LedgerRow], round_no: int) -> int:
    """Count of (artifact_id, judge) pairs open (per `_open_dissent_pairs`) as of `round_no` —
    i.e. evaluated against only the rows with `round <= round_no`. round_no <= 0 has no rows to
    evaluate and reports zero open pairs (there is no round 0)."""
    if round_no <= 0:
        return 0
    rows_upto = [r for r in rows if r.round <= round_no]
    if not rows_upto:
        return 0
    return len(_open_dissent_pairs(rows_upto))


@dataclass(frozen=True)
class _RoundScope:
    """One round's mandated-judge set and where it came from (a `SCOPE_*` constant)."""

    judges: frozenset[str]
    source: str


@dataclass
class _Scope:
    """Proven mission scope for GTM-CONV-03's coverage leg.

    `artifact_ids` is the same for every round. The judge set is per round: `for_round` applies
    the precedence in the module docstring's "Mandated judges" section. A scope built from
    directly supplied judges (`direct_judges`) uses that one set for every round."""

    artifact_ids: frozenset[str]
    declared: dict[int, frozenset[str]] = field(default_factory=dict)
    # (agent_type, phase, round) per dispatches[] entry; phase and round are kept exactly as
    # written in the file because both are optional there.
    dispatches: tuple[tuple[str, object, object], ...] = ()
    direct_judges: frozenset[str] | None = None
    # `presentation.operator_acceptance` as written (unvalidated); None when absent.
    operator_acceptance: object = None

    def for_round(self, round_no: int) -> _RoundScope:
        if self.direct_judges is not None:
            return _RoundScope(self.direct_judges, SCOPE_DIRECT)
        declared = self.declared.get(round_no)
        if declared:
            return _RoundScope(declared, SCOPE_DECLARED)
        inferred = frozenset(
            agent
            for agent, phase, dispatch_round in self.dispatches
            if phase == "converge" and dispatch_round == round_no
        )
        if inferred:
            return _RoundScope(inferred, SCOPE_INFERRED)
        # A dispatch with no `round` field applies to every round: the schema documents `round`
        # as optional, and excluding such a dispatch would silently under-mandate coverage.
        legacy = frozenset(
            agent
            for agent, _phase, dispatch_round in self.dispatches
            if dispatch_round is None or dispatch_round == round_no
        )
        if legacy:
            return _RoundScope(legacy, SCOPE_LEGACY)
        return _RoundScope(frozenset(), SCOPE_NONE)


def _round_fully_converged(
    rows: list[LedgerRow],
    round_no: int,
    mandated_judges: AbstractSet[str] | None,
    artifact_ids: AbstractSet[str] | None,
) -> bool:
    """Whether `round_no` itself was a clean round: all three GTM-CONV assertions met AND zero
    open dissent pairs, evaluated as of that round. GTM-CONV-03 already implies zero open pairs
    (see `_mandated_judges_and_zero_open`), but `consecutive_clean_rounds` checks both explicitly
    rather than relying on that coupling — a future change to GTM-CONV-03's definition must not
    silently break the streak computation.

    A round with no ledger rows at all is never "clean" — there is nothing to have converged.
    """
    rows_upto = [r for r in rows if r.round <= round_no]
    if not any(r.round == round_no for r in rows_upto):
        return False
    conv01 = _zero_recurring_blocker_causes(rows_upto, round_no)
    conv02 = _zero_fix_caused_regressions(rows_upto, round_no)
    conv03 = _mandated_judges_and_zero_open(rows_upto, round_no, mandated_judges, artifact_ids)
    met_count = sum(1 for v in (conv01, conv02, conv03) if v)
    zero_open = _open_pairs_count_as_of(rows, round_no) == 0
    return met_count == len(ASSERTION_IDS) and zero_open


def _clean_streak_rounds(
    rows: list[LedgerRow], current_round: int, scope: _Scope | None
) -> list[int]:
    """The rounds in the trailing clean streak, newest first, counting backwards from
    `current_round`. Each round is judged against ITS OWN judge set (`scope.for_round`), not the
    current round's. Stops at the first round that is not fully converged, or that has no
    mandated judges under any source (a round whose coverage can never be proven is never clean),
    or when `round` drops below 1. `scope=None` (a deliberate `require_scope=False` isolation
    call) skips the coverage leg, as `_mandated_judges_and_zero_open` does."""
    streak: list[int] = []
    round_no = current_round
    while round_no >= 1:
        judges: AbstractSet[str] | None = None
        artifact_ids: AbstractSet[str] | None = None
        if scope is not None:
            judges = scope.for_round(round_no).judges
            artifact_ids = scope.artifact_ids
            if not judges:
                break
        if not _round_fully_converged(rows, round_no, judges, artifact_ids):
            break
        streak.append(round_no)
        round_no -= 1
    return streak


def _scope_fallbacks(
    scope: _Scope | None, streak_rounds: list[int], current_round: int
) -> dict[str, list[int]]:
    """Which of the rounds that decided the verdict (the current round plus every counted streak
    round) used a fallback judge set, keyed by source and sorted ascending."""
    if scope is None:
        return {}
    fallbacks: dict[str, list[int]] = {}
    for round_no in sorted({current_round, *streak_rounds}):
        source = scope.for_round(round_no).source
        if source in SCOPE_FALLBACK_SOURCES:
            fallbacks.setdefault(source, []).append(round_no)
    return fallbacks


def _compute_snowball(rows: list[LedgerRow], current_round: int) -> bool:
    """True when the open-dissent-pair count as of `current_round` is strictly greater than the
    count as of the immediately prior round. False when there is no prior round to compare
    against (`current_round <= 1`)."""
    if current_round <= 1:
        return False
    return _open_pairs_count_as_of(rows, current_round) > _open_pairs_count_as_of(
        rows, current_round - 1
    )


def _resolve_halt(
    round_count: int,
    snowball: bool,
    max_rounds: int,
    consecutive_clean_rounds: int,
    min_clean_rounds: int,
) -> tuple[bool, str | None]:
    """Three mechanical stop knobs, checked in this precedence order:

    1. **Snowball** — the most actionable signal (regressions accumulating faster than they
       close); always wins when true, even over a round that also happens to be at the cap or
       converged.
    2. **max_rounds** — the hard round cap, an evaluator-level safety backstop that must fire even
       over a currently-converged round (a round can look clean on its own three assertions while
       the mission as a whole has simply run too long).
    3. **converged** — `consecutive_clean_rounds >= min_clean_rounds` halts with
       `halt_reason="converged"`. Checked LAST, so a mission that is both stably converged AND at
       the round cap reports the cap (the more urgent "we ran out of budget" signal), and one that
       is converged but ALSO snowballing (a contradictory ledger state — a snowballing round
       cannot also be a clean round per `_round_fully_converged`, but the precedence still needs a
       defined answer) reports the snowball.
    """
    if snowball:
        return True, HALT_SNOWBALL
    if round_count >= max_rounds:
        return True, HALT_MAX_ROUNDS
    if consecutive_clean_rounds >= min_clean_rounds:
        return True, HALT_CONVERGED
    return False, None


def _append_eval_log(
    eval_log_path: str,
    *,
    mission_id: str,
    round_no: int | None,
    met_count: int | None,
    open_pairs: int | None,
    snowball: bool | None,
    halt: bool | None,
    halt_reason: str | None,
    now: datetime,
    status: str = "evaluated",
    reason: str | None = None,
) -> None:
    """Append one JSON line to the eval-log ledger. The directory is created if missing.

    Called on BOTH a real verdict AND an UNEVALUABLE refusal — refusals are interesting telemetry
    (they are exactly the false-convergence-bypass class this module exists to prevent), never
    silently dropped from the log. `status` distinguishes the two shapes: `"evaluated"` (the
    default, a real verdict — `met_count`/`open_pairs`/`snowball`/`halt`/`halt_reason` are all
    populated, `reason` is None) vs `"UNEVALUABLE"` (a refusal — those five fields are None since
    there is no round to report them about, and `reason` carries the refusal's own message)."""
    parent = os.path.dirname(eval_log_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    record = {
        "mission_id": mission_id,
        "round": round_no,
        "status": status,
        "met_count": met_count,
        "open_pairs": open_pairs,
        "snowball": snowball,
        "halt": halt,
        "halt_reason": halt_reason,
        "reason": reason,
        "ts": now.astimezone(timezone.utc).isoformat(),
    }
    with open(eval_log_path, "a", encoding="utf-8") as f:
        f.write(json.dumps(record) + "\n")


def _unevaluable(
    reason: str,
    round_hint: int | None,
    *,
    mission_id: str,
    eval_log_path: str | None,
    now: datetime,
) -> EvaluationResult:
    """The one UNEVALUABLE exit path, shared by `evaluate()` and the CLI: a refusal is real
    telemetry, not a silent no-op — it is appended to the eval log (when logging is on) the same
    as an evaluable result, just with no met_count/open_pairs/snowball/halt data (there is no
    round to report those about)."""
    if eval_log_path is not None:
        _append_eval_log(
            eval_log_path,
            mission_id=mission_id,
            round_no=round_hint,
            met_count=None,
            open_pairs=None,
            snowball=None,
            halt=None,
            halt_reason=None,
            now=now,
            status="UNEVALUABLE",
            reason=reason,
        )
    return EvaluationResult(evaluable=False, reason=reason)


def _parse_declared_judges(obj: dict[str, Any], mission_file: str) -> dict[int, frozenset[str]]:
    """Read `rounds[].mandated_judges` (source 1 of the precedence) into {round: judges}.

    Lenient about the shape of `rounds` itself (real mission files carry many other per-round
    keys, and a `rounds` that is not a list simply declares nothing), strict about a
    `mandated_judges` that IS present: a null or absent key and an empty list count as "not
    declared", but any other value that is not a list of non-empty strings — or one sitting on an
    entry without an integer `round` — refuses the whole file (never coerced, never silently
    falling back to a weaker source). Several entries for one round are unioned, the stricter
    reading."""
    declared: dict[int, frozenset[str]] = {}
    rounds = obj.get("rounds")
    if not isinstance(rounds, list):
        return declared
    for entry in rounds:
        if not isinstance(entry, dict) or entry.get("mandated_judges") is None:
            continue
        entry_round = entry.get("round")
        if not isinstance(entry_round, int) or isinstance(entry_round, bool):
            raise MissionFileError(
                f"mission file {mission_file} has a 'rounds' entry with 'mandated_judges' but a "
                f"non-integer 'round': {entry_round!r}"
            )
        names = entry["mandated_judges"]
        if not isinstance(names, list) or not all(
            isinstance(name, str) and name.strip() for name in names
        ):
            raise MissionFileError(
                f"mission file {mission_file} round {entry_round} 'mandated_judges' must be a "
                f"list of non-empty strings: {names!r}"
            )
        if names:
            declared[entry_round] = declared.get(entry_round, frozenset()) | frozenset(names)
    return declared


def _load_mission_file(mission_file: str, ledger_mission_id: str) -> _Scope:
    """Load `mission_file` and build the mission's proven scope for GTM-CONV-03's coverage check.

    - `artifact_ids` = the full set of `artifacts[].artifact_id` (a mission's in-scope artifact
      set does not vary per round; the schema has no per-round artifact list).
    - judges are resolved PER ROUND by `_Scope.for_round` from `rounds[].mandated_judges`,
      `dispatches[]` (converge phase, then the legacy rule); see the module docstring's
      "Mandated judges" section.

    Raises MissionFileError (caught by evaluate(), turned into UNEVALUABLE) on: a missing file, a
    file that is not valid JSON, a JSON value that is not an object, a `mission_id` in the file
    that does not match the ledger's `mission_id` being evaluated, a file missing its required
    `artifacts` or `dispatches` keys, a non-string/blank `artifact_id` or `agent_type`, an empty
    `artifacts` list, or a malformed `rounds[].mandated_judges`.
    """
    if not os.path.exists(mission_file):
        raise MissionFileError(f"mission file does not exist: {mission_file}")
    try:
        with open(mission_file, encoding="utf-8") as f:
            content = f.read()
    except (OSError, UnicodeDecodeError) as exc:
        raise MissionFileError(f"mission file {mission_file} is not readable: {exc}") from exc
    try:
        obj = json.loads(content)
    except json.JSONDecodeError as exc:
        raise MissionFileError(f"mission file {mission_file} is not valid JSON: {exc}") from exc
    if not isinstance(obj, dict):
        raise MissionFileError(f"mission file {mission_file} is not a JSON object")

    file_mission_id = obj.get("mission_id")
    if file_mission_id != ledger_mission_id:
        raise MissionFileError(
            f"mission file {mission_file} has mission_id {file_mission_id!r}, "
            f"which does not match the mission being evaluated ({ledger_mission_id!r})"
        )

    if "artifacts" not in obj:
        raise MissionFileError(f"mission file {mission_file} is missing required key 'artifacts'")
    if "dispatches" not in obj:
        raise MissionFileError(f"mission file {mission_file} is missing required key 'dispatches'")

    artifacts = obj["artifacts"]
    if not isinstance(artifacts, list):
        raise MissionFileError(f"mission file {mission_file} 'artifacts' must be a list")
    artifact_ids: set[str] = set()
    for entry in artifacts:
        if not isinstance(entry, dict) or "artifact_id" not in entry:
            raise MissionFileError(
                f"mission file {mission_file} has an 'artifacts' entry missing 'artifact_id'"
            )
        artifact_id = entry["artifact_id"]
        # Require a genuine non-empty string, never str()-coerce. Coercing a non-string (e.g.
        # `null`) would silently turn a malformed entry into the literal string "None" — a
        # fail-OPEN edge case where a contrived None-named artifact row could satisfy coverage for
        # an artifact that was never actually declared, rather than refusing the malformed file.
        if not (isinstance(artifact_id, str) and artifact_id.strip()):
            raise MissionFileError(
                f"mission file {mission_file} has an 'artifacts' entry with a non-string or "
                f"empty 'artifact_id': {artifact_id!r}"
            )
        artifact_ids.add(artifact_id)

    dispatches = obj["dispatches"]
    if not isinstance(dispatches, list):
        raise MissionFileError(f"mission file {mission_file} 'dispatches' must be a list")
    dispatch_records: list[tuple[str, object, object]] = []
    for entry in dispatches:
        if not isinstance(entry, dict) or "agent_type" not in entry:
            raise MissionFileError(
                f"mission file {mission_file} has a 'dispatches' entry missing 'agent_type'"
            )
        agent_type = entry["agent_type"]
        # Same rationale as artifact_id above.
        if not (isinstance(agent_type, str) and agent_type.strip()):
            raise MissionFileError(
                f"mission file {mission_file} has a 'dispatches' entry with a non-string or "
                f"empty 'agent_type': {agent_type!r}"
            )
        dispatch_records.append((agent_type, entry.get("phase"), entry.get("round")))

    if not artifact_ids:
        raise MissionFileError(f"mission file {mission_file} has an empty 'artifacts' list")

    presentation = obj.get("presentation")
    return _Scope(
        artifact_ids=frozenset(artifact_ids),
        declared=_parse_declared_judges(obj, mission_file),
        dispatches=tuple(dispatch_records),
        operator_acceptance=(
            presentation.get("operator_acceptance") if isinstance(presentation, dict) else None
        ),
    )


def evaluate(
    ledger_path: str,
    mission_id: str,
    current_round: int | None = None,
    mandated_judges: set[str] | None = None,
    artifact_ids: set[str] | None = None,
    mission_file: str | None = None,
    max_rounds: int = DEFAULT_MAX_ROUNDS,
    min_clean_rounds: int = DEFAULT_MIN_CLEAN_ROUNDS,
    eval_log_path: str | None = None,
    now: datetime | None = None,
    require_scope: bool = True,
) -> EvaluationResult:
    """Evaluate GTM-CONV-01/02/03 against the ledger at `ledger_path`, for the single mission
    identified by `mission_id`.

    **`mission_id` is REQUIRED, not optional.** The ledger at `ledger_path` is a SINGLE SHARED
    FILE across every GTM mission the department has ever run (per `MISSION_SCHEMA.md`'s
    "Dissent ledger" section) — rows for unrelated concurrent or historical missions live in the
    same file, interleaved by append order. Every row is filtered to `row.mission_id ==
    mission_id` immediately after parsing and BEFORE any of the four assertion helpers ever sees
    the row list — none of `_open_dissent_pairs`, `_zero_recurring_blocker_causes`,
    `_zero_fix_caused_regressions`, `_mandated_judges_and_zero_open`, or `_degraded_grounding` may
    ever be handed a row belonging to a different mission. `round`, `judge`, and `artifact_id`
    values are NOT globally unique across missions (a judge name is a shared seat name; an
    artifact_id like "spec-004" is plausibly sequential per-mission) — without this filter, a
    wholly unrelated mission's rows can silently flip this mission's convergence verdict in
    either direction, exactly the #nnnn-class failure this module exists to prevent.

    `current_round` defaults to the highest round number present in the (already
    mission-filtered) ledger rows. Whatever value it resolves to (explicit or defaulted) MUST fall
    within `[1, max(row.round for row in the mission-filtered rows)]` — an out-of-range
    `current_round` is refused UNEVALUABLE naming the value and the valid range, never silently
    evaluated against an empty or wrong-shaped row window.

    `mandated_judges` and `artifact_ids` scope GTM-CONV-03's per-artifact/per-judge coverage
    check (see `_mandated_judges_and_zero_open`); the zero-open-dissents half of GTM-CONV-03
    always applies regardless of whether these are supplied. `mission_file` derives the scope from
    the mission's own JSON instead, per round (see the module docstring's "Mandated judges"
    section); when given, it takes precedence over any directly supplied
    `mandated_judges`/`artifact_ids` — passing both is almost certainly a caller bug, and the file
    is authoritative.

    **`require_scope` (default `True`) — refuse without proof of scope, at the LIBRARY level.**
    Scope is proven by supplying EITHER `mission_file`, OR both `mandated_judges` and
    `artifact_ids`. When `require_scope` is True and neither was supplied, `evaluate()` REFUSES
    with `evaluable=False` and a reason naming the missing proof, rather than silently degrading
    to a coverage-blind verdict (a one-seat, one-CONCUR ledger would otherwise report "3 of 3
    assertions met"). Pass `require_scope=False` ONLY for deliberate isolation testing of a
    single GTM-CONV-0N assertion — never as a way to get a real mission evaluation without proving
    scope.

    **Eval log.** `eval_log_path` defaults to None: a library caller NEVER logs unless it names a
    path. With a path, one line is appended per call (see `_append_eval_log`), an UNEVALUABLE
    result included. `now` is the timestamp for that line — defaults to real UTC time; tests
    inject a fixed value. `min_clean_rounds` (default `DEFAULT_MIN_CLEAN_ROUNDS`) is the third
    mechanical stop knob — see `_resolve_halt` for its precedence against snowball/max_rounds.

    Returns an EvaluationResult with `evaluable=False` and a `reason` string (never a silent
    "met") on any missing/empty/malformed ledger, an out-of-range `current_round`, a mission file
    that fails to load or mandates no judges for the current round, missing scope proof under
    `require_scope=True`, or when the ledger parses cleanly but contains zero rows for the given
    `mission_id`. On an evaluable result the termination fields (`round_count`,
    `consecutive_clean_rounds`, `snowball`, `halt`, `halt_reason`) and `scope_fallbacks` are
    computed from the ledger and mission file, never self-reported.
    """
    if now is None:
        now = datetime.now(timezone.utc)

    def _uneval_and_log(reason: str, round_hint: int | None) -> EvaluationResult:
        return _unevaluable(
            reason, round_hint, mission_id=mission_id, eval_log_path=eval_log_path, now=now
        )

    if require_scope and mission_file is None and not (mandated_judges and artifact_ids):
        return _uneval_and_log(
            "mission scope not proven: pass mission_file, or both mandated_judges and "
            "artifact_ids, or set require_scope=False for deliberate isolation testing",
            None,
        )

    try:
        all_rows = _load_ledger_rows(ledger_path)
    except LedgerError as exc:
        return _uneval_and_log(str(exc), None)

    rows = [r for r in all_rows if r.mission_id == mission_id]
    if not rows:
        return _uneval_and_log(f"no rows for mission {mission_id}", None)

    max_round_in_ledger = max(r.round for r in rows)
    if current_round is None:
        current_round = max_round_in_ledger
    elif not (1 <= current_round <= max_round_in_ledger):
        return _uneval_and_log(
            f"current_round {current_round!r} is out of range: ledger holds rounds "
            f"1..{max_round_in_ledger} for mission {mission_id}",
            current_round,
        )

    scope: _Scope | None = None
    if mission_file is not None:
        try:
            scope = _load_mission_file(mission_file, mission_id)
        except MissionFileError as exc:
            return _uneval_and_log(str(exc), current_round)
        if not scope.for_round(current_round).judges:
            return _uneval_and_log(
                f"mission file {mission_file} mandates no judges for round {current_round} "
                "(no rounds[].mandated_judges entry, no converge-phase dispatch for that round, "
                "and no dispatch for that round or without a round)",
                current_round,
            )
    elif mandated_judges and artifact_ids:
        scope = _Scope(
            artifact_ids=frozenset(artifact_ids), direct_judges=frozenset(mandated_judges)
        )

    current_judges = scope.for_round(current_round).judges if scope is not None else None
    current_artifacts = scope.artifact_ids if scope is not None else None

    conv01 = _zero_recurring_blocker_causes(rows, current_round)
    conv02 = _zero_fix_caused_regressions(rows, current_round)
    conv03 = _mandated_judges_and_zero_open(rows, current_round, current_judges, current_artifacts)

    degraded, ratio = _degraded_grounding(rows, current_round)

    assertions = {GTM_CONV_01: conv01, GTM_CONV_02: conv02, GTM_CONV_03: conv03}
    met_count = sum(1 for v in assertions.values() if v)

    streak_rounds = _clean_streak_rounds(rows, current_round, scope)
    consecutive_clean = len(streak_rounds)
    snowball = _compute_snowball(rows, current_round)
    halt, halt_reason = _resolve_halt(
        current_round, snowball, max_rounds, consecutive_clean, min_clean_rounds
    )
    open_pairs = _open_pairs_count_as_of(rows, current_round)

    if eval_log_path is not None:
        _append_eval_log(
            eval_log_path,
            mission_id=mission_id,
            round_no=current_round,
            met_count=met_count,
            open_pairs=open_pairs,
            snowball=snowball,
            halt=halt,
            halt_reason=halt_reason,
            now=now,
        )

    return EvaluationResult(
        evaluable=True,
        assertions=assertions,
        degraded_grounding=degraded,
        degraded_grounding_ratio=ratio,
        met_count=met_count,
        round_count=current_round,
        consecutive_clean_rounds=consecutive_clean,
        snowball=snowball,
        halt=halt,
        halt_reason=halt_reason,
        scope_fallbacks=_scope_fallbacks(scope, streak_rounds, current_round),
        min_clean_rounds=min_clean_rounds,
        operator_acceptance=scope.operator_acceptance if scope is not None else None,
    )


def _resolve_default_ledger_path() -> str:
    """Resolve the default `--ledger` path by shelling out to `repo_manifest.py get
    gtm.missions_dir` from the caller's cwd, then appending `gtm_reviewed.jsonl`.

    Never guesses or hardcodes a product-repo path. On any resolution failure (no manifest, no
    `gtm.missions_dir` key — including an empty/whitespace-only value, B1, see below — cwd not
    inside a repo, script missing), this prints a diagnostic to this process's stderr and exits
    with code 3 — fail loud, never a silent fallback. Only the resolver subprocess's own
    contract codes (3, 4) are relayed as-is with its own stderr; any other resolver-subprocess
    exit (B2, see below) is remapped to 3 with a `resolver-failed (<code>): <stderr tail>`
    message rather than being relayed verbatim.

    **Belt-and-braces cwd guard (B1, 2026-09-09):** `repo_manifest.py get` anchors a path-typed
    manifest key (`gtm.missions_dir` included) to the resolved repo root before printing it, so
    the normal path is already cwd-independent. This guard exists only for the case where the
    resolver's stdout is, for whatever reason, still relative when this process reads it (e.g. an
    older/patched resolver, or a caller pointing `CLAUDE_DIR` at a shim) — silently trusting a
    relative value here would re-anchor it against *this process's* cwd instead of the repo root,
    reproducing exactly the bug this guard is closing. If the returned path is not absolute, it is
    anchored to `git rev-parse --show-toplevel` (list-form subprocess, no shell, explicit
    `cwd=os.getcwd()` and `timeout=30` — F3, 2026-09-09, symmetric with `repo_manifest.py`'s own
    `_resolve_repo`) run from the caller's cwd; if THAT also fails (cwd not inside a repo, or the
    git invocation times out), this exits with code 3 and reason `not-a-repo` (or `not-a-repo (git
    timeout)` on a timeout) rather than silently resolving against cwd.
    """
    claude_dir = Path(os.environ.get("CLAUDE_DIR") or "~/.claude").expanduser()
    resolver = claude_dir / "scripts" / "repo_manifest.py"
    try:
        result = subprocess.run(
            [sys.executable, str(resolver), "get", "gtm.missions_dir"],
            capture_output=True,
            text=True,
        )
    except OSError as exc:
        print(f"manifest-missing: could not run {resolver}: {exc}", file=sys.stderr)
        sys.exit(3)
    if result.returncode != 0:
        # `repo_manifest.py get` only ever exits 3 (not-a-repo / manifest-missing / key-missing)
        # or 4 (its own contract; see that script's `_resolve_repo`/`cmd_get`) on a genuine
        # resolution failure. Anything else — a missing/unexecutable script (the interpreter's
        # own "can't open file" exit 2), a signal, 127, or any other code — is NOT the resolver
        # reporting its contract; it is this CLI's own subprocess invocation failing in some way
        # the resolver never speaks. Exit 2 is reserved for UNEVALUABLE (main()'s own ledger-
        # content failure) and must never be silently relayed here as if it meant that. Map every
        # non-contract code to exit 3 with a distinguishing stderr message; only relay the
        # resolver's own stderr verbatim when it actually used one of its own contract codes.
        if result.returncode in (3, 4):
            sys.stderr.write(result.stderr)
            sys.exit(result.returncode)
        stderr_tail = result.stderr.strip().splitlines()[-1] if result.stderr.strip() else ""
        print(
            f"resolver-failed ({result.returncode}): {stderr_tail}",
            file=sys.stderr,
        )
        sys.exit(3)
    missions_dir = result.stdout.strip()
    if not missions_dir:
        # `repo_manifest.py get` exits 0 with an empty stdout when the manifest key resolves to
        # an empty (or whitespace-only) string — a distinct outcome from `key-missing` (which
        # exits non-zero and is already handled above). An empty value is never a usable ledger
        # directory; falling through to a relative "gtm_reviewed.jsonl" would resolve against
        # THIS process's cwd rather than the repo root, exactly the B1 bug (a caller running from
        # `<repo>/sub` with a planted ledger there silently evaluated the wrong file and reported
        # a false convergence verdict). Treat it identically to a missing key.
        print("key-missing: gtm.missions_dir (empty)", file=sys.stderr)
        sys.exit(3)
    if not os.path.isabs(missions_dir):
        try:
            toplevel = subprocess.run(
                ["git", "rev-parse", "--show-toplevel"],
                cwd=os.getcwd(),
                capture_output=True,
                text=True,
                timeout=30,
            )
        except subprocess.TimeoutExpired:
            print("not-a-repo (git timeout): git rev-parse did not return within 30s", file=sys.stderr)
            sys.exit(3)
        except OSError as exc:
            print(f"not-a-repo: could not run git rev-parse: {exc}", file=sys.stderr)
            sys.exit(3)
        if toplevel.returncode != 0 or not toplevel.stdout.strip():
            print("not-a-repo: cwd is not inside a git repository", file=sys.stderr)
            sys.exit(3)
        missions_dir = str(Path(toplevel.stdout.strip()) / missions_dir)
    return str(Path(missions_dir) / "gtm_reviewed.jsonl")


# --- CLI: ledger repo / manifest resolution -------------------------------------------------------
#
# `_resolve_default_ledger_path` above is the ONLY place that resolves the default ledger (from the
# caller's cwd). Everything below resolves what is governed by the repo that holds the LEDGER, which
# is not necessarily the cwd's repo (an explicit `--ledger` can point anywhere).

# Variables that would redirect `git -C <dir>` to a different repository than <dir> (a git hook
# runs with GIT_DIR / GIT_INDEX_FILE set). Discovery-limiting ones are deliberately kept.
_GIT_ENV_KEEP = frozenset({"GIT_CEILING_DIRECTORIES", "GIT_DISCOVERY_ACROSS_FILESYSTEM"})
_SUBPROCESS_TIMEOUT_S = 30

MANIFEST_OK = "ok"
MANIFEST_MISSING = "manifest-missing"
MANIFEST_KEY_MISSING = "key-missing"
MANIFEST_UNREADABLE = "unreadable"


# The ONE git message that means "this directory is not inside a repository": git's discovery
# failure, `fatal: not a git repository (or any of the parent directories): .git` (or `(or any
# parent up to mount point /)` at a filesystem boundary). It is deliberately NOT the looser
# "not a git repository": a broken worktree (a `.git` file pointing at a missing gitdir) says
# `fatal: not a git repository: <gitdir>` -- a repository that exists but cannot be read, which
# must fail loud rather than be read as "outside any repo".
_NOT_IN_A_REPO_MARKER = "not a git repository (or any"


def _git_env() -> dict[str, str]:
    """The environment for the ledger-repo `git` call: the caller's, minus every
    repository-redirecting `GIT_*` variable, with the locale pinned to `C`.

    The pin matters because `_ledger_repo_root` recognises "outside any repository" by git's
    English message; under a translated locale (e.g. `de_DE`) git says something else, and an
    outside-a-repo ledger would be misread as a git failure (or, worse, the recognised-message
    check could be matched by an unrelated translation). `LC_ALL` overrides every other locale
    variable, including `LANGUAGE`."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_") or k in _GIT_ENV_KEEP}
    env["LC_ALL"] = "C"
    env["LANG"] = "C"
    return env


def _ledger_repo_root(ledger_path: str) -> Path | None:
    """The git work-tree root that holds the ledger, or None when the ledger is not inside one
    (including a ledger whose directory does not exist yet: that is reported as UNEVALUABLE by
    `evaluate()`, not as a resolver failure). See `_repo_root_of_dir` for the failure rules."""
    return _repo_root_of_dir(Path(ledger_path).parent, "the ledger")


def _repo_root_of_dir(ledger_dir: Path, holder: str) -> Path | None:
    """The git work-tree root that holds `ledger_dir`, or None when it is not inside one (or does
    not exist). `holder` names what the directory belongs to ("the ledger", "the working
    directory") in the error messages.

    ONLY git's discovery failure (`_NOT_IN_A_REPO_MARKER`) means "outside a repository". Every
    other git failure -- git missing, a timeout, "dubious ownership", a bare repo, a broken
    worktree -- raises ResolverError (`unreadable`, exit 3) rather than being read as "no
    repository": an indeterminate repo must not quietly drop the manifest settings that govern
    this evaluation."""
    if not ledger_dir.is_dir():
        return None
    try:
        proc = subprocess.run(
            ["git", "-C", str(ledger_dir), "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
            errors="replace",  # a path with undecodable bytes in git's stderr must not crash us
            timeout=_SUBPROCESS_TIMEOUT_S,
            env=_git_env(),
        )
    except subprocess.TimeoutExpired as exc:
        raise ResolverError(
            f"unreadable: git rev-parse did not return within {_SUBPROCESS_TIMEOUT_S}s for "
            f"{ledger_dir}"
        ) from exc
    except OSError as exc:
        raise ResolverError(f"unreadable: could not run git rev-parse: {exc}") from exc
    if proc.returncode == 0:
        top = proc.stdout.strip()
        return Path(top) if top else None
    if _NOT_IN_A_REPO_MARKER in proc.stderr:
        return None
    tail = proc.stderr.strip().splitlines()[-1] if proc.stderr.strip() else ""
    raise ResolverError(
        f"unreadable: could not determine the repository holding {holder} "
        f"(git exit {proc.returncode}): {tail}"
    )


def _manifest_get(repo_root: Path, key: str) -> tuple[str, str]:
    """Read one manifest key with `python3 -I ~/.claude/scripts/repo_manifest.py get <key> --repo
    <root>`. Returns (status, detail): `MANIFEST_OK` with the printed value; `MANIFEST_MISSING` /
    `MANIFEST_KEY_MISSING` with the resolver's stderr; or `MANIFEST_UNREADABLE` with a reason —
    the resolver's own `manifest-invalid` (exit 4), or `resolver-failed (<code>)` for anything the
    resolver's contract never speaks (a missing script, a signal, a timeout). Never raises."""
    claude_dir = Path(os.environ.get("CLAUDE_DIR") or "~/.claude").expanduser()
    resolver = claude_dir / "scripts" / "repo_manifest.py"
    try:
        proc = subprocess.run(
            # `-I` (isolated mode): this reads POLICY keys (`gtm.present_gate`, the acceptance
            # surface), so the caller's PYTHON* variables and user site must not be able to change
            # what the resolver prints.
            [sys.executable, "-I", str(resolver), "get", key, "--repo", str(repo_root)],
            capture_output=True,
            text=True,
            timeout=_SUBPROCESS_TIMEOUT_S,
        )
    except subprocess.TimeoutExpired:
        return (
            MANIFEST_UNREADABLE,
            f"resolver-failed (timeout): no answer in {_SUBPROCESS_TIMEOUT_S}s",
        )
    except OSError as exc:
        return MANIFEST_UNREADABLE, f"resolver-failed: could not run {resolver}: {exc}"
    stderr = proc.stderr.strip()
    if proc.returncode == 0:
        return MANIFEST_OK, proc.stdout.rstrip("\n")
    if proc.returncode == 3 and stderr.startswith(MANIFEST_MISSING):
        return MANIFEST_MISSING, stderr
    if proc.returncode == 3 and stderr.startswith(MANIFEST_KEY_MISSING):
        return MANIFEST_KEY_MISSING, stderr
    if proc.returncode == 4:
        return MANIFEST_UNREADABLE, stderr
    tail = stderr.splitlines()[-1] if stderr else ""
    return MANIFEST_UNREADABLE, f"resolver-failed ({proc.returncode}): {tail}"


_NULL_WORD = "null"
_NULL_WORD_MESSAGE = (
    'unreadable: {source} the bare word null, which is neither a log path nor "logging off" '
    "(a manifest's JSON null and its string \"null\" print identically, so they cannot be told "
    "apart). To disable logging omit --eval-log and remove gtm.eval_log_path; to log to a file "
    "really named null, write ./null"
)


def _is_non_string_json(text: str) -> bool:
    """`repo_manifest.py get` prints a string value raw but any other JSON value (null, a number,
    a list, an object) JSON-encoded. True when `text` parses as a non-string JSON value, so a
    `null` or `5` in the manifest is not mistaken for a path literally named "null" or "5"."""
    try:
        return not isinstance(json.loads(text), str)
    except ValueError:
        return False


def _resolve_eval_log_path(cli_flag: str | None, ledger_path: str) -> str | None:
    """The eval-log path for this CLI run: `--eval-log` beats the ledger repo's
    `gtm.eval_log_path` (anchored to that repo's root when relative); with neither, None (nothing
    is logged). The ledger repo's manifest is read even when the flag is given, so an unreadable
    manifest is never silently ignored. Raises ResolverError (-> exit 3) when that manifest exists
    but cannot be read, or when the key is not a non-empty string and the flag does not override
    it."""
    repo_root = _ledger_repo_root(ledger_path)
    manifest_value: str | None = None
    if repo_root is not None:
        status, detail = _manifest_get(repo_root, "gtm.eval_log_path")
        if status == MANIFEST_UNREADABLE:
            raise ResolverError(f"unreadable: {detail}")
        if status == MANIFEST_OK:
            manifest_value = detail
    if cli_flag is not None:
        if not cli_flag.strip():
            raise ResolverError("unreadable: --eval-log was given an empty path")
        if cli_flag.strip() == _NULL_WORD:
            raise ResolverError(_NULL_WORD_MESSAGE.format(source="--eval-log was given"))
        return cli_flag
    if manifest_value is None or repo_root is None:
        return None
    if manifest_value.strip() == _NULL_WORD:
        raise ResolverError(_NULL_WORD_MESSAGE.format(source="gtm.eval_log_path is"))
    if not manifest_value.strip() or _is_non_string_json(manifest_value):
        raise ResolverError(
            f"unreadable: gtm.eval_log_path must be a non-empty string, got {manifest_value!r}"
        )
    if os.path.isabs(manifest_value):
        return manifest_value
    return os.path.normpath(str(repo_root / manifest_value))


def _read_present_gate(repo_root: Path | None) -> str:
    """`gtm.present_gate` of the repo at `repo_root`: `report` when there is no repo, no manifest
    or no such key; `report` or `enforce` as written. A manifest that cannot be read, or a value
    that is neither (a JSON null and the string "null" print identically and are refused, never
    read as an absent key), raises ResolverError (-> exit 3): a posture that cannot be read must not be
    guessed as the lenient one."""
    if repo_root is None:
        return PRESENT_GATE_REPORT
    status, detail = _manifest_get(repo_root, "gtm.present_gate")
    if status in (MANIFEST_MISSING, MANIFEST_KEY_MISSING):
        return PRESENT_GATE_REPORT
    if status == MANIFEST_UNREADABLE:
        raise ResolverError(f"unreadable: {detail}")
    if detail == _NULL_WORD:
        raise ResolverError(
            'unreadable: UNREADABLE present_gate: null (gtm.present_gate is JSON null or the string '
            '"null", which cannot be told apart; it must be '
            f"{PRESENT_GATE_REPORT!r} or {PRESENT_GATE_ENFORCE!r}, and omitting the key gives the "
            f"default {PRESENT_GATE_REPORT!r})"
        )
    if detail in PRESENT_GATE_VALUES:
        return detail
    raise ResolverError(
        f"unreadable: UNREADABLE present_gate: {detail} (gtm.present_gate must be "
        f"{PRESENT_GATE_REPORT!r} or {PRESENT_GATE_ENFORCE!r})"
    )


def _resolve_present_gate(ledger_root: Path | None) -> str:
    """The posture for this run: the ledger repo's `gtm.present_gate`, and, when the cwd is in a
    different repo (or the ledger is outside every repo), the cwd repo's too -- the STRICTER of the
    two applies (`enforce` beats `report`; no manifest counts as `report`), so running from
    another repo cannot loosen a repo's gate. An unreadable or invalid value in EITHER manifest
    raises ResolverError."""
    posture = _read_present_gate(ledger_root)
    try:
        cwd = Path.cwd()
    except OSError:
        return posture
    cwd_root = _repo_root_of_dir(cwd, "the working directory")
    if cwd_root is None:
        return posture
    if ledger_root is not None and os.path.realpath(cwd_root) == os.path.realpath(ledger_root):
        return posture
    if _read_present_gate(cwd_root) == PRESENT_GATE_ENFORCE:
        return PRESENT_GATE_ENFORCE
    return posture


def _refuse_mission_file_as_eval_log(eval_log_path: str, mission_file: str) -> None:
    """Raise ResolverError (-> exit 3) when the eval log IS the mission file: a log line appended
    to the mission JSON would corrupt it for every later reader."""
    if _same_file(eval_log_path, mission_file):
        raise ResolverError(
            f"unreadable: eval-log path is the mission file ({mission_file}); evaluation "
            "records must go to a separate file"
        )


def _highest_round(ledger_path: str, mission_id: str) -> int | None:
    """The highest round the ledger holds for `mission_id`, or None when the ledger cannot be
    read or holds no rows for it (`evaluate()` then reports that as UNEVALUABLE)."""
    try:
        rows = _load_ledger_rows(ledger_path)
    except LedgerError:
        return None
    rounds = [row.round for row in rows if row.mission_id == mission_id]
    return max(rounds) if rounds else None


def _default_mission_file(ledger_path: str, mission_id: str) -> str | None:
    """The mission file used when `--mission-file` is omitted: `<ledger dir>/<mission_id>.json`,
    the layout every existing mission follows. Returns None when the mission id is empty or could
    name a path outside the ledger's directory, so the default can never point anywhere but a
    sibling of the ledger. The caller turns None into an UNEVALUABLE result (exit 2, logged when
    logging is on): a mission id that cannot name a mission file is a ledger-content problem, not
    a resolver failure."""
    if not mission_id or mission_id in (".", "..") or mission_id != os.path.basename(mission_id):
        return None
    return str(Path(ledger_path).parent / f"{mission_id}.json")


def _same_file(first: str, second: str) -> bool:
    """Whether two paths name the same file: by inode when both exist (so a symlink, a hardlink
    or a different spelling of one path is caught), otherwise by fully resolved path."""
    try:
        return os.path.samefile(first, second)
    except OSError:
        return os.path.realpath(first) == os.path.realpath(second)


def _refuse_ledger_as_eval_log(eval_log_path: str, ledger_path: str) -> None:
    """Raise ResolverError (-> exit 3) when the eval log IS the ledger. Eval-log lines have no
    `artifact_id`/`judge`/`verdict`, so appending one to the dissent ledger would make every
    later read of it fail to parse: the next evaluation would be UNEVALUABLE, and the director's
    appender would refuse the file."""
    if _same_file(eval_log_path, ledger_path):
        raise ResolverError(
            f"unreadable: eval-log path is the ledger ({ledger_path}); evaluation records must "
            "go to a separate file"
        )


def _ensure_log_writable(eval_log_path: str) -> None:
    """Fail BEFORE evaluating when the eval log cannot be written, instead of crashing with a
    traceback after the verdict is already computed. Creates the directory and the (empty) file,
    exactly what the first `_append_eval_log` would do anyway."""
    try:
        parent = os.path.dirname(eval_log_path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(eval_log_path, "a", encoding="utf-8"):
            pass
    except OSError as exc:
        raise ResolverError(f"unreadable: cannot write eval log {eval_log_path}: {exc}") from exc


# --- CLI: output and exit code (each chosen in exactly one place) ---------------------------------


@dataclass(frozen=True)
class PresentVerdict:
    """What the one `PRESENT:` line says: `status` is a `PRESENT_*` constant, `line` the text."""

    status: str
    line: str


# `card_id` shape per `operator_input.kind`; None = any non-empty string.
_NUMBERED_CARD = re.compile(r"#[0-9]+")
_CARD_ID_PATTERNS: dict[str, re.Pattern[str] | None] = {
    "github_issues": _NUMBERED_CARD,
    "decisions_json": _NUMBERED_CARD,
    "decisions_markdown": None,
}
_COMMENT_URL = re.compile(
    r"https://github\.com/([^/\s]+/[^/\s]+)/issues/([0-9]+)#issuecomment-[0-9]+"
)
ACCEPTANCE_RECORDED_BY = "dispatching-session"


def _is_plain_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _acceptance_is_valid(
    acceptance: object,
    result: EvaluationResult,
    surface: str | None,
    github_repo: str | None = None,
) -> bool:
    """Whether `presentation.operator_acceptance` has the required SHAPE for this result (see the
    module docstring). `surface` is the ledger repo's CURRENT `operator_input.kind` (None when it
    cannot be read -- nothing then binds the acceptance, so it is invalid). Shape only: the
    evaluator cannot prove who wrote it; the dispatching session verifies the card. `github_repo` is
    the ledger repo's `github.repo` (None when unreadable): a comment-URL `answer_source` must be on
    that repo AND that issue number, so an unreadable repo invalidates a URL source."""
    if not isinstance(acceptance, dict) or surface is None:
        return False
    if acceptance.get("surface") != surface or surface not in _CARD_ID_PATTERNS:
        return False
    card_id = acceptance.get("card_id")
    if not isinstance(card_id, str) or not card_id.strip():
        return False
    card_pattern = _CARD_ID_PATTERNS[surface]
    if card_pattern is not None and not card_pattern.fullmatch(card_id):
        return False
    answer = acceptance.get("answer_verbatim")
    if not isinstance(answer, str) or not answer.strip():
        return False
    if not _is_plain_int(acceptance.get("round")) or acceptance["round"] != result.round_count:
        return False
    accepted_count = acceptance.get("met_count_accepted")
    if not _is_plain_int(accepted_count) or accepted_count != result.met_count:
        return False
    if acceptance.get("recorded_by") != ACCEPTANCE_RECORDED_BY:
        return False
    source = acceptance.get("answer_source")
    if source == "resolution":
        return True
    if surface != "github_issues" or not isinstance(source, str):
        return False
    comment = _COMMENT_URL.fullmatch(source)
    return (
        comment is not None
        and github_repo is not None
        and comment.group(1).lower() == github_repo.strip().lower()
        and comment.group(2) == card_id[1:]
    )


def _present_suffixes(result: EvaluationResult) -> str:
    """` · DEGRADED-GROUNDING` and ` · SCOPE inferred/legacy`, in that order, each only when it
    applies. The SCOPE suffix names the fallback sources that decided the verdict."""
    suffix = ""
    if result.degraded_grounding:
        suffix += " \u00b7 DEGRADED-GROUNDING"
    sources = [src for src in SCOPE_FALLBACK_SOURCES if result.scope_fallbacks.get(src)]
    if sources:
        suffix += " \u00b7 SCOPE " + "/".join(sources)
    return suffix


def _present_verdict(
    result: EvaluationResult, surface: str | None = None, github_repo: str | None = None
) -> PresentVerdict:
    """The one PRESENT line for an EVALUABLE `result`. `surface` is the ledger repo's current
    `operator_input.kind` and `github_repo` the ledger repo's `github.repo`, needed only to accept an
    operator acceptance (a None surface: none can be valid).
    Converged is `result.converged`, independent of the HALT order."""
    total = len(ASSERTION_IDS)
    suffix = _present_suffixes(result)
    if result.converged:
        return PresentVerdict(
            PRESENT_CONVERGED,
            f"PRESENT: CONVERGED ({result.met_count} of {total}, "
            f"{result.consecutive_clean_rounds} clean rounds){suffix}",
        )
    if not result.halt:
        return PresentVerdict(
            PRESENT_NOT_READY,
            f"PRESENT: NOT READY (CONTINUE, {result.met_count} of {total}, "
            f"round {result.round_count}){suffix}",
        )
    acceptance = result.operator_acceptance
    if _acceptance_is_valid(acceptance, result, surface, github_repo) and isinstance(
        acceptance, dict
    ):
        return PresentVerdict(
            PRESENT_ACCEPTED,
            f"PRESENT: NOT CONVERGED, OPERATOR-ACCEPTED ({acceptance['surface']} card "
            f"{acceptance['card_id']}, round {result.round_count}, {result.met_count} of {total}; "
            f"verify the card before relying on it){suffix}",
        )
    return PresentVerdict(
        PRESENT_NOT_CONVERGED,
        f"PRESENT: NOT CONVERGED (HALT {result.halt_reason}, {result.met_count} of {total}). "
        f"Label this presentation NOT CONVERGED.{suffix}",
    )


def _output_lines(result: EvaluationResult, present: PresentVerdict | None = None) -> list[str]:
    """Every line the CLI prints to stdout for `result`, in order. The summary line is always
    first (callers rely on `GTM convergence:` / `UNEVALUABLE:` leading stdout) and, on an evaluable
    result, the single PRESENT line is last. `present` defaults to the verdict with no operator
    acceptance bound (no `operator_input.kind` known)."""
    lines = [result.summary_line()]
    if not result.evaluable:
        return lines
    if result.degraded_grounding:
        lines.append(
            f"DEGRADED-GROUNDING: {result.degraded_grounding_ratio:.0%} of this round's DISSENTs "
            "lack resolvable evidence"
        )
    scope_line = result.scope_line()
    if scope_line:
        lines.append(scope_line)
    lines.append(result.halt_line())
    lines.append((present or _present_verdict(result)).line)
    return lines


def _exit_code(
    result: EvaluationResult, *, gated: bool = False, present: PresentVerdict | None = None
) -> int:
    """The CLI exit code for an evaluated-or-refused `result` (resolver failures exit 3 earlier,
    inside `main`). `gated` (the `enforce` posture or `--require-converged`) turns a PRESENT line of
    NOT CONVERGED or NOT READY into exit 5; CONVERGED and OPERATOR-ACCEPTED stay 0."""
    if not result.evaluable:
        return EXIT_UNEVALUABLE
    if gated and (present or _present_verdict(result)).status in (
        PRESENT_NOT_CONVERGED,
        PRESENT_NOT_READY,
    ):
        return EXIT_PRESENT_REFUSED
    return EXIT_EVALUATED


def _manifest_string(repo_root: Path | None, key: str) -> str | None:
    """A manifest string value, or None when it cannot be read (no repo, no manifest, no such key,
    unreadable, or empty). Used for the keys an operator acceptance is bound to:
    `operator_input.kind` (the surface) and `github.repo` (the repo a comment URL must be on)."""
    if repo_root is None:
        return None
    status, detail = _manifest_get(repo_root, key)
    if status == MANIFEST_OK and detail.strip():
        return detail.strip()
    return None


def _gate_refuses_override(
    round_arg: int | None,
    mission_file_arg: str | None,
    max_rounds_arg: int,
    mission_id: str,
    ledger_path: str,
    default_mission_file: str | None,
) -> bool:
    """Whether the active PRESENT gate refuses this run: `--max-rounds` other than
    `DEFAULT_MAX_ROUNDS` (a larger cap would turn a max_rounds HALT back into CONTINUE),
    `--round` other than the ledger's highest
    round for the mission, or `--mission-file` naming anything but the default file (by inode, so a
    symlink or another spelling of the default is not an override). With no readable rows there is
    no highest round to compare, and `evaluate()` reports the ledger as UNEVALUABLE instead."""
    if max_rounds_arg != DEFAULT_MAX_ROUNDS:
        return True
    if round_arg is not None:
        highest = _highest_round(ledger_path, mission_id)
        if highest is not None and round_arg != highest:
            return True
    if mission_file_arg is not None:
        if default_mission_file is None or not _same_file(mission_file_arg, default_mission_file):
            return True
    return False


def _positive_int(text: str) -> int:
    """argparse `type` for `--max-rounds`: an integer >= 1 (a usage error, exit 2, otherwise)."""
    import argparse

    try:
        value = int(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"invalid int value: {text!r}") from exc
    if value < 1:
        raise argparse.ArgumentTypeError(f"must be >= 1, got {value}")
    return value


def main(argv: list[str] | None = None) -> int:
    """CLI entry point — see the module docstring for the resolution order and exit codes.

    The coverage check can never be skipped from here: a mission file is ALWAYS passed to
    `evaluate()` (`--mission-file`, else `<ledger dir>/<mission-id>.json`), so a missing or
    unreadable one is UNEVALUABLE (exit 2) rather than a coverage-blind verdict. A mission id that
    cannot name a file next to the ledger (and no `--mission-file`) is refused the same way
    without calling `evaluate()`."""
    import argparse

    parser = argparse.ArgumentParser(
        description=(
            "GTM mission convergence evaluator (GTM-CONV-01/02/03). "
            "Exit codes: 0 = evaluated (regardless of how many of the 3 assertions were met — "
            "see the printed summary and halt lines for the actual verdict); 2 = UNEVALUABLE "
            "(missing, empty, or malformed ledger, zero rows for the given --mission-id, a "
            "--mission-id that cannot name a mission file, an out-of-range --round, or a "
            "missing/unreadable mission file — never mistakable for a successful evaluation by a "
            "caller checking exit status alone); "
            "3 = the evaluation could not be set up, for any of: " + "; ".join(EXIT_3_CAUSES) + "; "
            "4 = the repo manifest resolver reported manifest-invalid while resolving the default "
            "ledger (relayed verbatim); "
            "5 = refused by the PRESENT gate (the ledger repo's gtm.present_gate is enforce, or "
            "--require-converged was given): the PRESENT line is NOT CONVERGED without a valid "
            "operator acceptance, or NOT READY, or --round / --mission-file / --max-rounds tried to "
            "override the ledger's highest round, the default mission file or the default "
            "round cap. Every evaluable run prints "
            "exactly one PRESENT: line (CONVERGED, NOT CONVERGED with OPERATOR-ACCEPTED when an "
            "acceptance is valid, or NOT READY); under the default report posture the exit code "
            "is 0 for all of them."
        )
    )
    parser.add_argument(
        "--ledger",
        default=None,
        help=(
            "Path to gtm_reviewed.jsonl. When omitted, resolved at runtime from the repo "
            "manifest's gtm.missions_dir (python3 ~/.claude/scripts/repo_manifest.py get "
            "gtm.missions_dir) — never a hardcoded product-repo default."
        ),
    )
    parser.add_argument(
        "--mission-id",
        required=True,
        help=(
            "Mission id to evaluate (REQUIRED — the ledger is a single shared file across all "
            "GTM missions; rows for other mission_ids are always excluded)."
        ),
    )
    parser.add_argument(
        "--round", type=int, default=None, help="Round to evaluate (default: max round in ledger)"
    )
    parser.add_argument(
        "--mission-file",
        default=None,
        help=(
            "Path to the mission's own <mission_id>.json, which proves the mission's scope "
            "(artifacts, mandated judges). Default: <ledger dir>/<mission-id>.json. A missing or "
            "unreadable file is UNEVALUABLE (exit 2): GTM-CONV-03's coverage check is never "
            "skipped."
        ),
    )
    parser.add_argument(
        "--max-rounds",
        type=_positive_int,
        default=DEFAULT_MAX_ROUNDS,
        help=(
            "Round count at which the evaluator HALTs regardless of convergence "
            f"(default: {DEFAULT_MAX_ROUNDS})."
        ),
    )
    parser.add_argument(
        "--eval-log",
        default=None,
        metavar="PATH",
        help=(
            "Append one JSON line per evaluation (UNEVALUABLE refusals included) to PATH. "
            "Overrides the ledger repo manifest's gtm.eval_log_path; with neither, nothing is "
            "logged. The bare word null is refused (exit 3), never read as a path or as off; "
            "write ./null for a file of that name."
        ),
    )
    parser.add_argument(
        "--require-converged",
        action="store_true",
        help=(
            "Apply the PRESENT gate for this run whatever gtm.present_gate says: only the "
            "ledger's highest round, the default mission file and the default --max-rounds are "
            "accepted (an override is refused, exit 5), and a PRESENT line of NOT CONVERGED (without a valid operator "
            "acceptance) or NOT READY exits 5."
        ),
    )
    args = parser.parse_args(argv)

    ledger_path = args.ledger if args.ledger is not None else _resolve_default_ledger_path()
    default_mission_file = _default_mission_file(ledger_path, args.mission_id)
    mission_file = args.mission_file if args.mission_file is not None else default_mission_file
    try:
        ledger_root = _ledger_repo_root(ledger_path)
        eval_log_path = _resolve_eval_log_path(args.eval_log, ledger_path)
        # Always read and validate the posture, even under --require-converged: an invalid
        # value exits 3 whatever the flag says.
        posture = _resolve_present_gate(ledger_root)
        gated = args.require_converged or posture == PRESENT_GATE_ENFORCE
        if eval_log_path is not None:
            _refuse_ledger_as_eval_log(eval_log_path, ledger_path)
            if mission_file is not None:
                _refuse_mission_file_as_eval_log(eval_log_path, mission_file)
    except ResolverError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_RESOLVER_FAILURE

    if gated and _gate_refuses_override(
        args.round,
        args.mission_file,
        args.max_rounds,
        args.mission_id,
        ledger_path,
        default_mission_file,
    ):
        print(PRESENT_OVERRIDE_REFUSAL)
        return EXIT_PRESENT_REFUSED

    try:
        if eval_log_path is not None:
            _ensure_log_writable(eval_log_path)
    except ResolverError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_RESOLVER_FAILURE

    if mission_file is None:
        # No --mission-file and an id that cannot name one next to the ledger: a refusal of THIS
        # mission (exit 2, logged when logging is on), not a failure to set the evaluation up.
        result = _unevaluable(
            f"--mission-id {args.mission_id!r} cannot name a mission file next to the ledger; "
            "pass --mission-file",
            None,
            mission_id=args.mission_id,
            eval_log_path=eval_log_path,
            now=datetime.now(timezone.utc),
        )
    else:
        result = evaluate(
            ledger_path,
            mission_id=args.mission_id,
            current_round=args.round,
            mission_file=mission_file,
            max_rounds=args.max_rounds,
            eval_log_path=eval_log_path,
        )
    present = None
    if result.evaluable:
        # The acceptance surface is only read when an acceptance could matter: a HALT that did not
        # converge and a mission file that carries one.
        needs_surface = result.halt and not result.converged and result.operator_acceptance
        present = _present_verdict(
            result,
            _manifest_string(ledger_root, "operator_input.kind") if needs_surface else None,
            _manifest_string(ledger_root, "github.repo") if needs_surface else None,
        )
    for line in _output_lines(result, present):
        print(line)
    if not result.evaluable:
        # UNEVALUABLE must never be mistakable for success by a caller checking exit status
        # alone — the reason already printed to stdout above (summary_line()) is repeated here
        # to stderr so a caller that only captures stderr on failure still sees it.
        print(f"UNEVALUABLE: {result.reason}", file=sys.stderr)
    return _exit_code(result, gated=gated, present=present)


if __name__ == "__main__":
    raise SystemExit(main())
