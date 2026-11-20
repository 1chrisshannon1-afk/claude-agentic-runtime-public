# Tickets and plans

A lane begins with a ticket and finishes when what the ticket asks for has been shown to work, so this page covers how a ticket is judged, sized and planned before anyone writes code.
It has two parts: the ticket as the source of truth, and the size class with its plan stage.

## The ticket as the source of truth

```mermaid
flowchart TD
    A["Ticket filed with an intake research block"] --> B["Lane session reads the live ticket"]
    B --> C["Criteria review comment posted with a description fingerprint"]
    C --> D{"Has the description changed since the review"}
    D -->|"yes"| C
    D -->|"no"| E["Acceptance criteria and UAT steps stand"]
    E --> F["AC ledger seeded from the criteria"]
    E --> G["Local UAT recipe written and run from scratch"]
    F --> H["Implementer dispatches measured against the ledger"]
    G --> I["Recipe posted on the ticket before human review"]
    H --> I
    I --> J["Post-merge UAT on the dev deployment where one exists"]
```

### What it is for

The ticket, a tracker issue that the lane reads and writes only through the `lane-ticket` command, decides whether the work is finished. A lane goes by the words currently on it, and never by memory, by a plan it drafted itself, or by a pull request description. Two separate questions are asked about each ticket:

- **Acceptance criteria** describe the engineer's milestone, reached before any pull request exists. Each must be demonstrable on a local development stack, and the same demonstration must be repeatable on the repo's shared dev deployment after the merge when the repo has one. A criterion may not hinge on a deploy, a merge or a second person acting.
- **The UAT protocol** is what an end user would do to confirm the result. It lists only user-visible steps, should take roughly a quarter of an hour in total, and is mostly runnable on local dev so the author can rehearse it first.

Mixing the two up makes a ticket malformed; fixing that belongs to the start of the lane and is never worked around.

### What triggers it

- Filing a new work issue for a registered repo, which needs the intake research block described below.
- Starting a lane. Step 1 of the `/lane-start` command reads and judges the ticket. The opening prompt `new-lane` supplies lets a session skip the judging only when the newest criteria review closes with a fingerprint that still equals the live description's.
- Every session start inside a lane. The `lane-context.sh` hook repeats that reminder, so a lane opened by `new-lane`, `/lane-start` or `/lane-resume` converges on the same check.
- Any edit to the ticket description.

A ticket that yields no code change (an epic, a gate, a decision record) is not judged this way; its session runs in no-lane mode, read-only in the main checkout.

### What it reads and writes

- **The issue and its comments**, via `lane-ticket view`, `lane-ticket comments` and `lane-ticket comment`. A write posts a fresh comment and prints a receipt after reading it back. The command's exit codes: 0 success; 2 bad usage; 3 not configured (also the refusal when a proof video is still owed on an accepted or released move); 4 not applicable, such as a repo with no project board; 5 the lane event is not used by this repo; 6 a GitHub error; 7 an identity problem (unknown key, missing issue, or a number that turns out to be a pull request); 9 an incomplete search.
- **The repo registry file** `~/.claude/lanes/repos/<KEY>.json`, read with the `lane-config` command. The fields used here are the UAT tier list and the dev deployment. The tier `local` always exists; `dev` exists only if a dev deployment is set. If the deployment is marked not applicable, only `local` steps count. If it is absent, the review says so in a fixed "not configured" line and counts no `dev` step as runnable.
- **The criteria review**, a comment titled `## Criteria review — <date>`. It holds a finding on the acceptance criteria, a finding on the UAT protocol with a count of steps per tier, a part titled "proposed to the engineer, not changed" for anything that would shrink scope, and a closing line that records the description fingerprint.
  - The fingerprint is the first twelve hex digits of a SHA-256 taken over the issue body once every whitespace character is deleted. A helper in `~/.claude/lib/lane_shared.py` produces it from the JSON that `lane-ticket view` emits, so every caller hashes identically. The issue's last-updated time cannot stand in, since comments and labels bump it while the description is untouched.
  - Each criterion that was rewritten or added appears as a line starting `**AC<n>:**` with its complete text. The ledger reads these lines, so a mere summary of a change would be wrong there.
  - Only the newest review whose fingerprint equals the live description's has any effect. Anything under the "proposed" part never takes effect.
- **The local UAT recipe**, posted as a comment on the ticket and nowhere else (not the pull request, the repo or a chat).
- **The intake research block**, which lives in the issue description.

#### The criteria rubric

A criterion passes when it satisfies all six tests.

1. The engineer can demonstrate it before the pull request is opened, with no merge, deploy or outside team involved.
2. It can be shown on local dev and shown again on the dev deployment once merged.
3. It states an outcome that can be observed, not an activity performed. "Adds validation" is an activity; "a request with a bad value is refused with a named status and no row is written" is an outcome.
4. The verb sets the standard. Words such as prevent, enforce, reject and block are never satisfied by merely detecting, reporting, warning or tagging.
5. A person who did not write the code could verify it using a command, a response, a stored row, a log line or something visible on screen.
6. It carries exactly one requirement, with no second one folded into a clause.

A criterion that fails is rewritten so it passes, becoming sharper and more provable. A rewrite can tidy and can supply what was missing, but it can never lower the bar. Where the only honest repair would be to ask for less, the matter is a scope change: it reaches the engineer as a proposal, and the original bar remains until they answer.

#### The UAT protocol rubric

A UAT step passes when a user could carry it out in a user's terms, it is labelled with where it runs, it needs no fixture built by hand, it names a concrete expected result, and the whole protocol fits in roughly fifteen minutes. A step that first requires seeded data or a script is really a test, and its place is among the acceptance criteria.

Each step takes the label of the earliest environment where it can run, and a run in one environment covers every step labelled at that level or earlier.

| Environment | Steps it covers | Who runs it | When |
|---|---|---|---|
| Local dev | local only | the author | ahead of the pull request |
| The dev deployment | local and dev | any reviewer | once the merge has deployed there |
| A named production target | local, dev and that target | whoever confirms the release | only after that production deploy |

- `local` is the default and should carry most steps.
- `dev` needs a brief stated reason, such as a genuine sign-in only the shared stack offers, an integration connected solely there, or data held only there. A packaged build cut from the base branch also belongs here.
- A production-target step is very rare and needs two justifications: what ties the check to that particular deployment, and what stops its data being brought into dev instead. Any step that can move earlier does.
- Moving a label toward `local` tightens the protocol and needs no sign-off. Creating a fixture so that a step may drop to `dev` is lane work, but it writes into a shared deployment, so the coordinator must agree both to creating and to tearing it down, and the fixture carries the ticket id in its name.

A ticket with no user-facing surface may be declared **not applicable** in one line with the reason. That claim has to pass three checks. Nothing that a user views, reads, sits through or downloads may differ, including copy, sequence, speed and error messages. No user may be able to reach the changed path, even indirectly. And neither the content nor the arrival time of any output may differ. If only part of the change is visible to users, the protocol covers that part and the criteria prove the remainder. One malformed case stays out of the "not applicable" label: a step that asks a user to confirm something only an engineer could see. That check moves to the criteria.

#### The local UAT recipe

Before a pull request reaches a human reviewer, the author posts a recipe for the `local` steps and has executed it from scratch, because an unexecuted recipe proves nothing. The recipe must:

- work in a checkout of its own, taken at the pull request's exact head, never in the reviewer's main checkout or a locally altered commit. The `lane-stack recipe-clone` subcommand makes a fresh clone outside every worktree, plus private copies of whichever env files the repo's link list names, and the same subcommand removes it afterwards;
- use an isolated, throwaway data deployment that it creates, never a local one shared with other branches and never a fresh shared cloud deployment made for the ticket; a checksum of the reviewer's own config is taken at both ends and has to match;
- sign in the reviewer as themselves and set up nothing beyond that;
- construct every fixture the steps depend on, through genuine runs where the steps need history, leaving the reviewer only the short user check;
- launch the stack without opening anything: a frontend dev server gets the environment variable that suppresses opening a browser tab, never the Vite option that would open a path with that literal name;
- tear down with read-backs: processes stopped, data gone, private config restored, clone deleted.

If the repo's local-stack field is absent, the recipe says so and supplies its own start and stop commands, tested the same way.

#### The intake research block

Each new work issue for a registered repo holds a block in its description that opens with a line beginning `## Intake research — <date>` (an em dash). It records the investigation a lane would otherwise redo. Its parts: the root cause (the code producing the defect, or the seam where a feature attaches, with line references, or else the command run and its result); scope, divided into inclusions and exclusions; the mechanisms touched, each with the place its contract is written and a statement of whether anything new is required; dependencies, meaning tickets that must land first and lanes working in the same files; the size class line; the acceptance criteria; the UAT protocol with its tier counts; and an intake review line.

How the block is read, by the shared parser in `lane_shared.py` that `lane-ticket create` calls:

- The text is first cleaned of platform line endings and fenced code, so a block displayed in a fence is invisible to it.
- The block spans from its heading to the next top-level or second-level heading, and if there are several, the final one is used.
- A part is introduced by a bold label opening a line, bulleted or plain and in any capitalisation, running until the next recognised label. A label followed by nothing counts as absent.
- The block's size class must be valid, and the class is then taken from the whole description by the same parser `lane-state` uses, so intake and the board cannot disagree. Only design or small is accepted, since a nit is fixed on the spot and never filed.
- A design block additionally needs the intake review line, naming the reviewer and saying whether the root cause was confirmed or corrected and whether anything was found missing.

Ahead of creation, a reviewer other than the drafter reads the block. For a small ticket the `reader` agent may approve the fields for shape. For a design ticket the `drift-guardian` agent is dispatched directly as the Claude agent, bypassing the Codex wrapper, given the filing request and the drafted block as its governing text; it answers two questions with receipts: whether the root cause is right, and whether any mechanism, dependency or criterion is missing. Creation waits for yes to both, or for corrections to be applied.

An issue labelled exactly as an operator question is exempt, since it asks something rather than requesting work, and goes through the repository's own operator-ask path.

### The rules it enforces

- Go by the live ticket text, re-read at the moment it is used. The verb in a criterion is part of the requirement.
- A rewrite never lowers the bar. Anything that would narrow scope or restate another person's requirement is a proposal. An unmet requirement is never relabelled a known limit.
- The criteria review is a comment, not an edit to the description. Changing the description needs the coordinator's approval, since its author may be someone whose intent must stand.
- `lane-ticket create` refuses work lacking a complete intake block: it exits 2, writes nothing and prints a single line naming what is absent. A dry-run option runs the same checks without writing.
- For a registered lane repo, the `issue_intake_brake.sh` hook holds the other creating commands it can parse: the GitHub CLI's create and transfer, creates through the API or curl, the GraphQL create and transfer mutations, and the repo's own issue script.
- A step that would be `dev` in a repo with no dev deployment is moved to `local` (the recipe builds its fixture) or becomes a production-target step with its two reasons.

### How it fails

- **Malformed ticket.** Criteria phrased as activities, or a UAT needing fixtures, are corrected in the review comment. A ticket with no parseable criteria whatsoever (an older one lacking an intake list and any `**AC<n>:**` lines) later causes the dispatch hook to refuse an implementer dispatch; the remedy is a review that carries full criterion lines.
- **Stale review.** An edited description stops matching the earlier fingerprint, so judging starts over.
- **Blind spots of the intake guard.** It cannot see an issue created from inside a script file, from an interpreter given its program on the command line, through an alias or a shell function, through a command whose name is held in a variable, from input piped into a shell, a tool outside the shell such as an MCP server or the web interface, or an unregistered repository. It checks the shape of the block, not whether the root cause is correct, and the intake review line is self-reported, so skipping the review makes a false statement on record rather than being impossible.
- **Tracker trouble.** A tracker or GitHub error surfaces as exit 6, an unknown key or issue as exit 7. The lane reports the output and does not treat the step as complete.

### Hand-off

- The judged criteria seed the AC ledger carried in each implementer dispatch (see [the implementer loop](implementer-loop.md#the-implementer-loop)).
- The size class decides whether a plan comes next (see [size class and the plan stage](tickets-and-plans.md#size-class-and-the-plan-stage)).
- The `local` steps and the recipe continue in [UAT and the lane browser](uat-and-browser.md#uat-and-the-lane-browser).
- Proposals that would shrink scope go to the coordinator (see [decisions and escalation](decisions-and-escalation.md#decisions-and-escalation)).

## Size class and the plan stage

```mermaid
flowchart TD
    A["Lane start reads the latest size class line"] --> B{"Which class"}
    B -->|"nit"| C["Fixed inline, never a ticket"]
    B -->|"small"| D["Brief the implementer with the ledger"]
    B -->|"design"| E["Lane session writes a plan comment"]
    E --> F["Plan reviewer and one Codex consult"]
    F --> G{"Blockers found"}
    G -->|"yes, and rounds remain"| E
    G -->|"no"| H["Plan review comment posted"]
    H --> I["Implementer briefed with the plan verbatim"]
    I --> J{"Design change needed mid-loop"}
    J -->|"yes"| K["Implementer reports plan revision needed"]
    K --> E
```

### What it is for

Most of a lane's review rounds are consumed by design work done in the middle of fixing: a guard improvised to satisfy one finding, a contract altered by a patch, a mechanism borrowed without reading what it guarantees. The plan stage pulls that thinking forward to a point where a reviewer reads it once, before code exists, and the effort is scaled to the ticket's size class.

### What triggers it

- Intake sets the class at filing time, and the lane confirms or revises it at start, as step 11 of `/lane-start`, and later changes are allowed from either side provided a reason is given.
- A lane opened by `new-lane` or `/lane-resume` runs the same step before its next implementer dispatch if the ticket is design class and lacks a current plan.
- A small ticket that proves to need a new mechanism is reclassed as design, and the plan stage runs before the following commit.
- The implementer stops partway and reports that a plan revision, or a plan stage, is needed.

### What it reads and writes

- **The class line**, which begins `**Size class:**` and then gives design, small or nit and a reason. It may sit in the description or in any comment; the most recent one wins, the description counting as oldest. Changing class means writing a new line with a reason, never editing an old one. A line inside a fence is ignored. Repeating the same class changes nothing. Dropping design to small must explain why no mechanism from the list below is needed, since that ends the plan stage. One parser in `lane_shared.py` serves both `lane-ticket create` and `lane-state`.
- **The plan comment**, titled `## Plan — <date>`, which itself carries the size class line; that line is what identifies it as this stage's plan, as the same heading appears in older tickets for unrelated notes. A revision is a new comment, never an edit. The sections, in order: approach; each reused mechanism, with its contract read and cited by file and line; the new parts, and the reason no existing mechanism will do; the boundaries touched, tested against the repo's foundational architecture truths where it has them; the test plan, listing behaviours, tests and mutation targets; risks and rollback; and a map from each step to the criterion it serves, in the ticket's wording. While a reproducer is still building, the plan names the mechanism it is assuming and the observation that would show it mistaken.
- **The plan review comment**, titled `## Plan review — <date>`, recording what each reviewer returned and what changed in response to every finding.
- **The implementer's brief**, which includes the final plan verbatim. The implementer copies the brief to `<git-dir>/implementer-brief.md` before its first edit, so compaction cannot drop a constraint.
- **The board.** `lane-state` gets sizes and plan comments from a single `lane-ticket view --comments` call and caches it for ten minutes. A design lane with no plan displays "plan owed"; a lane with no class displays "not yet classified". A design ticket owes a plan until a plan comment appears after the moment its class last became design.

### The rules it enforces

The three classes, in the shared definition that intake and the lane both read:

- **Design:** the change has to select or construct a mechanism. That covers locks, fences, guards, state machines, rollback or resume paths, process or signal handling, ordered chains of writes to outside systems, new modules, caching, retry or idempotency logic, tenancy or authorization boundaries, shared contracts or schemas, and any change in what users see.
- **Small:** a bounded repair within a mechanism that already exists, touching nothing in that list.
- **Nit:** corrected on the spot by whoever notices it, never filed. A ticket that is judged a nit gets worked as small.

If undecided between design and small, pick design. An unnecessary plan costs one review; a mechanism invented mid-loop costs the very rounds this stage exists to save.

How the stage runs for a design ticket:

1. The lane session itself, not the implementer, drafts the plan against the code actually in the worktree. Heavy reading is handed to the `reader` agent and its receipts kept.
2. Together in one message go the `plan-reviewer` agent and a single read-only consult of Codex. While Codex is down, the `second-opinion` agent takes the consult with the same brief. Each gets the ticket body verbatim, the plan file, the worktree path and the strongest argument against the plan.
3. Every blocker is repaired in the plan and not left for the implementer's loop; the revision goes up as a new plan comment, followed by the review comment.
4. There are at most two plan rounds. A plan still unsettled after them is really a question about intent, and goes to the coordinator (or to the engineer where no coordinator runs).
5. The implementer is briefed with the final plan word for word. When the repo's own rules require the engineer to approve a kind of ticket's plan before building (a new feature, say), the lane pauses after the review for that approval.

For a small ticket the lane just posts a one-line size class comment when none exists or the class moved, and briefs the implementer in the usual way.

**The mid-lane re-check applies to every class.** A design change found during the fix loop returns to the plan stage and is not folded into a fix commit. A design change means any new mechanism, altered contract, or guard or fence added in answer to a finding. The signals are the implementer stopping to say a plan revision or a plan stage is needed, or one fix leading to another in the same predicate twice. The implementer commits whatever it finished that is unaffected, leaves a clean tree with nothing stashed, and reports. The lane then posts a revised plan, repeats the review and dispatches again.

**What counts as a redesign.** A plan revised before the first implementer dispatch is not one. Only design changes made inside the fix loop count against the lane's redesign limit, and a return to the plan stage from the middle of the loop uses up the lane's single bounded fresh run (see [the implementer loop](implementer-loop.md#the-implementer-loop)).

**Dry runs.** With the dry-run option the command drafts the class judgement and the plan read-only against the base commit, posts nothing, and lists each write it would have made.

### How it fails

- **A plan that does not settle after two rounds.** This is doubt about intent, not a licence to build. It goes up to the coordinator while the lane carries on with whatever does not depend on the answer.
- **A plan owed but not written.** `lane-state` flags it. The dispatch hook does not itself read plan comments, so the control is the board plus the lane's own discipline, not a refusal.
- **Class gaming.** Lowering design to small with no reason leaves a visible line that reviewers can challenge.
- **Cache lag.** Because of the ten-minute cache, a plan posted moments ago can still show as owed for a while.
- **A design invented anyway by the implementer.** Its own instructions describe that as the failure the stage targets and tell it to stop and report.

### Hand-off

- The plan and its criteria map go into the first dispatch brief; see [the implementer loop](implementer-loop.md#the-implementer-loop).
- Consult mechanics and the stand-ins used when Codex is down are in [reviews, Codex and the stand-ins](reviews-and-codex.md#reviews-codex-and-the-stand-ins).
- A plan that will not settle, or a feature plan awaiting approval, goes to [decisions and escalation](decisions-and-escalation.md#decisions-and-escalation).
