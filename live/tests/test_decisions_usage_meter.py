#!/usr/bin/env python3
"""The always-loaded rule-file meter (KEY-8581): `decisions-usage.sh --meter` and its statusline field.

    python3 ~/.claude/tests/test_decisions_usage_meter.py

Every file here is synthetic, written under a throwaway directory: the decision log, CLAUDE.md and the
memory index are pointed at by DECISIONS_LOG, CLAUDE_MD and the --meter argument, and the statusline runs
under a throwaway HOME whose lib/ links to the decisions-usage.sh beside this test. Nothing reads or
writes the real ~/.claude files.
"""
import json
import os
import subprocess
import tempfile
import sys
import unittest

import pytest  # noqa: E402

pytestmark = pytest.mark.live_machine   # runs Lane Control Plane code (A7)

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, HERE)
from livepaths import combined_root  # noqa: E402

# Our files from live/ with the package files they run beside (A7): never the installed copy of ours.
ROOT = combined_root()
USAGE = os.path.join(ROOT, "lib", "decisions-usage.sh")
STATUSLINE = os.path.join(ROOT, "statusline.sh")

# Three `### ` entries, two narrow answers, three area index lines, and decoys that must not count:
# a `- D-nnn` bullet inside an entry, one under an unrelated `## ` heading, and a narrow-answer line
# that is not a D-nnn bullet.
LOG = """# Decision log

### D-1 First entry
- Level: Rule
- D-9 a bullet inside an entry is not a loaded unit

### D-2 Second entry
- Level: Answer

### D-3 Third entry
- Level: Answer

## Area decisions: read the entry before acting in its area

`~/.claude/decisions/a.md`:
- D-10 one area entry
- D-11 another
`~/.claude/decisions/b.md`:
- D-12 a third

## Something else

- D-20 a bullet under another heading does not load as a unit

## Narrow answers: one case each; the next case asks

- D-30 a narrow answer
- not a D bullet
- D-31 another narrow answer
"""


def meter(env, *args):
    out = subprocess.run(["bash", USAGE, *args], env=env, capture_output=True, text=True, check=True).stdout
    return out


def fields(line):
    return dict(kv.split("=", 1) for kv in line.split())


class MeterTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = self.tmp.name
        self.log = os.path.join(d, "decisions.md")
        self.claude_md = os.path.join(d, "CLAUDE.md")
        self.memory = os.path.join(d, "MEMORY.md")
        with open(self.log, "w") as f:
            f.write(LOG)
        with open(self.claude_md, "w") as f:
            f.write("# index\n" + "x" * 1234 + "\n")
        with open(self.memory, "w") as f:
            f.write("- [one](one.md)\n- [two](two.md)\n")
        self.env = dict(os.environ, DECISIONS_LOG=self.log, CLAUDE_MD=self.claude_md)
        for k in ("MEMORY_INDEX", "CLAUDE_PROJECT_DIR"):  # a run inside a Claude session has the latter
            self.env.pop(k, None)

    def tearDown(self):
        self.tmp.cleanup()

    def test_each_byte_figure_equals_wc_c_and_units_count_what_loads(self):
        got = fields(meter(self.env, "--meter", self.memory))
        for key, path in (("decisions_bytes", self.log), ("claude_md_bytes", self.claude_md),
                          ("memory_bytes", self.memory)):
            with open(path) as fh:
                wc = subprocess.run(["wc", "-c"], stdin=fh, capture_output=True, text=True).stdout.strip()
            self.assertEqual(got[key], wc, key)
        self.assertEqual((got["entries"], got["narrow"], got["area"], got["units"]), ("3", "2", "3", "8"))

    def test_default_output_is_unchanged_for_the_groom_hook(self):
        # hooks/decisions-groom.sh reads "<pct> <entries> <bytes>": first field pct, last field bytes.
        out = meter(self.env).split()
        self.assertEqual(len(out), 3)
        self.assertEqual(out[1:], ["3", str(os.path.getsize(self.log))])

    def test_a_missing_file_shows_as_dash_never_zero(self):
        os.unlink(self.claude_md)
        got = fields(meter(self.env, "--meter", os.path.join(self.tmp.name, "nope", "MEMORY.md")))
        self.assertEqual((got["claude_md_bytes"], got["memory_bytes"]), ("-", "-"))

    def test_memory_index_derived_from_the_directory_when_not_given(self):
        home = os.path.join(self.tmp.name, "home")
        work = os.path.join(self.tmp.name, "my.repo")
        os.makedirs(work)
        slug = "".join(c if c.isalnum() else "-" for c in os.path.realpath(work))
        mem_dir = os.path.join(home, ".claude", "projects", slug, "memory")
        os.makedirs(mem_dir)
        with open(os.path.join(mem_dir, "MEMORY.md"), "w") as f:
            f.write("12345")
        env = dict(self.env, HOME=home, PWD=os.path.realpath(work))
        out = subprocess.run(["bash", USAGE, "--meter"], env=env, cwd=os.path.realpath(work),
                             capture_output=True, text=True, check=True).stdout
        self.assertEqual(fields(out)["memory_bytes"], "5")

    def test_claude_project_dir_names_the_memory_index_even_when_it_is_gone(self):
        home = os.path.join(self.tmp.name, "home")
        gone = os.path.join(self.tmp.name, "removed-worktree")  # never created
        slug = "".join(c if c.isalnum() else "-" for c in gone)
        mem_dir = os.path.join(home, ".claude", "projects", slug, "memory")
        os.makedirs(mem_dir)
        with open(os.path.join(mem_dir, "MEMORY.md"), "w") as f:
            f.write("1234567")
        env = dict(self.env, HOME=home, CLAUDE_PROJECT_DIR=gone)
        out = subprocess.run(["bash", USAGE, "--meter"], env=env, cwd=self.tmp.name,
                             capture_output=True, text=True, check=True).stdout
        self.assertEqual(fields(out)["memory_bytes"], "7")


class StatuslineTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = self.tmp.name
        self.home = os.path.join(d, "home")
        os.makedirs(os.path.join(self.home, ".claude"))
        os.symlink(os.path.join(ROOT, "lib"), os.path.join(self.home, ".claude", "lib"))
        with open(os.path.join(self.home, ".claude", "decisions.md"), "w") as f:
            f.write(LOG)
        with open(os.path.join(self.home, ".claude", "CLAUDE.md"), "w") as f:
            f.write("abcdefghij")
        self.env = {k: v for k, v in os.environ.items()
                    if k not in ("DECISIONS_LOG", "CLAUDE_MD", "MEMORY_INDEX", "CLAUDE_PROJECT_DIR")}
        self.env["HOME"] = self.home

    def tearDown(self):
        self.tmp.cleanup()

    def memory(self, slug, text):
        mem = os.path.join(self.home, ".claude", "projects", slug, "memory")
        os.makedirs(mem)
        with open(os.path.join(mem, "MEMORY.md"), "w") as f:
            f.write(text)
        return os.path.dirname(mem)

    def render(self, session):
        return subprocess.run(["bash", STATUSLINE], input=json.dumps(session), env=self.env,
                              capture_output=True, text=True, check=True).stdout

    def test_statusline_renders_the_meter_from_the_transcript_directory(self):
        proj = self.memory("-some-project", "abc")
        out = self.render({"workspace": {"current_dir": self.tmp.name}, "model": {"display_name": "M"},
                           "transcript_path": os.path.join(proj, "s.jsonl")})
        # e: the `### ` entries the 40-entry budget counts; u: every unit that loads.
        self.assertIn("🧠 ", out)
        self.assertIn(" %dB 3e/8u · CLAUDE.md 10B · MEMORY.md 3B" % len(LOG.encode()), out)

    def test_gauge_survives_a_session_directory_that_is_gone(self):
        gone = os.path.join(self.tmp.name, "repo", ".claude", "worktrees", "tst-1-removed")  # never created
        self.memory("".join(c if c.isalnum() else "-" for c in gone), "abcd")
        out = self.render({"workspace": {"current_dir": gone, "project_dir": gone}, "model": {"display_name": "M"}})
        self.assertIn(" %dB 3e/8u · CLAUDE.md 10B · MEMORY.md 4B" % len(LOG.encode()), out)


if __name__ == "__main__":
    unittest.main()
