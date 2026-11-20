#!/usr/bin/env python3
"""cleanup_ledger: what `new-lane --cleanup` decided for each lane it judged, kept so rc-auto can tell a cleanup that
was durably refused from one that could now succeed (KEY-8583 WP2 addendum r9e-c, plan
~/.claude/plans/key-8583/plan-2026-11-01-r9e-c-cleanup-ledger.md).

Coordinator, D-168, 2026-11-01: "the ledger records the outcome whoever ran the cleanup (rc-auto, SendMessage, a
person), a refusal carries the BLOCKERS lines and the lane HEAD, and the note rc-auto shows instead of a tab names the
blockers so the coordinator sees why".

This module is the ledger's only reader and only writer (FOUNDATIONS 3.1, 3.2): `new-lane` writes through its command
line (`python3 -I cleanup_ledger.py append|write ...`), `lib/lane_auto.py` reads through `read()` and
`same_fingerprint()`, and `bin/lane-state` reads through `read()` for the Lane Console's Cleanup column (CAR-93; read
only, never written). It imports only the standard library, so `python3 -I` runs it.

Store: one JSON file per ticket, $LANE_CLEANUP_DIR/<TICKET>.json (default ~/.claude/state/lane-cleanup). Each write
takes an flock on $LANE_CLEANUP_DIR/<TICKET>.lock (LOCK_WAIT seconds, then it fails), writes a temp file and
os.replace()s it. Not rc.locked: that opens its lock under the Remote Control state folder.

Shape:
  {"lanes": {"<worktree path>": {"observed_at": float, "head", "branch", "locked": bool, "base",
                                 "outcome": "removed" | "refused",
                                 "refusals": [{"class": "durable" | "transient", "kind", "line", "cut": n,
                                               "paths": [...], "blockers": [{"path", "xy", "exists", "type",
                                                                             "mtime_ns", "size"}]}],
                                 "truncated": {"lines": n, "chars": n}}},
   "branches": [{"observed_at", "class", "kind", "line", "cut": n}], "branches_truncated": {"lines", "chars"},
   "exit_code": n, "observed_at": float}
`observed_at` at the top is the run whose `branches` and `exit_code` these are. `paths` and `blockers` are set on a
`would-lose` refusal only: the exact paths `lane_scan` found (never a split of the joined line) and each one's lstat
at refusal time, which rc-auto compares with the path's lstat now. A refusal line is cut at MAX_CHARS characters
(`cut` counts what was cut) and an entry keeps at most MAX_LINES refusals.

A run rewrites only the lane paths it judged; for one path the entry with the newer observed_at wins, so a slower,
older run never overwrites a newer one. A `removed` entry from an earlier run is dropped once its path is gone; a
ticket file is deleted once every path in it is gone and its newest observation is more than KEEP_DAYS days old.
"""
import fcntl
import json
import os
import re
import stat
import sys
import time

LOCK_WAIT = 10
MAX_LINES = 20
MAX_CHARS = 600
KEEP_DAYS = 30
CLASSES = ("durable", "transient")
OUTCOMES = ("removed", "refused")
_TICKET = re.compile(r"[A-Z]{2,10}-[0-9]+")


def ledger_dir():
    return os.environ.get("LANE_CLEANUP_DIR") or os.path.join(os.path.expanduser("~"), ".claude", "state",
                                                               "lane-cleanup")


def ticket_of(t):
    """The ticket upper-cased; ValueError for anything that is not KEY-123 (a file name is built from it)."""
    T = str(t or "").upper()
    if not _TICKET.fullmatch(T):
        raise ValueError("not a ticket: %r" % t)
    return T


def ticket_file(t):
    return os.path.join(ledger_dir(), ticket_of(t) + ".json")


def _shape_problem(d):
    """Why a parsed file is not a ledger record, or None."""
    if not isinstance(d, dict):
        return "not an object"
    lanes = d.get("lanes")
    if not isinstance(lanes, dict):
        return "no lanes object"
    for p, e in lanes.items():
        if not isinstance(e, dict):
            return "lane %s is not an object" % p
        if not isinstance(e.get("observed_at"), (int, float)) or isinstance(e.get("observed_at"), bool):
            return "lane %s has no observed_at" % p
        if e.get("outcome") not in OUTCOMES:
            return "lane %s has outcome %r" % (p, e.get("outcome"))
        refs = e.get("refusals")
        if not isinstance(refs, list) or not all(isinstance(r, dict) and r.get("class") in CLASSES for r in refs):
            return "lane %s has malformed refusals" % p
    if not isinstance(d.get("branches", []), list):
        return "branches is not a list"
    return None


def read(t):
    """("record", data), ("missing", None) or ("unreadable", why). A file that exists but cannot be opened, is not
    JSON or is not a record is unreadable, never missing (rc.read_json returns its default for both)."""
    p = ticket_file(t)
    try:
        with open(p) as f:
            text = f.read()
    except FileNotFoundError:
        return "missing", None
    except OSError as e:
        return "unreadable", "%s: %s" % (type(e).__name__, e.strerror or e)
    try:
        data = json.loads(text)
    except ValueError as e:
        return "unreadable", "not JSON: %s" % e
    why = _shape_problem(data)
    return ("unreadable", why) if why else ("record", data)


def fingerprint(lane, rel, xy=None):
    """A blocker path's lstat as the record keeps it: exists, type, mtime_ns, size (all None but exists when absent)."""
    try:
        st = os.lstat(os.path.join(lane, rel))
    except OSError:
        return {"path": rel, "xy": xy, "exists": False, "type": None, "mtime_ns": None, "size": None}
    m = st.st_mode
    kind = ("link" if stat.S_ISLNK(m) else "dir" if stat.S_ISDIR(m) else "file" if stat.S_ISREG(m) else "other")
    return {"path": rel, "xy": xy, "exists": True, "type": kind, "mtime_ns": st.st_mtime_ns, "size": st.st_size}


def _fp_key(f):
    return (bool(f.get("exists")), f.get("type"), f.get("mtime_ns"), f.get("size"))


def same_fingerprint(lane, blocker):
    """Does the blocker path read now as it did at refusal time? A deleted tracked file stays absent (equal); a
    reverted change, a new or removed entry in an ignored folder changes mtime_ns or size (different)."""
    return _fp_key(fingerprint(lane, blocker.get("path") or "", blocker.get("xy"))) == _fp_key(blocker)


# --------------------------------------------------------------------------------------------- writing
class _Locked:
    """flock on <ledger dir>/<TICKET>.lock, retried every 0.1 s for LOCK_WAIT seconds, then TimeoutError."""

    def __init__(self, T, blocking=True):
        self.path, self.blocking, self.fh = os.path.join(ledger_dir(), T + ".lock"), blocking, None

    def __enter__(self):
        self.fh = open(self.path, "a+")
        end = time.monotonic() + LOCK_WAIT
        try:
            while True:
                try:
                    fcntl.flock(self.fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    return self
                except BlockingIOError:
                    if not self.blocking or time.monotonic() >= end:
                        raise TimeoutError("%s held" % self.path) if self.blocking else BlockingIOError(self.path)
                    time.sleep(0.1)
        except BaseException:
            self.fh.close()
            raise

    def __exit__(self, *exc):
        fcntl.flock(self.fh, fcntl.LOCK_UN)
        self.fh.close()


def _cap_line(line):
    line = str(line)
    return (line[:MAX_CHARS], len(line) - MAX_CHARS) if len(line) > MAX_CHARS else (line, 0)


def _capped(items):
    """(items with lines cut, {"lines": dropped, "chars": cut}) for refusal or branch rows."""
    out, chars = [], 0
    for r in items[:MAX_LINES]:
        r = dict(r)
        r["line"], r["cut"] = _cap_line(r.get("line", ""))
        chars += r["cut"]
        out.append(r)
    return out, {"lines": max(0, len(items) - MAX_LINES), "chars": chars}


def append(runfile, kind, args):
    """One judgment, as one JSON line in the run-local file new-lane hands to `write` on its way out.

    lane PATH HEAD BRANCH LOCKED BASE removed
    lane PATH HEAD BRANCH LOCKED BASE refused CLASS KIND LINE [XY REL]...   (the pairs: lane_scan's blockers)
    branch CLASS KIND LINE
    The blockers are fingerprinted here, at refusal time."""
    if kind == "lane":
        if len(args) < 6:
            raise ValueError("lane: PATH HEAD BRANCH LOCKED BASE OUTCOME ...")
        path, head, branch, locked, base, outcome = args[:6]
        row = {"kind": "lane", "path": path, "head": head, "branch": branch, "locked": locked == "1", "base": base,
               "outcome": outcome}
        rest = args[6:]
        if outcome == "removed":
            if rest:
                raise ValueError("lane removed takes no refusal")
            row["refusals"] = []
        elif outcome == "refused":
            if len(rest) < 3 or (len(rest) - 3) % 2:
                raise ValueError("lane refused: CLASS KIND LINE [XY REL]...")
            cls, rkind, line = rest[:3]
            if cls not in CLASSES:
                raise ValueError("class %r" % cls)
            ref = {"class": cls, "kind": rkind, "line": line}
            pairs = rest[3:]
            if pairs:
                ref["blockers"] = [fingerprint(path, pairs[i + 1], pairs[i]) for i in range(0, len(pairs), 2)]
                ref["paths"] = [b["path"] for b in ref["blockers"]]
            row["refusals"] = [ref]
        else:
            raise ValueError("outcome %r" % outcome)
    elif kind == "branch":
        if len(args) != 3 or args[0] not in CLASSES:
            raise ValueError("branch: CLASS KIND LINE")
        row = {"kind": "branch", "class": args[0], "kind_": args[1], "line": args[2]}
    else:
        raise ValueError("kind %r" % kind)
    with open(runfile, "a") as f:
        f.write(json.dumps(row) + "\n")


def _run_rows(runfile, observed_at):
    lanes, branches = {}, []
    with open(runfile) as f:
        for ln in f:
            if not ln.strip():
                continue
            r = json.loads(ln)
            if r.get("kind") == "branch":
                branches.append({"observed_at": observed_at, "class": r["class"], "kind": r["kind_"], "line": r["line"]})
                continue
            e = lanes.get(r["path"])
            refs = (e["refusals"] if e else []) + r["refusals"]
            e = {"observed_at": observed_at, "head": r["head"], "branch": r["branch"], "locked": r["locked"],
                 "base": r["base"], "outcome": "refused" if any(x for x in refs) else r["outcome"]}
            e["refusals"], e["truncated"] = _capped(refs)
            lanes[r["path"]] = e
    return lanes, branches


def _newest(d):
    times = [e.get("observed_at") or 0 for e in (d.get("lanes") or {}).values()]
    times.append(d.get("observed_at") or 0)
    return max(times)


def _write_file(p, data):
    tmp = "%s.%d.tmp" % (p, os.getpid())
    with open(tmp, "w") as f:
        json.dump(data, f, indent=1, sort_keys=True)
    os.replace(tmp, p)


def write(ticket, observed_at, exit_code, runfile, now=None):
    """Merge one run's judgments into the ticket's file, under its lock. Returns a list of warnings (an unreadable
    file kept aside). Raises on any failure, which new-lane prints as a warning without changing its exit code."""
    T = ticket_of(ticket)
    observed_at = float(observed_at)
    run_lanes, run_branches = _run_rows(runfile, observed_at)
    d = ledger_dir()
    os.makedirs(d, exist_ok=True)
    warnings = []
    with _Locked(T):
        p = os.path.join(d, T + ".json")
        state, data = read(T)
        if state == "unreadable":
            aside = "%s.corrupt-%d" % (p, int(time.time() * 1000))
            os.replace(p, aside)
            warnings.append("the unreadable cleanup ledger (%s) was kept aside as %s" % (data, aside))
            data = None
        data = data or {"lanes": {}}
        lanes = data.setdefault("lanes", {})
        for path, e in run_lanes.items():
            old = lanes.get(path)
            if old and (old.get("observed_at") or 0) > observed_at:
                continue
            lanes[path] = e
        for path in [x for x, e in lanes.items() if x not in run_lanes and e.get("outcome") == "removed"
                     and not os.path.lexists(x)]:
            del lanes[path]
        if observed_at >= (data.get("observed_at") or 0):
            data["branches"], data["branches_truncated"] = _capped(run_branches)
            data["exit_code"], data["observed_at"] = int(exit_code), observed_at
        _write_file(p, data)
    _prune_others(T, now if now is not None else time.time())
    return warnings


def _prune_others(T, now):
    """Delete another ticket's file once every path in it is gone and its newest observation is KEEP_DAYS old. Each
    file is taken under its own lock, non-blocking; a busy one is left for a later run. Lock files are never deleted."""
    d = ledger_dir()
    try:
        names = os.listdir(d)
    except OSError:
        return
    for name in names:
        if not name.endswith(".json") or name == T + ".json" or not _TICKET.fullmatch(name[:-5]):
            continue
        other = name[:-5]
        try:
            with _Locked(other, blocking=False):
                state, data = read(other)
                if state != "record" or now - _newest(data) <= KEEP_DAYS * 86400:
                    continue
                if any(os.path.lexists(x) for x in data.get("lanes") or {}):
                    continue
                os.remove(os.path.join(d, name))
                # The .lock stays (r9e-c review note): unlinking a lock file while holding it lets a writer that
                # opened it first and one that creates it afresh hold two different locks for one ticket at once.
        except (OSError, BlockingIOError, TimeoutError):
            continue


def main(argv):
    try:
        if len(argv) >= 3 and argv[0] == "append":
            append(argv[1], argv[2], argv[3:])
            return 0
        if len(argv) == 5 and argv[0] == "write":
            for w in write(argv[1], argv[2], argv[3], argv[4]):
                print(w, file=sys.stderr)
            return 0
    except Exception as e:      # noqa: BLE001: new-lane shows this line, and its own exit code stands
        print("%s: %s" % (type(e).__name__, e), file=sys.stderr)
        return 1
    print("usage: cleanup_ledger.py append RUNFILE lane|branch ... | write TICKET OBSERVED_AT EXIT_CODE RUNFILE",
          file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
