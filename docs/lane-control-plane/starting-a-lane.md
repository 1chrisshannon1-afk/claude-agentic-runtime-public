# Starting a lane

A lane is one ticket, one git worktree, one branch and one Claude session, cut from a registered repo's base branch.
This page covers how it is created, entered and rigged, and what the session does in its first minutes.

## Starting a lane

```mermaid
flowchart TD
    A["Engineer opens a fresh session in the main checkout"] --> B["Start command reads and judges the ticket"]
    B --> C["Pick an existing lane or a new slug"]
    C --> D{"Account check"}
    D -->|"stop or fatal"| X["Session halts and names the problem"]
    D -->|"ok"| E["Setup-only run creates worktree and branch"]
    E --> F["Session enters the worktree and checks where it is"]
    F --> G["Lane rules linked and read, lane facts loaded"]
    G --> H["Session named after the ticket"]
    H --> I["Ticket moved to in progress where allowed"]
    I --> J{"Defect someone else observed"}
    J -->|"yes"| K["Reproducer dispatched in the background"]
    J -->|"no"| L["Report criteria first, then plan or dispatch"]
    K --> L
```

### What it is for

A lane exists so that many tickets can be worked in parallel on one machine without sharing a working tree. Each lane gets its own worktree, its own branch, its own session and its own scratch state, so edits, reviews and commit gates of one ticket never collide with another's. Creating it consistently matters because everything later (hooks, the board, cleanup) finds a lane by its location and its recorded base, not by asking anyone.

The invariant is one worktree per session, start to finish. A session never creates a second worktree mid-way; the next ticket is a new session. It also never reads, inspects or operates on another lane's worktree, and anything it notices there is reported to the engineer rather than acted on.

### What triggers it

- The engineer's start command, `/lane-start`, typed as the first message of a fresh session in the repo's main checkout. It takes a ticket id (written `KEY-123`, where the key names a registered repo and the number is the tracker issue) and optionally a slug, a hotfix flag, a no-lane flag and a dry-run flag. The first message matters because it also titles the session.
- The resume command, `/lane-resume`, in a fresh session, for a lane no session currently has open. It never cuts a new lane.
- Running `new-lane` by hand in a terminal, which cuts the lane and launches a session in it.
- The coordinator's queue step. Once a minute the coordinator's automation checks the queue, and when a queued ticket is ready and fewer lanes than the cap are running, it opens a new editor tab and types the start or resume command there for that ticket (see [the coordinator](coordinator.md)). Outside the queue, the engineer starts each lane by hand.

### What it reads and writes

#### The registry

Every repo the system knows has a registry file at `~/.claude/lanes/repos/<KEY>.json`, and user-level choices live in `~/.claude/lanes/config.json`. Nothing about a repo is hard-coded into the scripts; each reads a field through the `lane-config` command and gets one of three outcomes.

- A value is set: use it.
- The field carries a not-applicable mark and a reason (exit 4). The step is impossible for this repo, so the session notes that and moves on.
- The field is absent (exit 3): the step is reported as not configured, naming the field to set, and is never treated as passed. An unknown key exits 7.

The repo file's fields are: schema version, key, local checkout path, GitHub slug, project board settings, base branch, hotfix base branch, protected branches, branch prefixes for features and hotfixes, links to share into each worktree, dev deployment, UAT tiers, directories that can be regenerated, proof-video settings and wait records. The user-level file holds five yes/no permissions (ticket status moves, attaching lane evidence, review requests on green, advisory comments on a pull request from Codex, and decision-log grooming) and two integrations (the review desk and the sign-in tool). Other `lane-config` subcommands read a permission (exit 0 granted, 1 not), print an integration, map a path to its repo, list repos, show everything, and validate the files.

A repo may map eleven board events onto its own statuses. In order they run from backlog and ready through in progress, in review and blocked, then merged, in UAT, accepted and released, with canceled and duplicate as the two ways out.

#### The worktree and branch

`new-lane`, installed on the user's path, does the cutting. Its steps:

1. It resolves the repo and reads the checkout, base, prefixes and link list from the registry.
2. It fetches the base, then adds a worktree at `<checkout>/.claude/worktrees/<key>-<number>[-slug]`, creating a branch named from the registry's feature prefix (or hotfix prefix) plus the lane name, cut from the fetched base with no upstream tracking.
3. It records the base in git config under the branch's `lane-base` key. Every later step reads the base from there, never from a guess. A resumed lane keeps the base it was cut with; an existing branch is attached rather than recut.
4. It links the repo's shared files into the worktree from the main checkout and adds each link to the repository's shared exclude file, so they never show as changes.
5. It links the shared per-repo memory folder at `~/.claude/projects/<key>/memory` into the lane.
6. It checks that commit hooks will actually run (the hooks path setting), and looks up whether a pull request already exists for the branch through `lane-ticket prs`.
7. In its setup-only mode it stops here and prints the path, because the start command enters the worktree itself; otherwise it launches a session with a prompt appended that restates the lane's ground rules and a default opening prompt.

Other modes: a list mode shows each lane with live or idle status and its commits ahead of base; a doctor mode rechecks the rigging of one lane; a resume mode never cuts; a no-lane mode runs in the main checkout read-only for tickets that produce no diff; and a force override that needs a terminal confirmation. Cleanup is covered in [lane save and cleanup](session-hygiene.md#lane-save-and-cleanup).

A hotfix flag cuts from the repo's hotfix base instead of the ordinary base. It is refused when the repo has no hotfix base (not applicable), and refused on a lane originally cut from the ordinary base, because a recorded base is never altered. The hotfix pull request targets the hotfix base branch; afterwards the merge commit is carried back into the ordinary base by a second pull request (the lane performs that backmerge), while the hotfix merge and the production release are the coordinator's.

Occupancy is detected two ways: a live `claude` process whose working directory is the lane, and an exclusive file lock on `<git-dir>/new-lane.session`, which reserves a lane for the session that is launching into it.

#### The account check

Before a lane is cut or resumed the session runs `claude-account check` with the lane's id and the record option. Three outcomes matter:

- Exit 0 means the current account is fine (or no account switching is configured). The lane is then leased to the session: a small file `~/.claude/state/accounts/leases/<key>.json`, one per lane, written under a lock and valid while the owning process lives.
- Exit 3 means stop: the account is short of room, and the output names an account that has some. The session stops and says so.
- Exit 4 is fatal and also stops.

#### Entering the worktree and loading the rules

After the setup-only run, the session enters the worktree with the harness's worktree tool, then verifies three things before touching anything: the working directory is the lane, the repository top level is the lane, and the branch is the lane's branch. The state of git is checked before any work, never assumed.

Then the lane rules are linked in. `lane-rules-link` points the worktree's `CLAUDE.local.md` at the shared lane-rules file under `~/.claude` and adds that name to the shared exclude file. It reports one of two things: already linked (so the session's start already loaded the rules), or just linked (so this session started without them and must read the rules file now). It exits 2 when the path is not a lane or the rules file is missing, and 3 when a different `CLAUDE.local.md` is in the way. Those rules apply to the lane on top of the user's global instructions.

The lane facts come from the session-start hook, `lane-context.sh`, which recomputes them every time a session starts, resumes or compacts: the base and commits ahead, whether the pre-review marker is fresh, stale or absent, a warning if another live session shares the directory, the criteria-review fingerprint reminder, hotfix notes, whether the repo has a dev deployment, and a set of standing guidance lines. In a main checkout it prints a different variant (lanes merged but still on disk, and similar). It also runs the rules link itself. Facts are recomputed rather than remembered so a compaction cannot leave stale ones.

#### The session title

The `ticket-session-title.sh` hook, on each prompt submission, titles the session from the lane directory's name, or from a start or resume command naming a ticket in an as-yet-untitled main-checkout session. It deliberately never pulls a ticket id out of free prompt text, so a ticket mentioned in passing cannot rename a session. The desktop app sets titles through its own title call; the status line is checked afterwards to confirm the title took.

#### The ticket

Step 7 orients: the latest `## Lane state —` comment, the commits ahead of base, and the pull request state. Step 8 moves the ticket to in progress only when its current status maps to backlog or ready and the `ticket_status_moves` permission is granted. A refusal there (exit 1) means ask the coordinator; exit 5 means the repo maps no such event; exit 4 means the repo has no board.

#### The reproducer

For a defect someone else observed (seen on production, seen on the shared dev deployment, found during a test pass, or reported by a teammate), the lane dispatches the `reproducer` agent in the background, pinned to the lane's base commit, and keeps working. The reproducer exports that commit with an archive command outside every checkout, runs its own stack on its own ports and state with no browser opened, and never touches production or client data. It returns three separately labelled verdicts: environment reconstructed, defect reproduced, fix verified, and none is claimed unobserved. It posts a recipe on the ticket, and any fixture that would have to live on a shared deployment comes back as a proposal for the coordinator's yes. Until it reports, the lane stays off four things: the reproducer's own export, stack and fixtures; the machine's shared pieces; the lane's own browser window; and any second ticket. The first implementer brief names the mechanism the lane is assuming and the observation that would show it wrong. No reproducer is dispatched for features, refactors, chores or defects with no runtime surface.

### The rules it enforces

- The ticket is read live and judged before any planning (see [the ticket as the source of truth](tickets-and-plans.md#the-ticket-as-the-source-of-truth)). Design-class tickets get their plan before the first implementer dispatch (see [size class and the plan stage](tickets-and-plans.md#size-class-and-the-plan-stage)).
- Repo facts come from the registry, never from guesses or folder names. A missing field is reported, not skipped.
- The base recorded in git config is authoritative; a lane that started from the wrong base is made again with the lane commands, not fixed by hand.
- Git commands that change a lane run only in that lane. A session works in one worktree and treats everything else as read-nothing.
- Edits, commits and pushes belong to the implementer agent alone; the session itself investigates, plans, reviews and reports (see [the implementer loop](implementer-loop.md#the-implementer-loop)).
- The opening report leads with the criteria verdict and anything proposed rather than changed, then carries on. It stops and waits only for one of three things: a second live session already on the ticket (or commit guards that refuse to run), a repo rule that the engineer approves a feature's plan before it is built, or something that belongs to the coordinator.
- A lane never asks the operator anything itself; unsettled questions go to the coordinator by message while the lane keeps going on all work independent of the reply (see [decisions and escalation](decisions-and-escalation.md#decisions-and-escalation)).
- The dry-run flag writes nothing: no worktree, no comments, no status move.

### How it fails

- **Not a lane-ready repo.** If the repo has no foundations file on its base branch, the session facts say so, and the status report from `control-plane-status` states the repo's readiness. The lane still runs, but says it is not lane-ready.
- **Another live session in the directory.** The start hook warns; the session stops rather than working beside it.
- **Commit hooks not running.** The preflight catches a wrong hooks path and the lane stops before any commit could bypass the gates.
- **Account problems.** Exit 3 or 4 from the account check halts the start with the next account named.
- **A link in the way.** A different `CLAUDE.local.md` makes the link step exit 3; the session reports it instead of overwriting.
- **A just-linked rules file.** The session that started before the link existed did not load the rules and has to read them; if it did not, its work lacks the lane's rules, which is why the hook says so loudly.
- **Tracker or board gaps.** Unknown key, no board, or unmapped event exit with the codes above and are reported with the output, never read as success.
- **Resume mismatch.** Hotfix refusals and a changed base stop a resume rather than rewrite history.
- **Cache and rigging drift.** The doctor mode exists because links, exclude entries or the memory link can go missing after a manual cleanup.

### Hand-off

- A new lane's first task is the plan stage for design tickets, then the first implementer dispatch (see [the implementer loop](implementer-loop.md#the-implementer-loop)).
- Account leasing and the board view of lanes are described in [Lane Console, lane-state and accounts](console-and-accounts.md#lane-console-lane-state-and-accounts).
- The coordinator's role in naming and tracking lanes is in [the coordinator](coordinator.md#the-coordinator).
- Saving and cleaning up a lane at the end is in [lane save and cleanup](session-hygiene.md#lane-save-and-cleanup).
- Hooks that guard commits and pushes are in [enforcement hooks](enforcement-hooks.md#enforcement-hooks).
