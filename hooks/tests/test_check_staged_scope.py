"""Hermetic tests for hooks/check_staged_scope.py.

check_staged_scope is a PreToolUse:Bash guard that inspects the ACTUAL git index
before a `git commit` and blocks commits that would sweep files outside the
change's declared scope. git_guard.sh (the ported source) blocks the bulk
STAGERS by reading the command string; those vectors are reproduced here against
this module's command-inspection helpers (is_git_commit / commit_message /
pathspec / scope), then the pure decide() and the index-reading main() are
exercised to >=90% line coverage.

All tests run against the `sandbox` fixture ($HOME + _lib path constants pointed
into a tmp dir) so the real ~/.claude is never touched; the only git ever run is
in throwaway repos created by the `git_repo` fixture (offline, no network).
"""

from __future__ import annotations

import io
import json
import os
import subprocess

import check_staged_scope as css
import pytest

# ===========================================================================
# is_git_commit — reuses _lib.git_segments; reproduce git_guard's tokenizer
# handling of compound/pipe/subshell forms, but keyed on the `commit` verb.
# ===========================================================================


@pytest.mark.parametrize(
    "command,expected",
    [
        ("git commit -m 'x'", True),
        ('git commit -m "a message"', True),
        ("git commit -am 'x'", True),  # -am still a commit (git_guard blocks -a)
        ("git commit --message=x", True),
        ("git -C /repo commit -m x", True),  # global -C stripped
        ("GIT_DIR=x git commit -m x", True),  # leading env stripped
        ("git status && git commit -m x", True),  # compound: commit segment
        ("echo hi | git commit -m x", True),  # pipe boundary
        ("2>&1 git commit -m x", True),  # a redirect's `&` is not a background operator (#nnnn part a, round 8)
        (">&2 git commit -m x", True),
        ("<&3 git commit -m x", True),
        ("git 2>&1 commit -m x", True),  # a redirection between `git` and the subcommand is not the subcommand
        ("git -c a=b >&2 commit -m x", True),
        ("git commit --dry-run", False),  # dry-run writes nothing
        ("git commit -m x --dry-run", False),
        ("git status", False),
        ("git add file.py", False),
        ("git push origin HEAD", False),
        ("ls -la", False),
        ("gitfoo commit -m x", False),  # argv0 basename not git
        ("echo git commit is words", False),  # 'commit' not a git subcommand here
        ("", False),
    ],
)
def test_is_git_commit(command, expected):
    assert css.is_git_commit(command) is expected


def test_is_git_commit_bare_git_no_subcommand():
    assert css.is_git_commit("git") is False
    assert css.is_git_commit("git -C /x") is False


def test_untokenizable_real_commit_stays_conservatively_unguarded_by_this_gate():
    # #nnnn item 3b mandatory blast-radius test: an untokenizable segment
    # that IS a genuine (word-boundary) git invocation must keep yielding an
    # EMPTY writing_commit_segments()/is_git_commit()==False here, exactly as
    # before the word-boundary fix -- pretooluse_bash.py's own docs (the
    # "untokenizable sentinel -> writing_commit_segments == []" chain) rely
    # on this gate NOT silently starting to guard an unparseable commit; the
    # command is caught upstream by gate 1 (block_branch_ops) instead, which
    # is what keeps this conservative fall-through safe. The word-boundary
    # change must not turn the sentinel segment into something this gate's
    # own `seg[1] == "commit"` check would ever match.
    command = "git commit -m 'unterminated"
    assert css.writing_commit_segments(command) == []
    assert css.is_git_commit(command) is False


def test_untokenizable_git_substring_only_segment_also_stays_unguarded():
    # The companion case: an untokenizable segment whose ONLY "git"-like text
    # is a substring inside a longer word ("legitimate") is now dropped
    # entirely by _lib.git_segments (no sentinel at all, post-fix) rather
    # than becoming a false-positive sentinel -- either way this gate's own
    # consumers must see no commit segment.
    command = "echo 'legitimate value"
    assert css.writing_commit_segments(command) == []
    assert css.is_git_commit(command) is False


# ===========================================================================
# commit_message — extract the -m / --message value.
# ===========================================================================


@pytest.mark.parametrize(
    "command,expected",
    [
        ("git commit -m 'hello world'", "hello world"),
        ('git commit -m "feat(voice): x"', "feat(voice): x"),
        ("git commit --message 'the msg'", "the msg"),
        ("git commit --message=inline", "inline"),
        ("git commit -m", ""),  # -m with no value
        ("git commit --amend --no-edit", ""),  # no message flag
        ("git commit", ""),
        ("git status", ""),  # not a commit
    ],
)
def test_commit_message(command, expected):
    assert css.commit_message(command) == expected


# ===========================================================================
# commit_pathspec — explicit `git commit -- <paths>`.
# ===========================================================================


def test_commit_pathspec_extracts_paths_after_dashdash():
    assert css.commit_pathspec("git commit -m x -- a.py b.py") == ["a.py", "b.py"]


@pytest.mark.parametrize(
    "command",
    ["2>&1 git commit -m x -- a.py b.py", ">&2 git commit -m x -- a.py b.py", "git 2>&1 commit -m x -- a.py b.py"],
)
def test_commit_pathspec_reads_through_a_redirect_ampersand(command):
    assert css.commit_pathspec(command) == ["a.py", "b.py"]


def test_commit_pathspec_none_when_no_dashdash():
    assert css.commit_pathspec("git commit -m x") == []


def test_commit_pathspec_empty_after_dashdash():
    assert css.commit_pathspec("git commit -m x --") == []


def test_commit_pathspec_not_a_commit():
    assert css.commit_pathspec("git status") == []


# ===========================================================================
# scope_from_message — conventional-commit scope token.
# ===========================================================================


@pytest.mark.parametrize(
    "message,expected",
    [
        ("feat(voice): route to opus", "voice"),
        ("fix(estimate-status): stamp", "estimate-status"),
        ("refactor(api/routes): tidy", "api/routes"),  # slashed scope kept whole
        ("feat!(voice): breaking", None),  # '!' before paren is not conventional
        ("feat(voice)!: breaking", "voice"),  # '!' after paren is allowed
        ("fix: no scope here", None),
        ("chore: bump", None),
        ("just a free-form subject", None),
        ("feat(): empty scope", None),
        ("", None),
        ("docs(readme): update", "readme"),
    ],
)
def test_scope_from_message(message, expected):
    assert css.scope_from_message(message) == expected


# ===========================================================================
# path helpers — top_dir, _normalize, _scope_matches.
# ===========================================================================


@pytest.mark.parametrize(
    "path,expected",
    [
        ("modules/voice/x.py", "modules"),
        ("./modules/voice/x.py", "modules"),  # leading ./ stripped
        ("README.md", ""),  # root file -> no top dir
        ("a/b/c", "a"),
        ("  spaced/path  ", "spaced"),
    ],
)
def test_top_dir(path, expected):
    assert css.top_dir(path) == expected


def test_normalize_strips_repeated_dot_slash():
    assert css._normalize("././modules/x.py") == "modules/x.py"
    assert css._normalize("  ./a.py ") == "a.py"


@pytest.mark.parametrize(
    "path,scope,expected",
    [
        ("modules/voice/x.py", "voice", True),  # segment match
        ("modules/estimate/x.py", "voice", False),
        ("voice/x.py", "voice", True),  # top-dir match
        ("modules/api/routes/x.py", "api/routes", True),  # slashed aligned run
        ("modules/api/other/x.py", "api/routes", False),  # not aligned
        ("modules/voice/x.py", "modules", True),  # scope is a real top segment
        ("README.md", "voice", False),  # root file never in a dir scope
    ],
)
def test_scope_matches(path, scope, expected):
    assert css._scope_matches(path, scope) is expected


# ===========================================================================
# decide() — the PURE decision function. Exhaustive over every branch.
# ===========================================================================


def test_decide_empty_index_allows():
    d = css.decide([])
    assert d.action == "ALLOW"
    assert d.reason == "empty-index"


def test_decide_all_whitespace_paths_treated_empty():
    d = css.decide(["   ", "", "\t"])
    assert d.action == "ALLOW"
    assert d.reason == "empty-index"


def test_decide_has_no_pathspec_concept_it_only_ever_judges_a_path_set():
    # decide() itself has no "pathspec" kwarg / blanket-allow branch any more —
    # a pathspec set is judged by the SAME rules as a staged index (see
    # _decide_with_pathspec). Passing a stray kwarg is a TypeError, not a
    # silent allow — regression guard for the removed "explicit-pathspec"
    # blanket-allow branch.
    import pytest as _pytest

    with _pytest.raises(TypeError):
        css.decide(["a.py"], scope="voice", pathspec=["a.py"])


def test_decide_in_scope_allows():
    d = css.decide(
        ["modules/voice/a.py", "modules/voice/b.py"],
        scope="voice",
    )
    assert d.action == "ALLOW"
    assert d.reason == "in-scope"
    assert d.detail["count"] == 2


def test_decide_out_of_scope_blocks():
    d = css.decide(
        ["modules/voice/a.py", "modules/billing/b.py"],
        scope="voice",
    )
    assert d.action == "BLOCK"
    assert d.reason == "out-of-scope"
    assert d.detail["out_of_scope"] == ["modules/billing/b.py"]
    assert d.detail["scope"] == "voice"


def test_decide_out_of_scope_sorts_offenders():
    d = css.decide(
        ["modules/voice/a.py", "z/z.py", "a/a.py"],
        scope="voice",
    )
    assert d.action == "BLOCK"
    assert d.detail["out_of_scope"] == ["a/a.py", "z/z.py"]


def test_decide_no_scope_skips_scope_check_but_still_sweeps():
    # Unscoped commit: scope check skipped; a small focused set is ALLOWED.
    d = css.decide(["modules/voice/a.py", "modules/voice/b.py"], scope=None)
    assert d.action == "ALLOW"
    assert d.reason == "in-scope"


def test_decide_too_many_files_blocks():
    paths = [f"modules/voice/f{i}.py" for i in range(31)]  # > default 30
    d = css.decide(paths, scope="voice")
    assert d.action == "BLOCK"
    assert d.reason == "too-many-files"
    assert d.detail["count"] == 31
    assert d.detail["max_files"] == css.DEFAULT_MAX_FILES


def test_decide_exactly_max_files_allows():
    paths = [f"modules/voice/f{i}.py" for i in range(css.DEFAULT_MAX_FILES)]
    d = css.decide(paths, scope="voice")
    assert d.action == "ALLOW"  # boundary: == max is fine, only > blocks


def test_decide_custom_max_files():
    d = css.decide(
        ["modules/voice/a.py", "modules/voice/b.py", "modules/voice/c.py"],
        scope="voice",
        max_files=2,
    )
    assert d.action == "BLOCK"
    assert d.reason == "too-many-files"


def test_decide_too_many_top_dirs_blocks():
    # 5 distinct top-level dirs > default 4, no scope so scope-check is skipped.
    paths = [f"dir{i}/f.py" for i in range(5)]
    d = css.decide(paths, scope=None)
    assert d.action == "BLOCK"
    assert d.reason == "too-many-top-dirs"
    assert d.detail["max_top_dirs"] == css.DEFAULT_MAX_TOP_DIRS
    assert len(d.detail["top_dirs"]) == 5


def test_decide_root_files_count_as_root_bucket():
    # Loose root files plus a few dirs: root bucket + 4 dirs = 5 buckets > 4.
    paths = ["README.md", "LICENSE", "a/x.py", "b/x.py", "c/x.py", "d/x.py"]
    d = css.decide(paths, scope=None)
    assert d.action == "BLOCK"
    assert d.reason == "too-many-top-dirs"
    assert "<root>" in d.detail["top_dirs"]


def test_decide_exactly_max_top_dirs_allows():
    paths = [f"dir{i}/f.py" for i in range(css.DEFAULT_MAX_TOP_DIRS)]
    d = css.decide(paths, scope=None)
    assert d.action == "ALLOW"


def test_decide_custom_max_top_dirs():
    paths = ["a/x.py", "b/x.py", "c/x.py"]
    d = css.decide(paths, scope=None, max_top_dirs=2)
    assert d.action == "BLOCK"
    assert d.reason == "too-many-top-dirs"


def test_decide_scope_check_precedes_sweep():
    # Out-of-scope beats too-many-files when both would fire (order matters).
    paths = ["modules/billing/b.py"] + [f"modules/voice/f{i}.py" for i in range(40)]
    d = css.decide(paths, scope="voice")
    assert d.reason == "out-of-scope"  # not too-many-files


def test_decide_leading_dotslash_normalized_in_scope():
    d = css.decide(["./modules/voice/a.py"], scope="voice")
    assert d.action == "ALLOW"


def test_decision_equality_and_repr():
    a = css.Decision("ALLOW", "x", {"k": 1})
    b = css.Decision("ALLOW", "x", {"k": 1})
    c = css.Decision("BLOCK", "x", {"k": 1})
    assert a == b
    assert a != c
    assert a != "not-a-decision"
    assert "ALLOW" in repr(a)


# ===========================================================================
# read_staged_paths — the impure index reader, against THROWAWAY repos only.
# ===========================================================================


def _git(repo, *args):
    env = dict(os.environ)
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    env["GIT_TERMINAL_PROMPT"] = "0"
    env.setdefault("GIT_AUTHOR_NAME", "t")
    env.setdefault("GIT_AUTHOR_EMAIL", "t@t")
    env.setdefault("GIT_COMMITTER_NAME", "t")
    env.setdefault("GIT_COMMITTER_EMAIL", "t@t")
    return subprocess.run(
        ["git", *args],
        cwd=str(repo),
        capture_output=True,
        timeout=15,
        env=env,
    )


def _has_git():
    try:
        subprocess.run(["git", "--version"], capture_output=True, timeout=10)
        return True
    except Exception:  # pragma: no cover - git present in CI/dev
        return False


requires_git = pytest.mark.skipif(not _has_git(), reason="git not available")


@requires_git
def test_read_staged_paths_empty_index(git_repo):
    assert css.read_staged_paths(str(git_repo)) == []


@requires_git
def test_read_staged_paths_reports_staged_files(git_repo):
    (git_repo / "a.py").write_text("x\n")
    sub = git_repo / "modules" / "voice"
    sub.mkdir(parents=True)
    (sub / "b.py").write_text("y\n")
    _git(git_repo, "add", "a.py", "modules/voice/b.py")
    staged = set(css.read_staged_paths(str(git_repo)))
    assert staged == {"a.py", "modules/voice/b.py"}


@requires_git
def test_read_staged_paths_handles_spaces_in_names(git_repo):
    (git_repo / "with space.py").write_text("x\n")
    _git(git_repo, "add", "with space.py")
    assert css.read_staged_paths(str(git_repo)) == ["with space.py"]


@requires_git
def test_read_staged_paths_only_staged_not_working_tree(git_repo):
    (git_repo / "staged.py").write_text("x\n")
    (git_repo / "unstaged.py").write_text("y\n")
    _git(git_repo, "add", "staged.py")
    assert css.read_staged_paths(str(git_repo)) == ["staged.py"]


def test_read_staged_paths_non_repo_returns_empty(tmp_path):
    # A dir that is not a git repo -> git errors -> [] (degrade open).
    d = tmp_path / "not_a_repo"
    d.mkdir()
    assert css.read_staged_paths(str(d)) == []


def test_read_staged_paths_git_raises_returns_empty(monkeypatch, tmp_path):
    def boom(*a, **k):
        raise OSError("no git")

    monkeypatch.setattr(subprocess, "run", boom)
    assert css.read_staged_paths(str(tmp_path)) == []


def test_read_staged_paths_nonzero_returncode_returns_empty(monkeypatch, tmp_path):
    class Fake:
        returncode = 128
        stdout = b"garbage"

    monkeypatch.setattr(subprocess, "run", lambda *a, **k: Fake())
    assert css.read_staged_paths(str(tmp_path)) == []


def test_read_staged_paths_empty_cwd_passes_none(monkeypatch):
    seen = {}

    class Fake:
        returncode = 0
        stdout = b""

    def fake_run(cmd, **kwargs):
        seen["cwd"] = kwargs.get("cwd")
        return Fake()

    monkeypatch.setattr(subprocess, "run", fake_run)
    css.read_staged_paths("")
    assert seen["cwd"] is None  # empty string coerced to None


# ===========================================================================
# main() — the THIN driver. Feed a payload on stdin, assert emit/log/exit.
#
# Uses CSA_STAGED_SCOPE_DRYRUN=print for decision assertions, and the enforce
# path (capsys) for the canonical-deny emission. All hermetic via `sandbox`.
# ===========================================================================


def _feed(monkeypatch, tool_name="Bash", command="git commit -m x", cwd=None, **extra):
    ev = {"tool_name": tool_name}
    if command is not None:
        ev["tool_input"] = {"command": command}
    if cwd is not None:
        ev["cwd"] = cwd
    ev.update(extra)
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(ev)))


def _stage(monkeypatch, paths):
    """Stub read_staged_paths so main() sees a fixed index (keeps main hermetic)."""
    monkeypatch.setattr(css, "read_staged_paths", lambda cwd: list(paths))


def test_main_disabled_is_noop_allow(sandbox, clean_env, monkeypatch, capsys):
    clean_env.setenv("CSA_DISABLE_HOOKS", "1")
    clean_env.setenv("CSA_STAGED_SCOPE_DRYRUN", "print")
    _feed(monkeypatch, command="git commit -m 'feat(voice): x'")
    _stage(monkeypatch, ["modules/billing/b.py"])  # would-block, but disabled
    rc = css.main()
    assert rc == 0
    # dryrun prints ALLOW even though the index is out of scope, because disabled.
    assert capsys.readouterr().out.strip() == "ALLOW"


def test_main_disabled_writes_no_log(sandbox, clean_env, monkeypatch):
    clean_env.setenv("CSA_DISABLE_HOOKS", "1")
    _feed(monkeypatch, command="git commit -m 'feat(voice): x'")
    _stage(monkeypatch, ["modules/billing/b.py"])
    css.main()
    assert not sandbox.log_file.exists()


def test_main_non_bash_tool_allows(sandbox, clean_env, monkeypatch, capsys):
    clean_env.setenv("CSA_STAGED_SCOPE_DRYRUN", "print")
    _feed(monkeypatch, tool_name="Read", command="git commit -m x")
    _stage(monkeypatch, ["modules/billing/b.py"])
    css.main()
    assert capsys.readouterr().out.strip() == "ALLOW"


def test_main_non_commit_command_allows(sandbox, clean_env, monkeypatch, capsys):
    clean_env.setenv("CSA_STAGED_SCOPE_DRYRUN", "print")
    _feed(monkeypatch, command="git status")
    _stage(monkeypatch, [f"d{i}/x.py" for i in range(10)])  # would sweep if checked
    css.main()
    assert capsys.readouterr().out.strip() == "ALLOW"


# The next several tests exercise the underlying scope/sweep decide() logic
# against the STAGED INDEX in isolation from the mandatory-pathspec feature —
# none of these commands carry a `-- <pathspec>`, so each sets
# CSA_NO_REQUIRE_PATHSPEC=1 (the documented operator rollback lever) to reach
# the pre-existing staged-index path deliberately, rather than tripping the
# (correct, but off-topic for these tests) missing-pathspec block first.
# Mandatory-pathspec itself has its own dedicated section further down.


def test_main_dryrun_block_out_of_scope(sandbox, clean_env, monkeypatch, capsys):
    clean_env.setenv("CSA_STAGED_SCOPE_DRYRUN", "print")
    clean_env.setenv("CSA_NO_REQUIRE_PATHSPEC", "1")
    _feed(monkeypatch, command="git commit -m 'feat(voice): route'")
    _stage(monkeypatch, ["modules/voice/a.py", "modules/billing/b.py"])
    css.main()
    assert capsys.readouterr().out.strip() == "BLOCK"


def test_main_dryrun_allow_in_scope(sandbox, clean_env, monkeypatch, capsys):
    clean_env.setenv("CSA_STAGED_SCOPE_DRYRUN", "print")
    clean_env.setenv("CSA_NO_REQUIRE_PATHSPEC", "1")
    _feed(monkeypatch, command="git commit -m 'feat(voice): route'")
    _stage(monkeypatch, ["modules/voice/a.py", "modules/voice/b.py"])
    css.main()
    assert capsys.readouterr().out.strip() == "ALLOW"


def test_main_dryrun_block_sweep_no_scope(sandbox, clean_env, monkeypatch, capsys):
    clean_env.setenv("CSA_STAGED_SCOPE_DRYRUN", "print")
    clean_env.setenv("CSA_NO_REQUIRE_PATHSPEC", "1")
    _feed(monkeypatch, command="git commit -m 'wip'")  # free-form, no scope
    _stage(monkeypatch, [f"dir{i}/f.py" for i in range(6)])
    css.main()
    assert capsys.readouterr().out.strip() == "BLOCK"


def test_main_env_scope_override(sandbox, clean_env, monkeypatch, capsys):
    # CSA_COMMIT_SCOPE overrides the (absent) message scope.
    clean_env.setenv("CSA_STAGED_SCOPE_DRYRUN", "print")
    clean_env.setenv("CSA_NO_REQUIRE_PATHSPEC", "1")
    clean_env.setenv("CSA_COMMIT_SCOPE", "voice")
    _feed(monkeypatch, command="git commit -m 'wip no conventional prefix'")
    _stage(monkeypatch, ["modules/billing/b.py"])
    css.main()
    assert capsys.readouterr().out.strip() == "BLOCK"


def test_main_explicit_pathspec_allows(sandbox, clean_env, monkeypatch, capsys):
    clean_env.setenv("CSA_STAGED_SCOPE_DRYRUN", "print")
    _feed(monkeypatch, command="git commit -m 'feat(voice): x' -- modules/voice/a.py")
    _stage(monkeypatch, ["modules/voice/a.py", "modules/billing/b.py"])
    css.main()
    assert capsys.readouterr().out.strip() == "ALLOW"


def test_main_logonly_default_blocks_silently_but_logs(sandbox, clean_env, monkeypatch, capsys):
    # No enforce, no dryrun: a BLOCK logs would-block and emits NOTHING (allow).
    clean_env.setenv("CSA_NO_REQUIRE_PATHSPEC", "1")
    _feed(monkeypatch, command="git commit -m 'feat(voice): route'")
    _stage(monkeypatch, ["modules/voice/a.py", "modules/billing/b.py"])
    rc = css.main()
    assert rc == 0
    assert capsys.readouterr().out == ""  # silent in log-only mode
    rec = json.loads(sandbox.log_file.read_text().strip().splitlines()[-1])
    assert rec["hook"] == "check_staged_scope"
    assert rec["decision"] == "would-block"
    assert rec["reason"] == "out-of-scope"
    assert rec["out_of_scope"] == ["modules/billing/b.py"]
    assert rec["enforce"] is False


def test_main_enforce_emits_canonical_deny(sandbox, clean_env, monkeypatch, capsys):
    clean_env.setenv("CSA_ENFORCE", "1")
    clean_env.setenv("CSA_NO_REQUIRE_PATHSPEC", "1")
    _feed(monkeypatch, command="git commit -m 'feat(voice): route'")
    _stage(monkeypatch, ["modules/voice/a.py", "modules/billing/b.py"])
    rc = css.main()
    assert rc == 0
    obj = json.loads(capsys.readouterr().out)
    assert obj["hookSpecificOutput"]["hookEventName"] == "PreToolUse"
    assert obj["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert "check_staged_scope" in obj["systemMessage"]
    # and it also logged
    rec = json.loads(sandbox.log_file.read_text().strip().splitlines()[-1])
    assert rec["decision"] == "would-block"
    assert rec["reason"] == "out-of-scope"
    assert rec["enforce"] is True


def test_main_enforce_does_not_deny_in_scope(sandbox, clean_env, monkeypatch, capsys):
    clean_env.setenv("CSA_ENFORCE", "1")
    clean_env.setenv("CSA_NO_REQUIRE_PATHSPEC", "1")
    _feed(monkeypatch, command="git commit -m 'feat(voice): route'")
    _stage(monkeypatch, ["modules/voice/a.py", "modules/voice/b.py"])
    rc = css.main()
    assert rc == 0
    assert "permissionDecision" not in capsys.readouterr().out
    assert not sandbox.log_file.exists()  # no would-block logged for an ALLOW


def test_main_allow_writes_no_log(sandbox, clean_env, monkeypatch):
    clean_env.setenv("CSA_NO_REQUIRE_PATHSPEC", "1")
    _feed(monkeypatch, command="git commit -m 'feat(voice): route'")
    _stage(monkeypatch, ["modules/voice/a.py"])
    css.main()
    assert not sandbox.log_file.exists()


def test_main_degrades_open_on_unexpected_error(sandbox, clean_env, monkeypatch, capsys):
    # If read_event blows up, main must NOT propagate — it allows (exit 0).
    clean_env.setenv("CSA_STAGED_SCOPE_DRYRUN", "print")
    _feed(monkeypatch, command="git commit -m x")

    def boom():
        raise RuntimeError("kaboom")

    monkeypatch.setattr(css._lib, "read_event", boom)
    rc = css.main()
    assert rc == 0
    assert capsys.readouterr().out.strip() == "ALLOW"  # dryrun still reports ALLOW


def test_main_missing_pathspec_default_blocks(sandbox, clean_env, monkeypatch, capsys):
    """The core of this feature: a pathspec-less commit is BLOCKED by
    default, no operator override needed."""
    clean_env.setenv("CSA_STAGED_SCOPE_DRYRUN", "print")
    _feed(monkeypatch, command="git commit -m 'feat(voice): route'")
    _stage(monkeypatch, ["modules/voice/a.py"])
    css.main()
    assert capsys.readouterr().out.strip() == "BLOCK"


def test_main_missing_pathspec_deny_message_is_reason_aware(sandbox, clean_env, monkeypatch, capsys):
    clean_env.setenv("CSA_ENFORCE", "1")
    _feed(monkeypatch, command="git commit -m 'feat(voice): route'")
    _stage(monkeypatch, ["modules/voice/a.py"])
    css.main()
    obj = json.loads(capsys.readouterr().out)
    assert obj["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert "missing-pathspec" in obj["systemMessage"]
    assert 'git commit -m "..." -- <path>' in obj["systemMessage"]
    rec = json.loads(sandbox.log_file.read_text().strip().splitlines()[-1])
    assert rec["reason"] == "missing-pathspec"


def test_main_reads_real_stdin_no_git(sandbox, clean_env, monkeypatch, capsys):
    # Full path with the REAL read_staged_paths against a non-repo cwd -> []
    # -> empty-index -> ALLOW (exercises the un-stubbed reader through main()).
    # No pathspec on the command, so the pathspec-mandatory feature is
    # deliberately relaxed here too — this test is about the staged-path
    # reader, not about mandatory-pathspec.
    clean_env.setenv("CSA_STAGED_SCOPE_DRYRUN", "print")
    clean_env.setenv("CSA_NO_REQUIRE_PATHSPEC", "1")
    d = sandbox.home / "not_a_repo"
    d.mkdir()
    _feed(monkeypatch, command="git commit -m 'feat(voice): x'", cwd=str(d))
    css.main()
    assert capsys.readouterr().out.strip() == "ALLOW"


# ===========================================================================
# writing_commit_segments — per-segment view of a (possibly compound) command.
# ===========================================================================


def test_writing_commit_segments_single_commit_with_pathspec():
    segs = css.writing_commit_segments("git commit -m 'feat(voice): x' -- a.py b.py")
    assert len(segs) == 1
    assert segs[0]["pathspec"] == ["a.py", "b.py"]
    assert segs[0]["message"] == "feat(voice): x"
    assert segs[0]["amend"] is False
    assert segs[0]["allow_empty"] is False


def test_writing_commit_segments_amend_and_allow_empty_flags():
    segs = css.writing_commit_segments("git commit --amend --allow-empty -m x")
    assert segs[0]["amend"] is True
    assert segs[0]["allow_empty"] is True


def test_writing_commit_segments_dry_run_excluded():
    assert css.writing_commit_segments("git commit --dry-run -m x") == []


def test_writing_commit_segments_no_verify_short_flag_is_not_dry_run():
    # -n is git commit's --no-verify short flag, NOT dry-run: the segment
    # still writes and must still be guarded.
    segs = css.writing_commit_segments("git commit -n -m x -- a.py")
    assert len(segs) == 1
    assert segs[0]["pathspec"] == ["a.py"]


def test_writing_commit_segments_multiple_writing_segments_all_returned():
    segs = css.writing_commit_segments("git commit -m a -- x.py && git commit -m b -- y.py")
    assert len(segs) == 2
    assert segs[0]["pathspec"] == ["x.py"]
    assert segs[1]["pathspec"] == ["y.py"]


def test_writing_commit_segments_leading_dry_run_does_not_suppress_later_real_segment():
    segs = css.writing_commit_segments("git commit --dry-run && git commit -m x -- a.py")
    assert len(segs) == 1
    assert segs[0]["pathspec"] == ["a.py"]


def test_is_git_commit_true_for_any_writing_segment_in_compound():
    assert css.is_git_commit("git commit --dry-run && git commit -m x -- a.py") is True
    assert css.is_git_commit("git commit --dry-run") is False


# ===========================================================================
# is_bulk_pathspec — reject "commit everything" spelled as a pathspec.
# ===========================================================================


@pytest.mark.parametrize("token", [".", "./", "..", ":/", ":/.", "*"])
def test_is_bulk_pathspec_literal_tokens(token):
    assert css.is_bulk_pathspec([token]) is True


def test_is_bulk_pathspec_real_path_not_bulk():
    assert css.is_bulk_pathspec(["modules/voice/a.py"]) is False


def test_is_bulk_pathspec_mixed_set_any_bulk_entry_trips_it():
    assert css.is_bulk_pathspec(["modules/voice/a.py", "."]) is True


def test_is_bulk_pathspec_absolute_repo_root_is_bulk(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    assert css.is_bulk_pathspec([str(repo)], repo_root=str(repo)) is True


def test_is_bulk_pathspec_absolute_non_root_path_not_bulk(tmp_path):
    repo = tmp_path / "repo"
    (repo / "sub").mkdir(parents=True)
    assert css.is_bulk_pathspec([str(repo / "sub" / "a.py")], repo_root=str(repo)) is False


def test_is_bulk_pathspec_no_repo_root_skips_absolute_check_not_a_false_positive():
    # Without a repo_root to compare against, an absolute path is never
    # flagged bulk on that ground alone (only the literal-token check runs).
    assert css.is_bulk_pathspec(["/some/absolute/path.py"]) is False


# ===========================================================================
# merge_in_progress — the mid-merge/cherry-pick/revert/rebase exemption.
# ===========================================================================


def test_merge_in_progress_true_when_any_git_path_exists(monkeypatch):
    monkeypatch.setattr(
        css, "_git_path_exists", lambda cwd, p: p == "MERGE_HEAD"
    )
    assert css.merge_in_progress("/x") is True


def test_merge_in_progress_false_when_none_exist(monkeypatch):
    monkeypatch.setattr(css, "_git_path_exists", lambda cwd, p: False)
    assert css.merge_in_progress("/x") is False


@requires_git
def test_merge_in_progress_real_repo_clean_checkout_is_false(git_repo):
    assert css.merge_in_progress(str(git_repo)) is False


# ===========================================================================
# _decide_missing_pathspec — the exemption ladder for a pathspec-less segment.
# ===========================================================================


def test_decide_missing_pathspec_no_exemption_blocks():
    d = css._decide_missing_pathspec(
        {"allow_empty": False}, ["modules/voice/a.py"], scope=None, mid_merge=False, require_pathspec=True
    )
    assert d.action == "BLOCK"
    assert d.reason == "missing-pathspec"


def test_decide_missing_pathspec_mid_merge_exempts_and_falls_through():
    d = css._decide_missing_pathspec(
        {"allow_empty": False}, ["modules/voice/a.py"], scope="voice", mid_merge=True, require_pathspec=True
    )
    assert d.action == "ALLOW"
    assert d.detail["pathspec_exempt"] == "merge-in-progress"


def test_decide_missing_pathspec_allow_empty_exempts():
    d = css._decide_missing_pathspec(
        {"allow_empty": True}, [], scope=None, mid_merge=False, require_pathspec=True
    )
    assert d.action == "ALLOW"
    assert d.detail["pathspec_exempt"] == "allow-empty"


def test_decide_missing_pathspec_env_override_exempts():
    d = css._decide_missing_pathspec(
        {"allow_empty": False},
        ["modules/voice/a.py"],
        scope="voice",
        mid_merge=False,
        require_pathspec=False,
    )
    assert d.action == "ALLOW"
    assert d.detail["pathspec_exempt"] == "no-require-pathspec-env"


def test_decide_missing_pathspec_exemption_still_enforces_scope_sweep():
    # An exemption lifts ONLY the missing-pathspec block, never the
    # underlying scope/sweep check on the (now-exempted) staged index.
    d = css._decide_missing_pathspec(
        {"allow_empty": True},
        ["modules/voice/a.py", "modules/billing/b.py"],
        scope="voice",
        mid_merge=False,
        require_pathspec=True,
    )
    assert d.action == "BLOCK"
    assert d.reason == "out-of-scope"


# ===========================================================================
# _decide_with_pathspec — a real pathspec is judged, not blanket-allowed.
# ===========================================================================


def test_decide_with_pathspec_bulk_blocks():
    d = css._decide_with_pathspec([".", "a.py"], scope=None, repo_root=None)
    assert d.action == "BLOCK"
    assert d.reason == "bulk-pathspec"


def test_decide_with_pathspec_in_scope_allows():
    d = css._decide_with_pathspec(["modules/voice/a.py"], scope="voice", repo_root=None)
    assert d.action == "ALLOW"


def test_decide_with_pathspec_cross_directory_allowed_no_scope_check():
    # A named pathspec has ALREADY done its own scoping — the conventional-
    # commit message scope is a topic label, not a literal directory
    # requirement, so a pathspec spanning multiple directories (e.g. code +
    # docs, paired in the same commit per CLAUDE.md §5) is NOT blocked just
    # because "voice" isn't a literal path segment of every entry.
    d = css._decide_with_pathspec(
        ["modules/voice/a.py", "wildly/unrelated/y.py"], scope="voice", repo_root=None
    )
    assert d.action == "ALLOW"


def test_decide_with_pathspec_scope_param_is_ignored():
    # The `scope` kwarg is accepted for signature symmetry but must have NO
    # effect on the decision for an explicit pathspec — regression guard for
    # the bug this fix closes (scope check must never run on a named pathspec).
    with_scope = css._decide_with_pathspec(["modules/voice/a.py", "docs/x.md"], scope="voice", repo_root=None)
    without_scope = css._decide_with_pathspec(["modules/voice/a.py", "docs/x.md"], scope=None, repo_root=None)
    assert with_scope.action == without_scope.action == "ALLOW"


def test_decide_with_pathspec_real_review_regression_case():
    # The exact failing case from the Opus code-review replay: a conventional-
    # commit scope word ("ai_agent") that is a topic label, not a literal
    # directory prefix, paired with a docs file in a completely different top-
    # level directory in the SAME commit — must be ALLOWED.
    d = css._decide_with_pathspec(
        ["modules/ai_agent/core/agent.py", "_Config_Project/docs/TESTING_AND_HARNESSES.md"],
        scope="ai_agent",
        repo_root=None,
    )
    assert d.action == "ALLOW"


def test_decide_with_pathspec_too_many_files_blocks():
    pathspec = [f"modules/voice/f{i}.py" for i in range(31)]
    d = css._decide_with_pathspec(pathspec, scope="voice", repo_root=None)
    assert d.action == "BLOCK"
    assert d.reason == "too-many-files"


def test_decide_with_pathspec_too_many_top_dirs_still_blocks():
    # Sweep protection (breadth across unrelated top-level dirs) still fully
    # applies to a named pathspec — only the scope check was removed.
    pathspec = [f"dir{i}/f.py" for i in range(css.DEFAULT_MAX_TOP_DIRS + 1)]
    d = css._decide_with_pathspec(pathspec, scope=None, repo_root=None)
    assert d.action == "BLOCK"
    assert d.reason == "too-many-top-dirs"


def test_decide_with_pathspec_empty_pathspec_allows():
    d = css._decide_with_pathspec([], scope="voice", repo_root=None)
    assert d.action == "ALLOW"
    assert d.reason == "empty-index"


# ===========================================================================
# decision_for_event — the full per-segment, first-violation-wins pipeline.
# ===========================================================================


def _ev(command, cwd="/x"):
    return {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": cwd}


def test_decision_for_event_no_writing_segment_allows():
    d = css.decision_for_event(_ev("git status"), [])
    assert d.action == "ALLOW"
    assert d.reason == "no-writing-commit-segment"


def test_decision_for_event_good_pathspec_allows():
    d = css.decision_for_event(_ev("git commit -m 'feat(voice): x' -- modules/voice/a.py"), [])
    assert d.action == "ALLOW"


def test_decision_for_event_cross_directory_pathspec_allowed_real_review_case():
    # End-to-end regression for the exact Opus-review-found blocker: pairing
    # code + docs in ONE commit (CLAUDE.md §5-mandated) whose conventional-
    # commit scope word ("ai_agent") is not a literal path segment of the
    # docs file must NOT block.
    d = css.decision_for_event(
        _ev(
            "git commit -m 'fix(ai_agent): x' "
            "-- modules/ai_agent/core/agent.py _Config_Project/docs/TESTING_AND_HARNESSES.md"
        ),
        [],
    )
    assert d.action == "ALLOW"


def test_decision_for_event_bulk_pathspec_blocks():
    d = css.decision_for_event(_ev("git commit -m x -- ."), [])
    assert d.action == "BLOCK"
    assert d.reason == "bulk-pathspec"


def test_decision_for_event_no_pathspec_blocks_by_default():
    d = css.decision_for_event(_ev("git commit -m x"), ["a.py"])
    assert d.action == "BLOCK"
    assert d.reason == "missing-pathspec"


def test_decision_for_event_no_require_pathspec_env_falls_through(monkeypatch):
    monkeypatch.setenv("CSA_NO_REQUIRE_PATHSPEC", "1")
    d = css.decision_for_event(_ev("git commit -m 'feat(voice): x'"), ["modules/voice/a.py"])
    assert d.action == "ALLOW"


def test_decision_for_event_compound_blocks_on_second_segment():
    d = css.decision_for_event(
        _ev("git commit -m a -- modules/voice/x.py && git commit -m b"), ["modules/voice/x.py"]
    )
    assert d.action == "BLOCK"
    assert d.reason == "missing-pathspec"


def test_decision_for_event_dry_run_does_not_suppress_later_segment():
    d = css.decision_for_event(_ev("git commit --dry-run && git commit -m x"), ["a.py"])
    assert d.action == "BLOCK"
    assert d.reason == "missing-pathspec"


def test_decision_for_event_merge_in_progress_exempts_pathspec_less_commit(monkeypatch):
    monkeypatch.setattr(css, "merge_in_progress", lambda cwd: True)
    d = css.decision_for_event(_ev("git commit -m 'merge recovery'"), ["a.py"])
    assert d.action == "ALLOW"
    assert d.detail.get("pathspec_exempt") == "merge-in-progress"


def test_decision_for_event_reads_merge_state_in_the_directory_the_caller_resolved(monkeypatch):
    """#nnnn part a: `where` (the directory the commit really runs in) is what merge_in_progress reads, not the
    event's session cwd; without `where` it still reads the event's cwd."""
    seen = []
    monkeypatch.setattr(css, "merge_in_progress", lambda cwd: seen.append(cwd) or True)
    d = css.decision_for_event(_ev("git commit -m 'merge recovery'", cwd="/session"), ["a.py"], where="/other/repo")
    assert d.action == "ALLOW"
    assert seen == ["/other/repo"]
    seen.clear()
    css.decision_for_event(_ev("git commit -m 'merge recovery'", cwd="/session"), ["a.py"])
    assert seen == ["/session"]


def test_decision_for_event_looks_up_the_lazy_repo_root_in_the_resolved_directory(monkeypatch):
    seen = []
    monkeypatch.setattr(css, "_repo_root", lambda cwd: seen.append(cwd) or "/other/repo")
    d = css.decision_for_event(
        _ev("git commit -m x -- /other/repo", cwd="/session"), [], where="/other/repo"
    )
    assert seen == ["/other/repo"]
    assert d.action == "BLOCK" and d.reason == "bulk-pathspec"


def test_decision_for_event_repo_root_reused_when_passed_in(monkeypatch):
    """When the caller already resolved repo_root, decision_for_event must
    reuse it (never re-shell to git) for the absolute-path bulk-pathspec check."""
    calls = []
    monkeypatch.setattr(css, "_repo_root", lambda cwd: calls.append(cwd) or "/should/not/be/used")
    d = css.decision_for_event(
        _ev("git commit -m x -- /already/resolved"), [], repo_root="/already/resolved"
    )
    assert calls == []  # _repo_root never invoked — the passed-in value was reused
    assert d.action == "BLOCK"
    assert d.reason == "bulk-pathspec"


# ===========================================================================
# Merge-aware scoring — a MERGE in progress scores only the staged paths that
# differ from EVERY parent (merge_scored_paths); real throwaway repos, no mocks
# for the happy paths. Reproduces the base-into-lane sync merge that the gate
# refused as 123 files / 7 dirs although nearly all of it was the base's own.
# ===========================================================================


def _g(repo, *args):
    """Run git in the throwaway repo and fail the test loudly if it fails."""
    proc = _git(repo, *args)
    assert proc.returncode == 0, (args, proc.stdout, proc.stderr)
    return proc.stdout.decode().strip()


def _write(repo, rel, text):
    path = repo / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def _commit_all(repo, msg):
    _g(repo, "add", "-A")
    _g(repo, "commit", "-q", "-m", msg)


_LOCAL_MERGE_MANIFEST = {"lane": {"base_ref": "base", "land_mode": "local_merge"}}


def _merge_fixture(repo, *, n_stray_files=0, manifest=_LOCAL_MERGE_MANIFEST):
    """Initial commit on `lane` with two conflict files (lane/c1.txt, lane/c2.txt),
    `n_stray_files` stray/sNN.txt files and the COMMITTED lane manifest `manifest`
    (a dict, or None for no manifest). Returns the initial commit sha."""
    _g(repo, "branch", "-M", "lane")
    if manifest is not None:
        _write_manifest(repo, manifest)
    _write(repo, "lane/c1.txt", "c1 base\n")
    _write(repo, "lane/c2.txt", "c2 base\n")
    for i in range(n_stray_files):
        _write(repo, f"stray/s{i:02d}.txt", f"s{i} base\n")
    _commit_all(repo, "init")
    return _g(repo, "rev-parse", "HEAD")


def _base_branch(repo, init_sha, name, dirs, per_dir, *, conflict_edit=None):
    """A branch off `init_sha` adding `per_dir` files in each of `dirs`; when
    `conflict_edit` is {"lane/c1.txt": text, ...} it also edits those files."""
    _g(repo, "switch", "-q", "-c", name, init_sha)
    for d in dirs:
        for i in range(per_dir):
            _write(repo, f"{d}/{name}_{i:02d}.txt", f"{name} {d} {i}\n")
    for rel, text in (conflict_edit or {}).items():
        _write(repo, rel, text)
    _commit_all(repo, f"{name} work")
    _g(repo, "switch", "-q", "lane")


def _lane_edits(repo, edits):
    for rel, text in edits.items():
        _write(repo, rel, text)
    _commit_all(repo, "lane work")


def _sync_merge(repo, *, n_stray_files=0, manifest=_LOCAL_MERGE_MANIFEST):
    """Mid-merge state of a base-into-lane sync: the base brings 40 files over
    6 dirs and edits both conflict files; the lane edits them too; the lane's
    resolution of the 2 conflicts is a third content (differs from both parents)."""
    init = _merge_fixture(repo, n_stray_files=n_stray_files, manifest=manifest)
    _base_branch(
        repo,
        init,
        "base",
        [f"d{i}" for i in range(4)],
        7,
        conflict_edit={"lane/c1.txt": "c1 base-side\n", "lane/c2.txt": "c2 base-side\n"},
    )
    # 4 dirs x 7 = 28 files; add 12 more over two more dirs -> 40 files / 6 dirs
    _g(repo, "switch", "-q", "base")
    for d in ("d4", "d5"):
        for i in range(6):
            _write(repo, f"{d}/base_{i:02d}.txt", f"base {d} {i}\n")
    _commit_all(repo, "base more")
    _g(repo, "switch", "-q", "lane")
    _lane_edits(repo, {"lane/c1.txt": "c1 lane-side\n", "lane/c2.txt": "c2 lane-side\n"})
    merged = _git(repo, "merge", "--no-commit", "--no-ff", "base")
    assert merged.returncode != 0  # the two conflicts
    _write(repo, "lane/c1.txt", "c1 resolved\n")
    _write(repo, "lane/c2.txt", "c2 resolved\n")
    _g(repo, "add", "lane/c1.txt", "lane/c2.txt")


def _git_sub(cmd):
    """The git subcommand and its args, with the leading ``git -c k=v ...`` and ``-C dir`` options stripped."""
    args = list(cmd[1:])
    while args and args[0] in ("-c", "-C"):
        del args[:2]
    return args


def _write_manifest(repo, manifest):
    """Write the repo manifest the merge-aware scoring reads `lane.base_ref` / `lane.land_mode` from. Written
    BEFORE a commit it is the committed manifest; written after, it is an uncommitted working-tree edit."""
    import json

    _write(repo, ".claude/oversight/manifest.json", json.dumps(manifest))


def _merge_event(repo):
    return _ev("git commit -m 'merge: sync base into lane'", cwd=str(repo))


def _stage_strays(repo, n):
    for i in range(n):
        _write(repo, f"stray/s{i:02d}.txt", f"s{i} edited\n")
        _g(repo, "add", f"stray/s{i:02d}.txt")


@requires_git
def test_sync_merge_scores_only_paths_differing_from_both_parents_and_allows(git_repo):
    _sync_merge(git_repo)
    staged = css.read_staged_paths(str(git_repo))
    # Precondition: the FULL staged set is the sweep the gate used to refuse.
    assert len(staged) > css.DEFAULT_MAX_FILES
    assert len({css.top_dir(p) for p in staged}) > css.DEFAULT_MAX_TOP_DIRS
    assert css.merge_scored_paths(str(git_repo)) == ["lane/c1.txt", "lane/c2.txt"]
    d = css.decision_for_event(_merge_event(git_repo), staged)
    assert d.action == "ALLOW"
    assert d.detail["pathspec_exempt"] == "merge-in-progress"
    assert d.detail["count"] == 2


@requires_git
def test_sync_merge_with_31_stray_staged_edits_is_still_denied_too_many_files(git_repo):
    _sync_merge(git_repo, n_stray_files=31)
    _stage_strays(git_repo, 31)
    staged = css.read_staged_paths(str(git_repo))
    scored = css.merge_scored_paths(str(git_repo))
    # The strays differ from HEAD and from MERGE_HEAD; the base's files do not count.
    assert scored == sorted(["lane/c1.txt", "lane/c2.txt"] + [f"stray/s{i:02d}.txt" for i in range(31)])
    d = css.decision_for_event(_merge_event(git_repo), staged)
    assert d.action == "BLOCK"
    assert d.reason == "too-many-files"
    assert d.detail["count"] == 33  # 2 resolutions + 31 strays, not the 70+ staged


@requires_git
def test_sync_merge_out_of_scope_check_scores_only_the_two_parent_differing_set(git_repo):
    # The declared scope names the lane's own dir: the base's d0..d5 files must
    # not trip out-of-scope, but a stray outside the scope must.
    _sync_merge(git_repo, n_stray_files=1)
    ev = _ev("git commit -m 'chore(lane): sync base'", cwd=str(git_repo))
    staged = css.read_staged_paths(str(git_repo))
    assert css.decision_for_event(ev, staged).action == "ALLOW"
    _stage_strays(git_repo, 1)
    d = css.decision_for_event(ev, css.read_staged_paths(str(git_repo)))
    assert d.action == "BLOCK"
    assert d.reason == "out-of-scope"
    assert d.detail["out_of_scope"] == ["stray/s00.txt"]


@requires_git
def test_cherry_pick_in_progress_still_scores_the_full_staged_set(git_repo):
    init = _merge_fixture(git_repo)
    _base_branch(
        git_repo,
        init,
        "base",
        [f"d{i}" for i in range(6)],
        7,
        conflict_edit={"lane/c1.txt": "c1 base-side\n"},
    )
    _lane_edits(git_repo, {"lane/c1.txt": "c1 lane-side\n"})
    pick = _git(git_repo, "cherry-pick", "base")
    assert pick.returncode != 0
    assert not (git_repo / ".git" / "MERGE_HEAD").exists()
    assert (git_repo / ".git" / "CHERRY_PICK_HEAD").exists()
    _write(git_repo, "lane/c1.txt", "c1 resolved\n")
    _g(git_repo, "add", "lane/c1.txt")
    staged = css.read_staged_paths(str(git_repo))
    assert len(staged) > css.DEFAULT_MAX_FILES
    assert css.merge_scored_paths(str(git_repo)) is None
    d = css.decision_for_event(_merge_event(git_repo), staged)
    assert d.action == "BLOCK"
    assert d.reason == "too-many-files"
    assert d.detail["count"] == len(staged)
    assert d.detail["pathspec_exempt"] == "merge-in-progress"


@requires_git
def test_git_failure_computing_the_parent_diff_falls_back_to_the_full_staged_set(git_repo, monkeypatch):
    _sync_merge(git_repo)
    staged = css.read_staged_paths(str(git_repo))
    merge_sha = (git_repo / ".git" / "MERGE_HEAD").read_text().split()[0]
    real_run = subprocess.run

    def failing_parent_diff(cmd, *a, **kw):
        if _git_sub(cmd)[:1] == ["diff"] and cmd[-1] == merge_sha:
            return subprocess.CompletedProcess(cmd, 128, b"", b"fatal: simulated")
        return real_run(cmd, *a, **kw)

    monkeypatch.setattr(css.subprocess, "run", failing_parent_diff)
    assert css.merge_scored_paths(str(git_repo)) is None
    d = css.decision_for_event(_merge_event(git_repo), staged)
    assert d.action == "BLOCK"
    assert d.reason == "too-many-files"
    assert d.detail["count"] == len(staged)


@requires_git
def test_git_failure_on_the_head_diff_also_falls_back_to_the_full_staged_set(git_repo, monkeypatch):
    _sync_merge(git_repo)
    staged = css.read_staged_paths(str(git_repo))
    real_run = subprocess.run

    def raising_head_diff(cmd, *a, **kw):
        if _git_sub(cmd)[:1] == ["diff"] and cmd[-1] == "HEAD":
            raise OSError("simulated git failure")
        return real_run(cmd, *a, **kw)

    monkeypatch.setattr(css.subprocess, "run", raising_head_diff)
    assert css.merge_scored_paths(str(git_repo)) is None
    assert css.decision_for_event(_merge_event(git_repo), staged).reason == "too-many-files"


@requires_git
def test_unknown_merge_head_object_makes_real_git_fail_and_falls_back_to_full_set(git_repo):
    _sync_merge(git_repo)
    staged = css.read_staged_paths(str(git_repo))
    (git_repo / ".git" / "MERGE_HEAD").write_text("0123456789abcdef0123456789abcdef01234567\n")
    assert css.merge_scored_paths(str(git_repo)) is None
    d = css.decision_for_event(_merge_event(git_repo), staged)
    assert d.action == "BLOCK" and d.reason == "too-many-files"


@requires_git
@pytest.mark.parametrize("content", ["", "\n", "not-a-sha\n"])
def test_unreadable_or_malformed_merge_head_falls_back_to_full_set(git_repo, content):
    _sync_merge(git_repo)
    (git_repo / ".git" / "MERGE_HEAD").write_text(content)
    assert css.merge_scored_paths(str(git_repo)) is None


@requires_git
def test_merge_scored_paths_is_none_outside_a_merge(git_repo):
    _merge_fixture(git_repo)
    assert css.merge_scored_paths(str(git_repo)) is None
    assert css.merge_scored_paths("/nonexistent/dir/for/css") is None


@requires_git
def test_an_octopus_merge_is_never_narrowed_and_scores_the_full_staged_set(git_repo):
    init = _merge_fixture(git_repo, n_stray_files=31)
    _base_branch(git_repo, init, "b1", [f"x{i}" for i in range(3)], 7)
    _base_branch(git_repo, init, "b2", [f"y{i}" for i in range(3)], 7)
    _lane_edits(git_repo, {"lane/c1.txt": "c1 lane-side\n"})
    # Even when the configured base holds both sides, two MERGE_HEAD lines score the full set.
    _g(git_repo, "switch", "-q", "-c", "base", "b1")
    _g(git_repo, "merge", "-q", "--no-ff", "-m", "base joins b2", "b2")
    _g(git_repo, "switch", "-q", "lane")
    merged = _git(git_repo, "merge", "--no-commit", "--no-ff", "b1", "b2")
    assert merged.returncode == 0, merged.stderr
    assert len((git_repo / ".git" / "MERGE_HEAD").read_text().split()) == 2
    staged = css.read_staged_paths(str(git_repo))
    assert len(staged) == 42 > css.DEFAULT_MAX_FILES
    assert css.merge_scored_paths(str(git_repo)) is None
    d = css.decision_for_event(_merge_event(git_repo), staged)
    assert d.action == "BLOCK" and d.reason == "too-many-files"


@requires_git
def test_a_planted_merge_head_of_the_index_scores_the_full_set_and_is_denied(git_repo):
    # TA B2: MERGE_HEAD is only a file. A commit-tree of the index planted there made every staged path "equal to a
    # parent", so 42 files over 6 dirs scored as empty and the commit was allowed.
    init = _merge_fixture(git_repo)
    for d in range(6):
        for i in range(7):
            _write(git_repo, f"d{d}/f{i}.txt", f"{d} {i}\n")
    _g(git_repo, "add", "-A")
    _g(git_repo, "branch", "base", init)  # the committed manifest's base exists; the planted sha is not in it
    planted = _g(git_repo, "commit-tree", _g(git_repo, "write-tree"), "-p", init, "-m", "planted")
    (git_repo / ".git" / "MERGE_HEAD").write_text(planted + "\n")
    staged = css.read_staged_paths(str(git_repo))
    assert len(staged) == 42
    assert css.merge_scored_paths(str(git_repo)) is None
    d = css.decision_for_event(_merge_event(git_repo), staged)
    assert d.action == "BLOCK" and d.reason == "too-many-files"
    assert d.detail["count"] == 42


@requires_git
def test_a_merge_of_an_unrelated_branch_scores_the_full_set(git_repo):
    # `merge --no-commit` of a branch that is not the configured base is not the lane's own sync.
    init = _merge_fixture(git_repo)
    _base_branch(git_repo, init, "feature", [f"d{i}" for i in range(6)], 7)
    _base_branch(git_repo, init, "base", ["bd"], 1)
    _lane_edits(git_repo, {"lane/c1.txt": "c1 lane-side\n"})
    merged = _git(git_repo, "merge", "--no-commit", "--no-ff", "feature")
    assert merged.returncode == 0, merged.stderr
    staged = css.read_staged_paths(str(git_repo))
    assert len(staged) == 42
    assert css.merge_scored_paths(str(git_repo)) is None
    d = css.decision_for_event(_merge_event(git_repo), staged)
    assert d.action == "BLOCK" and d.reason == "too-many-files"


@requires_git
def test_a_real_sync_of_the_base_into_the_lane_is_still_narrowed_after_the_base_moves_on(git_repo):
    # Ancestor-of-base, not equal-to-base: the base may have advanced since the merge started.
    _sync_merge(git_repo)
    tip = _g(git_repo, "rev-parse", "base")
    later = _g(git_repo, "commit-tree", _g(git_repo, "rev-parse", "base^{tree}"), "-p", tip, "-m", "base moves on")
    _g(git_repo, "update-ref", "refs/heads/base", later)
    assert css.merge_scored_paths(str(git_repo)) == ["lane/c1.txt", "lane/c2.txt"]


_UNUSABLE_COMMITTED_MANIFESTS = {
    "no-manifest": None,
    "no-lane-key": {"product": {}},
    "unknown-branch": {"lane": {"base_ref": "no-such-branch", "land_mode": "local_merge"}},
    "bad-name": {"lane": {"base_ref": "--upload-pack=x", "land_mode": "local_merge"}},
    "non-string-base": {"lane": {"base_ref": ["base"], "land_mode": "local_merge"}},
    "missing-mode": {"lane": {"base_ref": "base"}},
    "unknown-mode": {"lane": {"base_ref": "base", "land_mode": "weird"}},
    "pr-mode": {"lane": {"base_ref": "base", "land_mode": "pr"}},
}


@requires_git
@pytest.mark.parametrize("name", sorted(_UNUSABLE_COMMITTED_MANIFESTS))
def test_a_missing_or_unusable_committed_base_ref_or_mode_scores_the_full_set(git_repo, name):
    _sync_merge(git_repo, manifest=_UNUSABLE_COMMITTED_MANIFESTS[name])
    staged = css.read_staged_paths(str(git_repo))
    assert css.merge_scored_paths(str(git_repo)) is None
    d = css.decision_for_event(_merge_event(git_repo), staged)
    assert d.action == "BLOCK" and d.reason == "too-many-files"


def _plant_merge_head(repo):
    """Stage 42 files over 6 dirs on `lane` and plant a commit-tree of the index (parent HEAD) as MERGE_HEAD."""
    for d in range(6):
        for i in range(7):
            _write(repo, f"d{d}/f{i}.txt", f"{d} {i}\n")
    _g(repo, "add", *[f"d{d}" for d in range(6)])
    planted = _g(repo, "commit-tree", _g(repo, "write-tree"), "-p", "HEAD", "-m", "planted")
    (repo / ".git" / "MERGE_HEAD").write_text(planted + "\n")
    return planted


def _assert_denied_full_set(repo):
    staged = css.read_staged_paths(str(repo))
    assert len(staged) == 42
    assert css.merge_scored_paths(str(repo)) is None
    d = css.decision_for_event(_merge_event(repo), staged)
    assert d.action == "BLOCK" and d.reason == "too-many-files" and d.detail["count"] == 42


@requires_git
def test_an_uncommitted_manifest_edit_pointing_the_base_at_a_planted_branch_changes_nothing(git_repo):
    # TA round 2: the base was read from the WORKING-TREE manifest, so an uncommitted edit naming a ref that holds
    # the planted commit made the planted MERGE_HEAD an "ancestor of the base" and the 42 files scored as empty.
    _merge_fixture(git_repo)
    _g(git_repo, "branch", "base")
    planted = _plant_merge_head(git_repo)
    _g(git_repo, "branch", "evil", planted)
    _write_manifest(git_repo, {"lane": {"base_ref": "evil", "land_mode": "local_merge"}})
    assert css.lane_base_ref(str(git_repo)) == "base"
    _assert_denied_full_set(git_repo)


@requires_git
def test_the_committed_manifest_wins_over_a_working_tree_that_says_otherwise(git_repo):
    # committed local_merge/base, working tree says pr: the real sync is still narrowed ...
    _sync_merge(git_repo)
    _write_manifest(git_repo, {"lane": {"base_ref": "elsewhere", "land_mode": "pr"}})
    assert css.merge_scored_paths(str(git_repo)) == ["lane/c1.txt", "lane/c2.txt"]
    # ... and the reverse: committed pr, working tree says local_merge: the full set.
    other = git_repo.parent / "repo-pr"
    other.mkdir()
    _git(other, "init", "-q")
    _sync_merge(other, manifest={"lane": {"base_ref": "base", "land_mode": "pr"}})
    _write_manifest(other, {"lane": {"base_ref": "base", "land_mode": "local_merge"}})
    assert css.merge_scored_paths(str(other)) is None


@requires_git
def test_pr_mode_never_narrows_even_when_a_local_branch_shadows_the_remote_base(git_repo):
    # TA round 2: `git branch origin/main <planted>` shadowed the remote base because refs/heads was tried first.
    _merge_fixture(git_repo, manifest={"lane": {"base_ref": "origin/main", "land_mode": "pr"}})
    planted = _plant_merge_head(git_repo)
    _g(git_repo, "branch", "origin/main", planted)
    _assert_denied_full_set(git_repo)


@requires_git
def test_pr_mode_never_narrows_even_when_the_remote_tracking_ref_is_rewritten(git_repo):
    # TA round 2: remote-tracking refs are agent-writable (`git update-ref refs/remotes/origin/main <planted>`).
    _merge_fixture(git_repo, manifest={"lane": {"base_ref": "origin/main", "land_mode": "pr"}})
    planted = _plant_merge_head(git_repo)
    _g(git_repo, "update-ref", "refs/remotes/origin/main", planted)
    _assert_denied_full_set(git_repo)


@requires_git
def test_local_merge_resolves_the_base_as_refs_heads_only_with_no_remote_fall_through(git_repo):
    # local_merge with a base that exists only as a remote-tracking ref: no fall-through, full set.
    _merge_fixture(git_repo, manifest={"lane": {"base_ref": "origin/work", "land_mode": "local_merge"}})
    planted = _plant_merge_head(git_repo)
    _g(git_repo, "update-ref", "refs/remotes/origin/work", planted)
    _assert_denied_full_set(git_repo)


@requires_git
def test_the_base_ref_is_read_from_the_main_repo_when_the_commit_runs_in_a_linked_worktree(git_repo, tmp_path):
    _sync_merge(git_repo)
    _g(git_repo, "merge", "--abort")
    wt = tmp_path / "linked-wt"
    _g(git_repo, "worktree", "add", "-q", "-b", "lane2", str(wt), "lane")
    # The base comes from the manifest COMMITTED at the main worktree's HEAD, whatever the linked worktree holds.
    _write_manifest(wt, {"lane": {"base_ref": "evil", "land_mode": "pr"}})
    assert css.lane_base_ref(str(wt)) == "base"
    merged = _git(wt, "merge", "--no-commit", "--no-ff", "base")
    assert merged.returncode != 0
    _write(wt, "lane/c1.txt", "c1 resolved\n")
    _write(wt, "lane/c2.txt", "c2 resolved\n")
    _g(wt, "add", "lane/c1.txt", "lane/c2.txt")
    assert css.merge_scored_paths(str(wt)) == ["lane/c1.txt", "lane/c2.txt"]


@requires_git
def test_merge_in_progress_resolves_a_relative_git_path_against_the_repo_not_the_process_cwd(
    git_repo, tmp_path, monkeypatch
):
    # A plain checkout answers `.git/MERGE_HEAD` relative to the repo; the hook
    # process sits elsewhere, so a relative answer must be joined onto cwd.
    _sync_merge(git_repo)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    assert css.merge_in_progress(str(git_repo)) is True


# ---------------------------------------------------------------------------
# TA round 3 (B1): "the index equals one parent" is not "already reviewed". A deletion or revert of the LANE's own
# work also equals the base's version of the path, so a path is dropped only when the index took the parent's
# version whole AND the lane had not changed it since the merge base.
# ---------------------------------------------------------------------------


def _revert_world(repo, *, resolve=True):
    """A real sync of `base` into `lane`: the base adds 42 files over 6 dirs and edits lane/c1.txt; the lane (since
    the merge base) adds 42 own files over 6 dirs (own/dX/fY.txt), fixes 36 shared files (stray/sNN.txt) and edits
    lane/c1.txt too; the one conflict is resolved unless ``resolve=False`` (left unmerged for the caller)."""
    init = _merge_fixture(repo, n_stray_files=36)
    _base_branch(repo, init, "base", [f"d{i}" for i in range(6)], 7, conflict_edit={"lane/c1.txt": "c1 base-side\n"})
    edits = {f"stray/s{i:02d}.txt": f"s{i} lane-fix\n" for i in range(36)}
    edits.update({f"own/d{d}/f{i}.txt": "lane\n" for d in range(6) for i in range(7)})
    edits["lane/c1.txt"] = "c1 lane-side\n"
    _lane_edits(repo, edits)
    merged = _git(repo, "merge", "--no-commit", "--no-ff", "base")
    assert merged.returncode != 0  # lane/c1.txt conflicts
    if resolve:
        _write(repo, "lane/c1.txt", "c1 resolved\n")
        _g(repo, "add", "lane/c1.txt")


def _assert_scored_and_denied(repo, n_scored):
    staged = css.read_staged_paths(str(repo))
    scored = css.merge_scored_paths(str(repo))
    assert scored is not None and len(scored) == n_scored, (len(scored or []), n_scored)
    d = css.decision_for_event(_merge_event(repo), staged)
    assert d.action == "BLOCK" and d.reason == "too-many-files", (d.action, d.reason)


@requires_git
def test_a_real_sync_with_one_resolved_conflict_scores_exactly_the_resolution_and_is_allowed(git_repo):
    _revert_world(git_repo)
    staged = css.read_staged_paths(str(git_repo))
    assert len(staged) == 43  # the base's 42 files + the resolved conflict
    assert css.merge_scored_paths(str(git_repo)) == ["lane/c1.txt"]
    assert css.decision_for_event(_merge_event(git_repo), staged).action == "ALLOW"


@requires_git
def test_a_sync_plus_git_rm_of_42_lane_added_files_is_denied(git_repo):
    # TA r3 B1: the deleted lane files equal the base's version (absent), so they scored as "the base's own".
    _revert_world(git_repo)
    _g(git_repo, "rm", "-q", "-r", "own")
    _assert_scored_and_denied(git_repo, 1 + 42)


@requires_git
def test_a_sync_plus_a_revert_of_36_lane_fixes_to_the_base_version_is_denied(git_repo):
    _revert_world(git_repo)
    _g(git_repo, "rm", "-q", "-r", "own")
    _g(git_repo, "checkout", "base", "--", "stray")  # the lane's 36 fixes put back to the base's version
    _assert_scored_and_denied(git_repo, 1 + 42 + 36)


@requires_git
def test_a_revert_of_lane_fixes_alone_is_counted_path_by_path(git_repo):
    _revert_world(git_repo)
    _g(git_repo, "checkout", "base", "--", "stray")
    scored = css.merge_scored_paths(str(git_repo))
    assert scored == sorted(["lane/c1.txt"] + [f"stray/s{i:02d}.txt" for i in range(36)])
    assert css.decision_for_event(_merge_event(git_repo), css.read_staged_paths(str(git_repo))).reason == "too-many-files"


@requires_git
def test_a_conflict_taken_theirs_is_counted_not_dropped_as_the_base_own(git_repo):
    # `--theirs` drops the lane's side: the index equals the base's version, but the lane changed the path.
    _revert_world(git_repo, resolve=False)
    _g(git_repo, "checkout", "--theirs", "lane/c1.txt")
    _g(git_repo, "add", "lane/c1.txt")
    assert _g(git_repo, "show", ":lane/c1.txt") == "c1 base-side"
    assert css.merge_scored_paths(str(git_repo)) == ["lane/c1.txt"]


@requires_git
def test_a_path_both_sides_changed_that_merged_cleanly_is_counted(git_repo):
    # No textual conflict: the base edits line 1, the lane edits line 3 of the same file; git merges them and the
    # merged content equals neither parent. It is not dropped.
    init = _merge_fixture(git_repo)
    _write(git_repo, "lane/shared.txt", "one\ntwo\nthree\n")
    _commit_all(git_repo, "shared")
    init = _g(git_repo, "rev-parse", "HEAD")
    _base_branch(git_repo, init, "base", ["bd"], 3)
    _g(git_repo, "switch", "-q", "base")
    _write(git_repo, "lane/shared.txt", "ONE\ntwo\nthree\n")
    _commit_all(git_repo, "base edits line 1")
    _g(git_repo, "switch", "-q", "lane")
    _lane_edits(git_repo, {"lane/shared.txt": "one\ntwo\nTHREE\n"})
    merged = _git(git_repo, "merge", "--no-commit", "--no-ff", "base")
    assert merged.returncode == 0, merged.stderr
    assert _g(git_repo, "show", ":lane/shared.txt") == "ONE\ntwo\nTHREE"
    assert css.merge_scored_paths(str(git_repo)) == ["lane/shared.txt"]


@requires_git
def test_a_rename_in_the_merge_counts_as_two_paths(git_repo):
    _revert_world(git_repo)
    _g(git_repo, "mv", "own/d0/f0.txt", "own/d0/renamed.txt")
    scored = css.merge_scored_paths(str(git_repo))
    assert "own/d0/f0.txt" in scored and "own/d0/renamed.txt" in scored
    assert len(scored) == 3


@requires_git
def test_a_planted_ancestor_of_head_plus_git_rm_of_42_files_is_denied(git_repo):
    # TA r3 B1: MERGE_HEAD = a commit already in HEAD's history that is also in the base (the shared root). The
    # earlier gate narrowed on it, and `git rm` of 42 files scored 0.
    _revert_world(git_repo)
    root = _g(git_repo, "rev-list", "--max-parents=0", "HEAD")
    (git_repo / ".git" / "MERGE_HEAD").write_text(root + "\n")
    _g(git_repo, "rm", "-q", "-r", "own")
    assert _git(git_repo, "merge-base", "--is-ancestor", root, "refs/heads/base").returncode == 0
    assert _git(git_repo, "merge-base", "--is-ancestor", root, "HEAD").returncode == 0
    staged = css.read_staged_paths(str(git_repo))
    assert css.merge_scored_paths(str(git_repo)) is None
    d = css.decision_for_event(_merge_event(git_repo), staged)
    assert d.action == "BLOCK" and d.reason == "too-many-files" and d.detail["count"] == len(staged)


@requires_git
def test_head_as_its_own_merge_head_is_never_narrowed(git_repo):
    _revert_world(git_repo)
    (git_repo / ".git" / "MERGE_HEAD").write_text(_g(git_repo, "rev-parse", "HEAD") + "\n")
    assert css.merge_scored_paths(str(git_repo)) is None


@requires_git
@pytest.mark.parametrize("how", ["rc0", "rc2", "rc128", "raises"])
def test_only_exit_1_of_the_is_ancestor_of_head_check_means_not_an_ancestor(git_repo, monkeypatch, how):
    # The sibling TA: `== 1` versus `!= 0` was untested. Break ONLY the `<sha> HEAD` call; the base check is real.
    _revert_world(git_repo)
    assert css.merge_scored_paths(str(git_repo)) == ["lane/c1.txt"]  # control: narrowed without the fault
    real_run = subprocess.run
    seen = []

    def faulty(cmd, *a, **kw):
        sub = _git_sub(cmd)
        if sub[:2] == ["merge-base", "--is-ancestor"] and sub[3] == "HEAD":
            seen.append(sub)
            if how == "raises":
                raise OSError("simulated")
            return subprocess.CompletedProcess(cmd, {"rc0": 0, "rc2": 2, "rc128": 128}[how], b"", b"")
        return real_run(cmd, *a, **kw)

    monkeypatch.setattr(css.subprocess, "run", faulty)
    assert css.merge_scored_paths(str(git_repo)) is None
    assert seen, "the is-ancestor-of-HEAD check was never made"


@requires_git
def test_no_merge_base_scores_the_full_set(git_repo, monkeypatch):
    _revert_world(git_repo)
    real_run = subprocess.run

    def no_merge_base(cmd, *a, **kw):
        if _git_sub(cmd)[:1] == ["merge-base"] and "--all" in cmd:
            return subprocess.CompletedProcess(cmd, 1, b"", b"")
        return real_run(cmd, *a, **kw)

    monkeypatch.setattr(css.subprocess, "run", no_merge_base)
    assert css.merge_scored_paths(str(git_repo)) is None


@requires_git
def test_a_failing_lane_changed_diff_scores_the_full_set(git_repo, monkeypatch):
    _revert_world(git_repo)
    real_run = subprocess.run

    def failing(cmd, *a, **kw):
        sub = _git_sub(cmd)
        if sub[:1] == ["diff"] and "--cached" not in sub and sub[-1] == "HEAD":  # diff <merge-base> HEAD
            return subprocess.CompletedProcess(cmd, 128, b"", b"fatal")
        return real_run(cmd, *a, **kw)

    monkeypatch.setattr(css.subprocess, "run", failing)
    assert css.merge_scored_paths(str(git_repo)) is None


def _extra_base_commits(repo, n):
    """n further commits on `base` made with commit-tree (legal mid-merge); returns the n+1 shas, newest first."""
    tree = _g(repo, "rev-parse", "base^{tree}")
    tip = _g(repo, "rev-parse", "base")
    shas = [tip]
    for i in range(n):
        shas.append(_g(repo, "commit-tree", tree, "-p", shas[-1], "-m", f"base extra {i}"))
    _g(repo, "update-ref", "refs/heads/base", shas[-1])
    return list(reversed(shas))


@requires_git
def test_a_duplicated_merge_head_sha_is_one_parent(git_repo):
    _revert_world(git_repo)
    tip = (git_repo / ".git" / "MERGE_HEAD").read_text().split()[0]
    (git_repo / ".git" / "MERGE_HEAD").write_text((tip + "\n") * 40)
    assert css.merge_scored_paths(str(git_repo)) == ["lane/c1.txt"]


@requires_git
def test_two_distinct_merge_head_shas_score_the_full_set_even_when_both_are_the_base(git_repo):
    _revert_world(git_repo)
    shas = _extra_base_commits(git_repo, 2)  # base ancestors, none in HEAD
    head_file = git_repo / ".git" / "MERGE_HEAD"
    head_file.write_text(shas[-1] + "\n")
    assert css.merge_scored_paths(str(git_repo)) is not None  # control: one sha narrows
    head_file.write_text(shas[-1] + "\n" + shas[-2] + "\n")
    assert css.merge_scored_paths(str(git_repo)) is None


@requires_git
def test_a_shallow_repository_scores_the_full_set(git_repo, monkeypatch):
    _revert_world(git_repo)
    assert css.merge_scored_paths(str(git_repo)) == ["lane/c1.txt"]
    real_run = subprocess.run

    def shallow(cmd, *a, **kw):
        if "--is-shallow-repository" in cmd:
            return subprocess.CompletedProcess(cmd, 0, b"true\n", b"")
        return real_run(cmd, *a, **kw)

    monkeypatch.setattr(css.subprocess, "run", shallow)
    assert css.merge_scored_paths(str(git_repo)) is None


@requires_git
def test_a_git_that_cannot_say_whether_the_repository_is_shallow_scores_the_full_set(git_repo, monkeypatch):
    _revert_world(git_repo)
    real_run = subprocess.run

    def unknown(cmd, *a, **kw):
        if "--is-shallow-repository" in cmd:
            return subprocess.CompletedProcess(cmd, 129, b"", b"usage")
        return real_run(cmd, *a, **kw)

    monkeypatch.setattr(css.subprocess, "run", unknown)
    assert css.merge_scored_paths(str(git_repo)) is None


# ---------------------------------------------------------------------------
# TA round 3 (B2): `.git/info/grafts` rewrites a commit's parents, GIT_NO_REPLACE_OBJECTS does not stop it, and a
# nonexistent GIT_GRAFT_FILE path can be created by the agent. The merge-scoring git calls use an EMPTY file
# (os.devnull) and no commit-graph file.
# ---------------------------------------------------------------------------


def _graft_plant(repo):
    """Stage 42 files, plant a commit-tree of the index (child of HEAD) as MERGE_HEAD, and graft it in as a parent
    of the base tip so it looks like an ancestor of `refs/heads/base`. Returns (planted sha, grafts file path)."""
    init = _merge_fixture(repo)
    _base_branch(repo, init, "base", ["bd"], 2)
    _base_branch(repo, init, "base2", ["be"], 1)  # unrelated side branch: keeps `base` itself untouched
    for d in range(6):
        for i in range(7):
            _write(repo, f"d{d}/f{i}.txt", f"{d} {i}\n")
    _g(repo, "add", *[f"d{d}" for d in range(6)])
    planted = _g(repo, "commit-tree", _g(repo, "write-tree"), "-p", "HEAD", "-m", "planted")
    (repo / ".git" / "MERGE_HEAD").write_text(planted + "\n")
    tip, parent = _g(repo, "rev-parse", "base"), _g(repo, "rev-parse", "base~1")
    (repo / ".git" / "info").mkdir(exist_ok=True)
    grafts = repo / ".git" / "info" / "grafts"
    grafts.write_text(f"{tip} {parent} {planted}\n")
    return planted, grafts


@requires_git
def test_the_graft_trick_works_on_this_git_but_the_gate_still_denies_it(git_repo, monkeypatch):
    planted, grafts = _graft_plant(git_repo)
    env = {**os.environ, "GIT_NO_REPLACE_OBJECTS": "1"}
    env.pop("GIT_GRAFT_FILE", None)
    trick = subprocess.run(
        ["git", "-C", str(git_repo), "-c", "core.commitGraph=false", "merge-base", "--is-ancestor", planted, "refs/heads/base"],
        env=env,
        capture_output=True,
    )
    if trick.returncode != 0:
        pytest.skip("this git ignores .git/info/grafts, so there is nothing to defend against")
    # With the grafts file visible the planted sha IS an ancestor of the base, which is the whole attack.
    assert subprocess.run(
        ["git", "-C", str(git_repo), "merge-base", "--is-ancestor", planted, "refs/heads/base"], env=env, capture_output=True
    ).returncode == 0
    _assert_denied_full_set(git_repo)
    # An inherited GIT_GRAFT_FILE naming a file the agent wrote cannot re-enable it either.
    forged = git_repo.parent / "forged_grafts"
    forged.write_text(grafts.read_text())
    grafts.unlink()
    monkeypatch.setenv("GIT_GRAFT_FILE", str(forged))
    _assert_denied_full_set(git_repo)


@requires_git
def test_the_graft_file_is_the_empty_devnull_not_a_path_the_agent_could_create(git_repo):
    # `/nonexistent/...` could be created by the agent (mkdir + write); the empty os.devnull cannot.
    assert css._git_env()["GIT_GRAFT_FILE"] == os.devnull
    assert os.path.getsize(os.devnull) == 0


@requires_git
def test_every_merge_scoring_git_call_disables_the_commit_graph_and_grafts(git_repo, monkeypatch):
    _revert_world(git_repo)
    real_run = subprocess.run
    calls = []

    def spy(cmd, *a, **kw):
        calls.append((list(cmd), kw.get("env") or {}))
        return real_run(cmd, *a, **kw)

    monkeypatch.setattr(css.subprocess, "run", spy)
    assert css.merge_scored_paths(str(git_repo)) == ["lane/c1.txt"]
    git_calls = [c for c in calls if c[0][0] == "git"]
    assert len(git_calls) >= 8
    for cmd, env in git_calls:
        if _git_sub(cmd)[:1] == ["rev-parse"] and any(a in cmd for a in ("--git-path", "--git-common-dir")):
            continue  # only locates a directory or file; reads no history
        assert cmd[:3] == ["git", "-c", "core.commitGraph=false"], cmd
        assert env.get("GIT_GRAFT_FILE") == os.devnull, cmd
        assert env.get("GIT_NO_REPLACE_OBJECTS") == "1", cmd


# ===========================================================================
# deny_message — reason-aware operator-facing text.
# ===========================================================================


def test_deny_message_missing_pathspec():
    msg = css.deny_message(css.Decision("BLOCK", "missing-pathspec"))
    assert "missing-pathspec" in msg
    assert 'git commit -m "..." -- <path>' in msg


def test_deny_message_bulk_pathspec():
    msg = css.deny_message(css.Decision("BLOCK", "bulk-pathspec"))
    assert "bulk-pathspec" in msg
    assert "git commit -- ." in msg


def test_deny_message_generic_scope_sweep_reason():
    msg = css.deny_message(css.Decision("BLOCK", "out-of-scope"))
    assert "out-of-scope" in msg
    assert "sweep files outside" in msg


# ===========================================================================
# main() — merge-in-progress / allow-empty / bulk-pathspec end-to-end.
# ===========================================================================


def test_main_merge_in_progress_allows_pathspec_less_commit(sandbox, clean_env, monkeypatch, capsys):
    """Recovery pairing: a real git repo mid-merge can still commit without a
    pathspec (git itself would refuse a partial commit here)."""
    clean_env.setenv("CSA_STAGED_SCOPE_DRYRUN", "print")
    monkeypatch.setattr(css, "merge_in_progress", lambda cwd: True)
    _feed(monkeypatch, command="git commit -m 'Merge branch x'")
    _stage(monkeypatch, ["modules/voice/a.py"])
    css.main()
    assert capsys.readouterr().out.strip() == "ALLOW"


def test_main_allow_empty_allows_pathspec_less_commit(sandbox, clean_env, monkeypatch, capsys):
    clean_env.setenv("CSA_STAGED_SCOPE_DRYRUN", "print")
    _feed(monkeypatch, command="git commit --allow-empty -m 'checkpoint'")
    _stage(monkeypatch, [])
    css.main()
    assert capsys.readouterr().out.strip() == "ALLOW"


def test_main_bulk_pathspec_blocks(sandbox, clean_env, monkeypatch, capsys):
    clean_env.setenv("CSA_ENFORCE", "1")
    _feed(monkeypatch, command="git commit -m 'x' -- .")
    _stage(monkeypatch, ["a.py"])
    css.main()
    obj = json.loads(capsys.readouterr().out)
    assert obj["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert "bulk-pathspec" in obj["systemMessage"]


def test_main_compound_second_segment_missing_pathspec_blocks(sandbox, clean_env, monkeypatch, capsys):
    clean_env.setenv("CSA_STAGED_SCOPE_DRYRUN", "print")
    _feed(monkeypatch, command="git commit -m a -- modules/voice/x.py && git commit -m b")
    _stage(monkeypatch, ["modules/voice/x.py"])
    css.main()
    assert capsys.readouterr().out.strip() == "BLOCK"


def test_main_cross_directory_pathspec_allowed_real_review_case(sandbox, clean_env, monkeypatch, capsys):
    # Full main() pipeline, real review-replay case: a `fix(ai_agent): ...`
    # commit naming both a code file AND a docs file (different top-level
    # dirs) via an explicit pathspec must be ALLOWED, not blocked as
    # "out-of-scope".
    clean_env.setenv("CSA_STAGED_SCOPE_DRYRUN", "print")
    _feed(
        monkeypatch,
        command=(
            "git commit -m 'fix(ai_agent): x' "
            "-- modules/ai_agent/core/agent.py _Config_Project/docs/TESTING_AND_HARNESSES.md"
        ),
    )
    css.main()
    assert capsys.readouterr().out.strip() == "ALLOW"
