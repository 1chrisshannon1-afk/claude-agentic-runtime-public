"""Parity of the hook gates with the settings Bash ask rules they replace (#nnnn).

A settings ``permissions.ask`` Bash rule prompts even when every hook allows the call, and a
background subagent cannot answer a prompt, so it hangs. Before those rules can be removed the
hooks must give every one of them an equivalent outcome:

  * gate 1 / 1c rules: DENY in the main session and in a subagent (enforcing);
  * gate 7 rules: ASK in the main session, DENY with a reason naming the subagent in a subagent;
  * every state where the hooks would otherwise stay silent on one of those commands (gate 1
    log-only or escaped, a gate-chain fault, a gate-7 fault) still asks, or denies in a subagent;
  * the read-only carve-outs (``git stash list``) get neither, which is the hang's root cause.

Every row runs pretooluse_bash.main() in-process under the hermetic ``sandbox`` fixture.
"""

from __future__ import annotations

import io
import json
import sys

import pretooluse_bash as ptb
import pytest

ESCAPE_VAR = "CSA_ALLOW_" + "GIT_STATE_OPS"


def _decide(monkeypatch, command, *, subagent=False, env=None):
    """(decision, reason) main() prints for one Bash event; (None, '') when it prints nothing."""
    for k, v in (env or {}).items():
        monkeypatch.setenv(k, v)
    ev = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": ".", "session_id": "s"}
    if subagent:
        ev["agent_id"] = "a123"
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(ev)))
    buf = io.StringIO()
    monkeypatch.setattr("sys.stdout", buf)
    assert ptb.main() == 0
    out = buf.getvalue().strip()
    if not out:
        return None, ""
    hso = json.loads(out)["hookSpecificOutput"]
    return hso["permissionDecision"], hso.get("permissionDecisionReason", "")


@pytest.fixture
def enforcing(sandbox, monkeypatch):
    monkeypatch.setenv("CSA_ENFORCE", "1")
    return sandbox


# One row per settings Bash ask rule (user layer, non-rm): (rule, representative command, gate).
RULES = [
    ("Bash(git checkout:*)", "git checkout main", "deny"),
    ("Bash(git switch:*)", "git switch -c x", "deny"),
    ("Bash(git stash:*)", "git stash", "deny"),
    ("Bash(git reset --hard:*)", "git reset --hard HEAD~1", "deny"),
    ("Bash(git rebase:*)", "git rebase main", "deny"),
    ("Bash(git clean:*)", "git clean -fd", "deny"),
    ("Bash(gcloud auth login:*)", "gcloud auth login", "deny"),
    (
        "Bash(gcloud auth activate-service-account:*)",
        "gcloud auth activate-service-account --key-file k.json",
        "deny",
    ),
    ("Bash(gcloud auth revoke:*)", "gcloud auth revoke", "deny"),
    (
        "Bash(gcloud auth application-default login:*)",
        "gcloud auth application-default login",
        "deny",
    ),
    ("Bash(gcloud config set:*)", "gcloud config set account a@example.com", "deny"),
    ("Bash(git filter-branch:*)", "git filter-branch --tree-filter x HEAD", "ask"),
    ("Bash(gcloud run services delete:*)", "gcloud run services delete svc", "ask"),
    ("Bash(gcloud run revisions delete:*)", "gcloud run revisions delete rev", "ask"),
    ("Bash(gcloud projects delete:*)", "gcloud projects delete p", "ask"),
    ("Bash(gcloud secrets delete:*)", "gcloud secrets delete s", "ask"),
    ("Bash(firebase firestore:delete:*)", "firebase firestore:delete /c --recursive", "ask"),
    ("Bash(git push:*)", "git push origin HEAD", "ask"),
    ("Bash(git push)", "git push", "ask"),
    ("Bash(gh pr create:*)", "gh pr create --title t", "ask"),
    ("Bash(gh pr merge:*)", "gh pr merge 4 --squash", "ask"),
    ("Bash(gcloud run deploy:*)", "gcloud run deploy svc --image i", "ask"),
    ("Bash(gcloud run services update:*)", "gcloud run services update svc", "ask"),
    ("Bash(gh workflow run:*)", "gh workflow run ci.yml", "ask"),
    ("Bash(gh release create:*)", "gh release create v1", "ask"),
    ("Bash(firebase deploy:*)", "firebase deploy --only hosting", "ask"),
    ("Bash(gh repo delete:*)", "gh repo delete o/r --yes", "ask"),
    ("Bash(bq rm:*)", "bq rm -f d.t", "ask"),
    ("Bash(gh issue delete:*)", "gh issue delete 5 --yes", "ask"),
    ("Bash(gcloud auth login:*) --no-activate", "gcloud auth login --no-activate", "ask"),
    ("Bash(gcloud config set:*) non-account", "gcloud config set project p", "ask"),
]


@pytest.mark.parametrize("rule,cmd,gate", RULES, ids=[r[0] for r in RULES])
def test_each_rule_has_its_hook_outcome(enforcing, monkeypatch, rule, cmd, gate):
    main_d, _ = _decide(monkeypatch, cmd)
    sub_d, sub_r = _decide(monkeypatch, cmd, subagent=True)
    if gate == "deny":
        assert (main_d, sub_d) == ("deny", "deny"), rule
    else:
        assert (main_d, sub_d) == ("ask", "deny"), rule
        assert "subagent" in sub_r, rule


@pytest.mark.parametrize(
    "cmd", ["git stash list", "git stash show -p", "git status", "ls -la", "echo high level"]
)
def test_carve_outs_and_reads_get_no_prompt(enforcing, monkeypatch, cmd):
    # `git stash list` hung behind Bash(git stash:*) although gate 1 allows it: the root cause.
    assert _decide(monkeypatch, cmd) == (None, "")
    assert _decide(monkeypatch, cmd, subagent=True) == (None, "")


# --- gate 1 silent states (D4 (a)): a would-block gate 1 did not emit still asks ------------------


@pytest.mark.parametrize("cmd", ["git stash", "git checkout main", "git reset --soft HEAD~1"])
def test_gate1_log_only_still_asks(sandbox, monkeypatch, cmd):
    monkeypatch.delenv("CSA_ENFORCE", raising=False)  # sandbox HOME holds no .enforce: log-only
    assert _decide(monkeypatch, cmd)[0] == "ask"
    d, r = _decide(monkeypatch, cmd, subagent=True)
    assert d == "deny" and "subagent" in r


def test_gate1_escape_still_asks_once(enforcing, monkeypatch):
    assert _decide(monkeypatch, "git stash", env={ESCAPE_VAR: "1"})[0] == "ask"
    assert _decide(monkeypatch, "git stash", subagent=True, env={ESCAPE_VAR: "1"})[0] == "deny"


def test_gate1c_log_only_still_asks(sandbox, monkeypatch):
    monkeypatch.delenv("CSA_ENFORCE", raising=False)
    assert _decide(monkeypatch, "gcloud auth revoke")[0] == "ask"
    assert _decide(monkeypatch, "gcloud auth revoke", subagent=True)[0] == "deny"


# --- gate-chain fail-safe: a fault inside resolve_block must not leave a git state op silent -------


def _raise(*_a, **_k):
    raise RuntimeError("boom")


@pytest.mark.parametrize("target", ["_issue_create_observe", "bbo.decision"])
def test_chain_fault_asks_on_git_state_ops(enforcing, monkeypatch, target):
    if target == "bbo.decision":
        monkeypatch.setattr(ptb.bbo, "decision", _raise)
    else:
        monkeypatch.setattr(ptb, target, _raise)
    assert _decide(monkeypatch, "git stash")[0] == "ask"
    d, r = _decide(monkeypatch, "git stash", subagent=True)
    assert d == "deny" and "subagent" in r
    # a line continuation, a multi-line command and a quoted program name are still git state ops
    for cmd in ("git \\\nstash", "git -C x\nstash", '"git" stash'):
        assert _decide(monkeypatch, cmd)[0] == "ask", cmd
    assert _decide(monkeypatch, "ls -la") == (None, "")


def test_resolve_block_reports_chain_failure_on_its_out_channel(enforcing, monkeypatch):
    monkeypatch.setattr(ptb, "_issue_create_observe", _raise)
    out: dict = {}
    assert ptb.resolve_block({"tool_name": "Bash"}, "git stash", ".", out) == (None, {})
    assert out.get("chain_failed") == "RuntimeError"
    assert ptb.resolve_block({"tool_name": "Bash"}, "git stash", ".") == (
        None,
        {},
    )  # no out: never raises


# --- gate-7 fail-safe: a broken outward gate asks on anything that could be outward ----------------


def _log_events(sandbox):
    if not sandbox.log_file.exists():
        return []
    return [
        json.loads(line).get("decision")
        for line in sandbox.log_file.read_text().splitlines()
        if line.strip()
    ]


@pytest.mark.parametrize("how", ["raises", "missing"])
def test_gate7_fault_fails_safe(enforcing, monkeypatch, how):
    import outward_action_gate as oag

    if how == "raises":
        monkeypatch.setattr(oag, "find_outward", _raise)
    else:
        monkeypatch.setitem(sys.modules, "outward_action_gate", None)  # the import itself fails
    assert _decide(monkeypatch, "git push")[0] == "ask"
    d, r = _decide(monkeypatch, "git -C d push", subagent=True)
    assert d == "deny" and "subagent" in r
    # (`git \<newline>push` never gets here: gate 1 denies an untokenizable git segment)
    for cmd in ("gh \\\npr merge 3", "gcloud run\ndeploy s", '"gh" pr merge 3'):
        assert _decide(monkeypatch, cmd)[0] == "ask", cmd
    assert _decide(monkeypatch, "ls -la") == (None, "")
    assert _decide(monkeypatch, "echo high level") == (None, "")
    assert "outward-gate-failed" in _log_events(enforcing)


# --- kill switch (D2 (a)): CSA_NO_OUTWARD_ASK suppresses only the main-session gate-7 ask ----------


def test_kill_switch_suppresses_main_session_ask_only(enforcing, monkeypatch):
    env = {"CSA_NO_OUTWARD_ASK": "1"}
    assert _decide(monkeypatch, "gh release create v1", env=env) == (None, "")
    assert _decide(monkeypatch, "git push", subagent=True, env=env)[0] == "deny"
    # CAR-22 (plan 5b): a protected-target ask is not suppressed
    assert _decide(monkeypatch, "git push", env=env)[0] == "ask"
    # CAR-22 round 5 (trust-architect B1): a code-running glob qualifier hides the target, and gate 7 gives its reason
    # before protected_target_ask runs, so that reason is not suppressed either
    for cmd in ("gh pr create --base main *(e:'true':)", "gh pr merge 12 *(e:'true':)",
                "hub pull-request -b main *(+f)", "gh pr create --base main a.py(e{true})"):
        d, r = _decide(monkeypatch, cmd, env=env)
        assert d == "ask" and "glob qualifier that runs code" in r, (cmd, d, r)
    assert "outward-ask-suppressed" in _log_events(enforcing)


def test_kill_switch_keeps_gate1_asks(sandbox, monkeypatch):
    monkeypatch.delenv("CSA_ENFORCE", raising=False)
    assert _decide(monkeypatch, "git stash", env={"CSA_NO_OUTWARD_ASK": "1"})[0] == "ask"
