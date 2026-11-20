#!/usr/bin/env python3
"""scratchpad_mirror -- keeps a durable copy of each session scratchpad so a
machine restart can no longer destroy it.

WHY THIS EXISTS
---------------
On 2026-10-20 a Mac restart emptied
`/private/tmp/claude-501/<encoded-cwd>/<session-id>/scratchpad/` mid-task
(macOS clears /private/tmp on boot). Six review reports, a 270 KB synthesis,
a decision file and a plan snapshot vanished, and a relaunched workflow
produced only "inputs missing" stubs. The files were recovered only by
replaying agents' Write/Edit/heredoc tool calls out of their transcripts.
This hook mirrors the scratchpad into `~/.claude/.scratch_mirror/` (durable
storage) as work happens and restores it at the next SessionStart.

MODES (argv[1])
---------------
  mirror   SubagentStop, Stop, PreCompact (no per-tool-call event is
           registered any more). Reads hook JSON on stdin. The
           scratchpad is found BY SESSION ID, never by cwd: the folder is
           `<tmp root>/<encoded cwd>/<session_id>/scratchpad` and the harness
           encodes the cwd it started in (`/` and `.` both become `-`, long
           names are cut), which a later `cd`/worktree makes unguessable, so
           the code globs `<tmp root>/*/<session_id>/scratchpad` (session id
           must match ^[0-9a-f-]{36}$, result must realpath under the tmp
           root). Mirrors to `<mirror root>/<that folder name>/<session_id>/
           scratchpad/` with `rsync -a --max-size=50m` (NEVER `--delete`; the
           mirror only grows or updates). INVARIANT: after any pass the mirror
           holds at most 200 MB. Because rsync never deletes, each pass first
           counts the bytes already in the mirror that the pass would NOT
           overwrite (retained) and picks the first of three tiers where
           retained + tier bytes <= 200 MB: (1) files <= 50 MB, (2) files
           <= 2 MB, (3) text-like files <= 2 MB (*.md *.txt *.json *.jsonl
           *.csv *.py *.sh *.html *.yaml *.yml *.toml *.log); if none fits it
           logs one line and skips. Always runs on Stop/SubagentStop/
           PreCompact; any other event is throttled to one run per 20 s per
           session (stamp file). One source walk per pass. Excludes .git,
           node_modules, __pycache__, .venv* (any depth), *.mp4, *.mov.
  restore  SessionStart. If this session's scratchpad is missing or empty
           and a mirror exists for the same session id, copies it back and
           prints ONE line. Only on source startup/resume (or absent), or on
           clear/compact only when the scratchpad dir is newer than the last
           mirror stamp (so a deliberately emptied pad is not resurrected).
           Never overwrites a non-empty scratchpad. If no OTHER session dir
           exists under the tmp root (the signature of a reboot) it also
           prints one line naming the mirrored-session count and the newest
           one's path.
  status   Manual: lists mirrored sessions (files, size, last mirror time).
  prune    Manual: `prune --days N` (default 14), dry-run unless `--apply`.
           Removes mirror dirs whose newest file is older than N days.
           Never run automatically.

THE FAIL-OPEN RULE
------------------
mirror/restore never block, never raise, never print on the mirror path, and
exit 0 on ANY error (missing rsync, non-zero rsync, bad JSON, bad paths). At
most one diagnostic line goes to `<mirror root>/mirror.log`. Hook stdout
reaches the model, so the mirror path is silent by construction. Honor
CSA_DISABLE_HOOKS=1 via the settings.json command prefix.

TEST SEAMS
----------
CLAUDE_SCRATCH_TMP_ROOT (default /private/tmp/claude-501) and
CLAUDE_SCRATCH_MIRROR_ROOT (default ~/.claude/.scratch_mirror) let tests run
against temp dirs; CLAUDE_SCRATCHPAD_DIR is likewise a TEST SEAM ONLY (the
harness never sets it); CLAUDE_SCRATCH_SKIP_TMUTIL=1 skips the Time Machine
exclusion call.

DATA HANDLING
-------------
The mirror holds whatever the scratchpad held (possibly PHI or secrets a task
wrote there). Every mirror dir is mode 0700, the root is excluded from Time
Machine (`tmutil addexclusion`, best effort), and `scripts/disk_janitor.sh`
stage (f) reaps session dirs whose newest file is older than the session-age
threshold.

RETENTION
---------
`scripts/disk_janitor.sh` stage (f) reaps stale mirror session dirs (dry-run
by default, same guards as its scratchpad stage). `prune` is the manual twin.

MEASURED SPEED
--------------
Throttled skip ~30 ms; first 20 MB mirror ~90 ms; steady re-mirror of 3,005 files ~290 ms; full figures in docs/subsystems/scratchpad-mirror.md.
Hook timeouts in settings.json: mirror 30 s, restore 15 s; the rsync calls
here time out below that (25 s / 10 s).

RUN BY HAND
-----------
  python3 ~/.claude/hooks/scratchpad_mirror.py status
  python3 ~/.claude/hooks/scratchpad_mirror.py prune --days 14 [--apply]
  echo '{"session_id":"<uuid>","hook_event_name":"Stop"}' | \\
      python3 ~/.claude/hooks/scratchpad_mirror.py mirror
"""

from __future__ import annotations

import fnmatch
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import time
import glob
from typing import Dict, List, Optional, Tuple

THROTTLE_SECONDS = 20
MAX_SIZE = "50m"
MAX_FILE_BYTES = 50 * 1024 * 1024
MAX_SESSION_BYTES = 200 * 1024 * 1024
MIRROR_RSYNC_TIMEOUT = 25
RESTORE_RSYNC_TIMEOUT = 10
ALWAYS_MIRROR_EVENTS = ("Stop", "SubagentStop", "PreCompact")
STAMP_NAME = ".last_mirror"
EXCLUDE_DIRS = (".git", "node_modules", "__pycache__", ".venv*")  # heavy names only; size caps do the rest
OVER_CAP_MAX_SIZE = "2m"  # text-only pass when the session is over MAX_SESSION_BYTES
EXCLUDE_FILES = ("*.mp4", "*.mov")
TEXT_PATTERNS = ("*.md", "*.txt", "*.json", "*.jsonl", "*.csv", "*.py", "*.sh", "*.html",
                 "*.yaml", "*.yml", "*.toml", "*.log")
MARKER_MAX_AGE = 86400
SID_RE = re.compile(r"^[0-9a-f-]{36}$")
RESTORE_SOURCES = ("startup", "resume")


def tmp_root() -> str:
    return os.environ.get("CLAUDE_SCRATCH_TMP_ROOT", "/private/tmp/claude-501")


def mirror_root() -> str:
    return os.environ.get(
        "CLAUDE_SCRATCH_MIRROR_ROOT",
        os.path.join(os.path.expanduser("~"), ".claude", ".scratch_mirror"),
    )


def encode_cwd(cwd: str) -> str:
    """Secondary hint only: the harness maps both '/' and '.' to '-'."""
    return cwd.replace("/", "-").replace(".", "-")


def _log(msg: str) -> None:
    try:
        root = mirror_root()
        mkdir700(root)
        fd = os.open(os.path.join(root, "mirror.log"), os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "a") as fh:
            fh.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S')} {msg}\n")
    except Exception:
        pass


def mkdir700(path: str) -> None:
    """Create path and any missing parents, each mode 0700 (_harden_root fixes
    pre-existing dirs and the Time Machine exclusion)."""
    missing: List[str] = []
    cur = path
    while cur and not os.path.isdir(cur):
        missing.append(cur)
        parent = os.path.dirname(cur)
        if parent == cur:
            break
        cur = parent
    for d in reversed(missing):
        try:
            os.mkdir(d, 0o700)
        except FileExistsError:
            pass
        os.chmod(d, 0o700)


def _chmod_private(path: str, mode: int) -> None:
    try:
        st = os.lstat(path)
        if stat.S_ISLNK(st.st_mode) or (st.st_mode & 0o777) == mode:
            return
        os.chmod(path, mode)
    except OSError:
        pass


def _harden_root() -> None:
    """Every run: root and its first two levels 0700, root excluded from Time
    Machine (marker file caches success), mirror.log 0600."""
    root = mirror_root()
    if os.path.islink(root):  # a relocated mirror root must be a real directory
        return
    _chmod_private(root, 0o700)
    try:
        for a in os.listdir(root):
            pa = os.path.join(root, a)
            if os.path.islink(pa) or not os.path.isdir(pa):
                continue
            _chmod_private(pa, 0o700)
            for b in os.listdir(pa):
                pb = os.path.join(pa, b)
                if os.path.isdir(pb) and not os.path.islink(pb):
                    _chmod_private(pb, 0o700)
    except OSError:
        pass
    _chmod_private(os.path.join(root, "mirror.log"), 0o600)
    marker = os.path.join(root, ".tm_excluded")
    if os.environ.get("CLAUDE_SCRATCH_SKIP_TMUTIL"):
        return
    try:
        if time.time() - os.path.getmtime(marker) < MARKER_MAX_AGE:
            return
    except OSError:
        pass
    try:
        r = subprocess.run(["tmutil", "isexcluded", root], capture_output=True, timeout=5)
        if b"[Excluded]" not in r.stdout:
            r = subprocess.run(["tmutil", "addexclusion", root], capture_output=True, timeout=5)
            if r.returncode != 0:
                return
        _write_private(marker, "1")
    except Exception:
        pass


def _under(path: str, root: str) -> bool:
    rp, rr = os.path.realpath(path), os.path.realpath(root)
    return rp == rr or rp.startswith(rr.rstrip("/") + "/")


def find_scratchpads(payload: Dict[str, object]) -> List[Tuple[str, str, str]]:
    """Return [(scratchpad_dir, folder_name, session_id)] resolved by session id."""
    sid = str(payload.get("session_id") or "")
    root = tmp_root()
    override = os.environ.get("CLAUDE_SCRATCHPAD_DIR")  # test seam only
    if override and SID_RE.match(sid):
        enc = os.path.basename(os.path.dirname(os.path.dirname(override.rstrip("/"))))
        return [(override, enc, sid)]
    if SID_RE.match(sid):
        out = []
        for d in sorted(glob.glob(os.path.join(glob.escape(root), "*", sid, "scratchpad"))):
            if os.path.isdir(d) and _under(d, root):
                out.append((d, os.path.basename(os.path.dirname(os.path.dirname(d))), sid))
        return out
    ti = payload.get("tool_input")
    fp = ti.get("file_path") if isinstance(ti, dict) else None
    if isinstance(fp, str) and ".." not in fp.split("/") and _under(fp, root):
        rel = os.path.realpath(fp)[len(os.path.realpath(root).rstrip("/")) + 1:].split("/")
        if len(rel) >= 3 and rel[2] == "scratchpad" and SID_RE.match(rel[1]):
            d = os.path.join(root, rel[0], rel[1], "scratchpad")
            if os.path.isdir(d):
                return [(d, rel[0], rel[1])]
    return []


def _excluded_dir(name: str) -> bool:
    return any(fnmatch.fnmatch(name, p) for p in EXCLUDE_DIRS)


def eligible_files(path: str, max_file: int = MAX_FILE_BYTES, text_only: bool = False) -> Dict[str, int]:
    """{relative path: size} of what rsync would copy: honours the excludes, the
    per-file cap and, optionally, the text-only pattern set. Links are skipped."""
    out: Dict[str, int] = {}
    for dp, dns, fns in os.walk(path):
        dns[:] = [d for d in dns if not _excluded_dir(d)]
        for f in fns:
            if any(fnmatch.fnmatch(f, p) for p in EXCLUDE_FILES):
                continue
            fp = os.path.join(dp, f)
            try:
                st = os.lstat(fp)
            except OSError:
                continue
            if stat.S_ISLNK(st.st_mode) or st.st_size > max_file:
                continue
            if text_only and not any(fnmatch.fnmatch(f, p) for p in TEXT_PATTERNS):
                continue
            out[os.path.relpath(fp, path)] = st.st_size
    return out


def _tier_files(all_elig: Dict[str, int], max_file: int, text_only: bool) -> Dict[str, int]:
    """Filter one eligible_files() listing down to a tier, exactly as a separate
    walk with that max_file/text_only would have produced it."""
    return {rel: sz for rel, sz in all_elig.items()
            if sz <= max_file
            and (not text_only or any(fnmatch.fnmatch(os.path.basename(rel), p) for p in TEXT_PATTERNS))}


def eligible_bytes(path: str, max_file: int = MAX_FILE_BYTES, text_only: bool = False) -> int:
    return sum(eligible_files(path, max_file, text_only).values())


def mirror_files(path: str) -> Dict[str, int]:
    """{relative path: size} of regular files already in the mirror (links skipped)."""
    out: Dict[str, int] = {}
    for dp, _dn, fns in os.walk(path):
        for f in fns:
            fp = os.path.join(dp, f)
            try:
                st = os.lstat(fp)
            except OSError:
                continue
            if not stat.S_ISLNK(st.st_mode):
                out[os.path.relpath(fp, path)] = st.st_size
    return out


def _count(path: str) -> Tuple[int, int]:
    n = size = 0
    for dp, _dn, fns in os.walk(path):
        for f in fns:
            try:
                size += os.path.getsize(os.path.join(dp, f))
                n += 1
            except OSError:
                pass
    return n, size


def _write_private(path: str, text: str) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w") as fh:
        fh.write(text)


def _touch_stamp(stamp: str) -> None:
    _write_private(stamp, str(time.time()))


def mirror(payload: Dict[str, object]) -> None:
    event = str(payload.get("hook_event_name") or "")
    if os.path.islink(mirror_root()):
        _log("symlinked root, not mirrored (a relocated mirror root must be a real directory)")
        return
    for src, enc, sid in find_scratchpads(payload):
        sess_dir = os.path.join(mirror_root(), enc, sid)
        stamp = os.path.join(sess_dir, STAMP_NAME)
        if event not in ALWAYS_MIRROR_EVENTS:
            try:
                if time.time() - os.path.getmtime(stamp) < THROTTLE_SECONDS:
                    continue
            except OSError:
                pass
        dest = os.path.join(sess_dir, "scratchpad")
        mkdir700(dest)
        _harden_root()
        # INVARIANT: after any pass the mirror holds at most MAX_SESSION_BYTES. rsync never
        # deletes, so mirror files this pass would not overwrite are "retained" and count.
        # Tiers: files <= 50 MB, then <= 2 MB, then text-like <= 2 MB, else skip.
        small = 2 * 1024 * 1024
        existing = mirror_files(dest)
        chosen = None
        # ONE source walk per pass: the 2 MB and text-only tiers are filters of the
        # 50 MB listing (same excludes, same lstat size, same pattern set).
        all_elig = eligible_files(src, MAX_FILE_BYTES, False)
        for msize, limit, text_only in ((MAX_SIZE, MAX_FILE_BYTES, False),
                                        (OVER_CAP_MAX_SIZE, small, False),
                                        (OVER_CAP_MAX_SIZE, small, True)):
            elig = _tier_files(all_elig, limit, text_only)
            retained = sum(sz for rel, sz in existing.items() if rel not in elig)
            if retained + sum(elig.values()) <= MAX_SESSION_BYTES:
                chosen = (msize, text_only)
                break
        if chosen is None:
            _log(f"mirror would exceed {MAX_SESSION_BYTES // (1024 * 1024)} MB cap at every tier, not mirrored: {sid}")
            _touch_stamp(stamp)
            continue
        max_size, text_only = chosen
        if (max_size, text_only) != (MAX_SIZE, False):
            _log(f"over cap, reduced pass (<= {max_size}{', text only' if text_only else ''}): {sid}")
        cmd = ["rsync", "-a", f"--max-size={max_size}"]
        for ex in EXCLUDE_DIRS:
            cmd.append(f"--exclude={ex}/")
        for ex in EXCLUDE_FILES:
            cmd.append(f"--exclude={ex}")
        if text_only:
            cmd.append("--include=*/")
            cmd += [f"--include={p}" for p in TEXT_PATTERNS]
            cmd.append("--exclude=*")
        cmd += [src.rstrip("/") + "/", dest + "/"]
        try:
            r = subprocess.run(cmd, capture_output=True, timeout=MIRROR_RSYNC_TIMEOUT)
        except subprocess.TimeoutExpired:
            _log(f"rsync timeout for {sid}")
            _touch_stamp(stamp)  # next call is throttled
            continue
        if r.returncode in (23, 24):  # partial transfer / files vanished: benign
            _log(f"rsync exit {r.returncode} (partial) for {sid}")
        elif r.returncode != 0:
            _log(f"rsync exit {r.returncode} for {sid}")
            _touch_stamp(stamp)  # throttle retries so the log cannot grow without bound
            continue
        _lock_down(dest)
        _touch_stamp(stamp)


def _lock_down(dest: str) -> None:
    """Owner-only perms: dirs 0700, files 0600 (0700 if the owner-exec bit was
    set, so scripts stay runnable). rsync -a copies symlinks AS symlinks and
    chmod follows them, so links are never touched (their targets may be
    outside the mirror); openrsync ignores --chmod, hence this pass. Each entry
    is lstat'ed first and only changed when its mode differs."""
    _chmod_private(dest, 0o700)
    for dp, dns, fns in os.walk(dest):
        for d in dns:
            _chmod_private(os.path.join(dp, d), 0o700)
        for f in fns:
            fp = os.path.join(dp, f)
            try:
                st = os.lstat(fp)
            except OSError:
                continue
            _chmod_private(fp, 0o700 if st.st_mode & 0o100 else 0o600)


def _sessions() -> List[Tuple[str, str, str]]:
    out: List[Tuple[str, str, str]] = []
    root = mirror_root()
    if not os.path.isdir(root):
        return out
    for enc in sorted(os.listdir(root)):
        ep = os.path.join(root, enc)
        if not os.path.isdir(ep):
            continue
        for sid in sorted(os.listdir(ep)):
            sp = os.path.join(ep, sid)
            if os.path.isdir(os.path.join(sp, "scratchpad")):
                out.append((enc, sid, sp))
    return out


def _newest_mtime(path: str) -> float:
    newest = 0.0
    for dp, _dn, fns in os.walk(path):
        for f in fns:
            try:
                newest = max(newest, os.path.getmtime(os.path.join(dp, f)))
            except OSError:
                pass
    return newest


def _printable(s: str) -> str:
    return "".join(c for c in s if c.isprintable())


def _other_sessions_exist(sid: str) -> bool:
    return any(
        os.path.basename(d) != sid
        for d in glob.glob(os.path.join(glob.escape(tmp_root()), "*", "*"))
        if os.path.isdir(d)
    )


def _born(path: str) -> float:
    st = os.stat(path)
    return getattr(st, "st_birthtime", st.st_ctime)


def restore(payload: Dict[str, object]) -> None:
    lines: List[str] = []
    sid = str(payload.get("session_id") or "")
    source = str(payload.get("source") or "")
    # Reboot signature: no other session dir under the tmp root. UNVERIFIED whether
    # the harness has already created this session's own dir by SessionStart; the
    # check therefore ignores this session's dir either way.
    if not _other_sessions_exist(sid):
        sess = [t for t in _sessions() if t[1] != sid]
        if sess:
            newest = max(sess, key=lambda t: _newest_mtime(t[2]))
            lines.append(
                f"[scratchpad_mirror] no other live session dirs (reboot?): {len(sess)} mirrored "
                f"session(s) under {_printable(mirror_root())}; newest {_printable(newest[2])}"
            )
    if SID_RE.match(sid):
        targets = [(d, e) for d, e, _s in find_scratchpads(payload)]
        if not targets:
            targets = [
                (os.path.join(tmp_root(), e, sid, "scratchpad"), e)
                for e, s2, _p in _sessions()
                if s2 == sid
            ]
        for dst, enc in targets:
            msrc = os.path.join(mirror_root(), enc, sid, "scratchpad")
            empty = (not os.path.isdir(dst)) or not os.listdir(dst)
            if not (empty and os.path.isdir(msrc) and _count(msrc)[0] > 0):
                continue
            if source and source not in RESTORE_SOURCES:
                # clear/compact: restore only if the pad is newer than the last mirror
                try:
                    if _born(dst) <= os.path.getmtime(os.path.join(mirror_root(), enc, sid, STAMP_NAME)):
                        continue
                except OSError:
                    continue
            mkdir700(dst)
            try:
                r = subprocess.run(["rsync", "-a", msrc + "/", dst + "/"], capture_output=True,
                                   timeout=RESTORE_RSYNC_TIMEOUT)
            except subprocess.TimeoutExpired:
                _log(f"restore timeout for {sid}")
                continue
            if r.returncode == 0:
                n, size = _count(dst)
                lines.append(
                    f"[scratchpad_mirror] restored {n} files ({size // 1024} KB) from {_printable(msrc)}"
                )
            else:
                _log(f"restore rsync exit {r.returncode} for {sid}")
    for ln in lines:
        print(ln)


def status() -> None:
    sess = _sessions()
    if not sess:
        print("no mirrored sessions")
        return
    for enc, sid, sp in sess:
        n, size = _count(os.path.join(sp, "scratchpad"))
        ts = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(_newest_mtime(sp)))
        print(f"{enc}/{sid}\t{n} files\t{size // 1024} KB\tlast {ts}")


def prune(days: int, apply: bool) -> None:
    cutoff = time.time() - days * 86400
    for enc, sid, sp in _sessions():
        if _newest_mtime(sp) < cutoff:
            print(f"{'removing' if apply else 'would remove'}: {sp}")
            if apply:
                shutil.rmtree(sp, ignore_errors=True)


def _read_payload() -> Dict[str, object]:
    try:
        raw = sys.stdin.read()
        data = json.loads(raw) if raw.strip() else {}
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def main(argv: List[str]) -> int:
    mode = argv[1] if len(argv) > 1 else ""
    try:
        if mode == "mirror":
            mirror(_read_payload())
        elif mode == "restore":
            restore(_read_payload())
        elif mode == "status":
            status()
        elif mode == "prune":
            days = 14
            if "--days" in argv:
                days = int(argv[argv.index("--days") + 1])
            prune(days, "--apply" in argv)
    except Exception as exc:  # fail open, always
        _log(f"{mode} error: {exc!r}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
