#!/usr/bin/env python3
"""write_gate -- PreToolUse:Edit|Write|NotebookEdit|MultiEdit ASK gate for governance-surface writes (plan P6, Gate 8).

WHY: memory files, every CLAUDE.md, agent/rule/standards/oversight docs, skills, primers and settings are
the rules the whole fleet runs on. A silent edit to one of them (by an agent, or by the client's background
memory writer) changes behavior everywhere with no human in the loop. This gate returns
permissionDecision "ask" (never deny) so the operator approves each write.

INACTIVE BY DEFAULT. The whole family (this gate, write_gate_bash.py's dispatcher arm, write_snapshot.py,
write_gate_report.py) does nothing unless BOTH hold: (a) its hooks are registered in settings.json
(PreToolUse + PostToolUse on Edit|Write|NotebookEdit|MultiEdit, SessionStart; the Bash half rides the
already-registered dispatcher), and (b) the marker file ~/.claude/.write_gate_on exists. Creating the marker
alone therefore switches on only the Bash half. Activation is the lead's last step (plan section 2 step 4:
"Land the write gate LAST"); the ordered checklist is docs/subsystems/gate-chain.md, "Gate 8 -- Activation
checklist".

BYPASS (OPERATOR-ONLY): removing the marker, or CSA_NO_WRITE_GATE=1 in the hook's own environment (this
family only); CSA_DISABLE_HOOKS=1 disables every hook. These are the operator's switches, not an agent's: an
agent that removes the marker or edits the gate's own files is bypassing a control. Removing the marker is
not silent, though: write_gate_report.py prints "write gate INACTIVE" at the next SessionStart whenever the
state directory proves the gate was once active.

The gated-path list lives in ONE file, knowledge/write_gate_paths.json, read by this module and by
write_gate_bash.py / write_snapshot.py / write_gate_report.py (they import the helpers below). Matching is
CASE-INSENSITIVE (this machine's volume is: `claude.md` IS `CLAUDE.md`); over-asking on a case-sensitive
volume is the accepted price. WRITE_GATE_PATHS (an alternate config file) is a TEST SEAM: it is honored
only while pytest is running (PYTEST_CURRENT_TEST set), never in a live hook.

OUT-OF-GATE CHANGE: when the target already differs from the hash the gate last saw (snapshot.json), the
file was changed by something that bypassed this gate since the last baseline. The ask says so, the path is
queued in .write_gate_state/pending.json and the next SessionStart report prints it, so an approved edit
cannot launder an earlier unapproved one (PostToolUse refreshes the hash after an approved write).

RESIDUAL HOLE: an arbitrary script (or any tool this gate does not see) that writes a gated path is not
detectable. The SessionStart backstop (write_gate_report.py) reports such changes after the fact.
In an unattended run `ask` acts as deny, by design.

Fails open on any error.
"""
from __future__ import annotations

import functools
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _lib  # noqa: E402

HOOK_NAME = "write_gate"
MARKER_NAME = ".write_gate_on"
KILL_SWITCH = "CSA_NO_WRITE_GATE"
EDIT_TOOLS = ("Edit", "Write", "NotebookEdit", "MultiEdit")
_HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(_HERE, "..", "knowledge", "write_gate_paths.json")

OUT_OF_GATE_NOTE = (" NOTE: this file was changed OUTSIDE the gate since the last baseline (a Bash/script write, "
                    "the client, or a pull); review the whole file, not just this edit.")


def home() -> str:
    return os.environ.get("HOME") or os.path.expanduser("~")


def marker_path() -> str:
    return os.path.join(home(), ".claude", MARKER_NAME)


def config_path() -> str:
    """The gated-path config: knowledge/write_gate_paths.json. WRITE_GATE_PATHS overrides it ONLY under pytest."""
    override = os.environ.get("WRITE_GATE_PATHS")
    if override and os.environ.get("PYTEST_CURRENT_TEST"):
        return override
    return CONFIG_PATH


def active() -> bool:
    """True only when the gate is switched on (marker present) and not killed."""
    if _lib.disabled() or os.environ.get(KILL_SWITCH) == "1":
        return False
    return os.path.exists(marker_path())


def inactive_reason() -> str | None:
    """Why the gate is NOT active (for the SessionStart notice), or None when it is active."""
    if _lib.disabled():
        return "CSA_DISABLE_HOOKS=1"
    if os.environ.get(KILL_SWITCH) == "1":
        return f"{KILL_SWITCH}=1"
    if not os.path.exists(marker_path()):
        return "marker missing"
    return None


def _glob_to_regex(glob: str) -> re.Pattern:
    g = glob
    if g.startswith("~/"):
        g = home().rstrip("/") + "/" + g[2:]
    out = ["^"]
    i = 0
    while i < len(g):
        c = g[i]
        if g.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif g.startswith("**", i):
            out.append(".*")
            i += 2
        elif c == "*":
            out.append("[^/]*")
            i += 1
        elif c == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(c))
            i += 1
    out.append("$")
    return re.compile("".join(out), re.IGNORECASE)


@functools.lru_cache(maxsize=8)
def _load(config_file: str, home_dir: str):
    with open(config_file, encoding="utf-8") as fh:
        cfg = json.load(fh)
    gated = [_glob_to_regex(p) for p in cfg.get("gated", [])]
    exempt = [_glob_to_regex(p) for p in cfg.get("exempt", [])]
    return gated, exempt


def load_patterns():
    return _load(config_path(), home())


def resolve(path: str, cwd: str | None = None) -> list[str]:
    """Absolute, normalised candidate spellings of `path` (plain + symlink-resolved)."""
    p = path.strip()
    if not p:
        return []
    h = home().rstrip("/")
    if p == "~" or p.startswith("~/"):
        p = h + p[1:]
    p = p.replace("${HOME}", h).replace("$HOME", h)
    # Any other unresolved variable: stand in a neutral segment so the suffix still matches (over-ask, never miss).
    p = re.sub(r"\$\{[^}]*\}|\$[A-Za-z_][A-Za-z0-9_]*", "_VAR_", p)
    if not os.path.isabs(p):
        p = os.path.join(cwd or os.getcwd(), p)
    cands = [os.path.normpath(p)]
    try:
        real = os.path.realpath(p)
        if real not in cands:
            cands.append(real)
    except Exception:
        pass
    return cands


def is_gated(path: str, cwd: str | None = None) -> bool:
    if not path or not isinstance(path, str):
        return False
    try:
        gated, exempt = load_patterns()
    except Exception:
        return False  # unreadable config: fail open
    for cand in resolve(path, cwd):
        if any(r.match(cand) for r in exempt):
            continue
        if any(r.match(cand) for r in gated):
            return True
    return False


def message_for(path: str) -> str:
    return (f"{HOOK_NAME}: write to a governed file ({path}). Memory, CLAUDE.md, agent/rule/standards docs, skills, "
            "primers and settings change fleet behavior; the operator approves each write (plan P6). "
            "Approve only if this exact edit was requested.")


def _target(ev: dict) -> str:
    ti = ev.get("tool_input") or {}
    if not isinstance(ti, dict):
        return ""
    for key in ("file_path", "notebook_path", "path"):
        v = ti.get(key)
        if isinstance(v, str) and v:
            return v
    return ""


def decide(ev: dict) -> str | None:
    """Gated path for an Edit/Write/NotebookEdit/MultiEdit event, else None."""
    if _lib.tool_name(ev) not in EDIT_TOOLS:
        return None
    t = _target(ev)
    cwd = ev.get("cwd") if isinstance(ev.get("cwd"), str) else None
    return t if t and is_gated(t, cwd) else None


def out_of_gate_note(path: str, cwd: str | None = None) -> str:
    """OUT_OF_GATE_NOTE when `path` no longer matches the hash the gate last saw (and queue it for the
    SessionStart report), else "". Fails open: any error returns ""."""
    try:
        import write_snapshot as ws  # lazy: write_snapshot imports this module

        return OUT_OF_GATE_NOTE if ws.check_out_of_gate(path, cwd) else ""
    except Exception:
        return ""


def main() -> int:
    if not active():
        return 0
    try:
        ev = _lib.read_event()
        t = decide(ev)
        if t:
            cwd = ev.get("cwd") if isinstance(ev.get("cwd"), str) else None
            note = out_of_gate_note(t, cwd)
            _lib.log(HOOK_NAME, "ask", reason="gated-path", path=t[:500], out_of_gate=bool(note))
            _lib.emit_pretooluse_ask(message_for(t) + note)
    except Exception:
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
