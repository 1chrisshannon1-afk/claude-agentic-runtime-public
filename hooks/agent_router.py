#!/usr/bin/env python3
"""agent_router.py — bring the right agent in without the operator naming it.

Auto-invocation design (agentic-systems-architect, 2026-09-28), commit 2.
Operator, verbatim: "i want agents to be called on or initiated mechanically
when/where reasonable and possible."

Two modes, one rule file (knowledge/agent_triggers.json):

  (default)  UserPromptSubmit hook. Regex-matches the operator's prompt against
             `prompt_rules`; on a match prints one short advisory line as
             hookSpecificOutput.additionalContext ("Routing hint: … bring in
             `<agent>`"). No match -> prints nothing (zero tokens).
  --path     PostToolUse Write|Edit|MultiEdit hook. Matches the edited file
             against `path_rules`; on a match prints the rule's hint, and for
             `must: true` rules records an obligation in
             ~/.claude/.agent_obligations/<session>.jsonl, which
             hooks/agent_obligations.py checks at Stop.

Never calls a model, never dispatches anything, never writes an operator card.
Anti-nag: at most one hint per (session, agent); none when the prompt already
names the agent; none when spend.jsonl shows that agent already dispatched in
this session; at most one hint per prompt. Fails open: any error, a missing rule
file, CSA_DISABLE_HOOKS=1 or ~/.claude/.router_off -> exit 0 with no output.

P2.3 (token-efficiency plan, 2026-10-14):
  - `must_when` (plan-file): the rule is `must` only when the written file names a
    HIGH-tier path (hooks/review_risk_tier.py's classifier) or has more than
    `min_lines` lines; otherwise it is `should` (hint only, no Stop obligation). A
    "names a HIGH-tier path" match covers path tokens (`hooks/x.py`, `~/.claude/hooks/`,
    `schedules/`), bare high-risk basenames (`CLAUDE.md`, `settings.json`) and the
    repo's own `security.extra_risk_keywords`.
  - `once_per_session_until_review` (agent-file): one CONSULT per review unit, not per
    edit. A unit starts at the first edit after the rule's agent was last dispatched (or
    the session's first edit) and gives one hint. EVERY distinct file edited in the unit
    still gets its own obligation row, so the Stop reminder names all of them and one
    dispatch after the last edit clears them all. The unit start, and the files already
    obligated in it, live in a marker in the router's own state (`<session>.units.json`),
    never inferred from obligation rows (a rule that records none would otherwise start
    a new unit, and re-hint, every edit; row timestamps are one-second resolution).
  - ~/.claude/.router_off (the off switch, also used for bulk edits) is honored by
    both modes; each call it silences is appended to
    ~/.claude/.agent_router_state/router_off.jsonl so the off period is on record.
    CSA_DISABLE_HOOKS=1 is honored by the settings.json command line before this
    script starts, so it leaves no row there.
"""
from __future__ import annotations

import fnmatch
import json
import os
import re
import sys
import time
from pathlib import Path

CLAUDE = Path(os.environ.get("CLAUDE_DIR") or (Path.home() / ".claude"))
RULES = CLAUDE / "knowledge" / "agent_triggers.json"
STATE_DIR = CLAUDE / ".agent_router_state"
OBLIG_DIR = CLAUDE / ".agent_obligations"
SPEND = CLAUDE / ".agent_budget" / "spend.jsonl"
CLAIMS = CLAUDE / ".agent_budget" / "claims.jsonl"
SPEND_TAIL_BYTES = 2_000_000
MAX_PROMPT_CHARS = 2000
MACHINE_PREFIXES = (
    "This session is being continued from a previous conversation",
    "Read and obey ~/.claude/schedules/",
    "<",
)
SUFFIX = " (advisory; outward acts — push, publish, post, message, spend — still need the operator's go-ahead)"


def _off() -> bool:
    return os.environ.get("CSA_DISABLE_HOOKS") == "1" or (CLAUDE / ".router_off").exists()


def _record_off(argv: list[str]) -> None:
    """Append one row noting the router was silenced (best effort, never raises)."""
    try:
        try:
            sess = str((json.loads(sys.stdin.read() or "{}")).get("session_id") or "nosession")
        except ValueError:
            sess = "nosession"
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        row = {"ts": stamp, "session": sess,
               "mode": "path" if "--path" in argv else "prompt",
               "via": "env" if os.environ.get("CSA_DISABLE_HOOKS") == "1" else ".router_off"}
        with open(STATE_DIR / "router_off.jsonl", "a", encoding="utf-8") as fh:
            fh.write(json.dumps(row) + "\n")
    except Exception:  # noqa: BLE001
        return


def _load_rules() -> dict:
    return json.loads(RULES.read_text(encoding="utf-8"))


def _safe(session: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "_", session or "nosession")[:80]


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _state_path(session: str) -> Path:
    return STATE_DIR / f"{_safe(session)}.json"


def _hinted(session: str) -> set[str]:
    try:
        return set(json.loads(_state_path(session).read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return set()


def _mark_hinted(session: str, agent: str) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    seen = _hinted(session) | {agent}
    _state_path(session).write_text(json.dumps(sorted(seen)), encoding="utf-8")


def dispatched_in_session(session: str, agent: str) -> bool:
    """True when spend.jsonl (tail) shows `agent` dispatched in `session`."""
    if not session:
        return False
    try:
        with open(SPEND, "rb") as fh:
            fh.seek(0, 2)
            size = fh.tell()
            fh.seek(max(0, size - SPEND_TAIL_BYTES))
            tail = fh.read().decode("utf-8", errors="replace")
    except OSError:
        return False
    needle_s, needle_a = f'"session": "{session}"', f'"agent_type": "{agent}"'
    return any(needle_s in ln and needle_a in ln for ln in tail.splitlines())


def dispatched_since(session: str, agent: str, ts: str) -> bool:
    """True when spend.jsonl or claims.jsonl (tail) shows `agent` dispatched in `session` at/after `ts`."""
    if not session:
        return False
    for src in (SPEND, CLAIMS):
        try:
            with open(src, "rb") as fh:
                fh.seek(0, 2)
                fh.seek(max(0, fh.tell() - SPEND_TAIL_BYTES))
                tail = fh.read().decode("utf-8", errors="replace")
        except OSError:
            continue
        for ln in tail.splitlines():
            try:
                r = json.loads(ln)
            except ValueError:
                continue
            if r.get("session") == session and r.get("agent_type") == agent and str(r.get("ts", "")) >= ts:
                return True
    return False


# A path-ish token: optional ~ / ./ ../ prefix, word-ish segments, and an optional
# trailing "/" so a directory mention ("~/.claude/hooks/", "schedules/") is one token.
# Deliberately loose: bare words match too and are filtered in names_high_tier_path().
_PATH_TOKEN = re.compile(r"(?:~|\.{0,2})?/?[\w.@-]+(?:/[\w.@-]+)*/?")
_HAS_EXT = re.compile(r"\.\w{1,5}$")


def names_high_tier_path(text: str, repo_dir: str | None = None) -> bool:
    """True when `text` mentions something review_risk_tier classifies HIGH: a file path
    (`hooks/x.py`), a directory (`~/.claude/hooks/`, `schedules/`) or a bare high-risk
    basename (`CLAUDE.md`, `settings.json`). `repo_dir` (the plan file's directory) adds
    that repo's own `security.extra_risk_keywords`, resolved only when the base list
    found nothing, so the common case spawns no subprocess."""
    try:
        import review_risk_tier as rrt  # sibling module in hooks/
    except ImportError:
        return False
    cands: set[str] = set()
    for tok in _PATH_TOKEN.findall(text):
        t = tok.rstrip(".")  # a sentence-ending period is not part of the name
        if not t:
            continue
        if "/" in t:
            if t.endswith("/") or _HAS_EXT.search(t):
                cands.add(t)
        elif t.lower() in rrt._HIGH_RISK_BASENAMES:
            cands.add(t)
    if not cands:
        return False
    paths = sorted(cands)
    if rrt.classify(paths)[0] == rrt.HIGH:
        return True
    try:
        extra = rrt._repo_extra_keywords(repo_dir) if repo_dir else ()
    except Exception:  # noqa: BLE001 - a manifest read must never fail the hook
        extra = ()
    return bool(extra) and rrt.classify(paths, extra)[0] == rrt.HIGH


def effective_must(rule: dict, path: str) -> bool:
    """`must` honoring the conditional `must_when` (high-tier paths named, or > min_lines lines)."""
    cond = rule.get("must_when")
    if not cond:
        return bool(rule.get("must"))
    real = os.path.expanduser(path)
    try:
        text = Path(real).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    if len(text.splitlines()) > int(cond.get("min_lines", 150)):
        return True
    return bool(cond.get("high_tier_paths")) and names_high_tier_path(text, os.path.dirname(real))


def _units_path(session: str) -> Path:
    return STATE_DIR / f"{_safe(session)}.units.json"


def _unit_states(session: str) -> dict:
    """rule id -> {"start": ts the session's current review unit began, "paths": [absolute
    paths already given an obligation row in it]}."""
    try:
        data = json.loads(_units_path(session).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_unit_states(session: str, states: dict) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    _units_path(session).write_text(json.dumps(states, sort_keys=True), encoding="utf-8")


def _begin_review_unit(session: str, rule: dict) -> None:
    states = _unit_states(session)
    states[rule["id"]] = {"start": _now(), "paths": []}
    _write_unit_states(session, states)


def _new_review_unit(session: str, rule: dict) -> bool:
    """For a once-per-unit rule: True when no unit has started this session, or the rule's
    agent was dispatched since the current one began (a review happened, so the next edit
    starts a new unit). Reads only the router's unit marker, never the obligation rows."""
    unit = _unit_states(session).get(rule["id"])
    start = unit.get("start") if isinstance(unit, dict) else None
    if not isinstance(start, str) or not start:
        return True
    return dispatched_since(session, rule["agent"], start)


def _claim_unit_path(session: str, rule: dict, abs_path: str) -> bool:
    """Mark `abs_path` as obligated in the current unit. True the first time (the caller
    then writes its obligation row), False for a repeat edit of the same file. Tracked in
    the unit marker rather than by comparing row timestamps, which have one-second
    resolution and would drop a legitimate re-obligation made in the same second."""
    states = _unit_states(session)
    unit = states.get(rule["id"])
    if not isinstance(unit, dict):
        unit = states[rule["id"]] = {"start": _now(), "paths": []}
    paths = unit.get("paths")
    if not isinstance(paths, list):
        paths = unit["paths"] = []
    if abs_path in paths:
        return False
    paths.append(abs_path)
    _write_unit_states(session, states)
    return True


def match_prompt(prompt: str, rules: dict) -> dict | None:
    text = prompt or ""
    for rule in rules.get("prompt_rules", []):
        if any(re.search(p, text, re.I) for p in rule.get("not", [])):
            continue
        anys, alls = rule.get("any", []), rule.get("all", [])
        ok_any = (not anys) or any(re.search(p, text, re.I) for p in anys)
        ok_all = all(re.search(p, text, re.I) for p in alls)
        if (anys or alls) and ok_any and ok_all:
            return rule
    return None


def match_path(path: str, rules: dict) -> dict | None:
    p = os.path.abspath(os.path.expanduser(path or "")).lower()
    name = os.path.basename(p)
    for rule in rules.get("path_rules", []):
        if any(fnmatch.fnmatch(p, g.lower()) for g in rule.get("not_globs", [])):
            continue
        if "name_globs" in rule:
            in_dir = any(fnmatch.fnmatch(p, g.lower()) for g in rule.get("dir_globs", ["*"]))
            named = any(fnmatch.fnmatch(name, g.lower()) for g in rule["name_globs"])
            excluded = any(fnmatch.fnmatch(name, g.lower()) for g in rule.get("not_name_globs", []))
            if in_dir and named and not excluded:
                return rule
            continue
        if any(fnmatch.fnmatch(p, g.lower()) for g in rule.get("globs", [])):
            return rule
    return None


def _emit(event: str, text: str) -> None:
    print(json.dumps({"hookSpecificOutput": {"hookEventName": event, "additionalContext": text}}))


def _record_obligation(session: str, rule: dict, path: str) -> None:
    OBLIG_DIR.mkdir(parents=True, exist_ok=True)
    row = {"ts": _now(), "rule": rule["id"],
           "agent": rule["agent"], "path": os.path.abspath(os.path.expanduser(path)), "hint": rule["hint"]}
    with open(OBLIG_DIR / f"{_safe(session)}.jsonl", "a", encoding="utf-8") as fh:
        fh.write(json.dumps(row) + "\n")


def handle_prompt(payload: dict, rules: dict) -> str | None:
    session = str(payload.get("session_id") or "nosession")
    prompt = str(payload.get("prompt") or "")
    # Operator messages are short; compaction summaries, scheduled-job prompts and pasted
    # documents are machine text that would false-trigger (measured on the 30-day replay).
    if len(prompt) > MAX_PROMPT_CHARS or prompt.lstrip().startswith(MACHINE_PREFIXES):
        return None
    rule = match_prompt(prompt, rules)
    if not rule:
        return None
    agent = rule["agent"]
    if agent.lower() in prompt.lower() or agent in _hinted(session) or dispatched_in_session(session, agent):
        return None
    _mark_hinted(session, agent)
    return f"Routing hint: {rule['hint']}; bring in `{agent}`{SUFFIX}."


def handle_path(payload: dict, rules: dict) -> str | None:
    session = str(payload.get("session_id") or "nosession")
    tin = payload.get("tool_input") or {}
    path = tin.get("file_path") or tin.get("notebook_path") or ""
    rule = match_path(path, rules)
    if not rule:
        return None
    key = f"path:{rule['id']}"
    once = bool(rule.get("once_per_session_until_review"))
    if once and _new_review_unit(session, rule):
        _begin_review_unit(session, rule)
        # A new unit hints once more: forget the previous unit's hint.
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        _state_path(session).write_text(json.dumps(sorted(_hinted(session) - {key})), encoding="utf-8")
    if effective_must(rule, path):
        # Every distinct file edited in a unit keeps its own obligation row (one row per
        # file per unit), so the Stop reminder names ALL of them; only a repeat edit of a
        # file already obligated in this unit is skipped.
        if not once or _claim_unit_path(session, rule, os.path.abspath(os.path.expanduser(path))):
            _record_obligation(session, rule, path)
    # Same "already handled" rule as the Stop check: only a hint already given this
    # session suppresses it (an earlier, unrelated dispatch of the agent does not).
    if key in _hinted(session):
        return None
    _mark_hinted(session, key)
    return f"Routing hint: {rule['hint']} (`{rule['agent']}`){SUFFIX}."


def main(argv: list[str]) -> int:
    if _off():
        _record_off(argv)
        return 0
    try:
        payload = json.loads(sys.stdin.read() or "{}")
        rules = _load_rules()
        if "--path" in argv:
            out = handle_path(payload, rules)
            event = "PostToolUse"
        else:
            out = handle_prompt(payload, rules)
            event = "UserPromptSubmit"
        if out:
            _emit(event, out)
    except Exception:  # noqa: BLE001 — fail open, always
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
