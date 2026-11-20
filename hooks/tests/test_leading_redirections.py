"""A shell redirection written BEFORE the program word must not hide the program from the git gates.

`2>/dev/null git reset --hard HEAD`, `>out git stash`, `</dev/null git merge x`, `&>/dev/null git ...` and
`2>&1 git ...` are ordinary shell: the redirection applies and `git` runs. The tokenizer used to read the
redirection word as the program (and `_split_segments` cut `2>&1 git ...` at the `&`), so tokens[0] was never
git and gates 1, 2 and 2c all returned "allow" while the unprefixed form was denied.

Layers: the pure helpers in `_lib`, then gate 1 (block_branch_ops) and the dispatcher chain (gates 1/2) through
`pretooluse_bash.resolve_block`. Gate 2c is covered in test_land_door_gate.py.
"""

from __future__ import annotations

import _lib
import block_branch_ops as bbo
import pretooluse_bash as ptb
import pytest

pytestmark = pytest.mark.usefixtures("sandbox")

# Each prefix spelling the runtime must see through.
PREFIXES = [
    "2>/dev/null ",
    ">out ",
    "</dev/null ",
    "&>/dev/null ",
    "2>&1 ",
    "2> /dev/null ",
    "> out ",
    "&> /dev/null ",
    ">&2 ",
    ">>log ",
    "2>/dev/null 1>&2 ",
    "FOO=1 2>/dev/null ",
    "2>/dev/null FOO=1 ",
    "sudo 2>/dev/null ",
]

# Gate 1 verbs (git state mutations) and gate 2 (bulk staging) that the plain form blocks.
BLOCKED = [
    "git reset --hard HEAD",
    "git stash",
    "git checkout -b x",
    "git branch -D foo",
    "git add -A",
    "git switch main",
]


def _chain(command: str):
    event = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": "/private/tmp"}
    block, _detail = ptb.resolve_block(event, command, "/private/tmp")
    return block


# ---------------------------------------------------------------------------
# _lib: the splitter and the unwrapper.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "tokens, expect",
    [
        (["2>/dev/null", "git", "merge"], ["git", "merge"]),
        ([">", "out", "git", "merge"], ["git", "merge"]),
        (["2>&1", "git", "merge"], ["git", "merge"]),
        (["&>", "out", "git"], ["git"]),
        (["<<<", "text", "bash"], ["bash"]),
        (["<<<text", "bash"], ["bash"]),
        (["<<EOF", "cat"], ["cat"]),
        (["2>/dev/null", ">out", "<in", "git"], ["git"]),
        (["git", "status", "2>/dev/null"], ["git", "status", "2>/dev/null"]),  # trailing: not the program
        (["git", ">out"], ["git", ">out"]),
        ([], []),
    ],
)
def test_strip_leading_redirections(tokens, expect):
    assert _lib.strip_leading_redirections(tokens) == expect


@pytest.mark.parametrize(
    "command, expect",
    [
        ("2>&1 git merge x", ["2>&1 git merge x"]),
        (">&2 git merge x", [">&2 git merge x"]),
        ("&>out git merge x", ["&>out git merge x"]),
        ("git merge x 2>&1", ["git merge x 2>&1"]),
        ("echo hi 2>&1 | git merge", ["echo hi 2>&1", "git merge"]),
        # A real background operator still cuts the command.
        ("git status & git merge x", ["git status", "git merge x"]),
        ("sleep 1 & 2>/dev/null git merge x", ["sleep 1", "2>/dev/null git merge x"]),
    ],
)
def test_ampersand_in_a_redirection_is_not_a_control_operator(command, expect):
    assert _lib._split_segments(command) == expect


@pytest.mark.parametrize("prefix", PREFIXES)
def test_unwrap_command_finds_the_program_behind_a_redirection(prefix):
    toks = _lib._tokenize(prefix + "git stash")
    assert _lib.unwrap_command(toks) == ["git", "stash"]


@pytest.mark.parametrize("prefix", PREFIXES)
def test_git_segments_sees_git_behind_a_redirection(prefix):
    assert _lib.git_segments(prefix + "git stash") == [["git", "stash"]]


# ---------------------------------------------------------------------------
# Gate 1 (state verbs) and gate 2 (bulk staging) through the dispatcher chain.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("prefix", PREFIXES)
@pytest.mark.parametrize("verb", BLOCKED)
def test_gate_1_and_2_deny_a_blocked_verb_behind_a_leading_redirection(prefix, verb):
    assert _chain(verb) is not None, f"the unprefixed form must be denied: {verb}"
    assert _chain(prefix + verb) is not None, f"a leading redirection must not hide: {prefix + verb}"


@pytest.mark.parametrize("prefix", PREFIXES)
@pytest.mark.parametrize("verb", ["git reset --hard HEAD", "git stash", "git branch -D foo"])
def test_block_branch_ops_decision_denies_behind_a_leading_redirection(prefix, verb):
    assert bbo.decision(prefix + verb)[0] is True


@pytest.mark.parametrize("prefix", PREFIXES)
@pytest.mark.parametrize("command", ["git status", "git diff --stat", "git log -1", "git add pkg/a.py"])
def test_a_leading_redirection_does_not_make_an_allowed_command_denied(prefix, command):
    assert _chain(prefix + command) is None


def test_a_redirection_after_the_arguments_is_unchanged():
    assert _chain("git status 2>/dev/null") is None
    assert _chain("git stash 2>&1") is not None
    assert _chain("git reset --hard HEAD >/dev/null 2>&1") is not None
