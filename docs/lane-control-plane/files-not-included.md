# Files not included

These are the Lane Control Plane package's files. None of them is in this repository: the package is installed separately into the engineer's home folder, and only descriptions of it are published here.
Each file below is described by what it is and does, in our own words, and the last column links to the part page that explains how it works together with the rest.

## Per-repo layer (`<repo>/`)

| File | What it is and does | Described in |
|---|---|---|
| `<repo>/.agents/skills/ticket-intake/SKILL.md` | A skill that agents invoke whenever a ticket is about to be filed. It walks through the duplicate search, the parent and root-cause links, the research block and an independent reviewer before anything is created. | [The ticket as the source of truth](tickets-and-plans.md#the-ticket-as-the-source-of-truth) |
| `<repo>/.agents/skills/ticket-intake/references/acceptance-tests.md` | Reference material the intake skill leans on when it turns a request into acceptance criteria and UAT steps that someone else could check as pass or fail. | [The ticket as the source of truth](tickets-and-plans.md#the-ticket-as-the-source-of-truth) |
| `<repo>/FOUNDATIONS.md` | Each registered repository supplies this file of foundational truths. They outrank every other instruction, name the human-only gates and define the narrow, case-by-case override that only a person can grant. | [Decisions and escalation](decisions-and-escalation.md#decisions-and-escalation) |

## Instruction and rule files (`~/.claude/`)

| File | What it is and does | Described in |
|---|---|---|
| `~/.claude/CLAUDE.md` | The engineer's global instruction file, loaded into every session. It carries each rule in a short form and points to the procedure file holding the full steps. | [Decisions and escalation](decisions-and-escalation.md#decisions-and-escalation) |
| `~/.claude/claude-md-ledger.md` | An on-demand history of why each global rule exists, filed under the rule it supports. It is read when someone asks about the reason, never loaded by default. | [Decisions and escalation](decisions-and-escalation.md#decisions-and-escalation) |
| `~/.claude/decisions-ledger.md` | The evidence store behind the decision log: dated citations and what each one settled. Sessions pull a single section of it by entry rather than reading the whole file. | [Decisions and escalation](decisions-and-escalation.md#decisions-and-escalation) |
| `~/.claude/decisions.md` | The decision log itself: a size-bounded set of rulings, each with a level and a boundary, loaded into every session so that a question already answered is not asked again. | [Decisions and escalation](decisions-and-escalation.md#decisions-and-escalation) |
| `~/.claude/grooming.md` | The procedure for condensing the decision log once it nears its size limits. A pass shortens entries and never deletes or promotes one. | [Decisions and escalation](decisions-and-escalation.md#decisions-and-escalation) |
| `~/.claude/lane-rules.md` | The extra rules that only a lane session loads, through a linked local file in the worktree. They cover finishing the ticket, the plan stage, drift checks, the criteria ledger, post-merge work and UAT. | [Starting a lane](starting-a-lane.md#starting-a-lane) |
| `~/.claude/settings.json` | Claude Code's own user settings. It is where every hook is registered against its event and matcher, where permission rules live, and where the status line command is named. | [Enforcement hooks](enforcement-hooks.md#enforcement-hooks) |
| `~/.claude/statusline.sh` | Draws the status line: working directory, branch, ticket, pull request, model, reasoning effort and a meter of how full the rule files are. It caches the slow pull-request lookup. | [Session hygiene](session-hygiene.md#session-hygiene) |
| `~/.claude/ticket-criteria.md` | The standard for judging a ticket: how acceptance criteria differ from UAT, what a local step must ship with, the definition of the size classes and the shape of the intake research block. | [The ticket as the source of truth](tickets-and-plans.md#the-ticket-as-the-source-of-truth) |

## Agents (`~/.claude/agents/`)

| File | What it is and does | Described in |
|---|---|---|
| `~/.claude/agents/consult-referee.md` | A read-only adjudicator called when a session rejects an answer from Codex or its stand-in. It tests both positions against the code and returns advice, never a ruling. | [Reviews, Codex and the stand-ins](reviews-and-codex.md#reviews-codex-and-the-stand-ins) |
| `~/.claude/agents/deep-soundness-reviewer.md` | A read-only adversarial reviewer for the security and lifecycle axes: authentication, secrets, sessions, concurrency, tenant isolation, untrusted input and dependencies. It tries Codex before falling back to a Claude run. | [Pre-PR checks](pre-pr-checks.md#pre-pr-checks) |
| `~/.claude/agents/drift-guardian.md` | A read-only checker that compares work with the ticket's own words and the repository's rules, and reports where the work narrowed, deferred or downgraded a requirement. | [Pre-PR checks](pre-pr-checks.md#pre-pr-checks) |
| `~/.claude/agents/implementer.md` | The one agent allowed to write code, commit and push. It reviews its own work with Codex, fixes what comes back and loops until the review is clean or a ceiling is reached. | [The implementer loop](implementer-loop.md#the-implementer-loop) |
| `~/.claude/agents/proof-video.md` | A background agent that takes an already-filmed UAT run, writes the narration and title cards, builds the video, verifies each spoken claim against the evidence and returns the file. | [Proof videos](proof-videos.md#proof-videos) |
| `~/.claude/agents/reader.md` | A read-only agent that does long reading for a main session, such as logs, tickets with comments or review threads, and hands back an answer with a receipt for each claim. | [Session hygiene](session-hygiene.md#session-hygiene) |
| `~/.claude/agents/reproducer.md` | Constructs, on a local stack only, a setting where a bug that another person reported can be seen. It follows a supplied recipe or writes the missing one, and never fixes anything. | [The ticket as the source of truth](tickets-and-plans.md#the-ticket-as-the-source-of-truth) |
| `~/.claude/agents/second-opinion.md` | The Claude stand-in for a Codex consult while Codex is proven down. It reads the code itself, points out what the proposed answer misses, and proposes the least costly check that would show it wrong. | [Reviews, Codex and the stand-ins](reviews-and-codex.md#reviews-codex-and-the-stand-ins) |

## Command-line tools (`~/.claude/bin/`)

| File | What it is and does | Described in |
|---|---|---|
| `~/.claude/bin/agent-watch` | Monitors the background subagents of one session by reading their logs and the running processes, printing a status line for each so that a stalled agent surfaces within minutes. | [Session hygiene](session-hygiene.md#session-hygiene) |
| `~/.claude/bin/build-review-agent` | A generator that assembles the Claude review agent from Codex's own built-in review guidance and the doctrine file, so both reviewers work from the same prompt. It is rerun after a Codex upgrade. | [Reviews, Codex and the stand-ins](reviews-and-codex.md#reviews-codex-and-the-stand-ins) |
| `~/.claude/bin/codex-agent` | Runs one of the read-only agent definitions on Codex with a brief file, and prints only the final message. Distinct exit codes tell the caller whether Codex was down, stalled or misconfigured. | [Reviews, Codex and the stand-ins](reviews-and-codex.md#reviews-codex-and-the-stand-ins) |
| `~/.claude/bin/codex-available` | A probe that asks whether the local Codex CLI can answer right now. One exit code means unavailable and another means a local fault, and only repeated unavailability counts as an outage. | [Reviews, Codex and the stand-ins](reviews-and-codex.md#reviews-codex-and-the-stand-ins) |
| `~/.claude/bin/codex-quota` | Reports how much of the Codex usage window remains, taken from Codex's own session logs at no cost, and exits non-zero when the margin is nearly gone. | [Lane Console, lane-state and accounts](console-and-accounts.md#lane-console-lane-state-and-accounts) |
| `~/.claude/bin/codex-uat` | Dispatches UAT browsing work to Codex, pointed at the signed-in browser that belongs to the lane. The sandbox it runs in writes only to its own workspace, and the lane's driver lock is held throughout. | [UAT and the lane browser](uat-and-browser.md#uat-and-the-lane-browser) |
| `~/.claude/bin/control-plane-status` | Says which version of the control plane is installed, what an update would touch and whether each registered repository is ready for lanes. It can also record an install. | [Lane Console, lane-state and accounts](console-and-accounts.md#lane-console-lane-state-and-accounts) |
| `~/.claude/bin/decision-evidence` | Prints the ledger sections behind one decision-log entry, optionally filtered by a search term, so a session never has to load the whole ledger. | [Decisions and escalation](decisions-and-escalation.md#decisions-and-escalation) |
| `~/.claude/bin/decision-stats` | Summarises how much the decision log is deciding: how often an entry settled a question, how often a question still went to the engineer, and how often a ruling was overridden. | [Decisions and escalation](decisions-and-escalation.md#decisions-and-escalation) |
| `~/.claude/bin/lane-browser` | Manages one signed-in browser per lane, shared between Claude and Codex over a local debugging port. It starts, shows, hides, signs in, checks and stops the browser and holds the lifecycle lock. | [UAT and the lane browser](uat-and-browser.md#uat-and-the-lane-browser) |
| `~/.claude/bin/lane-config` | The shell-side reader of the control plane's configuration: a repository's fields, standing permissions, integrations and which registered repository a path belongs to. Its exit codes separate set, absent and not applicable. | [Starting a lane](starting-a-lane.md#starting-a-lane) |
| `~/.claude/bin/lane-console` | Shows the Lane Console in a standalone window that lives outside every session, or serves it over a private tunnel; it also reports status and stops the server. | [Lane Console, lane-state and accounts](console-and-accounts.md#lane-console-lane-state-and-accounts) |
| `~/.claude/bin/lane-deploy-watch` | Follows a lane's pull request through to its merge, then waits for the dev deployment to serve that merge, printing a line when the watch ends or fails. | [Push, PR and merge](landing-and-releases.md#push-pr-and-merge) |
| `~/.claude/bin/lane-desk` | Puts a lane's green pull request on the team's optional review queue, asks for re-review after a fix round and reports where the request stands. It never claims a review itself. | [Push, PR and merge](landing-and-releases.md#push-pr-and-merge) |
| `~/.claude/bin/lane-help` | Lists every lane command and slash command grouped by when a lane needs it, reading each description from the command's own file. A check mode flags commands missing from the list. | [Lane Console, lane-state and accounts](console-and-accounts.md#lane-console-lane-state-and-accounts) |
| `~/.claude/bin/lane-rules-link` | Makes a worktree load the lane rules by linking a local instruction file to the shared rules file, and keeps the link out of commits. It reports whether the link already existed. | [Starting a lane](starting-a-lane.md#starting-a-lane) |
| `~/.claude/bin/lane-state` | A non-mutating overview of all lanes across the registered repositories, as text or JSON. It also keeps the history and statistics, runs the shared watch pass and delivers events to lane sessions. | [Lane Console, lane-state and accounts](console-and-accounts.md#lane-console-lane-state-and-accounts) |
| `~/.claude/bin/lane-ticket` | The single route to the issue tracker. It resolves, views, comments on, creates, moves and closes tickets, applies the intake checks and refuses the moves that are reserved for a person. | [The ticket as the source of truth](tickets-and-plans.md#the-ticket-as-the-source-of-truth) |
| `~/.claude/bin/playwright-mcp` | Starts the Playwright MCP server on behalf of a session. Inside a lane it aims the server at a relay so browser tools drive the lane's own browser, and it prefixes page titles with the ticket. | [UAT and the lane browser](uat-and-browser.md#uat-and-the-lane-browser) |
| `~/.claude/bin/playwright-signin` | Opens a visible browser at the app's sign-in page, lets the person sign in, and saves the resulting browser state for lane browsers to start from. It never types a credential. | [UAT and the lane browser](uat-and-browser.md#uat-and-the-lane-browser) |
| `~/.claude/bin/proof-video` | The proof-video toolchain's entry point. It records the UAT run, tracks attempts, builds and verifies the video, attaches it to the ticket and answers whether a video is still owed. | [Proof videos](proof-videos.md#proof-videos) |
| `~/.claude/bin/reviewdesk` | A wrapper around the review queue's agent command, run with the stored credential passed through the environment. It lists, shows, submits and asks for re-review. | [Push, PR and merge](landing-and-releases.md#push-pr-and-merge) |
| `~/.claude/bin/reviewdesk-login` | Asks the engineer for the review queue's agent credential with hidden input, checks that the queue accepts it and stores it readable only by them. | [Push, PR and merge](landing-and-releases.md#push-pr-and-merge) |
| `~/.claude/bin/uat` | Runs a ticket's browser UAT through Codex if it can answer, and through Claude otherwise. The modes are local, spot-check and dev, and the verbatim steps come from a prompt file. | [UAT and the lane browser](uat-and-browser.md#uat-and-the-lane-browser) |

## Slash commands (`~/.claude/commands/`)

| File | What it is and does | Described in |
|---|---|---|
| `~/.claude/commands/lane-cleanup.md` | Run from a main checkout after a lane's PR has merged and its session has closed. It tears down the lane's worktree, stack and leftovers and reports what it removed. | [Lane save and cleanup](session-hygiene.md#lane-save-and-cleanup) |
| `~/.claude/commands/lane-help.md` | A thin wrapper that runs the command lister and shows its table to the engineer unchanged. | [Lane Console, lane-state and accounts](console-and-accounts.md#lane-console-lane-state-and-accounts) |
| `~/.claude/commands/lane-resume.md` | Continues a lane that is not currently open in any session, from a fresh session, restoring the lane rules and the plan stage if one is owed. | [Starting a lane](starting-a-lane.md#starting-a-lane) |
| `~/.claude/commands/lane-save.md` | Writes a lane's state to the ticket and a handoff file before the session ends, so the lane can be continued or cleaned up without this session's memory. | [Lane save and cleanup](session-hygiene.md#lane-save-and-cleanup) |
| `~/.claude/commands/lane-start.md` | Starts work on a ticket: reads and judges it, cuts the lane, names the session, writes the plan for design-class work and briefs the implementer. | [Starting a lane](starting-a-lane.md#starting-a-lane) |
| `~/.claude/commands/review-pr.md` | An ad-hoc, read-only review of a pull request that the engineer asks for. It uses Claude's review agent by default and posts nothing to the pull request. | [Reviews, Codex and the stand-ins](reviews-and-codex.md#reviews-codex-and-the-stand-ins) |
| `~/.claude/commands/uat-handoff.md` | Writes the ticket's post-merge UAT onto it as a single self-contained comment. The lane drafts it once its local UAT is green and carries it out after the deployment serves the merge. | [UAT and the lane browser](uat-and-browser.md#uat-and-the-lane-browser) |

## Hooks (`~/.claude/hooks/`)

| File | What it is and does | Described in |
|---|---|---|
| `~/.claude/hooks/agent-watch-reminder.sh` | Runs after a subagent is dispatched and when a session stops, and reminds the session to start the watch whenever a background subagent is running without one. | [Enforcement hooks](enforcement-hooks.md#enforcement-hooks) |
| `~/.claude/hooks/codex-pre-review-gate.sh` | Blocks pushes and pull-request creation until every commit being published has a recorded pre-review, and tells the session how to obtain and stamp one. | [Enforcement hooks](enforcement-hooks.md#enforcement-hooks) |
| `~/.claude/hooks/codex-quota-warn.sh` | Warns a session when the Codex usage window is nearly spent, at session start, on prompt submission and before any call that runs Codex. It stays quiet while there is headroom. | [Enforcement hooks](enforcement-hooks.md#enforcement-hooks) |
| `~/.claude/hooks/compact-carry.py` | Before a compaction it saves the engineer's own messages, the answers they gave to questions and any question still awaiting a reply. Afterwards it returns that text unchanged beside the summary. | [Enforcement hooks](enforcement-hooks.md#enforcement-hooks) |
| `~/.claude/hooks/decision-stat-harvest.sh` | A stop-time backstop that records an inferred use when a session's last message credits a decision-log entry it never recorded, marking the record as inferred. | [Enforcement hooks](enforcement-hooks.md#enforcement-hooks) |
| `~/.claude/hooks/decisions-groom.sh` | Runs after the decision log is edited and tells the session when the log has crossed its size threshold, whether to groom at once or to ask depending on the standing permission. | [Enforcement hooks](enforcement-hooks.md#enforcement-hooks) |
| `~/.claude/hooks/escalation-check.prompt.md` | The template given to the small model that judges a stopping message. It says when to push back once and carries a placeholder where the session's final message is inserted. | [Enforcement hooks](enforcement-hooks.md#enforcement-hooks) |
| `~/.claude/hooks/escalation-check.sh` | A stop hook that pushes back once when a session quits on an obstacle it never tried, or asks a question the decision log already answers. Cheap deterministic checks run before any model call. | [Enforcement hooks](enforcement-hooks.md#enforcement-hooks) |
| `~/.claude/hooks/gate-commands.py` | The shared reader of tool-call payloads for the three gate hooks. It works out what a command really commits or pushes and refuses by default when it cannot read the call. | [Enforcement hooks](enforcement-hooks.md#enforcement-hooks) |
| `~/.claude/hooks/implementer-gate.sh` | Denies code edits, commits and pushes made anywhere except inside the implementer agent, so the review loop cannot be skipped. | [Enforcement hooks](enforcement-hooks.md#enforcement-hooks) |
| `~/.claude/hooks/implementer-rounds-gate.sh` | Enforces the finite number of review rounds that the implementer's loop is allowed, turning a budget that was only prose into a ceiling. | [Enforcement hooks](enforcement-hooks.md#enforcement-hooks) |
| `~/.claude/hooks/lane-context.sh` | Runs at session start and tells the session which lane it is in, recomputed from the repository and its configuration, and whether another session already occupies it. | [Enforcement hooks](enforcement-hooks.md#enforcement-hooks) |
| `~/.claude/hooks/lane-deployment-guard.sh` | A guard that stops a lane's commands from targeting a protected shared deployment. It is active only for repositories whose per-lane stack uses the isolated-backend driver. | [Enforcement hooks](enforcement-hooks.md#enforcement-hooks) |
| `~/.claude/hooks/lane-merge-watch.sh` | Runs when the engineer submits a prompt and tells the lane if its pull request has merged, so post-merge work starts even when nobody reported the merge. | [Enforcement hooks](enforcement-hooks.md#enforcement-hooks) |
| `~/.claude/hooks/ticket-session-title.sh` | Names a session after the ticket when its working folder is inside a lane's worktree, for sessions that entered the lane after they started. | [Enforcement hooks](enforcement-hooks.md#enforcement-hooks) |

## Configuration (`~/.claude/lanes/`)

| File | What it is and does | Described in |
|---|---|---|
| `~/.claude/lanes/config.json` | Configuration at the level of the user: permissions the engineer approved ahead of time when installing, plus optional integrations such as a review queue and a stored sign-in. | [Starting a lane](starting-a-lane.md#starting-a-lane) |

## Libraries (`~/.claude/lib/`)

| File | What it is and does | Described in |
|---|---|---|
| `~/.claude/lib/codex-uat-sandbox.sh` | The single definition of how a browser UAT is run on Codex: a sandbox that can write only to the run's workspace and can reach the network. Both UAT tools source it. | [UAT and the lane browser](uat-and-browser.md#uat-and-the-lane-browser) |
| `~/.claude/lib/decision-stat.sh` | Appends one decision event to the statistics file, whether an entry settled a question, a question escalated anyway or a ruling was overridden. | [Decisions and escalation](decisions-and-escalation.md#decisions-and-escalation) |
| `~/.claude/lib/decisions-usage.sh` | Reports the fill level of the decision log as the larger of two ratios, entries against their limit and bytes against theirs. The groomer and the status line share it. | [Decisions and escalation](decisions-and-escalation.md#decisions-and-escalation) |
| `~/.claude/lib/git-publish-calls.py` | A helper for the two push gates. It lists the commit and push calls inside a shell command and the repository each one acts on, and declines any shape it cannot read. | [Enforcement hooks](enforcement-hooks.md#enforcement-hooks) |
| `~/.claude/lib/lane-browser/signin.py` | A helper run by the lane browser tool. It loads the saved sign-in into the lane's browser over the debugging port, opens the app and confirms the session is signed in. | [UAT and the lane browser](uat-and-browser.md#uat-and-the-lane-browser) |
| `~/.claude/lib/lane-console/console.html` | The single page the console server serves. It builds everything from text nodes so that review text and titles cannot inject markup. | [Lane Console, lane-state and accounts](console-and-accounts.md#lane-console-lane-state-and-accounts) |
| `~/.claude/lib/lane_config.py` | The sole code path that reads lane configuration, user-level and per repository, with three states for each optional value. The shell tool of the same purpose is a thin front for it. | [Starting a lane](starting-a-lane.md#starting-a-lane) |
| `~/.claude/lib/lane_shared.py` | Definitions the lane tools share rather than copy: the browser interpreter and Chromium location, env-file reading, the ticket description fingerprint, size-class and intake-block parsing, and ticket-reference matching. | [The ticket as the source of truth](tickets-and-plans.md#the-ticket-as-the-source-of-truth) |
| `~/.claude/lib/playwright-relay.py` | Answers the Playwright server's browser-discovery request at the instant it connects, pointing it to the lane's own browser, so the right browser is used however the session was opened. | [UAT and the lane browser](uat-and-browser.md#uat-and-the-lane-browser) |
| `~/.claude/lib/proof-video/capture.py` | Records every page of a lane browser as an observer over the debugging port while someone else drives it, saving timestamped frames and an index of them. | [Proof videos](proof-videos.md#proof-videos) |
| `~/.claude/lib/proof-video/compose.py` | The Linux build step that plays the edit program into the final video with ffmpeg, drawing captions, placing voice lines and normalising the loudness. | [Proof videos](proof-videos.md#proof-videos) |
| `~/.claude/lib/proof-video/compose.swift` | The macOS build step that does the same composition with the system media framework. The Linux script is its counterpart. | [Proof videos](proof-videos.md#proof-videos) |
| `~/.claude/lib/proof-video/render.py` | Generates the cards, the subtitle overlays and the cut list that the composer plays, from the ticket record and the narration spec. | [Proof videos](proof-videos.md#proof-videos) |
| `~/.claude/lib/proof-video/sheet.py` | Builds a one-page contact sheet with a still and the spoken text for each narration line, so a reviewer can confirm each claim is on screen. | [Proof videos](proof-videos.md#proof-videos) |
| `~/.claude/lib/proof-video/voice.py` | Turns every narration line into audio through a hosted speech service in one calm voice, evens out each clip's loudness and records the durations. | [Proof videos](proof-videos.md#proof-videos) |
| `~/.claude/lib/proof-video/wav.py` | Parses PCM audio while ignoring the length fields in its header, since the speech service puts placeholder sizes there when it streams. | [Proof videos](proof-videos.md#proof-videos) |
| `~/.claude/lib/review_desk.py` | Defines once how lane tools read and write a pull request on the optional review queue, and what happens when that integration is absent: a plain GitHub review request. | [Push, PR and merge](landing-and-releases.md#push-pr-and-merge) |

## Procedures (`~/.claude/procedures/`)

| File | What it is and does | Described in |
|---|---|---|
| `~/.claude/procedures/decision-log.md` | The steps for recording what the decision log decided, adding or correcting an entry after the engineer answers, and how entries are levelled and kept within bounds. | [Decisions and escalation](decisions-and-escalation.md#decisions-and-escalation) |
| `~/.claude/procedures/green-to-merged.md` | What a lane does from a green pull request through the merge handoff, the watch, post-merge steps, the dev UAT and any follow-up fix after a UAT failure. | [Push, PR and merge](landing-and-releases.md#push-pr-and-merge) |
| `~/.claude/procedures/lane-console.md` | How to answer questions about lane state, tokens and lane commands from the tool that prints them rather than from memory. | [Lane Console, lane-state and accounts](console-and-accounts.md#lane-console-lane-state-and-accounts) |
| `~/.claude/procedures/lane-wind-down.md` | The steps for ending a lane: save first, then name the one cleanup command, and print the safe-to-close marker only when its conditions hold. | [Lane save and cleanup](session-hygiene.md#lane-save-and-cleanup) |
| `~/.claude/procedures/main-session-context.md` | When a main session should read for itself and when it should hand the reading to the reader agent, and what it must keep across a compaction. | [Session hygiene](session-hygiene.md#session-hygiene) |
| `~/.claude/procedures/review-pr.md` | The detailed steps behind the ad-hoc pull-request review command, including which reviewer is used and what is never posted. | [Reviews, Codex and the stand-ins](reviews-and-codex.md#reviews-codex-and-the-stand-ins) |
| `~/.claude/procedures/uat-runs.md` | The rules for every browser UAT run: when a lane is ready for one, how the verbatim steps are handed over, the driver lock, filming and the dev UAT. | [UAT and the lane browser](uat-and-browser.md#uat-and-the-lane-browser) |
| `~/.claude/procedures/watch-subagents.md` | How the subagent watch is armed and re-armed, what each status line obliges the session to do, and when a stuck or leftover agent is stopped. | [Session hygiene](session-hygiene.md#session-hygiene) |

## Lane Console add-on (`~/.claude/skills/lane-console/`)

| File | What it is and does | Described in |
|---|---|---|
| `~/.claude/skills/lane-console/.claude-plugin/plugin.json` | Package manifest for the console extension: its name, version, blurb and where its type definitions sit. | [Lane Console, lane-state and accounts](console-and-accounts.md#lane-console-lane-state-and-accounts) |
| `~/.claude/skills/lane-console/hooks/hooks.json` | Lists the single module that the extension loads at startup. | [Lane Console, lane-state and accounts](console-and-accounts.md#lane-console-lane-state-and-accounts) |
| `~/.claude/skills/lane-console/hooks/register.tsx` | Source of the extension. It opens the console pane, refreshes the lane snapshot each minute and, inside a lane, delivers the lane's new watch events to the session and acknowledges them. | [Lane Console, lane-state and accounts](console-and-accounts.md#lane-console-lane-state-and-accounts) |
| `~/.claude/skills/lane-console/tests/console.test.ts` | Tests of the console pane against a made-up snapshot covering lanes that are waiting, building, finished or unnamed. | [Lane Console, lane-state and accounts](console-and-accounts.md#lane-console-lane-state-and-accounts) |
| `~/.claude/skills/lane-console/tests/delivery.test.ts` | Tests of the event delivery path: the add-on asks lane-state for a lane's events, passes them on as one message and then acknowledges them. | [Lane Console, lane-state and accounts](console-and-accounts.md#lane-console-lane-state-and-accounts) |
| `~/.claude/skills/lane-console/types/index.d.ts` | Typings for the console's state: the snapshot, step statuses, waiting items and how the last refresh went. | [Lane Console, lane-state and accounts](console-and-accounts.md#lane-console-lane-state-and-accounts) |

## Codex side (`~/.codex/`)

| File | What it is and does | Described in |
|---|---|---|
| `~/.codex/AGENTS.md` | Codex's own standing instructions. It is an index that sends Codex to the right workflow file for each kind of work, and tells it to report a file it cannot read. | [Reviews, Codex and the stand-ins](reviews-and-codex.md#reviews-codex-and-the-stand-ins) |
| `~/.codex/browser-uat.md` | What Codex must know to run a UAT: the difference between the author's local precheck and the dev UAT, and how it reaches the lane browser and its sign-in. | [UAT and the lane browser](uat-and-browser.md#uat-and-the-lane-browser) |
| `~/.codex/config.toml` | Codex CLI settings: the model and reasoning effort, the Playwright server pointed at the lane launcher, and a notification helper, inside a block marked as installed by the control plane. | [UAT and the lane browser](uat-and-browser.md#uat-and-the-lane-browser) |
| `~/.codex/production-issue-ticket-workflow.md` | The workflow Codex follows when asked for a ticket about a problem seen on a production deployment: gathering evidence and assembling a scrubbed reconstruction package for engineers. | [The ticket as the source of truth](tickets-and-plans.md#the-ticket-as-the-source-of-truth) |
| `~/.codex/review-instructions.md` | The review doctrine applied to every Codex review: deep review on the first pass, a trust-boundary section read first and a list of defect classes that linters and type checkers miss. | [Reviews, Codex and the stand-ins](reviews-and-codex.md#reviews-codex-and-the-stand-ins) |

## Local launchers (`~/.local/bin/`)

| File | What it is and does | Described in |
|---|---|---|
| `~/.local/bin/lane-stack` | Gives each lane its own local stack. Its driver runs the repository's own up, health and down commands with the lane's identity and port range in the environment, or builds an isolated backend. | [Starting a lane](starting-a-lane.md#starting-a-lane) |
| `~/.local/bin/new-lane` | Opens a rigged lane for a ticket: resolves the repository from the registry, cuts the worktree and branch, links the rules, names the session and can list, resume or diagnose lanes. | [Starting a lane](starting-a-lane.md#starting-a-lane) |
