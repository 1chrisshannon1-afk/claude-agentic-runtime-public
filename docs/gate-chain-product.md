# The gate-chain product

`core` — the second product this repository installs, on its own: what it is, the three ideas original to it,
what it blocks, how to turn it on, every gate with its test count, and its known gaps. The install commands
are in the [README](../README.md#what-you-can-install).
The second product this repository installs, on its own: hooks, a review gate and a roster of agent definitions
that make the rules for a team of agents mechanical instead of advisory. Agents sharing one repository are stopped
from silently overwriting each other, committing work nobody reviewed, or running up the bill on the wrong model.
It is everything outside `live/` that [`docs/getting-started.md`](getting-started.md) installs, and its
architecture is [`ARCHITECTURE.md`](ARCHITECTURE.md).

```mermaid
flowchart LR
    contract["OPERATING_CONTRACT.md<br/>CLAUDE.md, the thin version"] -->|"rules agents read"| agents
    agents["Agents<br/>agents/*.md"] -->|"tool call: git, Task, Workflow"| chain
    chain["Gate chain<br/>pretooluse_bash.py<br/>pretooluse_task.py<br/>workflow_model_gate.py"] -->|"allow"| work["command, sub-agent<br/>or workflow runs"]
    chain -->|"deny + reason code"| agents
    chain <-->|"read and write"| ledgers["Ledgers under ~/.claude<br/>.review_state/ .file_claims/<br/>.agent_budget/ .enforcement/"]
    oversight["Scheduled oversight agents"] -->|"read"| ledgers
```

- **Ships here:** all of it except the files kept private by rule, each listed with its reason in
  [`docs/runtime-mirror/private-by-rule.json`](runtime-mirror/private-by-rule.json). That list holds every file
  that carried a run of the external package's text and was not rewritten, with the files and tests that depend
  on one, and also: `hooks/main_session_work_gate.py`, `hooks/validate_research_ledger.py` and `scripts/kb_sync_report.py` (each acts
  on a literal naming the author's product repository, which publishing would rewrite) and their tests; the operator
  runbooks under `docs/runbooks/`, the land guard's among them; `tools/token_audit/` (it reads the author's own
  transcripts); the two tests that read those (`test_reftx_hook_runbook.py`, `test_token_audit_static_measure.py`);
  and `hooks/long_session_nudge.py` with its test (it holds a copy of the external package's prose made after the package was
  installed, until it is rewritten). The land guard's scripts (`scripts/lane_reftx_*.py`) are not in this
  repository at all. It does not need the Lane Control Plane: the author's own setup ran on it alone up to 2026-10-27, and three of its safety hooks are still
  wired there.
- **Who it is for:** anyone running several Claude Code agents or sessions against one real codebase. With one
  agent in one checkout you do not need most of it. The gates start in **log-only mode**: they record what they
  would have blocked and block nothing until you turn enforcement on ([Install](#install-and-turn-on-enforcement)).
- **What it is not:** a defence against an agent set on disabling it. The gates catch agent mistakes. An agent can
  delete `~/.claude/.enforce`, edit `settings.json`, or wrap a command in `bash -c`, `sh -c` or `eval`, and the git
  gates (1, 2, 3, 3b, 3c, 4) do not look inside those strings (a known gap; 1b misses a wrapped redirect inside
  single quotes).
- **Proven on, layer by layer:**
  - the gate chain and the review ladder: in use: the author's setup ran on them from before this repository's
    first commit (2026-08-30, an import of that setup) up to 2026-10-27, and the multi-agent collisions in the
    [post-mortem](POSTMORTEM.md) are what they were built against. `hooks/tests` as a whole does not yet pass in the
    clean layout ([status and caveats](#status-and-caveats-known-gaps)), so no suite-wide count is given; each gate's own test
    file is counted in [Guardrails](#guardrails-every-gate-and-its-tests);
  - the oversight roster: its scheduler, heartbeat audit and watchdog passed in the author's own suite, 2026-11-02
    (291 passed, 4 skipped; a count from the private suite). The scheduler and the watchdog
    (`schedules/run_oversight_job.sh`, `schedules/run_watchdog.sh`) and their tests are kept private by rule, so of
    that run only `hooks/tests/test_heartbeat_audit.py` is in this repository. The agents themselves are prompts,
    with no suite of their own ([the oversight wheel](subsystems/oversight-wheel.md));
  - the go-to-market department: its tools passed in the author's own suite, 2026-11-02, with one file left out
    (665 passed, 7 skipped; a count from the private suite, which also holds
    `tools/gtm/tests/test_lock_scope_sidecar_race.py`, kept private by rule). The file left out of that run,
    `tools/gtm/tests/test_gtm_company_registry.py`, has two `.gitignore` tests that call `git check-ignore`, and the
    clean layout is not a git checkout, so they fail there ([status and caveats](#status-and-caveats-known-gaps)). Its
    agents, like the oversight roster's, have no suite of their own.

## Three ideas that are original here: review, claims, model pins

**1. A review bound to the exact bytes being committed** (`hooks/precommit_review_gate.py`, gate 3b). Before a
`git commit` runs, the gate hashes `git diff HEAD -- <the commit's own paths>` and looks the digest up in a ledger
(`~/.claude/.review_state/last_reviewed`) that `hooks/record_review.py` writes when a reviewer finishes. No entry
for that content: the commit is denied. Change one byte after the review and the digest moves, so the gate fires
again; a peer editing other files never invalidates it. It proves a review is on record, not that it was good.

**2. A claim ledger plus a commit mutex** (`hooks/file_claims.py`, gate 4 of `hooks/pretooluse_bash.py`). Each
`git commit` first claims its exact paths in `~/.claude/.file_claims/`. Claims are all-or-nothing, so an agent
never holds half its paths while waiting for the rest (no circular-wait deadlock), and a claim expires if its
holder dies. One extra per-repo token serializes commits even on disjoint paths, because pre-commit stashes the
whole working tree. `python3 hooks/file_claims.py status` shows who holds what.

**3. A model pin checked when the agent is dispatched** (`hooks/model_pin_gate.py`, gate T1 of
`hooks/pretooluse_task.py`). Each agent file pins a model; `knowledge/model_policy.json` holds the policy. A
dispatch can override the pin, and one that names no model inherits the parent session's, which is how an
expensive model leaks into every sub-agent. T1 denies an off-pin model unless a single-use, 15-minute token
(`hooks/record_model_exception.py`) bound to that exact prompt was minted first.

## What it blocks: reason codes by gate

Reason codes are the strings the code returns and logs to `~/.claude/.enforcement/log.jsonl`; each is asserted in
a file under `hooks/tests/`.

| An agent tries | Gate | Verdict |
|---|---|---|
| `git stash`, `checkout`, `switch`, `reset`, `rebase`, `restore`, `clean` | 1 `block_branch_ops` | `state-verb:stash` (and so on per verb) |
| `git add -A`, `git commit -a` | 1 (gate 2 checks again) | `bulk-add`, `commit-all` |
| `git show HEAD:f > f` | 1b `block_head_overwrite` | `show-redirect-self-overwrite` |
| `gcloud config set account ...` | 1c `block_gcloud_identity` | `config-set-account` |
| `git commit -m x`, or the same with `-- .` | 3 `check_staged_scope` | `missing-pathspec`, `bulk-pathspec` |
| `git commit -m x -- a.txt` with no review on record, or one recorded with blockers | 3b | `unreviewed-commit`, `review-blockers-unresolved` |
| `git commit -- $SOME_VAR/a.txt` | 3b | `unresolvable-pathspec` (a recorded review cannot clear it) |
| commit on paths a live peer holds, or during a peer's commit | 4 `file_claims` | `contested-paths`, `commit-in-flight` |
| dispatch `code-reviewer` on `haiku` | T1 `model_pin_gate` | `pin-tier-mismatch` |
| dispatch `Explore`, `Plan`, `general-purpose` or an undefined agent type with no `model` | T1 | `pin-inherit-drift` |
| dispatch an agent file that carries no pin, with no `model` | T1 | `missing-pin-in-file` |

## Install and turn on enforcement

The hooks are wired by the path `~/.claude/hooks/...`, so they must live there. This installs the gate-chain
product only; the Lane Control Plane is installed separately, and `live/` is installed by `runtime-install`.

Clone it as the [README](../README.md#what-you-can-install) shows: into `~/.claude` when that folder does not exist yet, or beside it as `~/.claude-runtime` when it does (any machine that has run Claude Code).

Then follow [`docs/getting-started.md`](getting-started.md) section 1: copy `hooks/`, `knowledge/model_policy.json`
and `agents/` in without overwriting yours; merge the `hooks` block of `settings.json` into your own file instead of
replacing it; and copy its force-push and token-printing `permissions.deny` entries. A push, a PR open and a merge
are gated by gate 7 in the hook chain, which asks only for one into a protected branch or one whose target it
cannot read; `settings.json` carries no ask entry for them. That relies on the Bash hook entry's
`"onFailure": "block"`, which needs Claude Code 2.1.295 or later: an older client ignores it, so a hook dispatcher
that crashes or cannot start lets the call run, and with no ask entry behind it a push or PR into a protected branch
then runs without a prompt. An installer script that does this merge is planned for the next release.

**Before turning enforcement on**, copy `live-testing/allowlist.example.json` to `live-testing/allowlist.json`. Without
it the Playwright guard (`hooks/block_prod_mutations.py`) denies every browser click, keystroke and form fill.

**Turn enforcement on** with any one of: an empty `~/.claude/.enforce` (every session), `CSA_ENFORCE=1` in one session's
environment, or an empty `<repo>/.claude/.csa-enforce` (one repo). `CSA_` is this project's environment-variable
prefix; `CSA_DISABLE_HOOKS=1` turns the gates off. **Check it** from `~/.claude` with the four gate-chain suites (they
need `pytest`; a virtual-environment recipe for Homebrew Python is in `docs/getting-started.md`):
`python3 -m pytest hooks/tests/test_block_branch_ops.py hooks/tests/test_check_staged_scope.py hooks/tests/test_precommit_review_gate.py hooks/tests/test_file_claims.py -q`.
The tests abort when they do not live under `~/.claude`; `scripts/ci_layout.sh` stages a checkout the way the planned
CI will (see `CONTRIBUTING.md`). On Linux set `PYTEST_ADDOPTS=--basetemp=/var/tmp/rt-pytest`: pytest's default temp
directory is under `/tmp`, and one of these tests uses `/tmp` as its "outside the repo" path.

## Guardrails: every gate and its tests

Every `git` command an agent runs passes through the numbered `PreToolUse:Bash` chain (`hooks/pretooluse_bash.py`);
first block wins. A parallel `PreToolUse:Task` chain gates every sub-agent dispatch. The "Passing" column is the
tests that pass in each gate's own file under `hooks/tests/`, run in the public tree's clean layout
(`scripts/ci_layout.sh`) on 2026-11-20 as `python -m pytest hooks/tests/test_<gate>.py`; a file with a failure there
gets no count. `hooks/tests` as a whole does not yet pass in that layout, so no count comes from it. Parse
ambiguity fails closed: a git or gcloud segment that
cannot be tokenized, or a review pathspec that cannot be resolved, is blocked. A crash inside a gate's own code
fails open, and silently (no log row is written today), so one bug cannot wedge every Bash call. Detail:
[`docs/subsystems/gate-chain.md`](subsystems/gate-chain.md).

| Gate | Blocks | Prevents | Passing |
|---|---|---|---|
| 1. `block_branch_ops` | `checkout`/`switch`/`stash`/`reset`/`rebase`/`restore`/`clean`, branch delete, bulk `add`, `commit -a` | Wiping a peer's uncommitted work with a state-changing git verb | 3563 |
| 1b. `block_head_overwrite` | `git show <ref>:<path> > <path>` and the `cat-file` form | Lesson 3: git used as a read-only source to overwrite the working tree | 145 |
| 1c. `block_gcloud_identity` | `gcloud config set account`, `auth login`, ADC overwrites | One agent re-identifying every other session's `gcloud` calls (account and ADC are machine-wide) | 1205 |
| 2. `block_unscoped_commit` | The bulk-add and `commit -a` shapes again, as a second check | Sweeping unrelated files into one commit | 166 |
| 3. `check_staged_scope` | A commit with no `-- <pathspec>`, or a whole-tree pathspec | "Commit everything" disguised as a pathspec | 212 |
| 3b. `precommit_review_gate` | A commit whose exact content has no recorded review, or unresolved blockers | Lesson 6: a review reported but never performed | no count: 1 of its tests fails in the clean layout |
| 3c. `dirty_precommit_config` | A pathspec commit while `.pre-commit-config.yaml` is dirty | A doomed commit that burns a commit-mutex claim before failing | in `test_pretooluse_bash.py` (1081) |
| 4. `file_claims` | A commit whose paths, or repo commit slot, a live peer holds | Overlapping commits and the shared stash window | 144 |
| 5. `gh_issue_close_gate` | `gh issue close` citing a fabricated sha or a deploy that did not happen | Closing an issue as fixed when it was not | 154 |
| 5b. `protected_board_guard` | Adding an item to a board listed in `knowledge/protected_boards.json` | Writing into a board reserved for another system | 77 |
| 6. `churn_tracker` | Nothing; observer | Paths landing changes without clean review, made measurable | 98 |
| T1. `model_pin_gate` (+ `record_model_exception`, which mints the single-use token it accepts) | A dispatch off its pinned model with no exception, or with no model at all | Lesson 23: the expensive model leaking into every sub-agent; a downgrade justified only by the caller's own say-so | 64 + 32 |
| T2. `agent_budget` gate | Fan-out beyond the rate-limit budget; blocks only with `CSA_PACER=1` and enforcement on, otherwise it only counts | A synchronized dispatch burst tripping the provider's rate limit | no count: its test file is kept private by rule |
| `pretooluse_task` | Nothing itself; runs T1, then T2, and fails open on its own error | A crashing dispatcher wedging every sub-agent call | 22 (and 5 expected failures) |
| `workflow_model_gate` | A `Workflow` call whose `agent()` sites name no `model:` | Workflow legs inherit the session model and bypass T1 and T2 | no count: 1 of its tests fails in the clean layout |

## Status and caveats: known gaps

- **The hook gates block nothing until you enable enforcement.** The agent-router and obligation hooks (`agent_router.py`,
  `agent_router_path.sh`, `agent_obligations.py`) are not wired by default; wiring them is opt-in. The `permissions`
  rules in `settings.json` (its ask entries, and the force-push and token-printing denies) apply at once.
- **A push, a PR open and a merge are judged by their target, by gate 7 (`outward_action_gate`).** One into a
  protected branch, or one whose target gate 7 cannot read, asks (a deny in a subagent); one into a working branch
  raises no gate-7 ask. Gate 7 asks in log-only mode too, and `CSA_DISABLE_HOOKS=1` switches it off with the rest of
  the chain. Deploy is gated by `permissions.ask` and gate 7. The contract (`OPERATING_CONTRACT.md` section 4) sits
  beside both.
- **The gates catch agent mistakes, not an agent set on disabling them.** Gate 1b scans the raw text but treats
  single-quoted spans as literal, so it catches a wrapped `bash -c "…"` and misses `bash -c '…'`; 1c re-parses them,
  for gcloud only; gate 5 (`gh issue close`) does not look inside them either. Put the real boundary in review. This
  repo has not verified whether the client's `permissions` matcher looks inside `bash -c`, so do not rely on it for
  that.
- **The drift guard is opt-in.** `hooks/settings_drift_guard.py` restores `model` and `effortLevel` in `settings.json` to
  the last committed value at session start, and removes an uncommitted `modelSettings` block. The shipped
  `settings.json` does not wire it; add it as a `SessionStart` command hook. It needs `~/.claude` to be a git repo with
  `settings.json` committed, and it overrides a model you change on purpose.
- **`model_pin_gate` will surprise you on day one.** Under enforcement a dispatch with no `model` is denied when there is
  no agent file to take a pin from: the built-in `Explore` (capital E), `Plan`, `general-purpose` and any custom agent
  type you have not defined need an explicit `model`. Known gap: it also denies, rather than allows, a `Task` event with
  no parseable `tool_input`; strict-xfail cases in `hooks/tests/test_pretooluse_task.py` pin that.
- **Known failing tests in the clean layout.** In the clean layout of this repository's tree (2026-11-20,
  `python -m pytest hooks/tests` as `scripts/ci_layout.sh` runs it), `hooks/tests` gives 17,737 passed, 231 skipped,
  206 failed and 172 errors. They are not yet sorted into test defects and gaps in the layout. `tools/gtm/tests` gives
  707 passed, 7 skipped and 2 failed, both checking that a file is git-ignored; they fail because the layout's copy of
  `~/.claude` is not a git repository.
- **macOS-tested; Linux CI is planned.** The gate chain is plain Python and git and should run on Linux; the scheduled
  oversight pieces use `launchd`; Windows is untested.
- **Claude Code ships native equivalents for some of this** (`deliver`, `code-review`, `loop`, `schedule`; see
  [`skills-and-commands.md`](subsystems/skills-and-commands.md)). The git-level enforcement underneath them is
  the part we know of nothing built in providing.
