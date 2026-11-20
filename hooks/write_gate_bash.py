#!/usr/bin/env python3
"""write_gate_bash -- Bash-write half of the P6 write gate (Gate 8). Pure function + thin main.

`find_gated_write(command, cwd=None)` returns a reason string when any part of `command` writes to a
path listed in knowledge/write_gate_paths.json (via write_gate.is_gated), else None. Segmenting and argv
parsing reuse the tokenizer of the other Bash gates (`_lib._split_segments` / `_tokenize` / `_strip_prefix`) and
the structure of outward_action_gate.py (recurses into `bash -c`, `eval`, `xargs`). REDIRECTS are NOT read from
those tokens: shlex removes quoting (a quoted '>' becomes a bare operator) and does not split a left-attached
`>`, and `_split_segments` cuts `>|` and `&>` at the `|`/`&`. They come from a small quote-aware lexer (`_lex`)
run over the whole command with heredoc bodies removed, so `echo x>F`, `>|F`, `&>F` are seen and
`grep -n '>' F` is not.

ONLY these write forms are detected (anything else with a visible target is a MISS, listed under RESIDUAL HOLE):
  - redirects: `>` `>>` `>|` `&>` `&>>` `<>`, `N>`, and `>&FILE`; attached or detached, quoted or not. A fd
    duplication (`>&2`, `2>&1`, `>&-`) is not a write.
  - `tee [-a] FILE...`
  - `cp` / `mv` / `install` / `ln` destinations (incl. `-t DIR`, bundled `-rt DIR`, and dest-dir + source
    basename); `mv` sources; `git mv`
  - `rm` / `unlink` / `truncate` / `git rm` operands (deleting a governed file changes fleet behavior). A directory
    operand counts when it is INSIDE a governed tree (`rm -rf ~/.claude/agents`) or is an ancestor of the
    machine-level governed locations under $HOME (`rm -rf ~/.claude`, `~/.claude/projects`, `~`, `/`) or is a
    `.claude` / `departments` / `agent_rules` directory (`_holds_governed`). Any other containing root is a miss.
  - `sed -i` / `gsed -i` / `perl -i` (and `--in-place`) file arguments
  - `dd of=FILE`
  - `find ... -exec|-execdir|-ok|-okdir PROG ... {}` (PROG is checked against each find root and `-name` pattern)
    and `find ... -delete` (a root counts when governed, or when it holds governed paths and no `-name`/`-path`
    style predicate narrows what is deleted)
  - python: `python* -c` or a heredoc/`-` script containing a write-mode `open(` / `Path(..).write_text|write_bytes`.
    Only the PROGRAM text is read, never the surrounding shell; the target literal bound to the write call is
    checked, and when a write call's target is not a literal (`open(p, 'w')`) any governed string literal in the
    program counts.
  - `sync_agent_rules.py` runs other than `--check` / `-h` / `--help`, when the script is NOT the runtime's own
    copy under ~/.claude/hooks/ (a repo copy such as scripts/sync_agent_rules.py rewrites agent rule files); and
    EVERY run of any copy that passes `--repin-playwright-toolset`, the runtime's own included: that flag writes
    knowledge/playwright_toolset_pin.json, which write_gate_paths.json gates (the pin decides what sync_agent_rules
    check 10 accepts for a browser agent's slot wildcard), so the operator is asked before it runs. Everything
    else the runtime copy does (`--check`, the no-argument Stop hook) reads and logs, and writes no gated path.
  - a shell fed a script on stdin (`bash <<'EOF' ... EOF`) is checked like `bash -c`
  - command substitutions `$(...)` and backticks, outside single quotes AND inside double quotes, are checked as
    commands of their own
  - nesting (`bash -c` / `eval` / `$(...)` / `find -exec` inside one another) deeper than 3 levels cannot be
    inspected and ASKS with that reason
  - `cd DIR` / `pushd DIR` change the directory used for LATER relative paths in the same command; recursion into
    `bash -c`, `eval`, `xargs`, `find -exec`; wrappers `env` `sudo` `nice` `timeout` `time` `nohup` `command` `exec`
    (with their option values) are looked through.

RESIDUAL HOLE (by design, stated in the plan, P6.3): ONLY the forms listed above are detected. Everything else is
a MISS, including these writes whose target IS visible in the command text:
  - `perl -e` / `ruby -e` programs that open a governed file for writing; python `Path(F).open('w')`, `shutil` /
    `os.replace` / `os.rename`; a python program given as a herestring (`python3 <<< '...'`); `uv run python -c`
    and `env -S '...'` (the wrapper hides the program); `node -e`
  - `sort -o FILE`, `sponge FILE`, `touch FILE`, `awk -i inplace`, `git apply` / `patch`, `rsync`,
    `curl -o` / `wget -O`, `tar -x` / `unzip`
  - `git pull` / `merge` / `cherry-pick` / `am` (they rewrite governed files in the working tree)
  - a delete or move of a ROOT that contains governed paths other than the $HOME ones above: `rm -rf <repo>`,
    `mv ~/.claude /elsewhere`, and `find <repo-or-root> -name X -delete` / `-exec rm` where a name predicate
    keeps the root itself from counting
  - a `case` statement inside a substitution (`$(case x in x) ...;; esac)`): the scan closes the substitution at the
    case pattern's `)`, so the commands after it are not read
  - a symlink created earlier in the SAME command (`ln -s ~/.claude/agents x && echo y > x/a.md`): paths are
    resolved against the file system as it is when the gate runs
and these whose target is NOT visible at all: an arbitrary script that writes a gated path from inside itself; a
path built at run time (a variable, a `for f in ...` loop variable) or fed through a pipe (`echo F | xargs tee`).
`cd` inside a subshell is treated as if it persisted. The SessionStart report (write_gate_report.py) is the
backstop. In an unattended run `ask` acts as deny.

Reached via pretooluse_bash.py AFTER every deny gate (it asks in addition to the outward gate, never instead of
it); active only while the marker ~/.claude/.write_gate_on exists. The bash_gate.sh fast path
(FAST_PATH_SUBSTRINGS below) hands a command to the dispatcher only if the marker exists AND the payload
mentions one of them (case-insensitively); hooks/tests/test_write_gate.py pins the two lists in step.
Bypass is operator-only: CSA_NO_WRITE_GATE=1 or removing the marker; CSA_DISABLE_HOOKS=1 disables everything.
Fails open on any error.
"""
from __future__ import annotations

import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _lib  # noqa: E402
import write_gate as wg  # noqa: E402

HOOK_NAME = "write_gate_bash"

# Substrings the bash_gate.sh fast path must match (when the marker exists) so this gate is reached at all. They
# are the governed SUBTREES, not a bare ".claude/": every hook payload carries transcript_path under
# ~/.claude/projects/, so a bare ".claude/" arm would hand EVERY command to python. The last entry is the cwd
# form: a session whose cwd IS a .claude directory spells governed files relatively (`agents/x.md`).
FAST_PATH_SUBSTRINGS: tuple[str, ...] = (
    "CLAUDE.md", "agent_rules", ".claude/agents", ".claude/rules", ".claude/standards", ".claude/oversight",
    "_primer.md", "SKILL.md", ".mdc", "settings", "/memory", "memory/", '/.claude"',
    # 2026-10-21: the relocated contract text and the Playwright toolset pin joined write_gate_paths.json,
    # and so did the phase 2 pruning archive (knowledge/archive/**, context-prefix diet plan v2 section 3.2 item 1).
    "knowledge/contract", "contract_history", "oversight_roster", "oversight_install", "agent_registry_history", "review-ladder", "agent_pacer", "playwright_toolset_pin",
    "knowledge/archive",
)

_SHELLS = {"bash", "sh", "zsh"}
_CONTROL = {"{", "}", "!", "if", "then", "elif", "else", "do", "while", "until", "(", ")"}
# Wrappers that run the rest of their argv -> the options of each that take a SEPARATE value word.
_WRAPPERS: dict[str, frozenset] = {
    "env": frozenset({"-u", "-C", "-S", "--unset", "--chdir", "--split-string"}),
    "sudo": frozenset({"--user", "--group", "--host", "--prompt", "--chdir", "--role", "--type", "-u", "-g", "-h", "-p",
                       "-C", "-D", "-r", "-t", "-T", "-U", "-R"}),
    "nice": frozenset({"-n", "--adjustment"}),
    "time": frozenset({"-f", "-o", "--format", "--output"}),
    "timeout": frozenset({"-s", "-k", "--signal", "--kill-after"}),
    "exec": frozenset({"-a"}),
    "nohup": frozenset(),
    "command": frozenset(),
    "builtin": frozenset(),
}
_WRAPPER_LEADING_POSITIONALS = {"timeout": 1}  # `timeout DURATION cmd`
_XARGS_VALUE_OPTS = frozenset({"-I", "-n", "-L", "-P", "-d", "-s", "-E", "-a", "-J", "-R", "-S"})
_REDIR_OPS = frozenset({">", ">>", ">|", ">&", "&>", "&>>", "<>"})
_FD_DUP = re.compile(r"^(?:\d+|-)$")
_RAW_REDIR = re.compile(r"(?:&>>?|>[>|&]?|<>)\s*([^\s;&|()<>`]+)")
_MAX_DEPTH = 3  # recursion limit for bash -c / eval / $(...) / find -exec nesting; deeper ASKS
# find predicates that restrict WHICH files an unqualified `-delete` removes (a root holding governed paths then no
# longer proves a governed file is deleted: `find ~ -name '*.pyc' -delete`).
_FIND_NARROWING = frozenset({"-name", "-iname", "-path", "-ipath", "-wholename", "-iwholename", "-regex", "-iregex"})
_PERL_ARG_SWITCHES = frozenset("MmIxCdDeEFV")  # the rest of the bundle (or the next word) is the switch's argument

_PY_OPEN_LIT = re.compile(
    r"""\bopen\s*\(\s*(?P<q>['"])(?P<p>[^'"\n]+)(?P=q)\s*,\s*(?:mode\s*=\s*)?(?P<mq>['"])(?P<m>[^'"\n]*)(?P=mq)""")
_PY_PATH_LIT = re.compile(
    r"""\bPath\s*\(\s*(?P<q>['"])(?P<p>[^'"\n]+)(?P=q)\s*\)\s*\.\s*(?:write_text|write_bytes)\s*\(""")
_PY_WRITE_ANY = re.compile(
    r"""\bopen\s*\([^)]*,\s*(?:mode\s*=\s*)?['"][^'"]*[wax+][^'"]*['"]|\.\s*write_text\s*\(|\.\s*write_bytes\s*\(""")
_PY_LITERAL = re.compile(r"""(['"])(?P<s>[^'"\n]{1,400})\1""")


def _basename(tok: str) -> str:
    return os.path.basename(tok)


def _g(path: str, cwd: str | None) -> bool:
    return wg.is_gated(path, cwd)


def _g_tree(path: str, cwd: str | None) -> bool:
    """`path` is governed, is a directory INSIDE a governed tree (`rm -rf ~/.claude/agents`), or is a directory that
    holds governed paths (`rm -rf ~/.claude`, see `_holds_governed`)."""
    return _g(path, cwd) or _g(path.rstrip("/") + "/_tree", cwd) or _holds_governed(path, cwd)


# Governed locations that exist on every machine under $HOME (relative to $HOME): a delete of any ANCESTOR of one of
# these removes governed files. Only paths that are governed WHEREVER they sit are listed here as stubs below.
_HOME_GOVERNED = (".claude/CLAUDE.md", ".claude/settings.json", ".claude/agents/_x", ".claude/projects/_p/memory/_x",
                  ".claude/knowledge/_x_primer.md")
# Child stubs: `DIR/<stub>` is governed only when DIR is itself a `.claude`, `departments`, `agent_rules`-parent or
# `memory` directory -- a plain `build/` has none of these, so `rm -rf build` stays free.
# `projects/<p>/memory/_x` is deliberately NOT a stub: its glob matches at any depth under ~/.claude/projects, so it
# would flag transcripts and session directories (`rm -rf ~/.claude/projects/-p/<uuid>`). The projects tree is
# covered by `_HOME_GOVERNED` (ancestors) and `_is_project_dir_with_memory` (a project dir that has a memory/ dir).
_CHILD_STUBS = ("agents/_x", "rules/_x", "standards/_x", "oversight/_x", "settings.json", "agent_rules/_x")


def _is_project_dir_with_memory(cand: str, projects: list[str]) -> bool:
    """`cand` is a DIRECT child of ~/.claude/projects that holds a `memory/` directory on disk (never raises)."""
    try:
        parent = os.path.dirname(cand.rstrip("/")).lower()
        return parent in projects and os.path.isdir(os.path.join(cand, "memory"))
    except Exception:
        return False


def _holds_governed(path: str, cwd: str | None) -> bool:
    """`path` is a directory that CONTAINS governed paths by construction: an ancestor of the $HOME-level governed
    locations (`~/.claude`, `~/.claude/projects`, `~`, `/`), or a `.claude` / `departments` / `agent_rules` parent
    directory whose standard governed children sit under it. Containment by what happens to be on disk below some
    other directory (`rm -rf <repo>`) is NOT detected -- that is a stated residual hole."""
    if not path or any(c in path for c in "*?"):
        return False
    h = wg.home().rstrip("/")
    projects = [c.lower() for c in wg.resolve(os.path.join(h, ".claude", "projects"))]
    for cand in wg.resolve(path, cwd):
        if _is_project_dir_with_memory(cand, projects):
            return True
        base = cand.rstrip("/").lower() + "/"
        for rel in _HOME_GOVERNED:
            for probe in wg.resolve(os.path.join(h, rel)):
                if probe.lower().startswith(base):
                    return True
    return any(_g(os.path.join(path, stub), cwd) for stub in _CHILD_STUBS)


# ---- shell lexing -----------------------------------------------------------------------------------------

def _prepare_for_segments(cmd: str) -> str:
    """Make `cmd` safe for `_lib._split_segments`, which is escape- and comment-unaware.

    - Unquoted backslash-escaped control characters (`\\;` `\\(` `\\)` `\\&` `\\|`) become single-quoted literals:
      the splitter would cut `find . -exec cmd {} \\;` at the `;` and leave a segment ending in a lone backslash,
      which shlex rejects, so the whole `find` vanished from the argv checks.
    - A comment (an unquoted `#` at the start of a word, to end of line) is dropped: an apostrophe inside
      `# don't` would otherwise open a quote and swallow every later command.

    This function is only the gate's own view; the dispatcher (pretooluse_bash.main) also runs find_gated_write on the
    extra comment-stripped readings (_lib.extra_readings) and asks if any reading asks."""
    if "\\" not in cmd and "#" not in cmd:
        return cmd
    out: list[str] = []
    i, n, q = 0, len(cmd), None
    while i < n:
        c = cmd[i]
        if q:
            out.append(c)
            if c == "\\" and q == '"' and i + 1 < n:
                out.append(cmd[i + 1])
                i += 2
                continue
            if c == q:
                q = None
            i += 1
            continue
        if c in ("'", '"'):
            q = c
            out.append(c)
            i += 1
            continue
        if c == "\\" and i + 1 < n:
            nxt = cmd[i + 1]
            out.append("'" + nxt + "'" if nxt in ";()&|" else c + nxt)
            i += 2
            continue
        if c == "#" and (not out or out[-1][-1] in " \t\r\n;&|()`"):
            j = cmd.find("\n", i)
            i = n if j < 0 else j
            continue
        out.append(c)
        i += 1
    return "".join(out)


def _strip_heredocs(cmd: str) -> tuple[str, list[tuple[str, str, bool]]]:
    """(`cmd` with every heredoc BODY removed, [(delimiter, body, quoted_delimiter)]).

    The opener line stays, and so does a bare delimiter line in place of the body, so the result is still a
    well-formed (empty-body) heredoc: a segmenter that sees `<<'EOF'` must find its terminator, or it would swallow
    the statements that FOLLOW the heredoc as its body."""
    if "<<" not in cmd:
        return cmd, []
    out: list[str] = []
    bodies: list[tuple[str, str, bool]] = []
    pending: list[tuple[str, bool, bool]] = []
    i, n, q = 0, len(cmd), None
    while i < n:
        c = cmd[i]
        if q:
            out.append(c)
            if c == "\\" and q == '"' and i + 1 < n:
                out.append(cmd[i + 1])
                i += 2
                continue
            if c == q:
                q = None
            i += 1
            continue
        if c == "\\" and i + 1 < n:
            out.append(cmd[i:i + 2])
            i += 2
            continue
        if c in ("'", '"'):
            q = c
            out.append(c)
            i += 1
            continue
        if cmd.startswith("<<", i) and not cmd.startswith("<<<", i) and not (i > 0 and cmd[i - 1] == "<"):
            m = _lib._HEREDOC_OPEN_RE.match(cmd, i)
            if m:
                pending.append((m.group(2) or m.group(3), m.group(0).startswith("<<-"), m.group(2) is not None))
                out.append(m.group(0))
                i = m.end()
                continue
        if c == "\n" and pending:
            out.append("\n")
            i += 1
            for delim, tab_strip, literal in pending:
                body: list[str] = []
                while i < n:
                    le = cmd.find("\n", i)
                    le = n if le < 0 else le
                    line = cmd[i:le]
                    i = le + 1 if le < n else n
                    if line.strip("\t" if tab_strip else "") == delim:
                        break
                    body.append(line)
                bodies.append((delim, "\n".join(body), literal))
                out.append(delim + "\n")
            pending = []
            continue
        out.append(c)
        i += 1
    return "".join(out), bodies


def _lex(text: str):
    """Quote-aware lexer for the redirect scan.

    Returns [("w", word) | ("op", redirect-operator) | ("sep", control-char) | ("in", "<")...] with words
    DEQUOTED, or None when quoting is unbalanced. Operators are recognised only OUTSIDE quotes and escapes.
    """
    out: list[tuple[str, str]] = []
    buf: list[str] = []
    started = False
    i, n = 0, len(text)

    def flush() -> None:
        nonlocal started
        if started:
            out.append(("w", "".join(buf)))
            buf.clear()
            started = False

    while i < n:
        c = text[i]
        if c in " \t\r":
            flush()
            i += 1
        elif c == "\n":
            flush()
            out.append(("sep", "\n"))
            i += 1
        elif not started and c == "#":  # a comment runs to end of line (a mid-word `#` is an ordinary character)
            j = text.find("\n", i)
            i = n if j < 0 else j
        elif c == "\\":
            if i + 1 < n:
                if text[i + 1] != "\n":  # backslash-newline is a line continuation: it vanishes
                    buf.append(text[i + 1])
                    started = True
                i += 2
            else:
                i += 1
        elif c == "'":
            j = text.find("'", i + 1)
            if j < 0:
                return None
            buf.append(text[i + 1:j])
            started = True
            i = j + 1
        elif c == '"':
            j, piece = i + 1, []
            while j < n and text[j] != '"':
                if text[j] == "\\" and j + 1 < n and text[j + 1] in '"\\$`\n':
                    if text[j + 1] != "\n":
                        piece.append(text[j + 1])
                    j += 2
                else:
                    piece.append(text[j])
                    j += 1
            if j >= n:
                return None
            buf.append("".join(piece))
            started = True
            i = j + 1
        elif c == ">":
            flush()
            two = text[i:i + 2]
            op = two if two in (">>", ">|", ">&") else ">"
            out.append(("op", op))
            i += len(op)
        elif c == "&" and text.startswith("&>", i):
            flush()
            op = "&>>" if text.startswith("&>>", i) else "&>"
            out.append(("op", op))
            i += len(op)
        elif c == "<":
            flush()
            if text.startswith("<>", i):
                out.append(("op", "<>"))
                i += 2
            else:
                out.append(("in", "<"))
                i += 1
        elif c in ";&|()`":
            flush()
            out.append(("sep", c))
            i += 1
        else:
            buf.append(c)
            started = True
            i += 1
    flush()
    return out


def _close_paren(text: str, start: int) -> int:
    """Index of the `)` closing the `$(` whose body starts at `start`, or -1. Parentheses inside quotes are skipped."""
    depth, q, i, n = 1, None, start, len(text)
    while i < n:
        c = text[i]
        if q:
            if c == "\\" and q == '"':
                i += 1
            elif c == q:
                q = None
        elif c == "\\":
            i += 1
        elif c in ("'", '"'):
            q = c
        elif c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return -1


def _substitutions(text: str, shell_quotes: bool = True) -> list[str]:
    """Bodies of every `$(...)` / backtick command substitution in `text`, wherever the shell would run it: unquoted
    AND inside double quotes (the lexer keeps a double-quoted word whole, so `echo "$(rm F)"` hid `rm F`). Single
    quotes make the text literal. `shell_quotes=False` is for a heredoc body, where quote characters mean nothing
    and substitutions run anyway. `$((...))` arithmetic is not a command."""
    out: list[str] = []
    q, i, n = None, 0, len(text)
    while i < n:
        c = text[i]
        if q == "'":  # inside single quotes a backslash is an ordinary character (`'a\\'` closes at the second quote)
            q = None if c == "'" else q
            i += 1
            continue
        if c == "\\":
            i += 2
            continue
        if shell_quotes and c == "'" and q is None:
            q = "'"
        elif shell_quotes and c == '"':
            q = None if q == '"' else '"'
        elif c == "$" and text.startswith("$(", i) and not text.startswith("$((", i):
            j = _close_paren(text, i + 2)
            if j < 0:
                out.append(text[i + 2:])
                break
            out.append(text[i + 2:j])
            i = j
        elif c == "`":
            j = i + 1
            while j < n and text[j] != "`":
                j += 2 if text[j] == "\\" else 1
            out.append(text[i + 1:j])
            i = j
        i += 1
    return out


def _cd_target(words: list[str]) -> str | None:
    w = _unwrap(list(words))
    if not w or _basename(w[0]) not in ("cd", "pushd"):
        return None
    for a in w[1:]:
        if a == "--" or (a.startswith("-") and a != "-"):
            continue
        return a
    return None


def _next_cwd(words: list[str], cur: str | None) -> str | None:
    """The directory later commands run in after `words` (a finished simple command) executed."""
    t = _cd_target(words)
    if not t or t == "-" or "$" in t or "`" in t:
        return cur  # not a `cd`, or a target only known at run time
    c = wg.resolve(t, cur)
    return c[0] if c else cur


def _redirect_hit(text: str, cwd: str | None) -> str | None:
    """A redirect in `text` (heredoc bodies already removed) whose target is a governed path."""
    toks = _lex(text)
    if toks is None:  # unbalanced quoting: crude raw scan; over-asks rather than misses
        for m in _RAW_REDIR.finditer(text):
            t = m.group(1).strip("'\"")
            if t and not _FD_DUP.match(t) and _g(t, cwd):
                return f"redirect into gated path {t} (unparseable quoting)"
        return None
    cur = cwd
    words: list[str] = []
    i = 0
    while i < len(toks):
        kind, val = toks[i]
        if kind == "sep":
            cur = _next_cwd(words, cur)
            words = []
        elif kind == "op":
            nxt = toks[i + 1] if i + 1 < len(toks) else None
            if nxt and nxt[0] == "w":
                i += 1  # the target is not a command word
                t = nxt[1]
                if t and not (val == ">&" and _FD_DUP.match(t)) and _g(t, cur):
                    return f"redirect into gated path {t}"
        elif kind == "w":
            words.append(val)
        i += 1
    return None


# ---- argv helpers -----------------------------------------------------------------------------------------

def _unwrap(tokens: list[str]) -> list[str]:
    """Drop control words, ENV=val prefixes and wrapper commands (with their option values)."""
    for _ in range(8):
        while tokens and tokens[0] in _CONTROL:
            tokens = tokens[1:]
        tokens = _lib._strip_prefix(tokens)
        w = _basename(tokens[0]) if tokens else ""
        if w in _WRAPPERS:
            valopts = _WRAPPERS[w]
            rest = tokens[1:]
            while rest and rest[0] != "-" and rest[0].startswith("-"):
                opt = rest[0]
                rest = rest[1:]
                if opt == "--":
                    break
                if opt in valopts and rest:
                    rest = rest[1:]
            tokens = rest[_WRAPPER_LEADING_POSITIONALS.get(w, 0):]
            continue
        break
    return tokens


def _positional(args: list[str]) -> list[str]:
    """Non-flag args (everything after a literal `--` is positional)."""
    out, rest = [], False
    for a in args:
        if rest:
            out.append(a)
        elif a == "--":
            rest = True
        elif not a.startswith("-") or a == "-":
            out.append(a)
    return out


def _cp_like_targets(prog: str, args: list[str], cwd: str | None = None) -> list[str]:
    tdir = None
    rest: list[str] = []
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--":
            rest.extend(args[i + 1:])
            break
        if a in ("-t", "--target-directory") and i + 1 < len(args):
            tdir = args[i + 1]
            i += 2
            continue
        if a.startswith("--target-directory="):
            tdir = a.split("=", 1)[1]
        elif a.startswith("-") and not a.startswith("--") and len(a) > 2 and a[1:].isalpha() and a[-1] == "t" and i + 1 < len(args):
            tdir = args[i + 1]  # bundled `-rt DIR`
            i += 2
            continue
        elif a.startswith("-t") and len(a) > 2 and not a.startswith("--"):
            tdir = a[2:]  # attached `-tDIR`
        elif a.startswith("-") and a != "-":
            pass
        else:
            rest.append(a)
        i += 1
    pos = rest
    if not pos:
        return []
    srcs, dest = (pos, tdir) if tdir else (pos[:-1], pos[-1])
    if dest is None:
        return []
    out = [dest]
    # A directory destination receives each source under its own basename (`cp x ~/.claude/agents/`).
    is_dir = (bool(tdir) or dest.endswith(("/", "/.", "/..")) or dest in (".", "..")
              or any(os.path.isdir(c) for c in wg.resolve(dest, cwd)[:1]))
    if is_dir:
        for s in srcs:
            out.append(os.path.join(dest, _basename(s.rstrip("/")) or "x"))
    if prog == "mv":
        for s in srcs:  # moving a gated file (or a directory of them) away is a write to it
            out.extend((s, s.rstrip("/") + "/_tree"))
    return out


def _truncate_operands(args: list[str]) -> list[str]:
    out, i = [], 0
    while i < len(args):
        a = args[i]
        if a in ("-s", "--size", "-r", "--reference"):
            i += 2  # option value (a --reference file is only read)
            continue
        if a == "--":
            out.extend(args[i + 1:])
            break
        if not a.startswith("-") or a == "-":
            out.append(a)
        i += 1
    return out


def _sed_inplace_targets(args: list[str]) -> list[str] | None:
    flags = [a for a in args if a.startswith("-") and a != "--"]
    inplace = any(a == "--in-place" or a.startswith("--in-place=") or (not a.startswith("--") and "i" in a[1:] and not a.startswith("-e")
                                                                      and not a.startswith("-f")) for a in flags)
    if not inplace:
        return None
    pos, i, script_flag = [], 0, False
    while i < len(args):
        a = args[i]
        if a == "--":
            pos.extend(args[i + 1:])
            break
        if a in ("-e", "-E", "-f", "--expression", "--file"):
            script_flag = True
            i += 2
            continue
        if a.startswith("-") and a != "-":
            if a.startswith("--expression=") or a.startswith("--file="):
                script_flag = True
            i += 1
            continue
        pos.append(a)
        i += 1
    if not script_flag and pos:
        pos = pos[1:]  # first positional is the script
    return pos


def _perl_inplace_targets(args: list[str]) -> list[str] | None:
    """File operands of `perl -i...`; None when no in-place switch is present. Switch bundles are walked char by
    char so `-Mstrict` / `-I lib` (switches that swallow their argument) are not mistaken for `-i`."""
    i, inplace, has_e = 0, False, False
    while i < len(args):
        a = args[i]
        if a == "--":
            i += 1
            break
        if a.startswith("--"):
            inplace = inplace or a.startswith("--in-place")
            i += 1
            continue
        if not a.startswith("-") or a == "-":
            break
        bundle = a[1:]
        i += 1
        for k, ch in enumerate(bundle):
            if ch == "i":
                inplace = True
                break  # the rest of the bundle is the backup extension
            if ch in _PERL_ARG_SWITCHES:
                has_e = has_e or ch in "eE"
                if k == len(bundle) - 1:
                    i += 1  # its argument is the next word
                break
    if not inplace:
        return None
    ops = args[i:]
    return ops if has_e else ops[1:]  # without -e the first operand is the script file


def _inplace_targets(prog: str, args: list[str]) -> list[str] | None:
    return _sed_inplace_targets(args) if prog in ("sed", "gsed") else _perl_inplace_targets(args)


def _git_parts(args: list[str], cwd: str | None) -> tuple[str | None, str, list[str]]:
    """(cwd after `-C`, subcommand, its args) of a git argv."""
    i, c = 0, cwd
    while i < len(args):
        a = args[i]
        if a == "-C" and i + 1 < len(args):
            r = wg.resolve(args[i + 1], c)
            c = r[0] if r else c
            i += 2
        elif a in ("-c", "--git-dir", "--work-tree", "--namespace", "--exec-path") and i + 1 < len(args):
            i += 2
        elif a.startswith("-"):
            i += 1
        else:
            return c, a, args[i + 1:]
    return c, "", []


def _shell_script(args: list[str]) -> str | None:
    """The script word of `bash -c 'script'` / `bash -lc 'script'` / `bash -e -c ...`; None when there is no -c."""
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--":
            return None
        if a in ("-o", "+o", "-O", "+O"):
            i += 2
            continue
        if a.startswith("-") and not a.startswith("--"):
            if "c" in a[1:]:
                return args[i + 1] if i + 1 < len(args) else None
            i += 1
            continue
        if a.startswith("--"):
            i += 1
            continue
        return None  # first non-option word is a script FILE
    return None


def _take_heredocs(tokens: list[str], heredocs: dict[str, list[str]]) -> list[str]:
    """Bodies of the heredocs opened by `<<DELIM` tokens of this segment (consumed in order)."""
    out = []
    for k, t in enumerate(tokens):
        if t.startswith("<<<") or not t.startswith("<<"):
            continue
        delim = t[2:].lstrip("-")
        if not delim and k + 1 < len(tokens):
            delim = tokens[k + 1]
        if delim and heredocs.get(delim):
            out.append(heredocs[delim].pop(0))
    return out


# ---- python -----------------------------------------------------------------------------------------------

def _python_command(args: list[str]) -> tuple[str | None, list[str]]:
    """(script file or None, program texts given with -c) of a python argv; `-m module` has neither."""
    i = 0
    while i < len(args):
        a = args[i]
        if a == "-c" or (a.startswith("-") and not a.startswith("--") and len(a) > 2 and a[1:].isalpha() and a.endswith("c")):
            return None, ([args[i + 1]] if i + 1 < len(args) else [])
        if a == "-m":
            return None, []  # module: its code is not in the command
        if a in ("-W", "-X") and i + 1 < len(args):
            i += 2
            continue
        if a == "-":
            return "-", []
        if a.startswith("-"):
            i += 1
            continue
        return a, []
    return None, []


def _python_hits(text: str, cwd: str | None) -> str | None:
    """A governed write in a python PROGRAM (not the shell around it)."""
    literal_writes = 0
    for m in _PY_OPEN_LIT.finditer(text):
        if re.search(r"[wax+]", m.group("m")):
            literal_writes += 1
            if _g(m.group("p"), cwd):
                return f"python script writes gated path {m.group('p')}"
    for m in _PY_PATH_LIT.finditer(text):
        literal_writes += 1
        if _g(m.group("p"), cwd):
            return f"python script writes gated path {m.group('p')}"
    if len(_PY_WRITE_ANY.findall(text)) > literal_writes:
        # A write call whose target is not a literal: any governed string in the program may be it.
        for m in _PY_LITERAL.finditer(text):
            lit = m.group("s").strip()
            if lit and ("/" in lit or lit in ("CLAUDE.md", "SKILL.md", "MEMORY.md") or lit.endswith(".mdc")) and _g(lit, cwd):
                return f"python script writes gated path {lit}"
    return None


_REPIN_FLAG = "--repin-playwright-toolset"


def _sync_rules_hit(script: str, args: list[str], cwd: str | None) -> str | None:
    """sync_agent_rules.py rewrites agent rule files, except the runtime's own copy for its read-only modes.

    Two reasons to ask, in this order:
    1. `--repin-playwright-toolset` (any copy): writes knowledge/playwright_toolset_pin.json, a path in
       write_gate_paths.json, so it asks like any other write to a gated file. The script's own file write
       is invisible to this gate once it runs; the flag on the command line is the only place to see it.
    2. any run of a REPO copy (not under ~/.claude/hooks/) other than `--check` / `-h` / `--help`: that copy
       rewrites agent rule files. The runtime's own copy in its other modes reads and logs only.
    """
    if any(a == _REPIN_FLAG or a.startswith(_REPIN_FLAG + "=") for a in args):
        return "sync_agent_rules.py --repin-playwright-toolset writes the gated playwright toolset pin"
    if any(a in ("--check", "-h", "--help") for a in args):
        return None
    runtime = {os.path.normpath(os.path.join(wg.home(), ".claude", "hooks"))}
    runtime.add(os.path.realpath(next(iter(runtime))))
    cands = wg.resolve(script, cwd)
    if cands and all(any(c.startswith(r + os.sep) for r in runtime) for c in cands):
        return None
    return "sync_agent_rules.py run (rewrites agent rule files) without --check"


# ---- the checks -------------------------------------------------------------------------------------------

def _find_hit(args: list[str], cwd: str | None, depth: int) -> str | None:
    i = 0
    while i < len(args) and (args[i] in ("-H", "-L", "-P", "-E", "-X", "-d", "-s", "-x") or re.fullmatch(r"-O\d", args[i])):
        i += 1  # leading global options come BEFORE the roots
    if i + 1 < len(args) and args[i] == "-D":
        i += 2
    roots = []
    while i < len(args) and not (args[i].startswith("-") or args[i] in ("(", ")", "!", ",")):
        roots.append(args[i])
        i += 1
    roots = roots or ["."]
    names = [re.sub(r"[\[\]]", "", re.sub(r"[*?]", "_find_", args[j + 1])) for j in range(i, len(args) - 1)
             if args[j] in ("-name", "-iname")]
    subs = ["", "_find_hit"] + names

    def under(root: str, sub: str) -> str:
        return os.path.join(root, sub) if sub else root

    j = i
    while j < len(args):
        a = args[j]
        if a == "-delete":
            narrowed = any(x in _FIND_NARROWING for x in args)
            for r in roots:
                if not narrowed and _holds_governed(r, cwd):
                    return f"find -delete under a root holding gated paths {r}"
                for s in subs:
                    if _g(under(r, s), cwd):
                        return f"find -delete under gated path {r}"
        elif a in ("-exec", "-execdir", "-ok", "-okdir"):
            cmd, k = [], j + 1
            while k < len(args) and args[k] not in (";", "+"):
                cmd.append(args[k])
                k += 1
            for r in roots:
                for s in subs:
                    sub = under(r, s)
                    argv = _unwrap([x.replace("{}", sub) for x in cmd])
                    if argv:
                        hit = _check_tokens(argv, cwd, depth + 1, {})
                        if hit:
                            return f"find -exec: {hit}"
            j = k
        j += 1
    return None


def _check_tokens(tokens: list[str], cwd: str | None, depth: int, heredocs: dict[str, list[str]]) -> str | None:
    """Reason for ONE simple command (argv, already unwrapped), or None."""
    if not tokens:
        return None
    prog = _basename(tokens[0])
    args = tokens[1:]
    if prog in _SHELLS:
        script = _shell_script(args)
        if script is not None:
            return find_gated_write(script, cwd, depth + 1)
        for body in _take_heredocs(tokens, heredocs):  # `bash <<'EOF' ... EOF`
            hit = find_gated_write(body, cwd, depth + 1)
            if hit:
                return hit
        return None
    if prog == "eval":
        return find_gated_write(" ".join(args), cwd, depth + 1) if args else None
    if prog == "xargs":
        rest = args
        while rest and rest[0] != "-" and rest[0].startswith("-"):
            opt = rest[0]
            rest = rest[1:]
            if opt == "--":
                break
            if opt in _XARGS_VALUE_OPTS and rest:
                rest = rest[1:]
        return _check_tokens(_unwrap(rest), cwd, depth + 1, {}) if rest else None
    if prog == "find":
        return _find_hit(args, cwd, depth)
    if prog.startswith("python"):
        script, programs = _python_command(args)
        if script and script != "-" and _basename(script) == "sync_agent_rules.py":
            return _sync_rules_hit(script, args, cwd)
        if script is None and not programs:
            programs = _take_heredocs(tokens, heredocs)  # program on stdin via heredoc
        elif script == "-":
            programs = _take_heredocs(tokens, heredocs)
        for text in programs:
            hit = _python_hits(text, cwd)
            if hit:
                return hit
        return None
    if prog == "sync_agent_rules.py":
        return _sync_rules_hit(tokens[0], args, cwd)
    if prog == "tee":
        for t in _positional(args):
            if _g(t, cwd):
                return f"tee into gated path {t}"
    elif prog in ("cp", "mv", "install", "ln"):
        for t in _cp_like_targets(prog, args, cwd):
            if _g(t, cwd):
                return f"{prog} touching gated path {t}"
    elif prog in ("rm", "unlink"):
        for t in _positional(args):
            if _g_tree(t, cwd):
                return f"{prog} deleting gated path {t}"
    elif prog == "truncate":
        for t in _truncate_operands(args):
            if _g(t, cwd):
                return f"truncate on gated path {t}"
    elif prog in ("sed", "gsed", "perl"):
        for t in _inplace_targets(prog, args) or []:
            if _g(t, cwd):
                return f"{prog} -i on gated path {t}"
    elif prog == "dd":
        for a in args:
            if a.startswith("of=") and _g(a[3:], cwd):
                return f"dd of= gated path {a[3:]}"
    elif prog == "git":
        gcwd, sub, sargs = _git_parts(args, cwd)
        if sub == "rm" and "--cached" not in sargs:
            for t in _positional(sargs):
                if _g_tree(t, gcwd):
                    return f"git rm deleting gated path {t}"
        elif sub == "mv":
            for t in _cp_like_targets("mv", sargs, gcwd):
                if _g(t, gcwd):
                    return f"git mv touching gated path {t}"
    return None


def find_gated_write(command: str, cwd: str | None = None, _depth: int = 0) -> str | None:
    """Reason string if any part of `command` writes a gated path, else None."""
    if not command:
        return None
    try:
        wg.load_patterns()
    except Exception:
        return None
    if _depth > _MAX_DEPTH:  # cannot be inspected: ask rather than allow what was not looked at
        return f"command nested more than {_MAX_DEPTH} levels deep (bash -c / eval / $(...)); not inspected"
    stripped, bodies = _strip_heredocs(command)
    hit = _redirect_hit(stripped, cwd)
    if hit:
        return hit
    for sub in _substitutions(stripped):
        hit = find_gated_write(sub, cwd, _depth + 1)
        if hit:
            return hit
    heredocs: dict[str, list[str]] = {}
    for delim, body, literal in bodies:
        heredocs.setdefault(delim, []).append(body)
        if not literal:  # an unquoted-delimiter body still runs `$(...)` / backtick substitutions
            for sub in _substitutions(body, shell_quotes=False):
                hit = find_gated_write(sub, cwd, _depth + 1)
                if hit:
                    return hit
    cur = cwd
    # Segment the heredoc-free text: bodies were handled above (python programs, `$(...)` substitutions), and a
    # body line must not be mistaken for a command of its own.
    for seg in _lib._split_segments(_prepare_for_segments(stripped)):
        tokens = _lib._tokenize(seg)
        if tokens is None:
            continue  # unbalanced quoting in this segment: the redirect scan above already had its raw fallback
        tokens = _unwrap(tokens)
        if not tokens:
            continue
        hit = _check_tokens(tokens, cur, _depth, heredocs)
        if hit:
            return hit
        cur = _next_cwd(tokens, cur)
    return None


def message_for(reason: str) -> str:
    return (f"{HOOK_NAME}: {reason}. Memory, CLAUDE.md, agent/rule/standards docs, skills, primers and settings "
            "change fleet behavior; the operator approves each write (plan P6). Approve only if this exact write was requested.")


def main() -> int:
    if not wg.active():
        return 0
    try:
        ev = _lib.read_event()
        if _lib.tool_name(ev) != "Bash":
            return 0
        command = _lib.bash_command(ev)
        cwd = ev.get("cwd") if isinstance(ev.get("cwd"), str) else None
        reason = find_gated_write(command, cwd)
        if reason:
            _lib.log(HOOK_NAME, "ask", reason=reason, command=command[:500])
            _lib.emit_pretooluse_ask(message_for(reason))
    except Exception:
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
