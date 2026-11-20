"""Tests for the B12 changes to hooks/record_review.py (context prefix diet phase 2).

Spec (plan context_prefix_diet_phase2_2026-10-21.md, B12 / section 5):
  * stdin is read only when it is a pipe/socket that actually carries data; an idle,
    never-closed pipe (the agent Bash tool's stdin) must not hang the recorder;
  * a review is never recorded under the digest of EMPTY content -- it is refused with a
    clear message and nothing is written;
  * the commit-train rules agents kept re-learning from memory notes are printed where
    they are needed: new files are staged BEFORE recording, and the commit is a bare
    `git commit -F <msgfile> -- <literal paths>` limited in paths and top-level dirs.

Every refusal test is paired with a test that the user can recover and reach the intended
state (the same call with real content records).
"""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import threading

import pytest

import _identity_fixtures as fx
import precommit_review_gate as prg
import record_review as rr


def _git(repo, *args):
    env = dict(os.environ)
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    env["GIT_TERMINAL_PROMPT"] = "0"
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        timeout=30,
        env=env,
        check=True,
    )


@pytest.fixture
def repo(tmp_path):
    """A real repo with one commit, then a pending edit to `a.py`."""
    r = tmp_path / "r"
    r.mkdir()
    _git(r, "init", "-q", "-b", "main")
    _git(r, "config", "user.email", "t@example.com")
    _git(r, "config", "user.name", "t")
    (r / "a.py").write_text("value = 1\n")
    _git(r, "add", "a.py")
    _git(r, "commit", "-q", "-m", "base", "--", "a.py")
    (r / "a.py").write_text("value = 2\n")
    return r


def _record(repo_path, *extra):
    """Run record_review in-process with enforcement ON so it really writes."""
    os.environ["CSA_ENFORCE"] = "1"
    try:
        return rr.main([str(rr.__file__), str(repo_path), *extra])
    finally:
        os.environ.pop("CSA_ENFORCE", None)


@pytest.fixture(autouse=True)
def _no_stdin(monkeypatch):
    monkeypatch.setattr("sys.stdin", io.StringIO(""))


# ---------------------------------------------------------------------------
# stdin guard, unit level (real OS pipes)
# ---------------------------------------------------------------------------


@pytest.fixture
def pipe_stdin(monkeypatch):
    """sys.stdin is the read end of a real pipe; yields the write fd (closed on teardown)."""
    r, w = os.pipe()
    stream = os.fdopen(r, "r")
    monkeypatch.setattr(sys, "stdin", stream)
    monkeypatch.setattr(rr, "_STDIN_FIRST_WAIT_S", 0.1)
    monkeypatch.setattr(rr, "_STDIN_IDLE_WAIT_S", 0.1)
    state = {"w": w}
    yield state
    for fd in (state.get("w"),):
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
    stream.close()


def _read_with_deadline(seconds: float = 5.0) -> dict:
    """Call the guarded reader on a daemon thread so a regression to a blocking read FAILS the
    test instead of hanging the whole suite."""
    box: dict = {}
    th = threading.Thread(target=lambda: box.setdefault("v", rr._read_event_guarded()), daemon=True)
    th.start()
    th.join(timeout=seconds)
    if th.is_alive():
        pytest.fail(f"_read_event_guarded did not return within {seconds}s (blocking stdin read)")
    return box["v"]


def test_idle_open_pipe_returns_empty_without_hanging(pipe_stdin):
    assert _read_with_deadline() == {}


def test_pipe_payload_with_eof_is_parsed(pipe_stdin):
    os.write(pipe_stdin["w"], json.dumps({"cwd": "/x", "clean": True}).encode())
    os.close(pipe_stdin["w"])
    pipe_stdin["w"] = None
    assert rr._read_event_guarded() == {"cwd": "/x", "clean": True}


def test_pipe_payload_whose_writer_never_closes_is_still_returned(pipe_stdin):
    """Recoverability: data on an open pipe is honoured -- the guard ends at the idle gap, it
    does not discard a payload just because EOF never arrives."""
    os.write(pipe_stdin["w"], json.dumps({"cwd": "/y"}).encode())
    assert _read_with_deadline() == {"cwd": "/y"}


def _flood_json(fd: int, pad: int) -> threading.Thread:
    """Write one VALID json object of roughly `pad` bytes into the pipe, then close it."""
    body = json.dumps({"cwd": "/big", "pad": "y" * pad}).encode()

    def _go() -> None:
        try:
            view = memoryview(body)
            while view:
                view = view[os.write(fd, view[:65536]):]
        except OSError:
            pass  # the reader stopped at the cap
        finally:
            try:
                os.close(fd)
            except OSError:
                pass

    th = threading.Thread(target=_go, daemon=True)
    th.start()
    return th


def test_payload_beyond_the_buffer_cap_is_ignored_not_buffered(pipe_stdin, monkeypatch):
    """A valid object larger than the cap is dropped (the run falls back to argv/cwd): the
    recorder never buffers an unbounded stdin."""
    monkeypatch.setattr(rr, "_STDIN_MAX_BYTES", 64 * 1024)
    th = _flood_json(pipe_stdin["w"], 300 * 1024)
    pipe_stdin["w"] = None
    assert _read_with_deadline() == {}
    sys.stdin.close()  # unblock the writer, which stalls on the full pipe once we stop reading
    th.join(timeout=5)
    assert not th.is_alive()


def test_the_same_payload_under_the_cap_is_parsed(pipe_stdin, monkeypatch):
    monkeypatch.setattr(rr, "_STDIN_MAX_BYTES", 1024 * 1024)
    th = _flood_json(pipe_stdin["w"], 300 * 1024)
    pipe_stdin["w"] = None
    got = rr._read_event_guarded()
    th.join(timeout=5)
    assert got["cwd"] == "/big" and len(got["pad"]) == 300 * 1024


@pytest.mark.parametrize("payload", [b"not json", b"[1, 2]", b'"str"', b"\xff\xfe"])
def test_unusable_pipe_payload_is_an_empty_event(pipe_stdin, payload):
    os.write(pipe_stdin["w"], payload)
    os.close(pipe_stdin["w"])
    pipe_stdin["w"] = None
    assert rr._read_event_guarded() == {}


def test_dev_null_stdin_is_an_empty_event(monkeypatch):
    with open(os.devnull) as fh:
        monkeypatch.setattr(sys, "stdin", fh)
        assert rr._read_event_guarded() == {}


def test_regular_file_stdin_is_parsed(monkeypatch, tmp_path):
    f = tmp_path / "ev.json"
    f.write_text(json.dumps({"cwd": "/z"}))
    with open(f) as fh:
        monkeypatch.setattr(sys, "stdin", fh)
        assert rr._read_event_guarded() == {"cwd": "/z"}


def test_in_memory_stream_uses_the_shared_reader(monkeypatch):
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"cwd": "/m"})))
    assert rr._read_event_guarded() == {"cwd": "/m"}


# ---------------------------------------------------------------------------
# stdin guard, end to end (real child process, real never-closed pipe)
# ---------------------------------------------------------------------------


def _bound(sandbox, repo) -> list[str]:
    """The reviewer identity a child process cites (OtherApp #nnnn): a real bound reviewer for
    the key of a.py's pending change, with HOME (inherited by the child) at the sandbox."""
    key = prg.pending_key(str(repo), str(repo), ["a.py"])
    return fx.bound_reviewer(sandbox.home, key).argv


def _child_env() -> dict:
    env = {k: v for k, v in os.environ.items() if not k.startswith("CSA_")}
    env["CSA_ENFORCE"] = "1"
    return env


def test_cli_with_an_open_idle_stdin_pipe_does_not_hang_and_records(sandbox, repo):
    """The 2026-10-17 hang: stdin is a pipe the harness never closes. Before the fix this
    process blocked in sys.stdin.read() forever (measured 15 minutes)."""
    p = subprocess.Popen(
        [sys.executable, rr.__file__, str(repo), "--pre-commit", "--clean", "--paths", "a.py", *_bound(sandbox, repo)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=_child_env(),
        text=True,
    )
    try:
        try:
            rc = p.wait(timeout=30)
        except subprocess.TimeoutExpired:
            p.kill()
            pytest.fail("record_review.py hung on an open, idle stdin pipe")
        out = p.stdout.read()
    finally:
        p.stdin.close()
        p.stdout.close()
        p.stderr.close()
    assert rc == 0, out
    assert "recorded review of HEAD" in out
    assert sandbox.last_reviewed.exists()
    assert "precommit:" in sandbox.last_reviewed.read_text()


def test_cli_piped_payload_cwd_is_still_honoured(sandbox, repo, tmp_path):
    """Recoverability partner of the idle-pipe test: the documented
    `echo '{"cwd":...}' | record_review.py` convention keeps working."""
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    proc = subprocess.run(
        [sys.executable, rr.__file__, "--pre-commit", "--clean", "--paths", "a.py", *_bound(sandbox, repo)],
        input=json.dumps({"cwd": str(repo)}),
        capture_output=True,
        text=True,
        timeout=30,
        env=_child_env(),
        cwd=str(elsewhere),
    )
    assert proc.returncode == 0, proc.stderr
    assert "recorded review of HEAD" in proc.stdout
    ledger = sandbox.last_reviewed.read_text()
    assert os.path.realpath(repo) in ledger or str(repo) in ledger
    assert "precommit:" in ledger


def test_cli_dev_null_stdin_still_works(sandbox, repo):
    proc = subprocess.run(
        [sys.executable, rr.__file__, str(repo), "--pre-commit", "--clean", "--paths", "a.py", *_bound(sandbox, repo)],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=30,
        env=_child_env(),
    )
    assert proc.returncode == 0, proc.stderr
    assert "recorded review of HEAD" in proc.stdout


# ---------------------------------------------------------------------------
# empty-digest refusal
# ---------------------------------------------------------------------------


def _empty_key() -> str:
    return prg.PRECOMMIT_PREFIX + prg.digest_of("")


@pytest.mark.parametrize(
    "key",
    [None, "", "precommit:", "precommit:   ", "precommit:" + prg.digest_of("")],
)
def test_empty_digest_keys_are_detected(key):
    assert rr._is_empty_digest_key(key) is True


@pytest.mark.parametrize(
    "key",
    [prg.PRECOMMIT_PREFIX + prg.digest_of("value = 2\n"), "0123456789abcdef0123456789abcdef01234567"],
)
def test_real_keys_are_not_empty_digests(key):
    assert rr._is_empty_digest_key(key) is False


@pytest.mark.parametrize("bad", ["precommit:", "precommit:" + prg.digest_of(""), "precommit:  "])
def test_pre_commit_refuses_an_empty_digest_and_records_nothing(sandbox, repo, capsys, monkeypatch, bad):
    monkeypatch.setattr(prg, "pending_key", lambda *a, **k: bad)
    assert _record(repo, "--pre-commit", "--clean", "--paths", "a.py") == 0
    out = capsys.readouterr().out
    assert "REFUSED" in out
    assert "EMPTY content" in out
    assert "Nothing recorded" in out
    assert not sandbox.last_reviewed.exists() or sandbox.last_reviewed.read_text() == ""


def test_pre_commit_empty_digest_refusal_is_recoverable_with_real_content(sandbox, repo, capsys, monkeypatch):
    real = prg.pending_key
    monkeypatch.setattr(prg, "pending_key", lambda *a, **k: _empty_key())
    _record(repo, "--pre-commit", "--clean", "--paths", "a.py")
    assert "REFUSED" in capsys.readouterr().out
    monkeypatch.setattr(prg, "pending_key", real)
    assert _record(repo, "--pre-commit", "--clean", "--paths", "a.py") == 0
    assert "recorded review of HEAD" in capsys.readouterr().out
    key = real(_git(repo, "rev-parse", "--show-toplevel").stdout.strip(), str(repo), ["a.py"])
    assert key in sandbox.last_reviewed.read_text()


def test_no_pending_change_message_names_the_quoting_trap(sandbox, repo, capsys):
    _record(repo, "--pre-commit", "--clean", "--paths", "nonexistent.py")
    out = capsys.readouterr().out
    assert "nothing to review" in out
    assert "no pending change vs HEAD" in out
    assert "unquoted zsh variable" in out
    assert not sandbox.last_reviewed.exists() or sandbox.last_reviewed.read_text() == ""


def test_rekey_onto_an_empty_digest_is_refused_and_recoverable(sandbox, repo, capsys, monkeypatch):
    (repo / "new_module.py").write_text("def thing():\n    return 1\n")
    root = _git(repo, "rev-parse", "--show-toplevel").stdout.strip()
    prior_key = prg.pending_key(root, str(repo), ["new_module.py"])
    _record(repo, "--pre-commit", "--clean", "--paths", "new_module.py")
    _git(repo, "add", "new_module.py")
    capsys.readouterr()
    before = sandbox.last_reviewed.read_text()

    real = prg.rekey_digest_if_only_untracked_became_staged
    monkeypatch.setattr(
        prg, "rekey_digest_if_only_untracked_became_staged", lambda *a, **k: _empty_key()
    )
    assert _record(repo, "--rekey", prior_key, "--paths", "new_module.py") == 0
    out = capsys.readouterr().out
    assert "--rekey REFUSED" in out and "EMPTY content" in out
    assert sandbox.last_reviewed.read_text() == before

    monkeypatch.setattr(prg, "rekey_digest_if_only_untracked_became_staged", real)
    assert _record(repo, "--rekey", prior_key, "--paths", "new_module.py") == 0
    assert "REFUSED" not in capsys.readouterr().out
    assert sandbox.last_reviewed.read_text() != before


# ---------------------------------------------------------------------------
# commit-train rules printed where they are needed
# ---------------------------------------------------------------------------


def test_clean_pre_commit_record_prints_the_commit_rules(sandbox, repo, capsys):
    assert _record(repo, "--pre-commit", "--clean", "--paths", "a.py") == 0
    out = capsys.readouterr().out
    assert "recorded review of HEAD" in out
    assert "git commit -F <msgfile> -- <literal paths>" in out
    assert "OWN call" in out
    assert "30 paths and 3 top-level dirs" in out


def test_the_stated_limits_match_the_gate_that_enforces_them():
    import check_staged_scope as css

    assert css.DEFAULT_MAX_FILES == 30
    assert css.DEFAULT_MAX_TOP_DIRS == 4  # the text says 3: one under the cap, by design
    assert "30 paths" in rr._COMMIT_NEXT_STEP


def test_blockers_record_does_not_print_the_commit_rules(sandbox, repo, capsys):
    assert _record(repo, "--pre-commit", "--blockers", "2", "--paths", "a.py") == 0
    out = capsys.readouterr().out
    assert "recorded review of HEAD" in out
    assert "git commit -F" not in out


def test_head_mode_record_does_not_print_the_commit_rules(sandbox, repo, capsys):
    (repo / "a.py").write_text("value = 1\n")  # clean tree; plain HEAD record
    assert _record(repo, "--clean") == 0
    assert "git commit -F" not in capsys.readouterr().out


def test_an_update_to_clean_prints_the_commit_rules(sandbox, repo, capsys):
    _record(repo, "--pre-commit", "--blockers", "1", "--paths", "a.py")
    capsys.readouterr()
    assert _record(repo, "--pre-commit", "--clean", "--paths", "a.py") == 0
    out = capsys.readouterr().out
    assert "updated review outcome" in out
    assert "git commit -F" in out


def test_log_only_mode_prints_no_commit_rules(sandbox, repo, capsys):
    assert rr.main([str(rr.__file__), str(repo), "--pre-commit", "--clean", "--paths", "a.py"]) == 1
    cap = capsys.readouterr()
    assert "git commit -F" not in cap.out
    assert "NOT recorded" in cap.err


# ---------------------------------------------------------------------------
# untracked-file ordering note
# ---------------------------------------------------------------------------


def test_untracked_file_in_paths_prints_the_stage_first_note_and_still_records(sandbox, repo, capsys):
    (repo / "brand_new.py").write_text("x = 1\n")
    assert _record(repo, "--pre-commit", "--clean", "--paths", "a.py", "brand_new.py") == 0
    out = capsys.readouterr().out
    assert "NOTE -- untracked file(s) in --paths ('brand_new.py')" in out
    assert "`git add` new files BEFORE recording" in out
    assert "recorded review of HEAD" in out  # a note, never a refusal


def test_no_stage_first_note_for_tracked_or_staged_paths(sandbox, repo, capsys):
    _record(repo, "--pre-commit", "--clean", "--paths", "a.py")
    assert "untracked file(s)" not in capsys.readouterr().out
    (repo / "brand_new.py").write_text("x = 1\n")
    _git(repo, "add", "brand_new.py")
    _record(repo, "--pre-commit", "--clean", "--paths", "a.py", "brand_new.py")
    assert "untracked file(s)" not in capsys.readouterr().out


def test_the_stage_first_note_truncates_a_long_list(sandbox, repo, capsys):
    names = [f"n{i}.py" for i in range(5)]
    for n in names:
        (repo / n).write_text("x = 1\n")
    _record(repo, "--pre-commit", "--clean", "--paths", *names)
    out = capsys.readouterr().out
    assert "and 2 more" in out
