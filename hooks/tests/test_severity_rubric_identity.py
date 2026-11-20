"""The D-002 severity rubric block is byte-identical in knowledge/ and the four reviewer prompts."""

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
BEGIN = "<!-- severity-rubric:begin -->"
END = "<!-- severity-rubric:end -->"
CANON = ROOT / "knowledge" / "severity_rubric.md"
AGENTS = [
    "trust-architect.md",
    "code-reviewer.md",
    "plan-reviewer.md",
    "code-reviewer-standard.md",
]

# Each clause is pinned with its FULL text so deleting any clause or qualifier fails the test.
CLAUSES = {
    "head": "**Severity rubric (D-002).** A finding is a BLOCKER if any of: ",
    "a": (
        "(a) the code or a doc claim is false or unsafe about money, PHI, tenancy, security, "
        "data loss, or a fail-closed or gate property; "
    ),
    "b": "(b) a test fails, or does not discriminate (it passes against the broken code); ",
    "c": (
        "(c) a stale or wrong citation or number whose correction would show a claim of the "
        "kind listed in (a) to be false or unverifiable; "
    ),
    "d": (
        "(d) a blocker from an earlier round that is not demonstrably fixed (a later reviewer "
        "cannot downgrade it without a written reason). "
    ),
    "additive": (
        "These triggers add to, and never remove, any blocker rule elsewhere in this prompt; "
        "a finding that such a rule makes a blocker is never a nit."
    ),
    "nit": (
        "**Nits (ride the next commit).** A stale line number, citation wording, formatting, "
        "naming, comment style or doc phrasing that does not change what a reader would "
        "conclude about (a) to (c) is a nit. "
        'List nits once under "Nits (ride the next commit)". '
        "A nit rides the next commit (for a plan, the next revision): it is never counted as "
        "a blocker and never triggers a round."
    ),
    "later": (
        "**Later rounds.** The first pass enumerates every doc claim and citation once. "
        "A new nit found in a later round rides the next commit. "
        "A new blocker in round 2 or later is allowed if the fix caused it, if it was newly "
        "visible, if it falls under (a) or (c), or if a blocker rule elsewhere in this prompt "
        "makes it one; say which. "
        "Missing it in round 1 never turns a real (a) or (c) defect into a nit. "
        "For the round rule, an (a) or (c) blocker counts as a money, security, PHI or "
        "tenancy blocker."
    ),
    "cap": ("The TA 4-round cap and the record_review and reviewer-of-record rules are unchanged."),
}


def _block(path: Path) -> str:
    text = path.read_text(encoding="utf-8")
    assert text.count(BEGIN) == 1, f"{path.name}: begin marker count {text.count(BEGIN)}"
    assert text.count(END) == 1, f"{path.name}: end marker count {text.count(END)}"
    start = text.index(BEGIN)
    stop = text.index(END) + len(END)
    assert start < stop
    return text[start:stop]


@pytest.mark.parametrize("name", AGENTS)
def test_agent_block_is_byte_identical_to_canonical(name: str) -> None:
    assert _block(ROOT / "agents" / name) == _block(CANON)


@pytest.mark.parametrize("name", AGENTS)
def test_begin_marker_follows_a_blank_line(name: str) -> None:
    text = (ROOT / "agents" / name).read_text(encoding="utf-8")
    assert "\n\n" + BEGIN + "\n" in text


@pytest.mark.parametrize("clause", sorted(CLAUSES))
def test_canonical_block_carries_full_clause(clause: str) -> None:
    assert CLAUSES[clause] in _block(CANON)


@pytest.mark.parametrize("name", AGENTS)
@pytest.mark.parametrize("clause", sorted(CLAUSES))
def test_each_agent_carries_full_clause(name: str, clause: str) -> None:
    assert CLAUSES[clause] in _block(ROOT / "agents" / name)
