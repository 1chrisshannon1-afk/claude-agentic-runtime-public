"""The live hook's copies of gate 7 are byte-identical to the template's (CAR-22, plan revision 4 Components 5).

live/hooks/protected-branch-ask.py imports gate 7 from live/lib/gate7 (installed as ~/.claude/lib/gate7), so the
template and the live install give one verdict for one command only while those files are the template's. A change
to hooks/outward_action_gate.py or hooks/_lib.py that is not copied fails here, as does a hand edit of a copy. The
live runner suite reads the case table from live/tests/fixtures (installed tests cannot see hooks/tests), so that
copy is pinned too.

Skips only when the repo has no live/ tree (a template-only export).
"""
import os

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
LIVE = os.path.join(ROOT, "live")

PAIRS = [
    ("hooks/outward_action_gate.py", "live/lib/gate7/outward_action_gate.py"),
    ("hooks/_lib.py", "live/lib/gate7/_lib.py"),
    ("hooks/tests/data/protected_target_cases.json", "live/tests/fixtures/protected_target_cases.json"),
]


@pytest.mark.parametrize("template,copy", PAIRS, ids=[c for _, c in PAIRS])
def test_live_copy_is_byte_identical(template, copy):
    if not os.path.isdir(LIVE):
        pytest.skip("no live/ tree in this checkout")
    with open(os.path.join(ROOT, template), "rb") as f:
        want = f.read()
    path = os.path.join(ROOT, copy)
    assert os.path.isfile(path), "%s is missing: copy %s to it" % (copy, template)
    with open(path, "rb") as f:
        got = f.read()
    assert got == want, "%s differs from %s: copy the template file over it" % (copy, template)
