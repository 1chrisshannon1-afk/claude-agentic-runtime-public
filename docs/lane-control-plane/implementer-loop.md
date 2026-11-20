# The implementer loop

Inside a lane, only one agent writes code: the implementer. It commits, gets the commit reviewed, fixes what the review finds in one more commit, and repeats until the review is clean.
This page covers that loop, the ledger of acceptance criteria every dispatch must carry, the gates that police it, and the budgets that bound it.

## The implementer loop

```mermaid
flowchart TD
    A["Lane session writes a brief with the AC ledger and kind line"] --> B{"Dispatch gate"}
    B -->|"refused"| A
    B -->|"allowed"| C["Marker comment posted and dispatch recorded"]
    C --> D["Implementer builds and verifies"]
    D --> E["Commit with defect, mechanism and limits stated"]
    E --> F["Review of that commit"]
    F --> G{"Blocking finding"}
    G -->|"yes"| H["One fix commit"]
    H --> F
    G -->|"no"| I["Post the AC ledger and report"]
    I --> J["Lane runs drift review before next dispatch"]
    J --> K{"All criteria met and review clean"}
    K -->|"no"| A
    K -->|"yes"| L["Push and open the pull request"]
```

### What it is for

The loop turns a ticket's criteria into reviewed commits without the session that judges the work also being the session that wrote it. Splitting the roles gives three things: every commit is read by a reviewer before it lands, the writer cannot talk itself out of a finding, and the lane session, which owns the ticket, stays free to plan, brief, check drift and talk to the coordinator.

Two mechanisms keep the loop honest about progress. The **AC ledger** forces every dispatch to say which criteria are met, which are not and which one this run moves. The **dispatch markers and drift reviews** leave a visible history on the ticket and force a conformance check against the ticket's words whenever the loop stops advancing.

### What triggers it

- The lane session dispatches the `implementer` agent through the agent tool, after the criteria review and, for design class, an approved plan.
- Later dispatches: a review's findings that need a fix after a human or reviewer comment, a base sync, a merge conflict, an owed review catch-up, a landing at the review cap, the pull request open itself, or the next unmet criterion.
- A stalled implementer being stopped and its step re-run, or a finished one being re-tasked, counts as a new dispatch. Re-tasking through a message rather than the agent tool is a way around the gate and is not allowed: make it a real dispatch so the gate sees it.

### What it reads and writes

#### The implementer agent

Defined in the agents folder under `~/.claude`, it runs on the strongest model tier at high effort with a large automatic-compaction window, and has file tools, a shell, a sub-agent tool, a to-do tool, web fetch and a message tool. It writes its brief into `<git-dir>/implementer-brief.md` before the first change, so a compaction cannot erase a constraint. It sends one-line status messages to the lane at each round boundary, keeps large command output out of its own context, and waits with a single until-loop rather than polling.

Its working cycle: implement; verify (the suites, the static guards, and a check that each new test goes red when the change is reverted); commit with a message that states the defect, the mechanism, the alternative rejected and any limits not verified; request a review of that commit; read the verdict; report. It names five recurring failure modes to itself: reusing a mechanism without reading what it promises, tests that pass for the wrong reason, treating green as good (a lint run at the wrong tool version passes while CI fails, so gates run at the lockfile's versions), merges that create defects, and deferring the root cause. When it hits a wall it escalates instead of splitting the work.

#### The write gate

`hooks/implementer-gate.sh`, a pre-tool-use hook, lets only the implementer edit, commit, push or open a pull request in a lane. It decodes the tool payload with a helper that understands git invocations, so a command hidden in a shell wrapper is still seen. It blocks the main session and every other agent with an instructional message (exit 2), fails closed if its interpreter is missing, and appends decisions to `<git-dir>/implementer-gate.log`. It governs worktrees under `<repo>/.claude/worktrees/`; an environment switch widens it to every repository, and another switch bypasses it for one call, both the engineer's alone.

#### Reviews

After each commit the implementer first checks whether Codex answers (the `codex-available` probe), then runs the Codex review of that exact commit against the remote base. Details of reviewers, the stand-in reviewer and what counts as an outage are in [reviews, Codex and the stand-ins](reviews-and-codex.md#reviews-codex-and-the-stand-ins). What matters to the loop:

- A blocking finding gets one fix commit that also settles any open non-blocking notes, and that commit alone is re-reviewed. The base-wide form of review is reserved for the first review of a multi-commit change and for the catch-up of owed commits; a merge resolution is reviewed as its own commit.
- Non-blocking findings ride the next substantive commit. When none follows, they are reviewed on their own.
- Once no blocking finding remains the loop counts as clean, and the pull request opens with any leftover non-blocking notes listed in its body.
- A review runs in the background and is polled. One with no verdict after twenty minutes is killed and rerun narrower.
- When Codex is proven down the stand-in `review-agent` reviews instead and is charged the same rounds; each commit it reviewed is appended to `<git-dir>/codex-review-owed` with the time and the probe's error, and one Codex review covers all owed commits once Codex answers (its base is the parent of the oldest owed commit).
- A finding is a claim, not an order. Dismissing one goes to the `consult-referee` agent first, with both positions and the evidence.
- Because a commit review takes no extra prompt, the commit message carries the limits, a cumulative list of what is already addressed, and the live acceptance criteria.

#### The AC ledger

Each implementer dispatch prompt carries a ledger: a heading `## AC ledger — <date>` followed by one line per live criterion, in the form AC number, a status of exactly MET or UNMET, the criterion's own words, and `evidence:` with a receipt. The separators are em dashes. The ledger and its kind line sit in the prompt itself, outside any fenced block, because the gate reads only the prompt.

The set of criteria that counts is assembled in two layers. The base layer is the first-level bullets under the intake block's acceptance criteria heading, numbered from one, with any indented continuation folded into its bullet. On top of that, every `**AC<n>:**` line in the newest valid criteria review replaces or adds the criterion of that number, where valid means the review's fingerprint still matches the live description. A ticket with no intake criteria draws all of them from the review. The ledger holds one entry for each criterion: none dropped, none invented, none abbreviated, ignoring whitespace, emphasis marks and closing punctuation. A MET entry must point to an actual receipt. The wording used as a stand-in for UNMET (`none yet`, `n/a`, a lone dash, or nothing) is rejected next to a MET.

The implementer posts the same ledger as a comment before every push, before opening a pull request and before every report, and puts the comment's URL in its report. MET is claimed only with a receipt for what the criterion actually says, and anything resting on a UAT run stays UNMET until that run has happened.

#### The kind line

Exactly one line says what the dispatch is for.

- **Advances** names the criteria this dispatch moves; each must be marked UNMET in the ledger. When the newest ledger on the ticket shows a criterion as MET and the brief now lists it as UNMET, an extra `**Reopened:**` line must give the criterion and why.
- **Safety-floor finding** cites a comment on the ticket, posted after the last dispatch, that quotes a reviewer's finding and gives a source line, which is either a review log's path on disk or the web address of a review or comment on this lane's pull request. The gate confirms only that the source is real, not that it contains the quoted text.
- **Maintenance** names a single limited chore that some established procedure demands. Every kind licenses just its own chore and advances no criterion, so such a brief can show MET only where the newest ledger already did.

| Maintenance kind | What the gate checks before allowing it |
|---|---|
| Base sync | The cited commit is the tip of the lane's recorded base and is not yet merged in |
| Conflict | As base sync, and merging it really would conflict |
| Owed review | The cited commit is the oldest in the owed list (or the pull request body's owed lines), all owed commits are on the branch, and one is an ancestor of all others |
| Requested change | A change-requesting review, or a comment from someone other than the lane's own login that is not a bot's, on this lane's open pull request, newer than the last dispatch and not cited before |
| Cap landing | A cap-ruling comment on the ticket, described below |
| Pull request open | The head is pushed, every criterion in the latest ledger is MET, the newest drift review is aligned and newer than both the last marker and that ledger, and no pull request is open yet |

A maintenance brief is not hand-written. A generator mode of the dispatch hook prints the whole brief, ledger included, from the ticket's own criteria and the latest ledger's statuses (an extra option notes a running reproducer). Any addition or alteration to that text, whether inside an evidence field or as a reopened line, is refused. The implementer discovers the lane's particulars from its own instructions and from the worktree.

#### Dispatch markers and the record

`hooks/dispatch-drift-gate.py`, a pre-tool-use hook on the agent tool with a shared ledger library, acts only on implementer dispatches in a lane worktree of a registered repo. When it allows a dispatch it first posts a `## Dispatch — <n>` comment carrying a fenced record (number, kind and reference, criteria advanced, criteria marked MET) and adds a row to `<git-common-dir>/lane-dispatches/<ID>.tsv` holding the marker's comment id, the reference it cited, and, when the dispatch is a cap landing, the id of the relayed message it spent. The checks that allow only one use read this record, so rewriting or removing a marker releases nothing; if a marker recorded there has vanished from the ticket, the next dispatch is refused with its name.

Once the marker is up, the hook fetches the ticket a second time and repeats every ticket check, this time looking only at comments by the lane's login that were created earlier than the marker. A failed repeat, or a second fetch that does not show the marker, means refusal with nothing recorded; the marker then lingers as an orphan that the record disregards. Comments from anyone but the lane's own GitHub account are ignored, and an unreadable login makes the hook refuse. Ordering follows the server's creation timestamp and then the comment id within the same second, never the position in a list. A comment stamped in the very second of the marker is treated as neither earlier nor later and has to be posted afresh. All the outside calls (tracker, login, pull request lookup, marker post, transcript, remote head) share a fifteen-second allowance with a limit on each, and an overrun is a refusal.

#### Drift reviews

The `drift-guardian` agent checks work against the ticket's own words. It runs on Codex first through `codex-agent`, and falls back to the Claude agent of the same name on Codex down (exit 3), a stall (exit 4: nothing written for twelve minutes), or a no-report failure (exit 1, once retried). Exit 2 is a local problem, reported, with the Claude agent run so the check is never skipped. The brief carries the live criteria verbatim and the URL of the latest ledger. Its report is posted verbatim as `## Drift review — <date>`. Run points:

1. at the instant a scope decision shrinks the request, for example an enforcement turned advisory, a criterion postponed, or a rule limited to fewer cases;
2. once before any pull request opens, together with the `deep-soundness-reviewer` whenever the branch involves authentication or authorization, secrets, sessions, processes or concurrency, tenant separation or data leaving the system, untrusted input, or dependencies; the two go out in one message because neither reads the other;
3. ahead of a ticket's second dispatch;
4. after two successive dispatches of any kind that each left every criterion UNMET (a maintenance run never moves one, so two in a row reach this).

At points 3 and 4 the gate refuses the next dispatch until a drift review of any verdict is posted after the dispatch in question; a halted report with no verdict does not count. While the stall continues, each later dispatch needs one posted after its immediate predecessor.

#### Round budgets in the machinery

- `hooks/implementer-rounds-gate.sh` charges each Codex review run and each stand-in review dispatch as a round. The per-dispatch budget is five rounds, the sixth refused, and a forty-five-minute clock from the first review; a long idle gap of ninety minutes resets the run. Run state is under `~/.claude/state/implementer-rounds/<hash>`, decisions go to `<git-dir>/implementer-rounds.log` (block on rounds, block on clock, block on ticket cap, allow, bypass).
- A per-ticket ledger, `<git-dir>/implementer-ticket-rounds.tsv`, records round and extend lines. Its cap of ten never resets across dispatches.
- `lane-rounds-extend`, run by the lane session and never the implementer, adds two rounds once per ticket, only at the cap, and only given a Codex consult file saying the design holds and a reason. Otherwise it refuses (exit 1).
- The knobs for these (rounds, minutes, idle, ticket cap) are environment settings the engineer alone changes.

#### The push form

The implementer starts every push in the background, with the output piped through a tee to a log outside the worktree and pipefail set, then reads the background task's output. This overrides any brief that names a plain redirect, which would hide the pre-push gate's wait line (the gate can queue a push behind other lanes and prints that line on stderr). The pre-push gate itself is the pre-review marker: `<git-dir>/codex-pre-review-ok` holds the reviewed commit, `hooks/codex-pre-review-gate.sh` blocks a push or a pull request open unless every commit sent is that commit or in its history, and the marker is stamped in a shell call of its own, separate from the push (details in [push, PR and merge](landing-and-releases.md#push-pr-and-merge)).

### The rules it enforces

- Only the implementer changes the tree. Everything else in a lane is read, review, plan, report.
- Every commit is reviewed before the next piece of work, and every fix commit is reviewed too.
- A dispatch with no ledger, no kind line, more than one kind line, or a mismatch with the authoritative criteria is refused. An Advances line naming a criterion not marked UNMET is refused, as is a MET entry flipped to UNMET without a reopened line.
- After any recorded dispatch, the next one is refused until the ticket carries a fresh ledger comment posted after that dispatch's marker and valid against the live criteria, every MET with its receipt. If the implementer's run stopped short, the lane posts the ledger itself.
- The second dispatch needs a drift review first; so does one that follows two dispatches that moved nothing.
- The pull request opens only when every criterion is MET, or at a cap or a time limit described below.
- A design change that surfaces in the loop returns to the plan stage and is not patched in a fix commit (see [size class and the plan stage](tickets-and-plans.md#size-class-and-the-plan-stage)).

#### The review cap, in policy

- A lane gets six review rounds before its pull request opens, and two after. The pull request opens at the first of three points: a review comes back without a blocker while every criterion, read in the ticket's wording, is satisfied; the lane has been running for a day; or the round cap is reached. Opening at either of the last two means listing every criterion still not satisfied as UNMET in the pull request body. Such a criterion is never recast as a known limit, and closing it becomes follow-up work. A lane that has used six rounds, or a day, without opening its pull request drops all hardening and spends what it has left on the criteria and on blockers.
- At the cap the lane never extends itself. It sends the coordinator the facts; the ruling is posted on the ticket as `## Cap ruling — <date>` with the coordinator's message quoted verbatim and a line `**Relay msg-id:** <id>`. A cap-landing dispatch is allowed only if that id is a message in this session's own transcript from a live coordinator, the quote matches it word for word and names this ticket, and neither an earlier ruling nor an earlier recorded dispatch used it: one ruling, one landing. A resumed session (new transcript) or a coordinator that has stopped makes a genuine ruling unusable until it is re-sent.
- **Work it or file it.** Beyond the cap the coordinator grants rounds one at a time, and only for three kinds of finding: one that keeps an acceptance criterion from being met; one that would keep the feature from being usable every day, such as a crash, a stuck flow, or incorrect data on screen or in storage; and one that breaches the safety floor, such as an incorrect write into an outside system, exposure of patient data or of another tenant's data, a payment gone wrong, or entry without authentication. All other findings become follow-up tickets through intake. That covers prose and naming, logging, uncommon edge cases, extra hardening when the floor is already intact, internal measurements and harness gaps. When a reviewer blocks on a kind of finding that is filed, that is a disagreement, and the lane takes it to the coordinator, quoting the reviewer.
- Landing a pull request with an unreviewed commit is allowed only through the coordinator's granted review.

#### The bounded fresh run

A lane starts a single fresh run on its own authority in two situations, each only after a Codex consult has judged whether the design is sound: the implementer stopped because it ran out of time or rounds while commits were unreviewed or findings were still open, or the loop is no longer closing in, with every fix uncovering another hole in the same piece of design or the same kind of finding coming back.

- The fresh run puts every open item into a single fix commit, adding regression tests, or tests that crash the process at each step, wherever the design changed. That commit gets one Codex review and one from the reviewer of record, and the run may take two further rounds at most, more only while a genuine blocker is still standing.
- Should the consult point to a design that could never contain this class of bug, rebuild on the design it names. Should the existing design hold, fix just what the consult lists, a defect that predates the brief included, and tone down any claim that outruns what the design provides.
- If a finding is contested or comes back unchanged, if a fix has produced a further fix twice over, or if a blocker of the same family turns up after the fresh run, the question goes to a Codex consult, and to the referee when the lane does not accept the consult's answer.
- Each lane may have one fresh run or one redesign before its pull request; a second needs the coordinator. Going back to the plan stage from partway through the loop uses up that one.
- Not for findings spread across unrelated areas, a rebuild that changes shared code without its callers' review, or anything touching user data, money or a deployment.

### How it fails

- **Gate refusals** name what is missing (ledger, kind line, drift review, marker). The fix is to supply it, not to switch the gate off; the off switch is the operator's alone and goes through the coordinator.
- **A tracker or GitHub outage** leaves the dispatch gate refusing after a single retry; the lane forwards the refusal text to the coordinator as evidence.
- **Faking.** One session that authors the comments and also the brief, all under the lane's own login, is able to forge a ledger, drift review or finding. The hook protects against honest mistakes, with review as the check on forged results, and any forgery leaves a lie on the ticket. The pull-request-open check reads a drift report's shape, not its meaning, so a report that holds an unquoted well-formed aligned verdict beside a contradicting line can pass; such a report contradicts its own contract and review catches it. A report quoting an earlier verdict without quote marks, or arriving entirely within a quotation, is refused; it is posted again with earlier verdicts in quotes.
- **Phantom dispatches.** If the gate allowed a dispatch but the tool call then failed, it is still counted, which tilts toward demanding a drift review earlier.
- **Slow or stalled reviews.** Reviews past twenty minutes are rerun narrower; a round or clock limit stops the run and triggers the bounded fresh run decision.
- **A stale implementer** is stopped by the session that dispatched it and its step re-run with its own ledger; a run whose final call might have written to an outside system is halted and flagged for a manual check, never repeated.
- **Hung push.** A push whose wait line was hidden looks stuck; the background tee form exists so the line is visible.
- **No enforcement of the six and two.** The six-before and two-after caps are policy held by the lane and coordinator; the mechanical backstops are the per-dispatch and per-ticket budgets above. The session-start text states the six and two, but no hook counts them literally.

### Hand-off

- The reviewers, the stand-ins and the consult rules are in [reviews, Codex and the stand-ins](reviews-and-codex.md#reviews-codex-and-the-stand-ins).
- Once every criterion is met and the loop is clean, the pre-pull-request checks run: see [pre-PR checks](pre-pr-checks.md#pre-pr-checks).
- The push, pull request and merge, and the pre-review marker, are in [push, PR and merge](landing-and-releases.md#push-pr-and-merge).
- Cap rulings, referee disputes and anything the lane cannot settle go to [decisions and escalation](decisions-and-escalation.md#decisions-and-escalation) and [the coordinator](coordinator.md#the-coordinator).
- The gates here are catalogued in [enforcement hooks](enforcement-hooks.md#enforcement-hooks).
