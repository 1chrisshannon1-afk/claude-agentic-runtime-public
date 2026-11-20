"""Builders for reviewer-identity tests (OtherApp #nnnn + #nnnn).

Writes, under a temp `<home>/.claude`, the files the reviewer-identity verifier
reads: the agent meta, the agent transcript (real record shapes, see
`hooks/reviewer_identity.py`), and the budget-ledger rows. No test reads or
writes the real `~/.claude`.

`bound_reviewer` is the one-call form most tests want: a reviewer that was
dispatched with `key` in its brief, read something, and ended with a matching
`REVIEW-VERDICT` line (a text block for a Task reviewer, the `review_verdict`
field of a final `StructuredOutput` call for a workflow reviewer), with a fresh
`stops.jsonl` row. It returns the `--reviewer*` argv fragment and the env dict
that points a child process's HOME at the sandbox.
"""

from __future__ import annotations

import json
import os
import time
from datetime import datetime, timezone
from typing import Any, NamedTuple

OUTCOME_CLEAN = "clean"


class BoundReviewer(NamedTuple):
    argv: list[str]
    env: dict[str, str]
    agent_id: str
    tool_use_id: str
    agent_type: str
    transcript: str
    meta: str
    claude_dir: str
    run_id: str | None


def iso(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def user_prompt(text: str, agent_id: str, ts: float, **extra: Any) -> dict[str, Any]:
    rec: dict[str, Any] = {
        "type": "user",
        "agentId": agent_id,
        "isSidechain": True,
        "timestamp": iso(ts),
        "message": {"role": "user", "content": text},
    }
    rec.update(extra)
    return rec


def meta_user(text: str, agent_id: str, ts: float) -> dict[str, Any]:
    return user_prompt(text, agent_id, ts, isMeta=True)


def followup(text: str, agent_id: str, ts: float) -> dict[str, Any]:
    return meta_user("The coordinator sent a message while you were working:\n" + text, agent_id, ts)


def compact_summary(text: str, agent_id: str, ts: float) -> dict[str, Any]:
    return user_prompt(text, agent_id, ts, isCompactSummary=True)


def assistant_text(text: str, agent_id: str, ts: float) -> dict[str, Any]:
    return {
        "type": "assistant",
        "agentId": agent_id,
        "timestamp": iso(ts),
        "message": {"id": "msg_x", "role": "assistant", "content": [{"type": "text", "text": text}]},
    }


def assistant_tool_use(
    name: str, tool_input: dict[str, Any], agent_id: str, ts: float
) -> dict[str, Any]:
    return {
        "type": "assistant",
        "agentId": agent_id,
        "timestamp": iso(ts),
        "message": {
            "id": "msg_y",
            "role": "assistant",
            "content": [{"type": "tool_use", "id": "toolu_x", "name": name, "input": tool_input}],
        },
    }


def tool_result(text: str, agent_id: str, ts: float) -> dict[str, Any]:
    return {
        "type": "user",
        "agentId": agent_id,
        "timestamp": iso(ts),
        "message": {
            "role": "user",
            "content": [{"type": "tool_result", "tool_use_id": "toolu_x", "content": text}],
        },
    }


def blob(text: str, agent_id: str, ts: float) -> dict[str, Any]:
    return {
        "type": "api-request-blob",
        "agentId": agent_id,
        "timestamp": iso(ts),
        "message": {"role": "user", "content": [{"type": "text", "text": text}]},
    }


def attachment(agent_id: str, ts: float) -> dict[str, Any]:
    return {"type": "attachment", "agentId": agent_id, "timestamp": iso(ts), "attachment": {"type": "x"}}


def write_jsonl(path: str, records: list[dict[str, Any]]) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        for rec in records:
            fh.write(json.dumps(rec) + "\n")


def write_meta(path: str, agent_type: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump({"agentType": agent_type, "description": "fixture", "finished": True}, fh)


def append_row(path: str, row: dict[str, Any]) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(row) + "\n")


def add_stop(
    claude_dir: str,
    agent_id: str,
    agent_type: str,
    epoch: float,
    as_string: bool = False,
    transcript_path: str = "",
) -> None:
    append_row(
        os.path.join(claude_dir, ".agent_budget", "stops.jsonl"),
        {
            "kind": "stop",
            "agent_id": agent_id,
            "agent_type": agent_type,
            "agent_transcript_path": transcript_path,
            "stop_ts": iso(epoch),
            "stop_ts_epoch": str(epoch) if as_string else epoch,
        },
    )


def add_spend(
    claude_dir: str, agent_id: str, agent_type: str, epoch: float, reaped: bool = True
) -> None:
    append_row(
        os.path.join(claude_dir, ".agent_budget", "spend.jsonl"),
        {
            "ts": iso(epoch),
            "agent_type": agent_type,
            "agent_id": agent_id,
            "tool_use_id": None if reaped else "toolu_joined",
            "reaped": "stopped-unjoined" if reaped else None,
            "join_state": "no-claim" if reaped else "joined",
        },
    )


def verdict_line(key: str, outcome: str = OUTCOME_CLEAN) -> str:
    return f"REVIEW-VERDICT {key} {outcome}"


def transcript_dir(claude_dir: str, run_id: str | None, project: str = "proj", session: str = "sess") -> str:
    base = os.path.join(claude_dir, "projects", project, session, "subagents")
    return os.path.join(base, "workflows", run_id) if run_id else base


def bound_reviewer(
    home: Any,
    key: str | list[str],
    *,
    agent_type: str = "trust-architect",
    agent_id: str = "a1b2c3d4e5f600001",
    tool_use_id: str | None = None,
    workflow_run_id: str | None = None,
    outcome: str | dict[str, str] = OUTCOME_CLEAN,
    verdict: str | list[str] | None = "auto",
    stop: bool = True,
    now: float | None = None,
    brief_text: str | None = None,
    quote_key_first: bool = True,
    read_first: bool = True,
    stop_offset_s: float = -30.0,
    touch_mtime: bool = True,
) -> BoundReviewer:
    """Build a complete, accepted reviewer under `<home>/.claude`.

    `key` may be a list (one brief names every key, 2.9); `outcome` may be a dict
    mapping key to outcome. `verdict`: "auto" writes one matching line per key,
    None writes none, a str or list is used verbatim as the final lines.
    """
    keys = [key] if isinstance(key, str) else list(key)
    claude_dir = os.path.join(str(home), ".claude")
    t0 = time.time() if now is None else now
    outcomes = outcome if isinstance(outcome, dict) else {k: outcome for k in keys}
    brief = brief_text
    if brief is None:
        header = "[Workflow harness -- computed task] " if workflow_run_id else "Pre-commit review. "
        brief = header + "Review the pending change. Frozen key(s): " + " ".join(keys) + "\n"
        brief += "End with one line per key: REVIEW-VERDICT <key> clean|blockers=<n>"
    recs: list[dict[str, Any]] = [attachment(agent_id, t0 - 100), user_prompt(brief, agent_id, t0 - 99)]
    if quote_key_first:
        recs.append(assistant_text("Reviewing key " + ", ".join(keys), agent_id, t0 - 90))
    if read_first:
        recs.append(assistant_tool_use("Read", {"file_path": "/x/y.py"}, agent_id, t0 - 80))
        recs.append(tool_result("file body", agent_id, t0 - 79))
    lines: list[str]
    if verdict == "auto":
        lines = [verdict_line(k, outcomes[k]) for k in keys]
    elif verdict is None:
        lines = []
    elif isinstance(verdict, str):
        lines = [verdict]
    else:
        lines = list(verdict)
    if lines:
        if workflow_run_id:
            recs.append(
                assistant_tool_use(
                    "StructuredOutput",
                    {"verdict": "pass", "blockers": 0, "findings": [], "review_verdict": lines[-1]},
                    agent_id,
                    t0 - 60,
                )
            )
        else:
            recs.append(assistant_text("Findings: none.\n" + "\n".join(lines), agent_id, t0 - 60))
    tdir = transcript_dir(claude_dir, workflow_run_id)
    transcript = os.path.join(tdir, f"agent-{agent_id}.jsonl")
    meta = os.path.join(tdir, f"agent-{agent_id}.meta.json")
    write_jsonl(transcript, recs)
    write_meta(meta, agent_type)
    if touch_mtime:
        os.utime(transcript, (t0, t0))
    if stop:
        add_stop(claude_dir, agent_id, agent_type, t0 + stop_offset_s, transcript_path=transcript)
    tuid = workflow_run_id or tool_use_id or "toolu_fixture0001"
    argv = [
        "--reviewer",
        agent_type,
        "--reviewer-agent-id",
        agent_id,
        "--reviewer-tool-use-id",
        tuid,
    ]
    return BoundReviewer(
        argv, {"HOME": str(home)}, agent_id, tuid, agent_type, transcript, meta, claude_dir, workflow_run_id
    )
