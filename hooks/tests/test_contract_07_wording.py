"""Contract 07 and the gate-chain spec state the ask-gate behaviour the dispatcher really has (#nnnn part a):
the ASK gates (7, 8 and 9) ask in the main session and DENY in a subagent, and the escape-hatch waiver leaves gates 1
and 1c asking in the main session and denying in a subagent. The old wording ("never deny") was false."""
import json
import pathlib

CLAUDE = pathlib.Path(__file__).resolve().parents[2]
CONTRACT = CLAUDE / "knowledge" / "contract" / "07_git_discipline_hard_enforced.md"
GATE_CHAIN = CLAUDE / "docs" / "subsystems" / "gate-chain.md"
DOCTOR = CLAUDE / "scripts" / "enforcement_doctor.sh"


def test_contract_07_says_a_subagent_is_denied_by_the_ask_gates_and_gates_1_and_1c():
    text = CONTRACT.read_text()
    assert "ASK gates 7-9 ask in the main session and deny in a subagent" in text
    assert "(gates 1 and 1c still ask; a subagent is denied)" in text
    assert "never deny" not in text


def test_contract_07_keeps_its_load_bearing_anchors_and_its_byte_budget():
    text = CONTRACT.read_text()
    assert "Every deny names its reason" in text
    assert "record_review.py --pre-commit" in text and "git -C" in text
    assert text.startswith("# 7. Git discipline is HARD-enforced (not advisory)\nRelocated verbatim from ~/.claude/CLAUDE.md on 2026-10-21")
    budgets = json.loads((CLAUDE / "knowledge" / "size_budgets.json").read_text())
    budget = budgets["budgets"]["knowledge/contract/07_git_discipline_hard_enforced.md"]["bytes"]
    assert len(text.encode()) <= budget


def test_gate_chain_does_not_call_ask_gates_never_deny():
    text = GATE_CHAIN.read_text()
    for heading in ("### Gate 7 ", "### Gate 8 "):
        line = next(ln for ln in text.splitlines() if ln.startswith(heading))
        assert "never deny" not in line, line
    for row in (ln for ln in text.splitlines() if ln.startswith(("| 7 |", "| 8 |"))):
        assert "never deny" not in row, row[:80]
    assert "never deny" not in next(
        ln for ln in DOCTOR.read_text().splitlines() if "outward_action_gate.py)" in ln
    )
