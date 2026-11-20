# browser-ops

`browser-ops` drives a single, orchestrator-assigned browser pool slot to observe and act on live
web surfaces, then reports structural facts back — page titles, URLs, HTTP statuses, element/row
counts. It exists to give sessions real browser-driven verification (does the page actually render,
does the flow actually work) without any one agent holding standing, unscoped access to a live
browser or to credentials — every constraint in its doc traces back to that single design goal.

## Model & tools

- **Model:** `sonnet` (frontmatter, `agents/browser-ops.md:4`)
- **Tools:** `Read, ToolSearch`, plus a per-slot wildcard grant, `mcp__playwright-01__*` through
  `mcp__playwright-06__*` (`agents/browser-ops.md:5`), narrowed by a `disallowedTools` list (`agents/browser-ops.md:6`)
  that removes five tools on each of the 6 slots: `browser_evaluate`, `browser_run_code_unsafe`,
  `browser_drag`, `browser_drop` and `browser_network_request`. What is left per slot is 18 actions
  (`navigate`, `snapshot`, `click`, `type`, `fill_form`, `select_option`, `hover`, `press_key`,
  `wait_for`, `navigate_back`, `tabs`, `take_screenshot`, `resize`, `console_messages`,
  `network_requests`, `handle_dialog`, `file_upload`, `close`). This is the most structurally
  different tool grant in the dev-workflow slice: no `Bash`, `Edit`, `Write`, `Glob`, or `Grep` at
  all — its only way to act on anything is through a leased browser slot or to `Read` a local file.

Two things about this grant matter practically:
- **The grant is per slot (`mcp__playwright-NN__*` for the six pooled slots) with per-slot denials in
  `disallowedTools`, and it still excludes every JS-evaluation tool** (`browser_evaluate`,
  `browser_run_code_unsafe`), `browser_drag`/`browser_drop`/`browser_network_request`, and both non-pool
  servers — the unleased `playwright-adhoc` and the separately-leased `playwright-auth` capture slot (its
  own `claim-auth`/`release-auth` lifecycle, never `browser-ops`'s). The allowlist of what a slot grant may
  hold is enforced by `hooks/sync_agent_rules.py` check 10 against the server tool set pinned in
  `knowledge/playwright_toolset_pin.json` (version from `live-testing/browser_pool.py`; a version bump
  fails the check until `--repin-playwright-toolset` re-verifies the set), so the effective grant stays
  exactly the 18 read and interaction tools. The check fails closed on what it rests on: the agent's
  `tools:` and `disallowedTools:` are read as YAML (invalid YAML, a duplicate key or a missing PyYAML is
  a finding, never a string split); a slot wildcard counts only for slots 01 to 06; every configured
  `playwright-01` to `playwright-06` server in each registered repo's `.mcp.json` (and the runtime's)
  must run the pinned `@playwright/mcp` version with no `--caps` or `--config`
  (`playwright-slot-server-drift`); and a re-pin takes `--from-transcript` evidence only, where the
  transcript names `@playwright/mcp@<version>` in a record the model did not write, while `--tools` is
  caller-supplied and recorded as not evidence. Its own doc explains the boundary: the numbered slots are
  launched with no origin-enforcing flag, and `hooks/block_prod_mutations.py` is a real hook but a
  narrow one: R2 denies an off-tenant URL only on this runtime's own product app hosts, and R5 denies
  interaction-class tools only on a slot whose last navigate landed on a `read_only_hosts` host (this
  runtime's own production app hosts) or on a slot with no recorded navigate. Third-party production
  origins (`qbo.intuit.com`, `app.qbo.intuit.com`, `app.mailgun.com`, `ads.google.com`,
  `console.cloud.google.com`, `manage.tastytrade.com`) get no R5 protection, so there the per-slot
  grant is the only mechanical boundary and the agent's own discipline is the rest
  (`browser-ops.md`, "The allowlist is the policy"). Verified live 2026-10-21: a dispatched
  `browser-ops` could not load `browser_evaluate` on its leased slot.
- **The frontmatter grants tools for all 6 slots at once**, but the agent is only ever supposed to
  use the one slot number the orchestrator hands it — see Boundaries below. The mechanical boundary
  is "no eval / no drag or drop / no network_request / no adhoc / no auth / no bare unpooled server,"
  not "only slot NN's tools are callable."

## When it's dispatched

On-demand, whenever an orchestrator has already claimed a free pool slot (via
`python ~/.claude/live-testing/browser_pool.py claim`, per `~/.claude/CLAUDE.md` §12) and needs
that specific slot driven for a task — a staging walkthrough, a live functional check, a UI
verification step. The orchestrator owns the entire lease lifecycle (claim → renew → release);
`browser-ops` is invoked only after a slot is already leased and handed to it by number.

## What it does

Before its first browser action, it must call `ToolSearch` naming exactly the deferred
`mcp__playwright-NN__*` tools it will use for its leased slot — e.g.
`select:mcp__playwright-03__browser_navigate,mcp__playwright-03__browser_snapshot,mcp__playwright-03__browser_click`
(`agents/browser-ops.md:21-25`). A `ToolSearch` that returns nothing for its slot is a report-and-stop
condition, not a reason to try a different slot.

STAGING is its default target — it drives production only when the task prompt itself relays an
explicit operator go-ahead for that specific run (`agents/browser-ops.md:27-31`). It navigates only to
origins its task names AND the allowlist permits for that environment, and stops and reports on
anything else — it treats the allowlist as a policy it follows by instruction, because the hook enforces
only two narrow slices of it (R2's off-tenant URL on this runtime's own app hosts, R5's interaction
denial on a `read_only_hosts` host or an unnavigated slot) and nothing at all on staging, local or
third-party production origins (`browser-ops.md`, "The allowlist is the policy"). Before any state-mutating or
message-sending action it reads the allowlist's `denied_action_patterns`/`test_recipients` and
refuses a payment/billing/comms-provider surface, an ads-billing/checkout path, an `*/admin/*` path,
or any recipient outside `test_recipients` (`agents/browser-ops.md:81-84`). On any slot or tool error
— busy, crash, navigation blocked/denied — it stops immediately and reports the slot id plus the
full error; it does not retry on another slot (`agents/browser-ops.md:180-181`).

Every response reports the slot id, the actions taken, the resulting page title + URL, HTTP status
codes where relevant, and structural counts (`agents/browser-ops.md:208-210`) — never raw page content from
an authenticated page.

## Grounding / inputs

Unlike the other seven agents in this slice, `browser-ops`'s use of `<repo>/.claude/oversight/dev-runtime.md`
is deliberately partial: for local-host targets only, it reads only the first 120 lines (offset 1, limit 120; never the whole
~70 KB file, since its tool grant has no Grep) and uses ONLY the 'Local dev ports' section (which
local port is which app) inside them; a section that does not end inside those lines, does not
name the needed app, or is absent counts as missing. Every other fact it needs (origins, tenants,
recipients) is owned by the runtime allowlist, never by that file (`agents/browser-ops.md`, "Repo
grounding"). A dossier author must therefore keep the 'Local dev ports' section within the first
120 lines. If that file, or its "Local dev ports" section, is
missing AND the task prompt doesn't name the port either, it says so in the first line of its
report, declares that dimension DEGRADED, and stops — it never guesses a port or assumes a
conventional default. This is a genuine, intentional divergence from the other seven agents'
full-dossier grounding — worth knowing explicitly rather than assuming the pattern is identical
everywhere.

## Boundaries — what it will NOT do

- **Never picks production as where to test** — STAGING is the default target; production is driven
  only on an explicit operator go-ahead relayed through the task prompt for that specific run
  (`agents/browser-ops.md:27-31`).
- **Never self-claims, self-renews, switches slots, or invokes the pool manager** — the orchestrator
  owns the full lease lifecycle; `browser-ops` uses only the one slot it was assigned
  (`agents/browser-ops.md:168-172`).
- **Never drives the bare, unpooled `playwright` server** (the global `~/.claude.json` entry with no
  isolation/origin flags, never a leasable slot) — and is not granted it (`agents/browser-ops.md:172-176`).
- **Never drives a denylisted surface or messages a non-test recipient** — before any state-mutating
  or message-sending action it reads the allowlist's `denied_action_patterns`/`test_recipients` and
  refuses a payment/billing/comms-provider surface, an ads-billing/checkout path, an `*/admin/*`
  path, or any recipient outside `test_recipients`; never creates, modifies, or deletes an
  identity-provider account (`agents/browser-ops.md:81-84`).
- **Never passes a password, OTP, token, or API key as a literal tool argument**, and never logs in
  itself — a slot arrives unauthenticated unless the orchestrator already logged it in on that same
  slot (the live `.mcp.json` gives numbered slots no `--storage-state`, so nothing persists across a
  slot restart); if a task needs an authenticated page and the slot isn't already authenticated, it
  stops and reports rather than logging in (`agents/browser-ops.md:196-198`).
- **Never returns secrets, tokens, cookies, JWTs, or PII/PHI** — only page title/URL, HTTP status
  codes, element/row counts, and other structural facts (`agents/browser-ops.md:199-200`).
- **Never emits full-page snapshots or screenshots of authenticated pages** — "they capture verbatim
  sensitive content. Prefer targeted structural assertions." (`agents/browser-ops.md:201-202`)
- **Never retries on a different slot after an error.**

## How it fits with other agents

`browser-ops` is invoked only after the orchestrator has already done the pool-management work
(`~/.claude/CLAUDE.md` §12) — it never manages its own lease. It is the mechanism behind live
verification steps that `implement`/`test-runner` cannot provide (they operate on code
and local test runs, not a rendered browser). Its findings route back to the orchestrator like every
other agent in this slice; it never dispatches other agents. It is closely related to, but distinct
from, `product-qa` (an oversight-roster agent that also drives numbered Playwright slots for
scripted staging walkthroughs scored against usability heuristics) — `browser-ops` is the generic,
on-demand driver any orchestrator can dispatch for a one-off browser task, while `product-qa` is a
persona-scripted, scheduled/weekly QA agent with its own review discipline.

## Example invocation

After deploying a fix to staging, the orchestrator claims a free pool slot (say, slot 04) and
dispatches `browser-ops` with that slot number and the exact staging URL/flow to check — e.g.
"navigate to the staging billing settings page and confirm the new discount field renders with a
200 status" — expecting back the slot id, the actions taken, and the resulting page title/URL/status,
with no credentials or page content beyond structural facts in the response.
