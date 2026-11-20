# Documentation index

One line per document. Start with [`start-here.md`](start-here.md) for the whole system and how the
agents talk, and [the glossary](GLOSSARY.md) for the vocabulary. In this public repo,
`CLAUDE.md §N` means `docs/OPERATING_CONTRACT.md §N`.

## Maturity tags

- `core` — the git gate chain, the review stack and the everyday dev agents. The rest of the repo
  assumes these. Read them first.
- `optional` — complete and tested, but the core runs without it. Adopt one at a time.
- `experimental` — newer, narrower, tied to the author's own setup, or described but not fully
  shipped here. Expect to adapt it, and expect less operating history.

The tags come from what each document says about itself and about the code it covers. The project
files in the next table are all `core` except the component READMEs and the templates file, which carry their own tag.

## Top-level and component files

| Document | Tag | What it covers |
|---|---|---|
| [`../README.md`](../README.md) | `core` | What the repository is in one paragraph and one diagram, then what you can install, what is described and not included, and what is ours but needs the lane package to run. |
| [`../CLAUDE.md`](../CLAUDE.md) | `core` | The short file Claude Code reads every session: the four rules most often broken. |
| [`OPERATING_CONTRACT.md`](OPERATING_CONTRACT.md) | `optional` | The full rule set, and what every `CLAUDE.md §N` citation in this repo points at. Its own header calls it an optional appendix to adopt one rule at a time. |
| [`POSTMORTEM.md`](POSTMORTEM.md) | `core` | The incidents behind the gates, with a table of which lessons a hook enforces and which are working discipline. |
| [`ARCHITECTURE.md`](ARCHITECTURE.md) | `core` | The gate-chain product's architecture: the three layers, the gate chain with its fail-open and fail-closed cases, state directories, one change end to end. |
| [`GLOSSARY.md`](GLOSSARY.md) | `core` | The project's own words: gate numbering, lane, dossier, primer, tier, reviewer of record, and more. |
| [`DIAGRAMS.md`](DIAGRAMS.md) | `core` | Generated from the Mermaid blocks in the pages by a script kept in the private repository: every diagram in the published pages, grouped by page, each headed with a link to its section. GitHub draws it. |
| [`../CONTRIBUTING.md`](../CONTRIBUTING.md) | `core` | How to build and test a change, the two rules every change follows, how to report a gate false positive. |
| [`../SECURITY.md`](../SECURITY.md) | `core` | What counts as a security issue here (a gate bypass) and how to report one privately. |
| [`SUPPORT.md`](SUPPORT.md) | `core` | What to expect from free support and how to report a bug. |
| [`../CHANGELOG.md`](../CHANGELOG.md) | `core` | Release notes by version, with a list of known gaps. |
| [`../CODE_OF_CONDUCT.md`](../CODE_OF_CONDUCT.md) | `core` | Contributor Covenant 2.1. |
| [`../live-testing/README.md`](../live-testing/README.md) | `optional` | The browser-testing policy file, the pool tooling, and the hook that enforces the policy. |
| [`../telemetry/README.md`](../telemetry/README.md) | `optional` | Record schema and pricing data for measuring self-correcting agent loops; the code is `hooks/cycle_telemetry.py`. |
| [`../templates/oversight/PLACEHOLDERS.md`](../templates/oversight/PLACEHOLDERS.md) | `optional` | The `__TOKEN__` placeholders used across the dossier templates, with an example value for each. |
| [`../tools/gtm/README.md`](../tools/gtm/README.md) | `experimental` | Company-pack and logging tools for the GTM department; its design contracts are only partly implemented. |

## Getting started and offers

| Document | Tag | What it covers |
|---|---|---|
| [`start-here.md`](start-here.md) | `core` | The whole system for a beginner: one flow from the agent bench through the coordinator, lanes and review to a release, how the agents talk, the principles, which parts install and which are only described, what enforces each rule, and where to start rebuilding it. |
| [`runtime-parts.md`](runtime-parts.md) | `core` | Each part of the runtime in turn: the rules, the agent bench, the review machinery, the lane system, remote control and the phone console, why it exists, and the repo map. |
| [`gate-chain-product.md`](gate-chain-product.md) | `core` | The gate-chain product: what it blocks, how to turn it on, every gate with its tests, and its known gaps. |
| [`getting-started.md`](getting-started.md) | `core` | The install path: put the runtime in place, either as a fresh clone or merged into an existing `~/.claude`; wire the hooks; turn enforcement on; run the gate-chain suites. Then, optionally, stand up the oversight roster and GTM department on your own repo with `init_repo.sh`, `manifest.json` and dossiers. |

## Subsystems

| Document | Tag | What it covers |
|---|---|---|
| [`subsystems/gate-chain.md`](subsystems/gate-chain.md) | `core` | Every gate on the Bash tool: what it denies, escape hatches, log-only versus enforcing. |
| [`subsystems/review-ladder.md`](subsystems/review-ladder.md) | `core` | Review before commit: the content-keyed ledger, plan and code review, risk tiers, warm and cold rounds. |
| [`subsystems/concurrency-and-claims.md`](subsystems/concurrency-and-claims.md) | `core` | The file-claim ledger and per-worktree commit mutex that keep concurrent commits from colliding. |
| [`subsystems/scratchpad-mirror.md`](subsystems/scratchpad-mirror.md) | `core` | Session scratchpads mirrored to `~/.claude/.scratch_mirror/` at the end of each turn, on subagent stop and before compaction, and restored at SessionStart, so a reboot cannot destroy in-flight work. |
| [`subsystems/telemetry-and-spend.md`](subsystems/telemetry-and-spend.md) | `optional` | Spend and churn data: the per-dispatch ledger, cost resolution, review-attribution audits. |
| [`subsystems/knowledge-and-primers.md`](subsystems/knowledge-and-primers.md) | `optional` | What lives in `knowledge/`: primers, model policy, the repo registry behind `${REPO:<slug>}`. |
| [`subsystems/skills-and-commands.md`](subsystems/skills-and-commands.md) | `optional` | Skills versus slash commands, and the lane skills that drive `scripts/lane.sh`. |
| [`subsystems/workflows-and-orchestration.md`](subsystems/workflows-and-orchestration.md) | `optional` | The `Workflow` tool, warm continuation with `SendMessage`, and when to use each. |
| [`subsystems/oversight-wheel.md`](subsystems/oversight-wheel.md) | `optional` | The fifteen-agent oversight roster, the scheduled jobs that launch it, and THE ISSUE WHEEL. |
| [`subsystems/oversight-install.md`](subsystems/oversight-install.md) | `optional` | Heartbeats, kill switch, and installing the oversight system into a new repo. |
| [`subsystems/live-testing.md`](subsystems/live-testing.md) | `optional` | The pool of numbered browser slots, the allowlist policy, and how credentials are handled. |
| [`subsystems/mirror-sync.md`](subsystems/mirror-sync.md) | `optional` | How this runtime is exported, redacted and published. Only useful if you publish your own. |
| [`subsystems/gtm-department.md`](subsystems/gtm-department.md) | `experimental` | The go-to-market department: mission lifecycle, sixteen seats, what a repo must provide. |
| [`subsystems/codex-review.md`](subsystems/codex-review.md) | `experimental` | A scaffold for sending a diff to a second model for review, with its consent and safety gates. |
| [`subsystems/proof-video.md`](subsystems/proof-video.md) | `experimental` | The one YouTube pathway for every video: `youtube.py`, the Data API with a stored token, the PR route through `proof-video attach`, and the demo and on-demand route, `upload-file`; the how-to, `live/procedures/video-uploads.md`, is kept private. |
| [`subsystems/account-rotation.md`](subsystems/account-rotation.md) | `experimental` | Switching between your own paid accounts near a usage limit. The tool is not in this repo. |

## The Lane Control Plane and the runtime map

The lane system the author's setup runs since 2026-10-27 is the Lane Control Plane, an external package
installed separately; none of its files are in this repo. These pages describe it as it runs.

| Document | Tag | What it covers |
|---|---|---|
| [`lane-control-plane/README.md`](lane-control-plane/README.md) | `experimental` | The index: what a lane is, a ticket's life as a diagram, a part-to-page table for all sixteen parts, and where the system's state lives. |
| [`lane-control-plane/files-not-included.md`](lane-control-plane/files-not-included.md) | `experimental` | Every package file left out of this repository, with what each one does. |
| [`lane-control-plane/tickets-and-plans.md`](lane-control-plane/tickets-and-plans.md) | `experimental` | The ticket as the source of truth, its size class, and the plan a design-class ticket needs first. |
| [`lane-control-plane/starting-a-lane.md`](lane-control-plane/starting-a-lane.md) | `experimental` | Cutting a lane's worktree, naming its session, loading the lane rules, and resuming one. |
| [`lane-control-plane/implementer-loop.md`](lane-control-plane/implementer-loop.md) | `experimental` | The write, commit, review and fix loop, its round limits and its criterion ledger. |
| [`lane-control-plane/reviews-and-codex.md`](lane-control-plane/reviews-and-codex.md) | `experimental` | The reviewer of record, the Codex command line, outage handling and the Claude stand-ins. |
| [`lane-control-plane/pre-pr-checks.md`](lane-control-plane/pre-pr-checks.md) | `experimental` | The drift review and the soundness review that run before a pull request opens. |
| [`lane-control-plane/uat-and-browser.md`](lane-control-plane/uat-and-browser.md) | `experimental` | Browser acceptance runs in the lane's own browser, before the pull request and after the deployment. |
| [`lane-control-plane/landing-and-releases.md`](lane-control-plane/landing-and-releases.md) | `experimental` | Push, pull request and merge, the review budget, bundled releases and the production gate. |
| [`lane-control-plane/decisions-and-escalation.md`](lane-control-plane/decisions-and-escalation.md) | `experimental` | What a session settles alone, what it brings to the coordinator, and how the decision log is used. |
| [`lane-control-plane/coordinator.md`](lane-control-plane/coordinator.md) | `experimental` | The one session that starts lanes from the queue, relays questions and cuts releases. |
| [`lane-control-plane/console-and-accounts.md`](lane-control-plane/console-and-accounts.md) | `experimental` | The read-only view of every lane, the usage bank and the account tools. |
| [`lane-control-plane/session-hygiene.md`](lane-control-plane/session-hygiene.md) | `experimental` | Session titles and context notes, compaction carry-over, watching subagents, and saving and cleaning up a lane. |
| [`lane-control-plane/proof-videos.md`](lane-control-plane/proof-videos.md) | `experimental` | The narrated video made from a filmed local run, and when one is owed. |
| [`lane-control-plane/enforcement-hooks.md`](lane-control-plane/enforcement-hooks.md) | `experimental` | Every hook that refuses a step in the lane system, and what each one watches. |
| [`../AGENTS.md`](../AGENTS.md) | `experimental` | The entry page for a coding agent: how to explain this system and an ordered plan to build an equivalent. |
| [`runtime-map.md`](runtime-map.md) | `experimental` | Generated: every installed agent, hook, tool, library, procedure and command, and who owns it. |

## Accounts and sessions

Built 2026-10-29 beside the Lane Control Plane (an external package, installed separately; not in this
repo). Start at [`accounts-and-sessions/README.md`](accounts-and-sessions/README.md). Code that runs
without the Lane Control Plane: [`../live/`](../live/README.md).

| Document | Tag | What it covers |
|---|---|---|
| [`accounts-and-sessions/README.md`](accounts-and-sessions/README.md) | `experimental` | The big picture: several Claude accounts, many sessions, phone access, names. |
| [`accounts-and-sessions/account-folders-and-sign-in.md`](accounts-and-sessions/account-folders-and-sign-in.md) | `experimental` | One config folder per account; signing each in without pasting a code. |
| [`accounts-and-sessions/switching-accounts.md`](accounts-and-sessions/switching-accounts.md) | `experimental` | The account setup and the automatic switch: the Chrome profile map, the halt, keep-awake, adding an account, troubleshooting. |
| [`accounts-and-sessions/remote-control-watch.md`](accounts-and-sessions/remote-control-watch.md) | `experimental` | Keeping Remote Control on in every session; the no-keystroke reconnect. |
| [`accounts-and-sessions/session-names.md`](accounts-and-sessions/session-names.md) | `experimental` | Desktop names, phone titles and "(archive)" for finished lanes. |
| [`accounts-and-sessions/claude-in-chrome-per-account.md`](accounts-and-sessions/claude-in-chrome-per-account.md) | `experimental` | One Chrome profile per account; how it was tested; what macOS blocks. |
| [`accounts-and-sessions/vscode-only-sessions.md`](accounts-and-sessions/vscode-only-sessions.md) | `experimental` | Sessions open only as VS Code tabs; the guard; start, send, resume. |
| [`accounts-and-sessions/check-bypass-guard.md`](accounts-and-sessions/check-bypass-guard.md) | `experimental` | The guard that stops an agent switching off a check on its own. |
| [`../live/README.md`](../live/README.md) | `experimental` | Our own `~/.claude` tooling (the Remote Control watch, the VS Code session guard, the installer and the mirror among it): what is ours, how it is installed, tests. |

## Patterns

| Document | Tag | What it covers |
|---|---|---|
| [`patterns/estimate-feedback-loop.md`](patterns/estimate-feedback-loop.md) | `experimental` | Theory only: domain agents that check an engine's confident output and feed fixes back. No code here. |

## Agents

[`agents/README.md`](agents/README.md) is the generated roster (model, tools, who dispatches whom)
and is `core`. Each agent below has an explainer next to it.

**Everyday dev agents**

| Document | Tag | What it covers |
|---|---|---|
| [`agents/code-reviewer.md`](agents/code-reviewer.md) | `core` | Reviews a pending commit before it lands; returns findings and a blocker count; never edits. |
| [`agents/code-reviewer-standard.md`](agents/code-reviewer-standard.md) | `core` | Sonnet confirmatory pass on trivial changes (moderate routing on hold, OtherApp #nnnn); applies code-reviewer's rubric exactly; never edits. |
| [`agents/plan-reviewer.md`](agents/plan-reviewer.md) | `core` | Reviews a plan before any code is written, for completeness and root-cause fixes. |
| [`agents/implement.md`](agents/implement.md) | `core` | Writes code by targeted patch inside an assigned set of files; never touches git. |
| [`agents/test-writer.md`](agents/test-writer.md) | `core` | Writes tests of intended behavior and shows they fail without the fix. |
| [`agents/explore.md`](agents/explore.md) | `core` | Read-only codebase mapping that returns paths and signatures. |
| [`agents/git-ops.md`](agents/git-ops.md) | `core` | Path-scoped commits, issue lifecycle, PR text and CI audits; no push without a go-ahead. |
| [`agents/test-runner.md`](agents/test-runner.md) | `core` | Runs a named suite and reports counts, coverage and failures; can detect flakes. |
| [`agents/ci-monitor.md`](agents/ci-monitor.md) | `optional` | Polls one CI run to a result and reports failures as they appear. |
| [`agents/design-reviewer.md`](agents/design-reviewer.md) | `optional` | Advisory UI, UX and accessibility review against a repo's own design system. |
| [`agents/browser-ops.md`](agents/browser-ops.md) | `optional` | Drives one assigned browser-pool slot and reports structural facts only. |

**Oversight roster** (all `optional`; none edits code)

| Document | Tag | What it covers |
|---|---|---|
| [`agents/launch-director.md`](agents/launch-director.md) | `optional` | Ranks all work against the app's one goal and kills gold-plating. |
| [`agents/board-steward.md`](agents/board-steward.md) | `optional` | Keeps the issue tracker honest: dedupe, re-triage, truthful closes. |
| [`agents/sentinel.md`](agents/sentinel.md) | `optional` | Health, log and cost sweeps, and the audit of every scheduled job's heartbeat. |
| [`agents/consistency-auditor.md`](agents/consistency-auditor.md) | `optional` | Finds contradictions between docs, help copy, app text and backend behavior. |
| [`agents/test-architect.md`](agents/test-architect.md) | `optional` | Judges whether the test suite proves intent and whether logs are debuggable. |
| [`agents/trust-architect.md`](agents/trust-architect.md) | `optional` | Security, tenancy and money review; reviewer of record on trust-surface commits. |
| [`agents/product-qa.md`](agents/product-qa.md) | `optional` | Staging walkthroughs as a customer persona, with screenshots and severity scores. |
| [`agents/agentic-systems-architect.md`](agents/agentic-systems-architect.md) | `optional` | Audits the design of agents, loops and gates, including their cost. |
| [`agents/code-quality-architect.md`](agents/code-quality-architect.md) | `optional` | Code structure, coupling and debt trend, from a deterministic scan. |
| [`agents/admin-portal-architect.md`](agents/admin-portal-architect.md) | `optional` | Which admin-console pages work, and what the operator cannot see. |
| [`agents/observability-architect.md`](agents/observability-architect.md) | `optional` | Logging quality: correlation ids, error handling, alerts tied to real signals. |
| [`agents/devops-architect.md`](agents/devops-architect.md) | `optional` | Delivery and infrastructure: IaC drift, release and rollback safety. |
| [`agents/research-scout.md`](agents/research-scout.md) | `optional` | Prior-art checks on open-source code, with a license-checked verdict per finding. |
| [`agents/market-analyst.md`](agents/market-analyst.md) | `optional` | Competitor and market facts as dated deltas against a baseline. |
| [`agents/cost-strategist.md`](agents/cost-strategist.md) | `optional` | Vendor and cloud spend tally with keep, kill or downgrade framing. |

**GTM department** (all `experimental`; run by `marketing-director`; they advise and draft, none posts, publishes or spends)

| Document | Tag | What it covers |
|---|---|---|
| [`agents/marketing-director.md`](agents/marketing-director.md) | `experimental` | Runs a go-to-market mission through its phases and dispatches the bench. |
| [`agents/conversion-architect.md`](agents/conversion-architect.md) | `experimental` | Finds conversion friction on public funnel pages. |
| [`agents/brand-architect.md`](agents/brand-architect.md) | `experimental` | Visual identity of marketing surfaces: type, color, spacing, asset quality. |
| [`agents/content-strategist.md`](agents/content-strategist.md) | `experimental` | Headlines, page copy, email sequences, voice guide, video scripts. |
| [`agents/seo-architect.md`](agents/seo-architect.md) | `experimental` | Crawlability, schema markup, page speed, sitemaps, content gaps. |
| [`agents/paid-acquisition-strategist.md`](agents/paid-acquisition-strategist.md) | `experimental` | Ad account structure, budgets, bidding and CAC math; advisory only. |
| [`agents/pricing-economist.md`](agents/pricing-economist.md) | `experimental` | Questions the cost basis and price position; never reprices. |
| [`agents/video-producer.md`](agents/video-producer.md) | `experimental` | Shot lists, b-roll briefs and review of rendered cuts. |
| [`agents/local-presence-architect.md`](agents/local-presence-architect.md) | `experimental` | Local listings, name-address-phone consistency, review-response policy. |
| [`agents/social-media-strategist.md`](agents/social-media-strategist.md) | `experimental` | Organic social calendar, format mix and community policy; never posts. |
| [`agents/measurement-architect.md`](agents/measurement-architect.md) | `experimental` | Analytics events, tag-container governance, consent, metric definitions. |
| [`agents/revenue-ops-architect.md`](agents/revenue-ops-architect.md) | `experimental` | Speed to lead, routing, CRM hygiene and follow-up; never contacts a lead. |
| [`agents/gtm-analyst.md`](agents/gtm-analyst.md) | `experimental` | Read-only analyst that turns handed-over exports into scoreboard values. |
| [`agents/gtm-drafter.md`](agents/gtm-drafter.md) | `experimental` | Drafts short replies, captions and listing text; proposals only. |
| [`agents/gtm-checker.md`](agents/gtm-checker.md) | `experimental` | Checks drafts against claims, AI-content and compliance lists; pass or fail. |

**Venture department** (all `experimental`; drafts and plans, never sends, signs or spends)

| Document | Tag | What it covers |
|---|---|---|
| [`agents/venture-director.md`](agents/venture-director.md) | `experimental` | Runs one company's money missions and dispatches the venture bench. |
| [`agents/capital-and-exit-strategist.md`](agents/capital-and-exit-strategist.md) | `experimental` | Exit paths, buyer and investor maps, valuation ranges, deal structure. |
| [`agents/bizdev-outbound-strategist.md`](agents/bizdev-outbound-strategist.md) | `experimental` | Outbound campaign plans and target lists; never sends. |
| [`agents/partner-recruiter.md`](agents/partner-recruiter.md) | `experimental` | Shortlists and drafts for recruiting co-founders and advisors. |
| [`agents/hiring-specialist.md`](agents/hiring-specialist.md) | `experimental` | Role requirements, job posts, screening rubrics and interview guides; never posts. |

**Not portable**

| Document | Tag | What it covers |
|---|---|---|
| [`agents/trading-strategist.md`](agents/trading-strategist.md) | `experimental` | A second-opinion agent for one trading repo. Its explainer says it is outside the runtime bundle. |
