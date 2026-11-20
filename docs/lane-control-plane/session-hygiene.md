# Session hygiene, lane save and cleanup

This page covers what keeps a long-lived lane session honest while it runs, and how a lane is put away when it ends.
The first half is about the session itself; the second is about the ticket record and the worktree it leaves behind.

## Session hygiene

```mermaid
flowchart TD
    A["Session starts or resumes"] --> B["Start hook recomputes lane facts"]
    B --> C["Compaction nears"]
    C --> D["Pre-compaction hook saves the engineer's words"]
    D --> E["Start hook hands them back verbatim"]
    F["Background subagent dispatched"] --> G["Watch monitor armed"]
    G --> H{"Quiet for 12 minutes?"}
    H -->|"yes"| I["Stale line: investigate, stop, rerun"]
    H -->|"no"| J["Agent finishes"]
    J --> K["Leftover wait loop checked"]
    K --> L{"All close conditions hold?"}
    L -->|"yes"| M["Print the safe-to-close marker"]
    L -->|"no"| N["Name what still holds"]
```

### What it is for

A lane session lives for hours and across compactions, with subagents running in the background. Four habits keep it trustworthy, and each has a mechanical backing.

- **Lane facts at the start.** A session that was opened by any route (a lane launcher, a plain start, a resume) must know it is in a lane, which ticket, which base, whether it is alone, and what is already decided. A start hook recomputes these from git and the repository's lane config every time, so they cannot go stale.
- **The compaction carry.** Compacting turns a long conversation into a summary, and summaries restate things loosely. The one thing that cannot be restated loosely is the engineer's own wording. The carry stores those messages exactly and gives them back once the compaction is done.
- **The subagent watch.** A quiet subagent looks identical whether it is busy or hung. The watch puts a ceiling on how long a hung one can go unnoticed.
- **The close marker.** The engineer closes a tab the instant it says it is safe, and reads nothing after. So the marker has to be true.

### What triggers it

- Session start (fresh, resumed or after a compaction) triggers the lane-context hook and, after a compaction, the carry's restore step.
- Session start in a lane with a merged PR triggers a one-time merge notice on the next prompt.
- A compaction about to happen triggers the carry's save step.
- Dispatching any background subagent (an implementer, a reviewer, a referee) obliges the session to arm the watch in that very message. A reminder hook speaks whenever a dispatch leaves a subagent running with nothing watching, and once more if the turn ends that way.
- The watch's own lines (stale, unverified, long, stopped) trigger the responses listed below.
- The end of a lane session, a lane save, or a request for cleanup triggers the marker check.

### What it reads and writes

- **Lane facts.** The start hook reads the branch and how many commits it carries beyond its recorded base, the repository registry, the pre-review marker in the lane's git directory, the cached machine-health summary and the installed control-plane version. Nothing is written to disk; the facts are printed into the session's context. Outside a lane the hook is silent, apart from one line when a health signal is red. It cannot block a session from starting: on any error it exits without output.
- **The merge notice.** A prompt-submit hook notices the lane's PR has merged and tells the session once. The "already told" marker is a small file in the lane's git directory; deleting it makes the notice fire again.
- **The compaction carry.** Ahead of each compaction the hook scans the session transcript and writes `~/.claude/state/compact-carry/<session>.md`. The file lists everything the engineer typed in that session, earliest first, and next to each message the question it replied to (a closing ask, a question box, a plan approval, or an assistant turn that ended with a question mark), plus the question still open, if any. Size limits apply: roughly 12,000 characters for replies to questions, 24,000 overall and 3,000 per message, where an over-long message is cut in the middle so its opening and ending survive. When space runs short, replies to questions win over other messages, and newer win over older. Carry files are deleted after fourteen days. Once the compaction finishes, the same session is handed the file. No model call, no network access and no posting is involved.
- **The watch.** `agent-watch` consults only the session's own subagent transcripts, stored under `~/.claude/projects/` by session id, and the process table. Because it never opens a repository, running it alongside an implementer that is changing one does no harm. It also follows background shell tasks that a subagent started; such a task keeps its agent counted as unfinished until its output file vanishes, or until six hours pass with no sign of activity.
- **The wait-loop check.** `wait-loop-check` reads the session's transcripts and the process table; it never stops or writes anything.

### The rules it enforces

- **Arm the watch when you dispatch.** A Monitor running the watch command for the session id starts in the same message as the dispatch, unless one already runs. A monitor lasts at most thirty minutes; when its expiry arrives with a subagent still running, re-arm at once. It ends itself when every subagent has finished or reports blind when no transcript exists for the id after three minutes.
- **The cost bound.** The watch polls every minute and calls an agent stale after twelve minutes with no transcript activity and no live process or nested agent behind its pending call, so a stuck agent is reported at most thirteen minutes after its last activity, and the design promise is that a stuck subagent costs no more than fifteen minutes. A heartbeat line is off by default, because every line wakes the session for a turn.
- **What each line obliges.**
  - Stale: act immediately. Read the agent's last few transcript entries, inspect the process behind its pending tool, send it a nudge, and report to the engineer what turned up. A session may halt its own stale implementer, rerun the step and note that halt on the ticket. Halting anything else, including a process that belongs to some other session, is the coordinator's to approve.
  - Unverified: a call or background task whose liveness cannot be checked. This line never requires a stop. Open the task's output file, consult the board, and tell the engineer in a sentence what is visible.
  - Long: a single call past sixty minutes with its process alive; say what it is waiting on.
  - Stopped: the agent's turn ended for a reason other than finishing (hitting an output limit, a refusal, an API failure). Either continue it or explain why it cannot continue.
- **An outside write is never re-run blindly.** If a hung subagent's final call could already have changed something in an outside system (a practice system, a portal submission, a payment, a message), the agent is halted rather than rerun, and the ticket is marked to say a person must verify against that system.
- **Only one periodic monitor.** A wait on external state is a single background until-loop that exits once; it is not a second monitor.
- **Leftover wait loops.** A finished implementer can leave behind a loop that waits for a process which a duplicate copy of the loop itself keeps alive. The session may stop such a loop only on the stop line printed by its own run of `wait-loop-check` in that same turn, naming exactly those task ids. The check demands that the implementer owns the task, that its final report was a harness notice and it has not been messaged since, that the command has one rigid shape (an until-not-pgrep loop with a sleep and optional harmless echo or tail), and that the only processes matching the pattern are the loop's own copies. It prints stop, wait (the loop ends by itself) or ask, and any error or surprise is ask.
- **Safe to close.** The marker appears by itself on the final line of a lane's last reply, once the save that follows a merged PR, a parking, or a planned stop has run. It is printed only when five things are all true. First, every change is committed and reviewed, or recorded on the ticket as owed. Second, nothing unpushed remains unmentioned. Third, each open item sits on the ticket, in the save, in a handoff file or with the coordinator. Fourth, no background agent, monitor or process started by the session is still alive. Fifth, the session has let go of every slot, lane browser and lock it held. If any is false, the reply says which one instead of printing the marker. A session with an unanswered question prints the question and never the marker, and the coordinator prints it only when it hands over.

### How it fails

- **The start hook cannot read something.** It exits silently, so a session may start without facts; the first move then is to run the lane commands that print them.
- **The carry fails.** Any error exits quietly and never blocks a compaction, so the worst case is a summary with no verbatim block. A message from the engineer before the cut is then only as good as the summary, which is why an approval is read as covering only what its question asked.
- **The watch cannot see.** Blind means a wrong session id; the watch exits instead of claiming everything finished.
- **The reminder hook is silent.** A silent hook leaves nothing behind, so an unwatched subagent in that case is unknown rather than proven. The watch's audit mode lists background runs that lasted five minutes or longer without a watch, giving the likely reason taken from the run that started it.
- **A refused monitor.** The session tells the engineer in a single line, quoting the refusal, that the subagent has no watch.
- **The wait-loop check cannot prove safety.** It answers ask, and the stop goes to the coordinator as for any other process.

### Hand-off

Whatever the session still owes at its end goes through [lane save and cleanup](#lane-save-and-cleanup) onto the ticket. Subagent reports feed the loop in [the implementer loop](implementer-loop.md#the-implementer-loop). The marker is what the coordinator and the engineer read to know a tab can be closed, and board health lines about stale lanes appear in [the console](console-and-accounts.md#lane-console-lane-state-and-accounts).

## Lane save and cleanup

```mermaid
flowchart TD
    A["Lane ending or planned stop"] --> B["Save posts a lane state comment"]
    B --> C["Mark saved for the console"]
    C --> D["Account check at the save point"]
    D --> E["Safe-to-close marker if conditions hold"]
    E --> F["Engineer closes the tab"]
    F --> G["Cleanup from a main checkout session"]
    G --> H["Dry run plans removals and refusals"]
    H --> I["Delete merged remote branches"]
    I --> J["Hand over UAT and proof video"]
    J --> K["Remove worktree and local branches"]
    K --> L["Stop lane browser and read back"]
```

### What it is for

The ticket, not local memory and not the transcript, is the durable record of a lane. A save writes where the lane stands so a later session can resume from it. Cleanup, run from outside the lane afterwards, removes what is finished and refuses to remove anything that would lose work, so the engineer never has to type a list of git commands.

### What triggers it

- **Save.** The engineer asks for one; the lane's session is ending (its ticket reached acceptance, the engineer says they are done, or cleanup is about to be offered); or the save-point account check says to stop. A save that already covers the current state is skipped.
- **Cleanup.** The engineer invokes the cleanup command with a ticket id (and optionally a slug) from a session in the main checkout of the repository, once the lane's own session is closed. The coordinator runs it itself after a PR has merged. A lane asked to clean up replies in a line or two that it cannot remove itself and names the command.

### What it reads and writes

#### The save

- **Reads.** The branch and its recorded base, commits ahead of it, the worktree's status, the lane's git directory (pre-review marker, the file listing commits only the fallback reviewer examined), any PR with its checks and mergeability, the UAT handoff record under `~/.claude/state/uat-handoff/<ticket>/`, and the proof-video status for the ticket. Every line in the comment has a command behind it; nothing is described from memory. A base that was never recorded is itself a finding, and the save says which base it measured against.
- **Writes.** One new comment on the ticket, never an edit of the previous one, headed with the date and time. It holds the branch, worktree and PR, the freshness of the pre-review marker, what is owed to Codex, the UAT handoff and proof-video state, then done, next, open or blocked, decisions since the last save, and findings worth keeping. It then records a saved mark under `~/.claude/state/lane-console/marks/` so the board shows the lane as saved, which matters most during a limit pause.
- **Decisions are counted honestly.** The comment gives the number settled inside the lane, and the number taken to the coordinator with each answer quoted as the person gave it, and it lists every requirement that is unmet or unverified. A question that disappeared because a requirement was narrowed does not count as settled. If the engineer replied to something after the previous save, the decision log is checked for a matching entry, except for a foundational-truth override, which is written in full on the ticket and nowhere else.
- **Status.** If real work state has moved past the ticket's status, the save moves it according to the status-move permission: when granted it moves and reads back, when not it asks through the coordinator. Where the proof video is still owed the move is refused and the save acts on that line.
- **Planned stop.** The account check at the save point may say this session's account lacks room for the lane's next stretch. That is a planned stop: no further work in this session, the lane resumes in a session on the account it names, and the reply ends with the marker.

#### The cleanup

- **Reads.** The repository's checkout from the registry, the worktree list, the lane's git directory, open desktop sessions working in the lane, the owed-review file, the handoff bundle, the proof-video attempts, and the newest UAT result comment.
- **Plan first.** A dry run prints planned removals, the merged remote branches (each with its tip and the base that contains it), and the things it will refuse to touch, with reasons. A refusal is reported as a finding and does not stop the remaining work.
- **Steps in order.**
  1. Read the owed-review list before it disappears with the worktree; commits listed there never had a Codex review and are put in the report.
  2. Delete each merged remote branch from the base's own remote, one visible call per branch with a lease on the recorded tip so the delete fails if the branch moved.
  3. Hand the UAT over: if the handoff bundle is not published, build and publish it before step 6 deletes the lane browser's screenshots. Then settle the proof video (see [proof videos](proof-videos.md#proof-videos)): attach a built one, or launch the narration agent when the PR merged and footage of its final code exists, and prune footage last.
  4. If the lane closed before its dev UAT ran, work out from the newest result comment whether it covers the latest merged change; if not, run the deployed-UAT steps from this session or record that it is owed.
  5. Remove the lane locally with the launcher's cleanup mode, which re-checks everything before each removal.
  6. Stop the lane browser, which deletes its profile with a read-back, then delete the browser state folder and its title and error files. Remove any leftover recipe clone.
  7. Read back: worktree list, branches matching the ticket, remote heads, browser status.
  8. When the PR has merged but no lane-state comment postdates the merge, post one assembled only from what is readable from outside the lane, and state that the lane's own reasoning is no longer available.
- **Writes.** A cleanup ledger per ticket under `~/.claude/state/lane-cleanup/`, the removed worktree and branches, deleted remote branches, the browser folder, and possibly one closing comment on the ticket.

### The rules it enforces

- Save before any cleanup, and say so in one line.
- A lane cannot remove itself: cleanup refuses to run from inside the lane, and also waits while a live Claude process or an open desktop session is in it.
- **What cleanup never removes.** A lane is left standing, with the reason stated, if its path is a symlink, its head is detached, its worktree is locked, a live session is inside it, its head is not yet contained in the base, or deleting it would lose something (uncommitted files, unpushed commits, ignored files that matter). A branch is left if it is protected, not yet merged into the base, checked out by a worktree that remains, or moved while the run was in progress. A remote branch is left if the base does not contain it. Work that is unmerged or unpushed is saved and reported, never removed.
- The engineer invoking cleanup is the approval for deleting that ticket's merged branches. It creates no second worktree and acts on nothing outside the ticket.
- **Fixture teardown.** Scaffolding that lives in the repository is deleted on the branch before the merge. Data created in a shared deployment survives the branch, so each item carries the ticket id in its name from the start, is listed as the lane goes, and is removed at the end with proof: the read-back that shows it gone, not the delete command's own claim. Local fixtures are removed without asking. Shared ones need the coordinator's yes, requested with the list. An item bearing another ticket's id is never deleted by this lane. If it is unclear who owns something, it stays and the question is recorded in the handoff. Whatever is intentionally left behind is stated in the PR and in the save.
- A browser profile holds a copy of a saved sign-in, so it is deleted only with a read-back of its absence, and the sign-in itself is never revoked.

### How it fails

- **No checkout configured.** Cleanup prints what the config read returned and stops.
- **A delete is refused or the branch moved.** The refusal is reported verbatim and the rest continues.
- **The worktree has something to lose or a session is live.** A refusal line; nothing is forced.
- **The lane browser will not stop.** The stop command returns a non-zero status and keeps the profile; a driver still holding the lane also blocks it. The files stay and the printed line is reported.
- **A recipe clone is not one the tooling made.** It refuses and reports, killing and deleting nothing.
- **The status move is refused.** A line saying a proof video is owed means neither close nor accept; act on the line.
- **A save fails to post.** Nothing is claimed saved; the lane-state mark is made only after the tracker prints the comment's URL.

### Hand-off

A saved lane is resumed by a later session that reads the newest lane-state comment first (see [starting a lane](starting-a-lane.md#starting-a-lane)). A cleaned lane leaves the board as described in [the console](console-and-accounts.md#lane-console-lane-state-and-accounts), and the coordinator reads the cleanup report for owed reviews and left-standing fixtures. What the save or cleanup could not finish, a proof video or a deployed UAT, is carried in its report and on the ticket.
