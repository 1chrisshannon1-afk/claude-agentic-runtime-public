# Live Testing

**Maturity: optional.** Not part of the core gate chain. The hook described below is enforcing; the
slot pool is convenience tooling; and there is no network-level enforcement for MCP slots yet (see
"Where the policy is and is not enforced").

*Orienting doc for `live-testing/`. The field reference for the policy file, the rules the hook
applies, and the notes on how the test suite treats the policy are in
[`live-testing/README.md`](../../live-testing/README.md). Read it in full before driving a slot that
can reach a production host. This page orients and points there.*

## At a glance

One agent's browser session: lease a slot, every slot tool call passes the hook, release the slot.

```mermaid
flowchart TD
    A["an agent: browser-ops or product-qa"] -->|"claim"| P["live-testing/browser_pool.py"]
    P -->|"a free numbered slot,<br/>or exit 3 when all six are leased"| A
    A --> T["a call to its slot's browser tool"]
    T --> H{"PreToolUse: hooks/block_prod_mutations.py<br/>reads the per-machine policy file"}
    H -- "outside the policy" --> D["denied under enforcement,<br/>recorded otherwise"]
    H -- "inside the policy" --> B["the slot's browser"]
    B --> R["PostToolUse: hooks/redact_browser_phi.py<br/>a scrubbed copy of the output, under enforcement"]
    A -->|"release when done"| P
```

## The rule

An agent drives a real browser only through a leased slot and inside a written policy, and a hook
enforces the policy. `hooks/block_prod_mutations.py` is a `PreToolUse` hook registered on the
`mcp__playwright.*` tools. It reads `live-testing/allowlist.json` on every call and denies:

- a write to a host outside the policy's origins;
- a write to a billing, messaging or admin endpoint named in the policy;
- a comms write whose recipient is not a listed test recipient;
- a request carrying an off-list tenant id, on a tenant-scoped host (this runtime's own product app
  hosts only; a third-party host is never tenant-scoped);
- an interaction-class tool (click, type, fill, evaluate, ...) on a host listed in the policy's
  `read_only_hosts` key (this runtime's own production app hosts), or on a slot that has navigated
  nowhere (no exception applies to that case), except where a host has a scoped
  `interactive_production_hosts` entry and for one fixed session-banner snippet (both described in
  `live-testing/README.md`).

Third-party production origins in the policy's `allowed_origins` (for example `qbo.intuit.com`,
`app.qbo.intuit.com`, `app.mailgun.com`, `ads.google.com`, `console.cloud.google.com`,
`manage.tastytrade.com`) are not in `read_only_hosts`, so the interaction denial does not apply to
them: there the agent's own discipline and its per-slot tool grant are the only boundary.

A missing or unreadable policy denies every write and every interaction tool; the hook never falls
back to a default. Like every gate in this runtime it blocks only when enforcement is on; otherwise
it records what it would have denied and lets the call through. It does not limit plain navigation
(GET) to a host, with one exception: a GET carrying an off-list tenant id on a tenant-scoped host is
still denied.

## What this is

Playwright and all live-testing infrastructure are part of the **runtime**, not product code: it is
how agents test, not something any one app ships. The `browser-ops` agent (and `product-qa`) drive
it; both are least-privilege by tool grant (see "Where the policy is and is not enforced").

```
live-testing/
  README.md                 field reference for the policy file and the hook's rules
  allowlist.example.json    generic seed for allowlist.json (localhost and example.com only)
  allowlist.json            your policy: per machine, never published; copy it from the example
  browser_pool.py           pool/lease manager CLI
  tests/                    tests for the pool
```

A maintainer's own checkout also carries private helpers (production login and capture tooling, a
decision layer for direct Playwright use, a data-governance note). They are not published, and
nothing on this page depends on them.

## The pool: 6 numbered slots + auth + adhoc

There are **six independent numbered browser slots** (`playwright-01` ... `playwright-06`; re-ruled from twelve on
2026-10-21, GH OtherApp #nnnn item 6), plus
`playwright-auth` and `playwright-adhoc`. Never assume one shared browser and never hardcode
`playwright-01`; always claim a slot:

```
python ~/.claude/live-testing/browser_pool.py claim --label "..." --ttl 900
```

which returns a free slot name, and release it the same way when done. When all six are leased `claim`
exits 3 (`E_NO_CAPACITY`) and the orchestrator waits and retries (a dispatched agent reports DEGRADED, no free
slot, and stops; it never loops), so a wave larger than six queues. A registry
written under an older, larger pool size is shrunk to six on the next locked command (`claim`, `renew`,
`release`, `reap` without `--dry-run`); a retired slot with a live owner survives until its holder releases it,
and `gen-config --write` prunes the retired `playwright-07` to `-12` entries from an `.mcp.json`. The pool
self-heals a corrupt
registry (rebuilds from scratch, fail-open, only when no slot has a live owner per `ps`) and stores
everything under `~/.claude/.browser_pool/` (registry, per-slot/auth leases, merged storage-state
jar, per-service captures), all mode `0600`.

Slot tools (`mcp__playwright-NN__*`) are **deferred**: an agent must call `ToolSearch` first with
`select:mcp__playwright-NN__browser_navigate,...` naming the exact tools it needs, and any agent
granted a numbered/`-auth`/`-adhoc` slot must also be granted `ToolSearch`. The bare, unpooled
`mcp__playwright__` server (in `~/.claude.json`, no isolation/origin flags, not a leasable slot) is
never granted to any agent: it is prohibited outright, alongside a JS-eval/`adhoc` grant and any
wildcard other than a numbered-slot wildcard carrying that slot's five `disallowedTools` denials
(below), on a pooled agent (`browser-grant-not-least-privilege`).

## Where the policy is and is not enforced

`allowlist.json` is the single source of truth: origins, tenants, test recipients, URL patterns that
a write may never reach, and the own-app production hosts (`read_only_hosts`) on which interaction
is denied. Its keys and the order in which the hook applies its rules (R0 to R5) are in
`live-testing/README.md`. It is consumed by `hooks/block_prod_mutations.py` on every call and by
`browser_pool.py`.

The nuance to hold onto: **slot launch flags are not an origin control.** `browser_pool.py`'s
`_server_entry_numbered()` computes the `--allowed-origins` and `--blocked-origins` values from the
policy and then discards them (an operator override recorded in the code, 2026-07-24: headed real
Chrome, no origin allowlist at launch). The entries it generates start each numbered slot with only
`--isolated --browser chrome --output-dir <cache dir>`, plus `--storage-state <jar>` when a staging
jar exists. For MCP-driven runs the enforcement is therefore the hook above plus the agent's own
**per-slot tool grant**: each pooled browser agent holds a slot wildcard `mcp__playwright-NN__*`
per pooled slot, narrowed by that slot's same-NN `disallowedTools` entries, which deny
`browser_evaluate`, `browser_run_code_unsafe`, `browser_drag`, `browser_drop` and
`browser_network_request`, so no JavaScript evaluation on an agent driving authenticated pages, and
no `-adhoc` grant. The hook's reach is narrow (R2 on this runtime's own app hosts, R5 on
`read_only_hosts` hosts and unnavigated slots), so on staging, local and third-party production
hosts the tool grant is the only mechanical boundary. `hooks/sync_agent_rules.py` (check 10)
enforces that shape against the pooled server's pinned toolset (`knowledge/playwright_toolset_pin.json`) and fails when
`browser_pool.py`'s `_DEFAULT_MCP_VERSION` moves past the pin, until the new version's tools are
re-verified and re-pinned with `--repin-playwright-toolset`. A network-level layer that applies the
same policy to MCP traffic would close the remaining gap; it does not exist yet.

What check 10 rests on, each part failing closed:

- **The grants are read as YAML.** An agent's `tools:` and `disallowedTools:` are parsed with PyYAML
  (a comma string, a block list and a flow list all read the same), never split as strings. Invalid
  YAML, a duplicate key or the wrong type is `frontmatter-unparsable`; PyYAML missing is
  `frontmatter-parser-unavailable`, one roster-wide finding, because without it no grant can be
  checked. PyYAML is therefore a hard dependency of the hooks and of the pre-commit ratchet
  (declared in `pyproject.toml`'s `test` extra and in `scripts/ci_layout.sh`).
- **Only two entry shapes name a playwright server.** Every `tools:` / `disallowedTools:` entry that
  mentions `mcp__playwright` must be exactly `mcp__playwright-NN__*` or `mcp__playwright-NN__<tool>`
  with NN one of the six real slots, `01` to `06`; a slot wildcard also carries that slot's five
  denials. A quoted item inside a comma string, a bare server name (`mcp__playwright-01`, which would
  grant the whole server) or any other glob is refused, never ignored.
- **The servers that are really launched must match the pin** (`playwright-slot-server-drift`). Every
  configured numbered `playwright-NN` entry (any two digits, so a leftover retired `-07` to `-12` is
  judged too) in each registered repo's `.mcp.json` (the repo
  registry names them), in the runtime's own `.mcp.json`, and in the client config `~/.claude.json`
  (read-only: its user-scope `mcpServers` and each project's local-scope `projects.<path>.mcpServers`,
  where `claude mcp add -s user|local` writes) must run `@playwright/mcp` at exactly the pinned
  version and pass no `--caps` or `--config`, which widen the tool set past the one the pin records.
  A registered repo that is not cloned on this machine, or a repo with no `.mcp.json`, defines no
  slot servers and is skipped: the registry names repos, not requirements, so a machine or a
  throwaway home (`scripts/ci_layout.sh`) without one clone still commits. A file that exists but
  cannot be read or parsed is a finding. A numbered server outside `01` to `06` is also its own
  finding, `retired-slot-server-configured`, naming the file's repo and the servers: the pool was
  re-ruled from 12 to 6, so nothing leases or reaps them (regenerate the file with
  `browser_pool.py gen-config --write --pool-size 6 --out <file>`, which prunes them). The pre-commit ratchet reads the pin, the version constant,
  the registry and the contract corpus as the commit lands them (staged, else HEAD), not from the
  working tree; the `.mcp.json` files and the client config lie outside any commit and are read live.
- **Re-pinning needs evidence, and asks.** `--repin-playwright-toolset --from-transcript <jsonl>` takes
  the tool names from a session's live deferred tool list, and only when the same transcript names
  `@playwright/mcp@<version>` (the version in `browser_pool.py`, and no other) in a record the model
  did not write: a tool result, user message, attachment or system record, never the model's own text
  or the request replays that echo it. That filter is a speed bump, not proof: a tool result is
  whatever a command or file printed and can be steered, so the judgment stays with the high-tier
  reviewer of the pin change, who reads the transcript line the pin's `source` cites. `--tools a,b,c`
  is caller-supplied, not evidence: alone it is refused, and next to `--from-transcript` it is only a
  cross-check (any difference refuses the pin). `--source` only appends a caller note. The pin file is
  a high-tier review path and is write-gated, so the Bash write gate asks the operator before any
  `--repin-playwright-toolset` run; the pin decides what check 10 accepts, and the grant itself is
  whatever the server exposes.

**Residuals check 10 does not close.** An inherited `PLAYWRIGHT_MCP_CAPS` (or `_CONFIG`) in the
environment that launches Claude Code reaches every `@playwright/mcp` it starts, whatever its
`.mcp.json` entry says; the check reads server definitions, never the process environment, so only an
`env` block inside a slot entry is seen. A server added by a mechanism that is none of the files above
(an enterprise-managed MCP config, a plugin's bundled server, a project-scope server in a repo that is
not in the registry) is likewise unread. The mitigation is the same as for every other hole in this
section: the agent's own per-slot denials (a widened server exposes tools the denials do not list, and
the wildcard grants them), the hook above, and the high-tier review of any change to the pin, the
registry or the agent grants.

## Credentials

Never typed from memory, never guessed, never echoed into logs or summaries, never inlined in a
script. They are fetched **live from a secret manager at the moment of use**. A staging login comes
from the secret store on demand; a production login does not use a saved storage-state jar, and the
skill's recipe is to log in fresh each session with the fetched password.

## Two lanes

- **Lane A: sandbox** (the default for autonomous flows): a zero-value staging company, no real
  PII, safe by construction.
- **Lane B: a production tenant with real customer data.** Autonomous access needs a data-governance
  determination signed by the operator before the first run; the determination itself lives in a
  maintainer's private checkout. The technical mitigations stay active regardless: `redact_browser_phi`
  (a `PostToolUse` hook that, under enforcement, emits a scrubbed copy of browser tool output), the hook's deny rules
  including the interaction denial on this runtime's own production app hosts, a capture reaper, and a skill rule against
  full-page snapshots of authed production pages. `redact_browser_phi`'s named-cookie/JSON-key
  redaction set is manifest-driven: generic defaults (`session`, `refresh_token`, `auth_token`)
  unioned with the calling repo's own `security.auth_cookie_names` from
  `<repo>/.claude/oversight/manifest.json`. **A repo onboarding onto Lane B with a differently-named
  real auth cookie must set this key in its manifest, or that cookie is never redacted**: the generic
  defaults alone do not cover a product-specific cookie name. Same mechanism, same doc-citation
  pattern as `review_risk_tier.py`'s `security.extra_risk_keywords`
  (`docs/subsystems/review-ladder.md`); `scripts/repo_manifest.py validate` checks the key's shape
  but not its coverage.

This runtime doc does not override a product repo's own rule about where to test (staging by
default; production only on explicit human instruction). That rule governs which lane an agent
*picks*; this page and the README govern how the infrastructure behaves once picked.

---

For the complete field-by-field reference, see [`live-testing/README.md`](../../live-testing/README.md).
