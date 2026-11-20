#!/usr/bin/env bash
# enforcement_doctor.sh — single "what's enforced right now" report for the
# Claude Code dev runtime. Read-only; never mutates state.
#
# Prints:
#   - RUNTIME_VERSION
#   - each hook wired in ~/.claude/settings.json  (event, matcher, command)
#   - the Python hook modules under ~/.claude/hooks/ (the live enforcement code)
#   - the land guard (gate 2c backstop): hook status and base-move audit for a local_merge repo
#   - the enforcement deny-set (block_branch_ops / block_unscoped_commit / ...)
#   - the reviewer-identity mode, activation dates and operator pause state
#   - a safety-core parity check (settings.json wiring vs. on-disk modules)
#   - whether CSA_ENFORCE / CSA_DISABLE_HOOKS / CSA_ALLOW_GIT_STATE_OPS are set
#   - a summary of ~/.claude/live-testing/allowlist.json
#   - browser pool home / size
#   - recent enforcement log tail (informational)
#
# The bash scripts this reporter once described are RETIRED to
# ~/.claude/scripts/legacy/. The live hooks are the Python modules under
# ~/.claude/hooks/ (run their suite: bash ~/.claude/hooks/run_tests.sh).

set -u

RUNTIME_VERSION="0.2.0"

CLAUDE_HOME="${HOME}/.claude"
SETTINGS="${CLAUDE_HOME}/settings.json"
HOOKS_DIR="${CLAUDE_HOME}/hooks"
ALLOWLIST="${CLAUDE_HOME}/live-testing/allowlist.json"
POOL_HOME="${CSA_BROWSER_POOL_HOME:-${CLAUDE_HOME}/.browser_pool}"
LOG_FILE="${CLAUDE_HOME}/.enforcement/log.jsonl"

echo "==================================================================="
echo " ExampleApp Claude Code Dev Runtime — enforcement_doctor"
echo " RUNTIME_VERSION: ${RUNTIME_VERSION}"
echo "==================================================================="

# ---- env flags -------------------------------------------------------------
echo
echo "[ environment flags ]"
_flag() {
  local name="$1" val="${2:-}"
  if [[ -n "$val" ]]; then echo "  $name = $val"; else echo "  $name = (unset)"; fi
}
_flag CSA_ENFORCE                "${CSA_ENFORCE:-}"
_flag CSA_DISABLE_HOOKS          "${CSA_DISABLE_HOOKS:-}"
_flag CSA_ALLOW_GIT_STATE_OPS    "${CSA_ALLOW_GIT_STATE_OPS:-}"
_flag "CSA_SKIP_REVIEW (inert since 08-20 -- its only consumer, task_completion_gate.py, is retired)" "${CSA_SKIP_REVIEW:-}"
_flag CSA_ANTHROPIC_CEILING      "${CSA_ANTHROPIC_CEILING:-}"
GLOBAL_ENFORCE_FILE="${CLAUDE_HOME}/.enforce"
if [[ -f "$GLOBAL_ENFORCE_FILE" ]]; then
  echo "  ~/.claude/.enforce (global marker) = present"
else
  echo "  ~/.claude/.enforce (global marker) = (absent)"
fi
# Mirrors _lib.py enforcing()'s actual precedence: CSA_DISABLE_HOOKS wins first,
# then CSA_ENFORCE=1, then the global marker file. (Per-project .claude/.csa-enforce
# markers are cwd-dependent and not reflected in this global summary.)
if [[ "${CSA_DISABLE_HOOKS:-}" = "1" ]]; then
  echo "  -> MASTER OFF: CSA_DISABLE_HOOKS=1 disables all hooks regardless of enforce state."
elif [[ "${CSA_ENFORCE:-}" = "1" || -f "$GLOBAL_ENFORCE_FILE" ]]; then
  echo "  -> ENFORCE MODE ACTIVE (global): hooks may emit real deny decisions in every project."
else
  echo "  -> DEFAULT MODE: LOG-ONLY globally (a per-project .claude/.csa-enforce marker may still enforce locally)."
fi

# ---- hooks in settings.json ------------------------------------------------
echo
echo "[ hooks wired in settings.json ]"
if [[ -f "$SETTINGS" ]]; then
  if command -v python3 >/dev/null 2>&1; then
    SETTINGS="$SETTINGS" python3 - <<'PY' 2>/dev/null || echo "  (could not parse settings.json)"
import json, os
p = os.environ["SETTINGS"]
try:
    with open(p) as f:
        d = json.load(f)
except Exception as e:
    print("  (error reading settings.json: %s)" % e); raise SystemExit(0)
hooks = d.get("hooks", {})
if not hooks:
    print("  (no hooks configured — PreToolUse enforcement is INACTIVE)")
else:
    for event, matchers in hooks.items():
        if not isinstance(matchers, list):
            continue
        for m in matchers:
            matcher = m.get("matcher", "*")
            for h in m.get("hooks", []):
                cmd = h.get("command", "")
                print("  %-14s matcher=%-24s -> %s" % (event, matcher, cmd))
PY
  else
    echo "  (python3 unavailable; raw grep)"
    grep -A3 '"hooks"' "$SETTINGS" 2>/dev/null | sed 's/^/  /' || true
  fi
else
  echo "  (no settings.json at $SETTINGS)"
fi

# ---- Python hook modules ---------------------------------------------------
echo
echo "[ Python hook modules — ~/.claude/hooks/*.py (live enforcement code) ]"
if [[ -d "$HOOKS_DIR" ]]; then
  _desc_hook() {
    case "$1" in
      _lib.py)                      echo "shared lib: event parse, enforce resolver, git tokenizer, log/emit" ;;
      block_branch_ops.py)          echo "PreToolUse:Bash gate 1 — block git state verbs (checkout/switch/stash/reset/rebase/restore/clean/branch -d; worktree list/prune/repair and restore --staged are carve-outs)" ;;
      block_head_overwrite.py)      echo "PreToolUse:Bash gate 1b — block 'git show/cat-file <ref>:<path> > <path>' self-overwrite redirects (GH #nnnn data-loss fix)" ;;
      block_unscoped_commit.py)     echo "PreToolUse:Bash gate 2 — block bulk/unscoped staging (add -A/-u/./:/ , commit -a)" ;;
      check_staged_scope.py)        echo "PreToolUse:Bash gate 3 — require a non-bulk pathspec on every writing commit; block a (path)set that sweeps out-of-scope files" ;;
      file_claims.py)               echo "PreToolUse:Bash gate 4 — path-scoped commit contest ledger (keyed on git common dir + repo-relative path, so worktrees of one repo contest) + per-worktree commit mutex (one commit in flight per worktree toplevel; prefix-matched, so a main-tree commit contests every commit in a lane nested under .claude/worktrees/)" ;;
      land_door_gate.py)            echo "PreToolUse:Bash gate 2c — ONE DOOR FOR LANDING: in a lane.land_mode local_merge repo deny typed git merge/pull/revert -m/read-tree -u|-m|--reset/update-ref on the base branch (also from a lane)/commit-tree/symbolic-ref HEAD/cherry-pick/am in the main tree (use lane.sh land, or do it in a lane); git merge|cherry-pick|am --continue denied in every tree; sees through leading redirections, shell-built program words and shell stdin scripts; lever CSA_NO_LAND_DOOR=1" ;;
      precommit_review_gate.py)     echo "PreToolUse:Bash gate 3b — REVIEW BEFORE THE COMMIT: deny a commit whose exact pending content has no code review on record (clear with record_review.py --pre-commit); lever CSA_NO_PRECOMMIT_REVIEW=1" ;;
      gh_issue_close_gate.py)       echo "PreToolUse:Bash gate 5 — gate GitHub issue-close on resolution evidence" ;;
      churn_tracker.py)             echo "PreToolUse:Bash gate 6 — PURE OBSERVER: logs commits-without-clean-review churn (never blocks)" ;;
      pretooluse_bash.py)           echo "PreToolUse:Bash — the single dispatcher running gates 1-6 + 2c/3b/3c above, first-block-wins" ;;
      posttooluse_bash.py)          echo "PostToolUse:Bash — releases the file_claims claim + records commit authorship (commit_authors.py) after a commit" ;;
      commit_authors.py)            echo "per-(repo,sha) commit-authorship ledger written after each commit (its task_completion_gate consumer is retired)" ;;
      block_prod_mutations.py)      echo "guard: block prod-targeting mutations (gcloud/bq/firestore/secrets)" ;;
      agent_budget.py)              echo "PreToolUse:Task 'gate' + mcp__playwright 'browser_pool' — advisory concurrency ledger" ;;
      redact_browser_phi.py)        echo "PostToolUse:mcp__playwright — scrub JWT/Set-Cookie/session tokens from results" ;;
      task_completion_gate.py)      echo "RETIRED 2026-08-19 (unregistered from settings.json) — review moved BEFORE the commit, see precommit_review_gate.py" ;;
      model_pin_parity.py)          echo "CLI — REPORT-ONLY: runtime agent pins + Opus sanction vs knowledge/model_policy.json; never blocks (#nnnn)" ;;
      check_safety_core_parity.py)  echo "Stop — assert settings.json wiring matches on-disk hook modules" ;;
      record_review.py)             echo "CLI — stamp the last-reviewed marker; --pre-commit records the review that opens gate 3b" ;;
      reviewer_identity.py)         echo "library (stdlib only) — verify a clean record's reviewer against its transcript (frozen key + REVIEW-VERDICT line), modes off/warn/enforce, operator pause; used by record_review.py, precommit_review_gate.py and audit_review_attribution.py" ;;
      record_plan_review.py)        echo "CLI — log-only plan-review outcome ledger (~/.claude/.review_state/plan_reviews.jsonl); not a gate" ;;
      review_risk_tier.py)          echo "CLI — advisory risk-tier classifier (trivial/moderate/high) that also names the reviewer of record (3rd TAB field), consulted before choosing full vs. cheap review; not wired into any gate" ;;
      settings_drift_guard.py)      echo "SessionStart: self-heals settings.json model/effortLevel to their committed HEAD value and removes a client-written modelSettings block HEAD does not carry; lever CSA_NO_SETTINGS_DRIFT_GUARD=1" ;;
      pre_commit_ratchet.py)        echo "pre-commit hook — per-commit skip ratchet for the CI-parity gate" ;;
      mint_prod_session.py)         echo "CLI — mint a scoped prod live-testing session" ;;
      sync_agent_rules.py)          echo "CLI — sync AGENT_RULES into the runtime contract" ;;
      no_artifact.py)               echo "RETIRED 2026-09-22 (deleted, unregistered from settings.json) — Anthropic Artifacts are permitted again by operator directive" ;;
      outward_action_gate.py)       echo "PreToolUse:Bash gate 7 — ASK (a DENY in a subagent) before push / PR create-merge / mutating gh api / release / workflow run / deploy / gcloud identity / bq rm / pushing wrappers; lever CSA_NO_OUTWARD_ASK=1" ;;
      write_gate.py)                echo "PreToolUse:Edit|Write|NotebookEdit|MultiEdit gate 8 — ASK before a write to a governed path (knowledge/write_gate_paths.json); also owns the marker ~/.claude/.write_gate_on, which alone switches on the Bash half; lever CSA_NO_WRITE_GATE=1" ;;
      write_gate_bash.py)           echo "PreToolUse:Bash gate 8 (called from pretooluse_bash.py) — ASK before a Bash write to a governed path; detects only the listed forms, see gate-chain.md Residual hole; ON when the marker exists, registered or not" ;;
      write_gate_report.py)         echo "SessionStart — report governed files changed since the last session (hash diff vs snapshot), then rebaseline; prints write gate INACTIVE if the marker vanished" ;;
      write_snapshot.py)            echo "PostToolUse:Edit|Write|NotebookEdit|MultiEdit — refresh an approved file's hash in .write_gate_state/snapshot.json; owns the out-of-gate queue + flock" ;;
      *)                            echo "" ;;
    esac
  }
  for f in "$HOOKS_DIR"/*.py; do
    [[ -e "$f" ]] || continue
    b="$(basename "$f")"
    printf '  %-28s %s\n' "$b" "$(_desc_hook "$b")"
  done
  echo
  echo "  suite: bash ~/.claude/hooks/run_tests.sh   (hooks/tests, tools/gtm/tests, hooks/tests/test_*.sh and the node workflow test; stops at the first failure; per-module coverage when pytest-cov is installed)"
else
  echo "  (no hooks dir at $HOOKS_DIR — Python hook system NOT installed)"
fi

# ---- land guard (gate 2c backstop; OtherApp #nnnn phase 4.3) -------------------
# Read-only. The reference-transaction hook (lane_reftx_guard.py) judges the base-branch updates
# that reach it; what it refuses and allows is decided by the guard and docs/runbooks/land_guard.md,
# not by this comment. The audit finds a base move that skipped the hook. Both run against the repo
# in $LANE_GUARD_REPO (default: the git repo of the current directory), only when lane.land_mode is
# local_merge. The doctor checks that one worktree: the one it runs from (or LANE_GUARD_REPO); it does not
# walk `git worktree list` to check the others. The mode is decided by the audit's own committed_manifest (the manifest committed at
# HEAD of the MAIN worktree, the one the installer and the audit read), never by the HEAD of the
# worktree the doctor happens to run from: a lane can lag the base branch or commit another mode.
# The python step also asks the land door (hooks/land_door_gate.py _land_info, which arms from the SAME manifest the
# audit reads, the one committed at HEAD of the main worktree; the installed shim's baked local_merge also arms it whatever that
# says (and its baked BASE is the base guarded unless the main HEAD still names that branch and the committed manifest names another), and the checked-out copies arm it (arm only) when the committed one cannot be read, GH #nnnn) whether it is armed and which base it guards, and prints lines: MODE, NOTE, BASES.
# MODE is one token: check (HEAD of the main worktree says local_merge, the door is armed and guards the same base the
# manifest names: check the guard), split_a:<why> (the door is armed but HEAD of the main worktree says pr, has no
# manifest or has no usable land_mode: FAIL, guard not checked; since the door follows the committed manifest this
# means the door fell back to a checked-out copy because the committed file is not JSON, or a shim that still bakes local_merge
# arms it after a committed flip to pr (reinstall or uninstall the guard), or the door and the audit read HEAD differently), split_c (HEAD of the main worktree says local_merge but the door is not armed: the door and the
# audit disagree; the guard is checked AND a FAIL names it), split_base (both say local_merge but the door guards another
# base than the committed manifest names: the guard is checked AND a FAIL names both bases), absent (no manifest
# committed and the door not armed: n/a), pr (dormant) or undetermined (FAIL). NOTE is empty or checkout_arms /
# checkout_disarms: the checked-out manifest of the main worktree and the committed one disagree about local_merge (a
# dirty or uncommitted edit; lane.sh reads the checked-out file, the door does not); it prints a WARN, never a FAIL,
# because the door follows the committed copy and is neither armed nor disarmed by the edit. BASES is "<door base>
# <committed base>" as refs/heads/ names (empty when none). "No manifest committed" is told apart from
# "git could not answer" with git rev-parse --verify -q HEAD^{commit} and then git ls-tree HEAD -- <manifest>:
# empty output is absent, a non-zero exit of either is undetermined (never absent: an unborn or broken HEAD or an
# unreadable object must not read as "the land guard does not apply"). The doctor prints n/a or dormant only when the door
# is not armed AND HEAD of the main worktree does not say local_merge. A manifest that is present but unreadable (not valid
# JSON, a land_mode that is not the string pr or local_merge), a repo that is not a repo, a git that cannot
# read HEAD or its tree and a python step that cannot run (this includes the import of land_door_gate) are
# undetermined: a FAIL. CSA_NO_LAND_DOOR=1 in the doctor's environment prints a WARN (the hook reads that lever
# from its own environment and then allows every command, whatever the manifests say).
# The doctor clears the git repo-location variables it inherited (GIT_DIR, GIT_WORK_TREE, GIT_COMMON_DIR and the rest, see
# _without_git_repo_env) before it asks the land door and before it resolves the default repo: the door's git calls pass the
# caller's environment on, so a GIT_DIR pointing at another repo replaces the main worktree the door reads (a split_a FAIL
# printed dormant) and changes the repo the default resolves to (GH #nnnn). The audit and the installer pass git an
# allowlisted environment and need no clearing.
echo
echo "[ gate 2c backstop: land guard (reference-transaction hook + base-move log) ]"
if [[ "${CSA_NO_LAND_DOOR:-}" == "1" ]]; then
  echo "  WARN: CSA_NO_LAND_DOOR=1 is set in this environment; the land door (hooks/land_door_gate.py) allows every command when the hook itself runs with that variable, whatever the manifests say; unset it so the door can arm"
fi
_SCRIPT_DIR="$(CDPATH='' cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# run "$@" with the git repo-location variables of the caller's environment removed (GH #nnnn); env -u is the same
# on macOS /usr/bin/env and GNU env, and an unset name is fine
_without_git_repo_env() {
  env -u GIT_DIR -u GIT_WORK_TREE -u GIT_INDEX_FILE -u GIT_COMMON_DIR -u GIT_OBJECT_DIRECTORY \
    -u GIT_ALTERNATE_OBJECT_DIRECTORIES -u GIT_NAMESPACE -u GIT_CEILING_DIRECTORIES \
    -u GIT_DISCOVERY_ACROSS_FILESYSTEM -u GIT_PREFIX "$@"
}
_GUARD_REPO="${LANE_GUARD_REPO:-$(_without_git_repo_env git rev-parse --show-toplevel 2>/dev/null || true)}"
_GUARD_INSTALL="${_SCRIPT_DIR}/lane_reftx_install.py"
_GUARD_AUDIT="${_SCRIPT_DIR}/lane_reftx_audit.py"
if [[ -z "$_GUARD_REPO" ]]; then
  echo "  (not inside a git repo; set LANE_GUARD_REPO to check one)"
elif [[ ! -f "$_GUARD_INSTALL" || ! -f "$_GUARD_AUDIT" ]]; then
  echo "  FAIL: lane_reftx_install.py / lane_reftx_audit.py not found next to this script (${_SCRIPT_DIR})"
else
  _GUARD_OUT="$(_without_git_repo_env python3 -I -B -c 'import sys
sys.path.insert(0, sys.argv[1])
import lane_reftx_audit as audit
sys.path.insert(0, sys.argv[3])
import land_door_gate as door
info = door._land_info(sys.argv[2])
armed = info is not None and info.local_merge
door_base = ("refs/heads/" + info.base_ref) if armed and info.base_ref else ""
repo = audit.locate(sys.argv[2])
manifest = None
if repo is None:
    committed = "undetermined"
elif audit.run_git(["rev-parse", "--verify", "-q", "HEAD^{commit}"], repo.main)[0] != 0:
    committed = "undetermined"
else:
    rc, listed = audit.run_git(["ls-tree", "HEAD", "--", audit.MANIFEST_PATH], repo.main)
    if rc != 0:
        committed = "undetermined"
    elif not listed.strip():
        committed = "absent"
    else:
        committed = None
if committed is None:
    manifest = audit.committed_manifest(repo)
    mode = manifest.mode if manifest is not None else ""
    committed = mode if mode in ("pr", "local_merge") else "unreadable"
note = ""
if repo is not None and committed in ("absent", "pr", "local_merge"):
    checkout_lm = door._read_lane(repo.main).get("land_mode") == "local_merge"
    if checkout_lm != (committed == "local_merge"):
        note = "checkout_arms" if checkout_lm else "checkout_disarms"
committed_base = manifest.base if manifest is not None and committed == "local_merge" else ""
if committed == "undetermined":
    out = "undetermined"
elif committed == "local_merge":
    out = "split_c" if not armed else ("check" if door_base == committed_base else "split_base")
elif armed:
    out = "split_a:" + committed
elif committed in ("absent", "pr"):
    out = committed
else:
    out = "undetermined"
print("MODE=" + out)
print("NOTE=" + note)
print("BASES=" + (door_base or "-") + " " + (committed_base or "-"))' "$_SCRIPT_DIR" "$_GUARD_REPO" "$_SCRIPT_DIR/../hooks" 2>/dev/null)"
  _GUARD_MODE="$(printf '%s\n' "$_GUARD_OUT" | sed -n 1p)"
  _GUARD_NOTE="$(printf '%s\n' "$_GUARD_OUT" | sed -n 2p)"
  _GUARD_BASES="$(printf '%s\n' "$_GUARD_OUT" | sed -n 3p)"
  _GUARD_BASES="${_GUARD_BASES#BASES=}"
  case "$_GUARD_NOTE" in
    NOTE=checkout_arms)
      echo "  WARN: the checked-out manifest of the main worktree says local_merge but the manifest committed at HEAD of the main worktree does not; the land door follows the committed manifest and is NOT armed here (lane.sh reads the checked-out file); commit the flip on the base branch to arm the door" ;;
    NOTE=checkout_disarms)
      echo "  WARN: the manifest committed at HEAD of the main worktree says local_merge but the checked-out copy does not (edited, deleted or unreadable); the land door follows the committed manifest and stays armed (lane.sh reads the checked-out file); bring the checked-out copy back in line with HEAD" ;;
  esac
  if [[ "$_GUARD_MODE" == "MODE=absent" ]]; then
    echo "  n/a: no lane manifest is committed at HEAD of the main worktree of $_GUARD_REPO; the land guard does not apply"
  elif [[ "$_GUARD_MODE" == "MODE=pr" ]]; then
    echo "  repo: $_GUARD_REPO -- lane.land_mode is 'pr' (manifest at HEAD of the main worktree): the guard is dormant here (nothing to check)"
  elif [[ "$_GUARD_MODE" == MODE=split_a:* ]]; then
    case "${_GUARD_MODE#MODE=split_a:}" in
      pr) _GUARD_WHY="says pr" ;;
      absent) _GUARD_WHY="has no manifest" ;;
      *) _GUARD_WHY="has no usable land_mode" ;;
    esac
    echo "  FAIL: the land door is armed here (from a checked-out manifest that says local_merge: the door falls back to one only when the manifest committed at HEAD of the main worktree cannot be read) but HEAD of the main worktree ${_GUARD_WHY}; the reftx guard is not checked; commit a readable manifest with the local_merge flip on the base branch, then lane.sh land-guard install (docs/runbooks/land_guard.md)"
  elif [[ "$_GUARD_MODE" != "MODE=check" && "$_GUARD_MODE" != "MODE=split_c" && "$_GUARD_MODE" != "MODE=split_base" ]]; then
    echo "  FAIL: could not determine lane.land_mode for $_GUARD_REPO (the manifest committed at HEAD of the main worktree is not valid JSON or has a land_mode that is not the string pr or local_merge, git could not read HEAD or its tree, the repo is not a git repo, or lane_reftx_audit.py or hooks/land_door_gate.py would not run); the land guard is not checked"
  else
    echo "  repo: $_GUARD_REPO (local_merge)"
    if [[ "$_GUARD_MODE" == "MODE=split_c" ]]; then
      echo "  FAIL: HEAD of the main worktree says local_merge but the land door is not armed here (the door arms from the manifest committed at HEAD of the main worktree, so the door and this doctor disagree: a git call failed in the door, or hooks/land_door_gate.py is out of date); the guard below is checked anyway"
    elif [[ "$_GUARD_MODE" == "MODE=split_base" ]]; then
      _DOOR_BASE="${_GUARD_BASES%% *}"; _COMMITTED_BASE="${_GUARD_BASES#* }"
      if [[ "$_DOOR_BASE" == "-" ]]; then _DOOR_BASE="no base_ref (every branch ref)"; fi
      if [[ "$_COMMITTED_BASE" == "-" ]]; then _COMMITTED_BASE="no base_ref"; fi
      echo "  FAIL: the land door guards ${_DOOR_BASE} but the manifest committed at HEAD of the main worktree names ${_COMMITTED_BASE} (the door takes its base_ref from the committed manifest, so the door and this doctor disagree: hooks/land_door_gate.py is out of date or read another HEAD); the guard below is checked anyway"
    fi
    # presence, hash, drift against the manifest, sh -n of the shim, executable baked
    # python/git/shasum/ps paths, a relative, empty or in-worktree core.hooksPath and worktrees that
    # disagree on it (GH #nnnn), global-scope hooksPath warning, log state: all in `status`
    _status="$(python3 -I "$_GUARD_INSTALL" --repo "$_GUARD_REPO" status 2>&1)"; _status_rc=$?
    printf '%s\n' "$_status" | sed 's/^/  /'
    if [[ $_status_rc -ne 0 ]]; then
      echo "  FAIL: the hook is missing or stale, or core.hooksPath is relative, empty or inside a worktree, or the worktrees resolve it differently; fix: lane.sh land-guard install (docs/runbooks/land_guard.md)"
    fi
    # log integrity and every base move: exit 1 = findings, 2 = could not run
    _audit="$(python3 -I "$_GUARD_AUDIT" --repo "$_GUARD_REPO" 2>&1)"; _audit_rc=$?
    printf '%s\n' "$_audit" | sed 's/^/  audit: /'
    case $_audit_rc in
      0) echo "  audit: clean (exit 0)" ;;
      1) echo "  FAIL: audit reported findings (exit 1); triage per docs/runbooks/land_guard.md" ;;
      *) echo "  FAIL: the audit could not run (exit ${_audit_rc})" ;;
    esac
  fi
fi

# ---- reviewer identity (OtherApp #nnnn) --------------------------------------
echo
echo "[ reviewer identity — clean records must bind to a verified reviewer ]"
if [[ -f "$HOOKS_DIR/reviewer_identity.py" ]] && command -v python3 >/dev/null 2>&1; then
  python3 - "$HOOKS_DIR" "$CLAUDE_HOME/.review_state" <<'PYEOF' 2>/dev/null || echo "  (could not read reviewer_identity.py)"
import sys, time
sys.path.insert(0, sys.argv[1])
import reviewer_identity as ri
now = time.time()
print(f"  mode now : {ri.safe_mode(now)}")
print(f"  WARN_FROM={ri.WARN_FROM}  ENFORCE_FROM={ri.ENFORCE_FROM}  PAUSE_HARD_STOP={ri.PAUSE_HARD_STOP}  LEGACY_ROWS_UNTIL={ri.LEGACY_ROWS_UNTIL}")
if ri.ENFORCE_FROM is None:
    print("  note     : ENFORCE_FROM is unset, so the identity check is OFF (activation commit not landed)")
ps = ri.pause_status(sys.argv[2], now)
if ps.honored:
    print(f"  PAUSE ACTIVE until {ps.expiry.splitlines()[0] if ps.expiry else '?'} (operator file; a renewal streak shows in audit_review_attribution.py as pause_streak_days)")
else:
    print(f"  pause    : not active ({ps.reason})")
PYEOF
else
  echo "  (reviewer_identity.py not installed — the identity check is absent)"
fi

# ---- enforcement deny-set --------------------------------------------------
echo
echo "[ enforcement deny-set (block_branch_ops.py + block_unscoped_commit.py + check_staged_scope.py + file_claims.py + pretooluse_bash.py gate 3c) ]"
cat <<'EOF'
  state verbs (any occurrence): checkout, switch, stash, reset, rebase, worktree
  branch                      : with -d / -D / --delete only (listing allowed)
  add                         : -A, --all, -u, --update, '.', ':/' (path-scoped adds ALLOWED)
  commit                      : -a, -am, --all
  commit pathspec (2026-08-17): MANDATORY on every writing commit segment — a commit with no
                                 `-- <pathspec>` is blocked (missing-pathspec); a whole-tree
                                 pathspec ('.', ':/', the repo root) is ALSO blocked
                                 (bulk-pathspec). Exemptions: real in-progress merge/cherry-pick/
                                 revert/rebase, or --allow-empty. Rollback: CSA_NO_REQUIRE_PATHSPEC=1
  staged scope                : the named pathspec (or, when exempted, the staged index) blocked
                                 if it sweeps out-of-scope / too many files / too many top dirs
  dirty-precommit-config      : gate 3c (#nnnn item 3) — a PATHSPEC commit is denied fast when
  (2026-08-30)                  this repo's `.pre-commit-config.yaml` has uncommitted changes
                                 (staged or not); a pathspec commit's temp index would carry a
                                 stale copy and pre-commit would fail on it regardless. EXEMPT when
                                 the commit's own pathspec already names the config. NOT retry-and-
                                 wait like the commit mutex below — recovery is review -> record ->
                                 config-only commit -> retry (see git-ops.md). Rollback:
                                 CSA_NO_DIRTY_CONFIG_GATE=1
  cross-worktree contest      : a commit's real paths are claimed as <git common dir>::<repo-relative path>,
                                 so the same file committed from the main tree and a lane (or two
                                 lanes) of one repo contests; two repos sharing a relative path do not
  commit mutex (2026-08-17)   : ONE commit in flight per worktree TOPLEVEL — a second agent's
                                 commit in the SAME worktree contests even with disjoint real paths
                                 (file_claims.py's synthetic per-worktree token). The token is
                                 PREFIX-matched, so a commit in the main tree contests every
                                 commit in a lane nested under <repo>/.claude/worktrees/ (lane.sh's
                                 layout), while two such lanes do not contest each other. A
                                 worktree outside the repo root contests nothing.
                                 Rollback: CSA_NO_COMMIT_MUTEX=1
  inline bypass tripwire      : any command STRING containing 'CSA_ALLOW_GIT_STATE_OPS' -> DENY
  escape hatch                : CSA_ALLOW_GIT_STATE_OPS=1 in the hook's OWN env only (git-state
                                 gates 1/1b/2 only — gates 3/3c/4's blocks have NO escape hatch, each
                                 has its own per-gate rollback lever instead)
  compound/eval segments      : a state-verb in ANY && ; | segment blocks the line; EVERY writing
                                 commit segment of a compound command is checked (gate 3)
  parse ambiguity             : fail CLOSED for git tokens under enforce; log-only otherwise
EOF

# ---- safety-core parity ----------------------------------------------------
echo
echo "[ safety-core parity (settings.json wiring vs. on-disk hook modules) ]"
if [[ -f "$HOOKS_DIR/check_safety_core_parity.py" ]] && command -v python3 >/dev/null 2>&1; then
  # Run the parity checker in enforce mode against a Stop event. It emits a
  # JSON block object on stdout only when there is drift; empty output == OK.
  _parity="$(printf '{"cwd":"%s"}' "$PWD" \
    | CSA_ENFORCE=1 python3 "$HOOKS_DIR/check_safety_core_parity.py" 2>/dev/null)"
  if [[ -z "$_parity" ]]; then
    echo "  OK — every wired hook command resolves to an existing module; no drift."
  else
    echo "  DRIFT DETECTED:"
    echo "    $_parity"
  fi
else
  echo "  (parity checker unavailable)"
fi

# ---- live-testing allowlist summary ---------------------------------------
echo
echo "[ live-testing allowlist ]"
if [[ -f "$ALLOWLIST" ]]; then
  if command -v python3 >/dev/null 2>&1; then
    ALLOWLIST="$ALLOWLIST" python3 - <<'PY' 2>/dev/null || echo "  (could not parse allowlist.json)"
import json, os
p = os.environ["ALLOWLIST"]
try:
    with open(p) as f:
        d = json.load(f)
except Exception as e:
    print("  (error reading allowlist.json: %s)" % e); raise SystemExit(0)
def count(k):
    v = d.get(k)
    return len(v) if isinstance(v, (list, dict)) else ("set" if v else 0)
print("  allowed_origins        : %s entr(y/ies)" % count("allowed_origins"))
print("  allowed_company_tenants: %s entr(y/ies)" % count("allowed_company_tenants"))
print("  test_recipients        : %s entr(y/ies)" % count("test_recipients"))
print("  denied_action_patterns : %s entr(y/ies)" % count("denied_action_patterns"))
PY
  else
    echo "  (python3 unavailable) file present: $ALLOWLIST"
  fi
else
  echo "  (no allowlist.json at $ALLOWLIST — prod live-testing NOT configured)"
fi

# ---- browser pool ----------------------------------------------------------
echo
echo "[ browser pool ]"
echo "  pool_home : $POOL_HOME"
if [[ -d "$POOL_HOME" ]]; then
  _size="$(find "$POOL_HOME" -maxdepth 1 -name 'slot-*' 2>/dev/null | wc -l | tr -d ' ')"
  echo "  pool_size : ${_size:-0} slot marker(s)"
else
  echo "  pool_size : (pool home absent)"
fi

# ---- enforcement log tail --------------------------------------------------
echo
echo "[ recent enforcement decisions ]"
if [[ -f "$LOG_FILE" ]]; then
  _n="$(wc -l < "$LOG_FILE" 2>/dev/null | tr -d ' ')"
  echo "  log: $LOG_FILE (${_n:-0} line(s)) — last up to 5:"
  tail -n 5 "$LOG_FILE" 2>/dev/null | sed 's/^/    /' || true
else
  echo "  (no enforcement log yet at $LOG_FILE)"
fi

echo
echo "RUNTIME_VERSION=${RUNTIME_VERSION}"
exit 0
