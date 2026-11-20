# Claude Agentic Runtime

This repository is the agentic runtime Silverpine Ventures LLC builds and ships software with: the system one
operator runs to direct a team of [Claude Code](https://claude.com/claude-code) agents across real codebases. Work
arrives as a ticket; every ticket is given its own lane (a git worktree and a Claude Code session); an implementer agent
writes the change; a second model reviews every commit before it lands; and a coordinator session keeps the lanes
moving and brings the operator only the questions nothing written down already settles. Part of it installs from
here on its own, part runs only beside an external lane package, and that package is described here, not included.

```mermaid
flowchart LR
    OP["the operator"] -->|"a queue of tickets"| CO["the coordinator session"]
    CO -->|"one lane per ticket"| LANE["a lane: its own worktree<br/>and Claude Code session"]
    LANE --> IM["the implementer agent<br/>writes and commits"]
    IM --> REV["every commit reviewed<br/>Codex, or a Claude stand-in"]
    REV -->|"clean"| PR["pull request<br/>into the working branch"]
    PR --> REL["a release, on the operator's yes"]
    GATES["the gate chain: hooks on every<br/>git command and agent dispatch"] -.->|"blocks mistakes"| IM
    BOOKS["the written rules and<br/>the decision log"] -.->|"read before acting"| CO
    BOOKS -.-> LANE
```

## What you can install

Two things install from this repository on their own, without the lane package.

Python 3.9 or newer (the hooks use only the standard library), `git`, `gh` for the issue gates, and `pytest` (test
extras in `pyproject.toml`); Node for the diagram check. macOS first; Linux in a later CI release.

**The gate-chain product.** Hooks, a review gate and a roster of agent definitions that make the rules for a team
of agents mechanical instead of advisory: agents sharing one repository are stopped from overwriting each other's
work, committing work nobody reviewed, or running on the wrong model. The hooks are wired by the path
`~/.claude/hooks/...`, so they must live there.

On a machine where `~/.claude` does not exist yet, clone straight into place:

```bash
git clone https://github.com/1chrisshannon1-afk/claude-agentic-runtime-public ~/.claude
cd ~/.claude && scripts/init_repo.sh <path-to-your-product-repo>
```

Where `~/.claude` already exists (any machine that has run Claude Code), clone beside it and merge by hand:

```bash
git clone https://github.com/1chrisshannon1-afk/claude-agentic-runtime-public ~/.claude-runtime
```

Then:

1. Follow [Getting started](docs/getting-started.md) section 1: copy `hooks/`, `knowledge/model_policy.json` and
   `agents/` in without overwriting yours, and merge the `hooks` block and the `permissions.deny` entries of
   `settings.json` into your own file instead of replacing it.
2. Copy `live-testing/allowlist.example.json` to `live-testing/allowlist.json`; without it the Playwright guard
   denies every browser action once enforcement is on.
3. Turn enforcement on: an empty `~/.claude/.enforce` (every session), `CSA_ENFORCE=1` in one session's
   environment, or an empty `<repo>/.claude/.csa-enforce` (one repository). Until then the gates only log what
   they would have blocked. `CSA_DISABLE_HOOKS=1` turns them off.
4. Check it from `~/.claude`:
   `python3 -m pytest hooks/tests/test_block_branch_ops.py hooks/tests/test_check_staged_scope.py hooks/tests/test_precommit_review_gate.py hooks/tests/test_file_claims.py -q`.

What each gate blocks, its test count and its known gaps: [the gate-chain product](docs/gate-chain-product.md).
It catches agent mistakes; it is not a defence against an agent set on disabling it.

**The agent bench.** Every agent is one Markdown file: its model, its tools, and when to use it and when not to.
Copy the ones you want into `~/.claude/agents/`:

```bash
cp ~/.claude-runtime/agents/code-reviewer.md ~/.claude/agents/
```

[`agents/`](agents/) is the gate-chain roster (48 agents, each pinned to a model by
[`knowledge/model_policy.json`](knowledge/model_policy.json), each explained in [`docs/agents/`](docs/agents/README.md)),
and [`live/agents/`](live/agents/) is the bench the author's setup runs.

## Described, not included

Chris Shannon and Jim Shannon developed the lane system in parallel; most of the package's code base is Jim Shannon's, though not all of its ideas are his.

The Lane Control Plane's code base is not in this repository.

In our words, it turns one ticket into one lane. The lane is a git worktree with its own Claude Code session, and
it carries the ticket from its words to a merged, tested pull request. Inside the lane the implementer agent writes
the change, runs a review of each commit it makes, fixes what comes back in one more commit, and has that fix
reviewed too. Codex is the reviewer; when its command line is proven down, a Claude stand-in runs the same review
and the commit is recorded as owed a Codex review. A finding the implementer wants to dismiss goes to a referee
first. Around the lanes sit the written rules each session reads before it acts (a repository's short list of
truths, global instructions, lane rules and procedures) and a decision log, which settles a question the operator
has already answered once so it is not asked again.

The package installs separately into `~/.claude`, so the pages describe it instead of copying it, in enough
detail to build an equivalent:

- [The Lane Control Plane](docs/lane-control-plane/README.md): the index, a diagram of a ticket's life, and one
  page per part.
- [Files not included](docs/lane-control-plane/files-not-included.md): every package file left out, with what
  each one does.
- [`AGENTS.md`](AGENTS.md): the entry page for a coding agent asked to explain the system or build its own.
- [The runtime map](docs/runtime-map.md): every installed file by folder, and who owns it.

## Ours, but needs the lane package to run

These are ours and ship here under [`live/`](live/README.md), but they run on top of the lane package, so they do
nothing on their own:

- the coordinator role, which starts lanes from the operator's queue, answers their questions and cuts releases
  (its session record, `live/bin/coordinator`; the role's own text is kept private);
- the account schedule and the accounts-and-sessions tools: several Claude accounts, many sessions, phone access
  and session names ([accounts and sessions](docs/accounts-and-sessions/README.md));
- the hook that keeps the Lane Console reachable from a phone (`live/hooks/lane-console-remote-start.sh`);
- `runtime-install`, which installs a merged `live/` into `~/.claude`, and `runtime-mirror`, which builds this
  public copy.

Some files of ours are kept private: each carries text from the lane package or needs a file that does, so it runs
in the author's setup and is not published until it is rewritten. The [runtime map](docs/runtime-map.md) names
every installed file and whether it is shipped, kept private, or described.

## Documentation

| Page | What it covers |
|---|---|
| [Start here](docs/start-here.md) | The whole system on one page: principles, components, the flows, what enforces each rule |
| [The runtime, part by part](docs/runtime-parts.md) | The rules, the agent bench, the review machinery, the lane system, remote control, and the repo map |
| [The gate-chain product](docs/gate-chain-product.md) | What it blocks, every gate with its tests, install details, known gaps |
| [Getting started](docs/getting-started.md) | Installing the gate-chain product, step by step |
| [Architecture](docs/ARCHITECTURE.md) | The gate-chain product's layers, the gate chain's fail-open and fail-closed cases, state directories |
| [Subsystem design docs](docs/subsystems/) | One page per subsystem, starting with [the gate chain](docs/subsystems/gate-chain.md) |
| [The operating contract](docs/OPERATING_CONTRACT.md) | The full rule set; [`CLAUDE.md`](CLAUDE.md) is its short form |
| [Post-mortem](docs/POSTMORTEM.md) | The incidents behind the gates, and which lesson each hook enforces |
| [Glossary](docs/GLOSSARY.md) | The project's own words |
| [The Lane Control Plane](docs/lane-control-plane/README.md) | The external lane package, described part by part: a ticket's life as a diagram, one page per part, and where its state lives |
| [Files the lane package does not ship](docs/lane-control-plane/files-not-included.md) | Every package file left out of this repository, with what each does |
| [`AGENTS.md`](AGENTS.md) | The entry page for a coding agent: how to explain this system, and an ordered plan to build an equivalent |
| [Runtime map](docs/runtime-map.md) | Every installed file and who owns it (generated) |
| [Diagrams](docs/DIAGRAMS.md) | Every diagram in the repository on one page, drawn by GitHub, each linked to its section (generated) |
| [Every page](docs/README.md) | The full index |

How to contribute: [`CONTRIBUTING.md`](CONTRIBUTING.md). How to report a vulnerability: [`SECURITY.md`](SECURITY.md).
