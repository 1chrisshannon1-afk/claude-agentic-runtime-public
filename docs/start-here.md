# Start here

`core` — the whole system on one page, for someone who has never used it. Every word in bold below is
defined in the [glossary](GLOSSARY.md).

## What it is, in one paragraph

One person, the **operator**, runs a team of Claude Code **agents** to build and ship software. Work arrives as a
**ticket**. A **coordinator** session hands each ticket to its own **lane**: a separate copy of the code (a
**worktree**) worked by its own Claude Code **session**. In the lane, the **implementer** agent writes the change
and every commit is reviewed by a second model, **Codex**, or by its Claude stand-in, **review-agent**, when Codex
is down. Finished work goes up as a pull request into the **working branch**, and the coordinator cuts a
**release** from there into the product. The rules each step follows are written down, and a question the operator
has already answered once is settled from the **decision log** instead of being asked again.

## The whole system

```mermaid
flowchart LR
    BENCH["the agent bench<br/>live/agents/"] --> COORD["the coordinator session<br/>starts lanes from the queue"]
    COORD --> LANE["one lane per ticket<br/>its own worktree and session"]
    LANE --> REV["review of every commit<br/>Codex, or review-agent"]
    REV --> PR["pull request<br/>into the working branch"]
    PR --> REL["a release<br/>from the working branch into main"]
    REL -.->|"the next ticket"| COORD
```

- The bench is every agent the system can call: one Markdown file each in [`live/agents/`](../live/agents/),
  saying what the agent is for, which model it runs on and which tools it may use.
- The coordinator is one session that starts lanes from the operator's queue, answers their questions, cleans
  up after them and cuts releases. It changes no code itself.
- A lane is one ticket, from its words to a merged and tested pull request
  ([the Lane Control Plane](lane-control-plane/README.md)).
- Review happens on every commit, before it is pushed ([the Lane Control Plane](lane-control-plane/README.md)).
- A release takes what has merged into the working branch to the product, and only on the operator's yes.

## How the agents talk

Agents never talk to each other directly. A session **dispatches** an agent: it starts it with a written brief, the
agent works alone, and it hands back one report. The session reads the report and decides what happens next.

```mermaid
sequenceDiagram
    participant OP as the operator
    participant CO as the coordinator
    participant LS as a lane session
    participant IM as the implementer agent
    participant RV as Codex or review-agent
    OP->>CO: the queue of tickets, in order
    CO->>LS: start the lane for the next ticket
    LS->>IM: dispatch with the ticket and the plan
    IM->>RV: review this commit
    RV-->>IM: findings, each marked blocking or not
    IM->>IM: one fix commit, reviewed again
    IM-->>LS: report: what is done and how it was checked
    LS->>CO: a question it cannot settle itself
    CO-->>LS: the answer, or one question to the operator
    LS-->>OP: the pull request, green, for a person's review
```

In plain words:

- *Who dispatches whom.* The operator talks to sessions. The coordinator starts lane sessions. A lane session
  dispatches agents: the implementer to write code, a reader to read for it, a specialist for a second opinion. An
  agent that is itself a director (the marketing or venture director) dispatches its own bench; other agents
  dispatch no one.
- *What a lane is.* One ticket, one worktree, one session. Two lanes never share files, so they can run at the
  same time without overwriting each other's work. When the pull request merges, the lane is saved and cleaned up.
- *Where a review lands.* On the commit itself, before it is pushed: the implementer runs the review of its own
  commit, fixes what is blocking in one more commit, and has that fix reviewed too. A finding it wants to dismiss
  goes to a **referee** first. A commit reviewed only by review-agent while Codex was down is listed as owed a
  Codex review, so it gets one later.
- *Who decides.* A session settles what the ticket, the written rules and the decision log already settle. Only
  what none of them settles reaches the operator: what the ticket means when two readings differ, something
  impossible, splitting or parking a ticket, and steps that need a person's yes (a merge, a deploy, a message to a
  person).

## The principles it is built on

- *Every commit is reviewed before it lands,* by a model other than the one that wrote it, and the fix for a
  finding is reviewed too: the next defect most likely sits in the change that fixed the previous one.
- *A rule that matters is a gate, not advice.* Where a mistake is costly (overwriting another agent's work,
  committing unreviewed code, running on the wrong model), a hook refuses it instead of a page asking for care.
- *One ticket, one lane.* Work is isolated per ticket, so many lanes run at once without colliding.
- *Ask once.* A question the operator has answered is written down and settled from the record next time; only
  the steps that need a person (a production release, money, a message to a real person) still wait for one.
- *Tests prove intent.* A new test is broken on purpose and must fail before its pass counts.

## The parts, and whether you can install them

| Part | What it does | Status here |
|---|---|---|
| The gate-chain product | Hooks on every git command and agent dispatch: blocks branch switching, unscoped commits, unreviewed commits, overlapping edits, the wrong model | Installs on its own ([the gate-chain product](gate-chain-product.md)) |
| The agent bench | One Markdown file per agent: model, tools, when to use it | Installs on its own (copy files into `~/.claude/agents/`) |
| The coordinator, the account tools, the phone console hook | Start lanes, spread work over several Claude accounts, reach sessions from a phone | Ours, needs the Lane Control Plane to run; only part of it ships here ([`live/`](../live/README.md)), the rest is kept private |
| The Lane Control Plane | Turns a ticket into a lane and carries it to a merged pull request | Described, not included: an external package, installed separately into `~/.claude` from its own author ([its description](lane-control-plane/README.md)) |

## What enforces each rule

| Rule | Enforced by |
|---|---|
| No branch switching, stashing or resets in a shared tree | `hooks/block_branch_ops.py` |
| Commits name their paths | `hooks/block_unscoped_commit.py`, `hooks/check_staged_scope.py` |
| A commit needs a clean review of its exact content | `hooks/precommit_review_gate.py` |
| Two agents never commit the same paths at once | `hooks/file_claims.py` |
| Each agent runs on its pinned model | `hooks/model_pin_gate.py`, with `knowledge/model_policy.json` |
| Everything else (the decision log, when to ask) | Written rules each session reads; [the operating contract](OPERATING_CONTRACT.md) |

## Rebuilding it: where to start

You can rebuild all of it. Some parts above need the external lane package to run, and some of ours are kept private, but nothing needs
code you cannot write yourself: that package and those parts are described closely enough to rebuild their job. Build the gate chain first: a pre-commit review gate keyed to the staged content's digest, then path-scoped
commits and the branch-operation block. They are small, standard-library Python hooks, they pay off with a single
agent, and everything later assumes them. Then the review loop (an agent that commits, asks a second model to
review the commit, fixes and re-reviews), then one-ticket-one-worktree lanes (a lane is a new worktree on its own branch plus a Claude Code session
started in that folder, with the ticket as its brief), and only then a coordinator over
several lanes. [The runtime, part by part](runtime-parts.md) and the [subsystem pages](subsystems/) describe each
piece in enough detail to rebuild it.

## Where to go next

| You want | Read |
|---|---|
| What ships here and what is described | [README.md](../README.md) |
| Every page, indexed | [docs/README.md](README.md) |
| A lane, step by step | [The Lane Control Plane](lane-control-plane/README.md) |
| Several accounts, many sessions, a phone | [Accounts and sessions](accounts-and-sessions/README.md) |
| Install the gate-chain product on its own | [Getting started](getting-started.md) |
| A word you do not know | [The glossary](GLOSSARY.md) |

The Lane Control Plane is an external package, credited in the [README](../README.md); none of its files are in this repository. Everything
of ours that runs beside it is under [`live/`](../live/README.md).
