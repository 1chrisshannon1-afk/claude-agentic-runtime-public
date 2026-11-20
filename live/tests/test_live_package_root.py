#!/usr/bin/env python3
"""LIVE_PACKAGE_ROOT, the staged package overlay of livepaths.py (CAR-11, test-architect L6).

A mistyped LIVE_PACKAGE_ROOT must fail the run, not fall back to the installed package files and pass against them;
and a run with the overlay says, in its header, which staged files it tested, each with its sha256.
"""
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

import pytest  # noqa: E402

pytestmark = pytest.mark.live_machine   # reads the real ~/.claude/lanes/installed.json (the package list)

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, HERE)
import livepaths  # noqa: E402


def env(**extra):
    e = {k: v for k, v in os.environ.items() if k != "LIVE_PACKAGE_ROOT"}
    e.update(extra)
    return e


class LivePackageRoot(unittest.TestCase):
    def test_a_root_that_is_not_a_directory_fails(self):
        missing = os.path.join(tempfile.gettempdir(), "no-such-staged-tree-%d" % os.getpid())
        p = subprocess.run([sys.executable, "-c", "import livepaths; livepaths.package_file('bin/lane-state')"],
                           cwd=HERE, env=env(LIVE_PACKAGE_ROOT=missing), capture_output=True, text=True)
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("LIVE_PACKAGE_ROOT=%s is not a directory" % missing, p.stderr)

    def test_the_header_names_each_overlaid_file_with_its_sha(self):
        if not livepaths.package_installed():
            self.skipTest("no Lane Control Plane install on this machine")
        pkg = livepaths.package_list()
        self.assertIn("bin/lane-state", pkg)
        staged = tempfile.mkdtemp(prefix="staged-")
        try:
            os.makedirs(os.path.join(staged, "bin"))
            with open(os.path.join(staged, "bin", "lane-state"), "w") as f:
                f.write("# a staged copy\n")
            with open(os.path.join(staged, "not-a-package-file"), "w") as f:
                f.write("never listed\n")
            sha = hashlib.sha256(b"# a staged copy\n").hexdigest()[:12]
            p = subprocess.run([sys.executable, "-m", "pytest", "--collect-only", "-p", "no:cacheprovider",
                                os.path.join(HERE, "test_live_package_root.py")],
                               cwd=os.path.dirname(os.path.dirname(HERE)), env=env(LIVE_PACKAGE_ROOT=staged),
                               capture_output=True, text=True, timeout=120)
            self.assertIn("LIVE_PACKAGE_ROOT=%s overlays 1 package file:" % staged, p.stdout)
            self.assertIn("  %s  bin/lane-state" % sha, p.stdout)
            self.assertNotIn("not-a-package-file", p.stdout)
        finally:
            shutil.rmtree(staged, True)


if __name__ == "__main__":
    unittest.main()
