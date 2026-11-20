#!/usr/bin/env python3
# coordinator-register: UserPromptSubmit hook. A prompt that IS `/coordinator ...` (the raw text or the expanded command
# tags) registers this session as the one coordinator (lib/coordinator_role.py), which switches on the coordinator
# guard (hooks/coordinator-guard.py) for this session and every subagent it spawns.
#
#   - Another live coordinator (its process still running): the prompt is BLOCKED (exit 2) with that session's pid and
#     name. One coordinator at a time; closing a session ends its role.
#   - A session inside a lane worktree, or whose process cannot be identified: BLOCKED, with the reason.
#   - Registered (or already this session): exit 0 and one line of context for the session.
# Every other prompt: exit 0 at once, no output. An error on a /coordinator prompt blocks it (the role must not start
# unguarded); an error on any other prompt never blocks it.
#
# Operator 2026-10-29 (D-159). Register row B-T15. Tests: ~/.claude/tests/test_coordinator_guard.py.
import json
import os
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "lib"))


IS_COORDINATOR_PROMPT = False


def main():
    global IS_COORDINATOR_PROMPT
    raw = sys.stdin.read()
    if "coordinator" not in raw:
        return 0
    IS_COORDINATOR_PROMPT = '"/coordinator' in raw or "<command-name>/coordinator</command-name>" in raw
    try:
        payload = json.loads(raw)
    except ValueError:
        payload = None
    prompt = payload.get("prompt") if isinstance(payload, dict) else None
    import coordinator_role as cr
    if not isinstance(prompt, str):
        if IS_COORDINATOR_PROMPT:
            print("coordinator: this /coordinator prompt could not be read, so the session was not registered and the "
                  "coordinator guard is not on. Type /coordinator again.", file=sys.stderr)
            return 2
        return 0
    if not cr.PROMPT.match(prompt):
        IS_COORDINATOR_PROMPT = False
        return 0
    IS_COORDINATOR_PROMPT = True
    ok, msg = cr.register(payload.get("session_id"), payload.get("cwd") or os.getcwd())
    if not ok:
        print("coordinator: not registered: %s" % msg, file=sys.stderr)
        return 2
    print("COORDINATOR GUARD ON (%s). This session and its subagents cannot change code, config or commits: such a "
          "change goes to a lane. See ~/.claude/commands/coordinator.md." % msg)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:  # noqa: BLE001
        if not IS_COORDINATOR_PROMPT:
            sys.exit(0)             # never block an ordinary prompt
        # A crash on a /coordinator prompt must not leave the role started unguarded.
        print("coordinator: registration failed (%r); the session is NOT the coordinator. Type /coordinator again."
              % (e,), file=sys.stderr)
        sys.exit(2)
