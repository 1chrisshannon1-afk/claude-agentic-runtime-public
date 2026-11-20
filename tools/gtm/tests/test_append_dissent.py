"""Tests for tools/gtm/append_dissent.py — the validated, atomic dissent-ledger appender.

Ported from the product repo's `scripts/gtm/tests/test_append_dissent.py` (the first 25 tests, bodies
unchanged apart from import wiring) into the runtime (OtherApp #nnnn, Unit E2), plus the tests at the
bottom of this file that cover what the move changed: the manifest-resolved default ledger path, an
exact-bytes check of the append, and a differential check against the original Product appender.

Written against the SAME evaluator-parity contract the sibling `exit_contract.py` enforces (see
`test_gtm_exit_contract.py` for the evaluator's own suite). Each test here is written to be RED
without the corresponding validation/atomicity logic — the rejection tests assert both the nonzero
exit AND that the specific reason is visible on stderr (never just a nonzero code), and the
ledger-shape tests assert the appended content parses via `exit_contract.py`'s own
`_parse_ledger_lines`, never a hand-rolled re-implementation of its rules.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import stat
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

_TOOLS_GTM_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_TOOLS_GTM_DIR))

import append_dissent as append_dissent_module  # noqa: E402  (import after sys.path shim)
from append_dissent import (  # noqa: E402
    DissentRowError,
    append_row,
    build_row,
    main,
)
from exit_contract import (  # noqa: E402
    LedgerError,
    _parse_ledger_lines,
)

_APPENDER_PATH = str(_TOOLS_GTM_DIR / "append_dissent.py")
_RUNTIME_ROOT = _TOOLS_GTM_DIR.parent.parent  # ~/.claude (CLAUDE_DIR for the manifest resolver)
_DEFAULT_MISSION_ID = "gtm_2026_09_10_test"


@pytest.fixture(autouse=True)
def _hermetic_environment(tmp_path, monkeypatch):
    """Pin the two ambient inputs the default-ledger resolver reads, for in-process `main()` calls
    and for every subprocess (which copies `os.environ`):

    - `CLAUDE_DIR` -> this runtime tree, so the manifest resolver never depends on the caller's
      HOME;
    - `GIT_CEILING_DIRECTORIES` -> pytest's per-session tmp root, so a cwd under `tmp_path` can
      never discover an enclosing repository (e.g. when `--basetemp` sits inside one) and
      silently resolve, then WRITE, that repo's ledger. A repo a test builds under `tmp_path` is
      found before the ceiling is reached.

    Same fixture as test_gtm_exit_contract.py's `_hermetic_environment`.
    """
    monkeypatch.setenv("CLAUDE_DIR", str(_RUNTIME_ROOT))
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))


def _ledger_path(tmp_path) -> str:
    return str(tmp_path / "gtm_reviewed.jsonl")


def _read_lines(path: str) -> list[str]:
    with open(path, encoding="utf-8") as f:
        return [line for line in f.read().splitlines() if line.strip()]


def _run_cli(args: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, _APPENDER_PATH, *args],
        capture_output=True,
        text=True,
    )


# ---------------------------------------------------------------------------
# A valid full row appends correctly and stays parseable by exit_contract.py
# ---------------------------------------------------------------------------


def test_valid_full_row_appends_and_parses_via_evaluator(tmp_path):
    ledger = _ledger_path(tmp_path)
    row = build_row(
        mission_id=_DEFAULT_MISSION_ID,
        round_no=1,
        artifact_id="spec-004",
        judge="brand-architect",
        verdict="DISSENT",
        severity="major",
        cause_key="stale_pricing_copy",
        evidence="proposals/web-dev/otherapp/pricing.html:120-180 disagrees with docs/PRICING.md",
        ts="2026-09-10T20:00:00Z",
    )
    append_row(ledger, row)

    lines = _read_lines(ledger)
    assert len(lines) == 1
    parsed = _parse_ledger_lines(lines)  # exit_contract.py's own parser, never a local stand-in
    assert len(parsed) == 1
    assert parsed[0].mission_id == _DEFAULT_MISSION_ID
    assert parsed[0].artifact_id == "spec-004"
    assert parsed[0].judge == "brand-architect"
    assert parsed[0].verdict == "DISSENT"
    assert parsed[0].severity == "major"
    assert parsed[0].cause_key == "stale_pricing_copy"
    assert parsed[0].evidence.startswith("proposals/web-dev/otherapp/pricing.html")


def test_valid_concur_row_needs_no_evidence_or_cause_key(tmp_path):
    """CONCUR rows carry no evidence-or-refuse / cause_key-or-refuse requirement — only DISSENT
    rows do (severity still required and validated on every row)."""
    ledger = _ledger_path(tmp_path)
    row = build_row(
        mission_id=_DEFAULT_MISSION_ID,
        round_no=2,
        artifact_id="spec-004",
        judge="content-strategist",
        verdict="CONCUR",
        severity="minor",
    )
    append_row(ledger, row)

    parsed = _parse_ledger_lines(_read_lines(ledger))
    assert len(parsed) == 1
    assert parsed[0].verdict == "CONCUR"
    assert parsed[0].evidence is None
    assert parsed[0].cause_key is None


def test_cli_end_to_end_valid_row_appends_and_exits_zero(tmp_path):
    ledger = _ledger_path(tmp_path)
    result = _run_cli(
        [
            "--mission-id",
            _DEFAULT_MISSION_ID,
            "--round",
            "1",
            "--artifact-id",
            "spec-010",
            "--judge",
            "seo-architect",
            "--verdict",
            "DISSENT",
            "--severity",
            "minor",
            "--evidence",
            "proposals/web-dev/otherapp/index.html:5-9 missing meta description",
            "--ledger-path",
            ledger,
        ]
    )
    assert result.returncode == 0, result.stderr
    parsed = _parse_ledger_lines(_read_lines(ledger))
    assert len(parsed) == 1
    assert parsed[0].artifact_id == "spec-010"


# ---------------------------------------------------------------------------
# A row missing required evidence on a DISSENT verdict is rejected before writing
# ---------------------------------------------------------------------------


def test_dissent_missing_evidence_rejected_before_write(tmp_path):
    ledger = _ledger_path(tmp_path)
    with pytest.raises(DissentRowError, match="evidence"):
        build_row(
            mission_id=_DEFAULT_MISSION_ID,
            round_no=1,
            artifact_id="spec-005",
            judge="pricing-economist",
            verdict="DISSENT",
            severity="minor",
        )
    # Nothing should have been written — build_row raises before any append_row call happens.
    assert not os.path.exists(ledger)


def test_cli_dissent_missing_evidence_exits_nonzero_with_reason_on_stderr(tmp_path):
    ledger = _ledger_path(tmp_path)
    result = _run_cli(
        [
            "--mission-id",
            _DEFAULT_MISSION_ID,
            "--round",
            "1",
            "--artifact-id",
            "spec-005",
            "--judge",
            "pricing-economist",
            "--verdict",
            "DISSENT",
            "--severity",
            "minor",
            "--ledger-path",
            ledger,
        ]
    )
    assert result.returncode != 0
    assert "evidence" in result.stderr.lower()
    assert not os.path.exists(ledger)  # rejected row must never reach disk


# ---------------------------------------------------------------------------
# A row missing cause_key on a blocker-severity DISSENT is rejected
# ---------------------------------------------------------------------------


def test_blocker_dissent_missing_cause_key_rejected_before_write(tmp_path):
    ledger = _ledger_path(tmp_path)
    with pytest.raises(DissentRowError, match="cause"):
        build_row(
            mission_id=_DEFAULT_MISSION_ID,
            round_no=1,
            artifact_id="spec-006",
            judge="conversion-architect",
            verdict="DISSENT",
            severity="blocker",
            evidence="proposals/web-dev/otherapp/how-it-works.html:200-210 broken CTA",
        )
    assert not os.path.exists(ledger)


def test_cli_blocker_dissent_missing_cause_key_exits_nonzero_with_reason_on_stderr(tmp_path):
    ledger = _ledger_path(tmp_path)
    result = _run_cli(
        [
            "--mission-id",
            _DEFAULT_MISSION_ID,
            "--round",
            "1",
            "--artifact-id",
            "spec-006",
            "--judge",
            "conversion-architect",
            "--verdict",
            "DISSENT",
            "--severity",
            "blocker",
            "--evidence",
            "proposals/web-dev/otherapp/how-it-works.html:200-210 broken CTA",
            "--ledger-path",
            ledger,
        ]
    )
    assert result.returncode != 0
    assert "cause" in result.stderr.lower()
    assert not os.path.exists(ledger)


# ---------------------------------------------------------------------------
# A malformed row that would still fail the evaluator's own parser is caught
# (belt-and-suspenders: re-parses through exit_contract.py's real parser)
# ---------------------------------------------------------------------------


def test_invalid_verdict_rejected_by_argparse_choices():
    result = _run_cli(
        [
            "--mission-id",
            _DEFAULT_MISSION_ID,
            "--round",
            "1",
            "--artifact-id",
            "spec-007",
            "--judge",
            "brand-architect",
            "--verdict",
            "MAYBE",
            "--severity",
            "minor",
        ]
    )
    assert result.returncode != 0
    assert "verdict" in result.stderr.lower() or "invalid choice" in result.stderr.lower()


def test_invalid_severity_rejected_by_argparse_choices():
    result = _run_cli(
        [
            "--mission-id",
            _DEFAULT_MISSION_ID,
            "--round",
            "1",
            "--artifact-id",
            "spec-008",
            "--judge",
            "brand-architect",
            "--verdict",
            "CONCUR",
            "--severity",
            "catastrophic",
        ]
    )
    assert result.returncode != 0
    assert "severity" in result.stderr.lower() or "invalid choice" in result.stderr.lower()


# ---------------------------------------------------------------------------
# Concurrent-append safety: two appends in sequence must both survive intact
# ---------------------------------------------------------------------------


def test_two_sequential_appends_both_survive_no_truncation(tmp_path):
    ledger = _ledger_path(tmp_path)
    row1 = build_row(
        mission_id=_DEFAULT_MISSION_ID,
        round_no=1,
        artifact_id="spec-009",
        judge="brand-architect",
        verdict="CONCUR",
        severity="minor",
    )
    row2 = build_row(
        mission_id=_DEFAULT_MISSION_ID,
        round_no=1,
        artifact_id="spec-009",
        judge="content-strategist",
        verdict="DISSENT",
        severity="major",
        evidence="proposals/web-dev/otherapp/pricing.html:1-5 headline mismatch",
        cause_key="headline_mismatch",
    )
    append_row(ledger, row1)
    append_row(ledger, row2)

    lines = _read_lines(ledger)
    assert len(lines) == 2, "both appended lines must survive — no truncation on the second write"
    parsed = _parse_ledger_lines(lines)
    assert len(parsed) == 2
    judges = {r.judge for r in parsed}
    assert judges == {"brand-architect", "content-strategist"}
    # Each line individually must remain valid JSON (no interleaving/corruption across writes).
    for line in lines:
        json.loads(line)


def test_many_sequential_appends_preserve_all_prior_rows(tmp_path):
    """A longer chain of appends (simulating a multi-round mission) never loses or corrupts an
    earlier row — each append rewrites the full prior content plus one new line, atomically."""
    ledger = _ledger_path(tmp_path)
    judges = ["brand-architect", "content-strategist", "seo-architect", "conversion-architect", "pricing-economist"]
    for i, judge in enumerate(judges, start=1):
        row = build_row(
            mission_id=_DEFAULT_MISSION_ID,
            round_no=1,
            artifact_id="spec-011",
            judge=judge,
            verdict="CONCUR",
            severity="minor",
            ts=f"2026-09-10T20:0{i}:00Z",
        )
        append_row(ledger, row)

    lines = _read_lines(ledger)
    assert len(lines) == len(judges)
    parsed = _parse_ledger_lines(lines)
    assert {r.judge for r in parsed} == set(judges)


def test_append_creates_ledger_and_parent_directory_when_absent(tmp_path):
    """The first row of a fresh mission creates the ledger file (and its directory, if needed) —
    per README.md: 'created by the first mission's first recorded dissent'."""
    ledger = str(tmp_path / "nested" / "gtm_reviewed.jsonl")
    assert not os.path.exists(ledger)
    row = build_row(
        mission_id=_DEFAULT_MISSION_ID,
        round_no=1,
        artifact_id="spec-012",
        judge="brand-architect",
        verdict="CONCUR",
        severity="minor",
    )
    append_row(ledger, row)
    assert os.path.exists(ledger)
    parsed = _parse_ledger_lines(_read_lines(ledger))
    assert len(parsed) == 1


# ---------------------------------------------------------------------------
# A malformed CLI invocation (missing required flag) exits nonzero with a clear
# message, not a traceback
# ---------------------------------------------------------------------------


def test_cli_missing_required_flag_exits_nonzero_with_clear_message_no_traceback():
    result = _run_cli(
        [
            "--round",
            "1",
            "--artifact-id",
            "spec-013",
            "--judge",
            "brand-architect",
            "--verdict",
            "CONCUR",
            "--severity",
            "minor",
        ]
    )
    assert result.returncode != 0
    assert "mission-id" in result.stderr.lower() or "required" in result.stderr.lower()
    assert "Traceback (most recent call last)" not in result.stderr


def test_main_function_missing_flag_returns_nonzero_without_raising(capsys):
    """`main()` itself (not just the subprocess CLI) must return a nonzero code rather than
    raising an uncaught SystemExit or exception out of the function boundary."""
    exit_code = main(
        ["--round", "1", "--artifact-id", "x", "--judge", "y", "--verdict", "CONCUR", "--severity", "minor"]
    )
    assert exit_code != 0
    captured = capsys.readouterr()
    assert "Traceback (most recent call last)" not in captured.err


# ---------------------------------------------------------------------------
# An empty or blank --ledger-path is a usage error that creates nothing (no stray .lock)
# ---------------------------------------------------------------------------


_VALID_ROW_ARGS = [
    "--mission-id",
    _DEFAULT_MISSION_ID,
    "--round",
    "1",
    "--artifact-id",
    "spec-020",
    "--judge",
    "brand-architect",
    "--verdict",
    "CONCUR",
    "--severity",
    "minor",
]


@pytest.mark.parametrize("blank", ["", "   "], ids=["empty", "blank"])
def test_cli_empty_or_blank_ledger_path_is_usage_error_and_creates_no_file(tmp_path, blank):
    """`--ledger-path ""` used to resolve to the cwd and leave a stray `.lock` there before failing.
    It must exit 2, say why, and create nothing in the cwd; a real path then works (recovery)."""
    result = subprocess.run(
        [sys.executable, _APPENDER_PATH, *_VALID_ROW_ARGS, "--ledger-path", blank],
        capture_output=True,
        text=True,
        cwd=str(tmp_path),
    )
    assert result.returncode == 2, result.stderr
    assert "--ledger-path must not be empty or blank" in result.stderr
    assert "Traceback" not in result.stderr
    assert list(tmp_path.iterdir()) == []

    ledger = _ledger_path(tmp_path)
    recovered = _run_cli([*_VALID_ROW_ARGS, "--ledger-path", ledger])
    assert recovered.returncode == 0, recovered.stderr
    assert len(_read_lines(ledger)) == 1


def test_cli_empty_ledger_path_plus_bad_row_exits_2_usage_wins_over_row_rejection(tmp_path):
    """Usage errors are reported before row validation: a DISSENT with no evidence would be exit 1
    on its own, but with an empty --ledger-path the answer is exit 2."""
    bad_row = [a if a != "CONCUR" else "DISSENT" for a in _VALID_ROW_ARGS]  # DISSENT, no --evidence
    result = subprocess.run(
        [sys.executable, _APPENDER_PATH, *bad_row, "--ledger-path", ""],
        capture_output=True,
        text=True,
        cwd=str(tmp_path),
    )
    assert result.returncode == 2, result.stderr
    assert "REJECTED" not in result.stderr
    assert list(tmp_path.iterdir()) == []

    without_path_flag_issue = _run_cli([*bad_row, "--ledger-path", _ledger_path(tmp_path)])
    assert without_path_flag_issue.returncode == 1  # the row alone is still a rejection


@pytest.mark.parametrize("blank", ["", "   "], ids=["empty", "blank"])
def test_append_row_rejects_empty_or_blank_path_before_creating_anything(tmp_path, monkeypatch, blank):
    monkeypatch.chdir(tmp_path)
    row = build_row(
        mission_id=_DEFAULT_MISSION_ID,
        round_no=1,
        artifact_id="spec-021",
        judge="brand-architect",
        verdict="CONCUR",
        severity="minor",
        cause_key=None,
        evidence=None,
        ts=None,
    )
    with pytest.raises(ValueError):
        append_row(blank, row)
    assert list(tmp_path.iterdir()) == []


# ---------------------------------------------------------------------------
# Falsifiability marker rows — mirror exit_contract.py's own tests to prove this
# module's evaluator-parity re-parse actually rejects what the evaluator rejects
# ---------------------------------------------------------------------------


def test_row_passing_build_row_never_raises_ledgererror_from_evaluator(tmp_path):
    """Every row this module accepts must be independently accepted by
    exit_contract.py's own _parse_ledger_lines — this is the evaluator-parity guarantee the
    module docstring promises. A future change to build_row's validation that drifts from the
    evaluator's rules should turn this test red."""
    ledger = _ledger_path(tmp_path)
    row = build_row(
        mission_id=_DEFAULT_MISSION_ID,
        round_no=3,
        artifact_id="spec-014",
        judge="seo-architect",
        verdict="DISSENT",
        severity="blocker",
        cause_key="broken_sitemap",
        evidence="proposals/web-dev/otherapp/sitemap.xml:1-3 stale entries",
    )
    append_row(ledger, row)
    try:
        _parse_ledger_lines(_read_lines(ledger))
    except LedgerError as exc:  # pragma: no cover - this is exactly what must never happen
        pytest.fail(f"a row accepted by build_row was rejected by the evaluator's own parser: {exc}")


# ---------------------------------------------------------------------------
# The re-parse-through-the-evaluator's-own-parser gate is a REAL backstop, not
# dead weight the hand-rolled checks already make redundant (review blocker 2).
#
# Strategy: temporarily widen build_row's hand-rolled VALID_VERDICTS check (by
# monkeypatching the name append_dissent imported into its own module
# namespace) so a verdict value ("MAYBE") that the hand-rolled check would
# normally catch instead sails through it. exit_contract.py's OWN, unpatched
# _parse_ledger_lines still enforces the real VALID_VERDICTS set, so the row
# must be caught by the final re-parse gate instead — proving that gate does
# real, independent work rather than merely re-stating checks already done
# above it. This test is RED if the re-parse gate block (module lines ~133-140
# at review time) is removed, because then nothing left in build_row would
# reject the widened verdict at all.
# ---------------------------------------------------------------------------


def test_reparse_gate_catches_row_that_bypasses_hand_rolled_verdict_check(monkeypatch, tmp_path):
    # Widen ONLY the hand-rolled check's allowed set; exit_contract.py's real, unpatched
    # VALID_VERDICTS (imported separately by the test itself, never patched) is untouched, so its
    # _parse_ledger_lines will still refuse "MAYBE" — exactly the evaluator-parity gap the re-parse
    # gate exists to close.
    monkeypatch.setattr(append_dissent_module, "VALID_VERDICTS", append_dissent_module.VALID_VERDICTS | {"MAYBE"})

    with pytest.raises(DissentRowError, match="evaluator-parity"):
        build_row(
            mission_id=_DEFAULT_MISSION_ID,
            round_no=1,
            artifact_id="spec-015",
            judge="brand-architect",
            verdict="MAYBE",  # passes the widened hand-rolled check; real evaluator still refuses it
            severity="minor",
        )
    # Nothing must reach disk when the re-parse gate is the thing that caught the problem.
    assert not os.path.exists(_ledger_path(tmp_path))


def test_reparse_gate_catches_row_that_bypasses_hand_rolled_severity_check(monkeypatch, tmp_path):
    """Same falsification, on the severity axis instead of verdict, so the gate's coverage is not
    accidentally verdict-specific."""
    monkeypatch.setattr(
        append_dissent_module, "VALID_SEVERITIES", append_dissent_module.VALID_SEVERITIES | {"catastrophic"}
    )

    with pytest.raises(DissentRowError, match="evaluator-parity"):
        build_row(
            mission_id=_DEFAULT_MISSION_ID,
            round_no=1,
            artifact_id="spec-016",
            judge="brand-architect",
            verdict="CONCUR",
            severity="catastrophic",  # passes the widened hand-rolled check; real evaluator refuses it
        )
    assert not os.path.exists(_ledger_path(tmp_path))


# ---------------------------------------------------------------------------
# Concurrent-WRITER safety (review blocker 1): os.replace is atomic for
# READERS only. The read-existing -> compute-new -> write-temp -> replace
# sequence is a lost-update race for concurrent WRITERS without an explicit
# lock spanning the whole sequence. These probes reproduce the reviewer's own
# two shapes (40 concurrent threads within one process; 12 concurrent
# separate OS processes, the realistic marketing-director/Bash invocation
# shape) against the FIXED append_row/CLI and assert zero rows are lost.
# ---------------------------------------------------------------------------


def test_forty_concurrent_threads_all_rows_survive(tmp_path):
    ledger = _ledger_path(tmp_path)
    n = 40

    def _append(i: int) -> None:
        row = build_row(
            mission_id=_DEFAULT_MISSION_ID,
            round_no=1,
            artifact_id=f"spec-thread-{i}",
            judge="brand-architect",
            verdict="CONCUR",
            severity="minor",
            ts=f"2026-09-10T20:{i % 60:02d}:00Z",
        )
        append_row(ledger, row)

    with ThreadPoolExecutor(max_workers=n) as pool:
        list(pool.map(_append, range(n)))

    lines = _read_lines(ledger)
    assert len(lines) == n, f"expected {n} rows, found {len(lines)} — lost {n - len(lines)} to a write race"
    parsed = _parse_ledger_lines(lines)  # ledger must still be fully parseable by the real evaluator
    assert len(parsed) == n
    artifact_ids = {r.artifact_id for r in parsed}
    assert artifact_ids == {f"spec-thread-{i}" for i in range(n)}


def test_twelve_concurrent_processes_all_rows_survive(tmp_path):
    """The realistic shape: separate OS processes (as real marketing-director dispatches invoking
    this CLI via separate Bash calls actually are), not just threads within one Python process."""
    ledger = _ledger_path(tmp_path)
    n = 12

    procs = []
    for i in range(n):
        args = [
            "--mission-id",
            _DEFAULT_MISSION_ID,
            "--round",
            "1",
            "--artifact-id",
            f"spec-proc-{i}",
            "--judge",
            "content-strategist",
            "--verdict",
            "CONCUR",
            "--severity",
            "minor",
            "--ledger-path",
            ledger,
        ]
        proc = subprocess.Popen(
            [sys.executable, _APPENDER_PATH, *args],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        procs.append(proc)

    results = [proc.communicate(timeout=30) for proc in procs]
    returncodes = [proc.returncode for proc in procs]
    assert all(rc == 0 for rc in returncodes), (
        f"expected all {n} processes to exit 0, got {returncodes}; stderr: {[err for _, err in results if err]}"
    )

    lines = _read_lines(ledger)
    assert len(lines) == n, f"expected {n} rows, found {len(lines)} — lost {n - len(lines)} to a write race"
    parsed = _parse_ledger_lines(lines)
    assert len(parsed) == n
    artifact_ids = {r.artifact_id for r in parsed}
    assert artifact_ids == {f"spec-proc-{i}" for i in range(n)}


# ---------------------------------------------------------------------------
# Permission preservation across concurrent-safe replace (review finding 3):
# tempfile.mkstemp creates at 0600; os.replace must not silently downgrade an
# existing ledger's real mode.
# ---------------------------------------------------------------------------


def test_append_preserves_existing_ledger_permissions(tmp_path):
    ledger = _ledger_path(tmp_path)
    row1 = build_row(
        mission_id=_DEFAULT_MISSION_ID,
        round_no=1,
        artifact_id="spec-017",
        judge="brand-architect",
        verdict="CONCUR",
        severity="minor",
    )
    append_row(ledger, row1)
    os.chmod(ledger, 0o644)
    assert stat.S_IMODE(os.stat(ledger).st_mode) == 0o644

    row2 = build_row(
        mission_id=_DEFAULT_MISSION_ID,
        round_no=2,
        artifact_id="spec-017",
        judge="content-strategist",
        verdict="CONCUR",
        severity="minor",
    )
    append_row(ledger, row2)

    assert stat.S_IMODE(os.stat(ledger).st_mode) == 0o644, (
        "append_row must preserve the ledger's existing permission bits across the replace, "
        "not silently downgrade to tempfile.mkstemp's 0600"
    )


# ---------------------------------------------------------------------------
# --ts validation (review finding 4): garbage timestamps are rejected, not
# silently written.
# ---------------------------------------------------------------------------


def test_unparseable_ts_rejected_before_write(tmp_path):
    ledger = _ledger_path(tmp_path)
    with pytest.raises(DissentRowError, match="ts"):
        build_row(
            mission_id=_DEFAULT_MISSION_ID,
            round_no=1,
            artifact_id="spec-018",
            judge="brand-architect",
            verdict="CONCUR",
            severity="minor",
            ts="not-a-timestamp",
        )
    assert not os.path.exists(ledger)


def test_cli_unparseable_ts_exits_nonzero_with_reason_on_stderr(tmp_path):
    ledger = _ledger_path(tmp_path)
    result = _run_cli(
        [
            "--mission-id",
            _DEFAULT_MISSION_ID,
            "--round",
            "1",
            "--artifact-id",
            "spec-019",
            "--judge",
            "brand-architect",
            "--verdict",
            "CONCUR",
            "--severity",
            "minor",
            "--ts",
            "garbage",
            "--ledger-path",
            ledger,
        ]
    )
    assert result.returncode != 0
    assert "ts" in result.stderr.lower()
    assert not os.path.exists(ledger)


def test_valid_iso_ts_with_z_suffix_accepted():
    row = build_row(
        mission_id=_DEFAULT_MISSION_ID,
        round_no=1,
        artifact_id="spec-020",
        judge="brand-architect",
        verdict="CONCUR",
        severity="minor",
        ts="2026-09-10T20:00:00Z",
    )
    assert row["ts"] == "2026-09-10T20:00:00Z"


# ---------------------------------------------------------------------------
# Whitespace-only optional fields (review finding 5): rejected explicitly,
# never silently dropped as if the field were absent.
# ---------------------------------------------------------------------------


def test_whitespace_only_cause_key_rejected_not_silently_dropped():
    """A whitespace-only cause_key on a non-blocker DISSENT has no pre-existing
    cause_key-or-refuse check to fall through to (that check only fires for severity=blocker) — so
    this specifically exercises the new whitespace-only-field rejection added for finding 5, not
    the older blocker-only requirement."""
    with pytest.raises(DissentRowError, match="cause_key"):
        build_row(
            mission_id=_DEFAULT_MISSION_ID,
            round_no=1,
            artifact_id="spec-021",
            judge="brand-architect",
            verdict="DISSENT",
            severity="major",
            cause_key="   ",
            evidence="proposals/web-dev/otherapp/pricing.html:1-5 headline mismatch",
        )


def test_whitespace_only_evidence_rejected_not_silently_dropped():
    with pytest.raises(DissentRowError, match="evidence"):
        build_row(
            mission_id=_DEFAULT_MISSION_ID,
            round_no=1,
            artifact_id="spec-022",
            judge="brand-architect",
            verdict="DISSENT",
            severity="minor",
            evidence="   ",
        )


# ===========================================================================
# Everything below is NEW in the runtime port (not among the 25 ported tests).
# ===========================================================================


# ---------------------------------------------------------------------------
# Default ledger path is resolved through the repo manifest (gtm.missions_dir),
# never a path baked into the module. Real git repo + real manifest + real CLI
# subprocess, mirroring test_gtm_exit_contract.py's own resolver tests.
# Gate/recovery pairing: an unresolvable default fails loud (exit 3 for a missing
# manifest, exit 4 for a malformed one; nothing written), and the SAME repo
# succeeds once the manifest is present and valid.
# ---------------------------------------------------------------------------

_MISSIONS_DIR_REL = "docs/gtm_missions"


def _minimal_manifest(missions_dir_rel: str = _MISSIONS_DIR_REL) -> dict:
    """The smallest manifest that satisfies repo_manifest.py's checks for the keys touched here.
    Inline on purpose: this suite must not depend on any file outside itself."""
    return {
        "schema_version": 1,
        "product": {"name": "ExampleApp", "slug": "exampleapp"},
        "github": {"repo": "your-org/your-repo"},
        "gtm": {"missions_dir": missions_dir_rel, "inbox_label": "dept:marketing"},
    }


def _git_repo(tmp_path: Path, name: str = "repo") -> Path:
    repo = tmp_path / name
    repo.mkdir(parents=True)
    subprocess.run(["git", "init", "-q"], cwd=str(repo), check=True)
    return repo


def _write_manifest(repo: Path, missions_dir_rel: str = _MISSIONS_DIR_REL) -> None:
    oversight_dir = repo / ".claude" / "oversight"
    oversight_dir.mkdir(parents=True, exist_ok=True)
    (repo / missions_dir_rel).mkdir(parents=True, exist_ok=True)
    (oversight_dir / "manifest.json").write_text(json.dumps(_minimal_manifest(missions_dir_rel)), encoding="utf-8")


def _valid_cli_args(artifact_id: str) -> list[str]:
    return [
        "--mission-id",
        _DEFAULT_MISSION_ID,
        "--round",
        "1",
        "--artifact-id",
        artifact_id,
        "--judge",
        "brand-architect",
        "--verdict",
        "CONCUR",
        "--severity",
        "minor",
    ]


def _run_cli_in(cwd: Path, args: list[str]) -> subprocess.CompletedProcess:
    """Run the appender CLI from `cwd`. The environment (CLAUDE_DIR, GIT_CEILING_DIRECTORIES) is
    the one `_hermetic_environment` pinned for this test."""
    return subprocess.run(
        [sys.executable, _APPENDER_PATH, *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
    )


def test_omitted_ledger_path_resolves_through_manifest_from_a_subdirectory(tmp_path):
    repo = _git_repo(tmp_path)
    _write_manifest(repo)
    sub = repo / "sub" / "deeper"
    sub.mkdir(parents=True)

    result = _run_cli_in(sub, _valid_cli_args("spec-100"))

    assert result.returncode == 0, f"stdout={result.stdout!r} stderr={result.stderr!r}"
    ledger = repo / _MISSIONS_DIR_REL / "gtm_reviewed.jsonl"
    assert ledger.is_file(), "the row must land at <repo>/<gtm.missions_dir>/gtm_reviewed.jsonl"
    parsed = _parse_ledger_lines(_read_lines(str(ledger)))
    assert [r.artifact_id for r in parsed] == ["spec-100"]
    # Anchored to the repo root named by the manifest, never to the caller's cwd.
    assert not (sub / "gtm_reviewed.jsonl").exists()
    assert list(sub.iterdir()) == []


def test_unresolvable_default_ledger_exits_3_writes_nothing_then_recovers_with_manifest(tmp_path):
    repo = _git_repo(tmp_path)  # a real repo, but no .claude/oversight/manifest.json yet

    blocked = _run_cli_in(repo, _valid_cli_args("spec-101"))

    assert blocked.returncode == 3, f"stdout={blocked.stdout!r} stderr={blocked.stderr!r}"
    assert "manifest-missing" in blocked.stderr or "key-missing" in blocked.stderr
    assert "Traceback (most recent call last)" not in blocked.stderr
    assert list(repo.rglob("gtm_reviewed.jsonl*")) == [], "an unresolvable default must never write a ledger"

    # Recovery twin: the SAME repo, once it carries a manifest, accepts the identical invocation.
    _write_manifest(repo)
    recovered = _run_cli_in(repo, _valid_cli_args("spec-101"))

    assert recovered.returncode == 0, f"stdout={recovered.stdout!r} stderr={recovered.stderr!r}"
    ledger = repo / _MISSIONS_DIR_REL / "gtm_reviewed.jsonl"
    assert [r.artifact_id for r in _parse_ledger_lines(_read_lines(str(ledger)))] == ["spec-101"]


def test_main_returns_3_rather_than_raising_when_default_ledger_unresolvable(monkeypatch, tmp_path, capsys):
    """`main()` keeps its int-return contract on the resolver-failure path: the evaluator's
    resolver calls sys.exit(3) (or 4), and main() must hand that back as a return value (the same
    way it does for argparse's SystemExit), never let SystemExit escape the function."""
    not_a_repo = tmp_path / "plain"
    not_a_repo.mkdir()
    monkeypatch.chdir(not_a_repo)

    exit_code = main(_valid_cli_args("spec-102"))

    assert exit_code == 3
    assert "Traceback (most recent call last)" not in capsys.readouterr().err
    assert list(not_a_repo.iterdir()) == []


def test_invalid_row_is_rejected_with_exit_1_even_when_default_ledger_is_unresolvable(monkeypatch, tmp_path, capsys):
    """Validation runs BEFORE ledger-path resolution (documented in the module docstring), so a bad
    row is reported as a bad row (exit 1, reason on stderr) in a cwd with no manifest, not masked by
    the resolver's exit 3."""
    not_a_repo = tmp_path / "plain"
    not_a_repo.mkdir()
    monkeypatch.chdir(not_a_repo)

    exit_code = main(
        [
            "--mission-id",
            _DEFAULT_MISSION_ID,
            "--round",
            "1",
            "--artifact-id",
            "spec-103",
            "--judge",
            "brand-architect",
            "--verdict",
            "DISSENT",
            "--severity",
            "minor",
        ]
    )

    assert exit_code == 1
    assert "evidence" in capsys.readouterr().err.lower()
    assert list(not_a_repo.iterdir()) == []


def test_malformed_manifest_exits_4_writes_nothing_then_recovers_with_a_valid_manifest(tmp_path):
    """`repo_manifest.py get` exits 4 (`manifest-invalid`) for a manifest that is present but not
    valid JSON. The appender must relay 4 (distinct from 3, "no manifest / no key / not a repo"),
    write nothing, and accept the identical invocation once the manifest is repaired."""
    repo = _git_repo(tmp_path)
    oversight_dir = repo / ".claude" / "oversight"
    oversight_dir.mkdir(parents=True)
    (oversight_dir / "manifest.json").write_text("{ this is not json", encoding="utf-8")

    blocked = _run_cli_in(repo, _valid_cli_args("spec-105"))

    assert blocked.returncode == 4, f"stdout={blocked.stdout!r} stderr={blocked.stderr!r}"
    assert "manifest-invalid" in blocked.stderr
    assert "Traceback (most recent call last)" not in blocked.stderr
    assert list(repo.rglob("gtm_reviewed.jsonl*")) == [], "an invalid manifest must never cause a ledger write"

    # Recovery twin: repair the manifest in place and the SAME invocation succeeds.
    _write_manifest(repo)
    recovered = _run_cli_in(repo, _valid_cli_args("spec-105"))

    assert recovered.returncode == 0, f"stdout={recovered.stdout!r} stderr={recovered.stderr!r}"
    ledger = repo / _MISSIONS_DIR_REL / "gtm_reviewed.jsonl"
    assert [r.artifact_id for r in _parse_ledger_lines(_read_lines(str(ledger)))] == ["spec-105"]


@pytest.mark.parametrize("resolver_exit", [0, None, 1, 2, "boom"], ids=lambda v: f"exit-{v!r}")
def test_unexpected_resolver_exit_is_remapped_to_3_never_read_as_success(monkeypatch, tmp_path, capsys, resolver_exit):
    """The resolver's contract is exit 3 or 4. Anything else it could raise out of
    `_resolve_default_ledger_path` — above all a bare SystemExit(0), which a caller would read as
    "appended" while nothing was written — must come back as exit 3 with a diagnostic on stderr.
    (The real resolver never exits 0, so this one case needs a stub to be reachable at all.)"""

    def _stub_resolver() -> str:
        raise SystemExit(resolver_exit)

    monkeypatch.setattr(append_dissent_module, "_resolve_default_ledger_path", _stub_resolver)
    monkeypatch.chdir(tmp_path)

    exit_code = main(_valid_cli_args("spec-106"))

    assert exit_code == 3
    err = capsys.readouterr().err
    assert "unexpected resolver exit" in err
    assert list(tmp_path.iterdir()) == [], "a remapped resolver failure must never write a ledger"


@pytest.mark.parametrize("resolver_exit", [3, 4], ids=lambda v: f"exit-{v}")
def test_resolver_contract_exit_codes_3_and_4_are_relayed_verbatim(monkeypatch, tmp_path, capsys, resolver_exit):
    """The two codes the resolver actually uses pass through unchanged, with no extra diagnostic
    from main() (the resolver already printed its own)."""

    def _stub_resolver() -> str:
        raise SystemExit(resolver_exit)

    monkeypatch.setattr(append_dissent_module, "_resolve_default_ledger_path", _stub_resolver)
    monkeypatch.chdir(tmp_path)

    assert main(_valid_cli_args("spec-107")) == resolver_exit
    assert "unexpected resolver exit" not in capsys.readouterr().err
    assert list(tmp_path.iterdir()) == []


def test_help_documents_resolver_exit_codes_3_and_4():
    """The CLI contract an operator reads: `--help` names both resolver exit codes."""
    env = dict(os.environ)
    env["COLUMNS"] = "10000"  # no line wrapping, so the assertions below cannot split mid-phrase
    result = subprocess.run([sys.executable, _APPENDER_PATH, "--help"], capture_output=True, text=True, env=env)

    assert result.returncode == 0, result.stderr
    assert "3 = " in result.stdout
    assert "4 = " in result.stdout
    assert "manifest-invalid" in result.stdout


# ---------------------------------------------------------------------------
# Exact-bytes contract of the append (CI-safe: needs no Product checkout). The
# differential test below proves parity with the original appender when one is
# available locally; this one pins the same promise from the spec side.
# ---------------------------------------------------------------------------


def test_append_output_is_prior_bytes_verbatim_plus_exactly_one_json_line(tmp_path):
    ledger = tmp_path / "gtm_reviewed.jsonl"
    # Deliberately awkward prior content: non-ASCII, non-canonical key order and spacing, and NO
    # trailing newline. The appender must carry it forward byte-for-byte (adding only the missing
    # newline separator), never re-serialize it.
    prior = '{"zz":  "café", "a": 1}\n{"mission_id": "x"}'
    ledger.write_bytes(prior.encode("utf-8"))
    row = build_row(
        mission_id=_DEFAULT_MISSION_ID,
        round_no=1,
        artifact_id="spec-104",
        judge="brand-architect",
        verdict="DISSENT",
        severity="major",
        cause_key="café_cause",
        evidence="café evidence",
        ts="2026-10-16T12:00:00Z",
    )

    append_row(str(ledger), row)

    expected = prior + "\n" + json.dumps(row) + "\n"
    assert ledger.read_bytes() == expected.encode("utf-8")
    # One row per line: json.dumps default (ASCII-escaped) keeps the new row on a single line.
    assert ledger.read_bytes().count(b"\n") == 3


# ---------------------------------------------------------------------------
# Differential against the original Product appender, on a copy of the REAL
# Product ledger. Transitional: the original is slated to become a shim over this
# module (OtherApp #nnnn Unit A1). Once it is, the test SKIPS (it detects that the
# original no longer carries its own `_append_row_locked`), because comparing the
# module with itself would pass vacuously. Also skips (with the reason) when no
# Product checkout is present, e.g. in CI. The original is run read-only: bytecode
# writing is disabled so nothing is written into the Product tree, and both
# appenders write only to scratch copies.
# ---------------------------------------------------------------------------

_FIXED_TS = "2026-10-16T12:00:00Z"

_DIFFERENTIAL_ROWS = {
    "concur": [
        "--mission-id",
        "gtm_differential_check",
        "--round",
        "1",
        "--artifact-id",
        "spec-900",
        "--judge",
        "brand-architect",
        "--verdict",
        "CONCUR",
        "--severity",
        "minor",
    ],
    "blocker_dissent_with_non_ascii": [
        "--mission-id",
        "gtm_differential_check",
        "--round",
        "2",
        "--artifact-id",
        "spec-901",
        "--judge",
        "conversion-architect",
        "--verdict",
        "DISSENT",
        "--severity",
        "blocker",
        "--cause-key",
        "café_cta_mismatch",
        "--evidence",
        'pricing page:120-180 says "café — 5★" but the offer page says otherwise',
    ],
}


def _agency_root() -> Path | None:
    """Resolve the Product checkout through the runtime's repo registry (never a hardcoded path)."""
    registry = _RUNTIME_ROOT / "knowledge" / "repo_registry.json"
    try:
        root = json.loads(registry.read_text(encoding="utf-8"))["repos"]["product"]["root"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return Path(root).expanduser()


def _run_without_bytecode(script: str, args: list[str]) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return subprocess.run(
        [sys.executable, "-B", script, *args],
        capture_output=True,
        text=True,
        env=env,
    )


@pytest.mark.parametrize("row_args", list(_DIFFERENTIAL_ROWS.values()), ids=list(_DIFFERENTIAL_ROWS))
def test_runtime_appender_is_byte_identical_to_agency_original_on_a_copy_of_the_real_ledger(tmp_path, row_args):
    product = _agency_root()
    if product is None:
        pytest.skip("no 'product' entry in the runtime repo registry; differential needs a local Product checkout")
    original_script = product / "scripts" / "gtm" / "append_dissent.py"
    real_ledger = product / "plans" / "gtm_missions" / "gtm_reviewed.jsonl"
    for needed in (original_script, real_ledger):
        if not needed.is_file():
            pytest.skip(f"{needed} is absent; differential needs a local Product checkout with the real ledger")
    if not re.search(r"^def _append_row_locked\(", original_script.read_text(encoding="utf-8"), re.MULTILINE):
        pytest.skip(
            f"{original_script} no longer carries its own _append_row_locked (it is a shim over the runtime "
            "module); comparing the module with itself would pass vacuously"
        )

    # Read the real ledger exactly once, into a private snapshot, then copy the snapshot twice. A
    # peer appending to the real ledger between two reads of it would otherwise hand the two
    # appenders different starting bytes and fail this test for a reason that has nothing to do
    # with either appender.
    snapshot = tmp_path / "snapshot.jsonl"
    shutil.copyfile(real_ledger, snapshot)  # the only read of the real file
    ledger_original = tmp_path / "original" / "gtm_reviewed.jsonl"
    ledger_runtime = tmp_path / "runtime" / "gtm_reviewed.jsonl"
    for target in (ledger_original, ledger_runtime):
        target.parent.mkdir()
        shutil.copyfile(snapshot, target)
    before = ledger_original.read_bytes()
    assert before == ledger_runtime.read_bytes()
    assert before.strip(), "the real ledger is empty; the differential would prove nothing"

    shared_args = [*row_args, "--ts", _FIXED_TS]
    result_original = _run_without_bytecode(str(original_script), [*shared_args, "--ledger-path", str(ledger_original)])
    result_runtime = _run_without_bytecode(_APPENDER_PATH, [*shared_args, "--ledger-path", str(ledger_runtime)])
    assert result_original.returncode == 0, result_original.stderr
    assert result_runtime.returncode == 0, result_runtime.stderr

    after_original = ledger_original.read_bytes()
    after_runtime = ledger_runtime.read_bytes()
    # Guard against a vacuous pass: both copies must actually have grown by exactly one new row.
    assert after_runtime.startswith(before)
    assert len(after_runtime) > len(before)
    assert after_runtime.count(b"\n") == before.count(b"\n") + 1
    assert _parse_ledger_lines(after_runtime.decode("utf-8").splitlines()[-1:])[0].ts == _FIXED_TS
    # The actual claim: the two appenders produce the same bytes (and the same permissions).
    assert after_runtime == after_original
    assert stat.S_IMODE(ledger_runtime.stat().st_mode) == stat.S_IMODE(ledger_original.stat().st_mode)
