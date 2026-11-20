#!/usr/bin/env python3
"""`decision-evidence` reaches every ledger section of an entry and nothing of another's (KEY-8581).

    python3 ~/.claude/tests/test_decision_evidence.py

The tool runs under a throwaway HOME holding a synthetic decisions.md and decisions-ledger.md, so
nothing reads the real log. It must:
  - index `## ` sections of the ledger as well as `### ` ones;
  - give an entry every section whose title starts with its own id or an id it lists as
    "(absorbs D-a, D-b)", including `## D-a / D-b — …` titles;
  - follow `Pre-pass entry "<old heading>", verbatim:` renames by name, repeatedly, until nothing new
    turns up;
  - never follow an old id. Earlier passes renumbered entries, so an old heading's id may belong to a
    different entry today: a draft that followed old ids spilled the D-126 and D-130 sections into
    D-128 (the regression this file pins).
"""
import os
import re
import subprocess
import tempfile
import sys
import unittest

import pytest  # noqa: E402

pytestmark = pytest.mark.live_machine   # runs Lane Control Plane code (A7)

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, HERE)
from livepaths import combined_root  # noqa: E402

# Our files from live/ with the package files they run beside (A7): never the installed copy of ours.
ROOT = combined_root()
# DECISION_EVIDENCE_TOOL runs the same tests against another copy (the pre-fix tool, a mutant).
TOOL = os.environ.get("DECISION_EVIDENCE_TOOL") or os.path.join(ROOT, "bin", "decision-evidence")   # a package file

# Shaped on the real ledger: D-128 took in a second entry that was filed as "D-130" by mistake (a
# duplicate id, 2026-10-27 second pass), while today's D-130 is a different entry that took in D-126,
# which itself took in an old-numbered D-020 heading. Ids from D-101 on are never reused.
LOG = """# Decision log

### D-130 When a lane's review loop stops short, the lane starts one bounded fresh run itself
- Level: Rule

### D-141 Lanes push and open their PR (absorbs D-157, D-160, D-169)
- Level: Rule

## Area decisions: read the entry before acting in its area

`~/.claude/decisions/coordinator-and-machine.md`:
- D-128 FOUNDATIONS truths are short requirements the code must meet, never descriptions of it (Answer, 4): also caches.
"""

LEDGER = """# Ledger

### D-128 FOUNDATIONS truths are short requirements the code must meet, never descriptions of it; free caches — merge 2026-10-27 (second pass)
An entry appended as a second "D-130" is merged here.
Pre-pass entry "D-130 The FOUNDATIONS text of 80539fe80 is the operator's approved version", verbatim:
> - Level: Answer — 1 decision

### D-020 Start a fresh run when the budget runs out — evidence, 2026-10-20
Reached from D-130 only through two renames, filed (as the ledger files them) before the sections
that name it, so one pass in file order cannot reach it.

### D-126 When the implementer's review budget runs out on fixable findings, start a fresh run — evidence, 2026-10-27
Pre-pass entry "D-020 Start a fresh run when the budget runs out: old id", verbatim:
> - Level: Answer

### D-130 When review fixes keep exposing the next gap, spend one bounded round — groomed 2026-10-28
Pre-pass entry "D-126 When the implementer's review budget runs out on fixable findings, start a fresh run", verbatim:
> - Level: Answer

## D-128 — answer appended 2026-10-28 (question box)
Belongs to D-128 by its id.

## D-130 — answer appended 2026-10-31
Belongs to today's D-130 by its id, never to D-128.

## D-157 — answer appended 2026-10-31
Belongs to D-141 through its absorbs list.

## D-131 / D-169 — answer appended 2026-10-31
Belongs to D-141: its second id is absorbed (and to D-131 by its first).

## Grooming pass 2026-10-31
A pass report: no entry's section.
"""


def run(home, *args):
    p = subprocess.run(["python3", TOOL, *args], env=dict(os.environ, HOME=home), capture_output=True,
                       text=True, timeout=30)
    return p


def titles(home, want):
    p = run(home, want)
    if p.returncode != 0:
        raise AssertionError(p.stderr)
    out = p.stdout.splitlines()
    # index lines: "<line>  <bytes>B  <title, cut at 110 characters>"
    return [re.split(r"\s+\d+B\s+", l.strip(), maxsplit=1)[1] for l in out[2:] if l.strip()]


def cut(want):  # the index prints a title's first 110 characters
    return [t[:110] for t in want]


class DecisionEvidenceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = self.tmp.name
        os.makedirs(os.path.join(self.home, ".claude"))
        self.write(LEDGER)

    def write(self, ledger, log=LOG):
        with open(os.path.join(self.home, ".claude", "decisions.md"), "w") as f:
            f.write(log)
        with open(os.path.join(self.home, ".claude", "decisions-ledger.md"), "w") as f:
            f.write(ledger)

    def tearDown(self):
        self.tmp.cleanup()

    def test_d128_does_not_spill_into_the_sections_of_an_old_id_it_names(self):
        # D-128's lineage names an old heading that carried the id D-130; following that id would pull
        # in today's D-130 and, through its renames, D-126 and D-020.
        got = titles(self.home, "D-128 ")
        self.assertEqual(got, cut([
            "D-128 FOUNDATIONS truths are short requirements the code must meet, never descriptions of it; "
            "free caches — merge 2026-10-27 (second pass)",
            "D-128 — answer appended 2026-10-28 (question box)"]))

    def test_renames_are_followed_by_name_until_nothing_new(self):
        got = titles(self.home, "D-130 ")
        self.assertEqual(got, cut([
            "D-020 Start a fresh run when the budget runs out — evidence, 2026-10-20",
            "D-126 When the implementer's review budget runs out on fixable findings, start a fresh run — "
            "evidence, 2026-10-27",
            "D-130 When review fixes keep exposing the next gap, spend one bounded round — groomed 2026-10-28",
            "D-130 — answer appended 2026-10-31"]))

    def test_absorbed_ids_and_double_hash_sections_belong_to_the_survivor(self):
        self.assertEqual(titles(self.home, "D-141 "), [
            "D-157 — answer appended 2026-10-31",
            "D-131 / D-169 — answer appended 2026-10-31"])

    def test_a_followed_name_that_is_only_an_id_is_not_followed(self):
        # A heading may put a colon straight after its id ("D-130: …"); the text before the colon is then
        # nothing but the id, and following it by prefix would follow the old id after all.
        self.write(LEDGER.replace('Pre-pass entry "D-130 The FOUNDATIONS text', 'Pre-pass entry "D-130: The FOUNDATIONS text'))
        for t in titles(self.home, "D-128 "):
            self.assertTrue(t.startswith("D-128 "), t)

    def test_term_prints_matching_sections_only(self):
        p = run(self.home, "D-141 ", "second id")
        self.assertIn("Belongs to D-141: its second id is absorbed", p.stdout)
        self.assertNotIn("Belongs to D-141 through its absorbs list.", p.stdout)


if __name__ == "__main__":
    unittest.main()
