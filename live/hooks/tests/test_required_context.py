#!/usr/bin/env python3
"""Tests for ~/.claude/hooks/required-context.py. No Claude needed: python3 ~/.claude/hooks/tests/test_required_context.py

Each test runs the hook as the harness does, as a subprocess with the event's JSON on stdin, against a
temporary state folder, manifest, repository and transcript. The harness's own part, recording in the
agent's transcript the text a hook handed over, is played by `deliver`: the hook counts a piece as held
only when that record is there, so a test that leaves it out is a test of text that never arrived.

RC_HOOK=<path> runs the same tests against another copy of the hook (a candidate, before it replaces the live one).
"""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest

HOOK = os.environ.get("RC_HOOK") or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                                 "required-context.py")
TRUTHS = "# Foundational truths\n\n" + "\n\n".join(
    f"{n}. **Truth {n}.** " + ("Every claim shows its evidence. " * 12) + f"END-OF-TRUTH-{n};" for n in range(1, 31))
LOG = ("# Principles\n\n### D-213 Something else\n- Rule: not this one. OTHER-ENTRY\n\n"
       "### D-214 What blocks the first customer: six things\n- Rule: a finding blocks only if it is one of six. "
       "BLOCKER-RULE-BODY\n- Not when: it lifts no hard gate. BLOCKER-RULE-END\n\n"
       "### D-215 The next entry\n- Rule: not this one either. NEXT-ENTRY\n\n## Dated\n\nLATER-SECTION\n")


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = os.path.realpath(self.tmp.name)
        self.state = os.path.join(base, "st")
        self.repo = os.path.join(base, "repo")
        os.makedirs(os.path.join(self.repo, ".git"))
        os.makedirs(os.path.join(self.repo, "src"))
        self.foundations = os.path.join(self.repo, "FOUNDATIONS.md")
        with open(self.foundations, "w") as handle:
            handle.write(TRUTHS + "\n")
        self.log_file = os.path.join(base, "principles.md")
        with open(self.log_file, "w") as handle:
            handle.write(LOG)
        self.manifest = os.path.join(base, "manifest.json")
        self.write_manifest()
        self.session = "sess-1"
        self.main_transcript = os.path.join(base, "projects", "proj", self.session + ".jsonl")
        self.agent_id = "abc123"
        self.sub_dir = os.path.join(base, "projects", "proj", self.session, "subagents")
        os.makedirs(self.sub_dir)
        open(self.main_transcript, "w").close()
        self.own = os.path.join(self.sub_dir, f"agent-{self.agent_id}.jsonl")
        open(self.own, "w").close()
        with open(self.own[:-len(".jsonl")] + ".meta.json", "w") as handle:
            json.dump({"agentType": "reviewer"}, handle)

    def tearDown(self):
        self.tmp.cleanup()

    def write_manifest(self, hook_roles=("reviewer", "builder"), reviewer=("foundations", "blockers")):
        with open(self.manifest, "w") as handle:
            json.dump({"files": {"foundations": {"path": "FOUNDATIONS.md", "sentinel": "# Foundational truths"},
                                 "blockers": {"path": self.log_file, "section": "### D-214 ", "label": "decision D-214",
                                              "sentinel": "### D-214 What blocks"}},
                       "roles": {"reviewer": list(reviewer), "builder": ["foundations"], "unstaged": ["foundations"]},
                       "hook_roles": list(hook_roles)}, handle)

    project_dir = None  # what the harness passes as CLAUDE_PROJECT_DIR: the folder the session was started in

    def hook_env(self):
        env = dict(os.environ, RC_STATE_DIR=self.state, RC_MANIFEST=self.manifest)
        env.pop("CLAUDE_PROJECT_DIR", None)
        if self.project_dir:
            env["CLAUDE_PROJECT_DIR"] = self.project_dir
        return env

    def run_hook(self, args, data, raw=None):
        done = subprocess.run([sys.executable, "-I", HOOK] + args, input=raw if raw is not None else json.dumps(data),
                              capture_output=True, text=True, env=self.hook_env(), timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stderr, "")
        return json.loads(done.stdout)["hookSpecificOutput"] if done.stdout.strip() else None

    def event(self, name="SubagentStart", agent_type="reviewer", **extra):
        data = {"hook_event_name": name, "session_id": self.session, "transcript_path": self.main_transcript,
                "cwd": os.path.join(self.repo, "src"), "agent_id": self.agent_id, "agent_type": agent_type}
        data.update(extra)
        return {k: v for k, v in data.items() if v is not None}

    def inject_all(self, name="SubagentStart", **extra):
        """What the start entries print. Nothing is in the agent's transcript until `deliver` puts it there."""
        out = []
        for slot in (1, 2, 3, 4):
            got = self.run_hook(["inject", str(slot)], self.event(name, **extra))
            if got:
                self.assertEqual(got["hookEventName"], name)
                self.assertLessEqual(len(got["additionalContext"]), 10000)
                out.append(got["additionalContext"])
        return out

    def deliver(self, texts, event="SubagentStart"):
        """The harness's record, in the agent's transcript, of hook text it handed to the agent."""
        if texts:
            self.add_rows({"type": "attachment", "attachment": {
                "type": "hook_additional_context", "hookEvent": event, "hookName": event, "toolUseID": "toolu_hook",
                "content": list(reversed(texts))}})  # hook entries run together: their order is not fixed

    def start(self, **extra):
        """A subagent start as it goes when all is well: the entries print, the harness delivers."""
        texts = self.inject_all(**extra)
        self.deliver(texts)
        return texts

    def gate(self, tool="Bash", entry=1, **extra):
        return self.run_hook(["gate", str(entry)], self.event("PreToolUse", tool_name=tool, **extra))

    def gate_call(self, tool="Bash", deliver=True, **extra):
        """One tool call as registered: gate entries 1 and 2. Returns (text handed back, was it refused)."""
        got = [g for g in (self.gate(tool, 1, **extra), self.gate(tool, 2, **extra)) if g]
        for g in got:
            self.assertEqual(g["hookEventName"], "PreToolUse")
            self.assertLessEqual(len(g.get("additionalContext", "")), 10000)
        texts = [g["additionalContext"] for g in got if g.get("additionalContext")]
        self.handed = texts  # one item per hook entry, as the harness records them
        if deliver:
            self.deliver(texts, "PreToolUse")
        return "\n".join(texts), any(g.get("permissionDecision") == "deny" for g in got)

    def set_mode(self, word):
        os.makedirs(self.state, exist_ok=True)
        with open(os.path.join(self.state, "mode"), "w") as handle:
            handle.write(word + "\n")

    def events(self, kind=None):
        try:
            with open(os.path.join(self.state, "events.jsonl")) as handle:
                rows = [json.loads(line) for line in handle]
        except OSError:
            return []
        return [r for r in rows if kind is None or r["event"] == kind]

    def add_rows(self, *rows):
        with open(self.own, "a") as handle:
            for row in rows:
                handle.write(json.dumps(row, separators=(",", ":")) + "\n")

    def read_rows(self, path, use_id="toolu_1", is_error=False, content=None, **inp):
        """A Read and its result. The result is the file's text unless `content` says otherwise."""
        if content is None:
            try:
                with open(path) as handle:
                    content = handle.read()
            except OSError:
                content = "File does not exist."
        return ({"type": "assistant", "message": {"content": [
                    {"type": "tool_use", "id": use_id, "name": "Read", "input": dict(file_path=path, **inp)}]}},
                {"type": "user", "timestamp": self.stamp(), "message": {"content": [
                    {"type": "tool_result", "tool_use_id": use_id, "is_error": is_error, "content": content}]}})

    @staticmethod
    def stamp():
        """The time now as a transcript row records it, to the millisecond."""
        now = time.time()
        return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(now)) + f".{int(now % 1 * 1000):03d}Z"

    def boundary(self):
        return {"type": "system", "subtype": "compact_boundary", "timestamp": self.stamp(), "compactMetadata": {}}

    def markers(self):
        folder = os.path.join(self.state, "agents", self.agent_id)
        return [os.path.join(folder, n) for n in sorted(os.listdir(folder))
                if ".part" in n and ".tmp" not in n] if os.path.isdir(folder) else []

    def age_markers(self, seconds):
        """Make every note of a sending `seconds` old, leaving the rest of it as the hook wrote it."""
        for path in self.markers():
            with open(path) as handle:
                marker = json.load(handle)
            marker["at"] = time.time() - seconds
            with open(path, "w") as handle:
                json.dump(marker, handle)

    def clear_markers(self):
        for path in self.markers():
            os.remove(path)

    def assert_everything(self, text):
        for n in range(1, 31):
            self.assertEqual(text.count(f"END-OF-TRUTH-{n};"), 1)
        self.assertEqual(text.count("BLOCKER-RULE-BODY"), 1)
        self.assertEqual(text.count("BLOCKER-RULE-END"), 1)
        for other in ("OTHER-ENTRY", "NEXT-ENTRY", "LATER-SECTION"):
            self.assertNotIn(other, text)

    # --- injection at start

    def test_inject_sends_everything_within_the_cap(self):
        slots = self.inject_all()
        self.assertEqual(len(slots), 2)
        self.assert_everything("\n".join(slots))
        self.assertIn("### D-214 What blocks", "\n".join(slots))
        self.assertIn("# Foundational truths", slots[0])
        self.assertEqual(self.events("error"), [])
        self.assertEqual(len(self.events("inject")), 2)
        self.assertEqual(len(self.markers()), 3)

    def test_unstaged_role_main_session_and_off_are_silent(self):
        self.assertEqual(self.inject_all(agent_type="unstaged"), [])
        self.assertEqual(self.gate_call(agent_type="unstaged"), ("", False))
        self.assertEqual(self.inject_all(agent_id=None, agent_type=None), [])
        self.assertEqual(self.gate_call(agent_id=None, agent_type=None), ("", False))
        self.assertEqual(self.inject_all(agent_type="never-listed"), [])
        self.assertEqual(self.inject_all("SessionStart", source="compact"), [])  # it does not say which agent compacted
        self.assertEqual(self.markers(), [])
        self.set_mode("enforce")
        self.assertEqual(self.gate_call(agent_type="unstaged"), ("", False))
        self.set_mode("off")
        self.assertEqual(self.inject_all(), [])
        self.assertEqual(self.gate_call(), ("", False))
        self.assertEqual(self.events(), [])

    def test_identity_from_the_subagent_transcript_alone(self):
        data = {"hook_event_name": "SubagentStart", "session_id": self.session, "transcript_path": self.own,
                "cwd": self.repo}
        self.assertIn("# Foundational truths", self.run_hook(["inject", "1"], data)["additionalContext"])
        self.assertEqual(self.events("inject")[0]["agent_type"], "reviewer")

    def test_a_missing_file_or_section_passes_and_is_logged(self):
        os.remove(self.foundations)
        joined = "\n".join(self.start())
        self.assertIn("BLOCKER-RULE-BODY", joined)
        self.assertNotIn("Foundational truths", joined)
        self.assertEqual(self.events("no-file")[0]["missing"], ["foundations"])
        self.set_mode("enforce")
        self.assertEqual(self.gate_call(), ("", False))
        with open(self.log_file, "w") as handle:
            handle.write("# Principles\n\n### D-215 The next entry\n- Rule. NEXT-ENTRY\n")
        self.assertEqual(self.inject_all(), [])
        self.assertEqual(self.gate_call(), ("", False))

    def test_a_working_directory_outside_any_repository_falls_back_to_the_sessions_project(self):
        outside = os.path.join(os.path.dirname(self.repo), "plans", "ticket")
        os.makedirs(outside)
        joined = "\n".join(self.start(cwd=outside))
        self.assertIn("BLOCKER-RULE-BODY", joined)
        self.assertNotIn("Foundational truths", joined)
        row = self.events("no-file")[0]
        self.assertEqual((row["missing"], row["repo"], row["cwd"], row["project_dir"]), (["foundations"], None, outside, None))
        self.project_dir = os.path.join(self.repo, "src")
        text, refused = self.gate_call(cwd=outside)  # the gate hands back what the start could not find
        self.assertFalse(refused)
        self.assertIn("END-OF-TRUTH-30;", text)
        self.assertNotIn("BLOCKER-RULE-BODY", text)
        self.assert_everything("\n".join(self.inject_all(cwd=outside)))
        self.assertEqual(len(self.events("no-file")), 1)
        other = os.path.join(os.path.dirname(self.repo), "other")
        os.makedirs(os.path.join(other, ".git"))
        self.assertNotIn("Foundational truths", "\n".join(self.inject_all(cwd=other)))  # the cwd's own repository wins

    # --- the gate: what counts as held

    def test_gate_is_silent_after_a_delivered_injection_in_both_modes(self):
        self.start()
        self.assertEqual(self.gate_call(), ("", False))
        self.set_mode("enforce")
        for tool in ("Bash", "Edit", "Write", "MultiEdit", "NotebookEdit", "Agent", "Task"):
            self.assertEqual(self.gate_call(tool), ("", False))
        self.assertEqual(self.events("resupply"), [])

    def test_shadow_hands_the_text_back_and_refuses_nothing(self):
        text, refused = self.gate_call("Edit")
        self.assertFalse(refused)
        self.assert_everything(text)
        rows = self.events("resupply")
        self.assertEqual(len(rows), 2)
        self.assertEqual((rows[0]["tool"], rows[0]["agent_type"], rows[0]["refused"], rows[0]["after_compaction"]),
                         ("Edit", "reviewer", False, False))
        self.assertEqual(self.gate_call("Edit"), ("", False))
        self.set_mode("something-unknown")  # an unknown word is shadow
        self.add_rows(self.boundary())
        text, refused = self.gate_call("Edit")
        self.assertFalse(refused)
        self.assert_everything(text)

    def test_enforce_hands_the_text_back_and_refuses_that_one_call(self):
        self.set_mode("enforce")
        first = self.gate("Edit", 1)
        self.assertEqual(first["permissionDecision"], "deny")
        for needle in ("Required context was not in your context", "put it back beside this refusal", "repeat this call"):
            self.assertIn(needle, first["permissionDecisionReason"])
        self.assertNotIn("since your last compaction", first["permissionDecisionReason"])
        second = self.gate("Edit", 2)
        self.assertEqual(second["permissionDecision"], "deny")
        self.assert_everything(first["additionalContext"] + "\n" + second["additionalContext"])
        self.assertTrue(all(r["refused"] for r in self.events("resupply")))
        self.deliver([first["additionalContext"], second["additionalContext"]], "PreToolUse")
        self.assertEqual(self.gate_call("Edit"), ("", False))  # the repeated call runs

    def test_a_refusal_never_says_where_the_switch_is(self):
        self.set_mode("enforce")
        refusals = [self.gate("Bash", 1), self.gate("Bash", 2), self.gate("Bash", 1)]  # the third: handed back a moment ago
        self.assertEqual([r["permissionDecision"] for r in refusals], ["deny"] * 3)
        for said in refusals:
            reason = said["permissionDecisionReason"]
            for word in (self.state, "/state/", "mode", "shadow", "enforce", "required-context.py", "RC_STATE_DIR"):
                self.assertNotIn(word, reason)

    def test_only_a_full_successful_read_of_the_file_itself_counts(self):
        self.write_manifest(reviewer=("foundations",))
        stub = "File unchanged since last read. The content from the earlier Read is still current."
        not_enough = (self.read_rows(self.foundations, "toolu_a", limit=50), self.read_rows(self.foundations, "toolu_b", offset=10),
                      self.read_rows(self.foundations, "toolu_c", is_error=True),
                      self.read_rows(os.path.join(self.repo, "src", "FOUNDATIONS.md"), "toolu_d", content=TRUTHS),
                      self.read_rows(self.foundations, "toolu_s", content=stub),  # answered with a stub, not the file
                      self.read_rows(self.foundations, "toolu_t", content=[{"type": "text", "text": stub}]),
                      self.read_rows(self.foundations, "toolu_e")[:1])  # asked for, no result yet
        for rows in not_enough:
            self.add_rows(*rows)
            self.assertIn("END-OF-TRUTH-30;", self.gate_call(deliver=False)[0])
            self.clear_markers()
        self.add_rows(self.read_rows(self.foundations, "toolu_e")[1])
        self.assertEqual(self.gate_call(), ("", False))
        self.assertEqual(self.markers(), [])

    def test_a_read_file_is_not_handed_back_and_the_log_file_counts_for_its_section(self):
        self.add_rows(*self.read_rows(self.foundations, "toolu_a", content=[{"type": "text", "text": TRUTHS}]))
        text, _ = self.gate_call(deliver=False)
        self.assertIn("BLOCKER-RULE-BODY", text)
        self.assertNotIn("END-OF-TRUTH", text)
        self.clear_markers()
        self.add_rows(*self.read_rows(self.log_file, "toolu_b"))
        self.assertEqual(self.gate_call(), ("", False))

    def test_sent_is_not_held_until_the_transcript_shows_it(self):
        self.inject_all()  # the entries printed; the harness recorded nothing (a dropped or cut injection)
        text, refused = self.gate_call()
        self.assertFalse(refused)
        self.assert_everything(text)
        self.assertEqual(self.gate_call(), ("", False))
        # A resume: the start entries fire again and the harness drops what they print, since the agent holds it.
        self.inject_all()
        self.assertEqual(self.gate_call(), ("", False))
        # A resume after a compaction where the harness dropped it all the same: the fresh notes prove nothing.
        self.set_mode("enforce")
        self.add_rows(self.boundary())
        self.inject_all()
        text, refused = self.gate_call()
        self.assertTrue(refused)
        self.assert_everything(text)
        self.assertEqual(self.gate_call(), ("", False))

    def test_a_file_written_after_it_was_read_is_handed_over_again(self):
        # Second review, finding 1: a delivery is tied to the text as it reads now; a Read has to be as well.
        self.set_mode("enforce")
        self.add_rows(*self.read_rows(self.foundations, "toolu_a"), *self.read_rows(self.log_file, "toolu_b"))
        self.assertEqual(self.gate_call(), ("", False))
        time.sleep(0.05)
        with open(self.log_file, "w") as handle:
            handle.write(LOG.replace("BLOCKER-RULE-END", "BLOCKER-RULE-END\n- Filed criteria: AMENDED-LINE"))
        text, refused = self.gate_call()
        self.assertTrue(refused)
        self.assertIn("AMENDED-LINE", text)
        self.assertNotIn("END-OF-TRUTH", text)  # the file that was not written is still held by its Read
        self.assertEqual(self.gate_call(), ("", False))
        row = self.read_rows(self.foundations, "toolu_c")
        del row[1]["timestamp"]  # a result with no time on it proves nothing about when it was read
        self.add_rows(self.boundary(), *row)
        self.assertIn("END-OF-TRUTH-30;", self.gate_call()[0])

    def test_a_read_repeated_in_the_api_request_record_keeps_its_first_time(self):
        # Seen on a real transcript, 2026-11-25: every Read and its result appear a second time in rows of type
        # api-request-blob, which carry no time. The repeat must not wipe the time of the Read it repeats.
        self.write_manifest(reviewer=("foundations",))
        rows = self.read_rows(self.foundations, "toolu_a")
        repeat = [{"type": "api-request-blob", "hash": "h", "message": row["message"]} for row in rows]
        self.add_rows(*rows, *repeat)
        self.assertEqual(self.gate_call(), ("", False))
        self.add_rows(*repeat)
        self.assertEqual(self.gate_call(), ("", False))
        # After a compaction the harness may carry the Read over: the request record shows it, and it counts.
        self.add_rows(self.boundary(), *repeat)
        self.assertEqual(self.gate_call(), ("", False))
        # Unless the file was written after that first Read: what was carried over is the old text.
        time.sleep(0.05)
        with open(self.foundations, "a") as handle:
            handle.write("\n31. **Truth 31.** Added later. END-OF-TRUTH-31;\n")
        self.add_rows(self.boundary(), *repeat)
        self.assertIn("END-OF-TRUTH-31;", self.gate_call()[0])
        # A repeat of a Read never seen with a time on it counts for nothing.
        unseen = [{"type": "api-request-blob", "hash": "h", "message": row["message"]}
                  for row in self.read_rows(self.foundations, "toolu_never")]
        self.add_rows(self.boundary(), *unseen)
        self.assertIn("END-OF-TRUTH-31;", self.gate_call()[0])

    def test_a_quote_of_the_text_is_not_a_delivery(self):
        self.write_manifest(reviewer=("foundations",))
        texts = self.inject_all()
        self.add_rows({"type": "attachment", "attachment": {"type": "hook_additional_context", "hookEvent": "SessionStart",
                                                            "content": ["The engineer's words before this compaction: " + t
                                                                        for t in texts]}},  # another hook quoting it
                      {"type": "attachment", "attachment": {"type": "hook_additional_context", "hookEvent": "SubagentStart",
                                                            "content": ["\n\n".join(texts)]}})  # over the cap: cut by the harness
        self.add_rows({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "toolu_q", "content":
                       "\"hook_additional_context\" " + "\n\n".join(texts)}]}},
                      {"type": "user", "isCompactSummary": True, "message": {"content": "Summary: " + "\n\n".join(texts)}},
                      {"type": "attachment", "attachment": {"type": "something_else", "content": texts}},
                      {"type": "attachment", "attachment": {"type": "hook_additional_context", "hookEvent": "SessionStart",
                                                            "content": [t[:4000] for t in texts]}})  # cut to a preview
        self.assertIn("END-OF-TRUTH-30;", self.gate_call()[0])

    def test_a_file_that_changed_is_handed_over_again(self):
        self.write_manifest(reviewer=("foundations",))
        self.start()
        self.assertEqual(self.gate_call(), ("", False))
        with open(self.foundations, "a") as handle:
            handle.write("\n31. **Truth 31.** A truth added while the agent ran. END-OF-TRUTH-31;\n")
        text, _ = self.gate_call()
        self.assertIn("END-OF-TRUTH-31;", text)
        self.assertNotIn("END-OF-TRUTH-1;", text)  # the part that did not change is still held
        self.assertEqual(self.gate_call(), ("", False))

    # --- the gate: compaction

    def test_a_compaction_drops_the_text_and_the_gate_puts_it_back(self):
        self.set_mode("enforce")
        self.start()
        self.add_rows(*self.read_rows(self.foundations, "toolu_a"))
        self.add_rows({"type": "user", "message": {"content": "a quote of \"compact_boundary\" in text is not one"}})
        self.assertEqual(self.gate_call(), ("", False))
        self.add_rows(self.boundary())
        first = self.gate("Bash", 1)
        self.assertIn("since your last compaction", first["permissionDecisionReason"])
        second = self.gate("Bash", 2)
        self.assert_everything(first["additionalContext"] + "\n" + second["additionalContext"])
        self.assertTrue(all(r["after_compaction"] and r["refused"] for r in self.events("resupply")))
        self.assertIsNone(self.gate("Bash", 3))
        self.deliver([first["additionalContext"], second["additionalContext"]], "PreToolUse")
        self.assertEqual(self.gate_call(), ("", False))
        self.set_mode("shadow")
        self.add_rows(self.boundary())  # a second compaction
        text, refused = self.gate_call()
        self.assertFalse(refused)
        self.assert_everything(text)

    def test_what_arrived_just_before_a_compaction_does_not_count_after_it(self):
        # Review finding 1: the record of a compaction is written when it ends, so text that arrived seconds
        # before that record was summarised away with everything else.
        self.set_mode("enforce")
        self.start()
        self.add_rows(self.boundary())  # no time at all between the two
        text, refused = self.gate_call()
        self.assertTrue(refused)
        self.assert_everything(text)
        self.add_rows(self.boundary())  # and again, straight after a hand-back that was delivered
        text, refused = self.gate_call()
        self.assertTrue(refused)
        self.assert_everything(text)
        self.assertEqual(self.gate_call(), ("", False))

    def test_a_read_before_the_compaction_does_not_count_after_it(self):
        self.write_manifest(reviewer=("foundations",))
        self.add_rows(*self.read_rows(self.foundations, "toolu_a"))
        self.assertEqual(self.gate_call(), ("", False))
        self.add_rows(self.boundary())
        self.assertIn("END-OF-TRUTH-1;", self.gate_call(deliver=False)[0])
        self.clear_markers()
        self.add_rows(*self.read_rows(self.foundations, "toolu_b"))
        self.assertEqual(self.gate_call(), ("", False))

    # --- the gate: a hand-back the transcript does not show

    def test_a_hand_back_is_not_repeated_within_moments(self):
        text, _ = self.gate_call(deliver=False)
        first_handed = self.handed
        self.assert_everything(text)
        for _ in range(3):  # calls issued together with the first, before its record is written
            self.assertEqual(self.gate_call(deliver=False), ("", False))
        self.assertEqual(len(self.events("resupply")), 2)
        self.set_mode("enforce")
        waiting = self.gate("Bash", 1)
        self.assertEqual(waiting["permissionDecision"], "deny")
        self.assertIn("a moment ago", waiting["permissionDecisionReason"])
        self.assertNotIn("additionalContext", waiting)
        self.assertEqual(self.events("wait")[0]["entry"], 1)
        self.deliver(first_handed, "PreToolUse")
        self.assertEqual(self.gate_call(), ("", False))

    def test_three_unseen_hand_backs_and_the_gate_stops_on_record(self):
        self.set_mode("enforce")
        for _ in range(3):
            text, refused = self.gate_call(deliver=False)
            self.assertTrue(refused)
            self.assert_everything(text)
            self.age_markers(60)
        self.assertEqual(self.gate_call(deliver=False), ("", False))  # it neither floods the agent nor refuses for ever
        self.assertEqual(self.gate_call(deliver=False), ("", False))
        self.assertEqual(sorted(r["piece"] for r in self.events("unconfirmed")),
                         ["blockers.part1", "foundations.part1", "foundations.part2"])
        self.assertEqual(len(self.events("resupply")), 6)
        self.add_rows(self.boundary())  # a compaction starts the count again
        text, refused = self.gate_call()
        self.assertTrue(refused)
        self.assert_everything(text)
        self.assertEqual(self.gate_call(), ("", False))

    # --- where the transcript is

    def test_a_workflow_agents_transcript_is_found_deeper(self):
        deeper = os.path.join(self.sub_dir, "workflows", "wf_run-1")
        os.makedirs(deeper)
        for suffix in (".jsonl", ".meta.json"):
            os.rename(self.own[:-len(".jsonl")] + suffix, os.path.join(deeper, f"agent-{self.agent_id}{suffix}"))
        self.own = os.path.join(deeper, f"agent-{self.agent_id}.jsonl")
        self.set_mode("enforce")
        self.start()
        self.assertEqual(self.gate_call(), ("", False))
        self.add_rows(self.boundary())  # seen only if the deeper transcript is the one being read
        text, refused = self.gate_call(agent_type=None)  # and its type comes from the file beside it
        self.assertTrue(refused)
        self.assert_everything(text)
        self.assertEqual(self.events("no-transcript"), [])
        with open(os.path.join(self.state, "agents", self.agent_id, "own")) as handle:
            self.assertEqual(handle.read().strip(), self.own)

    def test_with_no_transcript_the_note_of_a_sending_stands_in_and_it_is_logged_once(self):
        os.remove(self.own)
        self.set_mode("enforce")
        self.inject_all()
        self.assertEqual(self.gate_call(), ("", False))
        self.clear_markers()
        text, refused = self.gate_call()
        self.assertTrue(refused)
        self.assert_everything(text)
        self.assertEqual(self.gate_call(), ("", False))
        rows = self.events("no-transcript")
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["agent_id"], rows[0]["transcript_path"]), (self.agent_id, self.main_transcript))

    # --- size

    def test_more_slots_than_start_entries_arrive_at_the_first_gated_call(self):
        self.write_manifest(reviewer=("foundations",))
        with open(self.foundations, "w") as handle:
            handle.write("# Foundational truths\n\n" + "\n\n".join("x" * 8000 + f" BLOCK-{n};" for n in range(4)))
        start = "\n".join(self.start())
        self.assertEqual((self.events("overflow")[0]["slots"], self.events("error")), (4, []))
        first, _ = self.gate_call()
        for n in range(4):
            self.assertEqual((start + first).count(f"BLOCK-{n};"), 1)
        self.assertIn("BLOCK-3;", first)
        self.assertEqual(self.gate_call(), ("", False))
        self.add_rows(self.boundary())  # four slots, two gate entries: two calls put it all back
        first, _ = self.gate_call()
        second, _ = self.gate_call()
        for n in range(4):
            self.assertEqual((first + second).count(f"BLOCK-{n};"), 1)
        self.assertNotEqual(second, "")
        self.assertEqual(self.gate_call(), ("", False))

    def test_a_block_too_long_for_one_output_is_cut_not_sent_over_the_cap(self):
        self.write_manifest(reviewer=("foundations",))
        lines = "\n".join(f"line {n:04d} " + "y" * 88 for n in range(200))  # 20,000 characters and no blank line
        with open(self.foundations, "w") as handle:
            handle.write("# Foundational truths\n\n" + lines + "\n\n" + "%" * 12000 + " ONE-LONG-LINE-END;\n")
        # Five slots: three at the start, two at the first gated call. Every output is checked against the 10,000 cap.
        joined = "\n".join(self.start()) + "\n" + self.gate_call()[0]
        for n in range(200):
            self.assertEqual(joined.count(f"line {n:04d} "), 1)
        self.assertEqual(joined.count("%"), 12000)  # a character no temporary folder's name can hold
        self.assertIn("ONE-LONG-LINE-END;", joined)
        self.assertEqual(self.gate_call(), ("", False))
        self.assertEqual((self.events("overflow")[0]["slots"], self.events("error")), (5, []))

    def test_a_role_over_the_total_is_sent_nothing_and_that_is_on_record(self):
        self.write_manifest(reviewer=("foundations",))
        with open(self.foundations, "w") as handle:
            handle.write("# Foundational truths\n\n" + "\n\n".join("x" * 8000 for _ in range(6)))
        self.set_mode("enforce")
        self.assertEqual(self.inject_all(), [])
        self.assertIn("the limit is 40000", self.events("error")[0]["what"])
        self.assertEqual(self.gate_call(), ("", False))
        self.assertEqual(self.gate_call(), ("", False))
        self.assertEqual(len(self.events("too-large")), 1)

    # --- it never fails a call

    def test_bad_input_exits_zero_with_the_error_on_record(self):
        for args in (["gate", "1"], ["gate"], ["inject", "1"], ["inject", "x"], ["nonsense"], []):
            self.assertIsNone(self.run_hook(args, None, raw="{not json"))
        self.assertIsNone(self.run_hook(["nonsense"], {}))
        self.assertIsNone(self.run_hook(["gate", "1"], None, raw="[1, 2]"))
        self.assertGreaterEqual(len(self.events("error")), 7)
        with open(self.manifest, "w") as handle:
            handle.write("{broken")
        self.assertEqual(self.gate_call(), ("", False))
        self.assertEqual(self.inject_all(), [])
        self.assertIn("JSONDecodeError", self.events("error")[-1]["what"])

    def test_a_broken_transcript_or_state_file_is_read_past(self):
        self.start()
        with open(self.own, "a") as handle:
            handle.write("{not json \"compact_boundary\"\n[\"hook_additional_context\"]\n"
                         "{\"type\":\"attachment\",\"attachment\":\"hook_additional_context\"}\n"
                         "{\"type\":\"user\",\"message\":\"compact_boundary\"}\n{\"half\":\"a line still being wri")
        self.assertEqual(self.gate_call(), ("", False))
        folder = os.path.join(self.state, "agents", self.agent_id)
        for name, text in (("scan.json", "{broken"), ("scan.json", "[1]"), ("scan.json", "{\"offset\": 5}"),
                           ("foundations.part1", "not json"), ("own", "/nowhere/agent-abc123.jsonl\n")):
            with open(os.path.join(folder, name), "w") as handle:
                handle.write(text)
            self.assertEqual(self.gate_call(), ("", False))
        self.assertEqual(self.events("error"), [])

    def test_both_entries_and_many_calls_at_once(self):
        self.start()
        self.add_rows(self.boundary())
        data = json.dumps(self.event("PreToolUse", tool_name="Bash"))
        running = [subprocess.Popen([sys.executable, "-I", HOOK, "gate", str(1 + n % 2)], stdin=subprocess.PIPE,
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=self.hook_env())
                   for n in range(24)]
        outputs = [process.communicate(data, timeout=60) for process in running]
        self.assertEqual([process.returncode for process in running], [0] * 24)
        self.assertEqual([err for _out, err in outputs], [""] * 24)
        self.assertEqual(self.events("error"), [])
        handed = [json.loads(out)["hookSpecificOutput"]["additionalContext"] for out, _err in outputs if out.strip()]
        self.assertGreaterEqual(len(handed), 2)
        for text in handed:
            self.assertLessEqual(len(text), 10000)
        for needle in ("END-OF-TRUTH-1;", "END-OF-TRUTH-30;", "BLOCKER-RULE-BODY"):
            self.assertTrue(any(needle in text for text in handed))
        self.deliver(sorted(set(handed)), "PreToolUse")
        self.assertEqual(self.gate_call(), ("", False))
        with open(os.path.join(self.state, "agents", self.agent_id, "scan.json")) as handle:
            self.assertEqual(json.load(handle)["v"], 3)


if __name__ == "__main__":
    unittest.main(verbosity=1)
