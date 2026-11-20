#!/usr/bin/env python3
"""rule_ids_in_range -- which pinned-inventory rules sit inside a line range of a file.

Context-prefix diet phase 2 (plan v2, section 3.2 item 3; GH OtherApp #nnnn). The rule
net (``claude_md_rule_net.py``) tells you whether an ANCHORED rule went missing after
an edit; it cannot tell you, before the edit, which rules the text you are about to
move or delete carries. This helper closes that gap for a pruning unit's reviewer: given
a relocation-corpus file and a line range, it lists every inventory rule whose anchor
(the backticked token the net matches on) occurs inside that range, with the rule's
VERBATIM-CRITICAL flag, so the unit's disposition table can name each rule id and the
reviewer can see at a glance which rules a hunk touches.

Honest limits, stated rather than implied:

* Only ANCHORABLE rules (a row with a backticked token) can be located. Against the
  970dfdd inventory that is 166 of 263 rows anchorable; the other 97 are counted under
  ``unanchorable`` so the reviewer reads the range for them by hand. A clean (empty)
  anchored result never means "no rule lives here".
* An anchor is a token, not a sentence. The same token can occur in several files and
  several places (``git commit`` is an anchor of more than one rule), so a hit means
  "a copy of this rule's anchor is here", not "this is the rule's only home". The
  ``elsewhere`` count says how many OTHER files (CLAUDE.md and the registered
  relocation files) also carry the anchor, which is the number the reviewer needs to
  decide whether a cut is a DUPLICATE (another home exists) or a loss. It IGNORES
  copies of the anchor in the SAME file outside the range, so a rule whose anchor
  also appears elsewhere in the file you are cutting from still reads
  ``elsewhere=0``: look at ``lines`` and the file itself for those.
* The flag column is the inventory's, so a hit on a VERBATIM-CRITICAL rule means the
  range may be re-pointed but never archived or reworded (rule net, plan 3.2 item 1 (e)).

Usage::

    python3 ~/.claude/hooks/rule_ids_in_range.py <file> <start> <end> [--json] [--root DIR]

``<file>`` is tree-relative to ``--root`` (default ``~/.claude``) or absolute; lines
are 1-based and inclusive. ``--inventory`` defaults to the inventory the rule net itself
checks (``claude_md_rule_net.default_inventory``); a relative ``--inventory`` is resolved
against ``--root``. Exit 0 on a readable file and a usable inventory (this is a report,
not a gate); exit 2 on a usage error, which includes an inventory that is missing,
unreadable or yields no rule rows: an inventory that cannot be read must never look
like "no rule lives in this range".
"""

from __future__ import annotations

import argparse
import json
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import claude_md_rule_net as _net  # noqa: E402


def _read_text(path: str) -> str:
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        return fh.read()


def _same_file(a: str, b: str) -> bool:
    """True when ``a`` and ``b`` name the same file on disk. ``os.path.samefile`` compares
    the inodes, so ``Knowledge/Contract_History.md`` on a case-insensitive volume is
    recognised as ``knowledge/contract_history.md`` where a string compare is not. A path
    that cannot be stat'ed is not the same file as anything."""
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


def rules_in_range(
    root: str, rel_or_abs: str, start: int, end: int, inventory: str | None = None
) -> dict:
    """Return ``{"file", "start", "end", "anchored": [...], "unanchorable": n,
    "coverage": "a/b"}``. Each ``anchored`` item: ``{"id", "anchor", "verbatim",
    "lines": [..], "elsewhere": n}``. ``elsewhere`` counts the OTHER files (CLAUDE.md
    plus the registered relocation files, the file itself excluded by inode) whose text
    contains the anchor; copies in the same file outside the range are not counted.

    Raises ``ValueError`` for a range outside the file, for no inventory found, and for
    an inventory that is missing, unreadable or yields no rule rows (an unreadable
    inventory must never read as an empty all-clear); ``OSError`` for an unreadable file.
    ``inventory`` (when relative) is resolved against ``root``; the default is the pick
    ``claude_md_rule_net`` itself makes."""
    path = rel_or_abs if os.path.isabs(rel_or_abs) else os.path.join(root, rel_or_abs)
    rel = os.path.relpath(path, root)
    lines = _read_text(path).splitlines()
    if start < 1 or end < start or start > len(lines):
        raise ValueError(f"range {start}-{end} is outside 1-{len(lines)}")
    end = min(end, len(lines))
    window = lines[start - 1 : end]
    if inventory:
        inv_path = inventory if os.path.isabs(inventory) else os.path.join(root, inventory)
    else:
        picked = _net.default_inventory(root)
        if not picked:
            raise ValueError(
                f"no claude_md_rule_inventory_*.md under {os.path.join(root, 'knowledge')}"
            )
        inv_path = picked
    rows = _net._all_rows(inv_path)
    if not rows:
        raise ValueError(f"no rule rows parsed from {inv_path}")
    anchored_rows = [r for r in rows if r["anchor"]]
    others: list[tuple[str, str]] = []
    for other in ("CLAUDE.md",) + tuple(_net._RELOCATION_FILES):
        other_path = os.path.join(root, other)
        if _same_file(other_path, path):
            continue
        try:
            others.append((other, _read_text(other_path)))
        except OSError:
            continue
    hits = []
    for r in anchored_rows:
        a = r["anchor"]
        where = [start + i for i, ln in enumerate(window) if a in ln]
        if not where:
            continue
        hits.append(
            {
                "id": r["id"],
                "anchor": a,
                "verbatim": bool(r["verbatim"]),
                "lines": where,
                "elsewhere": sum(1 for _, text in others if a in text),
            }
        )
    hits.sort(key=lambda h: (h["lines"][0], h["id"]))
    return {
        "file": rel,
        "start": start,
        "end": end,
        "anchored": hits,
        "unanchorable": len(rows) - len(anchored_rows),
        "coverage": f"{len(anchored_rows)}/{len(rows)}",
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("file")
    ap.add_argument("start", type=int)
    ap.add_argument("end", type=int)
    ap.add_argument("--root", default=os.path.expanduser("~/.claude"))
    ap.add_argument(
        "--inventory",
        default=None,
        help="inventory file, relative paths resolved against --root "
        "(default: the one the rule net checks, the last knowledge/claude_md_rule_inventory_*.md)",
    )
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    try:
        out = rules_in_range(args.root, args.file, args.start, args.end, args.inventory)
    except (OSError, ValueError) as exc:
        print(f"rule_ids_in_range: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(out, indent=1))
        return 0
    print(
        f"{out['file']} L{out['start']}-{out['end']}: {len(out['anchored'])} anchored rule(s); "
        f"inventory coverage {out['coverage']} (the other {out['unanchorable']} rows cannot be "
        f"located by anchor: read the range for them)"
    )
    for h in out["anchored"]:
        flag = "VERBATIM-CRITICAL" if h["verbatim"] else "paraphrase-safe"
        print(
            f"  {h['id']:<10} {flag:<18} elsewhere={h['elsewhere']}  L{','.join(map(str, h['lines']))}  `{h['anchor']}`"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
