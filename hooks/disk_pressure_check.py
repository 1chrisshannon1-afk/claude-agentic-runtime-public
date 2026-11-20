#!/usr/bin/env python3
"""disk_pressure_check — SessionStart tripwire for the 2026-09-19 disk-full
incident. WARNS loudly when disk usage crosses 85%/92%; NEVER deletes
anything itself. Also hosts the MEMORY.md byte-budget warning (see "MEMORY.md
BYTE BUDGET" below), which shares this module only because it is already
registered for SessionStart.

WHY THIS EXISTS
----------------
Disk hit 100% and blocked every session on the machine (see
`~/.claude/scripts/disk_janitor.sh`'s own header comment for the full
root-cause history: /private/tmp/claude-501/ grew to 332G, one repo's
.claude/worktrees/ grew to 102G with zero reaping mechanism anywhere). A
reaper alone is not a permanent control -- it only runs on its own schedule
(daily) or when someone remembers to invoke it by hand. This hook is the
early-warning half: it fires at the START of every session (a checkpoint
that already runs constantly across this operator's many concurrent
windows, exactly like `settings_drift_guard.py`), so a climbing disk gets
surfaced in-session, in context, well before it becomes an outage.

**This hook never deletes anything.** An earlier draft of this control
proposed auto-running the janitor at 92% usage; that was explicitly
REJECTED during review as unsafe -- an automatic deletion triggered from a
SessionStart hook, running with no operator watching and no dry-run step,
is exactly the kind of silent, high-blast-radius action this runtime's own
operating contract (~/.claude/CLAUDE.md) treats as needing human judgment.
This hook's entire job is: measure, decide whether to warn, print the
warning (with the exact command to run), and get out of the way. The
`disk_janitor.sh` command it prints ALSO defaults to dry-run -- so even a
human following this hook's own advice literally cannot accidentally
delete anything without a second, deliberate `--apply` step.

THE MOUNT-POINT TRAP (verified 2026-09-19 -- read before "simplifying" this)
-----------------------------------------------------------------------------
On this machine (and any modern macOS with the sealed-system-volume / Data-
volume split), `df /`'s own `Capacity` column reports usage against the
tiny, near-empty SYSTEM snapshot volume (18G, ~23% used) -- NOT the volume
that `/private/tmp`, `/Users`, and every repo on this machine actually live
on (`/System/Volumes/Data`, the volume genuinely under pressure, measured
94% used the same day `df /` read 23%). A check written against `df -h /`
alone would NEVER fire this tripwire, no matter how full the real,
user-data-bearing volume gets -- which is precisely the failure mode this
hook exists to close. `shutil.disk_usage(HOME)` (used below) is NOT
vulnerable to this: verified 2026-09-19 that Python's stdlib call resolves
to the underlying APFS CONTAINER's real block stats (93.62% used) even
when given the tiny system volume's own mountpoint, because `statvfs()`
reports container-level free space by construction on a shared-container
filesystem. Checking a real, always-present, non-root-owned path
(`HOME`, which is guaranteed to resolve onto the Data volume on this
machine) rather than bare `/` is a second, independent belt-and-suspenders
guard against ever silently checking the wrong volume again.

THRESHOLDS
----------
* >=85% used: WARN (loud but non-blocking) -- named "you're getting close,
  a good moment to run the janitor in dry-run and see what it would find."
* >=92% used: WARN, more urgent language, and explicitly suggests --apply.
  Still never runs anything itself -- see the rejected-auto-run note above.
* <85%: silent, no output at all (this hook is not a status dashboard; it
  is a tripwire, and a tripwire that chatters below its threshold trains
  the operator to ignore it).

MEMORY.md BYTE BUDGET (added 2026-10-20, context-prefix-diet plan P4.3,
closes OtherApp #nnnn)
----------------------------------------------------------------------
Each project's auto-memory index (`~/.claude/projects/<escaped cwd>/memory/
MEMORY.md`) is loaded into the context prefix of every session in that
project, so its size is a standing token cost. `pre_commit_ratchet.py`'s M2
size ratchet cannot see it (the `projects/` tree is gitignored, so no
pre-commit hook ever has it staged); this SessionStart check is the
enforcement point that can. After the disk check, this module:

  1. reads the hook payload's `cwd` from stdin (falling back to the process
     cwd when the payload has none, or when stdin is a terminal);
  2. derives the project directory name by replacing EVERY non-alphanumeric
     character of the cwd with "-". Checked 2026-10-20 against 60 recorded
     (cwd, project dir) pairs under `projects/`: 58 matched this rule (a "/"
     alone is NOT enough -- "." and "_" are replaced too, e.g.
     `/Users/x/Product/.claude/worktrees/a_b` ->
     `-Users-x-Product--claude-worktrees-a-b`). UNVERIFIED, so treat the rule
     as a best match rather than the client's contract: a main session
     launched inside a worktree or a subdirectory, a compact/resume
     SessionStart after a `cd`, and cwd names over 200 characters. A cwd that
     maps to no project directory just finds no MEMORY.md and stays silent;
  3. measures `memory/MEMORY.md` in bytes (missing file: silent);
  4. compares it with the `memory` section of `knowledge/size_budgets.json`:
     `default_bytes`, overridden per project by `projects[<escaped dir>]`;
  5. when the file is strictly larger than its budget, prints ONE line to
     stdout naming the file, its size and the budget and saying trimming is
     `/trim-memory`'s job. At or under budget, or no file: prints nothing.

WARN ONLY. Blocking is a later decision recorded on #nnnn; a SessionStart
hook never blocks. An ABSENT budgets file means no budget is configured: the
check is silent (no stdout, no stderr, no ledger row) and is not an error. An
unreadable or malformed budgets file (or a malformed entry for THIS project)
prints one line to STDERR and nothing to stdout; an unrelated project's
malformed override is not examined. The
whole memory check can be silenced on its own with `CSA_NO_MEMORY_BUDGET_CHECK=1`;
`CSA_NO_DISK_PRESSURE_CHECK=1` / `CSA_DISABLE_HOOKS=1` silence the module
including this check. The disk output is unchanged. The memory check never
edits or deletes MEMORY.md.

FAILS OPEN, ALWAYS: any error resolving disk usage, HOME, or anything else
is a silent no-op -- a bug in THIS hook must never block a session from
starting, which is the one thing a SessionStart hook can never do. Every
outcome of the disk check (warned-85, warned-92, ok, disabled, or a failure)
is logged via `_lib.log`, mirroring `settings_drift_guard.py`'s own logging
discipline; the memory check logs only its non-silent outcomes
(`memory-over-budget`, which carries the project, size and budget,
`memory-budget-unusable`, `memory-check-error`).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sys

_HOOKS_DIR = os.path.dirname(os.path.abspath(__file__))
if _HOOKS_DIR not in sys.path:  # pragma: no cover - conftest pre-seeds sys.path
    sys.path.insert(0, _HOOKS_DIR)

import _lib  # noqa: E402  (import after sys.path shim, mirrors sibling modules)

HOOK = "disk_pressure_check"

# Per-module rollback lever, mirroring every sibling SessionStart guard's own
# escape hatch (see settings_drift_guard.py's DISABLE_VAR). Without one, the
# only way to silence a misfiring instance of THIS module specifically is
# CSA_DISABLE_HOOKS=1, which also switches off every other hook in the chain.
DISABLE_VAR = "CSA_NO_DISK_PRESSURE_CHECK"

WARN_THRESHOLD_PCT = 85.0
URGENT_THRESHOLD_PCT = 92.0

JANITOR_SCRIPT = "~/.claude/scripts/disk_janitor.sh"

# Independent kill switch for the MEMORY.md budget check alone (the disk check
# keeps its own DISABLE_VAR above, which also silences this check).
MEMORY_DISABLE_VAR = "CSA_NO_MEMORY_BUDGET_CHECK"

# The budgets file (runtime-relative) and the section this check reads.
SIZE_BUDGETS_REL = os.path.join("knowledge", "size_budgets.json")
MEMORY_SECTION = "memory"
TRIM_COMMAND = "/trim-memory"


def _disabled_by_operator(environ: dict | None = None) -> bool:
    env = os.environ if environ is None else environ
    return env.get(DISABLE_VAR, "") == "1"


def compute_usage_pct(path: str) -> float | None:
    """Pure-ish: percent used at `path`'s filesystem, or None on any
    failure. Never raises. See module docstring's "MOUNT-POINT TRAP"
    section for why `path` should be HOME (or another real, always-present
    user path) rather than bare "/" on this class of machine.
    """
    try:
        usage = shutil.disk_usage(path)
    except Exception:
        return None
    if usage.total <= 0:
        return None
    return (usage.used / usage.total) * 100.0


def classify(pct: float) -> str:
    """Pure: one of "ok" / "warn" / "urgent" for a given usage percentage.
    Boundary values (exactly 85.0 / 92.0) count as crossed (>=), matching
    the module docstring's own threshold language.
    """
    if pct >= URGENT_THRESHOLD_PCT:
        return "urgent"
    if pct >= WARN_THRESHOLD_PCT:
        return "warn"
    return "ok"


def format_message(pct: float, level: str, path: str) -> str:
    pct_str = f"{pct:.1f}%"
    if level == "urgent":
        lines = [
            f"[disk_pressure_check] URGENT: disk usage is {pct_str} at {path} "
            f"(>= {URGENT_THRESHOLD_PCT:.0f}% threshold).",
            "  This is the same danger zone that blocked every session on this",
            "  machine on 2026-09-19. This hook NEVER deletes anything itself --",
            "  run the reaper yourself:",
            f"    bash {JANITOR_SCRIPT}                 # dry run first -- see what it finds",
            f"    bash {JANITOR_SCRIPT} --apply          # then actually reclaim",
        ]
    else:
        lines = [
            f"[disk_pressure_check] WARNING: disk usage is {pct_str} at {path} "
            f"(>= {WARN_THRESHOLD_PCT:.0f}% threshold).",
            "  Worth a look before it becomes urgent. Dry-run the reaper to see",
            "  what it would reclaim (nothing is deleted until you pass --apply):",
            f"    bash {JANITOR_SCRIPT}",
        ]
    return "\n".join(lines)


class MemoryBudgetError(Exception):
    """The `memory` budget could not be determined (file or entry unusable)."""


def project_dir_name(cwd: str) -> str:
    """Pure: the client's project directory name for `cwd` -- every
    non-alphanumeric character becomes "-". See the module docstring.
    """
    return re.sub(r"[^A-Za-z0-9]", "-", cwd)


def memory_file_path(cwd: str, claude_dir: str) -> str:
    """Pure: absolute path of the project's MEMORY.md for `cwd`."""
    return os.path.join(claude_dir, "projects", project_dir_name(cwd), "memory", "MEMORY.md")


def _positive_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def memory_budget_bytes(doc: object, project: str) -> int:
    """Pure: the byte budget for `project` from a parsed size_budgets.json.

    `memory.default_bytes`, overridden by `memory.projects[project]` when that
    key exists. Raises MemoryBudgetError when the section or the entry that
    applies to this project is malformed (an unrelated project's override is
    never examined).
    """
    if not isinstance(doc, dict) or not isinstance(doc.get(MEMORY_SECTION), dict):
        raise MemoryBudgetError(f"no '{MEMORY_SECTION}' section in {SIZE_BUDGETS_REL}")
    section = doc[MEMORY_SECTION]
    default = section.get("default_bytes")
    if not _positive_int(default):
        raise MemoryBudgetError(f"'{MEMORY_SECTION}.default_bytes' is not a positive integer")
    overrides = section.get("projects", {})
    if not isinstance(overrides, dict):
        raise MemoryBudgetError(f"'{MEMORY_SECTION}.projects' is not an object")
    if project in overrides:
        override = overrides[project]
        if not _positive_int(override):
            raise MemoryBudgetError(
                f"'{MEMORY_SECTION}.projects.{project}' is not a positive integer"
            )
        return override
    return default


def load_memory_budget(claude_dir: str, project: str) -> int | None:
    """The budget for `project`, read from `<claude_dir>/knowledge/size_budgets.json`,
    or None when that file does not exist (no budget configured -- not an
    error). Raises MemoryBudgetError if the file is unreadable or malformed.
    """
    budgets_path = os.path.join(claude_dir, SIZE_BUDGETS_REL)
    try:
        with open(budgets_path, encoding="utf-8") as fh:
            doc = json.load(fh)
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        raise MemoryBudgetError(f"cannot read {budgets_path}: {type(exc).__name__}") from exc
    return memory_budget_bytes(doc, project)


def format_memory_warning(path: str, size: int, budget: int) -> str:
    """Pure: the single warning line."""
    return (
        f"[disk_pressure_check] MEMORY.md is over its byte budget: {size} bytes > "
        f"{budget} budget ({path}). Trimming is {TRIM_COMMAND}'s job; this hook never edits it."
    )


def memory_overage(cwd: str, claude_dir: str) -> tuple[str, int, int] | None:
    """(path, size, budget) when the project's MEMORY.md is strictly over its
    budget, else None (no MEMORY.md, no budgets file, or at/under budget).
    Raises MemoryBudgetError when the file exists but its budget cannot be
    determined; the budgets file is not read at all when there is no MEMORY.md.
    """
    path = memory_file_path(cwd, claude_dir)
    if not os.path.isfile(path):
        return None
    size = os.path.getsize(path)
    budget = load_memory_budget(claude_dir, project_dir_name(cwd))
    if budget is None or size <= budget:
        return None
    return path, size, budget


def check_memory_budget(cwd: str, claude_dir: str) -> str | None:
    """The warning line when the project's MEMORY.md is strictly over budget,
    else None. Same contract (and exceptions) as `memory_overage`.
    """
    over = memory_overage(cwd, claude_dir)
    if over is None:
        return None
    return format_memory_warning(*over)


def _read_event() -> dict:
    """The hook payload, or {} -- never blocks on a terminal stdin."""
    try:
        if sys.stdin is None or sys.stdin.isatty():
            return {}
    except Exception:
        return {}
    return _lib.read_event()


def _stderr_note(message: str) -> None:
    """One line to stderr; never raises."""
    try:
        print(f"[disk_pressure_check] {message}".replace("\n", " "), file=sys.stderr)
    except Exception:
        pass


def _run_memory_check() -> None:
    """MEMORY.md byte-budget check. Never raises: stdout gets at most the one
    warning line; any failure becomes one stderr line.
    """
    try:
        if os.environ.get(MEMORY_DISABLE_VAR, "") == "1":
            return
        cwd = _lib.cwd(_read_event())
        over = memory_overage(cwd, _lib.CLAUDE_DIR)
        if over is not None:
            path, size, budget = over
            print(format_memory_warning(path, size, budget))
            _lib.log(
                HOOK,
                "memory-over-budget",
                project=project_dir_name(cwd),
                size=size,
                budget=budget,
            )
    except MemoryBudgetError as exc:
        _stderr_note(f"memory budget check skipped: {exc}")
        try:
            _lib.log(HOOK, "memory-budget-unusable", error=str(exc))
        except Exception:
            pass
    except Exception as exc:
        _stderr_note(f"memory budget check failed: {type(exc).__name__}: {exc}")
        try:
            _lib.log(HOOK, "memory-check-error", error=str(exc))
        except Exception:
            pass


def _run_disk_check() -> None:
    """The disk-pressure check (unchanged behaviour); never raises."""
    try:
        home = os.environ.get("HOME") or os.path.expanduser("~")
        if not home or not os.path.isdir(home):
            _lib.log(HOOK, "no-home-path")
            return

        pct = compute_usage_pct(home)
        if pct is None:
            _lib.log(HOOK, "usage-unresolvable", path=home)
            return

        level = classify(pct)
        if level == "ok":
            _lib.log(HOOK, "ok", pct=round(pct, 1))
            return

        print(format_message(pct, level, home))
        _lib.log(HOOK, f"warned-{level}", pct=round(pct, 1), path=home)
    except Exception as exc:
        # _lib.log is itself best-effort/never-raises (see its own
        # docstring), so calling it from this handler is safe even if the
        # failure above was catastrophic.
        try:
            _lib.log(HOOK, "internal-error", error=str(exc))
        except Exception:
            pass


def main() -> int:
    """SessionStart entrypoint. Always exits 0 -- never blocks a session."""
    try:
        if _lib.disabled() or _disabled_by_operator():
            _lib.log(HOOK, "disabled")
            return 0
    except Exception as exc:
        try:
            _lib.log(HOOK, "internal-error", error=str(exc))
        except Exception:
            pass
        return 0
    _run_disk_check()
    _run_memory_check()
    return 0


if __name__ == "__main__":  # pragma: no cover - entrypoint
    sys.exit(main())
