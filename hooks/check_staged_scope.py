#!/usr/bin/env python3
"""check_staged_scope — PreToolUse:Bash hook.

Reinforces PATH-SCOPED commits by (a) requiring an explicit `git commit --
<pathspec>` on every writing commit segment, and (b) inspecting the ACTUAL git
index (not just the command string) for the narrow cases still allowed to omit
one. Where git_guard.sh blocks the bulk STAGERS (`git add -A/./-u`,
`git commit -a`) by reading the command tokens, this guard catches what they
cannot see: an index that was already polluted (an earlier bulk add, an IDE
"stage all", a stray edit) so the commit would sweep unrelated files or reach
outside the change's declared scope — and, since the "mandatory pathspec" plan
(CLAUDE.md §3), it ALSO closes the loophole a hand-staged index with no
pathspec at all used to leave open (gate 3 used to just judge the whole staged
index; a commit could dodge scoping entirely by never using `--`).

MANDATORY PATHSPEC (per writing `git commit` segment — see
writing_commit_segments):
  * NO explicit pathspec -> BLOCK "missing-pathspec", UNLESS:
      (i)   a merge/cherry-pick/revert/rebase is in progress (git itself
            refuses a partial/path-scoped commit mid-merge, so a
            pathspec-less commit here is legitimate recovery — see
            merge_in_progress), or
      (ii)  the segment is `--allow-empty` (commits nothing new), or
      (iii) env CSA_NO_REQUIRE_PATHSPEC=1 (operator rollback lever).
    Every exemption still falls through to the SAME staged-index scope/sweep
    check described below — the exemption lifts ONLY the missing-pathspec
    block, never the scope/sweep guard itself. One refinement for (i): while a
    MERGE is in progress (MERGE_HEAD exists; not a cherry-pick, revert or
    rebase) that check scores a narrowed set: the staged paths NOT taken whole
    from a parent the lane had left alone (see merge_scored_paths and the
    MERGE-AWARE SCORING paragraph below), so a base-into-lane sync merge is not judged as
    a sweep of the base's own already-reviewed commits.
  * A BULK pathspec (".", "./", "..", ":/", ":/.", "*", or an absolute path
    whose realpath equals the repo root's) -> BLOCK "bulk-pathspec".
    `git commit -- .` must never become the sanctioned workaround.
  * A real, non-bulk pathspec -> checked against SWEEP THRESHOLDS ONLY (too-
    many-files / too-many-top-dirs — see _sweep_decide), applied to the
    PATHSPEC SET instead of the staged index (no blanket allow — a directory
    pathspec entry counts as ONE path for MAX_FILES/MAX_DIRS purposes; that
    undercount is a documented, accepted residue, not a bug). The
    out-of-scope check is DELIBERATELY NOT applied to a named pathspec: a
    commit that explicitly names its own paths after `--` has already done
    the scoping — that's the entire point of "path-scoped commits" — so
    re-deriving a scope from the conventional-commit message prefix and
    blocking when a named path's directory doesn't literally contain that
    prefix is redundant AND wrong (the prefix is a topic label, e.g.
    "ai_agent", not a literal directory requirement; a normal commit pairing
    code with docs/tests in the same commit — CLAUDE.md-mandated — would
    otherwise false-positive-block; see _decide_with_pathspec's docstring).
  * A compound command is judged PER WRITING SEGMENT, first violation wins:
    `git commit -m a -- x && git commit -m b` blocks on the second segment.
    A `--dry-run` segment writes nothing and is skipped entirely — but, since
    it is simply excluded from the segment list rather than short-circuiting
    the whole command (the old, narrower behavior), it no longer suppresses
    guarding of a LATER real segment in the same compound command.

SCOPE/SWEEP DECISION (pure, testable — decide()):
  decide() itself is used ONLY for the STAGED-INDEX path — i.e. the narrow
  set of pathspec-less-commit exemptions above (merge-in-progress,
  --allow-empty, CSA_NO_REQUIRE_PATHSPEC=1), where there is no explicit
  pathspec to trust. Given that staged path set plus a declared SCOPE
  (conventional-commit prefix in the -m message, or the CSA_COMMIT_SCOPE env
  override), it blocks when the set would:
    * include paths OUTSIDE the declared scope, or
    * SWEEP unrelated files — too many files, or breadth across too many
      unrelated top-level directories (the accidental `add -A` signature).
  An explicit, non-bulk PATHSPEC (see MANDATORY PATHSPEC above) is judged by
  the sweep half only (_sweep_decide, shared with decide()) — never the
  scope half — via _decide_with_pathspec(), not decide().

  MERGE-AWARE SCORING (staged-index path only): while MERGE_HEAD exists AND
  the repo is in `local_merge` mode AND every MERGE_HEAD sha is
  `refs/heads/<lane.base_ref>` or an ancestor of it and none is already an
  ancestor of HEAD (mode and base read from the manifest COMMITTED at HEAD of
  the main worktree, as land_door_gate reads it, GH #nnnn: an uncommitted
  manifest edit changes nothing), the path set handed to decide() is not the
  whole staged index but a narrowed one. A path is dropped from it only when,
  for some MERGE_HEAD sha, the index took that parent's version WHOLE and the
  lane had NOT changed the path since the merge base of HEAD and that parent:

      scored = diff(index, HEAD) INTERSECT, over every sha,
               [ diff(index, sha) UNION diff(merge-base(HEAD, sha), HEAD) ]

  (`git diff --cached --name-only --no-renames`). In a base-into-lane sync
  merge those dropped paths are the BASE's own, already reviewed commits. Still
  counted, by BOTH the sweep (too-many-files / too-many-top-dirs) and the
  out-of-scope check: the lane's conflict resolutions; paths both sides changed
  that merged cleanly (the merged content equals neither parent); a conflict
  taken `--theirs`; a `git rm` of lane-added files or a revert of lane fixes to
  the base version (the index then equals the base, but the lane had changed
  those paths, so they are not dropped); and any stray pollution staged on top
  of the merge. A rename counts as two paths (`--no-renames`). The path set is
  gathered by the impure merge_scored_paths() and passed into the unchanged
  pure _decide_missing_pathspec()/decide(). It is fail closed for this guard:
  no MERGE_HEAD, an unreadable MERGE_HEAD, more than one distinct sha (an octopus
  is never narrowed), a shallow repository, a sha outside the base (a planted MERGE_HEAD, a merge of an unrelated
  branch), a sha already in HEAD's history (`merge-base --is-ancestor <sha>
  HEAD` must exit exactly 1; any other code is doubt), pr mode (the
  remote-tracking base is agent-writable), no committed base ref, no merge
  base, or ANY failing git call yields None and the caller scores the FULL
  staged set exactly as before: an error never allows. The ancestry reads
  ignore `.git/info/grafts` (GIT_GRAFT_FILE names the empty os.devnull),
  `refs/replace/` (GIT_NO_REPLACE_OBJECTS) and the commit-graph file
  (`-c core.commitGraph=false`), none of which a commit's content controls but
  all of which can fake ancestry. Residual: the local_merge base branch itself
  is agent-writable; land_door_gate and the reftx backstop guard it. A
  cherry-pick, revert or rebase in progress is unchanged (full staged set).

CONTRACT (mirrors git_guard.sh / the shared-lib hooks):
  * Reads the hook payload as JSON from STDIN (via _lib.read_event).
  * Structured as PURE decision functions (`decide()`, plus the per-segment
    `_decide_missing_pathspec`/`_decide_with_pathspec`) + a thin `main()` that
    reads the event, gathers the staged index, decides, emits/logs, exits 0.
  * DENY is via the canonical PreToolUse JSON object, NEVER via exit code.
  * LOG-ONLY by default: logs the would-block and exits 0 (allow) unless
    enforcing() resolves ON (env CSA_ENFORCE=1 / ~/.claude/.enforce marker /
    per-project .claude/.csa-enforce).
  * CSA_DISABLE_HOOKS=1 is the master OFF switch (no-op allow, no logging).
  * CSA_STAGED_SCOPE_DRYRUN=print prints the decision word (ALLOW/BLOCK) to
    stdout and exits 0, regardless of enforce/log-only (test harness hook).
  * Never raises out to the caller: a crashing hook must never break the agent,
    so main() degrades OPEN (allow) on any unexpected error.

Config env:
  CSA_COMMIT_SCOPE          declared-scope override (see scope_from_message).
  CSA_NO_REQUIRE_PATHSPEC=1 operator rollback lever: a pathspec-less commit
                             falls straight through to the staged-index
                             scope/sweep check, exactly as before this
                             module's "mandatory pathspec" change.
  CSA_STAGED_SCOPE_DRYRUN=print   test-harness decision-word printer.
  CSA_DISABLE_HOOKS=1        master OFF.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys

_HOOKS_DIR = os.path.dirname(os.path.abspath(__file__))
if _HOOKS_DIR not in sys.path:  # pragma: no cover - conftest already shims the path
    sys.path.insert(0, _HOOKS_DIR)

import _lib  # noqa: E402  (import after sys.path shim)

HOOK_NAME = "check_staged_scope"

# Sweep thresholds. A commit staging more than MAX_FILES paths, or spanning more
# than MAX_TOP_DIRS unrelated top-level directories, looks like an accidental
# bulk stage rather than a focused, path-scoped change.
DEFAULT_MAX_FILES = 30
DEFAULT_MAX_TOP_DIRS = 4

# Conventional-commit subject:  type(scope): summary   — the scope in parens is
# the declared blast-radius. We map it to a path segment to check the index.
_CONVENTIONAL_RE = re.compile(
    r"^\s*(?:build|chore|ci|docs|feat|fix|perf|refactor|revert|style|test)"
    r"(?:\(([^)]+)\))?[!]?:\s",
)


class Decision:
    """A pure, comparable result: action in {ALLOW, BLOCK}, plus a reason.

    `detail` carries the machine-readable specifics (offending paths, counts)
    that main() folds into the log record and the operator-facing message.
    """

    __slots__ = ("action", "reason", "detail")

    def __init__(self, action: str, reason: str, detail: dict | None = None):
        self.action = action
        self.reason = reason
        self.detail = detail or {}

    def __eq__(self, other) -> bool:
        return (
            isinstance(other, Decision)
            and self.action == other.action
            and self.reason == other.reason
            and self.detail == other.detail
        )

    def __repr__(self) -> str:  # pragma: no cover - debug aid only
        return f"Decision({self.action!r}, {self.reason!r}, {self.detail!r})"


def _allow(reason: str, detail: dict | None = None) -> Decision:
    return Decision("ALLOW", reason, detail)


def _block(reason: str, detail: dict | None = None) -> Decision:
    return Decision("BLOCK", reason, detail)


# ---------------------------------------------------------------------------
# Command inspection — is this a real `git commit` we should guard, and what
# does EACH writing segment carry (pathspec / message / amend / allow-empty)?
# ---------------------------------------------------------------------------


def _pathspec_from_args(args: list[str]) -> list[str]:
    """Explicit pathspec after a `--` in one commit segment's args, or []."""
    if "--" in args:
        idx = args.index("--")
        return [p for p in args[idx + 1 :] if p]
    return []


def _message_from_args(args: list[str]) -> str:
    """The -m / --message value in one commit segment's args, or "".

    Handles `-m msg` / `--message msg` / `--message=msg`. Combined short
    flags like `-am` are a git_guard concern (blocked upstream) — here we
    only look for the message value.
    """
    i = 0
    while i < len(args):
        a = args[i]
        if a == "-m" or a == "--message":
            if i + 1 < len(args):
                return args[i + 1]
            return ""
        if a.startswith("--message="):
            return a[len("--message=") :]
        i += 1
    return ""


def writing_commit_segments(command: str) -> list[dict]:
    """Every `git commit` segment of `command` that WRITES (i.e. is not
    `--dry-run`), each as ``{"argv", "pathspec", "message", "amend",
    "allow_empty"}``.

    Reuses _lib.git_segments (the proven tokenizer) so compound/pipe/subshell
    forms are handled identically to git_guard.sh. `-n` is git commit's
    `--no-verify` short flag, NOT dry-run — only the LONG `--dry-run` token
    means "writes nothing" (mirrors the pre-existing is_git_commit check,
    which only ever tested for that literal token, never `-n`).

    Unlike a single first-match lookup, EVERY qualifying segment of a
    compound command is returned — a leading `--dry-run` commit must not
    suppress guarding of a LATER, real one in the same command (e.g.
    `git commit --dry-run && git commit -m x`).
    """
    segments: list[dict] = []
    for seg in _lib.git_segments(command):
        if len(seg) >= 2 and seg[0] == "git" and seg[1] == "commit":
            subargs = seg[2:]
            if "--dry-run" in subargs:
                continue
            segments.append(
                {
                    "argv": subargs,
                    "pathspec": _pathspec_from_args(subargs),
                    "message": _message_from_args(subargs),
                    "amend": "--amend" in subargs,
                    "allow_empty": "--allow-empty" in subargs,
                }
            )
    return segments


def is_git_commit(command: str) -> bool:
    """True iff ANY segment of `command` is a `git commit` that WRITES.

    See writing_commit_segments' docstring: this now checks the WHOLE
    (possibly compound) command, not just its first commit-shaped segment.
    """
    return bool(writing_commit_segments(command))


def commit_pathspec(command: str) -> list[str]:
    """Explicit pathspec on the FIRST `git commit` segment of `command`
    (regardless of --dry-run), or [].

    Kept for backward compatibility with callers that only care about "the"
    pathspec of a simple, single-segment commit. A gate that must consider
    EVERY writing segment (e.g. pretooluse_bash.py's target-path resolution)
    uses writing_commit_segments() directly instead.
    """
    for seg in _lib.git_segments(command):
        if len(seg) >= 2 and seg[0] == "git" and seg[1] == "commit":
            return _pathspec_from_args(seg[2:])
    return []


def commit_message(command: str) -> str:
    """The -m / --message argument of the FIRST `git commit` segment of
    `command` (regardless of --dry-run), or "" — same first-segment-only
    caveat as commit_pathspec().
    """
    for seg in _lib.git_segments(command):
        if len(seg) >= 2 and seg[0] == "git" and seg[1] == "commit":
            return _message_from_args(seg[2:])
    return ""


def scope_from_message(message: str) -> str | None:
    """The conventional-commit scope token, or None.

    `feat(voice): ...` -> "voice"; `fix: ...` (no scope) -> None; free-form
    subjects -> None. A slashed scope like `feat(api/routes): x` keeps the whole
    "api/routes" so it can match a nested path prefix.
    """
    if not message:
        return None
    m = _CONVENTIONAL_RE.match(message)
    if not m:
        return None
    scope = m.group(1)
    if not scope:
        return None
    scope = scope.strip()
    return scope or None


# ---------------------------------------------------------------------------
# Path helpers — pure.
# ---------------------------------------------------------------------------


def _normalize(path: str) -> str:
    """Strip a leading ./ and any surrounding whitespace from a staged path."""
    p = path.strip()
    while p.startswith("./"):
        p = p[2:]
    return p


def top_dir(path: str) -> str:
    """The first path segment (top-level directory), or "" for a root file."""
    p = _normalize(path)
    if "/" not in p:
        return ""
    return p.split("/", 1)[0]


def _scope_matches(path: str, scope: str) -> bool:
    """True iff a staged `path` is within the declared `scope`.

    A path is in-scope when the scope token appears as a path segment: the top
    dir equals the scope, OR the scope (which may be slashed, e.g. "api/routes")
    is a path-segment-aligned substring of the path. Root-level files (no dir)
    are never bound to a directory scope and are handled by the caller.
    """
    p = _normalize(path)
    parts = p.split("/")
    # Whole-token match on any single segment (handles scope="voice").
    if scope in parts[:-1] or scope == parts[0]:
        return True
    # Slashed scope: match an aligned run of segments (scope="api/routes").
    if "/" in scope:
        seq = scope.split("/")
        for start in range(0, len(parts) - len(seq) + 1):
            if parts[start : start + len(seq)] == seq:
                return True
    return False


# ---------------------------------------------------------------------------
# PURE DECISION FUNCTION.
# ---------------------------------------------------------------------------


def _sweep_decide(
    paths: list[str],
    *,
    max_files: int = DEFAULT_MAX_FILES,
    max_top_dirs: int = DEFAULT_MAX_TOP_DIRS,
) -> Decision:
    """Sweep-only checks against an already-normalized, non-empty path set.

    Pure; has NO opinion on scope — it only catches the accidental-bulk-stage
    SHAPE of a path set (too many files, or breadth across too many unrelated
    top-level directories), never whether the paths belong to a declared
    scope. Shared by `decide()` (staged-index path: scope THEN sweep) and
    `_decide_with_pathspec()` (explicit-pathspec path: sweep ONLY — see that
    function's docstring for why scope is never checked there).

    Order of checks (first hit wins):
      1. too many files              -> BLOCK (sweep).
      2. too many unrelated top dirs -> BLOCK (breadth sweep).
      3. otherwise                   -> ALLOW.
    """
    if len(paths) > max_files:
        return _block(
            "too-many-files",
            {"count": len(paths), "max_files": max_files},
        )

    # Breadth: unrelated top-level directories. Root-level files (top == "")
    # count as their own "root" bucket so a scatter of loose files still trips.
    tops = {top_dir(p) or "<root>" for p in paths}
    if len(tops) > max_top_dirs:
        return _block(
            "too-many-top-dirs",
            {"top_dirs": sorted(tops), "count": len(paths), "max_top_dirs": max_top_dirs},
        )

    return _allow("in-scope", {"count": len(paths), "top_dirs": sorted(tops)})


def decide(
    staged_paths,
    *,
    scope: str | None = None,
    max_files: int = DEFAULT_MAX_FILES,
    max_top_dirs: int = DEFAULT_MAX_TOP_DIRS,
) -> Decision:
    """Decide ALLOW/BLOCK for the STAGED INDEX given a path set and a scope.

    `staged_paths` is the git INDEX's staged paths for a pathspec-less commit
    that was exempted from the mandatory-pathspec requirement (see
    decision_for_event/_decide_missing_pathspec) — there is no explicit
    pathspec to trust in that case, so this is the only path in the module
    that still derives a scope from the commit message and checks it. An
    explicit `git commit -- <paths>` PATHSPEC set is judged separately by
    `_decide_with_pathspec()`, which deliberately does NOT call this function
    with the message-derived scope: a named pathspec has already been
    hand-scoped by the person/agent writing the commit, so re-deriving a
    scope from the conventional-commit prefix and blocking on a literal
    directory-prefix mismatch is both redundant and wrong (the prefix is a
    topic label, not a path).

    Args:
      staged_paths: the path set this decision checks.
      scope: the declared scope token (conventional-commit scope / env override)
             or None when the commit declares no scope.
      max_files: sweep threshold on the path-set's file count.
      max_top_dirs: sweep threshold on distinct top-level directories.

    Order of checks (first hit wins):
      1. empty path set                    -> ALLOW (git will no-op/abort).
      2. out-of-scope paths (scope given)   -> BLOCK.
      3. too many files                     -> BLOCK (sweep).
      4. too many unrelated top dirs        -> BLOCK (breadth sweep).
      5. otherwise                          -> ALLOW.
    """
    paths = [_normalize(p) for p in staged_paths if p and p.strip()]

    if not paths:
        return _allow("empty-index", {"count": 0})

    # Scope enforcement. Only when the commit DECLARES a scope do we check it;
    # an unscoped commit falls through to the sweep heuristics.
    if scope:
        out_of_scope = [p for p in paths if not _scope_matches(p, scope)]
        if out_of_scope:
            return _block(
                "out-of-scope",
                {
                    "scope": scope,
                    "out_of_scope": sorted(out_of_scope),
                    "count": len(paths),
                },
            )

    return _sweep_decide(paths, max_files=max_files, max_top_dirs=max_top_dirs)


# ---------------------------------------------------------------------------
# Bulk-pathspec detection — pure given an optional pre-resolved repo_root.
# ---------------------------------------------------------------------------

# Literal pathspec tokens git/agents use to spell "commit everything" — never
# a real, specific path.
_BULK_PATHSPEC_TOKENS = frozenset({".", "./", "..", ":/", ":/.", "*"})


def is_bulk_pathspec(pathspec, repo_root: str | None = None) -> bool:
    """True iff ANY entry of `pathspec` names "the whole tree" rather than a
    real, specific path: a literal whole-tree token (see
    _BULK_PATHSPEC_TOKENS), or an absolute path whose realpath equals the
    repo root's realpath (the same sweep, spelled as an absolute path).
    `git commit -- .` must never be the sanctioned workaround for the
    missing-pathspec requirement.

    `repo_root` is optional: the abs-realpath check is simply skipped (never
    a false negative on the cheap literal checks above) when it is not
    supplied or fails to resolve — the caller already degrades open in that
    case, matching every other check in this module. Pure given its inputs.
    """
    root_real = None
    if repo_root:
        try:
            root_real = os.path.realpath(repo_root)
        except Exception:
            root_real = None
    for raw in pathspec:
        entry = (raw or "").strip()
        if entry in _BULK_PATHSPEC_TOKENS:
            return True
        if root_real and os.path.isabs(entry):
            try:
                if os.path.realpath(entry) == root_real:
                    return True
            except Exception:
                pass
    return False


# ---------------------------------------------------------------------------
# Env config — pure.
# ---------------------------------------------------------------------------


def require_pathspec_from_env(environ: dict | None = None) -> bool:
    """False iff CSA_NO_REQUIRE_PATHSPEC=1 — the operator rollback lever that
    downgrades the mandatory-pathspec requirement back to the pre-existing
    staged-index-only scope/sweep check. True (pathspec REQUIRED) by default.
    """
    env = os.environ if environ is None else environ
    return env.get("CSA_NO_REQUIRE_PATHSPEC", "") != "1"


# ---------------------------------------------------------------------------
# Index / repo-state readers — the only impure parts; isolated so decide()
# and the per-segment decision helpers below stay pure.
# ---------------------------------------------------------------------------


def read_staged_paths(cwd: str) -> list[str]:
    """Return the paths currently staged in the index at `cwd`, or [].

    Runs `git diff --cached --name-only -z` (NUL-delimited, so filenames with
    spaces/newlines survive). Never raises: a missing git, a non-repo cwd, or a
    timeout yields [] so the guard degrades OPEN. No network is ever touched.
    """
    try:
        proc = subprocess.run(
            ["git", "diff", "--cached", "--name-only", "-z"],
            cwd=cwd or None,
            capture_output=True,
            timeout=15,
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0"},
        )
    except Exception:
        return []
    if proc.returncode != 0:
        return []
    try:
        raw = proc.stdout.decode("utf-8", "replace")
    except Exception:  # pragma: no cover - decode with 'replace' cannot raise
        return []
    return [p for p in raw.split("\x00") if p]


def _repo_root(cwd: str) -> str:
    """`git rev-parse --show-toplevel` at `cwd`, or "" on any failure.

    Isolated impure helper (mirrors read_staged_paths' subprocess discipline)
    used ONLY to resolve the repo root when a caller did not already have one
    to pass in. The common dispatcher path (pretooluse_bash.py) resolves this
    ONCE for several gates and threads it in instead — see resolve_block.
    """
    try:
        proc = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            cwd=cwd or None,
            capture_output=True,
            timeout=15,
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0"},
        )
    except Exception:
        return ""
    if proc.returncode != 0:
        return ""
    try:
        return proc.stdout.decode("utf-8", "replace").strip()
    except Exception:  # pragma: no cover - decode with 'replace' cannot raise
        return ""


_MERGE_STATE_GIT_PATHS = ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge", "rebase-apply")


def _resolve_git_path(cwd: str, git_path: str) -> str:
    """`git -C <cwd> rev-parse --git-path <git_path>` as a path usable from
    THIS process, or "" on any failure (no git, non-repo cwd, timeout).

    git prints the path relative to `cwd` in a plain checkout (`.git/MERGE_HEAD`)
    and absolute in a linked worktree; a relative answer is joined onto `cwd`
    so it does not depend on the hook process's own working directory.
    """
    try:
        proc = subprocess.run(
            ["git", "-C", cwd or ".", "rev-parse", "--git-path", git_path],
            capture_output=True,
            timeout=15,
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0"},
        )
    except Exception:
        return ""
    if proc.returncode != 0:
        return ""
    try:
        resolved = proc.stdout.decode("utf-8", "replace").strip()
    except Exception:  # pragma: no cover - decode with 'replace' cannot raise
        return ""
    if not resolved:
        return ""
    if not os.path.isabs(resolved):
        resolved = os.path.join(cwd or ".", resolved)
    return resolved


def _git_path_exists(cwd: str, git_path: str) -> bool:
    """True iff `git -C <cwd> rev-parse --git-path <git_path>` resolves to an
    existing file/dir. Never raises; degrades to False on any failure (no
    git, non-repo cwd, timeout) — matching read_staged_paths' discipline.
    """
    resolved = _resolve_git_path(cwd, git_path)
    return bool(resolved) and os.path.exists(resolved)


def merge_in_progress(cwd: str) -> bool:
    """True iff a merge/cherry-pick/revert/rebase is currently in progress at
    `cwd`. Git itself refuses a partial/path-scoped commit mid-merge (`git
    commit -- <path>` errors out), so a pathspec-less commit here is
    legitimate recovery, not an agent skipping scoping — the mandatory-
    pathspec requirement exempts it (see _decide_missing_pathspec).

    Only ever invoked on the rare pathspec-less-commit path (see
    decision_for_event), so these extra git subprocess calls are never paid
    for the common, already-scoped case. Never raises.
    """
    return any(_git_path_exists(cwd, p) for p in _MERGE_STATE_GIT_PATHS)


_SHA_RE = re.compile(r"^[0-9a-f]{40}(?:[0-9a-f]{24})?$")


# Prefix of every merge-scoring git call: no commit-graph file (a stale or forged one can misreport ancestry).
_GIT = ["git", "-c", "core.commitGraph=false"]
# Cap on the merge bases of one sha that are examined; beyond it the full set is scored.
MAX_MERGE_HEADS = 16


def _diff_names(cwd: str, *diff_args: str) -> set[str] | None:
    """The paths named by ``git diff --name-only --no-renames -z <diff_args>``, or None on any git failure.

    `--no-renames` keeps the answer a plain per-path set (a rename is a deletion plus an addition, both named,
    so a rename counts as two paths, which only makes the gate stricter) and lets the per-parent sets combine
    consistently. NUL-delimited so odd filenames survive. Never raises."""
    try:
        proc = subprocess.run(
            [*_GIT, "diff", "--name-only", "--no-renames", "-z", *diff_args],
            cwd=cwd or None,
            capture_output=True,
            timeout=15,
            env=_git_env(),
        )
    except Exception:
        return None
    if proc.returncode != 0:
        return None
    return {p for p in proc.stdout.decode("utf-8", "replace").split("\x00") if p}


def _staged_names_vs(cwd: str, rev: str) -> set[str] | None:
    """The paths whose staged content differs from commit `rev`, or None on any git failure."""
    return _diff_names(cwd, "--cached", rev)


_BAD_BASE_REF = re.compile(r"^-|\.\.|@\{|[\s~^:?*\[\\]|//|/$|\.lock$")
# Where the lane manifest lives inside a commit's tree (the same file land_door_gate reads, GH #nnnn).
_MANIFEST_REL = ".claude/oversight/manifest.json"
# The only land mode whose base is a local branch the lane's sync merge brings in (see `lane_base_ref`).
_LOCAL_MERGE = "local_merge"


def _git_env() -> dict[str, str]:
    """The environment for the merge-scoring git calls: no repo-choosing GIT_* variable (an inherited GIT_DIR must
    not name another repo), no replace refs (a `refs/replace/` entry must not rewrite a commit's parents or tree),
    no prompts, no optional index locks, and no grafts: GIT_GRAFT_FILE names an EMPTY file (os.devnull), so
    `.git/info/grafts` (which rewrites a commit's parents and which GIT_NO_REPLACE_OBJECTS does not stop) is not
    read. An empty file means "no grafts" and, unlike a path that does not exist, cannot be created by the agent."""
    env = {k: v for k, v in os.environ.items() if k not in _lib.GIT_REPO_ENV}
    env.update(
        {
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_OPTIONAL_LOCKS": "0",
            "GIT_NO_REPLACE_OBJECTS": "1",
            "GIT_GRAFT_FILE": os.devnull,
        }
    )
    return env


def _git_out(cwd: str, *args: str) -> tuple[int, str]:
    """`git -C <cwd> <args>` as (returncode, stripped stdout); (-1, "") when git cannot run. Never raises."""
    try:
        proc = subprocess.run(
            [*_GIT, "-C", cwd or ".", *args], capture_output=True, timeout=15, env=_git_env()
        )
    except Exception:
        return -1, ""
    return proc.returncode, proc.stdout.decode("utf-8", "replace").strip()


def _committed_lane(cwd: str) -> dict:
    """The `lane` object of the manifest COMMITTED at HEAD of the main worktree, or {} when it cannot be read.

    The same read as land_door_gate's `_committed_lane` (GH #nnnn): `git --no-replace-objects
    --git-dir=<common dir> show HEAD:.claude/oversight/manifest.json`. The working-tree copy is never consulted:
    an uncommitted edit of it is the agent's own and must not choose the base the merge is judged against. Any
    failure (no git, an unborn HEAD, no committed manifest, not JSON, no `lane` object) is {}. Never raises."""
    try:
        common = _lib.git_common_dir(cwd)
        if not common:
            return {}
        proc = subprocess.run(
            [*_GIT, "--no-replace-objects", f"--git-dir={common}", "show", f"HEAD:{_MANIFEST_REL}"],
            capture_output=True,
            timeout=15,
            env=_git_env(),
        )
        if proc.returncode != 0:
            return {}
        data = json.loads(proc.stdout)
        lane = data.get("lane") if isinstance(data, dict) else None
        return lane if isinstance(lane, dict) else {}
    except Exception:
        return {}


def lane_base_ref(cwd: str) -> str | None:
    """The branch a lane syncs from, or None when merge narrowing must not apply.

    Read from the manifest COMMITTED at HEAD of the main worktree (`_committed_lane`), and only when its
    `lane.land_mode` is `local_merge`, where `lane.base_ref` is a bare local branch name. In `pr` mode (or with a
    missing or unknown mode) the base is a remote-tracking ref (`origin/main`) that `git update-ref` can rewrite
    and that a local branch of the same name shadows, so no merge there is ever narrowed. None also for a missing,
    non-string or implausible base name. Never raises."""
    lane = _committed_lane(cwd)
    if lane.get("land_mode") != _LOCAL_MERGE:
        return None
    base = lane.get("base_ref")
    if not isinstance(base, str) or not base or _BAD_BASE_REF.search(base):
        return None
    return base


def merge_heads_are_lane_base_sync(cwd: str, shas: list[str]) -> bool:
    """True iff every MERGE_HEAD sha is the lane base branch (`lane_base_ref`, `local_merge` mode only) or an
    ancestor of it (`git merge-base --is-ancestor <sha> refs/heads/<base>`), i.e. the merge brings in only the
    base's own, already reviewed commits, AND none is already an ancestor of HEAD. MERGE_HEAD is a plain file
    anyone can write, so a planted sha (a `commit-tree` of the index) is not an ancestor of the base. A real
    merge parent is never already in HEAD (HEAD itself included), and git drops such a parent from a commit made
    without MERGE_MODE, so a planted old commit would otherwise score a mass delete as nothing and leave no
    trace: only an exit code of exactly 1 from the HEAD check means "not an ancestor"; 0 (is an ancestor) and
    every other failure (128, a signal, a timeout) are doubt. The base resolves as `refs/heads/<base>` ONLY,
    with no fall-through to a remote-tracking ref. False on any doubt. Never raises."""
    try:
        base = lane_base_ref(cwd)
        if not base or not shas:
            return False
        ref = f"refs/heads/{base}"
        if _git_out(cwd, "rev-parse", "--verify", "--quiet", ref + "^{commit}")[0] != 0:
            return False
        return all(
            _git_out(cwd, "merge-base", "--is-ancestor", sha, ref)[0] == 0
            and _git_out(cwd, "merge-base", "--is-ancestor", sha, "HEAD")[0] == 1
            for sha in shas
        )
    except Exception:
        return False


def merge_scored_paths(cwd: str) -> list[str] | None:
    """The staged paths a MERGE commit is scored on, or None to score the whole staged index.

    While MERGE_HEAD exists (a merge in progress; NOT a cherry-pick, revert or rebase) a path the index took
    WHOLE from a parent is that parent's own, already reviewed change, not a sweep: in a base-into-lane sync
    merge nearly every staged path is the base's commits. But "the index equals one parent" alone is not enough,
    because a deletion or a revert of the lane's own work also equals the base's version of the path. So a path
    is dropped only when, for some MERGE_HEAD sha, BOTH hold: the index equals that parent's version AND the lane
    had not changed the path since the merge base of HEAD and that parent. As a formula:

        scored = diff(index, HEAD) INTERSECT, over every sha,
                 [ diff(index, sha) UNION diff(merge-base(HEAD, sha), HEAD) ]

    so a `git rm` of the lane's own added files, a revert of its fixes to the base version, and a conflict taken
    `--theirs` all stay counted, as do the lane's conflict resolutions, paths both sides changed that merged
    cleanly (the merged content equals neither parent), and any stray path staged on top. A rename counts as two
    paths (`--no-renames`). Only paths the base changed and the lane did not are dropped.

    Only a merge of the configured lane base is narrowed, and only in `local_merge` mode: MERGE_HEAD holds exactly ONE distinct sha (an octopus is never
    narrowed), the repository is not shallow, and the sha is `refs/heads/<lane.base_ref>` or an ancestor of it and none already an
    ancestor of HEAD (`merge_heads_are_lane_base_sync`), with `lane.land_mode` and `lane.base_ref` read from the
    manifest COMMITTED at HEAD of the main worktree (never the working copy). MERGE_HEAD is just a file, so
    without that bound a planted sha would score as empty.

    Fail closed for this guard: no MERGE_HEAD, an unreadable or malformed MERGE_HEAD, more than one distinct sha, a
    shallow repository, a sha that is not in the base or is already in HEAD, pr mode or an unknown or missing land
    mode, no committed base ref, no merge base for any sha (several, from a criss-cross history, are all used), or ANY failing git call returns None, and the caller
    then scores the full staged set. An error never narrows the set. Never raises."""
    try:
        head_file = _resolve_git_path(cwd, "MERGE_HEAD")
        if not head_file or not os.path.isfile(head_file):
            return None
        with open(head_file, encoding="utf-8", errors="replace") as fh:
            lines = [ln.strip() for ln in fh.read().splitlines() if ln.strip()]
        shas = list(dict.fromkeys(lines))  # one set of git calls per distinct sha
        if len(shas) != 1 or not _SHA_RE.match(shas[0]):
            return None  # only a two-parent sync narrows; an octopus (or an empty file) scores the full set
        # a shallow clone has grafted-off history: ancestry and merge bases cannot be trusted
        rc, shallow = _git_out(cwd, "rev-parse", "--is-shallow-repository")
        if rc != 0 or shallow != "false":
            return None
        if not merge_heads_are_lane_base_sync(cwd, shas):
            return None
        scored = _staged_names_vs(cwd, "HEAD")
        if scored is None:
            return None
        for sha in shas:
            # `--all`: a criss-cross history has several merge bases; the lane's changes are the union since each.
            rc, out = _git_out(cwd, "merge-base", "--all", "HEAD", sha)
            bases = out.split()
            if rc != 0 or not bases or len(bases) > MAX_MERGE_HEADS or not all(_SHA_RE.match(b) for b in bases):
                return None  # no common ancestor: nothing proves the lane left a path alone
            vs_parent = _staged_names_vs(cwd, sha)
            if vs_parent is None:
                return None
            lane_changed: set[str] = set()
            for base_sha in bases:
                since_base = _diff_names(cwd, base_sha, "HEAD")
                if since_base is None:
                    return None
                lane_changed |= since_base
            scored &= vs_parent | lane_changed
        return sorted(scored)
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Event-level decision — isolated so both this module's main() AND the
# consolidated pretooluse_bash dispatcher can reuse the exact same
# scope-gathering + decide() logic without duplicating it.
# ---------------------------------------------------------------------------


def should_guard(ev: dict) -> bool:
    """True iff this event is a Bash `git commit` that WRITES (worth guarding).

    A non-Bash tool, a non-commit command, or a `--dry-run`-only commit is not
    guarded. Never raises: any error degrades to False (allow, unguarded).
    """
    try:
        if _lib.tool_name(ev) != "Bash":
            return False
        return is_git_commit(_lib.bash_command(ev))
    except Exception:  # pragma: no cover - _lib helpers already fail-safe
        return False


def _decide_missing_pathspec(
    seg: dict,
    staged_paths,
    *,
    scope: str | None,
    mid_merge: bool,
    require_pathspec: bool,
    max_files: int = DEFAULT_MAX_FILES,
    max_top_dirs: int = DEFAULT_MAX_TOP_DIRS,
) -> Decision:
    """Decide ONE writing commit segment that has NO explicit `-- <pathspec>`.

    Pathspec is MANDATORY by default -> BLOCK "missing-pathspec", UNLESS one
    of three exemptions applies:
      (i)   mid_merge — a merge/cherry-pick/revert/rebase is in progress (see
            merge_in_progress); git itself refuses a partial commit here, so
            requiring a pathspec would just break real recovery.
      (ii)  seg["allow_empty"] — an --allow-empty commit.
      (iii) not require_pathspec — the CSA_NO_REQUIRE_PATHSPEC=1 operator
            rollback lever.
    Every exemption still falls through to the SAME staged-index scope/sweep
    check decide() performs for any other path set — the exemption lifts
    ONLY the missing-pathspec block itself, never the scope/sweep guard
    (the resulting Decision carries a "pathspec_exempt" detail key naming
    which exemption applied, for operator-facing logging).

    Pure given its precomputed inputs (mid_merge/require_pathspec are
    resolved by the impure caller, decision_for_event).
    """
    exemption: str | None = None
    if mid_merge:
        exemption = "merge-in-progress"
    elif seg.get("allow_empty"):
        exemption = "allow-empty"
    elif not require_pathspec:
        exemption = "no-require-pathspec-env"

    if exemption is None:
        return _block(
            "missing-pathspec",
            {"hint": 'git commit -m "..." -- <path> [<path>...]'},
        )

    result = decide(staged_paths, scope=scope, max_files=max_files, max_top_dirs=max_top_dirs)
    detail = dict(result.detail)
    detail["pathspec_exempt"] = exemption
    return Decision(result.action, result.reason, detail)


def _decide_with_pathspec(
    pathspec: list[str],
    *,
    scope: str | None,
    repo_root: str | None,
    max_files: int = DEFAULT_MAX_FILES,
    max_top_dirs: int = DEFAULT_MAX_TOP_DIRS,
) -> Decision:
    """Decide ONE writing commit segment that DOES carry an explicit
    `-- <pathspec>`.

    A bulk/whole-tree pathspec (see is_bulk_pathspec) is BLOCKed outright.
    Otherwise the pathspec set is judged by SWEEP THRESHOLDS ONLY
    (too-many-files / too-many-top-dirs, via `_sweep_decide`) — deliberately
    NOT the scope check `decide()` applies to the staged-index path.

    Why no scope check here: a commit that names its own paths after `--` has
    ALREADY done the scoping — that is the entire point of "path-scoped
    commits". Re-deriving a scope from the conventional-commit prefix in the
    `-m` message and blocking when a named path's directory doesn't literally
    contain that prefix is both redundant (the pathspec IS the scope
    declaration) and wrong: the prefix is a topic label ("ai_agent"), not a
    literal directory requirement, so a completely normal commit pairing code
    with docs/tests in the same commit (CLAUDE.md-mandated) would otherwise
    false-positive-block. The `scope` parameter is accepted (and still
    threaded through by the caller) for signature symmetry with
    `_decide_missing_pathspec` / logging call-sites, but is intentionally
    unused for the decision itself. Sweep protection (accidental bulk-add)
    still fully applies. Pure given its precomputed `repo_root`.
    """
    del scope  # intentionally unused — see docstring: pathspec already scopes itself
    if is_bulk_pathspec(pathspec, repo_root):
        return _block("bulk-pathspec", {"pathspec": list(pathspec)})
    paths = [_normalize(p) for p in pathspec if p and p.strip()]
    if not paths:
        return _allow("empty-index", {"count": 0})
    return _sweep_decide(paths, max_files=max_files, max_top_dirs=max_top_dirs)


def decision_for_event(
    ev: dict, staged_paths: list[str], repo_root: str | None = None, where: str | None = None
) -> Decision:
    """Decision for a commit event given its already-read staged index.

    Evaluates EVERY writing `git commit` segment of the event's command (see
    writing_commit_segments) — a compound command with more than one writing
    segment (`git commit -m a -- x && git commit -m b`) is judged segment by
    segment, FIRST violation wins, exactly like every other gate in this hook
    suite.

    `where`, when the caller already resolved the directory the commit runs in (the dispatcher passes
    `_lib.resolve_git_cwd`'s answer: `cd`, `env -C`, `git -C`), is the directory `merge_in_progress` and the lazy
    repo-root lookup read; None reads the event's own cwd, as before (#nnnn part a, R2).

    `repo_root`, when the caller already resolved it (the common case: the
    pretooluse_bash.py dispatcher resolves it once for several gates — see
    resolve_block), is reused as-is; otherwise it is resolved lazily, at most
    once, ONLY when some segment actually needs it (a pathspec present that
    might be an absolute repo-root path) — the common relative-pathspec /
    no-pathspec case never pays for that subprocess call. `merge_in_progress`
    is likewise resolved lazily, at most once, only when some segment has no
    pathspec at all.

    The staged index itself is passed in by the caller (the ONLY impure step
    the caller must perform, via read_staged_paths) so this function's own
    control flow stays simple and unit-testable independent of a real repo.

    The one exception is a MERGE in progress: for a pathspec-less commit this
    function asks merge_scored_paths (impure, lazy, at most once) for the
    staged paths that differ from every parent and passes THAT set to the pure
    decision instead of the full index; None from it (not a merge, or any git
    failure) keeps the full staged set.

    Never raises: any unexpected error degrades to an ALLOW so a crashing
    guard cannot break the agent.
    """
    try:
        command = _lib.bash_command(ev)
        where = where or _lib.cwd(ev)
        segments = writing_commit_segments(command)
        if not segments:
            return _allow("no-writing-commit-segment")

        env_scope = os.environ.get("CSA_COMMIT_SCOPE", "").strip() or None
        require_pathspec = require_pathspec_from_env()

        merge_state: dict = {}
        root_state: dict = {}
        scored_state: dict = {}

        def _mid_merge() -> bool:
            if "v" not in merge_state:
                merge_state["v"] = merge_in_progress(where)
            return merge_state["v"]

        def _staged_for(mid_merge: bool):
            # While a MERGE is in progress score only the paths differing from
            # every parent (merge_scored_paths); None (not a merge / any git
            # failure) keeps the full staged set. Resolved at most once.
            if not mid_merge:
                return staged_paths
            if "v" not in scored_state:
                scored_state["v"] = merge_scored_paths(where)
            scored = scored_state["v"]
            return staged_paths if scored is None else scored

        def _resolved_root() -> str | None:
            if "v" not in root_state:
                root_state["v"] = repo_root or (_repo_root(where) or None)
            return root_state["v"]

        decision = _allow("no-writing-commit-segment")
        for seg in segments:
            seg_scope = env_scope if env_scope is not None else scope_from_message(seg["message"])
            pathspec = seg["pathspec"]
            if pathspec:
                decision = _decide_with_pathspec(pathspec, scope=seg_scope, repo_root=_resolved_root())
            else:
                mid_merge = _mid_merge()
                decision = _decide_missing_pathspec(
                    seg,
                    _staged_for(mid_merge),
                    scope=seg_scope,
                    mid_merge=mid_merge,
                    require_pathspec=require_pathspec,
                )
            if decision.action == "BLOCK":
                return decision
        return decision
    except Exception:  # pragma: no cover - decide()+helpers are fail-safe
        return _allow("decision-error")


# ---------------------------------------------------------------------------
# Deny message — reason-aware, shared by this module's own main() AND the
# pretooluse_bash.py dispatcher's gate-3 wiring, so an operator sees the same
# prescriptive text regardless of which entry point emitted it.
# ---------------------------------------------------------------------------


def deny_message(decision: Decision) -> str:
    """The operator-facing PreToolUse deny message for a BLOCK Decision."""
    if decision.reason == "missing-pathspec":
        return (
            "check_staged_scope: blocked commit (missing-pathspec). "
            "Path-scoped commits are mandatory. Stage explicit paths and "
            'commit with: git commit -m "..." -- <path> [<path>...]. '
            "See ~/.claude/.enforcement/log.jsonl."
        )
    if decision.reason == "bulk-pathspec":
        return (
            "check_staged_scope: blocked commit (bulk-pathspec). "
            "'git commit -- .' (or another whole-tree pathspec) is never a "
            "substitute for real path scoping. Name the exact paths this "
            "commit is about. See ~/.claude/.enforcement/log.jsonl."
        )
    return (
        f"check_staged_scope: blocked commit ({decision.reason}). "
        "The index would sweep files outside this change's scope. "
        "Stage only the paths this commit is about "
        "(git restore --staged <unrelated>), then retry. "
        "See ~/.claude/.enforcement/log.jsonl."
    )


# ---------------------------------------------------------------------------
# THIN main().
# ---------------------------------------------------------------------------


def _dryrun_mode() -> bool:
    return os.environ.get("CSA_STAGED_SCOPE_DRYRUN", "") == "print"


def _emit_dry(action: str) -> None:
    print(action)


def main() -> int:
    """Read the event, decide, emit/log, exit 0. Deny is via JSON, never code."""
    try:
        # Master OFF switch. In dryrun, still report ALLOW so tests see the no-op.
        if _lib.disabled():
            if _dryrun_mode():
                _emit_dry("ALLOW")
            return 0

        ev = _lib.read_event()
        command = _lib.bash_command(ev)
        where = _lib.cwd(ev)

        # Only gate the Bash tool, and only a writing `git commit`.
        if not should_guard(ev):
            if _dryrun_mode():
                _emit_dry("ALLOW")
            return 0

        staged = read_staged_paths(where)
        decision = decision_for_event(ev, staged)

        if _dryrun_mode():
            _emit_dry(decision.action)
            return 0

        if decision.action == "BLOCK":
            enforce = _lib.enforcing(where)
            _lib.log(
                HOOK_NAME,
                "would-block",
                reason=decision.reason,
                command=command[:2000],
                enforce=enforce,
                **decision.detail,
            )
            if enforce:
                _lib.emit_pretooluse_deny(deny_message(decision))
            # log-only default: allow silently.
            return 0

        # ALLOW path — nothing to emit.
        return 0
    except Exception:
        # Degrade OPEN: a crashing guard must never break the agent.
        if _dryrun_mode():
            try:
                _emit_dry("ALLOW")
            except Exception:  # pragma: no cover - printing a constant cannot fail
                pass
        return 0


if __name__ == "__main__":  # pragma: no cover - exercised via subprocess in tests
    sys.exit(main())
