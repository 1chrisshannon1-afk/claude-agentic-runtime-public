"""The installer and the baseline rule (DESIGN_4_3_REFTX.md section 2 "Commands" and section 8).

Includes the revision 5 branch-roll tests and the revision 6 "plain re-install never
re-baselines" cases (a) to (g) and the scoped-epoch case (c').  Each refusal or flagged state
is paired with the command that clears it.
"""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
from pathlib import Path
from typing import Dict, List

import pytest

from _reftx_rig import BASE, BASE_REF, SCRIPTS, Rig


@pytest.fixture()
def rig(tmp_path: Path) -> Rig:
    return Rig(tmp_path)


def flagged(rig: Rig) -> subprocess.CompletedProcess[str]:
    return rig.audit()


def wrappers(tmp: Path, **scripts: str) -> str:
    """A bin dir of wrapper scripts; returns the LANE_REFTX_SEARCH_DIRS value that prefers it."""
    bindir = tmp / "wbin"
    bindir.mkdir(exist_ok=True)
    for name, body in scripts.items():
        (bindir / name).write_text("#!/bin/sh\n" + body)
        (bindir / name).chmod(0o755)
    return f"{bindir}:/opt/homebrew/bin:/usr/bin:/bin"


def roll(rig: Rig, to: str) -> subprocess.CompletedProcess[str]:
    """An operator branch roll: new branch (if needed), manifest commit on it, re-install."""
    if not rig.has_ref(f"refs/heads/{to}"):
        rig.git("branch", to)
    rig.git("checkout", "-q", to)
    rig.write_manifest("local_merge", to)
    if rig.git("status", "--porcelain", "--", ".claude/oversight/manifest.json").stdout.strip():
        rig.git("commit", "-q", "-m", f"manifest {to}", "--", ".claude/oversight/manifest.json")
    return rig.install()


# ------------------------------------------------------------------------- basics


def test_install_writes_shim_guard_and_the_first_row(rig: Rig) -> None:
    assert stat.S_IMODE(rig.shim.stat().st_mode) == 0o755
    assert stat.S_IMODE((rig.hooks / "lane_reftx_guard.py").stat().st_mode) == 0o755
    assert "# product-lane-reftx v3" in rig.shim.read_text()
    rows = rig.log_rows()
    assert [r["kind"] for r in rows] == ["install"] and rows[0]["baseline"] == rig.tip
    assert subprocess.run(["/bin/sh", "-n", str(rig.shim)]).returncode == 0
    status = rig.status()
    assert status.returncode == 0 and "land guard: ok" in status.stdout and "log state: ok" in status.stdout


def test_reinstall_is_idempotent_for_the_shim_and_keeps_the_baseline(rig: Rig) -> None:
    before = rig.shim.read_bytes()
    out = rig.install().stdout
    assert rig.shim.read_bytes() == before
    assert "BASE changed" not in out
    assert [r["kind"] for r in rig.log_rows()] == ["install", "install"]


def test_stale_shim_is_reported_and_a_reinstall_restores_it(rig: Rig) -> None:
    rig.rebake(GUARD_SHA256="0" * 64)
    status = rig.status()
    assert status.returncode == 1 and "stale" in status.stdout
    rig.install()
    assert rig.status().returncode == 0


def test_uninstall_removes_the_hook_after_writing_its_row_and_restores_a_foreign_hook(tmp_path: Path) -> None:
    rig = Rig(tmp_path, install=False)
    foreign = rig.hooks / "reference-transaction"
    foreign.write_text("#!/bin/sh\nexit 0\n")
    foreign.chmod(0o755)
    original = foreign.read_text()
    rig.install()
    assert (rig.hooks / "reference-transaction.foreign").read_text() == original
    assert rig.run_install("uninstall").returncode == 0
    assert foreign.read_text() == original
    assert not (rig.hooks / "lane_reftx_guard.py").exists()
    assert rig.log_rows()[-1]["kind"] == "uninstall"
    assert "nothing to uninstall" in rig.run_install("uninstall").stdout  # a second uninstall is a no-op


def test_uninstall_with_nothing_installed_is_a_clean_no_op(tmp_path: Path) -> None:
    rig = Rig(tmp_path, install=False)
    proc = rig.run_install("uninstall")
    assert proc.returncode == 0 and "nothing to uninstall" in proc.stdout


def test_status_of_a_repo_with_no_shim_is_missing(tmp_path: Path) -> None:
    rig = Rig(tmp_path, install=False)
    proc = rig.status()
    assert proc.returncode == 1 and "missing" in proc.stdout


def test_install_refuses_with_no_committed_manifest(tmp_path: Path) -> None:
    rig = Rig(tmp_path, install=False)
    rig.git("rm", "-q", "--cached", ".claude/oversight/manifest.json")
    rig.git("commit", "-q", "-m", "drop manifest")
    proc = rig.run_install("install")
    assert proc.returncode == 1 and "no committed manifest" in proc.stderr
    assert not rig.shim.exists()


# ------------------------------------------------------------------------- foreign hook chaining


def foreign_rig(tmp_path: Path, mode: str = "local_merge") -> Rig:
    rig = Rig(tmp_path, mode=mode, install=False)
    foreign = rig.hooks / "reference-transaction"
    log = tmp_path / "foreign.log"
    flag = tmp_path / "foreign-refuse"
    foreign.write_text(
        f'#!/bin/sh\necho "$1 nonce=${{LANE_LAND_NONCE-unset}}" >> "{log}"\n'
        f'if [ "$1" = prepared ] && [ -f "{flag}" ]; then cat > /dev/null; exit 1; fi\nexit 0\n'
    )
    foreign.chmod(0o755)
    rig.install()
    return rig


def foreign_states(tmp_path: Path) -> List[str]:
    path = tmp_path / "foreign.log"
    return [ln.split()[0] for ln in path.read_text().splitlines()] if path.exists() else []


def test_foreign_hook_runs_for_every_state_for_base_and_non_base_transactions(tmp_path: Path) -> None:
    rig = foreign_rig(tmp_path)
    (tmp_path / "foreign.log").write_text("")
    rig.lane("lane-a", commits=1)
    assert {"prepared", "committed"} <= set(foreign_states(tmp_path))
    (tmp_path / "foreign.log").write_text("")
    assert rig.commit("a.txt").returncode == 0
    assert foreign_states(tmp_path).count("prepared") >= 1 and "committed" in foreign_states(tmp_path)


def test_foreign_hook_runs_in_degraded_mode(tmp_path: Path) -> None:
    rig = foreign_rig(tmp_path)
    rig.rebake(BASE="")
    (tmp_path / "foreign.log").write_text("")
    rig.lane("lane-a", commits=1)
    assert "prepared" in foreign_states(tmp_path)


def test_foreign_hook_runs_in_pr_mode(tmp_path: Path) -> None:
    rig = foreign_rig(tmp_path, mode="pr")
    (tmp_path / "foreign.log").write_text("")
    rig.lane("lane-a", commits=1)
    assert "prepared" in foreign_states(tmp_path)


def test_foreign_hook_nonzero_exit_in_prepared_propagates_and_our_refusal_does_not_run_it(tmp_path: Path) -> None:
    rig = foreign_rig(tmp_path)
    lane = rig.lane("lane-a", commits=1)
    (tmp_path / "foreign-refuse").write_text("")
    assert rig.commit("x.txt", cwd=lane).returncode != 0  # the foreign hook refuses an unrelated ref
    (tmp_path / "foreign-refuse").unlink()
    (tmp_path / "foreign.log").write_text("")
    proc = rig.git("update-ref", BASE_REF, rig.sha("lane-a"), check=False)
    assert proc.returncode != 0
    # refused by our part: the foreign hook never saw the transaction (only the cleanup 'aborted')
    assert "prepared" not in foreign_states(tmp_path) and "committed" not in foreign_states(tmp_path)


def test_foreign_hook_never_sees_the_land_nonce(tmp_path: Path) -> None:
    rig = foreign_rig(tmp_path)
    rig.lane("lane-a", commits=1)
    (tmp_path / "foreign.log").write_text("")
    assert rig.land("lane-a").returncode == 0
    seen = (tmp_path / "foreign.log").read_text().splitlines()
    assert seen and all(line.endswith("nonce=unset") for line in seen)


# ------------------------------------------------------------------------- refusals


def test_core_hooks_path_absolute_dir_is_used(tmp_path: Path) -> None:
    rig = Rig(tmp_path, install=False)
    custom = tmp_path / "custom-hooks"
    rig.git("config", "core.hooksPath", str(custom))
    rig.install()
    assert (custom / "reference-transaction").exists() and not rig.shim.exists()
    lane = rig.lane("lane-a", commits=1)
    assert rig.git("update-ref", BASE_REF, rig.sha("lane-a"), check=False).returncode != 0
    assert rig.git("update-ref", BASE_REF, rig.sha("lane-a"), cwd=lane, check=False).returncode != 0  # the same directory from a lane
    assert lane.exists()


def test_worktrees_resolving_the_hooks_dir_differently_refuse_the_install(tmp_path: Path) -> None:
    rig = Rig(tmp_path, install=False)
    lane = rig.lane("lane-a", commits=0)
    rig.git("config", "extensions.worktreeConfig", "true")
    rig.git("config", "--worktree", "core.hooksPath", str(tmp_path / "elsewhere"), cwd=lane)
    proc = rig.run_install("install")
    assert proc.returncode == 1 and "differently" in proc.stderr and not rig.shim.exists()
    rig.git("config", "--worktree", "--unset", "core.hooksPath", cwd=lane)
    assert rig.run_install("install").returncode == 0


def test_git_below_2_28_is_refused(tmp_path: Path) -> None:
    rig = Rig(tmp_path, install=False)
    dirs = wrappers(tmp_path, git='if [ "$1" = --version ]; then echo "git version 2.27.0"; exit 0; fi\nexec /opt/homebrew/bin/git "$@"\n')
    proc = rig.run_install("install", env={"LANE_REFTX_SEARCH_DIRS": dirs})
    assert proc.returncode == 1 and "2.28" in proc.stderr and not rig.shim.exists()
    assert rig.run_install("install").returncode == 0


def test_reftable_backend_is_refused(tmp_path: Path) -> None:
    rig = Rig(tmp_path, install=False)
    dirs = wrappers(tmp_path, git='if [ "$1" = rev-parse ] && [ "$2" = --show-ref-format ]; then echo reftable; exit 0; fi\nexec /opt/homebrew/bin/git "$@"\n')
    proc = rig.run_install("install", env={"LANE_REFTX_SEARCH_DIRS": dirs})
    assert proc.returncode == 1 and "reftable" in proc.stderr and not rig.shim.exists()


def test_a_baked_path_under_cellar_is_refused(tmp_path: Path) -> None:
    rig = Rig(tmp_path, install=False)
    cellar = tmp_path / "Cellar" / "git" / "bin"
    cellar.mkdir(parents=True)
    (cellar / "git").symlink_to("/opt/homebrew/bin/git")
    proc = rig.run_install("install", env={"LANE_REFTX_SEARCH_DIRS": f"{cellar}:/usr/bin:/bin"})
    assert proc.returncode == 1 and "Cellar" in proc.stderr


def test_a_shim_that_fails_sh_n_is_never_installed_and_the_old_shim_stays(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    before = rig.shim.read_bytes()
    sys.path.insert(0, str(SCRIPTS))
    try:
        import lane_reftx_install as inst
    finally:
        sys.path.pop(0)
    monkeypatch.setattr(inst, "SHIM_TEMPLATE", "#!/bin/sh\nif then\n__BAKE__\n")
    for key, value in rig.env.items():
        monkeypatch.setenv(key, value)
    assert inst.main(["--repo", str(rig.root), "install"]) == 1
    assert rig.shim.read_bytes() == before
    assert not [p for p in rig.hooks.iterdir() if p.name.startswith(".lane-reftx-")]


def test_an_installed_shim_that_fails_sh_n_is_stale(rig: Rig) -> None:
    rig.shim.write_text(rig.shim.read_text() + "\nif then\n")
    status = rig.status()
    assert status.returncode == 1 and "stale" in status.stdout
    rig.install()
    assert rig.status().returncode == 0


def test_global_scope_hooks_path_prints_a_warning(tmp_path: Path) -> None:
    rig = Rig(tmp_path, install=False)
    cfg = tmp_path / "global.cfg"
    cfg.write_text(f"[core]\n\thooksPath = {tmp_path / 'g'}\n")
    proc = rig.run_install("install", env={"GIT_CONFIG_GLOBAL": str(cfg)})
    assert "WARNING: hooks path comes from global config" in proc.stdout + proc.stderr


def test_system_scope_hooks_path_prints_a_warning_naming_system_config(tmp_path: Path) -> None:
    rig = Rig(tmp_path, install=False)
    cfg = tmp_path / "system.cfg"
    cfg.write_text(f"[core]\n\thooksPath = {tmp_path / 's'}\n")
    proc = rig.run_install("install", env={"GIT_CONFIG_NOSYSTEM": "0", "GIT_CONFIG_SYSTEM": str(cfg)})
    text = proc.stdout + proc.stderr
    assert "WARNING: hooks path comes from system config" in text and "from global config" not in text, text


# GH #nnnn: the install refuses a core.hooksPath that is relative, empty or inside a working tree, in every scope git
# reads for every worktree, in both modes, before anything is written.  Each refusal is paired with the fix that installs.


def assert_nothing_written(rig: Rig, extra_dirs: tuple[str, ...] = ()) -> None:
    assert not rig.shim.exists() and not (rig.hooks / "lane_reftx_guard.py").exists() and rig.log_rows() == []
    for name in extra_dirs:
        assert not (rig.root / name / "lane_reftx_guard.py").exists() and not (rig.root / name / "reference-transaction.foreign").exists()


def test_a_relative_core_hooks_path_is_refused_naming_scope_origin_worktree_and_the_unset_command_and_nothing_is_written(tmp_path: Path) -> None:
    rig = Rig(tmp_path, install=False)
    foreign = rig.root / "relhooks" / "reference-transaction"  # an untracked foreign hook there must not be copied aside either
    foreign.parent.mkdir()
    foreign.write_text("#!/bin/sh\nexit 0\n")
    foreign.chmod(0o755)
    rig.git("config", "core.hooksPath", "relhooks")
    proc = rig.run_install("install")
    origin = os.path.realpath(rig.common / "config")
    assert proc.returncode == 1 and "core.hooksPath is relative ('relhooks')" in proc.stderr, proc.stdout + proc.stderr
    assert "local config" in proc.stderr and origin in proc.stderr and os.path.realpath(rig.root) in proc.stderr, proc.stderr
    assert f"git config --file {origin} --unset-all core.hooksPath" in proc.stderr, proc.stderr
    assert_nothing_written(rig, ("relhooks",))
    assert foreign.read_text() == "#!/bin/sh\nexit 0\n"
    rig.git("config", "--unset-all", "core.hooksPath")  # the pair: the fix named in the message installs
    assert rig.run_install("install").returncode == 0 and rig.shim.exists()


def test_one_relative_hooks_path_value_with_a_lane_already_present_is_refused_naming_the_value_and_an_absolute_path_installs(tmp_path: Path) -> None:
    """The layout the old `differently` refusal covered (value `relhooks`, a lane present before the install): the refusal is now the relative-value one, and an absolute value installs and guards every worktree."""
    rig = Rig(tmp_path, install=False)
    rig.git("config", "core.hooksPath", "relhooks")
    lane = rig.lane("lane-a", commits=1)
    assert rig.out("rev-parse", "--git-path", "hooks", cwd=lane) == "relhooks"  # premise: from the lane, git prints the value unresolved
    proc = rig.run_install("install")
    assert proc.returncode == 1 and "core.hooksPath is relative ('relhooks')" in proc.stderr, proc.stdout + proc.stderr
    assert not (rig.root / "relhooks").exists() and not (lane / "relhooks").exists()
    assert rig.log_rows() == []
    rig.git("config", "core.hooksPath", str(tmp_path / "abs-hooks"))  # the operator step: an absolute value
    assert rig.run_install("install").returncode == 0
    assert (tmp_path / "abs-hooks" / "reference-transaction").exists()
    assert rig.git("update-ref", BASE_REF, rig.sha("lane-a"), cwd=lane, check=False).returncode != 0  # guarded from the lane too


def test_a_relative_value_in_global_scope_is_refused_naming_the_global_file(tmp_path: Path) -> None:
    rig = Rig(tmp_path, install=False)
    cfg = tmp_path / "global.cfg"
    cfg.write_text("[core]\n\thooksPath = relative-g\n")
    proc = rig.run_install("install", env={"GIT_CONFIG_GLOBAL": str(cfg)})
    assert proc.returncode == 1 and "relative ('relative-g') in global config" in proc.stderr and str(cfg) in proc.stderr, proc.stderr
    assert_nothing_written(rig)
    cfg.write_text(f"[core]\n\thooksPath = {tmp_path / 'g'}\n")  # the pair: absolute in the same scope installs
    assert rig.run_install("install", env={"GIT_CONFIG_GLOBAL": str(cfg)}).returncode == 0


def test_a_relative_value_in_system_scope_is_refused_naming_the_system_file(tmp_path: Path) -> None:
    rig = Rig(tmp_path, install=False)
    cfg = tmp_path / "system.cfg"
    cfg.write_text("[core]\n\thooksPath = relative-s\n")
    env = {"GIT_CONFIG_NOSYSTEM": "0", "GIT_CONFIG_SYSTEM": str(cfg)}
    proc = rig.run_install("install", env=env)
    assert proc.returncode == 1 and "relative ('relative-s') in system config" in proc.stderr and str(cfg) in proc.stderr, proc.stderr
    assert_nothing_written(rig)
    cfg.write_text(f"[core]\n\thooksPath = {tmp_path / 's'}\n")
    assert rig.run_install("install", env=env).returncode == 0


def test_a_relative_value_in_one_lanes_config_worktree_is_refused_naming_that_lane_and_unsetting_it_installs(tmp_path: Path) -> None:
    rig = Rig(tmp_path, install=False)
    lane = rig.lane("lane-a", commits=0)
    rig.git("config", "extensions.worktreeConfig", "true")
    rig.git("config", "--worktree", "core.hooksPath", "relhooks", cwd=lane)
    proc = rig.run_install("install")
    assert proc.returncode == 1 and "relative ('relhooks') in worktree config" in proc.stderr, proc.stderr
    assert os.path.realpath(lane) in proc.stderr and "config.worktree" in proc.stderr, proc.stderr
    assert_nothing_written(rig)
    rig.git("config", "--worktree", "--unset-all", "core.hooksPath", cwd=lane)
    assert rig.run_install("install").returncode == 0


def test_a_config_worktree_file_is_ignored_by_git_and_by_the_installer_while_extensions_worktree_config_is_off(tmp_path: Path) -> None:
    rig = Rig(tmp_path, install=False)
    lane = rig.lane("lane-a", commits=0)
    wt_dir = Path(rig.out("rev-parse", "--absolute-git-dir", cwd=lane))
    (wt_dir / "config.worktree").write_text("[core]\n\thooksPath = relhooks\n")
    assert rig.git("config", "--get", "core.hooksPath", cwd=lane, check=False).returncode == 1  # premise: git ignores the file
    assert rig.run_install("install").returncode == 0


def test_a_relative_value_that_only_applies_to_one_lane_through_an_include_if_gitdir_is_refused(tmp_path: Path) -> None:
    rig = Rig(tmp_path, install=False)
    lane = rig.lane("lane-a", commits=0)
    inc = tmp_path / "lane-only.cfg"
    inc.write_text("[core]\n\thooksPath = relhooks\n")
    lane_gitdir = os.path.realpath(rig.out("rev-parse", "--absolute-git-dir", cwd=lane))
    with open(rig.common / "config", "a", encoding="utf-8") as fh:
        fh.write(f'[includeIf "gitdir:{lane_gitdir}"]\n\tpath = {inc}\n')
    assert rig.git("config", "--get", "core.hooksPath", check=False).returncode == 1  # premise: the main worktree does not see it
    assert rig.out("config", "--get", "core.hooksPath", cwd=lane) == "relhooks"  # premise: the lane does
    proc = rig.run_install("install")
    assert proc.returncode == 1 and "core.hooksPath is relative ('relhooks')" in proc.stderr and str(inc) in proc.stderr, proc.stderr
    assert f"git config --file {inc} --unset-all core.hooksPath" in proc.stderr
    assert_nothing_written(rig)
    inc.write_text(f"[core]\n\thooksPath = {tmp_path / 'abs'}\n")  # the pair: absolute (and the same in both worktrees) installs
    rig.git("config", "core.hooksPath", str(tmp_path / "abs"))
    assert rig.run_install("install").returncode == 0


def test_an_empty_core_hooks_path_is_refused(tmp_path: Path) -> None:
    rig = Rig(tmp_path, install=False)
    rig.git("config", "core.hooksPath", "")
    proc = rig.run_install("install")
    assert proc.returncode == 1 and "core.hooksPath is empty" in proc.stderr and "--unset-all core.hooksPath" in proc.stderr, proc.stderr
    assert_nothing_written(rig)
    rig.git("config", "--unset-all", "core.hooksPath")
    assert rig.run_install("install").returncode == 0


def test_a_relative_value_that_an_absolute_value_in_a_higher_scope_overrides_is_still_refused(tmp_path: Path) -> None:
    """Decision: ANY relative value in ANY scope is refused, also an overridden one (a lane's own config or an unset of the higher scope would expose it)."""
    rig = Rig(tmp_path, install=False)
    cfg = tmp_path / "global.cfg"
    cfg.write_text("[core]\n\thooksPath = relative-g\n")
    env = {"GIT_CONFIG_GLOBAL": str(cfg)}
    rig.git("config", "core.hooksPath", str(tmp_path / "abs"))  # local wins over global
    assert rig.git("config", "--get", "core.hooksPath", env=env).stdout.strip() == str(tmp_path / "abs")  # premise: the effective value is absolute
    proc = rig.run_install("install", env=env)
    assert proc.returncode == 1 and "relative ('relative-g') in global config" in proc.stderr, proc.stderr
    assert_nothing_written(rig)
    cfg.write_text("")  # the pair: with the global value gone the absolute one installs
    assert rig.run_install("install", env=env).returncode == 0


def test_a_home_relative_value_is_expanded_by_git_and_installs_where_it_points(tmp_path: Path) -> None:
    rig = Rig(tmp_path, install=False)
    rig.git("config", "core.hooksPath", "~/hk")
    proc = rig.run_install("install")
    assert proc.returncode == 0, proc.stderr
    assert (rig.home / "hk" / "reference-transaction").exists() and (rig.home / "hk" / "lane_reftx_guard.py").exists()
    assert rig.status().returncode == 0


def test_a_malformed_core_hooks_path_that_git_cannot_read_is_refused_not_treated_as_unset(tmp_path: Path) -> None:
    rig = Rig(tmp_path, install=False)
    rig.git("config", "core.hooksPath", "~no-such-user-7517/hk")
    proc = rig.run_install("install")
    assert proc.returncode == 1 and "core.hooksPath cannot be read" in proc.stderr, proc.stderr
    origin = os.path.realpath(rig.common / "config")
    assert f"set in local config ({origin})" in proc.stderr and f"git config --file {origin} --unset-all core.hooksPath" in proc.stderr, proc.stderr
    assert_nothing_written(rig)
    rig.git("config", "--file", origin, "--unset-all", "core.hooksPath")  # the pair: the unset command the message prints recovers
    assert rig.run_install("install").returncode == 0


def test_a_malformed_core_hooks_path_in_global_scope_is_refused_naming_the_global_file_and_its_unset_command(tmp_path: Path) -> None:
    rig = Rig(tmp_path, install=False)
    cfg = tmp_path / "global.cfg"
    cfg.write_text("[core]\n\thooksPath = ~no-such-user-7517/hk\n")
    env = {"GIT_CONFIG_GLOBAL": str(cfg)}
    proc = rig.run_install("install", env=env)
    assert proc.returncode == 1 and f"set in global config ({os.path.realpath(cfg)})" in proc.stderr, proc.stderr
    assert f"git config --file {os.path.realpath(cfg)} --unset-all core.hooksPath" in proc.stderr, proc.stderr
    assert_nothing_written(rig)
    cfg.write_text("")
    assert rig.run_install("install", env=env).returncode == 0


def test_the_origin_path_is_printed_exactly_when_it_holds_a_quote_and_a_non_ascii_letter(tmp_path: Path) -> None:
    """Git C-quotes such a path in its line output; the installer reads the NUL-terminated form, so the unset command is the real path."""
    rig = Rig(tmp_path, install=False)
    cfg = tmp_path / 'g"obé.cfg'
    cfg.write_text("[core]\n\thooksPath = relative-g\n")
    env = {"GIT_CONFIG_GLOBAL": str(cfg)}
    proc = rig.run_install("install", env=env)
    assert proc.returncode == 1 and f"git config --file {os.path.realpath(cfg)} --unset-all core.hooksPath" in proc.stderr, proc.stderr
    assert_nothing_written(rig)
    cfg.write_text("")
    assert rig.run_install("install", env=env).returncode == 0


def test_a_relative_value_in_the_xdg_global_config_is_refused_and_removing_it_installs(tmp_path: Path) -> None:
    """Git reads $XDG_CONFIG_HOME/git/config as global scope when GIT_CONFIG_GLOBAL is unset; the installer must see it too."""
    rig = Rig(tmp_path, install=False)
    xdg = tmp_path / "xdg"
    (xdg / "git").mkdir(parents=True)
    cfg = xdg / "git" / "config"
    cfg.write_text("[core]\n\thooksPath = relative-x\n")
    del rig.env["GIT_CONFIG_GLOBAL"]
    rig.env["XDG_CONFIG_HOME"] = str(xdg)
    assert rig.out("config", "--show-scope", "--get", "core.hooksPath").startswith("global\trelative-x")  # premise: git reads it
    proc = rig.run_install("install")
    assert proc.returncode == 1 and "relative ('relative-x') in global config" in proc.stderr and str(cfg) in proc.stderr, proc.stderr
    assert_nothing_written(rig)
    cfg.write_text("")
    assert rig.run_install("install").returncode == 0
    cfg.write_text("[core]\n\thooksPath = relative-x\n")  # set after the install: status reports it
    assert rig.status().returncode == 1


def test_a_pr_mode_install_refuses_a_relative_core_hooks_path_too(tmp_path: Path) -> None:
    """Decision: both modes refuse (a pr shim is still written into, and chains the foreign hook of, the same directory)."""
    rig = Rig(tmp_path, mode="pr", install=False)
    rig.git("config", "core.hooksPath", "relhooks")
    proc = rig.run_install("install")
    assert proc.returncode == 1 and "core.hooksPath is relative" in proc.stderr and not (rig.root / "relhooks").exists(), proc.stderr
    rig.git("config", "--unset-all", "core.hooksPath")
    assert rig.run_install("install").returncode == 0


@pytest.mark.parametrize("tracked", [True, False])
def test_an_absolute_hooks_dir_inside_a_working_tree_is_refused_and_a_tracked_file_there_stays_byte_identical(tmp_path: Path, tracked: bool) -> None:
    rig = Rig(tmp_path, install=False)
    hooks = rig.root / ".githooks"
    hooks.mkdir()
    hook = hooks / "reference-transaction"
    hook.write_text("#!/bin/sh\necho FOREIGN-RAN >&2\nexit 0\n")
    hook.chmod(0o755)
    if tracked:
        rig.git("add", ".githooks")
        rig.git("commit", "-q", "-m", "tracked hooks")
    rig.git("config", "core.hooksPath", str(hooks))
    before, status_before = hook.read_bytes(), rig.out("status", "--porcelain")
    proc = rig.run_install("install")
    assert proc.returncode == 1 and "is inside the working tree of" in proc.stderr and os.path.realpath(rig.root) in proc.stderr, proc.stderr
    assert hook.read_bytes() == before and rig.out("status", "--porcelain") == status_before  # nothing written over it, no .foreign beside it
    assert not (hooks / "reference-transaction.foreign").exists() and not (hooks / "lane_reftx_guard.py").exists()
    assert rig.log_rows() == []
    rig.git("config", "core.hooksPath", str(tmp_path / "outside-hooks"))  # the pair: a directory outside every worktree installs
    assert rig.run_install("install").returncode == 0
    assert hook.read_bytes() == before and (tmp_path / "outside-hooks" / "reference-transaction").exists()


def test_an_absolute_hooks_dir_inside_a_lanes_working_tree_is_refused_and_one_inside_the_git_dir_installs(tmp_path: Path) -> None:
    rig = Rig(tmp_path, install=False)
    lane = rig.lane("lane-a", commits=0)
    rig.git("config", "core.hooksPath", str(lane / "hooks"))
    proc = rig.run_install("install")
    assert proc.returncode == 1 and f"working tree of {os.path.realpath(lane)}" in proc.stderr, proc.stderr
    assert not (lane / "hooks").exists()
    rig.git("config", "core.hooksPath", str(rig.common / "my-hooks"))  # inside the git common dir: not a working tree
    assert rig.run_install("install").returncode == 0 and (rig.common / "my-hooks" / "reference-transaction").exists()


def test_an_absolute_hooks_dir_that_is_a_tracked_symlink_inside_a_working_tree_is_refused_and_an_outside_directory_installs(tmp_path: Path) -> None:
    """The literal path sits in the working tree and the link points outside: a checkout, merge or clean can retarget or remove the link."""
    rig = Rig(tmp_path, install=False)
    outside = tmp_path / "outside-hooks"
    outside.mkdir()
    link = rig.root / ".githooks"
    link.symlink_to(outside)
    rig.git("add", ".githooks")
    rig.git("commit", "-q", "-m", "tracked hooks link")
    rig.git("config", "core.hooksPath", str(link))
    status_before = rig.out("status", "--porcelain")
    proc = rig.run_install("install")
    assert proc.returncode == 1 and "is inside the working tree of" in proc.stderr and os.path.realpath(rig.root) in proc.stderr, proc.stderr
    assert os.listdir(outside) == [] and link.is_symlink() and rig.out("status", "--porcelain") == status_before
    assert rig.log_rows() == [] and not rig.shim.exists()
    rig.git("config", "core.hooksPath", str(outside))  # the pair: the real directory the link points to installs
    assert rig.run_install("install").returncode == 0 and (outside / "reference-transaction").exists()


def test_a_hooks_dir_reached_through_a_symlink_in_a_lanes_working_tree_or_a_deeper_symlinked_directory_is_refused(tmp_path: Path) -> None:
    rig = Rig(tmp_path, install=False)
    lane = rig.lane("lane-a", commits=0)
    outside = tmp_path / "outside-hooks"
    (outside / "inner").mkdir(parents=True)
    (lane / "linked").symlink_to(outside)
    rig.git("config", "core.hooksPath", str(lane / "linked" / "inner"))  # a symlinked parent directory inside the lane's tree
    proc = rig.run_install("install")
    assert proc.returncode == 1 and f"working tree of {os.path.realpath(lane)}" in proc.stderr, proc.stderr
    assert os.listdir(outside / "inner") == []
    rig.git("config", "core.hooksPath", str(outside / "inner"))
    assert rig.run_install("install").returncode == 0 and (outside / "inner" / "reference-transaction").exists()


def test_a_worktree_whose_directory_is_gone_is_skipped_with_a_note_and_the_install_succeeds(tmp_path: Path) -> None:
    import shutil

    rig = Rig(tmp_path, install=False)
    lane = rig.lane("lane-a", commits=0)
    shutil.rmtree(lane)
    assert "prunable" in rig.out("worktree", "list", "--porcelain")  # premise: git still lists the entry
    proc = rig.run_install("install")
    assert proc.returncode == 0 and "skipped worktree" in proc.stdout and str(lane) in proc.stdout, proc.stdout + proc.stderr
    assert rig.status().returncode == 0


def test_status_fails_with_a_relative_value_and_names_the_fix_and_the_doctor_fails_too(rig: Rig) -> None:
    rig.git("config", "core.hooksPath", "relhooks")
    status = rig.status()
    assert status.returncode == 1 and "land guard: ok" not in status.stdout and "core.hooksPath is relative ('relhooks')" in status.stdout, status.stdout
    assert "FAIL: the hook is missing or stale, or core.hooksPath is relative" in doctor_section(rig)
    rig.git("config", "--unset-all", "core.hooksPath")
    assert rig.status().returncode == 0 and "FAIL" not in doctor_section(rig)


# ------------------------------------------------------------------------- revision 6: plain re-install never re-baselines


def skipped_move(rig: Rig) -> None:
    rig.lane("lane-a", commits=2)
    rig.skip_hooks("update-ref", BASE_REF, "lane-a")


def baseline(rig: Rig) -> str:
    return rig.bake()["BASELINE"]


def assert_cleared_by_rebaseline(rig: Rig) -> None:
    proc = rig.run_install("install", "--rebaseline")
    assert proc.returncode == 0 and "REBASELINED" in proc.stdout
    assert rig.audit().returncode == 0


def test_a_log_deleted_plain_reinstall_keeps_baseline_adds_no_row_and_the_audit_stays_flagged(rig: Rig) -> None:
    first = baseline(rig)
    assert rig.commit("a.txt").returncode == 0
    rig.log_path.unlink()
    skipped_move(rig)
    out = rig.install().stdout
    assert baseline(rig) == first and not rig.log_path.exists()
    assert "LOG MISSING" in out and "BASE changed" not in out
    audit = rig.audit()
    assert audit.returncode == 1 and "LOG MISSING" in audit.stdout and "UNOBSERVED BASE MOVE" in audit.stdout
    assert_cleared_by_rebaseline(rig)


def test_b_log_recreated_plain_reinstall_adds_no_row(rig: Rig) -> None:
    first = baseline(rig)
    rig.log_path.unlink()
    assert rig.commit("a.txt").returncode == 0
    before = rig.log_bytes()
    out = rig.install().stdout
    assert rig.log_bytes() == before and baseline(rig) == first
    assert "LOG RECREATED" in out and "BASE changed" not in out
    audit = rig.audit()
    assert audit.returncode == 1 and "LOG RECREATED: no install or rebaseline row" in audit.stdout
    assert_cleared_by_rebaseline(rig)


def test_c_log_corrupt_plain_reinstall_adds_no_row_and_keeps_the_baseline(rig: Rig) -> None:
    first = baseline(rig)
    for name in ("a.txt", "b.txt", "c.txt"):
        assert rig.commit(name).returncode == 0
    rows = rig.log_path.read_text().splitlines()
    edited = json.loads(rows[2])
    edited["t"] += 1
    rows[2] = json.dumps(edited, separators=(",", ":"))
    rig.log_path.write_text("\n".join(rows) + "\n")
    before = rig.log_bytes()
    out = rig.install().stdout
    assert rig.log_bytes() == before and baseline(rig) == first
    assert "LOG CORRUPT line" in out
    audit = rig.audit()
    assert audit.returncode == 1 and "LOG CORRUPT" in audit.stdout
    assert_cleared_by_rebaseline(rig)


def test_c_epoch_row_unparseable_with_a_valid_shim_keeps_baseline_and_the_flag(rig: Rig) -> None:
    first = baseline(rig)
    assert rig.commit("a.txt").returncode == 0
    rows = rig.log_path.read_text().splitlines()
    rows[0] = "not json at all"
    rig.log_path.write_text("\n".join(rows) + "\n")
    before = rig.log_bytes()
    out = rig.install().stdout
    assert baseline(rig) == first and rig.log_bytes() == before
    assert "LOG RECREATED" in out or "LOG CORRUPT" in out
    assert rig.audit().returncode == 1
    assert_cleared_by_rebaseline(rig)


@pytest.mark.parametrize("corruption", [{"BASE": ""}, {"BASE_GLOB": "garbage"}, {"BASELINE": "not-hex"}])
def test_d_corrupt_bake_with_an_intact_log_repairs_the_shim_and_keeps_the_logs_baseline(rig: Rig, corruption: Dict[str, str]) -> None:
    first = baseline(rig)
    rig.lane("lane-a", commits=2)
    rig.skip_hooks("update-ref", BASE_REF, "lane-a")
    rig.rebake(**corruption)
    before_rows = len(rig.log_rows())
    out = rig.install().stdout
    assert baseline(rig) == first and "BASE changed" not in out
    assert [r["kind"] for r in rig.log_rows()[before_rows:]] == ["install"] and not any(r["kind"] == "rebaseline" for r in rig.log_rows())
    assert rig.commit("after.txt").returncode == 0  # the repaired shim passes a base commit
    assert rig.log_rows()[-1]["rule"] == "ordinary"
    audit = rig.audit()
    assert audit.returncode == 1 and "UNOBSERVED BASE MOVE" in audit.stdout
    assert_cleared_by_rebaseline(rig)


def test_e_corrupt_bake_with_the_log_gone_refuses_a_plain_install_and_changes_nothing(rig: Rig) -> None:
    rig.rebake(BASE="")
    rig.log_path.unlink()
    shim_before = rig.shim.read_bytes()
    proc = rig.run_install("install")
    assert proc.returncode == 1 and "no recoverable baseline" in proc.stderr
    assert rig.shim.read_bytes() == shim_before and not rig.log_path.exists()
    ok = rig.run_install("install", "--rebaseline")
    assert ok.returncode == 0 and rig.audit().returncode == 0


def test_e_log_with_no_install_row_and_a_corrupt_bake_also_refuses(rig: Rig) -> None:
    assert rig.commit("a.txt").returncode == 0
    rows = rig.log_path.read_text().splitlines()
    rig.log_path.write_text(rows[1] + "\n")  # a move row only
    rig.rebake(BASE="")
    assert "no recoverable baseline" in rig.run_install("install").stderr
    assert rig.run_install("install", "--rebaseline").returncode == 0


def test_e_with_no_shim_and_an_absent_or_empty_log_a_plain_install_is_a_first_install(tmp_path: Path) -> None:
    rig = Rig(tmp_path, install=False)
    out = rig.install().stdout
    assert "first install" in out and baseline(rig) == rig.tip
    rig.shim.unlink()
    rig.log_path.write_text("")
    assert "first install" in rig.install().stdout


def test_f_corrupt_shim_with_a_manifest_naming_another_base_prints_base_changed_once_and_baselines_the_new_tip(rig: Rig) -> None:
    rig.git("branch", "work/next")
    rig.git("checkout", "-q", "work/next")
    rig.write_manifest("local_merge", "work/next", commit=True)
    rig.rebake(BASE="")
    out = rig.install().stdout
    assert out.count("BASE changed") == 1 and "refs" not in out.split("BASE changed")[0]
    assert baseline(rig) == rig.sha("work/next")
    assert rig.audit().returncode == 0


def test_f_valid_shim_and_unchanged_base_never_prints_base_changed(rig: Rig) -> None:
    for _ in range(2):
        assert "BASE changed" not in rig.install().stdout


def test_g_uninstall_move_plain_install_keeps_the_logs_baseline_and_the_window_flagged(rig: Rig) -> None:
    first = baseline(rig)
    assert rig.run_install("uninstall").returncode == 0
    skipped_move(rig)
    rig.git("update-ref", BASE_REF, "lane-a")
    out = rig.install().stdout
    assert baseline(rig) == first and "BASE changed" not in out
    audit = rig.audit()
    assert audit.returncode == 1 and "UNINSTALLED WINDOW" in audit.stdout and "UNOBSERVED BASE MOVE" in audit.stdout
    assert_cleared_by_rebaseline(rig)


# ------------------------------------------------------------------------- revision 5: branch rolls


def test_roll_a_forked_new_base_needs_no_rebaseline_and_the_old_base_is_unprotected(rig: Rig) -> None:
    assert rig.commit("a.txt").returncode == 0
    old_tip = rig.tip
    out = roll(rig, "work/next").stdout
    assert "BASE changed" in out
    assert rig.commit("b.txt").returncode == 0
    audit = rig.audit()
    assert audit.returncode == 0, audit.stdout
    lane = rig.lane("lane-a", commits=1, from_ref="refs/heads/work/next")
    assert rig.git("update-ref", "refs/heads/work/next", rig.sha("lane-a"), check=False).returncode != 0
    assert lane.exists()
    assert rig.git("update-ref", BASE_REF, rig.sha("lane-a"), check=False).returncode == 0  # the old base: no longer protected
    assert rig.sha(BASE_REF) != old_tip


def test_roll_b_unrelated_new_base_is_baselined_at_its_own_tip(rig: Rig) -> None:
    rig.git("checkout", "-q", "--orphan", "work/other")
    rig.write_manifest("local_merge", "work/other")
    rig.git("add", "-A")
    rig.git("commit", "-q", "-m", "unrelated root")
    out = rig.install().stdout
    assert "BASE changed" in out and baseline(rig) == rig.sha("work/other")
    assert rig.commit("x.txt").returncode == 0
    assert rig.audit().returncode == 0


def test_roll_c_back_to_the_old_name_starts_a_new_epoch(rig: Rig) -> None:
    assert rig.commit("a.txt").returncode == 0
    roll(rig, "work/next")
    assert rig.commit("n.txt").returncode == 0
    out = roll(rig, BASE).stdout
    assert "BASE changed work/next -> work/base" in out.replace("refs/heads/", "")
    assert rig.audit().returncode == 0
    assert rig.commit("back.txt").returncode == 0
    assert rig.audit().returncode == 0


def test_roll_c_prime_a_stale_rebaseline_row_on_the_old_name_is_not_the_epoch(rig: Rig) -> None:
    assert rig.run_install("install", "--rebaseline").returncode == 0
    roll(rig, "work/next")
    side = rig.tmp / "a-tree"
    rig.git("worktree", "add", "-q", str(side), BASE)
    assert rig.commit("while-unprotected.txt", cwd=side).returncode == 0  # A is not the base now: no row
    rig.git("worktree", "remove", "--force", str(side))
    roll(rig, BASE)
    audit = rig.audit()
    assert audit.returncode == 0, audit.stdout
    # variant: a second rebaseline on A after the roll back is then the epoch and also passes
    assert rig.run_install("install", "--rebaseline").returncode == 0
    assert rig.audit().returncode == 0
    # variant: a hook-skipped move on A after the roll back is still flagged
    rig.lane("lane-a", commits=1)
    rig.skip_hooks("update-ref", BASE_REF, "lane-a")
    assert rig.audit().returncode == 1


def test_roll_c_prime_with_move_rows_between_the_rolls(rig: Rig) -> None:
    assert rig.run_install("install", "--rebaseline").returncode == 0
    assert rig.commit("on-a.txt").returncode == 0
    roll(rig, "work/next")
    assert rig.commit("on-next.txt").returncode == 0
    roll(rig, BASE)
    audit = rig.audit()
    assert audit.returncode == 0, audit.stdout


def test_roll_c_prime_history_of_the_first_epoch_does_not_leak_into_the_epoch_after_a_roll_back(rig: Rig) -> None:
    """Both epoch searches are confined to R: an old `install` row of the same name (same baseline, because the tip did
    not move) is not E after a roll away and back, so the first era's UNINSTALLED WINDOW line is not reprinted."""
    assert rig.run_install("uninstall").returncode == 0
    rig.install()
    assert "UNINSTALLED WINDOW" in rig.audit().stdout
    roll(rig, "work/next")
    roll(rig, BASE)
    audit = rig.audit()
    assert audit.returncode == 0, audit.stdout
    assert "UNINSTALLED WINDOW" not in audit.stdout


def test_roll_c_prime_a_move_row_of_another_ref_after_the_roll_back_does_not_start_a_new_epoch(rig: Rig) -> None:
    """Build decision 10: D is the latest INSTALL/REBASELINE row of a different ref, not the latest row of any kind.

    The hook only logs base moves, so a different-ref `move` row after the roll back can only be forged (or left by a
    stale shim of the old base).  It must not push E out of R: with D taken as any row the roll-back's own install row
    would fall before D, E would vanish and the audit would call a healthy log LOG RECREATED.
    """
    assert rig.commit("on-a.txt").returncode == 0
    roll(rig, "work/next")
    roll(rig, BASE)
    rig.forge_row(ref="refs/heads/work/next", kind="move", old=rig.tip, new=rig.tip, rule="ordinary")
    audit = rig.audit()
    assert audit.returncode == 0, audit.stdout
    assert "LOG RECREATED" not in audit.stdout


# ------------------------------------------------------------------------- the wrapper


def test_the_shell_wrapper_runs_the_installer(tmp_path: Path) -> None:
    rig = Rig(tmp_path, install=False)
    proc = subprocess.run(
        ["/bin/sh", str(SCRIPTS / "lane_reftx_install.sh"), "--repo", str(rig.root), "status"],
        env={**rig.env, **{"PATH": os.environ.get("PATH", "")}},
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 1 and "missing" in proc.stdout


# ------------------------------------------------------------------------- the doctor's gate-2c section

DOCTOR = SCRIPTS / "enforcement_doctor.sh"


def doctor_section(rig: Rig) -> str:
    proc = subprocess.run(
        ["bash", str(DOCTOR)],
        env={**os.environ, "LANE_GUARD_REPO": str(rig.root), "HOME": str(rig.home)},
        capture_output=True,
        text=True,
        check=False,
    )
    out = proc.stdout
    return out[out.index("[ gate 2c backstop") : out.index("[ enforcement deny-set")]


def test_doctor_reports_a_healthy_guard_with_no_fail(rig: Rig) -> None:
    section = doctor_section(rig)
    assert "land guard: ok" in section and "audit: clean (exit 0)" in section and "FAIL" not in section


def test_doctor_fails_on_a_missing_hook_and_on_an_audit_finding(rig: Rig) -> None:
    rig.lane("lane-a", commits=1)
    rig.skip_hooks("update-ref", BASE_REF, "lane-a")
    assert "FAIL: audit reported findings (exit 1)" in doctor_section(rig)
    assert rig.run_install("uninstall").returncode == 0
    assert "FAIL: the hook is missing or stale" in doctor_section(rig)


def test_doctor_says_dormant_in_pr_mode(tmp_path: Path) -> None:
    rig = Rig(tmp_path, mode="pr")
    section = doctor_section(rig)
    assert "dormant" in section and "FAIL" not in section


def doctor_section_from(rig: Rig, cwd: Path) -> str:
    """The same section, with the doctor run from `cwd` (a lane) and no LANE_GUARD_REPO, as an agent in a lane runs it."""
    env = {k: v for k, v in os.environ.items() if k != "LANE_GUARD_REPO"}
    proc = subprocess.run(["bash", str(DOCTOR)], cwd=str(cwd), env={**env, "HOME": str(rig.home)}, capture_output=True, text=True, check=False)
    out = proc.stdout
    return out[out.index("[ gate 2c backstop") : out.index("[ enforcement deny-set")]


def manifest_at_head(rig: Rig, where: Path) -> str:
    return rig.out("show", "HEAD:.claude/oversight/manifest.json", cwd=where)


@pytest.mark.parametrize("how", ["lane_predates_the_flip", "lane_commits_pr_mode"])
def test_doctor_decides_the_mode_from_the_main_worktree_not_from_the_lane_it_runs_in_and_fails_on_a_missing_hook(tmp_path: Path, how: str) -> None:
    if how == "lane_predates_the_flip":
        rig = Rig(tmp_path, mode="pr", install=False)
        lane = rig.lane("lane-a", commits=1)  # branched before main flipped to local_merge
        rig.write_manifest("local_merge", BASE, commit=True)
    else:
        rig = Rig(tmp_path, mode="local_merge", install=False)
        lane = rig.lane("lane-a", commits=0)
        (lane / ".claude" / "oversight" / "manifest.json").write_text(json.dumps({"lane": {"land_mode": "pr", "base_ref": BASE}}) + "\n")
        rig.git("commit", "-q", "-m", "lane says pr", "--", ".claude/oversight/manifest.json", cwd=lane)
    assert '"pr"' in manifest_at_head(rig, lane) and '"local_merge"' in manifest_at_head(rig, rig.root)  # premise: the lane's HEAD disagrees with main's
    assert not rig.shim.exists()  # premise: the hook is missing
    section = doctor_section_from(rig, lane)
    assert "FAIL: the hook is missing or stale" in section, section
    assert "dormant" not in section, section


def test_doctor_is_dormant_when_the_main_worktree_says_pr_even_if_the_lane_it_runs_in_says_local_merge(tmp_path: Path) -> None:
    """GH #nnnn: the land door arms from the manifest committed at HEAD of the main worktree only, so a lane whose own
    (stale) manifest says local_merge does not arm it, and the doctor must say dormant, agreeing with the door."""
    rig = Rig(tmp_path, mode="local_merge", install=False)
    lane = rig.lane("lane-a", commits=1)
    rig.write_manifest("pr", BASE, commit=True)
    assert '"local_merge"' in manifest_at_head(rig, lane) and '"pr"' in manifest_at_head(rig, rig.root)  # premise
    section = doctor_section_from(rig, lane)
    assert "the guard is dormant here" in section and "FAIL" not in section and "n/a" not in section, section


def test_doctor_is_dormant_when_the_main_worktree_says_pr_and_the_lane_does_not_override_it(tmp_path: Path) -> None:
    rig = Rig(tmp_path, mode="pr", install=False)
    lane = rig.lane("lane-a", commits=1)
    assert '"pr"' in manifest_at_head(rig, lane) and '"pr"' in manifest_at_head(rig, rig.root)  # premise
    for section in (doctor_section_from(rig, lane), doctor_section_from(rig, rig.root)):
        assert "dormant" in section and "FAIL" not in section and "n/a" not in section, section


def commit_manifest_text(rig: Rig, text: str) -> None:
    (rig.root / ".claude" / "oversight" / "manifest.json").write_text(text)
    rig.git("add", ".claude/oversight/manifest.json")
    rig.git("commit", "-q", "-m", "manifest: raw text", "--", ".claude/oversight/manifest.json")


def gate_2c_section(out: str) -> str:
    return out[out.index("[ gate 2c backstop") : out.index("[ enforcement deny-set")]


def test_doctor_says_n_a_not_fail_and_not_dormant_when_no_manifest_is_committed(tmp_path: Path) -> None:
    rig = Rig(tmp_path, install=False)
    rig.git("rm", "-q", ".claude/oversight/manifest.json")
    rig.git("commit", "-q", "-m", "drop manifest")
    assert not (rig.root / ".claude" / "oversight" / "manifest.json").exists()  # premise: nothing checked out either, so the door is not armed
    section = doctor_section(rig)
    assert f"n/a: no lane manifest is committed at HEAD of the main worktree of {rig.root}; the land guard does not apply" in section, section
    assert "FAIL" not in section and "dormant" not in section.lower(), section
    assert "MODE=" not in section, section


@pytest.mark.parametrize(
    "text",
    [
        pytest.param("{not json\n", id="invalid_json"),
        pytest.param(json.dumps({"lane": {"land_mode": 5, "base_ref": BASE}}) + "\n", id="non_string_land_mode"),
        pytest.param(json.dumps({"lane": {"land_mode": ["local_merge"], "base_ref": BASE}}) + "\n", id="list_land_mode"),
        pytest.param(json.dumps({"lane": {"land_mode": "LOCAL_MERGE", "base_ref": BASE}}) + "\n", id="string_that_is_neither_pr_nor_local_merge"),
        pytest.param(json.dumps({"lane": {"land_mode": "", "base_ref": BASE}}) + "\n", id="empty_string_land_mode"),
    ],
)
def test_doctor_fails_closed_and_never_says_dormant_when_a_committed_manifest_cannot_be_read(tmp_path: Path, text: str) -> None:
    rig = Rig(tmp_path, install=False)
    commit_manifest_text(rig, text)
    section = doctor_section(rig)
    assert "FAIL: could not determine lane.land_mode" in section, section
    assert "dormant" not in section.lower() and "n/a" not in section, section


def test_doctor_fails_closed_and_never_says_dormant_when_the_repo_is_not_a_repo(tmp_path: Path) -> None:
    rig = Rig(tmp_path, install=False)
    elsewhere = tmp_path / "not-a-repo"
    elsewhere.mkdir()
    env = {**os.environ, "LANE_GUARD_REPO": str(elsewhere), "HOME": str(rig.home), "GIT_CEILING_DIRECTORIES": str(tmp_path)}
    section = gate_2c_section(subprocess.run(["bash", str(DOCTOR)], env=env, capture_output=True, text=True, check=False).stdout)
    assert "FAIL: could not determine lane.land_mode" in section, section
    assert "dormant" not in section.lower() and "n/a" not in section, section


def test_doctor_fails_closed_and_never_says_dormant_when_the_python_step_cannot_run(tmp_path: Path) -> None:
    rig = Rig(tmp_path, install=False)
    scripts = tmp_path / "scripts-copy"
    scripts.mkdir()
    (scripts / "enforcement_doctor.sh").write_text(DOCTOR.read_text())
    (scripts / "lane_reftx_install.py").write_text("")
    (scripts / "lane_reftx_audit.py").write_text("this is not python (\n")  # the import in the doctor's python step fails
    env = {**os.environ, "LANE_GUARD_REPO": str(rig.root), "HOME": str(rig.home)}
    section = gate_2c_section(subprocess.run(["bash", str(scripts / "enforcement_doctor.sh")], env=env, capture_output=True, text=True, check=False).stdout)
    assert "FAIL: could not determine lane.land_mode" in section, section
    assert "dormant" not in section.lower() and "n/a" not in section, section


# A land_door_gate.py stand-in that answers `_land_info` with a fixed arming and base, for the doctor states the real door
# cannot reach on a healthy repo (it follows the committed manifest the doctor reads, so the two cannot disagree).
DOOR_STUB = """import collections
_L = collections.namedtuple("L", "local_merge is_lane base_ref")
def _land_info(where):
    return _L({armed}, False, {base!r})
def _read_lane(root):
    return {{"land_mode": "local_merge"}} if {armed} else {{}}
"""


def run_doctor_copy(tmp: Path, rig: Rig, hooks: str, extra_env: "Dict[str, str] | None" = None) -> str:
    """The doctor copied beside the real audit and installer, with `hooks` deciding what sits at ../hooks/land_door_gate.py
    ("missing": no hooks dir; "syntax": not python; "raises": raises on import; "stub_*": a door that answers with a fixed
    arming and base)."""
    import shutil

    root = tmp / "doctor-copy"
    (root / "scripts").mkdir(parents=True)
    for name in ("enforcement_doctor.sh", "lane_reftx_install.py", "lane_reftx_audit.py"):
        shutil.copy(SCRIPTS / name, root / "scripts" / name)
    if hooks != "missing":
        (root / "hooks").mkdir()
        body = {
            "syntax": "this is not python (\n",
            "raises": "raise RuntimeError('the door module cannot be imported')\n",
            "stub_unarmed": DOOR_STUB.format(armed=False, base=""),
            "stub_armed": DOOR_STUB.format(armed=True, base=BASE),
            "stub_armed_other_base": DOOR_STUB.format(armed=True, base="work/some-other-base"),
            "stub_armed_no_base": DOOR_STUB.format(armed=True, base=""),
        }[hooks]
        (root / "hooks" / "land_door_gate.py").write_text(body)
    env = {**os.environ, "LANE_GUARD_REPO": str(rig.root), "HOME": str(rig.home), **(extra_env or {})}
    return gate_2c_section(subprocess.run(["bash", str(root / "scripts" / "enforcement_doctor.sh")], env=env, capture_output=True, text=True, check=False).stdout)


@pytest.mark.parametrize("hooks", ["missing", "syntax", "raises"])
@pytest.mark.parametrize("mode", ["pr", "local_merge"])
def test_doctor_fails_closed_when_the_land_door_module_is_missing_or_broken_and_the_audit_module_is_valid(tmp_path: Path, mode: str, hooks: str) -> None:
    """The door cannot be asked, so the doctor must not treat it as unarmed (and print dormant or check the guard): FAIL, not determined."""
    rig = Rig(tmp_path, mode=mode, install=False)
    section = run_doctor_copy(tmp_path, rig, hooks)
    assert "FAIL: could not determine lane.land_mode" in section, section
    assert "dormant" not in section.lower() and "n/a" not in section and "(local_merge)" not in section, section


def break_git_for_the_manifest_question(rig: Rig, how: str) -> None:
    """Make git unable to answer `is a manifest committed at HEAD?` while repo discovery still works."""
    if how == "unreadable_tree_object":
        tree = rig.out("rev-parse", "HEAD^{tree}")
        obj = rig.root / ".git" / "objects" / tree[:2] / tree[2:]
        assert obj.is_file()  # premise: a loose object
        obj.chmod(0o644)
        obj.unlink()
    elif how == "head_names_a_tree":
        (rig.root / ".git" / "refs" / "heads" / BASE).write_text(rig.out("rev-parse", "HEAD^{tree}") + "\n")  # HEAD resolves, to a tree not a commit
    elif how == "unborn_head":
        (rig.root / ".git" / "refs" / "heads" / BASE).unlink()  # HEAD still names the branch; the branch has no commit
    else:
        (rig.root / ".git" / "refs" / "heads" / BASE).write_text("1" * 40 + "\n")  # HEAD names a commit that is not in the object store
    ls_tree = rig.git("ls-tree", "HEAD", "--", ".claude/oversight/manifest.json", check=False)
    if how == "head_names_a_tree":
        # premise: ls-tree ANSWERS (it lists a tree's entries), so only the `rev-parse --verify -q HEAD^{commit}` step can see the breakage
        assert rig.git("rev-parse", "--verify", "-q", "HEAD^{commit}", check=False).returncode != 0
        assert ls_tree.returncode == 0
    else:
        assert ls_tree.returncode != 0  # premise: git cannot answer


@pytest.mark.parametrize("how", ["unreadable_tree_object", "head_names_a_missing_commit", "head_names_a_tree", "unborn_head"])
@pytest.mark.parametrize("mode", ["pr", "local_merge"])
def test_doctor_fails_undetermined_not_n_a_when_git_cannot_say_whether_a_manifest_is_committed(tmp_path: Path, mode: str, how: str) -> None:
    """A non-zero git that is not 'not found' is undetermined: never 'absent' (n/a) and never a split that blames what HEAD says."""
    rig = Rig(tmp_path, mode=mode, install=False)
    break_git_for_the_manifest_question(rig, how)
    section = doctor_section(rig)
    assert "FAIL: could not determine lane.land_mode" in section, section
    assert "n/a" not in section and "dormant" not in section.lower() and "FAIL: the land door is armed here" not in section, section
    assert "MODE=" not in section, section


def test_doctor_names_what_head_of_the_main_worktree_has_in_each_split_a_case(tmp_path: Path) -> None:
    """pr, no manifest and an unusable land_mode each read naturally; none reads 'says unreadable' or 'says no manifest'.
    With the real door only the unusable (not JSON) committed manifest reaches split_a, through the door's arm-only fallback
    to a checked-out copy; the pr and no-manifest states are reached with a door stand-in that is armed regardless."""
    want = {
        "split_head_pr_worktree_local_merge": ("but HEAD of the main worktree says pr;", "stub_armed"),
        "split_head_no_manifest_worktree_local_merge": ("but HEAD of the main worktree has no manifest;", "stub_armed"),
        "split_head_invalid_json_worktree_local_merge": ("but HEAD of the main worktree has no usable land_mode;", None),
    }
    for i, (name, (phrase, stub)) in enumerate(want.items()):
        (tmp_path / str(i)).mkdir()
        rig, where = PARITY_FIXTURES[name][0](tmp_path / str(i))
        if stub is None:
            section = doctor_section_from(rig, where)
        else:
            section = run_doctor_copy(tmp_path / str(i), rig, stub)
        assert doctor_class(section) == "fail-split-a" and phrase in section, (name, section)
        assert "says unreadable" not in section and "says no manifest" not in section and "has an unreadable manifest" not in section, (name, section)


def test_doctor_split_c_fails_when_the_door_is_not_armed_but_the_committed_manifest_says_local_merge(tmp_path: Path) -> None:
    """The door follows the committed manifest, so the two agree on a healthy repo (GH #nnnn); if they ever disagree (a door
    that is out of date, or a git call that failed in the door) the doctor FAILs naming it and still checks the guard."""
    rig = Rig(tmp_path)  # local_merge, hook installed
    section = run_doctor_copy(tmp_path, rig, "stub_unarmed")
    assert doctor_class(section) == "fail-split-c", section
    assert "the door arms from the manifest committed at HEAD of the main worktree" in section, section
    assert "land guard: ok" in section and "GH #nnnn" not in section, section  # the guard is still checked


@pytest.mark.parametrize("stub, door_says", [("stub_armed_other_base", "refs/heads/work/some-other-base"), ("stub_armed_no_base", "no base_ref (every branch ref)")])
def test_doctor_fails_when_the_door_guards_another_base_than_the_committed_manifest_names(tmp_path: Path, stub: str, door_says: str) -> None:
    """F1 of GH #nnnn: the door takes base_ref from the committed manifest; a door that guards another one is a FAIL naming both."""
    rig = Rig(tmp_path)
    section = run_doctor_copy(tmp_path, rig, stub)
    assert doctor_class(section) == "fail-split-base", section
    assert f"the land door guards {door_says} but the manifest committed at HEAD of the main worktree names {BASE_REF}" in section, section
    assert "land guard: ok" in section, section  # the guard is still checked


def test_doctor_does_not_fail_when_a_dirty_main_manifest_names_another_base(tmp_path: Path) -> None:
    """The real door ignores the dirty copy's base_ref and keeps guarding the committed one; the doctor agrees and only warns."""
    rig = Rig(tmp_path)
    rig.write_manifest("local_merge", "work/some-other-base")  # checked out, not committed
    section = doctor_section_from(rig, rig.root)
    assert doctor_class(section) == "check" and "FAIL" not in section and "land guard: ok" in section, section


@pytest.mark.parametrize("how", ["edited_back_to_pr", "deleted", "invalid_json"])
def test_doctor_warns_but_stays_armed_when_a_dirty_main_manifest_disagrees_with_committed_local_merge(tmp_path: Path, how: str) -> None:
    rig, where = PARITY_FIXTURES[f"head_local_merge_main_checkout_{how}"][0](tmp_path)
    section = doctor_section_from(rig, where)
    assert doctor_class(section) == "check" and "FAIL" not in section and "land guard: ok" in section, section
    assert "WARN: the manifest committed at HEAD of the main worktree says local_merge but the checked-out copy does not" in section, section
    assert "stays armed" in section, section


@pytest.mark.parametrize("name, want_class", [("split_head_pr_worktree_local_merge", "dormant"), ("split_head_no_manifest_worktree_local_merge", "n/a")])
def test_doctor_warns_but_stays_unarmed_when_an_uncommitted_manifest_says_local_merge(tmp_path: Path, name: str, want_class: str) -> None:
    rig, where = PARITY_FIXTURES[name][0](tmp_path)
    section = doctor_section_from(rig, where)
    assert doctor_class(section) == want_class and "FAIL" not in section, section
    assert "WARN: the checked-out manifest of the main worktree says local_merge but the manifest committed at HEAD of the main worktree does not" in section, section
    assert "is NOT armed here" in section, section


def test_doctor_prints_no_warn_when_the_checked_out_manifest_matches_the_committed_one(tmp_path: Path) -> None:
    for i, build in enumerate((fx_main_pr, fx_main_local_merge, fx_main_no_manifest)):
        (tmp_path / str(i)).mkdir()
        rig, where = build(tmp_path / str(i))
        assert "WARN" not in doctor_section_from(rig, where)


def test_doctor_warns_when_csa_no_land_door_is_set_whatever_the_manifests_say(tmp_path: Path) -> None:
    """The hook (land_door_gate.py) allows every command when it runs with CSA_NO_LAND_DOOR=1 (exactly '1'); the doctor shows that."""
    for i, mode in enumerate(("local_merge", "pr")):
        (tmp_path / str(i)).mkdir()
        rig = Rig(tmp_path / str(i), mode=mode)
        env = {**os.environ, "LANE_GUARD_REPO": str(rig.root), "HOME": str(rig.home)}
        env.pop("CSA_NO_LAND_DOOR", None)
        quiet = gate_2c_section(subprocess.run(["bash", str(DOCTOR)], env=env, capture_output=True, text=True, check=False).stdout)
        loud = gate_2c_section(subprocess.run(["bash", str(DOCTOR)], env={**env, "CSA_NO_LAND_DOOR": "1"}, capture_output=True, text=True, check=False).stdout)
        for not_exactly_one in ("0", "1 ", "10"):  # the door's lever is exactly "1": no WARN for anything else
            other = gate_2c_section(subprocess.run(["bash", str(DOCTOR)], env={**env, "CSA_NO_LAND_DOOR": not_exactly_one}, capture_output=True, text=True, check=False).stdout)
            assert "WARN" not in quiet and "WARN" not in other, (not_exactly_one, quiet, other)
        (line,) = [ln for ln in loud.splitlines() if "WARN" in ln]
        assert line.startswith("  WARN: CSA_NO_LAND_DOOR=1 is set in this environment;") and "whatever the manifests say" in line, line
        assert "allows every command" in line and "hooks/land_door_gate.py" in line, line
        assert line.endswith("; unset it so the door can arm") and "to arm the door" not in line, line
        assert loud.replace(line + "\n", "") == quiet, (loud, quiet)  # the lever adds the one line and changes nothing else


def test_doctor_fail_line_for_a_missing_hook_claims_only_what_is_true_today(rig: Rig) -> None:
    assert rig.run_install("uninstall").returncode == 0
    section = doctor_section(rig)
    (line,) = [ln for ln in section.splitlines() if "FAIL: the hook is missing or stale" in ln]
    assert "fix: lane.sh land-guard install (docs/runbooks/land_guard.md)" in line, line
    for gone in ("exit 30", "exits 30", "land-guard-missing", "Phase 1", "lane.sh land exit", "once the"):
        assert gone not in line, (gone, line)
    for gone in ("exit 30", "exits 30", "land-guard-missing"):
        assert gone not in DOCTOR.read_text(), gone  # nor anywhere else in the doctor


def doctor_class(section: str) -> str:
    if "n/a: no lane manifest is committed" in section:
        return "n/a"
    if "the guard is dormant here" in section:
        return "dormant"
    if "FAIL: the land door is armed here" in section:
        return "fail-split-a"
    if "FAIL: HEAD of the main worktree says local_merge but the land door is not armed here" in section:
        return "fail-split-c"
    if "FAIL: the land door guards " in section:
        return "fail-split-base"
    if "FAIL: could not determine lane.land_mode" in section:
        return "fail-undetermined"
    if "(local_merge)" in section and "FAIL: lane_reftx" not in section:
        return "check"
    return "unclassified"


def fx_main_no_manifest(tmp: Path) -> "tuple[Rig, Path]":
    rig = Rig(tmp, install=False)
    rig.git("rm", "-q", ".claude/oversight/manifest.json")
    rig.git("commit", "-q", "-m", "drop manifest")
    return rig, rig.root


def fx_main_invalid_json(tmp: Path) -> "tuple[Rig, Path]":
    rig = Rig(tmp, install=False)
    commit_manifest_text(rig, "{not json\n")
    return rig, rig.root


def fx_main_non_string_mode(tmp: Path) -> "tuple[Rig, Path]":
    rig = Rig(tmp, install=False)
    commit_manifest_text(rig, json.dumps({"lane": {"land_mode": 5, "base_ref": BASE}}) + "\n")
    return rig, rig.root


def fx_main_other_string_mode(tmp: Path) -> "tuple[Rig, Path]":
    rig = Rig(tmp, install=False)
    commit_manifest_text(rig, json.dumps({"lane": {"land_mode": "LOCAL_MERGE", "base_ref": BASE}}) + "\n")
    return rig, rig.root


def fx_main_pr(tmp: Path) -> "tuple[Rig, Path]":
    rig = Rig(tmp, mode="pr", install=False)
    return rig, rig.root


def fx_main_local_merge(tmp: Path) -> "tuple[Rig, Path]":
    rig = Rig(tmp)
    return rig, rig.root


def fx_split_head_no_manifest_worktree_local_merge(tmp: Path) -> "tuple[Rig, Path]":
    rig = Rig(tmp, install=False)
    rig.git("rm", "-q", "--cached", ".claude/oversight/manifest.json")
    rig.git("commit", "-q", "-m", "drop manifest from HEAD only")
    return rig, rig.root


def fx_split_head_pr_worktree_local_merge(tmp: Path) -> "tuple[Rig, Path]":
    rig = Rig(tmp, mode="pr", install=False)
    rig.write_manifest("local_merge", BASE)  # checked out, not committed
    return rig, rig.root


def fx_split_head_invalid_json_worktree_local_merge(tmp: Path) -> "tuple[Rig, Path]":
    rig = Rig(tmp, install=False)
    commit_manifest_text(rig, "{not json\n")
    rig.write_manifest("local_merge", BASE)  # checked out, not committed
    return rig, rig.root


def fx_split_main_pr_lane_local_merge(tmp: Path) -> "tuple[Rig, Path]":
    rig = Rig(tmp, install=False)
    lane = rig.lane("lane-a", commits=1)
    rig.write_manifest("pr", BASE, commit=True)
    return rig, lane


def fx_split_c(how: str):
    def build(tmp: Path) -> "tuple[Rig, Path]":
        rig = Rig(tmp, mode="pr", install=False)
        lane = rig.lane("lane-a", commits=1)  # branched before the flip: its manifest says pr
        rig.write_manifest("local_merge", BASE, commit=True)
        rig.install()  # the hook is healthy, so the split is the only finding
        manifest = rig.root / ".claude" / "oversight" / "manifest.json"
        if how == "edited_back_to_pr":
            rig.write_manifest("pr", BASE)
        elif how == "deleted":
            manifest.unlink()
        else:
            manifest.write_text("{not json\n")
        return rig, lane

    return build


# fixture id -> (builder, land door armed, mode committed at HEAD of the main worktree (None: absent or unreadable), the doctor's class)
# The door arms from the committed manifest (GH #nnnn): a checked-out copy that disagrees with it changes nothing but a WARN,
# except where the committed file is not JSON (the door's arm-only fallback to a checked-out copy: split_a).
PARITY_FIXTURES = {
    "no_manifest": (fx_main_no_manifest, False, None, "n/a"),
    "invalid_json": (fx_main_invalid_json, False, None, "fail-undetermined"),
    "non_string_land_mode": (fx_main_non_string_mode, False, "", "fail-undetermined"),
    "string_that_is_neither_pr_nor_local_merge": (fx_main_other_string_mode, False, "LOCAL_MERGE", "fail-undetermined"),
    "pr": (fx_main_pr, False, "pr", "dormant"),
    "local_merge": (fx_main_local_merge, True, "local_merge", "check"),
    "split_head_no_manifest_worktree_local_merge": (fx_split_head_no_manifest_worktree_local_merge, False, None, "n/a"),
    "split_head_pr_worktree_local_merge": (fx_split_head_pr_worktree_local_merge, False, "pr", "dormant"),
    "split_head_invalid_json_worktree_local_merge": (fx_split_head_invalid_json_worktree_local_merge, True, None, "fail-split-a"),
    "split_main_pr_lane_local_merge": (fx_split_main_pr_lane_local_merge, False, "pr", "dormant"),
    "head_local_merge_main_checkout_edited_back_to_pr": (fx_split_c("edited_back_to_pr"), True, "local_merge", "check"),
    "head_local_merge_main_checkout_deleted": (fx_split_c("deleted"), True, "local_merge", "check"),
    "head_local_merge_main_checkout_invalid_json": (fx_split_c("invalid_json"), True, "local_merge", "check"),
}


@pytest.mark.parametrize("fixture", list(PARITY_FIXTURES))
def test_doctor_class_agrees_with_the_land_door_and_the_committed_manifest(tmp_path: Path, fixture: str) -> None:
    """n/a and dormant only where the land door is not armed; where it is armed the doctor checks the guard or FAILs; an unreadable manifest FAILs."""
    import land_door_gate  # the hooks dir is on sys.path (conftest)

    sys.path.insert(0, str(SCRIPTS))
    try:
        import lane_reftx_audit as audit
    finally:
        sys.path.pop(0)
    build, want_armed, want_committed, want_class = PARITY_FIXTURES[fixture]
    rig, where = build(tmp_path)
    info = land_door_gate._land_info(str(where))
    armed = info is not None and info.local_merge
    repo = audit.locate(str(where))
    assert repo is not None
    committed = audit.committed_manifest(repo)
    section = doctor_section_from(rig, where)
    got = doctor_class(section)
    assert (armed, committed.mode if committed is not None else None, got) == (want_armed, want_committed, want_class), section
    # the rules, independent of the table
    committed_local_merge = committed is not None and committed.mode == "local_merge"
    head_has_manifest = rig.git("cat-file", "-e", "HEAD:.claude/oversight/manifest.json", cwd=Path(repo.main), check=False).returncode == 0
    committed_unreadable = head_has_manifest and (committed is None or committed.mode not in ("pr", "local_merge"))
    if not head_has_manifest:
        assert got == "n/a", section  # nothing committed: not applicable, whatever a checked-out file says
    if got in ("n/a", "dormant"):
        assert not armed and not committed_local_merge, section
    if committed_local_merge:
        # the door and the audit read one manifest: armed, the guard is checked, nothing to FAIL on a healthy hook
        assert armed and got == "check" and "FAIL" not in section and "land guard: ok" in section, section
    if armed and not committed_local_merge:
        # only the door's arm-only fallback to a checked-out copy, when the committed file cannot be used
        assert committed_unreadable and got == "fail-split-a" and "FAIL" in section, section
    assert got != "fail-split-c" and got != "fail-split-base", section  # a healthy door never disagrees with the audit
    if committed_unreadable:
        assert got in ("fail-undetermined", "fail-split-a"), section


# GH #nnnn: the doctor clears the caller's git repo-location variables before it asks the land door and before it
# resolves the default repo (the audit and the installer already pass git an allowlisted environment).

GIT_REPO_LOCATION_VARS = (
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_COMMON_DIR",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_NAMESPACE",
    "GIT_CEILING_DIRECTORIES",
    "GIT_DISCOVERY_ACROSS_FILESYSTEM",
    "GIT_PREFIX",
)


def doctor_section_in_env(rig: Rig, cwd: Path, hostile: "Dict[str, str] | None" = None) -> str:
    """The gate 2c section with the doctor run from `cwd`, no LANE_GUARD_REPO, no inherited git repo-location variable
    except the `hostile` ones (the clean run is the same call with none)."""
    env = {k: v for k, v in os.environ.items() if k != "LANE_GUARD_REPO" and k not in GIT_REPO_LOCATION_VARS}
    proc = subprocess.run(["bash", str(DOCTOR)], cwd=str(cwd), env={**env, "HOME": str(rig.home), **(hostile or {})}, capture_output=True, text=True, check=False)
    return gate_2c_section(proc.stdout)


def hostile_repo_location(other: Rig) -> Dict[str, Dict[str, str]]:
    """Inherited variables that point git at `other`, a second unrelated repo."""
    other_git = str(other.root / ".git")
    return {
        "git_dir": {"GIT_DIR": other_git},
        "git_dir_and_work_tree": {"GIT_DIR": other_git, "GIT_WORK_TREE": str(other.root)},
        "git_common_dir": {"GIT_COMMON_DIR": other_git},
    }


# case -> (builder of the main repo, mode the unrelated repo says, the class both a clean and a hostile run must give)
HOSTILE_ENV_CASES = {
    "head_pr_checkout_local_merge": (fx_split_head_pr_worktree_local_merge, "local_merge", "dormant"),
    "head_no_manifest_checkout_local_merge": (fx_split_head_no_manifest_worktree_local_merge, "local_merge", "n/a"),
    "head_invalid_json_checkout_local_merge": (fx_split_head_invalid_json_worktree_local_merge, "pr", "fail-split-a"),
    "head_local_merge_while_the_other_repo_says_pr": (fx_main_local_merge, "pr", "check"),
    "pr_everywhere_while_the_other_repo_says_local_merge": (fx_main_pr, "local_merge", "dormant"),
}


@pytest.mark.parametrize("hostile_name", ["git_dir", "git_dir_and_work_tree", "git_common_dir"])
@pytest.mark.parametrize("case", list(HOSTILE_ENV_CASES))
def test_doctor_gives_the_same_class_from_a_lane_whatever_git_repo_location_variables_it_inherited(tmp_path: Path, case: str, hostile_name: str) -> None:
    """GH #nnnn: a GIT_DIR / GIT_WORK_TREE / GIT_COMMON_DIR that points at another repo must not change which repo the land door
    reads (the door reads the committed manifest of the repo it is asked about; an inherited GIT_DIR must not swap it for the
    other repo's, which would turn `check` into `dormant` or a FAIL into `n/a`)."""
    build, other_mode, want_class = HOSTILE_ENV_CASES[case]
    (tmp_path / "main").mkdir()
    rig, _ = build(tmp_path / "main")
    lane = rig.lane("lane-a", commits=0)  # a real `git worktree add` from this subprocess; branched at HEAD of the main worktree
    (tmp_path / "other").mkdir()
    other = Rig(tmp_path / "other", mode=other_mode, install=False)
    clean = doctor_section_in_env(rig, lane)
    assert doctor_class(clean) == want_class, clean  # premise: the clean run gives the class the case is about
    hostile = doctor_section_in_env(rig, lane, hostile_repo_location(other)[hostile_name])
    assert doctor_class(hostile) == want_class, hostile
    assert "dormant" not in hostile.lower() or want_class == "dormant", hostile
    assert "n/a" not in hostile or want_class == "n/a", hostile
    assert hostile == clean, (hostile, clean)


@pytest.mark.parametrize("how", ["git_dir_from_a_subdirectory", "git_dir_and_work_tree_from_a_lane", "ceiling_directories_from_a_subdirectory"])
def test_doctor_default_guard_repo_is_the_repo_of_the_current_directory_whatever_git_repo_location_variables_it_inherited(tmp_path: Path, how: str) -> None:
    """GH #nnnn: with LANE_GUARD_REPO unset the doctor checks the repo of the current directory, never the GIT_DIR repo (a GIT_DIR
    makes git call the current directory the top level, GIT_WORK_TREE makes it the other repo, GIT_CEILING_DIRECTORIES can hide the repo)."""
    (tmp_path / "main").mkdir()
    rig = Rig(tmp_path / "main")  # local_merge, hook installed: the check class
    (tmp_path / "other").mkdir()
    other = Rig(tmp_path / "other", mode="pr", install=False)
    if how == "git_dir_and_work_tree_from_a_lane":
        cwd = rig.lane("lane-a", commits=0)
        hostile = hostile_repo_location(other)["git_dir_and_work_tree"]
    else:
        cwd = rig.root / "sub"
        cwd.mkdir()
        hostile = {"GIT_DIR": str(other.root / ".git")} if how == "git_dir_from_a_subdirectory" else {"GIT_CEILING_DIRECTORIES": str(rig.root)}
    want_repo = cwd if how == "git_dir_and_work_tree_from_a_lane" else rig.root
    clean = doctor_section_in_env(rig, cwd)
    assert f"repo: {want_repo.resolve()} (local_merge)" in clean, clean  # premise
    got = doctor_section_in_env(rig, cwd, hostile)
    assert f"repo: {want_repo.resolve()} (local_merge)" in got, got
    assert "not inside a git repo" not in got and str(other.root) not in got, got
    assert got == clean, (got, clean)


def test_doctor_names_every_git_repo_location_variable_it_clears() -> None:
    text = DOCTOR.read_text()
    for var in GIT_REPO_LOCATION_VARS:
        assert f"-u {var} " in text or f"-u {var}\n" in text, var
    assert "GH #nnnn" in text


# ------------------------------------------------------------------------- the lane.sh token library


def test_token_lib_update_ref_takes_the_repo_and_the_reflog_message(rig: Rig) -> None:
    rig.lane("lane-a", commits=1)
    head, new = rig.tip, rig.land_commit("lane-a")
    script = f"""
set -u
. '{SCRIPTS / "lane_reftx_token.sh"}'
reftx_token_write '{rig.common}' 77 '{rig.base_ref}' '{head}' '{new}'
reftx_update_ref '{rig.base_ref}' '{new}' '{head}' '{rig.root}' 'lane land #77'
rc=$?
reftx_token_clear '{rig.common}'
exit $rc
"""
    proc = subprocess.run(["bash", "-c", script], cwd=str(rig.tmp), env=rig.env, capture_output=True, text=True, check=False)
    assert proc.returncode == 0, proc.stderr
    assert rig.tip == new and not (rig.common / "lane-land-token").exists()
    assert "lane land #77" in rig.out("reflog", "-1", BASE_REF, "--format=%gs")
    assert rig.log_rows()[-1]["rule"] == "land" and rig.log_rows()[-1]["issue"] == "77"


def test_c_unparseable_line_before_a_later_routine_install_row_is_log_corrupt_not_cleared(rig: Rig) -> None:
    """Item 9: damage before the candidate E makes the state `corrupt`; a plain install clears none of it."""
    first = baseline(rig)
    rig.install()
    assert [r["kind"] for r in rig.log_rows()] == ["install", "install"]
    lines = rig.log_path.read_text().splitlines()
    lines[0] = "not json at all"
    rig.log_path.write_text("\n".join(lines) + "\n")
    before = rig.log_bytes()
    proc = rig.audit()
    assert proc.returncode == 1 and "LOG CORRUPT" in proc.stdout
    out = rig.install().stdout
    assert rig.log_bytes() == before and baseline(rig) == first
    assert "LOG CORRUPT" in out and "cleared by the install" not in out
    again = rig.audit()
    assert again.returncode == 1 and "LOG CORRUPT" in again.stdout
    assert_cleared_by_rebaseline(rig)


def test_install_writes_the_history_row_before_the_atomic_shim_rename_and_a_midway_failure_recovers(tmp_path: Path) -> None:
    """Item 8: row first, shim rename last.  A failure between them fails closed and a plain re-install recovers."""
    rig = Rig(tmp_path, install=False)
    code = (
        "import os, sys\n"
        f"sys.path.insert(0, {str(SCRIPTS)!r})\n"
        "import lane_reftx_install as inst\n"
        "real = os.replace\n"
        "def failing(src, dst, *a, **k):\n"
        "    if str(dst).endswith('/reference-transaction'):\n"
        "        raise OSError('injected: rename failed')\n"
        "    return real(src, dst, *a, **k)\n"
        "os.replace = failing\n"
        f"sys.exit(inst.main(['--repo', {str(rig.root)!r}, 'install']))\n"
    )
    proc = subprocess.run([sys.executable, "-I", "-c", code], env=rig.env, capture_output=True, text=True, check=False)
    assert proc.returncode == 1 and "injected" in proc.stderr
    assert not rig.shim.exists()
    rows = rig.log_rows()
    assert [r["kind"] for r in rows] == ["install"], "the row is written BEFORE the shim rename"
    first = str(rows[0]["baseline"])
    # With no shim there is no guard: a base move now is unobserved and must stay flagged after the recovery.
    assert rig.commit("a.txt").returncode == 0
    recovered = rig.run_install("install")
    assert recovered.returncode == 0, recovered.stdout + recovered.stderr
    assert rig.bake()["BASELINE"] == first
    audit = rig.audit()
    assert audit.returncode == 1 and "UNOBSERVED BASE MOVE" in audit.stdout
    assert_cleared_by_rebaseline(rig)


def test_f_double_fault_corrupt_bake_and_unparseable_new_epoch_row_refuses_instead_of_forgiving(rig: Rig) -> None:
    """Build decision 4: OLD from LAST with a damaged log is case 5, not a roll."""
    assert roll(rig, "work/next").returncode == 0
    rig.git("checkout", "-q", BASE)
    rows = rig.log_path.read_text().splitlines()
    assert [json.loads(r)["ref"] for r in rows] == [BASE_REF, "refs/heads/work/next"]
    rows[1] = "not json at all"
    rig.log_path.write_text("\n".join(rows) + "\n")
    rig.rebake(BASE="")
    rig.git("checkout", "-q", "work/next")
    before = rig.log_bytes()
    proc = rig.run_install("install")
    assert proc.returncode == 1 and "no recoverable baseline" in proc.stderr
    assert "BASE changed" not in proc.stdout and rig.log_bytes() == before
    cleared = rig.run_install("install", "--rebaseline")
    assert cleared.returncode == 0 and "REBASELINED" in cleared.stdout
    assert rig.audit().returncode == 0


# ------------------------------------------------- round-1 minors M1 and M3


def test_local_merge_to_pr_and_back_keeps_the_old_baseline_says_so_and_flags_the_moves_made_while_off(rig: Rig) -> None:
    """M1: a pr install writes no row, so the way back reuses the old baseline: fail closed, and say it."""
    first = baseline(rig)
    assert "re-enabled after a pr-mode period" not in rig.install().stdout  # the pair: a plain re-install
    rig.write_manifest("pr", BASE, commit=True)
    assert rig.install().returncode == 0 and rig.bake()["MODE"] == "pr"
    rig.lane("lane-a", commits=2)
    rig.git("update-ref", BASE_REF, "lane-a")  # a pr-mode repo has no guard: allowed
    rig.write_manifest("local_merge", BASE, commit=True)
    out = rig.install().stdout
    assert rig.bake()["MODE"] == "local_merge" and baseline(rig) == first
    assert "re-enabled after a pr-mode period" in out and "--rebaseline" in out
    audit = flagged(rig)
    assert audit.returncode == 1 and "UNOBSERVED BASE MOVE" in audit.stdout
    assert_cleared_by_rebaseline(rig)


UNINSTALL_CORRUPTIONS = {
    "MODE garbage": {"MODE": "banana"},
    "BASE empty": {"BASE": ""},
    "PY_BIN gone": {"PY_BIN": "/nonexistent/python3"},
    "BASELINE not hex": {"BASELINE": "xyz"},
    "GUARD_SHA256 not hex": {"GUARD_SHA256": "zz"},
}


@pytest.mark.parametrize("name", sorted(UNINSTALL_CORRUPTIONS))
def test_uninstall_over_a_corrupt_shim_still_writes_the_window_marker(rig: Rig, name: str) -> None:
    """M3: the uninstall row is written for a corrupt shim too, so the window is marked."""
    first = baseline(rig)
    rig.rebake(**UNINSTALL_CORRUPTIONS[name])
    assert rig.run_install("uninstall").returncode == 0 and not rig.shim.exists()
    assert rig.log_rows()[-1]["kind"] == "uninstall" and rig.log_rows()[-1]["ref"] == BASE_REF
    skipped_move(rig)
    rig.git("update-ref", BASE_REF, "lane-a")
    rig.install()
    assert baseline(rig) == first
    audit = flagged(rig)
    assert audit.returncode == 1 and "UNINSTALLED WINDOW" in audit.stdout and "UNOBSERVED BASE MOVE" in audit.stdout
    assert_cleared_by_rebaseline(rig)


def test_uninstall_with_the_guard_file_deleted_writes_the_marker_and_a_pr_shim_writes_none(tmp_path: Path) -> None:
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    rig = Rig(tmp_path / "a")
    (rig.hooks / "lane_reftx_guard.py").unlink()
    assert rig.run_install("uninstall").returncode == 0
    assert rig.log_rows()[-1]["kind"] == "uninstall"
    pr = Rig(tmp_path / "b", mode="pr", name="prrepo")
    assert pr.run_install("uninstall").returncode == 0 and pr.log_rows() == []


def test_uninstall_over_a_corrupt_shim_with_no_log_writes_nothing_and_still_uninstalls(rig: Rig) -> None:
    rig.log_path.unlink()
    rig.rebake(MODE="banana")
    assert rig.run_install("uninstall").returncode == 0
    assert not rig.shim.exists() and not rig.log_path.exists()


# ------------------------------------------------- build revision 6.3: `clear-refused` and the status line


def seed_record(rig: Rig, count: int = 1) -> Path:
    tree = rig.out("rev-parse", f"{rig.tip}^{{tree}}")
    record = rig.common / "lane-refused-trees"
    rows = [{"v": 1, "t": "2026-10-24T00:00:00Z", "ref": BASE_REF, "target": tree, "tree": f"{i:040x}"} for i in range(count)]
    record.write_text("".join(json.dumps(r) + "\n" for r in rows))
    os.chmod(record, 0o600)
    return record


def test_clear_refused_with_nothing_recorded_is_a_clean_no_op(rig: Rig) -> None:
    proc = rig.run_install("clear-refused")
    assert proc.returncode == 0 and "nothing to clear" in proc.stdout


def test_status_reports_the_recorded_refused_trees_and_names_the_clearing_command(rig: Rig) -> None:
    assert "refused trees recorded" not in rig.status().stdout
    seed_record(rig, 2)
    out = rig.status()
    assert out.returncode == 0 and "refused trees recorded: 2" in out.stdout and "clear-refused" in out.stdout


def test_clear_refused_is_refused_while_the_base_worktree_has_staged_or_modified_tracked_files(rig: Rig) -> None:
    record = seed_record(rig)
    kept = record.read_bytes()
    (rig.root / "README").write_text("changed\n")  # a modified tracked file
    proc = rig.run_install("clear-refused")
    assert proc.returncode == 1 and "NOT cleared" in proc.stdout and "README" in proc.stdout
    rig.git("add", "README")  # now staged
    proc = rig.run_install("clear-refused")
    assert proc.returncode == 1 and "NOT cleared" in proc.stdout
    assert record.read_bytes() == kept and list(rig.common.glob("lane-refused-trees.cleared.*")) == []
    rig.git("restore", "--source=HEAD", "--staged", "--worktree", "--", "README")
    proc = rig.run_install("clear-refused")  # the pair: restored, so it clears
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert not record.exists() and len(list(rig.common.glob("lane-refused-trees.cleared.*"))) == 1


def test_clear_refused_keeps_every_earlier_archive_and_warns_about_untracked_files(rig: Rig) -> None:
    seed_record(rig)
    assert rig.run_install("clear-refused").returncode == 0
    seed_record(rig, 2)
    (rig.root / "lane-new-file.txt").write_text("a lane's new file\n")
    proc = rig.run_install("clear-refused")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "untracked" in proc.stdout and "lane-new-file.txt" in proc.stdout and (rig.root / "lane-new-file.txt").exists()  # warned, never deleted
    assert len(list(rig.common.glob("lane-refused-trees.cleared.*"))) == 2


def test_clear_refused_reads_the_worktree_that_holds_the_base_even_from_a_lane(rig: Rig) -> None:
    lane = rig.lane("lane-b", commits=1)
    seed_record(rig)
    (rig.root / "README").write_text("changed\n")
    proc = subprocess.run(
        [sys.executable, "-I", str(SCRIPTS / "lane_reftx_install.py"), "--repo", str(lane), "clear-refused"],
        env=rig.env, capture_output=True, text=True, check=False,
    )
    assert proc.returncode == 1 and "NOT cleared" in proc.stdout, proc.stdout + proc.stderr
