"""Integration pins for `record_review.py --commit <sha>` (#nnnn, lane-land) next to `--print-key` / `--list-reviewers` (#nnnn).

The two pieces were reviewed apart.  Merged, `--commit` is a RECORDING mode (it writes a clean row for a lane commit), so
the two read-only modes must refuse it exactly like every other recording flag: `--print-key` and `--list-reviewers` are
"read-only and exclusive with every recording flag".  Nothing in either piece's own tests combines them.

Intended behavior pinned here:
  * `--print-key ... --commit <sha>` and `--list-reviewers --commit <sha>` exit 2 naming the exclusivity, and record
    nothing;
  * the refusal text lists `--commit` among the recording flags;
  * `--commit` stays a selected mode (so it is exempt from the GH #nnnn implicit-cwd refusal and answers with its own
    "live lane worktree" refusal), which only holds while `_selected_modes` names it.
"""

from __future__ import annotations

import pytest

import record_review as rr
import test_record_review_identity as ident

pytestmark = pytest.mark.identity_enforced

# The sibling module's fixtures (a real repo with three edited files; the autouse enforce-mode env) and helpers.
repo = ident.repo
_env = ident._env
_git, _lines, _rec = ident._git, ident._lines, ident._rec


@pytest.mark.parametrize(
    "read_only",
    [["--print-key", "--paths", "a.py"], ["--list-reviewers"]],
    ids=["print-key", "list-reviewers"],
)
def test_a_read_only_mode_refuses_the_commit_recording_mode(repo, sandbox, capsys, read_only):
    sha = _git(repo, "rev-parse", "HEAD")
    assert _rec(repo, *read_only, "--commit", sha) == 2
    err = capsys.readouterr().err
    assert "read-only and exclusive" in err and "--commit" in err, err
    assert _lines(sandbox) == []


def test_the_read_only_modes_still_work_alone(repo, sandbox, capsys):
    """Control for the test above: the refusal is the combination, not the modes."""
    assert _rec(repo, "--print-key", "--paths", "a.py") == 0
    assert _rec(repo, "--list-reviewers") == 0
    capsys.readouterr()


def test_commit_is_a_selected_mode_so_it_is_not_taken_for_a_flag_only_head_record():
    modes = rr._selected_modes(["record_review.py", "--commit", "deadbeef", "--clean", "--reviewer", "code-reviewer"])
    assert modes == frozenset({"commit"})
    assert rr._records_sha_outcome_from_implicit_cwd({}, ["record_review.py", "--commit", "deadbeef", "--clean"]) is False
