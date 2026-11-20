"""Tests for trim_memory.py's size check: the working budget and the hard limit.

Spec: SKILL.md and docs/subsystems/skills-and-commands.md. The working target is
the `memory` section of knowledge/size_budgets.json (default 6,144 bytes, per-project
overrides keyed by project dir name); 24.4 KB (24,400 bytes) is the client's hard load
limit and stays as a second, louder warning.

Run: python3 -m pytest skills/trim-memory -q   (not collected by hooks/run_tests.sh)
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from types import ModuleType

import pytest

_SCRIPT = Path(__file__).resolve().with_name("trim_memory.py")


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("trim_memory_under_test", _SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


tm = _load()

PROJECT = "-Users-someone-Desktop-Repo"


def _memory_dir(tmp_path: Path, project: str = PROJECT) -> Path:
    memory = tmp_path / "projects" / project / "memory"
    memory.mkdir(parents=True)
    return memory


def _budgets(tmp_path: Path, doc: object) -> Path:
    path = tmp_path / "size_budgets.json"
    path.write_text(json.dumps(doc), encoding="utf-8")
    return path


def test_default_comes_from_the_memory_section(tmp_path: Path) -> None:
    memory = _memory_dir(tmp_path)
    budgets = _budgets(tmp_path, {"memory": {"default_bytes": 3000, "projects": {}}})
    value, source = tm.resolve_memory_budget(memory, budgets)
    assert value == 3000
    assert "memory.default_bytes" in source


def test_per_project_override_beats_the_default(tmp_path: Path) -> None:
    memory = _memory_dir(tmp_path)
    doc = {"memory": {"default_bytes": 3000, "projects": {PROJECT: 9000, "-other": 1}}}
    value, source = tm.resolve_memory_budget(memory, _budgets(tmp_path, doc))
    assert value == 9000
    assert PROJECT in source


def test_an_override_for_another_project_does_not_apply(tmp_path: Path) -> None:
    memory = _memory_dir(tmp_path)
    doc = {"memory": {"default_bytes": 3000, "projects": {"-someone-else": 9000}}}
    assert tm.resolve_memory_budget(memory, _budgets(tmp_path, doc))[0] == 3000


def test_absent_budgets_file_falls_back_to_6144(tmp_path: Path) -> None:
    memory = _memory_dir(tmp_path)
    value, source = tm.resolve_memory_budget(memory, tmp_path / "nope.json")
    assert value == 6144 == tm.DEFAULT_MEMORY_BUDGET_BYTES
    assert "built-in default" in source


@pytest.mark.parametrize(
    "doc",
    [
        {},
        {"budgets": {}},
        {"memory": "x"},
        {"memory": {}},
        {"memory": {"default_bytes": 0}},
        {"memory": {"default_bytes": -5}},
        {"memory": {"default_bytes": "6144"}},
        {"memory": {"default_bytes": True}},
        {"memory": {"default_bytes": 1.5}},
        [],
        None,
    ],
)
def test_missing_or_invalid_default_falls_back_to_6144(tmp_path: Path, doc: object) -> None:
    memory = _memory_dir(tmp_path)
    assert tm.resolve_memory_budget(memory, _budgets(tmp_path, doc))[0] == 6144


def test_invalid_override_falls_through_to_the_valid_default(tmp_path: Path) -> None:
    memory = _memory_dir(tmp_path)
    doc = {"memory": {"default_bytes": 3000, "projects": {PROJECT: "big"}}}
    assert tm.resolve_memory_budget(memory, _budgets(tmp_path, doc))[0] == 3000


def test_malformed_json_and_unreadable_path_fall_back_without_raising(tmp_path: Path) -> None:
    memory = _memory_dir(tmp_path)
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    assert tm.resolve_memory_budget(memory, bad)[0] == 6144
    directory = tmp_path / "a_directory"
    directory.mkdir()
    assert tm.resolve_memory_budget(memory, directory)[0] == 6144


def test_a_dir_not_named_memory_gets_no_project_override(tmp_path: Path) -> None:
    odd = tmp_path / "projects" / PROJECT / "notes"
    odd.mkdir(parents=True)
    doc = {"memory": {"default_bytes": 3000, "projects": {PROJECT: 9000}}}
    assert tm.resolve_memory_budget(odd, _budgets(tmp_path, doc))[0] == 3000


def test_default_budgets_path_is_the_runtime_size_budgets_file() -> None:
    assert tm.BUDGETS_PATH == Path.home() / ".claude" / "knowledge" / "size_budgets.json"


def test_size_warnings_are_silent_at_or_under_budget() -> None:
    assert tm.size_warnings(6144, 6144) == []
    assert tm.size_warnings(0, 6144) == []


def test_over_budget_but_under_the_hard_limit_gives_one_warning() -> None:
    lines = tm.size_warnings(7000, 6144)
    assert len(lines) == 1
    assert "6144" in lines[0] and "856" in lines[0] and "WARNING" in lines[0]


def test_over_the_hard_limit_adds_a_second_louder_line() -> None:
    lines = tm.size_warnings(25000, 6144)
    assert len(lines) == 2
    assert "WARNING" in lines[0] and "6144" in lines[0]
    assert "CRITICAL" in lines[1] and "24400" in lines[1] and "600" in lines[1]


def test_the_hard_limit_does_not_fire_at_exactly_24400() -> None:
    lines = tm.size_warnings(24400, 6144)
    assert len(lines) == 1 and "CRITICAL" not in lines[0]


def test_a_raised_budget_above_the_hard_limit_still_warns_at_the_hard_limit() -> None:
    lines = tm.size_warnings(25000, 30000)
    assert len(lines) == 1 and "CRITICAL" in lines[0]


def _run_main(monkeypatch: pytest.MonkeyPatch, memory: Path, budgets: Path) -> None:
    monkeypatch.setattr(tm, "BUDGETS_PATH", budgets)
    monkeypatch.setattr(
        tm.sys, "argv", ["trim_memory.py", "--dry-run", "--memory-path", str(memory)]
    )
    assert tm.main() == 0


def test_main_warns_against_the_budget_not_the_old_24_4_kb_threshold(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    memory = _memory_dir(tmp_path)
    (memory / "MEMORY.md").write_text("x" * 7000 + "\n", encoding="utf-8")
    budgets = _budgets(tmp_path, {"memory": {"default_bytes": 6144, "projects": {}}})
    _run_main(monkeypatch, memory, budgets)
    out = capsys.readouterr().out
    assert "working budget: 6144 bytes" in out
    assert "WARNING: over the 6144-byte working budget" in out
    assert "CRITICAL" not in out


def test_main_is_quiet_about_size_when_under_budget(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    memory = _memory_dir(tmp_path)
    (memory / "MEMORY.md").write_text("- [a](a.md) - note\n", encoding="utf-8")
    budgets = _budgets(tmp_path, {"memory": {"default_bytes": 6144, "projects": {}}})
    _run_main(monkeypatch, memory, budgets)
    out = capsys.readouterr().out
    assert "WARNING: over" not in out and "CRITICAL" not in out


def test_main_uses_the_project_override_from_the_budgets_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    memory = _memory_dir(tmp_path)
    (memory / "MEMORY.md").write_text("x" * 7000 + "\n", encoding="utf-8")
    doc = {"memory": {"default_bytes": 6144, "projects": {PROJECT: 20000}}}
    _run_main(monkeypatch, memory, _budgets(tmp_path, doc))
    out = capsys.readouterr().out
    assert "working budget: 20000 bytes" in out
    assert "WARNING: over" not in out


def test_main_prints_both_lines_over_the_hard_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    memory = _memory_dir(tmp_path)
    (memory / "MEMORY.md").write_text("x" * 25000 + "\n", encoding="utf-8")
    _run_main(monkeypatch, memory, tmp_path / "absent.json")
    out = capsys.readouterr().out
    assert "working budget: 6144 bytes" in out
    assert "WARNING: over the 6144-byte working budget" in out
    assert "CRITICAL: over the 24400-byte" in out
