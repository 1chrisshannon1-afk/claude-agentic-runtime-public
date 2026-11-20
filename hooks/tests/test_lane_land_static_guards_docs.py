"""Doc pins for the lane-land static-guard gate (OtherApp #nnnn, fleet rule #nnnn; work/p2g/DESIGN.md section 5).

The operator-facing copy is what a sub-agent follows when it runs step 2.5 of /lane-land and when `lane.sh land`
refuses `static-guards-unverified`. A command in the skill that the helper would reject (a typo in a flag, a budget
over the Bash tool cap) would make every land fail at the gate, so the skill's command line is parsed with the
helper's OWN argument parser and flag validator, not compared as text.

Run: PYTHONDONTWRITEBYTECODE=1 nice -n 15 python3 -m pytest -p no:cacheprovider -q <this file>
Override the tree under test with LANE_DOCS_ROOT (the directory holding skills/, docs/, knowledge/, scripts/).
"""

from __future__ import annotations

import importlib.util
import os
import re
import shlex
from pathlib import Path
from types import ModuleType
from typing import List

import pytest

ROOT = Path(os.environ.get("LANE_DOCS_ROOT") or Path(__file__).resolve().parents[2])
SKILL = ROOT / "skills" / "lane-land" / "SKILL.md"
SUBSYSTEMS = ROOT / "docs" / "subsystems" / "skills-and-commands.md"
FLOW = ROOT / "knowledge" / "worktree_integration_flow.md"
HELPER = Path(os.environ.get("SG_HELPER_PY") or ROOT / "scripts" / "lane_static_guards.py")


def _need(p: Path) -> str:
    if not p.is_file():
        pytest.skip("%s is not part of this tree" % p)
    return p.read_text(encoding="utf-8")


def _helper() -> ModuleType:
    spec = importlib.util.spec_from_file_location("lane_static_guards_docs_probe", str(HELPER))
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _step_25(skill: str) -> str:
    m = re.search(r"^2\.5 \*\*Static guards\*\*.*?(?=^\d+\. \*\*|\Z)", skill, re.S | re.M)
    assert m, "the skill has no step 2.5 'Static guards' section"
    return m.group(0)


def _run_command(step: str) -> List[str]:
    m = re.search(r"`python3 ~/\.claude/scripts/lane_static_guards\.py (run [^`]*?); echo \"rc=\$\?\"`", step)
    assert m, "step 2.5 carries no `lane_static_guards.py run ...; echo \"rc=$?\"` command"
    return shlex.split(m.group(1).replace("<main>", "/main").replace("<n>", "7").replace("<wt>", "/wt").replace("<base_ref>", "origin/main"))


def test_the_skill_has_step_2_5_between_step_2_and_step_3():
    skill = _need(SKILL)
    heads = [m.group(1) for m in re.finditer(r"^(\d(?:\.\d)?)\.? \*\*", skill, re.M)]
    assert "2.5" in heads
    k = heads.index("2.5")
    assert heads[k - 1] == "2" and heads[k + 1] == "3"


def test_the_skills_run_command_is_accepted_by_the_helpers_own_parser_and_flag_validator():
    h = _helper()
    argv = _run_command(_step_25(_need(SKILL)))
    ns = h.build_parser().parse_args(argv)
    h.validate_flags(ns)
    assert ns.cmd == "run"
    assert ns.budget_seconds == 540 and ns.batch_timeout == 300


def test_the_skill_tells_the_runner_to_use_the_ten_minute_tool_timeout_because_540s_exceeds_the_default():
    step = _step_25(_need(SKILL))
    assert "timeout: 600000" in step
    assert step.count("timeout: 600000") >= 2, "the re-run after exit 4 must also carry the long timeout"


def test_the_skill_says_exit_4_is_progress_not_a_failure_and_not_a_pass():
    step = _step_25(_need(SKILL))
    assert re.search(r"Exit 4 = `INCOMPLETE", step)
    assert "NOT a failure and NOT a pass" in step
    assert "do not count toward the 3-strike" in step.replace("\n   ", " ")


def test_the_skill_maps_every_helper_exit_code_and_refusal_token_the_helper_can_print():
    h = _helper()
    step = _step_25(_need(SKILL)).replace("\n   ", " ")
    assert "Exit 0" in step and "Exit 3" in step and "Exit 2" in step
    for token in (
        "static-guards-failed",
        "static-guards-run-failed",
        "static-guards-selector-failed",
        "static-guards-busy",
        "nothing-to-land",
        "dirty-tree",
        "all-skipped",
        "no-tests-for",
        "not configured",
    ):
        assert token in step, token
    assert (h.EXIT_OK, h.EXIT_UNSURE, h.EXIT_REFUSED, h.EXIT_INCOMPLETE) == (0, 2, 3, 4)


def test_the_skill_says_a_helper_failure_to_tell_is_never_a_pass():
    assert "never read it as a pass" in _step_25(_need(SKILL)).replace("\n   ", " ")


def test_the_skill_documents_the_unverified_refusal_at_the_land_handler_with_exit_31():
    skill = _need(SKILL).replace("\n      ", " ")
    m = re.search(r"\*\*`static-guards-unverified`\*\* \(exit 31\)(.*?)(?=\n   - \*\*|\n\d+\. )", skill, re.S)
    assert m, "the step 5 refusal handler for static-guards-unverified is missing"
    handler = m.group(1)
    assert "Re-run step 2.5" in handler
    for seam in ("LANE_HERMETIC", "LANE_STATIC_GUARDS_PY", "REPO_MANIFEST_PY", "LANE_DIR"):
        assert seam in handler, "the handler must forbid setting the test seam %s" % seam


def test_the_skill_requires_the_static_guard_lines_in_the_pr_style_report_and_the_close_out():
    skill = _need(SKILL).replace("\n   ", " ").replace("\n      ", " ")
    assert skill.count("static-guards:") >= 3
    assert "Step 2 or 2.5 failure" in skill


def test_the_subsystem_doc_and_the_flow_doc_name_the_gate_its_key_and_its_exit_code():
    sub = _need(SUBSYSTEMS)
    flow = _need(FLOW)
    for doc in (sub, flow):
        assert "lane.static_guards" in doc
        assert "static-guards-unverified" in doc
        assert "exit 31" in doc
    assert "scripts/lane_static_guards.py" in sub
    assert "step 2.5" in sub and "step 2.5" in flow


def test_the_honor_system_residuals_are_documented_in_the_helper_and_the_subsystem_doc():
    """TA_r1 nits: three residuals are disclosed, not left for a reader to discover."""
    sub = _need(SUBSYSTEMS).replace("\n", " ")
    assert "honor-system control, not a boundary" in sub
    assert "removing `lane.static_guards` from the committed manifest makes the gate inert" in sub
    assert "plain files any command can write" in sub
    helper = _need(HELPER)
    assert "Honor-system residuals" in helper and "makes the gate inert" in helper and "plain files any command can write" in helper
    assert "honor-system, not a security boundary" in helper
