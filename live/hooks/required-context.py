#!/usr/bin/env python3
"""required-context: put a role's required text into a subagent's context, and check it is there.

Design: ~/.claude/plans/context-architecture/DESIGN.md (sections 3.3, 7 and 8). Tracker: KEY-9791.
Operator, 2026-11-25: agents must not be able to skip the files they have to adhere to, "such as
foundations, but there may be more". A written "read this first" line was followed by 6 of 7
implementers, and the first-customer blocker rule (D-214) was in no reviewer's instructions at
all; this is the mechanism for both.

What a role must hold is listed in ~/.claude/required-context.json: a whole file of the repository
the agent is working in (FOUNDATIONS.md), or one section of a file read where it lives (a decision
in the log), never a copy.

Two subcommands, both registered in ~/.claude/settings.json:

  inject <slot>   SubagentStart. For a subagent whose type is in the manifest's `hook_roles`,
                  prints slot <slot> of its required text as hook additionalContext. One hook's
                  output is capped at 10,000 characters, so the text is packed into slots sent by
                  separate hook entries (FOUNDATIONS.md alone needs two).

  gate <n>        PreToolUse on the tools that can change something (Bash, Edit, Write, MultiEdit,
                  NotebookEdit, Agent, Task). For a subagent in `hook_roles`, it checks that every
                  piece of every required text is in context since the agent's last compaction.
                  Injected text does not survive a compaction (DESIGN.md section 7), and the event
                  the harness fires after one does not say which subagent compacted (section 8),
                  so the gate is what puts the text back: each entry hands back one missing slot
                  beside the tool call (entry 1 answers for slots 1, 3, ...; entry 2 for 2, 4, ...).
                    mode `shadow`  (default): hands the text back and lets the call run.
                    mode `enforce`: hands the text back and refuses that one call, so nothing
                                    changes before the text is in context; the agent repeats it.
                    mode `off`    : does nothing, start injection included.

What counts as "in context". The agent's own transcript is the only proof (review of 2026-11-25,
findings 1, 2, 6 and 7). A piece is held when, after the last compaction record in that
transcript, either
  - the harness recorded delivering it: a `hook_additional_context` row whose text contains the
    piece as it reads now (so a file that has changed since is handed over again), or
  - its file was Read in full, by a Read that succeeded and returned the file, not a stub, and
    the file has not been written since that Read (so an amended file is handed over again
    here too; review of 2026-11-25, second round).
Only an item that begins with this hook's own header and is within the harness's cap counts as a
delivery: another hook's text that happens to quote a required text is not one.
A quote inside a compaction summary never counts. What this hook itself sent is not proof: the
harness drops a start injection on a resume that already carries one, and cuts an over-long one.
The marker file left for each piece sent is only a note of the sending. It is used for three
things: a hand-back of the last few seconds is not sent twice (calls issued together); after
MAX_SENDS hand-backs that the transcript never showed, the gate stops, puts `unconfirmed` on
record and lets the call run, so it can neither flood an agent nor refuse it for ever; and when
the transcript cannot be found at all (`no-transcript` on record) the marker stands in for it.

The transcript is looked for anywhere under the session's `subagents` folder: a workflow's agents
sit deeper than an ordinary subagent's.

The switch is the first word of the file `mode` in this hook's state folder
(~/.claude/state/required-context). It is read on every call, so it reaches running sessions at
once. It is the operator's to set to `enforce`; a refusal's text does not name it.

Scope: subagents only. A main or lane session has no agent id here and is never touched: it gets
FOUNDATIONS.md through its CLAUDE.md import, which the harness reloads from disk after a
compaction. A read-only agent that compacts and then never runs a gated tool gets nothing back. A
subagent type outside `hook_roles` is not touched either (staged rollout). A required file or
section that does not exist passes, and that is logged. A role whose required text is over
TOTAL_CHARS is a mistake in the manifest: nothing is sent, the gate passes, and it is logged.

NEVER fails a tool call or a subagent start through its own fault: any error is logged to
events.jsonl in the state folder and the hook exits 0 with no output.

SELF-TEST (no Claude needed): python3 ~/.claude/hooks/tests/test_required_context.py
"""
import calendar
import hashlib
import json
import os
import sys
import time

HOME = os.path.expanduser("~")
STATE = os.environ.get("RC_STATE_DIR") or os.path.join(HOME, ".claude", "state", "required-context")
MANIFEST = os.environ.get("RC_MANIFEST") or os.path.join(HOME, ".claude", "required-context.json")
PIECE_CHARS = 9000    # the largest piece of one text
SLOT_CHARS = 9600     # one hook entry's output; the harness cuts additionalContext over 10,000 characters
HEADER_ROOM = 160     # a piece's header without its label: the fixed words and the part numbers
TOTAL_CHARS = 40000   # all of one role's required text; more than this is a manifest mistake
MAX_SLOTS = 3         # SubagentStart entries registered in settings.json: inject 1 .. inject 3
GATE_ENTRIES = 2      # PreToolUse entries registered in settings.json: gate 1 and gate 2
PENDING_SECONDS = 10  # a hand-back this recent may not be in the transcript yet (seen live: about 0.1 s)
MAX_SENDS = 3         # hand-backs of one piece, between two compactions, that the transcript never showed
READ_FLOOR = 0.5      # a Read's result must be at least this share of the file's size to count as the file
HEADER_START = "[Required context, put here by the harness: "
HARNESS_CAP = 10000   # the harness cuts one hook's additionalContext over this to a short preview


def log(event, **fields):
    try:
        os.makedirs(STATE, exist_ok=True)
        fields.update({"event": event, "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})
        with open(os.path.join(STATE, "events.jsonl"), "a") as handle:
            handle.write(json.dumps(fields) + "\n")
    except OSError:
        pass


def mode():
    try:
        with open(os.path.join(STATE, "mode")) as handle:
            word = (handle.read().split() or ["shadow"])[0].lower()
    except OSError:
        return "shadow"
    return word if word in ("off", "shadow", "enforce") else "shadow"


def load_manifest():
    with open(MANIFEST) as handle:
        return json.load(handle)


def repo_root(start):
    path = os.path.abspath(start or os.getcwd())
    while True:
        if os.path.exists(os.path.join(path, ".git")):
            return path
        parent = os.path.dirname(path)
        if parent == path:
            return None
        path = parent


def root_for(data):
    """The repository the agent belongs to: the one its working directory is in, else the one its session
    was started in. A lane session that has stepped into a plans folder outside any repository still hands
    its subagents the lane's own FOUNDATIONS.md (first seen 2026-11-25: an implementer started from
    ~/.claude/plans/<ticket> got none)."""
    for start in (data.get("cwd"), os.environ.get("CLAUDE_PROJECT_DIR")):
        root = repo_root(start) if start else None
        if root:
            return root
    return None


def agent_dir(agent_id):
    return os.path.join(STATE, "agents", agent_id)


def write_json(path, value):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + f".tmp{os.getpid()}", "w") as handle:
        json.dump(value, handle)
    os.replace(path + f".tmp{os.getpid()}", path)


def read_json(path):
    try:
        with open(path) as handle:
            value = json.load(handle)
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def once(agent_id, event, **fields):
    """Log `event` for this agent the first time only."""
    flag = os.path.join(agent_dir(agent_id), event)
    if os.path.exists(flag):
        return
    try:
        write_json(flag, {"at": time.time()})
    except OSError:
        pass
    log(event, agent_id=agent_id, **fields)


def agent_of(data):
    """The subagent's id, or None for a main session."""
    agent_id = data.get("agent_id")
    transcript = data.get("transcript_path") or ""
    name = os.path.basename(transcript)
    if not agent_id and "/subagents/" in transcript and name.startswith("agent-"):
        agent_id = name[len("agent-"):].split(".")[0]
    return agent_id or None


def own_transcript(data, agent_id):
    """The subagent's own transcript, or "" when it cannot be found. An ordinary subagent's sits at
    <session>/subagents/agent-<id>.jsonl; a workflow's agents sit deeper (subagents/workflows/<run>/), so the
    whole subagents folder of the session is searched, once, and the path kept."""
    transcript = data.get("transcript_path") or ""
    name = f"agent-{agent_id}.jsonl"
    if os.path.basename(transcript) == name and os.path.exists(transcript):
        return transcript
    kept = os.path.join(agent_dir(agent_id), "own")
    try:
        with open(kept) as handle:
            known = handle.read().strip()
        if known and os.path.basename(known) == name and os.path.exists(known):
            return known
    except OSError:
        pass
    if not transcript:
        return ""
    sessions = []
    if "/subagents/" in transcript:
        sessions.append(transcript.split("/subagents/")[0])
    else:
        sessions.append(os.path.splitext(transcript)[0])
        if data.get("session_id"):
            sessions.append(os.path.join(os.path.dirname(transcript), str(data["session_id"])))
    for session in sessions:
        top = os.path.join(session, "subagents")
        found = os.path.join(top, name)
        if not os.path.exists(found):
            found = next((os.path.join(folder, name) for folder, _dirs, names in os.walk(top) if name in names), "")
        if found:
            try:
                os.makedirs(os.path.dirname(kept), exist_ok=True)
                with open(kept + f".tmp{os.getpid()}", "w") as handle:
                    handle.write(found + "\n")
                os.replace(kept + f".tmp{os.getpid()}", kept)
            except OSError:
                pass
            return found
    return ""


def type_from(own):
    return read_json(own[: -len(".jsonl")] + ".meta.json").get("agentType") if own else None


def split_pieces(text, limit=PIECE_CHARS):
    """Pieces of at most `limit` characters: cut at blank lines; a block longer than that is cut at line ends,
    and a line longer than that by length."""
    blocks = []
    for block in text.strip("\n").split("\n\n"):
        if len(block) <= limit:
            blocks.append(block)
            continue
        lines = []
        for line in block.split("\n"):
            while len(line) > limit:
                lines.append(line[:limit])
                line = line[limit:]
            lines.append(line)
        current = None
        for line in lines:
            candidate = line if current is None else current + "\n" + line
            if len(candidate) > limit:
                blocks.append(current)
                current = line
            else:
                current = candidate
        if current is not None:
            blocks.append(current)
    pieces, current = [], None
    for block in blocks:
        candidate = block if current is None else current + "\n\n" + block
        if len(candidate) > limit and current is not None:
            pieces.append(current)
            current = block
        else:
            current = candidate
    if current:
        pieces.append(current)
    return pieces


def section_of(text, heading):
    """The lines from the one that starts with `heading` up to the next heading of the same or a higher level."""
    lines = text.split("\n")
    start = next((i for i, line in enumerate(lines) if line.startswith(heading)), None)
    if start is None:
        return None
    level = len(heading) - len(heading.lstrip("#"))
    end = len(lines)
    for i in range(start + 1, len(lines)):
        hashes = len(lines[i]) - len(lines[i].lstrip("#"))
        if 0 < hashes <= level and lines[i][hashes:hashes + 1] == " ":
            end = i
            break
    return "\n".join(lines[start:end]).strip("\n")


def required_texts(manifest, agent_type, root):
    """[(key, absolute path, label, pieces)] for this role; a file or section that does not exist is left out."""
    found = []
    for key in manifest.get("roles", {}).get(agent_type, []):
        spec = manifest["files"][key]
        raw = spec["path"]
        if raw.startswith("~") or os.path.isabs(raw):
            path = os.path.expanduser(raw)
        elif root:
            path = os.path.join(root, raw)
        else:
            continue
        try:
            with open(path) as handle:
                text = handle.read()
        except OSError:
            continue
        label = path
        if spec.get("section"):
            text = section_of(text, spec["section"])
            if not text:
                continue
            label = f"{spec.get('label') or spec['section'].strip()}, read from {path}"
        limit = min(PIECE_CHARS, SLOT_CHARS - HEADER_ROOM - len(label))  # a piece and its header fit one slot
        if limit < 1000:
            raise ValueError(f"the label of {key!r} leaves no room for its text in one hook output")
        found.append((key, path, label, split_pieces(text, limit)))
    return found


def too_large(texts):
    total = sum(len(piece) for _key, _path, _label, pieces in texts for piece in pieces)
    return total if total > TOTAL_CHARS else 0


def slots_for(texts):
    """Pack every piece, in order, into slots of at most SLOT_CHARS. Returns [[piece]]: a piece is a dict of its
    id, its file's key, the text sent (header and body), the body, and the body's hash."""
    slots, used = [], 0
    for key, _path, label, pieces in texts:
        for number, body in enumerate(pieces, 1):
            part = "" if len(pieces) == 1 else f", part {number} of {len(pieces)}"
            text = (f"{HEADER_START}{label}{part}. This is its text in full"
                    f"{'' if len(pieces) == 1 else ' across its parts'}; do not read the file for it again.]\n\n{body}")
            if not slots or used + len(text) + 2 > SLOT_CHARS:
                slots.append([])
                used = 0
            slots[-1].append({"id": f"{key}.part{number}", "key": key, "text": text, "body": body,
                              "hash": hashlib.sha1(body.encode("utf-8", "replace")).hexdigest()})
            used += len(text) + 2
    return slots


def marker_path(agent_id, piece):
    return os.path.join(agent_dir(agent_id), piece["id"])


def send(agent_id, agent_type, pieces, event, decision, epoch=None, **fields):
    """Print `pieces` as this hook's additionalContext, note the sending, and put it on record."""
    now = time.time()
    for piece in pieces:
        old = read_json(marker_path(agent_id, piece))
        again = (event == "PreToolUse" and old.get("via") == event and old.get("hash") == piece["hash"]
                 and old.get("epoch") == epoch)
        write_json(marker_path(agent_id, piece), {"at": now, "via": event, "hash": piece["hash"], "epoch": epoch,
                                                  "sends": int(old.get("sends") or 0) + 1 if again else 1})
    log("inject" if event == "SubagentStart" else "resupply", agent_type=agent_type, agent_id=agent_id,
        pieces=[piece["id"] for piece in pieces], chars=sum(len(piece["text"]) for piece in pieces), **fields)
    output = {"hookEventName": event, "additionalContext": "\n\n".join(piece["text"] for piece in pieces)}
    output.update(decision)
    print(json.dumps({"hookSpecificOutput": output}))


def cmd_inject(data, slot):
    if mode() == "off" or (data.get("hook_event_name") or "SubagentStart") != "SubagentStart":
        return
    agent_id = agent_of(data)
    if not agent_id:
        return
    manifest = load_manifest()
    agent_type = data.get("agent_type") or type_from(own_transcript(data, agent_id))
    if agent_type not in manifest.get("hook_roles", []):
        return
    root = root_for(data)
    texts = required_texts(manifest, agent_type, root)
    wanted = manifest.get("roles", {}).get(agent_type, [])
    if slot == 1 and len(texts) < len(wanted):
        log("no-file", agent_type=agent_type, agent_id=agent_id, repo=root, cwd=data.get("cwd"),
            project_dir=os.environ.get("CLAUDE_PROJECT_DIR"),
            missing=[k for k in wanted if k not in {t[0] for t in texts}])
    total = too_large(texts)
    if total:
        if slot == 1:
            log("error", what=f"required text for {agent_type} is {total} characters; the limit is {TOTAL_CHARS}. "
                              "Nothing is sent.", agent_id=agent_id, agent_type=agent_type)
        return
    slots = slots_for(texts)
    if slot == 1 and len(slots) > MAX_SLOTS:
        # Not lost: the gate hands the rest back at the agent's first gated call.
        log("overflow", slots=len(slots), start_entries=MAX_SLOTS, agent_id=agent_id, agent_type=agent_type)
    if slot > len(slots) or slot > MAX_SLOTS:
        return
    send(agent_id, agent_type, slots[slot - 1], "SubagentStart", {}, slot=slot, of=len(slots))


def fresh_scan():
    return {"v": 3, "offset": 0, "boundary": -1, "reads": {}, "pending": {}, "delivered": {}, "times": {}}


def epoch_of(stamp):
    """A transcript row's time ("2026-11-25T23:11:57.123Z") as seconds since the epoch; 0 when it has none."""
    text = str(stamp or "")
    try:
        whole = calendar.timegm(time.strptime(text[:19], "%Y-%m-%dT%H:%M:%S"))
    except ValueError:
        return 0.0
    digits = text[20:23] if text[19:20] == "." else ""
    return whole + (int(digits) / 1000.0 if digits.isdigit() else 0.0)


def read_is_current(path, reads):
    """True when `path` was Read in full since the last compaction and has not been written since that Read."""
    at = reads.get(path)
    if not at:
        return False
    try:
        return os.path.getmtime(path) < at + 0.001  # a row's time is cut to the millisecond
    except OSError:
        return False


def result_chars(block):
    content = block.get("content")
    if isinstance(content, str):
        return len(content)
    return sum(len(str(part.get("text") or "")) for part in content or [] if isinstance(part, dict))


def scan_transcript(agent_id, own, wanted_paths, pieces):
    """Advance over the transcript's new bytes. Returns the scan state:
      boundary   where the last compaction record ends (a byte offset), or -1 when there is none;
      reads      {path: when} for wanted files Read in full, successfully, since then;
      times      {tool_use id: when} for every such Read ever seen with a time on it. The transcript also
                 records what each API request carried, in rows with no time: a Read's result repeated there
                 (after a compaction too, when the harness carries it over) counts with its first time;
      delivered  {piece id: body hash} for pieces the harness recorded delivering since then."""
    state_path = os.path.join(agent_dir(agent_id), "scan.json")
    state = read_json(state_path)
    if state.get("v") != 3:
        state = fresh_scan()
    try:
        size = os.path.getsize(own)
    except OSError:
        size = 0
    if size < state["offset"]:
        state = fresh_scan()
    if size > state["offset"]:
        with open(own, "rb") as handle:
            handle.seek(state["offset"])
            position = state["offset"]
            for raw in handle:
                if not raw.endswith(b"\n"):
                    break  # a line still being written: pick it up next time
                position += len(raw)
                is_boundary = b'"compact_boundary"' in raw
                is_read = b'"name":"Read"' in raw
                is_delivery = b'"hook_additional_context"' in raw
                is_result = bool(state["pending"]) and b'"tool_result"' in raw and any(
                    use.encode() in raw for use in state["pending"])
                if not (is_boundary or is_read or is_delivery or is_result):
                    continue
                try:
                    row = json.loads(raw)
                except ValueError:
                    continue
                if not isinstance(row, dict):
                    continue
                if row.get("type") == "system" and row.get("subtype") == "compact_boundary":
                    state.update(boundary=position, reads={}, pending={}, delivered={})
                    continue
                if row.get("type") == "attachment":
                    attachment = row.get("attachment")
                    if isinstance(attachment, dict) and attachment.get("type") == "hook_additional_context":
                        content = attachment.get("content")
                        items = [content] if isinstance(content, str) else [
                            item for item in content or [] if isinstance(item, str)]
                        # One item is one hook entry's output. Ours begins with the header and is under the cap.
                        items = [item for item in items if item.startswith(HEADER_START) and len(item) <= HARNESS_CAP]
                        for piece in pieces:
                            if any(piece["body"] in item for item in items):
                                state["delivered"][piece["id"]] = piece["hash"]
                    continue
                message = row.get("message")
                content = message.get("content") if isinstance(message, dict) else None
                for block in content if isinstance(content, list) else []:
                    if not isinstance(block, dict):
                        continue
                    if block.get("type") == "tool_use" and block.get("name") == "Read":
                        inp = block.get("input") or {}
                        target = os.path.realpath(str(inp.get("file_path") or ""))
                        if target in wanted_paths and not inp.get("offset") and not inp.get("limit"):
                            state["pending"][str(block.get("id"))] = target
                    elif block.get("type") == "tool_result" and block.get("tool_use_id") in state["pending"]:
                        target = state["pending"].pop(block["tool_use_id"])
                        try:
                            floor = os.path.getsize(target) * READ_FLOOR
                        except OSError:
                            continue
                        if not block.get("is_error") and result_chars(block) >= floor:
                            use = str(block["tool_use_id"])
                            when = epoch_of(row.get("timestamp"))
                            if when:
                                state["times"][use] = when
                            when = when or state["times"].get(use, 0)
                            if when:  # a result with no time, never seen with one, says nothing about when
                                state["reads"][target] = max(state["reads"].get(target, 0), when)
            state["offset"] = position
        write_json(state_path, state)
    return state


def refusal(reason):
    return {"permissionDecision": "deny", "permissionDecisionReason": reason}


def cmd_gate(data, entry):
    current = mode()
    if current == "off":
        return
    agent_id = agent_of(data)
    if not agent_id:
        return
    manifest = load_manifest()
    own = None
    agent_type = data.get("agent_type")
    if not agent_type:
        own = own_transcript(data, agent_id)
        agent_type = type_from(own)
    if agent_type not in manifest.get("hook_roles", []):
        return
    texts = required_texts(manifest, agent_type, root_for(data))
    if not texts:
        return
    total = too_large(texts)
    if total:
        once(agent_id, "too-large", agent_type=agent_type, chars=total, limit=TOTAL_CHARS)
        return
    slots = slots_for(texts)
    paths = {key: os.path.realpath(path) for key, path, _label, _pieces in texts}
    if own is None:
        own = own_transcript(data, agent_id)
    state = None
    if own:
        state = scan_transcript(agent_id, own, set(paths.values()), [piece for slot in slots for piece in slot])
    else:
        once(agent_id, "no-transcript", agent_type=agent_type, transcript_path=data.get("transcript_path"))
    epoch = state["boundary"] if state else None
    now = time.time()
    # Entry n answers for slots n, n + GATE_ENTRIES, ...: which slot an entry sends never depends on what the
    # other entry has done, so it does not matter whether the harness runs them together or one after the other.
    to_send, waiting = [], False
    for index, slot in enumerate(slots):
        if entry > GATE_ENTRIES or index % GATE_ENTRIES != entry - 1:
            continue
        lacking = []
        for piece in slot:
            marker = read_json(marker_path(agent_id, piece))
            noted = marker.get("hash") == piece["hash"]
            if state is None:
                if not noted:  # no transcript to prove anything: the note of a sending stands in for it
                    lacking.append(piece)
                continue
            if read_is_current(paths[piece["key"]], state["reads"]) or state["delivered"].get(piece["id"]) == piece["hash"]:
                continue
            handed = noted and marker.get("via") == "PreToolUse" and marker.get("epoch") == epoch
            if handed and now - float(marker.get("at") or 0) < PENDING_SECONDS:
                waiting = True
            elif handed and int(marker.get("sends") or 0) >= MAX_SENDS:
                if not marker.get("gave_up"):
                    marker["gave_up"] = True
                    write_json(marker_path(agent_id, piece), marker)
                    log("unconfirmed", agent_id=agent_id, agent_type=agent_type, piece=piece["id"],
                        sends=marker.get("sends"), what="handed back but never seen in the transcript; the gate "
                        "has stopped handing it back and lets calls run until the next compaction")
            else:
                lacking.append(piece)
        if lacking:
            to_send.append(lacking)
    after = bool(state and state["boundary"] >= 0)
    if to_send:
        decision = {}
        if current == "enforce":
            decision = refusal(
                "Required context was not in your context" + (" since your last compaction" if after else "")
                + ". The harness has put it back beside this refusal"
                + ("" if len(to_send) == 1 else "; more of it follows on your next call")
                + ". Read it, then repeat this call. This is the required-context gate, a harness check; nothing "
                "is wrong with the call itself.")
        send(agent_id, agent_type, to_send[0], "PreToolUse", decision, epoch=epoch, tool=data.get("tool_name"),
             refused=current == "enforce", after_compaction=after, entry=entry, slots_left=len(to_send) - 1)
    elif waiting and current == "enforce":
        log("wait", agent_id=agent_id, agent_type=agent_type, tool=data.get("tool_name"), entry=entry)
        print(json.dumps({"hookSpecificOutput": dict(refusal(
            "Required context was handed back to you a moment ago, beside another call. Read it, then repeat "
            "this call. This is the required-context gate, a harness check; nothing is wrong with the call itself."),
            hookEventName="PreToolUse")}))


def main():
    try:
        command = sys.argv[1] if len(sys.argv) > 1 else ""
        data = json.load(sys.stdin)
        if not isinstance(data, dict):
            raise ValueError("the hook input is not a JSON object")
        if command == "inject":
            cmd_inject(data, int(sys.argv[2]))
        elif command == "gate":
            cmd_gate(data, int(sys.argv[2]) if len(sys.argv) > 2 else 1)
        else:
            log("error", what=f"unknown subcommand {command!r}")
    except Exception as error:  # never fail a tool call or a subagent start through this hook's own fault
        log("error", what=f"{type(error).__name__}: {error}", argv=sys.argv[1:])
    return 0


if __name__ == "__main__":
    sys.exit(main())
