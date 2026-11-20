"""Shared library for the Python hook system (~/.claude/hooks/).

All hook modules import from this file. It is deliberately small, dependency-free
(stdlib only), and 100%-testable. Every public function degrades OPEN: it never
raises out to a caller, because a crashing hook must never break the agent.

Ported faithfully from the proven bash implementations:
  * ~/.claude/scripts/git_guard.sh   — tokenizer, enforce resolver, deny emission
  * ~/.claude/scripts/review-gate.sh  — Stop block emission, enforce resolver
  * ~/.claude/scripts/agent_budget.sh — enforcement log path

SHARED LIB CONTRACT (see the spawning task):
  read_event() -> dict
  tool_name(ev) -> str
  bash_command(ev) -> str
  cwd(ev) -> str
  session_id(ev) -> str
  disabled() -> bool
  enforcing(cwd=None) -> bool
  emit_pretooluse_deny(msg) -> None
  emit_pretooluse_ask(msg) -> None
  emit_stop_block(reason) -> None
  log(hook, decision, **fields) -> None
  git_segments(command) -> list[list[str]]
  (+ enforcement path module constants)
"""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import sys
from datetime import datetime, timezone

# ---------------------------------------------------------------------------
# Enforcement paths — module constants (mirror the bash scripts exactly).
# ---------------------------------------------------------------------------

HOME = os.path.expanduser("~")
CLAUDE_DIR = os.path.join(HOME, ".claude")

# Global master-OFF is an env var (CSA_DISABLE_HOOKS); global-ON is a marker file.
GLOBAL_ENFORCE_FILE = os.path.join(CLAUDE_DIR, ".enforce")
# Per-project opt-in marker, found by walking up from cwd to the repo root.
PROJECT_ENFORCE_MARKER = os.path.join(".claude", ".csa-enforce")

# Structured decision log (JSONL, append-only).
ENFORCEMENT_DIR = os.path.join(CLAUDE_DIR, ".enforcement")
LOG_FILE = os.path.join(ENFORCEMENT_DIR, "log.jsonl")

# Review-gate state (used by the review-gate hook module, path lives here so all
# modules share one source of truth).
REVIEW_STATE_DIR = os.path.join(CLAUDE_DIR, ".review_state")
LAST_REVIEWED = os.path.join(REVIEW_STATE_DIR, "last_reviewed")
# Commit-authorship ledger (see commit_authors.py): maps (repo, sha) -> the
# session_id that committed it. While task_completion_gate.py was live
# (RETIRED 2026-08-20) this let its Stop gate scope its warn/block to the
# COMMITTING session only; that consumer is gone, the recording is kept.
# Lives alongside last_reviewed so both ledgers share REVIEW_STATE_DIR's
# admission.lock.
COMMIT_AUTHORS = os.path.join(REVIEW_STATE_DIR, "commit_authors")

# Agent-budget lease ledger.
AGENT_BUDGET_DIR = os.path.join(CLAUDE_DIR, ".agent_budget")

# File-claim ledger (path-scoped commit contest tracking; see file_claims.py).
FILE_CLAIMS_DIR = os.path.join(CLAUDE_DIR, ".file_claims")

# Churn ledger (per-path commit-thrash observation; see churn_tracker.py).
CHURN_DIR = os.path.join(CLAUDE_DIR, ".churn")


def _now() -> str:
    """UTC timestamp, matching the bash `date -u +%Y-%m-%dT%H:%M:%SZ`."""
    try:
        return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except Exception:  # pragma: no cover - clock failures are unreachable
        return "unknown"


# ---------------------------------------------------------------------------
# Event parsing — read_event never raises; returns {} on any error.
# ---------------------------------------------------------------------------


def read_event() -> dict:
    """Parse the hook JSON payload from stdin.

    Returns the decoded dict, or {} on ANY error (no stdin, garbage bytes,
    non-dict JSON, decode failure). Never raises — a broken payload must not
    crash the hook.
    """
    try:
        raw = sys.stdin.read()
    except Exception:
        return {}
    return _parse_event(raw)


def _parse_event(raw: str) -> dict:
    """Decode a raw JSON string into an event dict; {} on any failure.

    Split out from read_event() so tests can exercise the parser without
    monkeypatching stdin.
    """
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except Exception:
        return {}
    if not isinstance(data, dict):
        return {}
    return data


def tool_name(ev: dict) -> str:
    """The tool_name field ("Bash", "Task", ...), or "" if absent/non-str."""
    try:
        v = ev.get("tool_name", "")
    except Exception:
        return ""
    return v if isinstance(v, str) else ""


def tool_use_id(ev: dict) -> str:
    """The tool_use_id of this tool invocation, or "" if absent/non-str.

    This id is unique PER tool call and (per the Claude Code hook contract) is
    carried by both PreToolUse and PostToolUse/SubagentStop for the same call, so
    it is the correlation key an admission controller uses to pair a claim at
    spawn with a release at finish. Unique-per-invocation is essential: two
    concurrent sub-agents of the SAME type must not collapse onto one lease.
    """
    try:
        v = ev.get("tool_use_id", "")
    except Exception:
        return ""
    return v if isinstance(v, str) else ""


def bash_command(ev: dict) -> str:
    """The Bash tool's command string, or "" if absent/non-str.

    Mirrors git_guard.sh: reads d["tool_input"]["command"].
    """
    try:
        ti = ev.get("tool_input", {})
    except Exception:
        return ""
    if not isinstance(ti, dict):
        return ""
    v = ti.get("command", "")
    return v if isinstance(v, str) else ""


def session_id(ev: dict) -> str:
    """The session id from a hook payload, or "nosession" when absent/blank.

    Checks "session_id" then "sessionId" (both spellings appear across the
    Claude Code hook payload shapes), matching
    task_completion_gate._session_id's exact semantics (that RETIRED module's
    own version is a thin alias for this one, dormant but unchanged) so every
    caller agrees on exactly the same session identity. A sub-agent's payload
    carries the SAME session_id as its parent session (no separate identity),
    so commit_authors.py naturally attributes a sub-agent's commit to the
    parent session. Never raises: a non-string value or a `.get()` that
    raises both degrade to "nosession".
    """
    try:
        v = ev.get("session_id") or ev.get("sessionId") or ""
    except Exception:
        return "nosession"
    return v if isinstance(v, str) and v else "nosession"


def event_dir(ev: object) -> str | None:
    """The directory the payload EXPLICITLY names, or None when it names none.

    The single resolver behind :func:`cwd`: ``ev["cwd"]`` if truthy, else
    ``ev["project_dir"]``, and the chosen value counts only when it is a non-empty string.
    A truthy non-string ``cwd`` therefore wins the ``or`` and yields None (``project_dir`` is
    NOT then consulted), exactly as :func:`cwd` always behaved. Never raises.
    """
    try:
        v = ev.get("cwd") or ev.get("project_dir") or ""  # type: ignore[union-attr]
    except Exception:
        return None
    return v if isinstance(v, str) and v else None


def cwd(ev: dict) -> str:
    """The working directory the hook fired in.

    Prefers the payload's "cwd" then "project_dir" (matching review-gate.sh), via
    :func:`event_dir`, falling back to os.getcwd() when the payload names neither.
    """
    v = event_dir(ev)
    if v:
        return v
    try:
        return os.getcwd()
    except Exception:  # pragma: no cover - getcwd failing is unreachable
        return ""


def subagent_type(ev: dict) -> str:
    """The dispatched agent type from a ``Task`` hook payload, or "" when absent.

    Reads ``tool_input.subagent_type``, the SAME field
    ``agent_budget._gate_spend_row`` and ``model_pin_gate.decide`` already
    read (agent_budget.py:970, model_pin_gate.py:623-624) — defined in one
    place here so every caller agrees on exactly the same agent identity.

    PAYLOAD ASYMMETRY (telemetry plan §4.2 4a, round-3 R9): this field exists
    ONLY on a ``Task`` payload. A ``PreToolUse:Bash`` payload describes a
    shell command, not a dispatch, so it has no agent type at all and callers
    on that side must never fabricate one. Never raises: a non-dict
    ``tool_input``, a non-string value, or a ``.get()`` that raises all
    degrade to "".
    """
    try:
        ti = ev.get("tool_input", {})
    except Exception:
        return ""
    if not isinstance(ti, dict):
        return ""
    v = ti.get("subagent_type", "")
    return v if isinstance(v, str) else ""


# ---------------------------------------------------------------------------
# Enforcement resolution.
# ---------------------------------------------------------------------------


def disabled() -> bool:
    """True when the master OFF switch CSA_DISABLE_HOOKS=1 is set."""
    return os.environ.get("CSA_DISABLE_HOOKS", "") == "1"


def enforcing(cwd: str | None = None) -> bool:
    """Resolve whether enforcement is ON.

    Precedence (ported from git_guard.sh / review-gate.sh `_enforce_on`):
      1. If disabled() (CSA_DISABLE_HOOKS=1) -> False  (master OFF wins).
      2. env CSA_ENFORCE=1                    -> True.
      3. global marker file ~/.claude/.enforce exists -> True.
      4. walking up from `cwd` (default: current dir): the first ancestor that
         is a repo (has a .git entry) that ALSO has a sibling
         .claude/.csa-enforce marker -> True. The walk stops at the first .git
         it finds (matching the bash `break`).
      5. otherwise -> False.
    """
    if disabled():
        return False
    if os.environ.get("CSA_ENFORCE", "") == "1":
        return True
    try:
        if os.path.isfile(GLOBAL_ENFORCE_FILE):
            return True
    except Exception:
        pass
    return _project_enforced(cwd)


def _project_enforced(start: str | None) -> bool:
    """Walk up from `start` looking for a repo root with the opt-in marker.

    Mirrors the bash loop: stop at the first ancestor containing a `.git`
    entry; enforcement is ON only if that same directory also has
    `.claude/.csa-enforce`.
    """
    d = start
    if not d:
        try:
            d = os.getcwd()
        except Exception:  # pragma: no cover
            return False
    try:
        d = os.path.abspath(d)
    except Exception:  # pragma: no cover
        return False
    while d and d != os.path.dirname(d):  # stop at filesystem root
        try:
            if os.path.exists(os.path.join(d, ".git")):
                marker = os.path.join(d, PROJECT_ENFORCE_MARKER)
                return os.path.isfile(marker)
        except Exception:  # pragma: no cover
            return False
        d = os.path.dirname(d)
    return False


# ---------------------------------------------------------------------------
# Canonical hook-output emitters.
# ---------------------------------------------------------------------------


# One hook run prints AT MOST ONE PreToolUse decision object: a second JSON object on stdout makes the client's parse
# of the first unreliable (a deny could be lost). The guard is OPT-IN per process: a dispatcher that runs several
# gates in one process (pretooluse_bash.main) calls arm_single_decision() on entry; every other hook is its own
# process and emits once, so for them nothing changes. _DECISION_EMITTED is set immediately BEFORE the print, so a
# print that then raises still counts as emitted. Tests reset both flags (hooks/tests/conftest.py).
_SINGLE_DECISION = False
_DECISION_EMITTED = False


def arm_single_decision() -> None:
    """Start a new hook run: from here the second emit_pretooluse_* call prints nothing."""
    global _SINGLE_DECISION, _DECISION_EMITTED
    _SINGLE_DECISION = True
    _DECISION_EMITTED = False


def decision_emitted() -> bool:
    return _DECISION_EMITTED


def _emit_decision(obj: dict) -> None:
    global _DECISION_EMITTED
    s = json.dumps(obj)  # encode first: an encode error must not mark the run as emitted
    if _SINGLE_DECISION:
        if _DECISION_EMITTED:
            return
        _DECISION_EMITTED = True
    print(s)


def emit_pretooluse_deny(msg: str) -> None:
    """Print the canonical PreToolUse deny object (git_guard.sh `_emit_deny`).

    ``permissionDecisionReason`` carries the SAME text as ``systemMessage`` —
    deliberately. ``systemMessage`` is what the operator sees; the reason field
    is what the denied AGENT sees. Before 2026-08-27 only the former was set,
    so every gate routed through here surfaced to the agent as the generic
    "Hook PreToolUse:Bash denied this tool" — an unattended loop could not tell
    "gate 3b, go get a review" from "gate 4, another agent holds these paths,
    wait", and the leg-4b headless probe (#nnnn) recorded OTHER-GATE for a
    denial the hook itself had made. ``no_artifact.py`` always set both.
    """
    obj = {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": msg,
        },
        "systemMessage": msg,
    }
    _emit_decision(obj)


def emit_pretooluse_ask(msg: str) -> None:
    """Print the PreToolUse ask object: identical to ``emit_pretooluse_deny``'s
    shape except ``permissionDecision`` is "ask" (the client prompts the operator
    instead of blocking). Used by ``workflow_model_gate.py`` (P1.5).
    """
    obj = {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "ask",
            "permissionDecisionReason": msg,
        },
        "systemMessage": msg,
    }
    _emit_decision(obj)


def emit_stop_block(reason: str) -> None:
    """Print the canonical Stop-hook block object."""
    print(json.dumps({"decision": "block", "reason": reason}))


# ---------------------------------------------------------------------------
# Structured decision log — append one JSON line; never raises.
# ---------------------------------------------------------------------------

# Kill-switch for the identity fields ONLY (telemetry plan §4.2 4a). Set
# CSA_NO_LOG_IDENTITY=1 and log() writes exactly the rows it wrote before the
# identity change landed — every other field, and the row itself, is
# unaffected. Named and read the same way every other operator rollback lever
# in this hook system is (cf. file_claims.mutex_enabled's CSA_NO_COMMIT_MUTEX,
# precommit_review_gate's CSA_NO_PRECOMMIT_REVIEW): a bare env-var read,
# default OFF (identity ON).
IDENTITY_KILL_SWITCH = "CSA_NO_LOG_IDENTITY"

# The sentinel session_id() returns when a payload carries no session. Plan
# §4.2 4a: "When session_id returns the 'nosession' sentinel, OMIT the field —
# never write it." A sentinel written into the ledger would be indistinguishable
# from a real session id at read time and would silently corrupt any
# per-session aggregation.
NO_SESSION_SENTINEL = "nosession"


def log_identity_enabled(environ: dict | None = None) -> bool:
    """False iff CSA_NO_LOG_IDENTITY=1 — the operator rollback lever for the
    session/agent_type/repo identity fields on enforcement rows. True
    (identity ON) is the default. Pure w.r.t. everything else log() writes.
    """
    env = os.environ if environ is None else environ
    try:
        return env.get(IDENTITY_KILL_SWITCH, "") != "1"
    except Exception:  # pragma: no cover - a mapping whose .get raises
        return True


def _identity_fields(
    session: str | None, agent_type: str | None, repo: str | None
) -> dict:
    """The identity sub-record for one log row. PURE and total — never raises,
    so the fail-open contract of log() itself is preserved by construction
    (this is the only new logic on log()'s hot path).

    Omission rules, each deliberate:
      * None            -> omitted. This is the ONLY absence signal, and it is
                           why `identity_or_none()` exists: a caller that has
                           no such fact normalizes to None BEFORE calling, so
                           this function never has to guess whether a given ""
                           means "unresolved" or "the caller really wants an
                           empty string in the row".
      * "nosession"     -> omitted for `session` specifically (plan §4.2 4a).
                           The sentinel is not a session id; writing it would be
                           indistinguishable from a real one at read time.
      * anything else   -> written VERBATIM, including "". Backward
                           compatibility is why: several pre-existing call
                           sites already pass `repo=` (record_review.py:2321,
                           record_plan_review.py:209, pretooluse_bash.py:1228)
                           and `agent_type=` (record_model_exception.py:397),
                           and two of those can legitimately be "" —
                           `record_review.Decision.repo_root` defaults to ""
                           (record_review.py:311) and reaches log() on the
                           not-a-dir/not-a-repo branches, and
                           record_plan_review's `no-outcome` branch fires
                           exactly when its target is falsy. Those kwargs now
                           bind to this function's explicit parameters instead
                           of landing in **fields, so dropping "" here would
                           silently change rows that predate this change.
                           It does not.
    """
    out: dict = {}
    try:
        if session is not None and session != NO_SESSION_SENTINEL:
            out["session"] = session
        if agent_type is not None:
            out["agent_type"] = agent_type
        if repo is not None:
            out["repo"] = repo
    except Exception:  # pragma: no cover - the guards above cannot raise
        return {}
    return out


def identity_or_none(value: str) -> str | None:
    """Normalize an accessor's result for `log()`'s identity kwargs: "" (every
    accessor in this module's own absence signal — see `cwd`, `subagent_type`)
    becomes None so the field is OMITTED rather than written empty; a non-str
    also becomes None (defensive: write no field rather than a garbage one).

    Entry points call this; legacy call sites do not, which is exactly how an
    intentional `repo=""` from an older caller survives while an unresolved
    repo root from a new one is omitted. Never raises.
    """
    try:
        return value if isinstance(value, str) and value else None
    except Exception:  # pragma: no cover - the guard above cannot raise
        return None


def log(
    hook: str,
    decision: str,
    *,
    session: str | None = None,
    agent_type: str | None = None,
    repo: str | None = None,
    **fields,
) -> None:
    """Append one JSON line to ~/.claude/.enforcement/log.jsonl.

    Always mkdir -p first. Best-effort: any failure (unwritable dir, unencodable
    field) is swallowed — logging must never break a hook.

    IDENTITY (telemetry plan §4.2 4a / §4.2a, 2026-09-05). `session`,
    `agent_type` and `repo` are EXPLICIT optional kwargs rather than plain
    `**fields` entries so the two `PreToolUse` entry points that actually
    parse a payload (`pretooluse_bash.main`, `pretooluse_task.main`) have one
    named, typed contract to thread identity through — and so the omission
    rules below live in exactly one place instead of at each call site. The
    rejected alternatives are recorded in the plan: threading `ev` through all
    93 existing call sites, and a module-level context global (mutable state
    in a fail-open path).

    All three default to None and are OMITTED from the row when absent, so a
    call passing none of them produces a byte-identical record to the one it
    produced before this change — the backward-compatibility guarantee every
    existing call site relies on. `_identity_fields` documents each omission
    rule; the "nosession" one is required by the plan.

    Several pre-existing call sites already pass `repo=` / `agent_type=`
    (record_review.py, record_plan_review.py, record_model_exception.py, and
    pretooluse_bash.py's `churn-flagged` row). Those kwargs now bind to these
    explicit parameters instead of landing in `**fields`. That is
    OBSERVATIONALLY INERT by construction: `_identity_fields` omits only None
    and the session sentinel, so every value a legacy caller passes —
    including the "" that `record_review.Decision.repo_root` and
    `record_plan_review`'s no-outcome branch can genuinely produce — is
    written exactly as before. New callers normalize through
    `identity_or_none()` instead, which is what turns an UNRESOLVED fact into
    an omitted field.

    Identity is written BEFORE the caller's `**fields` are applied, so any
    same-named entry a future caller puts in `**fields` still wins.
    """
    try:
        os.makedirs(ENFORCEMENT_DIR, exist_ok=True)
    except Exception:
        return
    record = {
        "ts": _now(),
        "hook": hook,
        "decision": decision,
        # enforcing() is the single source of truth for whether a real deny
        # can happen (CSA_ENFORCE=1, the global ~/.claude/.enforce marker, OR
        # a per-project opt-in) -- this used to read raw CSA_ENFORCE only, so
        # every log line lied `enforce: false` under global/project-marker
        # enforcement while a real deny was actually happening elsewhere
        # (2026-08-25, churn_phase0_measure.md step 4). No cwd is available
        # in this function's own signature; enforcing()'s no-arg default
        # (os.getcwd()) is the same fallback the deny path at
        # pretooluse_bash.py's _finish (enforcing(where)) would reduce to
        # here, absent an event to read a real cwd from.
        "enforce": enforcing(),
    }
    # Identity (plan §4.2 4a). Applied BEFORE the caller's **fields so an
    # explicit same-named field in **fields would still win, and wrapped so a
    # telemetry failure can never cost the row itself — this whole block
    # degrading to "no identity fields" is the designed failure mode.
    try:
        if log_identity_enabled():
            record.update(_identity_fields(session, agent_type, repo))
    except Exception:
        pass
    # Caller-supplied fields override nothing structural but add detail.
    for k, v in fields.items():
        record[k] = v
    try:
        line = json.dumps(record, default=str)
    except Exception:
        # Last-resort minimal line — never fail because a field was unencodable.
        line = json.dumps({"ts": _now(), "hook": hook, "decision": decision})
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except Exception:
        return


# ---------------------------------------------------------------------------
# Git tokenizer — ported EXACTLY from git_guard.sh's python tokenizer.
#
# git_segments() returns the list of git argv segments found in a (possibly
# compound) shell command. Each returned entry is the git command's argv AFTER
# leading ENV=val stripping, starting at the argv0 whose basename == "git"
# (i.e. ["git", <subcommand>, ...]). Non-git segments are dropped. This is the
# shared primitive the git-guard hook module builds its BLOCK/ALLOW decision on;
# it reproduces the segmentation + prefix-strip the proven bash guard performs.
# ---------------------------------------------------------------------------


def _is_ascii_alpha(c: str) -> bool:
    """True iff `c` is exactly one ASCII letter (`A-Za-z`) — never Unicode-aware.

    Deliberately NOT `str.isalpha()`: that method is Unicode-aware (e.g.
    'é'.isalpha() is True in Python), which would treat a non-ASCII letter
    as part of a longer word and let a git-adjacent accented character slip
    the boundary check the mandated ASCII regex would have denied (e.g.
    "égit" — see `_raw_mentions_git`'s docstring). Matches the exact
    character class the ported regex `(^|[^A-Za-z])git([^A-Za-z]|$)` uses.
    """
    return ("A" <= c <= "Z") or ("a" <= c <= "z")


def _raw_mentions_git(raw: str) -> bool:
    """Whole-word 'git' detection in a raw string (no JSON/shell parse).

    Matches `(^|[^A-Za-z])git([^A-Za-z]|$)` — the bare token 'git' surrounded
    by non-ASCII-alpha characters (or the string's own edges), via
    `_is_ascii_alpha` above rather than `str.isalpha()` (which is
    Unicode-aware and would make this predicate diverge from the ASCII regex
    it claims to match — see that helper's own docstring). `isalpha`, not
    `isalnum`: '.git', '.git/config', '_git', 'git2' all match (their
    git-adjacent character is non-ASCII-alpha); '.gitignore', 'github',
    'legitimate', 'digit' do not (the character right after/before "git" is
    itself an ASCII letter, so it's part of a longer word, not the
    standalone token).

    This is the single shared implementation for every fail-closed "does
    this untokenizable text carry a real git invocation" check in the hook
    chain (ported here 2026-08-30, #nnnn item 3b, from
    block_branch_ops.py, which now re-exports this exact function rather
    than duplicating it — see that module's own `_raw_mentions_git`).
    `git_segments()` below calls this directly on its own untokenizable-
    segment sentinel path so a substring match inside a longer word (e.g. a
    broken shell fragment that merely contains "digit") no longer trips the
    fail-closed sentinel the way the old bare-substring membership test
    (AA-0009, replaced 2026-08-30) used to.
    """
    if not raw:
        return False
    n = len(raw)
    idx = 0
    while True:
        pos = raw.find("git", idx)
        if pos == -1:
            return False
        before_ok = pos == 0 or not _is_ascii_alpha(raw[pos - 1])
        after = pos + 3
        after_ok = after >= n or not _is_ascii_alpha(raw[after])
        if before_ok and after_ok:
            return True
        idx = pos + 1


def _raw_mentions_gh(raw: str) -> bool:
    """Whole-word `gh` in a raw string: the same boundary rule as `_raw_mentions_git` (the characters around it are not
    ASCII letters), for the gates that treat the GitHub CLI as outward (#nnnn part a, round 8, B1)."""
    if not raw:
        return False
    n, idx = len(raw), 0
    while True:
        pos = raw.find("gh", idx)
        if pos == -1:
            return False
        if (pos == 0 or not _is_ascii_alpha(raw[pos - 1])) and (pos + 2 >= n or not _is_ascii_alpha(raw[pos + 2])):
            return True
        idx = pos + 1


# Round-2 review NIT (2026-09-05): an UNQUOTED bare identifier after `<<`
# also matches a bitshift operator inside `$(( ... ))`/`(( ... ))`
# arithmetic (e.g. `$((x << y))`) -- confirmed exploitable: with no
# further guard, `echo $((x << y))\ngit checkout main` treats `y` as a
# heredoc delimiter and, since no line downstream is ever exactly `y`,
# consumes (and drops) EVERYTHING including the real trailing
# `git checkout main`, hiding it entirely. A real heredoc delimiter is
# never immediately followed by another expression character -- requiring
# whitespace, a quote, a control operator, or end-of-string right after
# the (optionally quoted) delimiter excludes the arithmetic-shift shape
# (`y))`, `y;`-inside-`(())`) while still matching every real heredoc form
# this module's own tests exercise (`<<EOF`, `<<'EOF'`, `<<-EOF ...`).
#
# The delimiter must be the WHOLE word. A quoted delimiter is followed by a boundary too (#nnnn part a, round 8): in
# `<<'E'OF` and `<<"E"OF` the shell, after quote removal, takes `EOF`, not `E`, so a reader that took `E` ended the body
# at a different line and dropped, unscanned, the lines the shell runs (`: <<'E'OF\nEOF\ncd T && git commit\nE`). When the
# regex cannot read all of the word (a quoted part glued to more word, `<<E"OF"`, `<<\EOF`), no heredoc is armed and
# the lines after the opener are scanned like any others: more scanning, never less.
_HEREDOC_OPEN_RE = re.compile(
    r"<<-?\s*(?:(['\"])([A-Za-z_][A-Za-z0-9_]*)\1(?=[\s;&|`<>()]|$)|([A-Za-z_][A-Za-z0-9_]*)(?=[\s;&|`\n]|$))"
)


_WS_CHARS = " \t\n"
_ALWAYS_RE = re.compile(r"always(?=\s*\{)")
_ASSIGN_WORD_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*\+?=")


# ANSI-C quoting, `$'...'` (bash and zsh): inside it a backslash escapes the NEXT character, so `\'` does not close the
# string, and the escapes are decoded (`$'\x63d'` is `cd`). Every reader of quote state below (the splitter, `_bare_words`,
# `_code_view`, `_drop_line_continuations`) and `_tokenize` (shlex has no `$'`) must model it: a reader that took the `\'`
# for the closing quote swallowed everything up to the next `'` as quoted text and hid the `cd`, the `trap` or the git verb
# the shell really runs (#nnnn part a, round 7, B1: `echo $'\'' && cd T && echo \' && git commit`).
_ANSI_C_SIMPLE = {"a": "\a", "b": "\b", "e": "\x1b", "E": "\x1b", "f": "\f", "n": "\n", "r": "\r", "t": "\t",
                  "v": "\v", "\\": "\\", "'": "'", '"': '"', "?": "?"}
_ANSI_C_PLACEHOLDER = "$__ANSIC__"  # stands for an ANSI-C string this reader cannot decode: a `$` word, so unreadable


def _ansi_c_opens(s: str, i: int) -> bool:
    """True when the `$` at `s[i]` (followed by `'`, outside any quote) opens an ANSI-C string. The `$` of a `$$` pair
    (the process id) does not: `$$'x'` is the pid and a plain quoted `x`, `$$$'x'` the pid and an ANSI-C `x`
    (verified in zsh 5.9), so the run of `$` ending at `i` must be odd, not counting a first `$` a backslash escaped."""
    if s[i : i + 2] != "$'":
        return False
    j, run = i, 0
    while j >= 0 and s[j] == "$":
        run += 1
        j -= 1
    if j >= 0 and s[j] == "\\":
        k = j
        while k >= 0 and s[k] == "\\":
            k -= 1
        if (j - k) % 2 == 1:
            run -= 1  # `\$` is a literal dollar
    return run % 2 == 1


def _ansi_c_end(s: str, i: int) -> tuple[int, bool]:
    """(index just past the string, closed) for the ANSI-C string whose `$` is `s[i]`: a backslash escapes the next
    character, so `\\'` does not close it. An unterminated string runs to the end of `s` (a syntax error the shell
    refuses; the readers just keep it in one piece)."""
    k, n = i + 2, len(s)
    while k < n:
        if s[k] == "\\":
            k += 2
        elif s[k] == "'":
            return k + 1, True
        else:
            k += 1
    return n, False


def _ansi_c_decode(body: str) -> str | None:
    """The text an ANSI-C string body stands for, or None when this reader cannot say (an unknown escape, `\\c`, `\\M-`,
    `\\C-`, a NUL, a byte above 0x7f, a bad `\\x`, `\\u` or `\\U`): the caller then treats the word as an expansion it
    cannot read, which fails closed."""
    out: list[str] = []
    i, n = 0, len(body)
    while i < n:
        c = body[i]
        if c != "\\":
            out.append(c)
            i += 1
            continue
        i += 1
        if i >= n:
            return None
        e = body[i]
        if e in _ANSI_C_SIMPLE:
            out.append(_ANSI_C_SIMPLE[e])
            i += 1
        elif e in "01234567":
            j = i
            while j < n and j < i + 3 and body[j] in "01234567":
                j += 1
            val = int(body[i:j], 8)
            if not 0 < val < 0x80:
                return None
            out.append(chr(val))
            i = j
        elif e in "xuU":
            width = {"x": 2, "u": 4, "U": 8}[e]
            j = i + 1
            while j < n and j < i + 1 + width and body[j] in "0123456789abcdefABCDEF":
                j += 1
            if j == i + 1:
                return None
            val = int(body[i + 1 : j], 16)
            if e == "x" and not 0 < val < 0x80:
                return None
            if e != "x" and (val == 0 or val > 0x10FFFF or 0xD800 <= val <= 0xDFFF):
                return None
            out.append(chr(val))
            i = j
        else:
            return None
    return "".join(out)


def _decode_ansi_c_strings(seg: str) -> str:
    """`seg` with each unquoted `$'...'` replaced by the same text as a plain single-quoted word, so shlex reads the word
    the shell builds (`$'\\x63d T'` is the one word `cd T`; `$'\\''` is the one-character word `'`). A string it cannot decode
    becomes the quoted word `$__ANSIC__`, which holds a `$` and so reads as an expansion. An unterminated string is left
    alone and shlex fails on it."""
    if "$'" not in seg:
        return seg
    out: list[str] = []
    i, n = 0, len(seg)
    quote = ""
    while i < n:
        c = seg[i]
        if quote == "'":
            out.append(c)
            if c == "'":
                quote = ""
            i += 1
        elif c == "\\" and i + 1 < n:
            out.append(seg[i : i + 2])
            i += 2
        elif quote == '"':
            out.append(c)
            if c == '"':
                quote = ""
            i += 1
        elif c == "$" and _ansi_c_opens(seg, i):
            j, closed = _ansi_c_end(seg, i)
            if not closed:
                out.append(seg[i:])
                break
            decoded = _ansi_c_decode(seg[i + 2 : j - 1])
            out.append(shlex.quote(_ANSI_C_PLACEHOLDER if decoded is None else decoded))
            i = j
        else:
            if c in "'\"":
                quote = c
            out.append(c)
            i += 1
    return "".join(out)


def _in_command_position(buf: list[str]) -> bool:
    """True when what the segment holds so far (`buf`) is only control words (`if`, `!`, `then`, `{`, ...), zsh
    precommand modifiers, `time` and assignment prefixes, so a `[[` that follows is a command and not an argument
    (`echo [[ x ]] cd` is an echo). The word behind `repeat` is its count (`repeat 1 if [[ 1 ]] cd /o`), not a command, so
    it does not end command position (#nnnn part a, round 6, A)."""
    count = False
    for w in "".join(buf).split():
        if count:
            count = False
            continue
        if w == "repeat":
            count = True
        elif w == "function":
            return True  # `function NAME {` / `function {`: what stands between it and the `{` is the name, not a command
        elif not (w in _CMDPOS_PREFIX_WORDS or _ASSIGN_WORD_RE.match(w)):
            return False
    return True


_BRACE_WORD_END = " \t\n;|&()<>`"


def _brace_scan(s: str, i: int, memo: dict[int, int | None]) -> None:
    """One left-to-right pass from the `{` at s[i] to the end of that brace's word. It records in `memo` the answer of
    `_brace_expansion_end` for EVERY `{` it meets on the way, the nested ones too, so a run of glued braces
    (`{{{{...`) or a `{$({$(...` chain is read once and not once per `{` (#nnnn round 3, B-R2-1). The stack holds
    open braces (`[pos, has_list_comma_or_dots, held_a_substitution]`) and open `$(` / `<(` / `>(` substitutions
    (`[-1, paren_depth, 0]`); a substitution is skipped as a unit for the braces around it, with its quotes, backslashes,
    ANSI-C strings and backtick pairs honoured (B-R2-2, B-R3-1), while a brace opened INSIDE it is ended by that
    substitution's own whitespace, operators and `)`. Linear in the length of the word.

    FAIL CLOSED (B-R3-1): this reader cannot model everything the shell accepts inside a substitution (`case x in x)`,
    a `#` comment holding a paren or a quote, a quote opened inside a `"..."` substitution, `${x:-)}`), and a paren it
    misreads closes the substitution early, which ends the brace as "not an expansion" and lets `_split_segments` cut the
    word at its `{`. So a brace whose word held ANY substitution (`$(`, `<(`, `>(`, a backtick pair, `${`, or a
    double-quoted string with a `$(` or a backtick in it) is recorded as an expansion (non-None) when whitespace, an
    operator or the end of the command ends it: the word then stays whole. That is all this reader decides: it answers
    where a brace word ends and never denies anything. Whether a gate refuses the whole word is `git_segments`
    (`_dynamic_program_segments`), and a deny test pins only the brace shapes in `_DYN_BRACE_PROGRAMS` of
    `tests/test_block_branch_ops.py` (the first word `git$(:)`, `git$(: ")}")`, `git`:``, `git````, `gi${x}t`,
    `gi$(:)t`, `g`:`it` or `$G`, each followed by a reset, branch -D, checkout or push tail); a brace word outside
    those shapes, or one whose substitution this reader misreads, is NOT covered.
    The price of reading a substitution-holding word whole is that `{cd$(x) /o}` is read as a word, not as a block: a
    block that holds a substitution in its first word is no longer cut, which changes what the gates see for it."""
    n = len(s)
    stack: list[list[int]] = []
    j = i

    def close(entry: list[int], past: int) -> None:
        # the brace ended by whitespace, an operator or the end of the word: an expansion only if it held a substitution
        memo[entry[0]] = past if entry[2] else None
        if entry[2] and stack and stack[-1][0] != -1:
            stack[-1][2] = 1  # the substitution is part of the enclosing brace's word too

    while j < n:
        ch = s[j]
        top = stack[-1] if stack else None
        if ch == "\\":
            j += 2
            continue
        if ch == "$" and s[j + 1 : j + 2] == "'" and _ansi_c_opens(s, j):
            j = _ansi_c_end(s, j)[0]  # `$'\')'`: a backslash escapes the quote, so the string runs on past it
            continue
        if ch in ("'", '"'):
            k = j + 1
            while k < n and s[k] != ch:
                k += 2 if (ch == '"' and s[k] == "\\") else 1
            if ch == '"' and top is not None and top[0] != -1 and ("$(" in s[j:k] or "`" in s[j:k]):
                top[2] = 1  # a substitution inside the double quotes may hold quotes of its own that end this string early
            if k >= n:
                break  # an unclosed quote: no brace still open is an expansion unless it held a substitution
            j = k + 1
            continue
        if top is not None and ch == "$" and s[j + 1 : j + 2] == "{":
            if top[0] != -1:
                top[2] = 1  # a `${x:-)}` parameter expansion owns the parens and spaces inside it
        elif (ch == "$" and s[j + 1 : j + 2] == "(" or ch in "<>" and s[j + 1 : j + 2] == "(") and top is not None \
                and top[0] != -1:
            top[2] = 1
            stack.append([-1, 1, 0])  # a `$(` / `<(` / `>(` inside the braces (`{git,merge,$(pwd)}`) is part of the word
            j += 2
            continue
        if ch == "`" and top is not None:
            if top[0] != -1:
                top[2] = 1  # a backtick substitution in the braces (`{git,stash,`:`}`) is part of the word too
            k = j + 1  # a backtick pair is one unit inside a `$(` as well: a paren between backticks closes nothing
            while k < n and s[k] != "`":
                k += 2 if s[k] == "\\" else 1
            if k >= n:
                break
            j = k + 1
            continue
        if ch == "{":
            stack.append([j, 0, 0])
        elif ch == "}":
            if top is not None and top[0] != -1:
                stack.pop()
                memo[top[0]] = j + 1 if top[1] else None
                if top[2] and stack and stack[-1][0] != -1:
                    stack[-1][2] = 1
                if not stack:
                    return
        elif ch == "," or (ch == "." and s[j + 1 : j + 2] == "."):
            if top is not None and top[0] != -1:
                top[1] = 1
        elif ch in _BRACE_WORD_END:
            while stack and stack[-1][0] != -1:
                close(stack.pop(), j)
            if not stack:
                return
            if ch == "(":
                stack[-1][1] += 1
            elif ch == ")":
                stack[-1][1] -= 1
                if stack[-1][1] == 0:
                    stack.pop()
        j += 1
    while stack:
        entry = stack.pop()
        if entry[0] != -1:
            close(entry, n)  # the command ended inside the braces: a substitution the reader lost track of keeps them a word


def _brace_expansion_end(s: str, i: int, memo: dict[int, int | None] | None = None) -> int | None:
    """If the unquoted `{` at s[i] opens a brace LIST or RANGE that is one word (`{git,merge,x}`, `{1..3}`, `{a,{b,c}}x`),
    the index just past its matching `}`; else None. The shell expands such a word before it looks for the program, so
    `{git,merge,x}` at the head of a command runs `git merge x`: it is a word, not a brace group, and
    `_split_segments` must not cut it at the `{` and `}` (cutting it hid a brace-led command from the gates that read
    the segments; zsh and bash both expand it). A `{cd /o}` or `{ x; }` has whitespace or an operator before its `}`, a
    `{}` or `{a}` has neither a comma nor `..` at depth one: none of those is an expansion. Quotes and backslashes are
    honoured everywhere, inside a `$(...)` or a backtick pair in the braces too (`{git,reset,HEAD$(: ")")}` and
    `{git,reset,HEAD$(echo `)`)}` are one word). What the reader cannot model inside a substitution is answered as an
    expansion, which keeps the word whole: a brace whose word held a `$(`, `<(`, `>(`, backtick pair or `${` and was
    then ended by whitespace, an operator or the end of the command is answered as an expansion (the index where it
    ended), so the word is not cut at its `{` (see `_brace_scan`). This function only places the end of a word; it
    does not deny a command, and no claim here is that a gate refuses every such word (see `_dynamic_program_segments`
    for the shapes that are denied and the ones that are not). `memo` (one dict per `_split_segments` call) makes the cost linear however many braces the command
    holds. Pure apart from `memo`."""
    if s[i : i + 1] != "{":
        return None
    if memo is None:
        memo = {}
    if i not in memo:
        _brace_scan(s, i, memo)
    return memo.get(i)


# ---------------------------------------------------------------------------------------------------------------
# Certain shell comments (ExampleApp #nnnn, v3)
#
# A `#` that starts a word is a comment to the end of the line in bash and zsh, and a quote in the comment (`# it's`) opens a
# string in the splitter's comment-unaware walk that swallows the newline and hides the NEXT line's command from every git gate.
# This scanner recognises a comment ONLY where both shells certainly read one (it gives up on any doubt). It feeds ONLY
# `stripped_reading`, i.e. an extra reading that the dispatcher judges BESIDE the raw text. `_split_segments`, `git_segments`
# and the cwd walk never see the cut: they stay comment-unaware and unchanged, so on the raw text the quote-in-a-comment blindness
# is still there (see `test_the_walker_itself_is_unchanged`); it is the extra reading, not the walk, that covers it.
# ---------------------------------------------------------------------------------------------------------------
_CC_WORD_BREAK = frozenset(" \t\n;&|()<>{}`")
_CC_KEYWORDS = frozenset({"case", "select"})
# Text the shell rewrites before it parses it, so a comment-looking `#` in it may be mid-word after the rewrite: an alias
# (`alias -g Q='\\'`, `shopt -s expand_aliases`, `aliases[Q]=`, `galiases`) and bash history expansion (`set -o history -H`
# with a later `!!`, `!str`, `^a^b`, or a `histchars` character). Any such word, or a `!`, or a line that starts with `^`,
# puts the whole command in doubt.
_CC_EXPANSION_RE = re.compile(r"alias|hist|!|^[ \t]*\^", re.IGNORECASE | re.MULTILINE)


def _cc_region_end(s: str, i: int) -> int:
    """For `$(`, `${` or a backtick at `s[i]` INSIDE double quotes: the index just past its end when the region is plain,
    else -1. Plain means no quote, backslash or `#` in it (the shells nest quoting and comment rules in there, and bash 3.2
    and zsh disagree about a `)` in a comment), no heredoc, `[[`, `$[`, `case` or `select`, no nested backtick or `$(` in a `${`,
    and it closes before the end of the text."""
    n = len(s)
    c = s[i]
    if c == "`":
        j = i + 1
        while j < n and s[j] != "`":
            if s[j] in "'\"\\#":
                return -1
            j += 1
        end = j + 1 if j < n else -1
    elif s[i : i + 2] == "$(":
        depth, j, end = 1, i + 2, -1
        while j < n:
            ch = s[j]
            if ch in "'\"\\#`":
                return -1
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0:
                    end = j + 1
                    break
            j += 1
    elif s[i : i + 2] == "${":
        depth, j, end = 1, i + 2, -1
        while j < n:
            ch = s[j]
            if ch in "'\"\\`" or (ch == "$" and s[j + 1 : j + 2] == "("):
                return -1
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    end = j + 1
                    break
            j += 1
    else:
        return i + 1
    if end < 0 or _CC_REGION_BAD_RE.search(s, i, end):
        return -1
    return end


_CC_REGION_BAD_RE = re.compile(r"<<|\[\[|\$\[|\bcase\b|\bselect\b")


def _certain_comment_spans(s: str) -> list[tuple[int, int]] | None:
    """The (start, end) of every comment of `s` that bash 3.2 and zsh 5.9 certainly read as one (`end` is the newline that
    closes it, or the end of the text), or None when anything in `s` is in doubt, in which case `s` is walked as it stands.

    A `#` is a comment when it is unquoted, at nesting depth 0 and the character before it is the start of the text, an
    unescaped newline, space or tab, or an unescaped `;`, `&` or `|` that is not the tail of a redirect or case operator.
    Every other unquoted `#` is either certainly text (the previous character is an ordinary word character, a quote that
    closed, an escaped character, or it is the `#` of `$#` / `${#x}`) or puts the whole command in doubt, and so does the
    rest of the list in the module notes (`<<`, `case`, `select`, `[[`, `$[`, a frame still open at the end, a negative
    depth, an unterminated quote, a quote or backslash inside backticks, a nested quote or `#` inside a substitution in
    double quotes, a word-start `#` inside any frame)."""
    if _CC_EXPANSION_RE.search(s):
        return None  # alias or history expansion rewrites text BEFORE it is parsed: a `#` here may not be one (B2)
    n = len(s)
    spans: list[tuple[int, int]] = []
    i = 0
    q = ""
    paren = 0
    bstack: list[str] = []  # "p" for a `${` expansion, "g" for a `{` group or other brace
    bt = False
    esc_end = cont_end = -1
    dq_ok_until = -1
    word: list[str] = []
    while i < n:
        c = s[i]
        if q == "'":
            j = s.find("'", i)
            if j < 0:
                return None
            word.append(s[i:j])
            i = j + 1
            q = ""
            continue
        if q == '"':
            if c == "\\":
                if i + 1 >= n:
                    return None
                word.append(s[i + 1])
                i += 2
                esc_end = i
                continue
            if c == '"':
                q = ""
            elif c in "$`" and i >= dq_ok_until:
                end = _cc_region_end(s, i)
                if end < 0:
                    return None
                dq_ok_until = max(dq_ok_until, end)
                word.append(c)
            else:
                word.append(c)
            i += 1
            continue
        if c == "\\":
            if bt or i + 1 >= n:
                return None
            if s[i + 1] == "\n":
                i += 2
                cont_end = i
            else:
                word.append(s[i + 1])
                i += 2
                esc_end = i
            continue
        if c == "$":
            nxt = s[i + 1 : i + 2]
            if nxt == "[":
                return None
            if nxt == "'" and _ansi_c_opens(s, i):
                if bt:
                    return None
                end, closed = _ansi_c_end(s, i)
                if not closed:
                    return None
                word.append(s[i + 2 : end - 1])
                i = end
                continue
        if c in "'\"":
            if bt:
                return None
            q = c
            i += 1
            continue
        if c in _CC_WORD_BREAK:
            if word:
                w = "".join(word)
                if w in _CC_KEYWORDS or w.startswith("[["):
                    return None
                word = []
            if c == "`":
                bt = not bt
            elif c in "()":
                if "p" in bstack:
                    return None
                paren += 1 if c == "(" else -1
                if paren < 0:
                    return None
            elif c == "{":
                bstack.append("p" if (i and s[i - 1] == "$" and esc_end != i) else "g")
            elif c == "}":
                if not bstack:
                    return None
                bstack.pop()
            elif c == "<" and s[i + 1 : i + 2] == "<":
                return None
            i += 1
            continue
        if c == "#":
            prev = s[i - 1] if i else ""
            p2 = s[i - 2] if i >= 2 else ""
            if esc_end == i:
                kind = "T"
            elif i == 0:
                kind = "C"
            elif cont_end == i:
                kind = "D"
            elif prev in " \t\n":
                kind = "C"
            elif prev in ";&|":
                tail_of_operator = (
                    (prev == ";" and p2 == ";")
                    or (prev == "&" and p2 in "<>|;")
                    or (prev == "|" and p2 in ">&;")
                )
                kind = "D" if tail_of_operator else "C"
            elif prev in "(){}`<>":
                kind = "T" if (prev == "{" and p2 == "$" and esc_end != i - 1) else "D"
            elif prev == "!" and p2 == "&":
                kind = "D"
            else:
                kind = "T"
            if kind == "D":
                return None
            if kind == "C":
                if paren or bstack or bt:
                    return None
                j = s.find("\n", i)
                j = n if j < 0 else j
                spans.append((i, j))
                i = j
                continue
        word.append(c)
        i += 1
    if q or bt or paren or bstack:
        return None
    if word:
        w = "".join(word)
        if w in _CC_KEYWORDS or w.startswith("[["):
            return None
    return spans


def _drop_certain_comments(s: str) -> str:
    """`s` with every certain comment (see `_certain_comment_spans`) cut out, the newline that ends it kept. `s` itself when it
    has no `#`, no certain comment or any doubt; never raises."""
    if "#" not in s:
        return s
    try:
        spans = _certain_comment_spans(s)
    except Exception:
        return s
    if not spans:
        return s
    out: list[str] = []
    last = 0
    for a, b in spans:
        out.append(s[last:a])
        last = b
    out.append(s[last:])
    return "".join(out)



# ---------------------------------------------------------------------------------------------------------------
# Extra readings of the command as sent (ExampleApp #nnnn, v3)
#
# The walk in `_split_segments` is comment-unaware on purpose and is NOT changed: a quote inside a comment (`# it's`) opens a
# string that swallows the next newline, so the next line's command is hidden from every gate that reads the walk. Instead
# of teaching the walk about comments (v1 and v2 each lost a deny that way), the dispatcher reads the command up to THREE
# times: the RAW text exactly as before, the certain reading (`stripped_reading`: every comment the scanner is certain
# about cut out) and the lenient reading (`lenient_reading`: every `#` that starts a word cut out, no doubt rules), and takes
# the STRICTER verdict. A comment a reading gets wrong can therefore only ADD a deny or an ask, never remove one: the raw
# reading's verdict is always still in the decision. `extra_readings` returns the readings that differ from the raw text.
# ---------------------------------------------------------------------------------------------------------------
STRIPPED_READING_CAP = 20000  # characters; a longer command is read raw only, which keeps the hook inside its 5 s budget


def stripped_reading(command: str) -> str | None:
    """The second reading of the whole `command` as sent: the text with every certain comment cut out (see
    `_certain_comment_spans`), or None when there is nothing to add (no `#`, no certain comment, any doubt, a command over
    STRIPPED_READING_CAP characters, or any fault). Callers use None to mean "raw reading only", which is today's behaviour.
    Call it on the command as sent, never on an extracted nested body (`eval`, `bash -c`, `xargs {}`): that body is expanded
    before it is parsed, so its comment boundaries cannot be known here. The scanner reads quotes, so a `#` inside a quoted
    `bash -c "..."` body is not cut; inside `$(`, `(` and backtick bodies it is judged like any other text. Never raises."""
    try:
        if not isinstance(command, str) or "#" not in command or len(command) > STRIPPED_READING_CAP:
            return None
        out = _drop_certain_comments(command)
        return out if out != command else None
    except Exception:
        return None


def _lenient_comment_spans(s: str) -> list[tuple[int, int]]:
    """The (start, end) of every unquoted `#` that starts a word, to the end of its line, with NO doubt rules: quotes are
    tracked on their own (`'..'`, `".."` with backslash escapes, `$'..'`), a backslash hides the next character, and every
    other construct (heredoc, `$(`, `${`, `((`, `case`, `[[`, an unterminated quote) is ignored. It is a best guess at the
    reading in which a comment hides nothing, used ONLY as an extra reading beside the raw one (see `extra_readings`), so a
    wrong guess can add a deny or an ask and never remove one. A `#` starts a comment at the start of the text or after a
    space, tab, newline, `;`, `&`, `|`, `(`, a backtick or a lone `{` (zsh reads `{#x` as a brace group and a comment); after any
    other character (`}`, `)`, `>`, `${`, a word) it is text."""
    n = len(s)
    spans: list[tuple[int, int]] = []
    i = 0
    q = ""
    while i < n:
        c = s[i]
        if q == "'":
            j = s.find("'", i)
            if j < 0:
                break
            i = j + 1
            q = ""
            continue
        if q == '"':
            if c == "\\":
                i += 2
                continue
            if c == '"':
                q = ""
            i += 1
            continue
        if c == "\\":
            i += 2
            continue
        if c == "'" or c == '"':
            q = c
            i += 1
            continue
        if c == "$" and s[i + 1 : i + 2] == "'" and _ansi_c_opens(s, i):
            end, closed = _ansi_c_end(s, i)
            if not closed:
                break
            i = end
            continue
        if c == "#" and (
            i == 0 or s[i - 1] in " \t\n;&|(`" or (s[i - 1] == "{" and (i == 1 or s[i - 2] in " \t\n;&|(`"))
        ):
            j = s.find("\n", i)
            j = n if j < 0 else j
            spans.append((i, j))
            i = j
            continue
        i += 1
    return spans


def lenient_reading(command: str) -> str | None:
    """The lenient second reading (`_lenient_comment_spans` cut out), or None when it equals the raw text or cannot be built.
    Same rules as `stripped_reading`: the command as sent, over the size cap -> None, never raises. It cuts a `#` comment
    ANYWHERE outside quotes, including inside `$(`, `(` and backtick bodies (a quoted `bash -c "..."` body is never cut); that is
    safe only because the reading can add a deny or an ask and never remove one."""
    try:
        if not isinstance(command, str) or "#" not in command or len(command) > STRIPPED_READING_CAP:
            return None
        spans = _lenient_comment_spans(command)
        if not spans:
            return None
        out: list[str] = []
        last = 0
        for a, b in spans:
            out.append(command[last:a])
            last = b
        out.append(command[last:])
        text = "".join(out)
        return text if text != command else None
    except Exception:
        return None


def extra_readings(command: str) -> list[str]:
    """The extra readings of the `command` as sent that a gate chain runs besides the raw one: the certain-comment reading
    (`stripped_reading`) and the lenient one (`lenient_reading`), each only when it differs from the raw text and from the
    other. Empty when there is nothing to add. Never raises."""
    out: list[str] = []
    for r in (stripped_reading(command), lenient_reading(command)):
        if r is not None and r not in out:
            out.append(r)
    return out


def with_command(ev: dict, command: str) -> dict:
    """A shallow copy of the hook event whose Bash `tool_input.command` is `command` (the event itself is not touched)."""
    ti = ev.get("tool_input") if isinstance(ev.get("tool_input"), dict) else {}
    return {**ev, "tool_input": {**ti, "command": command}}


def _split_segments(s: str, ops: bool = False, keep_ws: bool = False) -> list:
    """Split a shell command into segments on control operators, honoring quotes.

    Ported verbatim from git_guard.sh split_segments(): breaks on
    && || ; | & newline, and treats command-substitution / subshell /
    process-substitution openers ($(  `  <(  >(  (  ) ) as boundaries too, so a
    git state-verb hidden inside them becomes its own inspected segment.

    HEREDOC-AWARE (added 2026-09-05, workflow audit into gate-denial
    friction): a `<<'DELIM'`/`<<"DELIM"`/`<<DELIM` opener (outside quotes)
    starts a heredoc BODY that is DROPPED entirely -- never scanned for
    quotes or control operators, and never handed to `shlex.split` either
    -- through the line that is exactly DELIM (optionally tab-stripped for
    the `<<-` form). Without this, the body's own newlines were treated as
    ordinary segment boundaries, splitting a single heredoc into several
    fragments whose quote state no longer lines up -- confirmed to break
    the runtime's OWN recommended commit-message idiom (`git commit -F -
    <<'EOF' ... EOF`) the instant the message body contains an apostrophe
    (e.g. "contractor's bug"), which desyncs the artificial segment
    boundary and fails `shlex.split` -> `untokenizable-segment-with-git`,
    confirmed as this gate's single largest denial reason (measured
    2026-09-05: 214/786 denials, 7 days). A LITERAL body (quoted
    delimiter, `<<'EOF'`/`<<"EOF"`) is dropped outright: `shlex.split`
    has no concept of heredoc syntax at all, so even a correctly-scoped
    literal body handed to it would still fail to parse as flat argv --
    it is inert redirected INPUT, never part of any command's argv, so
    this gate never needed to see it either way. Only the heredoc's
    opener token stays in the segment, exactly where real shell argv-
    parsing would leave it -- surfacing as `<<EOF` after `shlex.split`
    strips the delimiter's own quotes (`<<-EOF` for the tab-stripping
    form), never the literal `<<'EOF'` text as originally written.

    An UNQUOTED delimiter (`<<EOF`) is a DIFFERENT case, corrected in
    round-3 review after this docstring's first version wrongly claimed a
    state verb "could not meaningfully hide inside a heredoc body either
    way" -- that is false for an unquoted delimiter: bash performs
    parameter/command/arithmetic expansion INSIDE such a body, so a
    `$(...)`/backtick/`${...}` there genuinely executes (confirmed live).
    A non-literal body is therefore never dropped -- it flows through
    this SAME character walk on the following pass, so a live
    substitution inside it still opens a real, inspected segment exactly
    as it would outside a heredoc. It also closes a related false-
    positive class the OLD (pre-this-module) code had in the OTHER
    direction: when a heredoc
    body happened to tokenize cleanly on its own (no unbalanced quotes),
    the old segmentation split it into its own real segment and
    `git_segments` would return any git-shaped TEXT inside that body
    (e.g. a body literally containing the line "git stash pop") as if it
    were a real, executable git invocation -- confirmed live: pre-fix,
    `block_branch_ops.decision()` denied `cat <<'EOF' > f\\ngit stash pop\\n
    EOF` as `state-verb:stash`, even though that text is redirected file
    content, never executed as a command.

    CORRECTNESS FIX (round-2 review, same day, BLOCKER): the FIRST version
    of this heredoc handling raw-appended the rest of the opener's own
    line -- and, on close, the whole closing-delimiter line -- WITHOUT
    running them through the normal control-operator/quote scan. That let
    a real state verb chained after `&&`/`;`/`|` on the opener's own line
    (`cat <<'EOF' > /tmp/x && git checkout main`) disappear into one
    unparseable segment, bypassing gate 1/2/3 entirely -- confirmed
    exploitable by direct pre/post execution. The heredoc opener is now
    detected DURING normal scanning (armed as a `pending_heredocs` queue,
    never by jumping the cursor ahead), so `&&`/`||`/`;`/`|`/backtick/
    parens on that SAME line still split segments exactly as they always
    did. Only the real newline that ends the opener's line triggers body
    consumption -- and only the body itself (never the opener's line, and
    never anything on/after the delimiter's own closing line) is dropped
    without scanning.

    `ops=True` returns [(operators_before, segment)] instead of [segment]: the control operators that sat between
    the previous segment and this one ("&&", "||", ";", "|", "&", "\\n", the openers "(", "$(", "<(", ">(" and "`",
    and ")"), in order. An empty segment between two operators (`) &&`) contributes its operator to the next
    segment's tuple, and the first segment's tuple holds any operator before it. The segmentation itself is the
    same either way (#nnnn part a: the directory walk needs the joins this function otherwise discards).

    `keep_ws=True` (with `ops=True`) hands each segment's text back UNSTRIPPED. The strip throws away whether a word ends
    right at the operator (`x=$(...)`, ``''$(...)``: the substitution is glued to the word before it) or after a space
    (`x= $(...)`: it starts a word of its own), and the directory walk needs that to tell a value from a program word
    (#nnnn part a, round 7, B1)."""
    segs: list[str] = []
    ends: list[str] = []  # the operator that closed each entry of segs ("" for the last)
    buf: list[str] = []
    i = 0
    n = len(s)
    q = None  # current quote char or None
    # Heredoc openers seen on the CURRENT line, queued in encounter order
    # (real shell supports multiple `<<A <<B` redirects on one line,
    # consumed body-first in that order) -- each is (delim, tab_strip,
    # literal). Armed during NORMAL scanning (so control operators/quotes
    # elsewhere on the same line are still scanned exactly as before --
    # round-2 review BLOCKER: an earlier draft raw-appended the rest of
    # the opener's line and the delimiter's trailing text without
    # scanning them, letting `cat <<'EOF' && git checkout main` or
    # `...\nEOF; git reset --hard` smuggle a real state verb past every
    # gate). Only ACTED ON when the walk reaches the newline that ends
    # the opener's line -- never by jumping ahead.
    #
    # LITERAL vs LIVE body (round-3 review BLOCKER, same day): a heredoc
    # body is only inert file content when its delimiter is QUOTED
    # (`<<'EOF'`/`<<"EOF"`). An UNQUOTED delimiter (`<<EOF`) makes bash
    # perform parameter/command/arithmetic expansion INSIDE the body --
    # `$(...)`/backticks/`${...}` there genuinely execute, confirmed live
    # (`cat <<EOF >/dev/null\n$(id -un >&2)\nEOF` prints the real
    # username to stderr). Dropping an unquoted body unscanned, as the
    # round-2 fix did, is therefore a real gate-1/2/3 bypass, not a safe
    # widening -- a LITERAL body may still be dropped outright (neither
    # `shlex` nor a state-verb check needs to see inert text), but a
    # non-literal one must flow through the SAME character walk as
    # everything else, so a `$(`/backtick/`${` inside it still opens a
    # real, inspected segment exactly as it would outside a heredoc.
    pending_heredocs: list[tuple[str, bool, bool]] = []
    # How many `[[` conditional expressions (opened in command position) are still waiting for their bare `]]`. It is
    # never reset by an operator: `[[ -z $(cd /o; pwd) ]]` holds a `;` and `)` before its closer, and a `[[` that is
    # never closed is a syntax error the shell refuses anyway.
    dbl_open = 0
    esc_end = -1  # the index just past the last backslash pair: a character there is not at the start of a word
    redir_end = -1  # the index just past the last unquoted `<` or `>`: an `&` there belongs to the redirect (`2>&1`)
    # The unquoted braces still waiting for their `}`, innermost last: "block" for a brace group opened in command
    # position and "param" for a `${` parameter expansion (the zsh lexer reads it to its own `}` whatever spaces or `}`
    # words sit between, so a `}` there belongs to the expansion). Every other `{` (`{a,b}`, `a{`, `find -exec ... {}`) is
    # counted in `word_braces` and forgotten at the end of its word: a `}` that closes none of them and ends a word
    # closes the innermost block, and a standalone `}` word always does (#nnnn part a, round 6, B).
    brace_stack: list[str] = []
    brace_memo: dict[int, int | None] = {}  # answers of _brace_expansion_end, shared so a run of braces is read once
    word_braces = 0
    while i < n:
        c = s[i]
        if q:
            if c == "\\" and q == '"' and i + 1 < n:
                # inside double quotes a backslash escapes the next character: `\"` does not close the quote
                buf.append(s[i : i + 2])
                i += 2
                esc_end = i
                continue
            buf.append(c)
            if c == q:
                q = None
            i += 1
            continue
        if c == "\\" and i + 1 < n and s[i + 1] != "\n":
            # Outside quotes a backslash escapes the next character, which is then a literal part of its word: `\;`,
            # `\&`, `\(`, `\)`, `\'`, `\"` and `\<` are neither operators nor quotes. Without this branch the walk read
            # `echo \( ; cd T; echo \)` as a subshell, `echo \' && cd T && echo \'` as a quote, and split
            # `find . -exec rm {} \;` at its `\;`, so it tracked a different command than the shell runs (#nnnn
            # part a, round 8). A backslash-newline is a line continuation, which `_drop_line_continuations` removes.
            buf.append(s[i : i + 2])
            i += 2
            esc_end = i
            continue
        if c == "$" and s[i + 1 : i + 2] == "'" and _ansi_c_opens(s, i):
            # An ANSI-C string `$'...'` is one quoted piece of its word, and a backslash inside it escapes the NEXT
            # character, so `$'\''` is a single quote character and not a closed pair followed by an open one: reading it
            # as `'` ... `'` swallowed everything up to the next `'` as quoted text and hid the commands in between
            # (`echo $'\'' && cd T && echo \' && git commit`; #nnnn part a, round 7, B1).
            end, _closed = _ansi_c_end(s, i)
            buf.append(s[i:end])
            i = end
            continue
        if c in ("'", '"'):
            q = c
            buf.append(c)
            i += 1
            continue
        if c == "a" and _ALWAYS_RE.match(s, i) and (not buf or (buf[-1][-1:] in _WS_CHARS and esc_end != i)) \
                and _in_command_position(buf):
            # The `always` that joins two zsh blocks (`{ try } always { cleanup }`): the block before it ends here and the
            # keyword is a segment of its own, so the `{` behind it opens a block in command position and every command
            # inside the second block is read as a command, like the first block's (#nnnn part a, round 6, B2).
            if "".join(buf).strip():
                segs.append("".join(buf))
                ends.append("")
            segs.append("always")
            ends.append("")
            buf = []
            i += len("always")
            continue
        if c in " \t\n;|&()`":
            word_braces = 0  # an argument brace belongs to its own word (`{ echo {a } always { ... }` closes at the `}`)
        if c == "{":
            # zsh reads a `{` in command position as the brace-group opener even with a word glued to it (`{cd /o}`,
            # `{eval 'cd /o'}`, `then {cd /o}`; verified in zsh 5.9), and a `}` glued to the end of a word closes the
            # group (`{ cd /o}`). A block opener ends its segment and a block closer starts a new one, so the commands
            # inside a brace group are segments of their own, in command position, as they are in `{ a; b; }` (#nnnn
            # part a, rounds 7 and 8; round 6, B2: `{ x } always { repeat 1 cd /o }` and the git verbs inside it were
            # read as arguments of the `{`). A `{` that is not in command position (`{a,b}`, `find -exec ... {}`) opens
            # no block and splits nothing; `${x}` is a parameter expansion that owns the next `}`.
            word_start = (not buf) or (buf[-1][-1:] in _WS_CHARS and esc_end != i)
            if buf and buf[-1][-1:] == "$" and esc_end != i:
                brace_stack.append("param")
            elif word_start and _in_command_position(buf) and _brace_expansion_end(s, i, brace_memo) is None:
                brace_stack.append("block")
                buf.append(c)
                segs.append("".join(buf))
                ends.append("")
                buf = []
                i += 1
                continue
            else:
                word_braces += 1
        elif c == "}":
            at_word_start = (not buf) or (buf[-1][-1:] in _WS_CHARS and esc_end != i)
            at_word_end = i + 1 >= n or s[i + 1] in _WS_CHARS + ";|&()`<>"
            if brace_stack and brace_stack[-1] == "param":
                brace_stack.pop()
            elif word_braces and not at_word_start:
                word_braces -= 1  # the `}` of `{a,b}` or of the `{}` in `find -exec rm {} \;`
            elif brace_stack and at_word_end:
                # a `}` that ends its word closes the innermost block, a standalone `}` word whatever arguments
                # carried braces earlier; a `}` in the middle of a word (`a}b`, `}x`) is an ordinary character
                brace_stack.pop()
                if "".join(buf).strip():
                    segs.append("".join(buf))
                    ends.append("")
                    buf = []
        if c == "[" and s[i : i + 2] == "[[" and s[i + 2 : i + 3] in _WS_CHARS and _in_command_position(buf):
            dbl_open += 1
        elif (
            c == "]"
            and dbl_open
            and s[i : i + 2] == "]]"
            and (not buf or (buf[-1] in _WS_CHARS and esc_end != i))
            and (i + 2 >= n or s[i + 2] in _WS_CHARS + ";|&()`<>")
        ):
            # The bare `]]` that closes a `[[`. In zsh the condition ends here, so the next WORD is in command position
            # (`if [[ x ]] then cd /o; fi`, `while [[ x ]] { cd /o }`, `if [[ x ]] cd /o`): split the segment after it so
            # that word is read as a command and not as an argument of `[[` (#nnnn part a, round 5). A `]]` followed
            # by an operator, a redirect or the end needs no split: the operator splits already.
            dbl_open -= 1
            j = i + 2
            while j < n and s[j] in " \t":
                j += 1
            if j < n and s[j] not in ";|&\n()`<>":
                segs.append("".join(buf) + "]]")
                ends.append("")
                buf = []
                i += 2
                continue
        if c == "<" and s[i : i + 2] == "<<" and s[i : i + 3] != "<<<" and not (i > 0 and s[i - 1] == "<"):
            # `<<<word` is a HERE-STRING (a single-word literal piped in,
            # no body, no terminator line at all) -- a completely
            # different construct from a heredoc and must never be
            # treated as one. Cold-review BLOCKER (2026-09-05, round 4):
            # rejecting only `<<<` at THIS check is not enough on its
            # own -- when `_HEREDOC_OPEN_RE.match` correctly fails to
            # match `<<<word` (the regex itself already rejects it), the
            # outer walk falls through, appends one `<` character, and
            # advances by 1 -- so the NEXT iteration lands on the SECOND
            # `<` of the same `<<<`, where the remaining text is
            # `<<word`, a textbook heredoc opener that matches and arms.
            # Since a here-string has no body/terminator, the body-drop
            # loop then silently consumes the rest of the command,
            # hiding a real trailing git invocation entirely -- confirmed
            # exploitable end-to-end through the real gate chain
            # (`cat <<<word\ngit checkout main` denied pre-fix, ALLOWED
            # by the round-3 fix alone). The `not (i > 0 and s[i-1] ==
            # "<")` half above is what closes THIS retry path -- it
            # blocks the second `<`'s own attempt from ever re-arming.
            m = _HEREDOC_OPEN_RE.match(s, i)
            if m:
                delim = m.group(2) or m.group(3)
                literal = m.group(2) is not None
                pending_heredocs.append((delim, m.group(0).startswith("<<-"), literal))
                buf.append(s[i : m.end()])
                i = m.end()
                continue
        two = s[i : i + 2]
        if two in ("&&", "||", "$(", "<(", ">("):
            segs.append("".join(buf))
            ends.append(two)
            buf = []
            i += 2
            continue
        if c == "\n" and pending_heredocs:
            # The opener's line has ended for real (scanned normally, not
            # jumped). A LITERAL body (every queued heredoc quoted) is
            # dropped outright, exactly as before: it is inert redirected
            # INPUT, never command argv, and `shlex.split` has no heredoc
            # concept to hand it to either way. A NON-LITERAL body (any
            # queued heredoc unquoted) is NEVER dropped -- fall through to
            # the normal walk instead, so a live `$(`/backtick/`${`
            # inside it still opens a real, inspected segment.
            #
            # KNOWN, DELIBERATELY UNFIXED IMPRECISION (round-4 cold
            # review nit, recorded so it is never mistaken for a fresh
            # bug): `all(...)` means TWO heredocs on one line
            # (`cat <<A <<'B'`) are judged together -- an unquoted `A`
            # forces BOTH bodies through the live-scan path even though
            # `B`'s own body (quoted) is genuinely inert in real bash.
            # This is a false POSITIVE (a quoted body's harmless text can
            # get surfaced as a segment, e.g. "git stash pop" typed in
            # B's inert body would now be wrongly flagged), never a false
            # negative -- it fails in the SAFE direction (more scanning,
            # never less), unlike every other bug this module has fixed
            # so far. Precise per-heredoc-in-order handling would need
            # real body consumption interleaved with re-entrant scanning,
            # which is more complexity than this rare multi-heredoc-per-
            # line shape has earned; left as a correctness footnote, not
            # a bug to chase.
            if all(literal for _delim, _tab_strip, literal in pending_heredocs):
                i += 1
                for delim, tab_strip, _literal in pending_heredocs:
                    while i < n:
                        line_end = s.find("\n", i)
                        line_end = n if line_end == -1 else line_end
                        line = s[i:line_end]
                        is_delim_line = line.strip("\t" if tab_strip else "") == delim
                        i = line_end + 1 if line_end < n else n
                        if is_delim_line:
                            break
                pending_heredocs = []
            else:
                # Non-literal: do NOT special-case the body at all --
                # clear the queue and let this newline (and every byte
                # after it, including the eventual delimiter line) fall
                # through to the plain-newline handling below, re-
                # entering the SAME outer walk one character at a time
                # like any other input. A live `$(`/backtick/`${` inside
                # the body is then caught by the identical control-
                # operator checks every other segment goes through; the
                # delimiter line itself just becomes its own harmless,
                # non-git segment (e.g. `['EOF']`) rather than being
                # specially recognized -- a real shell reader stops
                # heredoc mode there, but this gate doesn't need to
                # replicate that precisely, since text simply cannot be
                # both an inspected segment AND part of the surrounding
                # command's own argv here either way.
                pending_heredocs = []
                buf.append(c)
                i += 1
                continue
            # Whatever follows is a genuinely NEW statement in real shell
            # semantics (the newline right after the last closing
            # delimiter line is a real separator) -- close the segment
            # here rather than concatenating it onto the opener's own
            # tokens with no boundary (a real earlier bug: e.g.
            # `/tmp/notes.txtgit status` glued together with no
            # separator, which could hide a state verb in the FOLLOWING
            # statement rather than flag it).
            segs.append("".join(buf))
            ends.append("\n")
            buf = []
            continue
        if c == "&" and (redir_end == i or s[i + 1 : i + 2] == ">"):
            # The `&` of a redirect operator (`2>&1`, `>&2`, `<&3`, `>&-`, `&>f`, `&>>f`) is part of its word, not a
            # background operator: splitting there made `2>&1 git commit -am x` look like `2>` and `1 git commit -am x`,
            # which no git gate read as a commit in command position (#nnnn part a, round 8).
            buf.append(c)
            i += 1
            continue
        if c in (";", "|", "&", "`", "(", ")"):
            segs.append("".join(buf))
            ends.append(c)
            buf = []
            i += 1
            continue
        if c == "\n":
            segs.append("".join(buf))
            ends.append("\n")
            buf = []
            i += 1
            continue
        if c in "<>":
            redir_end = i + 1
        buf.append(c)
        i += 1
    # Command ends mid-heredoc-opener-line (no newline at all after the
    # last `<<DELIM` -- e.g. the whole command IS just that one line) --
    # nothing left to drop; `buf` already holds everything real.
    segs.append("".join(buf))
    ends.append("")
    if not ops:
        return [x for x in (seg.strip() for seg in segs) if x]
    out: list[tuple[tuple[str, ...], str]] = []
    pending: list[str] = []
    for text, end in zip(segs, ends):
        stripped = text.strip()
        if stripped:
            out.append((tuple(pending), text if keep_ws else stripped))
            pending = [end] if end else []
        elif end:
            pending.append(end)
    return out


def _posix_double_quote_escapes(seg: str) -> str:
    """`seg` with the backslash of `\\$`, ``\\` `` and backslash-newline removed inside double quotes, as POSIX (and zsh)
    double quotes do. `shlex.split` removes a backslash there only before `"` and `\\`, so an escaped backtick or `$` came
    through with its backslash and a body handed to a nested scan (``eval ": \\`git stash\\`"``, ``bash -c ": \\${~x}"``)
    read the backtick as a literal: the scan saw no substitution, no `${~x}` and no git, while the shell the body runs in
    does (#nnnn part a, round 9, B-1). Single quotes and backslashes outside quotes are left to shlex."""
    if "\\" not in seg or '"' not in seg:
        return seg
    out: list[str] = []
    i, n = 0, len(seg)
    quote = ""
    while i < n:
        c = seg[i]
        if quote == "'":
            out.append(c)
            if c == "'":
                quote = ""
            i += 1
        elif quote == '"':
            if c == "\\" and i + 1 < n:
                nxt = seg[i + 1]
                if nxt in "$`":
                    out.append(nxt)  # `\$` and ``\` `` are a literal `$` and backtick: the backslash goes
                elif nxt == "\n":
                    pass  # a line continuation inside double quotes vanishes
                else:
                    out.append(seg[i : i + 2])  # `\"`, `\\` (shlex reads both) and any other pair stay as written
                i += 2
                continue
            out.append(c)
            if c == '"':
                quote = ""
            i += 1
        elif c == "\\" and i + 1 < n:
            out.append(seg[i : i + 2])
            i += 2
        else:
            if c in "'\"":
                quote = c
            out.append(c)
            i += 1
    return "".join(out)


def _tokenize(seg: str):
    """shlex.split a segment; None signals an untokenizable (unbalanced) segment."""
    try:
        return shlex.split(_posix_double_quote_escapes(_decode_ansi_c_strings(seg)))
    except Exception:
        return None


# A redirection word at the head of a command (`2>/dev/null cd /o`, `>f cmd`, `</dev/null cmd`, `&>f cmd`, `<<EOF cmd`):
# the shell strips it, with its target, before it looks for the program, so it must not be read as the program. The
# OP form (`>`, `2>`, `&>`) takes the next token as its target; any other form carries its target in the same word.
_LEAD_REDIRECT_RE = re.compile(r"^(?:\d*(?:>>?\|?|<<<|<<-?|<>|<&|<|>&)|&>>?\|?)")
_LEAD_REDIRECT_OP_RE = re.compile(r"^(?:\d*(?:>>?\|?|<<<|<<-?|<>|<&|<|>&)|&>>?\|?)$")


def _strip_prefix(tokens: list[str]) -> list[str]:
    """Drop leading ENV=val assignments (git_guard.sh strip_prefix()) and leading redirections.

    A leading token is an assignment when it has no leading dash, contains '=',
    and its name part is an identifier (alphanumeric or underscore). GIT_DIR=x
    qualifies. A leading redirection (`2>/dev/null`, `> f`, `</dev/null`, `&>f`) goes with its target: the shell
    removes it before it finds the program, and it may stand before, between or after the assignments, so `2>/dev/null
    cd /o` runs `cd` (#nnnn part a, round 7: a redirection in command position hid the program from every gate
    that unwraps). The first token that is neither ends the prefix.
    """
    idx = 0
    n = len(tokens)
    while idx < n:
        t = tokens[idx]
        if "=" in t and not t.startswith("-"):
            name = t.split("=", 1)[0]
            if name and all(ch.isalnum() or ch == "_" for ch in name):
                idx += 1
                continue
        if _LEAD_REDIRECT_RE.match(t):
            idx += 2 if _LEAD_REDIRECT_OP_RE.match(t) else 1
            continue
        break
    return tokens[min(idx, n):]


def _scan_git_globals(tokens: list[str]) -> tuple[int | None, list[str | None]]:
    """For tokens whose argv0 basename is 'git': (index of the subcommand token or None, the `-C` values given
    before it, in order; None stands for a `-C` whose value is missing). Only GLOBAL options count: `-C` after the
    subcommand belongs to the subcommand (`git commit -C HEAD` reuses a message, it changes no directory), and the
    values of -c, --git-dir, --work-tree and --namespace are skipped, not read as the subcommand or a -C."""
    dirs: list[str | None] = []
    i = 1
    n = len(tokens)
    while i < n:
        t = tokens[i]
        if _LEAD_REDIRECT_RE.match(t):
            # a redirection between `git` and its subcommand (`git 2>&1 commit -am x`) is removed by the shell with its
            # target; it is neither the subcommand nor a global option (#nnnn part a, round 8)
            i += 2 if _LEAD_REDIRECT_OP_RE.match(t) else 1
            continue
        if t == "-C":
            dirs.append(tokens[i + 1] if i + 1 < n else None)
            i += 2
            continue
        if t == "-c":
            i += 2
            continue
        # --attr-source, --config-env and --super-prefix take a value too (`--attr-source HEAD merge`): left
        # out, the value was read as the subcommand and every later gate looked at the wrong word.
        if t.startswith(("--git-dir", "--work-tree", "--namespace", "--attr-source", "--config-env",
                         "--super-prefix")):
            if "=" in t:
                i += 1
            else:
                i += 2
            continue
        if t in (
            "--no-pager",
            "--paginate",
            "-p",
            "--bare",
            "--literal-pathspecs",
            "--no-optional-locks",
        ):
            i += 1
            continue
        if t.startswith("-c"):  # -ck=v form (rare)
            i += 1
            continue
        if t.startswith("-"):
            # unknown global flag; skip one token conservatively
            i += 1
            continue
        return i, dirs
    return None, dirs


def _strip_git_globals(tokens: list[str]) -> list[str]:
    """Given tokens whose argv0 basename is 'git', drop the global option-args
    (-C DIR, -c k=v, --git-dir[=X], --work-tree[=X], --namespace[=X], and other
    leading global flags) and return ["git", <subcommand>, <subargs...>].

    Ported from git_guard.sh resolve_git_sub(), but returns the reconstructed
    git argv (with "git" at position 0 followed by subcommand + its args) so the
    public git_segments() contract yields a full git argv per segment. Returns
    an empty list when no subcommand token is found (bare `git`).
    """
    i, _dirs = _scan_git_globals(tokens)
    if i is None:
        return []
    # tokens[i] is the subcommand; return git + subcommand + its args
    return ["git", tokens[i]] + tokens[i + 1 :]


# Anchored on the RAW command text deliberately: _split_segments discards the
# joining operators ('cd /a && git…', 'cd /a; git…', 'cd /a || git…' and the
# subshell form all yield identical segment lists — verified by execution,
# 2026-09-07 plan review for #nnnn), so operator-aware cd detection CANNOT
# be built on the segment list. Only '&&' guarantees the cd succeeded before
# anything after it runs; every other join falls back to the event cwd.
_LEADING_CD_RE = re.compile(
    r'^\s*cd\s+((?:"[^"]*")|(?:\'[^\']*\')|(?:[^\s;|&<>]+))\s*&&\s*'
)


def _leading_cd_dir(command: str, cwd: str) -> str | None:
    """Directory established by leading `cd <dir> && ` prefix(es), or None.

    Consumes one or more leading `cd <literal> &&` prefixes from the RAW
    command text (multi-`cd`: last wins). Returns None — caller falls back to
    the event cwd, bit-for-bit today's behavior — whenever the prefix is
    absent or unsafe to interpret: a join other than `&&` (`;`, `||`, `&`),
    a leading subshell `(`, `cd -` (OLDPWD is unknowable here), or a dir
    token still containing `$` or a backtick after quote-stripping. `~` is
    expanded (deterministic for this process); a relative dir joins against
    `cwd`. A nonexistent dir is still returned: with `&&` the real shell runs
    nothing after the failed cd, and the caller's repo resolution then
    degrades to the no-repo path — an allow over a command that executes
    nothing (#nnnn, plan-reviewed 2026-09-07).
    """
    try:
        base = None
        rest = command
        while True:
            m = _LEADING_CD_RE.match(rest)
            if not m:
                break
            tok = m.group(1)
            if (tok.startswith('"') and tok.endswith('"')) or (
                tok.startswith("'") and tok.endswith("'")
            ):
                tok = tok[1:-1]
            if not tok or tok == "-" or "$" in tok or "`" in tok:
                return None
            tok = os.path.expanduser(tok)
            if not os.path.isabs(tok):
                tok = os.path.join(base or cwd or ".", tok)
            base = tok
            rest = rest[m.end():]
        # A-1 (dual-review regression): an UNCONSUMED `cd` after the last
        # `&&`-joined one means a mixed join follows (`cd /a && cd /b ; git…`)
        # — the real shell may end up in /b while `base` still says /a.
        # Returning the stale base would resolve a THIRD, wrong directory;
        # bail to the event-cwd fallback instead, keeping the docstring's
        # "non-&& joins fall back" promise true even mid-chain.
        if base is not None and re.match(r"\s*cd\s", rest):
            return None
        return base
    except Exception:
        return None


def effective_git_cwd(command: str, cwd: str) -> str:
    """The directory a `git` invocation in `command` actually targets: `resolve_git_cwd(command, cwd)[0]`.

    Callers that must know whether the directory could be read use `resolve_git_cwd`; this keeps the contract
    every other caller relies on, a path that is never worse than `cwd` and never raises. When the command's own
    text does not say (a `$VAR`, a `;`-joined cd, two commits in two places), it is the old reader's answer: a
    leading `cd <dir> && ` prefix (see `_leading_cd_dir`) or `cwd`.
    """
    return resolve_git_cwd(command, cwd)[0]


# The git variables that choose a repository, a work tree or an object store. A read that names its own git
# directory (or asks git which repo a directory is in) removes them from its environment so none can redirect it.
GIT_REPO_ENV = frozenset(
    {
        "GIT_DIR",
        "GIT_WORK_TREE",
        "GIT_COMMON_DIR",
        "GIT_INDEX_FILE",
        "GIT_OBJECT_DIRECTORY",
        "GIT_ALTERNATE_OBJECT_DIRECTORIES",
        "GIT_NAMESPACE",
        "GIT_CEILING_DIRECTORIES",
        "GIT_DISCOVERY_ACROSS_FILESYSTEM",
        "GIT_PREFIX",
        "GIT_REPLACE_REF_BASE",
    }
)


def git_toplevel(where: str) -> str:
    """The realpath'd `git rev-parse --show-toplevel` at `where`, or "" when it cannot be resolved (not a repo,
    a bare repo or a git directory with no work tree, no git, timeout). Like `git_common_dir`, the repo-choosing
    GIT_* variables (GIT_REPO_ENV) are removed from git's environment. Never raises."""
    try:
        proc = subprocess.run(
            ["git", "-C", where or ".", "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
            timeout=15,
            env={**{k: v for k, v in os.environ.items() if k not in GIT_REPO_ENV}, "GIT_TERMINAL_PROMPT": "0"},
        )
        out = (proc.stdout or "").strip()
        if proc.returncode != 0 or not out:
            return ""
        return os.path.realpath(os.path.join(where or ".", out))
    except Exception:
        return ""


def git_common_dir(where: str) -> str:
    """The realpath'd `git rev-parse --git-common-dir` at `where`, or "" when it
    cannot be resolved (not a repo, no git, timeout).

    The one identity every worktree of a repo shares: the main tree, each linked
    worktree (a lane) and any subdirectory of either all report the SAME common
    dir, while two unrelated repos never do. file_claims keys a commit's real
    paths on it (claim_key), so the contest is "same file of the same repo"
    across worktrees. git prints the path relative to `where` for a main tree
    (".git") and absolute for a linked one, so it is joined onto `where` before
    the realpath; realpath also collapses a symlinked spelling of the repo.
    The repo-choosing GIT_* variables (GIT_REPO_ENV) are removed from git's environment, so an inherited
    GIT_DIR cannot name another repo's identity (the `claim-key` CLI runs from lane.sh). Never raises.
    """
    try:
        proc = subprocess.run(
            ["git", "-C", where or ".", "rev-parse", "--git-common-dir"],
            capture_output=True,
            text=True,
            timeout=15,
            env={**{k: v for k, v in os.environ.items() if k not in GIT_REPO_ENV}, "GIT_TERMINAL_PROMPT": "0"},
        )
        out = (proc.stdout or "").strip()
        if proc.returncode != 0 or not out:
            return ""
        return os.path.realpath(os.path.join(where or ".", out))
    except Exception:
        return ""


# Shared command unwrapping for the gates that read a segment's real program: git_segments() (gates 1 and 2,
# and gates 3-4 through it), pretooluse_bash gate 2b, block_process_env_listing (gate 1d) and
# outward_action_gate.find_outward() (gate 7). They all use these tables and helpers so a wrapper one gate
# sees through cannot hide a command from another (#nnnn).
#
# `noglob`, `nocorrect` and `-` are zsh's precommand modifiers (the Bash tool's shell is zsh): each runs the command
# that follows IN THE CURRENT SHELL, so `noglob git stash` is `git stash`. They are control words here, read once for
# every gate that unwraps (#nnnn part a, B1 round 3: only the commit-directory walk used to strip them, and
# `noglob git stash`, `- git push origin main` and `nocorrect git commit` walked past gates 1, 3b and 7).
# `repeat N cmd` is the fourth (a launcher that takes one count, PASSTHROUGH_POSITIONALS), below.
CONTROL_WORDS = frozenset({"{", "}", "!", "if", "then", "elif", "else", "do", "while", "until", "(", ")",
                           "coproc", "noglob", "nocorrect", "-"})
# What `coproc NAME` may be followed by for NAME to be the coprocess's name: bash reads the word after `coproc` as
# a name only when a compound command follows it (`coproc NAME { ...; }`, `coproc NAME if ...`); before a simple
# command that word is the command itself (`coproc NAME git stash` runs a program called NAME). `(` and `((` are
# listed for completeness; the segment splitter already cuts at a parenthesis.
_COPROC_COMPOUND_OPENERS = frozenset({"{", "(", "((", "[[", "if", "while", "until", "for", "case", "select"})
# Words that may stand before a command and leave it in command position (`_in_command_position`).
_CMDPOS_PREFIX_WORDS = CONTROL_WORDS | {"time", "command", "builtin", "exec", "repeat"}
PASSTHROUGH_PROGRAMS = frozenset({"env", "command", "sudo", "time", "nohup", "exec", "builtin", "nice", "timeout",
                                  "stdbuf", "ionice", "npx", "bunx", "caffeinate", "script", "unbuffer", "taskset",
                                  "chrt", "setsid", "repeat"})
# Pass-through flags that take a separate value (`sudo -u root git push`, `nice -n 5 ...`), so the value is
# not mistaken for the wrapped program. The launchers `caffeinate`, `script`, `unbuffer`, `taskset`, `chrt` and
# `setsid` (#nnnn part c; gate 1d used to keep its own list of them) are read strictly: see
# PASSTHROUGH_BOOL_FLAGS and _scan_all_words.
PASSTHROUGH_VALUE_FLAGS = {
    "sudo": frozenset({"-u", "--user", "-g", "--group", "-C", "--close-from", "-D", "--chdir", "-h", "--host",
                       "-p", "--prompt", "-r", "--role", "-t", "--type", "-U", "--other-user", "-T",
                       "--command-timeout", "-R", "--chroot", "-c", "--login-class"}),
    "nice": frozenset({"-n", "--adjustment"}),
    "timeout": frozenset({"-s", "--signal", "-k", "--kill-after"}),
    "env": frozenset({"-u", "--unset", "-C", "--chdir", "-P"}),
    "ionice": frozenset({"-c", "--class", "-n", "--classdata"}),
    "npx": frozenset({"-p", "--package"}),
    "bunx": frozenset({"-p", "--package"}),
    "stdbuf": frozenset({"-i", "--input", "-o", "--output", "-e", "--error"}),
    "time": frozenset({"-f", "--format", "-o", "--output"}),
    "exec": frozenset({"-a"}),
    "caffeinate": frozenset({"-t", "-w"}),
    "script": frozenset({"-t"}),  # BSD: seconds between flushes. util-linux's -c/--command is in CMD_FLAGS.
    "chrt": frozenset({"-T", "--sched-runtime", "-P", "--sched-period", "-D", "--sched-deadline"}),
}
# Long options of the same programs that take NO value, so a prefix rule never reads `sudo --login git push`
# as `--login-class git`: an exact match wins, and a prefix that also fits one of these is not given a value.
PASSTHROUGH_FLAG_LONGS = {
    "sudo": frozenset({"--login", "--shell", "--preserve-env", "--set-home", "--non-interactive", "--background",
                       "--edit", "--list", "--reset-timestamp", "--remove-timestamp", "--validate", "--version",
                       "--help", "--stdin", "--askpass", "--bell", "--preserve-groups"}),
    "env": frozenset({"--ignore-environment", "--null", "--debug", "--help", "--version", "--default-signal",
                      "--ignore-signal", "--block-signal", "--list-signal-handling"}),
    "timeout": frozenset({"--preserve-status", "--foreground", "--verbose", "--help", "--version"}),
    "script": frozenset({"--append", "--return", "--flush", "--force", "--quiet", "--help", "--version"}),
    "taskset": frozenset({"--cpu-list", "--all-tasks", "--pid", "--help", "--version"}),
    "chrt": frozenset({"--batch", "--deadline", "--fifo", "--idle", "--other", "--rr", "--reset-on-fork", "--all-tasks",
                       "--max", "--verbose", "--pid", "--help", "--version"}),
    "setsid": frozenset({"--ctty", "--fork", "--wait", "--help", "--version"}),
}
# The short options of the launchers read strictly (#nnnn part c): every flag NOT listed here or in
# PASSTHROUGH_VALUE_FLAGS / PASSTHROUGH_CMD_FLAGS / PASSTHROUGH_FLAG_LONGS is unknown, and an unknown flag cannot be
# told apart from one that takes a value, so it fails closed (see _scan_all_words).
PASSTHROUGH_BOOL_FLAGS = {
    "caffeinate": frozenset({"-d", "-i", "-m", "-s", "-u"}),
    "script": frozenset({"-a", "-d", "-e", "-F", "-k", "-p", "-q", "-r"}),
    "unbuffer": frozenset({"-p"}),
    "taskset": frozenset({"-c", "-a", "-p"}),
    "chrt": frozenset({"-b", "-d", "-f", "-i", "-o", "-r", "-R", "-a", "-m", "-v", "-p"}),
    "setsid": frozenset({"-c", "-f", "-w"}),
}
# Positional operands a strict launcher takes before the program: `script [file]`, `taskset MASK`, `chrt PRIORITY`.
PASSTHROUGH_POSITIONALS = {"script": 1, "taskset": 1, "chrt": 1, "repeat": 1}  # zsh `repeat COUNT cmd`
# Pass-through flags whose value is itself a command (`npx -c 'git push'`, `env -S 'git push'`): read as a
# `sh -c` body, never skipped.
PASSTHROUGH_CMD_FLAGS = {"npx": frozenset({"-c", "--call"}), "env": frozenset({"-S", "--split-string"}),
                         "script": frozenset({"-c", "--command"})}
SHELL_PROGRAMS = frozenset({"bash", "sh", "zsh", "dash", "ksh"})
_SHELL_VALUE_FLAGS = frozenset({"-o", "+o", "-O", "+O", "--rcfile", "--init-file"})
# GNU and BSD xargs options that take a separate value (BSD adds -J, -R, -S). GNU's --max-lines, --replace and
# --eof take a value only after `=`, so they are no-value long options here.
_XARGS_VALUE_FLAGS = frozenset({"-I", "-n", "-L", "-P", "-s", "-d", "-E", "-a", "-J", "-R", "-S", "--arg-file",
                                "--delimiter", "--max-args", "--max-procs", "--max-chars", "--process-slot-var"})
_XARGS_FLAG_LONGS = frozenset({"--max-lines", "--replace", "--eof", "--null", "--no-run-if-empty", "--interactive",
                               "--verbose", "--exit", "--open-tty", "--show-limits", "--help", "--version"})


def wrapper_option(t: str, nxt: str | None, value_flags: frozenset[str] | set[str],
                   flag_longs: frozenset[str] | set[str] = frozenset()) -> tuple[str | None, str | None, int]:
    """(value-taking flag or None, its value, tokens used) for one wrapper option token, read the way getopt
    does: `--x=v`; `--x v`; a long prefix (`--us root` is `--user root`) that fits only value-taking options
    (an exact no-value name in `flag_longs`, such as `--login`, takes none, nor does a prefix that also fits
    one); a short group scanned left to right up to its first value-taking letter, whose value is the rest of
    the group (`-uroot`, `-S'cmd'`) or, when it is the group's last letter, the next token (`-iu ci`). A `+o`
    style token is read with its own sign."""
    if t.startswith("--"):
        name, eq, val = t.partition("=")
        if name not in value_flags and name not in flag_longs and len(name) > 2:
            fits = sorted(f for f in value_flags | flag_longs if f.startswith("--") and f.startswith(name))
            if fits and all(f in value_flags for f in fits):
                # A prefix of value-taking long options only takes a value, as getopt_long reads it.
                name = fits[0]
        if name in value_flags:
            return (name, val, 1) if eq else (name, nxt, 2)
        return None, None, 1
    for i, c in enumerate(t[1:], start=1):
        if t[0] + c in value_flags:
            if i + 1 < len(t):
                return t[0] + c, t[i + 1:], 1
            return t[0] + c, nxt, 2
    return None, None, 1


# The pass-through flags that move the wrapped program to another directory: `env -C DIR` / `--chdir=DIR` and
# `sudo -D DIR` / `--chdir=DIR`. (`sudo -C` is close-from, a file descriptor, not a directory.)
_CHDIR_FLAGS = {"env": frozenset({"-C", "--chdir"}), "sudo": frozenset({"-D", "--chdir"})}


def _launcher_flag_known(name: str, t: str) -> bool:
    """True when `t` (a flag token of the strict launcher `name`) is made only of options this launcher is known to
    have: every letter of a short group, or the name of a long option (an exact name, or a prefix of one, as
    getopt_long reads it). Anything else could take a value this reader cannot place."""
    value = PASSTHROUGH_VALUE_FLAGS.get(name, frozenset()) | PASSTHROUGH_CMD_FLAGS.get(name, frozenset())
    longs = PASSTHROUGH_FLAG_LONGS.get(name, frozenset())
    if t.startswith("--"):
        flag = t.partition("=")[0]
        return flag in value or flag in longs or (len(flag) > 2 and any(f.startswith(flag) for f in value | longs))
    known = {f[1] for f in PASSTHROUGH_BOOL_FLAGS[name] | {f for f in value if not f.startswith("--")}}
    for i, c in enumerate(t[1:], start=1):
        if c not in known:
            return False
        if "-" + c in value:  # the rest of the group (or the next token) is this flag's value
            return True
    return len(t) > 1


def _scan_all_words(tokens: list[str]) -> list[str]:
    """The argv for a strict launcher that met a flag it does not know: ["sh", "-c", ...] whose body holds the
    remaining argv from EVERY non-flag word on, one segment each, so a guarded program anywhere in it (`chrt
    --made-up 5 git stash`) is read as a command by whichever gate looks. It over-reads (a value is judged as a
    command too) and that is the intent: the alternative is guessing which word the unknown flag consumed."""
    return ["sh", "-c", "; ".join(shlex.join(tokens[i:]) for i, t in enumerate(tokens) if not t.startswith("-"))]
# A shell redirection word as shlex leaves it: an optional fd number then an operator (`2>`, `>`, `>>`, `<`,
# `<>`, `>&`, `<&`, `>|`, `<<`, `<<-`, `<<<`), or `&>` / `&>>`, with the target either attached (`2>/dev/null`,
# `2>&1`, `&>out`) or the NEXT token (`> out`, `2>& 1`). It may stand before the program word, where the
# shell treats it as a redirection and not as the program.
_LEADING_REDIRECT_WORD_RE = re.compile(r"^(?:[0-9]*(?:<<<|<<-?|<>|>>|>\||>&|<&|<|>)|&>>|&>)(.*)$", re.S)


def strip_leading_redirections(tokens: list[str]) -> list[str]:
    """Drop leading shell redirection words (with a separate target token when the target is not attached),
    so tokens[0] is the program the shell really runs. Pure."""
    i = 0
    while i < len(tokens):
        m = _LEADING_REDIRECT_WORD_RE.match(tokens[i])
        if m is None:
            break
        i += 1 if m.group(1) else 2
    return tokens[i:]


def unwrap_command(tokens: list[str]) -> list[str]:
    """Drop leading control words (`{`, `if`, `then`, `!`, ...), ENV=val prefixes and pass-through programs
    (env, sudo, time, nice, timeout, ...) with their option values, so tokens[0] is the program that really
    runs. The NAME in `coproc NAME { ...; }` goes too (a name only before a compound command: `coproc NAME git
    stash` keeps NAME as the program). A pass-through flag whose value is a command (`env -S 'git stash'`) comes back as
    ["sh", "-c", <that command and the rest>] for nested_command() to read."""
    return _unwrap(tokens, None)


def unwrap_command_chdir(tokens: list[str]) -> tuple[list[str], list[str | None]]:
    """`unwrap_command` plus the directory each wrapper moves the program to (#nnnn part a): (argv, dirs), dirs
    in wrapper order, outermost first. One wrapper contributes one entry: the last of its `env -C` / `sudo -D`
    flags wins, as the program reads them. The entry is the flag's value as written (a relative one is relative to
    the wrapper's own directory, so a nested wrapper's dir composes on the one before it), or None when the flag has
    no value. The argv is exactly what `unwrap_command` returns."""
    dirs: list[str | None] = []
    return _unwrap(tokens, dirs), dirs


def unwrap_command_launchers(tokens: list[str]) -> tuple[list[str], list[str | None], list[str]]:
    """`unwrap_command_chdir` plus the lower-cased names of the wrappers the unwrap went through, outermost first
    (`coproc` counts: it runs its command in a subshell). The directory walk needs them: `env cd /x` runs a
    separate `cd` program that moves nothing in the shell, while `command cd /x` and `time cd /x` run the builtin
    in the shell itself (#nnnn part a, B1)."""
    dirs: list[str | None] = []
    names: list[str] = []
    return _unwrap(tokens, dirs, names), dirs, names


def _unwrap(tokens: list[str], chdirs: list[str | None] | None, names: list[str] | None = None) -> list[str]:
    while True:  # every pass drops at least one token, so this ends; no pass limit to fall out of open
        while tokens and tokens[0] in CONTROL_WORDS:
            coproc = tokens[0] == "coproc"
            if coproc and names is not None:
                names.append("coproc")
            tokens = tokens[1:]
            # `coproc NAME { git stash; }`: NAME names the coprocess, it is not the program (#nnnn).
            if (coproc and len(tokens) > 1 and tokens[0] not in CONTROL_WORDS
                    and tokens[1] in _COPROC_COMPOUND_OPENERS):
                tokens = tokens[1:]
        tokens = _strip_prefix(tokens)
        if not tokens:
            break
        if tokens[0] in CONTROL_WORDS:
            continue  # `>f noglob cd /o`, `X=1 noglob cd /o`: a precommand modifier behind a redirection or assignment
        # Lower-cased: the volume is case-insensitive, so `Sudo` runs sudo.
        # zsh `=cmd` expands to the path of cmd (`=env`, `=nohup`): strip the one leading `=`.
        name = tokens[0][1:] if tokens[0].startswith("=") else tokens[0]
        name = name.rsplit("/", 1)[-1].lower()
        if name not in PASSTHROUGH_PROGRAMS:
            break
        if names is not None:
            names.append(name)
        tokens = tokens[1:]
        value_flags = PASSTHROUGH_VALUE_FLAGS.get(name, frozenset())
        cmd_flags = PASSTHROUGH_CMD_FLAGS.get(name, frozenset())
        flag_longs = PASSTHROUGH_FLAG_LONGS.get(name, frozenset())
        chdir_flags = _CHDIR_FLAGS.get(name, frozenset())
        moved = False
        moved_to: str | None = None
        strict = name in PASSTHROUGH_BOOL_FLAGS
        # `repeat` takes no options: its one operand is a count (`repeat -1 cmd` runs nothing), never a flag.
        while tokens and tokens[0].startswith("-") and name != "repeat":
            if strict and tokens[0] != "--" and not _launcher_flag_known(name, tokens[0]):
                return _scan_all_words(tokens)
            flag, value, used = wrapper_option(tokens[0], tokens[1] if len(tokens) > 1 else None,
                                               value_flags | cmd_flags, flag_longs)
            if flag in chdir_flags:
                moved, moved_to = True, value  # the last one wins, as the program reads its options
            if flag in cmd_flags and value is not None:
                if moved and chdirs is not None:
                    chdirs.append(moved_to)
                return ["sh", "-c", " ".join([value] + [shlex.quote(x) for x in tokens[used:]])]
            if tokens[0] == "--":
                tokens = tokens[1:]
                break
            tokens = tokens[used:]
        if moved and chdirs is not None:
            chdirs.append(moved_to)
        if name == "timeout" and tokens:  # `timeout [-s SIG] DURATION cmd ...`
            tokens = tokens[1:]
        tokens = tokens[PASSTHROUGH_POSITIONALS.get(name, 0):]  # `script FILE`, `taskset MASK`, `chrt PRIORITY`
    return tokens


_EMULATE_C_RE = re.compile(r"^-[A-Za-z]*c[A-Za-z]*$")  # `emulate sh -c 'cd /o'` runs its body in the current shell


def nested_command(tokens: list[str]) -> str | None:
    """The command string an unwrapped segment runs inside it, or None: a shell's `-c` body (`bash -c 'cmd'`,
    `bash -lc 'cmd'`, `sh -e -c 'cmd'`), an `eval`'s joined words, a `trap` body, the string zsh's `emulate MODE -c 'cmd'`
    runs in the CURRENT shell, or the command `xargs` runs after its options (`xargs -n 1 git stash`)."""
    if not tokens:
        return None
    name = (tokens[0][1:] if tokens[0].startswith("=") else tokens[0]).rsplit("/", 1)[-1].lower()
    rest = tokens[1:]
    if name in SHELL_PROGRAMS:
        has_c = False
        i = 0
        while len(rest) > i:
            t = rest[i]
            if t == "--":
                i += 1
                break
            if t in _SHELL_VALUE_FLAGS:
                i += 2
                continue
            if len(t) > 1 and t[0] in "-+":
                if t.startswith("--"):
                    i += 1
                    continue
                if t[0] == "-" and "c" in t[1:]:
                    has_c = True
                # Each o/O in a group takes the next word (`bash -co pipefail 'cmd'`).
                i += 1 + sum(ch in "oO" for ch in t[1:])
                continue
            break
        if has_c and i < len(rest):
            return rest[i]
        # Deliberate over-read: a `-c` anywhere (even a script's own argument) is read as a body.
        if "-c" in rest and rest.index("-c") + 1 < len(rest):
            return rest[rest.index("-c") + 1]
        return None
    if name == "eval":
        if rest and rest[0] == "--":  # `eval -- git stash`
            rest = rest[1:]
        return " ".join(rest) if rest else None
    if name == "emulate":
        # `emulate zsh -c 'git stash'`: the string runs in this shell with the mode's options (`emulate sh` switches GLOB_SUBST on),
        # so a git or gh verb in it is as live as one in an `eval` (round 9, B-2). The mode words and flags before `-c` set no body.
        for idx, t in enumerate(rest):
            if _EMULATE_C_RE.match(t):
                return rest[idx + 1] if idx + 1 < len(rest) else None
        return None
    if name == "trap":
        # `trap BODY SIGNAL...`: the body is shell text that runs later in THIS shell (a signal, `DEBUG`, `EXIT`), so a git
        # verb in it is as live as one in an `eval` (#nnnn part a, round 7). `trap -p`, `trap - SIG` and `trap` alone
        # set no body, and an empty body ignores the signal.
        if rest and rest[0] == "--":
            rest = rest[1:]
        elif rest and rest[0].startswith("-p"):
            return None
        if len(rest) >= 2 and rest[0] not in ("-", ""):
            return rest[0]
        return None
    if name == "xargs":
        while rest and rest[0].startswith("-"):
            if rest[0] == "--":
                rest = rest[1:]
                break
            _flag, _value, used = wrapper_option(rest[0], rest[1] if len(rest) > 1 else None, _XARGS_VALUE_FLAGS,
                                                 _XARGS_FLAG_LONGS)
            rest = rest[used:]
        return shlex.join(rest) if rest else None
    return None


# Fail-CLOSED signal for git_segments()'s own internal errors (distinct from the
# per-segment "\x00untokenizable" sentinel above, which means "THIS segment's
# quoting is ambiguous"). When the tokenizer itself RAISES on a command that
# mentions git, git_segments() returns this one sentinel segment instead of [],
# because [] is exactly what "no git segment" looks like and every gate reads it
# as ALLOW -- a tokenizer fault would otherwise silently disarm gates 1 and 2.
# Same ["git", <token>] shape as the untokenizable sentinel so callers that guard
# on len(argv) >= 2 / argv[1] need no new shape handling. Gates 1 and 2 turn it
# into a block with reason TOKENIZER_ERROR_REASON (CLAUDE.md section 7: they deny
# "on their own error -- fail-closed"; the original git_guard.sh did the same).
# Every other caller matches argv[1] == "commit"/"push" only and is unaffected.
TOKENIZER_ERROR_SENTINEL = "\x00tokenizer-error"
TOKENIZER_ERROR_REASON = "tokenizer-error-with-git"


# ---------------------------------------------------------------------------------------------------------------
# zsh glob qualifiers that RUN CODE (#nnnn part a, round 8, B1)
#
# A glob qualifier list is the parenthesised tail of an unquoted glob word: `*(.)`, `a.py(N)`, `*(/om[1,3])`. Two
# qualifiers run shell code in the CURRENT shell during filename generation: `e` (`*(e:'cd T':)`, `*(e{cd T})`,
# `*(e'cd T')`, any delimiter) and `+func` (`*(+cdt)`). A `cd` in that code moves the shell before the commit that
# follows, and the code can hold any git or gh verb, which no segment of the splitter ever shows to a gate (the
# splitter cuts the text at the `(`). The reader does NOT parse the qualifier's code and does not model the qualifier
# grammar: an unquoted `(` glued to a word (including after `*` or `]`) whose list holds the letter `e` or a `+` is
# "a glob qualifier that runs code", whatever the rest of the list says. That over-reads `*(m+3)` and `*.(png|jpeg)`,
# which are denied only in a command that names git or gh. Quoted text (`'(e:x:)'`, `"*(e:x:)"`) and the body of a
# quoted-delimiter heredoc are not shell text and never count; a command substitution inside double quotes is
# scanned, since it runs. The cwd resolver (`_walk_cwd`) sets `opaque` (kind B) on it, and `git_segments` appends
# CODE_QUALIFIER_SENTINEL, which gates 1 and 2 deny and `outward_action_gate.find_outward` asks about.
# ---------------------------------------------------------------------------------------------------------------
CODE_QUALIFIER_SENTINEL = "\x00glob-qualifier-code"
CODE_QUALIFIER_REASON = "zsh-glob-qualifier-code"
CODE_QUALIFIER_TEXT = (
    "zsh glob qualifier that runs code: e or + qualifier, or a variable glob-expanded under GLOB_SUBST "
    "(${~x}, $~x, setopt globsubst, emulate sh); run the git step in its own Bash call without it"
)
# A glued group is "code" when it holds the letter `e` or a `+`, OR any character that lets the qualifier LETTERS be built at
# run time or written so the letter test cannot see them: `$` (`x=e; *($x:'cd T':)`, `*($'\\145':...)`), a backtick, a quote
# (zsh drops quotes in a qualifier list: `*('e':'cd T':)` runs) or a backslash. Round 8b, B1(c): the `[e+]` test alone fired
# only when the path text happened to hold an `e`.
_QUALIFIER_CODE_RE = re.compile(r"[e+$`'\"\\]")
_ASSIGN_HEAD_RE = re.compile(r"^(?:[A-Za-z_][A-Za-z0-9_]*(?:\[[^\]]*\])?\+?)?=$")
# A backtick is NOT a word break for the glue test: `` *`:`(e:'cd T':) `` glues the group to the substitution's output
# (round 8b, B1(a)). An OPENING backtick is told from a closing one in `_qscan` (`bt_open`).
_WORD_BREAK = " \t\n;&|<>({"
# GLOB_SUBST (round 8b, B1(b)): with the option on, or in a `${~x}` / `$~x` expansion, the VALUE of an unquoted parameter is a
# glob pattern and its qualifier list runs, so `x='*(e:cd T:)'; : ${~x}` runs code although no unquoted qualifier stands in the
# text. The expansion forms are found by `_GLOBSUBST_EXP_RE`; the option by the words `setopt` / `unsetopt` / `set -o` / `emulate
# sh|ksh` (sh and ksh emulation switch GLOB_SUBST on) in `_globsubst_word`. The value of `x` is never read.
# Round 8c, B2: the leading operator run of an expansion can hold a parameter-flag group BEFORE the `~` (`${(@)~x}`, `${(s: :)~x}`,
# `${(e)~x}`), and `${(e)x}` evaluates the VALUE of x as shell text whether or not GLOB_SUBST is on. Both are found by
# `_expansion_runs_code` (lexer-style, with `_match_paren` for the group), not by a pattern that has to guess the group.
_PARAM_OPS = "=^~#+"
_FLAG_ARG_LETTERS = {"s": 1, "j": 1, "Z": 1, "I": 1, "l": 3, "r": 3}  # flags that take delimited arguments, and how many
_OPEN_TO_CLOSE = {"(": ")", "[": "]", "{": "}", "<": ">"}
_OPTIONS_TABLE_RE = re.compile(r"options(?:\[|\+?=)")
_GLOBSUBST_CMDS = frozenset({"setopt", "unsetopt", "set", "emulate"})
_OPTIONS_WRITER_WORDS = frozenset({
    "set", "typeset", "declare", "local", "export", "readonly", "integer", "float", "private", "read", "vared", "printf", "print",
})


def _match_paren(s: str, i: int) -> int:
    """Index of the `)` that closes the `(` at `s[i]`, or -1. Quotes (`'`, `"`, `$'`) and backslashes are honoured, and
    nested parentheses are counted, as the zsh lexer does when it reads a word."""
    depth, j, n = 0, i, len(s)
    while j < n:
        c = s[j]
        if c == "\\":
            j += 2
            continue
        if c == "$" and s[j + 1 : j + 2] == "'" and _ansi_c_opens(s, j):
            j = _ansi_c_end(s, j)[0]
            continue
        if c == "'":
            k = s.find("'", j + 1)
            if k < 0:
                return -1
            j = k + 1
            continue
        if c == '"':
            j += 1
            while j < n and s[j] != '"':
                j += 2 if s[j] == "\\" else 1
            j += 1
            continue
        if c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return j
        j += 1
    return -1


def _dequote_word(raw: str) -> str:
    """`raw` with quotes and backslashes removed (`s''etopt`, `"setopt"`, `\\setopt` read `setopt`)."""
    return re.sub(r"[\\'\"]", "", raw)


def _word_end(s: str, i: int) -> int:
    """Index just past the word that starts at `s[i]`, quotes honoured (a quoted blank does not end it)."""
    n = len(s)
    while i < n:
        c = s[i]
        if c == "\\":
            i += 2
        elif c == "'":
            k = s.find("'", i + 1)
            i = n if k < 0 else k + 1
        elif c == '"':
            i += 1
            while i < n and s[i] != '"':
                i += 2 if s[i] == "\\" else 1
            i += 1
        elif c in " \t\n;&|<>()`":
            return i
        else:
            i += 1
    return n


def _command_tail(s: str, i: int) -> str:
    """The text from `i` to the end of the simple command (an unquoted `;`, `&`, `|`, newline or `)`), quotes honoured."""
    n, j = len(s), i
    while j < n:
        c = s[j]
        if c == "\\":
            j += 2
        elif c == "'":
            k = s.find("'", j + 1)
            j = n if k < 0 else k + 1
        elif c == '"':
            j += 1
            while j < n and s[j] != '"':
                j += 2 if s[j] == "\\" else 1
            j += 1
        elif c in "\n;&|)":
            break
        else:
            j += 1
    return s[i:j]


def _globsubst_word(s: str, i: int) -> str:
    """For the word that starts at `s[i]`: "now" when it is `setopt` / `unsetopt` / `set -o` with an option name or letter
    built at run time (`$`, a backtick: the option cannot be read), "on" when it can switch GLOB_SUBST on (`globsubst`,
    `GLOB_SUBST`, `no_glob_subst`: case and underscores are ignored; `emulate sh|ksh|bash`, whose modes set it), else "".
    "on" is harmless until an unquoted expansion follows, which `_qscan` tracks. Over-reads `setopt noglobsubst`."""
    we = _word_end(s, i)
    word = _dequote_word(s[i:we])
    if _OPTIONS_TABLE_RE.match(word):
        # `options[globsubst]=on`, `options+=(globsubst on)`, `options[$k]=on`: a write to the zsh options table. Any write to
        # `options[...]` counts as a GLOB_SUBST enabler, the same as `setopt` (round 8c, B2b); the key is judged for
        # `globsubst`, a key built at run time cannot be read.
        raw_tail = _command_tail(s, we)
        text = word + _dequote_word(raw_tail)
        if "globsubst" in text.lower().replace("_", ""):
            return "on"
        key = word[word.find("[") + 1 : word.find("]")] if "[" in word and "]" in word else raw_tail
        return "now" if ("$" in key or "`" in key) else ""
    if word in _OPTIONS_WRITER_WORDS:
        # `set -A options globsubst on`, `typeset 'options[globsubst]=on'`, `printf -v options ...`: a builtin that assigns to the
        # parameter named by one of its words, with `options` as that word.
        raw_tail = _command_tail(s, we)
        tail = _dequote_word(raw_tail)
        if re.search(r"(?:^|\s)(?:-\w*\s+)?options(?:\[|\+?=|\s|$)", tail):
            if "globsubst" in tail.lower().replace("_", ""):
                return "on"
            if "$" in re.sub(r"'[^']*'", "", raw_tail) or "`" in raw_tail:
                return "now"
    if word not in _GLOBSUBST_CMDS:
        return ""
    raw_tail = _command_tail(s, we)
    tail = _dequote_word(raw_tail).lower()
    live = re.sub(r"'[^']*'", "", raw_tail)  # an expansion inside single quotes is inert text (`emulate zsh -c '${x}'`)
    dynamic = "$" in live or "`" in live
    if "globsubst" in tail.replace("_", ""):
        return "on"
    if word in ("setopt", "unsetopt"):
        return "now" if dynamic else ""
    if word == "emulate":
        if dynamic:
            return "now"
        return "on" if re.search(r"(?<![\w-])(?:sh|ksh|bash)(?![\w-])", tail) else ""
    return "now" if (dynamic and re.search(r"(?:^|\s)[-+]\w*o\b", tail)) else ""  # `set -o $name`


def _flags_have_e(group: str) -> bool:
    """True when a parameter-flag group (the text between the parentheses of `${(...)x}`) holds the `e` flag. Delimited flag
    arguments (`s:e:`, `j:,:`, `l:5::0:`) are skipped, so `${(s:e:)x}` is not a hit. Anything it cannot read counts as a hit."""
    k, n = 0, len(group)
    while k < n:
        ch = group[k]
        if ch == "e":
            return True
        if ch in _FLAG_ARG_LETTERS:
            for _ in range(_FLAG_ARG_LETTERS[ch]):
                if k + 1 >= n:
                    break
                open_ch = group[k + 1]
                close_ch = _OPEN_TO_CLOSE.get(open_ch, open_ch)
                end = group.find(close_ch, k + 2)
                if end < 0:
                    return True  # an argument that never closes: unreadable
                k = end
                if _FLAG_ARG_LETTERS[ch] == 1 or k + 1 >= n or group[k + 1] != open_ch:
                    break
        k += 1
    return False


def _expansion_runs_code(s: str, i: int, quoted: bool) -> bool:
    """For `s[i] == "$"`: True when the expansion that starts there runs shell text in this shell. Two forms: a parameter-flag
    group with the `e` flag (`${(e)x}`, `${(@e)x}`), which is true quoted or not, and a `~` in the leading operator run of an
    UNQUOTED expansion (`${~x}`, `$~x`, `${(@)~x}`, `${=~x}`), which turns the value into a glob pattern. The run is read the
    way the lexer reads it: operator characters, then an optional flag group, then more operators (round 8c, B2)."""
    n = len(s)
    j = i + 1
    braced = s[j : j + 1] == "{"
    if braced:
        j += 1
    while j < n:
        c = s[j]
        if c == "~" and not quoted:
            return True
        if c in _PARAM_OPS:
            j += 1
        elif c == "(" and braced:
            end = _match_paren(s, j)
            if end < 0:
                return True  # a flag group that never closes: unreadable
            if _flags_have_e(s[j + 1 : end]):
                return True
            j = end + 1
        else:
            break
    return False


def _paren_is_glued(s: str, i: int, esc_end: int, bt_open: bool) -> bool:
    """True when the `(` at `s[i]` is glued to a word, so its group is a glob qualifier list (or an extended-glob group) and
    not a subshell, an arithmetic command, `$(`, `<(` / `>(` or the start of a word. Decided from the word state the lexer
    holds, not from the previous character alone (round 8c, B1): the `>` that closes a numeric range `<->` / `<0-9>` is part of
    the word, a `{` inside a word (`/dev/fd/0{(e:..:),}`) is part of it, and a `$` is `$(` only when it is not escaped and
    not the second of a `$$` (the pid)."""
    if i == 0:
        return False
    before = s[i - 1]
    if esc_end == i:
        return True  # an escaped character (`\$`, `\ `, `\;`) is a plain word character
    if before == "$":
        k, run = i - 1, 0
        while k >= 0 and s[k] == "$":
            run += 1
            k -= 1
        bs = 0
        while k >= 0 and s[k] == "\\":
            bs += 1
            k -= 1
        if bs % 2 == 1:
            run -= 1  # the first `$` of the run is escaped
        return run % 2 == 0
    if before == ">":
        return re.search(r"<[0-9]*-[0-9]*>$", s[:i]) is not None
    if before == "{":
        return i >= 2 and s[i - 2] not in " \t\n;&|<>(" and s[i - 2] != "$"
    if before == "`":
        return not bt_open  # a closing backtick ends a word's substitution; an OPENING one starts a command line
    return before not in _WORD_BREAK


def _qscan(s: str, i: int, in_sub: bool, forced: bool = False) -> tuple[bool, int]:
    """Scan `s` from `i` as shell text for a glob qualifier that runs code; returns (found, index just past what was read).
    With `in_sub` the scan is the inside of a `$( ... )` and returns at its closing `)`. A command substitution inside
    double quotes is scanned recursively, so a quote or an apostrophe inside it (a heredoc message with `don't`) does not
    shift where the string ends. `forced` is the command-wide GLOB_SUBST state (`_text_enables_globsubst`): the option is
    shell-global, so an enabler anywhere in the text, in a quoted body or in another statement, counts from the first
    character (round 9, B-2)."""
    n = len(s)
    depth = 0
    pending: list[tuple[str, bool, bool]] = []  # heredoc openers on this line: (delimiter, tab-strip, quoted)
    esc_end = -1
    bt_open = False  # inside a backtick substitution (the next backtick closes it)
    globsubst_on = forced  # GLOB_SUBST is on (read here or anywhere in the command): an unquoted expansion may hold a qualifier
    while i < n:
        c = s[i]
        if c not in " \t\n;&|<>(`{)$" and (i == 0 or s[i - 1] in " \t\n;&|(`{"):
            gs = _globsubst_word(s, i)
            if gs == "now":
                return True, i
            globsubst_on = globsubst_on or gs == "on"
        if c == "$" and (_expansion_runs_code(s, i, False) or (globsubst_on and s[i + 1 : i + 2] not in ("'", '"'))):
            return True, i
        if c == "`":
            if globsubst_on:
                return True, i  # an unquoted substitution's output is globbed once GLOB_SUBST is on
            bt_open = not bt_open
            i += 1
            continue
        if c == "\\":
            i += 2
            esc_end = i
            continue
        if c == "$" and s[i + 1 : i + 2] == "'" and _ansi_c_opens(s, i):
            i = _ansi_c_end(s, i)[0]
            continue
        if c == "'":
            k = s.find("'", i + 1)
            if k < 0:
                return False, n  # an unterminated quote is a syntax error: nothing after it runs
            i = k + 1
            continue
        if c == '"':
            j = i + 1
            while j < n and s[j] != '"':
                if s[j] == "\\":
                    j += 2
                elif s[j] == "$" and s[j + 1 : j + 2] == "(":
                    found, j = _qscan(s, j + 2, True, forced)
                    if found:
                        return True, j
                elif s[j] == "$" and s[j + 1 : j + 2] == "{" and _expansion_runs_code(s, j, True):
                    return True, j  # `"${(e)x}"` evaluates the value of x as shell text although it is quoted
                elif s[j] == "`":
                    k = j + 1
                    while k < n and s[k] != "`":
                        k += 2 if s[k] == "\\" else 1
                    if _qscan(s[j + 1 : k], 0, False, forced)[0]:
                        return True, k
                    j = k + 1
                else:
                    j += 1
            i = j + 1
            continue
        if c == "<" and s[i : i + 2] == "<<" and s[i : i + 3] != "<<<" and not (i > 0 and s[i - 1] == "<"):
            m = _HEREDOC_OPEN_RE.match(s, i)
            if m:
                pending.append((m.group(2) or m.group(3), m.group(0).startswith("<<-"), m.group(2) is not None))
                i = m.end()
                continue
        if c == "\n" and pending:
            # the opener's line has ended: the bodies of QUOTED-delimiter heredocs are inert text (the splitter drops them
            # the same way); an unquoted body can hold live substitutions and is scanned like any other text
            i += 1
            if all(literal for _d, _t, literal in pending):
                for delim, tab_strip, _literal in pending:
                    while i < n:
                        end = s.find("\n", i)
                        end = n if end < 0 else end
                        is_delim = s[i:end].strip("\t" if tab_strip else "") == delim
                        i = end + 1 if end < n else n
                        if is_delim:
                            break
            pending = []
            continue
        if c == ")":
            if in_sub and depth == 0:
                return False, i + 1
            depth = max(depth - 1, 0)
        elif c == "(":
            before = s[i - 1] if i > 0 else ""
            glued = _paren_is_glued(s, i, esc_end, bt_open)
            if glued and before == "=":
                k = i - 1
                while k > 0 and s[k - 1] not in _WORD_BREAK:
                    k -= 1
                if _ASSIGN_HEAD_RE.match(s[k:i]):
                    glued = False  # `x=( ... )` is an array assignment and `=( ... )` a process substitution
            if glued:
                j = _match_paren(s, i)
                if j > 0 and _QUALIFIER_CODE_RE.search(s[i + 1 : j]):
                    return True, j
                if j > 0:
                    i = j + 1  # a plain group (`*(.)`, `f()`): nothing in it runs
                    continue
            depth += 1
        i += 1
    return False, n


# Where an enabler of GLOB_SUBST can stand (round 9, B-2). The option is SHELL-GLOBAL state, so the question is not "did a `setopt`
# come before this expansion in this scan" but "can the option be on at any point of this command": an enabler anywhere in the
# text counts, in a single-quoted `eval` / `trap` body, in an `emulate ... -c` string, in a child shell's `-o` flag, in a pattern
# (`setopt -m '*subst'`), or in a later statement. The text is read with quotes and backslashes removed and case and underscores
# ignored, as the option names are, and over-reads (`noglobsubst`, a `-m` message that names the option).
_GS_EMULATE_RE = re.compile(r"\bemulate\b[^\n;&|]*?(?<![\w-])(?:sh|ksh|bash)(?![\w-])")
_GS_DYNAMIC_RES = tuple(
    re.compile(r)
    for r in (
        r"\b(?:setopt|unsetopt)\b[^\n;&|]*?(?:\s-\w*m|[$`])",  # a pattern (`setopt -m '*subst'`) or an option name built at run time
        r"\b(?:set|zsh|sh|bash|ksh|emulate)\b[^\n;&|]*?[-+]\w*o\s*\S*[$`]",  # `set -o $name`, `zsh -o $name -c ...`
        r"\boptions\s*\[[^\]\n]*[$`]",  # `options[$k]=on`
        r"\boptions\b\s*\+?=[^\n;&|]*[$`]",  # `options+=($k on)`
        r"\b(?:set|typeset|declare|local|export|readonly|integer|float|private|read|vared|printf|print)\b[^\n;&|]*\boptions\b[^\n;&|]*[$`]",
    )
)


def _text_enables_globsubst(text: str) -> bool:
    """True when GLOB_SUBST may be on at some point of `text`: an enabler anywhere in it, quoted or not (see the comment above).
    The body of a quoted-delimiter heredoc is inert text and is left out. Never raises: an error reads as True."""
    try:
        try:
            text = "\n".join(_split_segments(text))  # drops literal heredoc bodies; every statement stays on a line of its own
        except Exception:
            pass
        low = _decode_ansi_c_strings(text).translate({ord(ch): None for ch in "\\'\""}).lower()
        if "globsubst" in low.replace("_", ""):
            return True
        return bool(_GS_EMULATE_RE.search(low)) or any(r.search(low) for r in _GS_DYNAMIC_RES)
    except Exception:
        return True


_QSCAN_MAX_BODY_DEPTH = 8


def _has_code_qualifier(text: str, _depth: int = 0, _forced: bool | None = None) -> bool:
    """True when `text` runs code from a glob qualifier or from a GLOB_SUBST / `(e)` expansion (see the section comment above).
    The ONE predicate every consumer reads (gates 1, 2 and 7 and the cwd resolver). It scans the text itself, then every nested
    body the text hands to a shell (`eval`, `trap`, `bash -c`, `zsh -c`, `sh -c`, `emulate ... -c`, `xargs`) with the body as the
    tokenizer reads it: a body in double quotes has had its `\\$` and ``\\` `` unescaped, so ``eval ": \\${~x}"`` is scanned
    as `: ${~x}` (round 9, B-1). GLOB_SUBST is command-wide state, taken from the whole text (round 9, B-2). Nesting past
    `_QSCAN_MAX_BODY_DEPTH` reads as True. Never raises: an internal error reads as True (fail closed)."""
    if not text:
        return False
    try:
        forced = _text_enables_globsubst(text) if _forced is None else _forced
        if _qscan(text, 0, False, forced)[0]:
            return True
        for seg in _split_segments(text):
            toks = _tokenize(seg)
            if not toks:
                continue
            toks = unwrap_command(toks)
            nested = nested_command(toks) if toks else None
            if nested is None:
                continue
            if _depth >= _QSCAN_MAX_BODY_DEPTH or _has_code_qualifier(nested, _depth + 1, forced):
                return True
        return False
    except Exception:
        return True


# ---------------------------------------------------------------------------------------------------------------
# A program word the shell builds (#nnnn cycle 2, B-R4-1; GH #nnnn)
#
# `git_segments` used to take a segment for git only when its program word's basename was `git`. A word the shell builds
# is not: `git$(:) reset --hard HEAD`, `gi${x}t branch -D main`, `$G checkout main` and ``git`` with an empty backtick pair
# run git, and `_split_segments` also cuts a word at `$(` and at a backtick, so the program word of the segment was `git`
# or `gi` and the verb sat in a segment of its own. `_dynamic_program_segments` reads the command the way the directory
# walk does (`_cwd_items`, which joins the cut pieces back with a `$__SUBST__` word where the substitution stood; two or more
# substitutions with nothing between them are one glued word and join with one marker) and
# answers the untokenizable sentinel for an item whose program word holds a `$` or a backtick (or is a brace list that
# does) and whose arguments name a GUARDED git subcommand. A dynamic program with no git subcommand behind it (`$PY
# script.py`, `"$(command -v python3)" -V`) is not touched; the `-c` body of a dynamic program is read as a shell body
# (the word may be a shell: `$SH -c '...'`) and refused only when it is, or cannot be told from, a guarded git command
# (`$X -c <such a body>` is refused whatever `$X` is: `grep -c 'git reset' log`, `python -c 'print("git reset")'`; a body that
# names no guarded git verb is allowed). What it does NOT read is
# listed in `_dynamic_program_segments`.
#
# THE REAL ENTRY: this function runs only if the hook entry reaches it. `bash_gate.sh`, the shell pre-filter in front of
# `pretooluse_bash.py`, hands the payload to python when it holds a `$` or a backtick AND a guarded subcommand word
# (its BUILT-WORD arm), as well as when it holds the literal `git`; before that arm a command with no literal `git`
# (`$G reset --hard`, `{gi${x}t,reset,--hard,HEAD}`) was fast-allowed and no gate ran. A test pipes a payload through
# the real `bash_gate.sh` and the real dispatcher for every shape in `_DYN_PROGRAMS` and `_DYN_BRACE_PROGRAMS` of
# `tests/test_block_branch_ops.py`, in every wrapper, and `tests/test_bash_gate_patterns.sh` pins the arm row by row.
# ---------------------------------------------------------------------------------------------------------------
# The subcommands the git gates guard: gate 1's state verbs (block_branch_ops.STATE_VERBS; a parity test pins that this set
# holds every one), plus `push` and `commit` (the outward and commit gates). `branch` (deletion) and `add` (bulk staging)
# are guarded only in the forms gate 1 denies, below.
_DYNAMIC_PROGRAM_SUBS = frozenset(
    {"checkout", "switch", "stash", "reset", "rebase", "worktree", "restore", "clean", "push", "commit"}
)
_BRANCH_DELETE_ARGS = frozenset({"-d", "-D", "--delete"})
_BULK_ADD_ARGS = frozenset({"-A", "--all", "-u", "--update", ".", ":/"})
_PARAM_EXPANSION_RE = re.compile(r"\$\{[^}]*\}")
_GUARDED_WORD_RE = re.compile(
    r"(?<![\w.-])(?:" + "|".join(sorted(_DYNAMIC_PROGRAM_SUBS | {"branch", "add"})) + r")(?![\w.-])"
)
# The segments `git_segments` answers when it cannot read a command: not a git argv, a signal for the gates to refuse.
_OPAQUE_SEGMENT_SENTINELS = frozenset({"\x00untokenizable", TOKENIZER_ERROR_SENTINEL, CODE_QUALIFIER_SENTINEL})
# Quotes and backslashes, removed to find a guarded word the text splits (`re''set`).
_QUOTES_RE = re.compile(r"[\\'\"]")


def _built_word(word: str) -> bool:
    """True when a program word is built by the shell: it holds a `$(`, a backtick, or a `$` in its last path component
    (`git$(:)`, `gi${x}t`, `$G`, `/usr/bin/gi${x}t`). A `$VAR` or `${VAR}` before a `/` is a directory prefix and not
    counted (`$HOME/bin/tool`, `${LANE_DIR}/bin/tool`); the contents of a `${...}` never end a path component."""
    if "`" in word or "$(" in word:
        return True
    return "$" in _PARAM_EXPANSION_RE.sub("$P", word).rsplit("/", 1)[-1]


def _dynamic_program_carries_git_subcommand(tokens: list[str]) -> bool:
    """For a command's unwrapped tokens: True when the program word is built by the shell (`_built_word`) and the
    arguments behind it name a guarded git subcommand (`_DYNAMIC_PROGRAM_SUBS`; `branch -d/-D/--delete`; a bulk `add`),
    or the word itself holds one between its expansions (`git${IFS}reset${IFS}--hard`), read the way git reads the
    arguments: its global options (`-C d`, `-c k=v`, `--no-pager`) come first and the first word after
    them is the subcommand, so `$PY script.py checkout` (the subcommand is `script.py`) is not one. A program that is a
    brace list (`{gi${x}t,reset,--hard,HEAD}`) is expanded into its pieces first; its program is the first piece."""
    if not tokens:
        return False
    word = _PARAM_EXPANSION_RE.sub("$P", tokens[0])
    rest = tokens[1:]
    is_brace_list = word.startswith("{") and ("," in word or ".." in word)
    if is_brace_list:
        pieces = [p for p in re.split(r"[{},]|\.\.", word) if p]
        if not pieces:
            return False
        word, rest = pieces[0], pieces[1:] + rest
    if not _built_word(word):
        return False
    if not is_brace_list and not any(ch.isspace() for ch in tokens[0]) and _GUARDED_WORD_RE.search(tokens[0]):
        return True  # the subcommand is in the word itself: `git${IFS}reset${IFS}--hard` is split into words by bash
    argv = _strip_git_globals(["git"] + rest)
    if len(argv) < 2:
        return False
    sub, args = argv[1], argv[2:]
    if sub in _DYNAMIC_PROGRAM_SUBS:
        return True
    if sub == "branch":
        return any(a in _BRANCH_DELETE_ARGS for a in args)
    if sub == "add":
        return any(a in _BULK_ADD_ARGS or (a.startswith("-") and not a.startswith("--") and set(a[1:]) & set("Au")) for a in args)
    return False


def _text_carries_guarded_subcommand(text: str) -> bool:
    """Coarse and fail-closed, for text the reader could not parse (an untokenizable item, nesting past the limit): the
    text builds a word (`$` or a backtick) and holds a guarded git subcommand word anywhere."""
    return ("$" in text or "`" in text) and _GUARDED_WORD_RE.search(text) is not None


def _dynamic_program_segments(command: str, depth: int) -> list[list[str]]:
    """The segments `git_segments` adds for a program word the shell builds. [["git", "\\x00untokenizable"]] when an item of
    `command` (as `_cwd_items` joins it) has such a word with a guarded git subcommand behind it
    (`_dynamic_program_carries_git_subcommand`), or has a first word the shell builds and no parse at all but holds a
    guarded subcommand word. A program word the shell builds is also read as a shell: its `-c` body is read like a
    `bash -c` body (`$SHELL -c 'git reset --hard HEAD'`). Only what a gate refuses on its merits is returned from that
    body: its real git segments (gate 1 decides on their verb), and an opaque segment (the untokenizable, tokenizer-error
    or glob-qualifier sentinel) only when the body also holds a guarded git subcommand word. So `$X -c <a body that is, or
    cannot be told from, a guarded git command>` is refused whatever `$X` turns out to be (`"$GREP" -c 'git reset' log.txt`
    with the reason of the verb, `$PY -c 'print("git reset")'` as an opaque body), and `"$PY" -c 'print("git")'`, `$PY -c 'import os; os.system("git status")'` and `"$JQ" -c
    'select(.name=="git")' f.json` are allowed. A word built by two or more substitutions with nothing between them
    (`git$(:)$(:)`, `$(echo g)$(echo it)`, a backtick pair beside a `$(`) is one built word: `_cwd_items` joins the run with one
    marker, so it reads like a word built by one substitution; so is a word built by a substitution that holds another
    (`git$(echo $(echo a))`).

    A body of a static shell, `eval`, `trap`, `emulate` or `xargs` is not read here: `git_segments` reads it as a nested
    command and this function runs again on it. NOT read: a built SUBCOMMAND behind a static `git` (`git $X --hard`,
    `git $(echo reset) --hard`), a built word in the arguments of a program that is not git, a script file, and any
    program whose name is built by something other than `$`, a backtick or `${` (a glob such as `g[i]t`, an alias, a
    function). Also NOT read, and not pinned by any deny test: a command substitution INSIDE DOUBLE QUOTES (`echo "$( gi${x}t
    reset --hard )"`; the same gap exists for a plain static `echo "$(git reset --hard)"`, which no segment walk reads), a
    built program word behind `xargs` (`xargs gi${x}t reset --hard`: xargs re-quotes its words) and a substitution
    nested inside a backtick substitution (``echo `g`:`it reset --hard` ``). Never raises: a fault reads as the coarse check
    on the whole command."""
    if "$" not in command and "`" not in command:
        return []
    try:
        out: list[list[str]] = []
        for _ops, text in _cwd_items(command):
            if not text.strip():
                continue
            toks = _tokenize(text)
            if toks is None:
                words = text.split()
                if words and _built_word(words[0]) and _text_carries_guarded_subcommand(text):
                    return [["git", "\x00untokenizable"]]
                continue
            toks = unwrap_command(toks)
            if not toks or nested_command(toks) is not None:
                continue
            if _dynamic_program_carries_git_subcommand(toks):
                return [["git", "\x00untokenizable"]]
            if _built_word(toks[0]) and not toks[0].startswith("{"):
                body = nested_command(["bash"] + toks[1:])
                if body is not None:
                    # The program word may not be a shell at all (`"$PY" -c 'print("git")'`, `"$JQ" -c 'select(.n=="git")'`,
                    # `$GREP -c 'git reset' log`): its `-c` argument is read as a shell body only for what a gate refuses
                    # on its merits. A real git segment is kept as it is (gate 1 decides on its verb). An opaque one (the
                    # untokenizable, tokenizer-error and glob-qualifier sentinels) is kept only when the body names a
                    # guarded git subcommand word, so a body that merely mentions git is not refused.
                    guarded = any(_GUARDED_WORD_RE.search(t) for t in (body, _QUOTES_RE.sub("", body)))
                    if depth < 3:
                        for seg in git_segments(body, depth + 1):
                            if len(seg) > 1 and seg[1] in _OPAQUE_SEGMENT_SENTINELS and not guarded:
                                continue
                            out.append(seg)
                    elif guarded and (_raw_mentions_git(body) or _text_carries_guarded_subcommand(body)):
                        out.append(["git", "\x00untokenizable"])
        return out
    except Exception:
        return [["git", "\x00untokenizable"]] if _text_carries_guarded_subcommand(command) else []


def git_segments(command: str, _depth: int = 0) -> list[list[str]]:
    """Tokenize a shell command into git argv segments.

    Returns a list of git argvs, one per segment of `command` that resolves to a
    git invocation. Each argv is ["git", <subcommand>, <subargs...>] with leading
    ENV=val assignments and git global options (-C, -c, --git-dir, ...) stripped,
    exactly as git_guard.sh did before it inspected the subcommand.

    Control words, ENV=val prefixes and pass-through wrappers (`env`, `sudo -u ci`,
    `nice -n 5`, `timeout 60`, `stdbuf -oL`, `command`, `exec`, ...) are unwrapped
    first (`unwrap_command`), and a nested command (`bash -c '...'`, `eval ...`,
    `xargs git ...`, `env -S '...'`) is read as its own command, up to three levels
    deep; deeper nesting that mentions git, or that names a guarded git subcommand
    behind a `$` or a backtick (`_text_carries_guarded_subcommand`: `$G reset --hard`
    at depth 4 never names git), is surfaced as the untokenizable sentinel (#nnnn;
    #nnnn cycle 2).

    Segments that are not git (argv0 basename != "git"), bare `git` with no
    subcommand, empty segments, or untokenizable segments that do NOT mention git
    as a whole word are omitted, with ONE exception: a program word the shell builds
    (`gi${x}t reset --hard`, `$G checkout main`, `{gi${x}t,reset,--hard,HEAD}`; basename
    not `git` to the test above, and often no whole word `git` at all) that has a
    guarded git subcommand behind it is surfaced as the untokenizable sentinel too
    (`_dynamic_program_segments`, called last). So the sentinel means "a git command the
    reader cannot place", and it can come from a command that holds no whole word `git`.
    An untokenizable segment that DOES mention git
    as a whole word (see `_raw_mentions_git` above — a boundary match, not a bare
    substring test) is surfaced as the sentinel ["git", "\\x00untokenizable"] so a
    caller enforcing fail-closed semantics can detect the ambiguity and block. A
    segment whose only "git"-like text is a substring
    inside a longer word (e.g. `echo 'legitimate value` — "git" only appears
    inside "legitimate") no longer trips the sentinel (fixed 2026-08-30, CSA
    #nnnn item 3b; was a bare `"git" in seg` substring test before).

    A command that names git and holds a zsh glob qualifier that runs code (`*(e:'git stash':)`, `*(+func)`) gets one more
    segment, ["git", CODE_QUALIFIER_SENTINEL]: the qualifier's code is invisible to the splitter, so gates 1 and 2 deny
    it as CODE_QUALIFIER_REASON (`_has_code_qualifier`; #nnnn part a, round 8, B1).

    Never raises. An unexpected internal error (a bug in the splitter/tokenizer)
    fails CLOSED when the command mentions git as a whole word: the result is the
    single segment ["git", TOKENIZER_ERROR_SENTINEL], which gates 1 and 2 block as
    TOKENIZER_ERROR_REASON. A command that does not mention git has nothing for a
    git gate to act on, so it still yields [] (as does an empty command).
    """
    if not command:
        return []
    try:
        result: list[list[str]] = []
        for seg in _split_segments(command):
            toks = _tokenize(seg)
            if toks is None:
                # Untokenizable segment. Only ambiguous if it mentions a real
                # git token — a whole-word match (see _raw_mentions_git
                # above), not a bare substring inside a longer word (e.g.
                # "digit", "legitimate").
                if _raw_mentions_git(seg):
                    result.append(["git", "\x00untokenizable"])
                continue
            if not toks:
                continue
            toks = unwrap_command(toks)
            if not toks:
                continue
            nested = nested_command(toks)
            if nested is not None:
                if _depth < 3:
                    result.extend(git_segments(nested, _depth + 1))
                elif _raw_mentions_git(nested) or _text_carries_guarded_subcommand(nested):
                    result.append(["git", "\x00untokenizable"])
                continue
            argv0 = toks[0]
            if argv0.startswith("{") and ("," in argv0 or ".." in argv0) and _raw_mentions_git(argv0):
                # The program word is a brace list the shell expands into the command (`{git,reset,--hard,HEAD}` runs
                # `git reset --hard HEAD`): the verb is in the word, not in a later argument, so it cannot be read here.
                # Fail closed like any untokenizable segment that names git.
                result.append(["git", "\x00untokenizable"])
                continue
            # basename of e.g. /usr/bin/git; zsh `=git` expands to that path, so one leading `=` is dropped
            base = (argv0[1:] if argv0.startswith("=") else argv0).rsplit("/", 1)[-1]
            if base != "git":
                continue
            git_argv = _strip_git_globals(toks)
            if not git_argv:
                # bare `git` with no subcommand — nothing to inspect.
                continue
            result.append(git_argv)
        if _has_code_qualifier(command) and _raw_mentions_git(command):
            # A zsh glob qualifier that runs code (`*(e:'git stash':)`, `*(+func)`) hides its code from every segment
            # above and moves the shell in place; on a command that names git the whole command is opaque. Appended, so
            # a real commit segment stays visible to the gates that read it (round 8, B1).
            result.append(["git", CODE_QUALIFIER_SENTINEL])
        # A program word the shell builds (`git$(:) reset --hard HEAD`, `gi${x}t branch -D main`, `$G checkout main`,
        # `{git$(:),reset,--hard,HEAD}`) is not `git` to the basename test above and was cut at its substitution. Last, so
        # the reasons of the segments above (a real git segment, the glob-qualifier sentinel) keep their precedence.
        result.extend(_dynamic_program_segments(command, _depth))
        return result
    except Exception:
        # Fail closed on a git-mentioning command (see TOKENIZER_ERROR_SENTINEL).
        # If the mention check itself fails we cannot rule git out, so the
        # sentinel is returned too.
        try:
            mentions_git = _raw_mentions_git(command)
        except Exception:
            mentions_git = True
        return [["git", TOKENIZER_ERROR_SENTINEL]] if mentions_git else []


# ---------------------------------------------------------------------------------------------------------------
# The directory a git command runs in (#nnnn part a)
#
# `resolve_git_cwd` walks the command's segments in order and tracks the shell's directory through every `cd`,
# every `env -C` / `sudo -D` wrapper and every GLOBAL `git -C`, entering nested bodies (`bash -c '...'`, `env -S`,
# `xargs`) as their own shell (a `cd` inside moves nothing outside) and an `eval` body as the CURRENT shell (its
# directory at the end of the body is the parent's: `eval 'cd /o' && git commit` commits in /o), and returns the
# directory of the segment that carries `git commit`.
# The directory is held as a SET of candidates, because a `cd` that is not `&&`-joined to what follows may have
# failed: `cd /o; git commit` runs in /o or in the old directory. A commit with one candidate is resolved; one with
# several, or with a directory the text cannot name (`$X`, a backtick, `~user`, a glob, `cd -`, pushd), is
# unresolved, and the dispatcher denies it (`unresolvable-commit-cwd`) rather than review the wrong repo.
# A segment right after a `||` runs only when the left side failed, so what it does to the directory is conditional:
# the directories the left side ended in stay candidates (`true || cd /x && git commit` is two places), and a `cd`
# run through an external launcher (`env cd /x`) is a child process that moves nothing.
# A cwd candidate of None below means "unknowable".
# ---------------------------------------------------------------------------------------------------------------
_CD_OPTION_RE = re.compile(r"^-[LPe@]+$")
_SUBSHELL_OPENERS = frozenset({"(", "$(", "<(", ">("})
_CONNECTORS = frozenset({"&&", "||", "|", "&", ";", "(", "$(", "<(", ">(", "`"})


def _dir_literal(tok: str | None) -> str | None:
    """A directory token read as a literal path: the path (`~` and `~/x` expanded), "" for an empty token (a
    no-op to both `cd` and `git -C`), or None when the text does not say where it points (a missing value, `$`, a
    backtick, `~user`, a glob character, a brace list)."""
    if tok is None:
        return None
    if tok == "":
        return ""
    if "$" in tok or "`" in tok or any(ch in tok for ch in "*?[{"):
        return None
    if tok.startswith("~"):
        if tok != "~" and not tok.startswith("~/"):
            return None
        return os.path.expanduser(tok)
    return tok


def _apply_dirs(cands, dirs: list[str | None]) -> frozenset:
    """Each candidate directory moved through `dirs` in order (a wrapper's chdir or a git -C): an absolute one
    replaces the candidate, a relative one joins onto it, an unreadable one makes it unknowable."""
    out = set()
    for c in cands:
        cur = c
        for raw in dirs:
            d = _dir_literal(raw)
            if d == "":
                continue
            if d is None:
                cur = None
            elif os.path.isabs(d):
                cur = d
            elif cur is None:
                cur = None
            else:
                cur = os.path.join(cur or ".", d)
        out.add(cur)
    return frozenset(out)


def _cd_dirs(argv: list[str]) -> list[str | None] | None:
    """For a `cd` program, the one directory it is told to enter as a `_apply_dirs` list; [None] when it cannot be
    read (`cd` alone, `cd -`, two operands). `cd -- /o` and `cd -P /o` are read."""
    args = argv[1:]
    while args and _CD_OPTION_RE.match(args[0]):
        args = args[1:]
    if args and args[0] == "--":
        args = args[1:]
    if len(args) != 1 or args[0] == "-":
        return [None]
    return [args[0]]


class _CwdReport:
    """What the walk found: the candidate directories of each commit segment and of each other git segment, and
    whether a segment that may be a commit could not be read at all (untokenizable, or past the nesting limit)."""

    def __init__(self) -> None:
        self.commits: list[frozenset] = []
        self.others: list[frozenset] = []
        self.unreadable = False
        self.has_function = False  # the command (or an enclosing walk's) defines a named or anonymous function
        self.def_seen = False  # a function definition stands in command position in text the walk read
        self.cd_seen = False  # a cd-like word stands in text the walk read (quoted arguments with spaces do not count)
        self.unmodelled = False  # a segment the walk could not tokenize: only a trap body's verdict reads this
        self._opaque = False

    @property
    def opaque(self) -> bool:
        """Where the call lands is unknowable: a function definition plus a cd word anywhere in the text the walk
        read (the body runs when the function is CALLED, not where the walk meets it), or any other construct the walk
        cannot model (a write to the function table, `disable`, a trap that moves the shell)."""
        return self._opaque or (self.def_seen and self.cd_seen)

    @opaque.setter
    def opaque(self, value: bool) -> None:
        self._opaque = bool(value)


_REDIRECT_RE = re.compile(r"^\d*(?:>>?|<<?|>&|<&|&>|<>)")
_REDIRECT_OP_RE = re.compile(r"^\d*(?:>>?|<<?|>&|<&|&>|<>)$")
_SUBST_WORD = "$__SUBST__"  # stands for the words a command substitution produced: unreadable by construction


def _drop_redirects(toks: list[str]) -> list[str]:
    """`toks` without redirections and their targets (`2>`, `>f`, `> f`, `<&3`), for reading a `cd`'s operands."""
    out: list[str] = []
    skip = False
    for t in toks:
        if skip:
            skip = False
        elif _REDIRECT_OP_RE.match(t):
            skip = True
        elif not _REDIRECT_RE.match(t):
            out.append(t)
    return out


def _drop_line_continuations(command: str) -> str:
    """`command` without its backslash-newline pairs, as zsh reads it: the pair is dropped wherever it stands,
    even in the middle of a word (`c\\<nl>d` is `cd`, `cd \\<nl>/o` is `cd /o`) and inside double quotes. Only
    single quotes keep it, and a backslash that is itself escaped (`\\\\<nl>`) is a literal backslash followed by a
    real newline. `_split_segments` takes the pair as a newline, which cut a `cd` off from its operand and its
    `&&` (#nnnn part a, review round 4)."""
    if "\\\n" not in command:
        return command
    out: list[str] = []
    i, n = 0, len(command)
    in_single = in_double = False
    while i < n:
        c = command[i]
        if in_single:
            out.append(c)
            if c == "'":
                in_single = False
            i += 1
        elif c == "$" and not in_double and _ansi_c_opens(command, i):
            end, _closed = _ansi_c_end(command, i)  # `$'a\\<nl>b'` keeps its pair (a newline escape), and `\\'` does not close it
            out.append(command[i:end])
            i = end
        elif c == "\\" and i + 1 < n:
            if command[i + 1] == "\n":
                i += 2  # the pair vanishes
            else:
                out.append(command[i : i + 2])  # an escaped character never opens or closes a quote
                i += 2
        else:
            if c == "'" and not in_double:
                in_single = True
            elif c == '"':
                in_double = not in_double
            out.append(c)
            i += 1
    return "".join(out)


def _subst_slot(prefix: str, ends_ws: bool) -> str:
    """Where a command substitution (`$(...)`, a backtick pair) that follows `prefix` stands in its simple command:

    "cmd"  it is the command word itself (or glued to one: ``''$(...)``, ``c$(...)``), because no real program word comes
           before it. zsh runs whatever it printed, so the walk must read a dynamic program word.
    "pre"  it is the value of an assignment (`x=$(...)`), a redirection target (`> $(...)`) or the count of `repeat`: the
           next word is still in command position.
    "arg"  a real program word came first, so it is an argument.

    The test is inverted from a list of the words that may precede a command: it scans `prefix` for the first REAL program
    word and treats the substitution as the command word unless it finds one. The words it looks through are the ones the
    shell strips before it finds the program: redirections with their targets (`2>/dev/null`, `> f`), `repeat N`,
    assignments (empty ones too: `x=`, `x= y=`), and the precommand and control words (`noglob`, `command`, `builtin`,
    `time`, `if`, `!`, `{`, ...). `ends_ws` says whether `prefix` is followed by whitespace before the substitution; when it
    is not, the last word of `prefix` is the word the substitution is glued to (#nnnn part a, round 7, B1: the old test
    listed the prefixes that make it a command word, so every other prefix fell open)."""
    words = _bare_words(prefix)
    head = words.pop() if (words and not ends_ws) else None
    skip_target = skip_count = False
    for w, bare in words:
        if skip_target:
            skip_target = False
        elif skip_count:
            skip_count = False
        elif bare and _LEAD_REDIRECT_RE.match(w):
            skip_target = _LEAD_REDIRECT_OP_RE.match(w) is not None
        elif bare and w == "repeat":
            skip_count = True
        elif bare and _ASSIGN_WORD_RE.match(w):
            continue
        else:
            v = _word_value(w, bare)
            if v == "" or v in _MOVER_PREFIX_WORDS or v in CONTROL_WORDS:
                continue
            return "arg"
    if skip_target or skip_count:
        return "pre"
    if head is not None:
        w, bare = head
        if bare and (_LEAD_REDIRECT_RE.match(w) or _ASSIGN_WORD_RE.match(w)):
            return "pre"
    return "cmd"


def _cwd_items(command: str) -> list[list]:
    """The command's [operators-before, segment] list, read for the directory walk.

    (A redirect's `&`, in `2>&1`, `>&2` and `&>f`, is part of its word for the splitter itself, so no segment starts
    at a redirect's target.) The words that follow a command substitution inside a command
    (`git -C $(pwd) commit`, ``env --chdir=`pwd` git commit``) come out of the splitter as a segment of their
    own; they are joined back onto the segment the substitution sat in, with a `$__SUBST__` word standing for what
    it produced, so a directory the substitution supplies reads as unreadable. The continuation's own entry stays
    (empty) so the operators that close the substitution still reach the walk. The splitter hands the text over with
    its whitespace (`keep_ws`), so the join is glued exactly where the source was (`--chdir=$(pwd)` is one word,
    `x= $(...)` is two) and `_subst_slot` can tell a value from a program word."""
    # The splitter drops an operator with nothing after it, so a closer at the very end (`eval '$(echo cd T)'`, a trap body
    # ending in `)`) would be lost and the substitution never settled; a trailing `&& :` gives it something to stand before
    # (and, unlike a `;` or a newline, does not make a `cd` before it look like it may have failed).
    command = _drop_line_continuations(command)
    if command.rstrip().endswith((")", "`")):
        command += " && :"
    raw = _split_segments(command, ops=True, keep_ws=True)
    items: list[list] = []
    ws_end: list[bool] = []  # parallel to `items`: the text ends in whitespace (the next operator starts a new word)
    # (opener, item the opener's text sat in, where the substitution stands: "cmd" | "pre" | "arg")
    stack: list[tuple[str, int | None, str]] = []
    alias: dict[int, int] = {}  # a continuation item whose words were merged into an earlier item -> that item

    def owner(idx: int) -> int:
        """The item that holds the command's text: a continuation item (its words were merged into an earlier item) points there."""
        while idx in alias and not items[idx][1]:
            idx = alias[idx]
        return idx

    def ctx(idx: int) -> tuple[str, bool]:
        return items[idx][1], ws_end[idx]

    for ops, rtext in raw:
        text = rtext.strip()
        lead_ws, trail_ws = rtext[:1] in " \t", rtext[-1:] in " \t"
        ops_l = list(ops)
        consumed = False  # a substitution's placeholder was merged into an earlier item together with this segment's own text
        parent_of_merge: int | None = None
        marks: list[int] = []  # operators after which a substitution that WAS the command word closed with no word after it
        prev_closed = False  # the operator just before this one closed a substitution that was an ARGUMENT or the command word: a new opener is then an argument
        # (parent, slot) of a substitution that closed with ANOTHER substitution opening right behind it (the splitter keeps no
        # text between them, whitespace included): the two are read as one glued word (`$(echo g)$(echo it)`, `git$(:)$(:)`, and
        # also `git$(:) $(:)`, which is the same command), so the second takes over the first's place and the
        # words after the pair join the command exactly as they do after a single substitution (round 3 fix, B-C2R2-1)
        carry: tuple[int | None, str] | None = None
        for j, op in enumerate(ops_l):
            was_closed, prev_closed = prev_closed, False
            if op in ("$(", "<(", ">(", "(") or (op == "`" and not (stack and stack[-1][0] == "`")):
                if carry is not None and op in ("$(", "`"):
                    parent, slot = carry
                else:
                    parent = owner(len(items) - 1) if j == 0 and items else None
                    if parent is not None:
                        slot = _subst_slot(*ctx(parent)) if op in ("$(", "`") else "arg"
                    else:
                        slot = "arg" if was_closed else "cmd"
                carry = None
                stack.append((op, parent, slot))
            elif op == ")" or op == "`":
                if not stack:
                    continue
                kind, parent, slot = stack.pop()
                nxt = ops_l[j + 1] if j + 1 < len(ops_l) else ""
                # (not for a substitution that is an assignment value, a redirect target or a `repeat` count: the splitter drops the
                # whitespace between two substitutions, and `repeat $(a) $(b)` or `> $(f) $(b)` are two words, the second in
                # command position, which the old reading keeps)
                if kind in ("$(", "`") and slot != "pre" and (nxt == "$(" or (nxt == "`" and not (stack and stack[-1][0] == "`"))):
                    carry = (parent, slot)
                    continue
                # a substitution that was only an assignment's value, a redirect target or a `repeat` count leaves the next
                # word in command position; so does the `)` of a `(x)` case pattern or subshell
                prev_closed = kind != "(" and slot != "pre"
                follows = j == len(ops_l) - 1 and bool(text)  # a word comes right after the closer
                if parent is not None and kind != "(" and not consumed and (follows or slot != "cmd"):
                    # The substitution's words join the command it sat in, as one `$__SUBST__` word with whatever follows it
                    # (`--chdir=$(pwd)`: one word). An argument that is a substitution joins even with nothing after it:
                    # `eval $(echo cd T)` must read `eval $__SUBST__`, a body built at run time. A substitution nested in another
                    # (`git -C $(dirname $(pwd)) commit`, `git$(echo $(echo a)) reset`) closes in the same segment as the outer one:
                    # each joins ITS parent, and the words after the pair join the outer parent (round 3 fix; before, the inner
                    # join blocked the outer one and the verb after it stood alone).
                    glue = " " if ws_end[parent] else ""
                    gap = " " if lead_ws else ""
                    items[parent][1] += glue + _SUBST_WORD + ((gap + text) if follows else "")
                    ws_end[parent] = trail_ws if follows else False
                    consumed = follows
                    parent_of_merge = parent
                elif follows and parent is None and kind in ("$(", "`") and not consumed and slot == "cmd":
                    # the substitution IS the command word (`$(echo cd) /o`): its words follow a program that is
                    # whatever the substitution printed, so the walk reads a dynamic program word
                    text = _SUBST_WORD + (" " if lead_ws else "") + text
                elif kind in ("$(", "`") and slot == "cmd":
                    # the substitution IS the command word and no word follows it directly (`$(echo cd /o) && git commit`,
                    # `true && $(echo cd /o); ...`, `noglob $(echo cd /o)`, `2>/dev/null $(...)`, `x= $(...)`): zsh runs
                    # whatever it printed, so the walk gets the same dynamic program word a substitution with arguments
                    # produces (#nnnn part a, round 7, B1)
                    marks.append(j)
        if marks:
            prev = 0
            for m in marks:
                items.append([ops_l[prev : m + 1], _SUBST_WORD])
                ws_end.append(False)
                prev = m + 1
            ops_l = ops_l[prev:]
        items.append([ops_l, "" if consumed else text])
        ws_end.append(trail_ws)
        if parent_of_merge is not None:
            alias[len(items) - 1] = parent_of_merge
    return items


# `chdir` is zsh's builtin synonym for `cd`.
_CD_WORD_RE = re.compile(r"(?:^|[\s;&|(){}`'\"=])(?:cd|chdir|pushd|popd)(?=$|[\s;&|(){}`'\"\\])")
# Words that can move the shell: `cd` and its synonyms, and `eval`, `source` and `.`, which run text in this shell.
_MOVES_SHELL_WORD_RE = re.compile(
    r"(?:^|[\s;&|(){}`'\"])(?:(?:cd|chdir|pushd|popd|eval|source)(?=$|[\s;&|(){}`'\"])|\.(?=\s))"
)
_CD_NAMES = ("cd", "chdir")
_DIR_UNKNOWN_BASES = ("pushd", "popd", "source", ".")  # builtins that move the shell somewhere the text does not name
# A function definition (`function f { ...; }`, `f() { ...; }`, the anonymous `() { ...; }`): its body runs when the
# function is CALLED, not where the walk meets it, so a body that holds a cd word makes the directory unknowable (CSA
# #nnnn part a, B2 and review round 4). A definition is found STRUCTURALLY, in the segments the walk reads (`_defines_function`):
# an empty `()` pair the splitter cut out of unquoted text, or a `function` word in command position. It is never found by
# a regex over the raw command, which also read the text of a `-m` message and of a heredoc body (#nnnn part a, round 7,
# B2). `functions[f]=...` and the other table writers are found in `_executed_text` below. `autoload` is not covered:
# its body is in a file the text does not name (a documented residual).
# Every way zsh lets a command WRITE the function table, or define a trap function, on text that has had its quotes and
# backslashes removed (`_dequote`), so `'functions[f]'`, `fun''ctions[f]=` and `functions\[f]` read as the plain word.
# The body goes in as a STRING the walk never judges as shell (`'\cd T'`, `"c''d T"`, `$'\x63d T'`) and runs when the
# function is called or, for `TRAPDEBUG`, `TRAPZERR` and the like, with no call at all, so the walk is opaque whatever the
# body holds. Keyed on the PARAMETER, not on one assignment syntax (#nnnn part a, round 6 B1 and round 7): any
# `functions[` (a key, however it is written), `functions=` / `functions+=`, a `${...functions...::=...}` or `:=`
# expansion, a function definition named `TRAP<SIG>` (`TRAPDEBUG() {...}`, `function TRAPDEBUG {...}`). A bare `functions`
# word handed to a builtin that writes a parameter (`set -A functions ...`, `typeset functions`, `read functions`) is
# found per segment in `_walk_cwd` (`_FUNCTIONS_WRITER_WORDS`).
# Round 8b, B3: the SAME holds for every zsh table that decides what a later word means: the alias tables (`aliases`, `galiases`,
# `saliases` and their `dis_` twins), the builtin / command / reserved-word tables (`builtins`, `commands`, `reswords`,
# `dis_builtins`, `dis_reswords`) and `options` (`options[globsubst]=on`). `aliases[x]='cd ../t'; eval x`, `set -A aliases ...`,
# `galiases[QQ]='; cd ../t;'` and `aliases[git]='git -C ../t'` are all writes the walk cannot place. One table list feeds the
# text pattern and the per-word pattern below.
_ZSH_TABLES = (
    "functions|aliases|galiases|saliases|dis_functions|dis_aliases|dis_galiases|dis_saliases|"
    "builtins|commands|reswords|dis_builtins|dis_reswords|options"
)
_FUNCTIONS_ASSIGN_RE = re.compile(
    r"(?<![\w$])(?:" + _ZSH_TABLES + r")(?:\[|\+?=)"
    r"|\$\{[^}]*(?<![\w$])(?:" + _ZSH_TABLES + r")\b[^}]*::?="
    r"|(?<![\w$-])TRAP[A-Z]+\s*\(\s*\)"
    r"|(?<![\w$-])function\s+[^;&|{]*?(?<![\w$-])TRAP[A-Z]+"
    # `${(e)x}` evaluates the VALUE of `x` as an expansion and `${(P)x}` takes it as the NAME of the parameter to use, so
    # `x='${functions[TRAPDEBUG]::=cd T}'; : ${(e)x}` writes the function table although no `functions` word stands in the
    # text. A parameter flag group holding `e` or `P` is opaque (round 7, B2). The splitter cuts at the parentheses, so the
    # text this reads has them as separate words (`${ ( e ) x}`): the pattern allows whitespace.
    r"|\$\{\s*[#^~=+]*\s*\(\s*[^)}]*[eP]"
)
# Builtins that assign to the parameter named by one of their words (`set -A functions k v`, `typeset 'functions[f]'=...`,
# `read functions`, `printf -v functions ...`, `for functions in ...`); a `functions` word among their arguments is a write.
_FUNCTIONS_WRITER_WORDS = frozenset({
    "set", "typeset", "declare", "local", "export", "readonly", "integer", "float", "private", "read", "vared",
    "printf", "print", "for", "select", "foreach", "getopts", "zparseopts",
})
_FUNCTIONS_WORD_RE = re.compile(r"^(?:" + _ZSH_TABLES + r")(?:\[.*)?(?:\+?=.*)?$")


def _param_expansions(body: str) -> list[str]:
    """The `${...}` expansions of a double-quoted string's body, braces balanced, backslashes removed, in order. An
    unbalanced `${` runs to the end of the body."""
    found: list[str] = []
    i, n = 0, len(body)
    while i < n:
        if body[i] == "\\":
            i += 2
        elif body[i] == "$" and body[i + 1 : i + 2] == "{":
            depth, j = 0, i + 1
            while j < n:
                if body[j] == "\\":
                    j += 1
                elif body[j] == "{":
                    depth += 1
                elif body[j] == "}":
                    depth -= 1
                    if depth == 0:
                        break
                j += 1
            found.append(body[i : j + 1].replace("\\", ""))
            i = j + 1
        else:
            i += 1
    return found


def _code_view(text: str) -> str:
    """`text` as the shell would run it, for the opacity tests that look for a word in command text: backslashes and
    quote characters are removed (`\\cd`, `c''d` and `"cd"` read `cd`, `'functions[f]'` reads `functions[f]`), but a quoted
    string that holds whitespace, and an escaped space, become the placeholder `Q`. Such a string can only be an
    ARGUMENT word (a `-m` message, an `echo` text, a file name), never part of a command word; shell text it carries is run
    only through `eval`, `bash -c`, `xargs`, `trap` and the like, each of which the walk reads again as a command of
    its own (#nnnn part a, round 7, B2). A quoted string without whitespace stays, since it may be a piece of a word."""
    out: list[str] = []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c == "\\" and i + 1 < n:
            out.append("Q" if text[i + 1] in " \t\n" else text[i + 1])
            i += 2
        elif c == "$" and _ansi_c_opens(text, i):
            end, closed = _ansi_c_end(text, i)
            raw = text[i + 2 : end - 1 if closed else end]
            body = _ansi_c_decode(raw)
            body = raw.replace("\\", "") if body is None else body
            out.append("Q" if any(ch in " \t\n" for ch in body) else body)
            i = end
        elif c in "'\"":
            j = i + 1
            while j < n and text[j] != c:
                j += 2 if (c == '"' and text[j] == "\\") else 1
            body = text[i + 1 : j]
            if c == '"' and any(ch in " \t\n" for ch in body):
                # A double-quoted string still EXPANDS its `${...}`: `"${functions[TRAPDEBUG]::=cd T}"` writes the function
                # table. Only single-quoted text is inert, so the expansions stay in the view (round 7, B2).
                out.append("Q" + "".join(_param_expansions(body)))
            else:
                out.append("Q" if any(ch in " \t\n" for ch in body) else body.replace("\\", ""))
            i = j + 1
        else:
            out.append(c)
            i += 1
    return "".join(out)


def _executed_text(items: list[list]) -> str:
    """The text of the command the walk reads, flat: each segment through `_code_view`, the operators the splitter cut
    out between them put back (`f() {` reads `f () {`). A literal heredoc body is not in the items at all (the splitter
    drops it), and a quoted argument is a placeholder, so a `-m` message, a heredoc body and a message file written in
    the same call never reach the opacity regexes."""
    return " ".join(
        ("".join(o if o != "\n" else ";" for o in ops) + " " + _code_view(text)) for ops, text in items
    )


def _defines_function(items: list[list]) -> bool:
    """True when the segments the walk reads DEFINE a function: an empty `()` pair among the operators the splitter cut
    out of unquoted text (`f() {`, `f ( ) {`, `'f'() {`, the anonymous `() {`), or the reserved word `function` in command
    position (`function f {`, `function f() {`, `function {`). Quoted text and heredoc bodies never produce either, so
    `git commit -m 'resolve_git_cwd() follows cd'` is no definition (#nnnn part a, round 7, B2)."""
    for ops, text in items:
        if any(a == "(" and b == ")" for a, b in zip(ops, ops[1:])):
            return True
        count = False
        for w, bare in _bare_words(text):
            if count:
                count = False
            elif not bare:
                break
            elif w == "function":
                return True
            elif w == "repeat":
                count = True
            elif not (w in _CMDPOS_PREFIX_WORDS or _ASSIGN_WORD_RE.match(w)):
                break
    return False
# Function names that change what the walk's reading of a LATER command means even when the body holds no `cd` word: `git`
# (a `git() { command git -C T "$@" }` sends every `git commit` that follows it to another repository) and every word the
# unwrap looks through to find the program (a `command() { ... }` or `env() { ... }` redefines a launcher).
_SHADOW_FUNCTION_NAMES = frozenset(PASSTHROUGH_PROGRAMS | CONTROL_WORDS | {"git", "nocorrect", "noglob"})


def _shadowing_function_defined(items: list[list]) -> bool:
    """True when the segments the walk reads define a function named `git`, a launcher word (`command`, `builtin`, `exec`,
    `env`, `sudo`, `nice`, `nohup`, `noglob`, ...) or a name the text does not spell out (an expansion or a glob). The name
    is the word(s) of the segment right before an empty `()` pair, or the words behind a `function` keyword. A function
    named anything else cannot change what a later `git` word means; its body, if it moves the shell, holds a `cd` word the
    ordinary opacity rule reads (#nnnn part a, round 7, B3)."""

    def shadows(words: list[tuple[str, bool]]) -> bool:
        for w, bare in words:
            if w in ("function", "{", "(", ")") or (bare and _ASSIGN_WORD_RE.match(w)):
                continue
            value = _word_value(w, bare).rsplit("/", 1)[-1].lower()
            if value in _SHADOW_FUNCTION_NAMES or any(ch in value for ch in "$`*?[~"):
                return True
        return False

    for k, (ops, text) in enumerate(items):
        if k > 0 and ops[:2] == ["(", ")"] and shadows(_bare_words(items[k - 1][1])):
            return True  # `git() {`, `'git' ( ) {`: the words right before the empty pair name the function
        words = _bare_words(text)
        for idx, (w, bare) in enumerate(words):
            if bare and w == "function":
                if shadows(words[idx + 1 :]):
                    return True  # `function git {`, `function f git {`, `time function git {`
                break
            if not (bare and (w in _CMDPOS_PREFIX_WORDS or _ASSIGN_WORD_RE.match(w))):
                break
    return False


# `disable` (zsh) and `enable -n` (bash) as words of a segment the walk could not tokenize.
_DISABLE_WORD_RE = re.compile(r"(?:^|[\s;&|(){}`'\"])(?:disable|enable\s+-\w*n)(?=$|[\s;&|(){}`'\"])")


# Compound commands (#nnnn part a, review round 5). A brace group, an if/while/until/for/select/case/repeat/
# foreach body, zsh's short forms (`for i (1) { ...; }`) and the anonymous function `() { ...; }` run as one command in
# a pipeline: when a `|` follows the closer (`}`, `fi`, `done`, `esac`, `end`) or an `&` does, the whole group is a
# subshell and nothing a cd inside it did survives; at the tail of a pipeline zsh runs it in the current shell, so what
# it did may or may not have happened. The per-segment rule cannot see that (the `|` sits next to the closer, not next to
# the cd), so the walk pushes its state at each group opener and settles it at the closer.
_GROUP_LOOP_KEYWORDS = frozenset({"if", "while", "until", "for", "select", "foreach", "repeat"})
_GROUP_OPENERS = _GROUP_LOOP_KEYWORDS | {"case"}
_GROUP_CLOSERS = frozenset({"fi", "done", "esac", "end"})
# words after which the next word is in command position
_GROUP_CMD_AFTER = frozenset({"!", "time", "coproc", "nocorrect", "noglob", "then", "do", "else", "elif", "{", "}"})


def _bare_words(text: str) -> list[tuple[str, bool]]:
    """`text` split on whitespace outside quotes: (word, bare), where bare is False for a word that holds a quote or a
    backslash (so a `}` inside `"x } y"` is never read as a closer)."""
    words: list[tuple[str, bool]] = []
    cur: list[str] = []
    bare = True
    started = False
    i, n = 0, len(text)
    quote = ""
    while i < n:
        c = text[i]
        if quote:
            cur.append(c)
            if c == "\\" and quote in ('"', "A") and i + 1 < n:
                cur.append(text[i + 1])  # inside double quotes and an ANSI-C string a backslash escapes the next character
                i += 1
            elif c == ("'" if quote == "A" else quote):
                quote = ""
        elif c == "$" and _ansi_c_opens(text, i):
            started = True
            bare = False
            quote = "A"
            cur.append("$'")
            i += 1
        elif c in " \t\n":
            if started:
                words.append(("".join(cur), bare))
                cur, bare, started = [], True, False
        else:
            started = True
            if c in "'\"":
                quote, bare = c, False
            elif c == "\\":
                bare = False
                if i + 1 < n:
                    cur.append(c)
                    c = text[i + 1]
                    i += 1
            cur.append(c)
        i += 1
    if started:
        words.append(("".join(cur), bare))
    return words


class _Group:
    """An open compound command on the walk's group stack: the walk's state where it opened, whether it opened as
    an element of a pipeline (`x | { ...; }`), and whether its body has started (`do`, `then`, `{`, `in`)."""

    def __init__(self, kind: str, cur: frozenset, alts: frozenset, piped: bool) -> None:
        self.kind, self.cur, self.alts, self.piped = kind, cur, alts, piped
        self.body = kind == "brace"


_REDIRECT_WORD_RE = re.compile(r"^(?:\d*(?:>>?|<<?|>&|<&|<>)|&>>?)")


def _group_events(text: str) -> list[tuple[str, str]]:
    """The compound-command words of one segment, in order: ("open", kind), ("body", ""), ("close", "") and
    ("tail", "ok" | "") closing the list, "ok" when only redirections follow the last closer."""
    events: list[tuple[str, str]] = []
    words = _bare_words(text)
    last_close = -1
    for idx, (w, bare) in enumerate(words):
        if not bare:
            continue
        cmdpos = idx == 0 or (words[idx - 1][1] and words[idx - 1][0] in _GROUP_CMD_AFTER)
        if w == "{":
            events.append(("open", "brace"))
        elif w == "}":
            events.append(("close", ""))
            last_close = idx
        elif cmdpos and w in _GROUP_OPENERS:
            events.append(("open", w))
        elif cmdpos and w in _GROUP_CLOSERS:
            events.append(("close", ""))
            last_close = idx
        elif cmdpos and w in ("do", "then"):
            events.append(("body", ""))
        elif cmdpos and w == "in":
            events.append(("body", "in"))
    ok = False
    if last_close >= 0:
        rest = words[last_close + 1 :]
        ok = True
        after_op = False
        for w, bare in rest:
            if after_op:
                after_op = False
            elif _REDIRECT_WORD_RE.match(w):
                after_op = _REDIRECT_OP_RE.match(w) is not None
            else:
                ok = False
                break
    events.append(("tail", "ok" if ok else ""))
    return events



# Wrappers that leave a builtin running in THIS shell for certain. `repeat N` does too, N times (zsh). `command` is
# not listed: zsh's `command cd /o` runs the external /usr/bin/cd and the shell does not move (verified live), while
# bash's moves it, so the walk keeps BOTH directories as candidates (`_walk_cwd`, `maybe`).
_IN_SHELL_WRAPPERS = frozenset({"builtin", "time", "repeat"})


# Bare words after which the next word is in command position although the segment has already named a program: the
# closer of a `[[ ]]` condition, a brace opener or closer, and the body keywords (`if true { cd /o }`).
_MOVER_AFTER = frozenset({"]]", "{", "}", "then", "do", "else", "elif", "!"})
_MOVER_WORDS = frozenset({"cd", "chdir", "pushd", "popd", "eval", "source", "."})
# Words that stand before a command and leave it in command position (the unwrap drops them).
# `repeat N` is one too, with its count (`_hidden_shell_mover` skips the count word).
_MOVER_PREFIX_WORDS = frozenset({"noglob", "nocorrect", "-", "command", "builtin", "exec", "time", "coproc", "repeat"})


def _word_value(word: str, bare: bool) -> str:
    """The word as the shell reads it once its quotes and backslashes are gone (`'cd'`, `\\cd` and `c"d"` are `cd`)."""
    return word if bare else re.sub(r"[\'\"\\]", "", word)


def _hidden_shell_mover(text: str) -> bool:
    """True when a segment holds a `cd`, `chdir`, `pushd`, `popd`, `eval`, `source` or `.` (or a word with an
    expansion, which may become one) in command position that is NOT the program the walk reads. The walk reads
    only the first program of a segment, so such a mover would be invisible to it.

    A word is in command position when it stands directly behind a word that leaves the next word in command position
    (`]]`, `{`, `}`, `then`, `do`, `else`, `elif`, `!`), looking through the words the shell removes before it finds the
    program: redirections with their targets (`2>/dev/null`, `> f`), `NAME=value` assignments and the precommand
    modifiers (`noglob`, `command`, `builtin`, `time`, `exec`, ...). A mover inside quotes, or an argument (`git add
    source`, `git commit -m 'fix cd'`), does not follow such a word and does not count."""
    words = _bare_words(text)
    k = 0
    while k < len(words) and words[k][1] and words[k][0] in CONTROL_WORDS:
        k += 1  # leading control words are dropped by the unwrap: the program starts after them
    if k >= len(words):
        return False
    first = True  # the next command word is the segment's own program, which the walk reads
    cmdpos = True
    dbl_open = 0  # `[[` conditions opened in command position and not yet closed
    skip_target = False
    skip_count = False
    for idx in range(k, len(words)):
        w, bare = words[idx]
        if skip_target:
            skip_target = False
            continue
        if bare and _LEAD_REDIRECT_RE.match(w):
            skip_target = _LEAD_REDIRECT_OP_RE.match(w) is not None
            continue
        if skip_count:
            skip_count = False
            continue
        if cmdpos:
            if bare and w == "repeat":
                skip_count = True  # `repeat N cmd`: the count is not the command, `cmd` stays in command position
                continue
            if bare and (_ASSIGN_WORD_RE.match(w) or w in _MOVER_PREFIX_WORDS or w in CONTROL_WORDS):
                continue  # a control keyword (`if`, `while`, `until`, `!`, ...) leaves the next word in command position
            if bare and w == "[[":
                dbl_open += 1
            if first:
                first, cmdpos = False, False  # the segment's own program: the walk reads it
            else:
                cmdpos = False
                if _word_value(w, bare) in _MOVER_WORDS or _dynamic_program(w, bare):
                    return True
        if bare and w in _MOVER_AFTER:
            if w == "]]":
                if not dbl_open:
                    continue  # a `]]` is a closer only for a `[[` in command position (`echo [[ x ]] cd`)
                dbl_open -= 1
            cmdpos = True
    return False


_TRAP_EXIT_NAMES = frozenset({"EXIT", "0", "SIGEXIT"})
_TRAP_BODY_START = "/__trap_body_start__"  # where a trap body's walk starts: any other end directory is a move


def _trap_moves_shell(argv: list[str], in_function: bool = False, depth: int = 0) -> bool:
    """True when a `trap BODY SIGNAL...` can change where the shell is before a later command, or what a later `cd`
    means, and the walk cannot tell. The body is run through the SAME resolver the top level uses (`_walk_cwd`, into a
    fresh `_CwdReport`, with the same `_cwd_items` glue, so ``$(echo c)d T``, backticks, `emulate sh -c "\\cd T"`, `eval`,
    `source`, `\\cd`, `c''d` and `builtin \\cd` are read exactly as they are at the top level). The trap moves the shell
    when that walk is opaque (`disable cd` and `enable -n cd` in the body change what a later top-level `cd` means, a
    function definition, a write to the function table), when any end candidate is unresolved, when the walk met a segment
    it could not tokenize, or when the end set differs from the start set. The same walk, not a second mover detector, so a
    construct the resolver cannot model comes out opaque and the answer fails closed (#nnnn part a, round 7, B1).

    An EXIT trap set at the top level of the line runs when the shell ends, after every command of this line, so it is
    exempt; but inside a function or an anonymous function zsh runs the EXIT trap when the function RETURNS, before the
    next command of the line, so `in_function` -- true when the walk's command defines any function -- removes the
    exemption: `() { trap $'\\x63d /o' EXIT }; git commit` runs the commit in /o (round 6, B1). `trap - SIGNAL`, `trap -p`
    and `trap` alone set no body, and zsh accepts a `--` before the body (`trap -- 'cd T' DEBUG`; round 8)."""
    args = argv[1:]
    if args and args[0] == "--":
        args = args[1:]
    elif args and args[0].startswith("-p"):
        return False
    if len(args) < 2 or args[0] == "-":
        return False
    body, signals = args[0], args[1:]
    if not in_function and all(sig.upper() in _TRAP_EXIT_NAMES for sig in signals):
        return False
    sub = _CwdReport()
    sub.has_function = in_function
    start = frozenset({_TRAP_BODY_START})
    try:
        end, alts = _walk_cwd(body, start, depth + 1, sub)
    except Exception:
        return True
    return sub.opaque or sub.unmodelled or sub.unreadable or None in end or None in alts or end != start


def _has_expansion(text: str) -> bool:
    """True when `text` holds a `$` or a backtick that the shell expands: outside single quotes and not
    backslash-escaped. The text of an `eval` is joined and run again, so an expansion in it builds the command the
    walk cannot read (`eval $X`, `eval "$X /o"`)."""
    quote = ""
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if quote == "'":
            if c == "'":
                quote = ""
        elif c == "\\":
            i += 1  # an escaped character is a literal
        elif quote == '"':
            if c == '"':
                quote = ""
            elif c in "$`":
                return True
        elif c in "'\"":
            quote = c
        elif c in "$`":
            return True
        i += 1
    return False


# A glob or brace-expansion pattern in a command word: `*`, `?`, a `[...]` set, `{a,b}`, `{1..3}`. A plain `[` (the test
# builtin), `[[`, `]]` and `{` / `}` words are not patterns.
_SUBSCRIPT_ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(?:\[[^\]]*\])?\+?=")
_GLOB_WORD_RE = re.compile(r"[*?]|\[[^\]]+\]|\{[^{}]*(?:,|\.\.)[^{}]*\}")


def _dynamic_program(word: str, bare: bool = True) -> bool:
    """True when a program word holds an expansion, so the program is whatever the expansion yields (`$X /o` with
    X=cd, `${X}`, `"$X"`, `$(echo cd)`, a backtick, `c$X`), or an unquoted glob or brace pattern, which expands to
    whatever file or word it matches (`c[d] T` with a file named `cd` in the directory, `{cd,} T`; round 8, N3). A word
    with a literal `/` names a path, never the builtin `cd`, and is not counted (`$HOME/bin/tool`). `bare=False` (the
    word has quotes in it) leaves the pattern test out; a segment's tokenized program word has lost its quotes and is
    always tested, so a quoted pattern over-denies."""
    if "/" in word:
        return False
    if "$" in word or "`" in word:
        return True
    # `name[1]=v` and `name+=v` are assignments (the `[1]` is a subscript, not a set), never a program
    return bare and _GLOB_WORD_RE.search(word) is not None and _SUBSCRIPT_ASSIGN_RE.match(word) is None


def _walk_cwd(
    command: str, start: frozenset, depth: int, rep: _CwdReport, in_sub: bool = False
) -> tuple[frozenset, frozenset]:
    """Walk `command`'s segments from `start`; returns the (directory, failed-chain directories) the walk ends in.
    A subshell-like body (`bash -c`, `xargs`) never changes its parent's; an `eval` body does (it runs in the
    current shell), so the walk of an `eval` carries that end state back into the parent's walk. `in_sub` is true when
    this text itself runs in a subshell (a `bash -c` / `xargs` body, an `eval` or `trap` inside `( ... )` or `$( ... )`
    or a pipeline), which only matters past the nesting limit (below)."""
    if _has_code_qualifier(command):
        # `*(e:'cd T':)`, `*(e{cd T})`, `*(+func)` run their code in THIS shell during filename generation, wherever the word
        # stands (a for-list, an array assignment, a function or trap body): the walk does not read the code, so where a
        # commit runs is unknowable (round 8, B1). Kind B, like a function definition.
        rep.opaque = True
    # A function definition plus a cd word in the text the walk reads, and any write to the function table or a TRAP function,
    # make the walk opaque. The body of a function runs when the function is CALLED, never where its definition stands, but the
    # splitter hands the body's segments to the walk as if they ran in place; a body move read as in-place resolves to the
    # target when the shell is still where it was, a wrong direction. Only text the shell would run as a command counts
    # (`_executed_text`, `_defines_function`): not a `-m` message, not a heredoc body, not a quoted argument (round 7, B2). The
    # flags are on the shared report, so a definition in an `eval` body and a cd outside it still meet (`_CwdReport.opaque`).
    items = _cwd_items(command)
    code = _executed_text(items)
    if _defines_function(items):
        rep.def_seen = rep.has_function = True  # an EXIT trap may now run at a function's return, in the middle of the line (B1)
    if _CD_WORD_RE.search(code):
        rep.cd_seen = True
    if _FUNCTIONS_ASSIGN_RE.search(code) or _shadowing_function_defined(items):
        rep.opaque = True  # a write to the function table, or a function named git or a launcher word (round 7, B2 and B3)
    cur = start
    alts: frozenset = frozenset()  # where a failed `&&` chain stopped: directories the next `;` may also see
    # The directories the left side of a `||` ended in when it succeeded. The segment right after the `||` runs only
    # if the left side failed, so whatever that segment does to the directory is conditional: once it is done these
    # directories are candidates again, and so they stay through every later `&&` (`A || cd /x && git commit` runs
    # the commit in /x or where A left the shell; #nnnn part a, B1).
    skipped: frozenset | None = None
    stack: list[tuple[frozenset, frozenset]] = []
    groups: list[_Group] = []  # open compound commands (brace groups, if/for/while/case bodies, ...)
    settle: tuple[_Group, bool] | None = None  # a group that closed at the end of the last segment, and whether a `|` or `&` follows it
    last_popped: _Group | None = None  # the group the previous segment closed
    always_origin: _Group | None = None  # the group closed just before an `always` keyword
    n = len(items)
    for k, (ops, text) in enumerate(items):
        if settle is not None:
            grp, after_confined = settle
            settle = None
            if after_confined:
                # a group followed by `|` (not the tail) or `&` ran in a subshell: nothing it did to the directory
                # survives, so the walk's state is the state where the group opened
                cur, alts = grp.cur, grp.alts
            elif grp.piped:
                # the group is the tail of a pipeline: zsh ran it in this shell, bash in a subshell
                cur, alts = cur | grp.cur, alts | grp.alts
        if skipped is not None:
            cur, skipped = cur | skipped, None
        prev_op = ""
        for op in ops:
            if op == "\n" and prev_op in _CONNECTORS:
                continue  # a newline after `&&`, `||`, `|`, `(` continues the list
            if op == "||":
                skipped = cur if not any(o in _SUBSHELL_OPENERS or o == "`" for o in ops) else None
            if op in (";", "\n", "||", "&"):
                cur, alts = cur | alts, frozenset()
                if op != "||":
                    skipped = None
            elif op in _SUBSHELL_OPENERS or (op == "`" and not (stack and stack[-1][0] is None)):
                # a subshell starts with the directory in force and cannot change the parent's
                stack.append((cur, alts) if op != "`" else (None, (cur, alts)))
                alts = frozenset()
            elif op == ")" or op == "`":
                if stack:
                    top = stack.pop()
                    cur, alts = top[1] if top[0] is None else top
            prev_op = op
        next_ops = items[k + 1][0] if k + 1 < n else []
        # A `coproc` brace body runs in a subshell (zsh 5.9: `coproc { cd ../o } && pwd` prints the old directory), but the
        # splitter hands its commands to the walk as if they ran in place, a wrong direction. Whatever form the body takes
        # (`coproc { cd T }`, `coproc {cd T}`, `coproc { :; } always { cd T }`), the directory is not tracked through it
        # (#nnnn part a, round 6, B3). `coproc cd T`, `coproc ( ... )` and `coproc if ...` are read by the launcher rule.
        cp_words = [w for w, b in _bare_words(text) if b]
        if "coproc" in cp_words and all(
            w in _MOVER_PREFIX_WORDS or w in CONTROL_WORDS or _ASSIGN_WORD_RE.match(w)
            for w in cp_words[: cp_words.index("coproc")]
        ) and (
            "{" in cp_words[cp_words.index("coproc") :]
            or (cp_words[-1] == "coproc" and not any(o in _SUBSHELL_OPENERS for o in next_ops))
        ):
            rep.opaque = True
        popped: _Group | None = None
        tail_ok = False
        if text == "always":
            # The `always` that joins `{ try } always { cleanup }` is one construct with the block that closed just before
            # it: a `|` or `&` after the second block confines BOTH blocks, so the second block opens with the state where
            # the first one opened (#nnnn part a, round 6, B3).
            always_origin = last_popped
        for ev, arg in _group_events(text):
            if ev == "open":
                if arg == "brace" and groups and groups[-1].kind in _GROUP_LOOP_KEYWORDS and not groups[-1].body:
                    groups[-1].body = True  # zsh short form: `for i (1) { ...; }`, `if c { ...; }`, `repeat 3 { ...; }`
                elif arg == "brace" and always_origin is not None:
                    groups.append(_Group(arg, always_origin.cur, always_origin.alts, always_origin.piped))
                else:
                    groups.append(_Group(arg, cur, alts, "|" in ops))
            elif ev == "body":
                if groups and (arg != "in" or groups[-1].kind == "case"):
                    groups[-1].body = True
            elif ev == "close":
                popped = groups.pop() if groups else None
            else:
                tail_ok = arg == "ok"
        last_popped = popped
        if text != "always":
            always_origin = None
        if popped is not None and tail_ok:
            settle = (popped, "|" in next_ops or "&" in next_ops)
        # A segment that is not the last of its pipeline, or that is followed by `&`, runs in a subshell: a cd there
        # moves nothing. The LAST command of a pipeline is a subshell in bash but runs in the current shell in zsh
        # (the Bash tool's shell), so a cd or eval there may or may not move the shell: its target is a candidate
        # next to the directory in force, and the commit becomes unresolved (#nnnn part a, B1).
        pipe_tail = "|" in ops and "|" not in next_ops and "&" not in next_ops
        confined = ("|" in ops and not pipe_tail) or "|" in next_ops or "&" in next_ops
        try:
            toks = _tokenize(text)
        except Exception:
            toks = None
        if toks is None:
            rep.unmodelled = True
            if _raw_mentions_git(text):
                rep.unreadable = True
            if _DISABLE_WORD_RE.search(text):
                rep.opaque = True  # a segment the walk cannot read that may disable the `cd` builtin (B2)
            if _MOVES_SHELL_WORD_RE.search(text) and not confined:
                # a segment the walk cannot read that holds a word which can move the shell: where the shell is
                # afterwards is unknowable (at a pipeline tail it may also stay where it was)
                alts = alts | cur
                cur = (cur | {None}) if pipe_tail else frozenset({None})
            continue
        if not toks:
            continue
        argv, chdirs, launchers = unwrap_command_launchers(toks)
        # `unwrap_command_launchers` already stripped zsh's precommand modifiers (`noglob`, `nocorrect`, `-`, and
        # `repeat N`, which it names as a launcher): they run their command in this shell, so `noglob cd /o` moves
        # it. `repeat N` runs its command N times, so a relative cd under it is unknowable.
        repeated = "repeat" in launchers
        if not argv:
            continue
        base = argv[0].rsplit("/", 1)[-1]
        if base in _FUNCTIONS_WRITER_WORDS and (base not in ("print", "printf") or "-v" in argv[1:]) and any(
            _FUNCTIONS_WORD_RE.match(t) for t in argv[1:]
        ):
            # `set -A functions TRAPDEBUG 'cd T'`, `typeset -g 'functions[f]'=...`, `read 'functions[f]'`, `printf -v
            # functions ...`, `vared functions`: a write to the function table under another syntax (round 6, B1).
            rep.opaque = True
        if base == "alias" and any("=" in t for t in argv[1:]):
            # `alias g='cd /o'; eval g` (or a later line): an alias body is shell text that runs where the alias is USED, and
            # zsh expands aliases in `eval` text and in every later line of the same parse unit, so the walk cannot place
            # the commit. Opaque, the same family as a function definition (#nnnn part a, round 7).
            rep.opaque = True
        if base == "disable" or (base == "enable" and any(re.match(r"^-[A-Za-z]*n", t) for t in argv[1:])):
            # `disable cd` (zsh) and `enable -n cd` (bash) take the builtin away: the next `cd /o` then runs the external
            # /usr/bin/cd in a child process (macOS) and the shell stays where it was, so the walk's reading of every
            # later `cd` is the wrong direction. Same family as a function definition named `cd` and a write to the
            # function table: the walk is opaque (#nnnn part a, round 6, B2).
            rep.opaque = True
        # A launcher runs its command as a separate program: `env cd /x` is /usr/bin/cd in a child process and moves
        # nothing here, and `coproc cd /x` runs in a subshell. Only `builtin`, `time` (a keyword), `repeat` and plain
        # assignment prefixes leave the builtin running in this shell. `command cd /x` is the odd one out: zsh (the Bash
        # tool's shell) runs the external /usr/bin/cd and the shell stays where it was, bash runs the builtin and it
        # moves. Which one applies is not for the walk to guess, so it keeps both directories as candidates, exactly
        # like the tail of a pipeline, and the commit is unresolved (#nnnn part a, round 7, B2).
        external = any(n not in _IN_SHELL_WRAPPERS and n != "command" for n in launchers)
        maybe = pipe_tail or (not external and "command" in launchers)
        if base == "trap" and not external and not confined and _trap_moves_shell(argv, rep.has_function, depth):
            # `trap 'cd /o' DEBUG` (or ZERR, ERR, ...) runs its body in this shell before a later command: where that
            # command runs is unknowable from here on, whatever `cd` comes after it (#nnnn part a, round 7).
            rep.opaque = True
        nested = nested_command(argv)
        start_of_segment = cur
        hidden = False
        if not confined and _hidden_shell_mover(text):
            # A cd-like word the walk did not read as this segment's program (`if true { cd /o }`, a `[[ ... ]]`
            # form the segmenter did not split, `bash -c '...' then cd`): where the shell is afterwards is unknowable,
            # so the commit is unresolved and denied rather than judged in the wrong directory. The segment is NOT
            # skipped: its nested body and its own git call are still read, so a commit it carries is still seen
            # (#nnnn part a, rounds 5 and 6).
            hidden = True
            alts = alts | cur
            cur = (cur | {None}) if maybe else frozenset({None})
        elif not confined and not external and _dynamic_program(argv[0]):
            # The program word is an expansion or a glob/brace word (`$X /o`, `"$X"`, `$(echo cd)`, `c[d] /o`): it may be `cd`,
            # and it may be `disable` / `alias` / `source`, which change what a LATER `cd` or `git` means, so a later literal
            # `cd /abs` or `git -C /abs` cannot be trusted to have run. Opaque, kind B, like the `alias` and `disable`
            # builtins the walk reads by name (round 8b, B3: `x=disable; $x cd; cd /s && git commit`).
            hidden = True
            rep.opaque = rep.opaque or not (stack or in_sub)  # in a subshell it cannot change THIS shell (`*(om[1,3])` is one)
            alts = alts | cur
            cur = (cur | {None}) if maybe else frozenset({None})
        if nested is not None and base != "emulate":
            # (`emulate MODE -c 'body'` has a body for the scanners but the walk does not read it: see `emulate_c` below)
            inner = _apply_dirs(start_of_segment, chdirs)  # the body starts where the segment did, not where its own words leave the shell
            # An `eval` or `trap` body that stands in this shell (not in a subshell, a pipeline, a background job or behind an
            # external launcher) runs in the CURRENT shell; every other body (`bash -c`, `xargs`, `env -S`) is a child process
            # and a body inside `( ... )`, `$( ... )` or a pipeline is a subshell. Its nested bodies inherit that.
            body_here = base in ("eval", "trap") and not (in_sub or stack or confined or external or chdirs)
            child_sub = not body_here
            runs_here = argv[0] == "eval" and not chdirs and not confined and not external and not hidden
            if runs_here and _has_expansion(text):
                # `eval $X`, `eval "$X /o"`: the body is built at run time, so what it does to the directory is
                # unknowable. The literal part of the body is still walked below (#nnnn part a, round 6).
                hidden = True
                runs_here = False
                rep.opaque = True  # the built body may be `disable cd` or an alias: kind B (round 8b, B3)
                alts = alts | cur
                cur = (cur | {None}) if maybe else frozenset({None})
            if depth < 3 and base == "trap":
                # A trap body runs when the trap FIRES, wherever the shell is by then (`trap 'git commit' EXIT; cd /o` commits
                # in /o), so its git calls start from an unknown directory (only an absolute `git -C` names one) and its own
                # opacity is judged by `_trap_moves_shell` above, not by walking the body into this report: a body that
                # holds `disable cd` under a top-level EXIT trap moves nothing before this line's commands (round 7 coverage).
                trap_rep = _CwdReport()
                trap_rep.has_function = rep.has_function
                _walk_cwd(nested, frozenset({None}), depth + 1, trap_rep, child_sub)
                if trap_rep.opaque:
                    # The body holds a construct the walk cannot model (an alias, a write to the function table, `disable`, a
                    # function definition next to a cd word): what `git` means INSIDE the body is then unknowable, so every
                    # git call it carries is unresolved, even one with an absolute `-C` (`trap 'alias git=...; git -C /s
                    # commit ...' EXIT`). The report's other flags below do not carry this (round 7, B2).
                    unknown = frozenset({None})
                    trap_rep.commits = [unknown for _ in trap_rep.commits]
                    trap_rep.others = [unknown for _ in trap_rep.others]
                rep.commits.extend(trap_rep.commits)
                rep.others.extend(trap_rep.others)
                rep.unreadable = rep.unreadable or trap_rep.unreadable
                rep.cd_seen = rep.cd_seen or trap_rep.cd_seen
                rep.def_seen = rep.def_seen or trap_rep.def_seen
            elif depth < 3:
                end_cur, end_alts = _walk_cwd(nested, inner, depth + 1, rep, child_sub)
                if runs_here:
                    # `eval 'cd /o' && git commit`: the eval ran in THIS shell, so the commit is in /o. Same
                    # bookkeeping as a plain `cd`: the directory before it stays a candidate for the next `;`.
                    # At the tail of a pipeline (zsh runs it here, bash in a subshell) the old directory stays a
                    # candidate for the commit as well.
                    alts = alts | end_alts | (cur if end_cur != cur else frozenset())
                    cur = (cur | end_cur) if maybe else end_cur
                    if repeated and end_cur != start_of_segment:
                        cur = frozenset({None})  # `repeat 2 eval 'cd a'`: a relative cd runs twice
            else:
                if _raw_mentions_git(nested):
                    rep.unreadable = True
                if body_here:
                    # Past the nesting limit the body is not walked, and a body that runs in THIS shell (`eval`, `trap`, and
                    # through them `emulate -c`, `source`, a function definition or a glob qualifier's code) can change what a
                    # later `cd` or `git` means without naming either word (`disable -m 'c*'`, an alias, a `trap ... DEBUG`):
                    # the walk says nothing about the directory, kind B. A body that runs in a subshell stays as it was
                    # (round 8, B2).
                    rep.opaque = True
                nested_items = _cwd_items(nested)  # past the nesting limit the body is not walked: only read for opacity
                if _CD_WORD_RE.search(_executed_text(nested_items)):
                    rep.cd_seen = True
                if _defines_function(nested_items):
                    rep.def_seen = rep.has_function = True
                if runs_here and _CD_WORD_RE.search(nested):
                    alts = alts | cur
                    cur = frozenset({None})  # a cd past the nesting limit: where the shell ends up is unknowable
            continue
        # `emulate sh -c 'cd /o'` runs its body in the current shell, like `eval`, but its body is a string the walk
        # does not read: the directory afterwards is unknowable.
        emulate_c = base == "emulate" and any(_EMULATE_C_RE.match(t) for t in argv[1:])
        if (emulate_c or base in ("source", ".")) and not external and not confined and not stack and not in_sub:
            # `emulate zsh -c '${:-disable} cd'` and `source f` (f holds `disable cd`) run code the walk never reads, in THIS
            # shell: it can change what a later `cd` or `git` means, so the walk is opaque, not just unknown-directory
            # (kind B; round 8b, B3).
            rep.opaque = True
        if external and (base in _CD_NAMES or base in _DIR_UNKNOWN_BASES or emulate_c):
            continue  # the child process moved, the shell did not
        if hidden and (base in _CD_NAMES or base in _DIR_UNKNOWN_BASES or base in ("eval",) or emulate_c):
            continue  # the directory is already unknown: this segment's own mover cannot make it known again
        if repeated and not confined and not external and base in _CD_NAMES + ("pushd", "popd", "eval"):
            alts = alts | cur
            cur = frozenset({None})  # `repeat N cd a`: the cd runs N times
            continue
        if base in _CD_NAMES and not chdirs:
            if not confined:
                alts = alts | cur
                moved = _apply_dirs(cur, _cd_dirs(_drop_redirects(argv)))
                cur = (cur | moved) if maybe else moved
            continue
        if base in _DIR_UNKNOWN_BASES or emulate_c or (base in _CD_NAMES and chdirs):
            if not confined:
                alts = alts | cur
                cur = (cur | {None}) if maybe else frozenset({None})
            continue
        if base != "git":
            continue
        i, git_dirs = _scan_git_globals(argv)
        if i is None:
            continue
        where = _apply_dirs(cur, list(chdirs) + list(git_dirs))
        (rep.commits if argv[i] == "commit" else rep.others).append(where)
    if settle is not None:
        grp, after_confined = settle
        if after_confined:
            cur, alts = grp.cur, grp.alts
        elif grp.piped:
            cur, alts = cur | grp.cur, alts | grp.alts
    if skipped is not None:
        cur = cur | skipped
    return cur, alts


def resolve_git_cwd(command: str, cwd: str) -> tuple[str, bool]:
    """(directory, resolved): where the `git commit` in `command` runs, and whether the command's text says so.

    Walks the segments in order (see the section comment above): the directory follows every `cd`, `env -C` /
    `env --chdir`, `sudo -D` / `sudo --chdir` and every GLOBAL git `-C` (those before the subcommand only; `git
    commit -C HEAD` reuses a message, it moves nothing; successive `-C` compose, as git applies them), and a
    nested body is walked as its own shell to three levels. The answer is the directory of the segment that carries
    `commit`.

    `resolved` is False when that directory is not one path: a `$VAR`, backtick, `~user`, glob or brace list, `cd
    -`, `cd` with no operand, pushd or popd, a `cd` that may have failed (`;`, newline, `||` after it: the commit
    runs in either place), two commits that run in different places, a segment that mentions git but cannot be
    tokenized, or nesting past three levels that mentions git. It is also False (kind B, opaque) when the command holds a
    zsh glob qualifier that runs code (`*(e:'cd T':)`, `*(e{...})`, `*(+func)`; `_has_code_qualifier`), or an `eval` / `trap`
    body that runs in this shell nested past three levels (a body in a subshell is not affected). The path returned then is the old reader's: a
    leading `cd <dir> && ` prefix or `cwd`. With no commit, the first other git segment's directory answers (the
    old reader's answer when it is not one path), and `resolved` is True unless a segment could not be read.
    Never raises: an internal error comes back as (`cwd`, False).
    """
    try:
        legacy = _leading_cd_dir(command, cwd) or cwd
    except Exception:
        legacy = cwd
    try:
        rep = _CwdReport()
        _walk_cwd(command, frozenset({cwd}), 0, rep)
        groups = rep.commits or rep.others[:1]
        keyed: dict[str, str] = {}
        unknown = False
        for cands in groups:
            for p in cands:
                if p is None:
                    unknown = True
                else:
                    keyed.setdefault(os.path.normpath(p), p)
        if not rep.commits and any(len(a) > 1 and a[1] == "commit" for a in git_segments(command)):
            # Structural invariant: the segmenter reads a writing commit but the walk recorded none. Some path
            # skipped the segment that carries it, so where it runs is not known (#nnnn part a, round 6).
            return legacy, False
        if rep.commits:
            if rep.unreadable or rep.opaque or unknown or len(keyed) != 1:
                return legacy, False
            return next(iter(keyed.values())), True
        if rep.unreadable:
            return legacy, False
        if groups and not unknown and len(keyed) == 1:
            return next(iter(keyed.values())), True
        return legacy, True
    except Exception:
        return legacy, False
