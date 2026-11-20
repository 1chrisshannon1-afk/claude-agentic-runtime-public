"""Tests for `lane.sh land` and `lane.sh land-recover` (Phase 1 part B of OtherApp #nnnn).

These assert the INTENDED contract of plan v5 Phase 1 step 6 and the invariants:
  A1  the landed commit C has the lane tip's tree, C^1 == the old HEAD, C^2 == the lane tip
  A2  no other session's staged, dirty or untracked file is altered
  A3  every refusal leaves the repo, the ledger and the claims as they were
  A5  `reap` works after a land
  A6  a refused lane is still a working lane
Every refusal test is paired with a recovery that then succeeds.

Hermetic like `test_lane_sh_local_merge.py`: stub `gh`, throwaway `git init` repos, tmp `LANE_DIR`,
claim store and review ledger; the gate 3b review check is replaced by a stub (`LANE_REVIEW_CHECK_PY`)
that refuses while a flag file exists, because the real check needs a populated review ledger.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import time
from pathlib import Path

import pytest

SCRIPTS_DIR = Path(__file__).resolve().parents[2] / "scripts"
LANE_SH = os.environ.get("LANE_SH", str(SCRIPTS_DIR / "lane.sh"))
CLAIM_PY = str(Path(LANE_SH).resolve().parent / "lane_land_claim.py")
REPO_MANIFEST_PY = str(Path(LANE_SH).resolve().parent / "repo_manifest.py")
# The hook kit's file_claims.py WITH the 4.2 `claim-key` subcommand (lane.sh's own default is the sibling hooks/ copy).
FILE_CLAIMS_PY = os.environ.get("LANE_FILE_CLAIMS_PY") or str(
    Path(LANE_SH).resolve().parent.parent / "hooks" / "file_claims.py"
)
# The land guard's helpers (Phase 4.3): lane_reftx_install.sh, lane_reftx_audit.py, lane_reftx_token.sh. In the shipped shape
# they sit next to lane.sh; a sandbox run points LANE_REFTX_DIR at the build (lane.sh reads the same variable).
REFTX_DIR = Path(os.environ.get("LANE_REFTX_DIR") or Path(LANE_SH).resolve().parent)
BASE = "work/2026-07-13"

_GH = """#!/bin/bash
echo "$@" >> "$GH_LOG"
if [ "$1" = "issue" ] && [ "$2" = "view" ]; then
  case " $* " in *" --json title "*|*"-q .title"*) echo "Fix the thing"; exit 0 ;; esac
  echo '{"number":'"$3"',"state":"OPEN"}'; exit 0
fi
exit 0
"""

_REVIEW_STUB = """import os, sys
if os.path.exists(os.environ["REVIEW_FLAG"]):
    print("unreviewed-commit deadbeefdeadbeef")
    sys.exit(3)
sys.exit(0)
"""


@pytest.fixture
def env(tmp_path):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    gh = bindir / "gh"
    gh.write_text(_GH)
    gh.chmod(0o755)
    stub = tmp_path / "review_stub.py"
    stub.write_text(_REVIEW_STUB)
    (tmp_path / "claude").mkdir()
    # a private HOME: file_claims.py keeps its ledger under $HOME/.claude/.file_claims, which is also the claim store
    # the land's own mutex claim uses (LANE_CLAIMS_DIR), as in a real install
    (tmp_path / "home" / ".claude" / ".file_claims").mkdir(parents=True)
    e = dict(os.environ)
    e.pop("LANE_BOARD_ITEM_LIMIT", None)
    e.update(
        PATH=f"{bindir}:{e['PATH']}",
        GH_LOG=str(tmp_path / "gh.log"),
        LANE_DIR=str(tmp_path / "lanes"),
        CLAUDE_DIR=str(tmp_path / "claude"),
        REPO_MANIFEST_PY=REPO_MANIFEST_PY,
        CLAUDE_PID=str(os.getpid()),
        HOME=str(tmp_path / "home"),
        LANE_FILE_CLAIMS_PY=FILE_CLAIMS_PY,
        LANE_CLAIMS_DIR=str(tmp_path / "home" / ".claude" / ".file_claims"),
        LANE_REVIEW_CHECK_PY=str(stub),
        REVIEW_FLAG=str(tmp_path / "review_fail"),
        LANE_LAND_REF_DELAYS="",
        GIT_AUTHOR_NAME="t",
        GIT_COMMITTER_NAME="t",
        GIT_AUTHOR_EMAIL="t@example.invalid",
        GIT_COMMITTER_EMAIL="t@example.invalid",
    )
    e.pop("LANE_REVIEW_LEDGER", None)
    return {"env": e, "tmp": tmp_path, "ledger": tmp_path / "lanes" / "lanes.jsonl"}


def guard_cmd(env, repo, *args):
    """`lane.sh land-guard <args>`'s installer, run directly (the tests that exercise the lane.sh door use lane())."""
    return subprocess.run(
        ["sh", str(REFTX_DIR / "lane_reftx_install.sh"), "--repo", str(repo), *args],
        capture_output=True,
        text=True,
        env=env["env"],
    )


def install_guard(env, repo):
    """The operator's step before any real land: the manifest is COMMITTED (the installer reads the committed one) and the
    reference-transaction guard is installed into this repo only."""
    tracked = subprocess.run(
        ["git", "-C", str(repo), "ls-files", "--error-unmatch", ".claude/oversight/manifest.json"],
        capture_output=True,
        text=True,
        env=env["env"],
    )
    if tracked.returncode != 0:
        subprocess.run(
            ["git", "-C", str(repo), "add", "-f", "--", ".claude/oversight/manifest.json"],
            check=True,
            capture_output=True,
            env=env["env"],
        )
        subprocess.run(
            ["git", "-C", str(repo), "commit", "-q", "-m", "manifest", "--",
             ".claude/oversight/manifest.json"],
            check=True,
            capture_output=True,
            env=env["env"],
        )
    r = guard_cmd(env, repo, "install")
    assert r.returncode == 0, (r.stdout, r.stderr)


def git(env, cwd, *args, check=False):
    r = subprocess.run(
        ["git", "-C", str(cwd), *args], capture_output=True, text=True, env=env["env"]
    )
    if check:
        assert r.returncode == 0, (args, r.stderr)
    return r


_TOKEN_MOVE = (
    '. "$1"; common=$(git -C "$2" rev-parse --path-format=absolute --git-common-dir) || exit 3; '
    'reftx_token_write "$common" 1 "$3" "$5" "$4" || exit 4; '
    'reftx_update_ref "$3" "$4" "$5" "$2" "$6"; rc=$?; reftx_token_clear "$common"; exit $rc'
)


def guarded_update_ref(env, repo, ref, new, old, msg="crash"):
    """Move `ref` old -> new the way the land does (a land token plus its nonce, through the shipped token library).
    A typed `git update-ref` on the base is refused by the guard; this is how a test plays "the land moved the ref
    and then died"."""
    return subprocess.run(
        ["bash", "-c", _TOKEN_MOVE, "x", str(REFTX_DIR / "lane_reftx_token.sh"), str(repo), ref, new, old, msg],
        capture_output=True,
        text=True,
        env=env["env"],
    )


def sha(env, repo, rev):
    return git(env, repo, "rev-parse", rev, check=True).stdout.strip()


@pytest.fixture
def repo(env):
    p = env["tmp"] / "repo"
    subprocess.run(
        ["git", "init", "-q", "-b", BASE, str(p)], check=True, capture_output=True, env=env["env"]
    )
    p = p.resolve()
    for name, text in (
        ("a.txt", "hello\n"),
        ("shared.txt", "one\n"),
        ("b.txt", "base\n"),
        ("other.txt", "o\n"),
        (".gitignore", "ign.txt\nign_dir\n"),
    ):
        (p / name).write_text(text)
    manifest = {
        "schema_version": 1,
        "github": {"repo": "acme/testrepo"},
        "lane": {
            "land_mode": "local_merge",
            "base_ref": BASE,
            "branch_prefix": "issue",
            "pick_source": {"kind": "open_issue"},
            "max_open": 8,
            "max_abandoned": 3,
        },
    }
    (p / ".claude" / "oversight").mkdir(parents=True)
    (p / ".claude" / "oversight" / "manifest.json").write_text(json.dumps(manifest))
    git(env, p, "add", "a.txt", "shared.txt", "b.txt", "other.txt", ".gitignore", check=True)
    git(
        env,
        p,
        "commit",
        "-q",
        "-m",
        "init",
        "--",
        "a.txt",
        "shared.txt",
        "b.txt",
        "other.txt",
        ".gitignore",
        check=True,
    )
    install_guard(env, p)
    return p


def lane(env, repo, *args):
    return subprocess.run(
        ["bash", LANE_SH, *args], cwd=str(repo), env=env["env"], capture_output=True, text=True
    )


def mklane(env, repo, n, name, text):
    r = lane(env, repo, "open", str(n))
    assert r.returncode == 0, r.stderr
    wt = sorted((repo / ".claude" / "worktrees").glob(f"issue-{n}-*"))[0]
    (wt / name).parent.mkdir(parents=True, exist_ok=True)
    (wt / name).write_text(text)
    git(env, wt, "add", "-f", "--", name, check=True)
    git(env, wt, "commit", "-q", "-m", f"lane {n} work", "--", name, check=True)
    return wt


def rows(env):
    p = env["ledger"]
    return [json.loads(x) for x in p.read_text().splitlines() if x.strip()] if p.exists() else []


def pending_path(env, repo, n):
    h = hashlib.sha256(str(repo).encode()).hexdigest()[:12]
    return Path(env["env"]["LANE_DIR"]) / "pending" / f"{h}-{n}.json"


def claims_left(env):
    return [
        f.name for f in Path(env["env"]["LANE_CLAIMS_DIR"]).iterdir() if f.name != "admission.lock"
    ]


def snapshot(env, repo):
    """Everything a refusal must leave alone: HEAD, status, both diffs, the ledger."""
    parts = [
        sha(env, repo, "HEAD"),
        git(env, repo, "status", "--porcelain=v1", "-uall").stdout.replace("?? .claude/", ""),
        git(env, repo, "diff").stdout,
        git(env, repo, "diff", "--cached").stdout,
    ]
    parts.append(env["ledger"].read_text() if env["ledger"].exists() else "")
    return "\n".join(parts)


def crash_state(env, repo, n, step):
    """Leave the main tree where a land that died at `step` ('none' | 'tree' | 'ref') would have left it."""
    wt = sorted((repo / ".claude" / "worktrees").glob(f"issue-{n}-*"))[0]
    h, lt = sha(env, repo, "HEAD"), sha(env, wt, "HEAD")
    c = git(
        env,
        repo,
        "commit-tree",
        f"{lt}^{{tree}}",
        "-p",
        h,
        "-p",
        lt,
        "-m",
        f"lane #{n}: crash ({BASE})",
        check=True,
    ).stdout.strip()
    paths = [
        p
        for p in git(env, repo, "diff", "--name-only", "--no-renames", h, lt).stdout.splitlines()
        if p
    ]
    pf = pending_path(env, repo, n)
    pf.parent.mkdir(parents=True, exist_ok=True)
    pf.write_text(
        json.dumps(
            {
                "version": 1,
                "issue": n,
                "repo": str(repo),
                "base": BASE,
                "branch": git(env, wt, "symbolic-ref", "--short", "HEAD").stdout.strip(),
                "worktree": str(wt),
                "h": h,
                "l": lt,
                "c": c,
                "paths": paths,
                "ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                "pid": None,
                "session": None,
            }
        )
    )
    if step in ("tree", "ref"):
        git(env, repo, "read-tree", "-m", "-u", h, c, check=True)
    if step == "ref":
        r = guarded_update_ref(env, repo, f"refs/heads/{BASE}", c, h)
        assert r.returncode == 0, r.stderr
    return h, lt, c


# ---------------------------------------------------------------------------
# the happy path: A1, A2, A5
# ---------------------------------------------------------------------------


def test_land_records_the_lane_and_leaves_foreign_state_alone(env, repo):
    wt = mklane(env, repo, 7, "lane7.txt", "seven\n")
    (wt / "a.txt").write_text("hello\nlane edit\n")
    git(env, wt, "commit", "-q", "-m", "a edit", "--", "a.txt", check=True)
    # another session's state, none of it on a landing path
    (repo / "staged.txt").write_text("staged\n")
    git(env, repo, "add", "staged.txt", check=True)
    (repo / "b.txt").write_text("base\ndirty\n")
    (repo / "untracked.txt").write_text("u\n")
    h, lt = sha(env, repo, "HEAD"), sha(env, wt, "HEAD")

    r = lane(env, repo, "land", "7")
    assert r.returncode == 0, r.stderr
    c = r.stdout.strip().removeprefix("landed ")
    assert r.stdout == f"landed {c}\n" and len(c) == 40
    # A1
    assert sha(env, repo, "HEAD") == c
    assert sha(env, repo, f"{c}^{{tree}}") == sha(env, repo, f"{lt}^{{tree}}")
    assert sha(env, repo, f"{c}^1") == h and sha(env, repo, f"{c}^2") == lt
    assert (repo / "lane7.txt").read_text() == "seven\n" and "lane edit" in (
        repo / "a.txt"
    ).read_text()
    # A2
    assert git(env, repo, "diff", "--cached", "--name-only").stdout.split() == ["staged.txt"]
    assert (repo / "staged.txt").read_text() == "staged\n"
    assert git(env, repo, "diff", "--name-only").stdout.split() == ["b.txt"]
    assert (repo / "b.txt").read_text() == "base\ndirty\n"
    assert (repo / "untracked.txt").read_text() == "u\n"
    # bookkeeping: one compact landed row, no pending file, no claim left
    landed = [x for x in rows(env) if x["event"] == "landed"]
    assert len(landed) == 1 and landed[0]["merge_sha"] == c and landed[0]["lane_tip"] == lt
    assert f'"merge_sha":"{c}"' in env["ledger"].read_text()
    assert not pending_path(env, repo, 7).exists() and claims_left(env) == []
    # status shows it, and A5: reap works with no network
    assert f"landed {c[:7]}" in lane(env, repo, "status").stdout
    r = lane(env, repo, "reap", "7")
    assert r.returncode == 0, r.stderr
    assert not wt.exists()


# ---------------------------------------------------------------------------
# refusals (A3), each paired with its recovery (A6)
# ---------------------------------------------------------------------------


def test_overlap_with_a_foreign_dirty_file_is_refused_then_lands_once_cleared(env, repo):
    mklane(env, repo, 8, "shared.txt", "lane eight\n")
    (repo / "shared.txt").write_text("one\nforeign edit\n")
    before = snapshot(env, repo)
    r = lane(env, repo, "land", "8")
    assert (
        r.returncode == 20
        and r.stderr.startswith("main-tree-contested ")
        and "shared.txt" in r.stderr
    )
    assert snapshot(env, repo) == before
    assert (repo / "shared.txt").read_text() == "one\nforeign edit\n"
    assert not pending_path(env, repo, 8).exists() and claims_left(env) == []
    git(
        env, repo, "checkout", "-q", "--", "shared.txt", check=True
    )  # the owner of the edit moved it away
    assert lane(env, repo, "land", "8").returncode == 0
    assert (repo / "shared.txt").read_text() == "lane eight\n"


def test_overlap_with_a_foreign_staged_file_is_refused(env, repo):
    mklane(env, repo, 8, "shared.txt", "lane eight\n")
    (repo / "shared.txt").write_text("one\nstaged edit\n")
    git(env, repo, "add", "shared.txt", check=True)
    before = snapshot(env, repo)
    r = lane(env, repo, "land", "8")
    assert r.returncode == 20 and "shared.txt" in r.stderr
    assert snapshot(env, repo) == before
    git(env, repo, "reset", "-q", "--", "shared.txt", check=True)
    git(env, repo, "checkout", "-q", "--", "shared.txt", check=True)
    assert lane(env, repo, "land", "8").returncode == 0


def test_an_ignored_file_or_directory_in_the_way_is_refused_never_overwritten(env, repo):
    mklane(env, repo, 12, "ign.txt", "from the lane\n")
    (repo / "ign.txt").write_text("precious ignored\n")
    r = lane(env, repo, "land", "12")
    assert r.returncode == 20 and "ign.txt" in r.stderr
    assert (repo / "ign.txt").read_text() == "precious ignored\n"
    (repo / "ign.txt").unlink()
    assert lane(env, repo, "land", "12").returncode == 0
    assert lane(env, repo, "reap", "12").returncode == 0
    # the lane adds a FILE where main has an ignored DIRECTORY
    mklane(env, repo, 13, "ign_dir", "a file\n")
    (repo / "ign_dir").mkdir()
    (repo / "ign_dir" / "keep.txt").write_text("precious\n")
    r = lane(env, repo, "land", "13")
    assert r.returncode == 20 and "ign_dir" in r.stderr
    assert (repo / "ign_dir" / "keep.txt").read_text() == "precious\n"
    (repo / "ign_dir" / "keep.txt").unlink()
    (repo / "ign_dir").rmdir()
    assert lane(env, repo, "land", "13").returncode == 0


def test_a_merge_in_progress_in_the_main_tree_is_contested(env, repo):
    mklane(env, repo, 22, "lane22.txt", "x\n")
    mh = repo / ".git" / "MERGE_HEAD"
    mh.write_text(sha(env, repo, "HEAD") + "\n")
    before = snapshot(env, repo)
    r = lane(env, repo, "land", "22")
    assert (
        r.returncode == 20
        and r.stderr.startswith("main-tree-contested ")
        and "MERGE_HEAD" in r.stderr
    )
    assert snapshot(env, repo) == before
    mh.unlink()
    assert lane(env, repo, "land", "22").returncode == 0


def test_land_busy_while_another_session_holds_the_commit_mutex(env, repo):
    mklane(env, repo, 9, "lane9.txt", "nine\n")
    paths = env["tmp"] / "holder.paths"
    paths.write_text("lane9.txt\n")
    held = subprocess.run(
        ["python3", CLAIM_PY, "claim", str(repo), "holder:1", str(paths)],
        env=env["env"],
        capture_output=True,
        text=True,
    )
    assert held.returncode == 0, held.stderr
    before = snapshot(env, repo)
    r = lane(env, repo, "land", "9")
    assert r.returncode == 19 and r.stderr.startswith("land-busy ")
    assert snapshot(env, repo) == before and not pending_path(env, repo, 9).exists()
    assert claims_left(env) != []  # the holder's own record is still there
    subprocess.run(
        ["python3", CLAIM_PY, "release", "holder:1"],
        env=env["env"],
        check=True,
        capture_output=True,
    )
    assert lane(env, repo, "land", "9").returncode == 0


def test_index_lock_held_by_another_git_is_land_busy_not_contested(env, repo):
    mklane(env, repo, 21, "lane21.txt", "x\n")
    lock = repo / ".git" / "index.lock"
    lock.write_text("")
    before = snapshot(env, repo)
    r = lane(env, repo, "land", "21")
    assert r.returncode == 19 and r.stderr.startswith("land-busy ")
    assert (
        snapshot(env, repo) == before
        and not pending_path(env, repo, 21).exists()
        and claims_left(env) == []
    )
    lock.unlink()
    assert lane(env, repo, "land", "21").returncode == 0


def test_refusals_in_order_each_with_its_recovery(env, repo):
    wt = mklane(env, repo, 10, "lane10.txt", "ten\n")
    # needs-sync, then sync, then it lands
    (repo / "other.txt").write_text("o\nmore\n")
    git(env, repo, "commit", "-q", "-m", "main moves", "--", "other.txt", check=True)
    r = lane(env, repo, "land", "10")
    assert r.returncode == 12 and r.stderr.startswith("needs-sync ")
    assert lane(env, repo, "sync", "10").returncode == 0
    # dirty-lane
    (wt / "dirty.txt").write_text("x\n")
    r = lane(env, repo, "land", "10")
    assert r.returncode == 11 and r.stderr.startswith("dirty-lane ")
    (wt / "dirty.txt").unlink()
    # base-not-checked-out
    git(env, repo, "checkout", "-q", "-b", "elsewhere", check=True)
    r = lane(env, repo, "land", "10")
    assert r.returncode == 14 and r.stderr.startswith("base-not-checked-out ")
    git(env, repo, "checkout", "-q", BASE, check=True)
    # unreviewed-commit (the review gate)
    Path(env["env"]["REVIEW_FLAG"]).write_text("")
    r = lane(env, repo, "land", "10")
    assert (
        r.returncode == 15 and r.stderr.startswith("unreviewed-commit ") and "deadbeef" in r.stderr
    )
    Path(env["env"]["REVIEW_FLAG"]).unlink()
    # all green now
    r = lane(env, repo, "land", "10")
    assert r.returncode == 0, r.stderr
    # nothing-to-land / no-such-lane
    assert lane(env, repo, "open", "11").returncode == 0
    r = lane(env, repo, "land", "11")
    assert r.returncode == 13 and r.stderr.startswith("nothing-to-land ")
    r = lane(env, repo, "land", "99")
    assert r.returncode == 10 and r.stderr.startswith("no-such-lane ")


def test_the_real_review_check_refuses_a_lane_with_no_review_on_record(env, repo):
    mklane(env, repo, 30, "lane30.txt", "x\n")
    e = dict(env["env"])
    e["LANE_REVIEW_CHECK_PY"] = str(Path(LANE_SH).resolve().parent / "lane_review_check.py")
    e["LANE_REVIEW_LEDGER"] = str(env["tmp"] / "empty_review_ledger")
    r = subprocess.run(
        ["bash", LANE_SH, "land", "30"], cwd=str(repo), env=e, capture_output=True, text=True
    )
    assert r.returncode in (15, 16) and r.stderr.split()[0] in (
        "unreviewed-commit",
        "unreviewed-merge",
    )
    assert not pending_path(env, repo, 30).exists() and claims_left(env) == []


def test_a_live_freeze_refuses_and_a_stale_one_does_not(env, repo):
    mklane(env, repo, 31, "lane31.txt", "x\n")
    freeze = Path(env["env"]["LANE_DIR"]) / "land-freeze"
    freeze.parent.mkdir(parents=True, exist_ok=True)
    holder = subprocess.Popen(["sleep", "120"])
    try:
        # the freeze contract: pid_start is `LC_ALL=C TZ=UTC ps -o lstart= -p <pid>`, trimmed
        start = subprocess.run(
            ["ps", "-o", "lstart=", "-p", str(holder.pid)],
            capture_output=True,
            text=True,
            env=dict(os.environ, LC_ALL="C", TZ="UTC"),
        ).stdout.strip()
        freeze.write_text(f"set_at=now\npid={holder.pid}\npid_start={start}\n")
        r = lane(env, repo, "land", "31")
        assert r.returncode == 17 and r.stderr.startswith("land-frozen ")
        freeze.write_text("garbage without a pid\n")  # unreadable = fail closed
        assert lane(env, repo, "land", "31").returncode == 17
    finally:
        holder.kill()
        holder.wait()
    freeze.write_text(
        f"set_at=then\npid={holder.pid}\npid_start=whatever\n"
    )  # that pid is dead now
    r = lane(env, repo, "land", "31")
    assert r.returncode == 0, r.stderr
    assert "stale land freeze" in r.stderr


def test_a_ref_that_cannot_move_puts_the_tree_back_and_the_land_can_be_retried(env, repo):
    mklane(env, repo, 14, "lane14.txt", "fourteen\n")
    before = snapshot(env, repo)
    lock = repo / ".git" / "refs" / "heads" / "work" / "2026-07-13.lock"
    lock.write_text("")
    r = lane(env, repo, "land", "14")
    lock.unlink()
    assert (
        r.returncode == 21 and r.stderr.startswith("land-ref-failed ") and "as it was" in r.stderr
    )
    assert snapshot(env, repo) == before and not (repo / "lane14.txt").exists()
    assert not pending_path(env, repo, 14).exists() and claims_left(env) == []
    assert not [x for x in rows(env) if x["event"] == "landed"]
    assert lane(env, repo, "land", "14").returncode == 0


# ---------------------------------------------------------------------------
# land-recover
# ---------------------------------------------------------------------------


def test_a_pending_file_blocks_every_land_until_recovered_d_cleared(env, repo):
    mklane(env, repo, 15, "lane15.txt", "x\n")
    crash_state(env, repo, 15, "none")
    mklane(env, repo, 16, "lane16.txt", "y\n")
    for n in (15, 16):
        r = lane(env, repo, "land", str(n))
        assert (
            r.returncode == 18
            and r.stderr.startswith("land-pending-other ")
            and "land-recover 15" in r.stderr
        )
    r = lane(env, repo, "land-recover", "15")
    assert r.returncode == 0 and r.stdout.strip() == "cleared", r.stderr
    assert not pending_path(env, repo, 15).exists() and claims_left(env) == []
    assert lane(env, repo, "land-recover", "15").returncode == 27
    assert lane(env, repo, "land", "16").returncode == 0


def test_recover_b_finishes_a_land_that_died_before_the_ref_moved(env, repo):
    mklane(env, repo, 16, "lane16.txt", "sixteen\n")
    h, lt, c = crash_state(env, repo, 16, "tree")
    r = lane(env, repo, "land-recover", "16")
    assert r.returncode == 0 and r.stdout.strip() == f"landed {c}", r.stderr
    assert (
        sha(env, repo, "HEAD") == c
        and git(env, repo, "status", "--porcelain", "--", "lane16.txt").stdout == ""
    )
    assert len([x for x in rows(env) if x["event"] == "landed" and x["merge_sha"] == c]) == 1
    assert not pending_path(env, repo, 16).exists() and claims_left(env) == []
    assert lane(env, repo, "reap", "16").returncode == 0


def test_recover_a_records_a_land_that_died_after_the_ref_moved_exactly_once(env, repo):
    mklane(env, repo, 17, "lane17.txt", "x\n")
    h, lt, c = crash_state(env, repo, 17, "ref")
    r = lane(env, repo, "land-recover", "17")
    assert r.returncode == 0 and r.stdout.strip() == f"landed {c}", r.stderr
    assert len([x for x in rows(env) if x["event"] == "landed" and x["merge_sha"] == c]) == 1
    assert not pending_path(env, repo, 17).exists()
    assert lane(env, repo, "land-recover", "17").returncode == 27


def test_recover_c1_puts_the_landing_paths_back_when_a_foreign_commit_touched_none_of_them(
    env, repo
):
    mklane(env, repo, 18, "lane18.txt", "x\n")
    crash_state(env, repo, 18, "tree")
    (repo / "other.txt").write_text("o\nelsewhere\n")
    git(env, repo, "commit", "-q", "-m", "foreign", "--", "other.txt", check=True)
    h2 = sha(env, repo, "HEAD")
    r = lane(env, repo, "land-recover", "18")
    assert r.returncode == 0 and r.stdout.strip() == f"restored {h2}", r.stderr
    assert (
        not (repo / "lane18.txt").exists() and git(env, repo, "ls-files", "lane18.txt").stdout == ""
    )
    assert sha(env, repo, "HEAD") == h2 and not pending_path(env, repo, 18).exists()
    # the lane is a working lane again: re-sync and land
    assert lane(env, repo, "sync", "18").returncode == 0
    assert lane(env, repo, "land", "18").returncode == 0


def test_recover_c2_stops_for_a_card_and_resolved_closes_it(env, repo):
    mklane(env, repo, 19, "lane19.txt", "nineteen\n")
    h, lt, c = crash_state(env, repo, 19, "tree")
    # A foreign commit that sweeps up the lane's file. It also changes other.txt: a commit on the base whose tree is
    # exactly the lane's tree is refused by the land guard (rule 4), which is the point of the guard, so this one is
    # a different tree that still touches the landing path.
    (repo / "other.txt").write_text("o\nforeign\n")
    git(
        env,
        repo,
        "commit",
        "-q",
        "-m",
        "foreign sweep of the lane's file",
        "--",
        "lane19.txt",
        "other.txt",
        check=True,
    )
    before = snapshot(env, repo)
    r = lane(env, repo, "land-recover", "19")
    assert r.returncode == 28 and r.stderr.startswith("land-recover-needs-card ")
    for needle in (h, c, lt, "lane19.txt"):
        assert needle in r.stderr
    assert snapshot(env, repo) == before and pending_path(env, repo, 19).exists()
    r = lane(env, repo, "land", "19")
    assert r.returncode in (12, 18)  # needs-sync comes first, then the pending file
    assert lane(env, repo, "sync", "19").returncode == 0
    assert lane(env, repo, "land", "19").returncode == 18
    r = lane(env, repo, "land-recover", "19", "--resolved")
    assert r.returncode == 0 and r.stdout.strip() == "resolved", r.stderr
    assert not pending_path(env, repo, 19).exists()


def test_recover_c2_when_a_landing_file_was_edited_and_resolved_refuses_until_the_index_matches(
    env, repo
):
    mklane(env, repo, 20, "lane20.txt", "twenty\n")
    crash_state(env, repo, 20, "tree")
    (repo / "lane20.txt").write_text("twenty\nedited since\n")
    before = snapshot(env, repo)
    r = lane(env, repo, "land-recover", "20")
    assert r.returncode == 28 and snapshot(env, repo) == before
    r = lane(env, repo, "land-recover", "20", "--resolved")
    assert r.returncode == 29 and r.stderr.startswith("land-recover-unresolved ")
    assert pending_path(env, repo, 20).exists()
    git(env, repo, "rm", "-q", "--cached", "-f", "lane20.txt", check=True)
    (repo / "lane20.txt").unlink()
    r = lane(env, repo, "land-recover", "20", "--resolved")
    assert r.returncode == 0 and r.stdout.strip() == "resolved", r.stderr


def test_recover_with_a_corrupt_pending_file_asks_for_a_card_and_changes_nothing(env, repo):
    mklane(env, repo, 23, "lane23.txt", "x\n")
    pf = pending_path(env, repo, 23)
    pf.parent.mkdir(parents=True, exist_ok=True)
    pf.write_text("{not json")
    before = snapshot(env, repo)
    r = lane(env, repo, "land-recover", "23")
    assert r.returncode == 28 and r.stderr.startswith("land-recover-needs-card ")
    assert snapshot(env, repo) == before and pf.exists() and claims_left(env) == []


def test_land_and_land_recover_refuse_in_pr_mode(env, repo):
    m = repo / ".claude" / "oversight" / "manifest.json"
    d = json.loads(m.read_text())
    d["lane"].update(land_mode="pr", base_ref="origin/main", pr_target="main")
    m.write_text(json.dumps(d))
    for sub in ("land", "land-recover"):
        r = lane(env, repo, sub, "7")
        assert r.returncode == 25 and r.stderr.startswith("wrong-land-mode ")
