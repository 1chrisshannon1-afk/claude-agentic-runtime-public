"""Tests for tools/gtm/exit_contract.py — the GTM mission convergence evaluator.

Assertion identifiers under test are ALWAYS the fully-qualified `GTM-CONV-01`, `GTM-CONV-02`,
`GTM-CONV-03` — never the bare `CONV-0N` form, which may be owned by an unrelated product repo's
own estimate-loop evaluator. This test file asserts against real evaluator output, not
tautologies — each test is written to be RED without the corresponding evaluator logic.

Layout: library tests of the assertion logic (explicit `require_scope=False` where scope is not the
subject), then the mechanical-termination, round-validation, mission-scope, mandated-judge and
eval-log tests, then the CLI contract (resolution order, default mission file, exit codes), driven
as real subprocesses against real git repos and manifests.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import exit_contract  # noqa: E402  (import after sys.path shim)
from exit_contract import (  # noqa: E402
    GTM_CONV_01,
    GTM_CONV_02,
    GTM_CONV_03,
    HALT_CONVERGED,
    HALT_MAX_ROUNDS,
    HALT_SNOWBALL,
    evaluate,
    main,
)

DEFAULT_MISSION_ID = "gtm_2026_09_05_test"
FIXED_NOW = datetime(2026, 9, 8, 12, 0, 0, tzinfo=timezone.utc)

_EXIT_CONTRACT_PATH = Path(exit_contract.__file__).resolve()
_TOOLS_GTM_DIR = _EXIT_CONTRACT_PATH.parent
_RUNTIME_ROOT = _TOOLS_GTM_DIR.parent.parent  # the CLAUDE_DIR that holds scripts/repo_manifest.py
_SCRIPTS_DIR = _RUNTIME_ROOT / "scripts"
_REPO_MANIFEST = _SCRIPTS_DIR / "repo_manifest.py"


@pytest.fixture(autouse=True)
def _hermetic_environment(tmp_path, monkeypatch):
    """Pin the two ambient inputs the CLI reads, for in-process `main()` calls and for every
    subprocess (which copies `os.environ`):

    - `CLAUDE_DIR` -> this runtime tree, so the manifest resolver never depends on the caller's
      HOME;
    - `GIT_CEILING_DIRECTORIES` -> pytest's per-session tmp root, so a ledger or cwd under
      `tmp_path` can never discover an enclosing repository (e.g. when `--basetemp` sits inside
      one) and silently pick up ITS manifest. A repo a test builds under `tmp_path` is found
      before the ceiling is reached.
    """
    monkeypatch.setenv("CLAUDE_DIR", str(_RUNTIME_ROOT))
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))


def _write_ledger(tmp_path, rows):
    path = os.path.join(tmp_path, "gtm_reviewed.jsonl")
    with open(path, "w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row) + "\n")
    return path


def _write_mission_file(tmp_path, mission_id, artifact_ids, dispatches, filename="mission.json", **extra):
    """Write a mission file. `extra` adds top-level keys (e.g. `rounds=[...]`)."""
    path = os.path.join(str(tmp_path), filename)
    payload = {
        "mission_id": mission_id,
        "artifacts": [{"artifact_id": aid} for aid in artifact_ids],
        "dispatches": dispatches,
        **extra,
    }
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f)
    return path


def _row(
    round_no,
    artifact_id,
    judge,
    verdict,
    severity="minor",
    cause_key=None,
    evidence="marketing/website/templates/index.html:1-10 some evidence",
    mission_id=DEFAULT_MISSION_ID,
    ts="2026-09-05T00:00:00Z",
):
    row = {
        "mission_id": mission_id,
        "round": round_no,
        "artifact_id": artifact_id,
        "judge": judge,
        "verdict": verdict,
        "severity": severity,
        "ts": ts,
    }
    if cause_key is not None:
        row["cause_key"] = cause_key
    if verdict == "DISSENT":
        # DISSENT rows require resolvable evidence per the evidence-or-refuse rule; only omit it
        # deliberately in the dedicated rejection test below. The default evidence string here is
        # deliberately citation-shaped (a file path + locator) so it never trips the softer
        # DEGRADED-GROUNDING heuristic in tests that aren't exercising that assertion.
        row["evidence"] = evidence
    return row


@pytest.fixture
def tmp_ledger_dir(tmp_path):
    return str(tmp_path)


# ---------------------------------------------------------------------------
# GTM-CONV-01 — zero blocker-severity distinct recurring cause_keys (window=1)
# ---------------------------------------------------------------------------


def test_gtm_conv01_met_when_no_recurring_blocker_cause(tmp_ledger_dir):
    """A blocker dissent appearing for the first time in the current round is NOT yet
    "recurring" — GTM-CONV-01 should read MET."""
    rows = [
        _row(
            1, "spec-001", "brand-architect", "DISSENT", severity="blocker", cause_key="stale_copy"
        ),
    ]
    ledger = _write_ledger(tmp_ledger_dir, rows)
    # require_scope=False: isolation test of GTM-CONV-01 alone; deliberately
    # not proving mission scope (no mandated_judges/artifact_ids/mission_file), so this
    # is not a real mission evaluation.
    result = evaluate(ledger, mission_id=DEFAULT_MISSION_ID, current_round=1, require_scope=False)
    assert result.evaluable
    assert result.assertions[GTM_CONV_01] is True


def test_gtm_conv01_not_met_when_blocker_cause_recurs_across_rounds(tmp_ledger_dir):
    """The SAME blocker-severity cause_key open in round 1 and still open (re-dissented) in
    round 2 is a recurring cause — GTM-CONV-01 must read NOT met."""
    rows = [
        _row(
            1, "spec-001", "brand-architect", "DISSENT", severity="blocker", cause_key="stale_copy"
        ),
        _row(
            2, "spec-001", "brand-architect", "DISSENT", severity="blocker", cause_key="stale_copy"
        ),
    ]
    ledger = _write_ledger(tmp_ledger_dir, rows)
    # require_scope=False: isolation test of GTM-CONV-01 alone; deliberately
    # not proving mission scope (no mandated_judges/artifact_ids/mission_file), so this
    # is not a real mission evaluation.
    result = evaluate(ledger, mission_id=DEFAULT_MISSION_ID, current_round=2, require_scope=False)
    assert result.evaluable
    assert result.assertions[GTM_CONV_01] is False


# ---------------------------------------------------------------------------
# GTM-CONV-02 — zero fix-caused regressions
# ---------------------------------------------------------------------------


def test_gtm_conv02_met_when_no_regression(tmp_ledger_dir):
    """A pair that CONCURred in round 1 and stays silent (or CONCURs again) in round 2 has not
    regressed — GTM-CONV-02 should read MET."""
    rows = [
        _row(1, "spec-002", "conversion-architect", "CONCUR"),
        _row(2, "spec-002", "conversion-architect", "CONCUR"),
    ]
    ledger = _write_ledger(tmp_ledger_dir, rows)
    # require_scope=False: isolation test of GTM-CONV-02 alone; deliberately
    # not proving mission scope (no mandated_judges/artifact_ids/mission_file), so this
    # is not a real mission evaluation.
    result = evaluate(ledger, mission_id=DEFAULT_MISSION_ID, current_round=2, require_scope=False)
    assert result.evaluable
    assert result.assertions[GTM_CONV_02] is True


def test_gtm_conv02_not_met_when_fix_wave_causes_new_dissent(tmp_ledger_dir):
    """A pair that CONCURred in round N-1 but gets a NEW DISSENT in round N (another artifact's
    fix broke something this judge had already accepted) is a fix-caused regression —
    GTM-CONV-02 must read NOT met."""
    rows = [
        _row(1, "spec-003", "seo-architect", "CONCUR"),
        _row(
            2, "spec-003", "seo-architect", "DISSENT", severity="major", cause_key="regressed_meta"
        ),
    ]
    ledger = _write_ledger(tmp_ledger_dir, rows)
    # require_scope=False: isolation test of GTM-CONV-02 alone; deliberately
    # not proving mission scope (no mandated_judges/artifact_ids/mission_file), so this
    # is not a real mission evaluation.
    result = evaluate(ledger, mission_id=DEFAULT_MISSION_ID, current_round=2, require_scope=False)
    assert result.evaluable
    assert result.assertions[GTM_CONV_02] is False


# ---------------------------------------------------------------------------
# GTM-CONV-03 — every mandated judge verdicted every in-scope artifact AND zero open dissents
# ---------------------------------------------------------------------------


def test_gtm_conv03_met_when_all_judges_verdicted_and_no_open_dissents(tmp_ledger_dir):
    rows = [
        _row(1, "spec-004", "brand-architect", "CONCUR"),
        _row(1, "spec-004", "content-strategist", "CONCUR"),
    ]
    ledger = _write_ledger(tmp_ledger_dir, rows)
    result = evaluate(
        ledger,
        mission_id=DEFAULT_MISSION_ID,
        current_round=1,
        mandated_judges={"brand-architect", "content-strategist"},
        artifact_ids={"spec-004"},
    )
    assert result.evaluable
    assert result.assertions[GTM_CONV_03] is True


def test_gtm_conv03_not_met_when_a_mandated_judge_never_verdicted_an_artifact(tmp_ledger_dir):
    """content-strategist never reviewed spec-004 in the current round — coverage is incomplete,
    GTM-CONV-03 must read NOT met even though the one recorded verdict is a clean CONCUR."""
    rows = [
        _row(1, "spec-004", "brand-architect", "CONCUR"),
    ]
    ledger = _write_ledger(tmp_ledger_dir, rows)
    result = evaluate(
        ledger,
        mission_id=DEFAULT_MISSION_ID,
        current_round=1,
        mandated_judges={"brand-architect", "content-strategist"},
        artifact_ids={"spec-004"},
    )
    assert result.evaluable
    assert result.assertions[GTM_CONV_03] is False


# ---------------------------------------------------------------------------
# UNEVALUABLE — missing / empty / malformed-line ledgers (never a silent "met")
# ---------------------------------------------------------------------------


def test_uneval_missing_ledger_file(tmp_ledger_dir):
    missing_path = os.path.join(tmp_ledger_dir, "does_not_exist.jsonl")
    # require_scope=False so the LEDGER failure is what is refused (not the missing scope proof).
    result = evaluate(missing_path, mission_id=DEFAULT_MISSION_ID, require_scope=False)
    assert result.evaluable is False
    assert result.reason is not None
    assert "GTM convergence" not in result.summary_line()
    assert result.summary_line().startswith("UNEVALUABLE:")
    assert "ledger file does not exist" in result.reason


def test_uneval_empty_ledger_file(tmp_ledger_dir):
    path = os.path.join(tmp_ledger_dir, "gtm_reviewed.jsonl")
    with open(path, "w", encoding="utf-8") as f:
        f.write("")
    # require_scope=False so the LEDGER failure is what is refused (not the missing scope proof).
    result = evaluate(path, mission_id=DEFAULT_MISSION_ID, require_scope=False)
    assert result.evaluable is False
    assert result.summary_line().startswith("UNEVALUABLE:")
    assert "empty" in result.reason


def test_uneval_malformed_line(tmp_ledger_dir):
    path = os.path.join(tmp_ledger_dir, "gtm_reviewed.jsonl")
    with open(path, "w", encoding="utf-8") as f:
        f.write(json.dumps(_row(1, "spec-005", "seo-architect", "CONCUR")) + "\n")
        f.write("{this is not valid json\n")
    # require_scope=False so the LEDGER failure is what is refused (not the missing scope proof).
    result = evaluate(path, mission_id=DEFAULT_MISSION_ID, require_scope=False)
    assert result.evaluable is False
    assert result.summary_line().startswith("UNEVALUABLE:")
    assert "not valid JSON" in result.reason


# ---------------------------------------------------------------------------
# The #nnnn-shaped case — "met" over open dissents MUST fail
# ---------------------------------------------------------------------------


def test_4893_shaped_open_dissents_never_report_met(tmp_ledger_dir):
    """A ledger with real, still-open DISSENTs must NEVER evaluate as fully converged. This is
    the exact class of bug tracked as GH #nnnn against a DIFFERENT, unrelated evaluator: it once
    reported "3 of 3 met" over a ledger holding 9 open dissents because it never actually read
    verdict fields. This evaluator's GTM-CONV-03 leg must report NOT met whenever any open
    dissent pair exists, and the overall met_count must therefore be less than 3."""
    rows = [
        _row(1, "spec-006", "brand-architect", "DISSENT", severity="major", cause_key="c1"),
        _row(1, "spec-007", "content-strategist", "DISSENT", severity="major", cause_key="c2"),
        _row(1, "spec-008", "seo-architect", "DISSENT", severity="minor", cause_key="c3"),
        _row(1, "spec-009", "conversion-architect", "DISSENT", severity="minor", cause_key="c4"),
        _row(1, "spec-010", "pricing-economist", "DISSENT", severity="minor", cause_key="c5"),
        _row(
            1,
            "spec-011",
            "paid-acquisition-strategist",
            "DISSENT",
            severity="minor",
            cause_key="c6",
        ),
        _row(1, "spec-012", "brand-architect", "DISSENT", severity="minor", cause_key="c7"),
        _row(1, "spec-013", "content-strategist", "DISSENT", severity="minor", cause_key="c8"),
        _row(1, "spec-014", "seo-architect", "DISSENT", severity="minor", cause_key="c9"),
    ]
    ledger = _write_ledger(tmp_ledger_dir, rows)
    # require_scope=False: isolation test of the always-on zero-open-dissents guarantee;
    # deliberately not proving mission scope (no mandated_judges/artifact_ids/mission_file), so
    # this is not a real mission evaluation.
    result = evaluate(ledger, mission_id=DEFAULT_MISSION_ID, current_round=1, require_scope=False)
    assert result.evaluable
    assert result.assertions[GTM_CONV_03] is False, (
        "GTM-CONV-03 must be NOT met over 9 real open dissents — a 'met' verdict here is exactly "
        "the #nnnn-class false-positive bug this evaluator exists to prevent."
    )
    assert result.met_count < 3
    assert "3 of 3" not in result.summary_line()


# ---------------------------------------------------------------------------
# Mission isolation (Blocker 1) — the ledger is ONE SHARED FILE across every mission
# ---------------------------------------------------------------------------


def test_mission_isolation_clean_mission_unaffected_by_other_missions_open_dissent(tmp_ledger_dir):
    """A mission that has genuinely converged (all CONCUR) must report MET on every assertion
    even when the SAME ledger file also holds a completely unrelated mission's real open blocker
    dissent. Before the mission_id filter, an unrelated mission's rows leaked into every
    assertion helper and could flip this mission's verdict for no reason connected to its own
    artifacts."""
    rows = [
        # The mission under evaluation: clean, single round, all CONCUR.
        _row(1, "spec-020", "brand-architect", "CONCUR", mission_id="mission_a"),
        _row(1, "spec-020", "content-strategist", "CONCUR", mission_id="mission_a"),
        # A totally different, concurrent mission with a real, still-open blocker dissent.
        _row(
            1,
            "spec-999",
            "seo-architect",
            "DISSENT",
            severity="blocker",
            cause_key="unrelated_blocker",
            mission_id="mission_b",
        ),
    ]
    ledger = _write_ledger(tmp_ledger_dir, rows)
    result = evaluate(
        ledger,
        mission_id="mission_a",
        current_round=1,
        mandated_judges={"brand-architect", "content-strategist"},
        artifact_ids={"spec-020"},
    )
    assert result.evaluable
    assert result.assertions[GTM_CONV_01] is True
    assert result.assertions[GTM_CONV_02] is True
    assert result.assertions[GTM_CONV_03] is True, (
        "mission_a has zero open dissents of its own — mission_b's unrelated open blocker must "
        "never leak into mission_a's GTM-CONV-03 verdict."
    )
    assert result.met_count == 3


def test_mission_isolation_cross_mission_pair_collision_never_closes_a_real_dissent(tmp_ledger_dir):
    """Two DIFFERENT missions can legitimately reuse the same literal (artifact_id, judge) pair
    values (round numbers, judge seat names, and sequential artifact ids are NOT globally unique
    across missions). If mission_id filtering were missing or broken, mission_x's real OPEN
    dissent for (spec-001, brand-architect) could be falsely closed by mission_y's CONCUR for the
    literal same pair values — a cross-mission false "met". Evaluating mission_x must still show
    the dissent OPEN."""
    rows = [
        # mission_x: an open blocker dissent for (spec-001, brand-architect), never resolved.
        _row(
            1,
            "spec-001",
            "brand-architect",
            "DISSENT",
            severity="blocker",
            cause_key="stale_copy",
            mission_id="mission_x",
        ),
        # mission_y: happens to reuse the exact same (artifact_id, judge) pair values, and
        # CONCURs on them — this must NOT be mistaken for a resolution of mission_x's dissent.
        _row(1, "spec-001", "brand-architect", "CONCUR", mission_id="mission_y"),
    ]
    ledger = _write_ledger(tmp_ledger_dir, rows)

    # require_scope=False on both calls: isolation test of mission_id filtering itself, deliberately
    # not proving mission scope -- coverage is not what this test is about.
    result_x = evaluate(ledger, mission_id="mission_x", current_round=1, require_scope=False)
    assert result_x.evaluable
    assert result_x.assertions[GTM_CONV_03] is False, (
        "mission_x's real open dissent for (spec-001, brand-architect) must still read OPEN — "
        "mission_y's CONCUR on the same literal pair values must never close it."
    )

    result_y = evaluate(ledger, mission_id="mission_y", current_round=1, require_scope=False)
    assert result_y.evaluable
    assert result_y.assertions[GTM_CONV_03] is True, (
        "mission_y's own ledger rows are a single clean CONCUR — it should read fully converged "
        "regardless of mission_x's unrelated open dissent on the same pair values."
    )


def test_mission_isolation_zero_rows_for_mission_id_is_uneval_not_silent_met(tmp_ledger_dir):
    """A ledger that parses cleanly but holds no rows at all for the requested mission_id must
    report UNEVALUABLE with a clear reason — never a silent "met" (there is nothing to evaluate)."""
    rows = [
        _row(1, "spec-001", "brand-architect", "CONCUR", mission_id="some_other_mission"),
    ]
    ledger = _write_ledger(tmp_ledger_dir, rows)
    # require_scope=False: isolation test of the zero-rows-for-mission_id refusal specifically --
    # without it the scope refusal would fire first and this would pass for the wrong reason.
    result = evaluate(ledger, mission_id="mission_with_no_rows", current_round=1, require_scope=False)
    assert result.evaluable is False
    assert result.summary_line().startswith("UNEVALUABLE:")
    assert "mission_with_no_rows" in result.reason


# ---------------------------------------------------------------------------
# DEGRADED-GROUNDING boundary — 50% vs 51% (reachable from the real evaluate() path)
# ---------------------------------------------------------------------------
#
# These tests go through the real `evaluate()` path end-to-end (never hand-built LedgerRow
# objects that bypass the parser), proving the flag is genuinely reachable.


def test_degraded_grounding_not_flagged_at_exactly_50_percent(tmp_ledger_dir):
    """Exactly 50% of the round's dissents carrying non-citation-shaped (but non-empty, parsed)
    evidence must NOT trip DEGRADED-GROUNDING — the rule is "MORE THAN 50%"."""
    rows = [
        _row(
            1,
            "a1",
            "j1",
            "DISSENT",
            severity="minor",
            cause_key=None,
            evidence="marketing/website/templates/index.html:12-14 stale claim",
        ),
        _row(
            1,
            "a2",
            "j2",
            "DISSENT",
            severity="minor",
            cause_key=None,
            evidence="this just feels off to me",
        ),
    ]
    ledger = _write_ledger(tmp_ledger_dir, rows)
    # require_scope=False: isolation test of the DEGRADED-GROUNDING heuristic alone; deliberately
    # not proving mission scope (no mandated_judges/artifact_ids/mission_file), so this
    # is not a real mission evaluation.
    result = evaluate(ledger, mission_id=DEFAULT_MISSION_ID, current_round=1, require_scope=False)
    assert result.evaluable
    assert result.degraded_grounding_ratio == pytest.approx(0.5)
    assert result.degraded_grounding is False


def test_degraded_grounding_flagged_above_50_percent(tmp_ledger_dir):
    """Strictly more than 50% of the round's dissents carrying non-citation-shaped evidence DOES
    trip DEGRADED-GROUNDING, reached through the real parse + evaluate() path (never hand-built
    LedgerRow objects that skip the parser)."""
    rows = [
        _row(1, "a1", "j1", "DISSENT", severity="minor", cause_key=None, evidence="seems wrong"),
        _row(1, "a2", "j2", "DISSENT", severity="minor", cause_key=None, evidence="not convinced"),
        _row(
            1,
            "a3",
            "j3",
            "DISSENT",
            severity="minor",
            cause_key=None,
            evidence="marketing/website/templates/index.html:1-2 real citation",
        ),
    ]
    ledger = _write_ledger(tmp_ledger_dir, rows)
    # require_scope=False: isolation test of the DEGRADED-GROUNDING heuristic alone; deliberately
    # not proving mission scope (no mandated_judges/artifact_ids/mission_file), so this
    # is not a real mission evaluation.
    result = evaluate(ledger, mission_id=DEFAULT_MISSION_ID, current_round=1, require_scope=False)
    assert result.evaluable
    assert result.degraded_grounding_ratio == pytest.approx(2 / 3)
    assert result.degraded_grounding is True


# ---------------------------------------------------------------------------
# Evidence-less DISSENT parse rejection
# ---------------------------------------------------------------------------


def test_evidence_less_dissent_is_rejected_not_silently_valid(tmp_ledger_dir):
    """A ledger LINE carrying a DISSENT verdict with no `evidence` field must be rejected at
    parse time (UNEVALUABLE), never silently counted as a valid dissent row."""
    path = os.path.join(tmp_ledger_dir, "gtm_reviewed.jsonl")
    bad_row = {
        "mission_id": DEFAULT_MISSION_ID,
        "round": 1,
        "artifact_id": "spec-099",
        "judge": "brand-architect",
        "verdict": "DISSENT",
        "severity": "blocker",
        "cause_key": "some_cause",
        "ts": "2026-09-05T00:00:00Z",
        # deliberately no "evidence" field
    }
    with open(path, "w", encoding="utf-8") as f:
        f.write(json.dumps(bad_row) + "\n")
    # require_scope=False: isolation test of the evidence-or-refuse parse rule -- scope proof is
    # irrelevant here and would refuse first (with the wrong reason) otherwise.
    result = evaluate(path, mission_id=DEFAULT_MISSION_ID, require_scope=False)
    assert result.evaluable is False
    assert result.summary_line().startswith("UNEVALUABLE:")
    assert "evidence" in result.reason.lower()


# ---------------------------------------------------------------------------
# cause_key required for blocker-severity DISSENTs
# ---------------------------------------------------------------------------


def test_blocker_dissent_missing_cause_key_is_rejected_not_silently_valid(tmp_ledger_dir):
    """A blocker-severity DISSENT with no `cause_key` must be rejected at parse time
    (UNEVALUABLE), never silently accepted with a None cause_key. Without this, the row is
    invisible to GTM-CONV-01's recurrence check (which filters on `r.cause_key` truthiness),
    letting a real recurring blocker silently read as "not recurring"."""
    path = os.path.join(tmp_ledger_dir, "gtm_reviewed.jsonl")
    bad_row = {
        "mission_id": DEFAULT_MISSION_ID,
        "round": 1,
        "artifact_id": "spec-100",
        "judge": "brand-architect",
        "verdict": "DISSENT",
        "severity": "blocker",
        "evidence": "marketing/website/templates/index.html:1-2 real citation",
        "ts": "2026-09-05T00:00:00Z",
        # deliberately no "cause_key" field
    }
    with open(path, "w", encoding="utf-8") as f:
        f.write(json.dumps(bad_row) + "\n")
    # require_scope=False: isolation test of the cause_key-or-refuse parse rule -- scope proof is
    # irrelevant here and would refuse first (with the wrong reason) otherwise.
    result = evaluate(path, mission_id=DEFAULT_MISSION_ID, require_scope=False)
    assert result.evaluable is False
    assert result.summary_line().startswith("UNEVALUABLE:")
    assert "cause_key" in result.reason.lower()


def test_major_or_minor_dissent_without_cause_key_still_allowed(tmp_ledger_dir):
    """Only blocker-severity DISSENTs require a cause_key — a major/minor DISSENT with no
    cause_key must still parse and evaluate cleanly, since GTM-CONV-01's recurrence check never
    depends on non-blocker rows."""
    rows = [
        _row(1, "spec-101", "seo-architect", "DISSENT", severity="major", cause_key=None),
    ]
    ledger = _write_ledger(tmp_ledger_dir, rows)
    # require_scope=False: isolation test of the cause_key-optional-for-non-blocker parse rule;
    # deliberately not proving mission scope (no mandated_judges/artifact_ids/mission_file), so
    # this is not a real mission evaluation.
    result = evaluate(ledger, mission_id=DEFAULT_MISSION_ID, current_round=1, require_scope=False)
    assert result.evaluable


# ---------------------------------------------------------------------------
# CLI --ledger default resolution via repo_manifest.py (new — WS1 repo-agnostic move)
# ---------------------------------------------------------------------------


def test_cli_no_ledger_and_no_manifest_fails_loud_with_manifest_or_key_missing(tmp_path):
    """With no `--ledger` given and a repo whose `.claude/oversight/manifest.json` does not
    exist (or lacks `gtm.missions_dir`), the CLI must exit non-zero and print
    `manifest-missing` or `key-missing` on stderr — never guess a path, never silently fall
    back to a product-repo literal.

    This is RED before the CLI's --ledger default-resolution change (main() had no `--ledger`
    flag and no manifest-shelling default at all — the old positional-arg CLI required
    ledger_path directly and never consulted repo_manifest.py) and GREEN after it. Exercised as
    a real subprocess so the exit code and stderr are the actual CLI contract, not an in-process
    approximation.
    """
    repo = tmp_path / "throwaway_repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=str(repo), check=True)
    # No .claude/oversight/manifest.json anywhere under repo -- deliberately absent.

    env = dict(os.environ)
    env["CLAUDE_DIR"] = str(_TOOLS_GTM_DIR.parent.parent)

    result = subprocess.run(
        [
            sys.executable,
            str(_EXIT_CONTRACT_PATH),
            "--mission-id",
            DEFAULT_MISSION_ID,
        ],
        cwd=str(repo),
        capture_output=True,
        text=True,
        env=env,
    )
    assert result.returncode != 0
    assert "manifest-missing" in result.stderr or "key-missing" in result.stderr


# ---------------------------------------------------------------------------
# Blocker-case combinations added on top of the existing 19 (kept untouched above):
#
# (1) no --ledger, manifest resolves: the default ledger path must be anchored to the REPO
#     ROOT, never the caller's cwd — evaluated from a subdirectory of a repo whose
#     .claude/oversight/manifest.json names a real gtm.missions_dir with a valid one-mission
#     ledger, the CLI must evaluate that mission (stdout starts with "GTM convergence:"),
#     exit 0. Paired with a same-repo, repo-root recovery run producing the identical verdict
#     (the "leave the failure/edge state and reach the intended result" pairing).
# (2) exit codes: an UNEVALUABLE result (nonexistent mission id, or a missing/empty/malformed
#     ledger file passed via --ledger) prints "UNEVALUABLE:" on stdout and exits 2 -- paired
#     with a same-shape recovery run against a valid ledger/mission that exits 0. A resolver
#     failure (cwd not a git repo, or a git repo with no manifest / no gtm.missions_dir key, no
#     --ledger given) exits 3 with "not-a-repo" / "manifest-missing" / "key-missing" in stderr,
#     never a "GTM convergence:" success line -- paired with a recovery run from the SAME repo
#     once cwd is moved back to a properly-manifested root, which succeeds at exit 0.
#
# All helpers below build a real git repo + real .claude/oversight/manifest.json (built inline
# from a minimal dict literal -- never read from a sibling template file, so this suite never
# depends on this machine's home directory or on any file outside this test file) + a real
# one-mission ledger, and drive the CLI as a genuine subprocess (never mocking evaluate() or the
# resolver) so the observed exit code and stdout/stderr are the actual CLI contract, exactly like
# test_cli_no_ledger_and_no_manifest_fails_loud_with_manifest_or_key_missing above.
# ---------------------------------------------------------------------------


def _minimal_manifest(missions_dir_rel="docs/gtm_missions", eval_log_path=None):
    """Build the smallest manifest dict that satisfies repo_manifest.py's `_violations` checks
    for every field these tests actually touch: schema_version, product.{name,slug},
    github.repo, and gtm.{missions_dir,inbox_label}. Deliberately inline (no read of any sibling
    template/file) so this suite is fully self-contained and immune to that file moving or being
    unavailable on a different machine. `eval_log_path` adds the optional `gtm.eval_log_path` key
    (any JSON value, so a test can plant an invalid one)."""
    manifest = {
        "schema_version": 1,
        "product": {"name": "ExampleApp", "slug": "exampleapp"},
        "github": {"repo": "your-org/your-repo"},
        "gtm": {"missions_dir": missions_dir_rel, "inbox_label": "dept:marketing"},
    }
    if eval_log_path is not None:
        manifest["gtm"]["eval_log_path"] = eval_log_path
    return manifest


def _build_manifested_repo(
    tmp_path, subdir_name="repo", missions_dir_rel="docs/gtm_missions", eval_log_path=None
):
    """Create a real git repo at tmp_path/<subdir_name> with a valid
    .claude/oversight/manifest.json (built inline via `_minimal_manifest`, gtm.missions_dir
    pointed at a real created directory under the repo) and return the repo Path. Does not write
    any ledger rows -- callers add those via `_write_ledger_at`."""
    repo = tmp_path / subdir_name
    repo.mkdir(parents=True)
    subprocess.run(["git", "init", "-q"], cwd=str(repo), check=True)
    oversight_dir = repo / ".claude" / "oversight"
    oversight_dir.mkdir(parents=True)
    manifest = _minimal_manifest(missions_dir_rel, eval_log_path)
    (repo / missions_dir_rel).mkdir(parents=True)
    (oversight_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return repo


def _write_default_mission_files(missions_dir: Path, rows) -> None:
    """Write `<missions_dir>/<mission_id>.json` -- the CLI's DEFAULT mission-file path -- for each
    mission id in `rows`, with scope derived from that mission's own rows: every artifact_id is in
    scope, and every judge that appears is mandated (as a dispatch with no `round`, which applies
    to every round). A fixture that proves exactly the scope the ledger covers, so a CLI test that
    is not about coverage evaluates to a real verdict instead of being refused for lack of scope."""
    by_mission: dict[str, list[dict]] = {}
    for row in rows:
        by_mission.setdefault(row["mission_id"], []).append(row)
    for mission_id, mission_rows in by_mission.items():
        payload = {
            "mission_id": mission_id,
            "artifacts": [{"artifact_id": a} for a in sorted({r["artifact_id"] for r in mission_rows})],
            "dispatches": [{"agent_type": j} for j in sorted({r["judge"] for r in mission_rows})],
        }
        (missions_dir / f"{mission_id}.json").write_text(json.dumps(payload), encoding="utf-8")


def _write_ledger_at(missions_dir: Path, rows, with_mission_files: bool = True):
    """Write `gtm_reviewed.jsonl` under `missions_dir`, plus (by default) the default-path mission
    file for each mission in `rows`. Pass `with_mission_files=False` for a test about the
    mission file being absent."""
    path = missions_dir / "gtm_reviewed.jsonl"
    with open(path, "w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row) + "\n")
    if with_mission_files:
        _write_default_mission_files(missions_dir, rows)
    return path


def _run_cli(cwd, args, extra_env=None):
    """Run the exit_contract CLI as a real subprocess.

    (F1, hermeticity) The subprocess must never silently depend on the AMBIENT `CLAUDE_DIR`
    (or its absence) resolving to this machine's real `~/.claude` install -- that dependency is
    invisible under a plain `os.environ` inheritance and only surfaces as a failure under a
    different `HOME` (e.g. CI, or a sandboxed run with `HOME=/tmp/nowhere`), where
    `~/.claude/scripts/repo_manifest.py` does not exist at all. `CLAUDE_DIR` is defaulted here to
    this real runtime tree (`_TOOLS_GTM_DIR.parent.parent`, i.e. `~/.claude`) -- the same
    older convention already used by `test_cli_no_ledger_and_no_manifest_fails_loud_with_manifest_or_key_missing`
    above -- unless the caller's own `extra_env` supplies a `CLAUDE_DIR` override (e.g. the
    Group C "cwd not in any repo" / manifest-missing / key-missing tests, which deliberately
    point `CLAUDE_DIR` elsewhere or rely on this same default to reach a real `repo_manifest.py`)."""
    env = dict(os.environ)
    env.setdefault("CLAUDE_DIR", str(_TOOLS_GTM_DIR.parent.parent))
    if extra_env:
        env.update(extra_env)
    return subprocess.run(
        [sys.executable, str(_EXIT_CONTRACT_PATH), *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        env=env,
    )


# ---------------------------------------------------------------------------
# Group A -- default --ledger resolution must anchor to the repo root, not the caller's cwd
# ---------------------------------------------------------------------------


def test_default_ledger_resolves_from_one_level_subdirectory(tmp_path):
    """RED today (blocker case): running with --mission-id and NO --ledger from a
    subdirectory of a properly-manifested repo must still resolve the ledger relative to the
    REPO ROOT and evaluate the mission -- exit 0, stdout starting with "GTM convergence:"."""
    repo = _build_manifested_repo(tmp_path)
    missions_dir = repo / "docs" / "gtm_missions"
    _write_ledger_at(
        missions_dir,
        [_row(1, "spec-200", "brand-architect", "CONCUR", mission_id="gtm_default_resolve")],
    )
    sub = repo / "sub"
    sub.mkdir()

    result = _run_cli(sub, ["--mission-id", "gtm_default_resolve"])

    assert result.returncode == 0, f"stdout={result.stdout!r} stderr={result.stderr!r}"
    assert result.stdout.startswith("GTM convergence:")


def test_default_ledger_resolves_from_nested_subdirectory(tmp_path):
    """Same blocker case, two directory levels deep, to rule out a fix that only anchors one
    level (e.g. a fix that walks up exactly one parent instead of to the real repo root)."""
    repo = _build_manifested_repo(tmp_path)
    missions_dir = repo / "docs" / "gtm_missions"
    _write_ledger_at(
        missions_dir,
        [_row(1, "spec-201", "seo-architect", "CONCUR", mission_id="gtm_default_resolve_nested")],
    )
    nested = repo / "sub" / "deeper"
    nested.mkdir(parents=True)

    result = _run_cli(nested, ["--mission-id", "gtm_default_resolve_nested"])

    assert result.returncode == 0, f"stdout={result.stdout!r} stderr={result.stderr!r}"
    assert result.stdout.startswith("GTM convergence:")


def test_default_ledger_resolution_recovery_twin_from_repo_root(tmp_path):
    """Recoverability pairing for the two tests above: the SAME repo, evaluated from the repo
    ROOT itself (not a subdirectory), must also succeed at exit 0 with an identical verdict --
    proving the subdirectory cases above are a genuine cwd-independence fix, not an accidental
    side effect that happens to work only from some other directory."""
    repo = _build_manifested_repo(tmp_path)
    missions_dir = repo / "docs" / "gtm_missions"
    _write_ledger_at(
        missions_dir,
        [_row(1, "spec-202", "content-strategist", "CONCUR", mission_id="gtm_root_recovery")],
    )
    sub = repo / "sub"
    sub.mkdir()

    from_subdir = _run_cli(sub, ["--mission-id", "gtm_root_recovery"])
    from_root = _run_cli(repo, ["--mission-id", "gtm_root_recovery"])

    assert from_subdir.returncode == 0
    assert from_root.returncode == 0
    assert from_subdir.stdout == from_root.stdout, (
        "the default-ledger-resolved verdict must be identical whether the CLI is invoked from "
        "the repo root or from a subdirectory of the same repo"
    )


def test_default_ledger_resolution_with_nested_missions_dir_path(tmp_path):
    """The repo-root anchoring fix must correctly join a multi-segment relative
    gtm.missions_dir (e.g. "docs/gtm_missions", the runtime template's own default) against the
    repo root when invoked from a subdirectory -- not just a single-segment directory name,
    which could mask a fix that only handles the trivial case."""
    repo = _build_manifested_repo(tmp_path, missions_dir_rel="docs/gtm_missions/nested/deep")
    missions_dir = repo / "docs" / "gtm_missions" / "nested" / "deep"
    _write_ledger_at(
        missions_dir,
        [_row(1, "spec-203", "pricing-economist", "CONCUR", mission_id="gtm_nested_path")],
    )
    sub = repo / "sub"
    sub.mkdir()

    result = _run_cli(sub, ["--mission-id", "gtm_nested_path"])

    assert result.returncode == 0, f"stdout={result.stdout!r} stderr={result.stderr!r}"
    assert result.stdout.startswith("GTM convergence:")


def test_default_ledger_resolution_matches_explicit_ledger_invocation(tmp_path):
    """Cross-check: the verdict produced by default-ledger resolution (no --ledger, run from a
    subdirectory) must be identical to the verdict produced by an explicit --ledger pointing at
    the exact same file -- proving the resolution path feeds evaluate() the correct file rather
    than merely happening to exit 0 for an unrelated reason (e.g. silently landing on some other
    ledger or an empty one that coincidentally evaluates)."""
    repo = _build_manifested_repo(tmp_path)
    missions_dir = repo / "docs" / "gtm_missions"
    ledger_path = _write_ledger_at(
        missions_dir,
        [
            _row(1, "spec-204", "brand-architect", "DISSENT", severity="blocker", cause_key="x",
                 mission_id="gtm_cross_check"),
        ],
    )
    sub = repo / "sub"
    sub.mkdir()

    via_default = _run_cli(sub, ["--mission-id", "gtm_cross_check"])
    via_explicit = _run_cli(sub, ["--ledger", str(ledger_path), "--mission-id", "gtm_cross_check"])

    assert via_default.returncode == 0
    assert via_explicit.returncode == 0
    assert via_default.stdout == via_explicit.stdout


def test_default_ledger_resolution_honors_claude_dir_override_from_subdirectory(tmp_path):
    """CLAUDE_DIR (which the resolver uses to find repo_manifest.py) must still work correctly
    when combined with a cwd inside a subdirectory of the target repo -- the repo-root
    anchoring fix must not accidentally depend on CLAUDE_DIR pointing at the SAME tree as the
    product repo, since in real usage CLAUDE_DIR is the runtime root and the product repo is a
    completely separate tree."""
    repo = _build_manifested_repo(tmp_path)
    missions_dir = repo / "docs" / "gtm_missions"
    _write_ledger_at(
        missions_dir,
        [_row(1, "spec-205", "conversion-architect", "CONCUR", mission_id="gtm_claude_dir_env")],
    )
    sub = repo / "sub"
    sub.mkdir()

    result = _run_cli(
        sub,
        ["--mission-id", "gtm_claude_dir_env"],
        extra_env={"CLAUDE_DIR": str(_TOOLS_GTM_DIR.parent.parent)},
    )

    assert result.returncode == 0, f"stdout={result.stdout!r} stderr={result.stderr!r}"
    assert result.stdout.startswith("GTM convergence:")


# ---------------------------------------------------------------------------
# Group B -- exit codes for an un-evaluable result: UNEVALUABLE on stdout, exit 2
# ---------------------------------------------------------------------------


def test_cli_exit_code_2_for_nonexistent_mission_id(tmp_path):
    """RED today (blocker case): a nonexistent --mission-id against a real, valid ledger must
    print "UNEVALUABLE:" on stdout and exit with code 2 -- never exit 0, which would be
    indistinguishable from a genuine successful evaluation to any caller checking exit status
    alone."""
    ledger = _write_ledger_at(
        tmp_path,
        [_row(1, "spec-206", "seo-architect", "CONCUR", mission_id="gtm_real_mission")],
    )
    result = _run_cli(
        tmp_path, ["--ledger", str(ledger), "--mission-id", "does-not-exist-anywhere"]
    )

    assert result.returncode == 2, f"stdout={result.stdout!r} stderr={result.stderr!r}"
    assert result.stdout.startswith("UNEVALUABLE:")
    assert "no rows for mission does-not-exist-anywhere" in result.stdout


def test_cli_exit_code_2_for_missing_ledger_file(tmp_path):
    """A --ledger path that does not exist on disk must also print "UNEVALUABLE:" on stdout and
    exit 2, the identical contract as the nonexistent-mission-id case."""
    missing_path = tmp_path / "does_not_exist_at_all.jsonl"
    result = _run_cli(tmp_path, ["--ledger", str(missing_path), "--mission-id", DEFAULT_MISSION_ID])

    assert result.returncode == 2, f"stdout={result.stdout!r} stderr={result.stderr!r}"
    assert result.stdout.startswith("UNEVALUABLE:")
    assert "ledger file does not exist" in result.stdout


def test_cli_exit_code_2_for_empty_ledger_file(tmp_path):
    """An empty --ledger file (exists, zero content) must also exit 2 with "UNEVALUABLE:" on
    stdout -- exercised through the real CLI subprocess, not just the in-process evaluate()
    path already covered by test_uneval_empty_ledger_file above."""
    path = tmp_path / "gtm_reviewed.jsonl"
    path.write_text("", encoding="utf-8")
    result = _run_cli(tmp_path, ["--ledger", str(path), "--mission-id", DEFAULT_MISSION_ID])

    assert result.returncode == 2, f"stdout={result.stdout!r} stderr={result.stderr!r}"
    assert result.stdout.startswith("UNEVALUABLE:")
    assert "empty" in result.stdout


def test_cli_exit_code_2_for_malformed_ledger_line(tmp_path):
    """A ledger file with one valid row followed by a line that fails JSON parsing must also
    exit 2 with "UNEVALUABLE:" on stdout, through the real CLI subprocess."""
    path = tmp_path / "gtm_reviewed.jsonl"
    with open(path, "w", encoding="utf-8") as f:
        f.write(json.dumps(_row(1, "spec-207", "seo-architect", "CONCUR")) + "\n")
        f.write("{not valid json\n")
    result = _run_cli(tmp_path, ["--ledger", str(path), "--mission-id", DEFAULT_MISSION_ID])

    assert result.returncode == 2, f"stdout={result.stdout!r} stderr={result.stderr!r}"
    assert result.stdout.startswith("UNEVALUABLE:")
    assert "not valid JSON" in result.stdout


def test_cli_exit_code_2_is_distinct_from_exit_code_0_success(tmp_path):
    """Direct contrast within one test: the exact same --ledger file evaluated with a real
    mission id exits 0, while evaluated with a nonexistent mission id exits 2 -- proving the
    non-zero exit is caused by the UNEVALUABLE condition itself, not some incidental difference
    between the two invocations (e.g. a different ledger, a different cwd)."""
    ledger = _write_ledger_at(
        tmp_path,
        [_row(1, "spec-208", "content-strategist", "CONCUR", mission_id="gtm_present_mission")],
    )

    ok_result = _run_cli(tmp_path, ["--ledger", str(ledger), "--mission-id", "gtm_present_mission"])
    bad_result = _run_cli(tmp_path, ["--ledger", str(ledger), "--mission-id", "gtm_absent_mission"])

    assert ok_result.returncode == 0
    assert ok_result.stdout.startswith("GTM convergence:")
    assert bad_result.returncode == 2
    assert bad_result.stdout.startswith("UNEVALUABLE:")


def test_recovery_from_uneval_exit_2_to_success_exit_0_same_ledger(tmp_path):
    """Required recoverability pairing for Group B: after hitting the UNEVALUABLE/exit-2 case
    (a nonexistent mission id), the operator can recover by re-running with a real --mission-id
    against the SAME --ledger file and reach a genuine exit-0 success -- the failure state is
    never a dead end."""
    ledger = _write_ledger_at(
        tmp_path,
        [_row(1, "spec-209", "brand-architect", "CONCUR", mission_id="gtm_recoverable_mission")],
    )

    failed = _run_cli(tmp_path, ["--ledger", str(ledger), "--mission-id", "gtm_missing_mission"])
    assert failed.returncode == 2
    assert failed.stdout.startswith("UNEVALUABLE:")

    recovered = _run_cli(
        tmp_path, ["--ledger", str(ledger), "--mission-id", "gtm_recoverable_mission"]
    )
    assert recovered.returncode == 0, f"stdout={recovered.stdout!r} stderr={recovered.stderr!r}"
    assert recovered.stdout.startswith("GTM convergence:")


# ---------------------------------------------------------------------------
# Group C -- resolver failure: exit 3, reason in stderr, never a false success
# ---------------------------------------------------------------------------


def test_cli_exit_code_3_when_cwd_is_not_a_git_repo(tmp_path):
    """RED today (blocker case): with no --ledger given and a cwd that is not inside any git
    repository at all, the CLI must exit 3 with "not-a-repo" in stderr -- never guess a path,
    never silently fall back to some default, never exit 0."""
    not_a_repo = tmp_path / "just_a_plain_directory"
    not_a_repo.mkdir()

    result = _run_cli(not_a_repo, ["--mission-id", DEFAULT_MISSION_ID])

    assert result.returncode == 3, f"stdout={result.stdout!r} stderr={result.stderr!r}"
    assert "not-a-repo" in result.stderr
    assert "GTM convergence:" not in result.stdout


def test_cli_exit_code_3_when_manifest_missing(tmp_path):
    """A real git repo with no .claude/oversight/manifest.json at all must exit 3 with
    "manifest-missing" in stderr when no --ledger is given."""
    repo = tmp_path / "repo_no_manifest"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=str(repo), check=True)

    result = _run_cli(repo, ["--mission-id", DEFAULT_MISSION_ID])

    assert result.returncode == 3, f"stdout={result.stdout!r} stderr={result.stderr!r}"
    assert "manifest-missing" in result.stderr
    assert "GTM convergence:" not in result.stdout


def test_cli_exit_code_3_when_manifest_present_but_missing_gtm_key(tmp_path):
    """A real git repo with a manifest.json that has no `gtm` block at all (a plausible
    real-world manifest that predates the gtm.missions_dir key, or was authored for a repo with
    no GTM department) must exit 3 with "key-missing" in stderr when no --ledger is given --
    never silently treat a missing key as an empty/default missions_dir."""
    repo = tmp_path / "repo_no_gtm_key"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=str(repo), check=True)
    oversight_dir = repo / ".claude" / "oversight"
    oversight_dir.mkdir(parents=True)
    manifest = _minimal_manifest()
    del manifest["gtm"]
    (oversight_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    result = _run_cli(repo, ["--mission-id", DEFAULT_MISSION_ID])

    assert result.returncode == 3, f"stdout={result.stdout!r} stderr={result.stderr!r}"
    assert "key-missing" in result.stderr
    assert "GTM convergence:" not in result.stdout


def test_recovery_from_resolver_failure_exit_3_to_success_exit_0_same_process_tree(tmp_path):
    """Required recoverability pairing for Group C: after hitting the resolver-failure/exit-3
    case (cwd not inside any repo), the operator can recover by re-running the identical CLI
    command from a properly-manifested repo (with a real ledger for the mission) and reach a
    genuine exit-0 success -- the resolver failure is never a dead end, and this also proves the
    exit-3 case was caused by the missing repo/manifest context, not by some other break in the
    CLI itself."""
    not_a_repo = tmp_path / "still_not_a_repo"
    not_a_repo.mkdir()
    failed = _run_cli(not_a_repo, ["--mission-id", "gtm_recovery_after_resolver_failure"])
    assert failed.returncode == 3
    assert "not-a-repo" in failed.stderr

    repo = _build_manifested_repo(tmp_path, subdir_name="repo_for_recovery")
    missions_dir = repo / "docs" / "gtm_missions"
    _write_ledger_at(
        missions_dir,
        [
            _row(
                1,
                "spec-210",
                "paid-acquisition-strategist",
                "CONCUR",
                mission_id="gtm_recovery_after_resolver_failure",
            )
        ],
    )
    recovered = _run_cli(repo, ["--mission-id", "gtm_recovery_after_resolver_failure"])
    assert recovered.returncode == 0, f"stdout={recovered.stdout!r} stderr={recovered.stderr!r}"
    assert recovered.stdout.startswith("GTM convergence:")


def test_cli_exit_code_3_never_prints_uneval_prefix_on_stdout(tmp_path):
    """A resolver failure (exit 3) is a DIFFERENT failure mode from an UNEVALUABLE result
    (exit 2) -- it must never print "UNEVALUABLE:" on stdout, since evaluate() itself is never
    even reached when the ledger path cannot be resolved at all. Conflating the two would make a
    caller unable to distinguish "bad --mission-id/ledger content" from "no manifest/repo
    context" by output shape alone."""
    not_a_repo = tmp_path / "not_a_repo_for_prefix_check"
    not_a_repo.mkdir()

    result = _run_cli(not_a_repo, ["--mission-id", DEFAULT_MISSION_ID])

    assert result.returncode == 3
    assert "UNEVALUABLE:" not in result.stdout
    assert "GTM convergence:" not in result.stdout


def test_cli_exit_code_3_distinct_from_exit_code_2_for_same_mission_id(tmp_path):
    """Direct contrast: the identical --mission-id produces exit 2 (UNEVALUABLE) when a real,
    resolvable --ledger simply has no rows for it, but exit 3 (resolver failure) when no
    --ledger is given and cwd has no manifest at all -- these are genuinely different failure
    classes and must never collapse to the same exit code or output shape."""
    ledger = _write_ledger_at(
        tmp_path,
        [_row(1, "spec-211", "brand-architect", "CONCUR", mission_id="gtm_present_for_contrast")],
    )
    uneval_result = _run_cli(
        tmp_path, ["--ledger", str(ledger), "--mission-id", "gtm_absent_for_contrast"]
    )

    not_a_repo = tmp_path / "no_repo_for_contrast"
    not_a_repo.mkdir()
    resolver_failure_result = _run_cli(
        not_a_repo, ["--mission-id", "gtm_absent_for_contrast"]
    )

    assert uneval_result.returncode == 2
    assert uneval_result.stdout.startswith("UNEVALUABLE:")
    assert resolver_failure_result.returncode == 3
    assert resolver_failure_result.returncode != uneval_result.returncode
    assert "not-a-repo" in resolver_failure_result.stderr


def test_empty_missions_dir_value_is_key_missing_not_silent_cwd_fallback(tmp_path):
    """(B1, 2026-09-09) A manifest whose `gtm.missions_dir` is the EMPTY STRING (a distinct
    outcome from a missing key -- `repo_manifest.py get` exits 0 with empty stdout for a present-
    but-empty value) must be treated identically to a missing key by the CLI's default-ledger
    resolver: exit 3, `key-missing: gtm.missions_dir` in stderr, and NEVER fall through to a bare
    relative "gtm_reviewed.jsonl" that would silently resolve against the CALLER's cwd instead of
    the repo root. Without this guard, a ledger planted at `<repo>/sub/gtm_reviewed.jsonl` and a
    CLI invocation from `<repo>/sub` would silently read that file and print a (wrong, false)
    convergence verdict at exit 0 -- exactly the B1 failure class."""
    repo = _build_manifested_repo(tmp_path, missions_dir_rel="docs/gtm_missions")
    manifest_path = repo / ".claude" / "oversight" / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["gtm"]["missions_dir"] = ""
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    sub = repo / "sub"
    sub.mkdir()
    _write_ledger_at(
        sub, [_row(1, "spec-300", "brand-architect", "CONCUR", mission_id="gtm_empty_missions_dir")]
    )

    result = _run_cli(sub, ["--mission-id", "gtm_empty_missions_dir"])

    assert result.returncode == 3, f"stdout={result.stdout!r} stderr={result.stderr!r}"
    assert "key-missing: gtm.missions_dir" in result.stderr
    assert not result.stdout.startswith("GTM convergence:")


def test_empty_missions_dir_recovery_twin_once_missions_dir_is_set(tmp_path):
    """Recoverability pairing for the empty-`missions_dir` case above: the SAME repo and ledger,
    with `gtm.missions_dir` set to a real relative directory (`sub`, the directory the ledger
    already lives in) instead of the empty string, must evaluate successfully -- exit 0, stdout
    starting with "GTM convergence:" -- proving the exit-3 case above was caused specifically by
    the empty value, not by some other break in the repo/ledger setup."""
    repo = _build_manifested_repo(tmp_path, missions_dir_rel="docs/gtm_missions")
    manifest_path = repo / ".claude" / "oversight" / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["gtm"]["missions_dir"] = "sub"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    sub = repo / "sub"
    sub.mkdir()
    _write_ledger_at(
        sub, [_row(1, "spec-301", "content-strategist", "CONCUR", mission_id="gtm_missions_dir_set")]
    )

    result = _run_cli(sub, ["--mission-id", "gtm_missions_dir_set"])

    assert result.returncode == 0, f"stdout={result.stdout!r} stderr={result.stderr!r}"
    assert result.stdout.startswith("GTM convergence:")


def test_resolver_subprocess_non_contract_exit_code_maps_to_exit_3_resolver_failed(tmp_path):
    """(B2) When `CLAUDE_DIR` points at a directory that has no `scripts/repo_manifest.py` at
    all, the resolver subprocess invocation itself fails at the OS/interpreter level (the Python
    interpreter's own "can't open file" exit, code 2) rather than via `repo_manifest.py`'s own
    contract exit codes (3 for not-a-repo/manifest-missing/key-missing, 4 for a malformed
    manifest). This is NOT the same failure class as an UNEVALUABLE ledger-content result (exit
    2) -- exit 2 is reserved for main()'s own ledger-content failure and must never be silently
    reused here just because the interpreter's exit code happens to also be 2. The CLI must
    distinguish this and exit 3 with `resolver-failed (2)` in stderr, never exit 2 and never a
    false success."""
    empty_claude_dir = tmp_path / "claude_dir_with_no_scripts"
    empty_claude_dir.mkdir()
    # Deliberately no "scripts/repo_manifest.py" under empty_claude_dir at all.

    not_a_repo_needed = tmp_path / "cwd_for_resolver_failed"
    not_a_repo_needed.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=str(not_a_repo_needed), check=True)

    result = _run_cli(
        not_a_repo_needed,
        ["--mission-id", DEFAULT_MISSION_ID],
        extra_env={"CLAUDE_DIR": str(empty_claude_dir)},
    )

    assert result.returncode == 3, f"stdout={result.stdout!r} stderr={result.stderr!r}"
    assert "resolver-failed (2)" in result.stderr
    assert not result.stdout.startswith("GTM convergence:")


def test_default_ledger_resolution_recovery_twin_after_not_a_repo_failure(tmp_path):
    """Recoverability pairing spanning Group A and Group C together: starting from a cwd with
    no repo context at all (exit 3), the operator can `cd` into a properly-manifested repo's
    SUBDIRECTORY (not just its root) and reach a genuine exit-0 evaluation for a real mission --
    confirming the subdirectory-anchoring fix (Group A) is what actually restores service after
    a resolver failure (Group C), not merely a coincidence of running from the repo root."""
    not_a_repo = tmp_path / "no_repo_before_recovery"
    not_a_repo.mkdir()
    failed = _run_cli(not_a_repo, ["--mission-id", "gtm_subdir_after_failure"])
    assert failed.returncode == 3

    repo = _build_manifested_repo(tmp_path, subdir_name="repo_for_subdir_recovery")
    missions_dir = repo / "docs" / "gtm_missions"
    _write_ledger_at(
        missions_dir,
        [_row(1, "spec-212", "trust-architect", "CONCUR", mission_id="gtm_subdir_after_failure")],
    )
    sub = repo / "sub"
    sub.mkdir()

    recovered = _run_cli(sub, ["--mission-id", "gtm_subdir_after_failure"])
    assert recovered.returncode == 0, f"stdout={recovered.stdout!r} stderr={recovered.stderr!r}"
    assert recovered.stdout.startswith("GTM convergence:")


# ---------------------------------------------------------------------------
# P1 (GH #nnnn) — mechanical termination: consecutive_clean_rounds, snowball, halt/halt_reason
# ---------------------------------------------------------------------------


def test_p1_consecutive_clean_rounds_counts_a_trailing_clean_streak(tmp_ledger_dir):
    """Three rounds in a row, each fully converged (all judges verdict the artifact CONCUR, no
    open dissents anywhere) -> consecutive_clean_rounds == 3. This now also HALTs with
    halt_reason='converged' (Finding 5): a streak of 3 clean rounds is >= the default
    min_clean_rounds of 2, so the third, previously-inert stop knob fires."""
    rows = [
        _row(1, "spec-200", "brand-architect", "CONCUR"),
        _row(2, "spec-200", "brand-architect", "CONCUR"),
        _row(3, "spec-200", "brand-architect", "CONCUR"),
    ]
    ledger = _write_ledger(tmp_ledger_dir, rows)
    result = evaluate(
        ledger,
        mission_id=DEFAULT_MISSION_ID,
        current_round=3,
        mandated_judges={"brand-architect"},
        artifact_ids={"spec-200"},
    )
    assert result.evaluable
    assert result.round_count == 3
    assert result.consecutive_clean_rounds == 3
    assert result.halt is True
    assert result.halt_reason == HALT_CONVERGED


def test_p1_consecutive_clean_rounds_stops_at_first_dirty_round_walking_backwards(tmp_ledger_dir):
    """Round 1 has an open dissent (dirty); rounds 2 and 3 are clean. The streak counts backwards
    from round 3 and must stop as soon as it hits round 1's dirt -> streak == 2, not 3."""
    rows = [
        _row(1, "spec-201", "brand-architect", "DISSENT", severity="major", cause_key="c1"),
        _row(2, "spec-201", "brand-architect", "CONCUR"),
        _row(3, "spec-201", "brand-architect", "CONCUR"),
    ]
    ledger = _write_ledger(tmp_ledger_dir, rows)
    result = evaluate(
        ledger,
        mission_id=DEFAULT_MISSION_ID,
        current_round=3,
        mandated_judges={"brand-architect"},
        artifact_ids={"spec-201"},
    )
    assert result.evaluable
    assert result.consecutive_clean_rounds == 2


def test_p1_snowball_true_when_open_pairs_grow_round_over_round(tmp_ledger_dir):
    """Round 1 has one open dissent; round 2 adds a second, unrelated open dissent (net growth) ->
    snowball must be True and halt must be True with halt_reason='snowball'."""
    rows = [
        _row(1, "spec-202", "brand-architect", "DISSENT", severity="major", cause_key="c1"),
        _row(2, "spec-203", "content-strategist", "DISSENT", severity="major", cause_key="c2"),
    ]
    ledger = _write_ledger(tmp_ledger_dir, rows)
    # require_scope=False: isolation test of snowball computation alone, deliberately not proving
    # mission scope — not a real mission evaluation.
    result = evaluate(ledger, mission_id=DEFAULT_MISSION_ID, current_round=2, require_scope=False)
    assert result.evaluable
    assert result.snowball is True
    assert result.halt is True
    assert result.halt_reason == HALT_SNOWBALL


def test_p1_snowball_false_when_open_pairs_shrink_or_hold_steady(tmp_ledger_dir):
    """Round 1 has one open dissent; round 2 resolves it with a CONCUR (net shrink, 1 -> 0) ->
    snowball must be False."""
    rows = [
        _row(1, "spec-204", "brand-architect", "DISSENT", severity="major", cause_key="c1"),
        _row(2, "spec-204", "brand-architect", "CONCUR"),
    ]
    ledger = _write_ledger(tmp_ledger_dir, rows)
    # require_scope=False: isolation test of snowball computation alone, deliberately not proving
    # mission scope — not a real mission evaluation.
    result = evaluate(ledger, mission_id=DEFAULT_MISSION_ID, current_round=2, require_scope=False)
    assert result.evaluable
    assert result.snowball is False


def test_p1_snowball_false_on_round_1_no_prior_round_to_compare(tmp_ledger_dir):
    """Round 1 is the first round in the ledger — there is no prior round to compare open-pair
    counts against, so snowball must default False rather than error or misreport."""
    rows = [
        _row(1, "spec-205", "brand-architect", "DISSENT", severity="major", cause_key="c1"),
    ]
    ledger = _write_ledger(tmp_ledger_dir, rows)
    # require_scope=False: isolation test of snowball computation alone, deliberately not proving
    # mission scope — not a real mission evaluation.
    result = evaluate(ledger, mission_id=DEFAULT_MISSION_ID, current_round=1, require_scope=False)
    assert result.evaluable
    assert result.snowball is False


def test_p1_halt_max_rounds_when_round_count_reaches_the_cap(tmp_ledger_dir):
    """A perfectly healthy, non-snowballing round that has simply reached the round cap must still
    HALT, with halt_reason='max_rounds'."""
    rows = [
        _row(1, "spec-206", "brand-architect", "CONCUR"),
        _row(2, "spec-206", "brand-architect", "CONCUR"),
    ]
    ledger = _write_ledger(tmp_ledger_dir, rows)
    result = evaluate(
        ledger,
        mission_id=DEFAULT_MISSION_ID,
        current_round=2,
        mandated_judges={"brand-architect"},
        artifact_ids={"spec-206"},
        max_rounds=2,
    )
    assert result.evaluable
    assert result.halt is True
    assert result.halt_reason == HALT_MAX_ROUNDS
    assert result.snowball is False


def test_p1_halt_false_on_a_normal_healthy_round(tmp_ledger_dir):
    """A single clean round, well under the round cap, with no snowball -> halt must be False."""
    rows = [
        _row(1, "spec-207", "brand-architect", "CONCUR"),
    ]
    ledger = _write_ledger(tmp_ledger_dir, rows)
    result = evaluate(
        ledger,
        mission_id=DEFAULT_MISSION_ID,
        current_round=1,
        mandated_judges={"brand-architect"},
        artifact_ids={"spec-207"},
        max_rounds=4,
    )
    assert result.evaluable
    assert result.halt is False
    assert result.halt_reason is None


def test_p1_snowball_takes_precedence_over_max_rounds_in_halt_reason(tmp_ledger_dir):
    """A round that is BOTH at the round cap AND snowballing reports halt_reason='snowball' — the
    more actionable signal, per the module's documented precedence."""
    rows = [
        _row(1, "spec-208", "brand-architect", "DISSENT", severity="major", cause_key="c1"),
        _row(2, "spec-209", "content-strategist", "DISSENT", severity="major", cause_key="c2"),
    ]
    ledger = _write_ledger(tmp_ledger_dir, rows)
    # require_scope=False: isolation test of halt-reason precedence alone, deliberately not
    # proving mission scope — not a real mission evaluation.
    result = evaluate(ledger, mission_id=DEFAULT_MISSION_ID, current_round=2, max_rounds=2, require_scope=False)
    assert result.evaluable
    assert result.halt is True
    assert result.halt_reason == HALT_SNOWBALL


def test_p1_halt_line_printed_verbatim_alongside_summary_via_cli(tmp_ledger_dir, capsys):
    """main() must print the halt line verbatim (never swallow a HALT quietly) alongside the
    existing 'N of 3 assertions met' line, when invoked with a valid --mission-file."""
    rows = [
        _row(1, "spec-210", "brand-architect", "CONCUR"),
        _row(2, "spec-210", "brand-architect", "CONCUR"),
    ]
    ledger = _write_ledger(tmp_ledger_dir, rows)
    mission_file = _write_mission_file(
        tmp_ledger_dir,
        DEFAULT_MISSION_ID,
        artifact_ids=["spec-210"],
        dispatches=[{"agent_type": "brand-architect"}],
    )
    exit_code = main(
        [
            "--ledger",
            ledger,
            "--mission-id",
            DEFAULT_MISSION_ID,
            "--round",
            "2",
            "--mission-file",
            mission_file,
            "--max-rounds",
            "2",
        ]
    )
    captured = capsys.readouterr()
    assert exit_code == 0
    assert "GTM convergence: 3 of 3 assertions met" in captured.out
    assert "HALT (max_rounds)" in captured.out


# ---------------------------------------------------------------------------
# P1 — the eval-log ledger (library default: none; the CLI logs only via --eval-log or the manifest key)
# ---------------------------------------------------------------------------


def test_p1_eval_log_appends_one_line_with_injected_now(tmp_ledger_dir):
    """evaluate() appends exactly one JSON line per call, carrying the injected `now` timestamp —
    never a real datetime.now() call inside an untestable path."""
    rows = [_row(1, "spec-211", "brand-architect", "CONCUR")]
    ledger = _write_ledger(tmp_ledger_dir, rows)
    log_path = os.path.join(str(tmp_ledger_dir), "eval_log.jsonl")
    result = evaluate(
        ledger,
        mission_id=DEFAULT_MISSION_ID,
        current_round=1,
        mandated_judges={"brand-architect"},
        artifact_ids={"spec-211"},
        eval_log_path=log_path,
        now=FIXED_NOW,
    )
    assert result.evaluable
    with open(log_path, encoding="utf-8") as f:
        lines = [json.loads(line) for line in f if line.strip()]
    assert len(lines) == 1
    entry = lines[0]
    assert entry["mission_id"] == DEFAULT_MISSION_ID
    assert entry["round"] == 1
    assert entry["met_count"] == result.met_count
    assert entry["open_pairs"] == 0
    assert entry["snowball"] is False
    assert entry["halt"] == result.halt
    assert entry["halt_reason"] == result.halt_reason
    assert entry["ts"] == FIXED_NOW.isoformat()


def test_p1_eval_log_disabled_when_eval_log_path_is_explicitly_none(tmp_ledger_dir):
    """Passing eval_log_path=None explicitly disables logging entirely — no file is created."""
    rows = [_row(1, "spec-212", "brand-architect", "CONCUR")]
    ledger = _write_ledger(tmp_ledger_dir, rows)
    # require_scope=False: isolation test of eval-log-disabling mechanics alone, deliberately not
    # proving mission scope — not a real mission evaluation.
    result = evaluate(
        ledger,
        mission_id=DEFAULT_MISSION_ID,
        current_round=1,
        eval_log_path=None,
        now=FIXED_NOW,
        require_scope=False,
    )
    assert result.evaluable
    assert not os.path.exists(os.path.join(str(tmp_ledger_dir), "gtm_eval_log.jsonl"))


# ---------------------------------------------------------------------------
# P1/P2 interaction (falsifiability) — the ASA's own "one seat, one CONCUR, six mandated" scenario
# ---------------------------------------------------------------------------


def test_p1_p2_interaction_no_clean_streak_when_coverage_was_never_proven(tmp_ledger_dir):
    """Reproduces the ASA's own executed proof: a ledger with a single seat's single CONCUR, but
    SIX mandated judges declared via a real mission file. GTM-CONV-03 must read NOT met (coverage
    incomplete), and the P1 streak/halt fields must reflect that — a round that never proved full
    coverage must NOT count as a clean round, even though the one verdict actually present is a
    clean CONCUR with zero open dissents."""
    rows = [_row(1, "spec-214", "brand-architect", "CONCUR")]
    ledger = _write_ledger(tmp_ledger_dir, rows)
    six_judges = [
        "brand-architect",
        "content-strategist",
        "seo-architect",
        "conversion-architect",
        "pricing-economist",
        "paid-acquisition-strategist",
    ]
    mission_file = _write_mission_file(
        tmp_ledger_dir,
        DEFAULT_MISSION_ID,
        artifact_ids=["spec-214"],
        dispatches=[{"agent_type": j} for j in six_judges],
    )
    result = evaluate(
        ledger,
        mission_id=DEFAULT_MISSION_ID,
        current_round=1,
        mission_file=mission_file,
    )
    assert result.evaluable
    assert result.assertions[GTM_CONV_03] is False
    assert result.met_count < 3
    assert result.consecutive_clean_rounds == 0, (
        "a round that never proved full mandated-judge coverage must not count as a clean round, "
        "even though its one recorded verdict is a clean CONCUR with zero open dissents"
    )


# ---------------------------------------------------------------------------
# P2 (GH #nnnn) — mission-scope enforcement: refuse without proof of scope
# ---------------------------------------------------------------------------


def test_p2_cli_with_correct_mission_file_reports_2_of_3_coverage_incomplete(tmp_ledger_dir, capsys):
    """The SAME ledger, now WITH a correct --mission-file naming 6 mandated judges: GTM-CONV-03
    correctly reads NOT met (only 1 of 6 judges verdicted), so the CLI reports '2 of 3' (GTM-CONV-01
    and GTM-CONV-02 are both trivially met on a single clean CONCUR row with no prior round)."""
    rows = [_row(1, "spec-216", "brand-architect", "CONCUR")]
    ledger = _write_ledger(tmp_ledger_dir, rows)
    six_judges = [
        "brand-architect",
        "content-strategist",
        "seo-architect",
        "conversion-architect",
        "pricing-economist",
        "paid-acquisition-strategist",
    ]
    mission_file = _write_mission_file(
        tmp_ledger_dir,
        DEFAULT_MISSION_ID,
        artifact_ids=["spec-216"],
        dispatches=[{"agent_type": j} for j in six_judges],
    )
    exit_code = main(["--ledger", ledger, "--mission-id", DEFAULT_MISSION_ID, "--round", "1", "--mission-file", mission_file])
    captured = capsys.readouterr()
    assert exit_code == 0
    assert "GTM convergence: 2 of 3 assertions met" in captured.out


def test_p2_mission_file_for_a_different_mission_id_is_uneval_naming_the_mismatch(tmp_ledger_dir, capsys):
    """A --mission-file whose own mission_id does not match the mission being evaluated must
    refuse UNEVALUABLE, naming the mismatch — never silently used anyway."""
    rows = [_row(1, "spec-217", "brand-architect", "CONCUR")]
    ledger = _write_ledger(tmp_ledger_dir, rows)
    mission_file = _write_mission_file(
        tmp_ledger_dir,
        "gtm_some_other_mission",
        artifact_ids=["spec-217"],
        dispatches=[{"agent_type": "brand-architect"}],
    )
    exit_code = main(["--ledger", ledger, "--mission-id", DEFAULT_MISSION_ID, "--round", "1", "--mission-file", mission_file])
    captured = capsys.readouterr()
    assert exit_code == 2
    assert captured.out.startswith("UNEVALUABLE:")
    assert DEFAULT_MISSION_ID in captured.out
    assert "gtm_some_other_mission" in captured.out


def test_p2_malformed_mission_file_is_uneval_not_a_crash(tmp_ledger_dir, capsys):
    """A --mission-file that is not valid JSON must refuse UNEVALUABLE, never raise an uncaught
    exception all the way out of main()."""
    rows = [_row(1, "spec-218", "brand-architect", "CONCUR")]
    ledger = _write_ledger(tmp_ledger_dir, rows)
    mission_file = os.path.join(str(tmp_ledger_dir), "broken_mission.json")
    with open(mission_file, "w", encoding="utf-8") as f:
        f.write("{this is not valid json")
    exit_code = main(["--ledger", ledger, "--mission-id", DEFAULT_MISSION_ID, "--round", "1", "--mission-file", mission_file])
    captured = capsys.readouterr()
    assert exit_code == 2
    assert captured.out.startswith("UNEVALUABLE:")


def test_p2_mission_file_missing_artifacts_key_is_uneval(tmp_ledger_dir):
    """A mission file missing the required 'artifacts' key must refuse UNEVALUABLE naming the
    missing key, not crash with a KeyError."""
    rows = [_row(1, "spec-219", "brand-architect", "CONCUR")]
    ledger = _write_ledger(tmp_ledger_dir, rows)
    mission_file = os.path.join(str(tmp_ledger_dir), "no_artifacts.json")
    with open(mission_file, "w", encoding="utf-8") as f:
        json.dump({"mission_id": DEFAULT_MISSION_ID, "dispatches": []}, f)
    result = evaluate(ledger, mission_id=DEFAULT_MISSION_ID, current_round=1, mission_file=mission_file)
    assert result.evaluable is False
    assert result.summary_line().startswith("UNEVALUABLE:")
    assert "artifacts" in result.reason.lower()


def test_p2_mission_file_missing_dispatches_key_is_uneval(tmp_ledger_dir):
    """A mission file missing the required 'dispatches' key must refuse UNEVALUABLE naming the
    missing key, not crash with a KeyError."""
    rows = [_row(1, "spec-220", "brand-architect", "CONCUR")]
    ledger = _write_ledger(tmp_ledger_dir, rows)
    mission_file = os.path.join(str(tmp_ledger_dir), "no_dispatches.json")
    with open(mission_file, "w", encoding="utf-8") as f:
        json.dump({"mission_id": DEFAULT_MISSION_ID, "artifacts": [{"artifact_id": "spec-220"}]}, f)
    result = evaluate(ledger, mission_id=DEFAULT_MISSION_ID, current_round=1, mission_file=mission_file)
    assert result.evaluable is False
    assert result.summary_line().startswith("UNEVALUABLE:")
    assert "dispatches" in result.reason.lower()


def test_p2_mission_file_missing_file_is_uneval(tmp_ledger_dir):
    """A --mission-file path that does not exist must refuse UNEVALUABLE, not raise FileNotFoundError."""
    rows = [_row(1, "spec-221", "brand-architect", "CONCUR")]
    ledger = _write_ledger(tmp_ledger_dir, rows)
    missing_mission_file = os.path.join(str(tmp_ledger_dir), "does_not_exist.json")
    result = evaluate(ledger, mission_id=DEFAULT_MISSION_ID, current_round=1, mission_file=missing_mission_file)
    assert result.evaluable is False
    assert result.summary_line().startswith("UNEVALUABLE:")


def test_p2_dispatch_with_no_round_field_mandates_every_round(tmp_ledger_dir):
    """A dispatches[] entry with no 'round' field is treated as mandating coverage in every round
    (per the schema's optional-round documentation), not silently excluded from the current
    round's coverage requirement."""
    rows = [
        _row(1, "spec-222", "brand-architect", "CONCUR"),
        _row(1, "spec-222", "content-strategist", "CONCUR"),
    ]
    ledger = _write_ledger(tmp_ledger_dir, rows)
    mission_file = _write_mission_file(
        tmp_ledger_dir,
        DEFAULT_MISSION_ID,
        artifact_ids=["spec-222"],
        dispatches=[
            {"agent_type": "brand-architect"},  # no round -> mandates every round
            {"agent_type": "content-strategist", "round": 1},
        ],
    )
    result = evaluate(ledger, mission_id=DEFAULT_MISSION_ID, current_round=1, mission_file=mission_file)
    assert result.evaluable
    assert result.assertions[GTM_CONV_03] is True


def test_p2_mission_file_takes_precedence_over_directly_supplied_scope(tmp_ledger_dir):
    """When both mission_file and direct mandated_judges/artifact_ids are supplied, the mission
    file is authoritative (it is the proof of scope; a caller-supplied set could be stale or
    wrong)."""
    rows = [_row(1, "spec-223", "brand-architect", "CONCUR")]
    ledger = _write_ledger(tmp_ledger_dir, rows)
    mission_file = _write_mission_file(
        tmp_ledger_dir,
        DEFAULT_MISSION_ID,
        artifact_ids=["spec-223"],
        dispatches=[{"agent_type": "brand-architect"}, {"agent_type": "content-strategist"}],
    )
    result = evaluate(
        ledger,
        mission_id=DEFAULT_MISSION_ID,
        current_round=1,
        mandated_judges={"brand-architect"},  # would report MET if this were used directly
        artifact_ids={"spec-223"},
        mission_file=mission_file,
    )
    assert result.evaluable
    assert result.assertions[GTM_CONV_03] is False, (
        "mission_file's 2-judge mandate must win over the directly-supplied 1-judge set"
    )


# ---------------------------------------------------------------------------
# Blocker 1 (fix round) — evaluate() itself refuses without proof of scope by default
#
# The AA-0122 false-convergence bypass, reproduced live by the reviewer one layer BELOW the CLI:
# a direct evaluate() call with no mission_file/mandated_judges/artifact_ids stayed fully
# permissive and reported "3 of 3 assertions met" over a one-seat, one-CONCUR ledger with no scope
# proof at all — identical in shape to the bypass the CLI's --mission-file requirement was built to
# close, just reachable by skipping the CLI and calling the library function directly.
# ---------------------------------------------------------------------------


def test_blocker1_evaluate_refuses_by_default_with_no_scope_the_reviewers_live_reproduction(tmp_ledger_dir):
    """The reviewer's own live reproduction: a one-seat, one-CONCUR ledger, no mission_file, no
    mandated_judges/artifact_ids, no require_scope override. Before this fix, this call reported
    "GTM convergence: 3 of 3 assertions met" — the exact AA-0122 shape, one layer down from the
    CLI. After the fix, evaluate() must refuse UNEVALUABLE by default."""
    rows = [_row(1, "spec-300", "brand-architect", "CONCUR")]
    ledger = _write_ledger(tmp_ledger_dir, rows)
    result = evaluate(ledger, mission_id=DEFAULT_MISSION_ID, current_round=1)
    assert result.evaluable is False, (
        "evaluate() with no scope proof and no require_scope override must refuse UNEVALUABLE by "
        "default — reporting a verdict here reproduces the AA-0122 false-convergence bypass one "
        "layer below the CLI."
    )
    assert result.summary_line().startswith("UNEVALUABLE:")
    assert "3 of 3" not in result.summary_line()
    assert "scope" in result.reason.lower()


def test_blocker1_require_scope_false_restores_old_permissive_behavior(tmp_ledger_dir):
    """require_scope=False is the explicit, nameable opt-out for deliberate isolation testing — it
    must still permit the old behavior when a caller genuinely wants it (e.g. this test file's own
    single-assertion isolation tests)."""
    rows = [_row(1, "spec-301", "brand-architect", "CONCUR")]
    ledger = _write_ledger(tmp_ledger_dir, rows)
    result = evaluate(ledger, mission_id=DEFAULT_MISSION_ID, current_round=1, require_scope=False)
    assert result.evaluable
    assert result.met_count == 3


def test_blocker1_directly_supplied_scope_satisfies_require_scope(tmp_ledger_dir):
    """Passing mandated_judges + artifact_ids directly (without a mission_file) satisfies
    require_scope=True — the default refusal only fires when NEITHER proof is supplied."""
    rows = [
        _row(1, "spec-302", "brand-architect", "CONCUR"),
        _row(1, "spec-302", "content-strategist", "CONCUR"),
    ]
    ledger = _write_ledger(tmp_ledger_dir, rows)
    result = evaluate(
        ledger,
        mission_id=DEFAULT_MISSION_ID,
        current_round=1,
        mandated_judges={"brand-architect", "content-strategist"},
        artifact_ids={"spec-302"},
    )
    assert result.evaluable
    assert result.met_count == 3


def test_blocker1_mission_file_alone_satisfies_require_scope(tmp_ledger_dir):
    """Passing mission_file (without directly-supplied mandated_judges/artifact_ids) also
    satisfies require_scope=True — this is the CLI's own path, already covered by the P2 tests
    above, re-asserted here explicitly against the require_scope gate."""
    rows = [_row(1, "spec-303", "brand-architect", "CONCUR")]
    ledger = _write_ledger(tmp_ledger_dir, rows)
    mission_file = _write_mission_file(
        tmp_ledger_dir,
        DEFAULT_MISSION_ID,
        artifact_ids=["spec-303"],
        dispatches=[{"agent_type": "brand-architect"}],
    )
    result = evaluate(ledger, mission_id=DEFAULT_MISSION_ID, current_round=1, mission_file=mission_file)
    assert result.evaluable
    assert result.met_count == 3


def test_blocker1_partial_scope_directly_supplied_still_refuses(tmp_ledger_dir):
    """Supplying only ONE of mandated_judges/artifact_ids (not both) does not count as proof of
    scope — require_scope's check is `mandated_judges and artifact_ids` together, matching
    `_mandated_judges_and_zero_open`'s own all-or-nothing treatment of the two."""
    rows = [_row(1, "spec-304", "brand-architect", "CONCUR")]
    ledger = _write_ledger(tmp_ledger_dir, rows)
    result = evaluate(
        ledger,
        mission_id=DEFAULT_MISSION_ID,
        current_round=1,
        mandated_judges={"brand-architect"},
        # artifact_ids deliberately omitted
    )
    assert result.evaluable is False
    assert result.summary_line().startswith("UNEVALUABLE:")


# ---------------------------------------------------------------------------
# Blocker 2 (fix round) — current_round is validated against the ledger's real round range
#
# The reviewer's live reproduction: --round 0 (or current_round=0) on a ledger with 2 open blocker
# dissents in round 1+ suppressed the snowball halt entirely, because every round-scoped helper
# silently degraded to "no rows for round 0 -> zero open pairs / clean" instead of erroring. A
# one-flag way to launder a real HALT into a false CONTINUE.
# ---------------------------------------------------------------------------


def test_blocker2_round_zero_is_refused_not_a_silent_false_continue(tmp_ledger_dir):
    """The reviewer's own live reproduction: a ledger with 2 rounds of open blocker dissents (real
    snowball material), evaluated at --round 0. Before this fix, round 0 silently reported zero
    open pairs and no snowball. After the fix, round 0 is out of range and must refuse
    UNEVALUABLE naming the value and the valid range — never a false CONTINUE."""
    rows = [
        _row(1, "spec-305", "brand-architect", "DISSENT", severity="blocker", cause_key="c1"),
        _row(2, "spec-306", "content-strategist", "DISSENT", severity="blocker", cause_key="c2"),
    ]
    ledger = _write_ledger(tmp_ledger_dir, rows)
    result = evaluate(
        ledger,
        mission_id=DEFAULT_MISSION_ID,
        current_round=0,
        mandated_judges={"brand-architect", "content-strategist"},
        artifact_ids={"spec-305", "spec-306"},
    )
    assert result.evaluable is False, (
        "current_round=0 must be refused UNEVALUABLE, never silently evaluated as a false "
        "CONTINUE over a ledger that actually holds a real snowball in rounds 1-2."
    )
    assert result.summary_line().startswith("UNEVALUABLE:")
    assert "0" in result.reason
    assert "1..2" in result.reason or "1-2" in result.reason.replace("..", "-")


def test_blocker2_negative_round_is_refused(tmp_ledger_dir):
    """A negative current_round is exactly as invalid as zero — refused the same way."""
    rows = [_row(1, "spec-307", "brand-architect", "CONCUR")]
    ledger = _write_ledger(tmp_ledger_dir, rows)
    result = evaluate(
        ledger,
        mission_id=DEFAULT_MISSION_ID,
        current_round=-1,
        mandated_judges={"brand-architect"},
        artifact_ids={"spec-307"},
    )
    assert result.evaluable is False
    assert result.summary_line().startswith("UNEVALUABLE:")


def test_blocker2_round_beyond_ledger_max_is_refused(tmp_ledger_dir):
    """A current_round beyond the highest round the ledger actually has data for is out of range
    (under-mandates coverage silently otherwise, since _load_mission_file round-scopes
    mandated_judges to a round with no data) — refused UNEVALUABLE."""
    rows = [_row(1, "spec-308", "brand-architect", "CONCUR")]
    ledger = _write_ledger(tmp_ledger_dir, rows)
    result = evaluate(
        ledger,
        mission_id=DEFAULT_MISSION_ID,
        current_round=5,
        mandated_judges={"brand-architect"},
        artifact_ids={"spec-308"},
    )
    assert result.evaluable is False
    assert result.summary_line().startswith("UNEVALUABLE:")
    assert "5" in result.reason


def test_blocker2_round_in_range_still_evaluates_normally(tmp_ledger_dir):
    """A current_round genuinely within [1, max round] is unaffected by the validation — normal
    evaluation proceeds exactly as before."""
    rows = [
        _row(1, "spec-309", "brand-architect", "CONCUR"),
        _row(2, "spec-309", "brand-architect", "CONCUR"),
    ]
    ledger = _write_ledger(tmp_ledger_dir, rows)
    result = evaluate(
        ledger,
        mission_id=DEFAULT_MISSION_ID,
        current_round=2,
        mandated_judges={"brand-architect"},
        artifact_ids={"spec-309"},
    )
    assert result.evaluable
    assert result.met_count == 3


def test_blocker2_default_max_round_is_never_out_of_range(tmp_ledger_dir):
    """current_round=None (the default) resolves to the ledger's own max round, which is by
    construction always in range — the validation must never spuriously refuse the default path."""
    rows = [
        _row(1, "spec-310", "brand-architect", "CONCUR"),
        _row(2, "spec-310", "brand-architect", "CONCUR"),
    ]
    ledger = _write_ledger(tmp_ledger_dir, rows)
    result = evaluate(
        ledger,
        mission_id=DEFAULT_MISSION_ID,
        mandated_judges={"brand-architect"},
        artifact_ids={"spec-310"},
    )
    assert result.evaluable
    assert result.round_count == 2


# ---------------------------------------------------------------------------
# Finding 5 (fix round) — min_clean_rounds is the third, previously-inert mechanical stop knob
# ---------------------------------------------------------------------------


def test_finding5_halts_converged_after_min_clean_rounds_reached(tmp_ledger_dir):
    """Two consecutive clean rounds (the default min_clean_rounds) must HALT with
    halt_reason='converged' — previously this knob was computed (consecutive_clean_rounds) but
    never wired into _resolve_halt, so a fully-converged mission just kept burning rounds."""
    rows = [
        _row(1, "spec-311", "brand-architect", "CONCUR"),
        _row(2, "spec-311", "brand-architect", "CONCUR"),
    ]
    ledger = _write_ledger(tmp_ledger_dir, rows)
    result = evaluate(
        ledger,
        mission_id=DEFAULT_MISSION_ID,
        current_round=2,
        mandated_judges={"brand-architect"},
        artifact_ids={"spec-311"},
        max_rounds=10,  # far from the cap, so only the converged knob can explain a HALT here
    )
    assert result.evaluable
    assert result.consecutive_clean_rounds == 2
    assert result.halt is True
    assert result.halt_reason == HALT_CONVERGED


def test_finding5_does_not_halt_converged_below_min_clean_rounds(tmp_ledger_dir):
    """A single clean round (streak of 1) is below the default min_clean_rounds of 2 -> no
    'converged' halt yet."""
    rows = [_row(1, "spec-312", "brand-architect", "CONCUR")]
    ledger = _write_ledger(tmp_ledger_dir, rows)
    result = evaluate(
        ledger,
        mission_id=DEFAULT_MISSION_ID,
        current_round=1,
        mandated_judges={"brand-architect"},
        artifact_ids={"spec-312"},
        max_rounds=10,
    )
    assert result.evaluable
    assert result.consecutive_clean_rounds == 1
    assert result.halt is False
    assert result.halt_reason is None


def test_finding5_min_clean_rounds_is_caller_configurable(tmp_ledger_dir):
    """min_clean_rounds is a real parameter, not hardcoded — raising it to 3 means a streak of 2
    no longer halts as converged."""
    rows = [
        _row(1, "spec-313", "brand-architect", "CONCUR"),
        _row(2, "spec-313", "brand-architect", "CONCUR"),
    ]
    ledger = _write_ledger(tmp_ledger_dir, rows)
    result = evaluate(
        ledger,
        mission_id=DEFAULT_MISSION_ID,
        current_round=2,
        mandated_judges={"brand-architect"},
        artifact_ids={"spec-313"},
        max_rounds=10,
        min_clean_rounds=3,
    )
    assert result.evaluable
    assert result.consecutive_clean_rounds == 2
    assert result.halt is False


def test_finding5_max_rounds_takes_precedence_over_converged(tmp_ledger_dir):
    """A round that is BOTH stably converged AND at the round cap reports halt_reason='max_rounds'
    (the more urgent 'ran out of budget' signal), per the documented precedence: snowball, then
    max_rounds, then converged."""
    rows = [
        _row(1, "spec-314", "brand-architect", "CONCUR"),
        _row(2, "spec-314", "brand-architect", "CONCUR"),
    ]
    ledger = _write_ledger(tmp_ledger_dir, rows)
    result = evaluate(
        ledger,
        mission_id=DEFAULT_MISSION_ID,
        current_round=2,
        mandated_judges={"brand-architect"},
        artifact_ids={"spec-314"},
        max_rounds=2,  # at the cap on round 2, and also a 2-round clean streak
    )
    assert result.evaluable
    assert result.consecutive_clean_rounds == 2
    assert result.halt is True
    assert result.halt_reason == HALT_MAX_ROUNDS, (
        "max_rounds must win over converged in the documented precedence order"
    )


def test_finding5_snowball_takes_precedence_over_converged(tmp_ledger_dir):
    """Snowball remains the top-precedence halt reason even when consecutive_clean_rounds happens
    to be non-zero from an unrelated earlier streak segment — snowball is checked first, always."""
    rows = [
        _row(1, "spec-315", "brand-architect", "CONCUR"),
        _row(2, "spec-315", "brand-architect", "CONCUR"),
        _row(3, "spec-316", "content-strategist", "DISSENT", severity="major", cause_key="c1"),
    ]
    ledger = _write_ledger(tmp_ledger_dir, rows)
    result = evaluate(ledger, mission_id=DEFAULT_MISSION_ID, current_round=3, require_scope=False)
    assert result.evaluable
    assert result.snowball is True
    assert result.halt is True
    assert result.halt_reason == HALT_SNOWBALL


def test_finding5_halt_line_reports_converged_via_cli(tmp_ledger_dir, capsys):
    """main() prints the converged halt verbatim, same as snowball/max_rounds — never silently."""
    rows = [
        _row(1, "spec-317", "brand-architect", "CONCUR"),
        _row(2, "spec-317", "brand-architect", "CONCUR"),
    ]
    ledger = _write_ledger(tmp_ledger_dir, rows)
    mission_file = _write_mission_file(
        tmp_ledger_dir,
        DEFAULT_MISSION_ID,
        artifact_ids=["spec-317"],
        dispatches=[{"agent_type": "brand-architect"}],
    )
    exit_code = main(
        [
            "--ledger",
            ledger,
            "--mission-id",
            DEFAULT_MISSION_ID,
            "--round",
            "2",
            "--mission-file",
            mission_file,
            "--max-rounds",
            "10",
        ]
    )
    captured = capsys.readouterr()
    assert exit_code == 0
    assert "HALT (converged)" in captured.out


# ---------------------------------------------------------------------------
# Finding 4 (fix round) — UNEVALUABLE evaluations are logged too, not silently dropped
# ---------------------------------------------------------------------------


def test_finding4_uneval_result_is_logged_with_status_and_reason(tmp_ledger_dir):
    """An UNEVALUABLE evaluate() call must still append a line to the eval log, distinguishable
    from a real verdict via status='UNEVALUABLE', with the refusal reason carried and the
    verdict-only fields left null."""
    log_path = os.path.join(str(tmp_ledger_dir), "eval_log.jsonl")
    missing_ledger = os.path.join(str(tmp_ledger_dir), "does_not_exist.jsonl")
    result = evaluate(
        missing_ledger,
        mission_id=DEFAULT_MISSION_ID,
        eval_log_path=log_path,
        now=FIXED_NOW,
        require_scope=False,
    )
    assert result.evaluable is False
    with open(log_path, encoding="utf-8") as f:
        lines = [json.loads(line) for line in f if line.strip()]
    assert len(lines) == 1
    entry = lines[0]
    assert entry["status"] == "UNEVALUABLE"
    assert entry["mission_id"] == DEFAULT_MISSION_ID
    assert entry["reason"] == result.reason
    assert entry["met_count"] is None
    assert entry["open_pairs"] is None
    assert entry["halt"] is None
    assert entry["ts"] == FIXED_NOW.isoformat()


def test_finding4_uneval_from_missing_scope_is_logged_with_round_none(tmp_ledger_dir):
    """The require_scope refusal happens before any round is resolved — its log entry's `round`
    field is None (there is nothing to report a round about yet), never a fabricated value."""
    rows = [_row(1, "spec-318", "brand-architect", "CONCUR")]
    ledger = _write_ledger(tmp_ledger_dir, rows)
    log_path = os.path.join(str(tmp_ledger_dir), "eval_log.jsonl")
    result = evaluate(ledger, mission_id=DEFAULT_MISSION_ID, eval_log_path=log_path, now=FIXED_NOW)
    assert result.evaluable is False
    with open(log_path, encoding="utf-8") as f:
        lines = [json.loads(line) for line in f if line.strip()]
    assert len(lines) == 1
    assert lines[0]["status"] == "UNEVALUABLE"
    assert lines[0]["round"] is None


def test_finding4_uneval_out_of_range_round_is_logged_with_the_attempted_round(tmp_ledger_dir):
    """An out-of-range current_round IS known at refusal time (Blocker 2's check) — its log entry
    carries that attempted round, not None, since it's genuinely informative telemetry."""
    rows = [_row(1, "spec-319", "brand-architect", "CONCUR")]
    ledger = _write_ledger(tmp_ledger_dir, rows)
    log_path = os.path.join(str(tmp_ledger_dir), "eval_log.jsonl")
    result = evaluate(
        ledger,
        mission_id=DEFAULT_MISSION_ID,
        current_round=99,
        mandated_judges={"brand-architect"},
        artifact_ids={"spec-319"},
        eval_log_path=log_path,
        now=FIXED_NOW,
    )
    assert result.evaluable is False
    with open(log_path, encoding="utf-8") as f:
        lines = [json.loads(line) for line in f if line.strip()]
    assert len(lines) == 1
    assert lines[0]["status"] == "UNEVALUABLE"
    assert lines[0]["round"] == 99


def test_finding4_eval_log_disabled_suppresses_uneval_logging_too(tmp_ledger_dir):
    """eval_log_path=None disables logging entirely, including for an UNEVALUABLE result — the
    same explicit opt-out applies uniformly to both result shapes."""
    missing_ledger = os.path.join(str(tmp_ledger_dir), "does_not_exist.jsonl")
    result = evaluate(
        missing_ledger,
        mission_id=DEFAULT_MISSION_ID,
        eval_log_path=None,
        now=FIXED_NOW,
        require_scope=False,
    )
    assert result.evaluable is False
    assert not os.path.exists(os.path.join(str(tmp_ledger_dir), "gtm_eval_log.jsonl"))


# ---------------------------------------------------------------------------
# Finding 6 (fix round) — mission-file artifact_id/agent_type must be a genuine non-empty string,
# never str()-coerced (a fail-OPEN edge case: a null-named row would otherwise silently become the
# literal string "None" and satisfy coverage for an artifact/judge that was never really declared).
# ---------------------------------------------------------------------------


def test_finding6_mission_file_null_artifact_id_is_refused_not_coerced(tmp_ledger_dir):
    """An 'artifacts' entry with artifact_id: null must refuse UNEVALUABLE, never silently become
    the literal string 'None' via str() coercion."""
    rows = [_row(1, "spec-320", "brand-architect", "CONCUR")]
    ledger = _write_ledger(tmp_ledger_dir, rows)
    mission_file = os.path.join(str(tmp_ledger_dir), "null_artifact.json")
    with open(mission_file, "w", encoding="utf-8") as f:
        json.dump(
            {
                "mission_id": DEFAULT_MISSION_ID,
                "artifacts": [{"artifact_id": None}],
                "dispatches": [{"agent_type": "brand-architect"}],
            },
            f,
        )
    result = evaluate(ledger, mission_id=DEFAULT_MISSION_ID, current_round=1, mission_file=mission_file)
    assert result.evaluable is False
    assert result.summary_line().startswith("UNEVALUABLE:")
    assert "artifact_id" in result.reason.lower()


def test_finding6_mission_file_empty_string_artifact_id_is_refused(tmp_ledger_dir):
    """An empty-string artifact_id is exactly as invalid as null — refused the same way, since it
    can never match a real ledger row's artifact_id."""
    rows = [_row(1, "spec-321", "brand-architect", "CONCUR")]
    ledger = _write_ledger(tmp_ledger_dir, rows)
    mission_file = os.path.join(str(tmp_ledger_dir), "empty_artifact.json")
    with open(mission_file, "w", encoding="utf-8") as f:
        json.dump(
            {
                "mission_id": DEFAULT_MISSION_ID,
                "artifacts": [{"artifact_id": "  "}],
                "dispatches": [{"agent_type": "brand-architect"}],
            },
            f,
        )
    result = evaluate(ledger, mission_id=DEFAULT_MISSION_ID, current_round=1, mission_file=mission_file)
    assert result.evaluable is False
    assert result.summary_line().startswith("UNEVALUABLE:")


def test_finding6_mission_file_null_agent_type_is_refused_not_coerced(tmp_ledger_dir):
    """A 'dispatches' entry with agent_type: null must refuse UNEVALUABLE, never silently become
    the literal string 'None' and mandate coverage from a judge seat that was never really
    declared."""
    rows = [_row(1, "spec-322", "brand-architect", "CONCUR")]
    ledger = _write_ledger(tmp_ledger_dir, rows)
    mission_file = os.path.join(str(tmp_ledger_dir), "null_agent_type.json")
    with open(mission_file, "w", encoding="utf-8") as f:
        json.dump(
            {
                "mission_id": DEFAULT_MISSION_ID,
                "artifacts": [{"artifact_id": "spec-322"}],
                "dispatches": [{"agent_type": None}],
            },
            f,
        )
    result = evaluate(ledger, mission_id=DEFAULT_MISSION_ID, current_round=1, mission_file=mission_file)
    assert result.evaluable is False
    assert result.summary_line().startswith("UNEVALUABLE:")
    assert "agent_type" in result.reason.lower()


def test_finding6_mission_file_numeric_artifact_id_is_refused_not_coerced(tmp_ledger_dir):
    """A non-string, non-null artifact_id (e.g. a bare integer) is also refused — the fix requires
    a genuine string, not just 'not None'."""
    rows = [_row(1, "spec-323", "brand-architect", "CONCUR")]
    ledger = _write_ledger(tmp_ledger_dir, rows)
    mission_file = os.path.join(str(tmp_ledger_dir), "numeric_artifact.json")
    with open(mission_file, "w", encoding="utf-8") as f:
        json.dump(
            {
                "mission_id": DEFAULT_MISSION_ID,
                "artifacts": [{"artifact_id": 12345}],
                "dispatches": [{"agent_type": "brand-architect"}],
            },
            f,
        )
    result = evaluate(ledger, mission_id=DEFAULT_MISSION_ID, current_round=1, mission_file=mission_file)
    assert result.evaluable is False
    assert result.summary_line().startswith("UNEVALUABLE:")


# ===========================================================================
# Runtime-only tests: per-round mandated judges, the eval-log precedence, and the default mission
# file. (The Product copy had a single judge set for the whole streak, logged by default, and
# required --mission-file.)
# ===========================================================================


def _read_log(path) -> list[dict]:
    return [
        json.loads(line)
        for line in Path(path).read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _files_under(root: Path) -> set[str]:
    """Every regular file under `root` (git's own files excluded), relative and POSIX-style."""
    return {
        p.relative_to(root).as_posix()
        for p in root.rglob("*")
        if p.is_file() and ".git" not in p.relative_to(root).parts
    }


# ---------------------------------------------------------------------------
# Mandated judges are resolved PER ROUND (each streak round uses its own set), and the SCOPE line
# names the rounds that fell back
# ---------------------------------------------------------------------------

_SCOPE_LINE_3_ROUNDS = "SCOPE: inferred rounds [2, 3]; legacy rounds [1]"


def _three_round_rows():
    """Three clean rounds with a different seat set in each: brand alone, then brand+seo, then
    brand+seo+content. Every round is fully covered by ITS OWN mandated set."""
    return [
        _row(1, "spec-a", "brand-architect", "CONCUR"),
        _row(2, "spec-a", "brand-architect", "CONCUR"),
        _row(2, "spec-a", "seo-architect", "CONCUR"),
        _row(3, "spec-a", "brand-architect", "CONCUR"),
        _row(3, "spec-a", "seo-architect", "CONCUR"),
        _row(3, "spec-a", "content-strategist", "CONCUR"),
    ]


def _three_round_dispatches():
    """Round 1 has only a non-converge dispatch for that round (-> the legacy rule); rounds 2 and
    3 each have converge-phase dispatches (-> inferred)."""
    return [
        {"agent_type": "brand-architect", "phase": "produce", "round": 1},
        {"agent_type": "brand-architect", "phase": "converge", "round": 2},
        {"agent_type": "seo-architect", "phase": "converge", "round": 2},
        {"agent_type": "brand-architect", "phase": "converge", "round": 3},
        {"agent_type": "seo-architect", "phase": "converge", "round": 3},
        {"agent_type": "content-strategist", "phase": "converge", "round": 3},
    ]


def test_each_streak_round_uses_its_own_judge_set_and_scope_line_names_fallback_rounds(
    tmp_ledger_dir,
):
    """Round 3 is judged against round 3's seats, round 2 against round 2's, round 1 against
    round 1's -- so all three are clean and the streak is 3. Judging round 2 and 1 against round
    3's three-seat set (one judge set for the whole streak) would find `content-strategist`
    missing from both and cut the streak to 1. Rounds 2 and 3 used converge-dispatch inference and
    round 1 the legacy rule, and the result says so."""
    ledger = _write_ledger(tmp_ledger_dir, _three_round_rows())
    mission_file = _write_mission_file(
        tmp_ledger_dir, DEFAULT_MISSION_ID, ["spec-a"], _three_round_dispatches()
    )
    result = evaluate(
        ledger, mission_id=DEFAULT_MISSION_ID, mission_file=mission_file, max_rounds=10
    )
    assert result.evaluable
    assert result.round_count == 3
    assert result.met_count == 3
    assert result.consecutive_clean_rounds == 3
    assert result.halt is True
    assert result.halt_reason == HALT_CONVERGED
    assert result.scope_fallbacks == {"inferred": [2, 3], "legacy": [1]}
    assert result.scope_line() == _SCOPE_LINE_3_ROUNDS


def test_one_judge_set_for_every_round_is_what_directly_supplied_scope_means(tmp_ledger_dir):
    """The contrast that gives the test above its meaning: a library caller who supplies
    `mandated_judges` directly gets that ONE set applied to every round, so the same three-round
    ledger has a streak of only 1 (rounds 1 and 2 never heard from `content-strategist`) and
    nothing fell back."""
    ledger = _write_ledger(tmp_ledger_dir, _three_round_rows())
    result = evaluate(
        ledger,
        mission_id=DEFAULT_MISSION_ID,
        mandated_judges={"brand-architect", "seo-architect", "content-strategist"},
        artifact_ids={"spec-a"},
        max_rounds=10,
    )
    assert result.evaluable
    assert result.consecutive_clean_rounds == 1
    assert result.scope_fallbacks == {}
    assert result.scope_line() == ""


def test_cli_prints_scope_line_between_the_summary_and_the_halt_line(tmp_ledger_dir, capsys):
    ledger = _write_ledger(tmp_ledger_dir, _three_round_rows())
    mission_file = _write_mission_file(
        tmp_ledger_dir, DEFAULT_MISSION_ID, ["spec-a"], _three_round_dispatches()
    )
    exit_code = main(
        [
            "--ledger",
            ledger,
            "--mission-id",
            DEFAULT_MISSION_ID,
            "--mission-file",
            mission_file,
            "--max-rounds",
            "10",
        ]
    )
    lines = capsys.readouterr().out.splitlines()
    assert exit_code == 0
    assert lines[0] == "GTM convergence: 3 of 3 assertions met"
    assert lines.count(_SCOPE_LINE_3_ROUNDS) == 1, lines
    halt_index = next(i for i, line in enumerate(lines) if line.startswith("HALT (converged)"))
    assert lines.index(_SCOPE_LINE_3_ROUNDS) < halt_index


def test_scope_line_names_only_the_part_that_has_rounds(tmp_ledger_dir):
    """Either half is omitted when empty: all-inferred prints no `legacy` part, all-legacy no
    `inferred` part."""
    rows = [_row(1, "spec-a", "brand-architect", "CONCUR")]
    ledger = _write_ledger(tmp_ledger_dir, rows)

    inferred = evaluate(
        ledger,
        mission_id=DEFAULT_MISSION_ID,
        mission_file=_write_mission_file(
            tmp_ledger_dir,
            DEFAULT_MISSION_ID,
            ["spec-a"],
            [{"agent_type": "brand-architect", "phase": "converge", "round": 1}],
            filename="inferred.json",
        ),
    )
    legacy = evaluate(
        ledger,
        mission_id=DEFAULT_MISSION_ID,
        mission_file=_write_mission_file(
            tmp_ledger_dir,
            DEFAULT_MISSION_ID,
            ["spec-a"],
            [{"agent_type": "brand-architect"}],
            filename="legacy.json",
        ),
    )
    assert inferred.scope_line() == "SCOPE: inferred rounds [1]"
    assert legacy.scope_line() == "SCOPE: legacy rounds [1]"


def test_scope_fallback_names_the_current_round_even_when_it_is_not_clean(tmp_ledger_dir):
    """A round that is not clean still decided the printed assertion count, so a fallback judge
    set in the CURRENT round is reported even when the streak is 0."""
    rows = [_row(1, "spec-a", "brand-architect", "DISSENT", severity="major", cause_key="c1")]
    ledger = _write_ledger(tmp_ledger_dir, rows)
    mission_file = _write_mission_file(
        tmp_ledger_dir, DEFAULT_MISSION_ID, ["spec-a"], [{"agent_type": "brand-architect"}]
    )
    result = evaluate(ledger, mission_id=DEFAULT_MISSION_ID, mission_file=mission_file)
    assert result.evaluable
    assert result.consecutive_clean_rounds == 0
    assert result.scope_fallbacks == {"legacy": [1]}


# ---------------------------------------------------------------------------
# Precedence: rounds[].mandated_judges > converge dispatches > the legacy rule
# ---------------------------------------------------------------------------


def _round_one_with_brand_only():
    return [_row(1, "spec-a", "brand-architect", "CONCUR")]


def test_declared_mandated_judges_beat_converge_dispatches_and_the_legacy_rule(tmp_ledger_dir):
    ledger = _write_ledger(tmp_ledger_dir, _round_one_with_brand_only())
    dispatches = [
        {"agent_type": "brand-architect", "phase": "converge", "round": 1},
        {"agent_type": "seo-architect", "phase": "converge", "round": 1},
        {"agent_type": "content-strategist"},  # no round: the legacy rule would add this seat
    ]
    declared = _write_mission_file(
        tmp_ledger_dir,
        DEFAULT_MISSION_ID,
        ["spec-a"],
        dispatches,
        filename="declared.json",
        rounds=[{"round": 1, "mandated_judges": ["brand-architect"]}],
    )
    result = evaluate(ledger, mission_id=DEFAULT_MISSION_ID, mission_file=declared)
    assert result.evaluable
    assert result.assertions[GTM_CONV_03] is True, "only the declared seat is mandated"
    assert result.scope_fallbacks == {}, "a declared judge set is not a fallback"
    assert result.scope_line() == ""

    # Same dispatches without the declaration: the converge dispatches mandate seo-architect too,
    # which never verdicted -- proving the declaration above is what narrowed the set.
    undeclared = _write_mission_file(
        tmp_ledger_dir, DEFAULT_MISSION_ID, ["spec-a"], dispatches, filename="undeclared.json"
    )
    result = evaluate(ledger, mission_id=DEFAULT_MISSION_ID, mission_file=undeclared)
    assert result.assertions[GTM_CONV_03] is False


def test_converge_dispatches_beat_the_legacy_rule(tmp_ledger_dir):
    ledger = _write_ledger(tmp_ledger_dir, _round_one_with_brand_only())
    converge_and_other = _write_mission_file(
        tmp_ledger_dir,
        DEFAULT_MISSION_ID,
        ["spec-a"],
        [
            {"agent_type": "brand-architect", "phase": "converge", "round": 1},
            {"agent_type": "seo-architect", "phase": "plan"},  # no round -> legacy-only member
        ],
        filename="converge.json",
    )
    result = evaluate(ledger, mission_id=DEFAULT_MISSION_ID, mission_file=converge_and_other)
    assert result.assertions[GTM_CONV_03] is True, "seo-architect is legacy-only: not mandated"
    assert result.scope_fallbacks == {"inferred": [1]}

    # Without a converge-phase dispatch the legacy rule applies and DOES mandate seo-architect.
    legacy_only = _write_mission_file(
        tmp_ledger_dir,
        DEFAULT_MISSION_ID,
        ["spec-a"],
        [
            {"agent_type": "brand-architect", "phase": "produce", "round": 1},
            {"agent_type": "seo-architect", "phase": "plan"},
        ],
        filename="legacy.json",
    )
    result = evaluate(ledger, mission_id=DEFAULT_MISSION_ID, mission_file=legacy_only)
    assert result.assertions[GTM_CONV_03] is False
    assert result.scope_fallbacks == {"legacy": [1]}


@pytest.mark.parametrize(
    "empty_declaration",
    [{"round": 1, "mandated_judges": []}, {"round": 1, "mandated_judges": None}, {"round": 1}],
    ids=["empty-list", "null", "key-absent"],
)
def test_an_empty_mandated_judges_list_falls_through_to_the_next_source(
    tmp_ledger_dir, empty_declaration
):
    """An empty `mandated_judges` counts as absent: the round falls through to its converge
    dispatches (inferred) rather than being left with no judges. Honoring the empty list would
    leave round 1 with an empty judge set, which is UNEVALUABLE."""
    ledger = _write_ledger(tmp_ledger_dir, _round_one_with_brand_only())
    mission_file = _write_mission_file(
        tmp_ledger_dir,
        DEFAULT_MISSION_ID,
        ["spec-a"],
        [{"agent_type": "brand-architect", "phase": "converge", "round": 1}],
        rounds=[empty_declaration],
    )
    result = evaluate(ledger, mission_id=DEFAULT_MISSION_ID, mission_file=mission_file)
    assert result.evaluable, result.reason
    assert result.assertions[GTM_CONV_03] is True
    assert result.scope_fallbacks == {"inferred": [1]}


@pytest.mark.parametrize("lone_judge", ["brand-architect", "seo-architect"])
def test_two_declarations_for_one_round_are_unioned(tmp_ledger_dir, lone_judge):
    """The stricter reading: judges named by EITHER entry are mandated. A ledger where only one
    of the two seats verdicted is not covered whichever entry came first or last (so neither a
    first-wins nor a last-wins reading passes), and both seats verdicting is covered."""
    mission_file = _write_mission_file(
        tmp_ledger_dir,
        DEFAULT_MISSION_ID,
        ["spec-a"],
        [],
        rounds=[
            {"round": 1, "mandated_judges": ["brand-architect"]},
            {"round": 1, "mandated_judges": ["seo-architect"]},
        ],
    )
    only_one = _write_ledger(tmp_ledger_dir, [_row(1, "spec-a", lone_judge, "CONCUR")])
    result = evaluate(only_one, mission_id=DEFAULT_MISSION_ID, mission_file=mission_file)
    assert result.evaluable
    assert result.assertions[GTM_CONV_03] is False, "the other seat is mandated and never verdicted"

    both = _write_ledger(
        tmp_ledger_dir,
        [
            _row(1, "spec-a", "brand-architect", "CONCUR"),
            _row(1, "spec-a", "seo-architect", "CONCUR"),
        ],
    )
    result = evaluate(both, mission_id=DEFAULT_MISSION_ID, mission_file=mission_file)
    assert result.assertions[GTM_CONV_03] is True


# ---------------------------------------------------------------------------
# A round with no judges is never clean; a malformed declaration is refused, not skipped
# ---------------------------------------------------------------------------


def test_a_round_with_no_judges_under_any_source_is_never_clean(tmp_ledger_dir):
    """Round 1 is all CONCUR but no source mandates anyone for it (the only dispatch is pinned to
    round 2). It must not count toward the streak: with no judges named, its coverage can never
    have been proven, so counting it would let an unproven round help a mission "converge"."""
    rows = [
        _row(1, "spec-a", "brand-architect", "CONCUR"),
        _row(2, "spec-a", "brand-architect", "CONCUR"),
    ]
    ledger = _write_ledger(tmp_ledger_dir, rows)
    mission_file = _write_mission_file(
        tmp_ledger_dir, DEFAULT_MISSION_ID, ["spec-a"], [{"agent_type": "brand-architect", "round": 2}]
    )
    result = evaluate(ledger, mission_id=DEFAULT_MISSION_ID, mission_file=mission_file, max_rounds=10)
    assert result.evaluable
    assert result.round_count == 2
    assert result.consecutive_clean_rounds == 1, "round 1 has no judges: it cannot be clean"
    assert result.halt is False


def test_current_round_with_no_judges_is_uneval_and_an_earlier_round_recovers(tmp_ledger_dir):
    rows = [
        _row(1, "spec-a", "brand-architect", "CONCUR"),
        _row(2, "spec-a", "brand-architect", "CONCUR"),
    ]
    ledger = _write_ledger(tmp_ledger_dir, rows)
    mission_file = _write_mission_file(
        tmp_ledger_dir, DEFAULT_MISSION_ID, ["spec-a"], [{"agent_type": "brand-architect", "round": 1}]
    )
    log = os.path.join(tmp_ledger_dir, "eval_log.jsonl")

    refused = evaluate(
        ledger,
        mission_id=DEFAULT_MISSION_ID,
        current_round=2,
        mission_file=mission_file,
        eval_log_path=log,
        now=FIXED_NOW,
    )
    assert refused.evaluable is False
    assert refused.summary_line().startswith("UNEVALUABLE:")
    assert "mandates no judges for round 2" in refused.reason
    assert _read_log(log)[0]["round"] == 2

    recovered = evaluate(
        ledger, mission_id=DEFAULT_MISSION_ID, current_round=1, mission_file=mission_file
    )
    assert recovered.evaluable
    assert recovered.met_count == 3


@pytest.mark.parametrize(
    "bad_value",
    ["brand-architect", ["brand-architect", ""], ["brand-architect", 5], {"a": 1}, [None]],
    ids=["bare-string", "blank-entry", "non-string-entry", "object", "null-entry"],
)
def test_malformed_mandated_judges_refuses_the_file_and_a_fixed_file_evaluates(
    tmp_ledger_dir, bad_value
):
    """A present-but-malformed `mandated_judges` must not silently fall back to a weaker source (it
    could under-mandate coverage); it refuses the whole file. The same ledger evaluates once the
    declaration is fixed."""
    ledger = _write_ledger(tmp_ledger_dir, _round_one_with_brand_only())
    dispatches = [{"agent_type": "brand-architect", "phase": "converge", "round": 1}]

    broken = _write_mission_file(
        tmp_ledger_dir,
        DEFAULT_MISSION_ID,
        ["spec-a"],
        dispatches,
        filename="broken.json",
        rounds=[{"round": 1, "mandated_judges": bad_value}],
    )
    refused = evaluate(ledger, mission_id=DEFAULT_MISSION_ID, mission_file=broken)
    assert refused.evaluable is False
    assert "mandated_judges" in refused.reason

    fixed = _write_mission_file(
        tmp_ledger_dir,
        DEFAULT_MISSION_ID,
        ["spec-a"],
        dispatches,
        filename="fixed.json",
        rounds=[{"round": 1, "mandated_judges": ["brand-architect"]}],
    )
    recovered = evaluate(ledger, mission_id=DEFAULT_MISSION_ID, mission_file=fixed)
    assert recovered.evaluable
    assert recovered.met_count == 3


def test_mandated_judges_on_an_entry_without_an_integer_round_is_refused(tmp_ledger_dir):
    ledger = _write_ledger(tmp_ledger_dir, _round_one_with_brand_only())
    mission_file = _write_mission_file(
        tmp_ledger_dir,
        DEFAULT_MISSION_ID,
        ["spec-a"],
        [{"agent_type": "brand-architect"}],
        rounds=[{"round": "1", "mandated_judges": ["brand-architect"]}],
    )
    result = evaluate(ledger, mission_id=DEFAULT_MISSION_ID, mission_file=mission_file)
    assert result.evaluable is False
    assert "non-integer 'round'" in result.reason


@pytest.mark.parametrize(
    "rounds",
    ["n/a", {"1": "x"}, ["junk", 3, {"mandated_judges": None}], [{"round": 1, "note": "x"}]],
    ids=["string", "object", "junk-entries", "no-mandated-judges-key"],
)
def test_real_world_rounds_shapes_without_a_declaration_are_ignored(tmp_ledger_dir, rounds):
    """Existing mission files carry many shapes of `rounds` that know nothing about
    `mandated_judges`; they must keep evaluating through the dispatch rules."""
    ledger = _write_ledger(tmp_ledger_dir, _round_one_with_brand_only())
    mission_file = _write_mission_file(
        tmp_ledger_dir,
        DEFAULT_MISSION_ID,
        ["spec-a"],
        [{"agent_type": "brand-architect"}],
        rounds=rounds,
    )
    result = evaluate(ledger, mission_id=DEFAULT_MISSION_ID, mission_file=mission_file)
    assert result.evaluable, result.reason
    assert result.met_count == 3
    assert result.scope_fallbacks == {"legacy": [1]}


# ---------------------------------------------------------------------------
# Eval log: the LIBRARY never logs by default; the CLI logs only via --eval-log or the ledger
# repo's manifest key, and --eval-log wins
# ---------------------------------------------------------------------------


def test_p1_library_never_logs_by_default(tmp_ledger_dir, monkeypatch):
    """`evaluate()` called without `eval_log_path` creates no file anywhere -- not a repo-relative
    default under the working directory, not next to the ledger. (The Product copy logged to a
    hardcoded repo path by default.)"""
    cwd = Path(tmp_ledger_dir) / "cwd"
    cwd.mkdir()
    monkeypatch.chdir(cwd)
    ledger = _write_ledger(tmp_ledger_dir, [_row(1, "spec-213", "brand-architect", "CONCUR")])
    before = _files_under(Path(tmp_ledger_dir))

    result = evaluate(
        ledger,
        mission_id=DEFAULT_MISSION_ID,
        current_round=1,
        mandated_judges={"brand-architect"},
        artifact_ids={"spec-213"},
        now=FIXED_NOW,
    )
    refused = evaluate(ledger, mission_id=DEFAULT_MISSION_ID, now=FIXED_NOW)  # no scope: UNEVALUABLE

    assert result.evaluable
    assert refused.evaluable is False
    assert _files_under(Path(tmp_ledger_dir)) == before


def test_cli_logs_nothing_without_the_flag_or_a_manifest_key(tmp_path):
    repo = _build_manifested_repo(tmp_path)  # a manifest, but no gtm.eval_log_path in it
    missions = repo / "docs" / "gtm_missions"
    _write_ledger_at(missions, [_row(1, "spec-1", "brand-architect", "CONCUR", mission_id="m")])
    before = _files_under(repo)

    result = _run_cli(repo, ["--mission-id", "m"])

    assert result.returncode == 0, f"stdout={result.stdout!r} stderr={result.stderr!r}"
    assert _files_under(repo) == before


def test_cli_logs_to_the_manifest_eval_log_path_anchored_to_the_repo_root(tmp_path):
    repo = _build_manifested_repo(tmp_path, eval_log_path="telemetry/gtm_eval_log.jsonl")
    missions = repo / "docs" / "gtm_missions"
    _write_ledger_at(missions, [_row(1, "spec-1", "brand-architect", "CONCUR", mission_id="m")])
    sub = repo / "sub"
    sub.mkdir()

    result = _run_cli(sub, ["--mission-id", "m"])  # from a subdirectory: anchoring must not use cwd

    assert result.returncode == 0, f"stdout={result.stdout!r} stderr={result.stderr!r}"
    entries = _read_log(repo / "telemetry" / "gtm_eval_log.jsonl")
    assert len(entries) == 1
    assert entries[0]["mission_id"] == "m"
    assert entries[0]["status"] == "evaluated"
    assert not (sub / "telemetry").exists()


def test_cli_manifest_eval_log_path_is_anchored_to_the_ledgers_repo_not_the_cwds(tmp_path):
    """`--ledger` can point into a different repo than the cwd's; that repo's manifest governs."""
    ledger_repo = _build_manifested_repo(tmp_path, "ledger_repo", eval_log_path="telemetry/log.jsonl")
    ledger = _write_ledger_at(
        ledger_repo / "docs" / "gtm_missions",
        [_row(1, "spec-1", "brand-architect", "CONCUR", mission_id="m")],
    )
    cwd_repo = _build_manifested_repo(tmp_path, "cwd_repo", eval_log_path="elsewhere/log.jsonl")

    result = _run_cli(cwd_repo, ["--ledger", str(ledger), "--mission-id", "m"])

    assert result.returncode == 0, f"stdout={result.stdout!r} stderr={result.stderr!r}"
    assert len(_read_log(ledger_repo / "telemetry" / "log.jsonl")) == 1
    assert not (cwd_repo / "elsewhere").exists()


def test_cli_eval_log_flag_beats_the_manifest_key(tmp_path):
    repo = _build_manifested_repo(tmp_path, eval_log_path="telemetry/from_manifest.jsonl")
    _write_ledger_at(
        repo / "docs" / "gtm_missions",
        [_row(1, "spec-1", "brand-architect", "CONCUR", mission_id="m")],
    )
    flag_log = tmp_path / "from_flag.jsonl"

    result = _run_cli(repo, ["--mission-id", "m", "--eval-log", str(flag_log)])

    assert result.returncode == 0, f"stdout={result.stdout!r} stderr={result.stderr!r}"
    assert len(_read_log(flag_log)) == 1
    assert not (repo / "telemetry").exists()


def test_cli_eval_log_flag_logs_for_a_ledger_outside_any_repo_and_omitting_it_stops_logging(
    tmp_path,
):
    ledger = _write_ledger_at(
        tmp_path, [_row(1, "spec-1", "brand-architect", "CONCUR", mission_id="m")]
    )
    log = tmp_path / "flag.jsonl"

    logged = _run_cli(tmp_path, ["--ledger", str(ledger), "--mission-id", "m", "--eval-log", str(log)])
    assert logged.returncode == 0, f"stdout={logged.stdout!r} stderr={logged.stderr!r}"
    assert len(_read_log(log)) == 1

    silent = _run_cli(tmp_path, ["--ledger", str(ledger), "--mission-id", "m"])
    assert silent.returncode == 0
    assert len(_read_log(log)) == 1, "no flag and no manifest: nothing may be appended"


def test_cli_logs_unevaluable_refusals_when_logging_is_on(tmp_path):
    ledger = _write_ledger_at(
        tmp_path, [_row(1, "spec-1", "brand-architect", "CONCUR", mission_id="m")]
    )
    log = tmp_path / "log.jsonl"

    result = _run_cli(
        tmp_path, ["--ledger", str(ledger), "--mission-id", "absent", "--eval-log", str(log)]
    )

    assert result.returncode == 2, f"stdout={result.stdout!r} stderr={result.stderr!r}"
    (entry,) = _read_log(log)
    assert entry["status"] == "UNEVALUABLE"
    assert entry["mission_id"] == "absent"
    assert "no rows for mission absent" in entry["reason"]


def test_cli_repo_without_a_manifest_means_no_log_not_a_failure(tmp_path):
    repo = tmp_path / "no_manifest_repo"
    missions = repo / "missions"
    missions.mkdir(parents=True)
    subprocess.run(["git", "init", "-q"], cwd=str(repo), check=True)
    ledger = _write_ledger_at(
        missions, [_row(1, "spec-1", "brand-architect", "CONCUR", mission_id="m")]
    )
    before = _files_under(repo)

    result = _run_cli(repo, ["--ledger", str(ledger), "--mission-id", "m"])

    assert result.returncode == 0, f"stdout={result.stdout!r} stderr={result.stderr!r}"
    assert _files_under(repo) == before


def test_cli_unreadable_ledger_repo_manifest_exits_3_and_recovers_once_fixed(tmp_path):
    repo = _build_manifested_repo(tmp_path)
    ledger = _write_ledger_at(
        repo / "docs" / "gtm_missions",
        [_row(1, "spec-1", "brand-architect", "CONCUR", mission_id="m")],
    )
    manifest_path = repo / ".claude" / "oversight" / "manifest.json"
    manifest_path.write_text("{this is not json", encoding="utf-8")
    flag_log = tmp_path / "flag.jsonl"

    for extra in ([], ["--eval-log", str(flag_log)]):  # the flag must not paper over it
        failed = _run_cli(tmp_path, ["--ledger", str(ledger), "--mission-id", "m", *extra])
        assert failed.returncode == 3, f"stdout={failed.stdout!r} stderr={failed.stderr!r}"
        assert failed.stderr.startswith("unreadable"), failed.stderr
        assert "GTM convergence:" not in failed.stdout
        assert "UNEVALUABLE:" not in failed.stdout
    assert not flag_log.exists()

    manifest_path.write_text(json.dumps(_minimal_manifest()), encoding="utf-8")
    recovered = _run_cli(tmp_path, ["--ledger", str(ledger), "--mission-id", "m"])
    assert recovered.returncode == 0, f"stdout={recovered.stdout!r} stderr={recovered.stderr!r}"
    assert recovered.stdout.startswith("GTM convergence:")


@pytest.mark.parametrize("bad_value", ["", "   ", 5, ["a"]], ids=["empty", "blank", "number", "list"])
def test_cli_invalid_manifest_eval_log_path_exits_3_unless_the_flag_overrides_it(
    tmp_path, bad_value
):
    repo = _build_manifested_repo(tmp_path, eval_log_path=bad_value)
    _write_ledger_at(
        repo / "docs" / "gtm_missions",
        [_row(1, "spec-1", "brand-architect", "CONCUR", mission_id="m")],
    )

    failed = _run_cli(repo, ["--mission-id", "m"])
    assert failed.returncode == 3, f"stdout={failed.stdout!r} stderr={failed.stderr!r}"
    assert failed.stderr.startswith("unreadable"), failed.stderr
    assert "gtm.eval_log_path" in failed.stderr
    assert "GTM convergence:" not in failed.stdout

    flag_log = tmp_path / "flag.jsonl"
    recovered = _run_cli(repo, ["--mission-id", "m", "--eval-log", str(flag_log)])
    assert recovered.returncode == 0, f"stdout={recovered.stdout!r} stderr={recovered.stderr!r}"
    assert len(_read_log(flag_log)) == 1


def test_cli_unwritable_eval_log_exits_3_before_any_verdict_and_a_good_path_recovers(tmp_path):
    ledger = _write_ledger_at(
        tmp_path, [_row(1, "spec-1", "brand-architect", "CONCUR", mission_id="m")]
    )
    a_directory = tmp_path / "a_directory"
    a_directory.mkdir()

    failed = _run_cli(
        tmp_path, ["--ledger", str(ledger), "--mission-id", "m", "--eval-log", str(a_directory)]
    )
    assert failed.returncode == 3, f"stdout={failed.stdout!r} stderr={failed.stderr!r}"
    assert "cannot write eval log" in failed.stderr
    assert "Traceback" not in failed.stderr
    assert "GTM convergence:" not in failed.stdout

    good = tmp_path / "good.jsonl"
    recovered = _run_cli(
        tmp_path, ["--ledger", str(ledger), "--mission-id", "m", "--eval-log", str(good)]
    )
    assert recovered.returncode == 0
    assert len(_read_log(good)) == 1


def test_cli_git_environment_variables_do_not_redirect_the_ledger_repo_lookup(tmp_path):
    """A git hook runs with GIT_DIR (and friends) pointing at ITS repo. That must not make the
    evaluator read some other repository's manifest instead of the ledger's."""
    repo = _build_manifested_repo(tmp_path, eval_log_path="telemetry/log.jsonl")
    ledger = _write_ledger_at(
        repo / "docs" / "gtm_missions",
        [_row(1, "spec-1", "brand-architect", "CONCUR", mission_id="m")],
    )
    other = tmp_path / "other_repo"
    other.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=str(other), check=True)

    result = _run_cli(
        tmp_path,
        ["--ledger", str(ledger), "--mission-id", "m"],
        extra_env={"GIT_DIR": str(other / ".git"), "GIT_WORK_TREE": str(other)},
    )

    assert result.returncode == 0, f"stdout={result.stdout!r} stderr={result.stderr!r}"
    assert len(_read_log(repo / "telemetry" / "log.jsonl")) == 1


# ---------------------------------------------------------------------------
# The default mission file: <ledger dir>/<mission-id>.json
# ---------------------------------------------------------------------------


def test_cli_uses_the_default_mission_file_and_refuses_with_exit_2_only_when_it_is_missing(
    tmp_path,
):
    """The Product CLI refused whenever --mission-file was omitted. Here omission means "use the
    mission file next to the ledger": it refuses (exit 2, naming the path it looked for) only
    when THAT file is absent, and evaluates (exit 0) the moment it exists."""
    rows = [_row(1, "spec-1", "brand-architect", "CONCUR", mission_id="m")]
    ledger = _write_ledger_at(tmp_path, rows, with_mission_files=False)

    refused = _run_cli(tmp_path, ["--ledger", str(ledger), "--mission-id", "m"])
    assert refused.returncode == 2, f"stdout={refused.stdout!r} stderr={refused.stderr!r}"
    assert refused.stdout.startswith("UNEVALUABLE:")
    assert str(tmp_path / "m.json") in refused.stdout
    assert "mission file does not exist" in refused.stdout
    assert "GTM convergence" not in refused.stdout

    _write_default_mission_files(tmp_path, rows)
    evaluated = _run_cli(tmp_path, ["--ledger", str(ledger), "--mission-id", "m"])
    assert evaluated.returncode == 0, f"stdout={evaluated.stdout!r} stderr={evaluated.stderr!r}"
    assert evaluated.stdout.startswith("GTM convergence: 3 of 3 assertions met")


def test_cli_omitting_mission_file_cannot_dodge_the_coverage_check_the_asa_reproduction(tmp_path):
    """The ASA's own reproduction: one seat's single CONCUR over a mission that mandates six.
    Omitting --mission-file used to be the way to skip coverage; now the default mission file
    next to the ledger enforces it, so the CLI reports 2 of 3, never 3 of 3."""
    six = [
        "brand-architect",
        "content-strategist",
        "seo-architect",
        "conversion-architect",
        "pricing-economist",
        "paid-acquisition-strategist",
    ]
    ledger = _write_ledger_at(
        tmp_path,
        [_row(1, "spec-1", "brand-architect", "CONCUR", mission_id="m")],
        with_mission_files=False,
    )
    _write_mission_file(
        tmp_path, "m", ["spec-1"], [{"agent_type": j} for j in six], filename="m.json"
    )

    result = _run_cli(tmp_path, ["--ledger", str(ledger), "--mission-id", "m"])

    assert result.returncode == 0, f"stdout={result.stdout!r} stderr={result.stderr!r}"
    assert result.stdout.startswith("GTM convergence: 2 of 3 assertions met")
    assert "3 of 3" not in result.stdout


def test_cli_explicit_mission_file_overrides_the_default_path(tmp_path):
    rows = [_row(1, "spec-1", "brand-architect", "CONCUR", mission_id="m")]
    ledger = _write_ledger_at(tmp_path, rows)  # default m.json mandates only brand-architect
    stricter = _write_mission_file(
        tmp_path,
        "m",
        ["spec-1"],
        [{"agent_type": "brand-architect"}, {"agent_type": "seo-architect"}],
        filename="stricter.json",
    )

    default = _run_cli(tmp_path, ["--ledger", str(ledger), "--mission-id", "m"])
    override = _run_cli(
        tmp_path, ["--ledger", str(ledger), "--mission-id", "m", "--mission-file", stricter]
    )

    assert default.stdout.startswith("GTM convergence: 3 of 3")
    assert override.stdout.startswith("GTM convergence: 2 of 3")


@pytest.mark.parametrize(
    "bad_id", ["../escape", "a/b", "..", ""], ids=["dotdot-path", "slash", "dotdot", "empty"]
)
def test_cli_mission_id_that_cannot_name_a_default_mission_file_is_uneval_exit_2_and_logged(
    tmp_path, bad_id
):
    """A mission id that is empty or could name a path outside the ledger's directory cannot name
    the DEFAULT mission file, so the CLI refuses THAT MISSION: UNEVALUABLE, exit 2 (the same code
    as every other "this mission cannot be evaluated"), written to the eval log when logging is
    on. It is not a failure to set the evaluation up, so it is not exit 3."""
    ledger = _write_ledger_at(
        tmp_path, [_row(1, "spec-1", "brand-architect", "CONCUR", mission_id="m")]
    )
    log = tmp_path / "log.jsonl"

    result = _run_cli(
        tmp_path, ["--ledger", str(ledger), "--mission-id", bad_id, "--eval-log", str(log)]
    )

    assert result.returncode == 2, f"stdout={result.stdout!r} stderr={result.stderr!r}"
    assert result.stdout.startswith("UNEVALUABLE:")
    assert "cannot name a mission file" in result.stdout
    assert "UNEVALUABLE:" in result.stderr
    assert "GTM convergence:" not in result.stdout
    (entry,) = _read_log(log)
    assert entry["status"] == "UNEVALUABLE"
    assert entry["mission_id"] == bad_id
    assert entry["round"] is None
    assert "cannot name a mission file" in entry["reason"]

    ok = _run_cli(tmp_path, ["--ledger", str(ledger), "--mission-id", "m"])
    assert ok.returncode == 0


def test_cli_explicit_mission_file_means_the_mission_id_never_has_to_name_one(tmp_path):
    """The refusal above is specific to DERIVING the default path. With --mission-file the id is
    only a filter on the ledger, so the same slash-bearing id is evaluated normally."""
    ledger = _write_ledger_at(
        tmp_path,
        [_row(1, "spec-1", "brand-architect", "CONCUR", mission_id="a/b")],
        with_mission_files=False,  # no default file could exist for this id
    )
    mission_file = _write_mission_file(
        tmp_path, "a/b", ["spec-1"], [{"agent_type": "brand-architect"}], filename="elsewhere.json"
    )

    result = _run_cli(
        tmp_path,
        ["--ledger", str(ledger), "--mission-id", "a/b", "--mission-file", mission_file],
    )

    assert result.returncode == 0, f"stdout={result.stdout!r} stderr={result.stderr!r}"
    assert result.stdout.startswith("GTM convergence: 3 of 3")


# ---------------------------------------------------------------------------
# Ledger-repo detection: ONLY git's "not a git repository (or any ..." means "outside a repo";
# the locale is pinned so that message is the English one whatever the caller's locale is
# ---------------------------------------------------------------------------

_GERMAN_ENV = {"LC_ALL": "de_DE.UTF-8", "LANG": "de_DE.UTF-8", "LANGUAGE": "de"}


def _install_git_shim(bin_dir: Path, body: str) -> dict[str, str]:
    """Put an executable `git` first on PATH. `$REAL_GIT` (set in the returned env) is the real
    git, for shims that delegate. Returns the env additions."""
    import shutil

    real_git = shutil.which("git")
    assert real_git, "the suite needs a real git on PATH"
    bin_dir.mkdir()
    shim = bin_dir / "git"
    shim.write_text("#!/bin/sh\n" + body, encoding="utf-8")
    shim.chmod(0o755)
    return {"PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}", "REAL_GIT": real_git}


def test_cli_broken_worktree_is_a_git_failure_exit_3_not_outside_a_repo(tmp_path):
    """A `.git` file pointing at a missing gitdir is a repository that EXISTS but cannot be read:
    git says `fatal: not a git repository: <gitdir>` (no "(or any"). Reading that as "outside any
    repo" would silently drop the manifest that governs the run, so it fails loud (exit 3,
    `unreadable`) -- and it recovers once the dangling pointer is gone."""
    broken = tmp_path / "broken"
    broken.mkdir()
    (broken / ".git").write_text(f"gitdir: {tmp_path / 'no_such_gitdir'}\n", encoding="utf-8")
    ledger = _write_ledger_at(
        broken, [_row(1, "spec-1", "brand-architect", "CONCUR", mission_id="m")]
    )
    flag_log = tmp_path / "flag.jsonl"

    for extra in ([], ["--eval-log", str(flag_log)]):  # the flag must not paper over it
        failed = _run_cli(tmp_path, ["--ledger", str(ledger), "--mission-id", "m", *extra])
        assert failed.returncode == 3, f"stdout={failed.stdout!r} stderr={failed.stderr!r}"
        assert failed.stderr.startswith(
            "unreadable: could not determine the repository holding the ledger"
        ), failed.stderr
        assert "not a git repository" in failed.stderr
        assert "GTM convergence:" not in failed.stdout
        assert "UNEVALUABLE:" not in failed.stdout
    assert not flag_log.exists()

    (broken / ".git").unlink()  # now an ordinary directory outside any repository
    recovered = _run_cli(tmp_path, ["--ledger", str(ledger), "--mission-id", "m"])
    assert recovered.returncode == 0, f"stdout={recovered.stdout!r} stderr={recovered.stderr!r}"
    assert recovered.stdout.startswith("GTM convergence:")


def test_cli_locale_is_pinned_so_outside_a_repo_is_detected_under_any_parent_locale(tmp_path):
    """Deterministic version: a `git` shim that, like real git under a translated locale, says
    something other than the English discovery message unless it was run with LC_ALL=C. A
    ledger outside any repository must still evaluate (exit 0) when the PARENT environment is
    German -- which only holds if the evaluator pins the locale for its own git call."""
    env = _install_git_shim(
        tmp_path / "bin",
        'if [ "$LC_ALL" = "C" ]; then exec "$REAL_GIT" "$@"; fi\n'
        'echo "fatal: kein Git-Repository (oder irgendeines der Elternverzeichnisse): .git" >&2\n'
        "exit 128\n",
    )
    ledger = _write_ledger_at(
        tmp_path, [_row(1, "spec-1", "brand-architect", "CONCUR", mission_id="m")]
    )

    result = _run_cli(
        tmp_path,
        ["--ledger", str(ledger), "--mission-id", "m"],
        extra_env={**env, **_GERMAN_ENV},
    )

    assert result.returncode == 0, f"stdout={result.stdout!r} stderr={result.stderr!r}"
    assert result.stdout.startswith("GTM convergence:")


def test_cli_real_git_under_a_german_parent_locale_still_detects_outside_a_repo(tmp_path):
    """The same guarantee against REAL git, when this machine has git's German catalog and
    locale (skipped otherwise: without them git answers in English and nothing is tested)."""
    probe = subprocess.run(
        ["git", "-C", str(tmp_path), "rev-parse", "--show-toplevel"],
        capture_output=True,
        text=True,
        env={**os.environ, **_GERMAN_ENV, "GIT_CEILING_DIRECTORIES": str(tmp_path.parent)},
    )
    if "not a git repository (or any" in probe.stderr:
        pytest.skip("this git has no German message catalog or the locale is not installed")
    assert probe.returncode != 0, "the probe directory must be outside any repository"

    ledger = _write_ledger_at(
        tmp_path, [_row(1, "spec-1", "brand-architect", "CONCUR", mission_id="m")]
    )
    result = _run_cli(
        tmp_path, ["--ledger", str(ledger), "--mission-id", "m"], extra_env=_GERMAN_ENV
    )

    assert result.returncode == 0, f"stdout={result.stdout!r} stderr={result.stderr!r}"
    assert result.stdout.startswith("GTM convergence:")


def test_cli_missing_git_is_exit_3_unreadable_and_recovers_when_git_is_back(tmp_path):
    ledger = _write_ledger_at(
        tmp_path, [_row(1, "spec-1", "brand-architect", "CONCUR", mission_id="m")]
    )
    empty_bin = tmp_path / "empty_bin"
    empty_bin.mkdir()

    failed = _run_cli(
        tmp_path,
        ["--ledger", str(ledger), "--mission-id", "m"],
        extra_env={"PATH": str(empty_bin)},
    )
    assert failed.returncode == 3, f"stdout={failed.stdout!r} stderr={failed.stderr!r}"
    assert failed.stderr.startswith("unreadable: could not run git rev-parse"), failed.stderr
    assert "GTM convergence:" not in failed.stdout

    recovered = _run_cli(tmp_path, ["--ledger", str(ledger), "--mission-id", "m"])
    assert recovered.returncode == 0


def test_ledger_repo_root_times_out_as_unreadable_not_as_outside_a_repo(tmp_path, monkeypatch):
    env = _install_git_shim(tmp_path / "bin", "sleep 5\n")
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(exit_contract, "_SUBPROCESS_TIMEOUT_S", 0.3)
    ledger = _write_ledger_at(
        tmp_path, [_row(1, "spec-1", "brand-architect", "CONCUR", mission_id="m")]
    )

    with pytest.raises(exit_contract.ResolverError, match=r"^unreadable: git rev-parse did not"):
        exit_contract._ledger_repo_root(str(ledger))


def test_cli_ledger_repo_manifest_resolver_that_cannot_run_is_exit_3_unreadable(tmp_path):
    """`repo_manifest.py` missing under CLAUDE_DIR: reading the LEDGER repo's manifest fails, and
    that is exit 3 `unreadable`, never a silent "no manifest" (the default-ledger resolver has
    its own test of the same failure)."""
    repo = _build_manifested_repo(tmp_path)
    ledger = _write_ledger_at(
        repo / "docs" / "gtm_missions",
        [_row(1, "spec-1", "brand-architect", "CONCUR", mission_id="m")],
    )
    empty_claude_dir = tmp_path / "claude_dir_with_no_scripts"
    empty_claude_dir.mkdir()

    failed = _run_cli(
        tmp_path,
        ["--ledger", str(ledger), "--mission-id", "m"],
        extra_env={"CLAUDE_DIR": str(empty_claude_dir)},
    )
    assert failed.returncode == 3, f"stdout={failed.stdout!r} stderr={failed.stderr!r}"
    assert failed.stderr.startswith("unreadable: resolver-failed (2)"), failed.stderr
    assert "GTM convergence:" not in failed.stdout

    recovered = _run_cli(tmp_path, ["--ledger", str(ledger), "--mission-id", "m"])
    assert recovered.returncode == 0


def test_cli_empty_eval_log_flag_is_exit_3_unreadable(tmp_path):
    ledger = _write_ledger_at(
        tmp_path, [_row(1, "spec-1", "brand-architect", "CONCUR", mission_id="m")]
    )

    failed = _run_cli(tmp_path, ["--ledger", str(ledger), "--mission-id", "m", "--eval-log", ""])
    assert failed.returncode == 3, f"stdout={failed.stdout!r} stderr={failed.stderr!r}"
    assert failed.stderr.startswith("unreadable: --eval-log was given an empty path")
    assert "GTM convergence:" not in failed.stdout

    recovered = _run_cli(tmp_path, ["--ledger", str(ledger), "--mission-id", "m"])
    assert recovered.returncode == 0


@pytest.mark.parametrize("spelling", ["null", "  null  "], ids=["bare", "padded"])
def test_cli_eval_log_flag_bare_null_is_exit_3_not_a_file_named_null(tmp_path, spelling):
    """`--eval-log null` is ambiguous (a path, or "off"?). It must exit 3 and create nothing, never
    silently log to a file called `null` in the cwd. Recovery: `./null` really is that file."""
    ledger = _write_ledger_at(
        tmp_path, [_row(1, "spec-1", "brand-architect", "CONCUR", mission_id="m")]
    )

    failed = _run_cli(tmp_path, ["--ledger", str(ledger), "--mission-id", "m", "--eval-log", spelling])
    assert failed.returncode == 3, f"stdout={failed.stdout!r} stderr={failed.stderr!r}"
    assert failed.stderr.startswith("unreadable: --eval-log was given the bare word null")
    assert "GTM convergence:" not in failed.stdout
    assert not (tmp_path / "null").exists()
    assert not (tmp_path / spelling).exists()

    recovered = _run_cli(
        tmp_path, ["--ledger", str(ledger), "--mission-id", "m", "--eval-log", "./null"]
    )
    assert recovered.returncode == 0, f"stdout={recovered.stdout!r} stderr={recovered.stderr!r}"
    assert len(_read_log(tmp_path / "null")) == 1


@pytest.mark.parametrize("json_null", [False, True], ids=["string_null", "json_null"])
def test_cli_manifest_eval_log_path_null_is_exit_3_not_off_and_not_a_file(tmp_path, json_null):
    """`repo_manifest.py get` prints a JSON null and the string "null" identically, so neither can
    mean "off" or a path: both exit 3 with the same explicit cause, no log file appears, and
    removing the key recovers."""
    repo = _build_manifested_repo(tmp_path, eval_log_path=None if json_null else "null")
    manifest_path = repo / ".claude" / "oversight" / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["gtm"]["eval_log_path"] = None if json_null else "null"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    missions = repo / "docs" / "gtm_missions"
    _write_ledger_at(missions, [_row(1, "spec-1", "brand-architect", "CONCUR", mission_id="m")])
    before = _files_under(repo)

    failed = _run_cli(repo, ["--mission-id", "m"])
    assert failed.returncode == 3, f"stdout={failed.stdout!r} stderr={failed.stderr!r}"
    assert failed.stderr.startswith("unreadable: gtm.eval_log_path is the bare word null")
    assert "GTM convergence:" not in failed.stdout
    assert _files_under(repo) == before

    del manifest["gtm"]["eval_log_path"]
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    recovered = _run_cli(repo, ["--mission-id", "m"])
    assert recovered.returncode == 0, f"stdout={recovered.stdout!r} stderr={recovered.stderr!r}"


# ---------------------------------------------------------------------------
# The eval log must never be the ledger itself
# ---------------------------------------------------------------------------


def test_cli_eval_log_that_is_the_ledger_is_refused_exit_3_and_the_ledger_is_untouched(tmp_path):
    """An eval-log line has no artifact_id/judge/verdict, so appending one to the dissent ledger
    would make every later read of it fail to parse. Every spelling of the same file is caught:
    the path itself, a `./` spelling, a symlink and a hardlink."""
    ledger = _write_ledger_at(
        tmp_path, [_row(1, "spec-1", "brand-architect", "CONCUR", mission_id="m")]
    )
    before = ledger.read_bytes()
    symlink = tmp_path / "symlink.jsonl"
    symlink.symlink_to(ledger)
    hardlink = tmp_path / "hardlink.jsonl"
    os.link(ledger, hardlink)

    for spelling in (str(ledger), str(tmp_path / "." / ledger.name), str(symlink), str(hardlink)):
        failed = _run_cli(
            tmp_path, ["--ledger", str(ledger), "--mission-id", "m", "--eval-log", spelling]
        )
        assert failed.returncode == 3, f"{spelling}: stderr={failed.stderr!r}"
        assert failed.stderr.startswith("unreadable: eval-log path is the ledger"), failed.stderr
        assert "GTM convergence:" not in failed.stdout
        assert ledger.read_bytes() == before, f"the ledger was modified via {spelling}"

    good = tmp_path / "good.jsonl"
    recovered = _run_cli(
        tmp_path, ["--ledger", str(ledger), "--mission-id", "m", "--eval-log", str(good)]
    )
    assert recovered.returncode == 0, f"stdout={recovered.stdout!r} stderr={recovered.stderr!r}"
    assert len(_read_log(good)) == 1
    assert ledger.read_bytes() == before


def test_cli_manifest_eval_log_path_that_is_the_ledger_is_refused_until_the_flag_overrides_it(
    tmp_path,
):
    repo = _build_manifested_repo(tmp_path, eval_log_path="docs/gtm_missions/gtm_reviewed.jsonl")
    ledger = _write_ledger_at(
        repo / "docs" / "gtm_missions",
        [_row(1, "spec-1", "brand-architect", "CONCUR", mission_id="m")],
    )
    before = ledger.read_bytes()

    failed = _run_cli(repo, ["--mission-id", "m"])
    assert failed.returncode == 3, f"stdout={failed.stdout!r} stderr={failed.stderr!r}"
    assert failed.stderr.startswith("unreadable: eval-log path is the ledger"), failed.stderr
    assert ledger.read_bytes() == before

    flag_log = tmp_path / "flag.jsonl"
    recovered = _run_cli(repo, ["--mission-id", "m", "--eval-log", str(flag_log)])
    assert recovered.returncode == 0, f"stdout={recovered.stdout!r} stderr={recovered.stderr!r}"
    assert len(_read_log(flag_log)) == 1
    assert ledger.read_bytes() == before


# ---------------------------------------------------------------------------
# SCOPE line: mixed sources across the streak, and the deliberate omission of a streak-ending round
# ---------------------------------------------------------------------------


def test_scope_line_for_a_streak_mixing_declared_legacy_and_inferred_rounds(tmp_ledger_dir):
    """Round 1 declared (no fallback), round 2 legacy, round 3 inferred: only the fallback rounds
    are named, each under its own source."""
    rows = [
        _row(1, "spec-a", "brand-architect", "CONCUR"),
        _row(2, "spec-a", "brand-architect", "CONCUR"),
        _row(3, "spec-a", "brand-architect", "CONCUR"),
    ]
    ledger = _write_ledger(tmp_ledger_dir, rows)
    mission_file = _write_mission_file(
        tmp_ledger_dir,
        DEFAULT_MISSION_ID,
        ["spec-a"],
        [
            {"agent_type": "brand-architect", "phase": "produce", "round": 2},
            {"agent_type": "brand-architect", "phase": "converge", "round": 3},
        ],
        rounds=[{"round": 1, "mandated_judges": ["brand-architect"]}],
    )

    result = evaluate(
        ledger, mission_id=DEFAULT_MISSION_ID, mission_file=mission_file, max_rounds=10
    )

    assert result.evaluable
    assert result.consecutive_clean_rounds == 3
    assert result.scope_fallbacks == {"inferred": [3], "legacy": [2]}
    assert result.scope_line() == "SCOPE: inferred rounds [3]; legacy rounds [2]"


def test_a_fallback_round_that_ends_the_streak_is_deliberately_not_named(tmp_ledger_dir):
    """Round 1 uses the legacy rule and is NOT clean (an open dissent), so it ends the streak:
    it only shortened it, which can make the verdict more conservative but never more lenient.
    Rounds 2 and 3 are declared, so nothing that helped the mission converge was a fallback and
    no SCOPE line is printed. (Documented as deliberate in the module docstring.)"""
    rows = [
        _row(1, "spec-a", "brand-architect", "DISSENT", severity="major", cause_key="c1"),
        _row(2, "spec-a", "brand-architect", "CONCUR"),
        _row(3, "spec-a", "brand-architect", "CONCUR"),
    ]
    ledger = _write_ledger(tmp_ledger_dir, rows)
    mission_file = _write_mission_file(
        tmp_ledger_dir,
        DEFAULT_MISSION_ID,
        ["spec-a"],
        [{"agent_type": "brand-architect", "phase": "produce", "round": 1}],
        rounds=[
            {"round": 2, "mandated_judges": ["brand-architect"]},
            {"round": 3, "mandated_judges": ["brand-architect"]},
        ],
    )

    result = evaluate(
        ledger, mission_id=DEFAULT_MISSION_ID, mission_file=mission_file, max_rounds=10
    )

    assert result.evaluable
    assert result.consecutive_clean_rounds == 2, "round 1 has an open dissent: it ends the streak"
    assert result.scope_fallbacks == {}
    assert result.scope_line() == ""


# ---------------------------------------------------------------------------
# Every exit-3 cause is named in BOTH the module docstring and --help
# ---------------------------------------------------------------------------


def test_help_and_the_module_docstring_name_every_exit_3_cause(capsys, monkeypatch):
    monkeypatch.setenv("COLUMNS", "10000")  # no wrapping: argparse would split `eval-log` at the hyphen
    with pytest.raises(SystemExit) as raised:
        main(["--help"])
    assert raised.value.code == 0
    help_text = " ".join(capsys.readouterr().out.split())
    docstring = " ".join((exit_contract.__doc__ or "").split())

    assert len(exit_contract.EXIT_3_CAUSES) == 11
    for cause in exit_contract.EXIT_3_CAUSES:
        phrase = " ".join(cause.split())
        assert phrase in help_text, f"--help does not name exit-3 cause: {phrase}"
        assert phrase in docstring, f"the module docstring does not name exit-3 cause: {phrase}"


def test_resolver_error_docstring_claims_only_the_prefix_it_produces():
    """`ResolverError` only ever carries `unreadable ...` messages; it must not advertise the
    `manifest-missing` / `key-missing` / `not-a-repo` prefixes of the default-ledger resolver as
    its own (it names them only to say it does NOT produce them)."""
    doc = " ".join((exit_contract.ResolverError.__doc__ or "").split())
    assert "starts with `unreadable`" in doc
    assert "does NOT raise this" in doc
