"""Tests for claude_md_rule_net — the WS3 CLAUDE.md refactor regression net.

Spec source: the module docstring and the master plan §4 / WS3 "3.4
Regression net". Each test names the defect it catches.

The most important test here is the POSITIVE CONTROL. The plan's own words:
"in a single-file scratch copy, delete one known rule and confirm the diff
flags it — a net never seen failing proves nothing."
"""

from __future__ import annotations

import hashlib
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import claude_md_rule_net as net  # noqa: E402


# Mirrors the REAL artifact's five-column shape:
#   | id | section | rule | condition | verbatim |
# An earlier version of this fixture had four columns, so the rule text
# landed in the wrong cell and every anchor came back empty -- the tests
# failed against correct code. A fixture that does not match the real
# artifact tests nothing.
_INVENTORY = """# inventory

| id | section | rule | condition | verbatim |
|---|---|---|---|---|
| R-01-01 | 01 | Never run `git stash` in a shared tree. | always | YES |
| R-01-02 | 01 | Prefer `--mode=ci-parity` for local CI. | when running CI | no |
| R-02-01 | 02 | A rule row with no code span at all, only prose. | always | no |
"""


def _mk(tmp_path, claude_body: str, inventory: str = _INVENTORY, reloc: dict | None = None):
    root = tmp_path
    (root / "knowledge").mkdir(parents=True, exist_ok=True)
    (root / "CLAUDE.md").write_text(claude_body)
    inv = root / "knowledge" / "claude_md_rule_inventory_abc123.md"
    inv.write_text(inventory)
    for rel, body in (reloc or {}).items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body)
    return str(root / "CLAUDE.md"), str(inv), str(root)


def test_the_positive_control_passes(tmp_path):
    """THE test. The plan mandates it: a net never seen failing proves
    nothing. This asserts the net DOES flag a deliberately deleted rule."""
    md, inv, root = _mk(
        tmp_path,
        "## 1. Rules\nNever run `git stash` in a shared tree.\nUse `--mode=ci-parity`.\n",
    )
    ok, msg = net.self_test(md, inv, root)
    assert ok, msg


def test_a_deleted_rule_is_flagged(tmp_path):
    """The net's core job, asserted directly rather than only via self_test.

    Uses the NON-verbatim rule deliberately. The verbatim one anchors on
    `git stash`, a phrase that genuinely appears across this repo's real
    knowledge/ files, so deleting it yields `verbatim-changed` (left the
    contract, found elsewhere) rather than `rule-missing` — a correct
    verdict that this test would have mis-read as a failure. Asserting the
    wrong rule name against right behaviour is its own defect class."""
    md, inv, root = _mk(tmp_path, "## 1. Rules\nNever run `git stash` in a shared tree.\n")
    findings = net.check(md, inv, root)
    ids = {f["id"] for f in findings if f["rule"] == "rule-missing"}
    assert "R-01-02" in ids, findings


def test_the_relocation_corpus_is_scoped_to_the_given_root(tmp_path):
    """Anti-leak. `_mk` builds an isolated root, and every check MUST read
    its relocation corpus from THAT root -- never from the real ~/.claude.
    Both anchors in the fixture (`git stash`, `--mode=ci-parity`) genuinely
    appear across this repo's knowledge/ files, so a root-scoping bug would
    silently mark every deleted rule as merely 'relocated' and the net would
    report nothing while appearing to work."""
    md, inv, root = _mk(tmp_path, "## 1. Rules\n(both rules deleted)\n")
    corpus = net._relocation_corpus(root)
    assert "git stash" not in corpus, "relocation corpus leaked outside the given root"
    findings = net.check(md, inv, root)
    missing = {f["id"] for f in findings if f["rule"] == "rule-missing"}
    assert {"R-01-01", "R-01-02"} <= missing, findings


def test_an_intact_file_is_clean(tmp_path):
    """PAIRED RECOVERY: a file carrying every anchored rule reports nothing.
    Without this the net could 'pass' by flagging everything always."""
    md, inv, root = _mk(
        tmp_path,
        "## 1. Rules\nNever run `git stash` in a shared tree.\nUse `--mode=ci-parity`.\n",
    )
    assert net.check(md, inv, root) == []


def test_a_relocated_rule_is_not_missing(tmp_path):
    """The plan's method is RELOCATE, never delete. A non-verbatim rule
    moved into knowledge/ is present, not missing — flagging it would make
    the net fight the refactor it exists to protect."""
    md, inv, root = _mk(
        tmp_path,
        "## 1. Rules\nNever run `git stash` in a shared tree.\n",
        reloc={"knowledge/review_gate_incident_history.md": "historically we used `--mode=ci-parity` here\n"},
    )
    findings = net.check(md, inv, root)
    assert [f["id"] for f in findings if f["rule"] == "rule-missing"] == [], findings


def test_a_relocated_VERBATIM_rule_is_flagged(tmp_path):
    """§3.2's load-bearing set is read MECHANICALLY, in place. Moving one
    out of the contract is a behaviour change even though the prose still
    exists somewhere — this is the distinction the whole verbatim column
    exists to encode."""
    md, inv, root = _mk(
        tmp_path,
        "## 1. Rules\nUse `--mode=ci-parity`.\n",
        reloc={"knowledge/review_gate_incident_history.md": "we used to say: never run `git stash` in a shared tree\n"},
    )
    findings = net.check(md, inv, root)
    assert [f["id"] for f in findings if f["rule"] == "verbatim-changed"] == ["R-01-01"], findings


def test_section_renumbering_is_flagged(tmp_path):
    """~234 inbound `CLAUDE.md §N` citations depend on the numbering; §3.1
    forbids changing it. Only checked when a HEAD text is supplied."""
    body_before = "## 1. A\nNever run `git stash` in a shared tree.\n## 2. B\nUse `--mode=ci-parity`.\n"
    body_after = "## 1. A\nNever run `git stash` in a shared tree.\n## 3. B\nUse `--mode=ci-parity`.\n"
    md, inv, root = _mk(tmp_path, body_after)
    findings = net.check(md, inv, root, head_text=body_before)
    assert [f["rule"] for f in findings if f["rule"] == "section-renumbered"] == [
        "section-renumbered"
    ], findings


def test_unchanged_numbering_is_not_flagged(tmp_path):
    """PAIRED RECOVERY for the case above."""
    body = "## 1. A\nNever run `git stash` in a shared tree.\n## 2. B\nUse `--mode=ci-parity`.\n"
    md, inv, root = _mk(tmp_path, body)
    findings = net.check(md, inv, root, head_text=body)
    assert not [f for f in findings if f["rule"] == "section-renumbered"], findings


def test_a_row_with_no_code_span_is_skipped_not_invented(tmp_path):
    """An inventory row states the rule in the CATALOGUER'S words, so a row
    with no literal token has no searchable anchor. Skipping it is honest;
    inventing a prose-window anchor produced 74 false findings against an
    UNMODIFIED file in an earlier cut of this module."""
    rows = net.parse_inventory(
        str(_mk(tmp_path, "## 1. x\n")[1])
    )
    assert "R-02-01" not in {r["id"] for r in rows}, rows
    assert {"R-01-01", "R-01-02"} <= {r["id"] for r in rows}, rows


def test_an_unreadable_inventory_reports_rather_than_raises(tmp_path):
    """A net must degrade to a report, never take down its caller."""
    md, _, root = _mk(tmp_path, "## 1. x\n")
    findings = net.check(md, str(tmp_path / "nope.md"), root)
    assert [f["rule"] for f in findings] == ["inventory-unreadable"], findings


def test_strict_flag_controls_exit_code(tmp_path):
    """Report-only by default; --strict is opt-in, so the net can be wired
    somewhere unattended without becoming a blocker."""
    md, inv, root = _mk(tmp_path, "## 1. Rules\nUse `--mode=ci-parity`.\n")
    assert net.main(["--root", root, "--file", md, "--inventory", inv]) == 0
    assert net.main(["--root", root, "--file", md, "--inventory", inv, "--strict"]) == 1


def test_the_positive_control_FAILS_when_the_net_is_broken(tmp_path, monkeypatch):
    """NEGATIVE CONTROL FOR THE POSITIVE CONTROL.

    If `check` stops reporting `rule-missing`, `self_test` MUST return False
    — otherwise the control is a rubber stamp and every "positive control
    PASSED" line it prints is worthless.

    This gap was real: mutating self_test's success predicate to `hit = True
    or [...]` made it return PASSED unconditionally with all 11 tests still
    green. `test_the_positive_control_passes` asserts only `ok is True`, so
    it cannot tell a working control from a stubbed one. That is the exact
    "a net never seen failing proves nothing" failure, one level up.
    """
    md, inv, root = _mk(
        tmp_path,
        "## 1. Rules\nNever run `git stash` in a shared tree.\nUse `--mode=ci-parity`.\n",
    )
    monkeypatch.setattr(net, "check", lambda *a, **k: [])
    ok, msg = net.self_test(md, inv, root)
    assert not ok, f"self_test passed against a net that reports nothing: {msg}"


def test_inventory_coverage_reports_the_blind_spot(tmp_path):
    """The ratio must be REAL, not cosmetic. A row with no backticked token
    is unanchorable and silently skipped; the count of those IS the blind
    spot, and `main()` prints it with every verdict so a clean run is never
    read as 'no rule was lost'."""
    md, inv, root = _mk(tmp_path, "## 1. x\n")
    anchored, total = net.inventory_coverage(inv)
    assert total == 3, (anchored, total)   # three R- rows in the fixture
    assert anchored == 2, (anchored, total)  # R-02-01 has no code span
    assert total - anchored == 1


def test_uppercase_section_keys_are_parsed(tmp_path):
    """`R-PRE-*` rows (the preamble section) use an UPPERCASE key. A
    lowercase-only pattern dropped all 26 of them before anchoring ever ran
    — a blind spot inside the blind spot, found only by reconciling a
    reported 260 against a parsed 234."""
    inv = tmp_path / "knowledge" / "claude_md_rule_inventory_abc123.md"
    inv.parent.mkdir(parents=True, exist_ok=True)
    inv.write_text(
        "| id | section | rule | condition | verbatim |\n"
        "|---|---|---|---|---|\n"
        "| R-PRE-01 | PRE | Never run `git stash` in a shared tree. | always | YES |\n"
    )
    rows = net.parse_inventory(str(inv))
    assert [r["id"] for r in rows] == ["R-PRE-01"], rows


def test_an_UNDECLARED_file_does_not_mask_a_deletion(tmp_path):
    """Relocation is DECLARED, not inferred.

    This was two recursive globs over `knowledge/` and `docs/subsystems/`,
    so a rule whose anchor happened to be quoted ANYWHERE in those trees was
    silently marked "relocated" rather than "missing" — 3.8MB of masking
    surface where only ~39KB is real relocation targets, a 99% over-reach.
    Distinctive phrases are quoted all over the documentation, which is why
    requiring corpus-absence once found no self-test victim at all.

    Here `knowledge/some_other_doc.md` quotes the rule but is NOT a declared
    target, so the deletion must still be reported.
    """
    md, inv, root = _mk(
        tmp_path,
        "## 1. Rules\nUse `--mode=ci-parity`.\n",
        reloc={"knowledge/some_other_doc.md": "aside: never run `git stash` in a shared tree\n"},
    )
    findings = net.check(md, inv, root)
    assert [f["id"] for f in findings if f["rule"] == "rule-missing"] == ["R-01-01"], findings


def test_a_DECLARED_target_still_counts_as_relocation(tmp_path):
    """PAIRED RECOVERY: narrowing must not break the sanctioned method.
    The same content in a DECLARED target is a relocation, not a loss —
    otherwise every legitimate trim would report a wall of false findings,
    and the rational response to a noisy net is to stop reading it."""
    md, inv, root = _mk(
        tmp_path,
        "## 1. Rules\nUse `--mode=ci-parity`.\n",
        reloc={
            "knowledge/review_gate_incident_history.md": (
                "aside: never run `git stash` in a shared tree\n"
            )
        },
    )
    findings = net.check(md, inv, root)
    assert [f["id"] for f in findings if f["rule"] == "rule-missing"] == [], findings


def test_every_DECLARED_relocation_target_exists_on_disk():
    """The list is hand-maintained paths; `_relocation_corpus` skips an
    unreadable one SILENTLY — correctly, since a target named before its
    trim lands is normal during a multi-commit refactor. So nothing else
    would catch a TYPO or an upstream RENAME: masking dies for that file and
    the suite stays green.

    Measured: mutating any of the three names NOT hardcoded in another test
    left 16/16 passing. `worktree_integration_flow.md` has already been
    retitled once (2026-09-16), so the rename case is not hypothetical.
    """
    # The checkout this suite runs from (hooks/tests/ -> two levels up), not
    # `~/.claude`: from a clone that is not the live runtime the home-directory
    # copy is some other tree. In the deployed layout the two are the same.
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    missing = [
        rel for rel in net._RELOCATION_FILES
        if not os.path.isfile(os.path.join(root, rel))
    ]
    # The rule inventory (the artifact the targets are relocations FROM) is a
    # runtime-only file. A checkout WITH it must have every declared target --
    # that is the typo/rename case this test exists to catch, so it is never
    # skipped there. A bundle without the inventory has no rule net to protect,
    # so a target that is simply not shipped there is not a defect: skip, with
    # the reason (when every target happens to be present the assertion below
    # still runs).
    knowledge_dir = os.path.join(root, "knowledge")
    inventory_shipped = os.path.isdir(knowledge_dir) and any(
        name.startswith("claude_md_rule_inventory_") for name in os.listdir(knowledge_dir)
    )
    if missing and not inventory_shipped:
        pytest.skip(
            f"relocation target(s) {missing} not shipped in this checkout, and "
            "no knowledge/claude_md_rule_inventory_*.md is present either: the "
            "CLAUDE.md rule net's corpus is a runtime-only set"
        )
    assert not missing, (
        f"declared relocation target(s) not on disk: {missing} — fix the typo, "
        f"or drop the entry if the file was intentionally removed"
    )


# --- Ledger escape for `verbatim-changed` (pointer-index cut, 2026-10-21) -----
#
# INTENDED behaviour (module docstring): a VERBATIM-CRITICAL anchor that left
# CLAUDE.md is valid only when a relocation ledger carries a
# `rule_net_verbatim_moves` row for that exact rule id + anchor, with a
# non-empty `operator_ruling`, naming a REGISTERED relocation file that still
# holds the anchor text literally. Each clause below has its own RED control.

_CONTRACT_FILE = "knowledge/contract/07_git_discipline_hard_enforced.md"
_RULE_TEXT = "Hard rule: never run `git stash` in a shared tree.\n"


def _escape_row(**over) -> dict:
    row = {
        "rule": "R-01-01",
        "anchor": "git stash",
        "kept_in": _CONTRACT_FILE,
        "operator_ruling": "2026-10-21 pointer-index",
    }
    row.update(over)
    return row


def _write_ledger(root, rows, name: str = "u2.json", key: str = "rule_net_verbatim_moves") -> None:
    d = root / "knowledge" / "relocation_ledgers"
    d.mkdir(parents=True, exist_ok=True)
    (d / name).write_text(json.dumps({"unit": "U2", "rows": [], key: rows}))


def _verbatim_findings(findings) -> list[str]:
    return [f["id"] for f in findings if f["rule"] == "verbatim-changed"]


def _escape_fixture(tmp_path, rows, reloc=None):
    md, inv, root = _mk(
        tmp_path,
        "## 1. Rules\nUse `--mode=ci-parity`.\n",
        reloc=reloc if reloc is not None else {_CONTRACT_FILE: _RULE_TEXT},
    )
    _write_ledger(tmp_path, rows)
    return md, inv, root


def test_every_contract_section_file_is_a_registered_relocation_target():
    """The pointer-index cut moved every section body into knowledge/contract/;
    M1 and the net both read `_RELOCATION_FILES`, so an unregistered section file
    would read as `dest-not-in-rule-net` (M1) and as unrelocated text (net)."""
    contract_files = [r for r in net._RELOCATION_FILES if r.startswith("knowledge/contract/")]
    numbers = sorted(os.path.basename(r)[:2] for r in contract_files)
    assert numbers == ["00", "00"] + [f"{n:02d}" for n in range(1, 14)], contract_files


# U6a, 2026-10-22: the one enforcer file that received relocated rule text (the janitor block of
# knowledge/contract_history.md), mapped to the file the text came from. A file may be registered
# ONLY in the same commit as the text it receives, so the registration, the "Relocated verbatim
# from ..." marker and the copied TEXT are pinned together ON PURPOSE: a registration without its
# text (or text without its registration) fails here, and so does a copy that was reworded.
_U6A_RECEIVERS = {
    "scripts/disk_janitor.sh": "knowledge/contract_history.md",
}

# The block is located by its first and last sentence, never by line number.
_JANITOR_BLOCK_FIRST = "A permanent backstop reaper exists for when this rule is broken anyway or a worktree is"
_JANITOR_BLOCK_LAST = "\u226585%/\u226592% used and never deletes anything itself \u2014 see that module's own docstring."
# sha256 of the block's lines joined with "\n" (no trailing newline), taken on 2026-10-22 while
# knowledge/contract_history.md still held the source. It is a LITERAL on purpose: when U6 deletes
# the source from contract_history.md the copy in scripts/disk_janitor.sh is the only home of
# R-02-27, R-02-28 and R-02-30, and this pin is what still proves it was not edited.
_JANITOR_BLOCK_SHA256 = "9432252006b01a5f8dd1518822584cdb0d967b65566b0f2fbd71ad8e568c2ef5"


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _source_janitor_block(text: str) -> str | None:
    """The source block of knowledge/contract_history.md, from the line starting with the
    first sentence to the line ending with the last one; None when either is not found."""
    lines = text.splitlines()
    first = [i for i, ln in enumerate(lines) if ln.strip().startswith(_JANITOR_BLOCK_FIRST)]
    last = [i for i, ln in enumerate(lines) if ln.strip().endswith(_JANITOR_BLOCK_LAST)]
    if len(first) != 1 or len(last) != 1 or last[0] < first[0]:
        return None
    return "\n".join(lines[first[0] : last[0] + 1])


def _copied_janitor_block(text: str, source: str) -> str | None:
    """The comment block that follows the relocation marker, each line with its leading
    "# " removed; None when there is no marker."""
    lines = text.splitlines()
    marker = [
        i for i, ln in enumerate(lines) if ln.startswith(f"# Relocated verbatim from {source} on 2026-10-22")
    ]
    if len(marker) != 1:
        return None
    block: list[str] = []
    for ln in lines[marker[0] + 1 :]:
        if not ln.startswith("# "):
            break
        block.append(ln[2:])
    return "\n".join(block)


def _u6a_problems(registered, root: str) -> list[str]:
    problems: list[str] = []
    for rel, source in _U6A_RECEIVERS.items():
        if rel not in registered:
            problems.append(f"{rel}: not in _RELOCATION_FILES")
        try:
            with open(os.path.join(root, rel), "r", encoding="utf-8") as fh:
                text = fh.read()
        except OSError:
            problems.append(f"{rel}: unreadable")
            continue
        copied = _copied_janitor_block(text, source)
        if copied is None:
            problems.append(f"{rel}: lacks its relocation marker from {source}")
        elif _sha256(copied) != _JANITOR_BLOCK_SHA256:
            problems.append(f"{rel}: the text after its marker is not the text relocated from {source}")
    return problems


def _repo_root() -> str:
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def test_the_u6a_enforcer_file_is_registered_and_carries_the_text_it_received():
    assert _u6a_problems(net._RELOCATION_FILES, _repo_root()) == []


def test_the_janitor_pin_matches_the_source_while_the_source_still_holds_the_block():
    """Proves the literal pin above was taken from the real source text. Once U6 removes
    the block from contract_history.md there is nothing to compare, and the literal alone
    stands."""
    src_path = os.path.join(_repo_root(), "knowledge", "contract_history.md")
    try:
        with open(src_path, "r", encoding="utf-8") as fh:
            block = _source_janitor_block(fh.read())
    except OSError:
        block = None
    if block is None:
        pytest.skip("contract_history.md no longer holds the janitor block: the literal pin stands")
    assert _sha256(block) == _JANITOR_BLOCK_SHA256


def test_u6a_registration_without_its_text_or_text_without_its_registration_is_flagged(tmp_path):
    """PAIRED RED CONTROL for the case above, one failure shape each: (1) the registration
    dropped; (2) registered but the receiver has no marker and no text; (3) the marker kept
    but the text removed; (4) the marker and text kept but one word reworded."""
    root = _repo_root()
    rel = "scripts/disk_janitor.sh"
    source = _U6A_RECEIVERS[rel]
    kept = tuple(r for r in net._RELOCATION_FILES if r != rel)
    assert _u6a_problems(kept, root) == [f"{rel}: not in _RELOCATION_FILES"]

    target = tmp_path / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    marker = f"# Relocated verbatim from {source} on 2026-10-22 (context-prefix diet phase 2, U6a)\n"
    with open(os.path.join(root, rel), "r", encoding="utf-8") as fh:
        real = fh.read()
    real_block = _copied_janitor_block(real, source)
    assert real_block is not None
    commented = "".join(f"# {ln}\n" for ln in real_block.splitlines())

    target.write_text("# a receiver with no relocated text\n", encoding="utf-8")
    assert _u6a_problems(net._RELOCATION_FILES, str(tmp_path)) == [
        f"{rel}: lacks its relocation marker from {source}"
    ]
    target.write_text(marker + "\n# the next paragraph, not the relocated text\n", encoding="utf-8")
    assert _u6a_problems(net._RELOCATION_FILES, str(tmp_path)) == [
        f"{rel}: the text after its marker is not the text relocated from {source}"
    ]
    target.write_text(marker + commented.replace("reaper", "sweeper", 1), encoding="utf-8")
    assert _u6a_problems(net._RELOCATION_FILES, str(tmp_path)) == [
        f"{rel}: the text after its marker is not the text relocated from {source}"
    ]
    target.write_text(marker + commented, encoding="utf-8")
    assert _u6a_problems(net._RELOCATION_FILES, str(tmp_path)) == []  # the control can go green


def test_a_ledger_escape_row_with_an_operator_ruling_makes_the_verbatim_rule_valid(tmp_path):
    md, inv, root = _escape_fixture(tmp_path, [_escape_row()])
    assert net.check(md, inv, root) == []


def test_the_same_relocation_without_an_escape_row_still_flags(tmp_path):
    """PAIRED RED CONTROL for the case above: no ledger row -> flagged."""
    md, inv, root = _escape_fixture(tmp_path, [])
    assert _verbatim_findings(net.check(md, inv, root)) == ["R-01-01"]


@pytest.mark.parametrize(
    "ruling",
    [
        None,
        "",
        "   ",
        5,
        "2026-10-22 pointer-index",  # another date
        "2026-10-21 pointer-index ",  # exact string, not a stripped/prefix match
        "2026-10-21 pointer-index and anything else",
        "operator said so",
    ],
)
def test_an_escape_row_without_the_exact_operator_ruling_still_flags(tmp_path, ruling):
    """The escape is one operator ruling, not a free-text field: only the exact string
    "2026-10-21 pointer-index" counts."""
    row = _escape_row()
    if ruling is None:
        del row["operator_ruling"]
    else:
        row["operator_ruling"] = ruling
    md, inv, root = _escape_fixture(tmp_path, [row])
    assert _verbatim_findings(net.check(md, inv, root)) == ["R-01-01"]


@pytest.mark.parametrize("other", ["u1.json", "u2_workfile.json", "held.json", "u3.json", "anything.json"])
def test_an_escape_row_in_any_ledger_other_than_u2_json_does_not_count(tmp_path, other):
    """The escape is bound to knowledge/relocation_ledgers/u2.json only: a valid-looking
    row (right rule, anchor, kept_in and ruling) in another file of the directory, a
    workfile included, grants nothing. PAIRED with the case above where the same row in
    u2.json is honoured."""
    md, inv, root = _escape_fixture(tmp_path, [])
    _write_ledger(tmp_path, [_escape_row()], name=other)
    assert _verbatim_findings(net.check(md, inv, root)) == ["R-01-01"]
    _write_ledger(tmp_path, [_escape_row()], name="u2.json")
    assert net.check(md, inv, root) == []


def test_text_altered_in_the_relocation_file_still_flags(tmp_path):
    """The escape vouches for the text IN the named file. The anchor still exists
    in another registered target (so this is `verbatim-changed`, not
    `rule-missing`), but the file the row names no longer holds it."""
    md, inv, root = _escape_fixture(
        tmp_path,
        [_escape_row()],
        reloc={
            _CONTRACT_FILE: "Hard rule: never run the stash command in a shared tree.\n",
            "knowledge/review_gate_incident_history.md": _RULE_TEXT,
        },
    )
    assert _verbatim_findings(net.check(md, inv, root)) == ["R-01-01"]


def test_an_escape_row_for_another_rule_or_another_anchor_does_not_cover_this_one(tmp_path):
    for bad in (_escape_row(rule="R-01-99"), _escape_row(anchor="git stash pop")):
        md, inv, root = _escape_fixture(tmp_path, [bad])
        assert _verbatim_findings(net.check(md, inv, root)) == ["R-01-01"], bad


def test_an_escape_naming_an_unregistered_file_does_not_count(tmp_path):
    """`kept_in` must be a declared relocation target: an arbitrary file that
    happens to quote the text is exactly the masking surface the declared list
    exists to keep small."""
    md, inv, root = _escape_fixture(
        tmp_path,
        [_escape_row(kept_in="knowledge/some_other_doc.md")],
        reloc={
            "knowledge/some_other_doc.md": _RULE_TEXT,
            "knowledge/review_gate_incident_history.md": _RULE_TEXT,
        },
    )
    assert _verbatim_findings(net.check(md, inv, root)) == ["R-01-01"]


def test_an_escape_never_rescues_a_rule_missing_everywhere(tmp_path):
    md, inv, root = _escape_fixture(tmp_path, [_escape_row()], reloc={_CONTRACT_FILE: "nothing relevant\n"})
    findings = net.check(md, inv, root)
    assert [f["id"] for f in findings if f["rule"] == "rule-missing"] == ["R-01-01"], findings
    assert _verbatim_findings(findings) == []


def test_a_malformed_or_foreign_ledger_never_raises_and_grants_nothing(tmp_path):
    md, inv, root = _escape_fixture(tmp_path, [])
    d = tmp_path / "knowledge" / "relocation_ledgers"
    (d / "broken.json").write_text("{not json")
    (d / "held.json").write_text(json.dumps({"held": []}))
    (d / "list.json").write_text(json.dumps([_escape_row()]))
    (d / "wrongkey.json").write_text(json.dumps({"rows": [_escape_row()]}))
    (d / "notrows.json").write_text(json.dumps({"rule_net_verbatim_moves": "R-01-01"}))
    assert _verbatim_findings(net.check(md, inv, root)) == ["R-01-01"]


def test_the_escape_is_read_from_the_given_root_only(tmp_path):
    """Anti-leak, like the relocation corpus: the real ~/.claude carries dozens
    of escape rows; a fixture root with no ledger directory must see none."""
    empty_root = tmp_path / "emptyroot"
    empty_root.mkdir()
    assert net._load_escapes(str(empty_root)) == []
    real = net._load_escapes(os.path.expanduser("~/.claude"))
    if real:  # present in the runtime checkout; absent in a bundle without ledgers
        assert all(isinstance(r, dict) for r in real)


def test_the_live_contract_is_clean_against_the_pinned_inventory():
    """Integration proof on the real files: every anchored inventory rule is in
    the index or a registered relocation file, and every VERBATIM-CRITICAL anchor
    that left CLAUDE.md is covered by a valid ledger escape row. Skipped (with the
    reason) in a checkout that does not ship the runtime-only inventory."""
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    knowledge = os.path.join(root, "knowledge")
    inventories = sorted(
        n for n in (os.listdir(knowledge) if os.path.isdir(knowledge) else [])
        if n.startswith("claude_md_rule_inventory_")
    )
    if not inventories or not os.path.isfile(os.path.join(root, "CLAUDE.md")):
        pytest.skip("runtime-only rule inventory / CLAUDE.md not shipped in this checkout")
    findings = net.check(
        os.path.join(root, "CLAUDE.md"), os.path.join(knowledge, inventories[-1]), root
    )
    assert findings == [], findings[:5]


# --- Phase 2 pruning pass (context-prefix diet, plan v2 section 3.2 item 1, 2026-10-21) -------
#
# INTENDED behaviour (module docstring, "ARCHIVED"): HISTORY text leaves the binding corpus
# into the phase 2 archive, which is NOT a registered relocation file. A `sanctioned_archive`
# row in u2.json makes ONE archived rule "sanctioned absent", and only when (a) the ruling is
# exactly "2026-10-21 phase2-prune", (b) the rule is not VERBATIM-CRITICAL, (c) the anchor
# literally sits in the archive, and (d) the named unit ledger holds a superseded/dead row for
# the same rule id carrying an authority. Every refusal below is paired with a recovery that
# is clean once the defect is fixed.

_ARCHIVE_FILE = "knowledge/archive/phase2_moved_2026-10-21.md"
_PHASE2 = "2026-10-21 phase2-prune"
_POINTER = "2026-10-21 pointer-index"
_ARCHIVED_TEXT = "Prefer `--mode=ci-parity` for local CI.\n"
_VC_ARCHIVED_TEXT = "Hard rule: never run `git stash` in a shared tree.\n"
# R-03-01 / R-03-02 carry no code span, so the net cannot anchor them; the first is
# VERBATIM-CRITICAL, the second is not.
_ARCHIVE_INVENTORY = _INVENTORY + (
    "| R-03-01 | 03 | A load-bearing prose rule with no code span. | always | YES |\n"
    "| R-03-02 | 03 | A paraphrase-safe prose rule with no code span. | always | no |\n"
)
_NO_VC_BODY = "## 1. Rules\nNever run `git stash` in a shared tree.\n"


def _archive_row(**over) -> dict:
    row = {
        "kind": "sanctioned_archive",
        "rule": "R-01-02",
        "anchor": "--mode=ci-parity",
        "archive_file": _ARCHIVE_FILE,
        "operator_ruling": _PHASE2,
        "ledger": "u6.json",
    }
    row.update(over)
    return row


def _authority_row(**over) -> dict:
    row = {
        "id": "R-01-02",
        "reason": "superseded",
        "text": "Prefer `--mode=ci-parity` for local CI.",
        "authority": "#123",
    }
    row.update(over)
    return row


def _write_unit_ledger(root, name: str, rows) -> None:
    d = root / "knowledge" / "relocation_ledgers"
    d.mkdir(parents=True, exist_ok=True)
    (d / name).write_text(json.dumps({"unit": "U6", "rows": rows}))


def _archive_fixture(
    tmp_path,
    rows,
    *,
    ledgers=None,
    archive_text=_ARCHIVED_TEXT,
    claude_body=_NO_VC_BODY,
    extra_files=None,
    inventory=_ARCHIVE_INVENTORY,
):
    """CLAUDE.md holds R-01-01's anchor; R-01-02's anchor (`--mode=ci-parity`) is only in the
    archive. u2.json carries `rows`; `ledgers` maps unit-ledger file name -> rows (default:
    u6.json with a valid superseded row for R-01-02)."""
    reloc = {}
    if archive_text is not None:
        reloc[_ARCHIVE_FILE] = archive_text
    reloc.update(extra_files or {})
    md, inv, root = _mk(tmp_path, claude_body, inventory=inventory, reloc=reloc)
    _write_ledger(tmp_path, rows)
    for name, lrows in (ledgers if ledgers is not None else {"u6.json": [_authority_row()]}).items():
        _write_unit_ledger(tmp_path, name, lrows)
    return md, inv, root


def _rules(findings) -> list[tuple[str, str]]:
    return [(f["rule"], f["id"]) for f in findings]


def _refused(findings) -> list[dict]:
    return [f for f in findings if f["rule"] == "sanctioned-archive-refused"]


def test_the_escape_rulings_are_a_closed_pair():
    """A tuple of exactly two strings, not a prefix or a free-text field: widening it is a
    deliberate edit that this test (and the reviewer) will see."""
    assert net._ESCAPE_RULING == (_POINTER, _PHASE2)
    assert (net._MOVE_RULING, net._ARCHIVE_RULING) == (_POINTER, _PHASE2)


def test_each_ruling_belongs_to_its_own_row_kind(tmp_path):
    """A re-pointed (moved) row carries the pointer-index ruling and only that; the phase 2
    string is for archive rows. PAIRED: the same moved row with the pointer ruling is honoured."""
    md, inv, root = _escape_fixture(tmp_path, [_escape_row(operator_ruling=_PHASE2)])
    assert _verbatim_findings(net.check(md, inv, root)) == ["R-01-01"]
    _write_ledger(tmp_path, [_escape_row(operator_ruling=_POINTER)])
    assert net.check(md, inv, root) == []


def test_the_phase2_archive_is_not_a_registered_relocation_target():
    """RB1: archived text must never satisfy another rule's anchor. Registering the archive
    flips this RED (and the next test shows why)."""
    assert _ARCHIVE_FILE not in net._RELOCATION_FILES
    assert net._ARCHIVE_FILE == _ARCHIVE_FILE


def test_registering_the_archive_would_hide_a_loss(tmp_path, monkeypatch):
    """Why the archive is not registered: with it registered an archived rule is 'present'
    with NO ledger row at all. Unregistered, the same rule is rule-missing."""
    md, inv, root = _archive_fixture(tmp_path, [], ledgers={})
    assert _rules(net.check(md, inv, root)) == [("rule-missing", "R-01-02")]
    monkeypatch.setattr(net, "_RELOCATION_FILES", net._RELOCATION_FILES + (_ARCHIVE_FILE,))
    assert net.check(md, inv, root) == []


@pytest.mark.parametrize("reason", ["superseded", "dead"])
def test_an_archived_rule_with_a_valid_row_and_authority_is_sanctioned_absent(tmp_path, reason):
    md, inv, root = _archive_fixture(
        tmp_path, [_archive_row()], ledgers={"u6.json": [_authority_row(reason=reason)]}
    )
    assert net.check(md, inv, root) == []


def test_the_same_archived_rule_without_a_row_is_rule_missing(tmp_path):
    """PAIRED RED CONTROL for the case above: text in the archive, no row -> rule-missing."""
    md, inv, root = _archive_fixture(tmp_path, [])
    assert _rules(net.check(md, inv, root)) == [("rule-missing", "R-01-02")]


def test_a_verbatim_critical_rule_cannot_be_archived(tmp_path):
    """Plan 3.2 item 1 (e): a VERBATIM-CRITICAL rule can only be re-pointed. The row is
    otherwise perfect (right ruling, anchor in the archive, authority row present) and is
    still refused, naming the rule id; the rule stays rule-missing (not rescued)."""
    md, inv, root = _archive_fixture(
        tmp_path,
        [_archive_row(rule="R-01-01", anchor="git stash")],
        claude_body="## 1. Rules\nUse `--mode=ci-parity`.\n",
        archive_text=_VC_ARCHIVED_TEXT,
        ledgers={"u6.json": [_authority_row(id="R-01-01", text=_VC_ARCHIVED_TEXT)]},
    )
    findings = net.check(md, inv, root)
    refused = _refused(findings)
    assert [f["id"] for f in refused] == ["R-01-01"]
    assert "VERBATIM-CRITICAL" in refused[0]["detail"] and "R-01-01" in refused[0]["detail"]
    assert ("rule-missing", "R-01-01") in _rules(findings)


def test_a_verbatim_critical_rule_is_repointed_instead_of_archived(tmp_path):
    """PAIRED RECOVERY for the case above: the same rule, anchor now kept in a registered
    file under a plain moved row (pointer-index ruling) -> clean."""
    md, inv, root = _archive_fixture(
        tmp_path,
        [_archive_row(rule="R-01-01", anchor="git stash")],
        claude_body="## 1. Rules\nUse `--mode=ci-parity`.\n",
        archive_text=_VC_ARCHIVED_TEXT,
        ledgers={"u6.json": [_authority_row(id="R-01-01", text=_VC_ARCHIVED_TEXT)]},
        extra_files={_CONTRACT_FILE: _RULE_TEXT},
    )
    assert _refused(net.check(md, inv, root))
    _write_ledger(tmp_path, [_escape_row()])
    assert net.check(md, inv, root) == []


def test_an_archive_row_cannot_double_as_a_moved_row(tmp_path):
    """A `sanctioned_archive` row that also carries a registered `kept_in` for a
    VERBATIM-CRITICAL rule must not be read as a moved row: the VC anchor is in a registered
    file, so a moved-row reading would waive verbatim-changed."""
    row = _archive_row(rule="R-01-01", anchor="git stash", kept_in=_CONTRACT_FILE)
    md, inv, root = _archive_fixture(
        tmp_path,
        [row],
        claude_body="## 1. Rules\nUse `--mode=ci-parity`.\n",
        archive_text=_VC_ARCHIVED_TEXT,
        ledgers={"u6.json": [_authority_row(id="R-01-01", text=_VC_ARCHIVED_TEXT)]},
        extra_files={_CONTRACT_FILE: _RULE_TEXT},
    )
    found = _rules(net.check(md, inv, root))
    assert ("verbatim-changed", "R-01-01") in found
    assert ("sanctioned-archive-refused", "R-01-01") in found
    # PAIRED: the same row as a plain moved row (no kind, pointer ruling) is honoured.
    _write_ledger(tmp_path, [_escape_row()])
    assert net.check(md, inv, root) == []


def test_a_verbatim_critical_rule_the_net_cannot_anchor_is_still_refused(tmp_path):
    """R-03-01 has no code span (the net cannot anchor it) but is flagged VERBATIM-CRITICAL
    in the inventory; the flag is read for EVERY inventory row. PAIRED: R-03-02, the
    unanchorable non-critical rule, is accepted (no refusal, no finding about it)."""
    archive_text = "moved prose of R-03-01\nmoved prose of R-03-02\n"
    md, inv, root = _archive_fixture(
        tmp_path,
        [_archive_row(rule="R-03-01", anchor="moved prose of R-03-01")],
        archive_text=archive_text,
        ledgers={"u6.json": [_authority_row(id="R-03-01", text="moved prose of R-03-01")]},
    )
    refused = _refused(net.check(md, inv, root))
    assert [f["id"] for f in refused] == ["R-03-01"] and "VERBATIM-CRITICAL" in refused[0]["detail"]
    _write_ledger(tmp_path, [_archive_row(rule="R-03-02", anchor="moved prose of R-03-02")])
    _write_unit_ledger(
        tmp_path, "u6.json", [_authority_row(id="R-03-02", text="moved prose of R-03-02")]
    )
    assert [f for f in net.check(md, inv, root) if f["id"] in ("R-03-01", "R-03-02")] == []


_BAD_AUTHORITY_LEDGERS = {
    "ledger-file-absent": None,
    "no-rows": [],
    "row-for-another-rule": [_authority_row(id="R-01-99")],
    "row-without-id": [{k: v for k, v in _authority_row().items() if k != "id"}],
    "reason-duplicate": [_authority_row(reason="duplicate")],
    "reason-edited": [_authority_row(reason="edited")],
    "no-authority": [{k: v for k, v in _authority_row().items() if k != "authority"}],
    "blank-authority": [_authority_row(authority="   ")],
    "empty-authority": [_authority_row(authority="")],
    "weak-authority": [_authority_row(authority="ok")],
    "non-string-authority": [_authority_row(authority=123)],
    "non-dict-row": ["R-01-02"],
}


@pytest.mark.parametrize("key", sorted(_BAD_AUTHORITY_LEDGERS))
def test_an_archive_row_without_a_matching_authority_row_is_refused(tmp_path, key):
    """Plan 3.2 item 1 (e): the unit's M1 ledger must hold a superseded/dead row for the same
    rule id carrying an authority. Each defect refuses the row (and leaves the rule
    rule-missing); PAIRED RECOVERY: once the matching row exists the same row counts."""
    rows = _BAD_AUTHORITY_LEDGERS[key]
    md, inv, root = _archive_fixture(
        tmp_path, [_archive_row()], ledgers={} if rows is None else {"u6.json": rows}
    )
    findings = net.check(md, inv, root)
    assert [f["id"] for f in _refused(findings)] == ["R-01-02"], findings
    assert ("rule-missing", "R-01-02") in _rules(findings)
    _write_unit_ledger(tmp_path, "u6.json", [_authority_row()])
    assert net.check(md, inv, root) == []


_TEXT_DEFECTS = {
    "text-absent": {"text": None},
    "text-blank": {"text": "   "},
    "text-non-string": {"text": ["Prefer `--mode=ci-parity` for local CI."]},
    "text-quotes-other-sentence": {"text": "Prefer the continuous-integration mode for local CI."},
    "anchor-case-differs": {"text": "Prefer `--MODE=CI-PARITY` for local CI."},
}


@pytest.mark.parametrize("key", sorted(_TEXT_DEFECTS))
def test_the_authority_row_must_quote_text_containing_the_archived_anchor(tmp_path, key):
    """Plan hardening: a matching free-text `id` plus an authority is not enough; the row's
    quoted `text` must contain the anchor, so it provably accounts for the removed text.
    PAIRED RECOVERY: with the anchor in the quote the same row counts."""
    row = _authority_row()
    over = _TEXT_DEFECTS[key]
    if over["text"] is None:
        del row["text"]
    else:
        row["text"] = over["text"]
    md, inv, root = _archive_fixture(tmp_path, [_archive_row()], ledgers={"u6.json": [row]})
    findings = net.check(md, inv, root)
    assert [f["id"] for f in _refused(findings)] == ["R-01-02"], findings
    assert "text" in _refused(findings)[0]["detail"] and ("rule-missing", "R-01-02") in _rules(findings)
    _write_unit_ledger(tmp_path, "u6.json", [_authority_row()])
    assert net.check(md, inv, root) == []


def test_the_quoted_text_is_matched_with_whitespace_collapsed_and_any_matching_row_counts(tmp_path):
    """An M1 quote is line-wrapped markdown, so whitespace runs are collapsed on both sides;
    "at least one" matching row is enough even when an earlier row for the same id is not."""
    anchor = "run the ci parity mode"  # an anchor with inner spaces, wrapped in the ledger quote
    inventory = _ARCHIVE_INVENTORY.replace(
        "| R-01-02 | 01 | Prefer `--mode=ci-parity` for local CI. | when running CI | no |",
        f"| R-01-02 | 01 | Prefer `{anchor}` for local CI. | when running CI | no |",
    )
    assert anchor in inventory
    md, inv, root = _archive_fixture(
        tmp_path,
        [_archive_row(anchor=anchor)],
        archive_text=f"Prefer `{anchor}` for local CI.\n",
        inventory=inventory,
        ledgers={
            "u6.json": [
                _authority_row(text="an unrelated sentence"),
                _authority_row(text="Prefer `run the\n    ci   parity\tmode` for local CI."),
            ]
        },
    )
    assert net.check(md, inv, root) == []
    _write_unit_ledger(tmp_path, "u6.json", [_authority_row(text="an unrelated sentence")])  # PAIRED
    assert [f["id"] for f in _refused(net.check(md, inv, root))] == ["R-01-02"]


_SHARED_INVENTORY = _INVENTORY + (
    "| R-04-01 | 04 | The critical rule that names `shared/anchor.py` first. | always | YES |\n"
    "| R-04-02 | 04 | The paraphrase-safe rule that names `shared/anchor.py` too. | always | no |\n"
)
_SHARED_ANCHOR = "shared/anchor.py"
_SHARED_TEXT = f"Both rules name `{_SHARED_ANCHOR}`.\n"


def _shared_anchor_fixture(tmp_path, rows, **kw):
    """R-04-01 (VERBATIM-CRITICAL) and R-04-02 (not) share one anchor, gone from CLAUDE.md
    and every registered file; it sits only in the archive. u6.json holds a valid
    superseded row for R-04-02 ONLY."""
    kw.setdefault("archive_text", _SHARED_TEXT)
    kw.setdefault("inventory", _SHARED_INVENTORY)
    kw.setdefault("claude_body", _NO_VC_BODY + "Use `--mode=ci-parity`.\n")  # R-01-01/02 present
    kw.setdefault("ledgers", {"u6.json": [_authority_row(id="R-04-02", text=_SHARED_TEXT)]})
    return _archive_fixture(tmp_path, rows, **kw)


def test_an_archive_row_for_a_non_critical_rule_cannot_hide_a_critical_rule_sharing_its_anchor(tmp_path):
    """Sanctioning is per rule id, never per anchor. The live inventory has six anchors shared
    by a critical and a non-critical rule (for example `git commit -a`, `record_review.py`).
    A valid archive row for R-04-02 makes R-04-02 sanctioned absent and nothing else: the
    VERBATIM-CRITICAL R-04-01, same anchor, is still rule-missing. A mutant that pools the
    sanctioned anchors across rule ids turns this RED."""
    md, inv, root = _shared_anchor_fixture(
        tmp_path, [_archive_row(rule="R-04-02", anchor=_SHARED_ANCHOR)]
    )
    findings = net.check(md, inv, root)
    assert _rules(findings) == [("rule-missing", "R-04-01")], findings


def test_a_critical_rule_sharing_an_archived_anchor_is_repointed_not_hidden(tmp_path):
    """PAIRED RECOVERY: the critical rule's own moved row (anchor kept in a registered file)
    makes it clean, with the non-critical rule's archive row still in place."""
    md, inv, root = _shared_anchor_fixture(
        tmp_path,
        [_archive_row(rule="R-04-02", anchor=_SHARED_ANCHOR)],
        extra_files={_CONTRACT_FILE: _SHARED_TEXT},
    )
    # the registered file holds the anchor, so the non-critical rule is simply present; the
    # critical one left CLAUDE.md and needs its own moved row
    assert _rules(net.check(md, inv, root)) == [("verbatim-changed", "R-04-01")]
    _write_ledger(
        tmp_path,
        [
            _archive_row(rule="R-04-02", anchor=_SHARED_ANCHOR),
            _escape_row(rule="R-04-01", anchor=_SHARED_ANCHOR),
        ],
    )
    assert net.check(md, inv, root) == []


@pytest.mark.parametrize(
    "authority",
    ["#123", "commit 970dfdd", 'operator: "Use ultracode and begin implementing the plan."'],
)
def test_each_m1_authority_shape_counts(tmp_path, authority):
    md, inv, root = _archive_fixture(
        tmp_path, [_archive_row()], ledgers={"u6.json": [_authority_row(authority=authority)]}
    )
    assert net.check(md, inv, root) == []


def test_the_authority_shapes_mirror_the_m1_checker(monkeypatch):
    """`_valid_authority` mirrors scripts/relocation/ledger.py valid_authority; while that
    tree is present the two must agree on every shape."""
    import importlib

    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    scripts = os.path.join(root, "scripts")
    if not os.path.isfile(os.path.join(scripts, "relocation", "ledger.py")):
        pytest.skip("scripts/relocation is not shipped in this checkout")
    monkeypatch.syspath_prepend(scripts)
    try:
        ledger = importlib.import_module("relocation.ledger")
    except ImportError:
        pytest.skip("scripts/relocation.ledger is not importable here")
    samples = [
        None, 123, "", "  ", "ok", "#6", "#123", "gh #123 ruling", "970dfdd", "abcdef1", "abcdefg",
        "deadbeef", "1234567", "commit 970dfddb3245438aade11aaebcbfd29899806db7",
        '"short"', '"a quoted operator sentence"', "'single quoted operator sentence'",
        'operator: "Use ultracode and begin implementing the plan."',
    ]
    for sample in samples:
        assert net._valid_authority(sample) == ledger.valid_authority(sample), sample


def test_the_matching_row_in_a_different_ledger_file_does_not_count(tmp_path):
    """The row names its authority ledger; a matching row in ANY OTHER ledger file does not
    count. PAIRED: naming that other file makes it count."""
    md, inv, root = _archive_fixture(
        tmp_path,
        [_archive_row(ledger="u6.json")],
        ledgers={"u6.json": [], "u7.json": [_authority_row()]},
    )
    assert [f["id"] for f in _refused(net.check(md, inv, root))] == ["R-01-02"]
    _write_ledger(tmp_path, [_archive_row(ledger="u7.json")])
    assert net.check(md, inv, root) == []


@pytest.mark.parametrize(
    "ref",
    [
        "../relocation_ledgers/u6.json",
        "sub/u6.json",
        "/abs/u6.json",
        "u6_workfile.json",
        "held.json",
        "layer_copies.json",
        "u6",
        "u6.JSON",
        "u6.json.bak",
        "",
        None,
        6,
        ["u6.json"],
    ],
)
def test_an_archive_row_may_only_name_a_plain_unit_ledger_file(tmp_path, ref):
    """A workfile, held.json, layer_copies.json, a path or a non-json name never qualifies,
    even when a file by that name holds a perfectly matching row. PAIRED: u6.json counts."""
    good = [_authority_row()]
    md, inv, root = _archive_fixture(
        tmp_path,
        [_archive_row(ledger=ref)],
        ledgers={"u6_workfile.json": good, "held.json": good, "layer_copies.json": good, "u6.json.bak": good},
    )
    findings = net.check(md, inv, root)
    assert [f["id"] for f in _refused(findings)] == ["R-01-02"], findings
    _write_unit_ledger(tmp_path, "u6.json", good)
    _write_ledger(tmp_path, [_archive_row(ledger="u6.json")])
    assert net.check(md, inv, root) == []


def test_a_malformed_authority_ledger_refuses_and_never_raises(tmp_path):
    md, inv, root = _archive_fixture(tmp_path, [_archive_row()], ledgers={})
    d = tmp_path / "knowledge" / "relocation_ledgers"
    for body in ("{not json", json.dumps([_authority_row()]), json.dumps({"rows": "R-01-02"})):
        (d / "u6.json").write_text(body)
        assert [f["id"] for f in _refused(net.check(md, inv, root))] == ["R-01-02"], body
    _write_unit_ledger(tmp_path, "u6.json", [_authority_row()])
    assert net.check(md, inv, root) == []


@pytest.mark.parametrize(
    "ruling",
    [
        _POINTER,  # the other kind's ruling
        None,
        "",
        "   ",
        "2026-10-21 phase2-prune ",  # exact string, not stripped
        " 2026-10-21 phase2-prune",
        "2026-10-22 phase2-prune",  # another date
        "2026-10-21 phase2_prune",
        "2026-10-21 phase-2-prune",
        "phase2-prune",
        "2026-10-21 phase2-prune and more",
        "2026-10-21 phase3-prune",
        ["2026-10-21 phase2-prune"],  # unhashable / wrong type must refuse, never raise
        {"ruling": _PHASE2},
        True,
    ],
)
def test_an_archive_row_with_a_different_ruling_string_is_refused(tmp_path, ruling):
    row = _archive_row()
    if ruling is None:
        del row["operator_ruling"]
    else:
        row["operator_ruling"] = ruling
    md, inv, root = _archive_fixture(tmp_path, [row])
    findings = net.check(md, inv, root)
    assert [f["id"] for f in _refused(findings)] == ["R-01-02"], findings
    assert "operator_ruling" in _refused(findings)[0]["detail"]
    assert ("rule-missing", "R-01-02") in _rules(findings)
    _write_ledger(tmp_path, [_archive_row()])  # PAIRED RECOVERY: the exact string
    assert net.check(md, inv, root) == []


@pytest.mark.parametrize("other", ["u1.json", "u2_workfile.json", "held.json", "u3.json", "anything.json"])
def test_an_archive_row_in_a_ledger_other_than_u2_json_is_not_read(tmp_path, other):
    """The loader reads u2.json only: a perfect row anywhere else grants nothing (and is not
    even seen). PAIRED: the same row in u2.json is honoured."""
    md, inv, root = _archive_fixture(tmp_path, [])
    _write_ledger(tmp_path, [_archive_row()], name=other)
    assert _rules(net.check(md, inv, root)) == [("rule-missing", "R-01-02")]
    _write_ledger(tmp_path, [_archive_row()], name="u2.json")
    assert net.check(md, inv, root) == []


def test_the_archive_row_must_name_the_pinned_archive_file(tmp_path):
    """A lookalike archive that really holds the text does not do: `archive_file` is the one
    pinned path. PAIRED: the pinned path counts."""
    other = "knowledge/archive/other_moved.md"
    md, inv, root = _archive_fixture(
        tmp_path, [_archive_row(archive_file=other)], extra_files={other: _ARCHIVED_TEXT}
    )
    assert [f["id"] for f in _refused(net.check(md, inv, root))] == ["R-01-02"]
    _write_ledger(tmp_path, [_archive_row()])
    assert net.check(md, inv, root) == []


@pytest.mark.parametrize("archive_text", [None, "# header only\n", "Prefer the ci parity mode.\n"])
def test_the_anchor_must_literally_sit_in_the_archive_file(tmp_path, archive_text):
    """Absent archive file, header-only archive and altered text all mean the text was lost,
    not moved. PAIRED: with the text in place the same row counts."""
    md, inv, root = _archive_fixture(tmp_path, [_archive_row()], archive_text=archive_text)
    findings = net.check(md, inv, root)
    assert [f["id"] for f in _refused(findings)] == ["R-01-02"]
    assert "not literally in" in _refused(findings)[0]["detail"]
    (tmp_path / _ARCHIVE_FILE).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / _ARCHIVE_FILE).write_text(_ARCHIVED_TEXT)
    assert net.check(md, inv, root) == []


@pytest.mark.parametrize("anchor", ["ci-parity", "--mode=ci-parity ", "--mode=ci-parity for local CI", ""])
def test_the_archive_row_anchor_must_equal_the_inventory_anchor(tmp_path, anchor):
    """Re-pinning an inventory anchor invalidates its escape, like a moved row. The weaker
    anchors below all literally sit in the archive text. PAIRED: the exact anchor counts."""
    md, inv, root = _archive_fixture(tmp_path, [_archive_row(anchor=anchor)])
    assert [f["id"] for f in _refused(net.check(md, inv, root))] == ["R-01-02"]
    _write_ledger(tmp_path, [_archive_row()])
    assert net.check(md, inv, root) == []


def test_an_archive_row_for_a_rule_not_in_the_inventory_is_refused(tmp_path):
    md, inv, root = _archive_fixture(
        tmp_path,
        [_archive_row(rule="R-09-99")],
        ledgers={"u6.json": [_authority_row(id="R-09-99")]},  # text holds the anchor: only the rule id is wrong
    )
    findings = net.check(md, inv, root)
    assert [f["id"] for f in _refused(findings)] == ["R-09-99"]
    assert ("rule-missing", "R-01-02") in _rules(findings)  # the real rule is not rescued
    _write_ledger(tmp_path, [_archive_row()])
    _write_unit_ledger(tmp_path, "u6.json", [_authority_row()])
    assert net.check(md, inv, root) == []


def test_a_refused_archive_row_is_a_finding_even_when_its_rule_is_present(tmp_path):
    """Never silently ignored: R-01-02's anchor is still in CLAUDE.md, so nothing is missing,
    yet a bad row is reported. PAIRED: the same row made valid is clean."""
    body = _NO_VC_BODY + "Use `--mode=ci-parity`.\n"
    md, inv, root = _archive_fixture(tmp_path, [_archive_row(operator_ruling="x")], claude_body=body)
    assert _rules(net.check(md, inv, root)) == [("sanctioned-archive-refused", "R-01-02")]
    _write_ledger(tmp_path, [_archive_row()])
    assert net.check(md, inv, root) == []


@pytest.mark.parametrize("kind", ["sanctioned-archive", "SANCTIONED_ARCHIVE", "archive", "", 7, ["sanctioned_archive"]])
def test_a_row_of_unknown_kind_is_a_finding_and_grants_nothing(tmp_path, kind):
    md, inv, root = _archive_fixture(tmp_path, [_archive_row(kind=kind)])
    found = _rules(net.check(md, inv, root))
    assert ("escape-row-invalid", "R-01-02") in found and ("rule-missing", "R-01-02") in found
    _write_ledger(tmp_path, [_archive_row()])  # PAIRED: the right kind
    assert net.check(md, inv, root) == []


def test_one_bad_archive_row_does_not_spoil_a_good_one(tmp_path):
    """Rows are judged one by one: the refused row is reported, the valid row still counts."""
    md, inv, root = _archive_fixture(
        tmp_path,
        [_archive_row(rule="R-03-02", anchor="moved prose of R-03-02", operator_ruling="x"), _archive_row()],
        archive_text=_ARCHIVED_TEXT + "moved prose of R-03-02\n",
        ledgers={"u6.json": [_authority_row(), _authority_row(id="R-03-02")]},
    )
    findings = net.check(md, inv, root)
    assert _rules(findings) == [("sanctioned-archive-refused", "R-03-02")]


def test_the_readme_archive_example_row_is_copyable():
    """The README's `sanctioned_archive` example names the inventory's exact anchor for a
    non-critical rule, the exact ruling and the pinned archive file, so a row copied from
    it is not refused for those reasons."""
    import glob
    import re

    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    readme = os.path.join(root, "knowledge", "relocation_ledgers", "README.md")
    inventories = sorted(glob.glob(os.path.join(root, "knowledge", "claude_md_rule_inventory_*.md")))
    if not os.path.isfile(readme) or not inventories:
        pytest.skip("runtime-only README / inventory not shipped in this checkout")
    with open(readme, "r", encoding="utf-8") as fh:
        m = re.search(r'```json\n(\{"kind": "sanctioned_archive".*?\})\n```', fh.read(), re.S)
    assert m, "the README no longer shows a sanctioned_archive example row"
    row = json.loads(m.group(1))
    entry = net._inventory_index(inventories[-1])[row["rule"]]
    assert row["anchor"] == entry["anchor"] and not entry["verbatim"]
    assert row["operator_ruling"] == net._ARCHIVE_RULING and row["archive_file"] == net._ARCHIVE_FILE


def test_the_phase2_archive_exists_with_a_header_and_a_size_budget():
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    archive = os.path.join(root, _ARCHIVE_FILE)
    budgets_path = os.path.join(root, "knowledge", "size_budgets.json")
    if not os.path.isfile(archive) or not os.path.isfile(budgets_path):
        pytest.skip("runtime-only archive / size budgets not shipped in this checkout")
    with open(archive, "r", encoding="utf-8") as fh:
        lines = fh.read().splitlines()
    assert lines[0].startswith("# ") and len(lines) >= 2
    with open(budgets_path, "r", encoding="utf-8") as fh:
        budgets = json.load(fh)["budgets"]
    assert _ARCHIVE_FILE in budgets
    assert os.path.getsize(archive) <= budgets[_ARCHIVE_FILE]["bytes"]
