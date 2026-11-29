#!/usr/bin/env python3
"""Tests for ~/.claude/bin/context-audit. No Claude needed: python3 ~/.claude/hooks/tests/test_context_audit.py

Each test writes subagent transcripts under a temporary HOME and runs the tool as a person would, reading its
--json report. They pin what the tool may count as "held" (review of 2026-11-25, findings 3 and 4): only the
harness's record of a delivery with every part, a whole successful read of the right file, or a bare cat of it;
and only a call that ran counts as a change.

CA_TOOL=<path> runs the same tests against another copy of the tool.
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest

TOOL = os.environ.get("CA_TOOL") or os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "bin", "context-audit")
TRUTHS = "# Foundational truths\n\n" + "\n".join(f"{n}. Truth {n}. " + "Every claim shows its evidence. " * 6 for n in range(1, 31))
PRINCIPLES = "# Principles\n\n### D-214 What blocks the first customer\n- Rule: six things.\n\n" + "### D-9 Other\n- Rule.\n" * 200
STUB = "File unchanged since last read. The content from the earlier Read is still current."


def part(label, number=None, of=None, body="text"):
    where = "" if number is None else f", part {number} of {of}"
    return (f"[Required context, put here by the harness: {label}{where}. This is its text in full"
            f"{'' if number is None else ' across its parts'}; do not read the file for it again.]\n\n{body}")


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = os.path.realpath(self.tmp.name)
        self.repo = os.path.join(self.home, "work", "repo")
        os.makedirs(os.path.join(self.repo, "src"))
        os.makedirs(os.path.join(self.repo, ".git"))
        self.foundations = os.path.join(self.repo, "FOUNDATIONS.md")
        with open(self.foundations, "w") as handle:
            handle.write(TRUTHS)
        self.principles = os.path.join(self.home, ".claude", "decisions", "principles.md")
        os.makedirs(os.path.dirname(self.principles))
        with open(self.principles, "w") as handle:
            handle.write(PRINCIPLES)
        with open(os.path.join(self.home, ".claude", "required-context.json"), "w") as handle:
            json.dump({"files": {"foundations": {"path": "FOUNDATIONS.md", "sentinel": "# Foundational truths"},
                                 "blockers": {"path": "~/.claude/decisions/principles.md", "section": "### D-214 ",
                                              "label": "decision D-214", "sentinel": "### D-214 What blocks"}},
                       "roles": {"builder": ["foundations"], "reviewer": ["foundations", "blockers"]},
                       "hook_roles": ["builder", "reviewer"]}, handle)
        self.slug = re.sub(r"[^A-Za-z0-9]", "-", self.repo)
        self.count = 0
        self.clock = 0

    def tearDown(self):
        self.tmp.cleanup()

    # --- transcript rows

    def stamp(self):
        self.clock += 1
        return f"2026-11-25T20:{self.clock // 60:02d}:{self.clock % 60:02d}.000Z"

    def call(self, *uses, request=None, cwd=None, tokens=1000):
        self.count += 1
        return {"type": "assistant", "requestId": request or f"req_{self.count}", "timestamp": self.stamp(),
                "cwd": cwd or self.repo, "message": {"id": f"msg_{self.count}", "usage": {"input_tokens": tokens},
                                                     "content": list(uses) or [{"type": "text", "text": "ok"}]}}

    @staticmethod
    def use(use_id, name, **inp):
        return {"type": "tool_use", "id": use_id, "name": name, "input": inp}

    def result(self, use_id, content="done", is_error=False):
        return {"type": "user", "timestamp": self.stamp(), "message": {"content": [
            {"type": "tool_result", "tool_use_id": use_id, "is_error": is_error, "content": content}]}}

    def brief(self, text="Do the task."):
        return {"type": "user", "timestamp": self.stamp(), "message": {"content": text}}

    def delivery(self, *texts, event="SubagentStart"):
        return {"type": "attachment", "timestamp": self.stamp(), "attachment": {
            "type": "hook_additional_context", "hookEvent": event, "content": list(texts)}}

    def boundary(self):
        return {"type": "system", "subtype": "compact_boundary", "timestamp": self.stamp(), "compactMetadata": {}}

    def edit(self, use_id="toolu_edit", worked=True, cwd=None):
        """An Edit of a source file and its result."""
        return [self.call(self.use(use_id, "Edit", file_path=os.path.join(self.repo, "src", "a.py"), old_string="a",
                                   new_string="b"), cwd=cwd),
                self.result(use_id, "edited" if worked else "PreToolUse:Edit hook error: refused", is_error=not worked)]

    def both_parts(self):
        return self.delivery(part(self.foundations, 2, 2), part(self.foundations, 1, 2))

    def spawn(self, agent_type, rows, deeper=(), slug=None):
        self.count += 1
        folder = os.path.join(self.home, ".claude", "projects", slug or self.slug, "sess-1", "subagents", *deeper)
        os.makedirs(folder, exist_ok=True)
        base = os.path.join(folder, f"agent-a{self.count:04d}")
        with open(base + ".jsonl", "w") as handle:
            for row in [self.brief()] + list(rows):
                handle.write(json.dumps(row, separators=(",", ":")) + "\n")
        with open(base + ".meta.json", "w") as handle:
            json.dump({"agentType": agent_type}, handle)

    def report(self, *more):
        done = subprocess.run([sys.executable, TOOL, "--json", "--since", "2020-01-01T00:00", *more], capture_output=True,
                              text=True, env=dict(os.environ, HOME=self.home), timeout=60)
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        text = subprocess.run([sys.executable, TOOL, "--since", "2020-01-01T00:00"], capture_output=True, text=True,
                              env=dict(os.environ, HOME=self.home), timeout=60)
        self.assertEqual((text.returncode, text.stderr), (0, ""))
        return json.loads(done.stdout)["agents"]

    def held(self, agent_type="builder", key="foundations"):
        got = self.report()[agent_type]["required"][key]
        return {"end": (got["held_at_end"], got["spawns"]),
                "first": (got["held_before_first_change"], got["spawns_that_changed"]),
                "later": (got["held_after_compaction"], got["changes_after_compaction"])}

    # --- what does not count

    def test_a_part_a_failure_another_file_or_a_mention_is_not_held(self):
        read = lambda **inp: self.use("toolu_r", "Read", **inp)
        not_held = [
            [self.call(read(file_path=self.foundations, limit=40)), self.result("toolu_r", TRUTHS)],
            [self.call(read(file_path=self.foundations, offset=5)), self.result("toolu_r", TRUTHS)],
            [self.call(read(file_path=self.foundations)), self.result("toolu_r", "File does not exist.", is_error=True)],
            [self.call(read(file_path="/somewhere/else/FOUNDATIONS.md")), self.result("toolu_r", TRUTHS)],
            [self.call(read(file_path=os.path.join(self.repo, "src", "FOUNDATIONS.md"))), self.result("toolu_r", TRUTHS)],
            [self.call(read(file_path=self.foundations)), self.result("toolu_r", STUB)],
            [self.call(read(file_path=self.foundations))],  # asked for; no result ever came
            [self.call(self.use("toolu_r", "Bash", command=f"grep -c Truth {self.foundations} | head -1")),
             self.result("toolu_r", TRUTHS)],
            [self.call(self.use("toolu_r", "Bash", command=f"echo see {self.foundations}; cat notes.txt")),
             self.result("toolu_r", TRUTHS)],
            [self.call(self.use("toolu_r", "Bash", command=f"cat {self.foundations} | head -3")), self.result("toolu_r", TRUTHS)],
            [self.call(self.use("toolu_r", "Bash", command="cat FOUNDATIONS.md"), cwd=os.path.join(self.repo, "src")),
             self.result("toolu_r", TRUTHS)],
            [self.brief("Your brief quotes a heading: # Foundational truths. Now do the task.")],
            [self.delivery("Lane facts: the repo's FOUNDATIONS.md holds its # Foundational truths.", event="SessionStart")],
        ]
        for rows in not_held:
            self.spawn("builder", rows + self.edit())
        got = self.held()
        self.assertEqual((got["end"], got["first"]), ((0, len(not_held)), (0, len(not_held))))

    def test_a_delivery_counts_only_with_every_part(self):
        self.spawn("builder", [self.delivery(part(self.foundations, 1, 2))] + self.edit())  # the second never arrived
        self.spawn("builder", [self.delivery(part(self.foundations, 2, 2))] + self.edit())
        self.spawn("builder", [self.delivery(part("/another/label.md", 1, 2), part("/another/label.md", 2, 2))] + self.edit())
        self.assertEqual(self.held()["end"], (0, 3))
        self.spawn("builder", [self.both_parts()] + self.edit())
        self.spawn("builder", [self.delivery(part(self.foundations, 1, 2)), self.delivery(part(self.foundations, 2, 2))] + self.edit())
        self.spawn("builder", [self.delivery(part(self.foundations))] + self.edit())  # one piece: no part numbers
        got = self.held()
        self.assertEqual((got["end"], got["first"]), ((3, 6), (3, 6)))

    # --- what counts

    def test_a_whole_read_or_a_bare_cat_of_the_agents_own_copy_counts(self):
        elsewhere = os.path.join(self.home, "plans", "ticket")
        holds = [
            [self.call(self.use("toolu_r", "Read", file_path=self.foundations)), self.result("toolu_r", TRUTHS)],
            [self.call(self.use("toolu_r", "Read", file_path=self.foundations), cwd=os.path.join(self.repo, "src")),
             self.result("toolu_r", [{"type": "text", "text": TRUTHS}])],
            # The session was started in the repository and has stepped outside it: the project folder names it.
            [self.call(self.use("toolu_r", "Read", file_path=self.foundations), cwd=elsewhere), self.result("toolu_r", TRUTHS)],
            [self.call(self.use("toolu_r", "Bash", command="cat FOUNDATIONS.md")), self.result("toolu_r", TRUTHS)],
            [self.call(self.use("toolu_r", "Bash", command=f"cat '{self.foundations}'"), cwd=os.path.join(self.repo, "src")),
             self.result("toolu_r", TRUTHS)],
        ]
        for rows in holds:
            self.spawn("builder", rows + self.edit())
        got = self.held()
        self.assertEqual((got["end"], got["first"]), ((5, 5), (5, 5)))

    def test_a_section_is_held_by_its_delivery_or_by_its_whole_file(self):
        label = f"decision D-214, read from {self.principles}"
        self.spawn("reviewer", [self.delivery(part(self.foundations, 1, 2)),
                                self.delivery(part(self.foundations, 2, 2) + "\n\n" + part(label)), self.call()])
        self.spawn("reviewer", [self.call(self.use("toolu_r", "Read", file_path=self.principles)), self.result("toolu_r", PRINCIPLES)])
        self.spawn("reviewer", [self.call(self.use("toolu_r", "Read", file_path=self.principles, limit=30)),
                                self.result("toolu_r", PRINCIPLES)])
        self.spawn("reviewer", [self.delivery(part(f"decision D-999, read from {self.principles}")), self.call()])
        self.assertEqual(self.held("reviewer", "blockers")["end"], (2, 4))
        self.assertEqual(self.held("reviewer", "foundations")["end"], (1, 4))

    def test_a_lane_that_is_gone_from_disk_still_counts_its_own_read(self):
        gone = "/nowhere/lanes/key-1"  # cleaned up since: the folder above the working directory is taken
        rows = [self.call(self.use("toolu_r", "Read", file_path=gone + "/FOUNDATIONS.md"), cwd=gone + "/src"),
                self.result("toolu_r", TRUTHS)]
        self.spawn("builder", rows, slug="-some-other-start-folder")
        self.spawn("builder", [self.call(self.use("toolu_r", "Read", file_path="/nowhere/other/FOUNDATIONS.md"), cwd=gone),
                               self.result("toolu_r", TRUTHS)], slug="-some-other-start-folder")
        self.assertEqual(self.held()["end"], (1, 2))

    # --- what a change is, and when the check is taken

    def test_a_refused_or_failed_call_is_not_the_first_change(self):
        self.spawn("builder", self.edit("toolu_1", worked=False) + [self.both_parts()] + self.edit("toolu_2"))
        failed = [self.call(self.use("toolu_c", "Bash", command="git commit -m x -- a.py")),
                  self.result("toolu_c", "nothing to commit", is_error=True)]
        self.spawn("builder", failed + [self.both_parts(),
                                        self.call(self.use("toolu_d", "Bash", command="git commit -m x -- a.py")),
                                        self.result("toolu_d", "[lane 1a2b3c] x")])
        self.spawn("builder", self.edit("toolu_3", worked=False))  # refused, and never repeated: it changed nothing
        got = self.held()
        self.assertEqual((got["first"], got["end"]), ((2, 2), (2, 3)))

    def test_what_was_held_is_taken_when_the_call_was_issued(self):
        together = self.call(self.use("toolu_r", "Read", file_path=self.foundations),
                             self.use("toolu_e", "Edit", file_path=os.path.join(self.repo, "a.py"), old_string="a", new_string="b"))
        self.spawn("builder", [together, self.result("toolu_r", TRUTHS), self.result("toolu_e", "edited")])
        got = self.held()
        self.assertEqual((got["first"], got["end"]), ((0, 1), (1, 1)))

    def test_writes_to_scratch_and_reads_are_not_changes(self):
        scratch = self.call(self.use("toolu_w", "Write", file_path="/private/tmp/x/scratchpad/notes.md", content="x"))
        self.spawn("builder", [scratch, self.result("toolu_w", "written"),
                               self.call(self.use("toolu_b", "Bash", command="git status --short")), self.result("toolu_b", "")])
        self.assertEqual(self.held()["first"], (0, 0))

    def test_a_compaction_starts_the_check_again(self):
        self.spawn("builder", [self.both_parts()] + self.edit("toolu_1") + [self.boundary()] + self.edit("toolu_2"))
        self.spawn("builder", [self.both_parts()] + self.edit("toolu_1") + [self.boundary()] + self.edit("toolu_2", worked=False)
                   + [self.delivery(part(self.foundations, 1, 2), part(self.foundations, 2, 2), event="PreToolUse")]
                   + self.edit("toolu_3"))
        got = self.held()
        self.assertEqual((got["first"], got["later"], got["end"]), ((2, 2), (1, 2), (1, 2)))
        self.assertEqual(self.report()["builder"]["compactions"], 2)

    # --- which transcripts, and how calls are counted

    def test_a_workflows_agents_are_counted(self):
        self.spawn("builder", [self.both_parts()] + self.edit())
        self.spawn("builder", [self.both_parts()] + self.edit(), deeper=("workflows", "wf_run-1"))
        got = self.held()
        self.assertEqual((got["end"], got["first"]), ((2, 2), (2, 2)))

    def test_calls_are_request_ids_not_transcript_lines(self):
        rows = [self.call(request="req_same", tokens=500), self.call(request="req_same", tokens=500),
                self.call(request="req_same", tokens=500), self.call(request="req_other", tokens=700)]
        self.spawn("builder", rows)
        got = self.report()["builder"]
        self.assertEqual((got["spawns"], got["calls"], got["tokens_read"], got["start_median"]), (1, 2, 1200, 500))

    def test_until_takes_only_the_spawns_that_started_before_it(self):
        self.spawn("builder", [self.both_parts()] + self.edit())  # starts 20:00:01
        self.clock = 600
        self.spawn("builder", self.edit())                        # starts 20:10:01
        self.assertEqual(self.report()["builder"]["spawns"], 2)
        early = self.report("--until", "2026-11-25T20:05")["builder"]
        self.assertEqual((early["spawns"], early["required"]["foundations"]["held_at_end"]), (1, 1))
        self.assertNotIn("builder", self.report("--until", "2026-11-25T20:00"))

    def test_a_broken_row_or_a_spawn_with_no_call_is_read_past(self):
        self.spawn("builder", [self.both_parts()] + self.edit())
        folder = os.path.join(self.home, ".claude", "projects", self.slug, "sess-1", "subagents")
        name = sorted(n for n in os.listdir(folder) if n.endswith(".jsonl"))[0]
        with open(os.path.join(folder, name), "a") as handle:
            handle.write("{\"type\":\"user\" broken\n[\"type\":\"attachment\"]\n{\"type\":\"attachment\",\"attachment\":\"x\"}\n"
                         "{\"type\":\"user\",\"message\":\"text\"}\n{\"type\":\"assistant\",\"message\":{\"content\":[\"x\",{\"type\":\"tool_use\",\"input\":\"x\"}]}}\n")
        self.spawn("builder", [])  # only a brief: no call, so not a spawn that ran
        with open(os.path.join(folder, "agent-zzzz.meta.json"), "w") as handle:
            handle.write("[]")
        got = self.report()["builder"]
        self.assertEqual((got["spawns"], got["required"]["foundations"]["held_at_end"]), (1, 1))


if __name__ == "__main__":
    unittest.main(verbosity=1)
