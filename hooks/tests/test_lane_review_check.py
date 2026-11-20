"""scripts/lane_review_check.py: the review check `lane.sh land` runs before it lands (#nnnn Phase 1, plan step 5).

    lane_review_check.py --wt <lane worktree> --base <rev> --tip <rev> [--ledger <path>] [--explain]

For each commit C in <base>..<tip> (oldest first) it asks the gate 3b ledger whether C has a clean review:
  * non-merge C: key = precommit:<digest> of `git diff C^ C -- <C's own paths>`;
  * merge C: clean when `git merge-tree --write-tree C^1 C^2` is conflict free and reproduces C's tree (a pure
    auto-merge adds no content); every other merge needs the key of its RESOLUTION delta (round 1: not
    `git diff C^1 C`, which cannot show a base hunk the resolution dropped).
Exit 0: all clean, nothing printed. Exit 3: one line per unreviewed commit (`unreviewed-commit <sha>` /
`unreviewed-merge <sha>`). Exit 2: usage error, unreadable paths or a git error, message on stderr.

Hermetic: real temp repos and a real `git worktree` lane (lane_review_helpers.Lane), a private HOME, a private
ledger. Rows are written through the real recorder (`--pre-commit`, the way gate 3b is satisfied at commit time) or
by hand; the key formula is cross-checked against `lane_review_helpers.oracle_key`.
"""

from __future__ import annotations

import os
import subprocess
import sys

import pytest

import lane_review_helpers as h
import precommit_review_gate as prg


@pytest.fixture
def lane(tmp_path):
    return h.Lane(tmp_path)


def check(
    lane: h.Lane,
    *args: str,
    base: str | None = None,
    tip: str | None = None,
    wt=None,
    extra_env=None,
    ledger: str | None = "default",
) -> subprocess.CompletedProcess:
    """Run lane_review_check.py the way lane.sh does (a subprocess, private HOME)."""
    argv = [
        sys.executable,
        str(h.LANE_REVIEW_CHECK),
        "--wt",
        str(wt or lane.wt),
        "--base",
        base or lane.base,
        "--tip",
        tip or lane.branch,
    ]
    if ledger == "default":
        argv += ["--ledger", str(lane.ledger)]
    elif ledger:
        argv += ["--ledger", ledger]
    argv += list(args)
    env = lane.env(**(extra_env or {}))
    env.pop("CSA_ENFORCE", None)
    return subprocess.run(
        argv, capture_output=True, text=True, timeout=60, env=env, stdin=subprocess.DEVNULL
    )


def lines(proc) -> list[str]:
    return [ln for ln in proc.stdout.splitlines() if ln.strip()]


class TestGitVersionFloor:
    def test_an_old_git_is_refused_readably_and_never_reads_as_clean(self, lane, tmp_path):
        import shutil

        real = shutil.which("git")
        bindir = tmp_path / "fakegit"
        bindir.mkdir()
        shim = bindir / "git"
        shim.write_text(
            f'#!/bin/sh\nif [ "$1" = "--version" ]; then echo "git version 2.30.1"; exit 0; fi\nexec "{real}" "$@"\n'
        )
        shim.chmod(0o755)
        lane.commit({"src/app.py": "value = 2\n"})
        proc = check(lane, extra_env={"PATH": f"{bindir}{os.pathsep}{os.environ['PATH']}"})
        assert proc.returncode not in (0, 3), (proc.returncode, proc.stdout, proc.stderr)
        assert proc.stdout.strip() == "", proc.stdout
        assert "2.38" in proc.stderr and "git" in proc.stderr, proc.stderr


# ---------------------------------------------------------------------------------------------------------------
# non-merge commits
# ---------------------------------------------------------------------------------------------------------------


class TestNonMergeCommits:
    def test_all_commits_reviewed_through_the_gate_flow_is_clean(self, lane):
        lane.commit({"src/app.py": "value = 2\n"})
        lane.commit({"docs/notes.md": "# notes\nmore\n", "src/new.py": "n = 1\n"})
        lane.commit({"src/app.py": "value = 3\n"})
        proc = check(lane)
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert proc.stdout == ""

    def test_no_commits_in_range_is_clean(self, lane):
        proc = check(lane)
        assert proc.returncode == 0
        assert proc.stdout == ""

    def test_one_unreviewed_commit_is_reported_by_full_sha(self, lane):
        lane.commit({"src/app.py": "value = 2\n"})
        bad = lane.commit({"src/app.py": "value = 3\n"}, reviewed=False)
        lane.commit({"src/app.py": "value = 4\n"})
        proc = check(lane)
        assert proc.returncode == 3, proc.stdout + proc.stderr
        assert lines(proc) == [f"unreviewed-commit {bad}"]
        assert len(bad) == 40

    def test_several_unreviewed_commits_are_listed_oldest_first(self, lane):
        a = lane.commit({"src/app.py": "value = 2\n"}, reviewed=False)
        lane.commit({"docs/notes.md": "# n\n"})
        b = lane.commit({"src/app.py": "value = 3\n"}, reviewed=False)
        c = lane.commit({"src/new.py": "x = 1\n"}, reviewed=False)
        proc = check(lane)
        assert proc.returncode == 3
        assert lines(proc) == [
            f"unreviewed-commit {a}",
            f"unreviewed-commit {b}",
            f"unreviewed-commit {c}",
        ]

    def test_a_blockers_review_is_not_clean(self, lane):
        sha = lane.commit({"src/app.py": "value = 2\n"}, reviewed=False)
        lane.add_review_row(h.oracle_key(lane.wt, sha), "blockers:2")
        proc = check(lane)
        assert proc.returncode == 3
        assert lines(proc) == [f"unreviewed-commit {sha}"]

    def test_the_last_row_for_a_key_wins(self, lane):
        sha = lane.commit({"src/app.py": "value = 2\n"}, reviewed=False)
        key = h.oracle_key(lane.wt, sha)
        lane.add_review_row(key, "blockers:1")
        lane.add_review_row(key, "clean")
        assert check(lane).returncode == 0
        lane.add_review_row(key, "blockers:1")
        assert check(lane).returncode == 3

    def test_a_bare_digest_row_never_satisfies_the_check(self, lane):
        sha = lane.commit({"src/app.py": "value = 2\n"}, reviewed=False)
        bare = h.oracle_key(lane.wt, sha)[len("precommit:") :]
        lane.add_review_row(bare, "clean")
        proc = check(lane)
        assert proc.returncode == 3
        assert lines(proc) == [f"unreviewed-commit {sha}"]

    def test_a_row_for_another_repo_root_does_not_count(self, lane):
        sha = lane.commit({"src/app.py": "value = 2\n"}, reviewed=False)
        lane.add_review_row(h.oracle_key(lane.wt, sha), "clean", toplevel=str(lane.main))
        assert check(lane).returncode == 3

    def test_a_row_for_the_same_path_but_different_content_does_not_count(self, lane):
        reviewed = lane.commit({"src/app.py": "value = 2\n"})
        sha = lane.commit({"src/app.py": "value = 3\n"}, reviewed=False)
        proc = check(lane)
        assert proc.returncode == 3
        assert lines(proc) == [f"unreviewed-commit {sha}"]
        assert reviewed not in proc.stdout

    def test_a_missing_ledger_means_nothing_is_reviewed(self, lane):
        sha = lane.commit({"src/app.py": "value = 2\n"}, reviewed=False)
        proc = check(lane, ledger=str(lane.root / "no" / "such" / "ledger"))
        assert proc.returncode == 3
        assert lines(proc) == [f"unreviewed-commit {sha}"]

    def test_an_empty_commit_owes_no_review(self, lane):
        h.git(lane.wt, "commit", "-q", "--allow-empty", "-m", "empty")
        proc = check(lane)
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert proc.stdout == ""

    def test_recording_the_commit_with_record_review_clears_it(self, lane):
        sha = lane.commit({"src/app.py": "value = 2\n"}, reviewed=False)
        assert check(lane).returncode == 3
        rec = lane.rr("--commit", sha, "--clean", "--reviewer", "code-reviewer")
        assert rec.returncode == 0, rec.stdout + rec.stderr
        proc = check(lane)
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert proc.stdout == ""

    def test_blockers_then_a_clean_commit_record_clears_it(self, lane):
        sha = lane.commit({"src/app.py": "value = 2\n"}, reviewed=False)
        assert (
            lane.rr("--commit", sha, "--blockers", "1", "--reviewer", "code-reviewer").returncode
            == 0
        )
        assert check(lane).returncode == 3
        assert lane.rr("--commit", sha, "--clean", "--reviewer", "code-reviewer").returncode == 0
        assert check(lane).returncode == 0

    @pytest.mark.parametrize(
        "kind", ["add", "delete", "rename", "chmod", "binary", "non_utf8", "unicode_name"]
    )
    def test_every_kind_of_change_is_keyed_exactly_like_the_gate(self, lane, kind):
        # Land a base file set first so deletes/renames/chmods have something to act on.
        lane.write(
            lane.wt,
            {"src/extra.py": "e = 1\n", "src/mover.py": "m = 1\n", "src/tool.sh": "echo hi\n"},
        )
        h.git(lane.wt, "add", "-A")
        paths_seed = ["src/extra.py", "src/mover.py", "src/tool.sh"]
        lane.record_precommit(paths_seed)
        h.git(lane.wt, "commit", "-q", "-m", "seed", "--", *paths_seed)

        def go(paths, stage=True):
            if (
                stage
            ):  # `git mv` already staged both sides, and `git add` rejects the vanished old path
                h.git(lane.wt, "add", "-A", "--", *paths)
            lane.record_precommit(paths)
            h.git(lane.wt, "commit", "-q", "-m", kind, "--", *paths)

        if kind == "add":
            lane.write(lane.wt, {"src/added.py": "a = 1\n"})
            go(["src/added.py"])
        elif kind == "delete":
            (lane.wt / "src" / "extra.py").unlink()
            go(["src/extra.py"])
        elif kind == "rename":
            h.git(lane.wt, "mv", "src/mover.py", "src/moved.py")
            go(["src/mover.py", "src/moved.py"], stage=False)
        elif kind == "chmod":
            (lane.wt / "src" / "tool.sh").chmod(0o755)
            go(["src/tool.sh"])
        elif kind == "binary":
            (lane.wt / "src").mkdir(exist_ok=True)
            (lane.wt / "src" / "blob.bin").write_bytes(bytes(range(256)) * 4)
            go(["src/blob.bin"])
        elif kind == "non_utf8":
            (lane.wt / "src" / "latin.txt").write_bytes(b"caf\xe9 \xff\xfe\n")
            go(["src/latin.txt"])
        else:
            lane.write(lane.wt, {"docs/my notes éü.md": "hello\n"})
            go(["docs/my notes éü.md"])
        proc = check(lane)
        assert proc.returncode == 0, (kind, proc.stdout, proc.stderr)


# ---------------------------------------------------------------------------------------------------------------
# merge commits
# ---------------------------------------------------------------------------------------------------------------


class TestMergeCommits:
    def test_a_clean_auto_merge_needs_no_record(self, lane):
        lane.commit({"src/lane_only.py": "l = 1\n"})
        lane.advance_base({"src/base_only.py": "b = 1\n"})
        rc, out = lane.merge_base_into_lane()
        assert rc == 0, out
        proc = check(lane)
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert proc.stdout == ""

    def test_a_conflicted_merge_without_a_record_is_unreviewed_merge(self, lane):
        lane.conflicted_merge()
        merge = lane.finish_conflicted_merge(record="none")
        proc = check(lane)
        assert proc.returncode == 3, proc.stdout + proc.stderr
        assert lines(proc) == [f"unreviewed-merge {merge}"]

    def test_a_conflicted_merge_recorded_by_the_gate_flow_alone_is_still_unreviewed(self, lane):
        # Round 1: gate 3b keys the staged merge on `git diff M^1 M`, which cannot show a dropped base hunk,
        # so its mid-merge record does not clear the land; the resolution needs `record_review --commit`.
        lane.conflicted_merge()
        merge = lane.finish_conflicted_merge(record="gate")
        proc = check(lane)
        assert proc.returncode == 3, proc.stdout + proc.stderr
        assert lines(proc) == [f"unreviewed-merge {merge}"]

    def test_a_conflicted_merge_recorded_with_commit_passes(self, lane):
        lane.conflicted_merge()
        merge = lane.finish_conflicted_merge(record="none")
        assert check(lane).returncode == 3
        rec = lane.rr("--commit", merge, "--clean", "--reviewer", "code-reviewer")
        assert rec.returncode == 0, rec.stdout + rec.stderr
        proc = check(lane)
        assert proc.returncode == 0, proc.stdout + proc.stderr

    def test_a_review_keyed_on_the_first_parent_diff_does_not_clear_a_merge(self, lane):
        lane.conflicted_merge()
        merge = lane.finish_conflicted_merge(record="none")
        subset = prg._git_diff_material(
            lane.toplevel(), "diff", f"{merge}^1", merge, "--", "src/shared.txt"
        )
        lane.add_review_row(prg.PRECOMMIT_PREFIX + prg.digest_of(subset), "clean")
        proc = check(lane)
        assert proc.returncode == 3
        assert lines(proc) == [f"unreviewed-merge {merge}"]

    def test_a_merge_with_extra_changes_is_not_a_clean_auto_merge(self, lane):
        # Textually clean merge, but the committer slips an edit into it: merge-tree's tree differs from the
        # merge's tree, so the auto-merge shortcut must not apply.
        lane.commit({"src/lane_only.py": "l = 1\n"})
        lane.advance_base({"src/base_only.py": "b = 1\n"})
        proc = subprocess.run(
            ["git", "-C", str(lane.wt), "merge", "--no-ff", "--no-commit", h.BASE],
            capture_output=True,
            text=True,
            env=h.clean_env(),
        )
        assert proc.returncode == 0, proc.stdout + proc.stderr
        lane.write(lane.wt, {"src/app.py": "value = 999\n"})
        h.git(lane.wt, "add", "-A")
        h.git(lane.wt, "commit", "-q", "-m", "merge with a sneaky edit")
        merge = lane.head()
        out = check(lane)
        assert out.returncode == 3, out.stdout + out.stderr
        assert lines(out) == [f"unreviewed-merge {merge}"]
        assert lane.rr("--commit", merge, "--clean", "--reviewer", "code-reviewer").returncode == 0
        assert check(lane).returncode == 0

    def test_an_octopus_merge_always_needs_a_record(self, lane):
        # base..tip also contains the two side branches' own commits; review those with --commit too.
        for name, path in (("side1", "src/side1.py"), ("side2", "src/side2.py")):
            h.git(lane.main, "branch", name, h.BASE)
            side = lane.root / "wts" / name
            h.git(lane.main, "worktree", "add", "-q", str(side), name)
            lane.write(side, {path: "s = 1\n"})
            h.git(side, "add", "-A")
            h.git(side, "commit", "-q", "-m", name)
        lane.commit({"src/lane_only.py": "l = 1\n"})
        h.git(lane.wt, "merge", "--no-ff", "--no-edit", "side1", "side2")
        octo = lane.head()
        assert len(h.git(lane.wt, "rev-list", "--parents", "-n", "1", octo).split()) == 4
        proc = check(lane)
        assert proc.returncode == 3
        assert lines(proc)[-1] == f"unreviewed-merge {octo}"
        assert len(lines(proc)) == 3  # side1, side2 commits, then the octopus
        for sha in h.git(
            lane.wt, "rev-list", "--reverse", "--topo-order", f"{h.BASE}..{h.BRANCH}"
        ).split():
            rec = lane.rr("--commit", sha, "--clean", "--reviewer", "code-reviewer")
            assert rec.returncode in (0, 2), rec.stdout + rec.stderr
        assert check(lane).returncode == 0

    def test_an_octopus_never_takes_the_auto_merge_shortcut_even_when_the_first_two_parents_reproduce_it(
        self, lane
    ):
        # Both side branches add the same file, so merging just the first two parents already yields the octopus's
        # tree. The shortcut is for two-parent merges only: a 3-parent merge needs a record on its full diff.
        for name in ("side1", "side2"):
            h.git(lane.main, "branch", name, h.BASE)
            side = lane.root / "wts" / name
            h.git(lane.main, "worktree", "add", "-q", str(side), name)
            lane.write(side, {"src/same.py": "s = 1\n"})
            h.git(side, "add", "-A")
            h.git(side, "commit", "-q", "-m", name)
        h.git(lane.wt, "merge", "--no-ff", "--no-edit", "side1", "side2")
        octo = lane.head()
        parents = h.git(lane.wt, "rev-list", "--parents", "-n", "1", octo).split()[1:]
        assert len(parents) == 3
        first_two = h.git(
            lane.wt, "merge-tree", "--write-tree", parents[0], parents[1]
        ).splitlines()[0]
        assert first_two == h.git(lane.wt, "rev-parse", f"{octo}^{{tree}}")
        proc = check(lane)
        assert proc.returncode == 3
        assert lines(proc)[-1] == f"unreviewed-merge {octo}"

    def test_a_keep_ours_merge_with_an_empty_first_parent_diff_is_unreviewed_merge(self, lane):
        # Round 1, A4: "keep ours" throws the base's side away (and here removes the base's added file), so
        # `git diff M^1 M` is empty. It is NOT a pure auto-merge, so it needs a record like any other merge.
        lane.conflicted_merge()
        merge = lane.finish_keep_lane_merge(drop_base_file=True)
        assert h.git(lane.wt, "diff", f"{merge}^1", merge) == ""
        proc = check(lane)
        assert proc.returncode == 3, proc.stdout + proc.stderr
        assert lines(proc) == [f"unreviewed-merge {merge}"]

    def test_a_keep_ours_merge_is_recoverable_explain_shows_the_dropped_hunk_then_record_then_clean(
        self, lane
    ):
        lane.conflicted_merge()
        merge = lane.finish_keep_lane_merge(drop_base_file=True)
        out = check(lane, "--explain").stdout
        assert out.splitlines()[0] == f"unreviewed-merge {merge}"
        assert "\n-base\n" in out, out  # the dropped base hunk of src/shared.txt
        assert "src/base_only.py" in out  # and the base file the merge removed
        assert h.oracle_key(lane.wt, merge) in out
        rec = lane.rr("--commit", merge, "--clean", "--reviewer", "code-reviewer")
        assert rec.returncode == 0, rec.stdout + rec.stderr
        assert check(lane).returncode == 0

    def test_a_partly_kept_resolution_shows_the_dropped_hunk_that_the_first_parent_diff_hides(
        self, lane
    ):
        # Round 1, A2: the base also changed another file, which merged cleanly; the lane's side wins on the
        # conflicted file. `git diff M^1 M` names only the clean file, so a review of it never saw the drop.
        lane.conflicted_merge()
        merge = lane.finish_keep_lane_merge()
        assert "src/shared.txt" not in h.git(lane.wt, "diff", f"{merge}^1", merge)
        old_key = prg.PRECOMMIT_PREFIX + prg.digest_of(
            prg._git_diff_material(lane.toplevel(), "diff", f"{merge}^1", merge)
        )
        lane.add_review_row(old_key, "clean")  # a review of what the first-parent diff shows
        proc = check(lane, "--explain")
        assert proc.returncode == 3, proc.stdout + proc.stderr
        assert proc.stdout.splitlines()[0] == f"unreviewed-merge {merge}"
        assert "\n-base\n" in proc.stdout and "paths:\n    src/shared.txt\n" in proc.stdout
        assert lane.rr("--commit", merge, "--clean", "--reviewer", "code-reviewer").returncode == 0
        assert check(lane).returncode == 0

    def test_merge_strategy_ours_needs_a_record(self, lane):
        # git merges it without a conflict but the tree is the lane's, not the automatic merge's.
        lane.commit({"src/lane_only.py": "l = 1\n"})
        lane.advance_base({"src/base_only.py": "b = 1\n"})
        h.git(lane.wt, "merge", "--no-ff", "-s", "ours", "--no-edit", h.BASE)
        merge = lane.head()
        assert h.git(lane.wt, "diff", f"{merge}^1", merge) == ""
        proc = check(lane)
        assert proc.returncode == 3, proc.stdout + proc.stderr
        assert lines(proc) == [f"unreviewed-merge {merge}"]
        assert lane.rr("--commit", merge, "--clean", "--reviewer", "code-reviewer").returncode == 0
        assert check(lane).returncode == 0

    def test_a_blockers_row_for_the_merge_withdraws_its_clean_row(self, lane):
        lane.conflicted_merge()
        merge = lane.finish_keep_lane_merge(drop_base_file=True)
        assert lane.rr("--commit", merge, "--clean", "--reviewer", "code-reviewer").returncode == 0
        assert check(lane).returncode == 0
        assert (
            lane.rr("--commit", merge, "--blockers", "1", "--reviewer", "code-reviewer").returncode
            == 0
        )
        assert lines(check(lane)) == [f"unreviewed-merge {merge}"]

    def test_a_base_commit_brought_in_by_a_clean_sync_is_not_checked(self, lane):
        lane.commit({"src/lane_only.py": "l = 1\n"})
        lane.advance_base(
            {"src/base_only.py": "b = 1\n"}
        )  # no review on record, and none is owed by the lane
        assert lane.merge_base_into_lane()[0] == 0
        assert check(lane).returncode == 0

    def test_a_lane_commit_after_a_sync_is_checked_like_any_other(self, lane):
        lane.commit({"src/lane_only.py": "l = 1\n"})
        lane.advance_base({"src/base_only.py": "b = 1\n"})
        assert lane.merge_base_into_lane()[0] == 0
        after = lane.commit({"src/app.py": "value = 5\n"}, reviewed=False)
        proc = check(lane)
        assert proc.returncode == 3
        assert lines(proc) == [f"unreviewed-commit {after}"]

    def test_reports_come_oldest_first_across_a_merge(self, lane):
        first = lane.commit({"src/lane_only.py": "l = 1\n"}, reviewed=False)
        lane.advance_base({"src/base_only.py": "b = 1\n"})
        lane.advance_base({"src/shared.txt": "a\nbase\nc\nd\ne\n"})
        lane.write(lane.wt, {"src/shared.txt": "a\nlane\nc\nd\ne\n"})
        h.git(lane.wt, "add", "-A")
        h.git(lane.wt, "commit", "-q", "-m", "lane shared")  # unreviewed on purpose
        second = lane.head()
        rc, _ = lane.merge_base_into_lane()
        assert rc != 0
        merge = lane.finish_conflicted_merge(record="none")
        proc = check(lane)
        assert proc.returncode == 3
        assert lines(proc) == [
            f"unreviewed-commit {first}",
            f"unreviewed-commit {second}",
            f"unreviewed-merge {merge}",
        ]


# ---------------------------------------------------------------------------------------------------------------
# --explain
# ---------------------------------------------------------------------------------------------------------------


class TestExplain:
    def test_clean_run_prints_nothing(self, lane):
        lane.commit({"src/app.py": "value = 2\n"})
        proc = check(lane, "--explain")
        assert proc.returncode == 0
        assert proc.stdout == ""

    def test_prints_paths_key_and_the_exact_diff_for_each_unreviewed_commit(self, lane):
        sha = lane.commit(
            {"src/app.py": "value = 2\n", "docs/notes.md": "# notes\nmore\n"}, reviewed=False
        )
        proc = check(lane, "--explain")
        assert proc.returncode == 3
        assert lines(proc)[0] == f"unreviewed-commit {sha}"
        assert h.oracle_key(lane.wt, sha) in proc.stdout
        assert "src/app.py" in proc.stdout and "docs/notes.md" in proc.stdout
        exact = h.git(
            lane.wt, "diff", f"{sha}^", sha, "--", "docs/notes.md", "src/app.py", check=True
        )
        # the diff is printed verbatim (git's own output for the commit's paths)
        assert exact.strip() in proc.stdout

    def test_a_merge_is_explained_with_its_resolution_delta(self, lane):
        lane.conflicted_merge()
        merge = lane.finish_conflicted_merge(record="none")
        proc = check(lane, "--explain")
        assert proc.returncode == 3
        assert lines(proc)[0] == f"unreviewed-merge {merge}"
        assert h.oracle_key(lane.wt, merge) in proc.stdout
        # exactly the text the key digests: the remerge view, not the first-parent diff
        material = h.merge_material(lane.wt, merge)
        assert material.strip() in proc.stdout
        assert "paths:\n    src/shared.txt\n" in proc.stdout

    def test_every_unreviewed_commit_is_explained_oldest_first(self, lane):
        a = lane.commit({"src/app.py": "value = 2\n"}, reviewed=False)
        b = lane.commit({"src/app.py": "value = 3\n"}, reviewed=False)
        out = check(lane, "--explain").stdout
        assert out.index(f"unreviewed-commit {a}") < out.index(f"unreviewed-commit {b}")
        assert h.oracle_key(lane.wt, a) in out and h.oracle_key(lane.wt, b) in out

    def test_a_reviewed_commit_is_not_explained(self, lane):
        ok = lane.commit({"src/app.py": "value = 2\n"})
        bad = lane.commit({"docs/notes.md": "# n\n"}, reviewed=False)
        out = check(lane, "--explain").stdout
        assert ok not in out and bad in out
        assert h.oracle_key(lane.wt, ok) not in out


# ---------------------------------------------------------------------------------------------------------------
# arguments, ledger selection, environment
# ---------------------------------------------------------------------------------------------------------------


class TestArguments:
    def test_ledger_flag_beats_the_env_var_which_beats_the_default(self, lane):
        lane.commit({"src/app.py": "value = 2\n"})  # recorded in the default ledger only
        empty = str(lane.root / "empty_ledger")
        open(empty, "w").close()
        assert check(lane, ledger=empty).returncode == 3
        # env var pointing at the empty ledger, no flag: env wins over the default location
        assert check(lane, ledger=None, extra_env={"LANE_REVIEW_LEDGER": empty}).returncode == 3
        # flag pointing at the real ledger beats the env var pointing at the empty one
        assert (
            check(lane, ledger=str(lane.ledger), extra_env={"LANE_REVIEW_LEDGER": empty}).returncode
            == 0
        )
        # neither flag nor env: the default (HOME-relative) ledger, which holds the record
        assert check(lane, ledger=None).returncode == 0

    def test_base_and_tip_accept_shas_and_limit_the_range(self, lane):
        first = lane.commit({"src/app.py": "value = 2\n"})
        lane.commit({"src/app.py": "value = 3\n"}, reviewed=False)
        base_sha = h.git(lane.main, "rev-parse", h.BASE)
        assert check(lane, base=base_sha, tip=first).returncode == 0
        assert check(lane, base=base_sha, tip=h.BRANCH).returncode == 3

    def test_wt_may_be_a_subdirectory_of_the_worktree(self, lane):
        lane.commit({"src/app.py": "value = 2\n"})
        assert check(lane, wt=lane.wt / "src").returncode == 0

    def test_wt_may_be_a_symlink_to_the_worktree(self, lane):
        lane.commit({"src/app.py": "value = 2\n"})
        link = lane.root / "wt_link"
        os.symlink(lane.wt, link)
        assert check(lane, wt=link).returncode == 0

    @pytest.mark.parametrize(
        "argv",
        [
            [],
            ["--wt"],
            ["--bogus"],
        ],
    )
    def test_usage_errors_exit_two(self, lane, argv):
        proc = subprocess.run(
            [sys.executable, str(h.LANE_REVIEW_CHECK), *argv],
            capture_output=True,
            text=True,
            timeout=60,
            env=lane.env(),
            stdin=subprocess.DEVNULL,
        )
        assert proc.returncode == 2, (proc.stdout, proc.stderr)
        assert proc.stdout == ""
        assert proc.stderr.strip() != ""

    def test_missing_base_or_tip_exits_two(self, lane):
        for argv in (
            ["--wt", str(lane.wt), "--tip", "HEAD"],
            ["--wt", str(lane.wt), "--base", h.BASE],
        ):
            proc = subprocess.run(
                [sys.executable, str(h.LANE_REVIEW_CHECK), *argv],
                capture_output=True,
                text=True,
                timeout=60,
                env=lane.env(),
                stdin=subprocess.DEVNULL,
            )
            assert proc.returncode == 2, (argv, proc.stdout, proc.stderr)

    def test_a_wt_that_is_not_a_repo_exits_two(self, lane, tmp_path):
        plain = tmp_path / "plain"
        plain.mkdir()
        proc = check(lane, wt=plain)
        assert proc.returncode == 2
        assert proc.stdout == ""
        assert proc.stderr.strip() != ""

    def test_a_wt_that_does_not_exist_exits_two(self, lane):
        proc = check(lane, wt=lane.root / "nope")
        assert proc.returncode == 2
        assert proc.stdout == ""

    def test_an_unknown_base_exits_two(self, lane):
        proc = check(lane, base="no/such/ref")
        assert proc.returncode == 2
        assert proc.stdout == ""
        assert "no/such/ref" in proc.stderr

    def test_an_unknown_tip_exits_two(self, lane):
        proc = check(lane, tip="no/such/tip")
        assert proc.returncode == 2
        assert proc.stdout == ""

    def test_a_pathspec_env_var_exits_two(self, lane):
        lane.commit({"src/app.py": "value = 2\n"})
        proc = check(lane, extra_env={"GIT_LITERAL_PATHSPECS": "1"})
        assert proc.returncode == 2
        assert "GIT_LITERAL_PATHSPECS" in proc.stderr
        assert proc.stdout == ""

    def test_a_commit_whose_paths_cannot_be_read_exits_two_not_clean(self, lane):
        sha = lane.commit({"src/app.py": "value = 2\n"}, reviewed=False)
        tree = h.git(lane.wt, "rev-parse", f"{sha}^{{tree}}")
        obj = lane.main / ".git" / "objects" / tree[:2] / tree[2:]
        obj.chmod(0o644)
        obj.unlink()
        proc = check(lane)
        assert proc.returncode == 2, (proc.stdout, proc.stderr)
        assert proc.stdout == ""

    def test_a_bogus_hooks_dir_exits_two(self, lane, tmp_path):
        empty = tmp_path / "no_hooks_here"
        empty.mkdir()
        proc = check(lane, extra_env={"LANE_HOOKS_DIR": str(empty)})
        assert proc.returncode == 2
        assert proc.stdout == ""
        assert "record_review.py" in proc.stderr and "LANE_HOOKS_DIR" in proc.stderr

    def test_the_hooks_dir_defaults_to_the_sibling_hooks_directory(self, lane):
        # No LANE_HOOKS_DIR and a HOME with no ~/.claude/hooks: the script finds the gate next to itself.
        lane.commit({"src/app.py": "value = 2\n"})
        assert not (lane.home / ".claude" / "hooks").exists()
        assert check(lane).returncode == 0

    def test_it_never_writes_the_review_ledger(self, lane):
        lane.commit({"src/app.py": "value = 2\n"}, reviewed=False)
        assert lane.ledger_text() == ""
        assert check(lane).returncode == 3
        assert lane.ledger_text() == ""
        assert not lane.ledger.parent.exists() or not lane.ledger.exists()
