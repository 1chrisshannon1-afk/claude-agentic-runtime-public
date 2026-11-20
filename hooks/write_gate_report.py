#!/usr/bin/env python3
"""write_gate_report -- SessionStart backstop for the P6 write gate (Gate 8).

Prints one line per governed file that CHANGED, APPEARED or VANISHED since the previous report, comparing
current content hashes against ~/.claude/.write_gate_state/snapshot.json (see write_snapshot.py): memory
files (~/.claude/projects/*/memory/**) and governed files of ~/.claude and the session repo (tracked,
untracked-not-ignored, and the gitignored settings*.json singletons). For a file the line also names its last
commit (`git log -1`). Approved Edit/Write changes were already folded into the snapshot by the PostToolUse
hook, so what is reported here was written by something that bypassed the gate (a Bash/script write, a client
background writer, another machine's pull) -- the residual hole the PreToolUse gates cannot see. It also
prints every path the PreToolUse gate queued as "changed outside the gate" (pending.json): an approved edit
refreshes the hash, so without the queue it would launder an earlier unapproved change to the same file.

If the state directory exists (the gate was active once) but the marker is gone, it prints one
"write gate INACTIVE" line instead: removing the marker is an operator decision and must never be silent.

Each reported change is logged (paths only) BEFORE the snapshot is rebaselined, so the ledger keeps the
evidence the rebaseline erases. After reporting it REBASELINES, so each change is reported once ("since last
session start"). First run (no snapshot): builds the baseline silently and reports nothing.

INACTIVE unless registered in settings.json AND ~/.claude/.write_gate_on exists (and CSA_NO_WRITE_GATE /
CSA_DISABLE_HOOKS unset). Output is ONE JSON object {systemMessage, hookSpecificOutput.additionalContext}, the
same shape as permissions_growth_report.py plus additionalContext, so the OPERATOR sees it as well as the
model. Fails open; never blocks.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _lib  # noqa: E402
import write_gate as wg  # noqa: E402
import write_snapshot as ws  # noqa: E402

HOOK_NAME = "write_gate_report"
MAX_LINES = 25
MAX_LOGGED = 200


def _last_commit(path: str) -> str:
    try:
        d = os.path.dirname(path)
        r = subprocess.run(["git", "-C", d, "log", "-1", "--format=%h %s", "--", os.path.basename(path)],
                           capture_output=True, text=True, timeout=5)
        return r.stdout.strip()[:80] if r.returncode == 0 else ""
    except Exception:
        return ""


def _short(path: str) -> str:
    return path.replace(wg.home(), "~", 1)


def diff_entries(old: dict, new: dict) -> list[tuple[str, str]]:
    """Sorted (kind, path) for every NEW / REMOVED / CHANGED governed file. No git, no I/O."""
    out = []
    for p in sorted(set(old) | set(new)):
        if p not in old:
            out.append(("NEW", p))
        elif p not in new:
            out.append(("REMOVED", p))
        elif old[p] != new[p]:
            out.append(("CHANGED", p))
    return out


def format_entry(kind: str, path: str) -> str:
    extra = ""
    if kind != "REMOVED":
        c = _last_commit(path)
        extra = f" (last commit: {c})" if c else " (untracked or uncommitted)"
    return f"write_gate_report: {kind} {_short(path)}{extra}"


def diff_snapshots(old: dict, new: dict, limit: int | None = None) -> list[str]:
    """Report lines for the differences. `limit` truncates BEFORE the per-file `git log` is spent, so a pull that
    touches hundreds of governed files costs `limit` subprocesses, not hundreds."""
    entries = diff_entries(old, new)
    extra = 0
    if limit is not None and len(entries) > limit:
        extra = len(entries) - limit
        entries = entries[:limit]
    lines = [format_entry(k, p) for k, p in entries]
    if extra:
        lines.append(f"write_gate_report: ... and {extra} more governed-file changes")
    return lines


def report(cwd: str | None = None) -> list[str]:
    new = ws.build_snapshot(cwd)
    with ws.state_lock():
        old = ws.load_snapshot()
        if old is None:
            ws.save_snapshot(new)
            return []  # first run: silent baseline
        # Entries outside this session's coverage (another repo's files, from a session started elsewhere) are
        # neither diffed nor dropped: carry them forward unchanged.
        covered = [os.path.realpath(os.path.join(wg.home(), ".claude", "projects")) + os.sep]
        covered += [os.path.realpath(r).rstrip(os.sep) + os.sep for r in ws.repo_roots(cwd)]
        carried = {p: h for p, h in old.items() if not any(p.startswith(c) for c in covered)}
        old_cov = {p: h for p, h in old.items() if p not in carried}
        entries = diff_entries(old_cov, new)
        pending = ws.read_and_clear_pending(already_locked=True)
        seen = {p for _k, p in entries}
        late = [p for p in pending if p not in seen]
        if entries or late:
            # Evidence first, rebaseline second: the rebaseline below erases what the hashes showed.
            _lib.log(HOOK_NAME, "report",
                     changes=[f"{k} {p}" for k, p in entries[:MAX_LOGGED]],
                     out_of_gate=late[:MAX_LOGGED])
        ws.save_snapshot({**carried, **new})
    lines = diff_snapshots(old_cov, new, MAX_LINES)
    room = max(0, MAX_LINES - len(entries))
    for p in late[:room]:
        lines.append(f"write_gate_report: CHANGED-OUTSIDE-GATE {_short(p)} (an approved edit followed; "
                     "review the whole file)")
    if len(late) > room:
        lines.append(f"write_gate_report: ... and {len(late) - room} more out-of-gate changes")
    return lines


def inactive_line() -> str | None:
    """One-line notice when the gate WAS active (state dir exists) but is not now; None otherwise."""
    reason = wg.inactive_reason()
    if reason is None or reason == "CSA_DISABLE_HOOKS=1":
        return None
    if not os.path.isdir(ws.state_dir()):
        return None  # never activated: nothing to announce
    return (f"write_gate_report: write gate INACTIVE ({reason}). Governed-file writes are no longer asked about "
            "and the hash backstop is paused; only the operator turns the gate off (re-create ~/.claude/.write_gate_on "
            "to restore it).")


def emit(lines: list[str]) -> None:
    text = "\n".join(lines)
    print(json.dumps({"systemMessage": text,
                      "hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": text}}))


def main() -> int:
    try:
        if not wg.active():
            notice = inactive_line()
            if notice:
                _lib.log(HOOK_NAME, "inactive-notice", reason=wg.inactive_reason())
                emit([notice])
            return 0
        ev = _lib.read_event()
        cwd = ev.get("cwd") if isinstance(ev.get("cwd"), str) else None
        lines = report(cwd)
        if lines:
            emit(lines)
    except Exception:
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
