# Reviews, Codex and the stand-ins

Each commit a lane makes gets read by a second reviewer before it can leave the worktree, and that reviewer is Codex.
This page covers how the review runs, how an outage of Codex is established, and which Claude agents substitute while it is out.

## Reviews, Codex and the stand-ins

```mermaid
flowchart TD
    A["Implementer makes a commit"] --> B["Availability probe"]
    B -->|"answers"| C["Codex reviews the commit"]
    B -->|"fails"| D["Wait about 30 seconds, probe again"]
    D -->|"answers"| C
    D -->|"fails again"| E["Codex proven down"]
    E --> F["Review agent reviews the same target"]
    E --> G["Commit added to the owed list"]
    C --> H{"Blocking finding?"}
    F --> H
    H -->|"yes"| I["One fix commit, reviewed on its own"]
    I --> B
    H -->|"no"| J["Pre-review marker stamped with the commit"]
    J --> K["Push and PR creation allowed"]
    G --> L["Catch-up Codex review once the probe passes"]
```

### What it is for

The point is that shipped code has been judged by something besides the session that wrote it. An author cannot reliably separate a sound decision from a defence of its own work, so a second reader examines every commit, fixes, documentation changes and reverts among them. The same logic covers diagnoses and design calls, through consults, and disagreements, through a referee.

The word Codex names two separate things here, and the rules treat them differently:

- **The local Codex command-line tool.** The implementer runs it to review commits, and sessions consult it. It has no per-PR budget. It does draw on a single account-wide usage window shared by every lane on the machine, so an unnecessary review uses up what the next lane needs. Exhausting that window is an outage, answered with stand-ins; it is never grounds for skipping a review or rationing consults.
- **A Codex reviewer attached to the pull request**, in repositories that wire one into their GitHub workflows. It has its own per-PR allowance of passes, its own cost, and a failure mode in which a green check means nothing was reviewed. Its limits never transfer to the local tool: running out of PR-side passes tells you nothing about local capacity.

When the local tool cannot answer, Claude agents stand in. They share a model family with the session that asks, so their agreement counts as weaker evidence and must be backed by a check that was actually run.

### What triggers it

- **Every commit.** The implementer reviews each commit it creates; the loop is described in [the implementer loop](implementer-loop.md#the-implementer-loop). A fix round reviews only the fix commit. A range review is kept for two situations: the first review of a change that landed as several commits, and the catch-up after an outage. The range starts at the lane's recorded base ref, whose remote name is whatever was recorded when the lane was cut, never a remote the reviewer guesses.
- **The push gate.** In a lane, a push or PR creation is refused unless the pre-review marker covers every commit being sent.
- **A probe at the start of every round.** The availability probe goes first, so an outage costs a single round rather than a failed call followed by a fallback.
- **A consult.** A session runs a read-only Codex consult, without debating whether to, in these situations:
  - the first explanation of a problem has failed and a second is about to be proposed;
  - a design decision that would be difficult to undo is imminent: a shared contract or schema, something users will see, a verdict that an approach cannot work, or a redesign (a small choice that is easy to reverse follows the decision principles and needs no consult);
  - the session is poised to dispute a reviewer's point, or to adopt a finding that alters the design;
  - one fix has led to another in the same predicate twice;
  - a question is about to go to the engineer.
- **A rejected finding or consult.** Whenever Codex's answer is not accepted, the referee agent is dispatched.
- **A PR review the engineer requests.** The review agent performs it, not Codex, unless the engineer says otherwise.

#### How a consult is run

The question is written to a prompt file and piped to the Codex command in a read-only sandbox at high reasoning effort, in the background, since a run can last over ten minutes. The brief presents the evidence against the asker's own view and lists the counterexamples it cannot answer. It limits the question to named files and requests the cheapest check that could disprove the recommendation. One consult per question: if the answer names a check, the session executes it and consults again only when the result contradicts the answer or the question has changed. Codex never modifies a lane.

### What it reads and writes

- **`<git-dir>/codex-pre-review-ok`** stores one commit id, the latest commit whose review came back clean. The git directory is the worktree's own, a per-worktree folder under the main repository's git directory, so each lane keeps an approval matched to its own head, and the file never enters a commit or diff. The implementer writes it after the review is clean and after any fix commits.
- **`<git-dir>/codex-review-owed`** lists commits that only a stand-in reviewed. Each line has three tab-separated fields: the commit id, the UTC time, and the first error line from the failed probe. Every commit the stand-in reviews is listed, whatever its verdict, which keeps an original commit visible even when a later fix passed.
- **The pull request body** repeats the obligation as lines tagged as owed reviews, each naming a commit. The dispatch hook consults these lines when the file lists nothing.
- **The lane's branch configuration** records the base ref, read from the branch's `lane-base` entry, with the base configured for the repository as a fallback.
- **`<git-dir>/implementer-ticket-rounds.tsv`** is the ticket's cumulative count of review rounds: one tab-separated line per permitted round, oldest first, never reset between dispatches. Per-dispatch counters and decisions are logged next to it in `<git-dir>/implementer-rounds.log`.
- **`~/.claude/state/machine-health/codex-available.jsonl`** receives one appended line per probe with its time, exit code and meaning. Nothing reads it to make a decision; it feeds the health view.
- **`~/.claude/state/codex-quota/`** holds one small file per session so a low-usage warning repeats only when the reading changes. The warning comes from Codex's own session logs under `~/.codex/sessions`, which costs nothing and asks Codex nothing.
- **The ticket** receives the lane's saved state, which lists each commit still owed to Codex and each decision that was settled with no Codex input, only a Claude consult or dispute ruling.

### The rules it enforces

#### Proving an outage

- Codex counts as down only if the probe command fails twice, roughly 30 seconds apart. The reason printed by the second failure is the receipt quoted whenever a stand-in is used.
- The probe can end three ways. If it answers, Codex is up. If it fails to answer (timeout, signed-out account, rate limit, network or service fault), that counts toward an outage. If it cannot run at all, because the tool is absent, not executable or refuses its own arguments, that is a local fault to repair or report and never an outage.
- Likewise a mistake in how the review command was invoked, a slow run, or an exhausted round budget never constitutes an outage. To distinguish a slow review from a dead one, run the probe alongside it.
- Nothing is cached: each round begins with a fresh probe, so a stand-in's tenure ends as soon as Codex responds again.
- The probe requests a fixed reply that the prompt itself never spells out, so an echo of the prompt cannot pass. It terminates a hung run on its own after two minutes by default.

#### The review loop's rules

- A review that finishes without a verdict was cut short. It is not a pass and is re-run on a narrower target.
- Findings are claims. Each is checked against the code before it is acted on and before it is dismissed.
- Every finding has a blocking flag. Only a blocking finding warrants a fix commit with its own review. A non-blocking note waits for the following commit that has real content and gets reviewed together with it; it is never committed alone and never pushed without review. The loop is clean once no blocking finding is open, and the PR body lists any non-blocking notes still open.
- The live acceptance criteria accompany every round: in the commit message for a Codex round, which accepts no prompt, and in the brief for a stand-in round.
- A commit message states the defect, the mechanism, the alternative rejected and what remains unverified, since the reviewer reads what it reviews. No brief may ask a reviewer to play anything down, postpone it or skip it.
- A hook enforces round ceilings so they do not depend on the implementer's memory. A review command and a stand-in dispatch each use one round from the same budget. Defaults are five rounds and forty-five minutes per dispatch, and ten rounds per ticket. Raising any of these is the engineer's decision, with one exception: once a consult has said the design holds, the lane session may add two rounds to the ticket, one time only, using a small command. That command refuses unless the ceiling was reached, the ticket was not extended before, and a non-empty consult answer is named. A reason is then posted on the ticket.

#### The pre-review marker and the push gate

- A hook watching shell calls blocks a push or PR creation unless every commit being sent is the marker's commit or one of its ancestors. For a push it examines the source of each refspec, or the current head when none is given; for a PR creation it examines the head. A new commit invalidates the marker, so the marker is stamped last.
- The hook parses the call instead of matching text. Whatever it cannot follow, it refuses, asking that the push be issued as a command of its own. Examples are a commit preceding the push in one compound command, a history rewrite in front of it, a push sent to the background, a loop, command substitution, a push launched through another command, a subcommand held in quotes or a variable, or a repository that cannot be resolved. A dry run or a branch deletion sends no commits and passes.
- It covers a lane and the main checkout of any repository that has lanes. A switch under the engineer's control extends it to every repository on the machine. If the hook's own parser cannot run, it fails closed for a push or PR in a lane.
- A bypass limited to one call exists for a commit the engineer has personally reviewed. A session uses it only when the engineer says so.

#### The stand-ins while Codex is down

- **Reviews** go to the review agent, with the identical target, brief and repository directory, counting against the same round budget. It is the Claude counterpart of the Codex review: a build script generates its prompt from Codex's own review prompt plus the shared review doctrine the engineer maintains for Codex, and at startup it confirms the doctrine has not changed since the build. It accepts one target (a branch base, a commit, uncommitted changes, or an explicit range for a PR whose head is not checked out) and returns JSON findings with a blocking flag, a priority and an overall verdict. A clean stand-in review is allowed to stamp the marker.
- **Pre-PR checks** run on the Claude agent that carries each check's name; see [pre-PR checks](pre-pr-checks.md#pre-pr-checks).
- **Consults** go to the second-opinion agent, given the same brief. It reads the code, argues against the recommendation first, names the cheapest check that would discriminate, and begins with one of four answers: adopt, adopt with changes, reject, or unsettled. Because it agrees with its own family so readily, its agreement is weak support. A minor decision that is easy to reverse may stand on the proposed check once that check has truly been executed, or on code or requirement text the agent cites. The lane save records it as decided without Codex, and it goes to Codex once Codex answers, if it could still change. A decision that would be hard to undo is never settled that way: it is held until Codex is back, or sent to the coordinator with a note that Codex was unavailable. Nothing sent to the coordinator is held back for Codex.
- **Disputes** go to the referee. Since every party is Claude, rejecting a finding or accepting a consequential one needs evidence aimed at the exact claim: a discriminating check that was executed if one is possible, failing that, an exact walk through the code, a case that breaks the claim, or the text of the requirement itself. Lacking that, the matter stays unsettled and the finding with its severity remains recorded; no important change is made on speculation. A design trade-off is resolved by following how the codebase already behaves; only unresolved intent, authorization or material risk reaches the coordinator.

#### The owed review and the catch-up

- The lane that owes a review is the one that pays it. When the probe passes again, the next round is one Codex review spanning the owed commits and everything after, the commit currently in hand included. Its base is the parent of the oldest owed commit. If it comes back truncated, it is repeated on narrower targets, one commit at a time.
- Findings are fixed, the fix commit gets its usual review, the marker is stamped again, and only then is the owed file deleted.
- A lane does not wind down with this list unreported. It dispatches the implementer for the catch-up ahead of the PR going to a person, or immediately if a person already has it. The dispatch hook has a maintenance kind for this purpose; it verifies that the commit named is the oldest owed one and that all other owed commits descend from it.
- During an outage the status line says Codex is unavailable and a stand-in is reviewing, quoting the probe's error, and the final report lists every commit that only the stand-in reviewed so the PR body can carry them.
- Deleting a merged lane's worktree also deletes its owed file, so cleanup reads the file first and reports any lines: those commits never had a Codex review.

#### The referee and the weight of its verdict

- Rejecting Codex's answer sends the matter to the referee. Its brief holds the question as originally put, Codex's answer quoted exactly, the session's position, its stated reason, and the evidence on both sides. It is read-only.
- The referee examines the code instead of weighing rhetoric. It begins with one of five verdicts: Codex right, session right, both wrong, talking past each other, or unsettled together with the one cheapest check that would settle it. It always states whether the rejection was backed by evidence or driven by motive, and what it could not verify. It halts if either side's account is absent.
- Its verdict is advice and carries no authority. Should it back Codex while the session holds its ground, both positions are sent to the coordinator; nobody keeps asking further reviewers until one agrees with the session. A dispute that is really about scope or intent is passed on as such.

#### The Codex reviewer on a pull request

- A session never posts the triggering comment of its own accord, whether to rerun it, after pushing, or because the check shows red. The request goes to the coordinator and needs an explicit yes each time, and none is spent on a head that is still about to change. A subagent never posts it. A separate standing permission in the lane configuration covers only Codex advisory comments.
- Once that reviewer's allowance is spent, its gate is finished: a red or missing check from it does not by itself block a merge. A PR is mergeable when CI and every other required check is green, a human has reviewed it, and the local review loop has run on every commit, fix commits included. What matters is the text of the check's review, not its colour.

### How it fails

- **A review with no verdict** was cut short, is repeated on a narrower target, and still counts as a round. One that has shown no verdict after twenty minutes is treated as stuck.
- **A refused review** because a round, clock or ticket ceiling is used up: the implementer reports the findings still standing and looks for no other route. The ceilings belong to the engineer to raise.
- **A stale marker** after a new commit puts the push back behind the gate, and the denial message says whether there is no marker or the existing one no longer matches the head.
- **Codex quota almost spent.** A hook warns each session when two percent or less of a window remains, and once more ahead of each Codex call, because a call might now fail midway. It blocks nothing.
- **A local fault**, such as a missing tool or one rejecting its arguments, halts the loop with a report. There is no fallback to a stand-in, since the fault is not an outage.
- **Slow versus dead.** A review that merely runs long is distinguished from an outage by probing beside it, never by waiting for a failure.
- **Cleanup removes the owed list**, which is why the lane save and the PR body carry the commits as well.
- **A stand-in's weakness:** same model family, so a dispute among Claude agents with no executed check ends unsettled instead of quietly favouring the session.
- **A green PR-side check** may simply mean it never ran, so a green light is never treated as a review.

### Hand-off

- The review loop yields a clean verdict and a stamped marker; the loop itself is in [the implementer loop](implementer-loop.md#the-implementer-loop).
- A clean loop leads to [pre-PR checks](pre-pr-checks.md#pre-pr-checks), which run on Codex first and fall back the same way.
- Owed commits go forward to [push, PR and merge](landing-and-releases.md#push-pr-and-merge) as lines in the PR body, and to the lane save described in [lane save and cleanup](session-hygiene.md#lane-save-and-cleanup).
- Unresolved disputes, hard-to-reverse decisions that were waiting on a stand-in, and requests to trigger the PR-side reviewer go to the coordinator; see [decisions and escalation](decisions-and-escalation.md#decisions-and-escalation) and [the coordinator](coordinator.md#the-coordinator).
- The hooks enforcing the push gate and the round ceilings are listed in [enforcement hooks](enforcement-hooks.md#enforcement-hooks).
