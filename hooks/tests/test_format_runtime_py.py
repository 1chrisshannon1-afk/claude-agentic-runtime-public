"""Tests for hooks/format_runtime_py.py (Product GH #nnnn).

Black-box: each test builds a throwaway runtime root (a real ``git init``-ed temp
dir, pointed at by ``CLAUDE_DIR``), writes real files, and runs the hook as a
subprocess with a real ``ruff``. The intended behavior (spec: the hook's module
docstring and docs/subsystems/format-runtime-py.md) is that ONLY an unignored
``.py`` file whose realpath is inside the runtime root is formatted, and that the
hook exits 0 and prints nothing in every other case, including garbage input.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

HOOK = Path(__file__).resolve().parent.parent / "format_runtime_py.py"

pytestmark = pytest.mark.skipif(
    shutil.which("ruff") is None or shutil.which("git") is None,
    reason="needs ruff and git on PATH",
)

UNFORMATTED = "x = {  'a':1,'b' :2 }\n"
DOUBLE_QUOTED = 'x = {"a": 1, "b": 2}\n'  # ruff's default output for UNFORMATTED
SINGLE_QUOTED = "x = {'a': 1, 'b': 2}\n"  # output when the root's config says single


def _git(root: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(root), *args],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


@pytest.fixture()
def root(tmp_path: Path) -> Path:
    """A git-initialised temp runtime root with its own ruff config."""
    r = (tmp_path / "runtime").resolve()
    r.mkdir()
    _git(r, "init", "-q")
    (r / "pyproject.toml").write_text(
        "[tool.ruff]\n"
        'extend-exclude = ["vendored/"]\n'
        "[tool.ruff.format]\n"
        'quote-style = "single"\n'
        'exclude = ["deferred.py"]\n'
    )
    (r / ".gitignore").write_text("ignored.py\nscratch/\n")
    return r


def run_hook(
    root: Path,
    file_path: str | None = None,
    *,
    stdin: str | None = None,
    env_extra: dict[str, str] | None = None,
    path: str | None = None,
) -> subprocess.CompletedProcess:
    payload = stdin
    if payload is None:
        payload = json.dumps({"tool_name": "Write", "tool_input": {"file_path": file_path}})
    env = {k: v for k, v in os.environ.items() if not k.startswith("CSA_")}
    env["CLAUDE_DIR"] = str(root)
    if path is not None:
        env["PATH"] = path
    env.update(env_extra or {})
    return subprocess.run(
        [sys.executable, str(HOOK)],
        input=payload,
        capture_output=True,
        text=True,
        env=env,
        cwd=str(root),
        timeout=60,
    )


def _assert_quiet_ok(proc: subprocess.CompletedProcess) -> None:
    assert proc.returncode == 0
    assert proc.stdout == ""


def test_unformatted_py_in_root_is_formatted_with_root_config(root: Path) -> None:
    f = root / "hooks" / "sample.py"
    f.parent.mkdir()
    f.write_text(UNFORMATTED)
    proc = run_hook(root, str(f))
    _assert_quiet_ok(proc)
    # Single quotes prove ruff picked up the root's pyproject.toml (it finds its config by
    # walking up from the file's own directory, not from the hook's cwd).
    assert f.read_text() == SINGLE_QUOTED


def test_formatting_is_idempotent(root: Path) -> None:
    f = root / "a.py"
    f.write_text(UNFORMATTED)
    run_hook(root, str(f))
    once = f.read_text()
    _assert_quiet_ok(run_hook(root, str(f)))
    assert f.read_text() == once


def test_py_outside_root_is_untouched(root: Path, tmp_path: Path) -> None:
    outside = tmp_path / "product_repo" / "app.py"
    outside.parent.mkdir()
    outside.write_text(UNFORMATTED)
    _assert_quiet_ok(run_hook(root, str(outside)))
    assert outside.read_text() == UNFORMATTED


def test_sibling_dir_sharing_root_name_prefix_is_untouched(root: Path) -> None:
    # "<root>-other" shares a string prefix with the root but is not inside it.
    sibling = Path(str(root) + "-other")
    sibling.mkdir()
    f = sibling / "a.py"
    f.write_text(UNFORMATTED)
    _assert_quiet_ok(run_hook(root, str(f)))
    assert f.read_text() == UNFORMATTED


def test_non_py_file_is_untouched(root: Path) -> None:
    f = root / "notes.md"
    f.write_text(UNFORMATTED)
    j = root / "data.json"
    j.write_text('{  "a":1 }')
    _assert_quiet_ok(run_hook(root, str(f)))
    _assert_quiet_ok(run_hook(root, str(j)))
    assert f.read_text() == UNFORMATTED
    assert j.read_text() == '{  "a":1 }'


@pytest.mark.parametrize(
    "rel",
    [
        ".claude/worktrees/wf_1/hooks/a.py",
        ".mirror/clone/a.py",
        ".venv/lib/a.py",
        ".venv-test/lib/a.py",
        "tools/node_modules/pkg/a.py",
    ],
)
def test_excluded_directories_are_untouched(root: Path, rel: str) -> None:
    f = root / rel
    f.parent.mkdir(parents=True)
    f.write_text(UNFORMATTED)
    _assert_quiet_ok(run_hook(root, str(f)))
    assert f.read_text() == UNFORMATTED


def test_gitignored_file_is_untouched(root: Path) -> None:
    f = root / "ignored.py"
    f.write_text(UNFORMATTED)
    d = root / "scratch" / "b.py"
    d.parent.mkdir()
    d.write_text(UNFORMATTED)
    _assert_quiet_ok(run_hook(root, str(f)))
    _assert_quiet_ok(run_hook(root, str(d)))
    assert f.read_text() == UNFORMATTED
    assert d.read_text() == UNFORMATTED


def test_root_that_is_not_a_git_repo_is_untouched(tmp_path: Path) -> None:
    # Tracking state cannot be established, so the hook declines to rewrite.
    r = (tmp_path / "plain").resolve()
    r.mkdir()
    f = r / "a.py"
    f.write_text(UNFORMATTED)
    _assert_quiet_ok(run_hook(r, str(f), env_extra={"GIT_CEILING_DIRECTORIES": str(tmp_path)}))
    assert f.read_text() == UNFORMATTED


@pytest.mark.parametrize("stdin", ["", "not json", "[1,2]", "null", "{}", '{"tool_input": 3}'])
def test_malformed_or_empty_stdin_exits_zero(root: Path, stdin: str) -> None:
    _assert_quiet_ok(run_hook(root, stdin=stdin))


@pytest.mark.parametrize("file_path", [None, 7, "", "/nonexistent/dir/a.py"])
def test_bad_file_path_values_exit_zero(root: Path, file_path: object) -> None:
    payload = json.dumps({"tool_input": {"file_path": file_path}})
    _assert_quiet_ok(run_hook(root, stdin=payload))


def test_disable_hooks_env_makes_no_change(root: Path) -> None:
    f = root / "a.py"
    f.write_text(UNFORMATTED)
    _assert_quiet_ok(run_hook(root, str(f), env_extra={"CSA_DISABLE_HOOKS": "1"}))
    assert f.read_text() == UNFORMATTED
    # Recoverable: with the switch off again the same file does get formatted.
    _assert_quiet_ok(run_hook(root, str(f)))
    assert f.read_text() == SINGLE_QUOTED


def test_missing_ruff_exits_zero_with_no_change(root: Path, tmp_path: Path) -> None:
    f = root / "a.py"
    f.write_text(UNFORMATTED)
    bindir = tmp_path / "bin_without_ruff"
    bindir.mkdir()
    (bindir / "git").symlink_to(shutil.which("git"))  # git present, ruff absent
    proc = run_hook(root, str(f), path=str(bindir))
    _assert_quiet_ok(proc)
    assert f.read_text() == UNFORMATTED


def test_symlink_inside_root_pointing_outside_is_untouched(root: Path, tmp_path: Path) -> None:
    target = tmp_path / "elsewhere" / "real.py"
    target.parent.mkdir()
    target.write_text(UNFORMATTED)
    link = root / "link.py"
    link.symlink_to(target)
    _assert_quiet_ok(run_hook(root, str(link)))
    assert target.read_text() == UNFORMATTED


def test_symlink_inside_root_pointing_inside_formats_the_real_file(root: Path) -> None:
    real = root / "real.py"
    real.write_text(UNFORMATTED)
    link = root / "alias.py"
    link.symlink_to(real)
    _assert_quiet_ok(run_hook(root, str(link)))
    assert real.read_text() == SINGLE_QUOTED
    assert link.is_symlink()


def test_default_style_without_root_config(tmp_path: Path) -> None:
    r = (tmp_path / "noconf").resolve()
    r.mkdir()
    _git(r, "init", "-q")
    f = r / "a.py"
    f.write_text(UNFORMATTED)
    # A user-level ruff config (~/.config/ruff) must not leak into the expectation.
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    env = {"HOME": str(fake_home), "XDG_CONFIG_HOME": str(fake_home / ".config")}
    _assert_quiet_ok(run_hook(r, str(f), env_extra=env))
    assert f.read_text() == DOUBLE_QUOTED


def test_format_exclude_list_file_is_untouched(root: Path) -> None:
    # [tool.ruff.format] exclude = ["deferred.py"]: formatting is deferred for it.
    f = root / "deferred.py"
    f.write_text(UNFORMATTED)
    _assert_quiet_ok(run_hook(root, str(f)))
    assert f.read_text() == UNFORMATTED


def test_extend_exclude_file_is_untouched(root: Path) -> None:
    # [tool.ruff] extend-exclude = ["vendored/"].
    f = root / "vendored" / "lib.py"
    f.parent.mkdir()
    f.write_text(UNFORMATTED)
    _assert_quiet_ok(run_hook(root, str(f)))
    assert f.read_text() == UNFORMATTED


def test_non_excluded_file_is_still_formatted_next_to_excluded_ones(root: Path) -> None:
    (root / "deferred.py").write_text(UNFORMATTED)
    f = root / "other.py"
    f.write_text(UNFORMATTED)
    _assert_quiet_ok(run_hook(root, str(f)))
    assert f.read_text() == SINGLE_QUOTED
    assert (root / "deferred.py").read_text() == UNFORMATTED


def test_dotdot_traversal_out_of_root_is_untouched(root: Path, tmp_path: Path) -> None:
    outside = tmp_path / "product" / "a.py"
    outside.parent.mkdir()
    outside.write_text(UNFORMATTED)
    sneaky = f"{root}/hooks/../../product/a.py"
    _assert_quiet_ok(run_hook(root, sneaky))
    assert outside.read_text() == UNFORMATTED
    assert H.target_for(sneaky, str(root)) is None


def test_dotdot_traversal_staying_inside_root_is_formatted(root: Path) -> None:
    (root / "hooks").mkdir()
    f = root / "a.py"
    f.write_text(UNFORMATTED)
    _assert_quiet_ok(run_hook(root, f"{root}/hooks/../a.py"))
    assert f.read_text() == SINGLE_QUOTED


def test_root_inside_a_larger_repo_is_not_a_toplevel_and_is_untouched(tmp_path: Path) -> None:
    # CLAUDE_DIR pointing at a subdirectory of some other repo formats nothing.
    outer = (tmp_path / "outer").resolve()
    outer.mkdir()
    _git(outer, "init", "-q")
    sub = outer / "sub"
    sub.mkdir()
    f = sub / "a.py"
    f.write_text(UNFORMATTED)
    _assert_quiet_ok(run_hook(sub, str(f)))
    assert f.read_text() == UNFORMATTED
    # Recoverable: the same file IS formatted when the repo top level is the root.
    _assert_quiet_ok(run_hook(outer, str(f)))
    assert f.read_text() == DOUBLE_QUOTED


# ---------------------------------------------------------------------------
# Scope layer in isolation. The git check-ignore step also refuses paths outside
# the root (git errors out), so the subprocess tests above pass even if the
# path-scope check alone were broken. These call target_for() directly so the
# scope check is the only thing under test.
# ---------------------------------------------------------------------------

sys.path.insert(0, str(HOOK.parent))
import format_runtime_py as H  # noqa: E402


def test_target_for_accepts_py_inside_root(root: Path) -> None:
    f = root / "hooks" / "a.py"
    f.parent.mkdir()
    f.write_text("x = 1\n")
    assert H.target_for(str(f), str(root)) == str(f)


def test_target_for_rejects_py_outside_root(root: Path, tmp_path: Path) -> None:
    f = tmp_path / "product" / "a.py"
    f.parent.mkdir()
    f.write_text("x = 1\n")
    assert H.target_for(str(f), str(root)) is None


def test_target_for_rejects_sibling_with_shared_name_prefix(root: Path) -> None:
    sibling = Path(str(root) + "-other")
    sibling.mkdir()
    f = sibling / "a.py"
    f.write_text("x = 1\n")
    assert H.target_for(str(f), str(root)) is None


def test_target_for_rejects_symlink_escaping_root(root: Path, tmp_path: Path) -> None:
    target = tmp_path / "elsewhere" / "real.py"
    target.parent.mkdir()
    target.write_text("x = 1\n")
    link = root / "link.py"
    link.symlink_to(target)
    assert H.target_for(str(link), str(root)) is None


def test_target_for_rejects_non_py_and_missing(root: Path) -> None:
    md = root / "a.md"
    md.write_text("x\n")
    assert H.target_for(str(md), str(root)) is None
    assert H.target_for(str(root / "missing.py"), str(root)) is None
    assert H.target_for("", str(root)) is None
