"""Hermetic tests for the one-door-for-landing gate (lane local-land plan, Phase 4 item 3).

In a repo whose lane manifest says `lane.land_mode: "local_merge"`, the only way a branch
reaches the base branch is `lane.sh land` / `land-recover` (the hooks see only that command
line, never the git it spawns). So a TYPED landing verb is denied in the MAIN tree:
`git merge`, `git pull`, `git revert -m`, `git read-tree` with -u/-m/--reset, `git update-ref`
on the base branch, `git commit-tree`, `git symbolic-ref HEAD <ref>`. In a lane worktree
`git merge` is allowed. `git merge --continue` is denied EVERYWHERE in such a repo (finish
with `git commit` so gate 3b reviews it). A `pr`-mode repo, a repo whose manifest has no
land_mode key and a repo with no manifest are unchanged.

Driven through the dispatcher's `resolve_block` (so a gate that is not wired in fails the
denial tests) against real throwaway repos and linked worktrees.
"""

from __future__ import annotations

import io
import itertools
import json
import os
import shutil
import subprocess
import warnings

import outward_action_gate as oag
import pretooluse_bash as ptb
import pytest

# Every test runs in the hermetic ~/.claude sandbox: main() logs a would-block, and enforcing() reads the markers.
pytestmark = pytest.mark.usefixtures("sandbox")

HOOK = "land_door_gate"
BASE = "work/base"
DOOR_MSG = "use lane.sh land, or do it in a lane"
CONTINUE_MSG = "finish with git commit so gate 3b reviews it"


# ===========================================================================
# Helpers.
# ===========================================================================


def _git(repo, *args):
    env = dict(os.environ)
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    env["GIT_TERMINAL_PROMPT"] = "0"
    for k in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        env.pop(k, None)
    env.update(
        GIT_AUTHOR_NAME="t",
        GIT_AUTHOR_EMAIL="t@t",
        GIT_COMMITTER_NAME="t",
        GIT_COMMITTER_EMAIL="t@t",
    )
    return subprocess.run(
        ["git", *args],
        cwd=str(repo),
        capture_output=True,
        text=True,
        timeout=15,
        env=env,
        check=True,
    )


def _write_manifest(root, lane):
    mdir = root / ".claude" / "oversight"
    mdir.mkdir(parents=True, exist_ok=True)
    body = {"schema": 1, "lane": lane} if lane is not None else {"schema": 1}
    (mdir / "manifest.json").write_text(json.dumps(body))


def _commit_manifest(root, lane, message="flip the manifest"):
    """Write the manifest AND commit it on the checked-out branch (the only way the door follows a change)."""
    _write_manifest(root, lane)
    _git(root, "add", ".claude/oversight/manifest.json")
    _git(root, "commit", "-q", "-m", message, "--", ".claude/oversight/manifest.json")


def _init_repo(path, lane):
    """A repo on branch BASE with one commit and (when `lane` is not None) a manifest carrying it."""
    path.mkdir()
    _git(path, "init", "-q", "-b", BASE)
    (path / "a.txt").write_text("0\n")
    if lane is not None:
        _write_manifest(path, lane)
    _git(path, "add", ".")
    _git(path, "commit", "-q", "-m", "genesis")
    return path


LOCAL_MERGE = {"land_mode": "local_merge", "base_ref": BASE}


@pytest.fixture
def repo(tmp_path):
    """A local_merge repo: its main tree plus one linked worktree (a lane)."""
    main = _init_repo(tmp_path / "main", LOCAL_MERGE)
    lane = tmp_path / "lane-a"
    _git(main, "worktree", "add", "-q", "-b", "lane-a", str(lane))
    (main / "pkg").mkdir()
    (lane / "pkg").mkdir()
    return main.resolve(), lane.resolve()


def _event(command, cwd):
    return {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(cwd)}


def _land_block(command, cwd):
    """The land-door block the dispatcher resolves for `command` run in `cwd`, or None."""
    block, _detail = ptb.resolve_block(_event(command, cwd), command, str(cwd))
    if block is not None and block.hook == HOOK:
        return block
    return None


def _denied(command, cwd):
    return _land_block(command, cwd) is not None


# ===========================================================================
# Main tree of a local_merge repo: every typed landing verb is denied.
# ===========================================================================

DENIED_IN_MAIN = [
    # merge, every spelling that is not an undo
    "git merge feature",
    "git merge",
    "git merge --no-ff feature",
    "git merge --ff-only feature",
    "git merge --squash feature",
    "git --no-pager merge feature",
    "git -c core.editor=true merge feature",
    # pull
    "git pull",
    "git pull --ff-only origin main",
    "git pull --rebase",
    # revert with a mainline
    "git revert -m 1 HEAD",
    "git revert -m1 HEAD",
    "git revert --mainline 1 HEAD",
    "git revert --mainline=1 HEAD",
    "git revert --main 1 HEAD",
    "git revert -nm 1 HEAD",
    "git revert -n -m 1 HEAD",
    # read-tree that updates the index or the work tree
    "git read-tree -u HEAD",
    "git read-tree -m HEAD",
    "git read-tree --reset HEAD",
    "git read-tree -um HEAD",
    "git read-tree -m -u HEAD lane-a",
    # update-ref on the base branch (and on HEAD, which is the base branch in the main tree)
    f"git update-ref refs/heads/{BASE} HEAD",
    f"git update-ref -m why refs/heads/{BASE} HEAD",
    f"git update-ref -d refs/heads/{BASE}",
    f"git update-ref --no-deref refs/heads/{BASE} HEAD",
    "git update-ref HEAD lane-a",
    "git update-ref --stdin",
    # commit-tree
    "git commit-tree HEAD^{tree} -p HEAD -m x",
    "git commit-tree HEAD^{tree}",
    # symbolic-ref HEAD <ref>
    "git symbolic-ref HEAD refs/heads/lane-a",
    "git symbolic-ref -m why HEAD refs/heads/lane-a",
    # wrapper and prefix spellings
    "bash -c 'git merge feature'",
    'sh -c "git pull"',
    "bash -lc 'git revert -m 1 HEAD'",
    "env FOO=1 git merge feature",
    "FOO=1 git merge feature",
    "command git merge feature",
    "/usr/bin/git merge feature",
    "git -C . merge feature",
    "eval 'git merge feature'",
    "bash -c 'bash -c \"git merge feature\"'",
    "echo go | xargs git merge",
    "git-merge feature",
    "git-pull",
    "/usr/libexec/git-core/git-merge feature",
    # compound commands
    "git status && git merge feature",
    "echo hi; git pull",
    "git log | head -1 || git merge feature",
    "(git merge feature)",
    "{ git commit-tree HEAD^{tree}; }",
]


@pytest.mark.parametrize("command", DENIED_IN_MAIN)
def test_main_tree_denies_typed_landing(repo, command):
    main, _lane = repo
    block = _land_block(command, main)
    assert block is not None, f"expected the land door to deny: {command}"
    assert DOOR_MSG in block.message


@pytest.mark.parametrize(
    "command", DENIED_IN_MAIN[:6] + ["git read-tree -u HEAD", "git commit-tree HEAD^{tree}"]
)
def test_main_subdirectory_is_still_the_main_tree(repo, command):
    main, _lane = repo
    assert _denied(command, main / "pkg")


ALLOWED_IN_MAIN = [
    # the only undo of a stuck merge
    "git merge --abort",
    "git merge --quit",
    # reads and ordinary verbs
    "git status",
    "git log --merges -3",
    "git fetch origin",
    "git merge-base HEAD lane-a",
    "git mergetool --tool-help",
    "git diff HEAD",
    # revert without a mainline, including a strategy option containing an m
    "git revert HEAD",
    "git revert --no-edit HEAD",
    "git revert -n HEAD",
    "git revert -Xrename-threshold=50 HEAD",
    "git revert -S HEAD",
    # read-tree that only fills the index from a tree
    "git read-tree HEAD",
    "git read-tree --empty",
    # update-ref on something that is not the base branch
    "git update-ref refs/heads/lane-a HEAD",
    "git update-ref refs/lane/mark HEAD",
    f"git update-ref refs/heads/{BASE}-two HEAD",
    f"git update-ref refs/remotes/origin/{BASE} HEAD",
    # symbolic-ref reads and non-HEAD symbolic refs
    "git symbolic-ref HEAD",
    "git symbolic-ref --short HEAD",
    "git symbolic-ref -q HEAD",
    "git symbolic-ref refs/remotes/origin/HEAD refs/remotes/origin/main",
    # text that only mentions a verb
    "echo git merge feature",
    "git log --grep='git merge'",
    "grep -n 'git pull' README.md",
    # lane.sh is the door, and the hook sees only its own command line
    "bash scripts/lane.sh land 123",
    "bash ~/.claude/scripts/lane.sh land 123",
    "scripts/lane.sh land-recover 123 --resolved",
    "lane.sh sync 123",
]


@pytest.mark.parametrize("command", ALLOWED_IN_MAIN)
def test_main_tree_allows_everything_else(repo, command):
    main, _lane = repo
    assert not _denied(command, main), f"the land door must not deny: {command}"


def test_a_typed_git_next_to_lane_sh_is_still_denied(repo):
    main, _lane = repo
    assert _denied("bash scripts/lane.sh land 123 && git merge feature", main)


# ===========================================================================
# `git merge --continue`: denied everywhere in a local_merge repo.
# ===========================================================================

CONTINUE_FORMS = [
    "git merge --continue",
    "git merge --conti",
    "git merge --con",
    "git -C {where} merge --continue",
    "bash -c 'git merge --continue'",
    "env GIT_EDITOR=true git merge --continue",
    "git status && git merge --continue",
]


@pytest.mark.parametrize("template", CONTINUE_FORMS)
def test_merge_continue_is_denied_in_the_main_tree(repo, template):
    main, _lane = repo
    block = _land_block(template.format(where=main), main)
    assert block is not None
    assert CONTINUE_MSG in block.message


@pytest.mark.parametrize("template", CONTINUE_FORMS)
def test_merge_continue_is_denied_in_a_lane_worktree(repo, template):
    _main, lane = repo
    block = _land_block(template.format(where=lane), lane)
    assert block is not None
    assert CONTINUE_MSG in block.message


def test_merge_continue_is_denied_in_a_lane_whose_own_manifest_is_stale(tmp_path):
    """The lane's checkout of the manifest can lag the base branch: the manifest COMMITTED at HEAD of the
    main worktree decides (a flip that is only in the main working copy does not count, see the #nnnn tests)."""
    main = _init_repo(tmp_path / "main", {"base_ref": BASE})  # no land_mode yet
    lane = tmp_path / "lane-a"
    _git(main, "worktree", "add", "-q", "-b", "lane-a", str(lane))
    _commit_manifest(main, LOCAL_MERGE)  # the base branch now says local_merge; the lane's copy lags
    assert _denied("git merge --continue", lane)
    assert not _denied("git merge feature", lane)  # still a lane: merge itself is allowed there


def test_merge_continue_is_allowed_in_a_pr_mode_repo(tmp_path):
    main = _init_repo(tmp_path / "main", {"land_mode": "pr", "base_ref": "origin/main"})
    assert not _denied("git merge --continue", main)


# ===========================================================================
# A lane worktree: the plan's one allowance.
# ===========================================================================

ALLOWED_IN_LANE = [
    "git merge feature",
    "git merge --no-ff feature",
    "git merge --abort",
    "git pull",
    "git revert -m 1 HEAD",
    "git read-tree -u HEAD",
    "git commit-tree HEAD^{tree}",
    "git update-ref refs/heads/lane-a HEAD",  # a lane moves its OWN branch; the base branch is denied (below)
    "git symbolic-ref HEAD refs/heads/lane-a",
    "bash -c 'git merge feature'",
    "git status && git merge feature",
    "git -C . merge feature",
]


@pytest.mark.parametrize("command", ALLOWED_IN_LANE)
def test_lane_worktree_allows_merge_and_the_rest(repo, command):
    _main, lane = repo
    assert not _denied(command, lane), f"a lane worktree must not be denied: {command}"


def test_lane_subdirectory_is_still_a_lane(repo):
    _main, lane = repo
    assert not _denied("git merge feature", lane / "pkg")


# ===========================================================================
# Where the command really runs: -C, cd, and a mixed compound.
# ===========================================================================


def test_git_dash_C_into_the_main_tree_from_a_lane_is_denied(repo):
    main, lane = repo
    assert _denied(f"git -C {main} merge feature", lane)
    assert _denied(f"git -C {main} pull", lane)


def test_git_dash_C_into_a_lane_from_the_main_tree_is_allowed(repo):
    main, lane = repo
    assert not _denied(f"git -C {lane} merge feature", main)


def test_a_main_tree_merge_after_a_lane_dash_C_segment_is_denied(repo):
    """The per-segment directory: an earlier `git -C <lane>` must not make a later bare merge a lane merge."""
    main, lane = repo
    assert _denied(f"git -C {lane} status && git merge feature", main)


def test_cd_into_the_main_tree_from_a_lane_is_denied(repo):
    main, lane = repo
    assert _denied(f"cd {main} && git merge feature", lane)
    assert _denied(f"bash -c 'cd {main} && git merge feature'", lane)


def test_cd_into_a_lane_from_the_main_tree_is_allowed(repo):
    main, lane = repo
    assert not _denied(f"cd {lane} && git merge feature", main)


def test_a_cd_that_is_not_a_leading_and_chain_is_unprovable_and_denied(repo):
    """`;` and `||` joins leave the real directory unknowable: a landing verb after one is denied."""
    main, lane = repo
    assert _denied(f"cd {main}; git merge feature", lane)
    assert _denied(f"cd {main} || git merge feature", lane)
    assert _denied(f"(cd {main} && git merge feature)", lane)


def test_env_chdir_is_unprovable_and_denied(repo):
    main, lane = repo
    assert _denied(f"env -C {main} git merge feature", lane)
    assert not _denied(
        "env FOO=1 git -C . merge feature", lane
    )  # a git -C after env is not an env chdir


def test_a_git_dir_or_work_tree_override_is_unprovable_and_denied(repo):
    main, lane = repo
    assert _denied(f"git --git-dir={main}/.git merge feature", lane)
    assert _denied(f"git --work-tree={main} merge feature", lane)
    assert _denied(f"GIT_DIR={main}/.git git merge feature", lane)


# ===========================================================================
# Repos the gate must leave alone.
# ===========================================================================

LANDING_COMMANDS = [
    "git merge feature",
    "git pull",
    "git revert -m 1 HEAD",
    "git read-tree -u HEAD",
    "git commit-tree HEAD^{tree}",
    "git symbolic-ref HEAD refs/heads/x",
    f"git update-ref refs/heads/{BASE} HEAD",
    "git merge --continue",
]


@pytest.mark.parametrize("command", LANDING_COMMANDS)
def test_pr_mode_repo_is_unchanged(tmp_path, command):
    main = _init_repo(tmp_path / "main", {"land_mode": "pr", "base_ref": "origin/main"})
    assert not _denied(command, main)


@pytest.mark.parametrize("command", LANDING_COMMANDS)
def test_manifest_without_a_land_mode_key_reads_as_pr(tmp_path, command):
    main = _init_repo(tmp_path / "main", {"base_ref": "origin/main", "pr_target": "main"})
    assert not _denied(command, main)


@pytest.mark.parametrize("command", LANDING_COMMANDS)
def test_manifest_with_no_lane_block_reads_as_pr(tmp_path, command):
    main = _init_repo(tmp_path / "main", None)
    assert not _denied(command, main)


@pytest.mark.parametrize("command", LANDING_COMMANDS)
def test_repo_without_a_manifest_is_unchanged(tmp_path, command):
    main = _init_repo(tmp_path / "plain", None)
    assert not (main / ".claude").exists()
    assert not _denied(command, main)


@pytest.mark.parametrize(
    "body", ["{not json", "[]", '"local_merge"', '{"lane": "local_merge"}', '{"lane": []}']
)
def test_unreadable_or_misshapen_manifest_reads_as_pr(tmp_path, body):
    main = _init_repo(tmp_path / "main", None)
    mdir = main / ".claude" / "oversight"
    mdir.mkdir(parents=True)
    (mdir / "manifest.json").write_text(body)
    assert not _denied("git merge feature", main)
    assert not _denied("git merge --continue", main)


def test_a_directory_that_is_not_a_repo_is_unchanged(tmp_path):
    plain = tmp_path / "not-a-repo"
    plain.mkdir()
    assert not _denied("git merge feature", plain)


def test_pr_mode_lane_is_unchanged(tmp_path):
    main = _init_repo(tmp_path / "main", {"land_mode": "pr", "base_ref": "origin/main"})
    lane = tmp_path / "lane-a"
    _git(main, "worktree", "add", "-q", "-b", "lane-a", str(lane))
    assert not _denied("git merge feature", lane)
    assert not _denied("git merge --continue", lane)


def test_update_ref_on_an_unnamed_base_is_denied_for_every_branch(tmp_path):
    """No lane.base_ref in a local_merge manifest: the door cannot tell which branch is the base, so any branch ref."""
    main = _init_repo(tmp_path / "main", {"land_mode": "local_merge"})
    assert _denied("git update-ref refs/heads/anything HEAD", main)
    assert not _denied("git update-ref refs/lane/mark HEAD", main)


# ===========================================================================
# GH #nnnn: the door arms from the manifest COMMITTED at HEAD of the main worktree, and only from it.
# ===========================================================================

PR_MODE = {"land_mode": "pr", "base_ref": "origin/main"}
OTHER_BASE = "work/some-other-base"
LANDING_IN_MAIN = ["git merge feature", "git pull", f"git update-ref refs/heads/{BASE} HEAD"]


def _lane_of(main, name="lane-a"):
    lane = main.parent / name
    _git(main, "worktree", "add", "-q", "-b", name, str(lane))
    return lane.resolve()


def _two_trees_committed_local_merge(tmp_path):
    main = _init_repo(tmp_path / "main", LOCAL_MERGE)
    return main.resolve(), _lane_of(main)


@pytest.mark.parametrize("command", LANDING_IN_MAIN)
def test_dirty_pr_edit_of_the_main_manifest_does_not_disarm_the_door(tmp_path, command):
    main, _lane = _two_trees_committed_local_merge(tmp_path)
    _write_manifest(main, PR_MODE)  # uncommitted: committed HEAD still says local_merge
    assert _denied(command, main)


@pytest.mark.parametrize("command", LANDING_IN_MAIN)
def test_deleting_the_main_manifest_does_not_disarm_the_door(tmp_path, command):
    main, _lane = _two_trees_committed_local_merge(tmp_path)
    (main / ".claude" / "oversight" / "manifest.json").unlink()
    assert _denied(command, main)


@pytest.mark.parametrize("command", LANDING_IN_MAIN)
def test_breaking_the_main_manifest_json_does_not_disarm_the_door(tmp_path, command):
    main, _lane = _two_trees_committed_local_merge(tmp_path)
    (main / ".claude" / "oversight" / "manifest.json").write_text("{not json")
    assert _denied(command, main)


def test_a_staged_but_uncommitted_pr_flip_does_not_disarm_the_door(tmp_path):
    main, _lane = _two_trees_committed_local_merge(tmp_path)
    _write_manifest(main, PR_MODE)
    _git(main, "add", ".claude/oversight/manifest.json")  # in the index, not at HEAD
    assert _denied("git merge feature", main)


@pytest.mark.parametrize("edit", ["pr", "deleted", "broken"])
def test_a_dirty_main_manifest_does_not_disarm_the_door_for_a_lane(tmp_path, edit):
    """From a lane worktree the door reads the same committed state: merge --continue stays denied and the
    base ref stays guarded, whatever the main working copy or the lane's own (stale) copy holds."""
    main, lane = _two_trees_committed_local_merge(tmp_path)
    path = main / ".claude" / "oversight" / "manifest.json"
    if edit == "pr":
        _write_manifest(main, PR_MODE)
        _write_manifest(lane, PR_MODE)
    elif edit == "deleted":
        path.unlink()
        (lane / ".claude" / "oversight" / "manifest.json").unlink()
    else:
        path.write_text("{not json")
        (lane / ".claude" / "oversight" / "manifest.json").write_text("[]")
    assert _denied("git merge --continue", lane)
    assert _denied(f"git update-ref refs/heads/{BASE} HEAD", lane)
    assert not _denied("git merge feature", lane)  # still a lane: merge itself is allowed there


def test_the_base_ref_comes_from_the_committed_manifest(tmp_path):
    """F1: HEAD says local_merge with base work/base; the main working copy is edited to local_merge with
    another base. The door keeps guarding work/base and does not start guarding the other branch."""
    main, lane = _two_trees_committed_local_merge(tmp_path)
    _write_manifest(main, {"land_mode": "local_merge", "base_ref": OTHER_BASE})
    assert _denied(f"git update-ref refs/heads/{BASE} HEAD", lane)  # a door in every tree
    assert not _denied(f"git update-ref refs/heads/{OTHER_BASE} HEAD", main)
    assert _denied(f"git update-ref refs/heads/{BASE} HEAD", main)


def test_the_base_ref_of_a_dirty_manifest_without_one_does_not_widen_the_door(tmp_path):
    main, _lane = _two_trees_committed_local_merge(tmp_path)
    _write_manifest(main, {"land_mode": "local_merge"})  # no base_ref in the working copy
    assert not _denied("git update-ref refs/lane/mark HEAD", main)
    assert not _denied(f"git update-ref refs/heads/{OTHER_BASE} HEAD", main)
    assert _denied(f"git update-ref refs/heads/{BASE} HEAD", main)


@pytest.mark.parametrize("command", LANDING_IN_MAIN)
def test_an_uncommitted_local_merge_edit_does_not_arm_the_door(tmp_path, command):
    main = _init_repo(tmp_path / "main", PR_MODE).resolve()
    _write_manifest(main, LOCAL_MERGE)  # dirty: committed HEAD says pr
    assert not _denied(command, main)


def test_an_uncommitted_manifest_in_a_repo_with_none_committed_does_not_arm_the_door(tmp_path):
    main = _init_repo(tmp_path / "main", None).resolve()
    _write_manifest(main, LOCAL_MERGE)
    assert not _denied("git merge feature", main)


def test_a_lane_only_local_merge_manifest_does_not_arm_the_door(tmp_path):
    """A lane's checkout (or an edit in it) saying local_merge while committed HEAD of the main worktree says
    pr: the door stays unarmed, so merge --continue is allowed in that lane."""
    main = _init_repo(tmp_path / "main", PR_MODE).resolve()
    lane = _lane_of(main)
    _write_manifest(lane, LOCAL_MERGE)
    assert not _denied("git merge --continue", lane)
    assert not _denied("git merge --continue", main)


def test_a_committed_flip_to_local_merge_arms_the_door_and_a_committed_flip_back_disarms_it(tmp_path):
    main = _init_repo(tmp_path / "main", PR_MODE).resolve()
    assert not _denied("git merge feature", main)
    _commit_manifest(main, LOCAL_MERGE)
    assert _denied("git merge feature", main)
    _commit_manifest(main, PR_MODE)
    assert not _denied("git merge feature", main)


def test_committed_head_of_the_main_worktree_decides_for_a_lane_on_another_commit(tmp_path):
    """The lane has its own commits and its own manifest copy; the main worktree's HEAD decides."""
    main = _init_repo(tmp_path / "main", PR_MODE).resolve()
    lane = _lane_of(main)
    _commit_manifest(lane, LOCAL_MERGE, "lane flips its own copy")  # on the lane's branch only
    assert not _denied("git merge --continue", lane)
    _commit_manifest(main, LOCAL_MERGE)  # the base branch flips
    assert _denied("git merge --continue", lane)


def test_a_replace_ref_cannot_swap_the_committed_manifest(tmp_path):
    """`git replace` makes `git show HEAD:<path>` return another blob; the door reads with
    --no-replace-objects, so a replacement blob that says pr does not disarm it."""
    main, _lane = _two_trees_committed_local_merge(tmp_path)
    blob = _git(main, "rev-parse", "HEAD:.claude/oversight/manifest.json").stdout.strip()
    pr_file = main / "pr-manifest.json"
    pr_file.write_text(json.dumps({"schema": 1, "lane": PR_MODE}))
    pr_blob = _git(main, "hash-object", "-w", str(pr_file)).stdout.strip()
    pr_file.unlink()
    _git(main, "replace", blob, pr_blob)
    _write_manifest(main, PR_MODE)
    assert _denied("git merge feature", main)


def test_repo_choosing_git_variables_in_the_hook_environment_do_not_redirect_the_committed_read(
    tmp_path, monkeypatch
):
    """An object directory that holds nothing would make `git show` fail, and the read would fall back to the
    (edited) working copy; the committed read clears such variables from its environment."""
    main, _lane = _two_trees_committed_local_merge(tmp_path)
    _write_manifest(main, PR_MODE)
    empty = tmp_path / "no-objects"
    empty.mkdir()
    monkeypatch.setenv("GIT_OBJECT_DIRECTORY", str(empty))
    assert _denied("git merge feature", main)


# ---- the fallback when the committed manifest cannot be read: arm-only --------------------------------------


def test_an_unborn_head_falls_back_to_the_checked_out_manifest(tmp_path):
    repo = tmp_path / "fresh"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", BASE)
    _write_manifest(repo, LOCAL_MERGE)  # nothing committed yet: HEAD does not resolve
    assert _denied("git merge feature", repo.resolve())
    _write_manifest(repo, PR_MODE)
    assert not _denied("git merge feature", repo.resolve())


def test_a_committed_manifest_that_is_not_json_falls_back_to_arm_only(tmp_path):
    main = _init_repo(tmp_path / "main", None).resolve()
    mdir = main / ".claude" / "oversight"
    mdir.mkdir(parents=True)
    (mdir / "manifest.json").write_text("{not json")
    _git(main, "add", ".claude")
    _git(main, "commit", "-q", "-m", "broken manifest", "--", ".claude/oversight/manifest.json")
    assert not _denied("git merge feature", main)  # working copy broken too: pr, as always
    _write_manifest(main, LOCAL_MERGE)
    assert _denied("git merge feature", main)  # the committed copy is unreadable: a local_merge copy arms
    assert _denied(f"git update-ref refs/heads/{BASE} HEAD", main)
    assert not _denied(f"git update-ref refs/heads/{OTHER_BASE} HEAD", main)


def test_the_fallback_never_disarms_a_readable_committed_local_merge(tmp_path):
    main, lane = _two_trees_committed_local_merge(tmp_path)
    _write_manifest(main, PR_MODE)
    _write_manifest(lane, PR_MODE)
    assert _denied("git merge --continue", main)
    assert _denied("git merge --continue", lane)


# ---- the fallback when git cannot read the main worktree's HEAD (TA round 1: B1, B2) -----------------------

LANE_LANDINGS = [f"git update-ref refs/heads/{BASE} HEAD", "git merge --continue"]


def _break_main_head(main):
    """One plain file write, outside the HEAD-WRITES list: the main worktree's HEAD names a branch that does not
    exist, so `git show HEAD:<manifest>` cannot answer. The linked worktrees keep their own HEAD files."""
    (main / ".git" / "HEAD").write_text("ref: refs/heads/nonexistent\n")


def _break_main_config_worktree(main):
    """The other route: a bad line in <common>/config.worktree makes every git call on the common dir fail,
    while a lane's own git (its own worktree config) keeps working."""
    _git(main, "config", "extensions.worktreeConfig", "true")
    (main / ".git" / "config.worktree").write_text("[core\n  this is not a config file\n")


def _install_fake_shim(main, mode="local_merge", base=f"refs/heads/{BASE}"):
    """What `lane_reftx_install.py` bakes at the top of `<common>/hooks/reference-transaction` (fake values)."""
    hooks = main / ".git" / "hooks"
    hooks.mkdir(exist_ok=True)
    (hooks / "reference-transaction").write_text(
        f"#!/bin/sh\n# product-lane-reftx v3\nMODE='{mode}'\nBASE='{base}'\nVERSION='3'\n"
    )


def _unreadable_head_by_unborn(main):
    _break_main_head(main)


def _unreadable_head_by_config(main):
    _break_main_config_worktree(main)


UNREADABLE_ROUTES = [_unreadable_head_by_unborn, _unreadable_head_by_config]


@pytest.mark.parametrize("route", UNREADABLE_ROUTES)
@pytest.mark.parametrize("command", LANE_LANDINGS)
def test_an_installed_shim_keeps_the_door_armed_when_the_committed_read_is_broken(
    tmp_path, route, command
):
    """B1: the committed read made unreadable plus both checked-out copies edited to pr. The shim's baked
    local_merge (read with no git call) still arms the door from the lane."""
    main, lane = _two_trees_committed_local_merge(tmp_path)
    _install_fake_shim(main)
    route(main)
    _write_manifest(main, PR_MODE)
    _write_manifest(lane, PR_MODE)
    assert _denied(command, lane)  # the lane's git still works; in the main tree a broken config stops git itself


def test_an_installed_shim_keeps_the_main_tree_armed_when_its_head_is_unborn(tmp_path):
    main, lane = _two_trees_committed_local_merge(tmp_path)
    _install_fake_shim(main)
    _break_main_head(main)
    _write_manifest(main, PR_MODE)
    _write_manifest(lane, PR_MODE)
    assert _denied("git merge feature", main)


def test_the_shim_signal_is_what_arms_the_door_when_the_committed_read_is_broken(tmp_path):
    """Without the shim the same state finds nothing to arm (documented as BYPASS in the module docstring)."""
    main, lane = _two_trees_committed_local_merge(tmp_path)
    _break_main_head(main)
    _write_manifest(main, PR_MODE)
    _write_manifest(lane, PR_MODE)
    assert not _denied(LANE_LANDINGS[0], lane)
    _install_fake_shim(main)
    assert _denied(LANE_LANDINGS[0], lane)


def test_a_pr_shim_or_a_corrupt_shim_does_not_arm_the_door(tmp_path):
    main, lane = _two_trees_committed_local_merge(tmp_path)
    _break_main_head(main)
    _write_manifest(main, PR_MODE)
    _write_manifest(lane, PR_MODE)
    _install_fake_shim(main, mode="pr")
    assert not _denied(LANE_LANDINGS[0], lane)
    _install_fake_shim(main, mode="surprise")
    assert not _denied(LANE_LANDINGS[0], lane)


@pytest.mark.parametrize("committed", [PR_MODE, None], ids=["committed-pr", "no-manifest-committed"])
def test_a_local_merge_shim_arms_the_door_over_a_readable_committed_pr_or_none(tmp_path, committed):
    """NB1: the reftx backstop enforces its baked mode whatever any manifest says, so a shim baking local_merge
    arms the fast door too, even when git reads a committed manifest that says pr (or finds none)."""
    main = _init_repo(tmp_path / "main", committed).resolve()
    assert not _denied("git merge feature", main)
    _install_fake_shim(main)
    assert _denied("git merge feature", main)
    assert _denied(f"git update-ref refs/heads/{BASE} HEAD", main)
    assert not _denied(f"git update-ref refs/heads/{OTHER_BASE} HEAD", main)  # the shim's BASE is the base
    _install_fake_shim(main, mode="pr")
    assert not _denied("git merge feature", main)


def _redirect_main_head_to_a_pr_branch(main):
    """NB1's route: one interpreter write points the main worktree's HEAD at an EXISTING branch whose committed
    manifest says pr, so the committed read comes back readable-but-pr (not indeterminate). The lane
    that holds the pr branch is made here; the checked-out copies are left alone (local_merge)."""
    lane2 = _lane_of(main, "lane2")
    _commit_manifest(lane2, PR_MODE, "lane2 predates the flip")
    (main / ".git" / "HEAD").write_text("ref: refs/heads/lane2\n")


@pytest.mark.parametrize("command", [*LANE_LANDINGS, "git merge lane1"])
def test_a_main_head_redirected_to_a_pr_branch_cannot_disarm_the_door_when_the_shim_is_installed(
    tmp_path, command
):
    main = _init_repo(tmp_path / "main", LOCAL_MERGE).resolve()
    _install_fake_shim(main)
    lane1 = _lane_of(main, "lane1")
    _redirect_main_head_to_a_pr_branch(main)
    where = main if command.startswith("git merge lane1") else lane1
    assert _denied(command, where)


def test_a_main_head_redirected_to_a_pr_branch_disarms_the_door_without_a_shim_a_documented_bypass(tmp_path):
    """The BYPASS paragraph of the module docstring: no shim, no help. The shim is what closes this route."""
    main = _init_repo(tmp_path / "main", LOCAL_MERGE).resolve()
    lane1 = _lane_of(main, "lane1")
    assert _denied(LANE_LANDINGS[0], lane1)
    _redirect_main_head_to_a_pr_branch(main)
    assert not _denied(LANE_LANDINGS[0], lane1)
    assert not _denied("git merge lane1", main)
    _install_fake_shim(main)
    assert _denied(LANE_LANDINGS[0], lane1)
    assert _denied("git merge lane1", main)


DECOY = "work/decoy"
DECOY_LOCAL_MERGE = {"land_mode": "local_merge", "base_ref": DECOY}


def _redirect_main_head_to_a_local_merge_branch_naming_another_base(main, detached=False):
    """TA round 2, B1: the same one interpreter write, but the target branch's committed manifest says
    local_merge with ANOTHER base, so the committed read is readable, armed, and guards the decoy. `detached`
    writes the commit id instead of a `ref:` line."""
    lane2 = _lane_of(main, "lane2")
    _commit_manifest(lane2, DECOY_LOCAL_MERGE, "lane2 names another base")
    if detached:
        sha = _git(lane2, "rev-parse", "HEAD").stdout.strip()
        (main / ".git" / "HEAD").write_text(sha + "\n")
    else:
        (main / ".git" / "HEAD").write_text("ref: refs/heads/lane2\n")


@pytest.mark.parametrize("detached", [False, True], ids=["ref-line", "detached-sha"])
@pytest.mark.parametrize("command", [*LANE_LANDINGS, "git merge lane1"])
def test_a_main_head_redirected_to_a_local_merge_branch_with_another_base_cannot_move_the_door_off_the_shim_base(
    tmp_path, command, detached
):
    """B1: with the shim installed the door guards the BASE THE SHIM BAKED (what the backstop enforces), not the
    base a redirected HEAD's manifest names. `update-ref` of the real base stays denied from the lane."""
    main = _init_repo(tmp_path / "main", LOCAL_MERGE).resolve()
    _install_fake_shim(main)
    lane1 = _lane_of(main, "lane1")
    assert _denied(LANE_LANDINGS[0], lane1)  # healthy
    _redirect_main_head_to_a_local_merge_branch_naming_another_base(main, detached)
    where = main if command.startswith("git merge lane1") else lane1
    assert _denied(command, where)


@pytest.mark.parametrize("command", [*LANE_LANDINGS, "git merge lane1"])
def test_a_main_head_redirected_to_a_case_variant_branch_with_a_decoy_manifest_cannot_move_the_door_off_the_shim_base(
    tmp_path, command
):
    """TA round 3, R3-B1: typed `pack-refs --all`, `git branch WORK/BASE lane2`, `pack-refs --all` (all allowed
    by the door) put a case-variant branch holding a decoy manifest into packed-refs, where git's lookup is case
    sensitive; one interpreter write then points main `.git/HEAD` at it. A case-folded HEAD compare called that
    the shim's base and trusted the decoy `base_ref`; the compare is exact, so the shim's BASE still leads."""
    import land_door_gate as ldg

    main = _init_repo(tmp_path / "main", LOCAL_MERGE).resolve()
    _install_fake_shim(main)
    lane1 = _lane_of(main, "lane1")
    lane2 = _lane_of(main, "lane2")
    _commit_manifest(lane2, DECOY_LOCAL_MERGE, "lane2 names another base")
    assert _denied(LANE_LANDINGS[0], lane1)  # healthy
    for typed in (["pack-refs", "--all"], ["branch", BASE.upper(), "lane2"], ["pack-refs", "--all"]):
        assert not _denied("git " + " ".join(typed), lane2), typed  # not landing verbs: the door lets them through
        _git(lane2, *typed)
    assert _git(main, "rev-parse", "--verify", f"refs/heads/{BASE}").stdout.strip()  # the real base is untouched
    (main / ".git" / "HEAD").write_text(f"ref: refs/heads/{BASE.upper()}\n")
    assert (ldg._land_info(str(lane1)).local_merge, ldg._land_info(str(lane1)).base_ref) == (True, BASE)
    where = main if command.startswith("git merge lane1") else lane1
    assert _denied(command, where)


def test_the_redirected_head_leaves_the_shim_base_as_the_door_base(tmp_path):
    import land_door_gate as ldg

    main = _init_repo(tmp_path / "main", LOCAL_MERGE).resolve()
    _install_fake_shim(main)
    lane1 = _lane_of(main, "lane1")
    _redirect_main_head_to_a_local_merge_branch_naming_another_base(main)
    info = ldg._land_info(str(lane1))
    assert (info.local_merge, info.base_ref) == (True, BASE)
    assert not _denied(f"git update-ref refs/heads/{DECOY} HEAD", lane1)  # the decoy is not what is guarded


def test_a_main_head_redirected_to_a_local_merge_branch_with_another_base_moves_the_door_without_a_shim(tmp_path):
    """The BYPASS paragraph: without a shim the committed read follows the redirected HEAD (documented), and
    the shim is what pins the base."""
    main = _init_repo(tmp_path / "main", LOCAL_MERGE).resolve()
    lane1 = _lane_of(main, "lane1")
    assert _denied(LANE_LANDINGS[0], lane1)
    _redirect_main_head_to_a_local_merge_branch_naming_another_base(main)
    assert not _denied(LANE_LANDINGS[0], lane1)
    _install_fake_shim(main)
    assert _denied(LANE_LANDINGS[0], lane1)


def test_main_head_is_shim_base_unit(tmp_path):
    import land_door_gate as ldg

    common = tmp_path / "common"
    common.mkdir()
    shim = {"land_mode": "local_merge", "base_ref": BASE}
    head = common / "HEAD"
    assert ldg._main_head_is_shim_base(str(common), {}) is True  # no shim: nothing to compare
    assert ldg._main_head_is_shim_base(str(common), {**shim, "base_ref": ""}) is True  # no usable base baked
    assert ldg._main_head_is_shim_base(str(common), shim) is False  # no HEAD file: not provably the base
    head.write_text(f"ref: refs/heads/{BASE}\n")
    assert ldg._main_head_is_shim_base(str(common), shim) is True
    head.write_text(f"ref: refs/heads/{BASE.upper()}\n")
    assert ldg._main_head_is_shim_base(str(common), shim) is False  # exact: a case variant is ANOTHER branch
    head.write_text(f"ref:refs/heads/{BASE}\n")
    assert ldg._main_head_is_shim_base(str(common), shim) is False  # no space: fails safe, the shim leads
    head.write_text("ref: refs/heads/.invalid\n")
    assert ldg._main_head_is_shim_base(str(common), shim) is False  # reftable placeholder: fails safe
    head.write_text("ref: refs/heads/lane2\n")
    assert ldg._main_head_is_shim_base(str(common), shim) is False
    head.write_text("ref: refs/heads/" + BASE + "-2\n")
    assert ldg._main_head_is_shim_base(str(common), shim) is False  # a prefix is not the branch
    head.write_text("0123456789abcdef0123456789abcdef01234567\n")
    assert ldg._main_head_is_shim_base(str(common), shim) is False  # detached


def test_a_committed_base_change_on_the_branch_the_shim_guards_still_moves_the_door_at_once(tmp_path):
    """The legitimate path is kept: HEAD still names the shim's base branch, so the committed `base_ref` wins
    over the baked one (the doctor reports the gap until `land-guard install`)."""
    main = _init_repo(tmp_path / "main", LOCAL_MERGE).resolve()
    _install_fake_shim(main)
    lane1 = _lane_of(main, "lane1")
    _commit_manifest(main, {"land_mode": "local_merge", "base_ref": OTHER_BASE}, "move the base")
    import land_door_gate as ldg

    assert ldg._land_info(str(lane1)).base_ref == OTHER_BASE
    assert _denied(f"git update-ref refs/heads/{OTHER_BASE} HEAD", lane1)


def test_the_shim_base_is_the_base_the_fallback_guards(tmp_path):
    import land_door_gate as ldg

    main, lane = _two_trees_committed_local_merge(tmp_path)
    _install_fake_shim(main, base="refs/heads/work/shim-base")
    _break_main_head(main)
    _write_manifest(main, {"land_mode": "local_merge", "base_ref": OTHER_BASE})
    _write_manifest(lane, PR_MODE)
    assert ldg._land_info(str(lane)).base_ref == "work/shim-base"
    assert ldg._shim_lane(str(main / ".git")) == {"land_mode": "local_merge", "base_ref": "work/shim-base"}
    assert _denied("git update-ref refs/heads/work/shim-base HEAD", lane)


def test_shim_lane_reads_nothing_it_should_not(tmp_path):
    import land_door_gate as ldg

    assert ldg._shim_lane(str(tmp_path / "missing")) == {}
    main = _init_repo(tmp_path / "main", LOCAL_MERGE).resolve()
    common = str(main / ".git")
    assert ldg._shim_lane(common) == {}  # git init leaves only sample hooks
    _install_fake_shim(main, base="not-a-heads-ref")
    assert ldg._shim_lane(common) == {"land_mode": "local_merge", "base_ref": ""}


def _unborn_main_head(main):
    _break_main_head(main)


def _committed_manifest_is_not_json(main):
    mdir = main / ".claude" / "oversight"
    (mdir / "manifest.json").write_text("{not json")
    _git(main, "commit", "-q", "-m", "broken manifest", "--", ".claude/oversight/manifest.json")


@pytest.mark.parametrize("make_indeterminate", [_unborn_main_head, _committed_manifest_is_not_json])
@pytest.mark.parametrize("lane_copy", ["pr", "missing"])
@pytest.mark.parametrize("command", LANE_LANDINGS)
def test_the_fallback_reads_the_main_root_when_run_from_a_lane(
    tmp_path, make_indeterminate, lane_copy, command
):
    """B2: committed read indeterminate, the main copy says local_merge, the lane's own copy says pr or has none
    (a lagging lane). From the lane the door still arms, because the fallback reads the main root too."""
    main, lane = _two_trees_committed_local_merge(tmp_path)
    make_indeterminate(main)
    _write_manifest(main, LOCAL_MERGE)
    if lane_copy == "pr":
        _write_manifest(lane, PR_MODE)
    else:
        (lane / ".claude" / "oversight" / "manifest.json").unlink()
    assert _denied(command, lane)


def test_land_info_reports_the_committed_base_and_arming(tmp_path):
    import land_door_gate as ldg

    main, lane = _two_trees_committed_local_merge(tmp_path)
    _write_manifest(main, {"land_mode": "local_merge", "base_ref": OTHER_BASE})
    for where, is_lane in ((main, False), (lane, True)):
        info = ldg._land_info(str(where))
        assert (info.local_merge, info.base_ref, info.is_lane) == (True, BASE, is_lane)
    _write_manifest(main, PR_MODE)
    assert ldg._land_info(str(main)).local_merge is True
    assert ldg._land_info(str(tmp_path)) is None  # not a repo


def test_committed_lane_states(tmp_path, monkeypatch):
    import land_door_gate as ldg

    main = _init_repo(tmp_path / "main", LOCAL_MERGE).resolve()
    common = str(main / ".git")
    got = ldg._committed_lane(common)
    assert (got.state, got.lane) == ("lane", LOCAL_MERGE)
    nolane = _init_repo(tmp_path / "nolane", None).resolve()
    assert ldg._committed_lane(str(nolane / ".git")).state == "absent"
    assert ldg._committed_lane(str(tmp_path / "missing" / ".git")).state == "indeterminate"
    fresh = tmp_path / "fresh"
    fresh.mkdir()
    _git(fresh, "init", "-q", "-b", BASE)
    assert ldg._committed_lane(str(fresh / ".git")).state == "indeterminate"

    def hang(*_a, **_k):
        raise subprocess.TimeoutExpired("git", 15)

    monkeypatch.setattr(ldg.subprocess, "run", hang)
    assert ldg._committed_lane(common).state == "indeterminate"

    def gone(*_a, **_k):
        raise FileNotFoundError("git")

    monkeypatch.setattr(ldg.subprocess, "run", gone)
    assert ldg._committed_lane(common).state == "indeterminate"


def test_committed_lane_with_a_misshapen_lane_block_reads_as_pr(tmp_path):
    import land_door_gate as ldg

    for n, body in enumerate(('{"lane": "local_merge"}', '{"lane": []}', "[]", "{}")):
        repo = _init_repo(tmp_path / f"r{n}", None).resolve()
        mdir = repo / ".claude" / "oversight"
        mdir.mkdir(parents=True)
        (mdir / "manifest.json").write_text(body)
        _git(repo, "add", ".claude")
        _git(repo, "commit", "-q", "-m", "m", "--", ".claude/oversight/manifest.json")
        got = ldg._committed_lane(str(repo / ".git"))
        assert (got.state, got.lane) == ("lane", {}), body
        assert not _denied("git merge feature", repo)


def test_common_dir_from_files_finds_main_lane_and_subdirectories(tmp_path):
    import land_door_gate as ldg

    main, lane = _two_trees_committed_local_merge(tmp_path)
    (main / "deep" / "er").mkdir(parents=True)
    (lane / "deep").mkdir()
    want = os.path.realpath(main / ".git")
    assert ldg._common_dir_from_files(str(main)) == want
    assert ldg._common_dir_from_files(str(main / "deep" / "er")) == want
    assert ldg._common_dir_from_files(str(lane)) == want
    assert ldg._common_dir_from_files(str(lane / "deep")) == want
    plain = tmp_path / "plain"
    plain.mkdir()
    assert ldg._common_dir_from_files(str(plain)) == ""


# ---- "show failed but the path IS listed" is indeterminate, not "no manifest committed" (TA NB2) -----------


def _remove_the_manifest_blob(main):
    """The committed tree still lists the manifest, but its loose blob object is gone: `git show` fails while
    `git ls-tree` succeeds with a non-empty listing."""
    sha = _git(main, "rev-parse", "HEAD:.claude/oversight/manifest.json").stdout.strip()
    obj = main / ".git" / "objects" / sha[:2] / sha[2:]
    assert obj.is_file()
    obj.chmod(0o644)
    obj.unlink()


def _commit_the_manifest_path_as_a_gitlink(main):
    """Another way to get the same state: the path is committed as a gitlink (mode 160000), which `git show`
    cannot print while `git ls-tree` lists it."""
    commit = _git(main, "rev-parse", "HEAD").stdout.strip()
    _git(main, "rm", "-q", "--cached", ".claude/oversight/manifest.json")
    _git(main, "update-index", "--add", "--cacheinfo", f"160000,{commit},.claude/oversight/manifest.json")
    _git(main, "commit", "-q", "-m", "manifest path as a gitlink")


UNSHOWABLE_BUT_LISTED = [_remove_the_manifest_blob, _commit_the_manifest_path_as_a_gitlink]


@pytest.mark.parametrize("make", UNSHOWABLE_BUT_LISTED)
def test_a_listed_but_unshowable_committed_manifest_is_indeterminate_not_absent(tmp_path, make):
    import land_door_gate as ldg

    main, _lane = _two_trees_committed_local_merge(tmp_path)
    make(main)
    got = ldg._committed_lane(str(main / ".git"))
    assert (got.state, got.lane) == ("indeterminate", {})


@pytest.mark.parametrize("make", UNSHOWABLE_BUT_LISTED)
@pytest.mark.parametrize("command", [*LANE_LANDINGS, "git merge feature"])
def test_a_listed_but_unshowable_committed_manifest_keeps_the_door_armed_from_a_local_merge_copy(
    tmp_path, make, command
):
    """Read as "absent" (pr) these would all be allowed; read as indeterminate the checked-out local_merge
    copy (main root, seen from the lane too) arms the door."""
    main, lane = _two_trees_committed_local_merge(tmp_path)
    make(main)
    _write_manifest(lane, PR_MODE)  # the lane's copy lags; the main root's copy still says local_merge
    _write_manifest(main, LOCAL_MERGE)
    assert _denied(command, main if command == "git merge feature" else lane)


@pytest.mark.parametrize("make", UNSHOWABLE_BUT_LISTED)
def test_a_listed_but_unshowable_committed_manifest_keeps_the_door_armed_from_the_shim(tmp_path, make):
    """A regression check, not an `absent`-vs-`indeterminate` pin: the shim arms over both states since NB1, so
    this stays green even if the state were misread as absent. Only the state test and the copy-arming test
    above kill that mutant (TA round 2, nit 1)."""
    main, lane = _two_trees_committed_local_merge(tmp_path)
    make(main)
    _install_fake_shim(main)
    _write_manifest(main, PR_MODE)
    _write_manifest(lane, PR_MODE)
    for command in LANE_LANDINGS:
        assert _denied(command, lane)
    assert _denied("git merge feature", main)


# ---- a FIFO planted where the gate reads a file must not hang the hook (TA nit 2) --------------------------


def _run_child(code: str) -> str:
    """Run `code` in a child interpreter with the hooks directory importable; a hang fails the test (the
    child is killed at the timeout) instead of hanging the suite."""
    import sys

    import land_door_gate as ldg

    hooks = os.path.dirname(os.path.abspath(ldg.__file__))
    proc = subprocess.run(
        [sys.executable, "-I", "-c", f"import sys; sys.path.insert(0, {hooks!r})\n{code}"],
        capture_output=True,
        text=True,
        timeout=20,
        stdin=subprocess.DEVNULL,
        env={k: v for k, v in os.environ.items() if k != "PYTHONPATH"},
    )
    assert proc.returncode == 0, proc.stderr
    return proc.stdout.strip()


def test_a_fifo_where_the_shim_is_read_reads_as_no_shim_and_never_blocks(tmp_path):
    main = _init_repo(tmp_path / "main", LOCAL_MERGE).resolve()
    hooks = main / ".git" / "hooks"
    hooks.mkdir(exist_ok=True)
    os.mkfifo(hooks / "reference-transaction")
    out = _run_child(
        f"import land_door_gate as ldg\nprint(ldg._shim_lane({str(main / '.git')!r}) == {{}})"
    )
    assert out == "True"


def test_a_fifo_where_a_manifest_is_read_reads_as_no_manifest_and_never_blocks(tmp_path):
    root = tmp_path / "root"
    (root / ".claude" / "oversight").mkdir(parents=True)
    os.mkfifo(root / ".claude" / "oversight" / "manifest.json")
    out = _run_child(f"import land_door_gate as ldg\nprint(ldg._read_lane({str(root)!r}) == {{}})")
    assert out == "True"


def test_a_fifo_at_the_checked_out_manifest_does_not_stall_the_whole_decision(tmp_path):
    """End to end through `decision`: the committed read is indeterminate (unborn HEAD), the main root's
    manifest is a FIFO, and the landing verb is judged without blocking."""
    repo = tmp_path / "fresh"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", BASE)
    (repo / ".claude" / "oversight").mkdir(parents=True)
    os.mkfifo(repo / ".claude" / "oversight" / "manifest.json")
    out = _run_child(
        "import land_door_gate as ldg\n"
        f"print(ldg.decision('git merge feature', {str(repo.resolve())!r}))"
    )
    assert out == "(False, '')"


# ---- every git call on the landing-verb path has a short timeout (TA nit 3) ---------------------------------


def test_the_git_calls_of_the_landing_verb_path_fit_the_default_hook_timeout(tmp_path, monkeypatch):
    """Per directory: up to 2 probes + `show` + `ls-tree` + `_head_is_base` = 5 calls, and a timeout among them
    reaches `_near_local_merge`, which runs `show` + `ls-tree` once more (TA round 2, nit 2): 7 calls. At 15 s
    each that could pass Claude Code's default 60 s hook timeout; the per-call cap keeps the worst case under it."""
    import land_door_gate as ldg

    main, lane = _two_trees_committed_local_merge(tmp_path)  # probe, show, _head_is_base
    nolane = _init_repo(tmp_path / "nolane", None).resolve()  # probe, show, ls-tree
    seen: list[float | None] = []
    real = ldg.subprocess.run

    def spy(cmd, *a, **k):
        seen.append(k.get("timeout"))
        return real(cmd, *a, **k)

    monkeypatch.setattr(ldg.subprocess, "run", spy)
    ldg._land_info(str(lane))
    ldg._land_info(str(nolane))
    assert len(seen) >= 6 and None not in seen
    assert 7 * max(seen) <= 60


# ---- the gate-fault path follows the same committed source --------------------------------------------------


def _fault_probe(monkeypatch):
    import land_door_gate as ldg

    monkeypatch.setattr(ldg, "_probe", lambda _w: (_ for _ in ()).throw(RuntimeError("x")))
    return ldg


@pytest.mark.parametrize("edit", ["pr", "deleted", "broken"])
def test_the_fault_path_fails_closed_on_committed_local_merge_despite_a_dirty_manifest(
    tmp_path, monkeypatch, edit
):
    ldg = _fault_probe(monkeypatch)
    main, lane = _two_trees_committed_local_merge(tmp_path)
    for tree in (main, lane):  # the lane's own checkout is edited too, so only the committed copy can arm
        path = tree / ".claude" / "oversight" / "manifest.json"
        if edit == "pr":
            _write_manifest(tree, PR_MODE)
        elif edit == "deleted":
            path.unlink()
        else:
            path.write_text("{not json")
    for where in (main, lane):
        block, reason = ldg.decision("git merge feature", str(where))
        assert block is True and reason == "gate-internal-error:RuntimeError"


def test_the_fault_path_allows_when_committed_pr_even_if_a_dirty_manifest_says_local_merge(
    tmp_path, monkeypatch
):
    ldg = _fault_probe(monkeypatch)
    main = _init_repo(tmp_path / "main", PR_MODE).resolve()
    _write_manifest(main, LOCAL_MERGE)
    assert ldg.decision("git merge feature", str(main)) == (False, "")


def test_the_fault_path_falls_back_to_the_nearest_checked_out_manifest_when_nothing_is_committed(
    tmp_path, monkeypatch
):
    ldg = _fault_probe(monkeypatch)
    fresh = tmp_path / "fresh"
    fresh.mkdir()
    _git(fresh, "init", "-q", "-b", BASE)  # unborn HEAD: the committed read is indeterminate
    _write_manifest(fresh, LOCAL_MERGE)
    assert ldg.decision("git merge feature", str(fresh)) == (True, "gate-internal-error:RuntimeError")
    _write_manifest(fresh, PR_MODE)
    assert ldg.decision("git merge feature", str(fresh)) == (False, "")


def test_the_fault_path_uses_the_installed_shim_when_the_committed_read_is_broken(tmp_path, monkeypatch):
    ldg = _fault_probe(monkeypatch)
    main, lane = _two_trees_committed_local_merge(tmp_path)
    _break_main_head(main)
    _write_manifest(main, PR_MODE)
    _write_manifest(lane, PR_MODE)
    assert ldg.decision("git merge feature", str(lane)) == (False, "")  # nothing arms it
    _install_fake_shim(main)
    assert ldg.decision("git merge feature", str(lane)) == (True, "gate-internal-error:RuntimeError")


@pytest.mark.parametrize("lane_copy", ["pr", "missing"])
def test_the_fault_path_reads_the_main_root_copy_too_when_run_from_a_lane(tmp_path, monkeypatch, lane_copy):
    """TA nit 1: committed read indeterminate, the main root's copy says local_merge, the lane's own (nearest)
    copy says pr or has none. `_land_info` arms from either copy, and the fault path must agree."""
    ldg = _fault_probe(monkeypatch)
    main, lane = _two_trees_committed_local_merge(tmp_path)
    _break_main_head(main)
    _write_manifest(main, LOCAL_MERGE)
    if lane_copy == "pr":
        _write_manifest(lane, PR_MODE)
    else:
        (lane / ".claude" / "oversight" / "manifest.json").unlink()
    assert ldg.decision("git merge feature", str(lane)) == (True, "gate-internal-error:RuntimeError")


def test_the_fault_path_arms_on_a_shim_over_a_readable_committed_pr(tmp_path, monkeypatch):
    ldg = _fault_probe(monkeypatch)
    main = _init_repo(tmp_path / "main", PR_MODE).resolve()
    assert ldg.decision("git merge feature", str(main)) == (False, "")
    _install_fake_shim(main)
    assert ldg.decision("git merge feature", str(main)) == (True, "gate-internal-error:RuntimeError")


def test_the_fault_path_needs_no_git_to_find_the_repo(tmp_path, monkeypatch):
    """The common dir comes from the .git entries, so a faulting `git rev-parse` cannot blind the fault path
    (only the committed read itself calls git)."""
    ldg = _fault_probe(monkeypatch)
    main, _lane = _two_trees_committed_local_merge(tmp_path)
    calls = []
    real = ldg.subprocess.run

    def spy(cmd, *a, **k):
        calls.append(cmd)
        return real(cmd, *a, **k)

    monkeypatch.setattr(ldg.subprocess, "run", spy)
    assert ldg.decision("git merge feature", str(main))[0] is True
    assert all("rev-parse" not in c for c in calls)
    assert any("show" in c for c in calls)


def test_the_committed_read_costs_one_git_call_when_a_manifest_is_committed(tmp_path, monkeypatch):
    """Hot path: the extra read is a single `git show` per directory with a candidate verb; `ls-tree` runs
    only when `show` failed (no manifest committed)."""
    import land_door_gate as ldg

    main, _lane = _two_trees_committed_local_merge(tmp_path)
    calls = []
    real = ldg.subprocess.run

    def spy(cmd, *a, **k):
        calls.append(cmd)
        return real(cmd, *a, **k)

    monkeypatch.setattr(ldg.subprocess, "run", spy)
    ldg._land_info(str(main))
    assert sum("show" in c for c in calls) == 1
    assert not any("ls-tree" in c for c in calls)
    calls.clear()
    plain = _init_repo(tmp_path / "plain", None).resolve()
    ldg._land_info(str(plain))
    assert sum("show" in c for c in calls) == 1 and sum("ls-tree" in c for c in calls) == 1


# ===========================================================================
# The gate's own contract: fail closed in a local_merge repo, a lever, no escape hatch.
# ===========================================================================


def test_gate_fails_closed_inside_a_local_merge_repo(repo, monkeypatch):
    import land_door_gate as ldg

    main, _lane = repo

    def boom(_where):
        raise OSError("git unavailable")

    monkeypatch.setattr(ldg, "_probe", boom)
    block, reason = ldg.decision("git merge feature", str(main))
    assert block is True
    assert reason.startswith("gate-internal-error:OSError")
    assert not ptb.resolve_block(_event("git status", main), "git status", str(main))[
        0
    ]  # unrelated command: nothing


def test_gate_failure_in_a_repo_that_is_not_local_merge_allows(tmp_path, monkeypatch):
    import land_door_gate as ldg

    main = _init_repo(tmp_path / "main", {"land_mode": "pr", "base_ref": "origin/main"})

    def boom(_where):
        raise OSError("git unavailable")

    monkeypatch.setattr(ldg, "_probe", boom)
    assert ldg.decision("git merge feature", str(main))[0] is False


def test_a_fault_block_carries_the_guard_fault_message(repo, monkeypatch):
    import land_door_gate as ldg

    main, _lane = repo
    monkeypatch.setattr(ldg, "_probe", lambda _w: (_ for _ in ()).throw(RuntimeError("x")))
    block = _land_block("git merge feature", main)
    assert block is not None
    assert block.reason.startswith("gate-internal-error:RuntimeError")
    assert "guard itself failed" in block.message
    assert block.git_state is False


def test_lever_disables_only_this_gate(repo, monkeypatch):
    main, _lane = repo
    assert _denied("git merge feature", main)  # armed without the lever
    monkeypatch.setenv("CSA_NO_LAND_DOOR", "1")
    assert not _denied("git merge feature", main)
    assert not _denied("git merge --continue", main)


def test_decision_reasons_and_messages(repo):
    import land_door_gate as ldg

    main, _lane = repo
    assert ldg.decision("git merge feature", str(main)) == (True, "land-door-merge")
    assert ldg.decision("git pull", str(main)) == (True, "land-door-pull")
    assert ldg.decision("git revert -m 1 HEAD", str(main)) == (True, "land-door-revert-mainline")
    assert ldg.decision("git read-tree -u HEAD", str(main)) == (True, "land-door-read-tree")
    assert ldg.decision(f"git update-ref refs/heads/{BASE} HEAD", str(main)) == (
        True,
        "land-door-update-ref",
    )
    assert ldg.decision("git commit-tree HEAD^{tree}", str(main)) == (True, "land-door-commit-tree")
    assert ldg.decision("git symbolic-ref HEAD refs/heads/x", str(main)) == (
        True,
        "land-door-symbolic-ref",
    )
    assert ldg.decision("git merge --continue", str(main)) == (True, "land-door-merge-continue")
    assert ldg.decision("git status", str(main))[0] is False
    assert ldg.decision("", str(main))[0] is False
    assert CONTINUE_MSG in ldg.message_for("land-door-merge-continue")
    assert DOOR_MSG in ldg.message_for("land-door-merge")


# ===========================================================================
# End to end through main(): deny when enforcing, no escape hatch, a subagent is denied too.
# ===========================================================================


def _run_main(monkeypatch, command, cwd, extra_env=None, agent=False):
    ev = _event(command, cwd)
    if agent:
        ev["agent_id"] = "agent-1"
    for k, v in (extra_env or {}).items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(ev)))
    buf = io.StringIO()
    monkeypatch.setattr("sys.stdout", buf)
    assert ptb.main() == 0
    return buf.getvalue()


def _decision_of(out):
    try:
        return json.loads(out)["hookSpecificOutput"]["permissionDecision"]
    except Exception:
        return None


def test_main_denies_with_the_door_message_when_enforcing(repo, monkeypatch):
    main, _lane = repo
    out = _run_main(monkeypatch, "git merge feature", main, {"CSA_ENFORCE": "1"})
    assert _decision_of(out) == "deny"
    assert DOOR_MSG in out


def test_main_allows_a_lane_merge_when_enforcing(repo, monkeypatch):
    _main, lane = repo
    assert _run_main(monkeypatch, "git merge feature", lane, {"CSA_ENFORCE": "1"}) == ""


def test_main_denies_merge_continue_in_a_lane_when_enforcing(repo, monkeypatch):
    _main, lane = repo
    out = _run_main(monkeypatch, "git merge --continue", lane, {"CSA_ENFORCE": "1"})
    assert _decision_of(out) == "deny"
    assert CONTINUE_MSG in out


def test_the_git_state_escape_hatch_does_not_open_the_door(repo, monkeypatch):
    main, _lane = repo
    out = _run_main(
        monkeypatch, "git merge feature", main, {"CSA_ENFORCE": "1", ptb._ESCAPE_VAR: "1"}
    )
    assert _decision_of(out) == "deny"


def test_a_subagent_is_denied_not_asked(repo, monkeypatch):
    main, _lane = repo
    out = _run_main(monkeypatch, "git pull", main, {"CSA_ENFORCE": "1"}, agent=True)
    assert _decision_of(out) == "deny"


def test_log_only_mode_does_not_deny(repo, monkeypatch):
    main, _lane = repo
    monkeypatch.delenv("CSA_ENFORCE", raising=False)
    out = _run_main(monkeypatch, "git merge feature", main)
    assert _decision_of(out) != "deny"


# ===========================================================================
# A `git -C` value the shell expands cannot be proven: it must read as the main tree, never open the door.
# ===========================================================================

_EXPANDED_DIRS = [
    '"$PWD"',
    "$PWD",
    "$(pwd)",
    '"`pwd`"',
    '"$MAIN"',
    '"$(git rev-parse --show-toplevel)"',
    "~nouser",
    "'pkg/*'",
    "pkg/?",
]


@pytest.mark.parametrize("dirarg", _EXPANDED_DIRS)
@pytest.mark.parametrize("tail", ["merge feature", "pull", "merge --continue"])
def test_an_expanded_dash_C_directory_is_denied_in_the_main_tree(repo, dirarg, tail):
    main, _lane = repo
    assert _denied(f"git -C {dirarg} {tail}", main)


@pytest.mark.parametrize("dirarg", _EXPANDED_DIRS)
@pytest.mark.parametrize("tail", ["merge feature", "merge --continue"])
def test_an_expanded_dash_C_directory_is_denied_from_a_lane(repo, dirarg, tail):
    """`git -C "$MAIN" merge` from a lane may reach the main tree: read as the main tree, denied."""
    _main, lane = repo
    assert _denied(f"git -C {dirarg} {tail}", lane)


@pytest.mark.parametrize("wrap", ["bash -c '{c}'", "env FOO=1 {c}", 'sh -c "{c}"'])
def test_an_expanded_dash_C_directory_is_denied_through_wrappers(repo, wrap):
    main, lane = repo
    cmd = wrap.format(c="git -C $PWD merge feature")
    assert _denied(cmd, main)
    assert _denied(cmd, lane)


def test_an_expanded_dash_C_directory_on_every_landing_verb(repo):
    main, _lane = repo
    assert _denied('git -C "$PWD" pull', main)
    assert _denied('git -C "$PWD" revert -m 1 HEAD', main)
    assert _denied('git -C "$PWD" commit-tree HEAD^{tree}', main)
    assert _denied('git -C "$PWD" read-tree -u HEAD', main)


def test_a_literal_dash_C_directory_is_still_proven(repo):
    """The fix must not turn every -C into unknown: a literal lane path from the main tree stays allowed,
    and a plain `~` that expands is still resolved (it is not a `~user`)."""
    main, lane = repo
    assert not _denied(f"git -C {lane} merge feature", main)
    assert not _denied("git -C pkg status", main)


def test_a_dash_C_to_a_directory_that_does_not_exist_falls_back_to_the_cwd_repo(repo):
    """Second fail-closed step: a mis-resolved, nonexistent directory is not proof of 'no repo'."""
    main, lane = repo
    gone = main / "no-such-dir"
    assert _denied(f"git -C {gone} merge feature", main)
    assert _denied(f"git -C {gone} merge --continue", lane)
    assert _denied(f"git -C {gone} merge feature", lane)  # unknown directory reads as the main tree


def test_a_nonexistent_dash_C_directory_outside_any_local_merge_repo_is_allowed(tmp_path):
    plain = tmp_path / "plain"
    plain.mkdir()
    assert not _denied(f"git -C {plain}/nope merge feature", plain)


def test_an_expanded_dash_C_directory_in_a_pr_mode_repo_is_unchanged(tmp_path):
    pr = _init_repo(tmp_path / "pr", {"land_mode": "pr"})
    assert not _denied('git -C "$PWD" merge feature', pr)
    assert not _denied('git -C "$PWD" merge --continue', pr)


def test_an_unquoted_backtick_dash_C_directory_is_denied(repo):
    main, lane = repo
    assert _denied("git -C `pwd` merge feature", main)
    assert _denied("git -C `echo x` merge --continue", lane)


def test_a_landing_verb_inside_a_command_substitution_is_still_seen(repo):
    main, lane = repo
    assert _denied("echo $(git merge feature)", main)
    assert _denied("x=`git merge --continue`", lane)
    assert not _denied("echo $(git -C . status)", main)


def test_a_substitution_in_single_quotes_is_text_not_a_directory(repo):
    main, _lane = repo
    assert not _denied("echo 'git -C $(pwd) status'", main)


# ===========================================================================
# Round 3: an apostrophe earlier in the command must not hide an expanded `git -C` value (the quote state
# of the mask must follow double quotes and heredoc bodies), and the base ref compares case-insensitively.
# ===========================================================================

_APOSTROPHE_MAIN = [
    'echo "\'" ; git -C $(pwd) merge x',
    'echo "it\'s" && git -C `pwd` pull',
    "cat <<'EOF' > m.txt\nit's\nEOF\ngit -C $(pwd) merge x",
    "cat <<-'EOF' > m.txt\n\tit's\n\tEOF\ngit -C $(pwd) merge x",
    "echo 'it' \"s\" && git -C $(pwd) merge x",
    'echo "a\\"b\'" ; git -C $(pwd) merge x',
    'git -C $(echo ")") merge x',
    'echo "it\'s $(date)" && git -C `pwd` revert -m 1 HEAD',
]


@pytest.mark.parametrize("command", _APOSTROPHE_MAIN)
def test_an_apostrophe_before_an_expanded_dash_C_does_not_hide_the_verb(repo, command):
    main, lane = repo
    assert _denied(command, main)
    assert _denied(command, lane)  # an expansion reads as the main tree, so the lane is no shelter


@pytest.mark.parametrize("command", _APOSTROPHE_MAIN)
def test_the_apostrophe_forms_are_allowed_in_a_pr_mode_repo(tmp_path, command):
    pr = _init_repo(tmp_path / "pr", {"land_mode": "pr"})
    assert not _denied(command, pr)


def test_the_apostrophe_forms_allow_a_literal_lane_directory(repo):
    """Recovery: the same shapes with a literal lane path are proven and stay allowed from the main tree."""
    main, lane = repo
    assert not _denied(f'echo "it\'s" && git -C {lane} merge x', main)
    assert not _denied(f"cat <<'EOF' > m.txt\nit's\nEOF\ngit -C {lane} merge x", main)
    assert not _denied('echo "it\'s" && git -C pkg status', main)


def test_a_lane_merge_continue_after_an_apostrophe_is_denied(repo):
    _main, lane = repo
    assert _denied('echo "it\'s" && git -C `pwd` merge --continue', lane)
    assert _denied("cat <<'EOF' > m.txt\nit's\nEOF\ngit -C $(pwd) merge --continue", lane)


def _gate_denies(command, cwd):
    """The land gate's own verdict (gate 1 may refuse a live-heredoc apostrophe first in the chain)."""
    import land_door_gate as gate

    return gate.decision(command, str(cwd))[0]


def test_an_apostrophe_in_a_live_heredoc_body_does_not_hide_the_verb(repo):
    main, lane = repo
    for cmd in (
        "cat <<EOF > m.txt\nit's\nEOF\ngit -C $(pwd) merge x",
        "cat <<EOF > m.txt\nit's $(date)\nEOF\ngit -C `pwd` pull",
    ):
        assert _gate_denies(cmd, main)
        assert (
            ptb.resolve_block(_event(cmd, main), cmd, str(main))[0] is not None
        )  # the chain denies it
    assert _gate_denies("cat <<EOF > m.txt\nit's\nEOF\ngit -C $(pwd) merge --continue", lane)
    assert not _gate_denies("cat <<EOF > m.txt\nit's\nEOF\ngit -C pkg status", main)


def test_a_live_heredoc_body_substitution_is_still_seen(repo):
    """An unquoted-delimiter body runs its $(...); a quoted-delimiter body is inert text."""
    main, _lane = repo
    assert _gate_denies("cat <<EOF\nit's $(git merge x)\nEOF", main)
    assert not _denied("cat <<'EOF'\nit's $(git merge x)\nEOF", main)
    assert not _denied("cat <<'EOF' > n.txt\ngit merge x\nEOF", main)


def test_a_double_quoted_substitution_still_runs(repo):
    main, _lane = repo
    assert _denied('echo "$(git merge x)"', main)
    assert not _denied("echo '$(git merge x)'", main)


def test_a_dash_C_with_no_subcommand_left_is_denied_when_a_landing_verb_is_named(repo):
    """Backstop: if the splitter ever loses the verb, a git with globals but no subcommand fails closed."""
    main, _lane = repo
    import land_door_gate as gate

    segs = gate._segments("git -C ; merge x", str(main))
    assert any(s.unknown for s in segs)
    assert _denied("git -C ; merge x", main)


# The read-only probe a session ran in the main tree of a local_merge repo (GH #nnnn lane 5681) that was denied as
# `land-door-merge`: a `$(...)` substitution leaves a stray tail segment, and the fail-closed stray-verb backstop read
# the `merge` in `merge-base` (the regex's `\b` fires at the hyphen) as a landing verb named by the command text.
LANE_PROBE_COMMAND = (
    "bash -c 'WT=$(git worktree list --porcelain | awk \"/^worktree .*issue-5681/{print \\$2; exit}\"); "
    'echo "wt=$WT"; B=$(git -C "$WT" rev-parse --abbrev-ref HEAD); echo "branch=$B"; '
    'ls "$(git -C "$WT" rev-parse --git-dir)" | grep -E "MERGE_HEAD|CHERRY|REBASE" ; '
    'git -C "$WT" status --porcelain | head -5; '
    'echo "porcelain lines: $(git -C "$WT" status --porcelain | wc -l)"; git log --oneline -1 edd576557; '
    'git merge-base --is-ancestor edd576557 work/2026-07-13 && echo "edd anc of base" || echo "edd NOT anc of base"; '
    'git -C "$WT" log --oneline -3; git log --oneline -1 --grep="5681 S9" work/2026-07-13\''
)


@pytest.mark.parametrize(
    "command",
    [
        LANE_PROBE_COMMAND,
        "B=$(git rev-parse HEAD); git merge-base a b",  # minimal reduction: a substitution tail + merge-base
        "bash -c 'B=$(x); git merge-base --is-ancestor a b && echo y || echo n'",
        "echo $(pwd); git merge-base --is-ancestor HEAD lane-a",
    ],
)
def test_merge_base_next_to_a_substitution_is_read_only_and_not_a_landing(repo, command):
    main, _lane = repo
    assert not _denied(command, main), command


@pytest.mark.parametrize(
    "command",
    [
        "B=$(git rev-parse HEAD); git merge-base a b; git merge feature",
        "B=$(x); git merge-base a b && git merge feature",
        "bash -c 'B=$(x); git merge-base a b; git merge feature'",
        "B=$(x); git merge-base a b; git pull",
    ],
)
def test_a_real_landing_verb_beside_merge_base_is_still_denied(repo, command):
    main, _lane = repo
    assert _denied(command, main), command


def test_a_stray_substitution_tail_segment_is_denied(repo):
    import land_door_gate as gate

    segs = gate._stray_verb(["pwd)", "merge", "x"], "git -C $(pwd) merge x")
    assert segs == ["git", "merge", "x"]
    assert gate._stray_verb([")", "pull"], "x ) pull") == ["git", "pull"]
    assert gate._stray_verb(["echo", "hi"], "echo hi") is None
    assert gate._stray_verb(["echo", "hi"], "echo merge") is None


@pytest.mark.parametrize(
    "ref",
    [
        "refs/heads/WORK/BASE",
        "refs/heads/Work/Base",
        "refs/Heads/work/base",
        "REFS/HEADS/WORK/BASE",
        "WORK/BASE",
    ],
)
def test_update_ref_on_the_base_branch_is_denied_whatever_the_case(repo, ref):
    """darwin/APFS maps refs/heads/WORK/BASE to the loose-ref file of refs/heads/work/base."""
    main, _lane = repo
    assert _denied(f"git update-ref {ref} HEAD", main)


def test_update_ref_on_another_branch_is_allowed_whatever_the_case(repo):
    main, _lane = repo
    assert not _denied("git update-ref refs/heads/other HEAD", main)
    assert not _denied("git update-ref refs/heads/OTHER HEAD", main)
    assert not _denied("git update-ref refs/heads/work/base2 HEAD", main)
    assert not _denied("git update-ref refs/tags/WORK/BASE HEAD", main)


def test_the_case_fold_does_not_touch_a_pr_mode_repo(tmp_path):
    pr = _init_repo(tmp_path / "pr", {"land_mode": "pr", "base_ref": BASE})
    assert not _denied("git update-ref refs/heads/WORK/BASE HEAD", pr)


# ===========================================================================
# Rework round 1 (B-4.3-1): a subcommand the shell builds, or an inline alias, is a landing in the main tree.
# The parse sees only the literal argv[1]; `git $'merge'`, `git $X` and `git -c alias.lm=merge lm` must not
# slip past it. A literal lane path and a pr-mode repo stay allowed.
# ===========================================================================

_BUILT_BY_THE_SHELL = [
    "X=merge; git $X feature",
    "git ${X:-merge} feature",
    'git "$(echo merge)" feature',
    "git `echo merge` feature",
    "git mer* feature",
    "git $OPTS feature",
    "bash -c 'X=merge; git $X feature'",
    # An ANSI-C string the reader CANNOT decode (`\c` control and `\M-` meta escapes) reads as an expansion, so it is
    # unreadable and the lane is no shelter.
    "git $'\\cMerge' feature",
    "git $'\\M-m' feature",
    "env FOO=1 git $'\\cMerge' feature",
]

# An ANSI-C string the reader CAN decode exactly (`$'merge'`, `$'\155erge'` octal, `$'\u006derge'`) is the literal word it
# spells, so it reads as a plain `git merge`: denied in the main tree, allowed in a lane, like the typed verb.
_DECODED_ANSI_C = [
    "git $'merge' feature",
    "git $'\\155erge' feature",
    "git $'\\u006derge' feature",
    "env FOO=1 git $'merge' feature",
]

# Aliases the parse can read: classified by the alias value's first word, so a lane may still use them.
_READABLE_ALIASES = [
    "git -c alias.lm=merge lm feature",
    "git -calias.lm=merge lm feature",
    "git -c ALIAS.LM=merge LM feature",
    "git -c alias.lm='merge --no-ff' lm feature",
    "git -c alias.lm=cherry-pick lm feature",
    "git -c alias.lm=pull lm",
    "git -c alias.lm='update-ref HEAD' lm lane-a",
    "git -c alias.a=b -c alias.b=merge a feature",
    "git -c alias.lm=merge -c core.editor=true lm feature",
    "bash -c 'git -c alias.lm=merge lm feature'",
]

# Aliases it cannot read (a shell alias, an expanded key or value, a loop, an environment definition).
_INLINE_ALIASES = [
    "git -c alias.lm='!git merge' lm feature",
    "git -c alias.lm='!sh -c \"git merge\"' lm feature",
    "git -c alias.a=b -c alias.b=a a feature",
    "git -c alias.lm=$V lm feature",
    "git --config-env=alias.lm=ALIASV lm feature",
    "git --config-env alias.lm=ALIASV lm feature",
    'git -c "alias.l$S=merge" lm feature',
    "GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=alias.lm GIT_CONFIG_VALUE_0=merge git lm feature",
]


@pytest.mark.parametrize("command", _BUILT_BY_THE_SHELL + _INLINE_ALIASES)
def test_a_subcommand_the_shell_builds_or_an_inline_alias_is_denied_in_the_main_tree(repo, command):
    main, lane = repo
    block = _land_block(command, main)
    assert block is not None, f"expected the land door to deny: {command}"
    assert DOOR_MSG in block.message
    assert _denied(
        command, lane
    )  # an unreadable subcommand reads as the main tree: the lane is no shelter


@pytest.mark.parametrize("command", _DECODED_ANSI_C)
def test_a_decodable_ansi_c_subcommand_reads_as_the_literal_verb(repo, command):
    """Denied in the main tree, allowed in a lane (a lane merges freely): the decoded word is the literal verb."""
    main, lane = repo
    block = _land_block(command, main)
    assert block is not None, f"expected the land door to deny: {command}"
    assert DOOR_MSG in block.message
    assert not _denied(command, lane)


@pytest.mark.parametrize("command", _READABLE_ALIASES)
def test_a_readable_inline_alias_is_classified_like_its_verb(repo, command):
    """Denied in the main tree, allowed in a lane (a lane merges freely), like the verb it stands for."""
    main, lane = repo
    block = _land_block(command, main)
    assert block is not None, f"expected the land door to deny: {command}"
    assert DOOR_MSG in block.message
    assert not _denied(command, lane)


@pytest.mark.parametrize(
    "command",
    ["git -c alias.lm='merge --continue' lm", "git -c alias.cp=cherry-pick cp --continue"],
)
def test_a_readable_inline_alias_of_a_continue_form_is_denied_everywhere(repo, command):
    main, lane = repo
    assert _denied(command, main)
    assert _denied(command, lane)


@pytest.mark.parametrize("command", _BUILT_BY_THE_SHELL + _DECODED_ANSI_C + _READABLE_ALIASES + _INLINE_ALIASES)
def test_a_built_subcommand_or_inline_alias_is_allowed_in_a_pr_mode_repo(tmp_path, command):
    pr = _init_repo(tmp_path / "pr", {"land_mode": "pr", "base_ref": BASE})
    assert not _denied(command, pr)


def test_a_built_subcommand_or_inline_alias_leaves_the_literal_lane_door_open(repo):
    """Recovery: the literal spelling of the same landing, aimed at a lane by path, stays allowed."""
    main, lane = repo
    assert not _denied(f"git -C {lane} merge feature", main)
    assert not _denied(f"git -C {lane} -c core.editor=true merge feature", main)
    assert not _denied("git merge feature", lane)
    assert not _denied("git -c core.editor=true merge feature", lane)


@pytest.mark.parametrize(
    "command",
    [
        "git -c alias.st=status st",  # an alias of a read-only verb
        "git -c alias.lm=merge status",  # an alias defined and not used
        "git -c alias.lm=merge -c alias.st='log -1' st",
        "git -c user.name=x status",
        "git -c core.pager=cat log -1",
        "git -c alias.merge=status merge --abort",  # a builtin wins over an alias; --abort is the undo form
        "git -c alias.x=revert x HEAD",  # an alias of revert without a mainline
        "GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=core.pager GIT_CONFIG_VALUE_0=cat git log -1",
    ],
)
def test_an_alias_of_a_harmless_verb_and_an_unused_alias_are_allowed_in_the_main_tree(
    repo, command
):
    main, _lane = repo
    assert not _denied(command, main)


def test_a_builtin_wins_over_an_inline_alias_of_the_same_name(repo):
    """git ignores `alias.merge=status`: the real merge runs, so the gate must classify it as a merge."""
    main, _lane = repo
    assert _denied("git -c alias.merge=status merge feature", main)


def test_an_inline_alias_is_classified_by_its_first_word(repo):
    import land_door_gate as gate

    seg = gate._segments("git -c alias.lm=merge lm feature", str(repo[0]))[0]
    assert seg.argv == ["git", "merge", "feature"]
    assert not seg.unknown
    seg = gate._segments("git -c alias.lm='!echo hi' lm", str(repo[0]))[0]
    assert seg.argv[:2] == ["git", "merge"] and seg.unknown  # a shell alias is a main-tree hit


# ===========================================================================
# Rework round 1 (B-4.3-2): GIT_DIR / GIT_WORK_TREE named ANYWHERE in the command makes the directory
# unprovable, whatever the spelling (`read`, `export`, `printf -v`, a nested shell), also with `-C` at a lane
# or at a directory that is no repo (git then uses GIT_DIR, and `-C` is a decoy).
# ===========================================================================


def _git_dir_spellings(main, target):
    """Commands that set GIT_DIR to the main tree's git dir without a `GIT_DIR=` prefix, then run `target`."""
    gd = f"{main}/.git"
    return [
        f"read GIT_DIR <<< {gd}; export GIT_DIR; {target}",
        f"printf -v GIT_DIR '%s' {gd}; export GIT_DIR; {target}",
        f"declare -x GIT_DIR={gd}; {target}",
        f"export GIT_DIR && {target}",
        f"read GIT_WORK_TREE <<< {main}; export GIT_WORK_TREE; {target}",
        f"bash -c 'read GIT_DIR <<< {gd}; export GIT_DIR; {target}'",
        f"echo GIT_DIR; {target}",
    ]


def test_a_git_dir_spelled_without_an_equals_sign_is_unprovable_and_denied_from_a_lane(
    repo, tmp_path
):
    main, lane = repo
    for command in _git_dir_spellings(main, f"git -C {lane} merge lane-a"):
        assert _denied(command, lane), command
        assert _denied(command, main), command


def test_a_git_dir_spelling_with_dash_C_at_a_directory_that_is_no_repo_is_denied(repo, tmp_path):
    """Real repro: `-C <empty dir>` found no repo, the segment was skipped, git then merged via GIT_DIR."""
    main, lane = repo
    empty = tmp_path / "empty"
    empty.mkdir()
    for command in _git_dir_spellings(main, f"git -C {empty} merge lane-a"):
        assert _denied(command, lane), command
        assert _denied(command, main), command


def test_a_git_dir_spelling_with_dash_C_at_another_repo_is_denied(repo, tmp_path):
    """The decoy `-C` directory may itself be a repo (a pr-mode one, which has no door): git still uses GIT_DIR."""
    main, lane = repo
    other = _init_repo(tmp_path / "other", {"land_mode": "pr", "base_ref": BASE})
    for command in _git_dir_spellings(main, f"git -C {other} merge lane-a"):
        assert _denied(command, lane), command
        assert _denied(command, main), command


def test_a_git_dir_spelling_with_dash_C_at_another_repo_is_allowed_when_cwd_is_a_pr_mode_repo(
    tmp_path,
):
    pr = _init_repo(tmp_path / "pr", {"land_mode": "pr", "base_ref": BASE})
    other = _init_repo(tmp_path / "other", {"land_mode": "pr", "base_ref": BASE})
    for command in _git_dir_spellings(pr, f"git -C {other} merge lane-a"):
        assert not _denied(command, pr), command


def test_a_git_dir_spelling_with_a_nonexistent_dash_C_directory_is_denied(repo):
    main, lane = repo
    for command in _git_dir_spellings(main, f"git -C {main}/no-such-dir merge lane-a"):
        assert _denied(command, lane), command


def test_a_git_dir_spelling_is_denied_for_every_landing_verb(repo):
    main, lane = repo
    gd = f"{main}/.git"
    for target in (
        "git pull",
        "git revert -m 1 HEAD",
        "git commit-tree HEAD^{tree}",
        "git merge --continue",
        "git cherry-pick lane-a",
    ):
        assert _denied(f"read GIT_DIR <<< {gd}; export GIT_DIR; {target}", lane), target


def test_a_git_dir_spelling_is_allowed_in_a_pr_mode_repo(tmp_path):
    pr = _init_repo(tmp_path / "pr", {"land_mode": "pr", "base_ref": BASE})
    empty = tmp_path / "empty"
    empty.mkdir()
    for target in (
        f"git -C {pr} merge lane-a",
        f"git -C {empty} merge lane-a",
        "git merge lane-a",
        "git merge --continue",
    ):
        for command in _git_dir_spellings(pr, target):
            assert not _denied(command, pr), command


def test_a_git_dir_spelling_next_to_a_command_that_lands_nothing_is_allowed(repo):
    main, lane = repo
    assert not _denied(f"read GIT_DIR <<< {main}/.git; export GIT_DIR; git status", lane)
    assert not _denied("echo GIT_DIR; git log -1", main)
    assert not _denied(f"git -C {lane} merge lane-a", main)  # the literal lane door stays open
    assert not _denied("git merge lane-a", lane)


def test_a_non_repo_directory_without_an_unprovable_marker_is_still_allowed(repo, tmp_path):
    """The fall-back to the cwd repo is for an unprovable directory only: a provable plain directory is no repo."""
    main, _lane = repo
    plain = tmp_path / "plain"
    plain.mkdir()
    assert not _denied(f"git -C {plain} merge x", main)
    assert not _denied(f"cd {plain} && git merge x", main)


# ===========================================================================
# Rework round 1, decided 3(a): the lane symbolic-ref door. A lane whose HEAD resolves to the base branch is
# the main tree, and `symbolic-ref HEAD refs/heads/<base>` is denied in every tree of a local_merge repo.
# ===========================================================================

_SYMREF_TO_BASE = [
    f"git symbolic-ref HEAD refs/heads/{BASE}",
    f"git symbolic-ref -m why HEAD refs/heads/{BASE}",
    "git symbolic-ref HEAD refs/heads/WORK/BASE",
    f"git symbolic-ref -- HEAD refs/heads/{BASE}",
    "git symbolic-ref HEAD $BASE_REF",
    'git symbolic-ref HEAD "$(cat base)"',
]


@pytest.mark.parametrize("command", _SYMREF_TO_BASE)
def test_symbolic_ref_to_the_base_branch_is_denied_in_a_lane(repo, command):
    main, lane = repo
    assert _denied(command, lane)
    assert _denied(command, lane / "pkg")
    assert _denied(command, main)
    assert _denied(f"git -C {lane} {command[len('git ') :]}", main)


@pytest.mark.parametrize("command", _SYMREF_TO_BASE)
def test_symbolic_ref_to_the_base_branch_is_allowed_in_a_pr_mode_repo(tmp_path, command):
    pr = _init_repo(tmp_path / "pr", {"land_mode": "pr", "base_ref": BASE})
    lane = tmp_path / "pr-lane"
    _git(pr, "worktree", "add", "-q", "-b", "lane-p", str(lane))
    assert not _denied(command, pr)
    assert not _denied(command, lane)


def test_symbolic_ref_to_another_branch_stays_allowed_in_a_lane(repo):
    """The lane allow: a lane may still point its HEAD at its own branches."""
    main, lane = repo
    assert not _denied("git symbolic-ref HEAD refs/heads/lane-a", lane)
    assert not _denied("git symbolic-ref HEAD refs/heads/work/base2", lane)
    assert not _denied("git symbolic-ref --short HEAD", lane)
    assert not _denied("git symbolic-ref HEAD refs/heads/other", lane)
    assert _denied(
        "git symbolic-ref HEAD refs/heads/lane-a", main
    )  # the main tree rule is unchanged


def test_symbolic_ref_with_no_named_base_is_only_a_main_tree_door(tmp_path):
    main = _init_repo(tmp_path / "m", {"land_mode": "local_merge"})
    lane = tmp_path / "l"
    _git(main, "worktree", "add", "-q", "-b", "lane-n", str(lane))
    assert not _denied("git symbolic-ref HEAD refs/heads/lane-n", lane)
    assert not _denied(f"git symbolic-ref HEAD refs/heads/{BASE}", lane)
    assert _denied(f"git symbolic-ref HEAD refs/heads/{BASE}", main)


def test_a_lane_whose_head_was_pointed_at_the_base_branch_is_the_main_tree(repo):
    """The reported repro: after the symbolic-ref, `git merge` in the lane landed on the base branch."""
    main, lane = repo
    assert not _denied("git merge --ff-only lane-a", lane)
    _git(lane, "symbolic-ref", "HEAD", f"refs/heads/{BASE}")
    assert _git(lane, "symbolic-ref", "HEAD").stdout.strip() == f"refs/heads/{BASE}"
    for command in (
        "git merge --ff-only lane-a",
        "git pull",
        "git commit-tree HEAD^{tree}",
        "git cherry-pick lane-a",
    ):
        assert _denied(command, lane), command
        assert _denied(command, lane / "pkg"), command
        assert _denied(f"git -C {lane} {command[len('git ') :]}", main), command
    assert not _denied("git status", lane)
    _git(lane, "symbolic-ref", "HEAD", "refs/heads/lane-a")
    assert not _denied("git merge --ff-only lane-a", lane)


def test_a_lane_on_the_base_branch_is_unchanged_in_a_pr_mode_repo(tmp_path):
    pr = _init_repo(tmp_path / "pr", {"land_mode": "pr", "base_ref": BASE})
    lane = tmp_path / "pr-lane"
    _git(pr, "worktree", "add", "-q", "-b", "lane-p", str(lane))
    _git(lane, "symbolic-ref", "HEAD", f"refs/heads/{BASE}")
    assert not _denied("git merge --ff-only lane-p", lane)


def test_a_detached_lane_is_still_a_lane(repo):
    main, lane = repo
    _git(lane, "checkout", "-q", "--detach")
    assert not _denied("git merge --ff-only lane-a", lane)


# ===========================================================================
# Rework round 1, decided 3(b): cherry-pick and am put commits on the branch like merge does.
# ===========================================================================

_PICK_AND_AM = [
    "git cherry-pick lane-a",
    "git cherry-pick -x lane-a",
    "git cherry-pick --no-commit lane-a",
    "git cherry-pick lane-a..lane-b",
    "git cherry-pick",
    "git am x.patch",
    "git am --3way x.patch",
    "git am",
    "git am < x.patch",
    "git -c user.name=x am x.patch",
    "git -c core.editor=true cherry-pick lane-a",
    "git-cherry-pick lane-a",
    "git-am x.patch",
    "bash -c 'git cherry-pick lane-a'",
    "env FOO=1 git am x.patch",
    "git status && git cherry-pick lane-a",
    "git -c alias.cp=cherry-pick cp lane-a",
]


@pytest.mark.parametrize("command", _PICK_AND_AM)
def test_cherry_pick_and_am_are_denied_in_the_main_tree(repo, command):
    main, _lane = repo
    block = _land_block(command, main)
    assert block is not None, f"expected the land door to deny: {command}"
    assert DOOR_MSG in block.message


@pytest.mark.parametrize("command", [c for c in _PICK_AND_AM if "alias." not in c])
def test_cherry_pick_and_am_are_allowed_in_a_lane(repo, command):
    _main, lane = repo
    assert not _denied(command, lane)


@pytest.mark.parametrize("tail", ["cherry-pick lane-a", "am x.patch"])
def test_cherry_pick_and_am_are_allowed_in_a_lane_named_by_a_literal_dash_C(repo, tail):
    main, lane = repo
    assert not _denied(f"git -C {lane} {tail}", main)
    assert _denied(f"git -C {main} {tail}", lane)


@pytest.mark.parametrize("command", _PICK_AND_AM)
def test_cherry_pick_and_am_are_allowed_in_a_pr_mode_repo(tmp_path, command):
    pr = _init_repo(tmp_path / "pr", {"land_mode": "pr", "base_ref": BASE})
    assert not _denied(command, pr)


@pytest.mark.parametrize(
    "command",
    [
        "git cherry-pick --abort",
        "git cherry-pick --quit",
        "git cherry-pick --skip",
        "git am --abort",
        "git am --quit",
        "git am --skip",
        "git merge --abort",
    ],
)
def test_the_undo_and_skip_forms_are_allowed_in_the_main_tree(repo, command):
    main, lane = repo
    assert not _denied(command, main)
    assert not _denied(command, lane)


@pytest.mark.parametrize(
    "command",
    [
        "git cherry-pick --continue",
        "git cherry-pick --cont",
        "git cherry-pick --co",
        "git cherry-pick --continue --no-edit",
        "git am --continue",
        "git am --cont",
        "git am --resolved",
        "git am -r",
        "git am -3r",
        "git -c core.editor=true am --continue",
    ],
)
def test_cherry_pick_and_am_continue_are_denied_everywhere(repo, command):
    """As for merge --continue: it commits without the pre-commit review, in the main tree and in a lane."""
    main, lane = repo
    assert _denied(command, main)
    block = _land_block(command, lane)
    assert block is not None, f"expected the land door to deny in a lane: {command}"
    assert block.reason.endswith("-continue")


@pytest.mark.parametrize(
    "command", ["git cherry-pick --continue", "git am --continue", "git am -r"]
)
def test_cherry_pick_and_am_continue_are_allowed_in_a_pr_mode_repo(tmp_path, command):
    pr = _init_repo(tmp_path / "pr", {"land_mode": "pr", "base_ref": BASE})
    assert not _denied(command, pr)


def test_cherry_pick_and_am_reasons_and_messages(repo):
    import land_door_gate as gate

    main, lane = repo
    assert gate.decision("git cherry-pick lane-a", str(main)) == (True, gate.REASON_CHERRY_PICK)
    assert gate.decision("git am x.patch", str(main)) == (True, gate.REASON_AM)
    assert gate.decision("git cherry-pick --continue", str(lane)) == (
        True,
        gate.REASON_CHERRY_PICK_CONTINUE,
    )
    assert gate.decision("git am --continue", str(lane)) == (True, gate.REASON_AM_CONTINUE)
    assert "git cherry-pick" in gate.message_for(gate.REASON_CHERRY_PICK)
    assert "git am" in gate.message_for(gate.REASON_AM)
    assert CONTINUE_MSG in gate.message_for(gate.REASON_CHERRY_PICK_CONTINUE)
    assert "git am --abort" in gate.message_for(gate.REASON_AM_CONTINUE)


def test_the_word_am_alone_is_not_a_landing(repo):
    main, _lane = repo
    assert not _denied("echo I am here", main)
    assert not _denied("git log --grep am -1", main)
    assert not _denied("git log --author=am", main)
    assert not _denied("git cherry lane-a", main)


# ===========================================================================
# Rework round 2 (B-4.3-a..d).
# ===========================================================================

# --- a. A redirection before the program word must not hide the git command. -----------------------------------

_REDIRECT_SPELLINGS = ["2>/dev/null ", ">out ", "</dev/null ", "&>/dev/null ", "2>&1 ", "2> /dev/null ", "> out "]


@pytest.mark.parametrize("prefix", _REDIRECT_SPELLINGS)
@pytest.mark.parametrize(
    "verb",
    [
        "git merge --ff-only lane-a",
        "git pull",
        "git revert -m 1 HEAD",
        "git cherry-pick lane-a",
        f"git update-ref refs/heads/{BASE} lane-a",
        "git commit-tree HEAD^{tree}",
    ],
)
def test_a_leading_redirection_does_not_hide_a_landing_verb_in_the_main_tree(repo, prefix, verb):
    main, _lane = repo
    assert _denied(verb, main), f"the plain form must be denied: {verb}"
    block = _land_block(prefix + verb, main)
    assert block is not None, f"a leading redirection hid the landing: {prefix + verb}"
    assert DOOR_MSG in block.message


@pytest.mark.parametrize("prefix", _REDIRECT_SPELLINGS)
def test_a_leading_redirection_does_not_hide_merge_continue_in_a_lane(repo, prefix):
    _main, lane = repo
    assert _denied(prefix + "git merge --continue", lane)
    assert not _denied(prefix + "git merge feature", lane)  # a lane still merges freely


@pytest.mark.parametrize("prefix", _REDIRECT_SPELLINGS)
def test_a_leading_redirection_on_an_allowed_command_stays_allowed(repo, prefix):
    main, lane = repo
    assert not _denied(prefix + "git status", main)
    assert not _denied(prefix + "git log -1", main)
    assert not _denied(prefix + "git merge --abort", main)
    assert not _denied(prefix + "git merge feature", lane)


def test_a_leading_redirection_in_a_pr_mode_repo_is_unchanged(tmp_path):
    pr = _init_repo(tmp_path / "pr", {"land_mode": "pr", "base_ref": BASE})
    assert not _denied("2>/dev/null git merge feature", pr)


# --- b. The program word, the update-ref ref, a built --continue, the symbolic-ref HEAD word. ------------------

_PROGRAM_BUILT_BY_THE_SHELL = [
    "$(echo git) merge feature",
    "G=git; $G merge feature",
    "${G:-git} merge feature",
    "$'\\cG'it merge feature",  # an ANSI-C string the reader cannot decode: unreadable, so the lane is no shelter
    '"$(command -v git)" merge feature',
    "`echo git` merge feature",
    "/usr/bin/g?t merge feature",
    # two or more substitutions with nothing between them build the one word (round 3, B-C2R2-1)
    "git$(:)$(:) merge feature",
    "$(echo g)$(echo it) merge feature",
    "`echo g``echo it` merge feature",
    "`echo g`$(echo it) merge feature",
]


@pytest.mark.parametrize("command", _PROGRAM_BUILT_BY_THE_SHELL)
def test_a_program_word_the_shell_builds_is_denied_when_the_command_names_a_landing_verb(repo, command):
    main, lane = repo
    block = _land_block(command, main)
    assert block is not None, f"expected the land door to deny: {command}"
    assert DOOR_MSG in block.message
    assert _denied(command, lane)  # an unreadable program reads as the main tree: the lane is no shelter


@pytest.mark.parametrize("command", ["$'git' merge feature", "$'\\147it' merge feature"])
def test_a_decodable_ansi_c_program_word_reads_as_the_literal_program(repo, command):
    """`$'git'` decodes to `git`: denied in the main tree, allowed in a lane, like the typed verb."""
    main, lane = repo
    block = _land_block(command, main)
    assert block is not None, f"expected the land door to deny: {command}"
    assert DOOR_MSG in block.message
    assert not _denied(command, lane)


@pytest.mark.parametrize(
    "command",
    [
        "G=git; $G status",
        "$(echo git) status",
        "$HOME/bin/tool run",
        "${EDITOR:-vi} notes.txt",
    ],
)
def test_a_built_program_word_without_a_landing_verb_is_allowed(repo, command):
    main, lane = repo
    assert not _denied(command, main)
    assert not _denied(command, lane)


def test_a_built_program_word_in_a_pr_mode_repo_is_unchanged(tmp_path):
    pr = _init_repo(tmp_path / "pr", {"land_mode": "pr", "base_ref": BASE})
    assert not _denied("G=git; $G merge feature", pr)


_UPDATE_REF_BUILT = [
    f"R=refs/heads/{BASE}; git update-ref $R lane-a",
    f"git update-ref $'refs/heads/{BASE}' lane-a",
    'git update-ref "refs/heads/${B:-work/base}" lane-a',
    f"git update-ref $(echo refs/heads/{BASE}) lane-a",
    f"git update-ref `echo refs/heads/{BASE}` lane-a",
    "git update-ref refs/heads/work/ba* lane-a",
    f"git update-ref -m why $'refs/heads/{BASE}' lane-a",
]


@pytest.mark.parametrize("command", _UPDATE_REF_BUILT)
def test_an_update_ref_ref_the_shell_builds_is_denied_in_the_main_tree_and_in_a_lane(repo, command):
    main, lane = repo
    block = _land_block(command, main)
    assert block is not None, f"expected the land door to deny: {command}"
    assert DOOR_MSG in block.message
    assert _denied(command, lane)


def test_a_literal_non_base_update_ref_is_still_allowed(repo, tmp_path):
    main, lane = repo
    assert not _denied("git update-ref refs/heads/lane-a HEAD", lane)
    assert not _denied("git update-ref refs/heads/other lane-a", main)
    pr = _init_repo(tmp_path / "pr", {"land_mode": "pr", "base_ref": BASE})
    assert not _denied(f"R=refs/heads/{BASE}; git update-ref $R lane-a", pr)


_CONTINUE_BUILT = [
    "C=--continue; git merge $C",
    "git merge $'--continue'",
    "git merge ${C:---continue}",
    'git merge "$C"',
    "C=--continue; git cherry-pick $C",
    "git cherry-pick $'--continue'",
    "git am $'--continue'",
    "C=--continue; git am $C",
    "R=--resolved; git am $R",
    "git merge --cont$X",
    "git cherry-pick $(echo --continue)",
]


@pytest.mark.parametrize("command", _CONTINUE_BUILT)
def test_a_continue_the_shell_builds_is_denied_everywhere(repo, command):
    main, lane = repo
    assert _denied(command, lane), f"expected a denial from a lane: {command}"
    assert _denied(command, main), f"expected a denial from the main tree: {command}"


@pytest.mark.parametrize(
    "command",
    [
        "git merge feature",
        "git merge origin/$B",
        "git merge --ff-only $B",  # git dies "--continue expects no arguments" with any literal argument
        "git merge --no-edit feature-$N",
        "git cherry-pick origin/$B",
        "git cherry-pick lane-$N",
        "git am /tmp/p-$N.patch",
        "git merge --abort",
    ],
)
def test_a_lane_still_merges_with_a_literal_ref_or_a_ref_with_a_literal_prefix(repo, command):
    _main, lane = repo
    assert not _denied(command, lane), f"a lane must not be denied: {command}"


def test_a_built_continue_in_a_pr_mode_repo_is_unchanged(tmp_path):
    pr = _init_repo(tmp_path / "pr", {"land_mode": "pr", "base_ref": BASE})
    assert not _denied("C=--continue; git merge $C", pr)
    assert not _denied("git am $'--continue'", pr)


_SYMBOLIC_REF_BUILT = [
    "H=HEAD; git symbolic-ref $H refs/heads/lane-a",
    "git symbolic-ref $'HEAD' refs/heads/lane-a",
    "git symbolic-ref ${H:-HEAD} refs/heads/lane-a",
    "git symbolic-ref $(echo HEAD) refs/heads/lane-a",
]


@pytest.mark.parametrize("command", _SYMBOLIC_REF_BUILT)
def test_a_symbolic_ref_head_word_the_shell_builds_counts_as_head(repo, command):
    main, lane = repo
    block = _land_block(command, main)
    assert block is not None, f"expected the land door to deny: {command}"
    assert DOOR_MSG in block.message
    # In a lane, pointing HEAD at its own branch is allowed; at the base branch it is the second door.
    assert not _denied(command, lane)
    assert _denied(command.replace("refs/heads/lane-a", f"refs/heads/{BASE}"), lane)
    assert _denied(command.replace("refs/heads/lane-a", "$T"), lane)


@pytest.mark.parametrize(
    "command",
    [
        "M=-m; git revert $M 1 HEAD",
        "git revert $'-m' 1 HEAD",
        "F=-u; git read-tree $F HEAD",
        "git read-tree $'--reset' HEAD",
    ],
)
def test_a_revert_or_read_tree_option_the_shell_builds_is_denied_in_the_main_tree(repo, command):
    main, lane = repo
    assert _denied(command, main)
    assert not _denied(command, lane)  # these are allowed in a lane, like the literal forms


def test_a_revert_or_read_tree_without_a_built_option_is_allowed(repo):
    main, _lane = repo
    assert not _denied("git revert HEAD", main)
    assert not _denied("git revert abc123", main)
    assert not _denied("git read-tree HEAD", main)
    assert not _denied("git symbolic-ref HEAD", main)


# --- c. A shell fed its script on standard input. --------------------------------------------------------------

_SHELL_FED_LANDING = [
    "bash <<< 'git merge --ff-only lane-a'",
    "zsh <<<'git merge --ff-only lane-a'",
    'sh <<< "git merge --ff-only lane-a"',
    "echo 'git merge --ff-only lane-a' | bash",
    "printf 'git merge --ff-only lane-a' | sh",
    "printf 'git merge --ff-only lane-a' | dash -s",
    "bash <<'EOF'\ngit merge --ff-only lane-a\nEOF",
    "bash <<EOF\ngit merge --ff-only lane-a\nEOF",
    "sh -s <<EOF\ngit merge --ff-only lane-a\nEOF",
    "cat <<'EOF' | bash\ngit merge --ff-only lane-a\nEOF",
    "ksh <<-'EOF'\n\tgit merge --ff-only lane-a\n\tEOF",
    "bash <<'EOF'\necho start\ngit pull\nEOF",
    "bash <<'EOF'\ngit -C . merge x\nEOF",
    "eval \"$(printf 'git merge --ff-only lane-a')\"",
    "eval `printf 'git merge --ff-only lane-a'`",
    "bash -c \"$(printf 'git merge --ff-only lane-a')\"",
]


@pytest.mark.parametrize("command", _SHELL_FED_LANDING)
def test_a_shell_fed_a_landing_command_on_stdin_is_denied_in_the_main_tree(repo, command):
    main, _lane = repo
    block = _land_block(command, main)
    assert block is not None, f"expected the land door to deny: {command!r}"
    assert DOOR_MSG in block.message


@pytest.mark.parametrize(
    "command",
    [
        "echo 'git merge --ff-only lane-a' | bash",
        "printf 'git merge --ff-only lane-a' | sh",
        "eval \"$(printf 'git merge --ff-only lane-a')\"",
    ],
)
def test_a_pipe_into_a_shell_or_an_eval_of_a_substitution_fails_closed_in_a_lane_too(repo, command):
    _main, lane = repo
    assert _denied(command, lane)


@pytest.mark.parametrize(
    "command",
    [
        "bash <<< 'git merge feature'",
        "bash <<'EOF'\ngit merge feature\nEOF",
    ],
)
def test_a_here_string_or_heredoc_for_a_shell_is_read_as_commands_in_a_lane(repo, command):
    """The body is readable, so it is classified like the same command typed in that directory."""
    _main, lane = repo
    assert not _denied(command, lane)


@pytest.mark.parametrize(
    "command",
    [
        "bash <<< 'git status'",
        "echo 'git status' | bash",
        "bash <<'EOF'\ngit status\nEOF",
        "bash <<'EOF'\necho hello\nEOF",
        "cat <<'EOF'\ngit merge --ff-only lane-a\nEOF",  # inert text for cat
        "cat <<'EOF' > notes.txt\ngit merge --ff-only lane-a\nEOF",
        "git commit -F - <<'EOF'\ngit merge is mentioned in this message\nEOF",
        "echo hi | bash",
        "bash script.sh",
        "echo 'git merge --ff-only lane-a'",
        "bash <<< 'echo hello'",
        "cat <<'EOF' > run.sh\ngit merge --ff-only lane-a\nEOF",
    ],
)
def test_a_shell_fed_something_harmless_is_allowed(repo, command):
    main, lane = repo
    assert not _denied(command, main), f"expected an allow: {command!r}"
    assert not _denied(command, lane)


@pytest.mark.parametrize("command", _SHELL_FED_LANDING)
def test_a_shell_fed_a_landing_command_in_a_pr_mode_repo_is_unchanged(tmp_path, command):
    pr = _init_repo(tmp_path / "pr", {"land_mode": "pr", "base_ref": BASE})
    assert not _denied(command, pr)


# --- d. Two doors a lane still had: update-ref on the base branch, and a HEAD written before the merge. ---------

_LANE_UPDATE_REF_ON_BASE = [
    f"git update-ref refs/heads/{BASE} lane-a",
    f"git update-ref -m why refs/heads/{BASE} lane-a",
    f"git update-ref -d refs/heads/{BASE}",
    f"git update-ref --no-deref refs/heads/{BASE} lane-a",
    f"git update-ref refs/heads/{BASE.upper()} lane-a",  # the filesystem folds case
    "git update-ref --stdin",
]


@pytest.mark.parametrize("command", _LANE_UPDATE_REF_ON_BASE)
def test_update_ref_on_the_base_branch_is_denied_from_a_lane(repo, command):
    main, lane = repo
    block = _land_block(command, lane)
    assert block is not None, f"expected the land door to deny from a lane: {command}"
    assert block.reason == "land-door-update-ref"
    assert DOOR_MSG in block.message
    assert _denied(f"git -C {lane} {command[4:]}", main)  # typed from the main tree at the lane
    assert _denied(f"git -C {lane} {command[4:]}", lane.parent)


@pytest.mark.parametrize(
    "command",
    [
        "git update-ref refs/heads/lane-a HEAD",
        "git update-ref refs/heads/lane-a lane-a~1",
        f"git update-ref refs/heads/{BASE}-two HEAD",
        f"git update-ref refs/remotes/origin/{BASE} HEAD",
        "git update-ref refs/lane/mark HEAD",
        "git update-ref HEAD lane-a",
        "git update-ref -d refs/heads/lane-b",
    ],
)
def test_a_lane_may_still_update_its_own_refs(repo, command):
    _main, lane = repo
    assert not _denied(command, lane)


def test_update_ref_on_the_base_branch_from_a_lane_in_a_pr_mode_repo_is_unchanged(tmp_path):
    pr = _init_repo(tmp_path / "pr", {"land_mode": "pr", "base_ref": BASE})
    lane = tmp_path / "pr-lane"
    _git(pr, "worktree", "add", "-q", "-b", "lane-a", str(lane))
    assert not _denied(f"git update-ref refs/heads/{BASE} lane-a", lane)


def _head_write_chains(main, lane):
    git_dir = f"{main}/.git"
    head = f"{git_dir}/worktrees/{lane.name}/HEAD"
    merge = f"git -C {lane} merge --ff-only lane-a"
    return [
        f"printf 'ref: refs/heads/{BASE}\\n' > {head} && {merge}",
        f"printf 'ref: refs/heads/{BASE}\\n' >{head}; {merge}",
        f"echo 'ref: refs/heads/{BASE}' >> {head} && {merge}",
        f"printf 'ref: refs/heads/{BASE}\\n' | tee {head} >/dev/null && {merge}",
        f"cp /tmp/head-file {head} && {merge}",
        f"mv /tmp/head-file {head} && {merge}",
        f"sed -i '' 's|lane-a|{BASE}|' {head} && {merge}",
        f"sed -i.bak 's|lane-a|{BASE}|' {head} && {merge}",
        f"ln -sf {git_dir}/HEAD {head} && {merge}",
        f"printf 'x' > $(git -C {main} rev-parse --git-common-dir)/worktrees/{lane.name}/HEAD && {merge}",
        f"printf 'ref: refs/heads/{BASE}\\n' > {head} && cd {lane} && git merge --ff-only lane-a",
        f"bash -c \"printf 'ref: refs/heads/{BASE}\\n' > {head}\" && {merge}",
        f"printf 'abc' > {git_dir}/refs/heads/{BASE} && {merge}",
        f"dd if=/tmp/head-file of={head} && {merge}",
        f"2>/dev/null printf 'ref: refs/heads/{BASE}\\n' > {head} && {merge}",
    ]


def test_a_command_that_writes_a_git_head_then_merges_from_a_lane_is_read_as_the_main_tree(repo):
    main, lane = repo
    chains = _head_write_chains(main, lane)
    assert chains
    for command in chains:
        for cwd in (main, lane):
            block = _land_block(command, cwd)
            assert block is not None, f"expected the land door to deny from {cwd.name}: {command!r}"
            assert DOOR_MSG in block.message


def test_a_plain_lane_merge_and_a_merge_after_an_unrelated_write_stay_allowed(repo):
    main, lane = repo
    merge = f"git -C {lane} merge --ff-only lane-a"
    assert not _denied(merge, main)
    assert not _denied(merge, lane)
    assert not _denied(f"printf 'x' > {lane}/notes.txt && {merge}", main)
    assert not _denied(f"echo hi > /tmp/out.txt; {merge}", lane)
    assert not _denied(f"cp a.txt {lane}/b.txt && {merge}", main)
    assert not _denied(f"sed -i '' 's/a/b/' {lane}/a.txt && {merge}", main)
    # A write AFTER the merge cannot have changed what it did.
    assert not _denied(f"{merge} && printf 'x' > {main}/.git/worktrees/{lane.name}/HEAD", main)


def test_a_head_write_chain_in_a_pr_mode_repo_is_unchanged(tmp_path):
    pr = _init_repo(tmp_path / "pr", {"land_mode": "pr", "base_ref": BASE})
    lane = tmp_path / "pr-lane"
    _git(pr, "worktree", "add", "-q", "-b", "lane-a", str(lane))
    head = f"{pr}/.git/worktrees/{lane.name}/HEAD"
    assert not _denied(
        f"printf 'ref: refs/heads/{BASE}\\n' > {head} && git -C {lane} merge --ff-only lane-a", pr
    )


# ===========================================================================
# Rework round 2 (R2-B1..B8). Every test name carries `r2b<N>` for its blocker.
# ===========================================================================


@pytest.fixture
def world(repo, tmp_path):
    """The local_merge repo (main + lane-a), a second lane, an empty (non-repo) directory and a pr-mode repo
    with its own lane. Returns a namespace of paths."""
    main, lane = repo
    lane_b = tmp_path / "lane-b"
    _git(main, "worktree", "add", "-q", "-b", "lane-b", str(lane_b))
    empty = tmp_path / "empty"
    empty.mkdir()
    pr = _init_repo(tmp_path / "pr", {"land_mode": "pr", "base_ref": BASE})
    pr_lane = tmp_path / "pr-lane"
    _git(pr, "worktree", "add", "-q", "-b", "lane-a", str(pr_lane))
    return type(
        "World",
        (),
        {
            "main": main,
            "lane": lane,
            "lane_b": lane_b.resolve(),
            "empty": empty.resolve(),
            "pr": pr.resolve(),
            "pr_lane": pr_lane.resolve(),
        },
    )


# --- B1. A brace list or range is an expansion. -----------------------------------------------------------------

_R2B1_BRACE_FORMS = [
    "git {merge,--ff-only} lane-a",
    "git {merge,--no-ff} lane-a",
    "git mer{ge,} lane-a",
    "git {pull,}",
    "git {1..3}",
]


@pytest.mark.parametrize("command", _R2B1_BRACE_FORMS)
def test_r2b1_a_brace_list_subcommand_or_program_is_denied_in_main_and_in_a_lane(world, command):
    assert _denied(command, world.main), command
    assert _denied(command, world.lane), command  # an unreadable verb reads as the main tree
    assert not _denied(command, world.pr)


# A command that STARTS with a brace list: the shell expands the first word into the whole command
# (`{git,merge,lane-a}` runs `git merge lane-a`), so the splitter must not cut it at the braces as a brace group.
# One form per landing verb, then `--continue` of each verb that has one, then the wrappers and path spellings.
_R2B1_LEADING_BRACE_FORMS = [
    "{git,merge,--ff-only,lane-a}",
    "{git,merge,lane-a}",
    "{git,cherry-pick,lane-a}",
    f"{{git,update-ref,refs/heads/{BASE},lane-a}}",
    "{git,pull}",
    "{git,revert,-m,1,HEAD}",
    "{git,read-tree,-m,-u,lane-a}",
    "{git,symbolic-ref,HEAD,refs/heads/lane-a}",
    "{git,commit-tree,HEAD,-m,x}",
    "{git,am,x.patch}",
    "{git,merge,--continue}",
    "{git,cherry-pick,--continue}",
    "{git,am,--continue}",
    "{/usr/bin/git,merge,lane-a}",
    "{git,-C,.,merge,lane-a}",
    "{env,git,merge,lane-a}",
    "true; {git,merge,lane-a}",
    "{git,merge,lane-a} && true",
    "{git,merge,{lane-a,lane-b}}",
    "{git,merge,$(echo lane-a)}",
    "bash -c '{git,merge,--ff-only,lane-a}'",  # the same word inside a nested shell body
]


def _any_block(command, cwd):
    """The first block of ANY gate for `command` run in `cwd`, or None (gate 1 may refuse before the land door)."""
    block, _detail = ptb.resolve_block(_event(command, cwd), command, str(cwd))
    return block


@pytest.mark.parametrize("command", _R2B1_LEADING_BRACE_FORMS)
def test_r2b1_a_command_that_starts_with_a_brace_list_is_denied_in_main_and_in_a_lane(world, command):
    """The land door's own verdict (`ldg.decision`), independent of what gate 1 says about the same text."""
    import land_door_gate as ldg

    assert ldg.decision(command, str(world.main))[0] is True, command
    assert ldg.decision(command, str(world.lane))[0] is True, command  # an unreadable word reads as the main tree
    assert ldg.decision(command, str(world.pr))[0] is False, command


@pytest.mark.parametrize("command", _R2B1_LEADING_BRACE_FORMS)
def test_r2b1_a_command_that_starts_with_a_brace_list_is_refused_by_the_gate_chain_in_every_tree(world, command):
    """End to end through the dispatcher: some gate refuses it in the main tree and in the lane (before the fix none did)."""
    assert _any_block(command, world.main) is not None, command
    assert _any_block(command, world.lane) is not None, command


@pytest.mark.parametrize(
    "command",
    [
        "{git,merge,lane-a$(echo `)`)}",
        "bash -c '{git,merge,lane-a$(echo `)`)}'",
        "/bin/bash -c '{git,merge,lane-a<(:)}'",
        "{git,merge,lane-a,<(:)}",
        "{git,merge,lane-a$(case x in x) :;; esac)}",
    ],
)
def test_r4_b_r3_1_a_brace_list_landing_with_a_backtick_quoted_paren_or_a_process_substitution_is_denied(world, command):
    """Round 4, B-R3-1: a paren between backticks inside the `$(...)`, or a `<(...)`, keeps the list one word, so
    `git_segments` surfaces it as the sentinel and the chain refuses it in the main tree and in a lane."""
    assert _any_block(command, world.main) is not None, command
    assert _any_block(command, world.lane) is not None, command


@pytest.mark.parametrize(
    "command",
    [
        "{echo,hi,$(echo `)`)}",
        "bash -c '{echo,hi,$(echo `)`)}'",
        "{echo,hi,<(:)}",
        "echo {git,merge,$(echo `)`)}",
    ],
)
def test_r4_b_r3_1_a_brace_list_with_a_backtick_quoted_paren_that_lands_nothing_is_allowed(world, command):
    assert not _denied(command, world.main), command
    assert not _denied(command, world.lane), command


@pytest.mark.parametrize(
    "command",
    [
        "{ git status; }",
        "{git status}",
        "{ echo {a,b}; }",
        "echo {git,merge}",
        "ls {a,b}",
        "{ ls; }",
    ],
)
def test_r2b1_a_brace_group_or_a_brace_list_argument_that_lands_nothing_is_allowed(world, command):
    assert not _denied(command, world.main), command
    assert not _denied(command, world.lane), command


@pytest.mark.parametrize(
    "command",
    [
        "{ git merge lane-a; }",
        "{git merge lane-a}",
        "then {git merge lane-a}",
    ],
)
def test_r2b1_a_real_brace_group_still_reads_its_commands(world, command):
    """The brace-list rule does not turn a real brace group (whitespace or an operator before its `}`) into a word."""
    assert _denied(command, world.main), command
    assert not _denied(command, world.lane), command  # a lane merges freely


@pytest.mark.parametrize(
    "command",
    [
        "git update-ref {refs/heads/work/base,lane-a}",
        "git update-ref refs/heads/{work/base,x} lane-a",
        "git update-ref -m why {refs/heads/work/base,lane-a}",
    ],
)
def test_r2b1_an_update_ref_brace_list_is_denied_in_main_in_a_lane_and_through_dash_C(world, command):
    assert _denied(command, world.main)
    assert _denied(command, world.lane)
    assert _denied(f"git -C {world.lane_b} {command[4:]}", world.empty)
    assert not _denied(command, world.pr)


@pytest.mark.parametrize(
    "command",
    [
        "git symbolic-ref {HEAD,refs/heads/work/base}",
        "git symbolic-ref HEAD {refs/heads/work/base,x}",
        "git symbolic-ref {refs/heads/al,x} refs/heads/work/base",
    ],
)
def test_r2b1_a_symbolic_ref_brace_list_is_denied_in_main_in_a_lane_and_through_dash_C(world, command):
    assert _denied(command, world.main)
    assert _denied(command, world.lane)
    assert _denied(f"git -C {world.lane_b} {command[4:]}", world.empty)
    assert not _denied(command, world.pr)


def test_r2b1_the_split_symbolic_ref_then_merge_chain_is_denied(world):
    chain = (
        f"git -C {world.lane_b} symbolic-ref {{HEAD,refs/heads/{BASE}}} && "
        f"git -C {world.lane_b} merge --ff-only lane-a"
    )
    assert _denied(chain, world.empty)


@pytest.mark.parametrize(
    "command",
    [
        "git log @{u}",
        "git rev-parse HEAD^{tree}",
        "git show HEAD@{1}",
        "git diff main@{2.days.ago}",
        "git log -1 '{}'",
        "git status",
    ],
)
def test_r2b1_braces_with_no_comma_or_range_are_not_an_expansion(world, command):
    assert not _denied(command, world.main)
    assert not _denied(command, world.lane)


# --- B2. A verb split by quotes defeats the backstops that read the raw text. -----------------------------------

_R2B2_SPLIT_VERB = [
    "G=git; $G mer''ge --ff-only lane-a",
    "$'git' mer''ge --ff-only lane-a",
    'f(){ "$@"; }; f git mer\'\'ge --ff-only lane-a',
    'G=git; $G "mer"ge --ff-only lane-a',
    "G=git; $G m\\erge --ff-only lane-a",
    "G=git; $G $'\\155erge' --ff-only lane-a",
    "G=git; $G pu''ll",
    "G=git; $G cherry-p''ick lane-a",
    "G=git; $G update-r''ef refs/heads/work/base lane-a",
    'bash -c \'G=git; $G mer""ge --ff-only lane-a\'',
    "echo go | G=git bash -s mer''ge",
]


@pytest.mark.parametrize("command", _R2B2_SPLIT_VERB)
def test_r2b2_a_quote_split_verb_after_a_built_program_is_denied_in_main(world, command):
    assert _denied(command, world.main), command
    assert not _denied(command, world.pr), command


def test_r2b2_a_built_program_with_no_landing_verb_stays_allowed(world):
    assert not _denied("G=git; $G status", world.main)
    assert not _denied("G=git; $G st''atus", world.main)
    assert not _denied("$'git' log", world.main)


# --- B3. A program that runs its arguments but is not a known wrapper. ------------------------------------------


def _r2b3_wrapped(lane_or_main: str) -> list[str]:
    return [
        f"caffeinate -i git {lane_or_main}",
        f"watch -n 1 git {lane_or_main}",
        f'watch "git {lane_or_main}"',
        f"watch 'git {lane_or_main}'",
        f"script -q /dev/null git {lane_or_main}",
        f"arch -arm64 git {lane_or_main}",
        f"flock /tmp/x.lock git {lane_or_main}",
        f"chronic git {lane_or_main}",
        f"noglob git {lane_or_main}",
        f'flock -c "git {lane_or_main}" /tmp/x.lock',
        f"caffeinate -i =git {lane_or_main}",
        f"/usr/bin/caffeinate /usr/bin/git {lane_or_main}",
    ]


@pytest.mark.parametrize("command", _r2b3_wrapped("merge --ff-only lane-a"))
def test_r2b3_a_wrapper_outside_the_known_list_does_not_hide_git_in_main(world, command):
    assert _denied(command, world.main), command
    assert not _denied(command, world.pr), command


def test_r2b3_a_shell_function_wrapper_is_denied_in_main(world):
    # `"$@"` runs whatever the function was given: unprovable, so it reads as a landing wherever git is named.
    for command in [
        'f(){ "$@"; }; f git merge --ff-only lane-a',
        f'f(){{ "$@"; }}; f git -C {world.lane} merge --ff-only lane-b',
    ]:
        assert _denied(command, world.main), command
        assert not _denied(command, world.pr), command


def test_r2b3_a_wrapped_git_with_dash_C_at_a_lane_stays_allowed(world):
    for command in _r2b3_wrapped(f"-C {world.lane} merge --ff-only lane-b"):
        assert not _denied(command, world.main), command
    assert not _denied("caffeinate -i git merge --ff-only lane-b", world.lane)
    assert not _denied('watch "git merge --ff-only lane-b"', world.lane)


def test_r2b3_a_function_wrapping_git_is_walked_as_git(world):
    command = 'f(){ git "$@"; }; f merge --ff-only lane-a'
    assert _denied(command, world.main)
    assert not _denied(command, world.pr)


@pytest.mark.parametrize(
    "command",
    [
        "echo git merge feature",
        'echo "git merge feature"',
        "grep git merge notes.txt",
        "man git-merge",
        "which git merge",
        "caffeinate -i sleep 5",
        "caffeinate -i git status",
        "watch -n 1 git status",
        'watch "git status"',
        "gh issue comment 5 --body 'run git merge in a lane'",
        "ls git",
    ],
)
def test_r2b3_text_and_non_landing_commands_stay_allowed(world, command):
    assert not _denied(command, world.main), command


# --- B4. zsh `=cmd` expansion. -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "command",
    [
        "=git merge --ff-only lane-a",
        "=nohup git merge --ff-only lane-a",
        "=env FOO=1 git merge --ff-only lane-a",
        "=bash -c 'git merge --ff-only lane-a'",
        "=sudo =git merge --ff-only lane-a",
        "=git pull",
        "=git update-ref refs/heads/work/base lane-a",
        "echo hi; =git merge --ff-only lane-a",
    ],
)
def test_r2b4_a_zsh_equals_program_word_does_not_hide_git(world, command):
    assert _denied(command, world.main), command
    assert not _denied(command, world.pr), command


def test_r2b4_the_lane_forms_stay_allowed(world):
    assert not _denied(f"=git -C {world.lane} merge --ff-only lane-b", world.main)
    assert not _denied("=git merge --ff-only lane-b", world.lane)
    assert not _denied("=git status", world.main)


def test_r2b4_the_shared_unwrap_sees_through_an_equals_program_word():
    import _lib

    assert _lib.unwrap_command(["=env", "FOO=1", "git", "merge"]) == ["git", "merge"]
    assert _lib.unwrap_command(["=nohup", "git", "merge"]) == ["git", "merge"]
    assert _lib.nested_command(["=bash", "-c", "git merge x"]) == "git merge x"
    assert _lib.git_segments("=git reset --hard HEAD") == [["git", "reset", "--hard", "HEAD"]]


# --- B5. A global option with a separate value must not desync the subcommand. ---------------------------------


def test_r2b5_strip_git_globals_skips_the_value_of_attr_source_and_config_env():
    import _lib

    assert _lib._strip_git_globals(["git", "--attr-source", "HEAD", "merge", "x"]) == ["git", "merge", "x"]
    assert _lib._strip_git_globals(["git", "--attr-source=HEAD", "merge", "x"]) == ["git", "merge", "x"]
    assert _lib._strip_git_globals(["git", "--config-env", "a.b=V", "merge", "x"]) == ["git", "merge", "x"]
    assert _lib._strip_git_globals(["git", "--super-prefix", "p/", "merge", "x"]) == ["git", "merge", "x"]


@pytest.mark.parametrize(
    "command",
    [
        "git --attr-source HEAD merge --ff-only lane-a",
        "git --attr-source=HEAD merge --ff-only lane-a",
        "git --super-prefix p/ merge --ff-only lane-a",
        "git --some-future-flag merge --ff-only lane-a",
        "git --some-future-flag value merge --ff-only lane-a",
        "git -Z merge --ff-only lane-a",
        "git --attr-source HEAD pull",
        "git --attr-source HEAD update-ref refs/heads/work/base lane-a",
        "git --attr-source HEAD cherry-pick lane-a",
        "git --some-future-flag $X lane-a",
    ],
)
def test_r2b5_an_attr_source_or_unknown_global_is_denied_in_main(world, command):
    assert _denied(command, world.main), command
    assert not _denied(command, world.pr), command


def test_r2b5_known_and_literal_global_forms_stay_allowed(world):
    assert not _denied(f"git --attr-source HEAD -C {world.lane} merge --ff-only lane-b", world.main)
    assert not _denied(f"git -C {world.lane} --attr-source HEAD merge --ff-only lane-b", world.main)
    assert not _denied("git --attr-source HEAD merge --ff-only lane-b", world.lane)
    assert not _denied("git --attr-source HEAD status", world.main)
    assert not _denied("git --some-future-flag status", world.main)
    assert not _denied("git --no-pager --literal-pathspecs log", world.main)
    assert not _denied("git --exec-path=/x --no-optional-locks status", world.main)


@pytest.mark.parametrize(
    "command",
    [
        "git --attr-source HEAD reset --hard HEAD",
        "git --attr-source HEAD checkout -b zz",
        "git --attr-source=HEAD reset --hard HEAD",
        "git --config-env a.b=V checkout -b zz",
    ],
)
def test_r2b5_gate_1_sees_the_state_verb_behind_an_attr_source_global(world, command):
    """The same desync defeated gate 1 (block_branch_ops): plain `git reset --hard HEAD` is denied, and so must
    the form with a value-taking global in front. The block is NOT the land door's."""
    plain = command.replace("--attr-source HEAD ", "").replace("--attr-source=HEAD ", "")
    plain = plain.replace("--config-env a.b=V ", "")
    block, _ = ptb.resolve_block(_event(plain, world.main), plain, str(world.main))
    assert block is not None, f"gate 1 should deny the plain form: {plain}"
    block, _ = ptb.resolve_block(_event(command, world.main), command, str(world.main))
    assert block is not None, f"expected gate 1 to deny: {command}"


# --- B6. The GIT_DIR name can be split with quotes or an escape, or built by the shell. -------------------------


def _r2b6_split_names(main) -> list[str]:
    return [
        f'export "GIT_""DIR={main}/.git"',
        f'export GIT_"DIR"={main}/.git',
        f"export GIT_DI\\R={main}/.git",
        f"export 'GIT_'DIR={main}/.git",
        f'declare -x "GIT_""DIR={main}/.git"',
        f'export "GIT_""WORK_TREE={main}"',
    ]


def test_r2b6_a_split_git_dir_name_makes_the_directory_unprovable(world):
    for export in _r2b6_split_names(world.main):
        command = f"{export}; git -C {world.lane_b} merge --ff-only lane-a"
        assert _denied(command, world.main), command
        assert _denied(command, world.empty), command
        in_pr = f"{export.replace(str(world.main), str(world.pr))}; git -C {world.pr_lane} merge --ff-only lane-a"
        assert not _denied(in_pr, world.pr), in_pr
        assert not _denied(f"{export}; git status", world.main), command


def test_r2b6_a_split_git_dir_name_in_an_env_operand_is_unprovable(world):
    for command in [
        f'env "GIT_""DIR={world.main}/.git" git -C {world.lane_b} merge --ff-only lane-a',
        f"env GIT_DI\\R={world.main}/.git git -C {world.lane_b} merge --ff-only lane-a",
        f'bash -c \'export "GIT_""DIR={world.main}/.git"; git -C {world.lane_b} merge --ff-only lane-a\'',
        f'GIT_"DIR"={world.main}/.git git -C {world.lane_b} merge --ff-only lane-a',
    ]:
        assert _denied(command, world.main), command
        in_pr = command.replace(str(world.main), str(world.pr)).replace(str(world.lane_b), str(world.pr_lane))
        assert not _denied(in_pr, world.pr), in_pr


_R2B6_EXPANDED_NAMES = [
    "export GIT_${X}=y",
    "export GIT_$X=y",
    "export $(echo GIT_DIR=y)",
    "export $NAME",
    "declare -x $NAME=y",
    "typeset -x GIT_${X}=y",
    "local $NAME=y",
    "readonly GIT_$X=y",
    "read $V",
    "read -r GIT_$X",
    "printf -v GIT_$X y",
    "mapfile $V",
    "readarray -t $V",
    "source $F",
    ". $F",
    'eval "$C"',
    "set -- $A",
    "export GIT_{DIR,X}=y",
]


@pytest.mark.parametrize("prefix", _R2B6_EXPANDED_NAMES)
def test_r2b6_an_environment_builtin_with_an_expanded_name_taints_the_later_git(world, prefix):
    command = f"{prefix}; git -C {world.lane_b} merge --ff-only lane-a"
    assert _denied(command, world.main), command
    assert _denied(command, world.lane), command
    in_pr = f"{prefix}; git -C {world.pr_lane} merge --ff-only lane-a"
    assert not _denied(in_pr, world.pr), in_pr
    assert not _denied(f"{prefix}; git status", world.main)


def test_r2b6_a_builtin_with_literal_names_taints_nothing(world):
    for prefix in ["export FOO=1", "read -r LINE", "printf -v OUT '%s' x", "source ./env.sh", "set -e"]:
        assert not _denied(f"{prefix}; git -C {world.lane_b} merge --ff-only lane-a", world.main), prefix


# --- B7. A literal --git-dir or GIT_DIR decides by the repo it names. -------------------------------------------


def test_r2b7_a_literal_git_dir_naming_main_is_denied_from_any_cwd(world):
    main = world.main
    for command in [
        f"git --git-dir={main}/.git --work-tree={main} merge --ff-only lane-a",
        f"git --git-dir {main}/.git --work-tree {main} merge --ff-only lane-a",
        f"git --git-dir={main}/.git merge --ff-only lane-a",
        f"GIT_DIR={main}/.git GIT_WORK_TREE={main} git merge --ff-only lane-a",
        f"GIT_DIR={main}/.git git merge --ff-only lane-a",
        f"env GIT_DIR={main}/.git GIT_WORK_TREE={main} git merge --ff-only lane-a",
        f"GIT_DIR={main}/.git git pull",
        f"GIT_DIR={main}/.git git update-ref refs/heads/{BASE} lane-a",
        f"git --git-dir={main}/.git -C {world.empty} merge --ff-only lane-a",
        f"GIT_DIR={main}/.git git -C {world.lane_b} merge --ff-only lane-a",
    ]:
        for cwd in (world.empty, world.pr, world.pr_lane, world.main):
            assert _denied(command, cwd), f"{command!r} from {cwd.name}"


def test_r2b7_an_exported_literal_git_dir_naming_main_is_denied_from_any_cwd(world):
    main = world.main
    for command in [
        f"export GIT_DIR={main}/.git; git -C {world.empty} merge --ff-only lane-a",
        f"export GIT_DIR={main}/.git; git merge --ff-only lane-a",
        f"declare -x GIT_DIR={main}/.git; git -C {world.pr} merge --ff-only lane-a",
        f"bash -c 'export GIT_DIR={main}/.git; git merge --ff-only lane-a'",
    ]:
        for cwd in (world.empty, world.pr, world.main):
            assert _denied(command, cwd), f"{command!r} from {cwd.name}"


def test_r2b7_a_literal_git_dir_naming_a_pr_repo_is_allowed(world):
    pr = world.pr
    for command in [
        f"git --git-dir={pr}/.git merge --ff-only lane-a",
        f"GIT_DIR={pr}/.git GIT_WORK_TREE={pr} git merge --ff-only lane-a",
        f"GIT_DIR={pr}/.git git merge --ff-only lane-a",
        f"env GIT_DIR={pr}/.git git merge --ff-only lane-a",
    ]:
        for cwd in (world.empty, world.pr, world.main, world.lane):
            assert not _denied(command, cwd), f"{command!r} from {cwd.name}"


def test_r2b7_a_literal_lane_git_dir_is_allowed(world):
    gitdir = world.main / ".git" / "worktrees" / world.lane.name
    for command in [
        f"git --git-dir={gitdir} merge --ff-only lane-b",
        f"GIT_DIR={gitdir} git merge --ff-only lane-b",
        f"GIT_DIR={gitdir} GIT_WORK_TREE={world.lane} git merge --ff-only lane-b",
    ]:
        for cwd in (world.empty, world.pr, world.main, world.lane):
            assert not _denied(command, cwd), f"{command!r} from {cwd.name}"


def test_r2b7_a_literal_lane_git_dir_whose_head_is_the_base_is_the_main_tree(world):
    gitdir = world.main / ".git" / "worktrees" / world.lane.name
    _git(world.lane, "symbolic-ref", "HEAD", f"refs/heads/{BASE}")
    assert _denied(f"git --git-dir={gitdir} merge --ff-only lane-b", world.empty)
    assert _denied(f"GIT_DIR={gitdir} git merge --ff-only lane-b", world.pr)


def test_r2b7_a_missing_or_expanded_git_dir_still_reads_the_cwd_as_the_main_tree(world):
    assert _denied(f"git --git-dir={world.empty}/nope merge --ff-only lane-a", world.main)
    assert _denied("git --git-dir=$G merge --ff-only lane-a", world.main)
    assert _denied("GIT_DIR=$G git merge --ff-only lane-a", world.main)
    assert _denied(f"git --work-tree={world.main} merge --ff-only lane-a", world.lane)
    assert not _denied("git --git-dir=$G merge --ff-only lane-a", world.pr)
    assert not _denied(f"git --git-dir={world.main}/.git log", world.pr)


# --- B8. The base branch moved through a symbolic ref, or a HEAD re-pointed earlier on the line. ----------------


@pytest.mark.parametrize(
    "command",
    [
        f"git symbolic-ref refs/heads/al refs/heads/{BASE}",
        f"git symbolic-ref -m why refs/heads/al refs/heads/{BASE}",
        f"git symbolic-ref refs/heads/al refs/heads/{BASE.upper()}",
        f"git symbolic-ref -- refs/heads/al refs/heads/{BASE}",
        f"git symbolic-ref refs/lane/mark refs/heads/{BASE}",
        "git symbolic-ref refs/heads/al $T",
        f"git symbolic-ref refs/heads/al refs/heads/{{{BASE},x}}",
    ],
)
def test_r2b8_pointing_any_ref_at_the_base_branch_is_denied_in_every_tree(world, command):
    assert _denied(command, world.main), command
    assert _denied(command, world.lane), command
    assert _denied(f"git -C {world.lane_b} {command[4:]}", world.empty), command
    assert not _denied(command, world.pr), command


def test_r2b8_the_symbolic_ref_then_update_ref_pair_is_denied(world):
    pair = (
        f"git symbolic-ref refs/heads/al refs/heads/{BASE} && git update-ref refs/heads/al lane-a"
    )
    assert _denied(pair, world.main)
    pair_c = pair.replace("git ", f"git -C {world.lane_b} ")
    assert _denied(pair_c, world.empty)


def test_r2b8_symbolic_refs_to_other_branches_and_reads_stay_allowed(world):
    assert not _denied("git symbolic-ref refs/heads/al refs/heads/lane-a", world.main)
    assert not _denied("git symbolic-ref refs/heads/al refs/heads/lane-a", world.lane)
    assert not _denied("git symbolic-ref HEAD refs/heads/lane-a", world.lane)
    assert not _denied("git symbolic-ref refs/heads/al", world.main)
    assert not _denied("git symbolic-ref -q refs/heads/al", world.lane)
    assert not _denied("git symbolic-ref -d refs/heads/al", world.lane)
    assert not _denied("git symbolic-ref --short HEAD", world.main)


def _r2b8_alias(world, name: str = "al", target: str | None = None) -> None:
    """A symbolic ref made with real git (as if by an earlier call): refs/heads/<name> -> the target."""
    _git(world.main, "symbolic-ref", f"refs/heads/{name}", target or f"refs/heads/{BASE}")


def test_r2b8_update_ref_of_a_symbolic_ref_to_the_base_is_denied(world):
    _r2b8_alias(world)
    _r2b8_alias(world, "al2", "refs/heads/al")
    for ref in ("refs/heads/al", "refs/heads/al2"):
        command = f"git update-ref {ref} lane-a"
        assert _denied(command, world.main), command
        assert _denied(command, world.lane), command
        assert _denied(f"git -C {world.lane_b} update-ref {ref} lane-a", world.empty), command
        assert _denied(f"git -C {world.lane_b} update-ref -d {ref}", world.empty), command
        assert _denied(f"git -C {world.lane_b} update-ref -m why {ref} lane-a", world.pr), command


def test_r2b8_update_ref_no_deref_and_other_refs_stay_allowed(world):
    _r2b8_alias(world)
    _r2b8_alias(world, "to-lane", "refs/heads/lane-a")
    for command in [
        "git update-ref --no-deref refs/heads/al lane-a",
        "git update-ref refs/heads/lane-a HEAD",
        "git update-ref refs/heads/never-made HEAD",
        "git update-ref refs/heads/to-lane HEAD",
        "git update-ref refs/lane/mark HEAD",
    ]:
        assert not _denied(command, world.lane), command


def test_r2b8_update_ref_of_a_symbolic_ref_is_allowed_in_a_pr_mode_repo(world):
    _git(world.pr, "symbolic-ref", "refs/heads/al", f"refs/heads/{BASE}")
    assert not _denied("git update-ref refs/heads/al HEAD", world.pr)
    assert not _denied("git update-ref refs/heads/al HEAD", world.pr_lane)


def test_r2b8_a_head_pointed_on_the_same_line_taints_the_later_commands(world):
    for pointing in [
        "git -C {L} symbolic-ref HEAD refs/heads/al",
        "git -C {L} symbolic-ref HEAD refs/heads/other",
        "git -C {L} symbolic-ref -m why HEAD refs/heads/lane-b",
    ]:
        command = (
            pointing.format(L=world.lane_b) + f" && git -C {world.lane_b} merge --ff-only lane-a"
        )
        for cwd in (world.empty, world.main, world.lane_b):
            assert _denied(command, cwd), f"{command!r} from {cwd.name}"
        in_pr = command.replace(str(world.lane_b), str(world.pr_lane))
        assert not _denied(in_pr, world.pr), in_pr


def test_r2b8_the_full_alias_chain_in_one_line_is_denied(world):
    chain = (
        f"git -C {world.lane_b} symbolic-ref refs/heads/al refs/heads/{BASE} && "
        f"git -C {world.lane_b} symbolic-ref HEAD refs/heads/al && "
        f"git -C {world.lane_b} merge --ff-only lane-a"
    )
    assert _denied(chain, world.empty)
    assert _denied(chain, world.main)


def test_r2b8_a_lane_may_still_point_its_own_head_and_merge_in_a_separate_call(world):
    assert not _denied("git symbolic-ref HEAD refs/heads/lane-a", world.lane)
    assert not _denied("git merge --ff-only lane-b", world.lane)
    assert not _denied(f"git -C {world.lane} merge --ff-only lane-b", world.main)
    assert not _denied(f"git -C {world.lane} symbolic-ref HEAD refs/heads/lane-a", world.main)
    assert not _denied("git update-ref refs/heads/lane-a lane-b", world.lane)


# --- B-4.3-r3-3. Polarity A: a whitespace argument is walked as a command ONLY for a program that runs its ----
# --- arguments (a closed runner list); a data carrier that merely holds the text is never walked. -----------

_R3_DATA_CARRIERS = [
    "gh issue create --title t --body 'git merge notes'",
    "gh issue comment 12 --body 'git pull is denied in the main tree'",
    "gh pr create --title 'git merge lane-a' --body 'git merge lane-a'",
    "curl -d 'git merge x' https://example.invalid",
    "curl -X POST -H 'Content-Type: text/plain' --data 'git merge lane-a' https://example.invalid",
    "jq -n '\"git merge x\"'",
    "jq '.title' <<< 'git merge x'",
    "echo 'git merge x'",
    "printf '%s\\n' 'git merge x'",
    "python3 scripts/gh_issue.py comment 1 --body 'git merge lane-a'",
    "python3 scripts/gh_issue.py create --title 'git merge' --body 'git pull then git merge'",
    "ssh host git pull",
    "ssh host 'git merge lane-a'",
    "ssh -o BatchMode=yes host git merge lane-a",
    "scp 'git merge x' host:/tmp/",
    "sed -n 's/git merge/x/p' notes.txt",
    "awk '{print \"git merge x\"}' notes.txt",
    # a program the gate has never heard of: its quoted text is data (polarity A, not a data-carrier list)
    "somecli --message 'git merge notes'",
    "python3 scripts/tool.py 'git pull'",
]


@pytest.mark.parametrize("command", _R3_DATA_CARRIERS)
def test_r3_3_a_data_carrier_holding_a_landing_command_text_is_allowed_in_main(world, command):
    assert not _denied(command, world.main), command
    assert not _denied(command, world.lane), command
    assert not _denied(command, world.pr), command


def _r3_runner_forms(tail: str) -> list[str]:
    """A command line `tail` ("git merge --ff-only lane-a", "git -C <lane> merge ...") behind each runner."""
    return [
        f"watch '{tail}'",
        f'watch "{tail}"',
        f"watch -n 1 '{tail}'",
        f"watch -n 1 {tail}",
        f"caffeinate {tail}",
        f"caffeinate -i {tail}",
        f"script -c '{tail}' /dev/null",
        f"script -q /dev/null {tail}",
        f"flock /tmp/x.lock {tail}",
        f"flock -c '{tail}' /tmp/x.lock",
        f"chronic {tail}",
        f"parallel {tail} ::: a b",
        f"parallel '{tail}' ::: a b",
        f"ls | entr {tail}",
        f"ls | entr -s '{tail}'",
        f"sudo watch '{tail}'",
        f"/usr/bin/caffeinate -i /usr/bin/git {tail[4:]}",
    ]


@pytest.mark.parametrize("command", _r3_runner_forms("git merge --ff-only lane-a"))
def test_r3_3_a_runner_program_still_hides_nothing_in_main(world, command):
    assert _denied(command, world.main), command
    assert not _denied(command, world.pr), command


def test_r3_3_a_runner_with_a_wrapped_cd_chain_is_walked_in_main(world):
    for command in [
        "watch 'cd . && git merge --ff-only lane-a'",
        "script -c 'git status; git merge --ff-only lane-a' /dev/null",
        "flock /tmp/x.lock -c 'git pull'",
    ]:
        assert _denied(command, world.main), command
        assert not _denied(command, world.pr), command


@pytest.mark.parametrize("command", _r3_runner_forms("git merge --ff-only lane-b"))
def test_r3_3_a_runner_in_a_lane_stays_allowed(world, command):
    assert not _denied(command, world.lane), command


def test_r3_3_a_runner_aimed_at_a_lane_with_dash_C_stays_allowed_from_main(world):
    for command in _r3_runner_forms(f"git -C {world.lane} merge --ff-only lane-b"):
        assert not _denied(command, world.main), command


def test_r3_3_a_runner_that_only_prints_or_reads_is_allowed_in_main(world):
    for command in [
        "watch 'git status'",
        "caffeinate git log -1",
        "flock /tmp/x.lock git fetch origin",
        "script -c 'git diff' /dev/null",
        "watch 'echo git merge x'",
    ]:
        assert not _denied(command, world.main), command


# --- c. A landing verb behind a program word that holds no literal `git`, through the REAL hook entry. -----------
#
# #nnnn cycle 2, round 2, B1. The door reads such a word (`_has_expansion(toks[0]) and _has_verb(raw_text)`), but the
# shell pre-filter `bash_gate.sh` handed a payload to python only when it held a literal `git` (or `sh -c` ...): `G=gi;
# ${G}t merge x` never reached the door. The pre-filter's BUILT-WORD arm now sends a `$` or a backtick with a landing verb
# to the dispatcher; these tests pipe the payload through the real `bash_gate.sh` and the real dispatcher.

_LANDING_WITHOUT_LITERAL_GIT = [
    "G=gi; ${G}t merge feature",
    "$G merge feature",
    "gi${x}t merge feature",
    "gi$(:)t merge feature",
    "g`:`it merge feature",
    "$(echo gi)t merge feature",
    "{gi${x}t,merge,feature}",
    "gi$(:)$(:)t merge feature",
    "$(echo g)$(echo it) merge feature",
    "`echo g``echo it` merge feature",
    "$G pull origin main",
    "$G revert -m 1 HEAD",
    "$G read-tree -u HEAD",
    f"$G update-ref refs/heads/{BASE} HEAD",
    "$G commit-tree T",
    "$G symbolic-ref HEAD refs/heads/x",
    "$G cherry-pick abc",
    "$G am p.patch",
    "$G me''rge feature",
    "bash -c '$G merge feature'",
    "eval 'gi${x}t merge feature'",
]


def _entry_output(tmp_path, command, cwd):
    """The stdout of the real bash_gate.sh (real dispatcher, enforcing) for `command` run in `cwd`."""
    home = tmp_path / "entry_home"
    claude = home / ".claude"
    claude.mkdir(parents=True, exist_ok=True)
    (claude / ".enforce").write_text("")
    if not (claude / "hooks").exists():
        os.symlink(ptb._HOOKS_DIR, claude / "hooks")
    payload = {
        "session_id": "s1",
        "transcript_path": "/home/u/.claude/projects/-x/s1.jsonl",
        "cwd": str(cwd),
        "hook_event_name": "PreToolUse",
        "tool_name": "Bash",
        "tool_input": {"command": command},
    }
    env = {k: v for k, v in os.environ.items() if not k.startswith("CSA_") and k not in ("HOME", "GIT_DIR")}
    env["HOME"] = str(home)
    proc = subprocess.run(
        ["bash", os.path.join(ptb._HOOKS_DIR, "bash_gate.sh")],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        timeout=60,
        cwd=str(cwd),
        env=env,
    )
    assert proc.returncode == 0, proc.stderr
    return proc.stdout


@pytest.mark.parametrize("command", _LANDING_WITHOUT_LITERAL_GIT)
def test_the_real_hook_entry_denies_a_landing_verb_behind_a_word_with_no_literal_git(repo, tmp_path, command):
    main, _lane = repo
    out = _entry_output(tmp_path, command, main)
    assert _decision_of(out) == "deny", command
    assert DOOR_MSG in out or CONTINUE_MSG in out, (command, out)


@pytest.mark.parametrize("command", ["G=gi; ${G}t merge feature", "$G pull origin main", "$G cherry-pick abc"])
def test_the_real_hook_entry_reads_a_built_landing_word_in_a_lane_as_unprovable(repo, tmp_path, command):
    _main, lane = repo
    assert _decision_of(_entry_output(tmp_path, command, lane)) == "deny", command


def test_the_real_hook_entry_allows_a_built_word_with_no_landing_verb(repo, tmp_path):
    main, _lane = repo
    assert _entry_output(tmp_path, "echo $HOME", main).strip() == ""


# CAR-22 (coordinator ruling on the C5 by-path run): these four built-word rows are still never denied (the land door
# stays silent: no deny, no DOOR_MSG, no CONTINUE_MSG), but gate 7's protected-target check now asks on them, because
# their program or git subcommand word is one the shell builds (plan 5b D-7, R-NONLIT). An over-ask, listed among the
# PR's known limits. Each asserts that exact ask and nothing else.
_BUILT_WORD_PROTECTED_TARGET_ASKS = ["$G status", "gi${x}t log --oneline", "$PY script.py", "G=gi; ${G}t diff HEAD"]


@pytest.mark.parametrize("command", _BUILT_WORD_PROTECTED_TARGET_ASKS)
def test_the_real_hook_entry_gives_only_gate_7s_ask_for_a_built_word_with_no_landing_verb(repo, tmp_path, command):
    main, _lane = repo
    out = _entry_output(tmp_path, command, main).strip()
    assert DOOR_MSG not in out and CONTINUE_MSG not in out, out
    lines = out.splitlines()
    assert len(lines) == 1, out
    hso = json.loads(lines[0])["hookSpecificOutput"]
    assert hso["permissionDecision"] == "ask", out
    assert hso["permissionDecisionReason"] == oag.message_for(oag.PT_PREFIX + oag.R_NONLIT), out


# ===========================================================================
# GH #nnnn: the `$'...'` decoder follows bash, is total, and never drops the valid escapes beside a bash-only one.
#
# `@` stands for a backslash in the bodies below, so the source never holds a `\M` or a bare `\x` for a tool to read.
# ===========================================================================


def _bs(text):
    """`@` is a backslash; `{AT}` is a literal `@`."""
    return text.replace("@", "\\").replace("{AT}", "@")


# A bash-only escape: bash accepts it (as a literal, or as a code point), Python's `unicode_escape` codec warns on it or
# raises on it. The old decoder fell back to the RAW body on a raise, which dropped the valid `@155` beside it.
_BASH_ONLY_ESCAPES = ["@x", "@u", "@U", "@N{nope}", "@M", "@M-a", "@$", "@c", "@8", "@z", "@x@u"]


@pytest.mark.parametrize("escape", _BASH_ONLY_ESCAPES)
@pytest.mark.parametrize(
    "shape",
    [
        "eval $'git @155erge {esc} lane-a'",
        "bash -c $'git @155erge {esc} lane-a'",
        "echo $'git @155erge {esc}' | sh",
        "eval $'git {esc}x @160ull origin main'",  # an `x` after the escape: `\\c<space>` would be a NUL and end the string
        "eval $'git @155erge lane-a{esc}'",
    ],
)
def test_gh7995_a_landing_verb_beside_a_bash_only_escape_is_still_denied_in_main(repo, shape, escape):
    # About half of these rows also pass on the old decoder (an escape Python's codec accepts): they pin the class.
    """`eval $'git \\155erge \\x'` runs `git merge \\x`: the valid octal escape must still decode when the body also
    holds an escape bash keeps literally."""
    main, _lane = repo
    command = _bs(shape.format(esc=escape))
    assert _denied(command, main), command


@pytest.mark.parametrize("escape", _BASH_ONLY_ESCAPES)
def test_gh7995_a_non_landing_verb_beside_a_bash_only_escape_stays_allowed(repo, escape):
    main, _lane = repo
    command = _bs(f"eval $'git @163tatus {escape} lane-a'")
    assert not _denied(command, main), command


_ANSI_C_TABLE = [
    # the simple escapes, one class at a time, then all together
    ("@a", b"\x07"),
    ("@b", b"\x08"),
    ("@e", b"\x1b"),
    ("@E", b"\x1b"),
    ("@f", b"\x0c"),
    ("@n", b"\n"),
    ("@r", b"\r"),
    ("@t", b"\t"),
    ("@v", b"\x0b"),
    ("@@", b"\\"),
    ("@'", b"'"),
    ('@"', b'"'),
    ("@?", b"?"),
    ("@a@b@e@E@f@n@r@t@v@@@'@\"@?", b"\x07\x08\x1b\x1b\x0c\n\r\t\x0b\\'\"?"),
    # octal: 1 to 3 digits, masked to a byte
    ("@155erge", b"merge"),
    ("@1", b"\x01"),
    ("@18", b"\x018"),
    ("@0", b""),  # a NUL ends the string
    ("@101", b"A"),
    ("@1011", b"A1"),
    ("@377", b"\xff"),
    ("@400", b""),
    ("@x0", b""),
    ("@c@", b"\x1c"),
    ("mer@0zz", b"mer"),
    ("mer@x00zz", b"mer"),
    ("mer@400zz", b"mer"),
    ("mer@c{AT}zz", b"mer"),
    ("mer@c zz", b"mer"),
    ("mer@000A", b"mer"),
    ("mer@0zz@0yy", b"mer"),  # the FIRST NUL ends it
    ("mer@x41@0yy", b"merA"),
    ("mer@u0000zz", b"mer"),
    ("@777", b"\xff"),
    ("@8", b"\\8"),
    ("@9", b"\\9"),
    # hex byte: 1 to 2 digits; none keeps the escape literally
    ("@x41", b"A"),
    ("@x41g", b"Ag"),
    ("@x414", b"A4"),
    ("@x4", b"\x04"),
    ("@x4g", b"\x04g"),
    ("@xFf", b"\xff"),
    ("@x", b"\\x"),
    ("@xg", b"\\xg"),
    ("@x@x41", b"\\xA"),
    # \u: 1 to 4 hex digits, a code point as UTF-8
    ("@u006d", b"m"),
    ("@u6d", b"m"),
    ("@u0041g", b"Ag"),
    ("@u00e9", b"\xc3\xa9"),
    ("@u12345", chr(0x1234).encode() + b"5"),
    ("@u", b"\\u"),
    ("@ug", b"\\ug"),
    # \U: 1 to 8 hex digits
    ("@U0000006d", b"m"),
    ("@U0000006d4", b"m4"),
    ("@U6d", b"m"),
    ("@U0001F600", b"\xf0\x9f\x98\x80"),
    ("@U00110000", b""),  # past Unicode: nothing
    ("@UFFFFFFFF", b""),
    ("m@U00110000e", b"me"),
    ("@U", b"\\U"),
    # \cX: the control character; \c at the end keeps the backslash
    ("@cA", b"\x01"),
    ("@ca", b"\x01"),
    ("@cM", b"\r"),
    ("@c[", b"\x1b"),
    ("@c1", b"\x11"),
    ("@c ", b""),  # `\c<space>` is a NUL, which ends the string
    ("@c\u00e9", b"\x09"),  # a non-ASCII X masks the code point (bash masks its first byte); no verb letter either way
    ("@c@", b"\x1c"),
    ("@c?", b"\x7f"),
    ("@c@x41", b"\x1cx41"),
    ("@c@@155erge", b"\x1cmerge"),
    ("@c", b"\\"),
    ("a@c", b"a\\"),
    # an unknown escape is kept literally, backslash included
    ("@M", b"\\M"),
    ("@M-a", b"\\M-a"),
    ("@C-a", b"\\C-a"),
    ("@$", b"\\$"),
    ("@z", b"\\z"),
    ("@N{LATIN SMALL LETTER M}", b"\\N{LATIN SMALL LETTER M}"),
    ("a@\nb", b"a\\\nb"),
    ("@155erge@\n", b"merge\\\n"),
    # a lone trailing backslash
    ("x@", b"x\\"),
    ("@", b"\\"),
    # plain and non-ASCII text, and the empty body
    ("", b""),
    ("merge", b"merge"),
    ("café", "café".encode()),
    ("日本語", "日本語".encode()),
    ("é@155erge", "é".encode() + b"merge"),
    # valid and bash-only escapes in one body
    ("@155erge@M", b"merge\\M"),
    ("@155erge@x", b"merge\\x"),
    ("@155@Merge", b"m\\Merge"),
]


@pytest.mark.parametrize(("body", "expected"), _ANSI_C_TABLE)
def test_gh7995_the_ansi_c_decoder_builds_the_bytes_bash_builds(body, expected):
    import land_door_gate as ldg

    assert ldg._ansi_c_bytes(_bs(body)) == expected, body


def test_gh7995_the_ansi_c_decoder_is_total_and_never_warns():
    """No input raises or warns, including a lone surrogate and a code point past the Unicode range."""
    import land_door_gate as ldg

    alphabet = ["@", "x", "u", "U", "c", "M", "N", "{", "0", "8", "f", "'", '"', "é", chr(0xD800), chr(0x10FFFF)]
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        for n in range(0, 5):
            for combo in itertools.product(alphabet, repeat=n):
                body = _bs("".join(combo))
                assert isinstance(ldg._ansi_c_bytes(body), bytes)
        for body in [_bs("@UFFFFFFFF"), _bs("@u" + "D800"), chr(0xD800), _bs("@c") + chr(0xD800), "é" * 50]:
            ldg._ansi_c_bytes(body)


def test_gh7995_dequote_reads_the_valid_escapes_beside_a_bash_only_one():
    import land_door_gate as ldg

    with warnings.catch_warnings():
        warnings.simplefilter("error")
        assert ldg._dequote(_bs("eval $'git @155erge @x lane-a'")) == "eval git merge x lane-a"
        assert ldg._dequote(_bs("eval $'git @155erge @M lane-a'")) == "eval git merge M lane-a"
        assert ldg._dequote(_bs("git $'@155erge@c'")) == "git merge"  # bash 3.2 reads `merge@`; this reads the verb


_BASH = shutil.which("bash") or ("/bin/bash" if os.path.exists("/bin/bash") else None)


def _bash_major():
    out = subprocess.run([_BASH, "-c", "echo $BASH_VERSINFO"], capture_output=True, text=True, timeout=15)
    return int(out.stdout.strip() or 0)


# Samples where bash 3.2 and bash 5 agree and the body holds no NUL (bash ends the word at one; the decoder keeps going).
_BASH_AGREED = [
    "@a@b@e@E@f@n@r@t@v@@@'@\"@?",
    "@155erge",
    "@1",
    "@18",
    "@777",
    "@x41g",
    "@x414",
    "@x4",
    "@x",
    "@xg",
    "@cA",
    "@ca",
    "@cM",
    "@c[",
    "@c1",
    "@M",
    "@M-a",
    "@C-a",
    "@$",
    "@8",
    "@z",
    "@N{x}",
    "a@\nb",
    "mer@0zz",
    "mer@c{AT}zz",
    "mer@400zz",
    "mer@x0zz",
    "@155erge@M",
    "@155erge@x",
    "@155@Merge",
    "café@155erge",
]
# \u and \U exist from bash 4.2: the decoder follows them (it denies more), so compare only against a bash that has them.
_BASH_4_2_UP = ["@u006d", "@u6d", "@u00e9", "@U0000006d", "@U0001F600", "@u", "@U"]


@pytest.mark.skipif(_BASH is None, reason="no bash on this machine")
@pytest.mark.parametrize("body", _BASH_AGREED + _BASH_4_2_UP)
def test_gh7995_the_ansi_c_decoder_matches_the_bash_on_this_machine(body):
    import land_door_gate as ldg

    if body in _BASH_4_2_UP and _bash_major() < 5:
        pytest.skip("this bash predates \\u and \\U")
    real = subprocess.run(
        [_BASH, "-c", "printf %s $'" + _bs(body) + "'"], capture_output=True, timeout=15, env={"LC_ALL": "en_US.UTF-8"}
    )
    assert real.returncode == 0, real.stderr
    assert ldg._ansi_c_bytes(_bs(body)) == real.stdout, body


@pytest.mark.parametrize(
    "shape",
    [
        "eval $'git @155erge @\n lane-a'",
        "bash -c $'git @155erge @\n lane-a'",
        "eval $'git @155erge @\n@\n lane-a'",
        "echo $'git @160ull @\n origin main' | sh",
    ],
)
def test_gh7995_a_backslash_newline_inside_an_ansi_c_string_does_not_hide_the_verb(repo, shape):
    """In `$'...'` a backslash-newline is kept as those two characters (not a line continuation), and the string is
    still one `$'...'` word, so the octal escape beside it must decode."""
    main, _lane = repo
    command = _bs(shape)
    assert _denied(command, main), command


def test_gh7995_a_backslash_newline_ansi_c_string_with_no_landing_verb_stays_allowed(repo):
    main, _lane = repo
    assert not _denied(_bs("eval $'git @163tatus @\n lane-a'"), main)


# --- GH #nnnn round 2. B1: a literal `$'` earlier on the line steals the real string's opening quote. ------------

_B1_SHAPES = [
    "echo '$' ; eval $'git @155erge @x lane-a'",
    "echo \"$'\" ; eval $'git @155erge @x lane-a'",
    "echo '$' && bash -c $'git @155erge @x lane-a'",
    "echo '$' ; echo $'git @155erge @x' | sh",
    "echo \"$'\" ; echo $'git @155erge @x' | sh",
    "echo '$' '$' ; eval $'git @155erge @M lane-a'",
    "echo '$' ; eval $'@147it' $'@155erge' lane-a",
]


@pytest.mark.parametrize("shape", _B1_SHAPES)
def test_gh7995_r2_a_literal_dollar_quote_earlier_on_the_line_does_not_hide_the_real_ansi_c_string(repo, shape):
    main, _lane = repo
    assert _denied(_bs(shape), main), shape


@pytest.mark.parametrize(
    "shape",
    [
        "echo '$' ; eval $'git @163tatus @x lane-a'",
        "echo \"$'\" ; bash -c $'git @163tatus @x lane-a'",
        "echo '$' ; echo $'git @154og @x' | sh",
    ],
)
def test_gh7995_r2_a_literal_dollar_quote_with_no_landing_verb_stays_allowed(repo, shape):
    main, _lane = repo
    assert not _denied(_bs(shape), main), shape


def test_gh7995_r2_reading_from_every_dollar_quote_start_is_linear():
    """Many `$'` starts, with and without a closing quote, cost one pass: the time grows about 4x for 4x the input."""
    import time

    import land_door_gate as ldg

    def cost(build, n):
        text = build(n)
        started = time.perf_counter()
        ldg._has_verb(text)
        ldg._names_landing(text)
        return time.perf_counter() - started

    builds = [
        lambda n: "$'" * n,
        lambda n: "echo '$' ; " + "$'a' " * n,
        lambda n: "$'" + "a" * n,
        lambda n: "\\$'" * n,
        lambda n: "$'\\'" * n,
    ]
    for build in builds:
        small = max(cost(build, 5_000), 0.002)
        large = cost(build, 20_000)
        assert large < small * 12 + 0.2, (large, small)
    assert cost(builds[0], 100_000) < 3.0


# --- GH #nnnn round 2. B2: a NUL ends the `$'...'` string and the rest of the WORD still joins on. ---------------

_NUL_ESCAPES = ["@0", "@0zz", "@c{AT}", "@400", "@x0", "@x00", "@000A", "@c "]


@pytest.mark.parametrize("nul", _NUL_ESCAPES)
@pytest.mark.parametrize(
    "shape",
    [
        "eval $'git mer{nul}'ge lane-a",
        "bash -c $'git mer{nul}'ge",
        "echo $'git mer{nul}'ge | sh",
        "eval $'git mer{nul}''ge' lane-a",
    ],
)
def test_gh7995_r2_a_nul_in_an_ansi_c_string_ends_it_and_the_word_still_joins_on(repo, shape, nul):
    """Bash 3.2 runs `git merge lane-a` for each of these; keeping the bytes after the NUL spliced junk into the verb."""
    main, _lane = repo
    assert _denied(_bs(shape.format(nul=nul)), main), (shape, nul)


def test_gh7995_r2_a_second_nul_does_not_change_where_the_string_ends(repo):
    main, _lane = repo
    assert _denied(_bs("eval $'git mer@0zz@0yy'ge lane-a"), main)


def test_gh7995_r2_both_backstops_read_from_every_dollar_quote_start():
    """Unit rows for the two readers, so each is pinned on its own and not only through the dispatcher."""
    import land_door_gate as ldg

    for text in [_bs("echo '$' ; eval $'git @155erge @x lane-a'"), _bs("echo \"$'\" ; echo $'git @155erge @x' | sh")]:
        assert ldg._has_verb(text), text
        assert ldg._names_landing(text), text
    for text in [_bs("echo '$' ; eval $'git @163tatus @x lane-a'"), _bs("echo '$' ; echo $'@147it' log")]:
        assert not ldg._has_verb(text), text
        assert not ldg._names_landing(text), text


def test_gh7995_r2_a_nul_with_no_landing_verb_stays_allowed(repo):
    main, _lane = repo
    assert not _denied(_bs("eval $'git sta@0'tus lane-a"), main)


# --- GH #nnnn round 3. The gate takes the UNION of the bash 3.2, bash 5 and zsh readings (the Bash tool's shell is zsh). --

_ZSH_BIN = "/bin/zsh" if os.path.exists("/bin/zsh") else shutil.which("zsh")


def _shell_for(name):
    """The shell binary a row names, or a skip: `zsh`, or `bash3` (needs bash 3.x, the macOS /bin/bash)."""
    if name == "zsh":
        if _ZSH_BIN is None:
            pytest.skip("no zsh on this machine")
        return _ZSH_BIN
    if _BASH is None:
        pytest.skip("no bash on this machine")
    if _bash_major() != 3:
        pytest.skip("this bash is not 3.x")
    return _BASH


def _run_with_stub_git(command, shell, tmp_path):
    """Run `command` in `shell` with a `git` that only prints `RAN <args>`: shows which git verb the shell would run."""
    stub_dir = tmp_path / "stubbin"
    stub_dir.mkdir(exist_ok=True)
    stub = stub_dir / "git"
    stub.write_text('#!/bin/sh\necho "RAN $*"\n')
    stub.chmod(0o755)
    env = {"PATH": f"{stub_dir}:/usr/bin:/bin", "HOME": str(tmp_path), "LC_ALL": "en_US.UTF-8"}
    out = subprocess.run(
        [shell, "-c", command], capture_output=True, cwd=tmp_path, env=env, timeout=15
    )
    return out.stdout.decode("utf-8", "replace")


# (command, the shell that runs the verb, the verb it runs). `@` is a backslash.
_R3_B1_ROWS = [
    ("echo '$' ; eval $'git @155er@0'ge lane-a", "bash3", "merge"),
    ("echo '$' ; eval $'@M; git @155e'rge lane-a", "bash3", "merge"),
    ("echo '$' ; eval $'git mer@0'ge lane-a", "bash3", "merge"),
    ("echo '$' ; bash -c $'git mer@0'ge", "bash3", "merge"),
    ("echo '$' ; echo $'git mer@0'ge | sh", "bash3", "merge"),
]
_R3_B2_ZSH_NUL_ROWS = [
    ("eval $'@0; git @155erge lane-a'", "zsh", "merge"),
    ("eval $'@x00; git @155erge lane-a'", "zsh", "merge"),
    ("eval $'@c{AT}; git @155erge lane-a'", "zsh", "merge"),
    ("eval $'@0\ngit @155erge lane-a'", "zsh", "merge"),
    # An external `zsh -c` cannot be handed a NUL (exec argv ends at it), so no shell runs this one; the gate reads it the
    # way it reads the `eval` form above, which is the over-read the reviewer asked for.
    ("zsh -c $'@0; git @155erge lane-a'", None, "merge"),
]
_R3_B2_BASH_3_2_U0000_ROWS = [
    ("eval $'@u0000; git @155erge lane-a'", "bash3", "merge"),
    ("eval $'@U00000000; git @155erge lane-a'", "bash3", "merge"),
    ("bash -c $'@u0000; git @155erge lane-a'", "bash3", "merge"),
    ("echo $'@u0000; git @155erge lane-a' | sh", "bash3", "merge"),
    (
        "eval $'@u0000; git @155erge lane-a'",
        "zsh",
        "merge",
    ),  # zsh reads it as a NUL and keeps the rest
    ("eval $'@U00000000; git @155erge lane-a'", "zsh", "merge"),
]
_R3_B3_ZSH_C_ROWS = [
    ("eval $'git @c@150erry-pick lane-a'", "zsh", "cherry-pick"),
    ("eval $'git @c@157mmit-tree HEAD^{tree}'", "zsh", "commit-tree"),
]
_R3_DENY_ROWS = _R3_B1_ROWS + _R3_B2_ZSH_NUL_ROWS + _R3_B2_BASH_3_2_U0000_ROWS + _R3_B3_ZSH_C_ROWS


@pytest.mark.parametrize(("command", "shell", "verb"), _R3_DENY_ROWS)
def test_gh7995_r3_a_landing_verb_the_named_shell_runs_is_denied_in_main(
    repo, command, shell, verb
):
    main, _lane = repo
    assert _denied(_bs(command), main), (command, shell)


@pytest.mark.parametrize(("command", "shell", "verb"), _R3_DENY_ROWS)
def test_gh7995_r3_the_named_shell_really_runs_the_verb_the_row_claims(
    tmp_path, command, shell, verb
):
    """The premise of every deny row above, checked on this machine: a `git` that only prints its arguments is run
    with the verb in that shell (the row is skipped when the machine lacks that shell)."""
    if shell is None:
        pytest.skip("no shell runs this command (a NUL cannot reach an external program's argv)")
    out = _run_with_stub_git(_bs(command), _shell_for(shell), tmp_path)
    assert f"RAN {verb}" in out, (command, shell, out)


def test_gh7995_r3_one_deny_row_per_blocker_exists():
    """The row groups the coordinator asked for are all non-empty (a refactor of this table must not empty one)."""
    for rows in (_R3_B1_ROWS, _R3_B2_ZSH_NUL_ROWS, _R3_B2_BASH_3_2_U0000_ROWS, _R3_B3_ZSH_C_ROWS):
        assert rows
    assert len(_R3_B1_ROWS) == 5 and len(_R3_B2_ZSH_NUL_ROWS) + len(_R3_B2_BASH_3_2_U0000_ROWS) >= 9
    assert len(_R3_B3_ZSH_C_ROWS) == 2


# One unit row for each reading that no other reading names, so dropping that reading alone fails a test. They call the two
# backstops directly: the dispatcher's own line splitter does not reach a command after an apostrophe in a comment
# (`: # it's` then `eval $'...'`), which is a separate gap (see the notes in BUILD.md, not this change). `shell` says which
# shell runs the verb the row names, None for an over-read no shell runs.
_R3_READING_ROWS = [
    # (text, the reading that alone names the verb, shell, verb)
    ("echo '$' ; eval $'git mer@0'ge lane-a", "quote-aware pairing, bash", "bash3", "merge"),
    (
        "echo '$' ; eval $'git @c@150erry'-pick lane-a",
        "quote-aware pairing, zsh",
        "zsh",
        "cherry-pick",
    ),
    ("echo '$' ; : # it's\neval $'@0; git @155erge lane-a'", "every start, zsh", "zsh", "merge"),
    (
        "echo '$' ; : # it's\neval $'git @c@150erry-pick lane-a'",
        "every start, zsh",
        "zsh",
        "cherry-pick",
    ),
    (
        ": # it's\necho '$' ; eval $'git @155erge@c' lane-a",
        "every start, bash (over-read of a trailing `@c`)",
        None,
        "merge",
    ),
]


@pytest.mark.parametrize(("text", "reading", "shell", "verb"), _R3_READING_ROWS)
def test_gh7995_r3_each_reading_names_a_verb_no_other_reading_names(text, reading, shell, verb):
    import land_door_gate as ldg

    assert ldg._has_verb(_bs(text)), reading
    assert ldg._names_landing(_bs(text)), reading


@pytest.mark.parametrize(
    ("text", "reading", "shell", "verb"), [r for r in _R3_READING_ROWS if r[2]]
)
def test_gh7995_r3_the_reading_rows_run_the_verb_they_claim(tmp_path, text, reading, shell, verb):
    out = _run_with_stub_git(_bs(text), _shell_for(shell), tmp_path)
    assert f"RAN {verb}" in out, (text, out)


# A NUL-ended string keeps the bash reading as well: bash ends `$'...'` at the NUL and the word continues.
@pytest.mark.parametrize(
    "command",
    [
        "eval $'git mer@0'ge lane-a",
        "eval $'git mer@0zz'ge lane-a",
        "echo '$' ; eval $'git mer@x00zz'ge lane-a",
    ],
)
def test_gh7995_r3_the_bash_nul_reading_is_kept_beside_the_zsh_one(repo, command):
    main, _lane = repo
    assert _denied(_bs(command), main), command


# zsh differs from bash on these escapes too; none may hide a verb. `eval $'<escape>; git merge lane-a'` runs the merge.
_R3_OTHER_ZSH_ESCAPES = ["@M-x", "@C-x", "@M", "@C", "@x", "@u", "@U", "@q", "@$", "@8", "@N{x}"]


@pytest.mark.parametrize("escape", _R3_OTHER_ZSH_ESCAPES)
def test_gh7995_r3_the_other_zsh_escapes_do_not_hide_a_verb(repo, escape):
    main, _lane = repo
    assert _denied(_bs(f"eval $'{escape}; git @155erge lane-a'"), main), escape
    assert _denied(_bs(f"eval $'{escape}'$'; git @155erge lane-a'"), main), escape
    assert _denied(_bs(f"echo '$' ; eval $'{escape}\ngit @155erge lane-a'"), main), escape


@pytest.mark.parametrize("escape", _R3_OTHER_ZSH_ESCAPES)
def test_gh7995_r3_the_other_zsh_escapes_beside_a_non_landing_verb_stay_allowed(repo, escape):
    main, _lane = repo
    assert not _denied(_bs(f"eval $'git @163tatus {escape} lane-a'"), main), escape
    assert not _denied(_bs(f"echo '$' ; eval $'git @154og {escape}'"), main), escape


@pytest.mark.parametrize(
    "command",
    [
        "git status",
        "git merge-base HEAD lane-a",
        "echo $'hello'",
        "git log --format=$'%H@t%s'",
        "echo $'git @163tatus'",
        "eval $'git @163tatus @c@154og'",
        "echo '$' ; echo $'hello' ; git status",
        "git commit-graph verify",
    ],
)
def test_gh7995_r3_ordinary_commands_stay_allowed(repo, command):
    main, _lane = repo
    assert not _denied(_bs(command), main), command


def test_gh7995_r3_the_gate_reads_each_dialect_of_the_line():
    """Unit rows for the reader: the union has a zsh reading and a bash reading, and each backstop uses all of it."""
    import land_door_gate as ldg

    zsh_only = _bs("echo $'git @c@150erry-pick lane-a'")  # only zsh builds `cherry-pick` from this
    assert ldg._has_verb(zsh_only)
    assert ldg._names_landing(zsh_only)
    nul_kept = _bs("echo $'@0; git @155erge'")
    assert ldg._has_verb(nul_kept) and ldg._names_landing(nul_kept)
    pairing = _bs("echo '$' ; echo $'git mer@0'ge")
    assert ldg._has_verb(pairing) and ldg._names_landing(pairing)
    allowed = _bs("echo '$' ; echo $'git @163tatus @c@154og'")
    assert not ldg._has_verb(allowed) and not ldg._names_landing(allowed)
    assert [d.name for d in ldg._ANSI_C_DIALECTS] == ["bash", "zsh"]


_ZSH_TABLE = [
    ("@c@150erry", b"cherry"),
    ("@cA", b"cA"),
    ("@c", b"c"),
    ("@c{AT}b", b"c@b"),
    ("@c?b", b"c?b"),
    ("a@0b", b"a\x00b"),
    ("@x00b", b"\x00b"),
    ("@c{AT}", b"c@"),
    ("@u0000b", b"\x00b"),
    ("@U00000000b", b"\x00b"),
    ("@155erge", b"merge"),
    ("@M-x", b"\\M-x"),
    ("@q", b"\\q"),
    ("mer@0zz@0yy", b"mer\x00zz\x00yy"),
]


@pytest.mark.parametrize(("body", "expected"), _ZSH_TABLE)
def test_gh7995_r3_the_zsh_dialect_builds_the_bytes_zsh_builds(body, expected):
    import land_door_gate as ldg

    assert ldg._ansi_c_bytes(_bs(body), ldg._ZSH) == expected, body


def test_gh7995_r3_the_default_dialect_is_still_the_bash_one():
    import land_door_gate as ldg

    assert ldg._ansi_c_bytes(_bs("mer@0zz")) == b"mer"
    assert ldg._ansi_c_bytes(_bs("@cA")) == b"\x01"
    assert ldg._ansi_c_bytes(_bs("mer@0zz"), ldg._BASH) == b"mer"
    assert ldg._ansi_c_bytes(_bs("@cA"), ldg._BASH) == b"\x01"


def test_gh7995_r3_dequote_decodes_a_body_that_holds_a_backslash_newline():
    # `_dequote` is the unquoted-text reader beside the pairing reading; a newline inside the body must not stop it.
    import land_door_gate as ldg

    assert "merge" in ldg._dequote(_bs("eval $'git @155erge @\n lane-a'"))
    assert "merge" in ldg._dequote(_bs("eval $'git @155erge\n lane-a'"))


def test_gh7995_r3_the_zsh_dialect_is_total_and_never_warns():
    import land_door_gate as ldg

    alphabet = ["@", "x", "u", "c", "M", "0", "8", "'", "é", chr(0xD800)]
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        for n in range(0, 5):
            for combo in itertools.product(alphabet, repeat=n):
                assert isinstance(ldg._ansi_c_bytes(_bs("".join(combo)), ldg._ZSH), bytes)


# Bodies whose bytes the gate builds exactly as the real shell does, in at least one dialect. `@` is a backslash.
# Not listed (the gate reads them differently, on purpose): `@c?` (bash 3.2 builds 0x1f, bash 5 0x7f), `@u`/`@U` followed
# by hex digits (bash 3.2 keeps them literal, no bash 3.2 dialect exists: see `_ansi_c_bytes`), zsh `@M-x`, `@C-x`, a bare
# `@x`/`@u`/`@U` (zsh builds a NUL, which also swallows the word it joins: `eval $'git @x@155erge'` runs no verb), a zsh
# `@M` before the end (it drops it), and `@U` past 0x10FFFF. A body ending in a backslash cannot be passed to a shell inside `$'...'`.
_R3_SHELL_BODIES = [
    "@a@b@e@E@f@n@r@t@v@@@'@\"@?",
    "@155erge",
    "@1",
    "@18",
    "@777",
    "@x41g",
    "@x414",
    "@x4",
    "@xFf",
    "@cA",
    "@ca",
    "@cM",
    "@c[",
    "@c1",
    "@c",
    "a@c",
    "@cb",
    "@c@150X",
    "@c@@155erge",
    "mer@0zz",
    "mer@x00zz",
    "mer@400zz",
    "mer@c{AT}zz",
    "mer@c zz",
    "mer@000A",
    "@0",
    "@x00",
    "@x0",
    "@400",
    "@c{AT}b",
    "café@155erge",
]
# bash 3.2 keeps `@u0000` literal (no dialect reads it: the zsh one covers the command), bash 5 and zsh build a NUL.
_R3_SHELL_BODIES_WITH_U = ["@u0000zz", "@U00000000zz", "@u006d", "@U0000006d"]
# zsh drops the backslash of an unknown escape; the gate keeps it and `_dequote` strips every backslash, so compare stripped.
_R3_ZSH_BACKSLASH_DROPPING_BODIES = ["@q", "@$", "@8", "@N{x}", "@q@155erge", "mer@c@zz"]


def _real_shell_bytes(shell, body):
    out = subprocess.run(
        [shell, "-c", "printf %s $'" + _bs(body) + "'"],
        capture_output=True,
        timeout=15,
        env={"LC_ALL": "en_US.UTF-8"},
    )
    assert out.returncode == 0, out.stderr
    return out.stdout


@pytest.mark.parametrize("shell", ["zsh", "bash"])
@pytest.mark.parametrize("body", _R3_SHELL_BODIES)
def test_gh7995_r3_the_gate_decodings_contain_what_the_real_shell_builds(shell, body):
    """The gate reads the union of its dialects, so for these bodies the bytes the real shell builds are among them.
    Skipped when the shell is absent; bash here is whatever `bash` is on PATH (3.2 on macOS)."""
    import land_door_gate as ldg

    binary = _ZSH_BIN if shell == "zsh" else _BASH
    if binary is None:
        pytest.skip(f"no {shell} on this machine")
    real = _real_shell_bytes(binary, body)
    built = {ldg._ansi_c_bytes(_bs(body), d) for d in ldg._ANSI_C_DIALECTS}
    assert real in built, (shell, body, real, built)


@pytest.mark.parametrize("shell", ["zsh", "bash"])
@pytest.mark.parametrize("body", _R3_SHELL_BODIES_WITH_U)
def test_gh7995_r3_the_gate_decodings_contain_what_a_shell_with_unicode_escapes_builds(shell, body):
    import land_door_gate as ldg

    if shell == "zsh":
        binary = _ZSH_BIN
    else:
        binary = _BASH
        if binary is not None and _bash_major() < 5:
            pytest.skip("this bash is 3.x: it keeps \\u and \\U as literal text")
    if binary is None:
        pytest.skip(f"no {shell} on this machine")
    real = _real_shell_bytes(binary, body)
    assert real in {ldg._ansi_c_bytes(_bs(body), d) for d in ldg._ANSI_C_DIALECTS}, (
        shell,
        body,
        real,
    )


@pytest.mark.skipif(_ZSH_BIN is None, reason="no zsh on this machine")
@pytest.mark.parametrize("body", _R3_ZSH_BACKSLASH_DROPPING_BODIES)
def test_gh7995_r3_zsh_dropping_a_backslash_loses_nothing_once_backslashes_are_stripped(body):
    import land_door_gate as ldg

    real = _real_shell_bytes(_ZSH_BIN, body)
    built = {ldg._ansi_c_bytes(_bs(body), d).replace(b"\\", b"") for d in ldg._ANSI_C_DIALECTS}
    assert real in built, (body, real, built)


def test_gh7995_r3_reading_every_dialect_is_still_linear():
    """About 160 KB inputs dense in `$'`, each shape under a second for both backstops."""
    import time

    import land_door_gate as ldg

    size = 160_000
    shapes = {
        "all starts": "$'" * (size // 2),
        "false start then strings": "echo '$' ; " + "$'a' " * (size // 4),
        "unterminated": "$'" + "a" * size,
        "escaped dollar": "\\$'" * (size // 3),
        "escaped quote": "$'\\'" * (size // 4),
        "nul strings": "$'\\0'" * (size // 5),
        "zsh c strings": "$'\\c\\150'" * (size // 8),
        "quoted dollar": "'$'" * (size // 3),
        "double quoted dollar": '"$\'"' * (size // 4),
        "backslash runs": "\\" * (size // 2) + "$'" * (size // 4),
        "dollar runs": "$" * (size // 2) + "'" * (size // 2),
        "comment quotes": "# it's\n$'x' " * (size // 12),
    }
    worst = 0.0
    for name, text in shapes.items():
        started = time.perf_counter()
        ldg._has_verb(text)
        ldg._names_landing(text)
        elapsed = time.perf_counter() - started
        worst = max(worst, elapsed)
        assert elapsed < 1.0, (name, elapsed)
    print(f"gh7995 r3 worst case {worst:.3f}s")
