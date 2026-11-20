"""Tests for hooks/agent_router.py (auto-invocation design, commit 2).

Spec (agentic-systems-architect design 2026-09-28): a UserPromptSubmit hint names the
right agent for a matching prompt, stays silent for everyday product vocabulary, fires at
most once per (session, agent), never when the prompt already names the agent or the agent
was already dispatched this session, and fails open. Path mode hints on agent/plan/KB files
and records an obligation for must-rules.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import agent_obligations as ao  # noqa: E402
import agent_router as ar  # noqa: E402

RULES = json.loads((Path(__file__).resolve().parents[2] / "knowledge" / "agent_triggers.json").read_text())


@pytest.fixture(autouse=True)
def tmp_claude(tmp_path, monkeypatch):
    # An ambient CSA_DISABLE_HOOKS=1 would make every router call a no-op (and flip `via`).
    monkeypatch.delenv("CSA_DISABLE_HOOKS", raising=False)
    monkeypatch.setattr(ar, "STATE_DIR", tmp_path / "state")
    monkeypatch.setattr(ar, "OBLIG_DIR", tmp_path / "oblig")
    monkeypatch.setattr(ar, "SPEND", tmp_path / "spend.jsonl")
    monkeypatch.setattr(ar, "CLAIMS", tmp_path / "claims.jsonl")
    monkeypatch.setattr(ar, "CLAUDE", tmp_path)
    return tmp_path


POSITIVE = [
    ("I want to sell the company within two years", "venture-director"),
    ("who are the likely acquirers and what is an exit plan", "venture-director"),
    ("help me find a co-founder for otherapp", "partner-recruiter"),
    ("I need to build a team for this app", "partner-recruiter"),
    ("we're hiring a carpenter, write the job posting", "hiring-specialist"),
    ("post a job on indeed for an office manager", "hiring-specialist"),
    ("fix the other-company google business profile and yelp listing", "marketing-director"),
    ("plan instagram content for othercompany", "marketing-director"),
    ("create a new agent for hiring", "agentic-systems-architect"),
    ("these workflows are burning my tokens", "agentic-systems-architect"),
    ("why is our gcp bill so high this month", "cost-strategist"),
]

NEGATIVE = [
    "show the Sales role in team management",
    "the estimate total is wrong for the shower job",
    "upsell the premium plan in the pricing page",
    "the contractor wants to hire a plumber for the job",
    "fix the login bug on staging",
    "add a sale price field to the catalog",
    "run the tests for the crm module",
    "why did the job fail in CI",
    "update the marketing site header",  # no company named -> no director hint
    "vendor cost for tile in the catalog",
    "change the subscription cost on the pricing page",
    "the job listing page is broken",
    "build a team management page",
    "show token usage on the admin portal",
    "write the agent prompt for iris",
    "csa landing page after login is blank",
    "/gtm improve other-company google ads",
    "we should sell the app to contractors via facebook ads",
]


@pytest.mark.parametrize("prompt,agent", POSITIVE)
def test_prompt_rules_route_to_the_right_agent(prompt, agent):
    rule = ar.match_prompt(prompt, RULES)
    assert rule is not None and rule["agent"] == agent, (prompt, rule)


@pytest.mark.parametrize("prompt", NEGATIVE)
def test_everyday_product_vocabulary_never_routes(prompt):
    assert ar.match_prompt(prompt, RULES) is None, prompt


def test_hint_once_per_session_and_agent():
    p = {"session_id": "s1", "prompt": "help me find a co-founder"}
    first = ar.handle_prompt(p, RULES)
    assert first and "partner-recruiter" in first and "operator" in first
    assert ar.handle_prompt(p, RULES) is None


def test_no_hint_when_prompt_names_the_agent():
    p = {"session_id": "s2", "prompt": "have partner-recruiter find a co-founder"}
    assert ar.handle_prompt(p, RULES) is None


def test_no_hint_when_agent_already_dispatched(tmp_claude):
    (tmp_claude / "spend.jsonl").write_text(json.dumps({"session": "s3", "agent_type": "partner-recruiter"}) + "\n")
    assert ar.handle_prompt({"session_id": "s3", "prompt": "find a co-founder"}, RULES) is None


def test_path_mode_agent_file_hints_and_records_obligation(tmp_claude):
    p = {"session_id": "s4", "tool_input": {"file_path": "/Users/x/.claude/agents/new-seat.md"}}
    out = ar.handle_path(p, RULES)
    assert out and "agentic-systems-architect" in out
    rows = (tmp_claude / "oblig" / "s4.jsonl").read_text().splitlines()
    assert json.loads(rows[0])["agent"] == "agentic-systems-architect"


def _plan(tmp_claude, body, name="new_thing_plan.md"):
    d = tmp_claude / "plans"
    d.mkdir(exist_ok=True)
    f = d / name
    f.write_text(body)
    return str(f)


def test_plan_file_with_high_tier_path_is_must(tmp_claude):
    f = _plan(tmp_claude, "# Plan\nEdit ~/.claude/hooks/agent_router.py to add a gate.\n")
    out = ar.handle_path({"session_id": "s5", "tool_input": {"file_path": f}}, RULES)
    assert "plan-reviewer" in out
    assert (tmp_claude / "oblig" / "s5.jsonl").exists()


def test_plan_file_over_150_lines_is_must(tmp_claude):
    f = _plan(tmp_claude, "# Plan\n" + "step\n" * 160)
    ar.handle_path({"session_id": "s5b", "tool_input": {"file_path": f}}, RULES)
    assert (tmp_claude / "oblig" / "s5b.jsonl").exists()


def test_short_plan_without_high_tier_paths_is_only_should(tmp_claude):
    f = _plan(tmp_claude, "# Plan\nRename a label in src/components/Button.tsx and docs/notes.md.\n")
    out = ar.handle_path({"session_id": "s5c", "tool_input": {"file_path": f}}, RULES)
    assert out and "plan-reviewer" in out  # still hinted
    assert not (tmp_claude / "oblig" / "s5c.jsonl").exists()  # but no Stop obligation


def test_plan_exactly_150_lines_is_not_long(tmp_claude):
    f = _plan(tmp_claude, "step\n" * 150)
    ar.handle_path({"session_id": "s5d", "tool_input": {"file_path": f}}, RULES)
    assert not (tmp_claude / "oblig" / "s5d.jsonl").exists()


def test_unreadable_plan_is_should_not_must(tmp_claude):
    p = {"session_id": "s5e", "tool_input": {"file_path": str(tmp_claude / "plans" / "ghost_plan.md")}}
    assert "plan-reviewer" in ar.handle_path(p, RULES)
    assert not (tmp_claude / "oblig" / "s5e.jsonl").exists()


# A short plan that only NAMES a high-risk thing: a bare basename or a directory, with
# no `dir/file.ext` path in it. Each is a plan the obligation must still catch.
_BARE_HIGH_TIER_PLANS = [
    ("bare-claude-md", "# Plan\nUpdate CLAUDE.md section 10.\n"),
    ("bare-settings", "# Plan\nEdit settings.json to register the hook.\n"),
    ("dir-hooks", "# Plan\nAdd a new gate under ~/.claude/hooks/\n"),
    ("dir-schedules", "# Plan\nChange the schedules/ prompts.\n"),
]


@pytest.mark.parametrize("label,body", _BARE_HIGH_TIER_PLANS, ids=[c[0] for c in _BARE_HIGH_TIER_PLANS])
def test_plan_naming_a_bare_high_risk_basename_or_directory_is_must(tmp_claude, label, body):
    f = _plan(tmp_claude, body, name=f"{label}_plan.md")
    out = ar.handle_path({"session_id": f"s-{label}", "tool_input": {"file_path": f}}, RULES)
    assert out and "plan-reviewer" in out
    assert (tmp_claude / "oblig" / f"s-{label}.jsonl").exists()


def test_names_high_tier_path_stays_quiet_for_ordinary_text():
    # Paired recovery for the widened matcher: everyday words and non-risky paths are not
    # swept up (a false positive costs a plan-reviewer dispatch).
    for text in (
        "Rename a label in Button.tsx and README.md, then update the docs.",
        "See src/components/ and docs/notes.md for context. e.g. a or/and b.",
        "Version 1.2.3 ships on 2026-10-14; ping the team (see the notes).",
    ):
        assert ar.names_high_tier_path(text) is False, text


def test_names_high_tier_path_handles_punctuation_and_case():
    assert ar.names_high_tier_path("Then edit `Settings.JSON`, carefully.") is True
    assert ar.names_high_tier_path("See hooks/review_risk_tier.py.") is True  # sentence period
    assert ar.names_high_tier_path("(touches `~/.claude/schedules/`)") is True


def test_names_high_tier_path_sees_a_late_token_in_a_long_list():
    # Every candidate is classified: a risky token must not be cut by a candidate cap.
    filler = " ".join(f"src/pkg{n:04d}/mod.py" for n in range(400))
    # "tools/..." sorts after every "src/..." token, i.e. past any head-of-list cap.
    assert ar.names_high_tier_path(filler + " finally tools/hooks/pretooluse_bash.py") is True


def _repo_with_extra_keywords(tmp_path, keywords):
    import subprocess

    repo = tmp_path / "plan_repo"
    (repo / ".claude" / "oversight").mkdir(parents=True)
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    manifest = {"schema_version": 1, "product": {"name": "W", "slug": "w"}, "github": {"repo": "a/w"}}
    if keywords is not None:
        manifest["security"] = {"extra_risk_keywords": keywords}
    (repo / ".claude" / "oversight" / "manifest.json").write_text(json.dumps(manifest))
    (repo / "plans").mkdir()
    return repo


def test_plan_naming_a_repo_specific_risk_keyword_path_is_must(tmp_claude, tmp_path):
    repo = _repo_with_extra_keywords(tmp_path, ["widgetledger"])
    f = repo / "plans" / "ledger_plan.md"
    f.write_text("# Plan\nTouch src/widgetledger/entries.py only.\n")
    out = ar.handle_path({"session_id": "s-extra", "tool_input": {"file_path": str(f)}}, RULES)
    assert out and "plan-reviewer" in out
    assert (tmp_claude / "oblig" / "s-extra.jsonl").exists()


def test_same_plan_without_the_repo_keyword_is_only_should(tmp_claude, tmp_path):
    repo = _repo_with_extra_keywords(tmp_path, None)
    f = repo / "plans" / "ledger_plan.md"
    f.write_text("# Plan\nTouch src/widgetledger/entries.py only.\n")
    ar.handle_path({"session_id": "s-noextra", "tool_input": {"file_path": str(f)}}, RULES)
    assert not (tmp_claude / "oblig" / "s-noextra.jsonl").exists()


def _agent_edit(session, name="a.md"):
    return {"session_id": session, "tool_input": {"file_path": f"/Users/x/.claude/agents/{name}"}}


def _oblig_rows(tmp_claude, session):
    f = tmp_claude / "oblig" / f"{session}.jsonl"
    return [json.loads(ln) for ln in f.read_text().splitlines()] if f.exists() else []


def test_agent_file_hints_once_per_unit_but_every_file_keeps_its_obligation(tmp_claude):
    assert ar.handle_path(_agent_edit("s8", "a.md"), RULES)  # first edit of the unit: the one hint
    assert ar.handle_path(_agent_edit("s8", "b.md"), RULES) is None  # same unit: no second hint ...
    assert ar.handle_path(_agent_edit("s8", "a.md"), RULES) is None  # ... and a repeat edit adds nothing
    rows = _oblig_rows(tmp_claude, "s8")
    # ... but BOTH changed agent definitions are on the ledger, one row each.
    assert sorted(os.path.basename(r["path"]) for r in rows) == ["a.md", "b.md"]


def test_agent_file_hint_asks_for_the_whole_unit_to_be_reviewed(tmp_claude):
    out = ar.handle_path(_agent_edit("s8h", "a.md"), RULES)
    assert "review unit" in out and "all of them" in out


def test_stop_reminder_names_every_agent_file_edited_in_the_unit(tmp_claude, monkeypatch, capsys):
    agents = tmp_claude / ".claude" / "agents"
    agents.mkdir(parents=True)
    for n in ("a.md", "b.md"):
        (agents / n).write_text("x")
        ar.handle_path({"session_id": "s8s", "tool_input": {"file_path": str(agents / n)}}, RULES)
    for name, val in (("CLAUDE", tmp_claude), ("OBLIG_DIR", tmp_claude / "oblig"),
                      ("SPEND", tmp_claude / "spend.jsonl"), ("CLAIMS", tmp_claude / "claims.jsonl"),
                      ("PLAN_LEDGER", tmp_claude / "plan_reviews.jsonl")):
        monkeypatch.setattr(ao, name, val)
    monkeypatch.setattr(sys, "stdin", type("S", (), {"read": staticmethod(lambda: json.dumps({"session_id": "s8s"}))})())
    assert ao.main() == 0
    reason = json.loads(capsys.readouterr().out)["reason"]
    assert "a.md" in reason and "b.md" in reason
    # Paired recovery: ONE dispatch after the last edit clears both.
    (tmp_claude / "spend.jsonl").write_text(json.dumps(
        {"session": "s8s2", "agent_type": "agentic-systems-architect", "ts": "2999-01-01T00:00:00Z"}) + "\n")
    for n in ("a.md", "b.md"):
        ar.handle_path({"session_id": "s8s2", "tool_input": {"file_path": str(agents / n)}}, RULES)
    monkeypatch.setattr(sys, "stdin", type("S", (), {"read": staticmethod(lambda: json.dumps({"session_id": "s8s2"}))})())
    assert ao.main() == 0
    assert capsys.readouterr().out.strip() == ""


_NO_OBLIGATION_RULES = {"path_rules": [{
    "id": "quiet-file", "agent": "quiet-agent", "must": False, "once_per_session_until_review": True,
    "hint": "a quiet file changed", "globs": ["*/zzz/*.md"]}]}


def test_once_per_unit_rule_that_records_no_obligation_still_hints_once_per_unit(tmp_claude):
    # RED before the unit marker: with no obligation rows the unit never "started", so
    # every edit reset the hint and fired it again.
    def edit(n):
        return {"session_id": "sq", "tool_input": {"file_path": f"/Users/x/zzz/{n}.md"}}

    assert ar.handle_path(edit("a"), _NO_OBLIGATION_RULES)
    assert ar.handle_path(edit("b"), _NO_OBLIGATION_RULES) is None
    assert ar.handle_path(edit("c"), _NO_OBLIGATION_RULES) is None
    assert _oblig_rows(tmp_claude, "sq") == []
    # Paired recovery: once the agent is dispatched, the next edit hints again.
    (tmp_claude / "spend.jsonl").write_text(json.dumps(
        {"session": "sq", "agent_type": "quiet-agent", "ts": "2999-01-01T00:00:00Z"}) + "\n")
    assert ar.handle_path(edit("d"), _NO_OBLIGATION_RULES)


def test_agent_file_new_unit_after_review_dispatch(tmp_claude):
    ar.handle_path(_agent_edit("s9"), RULES)
    (tmp_claude / "spend.jsonl").write_text(json.dumps(
        {"session": "s9", "agent_type": "agentic-systems-architect", "ts": "2999-01-01T00:00:00Z"}) + "\n")
    assert ar.handle_path(_agent_edit("s9", "b.md"), RULES)  # review recorded -> new unit, hints again
    assert len((tmp_claude / "oblig" / "s9.jsonl").read_text().splitlines()) == 2
    # The SAME file edited again in the new unit is obligated again (the old row was
    # cleared by that review; the new edit is unreviewed content).
    ar.handle_path(_agent_edit("s9", "a.md"), RULES)
    assert [os.path.basename(r["path"]) for r in _oblig_rows(tmp_claude, "s9")] == ["a.md", "b.md", "a.md"]


def test_agent_file_unit_is_per_session(tmp_claude):
    ar.handle_path(_agent_edit("s10"), RULES)
    assert ar.handle_path(_agent_edit("s11"), RULES)
    assert (tmp_claude / "oblig" / "s11.jsonl").exists()


def _stdin(monkeypatch, payload):
    monkeypatch.setattr(sys, "stdin", type("S", (), {"read": staticmethod(lambda: json.dumps(payload))})())


def test_router_off_is_recorded(monkeypatch, capsys, tmp_claude):
    (tmp_claude / ".router_off").write_text("")
    _stdin(monkeypatch, {"session_id": "s12", "tool_input": {"file_path": "/Users/x/.claude/agents/a.md"}})
    assert ar.main(["--path"]) == 0
    assert capsys.readouterr().out == ""
    row = json.loads((tmp_claude / "state" / "router_off.jsonl").read_text().splitlines()[0])
    assert row["session"] == "s12" and row["mode"] == "path" and row["via"] == ".router_off"
    assert not (tmp_claude / "oblig").exists()


def test_router_on_records_nothing_and_still_hints(monkeypatch, capsys, tmp_claude):
    _stdin(monkeypatch, {"session_id": "s13", "tool_input": {"file_path": "/Users/x/.claude/agents/a.md"}})
    assert ar.main(["--path"]) == 0
    assert "agentic-systems-architect" in capsys.readouterr().out
    assert not (tmp_claude / "state" / "router_off.jsonl").exists()


def test_path_mode_kb_file_hints_without_obligation(tmp_claude):
    p = {"session_id": "s6", "tool_input": {"file_path": "/Users/x/.claude/knowledge/hiring_kb/posting/x.md"}}
    assert "claims verification" in ar.handle_path(p, RULES)
    assert not (tmp_claude / "oblig" / "s6.jsonl").exists()


def test_path_mode_ignores_ordinary_files():
    p = {"session_id": "s7", "tool_input": {"file_path": "/Users/x/Desktop/app/modules/crm/api.py"}}
    assert ar.handle_path(p, RULES) is None


def test_fails_open_on_bad_input(monkeypatch, capsys):
    monkeypatch.setattr(sys, "stdin", type("S", (), {"read": staticmethod(lambda: "{not json")})())
    assert ar.main([]) == 0
    assert capsys.readouterr().out == ""


def test_kill_switch(monkeypatch, capsys, tmp_claude):
    (tmp_claude / ".router_off").write_text("")
    monkeypatch.setattr(sys, "stdin", type("S", (), {"read": staticmethod(lambda: json.dumps({"prompt": "find a co-founder"}))})())
    assert ar.main([]) == 0
    assert capsys.readouterr().out == ""


def test_machine_text_never_routes():
    for text in ["This session is being continued from a previous conversation... find a co-founder",
                 "Read and obey ~/.claude/schedules/prompts/_preamble.txt first ... sell the company",
                 "x " * 1200 + " find a co-founder"]:
        assert ar.handle_prompt({"session_id": "m", "prompt": text}, RULES) is None


def test_plan_rule_skips_handoffs_and_reports(tmp_claude):
    for name in ["handoff_post_deploy_2026_09_09.md", "gate_verdict2.md", "weekly_report_plan.md", "gtm_pack_facts_x.md"]:
        p = {"session_id": "h", "tool_input": {"file_path": f"/Users/x/.claude/plans/{name}"}}
        assert ar.handle_path(p, RULES) is None, name
    assert not (tmp_claude / "oblig" / "h.jsonl").exists()


def test_plan_rule_is_case_insensitive(tmp_claude):
    p = {"session_id": "ci", "tool_input": {"file_path": "/Users/x/Desktop/Co/plans/v2/00_MASTER_PLAN.md"}}
    assert "plan-reviewer" in ar.handle_path(p, RULES)


def test_plan_rule_matches_real_plan_under_a_review_named_folder():
    p = {"session_id": "rv", "tool_input": {"file_path": "/Users/x/Desktop/Co/Google_Ads_Review_2026_09_25/plans/v2/00_MASTER_PLAN.md"}}
    assert "plan-reviewer" in ar.handle_path(p, RULES)


def test_plan_rule_ignores_findings_inside_a_plan_named_folder(tmp_claude):
    p = {"session_id": "pf", "tool_input": {"file_path": "/Users/x/.claude/plans/master_plan_v2_inputs/architecture_findings.md"}}
    assert ar.handle_path(p, RULES) is None


def test_plan_rule_accepts_review_in_plan_name():
    p = {"session_id": "rn", "tool_input": {"file_path": "/Users/x/.claude/plans/review_ladder_redesign_plan.md"}}
    assert "plan-reviewer" in ar.handle_path(p, RULES)


def test_bash_fast_path_is_case_insensitive(tmp_path):
    import subprocess
    sh = Path(__file__).resolve().parents[1] / "agent_router_path.sh"
    payload = json.dumps({"session_id": "b", "tool_input": {"file_path": "/Users/x/Product/Plans/q4_plan.md"}})
    body = sh.read_text().replace('python3 "$HOME/.claude/hooks/agent_router.py" --path', "echo LAUNCHED")
    script = tmp_path / "shim.sh"
    script.write_text(body)
    out = subprocess.run(["bash", str(script)], input=payload, capture_output=True, text=True).stdout
    assert "LAUNCHED" in out


def test_plan_rule_matches_file_name_not_folder_name(tmp_claude):
    p = {"session_id": "fn", "tool_input": {"file_path": "/Users/x/.claude/plans/master_plan_v2_inputs/COVERAGE_TABLE.md"}}
    assert ar.handle_path(p, RULES) is None
