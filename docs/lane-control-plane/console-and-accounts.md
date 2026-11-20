# Lane Console, lane-state and accounts

This page describes the read-only picture the control plane keeps of every lane, the add-on that carries lane events into the lane sessions themselves, and the account bank that decides which Claude account a session runs on.
It is the monitoring half of the system: nothing here changes a lane, it only reads, reports and delivers.

## Lane Console, lane-state and accounts

```mermaid
flowchart TD
    A["Lane records: registry, git, PR, ticket status, transcripts"] --> B["lane-state builds one snapshot"]
    B --> C["Board as text or JSON"]
    B --> D["History file of what happened"]
    E["Console add-on in a session, or the console window"] --> F["Shared watch pass, at most once a minute"]
    F --> G["Outbox of events per lane"]
    G --> H["Deliver: only this lane's undelivered events"]
    H --> I["Lane session receives a prompt"]
    I --> J["Ack moves the cursor forward"]
    K["Usage readings from every session"] --> L["Token Bank: spend and run-out outlook"]
    L --> M["Limit pause at 99 percent"]
    L --> N["Account rotation: leases and picks"]
    M --> H
```

### What it is for

Three jobs share one tool family.

The first is the board. `lane-state` assembles everything the lanes already record into one picture: which lanes exist in which registered repositories, how far each has got through the steps from build to acceptance, what is waiting on the engineer, and which lanes look unhealthy. The board changes nothing it reads. It exists so that the engineer, and any agent asked "where do the lanes stand", can answer from one place and not from memory or from another session's notes.

The second is delivery. A lane session cannot poll everything that matters to it (review comments arriving, a merge, a deploy finishing). The Lane Console add-on does that polling in one shared pass and hands each lane only its own events, as a prompt, so the lane reacts without arming a monitor of its own.

The third is the account bank, called the Token Bank. It records how much of each Claude and Codex account's allowance is used, projects whether it lasts until it resets, pauses lanes when the account in use nears its limit, and picks which account a new session should open on.

#### The board's views

- **Now.** One row per lane with its steps, each marked done, active, blocked, to do, not applicable or unknown. A waiting list at the top shows what needs the engineer: a lane whose session ended its turn with a question, a PR ready for a decision, a verdict owed. A health section lists lanes that are stale, running long, long past their first commit with no PR, or idle for days. A machine strip above it shows red signals such as low disk or a Codex outage.
- **Plan owed and not classified.** Two labels flag missing planning. A design-class ticket with no plan comment is shown as plan owed; a lane in progress whose ticket never recorded a size class is shown as not yet classified. Both come from a single ticket read that is cached for ten minutes, so a label can lag a brand-new comment by about that long.
- **Finished lanes.** Once a lane's worktree has been deleted, the following pass records a final entry for it. If its PR had merged, the lane keeps a greyed row in a finished section for two days after deletion; a lane deleted unmerged is visible only in History.
- **History.** What happened to each lane and when, newest first, over a chosen number of days (seven by default).
- **Stats.** How the lanes have gone over a window (fourteen days by default), each number saying what it counts.
- **Token Bank.** Spend by lane and agent type, burn rates and run-out outlook per account.

### What triggers it

- The engineer runs `lane-state` in a terminal, opens the console pane with the lanes command inside a session, or starts `lane-console` to get a window of its own. A remote mode serves the same page to a phone behind a stored token.
- While the console pane or window is open it refreshes every minute, and again at once when its tab becomes visible.
- Each lane session loads the add-on at start. The add-on ticks on a timer, runs the shared watch pass, asks for that lane's undelivered events, and submits them to the session as a prompt.
- A usage reading arrives whenever any session reports its limits; the add-on forwards it at most once a minute to `lane-state limits`.
- A lane enrolls itself in the watch once its PR is green (see the landing page), after which the watch polls its review, merge and deploy state.

### What it reads and writes

The board is assembled, never authored. Its sources:

- **The registry** under `~/.claude/lanes/repos/`, one file per repository, read through `lane-config`: checkout, base, remote repository, board status mapping, dev deployment, optional integrations.
- **Git**, through each repository's main checkout and shared git directory: worktree list, refs, branch config. It never runs anything inside another worktree.
- **The PR list**, from one cached listing per repository refreshed after a minute, with review requests and reviews.
- **Ticket status**, fetched live through `lane-ticket status` and cached for around three minutes. If the fetch fails, the cell reads unknown and names the cause instead of repeating an older answer.
- **Per-lane files in the lane's git directory**: the pre-review marker, any review still owed, the watch's state file and outbox.
- **The filmed UAT and the UAT handoff bundle**, through the proof-video eligibility check (cached per head) and `~/.claude/state/uat-handoff/<ticket>/`.
- **Session transcripts**, read-only, for the tail that says waiting on you, working or idle, and for subagent activity.
- **Marks** that lanes write for facts no tracker holds: the author's dev UAT verdict, when the last save was posted, when a status move happened. They live in `~/.claude/state/lane-console/marks/<ticket>.json`.

What the console side writes:

- `~/.claude/state/lane-console/history.jsonl`, appended each run with what changed since the previous one, so history outlives the worktree, the git directory and the transcripts.
- The console window's own state under `~/.claude/state/lane-console/window/`, and the phone server's lock, pid and token files beside it.
- The watch outbox with a cursor per lane: events are numbered, and a lane's undelivered events are those past its acknowledged number.
- Token Bank files: recorded limit readings tagged by the account each session is signed into, and an optional accounts file at `~/.claude/lanes/accounts.json` holding only the operator's overrides (labels, paid-through date, weekly reset time, enabled or hidden flags, priority, notes).
- Account folders `~/.claude-acct-<label>`, one per extra signed-in account, and leases in `~/.claude/state/accounts/leases/`.

### The rules it enforces

- **Read-only by construction.** The board states what lanes record; a status move is shown only because the tracker says so, and a mark only dates it.
- **A lane never sees another lane.** The add-on runs only the watch pass, deliver and ack, and delivers exactly the events for the lane whose folder it was started in. Delivery is at most 20 events per call.
- **Nothing shown is an approval.** A button, a banner or a row never authorizes a gated step; hard gates are asked only through the coordinator.
- **Limit pauses track the account actually in use.** A pause starts only if the account behind the default config folder has reached 99 percent of one of its limits and that limit's reset is still in the future. Another account's reading in a spare folder cannot pause anyone. The pause lifts when that same account is measured under the threshold, when its window resets, or when the folder is switched to an account with room; a lack of readings lifts nothing. A lane that was told about a pause which is still open, but which cannot be recomputed now, stays held without any new message, and the board shows a distinct held banner listing the accounts and what would release it.
- **A refused prompt is not retried in a tight loop.** After the session declines a delivery, the add-on waits ten minutes before the next attempt.
- **Staleness is a named state.** A subagent with no activity for twelve minutes and no live process behind its pending call is stale. A single call that has run an hour is long. A lane that has gone eight hours since its first commit without opening a PR appears as a health line.

#### Account rotation and leases

Rotation is a single switch, turned on or off with `lane-state accounts rotation`. When on, `claude-pick` (a thin launcher) asks `claude-account` to pick an account for the session about to open and lease it for an expected number of hours. The pick is a safety check, not a preference: for each candidate account the scheduler projects its five-hour and weekly room forward over the leased hours of every session already placed, and refuses a candidate that would fall below a margin. The margins are ten percentage points for the five-hour window, three for the weekly one, and five for a refill that began less than an hour ago. An account's room that is about to expire unused (a weekly window ending soon) counts as free to spend, which is why the scheduler prefers it.

The command has these outcomes: a selected account folder, a passthrough (rotation off, or fewer than two signed-in folders, so the session opens exactly as plain `claude` would), no account with room (it names when the first frees up and does not launch), or a fatal configuration fault. Exit codes are 0 for selected or passthrough, 3 for none available, 4 for fatal. A resumed or continued session always goes back to the folder that holds it. `claude-pick --account` forces a label, which is also how a brand-new account gets its first turn.

`claude-account check` is the in-session counterpart. It reports ok, passthrough or stop. A lane's save runs it with the save-point option; a stop result is a planned stop: start no new work in this session, and resume the lane in a session opened on the account the result names. `claude-account mark-full` records an account as out until a reset, `setup <label>` creates a folder for a new account (the sign-in itself is the operator's), and `simulate` runs the scheduler on synthetic numbers only, reading nothing from the machine.

Depth on usage sweeps, the account list and the main-folder switch is in [the accounts and sessions guide](../accounts-and-sessions/README.md) and [switching accounts](../accounts-and-sessions/switching-accounts.md); this page does not repeat it.

### How it fails

- **A tracker or GitHub read fails.** The affected cell shows unknown with the cause. The rest of the board still renders.
- **The status cache is behind.** Status is cached for a few minutes, so a move made seconds ago can show the old step until the next read; a mark drops the cached status to hurry that along.
- **The watch pass takes too long.** Passes are rate-limited to one a minute, each lane's check has a time budget, and a lane that cannot be checked is skipped for that pass, not blocked on.
- **The add-on cannot deliver.** A prompt the session refuses leaves the events in the outbox, unacknowledged, and they are offered again after the quiet period. Because acknowledgement moves a cursor, a lost prompt never loses an event.
- **No usage reading for the account in use.** No pause starts and none ends; the board says why it is held.
- **No account has room.** `claude-pick` refuses to open a session and prints when the soonest account frees up. This is a wait, not a failure of the lane.
- **The phone server is replaced.** A session-start hook compares the server's code stamp with the files on disk; if they differ it stops the old process and starts a fresh one on the same port with the same stored token, so a bookmarked link keeps working.

### Hand-off

The board's rows and waiting list feed the coordinator, which reads the same snapshot to decide what to start, answer or clean up (see [the coordinator](coordinator.md#the-coordinator)). A lane's own report of its state goes the other way, onto the ticket through [lane save](session-hygiene.md#lane-save-and-cleanup). Delivered watch events carry the PR and deploy news a lane acts on in [push, PR and merge](landing-and-releases.md#push-pr-and-merge), and the pause notices tell a lane to stop at its next save point until the account has room again.
