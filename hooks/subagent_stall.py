#!/usr/bin/env python3
"""Subagent stall detector (#nnnn item 4).

A background subagent whose tool call never returns waits forever and reports nothing: a
permission prompt has no human to answer it inside a subagent, and a hung command looks the same.
On 2026-10-22 a dozen agents across sessions sat for up to an hour that way.

This module scans subagent transcripts (``~/.claude/projects/<project>/<session>/subagents/
agent-<id>.jsonl`` and the workflow agents under ``subagents/workflows/<run>/``) and flags an
agent when BOTH hold:

* its latest model turn holds a ``tool_use`` with no matching ``tool_result`` (a call in flight), and
* the transcript has not been written for at least ``idle_s`` seconds (default 15 minutes).

Foreground and background subagents are not told apart: a foreground one idle that long on a
call is waiting on its user, and is reported too.

When a pending call matches a ``permissions.ask`` rule, the row's reason names the rule. Rules are
merged from the user layer (``~/.claude/settings.json``) and the project layers the subagent ran
under: the nearest ``.claude/settings.json`` and ``.claude/settings.local.json`` found walking up
from the transcript's last recorded ``cwd`` (home excluded, it is the user layer). An ask rule
prompts even in bypass mode, and nobody answers a prompt in a background
subagent (the cause of the 2026-10-22 ``rm -rf`` hangs, ``Bash(rm -rf:*)``).

A transcript older than ``max_age_s`` (default 6 hours) is skipped: an agent whose parent died
leaves a dangling call forever, and it is not worth re-reporting every poll.

Read-only and fail-open: an unreadable or malformed transcript or settings file is skipped, never
raised. Output never holds command arguments, values or env (they can hold secrets): a Bash call
is summarised as the program word of each subcommand, printed only when it is a shell keyword,
a command on PATH or an existing executable path (``?`` otherwise); a file tool's call as its
file's basename; any other call as nothing. The transcript path in each row leads to the call.

CLI: ``python3 subagent_stall.py [--idle-min N] [--max-age-hours H] [--json]`` exits 0 on any
scan result (2 only on a bad argument). ``agent_budget.py status`` carries the same list under
``stalled_subagents``.
"""

from __future__ import annotations

import fnmatch
import functools
import glob
import json
import os
import re
import shutil
import sys
import time

DEFAULT_IDLE_S = 15 * 60
DEFAULT_MAX_AGE_S = 6 * 3600
TAIL_BYTES = 256 * 1024
MAX_TAIL_BYTES = 4 * 1024 * 1024
PREVIEW_CHARS = 120

_GLOBS = (
    os.path.join("*", "*", "subagents", "agent-*.jsonl"),
    os.path.join("*", "*", "subagents", "workflows", "*", "agent-*.jsonl"),
)


def projects_dir() -> str:
    return os.path.join(os.path.expanduser("~"), ".claude", "projects")


def ask_rules(settings_path: str | None = None) -> list[tuple[str, str, str]]:
    """One settings file's ``permissions.ask`` rules as ``(kind, pattern, label)`` triples.

    kind is ``prefix`` (``Bash(rm -rf:*)``), ``glob`` (``Bash(rm -rf *)``), ``exact``
    (``Bash(git push)``) or ``tool`` (a bare tool name such as ``mcp__x__gmail_send``); label is
    the rule as settings spells it. [] on any fault.
    """
    path = settings_path or os.path.join(os.path.expanduser("~"), ".claude", "settings.json")
    try:
        with open(path, encoding="utf-8") as fh:
            rules = (json.load(fh).get("permissions") or {}).get("ask") or []
    except (OSError, ValueError, AttributeError):
        return []
    out = []
    for rule in rules if isinstance(rules, list) else []:
        rule = str(rule)
        m = re.fullmatch(r"Bash\((.+)\)", rule)
        if not m:
            if re.fullmatch(r"[A-Za-z0-9_\-]+", rule):
                out.append(("tool", rule, rule))
            continue
        body = m.group(1)
        if body.endswith(":*"):
            out.append(("prefix", body[:-2], rule))
        elif "*" in body:
            out.append(("glob", body, rule))
        else:
            out.append(("exact", body, rule))
    return out


def project_settings_paths(cwd: str | None) -> list[str]:
    """The project-layer settings files for a session run in ``cwd``: those in the nearest
    ``.claude/`` holding ``settings.json`` or ``settings.local.json``, walking up from ``cwd``. The
    home directory is skipped (its ``.claude/settings.json`` is the user layer). [] when none."""
    if not cwd or not os.path.isabs(cwd):
        return []
    home = os.path.realpath(os.path.expanduser("~"))
    d = os.path.realpath(cwd)
    while True:
        if d != home:
            found = [p for p in (os.path.join(d, ".claude", n) for n in ("settings.json", "settings.local.json")) if os.path.isfile(p)]
            if found:
                return found
        parent = os.path.dirname(d)
        if parent == d:
            return []
        d = parent


def merged_ask_rules(settings_path: str | None, cwd: str | None) -> list[tuple[str, str, str]]:
    """The user layer's ask rules (``settings_path`` overrides it) then each project layer's,
    duplicates dropped."""
    out, seen = [], set()
    for path in [settings_path] + project_settings_paths(cwd):
        for r in ask_rules(path):
            if r not in seen:
                seen.add(r)
                out.append(r)
    return out


def transcript_cwd(lines: list[str]) -> str | None:
    """The last ``cwd`` a transcript record carries, else None."""
    for line in reversed(lines):
        try:
            rec = json.loads(line)
        except (ValueError, TypeError):
            continue
        if isinstance(rec, dict) and isinstance(rec.get("cwd"), str):
            return rec["cwd"]
    return None


_OP_CHARS = ";&|()<>"
# Reserved words that lead a command without being it (``do rm -rf x``, ``time rm -rf x``).
_LEAD_WORDS = frozenset("do then else elif if while until { } ! time".split())
_ASSIGN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")


def _tokens(command: str) -> list[str]:
    """The shell words and operators of ``command``, with newline as the operator ``"\\n"``.

    Quote- and escape-aware: a quoted string (newlines included) is one word, a backslash-newline
    joins lines, ``$(`` and a backtick are operators, ``# ...`` comments and ``$((...))`` are
    skipped, and heredoc bodies (``<<TAG`` / ``<<-TAG``, not the
    ``<<<`` here-string) are dropped. An unclosed quote runs to the end as one word. Never raises.
    """
    s = command or ""
    n = len(s)
    toks: list[str] = []
    cur: list[str] = []
    word = False
    quote = None
    heredocs: list[str] = []
    want_tag = False
    i = 0

    def flush() -> None:
        nonlocal cur, word, want_tag
        if word:
            text = "".join(cur)
            toks.append(text)
            if want_tag:
                heredocs.append(text[1:] if text.startswith("-") else text)  # <<-TAG
                want_tag = False
        cur, word = [], False

    while i < n:
        c = s[i]
        if quote == "'":
            if c == "'":
                quote = None
            else:
                cur.append(c)
            i += 1
            continue
        if quote == '"':
            if c == '"':
                quote = None
            elif c == "\\" and i + 1 < n and s[i + 1] in '"\\$`\n':
                if s[i + 1] != "\n":
                    cur.append(s[i + 1])
                i += 1
            else:
                cur.append(c)
            i += 1
            continue
        if c == "\\":
            if i + 1 < n and s[i + 1] != "\n":
                cur.append(s[i + 1])
                word = True
            i += 2
            continue
        if c in "'\"":
            quote, word = c, True
            i += 1
            continue
        if c in " \t\r":
            flush()
            i += 1
            continue
        if c == "\n":
            flush()
            toks.append("\n")
            i += 1
            for tag in heredocs:  # drop each pending heredoc body through its closing tag line
                while i < n:
                    j = s.find("\n", i)
                    j = n if j < 0 else j
                    line, i = s[i:j], j + 1
                    if line.strip() == tag:
                        break
            heredocs = []
            continue
        if c == "#" and not word:  # a comment runs to the newline
            j = s.find("\n", i)
            i = n if j < 0 else j
            continue
        if s.startswith("$((", i):  # arithmetic: one opaque word, never a heredoc or a command
            j = s.find("))", i)
            i = n if j < 0 else j + 2
            cur.append("$((...))")
            word = True
            continue
        if (c == "$" and i + 1 < n and s[i + 1] == "(") or c == "`":
            flush()
            toks.append("$(")
            i += 1 if c == "`" else 2
            continue
        if c in _OP_CHARS:
            flush()
            j = i + 1
            if c not in "()":
                while j < n and s[j] in ";&|<>":
                    j += 1
            op = s[i:j]
            toks.append(op)
            want_tag = op == "<<"  # <<TAG and <<-TAG; <<< is a here-string
            i = j
            continue
        cur.append(c)
        word = True
        i += 1
    flush()
    return toks


def subcommands(command: str) -> list[list[str]]:
    """The word lists of each simple command in ``command`` (see ``_tokens``).

    Split on newlines, ``;`` ``&`` ``&&`` ``|`` ``||`` ``(`` ``)`` and ``$(``. Leading
    ``NAME=value`` words, redirection operators and their targets are dropped.
    """
    out: list[list[str]] = []
    cur: list[str] = []
    skip_next = False
    for tok in _tokens(command) + [";"]:
        is_op = tok == "\n" or tok == "$(" or (tok and set(tok) <= set(_OP_CHARS))
        if is_op and not set(tok) & set("<>"):
            while cur and (_ASSIGN.match(cur[0]) or cur[0] in _LEAD_WORDS):
                cur.pop(0)
            if cur:
                out.append(cur)
            cur, skip_next = [], False
        elif is_op:  # a redirection: drop it, its target word and a leading fd number (2>&1)
            if cur and cur[-1].isdigit():
                cur.pop()
            skip_next = True
        elif skip_next:
            skip_next = False
        else:
            cur.append(tok)
    return out


def ask_rule_hit(tool: str, command: str, rules: list[tuple[str, str, str]]) -> str | None:
    """The first ask rule (as settings spells it) the call matches, else None."""
    for kind, pattern, label in rules:
        if kind == "tool" and tool == pattern:
            return label
    if tool != "Bash":
        return None
    for words in subcommands(command):
        joined = " ".join(words)
        for kind, pattern, label in rules:
            want = pattern.split()
            if kind == "prefix" and words[: len(want)] == want:
                return label
            if kind == "exact" and words == want:
                return label
            if kind == "glob" and fnmatch.fnmatchcase(joined, pattern):
                return label
    return None


def _read_tail(path: str, nbytes: int = TAIL_BYTES) -> list[str]:
    """The complete JSONL lines in the last ``nbytes`` of ``path`` (a cut first line is dropped).

    A tail holding no complete line (one record larger than ``nbytes``) is re-read at
    ``MAX_TAIL_BYTES`` so a stall on a large call is still seen.
    """
    while True:
        with open(path, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            start = max(0, size - nbytes)
            fh.seek(start)
            data = fh.read()
        lines = data.decode("utf-8", errors="replace").splitlines()
        if start > 0 and lines:
            lines = lines[1:]
        if lines or start == 0 or nbytes >= MAX_TAIL_BYTES:
            return lines
        nbytes = MAX_TAIL_BYTES


def pending_tool_uses(lines: list[str]) -> list[dict]:
    """The ``tool_use`` blocks in ``lines`` that no later ``tool_result`` answers, in order.

    A call left unanswered by an earlier model turn (a later ``assistant`` record has a different
    ``message.id``) is an orphan and is dropped: only the latest turn's calls can be in flight.

    Only ``assistant`` and ``user`` records count: ``api-request-blob`` records replay earlier
    ``tool_use`` blocks without their results and would read as calls in flight.
    """
    pending: dict[str, dict] = {}
    for line in lines:
        try:
            rec = json.loads(line)
        except (ValueError, TypeError):
            continue
        if not isinstance(rec, dict) or rec.get("type") not in ("assistant", "user"):
            continue
        msg = rec.get("message") or {}
        content = msg.get("content") if isinstance(msg, dict) else None
        if not isinstance(content, list):
            continue
        mid = msg.get("id")
        if rec["type"] == "assistant" and mid:
            # a later model turn means calls of an earlier turn left unanswered are orphans, not in flight
            for key in [k for k, v in pending.items() if v["mid"] and v["mid"] != mid]:
                del pending[key]
        for block in content:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "tool_use" and block.get("id"):
                pending[block["id"]] = {"block": block, "timestamp": rec.get("timestamp"), "mid": mid}
            elif "tool_result" == block.get("type"):
                pending.pop(block.get("tool_use_id"), None)
    return list(pending.values())


def _input(block: dict) -> dict:
    return block.get("input") if isinstance(block.get("input"), dict) else {}


_SHELL_WORDS = frozenset(
    "if then else elif fi for while until do done case esac function select in time { } [ [[ ! "
    ". : alias bg break builtin cd command continue declare echo eval exec exit export false fg "
    "getopts hash jobs kill let local popd printf pushd pwd read readonly return set shift source "
    "test trap true type typeset ulimit umask unalias unset wait".split()
)
_PROGRAM = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.+\-]{0,39}")


@functools.lru_cache(maxsize=1024)
def _program_name(word: str) -> str:
    """``word`` when it is plainly a program, else ``?``: a shell keyword or builtin, a command
    name ``shutil.which`` resolves, or the basename of an existing executable path. Allowlist,
    not denylist, so a construct the tokenizer misreads can never print payload text."""
    if word in _SHELL_WORDS:
        return word
    if _PROGRAM.fullmatch(word) and shutil.which(word):
        return word
    if word.startswith(("/", "~/")):
        path = os.path.expanduser(word)
        base = os.path.basename(path)
        if _PROGRAM.fullmatch(base) and os.path.isfile(path) and os.access(path, os.X_OK):
            return base
    return "?"


_FILE_TOOLS = frozenset({"Read", "Edit", "Write", "NotebookEdit", "Grep", "Glob"})


def _summary(tool: str, inp: dict) -> str:
    """A log-safe summary of a call: each Bash subcommand's program word through
    ``_program_name``, the file's basename for a file tool, else empty. Never arguments, values
    or env."""
    if tool == "Bash":
        text = " ; ".join(_program_name(w[0]) for w in subcommands(str(inp.get("command") or "")))
    elif tool in _FILE_TOOLS:
        text = os.path.basename(str(inp.get("file_path") or inp.get("notebook_path") or inp.get("path") or ""))[:80]
    else:
        text = ""
    return text[:PREVIEW_CHARS] + ("..." if len(text) > PREVIEW_CHARS else "")


def find_stalled(
    root: str | None = None,
    now: float | None = None,
    idle_s: int = DEFAULT_IDLE_S,
    max_age_s: int = DEFAULT_MAX_AGE_S,
    settings_path: str | None = None,
) -> list[dict]:
    """Every subagent under ``root`` with a call in flight and no transcript write for ``idle_s``.

    Sorted longest-idle first. Each row: session, agent_id, tool, programs (the log-safe summary
    of the reported call), idle_min, tool_use_at, transcript, and reason: the ``permissions.ask``
    rule a pending call matches (``ask_rule:Bash(rm -rf:*)``; that call is the one reported), else
    None (unknown cause; the last pending call is reported).
    """
    root = projects_dir() if root is None else root
    now = time.time() if now is None else now
    rules_by_cwd: dict[str | None, list[tuple[str, str, str]]] = {}
    rows = []
    paths = [p for g in _GLOBS for p in glob.glob(os.path.join(root, g))]
    for path in paths:
        try:
            idle = now - os.path.getmtime(path)
            if idle < idle_s or idle > max_age_s:
                continue
            lines = _read_tail(path)
        except OSError:
            continue
        pend = pending_tool_uses(lines)
        if not pend:
            continue
        cwd = transcript_cwd(lines)
        if cwd not in rules_by_cwd:
            rules_by_cwd[cwd] = merged_ask_rules(settings_path, cwd)
        rules = rules_by_cwd[cwd]
        chosen, hit = pend[-1], None
        for item in pend:
            b = item["block"]
            hit = ask_rule_hit(str(b.get("name") or ""), str(_input(b).get("command") or ""), rules)
            if hit:
                chosen = item
                break
        block = chosen["block"]
        tool = str(block.get("name") or "?")
        rel = os.path.relpath(path, root).split(os.sep)
        rows.append(
            {
                "session": rel[1] if len(rel) > 1 else "?",
                "agent_id": os.path.basename(path)[len("agent-") : -len(".jsonl")],
                "tool": tool,
                "programs": _summary(tool, _input(block)),
                "idle_min": int(idle // 60),
                "tool_use_at": chosen.get("timestamp"),
                "transcript": path,
                "reason": f"ask_rule:{hit}" if hit else None,
            }
        )
    rows.sort(key=lambda r: -r["idle_min"])
    return rows


def main(argv: list[str] | None = None, out=None) -> int:
    import argparse

    out = sys.stdout if out is None else out
    ap = argparse.ArgumentParser(description="Flag background subagents stuck on a tool call.")
    ap.add_argument("--idle-min", type=float, default=DEFAULT_IDLE_S / 60)
    ap.add_argument("--max-age-hours", type=float, default=DEFAULT_MAX_AGE_S / 3600)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--root", default=None, help=argparse.SUPPRESS)
    ap.add_argument("--settings", default=None, help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    try:
        rows = find_stalled(
            args.root,
            idle_s=int(args.idle_min * 60),
            max_age_s=int(args.max_age_hours * 3600),
            settings_path=args.settings,
        )
    except Exception as exc:  # fail-open: a scan fault is reported, never raised
        print(f"subagent_stall: scan failed ({type(exc).__name__})", file=out)
        return 0
    if args.json:
        print(json.dumps(rows, indent=2), file=out)
        return 0
    if not rows:
        print("subagent_stall: no stalled subagents", file=out)
        return 0
    for r in rows:
        why = f" [stuck on a prompt: settings permissions.ask {r['reason'][len('ask_rule:'):]}]" if r["reason"] else ""
        print(
            f"STALLED {r['idle_min']}m session={r['session'][:8]} agent={r['agent_id']} "
            f"{r['tool']}: {r['programs']}{why}",
            file=out,
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
