# AGENTS.md

This page is for a coding agent working with this repository on someone's behalf. It says what the repository
is, where the long descriptions are, and what to do when the person asks you to explain the lane system or to
build one like it.

## What this repository is

This repository is a Claude Code runtime: the set of hooks, agent definitions, rules and small tools that let one
operator direct many Claude Code agents across real codebases without them overwriting each other's work,
committing unreviewed changes, or running on the wrong model. Part of it installs on its own into `~/.claude`
(the gate chain and the agent bench, described in [`README.md`](README.md)), part is the author's own tooling that
runs beside the lane system, and part is a description of a system whose code is not included.

That system is the **lane system**. Work arrives as a ticket, and every ticket gets its own lane: a git worktree
and a Claude Code session. An implementer agent writes the change, a second model reviews every commit, a pull
request opens when the ticket's own criteria are met, and the lane stays open through merge, deployment and a
browser acceptance run. A coordinator session starts the lanes and answers what they cannot settle; written rules
and a log of the operator's past answers settle the rest. The lane system's package is called the Lane Control
Plane.

## The lane package's code is not here

Who developed the lane system, and whose code the package is, is credited in the README's
[Described, not included](README.md#described-not-included) section.

The Lane Control Plane's code base is not in this repository, and you must not look for it, reconstruct it from
memory, or paste text you believe comes from it into a page or a file here. The pages under
[`docs/lane-control-plane/`](docs/lane-control-plane/README.md) describe what it does in our own words and
diagrams. The list of every package file left out, with what each does, is
[`docs/lane-control-plane/files-not-included.md`](docs/lane-control-plane/files-not-included.md). The
[runtime map](docs/runtime-map.md) marks every installed file as shipped, kept private, or described.

## Where the diagrams are

Every diagram in the published pages is gathered in one place, [`docs/DIAGRAMS.md`](docs/DIAGRAMS.md), drawn by
GitHub. Each diagram is headed by a link to the section it belongs to. For the lane system, the
first one to look at is the ticket's life in the
[Lane Control Plane index](docs/lane-control-plane/README.md#a-tickets-life-from-start-to-cleanup).

## Reading order

Read these in order. Each page covers its parts under the same six headings: what it is for, what triggers it,
what it reads and writes, the rules it enforces, how it fails, and its hand-off.

1. [The index and the state table](docs/lane-control-plane/README.md#where-state-lives): what a lane is, and where
   every kind of state is kept.
2. [The ticket as the source of truth](docs/lane-control-plane/tickets-and-plans.md#the-ticket-as-the-source-of-truth)
   and [size class and the plan stage](docs/lane-control-plane/tickets-and-plans.md#size-class-and-the-plan-stage).
3. [Starting a lane](docs/lane-control-plane/starting-a-lane.md#starting-a-lane).
4. [The implementer loop](docs/lane-control-plane/implementer-loop.md#the-implementer-loop) and
   [reviews, Codex and the stand-ins](docs/lane-control-plane/reviews-and-codex.md#reviews-codex-and-the-stand-ins).
5. [Pre-PR checks](docs/lane-control-plane/pre-pr-checks.md#pre-pr-checks) and
   [UAT and the lane browser](docs/lane-control-plane/uat-and-browser.md#uat-and-the-lane-browser).
6. [Push, PR and merge](docs/lane-control-plane/landing-and-releases.md#push-pr-and-merge) and
   [releases and the production gate](docs/lane-control-plane/landing-and-releases.md#releases-and-the-production-gate).
7. [Decisions and escalation](docs/lane-control-plane/decisions-and-escalation.md#decisions-and-escalation) and
   [the coordinator](docs/lane-control-plane/coordinator.md#the-coordinator).
8. [Lane Console, lane-state and accounts](docs/lane-control-plane/console-and-accounts.md#lane-console-lane-state-and-accounts).
9. [Session hygiene](docs/lane-control-plane/session-hygiene.md#session-hygiene) and
   [lane save and cleanup](docs/lane-control-plane/session-hygiene.md#lane-save-and-cleanup).
10. [Proof videos](docs/lane-control-plane/proof-videos.md#proof-videos).
11. [Enforcement hooks](docs/lane-control-plane/enforcement-hooks.md#enforcement-hooks), which backs every rule
    above with a refusal.

## To explain it

When the person asks "tell me about this", answer from the pages, not from guesswork about the package.

- Start with the two paragraphs above and the ticket's-life diagram, then name the part the person's question
  falls in using the part-to-page table in the [index](docs/lane-control-plane/README.md#part-to-page-index).
- Open that page's section and answer from its six headings. Say which records the part reads and writes, because
  that is what makes the explanation checkable.
- Keep three things apart in what you say: what ships here (the gate chain, the agent bench, the tooling under
  `live/`), what runs in the author's setup but is kept private, and what is described only. The runtime map and
  the withheld-file list draw those lines.
- Name the page you used for each claim. If the pages do not say something, say that they do not; do not fill
  the gap with a guess about how the package works.

## To build an equivalent

If the person wants a system like this one, build it in this order. Each step depends on the ones above it, and
each step's page is its specification. Before each step, read the page; after it, check the step's own failure
list on that page.

1. **The ticket and its criteria.** Decide where tickets live, how acceptance criteria and the browser acceptance
   steps are written on them, how a ticket is sized, and how every tracker read and write goes through one
   wrapper. Spec: [the ticket as the source of truth](docs/lane-control-plane/tickets-and-plans.md#the-ticket-as-the-source-of-truth)
   and [size class and the plan stage](docs/lane-control-plane/tickets-and-plans.md#size-class-and-the-plan-stage).
2. **Worktree lanes.** One worktree and one named session per ticket, a registry of the repositories lanes may
   serve, and a lane-rules file loaded only inside a lane. Spec:
   [starting a lane](docs/lane-control-plane/starting-a-lane.md#starting-a-lane).
3. **The implementer and its review loop, with the hooks that hold it in place.** Only one agent edits and
   commits; every commit is reviewed by a second model before more work lands; rounds are counted and capped;
   a Claude stand-in covers an outage and records what is owed. Spec:
   [the implementer loop](docs/lane-control-plane/implementer-loop.md#the-implementer-loop),
   [reviews, Codex and the stand-ins](docs/lane-control-plane/reviews-and-codex.md#reviews-codex-and-the-stand-ins)
   and [enforcement hooks](docs/lane-control-plane/enforcement-hooks.md#enforcement-hooks).
4. **The criterion ledger and the dispatch gate.** Every dispatch of the implementer carries a ledger that
   matches the ticket's criteria, and a gate refuses a dispatch that does not. Spec:
   [the implementer loop](docs/lane-control-plane/implementer-loop.md#the-implementer-loop) for the ledger and
   [enforcement hooks](docs/lane-control-plane/enforcement-hooks.md#enforcement-hooks) for the gate.
5. **The pre-PR checks, UAT and the browser.** A drift review against the ticket as written, a soundness review on
   risky axes, and a browser acceptance run in a per-lane browser. Spec:
   [pre-PR checks](docs/lane-control-plane/pre-pr-checks.md#pre-pr-checks) and
   [UAT and the lane browser](docs/lane-control-plane/uat-and-browser.md#uat-and-the-lane-browser).
6. **Push, pull request and merge.** When a pull request may open, how many review rounds a lane gets, how a merge
   is watched, and what a release is. Spec: [push, PR and merge](docs/lane-control-plane/landing-and-releases.md#push-pr-and-merge)
   and [releases and the production gate](docs/lane-control-plane/landing-and-releases.md#releases-and-the-production-gate).
7. **The coordinator and decisions.** One session that starts lanes and relays questions, and a decision log that
   settles questions the operator has already answered. Spec:
   [decisions and escalation](docs/lane-control-plane/decisions-and-escalation.md#decisions-and-escalation) and
   [the coordinator](docs/lane-control-plane/coordinator.md#the-coordinator).
8. **The console and accounts.** A read-only view of every lane and the usage limits of every account. Spec:
   [Lane Console, lane-state and accounts](docs/lane-control-plane/console-and-accounts.md#lane-console-lane-state-and-accounts).
9. **Hygiene, save and cleanup.** Session titles, context notes, compaction carry-over, subagent watching, and
   a save-then-cleanup pair that never loses unpushed work. Spec:
   [session hygiene](docs/lane-control-plane/session-hygiene.md#session-hygiene) and
   [lane save and cleanup](docs/lane-control-plane/session-hygiene.md#lane-save-and-cleanup).
10. **Proof videos.** A narrated video made from a filmed local run, after the merge. Spec:
    [proof videos](docs/lane-control-plane/proof-videos.md#proof-videos).

Build and prove each step before starting the next. Describe your own implementation in your own words; the pages
say what each part must do, never how a particular package wrote it.

## What this repository ships

These parts are here and you can read and run them:

- [`hooks/`](hooks/) and [`agents/`](agents/): the gate chain, a set of hooks wired to git commands and agent
  dispatches, and the agent roster each pinned to a model. How it works and how to install it:
  [the gate-chain product](docs/gate-chain-product.md) and [getting started](docs/getting-started.md).
- [`live/`](live/README.md): the author's own tooling for `~/.claude`, including the accounts-and-sessions tools
  and the installer and mirror scripts. Some of it needs the lane package to do anything.
- [`docs/subsystems/`](docs/subsystems/gate-chain.md): one design page per subsystem, starting with the gate
  chain.
- [`docs/runtime-map.md`](docs/runtime-map.md): every installed file of the runtime and who owns it.

The short form of the repository's own rules is [`CLAUDE.md`](CLAUDE.md), and the full set is
[`docs/OPERATING_CONTRACT.md`](docs/OPERATING_CONTRACT.md). Follow them when you change anything here: commit
only the paths you changed, and get each commit reviewed before it lands.
