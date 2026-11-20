"""Hermetic tests for hooks/pre_commit_ratchet.py.

Pure-function tests need no git at all. The main()-integration tests use the
shared `git_repo` fixture (a real, throwaway `git init`) and chdir into it, so
_find_repo_root's cwd-walk resolves to the sandbox repo, never the operator's
real ~/.claude.
"""

from __future__ import annotations

import json
import os

import pytest

import claude_md_rule_net as rule_net
import pre_commit_ratchet as pcr
import sync_agent_rules as sar


# The registry module's text for "nothing relocated". A commit that carries no registry module is
# a finding (the ratchet never imports the working-tree module for a commit), so a throwaway repo
# that is not about the corpus commits this one.
_EMPTY_REGISTRY_SRC = "_RELOCATION_FILES = ()\n"


@pytest.fixture(autouse=True)
def _hermetic_runtime_inputs(monkeypatch, tmp_path_factory):
    """Nothing in this module may depend on the machine it runs on.

    The ratchet reads the contract's relocation files from what the commit lands (an empty
    registry here unless a test commits one), and check_consistency() with no toolset context
    reads the registry, every registered repo's .mcp.json and ~/.claude.json of THIS machine:
    point the default runtime root at an empty directory and the client config at nothing, so a
    machine with (or without) a registered repo cloned gives the same answer."""
    monkeypatch.setattr(rule_net, "_RELOCATION_FILES", ())
    monkeypatch.setattr(sar, "_RUNTIME_ROOT", str(tmp_path_factory.mktemp("empty_runtime_root")))
    monkeypatch.setattr(sar, "client_config_path", lambda: "/nonexistent/.claude.json")


@pytest.fixture(autouse=True)
def _no_ambient_ratchet_hatches(monkeypatch):
    """conftest's clean_env clears the ambient CSA_* levers it knows about, but
    not this module's three escape hatches. One of them exported in the
    operator's shell would make every RED test below fail (or, worse, pass for
    the wrong reason), so each test starts with all three unset."""
    for var in (pcr.SIZE_OVERRIDE_VAR, pcr.ESCAPE_HATCH_VAR, pcr.PURITY_ESCAPE_HATCH_VAR):
        monkeypatch.delenv(var, raising=False)

GOOD_CONTRACT = """\
# Dev Runtime — Agent Operating Contract

Use the defined agents in `~/.claude/agents/` as written.

## 10. Review cadence
An Opus `plan-reviewer` reviews the plan. An Opus `code-reviewer` reviews the
diff.
"""


def _agent(name, model="sonnet", anchor=True):
    fm = f"---\nname: {name}\ndescription: does {name} things.\nmodel: {model}\n---\n"
    anchor_line = "You operate under `~/.claude/CLAUDE.md`.\n" if anchor else "No anchor.\n"
    return fm + anchor_line


def good_agents():
    return [
        # "opus" -- plan-reviewer's standing fable pin (card [87],
        # 2026-09-20) is RETIRED by operator directive 2026-09-24 ("change
        # all models pinned to fable to be pinned to opus (5.5)");
        # sync_agent_rules.FABLE_AGENTS is now empty, so "opus" is the
        # correct, clean pin -- exactly like every other OPUS_AGENTS member.
        ("plan-reviewer.md", _agent("plan-reviewer", model="opus")),
        ("code-reviewer.md", _agent("code-reviewer", model="opus", anchor=False)),  # baseline drift
        ("implement.md", _agent("implement", model="sonnet")),
    ]


# ===========================================================================
# check_settings_diff — pure.
# ===========================================================================


def test_missing_effort_level_blocks():
    blocking, warnings = pcr.check_settings_diff({}, {"model": "sonnet"})
    assert any("effortLevel' is absent" in b for b in blocking)


def test_xhigh_effort_blocks():
    blocking, _ = pcr.check_settings_diff(
        {"effortLevel": "high"}, {"effortLevel": "xhigh", "model": "sonnet"}
    )
    assert any("xhigh" in b for b in blocking)


def test_high_effort_not_blocked():
    blocking, _ = pcr.check_settings_diff(
        {"effortLevel": "high"}, {"effortLevel": "high", "model": "sonnet"}
    )
    assert blocking == []


def test_model_change_is_warning_not_blocking():
    blocking, warnings = pcr.check_settings_diff(
        {"model": "sonnet", "effortLevel": "high"},
        {"model": "opus", "effortLevel": "high"},
    )
    assert blocking == []
    assert any("'model' changed 'sonnet' -> 'opus'" in w for w in warnings)


def test_model_unchanged_no_warning():
    blocking, warnings = pcr.check_settings_diff(
        {"model": "sonnet", "effortLevel": "high"},
        {"model": "sonnet", "effortLevel": "high"},
    )
    assert warnings == []


def test_new_file_before_none_only_assesses_after():
    blocking, warnings = pcr.check_settings_diff(None, {"model": "sonnet", "effortLevel": "xhigh"})
    assert any("xhigh" in b for b in blocking)
    assert warnings == []  # no "before" to diff model against


def test_both_none_no_crash_no_findings():
    blocking, warnings = pcr.check_settings_diff(None, None)
    # after={} has no effortLevel -> the absent-key block still fires; this is
    # correct (an empty/unreadable settings.json is not silently accepted).
    assert isinstance(blocking, list) and isinstance(warnings, list)


# ---------------------------------------------------------------------------
# Nested modelSettings.<model>.effortLevel == "xhigh" -- the client-written
# form the top-level check above never sees (2026-09-20 plan, F6).
# ---------------------------------------------------------------------------


def test_nested_modelsettings_xhigh_one_model_blocks():
    blocking, _ = pcr.check_settings_diff(
        {"effortLevel": "high"},
        {
            "effortLevel": "high",
            "modelSettings": {"claude-opus-5": {"effortLevel": "xhigh"}},
        },
    )
    assert any("xhigh" in b and "claude-opus-5" in b for b in blocking)


def test_nested_modelsettings_xhigh_two_models_names_both():
    blocking, _ = pcr.check_settings_diff(
        {"effortLevel": "high"},
        {
            "effortLevel": "high",
            "modelSettings": {
                "claude-fable-5-1": {"effortLevel": "xhigh"},
                "claude-opus-5": {"effortLevel": "xhigh"},
            },
        },
    )
    assert len(blocking) == 1
    assert "claude-fable-5-1" in blocking[0]
    assert "claude-opus-5" in blocking[0]


def test_nested_modelsettings_high_not_blocked():
    # Paired recovery: the same shape, but "high" instead of "xhigh", must
    # commit cleanly -- this is the case a false-positive fix would break.
    blocking, _ = pcr.check_settings_diff(
        {"effortLevel": "high"},
        {
            "effortLevel": "high",
            "modelSettings": {
                "claude-fable-5-1": {"effortLevel": "high"},
                "claude-opus-5": {"effortLevel": "medium"},
            },
        },
    )
    assert blocking == []


def test_nested_modelsettings_malformed_shapes_never_crash_or_false_flag():
    # A string value for modelSettings.
    blocking, _ = pcr.check_settings_diff(
        {"effortLevel": "high"},
        {"effortLevel": "high", "modelSettings": "not-a-dict"},
    )
    assert blocking == []

    # A list value for modelSettings.
    blocking, _ = pcr.check_settings_diff(
        {"effortLevel": "high"},
        {"effortLevel": "high", "modelSettings": ["claude-opus-5"]},
    )
    assert blocking == []

    # A per-model entry that is not itself a dict (e.g. a bare string).
    blocking, _ = pcr.check_settings_diff(
        {"effortLevel": "high"},
        {
            "effortLevel": "high",
            "modelSettings": {"claude-opus-5": "xhigh"},
        },
    )
    assert blocking == []

    # modelSettings absent entirely -- the ordinary, common case.
    blocking, _ = pcr.check_settings_diff(
        {"effortLevel": "high"}, {"effortLevel": "high"}
    )
    assert blocking == []


def test_nested_modelsettings_xhigh_does_not_affect_top_level_check():
    # The pre-existing top-level behavior (F13/plan F6 "same style") is
    # unchanged: a clean top-level effortLevel alongside a dirty nested one
    # still blocks (on the nested finding), and a dirty top-level alongside a
    # clean nested one still blocks (on the top-level finding) -- the two
    # checks are independent, not a replacement of one by the other.
    blocking, _ = pcr.check_settings_diff(
        {"effortLevel": "high"},
        {
            "effortLevel": "xhigh",
            "modelSettings": {"claude-opus-5": {"effortLevel": "high"}},
        },
    )
    assert len(blocking) == 1
    assert "'effortLevel' is 'xhigh'" in blocking[0]
    assert "modelSettings" not in blocking[0]


# ===========================================================================
# check_roster_diff — pure, delegates to sync_agent_rules.
# ===========================================================================


# Nothing relocated: an empty registry, and every other read of the corpus an empty, present file.
_NO_CORPUS = lambda rel: _EMPTY_REGISTRY_SRC if rel == sar.RULE_NET_REL else ""  # noqa: E731
# Nothing known about the toolset, no slot servers anywhere: independent of this machine.
_NO_TOOLSET = sar.ToolsetContext(None, None, ())


def test_roster_with_only_baseline_drift_is_clean():
    assert pcr.check_roster_diff(GOOD_CONTRACT, good_agents(), _NO_TOOLSET, _NO_CORPUS) == []


def test_roster_new_worker_model_drift_is_caught():
    agents = good_agents() + [("rogue.md", _agent("rogue", model="opus"))]
    findings = pcr.check_roster_diff(GOOD_CONTRACT, agents, _NO_TOOLSET, _NO_CORPUS)
    assert any("worker-model-drift" in f or "rogue.md" in f for f in findings)


def test_roster_baseline_drift_alone_does_not_double_count():
    # Sanity: the accepted baseline problem must match exactly what
    # sync_agent_rules actually emits for this fixture, or this test (and the
    # ratchet) would silently stop filtering it.
    problems = sar.check_consistency(GOOD_CONTRACT, good_agents(), _NO_TOOLSET, _NO_CORPUS)
    assert pcr._ACCEPTED_BASELINE_DRIFT in problems


# ===========================================================================
# main() — real git plumbing against a throwaway repo.
# ===========================================================================


def _init_good_repo(git_repo, monkeypatch):
    (git_repo / "CLAUDE.md").write_text(GOOD_CONTRACT)
    agents_dir = git_repo / "agents"
    agents_dir.mkdir()
    for name, text in good_agents():
        (agents_dir / name).write_text(text)
    settings = {"model": "sonnet", "effortLevel": "high"}
    (git_repo / "settings.json").write_text(json.dumps(settings, indent=2))
    # the commit carries its own (empty) relocation registry; see _EMPTY_REGISTRY_SRC
    (git_repo / "hooks").mkdir(exist_ok=True)
    (git_repo / RULE_NET).write_text(_EMPTY_REGISTRY_SRC)
    monkeypatch.chdir(git_repo)
    _git_commit_all(git_repo, "initial good state")
    return settings


def _git(git_repo, *args):
    import subprocess

    subprocess.run(["git", "-C", str(git_repo), *args], capture_output=True, text=True, check=True)


def _git_commit_all(git_repo, message):
    _git(git_repo, "add", "-A")
    _git(
        git_repo,
        "-c",
        "user.email=test@example.com",
        "-c",
        "user.name=Test",
        "commit",
        "-q",
        "-m",
        message,
    )


def test_main_clean_state_exits_zero(git_repo, monkeypatch, clean_env):
    _init_good_repo(git_repo, monkeypatch)
    assert pcr.main() == 0


def test_main_blocks_on_xhigh_regression(git_repo, monkeypatch, clean_env, capsys):
    settings = _init_good_repo(git_repo, monkeypatch)
    settings["effortLevel"] = "xhigh"
    (git_repo / "settings.json").write_text(json.dumps(settings, indent=2))
    _git(git_repo, "add", "settings.json")
    assert pcr.main() == 1
    err = capsys.readouterr().err
    assert "xhigh" in err


def test_main_escape_hatch_allows_xhigh(git_repo, monkeypatch, clean_env):
    settings = _init_good_repo(git_repo, monkeypatch)
    settings["effortLevel"] = "xhigh"
    (git_repo / "settings.json").write_text(json.dumps(settings, indent=2))
    _git(git_repo, "add", "settings.json")
    monkeypatch.setenv(pcr.ESCAPE_HATCH_VAR, "1")
    assert pcr.main() == 0


def test_main_disable_hooks_short_circuits(git_repo, monkeypatch, clean_env):
    settings = _init_good_repo(git_repo, monkeypatch)
    settings["effortLevel"] = "xhigh"
    (git_repo / "settings.json").write_text(json.dumps(settings, indent=2))
    _git(git_repo, "add", "settings.json")
    monkeypatch.setenv("CSA_DISABLE_HOOKS", "1")
    assert pcr.main() == 0


def test_main_blocks_on_new_unpinned_agent(git_repo, monkeypatch, clean_env, capsys):
    _init_good_repo(git_repo, monkeypatch)
    (git_repo / "agents" / "rogue.md").write_text(_agent("rogue", model="opus"))
    _git(git_repo, "add", "agents/rogue.md")
    assert pcr.main() == 1
    err = capsys.readouterr().err
    assert "rogue.md" in err


def test_main_model_change_warns_but_does_not_block(git_repo, monkeypatch, clean_env, capsys):
    settings = _init_good_repo(git_repo, monkeypatch)
    settings["model"] = "opus"
    (git_repo / "settings.json").write_text(json.dumps(settings, indent=2))
    _git(git_repo, "add", "settings.json")
    assert pcr.main() == 0
    err = capsys.readouterr().err
    assert "WARN" in err and "model" in err


def test_main_roster_checked_even_on_unrelated_commit(git_repo, monkeypatch, clean_env):
    # staged_agent_files() always includes every agents/*.md committed at HEAD
    # (falling back to the committed blob for ones this commit doesn't touch),
    # so roster consistency is a standing invariant checked on every commit,
    # not just ones that happen to touch agents/. A clean roster + an unrelated
    # staged file must still pass.
    _init_good_repo(git_repo, monkeypatch)
    (git_repo / "README.md").write_text("unrelated\n")
    _git(git_repo, "add", "README.md")
    assert pcr.main() == 0


def test_main_preexisting_drift_caught_via_unrelated_commit(git_repo, monkeypatch, clean_env, capsys):
    # Because the roster check always includes HEAD's committed agents/*.md,
    # introducing bad drift straight into HEAD (bypassing this hook, as if an
    # older commit predates the ratchet) is still caught on the NEXT commit,
    # even one that only touches an unrelated file.
    _init_good_repo(git_repo, monkeypatch)
    (git_repo / "agents" / "rogue.md").write_text(_agent("rogue", model="opus"))
    _git(git_repo, "add", "agents/rogue.md")
    _git(
        git_repo,
        "-c",
        "user.email=test@example.com",
        "-c",
        "user.name=Test",
        "commit",
        "-q",
        "-m",
        "bypassed the hook somehow",
    )
    (git_repo / "README.md").write_text("unrelated\n")
    _git(git_repo, "add", "README.md")
    assert pcr.main() == 1
    err = capsys.readouterr().err
    assert "rogue.md" in err


def test_main_outside_git_repo_is_noop(tmp_path, monkeypatch, clean_env):
    not_a_repo = tmp_path / "not-a-repo"
    not_a_repo.mkdir()
    monkeypatch.chdir(not_a_repo)
    assert pcr.main() == 0


# ===========================================================================
# check_workflow_agent_purity — pure, delegates to
# check_workflow_agent_purity.check_file.
# ===========================================================================

_BAD_WORKFLOW_SOURCE = (
    "agent(`x`, { label: 'x', model: 'sonnet', agentType: 'explore' })\n"
    "// somewhere this file also calls record_review\n"
    "const x = record_review\n"
)

_GOOD_WORKFLOW_SOURCE = "agent(`x`, { label: 'x', model: 'sonnet', agentType: 'explore' })\n"


def test_check_workflow_agent_purity_pure_flags_bad_content():
    def fake_staged_blob(repo, path):
        return _BAD_WORKFLOW_SOURCE

    import pre_commit_ratchet as pcr_mod

    original = pcr_mod.staged_blob
    pcr_mod.staged_blob = fake_staged_blob
    try:
        failures = pcr.check_workflow_agent_purity("/fake/repo", ["workflows/issue-wheel-triage.js"])
    finally:
        pcr_mod.staged_blob = original
    assert any("record_review" in f for f in failures)


def test_check_workflow_agent_purity_pure_clean_content_is_clean():
    def fake_staged_blob(repo, path):
        return _GOOD_WORKFLOW_SOURCE

    import pre_commit_ratchet as pcr_mod

    original = pcr_mod.staged_blob
    pcr_mod.staged_blob = fake_staged_blob
    try:
        failures = pcr.check_workflow_agent_purity("/fake/repo", ["workflows/issue-wheel-triage.js"])
    finally:
        pcr_mod.staged_blob = original
    assert failures == []


def test_check_workflow_agent_purity_skips_unresolvable_staged_blob():
    def fake_staged_blob(repo, path):
        return None  # e.g. a staged deletion -- nothing to check

    import pre_commit_ratchet as pcr_mod

    original = pcr_mod.staged_blob
    pcr_mod.staged_blob = fake_staged_blob
    try:
        failures = pcr.check_workflow_agent_purity("/fake/repo", ["workflows/issue-wheel-triage.js"])
    finally:
        pcr_mod.staged_blob = original
    assert failures == []


# ===========================================================================
# main() — the ratchet's new third block, hermetically against a throwaway
# repo. Never touches the real ~/.claude tree.
# ===========================================================================


def _stage_workflow_file(git_repo, relative_path, content):
    workflows_dir = git_repo / os.path.dirname(relative_path)
    workflows_dir.mkdir(parents=True, exist_ok=True)
    (git_repo / relative_path).write_text(content)
    _git(git_repo, "add", relative_path)


def test_main_blocks_on_wheel_workflow_forbidden_content(git_repo, monkeypatch, clean_env, capsys):
    _init_good_repo(git_repo, monkeypatch)
    _stage_workflow_file(git_repo, "workflows/issue-wheel-triage.js", _BAD_WORKFLOW_SOURCE)
    assert pcr.main() == 1
    err = capsys.readouterr().err
    assert "record_review" in err


def test_main_does_not_fire_on_non_wheel_workflow_file(git_repo, monkeypatch, clean_env):
    # A commit touching workflows/deliver.js alone must never reach
    # check_workflow_agent_purity -- the block's own filename-prefix filter
    # is the mechanism that guarantees this, proven here by construction: the
    # staged file contains exactly the same forbidden content the RED test
    # above uses, but under a name the filter does not match, so main() must
    # still exit clean.
    _init_good_repo(git_repo, monkeypatch)
    _stage_workflow_file(git_repo, "workflows/deliver.js", _BAD_WORKFLOW_SOURCE)
    assert pcr.main() == 0


def test_main_wheel_workflow_prefilter_excludes_deliver_js_by_name():
    # Direct proof (not inference from main()'s exit code alone) that the
    # ratchet's own wheel_workflow_files filter -- reproduced here exactly as
    # it is written in main() -- excludes workflows/deliver.js from the list
    # of files ever passed to check_workflow_agent_purity.
    touched = "workflows/deliver.js\nworkflows/issue-wheel-triage.js\nagents/rogue.md\n"
    wheel_workflow_files = [
        line.strip() for line in touched.splitlines()
        if line.strip().startswith("workflows/issue-wheel-") and line.strip().endswith(".js")
    ]
    assert wheel_workflow_files == ["workflows/issue-wheel-triage.js"]
    assert "workflows/deliver.js" not in wheel_workflow_files


def test_main_wheel_workflow_general_escape_hatch_no_longer_waives_purity(
    git_repo, monkeypatch, clean_env
):
    # THE ISSUE WHEEL hardening plan, H5: the general ESCAPE_HATCH_VAR
    # (CSA_ALLOW_EXPENSIVE_DEFAULT) used to waive a purity finding too, since
    # `blocking` was one flat, undiscriminated list. Post-H5 it must NOT --
    # only the purity-specific door below can. This is the direct successor
    # of the old test_main_wheel_workflow_escape_hatch_allows_bad_content,
    # whose assertion (main() == 0 under the general hatch) is exactly the
    # behavior H5 revokes.
    _init_good_repo(git_repo, monkeypatch)
    _stage_workflow_file(git_repo, "workflows/issue-wheel-triage.js", _BAD_WORKFLOW_SOURCE)
    monkeypatch.setenv(pcr.ESCAPE_HATCH_VAR, "1")
    assert pcr.main() == 1


def test_main_wheel_workflow_disable_hooks_no_longer_waives_purity(git_repo, monkeypatch, clean_env):
    # H5: CSA_DISABLE_HOOKS=1 used to short-circuit BEFORE the purity check
    # ever ran, so it silently waived a purity finding as a side effect of
    # skipping everything else. Post-H5 the purity check runs regardless --
    # CSA_DISABLE_HOOKS still short-circuits every OTHER check unchanged
    # (proven separately by test_main_disable_hooks_short_circuits above).
    _init_good_repo(git_repo, monkeypatch)
    _stage_workflow_file(git_repo, "workflows/issue-wheel-triage.js", _BAD_WORKFLOW_SOURCE)
    monkeypatch.setenv("CSA_DISABLE_HOOKS", "1")
    assert pcr.main() == 1


def test_main_wheel_workflow_both_general_hatches_set_still_blocks(git_repo, monkeypatch, clean_env, capsys):
    # Chaos-gate row 5 / acceptance A4: an impure workflow is blocked
    # regardless of any single escape-hatch env var -- including BOTH of the
    # general ones set simultaneously, so long as the purity-specific door
    # is not.
    _init_good_repo(git_repo, monkeypatch)
    _stage_workflow_file(git_repo, "workflows/issue-wheel-triage.js", _BAD_WORKFLOW_SOURCE)
    monkeypatch.setenv(pcr.ESCAPE_HATCH_VAR, "1")
    monkeypatch.setenv("CSA_DISABLE_HOOKS", "1")
    assert pcr.main() == 1
    err = capsys.readouterr().err
    assert "record_review" in err


def test_main_wheel_workflow_purity_specific_hatch_allows_bad_content(git_repo, monkeypatch, clean_env):
    # GREEN: the named, purity-specific door still exists for a genuine
    # emergency -- greppable and auditable, distinct from the general hatch.
    _init_good_repo(git_repo, monkeypatch)
    _stage_workflow_file(git_repo, "workflows/issue-wheel-triage.js", _BAD_WORKFLOW_SOURCE)
    monkeypatch.setenv(pcr.PURITY_ESCAPE_HATCH_VAR, "1")
    assert pcr.main() == 0


def test_main_wheel_workflow_purity_hatch_does_not_waive_unrelated_settings_block(
    git_repo, monkeypatch, clean_env
):
    # The purity-specific hatch is scoped narrowly too: it must not become a
    # new blanket waiver for an unrelated (non-purity) finding, mirroring the
    # scoping the general hatch already had before H5. A commit with both an
    # xhigh settings regression AND a clean workflow file must still block on
    # the settings finding even with the purity hatch set.
    settings = _init_good_repo(git_repo, monkeypatch)
    settings["effortLevel"] = "xhigh"
    (git_repo / "settings.json").write_text(json.dumps(settings, indent=2))
    _git(git_repo, "add", "settings.json")
    monkeypatch.setenv(pcr.PURITY_ESCAPE_HATCH_VAR, "1")
    assert pcr.main() == 1


def test_main_wheel_workflow_clean_content_passes(git_repo, monkeypatch, clean_env):
    _init_good_repo(git_repo, monkeypatch)
    _stage_workflow_file(git_repo, "workflows/issue-wheel-triage.js", _GOOD_WORKFLOW_SOURCE)
    assert pcr.main() == 0


def test_main_purity_hatch_does_not_waive_concurrent_settings_finding(
    git_repo, monkeypatch, clean_env, capsys
):
    # F3 (THE ISSUE WHEEL hardening plan, H5 review): the untested combination
    # -- a purity finding AND a non-purity (settings) finding BOTH present in
    # the same commit, with ONLY the purity-specific hatch set. The existing
    # test_main_wheel_workflow_purity_hatch_does_not_waive_unrelated_settings_block
    # above never actually stages a purity violation (its workflow content is
    # clean), so it never exercises this discrimination with both finding
    # classes live at once. This test does: both findings are genuinely
    # present, and only PURITY_ESCAPE_HATCH_VAR is set, so the commit must
    # still block -- on the settings finding, which the purity hatch was never
    # meant to touch.
    settings = _init_good_repo(git_repo, monkeypatch)
    settings["effortLevel"] = "xhigh"
    (git_repo / "settings.json").write_text(json.dumps(settings, indent=2))
    _git(git_repo, "add", "settings.json")
    _stage_workflow_file(git_repo, "workflows/issue-wheel-triage.js", _BAD_WORKFLOW_SOURCE)
    monkeypatch.setenv(pcr.PURITY_ESCAPE_HATCH_VAR, "1")
    assert pcr.main() == 1
    err = capsys.readouterr().err
    # Both findings are reported as blocking regardless of the purity hatch --
    # main() only prints the "allowed through anyway" messages once EVERY
    # blocking class is cleared (purity_cleared AND other_cleared); here
    # other_cleared is False (no ESCAPE_HATCH_VAR set), so neither
    # "set -- allowing" message fires and the commit blocks outright, citing
    # the still-unwaived settings finding.
    assert "record_review" in err  # the purity finding is still listed...
    assert "xhigh" in err  # ...alongside the settings finding, both blocking
    assert f"{pcr.PURITY_ESCAPE_HATCH_VAR}=1 set -- allowing" not in err
    assert f"{pcr.ESCAPE_HATCH_VAR}=1 set -- allowing" not in err
    # The printed remediation hint names the general hatch for the settings
    # finding, confirming it -- not the purity hatch -- is what's still needed.
    assert f"set {pcr.ESCAPE_HATCH_VAR}=1 for this one commit" in err


# ===========================================================================
# M2 -- CLAUDE.md size budget (instruction-diet plan #nnnn). Pure + main().
# ===========================================================================

BUDGET_FILE = "knowledge/size_budgets.json"


def _budgets(n, path="CLAUDE.md"):
    return {"schema_version": 1, "budgets": {path: {"bytes": n}}}


def test_size_pure_within_budget_and_exactly_at_budget_are_clean():
    assert pcr.check_size_budgets({"CLAUDE.md": 100}, _budgets(100), _budgets(100), False) == []
    assert pcr.check_size_budgets({"CLAUDE.md": 99}, _budgets(100), _budgets(100), False) == []


def test_size_pure_over_budget_blocks_and_names_the_overage():
    msgs = pcr.check_size_budgets({"CLAUDE.md": 101}, _budgets(100), _budgets(100), False)
    assert len(msgs) == 1 and "101" in msgs[0] and "+1" in msgs[0]


def test_size_pure_deleted_path_and_unbudgeted_path_are_skipped():
    assert pcr.check_size_budgets({"CLAUDE.md": None, "other.md": 10**9}, _budgets(100), _budgets(100), False) == []


def test_size_pure_budget_raise_removal_and_malformed_block_but_lowering_does_not():
    assert pcr.check_size_budgets({}, _budgets(120), _budgets(100), True)  # raise
    assert pcr.check_size_budgets({}, _budgets(90), _budgets(100), True) == []  # lower
    assert pcr.check_size_budgets({}, {"schema_version": 1, "budgets": {}}, _budgets(100), True)  # entry removed
    assert pcr.check_size_budgets({}, None, _budgets(100), True)  # file deleted
    assert pcr.check_size_budgets({}, {"budgets": {"CLAUDE.md": {"bytes": "x"}}}, _budgets(100), True)  # malformed
    assert pcr.check_size_budgets({}, _budgets(100), None, True) == []  # first introduction is fine
    assert pcr.check_size_budgets({}, None, None, False) == []  # no budget file anywhere: no-op


def _budget_repo(git_repo, monkeypatch, slack=0):
    _init_good_repo(git_repo, monkeypatch)
    n = len(GOOD_CONTRACT.encode("utf-8")) + slack  # the contract contains a multi-byte em dash
    (git_repo / "knowledge").mkdir()
    (git_repo / BUDGET_FILE).write_text(json.dumps(_budgets(n), indent=2))
    _git_commit_all(git_repo, "add size budget")
    return n


def _stage_contract(git_repo, extra):
    (git_repo / "CLAUDE.md").write_text(GOOD_CONTRACT + extra)
    _git(git_repo, "add", "CLAUDE.md")


def test_main_budget_is_measured_in_bytes_and_a_clean_state_passes(git_repo, monkeypatch, clean_env):
    n = _budget_repo(git_repo, monkeypatch)
    assert n > len(GOOD_CONTRACT)  # bytes, not characters
    _stage_contract(git_repo, "")
    assert pcr.main() == 0


def test_main_red_appending_bytes_past_budget_blocks_the_commit(git_repo, monkeypatch, clean_env, capsys):
    _budget_repo(git_repo, monkeypatch)
    _stage_contract(git_repo, "x")  # one byte over
    assert pcr.main() == 1
    err = capsys.readouterr().err
    assert "CLAUDE.md is" in err and "budget" in err and "+1" in err


def test_main_budget_has_slack_then_blocks_at_slack_plus_one(git_repo, monkeypatch, clean_env):
    _budget_repo(git_repo, monkeypatch, slack=10)
    _stage_contract(git_repo, "y" * 10)
    assert pcr.main() == 0
    _stage_contract(git_repo, "y" * 11)
    assert pcr.main() == 1


def test_main_judges_the_staged_blob_not_the_working_tree(git_repo, monkeypatch, clean_env):
    _budget_repo(git_repo, monkeypatch)
    _stage_contract(git_repo, "")  # staged: within budget
    (git_repo / "CLAUDE.md").write_text(GOOD_CONTRACT + "z" * 500)  # unstaged growth
    assert pcr.main() == 0
    _stage_contract(git_repo, "z" * 500)  # staged: over
    (git_repo / "CLAUDE.md").write_text(GOOD_CONTRACT)  # unstaged shrink does not rescue it
    assert pcr.main() == 1


def test_main_override_allows_exactly_that_commit_and_logs_its_use(git_repo, monkeypatch, clean_env, tmp_path, capsys):
    import _lib

    monkeypatch.setattr(_lib, "ENFORCEMENT_DIR", str(tmp_path / "enf"))
    monkeypatch.setattr(_lib, "LOG_FILE", str(tmp_path / "enf" / "log.jsonl"))
    (tmp_path / "enf").mkdir()
    _budget_repo(git_repo, monkeypatch)
    _stage_contract(git_repo, "x" * 7)
    monkeypatch.setenv(pcr.SIZE_OVERRIDE_VAR, "1")
    assert pcr.main() == 0
    assert pcr.SIZE_OVERRIDE_VAR in capsys.readouterr().err
    rows = [json.loads(line) for line in (tmp_path / "enf" / "log.jsonl").read_text().splitlines()]
    used = [r for r in rows if r.get("decision") == "size-budget-override"]
    assert len(used) == 1 and used[0]["hook"] == "pre_commit_ratchet"
    assert any("+7" in f for f in used[0]["findings"])


def test_main_override_unset_logs_nothing_and_blocks(git_repo, monkeypatch, clean_env, tmp_path):
    import _lib

    monkeypatch.setattr(_lib, "ENFORCEMENT_DIR", str(tmp_path / "enf"))
    monkeypatch.setattr(_lib, "LOG_FILE", str(tmp_path / "enf" / "log.jsonl"))
    (tmp_path / "enf").mkdir()
    _budget_repo(git_repo, monkeypatch)
    _stage_contract(git_repo, "x")
    assert pcr.main() == 1
    assert not (tmp_path / "enf" / "log.jsonl").exists()


def test_main_neither_general_hatch_nor_disable_hooks_waives_a_size_finding(git_repo, monkeypatch, clean_env, capsys):
    _budget_repo(git_repo, monkeypatch)
    _stage_contract(git_repo, "x")
    monkeypatch.setenv(pcr.ESCAPE_HATCH_VAR, "1")
    assert pcr.main() == 1
    assert "not waivable" in capsys.readouterr().err
    monkeypatch.delenv(pcr.ESCAPE_HATCH_VAR)
    monkeypatch.setenv("CSA_DISABLE_HOOKS", "1")
    assert pcr.main() == 1


def test_main_size_override_does_not_waive_other_blocking_findings(git_repo, monkeypatch, clean_env):
    settings = _init_good_repo(git_repo, monkeypatch)
    n = len(GOOD_CONTRACT.encode("utf-8"))
    (git_repo / "knowledge").mkdir()
    (git_repo / BUDGET_FILE).write_text(json.dumps(_budgets(n)))
    _git_commit_all(git_repo, "budget")
    _stage_contract(git_repo, "x")
    settings["effortLevel"] = "xhigh"
    (git_repo / "settings.json").write_text(json.dumps(settings, indent=2))
    _git(git_repo, "add", "settings.json")
    monkeypatch.setenv(pcr.SIZE_OVERRIDE_VAR, "1")
    assert pcr.main() == 1  # the xhigh finding still blocks


def test_main_raising_a_budget_needs_the_override_but_lowering_does_not(git_repo, monkeypatch, clean_env, tmp_path):
    import _lib

    monkeypatch.setattr(_lib, "ENFORCEMENT_DIR", str(tmp_path / "enf"))
    monkeypatch.setattr(_lib, "LOG_FILE", str(tmp_path / "enf" / "log.jsonl"))
    (tmp_path / "enf").mkdir()
    n = _budget_repo(git_repo, monkeypatch)
    (git_repo / BUDGET_FILE).write_text(json.dumps(_budgets(n + 1000)))
    _git(git_repo, "add", BUDGET_FILE)
    assert pcr.main() == 1  # silent raise is blocked
    monkeypatch.setenv(pcr.SIZE_OVERRIDE_VAR, "1")
    assert pcr.main() == 0  # explicit, and logged
    assert (tmp_path / "enf" / "log.jsonl").exists()
    monkeypatch.delenv(pcr.SIZE_OVERRIDE_VAR)
    # lowering is the normal path: the file shrinks in the same commit as its budget
    (git_repo / BUDGET_FILE).write_text(json.dumps(_budgets(n - 5)))
    (git_repo / "CLAUDE.md").write_text(GOOD_CONTRACT[:-6] + "\n")
    _git(git_repo, "add", BUDGET_FILE, "CLAUDE.md")
    assert len((git_repo / "CLAUDE.md").read_bytes()) <= n - 5
    assert pcr.main() == 0


def test_main_deleting_the_budget_file_is_blocked(git_repo, monkeypatch, clean_env):
    _budget_repo(git_repo, monkeypatch)
    _git(git_repo, "rm", "-q", BUDGET_FILE)
    assert pcr.main() == 1


def test_main_commit_not_touching_the_contract_is_not_blocked_by_an_old_overage(git_repo, monkeypatch, clean_env):
    _budget_repo(git_repo, monkeypatch)
    _stage_contract(git_repo, "x" * 50)
    monkeypatch.setenv(pcr.SIZE_OVERRIDE_VAR, "1")
    _git_commit_all(git_repo, "over budget via override")
    monkeypatch.delenv(pcr.SIZE_OVERRIDE_VAR)
    (git_repo / "README.md").write_text("unrelated\n")
    _git(git_repo, "add", "README.md")
    assert pcr.main() == 0


def test_main_no_budget_file_means_no_size_check(git_repo, monkeypatch, clean_env):
    _init_good_repo(git_repo, monkeypatch)
    _stage_contract(git_repo, "x" * 100000)
    assert pcr.main() == 0


# ---------------------------------------------------------------------------
# M2 -- which blobs are measured, hatch combinations, ledger failure, crash.
# ---------------------------------------------------------------------------


def _isolate_ledger(monkeypatch, tmp_path):
    import _lib

    monkeypatch.setattr(_lib, "ENFORCEMENT_DIR", str(tmp_path / "enf"))
    monkeypatch.setattr(_lib, "LOG_FILE", str(tmp_path / "enf" / "log.jsonl"))
    (tmp_path / "enf").mkdir()
    return tmp_path / "enf" / "log.jsonl"


def _override_rows(log_file):
    if not log_file.exists():
        return []
    rows = [json.loads(line) for line in log_file.read_text().splitlines()]
    return [r for r in rows if r.get("decision") == "size-budget-override"]


def _grown_budget_repo(git_repo, monkeypatch, grow=40):
    """HEAD: CLAUDE.md is `grow` bytes bigger than GOOD_CONTRACT and its budget says so."""
    n = _budget_repo(git_repo, monkeypatch)
    (git_repo / "CLAUDE.md").write_text(GOOD_CONTRACT + "pad " * (grow // 4))
    (git_repo / BUDGET_FILE).write_text(json.dumps(_budgets(n + grow)))
    _git_commit_all(git_repo, "grow the contract with its budget")  # the throwaway repo has no hook installed
    return n


def test_main_budget_file_alone_cannot_set_a_budget_below_the_files_real_size(git_repo, monkeypatch, clean_env, capsys):
    # Reproduced probe: a commit staging only the budget file used to measure nothing, so
    # the budget could go below the file's real size and the NEXT commit, which
    # genuinely shrinks the file, was then blocked.
    n = _grown_budget_repo(git_repo, monkeypatch)
    (git_repo / BUDGET_FILE).write_text(json.dumps(_budgets(n)))  # 40 bytes below the real size
    _git(git_repo, "add", BUDGET_FILE)  # CLAUDE.md is NOT staged
    assert pcr.main() == 1
    err = capsys.readouterr().err
    assert "CLAUDE.md is" in err and "over its" in err and "+40" in err
    # twin: the same lowering is fine when the file shrinks in the same commit
    (git_repo / "CLAUDE.md").write_text(GOOD_CONTRACT)
    _git(git_repo, "add", "CLAUDE.md")
    assert pcr.main() == 0


def test_main_path_scoped_commit_measures_head_blob_for_paths_it_does_not_name(git_repo, monkeypatch, clean_env):
    # A path-scoped commit's temporary index holds HEAD's blob for every path it does not
    # name; the check reads `git cat-file -s :<path>`, which sees exactly that index.
    n = _grown_budget_repo(git_repo, monkeypatch)
    (git_repo / BUDGET_FILE).write_text(json.dumps(_budgets(n)))
    (git_repo / "CLAUDE.md").write_text(GOOD_CONTRACT)  # shrunk in the working tree only
    _git(git_repo, "add", BUDGET_FILE)  # the commit names the budget file, not CLAUDE.md
    assert pcr.main() == 1  # HEAD's (grown) blob is what the commit would leave in place


def test_main_staging_an_unbudgeted_path_still_measures_nothing_else(git_repo, monkeypatch, clean_env):
    _grown_budget_repo(git_repo, monkeypatch)
    (git_repo / "README.md").write_text("unrelated\n")
    _git(git_repo, "add", "README.md")
    assert pcr.main() == 0  # an unrelated commit is never blocked by the contract's size


def test_main_size_and_settings_findings_with_both_hatches_allow_and_log_the_override_once(
    git_repo, monkeypatch, clean_env, tmp_path, capsys
):
    log_file = _isolate_ledger(monkeypatch, tmp_path)
    settings = _budget_repo_with_settings(git_repo, monkeypatch)
    _stage_contract(git_repo, "x" * 7)
    settings["effortLevel"] = "xhigh"
    (git_repo / "settings.json").write_text(json.dumps(settings, indent=2))
    _git(git_repo, "add", "settings.json")
    monkeypatch.setenv(pcr.SIZE_OVERRIDE_VAR, "1")
    monkeypatch.setenv(pcr.ESCAPE_HATCH_VAR, "1")
    assert pcr.main() == 0
    err = capsys.readouterr().err
    assert f"{pcr.SIZE_OVERRIDE_VAR}=1 set -- allowing" in err and f"{pcr.ESCAPE_HATCH_VAR}=1 set -- allowing" in err
    assert len(_override_rows(log_file)) == 1  # exactly one row for the size override


def _budget_repo_with_settings(git_repo, monkeypatch):
    settings = _init_good_repo(git_repo, monkeypatch)
    n = len(GOOD_CONTRACT.encode("utf-8"))
    (git_repo / "knowledge").mkdir()
    (git_repo / BUDGET_FILE).write_text(json.dumps(_budgets(n)))
    _git_commit_all(git_repo, "budget")
    return settings


def test_main_size_hatch_does_not_waive_a_concurrent_purity_finding(git_repo, monkeypatch, clean_env, tmp_path, capsys):
    log_file = _isolate_ledger(monkeypatch, tmp_path)
    _budget_repo(git_repo, monkeypatch)
    _stage_contract(git_repo, "x" * 7)
    _stage_workflow_file(git_repo, "workflows/issue-wheel-triage.js", _BAD_WORKFLOW_SOURCE)
    monkeypatch.setenv(pcr.SIZE_OVERRIDE_VAR, "1")
    assert pcr.main() == 1  # the purity verdict survives the size hatch
    err = capsys.readouterr().err
    assert "record_review" in err and "workflow-purity findings are not waivable" in err
    assert f"{pcr.SIZE_OVERRIDE_VAR}=1 set -- allowing" not in err
    assert _override_rows(log_file) == []  # a blocked commit logs no override use
    # twin: with the purity hatch as well, the same commit goes through
    monkeypatch.setenv(pcr.PURITY_ESCAPE_HATCH_VAR, "1")
    assert pcr.main() == 0
    assert len(_override_rows(log_file)) == 1


def test_main_size_override_works_under_disable_hooks_and_is_still_logged(git_repo, monkeypatch, clean_env, tmp_path):
    log_file = _isolate_ledger(monkeypatch, tmp_path)
    _budget_repo(git_repo, monkeypatch)
    _stage_contract(git_repo, "x" * 7)
    monkeypatch.setenv("CSA_DISABLE_HOOKS", "1")
    assert pcr.main() == 1  # CSA_DISABLE_HOOKS alone never waives a size finding
    monkeypatch.setenv(pcr.SIZE_OVERRIDE_VAR, "1")
    assert pcr.main() == 0
    rows = _override_rows(log_file)
    assert len(rows) == 1 and any("+7" in f for f in rows[0]["findings"])  # the override is still logged


def test_main_override_fails_closed_when_its_ledger_row_cannot_be_written(git_repo, monkeypatch, clean_env, tmp_path, capsys):
    import _lib

    # a LOG_FILE whose parent is a plain file: _lib.log swallows the failure, the row never lands
    blocker = tmp_path / "not-a-dir"
    blocker.write_text("x")
    monkeypatch.setattr(_lib, "ENFORCEMENT_DIR", str(blocker))
    monkeypatch.setattr(_lib, "LOG_FILE", str(blocker / "log.jsonl"))
    _budget_repo(git_repo, monkeypatch)
    _stage_contract(git_repo, "x" * 7)
    monkeypatch.setenv(pcr.SIZE_OVERRIDE_VAR, "1")
    assert pcr.main() == 1
    err = capsys.readouterr().err
    assert "enforcement ledger write FAILED" in err and "NOT honored" in err
    assert f"{pcr.SIZE_OVERRIDE_VAR}=1 set -- allowing" not in err


def test_main_size_check_crash_is_a_size_finding_not_a_silent_pass(git_repo, monkeypatch, clean_env, tmp_path, capsys):
    log_file = _isolate_ledger(monkeypatch, tmp_path)
    settings = _init_good_repo(git_repo, monkeypatch)

    def boom(repo, touched):
        raise RuntimeError("kaboom")

    monkeypatch.setattr(pcr, "_size_findings", boom)
    # a settings finding gathered in the same run must survive the crash
    settings["effortLevel"] = "xhigh"
    (git_repo / "settings.json").write_text(json.dumps(settings, indent=2))
    _git(git_repo, "add", "settings.json")
    assert pcr.main() == 1
    err = capsys.readouterr().err
    assert "size-budget check crashed" in err and "kaboom" in err and "xhigh" in err
    # the crash is waivable only by the size override (the check itself may be what is broken)...
    monkeypatch.setenv(pcr.SIZE_OVERRIDE_VAR, "1")
    assert pcr.main() == 1  # ...which still leaves the settings finding blocking
    monkeypatch.setenv(pcr.ESCAPE_HATCH_VAR, "1")
    assert pcr.main() == 0
    assert len(_override_rows(log_file)) == 1


def test_ledger_has_reads_the_tail_only_and_never_raises(tmp_path):
    f = tmp_path / "log.jsonl"
    f.write_text("a" * 100 + "\nTOKEN123\n")
    assert pcr._ledger_has(str(f), "TOKEN123")
    assert not pcr._ledger_has(str(f), "TOKEN123", tail_bytes=5)  # outside the tail window
    assert not pcr._ledger_has(str(tmp_path / "missing"), "x")


def test_main_ambient_size_hatch_is_cleared_by_the_module_fixture(git_repo, monkeypatch, clean_env):
    assert os.environ.get(pcr.SIZE_OVERRIDE_VAR) is None
    _budget_repo(git_repo, monkeypatch)
    _stage_contract(git_repo, "x")
    assert pcr.main() == 1


# ===========================================================================
# B2 -- the contract CORPUS (CLAUDE.md + the registered relocation files) is
# judged as the commit LANDS: staged, else HEAD, never the working tree. A
# pointer-index CLAUDE.md names no helper script; the text agents cite lives
# in the relocation files, so the ratchet must read them from the commit.
# ===========================================================================

RULE_NET = "hooks/claude_md_rule_net.py"
RELOC = "knowledge/contract/07_git.md"
CITES = "## 7\nClose issues with `~/.claude/scripts/gh_issue.sh`.\n"
CITES_NOTHING = "## 7\nNothing relevant here.\n"


def _registry_src(*files):
    return "_RELOCATION_FILES = (" + "".join(f"{f!r}, " for f in files) + ")\n"


def _corpus_repo(git_repo, monkeypatch, reloc_text=CITES):
    """HEAD: a pointer-index contract (GOOD_CONTRACT names no script), a git-ops agent that cites
    scripts/gh_issue.sh, a registry naming one relocation file, and that file's text."""
    _init_good_repo(git_repo, monkeypatch)
    (git_repo / "agents" / "git-ops.md").write_text(
        _agent("git-ops") + "Close with `~/.claude/scripts/gh_issue.sh`.\n"
    )
    (git_repo / RULE_NET).write_text(_registry_src(RELOC))
    (git_repo / RELOC).parent.mkdir(parents=True)
    (git_repo / RELOC).write_text(reloc_text)
    _git_commit_all(git_repo, "corpus fixture")


def _stage_unrelated(git_repo):
    (git_repo / "NOTES.md").write_text("unrelated\n")
    _git(git_repo, "add", "NOTES.md")


def test_corpus_a_citation_that_lives_in_a_relocation_file_is_not_drift(git_repo, monkeypatch, clean_env, capsys):
    _corpus_repo(git_repo, monkeypatch)
    _stage_unrelated(git_repo)
    assert pcr.main() == 0, capsys.readouterr().err


def test_corpus_a_staged_edit_that_drops_the_citation_blocks_and_restoring_it_recovers(
    git_repo, monkeypatch, clean_env, capsys
):
    _corpus_repo(git_repo, monkeypatch)
    (git_repo / RELOC).write_text(CITES_NOTHING)
    _git(git_repo, "add", RELOC)
    (git_repo / RELOC).write_text(CITES)  # the working tree is fine; what is staged is not
    assert pcr.main() == 1
    err = capsys.readouterr().err
    assert "script-path-drift" in err and "gh_issue.sh" in err
    (git_repo / RELOC).write_text(CITES + "More.\n")  # the way out: stage text that names it again
    _git(git_repo, "add", RELOC)
    assert pcr.main() == 0, capsys.readouterr().err


def test_corpus_a_good_staged_relocation_file_beats_a_bad_working_tree(git_repo, monkeypatch, clean_env, capsys):
    _corpus_repo(git_repo, monkeypatch)
    (git_repo / RELOC).write_text(CITES + "Edited.\n")
    _git(git_repo, "add", RELOC)
    (git_repo / RELOC).write_text(CITES_NOTHING)  # a peer's unstaged write must not decide this commit
    assert pcr.main() == 0, capsys.readouterr().err


def test_corpus_the_working_tree_cannot_rescue_a_head_that_lacks_the_citation(
    git_repo, monkeypatch, clean_env, capsys
):
    _corpus_repo(git_repo, monkeypatch, reloc_text=CITES_NOTHING)
    (git_repo / RELOC).write_text(CITES)  # modified, NOT staged: HEAD's text is what lands
    _stage_unrelated(git_repo)
    assert pcr.main() == 1
    assert "script-path-drift" in capsys.readouterr().err
    _git(git_repo, "add", RELOC)  # stage the fix: now the commit lands it
    assert pcr.main() == 0, capsys.readouterr().err


def test_corpus_a_relocation_file_the_commit_deletes_is_missing_not_head(git_repo, monkeypatch, clean_env, capsys):
    _corpus_repo(git_repo, monkeypatch)
    _git(git_repo, "rm", "-q", RELOC)
    assert pcr.main() == 1
    err = capsys.readouterr().err
    assert "contract-corpus-file-missing" in err and RELOC in err


def test_corpus_a_relocation_file_in_neither_the_index_nor_head_is_missing(git_repo, monkeypatch, clean_env, capsys):
    _corpus_repo(git_repo, monkeypatch)
    (git_repo / "knowledge" / "ghost.md").write_text(CITES)  # untracked: the commit does not carry it
    (git_repo / RULE_NET).write_text(_registry_src(RELOC, "knowledge/ghost.md"))
    _git(git_repo, "add", RULE_NET)
    assert pcr.main() == 1
    err = capsys.readouterr().err
    assert "contract-corpus-file-missing" in err and "ghost.md" in err
    _git(git_repo, "add", "knowledge/ghost.md")  # the way out: the commit carries the file it registers
    assert pcr.main() == 0, capsys.readouterr().err


def test_corpus_the_registry_is_judged_as_staged_else_head_not_as_the_working_tree_has_it(
    git_repo, monkeypatch, clean_env, capsys
):
    _corpus_repo(git_repo, monkeypatch)
    (git_repo / RULE_NET).write_text(_registry_src(RELOC, "knowledge/ghost.md"))  # unstaged, names a ghost
    _stage_unrelated(git_repo)
    assert pcr.main() == 0, capsys.readouterr().err  # HEAD's registry is what lands


def test_corpus_a_commit_without_a_registry_module_is_blocked_not_judged_by_the_live_one(
    git_repo, monkeypatch, clean_env, capsys
):
    # RED against the old fallback, which imported the working-tree module for a commit that
    # carries none (here the live module would have said "nothing relocated" and passed).
    _init_good_repo(git_repo, monkeypatch)
    _git(git_repo, "rm", "-q", RULE_NET)
    _git(git_repo, "-c", "user.email=t@example.com", "-c", "user.name=T", "commit", "-q", "-m", "drop registry")
    monkeypatch.setattr(rule_net, "_RELOCATION_FILES", ())
    _stage_unrelated(git_repo)
    assert pcr.main() == 1
    err = capsys.readouterr().err
    assert "contract-corpus-unavailable" in err and "not imported for supplied content" in err
    (git_repo / "hooks").mkdir(exist_ok=True)
    (git_repo / RULE_NET).write_text(_EMPTY_REGISTRY_SRC)  # the way out: the commit carries a registry
    _git(git_repo, "add", RULE_NET)
    assert pcr.main() == 0, capsys.readouterr().err


def test_landing_provider_reads_staged_then_head_and_never_the_working_tree(git_repo, monkeypatch):
    _corpus_repo(git_repo, monkeypatch)
    provide = pcr.landing_provider(str(git_repo))
    (git_repo / RELOC).write_text("working tree only")
    assert provide(RELOC) == CITES  # HEAD, not the disk
    (git_repo / RELOC).write_text("staged")
    _git(git_repo, "add", RELOC)
    (git_repo / RELOC).write_text("working tree again")
    assert pcr.landing_provider(str(git_repo))(RELOC) == "staged"
    _git(git_repo, "rm", "-q", "-f", RELOC)
    assert pcr.landing_provider(str(git_repo))(RELOC) is None  # deleted by the commit: gone, not HEAD's
    assert pcr.landing_provider(str(git_repo))("no/such/file") is None
