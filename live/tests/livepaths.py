"""Where live/tests find what they test (CAR-3, plan revision 3, A7 and A18).

  LIVE      the owned tree the tests check: live/ in the repository, ~/.claude once installed (HERE/..).
  PACKAGE   the real ~/.claude, used ONLY for the Lane Control Plane's own files (package dependencies). Read from
            the password database, so the HOME sandbox in conftest.py does not move it. A test module that uses it
            is live_machine (test_live_layout.py checks both rules).
  combined_root()  a temporary copy of LIVE's owned files plus the package files they import or run, so a script
            that finds its siblings through its own realpath (`<its dir>/../lib`) sees our version of every owned
            file and the package's version of every package file, never the installed copy of an owned file.
  LIVE_PACKAGE_ROOT  a staged tree of edited package files (CAR-11): combined_root() takes each package file from it
            where it holds a copy, and from PACKAGE otherwise (package_file()).

This module and conftest.py are the only places under live/tests allowed to reach the real home directory.
"""
import atexit
import json
import os
import pwd
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
LIVE = os.path.dirname(HERE)
REAL_HOME = pwd.getpwuid(os.getuid()).pw_dir
PACKAGE = os.path.join(REAL_HOME, ".claude")

sys.path.insert(0, os.path.join(LIVE, "lib"))
import owned_paths as op  # noqa: E402

_COMBINED = None
# Top-level files of ~/.claude that are neither ours nor on the package list, which a test reads by name. Private
# records (decisions*, ledgers) are never copied.
UNOWNED_TOP = ("statusline.sh",)


def staged_root():
    """LIVE_PACKAGE_ROOT as a directory, or None when it is unset. Set but not a directory is an error, not a quiet
    fall-back to the installed files: a mistyped path would otherwise test the live package and pass."""
    staged = os.environ.get("LIVE_PACKAGE_ROOT")
    if not staged:
        return None
    if staged == "~" or staged.startswith("~/"):          # the real home: conftest.py may have moved HOME already
        staged = REAL_HOME + staged[1:]
    if not os.path.isdir(staged):
        raise RuntimeError("LIVE_PACKAGE_ROOT=%s is not a directory" % os.environ["LIVE_PACKAGE_ROOT"])
    return staged


def package_list():
    with open(os.path.join(PACKAGE, "lanes", "installed.json")) as f:
        return [k[len("~/.claude/"):] for k in json.load(f).get("files", {}) if k.startswith("~/.claude/")]


def overlay():
    """[(relpath, sha256 first 12)] of every package file LIVE_PACKAGE_ROOT overlays, for the pytest header, so a
    run says which staged files it tested."""
    import hashlib
    staged = staged_root()
    if not staged or not package_installed():
        return []
    out = []
    for rel in sorted(package_list()):
        src = os.path.join(staged, rel)
        if os.path.isfile(src):
            with open(src, "rb") as fh:
                data = fh.read()
                out.append((rel, hashlib.sha256(data).hexdigest()[0:12]))
    return out


def package_file(rel):
    """Where a package file is read from: LIVE_PACKAGE_ROOT/<rel> when that variable names a staged tree holding a
    copy of it, else ~/.claude/<rel> (CAR-11). A staged tree carries only the package files a change edits, before
    they are copied into place, so the tests run against them while the live ~/.claude stays untouched. The list of
    package files still comes from the real ~/.claude/lanes/installed.json; the overlay never adds a file to it."""
    staged = staged_root()
    if staged:
        src = os.path.join(staged, rel)
        if os.path.isfile(src):
            return src
    return os.path.join(PACKAGE, rel)


def package_installed():
    return os.path.isfile(os.path.join(PACKAGE, "lanes", "installed.json"))


def combined_root():
    """Build (once per process) and return the combined tree. Owned files come from LIVE; every package file
    under ~/.claude (CLAUDE.md, ticket-criteria.md, bin/lane-state, lib/lane_config.py ...) and UNOWNED_TOP come
    from PACKAGE. Copies, not links, so realpath-based sibling lookups stay inside."""
    global _COMBINED
    if _COMBINED:
        return _COMBINED
    root = tempfile.mkdtemp(prefix="live-combined-")
    atexit.register(shutil.rmtree, root, True)
    for rel in package_list():
        src = package_file(rel)
        if os.path.isfile(src):
            _copy(src, os.path.join(root, rel))
    for name in UNOWNED_TOP:
        src = os.path.join(PACKAGE, name)
        if os.path.isfile(src):
            _copy(src, os.path.join(root, name))
    for top in op.OWNED_DIRS:
        for dirpath, dirs, files in os.walk(os.path.join(LIVE, top)):
            dirs[:] = [d for d in dirs if not op.excluded_component(d)]
            for name in files:
                if op.excluded_component(name):
                    continue
                src = os.path.join(dirpath, name)
                _copy(src, os.path.join(root, os.path.relpath(src, LIVE)))
    os.makedirs(os.path.join(root, "lanes"), exist_ok=True)
    shutil.copy(os.path.join(PACKAGE, "lanes", "installed.json"), os.path.join(root, "lanes", "installed.json"))
    _COMBINED = root
    return root


def _copy(src, dest):
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    shutil.copyfile(src, dest)
    shutil.copymode(src, dest)
