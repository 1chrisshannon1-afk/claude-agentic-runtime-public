"""sync_agent_rules — validate the operating contract against the agent defs.

Read-only consistency validator (its one write is the explicit
`--repin-playwright-toolset` below, to knowledge/playwright_toolset_pin.json).
The operating contract (`~/.claude/CLAUDE.md`)
and the agent definitions (`~/.claude/agents/*.md`) must stay mutually
consistent: every agent the contract names must exist, every agent must be
anchored to the contract, and no agent may restate a contract fact (its Opus
review roster, its `CSA_*` switch names, its `scripts/*.sh` helper paths) with a
value that has DRIFTED from the contract.

This module never rewrites the docs. It emits problems only. main() is SHAPED
like a `Stop` hook (reads a Stop event, would emit a block via
`_lib.emit_stop_block` only when enforcing() and never when disabled()) — but as
of this writing it is NOT registered in `settings.json`'s `Stop` hooks array, so
it never fires automatically off a live Stop event; today it only ever runs via
manual/ad hoc invocation (e.g. a CLI check, `< /dev/null` for stdin). Re-verify
against `settings.json` before describing it as wired. Deny/block is via JSON,
never via exit code — main() always exits 0 so a validator hiccup can never
wedge the agent.

COMMAND LINE (added 2026-10-21, context-prefix diet P1.2): with arguments, the
module is a read-only validator and a pin tool instead of a Stop hook.
  python3 hooks/sync_agent_rules.py --check [--agents-dir DIR]
      prints every problem, exits 1 if there is one (0 if clean); writes nothing.
      --agents-dir validates a scratch copy of agents/ against the live contract.
  python3 hooks/sync_agent_rules.py --repin-playwright-toolset
        --from-transcript JSONL [--tools a,b,c] [--source TEXT]
      rewrites knowledge/playwright_toolset_pin.json for the version in
      live-testing/browser_pool.py's _DEFAULT_MCP_VERSION and prints what changed.
      --from-transcript is required and is the only evidence-grade input: the
      transcript must carry a live deferred tool list AND name that server version
      in a record the model did not author (a speed bump, not proof; the pin's
      HIGH-tier reviewer judges the cited line). --tools may ride along only as a
      cross-check (any difference refuses the pin) and is caller-supplied, NOT
      evidence; --source only appends a caller note. The pin is a write-gated file,
      so the write gate's Bash arm asks the operator before this command runs.
No arguments keeps the Stop-hook behavior (exit 0 always).

TOOL GRANTS ARE READ AS YAML (2026-10-21, trust review B2): an agent's `tools:` /
`disallowedTools:` are parsed with PyYAML (comma string, block list and flow list
all read faithfully; duplicate keys and invalid YAML are findings), never by
string splitting. If PyYAML cannot be imported the check FAILS CLOSED with a
`frontmatter-parser-unavailable` problem instead of guessing.

THE CONTRACT IS A CORPUS (2026-10-21, context-prefix diet B2): once CLAUDE.md is a
pointer index, the CSA_* names, scripts/*.sh helpers and agent roles it used to
spell out live in the files its text was relocated into. check_consistency()
therefore reads CLAUDE.md plus every file in claude_md_rule_net._RELOCATION_FILES
(through a content provider: live tree by default, staged-else-HEAD in the
pre-commit ratchet). An unreadable relocation file, or a registry that cannot be
enumerated, is a finding (`contract-corpus-file-missing` /
`contract-corpus-unavailable`), never a silent skip.

PORTED FROM: ~/.claude/CLAUDE.md (the contract IS the spec here). The checks
below encode the contract's own invariants:
  * §1  "Use the defined agents in ~/.claude/agents/ as written" -> every agent
        the contract references by role name must exist as an agent def.
  * §10 "An Opus plan-reviewer ... An Opus code-reviewer ..." -> those two
        agents' frontmatter model must be `opus`.
  * §7  the CSA_* switch names (CSA_DISABLE_HOOKS / CSA_ENFORCE / CSA_SKIP_REVIEW)
        are declared by the contract; an agent naming a CSA_* var the contract
        does not = drift.
  * §7/§8/§9 the scripts/*.sh helper paths are declared by the contract; an
        agent naming a scripts/*.sh path the contract does not = drift.
  * every real agent def is anchored with "operate under ~/.claude/CLAUDE.md";
        an agent missing that anchor has silently detached from the contract.
  * §1/§2 "Use the defined agents in ~/.claude/agents/ as written" +
        "harness-native worktree isolation is sanctioned" -> a worktree's own
        .claude/agents/<name>.md must never silently REPLACE (last-write-wins
        name resolution) a runtime agent of the same name for a session
        running inside it (AUDIT FINDING 3, 2026-09-03, #nnnn) —
        find_worktree_agent_twins() scans every registered repo's
        .claude/worktrees/*/.claude/agents/*.md for exactly this collision.
  * P4 (2026-10-14, token-efficiency plan) "omitClaudeMd: true drops every
        CLAUDE.md layer and project memory" -> an omit-mode agent must be
        findings-only (check 11), carry the secrets line word for word
        (check 12), and, REPORT-ONLY, the project-memory pointer on the seats
        that need it (check_memory_index_seats(), logged on the decision row,
        never a block).

Shared-lib API used: read_event, cwd, disabled, enforcing, emit_stop_block, log.
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import re
import shlex
import sys
import types
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # annotations only; the real import is lazy (_load_yaml)
    import yaml

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _lib  # noqa: E402  (import after sys.path shim, mirrors sibling modules)

HOOK_NAME = "sync_agent_rules"

# The contract file and the agent-def directory, relative to ~/.claude.
CONTRACT_REL = "CLAUDE.md"
AGENTS_REL = "agents"

# The repo registry every registered product repo is listed in — the SAME
# file model_pin_parity.py's registered_repo_agent_names() and
# agentarch_metric_check.py's ${REPO:<slug>} resolution already trust as the
# single source for "which repos does this runtime know about" (CLAUDE.md's
# own preamble: "${REPO:<slug>} (resolved against knowledge/repo_registry.json)").
# Computed from the real HOME (mirroring model_pin_parity.py's own
# DEFAULT_REPO_REGISTRY_PATH), not _lib.CLAUDE_DIR — callers that need a
# sandboxed registry pass registry_path explicitly rather than relying on a
# module-level constant to follow a monkeypatched _lib at call time.
DEFAULT_REPO_REGISTRY_PATH = os.path.join(
    os.path.expanduser("~"), ".claude", "knowledge", "repo_registry.json"
)

# The role names the contract calls out in backticks. These are the agents the
# contract explicitly depends on existing; if the contract's prose adds another,
# extend this via _referenced_agents() (which also scrapes the live text).
CONTRACT_REVIEW_AGENTS = ("plan-reviewer", "code-reviewer")

# Agents the contract asserts run on Opus (§10 review cadence). Frontmatter model
# for these MUST be "opus" or the roster has drifted from the contract.
# The two §10 review boundaries PLUS the oversight system's sanctioned Opus
# reviewers (#nnnn, CLAUDE.md §13, 2026-08-23): launch-director (bounded weekly
# ranked judgment), test-architect and trust-architect (review-boundary agents;
# trust-architect substitutes as reviewer-of-record on trust-surface commits),
# agentic-systems-architect (#nnnn, 2026-08-25: a bounded
# monthly audit of the runtime's own agentic-system design — unit size and
# convergence, consensus/verification economics, grounding quality, platform-
# capability drift), and code-quality-architect (added 2026-08-30, CLAUDE.md
# §10/§13: a bounded monthly audit of code structure/coupling/complexity/debt
# trend, dispatch-only, never a commit-boundary reviewer), and
# admin-portal-architect (added 2026-09-10, operator-directed: admin-console /
# back-office visibility and operability audits — per-page
# WORKS/DEGRADED/DEAD/STUB verdicts, root-cause clusters, operator-visibility
# gaps; dispatch-only, never a commit-boundary reviewer, same cost shape as
# code-quality-architect), and observability-architect (added 2026-09-15,
# operator-directed: logging/observability architecture audits — structured-
# logger adoption, correlation-id coverage, error classification, severity-
# string validity, alert-to-signal traceability, dead telemetry; dispatch-
# only, never a commit-boundary reviewer, same cost shape as
# code-quality-architect/admin-portal-architect), and devops-architect (added
# 2026-09-16, operator-directed: delivery & infrastructure architecture audits
# — IaC declared-vs-running drift, container/image supply chain, environment
# parity, release/rollback engineering, runtime service config judged for
# safety not cost, plus the five DORA delivery metrics and the pipeline's
# named constraint; dispatch-only, never a commit-boundary reviewer, same cost
# shape as code-quality-architect/admin-portal-architect/observability-
# architect; CI pipeline internals stay git-ops's lane), and the eight GTM
# bench seats — conversion-architect, brand-architect, content-strategist,
# seo-architect, paid-acquisition-strategist, pricing-economist,
# video-producer, and market-analyst (added 2026-09-19, operator-directed,
# upgraded from sonnet after the sonnet specialists missed defects the Opus
# director caught on a real mission: a claimed-nonexistent conversion event
# that actually existed, a 4x budget error, and a missing cross-connect
# guardrail), and four more GTM bench seats — local-presence-architect,
# social-media-strategist, measurement-architect, revenue-ops-architect —
# added 2026-09-28 per the GTM department plan §4.2 (operator-directed
# build-out of the missing marketing seats; findings-only, opus like the
# rest of the bench), and the venture department's two opus seats —
# venture-director (a department orchestrator like marketing-director) and
# capital-and-exit-strategist — added 2026-09-28 per the venture plan §4.1
# (operator: "i need other agents to help me build a team for otherapp ...
# i need help with exits and deals")
# here REQUIRES the matching CLAUDE.md roster entry — the two must move together.
OPUS_AGENTS = (
    "plan-reviewer",
    "code-reviewer",
    "launch-director",
    "test-architect",
    "trust-architect",
    "agentic-systems-architect",
    "code-quality-architect",
    "marketing-director",
    "admin-portal-architect",
    "observability-architect",
    "devops-architect",
    "conversion-architect",
    "brand-architect",
    "content-strategist",
    "seo-architect",
    "paid-acquisition-strategist",
    "pricing-economist",
    "video-producer",
    "market-analyst",
    "local-presence-architect",
    "social-media-strategist",
    "measurement-architect",
    "revenue-ops-architect",
    "venture-director",
    "capital-and-exit-strategist",
)

# The seat(s) permanently pinned "fable" (2x Opus 5 pricing). RETIRED by
# OPERATOR DIRECTIVE, 2026-09-24 ("change all models pinned to fable to be
# pinned to opus (5.5)"): the standing fable pins this tuple once carried —
# `marketing-director` (operator directive, 2026-09-19, "all planners on
# fable") and `plan-reviewer` (operator ruling 2026-09-20, ExampleApp
# OPERATOR_DECISIONS.md card [87]) — are both retired. Both seats are now
# pinned "opus" in `agent_pins` and in their own frontmatter, and remain in
# OPUS_AGENTS above unchanged. Card [87] (which restored plan-reviewer's
# standing pin against THE ISSUE WHEEL's unattended dispatch) stays on
# record, but is no longer load-bearing at the opus tier: opus-on-the-wheel
# was itself B1's own 2026-09-19 remedy, and `launch-director` already runs
# its weekly report on opus, unattended, with no override at all --
# `model_policy.json`'s `session_rules.no_unattended_opus_loops` never
# barred a sanctioned Opus agent from running unattended; the override
# card [87] granted was needed only for the fable tier plan-reviewer
# briefly carried, which sits above what that rule already permits.
#
# This tuple stays EMPTY, not deleted: it is the mechanism, not a roster of
# names. Nothing here forecloses a future standing fable pin — a new one
# still requires its own operator ruling on a specific named seat (never by
# analogy to a past grant) plus a matching CLAUDE.md citation and
# `agent_pins` entry, exactly as before. Absent such a ruling, fable is
# reachable ONLY via the single-use operator-grant path
# (`scripts/grant_model_exception.sh`, run by the operator directly — see
# `model_pin_gate.py`'s own docstring). Every member added here in the
# future must ALSO be in OPUS_AGENTS above (fable is opus-tier-and-above,
# never a replacement classification) — this remains a NARROWING subset,
# not a parallel roster, and both tuples must move together on any future
# change to a member seat's tier (mirrors OPUS_AGENTS' own "must move
# together" rule with CLAUDE.md).
FABLE_AGENTS: tuple[str, ...] = ()

# The canonical anchor every agent def carries tying it to the contract.
CONTRACT_ANCHOR = "~/.claude/CLAUDE.md"

# A backticked token that looks like an agent role name: lowercase words joined
# by single hyphens (plan-reviewer, code-reviewer, browser-ops, git-ops, ...).
_ROLE_RE = re.compile(r"`([a-z][a-z]+(?:-[a-z]+)+)`")

# CSA_* switch tokens and scripts/*.sh helper paths, wherever they appear.
_CSA_RE = re.compile(r"CSA_[A-Z][A-Z_]*")
# Anchored to RUNTIME helpers only. The bare `scripts/(\w+\.sh)` form had no
# path boundary, so it matched the `scripts/` segment inside ANY longer path
# and stripped the prefix: `repo_tooling/scripts/local_ci.sh` -- a legitimate
# PRODUCT-repo path -- came back as `local_ci.sh`, which the RUNTIME contract
# naturally does not name, so every agent correctly citing product tooling was
# flagged `script-path-drift`. Three agents (ci-monitor, git-ops, test-runner)
# tripped it, keeping the suite red (#nnnn).
#
# Implemented as a NEGATIVE lookbehind on the preceding path segment, NOT as
# an allowlist of delimiters. An allowlist was tried first and leaked: it
# missed `**scripts/x.sh**`, `./scripts/x.sh`, `CMD=scripts/x.sh` and
# `run,scripts/x.sh` -- i.e. it turned a false POSITIVE into false NEGATIVES,
# which is the strictly worse direction for a drift check. Rejecting a
# foreign prefix needs no guess about which characters may precede a path.
#
# The class also carries `$`, `{`, `}` and `>` so the CONTRACT'S OWN mandated
# citation forms are rejected as foreign: CLAUDE.md's preamble requires a
# product path be written `${REPO:<slug>}/...`, and `<repo>/...` is its
# placeholder idiom -- both would otherwise read as runtime helpers the
# moment an agent follows the rule.
#
# `*` is deliberately NOT in the class. Adding it would reject
# `*repo*/scripts/x.sh` but also break `**scripts/x.sh**`, since `*` is
# markdown emphasis rather than a path separator. That leaves `*repo*/` as a
# latent over-flag -- the safe direction (a loud red test, never a silent
# miss), and not an idiom anything actually uses.
#
# Permits: `scripts/x.sh`, `./scripts/x.sh`, `~/.claude/scripts/x.sh`,
#          `.claude/scripts/x.sh`, and every markdown-decorated form.
# Rejects: `repo_tooling/scripts/x.sh`, `modules/a/scripts/x.sh`,
#          `foo.claude/scripts/x.sh`, `${REPO}/scripts/x.sh`,
#          `<repo>/scripts/x.sh`, `$REPO/scripts/x.sh`.
_SCRIPT_RE = re.compile(
    r"(?<![A-Za-z0-9_.~/${}>-])(?:[.~]?/)?(?:\.claude/)?scripts/([a-z0-9_]+\.sh)"
)
# Pool-slot BROWSER tools (the numbered/labeled `playwright-NN`/`-adhoc`/
# `-auth` MCP servers) are DEFERRED — their schemas load only via
# ToolSearch. An agent granted them without ToolSearch can call none of
# them (#nnnn: every roster browser lane stopped on exactly this,
# silently). Requires a literal hyphen right after "playwright" so the
# BARE, unpooled `mcp__playwright__...` server (see _BARE_UNPOOLED_SERVER_RE
# below) never matches here — that server loads its tools EAGERLY, it is
# not one of the deferred pool-slot servers, so granting it alone must
# never trip this check. Scoped to playwright servers on purpose: that is
# the only deferred family the roster grants today; widen when a second
# one appears.
# The run may end at `__` (a tool or wildcard) OR at the end of the name: a bare
# `mcp__playwright-01` (the server name alone) grants every tool of a deferred server
# and needs ToolSearch exactly as a named tool does.
_DEFERRED_TOOL_RE = re.compile(r"mcp__playwright-[A-Za-z0-9-]+(?![A-Za-z0-9-])")
_TOOLSEARCH_RE = re.compile(r"(^|,)\s*ToolSearch\s*(,|$)")
# With no origin-enforcing flag on the numbered pool (2026-07-24 override), an
# agent's browser grant is part of its boundary (CLAUDE.md §12; the other part
# is hooks/block_prod_mutations.py). A pooled browser agent may not hold: a
# wildcard on any playwright server that is NOT a numbered slot (the bare
# server, `-adhoc`, `-auth`, ... — a numbered-slot wildcard is accepted only
# in the verified shape below), `browser_evaluate` / `browser_run_code_unsafe`
# (arbitrary in-page JS; the latter echoes its source, cookies included), or
# the unleased `playwright-adhoc` server (an escape hatch from slot discipline).
#
# "A numbered slot" means exactly the six pool slots, `01` .. `06`, two digits,
# zero-padded (trust review M3, 2026-10-21; pool re-ruled 12 -> 6 the same day,
# GH OtherApp #nnnn item 6): browser_pool.py / playwright_pool.py never create
# another one, so `-07`, `-12`, `-13`, `-1`, `-012`, `-00` are NOT slots and a
# wildcard on any of them falls through to the forbidden-wildcard rule.
_SLOT_NN = r"(?:0[1-6])"
_UNSAFE_BROWSER_GRANT_RE = re.compile(
    rf"mcp__playwright(?!-{_SLOT_NN}__)[A-Za-z0-9-]*__\*"
    r"|mcp__playwright[A-Za-z0-9-]*__browser_(evaluate|run_code_unsafe)\b"
    r"|mcp__playwright-adhoc__"
)
# Any list entry that mentions a playwright MCP server at all (case-insensitive: a
# differently-cased name is still not one of ours). The grant rules below accept ONLY
# the two exact shapes `mcp__playwright-NN__*` and `mcp__playwright-NN__<tool>`
# (NN in 01-06); every other entry that matches this is refused, whatever it looks like:
# a quoted item inside a comma string, a bare server name (`mcp__playwright-01` grants
# the whole server), a narrower glob, stray whitespace. The specific rules above only
# see the shapes they were written for, so the exact-shape rule is what stops a grant
# they cannot read from passing as "nothing playwright here".
_PLAYWRIGHT_ENTRY_RE = re.compile(r"mcp__playwright", re.IGNORECASE)

# SLOT-WILDCARD GRANT (context-prefix diet P1.2, 2026-10-21): a numbered pool
# slot may be granted as `mcp__playwright-NN__*` — one list entry per slot
# instead of 18 — ONLY when the same agent's `disallowedTools` line denies,
# for that same NN, exactly the five tools below, so that the effective grant
# is exactly the 18 tools in _BROWSER_ALLOWED_TOOLS. The least-privilege
# allowlist lives HERE (not in an agent's enumerated tools: line), pinned
# against the toolset of the pooled server version
# (knowledge/playwright_toolset_pin.json — see ToolsetPin and
# check_consistency's check 10). Names are the bare tool names, without the
# `mcp__playwright-NN__` prefix.
_SLOT_WILDCARD_RE = re.compile(rf"^mcp__playwright-({_SLOT_NN})__\*$")
_SLOT_TOOL_RE = re.compile(rf"^mcp__playwright-({_SLOT_NN})__(\w+)$")
# A server entry name in an .mcp.json that is numbered like a pool slot: ANY two-digit
# `playwright-NN`, not just the six real slots (_SLOT_NN). Check 10b must judge every such
# server that is configured: a `playwright-07` left in a repo's .mcp.json after the
# 12 -> 6 re-ruling is still launched, with whatever version and caps it carries, and the
# grant rules above (which accept only 01-06) never see it. The ones outside 01-06 are
# also reported on their own (_RETIRED_SLOT_KIND, see _retired_slot_servers).
_NUMBERED_SERVER_NAME_RE = re.compile(r"^playwright-(\d{2})$")
_REAL_SLOT_SERVER_NAME_RE = re.compile(rf"^playwright-({_SLOT_NN})$")
_BROWSER_DENIED_TOOLS = frozenset(
    {
        "browser_evaluate",
        "browser_run_code_unsafe",
        "browser_drag",
        "browser_drop",
        "browser_network_request",
    }
)
_BROWSER_ALLOWED_TOOLS = frozenset(
    {
        "browser_navigate",
        "browser_snapshot",
        "browser_click",
        "browser_type",
        "browser_fill_form",
        "browser_select_option",
        "browser_hover",
        "browser_press_key",
        "browser_wait_for",
        "browser_navigate_back",
        "browser_tabs",
        "browser_take_screenshot",
        "browser_resize",
        "browser_console_messages",
        "browser_network_requests",
        "browser_handle_dialog",
        "browser_file_upload",
        "browser_close",
    }
)

# Where the pin and the pooled server's version constant live, relative to the
# runtime root (~/.claude). The version's single source of truth is the
# runtime's own live-testing/browser_pool.py (never a product repo's
# .mcp.json — CLAUDE.md preamble).
TOOLSET_PIN_REL = os.path.join("knowledge", "playwright_toolset_pin.json")
BROWSER_POOL_REL = os.path.join("live-testing", "browser_pool.py")
# Which slot servers actually exist: each registered repo's .mcp.json (the registry
# is the same one find_worktree_agent_twins() and agentarch_metric_check.py trust)
# plus the runtime's own .mcp.json (untracked; browser_pool.py gen-config writes it).
REPO_REGISTRY_REL = os.path.join("knowledge", "repo_registry.json")
MCP_CONFIG_NAME = ".mcp.json"
_VERSION_CONSTANT = "_DEFAULT_MCP_VERSION"
# The npx package spec every slot server must run, at exactly the pinned version.
_MCP_PACKAGE = "@playwright/mcp"
# The runtime root this file sits in (hooks/ -> root). check_consistency()
# falls back to it when a caller supplies no ToolsetContext, so the two-argument
# callers (pre_commit_ratchet.check_roster_diff) keep working unchanged.
_RUNTIME_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPIN_FLAG = "--repin-playwright-toolset"
# The BARE, unpooled `mcp__playwright__...` server (the global ~/.claude.json
# `playwright` MCP entry) is a DIFFERENT server from the numbered pool slots
# (`mcp__playwright-01__...` .. `mcp__playwright-06__...`, plus `-auth`/
# `-adhoc`): it carries no isolation/origin flags and is never a leasable
# pool slot — it lives in `~/.claude.json`, which `browser_pool.py` never
# generates or prunes (CLAUDE.md §12), so a grant of it has no lease/reap/cap
# discipline behind it regardless of which individual
# tool within it is granted. The slot forms always have a hyphenated suffix
# between "playwright" and the closing "__" (`playwright-01__`); the bare form
# has nothing there (`playwright__`), which is exactly what this matches — a
# slot grant like `mcp__playwright-03__browser_navigate` never contains the
# literal substring `playwright__`, so this cannot false-positive on one.
_BARE_UNPOOLED_SERVER_RE = re.compile(r"mcp__playwright__")


class Problem:
    """One consistency defect. `kind` is a stable machine code; `detail` is prose."""

    __slots__ = ("kind", "detail")

    def __init__(self, kind: str, detail: str):
        self.kind = kind
        self.detail = detail

    def __eq__(self, other) -> bool:
        return (
            isinstance(other, Problem) and self.kind == other.kind and self.detail == other.detail
        )

    def __hash__(self) -> int:
        return hash((self.kind, self.detail))

    def __repr__(self) -> str:  # pragma: no cover - debugging aid only
        return f"Problem({self.kind!r}, {self.detail!r})"

    def format(self) -> str:
        return f"[{self.kind}] {self.detail}"


# ---------------------------------------------------------------------------
# Frontmatter parsing — tolerant of malformed files; never raises.
# ---------------------------------------------------------------------------


# omit-on-writer (check 11): tools that make an agent a writer/dispatcher, and the
# agents that must always keep the contract loaded (they commit, dispatch, mint
# model overrides, file issues, or judge contract compliance).
#
# The tool names are the ones this runtime's own matchers treat as write or dispatch tools:
# the router's PostToolUse matcher is `Write|Edit|MultiEdit`, every PreToolUse dispatch
# matcher is `Task` (the dispatch tool's wire name; `Agent` is its alias), and
# `NotebookEdit` writes notebooks. An agent with NO `tools:` line inherits every tool
# (scripts/gen_agent_index.py renders it the same way), so it counts as holding all of them.
_OMIT_FORBIDDEN_TOOLS = ("Agent", "Task", "Edit", "MultiEdit", "Write", "NotebookEdit")


def _omits_claude_md(fm: dict) -> bool:
    """True for `omitClaudeMd: true` however the value is spelled: any case, surrounding
    whitespace, and single or double quotes (`omitClaudeMd: "true"` is the same switch to
    the client, so it must be the same switch to every check here)."""
    return fm.get("omitClaudeMd", "").strip().strip("'\"").strip().lower() == "true"


_KEEP_CLAUDE_MD_AGENTS = frozenset(
    {
        "implement",
        "test-writer",
        "git-ops",
        "plan-reviewer",
        "marketing-director",
        "venture-director",
        "board-steward",
    }
)

# omit-missing-secrets-line (check 12): `omitClaudeMd: true` drops the contract's secrets
# rules together with every other CLAUDE.md layer, and a prohibition only works if it sits
# in the agent's own context, so every omit agent carries this one line in its body. It is
# matched word for word once whitespace is collapsed: re-wrapping the line is harmless, a
# changed word is drift.
OMIT_SECRETS_LINE = (
    "**Secrets (no CLAUDE.md is loaded for you, so this line is your only copy):** "
    "never Read, cat or print a .env*, key, token or credential file, "
    "add --exclude='.env*' to every recursive Bash grep, "
    "and report where a secret lives and its variable name, never its value."
)


def _squash_ws(s: str) -> str:
    """Collapse every whitespace run (newlines included) to one space."""
    return re.sub(r"\s+", " ", s)


_OMIT_SECRETS_LINE_NORM = _squash_ws(OMIT_SECRETS_LINE)

# Report-only (check_memory_index_seats; deliberately NOT part of check_consistency, whose
# every problem the pre-commit ratchet blocks on): the omit-mode seats whose output is
# bound by approved operator facts in the project memory index. With `omitClaudeMd: true`
# nothing loads that index for the agent, so each carries a Read-FIRST item 0 pointing at
# it. This is the 18 omit-mode seats of §13's department table (every seat except the two
# orchestrators, which keep CLAUDE.md) plus launch-director and cost-strategist.
MEMORY_INDEX_SEATS = frozenset(
    {
        "bizdev-outbound-strategist",
        "brand-architect",
        "capital-and-exit-strategist",
        "content-strategist",
        "conversion-architect",
        "cost-strategist",
        "gtm-analyst",
        "gtm-checker",
        "gtm-drafter",
        "hiring-specialist",
        "launch-director",
        "local-presence-architect",
        "measurement-architect",
        "paid-acquisition-strategist",
        "partner-recruiter",
        "pricing-economist",
        "revenue-ops-architect",
        "seo-architect",
        "social-media-strategist",
        "video-producer",
    }
)
_MEMORY_INDEX_RE = re.compile(r"memory/MEMORY\.md")


def parse_frontmatter(text: str) -> dict:
    """Extract the leading `---`-delimited YAML frontmatter as a flat dict.

    Only the simple `key: value` lines agent defs actually use are parsed (no
    nested YAML). Returns {} when there is no well-formed frontmatter block.
    Never raises.
    """
    if not text:
        return {}
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}
    fields: dict = {}
    for line in lines[1:]:
        if line.strip() == "---":
            return fields
        if ":" not in line:
            continue
        key, _, value = line.partition(":")
        key = key.strip()
        if key and not key.startswith("#"):
            fields[key] = value.strip()
    # No closing `---` -> malformed frontmatter block.
    return {}


def _split_list(line: str) -> list[str]:
    """A comma-separated frontmatter value as stripped, non-empty items.

    Commas inside parentheses do not split (`Agent(worker, researcher)` is one
    entry), mirroring how the client reads a `tools:` string.
    """
    items: list[str] = []
    current: list[str] = []
    depth = 0
    for ch in line or "":
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth = max(0, depth - 1)
        if ch == "," and depth == 0:
            items.append("".join(current))
            current = []
        else:
            current.append(ch)
    items.append("".join(current))
    return [item.strip() for item in items if item.strip()]


def _frontmatter_block(text: str) -> str | None:
    """The raw text between the leading `---` fences, or None (no frontmatter / unclosed)."""
    lines = (text or "").splitlines()
    if not lines or lines[0].strip() != "---":
        return None
    for index in range(1, len(lines)):
        if lines[index].strip() == "---":
            return "\n".join(lines[1:index])
    return None


def _load_yaml() -> types.ModuleType | None:
    """The PyYAML module, or None when it cannot be imported (callers then FAIL CLOSED)."""
    try:
        import yaml  # lazy: a missing dependency must degrade to a finding, not a crash

        return yaml
    except Exception:
        return None


def _load_unique_key_yaml(yaml_mod: types.ModuleType, block: str) -> object:
    """`yaml.safe_load` that REFUSES a duplicate mapping key.

    PyYAML silently keeps the last of two `tools:` keys, so a file could show one
    list to a reader and another to the parser; a duplicate is an error here.
    """

    class _UniqueKeyLoader(yaml_mod.SafeLoader):  # still a SafeLoader: no arbitrary objects
        pass

    def _construct_mapping(
        loader: "yaml.SafeLoader", node: "yaml.MappingNode", deep: bool = False
    ) -> dict[object, object]:
        seen: set[object] = set()
        for key_node, _value_node in node.value:
            key = loader.construct_object(key_node, deep=deep)
            if key in seen:
                raise yaml_mod.constructor.ConstructorError(
                    None, None, f"duplicate key {key!r}", key_node.start_mark
                )
            seen.add(key)
        return yaml_mod.SafeLoader.construct_mapping(loader, node, deep)

    _UniqueKeyLoader.add_constructor(
        yaml_mod.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _construct_mapping
    )
    return yaml_mod.load(block, Loader=_UniqueKeyLoader)


@dataclass(frozen=True)
class FrontmatterTools:
    """An agent's `tools:` / `disallowedTools:` entries as the YAML actually says them.

    `error` is set when they cannot be read faithfully (invalid YAML, a duplicate
    key, a value that is neither a string nor a list of strings, or PyYAML
    missing); the entries are then empty and the caller must treat that as a
    finding, never as "no tools". `parser_unavailable` marks the PyYAML-missing
    case so a roster reports it once, not once per agent.
    """

    tools: tuple[str, ...] = ()
    disallowed: tuple[str, ...] = ()
    error: str | None = None
    parser_unavailable: bool = False


def _yaml_tool_entries(value: object) -> list[str]:
    """One YAML value of `tools` / `disallowedTools` as a list of entries; ValueError if unreadable."""
    if value is None:
        return []
    if isinstance(value, str):
        return _split_list(value)
    if isinstance(value, list):
        out: list[str] = []
        for item in value:
            if not isinstance(item, str):
                raise ValueError(f"list item {item!r} is not a string")
            if len(_split_list(item)) > 1:
                raise ValueError(
                    f"list item {item!r} holds several comma-separated entries; "
                    "give each entry its own list item"
                )
            out.extend(_split_list(item))
        return out
    raise ValueError("must be a comma-separated string or a list of strings")


def parse_frontmatter_tools(text: str) -> FrontmatterTools:
    """Parse the `tools` / `disallowedTools` of an agent file as YAML. Never raises.

    No frontmatter (or an unclosed block) yields empty entries and no error:
    check 2 (`malformed-frontmatter`) already reports that file.
    """
    block = _frontmatter_block(text)
    if block is None:
        return FrontmatterTools()
    yaml_mod = _load_yaml()
    if yaml_mod is None:
        return FrontmatterTools(
            error="PyYAML is not importable, so tools / disallowedTools cannot be read as YAML",
            parser_unavailable=True,
        )
    try:
        data = _load_unique_key_yaml(yaml_mod, block)
    except Exception as exc:
        reason = str(exc).strip().splitlines()[0] if str(exc).strip() else type(exc).__name__
        return FrontmatterTools(error=f"frontmatter is not valid YAML ({reason})")
    if data is None:
        data = {}
    if not isinstance(data, dict):
        return FrontmatterTools(error="frontmatter is not a YAML mapping")
    parsed: dict[str, list[str]] = {}
    for key in ("tools", "disallowedTools"):
        try:
            parsed[key] = _yaml_tool_entries(data.get(key))
        except ValueError as exc:
            return FrontmatterTools(error=f"{key} {exc}")
    return FrontmatterTools(tuple(parsed["tools"]), tuple(parsed["disallowedTools"]))


def _agent_stem(filename: str) -> str:
    """The role name a file defines: its basename without the .md suffix."""
    base = os.path.basename(filename)
    return base[:-3] if base.endswith(".md") else base


def _referenced_agents(contract_text: str) -> set[str]:
    """Agent role names the contract references, as a set.

    Union of the explicit review-agent list and any backticked hyphenated token
    in the contract prose that names one of the known agent roster roles. We do
    NOT treat every hyphenated backtick as an agent (the contract also backticks
    things like `stash pop`); we intersect the scraped tokens with the actual
    agent files at the call site, and always include the review agents the
    contract's §10 hard-depends on.
    """
    found = set(CONTRACT_REVIEW_AGENTS)
    for m in _ROLE_RE.finditer(contract_text or ""):
        found.add(m.group(1))
    return found


# ---------------------------------------------------------------------------
# Pooled-server toolset pin (context-prefix diet P1.2, 2026-10-21).
#
# A slot wildcard (`mcp__playwright-NN__*`) grants whatever tools the pooled
# server exposes TODAY, so the checker pins the expected per-slot tool set of
# the server version the pool launches and compares what an agent's wildcard
# plus `disallowedTools` leaves it with against _BROWSER_ALLOWED_TOOLS. The
# pin is knowledge/playwright_toolset_pin.json; the version it must match is
# live-testing/browser_pool.py's _DEFAULT_MCP_VERSION. A version bump therefore
# fails check 10 until someone re-verifies the new version's tool set and
# re-pins it with REPIN_FLAG (see repin_playwright_toolset).
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ToolsetPin:
    """The pinned per-slot tool set (bare names) of one pooled-server version."""

    mcp_version: str
    tools: frozenset[str]


@dataclass(frozen=True)
class McpConfigSource:
    """One place that may define pool slot servers (a .mcp.json, or a scope of the client config).

    `text` is the content to check (JSON with an `mcpServers` object); `problem` is
    set INSTEAD when the place exists but could not be read or understood (unreadable
    file, invalid JSON in the client config, a registry entry with no root), so it is
    reported and never skipped. A place that does not exist at all (a registered repo
    not cloned on this machine, a repo with no .mcp.json) defines no slot servers and
    produces no source.
    """

    label: str
    path: str
    text: str | None = None
    problem: str | None = None


@dataclass(frozen=True)
class ToolsetContext:
    """What check 10 needs to judge a slot wildcard.

    `pin` is None when the pin file is missing or malformed; `default_version`
    is None when browser_pool.py's constant cannot be read. `slot_sources` are
    the .mcp.json files that define the slot servers (see build_slot_sources);
    None means they could not be enumerated (the repo registry is unreadable) or
    the caller did not supply them, which is a finding whenever an agent holds a
    slot wildcard, because that grant is only as safe as the servers behind it.
    All are inputs, so check_consistency stays pure when a caller passes its own.
    """

    pin: ToolsetPin | None
    default_version: str | None
    slot_sources: tuple[McpConfigSource, ...] | None = None


_TOOL_NAME_RE = re.compile(r"^browser_[a-z0-9_]+$")


def parse_toolset_pin(text: str) -> ToolsetPin | None:
    """Parse a pin file's text; None for anything not well formed. Never raises."""
    try:
        data = json.loads(text)
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    version = data.get("mcp_version")
    tools = data.get("tools")
    if not isinstance(version, str) or not version.strip():
        return None
    if not isinstance(tools, list) or not tools:
        return None
    if not all(isinstance(t, str) and _TOOL_NAME_RE.match(t) for t in tools):
        return None
    return ToolsetPin(version.strip(), frozenset(tools))


def read_default_mcp_version(browser_pool_text: str) -> str | None:
    """The string bound to _DEFAULT_MCP_VERSION at module level, or None.

    Parsed with `ast`, never imported: browser_pool.py is a CLI with side
    effects at import time we have no business triggering from a validator.
    """
    try:
        tree = ast.parse(browser_pool_text)
    except Exception:
        return None
    for node in tree.body:
        targets: list[ast.expr] = []
        value: ast.expr | None = None
        if isinstance(node, ast.Assign):
            targets, value = list(node.targets), node.value
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            targets, value = [node.target], node.value
        if not any(isinstance(t, ast.Name) and t.id == _VERSION_CONSTANT for t in targets):
            continue
        if isinstance(value, ast.Constant) and isinstance(value.value, str) and value.value.strip():
            return value.value.strip()
    return None


def _read_text_or_none(path: str) -> str | None:
    """File content, or None when it cannot be read ("" stays "": an empty file exists)."""
    try:
        with open(path, encoding="utf-8") as fh:
            return fh.read()
    except Exception:
        return None


def client_config_path() -> str:
    """The Claude Code client's own config, `~/.claude.json` (a test seam: tests replace this)."""
    return os.path.join(os.path.expanduser("~"), ".claude.json")


def _client_config_sources(path: str) -> list[McpConfigSource]:
    """Sources for the slot servers declared in the client config, read-only.

    `claude mcp add -s user` writes `mcpServers` at the top level of `~/.claude.json`
    and `-s local` writes `projects.<path>.mcpServers`; neither lives in any .mcp.json,
    so a `playwright-NN` server added that way (with `--caps`, or an unpinned package)
    would otherwise sit outside every file this check reads. Only the `playwright-NN`
    entries are copied out (their env values are never printed: findings name the
    variable, never the value). An absent file is no sources; a present file that
    cannot be read or is not the expected shape is a finding.
    """
    if not os.path.exists(path):
        return []
    text = _read_text_or_none(path)
    if text is None:
        return [McpConfigSource("client config", path, problem="exists but is unreadable")]
    try:
        data = json.loads(text)
    except Exception:
        return [McpConfigSource("client config", path, problem="is not valid JSON")]
    if not isinstance(data, dict):
        return [McpConfigSource("client config", path, problem="top level is not a JSON object")]
    out: list[McpConfigSource] = []

    def scope(label: str, raw: object) -> None:
        if raw is None:
            return
        if isinstance(raw, dict):
            slots = {n: v for n, v in raw.items() if _NUMBERED_SERVER_NAME_RE.match(str(n))}
            if not slots:
                return
            body: dict[str, object] = {"mcpServers": slots}
        else:
            body = {"mcpServers": raw}  # not an object: _slot_server_findings reports that
        out.append(McpConfigSource(label, path, json.dumps(body)))

    scope("client config, user scope (mcpServers)", data.get("mcpServers"))
    projects = data.get("projects")
    if projects is not None and not isinstance(projects, dict):
        out.append(McpConfigSource("client config", path, problem="'projects' is not a JSON object"))
    elif isinstance(projects, dict):
        for project in sorted(projects, key=str):
            entry = projects[project]
            if isinstance(entry, dict):
                scope(f"client config, local scope of project {project} (projects.<path>.mcpServers)", entry.get("mcpServers"))
    return out


def build_slot_sources(
    registry_text: str | None, claude_dir: str, client_config: str | None = None
) -> tuple[McpConfigSource, ...] | None:
    """Every place that defines pool slot servers, ready to check.

    - One source per entry of the repo registry (`repos.<slug>.root`, `~` expanded,
      exactly as find_worktree_agent_twins() and agentarch_metric_check.py resolve it)
      reading `<root>/.mcp.json`, plus `<claude_dir>/.mcp.json`, each only when it
      exists. A registered repo that is not cloned on this machine, or a repo with no
      .mcp.json, defines no slot servers and is skipped: the registry names repos, not
      requirements, and a machine without one clone must still be able to commit. A
      .mcp.json that EXISTS but cannot be read (or later fails to parse) is a finding.
    - The client config's user and local scopes (`client_config`, default
      `client_config_path()`), via _client_config_sources.

    Returns None when `registry_text` is None or not a registry (the caller's
    fail-closed signal for a wildcard roster). `registry_text` is supplied by the
    caller so the pre-commit ratchet can pass the STAGED registry; the files named
    above live outside any commit and are read live, read-only. Never raises.
    """
    if registry_text is None:
        return None
    try:
        data = json.loads(registry_text)
    except Exception:
        return None
    repos = data.get("repos") if isinstance(data, dict) else None
    if not isinstance(repos, dict):
        return None
    sources: list[McpConfigSource] = []
    seen: set[str] = set()

    def add(label: str, path: str) -> None:
        real = os.path.realpath(path)
        if real in seen or not os.path.exists(path):
            return  # already read, or absent: nothing defined here
        seen.add(real)
        text = _read_text_or_none(path)
        if text is None:
            sources.append(McpConfigSource(label, path, problem=f"{MCP_CONFIG_NAME} exists but is unreadable"))
        else:
            sources.append(McpConfigSource(label, path, text))

    for slug in sorted(repos, key=str):
        entry = repos[slug]
        root = None if not isinstance(entry, dict) else entry.get("root")
        label = f"registered repo '{slug}'"
        if not (isinstance(root, str) and root):
            sources.append(
                McpConfigSource(label, REPO_REGISTRY_REL, problem="registry entry has no 'root' path")
            )
            continue
        add(label, os.path.join(os.path.expanduser(root), MCP_CONFIG_NAME))
    add("runtime", os.path.join(claude_dir, MCP_CONFIG_NAME))
    sources.extend(_client_config_sources(client_config or client_config_path()))
    return tuple(sources)


def toolset_context_from_texts(
    pin_text: str | None,
    browser_pool_text: str | None,
    registry_text: str | None,
    claude_dir: str,
) -> ToolsetContext:
    """A ToolsetContext from explicit file CONTENT, so a caller can judge what it will land.

    The pre-commit ratchet passes the staged (else HEAD) blobs here; None for a
    text means "unreadable", which yields a pin / version / source set that
    check_consistency then refuses to vouch for (fail closed). Never raises.
    """
    return ToolsetContext(
        parse_toolset_pin(pin_text or ""),
        read_default_mcp_version(browser_pool_text or ""),
        build_slot_sources(registry_text, claude_dir),
    )


def load_toolset_context(claude_dir: str) -> ToolsetContext:
    """Read the pin, the pooled server's version and the slot sources under `claude_dir` (live files)."""
    return toolset_context_from_texts(
        _read_text_or_none(os.path.join(claude_dir, TOOLSET_PIN_REL)),
        _read_text_or_none(os.path.join(claude_dir, BROWSER_POOL_REL)),
        _read_text_or_none(os.path.join(claude_dir, REPO_REGISTRY_REL)),
        claude_dir,
    )


def _unrecognized_playwright_reasons(tools: list[str], disallowed: list[str]) -> list[str]:
    """Fail-closed reasons for entries naming a playwright server in a shape nothing here verifies.

    An entry that mentions `mcp__playwright` (any case) must be EXACTLY a slot wildcard
    `mcp__playwright-NN__*` or a slot tool `mcp__playwright-NN__<tool>`, NN in 01-06.
    Anything else (a quoted item inside a comma string, a bare server name, a narrower
    glob, a differently-cased or padded name) is refused, in `tools:` and in
    `disallowedTools:` alike: the grant rules cannot read it, so it must not pass as
    "no playwright grant". Entries the forbidden-grant rules already name (the bare
    unpooled server, a non-slot wildcard, JS evaluation, adhoc) are left to those
    reasons so the message is not said twice. Pure.
    """
    reasons: list[str] = []
    for where, entries in (("tools", tools), ("disallowedTools", disallowed)):
        odd = sorted(
            {
                e
                for e in entries
                if _PLAYWRIGHT_ENTRY_RE.search(e)
                and not _SLOT_WILDCARD_RE.match(e)
                and not _SLOT_TOOL_RE.match(e)
                and not (
                    where == "tools"
                    and (_UNSAFE_BROWSER_GRANT_RE.search(e) or _BARE_UNPOOLED_SERVER_RE.search(e))
                )
            }
        )
        if odd:
            reasons.append(
                f"unrecognized playwright entr{'ies' if len(odd) > 1 else 'y'} in {where}: "
                f"{', '.join(repr(e) for e in odd[:4])}{' …' if len(odd) > 4 else ''} "
                f"(only exactly mcp__playwright-NN__* or mcp__playwright-NN__<tool>, NN in "
                f"01-06, is accepted; a quoted item, bare server name or other glob may "
                f"grant a whole server)"
            )
    return reasons


def _slot_wildcard_reasons(
    tools: list[str], disallowed: list[str], toolset: ToolsetContext
) -> list[str]:
    """Why each `mcp__playwright-NN__*` entry in `tools` is not acceptable.

    One reason string per failing slot (plus one for a pin/version that cannot
    vouch for any wildcard at all). A slot passes when the agent's disallowedTools
    names, for that same NN, exactly _BROWSER_DENIED_TOOLS, and the pinned set
    minus those denials is exactly _BROWSER_ALLOWED_TOOLS. Pure; empty list = fine.
    """
    slots = sorted({m.group(1) for t in tools for m in [_SLOT_WILDCARD_RE.match(t)] if m})
    if not slots:
        return []
    pin = toolset.pin
    if pin is None:
        return [
            f"slot wildcard {', '.join(f'mcp__playwright-{n}__*' for n in slots[:3])}"
            f"{' …' if len(slots) > 3 else ''} cannot be verified: "
            f"{TOOLSET_PIN_REL} is missing or malformed"
        ]
    if toolset.default_version is None:
        return [
            f"slot wildcard cannot be verified: {BROWSER_POOL_REL} {_VERSION_CONSTANT} "
            f"is unreadable, so the pin (version {pin.mcp_version}) cannot be confirmed current"
        ]
    if toolset.default_version != pin.mcp_version:
        # The stale-pin Problem is raised once for the whole roster; a wildcard
        # judged against a stale pin would only restate it per slot.
        return []
    denied_by_slot: dict[str, set[str]] = {}
    for entry in disallowed:
        m = _SLOT_TOOL_RE.match(entry)
        if m:
            denied_by_slot.setdefault(m.group(1), set()).add(m.group(2))
    reasons: list[str] = []
    for nn in slots:
        denials = denied_by_slot.get(nn, set())
        effective = pin.tools - denials
        gaps: list[str] = []
        missing = sorted(_BROWSER_DENIED_TOOLS - denials)
        if missing:
            gaps.append(f"does not deny {', '.join(missing)}")
        unknown = sorted(denials - pin.tools)
        if unknown:
            gaps.append(f"denies {', '.join(unknown)}, which is not in the pinned toolset")
        over = sorted((_BROWSER_ALLOWED_TOOLS - effective) & denials)
        if over:
            gaps.append(f"denies {', '.join(over)}, which the least-privilege grant must keep")
        # A pinned tool outside both sets (new in this server version) reaches the
        # effective grant through the wildcard unless it is denied.
        gained = sorted(effective - _BROWSER_ALLOWED_TOOLS - set(missing))
        if gained:
            gaps.append(
                f"effective grant gains {', '.join(gained)} (pinned toolset has tools "
                f"outside the {len(_BROWSER_ALLOWED_TOOLS)}-tool allowlist)"
            )
        lost = sorted(_BROWSER_ALLOWED_TOOLS - pin.tools)
        if lost:
            gaps.append(f"effective grant loses {', '.join(lost)} (absent from the pinned toolset)")
        if gaps:
            reasons.append(f"slot {nn} wildcard mcp__playwright-{nn}__*: {'; '.join(gaps)}")
    return reasons


def stale_pin_problem(toolset: ToolsetContext) -> Problem | None:
    """The one Problem raised when the pooled server's version differs from the pin."""
    pin = toolset.pin
    if pin is None or toolset.default_version is None:
        return None
    if pin.mcp_version == toolset.default_version:
        return None
    return Problem(
        "browser-grant-not-least-privilege",
        f"playwright toolset pin is stale: {BROWSER_POOL_REL} {_VERSION_CONSTANT} is "
        f"'{toolset.default_version}' but {TOOLSET_PIN_REL} pins '{pin.mcp_version}'. "
        f"Re-verify the per-slot tool set of the new version, then re-pin with "
        f"`python3 hooks/sync_agent_rules.py {REPIN_FLAG} --from-transcript <jsonl>` "
        f"from a session started after the version change (the pin is a write-gated file: "
        f"the operator approves the write)",
    )


# Options / environment variables of @playwright/mcp that widen the tool set past the
# default one the pin records. `--caps` is the switch the trust review named (B3);
# `--config` loads a file whose "capabilities" do the same, and the PLAYWRIGHT_MCP_*
# names are those same switches through the environment.
_TOOL_WIDENING_FLAGS = ("--caps", "--config")
_TOOL_WIDENING_ENV = ("PLAYWRIGHT_MCP_CAPS", "PLAYWRIGHT_MCP_CONFIG")
_SLOT_DRIFT_KIND = "playwright-slot-server-drift"
# A numbered `playwright-NN` server outside the six real slots (01-06) is configured: the
# pool was re-ruled 12 -> 6 on 2026-10-21 (GH OtherApp #nnnn item 6), so `-07`..`-12` (and any
# other two-digit number) are servers nothing in the pool will ever lease or reap.
_RETIRED_SLOT_KIND = "retired-slot-server-configured"


def _slot_entry_reasons(entry: object, pin_version: str) -> list[str]:
    """Why one `playwright-NN` server entry does not run the pinned toolset. Pure."""
    if not isinstance(entry, dict):
        return ["entry is not a JSON object"]
    tokens: list[str] = []
    command = entry.get("command")
    if isinstance(command, str):
        try:
            tokens.extend(shlex.split(command))
        except ValueError:
            tokens.append(command)
    args = entry.get("args", [])
    if not isinstance(args, list) or not all(isinstance(a, str) for a in args):
        return ["args is not a list of strings, so the launched package cannot be read"]
    tokens.extend(args)

    reasons: list[str] = []
    versions: set[str] = set()
    found = unpinned = False
    for tok in tokens:
        if tok == _MCP_PACKAGE:
            found = unpinned = True
        elif tok.startswith(_MCP_PACKAGE + "@"):
            found = True
            version = tok[len(_MCP_PACKAGE) + 1 :]
            if version:
                versions.add(version)
            else:
                unpinned = True
    if not found:
        reasons.append(
            f"does not launch {_MCP_PACKAGE}, so its version cannot be confirmed against the pin"
        )
    if unpinned:
        reasons.append(f"runs {_MCP_PACKAGE} unpinned (no @<version>)")
    for version in sorted(versions):
        if version != pin_version:
            reasons.append(f"runs {_MCP_PACKAGE}@{version}")
    for flag in _TOOL_WIDENING_FLAGS:
        if any(tok == flag or tok.startswith(flag + "=") for tok in tokens):
            reasons.append(f"passes {flag} (adds tools beyond the pinned set)")
    env = entry.get("env")
    if isinstance(env, dict):
        for name in _TOOL_WIDENING_ENV:
            if name in env:
                reasons.append(f"sets {name} (adds tools beyond the pinned set)")
    return reasons


def _retired_slot_servers(text: str) -> list[str]:
    """The numbered `playwright-NN` servers outside the six real slots (01-06) in one
    .mcp.json's text, sorted. Pure. Text that is not JSON (or has no usable `mcpServers`
    object) yields none: _slot_server_findings already reports that shape."""
    try:
        data = json.loads(text)
    except Exception:
        return []
    servers = data.get("mcpServers") if isinstance(data, dict) else None
    if not isinstance(servers, dict):
        return []
    return sorted(
        str(name)
        for name in servers
        if _NUMBERED_SERVER_NAME_RE.match(str(name))
        and not _REAL_SLOT_SERVER_NAME_RE.match(str(name))
    )


def _retired_slot_problems(toolset: ToolsetContext) -> list[Problem]:
    """One `retired-slot-server-configured` problem per source that configures a numbered
    server outside 01-06, naming the source (repo) and the servers. Pure. Independent of
    the pin: a retired server is configured whatever version it runs."""
    problems: list[Problem] = []
    for src in toolset.slot_sources or ():
        if src.problem is not None:
            continue
        names = _retired_slot_servers(src.text or "")
        if names:
            problems.append(
                Problem(
                    _RETIRED_SLOT_KIND,
                    f"{src.label} ({src.path}) configures {', '.join(names)}, which "
                    f"{'is' if len(names) == 1 else 'are'} not a pool slot: the pool has "
                    f"exactly six slots, playwright-01..playwright-06 (re-ruled from 12 on "
                    f"2026-10-21, GH OtherApp #nnnn item 6), and nothing leases or reaps any "
                    f"other numbered server. Remove "
                    f"{'it' if len(names) == 1 else 'them'} from that file (a runtime-format file: "
                    f"`browser_pool.py gen-config --write --out <file>`; a repo with its own "
                    f"pool script: regenerate with that script).",
                )
            )
    return problems


def _slot_server_findings(text: str, pin_version: str) -> list[str]:
    """Findings for every numbered `playwright-NN` server in one .mcp.json's text. Pure.

    Every two-digit NN is judged, the retired 07-12 included (they are also reported
    on their own by _retired_slot_problems).

    Servers sharing a finding are listed under it once, e.g.
    `runs @playwright/mcp@0.0.77: playwright-01, playwright-02`.
    """
    try:
        data = json.loads(text)
    except Exception:
        return ["is not valid JSON"]
    if not isinstance(data, dict):
        return ["top level is not a JSON object"]
    servers = data.get("mcpServers")
    if servers is None:
        return []
    if not isinstance(servers, dict):
        return ["'mcpServers' is not a JSON object"]
    by_reason: dict[str, list[str]] = {}
    for name in sorted(servers):
        if not _NUMBERED_SERVER_NAME_RE.match(str(name)):
            continue
        for reason in _slot_entry_reasons(servers[name], pin_version):
            by_reason.setdefault(reason, []).append(str(name))
    return [f"{reason}: {', '.join(names)}" for reason, names in by_reason.items()]


def slot_server_problems(toolset: ToolsetContext, wildcard_in_use: bool) -> list[Problem]:
    """Problems with the CONFIGURED slot servers versus the toolset pin (trust review B3). Pure.

    The pin records the tool set of one @playwright/mcp version; nothing else
    ties it to the servers that are really launched. Every numbered `playwright-NN`
    entry in every source (the six real slots 01-06 and any retired 07-12 still
    configured) must run exactly the pin's version and widen nothing (`--caps` and
    friends); a source that could not be located or read is its own finding. A numbered
    server outside 01-06 is ALSO its own finding (`retired-slot-server-configured`,
    naming the source and the servers), reported whether or not a pin is usable. When
    no sources are available at all (`slot_sources` None) the drift finding is raised
    only while an agent holds a slot wildcard, the grant that rests on the pin matching
    those servers. With no usable pin the wildcard reasons already say so, and there
    is nothing to compare against.
    """
    pin = toolset.pin
    retired = _retired_slot_problems(toolset)
    if pin is None:
        return retired
    if toolset.slot_sources is None:
        if not wildcard_in_use:
            return []
        return [
            Problem(
                _SLOT_DRIFT_KIND,
                f"an agent holds a slot wildcard (mcp__playwright-NN__*) but the playwright slot "
                f"servers could not be located to confirm they run the pinned version "
                f"{pin.mcp_version} ({REPO_REGISTRY_REL} is unreadable, or no slot-server "
                f"definitions were supplied)",
            )
        ]
    problems: list[Problem] = []
    for src in toolset.slot_sources:
        if src.problem is not None:
            problems.append(
                Problem(
                    _SLOT_DRIFT_KIND,
                    f"{src.label} ({src.path}): {src.problem}, so its playwright slot servers "
                    f"cannot be checked against the toolset pin ({pin.mcp_version})",
                )
            )
            continue
        findings = _slot_server_findings(src.text or "", pin.mcp_version)
        if findings:
            problems.append(
                Problem(
                    _SLOT_DRIFT_KIND,
                    f"{src.label} ({src.path}): slot servers do not match the toolset pin "
                    f"{TOOLSET_PIN_REL} ({pin.mcp_version}): {'; '.join(findings)}",
                )
            )
    return problems + retired


# ---------------------------------------------------------------------------
# The contract CORPUS (context-prefix diet B2, 2026-10-21).
#
# The operating contract is CLAUDE.md PLUS the files its text was relocated into
# (claude_md_rule_net._RELOCATION_FILES: knowledge/contract/NN_*.md, the history
# files, the topical docs). Once CLAUDE.md is a pointer index, the CSA_* switch
# names, scripts/*.sh helpers and agent roles the roster cites live in those
# files, so checks 1, 6 and 7 read the corpus, never CLAUDE.md alone (a headings-only
# index otherwise raised script-path-drift on every agent that cites gh_issue.sh).
#
# The corpus is built INSIDE check_consistency from a content provider
# (`path relative to the runtime root -> text, or None when it cannot be read`).
# Its default reads the live tree; the pre-commit ratchet passes one that reads what
# the commit LANDS (staged, else HEAD), so a relocation file is judged as it will be
# committed, not as a peer has since left it on disk. A relocation file that cannot
# be read, or a registry that cannot be enumerated, is a finding: it is never
# silently skipped, because the corpus shrinking quietly is exactly how a real
# drift would pass.
# ---------------------------------------------------------------------------

# The module that declares the relocation files. Its landing text is read through the
# provider and parsed with `ast` (as browser_pool.py's version constant is), so a
# commit is judged against the registry it lands. The lazy import of the module is a
# fallback ONLY for the live default read (no provider supplied); with a supplied
# provider an unreadable registry is a finding, never the working-tree module.
RULE_NET_REL = os.path.join("hooks", "claude_md_rule_net.py")
_RELOCATION_CONSTANT = "_RELOCATION_FILES"
ContentProvider = Callable[[str], "str | None"]


def file_content_provider(root: str) -> ContentProvider:
    """A provider that reads `<root>/<rel>` live; None when the file cannot be read."""

    def provide(rel: str) -> str | None:
        return _read_text_or_none(os.path.join(root, rel))

    return provide


def read_relocation_files(rule_net_text: str) -> tuple[str, ...] | None:
    """The tuple bound to _RELOCATION_FILES at module level in `rule_net_text`, or None.

    Parsed with `ast`, never executed. None for anything that is not a literal
    sequence of non-empty strings (the caller then falls back to importing it).
    """
    try:
        tree = ast.parse(rule_net_text)
    except Exception:
        return None
    for node in tree.body:
        targets: list[ast.expr] = []
        value: ast.expr | None = None
        if isinstance(node, ast.Assign):
            targets, value = list(node.targets), node.value
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            targets, value = [node.target], node.value
        if value is None or not any(
            isinstance(t, ast.Name) and t.id == _RELOCATION_CONSTANT for t in targets
        ):
            continue
        try:
            declared = ast.literal_eval(value)
        except Exception:
            return None
        return _clean_relocation_files(declared)
    return None


def _clean_relocation_files(declared: object) -> tuple[str, ...] | None:
    if not isinstance(declared, (tuple, list)):
        return None
    if not all(isinstance(rel, str) and rel.strip() for rel in declared):
        return None
    return tuple(declared)


def relocation_files(
    provider: ContentProvider, allow_live_import: bool = False
) -> tuple[tuple[str, ...], Problem | None]:
    """The registered relocation files, or a Problem saying they cannot be enumerated.

    The registry is the provider's copy of hooks/claude_md_rule_net.py, read with `ast`.
    Only when the CALLER supplied no provider (`allow_live_import`: the default live-tree
    read) may an unreadable or non-literal registry fall back to importing the module
    from this runtime's hooks/. A caller that supplied a provider is judging specific
    content (the pre-commit ratchet: what the commit lands); importing the working-tree
    module for it would judge the commit against a file it does not carry, so there an
    unreadable registry is `contract-corpus-unavailable`, never a fallback.
    """
    text = provider(RULE_NET_REL)
    declared = read_relocation_files(text) if text is not None else None
    if declared is not None:
        return declared, None
    if not allow_live_import:
        return (), Problem(
            "contract-corpus-unavailable",
            f"cannot enumerate the contract's relocation files: the supplied content for "
            f"{RULE_NET_REL} is missing or does not declare {_RELOCATION_CONSTANT} as a literal "
            f"list of paths (claude_md_rule_net is not imported for supplied content); script, "
            f"env-var and agent references that live outside CLAUDE.md cannot be verified",
        )
    try:
        import claude_md_rule_net  # lazy: a sibling in hooks/, only needed here

        declared = _clean_relocation_files(getattr(claude_md_rule_net, _RELOCATION_CONSTANT))
    except Exception as exc:
        return (), Problem(
            "contract-corpus-unavailable",
            f"cannot enumerate the contract's relocation files: {RULE_NET_REL} is unreadable or "
            f"does not declare {_RELOCATION_CONSTANT} as a literal list of paths, and importing "
            f"claude_md_rule_net failed "
            f"({type(exc).__name__}: {exc}); script, env-var and agent references that live "
            f"outside CLAUDE.md cannot be verified",
        )
    if declared is None:
        return (), Problem(
            "contract-corpus-unavailable",
            f"claude_md_rule_net.{_RELOCATION_CONSTANT} is not a sequence of file paths, so the "
            f"contract's relocation files cannot be enumerated",
        )
    return declared, None


def build_contract_corpus(
    contract_text: str, provider: ContentProvider, allow_live_import: bool = False
) -> tuple[str, list[Problem]]:
    """CLAUDE.md text plus every registered relocation file's text, and the findings.

    `contract_text` is the CLAUDE.md the caller is judging (the staged blob, for the
    ratchet); every other file comes from `provider`. Order-stable. A registered file
    the provider cannot supply is a `contract-corpus-file-missing` finding.
    """
    declared, unavailable = relocation_files(provider, allow_live_import)
    problems: list[Problem] = [unavailable] if unavailable is not None else []
    parts: list[str] = [contract_text or ""]
    for rel in declared:
        text = provider(rel)
        if text is None:
            problems.append(
                Problem(
                    "contract-corpus-file-missing",
                    f"relocation file '{rel}' (registered in claude_md_rule_net.{_RELOCATION_CONSTANT}) "
                    f"is missing or unreadable, so the contract text relocated into it cannot be "
                    f"read when checking the agents' script, env-var and agent references",
                )
            )
            continue
        parts.append(text)
    return "\n".join(parts), problems


# ---------------------------------------------------------------------------
# The PURE decision function — takes text, returns problems. No IO.
# ---------------------------------------------------------------------------


def check_consistency(
    contract_text: str,
    agents: list[tuple[str, str]],
    toolset: ToolsetContext | None = None,
    corpus_provider: ContentProvider | None = None,
) -> list[Problem]:
    """Return the consistency problems between the contract and the agent defs.

    `agents` is a list of (filename, text) pairs. Deterministic and order-stable;
    its only IO is through the inputs the caller can replace (`toolset`,
    `corpus_provider`). An empty return means the contract and agents are mutually
    consistent.

    `contract_text` is CLAUDE.md. Checks 1, 6 and 7 read the CONTRACT CORPUS: that
    text plus every file in claude_md_rule_net._RELOCATION_FILES, supplied by
    `corpus_provider` (`relative path -> text | None`; see build_contract_corpus).
    A caller that passes none gets the live tree under this file's runtime root, so
    the existing callers keep working; the pre-commit ratchet passes one that reads
    what the commit lands.

    `toolset` is the pooled-server pin plus the version it must match (check
    10's slot-wildcard rule). A caller that passes none gets the runtime's own
    (read once from this file's runtime root), so the two-argument callers keep
    working; tests pass an explicit one.

    Checks (all read-only — this never proposes a rewrite):
      1. referenced-agent-missing — a role the contract names has no agent file.
      2. malformed-frontmatter    — an agent file has no parseable `name:`.
      3. name-mismatch            — frontmatter name != filename stem.
      4. missing-contract-anchor  — agent does not reference ~/.claude/CLAUDE.md.
      5. model-drift              — a contract-declared Opus agent isn't `opus`
                                     (or, for the FABLE_AGENTS subset, isn't
                                     `fable`).
      6. env-var-drift            — agent names a CSA_* var the contract doesn't.
      7. script-path-drift        — agent names a scripts/*.sh the contract doesn't.
      8. worker-model-drift       — a non-review agent has no model pin, or is
                                     pinned to opus (§10: opus is reserved for the
                                     two review boundaries, never a worker default).
      9. deferred-tools-without-toolsearch — agent is granted deferred MCP
                                     pool-slot tools (mcp__playwright…) but not
                                     ToolSearch, so it can load none of them (#nnnn).
     10. browser-grant-not-least-privilege — a playwright-granted agent holds a
                                     wildcard on a non-numbered server,
                                     browser_evaluate /
                                     browser_run_code_unsafe, the unleased
                                     playwright-adhoc server, or the bare
                                     unpooled `mcp__playwright__` server (no
                                     slot suffix — never a leasable pool slot,
                                     it lives in ~/.claude.json, which
                                     browser_pool.py never generates or
                                     prunes) (CLAUDE.md §12: with no origin
                                     flag on the slots, the grant is part of
                                     the boundary). A numbered-slot wildcard
                                     `mcp__playwright-NN__*` is accepted only
                                     when the same agent's `disallowedTools`
                                     denies, for that NN, exactly
                                     _BROWSER_DENIED_TOOLS and the pinned
                                     toolset minus those denials is exactly
                                     _BROWSER_ALLOWED_TOOLS; it also fails
                                     once, roster-wide, while
                                     browser_pool.py's _DEFAULT_MCP_VERSION
                                     differs from the pin's mcp_version
                                     (re-pin with REPIN_FLAG). The slot is one
                                     of the six real ones, 01-06. Every
                                     `tools:` / `disallowedTools:` entry that
                                     mentions `mcp__playwright` must be exactly
                                     `mcp__playwright-NN__*` or
                                     `mcp__playwright-NN__<tool>`: a quoted item
                                     in a comma string, a bare server name
                                     (`mcp__playwright-01`) or a narrower glob is
                                     refused, never ignored.
     10b. playwright-slot-server-drift — (roster-wide, with the pin) a
                                     configured numbered `playwright-NN` server
                                     (every two-digit NN, the retired 07-12
                                     included) in
                                     any registered repo's .mcp.json, the
                                     runtime's .mcp.json, or the client config's
                                     user / local scope (`~/.claude.json`) runs a
                                     different or unpinned @playwright/mcp, or
                                     passes --caps / --config; a .mcp.json that
                                     exists but cannot be read, or a client
                                     config that is not valid JSON, is a finding
                                     too. A repo not cloned here, or with no
                                     .mcp.json, defines no slot servers and is
                                     skipped.
     10b2. retired-slot-server-configured — (roster-wide, same sources as 10b)
                                     a numbered `playwright-NN` server outside
                                     01-06 (the pool was re-ruled 12 -> 6) is
                                     configured; the finding names the source
                                     (repo) and the servers. Reported whether or
                                     not the pin is usable.
     10c. frontmatter-unparsable / frontmatter-parser-unavailable — an agent's
                                     `tools:` / `disallowedTools:` cannot be
                                     read as YAML (invalid YAML, duplicate key,
                                     wrong type) or PyYAML is not importable;
                                     the grants are never read by string
                                     splitting instead.
     10d. contract-corpus-unavailable / contract-corpus-file-missing — the
                                     relocation files cannot be enumerated, or a
                                     registered one cannot be read, so checks 1,
                                     6 and 7 would run on a shrunken corpus.
     11. omit-on-writer          — agent sets omitClaudeMd: true but can write,
                                     dispatch, or must judge the contract (P4).
     12. omit-missing-secrets-line — agent sets omitClaudeMd: true but its body
                                     lacks OMIT_SECRETS_LINE word for word (the
                                     contract's secrets rules are not loaded for
                                     it, so that line is its only copy) (P4).

    Not here on purpose: check_memory_index_seats() is REPORT-ONLY (the project-
    memory Read-FIRST item on the omit-mode seats), so it never joins this list,
    which the pre-commit ratchet blocks on.
    """
    problems: list[Problem] = []

    if toolset is None:
        toolset = load_toolset_context(_RUNTIME_ROOT)
    stale = stale_pin_problem(toolset)
    if stale is not None:
        problems.append(stale)

    # Every agent's tool grants, read as YAML once and in the same (sorted) order as the
    # per-agent loop below. PyYAML missing is ONE roster-wide finding (fail closed).
    ordered_agents = sorted(agents, key=lambda p: p[0])
    parsed_tools = [parse_frontmatter_tools(text or "") for _fn, text in ordered_agents]
    if any(pt.parser_unavailable for pt in parsed_tools):
        problems.append(
            Problem(
                "frontmatter-parser-unavailable",
                "PyYAML is not importable, so no agent's tools / disallowedTools can be read "
                "as YAML and the browser-grant checks cannot run; install PyYAML "
                "(`python3 -m pip install pyyaml`) rather than relying on string splitting",
            )
        )
    wildcard_in_use = any(_SLOT_WILDCARD_RE.match(t) for pt in parsed_tools for t in pt.tools)
    problems.extend(slot_server_problems(toolset, wildcard_in_use))

    # The contract corpus (CLAUDE.md + the registered relocation files), built here so
    # no caller can forget a file; checks 1, 6 and 7 read it, not CLAUDE.md alone.
    live_default = corpus_provider is None
    if corpus_provider is None:
        corpus_provider = file_content_provider(_RUNTIME_ROOT)
    contract_text, corpus_problems = build_contract_corpus(
        contract_text or "", corpus_provider, allow_live_import=live_default
    )
    problems.extend(corpus_problems)
    contract_csa = set(_CSA_RE.findall(contract_text))
    contract_scripts = set(_SCRIPT_RE.findall(contract_text))

    # Build the set of role names that actually have a def file.
    existing_roles = {_agent_stem(fn) for fn, _ in agents}

    # (1) Every agent the contract references by role name must exist. We only
    # flag references that look like real roster roles: the hard-required review
    # agents, plus any scraped token that matches *some* existing agent-name
    # shape but is missing — i.e. a token the contract clearly means as an agent.
    referenced = _referenced_agents(contract_text)
    for role in sorted(referenced):
        must_exist = role in CONTRACT_REVIEW_AGENTS
        if role in existing_roles:
            continue
        if must_exist:
            problems.append(
                Problem(
                    "referenced-agent-missing",
                    f"contract references review agent '{role}' but "
                    f"agents/{role}.md does not exist",
                )
            )

    # Per-agent checks. Sort by filename for stable output.
    for (filename, text), tools_parsed in zip(ordered_agents, parsed_tools):
        stem = _agent_stem(filename)
        text = text or ""
        fm = parse_frontmatter(text)
        name = fm.get("name", "")
        if tools_parsed.error and not tools_parsed.parser_unavailable:
            problems.append(
                Problem(
                    "frontmatter-unparsable",
                    f"agent '{filename}': {tools_parsed.error}; its tools / disallowedTools "
                    f"cannot be verified",
                )
            )

        # (2) malformed / missing frontmatter name.
        if not name:
            problems.append(
                Problem(
                    "malformed-frontmatter",
                    f"agent '{filename}' has no parseable frontmatter 'name'",
                )
            )
        # (3) name must equal filename stem.
        elif name != stem:
            problems.append(
                Problem(
                    "name-mismatch",
                    f"agent '{filename}' declares name '{name}' but filename stem is '{stem}'",
                )
            )

        # (4) contract anchor — every agent must tie back to the contract.
        if CONTRACT_ANCHOR not in text:
            problems.append(
                Problem(
                    "missing-contract-anchor",
                    f"agent '{filename}' does not reference the contract ({CONTRACT_ANCHOR})",
                )
            )

        # (5) model drift for the contract-declared Opus agents. FABLE_AGENTS
        # is a NARROWING subset of OPUS_AGENTS (operator directive,
        # 2026-09-19, permanent): each FABLE_AGENTS seat must be pinned literally
        # "fable", not "opus" — every other OPUS_AGENTS member is unchanged.
        if stem in OPUS_AGENTS:
            model = fm.get("model", "")
            required = "fable" if stem in FABLE_AGENTS else "opus"
            if model != required:
                problems.append(
                    Problem(
                        "model-drift",
                        f"contract declares '{stem}' a{'n' if required == 'opus' else ''} "
                        f"{required.capitalize()} agent but its frontmatter model is "
                        f"'{model or '<unset>'}'",
                    )
                )
        else:
            # (8) every non-review agent must declare an explicit, non-opus,
            # non-fable model. Unset silently inherits the dispatching
            # session's model (the exact mechanism a 2026-08-01 credit-burn
            # audit traced two weeks of accidental opus[1m]/xhigh spend
            # through); an explicit "opus" pin on a worker contradicts §10
            # ("opus reserved for the two review boundaries... never the
            # standing default"). "fable" (2x Opus 5 pricing) is
            # opus-tier-and-above, never a way to dodge this check — a worker
            # mutated to `model: fable` must be flagged exactly like a bare
            # `model: opus` worker would be (trust-architect finding H2,
            # 2026-09-19 fix round: this elif was blind to "fable" and let a
            # worker pinned fable produce zero sync problems).
            model = fm.get("model", "")
            if not model:
                problems.append(
                    Problem(
                        "worker-model-drift",
                        f"agent '{filename}' has no model pin — it will silently "
                        f"inherit the dispatching session's model instead of a "
                        f"fixed cheap default",
                    )
                )
            elif model in ("opus", "fable"):
                problems.append(
                    Problem(
                        "worker-model-drift",
                        f"agent '{filename}' is pinned to '{model}' but is not one of "
                        f"the contract's sanctioned Opus reviewers ({', '.join(OPUS_AGENTS)})",
                    )
                )

        # (6) env-var drift — a CSA_* the contract does not define.
        for var in sorted(set(_CSA_RE.findall(text))):
            if var not in contract_csa:
                problems.append(
                    Problem(
                        "env-var-drift",
                        f"agent '{filename}' names env var '{var}' which the "
                        f"contract does not define",
                    )
                )

        # (7) script-path drift — a scripts/*.sh the contract does not name.
        for script in sorted(set(_SCRIPT_RE.findall(text))):
            if script not in contract_scripts:
                problems.append(
                    Problem(
                        "script-path-drift",
                        f"agent '{filename}' references helper 'scripts/{script}' "
                        f"which the contract does not name",
                    )
                )

        # (9) deferred-tool grant without ToolSearch — the tools: line is a
        # permission grant, and a grant the agent cannot load is a false
        # capability claim the roster would otherwise carry silently.
        tools_list = list(tools_parsed.tools)
        disallowed_list = list(tools_parsed.disallowed)
        tools_line = ", ".join(tools_list)
        if _DEFERRED_TOOL_RE.search(tools_line) and not _TOOLSEARCH_RE.search(tools_line):
            problems.append(
                Problem(
                    "deferred-tools-without-toolsearch",
                    f"agent '{filename}' is granted deferred MCP pool-slot tools "
                    f"(mcp__playwright…) but not ToolSearch — it can load none of "
                    f"them (#nnnn)",
                )
            )

        # (10) least-privilege browser grant — the companion of (9): (9) asks
        # "can it load what it was granted"; (10) asks "was it granted only
        # what a pooled browser agent may hold". A numbered-slot wildcard
        # (`mcp__playwright-NN__*`) is judged by _slot_wildcard_reasons against
        # the pinned toolset and the agent's own `disallowedTools`; the stale-pin
        # Problem is raised once, before this loop. A bare `mcp__playwright__`
        # grant is flagged here too — it names a different, unpooled MCP
        # server (no isolation/origin flags; never a leasable pool slot, it
        # lives in ~/.claude.json, which browser_pool.py never generates or
        # prunes), independent of which specific tool within it is granted.
        # The gate checks both the (narrowed, hyphen-required) deferred-slot
        # regex AND the bare-unpooled regex directly — (9)'s deferred check is
        # deliberately narrower than this gate (the bare server loads eagerly,
        # so it never trips (9)), but (10) must still inspect a bare-only
        # grant with no numbered slot present at all.
        if (
            _DEFERRED_TOOL_RE.search(tools_line)
            or _BARE_UNPOOLED_SERVER_RE.search(tools_line)
            or any(_PLAYWRIGHT_ENTRY_RE.search(e) for e in (*tools_list, *disallowed_list))
        ):
            bad = sorted({m.group(0) for m in _UNSAFE_BROWSER_GRANT_RE.finditer(tools_line)})
            reasons: list[str] = []
            if bad:
                reasons.append(
                    f"wildcard / JS-eval / adhoc: {', '.join(bad[:4])}"
                    f"{' …' if len(bad) > 4 else ''}"
                )
            if _BARE_UNPOOLED_SERVER_RE.search(tools_line):
                reasons.append(
                    "bare-unpooled-server: mcp__playwright__ is the global, "
                    "unslotted MCP server — never a leasable pool slot; it "
                    "lives in ~/.claude.json, which browser_pool.py never "
                    "generates or prunes — use a numbered "
                    "mcp__playwright-NN__ slot instead"
                )
            reasons.extend(_unrecognized_playwright_reasons(tools_list, disallowed_list))
            reasons.extend(_slot_wildcard_reasons(tools_list, disallowed_list, toolset))
            if reasons:
                problems.append(
                    Problem(
                        "browser-grant-not-least-privilege",
                        f"agent '{filename}' holds a browser grant the contract forbids "
                        f"for a pooled agent ({'; '.join(reasons)})",
                    )
                )

        # (11) omit-on-writer (P4, 2026-10-14): `omitClaudeMd: true` drops every
        # CLAUDE.md layer AND project memory from the agent's context. That is
        # safe only for findings-only agents. An agent that can write, dispatch,
        # commit or judge contract compliance must keep the contract loaded.
        if _omits_claude_md(fm):
            if tools_line.strip():
                writer_tools = sorted(
                    t
                    for t in _OMIT_FORBIDDEN_TOOLS
                    if re.search(rf"(?<![\w-]){t}(?![\w-])", tools_line)
                )
                held = f"holds {', '.join(writer_tools)}" if writer_tools else ""
            else:
                # No `tools:` line: the agent inherits EVERY tool, writers and
                # dispatchers included, so it is not a findings-only agent.
                held = "holds every tool (no tools: line)"
            if held or stem in _KEEP_CLAUDE_MD_AGENTS:
                why = held or "is on the keep-CLAUDE.md list"
                problems.append(
                    Problem(
                        "omit-on-writer",
                        f"agent '{filename}' sets omitClaudeMd: true but {why}; only "
                        "findings-only agents may run without the contract",
                    )
                )

            # (12) omit-missing-secrets-line (P4 targeted check, 2026-10-14): with no
            # CLAUDE.md loaded, the secrets prohibition exists for this agent only if
            # its own body carries it. Word for word (whitespace-collapsed), so a
            # dropped, reworded or never-added line is caught before it ships.
            if _OMIT_SECRETS_LINE_NORM not in _squash_ws(text):
                problems.append(
                    Problem(
                        "omit-missing-secrets-line",
                        f"agent '{filename}' sets omitClaudeMd: true but its body does "
                        "not carry the secrets line (sync_agent_rules.OMIT_SECRETS_LINE) "
                        "word for word; no CLAUDE.md is loaded for it, so that line is "
                        "its only copy of the rule",
                    )
                )

    return problems


def check_memory_index_seats(agents: list[tuple[str, str]]) -> list[Problem]:
    """REPORT-ONLY (never blocks): omit-mode seats that lost their memory pointer.

    `agents` is a list of (filename, text) pairs. For every agent in
    MEMORY_INDEX_SEATS that sets `omitClaudeMd: true`, the body must point at the
    session's project memory index (`.../memory/MEMORY.md`): with the CLAUDE.md
    layers omitted nothing else loads it, and it holds approved operator facts that
    bind the seat's output. A seat that does NOT omit CLAUDE.md gets its memory from
    the client and is never reported; neither is an agent outside the set.

    Kept out of check_consistency() on purpose: the pre-commit ratchet blocks a
    commit on every problem that returns, and a missing pointer is a report, not a
    defect that should stop a commit. main() logs the result on its decision row.
    Pure (no IO) and order-stable, like check_consistency().
    """
    problems: list[Problem] = []
    for filename, text in sorted(agents, key=lambda p: p[0]):
        if _agent_stem(filename) not in MEMORY_INDEX_SEATS:
            continue
        text = text or ""
        if not _omits_claude_md(parse_frontmatter(text)):
            continue
        if _MEMORY_INDEX_RE.search(text):
            continue
        problems.append(
            Problem(
                "omit-missing-memory-index",
                f"agent '{filename}' sets omitClaudeMd: true but its body has no "
                "pointer to the project memory index (memory/MEMORY.md); nothing "
                "else loads it for the seat",
            )
        )
    return problems


# ---------------------------------------------------------------------------
# IO layer — read the contract + agent files. Best-effort; never raises.
# ---------------------------------------------------------------------------


def _read_text(path: str) -> str:
    try:
        with open(path, encoding="utf-8") as fh:
            return fh.read()
    except Exception:
        return ""


def load_docs(claude_dir: str) -> tuple[str, list[tuple[str, str]]]:
    """Read the contract text and every agents/*.md under `claude_dir`.

    Returns (contract_text, [(basename, text), ...]). Missing contract -> "".
    Missing / unreadable agents dir -> []. Never raises.
    """
    contract_text = _read_text(os.path.join(claude_dir, CONTRACT_REL))
    return contract_text, load_agent_files(os.path.join(claude_dir, AGENTS_REL))


def load_agent_files(agents_dir: str) -> list[tuple[str, str]]:
    """Every `*.md` directly under `agents_dir` as (basename, text), sorted.

    Missing / unreadable directory -> []. Never raises.
    """
    agents: list[tuple[str, str]] = []
    try:
        entries = sorted(os.listdir(agents_dir))
    except Exception:
        entries = []
    for entry in entries:
        if not entry.endswith(".md"):
            continue
        full = os.path.join(agents_dir, entry)
        if not os.path.isfile(full):
            continue
        agents.append((entry, _read_text(full)))
    return agents


# ---------------------------------------------------------------------------
# Worktree-twin detection (AUDIT FINDING 3, 2026-09-03 agentic-systems-
# architect audit; #nnnn).
#
# A worktree — sub-agent OR interactive session, per CLAUDE.md §2's
# sanctioned harness-native isolation — is created at
# <repo>/.claude/worktrees/<name>/, a FULL nested checkout of the repo
# including its own .claude/agents/ directory. Claude Code resolves
# sub-agents by name with last-write-wins REPLACEMENT: a
# .claude/worktrees/<name>/.claude/agents/<agent>.md whose stem collides
# with a name in the RUNTIME roster (~/.claude/agents/*.md) silently
# REPLACES the runtime definition for any session running inside that
# worktree — and the replacement never loads the operating contract (it is
# not anchored to CLAUDE.md the way a real runtime agent def is required to
# be). The nightly finishing loop runs every weeknight *inside* exactly this
# kind of worktree (CLAUDE.md's "loop" job, isolation: "worktree"), so this
# is not a dormant risk — it fires whenever a stale worktree checkout still
# carries an agents/ dir from before a runtime-name migration/cleanup.
#
# No existing checker scans worktrees (a TRACKED, KNOWN gap — #nnnn,
# 430 shadow files measured on 2026-09-03, up from 287 a week earlier).
# This is DETECTION ONLY: it reports; it never deletes a worktree file
# (worktree removal is operator-scoped per CLAUDE.md §2's ExitWorktree
# rules — discard_changes is forbidden outright, and a dirty worktree's
# twin must not be silently reaped by a validator).
# ---------------------------------------------------------------------------


def _load_repo_registry(registry_path: str) -> dict[str, str]:
    """repo slug -> expanded, absolute root path, from repo_registry.json.

    The SAME registry model_pin_parity.py's registered_repo_agent_names()
    already trusts. Never raises; a missing/unparseable registry, or a repo
    entry with no real `root` string, degrades to skipping that entry
    rather than crashing the whole read.
    """
    out: dict[str, str] = {}
    try:
        with open(registry_path, encoding="utf-8") as fh:
            data = json.load(fh)
        repos = data.get("repos")
        if not isinstance(repos, dict):
            return {}
        for slug, entry in repos.items():
            if not isinstance(entry, dict):
                continue
            root = entry.get("root")
            if isinstance(root, str) and root:
                out[slug] = os.path.expanduser(root)
    except Exception:
        return {}
    return out


def _list_worktree_agent_files(repo_root: str) -> list[tuple[str, str, str]]:
    """Every `.md` file under `<repo_root>/.claude/worktrees/*/.claude/agents/`.

    Returns a list of (worktree_name, agent_stem, absolute_path) tuples.
    A missing worktrees dir, an unreadable entry, or any IO error degrades
    to skipping that entry — never raises, mirroring load_docs().
    """
    found: list[tuple[str, str, str]] = []
    worktrees_dir = os.path.join(repo_root, ".claude", "worktrees")
    try:
        worktree_names = sorted(os.listdir(worktrees_dir))
    except Exception:
        return []
    for wt_name in worktree_names:
        agents_dir = os.path.join(worktrees_dir, wt_name, ".claude", "agents")
        try:
            entries = sorted(os.listdir(agents_dir))
        except Exception:
            continue
        for entry in entries:
            if not entry.endswith(".md"):
                continue
            full = os.path.join(agents_dir, entry)
            if not os.path.isfile(full):
                continue
            found.append((wt_name, _agent_stem(entry), full))
    return found


def find_worktree_agent_twins(
    runtime_agent_names: set[str],
    registry_path: str = DEFAULT_REPO_REGISTRY_PATH,
) -> list[Problem]:
    """Scan every registered repo's `.claude/worktrees/*/.claude/agents/*.md`
    for a filename stem that COLLIDES with a name in the runtime roster.

    Each collision is its own `worktree-agent-twin` Problem naming the
    worktree path and the runtime agent it shadows — the exact shape AUDIT
    FINDING 3 asked for. A non-colliding worktree agent name (a genuine
    product-domain specialist that has never lived in ~/.claude/agents/) is
    NOT flagged — the defect is specifically the last-write-wins REPLACEMENT
    of a runtime definition, not a worktree carrying its own agents dir at
    all. Pure detection: never deletes, never touches the worktree.

    Never raises: a missing/unparseable registry, an unlisted repo, or a
    repo root that does not exist all degrade to contributing nothing.
    """
    problems: list[Problem] = []
    for slug, root in sorted(_load_repo_registry(registry_path).items()):
        for wt_name, stem, full_path in _list_worktree_agent_files(root):
            if stem in runtime_agent_names:
                problems.append(
                    Problem(
                        "worktree-agent-twin",
                        f"'{full_path}' (repo '{slug}', worktree '{wt_name}') "
                        f"shadows runtime agent '{stem}' (agents/{stem}.md) — "
                        f"last-write-wins name resolution means a session "
                        f"running inside this worktree silently REPLACES the "
                        f"runtime definition with this one, which never loads "
                        f"the operating contract",
                    )
                )
    return problems


def _block_reason(problems: list[Problem]) -> str:
    """Human-readable Stop-block reason enumerating the problems."""
    header = (
        f"sync_agent_rules: {len(problems)} contract/agent consistency "
        f"problem(s) — the operating contract and agents/*.md have drifted:"
    )
    body = "\n".join(f"  - {p.format()}" for p in problems)
    return f"{header}\n{body}"


# ---------------------------------------------------------------------------
# Thin main() — read event, decide, emit/log, exit 0. Deny via JSON only.
# ---------------------------------------------------------------------------


def main() -> int:
    """Read the Stop event, run the validator, emit/log, and ALWAYS exit 0.

    LOG-ONLY unless enforcing(): the block object is emitted only when
    enforcement is on for the firing cwd. disabled() (CSA_DISABLE_HOOKS=1) is the
    master-off — no decision, no log, immediate clean exit. A validator failure
    never blocks via exit code.
    """
    try:
        if _lib.disabled():
            return 0

        ev = _lib.read_event()
        where = _lib.cwd(ev)

        # Determine the runtime dir to validate. The contract + agents live in
        # ~/.claude regardless of where the hook fired, so validate against the
        # sandbox/real CLAUDE_DIR rather than the firing cwd.
        contract_text, agents = load_docs(_lib.CLAUDE_DIR)
        problems = check_consistency(
            contract_text,
            agents,
            load_toolset_context(_lib.CLAUDE_DIR),
            file_content_provider(_lib.CLAUDE_DIR),
        )

        # AUDIT FINDING 3 (2026-09-03, #nnnn): also scan every registered
        # repo's .claude/worktrees/*/.claude/agents/*.md for a same-named
        # twin of a runtime agent — a class no existing checker covers.
        # Registry path is derived from the same sandbox/real CLAUDE_DIR the
        # contract+agents load above already uses, so a sandboxed test's
        # monkeypatched _lib.CLAUDE_DIR is honored here too.
        runtime_names = {_agent_stem(fn) for fn, _ in agents}
        registry_path = os.path.join(_lib.CLAUDE_DIR, "knowledge", "repo_registry.json")
        problems = problems + find_worktree_agent_twins(runtime_names, registry_path)

        # REPORT-ONLY (P4 targeted check, 2026-10-14): omit-mode seats that lost their
        # project-memory pointer. Never added to `problems`, so it can never block; it
        # rides on the one decision row below (no extra row, so the last
        # sync_agent_rules row in the ledger is always the decision).
        report = check_memory_index_seats(agents)
        report_fields = {"report_only": [p.format() for p in report]} if report else {}

        if not problems:
            _lib.log(HOOK_NAME, "clean", agents=len(agents), **report_fields)
            return 0

        kinds = sorted({p.kind for p in problems})
        enforce = _lib.enforcing(where)
        if enforce:
            _lib.log(
                HOOK_NAME,
                "block",
                problems=len(problems),
                kinds=kinds,
                **report_fields,
            )
            _lib.emit_stop_block(_block_reason(problems))
        else:
            # LOG-ONLY: record the drift but do not surface a block.
            _lib.log(
                HOOK_NAME,
                "would-block",
                problems=len(problems),
                kinds=kinds,
                **report_fields,
            )
        return 0
    except Exception:
        # Degrade OPEN: a crashing validator must never wedge the agent.
        try:
            _lib.log(HOOK_NAME, "error")
        except Exception:
            pass
        return 0


# ---------------------------------------------------------------------------
# Re-pinning the playwright toolset (REPIN_FLAG) and the read-only --check CLI.
# ---------------------------------------------------------------------------


def _bare_tool_names(names: list[str]) -> list[str]:
    """Sorted, de-duplicated bare tool names; a `mcp__playwright-NN__` prefix is dropped.

    Raises ValueError for an empty list or a name that is not a `browser_*` tool.
    """
    out: set[str] = set()
    for raw in names:
        name = raw.strip()
        m = _SLOT_TOOL_RE.match(name)
        if m:
            name = m.group(2)
        if not _TOOL_NAME_RE.match(name):
            raise ValueError(f"not a playwright browser tool name: {raw!r}")
        out.add(name)
    if not out:
        raise ValueError("no tool names given")
    return sorted(out)


# A transcript record counts as evidence of the server version only when the MODEL did
# not write it: the model's own text, commands and the request replays that echo them
# (type "assistant", "api-request-blob", ...) prove nothing about the configured server.
# This is a SPEED BUMP, not proof: a tool result is whatever a command or file printed,
# and a model can steer that (cat a file it wrote, run a command that echoes a version),
# so a record that passes this filter can still be misleading. The judgment stays with
# the HIGH-tier reviewer of the pin change, who must see the transcript line cited in the
# pin's `source`; nothing here replaces that review.
_EVIDENCE_RECORD_TYPES = frozenset({"user", "attachment", "system"})
_SERVER_VERSION_RE = re.compile(re.escape(_MCP_PACKAGE) + r"@([0-9][0-9A-Za-z.+-]*)")


def tools_from_transcript(path: str, server_version: str) -> tuple[list[str], str]:
    """The per-slot playwright tool names a session's live deferred tool list carried.

    Reads the first `deferred_tools_delta` attachment in the JSONL transcript at
    `path` that lists numbered-slot tools (`mcp__playwright-NN__<tool>`), requires
    every numbered slot in it to expose the same set, and returns
    (sorted bare names, a source description).

    The tool list alone does not say WHICH server version produced it, so the same
    transcript must also name `@playwright/mcp@<server_version>` (the version the
    pin is being written for) in a record the model did not author (a tool result,
    user message, attachment or system record) and must name no other version
    there. Raises ValueError when there is no such attachment, the slots disagree,
    or the version evidence is missing or ambiguous: a pin taken from an
    inconsistent or unattributed list would pin a guess. The version filter is a
    speed bump, not proof (see _EVIDENCE_RECORD_TYPES): the reviewer of the pin
    change judges the cited transcript line.
    """
    base = os.path.basename(path)
    delta: tuple[int, list[str], int] | None = None
    versions: dict[str, tuple[int, str]] = {}
    with open(path, encoding="utf-8") as fh:
        for lineno, line in enumerate(fh, 1):
            is_delta = "deferred_tools_delta" in line and "mcp__playwright-" in line
            names_version = _MCP_PACKAGE + "@" in line
            if not (names_version or (is_delta and delta is None)):
                continue
            try:
                event = json.loads(line)
            except Exception:
                continue
            if not isinstance(event, dict):
                continue
            if names_version and event.get("type") in _EVIDENCE_RECORD_TYPES:
                for m in _SERVER_VERSION_RE.finditer(line):
                    versions.setdefault(m.group(1).rstrip(".+-"), (lineno, str(event["type"])))
            att = event.get("attachment")
            if delta is not None or not is_delta:
                continue
            if not isinstance(att, dict) or att.get("type") != "deferred_tools_delta":
                continue
            added = att.get("addedNames")
            if not isinstance(added, list):
                continue
            per_slot: dict[str, set[str]] = {}
            for name in added:
                m = _SLOT_TOOL_RE.match(name) if isinstance(name, str) else None
                if m:
                    per_slot.setdefault(m.group(1), set()).add(m.group(2))
            if not per_slot:
                continue
            reference = per_slot[sorted(per_slot)[0]]
            odd = sorted(n for n, names in per_slot.items() if names != reference)
            if odd:
                raise ValueError(
                    f"numbered slots do not expose the same tools in {base} "
                    f"line {lineno}: slot(s) {', '.join(odd)} differ from slot "
                    f"{sorted(per_slot)[0]}"
                )
            delta = (lineno, sorted(reference), len(per_slot))
    if delta is None:
        raise ValueError(
            f"no deferred_tools_delta attachment listing mcp__playwright-NN__ tools in {path}"
        )
    if not versions:
        raise ValueError(
            f"{base} never names the {_MCP_PACKAGE} server version in a record the model did not "
            f"write (a tool result, user message, attachment or system record), so its tool list "
            f"cannot be tied to version {server_version}; use a session whose tool results show "
            f"the configured slot servers' {_MCP_PACKAGE}@<version>"
        )
    if server_version not in versions:
        raise ValueError(
            f"{base} names {_MCP_PACKAGE}@{', '.join(sorted(versions))} but not the pooled "
            f"server version {server_version} the pin is being written for"
        )
    others = sorted(v for v in versions if v != server_version)
    if others:
        raise ValueError(
            f"{base} also names {_MCP_PACKAGE}@{', @'.join(others)} besides {server_version}, so "
            f"its tool list is ambiguous; use a fresh session started after the version change"
        )
    delta_line, tools, slot_count = delta
    version_line, version_type = versions[server_version]
    source = (
        f"live deferred tool list: {base} line {delta_line} (deferred_tools_delta, "
        f"{slot_count} numbered slots with identical {len(tools)}-tool sets); server version "
        f"{server_version} named in a {version_type} record at line {version_line}"
    )
    return tools, source


def repin_playwright_toolset(
    claude_dir: str, tools: list[str], source: str, today: str
) -> tuple[ToolsetPin, list[str]]:
    """Rewrite knowledge/playwright_toolset_pin.json and describe what changed.

    The version is read from browser_pool.py's _DEFAULT_MCP_VERSION (ValueError if
    unreadable), the tool names come from the caller, `today` is the pin date.
    Returns (new pin, report lines). The pin records what the server exposes; it
    does not approve it: when the pinned set minus the five denials is not the
    18-tool allowlist, the report says so, and check 10 keeps failing for slot
    wildcards until _BROWSER_ALLOWED_TOOLS / _BROWSER_DENIED_TOOLS are updated
    in this file (a reviewed code change).
    """
    version = read_default_mcp_version(_read_text(os.path.join(claude_dir, BROWSER_POOL_REL)))
    if version is None:
        raise ValueError(f"cannot read {_VERSION_CONSTANT} from {BROWSER_POOL_REL}")
    names = _bare_tool_names(tools)
    pin_path = os.path.join(claude_dir, TOOLSET_PIN_REL)
    old = parse_toolset_pin(_read_text(pin_path))
    doc = {"mcp_version": version, "tools": names, "pinned": today, "source": source}
    os.makedirs(os.path.dirname(pin_path), exist_ok=True)
    tmp = pin_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, indent=2)
        fh.write("\n")
    os.replace(tmp, pin_path)
    new = ToolsetPin(version, frozenset(names))

    report: list[str] = []
    if old is None:
        report.append(
            f"pin: no valid previous pin; wrote {TOOLSET_PIN_REL} (mcp_version {version})"
        )
    elif old.mcp_version == version:
        report.append(f"mcp_version: unchanged ({version})")
    else:
        report.append(f"mcp_version: {old.mcp_version} -> {version}")
    if old is not None:
        added, removed = sorted(new.tools - old.tools), sorted(old.tools - new.tools)
        if added or removed:
            report.append(
                "tools: "
                + "; ".join(
                    part
                    for part in (
                        f"added {', '.join(added)}" if added else "",
                        f"removed {', '.join(removed)}" if removed else "",
                    )
                    if part
                )
            )
        else:
            report.append(f"tools: unchanged ({len(new.tools)} tools)")
    else:
        report.append(f"tools: {len(new.tools)} pinned")
    report.append(f"pinned: {today}; source: {source}")
    gained = sorted(new.tools - _BROWSER_DENIED_TOOLS - _BROWSER_ALLOWED_TOOLS)
    lost = sorted(_BROWSER_ALLOWED_TOOLS - new.tools)
    if gained or lost:
        report.append(
            "WARNING: the pinned set minus the five denials is not the "
            f"{len(_BROWSER_ALLOWED_TOOLS)}-tool allowlist"
            + (f"; gains {', '.join(gained)}" if gained else "")
            + (f"; loses {', '.join(lost)}" if lost else "")
            + ". Check 10 keeps failing for slot wildcards until _BROWSER_ALLOWED_TOOLS / "
            "_BROWSER_DENIED_TOOLS in hooks/sync_agent_rules.py are reviewed and updated."
        )
    return new, report


def run_check(claude_dir: str, agents_dir: str | None = None) -> tuple[list[str], list[str]]:
    """The full read-only validation, as (problem lines, report-only lines).

    The contract, pin and version come from `claude_dir`; the agent definitions
    from `agents_dir` when given (a scratch copy), else `claude_dir`/agents.
    """
    contract_text, agents = load_docs(claude_dir)
    if agents_dir is not None:
        agents = load_agent_files(agents_dir)
    problems = check_consistency(
        contract_text, agents, load_toolset_context(claude_dir), file_content_provider(claude_dir)
    )
    runtime_names = {_agent_stem(fn) for fn, _ in agents}
    registry_path = os.path.join(claude_dir, "knowledge", "repo_registry.json")
    problems = problems + find_worktree_agent_twins(runtime_names, registry_path)
    return [p.format() for p in problems], [p.format() for p in check_memory_index_seats(agents)]


def _build_cli_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="sync_agent_rules.py",
        # No prefix abbreviations: `--repin` must not stand in for the full re-pin flag,
        # which the write gate's Bash arm recognizes by name.
        allow_abbrev=False,
        description=(
            "Validate the operating contract against agents/*.md (--check, read-only) or "
            "re-pin the playwright toolset (%s). With no arguments it runs as the Stop hook."
            % REPIN_FLAG
        ),
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="print every contract/agent problem and exit 1 if there is any (writes nothing)",
    )
    parser.add_argument(
        "--agents-dir",
        metavar="DIR",
        help="with --check: read the agent definitions from DIR (a scratch copy) instead of agents/",
    )
    parser.add_argument(
        REPIN_FLAG,
        action="store_true",
        dest="repin",
        help=(
            "rewrite %s (a write-gated file) for the version in %s _DEFAULT_MCP_VERSION; "
            "needs --from-transcript" % (TOOLSET_PIN_REL, BROWSER_POOL_REL)
        ),
    )
    parser.add_argument(
        "--tools",
        metavar="A,B,C",
        help=(
            "with the re-pin flag AND --from-transcript only: the per-slot tool names you "
            "expect, CROSS-CHECKED against the transcript's list (any difference refuses the "
            "pin). CALLER-SUPPLIED, NOT EVIDENCE: given without --from-transcript it is "
            "refused, because nothing it names could be verified"
        ),
    )
    parser.add_argument(
        "--from-transcript",
        metavar="JSONL",
        help=(
            "with the re-pin flag: take the names from a session transcript's deferred tool "
            "list. The transcript must also name the pooled server's @playwright/mcp@<version> "
            "(the one in %s) in a record the model did not write, and no other version; "
            "otherwise nothing is pinned" % BROWSER_POOL_REL
        ),
    )
    parser.add_argument(
        "--source",
        metavar="TEXT",
        help=(
            "with the re-pin flag: a caller note APPENDED to the recorded source (marked "
            "caller-supplied, not evidence); it never replaces how the names were obtained"
        ),
    )
    return parser


def cli(argv: list[str]) -> int:
    """Command-line entry. No arguments -> the Stop-hook main() (always exit 0).

    `--check` exits 1 on any problem (it is the pre-commit / by-hand validator);
    the re-pin flag exits 1 when it cannot pin, and 0 after writing the pin.
    """
    if not argv:
        return main()
    parser = _build_cli_parser()
    args = parser.parse_args(argv)
    if args.check == args.repin:
        parser.error("give exactly one of --check or %s" % REPIN_FLAG)
    if args.check:
        if args.tools or args.from_transcript or args.source:
            parser.error("--tools / --from-transcript / --source belong to %s" % REPIN_FLAG)
        problem_lines, report_lines = run_check(_lib.CLAUDE_DIR, args.agents_dir)
        for line in problem_lines:
            print(line)
        for line in report_lines:
            print("report-only: " + line)
        if problem_lines:
            print(f"sync_agent_rules --check: {len(problem_lines)} problem(s)")
            return 1
        print("sync_agent_rules --check: clean")
        return 0
    if args.agents_dir:
        parser.error("--agents-dir belongs to --check")
    if not args.from_transcript:
        parser.error(
            "%s needs --from-transcript: --tools alone is caller-supplied, NOT evidence, and the "
            "pin is a write-gated file, so a pin is never written from typed names"
            % REPIN_FLAG
        )
    try:
        version = read_default_mcp_version(
            _read_text(os.path.join(_lib.CLAUDE_DIR, BROWSER_POOL_REL))
        )
        if version is None:
            raise ValueError(f"cannot read {_VERSION_CONSTANT} from {BROWSER_POOL_REL}")
        names, source = tools_from_transcript(args.from_transcript, version)
        if args.tools:
            typed = _bare_tool_names(_split_list(args.tools))
            if typed != names:
                raise ValueError(
                    f"--tools does not match the transcript's tool list "
                    f"(only in --tools: {', '.join(sorted(set(typed) - set(names))) or 'none'}; "
                    f"only in the transcript: {', '.join(sorted(set(names) - set(typed))) or 'none'})"
                )
            source += "; --tools cross-check matched (caller-supplied, not evidence)"
        if args.source:
            source = f"{source}; caller note (not evidence): {args.source}"
        today = datetime.now(timezone.utc).date().isoformat()
        _, report = repin_playwright_toolset(_lib.CLAUDE_DIR, names, source, today)
    except (OSError, ValueError) as exc:
        print(f"sync_agent_rules {REPIN_FLAG}: {exc}", file=sys.stderr)
        return 1
    for line in report:
        print(line)
    return 0


if __name__ == "__main__":  # pragma: no cover - entrypoint
    sys.exit(cli(sys.argv[1:]))
