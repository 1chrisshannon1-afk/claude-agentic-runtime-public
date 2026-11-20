# Proof videos

This page describes how a lane turns its own filmed local UAT into a narrated video that is attached to the ticket and uploaded privately.
It covers the recorder, the eligibility test, the agent that builds the video, the upload, and the gate that keeps a ticket from closing while a video is owed.

## Proof videos

```mermaid
flowchart TD
    A["Local UAT runs under the recorder"] --> B["Attempt folder with footage and step log"]
    B --> C{"Judged on the screen: passed?"}
    C -->|"no"| D["Attempt marked unused"]
    C -->|"yes"| E["PR merges"]
    E --> F{"Footage matches merged code?"}
    F -->|"no"| G["Video stays owed: refilm"]
    F -->|"yes"| H["Proof-video agent writes spec and edit"]
    H --> I["Build: voice, captions, cards, compose"]
    I --> J["Check sheet against the report"]
    J --> K["Lane attaches video to the ticket"]
    K --> L["Private upload, read back"]
    L --> M["Owed gate clears"]
```

### What it is for

A reviewer or a later reader should be able to watch the real run that proved a ticket, at the commit that merged, without driving the app themselves. Nothing is replayed for the camera: the recorder films the lane browser while the UAT driver (Codex, or Claude when Codex is proven down) performs the ticket's local steps and logs each one as it goes. Afterwards a background agent writes narration and cards, cuts the footage to the steps, and builds the video; the lane session, never the agent, attaches it.

A video exists only where there is something to see. A ticket whose UAT has no user-facing surface, or a repository that makes no narrated video, owes none. For those, the evidence is the recipe's transcript and the gate receipts on the ticket.

### What triggers it

- **Filming.** Every local UAT is filmed. The Codex UAT wrapper starts and stops the recorder itself. When Claude runs the UAT as the fallback, it does so between `proof-video begin` and `proof-video end`, which take the lane's driver lock, start recording, say where to log steps, and judge the attempt at the end.
- **Re-filming.** Fix commits pushed after the final filmed pass can leave the footage out of date. Ahead of the merge, `proof-video eligible` with its pre-merge option answers whether a fresh film is needed. If so, the lane films once for the whole batch of fixes, and only after its usual preconditions hold again: a quiet review loop, a pushed branch and finished checks.
- **Building.** When the PR has merged, the eligibility check runs, either by the lane, by the deploy watch right after the merge, or by cleanup. If it says eligible, the proof-video agent is launched in the background with the ticket, PR, attempt and repository.
- **Attaching and upload.** The agent returns the finished file; the lane session attaches it with `proof-video attach`, which also starts the upload.
- **Retry.** A failed upload is retried by `proof-video youtube`.

### What it reads and writes

Everything for one ticket lives under `~/.claude/state/proof-video/<ticket>/<attempt>/`:

- `target.json`: which commit the UAT was run against, whether the working tree was clean, the app's address, the driver, and when it started and ended.
- `raw/`: the footage, as frames plus a frame index and a capture record. Frames exist only when the page repainted.
- `uat-steps.jsonl`: a start event and an end event for each UAT step, timestamped in epoch seconds, recording the action taken and the visible outcome. It is the timeline the edit is cut from.
- `report.md`: the driver's written UAT report with observations, evidence, limitations and a verdict, copied across from the driver's workspace.
- `expected.json` and `expected-stop.json`: snapshots of the final UAT protocol block on the ticket, taken when the run starts and again when it stops. An error declaration is validated against these two files alone, never against the live ticket.
- `spec.json` and `edit.json`: written by the agent. The spec carries the ticket card, the PR card and the spoken lines; the edit lists which footage clips to show and where each line lands.
- `ticket.json`: a copy of the ticket, as the tracker shows it, taken for the build's cards.
- `out/`: the build's result: the video, a contact sheet with one still per spoken line, the sheet's data, a result record and a build log.
- `state.json` per attempt: the attempt's state and, after attach, its upload record.

Each attempt sits in exactly one state: it is being recorded, captured, being built, built, attached, skipped, failed, unused, or a spotcheck. Only `proof-video attach` is allowed to record attached. A spotcheck is a narrow check rather than the ticket's UAT, so it never replaces or overrules real UAT footage. When the operator waives a video, a record of that waiver is kept in the ticket's own proof-video folder.

On the ticket the build reads the issue and the PR; the agent may only read from the tracker, and every write, including the attach and any comment, belongs to the lane session. The upload reads a stored refresh token and an OAuth client from the secret manager through `gcloud` and never prints a value.

#### The subcommands

- `begin` and `end` bracket a UAT that Claude runs itself. `start` and `stop` are the Codex wrapper's equivalents.
- `latest` prints the newest attempt's folder. `status` lists every attempt with state, commit and time, and for an attached one its upload status, link and next step.
- `verify` prints each attempt's verdict as every gate judges it; exit 3 means a flag. `coverage` reports per-step frame counts, so gaps in the footage show up even mid-run. `step-format` prints the one definition of the step log.
- `eligible` is given the ticket and PR, optionally the repository and the pre-merge option. It chooses the newest attempt that passed, is not unused, and has a step log that clears the verdict check, provided the code the app served matches the PR's head or departs from it only in tests and documentation. Pulling the base branch into the lane after filming is not a code change unless the merge had to resolve a conflict. The output is JSON; the exit is 0 when eligible, 3 when a fresh film is needed and 1 on error. Unless the pre-merge option is given, the PR has to be merged already.
- `build` makes the video: voice, captions, cards, composition, contact sheet. Exit 3 means not configured, exit 4 means not applicable because the repository makes no narrated video.
- `attach` uploads the built file to the ticket, links it in a new ticket comment, then records attached, uploads privately and drops that attempt's footage. Exit 8 means the standing permission to attach lane evidence is not granted; the lane asks through the coordinator and repeats with the approval flag after a yes. A `description` flag carries one sentence.
- `youtube` retries the upload for an attached attempt, with a flag to record a video already found on the platform and a flag to confirm that it is not there after an unclear upload.
- `mark` sets a state by hand (never attached). `prune` drops footage that no video can still come from. `waive` records the operator's own words that a ticket needs no video, posts a waiver comment quoting them, and writes the waiver record.
- `owed` is the one decision on whether a video is still owed (see below).

### The rules it enforces

- **A pass is judged on the screen.** The commands `stop`, `eligible`, `build`, `attach` and `youtube` each run the attempt's own step log through one shared verdict module; the result string the driver typed is never trusted alone. A step fails if its observation is absent or blank, if its final observation displays one of the error classes (a generic failure message, unavailable, a server fault, a timeout, a refusal, or a non-answer), or if it began and never finished. A failure at stop marks the attempt unused, and `eligible` will not accept an unused run even of the final code.
- **An expected error is declared, not assumed.** When a ticket's step is meant to end in an error, the start event of that step has to say so, quoting the expected wording and giving the step's number in the ticket's last protocol block. The declaration stands only when that wording appears in the same bullet in both snapshots, and it excuses just those words.
- **Footage of the merged code only.** The final video is prepared after the merge, from a filmed pass of the code that merged. Filming before the merge is fine, but later changes may require a re-film.
- **The agent first confirms it is still owed and still proof.** It runs the owed check, which must exit 3 naming the brief's attempt (footage eligible and not built, a build interrupted, or a build failed), and then the eligibility check, which must name the same attempt. Otherwise it marks the attempt skipped with the reason and builds nothing.
- **Only a real UAT gets a video.** A report whose verdict is not a pass, or that has no user-visible steps, builds nothing. If a spoken line would claim success over a still that shows an error class, the line is cut; if that step was the proof, the attempt is marked unused. The sole exception is an honest refusal that the step declared, where the line says what the screen showed.
- **Length and pacing.** The result may not exceed three minutes. Speech is never accelerated or slowed; instead the edit holds the picture until the voice finishes. The script is paced at roughly 140 words for each minute of footage, with one idea per line (typically eight to twenty words), and each line must be finished being spoken before its footage runs out.
- **Structure.** An opening in two long lines (the ticket card and the PR card) covering the problem in the user's terms, why it mattered, what changed, how in one plain sentence, and what the viewer is about to see; then one line per shown step; then a closing line stating the result the steps just showed.
- **Plain words, no internal names.** No ticket ids, PR numbers, file names or branch names are spoken. A mechanical grep for those runs on the spoken lines before building.
- **Every spoken claim is backed.** A result claim must appear in the report or step log and on screen at that moment. Each opening sentence is recorded with its source and the words it rests on. A part no source states is cut, never guessed. Credits come from the record: the ticket's writer, the PR's author and only reviewers who approved, by first name. Status is whatever the tracker and the PR say now.
- **No client data in the text.** Narration goes to a speech provider, so clients are never named, and no patient data may appear in narration or frames; videos come from synthetic test data only.
- **Voice.** Where the repository configures a key for the preferred commercial voice, that key reaches the build through a pipe and never sits in a file or on a command line. If that voice cannot be used, either because the key is missing or because the provider refuses, the entire build switches to a second provider via the cloud command line, under the identity and project the operator designated for this machine. With neither available the build halts and explains. The build reports which voice it ended up using, and it requires a loudness-measuring tool plus, on macOS, a Swift toolchain.
- **At most two rebuilds** after the check; then the attempt is marked failed with the reason.
- **One upload route.** Every video goes up through one module over the platform's data API, never through a browser or a script of one's own. It uploads private only, to one fixed channel, into a playlist that must already exist and be private, and it never updates, deletes or changes privacy afterwards. A marker line at the end of the description (the ticket and attempt) is searched for before every upload, so a found video is recorded rather than re-uploaded. The tool reads back every promised field before recording verified. Only the operator performs the one-time sign-in that makes the stored token. The synthetic-media disclosure is not set by the tool; the operator sets it by hand after upload.
- **Unknown stays unknown.** An upload whose outcome is unclear is recorded unclear and never re-sent by the tool; a person checks the platform and re-runs with the found video id or with a confirmation that it is absent. A refused sign-in or permission, or a quota refusal, is never retried.
- **The owed gate.** `proof-video owed` answers in a single line. It exits 0 when no video is owed or the video is done, 3 when one is owed and 1 when it cannot decide. Once a PR has merged without usable footage, the video remains owed until someone has built and attached a video from a filmed pass over the merged code, or until the operator waives it. While the exit is 3, the tracker wrapper declines the accepted and released status moves and any completed-close, and the intake brake declines a plain close. Nothing in the lane's own work pauses for a video; what is held back is acceptance, closing, and pruning of footage. Pruning runs only after the video is settled, and it spares any attempt that is still recording, captured, building, or built but not attached, as well as the attempts a pending owed decision depends on.
- **Filming can be paused.** The operator can pause filming for all lanes. During a pause the local UAT is still run and must still pass, with no recording, and it does not hold up a merge. Owed videos are waived per ticket with the waive command, which needs the operator's own words and where they said them; a session never invents one.

### How it fails

- **The UAT fails the screen check.** The attempt is unused; a later passing run of the final code is needed.
- **Footage does not match the merged code.** `eligible` exits 3 and the video stays owed; the answer is a re-run of the local UAT, never marking the attempt unused to make the line go away.
- **The build fails.** The attempt is marked failed with a log path; the owed check names it so the agent may rebuild in place, within the two-rebuild limit.
- **The build is interrupted.** The attempt stays in building and the owed line says so; the owning session finishes it, and a cleanup session leaves an in-lane build alone.
- **The upload fails.** An upload problem never makes the attach fail. The attach prints one line naming the failure and the retry command, and keeps the built file so the retry has something to send. The upload module's exit codes: 0 verified; 1 failed, which includes a clash with the stored record; 2 bad usage; 3 not set up because the token secret does not exist; 5 unclear; 6 sign-in or permission refused.
- **Attach is blocked by permission.** Exit 8 and the file is reported ready; on the engineer's yes, repeat with the approval flag.
- **No narration key.** The build falls back to the second provider; with neither, it stops.
- **A stuck owed state.** `owed` can be undecided (exit 1), in which case everything is kept until it is decided.

### Hand-off

The attached video and its upload link sit on the ticket and are listed in the lane's saved state, so [lane save and cleanup](session-hygiene.md#lane-save-and-cleanup) reads its status, and cleanup settles any video still owed before it prunes footage. The filmed run is the same local UAT described in [UAT and the lane browser](uat-and-browser.md#uat-and-the-lane-browser). The gate that blocks acceptance is the one the lane meets in [push, PR and merge](landing-and-releases.md#push-pr-and-merge) on its way to the accepted move.
