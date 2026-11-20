# ruff: noqa: F811  (the fixtures env and repo are imported from test_lane_sh_land and re-bound as test parameters)
"""lane.sh and the land guard (OtherApp #nnnn Phase 4.3, Phase 1 round 7): the lane.sh side of the reference-transaction
guard, run end to end against the real `lane.sh`, a real git, and the shipped installer / token library / audit.

What these tests pin (design work/p4/DESIGN_4_3_REFTX.md section 3 and work/p4/scratch/p1_delta_4_3.md):

  * a land needs the guard: the hook missing, a foreign hook without the marker, a stale shim, or an unusable
    core.hooksPath (GH #nnnn) is `land-guard-missing` (exit 30) for BOTH `land` and `land-recover`, before the land
    takes any claim or changes anything; `lane.sh land-guard install` then makes the same land succeed;
  * the land token is written once, kept across every retry of the ref update, and gone on every way out;
  * a land succeeds whatever TZ the agent has, and prints no nonce even when traced (bash -x, SHELLOPTS=xtrace);
  * the hook's own words about a move it could not log are relayed (GH #nnnn);
  * the `land-guard` and `audit-base` doors pass the installer's / audit's output and exit code through.

The fixtures are test_lane_sh_land's: a local_merge repo whose manifest is committed and whose guard is installed.
"""

from __future__ import annotations

import json
import re
import stat
import subprocess
from pathlib import Path

import pytest
from test_lane_sh_land import (  # noqa: F401  (pytest fixtures)
    BASE,
    LANE_SH,
    REFTX_DIR,
    claims_left,
    crash_state,
    env,
    git,
    guard_cmd,
    lane,
    mklane,
    pending_path,
    repo,
    rows,
    sha,
    snapshot,
)

KNOWN_NONCE = "00112233445566778899aabbccddeeff"
SHIM_MARK = "# product-lane-reftx v"


def hook_file(repo):
    return repo / ".git" / "hooks" / "reference-transaction"


def token_file(repo):
    return repo / ".git" / "lane-land-token"


def log_rows(repo):
    p = repo / ".git" / "lane-base-moves.log"
    return [json.loads(x) for x in p.read_text().splitlines() if x.strip()] if p.exists() else []


def first_word(text):
    return text.split()[0] if text.split() else ""


def install_fake(env, name, body):
    p = env["tmp"] / "bin" / name
    p.write_text("#!/bin/sh\n" + body)
    p.chmod(0o755)
    return p


# ---------------------------------------------------------------------------
# land-guard-missing (exit 30): land and land-recover, each paired with its recovery
# ---------------------------------------------------------------------------


def break_deleted(repo):
    hook_file(repo).unlink()


def break_no_marker(repo):
    # a foreign hook of someone else's: no marker line at all
    hook_file(repo).write_text("#!/bin/sh\nexit 0\n")
    hook_file(repo).chmod(0o755)


def break_stale(repo):
    text = hook_file(repo).read_text()
    new = re.sub(r"GUARD_SHA256='[0-9a-f]{64}'", "GUARD_SHA256='" + "0" * 64 + "'", text)
    assert new != text
    hook_file(repo).write_text(new)


@pytest.mark.parametrize(
    "breaker", [break_deleted, break_no_marker, break_stale], ids=["hook-deleted", "no-marker", "stale-shim"]
)
@pytest.mark.parametrize("sub", ["land", "land-recover"])
def test_a_missing_or_stale_guard_refuses_30_before_anything_is_taken_then_install_lets_it_land(
    env, repo, breaker, sub
):
    mklane(env, repo, 7, "lane7.txt", "seven\n")
    breaker(repo)
    before = snapshot(env, repo)

    r = lane(env, repo, sub, "7")

    assert r.returncode == 30, (sub, r.stdout, r.stderr)
    assert first_word(r.stderr) == "land-guard-missing", r.stderr
    assert "lane.sh land-guard install" in r.stderr and "Nothing was changed" in r.stderr
    assert r.stdout == ""
    assert snapshot(env, repo) == before
    assert claims_left(env) == [] and not pending_path(env, repo, 7).exists()
    assert not token_file(repo).exists()

    # recovery: the operator installs the guard (through the lane.sh door); the same land goes through
    i = lane(env, repo, "land-guard", "install")
    assert i.returncode == 0, (i.stdout, i.stderr)
    r = lane(env, repo, "land", "7")
    assert r.returncode == 0 and r.stdout.startswith("landed "), r.stderr
    assert (repo / "lane7.txt").read_text() == "seven\n"


@pytest.mark.parametrize("setting", ["relative", "empty", "in-worktree"])
def test_an_unusable_core_hooks_path_is_land_guard_missing_with_the_reason(env, repo, setting):
    """GH #nnnn: a relative, empty or in-worktree core.hooksPath means git does not run (or an agent can rewrite) the
    installed hook; `status` says so and the land refuses 30 naming core.hooksPath."""
    mklane(env, repo, 7, "lane7.txt", "seven\n")
    value = {"relative": "hooks-rel", "empty": "", "in-worktree": str(repo / ".githooks-in-tree")}[setting]
    if setting == "in-worktree":
        (repo / ".githooks-in-tree").mkdir()
    git(env, repo, "config", "core.hooksPath", value, check=True)
    before = snapshot(env, repo)

    r = lane(env, repo, "land", "7")

    assert r.returncode == 30 and first_word(r.stderr) == "land-guard-missing", (r.stdout, r.stderr)
    assert "core.hooksPath" in r.stderr, r.stderr
    assert snapshot(env, repo) == before and claims_left(env) == []
    git(env, repo, "config", "--unset-all", "core.hooksPath", check=True)
    r = lane(env, repo, "land", "7")
    assert r.returncode == 0 and r.stdout.startswith("landed "), r.stderr


# ---------------------------------------------------------------------------
# the token: written once, the same bytes on every retry, gone on every way out
# ---------------------------------------------------------------------------

_SLEEP = """\
d="$SLEEP_DIR"
n=$(cat "$d/n" 2>/dev/null || echo 0); n=$((n+1)); echo "$n" > "$d/n"
[ -f "$TOKEN" ] && cp "$TOKEN" "$d/token.$n"
case "$SLEEP_MODE" in
  release-on-2) [ "$n" -ge 2 ] && rm -f "$LOCK" ;;
  foreign-commit)
    rm -f "$LOCK"
    echo changed > "$REPO/other.txt"
    git -C "$REPO" commit -q -m foreign -- other.txt ;;
  lose-claim) find "$CLAIMS" -type f ! -name admission.lock -exec rm -f {} + ;;
  move-head) git -C "$REPO" symbolic-ref HEAD refs/heads/elsewhere ;;
esac
exit 0
"""


def sleep_rig(env, repo, mode):
    """A fake `sleep` that records the token as it is between ref-update attempts and then does `mode`; the base ref
    lock is held, so the first attempt of every land here fails with the ref still at H."""
    d = env["tmp"] / "sleepdir"
    d.mkdir()
    lock = repo / ".git" / "refs" / "heads" / "work" / "2026-07-13.lock"
    lock.write_text("")
    env["env"].update(
        SLEEP_DIR=str(d),
        SLEEP_MODE=mode,
        TOKEN=str(token_file(repo)),
        LOCK=str(lock),
        REPO=str(repo),
        CLAIMS=env["env"]["LANE_CLAIMS_DIR"],
        LANE_LAND_REF_DELAYS="0 0",
    )
    install_fake(env, "sleep", _SLEEP)
    return d, lock


def test_the_same_token_authorises_every_retry_and_is_gone_after_the_land(env, repo):
    mklane(env, repo, 7, "lane7.txt", "seven\n")
    d, lock = sleep_rig(env, repo, "release-on-2")
    h = sha(env, repo, "HEAD")

    r = lane(env, repo, "land", "7")

    assert r.returncode == 0 and r.stdout.startswith("landed "), (r.stdout, r.stderr)
    c = r.stdout.split()[1]
    # two sleeps = three attempts; the token was there at both, byte for byte the same file
    t1, t2 = d / "token.1", d / "token.2"
    assert t1.exists() and t2.exists() and t1.read_bytes() == t2.read_bytes()
    tok = json.loads(t1.read_text())
    assert re.fullmatch(r"[0-9a-f]{64}", tok["nonce_sha256"])
    assert (tok["issue"], tok["base"], tok["old"], tok["new"]) == ("7", f"refs/heads/{BASE}", h, c)
    assert tok["pid_start"] and tok["host"] and tok["expires"] > 0
    assert stat.S_IMODE(t1.stat().st_mode) == 0o600
    # the nonce itself is not in the token, and the token is gone once the land is over
    assert "nonce" not in {k for k in tok if k != "nonce_sha256"}
    assert not token_file(repo).exists() and not list((repo / ".git").glob("lane-land-token.tmp.*"))
    assert [x for x in log_rows(repo) if x.get("kind") == "move"][-1]["new"] == c


@pytest.mark.parametrize(
    "mode,delays,expect_code,expect_text",
    [
        ("exhausted", "0 0", 21, "land-ref-failed"),
        ("foreign-commit", "0 0", 21, "moved from"),
        ("lose-claim", "0 0", None, None),
        ("move-head", "0 0", None, None),
    ],
    ids=["delays-exhausted", "cur-not-H", "claim-lost", "head-moved"],
)
def test_the_token_is_gone_on_every_way_out_of_the_retry_loop(
    env, repo, mode, delays, expect_code, expect_text
):
    mklane(env, repo, 7, "lane7.txt", "seven\n")
    d, lock = sleep_rig(env, repo, mode)
    env["env"]["LANE_LAND_REF_DELAYS"] = delays

    r = lane(env, repo, "land", "7")

    assert r.returncode != 0 and r.stdout == "", (r.stdout, r.stderr)
    if expect_code:
        assert r.returncode == expect_code and expect_text in r.stderr, r.stderr
    # the token existed while the loop ran (it was copied at the first sleep) ...
    assert (d / "token.1").exists(), "the land never wrote its token before the first attempt"
    # ... and no way out of the loop leaves it behind
    assert not token_file(repo).exists() and not list((repo / ".git").glob("lane-land-token.tmp.*"))
    if lock.exists():
        lock.unlink()


# ---------------------------------------------------------------------------
# TZ: pid_start is computed the same way on both sides, whatever the agent's TZ
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("tz", ["America/New_York", "UTC", None], ids=["new-york", "utc", "tz-unset"])
def test_a_land_goes_through_the_guard_whatever_the_agents_tz(env, repo, tz):
    mklane(env, repo, 7, "lane7.txt", "seven\n")
    if tz is None:
        env["env"].pop("TZ", None)
    else:
        env["env"]["TZ"] = tz

    r = lane(env, repo, "land", "7")

    assert r.returncode == 0 and r.stdout.startswith("landed "), (r.stdout, r.stderr)
    c = r.stdout.split()[1]
    moves = [x for x in log_rows(repo) if x.get("kind") == "move"]
    assert moves and moves[-1]["new"] == c and moves[-1].get("rule") == "land", moves[-1:]


# ---------------------------------------------------------------------------
# the nonce never reaches an output, traced or not
# ---------------------------------------------------------------------------


def traced_runs(env, repo, how):
    if how == "bash-x":
        return subprocess.run(
            ["bash", "-x", LANE_SH, "land", "7"], cwd=str(repo), env=env["env"], capture_output=True, text=True
        )
    env["env"]["SHELLOPTS"] = "xtrace"
    return lane(env, repo, "land", "7")


@pytest.mark.parametrize("how", ["bash-x", "shellopts-xtrace"])
def test_a_traced_land_succeeds_and_prints_no_nonce(env, repo, how):
    """The nonce is made by a fake `od` (a known value), so the trace can be searched for it. The trace is really on
    (there are `+ ` lines), the land succeeds, and the nonce appears nowhere on stdout or stderr."""
    install_fake(env, "od", f'echo " {" ".join(KNOWN_NONCE[i:i+2] for i in range(0, 32, 2))}"\n')
    mklane(env, repo, 7, "lane7.txt", "seven\n")

    r = traced_runs(env, repo, how)

    assert r.returncode == 0 and r.stdout.startswith("landed "), (r.stdout, r.stderr[-2000:])
    assert re.search(r"^\++ ", r.stderr, re.M), "xtrace was not on: this proves nothing"
    assert "reftx_token_write" in r.stderr, "the traced run never reached the token library"
    for stream in (r.stdout, r.stderr):
        assert KNOWN_NONCE not in stream
        assert not re.findall(r"LANE_LAND_NONCE=[0-9a-f]{8,}", stream)
    # the library never exports the nonce: it was a plain variable, so the land's own env never carried it
    assert "export LANE_LAND_NONCE" not in r.stderr and "declare -x LANE_LAND_NONCE" not in r.stderr


@pytest.mark.parametrize("how", ["bash-x", "shellopts-xtrace"])
def test_a_traced_land_that_fails_to_move_the_ref_prints_no_nonce_either(env, repo, how):
    install_fake(env, "od", f'echo " {" ".join(KNOWN_NONCE[i:i+2] for i in range(0, 32, 2))}"\n')
    mklane(env, repo, 7, "lane7.txt", "seven\n")
    lock = repo / ".git" / "refs" / "heads" / "work" / "2026-07-13.lock"
    lock.write_text("")
    try:
        r = traced_runs(env, repo, how)
    finally:
        lock.unlink()
    assert r.returncode == 21, (r.stdout, r.stderr[-2000:])
    for stream in (r.stdout, r.stderr):
        assert KNOWN_NONCE not in stream
        assert not re.findall(r"LANE_LAND_NONCE=[0-9a-f]{8,}", stream)


# ---------------------------------------------------------------------------
# GH #nnnn: what the hook says about a move it could not log
# ---------------------------------------------------------------------------


def test_a_move_the_guard_could_not_log_is_relayed_as_a_warning_and_the_land_still_completes(env, repo):
    """A foreign reference-transaction hook (it runs after the guard allowed the move) that rewrites the guard file
    makes the `committed` pass say `land-guard: BASE MOVE NOT LOGGED (...)`: the base DID move. The land is real,
    its ledger row is written, and the warning reaches the operator."""
    mklane(env, repo, 7, "lane7.txt", "seven\n")
    foreign = Path(str(hook_file(repo)) + ".foreign")
    foreign.write_text(
        '#!/bin/sh\nif [ "$1" = prepared ]; then echo "# tampered" >> "'
        + str(repo / ".git" / "hooks" / "lane_reftx_guard.py")
        + '"; fi\ncat > /dev/null\n'
    )
    foreign.chmod(0o755)

    r = lane(env, repo, "land", "7")

    assert r.returncode == 0 and r.stdout.startswith("landed "), (r.stdout, r.stderr)
    c = r.stdout.split()[1]
    assert sha(env, repo, "HEAD") == c
    assert "BASE MOVE NOT LOGGED" in r.stderr and r.stderr.count("lane: land-guard:") == 1, r.stderr
    assert len([x for x in rows(env) if x["event"] == "landed" and x["merge_sha"] == c]) == 1


def test_a_typed_update_ref_on_the_base_is_refused_by_the_guard(env, repo):
    """The backstop under the door: with no land in progress, moving the base by hand is refused with the guard's own
    message (it needs no lane.sh at all)."""
    wt = mklane(env, repo, 7, "lane7.txt", "seven\n")
    tip, h = sha(env, wt, "HEAD"), sha(env, repo, "HEAD")
    r = git(env, repo, "update-ref", f"refs/heads/{BASE}", tip, h)
    assert r.returncode != 0 and "land-guard:" in r.stderr, (r.stdout, r.stderr)
    assert sha(env, repo, "HEAD") == h


# ---------------------------------------------------------------------------
# the doors: land-guard and audit-base
# ---------------------------------------------------------------------------


def test_land_guard_status_install_uninstall_clear_refused_pass_the_installers_output_and_exit_code(env, repo):
    r = lane(env, repo, "land-guard", "status")
    assert r.returncode == 0 and r.stdout.splitlines()[0].startswith("land guard: ok "), (r.stdout, r.stderr)
    assert "refused trees recorded" not in r.stdout
    r = lane(env, repo, "land-guard", "clear-refused")
    assert r.returncode == 0 and "nothing to clear" in r.stdout, (r.stdout, r.stderr)
    r = lane(env, repo, "land-guard", "uninstall")
    assert r.returncode == 0 and "uninstalled" in r.stdout, (r.stdout, r.stderr)
    r = lane(env, repo, "land-guard", "status")
    assert r.returncode == 1 and r.stdout.splitlines()[0].startswith("land guard: missing"), r.stdout
    r = lane(env, repo, "land-guard", "install")
    assert r.returncode == 0 and "installed" in r.stdout, (r.stdout, r.stderr)
    assert lane(env, repo, "land-guard", "status").returncode == 0


@pytest.mark.parametrize("args", [(), ("frobnicate",), ("--rebaseline",)])
def test_land_guard_with_an_unknown_word_is_bad_args_and_runs_nothing(env, repo, args):
    before = hook_file(repo).read_bytes()
    r = lane(env, repo, "land-guard", *args)
    assert r.returncode == 1 and "REFUSED (bad-args)" in r.stderr, (r.stdout, r.stderr)
    assert r.stdout == "" and hook_file(repo).read_bytes() == before


def test_audit_base_is_clean_after_a_land_flags_an_unobserved_move_and_notes_an_unrecorded_land(env, repo):
    mklane(env, repo, 7, "lane7.txt", "seven\n")
    r = lane(env, repo, "land", "7")
    assert r.returncode == 0, r.stderr
    r = lane(env, repo, "audit-base")
    assert r.returncode == 0 and "UNOBSERVED" not in r.stdout, (r.stdout, r.stderr)

    # the ledger's landed row is lost: the guard's log still has the land, the audit says so (not a finding)
    ledger = env["ledger"]
    kept = [ln for ln in ledger.read_text().splitlines() if '"event":"landed"' not in ln.replace(" ", "")]
    ledger.write_text("\n".join(kept) + "\n")
    r = lane(env, repo, "audit-base")
    assert r.returncode == 0 and "LANDED-UNRECORDED" in r.stdout, (r.stdout, r.stderr)

    # a base move that bypassed the hook: a finding, exit 1
    wt = mklane(env, repo, 8, "lane8.txt", "eight\n")
    tip = sha(env, wt, "HEAD")
    old = sha(env, repo, f"refs/heads/{BASE}")
    git(env, repo, "-c", "core.hooksPath=/dev/null", "update-ref", f"refs/heads/{BASE}", tip, old, check=True)
    r = lane(env, repo, "audit-base")
    assert r.returncode == 1 and "UNOBSERVED BASE MOVE" in r.stdout, (r.stdout, r.stderr)


def test_a_land_on_top_of_an_unobserved_move_warns_with_the_audit_line_and_still_lands(env, repo):
    wt = mklane(env, repo, 8, "lane8.txt", "eight\n")
    tip = sha(env, wt, "HEAD")
    old = sha(env, repo, f"refs/heads/{BASE}")
    git(env, repo, "-c", "core.hooksPath=/dev/null", "update-ref", f"refs/heads/{BASE}", tip, old, check=True)
    # (the main tree still holds the old files for the moved ref; lane 7 touches only its own new file)
    mklane(env, repo, 7, "lane7.txt", "seven\n")

    r = lane(env, repo, "land", "7")

    assert "lane: UNOBSERVED BASE MOVE" in r.stderr, (r.returncode, r.stdout, r.stderr)


def test_a_hook_line_that_carries_a_nonce_is_redacted_in_the_refusal_text(env, repo):
    """A traced hook shell prints its environment words, `LANE_LAND_NONCE=<value>` among them, on the hook's stderr,
    which rides along in the failed update-ref's output. A failure message built from that output blanks the value."""
    mklane(env, repo, 7, "lane7.txt", "seven\n")
    foreign = Path(str(hook_file(repo)) + ".foreign")
    foreign.write_text(
        '#!/bin/sh\ncat > /dev/null\n[ "$1" = prepared ] && { echo "+ set -- LANE_LAND_NONCE=' + KNOWN_NONCE + ' HOME=/h" >&2; exit 1; }\nexit 0\n'
    )
    foreign.chmod(0o755)

    r = lane(env, repo, "land", "7")

    assert r.returncode == 21 and first_word(r.stderr) == "land-ref-failed", (r.stdout, r.stderr)
    assert KNOWN_NONCE not in r.stderr and "LANE_LAND_NONCE=<redacted>" in r.stderr, r.stderr
