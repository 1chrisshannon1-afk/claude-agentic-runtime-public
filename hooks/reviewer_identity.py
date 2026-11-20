"""Reviewer-identity verification shared by the recorder, the gate and the audit.

OtherApp #nnnn + #nnnn. The recorder (`record_review.py`), the pre-commit gate
(`precommit_review_gate.py`) and the audit (`audit_review_attribution.py`) all
import THIS module so the three cannot diverge on what a verified reviewer is.

STANDARD LIBRARY ONLY, on purpose. This module sits on the per-commit gate
path; importing `agent_telemetry` (which pulls churn_report, cycle_budget and
ccdash) here would drag all of that onto every commit. The two-shape transcript
glob is therefore COPIED from `agent_telemetry.transcript_path_for` /
`iter_meta_paths`, not imported. The only imports of sibling modules are LAZY
and inside `required_reviewer_types` (which needs the trust-surface lookup and
the tier rule).

WHAT IS CHECKED (`verify_reviewer`), in order; any failure is a refusal:

1. SHAPE      the agent id, the optional workflow runId and the key are the
              right shape (the id is used in a glob, so it is validated first).
2. TYPE       the transcript's sibling meta `agentType` (never the journal
              label) equals the declared `--reviewer` and is in the set the
              change requires (`required_reviewer_types`).
3. TRANSCRIPT the reviewer's transcript is located (flat or workflow layout)
              and every record's `agentId` equals the cited id.
4. BINDING    the exact digest key appears in BRIEF TEXT (the dispatch prompt
              or a prefixed SendMessage follow-up; `brief_records`) AND the
              reviewer wrote `REVIEW-VERDICT <key> <outcome>` for that key after
              reading something (`verdict_for`). A key the reviewer printed
              itself (a `--print-key` it ran after edits) lives in a
              `tool_result`, a notification, an event or a compaction summary,
              none of which is brief text, so it never binds.
5. CORROBORATION a `stops.jsonl` row, else a `spend.jsonl` row, else a live
              transcript mtime, each fresh against the record time.

A meta file alone never satisfies anything. Any exception or unreadable source
returns `Verdict(ok=False, ...)`: there is no path that returns `ok=True` from
an exception.

HONEST LIMIT: the binding ties a record to what a reviewer-typed agent SAID
about this exact key. It does not stop a same-uid process that forges a stops
row, a meta and a transcript consistent with the key (plan section 3, strict
xfail test T22), and it does not stop a reviewer that lies.

MODES: `off | warn | enforce`, resolved from dated constants and an INJECTED
clock (never an environment variable). All the constants are `None` until the
activation commit, which means mode `off`, today's behavior.
"""

from __future__ import annotations

import glob
import json
import os
import re
import time
from datetime import datetime, timezone
from typing import NamedTuple

# ---------------------------------------------------------------------------
# Modes and the injectable clock
# ---------------------------------------------------------------------------

MODE_OFF = "off"
MODE_WARN = "warn"
MODE_ENFORCE = "enforce"
IDENTITY_MODES = (MODE_OFF, MODE_WARN, MODE_ENFORCE)

# ISO-8601 UTC strings, or None. ALL None means mode `off`. The activation
# commit sets WARN_FROM (its land date), ENFORCE_FROM (= WARN_FROM + 7 days) and
# PAUSE_HARD_STOP = LEGACY_ROWS_UNTIL (= ENFORCE_FROM + 14 days). Rolling back is
# one constant.
WARN_FROM: str | None = None
ENFORCE_FROM: str | None = None
PAUSE_HARD_STOP: str | None = None
LEGACY_ROWS_UNTIL: str | None = None

# Monkeypatch targets for IN-PROCESS tests that call `rr.main(...)` without the
# new keyword arguments. A child process cannot see them, which is why
# subprocess test sites are migrated, not pinned (plan 2.10a).
_clock = time.time
_MODE_OVERRIDE: str | None = None


def parse_iso(value: str) -> float:
    """ISO-8601 (a trailing `Z` means UTC; a naive value is read as UTC) to an
    epoch float. Raises ValueError on a malformed value."""
    text = value.strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.timestamp()


def now_epoch(now: float | None = None) -> float:
    """The injected `now` when given, else the module clock."""
    return float(now) if now is not None else float(_clock())


def _constant_epoch(value: str | None) -> float | None:
    return None if value is None else parse_iso(value)


def resolve_mode(now: float | None = None, override: str | None = None) -> str:
    """`off | warn | enforce` for `now`. `override` (a function argument) beats
    the `_MODE_OVERRIDE` monkeypatch target, which beats the dated constants.
    Raises ValueError on an unknown override or an unparsable constant; callers
    use `safe_mode`, which turns any raise into `enforce` (fail closed)."""
    forced = override if override is not None else _MODE_OVERRIDE
    if forced is not None:
        if forced not in IDENTITY_MODES:
            raise ValueError(f"unknown identity mode {forced!r}")
        return forced
    warn_at = _constant_epoch(WARN_FROM)
    enforce_at = _constant_epoch(ENFORCE_FROM)
    if warn_at is None and enforce_at is None:
        return MODE_OFF
    current = now_epoch(now)
    if enforce_at is not None and current >= enforce_at:
        return MODE_ENFORCE
    if warn_at is not None and current >= warn_at:
        return MODE_WARN
    return MODE_OFF


def safe_mode(now: float | None = None, override: str | None = None) -> str:
    """`resolve_mode`, except that ANY exception resolves to `enforce`."""
    try:
        return resolve_mode(now, override)
    except Exception:
        return MODE_ENFORCE


# ---------------------------------------------------------------------------
# Reasons and the verdict type
# ---------------------------------------------------------------------------

REASON_IDENTITY_MISSING = "identity-missing"
REASON_BAD_ID_SHAPE = "bad-id-shape"
REASON_BAD_KEY_SHAPE = "bad-key-shape"
REASON_TYPE_MISMATCH = "reviewer-type-mismatch"
REASON_TYPE_NOT_ALLOWED = "reviewer-type-not-allowed"
REASON_META_MISSING = "meta-missing"
REASON_META_UNREADABLE = "meta-unreadable"
REASON_TRANSCRIPT_NOT_FOUND = "transcript-not-found"
REASON_WORKFLOW_RUNID_MISSING = "workflow-runid-missing"
REASON_WORKFLOW_TRANSCRIPT_NOT_FOUND = "workflow-transcript-not-found"
REASON_TRANSCRIPT_UNREADABLE = "transcript-unreadable"
REASON_TRANSCRIPT_TOO_LARGE = "transcript-too-large"
REASON_TRANSCRIPT_AGENT_MISMATCH = "transcript-agent-mismatch"
REASON_BRIEF_KEY_MISSING = "brief-key-missing"
REASON_BRIEF_LOST = "brief-lost-to-compaction"
REASON_VERDICT_IN_BRIEF = "verdict-in-brief"
REASON_VERDICT_MISSING = "verdict-missing"
REASON_VERDICT_MISMATCH = "verdict-mismatch"
REASON_NO_CORROBORATION = "no-corroboration"
REASON_STALE_REVIEWER = "stale-reviewer"
REASON_VERIFIER_ERROR = "verifier-error"

ALL_REASONS = (
    REASON_IDENTITY_MISSING,
    REASON_BAD_ID_SHAPE,
    REASON_BAD_KEY_SHAPE,
    REASON_TYPE_MISMATCH,
    REASON_TYPE_NOT_ALLOWED,
    REASON_META_MISSING,
    REASON_META_UNREADABLE,
    REASON_TRANSCRIPT_NOT_FOUND,
    REASON_WORKFLOW_RUNID_MISSING,
    REASON_WORKFLOW_TRANSCRIPT_NOT_FOUND,
    REASON_TRANSCRIPT_UNREADABLE,
    REASON_TRANSCRIPT_TOO_LARGE,
    REASON_TRANSCRIPT_AGENT_MISMATCH,
    REASON_BRIEF_KEY_MISSING,
    REASON_BRIEF_LOST,
    REASON_VERDICT_IN_BRIEF,
    REASON_VERDICT_MISSING,
    REASON_VERDICT_MISMATCH,
    REASON_NO_CORROBORATION,
    REASON_STALE_REVIEWER,
    REASON_VERIFIER_ERROR,
)

EVIDENCE_STOP = "stop"
EVIDENCE_SPEND = "spend"
EVIDENCE_LIVE = "live"


class Verdict(NamedTuple):
    """Outcome of `verify_reviewer`. `evidence` is stop|spend|live when ok."""

    ok: bool
    evidence: str
    reason_code: str
    reason: str


def _refuse(code: str, reason: str) -> Verdict:
    return Verdict(False, "", code, reason)


# ---------------------------------------------------------------------------
# Reviewer types
# ---------------------------------------------------------------------------

REVIEWER_AGENT_TYPES = frozenset({"code-reviewer", "code-reviewer-standard", "trust-architect"})
# Reviewer types NOT owed a high-tier change (moved from audit_review_attribution).
LOWER_TIER_REVIEWER_TYPES = frozenset({"code-reviewer-standard"})

_UNSET: object = object()


def required_reviewer_types(
    paths: list[str] | None,
    tier: str | None,
    *,
    repo_root: str | None = None,
    trust_surface: object = _UNSET,
) -> frozenset[str]:
    """The agent types whose clean review satisfies the reviewer of record.

    Mirrors `review_risk_tier.reviewer_of_record` and does not restate its rule:
    trust-surface paths need `trust-architect`; everything else (including a
    trust surface that could not be determined) takes `code-reviewer` or
    `trust-architect`; `code-reviewer-standard` is added exactly when
    `reviewer_of_record(MODERATE, False)` names it for a moderate-tier change
    (it is ON HOLD unless CSA_MODERATE_SEAT_LIVE=1). A high tier never accepts
    it. `trust_surface` may be passed (True/False/None); when omitted it is
    looked up from `paths` and `repo_root`.
    """
    import review_risk_tier as rrt  # noqa: PLC0415 (lazy, keeps this module standard-library only)

    if trust_surface is _UNSET:
        trust_surface = None
        if paths and repo_root:
            import precommit_review_gate as prg  # noqa: PLC0415

            try:
                trust_surface = prg.trust_surface_status(list(paths), repo_root)
            except Exception:
                trust_surface = None
    if trust_surface is True:
        return frozenset({rrt.REVIEWER_TRUST})
    allowed = {rrt.REVIEWER_HIGH, rrt.REVIEWER_TRUST}
    if tier == rrt.MODERATE and rrt.reviewer_of_record(rrt.MODERATE, False) == rrt.REVIEWER_STANDARD:
        allowed.add(rrt.REVIEWER_STANDARD)
    return frozenset(allowed)


# ---------------------------------------------------------------------------
# Shapes
# ---------------------------------------------------------------------------

_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,79}$")
_KEY_RE = re.compile(r"^(precommit:[0-9a-f]{16}|sha:[0-9a-f]{40}|[0-9a-f]{40})$")
TRANSCRIPT_SCAN_CAP_BYTES = 128 * 1024 * 1024
FRESHNESS_WINDOW_S = 86400
FUTURE_SKEW_S = 120
LIVE_MTIME_WINDOW_S = 120
LEDGER_TAIL_LINES = 20000

_VERDICT_LINE_FMT = r"^REVIEW-VERDICT {key} (?P<outcome>clean|blockers=[1-9][0-9]*)[ \t]*$"
_VERDICT_ANY_RE = re.compile(
    r"^REVIEW-VERDICT (?P<key>\S+) (?P<outcome>clean|blockers=[1-9][0-9]*)[ \t]*$", re.MULTILINE
)
_VERDICT_VALUE_RE = re.compile(r"REVIEW-VERDICT (?P<key>\S+) (?P<outcome>clean|blockers=[1-9][0-9]*)")

STRUCTURED_OUTPUT_TOOL = "StructuredOutput"
REVIEW_VERDICT_FIELD = "review_verdict"
WORKFLOW_PATH_MARKER = "/subagents/workflows/"

# Brief text kind (ii): a SendMessage follow-up lands as an `isMeta` user string
# starting with one of these. A shape not observed is NOT accepted (fails safe).
_FOLLOWUP_PREFIXES = ("The coordinator sent a message while you were working:",)
# Never brief text, even as the first non-meta string record.
_NOT_BRIEF_PREFIXES = ("[SYSTEM NOTIFICATION", "<task-notification", "<event", "<system-reminder")


def key_shape_ok(key: str | None) -> bool:
    return bool(key) and _KEY_RE.match(key or "") is not None


def id_shape_ok(value: str | None) -> bool:
    return bool(value) and _ID_RE.match(value or "") is not None


def key_in_text(key: str, text: str) -> bool:
    """Whole-token match: the characters on both sides of `key` are not
    `[0-9a-f:]`, so a key that is a prefix of a longer digest, or a bare 40-hex
    inside `sha:<40hex>`, never matches."""
    return re.search(r"(?<![0-9a-f:])" + re.escape(key) + r"(?![0-9a-f:])", text) is not None


def _verdict_line_re(key: str) -> re.Pattern[str]:
    return re.compile(_VERDICT_LINE_FMT.format(key=re.escape(key)), re.MULTILINE)


# ---------------------------------------------------------------------------
# Transcript scan
# ---------------------------------------------------------------------------


class TranscriptError(Exception):
    """A transcript could not be scanned. `.code` is the REASON_* constant."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class VerdictLine(NamedTuple):
    pos: tuple[int, int]  # (record index, block index)
    key: str
    outcome: str
    channel: str  # "T" text block or "S" StructuredOutput
    raw: str


class BriefRecord(NamedTuple):
    index: int
    kind: str  # "prompt" or "followup"
    text: str


class Scan(NamedTuple):
    briefs: list[BriefRecord]
    compact_seen: bool
    first_assistant: int | None
    tool_uses: list[tuple[tuple[int, int], str]]
    verdicts: list[VerdictLine]
    agent_mismatch: str | None
    last_ts: float | None


def _record_ts(record: dict) -> float | None:
    raw = record.get("timestamp")
    if not isinstance(raw, str):
        return None
    try:
        return parse_iso(raw)
    except Exception:
        return None


def _assistant_blocks(record: dict) -> list[dict]:
    message = record.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    if isinstance(content, list):
        return [b for b in content if isinstance(b, dict)]
    return []


def scan_transcript(path: str, agent_id: str | None = None, *, workflow: bool = False) -> Scan:
    """One streaming pass over a transcript. Raises TranscriptError."""
    try:
        size = os.path.getsize(path)
    except OSError as exc:
        raise TranscriptError(REASON_TRANSCRIPT_UNREADABLE, f"cannot stat {path}: {exc}") from exc
    if size > TRANSCRIPT_SCAN_CAP_BYTES:
        raise TranscriptError(
            REASON_TRANSCRIPT_TOO_LARGE,
            f"transcript is {size} bytes, over the {TRANSCRIPT_SCAN_CAP_BYTES} byte scan cap",
        )
    briefs: list[BriefRecord] = []
    compact_seen = False
    prompt_found = False
    first_assistant: int | None = None
    tool_uses: list[tuple[tuple[int, int], str]] = []
    verdicts: list[VerdictLine] = []
    mismatch: str | None = None
    last_ts: float | None = None
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            for index, line in enumerate(fh):
                line = line.strip()
                if not line:
                    continue
                try:
                    record = json.loads(line)
                except ValueError:
                    continue  # a torn last line is not an error
                if not isinstance(record, dict):
                    continue
                rid = record.get("agentId")
                if agent_id and isinstance(rid, str) and rid != agent_id and mismatch is None:
                    mismatch = rid
                ts = _record_ts(record)
                if ts is not None:
                    last_ts = ts
                rtype = record.get("type")
                if record.get("isCompactSummary"):
                    compact_seen = True
                    continue
                if rtype == "user":
                    message = record.get("message")
                    content = message.get("content") if isinstance(message, dict) else None
                    if not isinstance(content, str):
                        continue  # a block list (every tool_result) is never brief text
                    if record.get("isMeta"):
                        if content.startswith(_FOLLOWUP_PREFIXES):
                            briefs.append(BriefRecord(index, "followup", content))
                    elif not prompt_found:
                        # Positional: ONLY the first non-meta string record can
                        # be the dispatch prompt, whatever it starts with.
                        prompt_found = True
                        if not content.startswith(_NOT_BRIEF_PREFIXES):
                            briefs.append(BriefRecord(index, "prompt", content))
                    continue
                if rtype != "assistant":
                    continue
                if first_assistant is None:
                    first_assistant = index
                for bidx, block in enumerate(_assistant_blocks(record)):
                    btype = block.get("type")
                    if btype == "tool_use":
                        name = block.get("name")
                        tool_uses.append(((index, bidx), name if isinstance(name, str) else ""))
                        if workflow and name == STRUCTURED_OUTPUT_TOOL:
                            tool_input = block.get("input")
                            value = (
                                tool_input.get(REVIEW_VERDICT_FIELD)
                                if isinstance(tool_input, dict)
                                else None
                            )
                            if isinstance(value, str):
                                m = _VERDICT_VALUE_RE.fullmatch(value.rstrip())
                                if m:
                                    verdicts.append(
                                        VerdictLine(
                                            (index, bidx), m["key"], m["outcome"], "S", value.rstrip()
                                        )
                                    )
                    elif btype == "text":
                        text = block.get("text")
                        if isinstance(text, str) and "REVIEW-VERDICT" in text:
                            for m in _VERDICT_ANY_RE.finditer(text):
                                verdicts.append(
                                    VerdictLine((index, bidx), m["key"], m["outcome"], "T", m.group(0).strip())
                                )
    except OSError as exc:
        raise TranscriptError(REASON_TRANSCRIPT_UNREADABLE, f"cannot read {path}: {exc}") from exc
    return Scan(briefs, compact_seen, first_assistant, tool_uses, verdicts, mismatch, last_ts)


def brief_records(path: str, agent_id: str | None = None) -> list[BriefRecord]:
    """The records of a transcript that count as brief text (plan 2.1a): the
    dispatch prompt (the FIRST non-meta, non-compact user STRING record) and
    `isMeta` follow-ups starting with a `_FOLLOWUP_PREFIXES` entry. Nothing else:
    not a tool_result, notification, event, system-reminder, compaction summary,
    request blob or attachment."""
    return scan_transcript(path, agent_id).briefs


class VerdictResult(NamedTuple):
    outcome: str | None  # the newest valid outcome for the key, or None
    raw: str
    reason_code: str  # "" when outcome is not None


def verdict_for(scan: Scan, key: str, brief_index: int) -> VerdictResult:
    """The newest `REVIEW-VERDICT <key> ...` line that satisfies plan 2.1b:
    (a) after the brief record carrying the key, (b) after an assistant
    `tool_use` whose name is not StructuredOutput, (c) not in the first
    assistant record. The newest such line across both channels wins."""
    valid: list[VerdictLine] = []
    for v in scan.verdicts:
        if v.key != key:
            continue
        if v.pos[0] <= brief_index:
            continue
        if scan.first_assistant is not None and v.pos[0] == scan.first_assistant:
            continue
        if not any(pos < v.pos and name != STRUCTURED_OUTPUT_TOOL for pos, name in scan.tool_uses):
            continue
        valid.append(v)
    if not valid:
        return VerdictResult(None, "", REASON_VERDICT_MISSING)
    # Lines in one text block share a position; the later line wins (stable tiebreak).
    newest = max(enumerate(valid), key=lambda iv: (iv[1].pos, iv[0]))[1]
    return VerdictResult(newest.outcome, newest.raw, "")


# ---------------------------------------------------------------------------
# Locating transcripts
# ---------------------------------------------------------------------------


class Located(NamedTuple):
    path: str
    meta_path: str
    workflow: bool


def locate_transcript(claude_dir: str, agent_id: str, run_id: str | None) -> Located | Verdict:
    """The transcript for `agent_id`, in the flat layout
    (`projects/*/*/subagents/agent-<id>.jsonl`) or, when `run_id` starts with
    `wf_`, the workflow layout (`.../subagents/workflows/<runId>/agent-<id>.jsonl`).
    Returns a refusing Verdict when it cannot be found. The glob is by specific
    filename only; both ids are shape-checked before this is called."""
    root = os.path.join(claude_dir, "projects")
    wf_run = run_id if run_id and run_id.startswith("wf_") else None
    if wf_run:
        hits = sorted(
            glob.glob(os.path.join(root, "*", "*", "subagents", "workflows", wf_run, f"agent-{agent_id}.jsonl"))
        )
        if hits:
            return Located(hits[0], hits[0][: -len(".jsonl")] + ".meta.json", True)
        return _refuse(
            REASON_WORKFLOW_TRANSCRIPT_NOT_FOUND,
            f"no workflow transcript for agent {agent_id} under run {wf_run}",
        )
    flat = sorted(glob.glob(os.path.join(root, "*", "*", "subagents", f"agent-{agent_id}.jsonl")))
    if flat:
        return Located(flat[0], flat[0][: -len(".jsonl")] + ".meta.json", False)
    nested = sorted(
        glob.glob(os.path.join(root, "*", "*", "subagents", "workflows", "*", f"agent-{agent_id}.jsonl"))
    )
    if nested:
        return _refuse(
            REASON_WORKFLOW_RUNID_MISSING,
            f"agent {agent_id} is a workflow reviewer: pass --reviewer-tool-use-id <runId> "
            "(the runId starts with wf_)",
        )
    return _refuse(REASON_TRANSCRIPT_NOT_FOUND, f"no transcript found for agent {agent_id}")


def read_meta_type(meta_path: str) -> str | Verdict:
    """The meta file's `agentType`, or a refusing Verdict."""
    if not os.path.exists(meta_path):
        return _refuse(REASON_META_MISSING, f"no meta file for the reviewer ({os.path.basename(meta_path)})")
    try:
        with open(meta_path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError) as exc:
        return _refuse(REASON_META_UNREADABLE, f"cannot read the reviewer meta: {exc}")
    agent_type = data.get("agentType") if isinstance(data, dict) else None
    if not isinstance(agent_type, str) or not agent_type:
        return _refuse(REASON_META_UNREADABLE, "the reviewer meta carries no agentType")
    return agent_type


# ---------------------------------------------------------------------------
# Budget ledgers (corroboration)
# ---------------------------------------------------------------------------


class SourceError(Exception):
    """A corroboration source exists but cannot be read (fail closed)."""


def _tail_rows(path: str, n: int = LEDGER_TAIL_LINES) -> list[dict]:
    """The last `n` JSON rows of a JSONL file. An ABSENT file is no rows; any
    other read problem raises SourceError."""
    try:
        with open(path, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            window = min(size, 64 * 1024 * 1024)
            fh.seek(size - window)
            blob = fh.read()
    except FileNotFoundError:
        return []
    except OSError as exc:
        raise SourceError(f"cannot read {path}: {exc}") from exc
    lines = blob.splitlines()
    if window < size and lines:
        lines = lines[1:]  # the first line of a mid-file window may be torn
    rows: list[dict] = []
    for raw in lines[-n:]:
        try:
            row = json.loads(raw)
        except ValueError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def tail_rows(path: str, n: int = LEDGER_TAIL_LINES) -> list[dict]:
    """Public read of the last `n` JSON rows of a JSONL file (the audit script's
    reader for the enforcement log). An absent file is no rows; any other read
    problem raises `SourceError`."""
    return _tail_rows(path, n)


def _fresh(stop_epoch: float, record_epoch: float) -> bool:
    return stop_epoch <= record_epoch + FUTURE_SKEW_S and record_epoch - stop_epoch <= FRESHNESS_WINDOW_S


def _corroborate(
    claude_dir: str,
    agent_id: str,
    agent_type: str,
    record_epoch: float,
    transcript_path: str,
    transcript_last_ts: float | None,
) -> tuple[str, str]:
    """(evidence, "") on success or ("", reason_code) on failure."""
    budget = os.path.join(claude_dir, ".agent_budget")
    saw_stale = False
    for row in _tail_rows(os.path.join(budget, "stops.jsonl")):
        if row.get("kind") != "stop" or row.get("agent_id") != agent_id:
            continue
        if row.get("agent_type") != agent_type:
            continue
        try:
            stop = float(row.get("stop_ts_epoch"))
        except (TypeError, ValueError):
            continue
        if _fresh(stop, record_epoch):
            return EVIDENCE_STOP, ""
        saw_stale = True
    for row in _tail_rows(os.path.join(budget, "spend.jsonl")):
        if row.get("agent_id") != agent_id or row.get("agent_type") != agent_type:
            continue
        if row.get("reaped") == "stopped-unjoined":
            try:
                when: float | None = parse_iso(str(row.get("ts")))
            except Exception:
                when = None
        else:
            when = transcript_last_ts  # a joined row's ts is the DISPATCH time
        if when is None:
            continue
        if _fresh(when, record_epoch):
            return EVIDENCE_SPEND, ""
        saw_stale = True
    try:
        mtime = os.path.getmtime(transcript_path)
    except OSError as exc:
        raise SourceError(f"cannot stat the transcript: {exc}") from exc
    if abs(record_epoch - mtime) <= LIVE_MTIME_WINDOW_S:
        return EVIDENCE_LIVE, ""
    return "", REASON_STALE_REVIEWER if saw_stale else REASON_NO_CORROBORATION


# ---------------------------------------------------------------------------
# The verifier
# ---------------------------------------------------------------------------


def verify_reviewer(
    *,
    declared_type: str | None,
    agent_id: str | None,
    tool_use_id: str | None,
    outcome: str,
    key: str | None,
    record_epoch: float,
    allowed_types: frozenset[str] | set[str],
    claude_dir: str,
) -> Verdict:
    """Verify that `agent_id` is a real reviewer of the required type that was
    bound to `key` and said `outcome` about it. Never raises; any exception or
    unreadable source is a refusal. `outcome` is `clean` or `blockers=<n>`."""
    try:
        return _verify(
            declared_type, agent_id, tool_use_id, outcome, key, record_epoch, allowed_types, claude_dir
        )
    except TranscriptError as exc:
        return _refuse(exc.code, str(exc))
    except SourceError as exc:
        return _refuse(REASON_VERIFIER_ERROR, f"a corroboration source is unreadable: {exc}")
    except Exception as exc:
        return _refuse(REASON_VERIFIER_ERROR, f"{type(exc).__name__}: {exc}")


def _verify(
    declared_type: str | None,
    agent_id: str | None,
    tool_use_id: str | None,
    outcome: str,
    key: str | None,
    record_epoch: float,
    allowed_types: frozenset[str] | set[str],
    claude_dir: str,
) -> Verdict:
    if not agent_id or not tool_use_id:
        return _refuse(REASON_IDENTITY_MISSING, "no reviewer agent id / tool_use id was supplied")
    if not id_shape_ok(agent_id) or not id_shape_ok(tool_use_id):
        return _refuse(REASON_BAD_ID_SHAPE, "the reviewer agent id or tool_use id has an unusable shape")
    if key is None or not key_shape_ok(key):
        return _refuse(REASON_BAD_KEY_SHAPE, f"the digest key {key!r} has an unusable shape")
    located = locate_transcript(claude_dir, agent_id, tool_use_id)
    if isinstance(located, Verdict):
        return located
    meta_type = read_meta_type(located.meta_path)
    if isinstance(meta_type, Verdict):
        return meta_type
    if declared_type != meta_type:
        return _refuse(
            REASON_TYPE_MISMATCH,
            f"declared reviewer type {declared_type!r} differs from the agent's recorded type {meta_type!r}",
        )
    if meta_type not in allowed_types:
        return _refuse(
            REASON_TYPE_NOT_ALLOWED,
            f"{meta_type!r} is not an accepted reviewer for this change "
            f"(accepted: {', '.join(sorted(allowed_types))})",
        )
    scan = scan_transcript(located.path, agent_id, workflow=located.workflow)
    if scan.agent_mismatch is not None:
        return _refuse(
            REASON_TRANSCRIPT_AGENT_MISMATCH,
            f"a transcript record carries agentId {scan.agent_mismatch}, not the cited {agent_id}",
        )
    carrying = [b for b in scan.briefs if key_in_text(key, b.text)]
    if not carrying:
        has_prompt = any(b.kind == "prompt" for b in scan.briefs)
        if scan.compact_seen and not has_prompt:
            return _refuse(REASON_BRIEF_LOST, "the dispatch brief is not in the transcript (lost to compaction)")
        return _refuse(
            REASON_BRIEF_KEY_MISSING,
            "no frozen key in the dispatch brief: the exact key must be in the brief text the "
            "reviewer was dispatched (or messaged) with",
        )
    line_re = _verdict_line_re(key)
    if any(line_re.search(b.text) for b in scan.briefs):
        return _refuse(REASON_VERDICT_IN_BRIEF, "the dispatch brief itself carries a REVIEW-VERDICT line for this key")
    result = verdict_for(scan, key, min(b.index for b in carrying))
    if result.outcome is None:
        extra = (
            " (a workflow reviewer's verdict must be the review_verdict field of its StructuredOutput call)"
            if located.workflow
            else ""
        )
        return _refuse(
            REASON_VERDICT_MISSING,
            f"the reviewer never wrote `REVIEW-VERDICT {key} {outcome}` after reading something{extra}",
        )
    if result.outcome != outcome:
        return _refuse(
            REASON_VERDICT_MISMATCH,
            f"the reviewer's verdict is `{result.raw}`, which is not the `{outcome}` being recorded",
        )
    evidence, code = _corroborate(
        claude_dir, agent_id, meta_type, record_epoch, located.path, scan.last_ts
    )
    if not evidence:
        return _refuse(
            code,
            "the reviewer has no fresh stop or spend record and is not a live reviewer"
            if code == REASON_NO_CORROBORATION
            else "the reviewer's stop record is older than 24 hours (or after the record time)",
        )
    return Verdict(True, evidence, "", "")


# ---------------------------------------------------------------------------
# --list-reviewers
# ---------------------------------------------------------------------------


class ReviewerListing(NamedTuple):
    agent_id: str
    agent_type: str
    age_s: int
    run_id: str
    quotes_key: bool | None


def list_reviewers(
    claude_dir: str, now: float, key: str | None = None, limit: int = 40
) -> list[ReviewerListing]:
    """Reviewer-typed agents that stopped in the last 24 hours (newest first).
    With `key`, `quotes_key` says whether the agent's BRIEF TEXT names it.
    Read-only; raises SourceError on an unreadable ledger."""
    rows = _tail_rows(os.path.join(claude_dir, ".agent_budget", "stops.jsonl"))
    out: list[ReviewerListing] = []
    seen: set[str] = set()
    for row in reversed(rows):
        agent_id = row.get("agent_id")
        agent_type = row.get("agent_type")
        if not isinstance(agent_id, str) or agent_type not in REVIEWER_AGENT_TYPES or agent_id in seen:
            continue
        try:
            stop = float(row.get("stop_ts_epoch"))
        except (TypeError, ValueError):
            continue
        if now - stop > FRESHNESS_WINDOW_S:
            continue
        seen.add(agent_id)
        path = row.get("agent_transcript_path")
        run_id = ""
        quotes: bool | None = None
        if isinstance(path, str):
            m = re.search(r"/workflows/(wf_[^/]+)/", path)
            run_id = m.group(1) if m else ""
            if key and id_shape_ok(agent_id):
                try:
                    quotes = any(
                        key_in_text(key, b.text)
                        for b in scan_transcript(path, agent_id, workflow=bool(run_id)).briefs
                    )
                except (TranscriptError, OSError):
                    quotes = None
        out.append(ReviewerListing(agent_id, str(agent_type), int(now - stop), run_id, quotes))
        if len(out) >= limit:
            break
    return out


# ---------------------------------------------------------------------------
# Ledger-row accessor (the gate and the audit)
# ---------------------------------------------------------------------------


class RowFields(NamedTuple):
    reviewer: str | None
    reviewer_type: str | None
    bind: bool
    idv: str | None
    paused: bool
    ts: float | None


def parse_row_fields(line: str | None) -> RowFields:
    """The identity-related fields of ONE ledger line (last token wins, like the
    ledger's own parser). Never raises."""
    reviewer: str | None = None
    idv: str | None = None
    bind = False
    paused = False
    ts: float | None = None
    try:
        for token in (line or "").split():
            if token.startswith("reviewer="):
                reviewer = token[len("reviewer="):] or None
            elif token.startswith("bind="):
                bind = token == "bind=1"
            elif token.startswith("idv="):
                idv = token[len("idv="):] or None
            elif token.startswith("paused="):
                paused = token == "paused=1"
            elif token.startswith("ts="):
                try:
                    ts = parse_iso(token[len("ts="):])
                except Exception:
                    ts = None
    except Exception:
        pass
    rtype = reviewer.split("#", 1)[0] if reviewer else None
    return RowFields(reviewer, rtype or None, bind, idv, paused, ts)


# ---------------------------------------------------------------------------
# The pause file
# ---------------------------------------------------------------------------

PAUSE_MAX_S = 72 * 3600
PAUSE_FUTURE_MTIME_S = 60


class PauseStatus(NamedTuple):
    honored: bool
    expiry: str
    reason: str  # why it is ignored, or "" when honored (or "absent")


def pause_path(review_state_dir: str) -> str:
    return os.path.join(review_state_dir, "identity_verify_pause")


def pause_status(review_state_dir: str, now: float) -> PauseStatus:
    """Whether the operator pause file is honored at `now`. Honored only if it
    parses, `now < expiry <= now + 72h`, `expiry <= mtime + 72h`,
    `mtime <= now + 60s` and `now < PAUSE_HARD_STOP`. Never raises; an absent file
    is `PauseStatus(False, "", "absent")`."""
    path = pause_path(review_state_dir)
    try:
        if not os.path.exists(path):
            return PauseStatus(False, "", "absent")
        with open(path, encoding="utf-8") as fh:
            text = fh.read().strip()
        mtime = os.path.getmtime(path)
        expiry = parse_iso(text.splitlines()[0] if text else "")
    except Exception as exc:
        return PauseStatus(False, "", f"unreadable or malformed ({type(exc).__name__})")
    try:
        hard_stop = _constant_epoch(PAUSE_HARD_STOP)
    except Exception:
        return PauseStatus(False, text, "PAUSE_HARD_STOP is unparsable")
    if hard_stop is not None and now >= hard_stop:
        return PauseStatus(False, text, "past PAUSE_HARD_STOP")
    if mtime > now + PAUSE_FUTURE_MTIME_S:
        return PauseStatus(False, text, "file mtime is in the future")
    if expiry <= now:
        return PauseStatus(False, text, "expired")
    if expiry > now + PAUSE_MAX_S:
        return PauseStatus(False, text, "expiry is more than 72h away")
    if expiry > mtime + PAUSE_MAX_S:
        return PauseStatus(False, text, "expiry is more than 72h after the file was written")
    return PauseStatus(True, text, "")


# ---------------------------------------------------------------------------
# Gate helpers
# ---------------------------------------------------------------------------


def legacy_rows_cutoff() -> float | None:
    return _constant_epoch(LEGACY_ROWS_UNTIL)


def warn_from_epoch() -> float | None:
    return _constant_epoch(WARN_FROM)


def enforce_from_epoch() -> float | None:
    return _constant_epoch(ENFORCE_FROM)


def pause_hard_stop_epoch() -> float | None:
    return _constant_epoch(PAUSE_HARD_STOP)


# ---------------------------------------------------------------------------
# Refusal text
# ---------------------------------------------------------------------------

_ID_FLAGS = "--reviewer <type> --reviewer-agent-id <agent id> --reviewer-tool-use-id <tool_use id, or the wf_ runId for a workflow reviewer>"


def recovery_text(code: str) -> str:
    """The recovery commands for a refusal. Deliberately silent about the
    operator pause path (naming it would make the pause self-service)."""
    steps = [
        "Recovery: `git add` any new file, run `python3 ~/.claude/hooks/record_review.py "
        "--print-key --paths <the paths you will commit>` BEFORE dispatching the reviewer, put the "
        "printed key in the dispatch brief, and tell the reviewer to end with the line "
        "`REVIEW-VERDICT <key> clean` (or `blockers=<n>`; a workflow reviewer sets the "
        "`review_verdict` field of its StructuredOutput call to that line).",
        f"Record with `{_ID_FLAGS}`. `record_review.py --list-reviewers --key <key>` lists the "
        "reviewers that were dispatched with that key.",
    ]
    if code in (REASON_WORKFLOW_RUNID_MISSING, REASON_WORKFLOW_TRANSCRIPT_NOT_FOUND):
        steps.append("For a workflow reviewer pass --reviewer-tool-use-id <runId> (it starts with wf_).")
    if code in (REASON_BRIEF_KEY_MISSING, REASON_VERDICT_MISSING, REASON_VERDICT_MISMATCH, REASON_BRIEF_LOST):
        steps.append("If the reviewed content changed after the key was frozen, re-review it.")
    return "\n".join(steps)
