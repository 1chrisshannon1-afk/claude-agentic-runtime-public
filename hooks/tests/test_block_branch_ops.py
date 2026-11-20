"""Hermetic tests for hooks/block_branch_ops.py.

The behavioral spec is the proven bash guard's own harness
~/.claude/scripts/tests/test_git_guard.sh — EVERY vector there is reproduced
here as a pytest case (see TestPortedGitGuardVectors), then expanded with
main()/enforcement/log-only/escape-hatch/parse-error coverage.

Two layers of testing:
  * decision(command) — the PURE policy core. Trivially asserted, no I/O.
  * main() — the thin driver. Driven by feeding a JSON payload on stdin
    (monkeypatched) and capturing stdout + the JSONL decision log, all inside
    the hermetic `sandbox` fixture so the real ~/.claude is never touched.

Every test runs under the sandbox ($HOME + _lib path constants -> tmp dir) or at
minimum clean_env, so no real enforcement state, network, or git is involved.
"""

from __future__ import annotations

import io
import json
import os
import subprocess

import _lib  # noqa: F401  (ensures the hooks dir is on sys.path via conftest)
import block_branch_ops as bbo
import outward_action_gate as oag
import pytest

# ===========================================================================
# Helpers.
# ===========================================================================


def _blocked(command: str) -> bool:
    """Convenience: does the pure decision block this command?"""
    return bbo.decision(command)[0]


def _reason(command: str) -> str:
    return bbo.decision(command)[1]


def _run_main(monkeypatch, payload, *, env=None):
    """Feed a JSON payload (dict or raw str) to main() via stdin and capture.

    Returns (exit_code, stdout_str). Any env dict is applied with monkeypatch.
    """
    for k, v in (env or {}).items():
        monkeypatch.setenv(k, v)
    raw = payload if isinstance(payload, str) else json.dumps(payload)
    monkeypatch.setattr("sys.stdin", io.StringIO(raw))
    buf = io.StringIO()
    monkeypatch.setattr("sys.stdout", buf)
    rc = bbo.main()
    return rc, buf.getvalue()


def _is_deny(stdout: str) -> bool:
    """True iff stdout is the canonical PreToolUse deny object."""
    if not stdout.strip():
        return False
    try:
        obj = json.loads(stdout)
    except Exception:
        return False
    hso = obj.get("hookSpecificOutput", {})
    return hso.get("hookEventName") == "PreToolUse" and hso.get("permissionDecision") == "deny"


def _read_log(sandbox):
    """Return the parsed JSONL decision-log records (empty list if none)."""
    if not sandbox.log_file.exists():
        return []
    return [json.loads(line) for line in sandbox.log_file.read_text().strip().splitlines() if line]


# ===========================================================================
# PORTED VECTORS — one pytest case per assert_decision in test_git_guard.sh.
#
# Each (command, expected_block) pair is copied verbatim from the bash harness.
# This is the spec; if the module diverges from the proven guard, one of these
# fails. Parametrization keeps them 1:1 and greppable against the source.
# ===========================================================================


class TestPortedGitGuardVectors:
    # (command, should_block) — mirrors test_git_guard.sh assert_decision lines.
    VECTORS = [
        # ---- REQUIRED VECTORS from the task ----
        ("git   add   -A", True),  # extra whitespace
        ("git add --all", True),
        ("git -C /x add -A", True),
        ("GIT_DIR=x git reset --hard", True),
        ("true && git checkout -b x", True),  # compound
        ("git add ./modules/x.py", False),  # path-scoped
        ("git add path/A", False),  # path containing A
        ("git status", False),
        ("CSA_ALLOW_GIT_STATE_OPS=1 git reset --hard", True),  # inline bypass
        # ---- state verbs ----
        ("git checkout main", True),
        ("git switch -c feat", True),
        ("git stash", True),
        ("git stash pop", True),
        ("git rebase -i HEAD~2", True),
        ("git worktree add ../wt", True),
        ("git reset --soft HEAD~1", True),
        # ---- branch: delete blocked, listing allowed ----
        ("git branch -d feat", True),
        ("git branch -D feat", True),
        ("git branch", False),
        ("git branch --list", False),
        ("git branch -a", False),
        # ---- add: bulk blocked, path-scoped allowed ----
        ("git add .", True),
        ("git add -u", True),
        ("git add --update", True),
        ("git add :/", True),
        ("git add -Au", True),  # combined short
        ("git add modules/x.py y.py", False),
        ("git add -p", False),  # patch mode
        ("git add ./path/Apple.py", False),  # A in name
        # ---- commit: -a family blocked, path/-m allowed ----
        ('git commit -a -m "x"', True),
        ('git commit -am "x"', True),
        ("git commit --all", True),
        ('git commit -m "a message"', False),
        # ---- compound / pipe / eval-style ----
        ("echo hi | git checkout -", True),
        ("git status ; git reset --hard", True),
        ("false || git switch main", True),
        ("git status && git diff", False),
        ('git add file.py && git commit -m "x"', False),
        # ---- read-only verbs always allowed ----
        ("git diff", False),
        ("git log --oneline", False),
        ("git show HEAD", False),
        ("git fetch origin", False),
        ("git push origin HEAD", False),  # not a state verb
        # ---- global-arg stripping keeps state-verb detection ----
        ("git -c user.name=x reset --hard", True),
        ("git -C /repo checkout main", True),
        ("ENV=1 OTHER=2 git stash", True),
        ("/usr/bin/git reset --hard", True),  # abs path
        # ---- inline-bypass tripwire regardless of position ----
        ("echo CSA_ALLOW_GIT_STATE_OPS=1 && git add file.py", True),
        # ---- non-git commands always allowed ----
        ("ls -la", False),
        ("rm -rf build", False),
        ("gitfoo status", False),  # not git argv0
        ("mygit add -A", False),  # not git argv0
    ]

    @pytest.mark.parametrize("command,should_block", VECTORS)
    def test_decision_matches_bash_vector(self, command, should_block, clean_env):
        # The pure decision must agree with the proven bash guard's DRYRUN result.
        assert _blocked(command) is should_block, (
            f"{command!r}: expected block={should_block}, got {bbo.decision(command)}"
        )


# ===========================================================================
# Reason strings — assert the specific REASON the guard records, not just the
# boolean, so a regression that blocks for the wrong cause is caught.
# ===========================================================================


class TestDecisionReasons:
    @pytest.mark.parametrize(
        "command,reason",
        [
            ("git checkout main", "state-verb:checkout"),
            ("git switch main", "state-verb:switch"),
            ("git stash", "state-verb:stash"),
            # 2026-09-05: every MUTATING stash form stays blocked -- only
            # list/show (read-only) are carved out, per test_allow_reason_
            # is_not_a_block above.
            ("git stash push", "state-verb:stash"),
            ("git stash pop", "state-verb:stash"),
            ("git stash apply", "state-verb:stash"),
            ("git stash drop", "state-verb:stash"),
            ("git stash clear", "state-verb:stash"),
            ("git reset --hard", "state-verb:reset"),
            ("git rebase main", "state-verb:rebase"),
            ("git worktree add x", "state-verb:worktree"),
            ("git worktree remove x", "state-verb:worktree"),
            ("git worktree move x y", "state-verb:worktree"),
            ("git worktree", "state-verb:worktree"),
            ("git worktree lock x", "state-verb:worktree"),
            ("git worktree unlock x", "state-verb:worktree"),
            # bypass check: a compound command's SECOND segment being a
            # mutating worktree verb still blocks the whole line, same as
            # any other state verb (decision()'s per-segment scan).
            ("git worktree list && git worktree add x", "state-verb:worktree"),
            ("git branch -D feat", "branch-delete"),
            ("git add -A", "bulk-add"),
            ('git commit -a -m "x"', "commit-all"),
            ("CSA_ALLOW_GIT_STATE_OPS=1 git status", "inline-escape-var-forbidden"),
            # 2026-08-28 additions (agentic-systems-architect findings F1/F5):
            ("git restore modules/x.py", "state-verb:restore"),
            ("git restore --staged --worktree .", "state-verb:restore"),
            ("git clean -fdx", "state-verb:clean"),
            ("git clean -fd modules/", "state-verb:clean"),
        ],
    )
    def test_block_reason(self, command, reason, clean_env):
        block, got = bbo.decision(command)
        assert block is True
        assert got == reason

    @pytest.mark.parametrize(
        "command",
        [
            "git status",
            "git branch",
            "git add ./x.py",
            'git commit -m "x"',
            "ls",
            # 2026-08-28 addition (agentic-systems-architect finding F5):
            # read-only worktree enumeration/cleanup never mutates which
            # worktree an agent is IN, so it's allowed even though `worktree
            # add`/`remove`/etc. stay blocked as state verbs. `repair` is the
            # standard recovery for a `prune`-orphaned worktree (round-2
            # review finding 6) so it's allowed alongside them.
            "git worktree list",
            "git worktree prune",
            "git worktree repair",
            # trailing-flag forms and the prefix form all still resolve to
            # the same allowed subcommand (round-2 review finding 11).
            "git worktree list --porcelain",
            "git worktree prune -n",
            "git worktree prune --expire=now",
            "git -C /repo worktree list",
            # round-2 review finding 3: index-only restore ("unstage a
            # file") is gate 3's own printed recovery instruction and must
            # stay usable — it rewrites only the index, never the working
            # tree, so it can't destroy a peer session's uncommitted edits.
            "git restore --staged modules/x.py",
            "git restore -S modules/x.py",
            # 2026-09-05 addition (workflow audit into gate-denial friction):
            # `stash list`/`show` never touch the working tree -- mirroring
            # the worktree/restore carve-outs above. Measured: 60% of a
            # week's state-verb:stash denials were `stash list`, mostly
            # agents diagnosing pre-commit's own internal stash/restore race
            # (this file's top-of-file comment), a workflow this block was
            # itself obstructing.
            "git stash list",
            "git stash show",
            "git -C /repo stash list",
        ],
    )
    def test_allow_reason_is_not_a_block(self, command, clean_env):
        block, reason = bbo.decision(command)
        assert block is False
        assert reason in ("no-git-state-verb", "empty-command")

    def test_empty_command_allowed(self, clean_env):
        assert bbo.decision("") == (False, "empty-command")
        assert bbo.decision("   ") == (False, "empty-command")
        assert bbo.decision("\t\n ") == (False, "empty-command")


# ===========================================================================
# #nnnn item 3b — word-boundary fix for the untokenizable-with-git
# sentinel. The fix touches ONLY _lib.git_segments' sentinel path (an
# untokenizable segment's own ambiguity check); every ALREADY-tokenizable
# vector below must decide byte-for-byte identically before and after it —
# this is the mandatory regression set the plan names explicitly.
# ===========================================================================


class TestItem3bWordBoundaryRegressionSet:
    @pytest.mark.parametrize(
        "command,should_block,reason",
        [
            ("git worktree add ../wt", True, "state-verb:worktree"),
            ("git -C /repo checkout main", True, "state-verb:checkout"),
            ("foo $(git stash)", True, "state-verb:stash"),
            ("git restore --worktree modules/x.py", True, "state-verb:restore"),
            ("git restore --staged modules/x.py", False, "no-git-state-verb"),
            ("git add -Au", True, "bulk-add"),
            ("git commit -a -m x", True, "commit-all"),
        ],
    )
    def test_regression_set_unchanged(self, command, should_block, reason, clean_env):
        block, got_reason = bbo.decision(command)
        assert block is should_block
        assert got_reason == reason

    def test_rm_rf_dot_git_stays_out_of_scope(self, clean_env):
        # argv0 != "git" -> this gate never covers it, before or after the
        # word-boundary fix. Not a claim that it's safe -- only that this
        # gate's scope is unchanged.
        assert bbo.decision("rm -rf .git") == (False, "no-git-state-verb")

    def test_escape_var_tripwire_stays_raw_substring_not_word_boundary(self, clean_env):
        # The CSA_ALLOW_GIT_STATE_OPS inline-bypass tripwire (decision()'s
        # OWN check, independent of _lib.git_segments) must NOT be
        # "harmonized" onto the word-boundary predicate -- it stays a raw
        # substring test on the whole command string. A real bypass would
        # exist if smuggling the var as part of a longer token silently
        # stopped tripping the block.
        assert bbo.decision("X=CSA_ALLOW_GIT_STATE_OPSFOO git status") == (
            True,
            "inline-escape-var-forbidden",
        )

    # --- known-open bypasses under the word-boundary net, unchanged by this
    # fix (neither newly created nor newly closed) -----------------------
    #
    # These three are documented pre-existing gaps in gate 1's scope, not
    # part of this fix's remit -- closing any of them in a FUTURE gate-1
    # hardening pass is an IMPROVEMENT, not a regression. If one of these
    # tests goes RED because a future change closes the bypass it asserts,
    # UPDATE the assertion to match the improved (blocking) behavior; never
    # revert the hardening just to make the test pass again.

    def test_env_indirection_bypass_is_closed(self, clean_env):
        # Was a known-open bypass; #nnnn cycle 2 (B-R4-1, GH #nnnn): a program word the shell builds (`$G`) with a
        # guarded git subcommand behind it is read as git, so the line now blocks (see the program-word tests below).
        assert bbo.decision("G=git; $G reset --hard") == (True, "untokenizable-segment-with-git")

    def test_alias_bypass_stays_open(self, clean_env):
        assert bbo.decision("alias g=git && g reset --hard") == (
            False,
            "no-git-state-verb",
        )

    def test_eval_bypass_is_closed(self, clean_env):
        # Was a known-open bypass (argv0 "eval"); #nnnn reads an eval's words
        # as their own command, so the hidden state verb now blocks.
        assert bbo.decision('eval "git reset --hard"') == (True, "state-verb:reset")

    def test_eval_of_a_read_still_allows(self, clean_env):
        # Recovery pairing: unwrapping eval must not block a read-only git command.
        assert bbo.decision('eval "git log --oneline"') == (False, "no-git-state-verb")

    def test_python_subprocess_bypass_stays_open(self, clean_env):
        assert bbo.decision(
            "python3 -c \"import subprocess; subprocess.run(['git','reset','--hard'])\""
        ) == (False, "no-git-state-verb")

    def test_quote_fragmentation_is_actually_already_caught_not_a_bypass(self, clean_env):
        # CORRECTION: the plan text lists `g"i"t reset --hard` as a 5th
        # known-open "quote-fragmentation" bypass alongside the four above.
        # Empirically this is FALSE and was never a bypass under either the
        # old or new sentinel logic: shlex.split (used for every TOKENIZABLE
        # segment, unrelated to the untokenizable sentinel this item fixes)
        # correctly reassembles the split quotes into the single token
        # "git" before decision() ever inspects argv0, so this command is
        # (and always was) blocked as state-verb:reset. Asserting the TRUE,
        # verified-live behavior here rather than the plan's unverified
        # claim (see the falsifiability discipline this task was run
        # under) -- flagged explicitly in the implementer's report.
        assert bbo.decision('g"i"t reset --hard') == (True, "state-verb:reset")


# ===========================================================================
# Expanded decision-core edge cases beyond the bash vectors.
# ===========================================================================


class TestDecisionExpanded:
    def test_combined_short_reset_via_switch_all_state_verbs(self, clean_env):
        # Every state verb, each under a global-arg prefix, still blocks.
        # Iterates the real bbo.STATE_VERBS set (not a hardcoded tuple, per
        # round-2 review finding 12) so a future addition gets this coverage
        # automatically instead of silently escaping it. `git <verb> x` with
        # no other flags falls through every carve-out (worktree's list/
        # prune/repair, restore's --staged) for every verb currently in the
        # set, so a bare positional arg is a valid probe for all of them.
        for verb in sorted(bbo.STATE_VERBS):
            assert _blocked(f"git -c k=v {verb} x") is True
            assert _reason(f"git {verb} x") == f"state-verb:{verb}"

    def test_add_combined_short_uA_order_independent(self, clean_env):
        assert _blocked("git add -uA") is True
        assert _blocked("git add -Ap") is True  # A bundled with p
        assert _reason("git add -uA") == "bulk-add"

    def test_add_short_p_only_is_allowed(self, clean_env):
        # -p alone (no A/u) is interactive patch staging -> allowed.
        assert _blocked("git add -p") is False

    def test_commit_combined_short_with_a_blocks(self, clean_env):
        assert _blocked('git commit -av -m "x"') is True  # a bundled with v
        assert _blocked('git commit -vam "x"') is True

    def test_commit_short_without_a_allowed(self, clean_env):
        # -v (verbose) / -m without -a is a safe scoped commit.
        assert _blocked('git commit -v -m "x"') is False

    def test_branch_move_and_copy_not_blocked(self, clean_env):
        # Only delete flags block; -m (move) / -c (copy) branch ops are allowed by
        # the proven guard (it only special-cases -d/-D/--delete).
        assert _blocked("git branch -m old new") is False
        assert _blocked("git branch --list 'feat/*'") is False

    def test_subshell_hides_state_verb_still_blocks(self, clean_env):
        # A state verb inside $( ) / <( ) / a bare subshell is its own segment.
        assert _blocked("echo $(git reset --hard)") is True
        assert _blocked("diff <(git checkout x)") is True
        assert _blocked("(git stash)") is True

    def test_backtick_substitution_blocks(self, clean_env):
        assert _blocked("x=`git reset --hard`") is True

    def test_untokenizable_segment_with_git_fails_closed(self, clean_env):
        # An unbalanced quote makes the segment untokenizable; because it mentions
        # git, _lib surfaces the sentinel and the guard blocks (fail closed).
        block, reason = bbo.decision("git reset 'unterminated")
        assert block is True
        assert reason == "untokenizable-segment-with-git"

    def test_untokenizable_segment_without_git_allowed(self, clean_env):
        # Unbalanced quote but NO git token -> nothing to guard.
        assert _blocked("echo 'unterminated") is False

    def test_abs_and_env_prefixed_git(self, clean_env):
        assert _blocked("/usr/local/bin/git reset --hard") is True
        assert _blocked("FOO=1 BAR=2 /usr/bin/git checkout x") is True

    def test_git_with_no_subcommand_allowed(self, clean_env):
        # bare `git` (help banner) has no subcommand to inspect.
        assert _blocked("git") is False
        assert _blocked("git -C /repo") is False  # only a global, no sub

    def test_non_git_lookalikes_allowed(self, clean_env):
        for cmd in ("digit 3", "legitimate --all", "./gitk", "git-foo reset"):
            assert _blocked(cmd) is False

    @pytest.mark.parametrize("faulty", ["_split_segments", "_tokenize"])
    def test_decision_tokenizer_fault_fails_closed(self, monkeypatch, clean_env, faulty):
        # CLAUDE.md section 7 (knowledge/contract/07): gates 1-2 deny "on their
        # own error -- fail-closed". The realistic fault point is the shared
        # tokenizer (_split_segments/_tokenize) -- _lib.git_segments() used to
        # swallow that into [], which this gate read as "no git segment" ==
        # ALLOW, silently disarming it. It must BLOCK, never allow.
        def boom(*_a, **_kw):
            raise RuntimeError("kaboom")

        monkeypatch.setattr(bbo._lib, faulty, boom)
        assert bbo.decision("git reset --hard") == (True, "tokenizer-error-with-git")
        # Even a command that would have been a plain allow: the gate cannot
        # tell what it is, so it denies rather than waving it through.
        assert bbo.decision("git status") == (True, "tokenizer-error-with-git")

    def test_decision_tokenizer_fault_does_not_touch_non_git_commands(self, monkeypatch, clean_env):
        # Scope: nothing for a git gate to act on when git is never mentioned.
        def boom(*_a, **_kw):
            raise RuntimeError("kaboom")

        monkeypatch.setattr(bbo._lib, "_split_segments", boom)
        assert bbo.decision("ls -la") == (False, "no-git-state-verb")

    def test_decision_core_error_fails_closed(self, monkeypatch, clean_env):
        # An exception in the decision core itself (not the tokenizer) is the
        # other fail-closed branch: gate-internal-error:<ExceptionType>.
        def boom(_c):
            raise RuntimeError("kaboom")

        monkeypatch.setattr(bbo._lib, "git_segments", boom)
        assert bbo.decision("git reset --hard") == (True, "gate-internal-error:RuntimeError")

    def test_decision_none_command(self, clean_env):
        assert bbo.decision(None) == (False, "empty-command")


# ===========================================================================
# Gate-internal error -> FAIL CLOSED (CLAUDE.md section 7 / contract file 07:
# gates 1-2 "deny on parse ambiguity ... and on their own error -- fail-closed").
#
# The injected fault is a monkeypatched INTERNAL helper (`_evaluate_git_argv`),
# so the exception originates inside the gate's own decision path, not in a
# test-only seam. Three layers are covered: the pure decision(), this module's
# main()/_finish() driver, and the real dispatcher (pretooluse_bash.main), which
# is the only path that runs in production.
# ===========================================================================


def _boom_factory(exc_type):
    def _boom(*_a, **_kw):
        raise exc_type("injected")

    return _boom


class TestGateInternalErrorFailsClosed:
    @pytest.mark.parametrize("exc_type", [RuntimeError, ValueError, KeyError, IndexError])
    def test_decision_names_the_exception_type(self, monkeypatch, clean_env, exc_type):
        monkeypatch.setattr(bbo, "_evaluate_git_argv", _boom_factory(exc_type))
        block, reason = bbo.decision("git status")
        assert block is True
        assert reason == "gate-internal-error:" + exc_type.__name__

    def test_error_after_the_tripwire_check_does_not_mask_the_tripwire(
        self, monkeypatch, clean_env
    ):
        # The inline-escape-var tripwire is evaluated before any helper runs, so
        # its specific reason survives even when a helper is broken.
        monkeypatch.setattr(bbo, "_evaluate_git_argv", _boom_factory(RuntimeError))
        assert bbo.decision(bbo.ESCAPE_VAR + "=1 git status") == (
            True,
            "inline-escape-var-forbidden",
        )

    def test_recovers_once_the_fault_is_gone(self, monkeypatch, clean_env):
        # Paired recoverability (CLAUDE.md section 6): the deny is tied to the
        # fault, not sticky -- with the helper healthy the same command allows.
        with monkeypatch.context() as m:
            m.setattr(bbo, "_evaluate_git_argv", _boom_factory(RuntimeError))
            assert bbo.decision("git status")[0] is True
        assert bbo.decision("git status") == (False, "no-git-state-verb")

    def test_main_enforcing_emits_deny_and_logs(self, sandbox, monkeypatch, make_payload):
        monkeypatch.setattr(bbo, "_evaluate_git_argv", _boom_factory(RuntimeError))
        rc, out = _run_main(
            monkeypatch, make_payload(command="git status"), env={"CSA_ENFORCE": "1"}
        )
        assert rc == 0
        assert _is_deny(out)
        assert "gate-internal-error:RuntimeError" in json.loads(out)["systemMessage"]
        rec = _read_log(sandbox)[-1]
        assert rec["hook"] == bbo.HOOK_NAME
        assert rec["decision"] == "would-block"
        assert rec["reason"] == "gate-internal-error:RuntimeError"
        assert rec["enforce"] is True

    def test_main_log_only_logs_would_block_and_allows(self, sandbox, monkeypatch, make_payload):
        monkeypatch.setattr(bbo, "_evaluate_git_argv", _boom_factory(RuntimeError))
        rc, out = _run_main(monkeypatch, make_payload(command="git status"))
        assert rc == 0
        assert out == ""  # log-only: nothing emitted
        rec = _read_log(sandbox)[-1]
        assert rec["decision"] == "would-block"
        assert rec["reason"] == "gate-internal-error:RuntimeError"
        assert rec["enforce"] is False

    def test_main_kill_switch_still_wins(self, sandbox, monkeypatch, make_payload):
        monkeypatch.setattr(bbo, "_evaluate_git_argv", _boom_factory(RuntimeError))
        rc, out = _run_main(
            monkeypatch,
            make_payload(command="git status"),
            env={"CSA_ENFORCE": "1", "CSA_DISABLE_HOOKS": "1"},
        )
        assert rc == 0 and out == ""
        assert _read_log(sandbox) == []

    def test_operator_escape_hatch_is_the_recovery_path(self, sandbox, monkeypatch, make_payload):
        # Pairs the deny above with recovery: the operator's OWN-env escape var
        # lets a command through a broken gate (logged as escape-allowed).
        monkeypatch.setattr(bbo, "_evaluate_git_argv", _boom_factory(RuntimeError))
        rc, out = _run_main(
            monkeypatch,
            make_payload(command="git status"),
            env={"CSA_ENFORCE": "1", bbo.ESCAPE_VAR: "1"},
        )
        assert rc == 0 and out == ""
        rec = _read_log(sandbox)[-1]
        assert rec["decision"] == "escape-allowed"
        assert rec["reason"] == "gate-internal-error:RuntimeError"

    def test_main_tokenizer_fault_enforcing_denies_and_log_only_logs(
        self, sandbox, monkeypatch, make_payload
    ):
        monkeypatch.setattr(bbo._lib, "_split_segments", _boom_factory(RuntimeError))
        rc, out = _run_main(
            monkeypatch, make_payload(command="git status"), env={"CSA_ENFORCE": "1"}
        )
        assert rc == 0 and _is_deny(out)
        assert "tokenizer-error-with-git" in json.loads(out)["systemMessage"]
        assert _read_log(sandbox)[-1]["reason"] == "tokenizer-error-with-git"
        # Log-only twin: same would-block row, nothing emitted.
        monkeypatch.delenv("CSA_ENFORCE")
        rc, out = _run_main(monkeypatch, make_payload(command="git status"))
        assert rc == 0 and out == ""
        rec = _read_log(sandbox)[-1]
        assert rec["decision"] == "would-block" and rec["enforce"] is False
        assert rec["reason"] == "tokenizer-error-with-git"

    def test_dispatcher_denies_when_enforcing(self, sandbox, monkeypatch, make_payload):
        # The production path: pretooluse_bash.main -> gate 1 -> bbo.decision().
        import pretooluse_bash as ptb

        monkeypatch.setattr(bbo, "_evaluate_git_argv", _boom_factory(ValueError))
        monkeypatch.setenv("CSA_ENFORCE", "1")
        monkeypatch.setattr(
            "sys.stdin", io.StringIO(json.dumps(make_payload(command="git status")))
        )
        buf = io.StringIO()
        monkeypatch.setattr("sys.stdout", buf)
        assert ptb.main() == 0
        assert _is_deny(buf.getvalue())
        assert "gate-internal-error:ValueError" in json.loads(buf.getvalue())["systemMessage"]
        rec = _read_log(sandbox)[-1]
        assert rec["gate"] == bbo.HOOK_NAME
        assert rec["reason"] == "gate-internal-error:ValueError"

    def test_dispatcher_log_only_records_would_block(self, sandbox, monkeypatch, make_payload):
        import pretooluse_bash as ptb

        monkeypatch.setattr(bbo, "_evaluate_git_argv", _boom_factory(ValueError))
        monkeypatch.setattr(
            "sys.stdin", io.StringIO(json.dumps(make_payload(command="git status")))
        )
        buf = io.StringIO()
        monkeypatch.setattr("sys.stdout", buf)
        assert ptb.main() == 0
        # #nnnn (D4 a): the log-only would-block prints no deny but still asks, naming the gate fault.
        out = json.loads(buf.getvalue())["hookSpecificOutput"]
        assert out["permissionDecision"] == "ask"
        assert "gate-internal-error:ValueError" in out["permissionDecisionReason"]
        rec = [r for r in _read_log(sandbox) if r.get("gate") == bbo.HOOK_NAME][-1]
        assert rec["decision"] == "would-block"
        assert rec["reason"] == "gate-internal-error:ValueError"
        assert rec["enforce"] is False


# ===========================================================================
# main() — LOG-ONLY default. A would-block is logged and ALLOWED (no deny),
# and main always returns 0.
# ===========================================================================


class TestMainLogOnly:
    def test_state_verb_log_only_allows_silently(self, sandbox, monkeypatch, make_payload):
        rc, out = _run_main(monkeypatch, make_payload(command="git reset --hard"))
        assert rc == 0
        assert out == ""  # log-only: emits nothing
        recs = _read_log(sandbox)
        assert len(recs) == 1
        assert recs[0]["decision"] == "would-block"
        assert recs[0]["reason"] == "state-verb:reset"
        assert recs[0]["hook"] == bbo.HOOK_NAME
        assert recs[0]["command"] == "git reset --hard"

    def test_bulk_add_log_only(self, sandbox, monkeypatch, make_payload):
        rc, out = _run_main(monkeypatch, make_payload(command="git add -A"))
        assert rc == 0 and out == ""
        assert _read_log(sandbox)[0]["reason"] == "bulk-add"

    def test_safe_command_allows_and_does_not_log(self, sandbox, monkeypatch, make_payload):
        rc, out = _run_main(monkeypatch, make_payload(command="git status"))
        assert rc == 0 and out == ""
        assert _read_log(sandbox) == []  # allow -> nothing written

    def test_non_bash_tool_allowed_no_log(self, sandbox, monkeypatch, make_payload):
        rc, out = _run_main(monkeypatch, make_payload(tool_name="Read", command="git reset --hard"))
        assert rc == 0 and out == ""
        assert _read_log(sandbox) == []

    def test_empty_command_allowed(self, sandbox, monkeypatch, make_payload):
        rc, out = _run_main(monkeypatch, make_payload(command="   "))
        assert rc == 0 and out == ""
        assert _read_log(sandbox) == []


# ===========================================================================
# main() — ENFORCING. A would-block emits the canonical PreToolUse deny.
# ===========================================================================


class TestMainEnforcing:
    def test_enforce_env_emits_deny_for_state_verb(self, sandbox, monkeypatch, make_payload):
        rc, out = _run_main(
            monkeypatch,
            make_payload(command="git reset --hard"),
            env={"CSA_ENFORCE": "1"},
        )
        assert rc == 0
        assert _is_deny(out)
        obj = json.loads(out)
        assert "state-verb:reset" in obj["systemMessage"]
        # still logged.
        assert _read_log(sandbox)[0]["decision"] == "would-block"

    def test_enforce_env_emits_deny_for_bulk_add(self, sandbox, monkeypatch, make_payload):
        rc, out = _run_main(
            monkeypatch,
            make_payload(command="git add -A"),
            env={"CSA_ENFORCE": "1"},
        )
        assert _is_deny(out)

    def test_enforce_does_not_deny_read_only_verb(self, sandbox, monkeypatch, make_payload):
        rc, out = _run_main(
            monkeypatch,
            make_payload(command="git status"),
            env={"CSA_ENFORCE": "1"},
        )
        assert rc == 0
        assert out == ""  # allow -> no deny even when enforcing

    def test_global_enforce_marker_emits_deny(self, sandbox, monkeypatch, make_payload):
        # ~/.claude/.enforce marker turns enforcement ON with no env var.
        sandbox.enforce_file.write_text("")
        rc, out = _run_main(monkeypatch, make_payload(command="git reset --hard"))
        assert _is_deny(out)

    def test_project_marker_via_cwd_emits_deny(
        self, sandbox, monkeypatch, make_payload, git_repo, enforce_marker
    ):
        enforce_marker(git_repo)
        rc, out = _run_main(
            monkeypatch,
            make_payload(command="git checkout main", cwd=str(git_repo)),
        )
        assert _is_deny(out)

    def test_project_repo_without_marker_stays_log_only(
        self, sandbox, monkeypatch, make_payload, git_repo
    ):
        rc, out = _run_main(
            monkeypatch,
            make_payload(command="git checkout main", cwd=str(git_repo)),
        )
        assert out == ""  # repo present but not opted-in -> log-only


# ===========================================================================
# main() — MASTER OFF switch. CSA_DISABLE_HOOKS=1 neutralizes everything.
# ===========================================================================


class TestMainDisabled:
    def test_disable_neutralizes_state_verb_even_under_enforce(
        self, sandbox, monkeypatch, make_payload
    ):
        rc, out = _run_main(
            monkeypatch,
            make_payload(command="git reset --hard"),
            env={"CSA_ENFORCE": "1", "CSA_DISABLE_HOOKS": "1"},
        )
        assert rc == 0
        assert out == ""
        assert _read_log(sandbox) == []  # disabled: no evaluation, no log

    def test_disable_overrides_global_marker(self, sandbox, monkeypatch, make_payload):
        sandbox.enforce_file.write_text("")
        rc, out = _run_main(
            monkeypatch,
            make_payload(command="git reset --hard"),
            env={"CSA_DISABLE_HOOKS": "1"},
        )
        assert out == ""

    def test_disable_with_inline_bypass_still_noop(self, sandbox, monkeypatch, make_payload):
        # master-off wins even over the tripwire.
        rc, out = _run_main(
            monkeypatch,
            make_payload(command="CSA_ALLOW_GIT_STATE_OPS=1 git reset"),
            env={"CSA_DISABLE_HOOKS": "1"},
        )
        assert out == "" and _read_log(sandbox) == []


# ===========================================================================
# main() — ESCAPE HATCH via the hook's OWN env (never inline).
# ===========================================================================


class TestMainEscapeHatch:
    def test_own_env_escape_allows_state_verb(self, sandbox, monkeypatch, make_payload):
        rc, out = _run_main(
            monkeypatch,
            make_payload(command="git reset --hard"),
            env={"CSA_ALLOW_GIT_STATE_OPS": "1", "CSA_ENFORCE": "1"},
        )
        assert rc == 0
        assert out == ""  # escaped -> no deny even under enforce
        rec = _read_log(sandbox)[0]
        assert rec["decision"] == "escape-allowed"
        assert rec["reason"] == "state-verb:reset"

    def test_own_env_escape_does_not_bypass_inline_tripwire(
        self, sandbox, monkeypatch, make_payload
    ):
        # The command STRING contains the var -> tripwire block, which the OWN-env
        # hatch must NOT be able to escape. Under enforce, this still denies.
        rc, out = _run_main(
            monkeypatch,
            make_payload(command="CSA_ALLOW_GIT_STATE_OPS=1 git reset --hard"),
            env={"CSA_ALLOW_GIT_STATE_OPS": "1", "CSA_ENFORCE": "1"},
        )
        assert _is_deny(out)
        obj = json.loads(out)
        assert "inline-escape-var-forbidden" in obj["systemMessage"]

    def test_escape_var_set_to_non_1_does_not_escape(self, sandbox, monkeypatch, make_payload):
        # Only the exact value "1" enables the hatch.
        rc, out = _run_main(
            monkeypatch,
            make_payload(command="git reset --hard"),
            env={"CSA_ALLOW_GIT_STATE_OPS": "0", "CSA_ENFORCE": "1"},
        )
        assert _is_deny(out)


# ===========================================================================
# main() — inline tripwire (no escape env at all).
# ===========================================================================


class TestMainInlineTripwire:
    def test_inline_var_blocks_even_with_safe_git(self, sandbox, monkeypatch, make_payload):
        rc, out = _run_main(
            monkeypatch,
            make_payload(command="echo CSA_ALLOW_GIT_STATE_OPS=1 && git add file.py"),
            env={"CSA_ENFORCE": "1"},
        )
        assert _is_deny(out)

    def test_inline_var_blocks_even_with_no_git(self, sandbox, monkeypatch, make_payload):
        # The var alone is forbidden even without any git command.
        block, reason = bbo.decision("export CSA_ALLOW_GIT_STATE_OPS=1")
        assert (block, reason) == (True, "inline-escape-var-forbidden")

    def test_inline_var_log_only_default(self, sandbox, monkeypatch, make_payload):
        rc, out = _run_main(
            monkeypatch,
            make_payload(command="CSA_ALLOW_GIT_STATE_OPS=1 git reset"),
        )
        assert out == ""  # log-only default
        assert _read_log(sandbox)[0]["reason"] == "inline-escape-var-forbidden"


# ===========================================================================
# main() — PARSE ERROR handling: fail CLOSED with a git token, else allow.
# ===========================================================================


class TestMainParseError:
    def test_malformed_json_with_git_fails_closed_under_enforce(self, sandbox, monkeypatch):
        rc, out = _run_main(
            monkeypatch,
            "not json at all git reset --hard",
            env={"CSA_ENFORCE": "1"},
        )
        assert _is_deny(out)
        assert _read_log(sandbox)[0]["reason"] == "parse-error-with-git-token"

    def test_malformed_json_with_git_log_only_default(self, sandbox, monkeypatch):
        rc, out = _run_main(monkeypatch, "not json at all git reset --hard")
        assert out == ""  # log-only
        assert _read_log(sandbox)[0]["reason"] == "parse-error-with-git-token"

    def test_malformed_json_no_git_allows(self, sandbox, monkeypatch):
        rc, out = _run_main(monkeypatch, "total garbage not json here")
        assert rc == 0 and out == ""
        assert _read_log(sandbox) == []

    def test_empty_stdin_allows(self, sandbox, monkeypatch):
        rc, out = _run_main(monkeypatch, "")
        assert rc == 0 and out == ""
        assert _read_log(sandbox) == []

    def test_non_dict_json_with_git_token_fails_closed(self, sandbox, monkeypatch):
        # Valid JSON but a list, not an object -> _parse_event returns {}; the raw
        # string mentions git -> fail closed.
        rc, out = _run_main(
            monkeypatch,
            '["git", "reset", "--hard"]',
            env={"CSA_ENFORCE": "1"},
        )
        assert _is_deny(out)

    def test_stdin_read_raises_treated_as_no_git(self, sandbox, monkeypatch):
        class Boom:
            def read(self):
                raise IOError("no stdin")

        monkeypatch.setattr("sys.stdin", Boom())
        buf = io.StringIO()
        monkeypatch.setattr("sys.stdout", buf)
        rc = bbo.main()
        assert rc == 0 and buf.getvalue() == ""

    @pytest.mark.parametrize(
        "raw,expect",
        [
            ("git reset", True),
            # 'git-foo' -> 'git' bounded by a non-alpha ('-') -> whole-word match,
            # exactly as the bash grep (^|[^A-Za-z])git([^A-Za-z]|$) fires. This is
            # the fail-closed side: on a parse error we err toward blocking.
            ("run git-foo", True),
            ("digit here", False),  # 'git' inside 'digit' -> not a whole word
            ("legit reset", False),  # 'git' inside 'legit'
            ("the git tool", True),
            ("git", True),
            ("agitprop", False),
            ("", False),
            # #nnnn round-4 blocker fix: ASCII-only word boundary,
            # exercised through the real bbo._raw_mentions_git delegation
            # (not monkeypatched) -- mirrors _lib's own regression cases so
            # a future re-implementation inside block_branch_ops.py that
            # accidentally reverts to Unicode-aware isalpha() is caught
            # here too, not only in _lib's test module.
            ("égit", True),
            ("gitö", True),
        ],
    )
    def test_raw_mentions_git_word_boundary(self, raw, expect):
        assert bbo._raw_mentions_git(raw) is expect

    def test_raw_mentions_git_is_a_re_export_not_a_reimplementation(self, monkeypatch):
        # #nnnn item 3b: block_branch_ops._raw_mentions_git must call
        # THROUGH to _lib._raw_mentions_git (the single shared
        # implementation), never carry its own duplicate copy of the
        # word-boundary logic. Proven by monkeypatching _lib's version to a
        # detectable sentinel and confirming bbo's own top-level name
        # reflects it.
        calls = []

        def fake(raw):
            calls.append(raw)
            return "SENTINEL"

        monkeypatch.setattr(bbo._lib, "_raw_mentions_git", fake)
        assert bbo._raw_mentions_git("anything") == "SENTINEL"
        assert calls == ["anything"]


# ===========================================================================
# main() — _finish direct coverage of the escape/enforce branch matrix.
# ===========================================================================


class TestFinishBranches:
    def test_finish_allow_is_noop(self, sandbox, clean_env):
        assert bbo._finish(False, "no-git-state-verb", "ls", cwd_hint=None) == 0
        assert _read_log(sandbox) == []

    def test_finish_block_log_only(self, sandbox, clean_env):
        rc = bbo._finish(True, "state-verb:reset", "git reset", cwd_hint=None)
        assert rc == 0
        assert _read_log(sandbox)[0]["decision"] == "would-block"

    def test_finish_block_enforce_emits(self, sandbox, clean_env, capsys, monkeypatch):
        monkeypatch.setenv("CSA_ENFORCE", "1")
        bbo._finish(True, "state-verb:reset", "git reset", cwd_hint=None)
        assert _is_deny(capsys.readouterr().out)

    def test_finish_escape_hatch_logs_escape_allowed(self, sandbox, clean_env, monkeypatch):
        monkeypatch.setenv("CSA_ALLOW_GIT_STATE_OPS", "1")
        monkeypatch.setenv("CSA_ENFORCE", "1")
        rc = bbo._finish(True, "state-verb:reset", "git reset", cwd_hint=None)
        assert rc == 0
        assert _read_log(sandbox)[0]["decision"] == "escape-allowed"

    def test_finish_tripwire_not_escapable(self, sandbox, clean_env, capsys, monkeypatch):
        monkeypatch.setenv("CSA_ALLOW_GIT_STATE_OPS", "1")
        monkeypatch.setenv("CSA_ENFORCE", "1")
        bbo._finish(True, "inline-escape-var-forbidden", "x", cwd_hint=None)
        # tripwire outranks the hatch -> a deny is emitted (would-block logged).
        assert _is_deny(capsys.readouterr().out)


# ===========================================================================
# Small unit tests for the flag helpers (pin the combined-short logic).
# ===========================================================================


class TestFlagHelpers:
    @pytest.mark.parametrize(
        "arg,letters,expect",
        [
            ("-Au", "Au", True),
            ("-uA", "Au", True),
            ("-Ap", "Au", True),  # A present, p ignored
            ("-p", "Au", False),
            ("--all", "Au", False),  # long flag, not combined-short
            ("-", "Au", False),  # lone dash
            ("file", "Au", False),  # not a flag
            ("-am", "a", True),
            ("-vm", "a", False),
        ],
    )
    def test_has_bad_combined_short(self, arg, letters, expect):
        assert bbo._has_bad_combined_short(arg, letters) is expect

    def test_add_is_bulk_matrix(self):
        assert bbo._add_is_bulk(["-A"]) is True
        assert bbo._add_is_bulk([".", "x"]) is True
        assert bbo._add_is_bulk(["./a.py"]) is False
        assert bbo._add_is_bulk([]) is False

    def test_commit_is_all_matrix(self):
        assert bbo._commit_is_all(["-a"]) is True
        assert bbo._commit_is_all(["--all"]) is True
        assert bbo._commit_is_all(["-m", "x"]) is False

    def test_branch_is_delete_matrix(self):
        assert bbo._branch_is_delete(["-d", "x"]) is True
        assert bbo._branch_is_delete(["--delete", "x"]) is True
        assert bbo._branch_is_delete(["--list"]) is False

    def test_evaluate_short_argv_no_subcommand(self):
        assert bbo._evaluate_git_argv(["git"]) == (False, "")

    def test_evaluate_sentinel_fails_closed(self):
        assert bbo._evaluate_git_argv(["git", "\x00untokenizable"]) == (
            True,
            "untokenizable-segment-with-git",
        )

    def test_evaluate_tokenizer_error_sentinel_fails_closed(self):
        assert bbo._evaluate_git_argv(["git", _lib.TOKENIZER_ERROR_SENTINEL]) == (
            True,
            "tokenizer-error-with-git",
        )


# ===========================================================================
# A command that starts with a brace list is an expansion: `{git,reset,--hard,HEAD}` runs `git reset --hard HEAD`.
# The splitter used to cut it at the braces, git_segments returned [] and gate 1 allowed it.
# ===========================================================================


@pytest.mark.parametrize(
    "command",
    [
        "{git,reset,--hard,HEAD}",
        "{git,checkout,x}",
        "{git,stash}",
        "{/usr/bin/git,reset,--hard}",
        "true; {git,reset,--hard,HEAD}",
        "{git,reset,--hard,HEAD} && true",
        "env {git,reset,--hard,HEAD}",
    ],
)
def test_a_leading_brace_list_that_names_git_is_blocked(command):
    assert _blocked(command)


@pytest.mark.parametrize("command", ["{ ls; }", "echo {git,reset}", "{ls,-la}", "{ git status; }"])
def test_a_brace_group_or_list_that_runs_no_git_is_allowed(command):
    assert not _blocked(command)


# A quoted paren inside a `$(...)` in the braces keeps the brace list one word (round 3, B-R2-2): bash prints
# `git reset --hard HEAD` for the first form, so the gate must block it, and allow the same shape with no git.
@pytest.mark.parametrize(
    "command",
    [
        '{git,reset,--hard,HEAD$(: ")")}',
        '{git,stash$(: ")")}',
        '{git,checkout,main$(: ")")}',
        "{git,reset,--hard,HEAD$(: ')')}",
        'true; {git,reset,--hard,HEAD$(: ")")}',
        "{git,stash,`:`}",
        "{git,reset,--hard,`echo x`}",
    ],
)
def test_a_brace_list_naming_git_with_a_quoted_paren_substitution_is_blocked(command):
    assert _blocked(command)


@pytest.mark.parametrize("command", ['{echo,ls,$(: ")")}', "{echo,a,$(: ')')}", 'echo {git,reset,$(: ")")}', "{echo,ls,`:`}"])
def test_a_brace_list_with_a_quoted_paren_substitution_that_runs_no_git_is_allowed(command):
    assert not _blocked(command)


# A paren between backticks inside a `$(...)` in the braces, and a `<(...)` in them, keep the list one word (round 4,
# B-R3-1): `/bin/bash -c '{./argv.sh,reset,--hard,HEAD$(echo `)`)}'` runs `reset --hard HEAD` and
# `bash -c '{git,branch,-D,x,<(:)}'` runs `branch -D x` (verified in bash 3.2.57). The reader used to end the
# substitution at the backtick-quoted `)` and the gate saw no git at all. What it cannot model fails closed.
_B_R3_1_BRACE_WORDS_NAMING_GIT = [
    "{git,reset,--hard,HEAD$(echo `)`)}",
    "{git,reset,--hard,HEAD$(echo `echo \\)`)}",
    "{git,branch,-D,x,<(:)}",
    "{git,branch,-D,x,>(:)}",
    "{git,branch,-D,x,<(echo `)`)}",
    "{git,reset,--hard,HEAD`echo \\`)\\``}",
    "{git,reset,--hard,HEAD$(case x in x) :;; esac)}",
    "{git,reset,--hard,HEAD$(: # )\n)}",
    '{git,reset,--hard,"HEAD$(echo ")")"}',
    "{git,reset,--hard,HEAD${x:-)}}",
    "{git,reset,--hard,$'\\')'}",
]
_B_R3_1_WRAPPERS = ["bare", "bash -c", "/bin/bash -c"]


def _b_r3_1_wrapped(command: str, wrapper: str) -> str:
    import shlex

    return command if wrapper == "bare" else f"{wrapper} {shlex.quote(command)}"


@pytest.mark.parametrize("command", _B_R3_1_BRACE_WORDS_NAMING_GIT)
@pytest.mark.parametrize("wrapper", _B_R3_1_WRAPPERS)
def test_a_brace_list_naming_git_with_an_unclosable_substitution_is_blocked(command, wrapper):
    wrapped = _b_r3_1_wrapped(command, wrapper)
    assert bbo.decision(wrapped) == (True, "untokenizable-segment-with-git"), wrapped


@pytest.mark.parametrize(
    "command",
    [
        "{echo,hi,$(echo `)`)}",
        "{echo,hi,<(:)}",
        "{echo,hi,>(:)}",
        "{echo,hi,${x:-)}}",
        "echo {git,reset,$(echo `)`)}",
        "echo {git,branch,<(:)}",
    ],
)
@pytest.mark.parametrize("wrapper", _B_R3_1_WRAPPERS)
def test_a_brace_list_with_an_unclosable_substitution_that_runs_no_git_is_allowed(command, wrapper):
    assert not _blocked(_b_r3_1_wrapped(command, wrapper))


# A long run of glued braces must not slow the gate: the reset behind it is still found, and fast (round 3, B-R2-1).
def test_a_long_run_of_braces_before_a_reset_is_blocked_without_a_timeout():
    import time

    start = time.monotonic()
    blocked = _blocked("{" * 20000 + " 2>/dev/null; git reset --hard")
    assert time.monotonic() - start < 4.0
    assert blocked


# ===========================================================================
# Import-time sys.path shim — exercise the branch that inserts the hooks dir
# when it is NOT already importable (conftest normally pre-adds it, so a plain
# import never runs that line).
# ===========================================================================


def test_import_inserts_hooks_dir_when_missing(monkeypatch):
    # Exec the module SOURCE in a fresh namespace with the hooks dir removed from
    # sys.path, so the module's guard that puts `_HOOKS_DIR` back on the path when it is
    # absent runs. We restore sys.path afterward (via monkeypatch) and assert the module
    # both re-inserted its own dir and imported _lib successfully.
    import os as _os
    import sys as _sys

    hooks_dir = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
    src = _os.path.join(hooks_dir, "block_branch_ops.py")
    with open(src, encoding="utf-8") as fh:
        code = fh.read()

    monkeypatch.setattr(_sys, "path", [p for p in _sys.path if p != hooks_dir])
    ns = {"__file__": src, "__name__": "block_branch_ops_reimport"}
    exec(compile(code, src, "exec"), ns)  # noqa: S102 - deliberate re-exec of our own module

    assert hooks_dir in _sys.path  # the guard inserted it back
    assert ns["HOOK_NAME"] == "block_branch_ops"
    assert ns["decision"]("git reset --hard")[0] is True


class TestWrappedStateVerbs:
    """#nnnn: gate 1 read only ENV=val prefixes, so a pass-through wrapper,
    a control word or a nested command hid the state verb (each shape below
    was allowed silently before the fix)."""

    @pytest.mark.parametrize(
        "command,reason",
        [
            ("env git stash", "state-verb:stash"),
            ("sudo git stash", "state-verb:stash"),
            ("sudo -E git stash", "state-verb:stash"),
            ("sudo -u ci git stash", "state-verb:stash"),
            ("nice git stash", "state-verb:stash"),
            ("nice -n 5 git checkout main", "state-verb:checkout"),
            ("time git stash", "state-verb:stash"),
            ("command git stash", "state-verb:stash"),
            ("timeout 60 git stash", "state-verb:stash"),
            ("stdbuf -oL git reset --hard", "state-verb:reset"),
            ("exec git switch main", "state-verb:switch"),
            ("nohup git rebase main", "state-verb:rebase"),
            ("builtin git stash", "state-verb:stash"),
            ("env -S 'git stash'", "state-verb:stash"),
            ("bash -c 'git stash'", "state-verb:stash"),
            ("bash -lc 'git checkout main'", "state-verb:checkout"),
            ("eval git stash", "state-verb:stash"),
            ("echo x | xargs git stash", "state-verb:stash"),
            ("{ git stash; }", "state-verb:stash"),
            ("if true; then git stash; fi", "state-verb:stash"),
            ("sudo git branch -D feat", "branch-delete"),
            # #nnnn part a, round 8: a redirect's `&` is part of its word, not a background operator
            ("2>&1 git stash", "state-verb:stash"),
            (">&2 git checkout main", "state-verb:checkout"),
            ("<&3 git reset --hard", "state-verb:reset"),
            ("&>/dev/null git stash", "state-verb:stash"),
            ("git 2>&1 stash", "state-verb:stash"),
            ("git -c a=b >&2 checkout main", "state-verb:checkout"),
            ("2>&1 git commit -am x", "commit-all"),
            ("git 2>&1 commit -am x", "commit-all"),
            # a backslash escapes the next character: an escaped quote opens no quote (the state verb between the two
            # is the command zsh runs) and an escaped `;`/`(` is an argument
            ("echo \\' && git stash && echo \\'", "state-verb:stash"),
            ('echo \\" ; git stash ; echo \\"', "state-verb:stash"),
            ('echo "\\"" ; git stash ; echo "\\""', "state-verb:stash"),
            ("echo \\( ; git stash; echo \\)", "state-verb:stash"),
            # `<<'E'OF` is a heredoc whose delimiter is `EOF`, so the lines after the first `EOF` run
            (": <<'E'OF\nEOF\ngit stash\nE", "state-verb:stash"),
            (': <<"E"OF\nEOF\ngit stash\nE', "state-verb:stash"),
            (": <<E\"OF\"\nEOF\ngit stash\nE", "state-verb:stash"),
            # round 6: the second block of a zsh `{ try } always { cleanup }` is in command position
            ("{ true } always { git stash }", "state-verb:stash"),
            ("{ true; } always { git checkout main; }", "state-verb:checkout"),
            ("{ true } always { git reset --hard }", "state-verb:reset"),
            ("{ git stash } always { true }", "state-verb:stash"),
            ("{ true } always { { git stash } }", "state-verb:stash"),
            ("{ true }\nalways {\ngit stash\n}", "state-verb:stash"),
            # round 8, B1: `$'\''` is ANSI-C quoting (the backslash escapes the quote), not an open single quote
            ("echo $'\\'' && git stash && echo \\'", "state-verb:stash"),
            ("echo $'\\'' && git checkout main && echo \\'", "state-verb:checkout"),
            ("echo $'\\'' && git reset --hard && echo \\'", "state-verb:reset"),
            ("echo $'a; b' && git stash", "state-verb:stash"),
            ("echo $$$'x' && git stash", "state-verb:stash"),
        ],
    )
    def test_wrapped_state_verb_blocks(self, command, reason, clean_env):
        assert bbo.decision(command) == (True, reason)

    @pytest.mark.parametrize(
        "command",
        [
            "echo \\; git stash",  # the `;` is echo's argument: no git runs
            "echo \\& git stash",
            "git status 2>&1",
            "git log >&2",
            "sleep 1 & git status",
            "cat <<'EOF'>out\ngit stash\nEOF",  # a quoted delimiter closed by `>` is still a literal heredoc
            "cat <<'EOF'\ngit stash\nEOF",
            "echo $'git stash'",  # text inside an ANSI-C string
            "echo $'\\'' && git status && echo \\'",
        ],
    )
    def test_the_backslash_redirect_and_heredoc_rules_do_not_over_block(self, command, clean_env):
        assert bbo.decision(command)[0] is False, command

    @pytest.mark.parametrize(
        "command",
        [
            "env git status",
            "sudo git log",
            "nice -n 5 git diff",
            "bash -c 'git log'",
            "eval git status",
            "echo x | xargs git show",
            "sudo git stash list",
        ],
    )
    def test_wrapped_read_allows(self, command, clean_env):
        # Recovery pairing: unwrapping must not block a read-only git command.
        assert bbo.decision(command)[0] is False


class TestCodeRunningGlobQualifierHidesAGitVerbRound8B1:
    """#nnnn part a, round 8, B1: a zsh glob qualifier that runs code (`(e:code:)`, `(e{code})`, `(e'code')`,
    `(+func)`) runs it in the current shell, but the splitter cuts at the `(` so `git stash`, `git checkout`, `git push`
    and `git add -A` inside it were invisible to gate 1 (ALLOWED end to end). The command is now denied as a whole."""

    @pytest.mark.parametrize(
        "command",
        [
            ": *(e:'git stash':)",
            ": *(e:'git checkout main':)",
            ": *(e:'git push origin main':)",
            ": *(e:'git add -A':)",
            ": *(e:'gh pr merge 1':) ; git status",
            ": *(e{git stash})",
            ": *(e'git stash')",
            "echo hi; : a.py(e:'git reset --hard':)",
        ],
    )
    def test_a_git_verb_inside_the_qualifier_is_denied(self, command, clean_env):
        blocked, reason = bbo.decision(command)
        assert blocked is True, command
        assert reason == _lib.CODE_QUALIFIER_REASON, command

    @pytest.mark.parametrize(
        "command",
        [
            "ls *(.)",
            "git status; ls *(.N)",
            "git log -- *.py",
            "echo '*(e:git stash:)'",
            'echo "*(e:git stash:)"',
            "git commit -m 'see *(e:git stash:)' -- a.py",
            "cat <<'EOF'\n*(e:git stash:)\nEOF",
            "ls *(e:cd T:)",
            "ls *(/om[1,3])",
        ],
    )
    def test_plain_qualifiers_and_quoted_text_stay_allowed(self, command, clean_env):
        assert bbo.decision(command)[0] is False, command

    @pytest.mark.parametrize(
        "command",
        [
            # round 8b, B1: the three shapes the round-8 predicate missed, each hiding a gate-1 verb
            ": *`:`(e:'git stash':)",
            "x=e; : *($x:'git stash':)",
            ": *($'\\145':'git stash':)",
            ": *('e':'git stash':)",
            "x='*(e:git stash:)'; : ${~x}",
            "x='*(e:git stash:)'; : $~x",
            "setopt globsubst; x='*(e:git stash:)'; : $x",
            "set -o glob_subst; x='*(e:git checkout main:)'; : $x",
            "emulate sh; x='*(e:git add -A:)'; : $x",
            ": *`:`(e:'git push origin main':)",
        ],
    )
    def test_the_round8b_shapes_are_denied_as_a_whole(self, command, clean_env):
        blocked, reason = bbo.decision(command)
        assert blocked is True, command
        assert reason == _lib.CODE_QUALIFIER_REASON, command

    @pytest.mark.parametrize(
        "command",
        [
            # round 9, B-1: an escaped backtick or `$` in a double-quoted body is live once the shell strips the backslash
            'eval ": \\`git stash\\`"',
            'bash -c ": \\`git stash\\`"',
            'zsh -c "echo \\`git checkout main\\`"',
            'trap ": \\`git reset --hard\\`" DEBUG',
            "x='*(e:git stash:)'; eval \": \\${~x}\"",
            "x='*(e:git add -A:)'; eval \": \\$~x\"",
            "x='*(e:git stash:)'; trap \": \\${~x}\" DEBUG",
            "x='*(e:git stash:)'; f() { eval \": \\${~x}\"; }; f",
            "x='$(git stash)'; eval \": \\${(e)x}\"",
            # round 9, B-2: GLOB_SUBST is command-wide state
            "x='*(e:git stash:)'; setopt -m '*subst' ; : $x",
            "x='*(e:git stash:)'; eval 'setopt globsubst'; : $x",
            "x='*(e:git stash:)'; trap 'setopt globsubst' DEBUG; : $x",
            "x='*(e:git stash:)'; emulate zsh -o globsubst -c ': $x'",
            "x='*(e:git stash:)'; zsh --globsubst -c ': $x'",
        ],
    )
    def test_the_round9_shapes_are_denied(self, command, clean_env):
        blocked, reason = bbo.decision(command)
        assert blocked is True, command
        assert reason in (_lib.CODE_QUALIFIER_REASON, "state-verb:stash", "state-verb:checkout", "state-verb:reset"), (command, reason)

    @pytest.mark.parametrize(
        "command",
        [
            'eval "echo \\$HOME \\`date\\`"',
            'bash -c "echo \\${x}"',
            "setopt extendedglob; echo $x",
            "emulate zsh -c 'echo $x'",
        ],
    )
    def test_the_round9_controls_stay_allowed(self, command, clean_env):
        assert bbo.decision(command)[0] is False, command

    @pytest.mark.parametrize(
        "command",
        [
            "x=`(cd a; git rev-parse HEAD)`; git status",
            "setopt extendedglob; git status",
            "setopt globsubst; git status",
            "git commit -m 'setopt globsubst $x' -- a.py",
            "git log -- *(om[1,3])",
        ],
    )
    def test_the_round8b_controls_stay_allowed(self, command, clean_env):
        assert bbo.decision(command)[0] is False, command


class TestGlobalValueOptionsAndZshEquals:
    """Gate 1 must read the REAL subcommand. git's value-taking global options (`--attr-source <x>`,
    `--config-env <x>`, `--super-prefix <x>`, each also as `--opt=<x>`) and zsh's `=git` (which expands to
    the path of git) must not hide a state verb. Before the fix the option's VALUE was read as the
    subcommand and `=git` was not a git word at all, so `git --attr-source HEAD reset --hard HEAD` and
    `=git reset --hard HEAD` were allowed (GH review blocker B-4.3-r3-4). Every denial is paired with a
    read-only twin that must stay allowed."""

    @pytest.mark.parametrize(
        ("command", "reason"),
        [
            ("git --attr-source HEAD reset --hard HEAD", "state-verb:reset"),
            ("git --attr-source=HEAD reset --hard HEAD", "state-verb:reset"),
            ("git --attr-source HEAD checkout -b zz", "state-verb:checkout"),
            ("git --attr-source HEAD switch other", "state-verb:switch"),
            ("git --attr-source HEAD stash", "state-verb:stash"),
            ("git --config-env core.x=VAR reset --hard HEAD", "state-verb:reset"),
            ("git --config-env=core.x=VAR checkout other", "state-verb:checkout"),
            ("git --super-prefix sub/ reset --hard HEAD", "state-verb:reset"),
            ("git --super-prefix=sub/ rebase main", "state-verb:rebase"),
            ("git --namespace ns reset --hard HEAD", "state-verb:reset"),
            ("git --attr-source HEAD -C . reset --hard HEAD", "state-verb:reset"),
            ("git -C . --attr-source HEAD reset --hard HEAD", "state-verb:reset"),
            ("=git reset --hard HEAD", "state-verb:reset"),
            ("=git checkout -b zz", "state-verb:checkout"),
            ("=git stash", "state-verb:stash"),
            ("=git --attr-source HEAD reset --hard HEAD", "state-verb:reset"),
            ("sudo =git reset --hard HEAD", "state-verb:reset"),
            ("echo hi; =git reset --hard HEAD", "state-verb:reset"),
            ("bash -c '=git reset --hard HEAD'", "state-verb:reset"),
        ],
    )
    def test_the_state_verb_behind_the_option_or_equals_is_denied(self, command, reason, clean_env):
        assert bbo.decision(command) == (True, reason), command

    @pytest.mark.parametrize(
        "command",
        [
            "git --attr-source HEAD status",
            "git --attr-source=HEAD status",
            "git --attr-source HEAD log --oneline",
            "git --config-env core.x=VAR diff",
            "git --config-env=core.x=VAR show HEAD",
            "git --super-prefix sub/ status",
            "git --namespace ns branch --list",
            "=git status",
            "=git log -1",
            "=git --attr-source HEAD status",
            "sudo =git diff",
        ],
    )
    def test_the_read_only_twin_stays_allowed(self, command, clean_env):
        assert bbo.decision(command) == (False, "no-git-state-verb"), command

    def test_a_value_that_looks_like_a_state_verb_is_not_one(self, clean_env):
        # The option's value is consumed as a value: `reset` here is a ref name, the subcommand is `log`.
        assert bbo.decision("git --attr-source reset log") == (False, "no-git-state-verb")
        assert bbo.decision("git --super-prefix checkout/ status") == (False, "no-git-state-verb")


# ===========================================================================
# A program word the shell builds, with a git state verb behind it (#nnnn cycle 2, B-R4-1; GH #nnnn).
#
# `git$(:) reset --hard HEAD` runs `git reset --hard HEAD`, but `_split_segments` cuts a word at `$(` and at a backtick,
# so the program word of the segment was `git` or `gi`, never the whole word, and gate 1 read a segment that was not
# git. A brace list cut the same way (`{git$(:),reset,--hard,HEAD}`) left a fragment that started with `{`. And a word
# with a `${x}` or `$x` in it (`gi${x}t`) is not `git` to the basename test. `git_segments` now answers the untokenizable
# sentinel for an item whose program word holds a `$` or a backtick (or is a brace list that does) when the arguments
# behind it name a guarded git subcommand (checkout, switch, stash, reset, rebase, worktree, restore, clean, push,
# commit, branch -d/-D/--delete, a bulk add). The deny tests below pin EACH shape: the substitution glued at the END of
# the word, glued MID-word, a bare `$VAR` program, and a brace list; each bare, inside bash -c, sh -c, zsh -c and
# through eval. Allow controls pin that a dynamic program with no git subcommand behind it stays allowed.
# ===========================================================================

_DYN_TAILS = [
    ("reset --hard HEAD", "reset"),
    ("branch -D main", "branch"),
    ("checkout main", "checkout"),
    ("push origin main", "push"),
]
# Program words the shell builds; "{prog} {tail}" is the whole command.
_DYN_PROGRAMS = {
    # the substitution / expansion glued at the END of the word
    "end-dollar-paren": "git$(:)",
    "end-empty-backticks": "git``",
    "end-backtick-pair": "git`:`",
    "end-brace-param": "git${x}",
    "end-dollar-name": "git$x",
    # glued MID-word
    "mid-dollar-paren": "gi$(:)t",
    "mid-backtick-pair": "g`:`it",
    "mid-brace-param": "gi${x}t",
    "mid-name-then-quote": "gi$x't'",
    # at the START of the word
    "start-dollar-paren": "$(:)git",
    "start-brace-param": "${x}git",
    # the whole word is built
    "var": "$G",
    "braced-var": "${G}",
    "quoted-var": '"$G"',
    "substitution": "$(echo git)",
    "backticks": "`echo git`",
    "param-default": "${G:-git}",
    # behind a wrapper and a path
    "env-wrapper": "env git$(:)",
    "sudo-wrapper": "sudo gi${x}t",
    "assignment-prefix": "A=1 git$(:)",
    "path-then-dynamic": "/usr/bin/gi${x}t",
    # TWO OR MORE substitutions with nothing between them build ONE word (round 3, B-C2R2-1): `_cwd_items` used to give the
    # join marker between them an item of its own, so the item with the verb no longer started with a built word
    "adj-end-paren-pair": "git$(:)$(:)",
    "adj-end-paren-triple": "git$(:)$(:)$(:)",
    "adj-end-backtick-pair": "git`:``:`",
    "adj-end-empty-backtick-pairs": "git````",
    "adj-end-paren-then-backtick": "git$(:)`:`",
    "adj-end-backtick-then-paren": "git`:`$(:)",
    "adj-end-with-space-between": "git$(:) $(:)",
    "adj-mid-paren-pair": "gi$(:)$(:)t",
    "adj-mid-after-first-char": "g$(:)$(:)it",
    "adj-mid-backtick-pair": "g`:``:`it",
    "adj-start-paren-pair": "$(:)$(:)git",
    "adj-start-backtick-pair": "`:``:`git",
    "adj-whole-word-paren-pair": "$(echo g)$(echo it)",
    "adj-whole-word-paren-triple": "$(echo g)$(echo i)$(echo t)",
    "adj-whole-word-backtick-pair": "`echo g``echo it`",
    "adj-whole-word-backtick-then-paren": "`echo g`$(echo it)",
    "adj-whole-word-paren-then-backtick": "$(echo g)`echo it`",
    "adj-whole-word-with-space-between": "$(echo g) $(echo it)",
    "adj-param-then-paren-pair": "${x}$(echo g)$(echo it)",
    "adj-env-wrapper": "env git$(:)$(:)",
    "adj-sudo-wrapper": "sudo $(echo g)$(echo it)",
    "adj-assignment-prefix": "A=1 $(echo g)$(echo it)",
    "adj-path-then-pair": "/usr/bin/gi$(:)$(:)t",
    # a substitution NESTED in the one that builds the word closes in the same segment (round 3)
    "nested-end-paren": "git$(echo $(echo a))",
    "nested-end-paren-two-inner": "git$(echo $(echo a)$(echo b))",
    "nested-end-backtick-outer": "git`echo $(echo a)`",
    "nested-end-paren-backtick-inner": "git$(echo `echo a`)",
    "nested-mid-paren": "gi$(echo $(echo a))t",
    "nested-whole-word": "$(echo $(echo g))$(echo it)",
}
_DYN_PROGRAM_COMMANDS = [f"{prog} {tail}" for prog in _DYN_PROGRAMS.values() for tail, _sub in _DYN_TAILS]
# A brace list is one word the shell expands into the command: the substitution sits INSIDE the word.
_DYN_BRACE_PROGRAMS = {
    "brace-dollar-paren": "git$(:)",
    "brace-quoted-paren-in-substitution": 'git$(: ")}")',
    "brace-backtick-pair": "git`:`",
    "brace-empty-backticks": "git``",
    "brace-brace-param": "gi${x}t",
    "brace-mid-dollar-paren": "gi$(:)t",
    "brace-mid-backticks": "g`:`it",
    "brace-var": "$G",
    # two or more adjacent substitutions inside the one brace word (round 3, B-C2R2-1)
    "brace-adj-end-paren-pair": "git$(:)$(:)",
    "brace-adj-end-backtick-pair": "git`:``:`",
    "brace-adj-end-mixed": "git`:`$(:)",
    "brace-adj-mid-paren-pair": "gi$(:)$(:)t",
    "brace-adj-whole-paren-pair": "$(echo g)$(echo it)",
    "brace-adj-whole-backtick-pair": "`echo g``echo it`",
    "brace-adj-whole-mixed": "`echo g`$(echo it)",
    "brace-nested-end-paren": "git$(echo $(echo a))",
    "brace-nested-end-paren-two-inner": "git$(echo $(echo a)$(echo b))",
    "brace-adj-param-then-pair": "${x}$(echo g)$(echo it)",
}
_DYN_BRACE_TAILS = [
    ",reset,--hard,HEAD",
    ",branch,-D,main",
    ",checkout,main",
    ",push,origin,main",
]
_DYN_BRACE_COMMANDS = [f"{{{prog}{tail}}}" for prog in _DYN_BRACE_PROGRAMS.values() for tail in _DYN_BRACE_TAILS]
_DYN_WRAPPERS = ["bare", "bash -c", "sh -c", "zsh -c", "/bin/bash -c", "eval"]
_DYN_DENY = (True, "untokenizable-segment-with-git")


def _dyn_wrapped(command: str, wrapper: str) -> str:
    return command if wrapper == "bare" else f"{wrapper} {_shlex_quote(command)}"


def _shlex_quote(text: str) -> str:
    import shlex

    return shlex.quote(text)


def _dyn_chain(command: str):
    import pretooluse_bash as ptb

    event = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": "/private/tmp"}
    block, _detail = ptb.resolve_block(event, command, "/private/tmp")
    return block


@pytest.mark.parametrize("wrapper", _DYN_WRAPPERS)
@pytest.mark.parametrize("command", _DYN_PROGRAM_COMMANDS)
def test_a_program_word_the_shell_builds_with_a_git_state_verb_behind_it_is_denied(command, wrapper, clean_env):
    wrapped = _dyn_wrapped(command, wrapper)
    block, reason = bbo.decision(wrapped)
    assert block is True, wrapped
    # the substitutions glued at the start of the word (`$(:)git`, `$(:)$(:)git`, `` `:``:`git ``) leave a real `git ...`
    # segment behind them, which gate 1 already read as the state verb; every other shape has no segment but the sentinel
    assert reason == _DYN_DENY[1] or command.startswith(("$(:)git", "$(:)$(:)git", "`:``:`git")), (wrapped, reason)


# bash splits `git${IFS}reset${IFS}--hard${IFS}HEAD` into the words of `git reset --hard HEAD`: the subcommand is inside
# the program word, which is one token to the tokenizer.
@pytest.mark.parametrize("wrapper", _DYN_WRAPPERS)
@pytest.mark.parametrize(
    "command",
    [
        "git${IFS}reset${IFS}--hard${IFS}HEAD",
        "git${IFS}branch${IFS}-D${IFS}main",
        "git${IFS}checkout${IFS}main",
        "git${IFS}push${IFS}origin${IFS}main",
        "${G}${IFS}reset${IFS}--hard",
    ],
)
def test_a_subcommand_inside_a_program_word_the_shell_builds_is_denied(command, wrapper, clean_env):
    wrapped = _dyn_wrapped(command, wrapper)
    assert bbo.decision(wrapped) == _DYN_DENY, wrapped


@pytest.mark.parametrize("wrapper", _DYN_WRAPPERS)
@pytest.mark.parametrize("command", _DYN_BRACE_COMMANDS)
def test_a_brace_list_whose_program_word_the_shell_builds_is_denied(command, wrapper, clean_env):
    wrapped = _dyn_wrapped(command, wrapper)
    assert bbo.decision(wrapped) == _DYN_DENY, wrapped


@pytest.mark.parametrize(
    "command",
    [
        "git$(:) reset --hard HEAD",
        "git`` reset --hard HEAD",
        "gi${x}t branch -D main",
        "gi$(:)t checkout main",
        "{git$(:),reset,--hard,HEAD}",
        "{gi${x}t,reset,--hard,HEAD}",
        '{git$(: ")}"),reset,--hard,HEAD}',
        "{git`:`,reset,--hard,HEAD}",
        "bash -c '{git$(:),reset,--hard,HEAD}'",
        "bash -c 'gi${x}t branch -D main'",
        "eval 'git$(:) reset --hard HEAD'",
        'eval "gi${x}t branch -D main"',
        "$G reset --hard",
        "git$(:) push origin main",
    ],
)
def test_the_dispatcher_chain_denies_the_program_word_the_shell_builds(command, sandbox):
    # the same commands pass `bbo.decision` and `resolve_block` (None) on the end-of-cycle-1 tree
    assert _dyn_chain(command) is not None, command


@pytest.mark.parametrize(
    "command",
    [
        "A=1 git$(:) reset --hard HEAD && true",
        "true; gi${x}t checkout main",
        "true && {git$(:),reset,--hard,HEAD}",
        "echo hi\ngit$(:) reset --hard HEAD",
        "( git$(:) reset --hard HEAD )",
        "echo $(git$(:) reset --hard HEAD)",
        "echo `gi${x}t checkout main`",
        "git$(:) -C /tmp/x reset --hard HEAD",
        "gi${x}t --no-pager checkout main",
        "bash -c 'bash -c \"gi\\${x}t reset --hard HEAD\"'",
    ],
)
def test_a_program_word_the_shell_builds_is_denied_in_a_chain_a_subshell_and_a_dynamic_shell(command, clean_env):
    assert bbo.decision(command) == _DYN_DENY, command


# Adjacent substitutions (round 3, B-C2R2-1): every guarded verb behind every adjacent-substitution program, in every wrapper.
_ADJ_PROGRAMS = ["git$(:)$(:)", "$(echo g)$(echo it)"] + ["`echo g``echo it`", "`echo g`$(echo it)", "gi$(:)$(:)t"]
_ADJ_TAILS = [
    "reset --hard",
    "branch -D main",
    "checkout main",
    "checkout -- .",
    "stash",
    "clean -fdx",
    "switch main",
    "rebase main",
    "worktree add ../w",
    "restore f",
    "add -A",
    "commit -a -m x",
    "push origin main",
]


@pytest.mark.parametrize("wrapper", _DYN_WRAPPERS)
@pytest.mark.parametrize("tail", _ADJ_TAILS)
@pytest.mark.parametrize("prog", _ADJ_PROGRAMS)
def test_adjacent_substitutions_that_build_the_program_word_are_denied_for_every_guarded_verb(prog, tail, wrapper, clean_env):
    wrapped = _dyn_wrapped(f"{prog} {tail}", wrapper)
    assert bbo.decision(wrapped) == _DYN_DENY, wrapped


@pytest.mark.parametrize(
    "command",
    [
        "git$(:)$(:) reset --hard",
        "gi$(:)$(:)t reset --hard",
        "g$(:)$(:)it checkout main",
        "$(echo g)$(echo it) reset --hard",
        "$(echo g)$(echo it) branch -D main",
        "$(echo g)$(echo it) stash",
        "$(echo g)$(echo it) clean -fdx",
        "$(echo g)$(echo it) checkout -- .",
        "`echo g``echo it` reset --hard",
        "`echo g`$(echo it) reset --hard",
        "${x}$(echo g)$(echo it) reset --hard",
        "{$(echo g)$(echo it),reset,--hard}",
        "true && $(echo g)$(echo it) reset --hard",
        "true; $(echo g)$(echo it) reset --hard",
        "echo hi\n$(echo g)$(echo it) reset --hard",
        "( $(echo g)$(echo it) reset --hard )",
        "echo $($(echo g)$(echo it) reset --hard)",
        "echo `$(echo g)$(echo it) reset --hard`",
        "bash -c '$(echo g)$(echo it) reset --hard'",
        "eval '$(echo g)$(echo it) reset --hard'",
        "bash -c 'eval \"git$(:)$(:) reset --hard\"'",
    ],
)
def test_the_dispatcher_chain_denies_adjacent_substitutions_that_build_the_program_word(command, sandbox):
    assert _dyn_chain(command) is not None, command


# A substitution NESTED in the one that builds the word closes in the same segment (round 3: the inner join used to block the
# outer one, so `git$(echo $(echo a)) reset --hard` was allowed; with two inner substitutions it was denied by accident).
@pytest.mark.parametrize("wrapper", _DYN_WRAPPERS)
@pytest.mark.parametrize(
    "command",
    [
        "git$(echo $(echo a)) reset --hard",
        "git$(echo $(echo a)$(echo b)) reset --hard",
        "git$(echo `echo a`) branch -D main",
        "git`echo $(echo a)` checkout main",
        "gi$(echo $(echo a))t stash",
        "$(echo $(echo g))$(echo it) clean -fdx",
        "{git$(echo $(echo a)),reset,--hard}",
    ],
)
def test_a_substitution_nested_in_the_one_that_builds_the_program_word_is_denied(command, wrapper, clean_env):
    wrapped = _dyn_wrapped(command, wrapper)
    assert bbo.decision(wrapped) == _DYN_DENY, wrapped


@pytest.mark.parametrize(
    "command",
    [
        "git$(echo $(echo a)) reset --hard",
        "git$(echo $(echo a)$(echo b)) reset --hard",
        "bash -c 'git$(echo $(echo a)) reset --hard'",
        "eval 'gi$(echo $(echo a))t stash'",
    ],
)
def test_the_dispatcher_chain_denies_a_nested_substitution_in_the_program_word(command, sandbox):
    assert _dyn_chain(command) is not None, command


@pytest.mark.parametrize(
    "command",
    [
        "git$(echo $(echo a)) status",
        "echo $(echo $(echo a)) reset",
        "$(echo $(echo a)) status",
        "git -C $(dirname $(pwd)) status",
    ],
)
def test_a_nested_substitution_with_no_guarded_verb_behind_a_built_program_stays_allowed(command, clean_env):
    assert bbo.decision(command) == (False, "no-git-state-verb"), command


@pytest.mark.parametrize(
    "command",
    [
        "$(date)$(whoami)",
        "$(date)$(whoami) status",
        "echo $(a)$(b) reset",
        "echo $(a)$(b) reset --hard",
        "echo `a``b` checkout main",
        "git$(:)$(:) status",
        "git$(:)$(:) log --oneline",
        "$(echo g)$(echo it) status",
        "`echo g``echo it` log -5",
        "{echo,$(a)$(b),reset}",
        "{git$(:)$(:),status}",
        "true && $(date)$(whoami)",
        "x=$(a)$(b) true",
        "echo $(a)$(b)$(c)",
    ],
)
def test_adjacent_substitutions_with_no_guarded_verb_behind_a_built_program_stay_allowed(command, clean_env):
    assert bbo.decision(command) == (False, "no-git-state-verb"), command


# A shell the program word builds (`$SHELL -c '...'`) hands its `-c` body to the same reader as `bash -c`.
@pytest.mark.parametrize(
    ("command", "reason"),
    [
        ("$SHELL -c 'git reset --hard HEAD'", "state-verb:reset"),
        ("\"$SH\" -c 'git branch -D main'", "branch-delete"),
        ("$SH -c 'gi${x}t branch -D main'", "untokenizable-segment-with-git"),
        ("${SH:-bash} -lc 'git checkout main'", "state-verb:checkout"),
    ],
)
def test_the_c_body_of_a_shell_the_program_word_builds_is_read(command, reason, clean_env):
    assert bbo.decision(command) == (True, reason), command


@pytest.mark.parametrize(
    "command",
    [
        "$PY script.py",
        "$PY script.py checkout",
        "$PY -m pytest -k reset",
        '"$(command -v python3)" -V',
        "$G status",
        "$G log --oneline -5",
        "$G diff HEAD~1 -- a.py",
        "echo $(git rev-parse HEAD)",
        "git status",
        "git log --oneline -5",
        "git diff HEAD~1 -- a.py",
        "{ git status; }",
        "echo {a,b}",
        "echo ${x}",
        "echo ${#arr[@]}",
        "git log -n \"${#list[@]}\"",
        'git log --format="%H $x"',
        'git diff "$base" HEAD',
        'git commit -m "cost $5" -- a.py',
        "$HOME/bin/tool reset",
        "${LANE_DIR}/bin/tool checkout",
        "{$PY,script.py}",
        "{echo,reset,$(date)}",
        "$PY -c 'print(1)'",
        "bash -c '$PY script.py'",
        "eval '$PY script.py'",
        "git$(:) status",
        "gi${x}t log --oneline",
        "{git$(:),status}",
        "env $PY script.py",
        # the `-c` body of a program the shell builds is read as a shell body; a body that is no git command is allowed
        # (the program may be python or jq, whose `-c` is code or a filter, #nnnn cycle 2 round 2, B2)
        "\"$PY\" -c 'print(\"git\")'",
        "$PY -c 'import os; os.system(\"git status\")'",
        "$PY -c \"import subprocess; subprocess.run(['git','status'])\"",
        "\"$JQ\" -c 'select(.name==\"git\")' f.json",
        "$PY -c 'print(1); print(\"digit\")'",
        "$GREP -c 'git status' log.txt",
        "$SH -c 'git status'",
        "$SH -c 'echo \"git'",
    ],
)
def test_the_allow_controls_for_the_program_word_the_shell_builds_stay_allowed(command, clean_env):
    assert bbo.decision(command) == (False, "no-git-state-verb"), command


@pytest.mark.parametrize(
    ("command", "reason"),
    [
        # `$X -c <a body that is, or cannot be told from, a guarded git command>` is refused whatever `$X` is
        ("$GREP -c 'git reset' log.txt", "state-verb:reset"),
        ('"$RG" -c \'git checkout\' src/', "state-verb:checkout"),
        ("$PY -c 'print(\"git reset\")'", "zsh-glob-qualifier-code"),
        ("$PY -c 'import os; os.system(\"git reset --hard\")'", "zsh-glob-qualifier-code"),
        ("$PY -c \"import subprocess; subprocess.run(['git','reset','--hard'])\"", "zsh-glob-qualifier-code"),
        ("$X -c 'git re\"\"set --hard '\"'\"", "untokenizable-segment-with-git"),
        ("$X -c \"git 'reset --hard\"", "untokenizable-segment-with-git"),
        ("$SH -c 'echo *(e:\"git stash\":)'", "zsh-glob-qualifier-code"),
    ],
)
def test_the_c_body_of_a_program_the_shell_builds_is_refused_when_it_is_a_guarded_git_command(command, reason, clean_env):
    assert bbo.decision(command) == (True, reason), command


@pytest.mark.parametrize("command", ["git status", "git log --oneline -5", "$PY script.py", '"$(command -v python3)" -V',
                                     "{ git status; }", "echo {a,b}", "echo ${x}", "git diff HEAD~1 -- a.py",
                                     "echo ${#arr[@]}", 'git log --format="%H $x"', 'git diff "$base" HEAD',
                                     "echo $(git rev-parse HEAD)", "git log -n \"${#list[@]}\""])
def test_the_dispatcher_chain_allows_the_allow_controls(command, sandbox):
    assert _dyn_chain(command) is None, command


def test_the_guarded_subcommands_of_a_program_word_the_shell_builds_cover_every_gate_1_state_verb():
    assert bbo.STATE_VERBS <= _lib._DYNAMIC_PROGRAM_SUBS
    assert {"push", "commit"} <= _lib._DYNAMIC_PROGRAM_SUBS


# ===========================================================================
# The REAL hook entry (#nnnn cycle 2, round 2, B1).
#
# `bash_gate.sh` is the shell pre-filter the Bash hook runs first; it hands the payload to `pretooluse_bash.py` only when
# the payload holds a substring a gate could act on. Every test above calls `bbo.decision` or `resolve_block` directly,
# so it cannot see a pre-filter that never lets the command through: before its BUILT-WORD arm a command with no literal
# `git` (`{gi${x}t,reset,--hard,HEAD}`, `$G reset --hard`) was fast-allowed with no gate run, and the suite was green. The
# tests below pipe a hook payload through the real `bash_gate.sh`: one with a stub dispatcher (the payload must REACH it,
# for every shape and every tail in every wrapper) and one with the real dispatcher (the command must be DENIED, for every
# shape in every wrapper, the tail rotating so every verb is read through every shape).
# ===========================================================================

_HOOKS_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _entry_home(root, *, stub: bool):
    """A throwaway $HOME whose .claude/hooks holds the real bash_gate.sh and either the real hooks or a stub dispatcher."""
    claude = root / ".claude"
    claude.mkdir(parents=True)
    (claude / ".enforce").write_text("")
    if stub:
        hooks = claude / "hooks"
        hooks.mkdir()
        (hooks / "pretooluse_bash.py").write_text("import sys\nsys.stdin.read()\nprint('DISPATCHED')\n")
        os.symlink(os.path.join(_HOOKS_DIR, "bash_gate.sh"), hooks / "bash_gate.sh")
    else:
        os.symlink(_HOOKS_DIR, claude / "hooks")
    return root


@pytest.fixture(scope="module")
def stub_entry(tmp_path_factory):
    return _entry_home(tmp_path_factory.mktemp("stub_entry"), stub=True)


@pytest.fixture(scope="module")
def real_entry(tmp_path_factory):
    return _entry_home(tmp_path_factory.mktemp("real_entry"), stub=False)


def _through_entry(home, command: str, cwd: str = "/private/tmp") -> str:
    """The stdout of the real bash_gate.sh for a hook payload that runs `command` in the event directory `cwd`."""
    payload = {
        "session_id": "s1",
        "transcript_path": "/home/u/.claude/projects/-x/s1.jsonl",
        "cwd": cwd,
        "tool_input": {"command": command},
        "hook_event_name": "PreToolUse",
        "tool_name": "Bash",
    }
    env = {k: v for k, v in os.environ.items() if not k.startswith("CSA_") and k not in ("HOME", "GIT_DIR")}
    env["HOME"] = str(home)
    gate = os.path.join(home, ".claude", "hooks", "bash_gate.sh")
    proc = subprocess.run(
        ["bash", gate],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        timeout=60,
        cwd="/private/tmp",
        env=env,
    )
    assert proc.returncode == 0, proc.stderr
    return proc.stdout


_IFS_PROGRAMS = {
    "ifs-git": "git${IFS}reset${IFS}--hard${IFS}HEAD",
    "ifs-branch": "git${IFS}branch${IFS}-D${IFS}main",
    "ifs-var": "${G}${IFS}reset${IFS}--hard",
}
_ENTRY_PROGRAM_SHAPES = {
    **{k: [f"{prog} {tail}" for tail, _sub in _DYN_TAILS] for k, prog in _DYN_PROGRAMS.items()},
    **{k: [f"{{{prog}{tail}}}" for tail in _DYN_BRACE_TAILS] for k, prog in _DYN_BRACE_PROGRAMS.items()},
    **{k: [cmd] for k, cmd in _IFS_PROGRAMS.items()},
}
_ENTRY_SHAPE_KEYS = list(_ENTRY_PROGRAM_SHAPES)


def test_the_entry_shape_table_holds_every_program_word_shape():
    assert set(_DYN_PROGRAMS) <= set(_ENTRY_PROGRAM_SHAPES)
    assert set(_DYN_BRACE_PROGRAMS) <= set(_ENTRY_PROGRAM_SHAPES)
    assert len(_ENTRY_SHAPE_KEYS) == len(_DYN_PROGRAMS) + len(_DYN_BRACE_PROGRAMS) + len(_IFS_PROGRAMS)
    assert all(len(cmds) == 4 for k, cmds in _ENTRY_PROGRAM_SHAPES.items() if k in _DYN_PROGRAMS | _DYN_BRACE_PROGRAMS)


@pytest.mark.parametrize("wrapper", _DYN_WRAPPERS)
@pytest.mark.parametrize("shape", _ENTRY_SHAPE_KEYS)
def test_bash_gate_hands_every_program_word_shape_to_the_dispatcher(shape, wrapper, stub_entry):
    for command in _ENTRY_PROGRAM_SHAPES[shape]:
        wrapped = _dyn_wrapped(command, wrapper)
        assert _through_entry(stub_entry, wrapped).strip() == "DISPATCHED", wrapped


@pytest.mark.parametrize("wrapper", _DYN_WRAPPERS)
@pytest.mark.parametrize("shape", _ENTRY_SHAPE_KEYS)
def test_the_real_hook_entry_denies_every_program_word_shape(shape, wrapper, real_entry):
    commands = _ENTRY_PROGRAM_SHAPES[shape]
    command = commands[(_ENTRY_SHAPE_KEYS.index(shape) + _DYN_WRAPPERS.index(wrapper)) % len(commands)]
    wrapped = _dyn_wrapped(command, wrapper)
    assert _is_deny(_through_entry(real_entry, wrapped)), wrapped


_ENTRY_CHAIN_DENIES = [
    "git$(:) reset --hard HEAD",
    "gi${x}t branch -D main",
    "gi$(:)t checkout main",
    "{gi${x}t,reset,--hard,HEAD}",
    "{git`:`,reset,--hard,HEAD}",
    "$G reset --hard",
    "$(echo gi)t reset --hard",
    "g`:`it reset --hard",
    "eval 'gi${x}t reset --hard'",
    'eval "$G reset --hard"',
    "$SH -c 'g`:`it stash'",
    "G=gi; ${G}t push origin main",
    "$G res''et --hard",
    "$G switch main",
    "$G rebase main",
    "$G clean -fd",
    "$G stash",
    "$G worktree add ../w",
    "$G restore f",
    "$G add -A",
    "$G commit -a -m x",
    "true && {gi${x}t,reset,--hard,HEAD}",
    "echo hi\n$G reset --hard HEAD",
    "( $G reset --hard HEAD )",
    "echo `$G checkout main`",
    "$GREP -c 'git reset' log.txt",
    "$PY -c 'print(\"git reset\")'",
    # adjacent substitutions, nothing between them (round 3, B-C2R2-1)
    "git$(:)$(:) reset --hard",
    "gi$(:)$(:)t reset --hard",
    "g$(:)$(:)it checkout main",
    "$(echo g)$(echo it) reset --hard",
    "$(echo g)$(echo it) branch -D main",
    "$(echo g)$(echo it) stash",
    "$(echo g)$(echo it) clean -fdx",
    "$(echo g)$(echo it) checkout -- .",
    "`echo g``echo it` reset --hard",
    "`echo g`$(echo it) reset --hard",
    "${x}$(echo g)$(echo it) reset --hard",
    "{$(echo g)$(echo it),reset,--hard}",
    "true && $(echo g)$(echo it) reset --hard",
    "bash -c '$(echo g)$(echo it) reset --hard'",
    "eval '$(echo g)$(echo it) reset --hard'",
    "git$(echo $(echo a)) reset --hard",
    "git$(echo $(echo a)$(echo b)) reset --hard",
]


@pytest.mark.parametrize("command", _ENTRY_CHAIN_DENIES)
def test_the_real_hook_entry_denies_a_built_program_word_with_a_guarded_verb(command, real_entry):
    assert _is_deny(_through_entry(real_entry, command)), command


_ENTRY_ALLOWS = [
    "$PY script.py",
    "$PY script.py checkout",
    '"$(command -v python3)" -V',
    "$G status",
    "echo $HOME",
    "echo ${x}",
    "$HOME/bin/tool reset",
    "{$PY,script.py}",
    "env $PY script.py",
    "$PY -c 'print(1)'",
    "\"$PY\" -c 'print(\"git\")'",
    "$PY -c 'import os; os.system(\"git status\")'",
    "$PY -c \"import subprocess; subprocess.run(['git','status'])\"",
    "\"$JQ\" -c 'select(.name==\"git\")' f.json",
    "gi${x}t log --oneline",
    "{git$(:),status}",
    "echo $(git rev-parse HEAD)",
    "$(date)$(whoami)",
    "echo $(a)$(b) reset",
    "git$(:)$(:) status",
    "$(echo g)$(echo it) status",
]


# CAR-22 C2 (coordinator ruling on C2's diff): these _ENTRY_ALLOWS rows are still never denied (gate 1 and this gate
# stay silent), but gate 7's protected-target check now asks on them: a program word the shell builds (B-2 + D-7, R-NONLIT). Each asserts that exact ask and nothing else.
_ENTRY_PROTECTED_TARGET_ASKS = {
    '$PY script.py checkout': oag.R_NONLIT,
    '$HOME/bin/tool reset': oag.R_NONLIT,
    '"$PY" -c \'print("git")\'': oag.R_NONLIT,
    '$PY -c \'import os; os.system("git status")\'': oag.R_NONLIT,
    '$PY -c "import subprocess; subprocess.run([\'git\',\'status\'])"': oag.R_NONLIT,
    '"$JQ" -c \'select(.name=="git")\' f.json': oag.R_NONLIT,
    '{git$(:),status}': oag.R_NONLIT,
    'git$(:)$(:) status': oag.R_NONLIT,
}


@pytest.mark.parametrize("command", [c for c in _ENTRY_ALLOWS if c not in _ENTRY_PROTECTED_TARGET_ASKS])
def test_the_real_hook_entry_allows_the_built_program_word_controls(command, real_entry):
    assert _through_entry(real_entry, command).strip() == "", command


@pytest.mark.parametrize("command", sorted(_ENTRY_PROTECTED_TARGET_ASKS))
def test_the_real_hook_entry_gives_only_gate_7s_ask_for_these_controls(command, real_entry):
    assert set(_ENTRY_PROTECTED_TARGET_ASKS) <= set(_ENTRY_ALLOWS)
    out = _through_entry(real_entry, command).strip()
    lines = out.splitlines()
    assert len(lines) == 1, out
    hso = json.loads(lines[0])["hookSpecificOutput"]
    assert hso["permissionDecision"] == "ask", out
    assert hso["permissionDecisionReason"] == oag.message_for(oag.PT_PREFIX + _ENTRY_PROTECTED_TARGET_ASKS[command]), out


# CAR-22 M1: a git word split by quotes or a backslash (`gi''t`, `g\it`, `"gi"t`) holds no literal `git`, no `$` or
# backtick and, in `... push origin HEAD`, no PR word, so before bash_gate.sh read its unquoted copy for `git` the
# payload fell to the `*)` arm and the shim exited 0: on `main` the push ran with no prompt, and the template has no
# `Bash(git push:*)` ask behind gate 7 since CAR-22. Through the real dispatcher, in a checkout on `main`, it must ask:
# gate 7 reads a quoted program word as one the shell builds (R_NONLIT) and asks for it whatever the branch.
_SPLIT_GIT_PUSHES = ["gi''t push origin HEAD", "g\\it push origin HEAD", '"gi"t push origin HEAD']


@pytest.fixture(scope="module")
def onmain_checkout(tmp_path_factory):
    d = str(tmp_path_factory.mktemp("onmain") / "repo")
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    who = ["-c", "user.email=a@b", "-c", "user.name=a"]
    for argv in (
        ["init", "-q", "-b", "main", d],
        ["-C", d, *who, "commit", "--allow-empty", "-qm", "i"],
        ["-C", d, "remote", "add", "origin", "https://github.com/o/r.git"],
    ):
        subprocess.run(["git", *argv], check=True, capture_output=True, env=env)
    return os.path.realpath(d)


@pytest.mark.parametrize("command", _SPLIT_GIT_PUSHES)
def test_the_real_hook_entry_asks_on_a_split_git_push_into_main(
    command, real_entry, onmain_checkout
):
    out = _through_entry(real_entry, command, cwd=onmain_checkout).strip()
    lines = out.splitlines()
    assert len(lines) == 1, (command, out)
    hso = json.loads(lines[0])["hookSpecificOutput"]
    assert hso["permissionDecision"] == "ask", (command, out)
    assert hso["permissionDecisionReason"] == oag.message_for(oag.PT_PREFIX + oag.R_NONLIT), (command, out)
