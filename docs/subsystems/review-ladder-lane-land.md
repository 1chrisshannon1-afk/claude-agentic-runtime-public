# Review ladder: reviewing a lane land

Sibling of `docs/subsystems/review-ladder.md`, kept in its own file because that file is at its byte budget. Reached from `docs/subsystems/skills-and-commands.md` (`/lane-land`) and `knowledge/worktree_integration_flow.md`.

## At a glance

What a land checks before it merges, and how a missing review is recorded after the fact.

```mermaid
flowchart TD
    L["scripts/lane.sh land"] --> C{"every commit over base_ref..lane tip<br/>has its precommit key in the ledger?"}
    B["a lane.sh sync base merge"] -.->|"keyed on its resolution delta,<br/>git show --remerge-diff"| C
    C -- "no: unreviewed-commit or unreviewed-merge" --> X["the land's review check, --explain:<br/>each commit and the diff to review"]
    X --> R["hooks/record_review.py --commit sha<br/>from the lane worktree"]
    R -->|"land again"| L
    C -- yes --> M["the land's own merge commit,<br/>made by plumbing, owes no review"]
```

### Reviewing a lane land (`local_merge` repos, OtherApp #nnnn)

`lane.sh land` and `lane_review_check.py` read the ledger over `<base_ref>..<lane tip>`: every commit there needs the
`precommit:` key gate 3b would have written for it. A missing one is recorded after the fact, from the lane worktree,
by `record_review.py --commit <sha> --clean|--blockers <n>` (the identity flags as in `review-ladder.md` §"Clearing the gate"; git 2.38 or later;
`lane_review_check.py --explain` names each commit and prints the diff to review). A merge commit (a `lane.sh sync`
base merge) is keyed on its RESOLUTION delta, the committed tree against the tree git's own merge of the two parents
makes (`git show --remerge-diff`), not on `git diff M^1 M`, which cannot show a base hunk the resolution dropped.
Gate 3b's mid-merge record therefore does not clear a land; a pure auto-merge owes no review. The land's own merge
commit (`lane.sh land`) is made by plumbing, so gate 3b never sees it and it needs none. Rounds count as for
`--pre-commit`: once Phase 4.1's derived round is live it counts `--commit` rows like any other row (verify against
the live `derive_review_round` when Phase 1's `record_review.py` lands); the cap stays LOG-ONLY.
