# UAT and the lane browser

A lane demonstrates its ticket in a live app twice: once locally before any human looks at the PR, and once on the shared dev deployment after the merge. This page explains how the runs are scripted, which browser carries them, and whose judgement closes them.

## UAT and the lane browser

```mermaid
flowchart TD
    A["Review loop clean, branch pushed, checks green"] --> B["Recipe posted on the ticket and rehearsed from scratch"]
    B --> C["Lane browser started and signed in from the saved sign-in"]
    C --> D["The uat command probes which engine can run"]
    D -->|"Codex answers"| E["Codex drives the lane browser, filmed"]
    D -->|"Codex down on two probes"| F["Claude runs the same steps, filmed"]
    E --> G["Handoff comment posted on the ticket"]
    F --> G
    G --> H["PR merges and the dev deployment serves it"]
    H --> I["Dev UAT in a visible browser, engineer signs in"]
    I --> J{"Author's verdict"}
    J -->|"pass"| K["Ticket moves to accepted"]
    J -->|"fail"| L["Follow-up PR in the same lane, then repeat"]
```

### What it is for

A ticket counts as done when someone can watch the behaviour work in the real app by following steps that a stranger could repeat. Two passes provide that:

- the **local UAT** runs the ticket's local steps against the lane's own stack before the PR is shown to a person. It yields the filmed footage plus the screenshots a reviewer later sees as the author's precheck;
- the **dev UAT** replays the local and dev steps on the repository's shared dev deployment once the merge is live there. That is where the author judges the merged code.

Whoever drives a pass, what comes back is evidence. The pass or fail is the author's own verdict, reached by reading the report one step at a time against each step's expected result. The independent checks on a change are the human PR approval and the release testing, not this run.

### What triggers it

- **Readiness for the local pass.** The lane waits until nothing automated can still alter the code: the implementer's loop has gone clean with no fix batch queued, the push has gone out through the usual gate, and every PR check, outside analysers included, has finished green. It does not wait on the PR-side Codex review or on a human, because this pass precedes the human. During the wait the lane writes the recipe and rehearses it so no time is idle. A pass taken while fixes were still landing has to be repeated.
- **Re-filming.** When commits arrive after the last filmed pass, a pre-merge eligibility check says whether to film again. The lane films once for the whole batch of fixes, after the readiness conditions hold again.
- **The handoff comment.** The lane produces it unprompted as soon as the local pass succeeds, regenerating it if review later alters the protocol. Waiting for the merge is not part of it.
- **The dev pass.** The merge watcher and deploy watcher announce when the dev deployment serves the merged commit. If the merge touched only files the dev deployment's pipeline does not ship, the watcher reports that there is no deployment to wait for, and the ticket takes the no-dev-deployment route described below.
- **A spot check** of one behaviour, such as a reviewer's open point, also goes through the `uat` command. It is filmed but tagged so it can never stand in for the ticket's own footage.

### What it reads and writes

- **The ticket.** The recipe and the UAT protocol live there and nowhere else: not in the PR, not in the repository, not in chat. The handoff comment, the run's report and the author's verdict are further ticket comments, all written through the tracker wrapper.
- **The lane browser folder**, under `~/.claude/state/lane-browser/<KEY>/`, with owner-only permissions. It has a `profile` directory (the browser profile, whose cookies make it a credential store), a `downloads` directory, a `codex-ws` directory (the single place the sandboxed Codex run may write), a `state.json`, a `driver.lock` while someone drives, and a log. The state record keeps the browser's process id and start time, its port, the checkout it was signed in from, the app address, the sign-in page, which saved sign-in was loaded, the identity endpoint used, the user the app reported, and the reason when that report could not be read.
- **The saved sign-in.** The engineer creates it once with a separate command; where it lives comes from the sign-in integration in the machine-wide lane configuration. It is a browser storage state with owner-only permissions that opens whatever its cookies reach, so it stays on this machine, is never duplicated elsewhere, and never goes into a repository.
- **`~/.claude/state/playwright/`** receives the Playwright launcher's output and relay logs, plus a small injected script that stamps the ticket into page titles. If a lane browser refuses to start, its reason lands in a lane-browser error file there.
- **`~/.claude/state/uat-handoff/<TICKET>/`**, owner-only and outliving the lane, holds the handoff bundle. It contains a JSON record (ticket, PR, tested commit, app address, org and role, the steps and expected results exactly as written, and a hash of the protocol text), an `evidence` folder with copies of the precheck screenshots and the precheck report, and a `.publishing` directory that acts as a lock so only one publish per ticket runs at once.
- **Footage and the step log** go to the proof-video tool's own state; see [proof videos](proof-videos.md#proof-videos). The driver records each step with what it saw and its outcome, and a pass is judged from the screen, not from the outcome word the driver typed.
- **The lane configuration** supplies the repository's local-stack settings, its dev deployment (address, health path, and the field that names the served commit) and the sign-in identity endpoint.

### The rules it enforces

#### The recipe

- Each ticket carries a recipe for the local UAT, and the author has executed it end to end before a person gets the PR, since any reviewer may follow the local steps themselves. An unrehearsed recipe does not count. A ticket with no user-facing surface states that UAT is not applicable.
- The recipe works in its own checkout of the PR's head, created by a helper command run from the lane and placed away from all worktrees, along with its own private copies of the environment files that the stack reads. It builds an isolated, disposable data deployment of its own. It must not point a reviewer at a shared local deployment that other branches write into, and it must not create a fresh shared cloud deployment for the ticket.
- It signs the reviewer in as themselves, creates every fixture the steps depend on, starts the stack with the frontend's auto-open switched off, then lists the steps: where to go, what to do, and what success looks like. The reviewer's share should take about a quarter of an hour.
- It finishes with teardown and read-backs: processes stopped, data gone, private config put back, the clone deleted.
- A step whose starting data lives only in the author's local stack counts as a test, not a UAT. It becomes a single question to the engineer. Nobody quietly builds that fixture on the dev deployment.

#### The engine

- The `uat` command takes the ticket id and a prompt file. The file holds the ticket's UAT steps word for word, the precise target, and the evidence that proves each step. Its options select a spot check, a dev run, an address override for the dev run, and the merge commit that the deployment must already contain.
- The engine is chosen by the availability probe, repeated about 30 seconds later before any conclusion. If Codex answers, Codex executes. If both probes fail, a non-interactive Claude run executes instead: it writes Playwright scripts that connect to the same browser port and has no browser tools of its own, so it cannot launch one. If the probe reports a local fault, the command stops. A Codex run that breaks midway triggers a fresh probe, and the fallback happens only when Codex is shown to be down. An environment variable can force either engine.
- The Codex route runs through a second tool that refuses unless the lane browser is up and, tested live against the app, still signed in as the user recorded earlier. It acquires the lane's driver lock, starts the screen recording, and runs Codex in a sandbox restricted to the `codex-ws` folder, with network access for the debugging port. That is the single case where a Codex run is not read-only. Codex is told to attach over the debugging port to the already signed-in context and leave cookies and storage alone.
- The prompt carries the ticket's steps unedited from the live ticket. The report is relayed as Codex's work, including target, steps, observations, evidence and each limitation it admitted, and never presented as the lane's own. If Codex claims to have no browser tools, the claim is accepted only after an actual attempted call and its literal error.
- If `uat` itself cannot run, the lane runs the steps in the same browser between the proof-video begin and end commands, holding the lock, and states in its reply that Codex was not used.
- A `uat` call launched from inside a Codex sandbox stops immediately with exit 3, because the operating system will not let a browser start there; it names the command to run outside.
- Exit 3 also covers a repository whose dev deployment or local setting is not configured, or a missing Playwright interpreter. The message names the fix and nothing runs. A repository with no dev deployment gets a not-applicable verdict and exit 0.

#### The lane browser

- There is one Chromium per lane, managed by `lane-browser` and bound to a random port from 9300 to 9899 on the loopback address only. It runs headless, because a windowed browser sitting on another desktop once grabbed focus and dragged the engineer's view over. Its subcommands: ensure (start and print the port), show (restart with a window for watching or hand sign-in), hide (back to headless), signin, check, stop, status, port and driver. Show and hide restart the process while keeping the profile, port and session.
- **Sign-in.** The signin subcommand loads the saved sign-in, opens the app, and waits for two consecutive reads away from the sign-in page. It then prints the handful of fields that the app's identity endpoint returns, fetched using the lane browser's session, and no other part of the reply. When the endpoint is unreadable (a status other than 200, a redirect, a body that is not an object carrying those fields, or a thrown error), the command reports the path plus the status or the kind of error, reveals nothing of the body, and ends with exit 4. With no scripted sign-in for the repository, a person signs in inside a shown browser and the report says so.
- **No credentials typed by a session.** Sessions never enter a password or a sign-in code, never write a token file, and never handle a token. A sign-in produced by the lane's tooling counts as signed in. One case differs: when the ticket itself modifies login, session handling or identity, a person completes the login inside a shown browser, and the report states which route was taken. An expired saved sign-in means asking the engineer for a new one; saving it is theirs to do.
- The saver the engineer runs opens a windowed Playwright browser on the app's sign-in page, waits up to fifteen minutes for two consecutive reads that show signed in, reads the storage state in memory, and writes it owner-only. It prints counts only. Exits: 0 saved, 1 unfinished or not saved, 2 usage, 3 no sign-in page or invalid configuration, 4 sign-in integration disabled.
- The lane's local stack must already contain the signed-in user and, where the app has orgs, one for that user. The recipe provisions both. Sign-in does not verify this, so an identity endpoint answering from the session's claims alone can name a user whose records do not exist.
- **Never sign out and never read cookies.** A lane never signs out of the browser, never prints, reads or exports cookies or storage, and never reloads a previously saved storage-state file into a lane's browser.
- The check subcommand asks live who the browser is signed in as. Status lists every lane with the identity noted at its last sign-in, which is not live. Stop closes the browser and removes its profile, with read-backs of both, refuses while someone drives unless forced, revokes nothing on any server, and belongs to the lane's wind-down.

#### How Playwright attaches

- A session's Playwright tools start through a launcher that first starts a small relay on the loopback address and points the Playwright server at it. The server asks the relay for a browser address on first need and again if the connection is lost.
- The relay answers according to where the session sits at that moment. Inside a lane the answer is the lane browser, obtained through the ensure subcommand, so one sign-in serves the session's own tools and Codex runs alike, no matter how the session was opened. Outside a lane the relay launches a private browser with a window and a disposable profile, loaded with the saved sign-in's cookies, and quits it a few seconds after the last page or client disappears.
- If a session that began with its private browser enters a lane, that browser is closed and the next call reaches the lane's.
- Tools that export storage are disabled by default. In a lane every page title is prefixed with the ticket, and so is a shown browser's window title; a shown lane missing the ticket in its window is reported rather than ignored. The general discipline: choose the app's tab by address and remain in it, close only tabs this session opened, leave the lane browser running, and keep output files out of repositories.

#### The driver lock

- A lane's browser has one driver at a time. The Codex UAT tool holds the lock for its whole run, recording its process id and a label in `driver.lock`, and drops it at the end. A lock whose owner has exited is treated as stale. The status subcommand names the holder.
- Nothing mechanically blocks the session's own browser tools during that time, so the lane simply stays away: it dispatches, says it is waiting, and does nothing else until the report arrives. Separate lanes run side by side, each with its own headless browser, profile and cookies.

#### The handoff comment

- The handoff command posts one self-sufficient ticket comment, with no link a reader must follow. It states the test location, org and role, prerequisites, every step alongside what counts as passing it, a screenshot taken during the author's precheck beneath each one (stored as lane evidence and rendered in the comment), and a template for recording the result. A not-applicable ticket gets a two-line comment saying no UAT is needed and why.
- Steps and expected results are copied unchanged. A step lacking an expected result is a criteria defect raised with the engineer, not something to fill in. If a later comment corrects a step, the correction is applied and its source listed. When the protocol text's hash has changed since the bundle was made, the steps are rebuilt and evidence for the altered steps is dropped.
- Precheck screenshots show what the author saw. They never define a pass; the ticket's expected result does.
- If a lane ends without posting the comment, cleanup posts it.

#### The dev UAT and the verdict

- It runs against the dev deployment in a **visible Playwright browser** where the engineer can both observe and perform the sign-in. Their own Chrome is never used, and neither is a headless run. For Codex, a shown lane browser is opened on the dev deployment and Codex receives its port, since the sandbox may be unable to read the state folder.
- Before opening it, the lane sends the coordinator one message naming the sign-in it needs for the window titled with the ticket, and the test data the steps will create, each item labelled with the ticket. The sign-in itself can only be performed by the operator. The lane proceeds once the coordinator has replied and the engineer has signed in.
- The lane moves the ticket to its in-UAT state and runs `uat` with the dev option and the merge commit. The command refuses unless the dev deployment's health check reports a build containing that merge, so a run can never test older code. It waits up to fifteen minutes for the sign-in and closes the browser when the run ends, whatever the outcome.
- The lane then walks the engineer through the report step by step against each pass condition, adding its own reading, and asks for the verdict: pass, fail or blocked. That verdict belongs to the author, not to Codex and not to the lane. It is recorded on the ticket and in the lane's state.
- **Pass:** the ticket moves to accepted and the issue closes, under the repository's status-move permission and subject to the proof-video check in [proof videos](proof-videos.md#proof-videos). **Fail:** the ticket returns to merged and a follow-up PR carries the fix. **Blocked:** a step could not execute for a cause outside the change; the evidence is reported and the ticket stays in UAT while the engineer decides.
- With no dev deployment the lane says so, and the verdict is based on a local UAT pass over the merged code, meaning the filmed pass the proof-video tool identifies. If none qualifies, the lane says no pass was filmed at the final code and asks through the coordinator whether to re-run before a verdict. A merge never implies a verdict. A missing dev-deployment setting is reported and the post-merge UAT stays owed rather than being counted as passed.
- Anything the steps created on a shared deployment is torn down only after asking the coordinator, listing each fixture; only what the answer approves is deleted, then confirmed by read-back.

#### A UAT failure and its follow-up

- A failure found in UAT is repaired by a second PR that stays in this lane and on this ticket; opening a fresh ticket or dividing the work is not how it is handled. The fix lives on a new branch in the same worktree, named like the lane's branch plus a suffix and counter, cut from the lane's base, with that base recorded on the new branch exactly as a new lane would record it.
- The failure as observed after the merge is the requirement to satisfy. The implementer loop, the pre-PR checks and a local re-run of the failing steps all happen again, and the handoff is refreshed if the protocol moved. The new PR's title names the ticket, and its description links back with a plain reference line, never a keyword that would close the issue.
- The whole green-to-merged sequence then repeats for the new PR: handoff, watch, merge, deploy, post-merge UAT and verdict. A failure whose cause lies outside the ticket is reported, not repaired.

### How it fails

- **The lane browser will not start.** The call that needed it reports so, with the cause in the lane-browser error file under `~/.claude/state/playwright/`. The lane says this instead of carrying on.
- **Not signed in.** The Codex UAT tool refuses on a failed live check. An expired saved sign-in means asking the engineer for a fresh one.
- **Identity endpoint unreadable.** Exit 4. A ticket that itself changes that endpoint hits this until the configuration is changed and the lane signs in again.
- **Codex dies mid-run.** A new probe decides; Claude takes over only when Codex is proven down.
- **The deployment does not yet serve the merge.** `uat` refuses with exit 1 and starts nothing. A failed deploy is reported and never re-run by the lane.
- **Not configured.** Exit 3 naming the fix; the dev UAT remains owed.
- **A footage defect.** A step with an empty observation, one whose observation shows a class of error, or one that began and never finished fails whatever the driver wrote, and the attempt is recorded as unused. A step expected to show an error has to declare that, quoting the ticket's expected result.
- **A stale or contested lock.** Stopping a lane's browser while someone drives it is refused unless forced, and the lane never drives while the lock is held.

### Hand-off

- Footage and the step log pass to [proof videos](proof-videos.md#proof-videos), which builds a narrated video after the merge from footage of the code that actually merged.
- The handoff comment feeds [push, PR and merge](landing-and-releases.md#push-pr-and-merge) and the merge handoff the engineer reads; the verdict moves the ticket to accepted. A fail loops back through [the implementer loop](implementer-loop.md#the-implementer-loop) in the follow-up PR.
- Sign-in requests, test data on shared deployments and fixture teardown go to the coordinator; see [the coordinator](coordinator.md#the-coordinator).
- The lane stops its browser and saves its state as part of [lane save and cleanup](session-hygiene.md#lane-save-and-cleanup).
- The checks that come before all this are in [pre-PR checks](pre-pr-checks.md#pre-pr-checks).
