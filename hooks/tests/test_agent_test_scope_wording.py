"""Unit 8 (GH #nnnn): reviewer and runner prompts agree with the testing levels."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _flat(rel):
    return re.sub(r"\s+", " ", (ROOT / rel).read_text())


def test_code_reviewer_round_scope_and_mutation_rule():
    t = _flat("agents/code-reviewer.md")
    assert "plus the existing suite still green" not in t
    assert "plus the tests touched by the fixes (level L1/L2, never the whole suite)" in t
    assert "Mutation runs are not requested in re-review rounds; they run once per change, never per round" in t
    assert "narrowest suite" in t


def test_test_runner_slot_cap_and_no_widening():
    t = _flat("agents/test-runner.md")
    assert "In a repo without one, keep at most 3 concurrent pytest processes for your whole run" in t
    assert "the machine-wide cap is enforced by the slot plugin; run suites one after the other; use run_in_background for a run that may queue" in t
    assert "A named suite is the narrowest scope the orchestrator names; do not widen it; a whole-suite run only when the orchestrator says L3 and then only via `guarded_run.py` or `make ci`" in t


def test_test_architect_mutation_evidence_single_run():
    t = _flat("agents/test-architect.md")
    assert "mutation evidence is read from the single per-change run, never requested per round" in t


def test_trust_architect_mutation_rule():
    t = _flat("agents/trust-architect.md")
    assert "Mutation testing: only for trust-surface logic changes, once per change, never per review round" in t


def test_review_ladder_touched_tests_wording():
    full = _flat("docs/subsystems/review-ladder.md")
    # The History section records the superseded 2026-08-20 rule verbatim; only the live text is pinned.
    t = full.split("the per-round ladder, superseded by batch reviews")[0]
    assert "existing suite still green overall" not in t
    assert "the tests the fixes touched still green" in t
    assert "and the full suite both pass" not in t
    assert "and the tests the fixes touched both pass" in t


def test_code_reviewer_companion_doc_agrees():
    d = _flat("docs/agents/code-reviewer.md")
    assert "full existing suite still green" not in d
    assert "plus the tests the fixes touched still green (level L1/L2)" in d
