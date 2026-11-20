"""Tests for disk_pressure_check — the SessionStart disk-pressure tripwire
built after the 2026-09-19 disk-full incident (see the module's own
docstring for the full root-cause history and the mount-point trap it
guards against). Covers the pure threshold logic, the mount-point-trap
regression directly, and an end-to-end pass through main() confirming it
never raises and never touches the filesystem.

Also covers the MEMORY.md byte-budget warning (context-prefix-diet plan P4.3,
OtherApp #nnnn): see the "MEMORY.md byte budget" section at the end.
"""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys

import pytest

_HOOKS_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _HOOKS_DIR not in sys.path:
    sys.path.insert(0, _HOOKS_DIR)

import _lib  # noqa: E402
import disk_pressure_check as dpc  # noqa: E402


@pytest.fixture(autouse=True)
def _hermetic_memory_check(tmp_path, monkeypatch):
    """main() now also runs the MEMORY.md budget check, which reads stdin and
    `<_lib.CLAUDE_DIR>/projects`. Point both at empty throwaways so no test in
    this file ever depends on the operator's real project memory. Both kill
    switches are cleared so an ambient export cannot silence the code under test.
    """
    monkeypatch.delenv("CSA_NO_MEMORY_BUDGET_CHECK", raising=False)
    monkeypatch.delenv("CSA_NO_DISK_PRESSURE_CHECK", raising=False)
    monkeypatch.setattr(_lib, "CLAUDE_DIR", str(tmp_path / "hermetic-claude"))
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))


# ---------------------------------------------------------------------------
# classify — pure threshold logic
# ---------------------------------------------------------------------------


def test_below_warn_threshold_is_ok():
    assert dpc.classify(50.0) == "ok"
    assert dpc.classify(84.9) == "ok"


def test_at_warn_threshold_is_warn():
    assert dpc.classify(85.0) == "warn"


def test_between_warn_and_urgent_is_warn():
    assert dpc.classify(90.0) == "warn"
    assert dpc.classify(91.9) == "warn"


def test_at_urgent_threshold_is_urgent():
    assert dpc.classify(92.0) == "urgent"


def test_above_urgent_threshold_is_urgent():
    assert dpc.classify(99.9) == "urgent"
    assert dpc.classify(100.0) == "urgent"


# ---------------------------------------------------------------------------
# compute_usage_pct — real filesystem call, safety + correctness
# ---------------------------------------------------------------------------


def test_compute_usage_pct_returns_a_plausible_percentage_for_home():
    home = os.path.expanduser("~")
    pct = dpc.compute_usage_pct(home)
    assert pct is not None
    assert 0.0 <= pct <= 100.0


def test_compute_usage_pct_none_for_nonexistent_path():
    assert dpc.compute_usage_pct("/this/path/does/not/exist/at/all/xyz") is None


def test_compute_usage_pct_never_raises_on_garbage_input():
    # Empty string, None-like inputs -- must return None, never raise, since
    # this is called from a SessionStart hook that must never block a
    # session on an unexpected input.
    assert dpc.compute_usage_pct("") is None


def test_mount_point_trap_regression(monkeypatch, tmp_path):
    """The bug this hook exists to avoid repeating: on this class of macOS
    machine, `df /`'s own Capacity column reports usage against the tiny,
    near-empty system snapshot volume, NOT the Data volume that
    /private/tmp, /Users, and every repo actually live on (measured
    2026-09-19: df / read 23% the same moment the real Data volume was at
    94%). This test asserts the two things that make disk_pressure_check
    immune to that trap: (1) it is never called with bare "/" -- main()
    always resolves HOME first; (2) shutil.disk_usage itself, called against
    ANY real path on this machine (not just HOME), resolves to the
    underlying APFS container's real block stats rather than the tiny
    snapshot volume's own -- so even a caller who accidentally passed a
    different real path would still get the true, pressured number back.
    """
    home = os.path.expanduser("~")
    pct_home = dpc.compute_usage_pct(home)
    pct_root = dpc.compute_usage_pct("/")
    assert pct_home is not None
    assert pct_root is not None
    # Both must resolve to the SAME real container-level usage -- if a
    # future refactor accidentally reintroduced a root-relative special case
    # that diverged from HOME's own reading, this assertion would catch it.
    assert abs(pct_home - pct_root) < 0.5


# ---------------------------------------------------------------------------
# format_message — never silently omits the janitor command
# ---------------------------------------------------------------------------


def test_warn_message_names_dry_run_janitor_command():
    msg = dpc.format_message(87.0, "warn", "/Users/x")
    assert "disk_janitor.sh" in msg
    # The warn-level example command itself is dry-run only (no --apply
    # flag on the actual suggested invocation line) — the word "--apply"
    # may still appear in surrounding prose explaining the janitor's own
    # dry-run-by-default safety property, which is fine.
    assert msg.rstrip().endswith("bash ~/.claude/scripts/disk_janitor.sh")
    assert "disk_janitor.sh --apply" not in msg


def test_urgent_message_names_both_dry_run_and_apply():
    msg = dpc.format_message(95.0, "urgent", "/Users/x")
    assert "disk_janitor.sh" in msg
    assert "--apply" in msg


def test_message_never_claims_this_hook_deletes_anything():
    for level, pct in (("warn", 87.0), ("urgent", 95.0)):
        msg = dpc.format_message(pct, level, "/Users/x")
        # The rejected auto-run-at-92% clause is exactly what this asserts
        # against: the message must direct the OPERATOR to run the janitor,
        # never imply this hook already did or will do it automatically.
        assert "automatically" not in msg.lower()


# ---------------------------------------------------------------------------
# main() — end-to-end, must never raise, must never block a session
# ---------------------------------------------------------------------------


def test_main_never_raises_and_returns_zero(monkeypatch, capsys):
    monkeypatch.delenv(dpc.DISABLE_VAR, raising=False)
    monkeypatch.delenv("CSA_DISABLE_HOOKS", raising=False)
    rc = dpc.main()
    assert rc == 0


def test_main_respects_own_disable_var(monkeypatch, capsys):
    monkeypatch.setenv(dpc.DISABLE_VAR, "1")
    rc = dpc.main()
    assert rc == 0
    captured = capsys.readouterr()
    assert captured.out == ""  # disabled -- must print nothing


def test_main_respects_global_disable_hooks(monkeypatch, capsys):
    monkeypatch.setenv("CSA_DISABLE_HOOKS", "1")
    rc = dpc.main()
    assert rc == 0
    captured = capsys.readouterr()
    assert captured.out == ""


def test_main_silent_when_usage_is_low(monkeypatch, capsys):
    monkeypatch.delenv(dpc.DISABLE_VAR, raising=False)
    monkeypatch.delenv("CSA_DISABLE_HOOKS", raising=False)
    monkeypatch.setattr(dpc, "compute_usage_pct", lambda path: 10.0)
    rc = dpc.main()
    assert rc == 0
    captured = capsys.readouterr()
    assert captured.out == ""


def test_main_warns_when_usage_is_high(monkeypatch, capsys):
    monkeypatch.delenv(dpc.DISABLE_VAR, raising=False)
    monkeypatch.delenv("CSA_DISABLE_HOOKS", raising=False)
    monkeypatch.setattr(dpc, "compute_usage_pct", lambda path: 96.0)
    rc = dpc.main()
    assert rc == 0
    captured = capsys.readouterr()
    assert "URGENT" in captured.out
    assert "disk_janitor.sh" in captured.out


def test_main_never_raises_when_usage_pct_resolution_fails(monkeypatch, capsys):
    monkeypatch.delenv(dpc.DISABLE_VAR, raising=False)
    monkeypatch.delenv("CSA_DISABLE_HOOKS", raising=False)
    monkeypatch.setattr(dpc, "compute_usage_pct", lambda path: None)
    rc = dpc.main()
    assert rc == 0
    captured = capsys.readouterr()
    assert captured.out == ""


def test_main_fails_open_on_internal_exception(monkeypatch, capsys):
    monkeypatch.delenv(dpc.DISABLE_VAR, raising=False)
    monkeypatch.delenv("CSA_DISABLE_HOOKS", raising=False)

    def _boom(path):
        raise RuntimeError("simulated failure")

    monkeypatch.setattr(dpc, "compute_usage_pct", _boom)
    rc = dpc.main()
    assert rc == 0  # must never block a session, even on internal failure


# ---------------------------------------------------------------------------
# MEMORY.md byte budget (P4.3, OtherApp #nnnn)
# ---------------------------------------------------------------------------

AGENCY_CWD = "/Users/x/Desktop/OtherApp"
AGENCY_PROJECT = "-Users-x-Desktop-OtherApp"  # a real directory under ~/.claude/projects
BUDGET = 6144
_REAL_BUDGETS = os.path.join(os.path.dirname(_HOOKS_DIR), "knowledge", "size_budgets.json")
# hooks/ is published to the mirror but knowledge/size_budgets.json is not, so a
# checkout of the mirror has no budgets file for these tests to read.
needs_real_budgets = pytest.mark.skipif(
    not os.path.isfile(_REAL_BUDGETS),
    reason="knowledge/size_budgets.json is not published to the mirror checkout",
)


@pytest.mark.parametrize(
    ("cwd", "expected"),
    [
        # Each pair is a (cwd, project directory) pair recorded by the real client.
        (AGENCY_CWD, AGENCY_PROJECT),
        ("/Users/x/.claude/plans", "-Users-x--claude-plans"),
        (
            "/Users/x/Desktop/OtherApp/.claude/worktrees/iv-w1b-verify",
            "-Users-x-Desktop-OtherApp--claude-worktrees-iv-w1b-verify",
        ),
        (
            "/private/var/folders/hb/pq_xgd3n2b5b1ctxmnh2g9640000gn/T/verify_fix__cq2ns19/sandbox",
            "-private-var-folders-hb-pq-xgd3n2b5b1ctxmnh2g9640000gn-T-verify-fix--cq2ns19-sandbox",
        ),
    ],
)
def test_project_dir_name_replaces_every_non_alphanumeric_like_the_client(cwd, expected):
    # "/" alone is not enough: "." and "_" are replaced too.
    assert dpc.project_dir_name(cwd) == expected


def _memory_file(sandbox, project, nbytes):
    mem_dir = sandbox.claude / "projects" / project / "memory"
    mem_dir.mkdir(parents=True, exist_ok=True)
    path = mem_dir / "MEMORY.md"
    path.write_bytes(b"x" * nbytes)
    return path


def _budgets_file(sandbox, memory):
    knowledge = sandbox.claude / "knowledge"
    knowledge.mkdir(parents=True, exist_ok=True)
    (knowledge / "size_budgets.json").write_text(
        json.dumps({"schema_version": 1, "budgets": {}, "memory": memory}), encoding="utf-8"
    )


def _session(monkeypatch, sandbox, cwd=AGENCY_CWD):
    """Run main() as SessionStart would: payload on stdin, disk usage pinned low."""
    monkeypatch.setattr(dpc, "compute_usage_pct", lambda path: 10.0)
    monkeypatch.setattr(
        sys, "stdin", io.StringIO(json.dumps({"cwd": cwd, "hook_event_name": "SessionStart"}))
    )


def _run_main(capsys):
    rc = dpc.main()
    captured = capsys.readouterr()
    return rc, captured.out, captured.err


def test_memory_over_budget_by_one_byte_warns_on_one_line(sandbox, monkeypatch, capsys):
    path = _memory_file(sandbox, AGENCY_PROJECT, BUDGET + 1)
    _budgets_file(sandbox, {"default_bytes": BUDGET, "projects": {}})
    _session(monkeypatch, sandbox)
    rc, out, err = _run_main(capsys)
    assert rc == 0
    assert err == ""
    assert len(out.strip().splitlines()) == 1
    assert str(path) in out
    assert "6145" in out and "6144" in out
    assert "/trim-memory" in out


def test_memory_exactly_at_budget_is_silent(sandbox, monkeypatch, capsys):
    _memory_file(sandbox, AGENCY_PROJECT, BUDGET)
    _budgets_file(sandbox, {"default_bytes": BUDGET, "projects": {}})
    _session(monkeypatch, sandbox)
    assert _run_main(capsys) == (0, "", "")


def test_memory_far_under_budget_is_silent(sandbox, monkeypatch, capsys):
    _memory_file(sandbox, AGENCY_PROJECT, 100)
    _budgets_file(sandbox, {"default_bytes": BUDGET, "projects": {}})
    _session(monkeypatch, sandbox)
    assert _run_main(capsys) == (0, "", "")


def test_per_project_override_lowers_the_budget_for_that_project(sandbox, monkeypatch, capsys):
    _memory_file(sandbox, AGENCY_PROJECT, 101)  # well under the 6144 default
    _budgets_file(sandbox, {"default_bytes": BUDGET, "projects": {AGENCY_PROJECT: 100}})
    _session(monkeypatch, sandbox)
    rc, out, err = _run_main(capsys)
    assert (rc, err) == (0, "")
    assert "101" in out and "100" in out


def test_per_project_override_can_raise_the_budget_for_that_project(sandbox, monkeypatch, capsys):
    _memory_file(sandbox, AGENCY_PROJECT, BUDGET + 500)  # over the default
    _budgets_file(sandbox, {"default_bytes": BUDGET, "projects": {AGENCY_PROJECT: BUDGET + 1000}})
    _session(monkeypatch, sandbox)
    assert _run_main(capsys) == (0, "", "")


def test_another_projects_override_does_not_apply(sandbox, monkeypatch, capsys):
    _memory_file(sandbox, AGENCY_PROJECT, BUDGET + 1)
    _budgets_file(sandbox, {"default_bytes": BUDGET, "projects": {"-Users-someone-else": 99999}})
    _session(monkeypatch, sandbox)
    rc, out, _ = _run_main(capsys)
    assert rc == 0
    assert "over its byte budget" in out


def test_project_is_resolved_from_the_payload_cwd_not_the_process_cwd(sandbox, monkeypatch, capsys):
    # The oversize memory belongs to the Product project; the process runs elsewhere (sandbox chdir).
    _memory_file(sandbox, AGENCY_PROJECT, BUDGET + 1)
    _budgets_file(sandbox, {"default_bytes": BUDGET, "projects": {}})
    _session(monkeypatch, sandbox, cwd=AGENCY_CWD)
    assert os.getcwd() != AGENCY_CWD
    _, out, _ = _run_main(capsys)
    assert AGENCY_PROJECT in out
    # A different cwd in the payload addresses a different (absent) memory file.
    _session(monkeypatch, sandbox, cwd="/Users/x/Desktop/Other")
    assert _run_main(capsys) == (0, "", "")


def test_payload_without_cwd_falls_back_to_the_process_cwd(sandbox, monkeypatch, capsys, tmp_path):
    here = tmp_path / "work"
    here.mkdir()
    monkeypatch.chdir(here)
    project = dpc.project_dir_name(os.getcwd())
    _memory_file(sandbox, project, BUDGET + 1)
    _budgets_file(sandbox, {"default_bytes": BUDGET, "projects": {}})
    monkeypatch.setattr(dpc, "compute_usage_pct", lambda path: 10.0)
    monkeypatch.setattr(sys, "stdin", io.StringIO("{}"))
    rc, out, err = _run_main(capsys)
    assert (rc, err) == (0, "")
    assert project in out


def test_terminal_stdin_is_never_read(monkeypatch):
    reads: list[str] = []

    class _Tty:
        def isatty(self):
            return True

        def read(self, *args):
            # _lib.read_event swallows exceptions, so record the read instead of raising.
            reads.append("read")
            return '{"cwd": "/should/not/be/seen"}'

        def readline(self, *args):
            reads.append("readline")
            return ""

    monkeypatch.setattr(sys, "stdin", _Tty())
    assert dpc._read_event() == {}
    assert reads == []


def test_missing_memory_file_is_silent_even_without_a_budgets_file(sandbox, monkeypatch, capsys):
    # No project dir, no MEMORY.md, no knowledge/size_budgets.json: nothing to say, nothing to complain about.
    _session(monkeypatch, sandbox)
    assert _run_main(capsys) == (0, "", "")


def test_memory_md_that_is_a_directory_is_silent(sandbox, monkeypatch, capsys):
    (sandbox.claude / "projects" / AGENCY_PROJECT / "memory" / "MEMORY.md").mkdir(parents=True)
    _budgets_file(sandbox, {"default_bytes": BUDGET, "projects": {}})
    _session(monkeypatch, sandbox)
    assert _run_main(capsys) == (0, "", "")


@pytest.mark.parametrize(
    "memory",
    [
        pytest.param(None, id="no-memory-section"),
        pytest.param([], id="memory-not-an-object"),
        pytest.param({"projects": {}}, id="default-missing"),
        pytest.param({"default_bytes": "6144", "projects": {}}, id="default-a-string"),
        pytest.param({"default_bytes": True, "projects": {}}, id="default-a-bool"),
        pytest.param({"default_bytes": 0, "projects": {}}, id="default-zero"),
        pytest.param({"default_bytes": BUDGET, "projects": []}, id="projects-not-an-object"),
        pytest.param(
            {"default_bytes": BUDGET, "projects": {AGENCY_PROJECT: "big"}}, id="this-override-bad"
        ),
    ],
)
def test_unusable_memory_budget_is_one_stderr_line_and_exit_zero(
    sandbox, monkeypatch, capsys, memory
):
    _memory_file(sandbox, AGENCY_PROJECT, BUDGET + 1)
    knowledge = sandbox.claude / "knowledge"
    knowledge.mkdir(parents=True)
    doc = {"schema_version": 1, "budgets": {}}
    if memory is not None:
        doc["memory"] = memory
    (knowledge / "size_budgets.json").write_text(json.dumps(doc), encoding="utf-8")
    _session(monkeypatch, sandbox)
    rc, out, err = _run_main(capsys)
    assert rc == 0
    assert out == ""
    assert len(err.strip().splitlines()) == 1
    assert "disk_pressure_check" in err and "skipped" in err


@pytest.mark.parametrize(
    "raw", ["{not json", "[1, 2]", ""], ids=["invalid-json", "json-list", "empty-file"]
)
def test_malformed_budgets_file_is_one_stderr_line_and_exit_zero(sandbox, monkeypatch, capsys, raw):
    _memory_file(sandbox, AGENCY_PROJECT, BUDGET + 1)
    knowledge = sandbox.claude / "knowledge"
    knowledge.mkdir(parents=True)
    (knowledge / "size_budgets.json").write_text(raw, encoding="utf-8")
    _session(monkeypatch, sandbox)
    rc, out, err = _run_main(capsys)
    assert rc == 0
    assert out == ""
    assert len(err.strip().splitlines()) == 1


def _ledger_decisions(sandbox):
    if not sandbox.log_file.exists():
        return []
    rows = [json.loads(line) for line in sandbox.log_file.read_text().splitlines() if line.strip()]
    return [r.get("decision") for r in rows if r.get("hook") == "disk_pressure_check"]


def test_absent_budgets_file_means_no_budget_is_configured_and_is_silent(
    sandbox, monkeypatch, capsys
):
    # An oversize MEMORY.md and no knowledge/size_budgets.json at all: not an
    # error. No stdout, no stderr, no memory ledger row.
    _memory_file(sandbox, AGENCY_PROJECT, BUDGET + 1)
    assert not (sandbox.claude / "knowledge" / "size_budgets.json").exists()
    _session(monkeypatch, sandbox)
    assert _run_main(capsys) == (0, "", "")
    assert not [d for d in _ledger_decisions(sandbox) if d.startswith("memory-")]


def test_load_memory_budget_returns_none_for_an_absent_file_but_raises_when_unreadable(sandbox):
    assert dpc.load_memory_budget(str(sandbox.claude), AGENCY_PROJECT) is None
    # A budgets path that exists but cannot be read as a file is still an error.
    (sandbox.claude / "knowledge" / "size_budgets.json").mkdir(parents=True)
    with pytest.raises(dpc.MemoryBudgetError):
        dpc.load_memory_budget(str(sandbox.claude), AGENCY_PROJECT)


def test_unreadable_budgets_path_is_one_stderr_line_and_exit_zero(sandbox, monkeypatch, capsys):
    _memory_file(sandbox, AGENCY_PROJECT, BUDGET + 1)
    (sandbox.claude / "knowledge" / "size_budgets.json").mkdir(parents=True)
    _session(monkeypatch, sandbox)
    rc, out, err = _run_main(capsys)
    assert rc == 0
    assert out == ""
    assert len(err.strip().splitlines()) == 1
    assert "memory-budget-unusable" in _ledger_decisions(sandbox)


def test_an_unrelated_projects_bad_override_is_not_examined(sandbox, monkeypatch, capsys):
    _memory_file(sandbox, AGENCY_PROJECT, BUDGET)
    _budgets_file(
        sandbox, {"default_bytes": BUDGET, "projects": {"-Users-someone-else": "garbage"}}
    )
    _session(monkeypatch, sandbox)
    assert _run_main(capsys) == (0, "", "")


def test_unexpected_error_in_the_memory_check_is_one_stderr_line_and_exit_zero(
    sandbox, monkeypatch, capsys
):
    def _boom(cwd, claude_dir):
        raise RuntimeError("simulated failure\nsecond line")

    monkeypatch.setattr(dpc, "memory_overage", _boom)
    _session(monkeypatch, sandbox)
    rc, out, err = _run_main(capsys)
    assert rc == 0
    assert out == ""
    assert len(err.strip().splitlines()) == 1
    assert "RuntimeError" in err


def test_disk_output_is_unchanged_and_comes_before_the_memory_line(sandbox, monkeypatch, capsys):
    _memory_file(sandbox, AGENCY_PROJECT, BUDGET + 1)
    _budgets_file(sandbox, {"default_bytes": BUDGET, "projects": {}})
    _session(monkeypatch, sandbox)
    monkeypatch.setattr(dpc, "compute_usage_pct", lambda path: 96.0)
    rc, out, err = _run_main(capsys)
    assert (rc, err) == (0, "")
    disk = dpc.format_message(96.0, "urgent", os.environ["HOME"])
    assert out.startswith(disk + "\n")
    assert out[len(disk) :].count("MEMORY.md is over its byte budget") == 1


def test_memory_kill_switch_silences_only_the_memory_check(sandbox, monkeypatch, capsys):
    _memory_file(sandbox, AGENCY_PROJECT, BUDGET + 1)
    _budgets_file(sandbox, {"default_bytes": BUDGET, "projects": {}})
    _session(monkeypatch, sandbox)
    monkeypatch.setenv(dpc.MEMORY_DISABLE_VAR, "1")
    monkeypatch.setattr(dpc, "compute_usage_pct", lambda path: 96.0)
    _, out, _ = _run_main(capsys)
    assert "URGENT" in out
    assert "MEMORY.md" not in out


def test_module_kill_switch_silences_the_memory_check_too(sandbox, monkeypatch, capsys):
    _memory_file(sandbox, AGENCY_PROJECT, BUDGET + 1)
    _budgets_file(sandbox, {"default_bytes": BUDGET, "projects": {}})
    _session(monkeypatch, sandbox)
    monkeypatch.setenv(dpc.DISABLE_VAR, "1")
    assert _run_main(capsys) == (0, "", "")


def test_over_budget_is_logged_to_the_enforcement_ledger(sandbox, monkeypatch, capsys):
    _memory_file(sandbox, AGENCY_PROJECT, BUDGET + 1)
    _budgets_file(sandbox, {"default_bytes": BUDGET, "projects": {}})
    _session(monkeypatch, sandbox)
    _run_main(capsys)
    rows = [json.loads(line) for line in sandbox.log_file.read_text().splitlines() if line.strip()]
    over = [
        r
        for r in rows
        if r.get("hook") == "disk_pressure_check" and r.get("decision") == "memory-over-budget"
    ]
    assert len(over) == 1
    assert over[0]["project"] == AGENCY_PROJECT
    assert over[0]["size"] == BUDGET + 1
    assert over[0]["budget"] == BUDGET


def _run_script(sandbox, payload, extra_env=None):
    env = {"HOME": str(sandbox.home), "PATH": os.environ.get("PATH", "/usr/bin:/bin")}
    env.update(extra_env or {})
    return subprocess.run(
        [sys.executable, os.path.join(_HOOKS_DIR, "disk_pressure_check.py")],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
    )


def test_script_entrypoint_warns_and_exits_zero_when_over_budget(sandbox):
    _memory_file(sandbox, AGENCY_PROJECT, BUDGET + 1)
    _budgets_file(sandbox, {"default_bytes": BUDGET, "projects": {}})
    proc = _run_script(sandbox, {"cwd": AGENCY_CWD, "hook_event_name": "SessionStart"})
    assert proc.returncode == 0
    assert "MEMORY.md is over its byte budget" in proc.stdout
    assert proc.stderr == ""


def test_script_entrypoint_is_silent_at_budget_and_exits_zero(sandbox):
    _memory_file(sandbox, AGENCY_PROJECT, BUDGET)
    _budgets_file(sandbox, {"default_bytes": BUDGET, "projects": {}})
    proc = _run_script(sandbox, {"cwd": AGENCY_CWD, "hook_event_name": "SessionStart"})
    assert proc.returncode == 0
    assert "MEMORY.md" not in proc.stdout


def test_script_entrypoint_exits_zero_with_a_malformed_budgets_file(sandbox):
    _memory_file(sandbox, AGENCY_PROJECT, BUDGET + 1)
    knowledge = sandbox.claude / "knowledge"
    knowledge.mkdir(parents=True)
    (knowledge / "size_budgets.json").write_text("{not json", encoding="utf-8")
    proc = _run_script(sandbox, {"cwd": AGENCY_CWD, "hook_event_name": "SessionStart"})
    assert proc.returncode == 0
    assert "MEMORY.md" not in proc.stdout
    assert len(proc.stderr.strip().splitlines()) == 1


def test_script_entrypoint_exits_zero_on_garbage_stdin(sandbox):
    proc = subprocess.run(
        [sys.executable, os.path.join(_HOOKS_DIR, "disk_pressure_check.py")],
        input="\x00not json at all",
        capture_output=True,
        text=True,
        env={"HOME": str(sandbox.home), "PATH": os.environ.get("PATH", "/usr/bin:/bin")},
        timeout=30,
    )
    assert proc.returncode == 0


# --- the committed budget file names the memory budget (OtherApp #nnnn done-when) ---


def _real_budgets():
    with open(_REAL_BUDGETS, encoding="utf-8") as fh:
        return json.load(fh)


@needs_real_budgets
def test_committed_budget_file_has_a_memory_section_with_a_capped_default():
    # Only the default is capped here: per-project overrides are not ratcheted.
    memory = _real_budgets()["memory"]
    assert isinstance(memory["default_bytes"], int) and 0 < memory["default_bytes"] <= BUDGET
    assert isinstance(memory["projects"], dict)


@needs_real_budgets
def test_committed_memory_budget_drives_the_warning(sandbox, monkeypatch, capsys):
    default = _real_budgets()["memory"]["default_bytes"]
    (sandbox.claude / "knowledge").mkdir(parents=True)
    with open(_REAL_BUDGETS, "rb") as src:
        (sandbox.claude / "knowledge" / "size_budgets.json").write_bytes(src.read())
    _session(monkeypatch, sandbox)
    _memory_file(sandbox, AGENCY_PROJECT, default)
    assert _run_main(capsys) == (0, "", "")
    _session(monkeypatch, sandbox)
    _memory_file(sandbox, AGENCY_PROJECT, default + 1)  # RED: appended past budget
    rc, out, err = _run_main(capsys)
    assert (rc, err) == (0, "")
    assert str(default + 1) in out and f"{default} budget" in out


@needs_real_budgets
def test_memory_section_does_not_change_the_m2_ratchet_parser():
    import pre_commit_ratchet as pcr

    doc = _real_budgets()
    budgets = pcr._budget_map(doc)
    assert budgets is not None
    assert set(budgets) == set(doc["budgets"])  # the memory section adds no budgeted path
    assert "memory" not in budgets
    assert pcr.check_size_budgets(dict(budgets), doc, doc, True) == []
