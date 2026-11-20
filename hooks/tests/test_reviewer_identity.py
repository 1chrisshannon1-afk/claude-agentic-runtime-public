"""Tests for hooks/reviewer_identity.py (OtherApp #nnnn + #nnnn).

Each case builds an isolated temp `~/.claude` with synthetic ledgers and
transcripts in the REAL record shapes (`_identity_fixtures`). No test reads or
writes the real `~/.claude`. Plan test ids (T1, T4, T5, T6, T9 to T12, T19,
T22, T26, T27) are named in the class docstrings.
"""

from __future__ import annotations

import os

import pytest

import _identity_fixtures as fx
import reviewer_identity as ri

pytestmark = pytest.mark.identity_enforced

NOW = 1_792_000_000.0  # a fixed record time
KEY = "precommit:0123456789abcdef"
OLD_KEY = "precommit:fedcba9876543210"
SHA = "a" * 40
TA = "trust-architect"
CR = "code-reviewer"
AID = "a1b2c3d4e5f600001"
TUID = "toolu_fixture0001"
RUN = "wf_test0001-abc"


@pytest.fixture
def home(tmp_path):
    h = tmp_path / "home"
    (h / ".claude").mkdir(parents=True)
    return h


def verify(br, key=KEY, outcome="clean", declared=None, allowed=None, record_epoch=NOW, agent_id=None, tuid=None):
    return ri.verify_reviewer(
        declared_type=declared if declared is not None else br.agent_type,
        agent_id=agent_id if agent_id is not None else br.agent_id,
        tool_use_id=tuid if tuid is not None else br.tool_use_id,
        outcome=outcome,
        key=key,
        record_epoch=record_epoch,
        allowed_types=allowed if allowed is not None else frozenset({CR, TA}),
        claude_dir=br.claude_dir,
    )


def custom(home, records, *, agent_type=TA, agent_id=AID, run_id=None, stop=True, mtime=None):
    """A reviewer whose transcript is exactly `records` (built with fx helpers)."""
    claude = os.path.join(str(home), ".claude")
    tdir = fx.transcript_dir(claude, run_id)
    transcript = os.path.join(tdir, f"agent-{agent_id}.jsonl")
    meta = os.path.join(tdir, f"agent-{agent_id}.meta.json")
    fx.write_jsonl(transcript, records)
    fx.write_meta(meta, agent_type)
    t = NOW if mtime is None else mtime
    os.utime(transcript, (t, t))
    if stop:
        fx.add_stop(claude, agent_id, agent_type, NOW - 30, transcript_path=transcript)
    argv = ["--reviewer", agent_type, "--reviewer-agent-id", agent_id, "--reviewer-tool-use-id", run_id or TUID]
    return fx.BoundReviewer(argv, {"HOME": str(home)}, agent_id, run_id or TUID, agent_type, transcript, meta, claude, run_id)


def std_records(key=KEY, *, prompt=None, verdict=None, extra_before_verdict=(), tool=True, first_quotes=True, aid=AID):
    """prompt (with key) -> first assistant text -> tool_use -> tool_result -> extras -> verdict."""
    t = NOW - 100
    recs = [
        fx.attachment(aid, t),
        fx.user_prompt(prompt if prompt is not None else f"Review. Frozen key: {key}", aid, t + 1),
    ]
    if first_quotes:
        recs.append(fx.assistant_text(f"Quoting {key}", aid, t + 5))
    if tool:
        recs.append(fx.assistant_tool_use("Read", {"file_path": "/a"}, aid, t + 10))
        recs.append(fx.tool_result("body", aid, t + 11))
    recs.extend(extra_before_verdict)
    if verdict is not None:
        recs.append(fx.assistant_text(verdict, aid, t + 50))
    return recs


def code_of(v):
    return v.reason_code


class TestModes:
    """T1."""

    @pytest.fixture(autouse=True)
    def _consts(self, monkeypatch):
        monkeypatch.setattr(ri, "_MODE_OVERRIDE", None)
        monkeypatch.setattr(ri, "WARN_FROM", "2026-10-27T00:00:00Z")
        monkeypatch.setattr(ri, "ENFORCE_FROM", "2026-11-03T00:00:00Z")

    @pytest.mark.parametrize(
        "iso_now, expected",
        [
            ("2026-10-26T23:59:59Z", ri.MODE_OFF),
            ("2026-10-27T00:00:00Z", ri.MODE_WARN),
            ("2026-11-02T23:59:59Z", ri.MODE_WARN),
            ("2026-11-03T00:00:00Z", ri.MODE_ENFORCE),
            ("2027-01-01T00:00:00Z", ri.MODE_ENFORCE),
        ],
    )
    def test_boundaries(self, iso_now, expected):
        assert ri.resolve_mode(ri.parse_iso(iso_now)) == expected

    def test_constants_none_is_off(self, monkeypatch):
        monkeypatch.setattr(ri, "WARN_FROM", None)
        monkeypatch.setattr(ri, "ENFORCE_FROM", None)
        assert ri.resolve_mode(ri.parse_iso("2030-01-01T00:00:00Z")) == ri.MODE_OFF

    def test_argument_override_beats_module_override_beats_constants(self, monkeypatch):
        late = ri.parse_iso("2030-01-01T00:00:00Z")
        monkeypatch.setattr(ri, "_MODE_OVERRIDE", ri.MODE_WARN)
        assert ri.resolve_mode(late) == ri.MODE_WARN
        assert ri.resolve_mode(late, ri.MODE_OFF) == ri.MODE_OFF

    def test_unknown_override_raises_and_safe_mode_enforces(self):
        with pytest.raises(ValueError):
            ri.resolve_mode(NOW, "maybe")
        assert ri.safe_mode(NOW, "maybe") == ri.MODE_ENFORCE

    def test_unparsable_constant_fails_closed(self, monkeypatch):
        monkeypatch.setattr(ri, "ENFORCE_FROM", "not a date")
        assert ri.safe_mode(NOW) == ri.MODE_ENFORCE

    def test_injected_clock_is_used_when_now_omitted(self, monkeypatch):
        monkeypatch.setattr(ri, "_clock", lambda: ri.parse_iso("2026-11-10T00:00:00Z"))
        assert ri.resolve_mode() == ri.MODE_ENFORCE


class TestShape:
    def test_missing_ids(self, home):
        br = fx.bound_reviewer(home, KEY)
        for kw in ({"agent_id": ""}, {"tuid": ""}):
            v = ri.verify_reviewer(
                declared_type=TA,
                agent_id=kw.get("agent_id", AID),
                tool_use_id=kw.get("tuid", TUID),
                outcome="clean",
                key=KEY,
                record_epoch=NOW,
                allowed_types=frozenset({TA}),
                claude_dir=br.claude_dir,
            )
            assert not v.ok and code_of(v) == ri.REASON_IDENTITY_MISSING

    @pytest.mark.parametrize("bad", ["../../etc", "a b", "x*", "", "-lead"])
    def test_bad_id_shape_never_reaches_a_glob(self, home, bad):
        br = fx.bound_reviewer(home, KEY)
        v = verify(br, agent_id=bad or "!", tuid=TUID)
        assert not v.ok and code_of(v) == ri.REASON_BAD_ID_SHAPE

    @pytest.mark.parametrize("bad", ["", "precommit:abc", "sha:zz", "HEAD", KEY + "0"])
    def test_bad_key_shape(self, home, bad):
        br = fx.bound_reviewer(home, KEY)
        v = verify(br, key=bad)
        assert not v.ok and code_of(v) == ri.REASON_BAD_KEY_SHAPE

    @pytest.mark.parametrize("good", [KEY, f"sha:{SHA}", SHA])
    def test_good_key_shapes(self, good):
        assert ri.key_shape_ok(good)


class TestAcceptAndType:
    """T4, T5, T6 accepted case."""

    def test_accepted_bound_reviewer(self, home):
        br = fx.bound_reviewer(home, KEY, now=NOW)
        v = verify(br)
        assert v.ok and v.evidence == ri.EVIDENCE_STOP, v

    @pytest.mark.parametrize("meta_type", ["general-purpose", "devops-architect", "implement", "Plan"])
    def test_non_reviewer_meta_type_refused(self, home, meta_type):
        br = fx.bound_reviewer(home, KEY, agent_type=meta_type, now=NOW)
        v = verify(br)
        assert not v.ok and code_of(v) == ri.REASON_TYPE_NOT_ALLOWED

    def test_declared_type_must_equal_meta(self, home):
        br = fx.bound_reviewer(home, KEY, agent_type=CR, now=NOW)
        v = verify(br, declared=TA)
        assert not v.ok and code_of(v) == ri.REASON_TYPE_MISMATCH

    def test_high_tier_standard_reviewer_refused_trust_architect_accepted(self, home):
        std = fx.bound_reviewer(home, KEY, agent_type="code-reviewer-standard", agent_id="a00000000000000a1", now=NOW)
        assert code_of(verify(std, allowed=frozenset({CR, TA}))) == ri.REASON_TYPE_NOT_ALLOWED
        ta = fx.bound_reviewer(home, KEY, agent_type=TA, now=NOW)
        assert verify(ta, allowed=frozenset({CR, TA})).ok

    def test_journal_label_is_never_consulted(self, home):
        br = fx.bound_reviewer(home, KEY, agent_type=CR, now=NOW)
        with open(br.meta, "w", encoding="utf-8") as fh:
            fh.write('{"agentType": "code-reviewer", "label": "trust-architect"}')
        assert code_of(verify(br, declared=TA)) == ri.REASON_TYPE_MISMATCH

    def test_trust_surface_requires_trust_architect(self):
        types = ri.required_reviewer_types(["a.py"], "high", trust_surface=True)
        assert types == frozenset({TA})

    def test_undetermined_trust_surface_takes_both_opus_reviewers(self):
        types = ri.required_reviewer_types(["a.py"], "high", trust_surface=None)
        assert types == frozenset({CR, TA})

    def test_standard_reviewer_only_at_moderate_when_seat_live(self, monkeypatch):
        monkeypatch.setenv("CSA_MODERATE_SEAT_LIVE", "1")
        assert "code-reviewer-standard" in ri.required_reviewer_types(["a.py"], "moderate", trust_surface=False)
        assert "code-reviewer-standard" not in ri.required_reviewer_types(["a.py"], "high", trust_surface=False)
        monkeypatch.delenv("CSA_MODERATE_SEAT_LIVE", raising=False)
        assert "code-reviewer-standard" not in ri.required_reviewer_types(["a.py"], "moderate", trust_surface=False)

    def test_meta_missing_and_unreadable(self, home):
        br = fx.bound_reviewer(home, KEY, now=NOW)
        os.remove(br.meta)
        assert code_of(verify(br)) == ri.REASON_META_MISSING
        with open(br.meta, "w", encoding="utf-8") as fh:
            fh.write("{not json")
        assert code_of(verify(br)) == ri.REASON_META_UNREADABLE

    def test_unknown_agent_has_no_transcript(self, home):
        br = fx.bound_reviewer(home, KEY, now=NOW)
        assert code_of(verify(br, agent_id="a9999999999999999")) == ri.REASON_TRANSCRIPT_NOT_FOUND

    def test_transcript_record_with_another_agent_id_refused(self, home):
        recs = std_records(verdict=fx.verdict_line(KEY))
        recs[3]["agentId"] = "aOTHER00000000001"
        br = custom(home, recs)
        assert code_of(verify(br)) == ri.REASON_TRANSCRIPT_AGENT_MISMATCH


class TestBinding:
    """T6: the key must be in brief text and the verdict must say the outcome."""

    def test_key_only_in_a_tool_result_is_refused(self, home):
        recs = std_records(prompt="Review the change.", verdict=fx.verdict_line(KEY), extra_before_verdict=[fx.tool_result(f"key {KEY}", AID, NOW - 60)])
        assert code_of(verify(custom(home, recs))) == ri.REASON_BRIEF_KEY_MISSING

    def test_no_key_in_brief_message_says_no_frozen_key(self, home):
        recs = std_records(prompt="Review the change.", verdict=fx.verdict_line(KEY))
        v = verify(custom(home, recs))
        assert code_of(v) == ri.REASON_BRIEF_KEY_MISSING and "no frozen key" in v.reason

    def test_key_in_brief_but_no_verdict_line(self, home):
        v = verify(custom(home, std_records(verdict=None)))
        assert code_of(v) == ri.REASON_VERDICT_MISSING

    def test_key_quoted_in_first_message_is_not_a_verdict(self, home):
        recs = std_records(verdict="I reviewed it and it looks fine.")
        assert code_of(verify(custom(home, recs))) == ri.REASON_VERDICT_MISSING

    def test_verdict_only_in_first_assistant_record_refused(self, home):
        t = NOW - 100
        recs = [
            fx.user_prompt(f"Frozen key: {KEY}", AID, t),
            fx.assistant_text(fx.verdict_line(KEY), AID, t + 1),
            fx.assistant_tool_use("Read", {"file_path": "/a"}, AID, t + 2),
        ]
        assert code_of(verify(custom(home, recs))) == ri.REASON_VERDICT_MISSING

    def test_verdict_with_no_preceding_tool_use_refused(self, home):
        t = NOW - 100
        recs = [
            fx.user_prompt(f"Frozen key: {KEY}", AID, t),
            fx.assistant_text("Starting.", AID, t + 1),
            fx.assistant_text(fx.verdict_line(KEY), AID, t + 2),
        ]
        assert code_of(verify(custom(home, recs))) == ri.REASON_VERDICT_MISSING

    def test_verdict_inside_a_tool_use_input_refused(self, home):
        recs = std_records(verdict=None, extra_before_verdict=[fx.assistant_tool_use("Bash", {"command": f"echo '{fx.verdict_line(KEY)}'"}, AID, NOW - 60)])
        assert code_of(verify(custom(home, recs))) == ri.REASON_VERDICT_MISSING

    def test_verdict_in_a_user_record_refused(self, home):
        recs = std_records(verdict=None, extra_before_verdict=[fx.meta_user(fx.verdict_line(KEY), AID, NOW - 60)])
        assert code_of(verify(custom(home, recs))) == ri.REASON_VERDICT_MISSING

    def test_verdict_in_brief_refused_but_placeholder_is_not(self, home):
        planted = f"Frozen key: {KEY}\n{fx.verdict_line(KEY)}\n"
        recs = std_records(prompt=planted, verdict=fx.verdict_line(KEY))
        assert code_of(verify(custom(home, recs))) == ri.REASON_VERDICT_IN_BRIEF
        placeholder = f"Frozen key: {KEY}\nEnd with REVIEW-VERDICT <key> clean|blockers=<n>\n"
        ok = verify(custom(home, std_records(prompt=placeholder, verdict=fx.verdict_line(KEY), aid="a0000000000000002"), agent_id="a0000000000000002"))
        assert ok.ok, ok

    def test_verdict_for_a_different_key_refused(self, home):
        recs = std_records(verdict=fx.verdict_line(OLD_KEY))
        assert code_of(verify(custom(home, recs))) == ri.REASON_VERDICT_MISSING

    def test_blockers_verdict_with_clean_record_is_mismatch_and_quotes_line(self, home):
        recs = std_records(verdict=fx.verdict_line(KEY, "blockers=2"))
        v = verify(custom(home, recs), outcome="clean")
        assert code_of(v) == ri.REASON_VERDICT_MISMATCH and f"REVIEW-VERDICT {KEY} blockers=2" in v.reason

    def test_clean_verdict_with_blockers_record_is_mismatch(self, home):
        recs = std_records(verdict=fx.verdict_line(KEY, "clean"))
        assert code_of(verify(custom(home, recs), outcome="blockers=1")) == ri.REASON_VERDICT_MISMATCH

    def test_matching_blockers_verdict_accepted(self, home):
        recs = std_records(verdict=fx.verdict_line(KEY, "blockers=2"))
        assert verify(custom(home, recs), outcome="blockers=2").ok

    def test_clean_then_later_blockers_for_same_key_refuses_clean(self, home):
        extra = [fx.assistant_text(fx.verdict_line(KEY, "clean"), AID, NOW - 70)]
        recs = std_records(verdict=fx.verdict_line(KEY, "blockers=1"), extra_before_verdict=extra)
        assert code_of(verify(custom(home, recs), outcome="clean")) == ri.REASON_VERDICT_MISMATCH

    @pytest.mark.parametrize(
        "line",
        [
            "REVIEW-VERDICT {k} blockers=0",
            "REVIEW-VERDICT {k} clean|blockers=<n>",
            "REVIEW-VERDICT {k} CLEAN",
            "  REVIEW-VERDICT {k} clean",
            "verdict: REVIEW-VERDICT {k} clean",
            "REVIEW-VERDICT {k} clean and more",
        ],
    )
    def test_malformed_verdict_lines_never_match(self, home, line):
        recs = std_records(verdict=line.format(k=KEY))
        assert code_of(verify(custom(home, recs))) == ri.REASON_VERDICT_MISSING

    def test_prefix_of_key_never_matches(self, home):
        longer = KEY + "ab"  # not a legal key, but a longer hex run still must not match
        recs = std_records(prompt=f"Frozen key: {longer}", verdict=fx.verdict_line(KEY))
        assert code_of(verify(custom(home, recs))) == ri.REASON_BRIEF_KEY_MISSING

    def test_bare_sha_key_does_not_match_sha_prefixed_spelling(self, home):
        recs = std_records(key=f"sha:{SHA}", prompt=f"Frozen key: sha:{SHA}", verdict=fx.verdict_line(SHA))
        assert code_of(verify(custom(home, recs), key=SHA)) == ri.REASON_BRIEF_KEY_MISSING

    def test_bare_sha_key_accepted_when_spelled_bare_everywhere(self, home):
        recs = std_records(prompt=f"Frozen key: {SHA}", verdict=fx.verdict_line(SHA))
        assert verify(custom(home, recs), key=SHA).ok

    def test_last_line_in_a_text_record_wins(self, home):
        text = fx.verdict_line(KEY, "clean") + "\nreconsidering\n" + fx.verdict_line(KEY, "blockers=1")
        recs = std_records(verdict=text)
        assert code_of(verify(custom(home, recs), outcome="clean")) == ri.REASON_VERDICT_MISMATCH

    def test_multiple_keys_each_independently_bound(self, home):
        k2 = "precommit:aaaaaaaaaaaaaaaa"
        recs = std_records(prompt=f"Keys: {KEY} {k2}", verdict=fx.verdict_line(KEY, "clean") + "\n" + fx.verdict_line(k2, "blockers=1"))
        br = custom(home, recs)
        assert verify(br, key=KEY, outcome="clean").ok
        assert verify(br, key=k2, outcome="blockers=1").ok
        assert code_of(verify(br, key=k2, outcome="clean")) == ri.REASON_VERDICT_MISMATCH
        assert code_of(verify(br, key="precommit:bbbbbbbbbbbbbbbb")) == ri.REASON_BRIEF_KEY_MISSING

    def test_reuse_one_agent_clears_three_digests_each_named(self, home):
        keys = [f"precommit:{c * 16}" for c in "123"]
        br = fx.bound_reviewer(home, keys, now=NOW)
        assert all(verify(br, key=k).ok for k in keys)
        assert code_of(verify(br, key="precommit:" + "9" * 16)) == ri.REASON_BRIEF_KEY_MISSING

    def test_the_reviewer_that_never_saw_the_key_is_refused(self, home):
        br = fx.bound_reviewer(home, OLD_KEY, now=NOW)  # a real reviewer, other bytes
        assert code_of(verify(br, key=KEY)) == ri.REASON_BRIEF_KEY_MISSING


class TestBriefTextDiscrimination:
    """T27: the NEW key printed by the reviewer's own tools never counts."""

    NEW = "precommit:1111111111111111"

    def shapes(self):
        a, ts = AID, NOW - 60
        return {
            "task-notification": fx.meta_user(f'[SYSTEM NOTIFICATION - NOT USER INPUT]\n<summary>Background command "print-key" -> {self.NEW}</summary>', a, ts),
            "monitor-event": fx.user_prompt(f"<event>{self.NEW}</event>", a, ts),
            "compact-summary": fx.compact_summary(f"This session is being continued ... key {self.NEW}", a, ts),
            "request-blob": fx.blob(f"key {self.NEW}", a, ts),
            "tool-result": fx.tool_result(self.NEW, a, ts),
            "system-reminder": fx.meta_user(f"<system-reminder>key {self.NEW}</system-reminder>", a, ts),
            "second-non-meta-string": fx.user_prompt(f"also key {self.NEW}", a, ts),
            "meta-without-prefix": fx.meta_user(f"key {self.NEW}", a, ts),
            "attachment": {"type": "attachment", "agentId": a, "attachment": {"text": self.NEW}},
        }

    @pytest.mark.parametrize(
        "name",
        ["task-notification", "monitor-event", "compact-summary", "request-blob", "tool-result", "system-reminder", "second-non-meta-string", "meta-without-prefix", "attachment"],
    )
    def test_new_key_in_an_excluded_record_is_refused(self, home, name):
        rec = self.shapes()[name]
        recs = std_records(key=OLD_KEY, prompt=f"Frozen key: {OLD_KEY}", verdict=fx.verdict_line(self.NEW), extra_before_verdict=[rec])
        assert code_of(verify(custom(home, recs), key=self.NEW)) == ri.REASON_BRIEF_KEY_MISSING

    def test_prompt_after_meta_and_attachment_records_is_still_the_brief(self, home):
        t = NOW - 100
        recs = [fx.attachment(AID, t), fx.meta_user("<system-reminder>x</system-reminder>", AID, t + 1), fx.user_prompt(f"Frozen {KEY}", AID, t + 2)]
        recs += std_records(verdict=fx.verdict_line(KEY))[2:]
        assert verify(custom(home, recs)).ok

    def test_prefixed_followup_names_a_new_key_and_binds(self, home):
        recs = std_records(key=OLD_KEY, prompt=f"Frozen key: {OLD_KEY}", verdict=None)
        recs.append(fx.followup(f"The bytes changed; new key {self.NEW}", AID, NOW - 70))
        recs.append(fx.assistant_tool_use("Read", {"file_path": "/b"}, AID, NOW - 65))
        recs.append(fx.assistant_text(fx.verdict_line(self.NEW), AID, NOW - 50))
        br = custom(home, recs)
        assert verify(br, key=self.NEW).ok
        # Round 1 had no verdict for the OLD key, and the new verdict does not clear it.
        assert code_of(verify(br, key=OLD_KEY)) == ri.REASON_VERDICT_MISSING

    def test_warm_round_blockers_then_clean_for_new_key(self, home):
        recs = std_records(key=OLD_KEY, prompt=f"Frozen key: {OLD_KEY}", verdict=fx.verdict_line(OLD_KEY, "blockers=2"))
        recs.append(fx.followup(f"new key {self.NEW}", AID, NOW - 40))
        recs.append(fx.assistant_tool_use("Read", {"file_path": "/b"}, AID, NOW - 35))
        recs.append(fx.assistant_text(fx.verdict_line(self.NEW), AID, NOW - 30))
        br = custom(home, recs)
        assert verify(br, key=self.NEW, outcome="clean").ok
        assert code_of(verify(br, key=OLD_KEY, outcome="clean")) == ri.REASON_VERDICT_MISMATCH

    def test_no_dispatch_prompt_after_compaction_is_brief_lost(self, home):
        t = NOW - 100
        recs = [fx.compact_summary(f"summary mentions {KEY}", AID, t), fx.assistant_tool_use("Read", {"file_path": "/a"}, AID, t + 1), fx.assistant_text(fx.verdict_line(KEY), AID, t + 2)]
        assert code_of(verify(custom(home, recs))) == ri.REASON_BRIEF_LOST

    def test_brief_records_returns_exactly_prompt_and_prefixed_followups(self, home):
        recs = std_records(verdict=None)
        recs.append(fx.followup("hello", AID, NOW - 70))
        recs.append(fx.meta_user("no prefix", AID, NOW - 69))
        recs.append(fx.compact_summary("summary", AID, NOW - 68))
        br = custom(home, recs)
        kinds = [(b.kind) for b in ri.brief_records(br.transcript, AID)]
        assert kinds == ["prompt", "followup"]


class TestWorkflowReviewers:
    """T9 and the Revision-4 verdict channel (channel S)."""

    def wf(self, home, verdict_value=None, *, tool_name="StructuredOutput", extra=None, run_id=RUN, key=KEY, extra_before=(), with_read=True, field="review_verdict"):
        t = NOW - 100
        recs = [fx.user_prompt(f"[Workflow harness -- computed task] Frozen key: {key}", AID, t)]
        if with_read:
            recs.append(fx.assistant_tool_use("Read", {"file_path": "/a"}, AID, t + 10))
            recs.append(fx.tool_result("body", AID, t + 11))
        recs.extend(extra_before)
        payload = {"verdict": "pass", "blockers": 0, "findings": []}
        if verdict_value is not None:
            payload[field] = verdict_value
        if extra:
            payload.update(extra)
        recs.append(fx.assistant_tool_use(tool_name, payload, AID, t + 50))
        return custom(home, recs, run_id=run_id)

    def test_structured_output_only_workflow_reviewer_accepted(self, home):
        br = self.wf(home, fx.verdict_line(KEY))
        v = verify(br)
        assert v.ok and v.evidence == ri.EVIDENCE_STOP, v

    def test_blockers_value_accepted_for_blockers_record(self, home):
        br = self.wf(home, fx.verdict_line(KEY, "blockers=2"))
        assert verify(br, outcome="blockers=2").ok

    @pytest.mark.parametrize("value", [None, "", 7, ["REVIEW-VERDICT x clean"], {"a": 1}])
    def test_missing_empty_or_non_string_value_is_verdict_missing(self, home, value):
        br = self.wf(home, None, extra={"review_verdict": value} if value is not None else None)
        v = verify(br)
        assert code_of(v) == ri.REASON_VERDICT_MISSING and "review_verdict" in v.reason

    def test_mismatching_value_is_verdict_mismatch_and_quotes_it(self, home):
        br = self.wf(home, fx.verdict_line(KEY, "blockers=2"))
        v = verify(br, outcome="clean")
        assert code_of(v) == ri.REASON_VERDICT_MISMATCH and "blockers=2" in v.reason
        assert code_of(verify(self.wf(home, fx.verdict_line(KEY, "clean"), run_id=RUN + "b"), outcome="blockers=1", tuid=RUN + "b")) == ri.REASON_VERDICT_MISMATCH

    def test_value_for_another_key_is_missing(self, home):
        assert code_of(verify(self.wf(home, fx.verdict_line(OLD_KEY)))) == ri.REASON_VERDICT_MISSING

    @pytest.mark.parametrize(
        "value",
        ["Verdict: REVIEW-VERDICT {k} clean", "REVIEW-VERDICT {k} clean extra words", "REVIEW-VERDICT {k} clean\nsecond line", "prefix\nREVIEW-VERDICT {k} clean"],
    )
    def test_value_must_be_the_whole_grammar(self, home, value):
        assert code_of(verify(self.wf(home, value.format(k=KEY)))) == ri.REASON_VERDICT_MISSING

    def test_trailing_whitespace_is_stripped(self, home):
        assert verify(self.wf(home, fx.verdict_line(KEY) + " \n")).ok

    @pytest.mark.parametrize("name", ["Bash", "Write", "SendMessage", "structuredoutput", "StructuredOutput2", "mcp__StructuredOutput"])
    def test_review_verdict_in_another_tool_use_refused(self, home, name):
        assert code_of(verify(self.wf(home, fx.verdict_line(KEY), tool_name=name))) == ri.REASON_VERDICT_MISSING

    def test_review_verdict_in_nested_field_refused(self, home):
        br = self.wf(home, None, extra={"findings": [{"review_verdict": fx.verdict_line(KEY)}], "notes": fx.verdict_line(KEY)})
        assert code_of(verify(br)) == ri.REASON_VERDICT_MISSING

    def test_structured_output_in_a_task_transcript_does_not_count(self, home):
        t = NOW - 100
        recs = [
            fx.user_prompt(f"Frozen key: {KEY}", AID, t),
            fx.assistant_tool_use("Read", {"file_path": "/a"}, AID, t + 10),
            fx.assistant_tool_use("StructuredOutput", {"review_verdict": fx.verdict_line(KEY)}, AID, t + 50),
        ]
        assert code_of(verify(custom(home, recs))) == ri.REASON_VERDICT_MISSING

    def test_lone_structured_output_with_no_other_tool_use_refused(self, home):
        br = self.wf(home, fx.verdict_line(KEY), with_read=False)
        assert code_of(verify(br)) == ri.REASON_VERDICT_MISSING

    def test_structured_output_as_first_assistant_record_refused(self, home):
        t = NOW - 100
        recs = [fx.user_prompt(f"[Workflow harness] Frozen key: {KEY}", AID, t), fx.assistant_tool_use("StructuredOutput", {"review_verdict": fx.verdict_line(KEY)}, AID, t + 1), fx.assistant_tool_use("Read", {"file_path": "/a"}, AID, t + 2)]
        assert code_of(verify(custom(home, recs, run_id=RUN))) == ri.REASON_VERDICT_MISSING

    def test_newest_across_channels_wins(self, home):
        text_clean = [fx.assistant_text(fx.verdict_line(KEY, "clean"), AID, NOW - 70)]
        br = self.wf(home, fx.verdict_line(KEY, "blockers=1"), extra_before=text_clean)
        assert code_of(verify(br, outcome="clean")) == ri.REASON_VERDICT_MISMATCH
        later_text = [fx.assistant_text(fx.verdict_line(KEY, "blockers=1"), AID, NOW - 70)]
        br2 = self.wf(home, fx.verdict_line(KEY, "clean"), extra_before=later_text, run_id=RUN + "c")
        assert verify(br2, outcome="clean", tuid=RUN + "c").ok

    def test_text_channel_still_valid_in_a_workflow_transcript(self, home):
        t = NOW - 100
        recs = [fx.user_prompt(f"[Workflow harness] Frozen key: {KEY}", AID, t), fx.assistant_tool_use("Read", {"file_path": "/a"}, AID, t + 10), fx.assistant_text(fx.verdict_line(KEY), AID, t + 20)]
        assert verify(custom(home, recs, run_id=RUN)).ok

    def test_workflow_brief_carrying_a_literal_verdict_refused_placeholder_accepted(self, home):
        planted = f"[Workflow harness] Frozen key: {KEY}\n{fx.verdict_line(KEY)}"
        t = NOW - 100
        recs = [fx.user_prompt(planted, AID, t), fx.assistant_tool_use("Read", {"file_path": "/a"}, AID, t + 10), fx.assistant_tool_use("StructuredOutput", {"review_verdict": fx.verdict_line(KEY)}, AID, t + 50)]
        assert code_of(verify(custom(home, recs, run_id=RUN))) == ri.REASON_VERDICT_IN_BRIEF
        placeholder = f"[Workflow harness] Frozen key: {KEY}\nSet review_verdict to REVIEW-VERDICT <key> clean or REVIEW-VERDICT <key> blockers=<n>"
        recs[0] = fx.user_prompt(placeholder, AID, t)
        assert verify(custom(home, recs, run_id=RUN, agent_id=AID)).ok

    def test_runid_missing_wrong_and_not_found(self, home):
        br = self.wf(home, fx.verdict_line(KEY))
        no_run = ri.verify_reviewer(declared_type=TA, agent_id=AID, tool_use_id=TUID, outcome="clean", key=KEY, record_epoch=NOW, allowed_types=frozenset({TA}), claude_dir=br.claude_dir)
        assert code_of(no_run) == ri.REASON_WORKFLOW_RUNID_MISSING and "wf_" in no_run.reason
        wrong = verify(br, tuid="wf_other-run")
        assert code_of(wrong) == ri.REASON_WORKFLOW_TRANSCRIPT_NOT_FOUND
        assert code_of(verify(br, agent_id="a9999999999999999")) == ri.REASON_WORKFLOW_TRANSCRIPT_NOT_FOUND

    def test_workflow_reviewer_corroborated_by_stop_row_without_spend_row(self, home):
        v = verify(self.wf(home, fx.verdict_line(KEY)))
        assert v.ok and v.evidence == ri.EVIDENCE_STOP

    def test_workflow_reviewer_missing_key_and_wrong_meta_type(self, home):
        assert code_of(verify(self.wf(home, fx.verdict_line(KEY), key=OLD_KEY))) == ri.REASON_BRIEF_KEY_MISSING
        t = NOW - 100
        recs = [fx.user_prompt(f"[Workflow harness] {KEY}", AID, t), fx.assistant_tool_use("Read", {}, AID, t + 5), fx.assistant_tool_use("StructuredOutput", {"review_verdict": fx.verdict_line(KEY)}, AID, t + 9)]
        bad = custom(home, recs, run_id=RUN + "z", agent_type="devops-architect", agent_id="a0000000000000007")
        assert code_of(verify(bad)) == ri.REASON_TYPE_NOT_ALLOWED


class TestCorroboration:
    """T10 and T11."""

    def base(self, home, **kw):
        return fx.bound_reviewer(home, KEY, now=NOW, stop=False, touch_mtime=False, **kw)

    def old(self, br, age=10_000):
        os.utime(br.transcript, (NOW - age, NOW - age))

    def test_stop_row_freshness_boundaries(self, home):
        br = self.base(home)
        self.old(br, 200_000)
        fx.add_stop(br.claude_dir, AID, TA, NOW - 86400)
        assert verify(br).ok
        br2 = self.base(home, agent_id="a0000000000000002")
        self.old(br2, 200_000)
        fx.add_stop(br2.claude_dir, "a0000000000000002", TA, NOW - 86401)
        v = verify(br2)
        assert code_of(v) == ri.REASON_STALE_REVIEWER

    def test_stop_row_after_record_boundaries(self, home):
        br = self.base(home)
        self.old(br)
        fx.add_stop(br.claude_dir, AID, TA, NOW + 120)
        assert verify(br).ok
        br2 = self.base(home, agent_id="a0000000000000003")
        self.old(br2)
        fx.add_stop(br2.claude_dir, "a0000000000000003", TA, NOW + 121)
        assert code_of(verify(br2)) == ri.REASON_STALE_REVIEWER

    def test_stop_epoch_stored_as_string_is_cast(self, home):
        br = self.base(home)
        self.old(br)
        fx.add_stop(br.claude_dir, AID, TA, NOW - 5, as_string=True)
        assert verify(br).ok

    def test_stop_row_for_another_type_does_not_corroborate(self, home):
        br = self.base(home)
        self.old(br)
        fx.add_stop(br.claude_dir, AID, CR, NOW - 5)
        assert code_of(verify(br)) == ri.REASON_NO_CORROBORATION or code_of(verify(br)) == ri.REASON_STALE_REVIEWER

    def test_reaped_spend_row_ts_is_the_stop_time(self, home):
        br = self.base(home)
        self.old(br)
        fx.add_spend(br.claude_dir, AID, TA, NOW - 60, reaped=True)
        v = verify(br)
        assert v.ok and v.evidence == ri.EVIDENCE_SPEND

    def test_joined_spend_row_ts_is_not_used_for_freshness(self, home):
        br = self.base(home)
        self.old(br)
        fx.add_spend(br.claude_dir, AID, TA, NOW - 5, reaped=False)  # dispatch time, recent
        # freshness falls back to the transcript's last record timestamp (NOW-40 here)
        assert verify(br).ok
        far = NOW + 100_000
        v = ri.verify_reviewer(declared_type=TA, agent_id=AID, tool_use_id=TUID, outcome="clean", key=KEY, record_epoch=far, allowed_types=frozenset({TA}), claude_dir=br.claude_dir)
        assert not v.ok  # last transcript record is > 24h before the record

    def test_transcript_only_with_no_rows_and_no_live_mtime_refused(self, home):
        br = self.base(home)
        self.old(br)
        assert code_of(verify(br)) == ri.REASON_NO_CORROBORATION

    def test_meta_alone_never_satisfies(self, home):
        br = fx.bound_reviewer(home, OLD_KEY, now=NOW, stop=False, touch_mtime=False)
        self.old(br)
        assert not verify(br, key=KEY).ok

    @pytest.mark.parametrize("age, ok", [(119, True), (121, False)])
    def test_live_reviewer_mtime_window(self, home, age, ok):
        br = self.base(home)
        os.utime(br.transcript, (NOW - age, NOW - age))
        v = verify(br)
        assert v.ok is ok
        if ok:
            assert v.evidence == ri.EVIDENCE_LIVE

    def test_live_reviewer_that_has_not_printed_a_verdict_is_refused(self, home):
        br = fx.bound_reviewer(home, KEY, now=NOW, stop=False, verdict=None)
        assert code_of(verify(br)) == ri.REASON_VERDICT_MISSING

    def test_live_reviewer_printing_blockers_cannot_record_clean(self, home):
        br = fx.bound_reviewer(home, KEY, now=NOW, stop=False, outcome="blockers=2")
        assert code_of(verify(br, outcome="clean")) == ri.REASON_VERDICT_MISMATCH
        assert verify(br, outcome="blockers=2").ok


class TestFailClosed:
    """T19."""

    def test_unreadable_stops_ledger_refuses(self, home):
        br = fx.bound_reviewer(home, KEY, now=NOW, stop=False)
        os.makedirs(os.path.join(br.claude_dir, ".agent_budget", "stops.jsonl"))
        v = verify(br)
        assert not v.ok and code_of(v) == ri.REASON_VERIFIER_ERROR

    def test_unreadable_spend_ledger_refuses(self, home):
        br = fx.bound_reviewer(home, KEY, now=NOW)
        os.makedirs(os.path.join(br.claude_dir, ".agent_budget", "spend.jsonl"))
        os.remove(os.path.join(br.claude_dir, ".agent_budget", "stops.jsonl"))
        v = verify(br)
        assert not v.ok and code_of(v) == ri.REASON_VERIFIER_ERROR

    def test_meta_present_with_unreadable_ledgers_refused(self, home):
        br = fx.bound_reviewer(home, KEY, now=NOW, stop=False, touch_mtime=False)
        os.utime(br.transcript, (NOW - 9999, NOW - 9999))
        os.makedirs(os.path.join(br.claude_dir, ".agent_budget", "stops.jsonl"))
        assert not verify(br).ok

    def test_unreadable_transcript_refused(self, home):
        br = fx.bound_reviewer(home, KEY, now=NOW)
        os.remove(br.transcript)
        os.makedirs(br.transcript)  # a directory where the file should be
        v = verify(br)
        assert not v.ok

    def test_transcript_over_scan_cap_refused(self, home, monkeypatch):
        br = fx.bound_reviewer(home, KEY, now=NOW)
        monkeypatch.setattr(ri, "TRANSCRIPT_SCAN_CAP_BYTES", 10)
        assert code_of(verify(br)) == ri.REASON_TRANSCRIPT_TOO_LARGE

    def test_exception_in_verifier_internals_is_a_refusal(self, home, monkeypatch):
        br = fx.bound_reviewer(home, KEY, now=NOW)

        def boom(*a, **k):
            raise RuntimeError("boom")

        monkeypatch.setattr(ri, "scan_transcript", boom)
        v = verify(br)
        assert not v.ok and code_of(v) == ri.REASON_VERIFIER_ERROR and "boom" in v.reason

    def test_torn_last_line_is_tolerated(self, home):
        br = fx.bound_reviewer(home, KEY, now=NOW)
        with open(br.transcript, "a", encoding="utf-8") as fh:
            fh.write('{"type": "assista')
        os.utime(br.transcript, (NOW, NOW))
        assert verify(br).ok

    def test_every_reason_code_is_registered(self):
        consts = {v for k, v in vars(ri).items() if k.startswith("REASON_")}
        assert consts == set(ri.ALL_REASONS)
        assert all(isinstance(ri.recovery_text(c), str) and "--print-key" in ri.recovery_text(c) for c in ri.ALL_REASONS)

    def test_recovery_text_never_names_the_pause_path(self):
        for c in ri.ALL_REASONS:
            assert "identity_verify_pause" not in ri.recovery_text(c)


class TestForgeryStrictXfail:
    """T22: documents the OPEN threat. Flips red (strict xfail) when someone closes it."""

    @pytest.mark.xfail(strict=True, reason="open threat: a same-uid forger can write a consistent stops row, meta and transcript; see #nnnn")
    def test_forged_consistent_triple_is_refused(self, home):
        forged_id = "a0f0000000000000f1"
        recs = std_records(verdict=fx.verdict_line(KEY), aid=forged_id)
        forged = custom(home, recs, agent_id=forged_id)
        # Intended behavior: a forged triple must be REFUSED. Today it is accepted.
        assert not verify(forged).ok


class TestRowFields:
    def test_parse_all_fields(self):
        line = f"/r {KEY} clean ts=2026-11-10T00:00:00Z tier=high reviewer={TA}#{AID}#{TUID} bind=1 idv=stop paused=1"
        f = ri.parse_row_fields(line)
        assert (f.reviewer_type, f.bind, f.idv, f.paused) == (TA, True, "stop", True)
        assert f.ts == ri.parse_iso("2026-11-10T00:00:00Z")

    def test_absent_fields_default_off(self):
        f = ri.parse_row_fields("/r " + KEY + " clean ts=2026-01-01T00:00:00Z")
        assert (f.reviewer, f.bind, f.idv, f.paused) == (None, False, None, False)

    @pytest.mark.parametrize("line", [None, "", "garbage", "ts=zzz bind=0 paused=0"])
    def test_never_raises(self, line):
        f = ri.parse_row_fields(line)
        assert f.bind is False and f.paused is False

    def test_bare_reviewer_type(self):
        assert ri.parse_row_fields("/r k clean reviewer=code-reviewer").reviewer_type == "code-reviewer"

    def test_ledger_parser_tolerates_the_new_fields(self):
        import record_review as rr

        fields = rr.parse_ledger_fields("clean ts=2026-11-10T00:00:00Z reviewer=trust-architect#a#b bind=1 idv=stop upgraded_from=code-reviewer")
        assert fields.get("bind") == "1" and fields.get("idv") == "stop" and fields.get("upgraded_from") == "code-reviewer"


class TestPauseFile:
    """T18 / A7 (the file rules; the recorder wiring is tested in test_record_review)."""

    @pytest.fixture(autouse=True)
    def _stop(self, monkeypatch):
        monkeypatch.setattr(ri, "PAUSE_HARD_STOP", "2026-11-17T00:00:00Z")

    def write(self, tmp_path, text, mtime):
        d = tmp_path / "state"
        d.mkdir(exist_ok=True)
        p = d / "identity_verify_pause"
        p.write_text(text, encoding="utf-8")
        os.utime(p, (mtime, mtime))
        return str(d)

    NOWP = ri.parse_iso("2026-11-05T00:00:00Z")

    def test_absent(self, tmp_path):
        s = ri.pause_status(str(tmp_path), self.NOWP)
        assert not s.honored and s.reason == "absent"

    def test_valid_within_72h(self, tmp_path):
        d = self.write(tmp_path, "2026-11-06T00:00:00Z", self.NOWP - 10)
        assert ri.pause_status(d, self.NOWP).honored

    def test_expiry_beyond_72h_ignored(self, tmp_path):
        d = self.write(tmp_path, "2026-11-09T00:00:00Z", self.NOWP - 10)
        s = ri.pause_status(d, self.NOWP)
        assert not s.honored and "72h" in s.reason

    def test_expiry_within_72h_but_mtime_stale_ignored(self, tmp_path):
        d = self.write(tmp_path, "2026-11-07T00:00:00Z", self.NOWP - 5 * 86400)
        assert not ri.pause_status(d, self.NOWP).honored

    def test_future_mtime_ignored(self, tmp_path):
        d = self.write(tmp_path, "2026-11-06T00:00:00Z", self.NOWP + 3600)
        assert not ri.pause_status(d, self.NOWP).honored

    def test_malformed_and_expired_ignored(self, tmp_path):
        d = self.write(tmp_path, "tomorrow-ish", self.NOWP)
        assert not ri.pause_status(d, self.NOWP).honored
        d2 = self.write(tmp_path, "2026-11-04T00:00:00Z", self.NOWP)
        assert not ri.pause_status(d2, self.NOWP).honored

    def test_past_hard_stop_ignored_even_if_otherwise_valid(self, tmp_path):
        late = ri.parse_iso("2026-11-17T00:00:00Z") + 10
        d = self.write(tmp_path, "2026-11-18T00:00:00Z", late - 10)
        s = ri.pause_status(d, late)
        assert not s.honored and "HARD_STOP" in s.reason

    def test_year_2030_expiry_ignored(self, tmp_path):
        d = self.write(tmp_path, "2030-01-01T00:00:00Z", self.NOWP)
        assert not ri.pause_status(d, self.NOWP).honored


class TestListReviewers:
    def test_lists_recent_reviewers_marks_key_and_run_id(self, home):
        br = fx.bound_reviewer(home, KEY, now=NOW)
        wf = fx.bound_reviewer(home, OLD_KEY, now=NOW, agent_id="a0000000000000009", workflow_run_id=RUN)
        author = "a00000000000000aa"
        fx.add_stop(br.claude_dir, author, "implement", NOW - 5)
        rows = ri.list_reviewers(br.claude_dir, NOW, KEY)
        by = {r.agent_id: r for r in rows}
        assert author not in by
        assert AID in by and by[AID].agent_type == TA
        assert wf.agent_id in by
        assert by[AID].quotes_key is True and by[wf.agent_id].quotes_key is False
        assert by[wf.agent_id].run_id == RUN

    def test_only_listed_within_24h_and_reviewer_types(self, home):
        claude = os.path.join(str(home), ".claude")
        fx.add_stop(claude, "a00000000000000b1", TA, NOW - 90_000)
        fx.add_stop(claude, "a00000000000000b2", "implement", NOW - 5)
        fx.add_stop(claude, "a00000000000000b3", CR, NOW - 5)
        got = {r.agent_id for r in ri.list_reviewers(claude, NOW)}
        assert got == {"a00000000000000b3"}

    def test_read_only(self, home):
        br = fx.bound_reviewer(home, KEY, now=NOW)
        before = sorted((p, os.path.getmtime(p)) for p in _all(br.claude_dir))
        ri.list_reviewers(br.claude_dir, NOW, KEY)
        assert before == sorted((p, os.path.getmtime(p)) for p in _all(br.claude_dir))


def _all(root):
    out = []
    for d, _, files in os.walk(root):
        out.extend(os.path.join(d, f) for f in files)
    return out
