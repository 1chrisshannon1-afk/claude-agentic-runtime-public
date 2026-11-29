#!/usr/bin/env python3
"""Tests for ~/.claude/hooks/agent-type-nudge.py. Run: python3 ~/.claude/hooks/tests/test_agent_type_nudge.py"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

HOOK = os.environ.get("AN_HOOK") or os.path.expanduser("~/.claude/hooks/agent-type-nudge.py")


def run(payload, state):
    raw = payload if isinstance(payload, str) else json.dumps(payload)
    env = dict(os.environ, AGENT_NUDGE_STATE_DIR=state)
    done = subprocess.run([sys.executable, HOOK], input=raw, capture_output=True, text=True, env=env, timeout=10)
    return done


class Nudge(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def events(self):
        path = os.path.join(self.dir, "events.jsonl")
        if not os.path.exists(path):
            return []
        with open(path) as handle:
            return [json.loads(line) for line in handle if line.strip()]

    def context(self, done):
        self.assertEqual(done.returncode, 0)
        if not done.stdout.strip():
            return None
        out = json.loads(done.stdout)["hookSpecificOutput"]
        self.assertEqual(out["hookEventName"], "PreToolUse")
        self.assertNotIn("permissionDecision", out)
        return out["additionalContext"]

    def test_missing_type_nudges_and_says_default(self):
        note = self.context(run({"tool_name": "Agent", "session_id": "abcdef123456", "tool_input": {"prompt": "x"}}, self.dir))
        self.assertIn("worker", note)
        self.assertIn("reader", note)
        self.assertIn("harness used its default", note)
        self.assertEqual(self.events()[0]["named"], False)
        self.assertEqual(self.events()[0]["session"], "abcdef12")

    def test_named_general_purpose_nudges(self):
        note = self.context(run({"tool_name": "Task", "tool_input": {"subagent_type": "general-purpose"}}, self.dir))
        self.assertIn("general-purpose", note)
        self.assertNotIn("default", note)
        self.assertEqual(self.events()[0]["named"], True)

    def test_empty_type_counts_as_missing(self):
        self.assertIsNotNone(self.context(run({"tool_name": "Agent", "tool_input": {"subagent_type": ""}}, self.dir)))

    def test_other_types_are_silent(self):
        for kind in ("worker", "reader", "implementer", "Explore", "fork", "claude"):
            self.assertIsNone(self.context(run({"tool_name": "Agent", "tool_input": {"subagent_type": kind}}, self.dir)), kind)
        self.assertEqual(self.events(), [])

    def test_other_tools_are_silent(self):
        self.assertIsNone(self.context(run({"tool_name": "Bash", "tool_input": {"command": "ls"}}, self.dir)))

    def test_subagent_caller_recorded(self):
        self.context(run({"tool_name": "Agent", "agent_id": "a1", "tool_input": {}}, self.dir))
        self.assertTrue(self.events()[0]["from_subagent"])

    def test_bad_input_never_fails(self):
        for raw in ("", "not json", "[]", json.dumps({"tool_name": "Agent", "tool_input": "x"})):
            done = run(raw, self.dir)
            self.assertEqual(done.returncode, 0, raw)
            self.assertEqual(done.stderr, "", raw)

    def test_unwritable_state_still_nudges(self):
        blocker = os.path.join(self.dir, "file")
        open(blocker, "w").close()
        note = self.context(run({"tool_name": "Agent", "tool_input": {}}, os.path.join(blocker, "sub")))
        self.assertIsNotNone(note)


if __name__ == "__main__":
    unittest.main(verbosity=1)
