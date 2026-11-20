"""Hermetic tests for the commit-time cross-worktree contest (lane local-land
plan, Phase 4 item 2).

A claim's real-path entry is keyed by the repo's git common dir plus the path
relative to the repo toplevel (`<realpath common dir>::<repo-relative path>`),
so a commit in a lane worktree and a commit in the main tree (or in another
lane) of the SAME repo contest each other when they touch the same file, while
two unrelated repos that happen to share a relative path do not. There is no
edit-time signal: the contest exists only inside the commit window.

Three layers: the pure key helpers in file_claims, `_lib.git_common_dir`, and
gate 4 end to end against real throwaway repos and linked worktrees.
"""

from __future__ import annotations

import io
import json
import os
import subprocess

import _lib
import file_claims as fc
import pretooluse_bash as ptb
import pytest

# ===========================================================================
# Helpers.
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
        ["git", *args], cwd=str(repo), capture_output=True, text=True, timeout=15, env=env, check=True
    )


def _payload(command, cwd, tool_use_id):
    return {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(cwd), "tool_use_id": tool_use_id}


def _run_main(monkeypatch, payload, env):
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
    buf = io.StringIO()
    monkeypatch.setattr("sys.stdout", buf)
    rc = ptb.main()
    return rc, buf.getvalue()


def _is_deny(out):
    try:
        return json.loads(out).get("hookSpecificOutput", {}).get("permissionDecision") == "deny"
    except Exception:
        return False


_ENFORCE = {
    "CSA_ENFORCE": "1",
    "CSA_COMMIT_CLAIM_MAX_WAIT_SEC": "0.1",
    "CSA_COMMIT_CLAIM_POLL_SEC": "0.05",
}


def _init_repo(path):
    path.mkdir()
    _git(path, "init", "-q")
    (path / "shared.py").write_text("0\n")
    (path / "other.py").write_text("0\n")
    (path / "pkg").mkdir()
    (path / "pkg" / "x.py").write_text("0\n")
    _git(path, "add", ".")
    _git(path, "commit", "-q", "-m", "genesis")
    return path


@pytest.fixture
def main_and_lane(tmp_path):
    """A repo's main tree plus one linked worktree (a lane) of it."""
    main = _init_repo(tmp_path / "main")
    lane = tmp_path / "lane-a"
    _git(main, "worktree", "add", "-q", "-b", "lane-a", str(lane))
    return main, lane


@pytest.fixture
def main_and_nested_lanes(tmp_path):
    """The layout lane.sh really creates: lanes NESTED under the main tree at
    <repo>/.claude/worktrees/<name>/ (the sibling `main_and_lane` layout is the
    out-of-tree case, which lane.sh never makes)."""
    main = _init_repo(tmp_path / "main")
    lanes = []
    for name in ("lane-a", "lane-b"):
        lane = main / ".claude" / "worktrees" / name
        _git(main, "worktree", "add", "-q", "-b", name, str(lane))
        lanes.append(lane)
    return main, lanes[0], lanes[1]


# ===========================================================================
# Pure key helpers.
# ===========================================================================


class TestClaimKey:
    def test_key_is_common_dir_then_repo_relative_path(self):
        key = fc.claim_key("/r/main/.git", "pkg/x.py")
        assert key == "/r/main/.git::pkg/x.py"
        assert fc.split_claim_key(key) == ("/r/main/.git", "pkg/x.py")

    def test_a_bare_path_and_a_mutex_token_are_not_claim_keys(self):
        assert fc.split_claim_key("pkg/x.py") is None
        assert fc.split_claim_key(fc.mutex_token("/r/main")) is None

    def test_a_key_never_reads_as_a_mutex_token_and_survives_normalize(self):
        key = fc.claim_key("/r/main/.git", "pkg")
        assert not fc.is_mutex_token(key)
        assert fc.normalize_path(key) == key

    def test_display_path_shows_the_repo_relative_part(self):
        assert fc.display_path(fc.claim_key("/r/main/.git", "pkg/x.py")) == "pkg/x.py"
        assert fc.display_path("plain/bare.py") == "plain/bare.py"

    def test_directory_key_overlaps_a_file_key_in_the_same_repo(self):
        assert fc.paths_overlap({fc.claim_key("/r/.git", "pkg")}, {fc.claim_key("/r/.git", "pkg/x.py")})

    def test_directory_key_does_not_overlap_a_file_key_in_another_repo(self):
        assert not fc.paths_overlap({fc.claim_key("/r/.git", "pkg")}, {fc.claim_key("/q/.git", "pkg/x.py")})

    def test_split_mutex_paths_shows_keys_as_repo_relative_paths(self):
        real, mutex = fc.split_mutex_paths(
            [fc.claim_key("/r/.git", "pkg/x.py"), "bare.py", fc.mutex_token("/r")]
        )
        assert real == ["pkg/x.py", "bare.py"]
        assert mutex == ["/r"]


    def test_display_repo_names_the_repo_root_of_a_key(self):
        assert fc.display_repo(fc.claim_key("/r/main/.git", "pkg/x.py")) == "/r/main"
        assert fc.display_repo(fc.claim_key("/r/bare.git", "pkg/x.py")) == "/r/bare.git"
        assert fc.display_repo("plain/bare.py") == ""
        assert fc.display_repo(fc.mutex_token("/r")) == ""

    def test_status_tells_the_same_path_in_two_repos_apart(self, tmp_path):
        """TA nit 5: `paths` shows only the repo-relative part, so `repos` carries the repo of each claim."""
        d = str(tmp_path / "claims")
        for agent, repo in (("a", "/r/one"), ("b", "/r/two")):
            keyed = [fc.claim_key(f"{repo}/.git", "README.md"), fc.mutex_token(repo)]
            assert fc.try_claim_paths(d, 300, agent, keyed, lock_timeout=1.0)[0]
        got = {e["agent_id"]: e for e in fc.status_payload(d, 300)["live_claims"]}
        assert got["a"]["paths"] == got["b"]["paths"] == ["README.md"]
        assert got["a"]["repos"] == ["/r/one"] and got["b"]["repos"] == ["/r/two"]


class TestKeyedClaimsContest:
    def test_same_file_same_common_dir_contests(self, tmp_path):
        d = str(tmp_path / "claims")
        k = fc.claim_key("/r/.git", "shared.py")
        assert fc.try_claim_paths(d, 300, "lane-a", [k], lock_timeout=1.0)[0]
        claimed, contest = fc.try_claim_paths(d, 300, "main", [k], lock_timeout=1.0)
        assert not claimed and contest["agent_id"] == "lane-a"

    def test_same_relative_path_in_a_different_repo_does_not_contest(self, tmp_path):
        d = str(tmp_path / "claims")
        assert fc.try_claim_paths(d, 300, "a", [fc.claim_key("/r/.git", "README.md")], lock_timeout=1.0)[0]
        assert fc.try_claim_paths(d, 300, "b", [fc.claim_key("/q/.git", "README.md")], lock_timeout=1.0)[0]

    def test_different_file_in_the_same_repo_does_not_contest(self, tmp_path):
        d = str(tmp_path / "claims")
        assert fc.try_claim_paths(d, 300, "a", [fc.claim_key("/r/.git", "a.py")], lock_timeout=1.0)[0]
        assert fc.try_claim_paths(d, 300, "b", [fc.claim_key("/r/.git", "b.py")], lock_timeout=1.0)[0]


# ===========================================================================
# _lib.git_common_dir.
# ===========================================================================


class TestGitToplevel:
    def test_toplevel_of_a_main_tree_a_lane_and_a_subdirectory(self, main_and_lane):
        main, lane = main_and_lane
        (lane / "pkg").mkdir(exist_ok=True)
        assert _lib.git_toplevel(str(main)) == os.path.realpath(str(main))
        assert _lib.git_toplevel(str(lane)) == os.path.realpath(str(lane))
        assert _lib.git_toplevel(str(lane / "pkg")) == os.path.realpath(str(lane))

    def test_not_a_repo_or_a_bare_git_dir_is_empty(self, tmp_path, main_and_lane):
        main, _lane = main_and_lane
        assert _lib.git_toplevel(str(tmp_path)) == ""
        assert _lib.git_toplevel(str(main / ".git")) == ""


class TestGitCommonDir:
    def test_main_tree_and_linked_worktree_share_one_common_dir(self, main_and_lane):
        main, lane = main_and_lane
        c_main = _lib.git_common_dir(str(main))
        assert c_main == os.path.realpath(str(main / ".git"))
        assert _lib.git_common_dir(str(lane)) == c_main

    def test_a_subdirectory_resolves_to_the_same_common_dir(self, main_and_lane):
        main, lane = main_and_lane
        assert _lib.git_common_dir(str(main / "pkg")) == _lib.git_common_dir(str(main))
        assert _lib.git_common_dir(str(lane / "pkg")) == _lib.git_common_dir(str(main))

    def test_two_repos_have_different_common_dirs(self, tmp_path):
        a = _init_repo(tmp_path / "a")
        b = _init_repo(tmp_path / "b")
        assert _lib.git_common_dir(str(a)) != _lib.git_common_dir(str(b))

    def test_not_a_repo_is_empty_string(self, tmp_path):
        assert _lib.git_common_dir(str(tmp_path)) == ""


# ===========================================================================
# Gate 4 end to end: real repos, real linked worktrees.
# ===========================================================================


class TestGateFourCrossWorktree:
    def test_the_claim_records_common_dir_and_repo_relative_path(self, sandbox, monkeypatch, main_and_lane):
        main, lane = main_and_lane
        rc, out = _run_main(
            monkeypatch,
            _payload('git commit -m "x" -- shared.py', lane, "toolu_lane"),
            _ENFORCE,
        )
        assert rc == 0 and out == ""
        live = fc.read_live_claims(str(sandbox.file_claims_dir), 300)
        common = os.path.realpath(str(main / ".git"))
        assert fc.claim_key(common, "shared.py") in live[0]["paths"]

    def test_same_file_from_two_worktrees_of_one_repo_contests(self, sandbox, monkeypatch, main_and_lane):
        main, lane = main_and_lane
        rc, out = _run_main(
            monkeypatch,
            _payload('git commit -m "lane" -- shared.py', lane, "toolu_lane"),
            _ENFORCE,
        )
        assert rc == 0 and out == ""  # lane A holds the claim (no PostToolUse release yet)

        rc, out = _run_main(
            monkeypatch,
            _payload('git commit -m "main" -- shared.py', main, "toolu_main"),
            _ENFORCE,
        )
        assert _is_deny(out)
        obj = json.loads(out)
        assert "contested-paths" in obj["systemMessage"]
        assert "toolu_lane" in obj["systemMessage"]
        assert "shared.py" in obj["systemMessage"]
        assert "::" not in obj["systemMessage"].split("on ")[1].split(" after")[0]  # key shown readably

    def test_the_contest_is_symmetric_main_first_then_lane(self, sandbox, monkeypatch, main_and_lane):
        main, lane = main_and_lane
        rc, out = _run_main(
            monkeypatch, _payload('git commit -m "m" -- shared.py', main, "toolu_main"), _ENFORCE
        )
        assert rc == 0 and out == ""
        rc, out = _run_main(
            monkeypatch, _payload('git commit -m "l" -- shared.py', lane, "toolu_lane"), _ENFORCE
        )
        assert _is_deny(out)

    def test_two_lanes_of_one_repo_contest_on_the_same_file(self, sandbox, monkeypatch, tmp_path, main_and_lane):
        main, lane = main_and_lane
        lane_b = tmp_path / "lane-b"
        _git(main, "worktree", "add", "-q", "-b", "lane-b", str(lane_b))
        rc, out = _run_main(
            monkeypatch, _payload('git commit -m "a" -- shared.py', lane, "toolu_a"), _ENFORCE
        )
        assert rc == 0 and out == ""
        rc, out = _run_main(
            monkeypatch, _payload('git commit -m "b" -- shared.py', lane_b, "toolu_b"), _ENFORCE
        )
        assert _is_deny(out)

    def test_a_different_file_in_a_sibling_out_of_tree_worktree_does_not_contest(
        self, sandbox, monkeypatch, main_and_lane
    ):
        """The OUT-OF-TREE case (a worktree beside the main tree, a layout lane.sh
        never creates): the toplevels share no prefix, so disjoint files run in
        parallel. For lane.sh's nested layout see the Nested class below."""
        main, lane = main_and_lane
        rc, out = _run_main(
            monkeypatch, _payload('git commit -m "l" -- shared.py', lane, "toolu_lane"), _ENFORCE
        )
        assert rc == 0 and out == ""
        rc, out = _run_main(
            monkeypatch, _payload('git commit -m "m" -- other.py', main, "toolu_main"), _ENFORCE
        )
        assert rc == 0 and out == ""

    def test_the_same_relative_path_in_an_unrelated_repo_does_not_contest(
        self, sandbox, monkeypatch, tmp_path, main_and_lane
    ):
        main, lane = main_and_lane
        stranger = _init_repo(tmp_path / "stranger")
        rc, out = _run_main(
            monkeypatch, _payload('git commit -m "l" -- shared.py', lane, "toolu_lane"), _ENFORCE
        )
        assert rc == 0 and out == ""
        rc, out = _run_main(
            monkeypatch, _payload('git commit -m "s" -- shared.py', stranger, "toolu_stranger"), _ENFORCE
        )
        assert rc == 0 and out == ""

    def test_a_pathspec_typed_from_a_subdirectory_contests_the_root_relative_one(
        self, sandbox, monkeypatch, main_and_lane
    ):
        """pkg/x.py typed from the lane root and x.py typed from main/pkg are
        the same file; the key is repo-relative, not cwd-relative."""
        main, lane = main_and_lane
        rc, out = _run_main(
            monkeypatch, _payload('git commit -m "l" -- pkg/x.py', lane, "toolu_lane"), _ENFORCE
        )
        assert rc == 0 and out == ""
        rc, out = _run_main(
            monkeypatch, _payload('git commit -m "m" -- x.py', main / "pkg", "toolu_main"), _ENFORCE
        )
        assert _is_deny(out)

    def test_a_same_named_file_in_a_different_directory_does_not_contest(
        self, sandbox, monkeypatch, main_and_lane
    ):
        """x.py typed inside lane/pkg must NOT collide with a root x.py claim."""
        main, lane = main_and_lane
        (main / "x.py").write_text("0\n")
        _git(main, "add", "x.py")
        _git(main, "commit", "-q", "-m", "root x")
        rc, out = _run_main(
            monkeypatch, _payload('git commit -m "m" -- x.py', main, "toolu_main"), _ENFORCE
        )
        assert rc == 0 and out == ""
        rc, out = _run_main(
            monkeypatch, _payload('git commit -m "l" -- x.py', lane / "pkg", "toolu_lane"), _ENFORCE
        )
        assert rc == 0 and out == ""

    def test_release_by_the_call_id_frees_the_file_for_the_other_worktree(
        self, sandbox, monkeypatch, main_and_lane
    ):
        main, lane = main_and_lane
        rc, out = _run_main(
            monkeypatch, _payload('git commit -m "l" -- shared.py', lane, "toolu_lane"), _ENFORCE
        )
        assert rc == 0 and out == ""
        fc.release_claim(str(sandbox.file_claims_dir), "toolu_lane")
        rc, out = _run_main(
            monkeypatch, _payload('git commit -m "m" -- shared.py', main, "toolu_main"), _ENFORCE
        )
        assert rc == 0 and out == ""

    def test_the_review_ledger_path_shape_is_untouched(self, sandbox, monkeypatch, main_and_lane):
        """The key lives only in the claim record: the shared overlap rule
        (reused by record_review.derive_review_round) still sees plain
        repo-relative strings for plain repo-relative inputs."""
        assert fc.paths_overlap({"pkg"}, {"pkg/x.py"})
        assert fc.normalize_path("./pkg/x.py/") == "pkg/x.py"

    def test_non_repo_cwd_keeps_bare_path_claims(self, sandbox, monkeypatch, tmp_path):
        plain = tmp_path / "plain"
        plain.mkdir()
        monkeypatch.setattr(ptb.css, "read_staged_paths", lambda _w: [])
        rc, out = _run_main(
            monkeypatch, _payload('git commit -m "x" -- a.py', plain, "toolu_plain"), _ENFORCE
        )
        assert rc == 0 and out == ""
        live = fc.read_live_claims(str(sandbox.file_claims_dir), 300)
        assert live[0]["paths"] == ["a.py"]

    def test_log_only_mode_logs_would_wait_with_readable_paths(self, sandbox, monkeypatch, main_and_lane):
        main, lane = main_and_lane
        rc, out = _run_main(
            monkeypatch, _payload('git commit -m "l" -- shared.py', lane, "toolu_lane"), {}
        )
        assert rc == 0 and out == ""
        rc, out = _run_main(
            monkeypatch, _payload('git commit -m "m" -- shared.py', main, "toolu_main"), {}
        )
        assert rc == 0 and out == ""  # log-only never blocks
        rows = [
            json.loads(line)
            for line in (sandbox.enforcement_dir / "log.jsonl").read_text().splitlines()
            if line.strip()
        ]
        waits = [r for r in rows if r.get("decision") == "would-wait" or r.get("reason") == "would-wait"]
        assert waits, rows
        assert waits[-1]["paths"] == ["shared.py"]

    def test_a_directory_claim_in_one_worktree_contests_a_file_inside_it(
        self, sandbox, monkeypatch, main_and_lane
    ):
        """The deny names the contested path, not the mutex: the per-worktree
        mutex tokens differ, so only the directory-prefix overlap blocks."""
        main, lane = main_and_lane
        rc, out = _run_main(
            monkeypatch, _payload('git commit -m "l" -- pkg', lane, "toolu_lane"), _ENFORCE
        )
        assert rc == 0 and out == ""
        rc, out = _run_main(
            monkeypatch, _payload('git commit -m "m" -- pkg/x.py', main, "toolu_main"), _ENFORCE
        )
        assert _is_deny(out)
        msg = json.loads(out)["systemMessage"]
        assert "contested-paths" in msg and "commit-in-flight" not in msg
        assert "pkg" in msg


# ===========================================================================
# _claim_target_keys: the staged-index half and the fallbacks (round 1 rework).
# ===========================================================================


class TestClaimTargetKeys:
    def _keys(self, command, where, repo_root, targets=None):
        ev = _payload(command, where, "toolu_keys")
        if targets is None:
            targets = ptb._commit_target_paths(ev, command, str(where))
        return ptb._claim_target_keys(ev, command, str(where), targets, repo_root)

    def test_a_pathspec_less_commit_keys_every_staged_index_path(self, main_and_lane):
        """The staged-index half: `git commit` with no pathspec commits the
        whole index, so the claim covers the staged file, keyed to the common
        dir and relative to the worktree toplevel (also from a subdirectory)."""
        main, lane = main_and_lane
        (lane / "other.py").write_text("1\n")
        (lane / "pkg" / "x.py").write_text("1\n")
        _git(lane, "add", "other.py", "pkg/x.py")
        common = _lib.git_common_dir(str(lane))
        want = sorted([fc.claim_key(common, "other.py"), fc.claim_key(common, "pkg/x.py")])
        assert sorted(self._keys('git commit -m "x"', lane, str(lane))) == want
        # Same index, command typed from inside pkg/: still toplevel-relative.
        assert sorted(self._keys('git commit -m "x"', lane / "pkg", str(lane))) == want

    def test_include_flag_keys_the_pathspec_and_the_staged_index(self, main_and_lane):
        """`-i -- shared.py` commits shared.py plus the whole index: both halves
        are keyed, each in its own coordinate frame."""
        main, lane = main_and_lane
        (lane / "pkg" / "x.py").write_text("1\n")
        _git(lane, "add", "pkg/x.py")
        common = _lib.git_common_dir(str(lane))
        keys = self._keys('git commit -i -m "x" -- shared.py', lane, str(lane))
        assert sorted(keys) == sorted([fc.claim_key(common, "shared.py"), fc.claim_key(common, "pkg/x.py")])

    def test_a_staged_file_in_one_worktree_contests_a_pathspec_commit_in_another(self, main_and_lane):
        """The case that matters: lane A's pathspec-less commit holds a file only
        through its index; main committing that file by pathspec must contest."""
        main, lane = main_and_lane
        (lane / "other.py").write_text("1\n")
        _git(lane, "add", "other.py")
        lane_keys = self._keys('git commit -m "l"', lane, str(lane))
        main_keys = self._keys('git commit -m "m" -- other.py', main, str(main))
        assert fc.paths_overlap(set(lane_keys), set(main_keys))

    def test_unresolved_common_dir_falls_back_to_bare_targets(self, monkeypatch, main_and_lane):
        """repo_root resolved but git_common_dir returns "": the bare targets are
        claimed (not dropped), and a bare claim does NOT overlap a keyed one.
        That is the documented limit of the fallback, pinned here so a change
        to it is a deliberate one."""
        main, lane = main_and_lane
        keyed = self._keys('git commit -m "m" -- shared.py', main, str(main))
        monkeypatch.setattr(_lib, "git_common_dir", lambda _where: "")
        bare = self._keys('git commit -m "l" -- shared.py', lane, str(lane))
        assert bare == ["shared.py"]
        assert keyed and keyed != bare
        assert not fc.paths_overlap(set(bare), set(keyed))
        assert fc.paths_overlap(set(bare), {"shared.py"})

    def test_unresolved_common_dir_does_not_call_the_path_resolver(self, monkeypatch, main_and_lane):
        main, lane = main_and_lane
        monkeypatch.setattr(_lib, "git_common_dir", lambda _where: "")

        def boom(*_a, **_k):
            raise AssertionError("no common dir means nothing to key")

        monkeypatch.setattr(ptb, "_review_target_paths", boom)
        assert self._keys("git commit -m x -- a.py", lane, str(lane), targets=["a.py"]) == ["a.py"]

    def test_an_exception_while_keying_falls_back_to_the_bare_targets(self, monkeypatch, main_and_lane):
        main, lane = main_and_lane

        def boom(*_a, **_k):
            raise RuntimeError("resolver blew up")

        monkeypatch.setattr(ptb, "_review_target_paths", boom)
        assert self._keys("git commit -m x -- a.py b.py", lane, str(lane), targets=["a.py", "b.py"]) == [
            "a.py",
            "b.py",
        ]
        assert self._keys("git commit -m x", lane, str(lane), targets=[]) == []

    def test_an_exception_from_git_common_dir_falls_back_to_the_bare_targets(self, monkeypatch, main_and_lane):
        main, lane = main_and_lane

        def boom(_where):
            raise OSError("git vanished")

        monkeypatch.setattr(_lib, "git_common_dir", boom)
        assert self._keys("git commit -m x -- a.py", lane, str(lane), targets=["a.py"]) == ["a.py"]

    def test_the_fallback_returns_a_copy_the_caller_may_extend(self, monkeypatch, main_and_lane):
        """The caller appends the mutex token to the result: it must never be
        the caller's own `targets` list."""
        main, lane = main_and_lane
        monkeypatch.setattr(_lib, "git_common_dir", lambda _where: "")
        targets = ["a.py"]
        out = self._keys("git commit -m x -- a.py", lane, str(lane), targets=targets)
        out.append("extra")
        assert targets == ["a.py"]


# ===========================================================================
# CLI: what a lane land passes to `claim-check` so it contests a hooked commit.
# ===========================================================================


class TestClaimKeyCli:
    def test_claim_key_prints_one_key_per_path(self, main_and_lane, capsys):
        main, lane = main_and_lane
        rc = fc.main(["claim-key", str(lane), "shared.py", "pkg/x.py"])
        assert rc == 0
        common = os.path.realpath(str(main / ".git"))
        assert capsys.readouterr().out.splitlines() == [
            fc.claim_key(common, "shared.py"),
            fc.claim_key(common, "pkg/x.py"),
        ]

    def test_claim_key_collapses_dot_dot_and_dot_segments(self, main_and_lane, capsys):
        """N4: `pkg/../shared.py` and `./pkg//x.py` must print the same key as `shared.py` / `pkg/x.py`."""
        main, lane = main_and_lane
        assert fc.main(["claim-key", str(lane), "pkg/../shared.py", "./pkg//x.py"]) == 0
        common = os.path.realpath(str(main / ".git"))
        assert capsys.readouterr().out.splitlines() == [
            fc.claim_key(common, "shared.py"),
            fc.claim_key(common, "pkg/x.py"),
        ]

    @pytest.mark.parametrize("bad", ["../outside.py", "pkg/../../outside.py", "..", ".", "/abs/path.py"])
    def test_claim_key_refuses_a_path_that_is_not_inside_the_repo(self, main_and_lane, capsys, bad):
        _main, lane = main_and_lane
        assert fc.main(["claim-key", str(lane), "shared.py", bad]) == 2
        assert capsys.readouterr().out == ""  # no half list on stdout for lane.sh to pass on

    def test_an_inherited_git_dir_does_not_change_the_identity(self, main_and_lane, monkeypatch):
        """N3: `claim-key` runs from lane.sh, which may inherit GIT_DIR / GIT_COMMON_DIR."""
        main, lane = main_and_lane
        want = _lib.git_common_dir(str(lane))
        assert want == os.path.realpath(str(main / ".git"))
        monkeypatch.setenv("GIT_DIR", str(main.parent / "no-such-repo" / ".git"))
        monkeypatch.setenv("GIT_COMMON_DIR", str(main.parent / "no-such-repo" / ".git"))
        assert _lib.git_common_dir(str(lane)) == want

    def test_claim_key_resolves_a_symlinked_directory_the_way_the_commit_hook_keys_it(
        self, main_and_lane, capsys
    ):
        """TA nit 6: the hook's key comes from `precommit_review_gate.normalize_paths` (directory part
        realpath'd), so a path typed through a symlink inside the repo must key identically here."""
        import precommit_review_gate as prg

        main, lane = main_and_lane
        (lane / "pkg").mkdir(exist_ok=True)
        os.symlink("pkg", lane / "link")
        top = os.path.realpath(str(lane))
        want_rel = prg.normalize_paths(top, top, ["link/x.py"])[0]
        assert want_rel == "pkg/x.py"
        assert fc.main(["claim-key", str(lane), "link/x.py"]) == 0
        common = os.path.realpath(str(main / ".git"))
        assert capsys.readouterr().out.splitlines() == [fc.claim_key(common, want_rel)]

    def test_claim_key_refuses_a_symlinked_directory_that_leaves_the_repo(self, main_and_lane, capsys):
        main, lane = main_and_lane
        os.symlink(str(main.parent), lane / "escape")
        assert fc.main(["claim-key", str(lane), "escape/x.py"]) == 2
        assert capsys.readouterr().out == ""

    def test_claim_key_from_a_non_repo_fails(self, tmp_path, capsys):
        assert fc.main(["claim-key", str(tmp_path), "a.py"]) == 1

    def test_a_land_claim_contests_a_hooked_commit_on_the_same_file(
        self, sandbox, monkeypatch, main_and_lane
    ):
        main, lane = main_and_lane
        key = fc.claim_key(_lib.git_common_dir(str(main)), "shared.py")
        claimed, _ = fc.try_claim_paths(
            str(sandbox.file_claims_dir), 300, "lane-land", [key], lock_timeout=1.0
        )
        assert claimed
        rc, out = _run_main(
            monkeypatch, _payload('git commit -m "l" -- shared.py', lane, "toolu_lane"), _ENFORCE
        )
        assert _is_deny(out)
        assert "lane-land" in json.loads(out)["systemMessage"]


# ===========================================================================
# The layout lane.sh creates: lanes nested under <repo>/.claude/worktrees/.
# The commit-mutex token is the worktree toplevel, and file_claims.paths_overlap
# is prefix-aware for mutex tokens too, so the MAIN tree's token is a prefix of
# every nested lane's token (gate 4's documented behaviour, B-4.2-1).
# ===========================================================================


class TestNestedLaneLayout:
    def test_a_main_tree_commit_of_a_disjoint_file_is_denied_while_a_nested_lane_commit_is_in_flight(
        self, sandbox, monkeypatch, main_and_nested_lanes
    ):
        main, lane_a, _lane_b = main_and_nested_lanes
        rc, out = _run_main(
            monkeypatch, _payload('git commit -m "l" -- shared.py', lane_a, "toolu_lane"), _ENFORCE
        )
        assert rc == 0 and out == ""
        rc, out = _run_main(
            monkeypatch, _payload('git commit -m "m" -- other.py', main, "toolu_main"), _ENFORCE
        )
        assert _is_deny(out)
        msg = json.loads(out)["systemMessage"]
        assert "commit-in-flight" in msg
        assert "contested-paths" not in msg

    def test_the_prefix_contest_is_symmetric_a_nested_lane_commit_waits_for_a_main_tree_commit(
        self, sandbox, monkeypatch, main_and_nested_lanes
    ):
        main, lane_a, _lane_b = main_and_nested_lanes
        rc, out = _run_main(
            monkeypatch, _payload('git commit -m "m" -- other.py', main, "toolu_main"), _ENFORCE
        )
        assert rc == 0 and out == ""
        rc, out = _run_main(
            monkeypatch, _payload('git commit -m "l" -- shared.py', lane_a, "toolu_lane"), _ENFORCE
        )
        assert _is_deny(out)
        assert "commit-in-flight" in json.loads(out)["systemMessage"]

    def test_two_nested_lanes_committing_disjoint_files_commit_in_parallel(
        self, sandbox, monkeypatch, main_and_nested_lanes
    ):
        _main, lane_a, lane_b = main_and_nested_lanes
        rc, out = _run_main(
            monkeypatch, _payload('git commit -m "a" -- shared.py', lane_a, "toolu_a"), _ENFORCE
        )
        assert rc == 0 and out == ""
        rc, out = _run_main(
            monkeypatch, _payload('git commit -m "b" -- other.py', lane_b, "toolu_b"), _ENFORCE
        )
        assert rc == 0 and out == ""

    def test_main_tree_and_a_nested_lane_on_the_same_file_are_denied_as_contested_paths(
        self, sandbox, monkeypatch, main_and_nested_lanes
    ):
        main, lane_a, _lane_b = main_and_nested_lanes
        rc, out = _run_main(
            monkeypatch, _payload('git commit -m "l" -- shared.py', lane_a, "toolu_lane"), _ENFORCE
        )
        assert rc == 0 and out == ""
        rc, out = _run_main(
            monkeypatch, _payload('git commit -m "m" -- shared.py', main, "toolu_main"), _ENFORCE
        )
        assert _is_deny(out)
        msg = json.loads(out)["systemMessage"]
        assert "contested-paths" in msg
        assert "shared.py" in msg
        assert "toolu_lane" in msg

    def test_two_nested_lanes_on_the_same_file_are_denied_as_contested_paths(
        self, sandbox, monkeypatch, main_and_nested_lanes
    ):
        _main, lane_a, lane_b = main_and_nested_lanes
        rc, out = _run_main(
            monkeypatch, _payload('git commit -m "a" -- shared.py', lane_a, "toolu_a"), _ENFORCE
        )
        assert rc == 0 and out == ""
        rc, out = _run_main(
            monkeypatch, _payload('git commit -m "b" -- shared.py', lane_b, "toolu_b"), _ENFORCE
        )
        assert _is_deny(out)
        assert "contested-paths" in json.loads(out)["systemMessage"]

    def test_the_mutex_off_lever_lets_main_and_a_nested_lane_commit_disjoint_files(
        self, sandbox, monkeypatch, main_and_nested_lanes
    ):
        main, lane_a, _lane_b = main_and_nested_lanes
        env = {**_ENFORCE, "CSA_NO_COMMIT_MUTEX": "1"}
        rc, out = _run_main(
            monkeypatch, _payload('git commit -m "l" -- shared.py', lane_a, "toolu_lane"), env
        )
        assert rc == 0 and out == ""
        rc, out = _run_main(
            monkeypatch, _payload('git commit -m "m" -- other.py', main, "toolu_main"), env
        )
        assert rc == 0 and out == ""
