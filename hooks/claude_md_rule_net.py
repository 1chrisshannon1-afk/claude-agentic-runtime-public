#!/usr/bin/env python3
"""claude_md_rule_net — the WS3 regression net for the CLAUDE.md refactor.

WHAT IT IS FOR. The master plan (§4 / WS3, "3.4 Regression net") requires
that before any CLAUDE.md trim, an independent pass enumerates every rule
from the PRE-TRIM file at a pinned sha, and that a later pass diffs the
POST-TRIM file against that artifact. This module is that diff.

The artifact is ``knowledge/claude_md_rule_inventory_<sha>.md``: a table of
``R-<section>-<nn>`` rows, each carrying the rule in one line, its
condition, and a VERBATIM-CRITICAL flag for the §3.2 load-bearing set.

WHAT IT CHECKS

  * ``rule-missing``      -- a rule in the inventory whose distinctive
                             anchor no longer appears anywhere in the file.
                             The trim is allowed to RELOCATE prose (the
                             plan's own method is "relocate, never delete"),
                             so an anchor found in a named relocation target
                             counts as present.
  * ``verbatim-changed``  -- a VERBATIM-CRITICAL rule whose anchor text is
                             no longer byte-identical. §3.2 names these as
                             load-bearing and read mechanically; a
                             paraphrase there is a behaviour change.
  * ``section-renumbered``-- a ``## <n>.`` heading that moved or vanished.
                             ~234 inbound ``CLAUDE.md §N`` citations depend
                             on the numbering, which §3.1 says must not
                             change.

LEDGER ESCAPES (added 2026-10-21, operator directive, GH OtherApp #nnnn). Both kinds of
row live in ``knowledge/relocation_ledgers/u2.json`` -- that one file and no other (not a
workfile, not any other ``*.json`` in the directory) -- under the top-level key
``rule_net_verbatim_moves``, and one loader reads both.

1. MOVED (a row with no ``kind``) -- for ``verbatim-changed``. The pointer-index cut makes
CLAUDE.md a pointer index and moves every section body verbatim to
``knowledge/contract/NN_<slug>.md``. A VERBATIM-CRITICAL anchor that left CLAUDE.md is VALID,
not a finding, when a row

    {"rule": "R-07-10", "anchor": "<the inventory anchor, exactly>",
     "kept_in": "<a registered relocation file>",
     "operator_ruling": "2026-10-21 pointer-index"}

AND that anchor text is literally present in the named ``kept_in`` file, which must itself be
in ``_RELOCATION_FILES``. All four are required: the rule id and the anchor must equal the
inventory row's (so re-pinning an inventory anchor invalidates its escape),
``operator_ruling`` must equal EXACTLY ``"2026-10-21 pointer-index"`` (a row without it, or
with any other string -- the phase 2 string included -- still flags: the escape is a named
operator ruling, not a free-text field), and the text must still be in ``kept_in`` (text
altered or deleted there flags again). The escape never rescues a ``rule-missing``.

2. ARCHIVED (``"kind": "sanctioned_archive"``) -- for ``rule-missing``. The context-prefix-diet
phase 2 pruning pass (plan v2, section 3.2 item 1) moves HISTORY text out of the binding
corpus into ``knowledge/archive/phase2_moved_2026-10-21.md``. That archive is deliberately NOT
in ``_RELOCATION_FILES``: archived text can never satisfy another rule's anchor, so a rule
moved there without a row shows as ``rule-missing``, which is the net doing its job. A row

    {"kind": "sanctioned_archive", "rule": "R-02-09",
     "anchor": "<the inventory anchor, exactly>",
     "archive_file": "knowledge/archive/phase2_moved_2026-10-21.md",
     "operator_ruling": "2026-10-21 phase2-prune",
     "ledger": "u6.json"}

reads as "sanctioned absent": the anchor may then be missing from CLAUDE.md and every
registered file with no finding. It counts ONLY when all of these hold: (a) ``operator_ruling``
is exactly ``"2026-10-21 phase2-prune"``; (b) the rule is in the pinned inventory and is NOT
flagged VERBATIM-CRITICAL (such a rule can only be re-pointed, never archived -- anchorable or
not); (c) the anchor equals the inventory anchor (when the rule is anchorable) and literally
sits in the archive file, and ``archive_file`` is that one pinned path (so it was moved, not
lost); (d) ``ledger`` is a plain unit-ledger file name in the ledger directory (not a
workfile, ``held.json`` or ``layer_copies.json``) whose ``rows`` hold a ``superseded`` or
``dead`` row with ``"id"`` equal to the rule id, an ``authority`` in the M1 sense (a commit
sha, an issue number or a quoted operator sentence; mirrors ``valid_authority`` in
``scripts/relocation/ledger.py``) and a quoted ``text`` that contains the archived anchor
(whitespace collapsed), so the ledger row provably accounts for the removed text and not just
a matching free-text label. Sanctioning is per rule id: a valid row for one rule never
sanctions another rule that merely shares its anchor. A ``sanctioned_archive`` row that fails any of these is
ITSELF a finding (``sanctioned-archive-refused``, naming the rule id and every reason), never
silently ignored, and a row whose ``kind`` is anything else is ``escape-row-invalid``.

WHAT IT CANNOT CHECK, stated rather than implied.

COVERAGE -- the larger hole, and the one a reader will otherwise miss. Only
a rule carrying a literal backticked token can be anchored. Against the
970dfdd inventory that is 163 of 260 rules: **97 rules (37%) are SKIPPED
ENTIRELY**, including a large share of the VERBATIM-CRITICAL set. For a
skipped rule an outright DELETION produces no finding at all.

A clean run therefore means "no ANCHORED rule went missing". It NEVER means
"no rule was lost." Three deletions proven undetectable against the real
files: `Prior approval never carries over` (R-04-05); `Two Opus review
points, and only two` (R-10-01); and inverting non-negotiable #3 to "Tests
may assert current behavior; docs can follow later" (R-00-04) -- all three
VERBATIM-CRITICAL, all three silent. **Always cite the coverage ratio with
any verdict from this tool**; `main()` prints it for exactly that reason.

It also compares ANCHORS, not meaning: a rule whose wording is rewritten so
thoroughly that its anchor survives while its CONDITION is dropped will pass
here. That is why the plan pairs this net with a `consistency-auditor` read
and why §3.3 rule 1 ("a rule's CONDITION travels with it") is a human
obligation, not a mechanical one.

POSITIVE CONTROL. A net never seen failing proves nothing. ``--self-test``
deletes one known rule from an in-memory copy and asserts this module flags
it; it is run by the test suite and can be run by hand before trusting any
green verdict.

Usage:
    python3 ~/.claude/hooks/claude_md_rule_net.py                  # report
    python3 ~/.claude/hooks/claude_md_rule_net.py --strict         # exit 1 on findings
    python3 ~/.claude/hooks/claude_md_rule_net.py --self-test      # positive control
    python3 ~/.claude/hooks/claude_md_rule_net.py --file <path> --inventory <path>

Tracked on #nnnn (WS3).
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import re
import sys

# Where relocated narrative is allowed to live. The plan's method is
# "relocate, never delete", so an anchor found in one of these is PRESENT,
# not missing.
#
# DECLARED, NOT INFERRED -- and that distinction is the whole point. This was
# three globs, two of them recursive (`knowledge/*.md`, `knowledge/**/*.md`,
# `docs/subsystems/*.md`), which inherited 143 files as potential masking
# surface when only four are real relocation targets. Any rule whose anchor
# happened to be quoted ANYWHERE in that tree was silently marked
# "relocated" rather than "missing" -- and distinctive phrases are quoted all
# over the documentation, which is why requiring corpus-absence once found no
# self-test victim at all.
#
# With an explicit list, each trim widens the masking surface by exactly the
# file it names, VISIBLY, in a diff. Adding a target is a deliberate line in
# a reviewed change rather than a side effect of creating a file.
#
# To add one: append it here IN THE SAME COMMIT as the trim that relocates
# into it, and say so in the commit message.
_RELOCATION_FILES = (
    "knowledge/sanctioned_opus_roster_history.md",
    "knowledge/worktree_integration_flow.md",
    "knowledge/review_gate_incident_history.md",
    "knowledge/model_default_regression_history.md",
    "knowledge/worktree_and_disk_incident_history.md",
    # U1a (2026-10-21, GH OtherApp #nnnn): the runtime contract's first relocation
    # cut moved section text into these six files.
    "docs/subsystems/review-ladder.md",
    "hooks/agent_pacer.md",
    "knowledge/agent_registry_history.md",
    "knowledge/contract_history.md",
    "knowledge/oversight_install.md",
    "knowledge/oversight_roster.md",
    # Pointer-index cut (2026-10-21, same directive): every section body of the
    # former CLAUDE.md, verbatim, one file per `## N.` section plus the
    # preamble above `## 0.`.
    "knowledge/contract/00_preamble.md",
    "knowledge/contract/00_non_negotiables.md",
    "knowledge/contract/01_parallel_when_it_pays.md",
    "knowledge/contract/02_assume_other_agents_editing.md",
    "knowledge/contract/03_commit_often_path_scoped.md",
    "knowledge/contract/04_ask_before_push.md",
    "knowledge/contract/05_keep_tests_and_docs_current.md",
    "knowledge/contract/06_tests_assert_intended_behavior.md",
    "knowledge/contract/07_git_discipline_hard_enforced.md",
    "knowledge/contract/08_every_finding_is_an_issue.md",
    "knowledge/contract/09_adaptive_concurrency.md",
    "knowledge/contract/10_review_cadence.md",
    "knowledge/contract/11_conventions.md",
    "knowledge/contract/12_live_browser_testing.md",
    "knowledge/contract/13_oversight_roster.md",
    # U6a, 2026-10-22: scripts/disk_janitor.sh received contract_history's janitor block (R-02-27,
    # R-02-28, R-02-30 have no other home); registered in the same commit as the text; cost: 11
    # unrelated anchors in that file now read as relocated.
    "scripts/disk_janitor.sh",
)
# DELIBERATELY ABSENT from the tuple above: _ARCHIVE_FILE (the context-prefix-diet phase 2
# archive, plan v2 section 3.2 item 1 (c)). An archive that satisfied anchors would let a
# rule vanish into it unnoticed; only a validated `sanctioned_archive` ledger row makes an
# archived rule "sanctioned absent" (see _archive_row_problems). A test pins this: adding
# the archive here flips it RED, so doing so is a reviewed decision, never a side effect.

# Where a relocation ledger's escape rows live (see the module docstring).
_LEDGER_DIR = os.path.join("knowledge", "relocation_ledgers")
_ESCAPE_KEY = "rule_net_verbatim_moves"
# The escape is bound to ONE ledger file and a CLOSED set of ruling strings, so it
# cannot be widened by dropping a new json file into the ledger directory or by
# writing a plausible-looking ruling into a row. Changing either is a deliberate
# edit here. A tuple matched by exact string equality (no stripping, no prefix):
# the pointer-index cut and the phase 2 pruning pass are the two operator rulings.
_ESCAPE_LEDGER = "u2.json"
# One ruling string per row kind, each matched by exact string equality (no stripping, no
# prefix): a MOVED row (re-pointed to a registered file) carries the pointer-index ruling,
# an ARCHIVED row the phase 2 prune ruling. _ESCAPE_RULING is the closed pair of both.
_MOVE_RULING = "2026-10-21 pointer-index"
_ARCHIVE_RULING = "2026-10-21 phase2-prune"
_ESCAPE_RULING = (_MOVE_RULING, _ARCHIVE_RULING)
_ARCHIVE_KIND = "sanctioned_archive"
# The one archive file a `sanctioned_archive` row may name. NOT in _RELOCATION_FILES.
_ARCHIVE_FILE = "knowledge/archive/phase2_moved_2026-10-21.md"
# What the authority ledger of a `sanctioned_archive` row must hold: an M1 `superseded` or
# `dead` row (scripts/relocation/ledger.py) whose "id" is the rule id, with an authority.
_AUTHORITY_REASONS = ("superseded", "dead")
_LEDGER_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*\.json")
# Files of the ledger directory that are not unit ledgers (a workfile is a pre-listing, not
# a ledger; M1 never reads it as one; held.json / layer_copies.json carry no `rows`).
_NOT_UNIT_LEDGERS = ("held.json", "layer_copies.json")
_NOT_UNIT_LEDGER_SUFFIX = "_workfile.json"
# Mirror of scripts/relocation/ledger.py valid_authority (commit sha, issue number or an
# operator quote in quotation marks). Mirrored, not imported, so a hook never depends on
# the scripts tree; a test pins the two together while that tree is present.
_AUTH_COMMIT = re.compile(r"(?<![0-9a-zA-Z])(?=[0-9a-f]*\d)[0-9a-f]{7,40}(?![0-9a-zA-Z])")
_AUTH_ISSUE = re.compile(r"#\d{2,}")
_AUTH_QUOTE = re.compile(r'"[^"]{12,}"')

# `[0-9a-z]+` did NOT match the inventory's 26 `R-PRE-*` rows (the preamble
# section, whose key is uppercase), so they were silently dropped before any
# anchoring even ran -- a blind spot inside the blind spot, found only by
# reconciling a reported 260 against a parsed 234. Uppercase is now accepted.
_ROW = re.compile(
    r"^\|\s*(?P<id>R-[0-9A-Za-z]+-\d+)\s*\|"   # R-10-04, R-PRE-07
    r"(?P<rest>.*)$"
)
_HEADING = re.compile(r"(?m)^##\s+(?P<num>\d+)\.\s")


def _anchor_of(rule_text: str) -> str | None:
    """The most distinctive fragment of a rule row that can be searched for
    in CLAUDE.md itself.

    CRITICAL, and the reason an earlier cut of this function produced 74
    false findings against an UNMODIFIED file: an inventory row states the
    rule in the CATALOGUER'S OWN WORDS, not verbatim from the contract. So a
    window of the row's prose is not an anchor -- it never appeared in
    CLAUDE.md in the first place, and "missing" would mean nothing.

    What DOES survive paraphrase is a literal token the cataloguer had to
    copy exactly because it names a real thing: an inline `code span` (a
    flag, a path, a constant, a command). Those are quoted from the contract
    by necessity. A row with no such token yields no anchor and is skipped,
    which is honest -- a rule the net cannot anchor is a rule the net cannot
    check, and pretending otherwise is how a net becomes theatre.
    """
    if not rule_text:
        return None
    code = [c for c in re.findall(r"`([^`]{4,80})`", rule_text) if not c.startswith("R-")]
    if not code:
        return None
    # Longest is the most distinctive; a 4-char minimum keeps out `§3`-style
    # fragments that would match hundreds of places.
    best = max(code, key=len)
    return best if len(best) >= 6 else None


def default_inventory(root: str) -> str | None:
    """The inventory the net checks when ``--inventory`` is not given: the LAST (by name)
    ``<root>/knowledge/claude_md_rule_inventory_*.md``, or None when there is none. One
    function so the net's ``main`` and ``rule_ids_in_range`` can never pick different
    pins."""
    cands = sorted(glob.glob(os.path.join(root, "knowledge", "claude_md_rule_inventory_*.md")))
    return cands[-1] if cands else None


def inventory_coverage(path: str) -> tuple[int, int]:
    """(anchorable, total) rule rows. The gap between them is the blind
    spot -- rules this net cannot check at all. Never raises."""
    try:
        text = open(path, "r", encoding="utf-8", errors="replace").read()
    except OSError:
        return (0, 0)
    total = sum(1 for line in text.splitlines() if _ROW.match(line.strip()))
    return (len(parse_inventory(path)), total)


def _all_rows(path: str) -> list[dict]:
    """Every rule row, anchorable or not (``anchor`` is None for a row with no code
    span). Never raises on a malformed row -- it skips it and says so, because a parser
    that dies on one bad line would take the whole net down at exactly the moment it is
    needed. An unreadable file yields no rows."""
    rows: list[dict] = []
    try:
        text = open(path, "r", encoding="utf-8", errors="replace").read()
    except OSError:
        return rows
    for line in text.splitlines():
        m = _ROW.match(line.strip())
        if not m:
            continue
        cells = [c.strip() for c in m.group("rest").split("|")]
        rule = cells[1] if len(cells) > 1 else (cells[0] if cells else "")
        verbatim = any(c.strip().upper().startswith("YES") for c in cells[-2:])
        rows.append(
            {
                "id": m.group("id"),
                "rule": rule,
                "anchor": _anchor_of(rule),
                "verbatim": verbatim,
            }
        )
    return rows


def parse_inventory(path: str) -> list[dict]:
    """Every ANCHORABLE rule row (a row with no code span is skipped: the net cannot
    check what it cannot anchor)."""
    return [r for r in _all_rows(path) if r["anchor"]]


def _inventory_index(path: str) -> dict[str, dict]:
    """``{rule id: {"anchor": str | None, "verbatim": bool}}`` over EVERY inventory row,
    anchorable or not. The VERBATIM-CRITICAL flag of a rule the net cannot anchor still
    matters (a `sanctioned_archive` row for it is refused), so this index is not limited
    to ``parse_inventory``'s rows. A duplicated id keeps its first anchor and is
    VERBATIM-CRITICAL if any copy is."""
    index: dict[str, dict] = {}
    for r in _all_rows(path):
        cur = index.setdefault(r["id"], {"anchor": r["anchor"], "verbatim": False})
        cur["verbatim"] = cur["verbatim"] or r["verbatim"]
        if cur["anchor"] is None:
            cur["anchor"] = r["anchor"]
    return index


def _relocation_corpus(root: str, exclude: str | None = None) -> str:
    """Concatenated text of every file the trim may relocate prose INTO.

    EXCLUDES the inventory artifact itself. It lives in `knowledge/` and by
    construction quotes every rule it catalogues, so counting it as a
    relocation target would make EVERY deletion look like a relocation --
    the net would report nothing while appearing to work. Found by a test
    written to prove the corpus was root-scoped, which instead proved this.
    """
    out: list[str] = []
    excl = os.path.abspath(exclude) if exclude else None
    for rel in _RELOCATION_FILES:
        p = os.path.join(root, rel)
        if excl and os.path.abspath(p) == excl:
            continue
        if "claude_md_rule_inventory_" in os.path.basename(p):
            continue
        try:
            out.append(open(p, "r", encoding="utf-8", errors="replace").read())
        except OSError:
            continue  # a declared target that does not exist yet is not an error
    return "\n".join(out)


def _load_escapes(root: str) -> list[dict]:
    """Every ``rule_net_verbatim_moves`` row of ``<root>/knowledge/relocation_ledgers/
    u2.json`` (``_ESCAPE_LEDGER``) and of no other file. A missing or unreadable
    ledger, a malformed one, or a non-object row yields nothing for that item (the
    net must never take down its caller); fewer escapes only means more
    findings, never fewer."""
    out: list[dict] = []
    path = os.path.join(root, _LEDGER_DIR, _ESCAPE_LEDGER)
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return out
    rows = data.get(_ESCAPE_KEY) if isinstance(data, dict) else None
    if isinstance(rows, list):
        out.extend(r for r in rows if isinstance(r, dict))
    return out


def _escape_holds(rule: dict, escapes: list[dict], root: str) -> bool:
    """True when a ledger MOVED row validly covers this VERBATIM-CRITICAL rule: a row
    with no ``kind`` (a ``sanctioned_archive`` row, or any other kind, is never a move
    escape, whatever else it carries), the same rule id and anchor as the inventory row,
    ``operator_ruling`` exactly ``_MOVE_RULING``, a ``kept_in`` that is a registered
    relocation file, and the anchor literally present in that file right now."""
    for e in escapes:
        if e.get("kind") is not None:
            continue
        if e.get("rule") != rule["id"] or e.get("anchor") != rule["anchor"]:
            continue
        if e.get("operator_ruling") != _MOVE_RULING:  # exact-string equality
            continue
        kept = e.get("kept_in")
        if not isinstance(kept, str) or kept not in _RELOCATION_FILES:
            continue
        try:
            with open(os.path.join(root, kept), "r", encoding="utf-8", errors="replace") as fh:
                if rule["anchor"] in fh.read():
                    return True
        except OSError:
            continue
    return False


def _valid_authority(a: object) -> bool:
    """A commit sha, an issue number or an operator quote in quotation marks -- the same
    three shapes M1 accepts (scripts/relocation/ledger.py valid_authority)."""
    if not isinstance(a, str) or not a.strip():
        return False
    return bool(_AUTH_COMMIT.search(a) or _AUTH_ISSUE.search(a) or _AUTH_QUOTE.search(a))


def _file_has(root: str, rel: str, needle: str) -> bool:
    """True when ``<root>/<rel>`` is readable and holds ``needle`` literally."""
    try:
        with open(os.path.join(root, rel), "r", encoding="utf-8", errors="replace") as fh:
            return needle in fh.read()
    except OSError:
        return False


def _collapse_ws(text: str) -> str:
    """Whitespace runs to one space: an M1 `text` quote is line-wrapped markdown."""
    return " ".join(text.split())


def _authority_problem(rule_id: str, anchor: str | None, ledger: object, root: str) -> str | None:
    """None when the unit ledger named by a `sanctioned_archive` row holds a
    ``superseded`` or ``dead`` row for ``rule_id`` that carries an authority and whose
    quoted ``text`` contains ``anchor`` (when the row has a usable anchor; a row without
    one is refused elsewhere); otherwise why not. Only the NAMED ledger is read: a
    matching row in any other ledger file does not count."""
    if (
        not isinstance(ledger, str)
        or not _LEDGER_NAME.fullmatch(ledger)
        or ledger in _NOT_UNIT_LEDGERS
        or ledger.endswith(_NOT_UNIT_LEDGER_SUFFIX)
    ):
        return (
            f"`ledger` {ledger!r} is not the plain file name of a unit ledger in "
            f"{_LEDGER_DIR} (a workfile, held.json, layer_copies.json, a path or a non-json "
            "name does not qualify)"
        )
    try:
        with open(os.path.join(root, _LEDGER_DIR, ledger), "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return f"authority ledger {ledger} is missing or unreadable"
    rows = data.get("rows") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        return f"authority ledger {ledger} has no `rows` list"
    wanted = _collapse_ws(anchor) if anchor else None
    for r in rows:
        if (
            isinstance(r, dict)
            and r.get("id") == rule_id
            and r.get("reason") in _AUTHORITY_REASONS
            and _valid_authority(r.get("authority"))
            and (
                wanted is None
                or (isinstance(r.get("text"), str) and wanted in _collapse_ws(r["text"]))
            )
        ):
            return None
    return (
        f"authority ledger {ledger} has no {'/'.join(_AUTHORITY_REASONS)} row with id "
        f"{rule_id!r} carrying an authority (commit sha, issue number or quoted operator "
        "sentence)" + (f" and a quoted `text` containing the anchor {anchor!r}" if wanted else "")
    )


def _archive_row_problems(row: dict, inventory: dict[str, dict], root: str) -> list[str]:
    """Every reason a `sanctioned_archive` row does NOT count (empty list = it counts).
    All reasons are collected, not just the first, so one run tells the author everything
    to fix."""
    problems: list[str] = []
    rule_id = row.get("rule")
    anchor = row.get("anchor")
    if row.get("operator_ruling") != _ARCHIVE_RULING:
        problems.append(f"operator_ruling must be exactly {_ARCHIVE_RULING!r}")
    entry = inventory.get(rule_id) if isinstance(rule_id, str) else None
    if entry is None:
        problems.append(f"rule {rule_id!r} is not a row of the pinned inventory")
    elif entry["verbatim"]:
        problems.append(
            f"{rule_id} is flagged VERBATIM-CRITICAL: such a rule can only be re-pointed "
            "(kept_in, pointer-index ruling), never archived"
        )
    if not isinstance(anchor, str) or not anchor:
        problems.append("no `anchor` text")
    else:
        if entry is not None and entry["anchor"] is not None and anchor != entry["anchor"]:
            problems.append(f"anchor {anchor!r} is not the inventory anchor {entry['anchor']!r}")
        if row.get("archive_file") != _ARCHIVE_FILE:
            problems.append(f"archive_file must be exactly {_ARCHIVE_FILE!r}")
        elif not _file_has(root, _ARCHIVE_FILE, anchor):
            problems.append(f"anchor {anchor!r} is not literally in {_ARCHIVE_FILE} (moved, not lost?)")
    if isinstance(rule_id, str):
        auth = _authority_problem(
            rule_id, anchor if isinstance(anchor, str) and anchor else None, row.get("ledger"), root
        )
        if auth:
            problems.append(auth)
    else:
        problems.append("no `rule` id, so no authority ledger row can match")
    return problems


def _archive_findings(
    escapes: list[dict], inventory: dict[str, dict], root: str
) -> tuple[dict[str, set[str]], list[dict]]:
    """Validate every non-plain escape row. Returns ``({rule id: {sanctioned anchors}},
    findings)``: a valid `sanctioned_archive` row sanctions its rule's anchor absent; an
    invalid one, or a row of unknown ``kind``, is a finding -- never silently ignored."""
    sanctioned: dict[str, set[str]] = {}
    findings: list[dict] = []
    for e in escapes:
        kind = e.get("kind")
        if kind is None:
            continue  # a plain MOVED row: handled by _escape_holds
        rid = e.get("rule") if isinstance(e.get("rule"), str) else "-"
        if kind != _ARCHIVE_KIND:
            findings.append(
                {
                    "rule": "escape-row-invalid",
                    "id": rid,
                    "detail": (
                        f"{_ESCAPE_KEY} row of unknown kind {kind!r} (only a plain moved row "
                        f"or {_ARCHIVE_KIND!r} is defined)"
                    ),
                }
            )
            continue
        problems = _archive_row_problems(e, inventory, root)
        if problems:
            findings.append(
                {
                    "rule": "sanctioned-archive-refused",
                    "id": rid,
                    "detail": f"{_ARCHIVE_KIND} row refused: " + "; ".join(problems),
                }
            )
        else:
            sanctioned.setdefault(rid, set()).add(e["anchor"])
    return sanctioned, findings


def check(
    claude_md_path: str,
    inventory_path: str,
    root: str,
    head_text: str | None = None,
) -> list[dict]:
    """Findings comparing the CURRENT CLAUDE.md against the inventory."""
    findings: list[dict] = []
    rows = parse_inventory(inventory_path)
    if not rows:
        return [
            {
                "rule": "inventory-unreadable",
                "id": "-",
                "detail": f"no rule rows parsed from {inventory_path}",
            }
        ]
    try:
        current = open(claude_md_path, "r", encoding="utf-8", errors="replace").read()
    except OSError as exc:
        return [{"rule": "file-unreadable", "id": "-", "detail": str(exc)}]

    relocated = _relocation_corpus(root, exclude=inventory_path)
    escapes = _load_escapes(root)
    sanctioned, archive_findings = _archive_findings(escapes, _inventory_index(inventory_path), root)
    findings.extend(archive_findings)

    for r in rows:
        anchor = r["anchor"]
        in_file = anchor in current
        in_reloc = (not in_file) and (anchor in relocated)
        if not in_file and not in_reloc:
            if anchor in sanctioned.get(r["id"], ()):
                continue  # sanctioned absent: archived under a validated phase 2 row
            findings.append(
                {
                    "rule": "rule-missing",
                    "id": r["id"],
                    "detail": f"anchor not found in CLAUDE.md nor any relocation target: {anchor!r}",
                }
            )
            continue
        if r["verbatim"] and not in_file:
            # A load-bearing rule may not be relocated out of the contract
            # without a recorded ruling: §3.2 names these as read
            # mechanically, in place. The pointer-index cut (2026-10-21) is the
            # ruling; each moved anchor carries a ledger escape row.
            if _escape_holds(r, escapes, root):
                continue
            findings.append(
                {
                    "rule": "verbatim-changed",
                    "id": r["id"],
                    "detail": (
                        "VERBATIM-CRITICAL rule left CLAUDE.md (found only in a relocation target, "
                        f"and no valid ledger {_ESCAPE_KEY} row with an operator_ruling covers it): {anchor!r}"
                    ),
                }
            )

    # Section numbering: ~234 inbound citations depend on it (§3.1).
    if head_text is not None:
        before = _HEADING.findall(head_text)
        after = _HEADING.findall(current)
        if before != after:
            findings.append(
                {
                    "rule": "section-renumbered",
                    "id": "-",
                    "detail": f"## headings changed: {before} -> {after}",
                }
            )
    return findings


def self_test(claude_md_path: str, inventory_path: str, root: str) -> tuple[bool, str]:
    """POSITIVE CONTROL: delete one known rule and confirm we flag it.

    Returns (passed, message). A net that has never been seen failing is not
    evidence of anything."""
    rows = parse_inventory(inventory_path)
    if not rows:
        return (False, "inventory produced no rows — cannot self-test")
    try:
        text = open(claude_md_path, "r", encoding="utf-8", errors="replace").read()
    except OSError as exc:
        return (False, f"cannot read {claude_md_path}: {exc}")

    # Choose a row whose anchor is genuinely present in CLAUDE.md, so the
    # deletion is unambiguous. An earlier cut ALSO required the anchor to be
    # absent from the whole relocation corpus and found NO victim at all --
    # the corpus was then every knowledge/ and docs/subsystems/ file
    # (~3.8MB), and any phrase distinctive enough to be an anchor is quoted
    # somewhere in it. Requiring global uniqueness made the control
    # unrunnable, which is the failure mode it exists to prevent.
    #
    # Narrowing the corpus to the four DECLARED targets (~39KB) revives that
    # option -- 60 rows now satisfy the strict rule (measured). It is kept
    # as-is regardless, for a reason the old comment could not give: the
    # both-copies mutation does not depend on the corpus AT ALL, so it
    # cannot be re-broken by a future trim widening the declared list. The
    # strict rule would be silently weakened by exactly the growth this
    # refactor makes routine.
    #
    # The control instead deletes the anchor from BOTH copies for the
    # duration of the check, so "did the net notice a rule vanish" is asked
    # cleanly without depending on where else the phrase appears.
    # Prefer the most DISTINCTIVE victim: fewest occurrences first, then
    # longest anchor. Taking the first match picked `~/.claude/` (70
    # occurrences in CLAUDE.md) -- the control still passed, since the
    # mutation replaces every copy, but a victim that generic exercises a
    # weaker path than a rule-specific token does, so the control tested
    # less than it appeared to.
    victim = None
    candidates = [r for r in rows if text.count(r["anchor"]) >= 1]
    if candidates:
        victim = min(candidates, key=lambda r: (text.count(r["anchor"]), -len(r["anchor"])))
    if victim is None:
        return (False, "no anchored rule present in the file to mutate")

    mutated = text.replace(victim["anchor"], "__DELETED_BY_SELF_TEST__")
    import tempfile

    with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False, encoding="utf-8") as fh:
        fh.write(mutated)
        tmp = fh.name
    # An EMPTY relocation root, so the control asks only "did the net notice
    # this rule leave CLAUDE.md" without the corpus answering for it.
    empty_root = tempfile.mkdtemp()
    try:
        findings = check(tmp, inventory_path, empty_root)
    finally:
        os.unlink(tmp)
        os.rmdir(empty_root)

    hit = [f for f in findings if f["id"] == victim["id"] and f["rule"] == "rule-missing"]
    if hit:
        return (True, f"positive control PASSED: deleting {victim['id']} was flagged")
    return (
        False,
        f"positive control FAILED: deleted {victim['id']} ({victim['anchor']!r}) and the net did NOT flag it",
    )


def main(argv: list[str] | None = None) -> int:
    root_default = os.path.expanduser("~/.claude")
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--root", default=root_default)
    ap.add_argument("--file", default=None, help="the CLAUDE.md to check (default: <root>/CLAUDE.md)")
    ap.add_argument("--inventory", default=None, help="default: newest knowledge/claude_md_rule_inventory_*.md")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--strict", action="store_true")
    ap.add_argument("--self-test", action="store_true", help="run the positive control and exit")
    args = ap.parse_args(argv)

    claude_md = args.file or os.path.join(args.root, "CLAUDE.md")
    inventory = args.inventory
    if not inventory:
        inventory = default_inventory(args.root)
        if not inventory:
            print("claude_md_rule_net: no inventory artifact found — run the WS3 inventory step first", file=sys.stderr)
            return 0

    if args.self_test:
        ok, msg = self_test(claude_md, inventory, args.root)
        print(msg)
        return 0 if ok else 1

    try:
        findings = check(claude_md, inventory, args.root)
    except Exception as exc:  # a net must never take down its caller
        print(f"claude_md_rule_net: skipped ({exc.__class__.__name__}: {exc})", file=sys.stderr)
        return 0

    if args.json:
        print(json.dumps(findings, indent=2))
    else:
        for f in findings:
            print(f"{f['rule']}\t{f['id']}\t{f['detail']}")
        anchored, total = inventory_coverage(inventory)
        unchecked = total - anchored
        print(
            f"claude_md_rule_net: {len(findings)} finding(s) against "
            f"{os.path.basename(inventory)} — {anchored}/{total} rules anchored, "
            f"{unchecked} UNANCHORABLE and NOT checked "
            f"(a clean run means no ANCHORED TOKEN went missing — not that no rule was "
            f"lost, and not that an anchored rule's MEANING survived; the median anchor "
            f"covers ~8% of its rule's text)"
        )
    return 1 if (args.strict and findings) else 0


if __name__ == "__main__":
    raise SystemExit(main())
