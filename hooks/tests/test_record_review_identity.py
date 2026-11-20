"""Reviewer-identity binding in hooks/record_review.py (OtherApp #nnnn + #nnnn).

Spec (PLAN.md sections 2.1-2.12): a clean row is recorded only when the cited
reviewer is real, of an accepted type, was dispatched with the FROZEN key in its
brief text, and printed `REVIEW-VERDICT <key> <outcome>` after doing tool work.
`--print-key` freezes the key; `--list-reviewers` is read-only recovery help.
Mode is `off|warn|enforce` and is passed to `main(..., now=, identity_mode=)`;
never an environment variable. Every refusal test is paired with the recovery
call that records.
"""

from __future__ import annotations

import io
import json
import os
import re
import subprocess
import time

import pytest

import _identity_fixtures as fx
import precommit_review_gate as prg
import record_review as rr
import reviewer_identity as ri

pytestmark = pytest.mark.identity_enforced

NOW = time.time()
HEX16 = re.compile(r"^precommit:[0-9a-f]{16}$")


def _git(repo, *args):
    env = dict(os.environ, GIT_CONFIG_NOSYSTEM="1", GIT_TERMINAL_PROMPT="0")
    return subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, timeout=30, env=env, check=True
    ).stdout.strip()


@pytest.fixture
def repo(tmp_path):
    """A real repo: a.py, b.py, c.py committed, then each edited (disjoint pathspecs)."""
    r = tmp_path / "r"
    r.mkdir()
    _git(r, "init", "-q", "-b", "main")
    _git(r, "config", "user.email", "t@example.com")
    _git(r, "config", "user.name", "t")
    for name in ("a.py", "b.py", "c.py"):
        (r / name).write_text("value = 1\n")
    _git(r, "add", "a.py", "b.py", "c.py")
    _git(r, "commit", "-q", "-m", "base", "--", "a.py", "b.py", "c.py")
    for name in ("a.py", "b.py", "c.py"):
        (r / name).write_text("value = 2\n")
    return r


@pytest.fixture(autouse=True)
def _env(sandbox, monkeypatch):
    monkeypatch.setenv("CSA_ENFORCE", "1")
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    return sandbox


def _rec(repo, *extra, mode="enforce", now=NOW):
    return rr.main([str(rr.__file__), str(repo), *extra], now=now, identity_mode=mode)


def _key(repo, *paths):
    k = prg.pending_key(str(repo), str(repo), list(paths))
    assert k and k != prg.UNRESOLVABLE
    return k


def _bind(sandbox, repo, paths=("a.py",), **kw):
    kw.setdefault("now", NOW)
    return fx.bound_reviewer(sandbox.home, _key(repo, *paths), **kw)


def _clean(repo, br, *paths, mode="enforce", extra=()):
    return _rec(repo, "--pre-commit", "--clean", "--paths", *(paths or ("a.py",)), *br.argv, *extra, mode=mode)


def _lines(sandbox):
    if not sandbox.last_reviewed.exists():
        return []
    return [ln for ln in sandbox.last_reviewed.read_text().splitlines() if ln.strip()]


def _decisions(sandbox):
    if not os.path.exists(sandbox.log_file):
        return []
    rows = []
    for ln in open(sandbox.log_file, encoding="utf-8"):
        try:
            rows.append(json.loads(ln))
        except ValueError:
            continue
    return rows


def _logged(sandbox, decision):
    return [r for r in _decisions(sandbox) if r.get("decision") == decision]


def _tokens(line):
    return line.split()


# ---------------------------------------------------------------------------
# --print-key
# ---------------------------------------------------------------------------


class TestPrintKey:
    def test_prints_the_digest_the_recorder_writes(self, repo, sandbox, capsys):
        assert _rec(repo, "--print-key", "--paths", "a.py") == 0
        out = capsys.readouterr().out.strip()
        first = out.split()[0]
        assert HEX16.match(first)
        assert first == _key(repo, "a.py")
        assert "paths=a.py" in out
        assert "head=" + _git(repo, "rev-parse", "HEAD") in out

    def test_the_printed_key_is_the_key_of_the_recorded_row(self, repo, sandbox, capsys):
        _rec(repo, "--print-key", "--paths", "a.py")
        printed = capsys.readouterr().out.split()[0]
        br = fx.bound_reviewer(sandbox.home, printed, now=NOW)
        assert _clean(repo, br) == 0
        assert _lines(sandbox)[0].split()[1] == printed

    def test_without_paths_prints_the_bare_head_sha(self, repo, sandbox, capsys):
        assert _rec(repo, "--print-key") == 0
        assert capsys.readouterr().out.split()[0] == _git(repo, "rev-parse", "HEAD")

    def test_no_pending_change_is_non_zero_and_names_why(self, repo, sandbox, capsys):
        (repo / "a.py").write_text("value = 1\n")  # back to the committed bytes
        assert _rec(repo, "--print-key", "--paths", "a.py") != 0
        assert "no pending change" in capsys.readouterr().err

    def test_is_read_only(self, repo, sandbox):
        before = _git(repo, "status", "--porcelain")
        assert _rec(repo, "--print-key", "--paths", "a.py") == 0
        assert _git(repo, "status", "--porcelain") == before
        assert _lines(sandbox) == []

    @pytest.mark.parametrize("flag", [["--clean"], ["--pre-commit"], ["--blockers", "1"], ["--battery"], ["--list-reviewers"]])
    def test_exclusive_with_recording_flags(self, repo, sandbox, flag):
        assert _rec(repo, "--print-key", "--paths", "a.py", *flag) == 2
        assert _lines(sandbox) == []


# ---------------------------------------------------------------------------
# --list-reviewers
# ---------------------------------------------------------------------------


class TestListReviewers:
    def test_lists_a_reviewer_and_marks_the_key_it_quoted(self, repo, sandbox, capsys):
        key = _key(repo, "a.py")
        br = fx.bound_reviewer(sandbox.home, key, now=NOW)
        other = _key(repo, "b.py")
        assert _rec(repo, "--list-reviewers", "--key", key) == 0
        out = capsys.readouterr().out
        assert br.agent_id in out and "trust-architect" in out and "quotes_key=yes" in out
        assert _rec(repo, "--list-reviewers", "--key", other) == 0
        assert "quotes_key=no" in capsys.readouterr().out

    def test_prints_the_workflow_run_id(self, repo, sandbox, capsys):
        fx.bound_reviewer(sandbox.home, _key(repo, "a.py"), workflow_run_id="wf_run1234", now=NOW)
        assert _rec(repo, "--list-reviewers") == 0
        assert "wf_run1234" in capsys.readouterr().out

    def test_is_read_only_and_exclusive(self, repo, sandbox):
        fx.bound_reviewer(sandbox.home, _key(repo, "a.py"), now=NOW)
        assert _rec(repo, "--list-reviewers") == 0
        assert _lines(sandbox) == []
        assert _rec(repo, "--list-reviewers", "--clean") == 2


# ---------------------------------------------------------------------------
# Modes (off / warn / enforce)
# ---------------------------------------------------------------------------


class TestModes:
    def test_off_records_without_ids_and_without_stamps(self, repo, sandbox):
        assert _rec(repo, "--pre-commit", "--clean", "--paths", "a.py", mode="off") == 0
        (line,) = _lines(sandbox)
        assert " clean " in line and "bind=" not in line and "paused=" not in line

    def test_warn_records_warns_and_logs_the_reason(self, repo, sandbox, capsys):
        assert _rec(repo, "--pre-commit", "--clean", "--paths", "a.py", mode="warn") == 0
        (line,) = _lines(sandbox)
        assert "bind=" not in line
        assert "WARNING" in capsys.readouterr().err
        (row,) = _logged(sandbox, "identity-verify-would-refuse")
        assert row.get("reason_code") == ri.REASON_IDENTITY_MISSING

    def test_enforce_refuses_writes_nothing_and_prints_recovery(self, repo, sandbox, capsys):
        assert _rec(repo, "--pre-commit", "--clean", "--paths", "a.py") == 1
        err = capsys.readouterr().err
        assert "--print-key" in err and "REVIEW-VERDICT" in err
        assert "identity_verify_pause" not in err and "pause" not in err.lower()
        assert _lines(sandbox) == []
        assert _logged(sandbox, "identity-verify-refused")

    def test_ts_follows_the_injected_clock(self, repo, sandbox):
        t = 1_800_000_000.0
        assert _rec(repo, "--pre-commit", "--clean", "--paths", "a.py", mode="off", now=t) == 0
        assert f"ts={fx.iso(t)}" in _lines(sandbox)[0]

    @pytest.mark.parametrize("code", ri.ALL_REASONS)
    def test_every_reason_code_is_logged_in_warn_and_printed_in_enforce(self, repo, sandbox, monkeypatch, capsys, code):
        monkeypatch.setattr(ri, "verify_reviewer", lambda **kw: ri._refuse(code, "synthetic " + code))
        ids = ["--reviewer", "trust-architect", "--reviewer-agent-id", "a1b2c3d4e5f600001", "--reviewer-tool-use-id", "toolu_x"]
        assert _rec(repo, "--pre-commit", "--clean", "--paths", "a.py", *ids, mode="enforce") == 1
        assert code in capsys.readouterr().err
        assert _lines(sandbox) == []
        assert _rec(repo, "--pre-commit", "--clean", "--paths", "a.py", *ids, mode="warn") == 0
        assert len(_lines(sandbox)) == 1
        assert any(r.get("reason_code") == code for r in _logged(sandbox, "identity-verify-would-refuse"))


# ---------------------------------------------------------------------------
# Accept / refuse
# ---------------------------------------------------------------------------


class TestBinding:
    def test_bound_reviewer_is_accepted_and_stamped(self, repo, sandbox):
        br = _bind(sandbox, repo)
        assert _clean(repo, br) == 0
        toks = _tokens(_lines(sandbox)[0])
        assert "bind=1" in toks and "idv=stop" in toks
        assert f"reviewer=trust-architect#{br.agent_id}#{br.tool_use_id}" in toks

    def test_a_type_outside_the_required_set_is_refused(self, repo, sandbox, capsys):
        br = _bind(sandbox, repo, agent_type="devops-architect")
        assert _clean(repo, br) == 1
        assert ri.REASON_TYPE_NOT_ALLOWED in capsys.readouterr().err
        assert _lines(sandbox) == []

    def test_a_key_absent_from_the_brief_is_refused(self, repo, sandbox, capsys):
        br = fx.bound_reviewer(sandbox.home, _key(repo, "a.py"), brief_text="Review the change. No key here.", now=NOW)
        assert _clean(repo, br) == 1
        assert ri.REASON_BRIEF_KEY_MISSING in capsys.readouterr().err

    def test_a_reviewer_with_no_verdict_line_is_refused(self, repo, sandbox, capsys):
        br = _bind(sandbox, repo, verdict=None)
        assert _clean(repo, br) == 1
        assert ri.REASON_VERDICT_MISSING in capsys.readouterr().err

    def test_a_blockers_verdict_cannot_record_clean(self, repo, sandbox, capsys):
        br = _bind(sandbox, repo, outcome="blockers=2")
        assert _clean(repo, br) == 1
        assert ri.REASON_VERDICT_MISMATCH in capsys.readouterr().err
        assert _lines(sandbox) == []

    def test_edit_after_the_freeze_is_refused_then_a_fresh_freeze_records(self, repo, sandbox, capsys):
        br = _bind(sandbox, repo)
        (repo / "a.py").write_text("value = 3\n")
        assert _clean(repo, br) == 1
        assert ri.REASON_BRIEF_KEY_MISSING in capsys.readouterr().err
        assert _lines(sandbox) == []
        br2 = _bind(sandbox, repo, agent_id="b1b2c3d4e5f600002")
        assert _clean(repo, br2) == 0

    def test_an_edit_that_is_reverted_still_matches(self, repo, sandbox):
        br = _bind(sandbox, repo)
        (repo / "a.py").write_text("value = 3\n")
        (repo / "a.py").write_text("value = 2\n")
        assert _clean(repo, br) == 0

    def test_a_copied_agent_id_does_not_clear_another_digest(self, repo, sandbox, capsys):
        br = _bind(sandbox, repo, paths=("a.py",))
        assert _clean(repo, br, "b.py") == 1
        assert ri.REASON_BRIEF_KEY_MISSING in capsys.readouterr().err
        assert _lines(sandbox) == []

    def test_warn_mode_records_a_failing_binding_unstamped(self, repo, sandbox, capsys):
        br = _bind(sandbox, repo, verdict=None)
        assert _clean(repo, br, mode="warn") == 0
        assert "bind=" not in _lines(sandbox)[0]
        assert ri.REASON_VERDICT_MISSING in capsys.readouterr().err

    def test_plain_clean_uses_the_bare_head_sha_as_the_key(self, repo, sandbox, capsys):
        head = _git(repo, "rev-parse", "HEAD")
        assert _rec(repo, "--clean") == 1  # no ids
        assert _lines(sandbox) == []
        br = fx.bound_reviewer(sandbox.home, head, now=NOW)
        assert _rec(repo, "--clean", *br.argv) == 0
        assert "bind=1" in _lines(sandbox)[0]


class TestBlockersRecords:
    def test_blockers_with_ids_is_verified_for_the_verdict(self, repo, sandbox, capsys):
        br = _bind(sandbox, repo, outcome="blockers=2")
        assert _rec(repo, "--pre-commit", "--blockers", "2", "--paths", "a.py", *br.argv) == 0
        toks = _tokens(_lines(sandbox)[0])
        assert "blockers:2" in toks and "bind=1" in toks

    def test_blockers_with_a_mismatching_verdict_is_recorded_unstamped_not_refused(self, repo, sandbox, capsys):
        # #nnnn r2 B1: a blockers record is never refused on identity grounds.
        br = _bind(sandbox, repo)  # verdict says clean
        assert _rec(repo, "--pre-commit", "--blockers", "2", "--paths", "a.py", *br.argv) == 0
        line = _lines(sandbox)[0]
        assert "blockers:2" in _tokens(line) and "bind=" not in line
        assert ri.REASON_VERDICT_MISMATCH in capsys.readouterr().err
        assert _logged(sandbox, "identity-verify-would-refuse")
        assert not _logged(sandbox, "identity-verify-refused")

    @pytest.mark.parametrize("fault", ["mismatch", "verdict_missing", "wrong_type"])
    def test_an_unverified_blockers_record_overwrites_a_bound_clean_and_the_gate_denies(
        self, repo, sandbox, capsys, monkeypatch, fault
    ):
        # The B1 hole: a bound clean exists for the key, then a second reviewer's
        # `--blockers 2` with ids fails verification. It must NOT be refused (the clean
        # would survive and gate 3b would allow the commit): the row ends as blockers.
        monkeypatch.setattr(ri, "WARN_FROM", fx.iso(NOW - 20 * 86400))
        monkeypatch.setattr(ri, "ENFORCE_FROM", fx.iso(NOW - 10 * 86400))
        monkeypatch.setattr(ri, "PAUSE_HARD_STOP", fx.iso(NOW + 30 * 86400))
        monkeypatch.setattr(ri, "LEGACY_ROWS_UNTIL", fx.iso(NOW + 30 * 86400))
        first = _bind(sandbox, repo)
        assert _clean(repo, first) == 0
        assert "bind=1" in _lines(sandbox)[-1]
        assert prg.decide(str(repo), str(repo), ["a.py"], now=NOW)[:2] == (False, "")
        agent2 = "b1b2c3d4e5f600002"
        if fault == "mismatch":
            second = _bind(sandbox, repo, agent_id=agent2)  # verdict says clean
        elif fault == "verdict_missing":
            second = _bind(sandbox, repo, agent_id=agent2, verdict=None)
        else:
            second = _bind(sandbox, repo, agent_id=agent2, outcome="blockers=2", agent_type="devops-architect")
        capsys.readouterr()
        assert _rec(repo, "--pre-commit", "--blockers", "2", "--paths", "a.py", *second.argv) == 0
        err = capsys.readouterr().err
        assert "recorded WITHOUT the bind stamp" in err
        last = _lines(sandbox)[-1]
        assert "blockers:2" in _tokens(last) and "clean" not in _tokens(last) and "bind=" not in last
        assert _logged(sandbox, "identity-verify-would-refuse")
        assert prg.decide(str(repo), str(repo), ["a.py"], now=NOW)[:2] == (True, prg.REASON_BLOCKERS)

    def test_blockers_without_ids_records_unverified_even_in_enforce(self, repo, sandbox):
        assert _rec(repo, "--pre-commit", "--blockers", "1", "--paths", "a.py") == 0
        line = _lines(sandbox)[0]
        assert "blockers:1" in line and "bind=" not in line


class TestWorkflowReviewer:
    def test_a_structured_output_verdict_with_the_run_id_is_accepted(self, repo, sandbox):
        br = _bind(sandbox, repo, workflow_run_id="wf_run1234")
        assert br.argv[-1] == "wf_run1234"
        assert _clean(repo, br) == 0
        assert f"reviewer=trust-architect#{br.agent_id}#wf_run1234" in _tokens(_lines(sandbox)[0])

    def test_a_missing_run_id_is_refused_with_its_own_reason(self, repo, sandbox, capsys):
        br = _bind(sandbox, repo, workflow_run_id="wf_run1234")
        argv = br.argv[:-1] + ["toolu_notarun"]
        assert _rec(repo, "--pre-commit", "--clean", "--paths", "a.py", *argv) == 1
        assert ri.REASON_WORKFLOW_RUNID_MISSING in capsys.readouterr().err

    def test_a_wrong_run_id_is_refused(self, repo, sandbox, capsys):
        br = _bind(sandbox, repo, workflow_run_id="wf_run1234")
        argv = br.argv[:-1] + ["wf_other999"]
        assert _rec(repo, "--pre-commit", "--clean", "--paths", "a.py", *argv) == 1
        assert ri.REASON_WORKFLOW_TRANSCRIPT_NOT_FOUND in capsys.readouterr().err


class TestPause:
    @pytest.fixture(autouse=True)
    def _hard_stop_ahead(self, monkeypatch):
        # Hermetic against the activation commit: a pause is honored only before
        # PAUSE_HARD_STOP, so pin it ahead of NOW whatever the shipped constant is.
        monkeypatch.setattr(ri, "PAUSE_HARD_STOP", fx.iso(NOW + 30 * 86400))

    def _pause(self, sandbox, hours, mtime=None):
        sandbox.review_state_dir.mkdir(parents=True, exist_ok=True)
        p = sandbox.review_state_dir / "identity_verify_pause"
        p.write_text(fx.iso(NOW + hours * 3600) + "\n")
        t = NOW if mtime is None else mtime
        os.utime(p, (t, t))

    def test_a_valid_pause_records_paused_and_logs_it(self, repo, sandbox):
        self._pause(sandbox, 24)
        assert _rec(repo, "--pre-commit", "--clean", "--paths", "a.py") == 0
        toks = _tokens(_lines(sandbox)[0])
        assert "paused=1" in toks and "bind=1" not in toks
        assert _logged(sandbox, "identity-verify-paused")

    def test_an_expiry_beyond_72h_is_ignored_and_logged(self, repo, sandbox):
        self._pause(sandbox, 24 * 30)
        assert _rec(repo, "--pre-commit", "--clean", "--paths", "a.py") == 1
        assert _lines(sandbox) == []
        assert _logged(sandbox, "identity-verify-pause-ignored")

    def test_valid_ids_under_a_pause_stay_bound_not_paused(self, repo, sandbox):
        self._pause(sandbox, 24)
        br = _bind(sandbox, repo)
        assert _clean(repo, br) == 0
        toks = _tokens(_lines(sandbox)[0])
        assert "bind=1" in toks and "paused=1" not in toks


class TestUpgrade:
    def test_a_legacy_non_ror_row_is_upgraded_in_place_by_a_bound_ror(self, repo, sandbox):
        assert _rec(repo, "--pre-commit", "--clean", "--paths", "a.py", "--reviewer", "devops-architect", mode="off") == 0
        assert "reviewer=devops-architect" in _lines(sandbox)[0]
        br = _bind(sandbox, repo)
        assert _clean(repo, br) == 0
        (line,) = _lines(sandbox)
        toks = _tokens(line)
        assert "bind=1" in toks and "upgraded_from=devops-architect" in toks
        assert f"reviewer=trust-architect#{br.agent_id}#{br.tool_use_id}" in toks
        assert _logged(sandbox, "ror-upgrade")

    def test_a_bound_ror_row_is_never_overwritten(self, repo, sandbox, capsys):
        br = _bind(sandbox, repo)
        assert _clean(repo, br) == 0
        before = _lines(sandbox)
        br2 = _bind(sandbox, repo, agent_type="code-reviewer", agent_id="c1b2c3d4e5f600003")
        assert _clean(repo, br2) == 0
        assert _lines(sandbox) == before
        assert "reviewer of record" in capsys.readouterr().out

    def test_trust_surface_paths_accept_only_trust_architect(self, repo, sandbox, capsys):
        oversight = repo / ".claude" / "oversight"
        oversight.mkdir(parents=True)
        (oversight / "trust_surface.json").write_text(json.dumps({"trust_surface_globs": ["a.py"]}))
        cr = _bind(sandbox, repo, agent_type="code-reviewer")
        assert _clean(repo, cr) == 1
        assert ri.REASON_TYPE_NOT_ALLOWED in capsys.readouterr().err
        ta = _bind(sandbox, repo, agent_id="d1b2c3d4e5f600004")
        assert _clean(repo, ta) == 0


class TestRekey:
    @pytest.fixture
    def staged(self, tmp_path, sandbox):
        r = tmp_path / "rk"
        r.mkdir()
        _git(r, "init", "-q", "-b", "main")
        _git(r, "config", "user.email", "t@example.com")
        _git(r, "config", "user.name", "t")
        (r / "base.txt").write_text("base\n")
        _git(r, "add", "base.txt")
        _git(r, "commit", "-q", "-m", "base", "--", "base.txt")
        (r / "new_module.py").write_text("x = 1\n")
        old = _key(r, "new_module.py")
        br = fx.bound_reviewer(sandbox.home, old, now=NOW)
        assert _rec(r, "--pre-commit", "--clean", "--paths", "new_module.py", *br.argv) == 0
        _git(r, "add", "new_module.py")
        new = _key(r, "new_module.py")
        assert new != old
        return r, old, new

    def test_a_reviewer_that_only_saw_the_old_key_is_refused(self, staged, sandbox, capsys):
        r, old, new = staged
        stale = fx.bound_reviewer(sandbox.home, old, agent_id="e1b2c3d4e5f600005", now=NOW)
        assert _rec(r, "--rekey", old, "--paths", "new_module.py", *stale.argv) == 1
        assert ri.REASON_BRIEF_KEY_MISSING in capsys.readouterr().err
        assert len(_lines(sandbox)) == 1

    def test_a_reviewer_bound_to_the_new_key_is_accepted_with_a_fresh_stamp(self, staged, sandbox):
        r, old, new = staged
        fresh = fx.bound_reviewer(sandbox.home, new, agent_id="f1b2c3d4e5f600006", now=NOW)
        assert _rec(r, "--rekey", old, "--paths", "new_module.py", *fresh.argv) == 0
        toks = _tokens(_lines(sandbox)[-1])
        assert toks[1] == new and f"rekey={old}" in toks and "bind=1" in toks
        assert any(t.startswith("reviewer=trust-architect#f1b2c3d4e5f600006") for t in toks)
        assert toks.count("bind=1") == 1

    def test_without_ids_the_attestation_is_not_inherited(self, staged, sandbox):
        r, old, new = staged
        assert _rec(r, "--rekey", old, "--paths", "new_module.py") == 1
        assert len(_lines(sandbox)) == 1

    def test_mode_off_still_carries_the_reviewer_forward(self, staged, sandbox):
        r, old, new = staged
        assert _rec(r, "--rekey", old, "--paths", "new_module.py", mode="off") == 0
        toks = _tokens(_lines(sandbox)[-1])
        assert any(t.startswith("reviewer=trust-architect#") for t in toks)
        assert "bind=1" not in toks


class TestCorrectIdentity:
    def _legacy(self, repo, sandbox):
        assert _rec(repo, "--pre-commit", "--clean", "--paths", "a.py", "--reviewer", "devops-architect", mode="off") == 0
        return _key(repo, "a.py")

    def test_a_bound_pair_corrects_a_legacy_row(self, repo, sandbox):
        key = self._legacy(repo, sandbox)
        br = fx.bound_reviewer(sandbox.home, key, now=NOW)
        assert _rec(repo, "--correct-identity", key, *br.argv) == 0
        toks = _tokens(_lines(sandbox)[-1])
        assert "bind=1" in toks and "corrects_from=devops-architect" in toks
        assert any(t.startswith("reviewer=trust-architect#") for t in toks)

    def test_a_reviewer_that_never_saw_the_key_is_refused(self, repo, sandbox, capsys):
        key = self._legacy(repo, sandbox)
        other = fx.bound_reviewer(sandbox.home, _key(repo, "b.py"), now=NOW)
        assert _rec(repo, "--correct-identity", key, *other.argv) == 1
        assert ri.REASON_BRIEF_KEY_MISSING in capsys.readouterr().err
        assert len(_lines(sandbox)) == 1

    def test_a_failing_pair_on_a_blockers_row_is_recorded_unstamped_not_refused(self, repo, sandbox, capsys):
        # #nnnn r3: the blockers exemption holds for --correct-identity too. Under enforce a
        # failing new pair on a BLOCKERS row is never refused (the row only blocks); the
        # corrected line carries no bind= and the gate still denies on the blockers.
        assert _rec(repo, "--pre-commit", "--blockers", "2", "--paths", "a.py") == 0
        key = _key(repo, "a.py")
        bad = fx.bound_reviewer(sandbox.home, key, now=NOW)  # its verdict says clean, the row says blockers
        capsys.readouterr()
        assert _rec(repo, "--correct-identity", key, *bad.argv) == 0
        last = _lines(sandbox)[-1]
        assert "blockers:2" in _tokens(last) and "bind=" not in last
        assert "corrects_from=" in last
        assert _logged(sandbox, "identity-verify-would-refuse")
        assert not _logged(sandbox, "identity-verify-refused")
        assert prg.decide(str(repo), str(repo), ["a.py"], now=NOW)[:2] == (True, prg.REASON_BLOCKERS)

    def test_stale_bind_stamps_are_stripped_from_the_corrected_row(self, repo, sandbox):
        first = _bind(sandbox, repo)
        assert _clean(repo, first) == 0
        key = _key(repo, "a.py")
        second = fx.bound_reviewer(sandbox.home, key, agent_id="a9b2c3d4e5f600009", now=NOW)
        assert _rec(repo, "--correct-identity", key, *second.argv) == 0
        toks = _tokens(_lines(sandbox)[-1])
        assert sum(t.startswith("bind=") for t in toks) == 1
        assert sum(t.startswith("idv=") for t in toks) == 1
        assert sum(t.startswith("paused=") for t in toks) == 0


class TestIdempotentRepeat:
    def test_a_repeat_with_evidence_present_says_already_recorded(self, repo, sandbox, capsys):
        br = _bind(sandbox, repo)
        assert _clean(repo, br) == 0
        before = _lines(sandbox)
        capsys.readouterr()
        assert _clean(repo, br) == 0
        assert "already recorded" in capsys.readouterr().out
        assert _lines(sandbox) == before

    def test_a_repeat_with_ids_after_the_evidence_vanished_is_refused(self, repo, sandbox):
        br = _bind(sandbox, repo)
        assert _clean(repo, br) == 0
        os.remove(br.transcript)
        assert _clean(repo, br) == 1

    def test_a_repeat_without_ids_is_a_no_op_that_exits_zero(self, repo, sandbox, capsys):
        br = _bind(sandbox, repo)
        assert _clean(repo, br) == 0
        capsys.readouterr()
        assert _rec(repo, "--pre-commit", "--clean", "--paths", "a.py") == 0
        assert "already recorded" in capsys.readouterr().out
        assert len(_lines(sandbox)) == 1


class TestSeveralKeysOneDispatch:
    def test_one_reviewer_naming_two_frozen_keys_clears_both(self, repo, sandbox):
        k1, k2 = _key(repo, "a.py"), _key(repo, "b.py")
        br = fx.bound_reviewer(sandbox.home, [k1, k2], now=NOW)
        assert _clean(repo, br, "a.py") == 0
        assert _clean(repo, br, "b.py") == 0
        assert len(_lines(sandbox)) == 2

    def test_a_key_the_dispatch_never_named_is_refused(self, repo, sandbox, capsys):
        k1, k2 = _key(repo, "a.py"), _key(repo, "b.py")
        br = fx.bound_reviewer(sandbox.home, [k1, k2], now=NOW)
        assert _clean(repo, br, "c.py") == 1
        assert ri.REASON_BRIEF_KEY_MISSING in capsys.readouterr().err
