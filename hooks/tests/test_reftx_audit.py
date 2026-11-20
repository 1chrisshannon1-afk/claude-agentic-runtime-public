"""The base-move audit (DESIGN_4_3_REFTX.md section 6 and section 8, "Audit").

Each FLAGGED case is paired with a PASSING case.  A bypass is made for real, with
`git -c core.hooksPath=/dev/null`, a direct write to the ref file or an edit of packed-refs.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Callable, List

import pytest

from _reftx_rig import BASE, BASE_REF, Rig


@pytest.fixture()
def rig(tmp_path: Path) -> Rig:
    return Rig(tmp_path)


def lines(proc: subprocess.CompletedProcess[str], prefix: str) -> List[str]:
    return [ln for ln in proc.stdout.splitlines() if ln.startswith(prefix)]


def unobserved(proc: subprocess.CompletedProcess[str]) -> List[str]:
    return lines(proc, "UNOBSERVED BASE MOVE")


def detach(rig: Rig) -> None:
    rig.git("checkout", "-q", "--detach", cwd=rig.root)


def lane_with_two(rig: Rig) -> Path:
    return rig.lane("lane-a", commits=2)


# ----------------------------------------------------------------- hook-skipped fast-forward


def test_hook_skipped_update_ref_over_two_lane_commits_is_flagged_for_both(rig: Rig) -> None:
    lane_with_two(rig)
    first, second = rig.out("rev-list", "--reverse", f"{BASE}..lane-a").split()
    rig.skip_hooks("update-ref", BASE_REF, "lane-a")
    audit = rig.audit()
    assert audit.returncode == 1
    flagged = unobserved(audit)
    assert any(first in ln for ln in flagged) and any(second in ln for ln in flagged), audit.stdout


def test_the_same_commits_made_on_the_base_through_the_hook_pass(rig: Rig) -> None:
    assert rig.commit("a.txt").returncode == 0 and rig.commit("b.txt").returncode == 0
    audit = rig.audit()
    assert audit.returncode == 0, audit.stdout
    assert not unobserved(audit)


def test_the_same_lane_landed_by_lane_sh_land_with_a_ledger_claim_passes(rig: Rig) -> None:
    lane_with_two(rig)
    assert rig.land("lane-a").returncode == 0
    audit = rig.audit([f"{rig.tip} {rig.sha('lane-a')}"])
    assert audit.returncode == 0, audit.stdout
    assert not unobserved(audit) and not lines(audit, "LANDED-UNRECORDED")


def test_a_land_with_no_ledger_row_is_reported_landed_unrecorded_and_exits_zero(rig: Rig) -> None:
    lane_with_two(rig)
    assert rig.land("lane-a", issue="777").returncode == 0
    audit = rig.audit()
    assert audit.returncode == 0
    assert lines(audit, "LANDED-UNRECORDED") == [f"LANDED-UNRECORDED {rig.tip} issue 777"]


@pytest.mark.parametrize("bypass", ["branch -f", "fetch -u", "reset --hard"])
def test_other_hook_skipped_moves_are_flagged_and_the_same_commands_with_the_hook_are_refused_and_clean(rig: Rig, bypass: str) -> None:
    lane_with_two(rig)
    detach(rig)
    commands = {
        "branch -f": ("branch", "-f", BASE, "lane-a"),
        "fetch -u": ("fetch", "-u", ".", f"+lane-a:{BASE_REF}"),
        "reset --hard": ("reset", "--hard", "lane-a"),
    }
    args = commands[bypass]
    if bypass == "reset --hard":
        rig.git("checkout", "-q", BASE, cwd=rig.root)
    before = rig.tip
    assert rig.git(*args, check=False).returncode != 0 and rig.tip == before
    clean = rig.audit()
    assert clean.returncode == 0, clean.stdout
    rig.skip_hooks(*args)
    assert rig.tip == rig.sha("lane-a")
    flagged = rig.audit()
    assert flagged.returncode == 1 and len(unobserved(flagged)) >= 2, flagged.stdout


def test_direct_write_of_the_ref_file_is_flagged_and_pack_refs_and_gc_through_git_are_clean(rig: Rig) -> None:
    lane_with_two(rig)
    assert rig.git("pack-refs", "--all").returncode == 0
    assert rig.git("gc", "-q").returncode == 0
    assert rig.audit().returncode == 0
    ref_file = rig.common / "refs" / "heads" / "work" / "base"
    ref_file.parent.mkdir(parents=True, exist_ok=True)
    ref_file.write_text(rig.sha("lane-a") + "\n")
    audit = rig.audit()
    assert audit.returncode == 1 and len(unobserved(audit)) >= 2


def test_direct_edit_of_packed_refs_is_flagged(rig: Rig) -> None:
    lane_with_two(rig)
    assert rig.git("pack-refs", "--all").returncode == 0
    packed = rig.common / "packed-refs"
    old = rig.tip
    packed.write_text(packed.read_text().replace(old, rig.sha("lane-a")))
    audit = rig.audit()
    assert audit.returncode == 1 and unobserved(audit)


# ----------------------------------------------------------------- baseline, rewind, replay


def test_rewind_below_the_baseline_is_base_rewound_and_no_range_is_walked(rig: Rig) -> None:
    root_commit = rig.tip
    assert rig.commit("a.txt").returncode == 0
    assert rig.run_install("install", "--rebaseline").returncode == 0
    assert rig.audit().returncode == 0  # the pair: a base at the baseline with no moves
    rig.skip_hooks("update-ref", BASE_REF, root_commit)
    audit = rig.audit()
    assert audit.returncode == 1
    assert lines(audit, "BASE REWOUND OR REPLACED")
    assert not unobserved(audit)


def test_rewind_to_a_logged_ancestor_above_the_baseline_is_flagged(rig: Rig) -> None:
    assert rig.commit("a.txt").returncode == 0
    mid = rig.tip
    assert rig.commit("b.txt").returncode == 0
    assert rig.commit("c.txt").returncode == 0
    assert rig.audit().returncode == 0
    rig.skip_hooks("update-ref", BASE_REF, mid)
    audit = rig.audit()
    assert audit.returncode == 1
    assert any("does not follow from the last observed move" in ln for ln in unobserved(audit)), audit.stdout


def test_replay_of_a_former_amended_away_tip_is_flagged(rig: Rig) -> None:
    assert rig.commit("a.txt").returncode == 0
    former = rig.tip
    assert rig.git("commit", "--amend", "-q", "-m", "again", check=False).returncode == 0
    assert rig.audit().returncode == 0
    rig.skip_hooks("update-ref", BASE_REF, former)
    audit = rig.audit()
    assert audit.returncode == 1 and unobserved(audit)


# GH #nnnn: git resolves a relative core.hooksPath against the directory each command runs in, so the installer
# refuses every relative value (and empty ones, and any inside a working tree) before it writes anything; a value
# set AFTER an absolute install, or a lane added later with its own setting, can only be DETECTED: status exits 1
# and the audit reports a finding before any base move has gone unseen.  The runbook names that residual.


def refused_everywhere(rig: Rig, lane: Path) -> None:
    """The same base update is refused from the main worktree, a lane, inside .git, and with GIT_DIR exported from a subdirectory."""
    if not rig.has_ref("refs/heads/side"):
        rig.git("update-ref", "refs/heads/side", rig.fresh_commit(message="foreign"))
    sub = rig.root / "sub"
    sub.mkdir(exist_ok=True)
    tip = rig.tip
    for where, env in ((rig.root, None), (lane, None), (rig.root / ".git", None), (sub, {"GIT_DIR": str(rig.root / ".git")})):
        proc = rig.git("update-ref", BASE_REF, "refs/heads/side", cwd=where, env=env, check=False)
        assert proc.returncode != 0 and rig.tip == tip, (where, proc.stderr)
    assert "move" not in [r["kind"] for r in rig.log_rows()]


def test_a_relative_hooks_path_set_after_an_absolute_install_fails_status_and_the_audit_before_any_move_and_unsetting_it_recovers(rig: Rig) -> None:
    lane = rig.lane("lane-b", commits=1)
    assert rig.status().returncode == 0 and rig.audit().returncode == 0
    rig.git("config", "core.hooksPath", "relhooks")
    status = rig.status()
    assert status.returncode == 1 and not status.stdout.startswith("land guard: ok"), status.stdout
    assert "core.hooksPath is relative ('relhooks')" in status.stdout and "--unset-all core.hooksPath" in status.stdout, status.stdout
    audit = rig.audit()  # no base move has happened yet, and the audit already reports it
    assert audit.returncode == 1 and "core.hooksPath is relative ('relhooks')" in audit.stdout, audit.stdout
    assert unobserved(audit) == []
    rig.git("config", "--unset-all", "core.hooksPath")  # the recovery: unset it, then reinstall
    assert rig.status().returncode == 0 and rig.audit().returncode == 0
    rig.install()
    refused_everywhere(rig, lane)


def test_under_a_relative_hooks_path_set_after_install_a_base_move_from_a_lane_is_unseen_but_the_audit_reports_the_path_and_the_move(rig: Rig) -> None:
    """The residual: a value set after the install is detected, never prevented.  The audit names the path and, after the move, the move too."""
    lane = rig.lane("lane-b", commits=1)
    rig.git("config", "core.hooksPath", "relhooks")
    assert rig.out("rev-parse", "--git-path", "hooks", cwd=lane) == "relhooks"  # premise: relative to the lane, which has no shim
    tip = rig.tip
    moved = rig.git("update-ref", BASE_REF, rig.sha("lane-b"), cwd=lane, check=False)
    assert moved.returncode == 0 and rig.tip != tip, moved.stderr  # the guard did not refuse: the base moved
    assert [r["kind"] for r in rig.log_rows()] == ["install"]  # and wrote no move row
    audit = rig.audit()
    assert audit.returncode == 1 and "core.hooksPath is relative" in audit.stdout and len(unobserved(audit)) >= 1, audit.stdout
    rig.git("config", "--unset-all", "core.hooksPath")
    rig.install("--rebaseline")  # the operator accepts the move after reading the reflog
    assert rig.audit().returncode == 0 and rig.status().returncode == 0


def test_a_lane_added_later_with_its_own_relative_hooks_path_fails_status_and_the_audit_and_removing_it_recovers(rig: Rig) -> None:
    rig.git("config", "extensions.worktreeConfig", "true")
    lane = rig.lane("lane-b", commits=1)
    rig.git("config", "--worktree", "core.hooksPath", "relhooks", cwd=lane)
    status = rig.status()
    assert status.returncode == 1 and status.stdout.startswith("land guard: stale"), status.stdout
    assert "core.hooksPath is relative ('relhooks') in worktree config" in status.stdout and str(lane.resolve()) in status.stdout, status.stdout
    assert "the effective hooks path differs between worktrees" in status.stdout, status.stdout
    audit = rig.audit()
    assert audit.returncode == 1 and "core.hooksPath is relative" in audit.stdout and unobserved(audit) == [], audit.stdout
    assert audit.stdout.count("the effective hooks path differs between worktrees") == 1, audit.stdout  # one cause, one mention
    rig.git("config", "--worktree", "--unset-all", "core.hooksPath", cwd=lane)
    assert rig.status().returncode == 0 and rig.audit().returncode == 0
    refused_everywhere(rig, lane)


def test_a_symlinked_hooks_dir_inside_the_working_tree_set_after_install_fails_status_and_the_audit_and_unsetting_it_recovers(rig: Rig) -> None:
    outside = rig.tmp / "linked-target"
    outside.mkdir()
    (rig.root / ".githooks").symlink_to(outside)
    rig.git("config", "core.hooksPath", str(rig.root / ".githooks"))
    status = rig.status()
    assert status.returncode == 1 and "is inside the working tree of" in status.stdout, status.stdout
    audit = rig.audit()
    assert audit.returncode == 1 and "is inside the working tree of" in audit.stdout, audit.stdout
    rig.git("config", "--unset-all", "core.hooksPath")
    assert rig.status().returncode == 0 and rig.audit().returncode == 0


def real(path: Path) -> str:
    return os.path.realpath(path)


def set_relative(rig: Rig) -> None:
    rig.git("config", "core.hooksPath", "relhooks")


def set_empty(rig: Rig) -> None:
    rig.git("config", "core.hooksPath", "")


def set_in_tree_symlink(rig: Rig) -> None:
    (rig.tmp / "linked-target").mkdir()
    (rig.root / ".githooks").symlink_to(rig.tmp / "linked-target")
    rig.git("config", "core.hooksPath", str(rig.root / ".githooks"))


def set_in_tree_dir(rig: Rig) -> None:
    (rig.root / "hd").mkdir()
    rig.git("config", "core.hooksPath", str(rig.root / "hd"))


def set_unreadable(rig: Rig) -> None:
    rig.git("config", "core.hooksPath", "~no-such-user-7517/hk")


def set_lane_relative(rig: Rig) -> None:
    rig.git("config", "extensions.worktreeConfig", "true")
    lane = rig.lane("lane-b", commits=1)
    rig.git("config", "--worktree", "core.hooksPath", "relhooks", cwd=lane)


@pytest.mark.parametrize(
    ("setup", "state", "where", "reason"),
    [
        (set_relative, "missing", "relhooks", "core.hooksPath is relative ('relhooks')"),
        (set_empty, "missing", None, "core.hooksPath is empty"),
        (set_in_tree_symlink, "missing", ".githooks", "is inside the working tree of"),
        (set_in_tree_dir, "missing", "hd", "is inside the working tree of"),
        (set_unreadable, "stale", "", "core.hooksPath cannot be read"),
        (set_lane_relative, "stale", "", "core.hooksPath is relative ('relhooks') in worktree config"),
    ],
    ids=["relative", "empty", "in-tree-symlink", "in-tree-dir", "unreadable", "lane-config-worktree"],
)
def test_status_and_the_audit_name_missing_or_stale_never_ok_for_each_hooks_path_layout_set_after_install(rig: Rig, setup: "Callable[[Rig], None]", state: str, where: "str | None", reason: str) -> None:
    """GH #nnnn: git follows a main-worktree value to a directory with no shim, so the first line says `missing` (the installed shim is not where git looks); when the shim is still found where it was installed (a lane's own value, a value git cannot read) it says `stale`."""
    setup(rig)
    if where is None:
        hook = "/reference-transaction"  # an empty value: git looks at /reference-transaction
    elif where:
        hook = f"{real(rig.root)}/{where}/reference-transaction"
    else:
        hook = real(rig.shim)
    first = f"land guard: {state} ({hook})"
    status = rig.status()
    assert status.returncode == 1 and status.stdout.splitlines()[0] == first, status.stdout
    assert reason in status.stdout and "land guard: ok" not in status.stdout, status.stdout
    audit = rig.audit()
    found = lines(audit, "land guard:")
    assert audit.returncode == 1 and len(found) == 1 and found[0].startswith(first + ": ") and reason in found[0], audit.stdout


def load_audit() -> "object":
    import importlib.util

    from _reftx_rig import SCRIPTS

    spec = importlib.util.spec_from_file_location("lane_reftx_audit_under_test", SCRIPTS / "lane_reftx_audit.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_when_git_cannot_list_the_worktrees_the_hooks_path_check_refuses_instead_of_checking_only_the_main_worktree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    audit = load_audit()
    rig = Rig(tmp_path, install=False)
    rig.lane("lane-a", commits=0)
    monkeypatch.setenv("PATH", rig.env["PATH"])
    monkeypatch.setenv("HOME", rig.env["HOME"])
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    repo = audit.locate(str(rig.root))
    assert repo is not None
    assert audit.hooks_path_check(repo)[0] == []  # the pair: with the listing working, nothing is wrong
    real = audit.run_git

    def broken(args: "list[str]", cwd: str, git_bin: str = "") -> "tuple[int, str]":
        if list(args[:2]) == ["worktree", "list"]:
            return 128, ""
        return real(args, cwd, git_bin)

    monkeypatch.setattr(audit, "run_git", broken)
    problems, _notes = audit.hooks_path_check(repo)
    assert len(problems) == 1 and "the worktrees cannot be listed" in problems[0] and "exit 128" in problems[0], problems


def test_when_git_cannot_list_the_worktrees_the_hook_report_is_not_ok_and_names_the_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The status/audit/doctor path (`hook_report`) does not read an unlistable worktree set as "only the main worktree, all fine"."""
    audit = load_audit()
    rig = Rig(tmp_path)
    monkeypatch.setenv("PATH", rig.env["PATH"])
    monkeypatch.setenv("HOME", rig.env["HOME"])
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    repo = audit.locate(str(rig.root))
    assert repo is not None
    manifest = audit.committed_manifest(repo)
    assert audit.hook_report(repo, manifest).state == "ok"  # the pair: with the listing working, the guard is fine
    real_run = audit.run_git

    def broken(args: "list[str]", cwd: str, git_bin: str = "") -> "tuple[int, str]":
        if list(args[:2]) == ["worktree", "list"]:
            return 128, ""
        return real_run(args, cwd, git_bin)

    monkeypatch.setattr(audit, "run_git", broken)
    hook = audit.hook_report(repo, manifest)
    assert hook.state == "stale" and any("the worktrees cannot be listed" in p and "exit 128" in p for p in hook.problems), hook


def test_a_tracked_relative_hooks_dir_is_refused_at_install_and_the_tracked_file_stays_byte_identical(tmp_path: Path) -> None:
    rig = Rig(tmp_path, install=False)
    tracked = rig.root / "relhooks" / "reference-transaction"
    tracked.parent.mkdir()
    tracked.write_text("#!/bin/sh\necho FOREIGN-RAN >&2\nexit 0\n")
    tracked.chmod(0o755)
    rig.git("add", "relhooks")
    rig.git("commit", "-q", "-m", "tracked hooks")
    rig.git("config", "core.hooksPath", "relhooks")
    before = tracked.read_bytes()
    proc = rig.run_install("install")
    assert proc.returncode == 1 and "core.hooksPath is relative ('relhooks')" in proc.stderr, proc.stdout + proc.stderr
    assert tracked.read_bytes() == before and rig.out("status", "--porcelain") == ""  # nothing written over the tracked file
    assert not (tracked.parent / "reference-transaction.foreign").exists() and not (tracked.parent / "lane_reftx_guard.py").exists()
    assert rig.log_rows() == [] and not rig.shim.exists()
    rig.git("config", "--unset-all", "core.hooksPath")  # the pair: the default hooks directory installs
    assert rig.run_install("install").returncode == 0 and rig.shim.exists()


def test_a_relative_hooks_path_set_after_install_and_a_base_update_run_inside_the_git_dir_is_unseen_and_the_audit_reports_it(rig: Rig) -> None:
    """Pins one layout (value `relhooks`, no lane, set after the install): `.git` has no `relhooks` directory, so an `update-ref` of the base run from inside `.git` moves it with no move row, and the audit and `status` report the value."""
    rig.git("config", "core.hooksPath", "relhooks")  # premise below: set after the install, git now looks in `relhooks`
    (rig.root / "sub").mkdir()
    gitdir = rig.root / ".git"
    assert rig.out("rev-parse", "--git-path", "hooks", cwd=rig.root) == "relhooks"
    assert rig.out("rev-parse", "--git-path", "hooks", cwd=gitdir) == "relhooks"  # premise: the same word, resolved against .git there
    assert not (gitdir / "relhooks").exists()
    side = rig.fresh_commit(message="foreign")
    rig.git("update-ref", "refs/heads/side", side, cwd=gitdir)
    tip = rig.tip
    moved = rig.git("update-ref", BASE_REF, "refs/heads/side", cwd=gitdir, check=False)
    assert moved.returncode == 0 and rig.tip == side != tip, moved.stderr  # the guard did not refuse: the base moved
    assert [r["kind"] for r in rig.log_rows()] == ["install"]  # and the guard wrote no move row
    proc = rig.audit()
    assert proc.returncode == 1 and "core.hooksPath is relative" in proc.stdout and len(unobserved(proc)) >= 1, proc.stdout
    assert rig.status().returncode == 1


def test_the_same_update_run_inside_the_git_dir_with_the_default_hooks_directory_is_refused(rig: Rig) -> None:
    """The pair for the test above: the default hooks directory is <git common dir>/hooks, found from inside the git dir too."""
    side = rig.fresh_commit(message="foreign")
    rig.git("update-ref", "refs/heads/side", side, cwd=rig.root / ".git")
    tip = rig.tip
    assert rig.git("update-ref", BASE_REF, "refs/heads/side", cwd=rig.root / ".git", check=False).returncode != 0
    assert rig.tip == tip
    assert rig.audit().returncode == 0


# the pair: with the default hooks directory (shared by every worktree) the same update from a lane is refused
def test_the_same_update_ref_from_a_lane_with_the_default_hooks_directory_is_refused_and_the_audit_is_clean(rig: Rig) -> None:
    lane = rig.lane("lane-b", commits=1)
    assert rig.shim == rig.common / "hooks" / "reference-transaction"  # premise: the Rig default, no core.hooksPath
    tip = rig.tip
    assert rig.git("update-ref", BASE_REF, rig.sha("lane-b"), cwd=lane, check=False).returncode != 0
    assert rig.tip == tip
    assert rig.audit().returncode == 0


def test_hook_skipped_ff_followed_by_a_hooked_commit_is_flagged_between_the_rows(rig: Rig) -> None:
    lane_with_two(rig)
    rig.skip_hooks("update-ref", BASE_REF, "lane-a")
    assert rig.commit("after.txt").returncode == 0
    audit = rig.audit()
    assert audit.returncode == 1
    assert any("between" in ln and "before log row" in ln for ln in unobserved(audit)), audit.stdout
    assert len([ln for ln in unobserved(audit) if "between" not in ln]) >= 2


def test_a_normal_sequence_commit_amend_land_commit_passes(rig: Rig) -> None:
    lane_with_two(rig)
    assert rig.commit("a.txt").returncode == 0
    assert rig.git("commit", "--amend", "-q", "-m", "a2", check=False).returncode == 0
    assert rig.land("lane-a").returncode == 0
    assert rig.commit("z.txt").returncode == 0
    audit = rig.audit([f"{rig.sha('HEAD~1')} {rig.sha('lane-a')}"])
    assert audit.returncode == 0, audit.stdout


# ----------------------------------------------------------------- the log itself


def test_deleted_log_is_log_missing_and_rebaseline_clears_it(rig: Rig) -> None:
    assert rig.commit("a.txt").returncode == 0
    rig.log_path.unlink()
    audit = rig.audit()
    assert audit.returncode == 1 and "LOG MISSING" in audit.stdout
    assert unobserved(audit)  # every step is flagged too
    assert rig.run_install("install", "--rebaseline").returncode == 0
    assert rig.audit().returncode == 0


def test_log_with_its_last_row_removed_is_flagged(rig: Rig) -> None:
    assert rig.commit("a.txt").returncode == 0
    rows = rig.log_path.read_text().splitlines()
    rig.log_path.write_text("\n".join(rows[:-1]) + "\n")
    audit = rig.audit()
    assert audit.returncode == 1 and unobserved(audit)


def test_a_middle_row_edited_is_log_corrupt_and_rebaseline_clears_it_with_one_history_line(rig: Rig) -> None:
    for name in ("a.txt", "b.txt", "c.txt"):
        assert rig.commit(name).returncode == 0
    rows = rig.log_path.read_text().splitlines()
    mid = json.loads(rows[2])
    mid["t"] = mid["t"] + 1
    rows[2] = json.dumps(mid, separators=(",", ":"))
    rig.log_path.write_text("\n".join(rows) + "\n")
    audit = rig.audit()
    assert audit.returncode == 1 and lines(audit, "LOG CORRUPT line")
    assert rig.run_install("install", "--rebaseline").returncode == 0
    cleared = rig.audit()
    assert cleared.returncode == 0, cleared.stdout
    assert len(lines(cleared, "HISTORY: log damage before epoch row")) == 1


def test_log_recreated_by_a_base_commit_is_flagged_until_rebaseline(rig: Rig) -> None:
    rig.log_path.unlink()
    assert rig.commit("a.txt").returncode == 0
    audit = rig.audit()
    assert audit.returncode == 1 and "LOG RECREATED: no install or rebaseline row" in audit.stdout
    assert rig.run_install("install", "--rebaseline").returncode == 0
    assert rig.audit().returncode == 0


def test_uninstall_move_reinstall_keeps_the_window_flagged_until_rebaseline(rig: Rig) -> None:
    lane_with_two(rig)
    assert rig.run_install("uninstall").returncode == 0
    rig.git("update-ref", BASE_REF, rig.sha("lane-a"))
    assert rig.install().returncode == 0
    audit = rig.audit()
    assert audit.returncode == 1 and len(unobserved(audit)) >= 2
    assert lines(audit, "UNINSTALLED WINDOW")
    assert rig.run_install("install", "--rebaseline").returncode == 0
    cleared = rig.audit()
    assert cleared.returncode == 0, cleared.stdout
    assert lines(cleared, "REBASELINED")


# ----------------------------------------------------------------- the audit window


def test_install_commit_reinstall_commit_exits_zero_with_both_commits_in_the_window(rig: Rig) -> None:
    assert rig.commit("a.txt").returncode == 0
    rig.install()
    assert rig.commit("b.txt").returncode == 0
    audit = rig.audit()
    assert audit.returncode == 0, audit.stdout
    assert [r["kind"] for r in rig.log_rows()] == ["install", "move", "install", "move"]


def test_since_accepts_a_logged_new_and_rejects_an_unlogged_sha(rig: Rig) -> None:
    assert rig.commit("a.txt").returncode == 0
    logged = rig.tip
    assert rig.commit("b.txt").returncode == 0
    assert rig.audit([], "--since", logged).returncode == 0
    assert rig.audit([], "--since", "1" * 40).returncode == 2


def test_symbolic_ref_retarget_is_flagged_and_alias_creation_is_clean(rig: Rig) -> None:
    lane_with_two(rig)
    detach(rig)
    assert rig.git("symbolic-ref", "refs/heads/lm", BASE_REF).returncode == 0
    assert rig.audit().returncode == 0
    rig.skip_hooks("symbolic-ref", BASE_REF, "refs/heads/lane-a")
    audit = rig.audit()
    assert audit.returncode == 1
    assert lines(audit, "BASE IS A SYMBOLIC REF -> ")
    assert unobserved(audit)


def test_deleted_base_is_base_missing(rig: Rig) -> None:
    detach(rig)
    rig.skip_hooks("update-ref", "-d", BASE_REF)
    audit = rig.audit()
    assert audit.returncode == 1 and "BASE MISSING" in audit.stdout


def test_a_hooked_amend_of_the_baseline_passes_with_a_note(rig: Rig) -> None:
    assert rig.commit("a.txt").returncode == 0
    assert rig.run_install("install", "--rebaseline").returncode == 0
    assert rig.git("commit", "--amend", "-q", "-m", "x", check=False).returncode == 0
    audit = rig.audit()
    assert audit.returncode == 0, audit.stdout
    assert lines(audit, "NOTE baseline amended in place")
    assert rig.git("commit", "--amend", "-q", "-m", "y", check=False).returncode == 0
    assert rig.audit().returncode == 0
    assert rig.commit("c.txt").returncode == 0
    assert rig.audit().returncode == 0


def test_hook_skipped_amend_of_the_baseline_commit_is_flagged(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    assert rig.commit("a.txt").returncode == 0
    assert rig.run_install("install", "--rebaseline").returncode == 0
    rig.skip_hooks("commit", "--amend", "-q", "-m", "sneaky", "--allow-empty")
    audit = rig.audit()
    assert audit.returncode == 1 and lines(audit, "BASE REWOUND OR REPLACED")


def test_a_hook_skipped_rewind_below_the_baseline_is_flagged_and_restoring_the_baselined_tip_makes_the_audit_clean(tmp_path: Path) -> None:
    """The runbook's recovery for BASE REWOUND OR REPLACED is not only `install --rebaseline`: restoring the base so it contains the baseline clears it."""
    rig = Rig(tmp_path)
    root = rig.tip
    assert rig.commit("a.txt").returncode == 0
    assert rig.run_install("install", "--rebaseline").returncode == 0
    good = rig.tip
    rig.skip_hooks("update-ref", BASE_REF, root)
    audit = rig.audit()
    assert audit.returncode == 1 and lines(audit, "BASE REWOUND OR REPLACED"), audit.stdout
    rig.skip_hooks("update-ref", BASE_REF, good)
    audit = rig.audit()
    assert audit.returncode == 0 and not lines(audit, "BASE REWOUND OR REPLACED"), audit.stdout


def test_a_forged_amend_row_onto_a_commit_with_a_different_parent_is_not_accepted_as_an_amend(rig: Rig) -> None:
    """The amend arm needs the SAME parent as the baseline: an unrelated commit named by an `amend` row is a replacement."""
    assert rig.commit("a.txt").returncode == 0
    assert rig.run_install("install", "--rebaseline").returncode == 0
    old = rig.tip
    other = rig.out("commit-tree", f"{old}^{{tree}}", "-m", "orphan with a different parent")
    rig.skip_hooks("update-ref", BASE_REF, other)
    rig.forge_row(ref=BASE_REF, kind="move", old=old, new=other, rule="amend")
    audit = rig.audit()
    assert audit.returncode == 1 and lines(audit, "BASE REWOUND OR REPLACED"), audit.stdout
    assert not lines(audit, "NOTE baseline amended in place")
    assert rig.run_install("install", "--rebaseline").returncode == 0
    assert rig.audit().returncode == 0


def test_a_baseline_that_is_a_land_merge_needs_no_amend_arm(rig: Rig) -> None:
    lane_with_two(rig)
    assert rig.land("lane-a").returncode == 0
    assert rig.run_install("install", "--rebaseline").returncode == 0
    assert rig.commit("a.txt").returncode == 0
    assert rig.audit().returncode == 0


# ----------------------------------------------------------------- history and ledger shapes


def test_agency_shaped_history_with_many_unclaimed_merges_before_the_baseline_passes(tmp_path: Path) -> None:
    rig = Rig(tmp_path, install=False)
    for i in range(6):
        lane = rig.lane(f"old-{i}", commits=1)
        merge = rig.land_commit(f"old-{i}")
        rig.git("update-ref", BASE_REF, merge)
        assert lane.exists()
    rig.install()
    assert rig.commit("after.txt").returncode == 0
    assert rig.audit().returncode == 0


def test_a_reaped_lane_still_passes(rig: Rig) -> None:
    lane = lane_with_two(rig)
    tip = rig.sha("lane-a")
    assert rig.land("lane-a").returncode == 0
    merge = rig.tip
    rig.git("worktree", "remove", "--force", str(lane))
    rig.git("branch", "-D", "lane-a")
    assert rig.audit([f"{merge} {tip}"]).returncode == 0


def test_a_claimed_land_whose_log_row_failed_to_append_passes_by_the_advances_rule(rig: Rig) -> None:
    lane_with_two(rig)
    merge = rig.land_commit("lane-a")
    rig.skip_hooks("update-ref", BASE_REF, merge)  # no row, but the ledger claims it
    audit = rig.audit([f"{merge} {rig.sha('lane-a')}"])
    assert audit.returncode == 0, audit.stdout


def test_a_hook_skipped_rewind_onto_an_earlier_claimed_land_merge_is_flagged(rig: Rig) -> None:
    """B3: a claimed merge advances the base only when the previous tip is on ITS first-parent line.

    Both lands carry ledger claims, so M1 is `claimed()`.  Rewinding the base from M2 onto M1 is
    still an unobserved move: M2 is not on M1's first-parent line.  (The pair: the forward step
    M1 -> M2 is accepted by the same rule, which the clean audit before the rewind proves.)
    """
    rig.lane("lane-a", commits=1)
    assert rig.land("lane-a").returncode == 0
    m1, a_tip = rig.tip, rig.sha("lane-a")
    rig.lane("lane-b", commits=1)
    assert rig.land("lane-b").returncode == 0
    m2, b_tip = rig.tip, rig.sha("lane-b")
    claims = [f"{m1} {a_tip}", f"{m2} {b_tip}"]
    clean = rig.audit(claims)
    assert clean.returncode == 0, clean.stdout
    rig.skip_hooks("update-ref", BASE_REF, m1)
    audit = rig.audit(claims)
    assert audit.returncode == 1, audit.stdout
    assert any("does not follow from the last observed move" in ln and m1 in ln for ln in unobserved(audit)), audit.stdout
    assert "audit-base: clean" not in audit.stdout


def test_a_merge_with_neither_claim_nor_land_row_is_flagged(rig: Rig) -> None:
    lane_with_two(rig)
    merge = rig.land_commit("lane-a")
    rig.skip_hooks("update-ref", BASE_REF, merge)
    audit = rig.audit()
    assert audit.returncode == 1
    assert any("merge with no ledger claim and no land record" in ln for ln in unobserved(audit))


def test_a_claim_whose_lane_tip_is_not_the_second_parent_is_flagged(rig: Rig) -> None:
    lane_with_two(rig)
    merge = rig.land_commit("lane-a")
    rig.skip_hooks("update-ref", BASE_REF, merge)
    audit = rig.audit([f"{merge} {rig.sha('lane-a~1')}"])
    assert audit.returncode == 1 and unobserved(audit)


def test_a_row_whose_shape_does_not_describe_its_commit_counts_for_nothing(rig: Rig) -> None:
    lane_with_two(rig)
    old = rig.tip
    merge = rig.land_commit("lane-a")
    rig.skip_hooks("update-ref", BASE_REF, merge)
    rig.forge_row(ref=BASE_REF, kind="move", old=old, new=merge, rule="ordinary")
    audit = rig.audit()
    assert audit.returncode == 1 and unobserved(audit)


# ----------------------------------------------------------------- exit codes


def test_never_installed_exits_two_and_pr_mode_exits_zero(tmp_path: Path) -> None:
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    audit = Rig(tmp_path / "a", install=False, name="never").audit()
    assert audit.returncode == 2
    out = Rig(tmp_path / "b", mode="pr", name="prrepo").audit()
    assert out.returncode == 0 and "pr mode: nothing to audit" in out.stdout


def test_exit_one_for_a_missing_hook_in_local_merge_repo(rig: Rig) -> None:
    rig.shim.unlink()
    audit = rig.audit()
    assert audit.returncode == 1


# ------------------------------------------------- round-1 minors M2 and M4


def test_a_pr_shim_under_a_committed_local_merge_manifest_is_mode_drift_not_nothing_to_audit(tmp_path: Path) -> None:
    """M2: the shim wins mode resolution, but a pr shim where the repo says local_merge is a finding."""
    rig = Rig(tmp_path, mode="pr", name="prrepo")
    pair = rig.audit()
    assert pair.returncode == 0 and "pr mode: nothing to audit" in pair.stdout
    rig.write_manifest("local_merge", BASE, commit=True)
    audit = rig.audit()
    assert audit.returncode == 1, audit.stdout
    assert "MODE DRIFT" in audit.stdout and "nothing to audit" not in audit.stdout
    rig.install()
    assert rig.audit().returncode == 0


# ------------------------------------------------- round-2 minor M-a


def test_shim_removed_and_manifest_switched_to_pr_after_a_local_merge_epoch_is_mode_drift_not_nothing_to_audit(rig: Rig) -> None:
    """M-a: an unguarded merge must not audit as 'pr mode: nothing to audit' when only the manifest flipped."""
    rig.lane("lane-a", commits=1)
    rig.shim.unlink()  # the hook is gone: the merge below is unlogged
    rig.git("merge", "--no-ff", "-q", "-m", "unreviewed", "lane-a")
    rig.write_manifest("pr", BASE, commit=True)
    audit = rig.audit()
    assert audit.returncode == 1, audit.stdout
    assert "MODE DRIFT" in audit.stdout and "local_merge epoch" in audit.stdout and "nothing to audit" not in audit.stdout


def test_a_deliberate_switch_to_pr_is_not_drift_after_uninstall_or_with_a_pr_shim(tmp_path: Path) -> None:
    """M-a pairs: `land-guard uninstall` writes the uninstall row; a pr shim is the declared pr period."""
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    for name, how in (("a", "uninstall"), ("b", "pr-shim")):
        rig = Rig(tmp_path / name, name="repo")
        rig.lane("lane-a", commits=1)
        rig.write_manifest("pr", BASE, commit=True)
        if how == "uninstall":
            done = rig.run_install("uninstall")
            assert done.returncode == 0, done.stdout + done.stderr
        else:
            rig.install()  # now a pr shim
        audit = rig.audit()
        assert audit.returncode == 0 and "pr mode: nothing to audit" in audit.stdout, (how, audit.stdout)


def test_replace_objects_do_not_change_what_the_audit_sees_as_parents(rig: Rig) -> None:
    """M4: GIT_NO_REPLACE_OBJECTS=1 in the audit's git, so `git replace` cannot rewrite ancestry."""
    import sys

    from _reftx_rig import SCRIPTS

    rig.lane("lane-a", commits=1)
    real_parent = rig.tip
    fresh = rig.fresh_commit()
    orphan = rig.out("commit-tree", f"{real_parent}^{{tree}}", "-m", "orphan")
    rig.git("replace", "--graft", fresh, orphan)  # the replacement says: the parent of `fresh` is the orphan
    assert rig.out("rev-list", "--parents", "-n1", fresh).split()[1:] == [orphan]  # plain git is fooled
    sys.path.insert(0, str(SCRIPTS))
    try:
        import lane_reftx_audit as audit_mod  # type: ignore[import-not-found]
    finally:
        sys.path.pop(0)
    repo = audit_mod.locate(str(rig.root))
    assert repo is not None
    assert audit_mod.parents(repo, fresh) == [real_parent]
    code, out = audit_mod.run_git(["rev-list", "--parents", "-n", "1", fresh, "--"], repo.cwd)
    assert code == 0 and out.split()[1:] == [real_parent]


def test_the_audits_ancestry_questions_run_the_baked_git_not_the_one_first_on_path(rig: Rig, tmp_path: Path) -> None:
    """M4: after the shim is read the audit uses the baked absolute GIT_BIN."""
    import os

    log = tmp_path / "fakegit.log"
    fake = tmp_path / "fakebin"
    fake.mkdir()
    real = rig.bake()["GIT_BIN"]
    (fake / "git").write_text(f'#!/bin/sh\necho "$@" >> "{log}"\nexec "{real}" "$@"\n')
    os.chmod(fake / "git", 0o755)
    assert rig.commit("a.txt").returncode == 0
    ledger = tmp_path / "ledger.txt"
    ledger.write_text("")
    import subprocess as sp

    from _reftx_rig import AUDIT, PYTHON

    env = {**rig.env, "PATH": f"{fake}:{rig.env['PATH']}"}
    proc = sp.run([PYTHON, "-I", str(AUDIT), "--repo", str(rig.root), "--ledger", str(ledger)], env=env, capture_output=True, text=True, check=False)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    seen = log.read_text() if log.exists() else ""
    for question in ("merge-base", "rev-list", "symbolic-ref", "log -1"):
        assert question not in seen, f"{question} went to the PATH git:\n{seen}"
    assert "rev-parse" in seen  # the bootstrap (locating the repo and the shim) still uses PATH
