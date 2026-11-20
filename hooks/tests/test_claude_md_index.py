"""Shape tests for the pointer-index CLAUDE.md (operator directive 2026-10-21, GH OtherApp #nnnn).

Spec source: the directive ("an index of pointers that directs our agents where they
need to go") and the context-prefix plan's 2026-10-21 addendum: CLAUDE.md keeps the
title, a short preamble, the four non-negotiables as one-liners, the 14 `## N.`
headings in order (other files and checkers key on them), and ONE pointer line per
section naming the file that holds the section's text. Each section body lives
verbatim in knowledge/contract/NN_<slug>.md.

These assert the INTENDED shape, not a snapshot of today's bytes: a section that loses
its pointer, a pointer whose target is missing or lacks the section heading, or an
index that regrows past the ceiling, is the regression they exist to catch.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CLAUDE_MD = ROOT / "CLAUDE.md"
CONTRACT_DIR = ROOT / "knowledge" / "contract"

# The addendum's target was 6,144 B; the coordinator raised the ceiling to 8,192 B on
# 2026-10-21 to fit four extra always-on one-liners. A regrowth guard, not a goal.
INDEX_BYTE_CEILING = 8192
THIN_MARKER = "# Operating Contract (thin)"
POINTER = re.compile(r'^->\s+(?P<path>\S+)\s+§"(?P<heading>[^"]+)"\s+-\s+read when\s+(?P<trigger>\S.*)$')
RELOCATION_LINE = "Relocated verbatim from ~/.claude/CLAUDE.md on 2026-10-21 (operator directive, GH OtherApp #nnnn)."


@pytest.fixture(scope="module")
def index_text() -> str:
    if not CLAUDE_MD.is_file():
        pytest.skip("no CLAUDE.md in this checkout")
    text = CLAUDE_MD.read_text(encoding="utf-8")
    if any(line.startswith(THIN_MARKER) for line in text.splitlines()):
        pytest.skip("thin public contract (the long-form contract is docs/OPERATING_CONTRACT.md): no index shape to check")
    if not CONTRACT_DIR.is_dir():
        pytest.skip("knowledge/contract/ is not shipped in this checkout")
    return text


def _sections(text: str) -> dict[int, list[str]]:
    """{N: non-blank lines under `## N.` up to the next `## ` heading}."""
    out: dict[int, list[str]] = {}
    cur: int | None = None
    for line in text.splitlines():
        m = re.match(r"^## (\d+)\. ", line)
        if m:
            cur = int(m.group(1))
            out[cur] = []
        elif cur is not None and line.strip():
            out[cur].append(line)
    return out


def test_the_index_stays_under_its_byte_ceiling(index_text: str) -> None:
    size = len(index_text.encode("utf-8"))
    assert size <= INDEX_BYTE_CEILING, f"CLAUDE.md is {size} B, ceiling {INDEX_BYTE_CEILING}: move text into knowledge/contract/"


def test_the_fourteen_numbered_headings_are_kept_in_order(index_text: str) -> None:
    nums = [int(m.group(1)) for m in re.finditer(r"(?m)^## (\d+)\. ", index_text)]
    assert nums == list(range(14)), nums


def test_each_numbered_section_from_one_to_thirteen_has_one_pointer_to_an_existing_contract_file(index_text: str) -> None:
    secs = _sections(index_text)
    for n in range(1, 14):
        pointers = [ln for ln in secs[n] if ln.startswith("->")]
        assert len(pointers) == 1, f"§{n} needs exactly one pointer line, has {len(pointers)}: {secs[n]}"
        m = POINTER.match(pointers[0])
        assert m, f"§{n} pointer does not match the pointer template: {pointers[0]!r}"
        path = m.group("path")
        assert re.fullmatch(rf"knowledge/contract/{n:02d}_[a-z0-9_]+\.md", path), f"§{n} points at {path}"
        target = ROOT / path
        assert target.is_file(), f"§{n} pointer target {path} does not exist"
        assert len(m.group("trigger").split()) <= 20, f"§{n} trigger is over 20 words"
        # The pointer's section heading must exist in the target (prefix match after dropping the number).
        wanted = m.group("heading").casefold()
        first = target.read_text(encoding="utf-8").splitlines()[0]
        assert first.startswith("# "), f"{path} must open with its section heading"
        assert re.sub(r"^# \d+\.\s+", "", first).casefold().startswith(wanted), (first, wanted)


def test_the_preamble_and_section_zero_are_pointed_at_too(index_text: str) -> None:
    pointers = [m for m in (POINTER.match(ln) for ln in index_text.splitlines()) if m]
    paths = {m.group("path") for m in pointers}
    assert "knowledge/contract/00_preamble.md" in paths
    assert "knowledge/contract/00_non_negotiables.md" in paths


def test_every_contract_file_opens_with_heading_then_relocation_line() -> None:
    if not CONTRACT_DIR.is_dir():
        pytest.skip("knowledge/contract/ is not shipped in this checkout")
    files = sorted(CONTRACT_DIR.glob("*.md"))
    assert [f.name[:2] for f in files] == ["00", "00"] + [f"{n:02d}" for n in range(1, 14)], [f.name for f in files]
    for f in files:
        lines = f.read_text(encoding="utf-8").splitlines()
        assert lines[0].startswith("# ") and lines[1] == RELOCATION_LINE and lines[2] == "", f.name
        assert any(ln.strip() for ln in lines[3:]), f"{f.name} has no body"


def test_the_four_non_negotiables_stay_in_the_index_as_one_liners(index_text: str) -> None:
    sec0 = _sections(index_text)[0]
    numbered = [ln for ln in sec0 if re.match(r"^[1-4]\. ", ln)]
    assert len(numbered) == 4, sec0
    joined = "\n".join(numbered)
    for anchor in (
        "Never switch branches, never stash.",
        "Path-scoped commits only.",
        "Tests assert INTENDED behavior",
        "Every finding becomes a tracked issue",
    ):
        assert anchor in joined, anchor
    assert all(len(ln) < 260 for ln in numbered), "a non-negotiable stopped being a one-liner"


def test_the_always_on_one_liners_are_kept(index_text: str) -> None:
    sec0 = "\n".join(_sections(index_text)[0]).casefold()
    assert "same turn" in sec0 and "chat alone does not discharge" in sec0   # operator-input duty
    assert "never reach stdout" in sec0 and "with-secret" in sec0           # secrets
    assert "a tool argument" in sec0 and "a log" in sec0 and "an agent return" in sec0 and "tracked file" in sec0
    assert "git commit -f" in sec0 and "record_review.py" in sec0 and "top-level dirs" in sec0  # commit hygiene
    assert "no redirect after the pathspec" in sec0 and "fail open" in sec0  # a redirect can waive review
    assert "prior approval never carries over" in sec0 and "never run or suggested" in sec0
    assert "no pii" in sec0                                                  # PII
    # the operator-input duty names the surface the repo's CLAUDE.md names; it does not say "card"
    assert "the repo's claude.md names" in sec0 and "same turn" in sec0


def test_the_index_names_where_the_relocation_ledgers_live(index_text: str) -> None:
    assert "knowledge/relocation_ledgers/" in index_text
    assert "never act on a heading alone" in index_text


def test_the_index_says_the_contract_files_START_the_binding_text_and_names_the_other_binding_home(index_text: str) -> None:
    """The text relocated out of CLAUDE.md is the operating contract, not history: the index must not say a
    contract file holds a section's FULL text (several sections continue in knowledge/contract_history.md)."""
    flat = " ".join(index_text.split())
    assert "binding text starts in" in flat
    assert "knowledge/contract_history.md" in flat
    assert "full text" not in flat.casefold()


_ONWARD = re.compile(r"^Further binding text for this section: (?P<targets>.+)\.$")
_TARGET = re.compile(r'(?P<path>[\w./-]+\.(?:md|json))(?: §"(?P<head>[^"]+)"(?: > "(?P<sub>[^"]+)")?)?')


def _headings(path: Path) -> set[str]:
    return {re.sub(r"^#+\s+", "", ln) for ln in path.read_text(encoding="utf-8").splitlines() if ln.startswith("#")}


def test_every_contract_file_ends_with_an_onward_pointer_to_the_rest_of_its_binding_text() -> None:
    """A reader who follows the index into knowledge/contract/NN_* must not hit a dead end: the remaining
    binding text of the section (knowledge/contract_history.md, the topical file) is named in the last line,
    and every named file and heading exists."""
    if not CONTRACT_DIR.is_dir():
        pytest.skip("knowledge/contract/ is not shipped in this checkout")
    for f in sorted(CONTRACT_DIR.glob("*.md")):
        last = [ln for ln in f.read_text(encoding="utf-8").splitlines() if ln.strip()][-1]
        m = _ONWARD.match(last)
        assert m, f"{f.name} does not end with 'Further binding text for this section: ...': {last[:100]!r}"
        targets = [t.strip() for t in m.group("targets").split("; ")]
        assert targets, f.name
        for t in targets:
            tm = _TARGET.fullmatch(t)
            assert tm, f"{f.name}: cannot parse onward target {t!r}"
            target = ROOT / tm.group("path")
            assert target.is_file(), f"{f.name}: onward target {tm.group('path')} does not exist"
            if tm.group("head"):
                heads = _headings(target)
                assert tm.group("head") in heads, f"{f.name}: heading {tm.group('head')!r} not in {tm.group('path')}"
                if tm.group("sub"):
                    assert tm.group("sub") in heads, f"{f.name}: subheading {tm.group('sub')!r} not in {tm.group('path')}"


def test_the_relocated_text_files_are_labelled_binding_not_history() -> None:
    """The files that hold relocated contract text must say so (BINDING), so nobody skips them as archive."""
    for rel in ("knowledge/contract_history.md", "knowledge/agent_registry_history.md"):
        p = ROOT / rel
        if not p.is_file():
            pytest.skip(f"{rel} is not shipped in this checkout")
        head = "\n".join(p.read_text(encoding="utf-8").splitlines()[:6])
        assert "BINDING" in head, f"{rel} does not label itself binding in its header"
        assert "Nothing here is loaded" not in head
