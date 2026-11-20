#!/usr/bin/env python3
"""rm_scratch_gate -- ASK (never deny) before a recursive `rm` unless it is provably confined to scratch space.

WHY: the settings.json `permissions.ask` rules `Bash(rm -rf:*)` / `Bash(rm -fr:*)` fire even in bypassPermissions
mode, so an agent deleting its OWN scratch directory prompted the operator every time. This gate (pretooluse_bash.py,
ask gate 9) is the path-aware replacement. Opt-in by marker ~/.claude/.rm_gate_on: the operator approved switching it
on 2026-10-22; while the marker exists the two settings rules are removed, and removing the marker requires restoring
them.

DESIGN: a conservative allowlist of ONE simple shape. Everything it cannot prove asks. Nothing here is a denylist of
dangerous commands; it is a short list of provably-safe ones.

A command is only inspected if it could run a recursive rm: a lower-cased, quote- and backslash-stripped copy of it
holds an `rm` word or a `find ... -delete` (which always asks), and the screen above `_RMW` finds a recursive-looking
flag or a `$` after the rm word on its line, or an xargs/-exec runner. Then it is allowed ONLY when ALL of these hold; otherwise it asks:
 (a) the command splits (on `;`, `&&`, `||`, `|`, `&`, newline; `$(...)`, backticks, `<(..)`, `>(..)`, `${..}` stay
     whole) into readable segments: no `;;`, `case`, `((`, function `(`, an array literal that is not a plain
     `NAME=(words)` with an ordinary upper-case name (`functions=(..)`, `path=(..)`, `commands=(..)` and any name in
     `_TAINT` stay unreadable), unbalanced quote or group. A plain array
     assignment or a whole-array / constant-index read (`${A[@]}`, `${A[0]}`) elsewhere is fine; a target taken from
     an array or variable is unprovable (b). Pipes,
     loops, background jobs and substitutions elsewhere in the command are fine (#nnnn), but a segment that
     holds rm must hold no substitution and must not sit inside a subshell, brace group or compound command;
 (a2) once a recursive rm is found, none of these appears anywhere (quoted or not, unquoted heredoc bodies
     included): backslash-newline, eval, source, `.`, read, declare, typeset, local, unset, export, alias, ln,
     symlink, mapfile, readarray, getopts, let, printf -v, print -v, `set -A` / `set +A` (any flag spelling), `hash -p`,
     `hash -d`, wait -p, `function`, `+=`, `$((`, nor an arithmetic
     context (`[[`, `((`, `$[`, `name[`, `${a[..]}`, `${x:n}`), which can assign a variable a value only names;
 (a3) once a recursive rm is found, a BEST-EFFORT TEXT DENYLIST of zsh rebinding forms asks. It is not a proof that no
     rebinding exists: it matches the listed shapes only. Listed: an assignment (`NAME=`, `NAME+=`, `NAME=(..)`) to a name
     in `_TAINT` (IFS PATH HOME TMPDIR, the tied zsh parameters `path` `fpath` `cdpath` `module_path`, the zsh/parameter
     tables `functions` `commands` `aliases` `galiases` `saliases` `nameddirs` `options` `builtins` `dis_*` `reswords`
     `*_functions`, ...), also with the quotes and backslashes removed (`pa\\th=x`, `'path'=x`); `hash NAME=path`; an
     assign-default expansion with any flag group on such a name (`${(A)path::=x}`, `${path:=x}`, `${commands=x}`) or
     through a `(P)` indirection (`${(P)n::=x}`); `zparseopts` or `vared` naming one; and ANY word that, with quotes and
     backslashes removed, is exactly one of the lower-case names (`path`, `functions`, `commands`, `options`, `modules`
     ..): that catches `s\\et -A functions ..`, `'print' -v path ..`, `zstyle -a .. path`, `getln path`, `strftime -s
     path ..`, `zformat -f path ..`, `zstat -A path ..`, at the price of asking on an innocent word (`ls modules; rm -rf
     $T`). KNOWN LEFTOVERS, not caught by the text: a quoted or escaped command word whose written name is not a listed
     word (`pr''int -v $n ..`), a name held in a variable other than the `(P)` assign form (`getln $n`, `zstyle -a .. $n`),
     any other builtin that writes a parameter it is given by name, `autoload` of a function file already planted on a
     writable `fpath`, and a rebinding made in an earlier tool call (`unfunction rm` is no rebinding by itself). Declarations that only
     change a special parameter's type or attributes (`integer path`, `float path`, `readonly -a path`) rebind nothing
     and are not checked;
 (b) every operand of every recursive rm is a literal absolute path, or `$VAR` / `${VAR}` / `"$VAR"` optionally
     followed by a literal `/suffix`. VAR is named EXACTLY once as a bare word in the whole command (so `for VAR in`,
     `{VAR}>`, `select VAR` or a second assignment untrusts it; `$VAR` reads do not count), in a top-level
     `VAR=<literal absolute path, no spaces, no $>` segment that follows `;`, a newline or nothing (never `&&` or
     `||`), is not piped or backgrounded, and comes before the rm. VAR may also be TMPDIR, but only with a further
     component. `rm -f "$VAR/x"` with such a VAR is not counted as recursive;
 (c) no operand holds a `..` component, a glob or brace character, or `~`; a relative operand always asks (cwd is
     never consulted);
 (d) the realpath of the operand (which follows every existing symlink, with no earlier normalisation) is also
     inside an allowed root;
 (e) allowed roots: `/tmp/<x>/...`, `/private/tmp/<x>/...` (anything under `claude-*` must be at or below
     `claude-*/<project>/<session-uuid>/`, and that uuid must equal the hook event's session id when it has one),
     `$TMPDIR/<x>/...`. `/var/folders` is a root only through what TMPDIR resolves to.
`bash -c` scripts, heredoc bodies that may run, and any `rm` token after an unknown wrapper (`caffeinate -i rm -rf`,
`find -exec rm -rf {} +`) are analysed with the same rules; a nested script sees none of the outer variables. A
heredoc body may run when the command holds a shell, eval, source, xargs, exec, a substitution or a `$` command
word anywhere (`_RUNNER`), or one of the few words that can rebuild or rename a command (`_MAYRUN_WORDS`:
backslash-newline, alias, shopt or expand_aliases, `function` or `name()`, ln or symlink, a `.` command), or later runs
a file the command writes (`cat > f <<'EOF' .. EOF; ./f`, also behind `nohup`, `sudo`, `then`, `trap ./f EXIT`,
`find -exec {} \\;`; the launchers and keywords are stripped through `_lib.unwrap_command`). A body only written or
printed (`cat > f <<'EOF'`) is data, and so is one next to an assignment builtin that evaluates nothing (`export
X=1`, `read X`, `declare -a A`, `unset X`, `let N=1+1`, `X+=1`, `echo $((1+1))`: #nnnn stopped counting the bare word
alone). An arithmetic context that can EVALUATE a variable's value still counts (`_arith_may_eval`), because a value built
from pieces runs a command when evaluated (`X='a[$'; Y='(./f)]'; Z=$X$Y`, then `let Z`, `declare -i W=Z`, `$((Z))`,
`[[ Z -eq 0 ]]`, `read "$Z"`; verified in bash): `let` with a name or `$` in an argument, `declare`/`typeset`/`local`
with `-i`, `$((..))` or `((..))` holding a name or `$`, `[[`, `$[`, a subscript, `${x:n}`, and `read`, `declare`, `typeset`,
`local`, `unset`, `export`, `mapfile`, `readarray`, `getopts`, `printf -v` or `wait -p` followed by a `$` argument. A
written target is `>`, `>>`, `>|`, `tee` or a `dd` `of=` word (`of=` must be a word of its
own, so `--prof=x` is not one). An rm run by xargs or parallel always asks (its input may supply -r). `RM` and
`/BIN/RM` count as rm.

A command word that is a `$` expansion, and any rm argument holding `$`, is treated as possibly recursive and asks
unless every operand is provable. `git rm` is not a filesystem delete (tracked files, recoverable) and passes; `gsutil
rm -r` and the like ask. `NAME[i]=` counts as an assignment of NAME. TMPDIR counts only when its realpath is under
/private/var/folders, /private/tmp or /tmp, and the claude-* own-session rule is applied to the final path whichever
root matched. Known residual:
a symlink created inside the same command by something other than `ln`/`symlink` (a python or tar step) is invisible
to the realpath check, which runs before the command does. A heredoc body run by an interpreter other than a shell (`python3 - <<EOF`
calling os.system) is not analysed. A written body copied, moved or installed under another name (`cp f g; ./g`,
`mv f g`, `install -m 755 f g`, `cp f g; cp g h; ./h`) is: the destination's name is tracked like the written one
(#nnnn part b; `-t DIR` keeps the names, and an unreadable copy of a tracked file counts as may-run). Residual:
copies by rsync, ditto, tar, cpio or an interpreter (`python3 -c shutil.copy`) are not analysed.

Fail-safe: the dispatcher asks when this module raises or cannot be imported. CSA_DISABLE_HOOKS is honoured upstream.
"""
from __future__ import annotations

import fnmatch
import os
import re
import shlex
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _lib  # noqa: E402
import write_gate_bash as wgb  # noqa: E402

HOOK_NAME = "rm_scratch_gate"
_MAX_DEPTH = 3
_TEMP_BASES = ("/tmp", "/private/tmp")
_UUID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
_ASSIGN = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)=(.*)$", re.S)
_VARREF = re.compile(r"^\$(?:\{([A-Za-z_][A-Za-z0-9_]*)\}|([A-Za-z_][A-Za-z0-9_]*))(/.*)?$", re.S)
_RM_WORD = re.compile(r"(?<![\w.-])(?:[\w./-]*/)?rm(?![\w.-])")
_FORBIDDEN = re.compile(
    r"\\\n|\+=|printf\s+-v|\$\(\(|wait\s+-\w*p|\bfunction\s"
    # zsh writes a named parameter from these without an assignment word: `print -v NAME`, `set -A NAME ..` (any flag
    # spelling: `-A`, `+A`, `-eA`, `-o x -A`), and `hash -p`/`hash -d` bind a command name or directory
    r"|(?<![\w./-])print\s+(?:-\S+\s+)*?-\w*v"
    r"|(?<![\w./-])set\b[^;&|\n]*?\s[-+][A-Za-z]*A\b"
    r"|(?<![\w./-])hash\s+(?:-\S+\s+)*?-\w*[pd]"
    r"|(?<![\w./-])(?:eval|source|read|declare|typeset|local|unset|export|alias|ln|symlink|mapfile|readarray|getopts|let)(?![\w.-])"
    r"|(?:^|[;&|\n(]\s*)\.\s"
)
# What makes a heredoc body that is only WRITTEN possibly RUN (#nnnn part a): the _FORBIDDEN shapes that can
# rebuild or rename a command word. The pure assignment builtins (export, read, declare, typeset, local, unset, let,
# getopts, mapfile, readarray, `printf -v`, `wait -p`, `+=`, `$((`) are left out of THIS list: a bare one sets a variable
# and cannot make `./f` run a file or turn `g` into `./f`. When one EVALUATES a variable's value as arithmetic it can
# run code anyway, and `_arith_may_eval` (below) counts that. Kept: a backslash-newline (`./\<nl>f`), alias, shopt/expand_aliases,
# function and `name()` (a function defined without the keyword), ln/symlink and a leading `.`; _RUNNER (shell, eval, source, xargs, exec, `$` command word) is checked
# beside it.
_MAYRUN_WORDS = re.compile(
    r"\\\n|\bfunction\s"
    r"|(?<![\w./$-])[A-Za-z_][\w-]*\s*\(\s*\)"
    r"|(?<![\w./-])(?:alias|shopt|expand_aliases|ln|symlink)(?![\w.-])"
    r"|(?:^|[;&|\n(]\s*)\.\s"
)
# Substitutions run in a subshell, so outside an rm segment they cannot change what the rm deletes (#nnnn).
_SUBST = re.compile(r"\$\(|`|<\(|>\(")
# An arithmetic context evaluates a variable's value as an expression, so `X=S=0; [[ X -eq 0 ]]` assigns S without
# naming it; any of these in a command with rm asks: `[[`, `((`, `$[`, `${a[..]}`, `${x:n}`, `a[..]`.
# A plain whole-array or constant-index READ (`${A[@]}`, `${A[*]}`, `${#A[@]}`, `${!A[@]}`, `${A[0]}`) evaluates no
# expression, so it is not one; any other subscript (`${A[$i]}`, `A[0]=x`, `${A[@]:X}`) still is.
_PLAIN_SUBSCRIPT = r"(?!(?:@|\*|\d+)\]\})"
_ARITH = re.compile(r"\[\[|\(\(|\$\[|\$\{[^}]*\[" + _PLAIN_SUBSCRIPT
                    + r"|\$\{[A-Za-z_]\w*:(?![-=?+])|[A-Za-z_]\w*\[" + _PLAIN_SUBSCRIPT)
# A whole segment that is one array assignment `NAME=(...)` (the splitter only lets one through, see `_split_all`).
_ARRAY_ASSIGN = re.compile(r"^\s*([A-Za-z_]\w*)=\(.*\)\s*$", re.S)
# A heredoc body may be run when the command holds a shell, eval, source, `.`, xargs, exec, a command substitution
# (`$(`, not an arithmetic `$((1+1))` of digits and operators only: with a name or a `$` inside, the expression
# evaluates a variable's value, which can itself hold `a[$(cmd)]`, #nnnn B2) or a `$` command word; otherwise
# (`cat > f <<'EOF'`) it is data unless the file it writes is then run (#nnnn).
_ARITH_CONST = r"[\d\s+\-*/%<>=!&|^~?:,()]*"  # an arithmetic body with no name and no `$` in it
_RUNNER = re.compile(r"(?<![\w./-])(?:bash|sh|zsh|dash|ksh|eval|source|xargs|exec)(?![\w.-])"
                     r"|(?:^|[;&|\n(]\s*)(?:\.\s|\$)|\$\((?!\(" + _ARITH_CONST + r"\)\))|`|<\(")
_CONST_DOLLAR_ARITH = re.compile(r"\$\(\(" + _ARITH_CONST + r"\)\)")
# What can EVALUATE a variable's value as arithmetic, and so run `a[$(cmd)]` held in it (#nnnn B2; verified in
# bash): `let X`, `declare -i`/`typeset -i`/`local -i`, `$(( X ))` / `(( X ))`, `[[ X -eq 0 ]]`, `$[X]`, a subscript or
# `${x:n}` (the _ARITH shapes), and `read "$X"` (a name with a subscript is evaluated). `let N=1+1` and `$((1+1))`
# hold no name, so they stay data. `unset`, `export`, `declare`, `local`, `mapfile`, `readarray`, `getopts`, `printf -v`
# and `wait -p` are listed with `read` for a `$` argument, since newer bash versions evaluate a subscripted name there too.
_ARITH_DECLARE_I = re.compile(r"(?<![\w./-])(?:declare|typeset|local)\s+(?:-\S+\s+)*?-[A-Za-z]*i")
_NAME_BUILTIN_DOLLAR = re.compile(
    r"(?<![\w./-])(?:read|declare|typeset|local|unset|export|mapfile|readarray|getopts|printf\s+-v|wait\s+-\w*p)"
    r"(?![\w.-])[^;&|\n]*\$")
_LET_WORD = re.compile(r"(?<![\w./-])let(?![\w.-])([^;&|\n]*)")
_LET_CONST_ARG = re.compile(r"^(?:[A-Za-z_]\w*\s*(?:[-+*/%&|^]|<<|>>)?=)?" + _ARITH_CONST + r"$")
# `of=` names a write target only as a word of its own (`dd if=a of=out`): `--of=g`, `x.of=g` and `x-of=g` are not
# one (#nnnn R1).
_WRITE_TARGET = re.compile(r"(?:>>?|>\||\btee(?:\s+-\w+)*|(?<![\w.-])of=)\s*(['\"]?)([^\s;&|<>'\"]+)\1")
_KEYWORDS = frozenset({"if", "then", "else", "elif", "fi", "for", "while", "until", "select", "do", "done", "case",
                       "esac", "function", "time", "!", "coproc", "{", "}"})
# Assigning any of these (scalar `NAME=v`, `NAME+=v` or array `NAME=(..)`) can change which `rm` runs or how it reads its
# operands, so a recursive rm in the same command asks. The upper-case names are the bash/env ones plus zsh's tied
# upper-case twins; the lower-case names are zsh's tied and special parameters (zsh/parameter: `functions`, `commands`,
# `aliases` ... bind a command name to other code; `path`/`fpath`/`cdpath`/`module_path` are the tied search paths),
# matched case-sensitively and only as a word of their own (`--path=x` and `/tmp/x/path=1` are not an assignment).
_TAINT_UPPER = (r"IFS|TMPDIR|PATH|HOME|SHELLOPTS|BASHOPTS|BASH_ENV|ENV|CDPATH|FPATH|MANPATH|MODULE_PATH|MAILPATH|FIGNORE"
                r"|NULLCMD|READNULLCMD|TMPPREFIX|ZDOTDIR|BASH_ALIASES|BASH_CMDS|BASH_FUNC_\w+|LD_\w+|DYLD_\w+")
_TAINT_LOWER = (r"path|cdpath|fpath|manpath|module_path|mailpath|fignore|functions|functions_source|commands|aliases"
                r"|galiases|saliases|nameddirs|options|builtins|dis_\w+|parameters|reswords|userdirs|usergroups|patchars"
                r"|widgets|keymaps|modules|mapfile|\w+_functions")
# zsh `hash NAME=/path` binds a command name to another program, so it is a taint too.
_TAINT_NAMES = r"(?:" + _TAINT_UPPER + r"|" + _TAINT_LOWER + r")"
_TAINT = re.compile(
    r"(?<![\w-])(?:" + _TAINT_UPPER + r")\+?=|(?<![\w./-])(?:" + _TAINT_LOWER + r")\+?="
    r"|(?<![\w./-])hash\s+(?:-\S+\s+)*[^\s=;&|]+="
    # an expansion that assigns: `${path::=x}`, `${(A)path:=x}`, `${commands=x}`, with any flag group
    r"|\$\{(?:\([^)]*\))*[~^=#+]*['\"]?" + _TAINT_NAMES + r"['\"]?(?:\[[^\]]*\])?(?:::?=|=)"
    # the same through a variable that holds the name: `n=path; : ${(P)n::=x}` (the (P) flag makes n an indirection)
    r"|\$\{\([^)]*P[^)]*\)\S*?(?:::?=|=)"
    # builtins that write the array or parameter they are NAMED: `zparseopts -A path ..`, `vared path`
    r"|(?<![\w./-])(?:zparseopts|vared)\b[^;&|\n]*?(?<![\w$./-])['\"]?" + _TAINT_NAMES + r"['\"]?(?![\w])"
)
# The zsh special-parameter names as standalone words. A builtin the text screens above do not know (`zstyle -a :x y path`,
# `getln path`, `strftime -s path ..`, `zformat -f path ..`, `zstat -A path ..`) or a command word hidden by quoting or a
# backslash (`s\et -A functions ..`, `'print' -v path ..`) writes such a name; with a recursive rm present, any word that is
# exactly one of them (after quote and backslash removal) asks. Over-matching only costs the analysis.
_TAINT_WORD = re.compile(_TAINT_LOWER)
_WORD_SPLIT = re.compile(r"[\s;&|()<>]+")


def _names_special_parameter(text: str) -> bool:
    """True iff some whitespace-delimited word of `text`, with quotes and backslashes removed, is exactly the name of a
    zsh special parameter in `_TAINT_LOWER` (`path`, `functions`, `commands` ...). A read such as `${path[1]}` or `$path`
    is a different word and is not matched."""
    return any(_TAINT_WORD.fullmatch(w) for w in _WORD_SPLIT.split(_flat_case(text)) if w)


# A name an array assignment may carry without making the block unreadable: an ordinary user variable (upper-case),
# never a tainted or special one. Anything else (`functions=(rm ..)`, `path=(..)`, `files=(..)`) keeps the unreadable path.
_ORDINARY_NAME = re.compile(r"[A-Z_][A-Z0-9_]*")
_EMBEDDED_RM = re.compile(r"(?<![\w.-])rm\s+(?:-\S*[rR]|--rec)", re.I)
_QUOTING_SAFE = frozenset({"echo", "printf", "cat", "grep", "egrep", "rg", "tee", "head", "tail", "wc",
                           "less"})
_GIT_QUIET = frozenset({"commit", "log", "show", "diff", "status", "tag", "notes"})
# A command is worth the full (structural) analysis only if some `rm` word is followed, later on the same line, by a
# recursive-looking token (-..r/-..R, --rec.., or anything holding `$`), is preceded by xargs / parallel / -exec, or the
# command word of a segment is itself a `$` expansion. Everything else (`grep -rn rm docs | head`, `docker rm -f x`,
# `rm -f file | cat`, `echo rm`) cannot run a recursive rm and is not asked about. Over-matching only costs the analysis.
_RMW = r"(?<![\w.-])(?:[\w./-]*/)?rm(?![\w.-])"
_MAYBE_RECURSIVE = re.compile(_RMW + r"[^\n]*?(?:\s-\S*r|\$)")  # to end of line: a quoted ; or & or a 2>&1 must not hide a later -r
_RUN_BY_OTHER = re.compile(r"(?<![\w.-])(?:xargs|parallel|-exec|-execdir|-ok|-okdir)(?![\w-])[^;&|\n]*?" + _RMW)  # a second pass over _flat(_mask_quoted_separators(..)) catches a quoted ; & | (xargs -d "&" rm)
_DOLLAR_COMMAND_WORD = re.compile(r"(?:^|[;&|\n(]\s*)\$")
_BAD_CHARS = re.compile(r"[*?\[\]{}~]")
_REDIR = re.compile(r"^\d*(?:>>?|<|>&|&>>?|<&)\S*$")
_FIND_DELETE = re.compile(r"(?<![\w.-])find\b[^\n;&|]*\s-delete\b", re.I)
FAST_PATH = re.compile(r"rm|-delete", re.I)


def _mask_quoted_separators(text: str) -> str:
    """Replace ; & | inside quotes with a space, so a quoted delimiter (xargs -d "&") is not read as a command
    boundary. Used ONLY as an extra trigger for the analysis (never in place of the plain text): a backslash-escaped
    character outside single quotes is skipped, and an unbalanced quote returns the input unchanged."""
    out, q, i = [], None, 0
    while i < len(text):
        c = text[i]
        if c == "\\" and q != "'" and i + 1 < len(text):
            out.append(text[i:i + 2])
            i += 2
            continue
        if q:
            if c == q:
                q = None
            elif c in ";&|":
                c = " "
        elif c in ("'", '"'):
            q = c
        out.append(c)
        i += 1
    return text if q else "".join(out)


def _flat(text: str) -> str:
    return text.replace("\\\n", "").replace("\\", "").replace("'", "").replace('"', "").lower()


def _flat_case(text: str) -> str:
    """`_flat` without the lower-casing: quotes and backslashes removed, case kept (the taint names are case-sensitive)."""
    return text.replace("\\\n", "").replace("\\", "").replace("'", "").replace('"', "")


def could_run_rm(command: str) -> bool:
    """Cheap prefilter used by the dispatcher: does an `rm` word survive quote/backslash stripping (or a find -delete,
    also checked with quoted ; & | masked)?"""
    flat = _flat(command)
    return bool(_RM_WORD.search(flat) or _FIND_DELETE.search(flat)
                or _FIND_DELETE.search(_flat(_mask_quoted_separators(command))))


def _tmpdir() -> str | None:
    td = os.environ.get("TMPDIR", "")
    if td.startswith("/"):
        td = os.path.normpath(td)
        real = os.path.realpath(td)
        # only a temp volume qualifies: never a home or project directory somebody exported as TMPDIR
        if real.startswith(("/private/var/folders/", "/private/tmp/", "/tmp/")) and real.count("/") >= 3:
            return td
    return None


def _span_end(text: str, j: int, close: str) -> int:
    """Index just past the `close` that ends a `$(` / `<(` / `>(` (close `)`) or backtick (close `` ` ``) span whose
    body starts at j, honouring quotes and nested `$(`; -1 when it is unterminated."""
    level, q, n = 1, None, len(text)
    while j < n:
        c = text[j]
        if q == "'":
            if c == "'":
                q = None
            j += 1
            continue
        if c == "\\":
            j += 2
            continue
        if close == ")" and text.startswith("$(", j):
            j = _span_end(text, j + 2, ")")
            if j < 0:
                return -1
            continue
        if q == '"':
            if c == '"':
                q = None
        elif c in "'\"" and close == ")":
            q = c
        elif close == ")" and c == "(":
            level += 1
        elif c == close:
            level -= 1
            if level == 0:
                return j + 1
        j += 1
    return -1


def _split_all(text: str) -> list[tuple[str, str, str, bool]] | None:
    """[(separator-before, segment, separator-after, grouped)] split on `;`, `&&`, `||`, `|`, `|&`, `&` and newline.
    `grouped` is True inside a subshell, a brace group or a compound command (if/while/until/for/select ... fi/done)
    and for a segment led by a keyword. `$(...)`, backticks, `<(...)`, `>(...)` and `${...}` stay inside their segment.
    None when the shape cannot be read: an unbalanced quote, substitution or group, `;;`, `case`, `((`, or a `(` that
    does not open a subshell (a function definition, an array literal that is not a plain `NAME=(words)`) -- the
    caller then asks (#nnnn). A plain array assignment `NAME=(a b "$x")` stays inside its segment."""
    raw: list[tuple[str, str, int]] = []
    buf: list[str] = []
    sep, depth = "", 0
    q: str | None = None
    i, n = 0, len(text)

    def flush(new_sep: str) -> None:
        nonlocal buf, sep
        raw.append((sep, "".join(buf), depth))
        buf, sep = [], new_sep

    while i < n:
        c = text[i]
        at_start = not "".join(buf).strip()
        if q == "'" or (q == '"' and not (text.startswith("$(", i) or c == "`")):
            buf.append(c)
            if c == "\\" and q == '"' and i + 1 < n:
                buf.append(text[i + 1])
                i += 2
                continue
            if c == q:
                q = None
            i += 1
            continue
        if c == "\\" and i + 1 < n:
            buf.append(text[i:i + 2])
            i += 2
            continue
        if c in ("'", '"'):
            q = c
            buf.append(c)
        elif c == "#" and (not buf or buf[-1][-1:] in " \t"):
            j = text.find("\n", i)
            i = n if j < 0 else j
            continue
        elif text.startswith(("$(", "<(", ">("), i) or c == "`":
            j = _span_end(text, i + (1 if c == "`" else 2), "`" if c == "`" else ")")
            if j < 0:
                return None
            buf.append(text[i:j])
            i = j
            continue
        elif text.startswith("${", i):
            j = text.find("}", i)
            if j < 0:
                return None
            buf.append(text[i:j + 1])
            i = j + 1
            continue
        elif c in ";\n":
            if text.startswith(";;", i) or text.startswith(";&", i):
                return None
            flush(c)
        elif c == "&" and text.startswith("&&", i):
            flush("&&")
            i += 2
            continue
        elif c == "&" and ((buf and buf[-1][-1:] in "<>") or text.startswith(">", i + 1)):
            buf.append(c)  # a redirection: 2>&1, &>file, >&2
        elif c == "&":
            flush("&")
        elif c == "|" and buf and buf[-1][-1:] == ">":
            buf.append(c)  # >| clobber redirection
        elif c == "|":
            two = text.startswith("||", i)
            flush("||" if two else "|")
            i += 2 if two or text.startswith("|&", i) else 1
            continue
        elif c == "(":
            lead = re.fullmatch(r"\s*([A-Za-z_]\w*)=", "".join(buf))
            if lead and _ORDINARY_NAME.fullmatch(lead.group(1)) and not _TAINT.match(lead.group(1) + "="):
                # An array assignment `NAME=(a b "$x")` is one plain word, not a subshell or a function. Anything
                # that could evaluate an expression or run past the `)` stays unreadable: a subscripted key
                # (`NAME=([$i]=v)` evaluates $i as arithmetic), an unterminated list, or a word after the `)`.
                j = _span_end(text, i + 1, ")")
                if j < 0 or "[" in re.sub(r"'[^']*'|\"(?:\\.|[^\"\\])*\"", "", text[i:j]):
                    return None
                if not re.match(r"[ \t]*(?:$|[;\n&|)}#])", text[j:]):
                    return None
                buf.append(text[i:j])
                i = j
                continue
            if not at_start or text.startswith("((", i):
                return None
            depth += 1
        elif c == ")":
            if depth == 0:
                return None
            flush("")
            depth -= 1
        elif c in "{}" and at_start and (i + 1 == n or text[i + 1] in " \t\n;&|"):
            if c == "{":
                depth += 1
            elif depth == 0:
                return None
            else:
                flush("")
                depth -= 1
        else:
            buf.append(c)
        i += 1
    if q or depth:
        return None
    flush("")
    out: list[tuple[str, str, str, bool]] = []
    kw = 0
    for k, (sp, g, d) in enumerate(raw):
        if not g.strip():
            continue
        first = g.split(None, 1)[0]
        if first in ("case", "esac"):
            return None
        opens = first in ("if", "while", "until", "for", "select")
        if first in ("fi", "done"):
            kw = max(0, kw - 1)
        after = raw[k + 1][0] if k + 1 < len(raw) else ""  # the separator that ended this segment
        out.append((sp, g, after, bool(d or kw or opens or first in _KEYWORDS)))
        if opens:
            kw += 1
    return out


def _mask_spans(seg: str) -> str:
    """`seg` with each `$(...)`, backtick, `<(...)` and `>(...)` span (outside single quotes) replaced by `$_`, so
    shlex sees one word: `L=$(cat $W/x)` is an assignment, `$(cmd) x` a `$` command word (#nnnn)."""
    out: list[str] = []
    i, n, q = 0, len(seg), None
    while i < n:
        c = seg[i]
        if q != "'" and (seg.startswith(("$(", "<(", ">("), i) or c == "`"):
            j = _span_end(seg, i + (1 if c == "`" else 2), "`" if c == "`" else ")")
            if j < 0:
                return seg
            out.append("$_")
            i = j
            continue
        if c == "\\" and q != "'" and i + 1 < n:
            out.append(seg[i:i + 2])
            i += 2
            continue
        if c in "'\"" and q in (None, c):
            q = None if q else c
        out.append(c)
        i += 1
    return "".join(out)


def _bare_mentions(text: str, name: str) -> int:
    """Times `name` appears as a word that is not a `$name` / `${name...}` read: an assignment, `for name in`,
    `{name}>`, `select name`, a mention inside a quoted string and the like. Conservative: any of them can (re)assign
    the variable, so a trusted assignment needs this to be exactly 1 (#nnnn)."""
    count = 0
    for m in re.finditer(r"(?<!\w)" + re.escape(name) + r"(?!\w)", text):
        before = text[:m.start()]
        if before.endswith(("$", "${", "${!")):
            continue
        if before and before[-1] in "-./":
            continue  # a flag (`ls -S`) or a path component (`$X/S`) names no variable
        count += 1
    return count


def _under(path: str, base: str, extra: int = 0) -> list[str] | None:
    """Components of `path` below `base` when there are at least 1 + extra of them, else None."""
    if not path.startswith(base + "/"):
        return None
    comps = [c for c in path[len(base) + 1:].split("/") if c]
    return comps if len(comps) >= 1 + extra else None


def _in_root(path: str, session_id: str) -> bool:
    temp_bases = list(dict.fromkeys(list(_TEMP_BASES) + [os.path.realpath(b) for b in _TEMP_BASES]))
    # claude-* rule first, on the final path, whichever base later matches (TMPDIR included)
    for b in temp_bases:
        comps = _under(path, b)
        if comps is not None and comps[0].lower().startswith("claude-"):  # the temp volume is case-insensitive
            # claude-*/<project>/<session-uuid>; no session id known -> another session's folder cannot be ruled out
            if len(comps) < 3 or not _UUID.match(comps[2]) or not session_id or comps[2].lower() != session_id.lower():
                return False
    bases = list(temp_bases)
    td = _tmpdir()
    if td:
        bases += [td, os.path.realpath(td)]
    return any(_under(path, b) is not None for b in dict.fromkeys(bases))


def _operand_ok(raw: str, env: dict[str, str], session_id: str) -> bool:
    m = _VARREF.match(raw)
    if m:
        name, suffix = m.group(1) or m.group(2), m.group(3) or ""
        if name == "TMPDIR":
            val = _tmpdir()
            if not val or not suffix.strip("/"):
                return False
        else:
            val = env.get(name)
            if val is None:
                return False
        path = val + suffix
    else:
        if "$" in raw or not raw.startswith("/"):
            return False
        path = raw
    if _BAD_CHARS.search(path) or "$" in path or "`" in path or not path.startswith("/"):
        return False
    if any(c in ("..", ".") for c in path.split("/")):
        return False
    path = re.sub(r"/{2,}", "/", path).rstrip("/") or "/"
    return _in_root(path, session_id) and _in_root(os.path.realpath(path), session_id)


def _rm_args(args: list[str], env: dict[str, str] | None = None) -> tuple[bool, list[str]]:
    rec, ops, done = False, [], False
    skip_next = False
    for a in args:
        ref = _VARREF.match(a)
        if "$" in a and not (ref and (ref.group(1) or ref.group(2)) in (env or {})):
            rec = True  # an expansion may hold -r/-rf; judge the whole rm as recursive
            # ($VAR/x with VAR a trusted literal absolute path starts with / and cannot be a flag, #nnnn)
        if skip_next:
            skip_next = False
            continue
        if not done and _REDIR.match(a):
            skip_next = a in (">", ">>", "<", ">&", "&>", "&>>", "<&")
            continue
        if done or not a.startswith("-") or a == "-":
            ops.append(a)
        elif a == "--":
            done = True
        elif a.startswith("--"):
            rec = rec or (len(a) > 2 and "recursive".startswith(a[2:]))
        elif any(ch in "rR" for ch in a[1:]):
            rec = True
    return rec, ops


# Programs that run a program NAMED in their operands (`trap ./f EXIT`, `hash -p ./f ls`, `watch ./f`), and the
# options of `find` that run one per match (`find . -exec {} \;`, where `{}` is any file found, so possibly the
# one just written).
_RUNS_OPERAND = frozenset({"trap", "hash", "watch"})
_FIND_EXEC = frozenset({"-exec", "-execdir", "-ok", "-okdir"})


def _program_argv(tokens: list[str]) -> list[str]:
    """The program a segment really runs and its arguments: leading shell keywords (`then`, `do`, `!`, ...), ENV=val
    prefixes and pass-through launchers (`nohup`, `env`, `time`, `command`, `sudo`, `timeout 5`, `nice`, `caffeinate`
    ...) stripped through the shared `_lib.unwrap_command`, repeated until nothing more comes off (#nnnn R2)."""
    toks = list(tokens)
    while True:
        before = len(toks)
        while toks and toks[0] in _KEYWORDS:
            toks = toks[1:]
        toks = _lib.unwrap_command(toks)
        if len(toks) >= before:
            return toks


def _argv_runs_target(argv: list[str], targets: set[str], depth: int = 0) -> bool:
    """Does this segment (after _program_argv) run a file named in `targets`? Its program is one, or it is
    `trap`/`hash`/`watch` with one among its operands (or inside a quoted operand), or `find -exec` whose command
    is `{}` or one, or a launcher's own `sh -c` body (an unknown launcher flag) does."""
    if not argv:
        return False
    if os.path.basename(argv[0]) in targets:
        return True
    name = os.path.basename(argv[0])
    if name in _RUNS_OPERAND:
        return any(os.path.basename(piece) in targets for a in argv[1:] for piece in a.split())
    if name == "find":
        for i, a in enumerate(argv[1:-1], 1):
            if a in _FIND_EXEC and (argv[i + 1] == "{}" or os.path.basename(argv[i + 1]) in targets):
                return True
        return False
    nested = _lib.nested_command(argv)
    if nested is not None and depth < _MAX_DEPTH:
        return _text_runs_target(nested, targets, depth + 1)
    return False


_COPIERS = frozenset({"cp", "mv", "install"})
# Options of cp / mv / install that take a value, so the value is never read as a source or the destination. `-S` is
# not here: it is a suffix value on GNU and a boolean on BSD, so a copy that uses it fails closed instead.
_COPY_VALUE_SHORT = {"cp": frozenset("t"), "mv": frozenset("t"), "install": frozenset("tmogBflN")}
_COPY_VALUE_LONG = frozenset({"target-directory", "mode", "owner", "group"})
_UNKNOWN_NAME = re.compile(r"[$`*?\[{]")


def _copy_operands(argv: list[str]) -> tuple[list[str], bool] | None:
    """(operands, target_dir_given) of a cp/mv/install argv, or None when it cannot be read (an option that may or may
    not take a value, `-S`)."""
    prog = os.path.basename(argv[0])
    value_short = _COPY_VALUE_SHORT[prog]
    operands: list[str] = []
    tdir = False
    i, n = 1, len(argv)
    while i < n:
        a = argv[i]
        if a == "--":
            operands.extend(argv[i + 1:])
            break
        if a.startswith("--") and len(a) > 2:
            name = a[2:].split("=", 1)[0]
            if name == "suffix" or (len(name) >= 2 and "suffix".startswith(name) and name.startswith("su")):
                return None
            full = next((v for v in _COPY_VALUE_LONG if len(name) >= 3 and v.startswith(name)), None)
            if full == "target-directory":
                tdir = True
            if full and "=" not in a:
                i += 1  # the value is the next word
        elif a.startswith("-") and len(a) > 1:
            for j, ch in enumerate(a[1:], 1):
                if ch == "S":
                    return None
                if ch in value_short:
                    if ch == "t":
                        tdir = True
                    if j == len(a) - 1:
                        i += 1  # the value is the next word; otherwise it is the rest of this one
                    break
        else:
            operands.append(a)
        i += 1
    return operands, tdir


def _name_is_tracked(operand: str, targets: set[str]) -> bool:
    """Could this source operand be a name in `targets`? An expansion could be anything, a glob matches by pattern."""
    base = os.path.basename(operand.rstrip("/")) or operand
    if "$" in operand or "`" in operand:
        return True
    if re.search(r"[*?\[]", base):
        return any(fnmatch.fnmatchcase(t, base) for t in targets)
    return base in targets


def _copy_alias(argv: list[str], targets: set[str]) -> set[str] | None:
    """The names a cp/mv/install adds to `targets` (#nnnn part b): the DESTINATION's basename when any source is a
    tracked name. With `-t DIR` / `--target-directory=DIR` the sources keep their names and nothing is added. None when
    the copy has a tracked source but its destination cannot be read (no operand, an expansion or glob, `-S`): the
    caller treats that as may-run (fail closed). An unrelated copy adds nothing."""
    if not argv or os.path.basename(argv[0]) not in _COPIERS:
        return set()
    parsed = _copy_operands(argv)
    if parsed is None:
        # an unreadable option: any operand that could be a tracked name makes the copy unreadable
        return None if any(_name_is_tracked(a, targets) for a in argv[1:] if not a.startswith("-")) else set()
    operands, tdir = parsed
    if tdir:
        return set()
    if len(operands) < 2:  # no destination to read
        return None if any(_name_is_tracked(a, targets) for a in operands) else set()
    sources, d = operands[:-1], operands[-1]
    if not any(_name_is_tracked(a, targets) for a in sources):
        return set()
    if _UNKNOWN_NAME.search(d):
        return None
    base = os.path.basename(d)
    if d.endswith("/") or base in ("", ".", ".."):
        return set()  # a directory: the sources keep their names
    return {base}


def _text_runs_target(text: str, targets: set[str], depth: int = 0) -> bool:
    """True when some segment of `text` runs a file in `targets`, or its structure cannot be read (fail closed).
    A cp, mv or install of a tracked file adds the destination's name to `targets` (#nnnn part b), repeated until
    nothing more is added (at most one pass per segment), so `cp f g; cp g h; ./h` is seen."""
    segs = _split_all(wgb._prepare_for_segments(text) if "\\" in text else text)
    if segs is None:
        return True
    argvs: list[list[str]] = []
    for _sep, seg, _after, _grouped in segs:
        try:
            tokens = shlex.split(seg)
        except ValueError:
            return True
        argvs.append(_program_argv(tokens))
    targets = set(targets)
    for _ in range(len(argvs) + 1):
        added: set[str] = set()
        for argv in argvs:
            names = _copy_alias(argv, targets)
            if names is None:
                return True
            added |= names - targets
        if not added:
            break
        targets |= added
    return any(_argv_runs_target(argv, targets, depth) for argv in argvs)


def _arith_may_eval(text: str) -> bool:
    """True when `text` holds a construct that evaluates a variable's value as arithmetic (see _ARITH_DECLARE_I and
    the comment above it), so a value built from pieces (`X='a[$'; Y='(./f)]'; Z=$X$Y`) can run a command. An
    arithmetic made only of digits and operators (`$((1+1))`, `let N=1+1`) holds no variable and is not one."""
    text = _CONST_DOLLAR_ARITH.sub(" ", text)
    if _ARITH.search(text) or _ARITH_DECLARE_I.search(text) or _NAME_BUILTIN_DOLLAR.search(text):
        return True
    for m in _LET_WORD.finditer(text):
        try:
            args = shlex.split(m.group(1))
        except ValueError:
            return True
        if not args or any(not _LET_CONST_ARG.match(a) for a in args):
            return True
    return False


def _body_may_run(stripped: str) -> bool:
    """Could a heredoc body in this command be run as a script? Yes when a shell, eval, source, xargs, exec, a
    substitution or a `$` command word appears anywhere (_RUNNER), when a word that can rebuild or rename a command
    appears (_MAYRUN_WORDS: backslash-newline, alias, shopt, function, `name()`, ln, `.`), when the structure cannot be read, or
    when a file the command writes is later used as a command word (`cat > f <<'EOF' ... EOF; ./f`), also behind a
    launcher or keyword (`nohup ./f`, `then ./f`) or an operand runner (`trap ./f EXIT`, `find -exec {} \\;`). A body
    only written or printed is data, and so is one next to a harmless assignment builtin (`export X=1; cat > f`).
    A cp, mv or install of a written file makes its destination a written name too (`cp f g; ./g`)."""
    if _RUNNER.search(_mask_quoted_separators(stripped)) or _RUNNER.search(stripped) or _MAYRUN_WORDS.search(stripped):
        return True  # _MAYRUN_WORDS: `ln -s f g; ./g` runs a written body under another name
    if _arith_may_eval(stripped):
        return True  # `Z='a[$(./f)]'; let Z` runs ./f through the arithmetic evaluation of Z's value
    targets = {os.path.basename(m.group(2)) for m in _WRITE_TARGET.finditer(stripped)}
    return _text_runs_target(stripped, targets)


def find_unsafe_rm(command: str, cwd: str | None = None, _depth: int = 0, session_id: str = "") -> str | None:
    """Reason string if `command` might run a recursive rm that is not provably confined to a temp root, else None.
    `cwd` is accepted for signature symmetry and deliberately ignored: relative operands always ask."""
    if not command or not could_run_rm(command):
        return None
    if any(_FIND_DELETE.search(f) for f in (_flat(wgb._strip_heredocs(command)[0]),
                                            _flat(_mask_quoted_separators(wgb._strip_heredocs(command)[0])))):
        return "find -delete removes files recursively; not provable"
    flat = _flat(command)
    if not (
        _MAYBE_RECURSIVE.search(flat)
        or _RUN_BY_OTHER.search(flat)
        or _RUN_BY_OTHER.search(_flat(_mask_quoted_separators(command)))
        or (_DOLLAR_COMMAND_WORD.search(flat) and _RM_WORD.search(flat))
    ):
        return None  # an rm word that is provably not a recursive rm: no flag, no expansion, no xargs / -exec
    if _depth > _MAX_DEPTH:
        return f"command nested more than {_MAX_DEPTH} levels deep; not inspected"
    stripped, bodies = wgb._strip_heredocs(command)
    if not could_run_rm(stripped) and not any(
        not literal and could_run_rm(b) for _d, b, literal in bodies
    ):
        # `rm` only inside heredoc text; a shell-fed body is still checked below
        if not any(_d for _d, _b, _l in bodies):
            return None
    for _delim, body, literal in bodies:
        if not literal and re.search(r"\$\(|`", body) and could_run_rm(body):
            return "an unquoted heredoc body runs a command substitution that may call rm"
    for _delim, body, _lit in bodies:
        if could_run_rm(body) and _body_may_run(stripped):
            hit = find_unsafe_rm(body, None, _depth + 1, session_id)
            if hit:
                return hit
    if could_run_rm(stripped):
        # unquoted heredoc bodies expand in this shell, so they count for the whole-command scans
        scan = "\n".join([stripped] + [b for _d, b, lit in bodies if not lit])
        # checked once a recursive rm is found: a script that only runs `rm -f` may use read or export freely
        blocker = (
            "rm in a command using eval, source, read, declare, unset, export, ln, $(( or similar; not provable"
            if _FORBIDDEN.search(scan) else
            "rm in a command with an arithmetic context ([[, ((, $[, a subscript or ${x:n}); not provable"
            if _ARITH.search(scan) else None
        )
        segs = _split_all(wgb._prepare_for_segments(stripped) if "\\" in stripped else stripped)
        if segs is None:
            return "rm in a command whose structure cannot be read (case, ;;, an array or function, unbalanced); not provable"
        env: dict[str, str] = {}
        heredocs: dict[str, list[str]] = {}
        for delim, body, _lit in bodies:
            heredocs.setdefault(delim, []).append(body)
        for sep, seg, after, grouped in segs:
            if could_run_rm(seg) and _SUBST.search(seg):
                return "rm in a segment with a command or process substitution; not provable"
            if could_run_rm(seg) and grouped:
                return "rm inside a subshell, brace group or compound command; not provable"
            array = _ARRAY_ASSIGN.match(seg)
            if array:
                env.pop(array.group(1), None)  # an array holds no trusted literal path: `rm -rf $A` asks
                continue
            try:
                tokens = shlex.split(_mask_spans(seg))
            except ValueError:
                return "rm in a segment that cannot be tokenised"
            if not tokens:
                continue
            if all(_ASSIGN.match(t) for t in tokens):
                for t in tokens:
                    name, val = _ASSIGN.match(t).groups()  # type: ignore[union-attr]
                    if (
                        grouped
                        or sep not in ("", ";", "\n")
                        or after in ("|", "&")
                        or _bare_mentions(scan, name) != 1
                        or not val.startswith("/")
                        or re.search(r"[\s$`*?\[\]{}~]", val)
                    ):
                        env.pop(name, None)
                    else:
                        env[name] = val
                continue
            if _ASSIGN.match(tokens[0]) and "$" in seg and "'" in seg and could_run_rm(seg):
                return "rm with a prefix assignment; not provable"
            low = [wgb._basename(t).lower() for t in tokens]
            first = next((t for t in tokens if not _ASSIGN.match(t)), "")
            if first.startswith("$"):
                return "the command word is a variable expansion that may be rm; not provable"
            quiet = low[0] in _QUOTING_SAFE or (low[0] == "git" and len(low) > 1 and low[1] in _GIT_QUIET)
            if not any(p in wgb._SHELLS for p in low) and not quiet:
                for t in tokens[1:]:
                    if " " in t.strip() and _EMBEDDED_RM.search(_flat(t)):
                        return "a recursive rm inside a string argument (trap, ssh, watch, su -c ...); not provable"
            for i, prog in enumerate(low):
                if prog in wgb._SHELLS:
                    script = wgb._shell_script(tokens[i + 1:])
                    if script is not None:
                        hit = find_unsafe_rm(script, None, _depth + 1, session_id)
                        if hit:
                            return hit
                    else:
                        for body in wgb._take_heredocs(tokens[i:], heredocs):
                            hit = find_unsafe_rm(body, None, _depth + 1, session_id)
                            if hit:
                                return hit
                if prog != "rm":
                    continue
                if low[0] == "git" and i > 0:
                    continue  # `git rm` removes tracked files only (recoverable from git); not a filesystem rm -r
                if any(_ASSIGN.match(t) for t in tokens[:i]) and all(
                    _ASSIGN.match(t) or wgb._basename(t) == "rm" for t in tokens[:i]
                ):
                    return "rm with a prefix assignment; not provable"
                if any(p in ("xargs", "parallel") for p in low[:i]):
                    return "rm run by xargs or parallel with arguments from its input; not provable"
                rec, ops = _rm_args(tokens[i + 1:], env)
                if not rec:
                    continue
                if blocker:
                    return blocker
                if _TAINT.search(stripped):
                    return ("recursive rm in a command that assigns IFS, PATH, HOME, TMPDIR, a shell-option variable "
                            "or a zsh command-binding name (path, functions, commands, aliases, hash ...)")
                if _names_special_parameter(scan) or _TAINT.search(_flat_case(scan)):
                    return ("recursive rm in a command that names a zsh special parameter (path, functions, commands, "
                            "aliases ...) as a word, which a builtin or a quoted or escaped command word can rebind; "
                            "not provable")
                if "'" in seg and "$" in seg:
                    return "recursive rm with a single-quoted $; not provable"
                if not ops:
                    return "recursive rm with no literal operand (xargs / piped input); not provable"
                for op in ops:
                    if not _operand_ok(op, env, session_id):
                        return (f"recursive rm of {op!r}, not provably inside a temp root "
                                "(/tmp/<x>, /private/tmp/<x>, own claude session dir, $TMPDIR/<x>)")
        return None
    return None


def message_for(reason: str) -> str:
    return (f"{HOOK_NAME}: {reason}. A recursive rm is silent only when every target is a literal absolute path "
            "provably inside /tmp/<x>, /private/tmp/<x>, this session's claude scratch dir or $TMPDIR/<x>. "
            "Approve only if this exact delete was requested.")
