# ruff: noqa: F811  (the fixtures env and repo are imported from test_lane_sh_land and re-bound as test parameters)
"""Tests for the file claim `lane.sh land` and `land-recover` take (Phase 4.2 coordination, OtherApp #nnnn).

The PreToolUse hook never sees a git subprocess, so a hooked `git commit` in another session contests a land's paths
only if the land itself claims them, in the repo-keyed form file_claims.py gives a hooked commit's paths:

    file_claims.py claim-key <repo> <landing paths...>        -> one claim key per path
    file_claims.py claim-check lane-land-<repo hash>-<n> <keys...>  -> exit 1 = contested
    file_claims.py release lane-land-<repo hash>-<n>                -> on every exit path

These assert the INTENDED contract: a contested claim is a readable `land-busy` BEFORE the pending file is written
and before anything changes, naming the landing paths and never the holder; the claim is released on every exit; a
land that outlasts CSA_FILE_CLAIM_TTL_SEC re-claims at the points where it renews its own mutex claim, and a re-claim
that comes back contested is the claim-lost case; a file_claims.py with no `claim-key` is a readable refusal, never a
silent skip, for a one-path land as for a many-path one (the real pre-4.2 kit exits 0 with empty output). The claim id
carries the repo, so two repos' lane 7 never share a record. Every refusal is paired with a recovery that then lands.

Hermetic: the REAL file_claims.py (LANE_FILE_CLAIMS_PY, else lane.sh's own default sibling) runs in a private HOME, so
its ledger is `$HOME/.claude/.file_claims` under tmp_path. `fcwrap.py`, a thin wrapper around it, logs every call and
can, on a chosen claim-check, sleep past a shortened TTL and have another agent take the paths first, so a contest
and an expiry are the real library's own, not a fake's.
"""

from __future__ import annotations

import hashlib
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest
from test_lane_sh_land import (  # noqa: F401  (pytest fixtures)
    BASE,
    FILE_CLAIMS_PY,
    LANE_SH,
    claims_left,
    crash_state,
    env,
    git,
    install_guard,
    lane,
    mklane,
    pending_path,
    repo,
    rows,
    sha,
    snapshot,
)

_WRAPPER = """import json, os, subprocess, sys, time
REAL, LOG = os.environ["FC_REAL"], os.environ["FC_LOG"]
args = sys.argv[1:]
sub = args[0] if args else ""
sys.path.insert(0, os.path.dirname(REAL))
import file_claims as fc
entry = {"argv": args}
step = {}
if sub == "claim-check":
    cnt = LOG + ".n"
    n = (int(open(cnt).read()) if os.path.exists(cnt) else 0) + 1
    open(cnt, "w").write(str(n))
    entry["n"] = n
    step = json.loads(os.environ.get("FC_PLAN", "{}")).get(str(n), {})
    keys, ttl, cdir = args[2:], fc.ttl_from_env(), fc._lib.FILE_CLAIMS_DIR
    if step.get("sleep"):
        time.sleep(step["sleep"])
    mine = lambda: [c for c in fc.read_live_claims(cdir, ttl) if c.get("agent_id") == args[1]]
    entry["live_before"] = bool(mine())
    entry["pending_exists"] = os.path.exists(os.environ.get("FC_PENDING", "/nonexistent"))
    if step.get("steal"):
        entry["stolen"] = bool(fc.try_claim_paths(cdir, ttl, "other-session", keys, 2.0)[0])
if "exit" in step:   # the helper misbehaves on this claim-check: no real call, the given exit and output
    entry["rc"] = step["exit"]
    with open(LOG, "a") as fh:
        fh.write(json.dumps(entry) + "\\n")
    sys.stdout.write(step.get("out", ""))
    sys.exit(step["exit"])
p = subprocess.run([sys.executable, REAL, *args], capture_output=True, text=True)
if sub == "claim-check":
    entry["live_after"] = bool(mine())
entry["rc"] = p.returncode
with open(LOG, "a") as fh:
    fh.write(json.dumps(entry) + "\\n")
sys.stdout.write(p.stdout)
sys.stderr.write(p.stderr)
sys.stdout.flush()
if step.get("sleep_after") and p.returncode == 0:   # the record is written; hold the land inside the helper call
    open(os.environ["FC_MARK"], "w").write("claimed")
    time.sleep(step["sleep_after"])
sys.exit(p.returncode)
"""

# The REAL pre-4.2 kit: an unknown subcommand prints usage to stderr and exits 0 (its main() ends with `return 0`),
# so `claim-key` succeeds with an empty stdout.
_OLD_KIT = """import sys
print("usage: file_claims.py {status|claim-check <id> <paths...>|release <id>|reset|doctor}", file=sys.stderr)
sys.exit(0)
"""
# An old kit that does exit non-zero on an unknown subcommand.
_OLD_KIT_EXIT2 = _OLD_KIT.replace("sys.exit(0)", "sys.exit(2)")
# A kit whose claim-key echoes the raw paths: the right count, but not repo-keyed claim keys.
_RAW_KEYS_KIT = """import sys
if sys.argv[1:2] == ["claim-key"]:
    print("\\n".join(sys.argv[3:]))
sys.exit(0)
"""


def home(env):
    return env["tmp"] / "home"


def real_fc(env, *args):
    """Run the real file_claims.py as the hook kit does, in the test's private HOME."""
    return subprocess.run(
        [sys.executable, FILE_CLAIMS_PY, *args], capture_output=True, text=True, env=env["env"]
    )


def fc_id(repo, n):
    """The land's file-claim id: `lane-land-<land_repo_hash>-<n>`, the hash that also names the pending file."""
    return f"lane-land-{hashlib.sha256(str(repo).encode()).hexdigest()[:12]}-{n}"


def use_wrapper(env, plan=None, ttl=None, pending=None):
    w = env["tmp"] / "fcwrap.py"
    w.write_text(_WRAPPER)
    log = env["tmp"] / "fc.log"
    env["env"].update(
        LANE_FILE_CLAIMS_PY=str(w),
        FC_REAL=FILE_CLAIMS_PY,
        FC_LOG=str(log),
        FC_PLAN=json.dumps(plan or {}),
        FC_MARK=str(env["tmp"] / "mark"),
    )
    if pending is not None:
        env["env"]["FC_PENDING"] = str(pending)
    if ttl is not None:
        env["env"]["CSA_FILE_CLAIM_TTL_SEC"] = str(ttl)
    return log


def calls(log):
    return (
        [json.loads(x) for x in Path(log).read_text().splitlines() if x.strip()]
        if Path(log).exists()
        else []
    )


def hold_as_a_hooked_commit(env, repo, *rel_paths, agent="hooked-commit-1"):
    """Another session's commit in flight: its paths claimed in the repo-keyed form, via the real CLI."""
    keys = real_fc(env, "claim-key", str(repo), *rel_paths)
    assert keys.returncode == 0, keys.stderr
    r = real_fc(env, "claim-check", agent, *keys.stdout.split("\n")[:-1])
    assert r.returncode == 0, r.stderr
    return agent


def two_file_lane(env, repo, n=7):
    wt = mklane(env, repo, n, "lane7.txt", "seven\n")
    (wt / "sub" / "deep").mkdir(parents=True)
    (wt / "sub" / "deep" / "new.txt").write_text("deep\n")
    git(env, wt, "add", "-f", "--", "sub/deep/new.txt", check=True)
    git(env, wt, "commit", "-q", "-m", "deep", "--", "sub/deep/new.txt", check=True)
    return wt


def fc_records(env):
    """The file-claim records of lands (`lane-land-<repo hash>-<n>`), not the mutex claim (`lane-land:<n>:<pid>`)."""
    return [x["agent_id"] for x in live_records(env) if x["agent_id"].startswith("lane-land-")]


def live_records(env):
    d = home(env) / ".claude" / ".file_claims"
    return [json.loads(f.read_text()) for f in d.glob("claim-*")] if d.exists() else []


# ---------------------------------------------------------------------------
# the keys and the call sequence
# ---------------------------------------------------------------------------


def test_the_keys_are_the_repo_keyed_form_for_exactly_the_landing_paths(env, repo):
    two_file_lane(env, repo)
    log = use_wrapper(env)
    r = lane(env, repo, "land", "7")
    assert r.returncode == 0 and r.stdout.startswith("landed "), r.stderr

    cs = calls(log)
    key_calls = [c for c in cs if c["argv"][0] == "claim-key"]
    assert len(key_calls) == 1
    # claim-key is asked about the main tree and the landing paths: exactly what the lane changed, nothing else
    assert key_calls[0]["argv"][1] == str(repo)
    paths = key_calls[0]["argv"][2:]
    assert sorted(paths) == ["lane7.txt", "sub/deep/new.txt"], paths
    assert "a.txt" not in paths and not any(p.startswith(".claude") for p in paths)

    # the keys given to claim-check are claim-key's own output, in the form `<common dir>::<path>`
    common = os.path.realpath(repo / ".git")
    expect = [f"{common}::{p}" for p in paths]
    assert real_fc(env, "claim-key", str(repo), *paths).stdout.split("\n")[:-1] == expect
    checks = [c for c in cs if c["argv"][0] == "claim-check"]
    assert checks and all(c["argv"][2:] == expect for c in checks), checks
    ids = {c["argv"][1] for c in checks}
    assert ids == {fc_id(repo, 7)}, ids
    # taken once, then repeated at the two points where the land renews its own claim (before the tree is touched,
    # and before the ref is moved), then released with the same id
    assert [c["n"] for c in checks] == [1, 2, 3] and all(c["rc"] == 0 for c in checks)
    rel = [c for c in cs if c["argv"][0] == "release"]
    assert [c["argv"][1:] for c in rel] == [[next(iter(ids))]] and cs[-1]["argv"][0] == "release"


def test_the_claim_is_released_after_a_successful_land(env, repo):
    two_file_lane(env, repo)
    r = lane(env, repo, "land", "7")
    assert r.returncode == 0, r.stderr
    assert claims_left(env) == [] and live_records(env) == []


def test_the_claim_is_released_when_the_land_fails_after_it_was_taken(env, repo):
    """An untracked file sits where the lane writes: land_overlap refuses `main-tree-contested`, which is after the
    file claim was taken. The claim must be gone, and the same land succeeds once the file is moved away."""
    two_file_lane(env, repo)
    (repo / "lane7.txt").write_text("somebody else's untracked file\n")
    log = use_wrapper(env)
    before = snapshot(env, repo)
    r = lane(env, repo, "land", "7")
    assert r.returncode == 20 and r.stderr.startswith("main-tree-contested "), r.stderr
    cs = calls(log)
    assert any(c["argv"][0] == "claim-check" and c["rc"] == 0 for c in cs), (
        "the claim was never taken"
    )
    assert cs[-1]["argv"][0] == "release"
    assert claims_left(env) == [] and live_records(env) == []
    assert snapshot(env, repo) == before and not pending_path(env, repo, 7).exists()
    (repo / "lane7.txt").unlink()
    r = lane(env, repo, "land", "7")
    assert r.returncode == 0 and r.stdout.startswith("landed "), r.stderr


# ---------------------------------------------------------------------------
# a contested claim stops the land before it writes anything
# ---------------------------------------------------------------------------


def test_a_contested_path_refuses_land_busy_before_anything_is_written(env, repo):
    two_file_lane(env, repo)
    holder = hold_as_a_hooked_commit(env, repo, "lane7.txt", "unrelated-secret-name.txt")
    before = snapshot(env, repo)

    r = lane(env, repo, "land", "7")

    assert r.returncode == 19 and r.stderr.startswith("land-busy "), (r.returncode, r.stderr)
    assert "file claim contested" in r.stderr and "retry" in r.stderr
    assert "lane7.txt" in r.stderr  # names the contested landing path
    assert "sub/deep/new.txt" not in r.stderr  # ... and only the contested one
    assert (
        holder not in r.stderr and "unrelated-secret-name" not in r.stderr
    )  # never the holder's private data
    assert "Nothing was changed" in r.stderr and r.stdout == ""
    assert snapshot(env, repo) == before
    assert not pending_path(env, repo, 7).exists() and rows(env)[-1]["event"] != "landed"
    # the land's own claims are gone; only the other session's record remains
    recs = live_records(env)
    assert [x["agent_id"] for x in recs] == [holder], recs

    # recovery: the other commit finishes, the same land goes through
    assert real_fc(env, "release", holder).returncode == 0
    r = lane(env, repo, "land", "7")
    assert r.returncode == 0 and r.stdout.startswith("landed "), r.stderr
    assert live_records(env) == []


def test_a_claim_on_a_parent_directory_of_a_landing_path_contests_too(env, repo):
    """The hook's overlap rule is prefix-aware; the refusal names the landing paths under it."""
    two_file_lane(env, repo)
    holder = hold_as_a_hooked_commit(env, repo, "sub")
    r = lane(env, repo, "land", "7")
    assert r.returncode == 19 and "sub/deep/new.txt" in r.stderr and "lane7.txt" not in r.stderr, (
        r.stderr
    )
    real_fc(env, "release", holder)
    assert lane(env, repo, "land", "7").returncode == 0


def test_a_claim_in_another_repo_on_the_same_relative_path_does_not_contest(env, repo):
    """Repo-keyed claims: `lane7.txt` of an unrelated repository is a different file."""
    two_file_lane(env, repo)
    other = env["tmp"] / "other"
    subprocess.run(
        ["git", "init", "-q", str(other)], check=True, capture_output=True, env=env["env"]
    )
    (other / "lane7.txt").write_text("x\n")
    hold_as_a_hooked_commit(env, other, "lane7.txt", agent="other-repo-commit")
    r = lane(env, repo, "land", "7")
    assert r.returncode == 0 and r.stdout.startswith("landed "), r.stderr


# ---------------------------------------------------------------------------
# no claim-key: a readable refusal, never a silent skip
# ---------------------------------------------------------------------------


def one_file_lane(env, repo, n=7):
    return mklane(env, repo, n, "lane7.txt", "seven\n")


_KITS = {
    # the real pre-4.2 kit: usage on stderr, exit 0, empty stdout (a one-path land used to read that as ONE empty key)
    "pre-4.2 kit, exit 0 (the real one)": ("file", _OLD_KIT),
    "pre-4.2 kit, exit 2": ("file", _OLD_KIT_EXIT2),
    "claim-key echoes raw paths": ("file", _RAW_KEYS_KIT),
    "hooks disabled": ("disabled", None),
    "no such file": ("missing", None),
}


@pytest.mark.parametrize("shape", ["one path", "two paths"])
@pytest.mark.parametrize("kit", list(_KITS))
def test_a_file_claims_helper_without_a_working_claim_key_refuses_readably(env, repo, kit, shape):
    """A refusal for one landing path exactly as for two: exit 0 and a line count prove nothing about what claim-key
    printed, so every key is checked (an absolute `<repo>::<its landing path>`) and an empty output is zero keys."""
    (one_file_lane if shape == "one path" else two_file_lane)(env, repo)
    good = env["env"]["LANE_FILE_CLAIMS_PY"]
    kind, text = _KITS[kit]
    if kind == "file":
        old = env["tmp"] / "old_file_claims.py"
        old.write_text(text)
        env["env"]["LANE_FILE_CLAIMS_PY"] = str(old)
    elif kind == "disabled":
        env["env"]["CSA_DISABLE_HOOKS"] = "1"
    else:
        env["env"]["LANE_FILE_CLAIMS_PY"] = str(env["tmp"] / "nowhere" / "file_claims.py")
    h = sha(env, repo, "HEAD")
    before = snapshot(env, repo)

    r = lane(env, repo, "land", "7")

    assert r.returncode == 22 and r.stderr.startswith("land-git-failed "), (r.returncode, r.stderr)
    assert "file claims unavailable" in r.stderr and "Nothing was changed" in r.stderr
    assert r.stdout == "" and sha(env, repo, "HEAD") == h
    assert snapshot(env, repo) == before and not pending_path(env, repo, 7).exists()
    assert claims_left(env) == [] and live_records(env) == []
    if kit.startswith("pre-4.2 kit, exit 0"):
        n = 1 if shape == "one path" else 2
        # the count check, which is the only guard when a many-path land gets an empty output
        assert f"claim-key printed 0 key(s) for {n} landing path(s)" in r.stderr, r.stderr
    if kit == "claim-key echoes raw paths":
        assert "not an absolute" in r.stderr, r.stderr
    if kit == "no such file":
        assert "LANE_FILE_CLAIMS_PY" in r.stderr
    # recovery: with a working helper the same land goes through
    env["env"].pop("CSA_DISABLE_HOOKS", None)
    env["env"]["LANE_FILE_CLAIMS_PY"] = good
    r = lane(env, repo, "land", "7")
    assert r.returncode == 0 and r.stdout.startswith("landed "), r.stderr


@pytest.mark.parametrize(
    "step",
    [{"exit": 3, "out": "boom\n"}, {"exit": 0, "out": ""}, {"exit": 0, "out": "no claim line\n"}],
    ids=["exit 3", "exit 0 silent", "exit 0 without OK claimed"],
)
def test_a_claim_check_that_fails_or_says_nothing_is_not_a_claim(env, repo, step):
    """Only `OK claimed` at exit 0 is a held claim: any other exit is land-git-failed, and so is an exit 0 without the
    line (the helper's internal-error path and CSA_DISABLE_HOOKS both exit 0 silently)."""
    two_file_lane(env, repo)
    log = use_wrapper(env, plan={"1": step})
    before = snapshot(env, repo)
    r = lane(env, repo, "land", "7")
    assert r.returncode == 22 and r.stderr.startswith("land-git-failed "), (r.returncode, r.stderr)
    assert "file claims unavailable" in r.stderr and "Nothing was changed" in r.stderr, r.stderr
    if step["exit"]:
        assert f"claim-check failed (exit {step['exit']}" in r.stderr, r.stderr
    assert snapshot(env, repo) == before and not pending_path(env, repo, 7).exists()
    assert claims_left(env) == [] and live_records(env) == []
    assert [c["n"] for c in calls(log) if c["argv"][0] == "claim-check"] == [1]
    env["env"]["FC_PLAN"] = "{}"
    Path(str(log) + ".n").unlink()
    r = lane(env, repo, "land", "7")
    assert r.returncode == 0 and r.stdout.startswith("landed "), r.stderr


def test_the_claim_is_taken_before_the_pending_file_is_written(env, repo):
    """A contested land refuses BEFORE it writes its pending-land file: the first claim-check sees no file, the renews
    after it see one (the file is written between the claim and the first renew)."""
    two_file_lane(env, repo)
    log = use_wrapper(env, pending=pending_path(env, repo, 7))
    r = lane(env, repo, "land", "7")
    assert r.returncode == 0 and r.stdout.startswith("landed "), r.stderr
    checks = [c for c in calls(log) if c["argv"][0] == "claim-check"]
    assert [c["pending_exists"] for c in checks] == [False, True, True], checks


# ---------------------------------------------------------------------------
# the claim id is repo-keyed; a signal during claim-check still releases
# ---------------------------------------------------------------------------


def test_the_same_lane_number_in_another_repo_keeps_its_claim(env, repo):
    """Each repo numbers its lanes alone, so the id carries the repo. A land of lane 7 in repo A must neither
    overwrite nor release the live claim of a land of lane 7 in repo B, which keeps contesting a hooked commit."""
    one_file_lane(env, repo)
    other = env["tmp"] / "other"
    subprocess.run(
        ["git", "clone", "-q", "-b", BASE, str(repo), str(other)],
        check=True,
        capture_output=True,
        env=env["env"],
    )
    other = other.resolve()
    (other / ".claude" / "oversight").mkdir(parents=True, exist_ok=True)
    (other / ".claude" / "oversight" / "manifest.json").write_text(
        (repo / ".claude" / "oversight" / "manifest.json").read_text()
    )
    install_guard(env, other)  # a clone has no hooks: repo B needs its own land guard before a real land
    mklane(env, other, 7, "lane7b.txt", "seven b\n")
    # B's land: its claim is taken (claim-check #1), then it sits in the helper before its first renew
    benv = {"env": dict(env["env"]), "tmp": env["tmp"]}
    w = env["tmp"] / "fcwrap_b.py"
    w.write_text(_WRAPPER)
    blog = env["tmp"] / "fc_b.log"
    benv["env"].update(
        LANE_FILE_CLAIMS_PY=str(w),
        FC_REAL=FILE_CLAIMS_PY,
        FC_LOG=str(blog),
        FC_PLAN=json.dumps({"2": {"sleep": 12}}),
    )
    pb = subprocess.Popen(
        ["bash", LANE_SH, "land", "7"],
        cwd=str(other),
        env=benv["env"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        for _ in range(400):
            if [c for c in calls(blog) if c["argv"][0] == "claim-check"]:
                break
            time.sleep(0.05)
        else:
            raise AssertionError("repo B's land never took its claim")
        bkeys = real_fc(env, "claim-key", str(other), "lane7b.txt").stdout.split("\n")[:-1]
        assert real_fc(env, "claim-check", "hooked-B", *bkeys).returncode == 1, (
            "B's claim is not held"
        )
        r = lane(env, repo, "land", "7")  # repo A, its own lane 7, while B's land is in flight
        assert r.returncode == 0 and r.stdout.startswith("landed "), r.stderr
        recs = fc_records(env)
        assert recs == [fc_id(other, 7)], (
            "B's record must survive A's land, A's must be gone",
            recs,
        )
        assert real_fc(env, "claim-check", "hooked-B", *bkeys).returncode == 1, (
            "B's live land lost its file claim to A's land"
        )
    finally:
        out, err = pb.communicate(timeout=120)
    assert pb.returncode == 0 and out.startswith("landed "), err
    assert live_records(env) == []


def test_a_term_while_claim_check_runs_still_releases_the_claim(env, repo):
    """TERM reaches the shell while the helper is inside claim-check (bash runs the trap after the child returns, by
    which time the record is written). The id must already be recorded then, or the record is left behind and blocks
    other sessions' commits on the landing paths until its TTL."""
    two_file_lane(env, repo)
    use_wrapper(env, plan={"1": {"sleep_after": 4}})
    mark = Path(env["env"]["FC_MARK"])
    p = subprocess.Popen(
        ["bash", LANE_SH, "land", "7"],
        cwd=str(repo),
        env=env["env"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    for _ in range(600):
        if mark.exists():
            break
        time.sleep(0.05)
    assert mark.exists(), "the land never reached claim-check"
    assert fc_records(env) == [fc_id(repo, 7)]
    os.kill(p.pid, signal.SIGTERM)  # the shell only (a supervisor's TERM), not its process group
    _out, err = p.communicate(timeout=60)
    assert p.returncode == 143, (p.returncode, err)
    assert fc_records(env) == [], "TERM left the file claim behind"
    assert not pending_path(env, repo, 7).exists()


# ---------------------------------------------------------------------------
# a long land re-claims; a contested re-claim is the claim-lost case
# ---------------------------------------------------------------------------


def test_a_land_that_outlasts_the_ttl_reclaims_with_the_same_id(env, repo):
    """TTL 3 s; the 2nd and 3rd claim-check each come 4 s after the last (a slow land). Without the repeat the real
    claim would have aged out before the ref moved (live_before False); each repeat makes it live again."""
    two_file_lane(env, repo)
    log = use_wrapper(env, plan={"2": {"sleep": 4}, "3": {"sleep": 4}}, ttl=3)
    r = lane(env, repo, "land", "7")
    assert r.returncode == 0 and r.stdout.startswith("landed "), r.stderr
    checks = [c for c in calls(log) if c["argv"][0] == "claim-check"]
    assert [c["n"] for c in checks] == [1, 2, 3] and len({c["argv"][1] for c in checks}) == 1
    assert [c["live_before"] for c in checks] == [False, False, False]
    assert all(c["live_after"] and c["rc"] == 0 for c in checks), checks
    assert live_records(env) == []


def test_a_contested_reclaim_before_the_tree_is_touched_refuses_and_changes_nothing(env, repo):
    """The pending file exists (written just before the renew) but the main tree is untouched: the refusal removes
    the pending file, says why, leaves the repository as it was and the same land succeeds afterwards."""
    two_file_lane(env, repo)
    log = use_wrapper(env, plan={"2": {"sleep": 4, "steal": True}}, ttl=3)
    before = snapshot(env, repo)
    r = lane(env, repo, "land", "7")
    assert r.returncode == 19 and r.stderr.startswith("land-busy "), (r.returncode, r.stderr)
    assert "file claim lapsed" in r.stderr and "before the main tree was touched" in r.stderr, (
        r.stderr
    )
    c2 = [c for c in calls(log) if c["argv"][0] == "claim-check" and c["n"] == 2][0]
    assert c2["stolen"] is True and c2["rc"] == 1
    assert snapshot(env, repo) == before and not pending_path(env, repo, 7).exists()
    assert [x["agent_id"] for x in live_records(env)] == ["other-session"]
    real_fc(env, "release", "other-session")
    env["env"]["FC_PLAN"] = "{}"
    Path(str(log) + ".n").unlink()
    r = lane(env, repo, "land", "7")
    assert r.returncode == 0 and r.stdout.startswith("landed "), r.stderr


def test_a_contested_reclaim_after_the_tree_was_written_follows_the_claim_lost_rule(env, repo):
    """Third claim-check = before the ref is moved, after `read-tree`. Same rule as a lost mutex claim: the ref is
    NOT moved, the tree is put back (the ref still reads H), no landed row, and the same land succeeds afterwards.
    The put-back is proven (the ref, HEAD and every landing path read as H), so the pending file is DELETED; it is
    kept only when the restore is refused or the state read afterwards is not H."""
    two_file_lane(env, repo)
    log = use_wrapper(env, plan={"3": {"sleep": 4, "steal": True}}, ttl=3)
    h = sha(env, repo, "HEAD")
    before = snapshot(env, repo)
    r = lane(env, repo, "land", "7")
    assert r.returncode == 21 and r.stderr.startswith("land-ref-failed "), (r.returncode, r.stderr)
    assert "file claim lapsed" in r.stderr, r.stderr
    assert sha(env, repo, f"refs/heads/{BASE}") == h and sha(env, repo, "HEAD") == h
    assert [x for x in rows(env) if x.get("event") == "landed"] == []
    assert snapshot(env, repo) == before, "the tree was not put back"
    assert not pending_path(env, repo, 7).exists()
    assert [x["agent_id"] for x in live_records(env)] == ["other-session"]
    real_fc(env, "release", "other-session")
    env["env"]["FC_PLAN"] = "{}"
    Path(str(log) + ".n").unlink()
    r = lane(env, repo, "land", "7")
    assert r.returncode == 0 and r.stdout.startswith("landed "), r.stderr


@pytest.mark.parametrize(
    "step",
    [{"exit": 2, "out": "boom\n"}, {"exit": 0, "out": ""}],
    ids=["helper exit 2", "exit 0 without OK claimed"],
)
@pytest.mark.parametrize("renew_no", [2, 3], ids=["before the tree", "before the ref"])
def test_a_renew_whose_helper_fails_is_treated_as_a_lapsed_claim(env, repo, renew_no, step):
    """The renew has three outcomes, not two: held, contested (exit 1), and the helper failing. A failing helper is
    not a held claim: before the read-tree it is land-busy (nothing changed), after it the claim-lost rule."""
    two_file_lane(env, repo)
    log = use_wrapper(env, plan={str(renew_no): step})
    h = sha(env, repo, "HEAD")
    before = snapshot(env, repo)
    r = lane(env, repo, "land", "7")
    assert "could not be renewed" in r.stderr, (r.returncode, r.stderr)
    if renew_no == 2:
        assert r.returncode == 19 and r.stderr.startswith("land-busy "), r.stderr
        assert "before the main tree was touched" in r.stderr, r.stderr
    else:
        assert r.returncode == 21 and r.stderr.startswith("land-ref-failed "), r.stderr
    assert sha(env, repo, f"refs/heads/{BASE}") == h and sha(env, repo, "HEAD") == h
    assert [x for x in rows(env) if x.get("event") == "landed"] == []
    assert snapshot(env, repo) == before and not pending_path(env, repo, 7).exists()
    assert claims_left(env) == [] and live_records(env) == []
    env["env"]["FC_PLAN"] = "{}"
    Path(str(log) + ".n").unlink()
    r = lane(env, repo, "land", "7")
    assert r.returncode == 0 and r.stdout.startswith("landed "), r.stderr


# ---------------------------------------------------------------------------
# land-recover takes the same claim
# ---------------------------------------------------------------------------


def test_land_recover_also_takes_the_file_claim_and_keeps_the_pending_file_when_contested(
    env, repo
):
    two_file_lane(env, repo)
    crash_state(env, repo, 7, "tree")
    holder = hold_as_a_hooked_commit(env, repo, "lane7.txt")
    pf = pending_path(env, repo, 7)
    assert pf.exists()
    r = lane(env, repo, "land-recover", "7")
    assert r.returncode == 19 and r.stderr.startswith("land-busy "), (r.returncode, r.stderr)
    assert "file claim contested" in r.stderr and "lane7.txt" in r.stderr and holder not in r.stderr
    assert pf.exists(), "a recovery that could not claim must keep the pending file"
    assert [x["agent_id"] for x in live_records(env)] == [holder]
    real_fc(env, "release", holder)
    r = lane(env, repo, "land-recover", "7")
    assert r.returncode == 0, r.stderr
    assert live_records(env) == []
    assert LANE_SH


def test_a_killed_lands_leftover_claim_does_not_contest_the_next_land_of_that_lane(env, repo):
    """A land killed outright leaves its claim record (no trap runs). The claim id is per lane and repo, so the next land or
    land-recover of that lane re-claims the same record instead of being refused by its own predecessor."""
    two_file_lane(env, repo)
    keys = real_fc(env, "claim-key", str(repo), "lane7.txt", "sub/deep/new.txt").stdout.split("\n")[
        :-1
    ]
    assert real_fc(env, "claim-check", fc_id(repo, 7), *keys).returncode == 0
    assert [x["agent_id"] for x in live_records(env)] == [fc_id(repo, 7)]
    r = lane(env, repo, "land", "7")
    assert r.returncode == 0 and r.stdout.startswith("landed "), r.stderr
    assert live_records(env) == []
