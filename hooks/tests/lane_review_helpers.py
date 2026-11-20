"""Hermetic lane fixtures shared by test_lane_review_check.py and test_record_review_commit.py.

Not a test module (pytest does not collect it). Everything lives under pytest's tmp_path:
  * a "main" git repo whose checked-out branch is the lane base (`work/main`),
  * a real `git worktree` lane on `issues/1-test`,
  * a private $HOME (so `_lib.LAST_REVIEWED` resolves to a throwaway ledger),
  * a private LANE_DIR holding the lane ledger row `record_review --commit` reads.

The record_review CLI is always run as a subprocess here (stdin from /dev/null, CSA_ENFORCE=1, HOME and
LANE_DIR private), so no test touches the operator's real review ledger, lane ledger or enforcement log.

`oracle_key` below restates the key formula of the plan (Phase 1, step 5, as amended in round 1 for merges) independently of
`record_review.commit_review_key`, using only the gate's own `digest_of`/`_git_diff_material`. A test that
compares the product code against it is checking the formula, not the product code against itself.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import precommit_review_gate as prg

HOOKS_DIR = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = Path(__file__).resolve().parents[2] / "scripts"
RECORD_REVIEW = HOOKS_DIR / "record_review.py"
LANE_REVIEW_CHECK = SCRIPTS_DIR / "lane_review_check.py"

BASE = "work/main"
BRANCH = "issues/1-test"

_GIT_ENV = {
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_CONFIG_GLOBAL": "/dev/null",
    "GIT_TERMINAL_PROMPT": "0",
    "GIT_AUTHOR_NAME": "T",
    "GIT_AUTHOR_EMAIL": "t@example.invalid",
    "GIT_COMMITTER_NAME": "T",
    "GIT_COMMITTER_EMAIL": "t@example.invalid",
    # A merge must never open an editor.
    "GIT_EDITOR": "true",
    "GIT_MERGE_AUTOEDIT": "no",
}
# Ambient variables that would change what the gate, the recorder or git itself do.
_STRIP_PREFIXES = ("CSA_", "GIT_LITERAL", "GIT_GLOB", "GIT_NOGLOB", "GIT_ICASE", "LANE_")


def clean_env(**extra: str) -> dict[str, str]:
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(_STRIP_PREFIXES) and k != "CLAUDE_PID"
    }
    env.update(_GIT_ENV)
    env.update(extra)
    return env


def git(repo, *args: str, check: bool = True) -> str:
    """Run git in `repo` with the hermetic identity; return stripped stdout."""
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        timeout=30,
        env=clean_env(),
    )
    if check and proc.returncode != 0:
        raise AssertionError(f"git {' '.join(args)} failed ({proc.returncode}): {proc.stderr}")
    return proc.stdout.strip() if check else proc.stdout + proc.stderr


def git_rc(repo, *args: str) -> int:
    return subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, timeout=30, env=clean_env()
    ).returncode


def merge_material(wt, sha: str) -> str:
    """The review material of a two-parent merge, restated: its header plus the delta of the committed tree
    from the tree `git merge-tree --write-tree` makes of the parents (what `git show --remerge-diff` shows)."""
    top = git(wt, "rev-parse", "--show-toplevel")
    p1, p2 = git(wt, "rev-list", "--parents", "-n", "1", sha).split()[1:]
    proc = subprocess.run(
        [
            "git",
            "-C",
            str(top),
            "-c",
            "merge.conflictStyle=merge",
            "merge-tree",
            "--write-tree",
            p1,
            p2,
        ],
        capture_output=True,
        text=True,
        timeout=30,
        env=clean_env(),
    )
    assert proc.returncode in (0, 1), proc.stderr
    auto = proc.stdout.splitlines()[0].strip()
    tree = git(wt, "rev-parse", f"{sha}^{{tree}}")
    diff = prg._git_diff_material(top, "diff", auto, tree)
    assert diff is not None
    state = "CONFLICTED" if proc.returncode == 1 else "clean"
    head = (
        f"merge-resolution of {sha[:12]}: the committed tree compared with the "
        f"{state} automatic merge of {p1} and {p2}\n"
    )
    note = ""
    if not diff:
        note = (
            "(no difference: the committed tree is exactly the conflicted automatic merge, i.e. conflict markers were committed)\n"
            if proc.returncode == 1
            else "(no difference: nothing beyond the parents' own content)\n"
        )
    return head + note + diff


def oracle_key(wt, sha: str) -> str:
    """The Phase 1 step 5 key, restated: non-merge -> diff over the commit's own paths; a two-parent merge ->
    its resolution delta (round 1 amendment: NOT `git diff sha^1 sha`, which cannot show a dropped base hunk)."""
    top = git(wt, "rev-parse", "--show-toplevel")
    parents = git(wt, "rev-list", "--parents", "-n", "1", sha).split()[1:]
    if len(parents) == 2:
        material = merge_material(wt, sha)
    elif len(parents) >= 3:
        raise AssertionError("oracle_key: octopus merges are keyed in the tests by hand")
    else:
        paths = [
            p
            for p in git(
                wt, "diff-tree", "--no-commit-id", "--name-only", "-r", f"{sha}^1", sha
            ).splitlines()
            if p
        ]
        material = prg._git_diff_material(top, "diff", f"{sha}^", sha, "--", *paths)
    assert material is not None
    return prg.PRECOMMIT_PREFIX + prg.digest_of(material)


class Lane:
    """One main repo + one lane worktree + private HOME/LANE_DIR."""

    def __init__(self, root: Path):
        self.root = root
        self.home = root / "home"
        self.lane_dir = root / "lane_dir"
        self.main = root / "main"
        self.wt = root / "wts" / "issue-1"
        self.branch = BRANCH
        self.base = BASE
        self.msgs = root / "msgs"
        self.home.mkdir()
        self.lane_dir.mkdir()
        self.msgs.mkdir()
        self.ledger = self.home / ".claude" / ".review_state" / "last_reviewed"
        self._n = 0
        self.main.mkdir()
        git(self.main, "init", "-q", "-b", BASE)
        self.write(
            self.main,
            {
                "src/app.py": "value = 1\n",
                "docs/notes.md": "# notes\n",
                "src/shared.txt": "a\nb\nc\nd\ne\n",
            },
        )
        git(self.main, "add", "-A")
        git(self.main, "commit", "-q", "-m", "initial")
        self.wt.parent.mkdir()
        git(self.main, "worktree", "add", "-q", "-b", BRANCH, str(self.wt), BASE)
        self.write_open_row()

    # -- files / commits -------------------------------------------------------------------

    @staticmethod
    def write(repo: Path, files: dict[str, str]) -> None:
        for rel, text in files.items():
            p = Path(repo) / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text)

    def env(self, **extra: str) -> dict[str, str]:
        return clean_env(HOME=str(self.home), LANE_DIR=str(self.lane_dir), CSA_ENFORCE="1", **extra)

    def rr(
        self, *args: str, cwd=None, enforce: bool = True, extra_env: dict | None = None
    ) -> subprocess.CompletedProcess:
        """Run record_review.py as the CLI does (cwd defaults to the lane worktree)."""
        env = self.env(**(extra_env or {}))
        if not enforce:
            env.pop("CSA_ENFORCE", None)
        return subprocess.run(
            [sys.executable, str(RECORD_REVIEW), *args],
            cwd=str(cwd or self.wt),
            capture_output=True,
            text=True,
            timeout=60,
            env=env,
            stdin=subprocess.DEVNULL,
        )

    def record_precommit(self, paths: list[str]) -> None:
        """Record a clean review the way the gate flow does: --pre-commit over the staged paths."""
        proc = self.rr("--pre-commit", "--paths", *paths, "--clean", "--reviewer", "code-reviewer")
        assert proc.returncode == 0 and "recorded review" in proc.stdout, proc.stdout + proc.stderr

    def commit(
        self, files: dict[str, str], msg: str = "change", *, reviewed: bool = True, repo=None
    ) -> str:
        """Write `files` in the lane worktree, stage them, (optionally) record a gate-flow review, commit."""
        repo = repo or self.wt
        self.write(repo, files)
        paths = sorted(files)
        git(repo, "add", "--", *paths)
        if reviewed:
            assert repo == self.wt, "gate-flow reviews are recorded for the lane toplevel"
            self.record_precommit(paths)
        git(repo, "commit", "-q", "-m", msg, "--", *paths)
        return git(repo, "rev-parse", "HEAD")

    def advance_base(self, files: dict[str, str], msg: str = "base change") -> str:
        """A commit on the lane's base branch (checked out in the main repo)."""
        self.write(self.main, files)
        git(self.main, "add", "-A")
        git(self.main, "commit", "-q", "-m", msg)
        return git(self.main, "rev-parse", "HEAD")

    def merge_base_into_lane(self) -> tuple[int, str]:
        proc = subprocess.run(
            ["git", "-C", str(self.wt), "merge", "--no-ff", "--no-edit", BASE],
            capture_output=True,
            text=True,
            timeout=60,
            env=clean_env(),
        )
        return proc.returncode, proc.stdout + proc.stderr

    def head(self) -> str:
        return git(self.wt, "rev-parse", "HEAD")

    # -- ledgers ---------------------------------------------------------------------------

    def write_open_row(self, **overrides) -> None:
        row = {
            "ts": "2026-10-23T12:00:00-0600",
            "event": "open",
            "issue": 1,
            "repo": str(self.main),
            "worktree": str(self.wt),
            "branch": BRANCH,
            "pr_base": BASE,
            "pr": None,
            "session": None,
            "pid": None,
            "host": "h",
        }
        row.update(overrides)
        self.append_lane_row(row)

    def append_lane_row(self, row: dict) -> None:
        with open(self.lane_dir / "lanes.jsonl", "a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, separators=(",", ":")) + "\n")

    def toplevel(self) -> str:
        return git(self.wt, "rev-parse", "--show-toplevel")

    def add_review_row(self, key: str, outcome: str = "clean", toplevel: str | None = None) -> None:
        """Append a bare ledger row by hand (independent of the recorder)."""
        self.ledger.parent.mkdir(parents=True, exist_ok=True)
        with open(self.ledger, "a", encoding="utf-8") as fh:
            fh.write(f"{toplevel or self.toplevel()} {key} {outcome}\n")

    def ledger_text(self) -> str:
        return self.ledger.read_text() if self.ledger.exists() else ""

    # -- the conflicted-merge scenario -----------------------------------------------------

    def conflicted_merge(self, *, reviewed_lane_commit: bool = True) -> str:
        """Lane and base both edit src/shared.txt line 2; merge base into the lane; return the lane tip (merge in progress)."""
        self.commit(
            {"src/shared.txt": "a\nlane\nc\nd\ne\n", "src/lane_only.py": "lane = 1\n"},
            "lane edit",
            reviewed=reviewed_lane_commit,
        )
        self.advance_base(
            {"src/shared.txt": "a\nbase\nc\nd\ne\n", "src/base_only.py": "base = 1\n"}
        )
        rc, out = self.merge_base_into_lane()
        assert rc != 0 and "CONFLICT" in out, out
        return self.head()

    def finish_conflicted_merge(self, *, record: str) -> str:
        """Resolve src/shared.txt, then commit the merge. record: 'gate' (--pre-commit flow), 'none'."""
        self.write(self.wt, {"src/shared.txt": "a\nresolved\nc\nd\ne\n"})
        git(self.wt, "add", "-A")
        if record == "gate":
            staged = [p for p in git(self.wt, "diff", "--cached", "--name-only").splitlines() if p]
            self.record_precommit(staged)
        git(self.wt, "commit", "-q", "-m", "merge base into lane")
        return self.head()

    def finish_keep_lane_merge(self, *, drop_base_file: bool = False) -> str:
        """Resolve the conflicted src/shared.txt to the LANE's side ("keep ours"), commit the merge, return it.

        The base's hunk ("base" on line 2) is thrown away. With drop_base_file the merge also removes
        src/base_only.py (which the base added and git merged in cleanly), so `git diff M^1 M` is empty;
        without it the diff against the first parent shows only that file and never the dropped hunk.
        """
        self.write(self.wt, {"src/shared.txt": "a\nlane\nc\nd\ne\n"})
        if drop_base_file:
            git(self.wt, "rm", "-q", "-f", "--", "src/base_only.py")
        git(self.wt, "add", "-A")
        git(self.wt, "commit", "-q", "-m", "merge base into lane, keep the lane's side")
        return self.head()
