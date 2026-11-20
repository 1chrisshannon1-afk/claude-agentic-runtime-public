"""validate_config's integrations.signin.identity (KEY-8601).

Run with pytest:
  installed, from ~/.claude:        python3 -m pytest tests/test_lane_config.py -q -p no:cacheprovider
  in the repository, from its root:  python3 -m pytest live/tests/test_lane_config.py -q -p no:cacheprovider -m live_machine

Where it finds the lane_config.py it tests (CAR-31). lane_config.py is a package file, so live/ never holds it
(D-167); nothing is resolved at import, so collecting this file imports no package module. setUpModule resolves it:
  - <its own folder>/../lib/lane_config.py when that file exists: an installed ~/.claude, or a tree built by
    livepaths.combined_root(), so the copy beside it is the one tested;
  - otherwise (the repository's live/tests) the copy in livepaths.combined_root(): this branch's owned files plus
    the installed package's files.
It is loaded under its own module name, so a lane_config another module imported cannot stand in for it, and
setUpModule then checks that the module tested is that tree's copy, with the expected tree worked out again apart
from _resolve (both use the same _livepaths() helper).
"""
import copy
import importlib.util
import os
import sys
import unittest

import pytest

pytestmark = pytest.mark.live_machine     # uses combined_root() in the repository (test_live_layout.py, rule 2)

HERE = os.path.dirname(os.path.abspath(__file__))
lane_config = None                        # set by setUpModule
LIB = None


def _livepaths():
    """live/tests' livepaths, beside this file (the repository and an installed ~/.claude/tests both carry it)."""
    if HERE not in sys.path:
        sys.path.insert(0, HERE)
    import livepaths
    return livepaths


def _resolve():
    """Load the lane_config.py under test, once per process."""
    global lane_config, LIB
    if lane_config is None:
        top = os.path.realpath(os.path.join(HERE, ".."))
        if os.path.isfile(os.path.join(top, "lib", "lane_config.py")):
            LIB = os.path.join(top, "lib")
        else:
            LIB = os.path.join(os.path.realpath(_livepaths().combined_root()), "lib")
        spec = importlib.util.spec_from_file_location("lane_config_under_test", os.path.join(LIB, "lane_config.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        lane_config = mod
    return lane_config


def _assert_that_trees_copy():
    """The tested module is the copy in the tree this file runs from, worked out again apart from _resolve (through
    the same _livepaths() helper):
    <its folder>/.. when that holds lib/lane_config.py, else the combined tree, and then never the installed copy."""
    tested = os.path.realpath(lane_config.__file__)
    top = os.path.realpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
    if os.path.isfile(os.path.join(top, "lib", "lane_config.py")):
        expected = top
    else:
        lp = _livepaths()
        expected = os.path.realpath(lp.combined_root())
        installed = os.path.realpath(os.path.join(lp.PACKAGE, "lib", "lane_config.py"))
        assert tested != installed, "the repository run tested the installed lane_config.py: %s" % tested
    assert tested == os.path.join(expected, "lib", "lane_config.py"), \
        "lane_config.py tested is %s, not the copy in %s" % (tested, expected)


def setUpModule():
    _resolve()
    _assert_that_trees_copy()
    sys.stderr.write("\n[test_lane_config] lane_config %s\n" % os.path.realpath(lane_config.__file__))

GOOD = {"path": "/api/auth/me", "fields": ["email", "companyAccess", "applicationRoles"]}


def config(identity=..., signin=True):
    si = {"kind": "storage_state", "file": "~/.claude/lanes/signin/state.json", "login_url": "http://localhost/login"}
    if identity is not ...:
        si["identity"] = identity
    return {"schema": lane_config.SCHEMA, "integrations": {"signin": si if signin else None}}


class IdentityValidation(unittest.TestCase):
    def accepts(self, cfg):
        lane_config.validate_config(cfg)  # raises on any problem

    def rejects(self, identity, names):
        with self.assertRaises(lane_config.ConfigError) as cm:
            lane_config.validate_config(config(identity))
        self.assertIn(names, str(cm.exception))
        return str(cm.exception)

    def test_accepts_absent_null_and_well_formed(self):
        self.accepts(config())
        self.accepts(config(None))
        self.accepts(config(copy.deepcopy(GOOD)))
        self.accepts(config({"path": "/me", "fields": ["email"]}))
        self.accepts(config(signin=False))

    def test_rejects_not_an_object(self):
        for bad in ("/api/auth/me", ["email"], 3, True, {"not_applicable": "none"}):
            with self.subTest(bad=bad):
                self.rejects(bad, "integrations.signin.identity")

    def test_rejects_path_missing_or_not_a_string(self):
        self.rejects({"fields": ["email"]}, "integrations.signin.identity.path")
        self.rejects({"path": 3, "fields": ["email"]}, "integrations.signin.identity.path")
        self.rejects({"path": None, "fields": ["email"]}, "integrations.signin.identity.path")

    def test_rejects_a_path_that_is_not_one_local_path(self):
        for bad in ("api/auth/me", "", "//evil.example/me", "/api\\me", "/api/auth/me?x=1", "/api/auth/me#x",
                    "http://evil.example/me", "@evil.example/me"):
            with self.subTest(path=bad):
                self.rejects({"path": bad, "fields": ["email"]}, "integrations.signin.identity.path")

    def test_rejects_bad_fields(self):
        for bad in (None, "email", [], [3], ["email", ""], ["email", "  "], ["email", "email"], {"email": 1}):
            with self.subTest(fields=bad):
                ident = {"path": "/api/auth/me"}
                if bad is not None:
                    ident["fields"] = bad
                self.rejects(ident, "integrations.signin.identity.fields")

    def test_a_bad_identity_names_only_its_own_field(self):
        msg = self.rejects({"path": "/ok", "fields": ["a", "a"]}, "integrations.signin.identity.fields")
        self.assertNotIn("identity.path", msg)
        msg = self.rejects({"path": "//x", "fields": ["a"]}, "integrations.signin.identity.path")
        self.assertNotIn("identity.fields", msg)


if __name__ == "__main__":
    unittest.main()
