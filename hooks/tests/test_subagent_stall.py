"""Tests for hooks/subagent_stall.py (#nnnn item 4).

Intended behavior: a subagent is flagged exactly when its transcript ends with a tool call that
no result answers AND the transcript has not been written for the idle threshold (15 minutes by
default). An answered call, a recent write, or a transcript past the max age is never flagged.
A call matching a settings permissions.ask rule names the rule. Output never carries command
arguments, values or env.
"""

from __future__ import annotations

import io
import json
import os
import time

import pytest

import agent_budget as ab
import subagent_stall as ss

NOW = 1_800_000_000.0
ON_PATH = {"cat", "curl", "gh", "git", "ls", "mkdir", "printf", "pytest", "python3", "rm", "sleep", "tail", "abcdefgh"}


@pytest.fixture(autouse=True)
def _fixed_path(monkeypatch):
    """Pin which commands resolve, so output does not depend on this machine's PATH."""
    monkeypatch.setattr(ss.shutil, "which", lambda w: f"/bin/{w}" if w in ON_PATH else None)
    ss._program_name.cache_clear()
    yield
    ss._program_name.cache_clear()


def _use(tid, command):
    return {
        "type": "assistant",
        "timestamp": "2026-10-22T21:44:52Z",
        "message": {"content": [{"type": "tool_use", "id": tid, "name": "Bash", "input": {"command": command}}]},
    }


def _result(tid):
    return {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": tid, "content": "ok"}]}}


def _transcript(root, session, agent, records, idle_s, raw_lines=(), sub=()):
    d = root.joinpath("-proj", session, "subagents", *sub)
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"agent-{agent}.jsonl"
    p.write_text("\n".join([json.dumps(r) for r in records] + list(raw_lines)) + "\n", encoding="utf-8")
    os.utime(p, (NOW - idle_s, NOW - idle_s))
    return p


def test_flags_a_call_in_flight_after_fifteen_idle_minutes(tmp_path):
    _transcript(tmp_path, "s1", "a1", [_use("t1", "ls"), _result("t1"), _use("t2", "rm -rf $S; mkdir x")], 20 * 60)
    rows = ss.find_stalled(str(tmp_path), now=NOW)
    assert [(r["session"], r["agent_id"], r["tool"], r["programs"], r["idle_min"]) for r in rows] == [
        ("s1", "a1", "Bash", "rm ; mkdir", 20)
    ]
    assert rows[0]["tool_use_at"] == "2026-10-22T21:44:52Z"


def test_answered_call_is_not_flagged_however_long_idle(tmp_path):
    _transcript(tmp_path, "s1", "a1", [_use("t1", "ls"), _result("t1")], 60 * 60)
    assert ss.find_stalled(str(tmp_path), now=NOW) == []


def test_request_blob_replaying_old_calls_is_not_a_call_in_flight(tmp_path):
    blob = {"type": "api-request-blob", "message": {"content": [_use("t0", "old")["message"]["content"][0]]}}
    _transcript(tmp_path, "s1", "a1", [_use("t1", "ls"), _result("t1"), blob], 60 * 60)
    assert ss.find_stalled(str(tmp_path), now=NOW) == []


def test_call_in_flight_under_threshold_is_not_flagged(tmp_path):
    _transcript(tmp_path, "s1", "a1", [_use("t1", "sleep 100")], 14 * 60)
    assert ss.find_stalled(str(tmp_path), now=NOW) == []
    assert len(ss.find_stalled(str(tmp_path), now=NOW, idle_s=10 * 60)) == 1


def test_transcript_past_max_age_is_skipped(tmp_path):
    _transcript(tmp_path, "s1", "a1", [_use("t1", "x")], 7 * 3600)
    assert ss.find_stalled(str(tmp_path), now=NOW) == []


def test_malformed_lines_are_skipped_not_raised(tmp_path):
    _transcript(tmp_path, "s1", "a1", [_use("t1", "x")], 30 * 60, raw_lines=["{not json", "[1, 2]", '"s"'])
    assert [r["agent_id"] for r in ss.find_stalled(str(tmp_path), now=NOW)] == ["a1"]


def test_tail_read_drops_the_cut_first_line(tmp_path):
    p = _transcript(tmp_path, "s1", "a1", [_use("t0", "y" * 500), _use("t1", "x")], 30 * 60)
    lines = ss._read_tail(str(p), nbytes=os.path.getsize(p) - 10)
    assert all(json.loads(line) for line in lines)
    assert [b["block"]["id"] for b in ss.pending_tool_uses(lines)] == ["t1"]


def test_output_never_carries_arguments_values_or_env(tmp_path):
    secret = "sk-live-0123456789"
    cmd = f"curl -H 'Authorization: Bearer {secret}' https://x; TOKEN={secret} ./deploy.sh --key={secret}\n  echo b"
    _transcript(tmp_path, "s1", "a1", [_use("t1", cmd)], 30 * 60)
    _transcript(tmp_path, "s2", "a2", [_use("t1", "x")], 31 * 60)
    rows = ss.find_stalled(str(tmp_path), now=NOW)
    assert [r["programs"] for r in rows] == ["?", "curl ; ? ; echo"]
    buf = io.StringIO()
    t = time.time() - 30 * 60
    os.utime(rows[1]["transcript"], (t, t))
    ss.main(["--root", str(tmp_path), "--json"], out=buf)
    assert secret not in buf.getvalue() and "Bearer" not in buf.getvalue()


def test_summary_is_capped(tmp_path):
    _transcript(tmp_path, "s1", "a1", [_use("t1", "; ".join(["abcdefgh"] * 40))], 30 * 60)
    text = ss.find_stalled(str(tmp_path), now=NOW)[0]["programs"]
    assert len(text) == ss.PREVIEW_CHARS + len("...")


def test_rows_sort_longest_idle_first(tmp_path):
    _transcript(tmp_path, "s1", "short", [_use("t1", "a")], 20 * 60)
    _transcript(tmp_path, "s2", "long", [_use("t1", "b")], 90 * 60)
    assert [r["agent_id"] for r in ss.find_stalled(str(tmp_path), now=NOW)] == ["long", "short"]


def test_cli_prints_one_line_per_stall_and_exits_zero(tmp_path):
    _transcript(tmp_path, "sessionabc123", "a1", [_use("t1", "pytest -q")], 0)
    os.utime(tmp_path / "-proj" / "sessionabc123" / "subagents" / "agent-a1.jsonl", None)
    buf = io.StringIO()
    assert ss.main(["--root", str(tmp_path)], out=buf) == 0
    assert buf.getvalue() == "subagent_stall: no stalled subagents\n"
    old = tmp_path / "-proj" / "sessionabc123" / "subagents" / "agent-a1.jsonl"
    t = os.path.getmtime(old) - 20 * 60
    os.utime(old, (t, t))
    buf = io.StringIO()
    assert ss.main(["--root", str(tmp_path)], out=buf) == 0
    assert buf.getvalue() == "STALLED 20m session=sessiona agent=a1 Bash: pytest\n"


def test_pacer_status_carries_stalled_subagents(sandbox, tmp_path):
    payload = ab.status_payload(str(tmp_path / "budget"), 24, 600, environ={})
    assert payload["stalled_subagents"] == []
    root = os.path.join(os.path.expanduser("~"), ".claude", "projects")
    d = os.path.join(root, "-proj", "s9", "subagents")
    os.makedirs(d)
    p = os.path.join(d, "agent-a9.jsonl")
    with open(p, "w", encoding="utf-8") as fh:
        fh.write(json.dumps(_use("t1", "sleep 9999")) + "\n")
    t = os.path.getmtime(p) - 30 * 60
    os.utime(p, (t, t))
    payload = ab.status_payload(str(tmp_path / "budget"), 24, 600, environ={})
    assert [r["agent_id"] for r in payload["stalled_subagents"]] == ["a9"]


def _settings(tmp_path, ask):
    p = tmp_path / "settings.json"
    p.write_text(json.dumps({"permissions": {"ask": ask}}), encoding="utf-8")
    return str(p)


RULES = ["Bash(git push:*)", "Bash(git push)", "Bash(rm -rf:*)", "Bash(bq rm *)", "mcp__x__gmail_send"]


def _hit(st, command, tool="Bash"):
    return ss.ask_rule_hit(tool, command, ss.ask_rules(st))


def test_ask_rules_parse_prefix_exact_glob_and_tool_rules(tmp_path):
    st = _settings(tmp_path, RULES + ["Read(./secret)"])
    assert ss.ask_rules(st) == [
        ("prefix", "git push", "Bash(git push:*)"),
        ("exact", "git push", "Bash(git push)"),
        ("prefix", "rm -rf", "Bash(rm -rf:*)"),
        ("glob", "bq rm *", "Bash(bq rm *)"),
        ("tool", "mcp__x__gmail_send", "mcp__x__gmail_send"),
    ]


def test_a_subcommand_matching_an_ask_rule_is_named(tmp_path):
    st = _settings(tmp_path, ["Bash(rm -rf:*)", "Bash(git push)", "Bash(bq rm *)", "mcp__x__gmail_send"])
    for cmd in [
        "S=/tmp/x; rm -rf $S; mkdir -p $S",
        "cd /r && (rm -rf build) | tail",
        "sleep 1 & rm -rf x",
        "echo $(rm -rf x)",
        "FOO=1 rm -rf x",
        "rm -rf\tx",
        "ls\nrm -rf x",
    ]:
        assert _hit(st, cmd) == "Bash(rm -rf:*)", cmd
    assert _hit(st, "cd r && git push") == "Bash(git push)"
    assert _hit(st, "bq rm -f ds.t") == "Bash(bq rm *)"
    assert _hit(st, "", tool="mcp__x__gmail_send") == "mcp__x__gmail_send"


def test_text_that_only_mentions_an_ask_rule_is_not_a_hit(tmp_path):
    st = _settings(tmp_path, ["Bash(rm -rf:*)", "Bash(git push)"])
    for cmd in [
        "echo 'rm -rf x'",
        'echo "a; rm -rf b"',
        "grep rm -rf f",
        "git pushy",
        "git push origin main",  # Bash(git push) is an exact rule, not a prefix
        "cat <<'EOF' > f\nrm -rf x\nEOF\nls",
    ]:
        assert _hit(st, cmd) is None, cmd
    assert _hit(st, "rm -rf x", tool="Read") is None


def test_a_stalled_row_names_the_rule_even_when_not_the_last_pending_call(tmp_path):
    st = _settings(tmp_path, ["Bash(rm -rf:*)"])
    rec = _use("t1", "rm -rf build")
    rec["message"]["content"].append({"type": "tool_use", "id": "t2", "name": "Read", "input": {"file_path": "/a/b/notes.md"}})
    _transcript(tmp_path, "s1", "a1", [rec], 20 * 60)
    _transcript(tmp_path, "s2", "a2", [_use("t1", "sleep 9")], 25 * 60)
    rows = ss.find_stalled(str(tmp_path), now=NOW, settings_path=st)
    assert [(r["agent_id"], r["reason"], r["programs"]) for r in rows] == [
        ("a2", None, "sleep"),
        ("a1", "ask_rule:Bash(rm -rf:*)", "rm"),
    ]


def test_missing_or_bad_settings_never_raise(tmp_path):
    _transcript(tmp_path, "s1", "a1", [_use("t1", "rm -rf x")], 20 * 60)
    bad = tmp_path / "bad.json"
    bad.write_text("{nope", encoding="utf-8")
    odd = _settings(tmp_path, "Bash(rm -rf:*)")  # a string, not a list
    for st in (str(tmp_path / "absent.json"), str(bad), odd):
        assert [r["reason"] for r in ss.find_stalled(str(tmp_path), now=NOW, settings_path=st)] == [None]


def _project(root, name, layers):
    """A repo dir whose .claude/ holds the given {filename: ask-list} settings layers."""
    d = root / name / ".claude"
    d.mkdir(parents=True)
    for fname, ask in layers.items():
        (d / fname).write_text(json.dumps({"permissions": {"ask": ask}}), encoding="utf-8")
    return root / name


def _in_cwd(cwd, tid, command):
    rec = _use(tid, command)
    rec["cwd"] = str(cwd)
    return rec


def test_project_layer_rules_name_the_stall(tmp_path):
    # #nnnn: a rule only in a repo's .claude/settings.json or settings.local.json hangs the
    # subagent the same way, so the row must name it; the user layer still applies there too.
    user = _settings(tmp_path, ["Bash(rm -rf:*)"])
    repo = _project(tmp_path, "repo", {"settings.json": ["Bash(git stash:*)"], "settings.local.json": ["Bash(gh pr:*)"]})
    (repo / "sub" / "dir").mkdir(parents=True)
    _transcript(tmp_path, "s1", "a1", [_in_cwd(repo / "sub" / "dir", "t1", "git stash list")], 20 * 60)
    _transcript(tmp_path, "s2", "a2", [_in_cwd(repo, "t1", "gh pr create")], 21 * 60)
    _transcript(tmp_path, "s3", "a3", [_in_cwd(repo, "t1", "rm -rf x")], 22 * 60)
    rows = ss.find_stalled(str(tmp_path), now=NOW, settings_path=user)
    assert [(r["agent_id"], r["reason"]) for r in rows] == [
        ("a3", "ask_rule:Bash(rm -rf:*)"),
        ("a2", "ask_rule:Bash(gh pr:*)"),
        ("a1", "ask_rule:Bash(git stash:*)"),
    ]


def test_another_repos_rules_do_not_apply(tmp_path):
    user = _settings(tmp_path, [])
    _project(tmp_path, "repo_a", {"settings.json": ["Bash(git stash:*)"]})
    repo_b = _project(tmp_path, "repo_b", {"settings.json": []})
    _transcript(tmp_path, "s1", "a1", [_in_cwd(repo_b, "t1", "git stash list")], 20 * 60)
    _transcript(tmp_path, "s2", "a2", [_use("t1", "git stash list")], 20 * 60)  # no cwd recorded
    assert [r["reason"] for r in ss.find_stalled(str(tmp_path), now=NOW, settings_path=user)] == [None, None]


def test_project_settings_paths_skip_home_and_stop_at_nearest(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude" / "settings.json").write_text("{}", encoding="utf-8")
    outer = _project(tmp_path, "outer", {"settings.json": []})
    inner = _project(outer, "inner", {"settings.local.json": []})
    assert ss.project_settings_paths(str(inner)) == [str(inner / ".claude" / "settings.local.json")]
    assert ss.project_settings_paths(str(outer / "x")) == [str(outer / ".claude" / "settings.json")]
    assert ss.project_settings_paths(str(tmp_path)) == []  # home's settings.json is the user layer
    assert ss.project_settings_paths(None) == [] and ss.project_settings_paths("rel/path") == []


def test_workflow_subagents_are_scanned(tmp_path):
    _transcript(tmp_path, "s1", "w1", [_use("t1", "ls")], 20 * 60, sub=("workflows", "wf_abc"))
    assert [(r["session"], r["agent_id"]) for r in ss.find_stalled(str(tmp_path), now=NOW)] == [("s1", "w1")]


def test_a_pending_record_larger_than_the_tail_is_still_seen(tmp_path):
    big = _use("t1", "x")
    big["message"]["content"][0]["input"]["content"] = "z" * (ss.TAIL_BYTES + 10)
    _transcript(tmp_path, "s1", "a1", [_use("t0", "ls"), _result("t0"), big], 20 * 60)
    assert [r["agent_id"] for r in ss.find_stalled(str(tmp_path), now=NOW)] == ["a1"]


def test_cli_names_the_ask_rule(tmp_path):
    st = _settings(tmp_path, ["Bash(rm -rf:*)"])
    p = _transcript(tmp_path, "sessionabc123", "a1", [_use("t1", "rm -rf $S")], 0)
    t = time.time() - 20 * 60  # the CLI reads the real clock, not NOW
    os.utime(p, (t, t))
    buf = io.StringIO()
    assert ss.main(["--root", str(tmp_path), "--settings", st], out=buf) == 0
    assert buf.getvalue() == (
        "STALLED 20m session=sessiona agent=a1 Bash: rm [stuck on a prompt: settings permissions.ask Bash(rm -rf:*)]\n"
    )


def test_a_quoted_multi_line_argument_never_leaks_and_never_hits(tmp_path):
    st = _settings(tmp_path, ["Bash(rm -rf:*)"])
    key = 'printf "%s" "-----BEGIN KEY-----\nMIIEvQIBADANBgkqhkiG9w0\n-----END KEY-----"'
    body = 'gh issue comment 1 --body "Summary\nAlex called\nrm -rf is mentioned here"'
    _transcript(tmp_path, "s1", "a1", [_use("t1", key)], 20 * 60)
    _transcript(tmp_path, "s2", "a2", [_use("t1", body)], 25 * 60)
    rows = ss.find_stalled(str(tmp_path), now=NOW, settings_path=st)
    assert [(r["programs"], r["reason"]) for r in rows] == [("gh", None), ("printf", None)]
    dumped = json.dumps(rows)
    assert "MIIE" not in dumped and "Alex" not in dumped


def test_shell_forms_split_as_the_shell_does(tmp_path):
    st = _settings(tmp_path, ["Bash(rm -rf:*)"])
    assert _hit(st, "cat <<< foo\nrm -rf x") == "Bash(rm -rf:*)"  # a here-string has no body
    assert _hit(st, "rm \\\n  -rf x") == "Bash(rm -rf:*)"  # backslash-newline joins lines
    assert _hit(st, "cat <<-EOF\n\trm -rf x\n\tEOF\nls") is None  # <<- body skipped
    assert _hit(st, "echo 'unclosed\nrm -rf x") is None  # an unclosed quote stays one word
    assert ss.subcommands("a 2>&1 | tail -3; S=/t; rm -rf $S") == [["a"], ["tail", "-3"], ["rm", "-rf", "$S"]]


def test_a_quoted_first_word_is_shown_as_unknown(tmp_path):
    _transcript(tmp_path, "s1", "a1", [_use("t1", '"curl -H Bearer sk-live-1" ; ls')], 20 * 60)
    assert ss.find_stalled(str(tmp_path), now=NOW)[0]["programs"] == "? ; ls"


def test_the_matching_call_is_found_wherever_it_sits_among_pending_calls(tmp_path):
    st = _settings(tmp_path, ["Bash(rm -rf:*)"])
    rec = _use("t1", "ls")
    rec["message"]["content"].append({"type": "tool_use", "id": "t2", "name": "Bash", "input": {"command": "rm -rf b"}})
    rec["message"]["content"].append({"type": "tool_use", "id": "t3", "name": "Bash", "input": {"command": "pwd"}})
    _transcript(tmp_path, "s1", "a1", [rec], 20 * 60)
    rows = ss.find_stalled(str(tmp_path), now=NOW, settings_path=st)
    assert [(r["programs"], r["reason"]) for r in rows] == [("rm", "ask_rule:Bash(rm -rf:*)")]


def _turn(mid, tid, command):
    rec = _use(tid, command)
    rec["message"]["id"] = mid
    return rec


def test_a_call_orphaned_by_a_later_turn_is_not_in_flight(tmp_path):
    later = {"type": "assistant", "message": {"id": "m2", "content": [{"type": "text", "text": "done"}]}}
    _transcript(tmp_path, "s1", "a1", [_turn("m1", "t1", "ls"), later], 60 * 60)
    assert ss.find_stalled(str(tmp_path), now=NOW) == []


def test_parallel_calls_of_the_latest_turn_stay_in_flight(tmp_path):
    # Claude Code writes each parallel tool_use of one turn as its own record with one message.id
    recs = [_turn("m1", "t0", "ls"), _result("t0"), _turn("m2", "t1", "sleep 1"), _turn("m2", "t2", "sleep 2"), _result("t1")]
    _transcript(tmp_path, "s1", "a1", recs, 20 * 60)
    assert [r["programs"] for r in ss.find_stalled(str(tmp_path), now=NOW)] == ["sleep"]
    assert [b["block"]["id"] for b in ss.pending_tool_uses([json.dumps(r) for r in recs])] == ["t2"]


LEAKY = [
    "# Alex's call\ncurl -d '{\n\"sk-live-123\",\n\"token\": \"x\"\n}'",
    "# don't forget\npython3 -c 'import os\nghp_SECRETVALUE\nprint(1)'",
    "KEYS=(sk-live-abc def) && echo",
    "case $k in\nsk-abc) echo;;\nesac",
    "[[ $x =~ ^(sk_live|pk)$ ]]",
    "$'sk-abc' foo",
    "/tmp/sk-live-file --x",  # a path that is not an existing executable
]


def test_constructs_the_tokenizer_misreads_still_print_no_payload(tmp_path):
    for i, cmd in enumerate(LEAKY):
        _transcript(tmp_path, f"s{i}", f"a{i}", [_use("t1", cmd)], 20 * 60 + i * 60)
    rows = ss.find_stalled(str(tmp_path), now=NOW)
    assert len(rows) == len(LEAKY)
    dumped = json.dumps([{k: r[k] for k in ("programs", "reason", "tool")} for r in rows])
    for needle in ("sk-live", "sk_live", "sk-abc", "ghp_", "token", "Alex", "print"):
        assert needle not in dumped, needle
    words = {w for r in rows for w in r["programs"].split(" ; ")}
    assert words <= ss._SHELL_WORDS | ON_PATH | {"?"}


def test_an_executable_path_shows_its_basename(tmp_path):
    exe = tmp_path / "deploy.sh"
    exe.write_text("#!/bin/sh\n", encoding="utf-8")
    exe.chmod(0o755)
    plain = tmp_path / "notes.txt"
    plain.write_text("x", encoding="utf-8")
    assert ss._summary("Bash", {"command": f"{exe} --key=v; {plain}"}) == "deploy.sh ; ?"


def test_comments_are_skipped_and_do_not_hide_the_next_line(tmp_path):
    st = _settings(tmp_path, ["Bash(rm -rf:*)"])
    assert _hit(st, "# don't\nrm -rf /tmp/x") == "Bash(rm -rf:*)"
    assert _hit(st, "ls # rm -rf x") is None
    assert ss.subcommands("echo a#b") == [["echo", "a#b"]]


def test_arithmetic_and_backticks_split_as_the_shell_does(tmp_path):
    st = _settings(tmp_path, ["Bash(rm -rf:*)"])
    assert _hit(st, "echo $((1<<2))\nrm -rf x") == "Bash(rm -rf:*)"  # << in arithmetic is no heredoc
    assert _hit(st, "x=`rm -rf y`") == "Bash(rm -rf:*)"


def test_a_command_led_by_a_reserved_word_is_still_matched_and_named(tmp_path):
    st = _settings(tmp_path, ["Bash(rm -rf:*)"])
    for cmd in [
        "for d in a b; do rm -rf $d; done",
        "if true; then rm -rf x; fi",
        "{ rm -rf x; } 2>&1",
        "time rm -rf x",
        "! rm -rf x",
    ]:
        assert _hit(st, cmd) == "Bash(rm -rf:*)", cmd
    assert ss._summary("Bash", {"command": "for d in a b; do rm -rf $d; done"}) == "for ; rm ; done"


def test_only_file_tools_show_a_basename(tmp_path):
    assert ss._summary("Read", {"file_path": "/a/b/notes.md"}) == "notes.md"
    assert ss._summary("mcp__x__upload", {"path": "/a/b/patient-jane.pdf"}) == ""
