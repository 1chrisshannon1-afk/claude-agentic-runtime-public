"""Tests for review_risk_tier — the advisory review-cost classifier.

Pure-function module, no filesystem/git/sandbox needed: classify() only
looks at path STRINGS. Every assertion here is about the tier a given
pathspec resolves to, and the asymmetry that governs it (HIGH always wins;
under-classifying toward TRIVIAL is the failure mode this suite exists to
catch — round-2 review found four real instances of exactly that).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import review_risk_tier as rrt


@pytest.fixture(autouse=True)
def _moderate_seat_live(monkeypatch):
    # Most tests below describe the live P2.2 mapping; the hold default is pinned
    # by test_moderate_seat_is_on_hold_by_default.
    monkeypatch.setenv("CSA_MODERATE_SEAT_LIVE", "1")


def test_moderate_seat_is_on_hold_by_default(monkeypatch):
    monkeypatch.delenv("CSA_MODERATE_SEAT_LIVE", raising=False)
    assert rrt.reviewer_of_record(rrt.MODERATE, False) == "code-reviewer"
    assert rrt.reviewer_of_record(rrt.MODERATE, None) == "code-reviewer"
    assert rrt.reviewer_of_record(rrt.MODERATE, True) == "trust-architect"

_HOOKS_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_SCRIPT = os.path.join(_HOOKS_DIR, "review_risk_tier.py")


def test_docs_only_is_trivial():
    tier, _ = rrt.classify(["docs/README.md", "docs/notes.rst"])
    assert tier == rrt.TRIVIAL


def test_lockfile_only_is_trivial():
    tier, _ = rrt.classify(["frontend/package-lock.json"])
    assert tier == rrt.TRIVIAL


def test_mixed_docs_and_lock_is_trivial():
    tier, _ = rrt.classify(["docs/README.md", "package-lock.json"])
    assert tier == rrt.TRIVIAL


def test_a_single_real_source_file_is_moderate():
    tier, _ = rrt.classify(["src/app/routes.py"])
    assert tier == rrt.MODERATE


def test_mixed_docs_and_real_code_is_moderate_not_trivial():
    tier, _ = rrt.classify(["docs/README.md", "src/app/routes.py"])
    assert tier == rrt.MODERATE


# ---------------------------------------------------------------------------
# Test-only changes: MODERATE, never TRIVIAL (round-2 finding 3 — a diff that
# only deletes assertions or adds a skip is exactly what review exists to
# catch; the first version of this module gave that shape the LEAST scrutiny).
# ---------------------------------------------------------------------------


def test_tests_only_is_moderate_not_trivial():
    tier, _ = rrt.classify(["src/tests/bar_test.py"])
    assert tier == rrt.MODERATE


def test_conftest_is_moderate_not_trivial():
    """conftest.py is test INFRASTRUCTURE -- weakening it can make an
    entire suite vacuous. Explicitly not eligible for a cheap pass (it is
    under hooks/tests/, which is exempt from the hooks/ HIGH rule, so this
    lands at MODERATE -- the point is it does NOT land at TRIVIAL)."""
    tier, _ = rrt.classify(["hooks/tests/conftest.py"])
    assert tier == rrt.MODERATE


def test_mixed_docs_and_tests_is_moderate_not_trivial():
    tier, _ = rrt.classify(["docs/README.md", "src/tests/test_foo.py"])
    assert tier == rrt.MODERATE


# ---------------------------------------------------------------------------
# HIGH: directory segments
# ---------------------------------------------------------------------------


def test_hooks_directory_is_high():
    tier, reason = rrt.classify(["hooks/precommit_review_gate.py"])
    assert tier == rrt.HIGH
    assert "hooks" in reason.lower()


def test_hooks_tests_subdirectory_is_moderate_not_high_when_test_shaped():
    """A test file UNDER hooks/tests/ only adds verification -- it does not
    inherit hooks/'s HIGH status from the directory-segment rule alone."""
    tier, _ = rrt.classify(["hooks/tests/test_foo.py"])
    assert tier == rrt.MODERATE


def test_agents_directory_is_high():
    """Round-2 finding 1: every agent PROMPT is executable policy in this
    runtime (browser-ops drives prod origins), not just the two reviewer
    files that were hardcoded before."""
    tier, reason = rrt.classify(["agents/browser-ops.md"])
    assert tier == rrt.HIGH
    assert "agents" in reason.lower()


def test_agents_implement_is_also_high():
    tier, _ = rrt.classify(["agents/implement.md"])
    assert tier == rrt.HIGH


def test_schedules_prompts_is_high():
    """A job prompt drives an UNATTENDED launchd session that dispatches agents
    and lands reviewed commits with nobody present -- executable policy, like
    an agent prompt. RED without the `schedules` segment (was `moderate`)."""
    tier, _ = rrt.classify(["schedules/prompts/issue_wheel.txt"])
    assert tier == rrt.HIGH
    # The reason string only echoes the input path, so assert the RULE
    # directly rather than the echo (an echo assertion would also pass for a
    # keyword or basename hit on a path that merely contains the word).
    assert "schedules" in rrt._HIGH_RISK_DIR_SEGMENTS


def test_schedules_plist_is_high():
    tier, _ = rrt.classify(["schedules/com.oversight.wheel.csa.plist"])
    assert tier == rrt.HIGH


def test_real_job_prompt_named_test_audit_is_high_not_a_test():
    """`schedules/prompts/test_audit.txt` is a REAL monthly job prompt whose
    name starts with `test_`. It is HIGH today only because the test-shaped
    pattern requires a `.py` suffix; pin it so a future broadening of
    `_TEST_PATTERNS` cannot silently demote a live prompt to MODERATE."""
    tier, _ = rrt.classify(["schedules/prompts/test_audit.txt"])
    assert tier == rrt.HIGH


def test_word_containing_schedules_is_not_high():
    """The segment rule is a whole-path-segment match, never a substring one —
    the module's central documented property, previously untested for every
    directory segment."""
    tier, _ = rrt.classify(["src/schedules_helper.py"])
    assert tier == rrt.MODERATE
    tier, _ = rrt.classify(["notes/my_schedules_notes.md"])
    assert tier == rrt.TRIVIAL


# ---------------------------------------------------------------------------
# HIGH: basenames
# ---------------------------------------------------------------------------


def test_settings_json_bare_relative_path_is_high():
    """Round-2 finding 13: the exact pathspec used to commit from ~/.claude's
    own root ('settings.json', no directory prefix) must match, not just the
    '.claude/settings.json' suffix form."""
    tier, _ = rrt.classify(["settings.json"])
    assert tier == rrt.HIGH


def test_settings_json_absolute_path_is_high():
    tier, _ = rrt.classify(["/Users/x/.claude/settings.json"])
    assert tier == rrt.HIGH


def test_claude_md_is_high():
    """Round-2 finding 1: the operating contract itself defines the review
    rules -- it must never be the thing a trivial-tier skip weakens."""
    tier, reason = rrt.classify(["CLAUDE.md"])
    assert tier == rrt.HIGH
    assert "claude.md" in reason.lower() or "risk-sensitive" in reason.lower()


def test_claude_md_case_insensitive():
    tier, _ = rrt.classify(["claude.md"])
    assert tier == rrt.HIGH


def test_firestore_rules_is_high():
    tier, _ = rrt.classify(["firestore.rules"])
    assert tier == rrt.HIGH


def test_allowlist_json_is_high():
    tier, _ = rrt.classify(["live-testing/allowlist.json"])
    assert tier == rrt.HIGH


# ---------------------------------------------------------------------------
# HIGH: rule files and the files a rule's text was relocated into (context-prefix
# diet B4, 2026-10-21). CLAUDE.md became a pointer index; moving the contract's
# text into knowledge/contract/ (and the product repo's rulebook into
# .claude/standards/ + departments/agent_rules/) must not lower its review tier.
# All of these are `.md`, so absent the rule every one would classify TRIVIAL.
# ---------------------------------------------------------------------------

_RELOCATED_RULE_PATHS = [
    # knowledge/contract/** -- relative, nested, absolute, bare directory
    "knowledge/contract/00_preamble.md",
    "knowledge/contract/10_review_cadence.md",
    "knowledge/contract/sub/deeper/x.md",
    "/Users/x/.claude/knowledge/contract/07_git_discipline_hard_enforced.md",
    "~/.claude/knowledge/contract/13_oversight_roster.md",
    "knowledge/contract",
    "knowledge/contract/",
    # knowledge/archive/** -- the phase 2 pruning archive (plan v2 section 3.2 item 1)
    "knowledge/archive/phase2_moved_2026-10-21.md",
    "knowledge/archive/sub/deeper/x.md",
    "/Users/x/.claude/knowledge/archive/phase2_moved_2026-10-21.md",
    "~/.claude/knowledge/archive/phase2_moved_2026-10-21.md",
    "knowledge/archive",
    "knowledge/archive/",
    # the single relocation files
    "knowledge/contract_history.md",
    "knowledge/oversight_roster.md",
    "knowledge/oversight_install.md",
    "knowledge/agent_registry_history.md",
    "docs/subsystems/review-ladder.md",
    "scripts/launchd_jobs.py",
    "schedules/launchd_jobs.json",
    "/Users/x/.claude/scripts/launchd_jobs.py",
    "/Users/x/.claude/schedules/launchd_jobs.json",
    "/Users/x/.claude/knowledge/oversight_roster.md",
    "/Users/x/.claude/docs/subsystems/review-ladder.md",
    # **/.claude/standards/** and **/departments/agent_rules/** (a product repo's rulebook)
    ".claude/standards/AGENT_COMMUNICATION_STANDARD.md",
    "/Users/x/Product/.claude/standards/ENGINEERING_OPERATING_RULES.md",
    "a/b/.claude/standards/sub/y.md",
    "departments/agent_rules/UNIVERSAL.md",
    "/Users/x/Product/departments/agent_rules/INDEX.md",
    "departments/agent_rules/sub/z.md",
    "/Users/x/Product/departments/agent_rules",
]


@pytest.mark.parametrize("path", _RELOCATED_RULE_PATHS)
def test_relocated_rule_text_keeps_the_rule_files_high_tier(path):
    tier, reason = rrt.classify([path])
    assert tier == rrt.HIGH, f"{path} -> {tier} ({reason})"


@pytest.mark.parametrize("path", _RELOCATED_RULE_PATHS)
def test_relocated_rule_text_forces_high_even_beside_trivial_paths(path):
    tier, _ = rrt.classify(["README.md", path, "package-lock.json"])
    assert tier == rrt.HIGH


@pytest.mark.parametrize("path", _RELOCATED_RULE_PATHS)
def test_relocated_rule_text_names_the_full_reviewer_not_the_cheap_one(path):
    """High names the full code-reviewer even when the trust-surface lookup said 'no'."""
    tier, _ = rrt.classify([path])
    assert rrt.reviewer_of_record(tier, trust_surface=False) == rrt.REVIEWER_HIGH


@pytest.mark.parametrize(
    "path",
    [
        "knowledge/contracts/x.md",  # lookalike directory
        "knowledge/contract_notes.md",  # lookalike file
        "knowledge/archives/x.md",  # lookalike directory
        "knowledge/archive_notes.md",  # lookalike file
        "docs/archive/x.md",  # not under knowledge/
        "archive/x.md",
        "plans/knowledge/archives/x.md",
        "knowledge/oversight_roster_draft.md",
        "docs/subsystems/review-ladder-notes.md",
        "docs/review-ladder.md",  # not under subsystems/
        "my_departments/agent_rules/x.md",
        "departments/agent_rules_old/x.md",
        "standards/x.md",  # not under .claude/
        "claude/standards/x.md",
        "docs/knowledge/contracts/x.md",
    ],
)
def test_relocated_rule_patterns_do_not_match_lookalikes(path):
    """Segment-run matching, not substring: a lookalike stays the docs-only TRIVIAL it is."""
    tier, _ = rrt.classify([path])
    assert tier == rrt.TRIVIAL, f"{path} -> {tier}"


def test_dotdot_traversal_cannot_hide_a_relocated_rule_file():
    tier, _ = rrt.classify(["docs/../knowledge/contract/00_preamble.md"])
    assert tier == rrt.HIGH


def test_the_phase2_archive_is_high_tier_and_a_lookalike_is_not():
    """RB1: text archived out of the binding corpus is reviewed like a rule file (full
    review, never a cheaper tier). PAIRED: a sibling that is not knowledge/archive stays the
    docs-only trivial tier, so the HIGH hit is the path rule and not a stray keyword."""
    tier, reason = rrt.classify(["knowledge/archive/phase2_moved_2026-10-21.md"])
    assert tier == rrt.HIGH, reason
    assert rrt.reviewer_of_record(tier, trust_surface=False) == rrt.REVIEWER_HIGH
    tier, _ = rrt.classify(["knowledge/archives/phase2_moved_2026-10-21.md"])
    assert tier == rrt.TRIVIAL
    tier, _ = rrt.classify(["docs/../knowledge/archive/phase2_moved_2026-10-21.md"])
    assert tier == rrt.HIGH
    tier, _ = rrt.classify(["Knowledge/Archive/Phase2_Moved_2026-10-21.md"])
    assert tier == rrt.HIGH


def test_case_cannot_hide_a_relocated_rule_file():
    tier, _ = rrt.classify(["Knowledge/Contract/00_Preamble.md", "DEPARTMENTS/AGENT_RULES/UNIVERSAL.md"])
    assert tier == rrt.HIGH


def test_the_playwright_toolset_pin_is_high_tier():
    tier, _ = rrt.classify(["knowledge/playwright_toolset_pin.json"])
    assert tier == rrt.HIGH


@pytest.mark.parametrize(
    "path",
    [
        "knowledge/repo_registry.json",
        "/Users/x/.claude/knowledge/repo_registry.json",
        "~/.claude/knowledge/Repo_Registry.JSON",
        "knowledge/../knowledge/repo_registry.json",
        "some/other/dir/repo_registry.json",
    ],
)
def test_the_repo_registry_is_high_tier(path):
    # RED before: a JSON file under knowledge/ with no risk keyword in its name classed `moderate`,
    # yet it decides which .mcp.json files the slot-server check reads and where ${REPO:slug} runs.
    tier, reason = rrt.classify([path])
    assert tier == rrt.HIGH, f"{path} -> {tier} ({reason})"
    assert rrt.reviewer_of_record(tier, trust_surface=False) == rrt.REVIEWER_HIGH


def test_the_repo_registry_forces_high_beside_docs_and_a_lockfile():
    tier, _ = rrt.classify(["README.md", "knowledge/repo_registry.json", "package-lock.json"])
    assert tier == rrt.HIGH


def test_a_registry_lookalike_is_not_swept_into_high():
    for path in ("knowledge/repo_registry_notes.md", "knowledge/repo_registry.json.bak", "docs/repo-registry.md"):
        tier, _ = rrt.classify([path])
        assert tier != rrt.HIGH, path


# ---------------------------------------------------------------------------
# HIGH: keywords
# ---------------------------------------------------------------------------


def test_pricing_keyword_is_high():
    tier, _ = rrt.classify(["backend/estimate_pricing/markup.py"])
    assert tier == rrt.HIGH


def test_auth_keyword_is_high():
    tier, _ = rrt.classify(["backend/auth/middleware.py"])
    assert tier == rrt.HIGH


def test_migration_keyword_is_high():
    tier, _ = rrt.classify(["backend/migrations/0042_add_column.sql"])
    assert tier == rrt.HIGH


def test_iam_is_no_longer_a_keyword_false_positive():
    """Round-2 finding 32: bare 'iam' as a substring matched 'diameter'.
    Removed; identity/access is still covered by auth/permission/credential/
    token/security."""
    tier, _ = rrt.classify(["backend/geometry/diameter_calc.py"])
    assert tier != rrt.HIGH


def test_high_wins_even_mixed_with_trivial_paths():
    """A single risky path must force HIGH regardless of how many trivial
    paths ride along in the same change -- under-classifying is the LEAK
    direction here."""
    tier, _ = rrt.classify(["docs/README.md", "package-lock.json", "hooks/pretooluse_bash.py"])
    assert tier == rrt.HIGH


# ---------------------------------------------------------------------------
# Doc-extension carve-out fixes (round-2 finding 2)
# ---------------------------------------------------------------------------


def test_requirements_txt_is_not_trivial():
    tier, _ = rrt.classify(["requirements.txt"])
    assert tier == rrt.MODERATE


def test_constraints_txt_is_not_trivial():
    tier, _ = rrt.classify(["constraints.txt"])
    assert tier == rrt.MODERATE


def test_cmakelists_txt_is_not_trivial():
    tier, _ = rrt.classify(["CMakeLists.txt"])
    assert tier == rrt.MODERATE


def test_plain_txt_doc_is_not_trivial_either():
    """`.txt` was dropped from the doc-extension list entirely -- a plain
    prose .txt file now floats to MODERATE too. Conservative on purpose:
    the manifest false-negative was the actual danger, and a stray .txt
    getting one extra review is a low-cost false positive by comparison."""
    tier, _ = rrt.classify(["notes/todo.txt"])
    assert tier == rrt.MODERATE


def test_html_template_is_not_trivial():
    tier, _ = rrt.classify(["marketing/website/templates/index.html"])
    assert tier == rrt.MODERATE


def test_html_outside_templates_is_still_trivial():
    tier, _ = rrt.classify(["docs/guide.html"])
    assert tier == rrt.TRIVIAL


# ---------------------------------------------------------------------------
# Path-traversal / normalization (round-2 finding 4)
# ---------------------------------------------------------------------------


def test_dotdot_traversal_cannot_defeat_the_hooks_segment_rule():
    tier, _ = rrt.classify(["hooks/tests/../pretooluse_bash.py"])
    assert tier == rrt.HIGH


def test_case_insensitivity_for_doc_and_lock_checks():
    """Round-2 finding 31: _is_doc/_is_lock did not lowercase, so
    'DOCS/README.MD' and 'SRC/Tests/Foo.py' escaped their intended buckets."""
    tier, _ = rrt.classify(["DOCS/README.MD"])
    assert tier == rrt.TRIVIAL


# ---------------------------------------------------------------------------
# Empty / garbage input
# ---------------------------------------------------------------------------


def test_empty_pathspec_is_moderate_not_trivial():
    tier, reason = rrt.classify([])
    assert tier == rrt.MODERATE
    assert "empty" in reason.lower()


def test_none_entries_filtered_without_raising():
    tier, _ = rrt.classify(["", None, "docs/x.md"])  # type: ignore[list-item]
    assert tier == rrt.TRIVIAL


def test_never_raises_on_garbage_input():
    assert rrt.classify(None)[0] == rrt.MODERATE  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# Manifest-driven extra risk keywords (runtime_bundle_repo_agnostic_plan.md
# WS4.5, H8): the BASE `_HIGH_RISK_KEYWORDS` list is runtime-wide and must
# never bake in a single product's own vocabulary (`catalog` was
# ExampleApp-specific and has been removed from it). `classify()`
# instead UNIONS the base list with the calling repo's own
# `security.extra_risk_keywords` (`<repo>/.claude/oversight/manifest.json`),
# resolved from the CLASSIFYING PROCESS's cwd via `git rev-parse
# --show-toplevel` -- never a hardcoded/repo-agnostic keyword, and never
# another repo's manifest. No repo, no manifest, or an empty/absent key must
# all degrade to the base list only -- never a crash (fail-open, like every
# other hook in this chain).
#
# Driven via subprocess with `cwd=` set to the fixture repo, matching how
# the existing `test_cli_prints_tier_and_reason` below already invokes this
# module's CLI -- `main()` (not `classify()` directly) is what performs the
# repo-cwd resolution (`_repo_extra_keywords()`), so a black-box subprocess
# call is the only way to exercise that resolution end to end.
# ---------------------------------------------------------------------------


def _git_repo(tmp_path, name: str = "repo") -> str:
    repo = Path(tmp_path) / name
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "t"], cwd=repo, check=True)
    (repo / "README.md").write_text("seed\n")
    subprocess.run(["git", "add", "README.md"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "seed"], cwd=repo, check=True)
    return str(repo)


def _write_manifest(repo: str, extra_risk_keywords) -> None:
    oversight = Path(repo) / ".claude" / "oversight"
    oversight.mkdir(parents=True, exist_ok=True)
    manifest_path = oversight / "manifest.json"
    data = {
        "schema_version": 1,
        "product": {"name": "Widget Co", "slug": "widgetco"},
        "github": {"repo": "acme/widgetco"},
        "gtm": {"missions_dir": ".", "inbox_label": "dept:marketing"},
    }
    if extra_risk_keywords is not None:
        data["security"] = {"extra_risk_keywords": extra_risk_keywords}
    manifest_path.write_text(json.dumps(data))


def _run_cli(cwd: str, args: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, _SCRIPT, *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=30,
    )


def test_catalog_is_no_longer_a_hardcoded_base_keyword():
    """RED today (pre-WS4.5): the base list still hardcodes 'catalog', so
    this path classifies HIGH with NO manifest involved at all -- proving the
    keyword is baked in rather than repo-supplied. Once WS4.5 lands, the base
    list alone (empty extra_keywords) must NOT classify this HIGH."""
    tier, _ = rrt.classify(["data/catalog_prices.csv"], ())
    assert tier != rrt.HIGH


def test_manifest_extra_keyword_novel_classifies_high(tmp_path):
    """The actual mechanism claim, proven with a keyword that was NEVER in
    the base list (unlike "catalog" below, which was hardcoded pre-diff
    and so passes identically whether or not the manifest-extension
    mechanism works at all -- see test_manifest_extra_keyword_catalog_
    classifies_high's own docstring). This is the test that genuinely
    falsifies against pre-fix source."""
    repo = _git_repo(tmp_path)
    _write_manifest(repo, ["zzqqnovel"])
    proc = _run_cli(repo, ["data/zzqqnovel_prices.csv"])
    assert proc.returncode == 0
    tier = proc.stdout.split("\t", 1)[0]
    assert tier == rrt.HIGH


def test_manifest_extra_keyword_catalog_classifies_high(tmp_path):
    """CSA's specific regression case: a repo whose manifest declares
    `security.extra_risk_keywords: ["catalog"]` restores HIGH for a path
    containing that word -- CSA's own restore-path for the keyword this
    module's base list no longer hardcodes. NOTE: because "catalog" was
    itself in the base list before this diff, this test alone cannot
    distinguish "the manifest mechanism works" from "the base list still
    has it" -- see test_manifest_extra_keyword_novel_classifies_high above
    for the test that actually proves the mechanism."""
    repo = _git_repo(tmp_path)
    _write_manifest(repo, ["catalog"])
    proc = _run_cli(repo, ["data/catalog_prices.csv"])
    assert proc.returncode == 0
    tier = proc.stdout.split("\t", 1)[0]
    assert tier == rrt.HIGH


def test_manifest_empty_extra_keywords_is_moderate_not_high():
    """Required pairing / recovery for the gate above: the SAME path, in a
    repo whose manifest explicitly lists NO extra keywords, must NOT
    classify HIGH -- RED today because 'catalog' is hardcoded into the
    base list regardless of any manifest."""
    tier, _ = rrt.classify(["data/catalog_prices.csv"], ())
    assert tier == rrt.MODERATE


def test_manifest_empty_extra_keywords_cli_is_moderate_not_high(tmp_path):
    """Same recovery assertion, driven end to end through the real CLI (cwd
    resolution + manifest read), not just the pure `classify()` call above."""
    repo = _git_repo(tmp_path)
    _write_manifest(repo, [])
    proc = _run_cli(repo, ["data/catalog_prices.csv"])
    assert proc.returncode == 0
    tier = proc.stdout.split("\t", 1)[0]
    assert tier == rrt.MODERATE


def test_base_keyword_is_high_regardless_of_manifest_state():
    """A path matching a BASE keyword (e.g. `billing`) must classify HIGH
    whether or not any extra keywords are supplied -- the manifest only ever
    WIDENS the HIGH set, it can never narrow the base list."""
    tier_no_extra, _ = rrt.classify(["billing/x.py"], ())
    tier_with_extra, _ = rrt.classify(["billing/x.py"], ("catalog",))
    assert tier_no_extra == rrt.HIGH
    assert tier_with_extra == rrt.HIGH


def test_base_keyword_is_high_via_cli_with_empty_manifest_list(tmp_path):
    """End-to-end version of the base-keyword-always-high guarantee: a repo
    whose manifest declares zero extra keywords still classifies a base
    keyword path HIGH."""
    repo = _git_repo(tmp_path)
    _write_manifest(repo, [])
    proc = _run_cli(repo, ["billing/x.py"])
    assert proc.returncode == 0
    tier = proc.stdout.split("\t", 1)[0]
    assert tier == rrt.HIGH


def test_base_keyword_is_high_via_cli_with_manifest_extra_keyword(tmp_path):
    """Paired with the manifest-catalog gate above: adding a repo-specific
    extra keyword must never displace or weaken the base keyword set in the
    SAME repo/manifest."""
    repo = _git_repo(tmp_path)
    _write_manifest(repo, ["catalog"])
    proc = _run_cli(repo, ["billing/x.py"])
    assert proc.returncode == 0
    tier = proc.stdout.split("\t", 1)[0]
    assert tier == rrt.HIGH


def test_no_repo_catalog_path_classifies_moderate_base_list_only(tmp_path):
    """Outside any git repo: no manifest can be resolved, so a manifest-only
    keyword (`catalog`) must NOT classify HIGH -- the classifier degrades
    to the base list only, never a crash."""
    outside = tmp_path / "not_a_repo"
    outside.mkdir()
    proc = _run_cli(str(outside), ["data/catalog_prices.csv"])
    assert proc.returncode == 0
    tier = proc.stdout.split("\t", 1)[0]
    assert tier == rrt.MODERATE


def test_no_repo_recovery_base_keyword_still_classifies_high(tmp_path):
    """Required recovery pairing for the no-repo gate above: even with no
    repo/manifest resolvable at all, a BASE keyword path still classifies
    HIGH -- the no-repo path degrades to a working (if narrower) classifier,
    it never silently stops classifying anything as risky."""
    outside = tmp_path / "not_a_repo"
    outside.mkdir()
    proc = _run_cli(str(outside), ["billing/x.py"])
    assert proc.returncode == 0
    tier = proc.stdout.split("\t", 1)[0]
    assert tier == rrt.HIGH


def test_malformed_manifest_degrades_to_base_list_no_traceback(tmp_path):
    """A manifest that fails to parse must never crash the classifier --
    it degrades to the base list only (no extra keywords), and the process
    must not print a Python traceback to stderr."""
    repo = _git_repo(tmp_path)
    oversight = Path(repo) / ".claude" / "oversight"
    oversight.mkdir(parents=True, exist_ok=True)
    (oversight / "manifest.json").write_text("{not valid json,,,")
    proc = _run_cli(repo, ["data/catalog_prices.csv"])
    assert proc.returncode == 0
    tier = proc.stdout.split("\t", 1)[0]
    assert tier == rrt.MODERATE
    assert "Traceback" not in proc.stderr


def test_malformed_manifest_recovery_fix_then_extra_keyword_applies(tmp_path):
    """Recovery pairing for the malformed-manifest gate above: fixing the
    SAME repo's manifest to a valid one naming the extra keyword makes it
    apply -- proving the malformed-manifest path is a genuine degrade, not
    a permanent wedge."""
    repo = _git_repo(tmp_path)
    oversight = Path(repo) / ".claude" / "oversight"
    oversight.mkdir(parents=True, exist_ok=True)
    (oversight / "manifest.json").write_text("{not valid json,,,")
    broken = _run_cli(repo, ["data/catalog_prices.csv"])
    assert broken.returncode == 0
    assert broken.stdout.split("\t", 1)[0] == rrt.MODERATE

    _write_manifest(repo, ["catalog"])
    fixed = _run_cli(repo, ["data/catalog_prices.csv"])
    assert fixed.returncode == 0
    assert fixed.stdout.split("\t", 1)[0] == rrt.HIGH


def test_extra_keywords_never_touch_real_csa_or_knowledge():
    """Documents the isolation guarantee for this whole section: every test
    above drives `classify()`/the CLI against a throwaway `tmp_path` git
    repo with its own fabricated manifest, or with a hardcoded literal
    tuple -- never `~/.claude/knowledge` or the real ExampleApp repo.
    This test asserts the constant this section relies on stays true: the
    module's BASE list contains no throwaway-fixture-specific term, so a
    fixture repo's manifest is the only source of `catalog` anywhere in
    this suite's classification path."""
    assert "catalog" not in rrt._HIGH_RISK_KEYWORDS


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def test_cli_prints_tier_and_reason(tmp_path):
    # Explicit non-repo cwd -- without this the CLI's own `_repo_extra_keywords()`
    # resolves against the ACTUAL test-runner cwd (this repo), silently making
    # this test non-hermetic: a future `~/.claude` manifest carrying an
    # extra_risk_keyword like "readme" would flip this from trivial to high
    # with no change to the test itself.
    proc = subprocess.run(
        [sys.executable, os.path.join(_HOOKS_DIR, "review_risk_tier.py"), "docs/README.md"],
        capture_output=True,
        text=True,
        timeout=30,
        cwd=str(tmp_path),
    )
    assert proc.returncode == 0
    assert proc.stdout.startswith("trivial\t")


def test_cli_with_no_args_is_moderate_exit_zero(tmp_path):
    # Explicit non-repo cwd -- see test_cli_prints_tier_and_reason above.
    proc = subprocess.run(
        [sys.executable, os.path.join(_HOOKS_DIR, "review_risk_tier.py")],
        capture_output=True,
        text=True,
        timeout=30,
        cwd=str(tmp_path),
    )
    assert proc.returncode == 0
    assert proc.stdout.startswith("moderate\t")


# ---------------------------------------------------------------------------
# Reviewer-of-record column (token-efficiency plan 2026-10-14, P2.2).
# Spec: the CLI prints `TIER<TAB>reason<TAB>reviewer`; fields 1-2 unchanged.
# trivial -> confirmatory-pass, moderate -> code-reviewer-standard,
# high -> code-reviewer, trust-surface path -> trust-architect (substitutes,
# never stacks). An undeterminable trust-surface lookup must fail SAFE (never
# route a possible trust-surface change to the cheaper reviewer).
# ---------------------------------------------------------------------------


def test_reviewer_of_record_by_tier():
    # trust_surface=False is the explicit "looked it up, not trust surface" answer.
    assert rrt.reviewer_of_record(rrt.TRIVIAL, False) == "confirmatory-pass"
    assert rrt.reviewer_of_record(rrt.MODERATE, False) == "code-reviewer-standard"
    assert rrt.reviewer_of_record(rrt.HIGH, False) == "code-reviewer"


def test_reviewer_of_record_default_trust_surface_is_undetermined_not_false():
    # N3: a caller that never looked the trust surface up must get the SAFE answer, not the
    # cheap one. Holds with the moderate seat live (autouse fixture), so this is not the hold.
    assert rrt.reviewer_of_record(rrt.MODERATE) == "code-reviewer"
    assert rrt.reviewer_of_record(rrt.TRIVIAL) == "code-reviewer"
    assert rrt.reviewer_of_record(rrt.MODERATE) == rrt.reviewer_of_record(rrt.MODERATE, None)
    # Paired recovery: an explicit False still reaches the cheaper reviewers.
    assert rrt.reviewer_of_record(rrt.MODERATE, False) == "code-reviewer-standard"
    assert rrt.reviewer_of_record(rrt.TRIVIAL, False) == "confirmatory-pass"


def test_reviewer_of_record_trust_surface_overrides_every_tier():
    for tier in (rrt.TRIVIAL, rrt.MODERATE, rrt.HIGH):
        assert rrt.reviewer_of_record(tier, True) == "trust-architect"


def test_reviewer_of_record_undeterminable_trust_surface_never_goes_cheap():
    # None == "could not determine": the cheap reviewers must not be named.
    assert rrt.reviewer_of_record(rrt.MODERATE, None) == "code-reviewer"
    assert rrt.reviewer_of_record(rrt.TRIVIAL, None) == "code-reviewer"


def test_reviewer_of_record_unknown_tier_is_not_the_cheap_reviewer():
    assert rrt.reviewer_of_record("garbage") == "code-reviewer"


def test_cli_prints_three_tab_fields_with_reviewer(tmp_path):
    repo = _git_repo(tmp_path)
    for path, tier, reviewer in (
        ("docs/README.md", "trivial", "confirmatory-pass"),
        ("src/app/routes.py", "moderate", "code-reviewer-standard"),
        ("hooks/foo.py", "high", "code-reviewer"),
    ):
        proc = _run_cli(repo, [path])
        assert proc.returncode == 0
        fields = proc.stdout.rstrip("\n").split("\t")
        assert len(fields) == 3, proc.stdout
        assert fields[0] == tier
        assert fields[1]  # reason still present in field 2
        assert fields[2] == reviewer


def test_cli_trust_surface_glob_names_trust_architect(tmp_path):
    repo = _git_repo(tmp_path)
    oversight = Path(repo) / ".claude" / "oversight"
    oversight.mkdir(parents=True, exist_ok=True)
    (oversight / "manifest.json").write_text(
        json.dumps({"security": {"trust_surface_globs": ["src/ledger/*"]}})
    )
    inside = _run_cli(repo, ["src/ledger/entries.py"])
    outside = _run_cli(repo, ["src/app/routes.py"])
    assert inside.stdout.split("\t")[2].strip() == "trust-architect"
    # Paired recovery: a path off the trust surface is NOT swept up.
    assert outside.stdout.split("\t")[2].strip() == "code-reviewer-standard"


def test_cli_reason_with_tab_cannot_break_three_field_contract(tmp_path):
    repo = _git_repo(tmp_path)
    proc = _run_cli(repo, ["src/we\tird.py"])
    fields = proc.stdout.rstrip("\n").split("\t")
    assert len(fields) == 3, proc.stdout
    assert fields[0] == "moderate"
    assert "\t" not in fields[1]
    assert fields[2] == "code-reviewer-standard"  # the column still lands intact


def test_cli_reason_keeps_runs_of_spaces_in_a_filename(tmp_path):
    # Fields 1-2 are documented as unchanged: only tab/CR/LF are replaced, so a
    # filename holding two spaces must come through byte-for-byte.
    repo = _git_repo(tmp_path)
    fields = _run_cli(repo, ["src/a  b.py"]).stdout.rstrip("\n").split("\t")
    assert len(fields) == 3
    assert "src/a  b.py" in fields[1]


# ---------------------------------------------------------------------------
# Trust-surface resolution is ONE shared helper
# (`precommit_review_gate.trust_surface_status`) with a THREE-valued answer.
# The reviewer column must never name a cheaper reviewer unless the answer is
# a definite "no": a registered repo that declares no trust-surface globs, a
# declaration file that is malformed, an empty pathspec and a classification
# failure all route to the Opus code-reviewer (the pre-P2.2 default for a
# moderate change), never to code-reviewer-standard / confirmatory-pass.
# ---------------------------------------------------------------------------


def _write_registry(path: Path, roots: dict) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {"schema_version": 1, "repos": {slug: {"root": str(r)} for slug, r in roots.items()}}
        )
    )
    return str(path)


def _declare(repo: str, name: str, content) -> None:
    oversight = Path(repo) / ".claude" / "oversight"
    oversight.mkdir(parents=True, exist_ok=True)
    (oversight / name).write_text(content if isinstance(content, str) else json.dumps(content))


def _reviewer_in_home(repo: str, home: Path, path: str) -> str:
    """Field 3 of the CLI run from `repo` with HOME pointed at `home` (so
    knowledge/repo_registry.json is the one under test, never the real one)."""
    proc = subprocess.run(
        [sys.executable, _SCRIPT, path],
        cwd=repo,
        capture_output=True,
        text=True,
        timeout=30,
        env={**os.environ, "HOME": str(home)},
    )
    assert proc.returncode == 0, proc.stderr
    fields = proc.stdout.rstrip("\n").split("\t")
    assert len(fields) == 3, proc.stdout
    return fields[2]


def test_cli_registered_repo_without_declaration_never_names_the_cheap_reviewer(tmp_path):
    repo = _git_repo(tmp_path)
    home = tmp_path / "home"
    _write_registry(home / ".claude" / "knowledge" / "repo_registry.json", {"widgetco": repo})
    # A moderate path AND a docs-only path: neither may get a cheaper reviewer
    # while the registered repo's trust surface is undeclared.
    assert _reviewer_in_home(repo, home, "src/app/routes.py") == "code-reviewer"
    assert _reviewer_in_home(repo, home, "docs/NOTES.md") == "code-reviewer"


def test_cli_unregistered_repo_without_declaration_still_gets_the_cheap_reviewer(tmp_path):
    # Paired recovery: registration is what makes "undeclared" suspicious. A
    # scratch repo the registry does not list keeps the P2.2 routing.
    repo = _git_repo(tmp_path)
    home = tmp_path / "home"
    _write_registry(
        home / ".claude" / "knowledge" / "repo_registry.json", {"other": tmp_path / "elsewhere"}
    )
    assert _reviewer_in_home(repo, home, "src/app/routes.py") == "code-reviewer-standard"
    assert _reviewer_in_home(repo, home, "docs/NOTES.md") == "confirmatory-pass"


def test_cli_registered_repo_recovers_the_cheap_reviewer_once_a_surface_is_declared(tmp_path):
    repo = _git_repo(tmp_path)
    home = tmp_path / "home"
    _write_registry(home / ".claude" / "knowledge" / "repo_registry.json", {"widgetco": repo})
    assert _reviewer_in_home(repo, home, "src/app/routes.py") == "code-reviewer"
    _declare(repo, "trust_surface.json", {"trust_surface_globs": ["src/ledger/*"]})
    assert _reviewer_in_home(repo, home, "src/app/routes.py") == "code-reviewer-standard"
    assert _reviewer_in_home(repo, home, "src/ledger/entries.py") == "trust-architect"


def test_cli_malformed_trust_surface_json_never_names_the_cheap_reviewer(tmp_path):
    repo = _git_repo(tmp_path)
    _declare(repo, "trust_surface.json", "{ not json")
    proc = _run_cli(repo, ["src/app/routes.py"])
    assert proc.stdout.split("\t")[2].strip() == "code-reviewer"
    # Paired recovery: a valid declaration puts the cheap routing back.
    _declare(repo, "trust_surface.json", {"trust_surface_globs": ["src/ledger/*"]})
    assert (
        _run_cli(repo, ["src/app/routes.py"]).stdout.split("\t")[2].strip()
        == "code-reviewer-standard"
    )


def test_cli_malformed_standalone_still_lets_a_valid_manifest_glob_win(tmp_path):
    # A match in a readable declaration is a definite "yes" however broken its sibling is.
    repo = _git_repo(tmp_path)
    _declare(repo, "trust_surface.json", "{ not json")
    _declare(repo, "manifest.json", {"security": {"trust_surface_globs": ["src/ledger/*"]}})
    assert (
        _run_cli(repo, ["src/ledger/entries.py"]).stdout.split("\t")[2].strip() == "trust-architect"
    )
    # ...but no match cannot be called a "no" while the sibling is unreadable.
    assert _run_cli(repo, ["src/app/routes.py"]).stdout.split("\t")[2].strip() == "code-reviewer"


def test_cli_agency_shaped_globs_send_money_phi_and_tenancy_paths_to_trust_architect(tmp_path):
    repo = _git_repo(tmp_path)
    _declare(
        repo,
        "trust_surface.json",
        {
            "trust_surface_globs": [
                "app/backend/licensing/*",
                "app/backend/platform_finance/*",
                "app/backend/shared/companies_collection.py",
                "app/backend/data_grants/*",
                "app/backend/privacy/*",
                "scripts/iv_portal_*",
                "docs/compliance/*",
                "app/firestore.rules",
            ]
        },
    )
    for path in (
        "app/backend/licensing/plans.py",
        "app/backend/platform_finance/routes.py",
        "app/backend/shared/companies_collection.py",
        "app/backend/data_grants/service.py",
        "app/backend/privacy/__init__.py",
        "scripts/iv_portal_launch.py",
        "docs/compliance/BREACH_RESPONSE_PLAN.md",  # docs-only, still a trust surface
        "app/firestore.rules",
    ):
        assert _run_cli(repo, [path]).stdout.split("\t")[2].strip() == "trust-architect", path
    # One trust-surface path among ordinary ones still routes the whole change.
    mixed = _run_cli(repo, ["src/app/routes.py", "app/backend/licensing/plans.py"])
    assert mixed.stdout.split("\t")[2].strip() == "trust-architect"
    # Paired recovery: an ordinary path is not swept up.
    assert (
        _run_cli(repo, ["src/app/routes.py"]).stdout.split("\t")[2].strip()
        == "code-reviewer-standard"
    )


def _in_repo(monkeypatch, tmp_path):
    """chdir into a fresh git repo and point the runtime dir (the registry's
    home) at an empty tmp dir, so in-process main() is hermetic."""
    import precommit_review_gate as prg

    repo = _git_repo(tmp_path)
    monkeypatch.chdir(repo)
    monkeypatch.setattr(prg._lib, "CLAUDE_DIR", str(tmp_path / "claude_home"))
    return repo


def _main_fields(capsys, argv):
    assert rrt.main(argv) == 0
    return capsys.readouterr().out.rstrip("\n").split("\t")


def test_main_classification_failure_never_names_the_cheap_reviewer(tmp_path, monkeypatch, capsys):
    _in_repo(monkeypatch, tmp_path)
    assert _main_fields(capsys, ["src/app/routes.py"])[2] == "code-reviewer-standard"

    def boom(_path):
        raise RuntimeError("simulated classifier failure")

    monkeypatch.setattr(rrt, "_normalize", boom)
    fields = _main_fields(capsys, ["src/app/routes.py"])
    assert fields[0] == "moderate"
    assert "classification failed" in fields[1]
    assert fields[2] == "code-reviewer"  # not the cheap reviewer, despite "moderate"


def test_main_empty_pathspec_never_names_the_cheap_reviewer(tmp_path, monkeypatch, capsys):
    _in_repo(monkeypatch, tmp_path)
    fields = _main_fields(capsys, [])
    assert fields[0] == "moderate"
    assert fields[2] == "code-reviewer"


# --- precommit_review_gate.trust_surface_status: the three-valued answer ----------------


def _status(tmp_path, paths, *, declare=None, register=True, registry=None):
    """`trust_surface_status` for a bare directory standing in for a repo.
    `declare` maps oversight file name -> content; `registry` overrides the
    registry file text; `register` lists the repo in a registry."""
    import precommit_review_gate as prg

    repo = tmp_path / "repo"
    repo.mkdir(parents=True, exist_ok=True)
    for name, content in (declare or {}).items():
        _declare(str(repo), name, content)
    reg = tmp_path / "reg" / "repo_registry.json"
    if registry is not None:
        reg.parent.mkdir(parents=True, exist_ok=True)
        reg.write_text(registry)
    elif register:
        _write_registry(reg, {"widgetco": repo})
    return prg.trust_surface_status(paths, str(repo), registry_path=str(reg))


def test_status_no_repo_is_false():
    import precommit_review_gate as prg

    assert prg.trust_surface_status(["src/a.py"], None) is False
    assert prg.trust_surface_status(["src/a.py"], "") is False


def test_status_true_false_none_matrix(tmp_path):
    glob = {"trust_surface.json": {"trust_surface_globs": ["src/ledger/*"]}}
    assert _status(tmp_path / "hit", ["src/ledger/x.py"], declare=glob) is True
    assert (
        _status(tmp_path / "miss", ["src/app/x.py"], declare=glob) is False
    )  # declared, no match: a definite no
    assert (
        _status(tmp_path / "undeclared", ["src/app/x.py"]) is None
    )  # registered, nothing declared


def test_status_unregistered_repo_without_declaration_is_false(tmp_path):
    assert _status(tmp_path, ["src/app/x.py"], register=False) is False


def test_status_unreadable_registry_is_none_and_missing_registry_is_false(tmp_path):
    assert _status(tmp_path / "bad", ["src/app/x.py"], registry="{ not json") is None
    assert _status(tmp_path / "shape", ["src/app/x.py"], registry=json.dumps({"repos": []})) is None
    assert (
        _status(tmp_path / "absent", ["src/app/x.py"], register=False) is False
    )  # no registry file at all


def test_status_malformed_declaration_is_none_unless_something_readable_matches(tmp_path):
    bad = {"trust_surface.json": "{ not json"}
    assert _status(tmp_path / "alone", ["src/app/x.py"], declare=bad, register=False) is None
    both = {**bad, "manifest.json": {"security": {"trust_surface_globs": ["src/ledger/*"]}}}
    assert _status(tmp_path / "hit", ["src/ledger/x.py"], declare=both, register=False) is True
    assert _status(tmp_path / "miss", ["src/app/x.py"], declare=both, register=False) is None


def test_status_wrongly_shaped_declaration_is_malformed(tmp_path):
    for i, content in enumerate(
        (
            {"trust_surface_globs": "src/ledger/*"},  # a string, not a list
            {"trust_surface_globs": ["src/ledger/*", 7]},  # a non-string entry
            ["src/ledger/*"],  # top level is not an object
        )
    ):
        decl = {"trust_surface.json": content}
        assert (
            _status(tmp_path / f"v{i}", ["src/app/x.py"], declare=decl, register=False) is None
        ), content
    nested = {"manifest.json": {"security": ["not", "an", "object"]}}
    assert _status(tmp_path / "nested", ["src/app/x.py"], declare=nested, register=False) is None
    # The readable string entry of a half-broken list still counts as a match.
    half = {"trust_surface.json": {"trust_surface_globs": ["src/ledger/*", 7]}}
    assert _status(tmp_path / "half", ["src/ledger/x.py"], declare=half, register=False) is True


def test_status_manifest_without_trust_globs_is_not_malformed(tmp_path):
    # manifest.json is shared with gtm.*/operator_input; lacking the key is normal.
    gtm_only = {"manifest.json": {"gtm": {"inbox_label": "dept:marketing"}}}
    assert _status(tmp_path / "a", ["src/app/x.py"], declare=gtm_only, register=False) is False
    # ...but in a REGISTERED repo "declares no globs" is exactly the undeclared case.
    assert _status(tmp_path / "b", ["src/app/x.py"], declare=gtm_only, register=True) is None


def test_status_directory_where_the_file_should_be_is_unreadable_not_absent(tmp_path):
    repo = tmp_path / "repo"
    (repo / ".claude" / "oversight" / "trust_surface.json").mkdir(parents=True)
    import precommit_review_gate as prg

    assert (
        prg.trust_surface_status(["src/a.py"], str(repo), registry_path=str(tmp_path / "none.json"))
        is None
    )


def test_status_lane_worktree_under_a_registered_root_counts_as_registered(tmp_path):
    import precommit_review_gate as prg

    root = tmp_path / "product"
    lane = root / ".claude" / "worktrees" / "lane-1"
    lane.mkdir(parents=True)
    reg = _write_registry(tmp_path / "reg" / "repo_registry.json", {"product": root})
    assert prg.trust_surface_status(["src/a.py"], str(lane), registry_path=reg) is None
    sibling = tmp_path / "product-other"  # shares a name PREFIX only, not a path
    sibling.mkdir()
    assert prg.trust_surface_status(["src/a.py"], str(sibling), registry_path=reg) is False


def test_gate_denial_text_agrees_with_the_shared_helper(tmp_path):
    # The denial names trust-architect exactly when trust_surface_status is True,
    # and the safe Opus default for False AND for "cannot tell" (None).
    import precommit_review_gate as prg

    repo = tmp_path / "repo"
    repo.mkdir()
    _declare(str(repo), "trust_surface.json", {"trust_surface_globs": ["src/ledger/*"]})
    assert "trust-architect" in prg.reviewer_of_record(["src/ledger/x.py"], str(repo))
    assert prg.reviewer_of_record(["src/app/x.py"], str(repo)) == "the Opus code-reviewer"
    _declare(str(repo), "trust_surface.json", "{ not json")
    assert prg.reviewer_of_record(["src/ledger/x.py"], str(repo)) == "the Opus code-reviewer"


def test_gate_denial_points_at_the_classifier_reviewer_column(tmp_path):
    # Gate 3b's unreviewed-commit text used to say only "Run the Opus code-reviewer", steering a
    # moderate change back to Opus. It must also say where the reviewer of record comes from.
    import precommit_review_gate as prg

    msg = prg.message_for(prg.REASON_UNREVIEWED, {}, ["src/app/x.py"], str(tmp_path))
    assert "review_risk_tier.py" in msg and "3rd field" in msg
    assert "record_review.py" in msg  # the way through is still printed


def test_gate_denial_names_the_actual_moderate_reviewer_in_both_hold_states(monkeypatch, tmp_path):
    # B1: the text must be true in BOTH states of the #nnnn hold. It may only say the Sonnet
    # code-reviewer-standard reviews moderate when review_risk_tier would actually name it.
    import precommit_review_gate as prg

    paths = ["src/app/x.py"]

    # Hold ON (default): moderate is routed to code-reviewer.
    monkeypatch.delenv("CSA_MODERATE_SEAT_LIVE", raising=False)
    assert rrt.reviewer_of_record(rrt.MODERATE, False) == "code-reviewer"
    held = prg.message_for(prg.REASON_UNREVIEWED, {}, paths, str(tmp_path))
    assert "code-reviewer for moderate and high alike" in held
    assert "ON HOLD" in held and "CSA_MODERATE_SEAT_LIVE=1" in held
    assert "(Sonnet) for moderate" not in held  # the false claim this test exists to stop

    # Hold OFF: moderate really is the Sonnet seat.
    monkeypatch.setenv("CSA_MODERATE_SEAT_LIVE", "1")
    assert rrt.reviewer_of_record(rrt.MODERATE, False) == "code-reviewer-standard"
    live = prg.message_for(prg.REASON_UNREVIEWED, {}, paths, str(tmp_path))
    assert "code-reviewer-standard (Sonnet) for moderate, code-reviewer for high" in live
    assert "ON HOLD" not in live

    # The way through is printed either way.
    assert "record_review.py" in held and "record_review.py" in live


def test_cli_outside_any_repo_never_names_the_cheap_reviewer(tmp_path):
    # No repo means no declarations to read: the lookup cannot be answered, so it must not
    # be read as "not trust surface".
    plain = tmp_path / "plain"
    plain.mkdir()
    fields = _run_cli(str(plain), ["src/app/routes.py"]).stdout.rstrip("\n").split("\t")
    assert fields[0] == "moderate"
    assert fields[2] == "code-reviewer"


def test_cli_path_in_another_repo_never_names_the_cheap_reviewer(tmp_path):
    # Run from repo A on an absolute path inside repo B: B's declarations were never
    # consulted, so the answer is "cannot tell", not "no".
    repo_a = _git_repo(tmp_path, "a")
    repo_b = _git_repo(tmp_path, "b")
    foreign = _run_cli(repo_a, [str(Path(repo_b) / "src" / "app" / "routes.py")])
    assert foreign.stdout.split("\t")[2].strip() == "code-reviewer"
    # Paired recovery: a path inside the repo the tool runs in keeps the P2.2 routing.
    own = _run_cli(repo_a, [str(Path(repo_a) / "src" / "app" / "routes.py")])
    assert own.stdout.split("\t")[2].strip() == "code-reviewer-standard"
