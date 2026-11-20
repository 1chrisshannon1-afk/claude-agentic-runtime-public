"""Step 0 pins for the reference-transaction hook (DESIGN_4_3_REFTX.md section 8, "Step 0").

The full probe run (85 probes, real git, saved output) lives in
plans/product-lane-local-land-2026-10-23/work/p4/scratch/4_3_step0/; this file pins the forms the guard's decision rules rest on,
so a git release that changes one fails here, not silently in the guard.  A recorder shim
stands in for the guard: it appends the state, the parent pid, the cwd and stdin of every
call to a file and exits 0.  Real git in a throwaway repo; nothing outside tmp_path.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import List, Tuple

import pytest

from _reftx_rig import BASE, BASE_REF, ZERO, Rig

Call = Tuple[str, str, List[Tuple[str, str, str]]]


@pytest.fixture()
def rig(tmp_path: Path) -> Rig:
    return Rig(tmp_path, install=False)


def recorder(rig: Rig) -> Path:
    rec = rig.tmp / "rec.log"
    rec.write_text("")
    shim = rig.shim
    shim.parent.mkdir(exist_ok=True)
    shim.write_text(f'#!/bin/sh\n{{ echo "STATE $1 PPID $PPID CWD $PWD"; cat; echo END; }} >> "{rec}"\nexit 0\n')
    shim.chmod(0o755)
    return rec


def calls(rec: Path) -> List[Call]:
    out: List[Call] = []
    head: List[str] = []
    lines: List[Tuple[str, str, str]] = []
    for raw in rec.read_text().splitlines():
        if raw.startswith("STATE "):
            head, lines = raw.split(), []
        elif raw == "END":
            out.append((head[1], head[3], lines))
        elif raw.strip():
            old, new, ref = raw.split(" ", 2)
            lines.append((old, new, ref))
    return out


def base_lines(call: Call) -> List[Tuple[str, str, str]]:
    return [ln for ln in call[2] if ln[2] == BASE_REF]


def test_plain_update_ref_sends_zero_old_column(rig: Rig) -> None:
    lane = rig.lane("lane-a")
    rec = recorder(rig)
    new = rig.sha(lane.name)
    rig.git("update-ref", BASE_REF, new)
    seen = calls(rec)
    assert [c[0] for c in seen] == ["prepared", "committed"]
    assert base_lines(seen[0]) == [(ZERO, new, BASE_REF)]


def test_update_ref_with_old_value_sends_the_real_expectation(rig: Rig) -> None:
    lane = rig.lane("lane-a")
    rec = recorder(rig)
    old, new = rig.tip, rig.sha(lane.name)
    rig.git("update-ref", BASE_REF, new, old)
    assert base_lines(calls(rec)[0]) == [(old, new, BASE_REF)]


def test_cas_mismatch_fails_before_any_hook_call(rig: Rig) -> None:
    lane = rig.lane("lane-a")
    rec = recorder(rig)
    proc = rig.git("update-ref", BASE_REF, rig.sha(lane.name), rig.sha(lane.name), check=False)
    assert proc.returncode != 0
    assert calls(rec) == []


def test_update_through_an_alias_arrives_resolved_to_the_base(rig: Rig) -> None:
    lane = rig.lane("lane-a")
    rig.git("symbolic-ref", "refs/heads/lm", BASE_REF)
    rec = recorder(rig)
    rig.git("update-ref", "refs/heads/lm", rig.sha(lane.name))
    assert [ln[2] for ln in calls(rec)[0][2]] == [BASE_REF]


def test_symbolic_ref_retarget_of_the_base_names_the_base_as_refname(rig: Rig) -> None:
    rig.lane("lane-a")
    rec = recorder(rig)
    rig.git("symbolic-ref", BASE_REF, "refs/heads/lane-a")
    assert base_lines(calls(rec)[0]) == [(ZERO, "ref:refs/heads/lane-a", BASE_REF)]


def test_symbolic_ref_delete_of_a_regular_base_is_refused_by_git_with_no_hook_call(rig: Rig) -> None:
    rec = recorder(rig)
    proc = rig.git("symbolic-ref", "--delete", BASE_REF, check=False)
    assert proc.returncode == 128
    assert calls(rec) == []


def test_git_commit_sends_one_base_transaction_with_the_real_old_value(rig: Rig) -> None:
    rec = recorder(rig)
    old = rig.tip
    assert rig.commit("a.txt").returncode == 0
    seen = calls(rec)
    prepared = [c for c in seen if c[0] == "prepared" and base_lines(c)]
    assert len(prepared) == 1
    (line,) = base_lines(prepared[0])
    assert line[0] == old and line[1] == rig.tip
    # the AUTO_MERGE transaction comes from the same process and does not touch the base
    others = [c for c in seen if c[0] == "prepared" and not base_lines(c)]
    assert others and all(c[1] == prepared[0][1] for c in others)


def test_ppid_is_shared_across_states_and_distinct_between_commands(rig: Rig) -> None:
    rec = recorder(rig)
    lane = rig.lane("lane-a")
    rig.git("update-ref", BASE_REF, rig.sha(lane.name))
    rig.git("update-ref", BASE_REF, rig.sha(lane.name) + "", rig.sha(lane.name))
    first = [c for c in calls(rec) if base_lines(c)]
    assert first[0][1] == first[1][1]
    assert first[0][1] != first[2][1]


def test_delete_of_a_loose_only_base_calls_aborted_first(rig: Rig) -> None:
    rig.git("branch", "keep")
    rig.git("checkout", "-q", "--detach", cwd=rig.root)
    rec = recorder(rig)
    rig.git("update-ref", "-d", BASE_REF)
    assert [c[0] for c in calls(rec)] == ["aborted", "prepared", "committed"]


def test_delete_of_a_packed_only_base_with_an_old_value_second_transaction_has_the_cas(rig: Rig) -> None:
    rig.git("branch", "keep")
    rig.git("checkout", "-q", "--detach", cwd=rig.root)
    rig.git("pack-refs", "--all")
    cur = rig.tip
    rec = recorder(rig)
    rig.git("update-ref", "-d", BASE_REF, cur)
    prepared = [base_lines(c)[0] for c in calls(rec) if c[0] == "prepared" and base_lines(c)]
    assert prepared == [(ZERO, ZERO, BASE_REF), (cur, ZERO, BASE_REF)]
    assert not (rig.common / "refs" / "heads" / "work" / "base").exists()


def test_pack_refs_sends_a_packed_write_then_a_loose_delete_with_the_loose_file_present(rig: Rig) -> None:
    rec = recorder(rig)
    cur = rig.tip
    rig.git("pack-refs", "--all")
    prepared = [base_lines(c) for c in calls(rec) if c[0] == "prepared" and base_lines(c)]
    assert prepared[0] == [(ZERO, cur, BASE_REF)]
    assert prepared[1] == [(cur, ZERO, BASE_REF)]


def test_branch_copy_over_the_base_is_hook_unseen(rig: Rig) -> None:
    """LIMIT (step 0): `branch -C <lane> <base>` moves the base without calling the hook."""
    lane = rig.lane("lane-a")
    rig.git("checkout", "-q", "--detach", cwd=rig.root)
    rec = recorder(rig)
    rig.git("branch", "-C", lane.name, BASE)
    assert [ln for c in calls(rec) for ln in c[2] if ln[2] == BASE_REF] == []
    assert rig.tip == rig.sha(lane.name)


def test_branch_move_over_an_unchecked_out_base_is_seen_as_a_deletion(rig: Rig) -> None:
    rig.lane("lane-a")
    rig.git("checkout", "-q", "--detach", cwd=rig.root)
    rec = recorder(rig)
    rig.git("branch", "-M", "lane-a", BASE)
    deletions = [ln for c in calls(rec) if c[0] == "prepared" for ln in c[2] if ln[2] == BASE_REF and ln[1] == ZERO]
    assert deletions


def test_no_verify_does_not_skip_the_reference_transaction_hook(rig: Rig) -> None:
    rec = recorder(rig)
    (rig.root / "n.txt").write_text("n")
    rig.git("add", "n.txt")
    rig.git("commit", "-q", "--no-verify", "-m", "n")
    assert any(base_lines(c) for c in calls(rec))


def test_aborted_follows_a_prepared_refusal(rig: Rig) -> None:
    lane = rig.lane("lane-a")
    rec = recorder(rig)
    rig.shim.write_text(rig.shim.read_text().replace("exit 0", '[ "$1" = prepared ] && exit 1\nexit 0'))
    before = rig.tip
    proc = rig.git("update-ref", BASE_REF, rig.sha(lane.name), check=False)
    assert proc.returncode != 0 and rig.tip == before
    states = [c[0] for c in calls(rec) if base_lines(c)]
    assert states == ["prepared", "aborted"]


def test_the_hook_runs_with_the_worktree_root_as_cwd_and_git_dir_set_for_a_lane(rig: Rig) -> None:
    rec = recorder(rig)
    lane = rig.lane("lane-a")
    subprocess.run(["git", "-C", str(lane / "."), "commit", "--allow-empty", "-q", "-m", "e"], env=rig.env, check=True)
    cwd_values = {line.split(" CWD ", 1)[1] for line in rec.read_text().splitlines() if line.startswith("STATE ") and " CWD " in line}
    assert str(lane.resolve()) in {str(Path(c).resolve()) for c in cwd_values}
