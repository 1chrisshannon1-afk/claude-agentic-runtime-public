# The Lane Control Plane

`described, not shipped` — the lane system this runtime runs on since 2026-10-27.

Chris Shannon and Jim Shannon developed the lane system in parallel; most of the package's code base is Jim Shannon's, though not all of its ideas are his.

The Lane Control Plane's code base is not in this repository. It is installed on its own into `~/.claude`, and
none of its files, prompts or scripts are published here, not even the ones we changed. These pages describe it
instead: what each part is for, what starts it, which records it reads and writes, what it refuses, how it
breaks, and what it hands to the next part. They are written so that an engineer, or an engineer's coding agent,
could build an equivalent system from the description alone. The [runtime map](../runtime-map.md) names every
installed file and marks it shipped, kept private, or described, and
[files not included](files-not-included.md) lists each package file left out with what it does.

## What a lane is

A **lane** is one ticket, worked in its own git worktree by its own Claude Code session, from the ticket's
words to a merged, tested pull request. The worktree sits under the registered repository's
`.claude/worktrees/` folder and is named for the ticket. The ticket defines the work and decides when it is
done; the lane reaches the tracker only through one wrapper command, `lane-ticket`, so every read and write of
ticket state goes through a single place.

## A ticket's life from start to cleanup

```mermaid
flowchart TD
    T["A ticket with acceptance criteria and a size class"] --> PL["Design-class tickets get a reviewed plan first"]
    PL --> LS["The lane starts: a worktree off the base and a named session"]
    LS --> IM["The implementer writes, commits and reviews its own work in a loop"]
    IM --> RV["Every commit is reviewed by Codex or a stand-in"]
    RV -->|"findings"| IM
    RV -->|"clean"| PP["Pre-PR checks: drift review and soundness review"]
    PP --> UA["Local UAT recipe run in the lane browser"]
    UA --> PR["Push and open the pull request into the base"]
    PR --> MG["The pull request merges"]
    MG --> DU["Deployment watch and the post-merge UAT"]
    DU --> PV["Proof video of the filmed run"]
    PV --> CL["Lane save, then cleanup from the main checkout"]
    CO["The coordinator starts lanes and answers their questions"] -.-> LS
    CO -.-> CL
    EN["Hooks refuse the steps that skip the rules"] -.-> IM
```

The coordinator and the enforcement hooks sit beside the line rather than on it: the first decides which
tickets become lanes and settles what a lane cannot, and the second is the mechanical backstop for every rule
the pages below describe.

## Part to page index

| Part | Topic | Page and section |
|---|---|---|
| 1 | The ticket as the written source of truth: criteria, UAT, and who may touch the tracker | [Tickets and plans](tickets-and-plans.md#the-ticket-as-the-source-of-truth) |
| 2 | Size classes, and the plan a design-class ticket needs before any code | [Tickets and plans](tickets-and-plans.md#size-class-and-the-plan-stage) |
| 3 | Cutting the worktree, naming the session, loading the lane rules, resuming | [Starting a lane](starting-a-lane.md#starting-a-lane) |
| 4 | The write, commit, review and fix loop, its rounds and its criterion ledger | [The implementer loop](implementer-loop.md#the-implementer-loop) |
| 5 | The reviewer of record, the Codex command line, outages and the Claude stand-ins | [Reviews, Codex and the stand-ins](reviews-and-codex.md#reviews-codex-and-the-stand-ins) |
| 6 | The drift review and the soundness review before a pull request opens | [Pre-PR checks](pre-pr-checks.md#pre-pr-checks) |
| 7 | Browser acceptance runs in the lane's own browser, local and post-merge | [UAT and the lane browser](uat-and-browser.md#uat-and-the-lane-browser) |
| 8 | Pushing, opening the pull request, review budget and merge | [Push, PR and merge](landing-and-releases.md#push-pr-and-merge) |
| 9 | Bundled releases and the production gate | [Releases and the production gate](landing-and-releases.md#releases-and-the-production-gate) |
| 10 | What a session settles alone, what it escalates, and the decision log | [Decisions and escalation](decisions-and-escalation.md#decisions-and-escalation) |
| 11 | The one session that starts lanes, relays questions and cuts releases | [The coordinator](coordinator.md#the-coordinator) |
| 12 | The read-only view of every lane, the usage bank and the account tools | [Lane Console, lane-state and accounts](console-and-accounts.md#lane-console-lane-state-and-accounts) |
| 13 | Session titles, context notes, compaction carry-over, watching subagents | [Session hygiene](session-hygiene.md#session-hygiene) |
| 14 | Saving a lane's state to the ticket, and cleaning it up afterwards | [Lane save and cleanup](session-hygiene.md#lane-save-and-cleanup) |
| 15 | The narrated video made from a filmed local run | [Proof videos](proof-videos.md#proof-videos) |
| 16 | Every hook that refuses a step, and what each one watches | [Enforcement hooks](enforcement-hooks.md#enforcement-hooks) |

Every page has the same shape for each part: a diagram, then what the part is for, what triggers it, what it
reads and writes, the rules it enforces, how it fails, and the hand-off to the next part.

## Where state lives

No part of the system keeps a database of its own. State is spread over a few places, and every page names which
of them each part touches.

| Place | What it holds |
|---|---|
| The ticket on the tracker | The description and acceptance criteria, the size class, plan comments, criterion ledgers, drift reviews, dispatch markers, UAT recipes, saved lane state. It is the source of truth and the only record another session can rely on. |
| Git config of the repository | Per-branch settings, above all which base a lane branch was cut from, so later steps do not guess. |
| The worktree and the git directory | The lane's code, its owed-review list, its dispatch record, and the rules link loaded into the session. Each lane has exactly one worktree. |
| `~/.claude/lanes/` | The registry of repositories the lanes may serve, each repository's configuration, and the list of installed package files. |
| `~/.claude/state/` per-lane folders | Review logs, safety-floor findings, push logs, stack ports, uncommitted-work snapshots, and the lane browser profile and its sign-in. |
| `~/.claude/state/` per-session and per-tool folders | Round counters for the implementer, Codex quota readings, consult output, compaction carry-over files, question-box and escalation records, coordinator registration, bypass approvals, local CI pass records, and proof-video and UAT work files. |
| The decision log | The operator's past answers, kept as short entries beside the global instructions and consulted before any question leaves a session. |

The state folders are local to one machine and are never committed.

## Diagrams

Every diagram in these pages is also drawn in the gallery, [`../DIAGRAMS.md`](../DIAGRAMS.md), drawn by GitHub.

## Where our additions sit

Beside the package we built the accounts-and-sessions tools ([guide](../accounts-and-sessions/README.md)):
account rotation, the per-account usage sweep, the Remote Control watch, the VS Code session guard and the
check-bypass guard. Their code is in [`live/`](../../live/README.md), where it runs without the package, and the
package files they touch are listed in Our changes.

## Principles the system holds to

- A session decides inside the ticket and the authorization it has, and asks only about intent in doubt, a
  genuine impossibility, splitting or parking a ticket, and steps nothing yet authorizes.
- Every commit is reviewed before it lands, and a reviewer never approves its own work.
- "Blocked" is reported with what was tried, never concluded by the session alone.
- The ticket, not a plan or a pull request description written along the way, is the measure of done.
