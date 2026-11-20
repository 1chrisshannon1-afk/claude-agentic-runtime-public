# Decisions and escalation

This page describes how the system lets a session settle its own questions, and how what it cannot settle climbs to a person.
The aim is fewer questions to the engineer, and better ones.

## Decisions and escalation

```mermaid
flowchart TD
    A["A choice comes up inside a ticket"] --> B["Check the repository's foundational truths"]
    B --> C["Check the decision log and, if close, its evidence"]
    C --> D["Apply the four deciding principles in order"]
    D -->|"settled"| E["Decide, name the principle, record the use"]
    D -->|"not settled"| F["Consult Codex with the case against the answer"]
    F -->|"check settles it"| E
    F -->|"still open"| G["Message to the coordinator with options and a recommendation"]
    G --> H{"Is it a hard gate"}
    H -->|"no"| I["Coordinator rules and records it on the ticket"]
    H -->|"yes"| J["Coordinator asks the operator in its question box"]
    J --> K["Verbatim relay checked by the lane before it acts"]
```

### What it is for

A lane that stops to ask about every choice is slow and wears the engineer out. A lane that guesses about
everything is dangerous. This part of the system sits between the two. It gives a session a fixed order of
things to consult, a record of what the engineer has already decided, and a short list of steps that must always
go to a person however sure the session is. It also keeps a single channel for the questions that remain, so the
engineer meets them already batched, with options and a recommendation.

Underneath all of it sits a repository's foundational truths file, `FOUNDATIONS.md`. Where a repository has one, it
outranks the decision log, the personal instructions and any ticket. A repository without one, such as a young or
tooling repository, is not lane-ready, and the lane session says so.

### What triggers it

- A session reaches a choice the ticket does not settle: two designs that both meet the criteria, an ambiguous
  word, a setting, a scope call, a finding it disagrees with.
- A session is about to bring a question to a person. The consult step is mandatory first.
- A session is about to offer a second diagnosis because the first failed, to commit to a design that would be
  costly to undo, to push back on a reviewer, or to take on a finding that reshapes the design. Each of these
  calls for a Codex consult first.
- An obstacle appears. The rule for obstacles is to try the cheapest probe before calling anything blocked.
- The engineer answers a question, or overrides something a session decided alone. Both feed the log.
- The log's size gauge says a grooming pass is due.

### What it reads and writes

#### The decision log

- `~/.claude/decisions.md` is the loaded log, imported into the personal `CLAUDE.md`, so every session sees it at
  start. It is git-ignored and never committed or mirrored.
- `~/.claude/decisions/*.md` hold area files, such as one per broad theme. The loaded file carries one index line
  per area entry, and a session reads the full area entry before acting in that area, because an index line is not
  enough to act on.
- `~/.claude/decisions-ledger.md` is the evidence: the engineer's own words, the dates, the cases, the displaced
  decisions and the domain rules. It is never loaded whole. A session reads one entry's evidence on demand with
  `~/.claude/bin/decision-evidence`, giving the entry's heading or id and a search term.
- Each loaded entry is one heading, a level, a rule, a not-when line (its boundary) and a pointer to the words in
  the ledger. Tools match an entry by the text of its heading up to its first colon or semicolon. An entry made
  by merging others lists their ids.
- Usage counters accumulate in a tab-separated events file under `~/.claude/state/decisions-stats/`, appended by
  `lib/decision-stat.sh`, which takes one of three verbs: use, escalate and override. A Stop hook, `hooks/decision-stat-harvest.sh`, catches uses a session
  forgot to record.
- Grooming backups and reports go to `~/.claude/state/decisions-groom/`. A status-line gauge reads
  `lib/decisions-usage.sh`.

#### Levels

An entry has one of three levels, and the level describes the evidence behind it, never how much it permits.

- **Answer:** the engineer decided a single question in a single context. It covers that case only; anything
  adjacent is the coordinator's to rule on.
- **Rule:** the engineer made one call in at least two separate contexts, so the log notes a direction.
- **Tendency:** reserved for a pattern seen across three or more materially different contexts, that names the
  condition under which a session must abstain, and that has survived being tested against a decision it was not
  derived from. The log itself says that being over budget is never grounds to promote an entry to this level.

#### Contested entries

When the engineer overrides a decision a session made from the log, the entry is marked contested and carries
their counterexample in its own text. No session reasons from it to a new case, and it is not used at all until
its boundary has been redrawn.
Two entries pointing opposite ways make a session abstain and bring the question. Only the engineer's own
decisions count as evidence, and an entry a session acted on without being corrected is not thereby confirmed.
The log maps where the engineer has had to step in; it is not a model of their judgment. When the engineer lifts
a foundational truth for one case, that lift is recorded on the ticket only: it is kept out of the log, its
evidence file and its counters.

#### Budget and grooming

The loaded log has a ceiling on entries and on bytes. When the hook `hooks/decisions-groom.sh` (PostToolUse on
file edits and writes) sees it approached, a grooming pass is due, which condenses entries following
`~/.claude/grooming.md`. A pass only condenses: it removes no entry, does not raise an entry's level to make room,
and leaves the personal `CLAUDE.md` alone. It runs at once, with a one-sentence note, when the `decision_log_grooming`
permission is granted in `~/.claude/lanes/config.json`; otherwise it goes to the coordinator in one line and runs
only on the coordinator's yes.

#### State kept by the question and escalation hooks

- `~/.claude/state/question-box/decisions.jsonl` logs every allow or deny of a question box, and a `turns/` folder
  beside it holds per-turn state. The off switch is the file `~/.claude/state/question-box/off`.
- `~/.claude/state/coordinator/coordinator-<pid>.json` is the live coordinator's registration (see
  [coordinator.md](coordinator.md#the-coordinator)).
- The ticket itself holds the receipts: each decision made alone, each coordinator ruling, each relay used and
  each foundational-truth override.

### The rules it enforces

#### The four deciding principles, in order

1. **Hold to the ticket's true intent.** Take the requirement from the live ticket as written, not from
   recollection or from a plan or PR text the lane itself produced. A requirement's verb counts: a feature that
   merely notices and reports a problem has not met a requirement to prevent, enforce or reject it. Whatever the
   ticket's words do not demand is left out, and the PR body records it as a known limit; a demand that goes unmet
   is never relabelled that way.
2. **Keep the work in the lane.** When something stands between the lane and a criterion or a green build, clearing
   it is part of the job: make the smallest fix that unblocks the work, as a separate commit with its own label,
   even when the fault is older than the lane. Faults elsewhere are reported rather than fixed. A PR inherited by a
   lane belongs to it completely, flaws and all.
3. **Match how the software already behaves.** If two options serve the intent equally, pick whichever fits the
   way the codebase already behaves, and after that the smaller, easier-to-undo change. Behaviour that already
   exists is retained, except where the ticket demands its removal. An option that needs fewer approvals wins only
   a tie, and never justifies doing less.
4. **Consult Codex before taking a question to a person.** Give it the requirements, the alternatives, the
   recommendation and the best argument against it; ask what the recommendation overlooks and which inexpensive
   check could prove it wrong. Run that check. If the outcome settles the matter, decide and say so. Agreement from
   Codex is counsel, not permission.

When the principles settle a choice, the session decides, names the principle in a line, records the use, and
keeps working. The record is written at the moment of the decision, never reconstructed afterwards.

#### What a lane may decide alone

Anything inside the ticket and the authorisation already given: a reversible low-cost configuration, a scope or
wording call within the ticket, the order of its own work, whether to run another review round within the budget,
how to sort a finding into worked now or filed for later, and which of two equal designs to build. It decides,
records why, and carries on. It also acts without asking when it pushes, opens a PR, merges into the working branch,
syncs the base, changes settings or an allow-list within a ticket's scope (the edit is made from a main-checkout
session, which backs the file up first and reads it back after), or stops its own stale implementer. Each leaves a receipt.

What it never decides alone: a new direction (a feature, a migration, a scope change), re-describing the ticket,
splitting, closing or parking it, writing anything other than test data into a shared deployment, and every hard gate below.
A log entry never lifts a gate, and predicting the engineer's answer is not obtaining it.

#### Probe before declaring something blocked

A tool, permission, hook or control that a session expects to fail has not yet been shown to fail. If the action is
permitted, the session takes it, or runs the cheapest probe that settles the question, and lets the result stand.
When one route fails it looks for another. A person is told about an obstacle only with the actual output of the
attempts, framed as the decision they must make. Closing a ticket, abandoning a branch or declaring something unsolvable are
engineer's calls, never a session's conclusion.

The Stop hook `hooks/escalation-check.sh` pushes back, once per turn, on three things: a surrender on an obstacle
that was never tried, a question the log already settles, and a question with no default offered while the
engineer is away.

#### Questions go to the coordinator, not the person

A lane or a main-checkout session never asks the operator, whether in its own question box or in chat. A question
it cannot settle is sent to the coordinator as a message that sets out the facts and the alternatives, gives a
recommendation, and reports where the principles and the Codex consult landed. The session carries on with every part of the work that the answer does
not affect, and says which default it will assume meanwhile. The coordinator settles whatever the tickets, the log
and the principles can answer, and reaches the operator only for the gates listed below.

The question climbs a short ladder. A lane first settles it with the ticket, the log and its own consult. It then
takes the case to the coordinator with a structured header that names the ticket, the step, the options and the
recommendation; the coordinator sends back any line the header lacks. If a reviewer's finding is being rejected
or a consult answer is being turned down, the case goes to the `consult-referee` agent, which checks both
positions against the code. A referee that sides with Codex while the session still disagrees sends both
positions to the coordinator, never to yet another opinion.

What belongs in such a message: the ticket's intent is still ambiguous after the ticket, the log and a consult,
and the competing readings would produce different outcomes (two ways of building one outcome never qualify); all
routes were attempted and failed, with each output attached; the ticket should be split, closed or parked; or the
step falls outside any ticket, brief or standing permission, for instance a write to a shared deployment beyond test
data, a change to an organisation or its data, a review request on a PR, or any gate.

Standing permissions are granted by the engineer during installation and read with `lane-config permission <name>`; each
covers precisely what it names and nothing beside it. They are: moving ticket status, attaching lane evidence,
requesting review once green, posting advisory Codex comments on a PR, and grooming the decision log. One that is
not granted goes to the coordinator; it is never quietly skipped.

#### The hard gates, asked only by the coordinator

Only the coordinator asks the operator these, gathered together into its question box:

- promoting or deploying to production;
- data belonging to a real tenant (one named real organisation counts as real, all others as test);
- spending above the stated cap;
- contacting a real person;
- access control: organisation or role-based permissions, or a role on a production project;
- identity, passwords and payment cards;
- an override of a foundational truth, which takes two confirmations (below).

It also puts the acts only the operator can take: pushing the public mirror (their yes covers exactly the commits
named), creating an approval file that a refusing gate needs, a proof-video question, a browser sign-in only a
person can complete, and typing the registration command to re-register a restarted coordinator. The operator's
answer authorises exactly the step the question named and nothing adjacent. A gate that is in doubt is asked.

#### Relay verification

The coordinator sends the lane three lines: a relay line holding the id of its question-box call, the exact
question, and the exact label chosen. The lane then runs `python3 ~/.claude/lib/coordinator_role.py` with the
`verify-relay` command, passing the tool-use id, the question and the answer. The checks, in plain terms:

- the peer turn the message arrived on carries a verified peer process id that belongs to a live coordinator whose
  recorded process start time still matches;
- the coordinator's transcript contains a question-box call with that id, whose question matches exactly, and the
  answer is one of the options the box offered (a typed free-text answer fails, so the coordinator never offers
  one for a gate);
- the question names this lane's ticket;
- the answer was given before the relay was sent;
- no earlier `RELAY-USED` comment on the ticket carries the same id.

Exit 0 means verified. Exit 3 means not verified, and the answer is evidence only, never authorisation. Exit 2 is
a usage error. On a verified relay the lane writes a `RELAY-USED <id>` comment on the ticket, with the question and
the answer, before it acts. A second mode, run with a sender-only flag and a message id, verifies just that a
message came from a live coordinator; a coordinator brief that scopes a settings, allow-list or lane-config edit
counts only when that mode passes. All of this is a check, not enforcement: a process able to write both
transcripts could forge it, and nothing in the hooks forces a gated step to pause for it.

#### Overriding a foundational truth

A repository's `FOUNDATIONS.md` can be lifted for one case, and only by a person, never on a session's judgment, a
log entry, or any relay that is not the coordinator's verbatim carry of the operator's answers.

1. **First confirmation.** The session cites the truth by number and quotes it, spells out what lifting it would
   permit and in which case, and asks whether the operator wishes to proceed. Being asked to do the forbidden thing
   does not count; the reply to this question does.
2. **Second confirmation.** The session summarises the override in a single line (truth, permitted action, case, and
   the operator's stated reason) and asks for confirmation once more. Authority comes only from the second yes,
   given after that summary.
3. Both questions travel through the coordinator's box and return by the relay above, never through a subagent, a
   ticket comment or a file.
4. Before acting, the lane records everything on the ticket, in a comment titled as an override of that truth: the
   quoted truth, what it permits, the reason, both questions and both answers verbatim with timestamps, the
   session, and, once done, the work carried out under it. Without a ticket the record goes in the PR body, which
   says no ticket existed.
5. It creates no precedent, applies to the confirmed case alone, stays out of the decision log, and does not vouch
   for the work: the PR body states the override and links that comment, and the human reviewer decides
   whether the PR passes. It never grants a hard gate on its own.

#### The hook that keeps a lane's question box shut

`hooks/question-box-check.sh` runs on the Stop event and before each question-box tool call. While a live
coordinator is registered, it denies the box to a lane or a main-checkout session, and it blocks a stop that
asks the operator in chat, once per turn. With no coordinator running, a weaker check remains and the box goes
through. Only the engineer or the coordinator may create its off switch file; a lane never does.

### How it fails

- **A stale or mistaken entry.** The log can be wrong, or its boundary too wide. The correction route is the
  engineer's override, which marks the entry contested and repairs it. Until then two entries that point opposite
  ways make a session abstain.
- **Log drift past its budget.** Without grooming the loaded file grows until it crowds the context. The groom hook
  signals it, and the permission decides whether a pass runs at once or waits for the coordinator.
- **No coordinator running.** The box hook falls back to a weaker check, and a lane that cannot reach a
  coordinator carries on with all work the answer does not touch. Its message waits in the lane's
  record, and it states its default.
- **A relay that cannot be verified** (a typed answer, a coordinator that has restarted, a question that does not
  match, a reused id). It authorises nothing; the lane asks the coordinator to send it again.
- **Codex down.** While Codex is out, the consult is given to the `second-opinion` agent instead. A small, reversible
  call may rest on the check that agent proposes once actually run; a call that would be hard to reverse is held for
  Codex, or sent to the coordinator with a note that Codex was unavailable.
- **Hooks can be evaded by a determined writer.** These controls assume honest behaviour; against a forged result
  the safeguard is human or reviewer scrutiny.

### Hand-off

- Questions the lane cannot settle go to [coordinator.md](coordinator.md#the-coordinator); the gate list there and
  here is the same.
- Ticket intent, criteria and the AC ledger that principle 1 reads are in
  [tickets-and-plans.md](tickets-and-plans.md#the-ticket-as-the-source-of-truth).
- Reviews, the consult agents and the stand-ins are in
  [reviews-and-codex.md](reviews-and-codex.md#reviews-codex-and-the-stand-ins).
- The production gate and merges are in [landing-and-releases.md](landing-and-releases.md#releases-and-the-production-gate).
- The hooks named above are collected in [enforcement-hooks.md](enforcement-hooks.md#enforcement-hooks).
