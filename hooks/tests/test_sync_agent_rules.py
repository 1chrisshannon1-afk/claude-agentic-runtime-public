"""Hermetic tests for hooks/sync_agent_rules.py.

The PORT-FROM source is the operating contract itself (~/.claude/CLAUDE.md): the
contract IS the spec, so its invariants are the test vectors. We reproduce each
contract/agent consistency invariant as a case (a CONSISTENT fixture pair yields
no problems; each way an agent can DRIFT from the contract yields exactly the
right problem code), then expand to the frontmatter parser, the IO loader, and
the full main() decision matrix (clean / would-block / block / disabled / error).

Every test runs against the `sandbox` fixture ($HOME + _lib path constants
pointed into a tmp dir) so the real ~/.claude, its agents, and its enforcement
log are never touched. No network, no real git.
"""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys

import _lib
import claude_md_rule_net as rule_net
import pre_commit_ratchet as pcr
import pytest
import review_risk_tier as rrt
import sync_agent_rules as sar

# ===========================================================================
# Realistic fixtures mirroring the live runtime — the CONSISTENT baseline.
# ===========================================================================

# check_consistency() with no third argument reads the LIVE runtime tree (the pin, the
# server version, every registered repo's .mcp.json), so a test that is not about those
# inputs must not depend on them: this is "nothing known, nothing to check", passed
# explicitly by every such test. Tests of the toolset pin build their own context.
_ISOLATED = sar.ToolsetContext(None, None, ())

# The contract corpus (CLAUDE.md + claude_md_rule_net._RELOCATION_FILES, B2) is read from the live
# tree by default, and the live registry names a couple of dozen files. A test that is not about
# the corpus must not depend on them: this fixture makes every default read return an empty (but
# present) file, with an EMPTY registry as the registry module's text (a supplied provider that
# cannot supply the registry fails closed, so "no registry" must be stated, not left blank), and
# empties the module's own list for the one default path that still imports it. Only a test that
# restores `_REAL_FILE_PROVIDER` and a registry of its own reaches real files.
_REAL_FILE_PROVIDER = sar.file_content_provider
_REAL_CLIENT_CONFIG_PATH = sar.client_config_path
_EMPTY_REGISTRY_SRC = "_RELOCATION_FILES = ()\n"


def _hermetic_provider(root):
    return lambda rel: _EMPTY_REGISTRY_SRC if rel == sar.RULE_NET_REL else ""


@pytest.fixture(autouse=True)
def _hermetic_contract_corpus(monkeypatch, tmp_path_factory):
    monkeypatch.setattr(sar, "file_content_provider", _hermetic_provider)
    monkeypatch.setattr(rule_net, "_RELOCATION_FILES", ())
    # A check_consistency() call that passes no toolset reads it from the runtime root (the pin,
    # the version constant, the repo registry, every registered repo's .mcp.json) and the client
    # config from ~/.claude.json: no test may depend on this machine's. Point the default root at
    # an empty directory and the client config at nothing; the tests of those inputs build their
    # own context or sandbox, and the one live test restores the real thing explicitly.
    monkeypatch.setattr(sar, "_RUNTIME_ROOT", str(tmp_path_factory.mktemp("empty_runtime_root")))
    monkeypatch.setattr(sar, "client_config_path", lambda: "/nonexistent/.claude.json")


# A minimal but faithful contract: names the two Opus review agents in backticks,
# declares the CSA_* switch names, and references the scripts/*.sh helpers — the
# exact facts the validator cross-checks the agents against.
GOOD_CONTRACT = """\
# Dev Runtime — Agent Operating Contract

Use the defined agents in `~/.claude/agents/` as written.

## 7. Git discipline
`~/.claude/scripts/git_guard.sh` is the enforcer. `CSA_ENFORCE=1` turns real
blocking on; `CSA_DISABLE_HOOKS=1` is the master kill-switch.

## 8. Issues
Use `~/.claude/scripts/gh_issue.sh` with create / transition / resolve.

## 9. Concurrency
Consult `~/.claude/scripts/agent_budget.sh` before a large fan-out.

## 10. Review cadence
An Opus `plan-reviewer` reviews the plan. An Opus `code-reviewer` reviews the
diff. `CSA_SKIP_REVIEW=1` lets one turn end without a re-fire.
"""


def _agent(name, model="sonnet", anchor=True, body="Standard body.", extra_frontmatter=""):
    """Build a well-formed agent-def markdown string."""
    fm = f"---\nname: {name}\ndescription: does {name} things.\nmodel: {model}\n"
    if extra_frontmatter:
        fm += extra_frontmatter.rstrip("\n") + "\n"
    fm += "---\n"
    anchor_line = "You operate under `~/.claude/CLAUDE.md`.\n" if anchor else "No anchor here.\n"
    return fm + "\n" + anchor_line + body + "\n"


def good_agents():
    """A consistent roster: both Opus review agents present + anchored, plus a
    couple of sonnet workers. Mirrors the real agents/ layout.

    plan-reviewer was pinned "fable" from 2026-09-20 (card [87]) until the
    operator directive of 2026-09-24 ("change all models pinned to fable to
    be pinned to opus (5.5)") retired every standing fable pin, including
    this one. FABLE_AGENTS is now empty, so "opus" is the correct, clean pin
    for plan-reviewer -- exactly like every other OPUS_AGENTS member.
    """
    return [
        ("plan-reviewer.md", _agent("plan-reviewer", model="opus")),
        ("code-reviewer.md", _agent("code-reviewer", model="opus")),
        ("implement.md", _agent("implement", model="sonnet")),
        ("git-ops.md", _agent("git-ops", model="sonnet")),
    ]


# ===========================================================================
# THE SPEC VECTOR: a consistent contract + roster has ZERO problems.
# ===========================================================================


def test_consistent_contract_and_agents_no_problems():
    assert sar.check_consistency(GOOD_CONTRACT, good_agents(), _ISOLATED) == []


def test_empty_agents_only_flags_missing_review_agents():
    # With no agent files at all, the only problems are the two required review
    # agents the contract hard-depends on being absent.
    problems = sar.check_consistency(GOOD_CONTRACT, [], _ISOLATED)
    kinds = sorted(p.kind for p in problems)
    assert kinds == ["referenced-agent-missing", "referenced-agent-missing"]
    details = " ".join(p.detail for p in problems)
    assert "plan-reviewer" in details and "code-reviewer" in details


# ===========================================================================
# CHECK 1 — referenced-agent-missing.
# ===========================================================================


def test_missing_referenced_review_agent_flagged():
    # Drop code-reviewer.md; the contract still references `code-reviewer`.
    agents = [a for a in good_agents() if a[0] != "code-reviewer.md"]
    problems = sar.check_consistency(GOOD_CONTRACT, agents, _ISOLATED)
    missing = [p for p in problems if p.kind == "referenced-agent-missing"]
    assert len(missing) == 1
    assert "code-reviewer" in missing[0].detail


def test_backticked_nonagent_token_not_flagged_as_missing():
    # The contract backticks non-agent hyphenated tokens (e.g. `stash-pop`,
    # `read-only`); those must NOT be reported as missing agents.
    contract = GOOD_CONTRACT + "\nNever `stash-pop`; stay `read-only`.\n"
    problems = sar.check_consistency(contract, good_agents(), _ISOLATED)
    assert [p for p in problems if p.kind == "referenced-agent-missing"] == []


def test_non_review_referenced_agent_missing_is_not_hard_error():
    # A backticked role that isn't one of the hard-required review agents and has
    # no file is tolerated (only plan/code-reviewer are must-exist).
    contract = GOOD_CONTRACT + "\nThe `browser-ops` agent drives slots.\n"
    problems = sar.check_consistency(contract, good_agents(), _ISOLATED)  # no browser-ops.md
    assert [p for p in problems if p.kind == "referenced-agent-missing"] == []


# ===========================================================================
# CHECK 2 — malformed-frontmatter.
# ===========================================================================


def test_agent_without_frontmatter_flagged():
    agents = good_agents() + [("stray.md", "No frontmatter, just prose.\n")]
    problems = sar.check_consistency(GOOD_CONTRACT, agents, _ISOLATED)
    bad = [p for p in problems if p.kind == "malformed-frontmatter"]
    assert len(bad) == 1
    assert "stray.md" in bad[0].detail


def test_agent_unclosed_frontmatter_flagged():
    # Opening --- but never closing it -> not a valid frontmatter block.
    text = "---\nname: broken\nmodel: sonnet\nYou operate under `~/.claude/CLAUDE.md`.\n"
    agents = good_agents() + [("broken.md", text)]
    problems = sar.check_consistency(GOOD_CONTRACT, agents, _ISOLATED)
    assert any(p.kind == "malformed-frontmatter" and "broken.md" in p.detail for p in problems)


def test_agent_empty_name_value_flagged():
    text = _agent("").replace("name: \n", "name:\n")
    agents = good_agents() + [("empty.md", text)]
    problems = sar.check_consistency(GOOD_CONTRACT, agents, _ISOLATED)
    assert any(p.kind == "malformed-frontmatter" and "empty.md" in p.detail for p in problems)


# ===========================================================================
# CHECK 3 — name-mismatch (frontmatter name != filename stem).
# ===========================================================================


def test_name_mismatch_flagged():
    # File named worker.md but frontmatter says name: something-else.
    agents = good_agents() + [("worker.md", _agent("something-else", model="sonnet"))]
    problems = sar.check_consistency(GOOD_CONTRACT, agents, _ISOLATED)
    mm = [p for p in problems if p.kind == "name-mismatch"]
    assert len(mm) == 1
    assert "worker.md" in mm[0].detail and "something-else" in mm[0].detail


def test_matching_name_not_flagged():
    agents = good_agents() + [("worker.md", _agent("worker", model="sonnet"))]
    problems = sar.check_consistency(GOOD_CONTRACT, agents, _ISOLATED)
    assert [p for p in problems if p.kind == "name-mismatch"] == []


# ===========================================================================
# CHECK 4 — missing-contract-anchor.
# ===========================================================================


def test_agent_missing_contract_anchor_flagged():
    agents = good_agents() + [("loose.md", _agent("loose", model="sonnet", anchor=False))]
    problems = sar.check_consistency(GOOD_CONTRACT, agents, _ISOLATED)
    anchor = [p for p in problems if p.kind == "missing-contract-anchor"]
    assert len(anchor) == 1
    assert "loose.md" in anchor[0].detail


def test_all_good_agents_have_anchor():
    problems = sar.check_consistency(GOOD_CONTRACT, good_agents(), _ISOLATED)
    assert [p for p in problems if p.kind == "missing-contract-anchor"] == []


# ===========================================================================
# CHECK 5 — model-drift (contract-declared Opus agents must be `opus`).
# ===========================================================================


def test_review_agent_wrong_model_is_drift():
    # plan-reviewer downgraded to sonnet contradicts the contract's §10 "Opus".
    agents = [
        ("plan-reviewer.md", _agent("plan-reviewer", model="sonnet")),
        ("code-reviewer.md", _agent("code-reviewer", model="opus")),
    ]
    problems = sar.check_consistency(GOOD_CONTRACT, agents, _ISOLATED)
    drift = [p for p in problems if p.kind == "model-drift"]
    assert len(drift) == 1
    assert "plan-reviewer" in drift[0].detail and "sonnet" in drift[0].detail


def test_review_agent_unset_model_is_drift():
    text = (
        "---\nname: code-reviewer\ndescription: x\n---\nYou operate under `~/.claude/CLAUDE.md`.\n"
    )
    agents = [
        # "opus" -- FABLE_AGENTS is empty (standing fable pins retired,
        # operator directive 2026-09-24), so plan-reviewer's correct pin is
        # "opus" like every other OPUS_AGENTS member; this agent is here
        # only as a correctly-pinned filler, not the subject of this test.
        ("plan-reviewer.md", _agent("plan-reviewer", model="opus")),
        ("code-reviewer.md", text),
    ]
    problems = sar.check_consistency(GOOD_CONTRACT, agents, _ISOLATED)
    drift = [p for p in problems if p.kind == "model-drift"]
    assert len(drift) == 1
    assert "<unset>" in drift[0].detail


def test_non_review_agent_sonnet_is_not_drift():
    # A worker agent on sonnet is correct — model-drift only applies to the
    # contract-declared Opus roster.
    problems = sar.check_consistency(GOOD_CONTRACT, good_agents(), _ISOLATED)
    assert [p for p in problems if p.kind == "model-drift"] == []


# ===========================================================================
# CHECK 8 — worker-model-drift (non-review agent: no pin, or pinned opus).
# ===========================================================================


def test_worker_agent_missing_model_is_drift():
    text = "---\nname: nomodel\ndescription: x\n---\nYou operate under `~/.claude/CLAUDE.md`.\n"
    agents = good_agents() + [("nomodel.md", text)]
    problems = sar.check_consistency(GOOD_CONTRACT, agents, _ISOLATED)
    drift = [p for p in problems if p.kind == "worker-model-drift"]
    assert len(drift) == 1
    assert "nomodel.md" in drift[0].detail and "no model pin" in drift[0].detail


def test_worker_agent_opus_pin_is_drift():
    agents = good_agents() + [("rogue-opus.md", _agent("rogue-opus", model="opus"))]
    problems = sar.check_consistency(GOOD_CONTRACT, agents, _ISOLATED)
    drift = [p for p in problems if p.kind == "worker-model-drift"]
    assert len(drift) == 1
    assert "rogue-opus.md" in drift[0].detail
    assert "plan-reviewer" in drift[0].detail and "code-reviewer" in drift[0].detail


def test_worker_agent_fable_pin_is_drift():
    # A worker pinned "fable" (2x Opus 5 pricing) is exactly as much a
    # departure from the "opus reserved for the two review boundaries"
    # invariant as a bare "opus" pin -- fable is opus-tier-and-above, never
    # a way to dodge the worker-model-drift check. Before this check widened
    # to `elif model in ("opus", "fable")`, a worker mutated to `model:
    # fable` produced ZERO sync problems (trust-architect finding, 2026-09-19
    # fix round H2).
    agents = good_agents() + [("rogue-fable.md", _agent("rogue-fable", model="fable"))]
    problems = sar.check_consistency(GOOD_CONTRACT, agents, _ISOLATED)
    drift = [p for p in problems if p.kind == "worker-model-drift"]
    assert len(drift) == 1
    assert "rogue-fable.md" in drift[0].detail
    assert "plan-reviewer" in drift[0].detail and "code-reviewer" in drift[0].detail


def test_worker_agent_sonnet_or_haiku_not_flagged():
    agents = good_agents() + [
        ("cheap1.md", _agent("cheap1", model="sonnet")),
        ("cheap2.md", _agent("cheap2", model="haiku")),
    ]
    problems = sar.check_consistency(GOOD_CONTRACT, agents, _ISOLATED)
    assert [p for p in problems if p.kind == "worker-model-drift"] == []


def test_fable_agents_member_requires_literal_fable_not_opus(monkeypatch):
    """The FABLE_AGENTS mechanism itself, exercised generically (no live
    roster involved): with a fixture FABLE_AGENTS = ("alpha",), a contract
    that declares both "alpha" and "beta" as OPUS_AGENTS members --

      * "alpha" pinned "fable" is CLEAN (check 5's `required` resolves to
        "fable" for a FABLE_AGENTS member) -- no model-drift for alpha.
      * "beta" pinned "opus" is also clean (not a FABLE_AGENTS member, so
        `required` is plain "opus").

    This is the generic mechanism proof Item 5 of the fable->opus repin fix
    round asks for: FABLE_AGENTS stays a live, working narrowing-subset
    switch even though it is empty in the real runtime today (both former
    standing pins, marketing-director and plan-reviewer, were retired to
    opus by operator directive 2026-09-24). Never asserts anything about the
    live roster -- OPUS_AGENTS/FABLE_AGENTS are monkeypatched to a disjoint
    fixture pair so this test cannot collide with real agent names.
    """
    monkeypatch.setattr(sar, "OPUS_AGENTS", ("alpha", "beta"))
    monkeypatch.setattr(sar, "FABLE_AGENTS", ("alpha",))
    contract = (
        "# Fixture Contract\n\nUse the defined agents in `~/.claude/agents/` as written.\n"
    )
    agents = [
        ("alpha.md", _agent("alpha", model="fable")),
        ("beta.md", _agent("beta", model="opus")),
    ]
    problems = sar.check_consistency(contract, agents, _ISOLATED)
    assert [p for p in problems if p.kind == "model-drift"] == []


def test_fable_agents_member_pinned_opus_is_model_drift(monkeypatch):
    """The falsifiability companion to the test above: with the SAME fixture
    FABLE_AGENTS = ("alpha",), pinning "alpha" to "opus" instead of "fable"
    MUST be flagged model-drift -- proving the check actually requires the
    literal "fable" string for a FABLE_AGENTS member, not just "any
    OPUS_AGENTS-sanctioned tier". This is the case that goes RED if
    sync_agent_rules.py's `required = "fable" if stem in FABLE_AGENTS else
    "opus"` line is ever collapsed to a bare `required = "opus"` -- verified
    by hand in a scratch copy (see the fix-round report for the exact
    command and output)."""
    monkeypatch.setattr(sar, "OPUS_AGENTS", ("alpha", "beta"))
    monkeypatch.setattr(sar, "FABLE_AGENTS", ("alpha",))
    contract = (
        "# Fixture Contract\n\nUse the defined agents in `~/.claude/agents/` as written.\n"
    )
    agents = [
        ("alpha.md", _agent("alpha", model="opus")),  # wrong -- must be "fable"
        ("beta.md", _agent("beta", model="opus")),
    ]
    problems = sar.check_consistency(contract, agents, _ISOLATED)
    drift = [p for p in problems if p.kind == "model-drift"]
    assert len(drift) == 1
    assert "alpha" in drift[0].detail and "Fable" in drift[0].detail


def test_review_agents_exempt_from_worker_check_even_when_unset():
    # An unset model on a review agent is model-drift (check 5), not ALSO
    # worker-model-drift (check 8) -- the two checks must not double-count.
    text = "---\nname: code-reviewer\ndescription: x\n---\nYou operate under `~/.claude/CLAUDE.md`.\n"
    agents = [
        # "opus" -- correctly-pinned filler, not this test's
        # subject (see test_review_agent_unset_model_is_drift above).
        ("plan-reviewer.md", _agent("plan-reviewer", model="opus")),
        ("code-reviewer.md", text),
    ]
    problems = sar.check_consistency(GOOD_CONTRACT, agents, _ISOLATED)
    assert [p for p in problems if p.kind == "worker-model-drift"] == []
    assert len([p for p in problems if p.kind == "model-drift"]) == 1


def test_all_good_agents_have_no_worker_model_drift():
    problems = sar.check_consistency(GOOD_CONTRACT, good_agents(), _ISOLATED)
    assert [p for p in problems if p.kind == "worker-model-drift"] == []


# ===========================================================================
# CHECK 6 — env-var-drift (CSA_* the contract does not define).
# ===========================================================================


def test_agent_unknown_csa_var_is_drift():
    body = "Set `CSA_TURBO_MODE=1` to go fast."  # not in the contract
    agents = good_agents() + [("rogue.md", _agent("rogue", model="sonnet", body=body))]
    problems = sar.check_consistency(GOOD_CONTRACT, agents, _ISOLATED)
    drift = [p for p in problems if p.kind == "env-var-drift"]
    assert len(drift) == 1
    assert "CSA_TURBO_MODE" in drift[0].detail and "rogue.md" in drift[0].detail


def test_agent_known_csa_var_not_flagged():
    body = "Respect `CSA_ENFORCE=1` and `CSA_DISABLE_HOOKS=1`."  # both in contract
    agents = good_agents() + [("ok.md", _agent("ok", model="sonnet", body=body))]
    problems = sar.check_consistency(GOOD_CONTRACT, agents, _ISOLATED)
    assert [p for p in problems if p.kind == "env-var-drift"] == []


def test_repeated_unknown_csa_var_reported_once_per_agent():
    body = "`CSA_TURBO_MODE=1` ... again `CSA_TURBO_MODE` ... and once more CSA_TURBO_MODE"
    agents = [("rogue.md", _agent("rogue", model="sonnet", body=body))]
    problems = sar.check_consistency(GOOD_CONTRACT, agents, _ISOLATED)
    drift = [p for p in problems if p.kind == "env-var-drift"]
    assert len(drift) == 1  # deduped per agent


# ===========================================================================
# CHECK 7 — script-path-drift (scripts/*.sh the contract does not name).
# ===========================================================================


def test_deferred_pool_tools_without_toolsearch_is_drift():
    # #nnnn: mcp__playwright-NN__* tools are DEFERRED; without ToolSearch the
    # agent can load none of them. RED without check (9).
    agents = good_agents() + [
        (
            "browser-ops.md",
            _agent(
                "browser-ops",
                extra_frontmatter="tools: Read, Bash, mcp__playwright-01__browser_navigate",
            ),
        )
    ]
    kinds = [p.kind for p in sar.check_consistency(GOOD_CONTRACT, agents, _ISOLATED)]
    assert "deferred-tools-without-toolsearch" in kinds


def test_deferred_pool_tools_with_toolsearch_is_clean():
    agents = good_agents() + [
        (
            "browser-ops.md",
            _agent(
                "browser-ops",
                extra_frontmatter=(
                    "tools: Read, Bash, ToolSearch, mcp__playwright-01__browser_navigate"
                ),
            ),
        )
    ]
    kinds = [p.kind for p in sar.check_consistency(GOOD_CONTRACT, agents, _ISOLATED)]
    assert "deferred-tools-without-toolsearch" not in kinds


def test_bare_unpooled_playwright_grant_does_not_need_toolsearch():
    # #nnnn: the bare, unpooled `mcp__playwright__` server loads its tools
    # EAGERLY — it is not one of the deferred pool-slot servers, so granting
    # it alone (no numbered/adhoc/auth slot present) must NOT trip check (9).
    # Check (10) still fires separately for the bare-server grant itself.
    agents = good_agents() + [
        ("browser-ops.md", _agent("browser-ops", extra_frontmatter="tools: Read, mcp__playwright__*"))
    ]
    kinds = [p.kind for p in sar.check_consistency(GOOD_CONTRACT, agents, _ISOLATED)]
    assert "deferred-tools-without-toolsearch" not in kinds
    assert "browser-grant-not-least-privilege" in kinds


def test_no_mcp_grant_does_not_require_toolsearch():
    agents = good_agents() + [
        ("lint-check.md", _agent("lint-check", extra_frontmatter="tools: Bash, Read, Glob, Grep"))
    ]
    kinds = [p.kind for p in sar.check_consistency(GOOD_CONTRACT, agents, _ISOLATED)]
    assert "deferred-tools-without-toolsearch" not in kinds


def _browser_agent(tools: str):
    return good_agents() + [("browser-ops.md", _agent("browser-ops", extra_frontmatter=f"tools: {tools}"))]


def _kinds(agents):
    return [p.kind for p in sar.check_consistency(GOOD_CONTRACT, agents, _ISOLATED)]


# --- check 9 combination coverage: every anchor branch of the regexes ---------


def test_toolsearch_at_start_of_list_is_accepted():
    assert "deferred-tools-without-toolsearch" not in _kinds(
        _browser_agent("ToolSearch, Read, mcp__playwright-03__browser_navigate")
    )


def test_toolsearch_at_end_of_list_is_accepted():
    assert "deferred-tools-without-toolsearch" not in _kinds(
        _browser_agent("Read, mcp__playwright-03__browser_navigate, ToolSearch")
    )


def test_adhoc_server_grant_is_deferred_too():
    assert "deferred-tools-without-toolsearch" in _kinds(
        _browser_agent("Read, mcp__playwright-adhoc__browser_navigate")
    )


def test_non_playwright_mcp_grant_is_out_of_scope():
    # The check is deliberately scoped to the playwright family.
    assert "deferred-tools-without-toolsearch" not in _kinds(_browser_agent("Read, mcp__stripe__*"))


# --- check 10: least-privilege browser grant (RED without check 10) -----------


def test_playwright_wildcard_grant_is_not_least_privilege():
    assert "browser-grant-not-least-privilege" in _kinds(
        _browser_agent("Read, ToolSearch, mcp__playwright-01__*")
    )


def test_browser_evaluate_grant_is_not_least_privilege():
    assert "browser-grant-not-least-privilege" in _kinds(
        _browser_agent("Read, ToolSearch, mcp__playwright-01__browser_evaluate")
    )


def test_run_code_unsafe_grant_is_not_least_privilege():
    assert "browser-grant-not-least-privilege" in _kinds(
        _browser_agent("Read, ToolSearch, mcp__playwright__browser_run_code_unsafe")
    )


def test_adhoc_server_grant_is_not_least_privilege():
    assert "browser-grant-not-least-privilege" in _kinds(
        _browser_agent("Read, ToolSearch, mcp__playwright-adhoc__browser_navigate")
    )


def test_enumerated_safe_browser_grant_is_clean():
    assert "browser-grant-not-least-privilege" not in _kinds(
        _browser_agent(
            "Read, Bash, ToolSearch, mcp__playwright-01__browser_navigate, "
            "mcp__playwright-01__browser_snapshot, mcp__playwright-01__browser_click"
        )
    )


def test_least_privilege_check_does_not_fire_without_a_browser_grant():
    assert "browser-grant-not-least-privilege" not in _kinds(_browser_agent("Read, mcp__stripe__*"))


def test_bare_unpooled_playwright_grant_is_not_least_privilege():
    # mcp__playwright__ (two underscores, no -NN slot suffix) is a DIFFERENT,
    # unpooled MCP server: no isolation/origin flags, and never a leasable
    # pool slot — it lives in ~/.claude.json, which browser_pool.py never
    # generates or prunes. Granting it must be flagged the same
    # way as a wildcard/adhoc grant, regardless of which tool is named.
    assert "browser-grant-not-least-privilege" in _kinds(
        _browser_agent("Read, ToolSearch, mcp__playwright__browser_navigate")
    )


def test_enumerated_slot_grant_not_flagged_as_bare():
    # The mirror case: a real numbered slot must NOT be mistaken for the bare
    # server — mcp__playwright-03__... never contains the literal substring
    # "playwright__" (there's a hyphenated slot id in between).
    assert "browser-grant-not-least-privilege" not in _kinds(
        _browser_agent("Read, ToolSearch, mcp__playwright-03__browser_navigate")
    )


def test_bare_unpooled_grant_reason_names_bare_unpooled_server():
    problems = sar.check_consistency(
        GOOD_CONTRACT,
        _browser_agent("Read, ToolSearch, mcp__playwright__browser_navigate"),
        _ISOLATED,
    )
    detail = " ".join(p.detail for p in problems if p.kind == "browser-grant-not-least-privilege")
    assert "bare-unpooled-server" in detail


def test_wildcard_and_bare_unpooled_grants_together_join_both_reasons():
    # Combination coverage: a deferred (playwright) grant that ALSO holds both
    # an unsafe wildcard/JS-eval/adhoc tool AND a bare-unpooled-server tool at
    # once must report exactly one Problem, whose detail names both the
    # offending tool and the bare-unpooled server — not just whichever one
    # the regex happens to match first. Assertions are stable-token (the
    # offending tool name, the literal bare-server substring), not coupled to
    # exact prose wording.
    problems = sar.check_consistency(
        GOOD_CONTRACT,
        _browser_agent(
            "Read, ToolSearch, mcp__playwright-01__browser_evaluate, "
            "mcp__playwright__browser_navigate"
        ),
        _ISOLATED,
    )
    grant_problems = [p for p in problems if p.kind == "browser-grant-not-least-privilege"]
    assert len(grant_problems) == 1
    detail = grant_problems[0].detail
    assert "mcp__playwright-01__browser_evaluate" in detail
    assert "mcp__playwright__" in detail


def test_agent_unknown_script_path_is_drift():
    body = "Run `~/.claude/scripts/phantom_helper.sh` first."  # not in contract
    agents = good_agents() + [("scripter.md", _agent("scripter", model="sonnet", body=body))]
    problems = sar.check_consistency(GOOD_CONTRACT, agents, _ISOLATED)
    drift = [p for p in problems if p.kind == "script-path-drift"]
    assert len(drift) == 1
    assert "phantom_helper.sh" in drift[0].detail


def test_agent_known_script_path_not_flagged():
    body = "Commit via `~/.claude/scripts/git_guard.sh` and `~/.claude/scripts/gh_issue.sh`."
    agents = good_agents() + [("scripter.md", _agent("scripter", model="sonnet", body=body))]
    problems = sar.check_consistency(GOOD_CONTRACT, agents, _ISOLATED)
    assert [p for p in problems if p.kind == "script-path-drift"] == []


def test_a_product_repo_script_path_is_not_runtime_drift():
    """A runtime agent citing PRODUCT tooling is correct, not drift.

    The rule's regex had no path boundary, so `repo_tooling/scripts/
    local_ci.sh` matched on its inner `scripts/` segment and came back as
    `local_ci.sh` -- which the RUNTIME contract naturally does not name,
    because it is a product-repo helper. Three agents (ci-monitor, git-ops,
    test-runner) were flagged for correctly telling an agent to run the
    product's own CI. #nnnn.
    """
    body = "Run `bash repo_tooling/scripts/local_ci.sh --mode=ci-parity` before pushing."
    agents = good_agents() + [("scripter.md", _agent("scripter", model="sonnet", body=body))]
    problems = sar.check_consistency(GOOD_CONTRACT, agents, _ISOLATED)
    assert [p for p in problems if p.kind == "script-path-drift"] == []


def test_a_foreign_prefix_never_smuggles_a_runtime_script_past_the_check():
    """PAIRED RECOVERY for the case above -- the anchor must not become a
    blind spot. A GENUINELY unknown runtime helper is still drift, and a
    foreign prefix must not be usable to hide one: both forms are asserted
    so the fix cannot be 'stop checking anything with a slash in it'.
    """
    body = "Run `~/.claude/scripts/phantom_helper.sh` and `scripts/other_phantom.sh`."
    agents = good_agents() + [("scripter.md", _agent("scripter", model="sonnet", body=body))]
    problems = sar.check_consistency(GOOD_CONTRACT, agents, _ISOLATED)
    flagged = sorted(
        p.detail.split("'scripts/")[1].split("'")[0]
        for p in problems if p.kind == "script-path-drift"
    )
    assert flagged == ["other_phantom.sh", "phantom_helper.sh"], flagged


@pytest.mark.parametrize(
    "form",
    [
        "**scripts/phantom_helper.sh**",      # bold
        "./scripts/phantom_helper.sh",        # dot-slash
        "CMD=scripts/phantom_helper.sh",      # after '='
        "run,scripts/phantom_helper.sh",      # after ','
        "- scripts/phantom_helper.sh",        # markdown list item
        "[link](scripts/phantom_helper.sh)",  # markdown link
        "`scripts/phantom_helper.sh`",        # backticked
        "~/.claude/scripts/phantom_helper.sh",
        ".claude/scripts/phantom_helper.sh",
    ],
)
def test_no_punctuation_form_lets_an_unknown_runtime_script_escape(form):
    """The anchor must not become a BLIND SPOT -- the dangerous direction.

    A first attempt anchored on an ALLOWLIST of preceding characters and
    leaked on every form below except the list item, link and backtick: it
    silently stopped flagging `**scripts/x.sh**`, `./scripts/x.sh`,
    `CMD=scripts/x.sh` and `run,scripts/x.sh`. Trading a false positive for
    false negatives is strictly worse for a drift check, so the rule rejects
    a FOREIGN PREFIX instead of guessing which characters may precede a path.
    """
    agents = good_agents() + [
        ("scripter.md", _agent("scripter", model="sonnet", body=f"Run {form} now."))
    ]
    problems = sar.check_consistency(GOOD_CONTRACT, agents, _ISOLATED)
    drift = [p for p in problems if p.kind == "script-path-drift"]
    assert len(drift) == 1, f"{form!r} escaped the check entirely"
    assert "phantom_helper.sh" in drift[0].detail


@pytest.mark.parametrize(
    "form",
    [
        "repo_tooling/scripts/local_ci.sh",
        "modules/a/scripts/local_ci.sh",
        "foo.claude/scripts/local_ci.sh",   # NOT a .claude path -- boundary required
        "${REPO}/scripts/local_ci.sh",      # the CONTRACT'S OWN mandated form
        "${REPO:csa}/scripts/local_ci.sh",  # ...with a slug, as the preamble writes it
        "<repo>/scripts/local_ci.sh",       # CLAUDE.md's placeholder idiom
        "$REPO/scripts/local_ci.sh",        # unbraced env var
    ],
)
def test_a_foreign_prefix_is_never_read_as_a_runtime_helper(form):
    """PAIRED RECOVERY: the rejection must key on a real path boundary, so
    a lookalike like `foo.claude/` cannot smuggle itself in as `.claude/`."""
    agents = good_agents() + [
        ("scripter.md", _agent("scripter", model="sonnet", body=f"Run {form} first."))
    ]
    problems = sar.check_consistency(GOOD_CONTRACT, agents, _ISOLATED)
    assert [p for p in problems if p.kind == "script-path-drift"] == []


# ===========================================================================
# Cross-cutting: multiple drifts accumulate; output is stable-ordered.
# ===========================================================================


def test_multiple_problems_accumulate_and_are_stable():
    agents = [
        # opus review agents both present & correct
        ("plan-reviewer.md", _agent("plan-reviewer", model="opus")),
        ("code-reviewer.md", _agent("code-reviewer", model="sonnet")),  # model-drift
        ("loose.md", _agent("loose", model="sonnet", anchor=False)),  # anchor
        ("mismatch.md", _agent("other", model="sonnet")),  # name-mismatch
    ]
    p1 = sar.check_consistency(GOOD_CONTRACT, agents, _ISOLATED)
    p2 = sar.check_consistency(GOOD_CONTRACT, agents, _ISOLATED)
    assert p1 == p2  # deterministic
    kinds = {p.kind for p in p1}
    assert "model-drift" in kinds
    assert "missing-contract-anchor" in kinds
    assert "name-mismatch" in kinds


def test_none_and_empty_inputs_do_not_raise():
    assert isinstance(sar.check_consistency("", [], _ISOLATED), list)
    assert isinstance(sar.check_consistency(None, [], _ISOLATED), list)  # type: ignore[arg-type]
    # An agent with None text is treated as empty (malformed frontmatter).
    problems = sar.check_consistency(GOOD_CONTRACT, [("x.md", None)], _ISOLATED)  # type: ignore[list-item]
    assert any(p.kind == "malformed-frontmatter" for p in problems)


# ===========================================================================
# parse_frontmatter — unit coverage.
# ===========================================================================


def test_parse_frontmatter_basic():
    fm = sar.parse_frontmatter("---\nname: foo\nmodel: opus\n---\nbody\n")
    assert fm == {"name": "foo", "model": "opus"}


def test_parse_frontmatter_no_leading_delimiter():
    assert sar.parse_frontmatter("name: foo\n---\n") == {}


def test_parse_frontmatter_unclosed_returns_empty():
    assert sar.parse_frontmatter("---\nname: foo\nmodel: opus\n") == {}


def test_parse_frontmatter_empty_string():
    assert sar.parse_frontmatter("") == {}


def test_parse_frontmatter_ignores_comment_and_valueless_lines():
    fm = sar.parse_frontmatter(
        "---\n# a comment\nname: foo\njust-a-line-no-colon\nmodel: sonnet\n---\n"
    )
    assert fm == {"name": "foo", "model": "sonnet"}


def test_parse_frontmatter_value_with_colon_kept():
    # A description containing a colon keeps everything after the first colon.
    fm = sar.parse_frontmatter("---\nname: foo\ndescription: does x: and y\n---\n")
    assert fm["description"] == "does x: and y"


def test_agent_stem_helper():
    assert sar._agent_stem("plan-reviewer.md") == "plan-reviewer"
    assert sar._agent_stem("/a/b/code-reviewer.md") == "code-reviewer"
    assert sar._agent_stem("noext") == "noext"


# ===========================================================================
# Problem value object.
# ===========================================================================


def test_problem_equality_hash_and_format():
    a = sar.Problem("k", "d")
    b = sar.Problem("k", "d")
    c = sar.Problem("k", "other")
    assert a == b and hash(a) == hash(b)
    assert a != c and a != "not a problem"
    assert a.format() == "[k] d"
    assert len({a, b, c}) == 2


# ===========================================================================
# load_docs — the IO loader against a sandboxed ~/.claude.
# ===========================================================================


def _write_runtime(sandbox, contract=GOOD_CONTRACT, agents=None):
    """Materialize a CLAUDE.md + agents/*.md tree under the sandbox ~/.claude."""
    if contract is not None:
        (sandbox.claude / "CLAUDE.md").write_text(contract)
    agents_dir = sandbox.claude / "agents"
    agents_dir.mkdir(exist_ok=True)
    for name, text in agents or good_agents():
        (agents_dir / name).write_text(text)
    return sandbox.claude


def test_load_docs_reads_contract_and_agents(sandbox):
    _write_runtime(sandbox)
    contract_text, agents = sar.load_docs(str(sandbox.claude))
    assert "Operating Contract" in contract_text
    names = sorted(n for n, _ in agents)
    assert names == ["code-reviewer.md", "git-ops.md", "implement.md", "plan-reviewer.md"]


def test_load_docs_missing_contract_returns_empty_string(sandbox):
    (sandbox.claude / "agents").mkdir()
    contract_text, agents = sar.load_docs(str(sandbox.claude))
    assert contract_text == ""
    assert agents == []


def test_load_docs_missing_agents_dir(sandbox):
    (sandbox.claude / "CLAUDE.md").write_text(GOOD_CONTRACT)
    contract_text, agents = sar.load_docs(str(sandbox.claude))
    assert "Contract" in contract_text
    assert agents == []


def test_load_docs_skips_non_md_and_subdirs(sandbox):
    _write_runtime(sandbox)
    agents_dir = sandbox.claude / "agents"
    (agents_dir / "README.txt").write_text("not an agent")
    (agents_dir / "notes.md.bak").write_text("backup")
    (agents_dir / "subdir.md").mkdir()  # a directory ending in .md must be skipped
    _, agents = sar.load_docs(str(sandbox.claude))
    names = [n for n, _ in agents]
    assert "README.txt" not in names
    assert "subdir.md" not in names
    assert "plan-reviewer.md" in names


def test_read_text_unreadable_returns_empty(sandbox):
    assert sar._read_text(str(sandbox.claude / "does-not-exist.md")) == ""


# ===========================================================================
# main() — the decision matrix. Deny via JSON only; always exits 0.
# ===========================================================================


def _run_main(monkeypatch, payload_dict):
    """Feed a JSON payload on stdin and run main(); return (rc, stdout)."""
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload_dict)))
    import contextlib

    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = sar.main()
    return rc, buf.getvalue()


def test_main_clean_runtime_logs_clean_no_block(sandbox, clean_env, make_payload):
    _write_runtime(sandbox)  # consistent contract + roster
    rc, out = _run_main(clean_env, make_payload(tool_name="Stop", cwd=str(sandbox.home)))
    assert rc == 0
    assert out.strip() == ""  # no block emitted
    rec = json.loads(sandbox.log_file.read_text().strip().splitlines()[-1])
    assert rec["hook"] == "sync_agent_rules"
    assert rec["decision"] == "clean"
    assert rec["agents"] == 4


def test_main_drift_log_only_when_not_enforcing(sandbox, clean_env, make_payload):
    # Introduce drift (code-reviewer on sonnet); enforcement OFF -> would-block,
    # NO block object emitted.
    agents = [
        ("plan-reviewer.md", _agent("plan-reviewer", model="opus")),
        ("code-reviewer.md", _agent("code-reviewer", model="sonnet")),
    ]
    _write_runtime(sandbox, agents=agents)
    rc, out = _run_main(clean_env, make_payload(tool_name="Stop", cwd=str(sandbox.home)))
    assert rc == 0
    assert out.strip() == ""  # LOG-ONLY: nothing surfaced
    rec = json.loads(sandbox.log_file.read_text().strip().splitlines()[-1])
    assert rec["decision"] == "would-block"
    assert "model-drift" in rec["kinds"]


def test_main_drift_blocks_when_enforcing(sandbox, clean_env, make_payload):
    agents = [
        ("plan-reviewer.md", _agent("plan-reviewer", model="opus")),
        ("code-reviewer.md", _agent("code-reviewer", model="sonnet")),
    ]
    _write_runtime(sandbox, agents=agents)
    clean_env.setenv("CSA_ENFORCE", "1")  # enforcement ON
    rc, out = _run_main(clean_env, make_payload(tool_name="Stop", cwd=str(sandbox.home)))
    assert rc == 0
    obj = json.loads(out)
    assert obj["decision"] == "block"
    assert "consistency problem" in obj["reason"]
    assert "model-drift" in obj["reason"]
    rec = json.loads(sandbox.log_file.read_text().strip().splitlines()[-1])
    assert rec["decision"] == "block"


def test_main_disabled_is_master_off(sandbox, clean_env, make_payload):
    # Even with drift AND enforcement, CSA_DISABLE_HOOKS=1 short-circuits:
    # no block, no log line at all.
    agents = [("code-reviewer.md", _agent("code-reviewer", model="sonnet"))]
    _write_runtime(sandbox, agents=agents)
    clean_env.setenv("CSA_ENFORCE", "1")
    clean_env.setenv("CSA_DISABLE_HOOKS", "1")
    rc, out = _run_main(clean_env, make_payload(tool_name="Stop", cwd=str(sandbox.home)))
    assert rc == 0
    assert out.strip() == ""
    assert not sandbox.log_file.exists()


def test_main_clean_when_disabled_still_no_log(sandbox, clean_env, make_payload):
    _write_runtime(sandbox)
    clean_env.setenv("CSA_DISABLE_HOOKS", "1")
    rc, out = _run_main(clean_env, make_payload(tool_name="Stop"))
    assert rc == 0
    assert out.strip() == ""
    assert not sandbox.log_file.exists()


def test_main_block_via_project_marker_enforcement(
    sandbox, clean_env, make_payload, git_repo, enforce_marker
):
    # Enforcement resolved from a project opt-in marker (not the env var): a repo
    # cwd carrying .claude/.csa-enforce makes enforcing() True, so drift blocks.
    agents = [
        ("code-reviewer.md", _agent("code-reviewer", model="sonnet")),
        ("plan-reviewer.md", _agent("plan-reviewer", model="opus")),
    ]
    _write_runtime(sandbox, agents=agents)
    enforce_marker(git_repo)
    rc, out = _run_main(clean_env, make_payload(tool_name="Stop", cwd=str(git_repo)))
    assert rc == 0
    assert json.loads(out)["decision"] == "block"


def test_main_degrades_open_on_internal_error(sandbox, clean_env, make_payload, monkeypatch):
    # If check_consistency blows up, main() must swallow it, log 'error', exit 0.
    _write_runtime(sandbox)

    def boom(*a, **k):
        raise RuntimeError("validator exploded")

    monkeypatch.setattr(sar, "check_consistency", boom)
    rc, out = _run_main(clean_env, make_payload(tool_name="Stop", cwd=str(sandbox.home)))
    assert rc == 0
    assert out.strip() == ""
    rec = json.loads(sandbox.log_file.read_text().strip().splitlines()[-1])
    assert rec["decision"] == "error"


def test_main_error_path_swallows_log_failure(sandbox, clean_env, make_payload, monkeypatch):
    # Both check_consistency AND the error-path log() raising must not surface.
    _write_runtime(sandbox)

    def boom(*a, **k):
        raise RuntimeError("boom")

    monkeypatch.setattr(sar, "check_consistency", boom)
    monkeypatch.setattr(_lib, "log", boom)  # even logging the error fails
    rc, out = _run_main(clean_env, make_payload(tool_name="Stop"))
    assert rc == 0
    assert out.strip() == ""


def test_main_empty_stdin_no_crash(sandbox, clean_env, monkeypatch):
    # Empty/garbage stdin -> {} event; validator still runs against the runtime.
    _write_runtime(sandbox)
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    import contextlib

    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = sar.main()
    assert rc == 0
    # clean runtime -> clean log, no block.
    assert buf.getvalue().strip() == ""


# ===========================================================================
# _block_reason — formatting.
# ===========================================================================


def test_block_reason_enumerates_problems():
    problems = [sar.Problem("model-drift", "x is sonnet"), sar.Problem("name-mismatch", "y != z")]
    reason = sar._block_reason(problems)
    assert "2 contract/agent consistency problem(s)" in reason
    assert "[model-drift] x is sonnet" in reason
    assert "[name-mismatch] y != z" in reason


# ===========================================================================
# AUDIT FINDING 3 (2026-09-03, #nnnn) — worktree-agent-twin detection.
#
# A repo's .claude/worktrees/<name>/.claude/agents/<stem>.md whose stem
# collides with a name in the RUNTIME roster silently REPLACES the runtime
# definition (last-write-wins name resolution) for any session running
# inside that worktree. No existing checker scanned worktrees before this
# fix (430 shadow files measured live, up from 287 a week earlier).
# ===========================================================================


def _write_registry(path, repos: dict):
    """Write a repo_registry.json mapping slug -> root path string."""
    path.write_text(json.dumps({"schema_version": 1, "repos": repos}))


def _write_worktree_agent(repo_root, worktree_name, agent_filename, text="stub body\n"):
    """Materialize <repo_root>/.claude/worktrees/<worktree_name>/.claude/agents/<agent_filename>."""
    agents_dir = (
        repo_root / ".claude" / "worktrees" / worktree_name / ".claude" / "agents"
    )
    agents_dir.mkdir(parents=True, exist_ok=True)
    (agents_dir / agent_filename).write_text(text)


def test_worktree_twin_of_runtime_agent_is_flagged(tmp_path):
    # RED without the fix: a worktree carries a same-named twin of a real
    # runtime agent ("implement") -> must be flagged as worktree-agent-twin,
    # naming the worktree path and the runtime agent it shadows.
    repo_root = tmp_path / "SomeProduct"
    repo_root.mkdir()
    _write_worktree_agent(repo_root, "agent-abc123", "implement.md")

    registry = tmp_path / "repo_registry.json"
    _write_registry(registry, {"someproduct": {"root": str(repo_root)}})

    runtime_names = {"implement", "git-ops", "plan-reviewer", "code-reviewer"}
    problems = sar.find_worktree_agent_twins(runtime_names, str(registry))

    twins = [p for p in problems if p.kind == "worktree-agent-twin"]
    assert len(twins) == 1
    assert "implement" in twins[0].detail
    assert "agent-abc123" in twins[0].detail
    assert str(repo_root) in twins[0].detail


def test_worktree_agent_with_non_colliding_name_not_flagged(tmp_path):
    # A worktree agent whose name has never lived in the runtime roster (a
    # genuine product-domain specialist) is NOT a twin — only a name
    # collision with the runtime roster is the defect.
    repo_root = tmp_path / "SomeProduct"
    repo_root.mkdir()
    _write_worktree_agent(repo_root, "agent-abc123", "engine-architect.md")

    registry = tmp_path / "repo_registry.json"
    _write_registry(registry, {"someproduct": {"root": str(repo_root)}})

    runtime_names = {"implement", "git-ops", "plan-reviewer", "code-reviewer"}
    problems = sar.find_worktree_agent_twins(runtime_names, str(registry))

    assert [p for p in problems if p.kind == "worktree-agent-twin"] == []


def test_multiple_worktrees_and_repos_all_scanned(tmp_path):
    repo_a = tmp_path / "RepoA"
    repo_a.mkdir()
    repo_b = tmp_path / "RepoB"
    repo_b.mkdir()
    _write_worktree_agent(repo_a, "wt1", "git-ops.md")
    _write_worktree_agent(repo_a, "wt2", "code-reviewer.md")
    _write_worktree_agent(repo_b, "wt1", "test-writer.md")
    _write_worktree_agent(repo_b, "wt1", "unrelated-specialist.md")  # not a collision

    registry = tmp_path / "repo_registry.json"
    _write_registry(
        registry, {"repoa": {"root": str(repo_a)}, "repob": {"root": str(repo_b)}}
    )

    runtime_names = {"git-ops", "code-reviewer", "test-writer", "implement"}
    problems = sar.find_worktree_agent_twins(runtime_names, str(registry))
    twins = [p for p in problems if p.kind == "worktree-agent-twin"]
    assert len(twins) == 3
    detail_blob = " ".join(p.detail for p in twins)
    assert "git-ops" in detail_blob
    assert "code-reviewer" in detail_blob
    assert "test-writer" in detail_blob
    assert "unrelated-specialist" not in detail_blob


def test_repo_with_no_worktrees_dir_contributes_nothing(tmp_path):
    repo_root = tmp_path / "NoWorktrees"
    repo_root.mkdir()  # no .claude/worktrees at all

    registry = tmp_path / "repo_registry.json"
    _write_registry(registry, {"noworktrees": {"root": str(repo_root)}})

    problems = sar.find_worktree_agent_twins({"implement"}, str(registry))
    assert problems == []


def test_missing_repo_registry_degrades_to_no_problems(tmp_path):
    missing = tmp_path / "does-not-exist.json"
    problems = sar.find_worktree_agent_twins({"implement"}, str(missing))
    assert problems == []


def test_malformed_repo_registry_json_degrades_to_no_problems(tmp_path):
    registry = tmp_path / "repo_registry.json"
    registry.write_text("{ not valid json ")
    problems = sar.find_worktree_agent_twins({"implement"}, str(registry))
    assert problems == []


def test_worktree_agent_non_md_and_directory_entries_are_skipped(tmp_path):
    repo_root = tmp_path / "SomeProduct"
    repo_root.mkdir()
    agents_dir = repo_root / ".claude" / "worktrees" / "wt1" / ".claude" / "agents"
    agents_dir.mkdir(parents=True)
    (agents_dir / "README.txt").write_text("not an agent")
    (agents_dir / "subdir.md").mkdir()  # a directory ending in .md — must be skipped
    (agents_dir / "implement.md").write_text("real twin")

    registry = tmp_path / "repo_registry.json"
    _write_registry(registry, {"someproduct": {"root": str(repo_root)}})

    problems = sar.find_worktree_agent_twins({"implement"}, str(registry))
    twins = [p for p in problems if p.kind == "worktree-agent-twin"]
    assert len(twins) == 1
    assert "implement" in twins[0].detail


def test_load_repo_registry_helper(tmp_path):
    registry = tmp_path / "repo_registry.json"
    _write_registry(
        registry,
        {"a": {"root": "~/Desktop/A"}, "bad": "not-a-dict", "b": {"no_root": True}},
    )
    result = sar._load_repo_registry(str(registry))
    assert result == {"a": os.path.expanduser("~/Desktop/A")}


def test_load_repo_registry_missing_file_returns_empty(tmp_path):
    assert sar._load_repo_registry(str(tmp_path / "nope.json")) == {}


# --- main() integration: worktree twins surface through the same decision path ---


def test_main_flags_worktree_twin_via_repo_registry(sandbox, clean_env, make_payload):
    # End-to-end: a consistent contract+roster (no drift from check_consistency)
    # but a registered repo's worktree carries a twin of a runtime agent ->
    # main() must still report the worktree-agent-twin problem.
    _write_runtime(sandbox)  # consistent GOOD_CONTRACT + good_agents()

    repo_root = sandbox.home / "Desktop" / "SomeProduct"
    repo_root.mkdir(parents=True)
    _write_worktree_agent(repo_root, "agent-xyz", "implement.md")

    knowledge_dir = sandbox.claude / "knowledge"
    knowledge_dir.mkdir(parents=True, exist_ok=True)
    _write_registry(knowledge_dir / "repo_registry.json", {"someproduct": {"root": str(repo_root)}})

    clean_env.setenv("CSA_ENFORCE", "1")
    rc, out = _run_main(clean_env, make_payload(tool_name="Stop", cwd=str(sandbox.home)))
    assert rc == 0
    obj = json.loads(out)
    assert obj["decision"] == "block"
    assert "worktree-agent-twin" in obj["reason"]
    assert "implement" in obj["reason"]
    rec = json.loads(sandbox.log_file.read_text().strip().splitlines()[-1])
    assert "worktree-agent-twin" in rec["kinds"]


def test_main_clean_when_no_worktree_twins_present(sandbox, clean_env, make_payload):
    # Consistent contract+roster AND a registered repo with a non-colliding
    # worktree agent name -> still clean, no block.
    _write_runtime(sandbox)

    repo_root = sandbox.home / "Desktop" / "SomeProduct"
    repo_root.mkdir(parents=True)
    _write_worktree_agent(repo_root, "agent-xyz", "engine-architect.md")

    knowledge_dir = sandbox.claude / "knowledge"
    knowledge_dir.mkdir(parents=True, exist_ok=True)
    _write_registry(knowledge_dir / "repo_registry.json", {"someproduct": {"root": str(repo_root)}})

    rc, out = _run_main(clean_env, make_payload(tool_name="Stop", cwd=str(sandbox.home)))
    assert rc == 0
    assert out.strip() == ""
    rec = json.loads(sandbox.log_file.read_text().strip().splitlines()[-1])
    assert rec["decision"] == "clean"


# ===========================================================================
# Regression against the LIVE runtime docs (read-only; runs the validator on the
# operator's real CLAUDE.md + agents/*.md, NEVER rewriting them).
#
# History: until 2026-08-25 this test PINNED one known live drift — code-reviewer.md
# was the only agent def with no ~/.claude/CLAUDE.md anchor — because this module
# owns only its two files and could not fix the doc. The anchor was added on
# 2026-08-25 (same commit as the agentic-systems-architect roster addition), so the
# pin is gone and the intended state is asserted directly: the live roster has NO
# consistency problems. A new drift anywhere in agents/*.md or CLAUDE.md fails
# this loudly with the offending problem(s) named.
# ===========================================================================


def test_live_runtime_docs_have_no_drift(monkeypatch):
    import os

    monkeypatch.setattr(sar, "client_config_path", _REAL_CLIENT_CONFIG_PATH)

    real_claude = os.path.join(os.path.expanduser("~"), ".claude")
    contract_path = os.path.join(real_claude, "CLAUDE.md")
    if not os.path.isfile(contract_path):
        pytest.skip("no live CLAUDE.md to validate")
    contract_text, agents = sar.load_docs(real_claude)
    if not agents:
        pytest.skip("no live agents/ to validate")
    # The public bundle ships a THIN CLAUDE.md (the long-form contract is
    # docs/OPERATING_CONTRACT.md); it names none of the helper scripts the agent
    # definitions cite, so every cited helper reads as `script-path-drift` -- a
    # structural gap, not drift. The thin file is detected by its OWN marker
    # heading, nothing else: this check has nothing to do with any particular
    # section, so a full contract that lost or renamed one must still reach the
    # assertion (and go RED), never skip. A skip CONDITION, not the
    # `live_machine` marker: that marker is deselected by the runtime's default
    # run and would silently drop this drift pin from the daily suite.
    # Follow-up: have sync_agent_rules.py read docs/OPERATING_CONTRACT.md when
    # CLAUDE.md is the thin file.
    thin_marker = "# Operating Contract (thin)"
    if any(line.startswith(thin_marker) for line in contract_text.splitlines()):
        pytest.skip(
            f"{contract_path} is the thin public contract (it carries {thin_marker!r}), "
            "so there is no full contract to check the agent definitions against. "
            "Follow-up: sync_agent_rules.py falls back to docs/OPERATING_CONTRACT.md for "
            "a thin CLAUDE.md."
        )
    # The one test that WANTS the live inputs: the pin, the server version, every
    # registered repo's slot servers, and the contract corpus (CLAUDE.md is a pointer
    # index; the text agents cite lives in the registered relocation files), all read
    # from the real tree.
    problems = sar.check_consistency(
        contract_text,
        agents,
        sar.load_toolset_context(real_claude),
        _REAL_FILE_PROVIDER(real_claude),
    )
    assert problems == [], "live runtime docs drifted:\n" + "\n".join(
        p.format() for p in problems
    )


# --- check 11: omit-on-writer (P4, 2026-10-14) -------------------------------


def _omit_agent(name, tools, omit=True, omit_literal="true"):
    """An agent def. `tools=None` writes NO `tools:` line (the agent inherits every tool);
    `omit_literal` is the raw value written after `omitClaudeMd:` (e.g. a quoted "true")."""
    fm = f"---\nname: {name}\ndescription: x\nmodel: sonnet\n"
    if tools is not None:
        fm += f"tools: {tools}\n"
    if omit:
        fm += f"omitClaudeMd: {omit_literal}\n"
    return (f"{name}.md", fm + "---\nOperates under `~/.claude/CLAUDE.md`.\n")


def _omit_kinds(agent):
    # Check 11 reads only the agent's own frontmatter; an empty contract keeps this test
    # independent of the live ~/.claude/CLAUDE.md (which other work is rewriting).
    return [p for p in sar.check_consistency("", [agent], _ISOLATED) if p.kind == "omit-on-writer"]


def test_omit_on_findings_only_agent_is_clean():
    assert _omit_kinds(_omit_agent("zz-reader", "Read, Grep, Glob, Bash")) == []


def test_omit_on_agent_with_write_tools_is_flagged():
    for tool in ("Edit", "Write", "Agent", "NotebookEdit"):
        assert _omit_kinds(_omit_agent("zz-writer", f"Read, {tool}")), tool


def test_omit_on_agent_with_multiedit_or_task_is_flagged():
    # MultiEdit is a write tool (the router's own matcher is Write|Edit|MultiEdit) and
    # Task is the dispatch tool's wire name in every PreToolUse:Task matcher.
    for tool in ("MultiEdit", "Task"):
        problems = _omit_kinds(_omit_agent("zz-writer", f"Read, Grep, {tool}"))
        assert len(problems) == 1, tool
        assert tool in problems[0].detail


def test_omit_on_agent_with_no_tools_line_is_flagged_as_holding_every_tool():
    # No `tools:` line = the agent inherits every tool, writers and dispatchers included.
    problems = _omit_kinds(_omit_agent("zz-writer", None))
    assert len(problems) == 1
    assert "every tool" in problems[0].detail and "no tools: line" in problems[0].detail
    # A blank `tools:` value inherits the same way.
    assert len(_omit_kinds(_omit_agent("zz-blank", ""))) == 1


def test_omit_quoted_true_is_the_same_switch():
    for literal in ('"true"', "'true'", "True", ' "TRUE" '):
        assert _omit_kinds(_omit_agent("zz-writer", "Read, Write", omit_literal=literal)), literal


def test_omit_tool_name_match_respects_word_boundaries():
    # Paired recovery: read-only tools whose names merely CONTAIN a forbidden one are fine.
    assert _omit_kinds(_omit_agent("zz-reader", "Read, Grep, Glob, Bash, TaskOutput, TaskStop")) == []
    assert _omit_kinds(_omit_agent("zz-reader", "Read, mcp__x__AgentList")) == []


def test_omit_false_or_absent_is_never_flagged_whatever_the_tools():
    assert _omit_kinds(_omit_agent("zz-writer", "Read, Write, Agent", omit_literal="false")) == []
    assert _omit_kinds(_omit_agent("zz-writer", None, omit=False)) == []


def test_quoted_omit_true_is_also_held_to_the_secrets_line_and_memory_report():
    # The three omit-aware checks share one switch: a quoted value cannot dodge any of them.
    quoted = _omit_text("gtm-drafter", secrets=False)
    quoted = (quoted[0], quoted[1].replace("omitClaudeMd: true", 'omitClaudeMd: "true"'))
    assert [p.kind for p in sar.check_consistency(GOOD_CONTRACT, [quoted], _ISOLATED)
            if p.kind == "omit-missing-secrets-line"]
    assert [p.kind for p in sar.check_memory_index_seats([quoted])] == ["omit-missing-memory-index"]


def test_omit_on_keep_list_agent_is_flagged_even_without_writer_tools():
    assert _omit_kinds(_omit_agent("plan-reviewer", "Read, Grep, Glob, Bash"))


def test_writer_without_omit_is_clean():
    assert _omit_kinds(_omit_agent("zz-writer", "Read, Edit, Write", omit=False)) == []


# --- check 12: omit-missing-secrets-line (P4 targeted check, 2026-10-14) ------
# With `omitClaudeMd: true` the contract's secrets rules are not loaded, so each
# omit agent carries OMIT_SECRETS_LINE in its own body. The pre-commit ratchet
# blocks on every problem check_consistency returns, so this check is what keeps
# the 34 identical lines from being dropped, reworded or never added.


def _omit_text(name, *, secrets=True, memory=False, omit=True, tools="Read, Grep, Glob"):
    """An agent def whose secrets line / project-memory pointer are controllable."""
    fm = f"---\nname: {name}\ndescription: x\nmodel: sonnet\ntools: {tools}\n"
    if omit:
        fm += "omitClaudeMd: true\n"
    body = "---\nOperates under `~/.claude/CLAUDE.md`.\n"
    if secrets:
        body += sar.OMIT_SECRETS_LINE + "\n"
    if memory:
        body += "0. The session's project memory index: ~/.claude/projects/<dir>/memory/MEMORY.md.\n"
    return (f"{name}.md", fm + body)


def _kinds_of(agent, kind):
    return [p for p in sar.check_consistency(GOOD_CONTRACT, [agent], _ISOLATED) if p.kind == kind]


def test_omit_agent_carrying_the_secrets_line_is_clean():
    assert _kinds_of(_omit_text("zz-reader"), "omit-missing-secrets-line") == []


def test_omit_agent_without_the_secrets_line_is_flagged():
    problems = _kinds_of(_omit_text("zz-reader", secrets=False), "omit-missing-secrets-line")
    assert len(problems) == 1
    assert "zz-reader.md" in problems[0].detail


def test_secrets_line_flag_clears_once_the_line_is_added():
    name, text = _omit_text("zz-reader", secrets=False)
    assert _kinds_of((name, text), "omit-missing-secrets-line")
    fixed = text + sar.OMIT_SECRETS_LINE + "\n"
    assert _kinds_of((name, fixed), "omit-missing-secrets-line") == []


def test_omit_agent_with_a_reworded_secrets_line_is_flagged():
    name, text = _omit_text("zz-reader")
    reworded = text.replace("never Read, cat or print", "avoid reading")
    assert reworded != text
    assert len(_kinds_of((name, reworded), "omit-missing-secrets-line")) == 1


def test_omit_agent_with_a_truncated_secrets_line_is_flagged():
    # Dropping the tail (the "never its value" clause) is the likeliest hand-edit.
    name, text = _omit_text("zz-reader")
    truncated = text.replace(", and report where a secret lives and its variable name, never its value.", ".")
    assert truncated != text
    assert len(_kinds_of((name, truncated), "omit-missing-secrets-line")) == 1


def test_omit_agent_with_a_rewrapped_secrets_line_is_clean():
    # Whitespace is collapsed before matching, so re-wrapping is not drift.
    name, text = _omit_text("zz-reader")
    wrapped = sar.OMIT_SECRETS_LINE.replace(", ", ",\n  ")
    rewrapped = text.replace(sar.OMIT_SECRETS_LINE, wrapped)
    assert rewrapped != text
    assert _kinds_of((name, rewrapped), "omit-missing-secrets-line") == []


def test_agent_that_keeps_claude_md_needs_no_secrets_line():
    # No omitClaudeMd => the client loads the contract's own secrets rules.
    agent = _omit_text("zz-reader", secrets=False, omit=False)
    assert _kinds_of(agent, "omit-missing-secrets-line") == []


def _live_agents():
    real_claude = os.path.join(os.path.expanduser("~"), ".claude")
    if not os.path.isfile(os.path.join(real_claude, "CLAUDE.md")):
        pytest.skip("no live CLAUDE.md to validate")
    contract_text, agents = sar.load_docs(real_claude)
    if not agents:
        pytest.skip("no live agents/ to validate")
    return contract_text, agents


def test_live_omit_agents_all_carry_the_secrets_line():
    contract_text, agents = _live_agents()
    omit = [
        n
        for n, t in agents
        if sar.parse_frontmatter(t).get("omitClaudeMd", "").strip().lower() == "true"
    ]
    if not omit:
        pytest.skip("no omitClaudeMd agents in this runtime")
    flagged = [
        p for p in sar.check_consistency(contract_text, agents, _ISOLATED) if p.kind == "omit-missing-secrets-line"
    ]
    assert flagged == [], "omit agents lost the secrets line:\n" + "\n".join(
        p.format() for p in flagged
    )


# --- report-only: the project-memory pointer on the omit-mode seats -----------
# The same unit that omitted CLAUDE.md also dropped project memory for the
# agents, so the seats bound by approved operator facts carry a Read-FIRST item
# 0 that points at the index. A lost pointer is REPORTED (decision row), never
# blocked: check_memory_index_seats is deliberately outside check_consistency.


def test_seat_missing_its_memory_pointer_is_reported():
    problems = sar.check_memory_index_seats([_omit_text("gtm-drafter")])
    assert [p.kind for p in problems] == ["omit-missing-memory-index"]
    assert "gtm-drafter.md" in problems[0].detail


def test_seat_with_its_memory_pointer_is_not_reported():
    assert sar.check_memory_index_seats([_omit_text("gtm-drafter", memory=True)]) == []


def test_seat_that_keeps_claude_md_is_not_reported():
    # The client loads project memory itself when CLAUDE.md is not omitted.
    assert sar.check_memory_index_seats([_omit_text("gtm-drafter", omit=False)]) == []


def test_agent_outside_the_seat_set_is_not_reported():
    assert sar.check_memory_index_seats([_omit_text("zz-reader")]) == []


def test_memory_pointer_report_never_joins_the_blocking_check():
    # pre_commit_ratchet.check_roster_diff blocks a commit on EVERY problem
    # check_consistency returns, so the report must never appear there.
    agent = _omit_text("gtm-drafter")
    assert sar.check_memory_index_seats([agent])  # it is reported ...
    kinds = {p.kind for p in sar.check_consistency(GOOD_CONTRACT, [agent], _ISOLATED)}
    assert "omit-missing-memory-index" not in kinds  # ... but it never blocks


def test_main_reports_a_lost_memory_pointer_without_blocking(sandbox, clean_env, make_payload):
    _write_runtime(sandbox, agents=good_agents() + [_omit_text("gtm-drafter")])
    clean_env.setenv("CSA_ENFORCE", "1")  # even with enforcement ON the report is not a block
    rc, out = _run_main(clean_env, make_payload(tool_name="Stop", cwd=str(sandbox.home)))
    assert rc == 0
    assert out.strip() == ""
    rec = json.loads(sandbox.log_file.read_text().strip().splitlines()[-1])
    assert rec["decision"] == "clean"
    assert len(rec["report_only"]) == 1 and "gtm-drafter.md" in rec["report_only"][0]


def test_main_decision_row_has_no_report_field_once_the_pointer_is_back(
    sandbox, clean_env, make_payload
):
    _write_runtime(sandbox, agents=good_agents() + [_omit_text("gtm-drafter", memory=True)])
    rc, _ = _run_main(clean_env, make_payload(tool_name="Stop", cwd=str(sandbox.home)))
    assert rc == 0
    rec = json.loads(sandbox.log_file.read_text().strip().splitlines()[-1])
    assert rec["decision"] == "clean"
    assert "report_only" not in rec


def test_live_memory_index_seats_all_carry_their_pointer():
    _, agents = _live_agents()
    stems = {sar._agent_stem(n) for n, _ in agents}
    if not (sar.MEMORY_INDEX_SEATS & stems):
        pytest.skip("none of the memory-index seats exist in this runtime")
    # The set must not rot: a renamed or retired seat would silently stop being covered.
    assert sorted(sar.MEMORY_INDEX_SEATS - stems) == []
    gaps = sar.check_memory_index_seats(agents)
    assert gaps == [], "seats lost their project-memory pointer:\n" + "\n".join(
        p.format() for p in gaps
    )


# ===========================================================================
# check 10, slot-wildcard shape (context-prefix diet P1.2, 2026-10-21):
# `mcp__playwright-NN__*` in `tools:` is accepted only with that same NN's five
# denials in `disallowedTools`, judged against the pinned toolset of the pooled
# server version. The tool names below are written out literally (the 23 the
# live deferred tool list carried for @playwright/mcp 0.0.76, and the 18 the
# browser agents hold today), NOT read from the module under test, so a wrong
# constant in the checker cannot make these pass.
# ===========================================================================

_PINNED_23 = frozenset(
    {
        "browser_click",
        "browser_close",
        "browser_console_messages",
        "browser_drag",
        "browser_drop",
        "browser_evaluate",
        "browser_file_upload",
        "browser_fill_form",
        "browser_handle_dialog",
        "browser_hover",
        "browser_navigate",
        "browser_navigate_back",
        "browser_network_request",
        "browser_network_requests",
        "browser_press_key",
        "browser_resize",
        "browser_run_code_unsafe",
        "browser_select_option",
        "browser_snapshot",
        "browser_tabs",
        "browser_take_screenshot",
        "browser_type",
        "browser_wait_for",
    }
)
_FIVE_DENIED = (
    "browser_evaluate",
    "browser_run_code_unsafe",
    "browser_drag",
    "browser_drop",
    "browser_network_request",
)
_EIGHTEEN_GRANTED = _PINNED_23 - set(_FIVE_DENIED)
_CTX = sar.ToolsetContext(sar.ToolsetPin("0.0.76", _PINNED_23), "0.0.76", slot_sources=())


def _denials(slots, names=_FIVE_DENIED):
    return ", ".join(f"mcp__playwright-{n}__{t}" for n in slots for t in names)


def _wildcard_agent(slots=("01",), denials=None, extra_tools="Read, ToolSearch"):
    """A browser agent granted a wildcard per slot, with `denials` as its disallowedTools
    value (default: the five denials for every granted slot)."""
    tools = extra_tools + ", " + ", ".join(f"mcp__playwright-{n}__*" for n in slots)
    fm = f"tools: {tools}"
    value = _denials(slots) if denials is None else denials
    if value:
        fm += f"\ndisallowedTools: {value}"
    return good_agents() + [("browser-ops.md", _agent("browser-ops", extra_frontmatter=fm))]


def _grant_problems(agents, ctx=_CTX):
    return [
        p
        for p in sar.check_consistency(GOOD_CONTRACT, agents, ctx)
        if p.kind == "browser-grant-not-least-privilege"
    ]


def _grant_detail(agents, ctx=_CTX) -> str:
    return " | ".join(p.detail for p in _grant_problems(agents, ctx))


def test_pinned_set_minus_the_five_denials_is_the_eighteen_browser_ops_grants_today():
    # The literals above are the spec. Pin them to each other, to the checker's own
    # constants, and to what the live browser-ops.md really leaves slot 01 with, so a
    # drift in any of the four shows up here and not as a silent pass.
    assert len(_PINNED_23) == 23 and len(_EIGHTEEN_GRANTED) == 18
    assert _PINNED_23 - set(_FIVE_DENIED) == _EIGHTEEN_GRANTED
    assert sar._BROWSER_ALLOWED_TOOLS == _EIGHTEEN_GRANTED
    assert sar._BROWSER_DENIED_TOOLS == frozenset(_FIVE_DENIED)
    real = os.path.join(os.path.expanduser("~"), ".claude", "agents", "browser-ops.md")
    if not os.path.isfile(real):
        pytest.skip("no live browser-ops.md")
    granted = sar.parse_frontmatter_tools(open(real, encoding="utf-8").read())
    assert granted.error is None, granted.error
    prefix = "mcp__playwright-01__"
    wildcard = prefix + "*" in granted.tools
    enumerated = {t[len(prefix) :] for t in granted.tools if t.startswith(prefix) and not t.endswith("*")}
    denied = {t[len(prefix) :] for t in granted.disallowed if t.startswith(prefix)}
    # a wildcard grants the whole pinned set; either way slot 01's own denials come off
    effective = (_PINNED_23 if wildcard else enumerated) - denied
    assert effective == _EIGHTEEN_GRANTED


def test_valid_wildcard_shape_with_all_five_denials_per_slot_is_clean():
    # RED against the pre-change checker, which flagged every wildcard.
    agents = _wildcard_agent(slots=("01", "02", "06"))
    assert _grant_problems(agents) == []
    assert sar.check_consistency(GOOD_CONTRACT, agents, _CTX) == []


def test_old_enumerated_shape_still_passes_with_the_pin_in_place():
    tools = "Read, ToolSearch, " + ", ".join(
        f"mcp__playwright-01__{t}" for t in sorted(_EIGHTEEN_GRANTED)
    )
    agents = good_agents() + [
        ("browser-ops.md", _agent("browser-ops", extra_frontmatter=f"tools: {tools}"))
    ]
    assert sar.check_consistency(GOOD_CONTRACT, agents, _CTX) == []


def test_wildcard_without_any_disallowed_tools_fails_and_names_the_slot_and_every_gap():
    detail = _grant_detail(_wildcard_agent(slots=("03",), denials=""))
    assert "slot 03" in detail and "mcp__playwright-03__*" in detail
    for tool in _FIVE_DENIED:
        assert tool in detail


@pytest.mark.parametrize("missing", _FIVE_DENIED)
def test_wildcard_missing_exactly_one_of_the_five_denials_fails_naming_it(missing):
    names = tuple(t for t in _FIVE_DENIED if t != missing)
    detail = _grant_detail(_wildcard_agent(slots=("04",), denials=_denials(("04",), names)))
    assert f"does not deny {missing}" in detail and "slot 04" in detail


def test_denials_are_per_slot_a_denial_set_for_another_slot_does_not_cover_this_one():
    # wildcard on 01 and 02, but only slot 01 carries the denials: slot 02 is named, 01 is not
    agents = _wildcard_agent(slots=("01", "02"), denials=_denials(("01",)))
    detail = _grant_detail(agents)
    assert "slot 02" in detail and "slot 01" not in detail


def test_one_slot_with_wrong_denials_fails_only_that_slot_among_six():
    slots = tuple(f"{n:02d}" for n in range(1, 7))
    denials = (
        _denials(tuple(s for s in slots if s != "04")) + ", " + _denials(("04",), _FIVE_DENIED[:3])
    )
    detail = _grant_detail(_wildcard_agent(slots=slots, denials=denials))
    assert "slot 04" in detail
    assert not any(f"slot {s}" in detail for s in slots if s != "04")


def test_extra_denial_that_removes_an_allowed_tool_fails():
    # effective grant would be 17 tools, not the 18 the agent holds today
    denials = _denials(("01",)) + ", mcp__playwright-01__browser_click"
    detail = _grant_detail(_wildcard_agent(denials=denials))
    assert "denies browser_click" in detail and "must keep" in detail


def test_denial_naming_no_pinned_tool_fails():
    denials = _denials(("01",)) + ", mcp__playwright-01__browser_evalute"
    detail = _grant_detail(_wildcard_agent(denials=denials))
    assert "browser_evalute" in detail and "not in the pinned toolset" in detail


def test_unrelated_disallowed_tools_entries_do_not_disturb_a_valid_wildcard():
    denials = _denials(("01",)) + ", Write, mcp__stripe__charge"
    assert _grant_problems(_wildcard_agent(denials=denials)) == []


def test_new_tool_in_the_pinned_set_reaches_the_wildcard_and_fails_until_denied():
    # a 24th tool in the server version: the wildcard would grant it
    pin = sar.ToolsetPin("0.0.76", _PINNED_23 | {"browser_new_thing"})
    detail = _grant_detail(_wildcard_agent(), sar.ToolsetContext(pin, "0.0.76"))
    assert "gains browser_new_thing" in detail


def test_tool_missing_from_the_pinned_set_fails_the_effective_grant():
    pin = sar.ToolsetPin("0.0.76", _PINNED_23 - {"browser_hover"})
    detail = _grant_detail(_wildcard_agent(), sar.ToolsetContext(pin, "0.0.76"))
    assert "loses browser_hover" in detail


def test_toolset_version_mismatch_fails_and_names_the_repin_flag():
    ctx = sar.ToolsetContext(sar.ToolsetPin("0.0.76", _PINNED_23), "0.0.77")
    # a wildcard roster AND a roster with no browser agent at all
    for agents in (_wildcard_agent(), good_agents()):
        problems = _grant_problems(agents, ctx)
        assert len(problems) == 1, problems
        d = problems[0].detail
        assert "0.0.77" in d and "0.0.76" in d and "--repin-playwright-toolset" in d


def test_matching_version_raises_no_stale_pin_problem():
    assert _grant_problems(good_agents(), _CTX) == []


def test_wildcard_with_no_pin_file_fails_closed():
    detail = _grant_detail(_wildcard_agent(), sar.ToolsetContext(None, "0.0.76"))
    assert "playwright_toolset_pin.json" in detail and "missing or malformed" in detail


def test_wildcard_with_unreadable_server_version_fails_closed():
    ctx = sar.ToolsetContext(sar.ToolsetPin("0.0.76", _PINNED_23), None)
    assert "_DEFAULT_MCP_VERSION" in _grant_detail(_wildcard_agent(), ctx)


def test_no_pin_and_no_wildcard_is_not_a_problem():
    # enumerated and non-browser rosters never depend on the pin
    assert _grant_problems(good_agents(), sar.ToolsetContext(None, None)) == []


def test_wildcard_still_needs_toolsearch():
    agents = _wildcard_agent(extra_tools="Read")
    kinds = [p.kind for p in sar.check_consistency(GOOD_CONTRACT, agents, _CTX)]
    assert "deferred-tools-without-toolsearch" in kinds


@pytest.mark.parametrize(
    "grant",
    [
        "mcp__playwright__*",
        "mcp__playwright-adhoc__*",
        "mcp__playwright-auth__*",
        "mcp__playwright-123__*",
        "mcp__playwright-adhoc__browser_navigate",
        "mcp__playwright__browser_navigate",
        "mcp__playwright-01__browser_evaluate",
        "mcp__playwright-01__browser_run_code_unsafe",
    ],
)
def test_the_existing_forbidden_grants_still_fail_even_beside_a_valid_wildcard(grant):
    agents = _wildcard_agent(extra_tools=f"Read, ToolSearch, {grant}")
    assert _grant_problems(agents), grant


def test_wildcard_on_a_numbered_slot_is_not_reported_as_the_forbidden_wildcard():
    # the forbidden-wildcard reason names "wildcard / JS-eval / adhoc"; a verified slot wildcard must not
    assert "wildcard / JS-eval" not in _grant_detail(_wildcard_agent(slots=("01",), denials=""))


# --- M3: only the six real slots, 01..06 (pool re-ruled 12 -> 6, GH OtherApp #nnnn item 6) ---


def test_wildcard_accepts_every_one_of_the_six_real_slots():
    slots = tuple(f"{n:02d}" for n in range(1, 7))
    assert _grant_problems(_wildcard_agent(slots=slots)) == []
    assert _grant_problems(_wildcard_agent(slots=("06",))) == []


@pytest.mark.parametrize("slot", ["07", "12", "13", "00", "99", "1", "012", "100", "1a"])
def test_wildcard_on_anything_but_slots_01_to_06_is_the_forbidden_wildcard(slot):
    # RED against `\d{2}`, which took -13 / -00 / -99 as real slots and judged them; -07 and -12
    # are the retired slots (pool re-ruled 12 -> 6): RED against the old 01-12 pattern.
    detail = _grant_detail(_wildcard_agent(extra_tools=f"Read, ToolSearch, mcp__playwright-{slot}__*"))
    assert f"mcp__playwright-{slot}__*" in detail and "wildcard / JS-eval" in detail


@pytest.mark.parametrize("ghost", ["07", "13"])
def test_denials_for_a_slot_that_does_not_exist_do_not_cover_a_real_one(ghost):
    # the five denials are written for a retired/absent slot, the wildcard is on 01: slot 01 is still bare
    detail = _grant_detail(_wildcard_agent(slots=("01",), denials=_denials((ghost,))))
    assert "slot 01" in detail and "does not deny" in detail


@pytest.mark.parametrize(
    "glob", ["mcp__playwright-01__browser_*", "mcp__playwright-01__*x", "mcp__playwright-06__browser_n*"]
)
def test_a_narrower_glob_than_the_verified_wildcard_is_refused(glob):
    detail = _grant_detail(_wildcard_agent(extra_tools=f"Read, ToolSearch, {glob}"))
    assert "unrecognized playwright entry in tools" in detail and glob in detail


# --- exact-shape rule: every entry naming a playwright server is one of the two verified shapes ---

_BAD_FORMS = [
    '"mcp__playwright-01__*"',  # a quoted item INSIDE a comma string (HEAD flagged this; it must still be)
    "'mcp__playwright-01__*'",
    "mcp__playwright-01",  # the server name alone grants the whole server
    "mcp__playwright-06",
    "mcp__playwright-01__",  # no tool
    "mcp__Playwright-01__*",  # a different case is not one of ours
    "MCP__PLAYWRIGHT-01__BROWSER_CLICK",
    "mcp__playwright-01__browser-click",  # not a tool name
    "mcp__playwright-01__*__*",
]


@pytest.mark.parametrize("entry", _BAD_FORMS)
def test_a_playwright_entry_that_is_not_an_exact_slot_shape_is_refused_in_tools(entry):
    # RED against a checker that only reads the shapes it was written for: these were ignored
    # (a quoted item) or passed clean (a bare server name) and granted a whole server.
    agents = _yaml_block_agent([f"tools: Read, ToolSearch, {entry}"])
    problems = _grant_problems(agents)
    assert problems, entry
    assert "unrecognized playwright" in problems[0].detail


def test_a_quoted_wildcard_inside_a_comma_string_is_flagged_not_ignored():
    # the exact shape the review gave: HEAD flagged it, the first cut of this change did not
    agents = _yaml_block_agent(['tools: Read, ToolSearch, "mcp__playwright-01__*"'])
    problems = _grant_problems(agents)
    assert len(problems) == 1 and 'mcp__playwright-01__*"' in problems[0].detail


def test_a_bare_slot_server_name_does_not_pass_clean():
    agents = _yaml_block_agent(["tools: Read, ToolSearch, mcp__playwright-01"])
    problems = _grant_problems(agents)
    assert len(problems) == 1 and "'mcp__playwright-01'" in problems[0].detail


def test_a_bare_slot_server_name_alone_without_toolsearch_trips_check_9_too():
    agents = _yaml_block_agent(["tools: Read, mcp__playwright-01"])
    kinds = [p.kind for p in sar.check_consistency(GOOD_CONTRACT, agents, _CTX)]
    assert "deferred-tools-without-toolsearch" in kinds and "browser-grant-not-least-privilege" in kinds


def test_an_unrecognized_playwright_entry_in_disallowed_tools_is_refused_too():
    # a denial the checker cannot read is a denial it must not count
    bad = _denials(("01",)) + ", 'mcp__playwright-01__browser_drag'"
    problems = _grant_problems(_wildcard_agent(denials=bad))
    assert problems and "unrecognized playwright entry in disallowedTools" in problems[0].detail


@pytest.mark.parametrize(
    "entry", ["Read", "Write", "mcp__stripe__charge", "mcp__playwright-01__browser_click", "mcp__playwright-06__*"]
)
def test_exact_shapes_and_unrelated_entries_are_not_flagged_as_unrecognized(entry):
    agents = _yaml_block_agent([f"tools: Read, ToolSearch, {entry}"])
    assert "unrecognized playwright" not in " ".join(p.detail for p in _grant_problems(agents))


def test_the_forbidden_grants_are_named_once_not_also_as_unrecognized():
    agents = _yaml_block_agent(["tools: Read, ToolSearch, mcp__playwright__browser_navigate, mcp__playwright-adhoc__*"])
    detail = _grant_detail(agents)
    assert "bare-unpooled-server" in detail and "unrecognized playwright" not in detail


def test_the_unrecognized_entry_rule_covers_a_roster_with_no_pin_and_no_slot_sources():
    # the rule needs neither the pin nor the servers: it must fire with an all-unknown context
    agents = _yaml_block_agent(['tools: Read, ToolSearch, "mcp__playwright-01__*"'])
    problems = [
        p
        for p in sar.check_consistency(GOOD_CONTRACT, agents, sar.ToolsetContext(None, None, None))
        if p.kind == "browser-grant-not-least-privilege"
    ]
    assert problems and "unrecognized playwright" in problems[0].detail


# --- B2: tools / disallowedTools are read as YAML, not split as strings -----------


def _yaml_block_agent(tools_lines, disallowed_lines=(), name="browser-ops"):
    """An agent whose tools / disallowedTools are written as raw frontmatter lines."""
    fm = "\n".join([*tools_lines, *disallowed_lines])
    return good_agents() + [(f"{name}.md", _agent(name, extra_frontmatter=fm))]


def _block_denials(slots):
    return ["disallowedTools:", *[f"  - mcp__playwright-{n}__{t}" for n in slots for t in _FIVE_DENIED]]


def test_block_list_form_is_read_faithfully():
    ft = sar.parse_frontmatter_tools(
        _agent(
            "x",
            extra_frontmatter="tools:\n  - Read\n  - mcp__playwright-01__*\ndisallowedTools:\n  - Write",
        )
    )
    assert ft.error is None
    assert ft.tools == ("Read", "mcp__playwright-01__*") and ft.disallowed == ("Write",)


def test_block_list_wildcard_without_its_denials_is_flagged_not_invisible():
    # RED against the string splitter: a block list left `tools` reading as "" so check 10
    # never ran and this grant passed unnoticed.
    agents = _yaml_block_agent(
        ["tools:", "  - Read", "  - ToolSearch", "  - mcp__playwright-01__*"]
    )
    detail = _grant_detail(agents)
    assert "slot 01" in detail and "does not deny" in detail and "browser_evaluate" in detail


def test_block_list_valid_wildcard_with_its_denials_is_clean():
    agents = _yaml_block_agent(
        ["tools:", "  - Read", "  - ToolSearch", "  - mcp__playwright-01__*"], _block_denials(("01",))
    )
    assert sar.check_consistency(GOOD_CONTRACT, agents, _CTX) == []


def test_block_list_bare_unpooled_server_and_js_eval_are_still_flagged():
    agents = _yaml_block_agent(
        [
            "tools:",
            "  - Read",
            "  - ToolSearch",
            "  - mcp__playwright__browser_navigate",
            "  - mcp__playwright-02__browser_evaluate",
        ]
    )
    detail = _grant_detail(agents)
    assert "bare-unpooled-server" in detail and "mcp__playwright-02__browser_evaluate" in detail


def test_block_list_playwright_grant_without_toolsearch_is_check_9():
    agents = _yaml_block_agent(["tools:", "  - Read", "  - mcp__playwright-01__browser_navigate"])
    assert "deferred-tools-without-toolsearch" in [
        p.kind for p in sar.check_consistency(GOOD_CONTRACT, agents, _CTX)
    ]


def test_flow_list_form_is_read_faithfully():
    agents = _yaml_block_agent(
        ['tools: [Read, ToolSearch, "mcp__playwright-01__*"]'],
        ["disallowedTools: [" + ", ".join(f"mcp__playwright-01__{t}" for t in _FIVE_DENIED) + "]"],
    )
    assert sar.check_consistency(GOOD_CONTRACT, agents, _CTX) == []
    # and the same flow list with no denials is flagged
    assert _grant_problems(_yaml_block_agent(['tools: [Read, ToolSearch, "mcp__playwright-01__*"]']))


def test_inline_string_forms_are_read_faithfully():
    denials = "disallowedTools: " + ", ".join(f"mcp__playwright-01__{t}" for t in _FIVE_DENIED)
    quoted = _yaml_block_agent(['tools: "Read, ToolSearch, mcp__playwright-01__*"'], [denials])
    assert sar.check_consistency(GOOD_CONTRACT, quoted, _CTX) == []
    commented = _yaml_block_agent(["tools: Read, ToolSearch, mcp__playwright-01__*  # drive slot 1"], [denials])
    assert sar.check_consistency(GOOD_CONTRACT, commented, _CTX) == []
    folded = _yaml_block_agent(["tools: >", "  Read, ToolSearch,", "  mcp__playwright-01__*"], [denials])
    assert sar.check_consistency(GOOD_CONTRACT, folded, _CTX) == []
    # a wildcard hidden in a folded scalar is seen (the flat parser read this tools line as ">")
    assert _grant_problems(_yaml_block_agent(["tools: >", "  Read, ToolSearch,", "  mcp__playwright-01__*"]))


def test_commas_inside_parentheses_do_not_split_an_entry():
    assert sar._split_list("Agent(a, b), Read, ") == ["Agent(a, b)", "Read"]
    ft = sar.parse_frontmatter_tools(_agent("x", extra_frontmatter="tools: Agent(a, b), Read"))
    assert ft.tools == ("Agent(a, b)", "Read")


@pytest.mark.parametrize(
    "frontmatter",
    [
        "tools: [Read, mcp__playwright-01__*",  # unterminated flow list
        "tools: Read\ntools: Read, Bash",  # duplicate key: which one does the client read?
        "tools: [Read, 7]",  # not a string
        "tools: [Read, 'Bash, Grep']",  # several entries in one list item
        "tools: true",
        "tools: {a: b}",
        "disallowedTools: [1]",
        "tools: *",  # a YAML alias with no anchor
        "description: 'never closed",  # unrelated key, but the block is not YAML
    ],
)
def test_frontmatter_that_is_not_faithful_yaml_fails_closed(frontmatter):
    agents = good_agents() + [("odd.md", _agent("odd", extra_frontmatter=frontmatter))]
    problems = sar.check_consistency(GOOD_CONTRACT, agents, _ISOLATED)
    bad = [p for p in problems if p.kind == "frontmatter-unparsable"]
    assert len(bad) == 1 and "odd.md" in bad[0].detail, [p.format() for p in problems]


def test_unparsable_frontmatter_does_not_read_as_no_tools_for_an_omit_agent():
    # the unreadable grants must not quietly count as "holds nothing"
    agent = _omit_text("zz-reader", tools="[Read, Write")
    kinds = [p.kind for p in sar.check_consistency(GOOD_CONTRACT, [agent], _ISOLATED)]
    assert "frontmatter-unparsable" in kinds and "omit-on-writer" in kinds


def test_omit_on_writer_sees_a_writer_tool_in_a_block_list():
    agent = _omit_text("zz-reader", tools="\n  - Read\n  - Write")
    detail = " ".join(p.detail for p in _kinds_of(agent, "omit-on-writer"))
    assert "holds Write" in detail


def test_missing_pyyaml_fails_closed_once_instead_of_falling_back(monkeypatch):
    monkeypatch.setattr(sar, "_load_yaml", lambda: None)
    agents = _wildcard_agent(slots=("01",), denials="") + _yaml_block_agent(
        ["tools:", "  - Read", "  - mcp__playwright__*"], name="second"
    )
    problems = sar.check_consistency(GOOD_CONTRACT, agents, _CTX)
    missing = [p for p in problems if p.kind == "frontmatter-parser-unavailable"]
    assert len(missing) == 1 and "PyYAML" in missing[0].detail
    # not one unparsable-per-agent flood, and no string-splitting guess about the grants
    assert [p for p in problems if p.kind == "frontmatter-unparsable"] == []
    assert [p for p in problems if p.kind == "browser-grant-not-least-privilege"] == []


def test_missing_pyyaml_does_not_trip_a_roster_with_no_frontmatter_to_read(monkeypatch):
    monkeypatch.setattr(sar, "_load_yaml", lambda: None)
    problems = sar.check_consistency(GOOD_CONTRACT, [("stray.md", "No frontmatter.\n")], _ISOLATED)
    assert "frontmatter-parser-unavailable" not in [p.kind for p in problems]


# --- the pin file + the version constant, as parsed --------------------------


def test_parse_toolset_pin_accepts_the_documented_shape():
    text = json.dumps(
        {
            "mcp_version": "0.0.76",
            "tools": sorted(_PINNED_23),
            "pinned": "2026-10-21",
            "source": "x",
        }
    )
    pin = sar.parse_toolset_pin(text)
    assert pin == sar.ToolsetPin("0.0.76", _PINNED_23)


@pytest.mark.parametrize(
    "text",
    [
        "",
        "not json",
        "[]",
        json.dumps({"tools": ["browser_click"]}),
        json.dumps({"mcp_version": "", "tools": ["browser_click"]}),
        json.dumps({"mcp_version": "0.0.76", "tools": []}),
        json.dumps({"mcp_version": "0.0.76", "tools": "browser_click"}),
        json.dumps({"mcp_version": "0.0.76", "tools": ["click"]}),
        json.dumps({"mcp_version": "0.0.76", "tools": ["browser_click", 7]}),
    ],
)
def test_parse_toolset_pin_rejects_anything_malformed(text):
    assert sar.parse_toolset_pin(text) is None


def test_read_default_mcp_version_parses_the_constant_without_importing():
    src = 'import os\nraise SystemExit("imported!")\n_DEFAULT_MCP_VERSION = "1.2.3"\n'
    assert sar.read_default_mcp_version(src) == "1.2.3"
    assert sar.read_default_mcp_version('_DEFAULT_MCP_VERSION: str = "4.5.6"\n') == "4.5.6"


@pytest.mark.parametrize(
    "src",
    ["", "def (:", "_OTHER = '1'\n", "_DEFAULT_MCP_VERSION = 5\n", "_DEFAULT_MCP_VERSION = ''\n"],
)
def test_read_default_mcp_version_returns_none_when_unreadable(src):
    assert sar.read_default_mcp_version(src) is None


def test_live_pin_matches_the_live_server_version_and_the_checker_allowlist():
    # The intended state: the committed pin names the version the pool launches, and its
    # tool set is exactly the eighteen granted tools plus the five denied ones.
    real = os.path.join(os.path.expanduser("~"), ".claude")
    ctx = sar.load_toolset_context(real)
    assert ctx.pin is not None, "knowledge/playwright_toolset_pin.json is missing or malformed"
    assert ctx.default_version is not None, (
        "live-testing/browser_pool.py _DEFAULT_MCP_VERSION unreadable"
    )
    assert ctx.pin.mcp_version == ctx.default_version
    assert ctx.pin.tools == _PINNED_23


# --- re-pinning ---------------------------------------------------------------


def _pool_runtime(sandbox, version="0.0.76", pin=None):
    (sandbox.claude / "live-testing").mkdir(exist_ok=True)
    (sandbox.claude / "live-testing" / "browser_pool.py").write_text(
        f'_DEFAULT_MCP_VERSION = "{version}"\n'
    )
    if pin is not None:
        (sandbox.claude / "knowledge").mkdir(exist_ok=True)
        (sandbox.claude / "knowledge" / "playwright_toolset_pin.json").write_text(json.dumps(pin))
    return sandbox.claude


def test_repin_writes_the_pin_from_the_version_constant_and_reports_the_change(sandbox):
    root = _pool_runtime(
        sandbox,
        version="0.0.77",
        pin={"mcp_version": "0.0.76", "tools": sorted(_PINNED_23)},
    )
    names = sorted(_PINNED_23 | {"browser_find"})
    pin, report = sar.repin_playwright_toolset(str(root), names, "unit test", "2026-10-21")
    written = json.loads((root / "knowledge" / "playwright_toolset_pin.json").read_text())
    assert written == {
        "mcp_version": "0.0.77",
        "tools": names,
        "pinned": "2026-10-21",
        "source": "unit test",
    }
    assert pin == sar.ToolsetPin("0.0.77", frozenset(names))
    text = "\n".join(report)
    assert "mcp_version: 0.0.76 -> 0.0.77" in text and "added browser_find" in text
    # the pin records reality but does not approve it: the allowlist must be revisited
    assert "WARNING" in text and "gains browser_find" in text


def test_repin_clears_a_version_mismatch_when_the_tool_set_is_unchanged(sandbox):
    root = _pool_runtime(
        sandbox, version="0.0.77", pin={"mcp_version": "0.0.76", "tools": sorted(_PINNED_23)}
    )
    stale = sar.load_toolset_context(str(root))
    assert sar.stale_pin_problem(stale) is not None
    sar.repin_playwright_toolset(str(root), sorted(_PINNED_23), "unit test", "2026-10-21")
    fresh = sar.load_toolset_context(str(root))
    assert sar.stale_pin_problem(fresh) is None
    assert _grant_problems(_wildcard_agent(), fresh) == []


def test_repin_with_no_previous_pin_says_so_and_unchanged_repin_reports_unchanged(sandbox):
    root = _pool_runtime(sandbox)
    _, first = sar.repin_playwright_toolset(str(root), sorted(_PINNED_23), "s", "2026-10-21")
    assert "no valid previous pin" in "\n".join(first)
    _, again = sar.repin_playwright_toolset(str(root), sorted(_PINNED_23), "s", "2026-10-21")
    text = "\n".join(again)
    assert "mcp_version: unchanged (0.0.76)" in text and "tools: unchanged (23 tools)" in text
    assert "WARNING" not in text


def test_repin_accepts_prefixed_names_and_dedupes(sandbox):
    root = _pool_runtime(sandbox)
    pin, _ = sar.repin_playwright_toolset(
        str(root),
        ["mcp__playwright-01__browser_click", "browser_click", "browser_close"],
        "s",
        "2026-10-21",
    )
    assert pin.tools == frozenset({"browser_click", "browser_close"})


def test_repin_refuses_when_the_version_constant_is_unreadable_or_a_name_is_bad(sandbox):
    root = sandbox.claude
    with pytest.raises(ValueError, match="_DEFAULT_MCP_VERSION"):
        sar.repin_playwright_toolset(str(root), ["browser_click"], "s", "2026-10-21")
    _pool_runtime(sandbox)
    with pytest.raises(ValueError, match="not a playwright browser tool"):
        sar.repin_playwright_toolset(str(root), ["rm -rf"], "s", "2026-10-21")
    with pytest.raises(ValueError, match="no tool names"):
        sar.repin_playwright_toolset(str(root), [], "s", "2026-10-21")
    assert not (root / "knowledge" / "playwright_toolset_pin.json").exists()


def _transcript(
    path, slots, extra_for=None, other_first=True, version_records=(("user", "0.0.76"),)
):
    """A session transcript: a live deferred tool list, then `version_records`.

    Each version record is (top-level record type, version) and carries an npx slot
    entry naming `@playwright/mcp@<version>`, the way a tool result that read an
    .mcp.json does.
    """
    lines = []
    if other_first:
        lines.append(
            json.dumps(
                {"attachment": {"type": "deferred_tools_delta", "addedNames": ["mcp__other__x"]}}
            )
        )
    names = []
    for n in slots:
        tools = set(_PINNED_23)
        if extra_for == n:
            tools.add("browser_extra")
        names += [f"mcp__playwright-{n}__{t}" for t in sorted(tools)]
    names += ["mcp__playwright__browser_find"]  # the bare server is not a pooled slot: ignored
    lines.append(json.dumps({"attachment": {"type": "deferred_tools_delta", "addedNames": names}}))
    for rtype, version in version_records:
        lines.append(
            json.dumps(
                {
                    "type": rtype,
                    "message": f"playwright-01 npx -y @playwright/mcp@{version} --isolated.",
                }
            )
        )
    path.write_text("\n".join(lines) + "\n")
    return path


def test_tools_from_transcript_reads_the_numbered_slots_and_names_its_source(tmp_path):
    f = _transcript(tmp_path / "session.jsonl", ("01", "02", "03"))
    names, source = sar.tools_from_transcript(str(f), "0.0.76")
    assert names == sorted(_PINNED_23)
    assert "session.jsonl" in source and "line 2" in source and "3 numbered slots" in source
    # the provenance names the version evidence, not just the tool list
    assert "server version 0.0.76 named in a user record at line 3" in source


def test_tools_from_transcript_refuses_slots_that_disagree(tmp_path):
    f = _transcript(tmp_path / "s.jsonl", ("01", "02"), extra_for="02")
    with pytest.raises(ValueError, match="do not expose the same tools"):
        sar.tools_from_transcript(str(f), "0.0.76")


def test_tools_from_transcript_refuses_a_transcript_without_a_slot_list(tmp_path):
    f = tmp_path / "s.jsonl"
    f.write_text(json.dumps({"attachment": {"type": "other"}}) + "\nnot json\n")
    with pytest.raises(ValueError, match="no deferred_tools_delta"):
        sar.tools_from_transcript(str(f), "0.0.76")


def test_tools_from_transcript_requires_the_server_version_to_be_named(tmp_path):
    # RED against the old reader, which pinned any tool list whatever version produced it.
    f = _transcript(tmp_path / "s.jsonl", ("01",), version_records=())
    with pytest.raises(ValueError, match="never names the @playwright/mcp server version"):
        sar.tools_from_transcript(str(f), "0.0.76")


@pytest.mark.parametrize("rtype", ["assistant", "api-request-blob", "queue-operation"])
def test_a_version_named_only_in_a_record_the_model_wrote_is_not_evidence(tmp_path, rtype):
    f = _transcript(tmp_path / "s.jsonl", ("01",), version_records=((rtype, "0.0.76"),))
    with pytest.raises(ValueError, match="never names the @playwright/mcp server version"):
        sar.tools_from_transcript(str(f), "0.0.76")


@pytest.mark.parametrize("rtype", ["user", "attachment", "system"])
def test_a_version_named_in_a_user_attachment_or_system_record_is_evidence(tmp_path, rtype):
    f = _transcript(tmp_path / "s.jsonl", ("01",), version_records=((rtype, "0.0.76"),))
    names, source = sar.tools_from_transcript(str(f), "0.0.76")
    assert names == sorted(_PINNED_23) and f"named in a {rtype} record" in source


def test_a_transcript_naming_a_different_version_is_refused(tmp_path):
    f = _transcript(tmp_path / "s.jsonl", ("01",), version_records=(("user", "0.0.75"),))
    with pytest.raises(ValueError, match="not the pooled server version 0.0.76"):
        sar.tools_from_transcript(str(f), "0.0.76")


def test_a_transcript_naming_two_versions_is_ambiguous_and_refused(tmp_path):
    f = _transcript(
        tmp_path / "s.jsonl", ("01",), version_records=(("user", "0.0.76"), ("user", "0.0.77"))
    )
    with pytest.raises(ValueError, match="ambiguous"):
        sar.tools_from_transcript(str(f), "0.0.76")


# --- the command line -----------------------------------------------------------


def _slot_servers_json(version="0.0.76", extra_args=(), names=None, command="npx"):
    """An .mcp.json text: the six pool slots (or `names`), the way the pool writes them."""
    names = names or [f"playwright-{n:02d}" for n in range(1, 7)]
    servers = {
        name: {"command": command, "args": ["-y", f"@playwright/mcp@{version}", "--isolated", *extra_args]}
        for name in names
    }
    servers["quickbooks"] = {"command": "node", "args": ["qb.js"]}
    return json.dumps({"mcpServers": servers})


def _write_slot_repo(sandbox, version="0.0.76", mcp_text=None, slug="proj"):
    """A registered repo under the sandbox HOME with an .mcp.json, plus the registry naming it
    by a `~/...` root (expanded against the sandbox HOME, as the real registry's roots are)."""
    repo = sandbox.home / slug
    repo.mkdir(exist_ok=True)
    (repo / ".mcp.json").write_text(mcp_text if mcp_text is not None else _slot_servers_json(version))
    (sandbox.claude / "knowledge").mkdir(exist_ok=True)
    (sandbox.claude / "knowledge" / "repo_registry.json").write_text(
        json.dumps({"schema_version": 1, "repos": {slug: {"root": f"~/{slug}"}}})
    )
    return repo


def _cli_runtime(sandbox, agents, version="0.0.76", pin_tools=_PINNED_23):
    """A consistent sandbox runtime: contract, agents, the version constant, the pin (0.0.76),
    and one registered repo whose slot servers run `version` (what the pool would have written
    for the constant)."""
    _write_runtime(sandbox, agents=agents)
    _pool_runtime(
        sandbox, version=version, pin={"mcp_version": "0.0.76", "tools": sorted(pin_tools)}
    )
    _write_slot_repo(sandbox, version)
    return sandbox.claude


def test_cli_check_is_clean_exit_zero_on_a_consistent_runtime(sandbox, clean_env, capsys):
    _cli_runtime(sandbox, good_agents())
    assert sar.cli(["--check"]) == 0
    assert "clean" in capsys.readouterr().out


def test_cli_check_prints_each_problem_and_exits_one(sandbox, clean_env, capsys):
    _cli_runtime(sandbox, _wildcard_agent(denials=""))
    assert sar.cli(["--check"]) == 1
    out = capsys.readouterr().out
    assert "[browser-grant-not-least-privilege]" in out and "slot 01" in out and "1 problem" in out


def test_cli_check_with_agents_dir_validates_a_scratch_copy_not_the_live_agents(
    sandbox, clean_env, capsys, tmp_path
):
    _cli_runtime(sandbox, good_agents())  # the runtime's own agents are clean
    scratch = tmp_path / "agents_scratch"
    scratch.mkdir()
    for name, text in _wildcard_agent(denials=""):
        (scratch / name).write_text(text)
    assert sar.cli(["--check", "--agents-dir", str(scratch)]) == 1
    capsys.readouterr()
    # swap in the valid shape: passes
    for name, text in _wildcard_agent():
        (scratch / name).write_text(text)
    assert sar.cli(["--check", "--agents-dir", str(scratch)]) == 0


def test_cli_check_fails_on_a_stale_pin_and_recovers_after_repin(sandbox, clean_env, capsys, tmp_path):
    _cli_runtime(sandbox, good_agents(), version="0.0.77")
    assert sar.cli(["--check"]) == 1
    assert "--repin-playwright-toolset" in capsys.readouterr().out
    f = _transcript(tmp_path / "t.jsonl", ("01", "02"), version_records=(("user", "0.0.77"),))
    assert sar.cli(["--repin-playwright-toolset", "--from-transcript", str(f)]) == 0
    capsys.readouterr()
    assert sar.cli(["--check"]) == 0


def test_cli_repin_from_transcript(sandbox, clean_env, capsys, tmp_path):
    _cli_runtime(sandbox, good_agents(), version="0.0.77")
    f = _transcript(tmp_path / "t.jsonl", ("01", "02"), version_records=(("user", "0.0.77"),))
    assert sar.cli(["--repin-playwright-toolset", "--from-transcript", str(f)]) == 0
    out = capsys.readouterr().out
    assert "mcp_version: 0.0.76 -> 0.0.77" in out
    pin = json.loads((sandbox.claude / "knowledge" / "playwright_toolset_pin.json").read_text())
    assert pin["mcp_version"] == "0.0.77" and "t.jsonl" in pin["source"]
    assert "server version 0.0.77 named in a user record" in pin["source"]


def test_cli_repin_from_transcript_refuses_a_transcript_that_names_another_version(
    sandbox, clean_env, capsys, tmp_path
):
    _cli_runtime(sandbox, good_agents(), version="0.0.77")
    before = (sandbox.claude / "knowledge" / "playwright_toolset_pin.json").read_text()
    f = _transcript(tmp_path / "old.jsonl", ("01",), version_records=(("user", "0.0.76"),))
    assert sar.cli(["--repin-playwright-toolset", "--from-transcript", str(f)]) == 1
    assert "not the pooled server version 0.0.77" in capsys.readouterr().err
    assert (sandbox.claude / "knowledge" / "playwright_toolset_pin.json").read_text() == before


def test_cli_repin_with_tools_alone_is_refused_and_writes_nothing(sandbox, clean_env, capsys):
    # The pin is a write-gated file; names typed on the command line are caller-supplied, NOT
    # evidence, and nothing could check them. RED against the old --tools mode, which wrote the pin.
    _cli_runtime(sandbox, good_agents())
    pin_file = sandbox.claude / "knowledge" / "playwright_toolset_pin.json"
    before = pin_file.read_text()
    with pytest.raises(SystemExit) as exc:
        sar.cli(["--repin-playwright-toolset", "--tools", ",".join(sorted(_PINNED_23))])
    assert exc.value.code == 2
    err = capsys.readouterr().err
    assert "needs --from-transcript" in err and "NOT evidence" in err
    assert pin_file.read_text() == before


def test_cli_repin_from_transcript_is_the_way_out_of_the_tools_only_refusal(
    sandbox, clean_env, capsys, tmp_path
):
    _cli_runtime(sandbox, good_agents(), version="0.0.77")
    f = _transcript(tmp_path / "t.jsonl", ("01",), version_records=(("user", "0.0.77"),))
    assert sar.cli(["--repin-playwright-toolset", "--from-transcript", str(f)]) == 0


def test_cli_repin_tools_may_only_cross_check_the_transcript_and_says_so_in_the_source(
    sandbox, clean_env, capsys, tmp_path
):
    _cli_runtime(sandbox, good_agents(), version="0.0.77")
    f = _transcript(tmp_path / "t.jsonl", ("01",), version_records=(("user", "0.0.77"),))
    argv = ["--repin-playwright-toolset", "--from-transcript", str(f)]
    assert sar.cli([*argv, "--tools", ",".join(sorted(_PINNED_23))]) == 0
    source = json.loads(
        (sandbox.claude / "knowledge" / "playwright_toolset_pin.json").read_text()
    )["source"]
    assert "--tools cross-check matched (caller-supplied, not evidence)" in source


def test_cli_repin_tools_that_disagree_with_the_transcript_refuse_the_pin(
    sandbox, clean_env, capsys, tmp_path
):
    _cli_runtime(sandbox, good_agents(), version="0.0.77")
    pin_file = sandbox.claude / "knowledge" / "playwright_toolset_pin.json"
    before = pin_file.read_text()
    f = _transcript(tmp_path / "t.jsonl", ("01",), version_records=(("user", "0.0.77"),))
    typed = ",".join(sorted(_PINNED_23 | {"browser_extra"}))
    assert sar.cli(["--repin-playwright-toolset", "--from-transcript", str(f), "--tools", typed]) == 1
    assert "does not match the transcript" in capsys.readouterr().err
    assert pin_file.read_text() == before


def test_cli_repin_source_flag_appends_a_note_and_never_replaces_the_provenance(
    sandbox, clean_env, capsys, tmp_path
):
    _cli_runtime(sandbox, good_agents(), version="0.0.77")
    f = _transcript(tmp_path / "t.jsonl", ("01",), version_records=(("user", "0.0.77"),))
    argv = ["--repin-playwright-toolset", "--from-transcript", str(f)]
    assert sar.cli([*argv, "--source", "verified live by the operator"]) == 0
    source = json.loads(
        (sandbox.claude / "knowledge" / "playwright_toolset_pin.json").read_text()
    )["source"]
    assert source.startswith("live deferred tool list:")
    assert source.endswith("caller note (not evidence): verified live by the operator")


def test_cli_does_not_accept_an_abbreviated_repin_flag(sandbox, clean_env, capsys):
    # the write gate's Bash arm recognizes the re-pin by its full name; argparse must not let
    # `--repin` stand in for it and slip past the ask
    _cli_runtime(sandbox, good_agents())
    with pytest.raises(SystemExit) as exc:
        sar.cli(["--repin", "--from-transcript", "x"])
    assert exc.value.code == 2


def test_cli_help_says_tools_is_caller_supplied_not_evidence_and_the_transcript_is_required(capsys):
    with pytest.raises(SystemExit) as exc:
        sar.cli(["--help"])
    assert exc.value.code == 0
    text = " ".join(capsys.readouterr().out.split())
    # argparse may break "CALLER-SUPPLIED" at its hyphen, so match the unbroken words
    assert "NOT EVIDENCE" in text and "CALLER-" in text
    assert "must also name" in text and "@playwright/mcp@<version>" in text
    assert "needs --from-transcript" in text and "write-gated" in text


def test_cli_repin_failure_exits_one_and_writes_nothing(sandbox, clean_env, capsys, tmp_path):
    _cli_runtime(sandbox, good_agents())
    before = (sandbox.claude / "knowledge" / "playwright_toolset_pin.json").read_text()
    f = tmp_path / "empty.jsonl"
    f.write_text("{}\n")
    assert sar.cli(["--repin-playwright-toolset", "--from-transcript", str(f)]) == 1
    assert "no deferred_tools_delta" in capsys.readouterr().err
    assert (sandbox.claude / "knowledge" / "playwright_toolset_pin.json").read_text() == before


@pytest.mark.parametrize(
    "argv",
    [
        ["--check", "--repin-playwright-toolset"],
        ["--agents-dir", "x"],
        ["--repin-playwright-toolset"],
        ["--repin-playwright-toolset", "--tools", "browser_click"],
        ["--repin-playwright-toolset", "--from-transcript", "f", "--agents-dir", "x"],
        ["--check", "--tools", "browser_click"],
    ],
)
def test_cli_rejects_incoherent_flag_combinations_with_usage_exit(sandbox, clean_env, argv):
    _cli_runtime(sandbox, good_agents())
    with pytest.raises(SystemExit) as exc:
        sar.cli(argv)
    assert exc.value.code == 2


def test_cli_with_no_arguments_is_still_the_stop_hook(
    sandbox, clean_env, make_payload, monkeypatch
):
    # no argv -> main(): reads the Stop event from stdin, always exits 0 even with drift
    _cli_runtime(sandbox, _wildcard_agent(denials=""))
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(make_payload())))
    assert sar.cli([]) == 0


def test_main_stop_hook_judges_wildcards_against_the_sandbox_pin(
    sandbox, clean_env, make_payload, monkeypatch
):
    _cli_runtime(sandbox, _wildcard_agent(denials=""))
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(make_payload())))
    assert sar.main() == 0
    rows = [
        json.loads(line)
        for line in open(_lib.LOG_FILE).read().splitlines()
        if '"sync_agent_rules"' in line
    ]
    assert rows[-1]["decision"] == "would-block"
    assert "browser-grant-not-least-privilege" in rows[-1]["kinds"]


# ===========================================================================
# B3: the CONFIGURED slot servers must run the pinned version, nothing wider.
# The pin records one @playwright/mcp version's tool set; the only thing that
# ties it to reality is reading the .mcp.json of every registered repo (plus
# the runtime's own) and checking each playwright-01..06 entry.
# ===========================================================================


def _registry_text(**roots):
    return json.dumps(
        {"schema_version": 1, "repos": {slug: {"root": str(root)} for slug, root in roots.items()}}
    )


def _repo_dir(tmp_path, slug, mcp_text):
    """A registered repo directory; `mcp_text` None leaves its .mcp.json absent."""
    repo = tmp_path / slug
    repo.mkdir(exist_ok=True)
    if mcp_text is not None:
        (repo / ".mcp.json").write_text(mcp_text)
    return repo


def _slot_ctx(tmp_path, registry_text, claude_name="claude"):
    claude = tmp_path / claude_name
    claude.mkdir(exist_ok=True)
    return sar.ToolsetContext(
        sar.ToolsetPin("0.0.76", _PINNED_23),
        "0.0.76",
        sar.build_slot_sources(registry_text, str(claude)),
    )


def _drift(tmp_path, registry_text, wildcard_in_use=True):
    ctx = _slot_ctx(tmp_path, registry_text)
    return sar.slot_server_problems(ctx, wildcard_in_use)


def test_slot_servers_at_the_pinned_version_in_every_registered_repo_are_clean(tmp_path):
    a = _repo_dir(tmp_path, "a", _slot_servers_json("0.0.76"))
    b = _repo_dir(tmp_path, "b", _slot_servers_json("0.0.76"))
    assert _drift(tmp_path, _registry_text(a=a, b=b)) == []


def test_one_slot_on_another_version_is_named_with_its_repo_file_and_version(tmp_path):
    servers = json.loads(_slot_servers_json("0.0.76"))
    servers["mcpServers"]["playwright-03"]["args"][1] = "@playwright/mcp@0.0.77"
    a = _repo_dir(tmp_path, "a", json.dumps(servers))
    problems = _drift(tmp_path, _registry_text(a=a))
    assert [p.kind for p in problems] == ["playwright-slot-server-drift"]
    d = problems[0].detail
    assert "registered repo 'a'" in d and str(a / ".mcp.json") in d
    assert "runs @playwright/mcp@0.0.77: playwright-03" in d
    assert "playwright-04" not in d and "0.0.76" in d  # only the odd slot; the pin is cited


def test_every_slot_on_a_wrong_version_is_listed_under_one_finding(tmp_path):
    a = _repo_dir(tmp_path, "a", _slot_servers_json("0.0.75"))
    d = _drift(tmp_path, _registry_text(a=a))[0].detail
    assert d.count("runs @playwright/mcp@0.0.75") == 1
    assert "playwright-01" in d and "playwright-06" in d


@pytest.mark.parametrize("spec", ["@playwright/mcp", "@playwright/mcp@"])
def test_an_unpinned_slot_server_is_a_finding(tmp_path, spec):
    servers = json.loads(_slot_servers_json("0.0.76"))
    servers["mcpServers"]["playwright-05"]["args"][1] = spec
    a = _repo_dir(tmp_path, "a", json.dumps(servers))
    d = _drift(tmp_path, _registry_text(a=a))[0].detail
    assert "unpinned" in d and "playwright-05" in d


def test_a_dist_tag_is_not_a_version(tmp_path):
    a = _repo_dir(tmp_path, "a", _slot_servers_json("latest"))
    assert "runs @playwright/mcp@latest" in _drift(tmp_path, _registry_text(a=a))[0].detail


@pytest.mark.parametrize(
    "extra",
    [("--caps", "vision"), ("--caps=vision",), ("--config", "/tmp/x.json"), ("--config=/tmp/x.json",)],
)
def test_a_slot_server_that_widens_its_tools_is_a_finding(tmp_path, extra):
    a = _repo_dir(tmp_path, "a", _slot_servers_json("0.0.76", extra_args=extra))
    d = _drift(tmp_path, _registry_text(a=a))[0].detail
    assert "adds tools beyond the pinned set" in d and extra[0].split("=")[0] in d


def test_a_slot_server_that_widens_its_tools_through_the_environment_is_a_finding(tmp_path):
    servers = json.loads(_slot_servers_json("0.0.76"))
    servers["mcpServers"]["playwright-02"]["env"] = {"PLAYWRIGHT_MCP_CAPS": "vision"}
    a = _repo_dir(tmp_path, "a", json.dumps(servers))
    d = _drift(tmp_path, _registry_text(a=a))[0].detail
    assert "PLAYWRIGHT_MCP_CAPS" in d and "playwright-02" in d


def test_a_slot_that_does_not_launch_the_playwright_package_cannot_be_confirmed(tmp_path):
    servers = json.loads(_slot_servers_json("0.0.76"))
    servers["mcpServers"]["playwright-05"] = {"command": "node", "args": ["my_server.js"]}
    a = _repo_dir(tmp_path, "a", json.dumps(servers))
    d = _drift(tmp_path, _registry_text(a=a))[0].detail
    assert "does not launch @playwright/mcp" in d and "playwright-05" in d


def test_servers_that_are_not_two_digit_numbered_are_not_judged(tmp_path):
    # adhoc / auth / admin and a one- or three-digit name are other servers, not pool-numbered
    # ones; the grant rules cover them
    servers = json.loads(_slot_servers_json("0.0.76"))
    for name in (
        "playwright-adhoc",
        "playwright-auth",
        "playwright-1",
        "playwright-012",
        "playwright-admin-csa",
    ):
        servers["mcpServers"][name] = {"command": "npx", "args": ["@playwright/mcp@0.0.1"]}
    a = _repo_dir(tmp_path, "a", json.dumps(servers))
    assert _drift(tmp_path, _registry_text(a=a)) == []


def test_all_six_real_slots_are_judged_for_drift(tmp_path):
    # the real slots 01..06 each get the version / caps judgment, one at a time
    for n in range(1, 7):
        name = f"playwright-{n:02d}"
        servers = json.loads(_slot_servers_json("0.0.76"))
        servers["mcpServers"][name]["args"][1] = "@playwright/mcp@0.0.77"
        a = _repo_dir(tmp_path, f"a{n}", json.dumps(servers))
        problems = _drift(tmp_path, _registry_text(**{f"a{n}": a}))
        assert [p.kind for p in problems] == ["playwright-slot-server-drift"], name
        assert f"runs @playwright/mcp@0.0.77: {name}" in problems[0].detail


@pytest.mark.parametrize("retired", ["playwright-07", "playwright-12", "playwright-13", "playwright-00"])
def test_a_configured_numbered_server_outside_01_to_06_is_a_retired_slot_finding(tmp_path, retired):
    # The pool was re-ruled 12 -> 6 (GH OtherApp #nnnn item 6): a playwright-07 / -12 still in a
    # repo's .mcp.json is launched by the client and nothing leases or reaps it. Check 10b used
    # to skip it silently (RED against the first 12 -> 6 cut, which narrowed the server-name
    # regex together with the grant regex).
    servers = json.loads(_slot_servers_json("0.0.76"))
    servers["mcpServers"][retired] = {"command": "npx", "args": ["-y", "@playwright/mcp@0.0.76"]}
    a = _repo_dir(tmp_path, "a", json.dumps(servers))
    problems = _drift(tmp_path, _registry_text(a=a))
    assert [p.kind for p in problems] == ["retired-slot-server-configured"]
    d = problems[0].detail
    assert "registered repo 'a'" in d and str(a / ".mcp.json") in d and retired in d
    assert "playwright-03" not in d  # a real slot is never named as retired


def test_the_retired_slot_finding_lists_every_retired_server_once_per_source(tmp_path):
    servers = json.loads(
        _slot_servers_json("0.0.76", names=[f"playwright-{n:02d}" for n in range(1, 13)])
    )
    a = _repo_dir(tmp_path, "a", json.dumps(servers))
    problems = _drift(tmp_path, _registry_text(a=a))
    assert [p.kind for p in problems] == ["retired-slot-server-configured"]
    named = ", ".join(f"playwright-{n:02d}" for n in range(7, 13))
    # exactly the six retired names, once, and none of the real slots, in the "configures ..." clause
    assert f" configures {named}, which are not a pool slot" in problems[0].detail


def test_a_retired_slot_server_is_still_judged_for_drift_as_well(tmp_path):
    # judged "as before": a retired server on the wrong version / with --caps is drift too
    servers = json.loads(_slot_servers_json("0.0.76"))
    servers["mcpServers"]["playwright-07"] = {
        "command": "npx",
        "args": ["-y", "@playwright/mcp@0.0.77", "--caps", "vision"],
    }
    a = _repo_dir(tmp_path, "a", json.dumps(servers))
    problems = _drift(tmp_path, _registry_text(a=a))
    assert sorted(p.kind for p in problems) == [
        "playwright-slot-server-drift",
        "retired-slot-server-configured",
    ]
    drift = next(p for p in problems if p.kind == "playwright-slot-server-drift")
    assert "runs @playwright/mcp@0.0.77: playwright-07" in drift.detail
    assert "--caps" in drift.detail


def test_a_retired_slot_in_the_client_config_is_a_finding(tmp_path):
    cfg = _client_cfg(tmp_path, user={"playwright-09": _slot_entry()})
    problems = _client_drift(tmp_path, cfg)
    assert [p.kind for p in problems] == ["retired-slot-server-configured"]
    assert "user scope" in problems[0].detail and "playwright-09" in problems[0].detail


def test_the_retired_slot_finding_does_not_need_a_usable_pin(tmp_path):
    servers = json.loads(_slot_servers_json("0.0.76"))
    servers["mcpServers"]["playwright-07"] = {"command": "npx", "args": ["-y", "@playwright/mcp@0.0.76"]}
    a = _repo_dir(tmp_path, "a", json.dumps(servers))
    ctx = sar.ToolsetContext(None, "0.0.76", sar.build_slot_sources(_registry_text(a=a), str(tmp_path)))
    assert [p.kind for p in sar.slot_server_problems(ctx, False)] == ["retired-slot-server-configured"]


def test_the_retired_slot_finding_surfaces_through_check_consistency_for_every_roster(tmp_path):
    servers = json.loads(_slot_servers_json("0.0.76"))
    servers["mcpServers"]["playwright-12"] = {"command": "npx", "args": ["-y", "@playwright/mcp@0.0.76"]}
    a = _repo_dir(tmp_path, "a", json.dumps(servers))
    ctx = _slot_ctx(tmp_path, _registry_text(a=a))
    for agents in (_wildcard_agent(), good_agents()):
        kinds = [p.kind for p in sar.check_consistency(GOOD_CONTRACT, agents, ctx)]
        assert kinds == ["retired-slot-server-configured"], kinds


def test_a_registered_repo_directory_that_is_not_cloned_here_is_skipped_not_flagged(tmp_path):
    # RED against the first cut, which made a missing clone a finding: on a machine (or a
    # throwaway HOME, scripts/ci_layout.sh) that has not cloned a registered repo, EVERY runtime
    # commit would have been blocked by a repo it does not have.
    gone = tmp_path / "gone"  # never created
    ctx = _slot_ctx(tmp_path, _registry_text(gone=gone))
    assert ctx.slot_sources == ()
    assert sar.slot_server_problems(ctx, True) == []
    assert sar.check_consistency(GOOD_CONTRACT, _wildcard_agent(), ctx) == []


def test_a_registered_repo_without_an_mcp_json_is_skipped_not_flagged(tmp_path):
    a = _repo_dir(tmp_path, "a", None)
    ctx = _slot_ctx(tmp_path, _registry_text(a=a))
    assert ctx.slot_sources == ()
    assert sar.check_consistency(GOOD_CONTRACT, _wildcard_agent(), ctx) == []


def test_a_clone_that_appears_later_is_checked_from_then_on(tmp_path):
    # pairing for the two skips above: skipping is not forgetting, the next run reads the file
    reg = _registry_text(late=tmp_path / "late")
    assert _slot_ctx(tmp_path, reg).slot_sources == ()
    _repo_dir(tmp_path, "late", _slot_servers_json("0.0.77"))
    problems = _drift(tmp_path, reg)
    assert len(problems) == 1 and "registered repo 'late'" in problems[0].detail


def test_an_mcp_json_that_exists_but_cannot_be_read_is_still_a_finding(tmp_path):
    a = _repo_dir(tmp_path, "a", _slot_servers_json("0.0.76"))
    (a / ".mcp.json").chmod(0o000)
    try:
        if os.access(a / ".mcp.json", os.R_OK):
            pytest.skip("running as a user that ignores file modes")
        problems = _drift(tmp_path, _registry_text(a=a))
    finally:
        (a / ".mcp.json").chmod(0o644)
    assert len(problems) == 1 and "exists but is unreadable" in problems[0].detail


def test_a_mcp_json_that_is_a_directory_is_a_finding_not_a_skip(tmp_path):
    a = _repo_dir(tmp_path, "a", None)
    (a / ".mcp.json").mkdir()
    problems = _drift(tmp_path, _registry_text(a=a))
    assert len(problems) == 1 and "exists but is unreadable" in problems[0].detail


@pytest.mark.parametrize(
    "text, fragment",
    [
        ("{not json", "is not valid JSON"),
        ("", "is not valid JSON"),
        ("[]", "top level is not a JSON object"),
        ('{"mcpServers": []}', "'mcpServers' is not a JSON object"),
    ],
)
def test_an_unreadable_mcp_json_is_a_finding(tmp_path, text, fragment):
    a = _repo_dir(tmp_path, "a", text)
    assert fragment in _drift(tmp_path, _registry_text(a=a))[0].detail


def test_a_file_with_no_servers_at_all_is_not_a_finding(tmp_path):
    a = _repo_dir(tmp_path, "a", "{}")
    assert _drift(tmp_path, _registry_text(a=a)) == []


def test_a_registry_entry_with_no_root_is_a_finding(tmp_path):
    reg = json.dumps({"repos": {"odd": {"nope": 1}}})
    problems = _drift(tmp_path, reg)
    assert len(problems) == 1 and "no 'root'" in problems[0].detail


@pytest.mark.parametrize("registry", [None, "", "{bad", "[]", '{"repos": 3}'])
def test_an_unreadable_registry_is_a_finding_only_while_a_slot_wildcard_depends_on_it(
    tmp_path, registry
):
    ctx = _slot_ctx(tmp_path, registry)
    assert ctx.slot_sources is None
    assert sar.slot_server_problems(ctx, False) == []
    problems = sar.slot_server_problems(ctx, True)
    assert len(problems) == 1 and problems[0].kind == "playwright-slot-server-drift"
    assert "could not be located" in problems[0].detail


def test_the_runtimes_own_mcp_json_is_checked_when_it_exists_and_ignored_when_it_does_not(tmp_path):
    a = _repo_dir(tmp_path, "a", _slot_servers_json("0.0.76"))
    assert _drift(tmp_path, _registry_text(a=a)) == []  # no <claude>/.mcp.json
    (tmp_path / "claude" / ".mcp.json").write_text(_slot_servers_json("0.0.74"))
    problems = _drift(tmp_path, _registry_text(a=a))
    assert len(problems) == 1 and problems[0].detail.startswith("runtime (")
    assert "@playwright/mcp@0.0.74" in problems[0].detail


def test_a_file_reachable_twice_is_reported_once(tmp_path):
    a = _repo_dir(tmp_path, "a", _slot_servers_json("0.0.74"))
    ctx = sar.ToolsetContext(
        sar.ToolsetPin("0.0.76", _PINNED_23),
        "0.0.76",
        sar.build_slot_sources(_registry_text(a=a, a2=a), str(a)),  # runtime dir == a registered repo
    )
    assert len(sar.slot_server_problems(ctx, True)) == 1


def test_registry_roots_are_expanded_against_home_like_the_other_registry_readers(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("HOME", str(tmp_path))
    _repo_dir(tmp_path, "proj", _slot_servers_json("0.0.77"))
    reg = json.dumps({"repos": {"proj": {"root": "~/proj"}}})
    problems = _drift(tmp_path, reg)
    assert len(problems) == 1 and "@playwright/mcp@0.0.77" in problems[0].detail


def test_slot_server_drift_surfaces_through_check_consistency_for_wildcard_and_other_rosters(
    tmp_path,
):
    a = _repo_dir(tmp_path, "a", _slot_servers_json("0.0.77"))
    ctx = _slot_ctx(tmp_path, _registry_text(a=a))
    for agents in (_wildcard_agent(), good_agents()):  # roster-wide, like the stale pin
        kinds = [p.kind for p in sar.check_consistency(GOOD_CONTRACT, agents, ctx)]
        assert kinds == ["playwright-slot-server-drift"], kinds


def test_clean_slot_servers_leave_a_wildcard_roster_clean(tmp_path):
    a = _repo_dir(tmp_path, "a", _slot_servers_json("0.0.76"))
    ctx = _slot_ctx(tmp_path, _registry_text(a=a))
    assert sar.check_consistency(GOOD_CONTRACT, _wildcard_agent(slots=("01", "06")), ctx) == []


def test_no_usable_pin_leaves_the_pin_message_to_say_so_and_adds_no_drift_noise(tmp_path):
    a = _repo_dir(tmp_path, "a", _slot_servers_json("0.0.77"))
    ctx = sar.ToolsetContext(None, "0.0.76", sar.build_slot_sources(_registry_text(a=a), str(tmp_path)))
    assert sar.slot_server_problems(ctx, True) == []


def test_the_two_argument_form_reads_the_runtime_root_it_is_pointed_at_not_the_machine(
    sandbox, monkeypatch
):
    # check_consistency() with no toolset context loads it from _RUNTIME_ROOT; a throwaway
    # HOME's runtime has the registry but not the repos, and that must be clean.
    _cli_runtime(sandbox, _wildcard_agent())
    (sandbox.claude / "knowledge" / "repo_registry.json").write_text(
        json.dumps({"repos": {"product": {"root": "~/Desktop/OtherApp"}}})
    )
    monkeypatch.setattr(sar, "_RUNTIME_ROOT", str(sandbox.claude))
    assert sar.check_consistency(GOOD_CONTRACT, _wildcard_agent()) == []


def test_load_toolset_context_reads_the_registered_repos_of_the_runtime_dir(sandbox):
    _cli_runtime(sandbox, good_agents())
    ctx = sar.load_toolset_context(str(sandbox.claude))
    assert ctx.pin is not None and ctx.default_version == "0.0.76"
    assert [s.label for s in ctx.slot_sources] == ["registered repo 'proj'"]
    assert ctx.slot_sources[0].path == str(sandbox.home / "proj" / ".mcp.json")


def test_cli_check_fails_on_a_slot_server_at_another_version_and_recovers(
    sandbox, clean_env, capsys
):
    _cli_runtime(sandbox, _wildcard_agent())
    assert sar.cli(["--check"]) == 0
    capsys.readouterr()
    _write_slot_repo(sandbox, mcp_text=_slot_servers_json("0.0.77"))
    assert sar.cli(["--check"]) == 1
    out = capsys.readouterr().out
    assert "[playwright-slot-server-drift]" in out and "@playwright/mcp@0.0.77" in out
    _write_slot_repo(sandbox, mcp_text=_slot_servers_json("0.0.76", extra_args=("--caps", "vision")))
    assert sar.cli(["--check"]) == 1
    assert "--caps" in capsys.readouterr().out
    _write_slot_repo(sandbox, version="0.0.76")
    assert sar.cli(["--check"]) == 0


def test_cli_check_skips_a_registered_repo_that_is_gone_and_catches_it_when_it_returns_wrong(
    sandbox, clean_env, capsys
):
    _cli_runtime(sandbox, _wildcard_agent())
    (sandbox.home / "proj" / ".mcp.json").unlink()  # cloned, no .mcp.json
    assert sar.cli(["--check"]) == 0
    (sandbox.home / "proj" / ".mcp.json").write_text(_slot_servers_json("0.0.76"))
    (sandbox.home / "proj").rename(sandbox.home / "moved")  # not cloned (at this path) at all
    assert sar.cli(["--check"]) == 0
    capsys.readouterr()
    (sandbox.home / "moved").rename(sandbox.home / "proj")
    (sandbox.home / "proj" / ".mcp.json").write_text(_slot_servers_json("0.0.77"))
    assert sar.cli(["--check"]) == 1
    assert "@playwright/mcp@0.0.77" in capsys.readouterr().out


def test_cli_check_under_a_throwaway_home_with_nothing_cloned_is_clean(sandbox, clean_env, capsys):
    # The scripts/ci_layout.sh shape: a fresh HOME, the machine's registry copied in (it names
    # ~/Desktop/OtherApp and friends), none of those repos cloned, no ~/.claude.json. A wildcard
    # roster must pass; a runtime commit must never need another repo to exist.
    _cli_runtime(sandbox, _wildcard_agent())
    (sandbox.claude / "knowledge" / "repo_registry.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "repos": {
                    "product": {"root": "~/Desktop/OtherApp"},
                    "exampleapp": {"root": "~/Desktop/ExampleApp"},
                },
            }
        )
    )
    assert not (sandbox.home / "Desktop").exists()
    assert sar.cli(["--check"]) == 0, capsys.readouterr().out
    # the two-argument form reads the same tree and agrees
    ctx = sar.load_toolset_context(str(sandbox.claude))
    assert ctx.slot_sources == ()
    assert sar.check_consistency(GOOD_CONTRACT, _wildcard_agent(), ctx) == []


def test_cli_check_with_a_wildcard_roster_and_no_registry_fails_closed(sandbox, clean_env, capsys):
    _cli_runtime(sandbox, _wildcard_agent())
    (sandbox.claude / "knowledge" / "repo_registry.json").unlink()
    assert sar.cli(["--check"]) == 1
    assert "could not be located" in capsys.readouterr().out


# ===========================================================================
# The client config (~/.claude.json): `claude mcp add -s user` writes mcpServers at its
# top level and `-s local` writes projects.<path>.mcpServers; neither is in any .mcp.json.
# ===========================================================================


def _client_cfg(tmp_path, user=None, local=None, name=".claude.json"):
    cfg = {"numStartups": 3, "someSecret": "never-printed"}
    if user is not None:
        cfg["mcpServers"] = user
    if local is not None:
        cfg["projects"] = {path: {"mcpServers": servers, "allowedTools": []} for path, servers in local.items()}
    f = tmp_path / name
    f.write_text(json.dumps(cfg))
    return f


def _slot_entry(version="0.0.76", extra=(), env=None):
    e = {"type": "stdio", "command": "npx", "args": ["-y", f"@playwright/mcp@{version}", "--isolated", *extra]}
    if env:
        e["env"] = env
    return e


def _client_drift(tmp_path, cfg_path):
    a = _repo_dir(tmp_path, "a", _slot_servers_json("0.0.76"))
    ctx = sar.ToolsetContext(
        sar.ToolsetPin("0.0.76", _PINNED_23),
        "0.0.76",
        sar.build_slot_sources(_registry_text(a=a), str(tmp_path / "claude"), str(cfg_path)),
    )
    return sar.slot_server_problems(ctx, True)


def test_a_local_scope_slot_server_with_caps_is_caught(tmp_path):
    # `claude mcp add -s local playwright-01 -- npx @playwright/mcp@0.0.76 --caps=storage`
    cfg = _client_cfg(tmp_path, local={"/Users/x/proj": {"playwright-01": _slot_entry(extra=("--caps=storage",))}})
    problems = _client_drift(tmp_path, cfg)
    assert len(problems) == 1
    d = problems[0].detail
    assert "local scope of project /Users/x/proj" in d and "--caps" in d and "playwright-01" in d


def test_a_user_scope_slot_server_on_another_version_is_caught(tmp_path):
    cfg = _client_cfg(tmp_path, user={"playwright-05": _slot_entry("0.0.80")})
    d = _client_drift(tmp_path, cfg)[0].detail
    assert "user scope" in d and "@playwright/mcp@0.0.80" in d and "playwright-05" in d


def test_a_user_scope_slot_server_without_a_version_is_caught(tmp_path):
    entry = _slot_entry()
    entry["args"][1] = "@playwright/mcp"
    d = _client_drift(tmp_path, _client_cfg(tmp_path, user={"playwright-02": entry}))[0].detail
    assert "unpinned" in d and "playwright-02" in d


def test_client_config_slot_servers_at_the_pinned_version_are_clean(tmp_path):
    cfg = _client_cfg(
        tmp_path,
        user={"playwright-01": _slot_entry()},
        local={"/p": {"playwright-02": _slot_entry()}, "/q": {"playwright-03": _slot_entry()}},
    )
    assert _client_drift(tmp_path, cfg) == []


def test_client_config_servers_that_are_not_numbered_slots_are_not_judged(tmp_path):
    cfg = _client_cfg(
        tmp_path,
        user={"playwright": _slot_entry("0.0.1"), "playwright-adhoc": _slot_entry("0.0.1"), "stripe": {"command": "x"}},
        local={"/p": {"quickbooks": {"command": "node", "args": ["qb.js"]}}},
    )
    assert _client_drift(tmp_path, cfg) == []


def test_an_env_widening_in_a_client_config_slot_server_is_named_without_its_value(tmp_path):
    cfg = _client_cfg(tmp_path, user={"playwright-04": _slot_entry(env={"PLAYWRIGHT_MCP_CAPS": "secret-ish-value"})})
    d = _client_drift(tmp_path, cfg)[0].detail
    assert "PLAYWRIGHT_MCP_CAPS" in d and "secret-ish-value" not in d and "never-printed" not in d


def test_an_absent_client_config_is_no_sources_and_no_finding(tmp_path):
    assert _client_drift(tmp_path, tmp_path / "nope.json") == []


@pytest.mark.parametrize("content, fragment", [("{not json", "is not valid JSON"), ("[]", "top level is not a JSON object")])
def test_a_client_config_that_exists_but_is_not_a_json_object_is_a_finding(tmp_path, content, fragment):
    f = tmp_path / ".claude.json"
    f.write_text(content)
    problems = _client_drift(tmp_path, f)
    assert len(problems) == 1 and fragment in problems[0].detail and "client config" in problems[0].detail


def test_a_client_config_with_malformed_server_scopes_is_a_finding(tmp_path):
    f = tmp_path / ".claude.json"
    f.write_text(json.dumps({"mcpServers": ["playwright-01"], "projects": {"/p": {"mcpServers": 3}}}))
    details = " | ".join(p.detail for p in _client_drift(tmp_path, f))
    assert "'mcpServers' is not a JSON object" in details


def test_a_client_config_with_non_object_projects_is_a_finding(tmp_path):
    f = tmp_path / ".claude.json"
    f.write_text(json.dumps({"projects": ["/p"]}))
    assert "'projects' is not a JSON object" in _client_drift(tmp_path, f)[0].detail


def test_the_client_config_is_read_only_and_never_modified(tmp_path):
    cfg = _client_cfg(tmp_path, user={"playwright-01": _slot_entry("0.0.99")})
    before = (cfg.read_bytes(), cfg.stat().st_mtime_ns)
    _client_drift(tmp_path, cfg)
    assert (cfg.read_bytes(), cfg.stat().st_mtime_ns) == before


def test_cli_check_reads_the_client_config_user_and_local_scopes(sandbox, clean_env, capsys, monkeypatch):
    _cli_runtime(sandbox, _wildcard_agent())
    cfg = sandbox.home / ".claude.json"
    monkeypatch.setattr(sar, "client_config_path", lambda: str(cfg))
    assert sar.cli(["--check"]) == 0
    capsys.readouterr()
    cfg.write_text(json.dumps({"projects": {"/p": {"mcpServers": {"playwright-01": _slot_entry(extra=("--caps=storage",))}}}}))
    assert sar.cli(["--check"]) == 1
    assert "--caps" in capsys.readouterr().out
    cfg.write_text(json.dumps({"mcpServers": {"playwright-01": _slot_entry()}}))
    assert sar.cli(["--check"]) == 0


# ===========================================================================
# M1: the pre-commit ratchet judges what the commit LANDS (staged, else HEAD),
# never the working tree.
# ===========================================================================

def _stale_pin_json():
    return json.dumps({"mcp_version": "0.0.99", "tools": sorted(_PINNED_23)})


def _good_pin_json():
    return json.dumps({"mcp_version": "0.0.76", "tools": sorted(_PINNED_23)})


def _rgit(repo, *args):
    return subprocess.run(
        ["git", "-C", str(repo), "-c", "user.email=t@example.com", "-c", "user.name=T", *args],
        capture_output=True,
        text=True,
        check=True,
    ).stdout


@pytest.fixture
def _ratchet_env(monkeypatch):
    for var in (pcr.SIZE_OVERRIDE_VAR, pcr.ESCAPE_HATCH_VAR, pcr.PURITY_ESCAPE_HATCH_VAR):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.delenv("CSA_DISABLE_HOOKS", raising=False)


def _toolset_repo(git_repo, monkeypatch, wildcard=True, pin=True):
    """A throwaway runtime repo, committed: contract, agents (one holding the slot-01 wildcard
    with its five denials), the version constant, a pin at that version, an empty registry."""
    (git_repo / "CLAUDE.md").write_text(GOOD_CONTRACT)
    (git_repo / "agents").mkdir()
    agents = _wildcard_agent(slots=("01",)) if wildcard else good_agents()
    for name, text in agents:
        (git_repo / "agents" / name).write_text(text)
    (git_repo / "live-testing").mkdir()
    (git_repo / "live-testing" / "browser_pool.py").write_text('_DEFAULT_MCP_VERSION = "0.0.76"\n')
    (git_repo / "knowledge").mkdir()
    (git_repo / "knowledge" / "repo_registry.json").write_text('{"schema_version": 1, "repos": {}}')
    # the commit carries its own (empty) relocation registry: the ratchet reads what the commit
    # lands and never the working-tree module, so a repo with none is a finding
    (git_repo / "hooks").mkdir()
    (git_repo / "hooks" / "claude_md_rule_net.py").write_text(_EMPTY_REGISTRY_SRC)
    if pin:
        (git_repo / "knowledge" / "playwright_toolset_pin.json").write_text(_good_pin_json())
    _rgit(git_repo, "add", "-A")
    _rgit(git_repo, "commit", "-q", "-m", "initial")
    monkeypatch.chdir(git_repo)
    return git_repo / "knowledge" / "playwright_toolset_pin.json"


def test_ratchet_judges_the_staged_pin_when_the_working_tree_holds_a_good_one(
    git_repo, monkeypatch, clean_env, _ratchet_env, capsys
):
    pin_file = _toolset_repo(git_repo, monkeypatch)
    pin_file.write_text(_stale_pin_json())
    _rgit(git_repo, "add", "knowledge/playwright_toolset_pin.json")
    pin_file.write_text(_good_pin_json())  # the working tree is fine; what is staged is not
    assert pcr.main() == 1
    err = capsys.readouterr().err
    assert "pins '0.0.99'" in err and "--repin-playwright-toolset" in err


def test_ratchet_passes_a_good_staged_pin_when_the_working_tree_holds_a_stale_one(
    git_repo, monkeypatch, clean_env, _ratchet_env, capsys
):
    pin_file = _toolset_repo(git_repo, monkeypatch)
    pin_file.write_text(json.dumps({**json.loads(_good_pin_json()), "pinned": "2026-10-22"}))
    _rgit(git_repo, "add", "knowledge/playwright_toolset_pin.json")
    pin_file.write_text(_stale_pin_json())  # a peer's unstaged write must not decide this commit
    assert pcr.main() == 0, capsys.readouterr().err


def test_ratchet_falls_back_to_head_when_the_pin_is_not_staged(
    git_repo, monkeypatch, clean_env, _ratchet_env, capsys
):
    pin_file = _toolset_repo(git_repo, monkeypatch)
    pin_file.write_text(_stale_pin_json())  # modified, NOT staged: HEAD's good pin is what lands
    (git_repo / "NOTES.md").write_text("unrelated\n")
    _rgit(git_repo, "add", "NOTES.md")
    assert pcr.main() == 0, capsys.readouterr().err


def test_ratchet_does_not_fall_back_to_head_for_a_pin_the_commit_deletes(
    git_repo, monkeypatch, clean_env, _ratchet_env, capsys
):
    _toolset_repo(git_repo, monkeypatch)
    _rgit(git_repo, "rm", "-q", "knowledge/playwright_toolset_pin.json")
    assert pcr.main() == 1
    assert "playwright_toolset_pin.json is missing or malformed" in capsys.readouterr().err


def test_ratchet_fails_closed_when_neither_the_index_nor_head_has_a_pin(
    git_repo, monkeypatch, clean_env, _ratchet_env, capsys
):
    _toolset_repo(git_repo, monkeypatch, pin=False)
    (git_repo / "knowledge" / "playwright_toolset_pin.json").write_text(_good_pin_json())  # untracked
    assert pcr.main() == 1  # the working tree has one; the commit does not
    assert "is missing or malformed" in capsys.readouterr().err


def test_ratchet_needs_no_pin_for_a_roster_without_slot_wildcards(
    git_repo, monkeypatch, clean_env, _ratchet_env, capsys
):
    _toolset_repo(git_repo, monkeypatch, wildcard=False, pin=False)
    (git_repo / "NOTES.md").write_text("x\n")
    _rgit(git_repo, "add", "NOTES.md")
    assert pcr.main() == 0, capsys.readouterr().err


def test_landing_blob_prefers_the_index_then_head_and_never_the_working_tree(
    git_repo, monkeypatch
):
    pin_file = _toolset_repo(git_repo, monkeypatch)
    rel = "knowledge/playwright_toolset_pin.json"
    pin_file.write_text("working tree only")
    assert pcr.landing_blob(str(git_repo), rel) == _good_pin_json()  # HEAD, not the disk
    pin_file.write_text("staged")
    _rgit(git_repo, "add", rel)
    pin_file.write_text("working tree again")
    assert pcr.landing_blob(str(git_repo), rel) == "staged"
    _rgit(git_repo, "rm", "-q", "-f", rel)
    assert pcr.landing_blob(str(git_repo), rel) is None  # deleted by the commit: gone, not HEAD's
    assert pcr.landing_blob(str(git_repo), "no/such/file") is None


def test_check_roster_diff_judges_the_toolset_it_is_given_not_the_live_tree():
    stale = sar.ToolsetContext(sar.ToolsetPin("0.0.76", _PINNED_23), "0.0.77", ())
    findings = pcr.check_roster_diff(GOOD_CONTRACT, _wildcard_agent(), stale)
    assert any("pin is stale" in f for f in findings)
    assert pcr.check_roster_diff(GOOD_CONTRACT, _wildcard_agent(), _CTX) == []


# ===========================================================================
# M2: the pin file is a HIGH-tier path for review.
# ===========================================================================


@pytest.mark.parametrize(
    "path",
    [
        "knowledge/playwright_toolset_pin.json",
        "/Users/x/.claude/knowledge/playwright_toolset_pin.json",
        "knowledge/Playwright_Toolset_Pin.JSON",
        "knowledge/../knowledge/playwright_toolset_pin.json",
    ],
)
def test_the_playwright_toolset_pin_is_a_high_tier_review_path(path):
    tier, _reason = rrt.classify([path])
    assert tier == rrt.HIGH


def test_a_sibling_knowledge_json_is_not_swept_into_high_by_accident():
    tier, _reason = rrt.classify(["knowledge/other_pin.json"])
    assert tier != rrt.HIGH


def test_the_pin_among_docs_still_forces_high():
    tier, _reason = rrt.classify(["docs/README.md", "knowledge/playwright_toolset_pin.json"])
    assert tier == rrt.HIGH


# ===========================================================================
# B2: the contract CORPUS. CLAUDE.md is a pointer index; the CSA_* names and
# scripts/*.sh helpers the roster cites live in the files its text was
# relocated into (claude_md_rule_net._RELOCATION_FILES). Checks 1, 6 and 7
# read CLAUDE.md + those files, supplied by a content provider.
# ===========================================================================

# A headings-only index: it names the two review agents and nothing else.
_INDEX_CONTRACT = "# Index\n\nAn Opus `plan-reviewer` and an Opus `code-reviewer` review.\n"
_RELOC = "knowledge/contract/07_git_discipline_hard_enforced.md"
_RELOC_TEXT = "## 7\n`CSA_ENFORCE=1` turns blocking on. Use `~/.claude/scripts/gh_issue.sh` to close.\n"


def _registry_src(*files):
    """The source of a claude_md_rule_net.py that declares exactly `files`."""
    return "_RELOCATION_FILES = (" + "".join(f"{f!r}, " for f in files) + ")\n"


def _corpus_agents():
    """Agents that cite a helper script and a CSA_* switch (what git-ops / board-steward do)."""
    roster = [a for a in good_agents() if a[0] != "git-ops.md"]
    roster.append(
        (
            "git-ops.md",
            _agent("git-ops", body="Close with `~/.claude/scripts/gh_issue.sh`; honor CSA_ENFORCE."),
        )
    )
    return roster


def _provider(files):
    """A provider over a dict; records every path asked for in `.asked`."""
    asked = []

    def provide(rel):
        asked.append(rel)
        return files.get(rel)

    provide.asked = asked
    return provide


def _corpus_kinds(problems):
    return sorted({p.kind for p in problems})


def test_script_and_env_var_named_only_in_a_relocation_file_are_not_drift():
    files = {sar.RULE_NET_REL: _registry_src(_RELOC), _RELOC: _RELOC_TEXT}
    problems = sar.check_consistency(_INDEX_CONTRACT, _corpus_agents(), _ISOLATED, _provider(files))
    assert problems == []


def test_the_same_citations_are_drift_when_no_file_of_the_corpus_names_them():
    # The pairing of the test above, and the pre-B2 behavior: CLAUDE.md alone cannot vouch for them.
    files = {sar.RULE_NET_REL: _registry_src(_RELOC), _RELOC: "## 7\nnothing relevant\n"}
    problems = sar.check_consistency(_INDEX_CONTRACT, _corpus_agents(), _ISOLATED, _provider(files))
    assert _corpus_kinds(problems) == ["env-var-drift", "script-path-drift"]
    assert any("scripts/gh_issue.sh" in p.detail for p in problems)


def test_citations_in_the_claude_md_text_itself_still_count():
    files = {sar.RULE_NET_REL: _registry_src(_RELOC), _RELOC: ""}
    contract = _INDEX_CONTRACT + "`CSA_ENFORCE`, `~/.claude/scripts/gh_issue.sh`\n"
    assert sar.check_consistency(contract, _corpus_agents(), _ISOLATED, _provider(files)) == []


def test_a_registered_relocation_file_that_cannot_be_read_is_a_finding_not_a_skip():
    other = "knowledge/contract/08_every_finding_is_an_issue.md"
    files = {sar.RULE_NET_REL: _registry_src(_RELOC, other), other: _RELOC_TEXT}  # _RELOC is missing
    problems = sar.check_consistency(_INDEX_CONTRACT, _corpus_agents(), _ISOLATED, _provider(files))
    assert _corpus_kinds(problems) == ["contract-corpus-file-missing"]  # the readable file still counts
    assert _RELOC in problems[0].detail


def test_a_relocation_file_that_exists_but_is_empty_is_present():
    files = {sar.RULE_NET_REL: _registry_src(_RELOC), _RELOC: ""}
    problems = sar.check_consistency(_INDEX_CONTRACT, good_agents(), _ISOLATED, _provider(files))
    assert problems == []


def test_a_registry_that_cannot_be_enumerated_is_a_finding(monkeypatch):
    monkeypatch.setitem(sys.modules, "claude_md_rule_net", None)  # `import` now raises ImportError
    problems = sar.check_consistency(
        _INDEX_CONTRACT, good_agents(), _ISOLATED, _provider({})  # no registry text either
    )
    assert _corpus_kinds(problems) == ["contract-corpus-unavailable"]
    assert "claude_md_rule_net" in problems[0].detail


def test_a_registry_that_is_not_a_sequence_of_paths_is_a_finding(monkeypatch):
    monkeypatch.setattr(rule_net, "_RELOCATION_FILES", "knowledge/contract/x.md")
    problems = sar.check_consistency(_INDEX_CONTRACT, good_agents(), _ISOLATED, _provider({}))
    assert _corpus_kinds(problems) == ["contract-corpus-unavailable"]


def test_the_registry_the_provider_supplies_wins_over_the_live_module(monkeypatch):
    # The ratchet's provider is staged-else-HEAD, so the registry is judged as it lands.
    monkeypatch.setattr(rule_net, "_RELOCATION_FILES", ("live-only.md",))
    provider = _provider({sar.RULE_NET_REL: _registry_src("landed.md"), "landed.md": "x"})
    assert sar.check_consistency(_INDEX_CONTRACT, good_agents(), _ISOLATED, provider) == []
    assert "landed.md" in provider.asked and "live-only.md" not in provider.asked


def test_a_registry_the_parse_cannot_read_is_a_finding_when_a_provider_was_supplied(monkeypatch):
    # RED against the old fallback: the module in the WORKING TREE was imported for a caller
    # that supplied its own content (the ratchet, judging a commit), so a commit was judged
    # against a registry it does not carry.
    monkeypatch.setattr(rule_net, "_RELOCATION_FILES", ("z.md",))
    dynamic = "_RELOCATION_FILES = tuple(['z.md'])\n"
    provider = _provider({sar.RULE_NET_REL: dynamic, "z.md": "x"})  # the live module would make z.md "present"
    problems = sar.check_consistency(_INDEX_CONTRACT, good_agents(), _ISOLATED, provider)
    assert _corpus_kinds(problems) == ["contract-corpus-unavailable"]
    assert "not imported for supplied content" in problems[0].detail
    assert "z.md" not in provider.asked  # the live module's list was never consulted


def test_a_supplied_provider_with_no_registry_text_at_all_is_a_finding_not_the_live_module(monkeypatch):
    monkeypatch.setattr(rule_net, "_RELOCATION_FILES", ())  # importing it would find an empty, clean registry
    problems = sar.check_consistency(_INDEX_CONTRACT, good_agents(), _ISOLATED, _provider({}))
    assert _corpus_kinds(problems) == ["contract-corpus-unavailable"]


def test_the_live_default_read_may_still_fall_back_to_the_live_module(monkeypatch):
    # the default (no provider supplied) judges the live tree, where the module IS the registry
    monkeypatch.setattr(rule_net, "_RELOCATION_FILES", ("z.md",))
    monkeypatch.setattr(sar, "file_content_provider", lambda root: (lambda rel: None if rel == "z.md" else ""))
    problems = sar.check_consistency(_INDEX_CONTRACT, good_agents(), _ISOLATED)
    assert _corpus_kinds(problems) == ["contract-corpus-file-missing"] and "z.md" in problems[0].detail


@pytest.mark.parametrize(
    "src,expected",
    [
        ('_RELOCATION_FILES = ("a.md", "b/c.md")', ("a.md", "b/c.md")),
        ('_RELOCATION_FILES = ["a.md"]', ("a.md",)),
        ('_RELOCATION_FILES: tuple = ("a.md",)', ("a.md",)),
        ("_RELOCATION_FILES = ()", ()),
        ("OTHER = ('a.md',)", None),  # not declared
        ("_RELOCATION_FILES = (1, 2)", None),  # not paths
        ('_RELOCATION_FILES = ("", "a.md")', None),  # an empty path
        ("_RELOCATION_FILES = tuple(x)", None),  # not a literal
        ("def broken(:", None),  # not Python
    ],
)
def test_read_relocation_files_parses_the_literal_and_nothing_else(src, expected):
    assert sar.read_relocation_files(src) == expected


def test_file_content_provider_reads_under_its_root(tmp_path):
    (tmp_path / "knowledge").mkdir()
    (tmp_path / "knowledge" / "a.md").write_text("alpha")
    (tmp_path / "knowledge" / "empty.md").write_text("")
    (tmp_path / "knowledge" / "dir.md").mkdir()
    provide = _REAL_FILE_PROVIDER(str(tmp_path))
    assert provide("knowledge/a.md") == "alpha"
    assert provide("knowledge/empty.md") == ""  # present, just empty
    assert provide("knowledge/missing.md") is None
    assert provide("knowledge/dir.md") is None


def _corpus_runtime(root, *, with_reloc=True, contract=_INDEX_CONTRACT, reloc_text=_RELOC_TEXT):
    """A runtime tree under `root`: index CLAUDE.md, agents, the registry module and one relocation file."""
    (root / "agents").mkdir(exist_ok=True)
    (root / "CLAUDE.md").write_text(contract)
    for name, text in _corpus_agents():
        (root / "agents" / name).write_text(text)
    (root / "hooks").mkdir(exist_ok=True)
    (root / "hooks" / "claude_md_rule_net.py").write_text(_registry_src(_RELOC))
    if with_reloc:
        (root / _RELOC).parent.mkdir(parents=True, exist_ok=True)
        (root / _RELOC).write_text(reloc_text)
    return root


def test_the_default_provider_reads_the_live_tree_under_the_runtime_root(tmp_path, monkeypatch):
    monkeypatch.setattr(sar, "file_content_provider", _REAL_FILE_PROVIDER)
    monkeypatch.setattr(sar, "_RUNTIME_ROOT", str(_corpus_runtime(tmp_path)))
    assert sar.check_consistency(_INDEX_CONTRACT, _corpus_agents(), _ISOLATED) == []
    (tmp_path / _RELOC).unlink()
    kinds = _corpus_kinds(sar.check_consistency(_INDEX_CONTRACT, _corpus_agents(), _ISOLATED))
    assert kinds == ["contract-corpus-file-missing", "env-var-drift", "script-path-drift"]


def test_run_check_reads_the_corpus_under_the_claude_dir_it_was_given(tmp_path, monkeypatch):
    monkeypatch.setattr(sar, "file_content_provider", _REAL_FILE_PROVIDER)
    _corpus_runtime(tmp_path)
    problems, _report = sar.run_check(str(tmp_path))
    assert problems == []
    (tmp_path / _RELOC).write_text("## 7\nnothing\n")
    problems, _report = sar.run_check(str(tmp_path))
    assert any(line.startswith("[script-path-drift]") for line in problems)


def test_main_judges_the_corpus_of_the_runtime_dir(sandbox, clean_env, make_payload, monkeypatch):
    monkeypatch.setattr(sar, "file_content_provider", _REAL_FILE_PROVIDER)
    _corpus_runtime(sandbox.claude)
    rc, out = _run_main(clean_env, make_payload(tool_name="Stop", cwd=str(sandbox.home)))
    rec = json.loads(sandbox.log_file.read_text().strip().splitlines()[-1])
    assert rc == 0 and out.strip() == "" and rec["decision"] == "clean"
    (sandbox.claude / _RELOC).unlink()  # recoverable by restoring it, as above
    rc, out = _run_main(clean_env, make_payload(tool_name="Stop", cwd=str(sandbox.home)))
    rec = json.loads(sandbox.log_file.read_text().strip().splitlines()[-1])
    assert rec["decision"] == "would-block" and "contract-corpus-file-missing" in rec["kinds"]
