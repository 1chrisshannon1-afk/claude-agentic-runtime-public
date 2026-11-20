#!/usr/bin/env python3
"""wait_records: who holds a repo's pre-push gate, who waits for it, and who waits for its test slots (CAR-4).

CAR-4 plan, revision 3 (ticket comment 6571632086), section B. It reads the records a product repo's pre-push gate and
test-slot queue write, under the waiter-record contract (CAR-4 comment 6538263847, from the product repo's
KEY-8528; its authoritative text is that repo's `scripts/ci/tia/README.md`, "## Waiter records", with copies in
`scripts/ci/tia/waiters.py` and `scripts/hooks/prepush_gate_lock.py`):

  gate directory   `gate.lock`, `gate-<n>.lock` (one per running gate; shared mode adds entries), each a JSON
                   holder record with `pid`, `proc_start`, `worktree`, ...; and `waiter-<pid>-<token>.json` with
                   `kind` "gate".
  slots directory  `queue.head` (the run holding `queue.lock`: `pid`, `token`) and `waiter-<pid>-<token>.json`
                   with `kind` "slots".

Every function takes the directories as arguments: no product path is built in (CAR-4 criterion 5, D-124). It reads
only. It deletes nothing, writes nothing, signals nothing (a `kill -0` probe, as the contract's reader does, sends
no signal), and never returns or prints `cmd`, `label` or a raw `worktree`: a record's text is data written by any
process of this user, so only the lane name it maps to, or the basename of an unmatched path, escaped, is returned.

Waiters, the contract's liveness rule: a waiter record counts only when its pid is running, is not a zombie, and
one batched `ps` (under TZ=UTC) prints a start time equal to its `proc_start`. A running pid that cannot be confirmed
(ps failed or did not list it, `proc_start` null or unparseable) is unconfirmed: never shown or counted. A pid that
is gone, a zombie, or now started at another time is not waiting. Unreadable and malformed files are neither.

Holders, the gate's own test (CAR-4 plan revisions 5 and 5a; `prepush_gate_lock.py` `_judge` :470-522,
`_group_alive` :317-329, `read_holder` :350-370, `waiters.pid_alive` / `parse_lstart`): every entry the gate holds
is shown as held, and "not running" only where the gate's test would free the entry at once: its pid is dead or
reused, its recorded process group has no live member, and it is not spawning. The gate's age limit and takeovers
are its own decisions and are not copied: an entry past its hold limit still reads as held here.

Every record is opened only as a regular file (`O_NONBLOCK`, then `fstat`): a FIFO, a device or a link to one
reads as unreadable rather than blocking, and no more than RECORD_MAX bytes are read (a longer file is unreadable).

Ahead, the contract's rule: the queue head (its `queue.head` pid and token name a live slot record) has 0 ahead;
every other waiter counts the head plus the waiters that arrived before it by (`since`, pid, token).
"""

import json
import math
import os
import re
import stat
import subprocess
import time
from datetime import datetime, timezone

WAITER_PREFIX = "waiter-"
WAITER_SUFFIX = ".json"
GATE_ENTRY = re.compile(r"gate(?:-([1-9][0-9]*))?\.lock")
PID_MAX = 2**31 - 1
PS_TIMEOUT = 5
START_SLACK_S = (
    2.0  # prepush_gate_lock.py:347 _START_SLACK_S: a reused pid started after the lock plus this
)
RECORD_MAX = 64 * 1024  # bytes: a record is a few hundred; anything longer is not one
HOLDER_READS = (
    3  # listings of the gate directory when an entry vanishes between listing and reading
)
_STR_FIELDS = ("since", "token", "kind")
_OPTIONAL_STR_FIELDS = ("worktree", "cmd", "label", "mode")


def printable(value):
    """Record text for a terminal: control characters shown escaped, never acted on (the contract's `printable`)."""
    text = str(value)
    if text.isprintable():
        return text
    return "".join(ch if ch.isprintable() else repr(ch)[1:-1] for ch in text)


def _pid_ok(pid):
    return not isinstance(pid, bool) and isinstance(pid, int) and 0 < pid <= PID_MAX


def waiter_malformed(data):
    """Why a parsed waiter record is not one (the contract's `malformed_reason`), or None."""
    if not isinstance(data, dict):
        return "not a JSON object"
    if not _pid_ok(data.get("pid")):
        return "pid is not a process id"
    for key in _STR_FIELDS:
        if not isinstance(data.get(key), str):
            return "%s is missing or not a string" % key
    for key in _OPTIONAL_STR_FIELDS:
        if key in data and not isinstance(data[key], str):
            return "%s is not a string" % key
    if data.get("proc_start") is not None and not isinstance(data["proc_start"], str):
        return "proc_start is not a string or null"
    for key in ("n", "pgid"):
        value = data.get(key)
        if value is not None and (isinstance(value, bool) or not isinstance(value, int)):
            return "%s is not an integer" % key
    return None


class _Unreadable(Exception):
    """A record that is there but cannot be read as one; its args[0] says why."""


def _read_record(path):
    """The bytes of the record at `path`; None when it is gone; _Unreadable when it is not a regular file, cannot be
    read, or is longer than RECORD_MAX."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        raise _Unreadable("could not be read (%s)" % exc.__class__.__name__)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise _Unreadable("not a regular file")
        parts, size = [], 0
        while size <= RECORD_MAX:
            part = os.read(fd, RECORD_MAX + 1 - size)
            if not part:
                break
            parts.append(part)
            size += len(part)
        if size > RECORD_MAX:
            raise _Unreadable("longer than %d bytes" % RECORD_MAX)
        return b"".join(parts)
    except OSError as exc:
        raise _Unreadable("could not be read (%s)" % exc.__class__.__name__)
    finally:
        os.close(fd)


def read_holder(path):
    """A gate entry as the gate reads it (`read_holder`, :350-370): the JSON object, or, for an unreadable or
    half-written file, a pid-0 holder that ages from the file's mtime. None when the file is gone. (The gate lets a
    file that is not UTF-8 raise; here it reads as unreadable too, as does anything but a regular file.)"""
    try:
        raw = _read_record(path)
    except _Unreadable:
        raw = b""
    if raw is None:
        return None
    try:
        data = json.loads(raw.decode("utf-8"))
        if isinstance(data, dict):
            return data
    except (ValueError, RecursionError):
        pass
    try:
        started = os.stat(path).st_mtime
    except (OSError, ValueError):
        started = time.time()
    return {"pid": 0, "started_at": started, "cwd": "?", "cmd": "?"}


def group_alive(pgid):
    """The gate's `_group_alive` (:317-329): `killpg(pgid, 0)`, no signal sent. EPERM counts as gone: macOS answers
    it for a group whose only members are zombies."""
    if pgid <= 0:
        return False
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return False
    except (OverflowError, OSError):
        return False
    return True


def _finite(value):
    """`value` as a finite float, or None (a bool, a string, an overflowing or non-finite number)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except (OverflowError, ValueError):
        return None
    return number if math.isfinite(number) else None


def holder_verdict(holder, current):
    """("held", note) or ("not running", None) for one gate entry, by the gate's `_judge` liveness test without its
    age rule. `current` is the holder pid's start time as one batched `ps` printed it (None when ps failed or did
    not list it). note is None, "helper gone, its gate still running", "holder starting" or "holder unconfirmed"."""
    pid = holder.get("pid")
    started = _finite(holder.get("started_at"))
    pgid = holder.get("pgid")
    group_gone = not (isinstance(pgid, int) and group_alive(pgid))
    spawning = "spawning_at" in holder and not isinstance(pgid, int)
    has_pid = isinstance(pid, int) and pid > 0
    if has_pid and pid_running(pid):
        # :483-500: the pid counts as reused only when the running process started AFTER the lock was taken (plus
        # slack); any other mismatch or an unreadable value keeps the holder live.
        recorded = holder.get("proc_start")
        reused = False
        confirmed = False
        if isinstance(recorded, str) and recorded and started is not None:
            current_at = parse_lstart(current) if current is not None else None
            recorded_at = parse_lstart(recorded)
            confirmed = current_at is not None and recorded_at is not None
            reused = (
                confirmed and current_at != recorded_at and current_at > started + START_SLACK_S
            )
        if not reused:
            if not confirmed:
                return "held", "holder unconfirmed"
            return "held", "holder starting" if spawning else None
    if not has_pid:
        return "held", "holder unconfirmed"
    # Dead or reused pid (:500-522): free only when its group has no live member and it is not spawning.
    if group_gone and not spawning:
        return "not running", None
    return "held", "holder starting" if spawning else "helper gone, its gate still running"


def _read_json(path):
    """(data, None) or (None, why). Missing files return (None, None): gone since the listing."""
    try:
        raw = _read_record(path)
    except _Unreadable as exc:
        return None, exc.args[0]
    if raw is None:
        return None, None
    try:
        return json.loads(raw.decode("utf-8")), None
    except (ValueError, RecursionError):
        return None, "not valid UTF-8 JSON"


def parse_lstart(text):
    """Epoch seconds for a `ps -o lstart=` value printed under TZ=UTC, or None."""
    try:
        parsed = datetime.strptime(" ".join(str(text).split()), "%a %b %d %H:%M:%S %Y")
    except ValueError:
        return None
    return parsed.replace(tzinfo=timezone.utc).timestamp()


def proc_states(pids):
    """{pid: (stat, lstart)} from ONE `ps` call for the pids it printed, or None when ps could not answer."""
    if not pids:
        return {}
    try:
        res = subprocess.run(
            ["ps", "-o", "pid=,stat=,lstart=", "-p", ",".join(str(p) for p in sorted(pids))],
            capture_output=True,
            text=True,
            timeout=PS_TIMEOUT,
            check=False,
            env=dict(os.environ, LC_ALL="C", TZ="UTC"),
        )
    except (OSError, subprocess.SubprocessError):
        return None
    found = {}
    for line in res.stdout.splitlines():
        parts = line.split(None, 2)
        if len(parts) == 3 and parts[0].isdigit():
            found[int(parts[0])] = (parts[1], parts[2].strip())
    if not found and res.returncode != 0:
        return None
    return found


def pid_running(pid):
    """`kill -0`: the pid exists, a zombie included (no signal is sent). `waiters.pid_alive`."""
    if not _pid_ok(pid):
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def judge(record, states):
    """ "live", "unconfirmed" or "not running" for one record, given ONE batched `proc_states` answer."""
    pid = record["pid"]
    if states is None:
        return "unconfirmed" if pid_running(pid) else "not running"
    info = states.get(pid)
    if info is None:
        return "unconfirmed" if pid_running(pid) else "not running"
    stat, current = info
    if stat[:1] in ("Z", "X"):
        return "not running"
    recorded = record.get("proc_start")
    if recorded is None:
        return "unconfirmed"
    a, b = parse_lstart(recorded), parse_lstart(current)
    if a is None or b is None:
        return "unconfirmed"
    return "live" if a == b else "not running"


def _waiter_files(directory):
    try:
        names = sorted(os.listdir(directory))
    except OSError:
        return []
    return [n for n in names if n.startswith(WAITER_PREFIX) and n.endswith(WAITER_SUFFIX)]


def _holder_files(directory):
    try:
        names = os.listdir(directory)
    except OSError:
        return []
    found = []
    for name in names:
        m = GATE_ENTRY.fullmatch(name)
        if m:
            found.append((int(m.group(1) or 0), name))
    return [name for _i, name in sorted(found)]


def _waiters(directory, kind, unreadable):
    out = []
    for name in _waiter_files(directory):
        data, why = _read_json(os.path.join(directory, name))
        if data is None:
            if why:
                unreadable.append({"file": name, "reason": why})
            continue
        why = waiter_malformed(data)
        if why:
            unreadable.append({"file": name, "reason": "not a waiter record: " + why})
            continue
        if data.get("kind") == kind:
            out.append(data)
    return out


def order_key(record):
    return (str(record.get("since", "")), int(record.get("pid", 0)), str(record.get("token", "")))


def lane_of(path, lanes):
    """The lane whose worktree holds `path`: realpath, then a whole-path-component prefix of the lane worktree's
    realpath (the longest wins). `lanes` maps lane name -> worktree path. An unmatched path is shown by its
    basename, escaped (a gate's temporary snapshot, a checkout that is not a lane)."""
    if not isinstance(path, str) or not path:
        return "?"
    try:
        real = os.path.realpath(path)
    except (OSError, ValueError):  # a NUL in the recorded path: no lane holds it
        return printable(os.path.basename(path.rstrip(os.sep)) or path)
    best = None
    for name, root in (lanes or {}).items():
        base = os.path.realpath(root)
        if real == base or real.startswith(base.rstrip(os.sep) + os.sep):
            if best is None or len(base) > best[1]:
                best = (name, len(base))
    return printable(best[0]) if best else printable(os.path.basename(real.rstrip(os.sep)) or real)


def _public(record, lanes, extra=()):
    """Only the fields a reader may show: never cmd, label or the raw worktree."""
    out = {"pid": record.get("pid"), "lane": lane_of(record.get("worktree"), lanes)}
    for key in ("since", "proc_start", "token", "kind", "mode", "n") + tuple(extra):
        if key in record:
            out[key] = record[key]
    return out


def gate_state(gate_dir, lanes=None):
    """The gate directory, read once: {"holders": entries the gate holds (entry order), "not_running": entries the
    gate's own test would free at once, "waiters": live gate waiters (arrival order), "unreadable": waiter files
    that are not records [{"file", "reason"}]}. A holder row is {pid, lane, entry, note, proc_start?, mode?}: its
    lane is "unknown" when the entry names no worktree (an unreadable entry). One `ps` call covers every record."""
    unreadable, holders = [], []
    # The gate's `holders()` (:395-410): an entry that vanishes between the listing and the read (a release moved
    # another entry over it) makes it list again, so a gate that ran throughout is not missed.
    for _attempt in range(HOLDER_READS):
        holders = []
        for name in _holder_files(gate_dir):
            data = read_holder(os.path.join(gate_dir, name))
            if data is None:
                break
            holders.append((name, data))
        else:
            break
    waiters = _waiters(gate_dir, "gate", unreadable)
    hpids = {d["pid"] for _n, d in holders if _pid_ok(d.get("pid"))}
    states = proc_states(hpids | {w["pid"] for w in waiters})
    out = {"holders": [], "not_running": [], "waiters": [], "unreadable": unreadable}
    for name, data in holders:
        info = (states or {}).get(data.get("pid")) if _pid_ok(data.get("pid")) else None
        verdict, note = holder_verdict(data, info[1] if info else None)
        row = dict(_public(data, lanes), entry=name, note=note)
        if not isinstance(data.get("worktree"), str):
            row["lane"] = "unknown"
        out["holders" if verdict == "held" else "not_running"].append(row)
    for record in sorted(waiters, key=order_key):
        if judge(record, states) == "live":
            out["waiters"].append(_public(record, lanes))
    return out


def slot_state(slots_dir, lanes=None):
    """The slots directory, read once: {"waiters": live slot waiters in arrival order, each with "head" and "ahead"
    by the contract's rule, "unreadable": [{"file", "reason"}]}. Unconfirmed records are left out of every count.
    One `ps` call covers every record."""
    unreadable = []
    records = _waiters(slots_dir, "slots", unreadable)
    states = proc_states({r["pid"] for r in records})
    live = sorted((r for r in records if judge(r, states) == "live"), key=order_key)
    head, _why = _read_json(os.path.join(slots_dir, "queue.head"))
    head_token = None
    if isinstance(head, dict):
        token, pid = head.get("token"), head.get("pid")
        if isinstance(token, str) and any(
            r.get("token") == token and r.get("pid") == pid for r in live
        ):
            head_token = token
    rows = []
    for record in live:
        row = _public(record, lanes)
        if head_token is not None and record.get("token") == head_token:
            row["head"], row["ahead"] = True, 0
        else:
            earlier = sum(
                1
                for other in live
                if other.get("token") != head_token and order_key(other) < order_key(record)
            )
            row["head"], row["ahead"] = False, earlier + (1 if head_token is not None else 0)
        rows.append(row)
    return {"waiters": rows, "unreadable": unreadable}


def hhmm(value):
    """HH:MMZ for a `since` (ISO-8601 UTC) or a `proc_start` (ps lstart under TZ=UTC), or "?"."""
    if isinstance(value, str):
        ts = parse_lstart(value)
        if ts is None:
            try:
                ts = datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
            except (ValueError, OverflowError):
                ts = None
        if ts is not None:
            try:
                return datetime.fromtimestamp(ts, timezone.utc).strftime("%H:%MZ")
            except (ValueError, OverflowError, OSError):
                return "?"
    return "?"


def gate_lines(gate, lane):
    """The lines for `lane` from one `gate_state`: for each of its live gate waits, "waiting on gate held by
    <lane>[ (<note>)][, …] since <HH:MMZ> (waiting since <HH:MMZ>)", the first time the earliest usable holder start
    (`proc_start`), else the wait's own `since`; and for each entry the gate would free at once, "gate holder
    <lane> not running". Nothing for a lane that is not waiting."""
    mine = [w for w in gate["waiters"] if w["lane"] == lane]
    if not mine:
        return []
    lines = []
    held = gate["holders"]
    if held:
        names = []
        for h in held:
            text = h["lane"] + (" (%s)" % h["note"] if h.get("note") else "")
            if text not in names:
                names.append(text)
        starts = [
            h.get("proc_start") for h in held if parse_lstart(h.get("proc_start")) is not None
        ]
        earliest = min(starts, key=parse_lstart) if starts else None
        for w in mine:
            lines.append(
                "waiting on gate held by %s since %s (waiting since %s)"
                % (", ".join(names), hhmm(earliest or w.get("since")), hhmm(w.get("since")))
            )
    for h in gate["not_running"]:
        lines.append("gate holder %s not running" % h["lane"])
    return lines


def slot_lines(slots, lane):
    """ "waiting for test slots (<n> ahead)" for each of `lane`'s live slot waits in one `slot_state`."""
    return [
        "waiting for test slots (%d ahead)" % w["ahead"]
        for w in slots["waiters"]
        if w["lane"] == lane
    ]
