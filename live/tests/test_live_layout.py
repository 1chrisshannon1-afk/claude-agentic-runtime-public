"""Collection rules for live/tests (CAR-3, plan revision 3, A7).

1. No test module reaches the real home directory itself (expanduser, Path.home, getpwuid, a read of HOME from
   the environment): only conftest.py and livepaths.py may, so every test checks live/ (HERE/..), not the
   installed copy.
2. A module that uses livepaths.PACKAGE or combined_root() (a package dependency) is marked live_machine at
   module level.
3. live_machine: no module builds an owned file's path from PACKAGE (os.path.join(PACKAGE, "<dir>", "<file>")
   naming a file that is ours): owned files come from LIVE.
"""
import ast
import os
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import livepaths  # noqa: E402

ALLOWED = {"conftest.py", "livepaths.py"}
HOME_CALLS = {"expanduser", "home", "getpwuid", "getpwnam"}


def modules():
    for name in sorted(os.listdir(HERE)):
        if name.endswith(".py") and name not in ALLOWED:
            with open(os.path.join(HERE, name)) as f:
                yield name, ast.parse(f.read(), name)


def _name(node):
    if isinstance(node, ast.Attribute):
        return node.attr
    if isinstance(node, ast.Name):
        return node.id
    return None


def _reads_home(node):
    """os.environ["HOME"], os.environ.get("HOME") or os.getenv("HOME") as a value."""
    if isinstance(node, ast.Subscript) and _name(node.value) == "environ":
        return isinstance(node.slice, ast.Constant) and node.slice.value == "HOME" and isinstance(node.ctx, ast.Load)
    if isinstance(node, ast.Call) and _name(node.func) in ("get", "getenv") and node.args:
        a = node.args[0]
        return isinstance(a, ast.Constant) and a.value == "HOME"
    return False


def home_reaches(tree):
    """Lines that reach the real home: a home-resolving call, or HOME read from the environment and used to build
    a path (inside a join, a concatenation or a format). Saving HOME to restore it later is not a reach."""
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and _name(node.func) in HOME_CALLS:
            out.append(node.lineno)
        builds = (isinstance(node, ast.Call) and _name(node.func) == "join") or isinstance(node, (ast.BinOp,
                                                                                                    ast.JoinedStr))
        if builds and any(_reads_home(n) for n in ast.walk(node) if n is not node):
            out.append(node.lineno)
    return sorted(set(out))


def uses_package(tree):
    return any(isinstance(n, (ast.Name, ast.Attribute)) and _name(n) in ("PACKAGE", "combined_root")
               for n in ast.walk(tree))


def module_marked_live_machine(tree):
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(_name(t) == "pytestmark" for t in node.targets):
            return "live_machine" in ast.dump(node.value)
    return False


def test_no_test_module_reaches_the_real_home():
    bad = {name: lines for name, tree in modules() if (lines := home_reaches(tree))}
    assert not bad, "test modules reaching the real home directory (use livepaths.LIVE / PACKAGE): %s" % bad


def _marked(node):
    return any("live_machine" in ast.dump(d) for d in getattr(node, "decorator_list", []))


def unmarked_package_users(tree):
    """Where a module uses a package dependency without the marker: [] when the module is marked as a whole;
    otherwise every top-level statement, class or function that uses one and is not itself marked (a method of an
    unmarked class counts only if the method carries the mark)."""
    if module_marked_live_machine(tree):
        return []
    bad = []
    for node in tree.body:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            continue
        if isinstance(node, ast.ClassDef) and not _marked(node):
            for item in node.body:
                if uses_package(item) and not _marked(item):
                    bad.append(getattr(item, "lineno", node.lineno))
        elif isinstance(node, ast.FunctionDef) and not _marked(node) and node.name.startswith("test"):
            if uses_package(node):
                bad.append(node.lineno)
        elif not isinstance(node, (ast.ClassDef, ast.FunctionDef)) and uses_package(node):
            bad.append(node.lineno)                          # used at import: the whole module needs the mark
    return bad


def test_package_users_are_marked_live_machine():
    bad = {name: lines for name, tree in modules() if (lines := unmarked_package_users(tree))}
    assert not bad, "package dependencies used outside a live_machine test (module or test mark): %s" % bad


@pytest.mark.live_machine
def test_no_owned_path_is_built_from_the_package_root(real_claude):
    package = livepaths.op.package_paths(real_claude)
    bad = []
    for name, tree in modules():
        bad += ["%s:%d %s" % (name, line, rel) for line, rel in owned_built_from_package(tree, package)]
    assert not bad, "owned files built from the package root (use livepaths.LIVE): %s" % bad


def owned_built_from_package(tree, package):
    """[(line, rel)] for each os.path.join(PACKAGE, <literal parts>) naming a file that is ours."""
    out = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and _name(node.func) == "join" and node.args
                and _name(node.args[0]) == "PACKAGE"):
            continue
        parts = [a.value for a in node.args[1:] if isinstance(a, ast.Constant) and isinstance(a.value, str)]
        if len(parts) != len(node.args) - 1:
            continue                                         # a computed part: not a literal owned path
        rel = "/".join(parts)
        if livepaths.op.is_owned_rule(rel, package):
            out.append((node.lineno, rel))
    return out


def test_home_is_sandboxed_outside_live_machine():
    home = os.environ["HOME"]
    assert os.path.realpath(home) != os.path.realpath(livepaths.REAL_HOME)
    assert not os.path.exists(os.path.join(home, ".claude")), "the sandbox HOME starts empty"


def test_the_rules_catch_what_they_name():
    """The checks above are not vacuous: each flags a small sample of what it forbids."""
    assert home_reaches(ast.parse("import os\nx = os.path.expanduser('~/.claude/bin/x')"))
    assert home_reaches(ast.parse("import os\nx = os.path.join(os.environ['HOME'], '.claude', 'bin')"))
    assert home_reaches(ast.parse("import os\nx = os.environ.get('HOME') + '/.claude/bin'"))
    assert home_reaches(ast.parse("import os\nx = f\"{os.getenv('HOME')}/.claude\""))
    assert not home_reaches(ast.parse("import os\nold = os.environ.get('HOME')"))
    assert not home_reaches(ast.parse("import os\nx = os.path.join(os.environ.get('PATH'), 'a')"))
    t = ast.parse("from livepaths import PACKAGE\nimport os\nX = os.path.join(PACKAGE, 'bin', 'lane-state')")
    assert unmarked_package_users(t) == [3]
    t2 = ast.parse("import pytest\npytestmark = pytest.mark.live_machine\nfrom livepaths import PACKAGE\nX = PACKAGE\n")
    assert unmarked_package_users(t2) == []
    t3 = ast.parse("class T:\n    def test_a(self):\n        return combined_root()\n"
                   "    @pytest.mark.live_machine\n    def test_b(self):\n        return combined_root()\n")
    assert unmarked_package_users(t3) == [2]
    t5 = ast.parse("X = os.path.join(PACKAGE, 'hooks', 'rc-record.py')\nY = os.path.join(PACKAGE, 'bin', 'lane-state')")
    assert owned_built_from_package(t5, frozenset({"bin/lane-state"})) == [(1, "hooks/rc-record.py")]
    t4 = ast.parse("@pytest.mark.live_machine\nclass T:\n    def test_a(self):\n        return PACKAGE\n")
    assert unmarked_package_users(t4) == []
