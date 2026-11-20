"""Hermetic tests for hooks/scratchpad_mirror.py (roots redirected to tmp dirs)."""

from __future__ import annotations

import io
import json
import os
import sys
import time

import pytest

_HOOKS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _HOOKS)
import scratchpad_mirror as sm  # noqa: E402

SID = "0a1b2c3d-1111-2222-3333-444455556666"
# Real harness convention (observed under /private/tmp/claude-501 and ~/.claude/projects):
# '/' and '.' both become '-'. Hard-coded, NOT computed by the module under test.
OWNER_ENC = "-Users-x--claude-worktrees-lane1"  # session started in /Users/x/.claude/worktrees/lane1
CWD = "/somewhere/else/entirely"  # payload cwd differs from the scratchpad owner (after a cd)


@pytest.fixture
def roots(tmp_path, monkeypatch):
    t, m = tmp_path / "tmp", tmp_path / "mirror"
    t.mkdir()
    monkeypatch.setenv("CLAUDE_SCRATCH_TMP_ROOT", str(t))
    monkeypatch.setenv("CLAUDE_SCRATCH_MIRROR_ROOT", str(m))
    monkeypatch.setenv("CLAUDE_SCRATCH_SKIP_TMUTIL", "1")
    monkeypatch.delenv("CLAUDE_SCRATCHPAD_DIR", raising=False)
    pad = t / OWNER_ENC / SID / "scratchpad"
    pad.mkdir(parents=True)
    mpad = m / OWNER_ENC / SID / "scratchpad"
    return pad, mpad, t, m


def run(mode, event="PostToolUse", capsys=None, monkeypatch=None, **extra):
    payload = {"session_id": SID, "cwd": CWD, "hook_event_name": event, **extra}
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(payload)))
    rc = sm.main(["x", mode])
    return rc, capsys.readouterr().out


def test_mirror_copies_new_and_updated_file(roots, capsys, monkeypatch):
    pad, mpad, _, _ = roots
    (pad / "a.md").write_text("one")
    run("mirror", "Stop", capsys, monkeypatch)
    assert (mpad / "a.md").read_text() == "one"
    (pad / "a.md").write_text("two-longer")
    run("mirror", "Stop", capsys, monkeypatch)
    assert (mpad / "a.md").read_text() == "two-longer"


def test_mirror_never_deletes_vanished_source_file(roots, capsys, monkeypatch):
    """Red if the rsync cmd in mirror() gains '--delete'."""
    pad, mpad, _, _ = roots
    (pad / "keep.md").write_text("x")
    run("mirror", "Stop", capsys, monkeypatch)
    (pad / "keep.md").unlink()
    run("mirror", "Stop", capsys, monkeypatch)
    assert (mpad / "keep.md").read_text() == "x"


def test_throttle_skips_but_stop_events_always_mirror(roots, capsys, monkeypatch):
    pad, mpad, _, _ = roots
    (pad / "a").write_text("1")
    run("mirror", "PostToolUse", capsys, monkeypatch)
    (pad / "b").write_text("2")
    run("mirror", "PostToolUse", capsys, monkeypatch)
    assert not (mpad / "b").exists()
    run("mirror", "SubagentStop", capsys, monkeypatch)
    assert (mpad / "b").exists()
    (pad / "c").write_text("3")
    run("mirror", "Stop", capsys, monkeypatch)
    assert (mpad / "c").exists()
    # after the window elapses a normal event mirrors again
    stamp = mpad.parent / sm.STAMP_NAME
    old = time.time() - 60
    os.utime(stamp, (old, old))
    (pad / "d").write_text("4")
    run("mirror", "PostToolUse", capsys, monkeypatch)
    assert (mpad / "d").exists()


def test_files_over_50mb_are_skipped(roots, capsys, monkeypatch):
    pad, mpad, _, _ = roots
    with open(pad / "big.bin", "wb") as fh:
        fh.truncate(51 * 1024 * 1024)
    (pad / "small.txt").write_text("ok")
    run("mirror", "Stop", capsys, monkeypatch)
    assert (mpad / "small.txt").exists()
    assert not (mpad / "big.bin").exists()


def test_restore_when_missing_prints_one_line(roots, capsys, monkeypatch):
    pad, mpad, _, _ = roots
    (pad / "r.md").write_text("data")
    run("mirror", "Stop", capsys, monkeypatch)
    import shutil
    shutil.rmtree(pad)
    rc, out = run("restore", "SessionStart", capsys, monkeypatch)
    assert rc == 0
    assert (pad / "r.md").read_text() == "data"
    assert len(out.strip().splitlines()) == 1
    assert out.startswith("[scratchpad_mirror] restored 1 files (")


def test_restore_when_empty_dir(roots, capsys, monkeypatch):
    pad, mpad, _, _ = roots
    (pad / "r.md").write_text("data")
    run("mirror", "Stop", capsys, monkeypatch)
    (pad / "r.md").unlink()
    _, out = run("restore", "SessionStart", capsys, monkeypatch)
    assert (pad / "r.md").exists() and "restored 1 files" in out


def test_restore_never_overwrites_nonempty_scratchpad(roots, capsys, monkeypatch):
    """Red if the 'empty' guard in restore() is removed or inverted."""
    pad, mpad, _, _ = roots
    (pad / "r.md").write_text("old")
    run("mirror", "Stop", capsys, monkeypatch)
    (pad / "r.md").write_text("NEWER LIVE CONTENT")
    _, out = run("restore", "SessionStart", capsys, monkeypatch)
    assert (pad / "r.md").read_text() == "NEWER LIVE CONTENT"
    assert out == ""


def test_restore_fresh_session_prints_nothing(roots, capsys, monkeypatch):
    pad, _, _, _ = roots
    import shutil
    shutil.rmtree(pad)
    _, out = run("restore", "SessionStart", capsys, monkeypatch)
    assert out == ""


def test_reboot_notice_names_mirrored_sessions(roots, capsys, monkeypatch):
    pad, mpad, t, _ = roots
    (pad / "r.md").write_text("d")
    run("mirror", "Stop", capsys, monkeypatch)
    import shutil
    shutil.rmtree(t)
    t.mkdir()
    payload = {"session_id": "ffffffff-0000-0000-0000-000000000000", "cwd": "/else", "hook_event_name": "SessionStart"}
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(payload)))
    sm.main(["x", "restore"])
    out = capsys.readouterr().out
    assert len(out.strip().splitlines()) == 1
    assert "1 mirrored session(s)" in out and SID in out


def test_mirror_fails_open_on_exception(roots, capsys, monkeypatch):
    pad, _, _, _ = roots
    (pad / "a").write_text("1")

    def boom(*a, **k):
        raise RuntimeError("x")

    monkeypatch.setattr(sm.subprocess, "run", boom)
    rc, out = run("mirror", "Stop", capsys, monkeypatch)
    assert rc == 0 and out == ""


def test_mirror_fails_open_on_garbage_stdin(roots, capsys, monkeypatch):
    monkeypatch.setattr(sys, "stdin", io.StringIO("not json"))
    assert sm.main(["x", "mirror"]) == 0
    assert capsys.readouterr().out == ""


def test_fallback_scratchpad_from_tool_input_path(roots, capsys, monkeypatch):
    pad, mpad, t, _ = roots
    (pad / "f.md").write_text("z")
    payload = {"tool_input": {"file_path": str(pad / "f.md")}, "hook_event_name": "Stop"}
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(payload)))
    sm.main(["x", "mirror"])
    assert (mpad / "f.md").read_text() == "z"


def test_prune_dry_run_removes_nothing_and_apply_removes(roots, capsys, monkeypatch):
    pad, mpad, _, _ = roots
    (pad / "a").write_text("1")
    run("mirror", "Stop", capsys, monkeypatch)
    old = time.time() - 40 * 86400
    for dp, _d, fns in os.walk(mpad.parent):
        for f in fns:
            os.utime(os.path.join(dp, f), (old, old))
    sm.main(["x", "prune", "--days", "14"])
    assert "would remove" in capsys.readouterr().out
    assert (mpad / "a").exists()
    sm.main(["x", "prune", "--days", "14", "--apply"])
    assert not mpad.parent.exists()


def test_encoding_convention_known_values():
    assert sm.encode_cwd("/Users/x/.claude") == "-Users-x--claude"


def test_scratchpad_found_by_session_id_not_cwd(roots, capsys, monkeypatch):
    pad, mpad, _, _ = roots
    (pad / "w.md").write_text("w")
    run("mirror", "Stop", capsys, monkeypatch)  # payload cwd != owner cwd
    assert (mpad / "w.md").read_text() == "w"


def test_invalid_session_id_is_rejected(roots, capsys, monkeypatch):
    pad, _, _, m = roots
    (pad / "w.md").write_text("w")
    payload = {"session_id": "../../etc", "cwd": CWD, "hook_event_name": "Stop"}
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(payload)))
    sm.main(["x", "mirror"])
    assert not m.exists() or not any(m.rglob("w.md"))


def test_file_path_fallback_rejects_dotdot(roots, capsys, monkeypatch):
    pad, _, t, m = roots
    (pad / "w.md").write_text("w")
    fp = str(t / "x" / ".." / OWNER_ENC / SID / "scratchpad" / "w.md")
    payload = {"tool_input": {"file_path": fp}, "hook_event_name": "Stop"}
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(payload)))
    sm.main(["x", "mirror"])
    assert not m.exists() or not any(m.rglob("w.md"))


def test_session_over_200mb_is_skipped_with_log(roots, capsys, monkeypatch):
    pad, mpad, _, m = roots
    for i in range(5):
        with open(pad / f"b{i}.bin", "wb") as fh:
            fh.truncate(45 * 1024 * 1024)
    run("mirror", "Stop", capsys, monkeypatch)
    (pad / "report.md").write_text("small text survives")
    run("mirror", "Stop", capsys, monkeypatch)
    assert not (mpad / "b0.bin").exists()
    assert (mpad / "report.md").read_text() == "small text survives"
    assert "cap" in (m / "mirror.log").read_text()


def _tree_bytes(path):
    return sum(os.lstat(os.path.join(dp, f)).st_size for dp, _d, fs in os.walk(path) for f in fs)


def _many_sparse(pad, ext, n=150, size=int(1.5 * 1024 * 1024)):
    for i in range(n):
        with open(pad / f"f{i}.{ext}", "wb") as fh:
            fh.truncate(size)


def test_repo_shaped_pad_keeps_mirror_total_under_cap_and_small_md(roots, capsys, monkeypatch):
    """Red if the recomputed cap check is lifted: 150 x 1.5 MB non-text files are each
    under the 2 MB limit yet total ~225 MB, so only the text-only tier is allowed."""
    pad, mpad, _, _ = roots
    _many_sparse(pad, "bin")
    (pad / "report.md").write_text("small text survives")
    (pad / "sub").mkdir()
    (pad / "sub" / "deep.md").write_text("nested text survives")
    run("mirror", "Stop", capsys, monkeypatch)
    assert _tree_bytes(mpad) <= sm.MAX_SESSION_BYTES
    assert (mpad / "report.md").read_text() == "small text survives"
    assert (mpad / "sub" / "deep.md").read_text() == "nested text survives"  # needs --include=*/
    assert not (mpad / "f0.bin").exists()


def test_text_like_pad_still_over_cap_is_skipped_with_total_under_cap(roots, capsys, monkeypatch):
    pad, mpad, _, m = roots
    _many_sparse(pad, "txt")
    (pad / "report.md").write_text("x")
    run("mirror", "Stop", capsys, monkeypatch)
    assert not mpad.exists() or _tree_bytes(mpad) <= sm.MAX_SESSION_BYTES
    assert "not mirrored" in (m / "mirror.log").read_text()


def test_rotating_file_names_cannot_grow_mirror_past_cap(roots, capsys, monkeypatch):
    """Red if orphan accounting is removed: rsync never deletes, so 4 x 45 MB gone from the
    source plus 4 x 45 MB of new names would put 360 MB in the mirror."""
    pad, mpad, _, m = roots
    mb = 1024 * 1024
    for i in range(4):
        with open(pad / f"old{i}.bin", "wb") as fh:
            fh.truncate(45 * mb)
    run("mirror", "Stop", capsys, monkeypatch)
    assert _tree_bytes(mpad) == 180 * mb
    for i in range(4):
        (pad / f"old{i}.bin").unlink()
        with open(pad / f"new{i}.bin", "wb") as fh:
            fh.truncate(45 * mb)
    (pad / "note.md").write_text("small")
    run("mirror", "Stop", capsys, monkeypatch)
    assert _tree_bytes(mpad) <= sm.MAX_SESSION_BYTES
    assert not (mpad / "new0.bin").exists()
    assert (mpad / "note.md").exists()  # stepped down to the <= 2 MB tier
    assert "reduced pass" in (m / "mirror.log").read_text()


def test_symlinked_root_is_not_mirrored_at_all(roots, capsys, monkeypatch, tmp_path):
    pad, _, _, _ = roots
    real = tmp_path / "real_mirror"
    real.mkdir()
    link = tmp_path / "mlink2"
    link.symlink_to(real)
    monkeypatch.setenv("CLAUDE_SCRATCH_MIRROR_ROOT", str(link))
    (pad / "a").write_text("x")
    rc, out = run("mirror", "Stop", capsys, monkeypatch)
    assert rc == 0 and out == ""
    assert not any(n != "mirror.log" for n in os.listdir(real))


def test_failed_rsync_still_stamps_and_throttles(roots, capsys, monkeypatch):
    pad, mpad, _, m = roots
    (pad / "a").write_text("x")

    class R:
        returncode = 12

    calls = []

    def fake(*a, **k):
        calls.append(1)
        return R()

    monkeypatch.setattr(sm.subprocess, "run", fake)
    run("mirror", "PostToolUse", capsys, monkeypatch)
    assert (mpad.parent / sm.STAMP_NAME).exists()
    n = len(calls)
    run("mirror", "PostToolUse", capsys, monkeypatch)
    assert len(calls) == n  # throttled: no second rsync, no second log line


def test_stamp_and_marker_are_0600(roots, capsys, monkeypatch):
    pad, mpad, _, m = roots
    monkeypatch.delenv("CLAUDE_SCRATCH_SKIP_TMUTIL")
    real = sm.subprocess.run
    monkeypatch.setattr(sm.subprocess, "run", lambda c, *a, **k: real(["true"], *a, **k) if c[0] == "tmutil" else real(c, *a, **k))
    (pad / "a").write_text("x")
    run("mirror", "Stop", capsys, monkeypatch)
    assert (mpad.parent / sm.STAMP_NAME).stat().st_mode & 0o777 == 0o600
    assert (m / ".tm_excluded").stat().st_mode & 0o777 == 0o600


def test_symlinked_mirror_root_is_not_hardened(roots, capsys, monkeypatch, tmp_path):
    pad, _, _, m = roots
    real = tmp_path / "real_target"
    real.mkdir()
    os.chmod(real, 0o755)
    (real / "sub").mkdir()
    os.chmod(real / "sub", 0o755)
    link = tmp_path / "mlink"
    link.symlink_to(real)
    monkeypatch.setenv("CLAUDE_SCRATCH_MIRROR_ROOT", str(link))
    sm._harden_root()
    assert real.stat().st_mode & 0o777 == 0o755
    assert (real / "sub").stat().st_mode & 0o777 == 0o755


def test_log_open_refuses_symlink(roots, tmp_path):
    _, _, _, m = roots
    m.mkdir()
    victim = tmp_path / "victim"
    victim.write_text("keep")
    (m / "mirror.log").symlink_to(victim)
    sm._log("must not be written")
    assert victim.read_text() == "keep"


def test_stale_tm_marker_triggers_recheck(roots, capsys, monkeypatch):
    pad, _, _, m = roots
    monkeypatch.delenv("CLAUDE_SCRATCH_SKIP_TMUTIL")
    calls = []
    real = sm.subprocess.run

    def spy(cmd, *a, **k):
        calls.append(cmd)
        return real(["true"], *a, **k) if cmd[0] == "tmutil" else real(cmd, *a, **k)

    monkeypatch.setattr(sm.subprocess, "run", spy)
    (pad / "a").write_text("x")
    run("mirror", "Stop", capsys, monkeypatch)
    marker = m / ".tm_excluded"
    old = time.time() - 2 * 86400
    os.utime(marker, (old, old))
    calls.clear()
    run("mirror", "Stop", capsys, monkeypatch)
    assert any(c[0] == "tmutil" for c in calls)
    assert time.time() - marker.stat().st_mtime < 3600


def test_excluded_heavy_dirs_and_media_not_copied_but_out_dirs_kept(roots, capsys, monkeypatch):
    """Intent: only heavy names are excluded (at any depth); ordinary output folders
    like out/ and build/ are kept so e.g. scratchpad/out/report.md survives."""
    pad, mpad, _, _ = roots
    for d in (".git", "node_modules", "__pycache__", ".venv3"):
        (pad / d).mkdir()
        (pad / d / "f").write_text("x")
    for d in ("out", "dist", "build", "renders"):
        (pad / d).mkdir()
        (pad / d / "report.md").write_text("x")
    (pad / "clip.mp4").write_text("x")
    run("mirror", "Stop", capsys, monkeypatch)
    assert sorted(os.listdir(mpad)) == ["build", "dist", "out", "renders"]
    assert (mpad / "out" / "report.md").read_text() == "x"


def test_mirror_dirs_are_0700(roots, capsys, monkeypatch):
    pad, mpad, _, m = roots
    (pad / "sub").mkdir()
    (pad / "sub" / "a").write_text("x")
    run("mirror", "Stop", capsys, monkeypatch)
    for d in (m, m / OWNER_ENC, m / OWNER_ENC / SID, mpad, mpad / "sub"):
        assert (d.stat().st_mode & 0o777) == 0o700, d


def test_lock_down_never_follows_symlinks(roots, capsys, monkeypatch, tmp_path):
    """Red if _lock_down chmods a link target (blocker: chmod follows symlinks)."""
    pad, mpad, _, _ = roots
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "run.sh").write_text("#!/bin/sh\n")
    os.chmod(outside / "run.sh", 0o755)
    os.chmod(outside, 0o755)
    (pad / "link.sh").symlink_to(outside / "run.sh")
    (pad / "linkdir").symlink_to(outside)
    (pad / "a.md").write_text("x")
    rc, out = run("mirror", "Stop", capsys, monkeypatch)
    assert rc == 0 and out == ""
    assert (outside / "run.sh").stat().st_mode & 0o777 == 0o755
    assert outside.stat().st_mode & 0o777 == 0o755
    assert (mpad.parent / sm.STAMP_NAME).exists()  # run completed through to the stamp


def test_existing_loose_root_is_hardened_and_log_is_0600(roots, capsys, monkeypatch):
    pad, mpad, _, m = roots
    (pad / "a").write_text("x")
    run("mirror", "Stop", capsys, monkeypatch)
    os.chmod(m, 0o755)
    os.chmod(m / OWNER_ENC, 0o755)
    os.chmod(m / OWNER_ENC / SID, 0o755)
    sm._log("x")
    os.chmod(m / "mirror.log", 0o644)
    run("mirror", "Stop", capsys, monkeypatch)
    for d in (m, m / OWNER_ENC, m / OWNER_ENC / SID):
        assert d.stat().st_mode & 0o777 == 0o700
    assert (m / "mirror.log").stat().st_mode & 0o777 == 0o600


def test_owner_exec_bit_preserved_in_mirror(roots, capsys, monkeypatch):
    pad, mpad, _, _ = roots
    (pad / "s.sh").write_text("x")
    os.chmod(pad / "s.sh", 0o755)
    run("mirror", "Stop", capsys, monkeypatch)
    assert (mpad / "s.sh").stat().st_mode & 0o777 == 0o700


def test_tmutil_exclusion_requested_on_first_creation(roots, capsys, monkeypatch):
    pad, _, _, m = roots
    monkeypatch.delenv("CLAUDE_SCRATCH_SKIP_TMUTIL")
    calls = []
    real = sm.subprocess.run

    def spy(cmd, *a, **k):
        calls.append(cmd)
        return real(["true"], *a, **k) if cmd[0] == "tmutil" else real(cmd, *a, **k)

    monkeypatch.setattr(sm.subprocess, "run", spy)
    (pad / "a").write_text("x")
    run("mirror", "Stop", capsys, monkeypatch)
    assert ["tmutil", "addexclusion", str(m)] in calls
    assert (m / ".tm_excluded").exists()  # cached: later runs skip tmutil
    calls.clear()
    (pad / "b").write_text("y")
    run("mirror", "Stop", capsys, monkeypatch)
    assert not [c for c in calls if c[0] == "tmutil"]


def test_rsync_timeout_still_stamps_and_exits_zero(roots, capsys, monkeypatch):
    pad, mpad, _, _ = roots
    (pad / "a").write_text("x")

    def slow(cmd, *a, **k):
        raise sm.subprocess.TimeoutExpired(cmd, 1)

    monkeypatch.setattr(sm.subprocess, "run", slow)
    rc, out = run("mirror", "PostToolUse", capsys, monkeypatch)
    assert rc == 0 and out == ""
    assert (mpad.parent / sm.STAMP_NAME).exists()


def test_rsync_exit_24_counts_as_success(roots, capsys, monkeypatch):
    pad, mpad, _, _ = roots

    class R:
        returncode = 24

    monkeypatch.setattr(sm.subprocess, "run", lambda *a, **k: R())
    (pad / "a").write_text("x")
    run("mirror", "Stop", capsys, monkeypatch)
    assert (mpad.parent / sm.STAMP_NAME).exists()


def test_restore_skipped_on_clear_but_done_on_startup(roots, capsys, monkeypatch):
    pad, mpad, _, _ = roots
    (pad / "r.md").write_text("data")
    run("mirror", "Stop", capsys, monkeypatch)
    (pad / "r.md").unlink()  # deliberate empty; pad was born before the last stamp
    run("restore", "SessionStart", capsys, monkeypatch, source="clear")
    assert not (pad / "r.md").exists()
    _, out = run("restore", "SessionStart", capsys, monkeypatch, source="startup")
    assert (pad / "r.md").exists() and "restored 1 files" in out


def test_restore_line_strips_nonprintable():
    assert sm._printable("a\x1b[31mb\n") == "a[31mb"


def test_settings_registrations_and_disable_prefix():
    s = json.load(open(os.path.join(os.path.dirname(_HOOKS), "settings.json")))
    h = s["hooks"]
    prefix = '[ "${CSA_DISABLE_HOOKS:-0}" = "1" ] && exit 0;'

    def cmds(groups, matcher=None):
        return [
            x["command"]
            for g in groups
            if matcher is None or g.get("matcher") == matcher
            for x in g["hooks"]
            if "scratchpad_mirror.py" in x["command"]
        ]

    # No per-tool-call event mirrors any more (GH #nnnn): zero registrations there.
    assert cmds(h["PostToolUseFailure"]) == [], "pf"
    assert cmds(h["PostToolUse"], "Write|Edit|MultiEdit") == [], "pw"
    assert cmds(h["PostToolUse"], "Bash") == [], "pb"
    assert cmds(h["PostToolUse"]) == [], "any PostToolUse"
    found = {
        "sa": (cmds(h["SubagentStop"]), "mirror"),
        "st": (cmds(h["Stop"]), "mirror"),
        "pc": (cmds(h["PreCompact"]), "mirror"),
        "ss": (cmds(h["SessionStart"]), "restore"),
    }
    for key, (c, mode) in found.items():
        assert len(c) == 1, key
        allg = h["SubagentStop"] + h["Stop"] + h["PreCompact"] + h["SessionStart"]
        entry = [x for g in allg for x in g["hooks"] if x["command"] == c[0]][0]
        assert entry["timeout"] == (15 if mode == "restore" else 30), key
        assert c[0].startswith(prefix) and c[0].endswith("scratchpad_mirror.py " + mode), key


def test_precompact_mirrors_inside_throttle_window_but_posttooluse_is_throttled(roots, capsys, monkeypatch):
    pad, mpad, _, _ = roots
    (pad / "a").write_text("1")
    run("mirror", "Stop", capsys, monkeypatch)  # fresh stamp, well inside 20 s
    (pad / "b").write_text("2")
    run("mirror", "PostToolUse", capsys, monkeypatch)
    assert not (mpad / "b").exists()  # still throttled
    run("mirror", "PreCompact", capsys, monkeypatch)
    assert (mpad / "b").exists()
    assert "PreCompact" in sm.ALWAYS_MIRROR_EVENTS


def _old_selection(src, existing, cap):
    """Reference implementation of the pre-#nnnn selection: one source walk per tier."""
    small = 2 * 1024 * 1024
    for msize, limit, text_only in ((sm.MAX_SIZE, sm.MAX_FILE_BYTES, False),
                                    (sm.OVER_CAP_MAX_SIZE, small, False),
                                    (sm.OVER_CAP_MAX_SIZE, small, True)):
        elig = sm.eligible_files(src, limit, text_only)
        retained = sum(sz for rel, sz in existing.items() if rel not in elig)
        if retained + sum(elig.values()) <= cap:
            return (msize, text_only)
    return None


MB = 1024 * 1024


def _sparse(path, size):
    with open(path, "wb") as fh:
        fh.truncate(size)


@pytest.mark.parametrize(
    "case, cap, want",
    [
        ("tier1", 10 * MB, (sm.MAX_SIZE, False)),
        ("tier2", int(1.5 * MB), (sm.OVER_CAP_MAX_SIZE, False)),
        ("tier3", 500_000, (sm.OVER_CAP_MAX_SIZE, True)),
        ("none", 1000, None),
    ],
)
def test_one_source_walk_and_same_tier_as_old_three_walk_selection(
    roots, capsys, monkeypatch, case, cap, want
):
    pad, mpad, _, _ = roots
    _sparse(pad / "big.bin", 3 * MB)  # tier 1 only
    _sparse(pad / "mid.bin", MB // 2)  # tiers 1 and 2
    _sparse(pad / "mid2.dat", MB // 2)  # tiers 1 and 2
    _sparse(pad / "notes.md", 100)  # every tier
    (pad / "sub").mkdir()
    _sparse(pad / "sub" / "data.json", 100)  # every tier, nested
    _sparse(pad / "sub" / "x.mp4", 10)  # excluded
    if case == "none":
        mpad.mkdir(parents=True)
        _sparse(mpad / "retained.bin", 5000)  # not in source, so retained
    monkeypatch.setattr(sm, "MAX_SESSION_BYTES", cap)
    existing = sm.mirror_files(str(mpad)) if mpad.exists() else {}
    expected = _old_selection(str(pad), existing, cap)
    assert expected == want  # the fixture really forces this outcome

    walks = []
    real_walk = os.walk

    def counting_walk(top, *a, **k):
        walks.append(str(top))
        return real_walk(top, *a, **k)

    cmds = []

    class _R:
        returncode = 0

    monkeypatch.setattr(sm.os, "walk", counting_walk)
    monkeypatch.setattr(sm.subprocess, "run", lambda cmd, **k: cmds.append(cmd) or _R())
    run("mirror", "Stop", capsys, monkeypatch)
    assert walks.count(str(pad)) == 1, walks
    if want is None:
        assert cmds == []  # skip: no tier fits
        return
    assert len(cmds) == 1
    argv = cmds[0]
    got = (argv[2].split("=", 1)[1], "--include=*/" in argv)
    assert got == expected
