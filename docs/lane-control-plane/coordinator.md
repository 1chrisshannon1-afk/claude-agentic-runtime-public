# The coordinator

One session in the whole system acts as the coordinator: it watches the lanes, answers them, starts the queued ones, runs cleanups and cuts releases, and changes nothing itself.
This page describes how that session is registered, what it may touch, and how it talks to everyone else.

## The coordinator

```mermaid
flowchart TD
    A["Operator types the registration command"] --> B["Registration record written for this session"]
    B --> C["Guard hook limits what the session can change"]
    C --> D["Poll runs twice an hour"]
    D --> E["Reads lane state, queue and rc-auto plan"]
    E --> F["Starts queued lanes in fresh tabs up to the cap"]
    E --> G["Answers lane messages and records rulings on tickets"]
    E --> H["Runs cleanups for merged and saved lanes"]
    E --> I["Cuts a release when a lane waits on one"]
    G --> J["Hard gates batched into the question box"]
    I --> J
    J --> K["Operator answers and the coordinator relays it verbatim"]
    F --> L["Handoff file updated, one line per event"]
    G --> L
    H --> L
```

### What it is for

Many lanes run at once, each in its own session, and each deliberately forbidden from asking the operator
anything. Something has to hold the rest: a place for their questions to land, a queue that decides which ticket
starts next, a keeper of the release cadence, and a single voice that talks to the operator. That is the
coordinator.

It is also deliberately weak. It writes no code, config or commit of its own; a lane makes every change, and
the operator's part is to set the order of the queue. That keeps the one session that sees everything from being the one that
edits anything, and it means a lane's work is always reviewed by the lane's own route.

### What triggers it

- **Registration.** The operator types the coordinator command in a session. The hook
  `hooks/coordinator-register.py` (on each prompt submission) recognises it and writes the record. Re-registering
  after a restart is likewise the operator's act, never a lane's.
- **The poll.** On registration the session sets up a recurring task that fires twice an hour, at minutes seven
  and thirty-seven. Each poll lists the running agents, runs `lane-state`, and runs the plan mode of `rc-auto`. It
  nudges idle lanes, answers lane requests, handles the lines listed under the "waiting on the coordinator" heading
  of the plan, starts queued rows, runs cleanups, and prepares a release when one is due.
- **A message from a lane.** A lane sends it a question, a gate, a cap request, or a sign-in request. These arrive
  as cross-session messages and are answered when they arrive, not at the next poll.
- **The queue.** A row whose predecessors have merged, and a lane count under the cap, makes a row startable.
- **The operator.** They reorder the queue, answer a boxed question, or end the coordinator.

### What it reads and writes

#### Its identity and its guard

- `~/.claude/state/coordinator/coordinator-<pid>.json` is the registration. It is live only while the process id
  and its start time still match the matching file under `~/.claude/sessions/`. One coordinator runs at a time, and
  `coordinator whoami` prints whether this session is it. Other tools consult the same record through
  `lib/coordinator_role.py`.
- `hooks/coordinator-guard.py` runs before every shell command and every file edit tool in the coordinator's session
  and its subagents. It uses an allow-list.
  - Writable: its own handoff file, the lane queue file, the operator-asks file, a work folder under
    `~/.claude/plans/`, the decision-log files, memory folders, its scratch folder, and `~/.claude/state/` apart from
    the coordinator, bypass-approval, no-check-bypass, remote-control and runtime-install subfolders.
  - Allowed commands: the lane tools, read-only inspection, commenting on tickets, creating, commenting on and
    merging PRs (but never with the administrator override), starting a workflow, the cleanup command of
    `new-lane`, and read-only Codex consults.
  - Exactly one merge is admitted: a fast-forward-only merge of the remote base into the main checkout. Fetching is
    limited likewise, and the one push admitted is the cleanup's branch delete.
  - Each decision is logged to `~/.claude/state/coordinator/guard.jsonl`.

#### The files it keeps

- `~/.claude/plans/lane-queue.md` is the queue. It is a table with a number, a ticket, a kind (new, resume or
  adopt), an after-column naming tickets that must merge first, notes and a status whose first word is queued,
  paused, started or done. Above the table is a line stating the lane cap, the largest number of lanes that may
  work at once. The operator orders it; the coordinator edits it only on the operator's word, using the Edit tool,
  and marks a row done once a cleanup finishes.
- `~/.claude/plans/handoff-coordinator.md` is the running log: one line per event, the UTC time first, with every
  SHA and run id a release lane sends back. It is what the next coordinator session reads.
- `~/.claude/plans/operator-asks.md` lists what has been asked of the operator and what is waiting, mirrored by a
  tracker issue carrying the operator board label, filed through `lane-ticket create`.
- `~/.claude/state/remote-control/` holds the automation's own records: the auto-start ledger, the sessions it
  ended, and the rest of the remote-control state.
- `~/.claude/state/lane-cleanup/<TICKET>.json` holds one cleanup's outcomes per ticket, kept by
  `lib/cleanup_ledger.py`.
- `~/.claude/state/proof-video/owed-sweep.json` is the snapshot of owed videos the coordinator reads when it
  sweeps.
- Each lane's ticket receives the coordinator's rulings, as comments written with `lane-ticket comment`.

#### How lanes get started

The automation `rc-auto` (`~/.claude/bin/rc-auto`, `lib/lane_auto.py`) runs once a minute from the helper
`rc-watch`. Its mode is off, dry-run or on, set in `~/.claude/lanes/accounts.json`, and its work has three steps
(switch, queue and titles) with three gates (end-session, awake, blank-tabs). Its subcommands are plan, modes,
mode, tick, forget, clear-halt and end-blank.

The queue step looks for the first startable row, which has kind new or resume, whose after-tickets have merged,
and only if fewer lanes than the cap are running. It opens a fresh editor tab and sends it the start or resume
command for that ticket. For a lane whose PR merged and whose save is done, it opens a main-checkout tab with the
cleanup command. A resume row whose PR already merged is refused, and cleanup is run instead. It opens a tab only
for a start, resume or cleanup, never a blank one.

#### How sessions talk to each other

Cross-session delivery runs over local sockets, one per session, at `/tmp/cc-socks/<pid>.sock`, through
`lib/session_message.py`. A frame carries the receiving record's session id, and the receiver checks the sender's
process id as the operating system reports it for the connection, which is how the `verifiedPeerPid` in a message
can be trusted. The mechanism needs three things:

- the receiving tab's setting for inbound cross-session messages must be accept, which lives in `settings.json`
  (managed settings win; a project's settings can only tighten it);
- the file `~/.claude/state/rc-auto/deliver-off` must be absent;
- the Claude Code version must be at least the minimum the mechanism was built for.

What the automation cannot deliver is listed under the "waiting on the coordinator" heading with the exact message
or cleanup to carry out by hand. `hooks/queue-action-check.py` (Stop and prompt submission) refuses the
coordinator's stop while a blocking row stands, up to the harness's own limit on stop blocks; a line older than a
half hour is reported as a defect.

The helper `coord-session` (`bin/coord-session`, `lib/coord_session.py`) gives the coordinator its session
operations. It keeps no state of its own and never opens a folder directly. Its actions are list, open (a
checkout, with a message), resume (a ticket, optionally with a message), park (a ticket after another ticket,
printing the queue row), rename and close. A close goes through `end-session`, which ends a session by a
termination signal, deletes nothing, and refuses a busy session, one with a running command, or the coordinator
itself. Each close is one line in `~/.claude/state/remote-control/ended.jsonl`.

### The rules it enforces

- **The coordinator edits nothing itself.** Code, configuration, tooling and commits are all made in lanes. A change
  that is itself a commit, such as a fix a release needs, is lane work with its own row.
- **It never decides a gate on the operator's behalf.** It puts gates to the operator in its question box only;
  its own authority is limited to what tickets, the decision log, the principles and Codex answer.
- **Batching.** Questions for the operator are collected into one box per sitting, each naming the step, the lane
  or session, and the target or head. Nothing waits on the operator overnight except a hard gate. Each question
  makes sense on its own, is put in ordinary language, offers choices and says which one is recommended, and is
  also written to the operator-asks file
  and the tracker.
- **Relays are verbatim.** The coordinator relays a question and its answer exactly, with the time, in the three
  line form that
  [decisions-and-escalation.md](decisions-and-escalation.md#decisions-and-escalation) describes, and the lane
  verifies before acting.
- **Rulings are on the ticket.** What the coordinator rules for a lane is posted there by the lane or the
  coordinator, so the record outlives the session. A cap ruling, made when a lane has used its review rounds,
  is posted on the ticket as a comment that quotes the message word for word and carries its message id. The
  dispatch hook lets a landing dispatch use it only when the id belongs to a live coordinator's message in the
  lane's own transcript, the quote matches exactly, and the ruling has not been used before: one ruling, one
  landing. If the coordinator has since stopped, or the lane was resumed as a new session, the ruling is unusable
  and a fresh one is requested.
- **The lane cap.** No more than that number of lanes run; the coordinator starts queued rows up to it and no
  further, and the number itself is the operator's to set. How many lanes do useful work in practice is limited by
  the machine, not the cap.
- **Review rounds are the coordinator's to grant.** `lane-rounds-extend` lets a lane add rounds once after a Codex
  consult; beyond the cap it grants rounds singly, and only for a finding that blocks an acceptance criterion,
  everyday use of the feature, or the safety floor.
- **Cleanups.** After a lane's PR has merged and its session has closed, the coordinator runs the lane-cleanup
  command from a main-checkout session. The command's outcome per ticket is kept in the cleanup ledger, and the
  coordinator then marks the queue row done. A lane that holds unmerged or unpushed work, or a fixture that
  another lane's plan still uses as a proof case, is not cleaned up.
- **Releases.** When finished work is waiting and a lane needs it deployed, the coordinator queues a release lane
  and then, after each lane merge, fast-forwards the main checkout's base so the release's local check accepts it.
  It asks the operator about the production promote, in its box, once the release has reached staging, and on a
  yes starts the promote workflow and watches it. The details are in
  [landing-and-releases.md](landing-and-releases.md#releases-and-the-production-gate).
- **Operator-only acts stay operator-only.** The coordinator asks for a browser sign-in, an approval file, a
  public-mirror push or a re-registration, and never performs them.
- **Ending.** To stop, the coordinator removes the poll task, brings the handoff file up to date, and prints the
  close marker alone on its own line. It prints it only when every open item is with a lane, on a ticket or in the
  handoff.

### How it fails

- **No coordinator is registered.** The question-box hook then falls back to a weaker check and a lane's question
  box goes through; a lane that cannot reach one continues with what does not depend on the answer.
- **A stale registration.** If the process id has been reused or the start time no longer matches, the record is
  not live, and relays and cap rulings made by it fail verification.
- **Cross-session delivery refused.** If the receiving tab's setting is not accept, if the deliver-off file
  exists, or if the client version is too old, the message cannot be sent. The coordinator then lists it as
  waiting and does the step by hand, and the stop hook makes the list hard to ignore.
- **The guard refuses an edit.** That is the guard working. The coordinator routes the change through a lane
  rather than looking for a way around, and never edits the guard's allow-list.
- **A lane silent or stuck.** The poll nudges it, a stuck background agent is stopped and re-run by its own lane,
  and a stuck session that is idle is closed through `end-session`, which refuses busy ones.
- **A restart.** The new session has no registration. The operator types the command again, and the new
  coordinator reads the handoff and the queue to pick up.

### Hand-off

- A lane's questions arrive here from [decisions-and-escalation.md](decisions-and-escalation.md#decisions-and-escalation),
  and its start is described in [starting-a-lane.md](starting-a-lane.md#starting-a-lane).
- Release mechanics are in [landing-and-releases.md](landing-and-releases.md#releases-and-the-production-gate).
- The console that shows the lanes the coordinator manages, and the accounts the automation moves between, are in
  [console-and-accounts.md](console-and-accounts.md#lane-console-lane-state-and-accounts).
- A lane's save and the cleanup run afterwards are in
  [session-hygiene.md](session-hygiene.md#lane-save-and-cleanup).
- The guard, the registration hook and the stop hook are listed in
  [enforcement-hooks.md](enforcement-hooks.md#enforcement-hooks).
