"""lib/wait_records.py: gate holders, gate waiters and slot waiters under the waiter-record contract (CAR-4 2b, 2c).

CAR-4 plan revision 3, section B and its test plan; the contract is CAR-4 comment 6538263847. Records are written into
temporary directories and name real sleeping processes, so `proc_start` is what `ps` really prints; every sleeper is
started in its own session and killed by its own process group in a finally. The contract cross-check runs the
product repo's own `scripts/ci/tia/slots.py status --format json` against the same temporary directory, read-only.
"""

import json
import os
import signal
import re
import subprocess
import sys
import time

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "lib"))
sys.path.insert(0, HERE)
import wait_records as wr  # noqa: E402
from livepaths import PACKAGE  # noqa: E402   lane-config, for the product checkout in the cross-check

PS_ENV = dict(os.environ, TZ="UTC", LC_ALL="C")
SECRET_CMD = "git push origin do-not-print-this-command"


@pytest.fixture
def sleeper():
    started = []

    def start():
        p = subprocess.Popen(
            ["/bin/sleep", "300"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        started.append(p)
        lstart = subprocess.run(
            ["ps", "-o", "lstart=", "-p", str(p.pid)], capture_output=True, text=True, env=PS_ENV
        ).stdout.strip()
        assert lstart, "ps printed no start time for our own child"
        return p.pid, lstart

    try:
        yield start
    finally:
        for p in started:
            try:
                os.killpg(p.pid, signal.SIGKILL)  # our own child, its own group (start_new_session)
            except ProcessLookupError:
                pass
            p.wait()


@pytest.fixture
def zombie():
    """(pid, proc_start) of our own child that has exited and is not reaped yet: ps shows it as a zombie. SIGCHLD
    is set to its default for the fixture's life (an ignored SIGCHLD would reap it at once) and restored after."""
    before = signal.signal(signal.SIGCHLD, signal.SIG_DFL)
    p = subprocess.Popen(
        ["/bin/sleep", "0.3"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    try:
        lstart = subprocess.run(
            ["ps", "-o", "lstart=", "-p", str(p.pid)], capture_output=True, text=True, env=PS_ENV
        ).stdout.strip()
        for _ in range(50):
            stat = subprocess.run(
                ["ps", "-o", "stat=", "-p", str(p.pid)], capture_output=True, text=True, env=PS_ENV
            ).stdout.strip()
            if stat.startswith("Z"):
                break
            time.sleep(0.1)
        assert stat.startswith("Z"), "our child did not show as a zombie: %r" % stat
        yield p.pid, lstart
    finally:
        p.wait()  # reaps it; it has already exited
        signal.signal(signal.SIGCHLD, before)


def dead_pid():
    p = subprocess.Popen(["/usr/bin/true"])
    p.wait()
    return p.pid


def shifted(lstart):
    """The same ps lstart one minute later: a proc_start that does not match."""
    from datetime import datetime, timedelta

    t = datetime.strptime(" ".join(lstart.split()), "%a %b %d %H:%M:%S %Y") + timedelta(minutes=1)
    return t.strftime("%a %b %d %H:%M:%S %Y")


def waiter(d, pid, proc_start, since, worktree, kind="slots", token=None, **extra):
    token = token or "%x" % (abs(hash((pid, since, kind, worktree))) % (1 << 40))
    rec = dict(
        {
            "pid": pid,
            "pgid": pid,
            "since": since,
            "worktree": worktree,
            "cmd": SECRET_CMD,
            "proc_start": proc_start,
            "token": token,
            "kind": kind,
        },
        **extra,
    )
    if kind == "slots":
        rec.setdefault("n", 2)
        rec.setdefault("label", "unit:pytest")
    else:
        rec.setdefault("mode", "solo")
    (d / ("waiter-%d-%s.json" % (pid, token))).write_text(json.dumps(rec))
    return rec


def holder(
    d, name, pid, proc_start, worktree, mode="solo", started_at=1761800000.0, pgid=None, **extra
):
    """A gate entry as `prepush_gate_lock.py` writes one (:621-635). The default started_at (2025-10-30) lies before
    every sleeper's start, so a mismatched proc_start there reads as a reused pid."""
    rec = {
        "pid": pid,
        "pgid": pgid,
        "proc_start": proc_start,
        "started_at": started_at,
        "cwd": "/tmp/snap",
        "worktree": worktree,
        "cmd": SECRET_CMD,
        "session": "",
        "ppid": 1,
        "mode": mode,
    }
    rec.update(extra)
    (d / name).write_text(json.dumps(rec))
    return rec


def respaced(lstart):
    """The same ps lstart with its spacing changed: a different string, the same start time."""
    return "  ".join(lstart.split())


def snapshot(d):
    return sorted((p.name, p.stat().st_size, p.stat().st_mtime_ns) for p in d.iterdir())


@pytest.fixture
def lanes(tmp_path):
    root = tmp_path / "wt"
    out = {}
    for name in ("lane-a", "lane-b", "lane-c", "lane-ab"):
        (root / name / "sub").mkdir(parents=True)
        out[name] = str(root / name)
    return out


# ---------------------------------------------------------------------------------------------------- gate
def test_gate_lock_free_with_a_live_gate_1_holder_and_a_live_waiter(tmp_path, sleeper, lanes):
    gate = tmp_path / "gate"
    gate.mkdir()
    hpid, hstart = sleeper()
    wpid, wstart = sleeper()
    holder(gate, "gate-1.lock", hpid, hstart, lanes["lane-b"])
    waiter(gate, wpid, wstart, "2026-10-30T12:47:05.000001Z", lanes["lane-a"] + "/sub", kind="gate")
    before = snapshot(gate)
    st = wr.gate_state(str(gate), lanes)
    assert [(h["lane"], h["entry"]) for h in st["holders"]] == [("lane-b", "gate-1.lock")]
    assert wr.gate_lines(st, "lane-a") == [
        "waiting on gate held by lane-b since %s (waiting since 12:47Z)" % wr.hhmm(hstart)
    ]
    assert wr.gate_lines(st, "lane-b") == []
    assert SECRET_CMD not in json.dumps(st) and lanes["lane-a"] not in json.dumps(st)
    assert snapshot(gate) == before, "a reader deletes and rewrites nothing"


def test_two_live_shared_holders_are_named_and_the_earliest_start_is_the_since(
    tmp_path, sleeper, lanes
):
    gate = tmp_path / "gate"
    gate.mkdir()
    first = sleeper()
    second = sleeper()
    wpid, wstart = sleeper()
    holder(gate, "gate-1.lock", second[0], second[1], lanes["lane-c"], mode="shared")
    holder(gate, "gate.lock", first[0], "Thu Oct 30 09:00:00 2025", lanes["lane-b"], mode="shared")
    st = wr.gate_state(str(gate), lanes)  # gate.lock's proc_start does not match
    assert [h["lane"] for h in st["holders"]] == ["lane-c"]
    assert [h["lane"] for h in st["not_running"]] == ["lane-b"]
    holder(gate, "gate.lock", first[0], first[1], lanes["lane-b"], mode="shared")
    waiter(gate, wpid, wstart, "2026-10-30T12:47:05.000001Z", lanes["lane-a"], kind="gate")
    st = wr.gate_state(str(gate), lanes)
    assert [h["lane"] for h in st["holders"]] == ["lane-b", "lane-c"]
    earliest = min((first[1], second[1]), key=wr.parse_lstart)
    assert wr.gate_lines(st, "lane-a") == [
        "waiting on gate held by lane-b, lane-c since %s (waiting since 12:47Z)" % wr.hhmm(earliest)
    ]


def test_a_dead_or_reused_holder_is_not_running(tmp_path, sleeper, lanes):
    gate = tmp_path / "gate"
    gate.mkdir()
    wpid, wstart = sleeper()
    rpid, rstart = sleeper()
    holder(gate, "gate.lock", dead_pid(), "Thu Oct 30 12:46:00 2026", lanes["lane-b"])
    holder(gate, "gate-1.lock", rpid, shifted(rstart), lanes["lane-c"])
    waiter(gate, wpid, wstart, "2026-10-30T12:47:05.000001Z", lanes["lane-a"], kind="gate")
    st = wr.gate_state(str(gate), lanes)
    assert st["holders"] == []
    assert [h["lane"] for h in st["not_running"]] == ["lane-b", "lane-c"]
    assert wr.gate_lines(st, "lane-a") == [
        "gate holder lane-b not running",
        "gate holder lane-c not running",
    ]


def test_a_holder_whose_start_cannot_be_read_is_held_unconfirmed(tmp_path, sleeper, lanes):
    gate = tmp_path / "gate"
    gate.mkdir()
    (hpid, _), (gpid, _), (wpid, wstart) = sleeper(), sleeper(), sleeper()
    holder(gate, "gate.lock", hpid, None, lanes["lane-b"])
    holder(gate, "gate-1.lock", gpid, "not a start time", lanes["lane-c"])
    waiter(gate, wpid, wstart, "2026-10-30T12:47:05.000001Z", lanes["lane-a"], kind="gate")
    st = wr.gate_state(str(gate), lanes)
    assert [(h["lane"], h["note"]) for h in st["holders"]] == [
        ("lane-b", "holder unconfirmed"),
        ("lane-c", "holder unconfirmed"),
    ]
    assert st["not_running"] == []
    assert wr.gate_lines(st, "lane-a") == [
        "waiting on gate held by lane-b (holder unconfirmed), lane-c (holder unconfirmed) since 12:47Z "
        "(waiting since 12:47Z)"
    ]


def test_a_dead_or_reused_pid_whose_group_still_runs_is_held(tmp_path, sleeper, lanes):
    gate = tmp_path / "gate"
    gate.mkdir()
    (gpid, _), (rpid, rstart), (wpid, wstart) = sleeper(), sleeper(), sleeper()
    holder(gate, "gate.lock", dead_pid(), "Thu Oct 30 12:46:00 2026", lanes["lane-b"], pgid=gpid)
    holder(gate, "gate-1.lock", rpid, shifted(rstart), lanes["lane-c"], pgid=gpid)
    waiter(gate, wpid, wstart, "2026-10-30T12:47:05.000001Z", lanes["lane-a"], kind="gate")
    st = wr.gate_state(str(gate), lanes)
    assert [(h["lane"], h["note"]) for h in st["holders"]] == [
        ("lane-b", "helper gone, its gate still running"),
        ("lane-c", "helper gone, its gate still running"),
    ]
    assert wr.gate_lines(st, "lane-a") == [
        "waiting on gate held by lane-b (helper gone, its gate still running), lane-c (helper gone, its gate "
        "still running) since 12:46Z (waiting since 12:47Z)"
    ]


def test_a_dead_pid_with_a_dead_group_is_not_running(tmp_path, lanes):
    gate = tmp_path / "gate"
    gate.mkdir()
    holder(
        gate, "gate.lock", dead_pid(), "Thu Oct 30 12:46:00 2026", lanes["lane-b"], pgid=dead_pid()
    )
    st = wr.gate_state(str(gate), lanes)
    assert st["holders"] == [] and [h["lane"] for h in st["not_running"]] == ["lane-b"]


def test_a_dead_pid_whose_group_holds_only_a_zombie_is_not_running(tmp_path, zombie, lanes):
    """The gate's `_group_alive` (:317-329) counts EPERM as gone: macOS answers it for a group whose only member is a
    zombie. The zombie fixture runs in its own session, so its pid is such a group."""
    zpid, _ = zombie
    try:
        os.killpg(zpid, 0)
        pytest.skip("this system answers killpg on a zombie-only group with success, not EPERM")
    except PermissionError:
        pass
    except ProcessLookupError:
        pytest.skip("this system answers killpg on a zombie-only group with ESRCH, not EPERM")
    gate = tmp_path / "gate"
    gate.mkdir()
    holder(gate, "gate.lock", dead_pid(), "Thu Oct 30 12:46:00 2026", lanes["lane-b"], pgid=zpid)
    st = wr.gate_state(str(gate), lanes)
    assert st["holders"] == [] and [h["lane"] for h in st["not_running"]] == ["lane-b"]


def test_a_spawning_holder_with_no_group_and_a_dead_pid_is_held(tmp_path, lanes):
    gate = tmp_path / "gate"
    gate.mkdir()
    holder(
        gate,
        "gate.lock",
        dead_pid(),
        "Thu Oct 30 12:46:00 2026",
        lanes["lane-b"],
        spawning_at=1761800001.0,
    )
    st = wr.gate_state(str(gate), lanes)
    assert [(h["lane"], h["note"]) for h in st["holders"]] == [("lane-b", "holder starting")]
    assert st["not_running"] == []


def test_a_start_mismatch_not_later_than_the_lock_keeps_the_holder(tmp_path, sleeper, lanes):
    """:487-497: reused only when the current start is later than started_at + 2 s."""
    gate = tmp_path / "gate"
    gate.mkdir()
    hpid, hstart = sleeper()
    holder(gate, "gate.lock", hpid, shifted(hstart), lanes["lane-b"], started_at=time.time())
    st = wr.gate_state(str(gate), lanes)
    assert [(h["lane"], h["note"]) for h in st["holders"]] == [("lane-b", None)]


def test_a_start_differing_only_in_spacing_is_the_same_start(tmp_path, sleeper, lanes):
    gate = tmp_path / "gate"
    gate.mkdir()
    hpid, hstart = sleeper()
    holder(gate, "gate.lock", hpid, respaced(hstart), lanes["lane-b"])
    st = wr.gate_state(str(gate), lanes)
    assert [(h["lane"], h["note"]) for h in st["holders"]] == [("lane-b", None)]


def test_a_malformed_gate_lock_is_held_by_unknown_unconfirmed(tmp_path, sleeper, lanes):
    gate = tmp_path / "gate"
    gate.mkdir()
    (gate / "gate.lock").write_text('{"pid": 12')
    wpid, wstart = sleeper()
    waiter(gate, wpid, wstart, "2026-10-30T12:47:05.000001Z", lanes["lane-a"], kind="gate")
    st = wr.gate_state(str(gate), lanes)
    assert [(h["lane"], h["note"]) for h in st["holders"]] == [("unknown", "holder unconfirmed")]
    assert wr.gate_lines(st, "lane-a") == [
        "waiting on gate held by unknown (holder unconfirmed) since 12:47Z (waiting since 12:47Z)"
    ]


def test_gate_waiters_that_fail_the_liveness_rule_are_never_shown(tmp_path, sleeper, lanes):
    gate = tmp_path / "gate"
    gate.mkdir()
    hpid, hstart = sleeper()
    mpid, mstart = sleeper()
    npid, _ = sleeper()
    holder(gate, "gate.lock", hpid, hstart, lanes["lane-b"])
    waiter(
        gate,
        dead_pid(),
        "Thu Oct 30 12:46:00 2026",
        "2026-10-30T12:47:01.000000Z",
        lanes["lane-a"],
        kind="gate",
    )
    waiter(gate, mpid, shifted(mstart), "2026-10-30T12:47:02.000000Z", lanes["lane-a"], kind="gate")
    waiter(gate, npid, None, "2026-10-30T12:47:03.000000Z", lanes["lane-a"], kind="gate")
    (gate / "waiter-1-bad.json").write_text("{not json")
    (gate / ".waiter-1-tmp.tmp").write_text("{}")
    st = wr.gate_state(str(gate), lanes)
    assert st["waiters"] == [] and wr.gate_lines(st, "lane-a") == []
    assert [u["file"] for u in st["unreadable"]] == ["waiter-1-bad.json"]


# ---------------------------------------------------------------------------------------------------- slots
def test_ahead_counts_the_head_and_earlier_arrivals_with_ties_broken_by_pid_then_token(
    tmp_path, sleeper, lanes
):
    slots = tmp_path / "slots"
    slots.mkdir()
    (hpid, hstart), (apid, astart), (bpid, bstart) = sleeper(), sleeper(), sleeper()
    head = waiter(
        slots, hpid, hstart, "2026-10-30T12:50:00.000000Z", lanes["lane-c"], token="aaaa01"
    )
    same = "2026-10-30T12:47:00.000000Z"  # two waiters arrive in the same microsecond
    lo, hi = sorted([(apid, astart, "lane-a"), (bpid, bstart, "lane-b")])
    waiter(slots, lo[0], lo[1], same, lanes[lo[2]], token="ffff02")
    waiter(slots, hi[0], hi[1], same, lanes[hi[2]], token="0000ff")
    (slots / "queue.head").write_text(
        json.dumps({"n": 2, "label": "x", "pid": hpid, "since": 1.0, "token": head["token"]})
    )
    before = snapshot(slots)
    st = wr.slot_state(str(slots), lanes)
    got = {w["lane"]: (w["head"], w["ahead"]) for w in st["waiters"]}
    assert got == {"lane-c": (True, 0), lo[2]: (False, 1), hi[2]: (False, 2)}
    assert wr.slot_lines(st, lo[2]) == ["waiting for test slots (1 ahead)"]
    assert SECRET_CMD not in json.dumps(st) and "unit:pytest" not in json.dumps(st)
    assert snapshot(slots) == before


def test_a_head_whose_token_names_no_live_record_is_no_head(tmp_path, sleeper, lanes):
    slots = tmp_path / "slots"
    slots.mkdir()
    (hpid, hstart), (apid, astart) = sleeper(), sleeper()
    waiter(slots, hpid, hstart, "2026-10-30T12:50:00.000000Z", lanes["lane-c"], token="aaaa01")
    waiter(slots, apid, astart, "2026-10-30T12:51:00.000000Z", lanes["lane-a"], token="bbbb02")
    (slots / "queue.head").write_text(json.dumps({"pid": hpid, "token": "not-a-token"}))
    st = wr.slot_state(str(slots), lanes)
    assert {w["lane"]: (w["head"], w["ahead"]) for w in st["waiters"]} == {
        "lane-c": (False, 0),
        "lane-a": (False, 1),
    }


def test_unconfirmed_and_unreadable_slot_records_are_never_counted(tmp_path, sleeper, lanes):
    slots = tmp_path / "slots"
    slots.mkdir()
    (apid, astart), (npid, _), (mpid, mstart) = sleeper(), sleeper(), sleeper()
    waiter(slots, npid, None, "2026-10-30T12:40:00.000000Z", lanes["lane-b"])  # null proc_start
    waiter(
        slots, mpid, shifted(mstart), "2026-10-30T12:41:00.000000Z", lanes["lane-b"]
    )  # pid reused
    waiter(
        slots,
        dead_pid(),
        "Thu Oct 30 12:46:00 2026",
        "2026-10-30T12:42:00.000000Z",
        lanes["lane-b"],
    )
    (slots / "waiter-2-zz.json").write_text(
        json.dumps({"pid": "two", "since": "x", "token": "zz", "kind": "slots"})
    )
    (slots / ".waiter-3-yy.tmp").write_text("{}")
    waiter(slots, apid, astart, "2026-10-30T12:47:00.000000Z", lanes["lane-a"])
    st = wr.slot_state(str(slots), lanes)
    assert [(w["lane"], w["ahead"]) for w in st["waiters"]] == [("lane-a", 0)]
    assert [u["file"] for u in st["unreadable"]] == ["waiter-2-zz.json"]


def test_a_record_of_the_other_kind_is_ignored(tmp_path, sleeper, lanes):
    gate = tmp_path / "gate"
    gate.mkdir()
    apid, astart = sleeper()
    waiter(gate, apid, astart, "2026-10-30T12:47:00.000000Z", lanes["lane-a"], kind="slots")
    assert wr.gate_state(str(gate), lanes)["waiters"] == []


# ---------------------------------------------------------------------------------------------------- lanes
def test_lane_mapping_is_by_whole_path_component(tmp_path, lanes):
    assert wr.lane_of(lanes["lane-a"] + "/sub", lanes) == "lane-a"
    assert wr.lane_of(lanes["lane-ab"] + "/sub", {"lane-a": lanes["lane-a"]}) == "sub"
    assert wr.lane_of(lanes["lane-ab"], {"lane-a": lanes["lane-a"]}) == "lane-ab"
    link = tmp_path / "link-to-b"
    link.symlink_to(lanes["lane-b"])
    assert wr.lane_of(str(link / "sub"), lanes) == "lane-b"
    assert wr.lane_of("/tmp/gate-snapshot-\x1b[31m", {}) == "gate-snapshot-\\x1b[31m"


def _no_hang(seconds=10):
    def fail(*_):
        raise AssertionError("the reader hung")

    old = signal.signal(signal.SIGALRM, fail)
    signal.alarm(seconds)
    return old


def _done(old):
    signal.alarm(0)
    signal.signal(signal.SIGALRM, old)


def test_special_files_and_bad_values_neither_crash_nor_hang(tmp_path, sleeper, lanes):
    """DS M1: a FIFO named gate.lock, a waiter record that links to /dev/zero, a queue.head that is a FIFO, an
    overflowing started_at, a NUL in a recorded worktree and a record past RECORD_MAX: every one is read as
    unreadable or unconfirmed, at once."""
    gate, slots = tmp_path / "gate", tmp_path / "slots"
    gate.mkdir()
    slots.mkdir()
    os.mkfifo(gate / "gate.lock")
    hpid, hstart = sleeper()
    holder(gate, "gate-1.lock", hpid, hstart, "/tmp/a\x00b")
    (gate / "gate-2.lock").write_text(
        '{"pid": %d, "proc_start": "%s", "started_at": 1%s, "worktree": "%s"}'
        % (hpid, hstart, "0" * 400, lanes["lane-b"])
    )
    (gate / "gate-3.lock").write_text(json.dumps({"pid": hpid, "pad": "x" * (64 * 1024 + 1)}))
    (gate / "waiter-1-zero.json").symlink_to("/dev/zero")
    os.mkfifo(slots / "queue.head")
    (slots / "waiter-2-zero.json").symlink_to("/dev/zero")
    wpid, wstart = sleeper()
    waiter(slots, wpid, wstart, "2026-10-30T12:47:00.000000Z", lanes["lane-a"])
    old = _no_hang()
    try:
        g = wr.gate_state(str(gate), lanes)
        sl = wr.slot_state(str(slots), lanes)
    finally:
        _done(old)
    by_entry = {h["entry"]: h for h in g["holders"] + g["not_running"]}
    assert (
        by_entry["gate.lock"]["lane"] == "unknown"
        and by_entry["gate.lock"]["note"] == "holder unconfirmed"
    )
    assert by_entry["gate-1.lock"]["lane"] == "a\\x00b"
    assert (
        by_entry["gate-2.lock"]["lane"] == "lane-b"
        and by_entry["gate-2.lock"]["note"] == "holder unconfirmed"
    )
    assert by_entry["gate-3.lock"]["lane"] == "unknown"
    assert [u["file"] for u in g["unreadable"]] == ["waiter-1-zero.json"]
    assert g["unreadable"][0]["reason"] == "not a regular file"
    assert [(w["lane"], w["head"], w["ahead"]) for w in sl["waiters"]] == [("lane-a", False, 0)]
    assert [u["file"] for u in sl["unreadable"]] == ["waiter-2-zero.json"]


def test_an_entry_that_vanishes_while_listed_is_listed_again(tmp_path, sleeper, lanes, monkeypatch):
    """DS L4, the gate's own `holders()` (:395-410): gate.lock is gone when read the first time (a release moved
    gate-1.lock over it), so the directory is listed again and both live gates are seen; at most HOLDER_READS
    listings are made."""
    gate = tmp_path / "gate"
    gate.mkdir()
    (apid, astart), (bpid, bstart) = sleeper(), sleeper()
    holder(gate, "gate.lock", apid, astart, lanes["lane-b"], mode="shared")
    holder(gate, "gate-1.lock", bpid, bstart, lanes["lane-c"], mode="shared")
    real, reads = wr.read_holder, []

    def flaky(path):
        reads.append(os.path.basename(path))
        if len(reads) == 1:
            return None
        return real(path)

    monkeypatch.setattr(wr, "read_holder", flaky)
    st = wr.gate_state(str(gate), lanes)
    assert [h["lane"] for h in st["holders"]] == ["lane-b", "lane-c"]
    assert reads == ["gate.lock", "gate.lock", "gate-1.lock"]
    reads.clear()
    monkeypatch.setattr(wr, "read_holder", lambda path: reads.append(path))
    assert wr.gate_state(str(gate), lanes)["holders"] == []
    assert len(reads) == wr.HOLDER_READS


def test_times_are_hhmm_utc():
    assert wr.hhmm("2026-10-30T12:47:05.123456Z") == "12:47Z"
    assert wr.hhmm("Thu Oct 30 12:46:00 2026") == "12:46Z"
    assert wr.hhmm(None) == "?"


# ---------------------------------------------------------------------------------------------------- contract
@pytest.mark.live_machine
def test_ahead_counts_agree_with_the_product_repo_s_own_slots_status(tmp_path, sleeper, lanes):
    """The drift guard second-opinion proposed: the product repo's `slots.py status --format json`, pointed at the
    same temporary slots directory (AGENCY_TEST_SLOTS_DIR), must give every waiter the ahead count slot_state does.
    Skipped where the product checkout (from its registered lane config) or its waiter-record support is absent."""
    lane_config = os.path.join(PACKAGE, "bin", "lane-config")
    found = subprocess.run(
        [lane_config, "value", "KEY", "checkout"], capture_output=True, text=True
    )
    checkout = found.stdout.strip()
    script = os.path.join(checkout, "scripts", "ci", "tia", "slots.py")
    if found.returncode != 0 or not os.path.isfile(script):
        pytest.skip("no product checkout registered on this machine")
    slots = tmp_path / "slots"
    slots.mkdir()
    recs = []
    for i, since in enumerate(
        [
            "2026-10-30T12:50:00.000000Z",
            "2026-10-30T12:47:00.000000Z",
            "2026-10-30T12:47:00.000000Z",
            "2026-10-30T12:48:30.500000Z",
        ]
    ):
        pid, start = sleeper()
        recs.append(waiter(slots, pid, start, since, lanes["lane-a"], token="%02dabcd" % i))
    npid, _ = sleeper()
    waiter(slots, npid, None, "2026-10-30T12:40:00.000000Z", lanes["lane-b"])
    (slots / "waiter-2-zz.json").write_text("[]")
    (slots / "queue.head").write_text(
        json.dumps({"pid": recs[0]["pid"], "token": recs[0]["token"], "n": 2})
    )
    before = snapshot(slots)
    env = dict(os.environ, AGENCY_TEST_SLOTS_DIR=str(slots), HOME=str(tmp_path))
    p = subprocess.run(
        [sys.executable, "-I", "-B", script, "status", "--format", "json"],
        capture_output=True,
        text=True,
        env=env,
        cwd=str(tmp_path),
        timeout=60,
    )
    if p.returncode != 0 and "--format" in p.stderr:
        pytest.skip("the product checkout's slots.py predates waiter records")
    assert p.returncode == 0, p.stderr
    theirs = json.loads(p.stdout)
    assert snapshot(slots) == before, "slots.py status changed the temporary directory"
    ours = wr.slot_state(str(slots), lanes)
    assert {(w["pid"], w["token"]): w["ahead"] for w in ours["waiters"]} == {
        (w["pid"], w["token"]): w["ahead"] for w in theirs["waiters"]
    }
    assert len(theirs["waiters"]) == 4 and [w["pid"] for w in theirs["unverified_waiters"]] == [
        npid
    ]
    assert [u["file"] for u in ours["unreadable"]] == [
        u["file"] for u in theirs["unreadable_waiters"]
    ]


def test_a_zombie_holder_pid_is_held_but_a_zombie_waiter_is_not_shown(
    tmp_path, sleeper, zombie, lanes
):
    """The gate counts a zombie holder pid as alive (`kill -0`); the waiter rule does not count a zombie waiter."""
    gate = tmp_path / "gate"
    gate.mkdir()
    zpid, zstart = zombie
    wpid, wstart = sleeper()
    holder(gate, "gate.lock", zpid, zstart, lanes["lane-b"])
    waiter(gate, zpid, zstart, "2026-10-30T12:47:01.000000Z", lanes["lane-c"], kind="gate")
    waiter(gate, wpid, wstart, "2026-10-30T12:47:02.000000Z", lanes["lane-a"], kind="gate")
    st = wr.gate_state(str(gate), lanes)
    assert [h["lane"] for h in st["holders"]] == ["lane-b"] and st["not_running"] == []
    assert [w["lane"] for w in st["waiters"]] == ["lane-a"]


STATUS_LINE = re.compile(
    r"^prepush-gate-lock: (held|free)(?: \([^()]* gate\))? (?:by |\(stale lock: (.*)\)$)"
)


@pytest.mark.live_machine
def test_held_or_not_running_agrees_with_the_product_repo_s_own_gate_status(
    tmp_path, sleeper, zombie, lanes
):
    """The drift guard of plan revision 5, set up as revision 5a says: the product repo's own
    `prepush_gate_lock.py status`, pointed at the same temporary gate directory (AGENCY_PREPUSH_LOCK_DIR) with the
    hold limit out of reach (AGENCY_PREPUSH_LOCK_MAX_HOLD_S=100000000) and fresh times, must call each entry held
    exactly where gate_state does and free exactly where gate_state says not running. With the hold limit out of
    reach the gate's age rule, which the reader does not copy, frees no entry, so every entry is compared, and a
    "free" naming a limit fails the test. HOME is the test's own directory, so the gate reads nothing of the real
    one. Skipped where the product checkout (from its registered lane config) is absent."""
    lane_config = os.path.join(PACKAGE, "bin", "lane-config")
    found = subprocess.run(
        [lane_config, "value", "KEY", "checkout"], capture_output=True, text=True
    )
    script = os.path.join(found.stdout.strip(), "scripts", "hooks", "prepush_gate_lock.py")
    if found.returncode != 0 or not os.path.isfile(script):
        pytest.skip("no product checkout registered on this machine")
    gate = tmp_path / "gate"
    gate.mkdir()
    now = time.time()
    (live, lstart), (grp, _), (mis, mstart), (reu, rstart), (bad, _) = (sleeper() for _ in range(5))
    zpid, zstart = zombie
    wt = lanes["lane-b"]
    holder(gate, "gate.lock", live, lstart, wt, started_at=now, mode="shared")
    holder(gate, "gate-1.lock", dead_pid(), lstart, wt, started_at=now, pgid=grp, mode="shared")
    holder(
        gate, "gate-2.lock", dead_pid(), lstart, wt, started_at=now, pgid=dead_pid(), mode="shared"
    )
    holder(
        gate, "gate-3.lock", dead_pid(), lstart, wt, started_at=now, spawning_at=now, mode="shared"
    )
    holder(gate, "gate-4.lock", zpid, zstart, wt, started_at=now, mode="shared")
    # Its lock was taken when its holder started (the measured start), and the record names a start a minute
    # later: a mismatch that is not later than the lock, so the holder stays held.
    mstart_at = wr.parse_lstart(mstart)
    holder(gate, "gate-5.lock", mis, shifted(mstart), wt, started_at=mstart_at, mode="shared")
    rstart_at = wr.parse_lstart(rstart)
    holder(gate, "gate-6.lock", reu, shifted(rstart), wt, started_at=rstart_at - 60, mode="shared")
    holder(gate, "gate-7.lock", bad, "not a start time", wt, started_at=now, mode="shared")
    (gate / "gate-8.lock").write_text('{"pid": 12')  # malformed, with a fresh mtime
    holder(
        gate, "gate-9.lock", dead_pid(), lstart, wt, started_at=now, pgid=zpid, mode="shared"
    )  # EPERM group
    before = snapshot(gate)
    env = dict(
        os.environ,
        AGENCY_PREPUSH_LOCK_DIR=str(gate),
        AGENCY_PREPUSH_LOCK_MAX_HOLD_S="100000000",
        AGENCY_GATE_RUNS_FILE=str(tmp_path / "no-runs.jsonl"),
        AGENCY_TEST_SLOTS_DIR=str(tmp_path / "slots"),
        HOME=str(tmp_path),
    )
    p = subprocess.run(
        [sys.executable, "-I", "-B", script, "status"],
        capture_output=True,
        text=True,
        env=env,
        cwd=str(tmp_path),
        timeout=60,
    )
    assert p.returncode in (0, 1), p.stderr
    theirs = []
    for line in p.stdout.splitlines():
        m = STATUS_LINE.match(line)
        if m:
            theirs.append((m.group(1), m.group(2)))
    ours = wr.gate_state(str(gate), lanes)
    verdict = {h["entry"]: "held" for h in ours["holders"]}
    verdict.update({h["entry"]: "free" for h in ours["not_running"]})
    entries = ["gate.lock"] + ["gate-%d.lock" % i for i in range(1, 10)]
    assert len(theirs) == len(entries), p.stdout
    for entry, (answer, reason) in zip(entries, theirs):
        assert not (answer == "free" and reason and "limit" in reason), (entry, reason)
        assert verdict[entry] == answer, (entry, answer, reason)
    assert [e for e in entries if verdict[e] == "free"] == [
        "gate-2.lock",
        "gate-6.lock",
        "gate-9.lock",
    ]
    assert snapshot(gate) == before, "prepush_gate_lock.py status changed the temporary directory"
