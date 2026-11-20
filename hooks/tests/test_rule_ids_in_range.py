"""rule_ids_in_range: which pinned-inventory rules sit inside a line range (plan v2 3.2 item 3).

Intended behaviour pinned here:
  * an anchored rule whose anchor occurs inside the range is reported with its line, its
    VERBATIM-CRITICAL flag and how many OTHER registered files also carry the anchor;
  * a rule whose anchor sits outside the range is not reported;
  * unanchorable rows are counted, never silently dropped, and the coverage ratio is printed;
  * an impossible range is a usage error (exit 2), never an empty "all clear";
  * an inventory that is missing, unreadable or yields no rule rows is a usage error that
    names the path (exit 2), never an empty "all clear"; a relative ``--inventory`` is
    resolved against ``--root``; with no ``--inventory`` the helper uses the very pick the
    rule net makes;
  * ``lines`` lists EVERY line of the range the anchor sits on, ``elsewhere`` counts
    CLAUDE.md as a home, and the file under inspection is never its own "other home" even
    when it is reached through a different spelling of its path (symlink, case variant).
"""

from __future__ import annotations

import json
import os
import sys

import pytest

HOOKS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if HOOKS not in sys.path:
    sys.path.insert(0, HOOKS)

import claude_md_rule_net as net  # noqa: E402
import rule_ids_in_range as mod  # noqa: E402

_INVENTORY = """# inventory

| ID | Section | Rule | Condition / scope | Verbatim-critical |
|---|---|---|---|---|
| R-01-01 | 01 | Never run `foo bar` in a shared tree. | Always | YES |
| R-01-02 | 01 | Prefer `baz quux` when it is cheaper. | Always | no |
| R-01-03 | 01 | A rule with no code span at all. | Always | no |
"""


@pytest.fixture
def root(tmp_path, monkeypatch):
    (tmp_path / "knowledge").mkdir()
    (tmp_path / "CLAUDE.md").write_text("# index\nnothing anchored here\n", encoding="utf-8")
    (tmp_path / "knowledge" / "a.md").write_text(
        "line one\nhas `foo bar` here\nand `baz quux` too\nline four\n", encoding="utf-8"
    )
    (tmp_path / "knowledge" / "b.md").write_text("another home for `baz quux`\n", encoding="utf-8")
    inv = tmp_path / "inv.md"
    inv.write_text(_INVENTORY, encoding="utf-8")
    monkeypatch.setattr(net, "_RELOCATION_FILES", ("knowledge/a.md", "knowledge/b.md"))
    return tmp_path, str(inv)


def test_only_rules_anchored_inside_the_range_are_reported(root):
    tmp, inv = root
    out = mod.rules_in_range(str(tmp), "knowledge/a.md", 2, 2, inv)
    assert [h["id"] for h in out["anchored"]] == ["R-01-01"]
    hit = out["anchored"][0]
    assert hit["verbatim"] is True
    assert hit["lines"] == [2]
    assert hit["elsewhere"] == 0  # `foo bar` has no other registered home


def test_a_wider_range_reports_both_and_counts_other_homes(root):
    tmp, inv = root
    out = mod.rules_in_range(str(tmp), "knowledge/a.md", 1, 4, inv)
    ids = {h["id"]: h for h in out["anchored"]}
    assert set(ids) == {"R-01-01", "R-01-02"}
    assert ids["R-01-02"]["verbatim"] is False
    assert ids["R-01-02"]["elsewhere"] == 1  # knowledge/b.md also carries `baz`
    assert out["unanchorable"] == 1
    assert out["coverage"] == "2/3"


def test_the_range_end_is_clamped_but_a_start_past_eof_is_an_error(root):
    tmp, inv = root
    out = mod.rules_in_range(str(tmp), "knowledge/a.md", 3, 99, inv)
    assert out["end"] == 4
    with pytest.raises(ValueError):
        mod.rules_in_range(str(tmp), "knowledge/a.md", 9, 10, inv)
    with pytest.raises(ValueError):
        mod.rules_in_range(str(tmp), "knowledge/a.md", 3, 2, inv)


def test_cli_prints_ids_and_json_round_trips(root, capsys):
    tmp, inv = root
    rc = mod.main(["knowledge/a.md", "1", "4", "--root", str(tmp), "--inventory", inv])
    assert rc == 0
    text = capsys.readouterr().out
    assert "R-01-01" in text and "VERBATIM-CRITICAL" in text and "2/3" in text
    rc = mod.main(["knowledge/a.md", "1", "4", "--root", str(tmp), "--inventory", inv, "--json"])
    assert rc == 0
    data = json.loads(capsys.readouterr().out)
    assert data["file"] == "knowledge/a.md"
    assert [h["id"] for h in data["anchored"]] == ["R-01-01", "R-01-02"]


def test_cli_usage_error_is_exit_2_not_an_empty_report(root, capsys):
    tmp, inv = root
    rc = mod.main(["knowledge/missing.md", "1", "4", "--root", str(tmp), "--inventory", inv])
    assert rc == 2
    assert "rule_ids_in_range" in capsys.readouterr().err


# --- an unusable inventory is a usage error, never an empty all-clear --------------------


def test_a_mistyped_inventory_path_exits_2_and_stderr_names_the_path(root, capsys):
    """RED against the first cut: a missing inventory parsed to zero rows and the helper
    reported "0 anchored rule(s)" with exit 0 -- a reviewer would read that as "this hunk
    carries no rule"."""
    tmp, _inv = root
    typo = str(tmp / "inventroy.md")
    rc = mod.main(["knowledge/a.md", "1", "4", "--root", str(tmp), "--inventory", typo])
    captured = capsys.readouterr()
    assert rc == 2
    assert typo in captured.err
    assert captured.out == ""


def test_a_mistyped_relative_inventory_is_reported_by_the_path_resolved_against_root(root, capsys):
    tmp, _inv = root
    rc = mod.main(["knowledge/a.md", "1", "4", "--root", str(tmp), "--inventory", "typo.md"])
    err = capsys.readouterr().err
    assert rc == 2
    assert str(tmp / "typo.md") in err


def test_an_inventory_with_no_rule_rows_is_an_error_not_an_empty_report(root, tmp_path):
    tmp, _inv = root
    empty = tmp / "empty_inv.md"
    empty.write_text("# an inventory with a title and no table\n", encoding="utf-8")
    with pytest.raises(ValueError, match="no rule rows parsed from"):
        mod.rules_in_range(str(tmp), "knowledge/a.md", 1, 4, str(empty))


def test_a_relative_inventory_is_resolved_against_root_not_the_working_directory(
    root, monkeypatch, tmp_path
):
    tmp, _inv = root
    elsewhere_dir = tmp_path / "somewhere_else"
    elsewhere_dir.mkdir()
    monkeypatch.chdir(elsewhere_dir)
    out = mod.rules_in_range(str(tmp), "knowledge/a.md", 1, 4, "inv.md")
    assert [h["id"] for h in out["anchored"]] == ["R-01-01", "R-01-02"]


def test_with_no_inventory_given_the_rule_nets_own_pick_is_used(tmp_path, monkeypatch):
    (tmp_path / "knowledge").mkdir()
    (tmp_path / "CLAUDE.md").write_text("# index\n", encoding="utf-8")
    (tmp_path / "knowledge" / "a.md").write_text("has `foo bar` here\n", encoding="utf-8")
    monkeypatch.setattr(net, "_RELOCATION_FILES", ("knowledge/a.md",))
    # Two pins: the net (and so the helper) takes the LAST by name.
    (tmp_path / "knowledge" / "claude_md_rule_inventory_aaa.md").write_text(
        "| R-09-09 | 09 | Old pin: `old anchor`. | Always | no |\n", encoding="utf-8"
    )
    (tmp_path / "knowledge" / "claude_md_rule_inventory_zzz.md").write_text(
        _INVENTORY, encoding="utf-8"
    )
    assert net.default_inventory(str(tmp_path)) == str(
        tmp_path / "knowledge" / "claude_md_rule_inventory_zzz.md"
    )
    out = mod.rules_in_range(str(tmp_path), "knowledge/a.md", 1, 1)
    assert [h["id"] for h in out["anchored"]] == ["R-01-01"]


def test_with_no_inventory_artifact_at_all_the_default_is_a_usage_error(tmp_path, capsys):
    (tmp_path / "knowledge").mkdir()
    (tmp_path / "knowledge" / "a.md").write_text("has `foo bar` here\n", encoding="utf-8")
    assert net.default_inventory(str(tmp_path)) is None
    rc = mod.main(["knowledge/a.md", "1", "1", "--root", str(tmp_path)])
    assert rc == 2
    assert "claude_md_rule_inventory_" in capsys.readouterr().err


# --- the three behaviours a mutant could silently drop ------------------------------------


def test_start_zero_and_negative_are_errors(root):
    """Kills `start < 1` -> `start < 0`: with start 0 the slice `lines[-1:end]` would scan
    the LAST line of the file as if it were the first of the range."""
    tmp, inv = root
    with pytest.raises(ValueError):
        mod.rules_in_range(str(tmp), "knowledge/a.md", 0, 3, inv)
    with pytest.raises(ValueError):
        mod.rules_in_range(str(tmp), "knowledge/a.md", -1, 3, inv)


def test_every_matching_line_of_the_range_is_listed_not_just_the_first(root):
    tmp, inv = root
    (tmp / "scratch.md").write_text(
        "first `foo bar`\nnothing\nthird `foo bar`\nfourth `foo bar`\n", encoding="utf-8"
    )
    out = mod.rules_in_range(str(tmp), "scratch.md", 1, 4, inv)
    assert [h["lines"] for h in out["anchored"]] == [[1, 3, 4]]
    narrower = mod.rules_in_range(str(tmp), "scratch.md", 2, 4, inv)
    assert [h["lines"] for h in narrower["anchored"]] == [[3, 4]]


def test_claude_md_counts_as_another_home(root):
    tmp, inv = root
    (tmp / "CLAUDE.md").write_text("# index\nsee `foo bar`\n", encoding="utf-8")
    out = mod.rules_in_range(str(tmp), "knowledge/a.md", 2, 2, inv)
    assert out["anchored"][0]["id"] == "R-01-01"
    assert out["anchored"][0]["elsewhere"] == 1  # CLAUDE.md alone; a.md is the file itself


def test_a_symlinked_spelling_of_the_file_is_still_the_file_itself(root):
    """A string compare of `link_a.md` against the registered `knowledge/a.md` counts the
    file as its own "other home" and under-reports a real loss as a duplicate."""
    tmp, inv = root
    os.symlink(str(tmp / "knowledge" / "a.md"), str(tmp / "link_a.md"))
    out = mod.rules_in_range(str(tmp), "link_a.md", 2, 2, inv)
    assert out["anchored"][0]["id"] == "R-01-01"
    assert out["anchored"][0]["elsewhere"] == 0


def test_a_case_variant_spelling_is_still_the_file_itself(root):
    """On a case-insensitive volume (the default macOS one) `KNOWLEDGE/A.md` IS
    `knowledge/a.md`; on a case-sensitive one the variant does not exist and this test has
    nothing to say."""
    tmp, inv = root
    if not os.path.exists(str(tmp / "KNOWLEDGE" / "A.md")):
        pytest.skip("case-sensitive volume: the case variant is a different path")
    out = mod.rules_in_range(str(tmp), "KNOWLEDGE/A.md", 2, 2, inv)
    assert out["anchored"][0]["elsewhere"] == 0
