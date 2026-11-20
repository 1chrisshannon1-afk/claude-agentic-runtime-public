#!/usr/bin/env python3
"""Tests for workflow_model_gate — the PreToolUse:Workflow explicit-model gate.

Every case in `_ADVERSARIAL` below is a shape an Opus code review used to DEFEAT
the first version of this module (2026-09-23). That version hand-rolled its own
paren/quote scanner and, measured against the real scripts on disk, denied BOTH of
them — including `workflows/issue-wheel-triage.js`, which the nightly ISSUE WHEEL
runs unattended — while separately false-ALLOWING a genuine cost cliff.

The fix was to stop parsing JS here and delegate to
`check_workflow_agent_purity.find_agent_call_sites()`, which already handled all of
it. These tests exist so a future "simplification" back to a local parser fails
loudly instead of silently re-denying the wheel.

`test_real_workflow_scripts_are_allowed` is the single most important test in this
file: it runs the gate against whatever `.js` files actually live in
`~/.claude/workflows/`, so it fails the moment the gate would block real,
compliant, production work. The v1 scanner failed exactly this test.
"""
from __future__ import annotations

import io
import json
import os
import pathlib
import subprocess
import sys
import unittest

_HOOKS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _HOOKS not in sys.path:
    sys.path.insert(0, _HOOKS)

import workflow_model_gate as gate  # noqa: E402

_GATE_PATH = os.path.join(_HOOKS, "workflow_model_gate.py")
_WORKFLOWS_DIR = pathlib.Path.home() / ".claude" / "workflows"


# (label, script, expect_denied)
_ADVERSARIAL = [
    # --- v1 BLOCKER 1: no comment handling. An apostrophe in a // comment opened
    # a phantom string literal that ran to EOF and swallowed the real model: key.
    # This one defect alone false-denied every real script on disk.
    (
        "apostrophe in a line comment does not swallow the model key",
        "const a = await agent('p', {\n  // we don't want opus here\n  model: 'sonnet',\n});",
        False,
    ),
    (
        "apostrophe in a block comment",
        "/* don't do this */\nconst a = await agent('p', { model:'opus' });",
        False,
    ),
    # --- v1 BLOCKER 2: the model: search ran over the whole call text, so a
    # nested schema property named `model` satisfied it. A false ALLOW on exactly
    # the shape this gate exists to stop.
    (
        "a nested schema property named model does NOT satisfy the check",
        "const b = await agent('x', {\n"
        "  outputSchema: { type:'object', properties: { model: { type:'string' } } },\n"
        "});",
        True,
    ),
    # --- v1 BLOCKER 3: options passed by variable or spread were denied with a
    # message telling the author to do what they had already done.
    (
        "options passed by identifier are not judged",
        "const opts = { model: 'sonnet' };\nconst a = await agent(opts);",
        False,
    ),
    (
        "options spread from another object are not judged",
        "const base = { model: 'sonnet' };\nconst a = await agent('p', { ...base, label:'x' });",
        False,
    ),
    (
        "a spread with no model anywhere is the accepted bypass, not a deny",
        "const a = await agent('p', { ...base });",
        False,
    ),
    # --- v1: `agent(` inside a comment was counted as a real call site.
    (
        "agent( inside a comment is not a call site",
        "// const x = await agent('p', {});\nconst a = await agent('p', { model:'sonnet' });",
        False,
    ),
    # --- the check must still do its actual job.
    ("a genuine missing model denies", "const a = await agent('p', { label: 'x' });", True),
    (
        "model: mentioned only in prompt prose does not count",
        "const a = await agent('set model: opus please', { label:'x' });",
        True,
    ),
    (
        "one compliant call and one missing denies only the missing one",
        "await agent('a',{model:'sonnet'});\nawait agent('b',{label:'z'});",
        True,
    ),
    # --- general JS shapes that must not confuse the scanner.
    (
        "a regex literal containing an unbalanced paren",
        "const r = /^\\(foo/;\nconst a = await agent('p', { model:'sonnet' });",
        False,
    ),
    (
        "a paren inside a quoted prompt string",
        "const a = await agent('call foo(bar) now', { model:'sonnet' });",
        False,
    ),
    (
        "a template literal prompt with interpolation",
        "const a = await agent(`do ${x} now`, { model:'sonnet' });",
        False,
    ),
    (
        "an arrow function inside the options object",
        "const a = await agent('p', { model:'sonnet', then:(r)=>({...r}) });",
        False,
    ),
]


class TestMissingModelLines(unittest.TestCase):
    def test_adversarial_shapes(self):
        for label, script, expect_denied in _ADVERSARIAL:
            with self.subTest(label):
                missing, _total = gate.missing_model_lines(script)
                self.assertEqual(
                    bool(missing),
                    expect_denied,
                    f"{label}: expected {'DENY' if expect_denied else 'ALLOW'}, "
                    f"got {'DENY' if missing else 'ALLOW'} (lines={missing})",
                )

    def test_reports_the_line_of_the_offending_call(self):
        script = "await agent('a',{model:'sonnet'});\nawait agent('b',{label:'z'});"
        missing, total = gate.missing_model_lines(script)
        self.assertEqual(missing, [2])
        self.assertEqual(total, 2)

    def test_repeated_identical_calls_report_distinct_lines(self):
        """Call sites carry no offset, so the line lookup must resume past each
        match — otherwise every identical call reports the first one's line."""
        script = "await agent('x',{label:'a'});\nawait agent('x',{label:'a'});"
        missing, total = gate.missing_model_lines(script)
        self.assertEqual(total, 2)
        self.assertEqual(missing, [1, 2])

    def test_no_agent_calls_at_all(self):
        missing, total = gate.missing_model_lines("export const meta = {name:'x'};")
        self.assertEqual((missing, total), ([], 0))


class TestRealWorkflowScripts(unittest.TestCase):
    """The regression that actually mattered: v1 denied 2 of 2 real scripts."""

    def test_real_workflow_scripts_are_allowed(self):
        scripts = sorted(_WORKFLOWS_DIR.glob("*.js")) if _WORKFLOWS_DIR.is_dir() else []
        if not scripts:
            self.skipTest(f"no workflow scripts on disk at {_WORKFLOWS_DIR}")
        for path in scripts:
            with self.subTest(path.name):
                missing, total = gate.missing_model_lines(path.read_text(encoding="utf-8"))
                self.assertEqual(
                    missing,
                    [],
                    f"{path.name} would be DENIED (sites={total}, lines={missing}). "
                    "A real, compliant workflow script must never be blocked — this is "
                    "the exact failure that made v1 unlandable.",
                )


def _run_gate(payload: str, env_extra: dict | None = None) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env.pop("CSA_DISABLE_HOOKS", None)
    # P1.5: the wheel exemption keys off this variable; never inherit it from the
    # machine running the tests unless a test sets it via env_extra.
    env.pop("OVERSIGHT_JOB_LABEL", None)
    # The hook prints its deny JSON only when enforcement is ON (_lib.enforcing:
    # CSA_DISABLE_HOOKS=1 -> off, else CSA_ENFORCE=1 or a global ~/.claude/.enforce
    # marker -> on). Without this line the deny tests passed only on a machine
    # that happens to carry the global marker (silent hook -> json.loads("")
    # elsewhere), and every "allows silently" test passed vacuously wherever
    # enforcement was off. Pin it so the subprocess behaves identically on any
    # machine; a test that wants the kill switch passes CSA_DISABLE_HOOKS via
    # env_extra (the master-off switch outranks CSA_ENFORCE).
    env["CSA_ENFORCE"] = "1"
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        [sys.executable, _GATE_PATH],
        input=payload,
        capture_output=True,
        text=True,
        env=env,
    )


_COMPLIANT = json.dumps(
    {"tool_name": "Workflow", "tool_input": {"script": "await agent('p',{model:'sonnet'});"}}
)
# Names a model AND an agentType, so no advisory rides along: the allow is silent.
_COMPLIANT_TYPED = json.dumps(
    {
        "tool_name": "Workflow",
        "tool_input": {"script": "await agent('p',{model:'sonnet',agentType:'explore'});"},
    }
)
_WHEEL = {"OVERSIGHT_JOB_LABEL": "com.oversight.wheel.csa"}


class TestHookEntryPoint(unittest.TestCase):
    def test_denies_a_missing_model_with_the_canonical_shape(self):
        payload = json.dumps(
            {"tool_name": "Workflow", "tool_input": {"script": "await agent('p',{label:'x'});"}}
        )
        proc = _run_gate(payload)
        self.assertEqual(proc.returncode, 0)
        obj = json.loads(proc.stdout)
        hso = obj["hookSpecificOutput"]
        self.assertEqual(hso["hookEventName"], "PreToolUse")
        self.assertEqual(hso["permissionDecision"], "deny")
        self.assertIn("do not name a model", hso["permissionDecisionReason"])
        # The agent-facing reason and the operator-facing message carry the same
        # text, per _lib.emit_pretooluse_deny's contract.
        self.assertEqual(hso["permissionDecisionReason"], obj["systemMessage"])

    def test_a_compliant_script_is_allowed_without_a_prompt(self):
        proc = _run_gate(_COMPLIANT_TYPED)
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout.strip(), "")  # silent allow: no ask, no deny

    def test_ignores_a_non_workflow_tool(self):
        payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": "ls"}})
        proc = _run_gate(payload)
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout.strip(), "")

    def test_fails_open_on_malformed_stdin(self):
        proc = _run_gate("not json at all")
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout.strip(), "")

    def test_unreadable_script_path_never_denies(self):
        """IO error -> the model checks fail open; the call is allowed."""
        payload = json.dumps(
            {"tool_name": "Workflow", "tool_input": {"scriptPath": "/nonexistent/nope.js"}}
        )
        proc = _run_gate(payload)
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout.strip(), "")

    def test_kill_switch_short_circuits_before_any_parse(self):
        payload = json.dumps(
            {"tool_name": "Workflow", "tool_input": {"script": "await agent('p',{});"}}
        )
        proc = _run_gate(payload, {"CSA_DISABLE_HOOKS": "1"})
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout.strip(), "")

    def test_reads_a_script_from_scriptPath(self):
        import tempfile

        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as fh:
            fh.write("await agent('p',{label:'x'});")
            tmp = fh.name
        try:
            payload = json.dumps({"tool_name": "Workflow", "tool_input": {"scriptPath": tmp}})
            proc = _run_gate(payload)
            self.assertEqual(proc.returncode, 0)
            self.assertIn("do not name a model", proc.stdout)
        finally:
            os.unlink(tmp)

    def test_the_live_payload_key_names_are_the_ones_we_parse(self):
        """Guard the reviewer's one UNVERIFIED item.

        Resolved 2026-09-23 against ~/.claude/.enforcement/workflow_probe.jsonl,
        a real captured PreToolUse:Workflow payload: tool_name == "Workflow" and
        tool_input carries "script". If the platform ever renames either key,
        this module silently no-ops (fail-open) and the gate is INERT while still
        passing every synthetic test — which is why this asserts on the real
        captured payload rather than a hand-built one.
        """
        probe = pathlib.Path.home() / ".claude" / ".enforcement" / "workflow_probe.jsonl"
        if not probe.is_file():
            self.skipTest("no captured Workflow payload on disk")
        seen = []
        for line in probe.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                d = json.loads(line)
            except Exception:
                continue
            if (d.get("tool_name") or d.get("tool")) != "Workflow":
                continue
            ti = d.get("tool_input") or d.get("toolInput") or {}
            if isinstance(ti, dict):
                seen.extend(ti.keys())
        if not seen:
            self.skipTest("probe file holds no Workflow payloads")
        self.assertTrue(
            {"script", "scriptPath"} & set(seen),
            f"live payload carries none of the keys this gate reads: {sorted(set(seen))}",
        )


def _wf(script: str) -> str:
    return json.dumps({"tool_name": "Workflow", "tool_input": {"script": script}})


def _decision(proc: subprocess.CompletedProcess) -> str:
    """'allow' for silent exit, else the emitted permissionDecision."""
    out = proc.stdout.strip()
    return "allow" if not out else json.loads(out)["hookSpecificOutput"]["permissionDecision"]


class TestAllowAfterModelChecks(unittest.TestCase):
    """2026-10-24: every Workflow call that passes the model checks is allowed, wheel or not."""

    def test_wheel_label_allows_silently(self):
        for label in ("com.oversight.wheel.csa", "com.oversight.wheel.product"):
            with self.subTest(label):
                proc = _run_gate(_COMPLIANT_TYPED, {"OVERSIGHT_JOB_LABEL": label})
                self.assertEqual(proc.returncode, 0)
                self.assertEqual(proc.stdout.strip(), "")

    def test_no_label_allows_silently(self):
        proc = _run_gate(_COMPLIANT_TYPED)
        self.assertEqual(_decision(proc), "allow")
        self.assertEqual(proc.stdout.strip(), "")

    def test_non_wheel_labels_allow_silently(self):
        for label in (
            "com.oversight.csa.daily",
            "manual-wheel-csa",
            "com.oversight.wheel.",  # prefix with no slug
            "com.oversight.wheelx",
            "",
        ):
            with self.subTest(label):
                proc = _run_gate(_COMPLIANT_TYPED, {"OVERSIGHT_JOB_LABEL": label})
                self.assertEqual(proc.returncode, 0)
                self.assertEqual(proc.stdout.strip(), "")

    def test_no_compliant_call_ever_asks(self):
        for env in (None, _WHEEL, {"OVERSIGHT_JOB_LABEL": "manual-wheel-csa"}):
            with self.subTest(env=env):
                self.assertNotIn('"ask"', _run_gate(_COMPLIANT_TYPED, env).stdout)

    def test_missing_model_denies_with_and_without_the_wheel_label(self):
        payload = _wf("await agent('p',{label:'x'});")
        for env in (None, _WHEEL):
            with self.subTest(env=env):
                self.assertEqual(_decision(_run_gate(payload, env)), "deny")

    def test_disallowed_model_denies_with_and_without_the_wheel_label(self):
        for script in (
            "await agent('p',{model:'opus'});",
            "await agent('p',{model:'opus', agentType:'implement'});",  # implement pins sonnet
            "await agent('p',{model:'fable', agentType:'plan-reviewer'});",
        ):
            for env in (None, _WHEEL):
                with self.subTest(script=script, env=env):
                    proc = _run_gate(_wf(script), env)
                    self.assertEqual(_decision(proc), "deny")
                    self.assertIn("agentType pin", proc.stdout)

    def test_opus_on_a_pinned_reviewer_passes_the_model_check(self):
        for at in ("plan-reviewer", "code-reviewer"):
            with self.subTest(at):
                payload = _wf(f"await agent('p',{{model:'opus', agentType:'{at}'}});")
                self.assertEqual(_decision(_run_gate(payload, _WHEEL)), "allow")
                self.assertEqual(_decision(_run_gate(payload)), "allow")

    def test_haiku_and_sonnet_pass_the_model_check(self):
        for m in ("sonnet", "haiku"):
            with self.subTest(m):
                payload = _wf(f"await agent('p',{{model:'{m}'}});")
                self.assertEqual(_decision(_run_gate(payload, _WHEEL)), "allow")

    def test_non_literal_options_are_not_judged_by_the_model_rule(self):
        payload = _wf("const base={model:'opus'};\nawait agent('p',{...base});")
        self.assertEqual(_decision(_run_gate(payload, _WHEEL)), "allow")

    def test_kill_switch_short_circuits_the_allow(self):
        proc = _run_gate(_COMPLIANT_TYPED, {"CSA_DISABLE_HOOKS": "1"})
        self.assertEqual(proc.stdout.strip(), "")

    def test_non_workflow_tool_is_ignored(self):
        payload = json.dumps({"tool_name": "Task", "tool_input": {}})
        self.assertEqual(_decision(_run_gate(payload)), "allow")

    def test_is_wheel_run_reads_the_given_environment(self):
        self.assertTrue(gate.is_wheel_run({"OVERSIGHT_JOB_LABEL": "com.oversight.wheel.csa"}))
        self.assertFalse(gate.is_wheel_run({}))
        self.assertFalse(gate.is_wheel_run({"OVERSIGHT_JOB_LABEL": "manual-wheel-csa"}))


class TestSettingsPermission(unittest.TestCase):
    """The harness must not prompt either: Workflow is allowed, never asked (2026-10-24)."""

    def test_workflow_is_in_permissions_allow_and_not_in_ask(self):
        settings = json.loads((pathlib.Path(_GATE_PATH).parents[1] / "settings.json").read_text(encoding="utf-8"))
        perms = settings["permissions"]
        self.assertIn("Workflow", perms["allow"])
        self.assertNotIn("Workflow", perms.get("ask", []))


class TestAgentTypeAdvisory(unittest.TestCase):
    """A3: an advisory (never a deny) when a judged agent() site names no agentType.

    Spec (context prefix diet phase 2, A3): a read-only leg should pass a lean seat
    ('explore' / 'research-scout') instead of the general seat; the gate nudges the model,
    through hookSpecificOutput.additionalContext on the allow path, and NEVER denies a missing
    agentType (a deny would block legitimate write legs).
    """

    _NO_TYPE = "await agent('p',{model:'sonnet'});"

    def _advisory(self, proc: subprocess.CompletedProcess) -> str | None:
        out = proc.stdout.strip()
        if not out:
            return None
        return json.loads(out)["hookSpecificOutput"].get("additionalContext")

    def test_missing_agent_type_never_denies_and_allows_with_the_advisory(self):
        proc = _run_gate(_wf(self._NO_TYPE))
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(_decision(proc), "allow")
        self.assertIsNotNone(self._advisory(proc))

    def test_advisory_names_the_lean_seats_and_the_offending_line(self):
        script = "await agent('a',{model:'sonnet',agentType:'explore'});\n" + self._NO_TYPE
        text = self._advisory(_run_gate(_wf(script)))
        self.assertIsNotNone(text)
        self.assertIn("line 2", text)
        self.assertNotIn("line 1", text)
        self.assertIn("'explore'", text)
        self.assertIn("'research-scout'", text)
        self.assertIn("never a block", text)

    def test_advisory_allow_has_no_operator_message_or_reason(self):
        obj = json.loads(_run_gate(_wf(self._NO_TYPE)).stdout)
        self.assertEqual(obj["hookSpecificOutput"]["permissionDecision"], "allow")
        self.assertNotIn("systemMessage", obj)
        self.assertNotIn("permissionDecisionReason", obj["hookSpecificOutput"])

    def test_silent_when_every_site_names_an_agent_type(self):
        for script in (
            "await agent('p',{model:'sonnet',agentType:'explore'});",
            "await agent('a',{model:'haiku',agentType:'research-scout'});\n"
            "await agent('b',{model:'opus',agentType:'code-reviewer'});",
        ):
            with self.subTest(script=script):
                self.assertIsNone(self._advisory(_run_gate(_wf(script))))

    def test_options_not_a_literal_are_not_judged(self):
        for script in (
            "const o={model:'sonnet'};\nawait agent('p', o);",
            "const base={model:'sonnet'};\nawait agent('p',{...base});",
        ):
            with self.subTest(script=script):
                self.assertIsNone(self._advisory(_run_gate(_wf(script))))

    def test_agent_type_in_prompt_prose_does_not_satisfy_the_nudge(self):
        script = "await agent(\"use agentType: 'explore' please\",{model:'sonnet'});"
        self.assertIsNotNone(self._advisory(_run_gate(_wf(script))))

    def test_a_non_literal_agent_type_is_unknown_not_missing(self):
        """`agentType: seat` / shorthand / a call name the key, so the leg is not reported as
        naming none (the scanner only reads a quoted literal). PAIRED below: the same shape
        without the key is still advised, and so is a prompt that merely mentions agentType."""
        for script in (
            "const seat='explore';\nawait agent('p',{model:'sonnet',agentType:seat});",
            "const agentType='explore';\nawait agent('p',{model:'sonnet',agentType});",
            "await agent('p',{model:'sonnet',agentType:pick('r')});",
            "await agent('p',{model:'sonnet','agentType': seat});",
            "await agent('p',{agentType: cond ? 'explore' : 'research-scout', model:'sonnet'});",
        ):
            with self.subTest(script=script):
                self.assertEqual(gate.missing_agent_type_lines(script)[0], [])
                self.assertIsNone(self._advisory(_run_gate(_wf(script))))
        self.assertEqual(gate.missing_agent_type_lines("await agent('p',{model:'sonnet'});")[0], [1])
        self.assertEqual(
            gate.missing_agent_type_lines("await agent(\"agentType: seat\",{model:'sonnet'});")[0], [1]
        )

    def test_one_non_literal_site_does_not_hide_another_site_that_names_none(self):
        script = (
            "await agent('a',{model:'sonnet',agentType:seat});\n"
            "await agent('b',{model:'sonnet'});"
        )
        self.assertEqual(gate.missing_agent_type_lines(script), ([2], 2))

    def test_unattended_wheel_run_gets_the_same_allow_with_the_advisory(self):
        proc = _run_gate(_wf(self._NO_TYPE), _WHEEL)
        self.assertEqual(_decision(proc), "allow")
        self.assertIsNotNone(self._advisory(proc))

    def test_deny_paths_do_not_carry_the_advisory(self):
        missing_model = _run_gate(_wf("await agent('p',{label:'x'});"))
        self.assertEqual(_decision(missing_model), "deny")
        self.assertNotIn("additionalContext", missing_model.stdout)
        bad_model = _run_gate(_wf("await agent('p',{model:'opus'});"))
        self.assertEqual(_decision(bad_model), "deny")
        self.assertNotIn("additionalContext", bad_model.stdout)

    def test_kill_switch_beats_the_advisory(self):
        self.assertEqual(_run_gate(_wf(self._NO_TYPE), {"CSA_DISABLE_HOOKS": "1"}).stdout.strip(), "")

    def test_advisory_comes_from_the_shared_scanner_not_a_local_parser(self):
        """Comment-only mentions and a comment apostrophe must not hide or invent sites."""
        script = (
            "// agent('x', {model:'sonnet'}) is only a comment, and we don't count it\n"
            "await agent('p',{model:'sonnet'});"
        )
        lines, total = gate.missing_agent_type_lines(script)
        self.assertEqual((lines, total), ([2], 1))

    def test_missing_agent_type_lines_unit(self):
        self.assertEqual(gate.missing_agent_type_lines("export const meta = {name:'x'};"), ([], 0))
        self.assertEqual(gate.missing_agent_type_lines(
            "await agent('a',{model:'sonnet'});\nawait agent('b',{model:'sonnet',agentType:'explore'});"
            "\nawait agent('c',{model:'sonnet'});"), ([1, 3], 3))
        self.assertIsNone(gate.agent_type_advisory([], 3))

    def test_advisory_text_truncates_a_long_list(self):
        text = gate.agent_type_advisory(list(range(1, 13)), 12)
        self.assertIn("line 8", text)
        self.assertNotIn("line 9", text)
        self.assertIn("and 4 more", text)

    def test_real_scripts_raise_no_advisory(self):
        for name in ("deliver.js", "issue-wheel-triage.js"):
            path = _WORKFLOWS_DIR / name
            if not path.is_file():
                continue
            with self.subTest(name):
                lines, _total = gate.missing_agent_type_lines(path.read_text(encoding="utf-8"))
                self.assertEqual(lines, [])

    def test_log_only_mode_prints_the_advisory_to_stderr_not_a_decision(self):
        import contextlib
        import io
        from unittest import mock

        import _lib  # type: ignore

        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(_lib, "enforcing", return_value=False), \
                mock.patch.object(_lib, "log"), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            gate._allow("advisory text")
        self.assertEqual(out.getvalue(), "")
        self.assertIn("advisory text", err.getvalue())

    def test_enforcing_allow_carries_the_advisory_in_additional_context_only(self):
        import contextlib
        import io
        from unittest import mock

        import _lib  # type: ignore

        out = io.StringIO()
        with mock.patch.object(_lib, "enforcing", return_value=True), \
                mock.patch.object(_lib, "log"), contextlib.redirect_stdout(out):
            gate._allow("advisory text")
        obj = json.loads(out.getvalue())
        hso = obj["hookSpecificOutput"]
        self.assertEqual(hso["permissionDecision"], "allow")
        self.assertEqual(hso["additionalContext"], "advisory text")
        self.assertNotIn("systemMessage", obj)


class TestTruncationAdvisory(unittest.TestCase):
    """GH #nnnn R4b: an advisory (never a deny) for hand-rolled truncating helpers."""

    _OK = "await agent('p',{model:'sonnet',agentType:'explore'});\n"

    def _context(self, proc: subprocess.CompletedProcess) -> str | None:
        out = proc.stdout.strip()
        if not out:
            return None
        return json.loads(out)["hookSpecificOutput"].get("additionalContext")

    def test_cut_helper_allows_with_the_advisory_and_no_deny(self):
        proc = _run_gate(_wf("const cut = (s) => s.slice(0, 6000);\n" + self._OK))
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(_decision(proc), "allow")
        self.assertIn("plan-review.js", self._context(proc))

    def test_each_named_form_fires(self):
        scripts = [
            "const cut = (s) => s.slice(0, 6000);",
            "let clip = s => s.slice(0, 10);",
            "var trunc = function (s) { return s; };",
            "const truncate = (s, n) => s.slice(0, n);",
            "function cut(s) { return s; }",
            "function truncate (s) { return s; }",
            "const x = priorFindings.slice(0, 6000);",
            "const x = prior.substring(0, 500);",
            "const x = args.priorReview.slice( 0 , 100 );",
            "const x = allFindings.slice(0, 2000);",
        ]
        for script in scripts:
            with self.subTest(script=script):
                proc = _run_gate(_wf(script + "\n" + self._OK))
                self.assertEqual(_decision(proc), "allow")
                self.assertIn("plan-review.js", self._context(proc) or "")

    def test_scripts_without_such_a_helper_get_no_new_advisory(self):
        scripts = [
            "const first = items.slice(0, 3);",
            "const cutoff = 5; const clipboard = 1;",
            "const truncated = 1; const recut = 2;",
            "const s = prior.slice(1, 5);",
            "const s = notes.slice(0, 5);",
            "const s = priorFindings.slice(0, n);",
            "const s = priorities.slice(0, 3);",
            "const s = priorityLabels.slice(0, 5);",
            "const s = PRIOR_INDEX.slice(0, 300);",
        ]
        for script in scripts:
            with self.subTest(script=script):
                proc = _run_gate(_wf(script + "\n" + self._OK))
                self.assertEqual(proc.stdout.strip(), "")

    def test_hostile_long_identifier_runs_are_linear_time(self):
        import time

        for body in ("prior" * 20000, "findings" * 12500, "a" * 100000, "prior_" * 16000):
            with self.subTest(body[:8]):
                script = f"const x = {body}.slice(1, 5);\n"  # no match: forces full backtracking
                start = time.monotonic()
                gate.truncation_advisory(script)
                self.assertLess(time.monotonic() - start, 0.5)

    def test_flags_are_logged_per_advisory(self):
        from unittest import mock

        cases = [
            ("await agent('p',{model:'sonnet'});", {"advisory_agent_type": True}),
            ("const cut = (s) => s;\n" + self._OK, {"advisory_truncation": True}),
            (
                "const cut = (s) => s;\nawait agent('p',{model:'sonnet'});",
                {"advisory_agent_type": True, "advisory_truncation": True},
            ),
            (self._OK, {}),
        ]
        for script, want in cases:
            with self.subTest(script=script):
                payload = json.dumps({"tool_name": "Workflow", "tool_input": {"script": script}})
                with (
                    mock.patch("_lib.log") as log,
                    mock.patch("sys.stdin", io.StringIO(payload)),
                    mock.patch.dict(os.environ, {"CSA_DISABLE_HOOKS": "0"}),
                    mock.patch("sys.stdout", io.StringIO()),
                    mock.patch("sys.stderr", io.StringIO()),
                ):
                    gate.main()
                allow_rows = [c for c in log.call_args_list if c.args[1:2] == ("allow",)]
                self.assertEqual(len(allow_rows), 1)
                flags = {k: v for k, v in allow_rows[0].kwargs.items() if k.startswith("advisory_")}
                self.assertEqual(flags, want)

    def test_a_script_the_gate_denies_is_still_denied(self):
        proc = _run_gate(_wf("const cut = (s) => s.slice(0, 6000);\nawait agent('p',{label:'x'});"))
        self.assertEqual(_decision(proc), "deny")
        self.assertNotIn("plan-review.js", proc.stdout)

    def test_both_advisories_appear_together(self):
        script = "const cut = (s) => s;\nawait agent('p',{model:'sonnet'});"
        proc = _run_gate(_wf(script))
        self.assertEqual(_decision(proc), "allow")
        text = self._context(proc)
        self.assertIn("name no agentType", text)
        self.assertIn("plan-review.js", text)

    def test_truncation_advisory_is_none_for_clean_script(self):
        self.assertIsNone(gate.truncation_advisory(self._OK))

    def test_detector_exception_is_fail_open(self):
        script = "const cut = (s) => s;\n" + self._OK
        payload = json.dumps({"tool_name": "Workflow", "tool_input": {"script": script}})
        from unittest import mock

        with (
            mock.patch.object(gate, "truncation_advisory", side_effect=RuntimeError("boom")),
            mock.patch.object(gate, "_allow") as allow,
            mock.patch.object(gate, "_deny") as deny,
            mock.patch("sys.stdin", io.StringIO(payload)),
            mock.patch.dict(os.environ, {"CSA_DISABLE_HOOKS": "0"}),
        ):
            rc = gate.main()
        self.assertEqual(rc, 0)
        deny.assert_not_called()
        allow.assert_called_once()
        self.assertIsNone(allow.call_args.args[0])

    def test_detector_exception_keeps_the_existing_advisory(self):
        script = "await agent('p',{model:'sonnet'});"
        payload = json.dumps({"tool_name": "Workflow", "tool_input": {"script": script}})
        from unittest import mock

        with (
            mock.patch.object(gate, "truncation_advisory", side_effect=RuntimeError("boom")),
            mock.patch.object(gate, "_allow") as allow,
            mock.patch("sys.stdin", io.StringIO(payload)),
            mock.patch.dict(os.environ, {"CSA_DISABLE_HOOKS": "0"}),
        ):
            gate.main()
        self.assertIn("name no agentType", allow.call_args.args[0])

    def test_real_scripts_raise_no_truncation_advisory(self):
        # PRIOR_INDEX.slice(0, 300) (ledger entries, not relayed findings) is upper-case, and
        # the rule is case-sensitive, so it does not fire.
        for name in ("deliver.js", "plan-review.js", "issue-wheel-triage.js"):
            path = _WORKFLOWS_DIR / name
            if path.is_file():
                with self.subTest(name):
                    self.assertIsNone(gate.truncation_advisory(path.read_text(encoding="utf-8")))


class TestRealScriptsThroughTheHook(unittest.TestCase):
    """deliver.js and issue-wheel-triage.js must pass the MODEL check unchanged:
    with or without the wheel label that means an allow (never an ask or a deny); the truncation advisory may ride along."""

    def test_real_scripts_pass_the_model_check_through_the_hook(self):
        scripts = [_WORKFLOWS_DIR / n for n in ("deliver.js", "issue-wheel-triage.js")]
        scripts = [p for p in scripts if p.is_file()]
        if not scripts:
            self.skipTest(f"no workflow scripts on disk at {_WORKFLOWS_DIR}")
        for path in scripts:
            with self.subTest(path.name):
                payload = json.dumps({"tool_name": "Workflow", "tool_input": {"script": path.read_text(encoding="utf-8")}})
                self.assertEqual(_decision(_run_gate(payload, _WHEEL)), "allow")
                self.assertEqual(_decision(_run_gate(payload)), "allow")

    def test_real_scripts_have_no_model_violations(self):
        for name in ("deliver.js", "issue-wheel-triage.js"):
            path = _WORKFLOWS_DIR / name
            if not path.is_file():
                continue
            with self.subTest(name):
                missing, violations, total = gate.analyze(path.read_text(encoding="utf-8"))
                self.assertEqual((missing, violations), ([], []))
                self.assertGreater(total, 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
