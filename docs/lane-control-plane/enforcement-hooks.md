# Enforcement hooks

Prose rules in a lane system get forgotten, so the rules that matter are also wired in as hooks that fire at fixed moments of a session.
This page lists every hook the installed system registers, when each fires, what it refuses or adds, and how a session gets past a refusal.

## Enforcement hooks

```mermaid
flowchart TD
    A["Session starts or resumes"] --> B["Start hooks add lane facts, quota and queue warnings, and open the console"]
    B --> C["Engineer submits a prompt"]
    C --> D["Prompt hooks register the coordinator, title the session, report a merged pull request"]
    D --> E["Model picks a tool call"]
    E --> F["Before-tool hooks inspect the call"]
    F --> G{"Any hook refuses"}
    G -->|"yes"| H["Refusal reason goes back to the model"]
    H --> E
    G -->|"no"| I["Tool runs"]
    I --> J["After-tool hooks add warnings, back up work, scrub secrets"]
    J --> E
    E --> K["Model ends its turn"]
    K --> L["Stop hooks may push back once"]
    L --> C
    C -.-> M["Context nearly full: the compaction hook saves the engineer's words"]
    M -.-> N["Next start replays the saved words"]
```

### What it is for

The hooks turn the lane workflow's rules into something a session cannot forget or talk itself out of. They keep every code change inside the implementer's review loop, keep unreviewed commits from being published, keep the coordinator from editing anything, stop checks being switched off, keep a lane away from shared deployments, and keep work from being lost to a reboot or a flat battery. A second group is gentler: it adds facts and reminders to a session's context and never blocks.

The system registers 43 hook entries in the user settings, covering 32 distinct hook programs. A sweep of the settings file counted them by event: 15 before a tool call, 7 after a tool call, 7 at turn end, 6 at session start, 7 at prompt submit and 1 before compaction. Several programs are registered under more than one event or matcher, which is why 43 entries come from 32 programs.

Three kinds of hook exist:

- **Gates** refuse a tool call outright and print a reason the session reads on its next step.
- **Pushes back** block a turn from ending, once, and say what is missing.
- **Notices** only add context or write a record. They never block, and any internal failure in them is silent.

Gates for the lane workflow all share two traits. They apply only where the rule applies (inside a lane, in the primary checkout of a repository that uses lanes, or only in the coordinator's session), and they say so in their refusal text. Most of them fail closed when they cannot read a command well enough to judge it, and fail open for sessions the rule does not concern.

A few hooks in the same settings file belong to a separate safety bundle the runtime also ships rather than to the lane system itself. They are covered in short at the end of the rules section.

### What triggers it

Each hook is bound to one of six events, and to a matcher naming which tool calls it looks at.

- **Session start.** Fires when a session starts, resumes or clears, and again after a compaction. Some entries narrow to start, resume and clear only; one narrows to the compaction case.
- **Prompt submit.** Fires when the engineer sends a message, before the model sees it. A hook here can add context, or refuse the prompt.
- **Before a tool call.** Fires with the tool's name and input. The matchers used are: shell commands; file writes and edits; the agent-dispatch tool; the question box tool; and browser tools.
- **After a tool call.** Fires with the result. Matchers include file writes and edits, agent dispatch and messaging, browser tools, and in two cases every tool.
- **Stop.** Fires when the model finishes a turn. A hook may block the stop, which makes the model keep working with the hook's message as its next instruction. The platform ends the turn anyway after a run of consecutive blocks, so a stop-time rule holds only up to that limit.
- **Before compaction.** Fires when the conversation is about to be summarised.

Every hook entry carries a timeout of 5 to 45 seconds, except the dispatch gate: its internal budget is 150 seconds and its timeout 180 seconds (raised from 30 seconds by a main-checkout session after CAR-135 merges); the heaviest of the rest are the stop-time judges (45 seconds). A hook that exceeds its timeout is killed, and the platform proceeds unless the entry blocks on failure, as the dispatch gate's does, so the slow gates carry their own internal time budgets, inside their timeouts, and refuse by name rather than run long.

### What it reads and writes

Hooks are stateless programs. What they know comes from the payload on standard input (session id, working directory, tool name, tool input, and on stop the last assistant message and transcript path), from the repository and git, and from state they keep under the installed tree.

- **The lane's git directory** (the linked-worktree folder inside the repository's git directory) holds per-lane records: the pre-review marker with the last reviewed commit, the implementer's round ledger and round log, the implementer gate's decision log, the "merge noticed" marker and the owed-review list. Being inside the git directory, none of it is ever committed.
- **`~/.claude/state/`** holds the machine-wide records: the bypass approval folder and the bypass decision log, the question-box off switch, turn records and decision log, the queue-action off switch and log, the compaction carry folder, battery stamps, the snapshot log, the coordinator record, the overflow queue of held issue filings and the remote-control sessions file.
- **The ticket** is read by the dispatch gate for ledgers, drift reviews and criteria; it is the one hook that also posts to the ticket, writing a numbered marker comment each time it admits a dispatch.
- **Git config** supplies each lane's recorded base, which the dispatch gate and the branch-cut exception both consult.
- **The lane registry** (`~/.claude/lanes/repos/`, read through the lane-config tool) tells hooks which repositories have lanes and what each repository's settings are.
- **Hidden git refs** under a wip namespace receive the periodic backup of uncommitted work.

### The rules it enforces

Hooks are grouped by the moment they fire. Each item gives the moment, the behaviour, and the way past a refusal.

**Before a tool call: protecting the review loop**

#### `implementer-gate.sh`

- **Fires:** before file edits, file writes and notebook edits, and before shell commands that commit, push or open a pull request.
- **Behaviour:** only the implementer agent may change files or publish inside a lane. The main session and every other subagent are refused, and the refusal says to dispatch the implementer. What counts is which lane the call targets, wherever the session itself sits, so a session in one lane cannot write into a sibling lane. For shell commands it reads the call with a shell reader that sees through quoting and git's global options. A dry run or a remote-branch deletion is exempt. A call whose shape the reader cannot follow (a background job, a substitution, a loop, a push routed through another program) is still gated if the session is in a lane or the text names one. Outside lanes it does nothing, unless the engineer widens its reach with the all-repos switch. Every decision is appended to a log in the lane's git directory, so "is it firing" is answerable.
- **Way past:** none for a session. A bypass variable exists, but it is the engineer's alone to set, and the bypass hook below refuses a session that tries.

#### `implementer-rounds-gate.sh`

- **Fires:** before shell commands, and before the dispatch of the Claude review agent.
- **Behaviour:** puts a finite number of review rounds on the implementer. One round is one invocation of the Codex review command by the implementer, or one dispatch of the stand-in review agent; both draw from the same budget and clock, so switching to the stand-in cannot dodge the ceiling. Probing with a help flag and polling a backgrounded review do not count. Defaults: 5 rounds and 45 minutes per run, and a run is considered over after 90 idle minutes. Separately, in a lane, a per-ticket ledger in the lane's git directory counts every round across all dispatches with no idle reset, with a ceiling of 10; the lane session can extend that ceiling by 2, once per ticket, once a Codex consult has said the design holds. Only calls from the implementer are counted; the main loop and other agents pass untouched. Each decision is logged to a file in the git directory.
- **Way past:** raising a ceiling, resetting a count or skipping the gate is the engineer's call, made through environment knobs that the bypass hook keeps out of a session's hands. At the cap, a session reports to the coordinator rather than working around it.

#### `codex-pre-review-gate.sh`

- **Fires:** before shell commands that push or open a pull request, in a lane, or in the primary checkout of a repository that uses lanes.
- **Behaviour:** refuses the push or the pull request unless every commit it would publish has been recorded as reviewed. It works from a marker file in the git directory holding the last reviewed commit; a push is approved only when each commit sent is that commit or one of its ancestors, so any new commit re-gates. For a pull request the head must qualify. The hook never performs a review; its denial instructs the session to review first and stamp the marker as the very last step, only when clean. Anything it cannot follow (a commit chained before the push in the same command, a background push, a push run through another program, a variable subcommand, an unresolved repository) is refused, and the session is told to issue the push by itself. It fails closed if its reader cannot run. Elsewhere it stays out of the way unless widened by its all-repos switch.
- **Way past:** run the review, fix the findings, stamp the marker with the reviewed head and push again. While the review tool is down, the Claude review agent's clean verdict may stamp the marker, with every commit so reviewed listed as owed for a later Codex review. A per-call skip variable exists and is the engineer's alone.

#### `dispatch-drift-gate.py`

- **Fires:** before the dispatch of an agent, in a lane.
- **Behaviour:** refuses an implementer dispatch whose prompt does not carry an acceptance-criteria ledger and exactly one kind line (advances, safety-floor finding, or maintenance). The ledger must match the ticket's live criteria entry for entry, a MET criterion must carry a real receipt, and a criterion that was MET and is now marked UNMET must be flagged as reopened. It also refuses a new dispatch when the previous run left no ledger comment on the ticket, refuses the second dispatch until a drift review is posted, and refuses again when the last two dispatches moved no criterion to MET until another drift review is posted. Maintenance dispatches are limited to a fixed list of bounded operations (base sync, conflict merge, owed review, requested change, cap landing, pull-request open), each with its own precondition checked against git and the tracker; the maintenance brief must be exactly what the tool's own generator prints. When it admits a dispatch it posts a numbered marker comment on the ticket, records the dispatch in a per-ticket file under the repository's git common directory, and re-reads the ticket afterwards to re-run its checks against only the lane's own comments. Only comments by the lane's own tracker login are trusted. It fails closed on any tracker, remote or login problem and has a 150-second budget, each call under its own limit. Two simultaneous dispatches on one ticket: the second is refused and told to retry. The full ledger and drift rules are in [the implementer loop](implementer-loop.md#the-implementer-loop) and [pre-PR checks](pre-pr-checks.md#pre-pr-checks).
- **Way past:** fix what the refusal names: post the missing ledger comment, run the drift check and post its report, or use the generator for a maintenance brief. The off switch is an environment variable set where the platform was launched; only the engineer sets it, through the coordinator's question box.

#### `no-check-bypass.py`

- **Fires:** before shell commands, file writes, edits, multi-edits and notebook edits.
- **Behaviour:** refuses any command that sets or exports a way to switch a check off. That covers any variable with skip, bypass or no-verify as a word of its name, the engineer-only gate knobs (round ceilings and resets, the all-hooks disable switch, the temp-folder guard switch, the hook-runner disable), the no-verify flag on any git command (including accepted abbreviations, and the short form on a commit), and any attempt to point git's hooks path elsewhere by config. It sees these through inline assignment, exports, wrappers, nested shells, eval, here-documents and run-with-env tools, and refuses a value that merely names a switch. When it cannot read the shell well enough and a switch name appears in the text, it refuses; merely reading or searching for such a name is allowed. It also protects its own approval folder and decision log: any command that writes there, and any file tool aimed there, is refused.
- **Way past:** the engineer creates, outside any session, a one-shot approval file named by the hash of the exact command text; the refusal prints that identifier. The next identical command runs once and the file is consumed; it expires after 30 minutes. Every refusal and every approval used is logged without the command text. A switch hidden inside a script file or assembled at run time is outside what the hook can see, so it is a guardrail against shortcuts, not a sandbox.

#### `tmp-work-guard.py`

- **Fires:** before shell commands (the refusal), and after file writes (a warning).
- **Behaviour:** keeps durable work out of the temporary folders the operating system wipes at reboot. It refuses commands that would place a repository there: a clone, a worktree add, or a recursive copy of a repository into a temp location, following wrappers, nested shells and variables set earlier in the same command. The refusal names the proper home, a work folder under the plans area. After a file write in those folders it only warns, except under the harness's own scratchpad area, which is allowed on purpose.
- **Way past:** use the named work folder. The disable switch is the engineer's.

#### `lane-deployment-guard.sh`

- **Fires:** before shell commands, inside a lane whose repository configures the isolated hosted-backend kind of local stack. Anywhere else it exits immediately and writes nothing.
- **Behaviour:** a lane must never aim a deployment or stack command at a shared deployment. Any command that looks like it starts the app stack or touches the backend's CLI is judged: the guard resolves which deployment the call would reach from selectors, environment files and the lane's own ownership record inside its backend folder, and refuses unless the target is provably the lane's own. It refuses when a protected deployment (named in the repo's configuration) appears anywhere in the call, when the target cannot be resolved, when an opaque credential stands in for a target, when a command or script path leaves the lane, when an implicit production target would be used, and on any parse problem. It never evaluates the command and never sources environment files. Each decision is written to a log in the lane's git directory, and if that log cannot be written, gated calls are refused.
- **Way past:** aim the call at the stack this lane runs for itself; if that stack is not up yet, start it with the lane-stack tool. The one-call skip variable belongs to the engineer, and the refusal text says the session stops and asks rather than skipping.

**Before a tool call: role, filing and session rules**

#### `coordinator-guard.py`

- **Fires:** before shell commands, file writes, edits, multi-edits and notebook edits.
- **Behaviour:** applies only to the session registered as the coordinator and to every subagent it spawns. With no live coordinator it exits after one directory read and affects nobody. In the coordinator it refuses any file write outside a short allow-list of its own notes, queue and handoff files, the decision files, auto-memory folders, the session's scratchpad and most of the state folder (the coordinator's own record, the bypass approvals, the bypass log, the remote-control book and the install record are excluded). For shell commands it uses an allow-list of programs: the lane tools, the review and quota tools, read-only utilities, and a few named merge and listing forms. An unknown program is refused. Writes are judged by where they land, so redirections, copies, moves, in-place edits, links, interpreters running code that writes, and git history or working-tree changes are all refused. Git is judged by a front allow-list: only a small set of options before the subcommand, one exact fetch form, one exact remote-branch deletion form used by cleanup, one fast-forward-only merge of the repository's registered base into its main checkout, and reads. A merge with the admin override is refused. It fails closed for the coordinator on anything it cannot model, and open for every other session.
- **Way past:** the refusal tells the coordinator to send the change to a lane. There is no bypass for the coordinator.

#### `issue_intake_brake.sh`

- **Fires:** before shell commands, in every session.
- **Behaviour:** holds new issues in registered lane repositories unless they go through the sanctioned route. It denies issue creation and transfer by the CLI, by direct API POST, by GraphQL mutations and by raw HTTP calls, and it denies direct closes and project-board status edits it can read, since those must go through the lane-ticket tool (which itself refuses acceptance and completed closes while a proof video is owed). The denial text explains the route and tells the session to put anything else worth keeping in the overflow queue file under the state folder. Exempt: an operator question (the exact operator board label), and the lane-ticket tool's own create, which refuses a description that lacks the intake research block. Several blind spots are stated openly (an endpoint or method built from a variable, a script file, a curl REST patch, the web interface); the board's own detection is the backstop for those.
- **Way past:** file through the ticket-intake process and `lane-ticket create`; close with `lane-ticket close` and the right reason.

#### `no-terminal-sessions.py`

- **Fires:** before shell commands.
- **Behaviour:** refuses launching a Claude Code session outside the editor. That covers scripting a terminal application to run a command, opening a terminal application, running the lane-creation tool in a mode that launches a session, and starting an interactive Claude invocation wherever it sits in command position (behind wrappers, nested shells, eval, substitutions and here-documents). Non-interactive uses, such as print mode, the auth, config, mcp, doctor, update and plugin subcommands, and help or version flags, stay allowed; so does reading a terminal's contents. New sessions are opened as editor tabs through the editor's URL handler.
- **Way past:** use the editor URL form, which the refusal text names. An internal error allows the command rather than block ordinary work.

#### `question-box-check.sh`

- **Fires:** before the question-box tool, and at stop.
- **Behaviour:** while a live coordinator exists, a lane or main-checkout session may never ask the operator anything. Every use of the question box by such a session is denied, every time, with a message to send the question to the coordinator with the options and a recommendation and keep working. At stop, a final message that asks the operator something or waits on them is blocked once, with the same message. The coordinator itself is held to the opposite rule: a question for the operator must go in the box, so a stop that asks in plain chat is blocked once. Cheap checks come first (off switch, plan mode, non-interactive runs, a wide wording prefilter that sends nothing to a model when nothing matches), then lane-registry scope and role, then the turn read back from the transcript, and only then one small-model judgement. One stop block per turn is the bound. With no coordinator running, a lane keeps only the chat-question block and the box goes through. Any error is logged to a decision file and never traps the session.
- **Way past:** send the question to the coordinator by message. The off switch is a file in the question-box state folder that only the engineer or the coordinator creates; a lane never does.

**Before a tool call: warnings and the safety bundle**

#### `codex-quota-warn.sh`

- **Fires:** at session start, at prompt submit, and before shell commands that run Codex.
- **Behaviour:** warns when the local Codex tool has two percent or less of a usage window left, using Codex's own session logs, so there is no call and no cost. At start and prompt it speaks once per session per percentage point; before a Codex run it speaks every time. It never blocks; low quota is a warning, and running out is handled as an outage by the fallbacks, never as a reason to ration.
- **Way past:** not applicable.

#### `agency_safety_bash.py`

- **Fires:** before shell commands.
- **Behaviour:** a trimmed bundle of four shared-state safety gates from the runtime's separate safety package: git state changes that wreck other agents' work (checkouts, switches, stashes, resets, rebases, worktree changes, restores, cleans, branch deletes, bulk adds, commit with the all flag); a historical file blob redirected over the same working-tree path; changes to the machine-wide cloud identity or output that would print a secret; and process listings that print another process's environment plus pattern-based kills. First block wins, run on the raw command and on extra readings that stop a quote in a comment from hiding the next line. With enforcement on (the registration turns it on) a block is a denial; subagents, which cannot answer a prompt, are denied. A command it cannot finish judging within its time budget is refused by name. One narrow exception exists for the post-merge acceptance-fix branch: a lone create-branch command, inside a lane worktree, naming the lane's branch with an increasing fix suffix, cut from the lane's recorded base.
- **Way past:** use the sanctioned lane tools; the operator's own-environment escape variable turns a block into a question for a person, and the all-hooks disable switch is refused to sessions by the bypass hook.

#### `block_prod_mutations.py`

- **Fires:** before any browser tool call.
- **Behaviour:** a default-deny policy for network effects from a driven browser. Reads to allow-listed hosts pass. Writes to anything matching the denied action patterns (payment, messaging and admin endpoints) are denied, as are writes to hosts not on the allow-list, requests to the product's own hosts that carry a tenant id outside the allowed set (a loopback host additionally permits the synthetic tenants a local stack is seeded with), and message-sending calls whose recipient is not a test recipient. Interaction-class browser tools, which carry no URL, are judged by an allow-list of read-only actions. URLs are normalised the way the browser would before matching, and anything that cannot be confidently canonicalised is denied when the request could write.
- **Way past:** use the local stack or a test tenant; the allow-list lives in a file under the live-testing folder and changing it is the engineer's.

**After a tool call, at stop and at session start: notices and push-backs**

#### `decisions-groom.sh`

- **Fires:** after file writes and edits.
- **Behaviour:** when the decision log, after an edit, crosses a fullness threshold (80 percent by default), tells the session a grooming pass is due. If the standing permission for grooming is granted the session runs the pass at once; if not, it asks in one line and runs it on a yes. A status line shows fullness. The pass may only condense, never delete or promote.
- **Way past:** not applicable; it is a reminder.

#### `agent-watch-reminder.sh`

- **Fires:** after agent dispatch, agent messaging, and at stop.
- **Behaviour:** makes sure every background subagent is watched. After a launch that left an agent running, it looks for a live watch process belonging to this session and, when none exists, hands the session the precise monitor invocation to start one. At stop, using the platform's list of in-flight work, a running subagent with no live watch blocks the stop once. Should its own helper tools be missing, it reports that each time instead of staying quiet. A disable switch exists. See [session hygiene](session-hygiene.md#session-hygiene).
- **Way past:** arm or re-arm the watch.

#### `redact_browser_phi.py`

- **Fires:** after browser tool calls.
- **Behaviour:** scrubs bearer credentials and patient-adjacent secrets from what a browser tool returned before it is stored in the transcript: signed tokens, cookie values, named token fields (the generic defaults plus the repository's own auth cookie names from its manifest), and whole authorization and cookie values. Output stays valid JSON when the input was JSON. With enforcement off it only logs what it would have scrubbed.
- **Way past:** not applicable.

#### `wip-snapshot.py`

- **Fires:** after file edits, writes, notebook edits and shell commands.
- **Behaviour:** backs up a worktree's uncommitted edits to a hidden git ref (a latest ref plus the last 24 stamped ones), at most once every 10 minutes per worktree, in a detached background process so no tool waits on it. It never touches the real index, working tree, branches or HEAD, and never pushes. A restore tool brings a snapshot back. Failures are one line in a log under the state folder.
- **Way past:** not applicable; the disable switch is the engineer's.

#### `battery-warn.py`

- **Fires:** at prompt submit and after every tool call.
- **Behaviour:** reads the machine's battery state. On battery at 15 percent or less, at most every five minutes per session, it tells the session to commit or snapshot now and starts a snapshot of the session's worktree at once, ignoring the ten-minute interval. On later return to mains power it says so once, if the warning was recent. It never blocks.
- **Way past:** not applicable.

#### `rc-record.py`

- **Fires:** at prompt submit, after every tool call and at stop.
- **Behaviour:** records whether Remote Control is on for this session and which account the config folder is signed into, in a sessions file under the remote-control state folder; alerts once if it goes off or the account changes, and keeps the remote-control watcher running. It restores or renames nothing at turn end; the watcher's own periodic poll does the restoring. Silent, always exits successfully. See [Lane Console and accounts](console-and-accounts.md#lane-console-lane-state-and-accounts).
- **Way past:** not applicable.

#### `decision-stat-harvest.sh`

- **Fires:** at stop.
- **Behaviour:** a backstop for the decision log's statistics. When the final message names a decision-log entry by its heading, it records one inferred use for that session and entry. Inferred uses are marked so they never inflate the share of questions settled without the engineer. Model-free and never blocks.
- **Way past:** not applicable.

#### `escalation-check.sh`

- **Fires:** at stop, for lane sessions only (unless widened by its all-sessions switch).
- **Behaviour:** pushes back once when a lane stops by surrendering to an obstacle it never tried, or by asking the engineer something the decision log already settles, or, while the engineer is away from the machine (twenty idle minutes by default), by asking without stating a default and what continues meanwhile. Cheap wording filters run first, so most stops cost no model call; the three judgements go to a small model in order: settled by the log, no default while away, untried obstacle. A stop is never failed by it: an error, a timeout or an unreadable verdict all end silently. See [decisions and escalation](decisions-and-escalation.md#decisions-and-escalation).
- **Way past:** apply the logged decision, state the default and keep working, or try the obstacle. The next stop passes.

#### `queue-action-check.py`

- **Fires:** at stop and at prompt submit, for the coordinator session only.
- **Behaviour:** at stop, refuses every attempt by the coordinator to end its turn while a blocking queue row stands, that is, an instruction the automatic dispatcher could not deliver to a lane tab (a message to send or a cleanup to run). A row stops blocking once the coordinator's own message send to that tab is found in its transcript with a successful result, or the receiving side records receipt (polled for a short time). It stays inside a forty-second bound and passes with a health line instead of overrunning. At prompt submit it puts the standing rows, and non-blocking defect rows with their age, at the top of the next turn. Only a positive session match to the live coordinator record is held; a session that is the coordinator only by process ancestry passes with a notice. Because the platform ends a turn after a run of consecutive stop blocks, "every stop is refused" holds up to that limit. See [the coordinator](coordinator.md#the-coordinator).
- **Way past:** send the named message or run the named cleanup. The off switch is a file in the hook's state folder, for the engineer or the coordinator.

#### `runtime-mirror-trigger.py`

- **Fires:** at stop.
- **Behaviour:** keeps the public runtime repository current and tells the session when the installed tree has drifted. At turn end it compares the mirror tool's fingerprint (installed commit, configuration, and file sizes and times) with the last noticed one, and says once per drift or crash when an owned file differs from the install record or is unknown to it. Nothing is scheduled; without a mirror configuration it does nothing.
- **Way past:** not applicable.

#### `lane-context.sh`

- **Fires:** at session start.
- **Behaviour:** tells a session which lane it is in, whether it is alone there, and the lane's facts, recomputed from git and the registry each time so nothing can go stale. It speaks inside lanes and in a registered repository's primary checkout; anywhere else it stays silent apart from a single line about the machine's health when a signal is red, read from a cached view that refreshes in the background. Never blocks.
- **Way past:** not applicable.

#### `issue_queue_alarm.sh`

- **Fires:** at session start, in the coordinator's home checkout only.
- **Behaviour:** reads the overflow queue of held issue filings and prints one line with its count and oldest age; past three days it becomes an overdue alarm, and an entry with no readable timestamp counts as loudly as overdue. Silent for an empty queue. It reads only and never blocks.
- **Way past:** drain the queue through the filing process.

#### `compact-carry.py`

- **Fires:** before compaction, and at session start after a compaction.
- **Behaviour:** summarising replaces the conversation, and a summary paraphrases, so this carries across the material that has to survive word for word: the engineer's own words and the answers to questions. Before the compaction it saves them verbatim to a per-session folder under the state area, answers first and newest first, within caps of 12,000 characters for answers, 24,000 in total and 3,000 per message, trimming the middle of an over-long one. After the compaction, it prints them back into the new context under a heading. Saved files are kept 14 days. No model, no network; it never blocks a compaction.
- **Way past:** not applicable.

#### `lane_console_autoopen.sh`

- **Fires:** at session start, resume and clear.
- **Behaviour:** opens the Lane Console window if it is not already open, so it is up whenever a session starts. The foreground part checks two switches and detaches a worker; the worker takes a debounce lock so ten sessions starting together open one window. A stale lock is broken after a short lifetime. It prints nothing and always succeeds.
- **Way past:** an off-switch file or the runtime's all-hooks switch stops auto-open.

#### `lane-console-remote-start.sh`

- **Fires:** at session start, resume and clear.
- **Behaviour:** keeps the phone path to the Lane Console running after a restart: it starts the private-network daemon, the console's remote mode and the publish rule that exposes it only on the private network, when each is not already running. A remote process whose code is older than the files on disk is replaced after a graceful stop with a forced one as fallback. It does nothing until the private-network tool was set up on the machine, prints nothing and always succeeds.
- **Way past:** an off-switch file in the install home.

**At prompt submit: roles and lane tracking**

#### `coordinator-register.py`

- **Fires:** at prompt submit.
- **Behaviour:** a prompt that is the coordinator command registers the session as the one coordinator, which switches on the coordinator guard for the session and its subagents. It blocks the prompt when another live coordinator exists (naming its process and session), when the session is inside a lane worktree, or when its process cannot be identified. Any error on that prompt also blocks it, since the role must not start unguarded. Every other prompt passes at once with no output.
- **Way past:** close the other coordinator, or run the command from a main-checkout session.

#### `ticket-session-title.sh`

- **Fires:** at prompt submit.
- **Behaviour:** names a session after the ticket of the lane it works in, taking the ticket from the lane's folder name and a registered repository's key, never from prompt text, because a message from another session once mis-titled a lane that way. A prompt that is itself a lane-start or lane-resume invocation in an untitled main-checkout session also titles it. A session with an explicit title is left alone. Never blocks.
- **Way past:** not applicable.

#### `lane-merge-watch.sh`

- **Fires:** at prompt submit, in lane sessions only.
- **Behaviour:** notices that a lane's pull request has merged, even when the engineer merged on the hosting site and never told the lane, and starts the after-merge work. It reads the status line's cached pull-request lookup, and queries the host once, within 5 seconds, if that cache is absent or over 10 minutes old. On the first prompt after the merge it adds the after-merge steps to the context, once per pull request, recording a marker in the lane's git directory (the lane's deploy watch writes the same marker, in which case this hook stays quiet). Never blocks. See [push, PR and merge](landing-and-releases.md#push-pr-and-merge).
- **Way past:** not applicable.

**Present but not registered**

Two further programs sit in the hooks folder without a settings entry in the sweep. `gate-commands.py` is the shared reader that decodes the payload and the shell command for the implementer gate and the pre-review gate. `protected-branch-ask.py` is the retained form of a hook that asks before a push, pull request or merge into a protected branch; it is not wired in the current settings, so no hook asks about protected-branch pushes today.

### How it fails

- **Gates fail closed where they judge a lane or the coordinator.** If the reader cannot parse a command, a payload, a configuration or a log, the gated call is turned away with the reason given, never admitted on a guess. The exceptions are deliberate: an internal error in `no-terminal-sessions.py` allows the command, and the notices never block on any error.
- **Stop-time hooks never trap a session.** Errors are logged and the stop proceeds. Each blocks once per turn, and the platform's own limit on consecutive stop blocks caps them all.
- **Timeouts.** A hook past its timeout is killed and the platform runs the call, so the slowest gates carry internal budgets and refuse by name when they would overrun. A slow tracker, remote or login lookup makes the dispatch gate refuse, never allow.
- **Honest limits.** Every shell gate reads command text. A bypass built at run time, inside a script file, or spelled in pieces is invisible to it, and the stated blind spots of the issue brake leave detection to the board. The gates stop an agent taking a shortcut; they do not stop an agent determined to hide one.
- **A silent no-op looks like a pass.** The gates therefore log every decision (in the lane's git directory, or under the state folder) so a session can check that a gate is actually firing, and the settings listing in the editor shows each registered hook.
- **A refusal is information, not a verdict.** Switches that turn a gate off are the engineer's, and a session that meets a refusal fixes what it names, or reports to the coordinator; it never sets a switch itself.

### Hand-off

- A refused push or pull request goes back to [the implementer loop](implementer-loop.md#the-implementer-loop) for a review round, and the reviewer story is in [reviews, Codex and the stand-ins](reviews-and-codex.md#reviews-codex-and-the-stand-ins).
- A dispatch refusal is cleared with the ledger and drift review described in [pre-PR checks](pre-pr-checks.md#pre-pr-checks) and the ticket rules in [the ticket as the source of truth](tickets-and-plans.md#the-ticket-as-the-source-of-truth).
- A question a lane may not ask goes to the coordinator, described in [decisions and escalation](decisions-and-escalation.md#decisions-and-escalation) and [the coordinator](coordinator.md#the-coordinator).
- The after-merge prompt, the watch reminder and the compaction carry belong to [session hygiene](session-hygiene.md#session-hygiene) and [lane save and cleanup](session-hygiene.md#lane-save-and-cleanup).
- Console auto-open, remote start and the remote-control record belong to [Lane Console, lane-state and accounts](console-and-accounts.md#lane-console-lane-state-and-accounts).
