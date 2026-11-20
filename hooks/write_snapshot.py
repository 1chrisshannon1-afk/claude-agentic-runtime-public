#!/usr/bin/env python3
"""write_snapshot -- PostToolUse:Edit|Write|NotebookEdit|MultiEdit hash-snapshot refresher for the P6 write gate (Gate 8).

State: ~/.claude/.write_gate_state/snapshot.json = {real path: sha256} for (a) every memory file
(~/.claude/projects/*/memory/**) and (b) every governed file of the repos the report covers: tracked files,
untracked-but-not-ignored files, and the gitignored governed singletons (settings*.json), which `git ls-files`
alone would never list. (This widens plan P6.5's "gated tracked file" wording on purpose: an untracked new agent
or a gitignored settings.local.json is exactly what an unreviewed write would create.)
PostToolUse fires only AFTER an approved (or un-gated) write, so refreshing the one written file here means
approved edits never show up in the SessionStart report, while Bash/script writes (which do not pass
through this hook) do. That asymmetry is intended (plan P6.5).

Also owns the out-of-gate queue: write_gate.py (PreToolUse) calls check_out_of_gate() before it asks; a file whose
current hash differs from its snapshot entry was changed outside the gate, so its path is queued in
.write_gate_state/pending.json and printed (once) by write_gate_report.py. Without this an approved edit's
refresh would absorb an earlier unapproved change to the same file.

Concurrency: sessions share this state, so every load-modify-save runs under an flock on
.write_gate_state/lock (bounded wait; on timeout or any error the work proceeds unlocked, fail-open).

Also exports build_snapshot()/save_snapshot() used by write_gate_report.py (which rebaselines after it
reports, giving the "since last session start" semantics).

INACTIVE unless registered in settings.json AND ~/.claude/.write_gate_on exists. Fails open; never blocks (PostToolUse).
"""
from __future__ import annotations

import contextlib
import fcntl
import functools
import glob
import hashlib
import json
import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _lib  # noqa: E402
import write_gate as wg  # noqa: E402

HOOK_NAME = "write_snapshot"
MAX_BYTES = 2_000_000
LOCK_WAIT_SECONDS = 2.0


def state_dir() -> str:
    return os.path.join(wg.home(), ".claude", ".write_gate_state")


def snapshot_path() -> str:
    return os.path.join(state_dir(), "snapshot.json")


def pending_path() -> str:
    return os.path.join(state_dir(), "pending.json")


def lock_path() -> str:
    return os.path.join(state_dir(), "lock")


@contextlib.contextmanager
def state_lock():
    """Exclusive flock on the state directory's lock file. Bounded wait; never raises, never blocks forever."""
    fh = None
    try:
        os.makedirs(state_dir(), exist_ok=True)
        fh = open(lock_path(), "a+")
        deadline = time.monotonic() + LOCK_WAIT_SECONDS
        while True:
            try:
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    break  # proceed unlocked: a stuck peer must never wedge a hook
                time.sleep(0.02)
    except Exception:
        pass
    try:
        yield
    finally:
        if fh is not None:
            try:
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
            except Exception:
                pass
            try:
                fh.close()
            except Exception:
                pass


def file_hash(path: str) -> str | None:
    try:
        if not os.path.isfile(path) or os.path.getsize(path) > MAX_BYTES:
            return None
        with open(path, "rb") as fh:
            return hashlib.sha256(fh.read()).hexdigest()
    except Exception:
        return None


def snap_key(path: str) -> str:
    """Canonical snapshot key: the symlink-resolved absolute path."""
    try:
        return os.path.realpath(path)
    except Exception:
        return path


@functools.lru_cache(maxsize=64)
def _case_insensitive_dir(directory: str) -> bool:
    """True when `directory` sits on a case-insensitive volume (its swapcased spelling is the same directory)."""
    try:
        parent, base = os.path.split(directory)
        if not base or base.swapcase() == base:
            return False  # no letters to flip: cannot tell
        alt = os.path.join(parent, base.swapcase())
        return os.path.exists(alt) and os.path.samefile(alt, directory)
    except Exception:
        return False


def find_key(snap: dict, path: str, cwd: str | None = None) -> str:
    """The snapshot key for `path`: its realpath, re-spelled to the baseline's own casing on a case-insensitive
    volume so `claude.md` and `CLAUDE.md` never become two entries (spurious CHANGED/REMOVED lines)."""
    cands = wg.resolve(path, cwd)
    rp = snap_key(cands[0]) if cands else snap_key(path)
    if rp in snap:
        return rp
    if _case_insensitive_dir(os.path.dirname(rp)):
        low = rp.lower()
        for k in snap:
            if k.lower() == low:
                return k
    return rp


def memory_files() -> list[str]:
    root = os.path.join(wg.home(), ".claude", "projects")
    return [p for p in glob.glob(os.path.join(root, "*", "memory", "**", "*"), recursive=True) if os.path.isfile(p)]


def repo_roots(cwd: str | None) -> list[str]:
    roots = [os.path.join(wg.home(), ".claude")]
    if cwd:
        try:
            top = subprocess.run(["git", "-C", cwd, "rev-parse", "--show-toplevel"], capture_output=True, text=True, timeout=5)
            t = top.stdout.strip()
            if top.returncode == 0 and t and os.path.realpath(t) not in {os.path.realpath(r) for r in roots}:
                roots.append(t)
        except Exception:
            pass
    return [r for r in roots if os.path.isdir(os.path.join(r, ".git")) or os.path.isfile(os.path.join(r, ".git"))]


def gated_files(root: str) -> list[str]:
    """Governed files of one repo: tracked + untracked-not-ignored (one git call) + the gitignored singletons."""
    names: set[str] = set()
    try:
        out = subprocess.run(["git", "-C", root, "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                             capture_output=True, text=True, timeout=30)
        names.update(n for n in out.stdout.split("\0") if n)
    except Exception:
        pass
    paths = {os.path.join(root, n) for n in names}
    # Gitignored governed singletons never appear in `git ls-files`: glob them directly.
    paths.update(glob.glob(os.path.join(root, ".claude", "settings*.json")))
    if os.path.realpath(root) == os.path.realpath(os.path.join(wg.home(), ".claude")):
        paths.update(glob.glob(os.path.join(root, "settings*.json")))
    return sorted(p for p in paths if wg.is_gated(p))


# Kept for callers/tests that used the old name.
gated_tracked_files = gated_files


def build_snapshot(cwd: str | None = None) -> dict[str, str]:
    paths = list(memory_files())
    for r in repo_roots(cwd):
        paths.extend(gated_files(r))
    snap = {}
    for p in paths:
        h = file_hash(p)
        if h:
            snap[snap_key(p)] = h
    return snap


def load_snapshot() -> dict[str, str] | None:
    try:
        with open(snapshot_path(), encoding="utf-8") as fh:
            d = json.load(fh)
        return d if isinstance(d, dict) else None
    except Exception:
        return None


def save_snapshot(snap: dict[str, str]) -> None:
    os.makedirs(state_dir(), exist_ok=True)
    tmp = snapshot_path() + f".{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(snap, fh, sort_keys=True)
    os.replace(tmp, snapshot_path())


def _load_pending() -> list[str]:
    try:
        with open(pending_path(), encoding="utf-8") as fh:
            d = json.load(fh)
        return [p for p in d if isinstance(p, str)] if isinstance(d, list) else []
    except Exception:
        return []


def record_pending(path: str) -> None:
    """Queue `path` for the next SessionStart report (deduplicated)."""
    with state_lock():
        pend = _load_pending()
        if path not in pend:
            pend.append(path)
            tmp = pending_path() + f".{os.getpid()}.tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(pend, fh)
            os.replace(tmp, pending_path())


def read_and_clear_pending(already_locked: bool = False) -> list[str]:
    """The queued out-of-gate paths; the queue is emptied (each is reported once). Pass already_locked=True from
    inside a `with state_lock()` block: a second flock on a fresh descriptor would wait out its full timeout."""
    with contextlib.nullcontext() if already_locked else state_lock():
        pend = _load_pending()
        try:
            os.remove(pending_path())
        except OSError:
            pass
        return pend


def check_out_of_gate(path: str, cwd: str | None = None) -> bool:
    """True (and queued + logged) when governed `path` differs from the hash the gate last saw, i.e. it changed
    outside the gate since the last baseline. False when there is no baseline or no entry for the file."""
    snap = load_snapshot()
    if snap is None:
        return False
    key = find_key(snap, path, cwd)
    old = snap.get(key)
    if old is None or file_hash(key) == old:
        return False
    record_pending(key)
    _lib.log(wg.HOOK_NAME, "out-of-gate-change", path=key[:500])
    return True


def refresh_one(path: str, cwd: str | None = None) -> bool:
    """Update the stored hash of one written, gated file. No-op if there is no baseline yet or not gated."""
    if not wg.is_gated(path, cwd):
        return False
    if not os.path.exists(snapshot_path()):
        return False  # baseline is built (silently) by the SessionStart report, never partially here
    with state_lock():
        snap = load_snapshot()
        if snap is None:
            return False
        key = find_key(snap, path, cwd)
        h = file_hash(key)
        if h:
            snap[key] = h
        else:
            snap.pop(key, None)
        save_snapshot(snap)
    return True


def main() -> int:
    if not wg.active():
        return 0
    try:
        ev = _lib.read_event()
        if _lib.tool_name(ev) not in wg.EDIT_TOOLS:
            return 0
        t = wg._target(ev)
        cwd = ev.get("cwd") if isinstance(ev.get("cwd"), str) else None
        if t:
            refresh_one(t, cwd)
    except Exception:
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
