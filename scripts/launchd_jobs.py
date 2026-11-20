#!/usr/bin/env python3
"""Render, diff, inspect and install launchd jobs from one declarative list.

The job list (default ``~/.claude/schedules/launchd_jobs.json``) is the single
source for every scheduled job. This tool renders it to plists and converges
``~/Library/LaunchAgents`` on it.

    launchd_jobs.py list | validate | render | diff | status | install | uninstall

Read-only commands: list, validate, render (writes only to --out), diff (pure
file comparison, never calls launchctl), status (launchctl list/print only).
Mutating commands (install, uninstall) refuse to do anything without --apply.

Value tokens inside the list: ``${HOME}``, ``${LOCAL:key}`` (from the untracked
overlay file next to the list) and ``${REPO:slug}`` (from
knowledge/repo_registry.json). Any other ``$``, or a token that cannot be
resolved, is a jobs-file-invalid error.

Stdlib only; Python 3.9 safe (launchd jobs run /usr/bin/python3).
"""

from __future__ import annotations

import argparse
import copy
import datetime as dt
import difflib
import itertools
import json
import os
import plistlib
import pwd
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence, Tuple

SCHEMA_VERSION = 1
EXPECTED_STATES = ("loaded", "unloaded")
LAUNCH_FORMS = ("direct", "bash-c-exec")
MANAGED_PREFIXES = ("com.oversight.", "com.operator.")
REAL_LAUNCHCTL_PATHS = ("/bin/launchctl", "/usr/bin/launchctl")
JOB_KEYS = frozenset(
    {
        "label",
        "expected_state",
        "heartbeat_audited",
        "cadence",
        "schedule",
        "run_at_load",
        "command",
        "working_dir",
        "env",
        "env_defaults",
        "stdout",
        "stderr",
        "end_date",
        "script_cutoff",
        "end_condition",
        "note",
    }
)
CALENDAR_RANGES = {
    "Minute": (0, 59),
    "Hour": (0, 23),
    "Weekday": (0, 7),
    "Day": (1, 31),
    "Month": (1, 12),
}
# Characters allowed in a bash -c exec string. The literal at-sign is written
# as an escape so this file carries no raw at-sign.
_SAFE_ARG_RE = re.compile("^[A-Za-z0-9_\\x40%+=:,./ -]*$")
_TOKEN_RE = re.compile(r"\$\{(HOME|LOCAL:[A-Za-z0-9_.-]+|REPO:[A-Za-z0-9_.-]+)\}")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

Plist = Dict[str, object]


class JobsFileInvalid(Exception):
    """The job list (or its overlay) failed validation."""


class UsageError(Exception):
    """Bad command-line usage; exit 2."""


# ---------------------------------------------------------------------------
# Context: every external dependency is injectable for tests
# ---------------------------------------------------------------------------


class Launchctl:
    """The only place launchctl is invoked."""

    def __init__(self, path: str) -> None:
        self.path = path
        self.mutations = 0
        self.calls = 0

    def run(self, args: Sequence[str], mutating: bool = False) -> Tuple[int, str]:
        self.calls += 1
        if mutating:
            self.mutations += 1
        try:
            proc = subprocess.run(
                [self.path] + list(args),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                universal_newlines=True,
                timeout=60,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            return 127, "launchctl-unavailable: %s" % exc
        return proc.returncode, proc.stdout or ""


def plutil_to_json(path: Path) -> Optional[Plist]:
    """Read a plist via `plutil -convert json`; None when plutil cannot."""
    exe = shutil.which("plutil")
    if not exe:
        return None
    try:
        proc = subprocess.run(
            [exe, "-convert", "json", "-o", "-", "--", str(path)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            universal_newlines=True,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    try:
        data = json.loads(proc.stdout)
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


class Ctx:
    def __init__(
        self,
        home: Path,
        agents_dir: Path,
        schedules_dir: Path,
        launchctl: Launchctl,
        uid: int,
        today: dt.date,
        plutil: Callable[[Path], Optional[Plist]] = plutil_to_json,
        registry: Optional[Path] = None,
        poll_interval: float = 0.25,
        bootout_timeout: float = 10.0,
    ) -> None:
        self.home = home
        self.agents_dir = agents_dir
        self.schedules_dir = schedules_dir
        self.launchctl = launchctl
        self.uid = uid
        self.today = today
        self.plutil = plutil
        self.registry = registry
        self.poll_interval = poll_interval
        self.bootout_timeout = bootout_timeout
        self.domain = "gui/%d" % uid



# ---------------------------------------------------------------------------
# Loading and validation
# ---------------------------------------------------------------------------


def _load_json(path: Path, what: str) -> object:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise JobsFileInvalid("cannot read %s %s: %s" % (what, path, exc))
    except ValueError as exc:
        raise JobsFileInvalid("%s %s is not valid JSON: %s" % (what, path, exc))


def _load_registry(path: Optional[Path], home: Path) -> Dict[str, str]:
    if path is None or not path.is_file():
        return {}
    data = _load_json(path, "repo registry")
    out: Dict[str, str] = {}
    repos = data.get("repos") if isinstance(data, dict) else None
    if isinstance(repos, dict):
        for slug, entry in repos.items():
            root = None if not isinstance(entry, dict) else entry.get("root")
            if isinstance(root, str) and root:
                if root == "~" or root.startswith("~/"):
                    root = str(home) + root[1:]
                out[slug] = root
    return out


def _make_substituter(
    home: Path, local: Dict[str, str], repos: Dict[str, str]
) -> Callable[[str, str], str]:
    def sub(value: str, where: str) -> str:
        def repl(match: "re.Match[str]") -> str:
            token = match.group(1)
            if token == "HOME":
                return str(home)
            kind, _, key = token.partition(":")
            table = local if kind == "LOCAL" else repos
            if key not in table:
                raise JobsFileInvalid(
                    "unresolved token ${%s} in %s" % (token, where)
                )
            return table[key]

        out = _TOKEN_RE.sub(repl, value)
        if "$" in out:
            raise JobsFileInvalid(
                "unsupported or unresolved '$' in %s: %r" % (where, value)
            )
        return out

    return sub


def _walk(value: object, fn: Callable[[str, str], str], where: str) -> object:
    if isinstance(value, str):
        return fn(value, where)
    if isinstance(value, list):
        return [_walk(v, fn, where) for v in value]
    if isinstance(value, dict):
        return {k: _walk(v, fn, "%s.%s" % (where, k)) for k, v in value.items()}
    return value


def _cadence_fn() -> Optional[Callable[[str], Optional[float]]]:
    hooks = Path(__file__).resolve().parent.parent / "hooks"
    if str(hooks) not in sys.path:
        sys.path.insert(0, str(hooks))
    try:
        import heartbeat_audit  # type: ignore

        return heartbeat_audit.cadence_seconds
    except Exception:
        return None


def _check_calendar(label: str, entries: object) -> None:
    if not isinstance(entries, list) or not entries:
        raise JobsFileInvalid("%s: schedule.calendar must be a non-empty list" % label)
    for entry in entries:
        if not isinstance(entry, dict) or not entry:
            raise JobsFileInvalid("%s: calendar entry must be a non-empty object" % label)
        for key, val in entry.items():
            if key not in CALENDAR_RANGES:
                raise JobsFileInvalid("%s: unknown calendar key %r" % (label, key))
            lo, hi = CALENDAR_RANGES[key]
            vals = val if isinstance(val, list) else [val]
            if not vals:
                raise JobsFileInvalid("%s: empty calendar list for %s" % (label, key))
            for v in vals:
                if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
                    raise JobsFileInvalid(
                        "%s: calendar %s=%r out of range %d-%d" % (label, key, v, lo, hi)
                    )


def _validate_job(job: object, index: int, cadence: Optional[Callable]) -> None:
    if not isinstance(job, dict):
        raise JobsFileInvalid("jobs[%d] is not an object" % index)
    label = job.get("label")
    if not isinstance(label, str) or not re.match(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$", label):
        raise JobsFileInvalid("jobs[%d]: bad or missing label" % index)
    unknown = sorted(set(job) - JOB_KEYS)
    if unknown:
        raise JobsFileInvalid("%s: unknown keys %s" % (label, unknown))
    if job.get("expected_state") not in EXPECTED_STATES:
        raise JobsFileInvalid("%s: expected_state must be one of %s" % (label, EXPECTED_STATES))
    sched = job.get("schedule")
    if not isinstance(sched, dict) or (("calendar" in sched) == ("interval" in sched)):
        raise JobsFileInvalid("%s: schedule needs exactly one of calendar/interval" % label)
    if "calendar" in sched:
        _check_calendar(label, sched["calendar"])
    else:
        iv = sched["interval"]
        if isinstance(iv, bool) or not isinstance(iv, int) or iv <= 0:
            raise JobsFileInvalid("%s: schedule.interval must be a positive integer" % label)
    cmd = job.get("command")
    if not isinstance(cmd, dict):
        raise JobsFileInvalid("%s: command missing" % label)
    if cmd.get("launch") not in LAUNCH_FORMS:
        raise JobsFileInvalid("%s: command.launch must be one of %s" % (label, LAUNCH_FORMS))
    for key in ("interpreter", "script"):
        val = cmd.get(key)
        if not isinstance(val, str) or not os.path.isabs(val):
            raise JobsFileInvalid("%s: command.%s must be an absolute path" % (label, key))
    args = cmd.get("args", [])
    if not isinstance(args, list) or not all(isinstance(a, str) for a in args):
        raise JobsFileInvalid("%s: command.args must be a list of strings" % label)
    if cmd["launch"] == "bash-c-exec":
        for part in [cmd["interpreter"], cmd["script"]] + args:
            if not _SAFE_ARG_RE.match(part):
                raise JobsFileInvalid(
                    "%s: unsafe character in bash-c-exec argument %r" % (label, part)
                )
    for key in ("working_dir", "stdout", "stderr"):
        val = job.get(key)
        if val is not None and (not isinstance(val, str) or not os.path.isabs(val)):
            raise JobsFileInvalid("%s: %s must be an absolute path" % (label, key))
    env = job.get("env", {})
    if not isinstance(env, dict) or not all(
        isinstance(k, str) and isinstance(v, str) for k, v in env.items()
    ):
        raise JobsFileInvalid("%s: env must map strings to strings" % label)
    for date_key in ("end_date", "script_cutoff"):
        end = job.get(date_key)
        if end is None:
            continue
        if not isinstance(end, str) or not _DATE_RE.match(end):
            raise JobsFileInvalid("%s: %s must be YYYY-MM-DD" % (label, date_key))
        try:
            dt.date.fromisoformat(end)
        except ValueError:
            raise JobsFileInvalid("%s: %s %r is not a real date" % (label, date_key, end))
    if job.get("heartbeat_audited") is True:
        text = job.get("cadence")
        if not isinstance(text, str) or not text.strip():
            raise JobsFileInvalid("%s: audited job needs a cadence" % label)
        if cadence is None:
            raise JobsFileInvalid("%s: cannot import heartbeat_audit to check cadence" % label)
        if cadence(text) is None:
            raise JobsFileInvalid("%s: cadence %r is not parseable" % (label, text))


def load_jobs(
    jobs_path: Path,
    local_path: Optional[Path],
    home: Path,
    registry: Optional[Path] = None,
) -> Dict[str, object]:
    """Load, substitute and validate the list. Raises JobsFileInvalid."""
    raw = _load_json(jobs_path, "jobs file")
    if not isinstance(raw, dict):
        raise JobsFileInvalid("top level must be an object")
    if raw.get("schema_version") != SCHEMA_VERSION:
        raise JobsFileInvalid("schema_version must be %d" % SCHEMA_VERSION)
    local: Dict[str, str] = {}
    if local_path is not None and local_path.is_file():
        data = _load_json(local_path, "local overlay")
        if not isinstance(data, dict) or not all(
            isinstance(k, str) and isinstance(v, str) for k, v in data.items()
        ):
            raise JobsFileInvalid("local overlay must map strings to strings")
        local = dict(data)
    repos = _load_registry(registry, home)
    sub = _make_substituter(home, local, repos)
    defaults = raw.get("defaults", {})
    jobs = raw.get("jobs")
    if not isinstance(defaults, dict) or not isinstance(jobs, list):
        raise JobsFileInvalid("'defaults' must be an object and 'jobs' a list")
    defaults = _walk(defaults, sub, "defaults")  # type: ignore[assignment]
    denv = defaults.get("env", {}) if isinstance(defaults, dict) else {}
    if not isinstance(denv, dict) or not all(
        isinstance(k, str) and isinstance(v, str) for k, v in denv.items()
    ):
        raise JobsFileInvalid("defaults.env must map strings to strings")
    cadence = _cadence_fn()
    out_jobs: List[Dict[str, object]] = []
    seen = set()
    for i, job in enumerate(jobs):
        label = job.get("label", "jobs[%d]" % i) if isinstance(job, dict) else "jobs[%d]" % i
        free_text = {}
        if isinstance(job, dict):
            free_text = {k: job[k] for k in ("note", "end_condition") if k in job}
            job = {k: v for k, v in job.items() if k not in free_text}
        job = _walk(job, sub, str(label))
        if isinstance(job, dict):
            job.update(free_text)
        _validate_job(job, i, cadence)
        assert isinstance(job, dict)
        if job["label"] in seen:
            raise JobsFileInvalid("duplicate label %s" % job["label"])
        seen.add(job["label"])
        out_jobs.append(job)
    return {"defaults": {"env": dict(denv)}, "jobs": out_jobs}


def is_expired(job: Dict[str, object], today: dt.date) -> bool:
    end = job.get("end_date")
    return isinstance(end, str) and today > dt.date.fromisoformat(end)


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------


def _expand_calendar(entries: List[Dict[str, object]]) -> List[Dict[str, int]]:
    out: List[Dict[str, int]] = []
    for entry in entries:
        keys = list(entry.keys())
        choices = [v if isinstance(v, list) else [v] for v in entry.values()]
        for combo in itertools.product(*choices):
            out.append(dict(zip(keys, combo)))  # type: ignore[arg-type]
    return out


def _quote_arg(arg: str) -> str:
    return '"%s"' % arg if re.search(r"\s", arg) else arg


def render_job(job: Dict[str, object], defaults_env: Dict[str, str]) -> Plist:
    """The plist dict for one (already substituted and validated) job."""
    cmd = job["command"]
    assert isinstance(cmd, dict)
    args = list(cmd.get("args", []))
    if cmd["launch"] == "direct":
        prog = [cmd["interpreter"], cmd["script"]] + args
    else:
        shell = " ".join(_quote_arg(p) for p in [cmd["interpreter"], cmd["script"]] + args)
        prog = ["/bin/bash", "-c", "exec " + shell]
    plist: Plist = {"Label": job["label"], "ProgramArguments": prog}
    if job.get("working_dir"):
        plist["WorkingDirectory"] = job["working_dir"]
    env: Dict[str, str] = {}
    if job.get("env_defaults", True):
        env.update(defaults_env)
    env.update(job.get("env", {}))  # type: ignore[arg-type]
    if env:
        plist["EnvironmentVariables"] = env
    if job.get("stdout"):
        plist["StandardOutPath"] = job["stdout"]
    if job.get("stderr"):
        plist["StandardErrorPath"] = job["stderr"]
    sched = job["schedule"]
    assert isinstance(sched, dict)
    if "interval" in sched:
        plist["StartInterval"] = sched["interval"]
    else:
        cal = _expand_calendar(sched["calendar"])  # type: ignore[arg-type]
        plist["StartCalendarInterval"] = cal[0] if len(cal) == 1 else cal
    if job.get("run_at_load") is True:
        plist["RunAtLoad"] = True
    return plist


def plist_bytes(plist: Plist) -> bytes:
    return plistlib.dumps(plist, sort_keys=True)


def normalise(plist: Plist) -> Plist:
    """Order-insensitive form: StartCalendarInterval is a sorted multiset."""
    out = copy.deepcopy(plist)
    cal = out.get("StartCalendarInterval")
    if isinstance(cal, dict):
        cal = [cal]
    if isinstance(cal, list):
        out["StartCalendarInterval"] = sorted(
            cal, key=lambda d: json.dumps(d, sort_keys=True)
        )
    return out


def _pretty(plist: Plist) -> str:
    return json.dumps(normalise(plist), sort_keys=True, indent=2)


def read_plist(ctx: Ctx, path: Path) -> Optional[Plist]:
    """plutil first, plistlib fallback. None when both fail (never 'identical')."""
    data = ctx.plutil(path)
    if isinstance(data, dict):
        return data
    try:
        with open(str(path), "rb") as fh:
            loaded = plistlib.load(fh)
    except Exception:
        return None
    return loaded if isinstance(loaded, dict) else None


# ---------------------------------------------------------------------------
# launchctl output parsing
# ---------------------------------------------------------------------------


def parse_list(text: str) -> Dict[str, Optional[int]]:
    """`launchctl list` -> {label: pid-or-None}."""
    out: Dict[str, Optional[int]] = {}
    for line in text.splitlines():
        parts = line.split("\t")
        if len(parts) != 3 or parts[0] == "PID":
            continue
        pid = int(parts[0]) if parts[0].isdigit() else None
        out[parts[2].strip()] = pid
    return out


def parse_print(text: str) -> Dict[str, object]:
    """`launchctl print gui/uid/label` -> the fields status compares."""
    info: Dict[str, object] = {}
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        stripped = lines[i].strip()
        if stripped == "arguments = {":
            args: List[str] = []
            i += 1
            while i < len(lines) and lines[i].strip() != "}":
                args.append(lines[i].strip())
                i += 1
            info["arguments"] = args
        else:
            m = re.match(r"^([A-Za-z ]+?) = (.*)$", stripped)
            if m and m.group(1) not in info:
                info[m.group(1)] = m.group(2)
        i += 1
    pid = info.get("pid")
    info["pid_int"] = int(pid) if isinstance(pid, str) and pid.isdigit() else None
    return info


def parse_disabled(text: str) -> set:
    out = set()
    for m in re.finditer(r'"([^"]+)"\s*=>\s*(disabled|true)\b', text):
        out.add(m.group(1))
    return out


# ---------------------------------------------------------------------------
# Command implementations
# ---------------------------------------------------------------------------


def _agent_path(ctx: Ctx, label: str) -> Path:
    return ctx.agents_dir / (label + ".plist")


def _sched_path(ctx: Ctx, label: str) -> Path:
    return ctx.schedules_dir / (label + ".plist")


def _kind(path: Path) -> str:
    if path.is_symlink():
        return "symlink -> %s" % os.readlink(str(path))
    if path.exists():
        return "real file"
    return "absent"


def _prefixes(jobs: List[Dict[str, object]]) -> List[str]:
    found = set(MANAGED_PREFIXES)
    for job in jobs:
        parts = str(job["label"]).split(".")
        if len(parts) > 2:
            found.add(".".join(parts[:2]) + ".")
    return sorted(found)


def _unmanaged_in_dir(ctx: Ctx, jobs: List[Dict[str, object]]) -> List[str]:
    labels = {str(j["label"]) for j in jobs}
    prefixes = _prefixes(jobs)
    out: List[str] = []
    if ctx.agents_dir.is_dir():
        for entry in sorted(ctx.agents_dir.iterdir()):
            name = entry.name
            if name.endswith(".plist"):
                label = name[: -len(".plist")]
                if label not in labels and label.startswith(tuple(prefixes)):
                    out.append(label)
    return out


def cmd_diff(
    ctx: Ctx, loaded: Dict[str, object], only: Sequence[str] = ()
) -> Tuple[int, List[Dict[str, object]]]:
    all_jobs = loaded["jobs"]  # type: ignore[assignment]
    jobs = [j for j in all_jobs if not only or j["label"] in only]  # type: ignore[union-attr]
    denv = loaded["defaults"]["env"]  # type: ignore[index]
    rows: List[Dict[str, object]] = []
    bad = False
    for job in jobs:  # type: ignore[union-attr]
        label = str(job["label"])
        path = _agent_path(ctx, label)
        row: Dict[str, object] = {"label": label, "file": _kind(path), "diff": ""}
        if is_expired(job, ctx.today):
            row["state"] = "expired (would be removed)"
        elif not path.exists():
            if job["expected_state"] == "unloaded":
                row["state"] = "absent (expected unloaded: ok)"
            else:
                row["state"] = "absent (MISSING)"
                bad = True
        else:
            current = read_plist(ctx, path)
            if current is None:
                row["state"] = "unreadable"
                bad = True
            else:
                want = render_job(job, denv)
                a, b = _pretty(current), _pretty(want)
                if a == b:
                    row["state"] = "identical"
                else:
                    row["state"] = "differs"
                    bad = True
                    row["diff"] = "\n".join(
                        difflib.unified_diff(
                            a.splitlines(), b.splitlines(), "installed", "rendered", lineterm=""
                        )
                    )
        rows.append(row)
    for label in [] if only else _unmanaged_in_dir(ctx, all_jobs):  # type: ignore[arg-type]
        rows.append(
            {
                "label": label,
                "file": _kind(_agent_path(ctx, label)),
                "state": "unmanaged",
                "diff": "",
            }
        )
    return (1 if bad else 0), rows


def _print_diff(rows: List[Dict[str, object]]) -> None:
    for row in rows:
        print("%s: %s [%s]" % (row["label"], row["state"], row["file"]))
        if row["diff"]:
            print(row["diff"])


def _launchctl_state(ctx: Ctx) -> Optional[Dict[str, Optional[int]]]:
    rc, out = ctx.launchctl.run(["list"])
    return parse_list(out) if rc == 0 else None


def _disabled_set(ctx: Ctx) -> Optional[set]:
    """Labels launchctl has disabled; None when print-disabled is unreadable."""
    rc, out = ctx.launchctl.run(["print-disabled", ctx.domain])
    return parse_disabled(out) if rc == 0 else None


def cmd_status(
    ctx: Ctx, loaded: Dict[str, object], only: Sequence[str] = ()
) -> Tuple[int, List[Dict[str, object]]]:
    all_jobs = loaded["jobs"]  # type: ignore[assignment]
    jobs = [j for j in all_jobs if not only or j["label"] in only]  # type: ignore[union-attr]
    denv = loaded["defaults"]["env"]  # type: ignore[index]
    state = _launchctl_state(ctx)
    rows: List[Dict[str, object]] = []
    if state is None:
        for job in jobs:  # type: ignore[union-attr]
            rows.append(
                {"label": job["label"], "verdict": "UNKNOWN:launchctl-unreadable", "detail": {}}
            )
        return 1, rows
    disabled_or_none = _disabled_set(ctx)
    disabled = disabled_or_none if disabled_or_none is not None else set()
    bad = False
    for job in jobs:  # type: ignore[union-attr]
        label = str(job["label"])
        drift: List[str] = []
        if disabled_or_none is None:
            drift.append("disabled-unknown")
        detail: Dict[str, object] = {"expected": job["expected_state"]}
        is_loaded = label in state
        detail["loaded"] = is_loaded
        if job.get("end_condition"):
            detail["end_condition"] = job["end_condition"]
        if job.get("end_date"):
            detail["end_date"] = job["end_date"]
        warnings: List[str] = []
        cutoff = job.get("script_cutoff")
        if cutoff and cutoff != job.get("end_date"):
            end = job.get("end_date")
            if end:
                warnings.append("script_cutoff %s differs from end_date %s" % (cutoff, end))
            else:
                warnings.append("script_cutoff %s is set but end_date is absent" % cutoff)
        if warnings:
            detail["warnings"] = warnings
        if label in disabled:
            drift.append("disabled")
        if is_loaded:
            rc, out = ctx.launchctl.run(["print", "%s/%s" % (ctx.domain, label)])
            info = parse_print(out) if rc == 0 else {}
            want = render_job(job, denv)
            detail["runs"] = info.get("runs")
            detail["last_exit"] = info.get("last exit code")
            if info:
                got = info.get("path")
                want_path = str(_agent_path(ctx, label))
                # launchd reports the symlink target; a missing path is drift too
                if not got or os.path.realpath(got) != os.path.realpath(want_path):
                    drift.append("path")
                if info.get("arguments") != want["ProgramArguments"]:
                    drift.append("args")
                for key, field in (
                    ("working directory", "WorkingDirectory"),
                    ("stdout path", "StandardOutPath"),
                    ("stderr path", "StandardErrorPath"),
                ):
                    if field in want and info.get(key) != want[field]:
                        drift.append(key.replace(" ", "-"))
            link = _agent_path(ctx, label)
            if not (
                link.is_symlink()
                and os.path.realpath(str(link)) == os.path.realpath(str(_sched_path(ctx, label)))
            ):
                drift.append("link")
        if job["expected_state"] == "unloaded" and is_loaded:
            drift.append("loaded-but-expected-unloaded")
        if job["expected_state"] == "loaded" and not is_loaded:
            drift.append("not-loaded")
        if is_expired(job, ctx.today):
            verdict = "EXPIRED"
            bad = True if is_loaded else bad
        elif drift:
            verdict = "DRIFT:" + ",".join(drift)
            bad = True
        else:
            verdict = "OK"
        rows.append({"label": label, "verdict": verdict, "detail": detail})
    labels = {str(j["label"]) for j in all_jobs}  # type: ignore[union-attr]
    prefixes = tuple(_prefixes(all_jobs))  # type: ignore[arg-type]
    extra = [] if only else sorted(
        {lab for lab in state if lab.startswith(prefixes) and lab not in labels}
        | set(_unmanaged_in_dir(ctx, all_jobs))  # type: ignore[arg-type]
    )
    for label in extra:
        rows.append({"label": label, "verdict": "UNMANAGED", "detail": {}})
    return (1 if bad else 0), rows


def _print_status(rows: List[Dict[str, object]]) -> None:
    for row in rows:
        extra = ""
        detail = row["detail"]
        if isinstance(detail, dict) and detail:
            extra = " " + json.dumps(detail, sort_keys=True)
        print("%s: %s%s" % (row["label"], row["verdict"], extra))
        if isinstance(detail, dict):
            w = detail.get("warnings")
            if isinstance(w, list):
                for warning in w:
                    print("  WARN %s: %s" % (row["label"], warning))


# ---- install / uninstall ---------------------------------------------------


def _atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(exist_ok=True, parents=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix="." + path.name + ".")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.replace(tmp, str(path))
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def _atomic_symlink(target: Path, link: Path) -> None:
    """Create the symlink under a temp name, then rename it over `link` (R8)."""
    link.parent.mkdir(parents=True, exist_ok=True)
    tmp = link.parent / (".%s.tmp%d" % (link.name, os.getpid()))
    if tmp.is_symlink() or tmp.exists():
        tmp.unlink()
    os.symlink(str(target), str(tmp))
    os.replace(str(tmp), str(link))


def _backup(ctx: Ctx, label: str, path: Path) -> Path:
    rollback = ctx.schedules_dir / "rollback"
    rollback.mkdir(parents=True, exist_ok=True)
    stamp = "%s.%s" % (ctx.today.isoformat(), time.strftime("%H%M%S"))
    n = 0
    while True:
        dest = rollback / ("%s.%s-%d.pre-render.plist" % (label, stamp, n))
        try:
            with open(str(dest), "xb") as out:  # exclusive: never overwrite a backup
                with open(str(path), "rb") as src:
                    out.write(src.read())
            return dest
        except FileExistsError:
            n += 1


class Installer:
    def __init__(self, ctx: Ctx, force_running: bool, enable: bool) -> None:
        self.ctx = ctx
        self.force_running = force_running
        self.enable = enable
        self.errors: List[str] = []
        self.log: List[str] = []

    def _bootout(self, label: str) -> bool:
        """Boot a label out (R4): refuse while running unless forced; wait until gone."""
        ctx = self.ctx
        target = "%s/%s" % (ctx.domain, label)
        rc, out = ctx.launchctl.run(["print", target])
        if rc == 0 and parse_print(out).get("pid_int") and not self.force_running:
            self.errors.append("%s: refusing bootout, a live process is running "
                               "(pass --force-running)" % label)
            return False
        rc, out = ctx.launchctl.run(["bootout", target], mutating=True)
        if rc != 0:
            self.errors.append("%s: bootout failed: %s" % (label, out.strip()))
            return False
        deadline = time.monotonic() + ctx.bootout_timeout
        while True:
            rc, _ = ctx.launchctl.run(["print", target])
            if rc != 0:
                self.log.append("%s: booted out" % label)
                return True
            if time.monotonic() >= deadline:
                self.errors.append("%s: still loaded after bootout timeout" % label)
                return False
            time.sleep(ctx.poll_interval)

    def _bootstrap(self, label: str, disabled: set) -> bool:
        ctx = self.ctx
        if label in disabled:
            if not self.enable:
                self.errors.append("%s: DRIFT:disabled (pass --enable to enable it)" % label)
                return False
            rc, out = ctx.launchctl.run(["enable", "%s/%s" % (ctx.domain, label)], mutating=True)
            if rc != 0:
                self.errors.append("%s: enable failed: %s" % (label, out.strip()))
                return False
        rc, out = ctx.launchctl.run(
            ["bootstrap", ctx.domain, str(_agent_path(ctx, label))], mutating=True
        )
        if rc != 0:
            self.errors.append("%s: bootstrap failed: %s" % (label, out.strip()))
            return False
        self.log.append("%s: bootstrapped" % label)
        return True

    def _unlink_agent(self, label: str) -> None:
        link = _agent_path(self.ctx, label)
        if link.is_symlink():
            link.unlink()
            self.log.append("%s: unlinked" % label)
        elif link.exists():
            dest = _backup(self.ctx, label, link)
            link.unlink()
            self.log.append("%s: real file backed up to %s and removed" % (label, dest))

    def remove_expired(self, label: str, loaded: Dict[str, Optional[int]]) -> None:
        if label in loaded and not self._bootout(label):
            return
        self._unlink_agent(label)
        sched = _sched_path(self.ctx, label)
        if sched.exists() or sched.is_symlink():
            sched.unlink()
        self.log.append("%s: expired entry removed" % label)

    def converge_unloaded(
        self, job: Dict[str, object], denv: Dict[str, str], loaded: Dict[str, Optional[int]]
    ) -> None:
        label = str(job["label"])
        _write_if_changed(self.ctx, label, render_job(job, denv))
        if label in loaded and not self._bootout(label):
            return
        self._unlink_agent(label)

    def converge_loaded(
        self,
        job: Dict[str, object],
        denv: Dict[str, str],
        loaded: Dict[str, Optional[int]],
        disabled: set,
    ) -> None:
        ctx = self.ctx
        label = str(job["label"])
        want = render_job(job, denv)
        agent = _agent_path(ctx, label)
        sched = _sched_path(ctx, label)
        previous = read_plist(ctx, agent) if agent.exists() else None
        _write_if_changed(ctx, label, want)
        correct = agent.is_symlink() and os.path.realpath(str(agent)) == os.path.realpath(str(sched))
        if not correct:
            if agent.exists():  # a real file, or a symlink to somewhere else
                dest = _backup(ctx, label, agent)
                self.log.append("%s: previous plist saved to %s" % (label, dest))
            _atomic_symlink(sched, agent)
            self.log.append("%s: linked" % label)
        is_loaded = label in loaded
        changed = previous is None or _pretty(previous) != _pretty(want)
        if is_loaded and changed:
            if self._bootout(label):
                self._bootstrap(label, disabled)
        elif not is_loaded:
            self._bootstrap(label, disabled)


def _write_if_changed(ctx: Ctx, label: str, plist: Plist) -> None:
    path = _sched_path(ctx, label)
    data = plist_bytes(plist)
    try:
        if path.read_bytes() == data:
            return
    except OSError:
        pass
    _atomic_write(path, data)


def cmd_install(
    ctx: Ctx,
    loaded_jobs: Dict[str, object],
    apply: bool,
    force_running: bool,
    enable: bool,
    labels: Sequence[str],
) -> int:
    jobs = [
        j
        for j in loaded_jobs["jobs"]  # type: ignore[union-attr]
        if not labels or j["label"] in labels
    ]
    denv = loaded_jobs["defaults"]["env"]  # type: ignore[index]
    for job in jobs:
        tag = "EXPIRED" if is_expired(job, ctx.today) else job["expected_state"]
        print("plan: %s -> %s" % (job["label"], tag))
    if not apply:
        print("refusing: pass --apply to change anything (nothing was written)")
        return 2
    state = _launchctl_state(ctx)
    if state is None:
        print("launchctl list unreadable; nothing changed", file=sys.stderr)
        return 1
    disabled = _disabled_set(ctx)
    if disabled is None:
        print("launchctl print-disabled unreadable; nothing changed", file=sys.stderr)
        return 1
    inst = Installer(ctx, force_running, enable)
    ordered = sorted(jobs, key=lambda j: 0 if is_expired(j, ctx.today) else 1)
    for job in ordered:
        label = str(job["label"])
        try:
            if is_expired(job, ctx.today):
                inst.remove_expired(label, state)
            elif job["expected_state"] == "unloaded":
                inst.converge_unloaded(job, denv, state)
            else:
                inst.converge_loaded(job, denv, state, disabled)
        except Exception as exc:  # per-label isolation: report and continue
            inst.errors.append("%s: %s" % (label, exc))
    for line in inst.log:
        print(line)
    for err in inst.errors:
        print("ERROR " + err, file=sys.stderr)
    print("launchctl calls: %d (mutating: %d)" % (ctx.launchctl.calls, ctx.launchctl.mutations))
    return 1 if inst.errors else 0


def cmd_uninstall(
    ctx: Ctx,
    loaded_jobs: Dict[str, object],
    apply: bool,
    force_running: bool,
    labels: Sequence[str],
    all_labels: bool,
) -> int:
    jobs = [
        j
        for j in loaded_jobs["jobs"]  # type: ignore[union-attr]
        if all_labels or j["label"] in labels
    ]
    for job in jobs:
        print("plan: uninstall %s" % job["label"])
    if not apply:
        print("refusing: pass --apply to change anything (nothing was written)")
        return 2
    if not labels and not all_labels:
        print("refusing: uninstall --apply needs --label L or --all", file=sys.stderr)
        return 2
    state = _launchctl_state(ctx)
    if state is None:
        print("launchctl list unreadable; nothing changed", file=sys.stderr)
        return 1
    inst = Installer(ctx, force_running, False)
    for job in jobs:
        label = str(job["label"])
        try:
            if label in state and not inst._bootout(label):
                continue
            link = _agent_path(ctx, label)
            if link.is_symlink():
                link.unlink()
                inst.log.append("%s: unlinked" % label)
        except Exception as exc:
            inst.errors.append("%s: %s" % (label, exc))
    for line in inst.log:
        print(line)
    for err in inst.errors:
        print("ERROR " + err, file=sys.stderr)
    return 1 if inst.errors else 0


def cmd_render(ctx: Ctx, loaded_jobs: Dict[str, object], out: Path, labels: Sequence[str]) -> int:
    denv = loaded_jobs["defaults"]["env"]  # type: ignore[index]
    real_out = os.path.realpath(str(out))
    account = passwd_home()
    guarded = (
        ctx.agents_dir,
        ctx.schedules_dir,
        account / "Library" / "LaunchAgents",
        account / ".claude" / "schedules",
    )
    for live in guarded:
        base = os.path.realpath(str(live))
        if real_out == base or real_out.startswith(base + os.sep):
            print("refusing: render --out must not be a live directory (%s)" % live, file=sys.stderr)
            return 2
        if sys.platform == "darwin":
            # Case-insensitive volumes: a case-swapped spelling of a not-yet-existing live dir.
            fold_out, fold_base = real_out.casefold(), base.casefold()
            if fold_out == fold_base or fold_out.startswith(fold_base + os.sep):
                print("refusing: render --out must not be a live directory (%s)" % live, file=sys.stderr)
                return 2
    # Identity check: macOS paths ignore letter case, so compare by inode as well.
    probe = real_out
    while not os.path.exists(probe) and os.path.dirname(probe) != probe:
        probe = os.path.dirname(probe)
    while True:
        for live in guarded:
            try:
                if os.path.exists(str(live)) and os.path.samefile(probe, str(live)):
                    print(
                        "refusing: render --out must not be a live directory (%s)" % live,
                        file=sys.stderr,
                    )
                    return 2
            except OSError:
                continue
        parent = os.path.dirname(probe)
        if parent == probe:
            break
        probe = parent
    out.mkdir(parents=True, exist_ok=True)
    count = 0
    for job in loaded_jobs["jobs"]:  # type: ignore[union-attr]
        if labels and job["label"] not in labels:
            continue
        if is_expired(job, ctx.today):
            continue
        _atomic_write(out / (str(job["label"]) + ".plist"), plist_bytes(render_job(job, denv)))
        count += 1
    print("rendered %d plist(s) to %s" % (count, out))
    return 0


def cmd_list(ctx: Ctx, loaded_jobs: Dict[str, object], fmt: str, only: Sequence[str] = ()) -> int:
    rows = []
    for job in loaded_jobs["jobs"]:  # type: ignore[union-attr]
        if only and job["label"] not in only:
            continue
        rows.append(
            {
                "label": job["label"],
                "expected_state": job["expected_state"],
                "audited": bool(job.get("heartbeat_audited")),
                "end_date": job.get("end_date"),
                "end_condition": job.get("end_condition"),
                "expired": is_expired(job, ctx.today),
            }
        )
    if fmt == "json":
        print(json.dumps(rows, indent=2, sort_keys=True))
    else:
        for r in rows:
            tail = " EXPIRED" if r["expired"] else ""
            end = " end=%s" % r["end_date"] if r["end_date"] else ""
            print("%s  %s%s%s" % (r["label"], r["expected_state"], end, tail))
    return 0


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def passwd_home() -> Path:
    return Path(pwd.getpwuid(os.getuid()).pw_dir)


def is_real_launchctl(path: str) -> bool:
    resolved = shutil.which(path) or path
    return os.path.realpath(resolved) in REAL_LAUNCHCTL_PATHS


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="launchd_jobs.py", description=__doc__.split("\n")[0])
    p.add_argument("command", choices=["list", "validate", "render", "diff", "status", "install", "uninstall"])
    p.add_argument("--jobs", help="job list (default <schedules-dir>/launchd_jobs.json)")
    p.add_argument("--local", help="local overlay (default launchd_jobs.local.json next to the list)")
    p.add_argument("--home", help="home directory (default $HOME)")
    p.add_argument("--agents-dir", help="default <home>/Library/LaunchAgents")
    p.add_argument("--schedules-dir", help="default <home>/.claude/schedules")
    p.add_argument("--registry", help="repo registry (default <home>/.claude/knowledge/repo_registry.json)")
    p.add_argument("--launchctl", default="launchctl")
    p.add_argument("--uid", type=int)
    p.add_argument("--today", help="YYYY-MM-DD")
    p.add_argument("--label", action="append", default=[])
    p.add_argument("--format", choices=["text", "json"], default="text")
    p.add_argument("--out", help="render: output directory")
    p.add_argument("--apply", action="store_true", help="required for install/uninstall")
    p.add_argument("--all", action="store_true", help="uninstall: every label")
    p.add_argument("--force-running", action="store_true", help="allow bootout of a running job")
    p.add_argument("--enable", action="store_true", help="enable a launchctl-disabled label")
    p.add_argument("--poll-interval", type=float, default=0.25)
    p.add_argument("--bootout-timeout", type=float, default=10.0)
    return p


def make_ctx(args: argparse.Namespace) -> Ctx:
    home = Path(args.home or os.environ.get("HOME") or str(passwd_home()))
    try:
        today = dt.date.fromisoformat(args.today) if args.today else dt.date.today()
    except ValueError:
        raise UsageError("--today must be YYYY-MM-DD")
    sched = Path(args.schedules_dir) if args.schedules_dir else home / ".claude" / "schedules"
    return Ctx(
        home=home,
        agents_dir=Path(args.agents_dir) if args.agents_dir else home / "Library" / "LaunchAgents",
        schedules_dir=sched,
        launchctl=Launchctl(args.launchctl),
        uid=args.uid if args.uid is not None else os.getuid(),
        today=today,
        registry=Path(args.registry) if args.registry else home / ".claude" / "knowledge" / "repo_registry.json",
        poll_interval=args.poll_interval,
        bootout_timeout=args.bootout_timeout,
    )


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        ctx = make_ctx(args)
        mutating = args.command in ("install", "uninstall")
        if mutating and args.apply and is_real_launchctl(args.launchctl):
            real_home = passwd_home()
            checks = (
                ("--home", ctx.home, real_home),
                ("--agents-dir", ctx.agents_dir, real_home / "Library" / "LaunchAgents"),
                ("--schedules-dir", ctx.schedules_dir, real_home / ".claude" / "schedules"),
            )
            for name, got, want in checks:
                if os.path.realpath(str(got)) != os.path.realpath(str(want)):
                    print(
                        "refusing: --apply with the real launchctl needs %s to be the "
                        "account's own %s (a temp tree must use a stub --launchctl)"
                        % (name, want),
                        file=sys.stderr,
                    )
                    return 2
            if ctx.uid != os.getuid():
                print(
                    "refusing: --apply with the real launchctl needs --uid to be the "
                    "account's own uid",
                    file=sys.stderr,
                )
                return 2
        if args.command == "uninstall" and args.apply and not args.label and not args.all:
            print("refusing: uninstall --apply needs --label L or --all", file=sys.stderr)
            return 2
        if args.command == "render" and not args.out:
            raise UsageError("render needs --out DIR")
        jobs_path = Path(args.jobs) if args.jobs else ctx.schedules_dir / "launchd_jobs.json"
        local_path = (
            Path(args.local) if args.local else jobs_path.with_name(jobs_path.stem + ".local.json")
        )
        try:
            loaded = load_jobs(jobs_path, local_path, ctx.home, ctx.registry)
        except JobsFileInvalid as exc:
            print("jobs-file-invalid: %s" % exc, file=sys.stderr)
            return 1
        known = {str(j["label"]) for j in loaded["jobs"]}  # type: ignore[union-attr]
        unknown = [l for l in args.label if l not in known]
        if unknown:
            raise UsageError("unknown label(s): %s" % ", ".join(unknown))
        if args.command == "validate":
            print("ok: %d job(s)" % len(known))
            return 0
        if args.command == "list":
            return cmd_list(ctx, loaded, args.format, args.label)
        if args.command == "render":
            return cmd_render(ctx, loaded, Path(args.out), args.label)
        if args.command == "diff":
            code, rows = cmd_diff(ctx, loaded, args.label)
            if args.format == "json":
                print(json.dumps(rows, indent=2, sort_keys=True))
            else:
                _print_diff(rows)
            return code
        if args.command == "status":
            code, rows = cmd_status(ctx, loaded, args.label)
            if args.format == "json":
                print(json.dumps(rows, indent=2, sort_keys=True))
            else:
                _print_status(rows)
            return code
        if args.command == "install":
            return cmd_install(ctx, loaded, args.apply, args.force_running, args.enable, args.label)
        return cmd_uninstall(ctx, loaded, args.apply, args.force_running, args.label, args.all)
    except UsageError as exc:
        print("usage error: %s" % exc, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
