"""coordinator_role: who the one coordinator session is, for the /coordinator command, its register hook and its guard.

Operator, 2026-10-29: "I want to make it so that the main session or the coordinator session is not allowed to do any
changes. It all has to go through lanes so that all you do is coordinate the lanes". Question box: "Yes, that plan
(Recommended)". Decision log: D-159. Register row: REGISTER.md Part B, B-T15.

The record is ~/.claude/state/coordinator/coordinator-<pid>.json, written only by the UserPromptSubmit hook
(hooks/coordinator-register.py) when a session's prompt is `/coordinator`, and removed only by `coordinator release`
run outside every Claude session (a person, in a terminal) or by a later registration once the process is gone. The
pid is in the file name too, so a record whose contents cannot be read still names the process it guards.

A record is LIVE while its pid runs with the same process start time that Claude Code's own session registry
(~/.claude/sessions/<pid>.json, `procStart`) recorded at registration. Closing the session ends the role.

A tool call belongs to the coordinator when its session_id is the recorded one, or is the session that process now
runs (the registry's sessionId: /clear and /resume start a new session in the same process), or, when the payload
carries no usable session_id, when the hook process descends from the recorded pid. Subagents carry their parent's
session_id (checked 2026-10-29 in ~/.claude/state/no-check-bypass/decisions.jsonl: general-purpose, review-agent and
implementer calls all logged with the coordinator session's id), so they are covered by the same test.
"""
import glob
import json
import os
import re
import subprocess
import time

HOME = os.path.expanduser("~")
CLAUDE = os.path.join(HOME, ".claude")
STATE = os.path.join(CLAUDE, "state", "coordinator")
SESSIONS = os.path.join(CLAUDE, "sessions")
NAME = re.compile(r"coordinator-(\d+)\.json$")
# Exactly the two forms ticket-session-title.sh reads for /lane-start: the raw text, or the expanded command tags.
PROMPT = re.compile(r"\s*(?:/coordinator(?:\s|$)|(?:<command-message>coordinator</command-message>\s*)?"
                    r"<command-name>/coordinator</command-name>)")


def records():
    """[(pid, record or None)] for every coordinator-<pid>.json; None when its contents cannot be read."""
    out = []
    for f in sorted(glob.glob(os.path.join(STATE, "coordinator-*.json"))):
        m = NAME.search(os.path.basename(f))
        if not m:
            continue
        try:
            with open(f) as fh:
                d = json.load(fh)
            if not isinstance(d, dict) or int(d.get("pid", -1)) != int(m.group(1)) or not d.get("session_id"):
                d = None
        except (OSError, ValueError, TypeError):
            d = None
        out.append((int(m.group(1)), d))
    return out


def alive(pid):
    try:
        os.kill(int(pid), 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except (OSError, ValueError):
        return False


def registry(pid):
    """Claude Code's own record of the session process <pid>, or None."""
    try:
        with open(os.path.join(SESSIONS, "%d.json" % int(pid))) as fh:
            d = json.load(fh)
        return d if isinstance(d, dict) else None
    except (OSError, ValueError, TypeError):
        return None


def live(pid, rec):
    """True while the recorded process still runs. An unreadable record counts as live while its pid runs (fail closed:
    the guard then refuses for that process)."""
    if not alive(pid):
        return False
    if rec is None:
        return True
    reg = registry(pid)
    if reg is None:
        return True                    # the process runs but its registry file is gone: keep guarding (fail closed)
    return not rec.get("procStart") or reg.get("procStart") == rec.get("procStart")


def live_records():
    return [(p, r) for p, r in records() if live(p, r)]


def ancestors(pid=None):
    """The pids above this process, nearest first (one `ps` call)."""
    pid = pid or os.getpid()
    try:
        out = subprocess.run(["ps", "-A", "-o", "pid=,ppid="], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    parent = {}
    for line in out.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
            parent[int(parts[0])] = int(parts[1])
    chain, seen = [], set()
    p = parent.get(pid)
    while p and p not in seen and p > 1:
        chain.append(p)
        seen.add(p)
        p = parent.get(p)
    return chain


def session_pid(session_id):
    """The pid of the Claude Code process running <session_id>: the nearest ancestor of this process whose registry
    names that session. None when none does."""
    for p in ancestors() or []:
        reg = registry(p)
        if reg and reg.get("sessionId") == session_id:
            return p
    return None


def is_coordinator(payload):
    """(True, why) when this tool call comes from the live coordinator session or a subagent of it; (False, why)
    otherwise. Unreadable payloads and records are judged by process ancestry (fail closed for the coordinator, never
    for another session)."""
    recs = live_records()
    if not recs:
        return False, "no live coordinator"
    sid = payload.get("session_id") if isinstance(payload, dict) else None
    sid = sid if isinstance(sid, str) and sid else None
    chain = None
    for pid, rec in recs:
        if rec is not None and sid:
            if sid == rec.get("session_id"):
                return True, "session %s is the coordinator (pid %d)" % (sid, pid)
            reg = registry(pid)
            if reg and reg.get("sessionId") == sid:
                return True, "session %s runs in the coordinator's process %d" % (sid, pid)
            continue
        if chain is None:
            chain = ancestors()
        if chain is None or pid in chain:
            return True, ("the coordinator record for pid %d is unreadable and " % pid if rec is None else
                          "the payload has no session id and ") + (
                "this process descends from it" if chain is not None else "process ancestry could not be read")
    return False, "not the coordinator session"


def is_coordinator_positive(payload):
    """(True, why) only on a positive session-id match: the payload's session_id is a live coordinator record's
    session_id, or the sessionId that record's process runs now (/clear, /resume). Never the process-ancestry fallback
    of is_coordinator: an unreadable record or a payload with no session id is (False, why), so a hook that traps the
    coordinator (CAR-13's queue-action-check) can never trap another session on a guess (plan r3 N11)."""
    sid = payload.get("session_id") if isinstance(payload, dict) else None
    if not isinstance(sid, str) or not sid:
        return False, "the payload has no session id"
    for pid, rec in live_records():
        if rec is None:
            continue
        if sid == rec.get("session_id"):
            return True, "session %s is the coordinator (pid %d)" % (sid, pid)
        reg = registry(pid)
        if reg and reg.get("sessionId") == sid:
            return True, "session %s runs in the coordinator's process %d" % (sid, pid)
    return False, "not the coordinator session"


def write_record(rec):
    os.makedirs(STATE, mode=0o700, exist_ok=True)
    path = os.path.join(STATE, "coordinator-%d.json" % rec["pid"])
    tmp = path + ".tmp.%d" % os.getpid()
    with open(tmp, "w") as fh:
        json.dump(rec, fh, indent=1)
        fh.write("\n")
    os.replace(tmp, path)
    return path


def remove_stale():
    gone = []
    for pid, rec in records():
        if not live(pid, rec):
            try:
                os.remove(os.path.join(STATE, "coordinator-%d.json" % pid))
                gone.append(pid)
            except OSError:
                pass
    return gone


def register(session_id, cwd, pid=None):
    """(ok, message). Registers <session_id> as the one coordinator; refuses while another live one exists, from a
    lane worktree, or when the session's process cannot be identified."""
    if not session_id:
        return False, "the prompt carried no session id"
    if "/.claude/worktrees/" in (os.path.realpath(cwd or "") + "/"):
        return False, "this session is inside a lane worktree (%s); the coordinator runs from a main checkout" % cwd
    pid = pid or session_pid(session_id)
    if not pid:
        return False, "this session's Claude Code process could not be found in ~/.claude/sessions/"
    reg = registry(pid) or {}
    import fcntl
    os.makedirs(STATE, mode=0o700, exist_ok=True)
    with open(os.path.join(STATE, ".register.lock"), "w") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)          # two /coordinator prompts at once: the second sees the first
        for other, rec in live_records():
            if other == pid:
                continue
            name = (registry(other) or {}).get("name") or "?"
            return False, ("another coordinator is live: pid %d, session %s, named %r. One coordinator at a time: "
                           "close that session first (closing ends its role), then type /coordinator here again."
                           % (other, (rec or {}).get("session_id", "unreadable record"), name))
        remove_stale()
        rec = {"session_id": session_id, "pid": pid, "procStart": reg.get("procStart"), "cwd": cwd,
               "name": reg.get("name"), "registered_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        write_record(rec)
    return True, "registered: session %s, pid %d" % (session_id, pid)


def inside_claude_session():
    """True when this process runs under any Claude Code session (an ancestor has a registry file)."""
    return any(registry(p) for p in ancestors() or [])


# ---------------------------------------------------------------------------------------------------- verify-relay
# CAR-76 plan revision 4 (R4-1) as 4b fixes it (Blockers 1 and 2, H3): a lane acts on a hard-gate yes that the
# coordinator relays only after this check exits 0. It is a check, not enforcement (4b H4): no hook makes a gated
# command wait for it. It writes nothing and never connects to any session's socket.
#
#   verify-relay for a relayed answer: --tool-use-id ID, --question TEXT and --answer LABEL (exact text and label)
#   verify-relay as a sender check alone: --msg-id MSG_ID with --sender-only
#
# The receiving session is CLAUDE_CODE_SESSION_ID, never an argument. The relay the coordinator sends carries three
# lines, each matched by equality: "RELAY <tool-use id>", "Question: <the box's question>", "Answer: <the chosen
# label>". The sender is the peer turn's origin.verifiedPeerPid, which the harness sets from the connecting process
# (a raw-socket sender's own pid field is dropped: plan 4b, Blocker 1's probe); `from` and `name` are the sender's
# words and are never read. Known limit: a process that can write both transcripts can forge every step.
VERIFIED, NOT_VERIFIED, USAGE = 0, 3, 2
LANE_TICKET = os.path.join(CLAUDE, "bin", "lane-ticket")


class Refused(Exception):
    pass


def transcript_of(session_id):
    """The newest ~/.claude/projects/*/<session_id>.jsonl, or None."""
    if not isinstance(session_id, str) or not session_id or "/" in session_id or session_id.startswith("."):
        return None
    found = glob.glob(os.path.join(CLAUDE, "projects", "*", "%s.jsonl" % session_id))
    return max(found, key=os.path.getmtime) if found else None


def entries_of(path):
    out = []
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if isinstance(d, dict):
                out.append(d)
    return out


def peer_origin(entry):
    """The origin of a peer turn (a user entry, or a queued_command attachment), or None."""
    o = entry.get("origin")
    if not isinstance(o, dict):
        att = entry.get("attachment")
        o = att.get("origin") if isinstance(att, dict) else None
    return o if isinstance(o, dict) and o.get("kind") == "peer" else None


def when(ts):
    import datetime
    if not isinstance(ts, str) or not ts:
        raise Refused("an entry carries no timestamp")
    try:
        return datetime.datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        raise Refused("an entry's timestamp %r cannot be read" % ts)


def strict_coordinator(pid):
    """(record, registry) when <pid> has a readable coordinator record, runs, has a registry file, and both procStart
    values are present and equal. Written for this check, stricter than live(), which keeps an unreadable record or a
    missing registry live so the guard fails closed (4b, Blocker 2 step 1)."""
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 1:
        raise Refused("the peer turn carries no verified sender pid")
    recs = dict(records())
    if pid not in recs:
        raise Refused("pid %d is not a coordinator's" % pid)
    rec = recs[pid]
    if rec is None:
        raise Refused("the coordinator record for pid %d cannot be read" % pid)
    if not alive(pid):
        raise Refused("the coordinator pid %d is not running" % pid)
    reg = registry(pid)
    if reg is None:
        raise Refused("pid %d has no session registry file" % pid)
    if not rec.get("procStart") or not reg.get("procStart") or reg.get("procStart") != rec.get("procStart"):
        raise Refused("pid %d's procStart does not match its coordinator record" % pid)
    return rec, reg


def relay_lines(body):
    return {l.rstrip() for l in (body or "").splitlines()}


def sender(entries, match):
    """The latest peer turn <match> accepts, checked: (entry, pid, record, registry). Only the latest is judged, so a
    later forged copy fails the check rather than hiding behind an earlier genuine one."""
    turns = [(e, o) for e in entries for o in [peer_origin(e)] if o is not None and match(e, o)]
    if not turns:
        raise Refused("no peer turn in this session carries that relay")
    e, o = turns[-1]
    pid = o.get("verifiedPeerPid")
    rec, reg = strict_coordinator(pid)
    return e, pid, rec, reg


def blocks(entry, kind):
    message = entry.get("message") or {}
    parts = message.get("content")
    if not isinstance(parts, list):
        return []
    return [b for b in parts if isinstance(b, dict) and b.get("type") == kind]


def the_box(rec, reg, tool_use_id, question, answer):
    """The answer entry of the AskUserQuestion <tool_use_id> in the coordinator's transcript (its recorded session, or
    the one its process runs now, so a /clear is covered), when its answers map <question> to <answer> by equality and
    the answer is one of the labels that question offered (free text fails)."""
    sessions = []
    for s in (rec.get("session_id"), reg.get("sessionId")):
        if isinstance(s, str) and s and s not in sessions:
            sessions.append(s)
    for s in sessions:
        path = transcript_of(s)
        if not path:
            continue
        entries = entries_of(path)
        asked = None
        for e in entries:
            if e.get("type") != "assistant" or e.get("isSidechain") is not False:
                continue
            for b in blocks(e, "tool_use"):
                if b.get("id") == tool_use_id:
                    if b.get("name") != "AskUserQuestion":
                        raise Refused("tool use %s is not a question box" % tool_use_id)
                    asked = b.get("input") if isinstance(b.get("input"), dict) else {}
        if asked is None:
            continue
        offered = [q for q in asked.get("questions") or [] if isinstance(q, dict) and q.get("question") == question]
        if not offered:
            raise Refused("box %s did not ask that question" % tool_use_id)
        labels = [o.get("label") for o in offered[0].get("options") or [] if isinstance(o, dict)]
        if answer not in labels:
            raise Refused("that answer is not one of the labels the question offered")
        for e in entries:
            if e.get("type") != "user" or e.get("isSidechain") is not False:
                continue
            if tool_use_id not in [blk.get("tool_use_id") for blk in blocks(e, "tool_result")]:
                continue
            res = e.get("toolUseResult")
            answers = res.get("answers") if isinstance(res, dict) else None
            if isinstance(answers, dict) and answers.get(question) == answer:
                return e
            raise Refused("box %s's answer to that question is not that answer" % tool_use_id)
        raise Refused("box %s has no answer" % tool_use_id)
    raise Refused("no question box %s in the coordinator's transcript" % tool_use_id)


def lane_ticket_id(cwd):
    """KEY-n: the registered repo's key (lane-ticket repo-of) and the number the branch names, as lane-context.sh
    works it out."""
    r = subprocess.run([LANE_TICKET, "repo-of", cwd], capture_output=True, text=True, timeout=30,
                       stdin=subprocess.DEVNULL)
    key = r.stdout.strip() if r.returncode == 0 else ""
    branch = subprocess.run(["git", "-C", cwd, "symbolic-ref", "--short", "HEAD"], capture_output=True, text=True,
                            timeout=10, stdin=subprocess.DEVNULL).stdout.strip()     # a detached HEAD names none
    if not key or not branch:
        raise Refused("this lane's ticket cannot be worked out (repo key %r, branch %r)" % (key, branch))
    m = re.search(r"(?<![A-Za-z0-9])%s-(\d+)(?!\d)" % re.escape(key), branch, re.I)
    if not m:
        raise Refused("the branch %r names no %s ticket" % (branch, key))
    return "%s-%s" % (key, m.group(1))


def used_already(ticket, tool_use_id):
    cmd = [LANE_TICKET, "comments", ticket, "--json"]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
    if r.returncode != 0:
        raise Refused("the ticket's comments cannot be read (lane-ticket exit %d)" % r.returncode)
    try:
        comments = json.loads(r.stdout)
    except ValueError:
        raise Refused("the ticket's comments cannot be read (not JSON)")
    if not isinstance(comments, list):
        raise Refused("the ticket's comments cannot be read (not a list)")
    pat = re.compile(r"RELAY-USED\s+%s(?!\S)" % re.escape(tool_use_id))
    return any(isinstance(c, dict) and pat.search(c.get("body") or "") for c in comments)


def verify_relay(argv):
    import argparse
    import sys
    p = argparse.ArgumentParser(prog="coordinator_role.py verify-relay")
    # Either a relayed answer (its tool-use id, question and answer) or a sender check by message id.
    p.add_argument("--tool-use-id")
    p.add_argument("--question")
    p.add_argument("--answer")
    p.add_argument("--sender-only", action="store_true")
    p.add_argument("--msg-id")
    try:
        a = p.parse_args(argv)
    except SystemExit:
        return USAGE
    if a.sender_only:
        if not a.msg_id or a.tool_use_id or a.question is not None or a.answer is not None:
            print("usage (sender check): verify-relay --msg-id <msg_id> --sender-only", file=sys.stderr)
            return USAGE
    elif not a.tool_use_id or a.question is None or a.answer is None or a.msg_id:
        print("usage (relayed answer): verify-relay --question <text> --answer <label> --tool-use-id <id>",
              file=sys.stderr)
        return USAGE
    try:
        sid = os.environ.get("CLAUDE_CODE_SESSION_ID") or ""
        if not sid:
            raise Refused("CLAUDE_CODE_SESSION_ID is not set")
        own = transcript_of(sid)
        if not own:
            raise Refused("this session's transcript cannot be found")
        entries = entries_of(own)
        if a.sender_only:
            _, pid, _, _ = sender(entries, lambda e, o: o.get("msg_id") == a.msg_id)
            print("VERIFIED-SENDER %s %d" % (a.msg_id, pid))
            return VERIFIED
        want = {"RELAY %s" % a.tool_use_id, "Question: %s" % a.question, "Answer: %s" % a.answer}

        def carries(e, o):
            body = o.get("body")
            if not isinstance(body, str):
                body = (e.get("message") or {}).get("content")
            return isinstance(body, str) and want <= relay_lines(body)

        turn, pid, rec, reg = sender(entries, carries)
        answered = the_box(rec, reg, a.tool_use_id, a.question, a.answer)
        ticket = lane_ticket_id(os.getcwd())
        if not re.search(r"(?<![A-Za-z0-9])%s(?!\d)" % re.escape(ticket), a.question):
            raise Refused("the question does not name this lane's ticket %s" % ticket)
        if not when(answered.get("timestamp")) < when(turn.get("timestamp")):
            raise Refused("the answer is not earlier than the relay")
        if used_already(ticket, a.tool_use_id):
            raise Refused("RELAY-USED %s is already on %s" % (a.tool_use_id, ticket))
    except Refused as r:
        print("NOT VERIFIED: %s" % r)
        return NOT_VERIFIED
    except (OSError, subprocess.SubprocessError) as r:
        print("NOT VERIFIED: %s" % type(r).__name__)
        return NOT_VERIFIED
    print("VERIFIED %s %d" % (a.tool_use_id, pid))
    return VERIFIED


if __name__ == "__main__":
    import sys
    if len(sys.argv) < 2 or sys.argv[1] != "verify-relay":
        print("usage: coordinator_role.py verify-relay ...", file=sys.stderr)
        sys.exit(USAGE)
    sys.exit(verify_relay(sys.argv[2:]))
