"""Registration guard for #nnnn part b: ``block_branch_ops`` and ``block_gcloud_identity`` are NOT hooks.

Their standalone ``main()`` functions have a latent gap. In log-only mode ``_finish`` prints nothing, so EVERY
block (the parse-error branch included) is allowed silently; with the escape hatch set the same holds for every
block except the ``inline-escape-var-forbidden`` tripwire, which ``_finish`` never waives. The live
behaviour is owned by the dispatcher ``hooks/pretooluse_bash.py``, whose L2 turns each of those cases into an
ask (a deny in a subagent) (#nnnn L2). The modules are only imported for their pure ``decision()``.

If a settings layer, or a shell wrapper it runs, ever invoked one of these modules directly, the gap would
reopen: a would-block would reach the operator as a silent allow. This file pins that nothing does.

* ``direct_registrations`` is a PURE scanner over settings layers plus the ``.sh`` wrappers their commands run.
  It reads ``settings.json`` and ``settings.local.json`` of THIS checkout (the file two levels above
  ``hooks/tests/``), not ``$HOME``, so the pin holds in CI. ``settings.json`` is tracked, so a missing file
  FAILS the live test rather than skipping it.
* The tests that call it on ``tmp_path`` layers prove the scanner can fail: a direct command, a wrapper
  invocation, a wrapper reached through another wrapper and a second layer are each flagged, and a comment
  that only names a module is not.
* The two ``main()`` docstrings carry the warning for a person about to register one.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import block_branch_ops as bbo
import block_gcloud_identity as bgi
import check_safety_core_parity as csp
import pytest

# hooks/tests/test_hook_registration.py -> parents[2] is the checkout root.
_REPO_ROOT = Path(__file__).resolve().parents[2]

# The modules that must never be a registered hook on their own. The dispatcher imports them for decision().
LIBRARY_ONLY_MODULES = ("block_branch_ops", "block_gcloud_identity")

_MODULE_RE = re.compile("|".join(re.escape(m) for m in LIBRARY_ONLY_MODULES))
# A wrapper's `#` comment lines (bash_gate.sh names block_gcloud_identity in prose) are not an invocation.
_COMMENT_LINE_RE = re.compile(r"^\s*#")


def _hook_commands(settings: object) -> list[str]:
    """Every ``command`` string under ``hooks`` of one parsed settings layer, whatever the event."""
    found: list[str] = []

    def walk(node: object) -> None:
        if isinstance(node, dict):
            command = node.get("command")
            if isinstance(command, str):
                found.append(command)
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    if isinstance(settings, dict):
        walk(settings.get("hooks"))
    return found


def _resolve_in_checkout(ref: str, repo_root: Path) -> Path | None:
    """Map an expanded ``<home>/.claude/...`` script ref to the same file under ``repo_root``.

    In the deployed layout the checkout IS ``~/.claude``, so this is the file the hook runs. Mapping by the
    part after ``.claude/`` keeps a scan of a ``tmp_path`` layout inside that layout. A ref that is not under
    a ``.claude`` directory gives ``None``.
    """
    marker = "/.claude/"
    cut = ref.find(marker)
    if cut < 0:
        return None
    return repo_root / ref[cut + len(marker) :]


def _code_lines(path: Path) -> str:
    """The wrapper's source with full-line ``#`` comments removed."""
    text = path.read_text(encoding="utf-8")
    return "\n".join(line for line in text.splitlines() if not _COMMENT_LINE_RE.match(line))


def reachable_shell_wrappers(command: str, repo_root: Path) -> list[Path]:
    """Every ``.sh`` wrapper a hook command runs, following wrappers that run other wrappers.

    A ref to a wrapper that does not exist on disk is skipped here (``check_safety_core_parity`` owns the
    dangling-reference finding). Each wrapper is visited once, so a wrapper that names itself ends the walk.
    """
    seen: dict[Path, None] = {}
    pending = list(csp.extract_script_refs(command))
    while pending:
        path = _resolve_in_checkout(pending.pop(0), repo_root)
        if path is None or path.suffix != ".sh" or path in seen or not path.is_file():
            continue
        seen[path] = None
        pending.extend(csp.extract_script_refs(_code_lines(path)))
    return list(seen)


def direct_registrations(settings_paths, repo_root: Path) -> list[tuple[str, str, str]]:
    """Every ``(settings path, command, where)`` where a hook runs a library-only module directly.

    ``where`` is ``"command"`` when the hook command itself names a module, else the wrapper path whose
    code (comment lines excluded) does. A settings path that does not exist is skipped (``settings.local.json``
    is optional); a file that exists but does not parse raises, so a broken layer cannot pass silently.
    """
    found: list[tuple[str, str, str]] = []
    for path in settings_paths:
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
        except FileNotFoundError:
            continue
        for command in _hook_commands(data):
            if _MODULE_RE.search(command):
                found.append((str(path), command, "command"))
            for wrapper in reachable_shell_wrappers(command, repo_root):
                if _MODULE_RE.search(_code_lines(wrapper)):
                    found.append((str(path), command, str(wrapper)))
    return found


# ---------------------------------------------------------------------------
# The live pin: this checkout registers neither module, directly or through a wrapper.
# ---------------------------------------------------------------------------


def _live_layers() -> list[Path]:
    return [_REPO_ROOT / "settings.json", _REPO_ROOT / "settings.local.json"]


def test_settings_json_exists_so_the_guard_cannot_pass_by_skipping():
    # settings.json is tracked in this repo. A missing file is a broken checkout, not a reason to pass.
    assert (_REPO_ROOT / "settings.json").is_file(), (
        "settings.json is missing from the checkout root; the registration guard would scan nothing"
    )


def test_neither_library_only_module_is_a_registered_hook():
    found = direct_registrations(_live_layers(), _REPO_ROOT)
    assert found == [], (
        "block_branch_ops / block_gcloud_identity must not be a hook command: their main() allows "
        "every block silently in log-only mode (and, with the escape hatch set, every block but the "
        "inline-escape-var-forbidden tripwire). Route through "
        "hooks/pretooluse_bash.py (#nnnn L2, #nnnn). Found: " + repr(found)
    )


def test_live_scan_reaches_the_bash_gate_wrapper_so_it_is_not_vacuous():
    # The scan is only worth anything if it follows the real PreToolUse:Bash hook into bash_gate.sh.
    with open(_REPO_ROOT / "settings.json", encoding="utf-8") as fh:
        settings = json.load(fh)
    wrappers = {
        w.name
        for command in _hook_commands(settings)
        for w in reachable_shell_wrappers(command, _REPO_ROOT)
    }
    assert "bash_gate.sh" in wrappers


# ---------------------------------------------------------------------------
# The scanner can fail: tmp_path layers.
# ---------------------------------------------------------------------------


def _settings(tmp_path: Path, name: str, commands: list[str]) -> Path:
    p = tmp_path / name
    p.write_text(
        json.dumps(
            {
                "hooks": {
                    "PreToolUse": [
                        {
                            "matcher": "Bash",
                            "hooks": [{"type": "command", "command": c} for c in commands],
                        }
                    ]
                }
            }
        ),
        encoding="utf-8",
    )
    return p


def _wrapper(tmp_path: Path, name: str, body: str) -> Path:
    p = tmp_path / "hooks" / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(body, encoding="utf-8")
    return p


@pytest.mark.parametrize("module", LIBRARY_ONLY_MODULES)
def test_scanner_flags_a_direct_hook_command(tmp_path, module):
    bad = _settings(tmp_path, "settings.json", [f"python3 ~/.claude/hooks/{module}.py"])
    assert direct_registrations([bad], tmp_path) == [
        (str(bad), f"python3 ~/.claude/hooks/{module}.py", "command")
    ]


@pytest.mark.parametrize("module", LIBRARY_ONLY_MODULES)
def test_scanner_flags_a_wrapper_that_invokes_a_module(tmp_path, module):
    wrapper = _wrapper(
        tmp_path,
        "gate.sh",
        f'#!/usr/bin/env bash\nprintf %s "$p" | python3 "$HOME/.claude/hooks/{module}.py"\n',
    )
    bad = _settings(tmp_path, "settings.json", ["bash ~/.claude/hooks/gate.sh"])
    assert direct_registrations([bad], tmp_path) == [
        (str(bad), "bash ~/.claude/hooks/gate.sh", str(wrapper))
    ]


def test_scanner_follows_a_wrapper_that_runs_another_wrapper(tmp_path):
    _wrapper(tmp_path, "outer.sh", 'bash "$HOME/.claude/hooks/inner.sh"\n')
    inner = _wrapper(tmp_path, "inner.sh", 'python3 "$HOME/.claude/hooks/block_branch_ops.py"\n')
    bad = _settings(tmp_path, "settings.json", ["bash ~/.claude/hooks/outer.sh"])
    assert direct_registrations([bad], tmp_path) == [
        (str(bad), "bash ~/.claude/hooks/outer.sh", str(inner))
    ]


def test_scanner_ends_on_a_wrapper_cycle(tmp_path):
    _wrapper(tmp_path, "a.sh", 'bash "$HOME/.claude/hooks/b.sh"\n')
    _wrapper(tmp_path, "b.sh", 'bash "$HOME/.claude/hooks/a.sh"\n')
    ok = _settings(tmp_path, "settings.json", ["bash ~/.claude/hooks/a.sh"])
    assert direct_registrations([ok], tmp_path) == []


def test_scanner_flags_the_second_layer_and_any_event(tmp_path):
    clean = _settings(tmp_path, "settings.json", ["python3 ~/.claude/hooks/pretooluse_bash.py"])
    local = tmp_path / "settings.local.json"
    local.write_text(
        json.dumps(
            {
                "hooks": {
                    "PostToolUse": [
                        {"hooks": [{"command": "python3 ~/.claude/hooks/block_gcloud_identity.py"}]}
                    ]
                }
            }
        ),
        encoding="utf-8",
    )
    assert direct_registrations([clean, local], tmp_path) == [
        (str(local), "python3 ~/.claude/hooks/block_gcloud_identity.py", "command")
    ]


def test_scanner_ignores_a_comment_that_only_names_a_module(tmp_path):
    # bash_gate.sh names block_gcloud_identity in a comment; that is prose, not an invocation.
    _wrapper(
        tmp_path,
        "gate.sh",
        "# #nnnn's block_gcloud_identity gate and block_branch_ops, via the dispatcher.\n"
        '  # block_branch_ops.py is only imported by the dispatcher\nprintf %s "$p" | python3 "$HOME/.claude/hooks/pretooluse_bash.py"\n',
    )
    ok = _settings(tmp_path, "settings.json", ["bash ~/.claude/hooks/gate.sh"])
    assert direct_registrations([ok], tmp_path) == []


def test_scanner_passes_the_dispatcher_only_and_skips_absent_layers(tmp_path):
    ok = _settings(tmp_path, "settings.json", ["python3 ~/.claude/hooks/pretooluse_bash.py"])
    assert direct_registrations([ok, tmp_path / "settings.local.json"], tmp_path) == []


def test_scanner_skips_a_dangling_wrapper_reference(tmp_path):
    ok = _settings(tmp_path, "settings.json", ["bash ~/.claude/hooks/gone.sh"])
    assert direct_registrations([ok], tmp_path) == []


def test_scanner_refuses_an_unparseable_layer(tmp_path):
    broken = tmp_path / "settings.json"
    broken.write_text("{nope", encoding="utf-8")
    with pytest.raises(ValueError):
        direct_registrations([broken], tmp_path)


# ---------------------------------------------------------------------------
# The warning on each standalone main().
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("module", [bbo, bgi], ids=["block_branch_ops", "block_gcloud_identity"])
def test_main_docstring_warns_it_is_not_a_registered_hook(module):
    doc = " ".join((module.main.__doc__ or "").split())
    assert "Not a registered hook" in doc
    assert "hooks/pretooluse_bash.py owns the live behaviour" in doc
    # The gap is every block, not only the parse-error branch.
    assert "every block, including parse errors, is allowed silently in log-only mode" in doc
    assert (
        "with the escape hatch set so is every block except the inline-escape-var-forbidden tripwire" in doc
    )
    assert "tripwire, which still denies when enforcing" in doc
    # The old wording claimed the hatch waives every block; the tripwire is the one it never waives.
    assert "log-only mode or with the escape hatch" not in doc
    assert "Do NOT register this module directly" in doc
    assert "#nnnn L2" in doc and "#nnnn" in doc


def test_block_branch_ops_main_docstring_points_at_the_dead_in_production_block():
    # The existing comment block (#nnnn) explains why main()/_finish() never run; the docstring points at it.
    assert "DEAD IN PRODUCTION" in " ".join((bbo.main.__doc__ or "").split())
    source = (Path(bbo.__file__)).read_text(encoding="utf-8")
    assert "# DEAD IN PRODUCTION" in source


def test_block_gcloud_identity_main_docstring_names_its_finish_gap():
    doc = " ".join((bgi.main.__doc__ or "").split())
    assert "_finish" in doc
