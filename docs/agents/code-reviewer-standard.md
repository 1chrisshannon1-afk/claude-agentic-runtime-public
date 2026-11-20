# code-reviewer-standard

`code-reviewer-standard` is a Sonnet-pinned seat that applies `code-reviewer`'s rubric exactly. Today
it serves only as the cheaper-model confirmatory pass for a `trivial` (docs or lock-file only)
change. It is designed to be the **moderate-tier reviewer of record**, to move the middle of the
review ladder off Opus without loosening what a review checks (token-efficiency plan 2026-10-14,
P2.2), but that routing is **ON HOLD (OtherApp #nnnn)**: `review_risk_tier.py` names `code-reviewer`
for a `moderate` change unless `CSA_MODERATE_SEAT_LIVE=1` (a switch for the replay probe and the
tests), and the hold lifts only when the PHI/BAA/tenancy routing fixes (F1-F3) land and the replay
probe passes. It never edits, and it never commits.

It adds no new gate. Gate 3b (`hooks/precommit_review_gate.py`) still only asks whether the exact
content being committed has a review on record; it accepts a recording from any reviewer type.
Which reviewer *should* have run is named by `hooks/review_risk_tier.py`, not enforced by a hook.

## Model & tools

- **Model:** `sonnet` (`agents/code-reviewer-standard.md` frontmatter's `model:` key), recorded in
  `knowledge/model_policy.json`'s `agent_pins` as `code-reviewer-standard => sonnet`. It is not a
  sanctioned-Opus seat: it is absent from `sync_agent_rules.OPUS_AGENTS` and from §10 and §13 of the
  contract, and the policy-parity check would flag an Opus pin here.
- **Tools:** `Read, Grep, Glob, Bash`, the same read-only shape as `code-reviewer` (the frontmatter's
  `tools:` key). Bash is for read-only verification and running tests; it has no edit or dispatch
  tool.

## When it's dispatched

Before a `git commit` whose pathspec the classifier calls `trivial` and whose trust-surface lookup
came back a definite "no" (as the confirmatory pass). A `moderate` change is dispatched here only
once the hold above lifts; while it is on, field 3 names `code-reviewer`. The orchestrator runs

```
python3 ~/.claude/hooks/review_risk_tier.py <the pathspec about to be committed>
```

from the repo root, which prints `TIER<TAB>reason<TAB>reviewer`; the third field is the reviewer of
record:

| Tier | Reviewer | Model |
|---|---|---|
| `trivial` | `confirmatory-pass`: dispatch this agent, with the suite and lint passing | Sonnet |
| `moderate` | `code-reviewer` while the hold is on (OtherApp #nnnn); `code-reviewer-standard` only with `CSA_MODERATE_SEAT_LIVE=1` | Opus (Sonnet only with the switch) |
| `high` | `code-reviewer` | Opus |
| any tier, trust-surface path | `trust-architect` | Opus |

`confirmatory-pass` is not an agent type: for a trivial change the pass **is** this agent, recorded
as `--reviewer code-reviewer-standard`.

The third field says `code-reviewer`, not this agent, whenever the tool cannot answer the
trust-surface question with a definite no. That covers a repo registered in
`knowledge/repo_registry.json` that declares no trust-surface globs, a malformed declaration file, an
empty pathspec, a classifier failure, and a tool run outside the repo the paths belong to. See
`docs/subsystems/review-ladder.md`, "The reviewer column".

The agent checks its own routing first: it runs the same command and stops, reviewing nothing, if
field 3 names `code-reviewer` or `trust-architect`, so a mis-dispatch costs one cheap call and not a
wrong review.

## What it does, and the one deliberate difference

It reads `agents/code-reviewer.md` in full and follows it as if it were its own prompt: the same
seven review lenses, the same lock-in-test and missing-docs flags, the same falsifiability check,
the same opening `VERDICT:` line, the same blocker count, the same findings-only posture. Nothing is
relaxed for the cheaper model.

The single difference: where `code-reviewer.md` says to `cp -R` the affected directory for the
revert-and-rerun, this agent follows `CLAUDE.md` §2 instead and copies only the changed files, one
at a time, into the scratchpad (never a directory, never a repo root). A claim it cannot falsify that
way is labelled `UNVERIFIED`.

## Recording its review

The orchestrator records the outcome exactly as it does for `code-reviewer`, with this agent's
identity copied from the dispatch record in `~/.claude/.agent_budget/spend.jsonl`:

```
python3 ~/.claude/hooks/record_review.py <repo> --pre-commit --clean --paths <paths> \
  --reviewer code-reviewer-standard --reviewer-agent-id <id> --reviewer-tool-use-id <id> < /dev/null
```

Under mode `enforce` the recorder verifies the declared type against the dispatch's own meta
file, and accepts `code-reviewer-standard` only where the reviewer of record for the change's tier
and paths names it (a moderate change off the trust surface, while the seat is live); a high-tier
or trust-surface clean by this seat is refused as `reviewer-type-not-allowed`. The same binding as
for `code-reviewer` applies: the frozen key (`record_review.py --print-key`) in the brief and a
final `REVIEW-VERDICT <key> clean` line (`docs/subsystems/review-ladder.md`, "Reviewer identity").
`audit_review_attribution.py` counts a `code-reviewer-standard` dispatch as a reviewer-typed
corroboration, with one exception: an entry recorded at `tier=high` whose only corroborating
dispatch is this agent is reported as `wrong-tier-reviewer`, because a high-tier change is owed the
Opus `code-reviewer` (or `trust-architect`). `check_workflow_agent_purity.py` forbids a Workflow leg
from dispatching it, like every other reviewer.

## What is not proven, and the rollback

That a Sonnet seat applying `code-reviewer`'s rubric by reference reviews a moderate diff as well as
`code-reviewer` does cannot be shown by reading its prompt. It needs a two-dispatch probe on one
seeded defect (the same brief, each agent at its own pin) and, over time, the moderate-tier catch
rate. Until that probe passes, the hold keeps `moderate` on `code-reviewer`. Once moderate routing is
live, Plan P8's rule applies: if that catch rate falls below 80% of the Opus baseline for the tier,
route `moderate` back to `code-reviewer` (change `reviewer_of_record` in `review_risk_tier.py` and the
policy's `review_ladder`), and retire this seat if it has no remaining job. No instrument computes
that catch rate yet (tracked as a follow-up), so the rollback cannot fire mechanically today.

The unattended issue wheel does not read the reviewer column; it keeps dispatching `code-reviewer`
for non-trust items until that probe and catch-rate check pass.
