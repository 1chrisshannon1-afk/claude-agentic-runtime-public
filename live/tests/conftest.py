"""Shared pytest setup for live/tests (CAR-3).

Markers, registered here so the tests run the same from the repository, from an installed ~/.claude/tests and
from the public copy:
  live_machine  reads the real ~/.claude (the package list, the package's own modules or binaries)
  private_repo  needs live/MANIFEST, which only the private repository carries; skipped where it is absent
"""
import os

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
LIVE = os.path.dirname(HERE)


REAL_HOME = os.path.expanduser("~")   # read once at import, before any test sandboxes HOME
REAL_REPOS = os.path.join(REAL_HOME, ".claude", "lanes", "repos")


def real_repos(d=None):
    """{name: bytes} of every lanes/repos/*.json under the real ~/.claude (CAR-95 AC19)."""
    d = d or REAL_REPOS
    out = {}
    for name in sorted(os.listdir(d)) if os.path.isdir(d) else []:
        if name.endswith(".json"):
            with open(os.path.join(d, name), "rb") as f:
                out[name] = f.read()
    return out


def repos_problems(before, after):
    """What AC19 forbids after a run: any real lanes/repos/*.json added, removed or changed, or holding `council`.

    A `shadow` (or any value but council) the coordinator set before the run is not a problem while the file is
    unchanged: AC19 asks for byte-identity "and none holds `council`", and refusing every other value failed every
    run, installer smoke included, once shadow was switched on (CAR-95 D2). A file changed to shadow during the run
    still fails, by the byte-identity check."""
    import json
    out = ["%s: %s during the run" % (n, "added" if n not in before else "removed" if n not in after else "changed")
           for n in sorted(set(before) | set(after)) if before.get(n) != after.get(n)]
    for name, data in sorted(after.items()):
        try:
            mode = json.loads(data.decode("utf-8")).get("review_mode")
        except (ValueError, UnicodeDecodeError, AttributeError):
            mode = None
        if b"council" in data or mode == "council":
            out.append("%s: holds review_mode %r / the word council" % (name, mode))
    return out


def pytest_sessionstart(session):
    session.config._real_repos_at_start = real_repos()


def pytest_sessionfinish(session, exitstatus):
    """CAR-95 AC19's end-of-run re-check: the tests set review_mode only in scratch homes, so after the whole run the
    real lanes/repos/*.json are byte-identical to the run's start and none holds `council`. A difference fails the
    run, whatever the tests reported."""
    before = getattr(session.config, "_real_repos_at_start", None)
    if before is None:
        return
    probs = repos_problems(before, real_repos())
    if probs:
        tr = session.config.pluginmanager.get_plugin("terminalreporter")
        for p in probs:
            msg = "AC19: the real ~/.claude/lanes/repos changed: %s" % p
            if tr is not None:
                tr.write_line(msg, red=True)
            else:
                import sys
                sys.stderr.write(msg + "\n")
        session.exitstatus = 1


@pytest.fixture
def real_claude(request):
    """The real ~/.claude, for live_machine tests only: the one sanctioned way a test reaches the live tree."""
    if request.node.get_closest_marker("live_machine") is None:
        pytest.fail("real_claude is for tests marked live_machine")
    path = os.path.join(REAL_HOME, ".claude")
    if not os.path.isfile(os.path.join(path, "lanes", "installed.json")):
        pytest.skip("no Lane Control Plane install on this machine")
    return path


@pytest.fixture(autouse=True)
def _sandbox_home(request, monkeypatch, tmp_path_factory):
    """A7: every test not marked live_machine runs with HOME pointing at an empty temp dir, so a hidden dependency
    on the real ~/.claude fails loudly instead of quietly testing the installed copy."""
    if request.node.get_closest_marker("live_machine") is not None:
        return
    monkeypatch.setenv("HOME", str(tmp_path_factory.mktemp("home")))


def pytest_report_header(config):
    """With LIVE_PACKAGE_ROOT set: the staged package files this run overlays, each with its sha256 (CAR-11)."""
    import sys
    sys.path.insert(0, HERE)
    import livepaths
    staged = livepaths.staged_root()                 # set but missing fails the run here, before any test
    if not staged:
        return None
    files = livepaths.overlay()
    return ["LIVE_PACKAGE_ROOT=%s overlays %d package file%s:" % (staged, len(files), "" if len(files) == 1 else "s")] + \
        ["  %s  %s" % (sha, rel) for rel, sha in files]


def pytest_configure(config):
    config.addinivalue_line("markers", "live_machine: reads the real ~/.claude (package list or package code)")
    config.addinivalue_line("markers", "private_repo: needs live/MANIFEST; skipped where it is absent")


def pytest_collection_modifyitems(config, items):
    if os.path.exists(os.path.join(LIVE, "MANIFEST")):
        return
    skip = pytest.mark.skip(reason="live/MANIFEST is absent (public copy or installed tree)")
    for item in items:
        if "private_repo" in item.keywords:
            item.add_marker(skip)
