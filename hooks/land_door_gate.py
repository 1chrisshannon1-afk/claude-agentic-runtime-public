#!/usr/bin/env python3
"""land_door_gate — gate 2c of the PreToolUse:Bash dispatcher: one door for landing.

In a repo whose lane manifest (`<repo>/.claude/oversight/manifest.json`, as committed at HEAD of the main
worktree: see WHICH MANIFEST) says
`lane.land_mode: "local_merge"`, a branch reaches the base branch only through `lane.sh land`
or `lane.sh land-recover`. The hooks see only the Bash command line, never the git processes
`lane.sh` spawns, so `lane.sh` is exempt by construction; this gate denies the TYPED git forms
that would be a second door:

  main tree of the repo (git-dir == git-common-dir):
    * `git merge` (any arguments, except the bare undo forms `--abort` and `--quit`)
    * `git pull`
    * `git revert` with `-m` / `--mainline`
    * `git read-tree` with `-u`, `-m` or `--reset`
    * `git update-ref` on `refs/heads/<lane.base_ref>` or on `HEAD` (which is that branch in the
      main tree), or in the `--stdin` form whose refs the hook cannot see
    * `git commit-tree`
    * `git symbolic-ref HEAD <ref>` (switches branches without `checkout`)
    * `git cherry-pick` and `git am` (they put commits on the branch like a merge; the undo and skip
      forms `--abort`, `--quit` and `--skip` are allowed)
    The message is "use lane.sh land, or do it in a lane".
  a lane worktree: all of the above are allowed (a lane merges freely), except `git update-ref` on
    `refs/heads/<lane.base_ref>` (also `--stdin`, whose refs the hook cannot see), which is a door in
    every tree, and that a lane whose HEAD resolves to `refs/heads/<lane.base_ref>` is the main tree
    (see WHICH TREE). A lane may still update its own refs (`update-ref refs/heads/lane-a ...`).
  anywhere in the repo, main tree or lane:
    * `git merge --continue`, `git cherry-pick --continue`, `git am --continue` (`--resolved`, `-r`) and
      their unambiguous abbreviations: finish with `git commit` so gate 3b reviews the commit (for `am`:
      `git am --abort` and redo the work), because the continue form commits without the pre-commit review.
    * `git symbolic-ref HEAD refs/heads/<lane.base_ref>` (the base branch named, or an expansion that may
      name it): a lane pointed at the base branch could otherwise merge into it.

`pr`-mode repos, repos whose manifest has no `lane.land_mode` key and repos with no readable
manifest are unchanged: a missing or misshapen manifest reads as `pr` (a committed one that is not JSON
falls back to the checked-out copies, see WHICH MANIFEST), and only the exact value `local_merge` arms the door.

BACKSTOP. This gate is the FAST guard, advisory by nature: it reads one Bash command line and can be
bypassed by any spelling it cannot parse. The enforcement is at the ref level, in
`scripts/lane_reftx_guard.py`, run by the `reference-transaction` hook that
`scripts/lane_reftx_install.py` (`lane.sh land-guard install`) puts in the repo's hooks directory: in
`local_merge` mode it refuses, in the `prepared` state, any update of the base ref that is not
`lane.sh land` (a token plus nonce for the exact old and new ids) or an ordinary commit or amend in the
only tree that has the base checked out. A move that skips hooks (`-c core.hooksPath=...`, `git branch -C`
over the base, a deleted shim) is not prevented but is found afterwards by `scripts/lane_reftx_audit.py`
against the hash-chained base-move log. The exact list of what neither sees is in
`docs/runbooks/land_guard.md`. The door's denials and the hook's refusals are independent: a door denial
does not mean the hook is installed, and the hook does not read this gate's reasons.

WHICH TREE. Each git segment is resolved to its own directory: the leading `cd <dir> &&`
prefix, then every `git -C <dir>` of that segment. The tree is a lane worktree when
`git rev-parse --git-dir` differs from `--git-common-dir` (what git itself means by a linked
worktree; it equals the plan's "show-toplevel is not the common dir's parent" for an ordinary
repo and also keeps a separate-git-dir or submodule main tree from reading as a lane). A lane whose
HEAD resolves to the base branch (`git rev-parse --symbolic-full-name HEAD` is `refs/heads/<base_ref>`,
which `git symbolic-ref HEAD refs/heads/<base_ref>` reaches without `checkout`) is read as the main
tree; a HEAD git cannot resolve reads the same way (fail closed).
When the directory cannot be proven (a `cd` that is not a leading `&&` chain, `cd -`, a `$VAR`
directory, a `git -C` value the shell expands (`$VAR`, `$(...)`, a backtick, a glob, `~user`),
`env -C`, `--git-dir` / `--work-tree`, or the NAME `GIT_DIR` / `GIT_WORK_TREE` anywhere in the command
text: `GIT_DIR=`, `export GIT_DIR`, `read GIT_DIR`, `printf -v GIT_DIR`, inside a nested `bash -c`), the
segment is treated as the main tree of whatever repo the best-guess directory is in, and of the working
directory's repo too: with GIT_DIR set git ignores what `-C` names, so a `-C` at a non-repo directory or
at a repo that has no door is no proof of "no landing". A resolved directory that does not exist (an
expansion the parse missed) falls back to the working directory's repo, read as the main tree.

REDIRECTIONS. A redirection before the program word (`2>/dev/null git merge x`, `>out git ...`,
`</dev/null git ...`, `&>/dev/null git ...`, `2>&1 git ...`) is ordinary shell and `git` still runs;
`_lib.strip_leading_redirections` and `_lib.unwrap_command` (every pass of its loop) see through it, and
`_lib._split_segments` does not cut a command at the `&` of `>&`, `<&` or `&>`.

HEAD WRITES. A lane lands on the base branch by writing its HEAD file (`<common dir>/worktrees/<lane>/HEAD`)
and then merging. When an earlier command of the same line writes under a git directory (a redirect, `tee`,
`cp`, `mv`, `ln`, `install`, `rsync`, `dd of=`, `truncate`, `touch` or `sed -i` whose target has a `.git`
component or is a file named HEAD), every git command after it is read as the main tree. Commands in a
later tool call are seen by the HEAD check (see WHICH TREE).

WHAT IS THE SUBCOMMAND. `argv[1]` after the global options. If it holds a shell-expansion character
(`$`, a backtick or substituted command, `*`, `?`, `[`: `git $'merge'`, `git $X`, `git ${X:-merge}`,
`git $'\\155erge'`) the real verb is unknowable and the segment is a main-tree landing whether or not the
command text names a verb. An inline alias (`-c alias.<name>=<value>`, also `-calias.x=...`, the name
case-folded, chains followed up to five deep) is classified by the alias value's own verb; a `!` shell alias,
an alias whose key or value the shell expands, a loop, `--config-env` and an alias defined through
`GIT_CONFIG_COUNT` / `GIT_CONFIG_KEY_<n>` / `GIT_CONFIG_PARAMETERS` next to the word "alias" are a
main-tree landing. A builtin wins over an alias of the same name in git, so `-c alias.merge=status merge`
is a typed merge. The same holds for the other words the rules read. A program word the shell builds
(`$(echo git) merge`, `G=git; $G merge`, `${G:-git} merge`, `$'git' merge`) is a main-tree landing when
the command names a landing verb; an `update-ref` ref, a `symbolic-ref` HEAD word, a `revert` / `read-tree`
option or a `--continue` (`merge`, `cherry-pick`, `am`) the shell builds is read as the dangerous value
(a `merge` argument that merely may BEGIN with `-` is not: git's `--continue` takes no other arguments,
so `git merge origin/$B` and `git merge --ff-only $B` stay allowed in a lane).

SHELLS FED A SCRIPT. A shell with no `-c` body and no script operand (or with `-s`) reads standard input.
A here-string body is walked as commands; a heredoc body is walked as commands when a shell opens it
(an inert body for `cat` is not). A pipe into a shell, or `eval "$(...)"` / `bash -c "$(...)"` whose body
the parse cannot read, is a main-tree landing (in a lane too) when the command text names git and a
landing verb, and is allowed otherwise.

MASKING AND BACKSTOPS. Before the text is split into commands, `$(...)` and backtick substitutions are
replaced by a placeholder and their bodies are walked as commands of their own (same directory); single
quotes (text), double quotes (a `'` there is a literal and a substitution still runs), backslash escapes
and heredocs (a quoted-delimiter body is inert; a live body keeps only its substitutions) are tracked, so
an apostrophe earlier in the command cannot hide a later `git -C $(pwd) merge`. Three backstops fail closed
when the parse could have lost the verb: a segment that does not tokenize but names git and a landing
verb; a `git` with globals and no subcommand left while the text names a landing verb; and a stray
segment that is the tail of a split substitution (`pwd) merge x`) or starts with a landing verb.

WHICH MANIFEST. The manifest COMMITTED at HEAD of the main worktree decides, and the installed reftx shim can
only add to it (GH #nnnn): `git --git-dir=<common dir> show HEAD:.claude/oversight/manifest.json`, the commit the
reftx installer and `scripts/lane_reftx_audit.py` read (`committed_manifest`): the source the backstop is installed
from (the backstop itself runs on the base baked into the shim at install, so a committed `base_ref` change moves
the door at once and the backstop after a reinstall; the doctor's drift check reports the gap).
`lane.land_mode: "local_merge"` there arms the door and `lane.base_ref` there is the base it guards. While git can
read that commit, what a working tree holds changes nothing: a dirty, deleted or broken manifest in the main
worktree cannot disarm the door or point it at another base, a stale lane copy cannot disarm it, and an
uncommitted or lane-only `local_merge` cannot arm it. No manifest committed, or a committed one that is not
local_merge, is pr. The read removes the repo-choosing git variables from its environment and uses
`--no-replace-objects`. THE SHIM ARMS WHATEVER THE COMMITTED READ SAYS: when the installed reftx shim
(`<common dir>/hooks/reference-transaction`, read with no git call) bakes `MODE='local_merge'`, the door is armed
and the base guarded is the committed `base_ref` ONLY while the main worktree's `.git/HEAD` (a plain file read)
names the branch the shim baked (`ref: refs/heads/<BASE>`, an exact case-sensitive compare); with HEAD anywhere else
(pointed at another branch, a case variant of it, or detached) the committed read is whatever that branch holds, so it is treated as unreadable and the shim's `BASE`
is the base guarded. The backstop enforces that baked mode and base regardless of any manifest, so the fast gate
only agrees with it; this is also what keeps the door armed, on the real base, when the main worktree's
`.git/HEAD` is pointed at a branch whose manifest says pr, has none, or says local_merge with ANOTHER base. When the committed
copy cannot be read (git cannot answer: no git, a timeout, an unborn or broken HEAD, a broken `config.worktree`; or
the committed file is not valid JSON) the door falls back, after the shim, to the checked-out copies at the main
root and the lane top (any of them saying local_merge arms it; the first `base_ref` found is the base). The
fallbacks never disarm anything, but they are only as strong as those signals: see BYPASS. With no `base_ref`, any
`refs/heads/*` update-ref counts as the base. With NO shim baking local_merge, a commit that changes the manifest
takes effect once it is HEAD of the main worktree, so the flip to or from local_merge is a commit on the base
branch (reviewed like any other), or a repoint of the main worktree's HEAD (see BYPASS). With the shim installed
the door cannot be disarmed by the manifest at all: only `lane.sh land-guard` (uninstall or reinstall) moves it.

BYPASS (the door disarmed without a commit). With NO installed reftx shim baking local_merge (no shim, a shim
baking pr, or a repo whose hooks directory moved with `core.hooksPath`, which finding the shim would need git for),
one interpreter write can disarm this fast gate for the real base, and the shim is what closes all three routes:
(1) the main worktree's `.git/HEAD` pointed at any other existing branch whose committed manifest says pr or has
none (for example `ref: refs/heads/other`; it is not in the HEAD-WRITES list, and a typed
`git update-ref --no-deref HEAD`, `symbolic-ref HEAD`, `checkout` and `switch` are denied) makes the committed read
readable but pr, so nothing arms it; (1b) the same write at a branch whose committed manifest says local_merge with
ANOTHER `base_ref` (or a detached HEAD there) makes the door guard that other base instead of the real one; (2) a `.git/HEAD` naming a branch that does not exist, or a bad line in `<common dir>/config.worktree` (with
`extensions.worktreeConfig` set), makes the committed read indeterminate, and with the checked-out manifests (edited
with ordinary file writes) saying pr the fallback finds nothing to arm. With the shim installed
(`lane.sh land-guard install`) all three stay armed on the shim's base: the redirected HEAD (a case variant such as
`refs/heads/WORK/BASE` included: git's packed-refs lookup is case sensitive) is not byte for byte the
baked branch, so the shim's `BASE` is the base guarded, and the reftx backstop (which runs on the base baked at
install) holds either way. Not closed even with the shim: a shim whose baked BASE is not a `refs/heads/` ref (a
degraded shim: there is no branch to compare HEAD with, so the committed `base_ref` is used as before). Writing
under `.git/` by an interpreter is the same class as the interpreter limit under
Known limits.

FAILS CLOSED on its own error inside a local_merge repo (an unreadable git, a bug in the parse):
the error becomes a block `gate-internal-error:<ExceptionType>` when the installed shim bakes local_merge or the
committed manifest says it (found with no git call to locate the repo; the checked-out manifests, the main root's
and the nearest one, decide only when the committed one cannot be read), and an allow when it does not (or there is none), so a broken gate never
hides a landing verb in a local_merge repo and never touches any other repo. Like gate 2b it is a
git_state=False gate: no CSA_ALLOW_GIT_STATE_OPS escape. Rollback lever, read from the hook's OWN
environment (so only the operator can set it): CSA_NO_LAND_DOOR=1. CSA_DISABLE_HOOKS=1 is the master switch.

Known limits (not closed here): a typed ref update through a verb outside the list (`git branch -f`,
`git fetch . src:<base>`, `git push . src:<base>`, and `git rebase` / `git reset` / `git checkout` that
gate 1 owns), a direct write to a worktree's
HEAD file by a command the HEAD-WRITES list does not know (an interpreter, a script; the check reads HEAD,
so the NEXT tool call is seen), a script file a shell runs (`bash run.sh`, written earlier), and an agent COMMITTING a manifest flip on the base branch (the door follows the committed manifest; the
reftx backstop and the audit see that commit as a base move). Invisible
to every command-line gate: a git ALIAS DEFINED IN A CONFIG FILE (`~/.gitconfig`, the repo's `.git/config`,
a file named by `GIT_CONFIG_GLOBAL`), an environment the command takes from a file (`source <envfile>`
that sets GIT_DIR or an alias), and an interpreter that spawns git. `sudo`, `nice`, `nohup`, `timeout`, `exec`, `time`, `xargs`,
`find -exec`, subshells and braces are unwrapped. Two SEPARATE walks cover a program that runs its
arguments but is not on that list (B-4.3-r3-3, "polarity A"). (1) Whitespace arguments are walked as a
command line ONLY for the closed runner list `_RUNNERS` (`watch`, `script`, `flock`, `caffeinate`,
`chronic`, `parallel`, `entr`; a shell's `-c` body is read by `_lib.nested_command`): `watch "git merge
x"`, `script -c "cd . && git merge x"`. A program outside the list that merely carries text (`gh issue
create --body 'git merge notes'`, `curl -d`, `jq`, `scp`, any unknown CLI) is never walked, so filing an
issue or a comment that quotes a landing command is not a landing. (2) The first git-named token starts a
git command (`stdbuf -oL git merge`, `arch -arm64 git merge`, a shell function), read like any other;
`_TEXT_ONLY` (echo, grep, man, which, cat, ...) and `_DATA_CARRIERS` (`ssh`, `gh`, `curl`, `jq`, `sed`,
`awk`, ...) skip it, so `ssh host git pull` (a pull on another machine) is allowed. A runner or wrapper
outside both lists and hidden behind a text argument is a documented limit (the reference-transaction
backstop of the 4.3 redesign is the control for it; see DESIGN_4_3_REFTX.md). Inline aliases are NOT invisible (see
WHAT IS THE SUBCOMMAND).

Rework round 2 behaviour: brace lists and ranges (`{a,b}`, `{1..3}`) count as expansions, while
`@{u}` and `HEAD^{tree}` do not; the landing-verb backstops read DEQUOTED text (`mer''ge`, `$'git'`);
a leading zsh `=git` is stripped here and in `_lib`; a global option the gate does not know fails
closed; the GIT_DIR name split by quotes or an escape is matched dequoted, and an env-changing builtin
with an expanded name part taints later commands; a LITERAL `--git-dir` / `GIT_DIR` decides by the repo
it names, from any cwd (the cwd fallback stays for expanded values; a work tree alone stays unprovable);
`git symbolic-ref <any ref> <base>` is denied in every tree, `update-ref` without `--no-deref` resolves
symbolic refs, and `symbolic-ref HEAD <x>` taints later commands of the same line. Remaining limits:
a git directory reached only through an environment file or a config alias, and a program whose
arguments are not text at all (an encoded blob an interpreter decodes).

Rework round 3: a command that STARTS with a brace list (`{git,merge,lane-a}`) is one expansion word, so
`_lib._split_segments` no longer cuts it at `{` and `}` as a brace group (`_brace_expansion_end`): it reaches the
program-word rule above and reads as a landing in the main tree, in a lane too. An
ANSI-C string the reader decodes exactly (`$'merge'`, `$'\\155erge'`) is the literal word; one it cannot decode
(`$'\\cM'`, `\\M-`) reads as an expansion, so the lane is no shelter. (That sentence describes `_lib`'s reader. This
module's own backstops, `_has_verb` and `_names_landing`, decode `$'...'` with `_ansi_c_bytes`, which keeps an unknown
escape as literal text instead of giving up, and reads the line in the bash and zsh dialects (the zsh one also covers bash 3.2's
literal `\\u0000`), reading the regex pairing once and, per dialect, every `$'` start and the shell's quote-aware pairing; GH #nnnn.)
The brace reader is one linear pass per command,
so a long run of braces costs one scan, not one per brace.

GATE 1 (`block_branch_ops`, which reads `_lib.git_segments`) and a program word the shell builds (#nnnn cycle 2,
B-R4-1; GH #nnnn). `git_segments` returns the untokenizable sentinel, which gate 1 refuses, when the program word is
built by the shell (`git$(:)`, `git``, `gi${x}t`, `g`:`it`, `$G`, `${G:-git}`, `$(echo git)`, and two or more substitutions with
nothing between them: `git$(:)$(:)`, `$(echo g)$(echo it)`) or is the fragment of a
brace list cut at a substitution (`{git$(:),reset,--hard,HEAD}`) AND the same command, rejoined across the cut, carries
a guarded git subcommand (checkout, switch, stash, reset, rebase, worktree, restore, clean, push, commit, `branch -d/-D/--delete`,
a bulk `add`). A built program word with no such verb behind it is allowed, except that its `-c` body is read as a shell
body: `$X -c <a body that is, or hides, a guarded git command>` is refused whatever `$X` turns out to be (`$GREP -c 'git reset'
log` too) and a body that names no guarded git subcommand (`"$PY" -c 'print("git")'`) is allowed. None of this runs unless
the hook entry reaches it: `bash_gate.sh` hands a payload to python when it holds a `$` or a backtick and a guarded
subcommand word (or a landing verb of this gate), so a command with no literal `git` (`$G reset --hard`,
`{gi${x}t,reset,--hard,HEAD}`, `G=gi; ${G}t merge x`) reaches both gates. `tests/test_block_branch_ops.py` pins a deny for EACH of
those program-word shapes with four verb tails (reset, branch -D, checkout, push), bare, inside `bash -c`, `sh -c`, `zsh -c`,
`/bin/bash -c` and through `eval`, on the gate and end to end through the real `bash_gate.sh` and dispatcher, plus the
dispatcher chain and the `-c` body of a shell whose own name is built.
NOT covered by that fix, and not claimed closed: a SUBCOMMAND the shell builds behind a static git (`git $X --hard`,
`git ${x:-reset} --hard`, `git {reset,--hard}`); a built program word behind `xargs`; a command substitution
inside DOUBLE QUOTES (`echo "$( gi${x}t reset --hard )"`, a gap a plain static `echo "$(git reset --hard)"` shares
because `git_segments` walks no segment inside a double-quoted body); a substitution nested inside a backtick
substitution; a verb the shell builds or splits with a substitution; a script file; and a program name built by a glob, an
alias or a function. This gate's own landing rules (above) are separate: they read the program word and the verb themselves.

PURE: `decision(command, cwd) -> (block, reason)` runs one `git rev-parse` (two when the directory is not
a work tree) and one `git show` of the committed manifest (plus an `ls-tree` when there is none) per
distinct directory that holds a candidate verb, reads the checked-out manifests only in the fallback above,
and nothing else.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import stat
import subprocess
import sys
from collections.abc import Iterator
from typing import NamedTuple

_HOOKS_DIR = os.path.dirname(os.path.abspath(__file__))
if _HOOKS_DIR not in sys.path:
    sys.path.insert(0, _HOOKS_DIR)

import _lib  # noqa: E402  (import after sys.path shim, mirroring the other hooks)

HOOK_NAME = "land_door_gate"
# Reason prefix of the fail-CLOSED branch; the exception's class name follows a colon.
INTERNAL_ERROR_REASON = "gate-internal-error"
# Per-gate rollback lever, read from the hook's own environment.
LEVER = "CSA_NO_LAND_DOOR"
LAND_MODE = "local_merge"
# Where the lane manifest lives, relative to a worktree root and inside a commit's tree.
MANIFEST_REL = ".claude/oversight/manifest.json"
# The git variables that choose a repository, a work tree or an object store. The committed-manifest read
# names its git directory itself (`--git-dir=`), so none of them may redirect it.
_GIT_REPO_ENV = _lib.GIT_REPO_ENV  # defined once in _lib, shared with `_lib.git_common_dir`

REASON_MERGE = "land-door-merge"
REASON_MERGE_CONTINUE = "land-door-merge-continue"
REASON_PULL = "land-door-pull"
REASON_REVERT = "land-door-revert-mainline"
REASON_READ_TREE = "land-door-read-tree"
REASON_UPDATE_REF = "land-door-update-ref"
REASON_COMMIT_TREE = "land-door-commit-tree"
REASON_SYMBOLIC_REF = "land-door-symbolic-ref"
REASON_CHERRY_PICK = "land-door-cherry-pick"
REASON_CHERRY_PICK_CONTINUE = "land-door-cherry-pick-continue"
REASON_AM = "land-door-am"
REASON_AM_CONTINUE = "land-door-am-continue"

_VERBS = frozenset(
    {
        "merge",
        "pull",
        "revert",
        "read-tree",
        "update-ref",
        "commit-tree",
        "symbolic-ref",
        "cherry-pick",
        "am",
    }
)
# `merge-base` is a different, read-only subcommand: `\b` fires at its hyphen, so without the lookahead any command
# that merely mentions `git merge-base` names a landing verb and trips every fail-closed backstop below.
_VERB_RE = re.compile(
    r"\b(?:merge(?!-base\b)|pull|revert|read-tree|update-ref|commit-tree|symbolic-ref|cherry-pick|am)\b"
)
_CD_PROGRAMS = frozenset({"cd", "pushd", "popd"})
# A repo-selecting environment prefix, and `env -C <dir>` / `env --chdir <dir>`: either moves the
# command to a directory the hook cannot see.
# Matched ANYWHERE in the command text (`export GIT_DIR`, `read GIT_DIR`, `printf -v GIT_DIR`, a nested
# `bash -c`), not only as `GIT_DIR=`: any mention makes the directory unprovable.
_ENV_REPO_RE = re.compile(r"\bGIT_(?:DIR|WORK_TREE)\b")
# A git alias defined through the environment (`GIT_CONFIG_COUNT` + `GIT_CONFIG_KEY_<n>=alias.x`, or
# `GIT_CONFIG_PARAMETERS`) next to the word "alias": a subcommand that is not a landing verb may be one.
_ENV_ALIAS_RE = re.compile(r"\bGIT_CONFIG_(?:COUNT|PARAMETERS|KEY_\d+)\b")
_ENV_CHDIR_RE = re.compile(r"\benv(?:\s+(?:-[A-Za-z-]\S*|\w+=\S*))*?\s+(?:-C|--chdir)\b")

_WHAT = {
    REASON_MERGE: "git merge",
    REASON_PULL: "git pull",
    REASON_REVERT: "git revert -m",
    REASON_READ_TREE: "git read-tree -u/-m/--reset",
    REASON_UPDATE_REF: "git update-ref on the base branch",
    REASON_COMMIT_TREE: "git commit-tree",
    REASON_SYMBOLIC_REF: "git symbolic-ref HEAD <ref>",
    REASON_CHERRY_PICK: "git cherry-pick",
    REASON_AM: "git am",
}


class _Hit(NamedTuple):
    """A landing verb found in one git argv. `everywhere`: denied in a lane worktree too. `ref_check`:
    the verb is a ref update, denied only when `ref` is the base branch (None: the ref cannot be seen)."""

    reason: str
    everywhere: bool = False
    ref_check: bool = False
    ref: str | None = None
    base_door: bool = (
        False  # symbolic-ref HEAD <ref>: also denied in a lane when <ref> is the base branch
    )
    # symbolic-ref <ref> <target> where <ref> is not HEAD: denied only through base_door (a ref made to point
    # at the base branch is a second name for it), never as a bare main-tree verb.
    door_only: bool = False
    # update-ref with --no-deref: it updates the symbolic ref itself, not the branch it points at.
    no_deref: bool = False


class _Seg(NamedTuple):
    argv: list[str]
    where: str
    unknown: bool  # the directory could not be proven: the segment is read as the main tree
    # literal GIT_DIR values exported earlier on the line: the command may be running against any of them,
    # so each is judged as well (in addition to `where`)
    also: tuple[str, ...] = ()


class _Land(NamedTuple):
    local_merge: bool
    is_lane: bool
    base_ref: str


def _long_opt(arg: str, full: str, min_len: int) -> bool:
    """True when `arg` is `full` or an unambiguous git abbreviation of it (git's parse-options accepts
    `--cont` for `--continue`), with an optional `=value`. `min_len` is the shortest prefix no other
    option of the same command shares."""
    name = arg.split("=", 1)[0]
    return name.startswith("--") and len(name) >= min_len and full.startswith(name)


def _long_opt_any(args: list[str], full: str, min_len: int) -> bool:
    return any(_long_opt(a, full, min_len) for a in args)


def _literal_prefix(text: str) -> str:
    """The part of `text` before the first shell-expansion character or substituted command: what the word
    starts with whatever the expansion turns into."""
    cut = len(text)
    for i, c in enumerate(text):
        if c in _SHELL_EXPANSION_CHARS:
            cut = i
            break
    at = text.find(_SUBST)
    if at >= 0:
        cut = min(cut, at)
    brace = _BRACE_RE.search(text)
    if brace is not None:
        cut = min(cut, brace.start())
    return text[:cut]


def _may_become_option(arg: str, fulls: tuple[str, ...] = ()) -> bool:
    """True when `arg` holds a shell expansion and may expand to an option word: with `fulls`, to one of those
    long options or an abbreviation of it (its literal prefix is a prefix of one of them); without, to any
    option (its literal prefix is empty or starts with `-`)."""
    if not _has_expansion(arg):
        return False
    prefix = _literal_prefix(arg)
    if fulls:
        return any(f.startswith(prefix) for f in fulls)
    return prefix == "" or prefix.startswith("-")


def _revert_mainline(args: list[str]) -> bool:
    for a in args:
        if a == "--":
            return False
        if _may_become_option(a):  # `git revert $M x`: the shell may build `-m`
            return True
        if a.startswith("--"):
            if _long_opt(a, "--mainline", 3):
                return True
        elif len(a) > 1 and a[0] == "-":
            for ch in a[1:]:
                if ch == "m":
                    return True
                if (
                    ch in "XS"
                ):  # the rest of the bundle is the option's value (`-Xrename-threshold=50`)
                    break
    return False


def _read_tree_updates(args: list[str]) -> bool:
    for a in args:
        if a == "--":
            return False
        if _may_become_option(
            a
        ):  # `git read-tree $F x`: the shell may build `-u`, `-m` or `--reset`
            return True
        if a.startswith("--"):
            if _long_opt(a, "--reset", 5):
                return True
        elif len(a) > 1 and a[0] == "-" and any(ch in "um" for ch in a[1:]):
            return True
    return False


def _update_ref_target(args: list[str]) -> tuple[str | None, bool]:
    """(the ref being updated, whether the refs come from --stdin)."""
    stdin = False
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--":
            return (args[i + 1] if i + 1 < len(args) else None), stdin
        if a == "-m":  # the reflog message is a separate value
            i += 2
            continue
        if a == "--stdin":
            stdin = True
        elif not (len(a) > 1 and a[0] == "-"):
            return a, stdin
        i += 1
    return None, stdin


def _symbolic_ref_set(args: list[str]) -> tuple[str, str] | None:
    """(the ref being made symbolic, the ref it is pointed at) for `git symbolic-ref <ref> <target>`, or None
    when the args are not the set form (a read or a delete has one positional). One positional word holding an
    expansion (`{HEAD,refs/heads/x}`, `$REFS`) may become both words, so it reads as both."""
    positional: list[str] = []
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--":
            positional.extend(args[i + 1 :])
            break
        if a == "-m":
            i += 2
            continue
        if not (len(a) > 1 and a[0] == "-"):
            positional.append(a)
        i += 1
    if len(positional) >= 2:
        return positional[0], positional[1]
    if len(positional) == 1 and _has_expansion(positional[0]):
        return positional[0], positional[0]
    return None


def _am_resolves(args: list[str]) -> bool:
    """`git am --continue` / `--resolved` / `-r` (and bundles holding `r`): commits the patch in hand."""
    for a in args:
        if a == "--":
            return False
        if a.startswith("--"):
            if _long_opt(a, "--continue", 5) or _long_opt(a, "--resolved", 10):
                return True
        elif len(a) > 1 and a[0] == "-":
            for ch in a[1:]:
                if ch == "r":
                    return True
                if ch in "CpS":  # the rest of the bundle is the option's value
                    break
    return False


def _classify(argv: list[str]) -> _Hit | None:
    """The landing verb in one git argv (["git", <subcommand>, <args...>]), or None. Repo-independent."""
    sub, args = argv[1], argv[2:]
    if sub == "merge":
        if any(_long_opt(a, "--continue", 5) for a in args):
            return _Hit(REASON_MERGE_CONTINUE, everywhere=True)
        # `C=--continue; git merge $C`: the shell builds the option. `git merge --continue` takes NO other
        # argument (git dies "--continue expects no arguments"), so an expansion can only be it when every
        # argument is an expansion (a literal one, even `''`, rules it out).
        if all(_has_expansion(a) for a in args) and any(
            _may_become_option(a, ("--continue",)) for a in args
        ):
            return _Hit(REASON_MERGE_CONTINUE, everywhere=True)
        if args in (["--abort"], ["--quit"]):  # the undo forms: they cannot land anything
            return None
        return _Hit(REASON_MERGE)
    if sub == "pull":
        return _Hit(REASON_PULL)
    if sub == "revert":
        return _Hit(REASON_REVERT) if _revert_mainline(args) else None
    if sub == "read-tree":
        return _Hit(REASON_READ_TREE) if _read_tree_updates(args) else None
    if sub == "update-ref":
        ref, stdin = _update_ref_target(args)
        no_deref = any(a.startswith("--no-") and len(a) >= 6 and "--no-deref".startswith(a) for a in args)
        return _Hit(
            REASON_UPDATE_REF,
            ref_check=True,
            ref=None if stdin else ref,
            base_door=True,
            no_deref=no_deref,
        )
    if sub == "commit-tree":
        return _Hit(REASON_COMMIT_TREE)
    if sub == "symbolic-ref":
        pair = _symbolic_ref_set(args)
        if pair is None:
            return None
        # An expanded first word (`H=HEAD; git symbolic-ref $H refs/heads/x`) may be HEAD: read it as HEAD.
        head = pair[0] == "HEAD" or _has_expansion(pair[0])
        return _Hit(REASON_SYMBOLIC_REF, ref=pair[1], base_door=True, door_only=not head)
    if sub in ("cherry-pick", "am"):
        picking = sub == "cherry-pick"
        fulls = ("--continue",) if picking else ("--continue", "--resolved")
        if (
            _long_opt_any(args, "--continue", 4 if picking else 5)
            or (not picking and _am_resolves(args))
            or any(_may_become_option(a, fulls) for a in args)  # `C=--continue; git cherry-pick $C`
        ):
            return _Hit(
                REASON_CHERRY_PICK_CONTINUE if picking else REASON_AM_CONTINUE, everywhere=True
            )
        if args in (["--abort"], ["--quit"], ["--skip"]):  # the undo and skip forms: nothing lands
            return None
        return _Hit(REASON_CHERRY_PICK if picking else REASON_AM)
    return None


_HEADS = "refs/heads/"


def _hits_base(ref: str | None, base_ref: str) -> bool:
    """True when an update-ref on `ref` moves the base branch. HEAD is the base branch in the main tree;
    an unseen ref (--stdin, no argument) cannot be cleared; with no base_ref named, any branch ref counts.

    CASE-INSENSITIVE: the operator's filesystem (darwin, APFS) maps `refs/heads/WORK/BASE` to the loose-ref
    file of `refs/heads/work/base`, so the comparison folds case (the only false positive is a branch that
    differs from the base only by case, which that filesystem cannot keep apart anyway)."""
    if ref is None or _has_expansion(
        ref
    ):  # an unseen ref (`$R`, `$'refs/...'`, `$(...)`) cannot be cleared
        return True
    folded = ref.casefold()
    if folded == "head":
        return True
    base = base_ref.casefold()
    if base.startswith(_HEADS):
        base = base[len(_HEADS) :]
    if not folded.startswith(_HEADS):
        return bool(base) and folded in (base, _HEADS + base)
    return not base or folded[len(_HEADS) :] == base


def _names_base_branch(ref: str | None, base_ref: str) -> bool:
    """True when `symbolic-ref HEAD <ref>` points HEAD at the base branch: <ref> is `refs/heads/<base>` (case
    folded, like _hits_base) or cannot be seen (an expansion). Needs a named base: with none, False."""
    if ref is None or not base_ref:
        return False
    if _has_expansion(ref):
        return True
    base = base_ref.casefold()
    if base.startswith(_HEADS):
        base = base[len(_HEADS) :]
    folded = ref.casefold()
    return folded.startswith(_HEADS) and folded[len(_HEADS) :] == base


def _join(base: str, path: str) -> str:
    path = os.path.expanduser(path)
    return path if os.path.isabs(path) else os.path.join(base or ".", path)


_SHELL_EXPANSION_CHARS = frozenset("$`*?[")
# A brace list or range the shell expands into several words: `{merge,--ff-only}`, `{1..3}`. A brace with
# neither a comma nor `..` is literal (`HEAD^{tree}`, `@{u}`, `{}`). The token is read after shlex removed its
# quotes, so a QUOTED brace list matches too: that fails closed.
_BRACE_RE = re.compile(r"\{[^{}]*(?:,|\.\.)[^{}]*\}")
# Stands in for a command substitution in the text handed to the segment splitter (which would
# otherwise cut `git -C $(pwd) merge` apart at the `$(` and lose the -C value).
_SUBST = "__LAND_DOOR_SUBST__"


def _has_expansion(text: str) -> bool:
    """True when the shell will expand `text` (`$VAR`, `$'merge'`, a substituted command, a backtick, a glob),
    so its value is not what the parse sees."""
    return (
        _SUBST in text
        or any(c in _SHELL_EXPANSION_CHARS for c in text)
        or _BRACE_RE.search(text) is not None
    )


def _scan_paren(command: str, start: int) -> int:
    """Index just past the `)` that closes a `$(` whose body starts at `start`, or -1 when it never closes.
    Quotes and backslashes inside the body are honoured, so `$(echo ")")` closes at the right paren."""
    n, depth, j, quote = len(command), 1, start, ""
    while j < n:
        c = command[j]
        if quote == "'":
            quote = "" if c == "'" else quote
        elif c == "\\":
            j += 1
        elif quote == '"':
            quote = "" if c == '"' else quote
        elif c in "'\"":
            quote = c
        elif c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return j + 1
        j += 1
    return -1


def _scan_backtick(command: str, start: int) -> int:
    """Index of the backtick that closes one opened just before `start`, or -1."""
    j, n = start, len(command)
    while j < n:
        if command[j] == "\\":
            j += 2
            continue
        if command[j] == "`":
            return j
        j += 1
    return -1


def _heredoc_bodies(
    command: str,
    i: int,
    pending: list[tuple[str, bool, bool]],
    inner: list[str],
    shell_reader: bool = False,
) -> int:
    """`i` is just past the newline that ends a line carrying heredoc openers. Consume each body, in order,
    up to its delimiter line; the substitutions of a LIVE (unquoted-delimiter) body go to `inner`, and a
    literal body is inert, unless `shell_reader`: the opener line names a shell (`bash <<'EOF'`,
    `cat <<'EOF' | sh`, `sh -s <<EOF`), which runs the body, so the whole body goes to `inner` as a command
    (literal or live). Returns the index after the last delimiter line. Nothing of a body is emitted:
    the caller keeps only the delimiter lines, which is the shape `_lib._split_segments` expects."""
    n = len(command)
    for delim, tab_strip, literal in pending:
        body: list[str] = []
        while i < n:
            end = command.find("\n", i)
            end = n if end == -1 else end
            line = command[i:end]
            i = end + 1 if end < n else n
            if line.strip("\t" if tab_strip else "") == delim:
                break
            body.append(line)
        if shell_reader:
            inner.append("\n".join(body))
        if not literal:
            _masked, found = _mask_substitutions("\n".join(body), body_of_heredoc=True)
            inner.extend(found)
    return i


def _mask_substitutions(command: str, body_of_heredoc: bool = False) -> tuple[str, list[str]]:
    """(command with every `$(...)` and backtick substitution that the shell would run replaced by _SUBST,
    the substituted commands' text). Tracks single quotes (a substitution there is text), double quotes (a
    `'` there is a literal and a substitution still runs), backslash escapes and heredocs (a literal body is
    inert and dropped; a live body is not quote-tracked, its substitutions are returned and its text dropped,
    and only the delimiter line stays). A substitution that does not close leaves the command untouched.
    `body_of_heredoc`: the text is a live heredoc body, where quotes mean nothing."""
    out: list[str] = []
    inner: list[str] = []
    pending: list[tuple[str, bool, bool]] = []
    i, n, quote = 0, len(command), ""
    while i < n:
        c = command[i]
        if quote == "'":
            quote = "" if c == "'" else quote
            out.append(c)
            i += 1
        elif c == "\\" and i + 1 < n:
            out.append(command[i : i + 2])
            i += 2
        elif command.startswith("$(", i):
            j = _scan_paren(command, i + 2)
            if j < 0:
                return command, []
            inner.append(command[i + 2 : j - 1])
            out.append(_SUBST)
            i = j
        elif c == "`":
            j = _scan_backtick(command, i + 1)
            if j < 0:
                return command, []
            inner.append(command[i + 1 : j])
            out.append(_SUBST)
            i = j + 1
        elif body_of_heredoc:
            out.append(c)
            i += 1
        elif c == "'" and quote != '"':
            quote = "'"
            out.append(c)
            i += 1
        elif c == '"':
            quote = "" if quote == '"' else '"'
            out.append(c)
            i += 1
        elif (
            not quote
            and command.startswith("<<", i)
            and command[i : i + 3] != "<<<"
            and not (i > 0 and command[i - 1] == "<")
            and (m := _lib._HEREDOC_OPEN_RE.match(command, i))
        ):
            pending.append(
                (m.group(2) or m.group(3), m.group(0).startswith("<<-"), m.group(2) is not None)
            )
            out.append(m.group(0))
            i = m.end()
        elif c == "\n" and pending and not quote:
            opener_line = "".join(out).rsplit("\n", 1)[-1]
            i = _heredoc_bodies(
                command, i + 1, pending, inner, bool(_SHELL_READER_RE.search(opener_line))
            )
            out.append("\n" + "\n".join(d for d, _t, _l in pending) + "\n")
            pending = []
        else:
            out.append(c)
            i += 1
    return "".join(out), inner


def _unprovable_dir(path: str) -> bool:
    """True when a `git -C` value is something the shell will expand (`$PWD`, `$(pwd)`, a backtick
    command, a glob, a `~user` that expanduser leaves alone): the real directory is unknowable."""
    if _has_expansion(path):
        return True
    return path.startswith("~") and os.path.expanduser(path) == path


def _leading_cd_count(command: str) -> int:
    """How many leading `cd <dir> &&` prefixes _lib._leading_cd_dir consumes."""
    n = 0
    rest = command
    while True:
        m = _lib._LEADING_CD_RE.match(rest)
        if not m:
            return n
        n += 1
        rest = rest[m.end() :]


_GIT_WORD_RE = re.compile(r"\bgit(?:-[a-z-]+)?\b")
_OP_TOKENS = frozenset({";", "&&", "||", "|", "&"})


def _tokenized(command: str) -> list[tuple[str, list[str] | None]]:
    """(segment text, its tokens or None when it does not tokenize) for each segment of `command`.
    A control operator that survives as a bare token (`_lib._split_segments` does not honour a backslash
    escaped quote, so it can leave `echo "a\\"b'" ; git merge x` in one segment while the shell runs the
    git) cuts the tokens into further commands."""
    out: list[tuple[str, list[str] | None]] = []
    for seg in _lib._split_segments(command):
        toks = _lib._tokenize(seg)
        if not toks or not any(t in _OP_TOKENS for t in toks):
            out.append((seg, toks))
            continue
        part: list[str] = []
        for t in [*toks, ";"]:
            if t in _OP_TOKENS:
                if part:
                    out.append((" ".join(part), part))
                part = []
            else:
                part.append(t)
    return out


def _stray_verb(toks: list[str], command: str) -> list[str] | None:
    """A segment that is not a git command but looks like the TAIL of one the splitter cut apart: its first
    token starts or ends with `)` (the end of a substitution, `pwd) merge x`) or is itself a landing verb.
    Returns a git argv for it (read as the main tree by the caller), or None. Only when the command text
    names a landing verb."""
    first = toks[0].lstrip(")")
    if not _has_verb(command):
        return None
    if first in _VERBS:
        return ["git", first, *toks[1:]]
    if toks[0].startswith(")") or toks[0].endswith(")"):
        rest = [t for t in [first, *toks[1:]] if t.strip(")")]
        verb = next((t for t in rest if t in _VERBS), None)
        return ["git", verb, *rest[rest.index(verb) + 1 :]] if verb else ["git", "merge"]
    return None


_ALIAS_DEPTH = 5


def _read_alias(raw: str, aliases: dict[str, str]) -> bool:
    """Record one `-c <name>=<value>` option. Returns True when the option is an alias definition the hook
    cannot read (the key holds an expansion): the subcommand may then be any alias."""
    key, _eq, val = raw.partition("=")
    if _has_expansion(key):
        return True
    if key.casefold().startswith("alias."):
        # git folds the variable name; an expanded value is an alias of unknown meaning ("!" = a shell alias)
        aliases[key[len("alias.") :].casefold()] = "!" if _has_expansion(val) else val
    return False


def _resolve_alias(argv: list[str], aliases: dict[str, str], opaque: bool) -> list[str] | None:
    """The git argv after applying inline `-c alias.<name>=<value>` options, or None when it cannot be read
    (a shell alias `!...`, an alias of unknown value or key, an expanded subcommand, a loop): the caller
    treats None as a main-tree landing. A builtin wins over an alias of the same name in git, so a subcommand
    that is a landing verb is classified as typed."""
    for _ in range(_ALIAS_DEPTH):
        sub = argv[1]
        if _has_expansion(sub):
            return None
        if sub in _VERBS:
            return argv
        value = aliases.get(sub.casefold())
        if value is None:
            return None if opaque else argv
        if value.startswith("!"):
            return None
        try:
            words = shlex.split(value)
        except ValueError:
            return None
        if not words:
            return None
        argv = _lib._strip_git_globals(["git", *words, *argv[2:]])
        if not argv:
            return None
    return None


# DOTALL: a backslash-newline pair inside `$'...'` is one escape (`\.` must match the newline), or the whole string would
# go undecoded and `eval $'git \155erge \<newline> lane-a'` would hide its verb.
_ANSI_C_RE = re.compile(r"\$'((?:[^'\\]|\\.)*)'", re.DOTALL)

_ANSI_C_SIMPLE = {
    "a": b"\x07",
    "b": b"\x08",
    "e": b"\x1b",
    "E": b"\x1b",
    "f": b"\x0c",
    "n": b"\n",
    "r": b"\r",
    "t": b"\t",
    "v": b"\x0b",
    "\\": b"\\",
    "'": b"'",
    '"': b'"',
    "?": b"?",
}
_OCTAL_DIGITS = frozenset("01234567")
_HEX_DIGITS = frozenset("0123456789abcdefABCDEF")
_ANSI_C_HEX_WIDTH = {"x": 2, "u": 4, "U": 8}


class _AnsiCDialect(NamedTuple):
    """How a shell reads the body of a `$'...'` string where bash and zsh differ (GH #nnnn round 3). The gate cannot know
    which shell runs the line (the Bash tool's shell is zsh; a nested `bash -c` is bash 3.2 or 5), so it reads every
    dialect and denies when ANY of them names a landing verb."""

    name: str
    keep_nul: bool  # zsh keeps the bytes after a NUL; bash ends the string at it
    zsh_c: bool  # zsh reads `\c` as a literal `c` and the next character normally; bash reads `\cX` as a control character


# bash 5 and 3.2: see `_ansi_c_bytes` for where they differ.
_BASH = _AnsiCDialect("bash", keep_nul=False, zsh_c=False)
_ZSH = _AnsiCDialect("zsh", keep_nul=True, zsh_c=True)
_ANSI_C_DIALECTS = (_BASH, _ZSH)


def _take_digits(body: str, start: int, allowed: frozenset[str], limit: int) -> str:
    """Up to `limit` leading characters of `body[start:]` that are in `allowed`."""
    end = start
    while end < len(body) and end - start < limit and body[end] in allowed:
        end += 1
    return body[start:end]


def _ansi_c_bytes(body: str, dialect: _AnsiCDialect = _BASH) -> bytes:
    """The bytes a shell builds from the body of a `$'...'` string. Total: it never raises and never warns, whatever the
    body holds (Python's `unicode_escape` codec warns on `\\M`, `\\$`, `\\e` and raises on a bare `\\x`, and the old caller
    then fell back to the RAW body, which dropped every valid escape beside the bad one: `$'\\155erge\\x'` stopped reading
    as `merge`). The shells disagree on a few escapes, so the gate does NOT pick one: callers decode with each dialect in
    `_ANSI_C_DIALECTS` (`_BASH`, `_ZSH`) and read the UNION of the two, denying when either names a landing verb. The
    default dialect, `_BASH`, is what most of this docstring describes; `_ZSH` changes only what its own bullet at the end
    names. What each real shell does is NOT always the text one of the dialects builds (see the bash 3.2 and "not modelled"
    paragraphs): the union is a deliberate over-read, and the tests compare it with the real bash and zsh on this machine.
      - `\\a \\b \\e \\E \\f \\n \\r \\t \\v \\\\ \\' \\" \\?` are the usual control and punctuation characters;
      - `\\nnn` is 1 to 3 octal digits, masked to a byte (`\\777` is 0xff);
      - `\\xHH` is 1 to 2 hex digits (a byte), `\\uHHHH` 1 to 4 and `\\UHHHHHHHH` 1 to 8 (a code point, as UTF-8);
        with no digit at all the escape is kept literally, backslash included;
      - `\\cX` is the control character (`X` masked to 0x1f, so `a` and `A` agree; `?` is 0x7f);
      - any other escape (`\\M`, `\\$`, `\\8`, `\\N`) and a lone trailing backslash are kept literally, backslash included.
        That includes `\\<newline>`: inside `$'...'` it is NOT a line continuation, bash keeps the backslash and the
        newline (checked against bash 3.2), so `$'a\\<newline>b'` is those three characters.
    Where bash 3.2 and bash 5 differ the `_BASH` dialect takes the reading that exposes more text:
      - `\\u` and `\\U` are decoded (bash 5 and zsh; bash 3.2 leaves them as literal text and is NOT a dialect of its
        own: see below), so `$'\\u006derge'` reads as `merge`;
      - `\\c` ending the body drops the `c` and keeps the backslash (bash 3.2; bash 5 keeps `\\c`), so `$'merge\\c'` still
        reads as `merge` once `_dequote` removes the backslash;
      - `\\cX` consumes exactly one character after the `c` (bash 3.2; bash 5 also swallows a second backslash), so in
        `\\c\\\\155erge` the `\\155` stays an escape and reads as `m`;
      - `\\UHHHHHHHH` above 0x10FFFF emits nothing (bash 5 may emit nothing there too, bash 3.2 keeps it literal, zsh
        emits bytes); reading the text beside it is the reading that denies more;
      - `\\cX` with a non-ASCII `X` masks the code point (bash masks the first byte of its encoding); no verb letter can
        come out of either, so the difference cannot hide a landing verb.
    A NUL (`\\0`, `\\x0`, `\\400`, `\\c@`, `\\c<space>`) ENDS the `$'...'` string in bash (3.2 and 5): the bytes after it
    inside the quotes are dropped, and this function returns only the bytes before it. The rest of the WORD still joins
    on after the closing quote: `$'mer\\0zz'ge` is the word `merge`. That joining is the caller's job (`_dequote` keeps the
    text after the closing quote), and keeping the dropped bytes instead would put junk in the middle of the verb.
    bash 3.2 keeps `\\u0000` and `\\U00000000` as literal text, so `eval $'\\u0000; git \\155erge'` RUNS the `git merge` there,
    while the `_BASH` reading ends the string at the NUL it decodes. The `_ZSH` dialect covers that command (it keeps the
    bytes after a NUL), so no separate bash 3.2 reading exists; a reading of bash 3.2's literal `\\u` could not name a verb
    the other two do not (it only adds `u` and hex digits to the word).
    The `_ZSH` dialect:
      - the bytes after a NUL are KEPT (zsh keeps them: `eval $'\\0; git \\155erge'` runs `git merge`);
      - `\\c` is a literal `c` and the next character is read normally (`$'git \\c\\150erry-pick'` is `git cherry-pick`).
    Other zsh differences are NOT modelled: `\\M-x` and `\\C-x` (zsh builds one byte; here they stay literal text), a bare
    `\\x`, `\\u` or `\\U` (zsh builds a NUL; here the backslash stays), and `\\q`, `\\$`, `\\8` (zsh drops the backslash;
    `_dequote` does too). The cases the reviewer listed (GH #nnnn round 2) were checked not to hide a verb, and the
    tests pin them."""
    out = bytearray()
    i, n = 0, len(body)
    while i < n:
        c = body[i]
        if c != "\\":
            out += c.encode("utf-8", "surrogatepass")
            i += 1
            continue
        if i + 1 >= n:  # a lone trailing backslash
            out += b"\\"
            break
        e = body[i + 1]
        i += 2
        if e in _ANSI_C_SIMPLE:
            out += _ANSI_C_SIMPLE[e]
        elif e in _OCTAL_DIGITS:
            digits = e + _take_digits(body, i, _OCTAL_DIGITS, 2)
            out.append(int(digits, 8) & 0xFF)
            i += len(digits) - 1
        elif e in _ANSI_C_HEX_WIDTH:
            digits = _take_digits(body, i, _HEX_DIGITS, _ANSI_C_HEX_WIDTH[e])
            if not digits:
                out += b"\\" + e.encode()
                continue
            value = int(digits, 16)
            i += len(digits)
            if e == "x":
                out.append(value)
            elif value > 0x10FFFF:
                pass  # past Unicode: emit nothing (bash 5 may emit nothing here; reads the text beside it in every bash)
            else:
                out += chr(value).encode("utf-8", "surrogatepass")
        elif e == "c" and dialect.zsh_c:
            out += b"c"  # zsh: `\c` is a literal c; the next character is read normally
        elif e == "c":
            if i >= n:
                out += b"\\"
            else:
                x = body[i]
                i += 1
                out.append(0x7F if x == "?" else ord(x) & 0x1F)
        else:
            out += b"\\" + e.encode("utf-8", "surrogatepass")
    data = bytes(out)
    # bash ends the `$'...'` string at a NUL; zsh keeps the bytes after it
    return data if dialect.keep_nul else data.split(b"\x00", 1)[0]


def _decode_ansi_c(match: re.Match[str], dialect: _AnsiCDialect = _BASH) -> str:
    return _ansi_c_bytes(match.group(1), dialect).decode("utf-8", "replace")


def _strip_quoting(text: str) -> str:
    return text.replace("'", "").replace('"', "").replace("\\", "")


def _dequote(text: str, dialect: _AnsiCDialect = _BASH) -> str:
    """`text` as the shell will spell it once quoting is gone: `$'...'` decoded (`$'\\155erge'` is `merge`), then
    every quote and backslash removed (`mer''ge`, `"mer"ge`, `m\\erge` are `merge`). A deliberate over-read: it
    also removes quotes that were literal text, which only adds matches."""
    return _strip_quoting(_ANSI_C_RE.sub(lambda m: _decode_ansi_c(m, dialect), text))


_ANSI_C_OPEN_RE = re.compile(r"\$'")


def _dequote_all_starts(text: str, dialect: _AnsiCDialect = _BASH) -> str:
    """A reading of `text` that tolerates false starts: `_ANSI_C_RE` pairs each `$'` with the next `'` and ignores shell
    quoting, so a literal `$'` earlier on the line (`echo '$' ; eval $'git \\155erge \\x lane-a'`) takes the real string's
    opening quote and the real string is never decoded. Here every `$'` start is tried (`_ANSI_C_RE.match` at each one).
    The starts a left-to-right pass reaches are decoded in place, as `_dequote` does; a start that lies inside an earlier
    match is a false start or the real one, and is decoded on its own and appended on a new line (its text is NOT joined to
    what follows its closing quote: `_dequote_shell_pairing` reads that case, a word that continues after a misaligned
    string). Linear: a match from one start stops at the next unescaped `'`, which is at the latest the next start's own
    quote. It reads more text than the shell does (a false start decodes too), which only adds matches."""
    out: list[str] = []
    extras: list[str] = []
    pos = 0
    for opener in _ANSI_C_OPEN_RE.finditer(text):
        start = opener.start()
        found = _ANSI_C_RE.match(text, start)
        if found is None:
            continue
        decoded = _decode_ansi_c(found, dialect)
        if start >= pos:
            out.append(text[pos:start])
            out.append(decoded)
            pos = found.end()
        else:
            extras.append(decoded)
    out.append(text[pos:])
    return _strip_quoting("".join(out) + "\n" + "\n".join(extras))


def _dequote_shell_pairing(text: str, dialect: _AnsiCDialect = _BASH) -> str:
    """A reading of `text` that pairs each `$'` the way the shell does, left to right, tracking `'`, `"` and `\\`: a `$'`
    inside single or double quotes, or after a backslash, opens nothing (`echo '$' ; ...`), and one that does open is
    paired with its closing quote by `_lib._ansi_c_end` and decoded IN PLACE, so a word that continues after the closing
    quote stays joined (`echo '$' ; eval $'git mer\\0'ge` is the word `merge`). Where `_dequote_all_starts` decodes a
    misaligned string on its own line, this one keeps the word whole. Linear: one pass, and each string is scanned once."""
    out: list[str] = []
    i, n, quote = 0, len(text), ""
    while i < n:
        c = text[i]
        if quote == "'":
            out.append(c)
            if c == "'":
                quote = ""
            i += 1
        elif c == "\\" and i + 1 < n:
            out.append(text[i : i + 2])
            i += 2
        elif quote == '"':
            out.append(c)
            if c == '"':
                quote = ""
            i += 1
        elif c == "$" and _lib._ansi_c_opens(text, i):
            end, closed = _lib._ansi_c_end(text, i)
            body = text[i + 2 : end - 1 if closed else end]
            out.append(_ansi_c_bytes(body, dialect).decode("utf-8", "replace"))
            i = end
        else:
            if c in "'\"":
                quote = c
            out.append(c)
            i += 1
    return _strip_quoting("".join(out))


def _readings(text: str) -> Iterator[str]:
    """Every spelling of `text` the gate's backstops search, lazily (the first hit stops the work): the text as typed,
    and `_dequote`d. When the text holds `$'`, also, for each dialect of `_ANSI_C_DIALECTS` (bash, zsh: see
    `_AnsiCDialect`), the line read from every `$'` start (`_dequote_all_starts`) and with the shell's own quote-aware
    pairing (`_dequote_shell_pairing`). The gate denies when ANY reading names a verb, so each added reading can only
    add a denial; each is one linear pass."""
    yield text
    yield _dequote(text)
    if "$'" not in text:
        return
    for dialect in _ANSI_C_DIALECTS:
        yield _dequote_all_starts(text, dialect)
        yield _dequote_shell_pairing(text, dialect)


def _has_verb(text: str) -> bool:
    """True when `text` names a landing verb, as typed or once its quoting is removed (`mer''ge`), in any reading of
    `_readings`."""
    return any(_VERB_RE.search(r) for r in _readings(text))


def _names_landing(text: str) -> bool:
    """True when the text names git and a landing verb (as typed or dequoted, in any reading of `_readings`): the
    condition under which a shell fed a script the parse cannot read (a pipe, `eval "$(...)"`) is read as a main-tree
    landing."""
    names_git = names_verb = False
    for r in _readings(text):
        names_git = names_git or _GIT_WORD_RE.search(r) is not None
        names_verb = names_verb or _VERB_RE.search(r) is not None
        if names_git and names_verb:
            return True
    return False


# A word that reads commands from standard input when it is a shell (or `source`): on the line that opens a
# heredoc it makes the body a script, not text.
_SHELL_READER_RE = re.compile(
    r"(?<![\w./-])(?:[\w./-]*/)?(?:bash|sh|zsh|dash|ksh|source)(?![\w.-])"
)


def _shell_stdin(toks: list[str]) -> tuple[str | None, bool, bool]:
    """For a shell (argv0 in SHELL_PROGRAMS, no `-c` body): (the here-string text it is fed or None, whether
    a heredoc feeds it, whether it reads its script from standard input: no script operand, or `-s`)."""
    body: str | None = None
    heredoc = operand = dash_s = False
    i = 1
    while i < len(toks):
        t = toks[i]
        m = _lib._LEADING_REDIRECT_WORD_RE.match(t)
        if m is not None:
            op = t[: len(t) - len(m.group(1))].lstrip("0123456789")
            if op.startswith("<<<"):
                body = m.group(1) or (toks[i + 1] if i + 1 < len(toks) else "")
            elif op.startswith("<<"):
                heredoc = True
            i += 1 if m.group(1) else 2
            continue
        if len(t) > 1 and t[0] in "-+":
            if t in _lib._SHELL_VALUE_FLAGS:
                i += 2
                continue
            if t[0] == "-" and not t.startswith("--") and "s" in t[1:]:
                dash_s = True
            i += 1
            continue
        operand = True
        i += 1
    return body, heredoc, (not operand) or dash_s


_GIT_DIR_WRITERS = frozenset(
    {"tee", "cp", "mv", "ln", "install", "rsync", "dd", "truncate", "touch"}
)
_WRITE_REDIRECT_RE = re.compile(r"^[0-9]*(?:>>|>\||<>|>)(?!&)|^&>>?")


def _is_git_dir_path(path: str) -> bool:
    """True when a written path may be inside a git directory: a `.git` component, or a file named HEAD
    (`<common dir>/worktrees/<lane>/HEAD`, a `$(git rev-parse --git-common-dir)/HEAD` the shell expands)."""
    parts = path.replace("\\", "/").split("/")
    return ".git" in parts or parts[-1] == "HEAD"


def _writes_git_dir(raw_toks: list[str], toks: list[str]) -> bool:
    """True when this command may write under a git directory: a redirect, `tee`, `cp`, `mv`, `ln`, `install`,
    `rsync`, `dd of=`, `truncate`, `touch` or `sed -i` whose target is such a path. `raw_toks` still hold the
    redirection words; `toks` are the unwrapped command. Later commands of the same line are then read as the
    main tree: a lane's HEAD file written to name the base branch is how a lane lands on it."""
    i = 0
    while i < len(raw_toks):
        t = raw_toks[i]
        m = _WRITE_REDIRECT_RE.match(t)
        if m is not None:
            target = t[m.end() :] or (raw_toks[i + 1] if i + 1 < len(raw_toks) else "")
            if _is_git_dir_path(target):
                return True
        i += 1
    if not toks:
        return False
    prog = toks[0].rsplit("/", 1)[-1]
    args = toks[1:]
    if prog == "dd":
        return any(a.startswith("of=") and _is_git_dir_path(a[3:]) for a in args)
    if prog == "sed":
        in_place = any(a == "--in-place" or a.startswith("--in-place=") for a in args) or any(
            len(a) > 1 and a[0] == "-" and a[1] != "-" and "i" in a[1:] for a in args
        )
        return in_place and any(_is_git_dir_path(a) for a in args if not a.startswith("-"))
    if prog in _GIT_DIR_WRITERS:
        return any(_is_git_dir_path(a) for a in args if not a.startswith("-"))
    return False


_ENV_ASSIGN_RE = re.compile(r"^(GIT_DIR|GIT_WORK_TREE)=(.*)$", re.S)
# Builtins that change the environment or read it from a file (`export`, `read`, `source`, `eval`, ...). A name
# the shell expands in one of their arguments (`export GIT_${X}=...`, `export $(...)`) can set GIT_DIR without the
# text ever saying so.
_ENV_BUILTINS = frozenset(
    {
        "export",
        "declare",
        "typeset",
        "local",
        "readonly",
        "read",
        "mapfile",
        "readarray",
        "source",
        ".",
        "eval",
        "set",
    }
)
_EXPORTERS = frozenset({"export", "declare", "typeset", "local", "readonly"})
# Programs that print or search their arguments and never run them: `echo git merge`, `grep git merge f`.
_TEXT_ONLY = frozenset(
    {
        "echo",
        "printf",
        "grep",
        "egrep",
        "fgrep",
        "rg",
        "man",
        "which",
        "whereis",
        "type",
        "whatis",
        "cat",
        "head",
        "tail",
        "wc",
        "less",
        "more",
        "diff",
        "cmp",
    }
)
# Programs that RUN their arguments (polarity A, B-4.3-r3-3): an argument of one of these that holds
# whitespace is a command line (`watch "git merge x"`, `script -c "git merge x"`, `parallel 'git merge {}'`)
# and is walked as one. The list is closed on purpose: a program outside it that merely CARRIES text
# (`gh issue create --body 'git merge notes'`, `curl -d`, `jq`, `scp`) is never walked, because the set of
# text-carrying programs is open-ended and every miss would block an honest agent filing an issue.
_RUNNERS = frozenset({"watch", "script", "flock", "caffeinate", "chronic", "parallel", "entr"})
# Programs whose git-looking arguments are data or run on ANOTHER machine, never in this repo: the
# first-git-token walk below skips them (`ssh host git pull` is a pull on the remote host, not here).
_DATA_CARRIERS = frozenset(
    {"ssh", "mosh", "scp", "sftp", "rsync", "gh", "curl", "wget", "http", "jq", "yq", "sed", "awk", "gawk"}
)
# git's own global options (everything before the subcommand). A separate value follows these when there is
# no `=`; any other option is unknown to this gate and fails closed (see `_segments`).
_VALUE_GLOBALS = frozenset(
    {"--git-dir", "--work-tree", "--namespace", "--super-prefix", "--attr-source", "--config-env"}
)
_FLAG_GLOBALS = frozenset(
    {
        "--no-pager",
        "--paginate",
        "--bare",
        "--literal-pathspecs",
        "--glob-pathspecs",
        "--noglob-pathspecs",
        "--icase-pathspecs",
        "--no-replace-objects",
        "--no-advice",
        "--no-optional-locks",
        "--no-lazy-fetch",
        "--exec-path",
        "--html-path",
        "--man-path",
        "--info-path",
        "--version",
        "--help",
        "--list-cmds",
    }
)
_SHORT_GLOBALS = frozenset({"-p", "-P", "-v", "-h"})


def _prog(tok: str) -> str:
    """The program a command word names: its basename, without zsh's `=cmd` prefix (`=git` runs git)."""
    return (tok[1:] if tok.startswith("=") else tok).rsplit("/", 1)[-1]


def _is_git_word(tok: str) -> bool:
    """True when `tok` names git (any case: the volume is case-insensitive) or a dashed `git-<verb>`."""
    name = _prog(tok).lower()
    return name == "git" or (name.startswith("git-") and name[4:] in _VERBS)


def _git_word_index(toks: list[str]) -> int | None:
    """Index of the first token that names git, or None."""
    return next((k for k, t in enumerate(toks) if _is_git_word(t)), None)


def _spaced_commands(toks: list[str]) -> list[str]:
    """The arguments of a RUNNER (`_RUNNERS`) that are themselves a command line (`watch "git merge x"`,
    `script -c "cd . && git merge x"`, `parallel 'git merge {}' ::: a`): every token holding whitespace.
    Called only for a program on the closed runner list; the caller walks each as a command, so a non-git
    line (`watch 'echo hi'`) simply yields no git segment."""
    return [t for t in toks[1:] if any(c.isspace() for c in t)]


def _git_prefix_env(raw_toks: list[str], toks: list[str]) -> dict[str, str]:
    """The literal `GIT_DIR=<v>` / `GIT_WORK_TREE=<v>` assignments written directly in front of a git command
    (`GIT_DIR=x git merge`, `env GIT_DIR=x git merge`). Only a command whose program word is git itself (after
    the wrappers `unwrap_command` knows) is read: any other program (`bash -c`, `caffeinate`) passes the
    variable on to a command this does not see."""
    if not toks or not _is_git_word(toks[0]):
        return {}
    n = len(raw_toks) - len(toks)
    if n < 0 or raw_toks[n:] != toks:
        return {}
    out: dict[str, str] = {}
    for t in raw_toks[:n]:
        m = _ENV_ASSIGN_RE.match(t)
        if m is not None and m.group(2) and not _unprovable_dir(m.group(2)):
            out[m.group(1)] = m.group(2)
    # A work tree alone (`GIT_WORK_TREE=x git merge`) leaves the git directory to the working directory, so it
    # is no proof of which repo this is: only a GIT_DIR makes the assignments readable.
    return out if "GIT_DIR" in out else {}


def _env_name_expanded(toks: list[str]) -> bool:
    """True when an environment-changing builtin has an argument whose NAME the shell expands
    (`export GIT_${X}=...`, `export $(...)`, `read $V`, `printf -v GIT_$X`, `source $F`, `eval "$C"`)."""
    prog = _prog(toks[0])
    if prog == "printf":
        return any(t == "-v" and _has_expansion(toks[i + 1]) for i, t in enumerate(toks[:-1]))
    if prog in _ENV_BUILTINS:
        return any(_has_expansion(a.split("=", 1)[0]) for a in toks[1:])
    return False


def _segments(
    command: str,
    cwd: str,
    unknown: bool = False,
    depth: int = 0,
    taint: list[bool] | None = None,
    raw_text: str | None = None,
    exports: list[str] | None = None,
) -> list[_Seg]:
    """Every git argv in `command` with the directory it runs in. Nested commands (`bash -c`, `eval`,
    `xargs`, `env -S`) are walked up to three levels, like _lib.git_segments. `taint` (shared with the nested
    calls) turns True once an earlier command of the line writes under a git directory, points a HEAD
    (`symbolic-ref HEAD`) or may set the environment through a name the shell expands; every git command after
    that is read as the main tree. `raw_text`: the outermost command's text (what the backstops that ask
    "does this command name git and a landing verb" read). `exports` (shared): the literal `GIT_DIR` values
    exported earlier on the line, which a later git command may be running against."""
    raw = command
    if raw_text is None:
        raw_text = command
    if taint is None:
        taint = [False]
    if exports is None:
        exports = []
    command, substituted = _mask_substitutions(command)
    lead = _lib._leading_cd_dir(command, cwd)
    n_lead = _leading_cd_count(command)
    here = lead if lead is not None else cwd
    unknown = unknown or (n_lead > 0 and lead is None) or bool(_ENV_CHDIR_RE.search(command))
    # GIT_DIR / GIT_WORK_TREE named anywhere (quotes and escapes removed: `"GIT_""DIR=..."`, `GIT_DI\R=...`)
    # makes the directory unprovable, except for the literal assignments written right in front of a git
    # command, which `_git_prefix_env` reads and the segment is then decided by the repo they name.
    explained = 0
    for _seg_text, seg_toks in _tokenized(command):
        if seg_toks:
            explained += len(_git_prefix_env(seg_toks, _lib.unwrap_command(seg_toks)))
    env_unknown = len(_ENV_REPO_RE.findall(_dequote(raw))) > explained
    env_alias = bool(_ENV_ALIAS_RE.search(raw)) and "alias" in raw.casefold()
    out: list[_Seg] = []

    def add(argv: list[str], where: str, unk: bool, also: tuple[str, ...] = ()) -> None:
        out.append(_Seg(argv, where, unk or taint[0], also))

    def walk(body: str, unk: bool) -> None:
        """Walk a command that runs inside this one. A body whose first word the shell builds
        (`eval "$(printf 'git merge x')"`) cannot be read: a main-tree landing when the outermost text names
        git and a landing verb."""
        first = _lib._tokenize(body)
        if first and _has_expansion(first[0]) and _names_landing(raw_text):
            add(["git", "merge"], here, True)
        if depth < 3:
            out.extend(_segments(body, here, unk, depth + 1, taint, raw_text, exports))

    if depth < 3:
        for sub in substituted:  # a git command inside `$(...)` runs in the same directory
            out.extend(
                _segments(sub, here, unknown or env_unknown, depth + 1, taint, raw_text, exports)
            )
    cds = 0
    for seg, toks in _tokenized(command):
        if toks is None:
            # Untokenizable. Gate 1 blocks a git-mentioning one, but this gate does not lean on that: a
            # segment that names git and a landing verb is read as that verb in the main tree.
            if _names_landing(seg):
                add(["git", "merge"], here, True)
            continue
        if not toks:
            continue
        raw_toks = toks
        toks = _lib.unwrap_command(toks)
        prefix_env = _git_prefix_env(raw_toks, toks)
        wrote = _writes_git_dir(raw_toks, toks)
        try:
            if not toks:
                continue
            if _env_name_expanded(toks):
                wrote = True  # a later git command may run against a GIT_DIR this line set
            if _prog(toks[0]) in _EXPORTERS:
                for a in toks[1:]:
                    m = _ENV_ASSIGN_RE.match(a)
                    if m is not None and m.group(1) == "GIT_DIR" and not _unprovable_dir(m.group(2)):
                        exports.append(_join(here, m.group(2)))
            nested = _lib.nested_command(toks)
            if nested is not None:
                walk(nested, unknown or env_unknown)
                continue
            prog = _prog(toks[0])
            if prog.lower() in _lib.SHELL_PROGRAMS:
                # A shell with no `-c` body reads its script from standard input: a here-string is walked
                # as a command, a heredoc body was walked by _mask_substitutions, and a pipe or a file
                # redirect (the text cannot be read) is a main-tree landing when the command names git
                # and a landing verb.
                body, heredoc, from_stdin = _shell_stdin(toks)
                if body is not None:
                    walk(body, unknown or env_unknown)
                elif from_stdin and not heredoc and _names_landing(raw_text):
                    add(["git", "merge"], here, True)
                continue
            if _has_expansion(toks[0]) and _has_verb(raw_text):
                # The program word is built by the shell (`$(echo git) merge`, `G=git; $G merge`,
                # `${G:-git} merge`, `$'git' merge`, `$G mer''ge`): whatever it runs, the command names a
                # landing verb.
                add(["git", "merge"], here, True)
                continue
            if prog in _CD_PROGRAMS:
                cds += 1
                continue
            if not _is_git_word(toks[0]) and prog.lower() not in _TEXT_ONLY | _DATA_CARRIERS:
                # Two separate walks for a program that is not in `_lib.PASSTHROUGH_PROGRAMS` and not a text
                # or data carrier. (1) Whitespace arguments: ONLY for a program on the closed `_RUNNERS` list
                # (`watch "git merge x"`, `script -c "git merge x"`); any other program's quoted text is data.
                # (2) First git token: a wrapper list can never be complete (`stdbuf`, `arch`, a shell
                # function), so the first argument that names git starts a git command, read like any other
                # (`caffeinate git -C <lane> merge` stays a lane merge). `_DATA_CARRIERS` (`ssh`, `gh`,
                # `curl`, `jq`, ...) skip both walks.
                if prog.lower() in _RUNNERS:
                    for spaced in _spaced_commands(toks):
                        walk(spaced, unknown or env_unknown)
                k = _git_word_index(toks)
                if k is not None:
                    toks = toks[k:]
                    prog = _prog(toks[0])
            if (
                prog.lower().startswith("git-") and prog[4:].lower() in _VERBS
            ):  # the dashed spelling: git-merge, git-pull
                toks = ["git", prog[4:].lower()] + toks[1:]
                prog = "git"
            if prog.lower() != "git":
                stray = _stray_verb(toks, command)
                if stray is not None:
                    add(stray, here, True)
                continue
            toks = ["git", *toks[1:]]  # `=git`, `GIT`, `/usr/bin/git`: the rules below read plain `git`
            argv = _lib._strip_git_globals(toks)
            if not argv:
                if len(toks) > 1 and _has_verb(command):
                    # `git -C` with no subcommand left: the splitter lost the verb (a quote or heredoc the
                    # masking did not model). Fail closed: the landing verb is somewhere in this command.
                    add(["git", "merge"], here, True)
                continue
            where, override, globs, i = here, False, toks[1 : len(toks) - (len(argv) - 1)], 0
            aliases: dict[str, str] = {}
            opaque = env_alias  # an alias definition the hook cannot read
            odd = False  # a global option this gate does not know: the subcommand may not be argv[1]
            opt_gitdir: str | None = None  # a literal --git-dir value
            work_tree_opt = False  # --work-tree given: proves nothing without a literal git directory
            while i < len(globs):
                g = globs[i]
                if g == "-C" and i + 1 < len(globs):
                    if _unprovable_dir(globs[i + 1]):
                        override = True  # the shell expands it to a directory the hook cannot see
                    else:
                        where = _join(where, globs[i + 1])
                    i += 2
                    continue
                if g == "-c" or (g.startswith("-c") and not g.startswith("--")):
                    has_next = g == "-c" and i + 1 < len(globs)
                    opaque = _read_alias(globs[i + 1] if has_next else g[2:], aliases) or opaque
                    i += 2 if g == "-c" else 1
                    continue
                if g.startswith("--"):
                    name, eq, val = g.partition("=")
                    if name in _VALUE_GLOBALS:
                        if not eq:
                            val = globs[i + 1] if i + 1 < len(globs) else ""
                            i += 1
                        if name == "--config-env":
                            opaque = True  # an option value read from the environment: may define an alias
                        elif name == "--git-dir":
                            if val and not _unprovable_dir(val):
                                opt_gitdir = val
                            else:
                                override = True
                        elif name == "--work-tree":
                            work_tree_opt = True
                    elif name not in _FLAG_GLOBALS:
                        odd = True
                elif g not in _SHORT_GLOBALS:
                    odd = True
                i += 1
            if odd and any(t in _VERBS or _has_expansion(t) for t in argv[1:]):
                # An option this gate does not know may take a value, so which word is the subcommand is
                # not provable: when a later word is a landing verb, read the segment as a main-tree landing.
                add(["git", "merge"], where, True)
                continue
            resolved = _resolve_alias(argv, aliases, opaque)
            if resolved is None:
                # The subcommand is built by the shell (`$X`, `$'merge'`) or is an inline alias the parse
                # cannot read: whatever the command text names, read it as a landing in the main tree.
                add(["git", "merge"], where, True)
                continue
            # A literal --git-dir (or a GIT_DIR written in front of this command) names the repo git runs
            # against whatever the working directory is: decide by that repo. --git-dir wins over GIT_DIR.
            literal_dir = opt_gitdir if opt_gitdir is not None else prefix_env.get("GIT_DIR")
            if work_tree_opt and literal_dir is None:
                override = True
            if literal_dir is not None:
                if override and not os.path.isabs(os.path.expanduser(literal_dir)):
                    add(resolved, where, True)  # a relative path from a directory that is unprovable
                else:
                    add(resolved, _join(where, literal_dir), unknown)
            else:
                add(resolved, where, unknown or env_unknown or override, tuple(exports))
            hit = _classify(resolved)
            if hit is not None and hit.reason == REASON_SYMBOLIC_REF and not hit.door_only:
                wrote = True  # a HEAD pointed somewhere: the commands after it may run in the base's tree
        finally:
            if wrote:
                taint[0] = True
    if (
        cds > n_lead
    ):  # a cd the leading chain does not account for: no segment's directory is provable
        out = [s._replace(unknown=True) for s in out]
    return out


# Per-call cap for the git calls of the landing-verb path (`_probe`, the committed read, `_head_is_base`). Per
# directory the worst case is two probes, `show`, `ls-tree` and `_head_is_base` = 5 calls; a timeout among them goes
# to `_fault` -> `_near_local_merge`, which runs `show` and `ls-tree` once more = 7 calls, so 7 x 8 s = 56 s stays
# under Claude Code's default 60 s hook timeout (at 15 s each it could reach 105 s). Raise it only with that sum.
_GIT_TIMEOUT = 8


def _read_regular(path: str, limit: int = -1) -> str:
    """The text of the REGULAR file at `path` (at most `limit` characters when `limit` >= 0). Opens with
    O_NONBLOCK and checks the type on the descriptor, so a FIFO or a device planted at a path this gate reads
    (an interpreter can `mkfifo` one) raises OSError at once instead of blocking the hook until its timeout.
    Raises OSError (not a regular file, missing, unreadable) or ValueError (not UTF-8)."""
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0))
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError(f"not a regular file: {path}")
        with os.fdopen(fd, encoding="utf-8", closefd=False) as fh:
            return fh.read(limit)
    finally:
        os.close(fd)


def _rev_parse(where: str, *flags: str, lines: int | None = None) -> list[str] | None:
    """`git rev-parse <flags>` in `where`: its output lines, or None on failure or a line count that is not
    `lines` (default: one line per flag)."""
    proc = subprocess.run(
        ["git", "-C", where or ".", "rev-parse", *flags],
        capture_output=True,
        text=True,
        timeout=_GIT_TIMEOUT,
        env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
    )
    out = (proc.stdout or "").splitlines()
    if proc.returncode != 0 or len(out) != (len(flags) if lines is None else lines):
        return None
    return out


def _probe(where: str) -> tuple[str, str, str] | None:
    """(git-dir, git-common-dir, toplevel) as git printed them, or None when `where` is not in a repo.
    The toplevel is "" inside a git directory or a bare repo, where git has no work tree."""
    full = _rev_parse(where, "--git-dir", "--git-common-dir", "--show-toplevel")
    if full is not None:
        return full[0], full[1], full[2]
    two = _rev_parse(where, "--git-dir", "--git-common-dir")
    return (two[0], two[1], "") if two is not None else None


def _read_lane(root: str) -> dict:
    """The CHECKED-OUT manifest's `lane` object at `root`; {} when the file is missing, unreadable, not JSON or
    misshapen (all of which read as pr mode). Only the fallback of `_land_info` and `_near_local_merge` reads
    it, when the committed manifest cannot be read (see `_committed_lane`)."""
    try:
        data = json.loads(_read_regular(os.path.join(root, ".claude", "oversight", "manifest.json")))
    except (OSError, ValueError):
        return {}
    lane = data.get("lane") if isinstance(data, dict) else None
    return lane if isinstance(lane, dict) else {}


class _Committed(NamedTuple):
    """The manifest as committed at HEAD of the main worktree.

    state "lane": the file is committed and is JSON; `lane` is its `lane` object ({} when it has none, or a
    misshapen one: that reads as pr). state "absent": HEAD resolves and its tree has no manifest. state
    "indeterminate": git could not answer (no git, a timeout, an unborn or broken HEAD, an unreadable object)
    or the committed file is not valid JSON.
    """

    state: str
    lane: dict


_INDETERMINATE = _Committed("indeterminate", {})


def _git_env() -> dict[str, str]:
    """The hook's environment minus every git variable that picks a repository or an object store."""
    env = {k: v for k, v in os.environ.items() if k not in _GIT_REPO_ENV}
    env["GIT_TERMINAL_PROMPT"] = "0"
    return env


def _committed_lane(common: str) -> _Committed:
    """The manifest committed at HEAD of the main worktree of the repo whose git-common-dir is `common`.

    `git --git-dir=<common> show HEAD:<manifest>`: HEAD of the common directory is the main worktree's HEAD,
    the same commit `lane_reftx_audit.committed_manifest` reads, whatever worktree the command runs in and
    whatever is checked out or edited there. `--no-replace-objects` keeps a `refs/replace/` entry from
    swapping the blob; the repo-choosing variables are removed from the environment. When `show` fails,
    `ls-tree` tells "no manifest committed" (HEAD resolves, empty listing: state absent) from "git could not
    answer" (indeterminate). Never raises: any failure is indeterminate, which the callers answer from the arm-only fallback
    (the installed shim's baked mode, then the checked-out copies); that fallback is weaker than a committed read,
    see BYPASS in the module docstring.
    """
    base_cmd = ["git", "--no-replace-objects", f"--git-dir={common}"]
    try:
        shown = subprocess.run(
            [*base_cmd, "show", f"HEAD:{MANIFEST_REL}"],
            capture_output=True,
            timeout=_GIT_TIMEOUT,
            env=_git_env(),
        )
        if shown.returncode == 0:
            data = json.loads(shown.stdout)
            lane = data.get("lane") if isinstance(data, dict) else None
            return _Committed("lane", lane if isinstance(lane, dict) else {})
        listed = subprocess.run(
            [*base_cmd, "ls-tree", "-z", "HEAD", "--", MANIFEST_REL],
            capture_output=True,
            timeout=_GIT_TIMEOUT,
            env=_git_env(),
        )
        if listed.returncode == 0 and not listed.stdout.strip():
            return _Committed("absent", {})
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return _INDETERMINATE


_SHIM_BAKE_LINE = re.compile(r"^(MODE|BASE)='([^']*)'$")


def _shim_lane(common: str) -> dict:
    """The arm signal of the INSTALLED reftx shim, read with no git call: `<common>/hooks/reference-transaction`
    bakes `MODE='local_merge'` and `BASE='refs/heads/<base>'` at install (`lane_reftx_install.py`). Returns the
    `lane` shape `_land_info` reads (`land_mode`, `base_ref`) when the shim says local_merge, and {} when
    there is no shim, it is unreadable, or it says anything else. It only ARMS, and it arms WHATEVER the
    committed manifest says (a readable pr, no manifest, or an unreadable read): the reftx backstop enforces
    the baked mode anyway, so the fast gate agrees with it. That is what keeps a `.git/HEAD` pointed at a branch
    whose manifest says pr (or has none) from disarming the door. It does not follow `core.hooksPath` (that
    needs git), so a repo that moved its hooks directory gets no help here."""
    try:
        head = _read_regular(os.path.join(common, "hooks", "reference-transaction"), 16384)
    except (OSError, ValueError):
        return {}
    baked: dict[str, str] = {}
    for raw in head.splitlines():
        m = _SHIM_BAKE_LINE.match(raw)
        if m:
            baked.setdefault(m.group(1), m.group(2))
    if baked.get("MODE") != LAND_MODE:
        return {}
    base = baked.get("BASE", "")
    ref = base[len(_HEADS) :] if base.startswith(_HEADS) else ""
    return {"land_mode": LAND_MODE, "base_ref": ref}


def _main_head_is_shim_base(common: str, shim: dict) -> bool:
    """False when the installed shim bakes a base and `<common>/HEAD` (the main worktree's HEAD, a plain file
    read, no git call) does NOT name that branch byte for byte (`ref: refs/heads/<base>`, compared EXACTLY, case
    sensitively): a HEAD pointed elsewhere (one interpreter write, or a detached one) makes the committed read
    come from whatever branch it was pointed at, so its manifest, and the `base_ref` in it, cannot be trusted
    over the base the backstop enforces. `_land_info` then treats the committed read as indeterminate, which
    puts the shim's BASE first. True when there is no shim, the shim bakes no usable base (nothing to compare),
    or HEAD names the base branch. A HEAD that cannot be read counts as not naming it (the shim wins).

    The exact compare is deliberate and is the opposite of `_hits_base`: `_hits_base` folds case in the DENY
    direction (widening what is blocked is safe), but this answer is the ALLOW direction (true means "trust the
    committed `base_ref` over the shim's BASE"). Git's packed-refs lookup is case sensitive, so a case-variant
    branch (`refs/heads/WORK/BASE`) is a different branch that can hold a decoy manifest; folding case here
    would trust it. Do not harmonize this with `_hits_base`. No legitimate main HEAD is a case variant of the
    baked branch (`checkout`, `switch` and `symbolic-ref HEAD` are denied). Two HEAD forms git accepts also
    count as "not the base" and so fail safe (the shim's BASE leads): `ref:refs/heads/<base>` with no space,
    and a reftable repo's placeholder HEAD (`ref: refs/heads/.invalid`); in those repos a committed `base_ref`
    change does not move the door until `lane.sh land-guard` reinstalls the shim."""
    base = shim.get("base_ref") if shim else None
    if not isinstance(base, str) or not base:
        return True
    try:
        first = _read_regular(os.path.join(common, "HEAD"), 4096).partition("\n")[0].strip()
    except (OSError, ValueError):
        return False
    return first == f"ref: {_HEADS}{base}"


def _head_is_base(where: str, base_ref: str) -> bool:
    """True when the tree at `where` has the base branch checked out (`git symbolic-ref HEAD refs/heads/<base>`
    in a lane gets there without `checkout`). A HEAD git cannot resolve reads as the base: fail closed."""
    head = _rev_parse(where, "--symbolic-full-name", "HEAD", lines=1)
    if head is None:
        return True
    return head[0].startswith(_HEADS) and _hits_base(head[0], base_ref)


def _land_info(where: str) -> _Land | None:
    """What the repo containing `where` says about landing, or None when `where` is not in a repo.

    The door arms from the manifest COMMITTED at HEAD of the main worktree (`_committed_lane`): `land_mode ==
    local_merge` there arms it and its `base_ref` is the base, whatever the main worktree's checked-out copy, a
    lane's copy or an uncommitted edit says (an edit can neither disarm the door nor arm it, nor change which
    branch it watches). A committed state without a manifest, or with one that is not local_merge, is pr, UNLESS
    the installed reftx shim bakes local_merge (`_shim_lane`, a file read, no git call): the shim arms the door
    whatever the committed answer is, because the backstop enforces its baked mode anyway (and it is what keeps
    a `.git/HEAD` redirected at a branch whose manifest says pr from disarming the door). When the committed
    manifest cannot be read (`indeterminate`: git cannot answer, or the committed file is not JSON) the shim is
    followed by the checked-out copies at the main root and the lane top, which can only ARM too. Any of them
    saying local_merge arms the door, the first `base_ref` found (committed, then shim, then copies) is the base,
    and the fallback signals never disarm anything. The committed `base_ref` is trusted over the shim's `BASE`
    only while `<common>/HEAD` names the branch the shim baked EXACTLY (`_main_head_is_shim_base`, a case-sensitive
    compare: the allow direction): with HEAD pointed anywhere else (a case variant included), the committed read comes from the branch it was pointed at, so the read counts as
    indeterminate and the shim's `BASE` leads. If none of them says local_merge the door is open (see
    BYPASS)."""
    probe = _probe(where)
    if probe is None:
        return None
    base = where or "."
    gitdir = os.path.realpath(os.path.join(base, probe[0]))
    common = os.path.realpath(os.path.join(base, probe[1]))
    top = os.path.realpath(os.path.join(base, probe[2])) if probe[2] else ""
    local_merge = False
    base_ref = ""
    committed = _committed_lane(common)
    shim = _shim_lane(common)
    if committed.state == "indeterminate" or not _main_head_is_shim_base(common, shim):
        roots: list[str] = []
        if os.path.basename(common) == ".git":
            roots.append(os.path.dirname(common))
        if top and top not in roots:
            roots.append(top)
        lanes = [shim, *(_read_lane(root) for root in roots)]
    else:
        lanes = [committed.lane, shim]
    for lane in lanes:
        if lane.get("land_mode") == LAND_MODE:
            local_merge = True
            ref = lane.get("base_ref")
            if not base_ref and isinstance(ref, str):
                base_ref = ref
    is_lane = gitdir != common
    if is_lane and local_merge and base_ref and _head_is_base(where, base_ref):
        is_lane = (
            False  # a lane whose HEAD was pointed at the base branch is the base branch's tree
        )
    return _Land(local_merge, is_lane, base_ref)


def _common_dir_from_files(where: str) -> str:
    """The git-common-dir of the repo containing `where`, read from the `.git` entry nearest above it with no
    git process (the gate-fault path must not depend on the thing that may have faulted): a `.git` directory is
    the common dir; a `.git` file (`gitdir: <path>`, a linked worktree) names a git dir whose `commondir` file,
    when present, names the common one. "" when none is found or a file cannot be read."""
    try:
        d = os.path.abspath(where or ".")
        while True:
            entry = os.path.join(d, ".git")
            if os.path.isdir(entry):
                return os.path.realpath(entry)
            if os.path.isfile(entry):
                first = _read_regular(entry, 4096).partition("\n")[0].strip()
                if not first.startswith("gitdir:"):
                    return ""
                gitdir = os.path.realpath(os.path.join(d, first[len("gitdir:") :].strip()))
                try:
                    rel = _read_regular(os.path.join(gitdir, "commondir"), 4096).partition("\n")[0].strip()
                except OSError:
                    return gitdir
                return os.path.realpath(os.path.join(gitdir, rel)) if rel else gitdir
            parent = os.path.dirname(d)
            if parent == d:
                return ""
            d = parent
    except (OSError, ValueError):
        return ""


def _near_local_merge(where: str) -> bool:
    """Used only when the gate itself faulted, to decide between failing closed and allowing: does the repo
    around `where` say local_merge? The same sources as `_land_info`: the installed shim's baked local_merge arms
    it, else the manifest committed at HEAD of the main worktree decides when git can read it (the common dir is
    found from the `.git` entries, with no git call to find it); only when that is indeterminate, or no repo is
    found, do the checked-out manifests decide (the main root's and the nearest one above `where`, either
    saying local_merge arms it), pure file reads."""
    common = _common_dir_from_files(where)
    roots: list[str] = []
    if common:
        if _shim_lane(common):
            return True
        committed = _committed_lane(common)
        if committed.state != "indeterminate":
            return committed.lane.get("land_mode") == LAND_MODE
        if os.path.basename(common) == ".git":
            roots.append(os.path.dirname(common))  # the main root, as `_land_info` reads it
    near = _nearest_manifest_root(where)
    if near and near not in roots:
        roots.append(near)
    return any(_read_lane(root).get("land_mode") == LAND_MODE for root in roots)


def _nearest_manifest_root(where: str) -> str:
    """The nearest directory at or above `where` that holds a checked-out manifest file, or ""."""
    d = os.path.abspath(where or ".")
    while True:
        if os.path.isfile(os.path.join(d, ".claude", "oversight", "manifest.json")):
            return d
        parent = os.path.dirname(d)
        if parent == d:
            return ""
        d = parent


def _fault(exc: Exception, where: str, command: str) -> tuple[bool, str]:
    """A fault of the gate itself: block when it could be hiding a landing verb in a local_merge repo."""
    try:
        if _VERB_RE.search(command or "") and _near_local_merge(where):
            return True, f"{INTERNAL_ERROR_REASON}:{type(exc).__name__}"
    except Exception:
        pass
    return False, ""


def _symref_reaches_base(where: str, ref: str, base_ref: str) -> bool:
    """True when `ref` is a symbolic ref that (through up to five links) points at the base branch, so that
    `git update-ref <ref> <commit>` without --no-deref moves the base. `git symbolic-ref -q` exits 1 for a ref
    that is not symbolic; any other failure fails closed."""
    cur = ref
    for _ in range(5):
        proc = subprocess.run(
            ["git", "-C", where or ".", "symbolic-ref", "-q", cur],
            capture_output=True,
            text=True,
            # Deliberately NOT `_GIT_TIMEOUT` (FIX_r1): this chain runs only for an `update-ref` of a symbolic ref
            # (rare) and is outside the 7-call budget above; a timeout here is a fault, which fails closed.
            timeout=15,
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
        )
        if proc.returncode == 1:
            return False
        target = (proc.stdout or "").strip()
        if proc.returncode != 0 or not target:
            return True
        if _hits_base(target, base_ref):
            return True
        cur = target
    return True


def _decide(command: str, cwd: str) -> tuple[bool, str]:
    if os.environ.get(LEVER) == "1" or not command or not command.strip():
        return False, ""
    lands: dict[str, _Land | None] = {}

    def land_of(where: str) -> _Land | None:
        if where not in lands:
            lands[where] = _land_info(where)
        return lands[where]

    def judge(hit: _Hit, where: str, unknown: bool) -> str | None:
        """The block reason for `hit` run in `where`, or None. May raise (the caller turns that into a fault)."""
        land = land_of(where)
        if (land is None or not land.local_merge) and (
            unknown or not os.path.isdir(where or ".")
        ):
            # A directory that does not exist is a path the hook mis-resolved (an expansion it could not
            # see), and a directory that is no repo, or a repo that is not local_merge, while the real one
            # is unprovable (GIT_DIR names it and `-C` is a decoy) is no proof of "no landing" either: fail
            # closed by reading the segment as the main tree of cwd when cwd is in a repo.
            cwd_land = land_of(cwd)
            if cwd_land is not None or land is None:
                land, unknown, where = cwd_land, True, cwd
        if land is None or not land.local_merge:
            return None
        if hit.everywhere:
            return hit.reason
        if hit.base_door and (
            _names_base_branch(hit.ref, land.base_ref)
            or (hit.reason == REASON_UPDATE_REF and hit.ref is None and land.base_ref)
        ):
            # A second door: pointing any ref at the base branch (`symbolic-ref <ref> refs/heads/<base>`), or
            # moving the base branch's own ref (`git -C <lane> update-ref refs/heads/<base> <commit>`, or refs
            # the hook cannot see, the `--stdin` form) from a lane worktree. A lane updates its own branch
            # with a literal ref.
            return hit.reason
        if (
            hit.reason == REASON_UPDATE_REF
            and not hit.no_deref
            and hit.ref is not None
            and not _has_expansion(hit.ref)
            and _symref_reaches_base(where, hit.ref, land.base_ref)
        ):
            return hit.reason  # `update-ref <alias of the base>` follows the symbolic ref to the base branch
        if hit.door_only:
            return None
        if land.is_lane and not unknown:
            return None
        if hit.ref_check and not _hits_base(hit.ref, land.base_ref):
            return None
        return hit.reason

    for seg in _segments(command, cwd):
        hit = _classify(seg.argv)
        if hit is None:
            continue
        for where, unknown in [(seg.where, seg.unknown), *[(p, False) for p in seg.also]]:
            try:
                reason = judge(hit, where, unknown)
            except Exception as exc:
                block, fault_reason = _fault(exc, where, command)
                if block:
                    return True, fault_reason
                continue
            if reason is not None:
                return True, reason
    return False, ""


def decision(command: str, cwd: str) -> tuple[bool, str]:
    """Pure policy: should this Bash command, run in `cwd`, be blocked? -> (block, reason).

    Never raises: an unexpected error is a block `gate-internal-error:<ExceptionType>` inside a
    local_merge repo and an allow anywhere else (see the module docstring)."""
    try:
        return _decide(command, cwd)
    except Exception as exc:
        return _fault(exc, cwd, command)


def message_for(reason: str) -> str:
    """The deny text for a block reason `decision` returned (not for a gate-internal-error one)."""
    if reason == REASON_CHERRY_PICK_CONTINUE:
        return (
            f"{HOOK_NAME}: blocked git cherry-pick --continue ({reason}): finish with git commit so gate 3b "
            "reviews it. In a local_merge repo cherry-pick --continue commits without the pre-commit review. "
            "Record the review (`record_review.py --pre-commit ...` as its own call), then "
            "`git commit -F <msgfile> -- <paths>`. See ~/.claude/.enforcement/log.jsonl."
        )
    if reason == REASON_AM_CONTINUE:
        return (
            f"{HOOK_NAME}: blocked git am --continue ({reason}): git am commits each patch without the "
            "pre-commit review. Undo it with `git am --abort` and redo the work as reviewed commits "
            "(`git commit -F <msgfile> -- <paths>` after `record_review.py --pre-commit ...`), in a lane. "
            "See ~/.claude/.enforcement/log.jsonl."
        )
    if reason == REASON_MERGE_CONTINUE:
        return (
            f"{HOOK_NAME}: blocked git merge --continue ({reason}): finish with git commit so gate 3b "
            "reviews it. In a local_merge repo a merge is finished by the reviewed commit, never by "
            "merge --continue (which commits without the pre-commit review). Record the review "
            "(`record_review.py --pre-commit ...` as its own call), then `git commit -F <msgfile> -- <paths>`. "
            "See ~/.claude/.enforcement/log.jsonl."
        )
    what = _WHAT.get(reason, "this git command")
    return (
        f"{HOOK_NAME}: blocked typed {what} ({reason}) in the main tree of a local_merge repo: use "
        "lane.sh land, or do it in a lane. `lane.sh land` and `lane.sh land-recover` are the only doors "
        "from a lane to the base branch; in a lane worktree `git merge` is allowed. "
        "See ~/.claude/.enforcement/log.jsonl."
    )
