#!/usr/bin/env python3
"""workflow_model_gate — PreToolUse:Workflow guard: every agent() must name its model.

WHY THIS EXISTS (measured, 2026-09-23)
--------------------------------------
Workflow `agent()` calls with no `model:` option inherit the MAIN SESSION's model.
Nothing stopped that: the `PreToolUse:Task` chain (`model_pin_gate.py`) governs
`Task` dispatches only, and Workflow legs never reach it. They also never appear
in `.agent_budget/spend.jsonl`, so the pacer's ceiling and every after-the-fact
spend audit are blind to them.

Measured that day, from the workflow transcripts themselves:
  wf_27a8cea0-783   3,284 calls on claude-fable-5-1   <- exhausted an account mid-run
  wf_14ca2c33-11c     531 calls on claude-opus-5
  wf_9c410c92-605     370 calls on claude-opus-5
None of those scripts passed `model:` on any `agent()` call. None appeared in the
spend ledger. Fable is 2x Opus pricing; a 3,284-call Fable fan-out is the
single most expensive shape this runtime can produce. (At measurement time, fable
was sanctioned via two standing pins, `plan-reviewer` and `marketing-director`;
both are retired as of the 2026-09-24 operator directive repinning them to
opus, so fable is reachable today only through the single-use operator-grant
path — the cost-cliff risk this gate exists to prevent is unchanged either way.)

A memory entry already told agents to pass `model:` explicitly. It did not hold,
because memory is advice and this is a cost cliff — the same reason
`check_workflow_agent_purity.py` exists ("a prose-only rule on a Workflow script's
largest agent population is the known weak shape in this runtime"). This module is
that checker's rule, applied to EVERY Workflow call rather than only the saved
`issue-wheel-*.js` files.

PARSING IS DELEGATED, NOT REIMPLEMENTED (code-reviewer round 1, 2026-09-23)
--------------------------------------------------------------------------
The first cut of this module hand-rolled its own paren/quote scanner. An Opus
review measured it against the REAL scripts on disk and found it denied BOTH of
them — including `workflows/issue-wheel-triage.js`, which the nightly ISSUE WHEEL
runs unattended — with a 100% false-deny rate, while also false-ALLOWING a genuine
cost cliff. Four defects, all of which `check_workflow_agent_purity.py` had already
solved:

  1. No comment handling. An apostrophe in an ordinary `//` comment ("we don't
     want opus here") opened a phantom string literal that ran to EOF and swallowed
     the real `model:` key below it. This alone denied every real script.
  2. `agent(` appearing INSIDE a comment was counted as a call site.
  3. The `model:` search ran over the whole call text, so a nested schema property
     named `model` (`{schema: {properties: {model: ...}}}`) satisfied it — a false
     ALLOW on exactly the shape this gate exists to stop. That had already been
     caught and fixed once on the sibling, by a prior code-reviewer round.
  4. Options passed by variable or spread (`agent(opts)`, `agent({...base})`)
     were denied with a message telling the author to do what they had already done.

So this module now calls `check_workflow_agent_purity.find_agent_call_sites()`,
which strips comments before locating call sites, scans the ORIGINAL source for
balanced parens (string-aware), and extracts ONLY the trailing options object
before reading `model:` out of it. Defects 1-3 are structurally gone. Defect 4 is
handled here instead: a call site whose options could not be extracted as a literal
object is treated as UNKNOWN and allowed, never denied — see `_ALLOW_UNPARSEABLE`.

Do not reintroduce a local parser. If the scanning needs to change, change it in
`check_workflow_agent_purity.py` so both consumers get the fix.

WHAT IT DOES
------------
Parses the `script` (or reads `scriptPath`) out of the Workflow tool input and
DENIES when any `agent()` call site has no literal `model:` key in its own trailing
options object. The message names the offending call sites so the fix is mechanical.

WHICH MODEL (P1.5, 2026-10-14, token-efficiency plan ruling 12)
---------------------------------------------------------------
Naming a model is no longer enough. An `agent()` site whose literal `model:` is
neither 'sonnet' nor 'haiku' is DENIED unless it equals that same site's
`agentType` pin in `knowledge/model_policy.json` `agent_pins` (so a `plan-reviewer`
or `code-reviewer` stage keeps its Opus pin; nothing else may use Opus, and
'fable' is never reachable). `_ALLOWED_MODELS` (the sibling's `{"sonnet"}`-only
check) is still NOT applied. A site whose options are not a self-contained object
literal is still not judged (`_ALLOW_UNPARSEABLE`). If `model_policy.json` cannot be
read the value check is skipped (fail open); the "model must be named" check is not.

ALLOW AFTER THE MODEL CHECKS (operator directive 2026-10-24)
------------------------------------------------------------
After both model checks pass, the gate ALLOWS every Workflow call, attended or not. The
P1.5 ask (token-efficiency plan 2026-10-14 ruling 12, "Workflow runs only when the operator
says yes") was retired by the operator on 2026-10-24 because the prompt interrupted every
attended Workflow run. The two deny checks above are the whole cost protection now. The
settings.json `permissions.allow` list carries the bare rule "Workflow" so the harness does
not prompt either. The unattended-wheel exemption is no longer needed, but the env-label
detection stays (`is_wheel_run`, `OVERSIGHT_JOB_LABEL=com.oversight.wheel.<slug>`) so the
log row can name the job. `Workflow` must NOT be put in `permissions.ask`: an ask rule
beats any allow and would bring the prompt back (and stop the unattended wheel).

ADVISORY: NAME A LEAN SEAT FOR READ-ONLY LEGS (A3, context prefix diet phase 2, 2026-10-21)
-----------------------------------------------------------------------------------------
A Workflow `agent()` leg with no `agentType` runs the general seat, which loads the whole
CLAUDE.md hierarchy and every deferred-tool schema (measured about 31K tokens at each leg start,
23-40K). A leg that only reads and reports can pass `agentType: 'explore'` or
`'research-scout'` (both pin sonnet and set `omitClaudeMd`) and start near 8K. The saving is in
ad hoc legs: the saved scripts already pass `agentType`.

So on the ALLOW path (a Workflow call that passed both model checks) this gate adds a
model-visible `additionalContext` line, never a deny and never a change to the decision, naming
the `agentType`-less call sites. It reuses `check_workflow_agent_purity.find_agent_call_sites`
through the same `_is_judgeable` filter as the model rule (options not a self-contained object
literal are not judged: `agentType` may be set out of sight) -- no local parser. It stays
silent when every judged site names an `agentType` and on both deny paths (the author rewrites the script there anyway; the nudge shows on the resubmit).
A leg that writes, edits or runs a Skill keeps a broad `agentType`; a lean seat has no CLAUDE.md,
so the leg's brief must carry any rule it needs. A missing `agentType` must never be denied: that
would block legitimate write legs.

SAFETY
------
Fails OPEN on any parse/IO error: a gate outage must never wedge a turn. Honors
CSA_DISABLE_HOOKS=1. Honors `_lib.enforcing()`.

NOTE ON "OBSERVER-FIRST": enforcement is GLOBALLY ON on this machine
(`~/.claude/.enforce` exists, `_lib.enforcing()` precedence step 3), so this gate
DENIES from the moment it lands — it does not get a log-only shakedown period. The
first cut's docstring claimed otherwise and was wrong; that false belief is what
made shipping a 100%-false-deny scanner feel safe. Every deny AND every log-only
would-deny is written to `~/.claude/.enforcement/log.jsonl` via `_lib.log`.
"""
from __future__ import annotations

import json
import os
import re
import sys

_HOOKS = os.path.dirname(os.path.abspath(__file__))
if _HOOKS not in sys.path:
    sys.path.insert(0, _HOOKS)

HOOK_NAME = "workflow_model_gate"

# A call site whose trailing options object could not be extracted as a literal
# (options passed by variable, or spread from another object) is ALLOWED, not
# denied. `find_agent_call_sites` falls back to the whole call text in that case,
# so `model` stays None for `agent(opts)` even when `opts` genuinely sets it —
# and the author has no way to satisfy a literal-key check through an identifier.
# Denying there would block legitimate, compliant scripts with a message telling
# the author to add something they already added. The cost of this allowance is a
# narrow bypass; the cost of the alternative is false-denying real work.
_ALLOW_UNPARSEABLE = True

# Models any agent() site may name without an agentType pin to back it.
_CHEAP_MODELS = frozenset({"sonnet", "haiku"})

# Lean read-only seats (agents/*.md carry `omitClaudeMd: true`, model pinned sonnet).
_LEAN_SEATS = ("explore", "research-scout")

# Unattended issue-wheel runs export OVERSIGHT_JOB_LABEL=com.oversight.wheel.<slug>.
_WHEEL_LABEL_PREFIX = "com.oversight.wheel."


def _line_of(source: str, span_text: str, from_index: int) -> tuple[int, int]:
    """Return (1-based line number, index just past this span) for a call site.

    `AgentCallSite` carries its matched text but no offset, so locate each span
    in order, resuming past the previous one — this keeps repeated identical call
    texts from all reporting the first one's line.
    """
    idx = source.find(span_text, from_index)
    if idx < 0:
        return (0, from_index)
    return (source.count("\n", 0, idx) + 1, idx + 1)


def _load_agent_pins() -> dict[str, str]:
    """Return `agent_pins` from knowledge/model_policy.json. Raises on any IO or
    shape problem; the caller treats that as "skip the value check" (fail open)."""
    path = os.path.join(os.path.dirname(_HOOKS), "knowledge", "model_policy.json")
    with open(path, encoding="utf-8") as fh:
        pins = json.load(fh)["agent_pins"]
    if not isinstance(pins, dict):
        raise ValueError("agent_pins is not an object")
    return {str(k): str(v) for k, v in pins.items()}


def _is_judgeable(site) -> bool:  # type: ignore[no-untyped-def]
    """False when the options are not a self-contained object literal."""
    return not (
        _ALLOW_UNPARSEABLE and ("{" not in site.span_text or "..." in site.span_text)
    )


def analyze(script: str) -> tuple[list[int], list[tuple[int, str, str | None]], int]:
    """Return (lines lacking a model, model-rule violations, total call sites).

    A violation is (line, model, agentType-or-None) for a site whose literal model
    is not sonnet/haiku and not equal to that site's agentType pin. If the pin
    table cannot be read the value check is skipped (fail open).
    """
    from check_workflow_agent_purity import find_agent_call_sites  # type: ignore

    sites = find_agent_call_sites(script)
    try:
        pins: dict[str, str] | None = _load_agent_pins()
    except Exception:
        pins = None
    missing: list[int] = []
    violations: list[tuple[int, str, str | None]] = []
    cursor = 0
    for site in sites:
        line, cursor = _line_of(script, site.span_text, cursor)
        if not _is_judgeable(site):
            continue  # not a self-contained literal: `model` may be set out of sight
        if not site.model:
            missing.append(line)
            continue
        if pins is None or site.model in _CHEAP_MODELS:
            continue
        if site.agent_type is not None and pins.get(site.agent_type) == site.model:
            continue
        violations.append((line, site.model, site.agent_type))
    return missing, violations, len(sites)


def missing_model_lines(script: str) -> tuple[list[int], int]:
    """Return (lines lacking an explicit model, total call sites examined)."""
    missing, _violations, total = analyze(script)
    return missing, total


_AGENT_TYPE_KEY = re.compile(r"\bagentType\b")


def _names_agent_type_key(site) -> bool:  # type: ignore[no-untyped-def]
    """True when the site's trailing OPTIONS object has an `agentType` key in any form
    (`agentType: seat`, shorthand `agentType`, a quoted key, a call). The shared scanner
    reads only a quoted literal, so a non-literal value comes back as `agent_type is None`;
    that is "unknown", not "missing". Only the options object is searched, so a prompt that
    merely mentions agentType does not count (the same rule the scanner applies)."""
    from check_workflow_agent_purity import _extract_trailing_options_object  # type: ignore

    text = site.span_text
    open_paren = text.find("(")
    if open_paren < 0:
        return False
    options = _extract_trailing_options_object(text, open_paren, len(text) - 1)
    return bool(options and _AGENT_TYPE_KEY.search(options))


def missing_agent_type_lines(script: str) -> tuple[list[int], int]:
    """Return (lines of judged agent() sites naming no agentType, total call sites).

    Advisory input for the A3 nudge. Uses the shared scanner and the same `_is_judgeable`
    filter as the model rule; a site whose options are not a self-contained object literal
    is not judged, and neither is one whose `agentType` value is not a string literal (it is
    unknown, not missing: the advisory never claims a leg names no agentType when it does).
    """
    from check_workflow_agent_purity import find_agent_call_sites  # type: ignore

    sites = find_agent_call_sites(script)
    lines: list[int] = []
    cursor = 0
    for site in sites:
        line, cursor = _line_of(script, site.span_text, cursor)
        if _is_judgeable(site) and site.agent_type is None and not _names_agent_type_key(site):
            lines.append(line)
    return lines, len(sites)


def agent_type_advisory(lines: list[int], total: int) -> str | None:
    """The A3 advisory text for `lines` (call sites with no agentType), or None when none."""
    if not lines:
        return None
    shown = ", ".join(f"line {ln}" for ln in lines[:8])
    if len(lines) > 8:
        shown += f", and {len(lines) - 8} more"
    seats = " or ".join(f"'{s}'" for s in _LEAN_SEATS)
    return (
        f"{HOOK_NAME} (advisory, never a block): {len(lines)} of {total} agent() call(s) name no "
        f"agentType ({shown}). Each such leg starts on the general seat and loads CLAUDE.md "
        f"(about 31K tokens per leg start). A leg that only reads and reports should pass "
        f"agentType: {seats} (sonnet, no CLAUDE.md), with any rule it needs written into the "
        "leg brief. A leg that writes, edits or runs a Skill keeps its broad agentType."
    )


_TRUNC_HELPER_DEF = re.compile(
    r"\b(?:(?:const|let|var)\s+(?:cut|clip|trunc|truncate)\s*=|function\s+(?:cut|clip|trunc|truncate)\s*\()"
)
_TRUNC_PRIOR_SLICE = re.compile(
    r"\b\w{0,64}(?:[pP]rior(?!it)|[fF]indings)\w{0,64}\s*\.\s*(?:slice|substring)\s*\(\s*0\s*,\s*\d+\s*\)"
)


def truncation_advisory(script: str) -> str | None:
    """The #nnnn advisory when `script` hand-rolls a truncating helper, else None.

    Fires on a local helper named cut, clip, trunc or truncate (const/let/var or a function
    declaration), or on `.slice(0, N)` / `.substring(0, N)` of an identifier containing `prior` (not
    `priorit...`) or `findings`, case-sensitive so `priorFindings` and `Findings` match but
    `priorities` and `PRIOR_INDEX` do not. A cap on relayed review findings silently drops blockers; the canonical
    plan-review workflow relays them in full. Advisory only: the caller allows regardless.
    """
    if not (_TRUNC_HELPER_DEF.search(script) or _TRUNC_PRIOR_SLICE.search(script)):
        return None
    return (
        f"{HOOK_NAME} (advisory, never a block): this script defines a truncating helper "
        "(cut/clip/trunc/truncate) or caps prior/findings text with .slice(0, N). A cap on "
        "relayed review findings drops blockers (GH #nnnn). For a plan review use "
        "~/.claude/workflows/plan-review.js, which relays prior findings in full, instead of "
        "a hand-rolled script."
    )


def is_wheel_run(environ: dict[str, str] | None = None) -> bool:
    """True iff this process's env says it is an unattended issue-wheel run."""
    env = os.environ if environ is None else environ
    label = env.get("OVERSIGHT_JOB_LABEL", "")
    return label.startswith(_WHEEL_LABEL_PREFIX) and len(label) > len(_WHEEL_LABEL_PREFIX)


def _deny(msg: str, **log_fields: object) -> None:
    """Deny (or, when enforcement is off, log-only + stderr), recording the row."""
    try:
        from _lib import enforcing  # type: ignore

        enforce = bool(enforcing())
    except Exception:
        enforce = False

    try:
        from _lib import log  # type: ignore

        log(HOOK_NAME, "deny" if enforce else "log-only", would_deny=True, **log_fields)
    except Exception:
        pass

    if not enforce:
        print(msg, file=sys.stderr)
        return

    try:
        from _lib import emit_pretooluse_deny  # type: ignore

        emit_pretooluse_deny(msg)
    except Exception:
        # Canonical shape, inlined only as a fallback if _lib is unavailable.
        print(
            json.dumps(
                {
                    "hookSpecificOutput": {
                        "hookEventName": "PreToolUse",
                        "permissionDecision": "deny",
                        "permissionDecisionReason": msg,
                    },
                    "systemMessage": msg,
                }
            )
        )


def _allow(
    advisory: str | None = None, job: str = "", *, agent_type: bool = False, truncation: bool = False
) -> None:
    """Allow the call, recording the row.

    With no `advisory` the hook exits silently (the harness default is allow). With one it
    prints permissionDecision "allow" and the advisory as `additionalContext` so the model
    that wrote the script sees it; it never alters the decision. When enforcement is off the
    advisory goes to stderr instead.
    """
    try:
        from _lib import enforcing  # type: ignore

        enforce = bool(enforcing())
    except Exception:
        enforce = False

    try:
        from _lib import log  # type: ignore

        extra: dict[str, object] = {}
        if agent_type:
            extra["advisory_agent_type"] = True
        if truncation:
            extra["advisory_truncation"] = True
        if job:
            extra["job"] = job
        log(HOOK_NAME, "allow", **extra)
    except Exception:
        pass

    if not advisory:
        return
    if not enforce:
        print(advisory, file=sys.stderr)
        return
    print(
        json.dumps(
            {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "allow",
                    "additionalContext": advisory,
                }
            }
        )
    )


def main() -> int:
    if os.environ.get("CSA_DISABLE_HOOKS", "0") == "1":
        return 0
    try:
        payload = json.load(sys.stdin)
    except Exception:
        return 0  # fail open

    if (payload.get("tool_name") or payload.get("tool") or "") != "Workflow":
        return 0

    ti = payload.get("tool_input") or payload.get("toolInput") or {}
    if not isinstance(ti, dict):
        ti = {}

    script = ti.get("script")
    if not script:
        path = ti.get("scriptPath")
        if path:
            try:
                with open(os.path.expanduser(path), encoding="utf-8") as fh:
                    script = fh.read()
            except Exception:
                script = None  # cannot judge the models; fail open

    advisory: str | None = None
    if script and isinstance(script, str):
        try:
            missing, violations, total = analyze(script)
        except Exception:
            missing, violations, total = [], [], 0  # fail open on the model checks

        if missing:
            shown = ", ".join(f"line {ln}" for ln in missing[:8])
            if len(missing) > 8:
                shown += f", and {len(missing) - 8} more"
            _deny(
                f"{HOOK_NAME}: {len(missing)} of {total} agent() call(s) do not name a model "
                f"({shown}).\n"
                "A Workflow agent() with no `model:` INHERITS THE SESSION MODEL. Measured "
                "2026-09-23: one such fan-out ran 3,284 calls on Fable (2x Opus pricing) and "
                "exhausted an account mid-run. Workflow legs bypass the Task model-pin gate AND "
                "never appear in the spend ledger, so nothing else catches this.\n"
                "Fix: pass an explicit model on every agent() call -- 'sonnet' (or 'haiku') for "
                "read/find/extract stages.",
                lines=missing,
                total_sites=total,
            )
            return 0

        if violations:
            shown = ", ".join(
                f"line {ln} (model={m!r}, agentType={a!r})" for ln, m, a in violations[:8]
            )
            if len(violations) > 8:
                shown += f", and {len(violations) - 8} more"
            _deny(
                f"{HOOK_NAME}: {len(violations)} of {total} agent() call(s) use a model that is "
                f"neither 'sonnet' nor 'haiku' nor that call's agentType pin ({shown}).\n"
                "Workflow legs are not in the spend ledger; wide legs run on 'sonnet'. A stage "
                "may use a stronger model only through an agentType whose pin in "
                "knowledge/model_policy.json agent_pins is that model (for example "
                "agentType: 'plan-reviewer' or 'code-reviewer' with model: 'opus').\n"
                "Fix: use model: 'sonnet' or 'haiku', or set the pinned agentType.",
                violations=[list(v) for v in violations],
                total_sites=total,
            )
            return 0

    agent_type_fired = trunc_fired = False
    if script and isinstance(script, str):
        try:
            advisory = agent_type_advisory(*missing_agent_type_lines(script))
        except Exception:
            advisory = None  # advisory only: any scan problem just drops the nudge
        try:
            trunc = truncation_advisory(script)
        except Exception:
            trunc = None  # advisory only: a detector fault changes nothing
        agent_type_fired = bool(advisory)
        trunc_fired = bool(trunc)
        if trunc:
            advisory = f"{advisory}\n\n{trunc}" if advisory else trunc

    job = os.environ.get("OVERSIGHT_JOB_LABEL", "") if is_wheel_run() else ""
    _allow(advisory, job, agent_type=agent_type_fired, truncation=trunc_fired)
    return 0


if __name__ == "__main__":
    sys.exit(main())
