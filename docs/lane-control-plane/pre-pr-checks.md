# Pre-PR checks

Ahead of a lane's pull request, two read-only reviewers weigh the finished work against what the ticket demanded. This page covers the conformance reviewer, the safety reviewer, and the way both start on Codex and move to Claude when Codex is unavailable.

## Pre-PR checks

```mermaid
flowchart TD
    A["Review loop clean, work believed complete"] --> B["Lane writes a brief with the live criteria pasted in"]
    B --> C["Guardian runs on Codex, read-only"]
    B --> D{"Does the branch touch a soundness axis?"}
    D -->|"yes"| E["Soundness reviewer runs on Codex at the same time"]
    D -->|"no"| F["Lane notes that no axis was touched"]
    C -->|"no report"| G["Same agent runs on Claude with the same brief"]
    E -->|"no report"| G
    C -->|"report"| H["Lane posts the drift review on the ticket"]
    G --> H
    H --> I{"Verdict"}
    I -->|"aligned"| J["Dispatch that opens the PR is allowed"]
    I -->|"drift found or blocked"| K["Fix, or escalate, then run again"]
```

### What it is for

An ordinary correctness review asks if the code carries out what it currently means to do. It has no way to notice that the meaning itself has shrunk. Mid-work scope calls, such as turning an enforcement into advice, postponing a criterion, cutting a behaviour down to a log line, or covering only part of the cases a rule was written for, tend to look reasonable when made and vanish from view afterwards. Because the correctness reviewer reads the repository's own documents, including a spec revised during the narrowing, it endorses the reduced intent and reports clean.

The **drift guardian** closes that gap. It compares the work with the ticket's acceptance criteria as they stand and asks, for every criterion, whether what was built honours the criterion's main verb. A criterion whose verb is prevent, enforce or reject cannot be honoured by merely noticing a problem and logging it.

The **deep soundness reviewer** answers a separate question: is the change safe on the dimensions that no other check follows through completely? It reads adversarially, works out a concrete failure for each finding, and tests whatever the ticket or design asserts about the code's safety.

### What triggers it

#### The guardian's run points

There are four moments.

1. **A scope decision that cuts back what was requested.** Run it when the decision is made, not afterwards.
2. **Ahead of any PR**, one time. The brief includes the link to the most recent acceptance-criteria ledger comment, one posted after the final implementer dispatch. If no such comment exists, the lane posts the ledger first, so a ledger from the latest run is on the ticket when the PR opens.
3. **Ahead of a ticket's second implementer dispatch.**
4. **After two fruitless dispatches.** Each of the two most recent implementer dispatches, whatever their type, ended without any criterion shifting from unmet to met in the following ledger. Maintenance dispatches cannot shift one, so a pair of them lands here. For as long as the stall lasts, each dispatch past the second needs a review dated after the one just before it, which means a review per dispatch.

A neighbouring use comes earlier, when a ticket is filed. A design-class ticket's drafted block is checked by the guardian run directly as the Claude agent, skipping the Codex wrapper, against the filing request. That belongs to [tickets and plans](tickets-and-plans.md#the-ticket-as-the-source-of-truth).

#### The soundness reviewer's trigger

It runs only at the second moment, next to the guardian, and only if the branch affects at least one of its dimensions: login and permission logic, secrets and the life of delegated capabilities, sessions, processes and parallelism, separation between tenants or outbound data flow, input from outside the trust boundary, and dependencies. If none apply, the lane states that in a single line and sends the guardian by itself. If in doubt, the reviewer runs.

### What it reads and writes

- **The live ticket**, accessed through read-only subcommands of the tracker wrapper: the acceptance criteria in the description, any criteria review comments that amend them, and the comments recording scope decisions. The lane pastes the criteria into the brief unchanged, taken from the live ticket rather than from memory, a plan, or a PR description the lane wrote. The reviewer's sandbox may not reach the tracker, so the pasted text is what it can always count on.
- **The brief file**, written by the lane somewhere outside the repository and passed to the wrapper.
- **The repository**, read-only: the diff against the lane's base ref (taken from the branch's recorded `lane-base` setting with its remote name kept, never from a tracking branch, which would show an empty diff on a pushed branch), the ticket's governing documents, the PR title and body, the branch name, and the repository's rule files.
- **`~/.claude/state/codex-agent/`** gets each Codex run's complete log and final report, named by timestamp, agent and process id, along with a `reuse` folder. Each entry there is named by a hash covering everything the review looked at and holds the path of the report it produced.
- **The ticket again.** The lane posts the guardian's report word for word as a comment headed as a drift review with the date, under its own login. A soundness report is relayed separately.
- **`<git-common-dir>/lane-dispatches/<ID>.tsv`** is the dispatch hook's own record. It gives "after the last dispatch" a meaning, since each dispatch leaves a marker comment on the ticket and a line in this file.

### The rules it enforces

#### The guardian

- **It must be given stated intent.** Its yardstick is whatever the ticket or PR names, sought in this order: what the caller pointed to, then the ticket (PR title first, then the reference line in the PR body, then the branch name and commit trailers), then documents the ticket links, then repository convention, and last the repository's rule files. Rule files always apply but never serve as the yardstick for drift. A plan, or a ticket description that is clearly written, is a complete governing document; what matters is substance, meaning a goal, a scope and a way of knowing the work is finished, not the format.
- **It does not settle for repo documents when a ticket exists.** If a ticket key is present, the ticket cannot be fetched, and the caller did not paste the criteria, it halts and names the key and the failing tool. A PR with no ticket reference anywhere counts as a finding on its own.
- **It builds a rule inventory before judging.** It gathers numbered requirements, scope fences, approved patterns, rejected alternatives, phasing and unresolved decisions, then tests eleven dimensions: scope fidelity, reuse against rebuild, boundary integrity, security non-negotiables, isolation claims, phasing, assumed answers to open decisions, coverage of acceptance criteria, contract and vocabulary drift, release lanes, and narrowing made during implementation.
- **It sorts each finding** as a blocker (breaks a stated hard requirement or safety rule), drift (leaves documented intent without breaking a hard rule), or watch (ambiguous or tied to an open decision). The author's own explanation never closes a drift finding, and each finding names the approved alternative.
- **It is read-only.** It detects and never repairs; code that is faulty but within the spec belongs to the correctness review.

#### The drift review comment and its verdicts

- A report finishes with one of three verdicts: aligned, drift found, or blocked. Its sections are blockers, traceability, drift, watch items, items found aligned, and what it could not cover. The aligned and not-covered sections are always present, so the author sees what was examined as well as what failed.
- A report lacking a verdict, because the guardian stopped for want of a governing document, is called halted.
- The lane posts the report to the ticket without edits. At run points 3 and 4, the dispatch hook withholds the next implementer dispatch until a drift review dated after the previous dispatch is on the ticket. Any verdict lifts the block, a blocked one included, since the next dispatch is the answer to it. A halted report does not.
- For the dispatch that opens the PR, the hook inspects the newest drift review under the lane's login. It must be dated after the final dispatch marker and after the latest ledger, and it must read as aligned. The hook judges the report by form: it looks at the unquoted lines, requires one well-formed aligned verdict line, and refuses if any other unquoted line says drift found or blocked. A report that repeats an earlier verdict without quoting it, or that sits entirely within a quotation, gets refused and must be posted again with the older verdict quoted.
- The hook protects against honest slips, not against a lane inventing comments under its own login. Review is the control for that, and every invented comment is a falsehood left on the ticket.
- How a finding is then divided into fix-now and file-for-later is covered in [decisions and escalation](decisions-and-escalation.md#decisions-and-escalation).

#### The deep soundness reviewer

- **It needs a resolvable scope and a stated intent.** Without both it halts, because it checks claims against a declared design. The diff base is again the lane's recorded base, never the branch's own upstream.
- **It covers seven dimensions:** correctness of the authorization model beyond mere scoping; the lifetime of secrets and capabilities and the reach of a leak; the life cycle of processes, resources and sessions together with races; trust boundaries for untrusted content; integrity of artifacts and updates; isolation of tenants and deployments plus data egress; and risks from dependencies, the supply chain and runtime compatibility.
- **It starts from a threat model.** It follows real code, gives file and line for every claim (the claims that something is safe included), and builds a concrete failure scenario for each finding. It never alters state in order to test.
- **Severity reflects whether the change would block the PR:** blocker, high, medium or low, and the verdict is approve, request changes or blocked. Severity describes the change as it would merge, not the finished feature. The report has a coverage ledger across all dimensions and a short list of what was verified safe, with evidence. A clean report asserts that particular things were examined and found sound, so the lane reads the evidence.
- **It runs beside the guardian, issued together, never in sequence.** Both are read-only, neither sees the other's output, and the rule that makes a lane wait for its implementer does not govern them. The lane reports the two results separately.

#### Codex first, Claude second

- The wrapper receives an agent name (the guardian, the soundness reviewer, or the reader agent used for long reading) and the brief file. It runs from the lane's worktree, in the background. It passes the agent's own instructions plus the brief to a Codex run that is read-only at high reasoning effort, and prints only the final report. Since Codex does the reading, the Claude account spends nothing.
- It chooses by probing Codex first, using the same pair of probes thirty seconds apart as the review loop, and it ends a run itself when Codex has produced no output for twelve minutes. An environment setting can change that stall limit.
- **Exit codes:**
  - 0: a report was printed;
  - 1: Codex passed the probe but the run left no report, and the log gives the cause;
  - 2: a local fault, such as an unknown agent, a missing or empty brief, or the Codex tool absent or refusing its arguments; never an outage;
  - 3: Codex is down, established by two failed probes, found before launch, or after a run that yielded no output;
  - 4: the run stalled.
- **No exit code allows the check to be skipped.** On 3 or 4, on 2 (the lane reports the fault in a line), and on 1 once a retry has failed, the lane dispatches the same-named Claude agent, handing it an identical brief, and says which engine produced the report.
- **Unchanged input is never reviewed twice.** For the guardian and the soundness reviewer, the wrapper computes a hash from the agent's instructions, the brief, the starting folder, the worktree head, and any uncommitted or untracked work. When everything matches a prior report that still exists, it reprints that report, says so along with its date, and skips Codex. A new commit, an edit or a changed brief triggers a fresh review, and an environment setting forces one. The reader agent is never reused, and outside a repository nothing is.

### How it fails

- **A halted guardian** means the lane gave no governing document or the ticket could not be fetched. The remedy is to paste the criteria unchanged or supply the plan, not to carry on.
- **The wrapper exits non-zero.** Each code has a defined route above, and every route ends at the Claude agent.
- **The soundness reviewer halts** if its scope is empty (frequently a wrong base) or no stated design exists. A correctness-focused pre-review is the better tool in that case.
- **The hook refuses a dispatch.** It names what is absent: no ledger, a ledger that disagrees with the live criteria, no drift review after the second dispatch, a stalled pair without a review, or a failing open-PR check at the head. A tracker outage or a slow remote makes the hook refuse rather than allow, and the lane forwards the refusal to the coordinator as its receipt.
- **A report that contradicts itself,** for instance an aligned line next to a drift result, can get past the shape check because it reads form, not meaning. Review is the control.
- **Stale reuse** cannot occur silently, since any change to the inputs changes the hash; a reused report is still labelled as reused, and the lane says so when relaying it.
- **Neither reviewer stands in for the other,** and neither replaces the per-commit correctness reviews. See [reviews and Codex](reviews-and-codex.md#reviews-codex-and-the-stand-ins).

### Hand-off

- Two clean reports, with an aligned drift review posted after the last ledger, let the PR-opening dispatch proceed; the implementer then checks the pushed head, posts the ledger and creates the PR. See [push, PR and merge](landing-and-releases.md#push-pr-and-merge).
- Before the PR reaches a human, the local UAT recipe is posted and run; see [UAT and the lane browser](uat-and-browser.md#uat-and-the-lane-browser).
- Blockers return to [the implementer loop](implementer-loop.md#the-implementer-loop) as the next brief; a finding the lane contests goes to the referee, as described in [reviews and Codex](reviews-and-codex.md#reviews-codex-and-the-stand-ins).
- The hook behind the posting rules is covered in [enforcement hooks](enforcement-hooks.md#enforcement-hooks).
