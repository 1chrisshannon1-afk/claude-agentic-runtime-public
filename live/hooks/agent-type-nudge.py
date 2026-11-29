#!/usr/bin/env python3
"""agent-type-nudge: point a session at a lighter agent type when it dispatches general-purpose.

PreToolUse on Agent|Task. It never refuses and never changes the call; when the subagent type is missing (the
harness then runs general-purpose) or is general-purpose, it hands the caller a short note beside the call, and puts
the dispatch on record.

Why (KEY-9791, token report 2026-11-26): general-purpose is built in, has no definition file to trim, loads every
CLAUDE.md and starts at a median of 72k tokens. The worker, reader and Explore agents start at 7-15k. In the 7 days to
2026-11-26 there were 235 general-purpose spawns reading 1.6 billion tokens; 63 of 177 counted dispatches named no
type at all. Operator, 2026-11-26: "unfreeze runtime /lane changes for items that save tokens".

Record: ~/.claude/state/agent-type-nudge/events.jsonl (one row per nudge: time, caller session, whether a type was
named). Measure: compare general-purpose spawns per day in `context-audit --type general-purpose` before and after.
Off switch: remove its entry from ~/.claude/settings.json (backup settings.json.bak-agent-nudge-*).

NEVER fails a call: any error exits 0 with no output.
SELF-TEST: python3 ~/.claude/hooks/tests/test_agent_type_nudge.py
"""
import json
import os
import sys
import time

STATE = os.environ.get("AGENT_NUDGE_STATE_DIR") or os.path.expanduser("~/.claude/state/agent-type-nudge")
UNNAMED = " (no subagent_type was given, so the harness used its default)"
NOTE = ("[Agent type note, from a harness hook] This dispatch runs general-purpose"
        "{named}, which loads every CLAUDE.md and starts at about 72k tokens. It has started; nothing is wrong with it. "
        "For the next one: `worker` for batches (collect, sort, describe, research into files), `reader` to answer a "
        "question from files, logs, tickets or pages, `Explore` for a code search, `implementer` for a repository "
        "change. They start at 7-30k tokens. Keep general-purpose for work none of them fits.")


def main():
    try:
        data = json.load(sys.stdin)
        if not isinstance(data, dict) or data.get("tool_name") not in ("Agent", "Task"):
            return 0
        inp = data.get("tool_input") if isinstance(data.get("tool_input"), dict) else {}
        kind = inp.get("subagent_type")
        if kind not in (None, "", "general-purpose"):
            return 0
        named = bool(kind)
        try:
            os.makedirs(STATE, exist_ok=True)
            with open(os.path.join(STATE, "events.jsonl"), "a") as handle:
                handle.write(json.dumps({"at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                                         "session": str(data.get("session_id") or "")[:8],
                                         "from_subagent": bool(data.get("agent_id")), "named": named}) + "\n")
        except OSError:
            pass
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "additionalContext": NOTE.format(named="" if named else UNNAMED)}}))
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
