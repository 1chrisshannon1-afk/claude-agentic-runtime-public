#!/usr/bin/env python3
"""block_process_env_listing — gate 1d of the PreToolUse:Bash dispatcher (OtherApp #nnnn, #nnnn).

Two rules live in this one gate (one segment walk, one set of wrappers, one mode): a process LISTING that prints
another process's environment (#nnnn, below) and a process KILL that is not scoped to a process you started (#nnnn,
section "Process kills").

A process listing that prints another process's environment copies whatever secret that process
holds into the tool output, and from there into the session transcript.
`scripts/with-gsm-secret.sh` (and every with-secret wrapper like it) hands a secret to its child
in an environment variable, so a listing of that child is a secret read. 2026-10-22: `pgrep -fl
<spec>` on macOS printed a Playwright child's environment strings after its argv and put
E2E_STAGING_PASSWORD into a transcript.

DENIES, at command position (also after ENV= prefixes and pass-through wrappers such as `sudo`,
`env`, `nice`, and inside `bash -c` / `eval` / `xargs` bodies, via `_lib`'s own segment walk):
  * `pgrep` with BOTH a name-listing flag (`-l`, `--list-name`) and the full-argument match
    (`-f`, `--full`): `pgrep -fl`, `pgrep -l -f`, `pgrep -lf`;
  * `pgrep -a` / `--list-full` (procps prints the full command line; on macOS `-a` means "include
    ancestors", a harmless false positive kept so one rule covers both platforms);
  * `ps` showing the environment: a dashless BSD-style option word containing `e` or `E` (`ps e`,
    `ps eww`, `ps auxE`, `ps wwE 1`; macOS reads that word as flags and `E` is its environment flag,
    and a dashless `e` is the environment in procps and in macOS legacy mode), or the `-E` flag
    (`ps -E`, `ps -axE`, `ps -M -E`);
  * reading `/proc/<pid>/environ` (or `/proc/<pid>/task/<tid>/environ`) with any command (Linux).
Command names are compared case-insensitively (a case-insensitive volume runs `PS` as `ps`), and
`pgrep` / `ps` behind a wrapper such as `caffeinate`, `script -q /dev/null`, `setsid` or `taskset -c 0` is still judged:
every wrapper is read by the shared `_lib.unwrap_command` (this gate keeps no wrapper list of its own; #nnnn).

ALLOWS the forms that print no environment: `pgrep -f <pattern>` (PIDs only), `pgrep -l <name>`
(name only), `ps -e` / `ps -A` (all processes), `ps aux`, `ps -o pid=`. A full command line
(`ps aux`, `ps -o command`) is out of scope: secrets are passed in the environment, never argv
(the runbook rule this gate backs). The deny message names the safe forms and the better check
(the run's log or result file).

Not handled (listing): `cd /proc/1 && cat environ` (Linux) and `COMMAND_MODE=legacy` tricks beyond the dashless
`e` already denied.

Process kills (OtherApp #nnnn). The fleet rule is: kill only PIDs you started, never by pattern or by name. 2026-10-25 a
lane sub-agent ran `pkill -f "no:cacheprovider"` and killed every pytest on the machine; other agents had pattern-killed
their own scratch scripts (`pkill -f 'ws1b3i_*.sh'`, `pkill -f mut_driver.py`). The rule is about patterns, not about the
pytest flags. The gate denies the shapes this docstring lists and reads no others. "Not handled (kills)" lists the shapes
known to get through (each is a strict xfail row in the tests); a shape listed in neither place is not read either, and
the fleet rule binds all of them. DENIES, at command position (same wrappers, same `bash -c` / `eval` / `xargs` / `watch`
bodies as above):
  * `pattern-kill`: a `pkill`, `killall` or `killall5` with flags (`pkill -P <ppid>` too) in these forms: by a path
    (`/usr/bin/pkill`), a backslash or quote spelling (`\\pkill`, `p"kill"`), in upper or lower case, behind a wrapper the
    shared walk reads (`sudo`, `env`, `nohup`, `timeout`, ...) or a launcher this gate reads (`doas`, `busybox`,
    `parallel`, `chronic`, ... see `_ANY_ARG_LAUNCHERS`), inside `bash -c`, `eval` and `xargs`, as the command a `find`
    runs (`find . -exec pkill -f x \\;`, also `-execdir`, `-ok`, `-okdir`, and `+`; `fd -x`), as the script a shell reads from
    a here-string, a heredoc or an `echo`/`printf`/`cat` upstream of it (`bash <<< 'pkill x'`, `sh <<EOF ... EOF`,
    `echo 'pkill x' | sh`; the script is judged as a nested command (an untokenizable one only by the raw-text fallback, below); a shell with
    option clusters reads stdin all the same: `bash -euo pipefail <<< 'pkill x'`, `bash -xo pipefail <<EOF`, `zsh -eo
    pipefail`, `sh -eu -o pipefail /dev/stdin`, `bash -so pipefail`, `bash -`; a redirection beside the options is not an
    argument of the shell, so `bash -euo 2>/dev/null pipefail <<< 'pkill x'`, `bash -o 2>&1 pipefail <<< 'pkill x'`, a
    dangling `bash -euo <<< 'pkill x'` or `bash -O <<< 'pkill x'` and `echo 'pkill x' | bash -euo 2>/dev/null pipefail` read
    stdin too; `>|` is a redirection, not a pipe), and as a program
    word the shell builds: a substitution that is the program (`$(which pkill) -f x`, quoted or not), a word built from
    a variable expansion (`${x}pkill`, `pk${x}ill`, `p$(:)kill`, `pk$x''ill`, `pk$x\\ill`, `${K:-pk}ill`, `${HOME:+pk}ill`, `${HOME/*/pk}ill`: the
    parts the shell fills in are removed, a `${NAME:-default}` keeps its default, a `${NAME:+alt}` its alternate (read as
    if NAME were set) and a `${NAME/pat/rep}` its replacement, a quote or backslash ends a variable name, and what is
    left is read), an ANSI-C or locale quote or a backslash-newline inside the word (`pk$'i'll`, `pk$"i"ll`), a
    variable the command itself set to the name (`K=pkill; $K -f x`) and a variable filled from a lookup
    (`P=$(which pkill); $P -f x`), including one used inside a nested body (`K=pkill; eval "$K -f x"`, `K=pkill; bash -c
    "$K -f x"`, `P=$(which pkill); eval "$P -f x"`);
  * `kill-from-search-substitution`: `kill` (also a kill word the shell builds: `k$(:)ill -9 $(pidof x)`,
    `ki${x}ll $(pgrep x)`) whose operands come from a command substitution (`$(...)` or backticks, quoted or not) that
    runs `pgrep`, `pidof`, `pkill`, `ps` or `lsof` (`kill $(pgrep -f x)`, `kill -9 $(lsof -t -i :80)`);
  * `kill-from-search-pipeline`: `kill` (also a built word: `pgrep x | xargs k$(:)ill`) fed by `xargs` (also `xargs sh -c
    'kill ...'`) where the pipeline upstream (`|` or `|&`), a `<(...)` or a here-string runs `pgrep`, `pidof`, `ps` or
    `lsof` (`pgrep -f x | xargs kill`); an `xargs kill $(pgrep x)` is the substitution reason;
  * `kill-minus-one`: `kill` with PID -1, which signals every process the user owns: `kill -9 -1`, `kill -s KILL -1`,
    `kill -- -1`, `kill -9 -01`, and a `kill -1` with no other operand (denied on purpose and without ever running it
    here: bash and zsh may read it as a usage error or as SIGHUP with no pid, and the gate does not depend on which).
    `kill -1 1234` is SIGHUP to 1234 and is allowed; so is the `-1` of `xargs kill -1` (xargs supplies the pids). The
    spellings bash accepts are read as -1: surrounding blanks (`kill -9 ' -1'`), a locale quote (`$"-1"`), a default
    (`kill ${PID:--1}`), `-1$x`, a `-` and a 1 with an expansion between them (`kill -9 -${x}1`), and an arithmetic expansion is possibly -1 and denied (`$((-1))`, `-$((1))`, `$[-1]`,
    `$((pid))`, quoted or not).
ALLOWS the scoped forms: `kill <literal pid>`, `kill $pid`, `kill "$!"`, `kill %1`, `kill -- -<pgid>` (a literal or
variable pgid other than 1, the replacement for `pkill -P`), `kill -0 <pid>`, `kill -l`, `kill $(cat <pidfile>)`,
`pgrep -f x` with no kill, `ps` listings, `find . -exec grep kill {} \\;`, `bash <<< 'echo pkill is banned'`, a shell that
runs a script file (`bash run.sh <<< 'pkill'`, `bash -euo pipefail run.sh 2>&1`, `bash -o 2>/dev/null pipefail run.sh <<< x`:
stdin is that script's data, not a script; `bash -s` and `bash -` read stdin), a quoted substitution that only mentions the name (`"$(cat pkill.txt)" run`), and quoted prose that mentions
pkill (a commit message, an issue body, an `echo` argument). The deny message names the safe forms:
`kill <pid> of a process you started` and `kill -- -<pgid> for your own process group (the replacement for pkill -P)`,
and cites #nnnn.
A segment the gate cannot tokenize is checked only by the raw-text fallback (a `pkill`/`killall` head, or `kill` followed by a `$(`/backtick substitution); it is not a general fail-closed.
The fallback's reason is `untokenizable-pattern-kill`; a `pkill` head counts within the segment's first six words.
The shared tokenizer glues an unspaced redirection operator to its word (`pkill>/dev/null -f x`, `bash<<<'pkill x'`) and the
shared segment walk reads an apostrophe in a `#` comment or an unquoted heredoc body as an open quote. So `decision` reads
the command a second and third time, deny-only: without its comments (heredoc bodies blanked for the segment walk), then
also with every redirection operator spaced out (`_plain_reading`, `_GLUED_REDIR_RE`; `<(` and `>(` are left alone).
Known over-denies (kept on purpose; each is a deny, never an allow): `kill -0 -1` (a probe, but -1), `kill -l $(pgrep x)`
(lists signal names, but the substitution is a pgrep), `echo 'unterminated pkill` (untokenizable, pkill in its first
words), a launcher run whose arguments merely name the program (`chronic echo pkill`, `parallel echo ::: pkill`), a
path argument that ends in `/pkill` glued to a substitution (`ls $(pwd)/pkill`), a kill whose pid or signal is
computed (`kill $((pid))`, `kill -$((sig)) 1234`: the gate does not evaluate arithmetic, so it reads the result as
possibly -1), `kill -9 $-1` (the shell's flags parameter followed by a 1; read as -1), `bash - run.sh <<< x` (a lone
`-` is read as stdin), `bash <<EOF run.sh` (a heredoc before the operand ends the scan), and a killer variable used in a nested body that the inner shell never sees as set
(`K=pkill; bash -c '$K -f x'`: K is not exported, the gate denies it anyway), and prose with an apostrophe beside the word pkill in a
comment or an unquoted heredoc body (`echo hi # don't pkill`, `cat <<EOF` ... `don't pkill` ... `EOF`: the first reading cannot tokenize the
line and its raw-text fallback sees pkill among the first words; quote the delimiter, `<<'EOF'`, to avoid it).

Not handled (kills; each is a strict xfail residual in tests/test_block_process_env_listing.py): an interpreter that
kills for itself (`python3 -c "import os; os.system('pkill x')"`, `subprocess` with a pkill argv, `os.kill(-1, 9)`); a
launcher that is not in `_ANY_ARG_LAUNCHERS` and does not hold the word `pkill` as a plain argument (`cpulimit -l 50
pkill x`, `ssh localhost pkill x`); a program word built by a variable the command does not set in a plain `NAME=value`
prefix (`K=pk; ${K}ill x`, `read K <<< pkill; $K x`), by `kill` itself (`K=kill; $K -9 -1`), by a glob (`/usr/bin/pk?ll`),
a brace list (`p{k,}ill`, `{pkill,-f,x}`), a command whose output is part of the word (`$(echo pk)ill`) or a default or
alternate nested ten or more levels deep (`${a:-${b:-...${j:-pk}...}}ill`: the gate reads nine, `_MAX_DEFAULT_NEST`; the shim
reads four); a script a shell reads through a process substitution (`bash <(echo 'pkill -f x')`, `source <(echo 'pkill -f x')`:
the producer is judged as an ordinary command and `echo` of a quoted string is prose); an ANSI-C escape that decodes to a letter of the
name beside an expansion in the same word (`pk$x$'\\x69'll`; the shim hands it to python, which allows it); a script a
shell reads from a file or from a pipe whose producer is not `echo`/`printf`/`cat`; a kill whose pids sit in a variable
filled earlier (`pids=$(pgrep x); kill $pids`), in a loop (`for p in $(pgrep x); do kill $p; done`, `pgrep x | while
read p; do kill $p; done`) or a pid that is -1 only after the shell computes it (`X=-1; kill -9 $X`, `kill -9 $(echo -1)`, `kill -9
"$(echo -1)"`); `kill $(<pidfile)` or `kill $(cat pidfile)` where somebody else wrote the pidfile (the pids are not
known to be yours); `kill 0` (your own process group, shell included); `fuser -k`, `kill $(fuser 80/tcp)` and `skill`. A heredoc whose delimiter this gate cannot parse is not a residual: its body is
walked as ordinary commands. The shim hands only some of these to python at all (hooks/bash_gate.sh, PROCESS-KILL arm):
it reads a built program word through four levels of nested substitution only, so a word built five deep
(`p$(a $(b $(c $(d $(e)))))kill x`) and a default or alternate nested five deep (`${a:-${b:-${c:-${d:-${e:-pk}}}}}ill x`; the
gate reads nine) are shim-only misses: this gate would deny them, but the shim fast-allows them and they never
arrive (a pinned "KNOWN MISS" row in tests/test_bash_gate_patterns.sh); it hands every ANSI-C quote that holds a
backslash escape (`p$'\\x6b'ill`, `$'\\n'`) to python to decode, so each `$'\\n'` costs one spawn. Residual in this gate, not
fixed here (GH #nnnn): a crafted input is super-linear (`kill "$(a) "` repeated 40 KB took 3.9 s, 13 nested `chronic` plus
16 KB of arguments 11 s); the fix is a size or time budget in `decision()` that fails closed.

Quoted prose is never a command word, so a commit message or issue body that mentions
`pgrep -fl` is not denied. An untokenizable segment that matches the denied shapes as raw text
fails closed (reason `untokenizable-process-listing`).

No escape hatch (git_state=False in the dispatcher); CSA_DISABLE_HOOKS=1 is the master switch and
a non-enforcing repo writes a would-block row and asks (denies in a subagent), like gates 1 and 1c
(#nnnn).
"""

from __future__ import annotations

import re
import shlex
from typing import NamedTuple

import _lib

HOOK_NAME = "block_process_env_listing"

# pgrep / ps short flags that take a value: the rest of a cluster after one of these is the value,
# never more flags (`ps -o command` must not read as flags c, o, m, ...).
_PGREP_VALUE_FLAGS = frozenset("FGgPstUud")
# Only the value flags macOS and procps agree on (`-M` takes no value on macOS, so `ps -ME` is a deny).
_PS_VALUE_FLAGS = frozenset("oOptUuGg")

# Raw-text shapes for the fail-closed check on an untokenizable segment.
_RAW_DENY_RE = re.compile(
    r"(?:^|[\s;&|(`'\"/])(?:pgrep\s+(?:[^;&|\n]*\s)?-[A-Za-z]*(?:l[A-Za-z]*f|f[A-Za-z]*l|a)"
    r"|ps\s+(?:[^;&|\n]*\s)?(?:-[A-Za-z]*E|[a-zA-Z]*[eE][a-zA-Z]*(?:\s|$))"
    r"|/proc/\S+/environ)",
    re.IGNORECASE,
)

_MESSAGES = {
    "pgrep-full-listing": (
        "pgrep with -l and -f (or -a / --list-full) prints each match's full command line, and on macOS "
        "its environment strings too"
    ),
    "ps-environment": "ps with -E or a BSD-style 'e' option prints each process's environment",
    "proc-environ-read": "/proc/<pid>/environ is that process's environment",
    "untokenizable-process-listing": (
        "a segment that could not be tokenized looks like a process listing that prints an environment "
        "or full command line"
    ),
}

# --- Process kills (OtherApp #nnnn) -------------------------------------------------------------------------------
_KILL_MESSAGES = {
    "pattern-kill": "pkill and killall signal every process whose name or command line matches, not only yours",
    "kill-from-search-substitution": (
        "a kill whose pids come from pgrep, pidof, ps or lsof signals whatever matched, including other sessions' "
        "processes"
    ),
    "kill-from-search-pipeline": (
        "xargs kill fed by pgrep, pidof, ps or lsof signals whatever matched, including other sessions' processes"
    ),
    "kill-minus-one": "kill with PID -1 signals every process you own",
    "untokenizable-pattern-kill": (
        "a segment that could not be tokenized looks like a pkill/killall or a kill fed by a process search"
    ),
}

_PATTERN_KILLERS = frozenset({"pkill", "killall", "killall5"})
# Launchers the shared `_lib.unwrap_command` does not read: the real program is one of the later words (or, for `su -c`,
# `parallel 'cmd {}'`, `flock f -c 'cmd'`, a string argument). Each is judged on every suffix of its argv (the first
# _LAUNCHER_SUFFIXES of them) and on every argument that holds whitespace. A launcher that is not in this set is a
# residual (module docstring, "Not handled").
_ANY_ARG_LAUNCHERS = frozenset(
    {
        "doas", "pkexec", "busybox", "toybox", "parallel", "chronic", "flock", "systemd-run", "runuser", "su",
        "xvfb-run", "eatmydata", "torsocks", "proxychains", "proxychains4", "numactl", "strace", "ltrace", "setpriv",
        "unshare", "nsenter", "chroot", "fakeroot", "arch", "sandbox-exec", "firejail", "bwrap", "dtruss", "entr",
    }
)  # fmt: skip
_LAUNCHER_SUFFIXES = 12
_FIND_EXEC_FLAGS = frozenset({"-exec", "-execdir", "-ok", "-okdir"})
_FIND_EXEC_END = frozenset({";", "+"})
_FD_EXEC_FLAGS = frozenset({"-x", "--exec", "-X", "--exec-batch"})
# A pipeline carries a script into a shell only through these (the script is their argument or their heredoc).
_SCRIPT_FEEDERS = frozenset({"echo", "printf", "cat"})
_ECHO_FLAGS = frozenset({"-n", "-e", "-E", "-ne", "-en", "-nE", "-En"})
# Control operators that end a command (a substitution after one is at command position).
_CTRL_OPS = frozenset({";", "&&", "||", "|", "&", "\n"})
_ASSIGN_WORD_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\+?=(.*)$", re.S)
_DECL_WORDS = frozenset({"export", "declare", "typeset", "local", "readonly", "env"})
_HERESTRING_RE = re.compile(r"^[0-9]*<<<(.*)$", re.S)
_HEREDOC_TOKEN_RE = re.compile(r"^[0-9]*<<(-?)(.*)$", re.S)
# The parts of a word the shell fills in: removing them leaves the literal text of a built program word.
_CONTINUATION_RE = re.compile(r"(?<!\\)((?:\\\\)*)\\\r?\n")
_SUBST_TEXT_RE = re.compile(r"\$\([^)]*\)|`[^`]*`")
# pkill / killall as a whole word of a lookup (`which pkill`, `command -v /usr/bin/killall`), not a file name (`pkill.txt`)
_SUBST_KILL_WORD_RE = re.compile(r"(?<![\w.-])(?:pkill|killall5?)(?![\w.-])", re.IGNORECASE)
# One redirection operator, with the file descriptor it may carry: `2>`, `{fd}>` (a named fd: zsh, bash 4.1+), `&>`, `>>`,
# `>|`, zsh's `>!` `>>!` `>&|` `>&!` `&>!`, `<>`, `<&`, `<<`, `<<-`, `<<<`.
_REDIR_FD = r"(?:[0-9]+|\{[A-Za-z_][A-Za-z0-9_]*\})"
_REDIR_OP = r"(?:<<<|<<-?|<>|<&|&?>>?&?[|!]?|<)"
_REDIRECT_WORD_RE = re.compile(r"^" + _REDIR_FD + r"?" + _REDIR_OP + r"$")
_REDIRECT_START_RE = re.compile(r"^(?:" + _REDIR_FD + r"|&)?[<>]")
# An operator the tokenizer left glued to a word (`pkill>/dev/null`, `bash<<<x`); `<(` and `>(` are substitutions, not redirections.
_GLUED_REDIR_RE = re.compile(
    r"(?<!\\)(?:(?:(?<=[\s;&|(])|^)" + _REDIR_FD + r")?" + _REDIR_OP + r"(?!\()"
)
# A shell's script operand that is its own stdin, and the long options that take a value (`_shell_reads_a_file`).
_STDIN_OPERANDS = frozenset({"-", "/dev/stdin", "/dev/fd/0", "/proc/self/fd/0"})
_SHELL_LONG_VALUE_OPTIONS = frozenset({"--rcfile", "--init-file", "--emulate"})
_EXPANSION_RE = re.compile(
    r"\$\{[^}]*\}|\$\([^)]*\)|`[^`]*`|\$[A-Za-z_][A-Za-z0-9_]*|\$[0-9@*#?$!-]"
)
# Programs whose output names pids: a kill fed by one of these kills by search.
_SUBST_SEARCHERS = frozenset({"pgrep", "pidof", "pkill", "ps", "lsof"})
_PIPE_SEARCHERS = frozenset({"pgrep", "pidof", "ps", "lsof"})
_SUBST_OPENERS = frozenset({"$(", "<(", ">(", "("})
_PID_MINUS_ONE_RE = re.compile(r"-0*1")
_SIGNAL_WORD_RE = re.compile(r"-[A-Za-z0-9+]+")

# Raw-text shapes for the fail-closed checks (an untokenizable segment, the depth limit, an internal error).
_UNQUOTE_RE = re.compile(r"[\\'\"]")
_RAW_KILL_HEAD_RE = re.compile(
    r"^\s*(?:\S+\s+){0,5}?(?:\S*/)?(?:pkill|killall5?)(?:\s|$)", re.IGNORECASE
)
_RAW_KILL_ANYWHERE_RE = re.compile(r"(?<![\w-])(?:pkill|killall5?)(?![\w-])", re.IGNORECASE)
_RAW_SEARCH = r"(?:\S*/)?(?:pgrep|pidof|pkill|ps|lsof)(?![\w-])"
_RAW_KILL_FED_RE = re.compile(
    r"(?:^|[\s;&|(`{])(?:\S*/)?kill\b[^;&|\n]*(?:\$\(|`)\s*" + _RAW_SEARCH, re.IGNORECASE
)
_RAW_SEARCHER_HEAD_RE = re.compile(r"^\s*(?:\S+\s+){0,2}?" + _RAW_SEARCH, re.IGNORECASE)
_RAW_SEARCHER_PIPE_HEAD_RE = re.compile(
    r"^\s*(?:\S+\s+){0,2}?(?:\S*/)?(?:pgrep|pidof|ps|lsof)(?![\w-])", re.IGNORECASE
)
_RAW_XARGS_KILL_RE = re.compile(r"(?:^|\s)(?:\S*/)?xargs\b.*(?:^|[\s/])kill\b", re.IGNORECASE)
# A quoted substitution stays inside one segment: `kill "$(pgrep x)"`.
_QUOTED_SUBST_SEARCH_RE = re.compile(
    r"(?:\$\(|`)[^\n]*?(?<![\w.-])(?:pgrep|pidof|pkill|ps|lsof)(?![\w.-])", re.IGNORECASE
)


def _short_letters(
    args: list[str], value_flags: frozenset[str]
) -> tuple[set[str], set[str], list[str]]:
    """Split `args` into short-flag letters, long flags, and non-flag words (option values skipped)."""
    letters: set[str] = set()
    longs: set[str] = set()
    words: list[str] = []
    i = 0
    while i < len(args):
        t = args[i]
        if t == "--":
            words.extend(args[i + 1 :])
            break
        if t.startswith("--"):
            longs.add(t.split("=", 1)[0])
        elif t.startswith("-") and len(t) > 1:
            for j, ch in enumerate(t[1:]):
                letters.add(ch)
                if ch in value_flags:
                    if j == len(t) - 2:  # the value is the next token
                        i += 1
                    break
        else:
            words.append(t)
        i += 1
    return letters, longs, words


def _pgrep_reason(args: list[str]) -> str:
    letters, longs, _words = _short_letters(args, _PGREP_VALUE_FLAGS)
    lists_name = "l" in letters or "--list-name" in longs
    full = "f" in letters or "--full" in longs
    if (lists_name and full) or "a" in letters or "--list-full" in longs:
        return "pgrep-full-listing"
    return ""


def _ps_reason(args: list[str]) -> str:
    letters, _longs, words = _short_letters(args, _PS_VALUE_FLAGS)
    if "E" in letters:
        return "ps-environment"
    # BSD-style options are a dashless word of letters (`ps aux`, `ps eww`); a pid list is digits.
    if any(w.isalpha() and ("e" in w or "E" in w) for w in words):
        return "ps-environment"
    return ""


def _argv_reason(toks: list[str], killer_vars: frozenset[str] = frozenset()) -> str:
    if any(re.search(r"/proc/.+/environ$", t.lstrip("<")) for t in toks):
        return "proc-environ-read"
    name = toks[0].rsplit("/", 1)[-1].lower()
    if name == "pgrep":
        return _pgrep_reason(toks[1:])
    if name == "ps":
        return _ps_reason(toks[1:])
    if name == "watch":  # `watch [-n N] 'pgrep -fl x'` runs its joined operands
        rest = [t for t in toks[1:] if not t.startswith("-") and not t.replace(".", "").isdigit()]
        return _reason(" ".join(rest), 3, outer_vars=killer_vars) if rest else ""
    return ""


# ---------------------------------------------------------------------------
# Process kills (OtherApp #nnnn)
# ---------------------------------------------------------------------------


class _Seg(NamedTuple):
    """One command segment: the control operators before it, its text, and what the walk needs to judge it."""

    ops: tuple
    text: str
    toks: list[str] | None  # None: the segment could not be tokenized
    name: str  # lower-cased basename of the program that really runs ("" when none, or for a pure lookup)
    argv: list[str]  # the unwrapped argv
    nested: str | None  # the `-c` / `eval` / `xargs` body, when there is one


def _base(word: str) -> str:
    return (word[1:] if word.startswith("=") else word).rsplit("/", 1)[-1].lower()


def _split_noclobber(command: str) -> str:
    """`command` with each unquoted `>|` (a redirection that overrides noclobber) written `> `. The shared segment walk reads
    the `|` of `>|out` as a pipe and cuts `bash -s >|out <<< 'pkill x'` into `bash -s >` and `out <<< ...`, so the shell it
    runs would look like one with no here-string. A quoted or escaped `>|` is text and stays."""
    if ">|" not in command:
        return command
    out: list[str] = []
    q = ""
    i, n = 0, len(command)
    while i < n:
        c = command[i]
        if q:
            if c == "\\" and q == '"' and i + 1 < n:
                out.append(command[i : i + 2])
                i += 2
                continue
            if c == q:
                q = ""
        elif c == "\\" and i + 1 < n:
            out.append(command[i : i + 2])
            i += 2
            continue
        elif c in ("'", '"'):
            q = c
        elif c == ">" and command.startswith(">|", i):
            out.append("> ")
            i += 2
            continue
        out.append(c)
        i += 1
    return "".join(out)


def _plain_reading(command: str) -> tuple[str, str]:
    """(`command` with its comments removed, that text with every heredoc body blanked). The shared segment walk has no model
    of a `#` comment or of an unquoted-delimiter heredoc body, so one apostrophe in either (`# don't`) opens a quote that
    swallows the rest of the command into one untokenizable segment, and a kill after it is never read. Quote, escape and
    `$'...'` aware; a `#` is a comment only at the start of a word. A second reading for `decision`, deny-only."""
    out: list[str] = []  # the text without comments
    blank: list[str] = []  # the same, with each heredoc body replaced by empty lines
    # (delimiter, tab-stripped `<<-`) for each heredoc opened on the current line
    pending: list[tuple[str, bool]] = []
    i, n, q = 0, len(command), ""

    def both(text: str) -> None:
        out.append(text)
        blank.append(text)

    while i < n:
        c = command[i]
        if q:
            if c == "\\" and q in ('"', "$'") and i + 1 < n:
                both(command[i : i + 2])
                i += 2
                continue
            if c == q[-1]:
                q = ""
            both(c)
            i += 1
            continue
        if c == "\\" and i + 1 < n:
            both(command[i : i + 2])
            i += 2
            continue
        if c == "$" and command.startswith("$'", i):
            q = "$'"
            both("$'")
            i += 2
            continue
        if c in ("'", '"'):
            q = c
            both(c)
            i += 1
            continue
        if c == "#" and (i == 0 or command[i - 1] in " \t\n;&|()"):
            eol = command.find("\n", i)
            i = n if eol < 0 else eol
            continue
        # `<<` opens a heredoc unless it is the tail of a here-string `<<<` (the regex never matches at the first `<`)
        if command.startswith("<<", i) and command[i - 1 : i] != "<":
            m = _lib._HEREDOC_OPEN_RE.match(command, i)
            if m:
                pending.append((m.group(2) or m.group(3), m.group(0).startswith("<<-")))
                both(m.group(0))
                i = m.end()
                continue
        if c == "\n" and pending:
            both(c)
            i += 1
            for delim, tab_strip in pending:
                while i < n:
                    eol = command.find("\n", i)
                    eol = n if eol < 0 else eol
                    line = command[i:eol]
                    is_end = line.strip("\t" if tab_strip else "") == delim
                    out.append(command[i : eol + 1])
                    blank.append(command[i : eol + 1] if is_end else "\n")
                    i = eol + 1 if eol < n else n
                    if is_end:
                        break
            pending = []
            continue
        both(c)
        i += 1
    return "".join(out), "".join(blank)


def _build(command: str) -> list[_Seg]:
    recs: list[_Seg] = []
    for ops, seg in _lib._split_segments(_split_noclobber(command), ops=True):
        toks = _lib._tokenize(seg)
        if toks is None:
            recs.append(_Seg(tuple(ops), seg, None, "", [], None))
            continue
        head = _lib._strip_prefix(toks)
        if head and _base(head[0]) == "command" and len(head) > 1 and head[1] in ("-v", "-V"):
            recs.append(
                _Seg(tuple(ops), seg, toks, "", [], None)
            )  # `command -v pkill` runs nothing
            continue
        argv = _lib.unwrap_command(toks)
        name = _base(argv[0]) if argv else ""
        recs.append(
            _Seg(tuple(ops), seg, toks, name, argv, _lib.nested_command(argv) if argv else None)
        )
    return recs


def _runs_kill(command: str, depth: int = 0) -> bool:
    """True when `command` (an xargs body) runs `kill` at command position, directly or inside a nested shell body."""
    for rec in _build(command):
        if rec.name == "kill":
            return True
        if rec.nested is not None and depth < 3 and _runs_kill(rec.nested, depth + 1):
            return True
    return False


def _is_searcher(rec: _Seg, names: frozenset[str]) -> bool:
    if rec.toks is None:
        return bool(
            (
                _RAW_SEARCHER_HEAD_RE if names is _SUBST_SEARCHERS else _RAW_SEARCHER_PIPE_HEAD_RE
            ).search(rec.text)
        )
    return rec.name in names


def _fed_by_substitution(recs: list[_Seg], i: int) -> str:
    """ "" | "subst" | "procsub" | "untok": a process search runs inside a substitution that opened after the kill
    consumer at recs[i], before its command ended (a control operator at substitution depth 0)."""
    depth = 0
    in_backtick = False
    outer = ""
    for rec in recs[i + 1 :]:
        for op in rec.ops:
            if op in _SUBST_OPENERS:
                if depth == 0:
                    outer = op
                depth += 1
            elif op == ")":
                depth -= 1
                if depth < 0:
                    return ""
            elif op == "`":
                if in_backtick:
                    in_backtick = False
                    depth -= 1
                    if depth < 0:
                        return ""
                else:
                    in_backtick = True
                    if depth == 0:
                        outer = op
                    depth += 1
            elif depth <= 0:
                return ""  # a control operator outside every substitution ends the command
        if depth > 0 and _is_searcher(rec, _SUBST_SEARCHERS):
            if rec.toks is None:
                return "untok"
            return "procsub" if outer in ("<(", ">(") else "subst"
    return ""


def _piped(rec: _Seg) -> bool:
    """True when `rec` reads the output of the segment before it: `|`, or `|&` (stdout and stderr)."""
    return bool(rec.ops) and (rec.ops[-1] == "|" or tuple(rec.ops[-2:]) == ("|", "&"))


def _fed_by_pipeline(recs: list[_Seg], i: int) -> str:
    """ "" | "pipe" | "untok": a process search sits upstream of recs[i] in its pipeline."""
    j = i
    while j > 0 and _piped(recs[j]):
        j -= 1
        if _is_searcher(recs[j], _PIPE_SEARCHERS):
            return "untok" if recs[j].toks is None else "pipe"
    return ""


_DOLLAR_MINUS_ONE_RE = re.compile(r"\$-0*1")
_ARITHMETIC_RE = re.compile(r"\$(?:\[|\(\()")


def _normalized_operand(a: str) -> str:
    """A kill operand as the shell may spell it: `$"-1"` (the tokenizer leaves `$-1`: the `$` of a locale quote) is `-1`,
    and the parts the shell fills in are removed with their defaults kept (`${PID:--1}` is `-1`, `-1$x` is `-1`, `-$sig`
    is `-`). Whitespace stays: a signal must start with `-`, so `' -1'` is a pid (bash accepts surrounding blanks)."""
    if _DOLLAR_MINUS_ONE_RE.fullmatch(a.strip()):
        return "-1"
    if "$" in a or "`" in a:
        return _strip_expansions(a)
    return a


def _is_list_flag(a: str) -> bool:
    return a in ("-l", "-L") or a.startswith("--list") or a == "--table"


def _kill_minus_one(args: list[str], fed: bool) -> bool:
    """True when a `kill` argv signals PID -1 (every process the user owns), or may: `args` excludes the program word.
    The leading signal is `-9`, `-KILL`, `-s KILL` or `-n 9`; everything after it (and after `--`) is a pid. A lone
    `-1` is read as the pid, except behind xargs, which supplies the pids and leaves `-1` as the signal. A pid operand
    is read after the shell's own spelling is undone (`_normalized_operand`: surrounding blanks, `$"-1"`, a default of
    -1), and an operand that holds an arithmetic expansion, `$[..]` or a quoted `$((..))` (or a `-` glued to one), is possibly -1
    and denied; an unquoted `$((..))` is split off by the segment walk and read by `_kill_arithmetic`."""
    n = len(args)
    raw = args
    args = [_normalized_operand(a) for a in raw]
    i = 0
    sig_given = False
    while i < n:
        a = args[i]
        if a == "--":
            i += 1
            break
        if a in ("-s", "-n", "--signal"):
            i += 2
            sig_given = True
            continue
        if a.startswith("--signal="):
            i += 1
            sig_given = True
            continue
        if _is_list_flag(a):
            return False
        if not sig_given and _SIGNAL_WORD_RE.fullmatch(a):
            if _PID_MINUS_ONE_RE.fullmatch(a) and i == n - 1:
                return not fed  # `kill -1` alone: a pid, unless xargs supplies the pids
            sig_given = True
            i += 1
            continue
        break
    return any(_PID_MINUS_ONE_RE.fullmatch(a.strip()) for a in args[i:]) or any(
        _ARITHMETIC_RE.search(a) for a in raw[i:]
    )


def _kill_arithmetic(recs: list[_Seg], i: int) -> bool:
    """True when the `kill` at recs[i] has a `$((..))` operand: the segment walk splits the text at `$((`, so the next
    segment opens with that pair. Whatever the expression computes (`$((-1))`, `-$((1))`, `$((pid))`) may be PID -1, so
    it is denied; `kill -l` lists signals and is not."""
    return (
        i + 1 < len(recs)
        and tuple(recs[i + 1].ops[:2]) == ("$(", "(")
        and not any(_is_list_flag(a) for a in recs[i].argv[1:3])
    )


def _kill_reason(recs: list[_Seg], i: int, fed: bool) -> str:
    rec = recs[i]
    if _kill_minus_one(rec.argv[1:], fed) or _kill_arithmetic(recs, i):
        return "kill-minus-one"
    if _QUOTED_SUBST_SEARCH_RE.search(rec.text):
        return "kill-from-search-substitution"
    kind = _fed_by_substitution(recs, i)
    if kind == "untok":
        return "untokenizable-pattern-kill"
    return "kill-from-search-substitution" if kind else ""


def _xargs_kill_reason(recs: list[_Seg], i: int) -> str:
    """xargs whose body runs kill: its pids come from stdin (a pipe, `<(...)`, a here-string) or from arguments."""
    rec = recs[i]
    kind = _fed_by_substitution(recs, i)
    if kind == "untok":
        return "untokenizable-pattern-kill"
    if kind == "subst":
        return "kill-from-search-substitution"
    if kind == "procsub":
        return "kill-from-search-pipeline"
    if _QUOTED_SUBST_SEARCH_RE.search(rec.text):
        return "kill-from-search-pipeline" if "<<<" in rec.text else "kill-from-search-substitution"
    kind = _fed_by_pipeline(recs, i)
    if kind == "untok":
        return "untokenizable-pattern-kill"
    return "kill-from-search-pipeline" if kind else ""


def _unquoted(text: str) -> str:
    return _UNQUOTE_RE.sub("", text)


def _raw_kill_reason(text: str) -> str:
    """The fail-closed reason for raw text the tokenizer could not read (or a depth limit cut off), or ""."""
    if _RAW_KILL_HEAD_RE.search(_unquoted(text)) or _RAW_KILL_FED_RE.search(text):
        return "untokenizable-pattern-kill"
    return ""


def _kill_segment_reason(recs: list[_Seg], i: int, fed: bool) -> str:
    """Reasons that need only this segment (and, for the feed checks, its neighbours)."""
    rec = recs[i]
    if rec.name in _PATTERN_KILLERS:
        return "pattern-kill"
    if rec.name == "kill":
        return _kill_reason(recs, i, fed)
    if rec.name == "xargs" and rec.nested is not None and _runs_kill(rec.nested):
        return _xargs_kill_reason(recs, i)
    return ""


def _judge_text(
    text: str, depth: int, fed: bool = False, killer_vars: frozenset[str] = frozenset()
) -> str:
    """The reason for a command string found INSIDE a segment (a shell body, a `find -exec` command, a script on a
    shell's stdin, a launcher's string argument), one level deeper. `killer_vars` are the names the enclosing command
    set to pkill or killall (`K=pkill; eval "$K -f x"`). At the depth limit the raw text is checked instead."""
    if depth < 3:
        return _reason(text, depth + 1, fed, outer_vars=killer_vars)
    if _RAW_DENY_RE.search(text):
        return "untokenizable-process-listing"
    if _RAW_KILL_ANYWHERE_RE.search(_unquoted(text)) or _RAW_KILL_FED_RE.search(text):
        return "untokenizable-pattern-kill"
    return ""


def _find_exec_commands(args: list[str]) -> list[str]:
    """The commands `find ... -exec|-execdir|-ok|-okdir CMD ... ;|+` (and fd's `-x|-X CMD ...`) run, one string each."""
    out: list[str] = []
    i = 0
    while i < len(args):
        if args[i] in _FIND_EXEC_FLAGS or args[i] in _FD_EXEC_FLAGS:
            fd = args[i] in _FD_EXEC_FLAGS
            j = i + 1
            cmd: list[str] = []
            while j < len(args) and (fd or args[j] not in _FIND_EXEC_END):
                cmd.append(args[j])
                j += 1
            if cmd:
                out.append(shlex.join(cmd))
            i = j
        i += 1
    return out


def _heredoc_bodies(command: str) -> dict[str, list[str]]:
    """delimiter -> the bodies of the heredocs in `command`, in order. Quote and escape aware (a `<<` inside quotes is
    text; `<<<` is a here-string, read elsewhere). The shared segment walk drops a quoted-delimiter body, so a shell
    that reads one as its script is judged from here."""
    if "<<" not in command:
        return {}
    bodies: dict[str, list[str]] = {}
    pending: list[tuple[str, bool]] = []
    i, n, q = 0, len(command), None
    while i < n:
        c = command[i]
        if q:
            if c == "\\" and q == '"' and i + 1 < n:
                i += 2
                continue
            if c == q:
                q = None
            i += 1
            continue
        if c == "\\" and i + 1 < n:
            i += 2
            continue
        if c in ("'", '"'):
            q = c
            i += 1
            continue
        if (
            command.startswith("<<", i)
            and not command.startswith("<<<", i)
            and not (i > 0 and command[i - 1] == "<")
        ):
            m = _lib._HEREDOC_OPEN_RE.match(command, i)
            if m:
                pending.append((m.group(2) or m.group(3), m.group(0).startswith("<<-")))
                i = m.end()
                continue
        if c == "\n" and pending:
            i += 1
            for delim, tab_strip in pending:
                body: list[str] = []
                while i < n:
                    le = command.find("\n", i)
                    le = n if le < 0 else le
                    line = command[i:le]
                    i = le + 1 if le < n else n
                    if line.strip("\t" if tab_strip else "") == delim:
                        break
                    body.append(line)
                bodies.setdefault(delim, []).append("\n".join(body))
            pending = []
            continue
        i += 1
    return bodies


def _segment_inputs(rec: _Seg, heredocs: dict[str, list[str]]) -> list[str]:
    """The texts fed to a segment's stdin by its own here-strings and heredocs (heredoc bodies are consumed in order)."""
    if rec.toks is None:
        return []
    out: list[str] = []
    toks = rec.toks
    for k, t in enumerate(toks):
        m = _HERESTRING_RE.match(t)
        if m:
            operand = m.group(1) or (toks[k + 1] if k + 1 < len(toks) else "")
            if operand:
                out.append(operand)
            continue
        m = _HEREDOC_TOKEN_RE.match(t)
        if m:
            delim = m.group(2) or (toks[k + 1] if k + 1 < len(toks) else "")
            if delim and heredocs.get(delim):
                out.append(heredocs[delim].pop(0))
    return out


def _shell_argv(args: list[str]) -> tuple[list[str], int | None]:
    """The words a shell receives once its redirections are taken out, and where in that list the first heredoc opened
    (None when none did). A redirection word and its operand are not arguments: `2>/dev/null`, `2>&1`, `&>f`, `>&2`, `<&3`,
    `>>f`, `>|`, zsh's `>!` `>>!` `>&|` `>&!` `&>!`, a named fd (`{fd}>f`), `<>` and `<<<`, `<<`, `<<-`, glued to the operand or followed by it as the next word. The heredoc is
    dropped from the list like the others and only remembered, so a word after it is still told apart from one before it."""
    out: list[str] = []
    heredoc_at: int | None = None
    k = 0
    while k < len(args):
        a = args[k]
        if _REDIRECT_START_RE.match(a):
            if heredoc_at is None and re.match(r"^[0-9]*<<(?!<)", a):
                heredoc_at = len(out)
            k += 2 if _REDIRECT_WORD_RE.match(a) else 1
            continue
        out.append(a)
        k += 1
    return out, heredoc_at


def _shell_reads_a_file(args: list[str]) -> bool:
    """True when a shell's arguments name a script file (`bash run.sh`, `sh -x ./a.sh`, `bash -euo pipefail run.sh`): stdin
    is then data for that script, not a script to judge. Anything else reads the script from stdin, and when in doubt it
    does (fail closed). The scan runs on the arguments the shell receives, with every redirection and its operand taken out
    first (`_shell_argv`), so a redirection never fills an option's argument slot: `bash -euo 2>/dev/null pipefail <<< x`
    and a dangling `bash -euo <<< x` or `bash -O <<< x` read stdin. Then:
      * a short option cluster that holds `s` (`-s`, `-xs`, `-so`) reads stdin whatever else is in it;
      * a cluster that holds `o` or `O` takes the NEXT word as its option argument, once per letter (`-o pipefail`,
        `-euo pipefail`, `-xo pipefail`, `-O extglob`, `-oo a b`), so that word is never the script file; so do
        `--rcfile` and `--init-file`;
      * `-`, `/dev/stdin`, `/dev/fd/0` and `/proc/self/fd/0` as the operand are stdin, not a file;
      * after `--` the first word is the operand (a script named `-s` is a file).
    A heredoc that opens before the operand ends the scan and the shell is read as stdin (fail closed: the delimiter may
    be one the gate cannot parse, and the words after it on that line would be its body), so `bash <<EOF run.sh` is
    denied, an over-deny. A here-string before the operand does not: `bash <<< x run.sh` runs the file."""
    argv, heredoc_at = _shell_argv(args)
    k = 0
    options_ended = False
    while k < len(argv):
        if heredoc_at is not None and k >= heredoc_at:
            return False  # a heredoc opened before this word: the words after it in this segment are its body, not operands
        a = argv[k]
        if not options_ended:
            if a == "--":
                options_ended = True
                k += 1
                continue
            if a.startswith("--"):
                k += 2 if a in _SHELL_LONG_VALUE_OPTIONS else 1
                continue
            if len(a) > 1 and a[0] in "-+":
                if "s" in a[1:]:
                    return False
                k += 1 + sum(ch in "oO" for ch in a[1:])
                continue
        return a not in _STDIN_OPERANDS
    return False


def _stdin_script_reason(
    recs: list[_Seg], inputs: list[list[str]], killer_vars: frozenset[str], i: int, depth: int
) -> str:
    """A shell with no `-c` body runs the script on its stdin: a here-string or heredoc of its own, or the text an
    upstream `echo`, `printf` or `cat <<EOF` puts into the pipeline (`echo 'pkill -f x' | sh`)."""
    rec = recs[i]
    if rec.name not in _lib.SHELL_PROGRAMS or rec.nested is not None:
        return ""
    # the operands come from the segment's first line: a heredoc body that follows is not part of the shell's arguments
    first = _lib._tokenize(rec.text.split("\n", 1)[0])
    if _shell_reads_a_file((_lib.unwrap_command(first) if first else rec.argv)[1:]):
        return ""
    scripts = list(inputs[i])
    k = i
    while k > 0 and _piped(recs[k]):
        k -= 1
        up = recs[k]
        if up.toks is None:
            continue
        if up.name in ("echo", "printf"):
            args = list(up.argv[1:])
            while args and args[0] in _ECHO_FLAGS:
                args = args[1:]
            scripts.append(" ".join(args))
            scripts.extend(args)
        elif up.name == "cat":
            scripts.extend(inputs[k])
    for text in scripts:
        r = _judge_text(text, depth, killer_vars=killer_vars)
        if r:
            return r
    return ""


def _lookup_names_killer(recs: list[_Seg], j: int) -> bool:
    """True when recs[j] is the inside of a `$( )` or backtick substitution whose words name pkill or killall
    (`which pkill`, `command -v killall`): the value of the assignment that opened it."""
    if j >= len(recs):
        return False
    rec = recs[j]
    return (
        bool(rec.ops)
        and rec.ops[-1] in ("$(", "`")
        and rec.toks is not None
        and any(_base(w) in _PATTERN_KILLERS for w in rec.toks)
    )


def _killer_vars(recs: list[_Seg]) -> frozenset[str]:
    """Names assigned a value that spells pkill or killall in this command: `K=pkill`, `export K=/usr/bin/pkill`, and a
    name filled from a lookup (`P=$(which pkill)`, `` P=`command -v killall` ``: the segment walk splits the assignment
    at the substitution, so the name is the last word of its segment and the lookup is the segment after it)."""
    names: set[str] = set()
    for idx, rec in enumerate(recs):
        if rec.toks is None:
            continue
        for k, t in enumerate(rec.toks):
            if t in _DECL_WORDS or (t.startswith("-") and len(t) > 1):
                continue
            m = _ASSIGN_WORD_RE.match(t)
            if not m:
                break
            if _RAW_KILL_ANYWHERE_RE.search(_unquoted(m.group(2))) or (
                not m.group(2) and k == len(rec.toks) - 1 and _lookup_names_killer(recs, idx + 1)
            ):
                names.add(m.group(1))
    return frozenset(names)


def _built_word_killer(word: str, killer_vars: frozenset[str]) -> bool:
    """True when a program word the shell builds names pkill or killall: `${x}pkill`, `pk${x}ill` (the parts the shell
    fills in removed leave the name), or a variable this command set to the name (`K=pkill; $K -f x`)."""
    if "$" not in word and "`" not in word:
        return False
    if _base(_EXPANSION_RE.sub("", word)) in _PATTERN_KILLERS:
        return True
    # a quoted substitution is one word whose text holds the lookup: `"$(which pkill)" -f x`
    if any(_SUBST_KILL_WORD_RE.search(m.group(0)) for m in _SUBST_TEXT_RE.finditer(word)):
        return True
    return any(re.search(r"\$\{?" + re.escape(name) + r"\}?(?!\w)", word) for name in killer_vars)


def _substitution_is_program(recs: list[_Seg], i: int) -> bool:
    """True when recs[i] is the inside of a `$( )` or backtick substitution whose output is the program word:
    `$(which pkill) -f x`, `sudo $(which pkill) -f x`, `ls; $(...) ...`."""
    rec = recs[i]
    if not rec.ops or rec.ops[-1] not in ("$(", "`"):
        return False
    if i == 0 or any(o in _CTRL_OPS for o in rec.ops[:-1]):
        return True
    prev = recs[i - 1]
    if prev.toks is None or not prev.toks or _lib.unwrap_command(prev.toks) != []:
        return False
    # `x=$(which pkill)` assigns the output; it does not run it
    return not prev.toks[-1].endswith("=")


def _launch_reason(
    recs: list[_Seg], inputs: list[list[str]], killer_vars: frozenset[str], i: int, depth: int
) -> str:
    """Programs that run another program the shared segment walk does not read: a built program word, a substitution
    that is the program word, `find -exec`, a shell fed its script on stdin, and the launchers of `_ANY_ARG_LAUNCHERS`."""
    rec = recs[i]
    argv = rec.argv
    if _built_word_killer(argv[0], killer_vars):
        return "pattern-kill"
    if _substitution_is_program(recs, i) and any(_base(t) in _PATTERN_KILLERS for t in argv):
        return "pattern-kill"
    if rec.name in ("find", "fd", "fdfind"):
        for sub in _find_exec_commands(argv[1:]):
            r = _judge_text(sub, depth, killer_vars=killer_vars)
            if r:
                return r
    r = _stdin_script_reason(recs, inputs, killer_vars, i, depth)
    if r:
        return r
    if rec.name in _ANY_ARG_LAUNCHERS:
        if any(_base(t) in _PATTERN_KILLERS for t in argv[1:]):
            return "pattern-kill"
        for k in range(1, min(len(argv), _LAUNCHER_SUFFIXES + 1)):
            r = _judge_text(shlex.join(argv[k:]), depth, killer_vars=killer_vars)
            if r:
                return r
        for t in argv[1:]:
            if re.search(r"\s", t):
                r = _judge_text(t, depth, killer_vars=killer_vars)
                if r:
                    return r
    return ""


_NAME_CHARS = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_")
_SPECIAL_PARAMS = frozenset("0123456789@*#?$!-")


# The text a `${NAME...}` leaves behind that the gate can read without knowing NAME's value: a default (`:-`, `-`, `:=`,
# `=`), an alternate (`:+`, `+`: read as if NAME were set, the fail-closed side) or a pattern substitution's
# replacement (`/pat/rep`, `//pat/rep`). Group 1 is that text.
_DEFAULT_FORM_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(?::?[-=+]|//?[^/]*/)(.*)$", re.S)
_SEARCH_WORD_RE = re.compile(r"(?<![\w.-])(?:pgrep|pidof|pkill|ps|lsof)(?![\w.-])", re.IGNORECASE)
# How many levels of `${NAME:-${NAME:-...}}` `_strip_expansions` reads: each level re-reads its own text, so the cap keeps the
# pass linear (at most this many times the text). The shim reads four (hooks/bash_gate.sh, PROCESS-KILL arm).
_MAX_DEFAULT_NEST = 8


def _strip_expansions(text: str, keep_searchers: bool = False, _nest: int = 0) -> str:
    """`text` with the parts the shell fills in removed: `${...}`, `$(...)` (nested), a backtick pair, `$name` and `$1`.
    What is left is the literal text a word is built from, so `p$(:)kill` reads `pkill`. A default value, an alternate
    value and a pattern substitution's replacement stay (`${K:-pk}ill`, `${HOME:+pk}ill`, `${HOME/*/pk}ill` read `pkill`),
    and an expansion inside one is stripped the same way (`${K:-pk${J}}ill`, `${K:-${J:-pk}}ill` read `pkill`) down to
    `_MAX_DEFAULT_NEST` levels (a deeper one is kept as it stands: its text is read raw). The `$` of a locale quote `$"..."`
    or an ANSI-C quote `$'...'` goes. Single-quoted text and an escaped character stay as they are. With `keep_searchers`
    a substitution that runs pgrep, pidof, pkill, ps or lsof stays in the text (the pids a built `kill` is fed). One
    left-to-right pass; an unclosed opener removes the rest of the text."""
    out: list[str] = []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c == "\\" and i + 1 < n:
            out.append(text[i : i + 2])
            i += 2
        elif c == "'":
            j = text.find("'", i + 1)
            j = n - 1 if j < 0 else j
            out.append(text[i : j + 1])
            i = j + 1
        elif c == "`":
            j = i + 1
            while j < n and text[j] != "`":
                j += 2 if text[j] == "\\" else 1
            if keep_searchers and _SEARCH_WORD_RE.search(text[i + 1 : j]):
                out.append(text[i : j + 1])
            i = j + 1
        elif c == "$" and i + 1 < n and text[i + 1] in "({":
            opener = text[i + 1]
            closer = ")" if opener == "(" else "}"
            depth, j = 1, i + 2
            while j < n and depth:
                depth += (text[j] == opener) - (text[j] == closer)
                j += 1
            body = text[i + 2 : j - 1]
            if opener == "{":
                m = _DEFAULT_FORM_RE.match(body)
                if m:
                    kept_text = m.group(1)
                    if _nest < _MAX_DEFAULT_NEST and ("$" in kept_text or "`" in kept_text):
                        kept_text = _strip_expansions(kept_text, keep_searchers, _nest + 1)
                    out.append(kept_text)
            elif keep_searchers and _SEARCH_WORD_RE.search(body):
                out.append(text[i:j])
            i = j
        elif c == "$" and i + 1 < n and text[i + 1] in "\"'":
            i += 1  # `$"..."` and `$'...'` are quoted strings: the quotes are the word's, the `$` is not
        elif (
            c == "$"
            and i + 1 < n
            and (text[i + 1] in _NAME_CHARS or text[i + 1] in _SPECIAL_PARAMS)
        ):
            j = i + 1
            if text[j] in _NAME_CHARS and not text[j].isdigit():
                while j < n and text[j] in _NAME_CHARS:
                    j += 1
            else:
                j += 1
            i = j
        else:
            out.append(c)
            i += 1
    return "".join(out)


def _stripped_word_reason(command: str) -> str:
    """A program word that only names pkill, killall or `kill -1` once the parts the shell fills in are removed:
    `p$(:)kill -f x`, `pk${x}ill -f x`, `pk$x''ill`, `${K:-pk}ill`, `${x}pkill`, `k${x}ill -9 -1`; and a built `kill` fed by
    a process search (`k$(:)ill -9 $(pidof x)`, `ki${x}ll $(pgrep x)`, `pgrep x | xargs k$(:)ill`). Additive to the
    segment walk (it adds denies, never allows) and limited to the kill rules: the stripped text is not re-judged for
    listings."""
    if "$" not in command and "`" not in command:
        return ""
    stripped = _strip_expansions(command)
    if stripped == command or "kill" not in _unquoted(stripped).lower():
        return ""
    original = _build(command)
    recs = _build(stripped)
    for rec in recs:
        if rec.toks is not None and rec.argv and rec.name in _PATTERN_KILLERS:
            return "pattern-kill"
    # the same text with the process searches left in: a built kill word (a `kill -1` or a kill fed by pgrep, pidof, ps
    # or lsof) is judged by the kill rules; `kill -1 $pid` strips to a lone `kill -1` and is not built, so it stays allowed
    kept = _strip_expansions(command, keep_searchers=True)
    if kept != stripped:
        recs = _build(kept)
    aligned = len(original) == len(recs)
    for idx, rec in enumerate(recs):
        if rec.toks is None or not rec.argv:
            continue
        if rec.name == "xargs" or (
            rec.name == "kill" and not (aligned and original[idx].name == "kill")
        ):
            r = _kill_segment_reason(recs, idx, False)
            if r:
                return r
    return ""


def _reason(
    command: str,
    depth: int = 0,
    fed: bool = False,
    outer_vars: frozenset[str] = frozenset(),
    seg_text: str | None = None,
) -> str:
    # `seg_text`: the text the segment walk reads when it is not `command` (`decision`'s second reading: heredoc bodies blanked)
    recs = _build(command if seg_text is None else seg_text)
    heredocs = _heredoc_bodies(command)
    inputs = [_segment_inputs(rec, heredocs) for rec in recs]
    killer_vars = outer_vars | _killer_vars(recs)
    for i, rec in enumerate(recs):
        if rec.toks is None:
            if _RAW_DENY_RE.search(rec.text):
                return "untokenizable-process-listing"
            r = _raw_kill_reason(rec.text)
            if (
                not r
                and _RAW_XARGS_KILL_RE.search(_unquoted(rec.text))
                and _fed_by_pipeline(recs, i)
            ):
                r = "untokenizable-pattern-kill"
            if r:
                return r
            continue
        toks = rec.argv
        if not toks:
            # `$(command -v killall) node`: the lookup runs nothing, but its output is the program word
            if _substitution_is_program(recs, i) and any(
                _base(w) in _PATTERN_KILLERS for w in rec.toks
            ):
                return "pattern-kill"
            continue
        r = _kill_segment_reason(recs, i, fed)
        if r:
            return r
        r = _launch_reason(recs, inputs, killer_vars, i, depth)
        if r:
            return r
        nested = rec.nested
        if nested is not None:
            r = _judge_text(nested, depth, fed or rec.name == "xargs", killer_vars)
            if r:
                return r
            continue
        r = _argv_reason(toks, killer_vars)
        if r:
            return r
    return _stripped_word_reason(command)


def _spaced_op(m: re.Match[str]) -> str:
    """A glued redirection operator padded with blanks; zsh's `!` and `|` suffixes dropped (the plain operator reads the same)."""
    return " " + m.group(0).replace("|", "").replace("!", "") + " "


def decision(command: str) -> tuple[bool, str]:
    """PURE: (block, reason) for one Bash command. Never raises: an internal error on a command whose
    raw text matches a denied shape fails closed as `gate-internal-error:<ExceptionType>`."""
    if not command:
        return False, ""
    # a backslash-newline joins the lines: `pk\<newline>ill` is `pkill`
    command = _CONTINUATION_RE.sub(r"\1", command)
    try:
        reason = _reason(command)
        if not reason:
            # The shared tokenizer/segment walk misreads two things: an operator glued to a word (`pkill>/dev/null -f x` is
            # one word) and an apostrophe in a comment or heredoc body (it opens a quote that swallows the later lines).
            # Read the command again without its comments, then also with the operators spaced out; a deny-only second look.
            seen = {command}
            no_comments, _ = _plain_reading(command)
            for alt in (no_comments, _GLUED_REDIR_RE.sub(_spaced_op, no_comments)):
                if alt in seen:
                    continue
                seen.add(alt)
                reason = _reason(alt, seg_text=_plain_reading(alt)[1])
                if reason:
                    break
    except Exception as exc:
        if (
            _RAW_DENY_RE.search(command)
            or _RAW_KILL_ANYWHERE_RE.search(_unquoted(command))
            or _RAW_KILL_FED_RE.search(command)
        ):
            return True, f"gate-internal-error:{type(exc).__name__}"
        return False, ""
    return (True, reason) if reason else (False, "")


def message_for(reason: str) -> str:
    if reason in _KILL_MESSAGES:
        return (
            f"{HOOK_NAME}: blocked ({reason}): {_KILL_MESSAGES[reason]}. Kill only processes you started: "
            "kill <pid> of a process you started (the pid you captured with $! or read from your own pidfile), or "
            "kill -- -<pgid> for your own process group (the replacement for pkill -P). A pattern kill (pkill -f x, "
            "killall name) or a pid list taken from pgrep/ps/lsof also hits other sessions' processes: 2026-10-25 "
            '`pkill -f "no:cacheprovider"` killed every pytest on the machine (OtherApp #nnnn). '
            "See ~/.claude/.enforcement/log.jsonl."
        )
    what = _MESSAGES.get(
        reason,
        "the guard failed while reading a command that looks like a process listing or a process kill",
    )
    tail = (
        " To stop a process: kill <pid> of a process you started, or kill -- -<pgid> for your own process group "
        "(the replacement for pkill -P); never a pattern kill (OtherApp #nnnn)."
        if reason not in _MESSAGES
        else ""
    )
    return (
        f"{HOOK_NAME}: blocked ({reason}): {what}. A process started under a with-secret wrapper "
        "(scripts/with-gsm-secret.sh, with-secret.sh) holds its secret in that environment, so the output "
        "would copy the secret into this transcript (OtherApp #nnnn). To check whether a run is still going, "
        "use `pgrep -f <pattern>` (PIDs only), `pgrep -l <name>` (names only), or read the "
        f"run's log or result file.{tail} See ~/.claude/.enforcement/log.jsonl."
    )
