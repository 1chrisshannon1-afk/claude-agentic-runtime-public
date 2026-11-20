"""Tests owned by the P2.2 / P2.4 unit of the token-efficiency plan (2026-10-14).

`code-reviewer-standard` is the Sonnet moderate-tier reviewer of record; `session-coordinator`
is retired. These live in their own file (not in `test_model_pin_parity.py` or
`test_sync_agent_rules.py`) because they read THIS unit's agent file and policy pin: a test file
shared with another unit's work cannot be committed on its own without either landing that other
unit's code or going red. Each test here depends only on files the P2 unit commits.

What these prove, and what they cannot: they pin the facts around the agent (model, tools,
policy pin, no roster-check finding, the retirement) and the presence of its safety wiring in the
prompt. Whether a Sonnet seat that applies `code-reviewer.md`'s rubric by reference reviews a
moderate diff as well as `code-reviewer` does is NOT provable from the text; that needs the
two-dispatch probe recorded on the P2 tracking issue (plan P8: moderate-tier catch rate must stay
at least 80% of the Opus baseline, else route moderate back to `code-reviewer`).
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import model_pin_parity as mpp  # noqa: E402
import sync_agent_rules as sar  # noqa: E402

_CLAUDE_DIR = Path(__file__).resolve().parents[2]
_AGENT = _CLAUDE_DIR / "agents" / "code-reviewer-standard.md"


def _frontmatter(path: Path) -> dict:
    return sar.parse_frontmatter(path.read_text(encoding="utf-8"))


def _body(path: Path) -> str:
    text = path.read_text(encoding="utf-8")
    return text.split("\n---\n", 1)[1] if text.startswith("---\n") else text


# --- the agent is a pinned Sonnet seat, not sanctioned-Opus ---------------------


def test_code_reviewer_standard_is_pinned_sonnet_on_disk_and_in_policy():
    agents_dir = Path(mpp.DEFAULT_AGENTS_DIR)
    assert (agents_dir / "code-reviewer-standard.md").is_file()
    assert mpp.frontmatter_model((agents_dir / "code-reviewer-standard.md").read_text()) == "sonnet"
    pins = json.loads(Path(mpp.DEFAULT_POLICY_PATH).read_text())["agent_pins"]
    assert pins["code-reviewer-standard"] == "sonnet"


def test_code_reviewer_standard_is_not_a_sanctioned_opus_seat():
    # A Sonnet pin must never be added to the Opus sanction set (the two move together).
    assert "code-reviewer-standard" not in sar.OPUS_AGENTS


def test_code_reviewer_standard_has_same_tools_as_code_reviewer():
    agents_dir = Path(mpp.DEFAULT_AGENTS_DIR)

    def tools(name):
        for line in (agents_dir / name).read_text().splitlines():
            if line.startswith("tools:"):
                return [t.strip() for t in line[len("tools:") :].split(",")]
        return None

    assert tools("code-reviewer-standard.md") == tools("code-reviewer.md")


def test_live_parity_names_no_violation_for_new_or_retired_agents():
    violations = mpp.check(mpp.DEFAULT_AGENTS_DIR, mpp.DEFAULT_POLICY_PATH)
    for v in violations:
        assert "code-reviewer-standard" not in v, v
        assert "session-coordinator" not in v, v


def test_live_roster_has_no_finding_for_code_reviewer_standard():
    """P2.2: the new Sonnet reviewer must not trip any contract/roster check
    (model-drift, missing anchor, tools grant) against the REAL runtime."""
    contract_text, agents = sar.load_docs(str(_CLAUDE_DIR))
    names = [n for n, _ in agents]
    assert "code-reviewer-standard.md" in names
    assert "session-coordinator.md" not in names
    problems = sar.check_consistency(contract_text, agents)
    assert [p for p in problems if "code-reviewer-standard" in str(p)] == []


# --- session-coordinator is retired (P2.4) -----------------------------------


def test_session_coordinator_is_retired_from_roster_and_policy():
    assert not (Path(mpp.DEFAULT_AGENTS_DIR) / "session-coordinator.md").exists()
    pins = json.loads(Path(mpp.DEFAULT_POLICY_PATH).read_text())["agent_pins"]
    assert "session-coordinator" not in pins


def test_session_coordinator_has_no_roster_metadata_or_explainer_left():
    meta = json.loads((_CLAUDE_DIR / "knowledge" / "agent_meta.json").read_text())
    assert "session-coordinator" not in meta
    assert not (_CLAUDE_DIR / "docs" / "agents" / "session-coordinator.md").exists()


# --- the agent's prompt carries its safety wiring ---------------------------------


def test_prompt_points_at_the_code_reviewer_rubric_and_keeps_the_contract_anchor():
    body = _body(_AGENT)
    assert "~/.claude/agents/code-reviewer.md" in body
    assert "~/.claude/CLAUDE.md" in body  # contract-anchor citation the roster check requires


def test_prompt_checks_its_own_routing_and_stops_off_tier():
    # It must ask the classifier who the reviewer of record is, and refuse a high-tier or
    # trust-surface change (the cheap seat must never silently review what it is not for).
    body = _body(_AGENT)
    assert "review_risk_tier.py" in body
    assert re.search(r"field 3", body)
    assert "STOP" in body
    assert "code-reviewer" in body and "trust-architect" in body


def test_prompt_names_what_confirmatory_pass_means():
    # `confirmatory-pass` (field 3 for a trivial change) is not an agent type; the prompt
    # says this seat is that pass, and that the recorded reviewer type is its own.
    body = _body(_AGENT)
    assert "confirmatory-pass" in body
    assert "--reviewer code-reviewer-standard" in body


def test_prompt_overrides_the_cp_r_instruction_with_the_single_file_rule():
    # code-reviewer.md says to `cp -R` the affected directory for the revert-and-rerun;
    # CLAUDE.md §2 forbids copying a repo root or a large subtree. This seat must carry the
    # §2 rule instead, and must not itself instruct a directory copy.
    flat = " ".join(_body(_AGENT).split())
    assert "follow `~/.claude/CLAUDE.md` §2 instead" in flat
    assert "`cp <file> <scratch>/`" in flat
    assert "never `cp -R` or `cp -a` a repo root or a large subtree" in flat
    # Every `cp -R` mention is either the quoted code-reviewer.md wording or the prohibition.
    for m in re.finditer(r"cp -R", flat):
        window = flat[max(0, m.start() - 60) : m.end() + 5]
        assert "says to" in window or "never" in window, window


def test_frontmatter_declares_a_findings_only_sonnet_seat():
    fm = _frontmatter(_AGENT)
    assert fm.get("model") == "sonnet"
    held = {t.strip() for t in fm.get("tools", "").split(",")}
    assert held and held.isdisjoint({"Edit", "Write", "MultiEdit", "NotebookEdit", "Agent", "Task"})


# --- the policy ladder names the reviewer by tier ---------------------------------


def test_policy_review_ladder_names_the_moderate_tier_reviewer():
    policy = json.loads((_CLAUDE_DIR / "knowledge" / "model_policy.json").read_text())
    ladder = json.dumps(policy["session_rules"]["review_ladder"])
    assert "code-reviewer-standard" in ladder
    for tier_word in ("moderate", "high", "trust-surface"):
        assert tier_word in ladder, tier_word


# --- the sections the prompt names exist in the rubric it defers to ----------------


def test_every_section_title_the_prompt_names_exists_in_code_reviewer_md():
    # The prompt tells the Sonnet seat to follow nine sections of code-reviewer.md by exact title.
    # If a section is renamed or dropped there, the seat would silently be told to apply a
    # section that does not exist (a weaker review that nothing flags), so every named title
    # must still be a heading in code-reviewer.md.
    flat = " ".join(_body(_AGENT).split())
    m = re.search(r"follow every section of it as if it were this file:(.*?)\. Nothing in it", flat)
    assert m, "the Rubric paragraph no longer lists the code-reviewer.md sections"
    named = re.findall(r'"([^"]+)"', m.group(1))
    assert len(named) == 9, named

    reviewer = (_CLAUDE_DIR / "agents" / "code-reviewer.md").read_text(encoding="utf-8")
    headings = [h.strip() for h in re.findall(r"^#{1,6}\s+(.+)$", reviewer, flags=re.MULTILINE)]
    missing = [t for t in named if not any(t in h for h in headings)]
    assert missing == [], f"named in code-reviewer-standard.md but absent from code-reviewer.md: {missing}"
