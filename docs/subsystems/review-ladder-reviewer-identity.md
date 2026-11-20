# Review ladder: reviewer identity

Sibling of `docs/subsystems/review-ladder.md`, kept in its own file because that file is at its byte budget.
Relocated verbatim from its section "Reviewer identity" on 2026-10-26 (OtherApp #nnnn, #nnnn; integration with #nnnn).
The heading stays in `review-ladder.md` as a pointer, so citations of that section still resolve.

## At a glance

How a review is bound to the bytes it saw and to its verdict, from the frozen key to gate 3b.

```mermaid
sequenceDiagram
    participant D as Dispatcher
    participant R as Reviewer agent
    participant Rec as record_review.py
    participant G as precommit_review_gate.py
    D->>Rec: --print-key --paths (read-only)
    Rec-->>D: the frozen key
    D->>R: brief carrying the key
    R-->>D: final line REVIEW-VERDICT key clean
    D->>Rec: --clean with the three reviewer ids
    Rec->>Rec: verify type, brief key, verdict line, corroboration
    Rec-->>D: row stamped bind=1, or a reason code
    D->>G: git commit
    G->>G: from ENFORCE_FROM, a clean row needs bind=1 and a required type
```

### Reviewer identity: the frozen key, the verdict line, and the three modes (OtherApp #nnnn, #nnnn)

A clean ledger row used to name a reviewer without tying that reviewer to the bytes it saw or to
what it concluded. `hooks/reviewer_identity.py` (standard library only, imported by
`record_review.py`, `precommit_review_gate.py` and `audit_review_attribution.py`) closes that.

**Dispatcher, before the reviewer runs.** `git add` every new file, then freeze the key:

```
python3 ~/.claude/hooks/record_review.py --print-key --paths <the exact paths to be committed>
```

It is read-only (writes no ledger row), calls the same `pending_key` the recorder and gate 3b call,
and prints `precommit:<16hex> paths=<paths joined by #> head=<sha>` (the bare 40-hex key for a HEAD
review). Put that line in the reviewer's brief with this contract: "Your review is bound to the key
below. Quote it verbatim in your first message (progress signal only). Your FINAL message must end
with exactly one line per key you reviewed, `REVIEW-VERDICT <key> clean` or
`REVIEW-VERDICT <key> blockers=<n>` (n at least 1), alone on its line. Do not write that token
anywhere else. If you believe the key has changed, say so in prose and write no verdict line."
A workflow reviewer, which the harness forbids to answer in text, instead sets the
`review_verdict` field of its StructuredOutput call to exactly that line (the whole value), after
its reads and checks. The brief shows only the placeholder form `clean|blockers=<n>`, never a literal
verdict for the key (a brief that holds one is refused as `verdict-in-brief`). Any edit to the
reviewed paths after the print changes the key; the recorder and the gate then both ask for a
re-review (edit and revert to identical bytes is the same key).

**Recorder.** `record_review.py ... --clean|--blockers <n> --reviewer <type> --reviewer-agent-id <id>
--reviewer-tool-use-id <id>` verifies, from files only: the reviewer's meta `agentType` equals the
declared type and is allowed for the tier and paths (`reviewer_of_record`); its transcript's brief
records (exact shapes in `reviewer_identity.py`) carry the frozen key; the newest verdict line for the
key states the outcome being recorded; and a stops row, a reaped spend row or a live transcript
mtime within 86400 seconds corroborates it (`idv=stop|spend|live`). A workflow reviewer is
named by `--reviewer-tool-use-id <runId>`. Refusals carry a reason code (`identity-missing`,
`brief-key-missing`, `verdict-missing`, `verdict-mismatch`, `reviewer-type-not-allowed`,
`workflow-runid-missing`, and the rest of `reviewer_identity.ALL_REASONS`) and the recovery commands.
`record_review.py --list-reviewers --key <key>` (read-only) lists candidate ids for a key. A bound
row is stamped `bind=1 idv=<kind>`; a reviewer-of-record clean recorded after a non-RoR clean for
the same key upgrades the row (`ror-upgrade`). A `--blockers <n>` record is never refused on identity
grounds (a refusal would leave an earlier clean row for the key standing): if its cited ids fail
verification it is recorded WITHOUT `bind=1`, a warning is printed and `identity-verify-would-refuse`
is logged, and the gate then denies on the blockers row. `--rekey` and `--correct-identity` bind to the row's
key by the same verifier.

**Gate 3b.** From `ENFORCE_FROM` a clean row must carry `bind=1` with a type in
`required_reviewer_types(paths, tier)` (`reviewer-identity-unbound`,
`reviewer-not-reviewer-of-record`); a row with `ts=` before the boundary is honored as legacy until
`LEGACY_ROWS_UNTIL`. A commit with no pathspec (or `-i`) also checks the index: staged content with
no review on record is `index-only-content`, and a worktree that differs from the staged bytes the
review covered is `index-differs-from-review`.

**Modes and dates.** `reviewer_identity.safe_mode` returns `off` (every constant `None`, the state
of every commit before activation), `warn` from `WARN_FROM` (records, and logs
`identity-verify-would-refuse` / `gate-3b-would-refuse-ror`), and `enforce` from `ENFORCE_FROM`
(= `WARN_FROM` + 7 days); any error resolving the mode is `enforce`. The activation commit sets the
constants, and the commit message states the actual dates. The operator may write an expiring pause
file (`<review_state>/identity_verify_pause`, first line an ISO expiry at most 72 hours away, honored
only before `PAUSE_HARD_STOP` = `ENFORCE_FROM` + 14 days); each use logs `identity-verify-paused`.
The pause is operator-only: refusal text never names it. `audit_review_attribution.py` reports the
stamp counts, the refusal counters and the pause streak, and `--replay-verify` re-runs the verifier
over the ledger read-only. **Known open threat, stated plainly:** gate 3b trusts the ledger row's own
`bind=1` and `reviewer=<type>` tokens and never re-verifies them against the meta, transcript or stops
row (only the recorder does that, at write time), and nothing guards writes to
`~/.claude/.review_state/last_reviewed`. So until #nnnn (protect `.review_state/`,
`.agent_budget/` and `projects/**/subagents`, or have the gate re-run `verify_reviewer` on the row)
lands, ONE hand-appended ledger line carrying `bind=1 reviewer=<required type>` satisfies gate 3b, with
no meta, transcript or stops row needed. The binding stops a flag typo, a missing or wrong-type
reviewer and a copied old row; it does not stop a deliberate same-uid writer. Strict-xfail tests pin
the intended refusal for both the recorder (forged consistent triple) and the gate (the one-line row).
