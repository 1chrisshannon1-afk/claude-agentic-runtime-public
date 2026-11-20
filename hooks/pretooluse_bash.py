#!/usr/bin/env python3
"""pretooluse_bash — the single PreToolUse:Bash dispatcher.

Consolidates the three formerly-separate Bash guards into ONE python spawn per
Bash tool call (the old wiring spawned block_branch_ops.py, block_unscoped_commit.py
AND check_staged_scope.py — three interpreter starts, ~135ms). This module reads
the hook event ONCE via _lib, then runs each gate's PURE decision function in a
fixed order; the FIRST gate that says BLOCK wins.

GATE ORDER (first block wins):
  1. block_branch_ops   — git state-mutations (checkout/switch/stash/reset/rebase/
                          restore/clean, branch -d/-D, bulk add, commit -a) + the
                          inline CSA_ALLOW_GIT_STATE_OPS tripwire. `worktree list/
                          prune/repair` and index-only `restore --staged` are
                          narrower carve-outs, not blanket-blocked (2026-08-28).
  1b. block_head_overwrite — `git show <ref>:<path> > <path>` / `git cat-file -p
                          <ref>:<path> > <path>` (or `>>`): a plain shell
                          redirect that overwrites a path with a historical git
                          blob READ FROM THAT SAME PATH. Added 2026-09-05 after
                          GH #nnnn, a real Sev-1 data-loss incident: an agent
                          ran exactly this shape to "restore formatting
                          sanity" and permanently destroyed uncommitted,
                          never-staged feature work with no git-recoverable
                          trace. NOT a `git` subcommand block (show/cat-file
                          are ordinary reads) — the destructive act is the
                          shell redirect using git only as the content
                          source, so gate 1's STATE_VERBS set correctly never
                          covers it. Narrow by design: a redirect to a
                          DIFFERENT path is allowed (legitimate diffing/
                          scratch-extraction). See block_head_overwrite.py's
                          module docstring for the full rationale and the
                          same escape-hatch/tripwire convention as gate 1.
  1c. block_gcloud_identity — TWO hazard classes sharing one module because
                          they share the same gcloud-tokenizing
                          infrastructure and this gate slot, not because
                          they're the same kind of bug (see
                          block_gcloud_identity.py's own module docstring):
                          (a) IDENTITY MUTATION — a Bash command that mutates
                          the MACHINE-WIDE ambient gcloud identity: `gcloud
                          config set account|core/account`, `gcloud config
                          configurations activate`, `gcloud auth
                          activate-service-account` (no scoping flag exists
                          for this verb), `gcloud auth application-default
                          login`, or `gcloud auth login` without
                          `--no-activate` — plus a shell redirect/cp/mv/tee
                          that writes
                          ~/.config/gcloud/application_default_credentials.json
                          directly. Added 2026-09-13 (#nnnn): exactly like
                          the shared git working tree gates 1/1b protect,
                          gcloud's active account and the on-disk ADC file are
                          ONE machine-wide resource shared by every
                          concurrently-running agent session — mutating
                          either silently re-identifies every OTHER live
                          session's next gcloud/ADC-consuming call, with no
                          per-session isolation. ALLOWS the sanctioned
                          per-invocation scoping forms instead:
                          `gcloud --account=... <cmd>`,
                          `--impersonate-service-account=...`,
                          `CLOUDSDK_CORE_ACCOUNT=... gcloud <cmd>`, and
                          read-only verbs (`auth list`, `config get-value
                          account`). (b) UNMASKED SECRET-BEARING OUTPUT
                          (#nnnn, round 2 hardened
                          2026-09-24, fix round hardened further the same
                          day, round 4 fix round hardened again — see below)
                          — a `scheduler jobs`/`run services`/`run jobs`/
                          `run revisions`/`run jobs executions` (`tasks`)/
                          `run worker-pools`[`/revisions`]/`run
                          configurations`/`functions` `describe`, `list`, or
                          (for `functions` only) `deploy` whose `--format` is
                          not a field-PROJECTION naming ONLY leaf fields on
                          that resource family's allowlist (a fail-closed
                          ALLOWLIST of known-safe leaves, not a "doesn't look
                          unsafe" blocklist — a parent key like
                          `httpTarget`/`spec` is denied even though its own
                          name looks benign, since gcloud prints its whole
                          subtree); also denies `--flags-file` and 2+
                          `--format` tokens on those verbs. Denies
                          `--log-http` (resolved per gcloud's own
                          LAST-FLAG-WINS semantics — `--log-http=false`/
                          `=no`/`=0`/`--no-log-http` do NOT deny) or
                          `CLOUDSDK_CORE_LOG_HTTP` resolving ACTIVE (an
                          `unset`/`env -u` mitigation form does NOT deny —
                          P3-2, round 4 fix round) on a command that
                          ACTUALLY INVOKES gcloud somewhere (top-level OR
                          nested inside a `bash -c`/`eval` argument, a
                          heredoc body fed to a shell interpreter, or a
                          `$(...)`/backtick command substitution — B2, round
                          4 fix round; a bare text mention with no real
                          invocation anywhere is never denied) on EVERY
                          gcloud verb (leaks the full HTTP response to
                          stderr regardless of `--format`), plus `gcloud
                          config set log_http|core/log_http` (the
                          PERSISTENT, machine-wide route to the identical
                          leak) and, defensively (P3-1, unverified as
                          exploitable on the currently-installed SDK),
                          `gcloud config set format|core/format` /
                          `CLOUDSDK_CORE_FORMAT` (same resolution/mitigation
                          rules as the log-http pair). A GROUP-LEVEL flag
                          before the verb on any `run` command (`--region`,
                          `--platform`, `--cluster`, `--cluster-location`,
                          `--context`, `--kubeconfig`) can no longer hide the
                          verb path from this gate (B1, round 4 fix round).
                          Deny reason strings: `describe-unmasked-format`,
                          `list-unmasked-format`, `describe-multiple-format`,
                          `list-multiple-format`, `describe-flags-file`,
                          `list-flags-file`, `log-http-leaks-response`,
                          `config-set-log-http`, `config-set-format`,
                          `format-env-override`, `run-path-too-ambiguous`
                          (round 6/7 -- a `run` describe/list whose path
                          reading is too ambiguous, from too many
                          space-separated unrecognized flags, to safely
                          enumerate; never fires for a non-describe/list
                          `run` verb like `deploy`/`update`/`execute`
                          regardless of flag count, round 7). Same
                          escape-hatch/inline-tripwire convention and
                          fail-closed-on-parse-ambiguity posture as gate 1
                          for both classes. See block_gcloud_identity.py's
                          module docstring for the full rationale.
  1d. block_process_env_listing — added 2026-10-22 (OtherApp #nnnn); extended 2026-10-25 (OtherApp #nnnn):
                          a sub-row in gate 1c's slot (both deny a read that prints a secret), not
                          counted separately. Denies `pgrep` with -l and -f (or -a /
                          --list-full), `ps -E` or a BSD-style `e`/`E` option, and a
                          /proc/<pid>/environ read: each prints a process's
                          environment, which for a child of a
                          with-secret wrapper is the secret itself. Also denies a PATTERN KILL
                          (the fleet rule is "kill only PIDs you started"): the `pkill` /
                          `killall` / `killall5` shapes it can read, a `kill` whose pids come
                          from a pgrep/pidof/pkill/ps/lsof substitution or an xargs pipeline,
                          and `kill` of PID -1 (see the module docstring for what it reads
                          and what it does not). Allows `kill <pid>`, `kill $pid`, `kill -- -<pgid>`,
                          `kill -0`, `kill -l`. git_state=False
                          (no hatch); a fault fails closed only on a matching raw
                          shape. See block_process_env_listing.py.
  2. block_unscoped_commit — bulk/unscoped `git add`/`git commit -a` (a subset of
                          gate 1, kept for its distinct operator message).
  2b. block_commit_wrapper — added 2026-10-22 (GH OtherApp #nnnn, probe P4): denies a Bash command
                          that RUNS scripts/safe_commit.py (a Python interpreter
                          whose script is safe_commit.py or whose `-m` module is
                          `[pkg.]safe_commit`, also nested in `bash -c`/`eval`/a
                          shell heredoc, or the script executed directly). That
                          wrapper spawns git itself, so the command the hook sees
                          never matches bash_gate.sh's substring arms or the git
                          tokenizer: gates 3, 3b, 3c and 4 were skipped and no
                          enforcement row was written. Reading or testing the
                          file (cat, grep, `-m pytest .../test_safe_commit.py`)
                          is allowed. Deny id `commit-wrapper-bypass`; logs under
                          its own `block_commit_wrapper` label; git_state=False
                          (no CSA_ALLOW_GIT_STATE_OPS hatch) and no per-gate
                          lever (CSA_DISABLE_HOOKS=1 is the master switch; not
                          enforcing -> would-block row only). See
                          _commit_wrapper_block.
  2b'. commit_cwd_resolver — gate 2b's neighbour (#nnnn part a; not a numbered gate):
                          a writing `git commit` whose directory the command text
                          does not name ($VAR/backtick/~user in `cd`, `env -C`,
                          `sudo -D` or `git -C`; `cd X; git commit`, where the cd
                          may have failed; two commits in two places; nesting
                          past the bound; a directory the command moved the
                          commit to that is no git repository) is denied `unresolvable-commit-cwd`
                          before gates 3, 3b and 4 resolve a repo from it
                          (_lib.resolve_git_cwd). git_state=False (no hatch);
                          recording a review does not clear it. See
                          _unresolvable_cwd_block.
  2c. land_door_gate    — added 2026-10 (lane local-land plan, Phase 4 item 3): ONE DOOR FOR LANDING.
                          Only in a repo whose lane manifest says `lane.land_mode: "local_merge"`:
                          in the MAIN tree (git-dir == git-common-dir) denies typed `git merge`
                          (not `--abort`/`--quit`), `git pull`, `git revert -m`, `git read-tree`
                          with -u/-m/--reset, `git update-ref` on `refs/heads/<lane.base_ref>` (or
                          HEAD, or the --stdin form), `git commit-tree` and `git symbolic-ref HEAD
                          <ref>` with "use lane.sh land, or do it in a lane"; a lane worktree may
                          `git merge`; `git merge --continue` is denied in EVERY tree of the repo
                          ("finish with git commit so gate 3b reviews it"). `lane.sh` stays exempt
                          because the hook sees only its own command line. pr-mode repos, repos
                          with no land_mode key and repos with no readable manifest are unchanged.
                          Fails CLOSED on its own error inside a local_merge repo
                          (`gate-internal-error:<ExceptionType>`); git_state=False (no
                          git-state escape hatch); lever CSA_NO_LAND_DOOR=1 in the hook's own
                          env. Logs under its own `land_door_gate` label. See land_door_gate.py.
  3. check_staged_scope — MANDATORY path-scoped commits: every writing `git
                          commit` segment must carry an explicit, non-bulk
                          `-- <pathspec>` (exemptions: mid-merge/cherry-pick/
                          revert/rebase, --allow-empty, CSA_NO_REQUIRE_PATHSPEC=1)
                          — then inspects that pathspec (or, when exempted,
                          the ACTUAL git index) and blocks a commit that would
                          sweep files outside scope. See check_staged_scope.py's
                          module docstring for the full per-segment spec.
  3b. precommit_review_gate — REVIEW BEFORE THE COMMIT (added 2026-08-19 on
                          operator direction: "it shouldn't run after the
                          commit, it should run before the commit"). Denies a
                          `git commit` whose exact pending content — the digest
                          of `git diff HEAD -- <pathspec>` plus any untracked
                          paths named — has no code review on record, or whose
                          recorded review reported unresolved blockers. Cleared
                          with `record_review.py --pre-commit`. Ordered BEFORE
                          gate 4 deliberately: a review-denied commit must not
                          park the per-worktree commit mutex and stall every other
                          agent. Fails OPEN on any error; per-gate rollback
                          lever CSA_NO_PRECOMMIT_REVIEW=1. Replaces the retired
                          post-commit Stop gate (task_completion_gate).
  3c. dirty_precommit_config — NEW (#nnnn item 3, 2026-08-30): denies a
                          PATHSPEC commit fast when this repo's own
                          `.pre-commit-config.yaml` has uncommitted changes
                          (working tree differs from HEAD, staged or not).
                          `git commit -- <pathspec>` builds a TEMPORARY index
                          from HEAD plus only the named paths; pre-commit then
                          diffs the working tree against THAT temp index, so a
                          dirty config is guaranteed to fail pre-commit's own
                          config-staleness check regardless of whether it was
                          ever `git add`-ed. Ordered BEFORE gate 4 specifically
                          so this entirely predictable, always-doomed failure
                          never takes a file_claims claim (or the per-worktree
                          commit mutex) it would then have to leak — #nnnn
                          measured 8 burned commit attempts one night from
                          exactly this ordering. Scoped to pathspec commits
                          only (see _declared_pathspec) — a pathspec-less
                          commit stages/commits the real index via pre-commit's
                          own stash cycle instead, which is a DIFFERENT,
                          unrelated hazard (see #nnnn, not fixed by this
                          gate). EXEMPT (BLOCKER 1 fix, Opus review 2026-08-30)
                          when the commit's OWN pathspec already names the
                          config (normalized via prg.normalize_paths, same as
                          gate 3b — a bare string compare misses `./`-prefixed
                          and absolute spellings): that commit's temp index
                          carries the config's fresh content, so pre-commit
                          would actually succeed. WHEN NOT EXEMPT, recovery is
                          a THREE-step chain (round-3 correction — a bare
                          config-only commit is ITSELF denied by gate 3b, since
                          a dirty config's own diff by definition has no
                          recorded review yet): (1) review the config diff and
                          record it — `record_review.py <repo> --pre-commit
                          --clean --paths .pre-commit-config.yaml`; (2) `git
                          commit -m "chore: sync pre-commit config" --
                          .pre-commit-config.yaml`; (3) retry the original
                          commit. Without this chain there is NO sanctioned
                          recovery at all: restore/checkout is gate-1-blocked,
                          add+pathspec-less-commit still needs gate 3's
                          pathspec, gate 3b denies a bare config-only commit
                          for want of a review, and this gate has no escape
                          hatch (git_state=False). Logs under its own
                          `dirty_precommit_config` hook label, not this
                          dispatcher's — matching every sibling gate's
                          convention. Fails OPEN on any error (unresolved
                          repo, `git diff` failure/timeout, no HEAD yet); a
                          non-default pre-commit config path (`pre-commit -c
                          other.yaml`) gets no protection from this gate either
                          — also a fail-open, not a gap this gate claims to
                          cover; see _precommit_config_dirty's own docstring
                          for three further documented-not-fixed fail-open
                          gaps (glob pathspec, symlink spelling, compound-
                          segment granularity). Per-gate rollback lever:
                          CSA_NO_DIRTY_CONFIG_GATE=1.
  4. file_claims        — checks the commit's target paths against every OTHER
                          live agent's claim (~/.claude/.file_claims/); overlap
                          means another agent's in-flight work is contested.
                          ALSO claims a synthetic per-worktree commit-mutex token
                          (file_claims.mutex_token) alongside the real paths
                          whenever a real repo toplevel resolved and the mutex
                          is enabled (CSA_NO_COMMIT_MUTEX unset) — this is what
                          makes "one commit in flight per worktree toplevel"
                          mechanical (the token is prefix-matched: a main-tree
                          commit contests every commit in a lane nested under
                          <repo>/.claude/worktrees/, two such lanes do not), on top of the pre-existing path-overlap
                          contest. LOG-ONLY mode does one non-blocking
                          check-and-claim (never delays a commit); enforcing()
                          mode polls (bounded, jittered) before blocking. See
                          file_claims.py's module docstring for why this design
                          cannot deadlock (only bounded livelock, which the
                          bound terminates) and for the commit-mutex's own
                          documented bounds (TTL self-heal, long-command race).
  5. gh_issue_close_gate — ORTHOGONAL to gates 1-4/3b/6 (those are all `git commit`-
                          shaped triggers; this one fires ONLY for a `gh issue
                          close ...` command, so it can never collide with them
                          on the same segment). Refuses a fabricated-resolution
                          close (no real commit cited, or a cited commit that
                          doesn't exist) and, when the close's own text makes a
                          deploy-status claim ("deployed to prod" / "on
                          staging"), additionally refuses one whose cited
                          commit hasn't actually reached that claim's target
                          ref. Reuses gh_issue_close_gate.decide() verbatim —
                          see that module's own docstring for the full spec.
  5b. protected_board_guard — NEW 2026-09-14 (operator directive, GH #nnnn).
                          ORTHOGONAL to every other gate (fires on a `gh
                          project item-add|item-create`, a `gh api graphql`
                          add-item/draft-issue mutation, a `gh issue|pr
                          create/edit --project|--add-project`, or a
                          `gh_issue.sh --project` invocation — never a `git
                          commit` or a `gh issue close`). Denies an attempt
                          to ADD an item to a board listed in
                          `knowledge/protected_boards.json` — the customer
                          support-ticket board is the first entry, since only
                          the SaaS support-ticket mirror may write there, no
                          agent ever. Reads/edits of an EXISTING item on a
                          protected board (`item-edit`, field updates) are
                          NOT blocked — only item CREATION. Fails OPEN when
                          the registry is missing/unparseable/empty. See
                          protected_board_guard.py's own docstring for the
                          full per-shape spec.
  6. churn_tracker      — PURE OBSERVER, reached only when gates 1-5/5b did NOT
                          block: records this commit's target paths + current
                          HEAD (~/.claude/.churn/) and, when a path crosses the
                          configured commits-without-a-clean-review threshold
                          within the configured window, LOGS a "churn-flagged"
                          decision. NEVER returns a _Block and has NO
                          enforcing()-gated hard-block path at all (v1) — it
                          cannot affect this or any other gate's outcome.
  7. outward_action_gate — ASK (a DENY in a subagent) for outward / irreversible actions
                          (push, PR create/merge, deploy, gcloud identity, wrapper
                          scripts; P1.3). Ordered AFTER every deny gate: it runs
                          whenever no deny was actually emitted (a log-only
                          would-block and an escape-allowed block print no deny,
                          so it still applies; a gate-1/1c one is itself an ask
                          reason, #nnnn). See its own docstring.
  8. write_gate_bash    — ASK (a DENY in a subagent) when a Bash command writes a governed
                          path (memory, every CLAUDE.md, agent/rule/standards docs,
                          skills, primers, settings; knowledge/write_gate_paths.json;
                          P6). INACTIVE unless the marker ~/.claude/.write_gate_on
                          exists. Evaluated EVEN WHEN gate 7 asks: one ask then names
                          both reasons (approving a push must not silently approve a
                          governed write). Gates 7, 8 and 9 share one JSON object per
                          hook run. See write_gate_bash.py's docstring for the
                          detected forms and the stated residual hole.

  9. rm_scratch_gate    — Opt-in by marker ~/.claude/.rm_gate_on (approved on 2026-10-22; while it exists the
                          two settings rm rules are removed, removing it requires restoring them). ASK for a
                          recursive `rm` unless every operand is provably strictly inside /tmp/<x>,
                          /private/tmp/<x>, $TMPDIR/<x> or this session's own claude-* folder
                          (conservative allowlist; anything unprovable, or an exception, asks).
                          Shares the gate 7/8 ask object. In a subagent (event has agent_id)
                          every ask from gates 7/8/9 becomes a deny with the same reason.
                          See rm_scratch_gate.py.

  issue_create_observer — PURE OBSERVER (#nnnn, master plan
                          WS1 Phase D — observer-first), called UNCONDITIONALLY
                          and FIRST in resolve_block(), independent of every
                          numbered gate above: has no block-shaped return value
                          at all, so ordering relative to "first block wins"
                          is immaterial to its own outcome. For a `gh issue
                          create ...` that bypassed this runtime's own
                          `gh_issue.sh` helper, logs "bare-issue-create"; for a
                          `gh_issue.sh create ...` missing `--priority` or a
                          type/area:/difficulty: label class, logs
                          "create-missing-triage-would-deny". Imported
                          DEFENSIVELY (`try/except` -> `ico = None` on any
                          import failure) so a missing/broken observer module
                          can never fail this WHOLE dispatcher open — see
                          _issue_create_observe's own docstring.

POLICY (identical to the three modules it replaces — all delegated to their code):
  * CSA_DISABLE_HOOKS=1  master OFF — no-op allow before anything else.
  * LOG-ONLY by default: a would-block is logged (and not denied) unless _lib.enforcing()
    resolves ON, at which point the canonical PreToolUse deny is EMITTED.
    A gate-1/1c block that prints no deny (log-only, or the escape) still asks in the main session and is denied in a subagent (#nnnn); a gate-1b/2 block passes.
  * A deny is ALWAYS via the JSON object, NEVER via a nonzero exit code (exit 0 always).
  * Escape hatch: CSA_ALLOW_GIT_STATE_OPS=1 in the hook's OWN process env lets a
    git-state block (gate 1 / gate 1b / gate 1c / gate 2) past the DENY (a gate-1/1c
    block then asks, or is denied in a subagent; #nnnn) — but the INLINE
    tripwire (a command STRING that itself contains the var) is never escapable.
    This escape/tripwire behavior is delegated to each gate's own module (each
    decision() flags the tripwire independently; block_branch_ops.ESCAPE_VAR /
    block_head_overwrite's own reuse / block_gcloud_identity.ESCAPE_VAR all name
    the identical literal, so an operator never needs to remember more than one
    var). The check_staged_scope gate has no escape hatch, exactly as before.
  * Parse-ambiguity fails CLOSED via block_branch_ops (an untokenizable git segment)
    and block_gcloud_identity (an untokenizable gcloud segment), or a malformed
    JSON payload that mentions a git or gcloud token.

Per-gate rollback levers (each disables ONLY its own gate, never the others — the
module's standing pattern, one per gate that can independently wedge a commit):
  * gate 2b — none (only the CSA_DISABLE_HOOKS=1 master switch; GH OtherApp #nnnn)
  * gate 2c — CSA_NO_LAND_DOOR=1         (land_door_gate.py; read from the hook's OWN environment)
  * gate 3  — CSA_NO_REQUIRE_PATHSPEC=1  (check_staged_scope.py)
  * gate 3b — CSA_NO_PRECOMMIT_REVIEW=1  (precommit_review_gate.py)
  * gate 3c — CSA_NO_DIRTY_CONFIG_GATE=1 (this module — see
    _dirty_precommit_config_block)
  * gate 4  — CSA_NO_COMMIT_MUTEX=1      (file_claims.py; real path-scoped
    claims are unaffected, only the per-worktree commit-mutex is disabled)
  * gate 7  — CSA_NO_OUTWARD_ASK=1       (this module — see _ask_gates; main-session ask only: a subagent is
    still denied, and the gate-7 / gate-chain fail-safes and gate-1 silent-state asks are unaffected)
  * gate 8  — CSA_NO_WRITE_GATE=1 or removing ~/.claude/.write_gate_on
    (write_gate.py; OPERATOR-ONLY switches, and a removed marker is announced
    at the next SessionStart by write_gate_report.py)

Never raises out to the caller: a crashing dispatcher must never break the agent, so
every unexpected error degrades to ALLOW (exit 0, no deny).

EXCEPTION (knowledge/contract/07_git_discipline_hard_enforced.md, gates 1-2 "deny ... on their
own error -- fail-closed"): an internal error inside gate 1's decision() / gate 2's decide() is a
BLOCK with reason "gate-internal-error:<ExceptionType>", and a fault of the shared tokenizer
(_lib.git_segments) on a command that mentions git is a BLOCK with reason
"tokenizer-error-with-git". Both are git_state blocks (the operator escape hatch
applies) and carry a guard-fault remediation message (_gate_fault_message). Gate 2b
(block_commit_wrapper) fails closed the same way on its own error, with the same
"gate-internal-error:<ExceptionType>" reason, but as a git_state=False block (no escape
hatch; only the kill switch). Errors raised anywhere else -- including resolve_block()'s
own blanket try/except, which stays fail-open chain-wide (tracked on GH #nnnn) -- still
degrade to ALLOW. Spec: docs/subsystems/gate-chain.md "Fail-closed vs. fail-open".
"""

from __future__ import annotations

import os
import re
import shlex
import subprocess
import sys

_HOOKS_DIR = os.path.dirname(os.path.abspath(__file__))
if _HOOKS_DIR not in sys.path:
    sys.path.insert(0, _HOOKS_DIR)

import _lib  # noqa: E402  (import after sys.path shim, mirroring the other hooks)
import block_branch_ops as bbo  # noqa: E402
import block_gcloud_identity as bgi  # noqa: E402
import block_head_overwrite as bho  # noqa: E402
import block_unscoped_commit as buc  # noqa: E402
import check_staged_scope as css  # noqa: E402
import churn_tracker as ct  # noqa: E402
import file_claims as fc  # noqa: E402
import gh_issue_close_gate as gicg  # noqa: E402
import precommit_review_gate as prg  # noqa: E402
import protected_board_guard as pbg  # noqa: E402

# issue_create_observer is imported DEFENSIVELY (fix-round 1, finding 4):
# every OTHER import above is UNGUARDED, which is a pre-existing class this
# module already accepts (a missing/broken sibling module crashes this
# dispatcher's own top-level `import` before main() ever runs, and Python
# itself then reports an ImportError that the harness treats as a hook
# CRASH — under the harness's own fail-open convention for a crashing hook,
# that means EVERY gate in this whole dispatcher silently fails open, not
# just the one broken import). That pre-existing exposure is not widened
# here — this is a NEW import this fix-round adds, so it gets its own
# guard rather than trusting the pattern is safe merely because five other
# modules already use it unguarded. `ico` is None when the module is
# missing or itself raises on import; `_issue_create_observe` checks for
# that and no-ops rather than ever touching a None `ico`.
try:
    import issue_create_observer as ico  # noqa: E402
except Exception:
    ico = None

# Gate 1d (OtherApp #nnnn) is imported under the same guard: a missing or broken module disarms that one gate
# (`_process_env_listing_block` returns None) instead of crashing the dispatcher and failing every gate open.
try:
    import block_process_env_listing as bpel  # noqa: E402
except Exception:
    bpel = None

# Gate 2c (the land door) is imported under the same guard: a missing or broken module disarms that one gate
# (`_land_door_block` returns None) instead of crashing the dispatcher and failing every gate open.
try:
    import land_door_gate as ldg  # noqa: E402
except Exception:
    ldg = None

HOOK_NAME = "pretooluse_bash"

# The escape var an agent must never smuggle inline — reused from block_branch_ops
# so the tripwire literal is defined in exactly one place.
_ESCAPE_VAR = bbo.ESCAPE_VAR


class _Block:
    """A resolved block from one gate: which hook, the audit reason, the operator
    message to emit under enforcement, and whether the escape hatch may rescue it.

    `git_state` is True for gate 1/gate 2 (git state-mutations, escapable via the
    OWN-env CSA_ALLOW_GIT_STATE_OPS) and False for gate 3 (index-scope, never
    escapable — matching check_staged_scope's original behavior).
    """

    __slots__ = ("hook", "reason", "message", "git_state")

    def __init__(self, hook: str, reason: str, message: str, *, git_state: bool):
        self.hook = hook
        self.reason = reason
        self.message = message
        self.git_state = git_state


def _is_gate_fault(reason: str) -> bool:
    """True iff `reason` says gates 1/2 themselves failed (not that the command is
    forbidden): a decision-core exception (`gate-internal-error:<ExceptionType>`) or
    a tokenizer fault on a git-mentioning command (`tokenizer-error-with-git`)."""
    return reason == _lib.TOKENIZER_ERROR_REASON or reason.startswith(
        (
            bbo.INTERNAL_ERROR_REASON + ":",
            buc.INTERNAL_ERROR_REASON + ":",
            COMMIT_WRAPPER_INTERNAL_ERROR_REASON + ":",
        )
    )


def _gate_fault_message(hook: str, reason: str, *, escape_hatch: bool = True) -> str:
    """Deny text for a guard-fault reason. The generic "reserved for the operator"
    wording would be wrong here (the command may be perfectly legitimate -- the guard
    is what is broken), so name the fault and the one useful next step instead.

    `escape_hatch=False` is for a gate whose block the git-state escape marker does NOT
    rescue (gate 2b): the recovery sentence then names only the global kill switch."""
    recovery = (
        "the operator escape marker in the hook's own environment, or the global kill switch"
        if escape_hatch
        else "the global kill switch (this gate has no escape marker)"
    )
    return (
        f"{hook}: blocked ({reason}) because the guard itself failed while evaluating "
        "this command; this is a fault in the guard, not a forbidden git command. "
        "REMEDIATION: retry the identical command once; if it denies again with the "
        "same reason, stop and report the exception type (the text after the colon in "
        "the reason, or 'tokenizer-error-with-git') to the operator instead of "
        f"rewording the command to get past the guard. Recovery is operator-only: {recovery}. "
        "See ~/.claude/.enforcement/log.jsonl."
    )


# A heredoc opener: `<<`, `<<-`, `<<WORD`, `<<'WORD'`, `<<"WORD"` (never the here-string `<<<`). An arithmetic shift
# with a digit operand (`1<<2`) never matches, because the operand does not start like a delimiter; one with a NAME
# operand (`x<<y`) can match, which only changes the wording of a denial that was already going to happen.
_HEREDOC_OPENER_RE = re.compile(r"(?<!<)<<(?!<)-?[ \t]*(?:'[^'\n]*'|\"[^\"\n]*\"|\\?[A-Za-z_])")
# The quoted-delimiter form _lib treats as a literal-body heredoc: _lib drops that body before tokenizing, so the body
# cannot be what made the command untokenizable. Same shape as _lib._HEREDOC_OPEN_RE's quoted branch.
_HEREDOC_LITERAL_RE = re.compile(r"<<-?[ \t]*(['\"])[A-Za-z_][A-Za-z0-9_]*\1(?=[\s;&|`<>()]|$)")


def _heredoc_body_may_be_cause(command: str) -> bool | None:
    """None when the command has no heredoc opener; True when some heredoc body is shell-parsed (unquoted delimiter,
    or a quote form _lib does not arm), so it may be the cause; False when every heredoc has a literal body."""
    openers = list(_HEREDOC_OPENER_RE.finditer(command))
    if not openers:
        return None
    return any(_HEREDOC_LITERAL_RE.match(command, m.start()) is None for m in openers)


def _glob_qualifier_remediation() -> str:
    """The one next step for a command denied as `zsh-glob-qualifier-code` (#nnnn part a, round 8, B1): a glob qualifier
    list with an `e` or `+` qualifier (`*(e:'cd T':)`, `a.py(e{cd T})`, `*(+func)`) runs shell code in the current shell
    while the filename is generated. The gates cannot read that code, so a command that also names git is opaque."""
    return (
        "REMEDIATION: " + _lib.CODE_QUALIFIER_TEXT + ". A zsh glob qualifier list holding e (e:cmd:, e{cmd}, e'cmd') or "
        "+ (+func), a letter built by $x or quoted, or a variable glob-expanded under GLOB_SUBST (${~x}, $~x, setopt globsubst), runs its code in the current shell during filename generation, and the gates cannot read it, so a "
        "command that also names git is refused as a whole. Quote the glob, or move the git step into a Bash call of "
        "its own that has no such qualifier (a plain qualifier such as *(.), *(N) or *(/om[1,3]) is fine)."
    )


def _branch_ops_block(command: str) -> _Block | None:
    """Gate 1: run block_branch_ops' PURE decision(); return a _Block or None."""
    block, reason = bbo.decision(command)
    if not block:
        return None
    if _is_gate_fault(reason):
        return _Block(
            bbo.HOOK_NAME, reason, _gate_fault_message(bbo.HOOK_NAME, reason), git_state=True
        )
    message = (
        "block_branch_ops: blocked git state-mutation ("
        + reason
        + "). This op is reserved for the operator. "
        "See ~/.claude/.enforcement/log.jsonl."
    )
    if reason == "untokenizable-segment-with-git":
        # AA-0051 remediation (#nnnn item 3, 2026-08-30): this reason
        # means a git-mentioning segment could not be tokenized unambiguously
        # at all -- unlike every other reason here, it is NOT a forbidden
        # state-verb, so the generic "reserved for the operator" text above
        # is actively misleading for this one case. Give the agent an actual
        # next step instead of leaving it to re-issue the identical broken
        # text and get denied again. Scoped to ONLY this reason -- every
        # other blocked reason (state-verb-forbidden, inline-escape-var-
        # forbidden, ...) must NOT gain this line, or it becomes noise on
        # the ~3,700 other denials/30d that have nothing to do with parsing.
        body_cause = _heredoc_body_may_be_cause(command)
        if body_cause:
            # GH #nnnn: when the command appears to hold an unquoted heredoc, a body that
            # names git commands (often in backticks) is a likely trigger. The opener
            # regex runs over the raw command, so a `<<WORD` inside a quoted string or
            # comment, or a real heredoc whose body is not the cause, also lands here;
            # the wording is therefore hedged and keeps the unmatched-quote advice as a
            # fallback. Wording only; whether to deny is #nnnn.
            message += (
                " REMEDIATION: this is a shell-tokenization failure, not a "
                "forbidden git command. The command appears to contain an "
                "unquoted heredoc, and a heredoc body that names git commands "
                "(for example describing them in backticks) is a common "
                "trigger. A fix is to quote the delimiter (<<'EOF'), so the "
                "body is taken literally; note that this turns off $VAR and "
                "$(...) expansion in the body, so do not use it if the body "
                "relies on expansion. Alternatively write the text to a file "
                "with a file-write tool, then pass it with command "
                "substitution of that file. If there is no such heredoc, or "
                "quoting its delimiter does not clear the deny, look elsewhere "
                "in the command for an unmatched quote or a trailing backslash "
                "line-continuation and rewrite that part with balanced quotes. "
                "Resubmitting the same text will deny again every time."
            )
        elif body_cause is False:
            message += (
                " REMEDIATION: this is a shell-tokenization failure, not a "
                "forbidden git command. Any heredoc here appears to have a "
                "quoted delimiter, so a heredoc body is literal text and is "
                "not the cause; look elsewhere in the command for an unmatched quote or a "
                "trailing backslash line-continuation, and rewrite that part "
                "with balanced quotes. Resubmitting the exact same command "
                "will deny again every time."
            )
        else:
            message += (
                " REMEDIATION: this is a shell-tokenization failure, not a "
                "forbidden git command -- the segment could not be split into "
                "arguments cleanly (commonly an unmatched quote or a trailing "
                "backslash line-continuation). Rewrite the git command as a "
                "single line with balanced quotes and retry; resubmitting the "
                "exact same unparseable text will deny again every time."
            )
    if reason == _lib.CODE_QUALIFIER_REASON:
        message += " " + _glob_qualifier_remediation()
    return _Block(
        bbo.HOOK_NAME,
        reason,
        message,
        git_state=True,
    )


def _head_overwrite_block(ev: dict) -> _Block | None:
    """Gate 1b: run block_head_overwrite's PURE decide(); return a _Block or
    None. Escapable via the SAME CSA_ALLOW_GIT_STATE_OPS var as gate 1 (this
    is the same class of operator-only git-safety override), so git_state
    is True here too — see block_head_overwrite.py's module docstring."""
    decision = bho.decide(ev)
    if not decision.block:
        return None
    message = (
        "block_head_overwrite: blocked a git show/cat-file read of a path "
        "redirected back onto that SAME path (" + decision.reason + "). This "
        "overwrites the working tree with historical content and "
        "PERMANENTLY DESTROYS any uncommitted/unstaged changes at that path "
        "with no git-recoverable trace (see GH #nnnn). If you need to "
        "inspect an old version, redirect to a DIFFERENT path (e.g. "
        "`git show HEAD:path/to/file > /tmp/file.bak`) or use `git diff -- "
        "<path>` to compare without overwriting anything. "
        "See ~/.claude/.enforcement/log.jsonl."
    )
    return _Block(
        bho.HOOK_NAME,
        decision.reason,
        message,
        git_state=True,
    )


def _gcloud_identity_block(command: str) -> _Block | None:
    """Gate 1c: run block_gcloud_identity's PURE decision(); return a _Block or
    None. Escapable via the SAME CSA_ALLOW_GIT_STATE_OPS var as gates 1/1b/2
    (block_gcloud_identity.ESCAPE_VAR is that identical name, reused rather
    than a new one — see its module docstring: this is the same class of
    operator-only machine-state-mutation override), so git_state is True here
    too. Reuses block_gcloud_identity._message_for verbatim for the deny text
    so the message an agent actually sees can never drift from what that
    module's own tests assert against.

    `command` MUST be passed through to `_message_for` as its second
    positional argument (#nnnn round 3, round-3-review
    BLOCKER): `_message_for`'s `describe-unmasked-format` /
    `list-unmasked-format` / `describe-multiple-format` /
    `list-multiple-format` / `describe-flags-file` / `list-flags-file`
    branches re-derive the matched resource FAMILY via
    `_family_for_command(command)` to build a per-family safe --format hint
    (round 2, B6) -- called with no `command` (the bare `_message_for(reason)`
    shape this line used to have), `_family_for_command` always returns
    `None` and every one of those six branches silently falls back to the
    `scheduler-job` example (`table(name,schedule,state)`), which is wrong
    advice for the other 6 of 7 covered families and gets an agent that
    follows it denied AGAIN on retry. This is the ONLY caller in the
    codebase reached by every live enforcing gate-1c dispatch (`decision()`
    called from this module's own `resolve_block` function); a test that
    only calls `guard._message_for(reason, deny_command)` directly, as this
    module's own docstring construction does, never exercises this real
    call site and would not have caught the bug."""
    block, reason = bgi.decision(command)
    if not block:
        return None
    return _Block(
        bgi.HOOK_NAME,
        reason,
        bgi._message_for(reason, command),
        git_state=True,
    )


def _process_env_listing_block(command: str) -> _Block | None:
    """Gate 1d: run block_process_env_listing's PURE decision(); return a _Block or None (OtherApp #nnnn).
    A sub-row in gate 1c's slot (both deny a read that prints a secret), not counted separately, like 2b.
    git_state=False: no CSA_ALLOW_GIT_STATE_OPS hatch. None when the module failed to import."""
    if bpel is None:
        return None
    block, reason = bpel.decision(command)
    if not block:
        return None
    return _Block(bpel.HOOK_NAME, reason, bpel.message_for(reason), git_state=False)


def _unscoped_commit_block(ev: dict) -> _Block | None:
    """Gate 2: run block_unscoped_commit's PURE decide(); return a _Block or None."""
    decision = buc.decide(ev)
    if not decision.block:
        return None
    if _is_gate_fault(decision.reason):
        return _Block(
            buc.HOOK_NAME,
            decision.reason,
            _gate_fault_message(buc.HOOK_NAME, decision.reason),
            git_state=True,
        )
    if decision.reason == _lib.CODE_QUALIFIER_REASON:
        return _Block(
            buc.HOOK_NAME,
            decision.reason,
            f"{buc.HOOK_NAME}: blocked ({decision.reason}). {_glob_qualifier_remediation()} "
            "See ~/.claude/.enforcement/log.jsonl.",
            git_state=True,
        )
    return _Block(
        buc.HOOK_NAME,
        decision.reason,
        f"{buc.HOOK_NAME}: blocked bulk/unscoped git staging "
        f"({decision.reason}). Stage explicit paths (git add path/to/file) and "
        'commit with: git commit -m "..." -- <path> [<path>...]; -A/--all/-u/. '
        "and commit -a are reserved for the operator. "
        "See ~/.claude/.enforcement/log.jsonl.",
        git_state=True,
    )


# Gate 2b: block_commit_wrapper (GH OtherApp #nnnn). Its own hook label, like gate 3c's: this gate has no
# module of its own, so a distinct label keeps its ledger rows greppable apart from the dispatcher's.
COMMIT_WRAPPER_HOOK_NAME = "block_commit_wrapper"
COMMIT_WRAPPER_REASON = "commit-wrapper-bypass"
# A throw inside the 2b check is a guard fault, not a verdict: same reason family as gates 1 and 2
# ("gate-internal-error:<ExceptionType>"), so `_is_gate_fault` recognizes it.
COMMIT_WRAPPER_INTERNAL_ERROR_REASON = "gate-internal-error"

# This machine's volume is case-insensitive (APFS default; bash_gate.sh matches the write-gate paths with
# nocasematch for the same reason), so `Safe_Commit.py` opens and runs the wrapper: the script name, the
# interpreter name and the shell/pass-through program names match case-insensitively. A `-m <module>` does
# NOT: Python's import system checks case, so `-m Safe_Commit` is an ImportError, not an invocation.
_WRAPPER_SCRIPT_RE = re.compile(r"(?:^|/)safe_commit\.py$", re.IGNORECASE)
_WRAPPER_MODULE_RE = re.compile(r"^(?:\w+\.)*safe_commit$")
_PYTHON_INTERP_RE = re.compile(r"^(?:python(?:\d+(?:\.\d+)*)?|py)$", re.IGNORECASE)
# Untokenizable segment (unbalanced quote): same decision on the raw text, so a quoting fault never hides it.
# It cannot tell a script operand from a `-m` module, so it errs toward deny for a case-variant module too.
_WRAPPER_RAW_RE = re.compile(
    r"\b(?:python[\d.]*|py)(?:\s+-\S+)*\s+(?:\S*/)?(?:\w+\.)*safe_commit(?:\.py)?(?=\s|$|[;&|)])",
    re.IGNORECASE,
)
# `_WRAPPER_RAW_RE` for a body past the nesting limit: every outer `bash -c` level leaves its closing quote right
# after the name (`'python3 scripts/safe_commit.py'`), so a quote counts as the end of the name there too
# (#nnnn: a bare `python3 scripts/safe_commit.py` six or more levels down must still deny).
_WRAPPER_RAW_DEEP_RE = re.compile(
    r"\b(?:python[\d.]*|py)(?:\s+-\S+)*\s+(?:\S*/)?(?:\w+\.)*safe_commit(?:\.py)?(?=[\s;&|)'\"]|$)",
    re.IGNORECASE,
)
# The directly executed script (it carries a shebang and the exec bit) at a command position of raw text. Used
# only past the nesting limit, where the text is still quote-mangled by the levels above it, so a quote counts as
# a command-position boundary (`'scripts/safe_commit.py -m x'`); `cat scripts/safe_commit.py` still does not match.
_WRAPPER_RAW_EXEC_RE = re.compile(
    r"(?:^|[;&|({\n'\"])\s*(?:[\w.~-]*/)*safe_commit\.py(?=[\s;&|)'\"]|$)",
    re.IGNORECASE,
)
_PYTHON_VALUE_FLAGS = frozenset({"W", "X"})
# Python long options that take their value as the NEXT argv token (`--check-hash-based-pycs always`); the value
# is not the script operand.
_PYTHON_LONG_VALUE_OPTIONS = frozenset({"--check-hash-based-pycs"})


def _command_tokens(tokens: list[str]) -> list[str]:
    """Drop ENV=val prefixes, control words and pass-through programs (env, sudo, timeout, exec -a, ...) so
    tokens[0] is the program the shell would actually run: the shared `_lib.unwrap_command`, the same unwrap
    gates 1, 2 and 7 use (#nnnn)."""
    return _lib.unwrap_command(tokens)


def _python_runs_wrapper(args: list[str]) -> bool:
    """True iff a Python interpreter given `args` (argv after the interpreter) runs the commit wrapper: its
    script operand ends in safe_commit.py (case-insensitively), or `-m [pkg.]safe_commit` (case-sensitively).
    `-c` code and every other module/script (pytest, the wrapper's own test file) are not an invocation. A bare
    `--` ends option parsing, so the operand after it is the script; a long option that takes a value
    (`--check-hash-based-pycs <mode>`) does not leave that value as the script."""
    i = 0
    while i < len(args):
        a = args[i]
        if a.startswith("-") and not a.startswith("--") and len(a) > 1:
            for pos in range(1, len(a)):
                letter = a[pos]
                if letter == "c":
                    return False
                if letter == "m":
                    module = a[pos + 1 :] or (args[i + 1] if i + 1 < len(args) else "")
                    return bool(_WRAPPER_MODULE_RE.match(module))
                if letter in _PYTHON_VALUE_FLAGS:
                    if pos == len(a) - 1:
                        i += 1  # detached value (`-W ignore`): skip the next token too
                    break
            i += 1
            continue
        if a == "--":
            return i + 1 < len(args) and bool(_WRAPPER_SCRIPT_RE.search(args[i + 1]))
        if a.startswith("--"):
            i += 2 if a in _PYTHON_LONG_VALUE_OPTIONS else 1
            continue
        return bool(_WRAPPER_SCRIPT_RE.search(a))
    return False


def _invokes_commit_wrapper(command: str, _depth: int = 0) -> bool:
    """True iff `command` RUNS scripts/safe_commit.py (any segment, nested `bash -c`/`eval`/here-string/shell
    heredoc included): a Python interpreter (python, python3.x, py; after ENV=, `cd X &&`, env/sudo/...) whose
    script is safe_commit.py or whose `-m` module is `[pkg.]safe_commit`, or the script executed directly (it
    carries a shebang and the exec bit). Names match case-insensitively (case-insensitive volume), except the
    `-m` module. An unclosed shell-fed heredoc (or more heredoc openers than the extractor will scan) is
    ambiguous and counts as an invocation: the executed body cannot be read. Reading or testing the file (cat,
    grep, `-m pytest .../test_safe_commit.py`) is not an invocation. A nested body is read through the shared
    `_lib.nested_command` (a shell's `-c` body, `eval`, `xargs`) united with this gate's own extractors
    (here-strings, heredocs), and the `coproc NAME` of `coproc NAME { ...; }` is unwrapped like the other gates'
    (#nnnn). A body more than four levels down is not read segment by segment: it FAILS CLOSED on its raw
    text (a Python interpreter naming the wrapper, or the script at a command position). A dynamically built
    name (`safe_$(...)`), a pipe into a shell (`echo '...' | bash`), a quote-split name and launchers not
    unwrapped here (`uv run`) are out of reach, like every sibling gate's."""
    if not command or "safe_commit" not in command.lower():
        return False
    if _depth > 4:
        # Past the nesting limit this gate stops unwrapping; it must not stop DENYING. A body five levels down
        # that still runs the wrapper is read from its raw text rather than allowed unread (#nnnn).
        return bool(_WRAPPER_RAW_DEEP_RE.search(command) or _WRAPPER_RAW_EXEC_RE.search(command))
    for seg in _lib._split_segments(command):
        tokens = _lib._tokenize(seg)
        if tokens is None:
            if _WRAPPER_RAW_RE.search(seg):
                return True
            continue
        tokens = _command_tokens(tokens)
        if not tokens:
            continue
        prog = os.path.basename(tokens[0])
        if _WRAPPER_SCRIPT_RE.search(tokens[0]):
            return True
        if _PYTHON_INTERP_RE.match(prog):
            if _python_runs_wrapper(tokens[1:]):
                return True
            continue
        bodies: list[str | None] = []
        if prog.lower() in bgi._SHELL_INTERPRETER_BASENAMES:
            # bgi's extractors match the interpreter name case-sensitively; hand them the lower-cased name.
            shell_argv = [prog.lower(), *tokens[1:]]
            bodies = [bgi._extract_dash_c_body(shell_argv), bgi._extract_here_string_body(shell_argv)]
        elif prog == "eval":
            bodies = [bgi._extract_eval_body(tokens)]
        # The shared reader folds the launcher name and reads what bgi's extractors miss (`eval -- cmd`, a shell's
        # `-co <value>` group, xargs); the union keeps bgi's here-string reader.
        bodies.append(_lib.nested_command(tokens))
        if any(body and _invokes_commit_wrapper(body, _depth + 1) for body in bodies):
            return True
    heredoc_bodies, ambiguous = bgi._extract_shell_heredoc_bodies(command)
    if any(_invokes_commit_wrapper(b, _depth + 1) for b in heredoc_bodies):
        return True
    return ambiguous


def _commit_wrapper_block(command: str) -> _Block | None:
    """Gate 2b: deny a Bash command that invokes scripts/safe_commit.py (GH OtherApp #nnnn, probe P4).

    The wrapper commits without ever spawning `git` in the command the hook sees: bash_gate.sh's substring arms
    and the dispatcher's git tokenizer both miss it, so gates 3, 3b, 3c and 4 never ran and no enforcement row
    was written. Its two jobs are already covered (gate 4 is the per-worktree commit mutex; the Product snapshot
    hook scripts/hooks/precommit_snapshot.sh closes the pre-commit stash leak), so the fix is to refuse it as a
    commit path rather than re-implement the gates inside it. git_state=False: no CSA_ALLOW_GIT_STATE_OPS
    hatch; like gate 3c it logs under its own label and has no per-gate lever (CSA_DISABLE_HOOKS=1 is the
    master switch; not enforcing -> would-block row only).

    FAILS CLOSED on its own error (like gates 1 and 2, unlike every gate after them): a throw is caught HERE and
    becomes a block with reason `gate-internal-error:<ExceptionType>`. Left to propagate it would reach
    `resolve_block`'s blanket handler, which allows the command and skips gates 3 to 6 for every command that
    mentions safe_commit, an ordinary `git commit -- scripts/safe_commit.py` included."""
    try:
        invoked = _invokes_commit_wrapper(command)
    except Exception as exc:
        reason = f"{COMMIT_WRAPPER_INTERNAL_ERROR_REASON}:{type(exc).__name__}"
        return _Block(
            COMMIT_WRAPPER_HOOK_NAME,
            reason,
            _gate_fault_message(COMMIT_WRAPPER_HOOK_NAME, reason, escape_hatch=False),
            git_state=False,
        )
    if not invoked:
        return None
    return _Block(
        COMMIT_WRAPPER_HOOK_NAME,
        COMMIT_WRAPPER_REASON,
        f"{COMMIT_WRAPPER_HOOK_NAME}: blocked commit ({COMMIT_WRAPPER_REASON}). A commit made through "
        "scripts/safe_commit.py skips the pathspec-scope, pre-commit-review, dirty-config and claim gates "
        "(3, 3b, 3c, 4) and leaves no enforcement-log row. The one sanctioned shape: record the review with "
        "`python3 ~/.claude/hooks/record_review.py --pre-commit --clean --paths <paths>` as its own call, then "
        "`git commit -F <msgfile outside the repo> -- <paths>`. See ~/.claude/.enforcement/log.jsonl.",
        git_state=False,
    )


# Gate 2b's neighbour (#nnnn part a): a commit whose directory the command text does not name. Its own hook
# label, like 2b's, so its ledger rows are greppable apart from the dispatcher's.
UNRESOLVABLE_CWD_HOOK_NAME = "commit_cwd_resolver"
UNRESOLVABLE_CWD_REASON = "unresolvable-commit-cwd"


def _unresolvable_cwd_block() -> _Block:
    """Deny a writing `git commit` whose directory cannot be read from the command (`_lib.resolve_git_cwd` says
    unresolved). Gates 3, 3b and 4 each resolve a repo from that directory, and the wrong one (or none: a non-repo cwd
    makes them ALLOW) would scope, review and claim the wrong tree. Like `unresolvable-pathspec`, recording a review
    never clears it. git_state=False: no state-ops escape hatch (global kill switch only; not enforcing -> would-block
    row).

    Two trigger classes, with different remedies (#nnnn part a, round 7, B2):
      A. A `cd` the walk cannot place: a `$VAR`, backtick or `~user` operand, `cd -`, a bare `cd`, `pushd`/`popd`, a `cd`
         that may have failed (`cd X; git commit`, `||`, a `cd` that only an `always { }` block runs), a `command cd`, a
         pipeline-tail `cd`, two commits in two places. A literal `git -C /abs/path commit ...` CLEARS this class, because
         an absolute `-C` replaces every candidate directory.
      B. A construct the walk cannot model at all: a function definition (`f() {`, `function f {`, `() {`) in command text
         that also holds a cd word, a function named `git` or a launcher word (`command`, `builtin`, `exec`, `env`, `sudo`,
         `nice`, `nohup`, `noglob`; its body redefines what the later `git commit` runs, with or without a cd word), any write
         to the functions table (`functions[f]=`, `set -A functions`, a double-quoted `"${functions[f]::=...}"`, a
         `${(e)x}` or `${(P)x}` parameter flag, which can build one), a function named
         `TRAP<SIG>`, a `trap` whose body can move the shell (any signal but EXIT at the top level, EXIT inside a function)
         or change what `cd` means, `disable` / `enable -n`, an `alias NAME=...` definition, a write to any other zsh table
         (`aliases[x]=`, `galiases`, `saliases`, `dis_*`, `builtins`, `commands`, `reswords`, `options`), a `coproc {` body, a
         segment that cannot be tokenized and mentions git, in-shell code the walk cannot read (a program word that is an
         expansion, a glob or a brace word: `$X /o`, `$(echo cd) /o`, `c[d] /o`; an `eval` body that holds an expansion;
         `emulate ... -c`; `source` / `.`), an `eval` or `trap` body that runs in this shell nested past three levels
         (a body in a subshell, `bash -c` or `$( )` is not affected), a zsh glob qualifier that runs code (`*(e:cmd:)`,
         `*(e{cmd})`, `*(+func)`, a qualifier letter built by `$x` or quoted) or a variable glob-expanded under GLOB_SUBST
         (`${~x}`, `$~x`, `setopt globsubst`, `emulate sh`) anywhere in the command. NOTHING in the commit call clears this class, `git -C` included: the
         remedy is to put the commit in a call of its own, with none of those constructs in it.
    Only text the shell would run counts: a `-m` message, a quoted argument and a literal heredoc body are not scanned, so
    a message that mentions `f()` and cd is never a trigger (an UNQUOTED heredoc body is scanned as code, because it can hold
    live substitutions: use `<<'EOF'`)."""
    return _Block(
        UNRESOLVABLE_CWD_HOOK_NAME,
        UNRESOLVABLE_CWD_REASON,
        f"{UNRESOLVABLE_CWD_HOOK_NAME}: blocked commit ({UNRESOLVABLE_CWD_REASON}). The directory this commit "
        "runs in cannot be read from the command text, or the directory it names is not inside a git repository, so "
        "the scope, review and claim gates cannot tell which repo it touches. Two kinds of trigger. (A) A cd the "
        "command cannot place: a $VAR, backtick or ~user operand, `cd -`, pushd/popd, a cd that may have failed "
        "(`cd X; git commit`, `||`, a cd inside an `always { }` block), two commits in two places. Fix: re-issue with a literal `git -C /abs/path commit -F <msgfile> -- <paths>` as one "
        "commit; an absolute -C clears it. (B) A construct the command cannot be read through: a function definition "
        "(`f() {`, `function f {`, `() {`) in a command that also holds a cd, a function named git or a launcher word "
        "(command, builtin, exec, env, sudo, nice, nohup, noglob) whatever its body holds, a write to the functions "
        "table or another zsh table (`functions[f]=`, `aliases[x]=`, `galiases`, `set -A functions`, a double-quoted "
        "`${functions[f]::=...}`, a `${(e)x}` or `${(P)x}` parameter flag) or a function named TRAP<SIG>, a trap that "
        "can move the shell (any signal but EXIT, or EXIT inside a function) or change what cd means, `disable` or "
        "`enable -n`, an `alias NAME=...`, a `coproc {` body, a segment that "
        "cannot be tokenized and mentions git, in-shell code the command cannot read (a program word that is an "
        "expansion, a command substitution, or a glob or brace word, such as `$X /o`, `$(echo cd) /o` or `c[d] /o`, an eval with an expansion, `emulate ... -c`, "
        "source or `.`), an eval or trap body that runs in this shell nested past three levels "
        "(a body in a subshell, bash -c or $( ) is not affected), a zsh glob qualifier that runs code (`*(e:cmd:)`, "
        "`*(e{cmd})`, `*(+func)`; a qualifier letter built by `$x` or quoted) or a variable glob-expanded under "
        "GLOB_SUBST (`${~x}`, `$~x`, setopt globsubst, emulate sh): quote the glob or drop the qualifier). Fix: `git -C` does NOT clear these. Split "
        "the call: run the commit in a Bash call of its own with none of them in it (write the message file in "
        "an earlier call, or in this call with a QUOTED heredoc, `<<'EOF'`: an unquoted heredoc body is scanned as "
        "code; a message that merely mentions `f()` or cd is fine). Recording a review does not clear "
        "either kind. See ~/.claude/.enforcement/log.jsonl.",
        git_state=False,
    )


def _land_door_block(command: str, where: str) -> _Block | None:
    """Gate 2c: run land_door_gate's decision(); return a _Block or None (lane local-land plan, Phase 4 item 3).

    In a repo whose lane manifest says land_mode local_merge, `lane.sh land` / `land-recover` are the only doors
    to the base branch, so a typed landing verb in the MAIN tree (merge, pull, revert -m, read-tree -u/-m/--reset,
    update-ref on the base branch, commit-tree, symbolic-ref HEAD <ref>) is denied, and `git merge --continue` is
    denied in every tree of that repo. A lane worktree may `git merge`. Every other repo is untouched: no manifest,
    a manifest with no land_mode key, or a pr-mode one reads as pr. git_state=False: no git-state escape hatch
    (the lever CSA_NO_LAND_DOOR=1 is read from the hook's own environment); it logs under its own label.
    Fails CLOSED on its own error inside a local_merge repo (`gate-internal-error:<ExceptionType>`), like gate 2b.
    A subagent is denied like anyone else: this is a deny gate, not an ask. None when the module failed to import."""
    if ldg is None:
        return None
    block, reason = ldg.decision(command, where)
    if not block:
        return None
    if reason.startswith(ldg.INTERNAL_ERROR_REASON + ":"):
        return _Block(
            ldg.HOOK_NAME, reason, _gate_fault_message(ldg.HOOK_NAME, reason, escape_hatch=False), git_state=False
        )
    return _Block(ldg.HOOK_NAME, reason, ldg.message_for(reason), git_state=False)


def _staged_scope_block(
    ev: dict, where: str, staged: list | None = None, repo_root: str | None = None
) -> tuple[_Block | None, dict]:
    """Gate 3: check_staged_scope. Reads the real index (impure) ONLY when the
    event is a writing `git commit`, then runs its PURE decision_for_event().

    `staged` lets a caller (resolve_block) pass an ALREADY-read index so this
    gate doesn't re-run `git diff --cached` when gate 4/6 need the same data
    for the same event (NIT 25) — None (every direct/unit-test call site)
    falls back to reading it here itself, unchanged from before. `repo_root`
    is threaded the same way so decision_for_event's own lazy repo-root
    resolution (needed only for an absolute-path bulk-pathspec check) never
    re-derives it when resolve_block already has it.

    Uses check_staged_scope.deny_message() for the operator-facing text so
    this gate's messages (missing-pathspec / bulk-pathspec / scope-sweep) stay
    reason-aware and identical to what check_staged_scope.py's own main()
    would emit for the same Decision, regardless of which entry point fires.

    Returns (_Block | None, detail) — the detail dict is folded into the log record
    exactly as check_staged_scope.main() does.
    """
    if not css.should_guard(ev):
        return None, {}
    if staged is None:
        staged = css.read_staged_paths(where)
    decision = css.decision_for_event(ev, staged, repo_root, where=where)
    if decision.action != "BLOCK":
        return None, {}
    block = _Block(css.HOOK_NAME, decision.reason, css.deny_message(decision), git_state=False)
    return block, dict(decision.detail)


def _claim_agent_id(ev: dict) -> str:
    """Claim key for this commit attempt: its tool_use_id, or a minted unique id.

    Mirrors agent_budget._gate_agent_id exactly, for the same reason: tool_use_id
    correlates the PreToolUse claim with the PostToolUse release for THIS exact
    commit call, and two concurrent commits with no tool_use_id must never
    collapse onto one claim. A minted id has no correlated release — it only
    TTL-reaps — matching agent_budget's documented tradeoff.
    """
    tid = _lib.tool_use_id(ev)
    if tid:
        return tid
    import uuid

    return "auto-" + uuid.uuid4().hex


# Shortest unambiguous prefix of `--include` among git-commit's own long
# options: the only other `--in*` options are `--interactive` and
# `--inter-hunk-context`, both of which diverge at the 5th character ('t' vs
# 'c'), so "--inc" is already unambiguous and git accepts it (and every
# longer prefix up to the full spelling) as `--include`.
_INCLUDE_ABBREV_FLOOR = "--inc"


def _matches_include_flag(tok: str) -> bool:
    """True iff `tok` is `--include` or a git-accepted abbreviated spelling.

    git accepts any unambiguous prefix of a long option — `--incl`/`--inclu`/
    `--includ` are real, git-honored spellings that widen a commit to the
    whole staged index exactly like the full `--include`. Matching only the
    exact string missed these: `git commit --incl -m x -- reviewed.py` landed
    the rest of the staged index unreviewed by gate 3b and unclaimed by gate
    4. Matching down to the shortest floor that stays unambiguous (rather
    than requiring the full spelling) is deliberate: under-matching here is
    the LEAK direction, so this errs toward recognizing MORE spellings, never
    fewer. `"--include".startswith(tok)` additionally rules out a token
    LONGER than `--include` (a typo/unrelated flag) from ever matching.
    """
    return tok.startswith(_INCLUDE_ABBREV_FLOOR) and "--include".startswith(tok)


def _segment_includes_index(seg: dict) -> bool:
    """True iff this commit segment also commits the whole staged index.

    Matches the long `--include` (and its unambiguous abbreviations — see
    _matches_include_flag) AND the short `-i` in any BUNDLED form, because
    git accepts them: `-im "msg"` is `-i -m "msg"`. Testing `"-i" in argv`
    alone missed `-im`, which let
    `git add secret.py && git commit -im "x" -- reviewed.py`
    land secret.py unreviewed by gate 3b and unclaimed by gate 4. Reuses
    block_unscoped_commit's existing bundled-short-flag splitter rather than
    growing a second, subtly different one.
    """
    for tok in seg.get("argv") or []:
        if _matches_include_flag(tok):
            return True
        letters = buc._short_flags(tok)
        if letters and "i" in letters:
            return True
    return False


def _review_target_paths(
    ev: dict, command: str, where: str, staged: list | None, repo_root: str | None
) -> list:
    """Gate 3b's target paths, ALL in one coordinate system: repo-root-relative.

    `_commit_target_paths` deliberately returns a MIXTURE — pathspec tokens
    exactly as typed (cwd-relative) unioned with staged-index paths (already
    repo-root-relative). Gate 4 normalizes that itself. Handing the mixture to
    `precommit_review_gate.normalize_paths`, which assumes every token is
    cwd-relative, re-based the staged half onto the subdirectory: from
    `repo/pkg` a staged `pkg/secret.py` became `pkg/pkg/secret.py`, matched
    nothing, produced an empty diff and SILENTLY ALLOWED. Each half is
    resolved in its own frame here instead of letting one guess.
    """
    if not repo_root:
        return _commit_target_paths(ev, command, where, staged)

    segments = css.writing_commit_segments(command)
    pathspec_tokens: list[str] = []
    want_index = False
    for seg in segments:
        tokens = [p for p in seg.get("pathspec") or [] if p and not p.startswith(("<", ">"))]
        if not tokens or _segment_includes_index(seg):
            want_index = True
        pathspec_tokens.extend(tokens)
    if not segments:
        want_index = True

    out = set(prg.normalize_paths(repo_root, where, pathspec_tokens)) if pathspec_tokens else set()
    if want_index:
        # Already repo-root-relative: git reports the index that way.
        index = staged if staged is not None else css.read_staged_paths(where)
        out |= {p for p in (index or []) if p}
    return sorted(out)


def _commit_commits_index(command: str) -> bool:
    """True iff a writing commit in `command` lands the STAGED INDEX: it has no
    pathspec, or carries `-i`/`--include`, or no writing commit segment could be
    parsed (the unknown shape errs toward checking). Same rule `_review_target_paths`
    uses to widen its target set to the index; gate 3b's index-only checks (Product
    #nnnn, plan 2.8) run only for these commits, because a pathspec commit lands the
    worktree bytes the review digest covers."""
    segments = css.writing_commit_segments(command)
    if not segments:
        return True
    for seg in segments:
        tokens = [p for p in seg.get("pathspec") or [] if p and not p.startswith(("<", ">"))]
        if not tokens or _segment_includes_index(seg):
            return True
    return False


def _commit_target_paths(ev: dict, command: str, where: str, staged: list | None = None) -> list:
    """The paths this commit would touch: explicit pathspec, else the full
    staged index — the SAME duality check_staged_scope's gate 3 already uses,
    so "the commit's scope" means one consistent thing across both gates.

    `staged` lets a caller pass an ALREADY-read index (from gate 3's own read)
    so the fallback branch doesn't re-run `git diff --cached` for the same
    event (NIT 25) — None (every direct/unit-test call site) falls back to
    reading it here itself, unchanged from before.

    Filters out shell-redirect leakage (`<file`, `>file`, `<<EOF`, `<<'EOF'`):
    _lib.git_segments' tokenizer has no concept of shell redirection, so a
    heredoc-body commit (`git commit -F - -- <paths> <<'EOF' ... EOF`) shlex-
    splits its own `<<'EOF'` into the pathspec as a literal token. Harmless for
    gate 3 (any non-empty pathspec already ALLOWs there, regardless of
    content) but would poison gate 4's claimed path set — self-observed: a
    heredoc commit claimed a bogus "<<EOF" path that then spuriously
    contested a same-session retry. This filter is intentionally local to
    gate 4's own path-resolution rather than a fix to the shared tokenizer
    (check_staged_scope.py's tests already cover the tokenizer's existing
    contract; narrowing this cheaply here avoids touching that).

    Consistent with check_staged_scope's per-segment view (writing_commit_
    segments): a compound command can carry MULTIPLE writing commit segments,
    each with its own (possibly absent) pathspec. This returns the UNION of
    every segment's pathspec; if ANY writing segment has no pathspec at all,
    that segment's real target set is the whole staged index (gate 3 will
    itself judge/block that segment on the missing-pathspec ground — this
    function just needs to claim a target set that is at least as wide as
    what could actually be touched, so a claim never under-covers).
    """
    segments = css.writing_commit_segments(command)
    if segments:
        union: list[str] = []
        seen: set[str] = set()
        any_missing = False
        for seg in segments:
            pathspec = [p for p in seg.get("pathspec") or [] if p and not p.startswith(("<", ">"))]
            # `-i` / `--include` commits the ENTIRE staged index IN ADDITION to
            # the named pathspec. Reading only the pathspec would let
            # `git add secret.py && git commit -i -m "..." -- reviewed.py`
            # land secret.py unreviewed and unclaimed. Same "never under-claim"
            # rule already applied to a missing pathspec: widen to the index.
            if _segment_includes_index(seg):
                any_missing = True
            if not pathspec:
                any_missing = True
                continue
            for p in pathspec:
                if p not in seen:
                    seen.add(p)
                    union.append(p)
        if not any_missing and union:
            return union
        # At least one segment has no pathspec -> fall back to the staged
        # index (widest possible target set) rather than under-claim.
        if staged is not None:
            return sorted(set(staged) | seen)
        return sorted(set(css.read_staged_paths(where)) | seen)
    if staged is not None:
        return staged
    return css.read_staged_paths(where)


def _declared_pathspec(command: str) -> tuple[list, bool]:
    """The union of every writing commit segment's EXPLICIT pathspec in
    `command`, and whether a real (non-widened) pathspec was actually
    declared — i.e. the same non-fallback branch `_commit_target_paths`
    computes, WITHOUT that function's own "no segments / missing pathspec ->
    fall back to the staged index" default.

    Used only by `_churn_observe`'s defensive net (B1, 08-25 round 3): "never
    record a path that is not in the commit's own pathspec when a pathspec
    exists" needs to know the commit's OWN declared pathspec independently of
    whatever `_commit_target_paths` happened to resolve, so a caller can
    enforce that invariant rather than merely hope `_commit_target_paths`
    got it right. `has_pathspec` is False for a genuinely pathspec-less
    commit, a `--include`/`-i` segment (widens to the whole index by
    design — that is judged/BLOCKed by gate 3, not silently narrowed here),
    or a command with no writing commit segment at all.
    """
    segments = css.writing_commit_segments(command)
    union: list = []
    seen: set = set()
    any_missing = False
    for seg in segments:
        pathspec = [p for p in seg.get("pathspec") or [] if p and not p.startswith(("<", ">"))]
        if _segment_includes_index(seg):
            any_missing = True
        if not pathspec:
            any_missing = True
            continue
        for p in pathspec:
            if p not in seen:
                seen.add(p)
                union.append(p)
    has_pathspec = bool(segments) and not any_missing and bool(union)
    return union, has_pathspec


def _claim_target_keys(
    ev: dict,
    command: str,
    where: str,
    targets: list | None,
    repo_root: str | None,
    staged: list | None = None,
) -> list:
    """Gate 4's real-path claim targets as repo-keyed claim paths.

    Each path is claimed as fc.claim_key(<git common dir>, <repo-root-relative
    path>), so a commit in a lane worktree and one in the main tree (or another
    lane) of the SAME repo contest on the same file, two repos that share a
    relative path do not, and a pathspec typed from a subdirectory means the
    same file as the root-relative one. The repo-root-relative paths come from
    `_review_target_paths` (gate 3b's resolver, each half of the pathspec/index
    mixture in its own frame). Falls back to `targets` unchanged, bare, when
    there is no resolved repo root, no resolvable common dir (git failed or
    timed out), `_review_target_paths` raises, or there is nothing to key.
    A bare fallback claim contests only other BARE claims (same string): it
    does NOT overlap a keyed claim (`a.py` vs `<common>::a.py`), so in that
    narrow window a same-file commit from another worktree is not contested.
    The per-worktree commit mutex token is added by the caller regardless, so
    commits in the SAME worktree (and, through the token's prefix match, in the
    main tree vs a lane nested under it) are still serialised. Writing both forms is
    not possible: the keyed form needs the very common dir that failed.
    """
    if not repo_root:
        return list(targets) if targets else []
    try:
        common = _lib.git_common_dir(repo_root)
        rel = _review_target_paths(ev, command, where, staged, repo_root) if common else []
    except Exception:
        return list(targets) if targets else []
    if not common or not rel:
        return list(targets) if targets else []
    return [fc.claim_key(common, p) for p in rel]


def _file_claim_block(
    ev: dict,
    command: str,
    where: str,
    targets: list | None = None,
    repo_root: str | None = None,
    staged: list | None = None,
) -> tuple[_Block | None, dict]:
    """Gate 4: file_claims. Checks/claims this commit's target paths against
    every OTHER agent's live claim. See file_claims.py's module docstring for
    the full deadlock analysis; summary: claiming is atomic and all-or-nothing
    (never partial), which is what rules out real deadlock.

    `targets` lets a caller pass ALREADY-resolved target paths (NIT 25) —
    None (every direct/unit-test call site) falls back to resolving them here
    itself via `_commit_target_paths`, unchanged from before.

    `repo_root` (also None-default, for the same reason): when the caller
    already resolved a REAL repo toplevel (not the churn-only `or where`
    fallback — see resolve_block) and file_claims.mutex_enabled() is True,
    the commit ALSO claims that worktree's synthetic commit-mutex token (see
    file_claims.mutex_token) alongside its real target paths, so every commit
    in the same worktree contests every OTHER concurrent commit regardless of
    real path overlap — "one commit in flight per worktree toplevel". The
    token is prefix-matched (file_claims.paths_overlap), so a commit in the
    main tree also contests every commit in a lane nested under
    <repo>/.claude/worktrees/ (lane.sh's layout), while two nested lanes do
    not contest each other and a worktree outside the repo root contests
    nothing. A
    None/unresolved repo_root, or mutex_enabled() False (CSA_NO_COMMIT_MUTEX=1),
    claims real paths only, unchanged from before this feature existed.

    The real paths are claimed as REPO-KEYED paths (`_claim_target_keys`:
    `<git common dir>::<repo-relative path>`), so the same file committed in two
    worktrees of one repo contests across them. `staged` is gate 3's already-read
    index (None re-reads it).

    LOG-ONLY (not enforcing()): ONE non-blocking check-and-claim — never delays
    a commit, but still writes the claim so concurrent commits (including an
    enforcing() one elsewhere) see accurate contest state. A contest here is
    logged, not blocked.

    enforcing(): a bounded, jittered poll (file_claims.poll_claim_paths) before
    blocking. No escape hatch (git_state=False) — bypassing this specific
    protection would defeat the point of it, same choice check_staged_scope
    already made for its own gate.

    HONESTY FIX (#nnnn item 2, 2026-08-30): when a deny actually fires,
    the message checks fc.pid_alive() on the blocking claim's recorded pid.
    A dead owner gets an honest "this is a LEAKED claim, not another agent's
    active work" message naming the exact standalone release command —
    never the misleading "another agent has uncommitted work" text, which
    is reserved for a genuinely live holder. See file_claims.py's
    "DEAD-PID SELF-HEAL" section for what pid actually gets checked here.

    REACHABILITY of the dead-pid message (Opus review round 2, 2026-08-30):
    under the REAL default ratio (CSA_DEAD_PID_TTL_SEC=15 <
    CSA_COMMIT_CLAIM_MAX_WAIT_SEC=45), file_claims.read_live_claims() itself
    already excludes a dead-owner record once its age crosses 15s — well
    inside this function's own 45s poll budget — so a retrying commit whose
    ONLY contest is that dead record simply CLAIMS THROUGH with no deny at
    all; this function's dead-pid message branch is never reached in that,
    the everyday, case (see file_claims.py's own test_file_claims.py::
    TestDeadPidSelfHeal::test_default_ratio_dead_owner_claim_self_heals_
    mid_poll_and_claims_through, which proves exactly this with the real
    default values). The message branch is defense-in-depth: it is only
    ever REACHED when dead_pid_ttl >= max_wait for the poll actually run —
    an operator override (CSA_DEAD_PID_TTL_SEC raised, or
    CSA_COMMIT_CLAIM_MAX_WAIT_SEC lowered), never the shipped defaults.
    file_claims.py's own self-heal (see its "DEAD-PID SELF-HEAL" section) is
    what actually resolves the common case; this message exists so a
    misconfigured ratio still fails HONEST instead of silently reverting to
    the old, misleading text.
    """
    if not css.should_guard(ev):
        return None, {}
    if targets is None:
        targets = _commit_target_paths(ev, command, where)
    claim_targets = _claim_target_keys(ev, command, where, targets, repo_root, staged)

    mutex_claimed = False
    if repo_root and fc.mutex_enabled():
        try:
            real_root = os.path.realpath(repo_root)
        except Exception:
            real_root = None
        if real_root and os.path.isdir(real_root):
            claim_targets.append(fc.mutex_token(real_root))
            mutex_claimed = True

    if not claim_targets:
        return None, {}

    agent_id = _claim_agent_id(ev)
    ttl = fc.ttl_from_env()
    lock_timeout = fc.lock_timeout_from_env()

    enforce = _lib.enforcing(where)
    if not enforce:
        claimed, contest = fc.try_claim_paths(_lib.FILE_CLAIMS_DIR, ttl, agent_id, claim_targets, lock_timeout)
        if not claimed:
            real_paths, mutex_repos = fc.split_mutex_paths(
                sorted({fc.normalize_path(p) for p in claim_targets})
            )
            _lib.log(
                fc.HOOK_NAME,
                "would-wait",
                contested_by=contest.get("agent_id") if contest else None,
                paths=real_paths,
                commit_mutex=mutex_repos,
                enforce=enforce,
            )
        return None, {}

    result = fc.poll_claim_paths(
        _lib.FILE_CLAIMS_DIR,
        ttl,
        agent_id,
        claim_targets,
        lock_timeout,
        fc.max_wait_from_env(),
        fc.poll_from_env(),
    )
    if result["claimed"]:
        return None, {}

    contest = result.get("contest") or {}
    holder = contest.get("agent_id", "unknown")
    holder_pid = contest.get("pid")
    # HONESTY FIX (#nnnn item 2, 2026-08-30): a claim whose owning
    # process is confirmed dead is a LEAK, not another agent's live work —
    # see file_claims.pid_alive/_owner_pid for what "owning process" means
    # here (CLAUDE_PID, the session's own long-lived pid, not the one-shot
    # hook subprocess that wrote the claim). Say so plainly and name the
    # exact standalone release command (a compounded
    # `file_claims.py release <id> && git commit ...` never works — the
    # PreToolUse gate inspects the whole compound command up front and
    # denies before the release half ever runs — so the recovery MUST be a
    # separate call).
    holder_alive = fc.pid_alive(holder_pid)
    # shlex.quote (Opus review round 3, FINDING 9): `holder` is an
    # agent_id — normally a tool_use_id or a minted "auto-<uuid>", but
    # never validated to be shell-safe — interpolated straight into a
    # command an operator is expected to copy-paste and run. Quoting it
    # means a pathological/malformed agent_id can never break out of its
    # argument position (or worse) when pasted into a shell.
    release_cmd = f"python3 ~/.claude/hooks/file_claims.py release {shlex.quote(str(holder))}"
    contest_norm = set(contest.get("paths", []))
    target_norm = {fc.normalize_path(p) for p in claim_targets}
    # Overlap by the contest rule itself (equal, or a directory prefix), so a
    # directory claim against a file inside it is named, not misread as a
    # mutex-only block. A repo-keyed claim (fc.claim_key) shows as its
    # repo-relative path.
    real_overlap = sorted(
        {
            fc.display_path(t)
            for t in target_norm
            if not fc.is_mutex_token(t)
            for c in contest_norm
            if not fc.is_mutex_token(c) and fc.paths_overlap({t}, {c})
        }
    )

    if mutex_claimed and not real_overlap:
        # The ONLY reason this commit is blocked is the per-worktree commit
        # mutex, not a real path collision — say so plainly rather than
        # dumping the raw "//commit-mutex::..." token at the operator.
        if holder_alive:
            message = (
                "file_claims: blocked commit (commit-in-flight). Another agent's "
                f"commit is currently in flight in this worktree or one nested "
                f"with it (holder {holder}). "
                "Only one commit may be in flight per worktree at a time. Wait and "
                "retry the exact same commit, or run "
                "'python3 ~/.claude/hooks/file_claims.py status' to see the "
                "holder. See ~/.claude/.enforcement/log.jsonl."
            )
        else:
            message = (
                "file_claims: blocked commit (commit-in-flight). This is a LEAKED "
                f"claim, not another agent's active work: its owner (holder {holder}"
                f", pid {holder_pid}) is no longer running. Run "
                f"'{release_cmd}' to clear it, then retry the exact same commit. "
                "See ~/.claude/.enforcement/log.jsonl."
            )
        block = _Block(fc.HOOK_NAME, "commit-in-flight", message, git_state=False)
        return block, {
            "contested_by": holder,
            "holder_pid": holder_pid,
            "holder_alive": holder_alive,
            "waited_sec": round(result["waited"], 1),
        }

    if holder_alive:
        message = (
            "file_claims: blocked commit (contested-paths). "
            f"Still overlapping agent {holder}'s in-flight claim on {real_overlap} after "
            f"{round(result['waited'], 1)}s of waiting. Another agent has uncommitted "
            "work on these exact paths right now. Do not force through — wait and "
            "retry, or run 'python3 ~/.claude/hooks/file_claims.py status' to see "
            "who holds it. See ~/.claude/.enforcement/log.jsonl."
        )
    else:
        message = (
            "file_claims: blocked commit (contested-paths). Still overlapping "
            f"agent {holder}'s claim on {real_overlap} after {round(result['waited'], 1)}s "
            f"of waiting — but this is a LEAKED claim, not another agent's active "
            f"work: its owner (holder {holder}, pid {holder_pid}) is no longer "
            f"running. Run '{release_cmd}' to clear it, then retry the exact same "
            "commit. See ~/.claude/.enforcement/log.jsonl."
        )
    block = _Block(fc.HOOK_NAME, "contested-paths", message, git_state=False)
    return block, {
        "contested_by": holder,
        "holder_pid": holder_pid,
        "holder_alive": holder_alive,
        "overlap_paths": real_overlap,
        "waited_sec": round(result["waited"], 1),
    }


def _gh_issue_close_block(ev: dict, command: str) -> tuple[_Block | None, dict]:
    """Gate 5: gh_issue_close_gate. Runs gh_issue_close_gate's own PURE
    decide() verbatim (no re-derived regex/git logic here — this is a wiring
    fix, not a reimplementation) and translates a block into a _Block.

    Orthogonal to every other gate: a `git commit` (gates 1-4/6's territory)
    can never trip this gate, and a `gh issue close` can never trip the
    git-commit-shaped gates. Pre-checks `gicg.is_issue_close(command)` (the
    SAME cheap classification every other gate uses to skip real work for an
    event it doesn't own — mirrors `css.should_guard(ev)` in gates 3/4/6) so
    decide() (which shells to git once a close is confirmed) is never even
    invoked for the vast majority of Bash commands that aren't a close at
    all.
    """
    if not gicg.is_issue_close(command):
        return None, {}
    block, reason, detail = gicg.decide(ev)
    if not block:
        return None, {}
    # gicg.decide()'s own detail carries a "command" key; _finish() already
    # logs its OWN truncated `command=` kwarg for every gate uniformly, so
    # drop the duplicate here rather than collide (TypeError: multiple values
    # for keyword argument 'command').
    detail = {k: v for k, v in detail.items() if k != "command"}
    return (
        _Block(
            gicg.HOOK_NAME,
            reason,
            f"{gicg.HOOK_NAME}: {reason} See ~/.claude/.enforcement/log.jsonl.",
            git_state=False,
        ),
        detail,
    )


def _issue_create_observe(command: str, where: str) -> None:
    """Issue-creation quality observer (#nnnn, master plan
    WS1 Phase D — observer-first). A PURE OBSERVER, exactly like gate 6's
    `_churn_observe`: it can NEVER return a block (issue_create_observer.py
    has no block-shaped return value at all) and never raises out of this
    call — any internal failure is swallowed inside `issue_create_observer.
    observe()`/`main()` itself, matching every other observer's contract.

    Orthogonal to every OTHER gate here, the same way gates 5/5b are: a
    `gh issue create` or `gh_issue.sh create` command can never also be a
    `git commit` or a `gh issue close`/`gh project item-add`, so this never
    collides with any blocking gate on the same segment — it is therefore
    called unconditionally (not gated behind `css.should_guard`, which only
    ever recognizes a writing `git commit`), independent of whether any
    other gate already decided to block this same command.

    `ico` is None (fix-round 1, finding 4) when the top-level `try/except`
    import guard caught the module being missing or itself raising on
    import — a no-op in that case, so a broken/absent observer module can
    never crash this call and, transitively, can never fail this whole
    dispatcher open the way an UNGUARDED top-level import crash would (see
    the import site's own comment).
    """
    if ico is None:
        return
    try:
        enforce = _lib.enforcing(where)
        for decision, detail in ico.observe(command):
            _lib.log(ico.HOOK_NAME, decision, enforce=enforce, **detail)
    except Exception:
        return


def _protected_board_block(command: str) -> _Block | None:
    """Gate 5b: protected_board_guard. Runs its own PURE decide() (no
    re-derived registry/regex logic here) and translates a block into a
    _Block.

    Orthogonal to every other gate here, same reasoning as gate 5: none of
    `gh project item-add`, `gh api graphql`, `gh issue|pr create/edit
    --project`, or a `gh_issue.sh --project` invocation is a `git commit` or
    a `gh issue close`, so this can never collide with gates 1-5/6 on the
    same segment. Takes no cwd/repo — the registry is a single machine-wide
    file, not per-repo state, so the decision and the deny message's registry
    lookup both need nothing beyond `command`. The registry is loaded ONCE
    here and threaded into both `decide()` and `message_for()` so a would-
    block never re-reads the registry file a second time on every deny.
    """
    boards = pbg.load_registry()
    block, reason = pbg.decide(command, boards)
    if not block:
        return None
    return _Block(
        pbg.HOOK_NAME,
        reason,
        pbg.message_for(reason, boards),
        git_state=False,
    )


def _precommit_review_block(
    ev: dict,
    command: str,
    where: str,
    staged: list | None,
    repo_root: str | None,
) -> tuple[_Block | None, dict]:
    """Gate 3b: precommit_review_gate. Review BEFORE the commit, not after.

    Deliberately ordered AFTER gate 3 (staged scope) and BEFORE gate 4 (file
    claims): a commit denied for want of a review must not first take the
    per-worktree commit mutex, or an unreviewed commit would park the mutex and
    stall every other agent's commit until the claim's TTL expired.

    Runs its own PURE decide() and translates a block into a _Block; all the
    fail-open behavior lives in that module, not here.
    """
    if not css.should_guard(ev):
        return None, {}
    # Its OWN target resolution, all repo-root-relative (see _review_target_paths),
    # then cwd == repo_root so normalization is idempotent rather than a guess.
    review_targets = _review_target_paths(ev, command, where, staged, repo_root)
    block, reason, detail = prg.decide(
        repo_root,
        repo_root or where,
        review_targets,
        command=command,
        index_commit=_commit_commits_index(command),
    )
    if not block:
        return None, {}
    targets = review_targets
    return (
        _Block(
            prg.HOOK_NAME,
            reason,
            prg.message_for(reason, detail, list(targets or []), repo_root),
            git_state=False,
        ),
        detail,
    )


# The one file this gate cares about — see _precommit_config_dirty.
_PRECOMMIT_CONFIG_NAME = ".pre-commit-config.yaml"

# Distinct hook label for this gate's own _Block/log records (Opus review
# round 3, FINDING 3, 2026-08-30). Every OTHER gate in this dispatcher logs
# under its OWN module's HOOK_NAME (fc.HOOK_NAME == "file_claims",
# css.HOOK_NAME == "check_staged_scope", prg.HOOK_NAME ==
# "precommit_review_gate", ...) even though they're all invoked from this
# one dispatcher process — this gate lives INSIDE pretooluse_bash.py itself
# (no separate module), so an earlier version passed the dispatcher's OWN
# HOOK_NAME ("pretooluse_bash") by default, which made this gate's
# would-block/deny records indistinguishable in the ledger from a raw
# dispatcher-level error and broke the sibling convention every downstream
# consumer (churn_report.py's `_GATE_HOOKS` allowlist, an operator grepping
# `~/.claude/.enforcement/log.jsonl`) already relies on: one hook name per
# gate.
DIRTY_CONFIG_HOOK_NAME = "dirty_precommit_config"


def _precommit_config_dirty(repo_root: str) -> bool:
    """True iff `.pre-commit-config.yaml`'s WORKING-TREE content differs from
    HEAD's committed content in `repo_root` — staged or not (#nnnn item 3).

    A pathspec commit (`git commit -- <paths>`) builds a TEMPORARY index from
    HEAD plus only the named paths; pre-commit then diffs the working tree
    against THAT temp index, not the real one. Since the temp index always
    carries HEAD's copy of the config (unless the config itself is IN the
    commit's own pathspec), a merely-STAGED-but-uncommitted config edit still
    reads as "unstaged" there and fails pre-commit's own config-staleness
    check — so "dirty" here means differs from HEAD, regardless of index
    state. Verified empirically 2026-08-30: `git add
    .pre-commit-config.yaml` followed by a pathspec commit of an unrelated
    file still trips pre-commit's "Your pre-commit configuration is
    unstaged" error.

    `git diff --quiet HEAD -- <path>` is exit 0 when identical, 1 when it
    differs, and >1 on a real error (e.g. `bad revision 'HEAD'` — no commits
    yet) — anything but exactly 1 is treated as "not dirty" (fail open,
    matching every other gate here). Bounded (15s) and hermetic (no system
    config, no terminal prompt), mirroring every other `git` subprocess call
    in this dispatcher (see posttooluse_bash.py._git).

    DOCUMENTED, NOT FIXED — four narrower gaps (Opus review round 3, FINDING
    10, 2026-08-30), every one of which fails in the SAME safe direction: a
    false "not exempt"/still-denied outcome (annoying, forces the 3-step
    recovery chain below unnecessarily) or a missed deny this gate never
    claimed to guarantee catching — never a false ALLOW that would let a
    genuinely doomed commit through and leak a claim, which is the one
    direction this gate actually exists to prevent:
      1. GLOB PATHSPEC: `_pathspec_includes_precommit_config` compares
         LITERAL, normalized path strings — a glob token (e.g. `-- '.pre-
         commit-config.y*'`) that git itself would expand to match the
         config is never recognized as "the config is named here", so the
         exemption doesn't fire even though a real `git commit` with that
         glob would succeed. Fails toward an unnecessary deny, not a wedge
         (CSA_NO_DIRTY_CONFIG_GATE remains the escape).
      2. SYMLINK SPELLING: normalize_paths() deliberately realpaths only the
         DIRECTORY component of a token, never the leaf (so a symlinked FILE
         normalizes to the link's own name, not its target — see that
         function's own docstring). If `.pre-commit-config.yaml` itself were
         a symlink and a commit named it via its TARGET's own filename
         instead, the literal-string comparison would not recognize it as
         the config either. Same fail direction as #1.
      3. COMPOUND-SEGMENT GRANULARITY: `_declared_pathspec` unions every
         writing commit segment in a compound command into ONE has_pathspec/
         pathspec-set pair; if ANY segment in that compound command is
         pathspec-less or carries `--include`/`-i`, the WHOLE command's
         has_pathspec flips false (see `_declared_pathspec`'s own
         any_missing logic), so `_dirty_precommit_config_block`'s own
         `if not _declared_pathspec(command)[1]: return None` short-circuits
         this gate off for the ENTIRE command — including a later segment
         that DOES name the config — regardless of segment order. This gate
         simply does not engage per-segment; disaggregating it to segment
         granularity is a gate-logic change, out of this round's scope.
      4. NO PRE-COMMIT-INSTALLED CHECK: this gate assumes the repo actually
         runs `pre-commit` as part of `git commit` at all — it never checks
         for `.git/hooks/pre-commit` or that the `pre-commit` binary is on
         PATH. A repo with no pre-commit wired up at all would still be
         denied here for a "dirty" config that could never actually break
         anything. Verifying pre-commit is actually installed/active is
         explicitly out of scope — every repo this gate protects (per this
         runtime's own convention) has it wired, and checking would add a
         second subprocess call for a low-value edge case.
    """
    try:
        env = dict(os.environ)
        env["GIT_CONFIG_NOSYSTEM"] = "1"
        env["GIT_TERMINAL_PROMPT"] = "0"
        proc = subprocess.run(
            ["git", "-C", repo_root, "diff", "--quiet", "HEAD", "--", _PRECOMMIT_CONFIG_NAME],
            capture_output=True,
            timeout=15,
            env=env,
        )
    except Exception:
        return False
    return proc.returncode == 1


def _pathspec_includes_precommit_config(command: str, where: str, repo_root: str) -> bool:
    """True iff the commit's OWN declared pathspec resolves — after the SAME
    normalization gate 3b's own review-target resolution already applies
    (prg.normalize_paths) — to `.pre-commit-config.yaml` itself.

    BLOCKER 1 fix (Opus review, 2026-08-30): when the config IS in the
    commit's own pathspec, the temp index a pathspec commit builds carries
    the config's CURRENT WORKING-TREE content for that path — same as any
    other named path (see _precommit_config_dirty's own docstring for the
    proof) — so pre-commit's own unstaged-config check reads NO difference
    there and the commit would actually SUCCEED. Denying it anyway is a
    false positive that measurably wedges the repo (35 config-touching
    commits in 60 days) with no sanctioned recovery: `git restore`/
    `checkout --` is gate-1-blocked, `git add` + a pathspec-less commit
    still needs an explicit pathspec under gate 3 (CSA_NO_REQUIRE_PATHSPEC
    is an operator rollback lever, not a normal recovery path), and gate 3c
    itself carries no escape hatch (git_state=False) — leaving only the
    global CSA_DISABLE_HOOKS kill-switch. A bare string compare against the
    literal pathspec token would miss `./.pre-commit-config.yaml` and an
    absolute-path spelling; normalize_paths (the exact function gate 3b
    already uses for this same reason) collapses every spelling to one
    repo-root-relative form before comparing. Covers the mixed case too
    (`-- .pre-commit-config.yaml a.py`) — the whole normalized set is
    checked, not just a single-token pathspec.

    See _precommit_config_dirty's own docstring for four narrower,
    DOCUMENTED-not-fixed gaps in this exemption (glob pathspec, symlink
    spelling, compound-segment granularity, no pre-commit-installed check) —
    every one fails toward "not exempt" (an unnecessary deny), never toward
    a false exemption.
    """
    pathspec, has_pathspec = _declared_pathspec(command)
    if not has_pathspec:
        return False
    normalized = prg.normalize_paths(repo_root, where, pathspec)
    return _PRECOMMIT_CONFIG_NAME in normalized


def _dirty_precommit_config_block(command: str, where: str, repo_root: str | None) -> _Block | None:
    """Gate 3c: dirty_precommit_config (#nnnn item 3). See GATE ORDER's
    "3c." entry at the top of this module for the full rationale.

    Scoped to PATHSPEC commits only (`_declared_pathspec(command)[1]`) — a
    pathspec-less commit is judged/blocked by gate 3 already in the common
    case, and even under CSA_NO_REQUIRE_PATHSPEC=1 it commits the real
    staged index through pre-commit's own stash cycle rather than a temp
    index, which is the DIFFERENT hazard #nnnn tracks, not this one.

    EXEMPT when the commit's own pathspec already names the config (see
    _pathspec_includes_precommit_config — BLOCKER 1 fix, 2026-08-30): that
    commit would actually succeed against a real pre-commit run, so denying
    it here would wedge the repo with no sanctioned recovery.

    WHEN NOT EXEMPT, the deny message's own recovery is a genuine THREE-STEP
    chain, not one commit (round-3 correction, BLOCKER 1 of the follow-up
    review: the original message told the operator to land the config in
    its own commit, but that commit is ITSELF denied by gate 3b —
    precommit_review_gate — since a dirty config's own diff has, by
    definition of why this gate just fired, no recorded review yet):
      1. review the config diff and record it —
         `python3 ~/.claude/hooks/record_review.py <repo> --pre-commit
         --clean --paths .pre-commit-config.yaml`
      2. `git commit -m "chore: sync pre-commit config" --
         .pre-commit-config.yaml`
      3. retry the original commit.
    Without this chain there is NO sanctioned recovery at all: `git
    restore`/`checkout --` is gate-1-blocked, `git add` + a pathspec-less
    commit still needs gate 3's explicit pathspec, gate 3b denies a bare
    config-only commit for want of a review, and this gate itself has no
    escape hatch (git_state=False) — see the GATE ORDER "3c." entry at the
    top of this module for the same enumeration.

    No repo_root (non-repo cwd, unresolved) -> nothing to check -> no block.
    Fails OPEN on any error (see _precommit_config_dirty). Per-gate rollback
    lever: CSA_NO_DIRTY_CONFIG_GATE=1 (this gate only; mirrors gate 3's
    CSA_NO_REQUIRE_PATHSPEC, 3b's CSA_NO_PRECOMMIT_REVIEW, 4's
    CSA_NO_COMMIT_MUTEX — every gate here that can independently wedge a
    commit has its own rollback lever, not just the global kill-switch).

    Logs/denies under DIRTY_CONFIG_HOOK_NAME ("dirty_precommit_config"), NOT
    this dispatcher's own HOOK_NAME (FINDING 3, round 3) — every sibling
    gate logs under its own module's hook name; this one has no separate
    module, so it needs its own distinct label instead of defaulting to the
    dispatcher's.
    """
    if not repo_root:
        return None
    if os.environ.get("CSA_NO_DIRTY_CONFIG_GATE", "") == "1":
        return None
    if not _declared_pathspec(command)[1]:
        return None
    if _pathspec_includes_precommit_config(command, where, repo_root):
        return None
    if not _precommit_config_dirty(repo_root):
        return None
    return _Block(
        DIRTY_CONFIG_HOOK_NAME,
        "dirty-precommit-config",
        "dirty_precommit_config: blocked commit (dirty-precommit-config). "
        "the pre-commit config has uncommitted changes; a pathspec commit "
        "builds a temp index and WILL fail pre-commit's config check. "
        "Working recovery (3 steps — a bare config-only commit is ITSELF "
        "denied by gate 3b for want of a review): "
        "(1) review the config diff, then record it — "
        "python3 ~/.claude/hooks/record_review.py <repo> --pre-commit "
        "--clean --paths .pre-commit-config.yaml; "
        '(2) git commit -m "chore: sync pre-commit config" -- '
        ".pre-commit-config.yaml; "
        "(3) retry the original commit. "
        "See ~/.claude/.enforcement/log.jsonl.",
        git_state=False,
    )


# Shell-redirect expressions (`>`, `>>`, `<`, `<<`, `<<<`, `2>`, `2>>`, `&>`,
# `2>&1`, `>&-`, `>|`, ...), stripped from the RAW command STRING — not from a
# resolved token/path list. 08-25 fix round (B3): the previous approach
# (_filter_redirect_tokens, retired) filtered the RESOLVED pathspec list
# AFTER _commit_target_paths had already assembled it, which is wrong two
# separate ways that no amount of list-filtering can fix:
#   1. An ATTACHED operator (`2>/dev/null`, no space) is never a separate
#      token at all — shlex fuses it into ONE token, so there is nothing
#      later to recognize as "the operator" to filter.
#   2. A self-contained dup form (`2>&1`) inside a COMPOUND command is
#      amputated by _lib.git_segments' own tokenizer: `_split_segments`
#      treats a bare `&` as a control-operator boundary (it has to, for real
#      `&`/`&&` job-control/AND-OR parsing), so `2>&1 && git commit ... --
#      b.py` gets torn into fragments BEFORE segmentation ever sees a real
#      `&&` between the two commits — by the time a resolved path list
#      exists, the SECOND commit's own pathspec (`b.py`) has already been
#      flattened into the same list as the first commit's dangling `2>`
#      fragment, and the old filter's own skip-next adjacency logic then
#      swallowed `b.py` as if it were `2>`'s redirect target.
# Stripping the raw string ONCE, before ANY tokenization, fixes both: an
# attached operator+target is one contiguous substring to match regardless of
# adjacent whitespace, and removing `2>&1` (self-contained — see below)
# before segmentation means the stray `&` that used to tear the command in
# two is simply never there to trip _split_segments' boundary logic.
#
# Matches an optional leading fd digit(s) or `&` (`2>`, `&>`), the operator
# itself — `>|` (clobber-override; tried BEFORE plain `>>?` so the `|` is
# consumed as PART of the operator, never left for the target class to
# mis-eat, see below), `>`, `>>`, `<<<` (here-string; tried BEFORE plain
# `<<?` so all three `<` are consumed as one operator, never just two), `<`,
# `<<` — then EITHER a self-contained dup/close suffix (`&1`, `&-` —
# consumes NO separate target, e.g. `2>&1`, `>&-`) OR an attached-or-detached
# target (`\s*[^\s|]+` — zero or more spaces then a run of non-whitespace,
# non-`|` characters, so both `2>/dev/null` and `2> /dev/null` match whole,
# and a `|` immediately after — a real pipe boundary, not part of any
# redirect target — is never swallowed into it: `>| out.log`'s `|` belongs
# to the OPERATOR alternative above, and a bare `>` followed by `|less` at a
# pipe boundary now correctly leaves `|less` for whatever parses pipes,
# instead of the pre-fix bug where an unmatched `>|` left `out.log` behind
# as a bare, unclaimed token because the lone `|` got eaten as if it were
# the (1-char) target).
#
# QUOTE-AWARE (08-25 round-3 fix, BLOCKER 1): a redirect-shaped substring
# inside a QUOTED commit message — `-m "A -> B"`, the mandated
# `Co-Authored-By: Claude <noreply@anthropic.com>` trailer, `-m "bump
# n>=3"`, `-m "retry: 2>1"` — used to also get torn apart here, which made
# the CLEANED string untokenizable downstream (`_lib.git_segments` ->
# untokenizable sentinel -> `writing_commit_segments == []`) and, before the
# defensive net below existed, silently widened `_churn_observe`'s recorded
# target set to the WHOLE staged index — i.e. other agents' in-flight files.
# Measured: 23 of the last 55 runtime commit messages and 28 of 60 CSA
# messages went from correct to wrong this way; the mandated Co-Authored-By
# trailer alone triggered it on every commit. Fixed by scanning the RAW
# string with `re.finditer` (so a match's TARGET half may still extend INTO
# an adjacent quoted argument — see `<<< "msg"` below) but rejecting any
# candidate match whose OWN START position falls inside a quoted span (per
# `_quoted_positions`, built with the exact same single/double-quote
# state-walk `_lib._split_segments` uses — no backslash-escape handling,
# deliberately matching that function's own simplification): a `>`/`<`
# that is itself quoted text is never mistaken for a real operator, while a
# real, UNQUOTED operator is still allowed to consume a directly-adjacent
# quoted target the way a shell actually would (`<<< "msg"` -> the whole
# thing is one here-string expression and is removed entirely, never
# leaving a stray bare `msg` token behind after the surrounding quotes are
# later stripped by shlex). Local to this observer only — NOT a fix to the
# shared tokenizer (parked; see churn_phase0_measure.md's "Not in scope").
_REDIRECT_INLINE_RE = re.compile(r"(?:\d+|&)?(?:>\||>>?|<<<|<<?)(?:&(?:\d+|-)|\s*[^\s|]+)?")


def _quoted_positions(command: str) -> list:
    """Boolean mask, one entry per character of `command`: True where that
    character lies inside a single- or double-quoted span (the delimiter
    chars themselves included), False otherwise.

    A simplified quote-state walk (no backslash-escape and no `$'...'` ANSI-C handling; the shared `_lib._split_segments`
    models both since #nnnn part a, rounds 7-8, so this mask is NOT a mirror of it any more). That is acceptable only
    because its sole caller, gate 6's churn observer, never denies: a redirect left in or stripped out of a path list
    can change what churn counts, never what a gate allows. Do not reuse it for a decision. It returns
    a per-character mask rather than a list of segments, since
    `_strip_redirects` needs to ask "is THIS match's start position quoted?"
    at an exact string offset, not "what are the segment boundaries?" (which
    would also split on `&`/`|`/`;`/`(`/`)`, exactly the characters a
    redirect/here-string expression must be allowed to span across — see the
    `2>&1 &&` chaining case in `_REDIRECT_INLINE_RE`'s own comment).
    """
    mask = [False] * len(command)
    q = None
    for i, c in enumerate(command):
        if q:
            mask[i] = True
            if c == q:
                q = None
            continue
        if c in ("'", '"'):
            mask[i] = True
            q = c
    return mask


def _strip_redirects(command: str) -> str:
    """Remove every UNQUOTED shell-redirect expression from a raw command
    STRING, leaving quoted text (single- or double-quoted) untouched.

    Applied ONCE, before any tokenization/path resolution — see
    _REDIRECT_INLINE_RE's comment for why filtering the already-resolved
    path list (the retired _filter_redirect_tokens) could never be made
    correct, and for the quote-awareness fix (B1, 08-25 round 3). Scans the
    RAW string with `_REDIRECT_INLINE_RE.finditer`; a candidate match is
    replaced with a single space (never empty-string concatenation, so
    removing an operator can never fuse two adjacent real tokens into one)
    UNLESS its own start position is inside a quoted span per
    `_quoted_positions` — that candidate is left exactly as written instead
    (it's quoted TEXT, not a real shell redirect). Never raises: the mask
    build and the regex scan can't fail on a string input.
    """
    if not command:
        return command
    mask = _quoted_positions(command)
    out = []
    last = 0
    for m in _REDIRECT_INLINE_RE.finditer(command):
        start = m.start()
        if mask[start]:
            continue  # the operator itself is quoted text -- leave it alone.
        out.append(command[last:start])
        out.append(" ")
        last = m.end()
    out.append(command[last:])
    return "".join(out)


def _churn_observe(
    ev: dict,
    command: str,
    where: str,
    repo_root: str | None = None,
    staged: list | None = None,
) -> None:
    """Gate 6: churn_tracker. A PURE OBSERVER — NEVER returns a _Block, so it
    cannot itself deny/delay a commit (see churn_tracker.py's module docstring
    and pretooluse_bash's own GATE ORDER note above). Records this commit's
    target paths and logs one "churn-flagged" entry per path that just
    crossed the configured threshold. Only impure for a real, writing `git
    commit` (mirrors every other gate's discipline). Never raises: any
    failure is swallowed, since an observer must never affect the commit
    it's watching.

    Deliberately does NOT accept (or reuse) the caller's already-resolved
    `targets` the way gates 3b/4 do (NIT 25) — that list is derived from the
    RAW, redirect-dirty command (gates 3b/4 tolerate that leakage; this
    observer cannot, see _REDIRECT_INLINE_RE's comment) and reusing it here
    would just reintroduce the exact bug this fix removes. Instead this
    ALWAYS re-derives its own target list from `_strip_redirects(command)`.
    `staged` (the pre-read git index, when the caller already has one) is
    still reused so re-deriving never re-runs `git diff --cached` for the
    same event (NIT 25 actual expensive part — the git-segment parse
    itself is pure and cheap to redo); `repo_root` is reused the same way it
    always was.

    DEFENSIVE NET (B1, 08-25 round 3): `should_guard(ev)` above already
    proved the RAW `command` carries a real writing commit segment (it is
    literally `bool(writing_commit_segments(command))`). If stripping this
    command redirects destroys that parseability — either the cleaned string
    hits the untokenizable sentinel, OR (round-4 blocker) it still parses to
    a writing commit segment but the strip destroyed the `--` pathspec that
    the raw command carried — that is `_strip_redirects` own bug, never a
    genuine "nothing to observe" case. `_commit_target_paths` own fallback
    ("no segments, use the WHOLE staged index") must never fire for a parse
    failure this function caused: that would silently record every OTHER
    agent in-flight staged file against this commit. So: try the cleaned
    command first; if it has no writing commit segments at all, fall back to
    the untouched RAW command instead (should_guard guarantees it parses),
    accepting the narrower, already-documented heredoc-pollution risk
    `_strip_redirects` exists to avoid, rather than the far worse
    staged-index leak. Second half of the same net: even via the RAW
    fallback, never record a path outside the commit own declared pathspec
    when one actually exists (`_declared_pathspec`) — only a genuinely
    pathspec-less or `--include` commit (judged/BLOCKed by gate 3, not
    silently widened here) may legitimately produce a target set wider than
    its pathspec.
    """
    if not css.should_guard(ev):
        return
    try:
        cleaned = _strip_redirects(command)
        raw_has = _declared_pathspec(command)[1]
        cleaned_has = _declared_pathspec(cleaned)[1]
        # Third net condition (round-4 blocker): stripping can leave a string
        # that STILL parses to a writing commit segment but with an emptied
        # pathspec (an embedded literal '"' desyncs the quote walk, so a
        # later <word> is stripped through the `--` boundary). Raw wins then
        # too — never let a strip-destroyed pathspec fall through to
        # _commit_target_paths' whole-staged-index default.
        use_raw = (not css.writing_commit_segments(cleaned)) or (
            raw_has and not cleaned_has
        )
        source = command if use_raw else cleaned
        targets = _commit_target_paths(ev, source, where, staged)
        pathspec, has_pathspec = _declared_pathspec(source)
        if has_pathspec:
            pathspec_set = set(pathspec)
            targets = [t for t in targets if t in pathspec_set]
        if not targets:
            return
        if repo_root is None:
            repo_root = ct.repo_root_of(where) or where
        window = ct.window_from_env()
        threshold = ct.threshold_from_env()
        result = ct.observe_commit_for_event(
            _lib.CHURN_DIR, _lib.LAST_REVIEWED, repo_root, targets, window, threshold
        )
        for path, count in sorted(result.get("newly_flagged", {}).items()):
            _lib.log(ct.HOOK_NAME, "churn-flagged", path=path, count=count, repo=repo_root)
    except Exception:
        return


def resolve_block(
    ev: dict,
    command: str,
    where: str,
    out: dict | None = None,
    *,
    second_reading: bool = False,
    raw_cwd: tuple[str, bool] | None = None,
) -> tuple[_Block | None, dict]:
    """Run all eight gates in order; return the FIRST block (with its log detail).

    `out` (optional, default None — every pre-existing caller and test keeps
    its 3-arg call unchanged): when a dict is supplied, the repo root this
    function ALREADY resolves for gates 3/4 is written into it under
    "repo_root" so `_finish` can put it on the enforcement row (telemetry plan
    §4.2a) without paying for a second `git rev-parse` subprocess. It is
    strictly an out-channel: nothing in this function ever reads it, so a
    caller passing None loses only the reuse, never a decision. "repo_root" is
    only ever set for a GUARDED (writing `git commit`) event — the non-commit
    path deliberately resolves no repo root at all. "chain_failed" (#nnnn)
    is set to the exception's type name when the blanket handler at the bottom
    caught an error, so `main` can still ask on a git state op the chain never
    judged; a caller passing None loses that signal, never a decision.

    Gate 2b (block_commit_wrapper, GH OtherApp #nnnn, 2026-10-22) sits between
    gates 2 and 3: it denies a command that RUNS scripts/safe_commit.py, which
    spawns git itself and so would otherwise skip gates 3, 3b, 3c and 4. It is
    placed after gates 1 and 2 (their verdict on the same command wins) and
    BEFORE gate 3 so its verdict needs no repo or index read. Unlike every gate
    after it, it fails CLOSED on its own error: _commit_wrapper_block catches a
    throw and returns a `gate-internal-error:<ExceptionType>` block, so the
    blanket handler at the bottom of this function (which allows) is never the
    one to decide a command that mentions safe_commit.

    Gate 3b (precommit_review_gate, added 2026-08-19 on operator direction —
    "it shouldn't run after the commit, it should run before the commit")
    sits between gates 3 and 4: it denies a `git commit` whose exact pending
    content has no code review on record. It is placed before gate 4 so a
    review-denied commit never claims the per-worktree commit mutex.

    Gate 3c (dirty_precommit_config, #nnnn item 3, 2026-08-30) sits
    between 3b and 4 for the same reason: it denies a pathspec commit that
    is GUARANTEED to fail pre-commit's own config-staleness check (a dirty
    `.pre-commit-config.yaml`) before gate 4 ever takes a claim for it —
    see _dirty_precommit_config_block's own docstring and the GATE ORDER
    note at the top of this module.


    Pure w.r.t. env policy (log-only vs enforce, master-off, escape hatch) — those
    decisions live in main(), EXCEPT gate 4, which must know enforcing() itself to
    decide whether to poll (see _file_claim_block). Gates 3 and 4 are the only
    BLOCKING impure gates among 1-4 (gate 3 reads the git index; gate 4 reads/
    writes the claim ledger), both only for a writing `git commit`. Gate 5
    (gh_issue_close_gate) is also impure (it shells to git to verify commit
    existence/ancestry) but only for a `gh issue close` command — orthogonal to
    gates 1-4's `git commit` trigger, see _gh_issue_close_block. Gate 5b
    (protected_board_guard) is PURE (no I/O beyond loading the static, on-disk
    protected-boards registry) and, like gate 5, orthogonal to every `git
    commit`-shaped gate — see _protected_board_block. Gate 6
    (churn_tracker) is reached ONLY when nothing earlier blocked (matching the
    established first-block-wins short-circuit every gate here already follows
    — recording a commit that a real deny actually prevented would be wrong)
    and can never itself contribute a block.

    NIT 25: gates 3, 4, and 6 each need the SAME two facts about a guarded
    `git commit` event — the staged index / resolved target paths, and the
    repo's toplevel — and each USED to independently re-derive them via its
    own `git` subprocess call. Computed ONCE here (only when `css.should_guard`
    says there's a real writing commit to look at at all — the common non-
    commit case pays for none of this) and threaded down as the `staged` /
    `targets` / `repo_root` params those gates now accept, cutting the git
    subprocess count for a guarded commit from up to 4 calls (read_staged_paths
    x3, repo_root_of x1) to 2 (one each).

    Readings (ExampleApp #nnnn v3): `main` runs this chain on the RAW command (as always) and, for each extra reading
    `_lib.extra_readings` builds (the certain-comment reading and the lenient one, each only when it differs from the raw
    text), once more on that STRIPPED command with `second_reading=True`, and takes the stricter result.
    `raw_cwd` is the raw run's `(effective_where, resolved)` pair when the raw run was a guarded commit (it is written to
    `out["cwd_pair"]`); in the second reading a commit whose resolved directory differs from it is denied as unresolvable
    (the two readings do not agree where the commit runs). The second reading never runs the three gates that write state: the
    issue-create observer, gate 4 (a file claim and the per-repo commit mutex) and gate 6 (a churn row). PostToolUse releases a
    claim only when the RAW command is a git commit, so a claim made for a commit only a stripped reading sees would never be
    released (it would hold the paths for 300 s and the mutex for 60 s). Residual: such a hidden commit is not claimed, exactly
    as at HEAD.

    Never raises: any error degrades to no-block (reported on `out` as
    "chain_failed" when `out` is a dict).
    """
    try:
        # Issue-creation quality observer (#nnnn, WS1 Phase D): a PURE
        # OBSERVER that can never block, called unconditionally and first —
        # ordering relative to every blocking gate below is immaterial to
        # THIS call's own outcome (it never returns one), but firing it
        # before any early return guarantees a `gh issue create`/`gh_issue.sh
        # create` command is always observed regardless of what (if
        # anything) later gates decide about the SAME command. See
        # _issue_create_observe's own docstring.
        if not second_reading:
            _issue_create_observe(command, where)

        b = _branch_ops_block(command)
        if b is not None:
            return b, {}
        b = _head_overwrite_block(ev)
        if b is not None:
            return b, {}
        b = _gcloud_identity_block(command)
        if b is not None:
            return b, {}
        b = _process_env_listing_block(command)
        if b is not None:
            return b, {}
        b = _unscoped_commit_block(ev)
        if b is not None:
            return b, {}
        b = _commit_wrapper_block(command)
        if b is not None:
            return b, {}
        b = _land_door_block(command, where)
        if b is not None:
            return b, {}

        guarded = css.should_guard(ev)
        # Gate 2b's neighbour: a commit whose directory the text does not name is denied here, before any gate
        # resolves a repo from it (#nnnn part a; see _unresolvable_cwd_block).
        effective_where, cwd_resolved = _lib.resolve_git_cwd(command, where) if guarded else (where, True)
        if not cwd_resolved:
            return _unresolvable_cwd_block(), {}
        if guarded and out is not None:
            out["cwd_pair"] = (effective_where, cwd_resolved)
        if (second_reading and guarded and raw_cwd is not None and raw_cwd[1]
                and os.path.normpath(raw_cwd[0]) != os.path.normpath(effective_where)):
            return _unresolvable_cwd_block(), {}  # the raw and the stripped reading put the commit in different directories
        # effective_where: the directory THIS command's git invocation actually
        # targets, honoring `git -C <path>` (the pattern this harness's own
        # system prompt tells agents to prefer over `cd <dir> && git ...`) —
        # NOT just the Bash tool's own cwd. Without this, a commit run via
        # `git -C /other/repo commit ...` read the WRONG repo's staged index
        # and claimed a commit-mutex token / recorded authorship against the
        # session's own cwd instead of the repo actually being committed to
        # (silent wrong-repo mutex + a review-gap-causing UNKNOWN_AUTHOR for
        # the real target repo). Since the #nnnn fix, a leading literal
        # `cd <dir> && git ...` prefix IS parsed too; since #nnnn part a the
        # whole command is walked (_lib.resolve_git_cwd: `cd`, `env -C`,
        # `sudo -D`, global `git -C`, nested bodies) and the directory of the
        # segment that CARRIES the commit decides. A directory the text does
        # not name was denied above, so it never reaches the fallback here.
        staged = css.read_staged_paths(effective_where) if guarded else None
        targets = _commit_target_paths(ev, command, effective_where, staged) if guarded else None
        # real_repo_root: the ACTUAL resolved toplevel, or None when it can't
        # be resolved (non-repo cwd, no git, timeout) — used for gates 3/4,
        # which must never claim a commit-mutex token or run an absolute-path
        # bulk-pathspec check against a made-up fallback path. churn_repo_root
        # keeps the pre-existing `or where` fallback (any string is a fine
        # bucketing key for the churn observer, which is not correctness-
        # sensitive the way the mutex/bulk-pathspec checks are).
        real_repo_root = ct.repo_root_of(effective_where) if guarded else None
        # A directory the command's own text moved the commit to that is no repo: git would fail there, so the deny
        # costs nothing, and gates 3, 3b and 4 all ALLOW when they find no repo root. This closes the whole "the
        # walk says non-repo, so the gates allow" class, whatever shape of command got the walk there (#nnnn
        # part a, B1). A session cwd that is itself no repo (the command moved nothing) is left to the gates as
        # before: the hermetic tests of gates 3, 4 and 6 run there on purpose.
        if (guarded and not real_repo_root
                and os.path.normpath(effective_where) != os.path.normpath(where)):
            return _unresolvable_cwd_block(), {}
        churn_repo_root = (real_repo_root or effective_where) if guarded else None
        # Telemetry plan §4.2a: hand the ALREADY-resolved repo root back to
        # _finish for the enforcement row. Best-effort and non-load-bearing —
        # a failure here must never affect which gate blocks, so it is
        # swallowed and _finish simply resolves it itself.
        if out is not None:
            try:
                out["repo_root"] = real_repo_root
            except Exception:
                pass

        b, detail = _staged_scope_block(ev, effective_where, staged, real_repo_root)
        if b is not None:
            return b, detail
        b, detail = _precommit_review_block(
            ev, command, effective_where, staged, real_repo_root
        )
        if b is not None:
            return b, detail
        b = _dirty_precommit_config_block(command, effective_where, real_repo_root)
        if b is not None:
            return b, {}
        # Gates 4 and 6 write state under the event's tool_use_id (a claim, a churn row). PostToolUse releases a claim only when the
        # RAW command is a git commit (posttooluse_bash.should_release), so a claim made for a commit only a stripped reading sees
        # would never be released and would block other agents until its TTL. The second reading therefore never runs them.
        if not second_reading:
            b, detail = _file_claim_block(ev, command, effective_where, targets, real_repo_root, staged)
            if b is not None:
                return b, detail
        b, detail = _gh_issue_close_block(ev, command)
        if b is not None:
            return b, detail
        b = _protected_board_block(command)
        if b is not None:
            return b, {}
        if not second_reading:
            _churn_observe(ev, command, effective_where, churn_repo_root, staged)
        return None, {}
    except Exception as exc:  # gates already fail-safe internally; main() still asks on a git state op (#nnnn)
        if out is not None:
            out["chain_failed"] = type(exc).__name__
        return None, {}


def _escape_hatch_active() -> bool:
    """CSA_ALLOW_GIT_STATE_OPS=1 in the hook's OWN process env."""
    return os.environ.get(_ESCAPE_VAR, "") == "1"


def _log_fields(
    ev: dict | None, where: str, repo_root: str | None, detail: dict | None = None
) -> dict:
    """The identity fields MERGED UNDER `detail`, as ONE dict to splat into
    `_lib.log(**...)`.

    Merging rather than splatting two dicts side by side is load-bearing, not
    style. `**a, **b` in a call raises `TypeError: got multiple values for
    keyword argument` the instant the two share a key — which CRASHES the hook
    and, under enforcement, turns a would-be deny into an unguarded allow. That
    is not hypothetical: `gh_issue_close_gate` (gate 5) already puts a `repo`
    key in its detail dict (gh_issue_close_gate.py:686) holding a GitHub
    `owner/name` SLUG — a different thing entirely from this module's
    filesystem repo ROOT. Five existing tests in test_pretooluse_bash.py's
    TestGateGhIssueClose / TestBashGateShEndToEnd caught exactly that crash.

    `detail` WINS every collision, deliberately: a gate's own field is the
    authoritative one for its row, and this telemetry change must not alter
    what any pre-existing row contained. So a gh-issue-close row keeps its
    `repo` slug and simply gets no filesystem repo root — the honest outcome,
    since that row's `repo` means something else and silently overwriting it
    would corrupt both readings.

    Never raises: identity resolution is fully guarded below, and a bad
    `detail` degrades to identity-only rather than losing the row.
    """
    fields = _identity_safe(ev, where, repo_root)
    try:
        if detail:
            fields.update(detail)
    except Exception:
        return dict(detail) if isinstance(detail, dict) else {}
    return fields


def _identity_safe(ev: dict | None, where: str, repo_root: str | None) -> dict:
    """`_identity` behind an OUTER guard, so the fail-open contract does not
    depend on `_identity`'s own internal try/except staying correct.

    This wrapper is not redundant belt-and-braces: at a call site the identity
    dict is SPLATTED into `_lib.log(**...)`, and the splat is evaluated BEFORE
    log() is entered — so an exception escaping `_identity` propagates out of
    `_finish` entirely, past log()'s own guards, and crashes the hook. A
    crashed PreToolUse hook is precisely the "telemetry failure changes the
    command's outcome" the plan forbids. Proven by test:
    TestBashEntryPointFailOpen::test_denied_command_stays_denied_when_identity_explodes
    fails without this wrapper.

    Every identity call site MUST use this, never `_identity` directly.
    """
    try:
        return _identity(ev, where, repo_root)
    except Exception:
        return {}


def _identity(ev: dict | None, where: str, repo_root: str | None) -> dict:
    """Identity kwargs for THIS entry point's enforcement rows (telemetry plan
    §4.2 4a / §4.2a). Returns a dict to splat into ``_lib.log``.

    NO ``agent_type`` — DELIBERATELY, and this is the one thing about this
    function not to "fix". A ``PreToolUse:Bash`` payload describes a shell
    command, not a dispatch: ``tool_input.subagent_type`` (the field
    ``_lib.subagent_type`` reads, and the only source either gate has for an
    agent type — agent_budget.py:970, model_pin_gate.py:623) exists ONLY on a
    ``Task`` payload. Synthesizing one here would be fabrication. The
    consequence is recorded in the plan and accepted: commit-blocking denials
    get SESSION-level attribution, not per-agent-type attribution; the latter
    is a read-side join on ``session`` + ts against ``spend.jsonl``, never a
    field.

      session   — ``_lib.session_id``; the "nosession" sentinel is dropped by
                  ``_lib._identity_fields``, never written.
      repo      — the repo root gates 3/4 already resolved for this event when
                  it is a guarded `git commit` (threaded in via
                  ``resolve_block``'s `out` channel, so no second subprocess).
                  When that is absent — every NON-commit block, i.e. gates
                  1/1b/2, which deliberately resolve no repo root — it is
                  resolved here, ONLY on the block path (`_finish` calls this
                  only after a gate has already blocked), so an allowed
                  command still pays nothing.

    §4.2a is why `repo` matters at all: all 2,234 historical `gate:
    file_claims` denial rows carry no repo and no cwd, which is what made the
    friction ratio's numerator un-joinable to a per-repo denominator.

    FAIL-OPEN: every failure degrades to {} — identity is telemetry, and a
    telemetry failure must cost the fields, never the row, and never the
    command's allow/deny outcome. The kill-switch short-circuits before the
    repo-root subprocess can be spawned.
    """
    try:
        if not _lib.log_identity_enabled():
            return {}
        out: dict = {}
        try:
            out["session"] = _lib.identity_or_none(_lib.session_id(ev or {}))
        except Exception:
            out["session"] = None
        resolved = repo_root
        if not resolved and where:
            try:
                resolved = ct.repo_root_of(where)
            except Exception:
                resolved = None
        out["repo"] = _lib.identity_or_none(resolved or "")
        return out
    except Exception:
        return {}


def _escaped(block: _Block) -> bool:
    """True when `block` is let through by the git-state escape hatch (gate 1/1b/1c/2 only, from the hook's OWN
    env, never for the inline tripwire). Shared by `_finish` and `_deny_emitted` so the two cannot disagree."""
    return bool(
        block.git_state
        and block.reason != "inline-escape-var-forbidden"
        and _escape_hatch_active()
    )


# #nnnn fail-safes. Cheap regexes, used only when the real check could not run: a broken gate 7 (any command
# that could be outward) and a faulted gate chain (any git state verb). Accepted cost: while a gate is broken, every
# gh / gcloud command asks in the main session and is denied in a subagent; the log row makes that loud.
_OUTWARD_FAILSAFE_RE = re.compile(
    r"\bgit\b.*\b(push|filter-branch)\b|\bgh\s|\bgcloud\s|\bfirebase\b|\bbq\s+rm\b", re.S
)
_GATE1_FAILSAFE_RE = re.compile(r"\bgit\b.*\b(checkout|switch|stash|reset|rebase|clean|restore|worktree)\b", re.S)


def _failsafe_text(command: str) -> str:
    """The command with backslash-newline continuations joined and quotes dropped, for the fail-safe regexes only."""
    return command.replace("\\\n", "").replace("'", "").replace('"', "")


def _ask_gates(
    command: str,
    where: str,
    session_id: str = "",
    in_subagent: bool = False,
    extra_asks: list[str] | None = None,
    commands2: list[str] | None = None,
    ev: dict | None = None,
) -> None:
    """Gates 7 (P1.3 outward / irreversible actions), 8 (P6 write to a governed path) and 9 (rm_scratch_gate, opt-in by
    marker ~/.claude/.rm_gate_on, approved on 2026-10-22; the two settings rm rules are removed while it exists): ASK, never deny -- except inside a subagent (`in_subagent`, the event carries a
    non-empty `agent_id`), where nobody can answer a prompt and the same reason is emitted as a DENY instead.

    ALL THREE are evaluated. When both match, ONE ask names both reasons (one JSON object per hook run, and approving the
    first prompt must never silently approve a governed write the operator was not told about). Each gate has its
    own import guard: a broken gate module must never wedge the dispatcher. Gate 8 is INACTIVE unless the marker
    ~/.claude/.write_gate_on exists (wg.active() also honors CSA_NO_WRITE_GATE=1).

    Since the settings Bash ask rules are being replaced by these gates (#nnnn), no state may stay silent:
    `extra_asks` carries reasons `main` collected (a gate-1/1c block it did not emit, a gate-chain fault) and goes
    first in the one ask. Gate 7 fails SAFE: a load or analysis fault asks on any command `_OUTWARD_FAILSAFE_RE`
    matches. CSA_NO_OUTWARD_ASK=1 suppresses only gate 7's main-session ask; in a subagent the deny stands.

    CAR-22: gate 7 judges a push, PR open or merge by its target, in the event's own directory (`oag.pt_cwd(ev)`,
    unknown when `ev` is absent). A protected-target reason is never suppressed by CSA_NO_OUTWARD_ASK."""
    asks: list[str] = list(extra_asks or [])
    # ExampleApp #nnnn v3: every ask gate reads the RAW command and, when there is one, the STRIPPED second reading; the asks
    # of both go in (a reason already in the list is not repeated), so a comment can add an ask and never remove one.
    readings = [command, *(commands2 or [])]

    def _add(msg: str) -> None:
        if msg not in asks:
            asks.append(msg)

    for cmd in readings:
        try:
            import outward_action_gate as oag

            pt_dir = oag.pt_cwd(ev) if ev is not None else None
            pt_trusted = oag.SUBAGENT_CWD_TRUSTED if in_subagent else oag.EVENT_CWD_FOLLOWS_CD
            reason = oag.find_outward(cmd, pt_dir, cwd_trusted=pt_trusted)
            if (reason and os.environ.get("CSA_NO_OUTWARD_ASK") == "1" and not in_subagent
                    and not oag.is_protected_target_reason(reason)):
                _lib.log(oag.HOOK_NAME, "outward-ask-suppressed", reason=reason, command=cmd[:500])
            elif reason:
                _lib.log(oag.HOOK_NAME, "ask", reason=reason, command=cmd[:500])
                _add(oag.message_for(reason))
        except Exception as exc:
            if _OUTWARD_FAILSAFE_RE.search(_failsafe_text(cmd)):
                _lib.log("outward_action_gate", "outward-gate-failed", error=type(exc).__name__, command=cmd[:500])
                _add("outward_action_gate: gate failed; outward action cannot be checked")
        try:
            import write_gate as wg

            if wg.active():
                import write_gate_bash as wgb

                wreason = wgb.find_gated_write(cmd, where or None)
                if wreason:
                    _lib.log(wgb.HOOK_NAME, "ask", reason=wreason, command=cmd[:500])
                    _add(wgb.message_for(wreason))
        except Exception:
            pass
    # Gate 9 is opt-in by marker (operator-approved 2026-10-22): no ~/.claude/.rm_gate_on, no rm_scratch_gate check.
    # While the marker exists the two settings rm rules are removed; removing the marker requires restoring them.
    rm_gate_on = os.path.exists(os.path.join(os.path.expanduser("~"), ".claude", ".rm_gate_on"))
    for cmd in readings:
        try:
            import rm_scratch_gate as rsg

            if rm_gate_on and rsg.FAST_PATH.search(cmd):
                try:
                    rreason = rsg.find_unsafe_rm(cmd, where or None, session_id=session_id)
                except Exception as exc:  # fail-safe: an analysis fault asks, never allows and never crashes
                    rreason = f"could not analyse a command containing rm ({type(exc).__name__})"
                if rreason:
                    _lib.log(rsg.HOOK_NAME, "ask", reason=rreason, command=cmd[:500])
                    _add(rsg.message_for(rreason))
        except Exception:
            if rm_gate_on and re.search(r"\brm\b", cmd, re.I):
                _lib.log("rm_scratch_gate", "ask", reason="gate failed to load", command=cmd[:500])
                _add("rm_scratch_gate: gate failed to load; recursive rm cannot be checked")
    if asks:
        msg = " Also: ".join(asks)
        if in_subagent:
            # A subagent has nobody to answer an ask (it hangs): hand it the same reason as a deny so it can adapt.
            _lib.log("ask_gates", "ask-as-deny", reason=msg[:300], command=command[:500])
            _lib.emit_pretooluse_deny(msg + " (denied rather than asked: this is a subagent and cannot be prompted)")
        else:
            _lib.emit_pretooluse_ask(msg)


def _finish(
    block: _Block | None,
    detail: dict,
    command: str,
    where: str,
    ev: dict | None = None,
    repo_root: str | None = None,
) -> int:
    """Terminal action for the resolved gate result. Returns exit code (ALWAYS 0).

    Thin wrapper over `_finish_emit` (which reports whether a deny was actually printed); every pre-existing
    caller and test keeps this int-returning signature."""
    _finish_emit(block, detail, command, where, ev=ev, repo_root=repo_root)
    return 0


def _finish_emit(
    block: _Block | None,
    detail: dict,
    command: str,
    where: str,
    ev: dict | None = None,
    repo_root: str | None = None,
) -> bool:
    """Does `_finish`'s work and returns True IFF it actually printed the deny object.

    `main` uses this to decide whether the ask gates (7, 8) may still run: the answer comes from the emit call
    itself, never from re-deriving `enforcing()` / the escape hatch a second time, so a deny and an ask can
    never both be printed and a printed deny can never be lost to a disagreeing second derivation.

      No block            -> allow (nothing emitted, nothing logged).
      git-state block + OWN-env escape hatch + NOT the inline tripwire
                          -> escape-allowed (log the escape, print no deny; `main`
                             still asks for a gate-1/1c block, #nnnn).
      block               -> LOG the would-block always; emit the canonical deny
                             ONLY when enforcing(); else print nothing (log-only;
                             `main` still asks for a gate-1/1c block, #nnnn).

    `ev` / `repo_root` (both optional, default None — every pre-existing
    caller and test keeps its 4-arg call unchanged) carry the identity
    telemetry plan §4.2 4a puts on these rows; see `_identity`. Both are
    read ONLY on a block path, so an allowed command is untouched. Neither
    can influence the decision: they are consumed exclusively as `_lib.log`
    kwargs, below the point where `block` has already been resolved.
    """
    if block is None:
        return False

    # Escape hatch: only for git-state blocks (gate 1/1b/2), only from the hook's
    # OWN env, and NEVER for the inline tripwire (a command string that smuggled
    # the var name). The index-scope gate (git_state=False) has no hatch.
    if _escaped(block):
        _lib.log(
            HOOK_NAME,
            "escape-allowed",
            gate=block.hook,
            reason=block.reason,
            command=command,
            **_log_fields(ev, where, repo_root),
        )
        return False

    # R6 (08-25 fix round): compute the REAL decision once, against the
    # event's OWN cwd (`where`), and pass it explicitly into log() as an
    # `enforce=` override. _lib.log's own internal "enforce" field defaults
    # to a bare, no-arg enforcing() call — which falls back to os.getcwd(),
    # i.e. the PROCESS's cwd, not the event's. Those two can genuinely
    # differ (e.g. a background hook invocation, or any caller whose event
    # payload names a different cwd than the process it's running in), so
    # without this override the logged `enforce` field could read False on a
    # would-block that was ACTUALLY denied (this function's own `enforcing
    # (where)` call two lines below is the real decision). The fields-
    # override loop in _lib.log (see its own docstring) applies caller kwargs
    # AFTER its structural default, so this simply wins.
    enforce = _lib.enforcing(where)
    _lib.log(
        HOOK_NAME,
        "would-block",
        gate=block.hook,
        reason=block.reason,
        command=command[:2000],
        enforce=enforce,
        **_log_fields(ev, where, repo_root, detail),
    )

    if enforce:
        _lib.emit_pretooluse_deny(block.message)
        return True
    # Log-only default: allow silently.
    return False


_RAW_AGENT_ID_RE = re.compile(r'"agent_id"\s*:\s*"[^"]')


def _parse_error_ask(message: str, raw: str) -> None:
    """#nnnn L2: a parse-error block that printed no deny (log-only, or the own-env escape) still asks, since no
    settings ask rule backs it. The payload is unreadable, so gates 7-9 cannot run and this is the one decision. When
    the raw text names a non-empty agent_id it is a subagent, which cannot answer a prompt, so it is denied instead."""
    if _RAW_AGENT_ID_RE.search(raw):
        _lib.log("ask_gates", "ask-as-deny", reason=message[:300], command=raw[:500])
        _lib.emit_pretooluse_deny(message + " (denied rather than asked: this is a subagent and cannot be prompted)")
    else:
        _lib.emit_pretooluse_ask(message)


def main() -> int:
    """Entry point. Reads stdin ONCE, runs the gates, emits/logs, returns 0."""
    _lib.arm_single_decision()  # one main() call == one hook run == at most one decision object
    # Master OFF switch — no-op allow before touching anything else.
    if _lib.disabled():
        return 0

    try:
        raw = sys.stdin.read()
    except Exception:
        raw = ""

    ev = _lib._parse_event(raw)

    if not ev:
        # Parse error: fail CLOSED only when the raw string mentions a git OR
        # gcloud token (delegated to each gate's own whole-word detector,
        # matching their respective main()s). Checked in gate order — git
        # first, matching every other gate-order tie in this dispatcher.
        if bbo._raw_mentions_git(raw):
            block = _Block(
                bbo.HOOK_NAME,
                "parse-error-with-git-token",
                "block_branch_ops: blocked git state-mutation "
                "(parse-error-with-git-token). This op is reserved for the operator. "
                "See ~/.claude/.enforcement/log.jsonl.",
                git_state=True,
            )
        elif bgi._raw_mentions_gcloud(raw):
            block = _Block(
                bgi.HOOK_NAME,
                "parse-error-with-gcloud-token",
                bgi._message_for("parse-error-with-gcloud-token"),
                git_state=True,
            )
        else:
            return 0  # no git/gcloud mention -> nothing to guard.
        if not _finish_emit(block, {}, raw[:2000], where=""):
            _parse_error_ask(block.message, raw)
        return 0

    # Only gate the Bash tool.
    if _lib.tool_name(ev) != "Bash":
        return 0

    command = _lib.bash_command(ev)
    where = _lib.cwd(ev)

    # `resolved` is resolve_block's out-channel for the repo root it already
    # computes for gates 3/4 (telemetry plan §4.2a) — reuse, not recompute.
    # An unguarded (non-commit) event leaves it empty and _identity resolves
    # the root itself, but only if a gate actually blocked.
    resolved: dict = {}
    # An exception in an earlier gate must never skip the ask gates (fail-open for gate 9): catch it, log it and
    # fall through. A deny that was already printed is reported by `_finish_emit`'s return value and still wins.
    denied = False
    block = None
    chain_failed = False
    try:
        block, detail = resolve_block(ev, command, where, resolved)
        denied = _finish_emit(
            block, detail, command, where, ev=ev, repo_root=resolved.get("repo_root")
        )
    except Exception as exc:
        chain_failed = True
        _lib.log("pretooluse_bash", "gate-chain-exception", error=type(exc).__name__, command=command[:500])
    # ExampleApp #nnnn v3, the extra readings: `_lib.extra_readings` gives up to TWO texts besides the raw one (the comment-stripped
    # "certain" reading and the "lenient" one), and the same chain runs on each; the stricter result wins. The raw run above is
    # today's behaviour and is never weakened: an extra run's deny or ask only ADDS to it. A fault in an extra run is NOT
    # ignored: it is logged and collected in `failed2`, and below, when that reading's text holds a git state op, the #nnnn
    # fail-safe asks (a deny in a subagent), because that reading may be the only one that sees the op. An extra run that
    # faulted on a text with no git state op adds nothing (raw only, as before).
    extras = _lib.extra_readings(command)
    blocks2: list = []
    failed2: list[str] = []  # extra readings whose chain faulted (resolve_block's chain_failed, or an exception out of the run)
    for command2 in extras:
        if denied:
            break
        try:
            resolved2: dict = {}
            block2, detail2 = resolve_block(
                _lib.with_command(ev, command2), command2, where, resolved2,
                second_reading=True, raw_cwd=resolved.get("cwd_pair"),
            )
            blocks2.append(block2)
            if resolved2.get("chain_failed"):
                failed2.append(command2)
            denied = _finish_emit(
                block2, detail2, command, where, ev=ev, repo_root=resolved2.get("repo_root")
            )
        except Exception as exc:
            failed2.append(command2)
            _lib.log("pretooluse_bash", "second-reading-exception", error=type(exc).__name__, command=command[:500])
    # #nnnn: with no settings ask rule behind them, a gate-1/1c/1d block that printed no deny (log-only, or the
    # own-env escape) still asks, or denies in a subagent; so does a git state op the chain never judged.
    extra_asks: list[str] = []
    ask_hooks = (bbo.HOOK_NAME, bgi.HOOK_NAME) + ((bpel.HOOK_NAME,) if bpel is not None else ())
    # The raw branch below is HEAD's if/elif, unchanged: a gate-chain fault on a git state op must still ask (#nnnn).
    if not denied and block is not None and block.hook in ask_hooks:
        extra_asks.append(block.message)
    elif (chain_failed or resolved.get("chain_failed")) and _GATE1_FAILSAFE_RE.search(_failsafe_text(command)):
        _lib.log("pretooluse_bash", "gate-chain-failsafe-ask", command=command[:500])
        extra_asks.append("pretooluse_bash: gate chain failed; git state change cannot be checked")
    # ExampleApp #nnnn v3: the extra readings only ADD asks, in a separate statement so HEAD's branch above is not reshaped.
    if not denied:
        for blk in blocks2:
            if blk is not None and blk.hook in ask_hooks and blk.message not in extra_asks:
                extra_asks.append(blk.message)
        for command2 in failed2:
            if _GATE1_FAILSAFE_RE.search(_failsafe_text(command2)):
                _lib.log("pretooluse_bash", "gate-chain-failsafe-ask", command=command[:500], reading="stripped")
                msg2 = "pretooluse_bash: gate chain failed; git state change cannot be checked"
                if msg2 not in extra_asks:
                    extra_asks.append(msg2)
    # Gates 7 (outward actions) and 8 (governed-file writes) are ASK gates ordered AFTER every deny gate: they run
    # whenever no deny was actually emitted -- including a log-only would-block and an escape-allowed block, which
    # print no deny (a gate-1/1c one rides in `extra_asks`) -- and ONE ask reports every reason that matched. `denied` is what
    # `_finish_emit` really printed, not a second derivation of the enforcement/escape decision.
    if not denied and not _lib.decision_emitted():
        _ask_gates(
            command,
            where,
            str(ev.get("session_id") or ""),
            in_subagent=bool(isinstance(ev.get("agent_id"), str) and ev.get("agent_id")),
            extra_asks=extra_asks,
            commands2=extras,
            ev=ev,
        )
    return 0


if __name__ == "__main__":  # pragma: no cover - exercised via subprocess in tests
    sys.exit(main())
