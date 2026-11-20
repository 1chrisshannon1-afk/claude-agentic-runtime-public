#!/usr/bin/env python3
"""format_runtime_py -- PostToolUse formatter for the runtime's own Python files.

Product GH #nnnn. ``CLAUDE.md`` section 2 says "do not run formatters by hand;
the PostToolUse format hook owns formatting", but no Python format hook was
ever registered, so runtime ``.py`` files were never formatted. This is that
hook's script (registration is a ``settings.json`` entry, see
``docs/subsystems/format-runtime-py.md``; until it is added this file does
nothing).

Contract
--------
Event: PostToolUse, matcher ``Write|Edit|MultiEdit``. Reads the hook JSON on
stdin and takes ``tool_input.file_path``. After a write it runs
``ruff format --quiet --force-exclude <file>`` (cwd = the runtime root; ruff
itself finds its config by walking up from the file, which lands on the root's
``pyproject.toml``). ``--force-exclude`` makes ruff honour that config's
``extend-exclude`` and ``[tool.ruff.format] exclude`` even for an explicitly
passed path, the same as ``.pre-commit-config.yaml``'s ruff-format hook, so files
whose formatting is deferred to a dedicated pass (operator decision 2026-10-12)
and vendored ``skills/synced/`` code are skipped. It acts ONLY when ALL hold:

  * the file's REALPATH ends in ``.py``;
  * the realpath lies inside the runtime root -- ``$CLAUDE_DIR`` or
    ``~/.claude``, itself realpath'd -- so a file in a product repo, or a
    symlink inside the root that points out of it, is never touched;
  * no path component (relative to the root) is a worktree checkout
    (``.claude/worktrees/``), ``.mirror``, ``.venv*`` or ``node_modules``;
  * the root is itself a git work-tree top level (``git -C <root> rev-parse
    --show-toplevel`` equals the root), so a stray ``CLAUDE_DIR`` pointing into
    some other repo's subdirectory formats nothing;
  * ``git -C <root> check-ignore -q`` says the file is NOT ignored (exit 1).
    Any other answer (ignored, not a git repo, git missing) means skip: we do
    not rewrite a file whose ignore state we cannot establish;
  * ``CSA_DISABLE_HOOKS`` is not ``1``, and ``ruff`` is on PATH.

Fail open: it ALWAYS exits 0, never raises, never prints, runs ruff with an
argv list (no shell) under a timeout. A formatting outage must never wedge an
edit. Formatting an existing file is a pure rewrite of that one file; the
formatter is idempotent, so a re-run is a no-op.

Known limit: dispatched sub-agent edits bypass PostToolUse, so their files stay
unformatted until the next direct edit of the same file.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _lib  # noqa: E402  (import after sys.path shim so `import _lib` resolves)

# Worst case is two git calls plus ruff = 25 s; the registered hook timeout is 30 s,
# leaving room for interpreter startup.
RUFF_TIMEOUT_S = 15
GIT_TIMEOUT_S = 5

# Path components (relative to the runtime root) that mark files we never format.
_SKIP_COMPONENTS = frozenset({".mirror", "node_modules"})


def runtime_root() -> str:
    """The runtime repo root: $CLAUDE_DIR or ~/.claude, realpath'd."""
    return os.path.realpath(os.environ.get("CLAUDE_DIR") or os.path.expanduser("~/.claude"))


def _skipped_component(rel_parts: tuple[str, ...]) -> bool:
    """True when a root-relative path sits under a never-format directory."""
    for i, part in enumerate(rel_parts[:-1]):  # the final part is the file name
        if part in _SKIP_COMPONENTS or part.startswith(".venv"):
            return True
        if part == ".claude" and i + 1 < len(rel_parts) - 1 and rel_parts[i + 1] == "worktrees":
            return True
    return False


def target_for(file_path: str, root: str) -> str | None:
    """The realpath to format, or None when the scope rules say skip."""
    if not file_path:
        return None
    real = os.path.realpath(os.path.expanduser(file_path))
    if not real.endswith(".py") or not os.path.isfile(real):
        return None
    if os.path.commonpath([real, root]) != root or real == root:
        return None
    rel_parts = tuple(os.path.relpath(real, root).split(os.sep))
    if _skipped_component(rel_parts):
        return None
    # A worktree checkout whose own path contains .claude/worktrees/ is out too,
    # even if CLAUDE_DIR was pointed inside one.
    if f"{os.sep}.claude{os.sep}worktrees{os.sep}" in real:
        return None
    return real


def _git(root: str, *args: str) -> "subprocess.CompletedProcess[str] | None":
    """Run ``git -C root <args>``; None when git is missing or the call fails."""
    git = shutil.which("git")
    if not git:
        return None
    try:
        return subprocess.run(
            [git, "-C", root, *args],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=GIT_TIMEOUT_S,
            check=False,
        )
    except Exception:
        return None


def _root_is_repo_toplevel(root: str) -> bool:
    """True only when git says the runtime root is itself a work-tree top level."""
    proc = _git(root, "rev-parse", "--show-toplevel")
    if proc is None or proc.returncode != 0:
        return False
    top = proc.stdout.strip()
    return bool(top) and os.path.realpath(top) == root


def _is_not_ignored(root: str, real: str) -> bool:
    """True only when git positively says the file is not ignored (exit 1)."""
    proc = _git(root, "check-ignore", "-q", "--", real)
    if proc is None:
        return False
    return proc.returncode == 1


def format_file(real: str, root: str) -> None:
    """Run ruff format on one file (honouring the config's excludes). Never raises."""
    ruff = shutil.which("ruff")
    if not ruff:
        return
    try:
        subprocess.run(
            [ruff, "format", "--quiet", "--force-exclude", real],
            cwd=root,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=RUFF_TIMEOUT_S,
            check=False,
        )
    except Exception:
        return


def main() -> int:
    try:
        if _lib.disabled():
            return 0
        ev = _lib.read_event()
        tool_input = ev.get("tool_input")
        if not isinstance(tool_input, dict):
            return 0
        file_path = tool_input.get("file_path")
        if not isinstance(file_path, str):
            return 0
        root = runtime_root()
        real = target_for(file_path, root)
        if real is None or not _root_is_repo_toplevel(root) or not _is_not_ignored(root, real):
            return 0
        format_file(real, root)
    except Exception:
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
