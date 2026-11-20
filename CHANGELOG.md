# Changelog

All notable changes to this project are recorded here. The format follows
[Keep a Changelog 1.1.0](https://keepachangelog.com/en/1.1.0/). Releases carry a `MAJOR.MINOR.PATCH`
version; while the major version is 0, a minor release may change behaviour.

## [Unreleased] - the licence file and the consulting page are removed (2026-11-20)

### Removed

- The licence file and the consulting page were removed.

## [Unreleased] - a docs page listed private is removed from the public clone (2026-11-20)

### Fixed

- **`runtime-mirror sync` removes a docs page of its own once the private-by-rule list names it.** It counted only
  `live/` and `lane-additions/` as its own in the public clone, so `docs/lane-control-plane/our-changes.md`, listed
  private after an earlier sync had published it, was no longer written and never removed, and `public_tree.py
  check` reported it as a public path with no private source. The sync now also owns `docs/runtime-map.md` and that
  page, each by its exact path, as `public_tree.py` decides ownership; `status`, `sync --dry-run` and the sync name
  the removal. A page missing at the installed commit still blocks and removes nothing.

## [Unreleased] - the IV send fence switch is readable from Cloud Run (2026-11-09)

The operator, 2026-11-09, in the coordinator's question box: "Yes, that one setting only".

### Changed

- **`hooks/block_gcloud_identity.py` lets a session read one env value, `IV_PORTAL_SEND_FENCE_ENABLED`, and no
  other.** Three commands only, `gcloud run services describe`, `run revisions describe` and `run jobs describe`
  (alpha and beta included), are allowed with a `--format` projection whose one field is exactly
  `<container env path>.filter("name~^IV_PORTAL_SEND_FENCE_ENABLED\Z").extract(value)`, the path being
  `spec.template.spec.containers[0].env`, `spec.containers[0].env` or
  `spec.template.spec.template.spec.containers[0].env` respectively. The projection may be any of the five kinds,
  `value(...)`, `json(...)`, `yaml(...)`, `table(...)` or `csv(...)`; each prints only that one value, in its own
  layout (`json` and `yaml` nest it under the path's key names; checked offline with SDK 574.0.0's printer). The field is on no family's `_SAFE_LEAF_FIELDS` list: the describe loop passes it for those three verb
  groups alone (`_FENCE_ENV_VALUE_DESCRIBE_FIELDS`), so the families' other commands, `run services|revisions|jobs
  list` and `run configurations describe` (which shares the `run-service` family), refuse it. It is matched
  exactly, case included, and refused beside any other field. Another name, a name that contains or extends it, a
  case variant, `=` or `:` (case-insensitive in gcloud), `$` (it also matches before a trailing newline, and
  printed such a variable in the offline probe), any looser anchoring, `valueFrom` or a secret reference, the
  whole filtered entry, an unnamed `env`, and the field on any other family all stay denied. Documented in
  `docs/subsystems/gate-chain.md` and `knowledge/gcloud_identity_is_machine_wide.md`.

## [Unreleased] - proof videos are enforced (2026-11-03)

The operator, 2026-11-03, on whether YouTube was up to date: "must be mechanically enforced". Package files this ticket edits, each staged, reviewed and copied in before the PR (REGISTER A10.33, under the coordinator's ruling): `bin/proof-video`, `lib/lane_shared.py`, `bin/lane-ticket`, `bin/lane-state`, `lane-rules.md`, `procedures/green-to-merged.md`, `procedures/uat-runs.md`, `commands/lane-cleanup.md`, `commands/lane-save.md`, `commands/uat-handoff.md`, `agents/proof-video.md`, `hooks/lane-merge-watch.sh`, `hooks/lane-context.sh`.

### Added

- **A ticket cannot be accepted or closed while its proof video is owed.** `proof-video owed <T>` (a package
  file, REGISTER A10.33) decides it; `lane-ticket` refuses the Done moves, and refuses a `completed` close, whenever it exits 3
  or cannot decide, and `lane-state` shows every owed ticket, live lane or cleaned up, from the sweep's snapshot
  (`proof-video owed --all` writing the snapshot file `owed-sweep.json` under `~/.claude/state/proof-video/`, the one path `--write` takes, and only from a complete run; a snapshot missing or more than an
  hour old starts one detached refresh; one over 3 h is shown stale; a missing one reads `not run yet` and is never taken as
  none owed). The sweep lists every PR merged since 2026-10-30 on any base, in date windows, extracts tickets with the
  one matcher `lane-ticket prs` uses (`lib/lane_shared.py`, also a package file), decides each with the gate's own
  `owed <T>`, checks a GraphQL budget floor before every listing call and every batch, and serialises every sweep
  by one lock, `~/.claude/state/proof-video/owed-sweep.lock` (a second sweep exits 5 while the lock is held); `owed <T>` never
  takes it. A run that is not complete (a later `--since`, or `--repo`) says so in its first `partial:` lines.
- **The recognisable ordinary bypasses of `lane-ticket`'s refusal are held by `live/hooks/issue_intake_brake.sh`**,
  which names the `lane-ticket` route: `gh issue close` without a literal `--reason "not planned"`; a `gh api` PATCH or
  POST to an issue endpoint (`repos/<o>/<r>/issues/<n>` or `repositories/<id>/issues/<n>`, normalised for host,
  `api/v3` and case) that sets state closed, unless the payload GitHub applies (the `--input` body when there is one,
  since gh then sends the field flags as query parameters; the fields otherwise) sets a literal `not_planned` reason
  and every readable reason agrees, none expanded by the shell, or whose state the shell expands; a GraphQL `closeIssue` or `updateProjectV2ItemFieldValue` by whole name, and `updateIssue` with
  `state: CLOSED`; and `gh project item-edit`. lane-ticket is the normative refusal; the brake blocks recognizable
  ordinary bypasses; the board detects every remaining violation. Its blind spots (an endpoint or a method given by
  any variable, whoever assigned it: resolving either, plan revision 6c's H2 and its endpoint form, was
  excluded at landing by the coordinator's landing ruling and is UNMET, in the backlog; curl; the web UI; closes outside a Claude session) are listed in its header, each with
  a test that it stays allowed.
- **The coordinator may build an owed video as a last resort**: `live/hooks/coordinator-guard.py` admits
  exactly `proof-video-gsm build <TICKET> <attempt>` and a direct `proof-video build <TICKET> <attempt>`, each
  only for a ticket with no lane worktree left. Every other `proof-video-gsm` form, any other `proof-video owed
  --write`, and raw `gcloud secrets … access`, stay refused.
- **`live/commands/coordinator.md` step 4 reads the board's proof-video lines** (from the snapshot, up to an hour
  behind) and may run the sweep itself with `--write` to the board's snapshot; `not run yet`, an error or `stale`
  is never read as none owed.
- Tests: `live/tests/test_proof_video_owed.py`, `test_lane_ticket_proof_gate.py`, `test_lane_state_proof_owed.py`
  (run as processes in a fake HOME, `proof_video_home.py`, with a fake `gh`; no real GitHub, YouTube or Secret
  Manager call), and new cases in `test_project_na_status.py`, `test_coordinator_guard.py` and the brake's test.
  The four new files are installed, not published: they name the package's GraphQL operations or carry its
  text, so `docs/runtime-mirror/private-by-rule.json` lists them.

### Changed

- **`live/bin/proof-video-gsm` records a failed key fetch** in the attempt's `out/build.log` and marks the attempt
  `failed`, so `owed` names the log rather than an interrupted build. It hands the narration key to
  `proof-video build … --env-fd 3` on a pipe, so the key is never written to a file or put in an argument.

## [Unreleased] - main sessions compact at 250k (2026-11-03)

### Changed

- **Main sessions auto-compact at a 250000-token window instead of 400000** (`autoCompactWindow` in
  `~/.claude/settings.json`), the operator's choice on 2026-11-03 after an efficiency review found that 41% of all weighted tokens
  were cache reads on turns past a 200k context. The implementer keeps its own 600000 window.
  The change register's rows A10.8 and E17 record 250000 as our deviation from the package's 400000, and
  A9.1 the matching "compact at 250k" line in the lane-start brief; `docs/lane-control-plane/our-changes.md`
  names both. `hooks/long_session_nudge.py`'s docstring and comment now describe the 250K window (sessions
  held near ~217K). No threshold changed: the 450K context-size nudge stays the auto-compact-off fallback.

## [Unreleased] - one system, one README, the whole public tree (2026-11-01)

### Fixed (public tree fix 5, 2026-11-03)

- **The public clone's `live/tests` collect and run again.** `live/tests/test_end_session.py` and
  `live/tests/test_queue_action_check.py` import `live/tests/test_lane_auto.py`, which fix PR 4 lists private, so
  both are listed private too: installed, not published. The runtime map's kept-private rows now point at the list
  for each file's reason.
- **Files of ours holding a copy of the external package's code or prose are withheld from the public tree**: the
  24 files a package-text comparison against every version of the external package found holding such a copy, made after
  the Nov 1 install, and the 36 files of ours that import, load or run one of them, swept until none was left. They
  stay installed into `~/.claude`; only publishing stops, until a rewrite makes them clean. README, GLOSSARY and the
  docs index no longer link to the withheld pages, and say which parts run here kept private.

### Fixed (public tree fix 4, 2026-11-03)

- **A scrubbed path can no longer write, read or remove outside the clone.** `scrub_path` in
  `live/bin/runtime-mirror` is the one function that turns a source path into a destination, used by the sync's
  build and by `scripts/public_tree.py`; it refuses a destination that is not in `owned_paths`' canonical form
  (absolute, empty, `.`, `..`, not normalised) or has a `.git` part in any case. `inside` refuses any join of a
  destination whose real path, symlinks resolved, leaves the clone, before the read, write or rollback unlink.
- **`scripts/ci_layout.sh --run` collects `hooks/tests` again:** `hooks/tests/test_test_reaper.py`, which tests a
  module of the product repo that this repository never held, is removed.
- **The documented ShellCheck command exits 0:** the two Python hooks under a `.sh` name are skipped by exact path
  (and printed), and two warnings in `scripts/enforcement_doctor.sh` and `scripts/disk_janitor.sh` are fixed.
- **Four test files that assert lines the external package's programs print are listed private**: installed, not
  published.

### Fixed (public tree fix 1, 2026-11-02)

- **The seven files that carry the external package's text no longer reach the public tree's HEAD.**
  `runtime-mirror sync` now honours
  `docs/runtime-mirror/private-by-rule.json`, parsed and matched by the same `private_list` and `listed` that
  `scripts/public_tree.py` now calls, and leaves a listed `live/` file out of the public clone's HEAD (removing it
  there if an earlier sync published it) while `live/MANIFEST` still installs it. An earlier clone commit not yet
  pushed may still hold such a file, and `scan` and `check` read HEAD only, so the clone's main is never pushed as
  is: the public main gets one commit carrying a checked tree. Making this mechanical is open work.
  `live/agents/review-agent.md` (generated by the package's `bin/build-review-agent`) and six
  `live/procedures/` files of ours, which carry package text, are listed private; the runtime map marks them
  **kept private**; README and GLOSSARY no longer link to them. `live/lib/proof-video/loudness.py`'s ffmpeg
  finder is rewritten in our own words.
- **A package-text guard** (`package_text_hits` in `live/bin/runtime-mirror`): the sync's build and
  `public_tree.py`'s `build`, `check`, `apply` and `scan` refuse a file that repeats, verbatim after whitespace
  normalisation, 4 consecutive non-blank lines (at least 200 characters) of a package file read from this
  machine's `~/.claude` or `~/.codex`, and refuse when they compared none. It does not see a shorter run, a quoted,
  prefixed or reflowed copy, text from an earlier version of a package file, or a package file outside those two
  folders (the package's repository-layer files and `~/.local/bin` scripts) or absent from the machine: the coverage limit in
  [mirror sync](docs/subsystems/mirror-sync.md). `RUNTIME_MIRROR_CODEX` names the `~/.codex` it reads.

### Added

- **`scripts/public_tree.py`** (`build`, `check`, `apply`, `scan`): the whole public tree generated from this
  private repo at a revision, minus `docs/runtime-mirror/private-by-rule.json` (each entry with its reason),
  scrubbed with the mirror's rules and scanned with `docs/runtime-mirror/scan.json`; `check` fails on drift
  between the two, grouped by cause. `runtime-mirror sync` still owns `live/`.
- **`scripts/check_doc_links.py`**: every relative link and `#anchor` in every tracked `.md`, checked offline.
- **`tools/mermaid-check/`** (pinned `mermaid` and `jsdom`) and its stage in `scripts/ci_layout.sh`: every
  Mermaid block parses. `hooks/tests/test_doc_diagrams.py`: every diagram label that names a path or command
  names something real, and every subsystem page, `docs/getting-started.md` and `docs/start-here.md` has one.
- **`docs/start-here.md`**: the whole system for a beginner, and how the agents talk; the glossary entries it
  uses.
- **`docs/subsystems/proof-video.md`**: the one YouTube pathway for every video.
- **`hooks/tests/test_no_package_files.py`** with `docs/lane-control-plane/package-files.json`: no file of the
  Lane Control Plane's package is in this repository. **`hooks/tests/test_readme_counts.py`**: README's agent
  counts match the rosters.
- A diagram on every page under `docs/subsystems/` and on `docs/getting-started.md`.

### Changed

- **README.md** presents the whole system as six peer sections, each saying what ships here and what is the
  external package's design, described; the "Legacy layer" banner is gone, and the gate-chain product is the second
  installable product. **ARCHITECTURE.md** is the gate-chain product's architecture.
- Pages that name the Lane Control Plane's author or files say the design is the external package's, credited, and not in this
  repository.
- Fixtures and prose the public scan refused now use neutral values (phones in 555-01xx, `example.com`, a
  neutral directory name, placeholder paths).

## [Unreleased] - `~/.claude` changes through lanes (2026-11-01)

### Added

- **`live/`**: every file of ours under `~/.claude` (154 at the seed), at its live relative path, with
  `live/MANIFEST` (mode, sha256, path), `live/BASELINE` (the seed's live sha256 for every owned file) and
  `live/lib/owned_paths.py`, the one rule for what is ours. `scripts/live_seed.py` seeds it, checks it against
  the live tree, rewrites MANIFEST and brings in-place edits back by a three-way merge.
- **`runtime-install`** (`live/bin/runtime-install`, `live/lib/runtime_install.py`): installs `live/` at the
  fetched `origin/master` into `~/.claude`. It refuses (before any write) a dirty checkout, a HEAD that is not
  the fetched master, a path that is not ours, a symlink, a held lock, and drift: an owned file edited in place
  since the last install. An edit in place to a file this install does not change is held, not overwritten.
  Writes are atomic, hooks go last, every replaced file is backed up per attempt, a smoke check runs, and any
  failure, or a crash, rolls back to exactly what was there. `live/SMOKE` holds its extra smoke lines.

### Changed

- **`runtime-mirror` is drift-only.** It no longer copies anything out of `~/.claude` and never writes the
  private clone. It reports owned files that differ from the install record (`drift:`, `unrecorded:`), and
  builds the public clone from the private clone at the installed sha: `live/`, scrubbed (paths as well as
  contents), `live/README.md`, `docs/runtime-map.md` and `our-changes.md`. `runtime-mirror map` writes the
  runtime map. The register check now reads `B-T` rows after Part C. `status` and `sync --dry-run` give the
  same answer, and a dry run no longer writes `sync.log`.

### Removed

- **`lane-additions/`**: its twelve files are all owned files, now under `live/` at their live versions. Its
  example mirror config moved to `docs/runtime-mirror.example.json`; the links that pointed at it point at
  `live/README.md`.

## [Unreleased] - accounts and sessions (2026-10-29)

### Added

- **`docs/accounts-and-sessions/`**: a beginner's guide, one page per feature with diagrams, to running
  several Claude accounts and many Claude Code sessions on one Mac beside the Lane Control Plane
  (an external package, installed separately; our changes to it are listed in
  `docs/lane-control-plane/our-changes.md`, kept private): one config folder per account and signing it in
  without pasting a code, the per-account usage sweep, what an account switch does, the Remote Control
  watch, session names on the desktop and the phone and "(archive)" for finished lanes, Claude in Chrome
  per account, VS Code-only sessions, how the coordinator starts lanes, and the check-bypass guard.
- **`lane-additions/`**: the Remote Control watch (`hooks/rc-record.py`, `lib/remote_control.py`,
  `bin/rc-watch`, `bin/rc-restore`, `bin/rc-status`, `bin/rc-title-plan`) and the VS Code session guard
  (`hooks/no-terminal-sessions.py`), with 60 tests on synthetic data (59 run without the Lane Control
  Plane; one skips). Review: a Claude review agent standing in for Codex, then Codex; its three findings
  are fixed (wrapped `claude` launches not refused, the restore after an account switch skipping the
  toggle on stale registry records, `rc-title-plan` listing ended sessions), and so are its round-2 findings
  (here-documents fed to a wrapped or piped shell, attached `env -S'...'` values) and round-3 findings (a
  split delimiter such as `<<'E'OF`, stdin followed to a shell per command and fd rather than per pipeline).
  Codex's round-4 review found that a duplicated fd (`bash 3<<EOF 0<&3`, `bash <<EOF 0<&0`) hid the
  here-document; the guard now follows every fd through the redirections, zsh's MULTIOS reading, pipes,
  groups, loops, subshells, functions and `exec`, and reviews of that fix by the Claude review agent (Codex
  was out of quota) found the further routes fixed with it, including a self-referring fd that made the
  check raise and so allow the command. The tests also check that no case reaches that error path.
- **`docs/lane-control-plane/`**: the Lane Control Plane (the external lane system) as the author's setup runs
  it: an overview with the lane's life from ticket to cleanup, the review gates and Codex with their Claude
  stand-ins, the decision log's machinery, and **`our-changes.md`**, every change we made to the external package and
  every addition beside it, linked next to each credit so none of ours is taken for the package's.
- **`docs/runtime-map.md`** (generated): every installed agent, hook, tool, library, procedure and command,
  marked as the package's, the package's and changed by us, or ours, recomputed from the package's install record.
- **`lane-additions/bin/runtime-mirror`** and its Stop hook `runtime-mirror-trigger.py`: refreshes this
  repository and its private twin from the live `~/.claude` and commits locally (never pushes). The public
  copy is scrubbed by configured replacements and refused, with nothing written, if a forbidden pattern or a
  secret remains, or if the change register has a row `our-changes.md` does not name. Nothing is scheduled.

### Known gaps

- The pages for the older hook layer (`README.md`, `ARCHITECTURE.md`, `gate-chain.md`, `review-ladder.md`,
  `codex-review.md`) carry a banner pointing to what runs today; they are not rewritten.
- Phone (claude.ai) titles are renamed by hand from `rc-title-plan`'s list.
- `no-terminal-sessions.py` does not see a launcher it does not list (`tmux new 'claude'`, `screen claude`,
  a script file that runs claude), nor text other than a here-document piped into a shell (`echo claude | sh`),
  nor code carried in a variable (`x=$(cat <<EOF ...); $x`).
- `rc-archive`, which `is_archived`'s docstring names, exists in the author's setup but is not shipped here;
  without it `archived.json` is edited by hand. The lane automation `rc-watch` calls (`lib/lane_auto.py`) is not
  shipped either; without it `rc-watch` writes one error line a minute to `watch-errors.jsonl`.
- The account picker, the usage sweep, the Token Bank rows and the check-bypass guard depend on the Lane
  Control Plane's files and are described, not shipped; where they change the package's files, the change is a row of
  `docs/lane-control-plane/our-changes.md` (kept private).

## [0.2.0] - Unreleased

A test-suite and packaging release. The suite now runs green from a clean checkout in one defined,
reproducible layout, and the repository gains the files a contributor expects.

### Added

- **Mac dev-tool launchd jobs come from one tracked list** (`schedules/launchd_jobs.json`) plus an untracked,
  gitignored overlay for machine-local values, rendered, diffed and installed by `scripts/launchd_jobs.py`; installed on
  2026-10-27 after operator approval (`install --apply`), and the rendered schedules/com.*.plist files are now
  untracked (62e666b). See `schedules/README.md`. OtherApp #nnnn.
- **`CLAUDE.md` is now a pointer index** (5,539 B, was 116,189 B): the four non-negotiables, the always-on
  one-liners (operator-input duty, secrets, commit hygiene, no PII, no redirect after the pathspec, prior approval
  never carries over), and the fourteen `## N.` headings with one pointer line each. Section text moved verbatim to
  `knowledge/contract/NN_<slug>.md` plus six topical files (`knowledge/contract_history.md`, `oversight_roster.md`,
  `oversight_install.md`, `agent_registry_history.md`, `docs/subsystems/review-ladder.md`, `hooks/agent_pacer.md`),
  all BINDING; the revoked card-200 release exception is a one-line revocation note. `claude_md_rule_net.py`
  registers the relocation files and honours `u2.json` rows carrying `operator_ruling: "2026-10-21 pointer-index"`;
  `model_pin_parity.py` reads §10 from `knowledge/contract/10_review_cadence.md`; the M1 pointer template accepts the
  generated Product shapes; `knowledge/size_budgets.json` budgets the index and every pointed file; the five
  reviewer/implementer agents carry Read-FIRST lines. Operator directive 2026-10-21; OtherApp #nnnn / #nnnn.
- **Per-slot Playwright grants** for `browser-ops` and `product-qa`: `tools:` grants `mcp__playwright-NN__*` per pooled
  slot and `disallowedTools:` denies the five tools each must not hold (JS evaluation, `run_code_unsafe`, drag, drop,
  `network_request`), replacing 216 enumerated names (the main session's agent listing shrinks by about 16K chars).
  `hooks/sync_agent_rules.py` check 10 now carries the allowlist: a slot wildcard needs that slot's five denials, the
  effective grant must equal the 18 tools granted before, and the server tool set is pinned in
  `knowledge/playwright_toolset_pin.json` (`--repin-playwright-toolset`); `--check [--agents-dir]` now really exits 1 on
  a problem. `gen_agent_index.py` renders the denials. OtherApp #nnnn / #nnnn. Re-pin now requires `--from-transcript` and asks through the write gate; exact-shape playwright entries; client-config slot servers checked; missing repos skipped; `repo_registry.json` is a HIGH-tier path. Trust-review fixes: tools:/disallowedTools:
  are read as YAML (invalid YAML, duplicate keys or a missing PyYAML fail closed); slot wildcards only for 01-12; every
  configured playwright-01..12 server in each registered repo's .mcp.json (and ~/.claude/.mcp.json) must run the pinned
  @playwright/mcp version with no --caps/--config (playwright-slot-server-drift); the pre-commit ratchet judges the
  staged-else-HEAD pin, version and registry, not the working tree; --repin-playwright-toolset requires the transcript
  to name the server version in a record the model did not write and labels --tools as caller-supplied, not evidence;
  the pin file is a HIGH-tier review path and write-gated.
- **Contract corpus for the roster check**: `sync_agent_rules.check_consistency` scans the contract corpus (CLAUDE.md
  plus the registered relocation files) and the ratchet judges it staged-else-HEAD; relocated contract files are
  HIGH-tier review paths. An unreadable relocation file or registry is a finding (`contract-corpus-file-missing`,
  `contract-corpus-unavailable`), never a silent skip. PyYAML joins the `test` extra in `pyproject.toml` and the venv
  package list in `scripts/ci_layout.sh`.
- **MEMORY.md byte-budget warning** in `hooks/disk_pressure_check.py` (SessionStart): the current project's
  `projects/<escaped cwd>/memory/MEMORY.md` is measured against the new `memory` section of
  `knowledge/size_budgets.json` (default 6,144 bytes, per-project overrides) and one stdout warning line is
  printed when it is over. Under budget, with no MEMORY.md, or with no budgets file (no budget configured) it
  prints nothing; on any error it prints nothing to stdout (one stderr line) and always exits 0.
  Kill switch `CSA_NO_MEMORY_BUDGET_CHECK=1`. Closes OtherApp #nnnn (warn-only; blocking is a later decision).
  `/trim-memory` (`skills/trim-memory/trim_memory.py`) reads the same budget (6,144 bytes when the file or key is
  absent) as its working target and keeps 24.4 KB as a second, louder line for the client's hard load limit;
  its SKILL.md and `docs/subsystems/skills-and-commands.md` no longer present 24.4 KB as the target.
- **`scripts/ci_layout.sh`** (tested by `hooks/tests/test_ci_layout.sh`) builds the exact layout the test
  suite expects: a throwaway `$HOME` outside `/tmp`, the checkout extracted from `git archive HEAD` as
  `$HOME/.claude`, a clean virtual environment holding the declared test dependencies, pytest's
  `--basetemp` as a sibling of that home, and `TZ=UTC`. Safety rails make it refuse to act on or inside
  a real `~/.claude`. `--run` executes the full test battery and fails on any red result or on a
  location that ran zero tests.
- **A session guard in `hooks/tests/conftest.py`**: the suite aborts, with a pointer to `ci_layout.sh`,
  when the checkout is not `$HOME/.claude`. Opt-out: `CSA_TESTS_ALLOW_FOREIGN_ROOT=1`.
- **`hooks/run_tests.sh`** now runs four test locations (`hooks/tests`, `tools/gtm/tests`, the shell
  tests, the node test; `ci_layout.sh --run` also runs `live-testing/tests`), stops at the first failure, fails a location that ran zero tests, measures
  coverage only when `pytest-cov` is installed, and no longer needs GNU `timeout`.
- **New tests**: the `Task` dispatcher (`pretooluse_task.py`), `record_model_exception.py`, every
  argparse CLI answering `--help`, the guard-wiring check, the mirror-sync dry run, `ci_layout.sh`, the
  agent-roster generator (`hooks/tests/test_gen_agent_index.py`), the packaging pins
  (`hooks/tests/test_packaging_pins.py`: ruff is pinned to one exact version in `pyproject.toml`,
  `scripts/ci_layout.sh` and `.pre-commit-config.yaml`; the pytest configuration lives in
  `pyproject.toml` with nothing shadowing it; the format-exclude regeneration recipe still works), and a
  check that every agent `repo_manifest.py doctor` inspects has a dossier template.
  `hooks/tests/test_kb_sync_report.py` is the former `scripts/test_kb_sync_report.py`, moved so the suite
  collects it.
- **TODO (fill from the final run):** executed test counts from `bash scripts/ci_layout.sh --run` --
  `hooks/tests`: N, `tools/gtm/tests`: N, node tests passed: N.
- **`scripts/check_guard_wiring.py`**: a fail-closed command-line wrapper around the guard-wiring
  self-check, usable as a CI step (exit 1 on any problem, or if it examined no guard modules).
- **`live-testing/allowlist.example.json` and `live-testing/README.md`**: a self-contained example
  allowlist (localhost and `example.com` hosts only, marked `"_example": true`). The production-mutation
  hook's tests now run against in-file test data, and the tests that pin a real allowlist's policy skip
  with a stated reason when that file is absent or is the example.
- **`knowledge/protected_boards.example.json`**: an example registry for the protected-board gate
  (gate 5b), shipped with an empty `boards` list, so nothing is protected until you list boards.
  `scripts/ci_layout.sh` seeds `knowledge/protected_boards.json` from it when that file is absent.
- **Dossier templates** in `templates/oversight/` for `devops-architect`, `observability-architect` and
  `video-producer`. Without them `repo_manifest.py doctor` could never reach zero findings on a fresh
  repository.
- **`hooks/runtime_mirror_sync.py --dry-run [--config PATH]`** exports, redacts and checks into a
  temporary directory and reports what it found, publishing nothing. `--config` is accepted only with
  `--dry-run`.
- **Packaging and lint configuration**: `pyproject.toml` (project metadata; not an installable package;
  `test` and `lint` extras; ruff and pytest settings; ruff pinned to 0.15.18), `.editorconfig`, and
  `.pre-commit-config.yaml` for contributors' own clones.
- **Documentation**: `CONTRIBUTING.md`, `SECURITY.md`, `CODE_OF_CONDUCT.md` (Contributor Covenant 2.1),
  this changelog, `ARCHITECTURE.md`, `GLOSSARY.md`, a documentation index (`docs/README.md`), and the
  agent roster `docs/agents/README.md`, generated by `scripts/gen_agent_index.py` from the agent
  frontmatter, the model pins in `knowledge/model_policy.json` and the new `knowledge/agent_meta.json`
  (the generator fails when the three disagree).
- **`code-reviewer-standard`** (agent, Sonnet): today the confirmatory pass on a trivial change; its
  moderate-tier routing is ON HOLD (OtherApp #nnnn) unless `CSA_MODERATE_SEAT_LIVE=1`. It reads
  `agents/code-reviewer.md` and applies that rubric exactly (it uses the single-file scratch-copy rule
  of `CLAUDE.md` §2 where `code-reviewer.md` says `cp -R`), checks its own routing with
  `review_risk_tier.py` first and stops if it is the wrong reviewer, and is also the cheaper
  confirmatory pass on a trivial change. Pinned `sonnet` in `knowledge/model_policy.json`; explainer
  in `docs/agents/code-reviewer-standard.md`. Plan P8's rollback rule, once moderate routing is live: if the moderate-tier catch rate
  falls below 80% of the Opus baseline, route moderate back to `code-reviewer`.
- **`review_risk_tier.py` prints a third TAB field, the reviewer of record**: `confirmatory-pass`
  (trivial), `code-reviewer` (moderate while the #nnnn hold is on; `code-reviewer-standard` only with
  `CSA_MODERATE_SEAT_LIVE=1`), `code-reviewer` (high), `trust-architect` (any
  trust-surface path). Fields 1-2 are unchanged except that tabs, carriage returns and newlines inside
  the reason become a space. The cheap reviewers are named only for a definite "not trust surface":
  an unanswerable lookup (a repo registered in `knowledge/repo_registry.json` that declares no
  trust-surface globs, a malformed declaration, an empty pathspec, a classifier failure, no repo, or a
  path outside the repo the tool ran in) names `code-reviewer`.
- **`precommit_review_gate.trust_surface_status(paths, repo_root)`**: the one three-valued
  (True / False / None) trust-surface lookup, shared by the gate's denial text and the classifier's
  reviewer column. The gate's unreviewed-commit message now also points at the classifier's third field.
- **`audit_review_attribution.py` flags `wrong-tier-reviewer`**: a `tier=high` review whose only
  corroborating dispatch is `code-reviewer-standard`. `--only wrong-tier-reviewer` and a
  `wrong_tier_reviewer` count in the summary and JSON.
- **`sync_agent_rules.py` check 11, `omit-on-writer`**: an agent that sets `omitClaudeMd: true` (quoted
  or not) must be findings-only. It is flagged for holding `Agent`, `Task`, `Edit`, `MultiEdit`,
  `Write` or `NotebookEdit`, for having no `tools:` line (which inherits every tool), or for being on
  the keep-the-contract list.
- **A byte budget for the contract (M2), inside `hooks/pre_commit_ratchet.py`**: a fourth, blocking check
  on every `git commit`. `knowledge/size_budgets.json` lists a byte budget per contract file; the staged
  blob of a budgeted path may not exceed it, and a budget may only go down. When the budget file is itself
  in the commit, every budgeted path is measured, so a budget cannot be set below a file's real size. The
  check runs before the `CSA_DISABLE_HOOKS` short-circuit. `CSA_ALLOW_SIZE_BUDGET_OVERRIDE=1` waives it for
  that one commit; every use is logged to the enforcement ledger as `size-budget-override`, and an override
  whose ledger row cannot be written is not honored.
- **`scripts/contract_relocation_check.py` (M1)** proves that trimming the contract moved text instead of
  losing it. Every unit of the BEFORE file must be verbatim (case-folded, word-bounded) in the AFTER file
  or a named destination, be a pointer, or carry a reviewed ledger row. It is RED when a qualifier, number
  or negation is added or changed at a unit's edge, when a held sentence changes, when a numbered rule or
  `## N.` heading changes, when text headed for a published destination is not explicitly classified
  public, and when a run adds more than 150 words. Ledgers, held sentences and the layer-copy manifest live
  in `knowledge/relocation_ledgers/`. Tested by `hooks/tests/test_contract_relocation_check.py`, which
  skips itself in a checkout that does not carry the script.

### Changed

- **Ask gate 9 for recursive `rm`, opt-in by marker** (operator 2026-10-22). New `hooks/rm_scratch_gate.py`, run from
  `pretooluse_bash.py` only while `~/.claude/.rm_gate_on` exists. A cheap screen skips commands whose `rm` word has no
  recursive-looking flag, `$`, `xargs`/`-exec` or `$` command word (`grep -rn rm docs | head`, `docker rm -f x | cat`). A conservative
  allowlist: a recursive `rm` is silent only when every operand is a literal absolute path (or `$TMPDIR/<x>`, or a
  variable assigned once to one) strictly below `/tmp/<x>`, `/private/tmp/<x>`, `$TMPDIR/<x>` or this session's own
  `claude-*/<project>/<session-uuid>/` folder, by realpath; substitutions, eval/source, loops, `ln`, `..`, globs, `~`,
  relative paths, pipes, xargs, `find -exec/-delete` and any analysis fault ask. While the marker exists the
  `settings.json` rules `Bash(rm -rf:*)` / `Bash(rm -fr:*)` are removed; removing the marker requires restoring them.
  In a subagent (hook event carries a non-empty string `agent_id`) every ask from gates 7, 8 and 9
  is emitted as a deny with the same reason, since nobody can answer a background agent's prompt (operator ruling);
  foreground subagents are denied too. An exception in an earlier gate no longer skips the ask gates. `git rm` is not
  treated as a recursive delete; `gsutil rm -r` still asks. The load-failure ask is logged. `bash_gate.sh` gained arms for the rm spellings
  (case, quotes, backslash, tab, `-delete`). Docs: `docs/subsystems/gate-chain.md` Gate 9. Tests:
  `hooks/tests/test_rm_scratch_gate.py`, `hooks/tests/test_bash_gate_patterns.sh`.
- **Gate 9 screen no longer skipped by a quoted delimiter** (OtherApp #nnnn). `_RUN_BY_OTHER` and the `find -delete` check
  stopped at `;`, `&` and `|` even inside quotes, so `echo x | xargs -d "&" rm` (the piped text can supply `-rf`) and
  `find -name "a;b" -delete` skipped the analysis. A second pass over the command with quoted `;&|` blanked now also
  triggers it (an extra trigger only; `_flat` and the other screens read the text they always did). Tests: 4 ASK rows for
  the quoted delimiters, 4 for the `sh -c`/`bash -c` forms a first draft let through, 4 ALLOW rows for harmless
  `xargs echo; rm -f` lines (reviewer of record: trust-architect, 3 rounds, 0 blockers).
- **Gate 9 switched on (operator 2026-10-22).** `~/.claude/.rm_gate_on` created and `Bash(rm -rf:*)` / `Bash(rm -fr:*)`
  removed from `settings.json` `permissions.ask`: a recursive rm now asks only when its target is outside `/tmp`,
  `$TMPDIR` or the session's own scratch folder (and is denied in a subagent).
- **The hook gates now cover every non-rm settings Bash ask rule (#nnnn, step 2).** Those rules hang background
  subagents, which cannot answer a prompt, even when every hook allows the command (`git stash list` hung behind
  `Bash(git stash:*)`). Gate 7 now also asks on `git filter-branch`, `gh issue delete`, the `gcloud` run
  services/revisions/jobs, projects and secrets deletes, `gcloud secrets versions destroy` and
  `firebase firestore:delete`. In `pretooluse_bash.py`, a gate-1/1c block that prints no deny (log-only, or the own-env
  escape) still asks, or is denied in a subagent, so the escape hatch now waives only the deny for those gates. A gate-7 fault asks on any command that could be outward, and a
  gate-chain fault asks on any git state verb. `resolve_block` now reports `chain_failed` on its out channel.
  `CSA_NO_OUTWARD_ASK=1` now suppresses only the main-session gate-7 ask; a subagent is still denied.
  `subagent_stall.py` names a stall from the project-layer ask rules too, not only the user layer. The settings rules
  stay in place until operator card OtherApp #nnnn is approved. Docs: `docs/subsystems/gate-chain.md`,
  `hooks/subagent_stall.md`. Tests: `hooks/tests/test_ask_rules_parity.py`, `test_no_bash_ask_rules.py`, and the
  updated `test_outward_action_gate.py`, `test_subagent_stall.py` and `test_pretooluse_bash.py`.
- **Gate 7 sees flags placed between command words, and value-taking wrappers (#nnnn follow-up).** `gh issue -R
  o/r delete 5`, `gh -R o/r pr merge 3`, `gcloud run --project p services delete svc`, `timeout 60 gcloud secrets
  delete s`, `nice -n 5 gcloud projects delete p`, `sudo -u ci git push`, `stdbuf -oL git push`, `npx firebase-tools
  firestore:delete` and `firebase firestore:databases:delete` were allowed silently; each now asks (denied in a
  subagent), as were `gh -X POST api ...`, `gh --title t pr create`, `stdbuf -o L git push`, `sudo -iu ci git push`,
  `npx firebase-tools@latest deploy`, `npx -c 'git push'` and `env -S 'git push'`. gh drops its flags wherever they
  sit and treats a word after a flag as a possible value for both command words; gcloud matches its command words
  with possible flag values between them; the pass-through unwrap skips the option values of `sudo` (read the way getopt
  does, so `-iu ci` and `-uroot` both work), `nice`, `timeout` (and its duration), `env`, `stdbuf`, `time`, `ionice` and `npx`/`bunx`, checks an `npx -c`
  or `env -S` value as a `sh -c` body, and reads `pkg@version` as `pkg`; the unbalanced-quote fallback covers the new
  shapes. Tests: 51 new outward rows (all but 5 attached-value guards fail on the old gate) and 18 read rows in
  `hooks/tests/test_outward_action_gate.py`. Docs: `docs/subsystems/gate-chain.md` and the module docstring, which
  now also says the kill switch suppresses only the main-session ask.
- **One decision object per hook run.** `_lib.emit_pretooluse_deny` and `emit_pretooluse_ask` set a module flag before
  printing and, once `arm_single_decision()` has armed the run, refuse a second object; `pretooluse_bash.main` skips the ask gates once any decision was emitted, so a
  deny printed by an earlier gate that then raised can no longer be followed by a gate-9 ask on stdout.
- **Auto-compact is back on** (`autoCompactEnabled: true`, `autoCompactWindow: 200000`, so sessions compact near
  167K) after being off from 2026-10-21. A new SessionStart hook with matcher `compact` tells the compacted session
  to re-read its lane handoff. Operator 2026-10-22: sessions must free their own context without a manual `/clear`.
- **The test suite no longer reads the machine it runs on.** The settings-wiring test reads the
  checkout's `settings.json`; tests that needed a live allowlist, `launchctl`, installed job plists, a
  per-machine ledger or an optional private telemetry parser now use sandboxed data or skip with a
  stated reason; the telemetry degrade-path tests run when that parser is absent; the workflow
  model-gate test sets `CSA_ENFORCE=1` itself instead of relying on a global enforcement marker; the
  `.gitignore` protection tests detect the allow-list model and skip on a conventional ignore file; the
  node triage test no longer depends on a commit absent from this history.
- **Scripts take repository roots from `knowledge/repo_registry.json`** instead of a default product
  path: `scripts/disk_janitor.sh` (which also refuses an unusable `HOME`) and
  `schedules/run_oversight_job.sh` (browser-pool priming). The shell gates (`hooks/bash_gate.sh`,
  `hooks/post_bash_gate.sh`, `hooks/agent_router_path.sh`) are `shellcheck -S warning` clean, and the
  set of commands `bash_gate.sh` matches is pinned by a table test.
- **Lint**: every finding of ruff's default rule set (`E4`, `E7`, `E9`, `F`) was fixed at its cause,
  without autofix, and `ruff check .` is clean.
- **`pytest.ini` is replaced** by `[tool.pytest.ini_options]` in `pyproject.toml`.
- **README rewritten** for a first-time reader: what the runtime is, its three original ideas, what
  each gate blocks, a repo map, the agent roster summary and honest caveats. The token-cost figure is
  now stated as a rough list-price estimate ("on the order of tens of thousands of dollars") in
  README, `POSTMORTEM.md` and `CLAUDE.md`.
- **`settings.json` template trimmed to the runtime's own wiring**: it now also wires the `Workflow`
  model gate, the Playwright mutation guard (`block_prod_mutations.py`), the disk-pressure check and
  the Bash failure path; personal preferences (voice cues, theme, status line, plugins, effort level)
  and the Keychain-reading auto-allow are gone. The model/effort drift guard and the agent router
  and obligations hooks are opt-in, not wired. Four token-printing commands (`gh auth token`,
  `gcloud auth print-access-token`, `gcloud auth application-default print-access-token`,
  `gcloud secrets versions access`) are denied; the two Drive- and Gmail-specific deny entries are gone.
- **The agent router asks for fewer, better-aimed reviews** (`hooks/agent_router.py`,
  `knowledge/agent_triggers.json`). A plan file is a "must" review only when it names a high-tier path,
  directory or bare high-risk file name (including the repo's own extra risk keywords) or runs past 150
  lines; otherwise it is a hint. An edited agent definition gives one hint per review unit (a unit
  starts at the first edit after the reviewer was last dispatched) but every changed file keeps its own
  obligation, so the Stop reminder names all of them and one dispatch after the last edit clears them
  all. Calls silenced by `~/.claude/.router_off` are logged to `.agent_router_state/router_off.jsonl`.
  The reviewer lists in `GLOSSARY.md`, `ARCHITECTURE.md`, `docs/subsystems/review-ladder.md` and
  `docs/subsystems/telemetry-and-spend.md` now include `code-reviewer-standard`.

### Fixed

- **Lane sync-merge gate fix** (`hooks/check_staged_scope.py`, `hooks/land_door_gate.py`, `hooks/rm_scratch_gate.py`,
  `skills/lane-land/SKILL.md`, `docs/subsystems/gate-chain.md`, a91f902): while a merge is in progress,
  `check_staged_scope` narrows a merge commit with no pathspec to the lane's own paths, and only when every one of these
  holds: the committed main-tree manifest says `local_merge`; the base exists as `refs/heads/<base>`; MERGE_HEAD holds
  exactly one sha; that sha is an ancestor of the base and not already in HEAD; the repo is not shallow. Ancestry is read
  with grafts, replace refs and the commit-graph ignored. A path the lane changed since the merge base still counts, so
  deleting lane files, reverting lane fixes, or taking `--theirs` stays counted; anything else scores the full staged
  set. A size or scope denial of a lane sync merge is reported to the dispatcher, not carded to the operator (the
  lane-land skill). `land_door_gate` does not treat `git merge-base` as a landing. With a recursive rm present,
  `rm_scratch_gate` asks on zsh rebinding forms (`set -A`, `print -v`, `hash -p`/`-d`, `${(...)name::=}`,
  special-parameter names as standalone words); it is a best-effort denylist with documented leftovers. It no longer
  asks on a plain upper-case `NAME=(words)` array assignment or on a whole-array or constant-index read (`${A[@]}`,
  `${A[0]}`) elsewhere in the command; an rm target taken from an array or variable still asks. OtherApp #nnnn, GH #nnnn,
  GH #nnnn.
- **The land-door gate reads `$'...'` the way bash 3.2, bash 5 and zsh do** (`hooks/land_door_gate.py`, b0b1ccf):
  every ANSI-C body is decoded in two dialects, a bash one where a NUL ends the string and a zsh one where a NUL is kept
  and `\c` is a literal `c` (which also covers bash 3.2's literal `\u0000`). Each dialect is read from every `$'` start
  and by a quote-aware left-to-right pairing decoded in place, and the gate denies when any reading names a landing
  verb. Now refused: a valid escape beside one bash keeps literally (`eval $'git \155erge \x lane-a'`, which the old
  decoder read from the raw body), a misaligned `$'` whose word continues past its closing quote, a NUL or `\u0000`
  before the verb, and zsh's `\c` spelling. The decoder is total and the cost stays linear; ordinary `$'...'`
  arguments stay allowed. Gate 2c in `docs/subsystems/gate-chain.md` says so. Follow-ups: #nnnn (an apostrophe in a
  comment hides a later verb; this predates the change), #nnnn, #nnnn, #nnnn. OtherApp #nnnn (reviewer of record:
  trust-architect, 3 rounds).

- **A zsh glob qualifier that runs code is opaque, a deep in-shell body is opaque, and a glob or brace command word is
  dynamic (#nnnn part a, round 8 of the final review; security: B1 and B2 were ALLOWED end to end).** B1: a glob
  qualifier `(e:code:)`, `(e{code})`, `(e'code')` or `(+func)` runs its code in the current shell while the filename is
  generated, so `: *(e:'cd T':); git commit -m x -- a.py` committed in T while `resolve_git_cwd` answered the session
  directory, and `: *(e:'git stash':)`, `'git checkout main'`, `'git push origin main'`, `'git add -A'`, `'gh pr merge 1'`
  hid a git or gh verb from gates 1, 2 and 7 (the second half is also at HEAD). One lexer-level predicate,
  `_lib._has_code_qualifier` (unquoted, glued to `(`, `e` or `+` in the group; quotes, `$( )` and heredoc bodies read like
  the splitter), now feeds the cwd walk (`opaque`, kind B: `git -C` does not clear it), `git_segments` (a
  `["git", CODE_QUALIFIER_SENTINEL]` segment, so gates 1 and 2 deny as `zsh-glob-qualifier-code`) and
  `outward_action_gate.find_outward` (gate 7 asks, a deny in a subagent). Plain qualifiers (`*(.)`, `*(N)`,
  `*(/om[1,3])`), quoted text, a commit message and a quoted-heredoc body are unaffected; `*(m+3)` and `*.(png|jpeg)` are an
  accepted over-deny when the command names git or gh. B2: the depth-limit branch of `_walk_cwd` did not set `opaque`,
  although the docs and the deny text said nesting past three levels was fail-closed; past the limit an `eval` or `trap`
  body that runs in this shell now sets `opaque` unconditionally, while a body in a subshell, a `$( )` value or `bash -c`
  keeps its answer. N3: a glob or brace command word (`c[d] T`, `c?  T`, `c{d,e} T`) is a dynamic program word;
  arguments, `[ -f x ]` and `a[i]=v` stay resolved. `gate-chain.md` moves the `always` block `cd` to kind A (N1),
  drops the stale `x= $(echo cd T)` residual (N2), adds the zsh 5.10 `${ cmd }` / `${| cmd }`
  residual (N4) and names the glob-qualifier class; the dispatcher deny text matches the code. New rows in `test_lib.py`,
  `test_pretooluse_bash.py`, `test_outward_action_gate.py`, `test_block_branch_ops.py` and `test_block_unscoped_commit.py`
  fail on the round-7 code (83 red) and pass now.
  **Round 8b (final review, loop 5; B1, B1b, B3 and B4 were ALLOWED end to end):** (B1) the predicate missed three shapes
  zsh runs in the current shell: a backtick before the group (``: *`:`(e:'cd T':)``), GLOB_SUBST (`x='*(e:cd T:)'; : ${~x}`,
  `$~x`, `setopt globsubst`, `set -o glob_subst`, `emulate sh`, each with an unquoted expansion after it) and a qualifier
  letter built at run time or quoted (`*($x:'cd T':)`, `*($'\145':...)`, `*('e':...)`); a group that holds `$`, a backtick,
  a quote or a backslash is code too. (B1b) gate 7 asks on ANY code-running qualifier, not only on git or gh, so
  `: *(e:'firebase deploy':)` and `gcloud run deploy` no longer pass. (B3, a regression against HEAD) in-shell code the walk
  cannot read (a dynamic command word including a glob or brace word, `eval` with an expansion, `emulate -c`, `source` / `.`)
  was kind A and a later `cd /abs/s` or `git -C /abs` "cleared" it, though that code can run `disable cd`; it is now kind B
  (opaque) unless it stands in a subshell, a pipeline or `$( )`. (B4) the alias, galias, salias, `dis_*`, builtin, command,
  reserved-word and option tables are now treated like `functions[...]`: every write is opaque (`aliases[x]='cd T'; eval x`,
  `set -A aliases ...`, `typeset -g 'aliases[x]=...'`, `galiases[QQ]=...`, `aliases[git]=...`). `gate-chain.md` reverts the
  command-word substitution to kind B and the deny text matches. New rows in `test_lib.py`, `test_pretooluse_bash.py`,
  `test_outward_action_gate.py` and `test_block_branch_ops.py`; `test_an_absolute_dash_c_clears_kind_a` no longer locks in
  the fail-open (a dynamic word is not cleared by a later `cd` or `-C`; `pushd` and `command cd` still are).
  **Round 8c (final review, loop 6; B1 and B2 were ALLOWED end to end for the cd and for every git, gh, firebase and gcloud
  verb in the code):** (B1) the glue test read the previous character, so three shapes escaped it: a numeric range closed by
  `>` (`: /dev/fd/<->(e:'cd T':)`, no planted file needed), a `{` inside a word (`/dev/fd/0{(e:..:),}`) and an escaped `$`
  (`*\$(e:..:)`). Glue is now decided from the word state (`_lib._paren_is_glued`): the range's `>`, a word-internal `{`, an
  escaped `$` and the second `$` of `$$` are word characters; `$(`, `<(` / `>(`, a word start and `${(flags)x}` are not. (B2) the
  GLOB_SUBST test is now `_lib._expansion_runs_code`, a lexer-style read of the leading operator run (operators, an optional
  flag group, more operators), so `${(@)~x}`, `${(s: :)~x}`, `${=~x}` and `${(e)~x}` count; the `e` parameter flag (`${(e)x}`,
  quoted or not) is a hit for git_segments and find_outward as well as the walk (a flag argument such as `${(s:e:)x}` is not);
  and any write to `options[...]` that names `globsubst` or builds its key at run time (`options[globsubst]=on`,
  `options+=(...)`, `set -A options ...`, `typeset 'options[globsubst]=on'`) enables GLOB_SUBST for all four consumers, not the
  walker alone. `gate-chain.md` names the glue and expansion rules. New rows in `test_lib.py`, `test_pretooluse_bash.py` and
  `test_outward_action_gate.py` (105 red on the round-8b code, all green now).
  **Round 9 (final review, loop 7; B1 and B2 were ALLOWED end to end):** (B1) `_lib._tokenize` applies the POSIX double-quote
  rule before `shlex.split` (`_posix_double_quote_escapes`): a backslash before `$`, a backtick, `"`, `\` or a newline is
  removed inside double quotes, so an escaped backtick, `\${~x}`, `\$~x` and `\${(e)x}` in an `eval`, `trap`, `bash -c`,
  `zsh -c` or `sh -c` body reach the scans the way the inner shell runs them (the old "named residual" is gone). (B2)
  GLOB_SUBST is command-wide state: `_text_enables_globsubst` reads the raw text, and any enabler anywhere (a quoted
  `eval` / `trap` / `emulate -c` body, `setopt -m` patterns, `-o globsubst` / `--globsubst` / `-o glob_subst` on `zsh`,
  `sh`, `bash`, `ksh` or `emulate`) runs the whole scan in the GLOB_SUBST class (`_qscan(forced=True)`); an error reads
  as an enabler. `emulate ... -c BODY` is a nested body now (`nested_command`), which also closes `emulate zsh -c 'git
  stash'`, allowed by gates 1 and 2 before. `_has_code_qualifier` recurses through every nested body to depth 8 and reads
  True past it. Accepted over-deny: a message naming `globsubst` or `setopt -m` beside an unquoted `$` expansion. Docs:
  `docs/subsystems/gate-chain.md` (fail-closed section; the `\$` residual replaced). New rows in `test_lib.py`,
  `test_pretooluse_bash.py`, `test_outward_action_gate.py`, `test_block_branch_ops.py` and `test_block_unscoped_commit.py`
  (32 B2 and 20 B1 shapes were open before the fix, 0 now).

- **Gate 7 reads `gh api` flag values as values, not as the endpoint, method or GraphQL marker (#nnnn).**
  `_gh_api_is_mutating` took the first word that did not start with `-` as the endpoint and looked for `graphql`
  and `-X` in every token, so `gh api -H repos/o/r/issues repos/o/r/git/refs -f ref=x` (the header's value passed
  for the routine issues endpoint), `gh -H repos/o/r/issues api ...`, `gh api -H graphql ...` and `... -H -XGET` (a
  header whose text is `-XGET`) all went unasked, as did the bundled and long spellings pflag accepts
  (`-iXPOST`, `-iX POST`, `-if ref=x`, `-iFref=x`, `--raw-field=`, `--field=`, `--input=`). The new
  `_gh_api_parse` walks the arguments the way gh does: it consumes the value of `-H -X -f -F -q -t -p -R --input
  --hostname --cache` and their long forms, handles `--flag=v`, `-Xv`, `-X=v` and bundled shorthand, takes the
  method from a properly parsed `-X/--method` only (else POST when any body flag is present, else GET), and fails
  closed (asks) on an unknown flag, a value flag with no value, or a method other than GET/HEAD/OPTIONS. The
  routine issues/labels exemption now needs every positional to match `repos/<o>/<r>/(issues|labels)` (query
  stripped, no `..`/`%2e`) and a readable non-DELETE method, so a routine issue POST with a header
  (`-H 'Accept: ...'`) and `gh -R o/r api repos/o/r/issues -f ...` stay free. A GraphQL body the gate cannot read
  (`--input`, `-F query=@q.graphql`, `-f query=@-`, a `query=` that is empty or starts with `$`, a `$(` or backtick
  in a word) now asks too; a bare `$` (a GraphQL variable) does not. 32 `find_outward` rows fail on HEAD (27 that
  must ask and 5 over-asks that must stay free), plus the `_gh_api_parse` unit rows; `gate-chain.md` and the module
  docstring describe the exemption and the parser.

- **Gate 2b reads nested bodies through the shared reader and fails closed past its depth limit; `coproc NAME { ...; }`
  no longer hides the command (#nnnn part b).** `_invokes_commit_wrapper` scanned a nested body with only
  `block_gcloud_identity`'s three extractors, so `eval -- python3 scripts/safe_commit.py`, `bash -co pipefail
  "python3 scripts/safe_commit.py"` and `echo x | xargs python3 scripts/safe_commit.py` ran the commit wrapper past
  the gate; it now unites those extractors (here-strings, heredocs) with `_lib.nested_command`, the reader gates 1, 2,
  1d and 7 use. A body more than four levels deep returned False unread; it now fails closed on its raw text (a Python
  interpreter naming the wrapper, or the script at a command position), while reading the file at any depth stays
  free. In `_lib.unwrap_command` the NAME of `coproc NAME { git stash; }` (also `coproc NAME if/while/until ...`) was
  read as the program, hiding the command from gates 1, 2, 2b and 7; it is now dropped, but only before a compound
  command, so `coproc NAME git stash` (bash runs a program called NAME) hides and surfaces nothing. 28 new rows fail
  on HEAD (11 `test_lib`, 4 gate 7, 13 gate 2b: the shapes above plus the 5-, 6- and 8-level nests and six stacked
  `eval`s); review fix: the fail-closed raw check missed the bare wrapper (`python3 scripts/safe_commit.py`, also
  after `cd x &&`) at six or more levels because every outer level leaves a closing quote right after `.py`, so the
  past-the-limit check now accepts a quote there (`_WRAPPER_RAW_DEEP_RE`; 6 new rows, 4 of them red at 6 and 8
  levels). The rest of the new rows are tagged `guard` and already passed. Gate 2b still does not read
  `uv run`, a pipe into a shell or a dynamically built name; `gate-chain.md` and the `_invokes_commit_wrapper`
  docstring say so.

- **Gates 3, 3b and 4 resolve the directory the commit really runs in, and a commit whose directory the text does
  not name is denied (#nnnn part a).** `effective_git_cwd` read only a leading literal `cd X &&` and, in the first
  git segment, ANY `-C` as a directory, so `git commit -C HEAD -- a.py` (and `git log -C 5 -1 && git commit ...`)
  resolved a path that is not a repo and the review, scope and claim gates allowed an unreviewed commit (B1), and
  `env -C /other git commit`, `sudo -D`, a `cd` inside `bash -c` or a `;`-joined `cd` were all judged against the
  session cwd. New `_lib.resolve_git_cwd(command, cwd) -> (directory, resolved)` walks the command segment by
  segment (`cd`, `env -C`/`--chdir`, `sudo -D`/`--chdir`, the commit's own global `git -C` via `_scan_git_globals`,
  nested bodies below depth 3, subshell and pipe scoping, redirects dropped from a `cd`); a `;`, newline, `||` or `&`
  after a `cd` keeps both directories, and a commit resolves only when exactly one path remains. Review fix (B1):
  a `cd` right after a `||` is conditional (bash skips it when the left side succeeds and a later `&&` still runs the
  commit), so the directories before it stay candidates through every later `&&` (`true || cd /x && git commit` is
  unresolved; it used to resolve /x, a non-repo, and gates 3, 3b and 4 ALLOWED the unreviewed commit), and a `cd`
  through an external launcher (`env cd /x`, `nice`, `nohup`, `sudo`, `timeout 5`, `caffeinate`) moves nothing, since
  it is a child process (`builtin`, `time` and `VAR=val` prefixes keep the builtin; `command cd` is unresolved since round 7: zsh runs the external cd, bash the builtin). As defence in depth a
  commit the command's own text moved to a directory that is no git repository is denied as
  `unresolvable-commit-cwd` too; 32 new rows fail without these. An `eval` body runs
  in the CURRENT shell, so its ending directory is carried back into the parent's walk (`eval 'cd /o' && git commit`
  commits in /o; a shell `-c` body, `xargs` and a piped `eval` stay subshells); review fix: 11 rows failed before it.
  `effective_git_cwd` is now its first element. A commit that does not resolve is denied by the dispatcher as
  `unresolvable-commit-cwd` under its own `commit_cwd_resolver` label (no escape hatch; a recorded review never
  clears it; the deny text names the `git -C /abs/path` re-issue), `check_staged_scope.decision_for_event` takes the
  resolved `where` for `merge_in_progress` and the lazy repo root, and `posttooluse_bash` skips the commit-author
  record instead of crediting a guessed HEAD. 120 `test_lib` rows, 16 dispatcher rows and 2 staged-scope rows fail
  on HEAD (the rest are guards). `gate-chain.md` documents the walk and the new fail-closed reason. Not closed (to be
  filed under #nnnn): `--git-dir`/`--work-tree` and `GIT_DIR=`/`GIT_WORK_TREE=` prefixes; shell functions, aliases,
  `CDPATH` and a `cd` in a loop body feeding an earlier iteration; an unquoted `$(`/backtick inside git's own argv
  (`git -C $(pwd) commit`) splits it so gates 1 to 4 never see a git commit; the standalone
  `check_staged_scope.main()` still reads the session cwd.

- **The commit-directory walk reads the last command of a pipeline the zsh way (#nnnn part a, B1).** The walk
  treated a `cd` or `eval` after a `|` as a subshell, which is bash's rule; the Bash tool runs zsh, where the last
  command of a pipeline runs in the current shell. `true | cd /o && git commit -m x -- a.py` therefore resolved to the
  session directory and, with an unreviewed edit in `/o`, was ALLOWED with no log row (the same command without the
  pipe was denied `unreviewed-commit`). A `cd`, `pushd`, `popd` or `eval` that is the last command of a pipeline (a `|`
  before it, none after, no `&`) now adds its target as a candidate beside the directory in force, so the commit is
  unresolved and denied `unresolvable-commit-cwd`; a middle or first pipeline command, a backgrounded one and one in
  parentheses still move nothing, and a later `cd` that runs on both paths still decides it. A `cd`, `pushd`, `popd` or
  `eval` under `repeat N` is unknowable (the zsh precommand modifiers are read in the shared unwrap, see the next
  bullet). `gate-chain.md` no longer says a segment on either side of `|` is a subshell.
  13 `test_lib` rows and 4 dispatcher rows fail without the change (the dispatcher rows use a clean session repo and an
  unreviewed edit in the target, which the old walk allowed).

- **zsh's `noglob`, `nocorrect`, `-` and `repeat N` are read once, in the shared unwrap, so every gate sees through
  them (#nnnn part a, B1 round 3; the hole is also at HEAD).** These words run the command that follows in the
  current shell (zsh 5.9: `noglob git checkout -b x` switches the branch), but `_lib._unwrap`, which every gate
  shares, did not know them; only the commit-directory walk stripped them, through a private `_ZSH_PRECOMMANDS` set.
  `noglob git stash`, `nocorrect git stash`, `- git stash`, `repeat 1 git stash`, `noglob git checkout main`, `noglob git
  reset --hard HEAD`, `noglob git push origin main` (no push prompt), `repeat 2 git push origin main`, `nocorrect gh pr
  merge 5`, `noglob command git stash`, `command noglob git stash`, `noglob env -C /x git stash` and `noglob git
  commit` / `nocorrect git commit` / `repeat 1 git commit` / `- git commit` (past the review gate) were all ALLOWED with
  no log row. `noglob`, `nocorrect` and `-` are now control words and `repeat` a launcher that takes one count
  (`PASSTHROUGH_PROGRAMS`, `PASSTHROUGH_POSITIONALS`); the walk's private loop is deleted and reads `repeat` from
  `unwrap_command_launchers`. 55 dispatcher rows (gate 1 stash, checkout and reset; gate 7 push and PR merge; gate 3b;
  each with the `command noglob` and `noglob command` forms) fail at HEAD; `gate-chain.md` says every gate reads
  through them.

- **The commit-directory walk no longer returns a resolved answer for directory changers it does not model (#nnnn
  part a, B2 round 3).** The walk knew `cd`, `pushd`, `popd` and `eval`; zsh has more. `chdir /o && git commit` (zsh's
  builtin synonym for `cd`), `builtin chdir`, `true | chdir /o &&`, `function f { cd /o; }; f && git commit`,
  `emulate sh -c 'cd /o' && git commit` and `source x.sh && git commit` / `. x.sh && git commit` all moved the shell
  while the walk answered the session directory as resolved, so an unreviewed edit in the real target was judged
  against a clean session repo and allowed. `chdir` is now read like `cd` everywhere; `source`, `.` and `emulate ... -c`
  leave the directory unknowable; a command that defines a function (`function f` or `f()`) and also holds a `cd`,
  `chdir`, `pushd` or `popd` word is unresolved. The new `test_lib` rows and 8 dispatcher rows (a clean session repo, an
  unreviewed edit in the target) fail without the change.
  `gate-chain.md` no longer presents the list as complete and names what is still unmodelled (a function or alias from
  an earlier command, `AUTO_CD`, `chpwd`/`precmd` hooks).

- **The commit-directory walk reads a backslash-newline and the `functions` array the zsh way (#nnnn part a, review
  round 4).** zsh drops a backslash-newline pair wherever it stands, even in the middle of a word, but `_split_segments`
  took it as a newline, so the `cd` was cut off from its operand or its `&&` and the walk skipped the segment it could
  not tokenize unless that segment mentioned git. `cd \<nl>/o && git commit`, `c\<nl>d /o && git commit`,
  `cd /o \<nl>&& git commit` and `cd /o \<nl>; git commit` all came back resolved to the session repo, and a commit in
  another repo was allowed with no log row (two of the four looked denied only because the pytest temp path held the
  word `git`). `_lib._drop_line_continuations` now removes the pairs outside single quotes before the walk (every nested
  body too), and a segment that cannot be tokenized but holds a `cd`, `chdir`, `pushd`, `popd`, `eval`, `source` or `.`
  word is an unknown directory. A function defined through zsh's `functions` array (`functions[f]='cd T'`,
  `functions=(f 'cd T')`, `functions+=(f 'cd T')`) was not seen as a definition (zsh 5.9 runs the body in the current
  shell); `_FUNC_DEF_RE` now matches it. The new `test_lib` rows and 9 dispatcher rows (a target path without the word
  `git`) fail without the change; `gate-chain.md` documents both and names `autoload` as unmodelled.

- **The commit-directory walk reads a compound command that a `|` or `&` follows as one subshell (#nnnn part a,
  review round 5; a regression against the old leading-`cd` reader).** The walk decided per segment whether a `cd` is
  confined, from the operators next to that segment only; a `|` written after a closing `}` never reached the `cd`
  inside the group, and nothing tracked `{`, `if`/`while`/`until`/`for`/`case` bodies, zsh's short forms or the
  anonymous `() { ...; }`. `{ cd $O && true } | cat && git commit -m x -- a.py` was ALLOWED with no log row when the
  session repo held an unreviewed edit (the plain `git commit` was denied `unreviewed-commit`), and zsh 5.9 committed
  in the session repo and left `$O` untouched. The walk now keeps a group stack: it saves its state where a group opens
  and, at the closer (`}`, `fi`, `done`, `esac`, `end`), restores it when a `|` or `&` follows and takes the union with
  it when the group is the tail of a pipeline (unresolved, denied `unresolvable-commit-cwd`); a quoted or backslashed
  brace is not a closer. `_FUNC_DEF_RE` also matches the anonymous function `() { ...; }`. 19 `test_lib` rows and 7
  dispatcher rows fail without the change; `gate-chain.md` documents the group rule next to the per-segment rule.

- **A cd after a closed `[[ ... ]]` condition is no longer hidden from the commit-directory walk, and a cd-like word the
  walk did not read as the program makes the directory unknown (#nnnn part a, round 5; security, the hole is also at
  HEAD for gates 1, 2 and 7).** In zsh the bare `]]` that closes a `[[` ends the condition, so `then`, `do`, `{` or a bare
  command follows it with no separator. The shared segmenter kept that text as arguments of `[[`: `if [[ 1 ]] then cd /o;
  fi && git commit -m x` resolved to the session directory, and five such shapes were ALLOWED end to end with no log row
  when the target repo held an unreviewed edit (a state verb after the `]]` was invisible to gates 1, 2 and 7 too).
  `_lib._split_segments` now splits after the bare `]]` that closes a `[[` opened in command position when another word
  follows; `_lib._hidden_shell_mover` is the fail-closed fallback (a bare `cd`, `chdir`, `pushd`, `popd`, `eval`, `source`
  or `.` behind `]]`, `{`, `}`, `then`, `do`, `else`, `elif` or `!` that is not the segment's program: the commit is
  unresolved and denied, which also covers `if true { cd /o }`). Quoted words and arguments (`git commit -m 'fix cd'`,
  `git add source .`) still resolve. 26 new `test_lib` and dispatcher rows fail on the pre-fix code; `gate-chain.md`
  documents the rule.

- **The hidden-mover fallback no longer skips the segment it fires on, a dynamic program word or an `eval` of an
  expansion is an unknown directory, and a commit the walk missed is unresolved (#nnnn part a, round 6; security,
  a regression of the round-5 fallback).** The fallback `continue`d past the whole segment, including its nested body
  and its own git call, so `bash -c 'cd /o && git commit -m x -- a.py' then cd` (words after a `-c` body are only
  `$0`/`$1`; also `env -C /o sh -c '...' do cd`, `sh -c '...' { .`) reached no commit in the report and resolved to the
  session directory: an unreviewed edit in /o was ALLOWED with no log row. The walk now marks the directory unknown and
  keeps reading the segment (the body is walked from where the segment started, so those commits resolve to /o and are
  reviewed there; `cd /o; git commit ... then cd` is unresolved). New: `_lib._dynamic_program` (a program word with an
  expansion: `$X /o`, `${X}`, `"$X"`, `${=X}`, `c$X`, `$(echo cd) /o`, a backtick program; a word with a literal `/` is a
  path and is exempt) and `_lib._has_expansion` (an in-shell `eval` whose text holds an unquoted or double-quoted `$` or
  backtick: `X='cd /o'; eval $X`) make the directory unknown, which `gate-chain.md` already claimed for `eval`.
  Structural invariant in `resolve_git_cwd`: a `commit` read by `git_segments` that the walk never recorded makes the
  answer unresolved. Named residual: a dynamic program word that is itself `git`. New `test_lib` and dispatcher rows
  fail on the pre-fix code; `gate-chain.md` documents the rules and the residual.

- **A mover behind a redirection word, a glued brace or a trap body is found, and `command cd` is unresolved (#nnnn
  part a, round 7; security, two holes the round-5 and round-6 fallback left open).** The fallback was positional (a mover
  directly behind `]]`, `{`, `then`, ...), so the same class stayed open through other words in front of the mover.
  Each shape moves the zsh 5.9 shell and was ALLOWED end to end with no log row (target repo holding an unreviewed edit,
  session repo clean; the control `cd T && git commit` was denied): `2>/dev/null cd T`, `>f cd T`, `</dev/null cd T`,
  `2>&1 cd T`, `&>f cd T` (also behind `then`, `{`, `[[ ]]`); `{cd T} && ...`, `{eval 'cd T'}`, `{ cd T}`; `trap 'cd T'
  DEBUG` (ZERR and ERR the same). Fixed in the shared reader, not with another positional rule: `_lib._strip_prefix`
  drops leading redirections with their targets (so every gate that unwraps reads the program behind them, e.g.
  `2>/dev/null git stash`); `_lib._split_segments` keeps the `&` of a redirect in its word (round 8; the `_cwd_items` fold the first round-7 build used is gone); `_lib._split_segments`
  splits a glued `{` and `}` in command position into the words zsh reads (argument braces, `${x}`, `{a,b}` and quoted
  braces untouched); `_lib._hidden_shell_mover` looks through redirections, assignments and precommand modifiers before it
  judges command position; `_lib._trap_moves_shell` marks the command opaque for a trap whose body holds a mover and
  that names a signal other than EXIT (round 8: also after `trap --`, and for an expansion in command position such as `B=cd; trap '$B T' DEBUG`; an expansion as an argument, `trap 'rm -f "$f"' DEBUG`, still resolves). B2 (wrong-repo fail-open): `command` is no longer an in-shell wrapper, since zsh
  runs `command cd X` as the external cd and the shell does not move (verified live) while bash moves; `command cd T`,
  `command eval 'cd T'` and `FOO=1 command cd T` keep both directories as candidates and are unresolved. They used to
  resolve to T, so a commit that ran in the session repo was judged in T and allowed; the old test rows asserted that
  and are corrected. New `test_lib` rows and one dispatcher test (14 rows) fail with the new code disabled; `gate-chain.md`
  documents the rules.

- **The shared splitter reads backslashes, the `&` of a redirection and a quote-glued heredoc delimiter like zsh, and a
  trap body is judged whole (#nnnn part a, round 8; review blockers B1-B4).** B1: `trap -- 'cd T' DEBUG` and a trap
  body whose command word is an expansion (`B=cd; trap '$B T' DEBUG`, `trap 'x;$B T' DEBUG`, `B=';cd T'; trap "x$B" DEBUG`)
  are opaque, so the commit is unresolved. B2: `_lib._split_segments` appends a backslash and the next character as a
  pair outside quotes and inside double quotes, so `echo \( ; cd T; echo \)` and `echo \' && cd T && echo \' && git commit`
  no longer hide or invent a `cd`, `echo \; cd S && git commit` keeps the start directory, and `find . -exec rm {} \;`
  no longer makes the directory unresolvable. B3: the `&` next to a `>` or `<` (`2>&1`, `>&2`, `<&3`, `&>`, `&>>`, `>&-`)
  is part of the word, so `2>&1 git commit -am x` and `git 2>&1 commit` are read by gates 1, 3, 3b and 7 (the
  round-7 "closed in the shared reader" claim is now true; the `_cwd_items` fold is deleted and `_scan_git_globals`
  skips a redirection word). B4: the quoted branch of `_HEREDOC_OPEN_RE` needs a word boundary after the closing quote, so
  `<<'E'OF` and `<<"E"OF` (delimiter `EOF`) arm no heredoc and the body is scanned. New rows in `test_lib.py`,
  `test_pretooluse_bash.py`, `test_check_staged_scope.py`, `test_block_branch_ops.py` and `test_outward_action_gate.py`
  fail with the round-8 code disabled; `gate-chain.md` documents items 4 to 6 of the round-7 list.

- **A trap body with a quoted or backslashed mover, and every command inside a `{ }` or `always { }` block, are read as
  commands (#nnnn part a, round 6; review blockers B1-B3).** B1: `_lib._trap_moves_shell` also judges the
  de-quoted, launcher-unwrapped program of each body segment, so `trap '\cd T' DEBUG`, `trap "c''d T" DEBUG`,
  `trap 'c\d T' DEBUG`, `trap 'builtin \cd T' DEBUG` and `trap 'true; \cd T' DEBUG` make the directory unknown.
  B2 (root cause): `_lib._split_segments` ends a segment at a block-opening `{`, starts one at a block-closing `}` and
  makes the `always` that joins two zsh blocks a segment of its own, so `{ true } always { repeat 1 cd T }`,
  `{ true } always { if [[ 1 ]] cd T }` and `{ true } always { until [[ ... ]] cd T }` are unresolved and gates 1, 2 and
  7 see `git stash`, `git add -A` and `git push` inside `{ } always { }` (all were invisible at HEAD); `repeat N` is a
  prefix word of the hidden-mover fallback. A glued group such as `{cd T} && git commit` now resolves to T. B3:
  `tests/test_block_branch_ops.py` belongs with the splitter fixes. The `SyntaxWarning` in `test_pretooluse_bash.py`
  (`-exec rm {} \;`) is gone. Known gaps at HEAD, tracked separately: #nnnn (a `$(...)` inside double quotes is not
  scanned) and #nnnn (`#` comments are not modelled). New rows fail at the pre-fix `_lib.py`.
  Round 6 follow-up (review round 5 blockers A, B, C, D): the splitter's `_in_command_position` skips the count behind
  `repeat`, and the hidden-mover fallback treats `{` and every control keyword as leaving the next word in command
  position and counts the `[[` it opened, so `repeat 1 if [[ 1 ]] cd T`, `repeat 1 { if [[ 1 ]] cd T }`,
  `for x (1) { repeat 1 { if [[ 1 ]] cd T } }` and the same shapes inside a trap body are unresolved and gates 1, 2 and 7
  see `repeat 1 if [[ 1 ]] git stash` and `... gh pr merge 1`. The brace stack scopes an argument brace to its word and
  closes a block only at a `}` that ends a word, so `{ echo {a } always { if [[ 1 ]] cd T }` and
  `{ true a}b } always { git stash }` no longer hide the second block. Any `functions[..]=`, `functions=` or
  `functions+=` assignment makes the walk opaque (`functions[TRAPDEBUG]='\cd T'` and the quoted, `$'..'` and
  expansion-built bodies). `tests/test_block_unscoped_commit.py` (the gate-2 `always` rows) belongs in commit 1.
  Round 6 third pass (review round 6, new blockers B1-B4): B1, an EXIT trap inside a function or anonymous function runs
  at the function's return, before the next command of the line (zsh 5.9: `() { trap $'\x63d /usr' EXIT }; pwd` prints
  `/usr`), so `_trap_moves_shell` no longer exempts EXIT when the command defines a function (`CwdReport.has_function`),
  and `_in_command_position` reads the words between `function` and its `{` as a name so `function f { trap ... }` is
  split into segments; `() { trap $'\x63d T' EXIT }; git commit` is unresolved, the top-level
  `trap $'\x63d T' EXIT; git commit` still resolves. B2, `disable` (any flags) and `enable -n` make the walk opaque
  (`disable cd; cd T && git commit` runs the commit where the shell started). B3, the `always` segment hands the closed
  first block's state to the second, so `{ cd T } always { : } | cat && git commit` is confined as one group. B4,
  `tests/test_block_unscoped_commit.py` (the gate-2 `always` rows) is in none of the six planned commits and belongs in
  commit 1. New rows in `test_lib.py` and `test_pretooluse_bash.py` fail at the previous `_lib.py`.
  Round 6 second pass (review round 6 blockers B1-B3, three fail-open shapes in `_lib._walk_cwd`): B1, the function-table
  opacity is keyed on the `functions` parameter and not on one assignment syntax: `functions[` anywhere (also quoted,
  `read 'functions[f]'`, `printf -v 'functions[f]'`, `typeset -g 'functions[f]'=...`), `${...functions...::=...}` / `:=`,
  a bare `functions` word handed to `set`, `typeset`, `declare`, `local`, `export`, `read`, `vared`, `printf -v`, `for`
  and the like (`set -A functions TRAPDEBUG 'cd T'`), and a function DEFINED with a `TRAP<SIG>` name are unresolved. B2, a
  function definition whose body holds `\cd`, `c''d` or `c\d` was read as if the body ran at definition time; the cd test
  now also runs on the de-quoted text, and `_FUNC_DEF_RE` matches a quoted name (`'f'() { ... }`). B3, a `coproc` brace
  body (`coproc { cd T }`, `coproc {cd T}`, `coproc { cd T; } always { : }`) runs in a subshell but was read in place;
  the walk is opaque on it. New rows fail at the previous `_lib.py`; the gate-chain.md claims about the cd regex covering
  `f() { \cd T }` are corrected.
  Round 7 (review round 6 blockers B1-B3): B1, `_lib._trap_moves_shell` is no longer a separate word-level mover detector. The
  trap body is walked by `_walk_cwd` into a fresh `_CwdReport` (same `_cwd_items` glue, same hidden-mover, `eval`/`source`/
  `emulate -c`, `disable`/`enable -n`, function-table and confinement reads as the top level), and the trap moves the shell
  when that report is opaque, unmodelled or unreadable, any end candidate is unresolved, or the end set differs from the
  start. `trap '$(echo c)d T' DEBUG`, the backtick, double-quote and `$(printf "\x63d")` forms and `trap 'emulate sh -c
  "\cd T"' DEBUG` (movers), and `trap 'disable -m c\*' DEBUG`, `disable c\d`, `dis""able -m c\*` (non-movers that change
  what a later top-level `cd` means) are unresolved; `(cd T)`, `cd T | cat` and other bodies that leave the shell in place
  now resolve. B2, the function-definition and function-table opacity looks only at text the shell would run as a command:
  `_lib._defines_function` finds a definition structurally (an empty `()` among the splitter's operators, or `function` in
  command position), and the cd word and table writers are searched in `_lib._executed_text` (each segment through
  `_code_view`: quotes and backslashes removed, quoted strings with whitespace masked); literal heredoc bodies are already
  dropped by the splitter. A commit message that mentions `f()` and cd (`-m`, `-F -` with `<<'EOF'`, a message file written
  in the same call) is no longer denied `unresolvable-commit-cwd`; `f() { cd T; }; f; git commit` and `function f { cd T }`
  still are. `CwdReport.opaque` is now `_opaque or (def_seen and cd_seen)`, so a definition in an `eval` body meets a cd
  outside it. The deny text (`pretooluse_bash._unresolvable_cwd_block`) and gate-chain.md name both trigger classes (a cd the
  walk cannot place, cleared by a literal `git -C /abs/path commit`; an opaque construct, function definitions, the functions
  table, traps, `disable`/`enable -n`, `coproc {`, untokenizable segments, nesting, cleared only by committing in a call of its
  own). `_FUNC_DEF_RE` and `_dequote` are removed. B3, `hooks/tests/test_block_unscoped_commit.py` (the gate-2 `always` rows) goes
  in commit 1. Named residual / follow-up (not fixed here): a `;` inside a compound or group after `cd O &&` (`cd /o && for f in
  a b; do echo $f; done && git commit`) is read as a top-level `;` and over-denied; `git -C` clears it.
  Round 8 (round-7 final review blockers B1-B3; corrects two round-7 claims). B1, `$'...'` ANSI-C quoting is modelled:
  `_lib._split_segments` keeps the string in one word (a backslash escapes the next character, so `\'` does not close it; an
  odd run of `$` before the quote opens it, `$$'x'` does not), `_tokenize` decodes the escapes (`trap $'\x63d T' DEBUG` is
  walked as `trap 'cd T' DEBUG`), `_drop_line_continuations`, `_bare_words` and `_code_view` read it as one string, and a
  string the decoder cannot read fails closed as an expansion. Before, `echo $'\'' && cd T && echo \'` hid the `cd`, and
  `echo $'\'' && git stash` (also `checkout main`, `push origin main`, `add -A`, `commit -am`, `gh pr merge 1`) hid the git call
  from gates 1, 2, 3, 3b, 4 and 7. B2, the round-7 claim that the executed-text view covers the function table was wrong for
  a double-quoted expansion (`_param_expansions` masked it): `"${functions[TRAPDEBUG]::=cd T}"` in `:`, `echo`, `[[ -n ... ]]`
  now makes the walk opaque, as do the `(e)` and `(P)` parameter flags (`${(e)x}`, `${(P)x}`; `${(k)commands}` and
  `${(j:,:)x}` stay ordinary), and the gate-chain.md sentence that a function whose body holds no cd word "still resolves" is
  corrected (it resolves only when the command holds no cd word at all and the function is not a shadow). B3, a function
  named `git` or a launcher word (`command`, `builtin`, `exec`, `env`, `sudo`, `nice`, `nohup`, `noglob`) is opaque whatever
  its body holds (`git() { command git -C T "$@" }; git commit` ran in T while the walk said the session directory);
  `f() { echo hi; }` still resolves. The deny text names the function-named-git, double-quoted-table-write and
  `(e)`/`(P)` triggers, and says to split the call, since `git -C` clears none of them; gate-chain.md items 3 and 4, the
  disable/always paragraph and the residual lists (the vague "shell functions" residual is now named) are rewritten. Rows
  in `test_lib.py`, `test_pretooluse_bash.py`, `test_outward_action_gate.py`, `test_block_branch_ops.py` and
  `test_block_unscoped_commit.py` fail at the round-7 `_lib.py`.
  Round 7 coverage pass (the reviewer's R1: probe the next bypass class around trap and function bodies and what `cd`
  means; every shape was run through `zsh -fc` with a stub `git` that prints its directory and compared with
  `resolve_git_cwd`; three holes found). (1) A command substitution that IS the command word with no word glued
  after the `)` (`$(echo cd T) && git commit`, `` `echo cd T`; ``, `true && $(...)`, `noglob $(...)`, `x=1 $(...)`, a trap body
  `trap '$(echo cd T)' DEBUG`) resolved to the session directory although zsh runs what the substitution printed:
  `_cwd_items` marked the dynamic program only when a word followed the closer, and now emits a `$__SUBST__` segment after
  the closer when the opener stood where a command starts, and the final review (B1, below) replaced that start-of-command
  test (a substitution that is an argument, `echo $(a) $(b)`, or an assignment's value, `x=$(date)`, is untouched). (2) `alias g='cd T'; eval g` moved the shell where the walk could not
  see; an `alias NAME=...` definition now makes the walk opaque (`alias` alone and `alias -L` list and stay resolved). (3) A
  `git` verb inside a trap body (`trap 'git commit -am x' EXIT`, `trap 'git stash' DEBUG`) reached no gate, because
  `nested_command` did not read a trap's body; it does now, so gates 1, 2, 3, 3b, 4 and 7 see it as they see an `eval`
  body, walked from an unknown directory because it runs when the trap fires (`trap 'git commit -am x' EXIT; cd /o` commits in
  /o; only an absolute `git -C` names one) and into its own report so `trap 'disable cd' EXIT; git commit` stays resolved (`trap -p`, `trap - SIG`, `trap '' SIG` and a trap with no signal set no body). The deny text adds the substitution,
  `always { }` and `alias` triggers and says an unquoted heredoc body is scanned as code (use `<<'EOF'`). New rows in
  `test_lib.py` and `test_pretooluse_bash.py` fail at the previous `_lib.py`.
  Round 7 final review (trust-architect blockers B1 and B2). **B1:** the first fix treated a substitution as the command
  word only when every word before it was on an allowlist (`_words_all_prefix`), so a redirect prefix
  (`2>/dev/null $(echo cd T)`, `<&0 $(..)`), `repeat 1 $(..)`, a case `(x) $(..)`, a glued `''$(..)`, an empty assignment
  (`x= $(..)`, `x= y= $(..)`, `x=1 y= $(..)`), a backtick form and the split form `x= $(echo cd) T` were all ALLOWED while zsh
  ran `cd T`. The test is inverted at the root: `_split_segments(keep_ws=True)` carries glue and whitespace out of the
  splitter and the new `_subst_slot` classifies every opener as the command word, a word that keeps the next word in
  command position, or an argument; it is the command word unless a real program word precedes it (redirects and
  targets, `repeat N`, `(pat)`, assignments and prefix or control words are skipped). `_words_all_prefix` is gone, and
  `eval $(echo cd T)` and `eval '$(echo cd T)'` are closed with it. gate-chain.md and the entry above no longer
  claim only the start-of-command shapes; no residual is left from the review's repro list. **B2:** a top-level EXIT trap
  body holding an opaque construct (`alias`, `functions[git]=`, `disable`) lost its opacity for its own commits (the trap branch
  of `_walk_cwd` never read the body report's `opaque`), so `trap 'alias git=true; git -C /abs commit ..' EXIT` resolved to
  `/abs`; the body's git calls are now unresolved when the body is opaque. Rows: `test_lib.py`
  (`TestCommandWordSubstitutionAfterAnyPrefixRound7B1`, `TestOpaqueTrapBodyMakesItsGitCallsUnresolvedRound7B2`, 49 red at the
  previous `_lib.py`), `test_pretooluse_bash.py` (`TestSubstitutionPrefixAndOpaqueTrapBodyEndToEndRound7B`) and
  `test_outward_action_gate.py`. Commit plan: `hooks/tests/test_block_unscoped_commit.py` belongs in commit 1 with the round-7
  `_lib.py`. Follow-up (not fixed here): the ops-loop over-deny, a `;` inside a compound after `cd O &&`, stays an accepted
  over-deny.

- **`caffeinate`, `script`, `setsid`, `unbuffer`, `taskset` and `chrt` no longer hide the program they launch from
  gates 1, 2, 2b and 7; gate 1d's private wrapper list is deleted (#nnnn part c, M2).** Only gate 1d knew these
  launchers (through `block_process_env_listing._EXTRA_WRAPPERS`, which scanned the whole argv for a `pgrep`/`ps`),
  so `caffeinate git stash`, `setsid gh pr merge 5`, `taskset -c 0 git push` and `chrt -f 10 python3
  scripts/safe_commit.py` went unread by every other gate. They are now in `_lib.PASSTHROUGH_PROGRAMS` with option
  tables (`caffeinate -t/-w`, `script -t` and util-linux `-c/--command` read as a `sh -c` body, `chrt -T/-P/-D`, the
  long spellings in `PASSTHROUGH_FLAG_LONGS`) and positional operands dropped (`script FILE`, `taskset MASK`,
  `chrt PRIORITY`). They are read strictly: a flag outside the tables fails closed by surfacing every later non-flag
  word as a command, so `chrt --made-up 5 git stash` still reads as `git stash` (it can over-ask or over-deny on a
  value that happens to look like a command, never under-read). `exec -c`/`-l`/`-cl` were already unwrapped and are
  pinned. `_EXTRA_WRAPPERS` and its `_argv_reason` branch are deleted, so gate 1d reads every wrapper the way the
  other gates do. 55 rows fail on HEAD (the launchers through `git_segments`, `unwrap_command` units, gate 7 asks,
  gate 2b denies, `script -c 'ps -E'` on gate 1d); the other gate 1d rows, the `exec` rows and the nothing-to-run
  negatives already passed and are guards. `gate-chain.md` and the three module docstrings are updated.

- **Gate 9 (`rm_scratch_gate`): a heredoc body written next to an assignment builtin is data again, and a written
  body run behind a launcher or keyword is caught (#nnnn part a; the same gate as #nnnn below).** #nnnn made
  every (a2) word ("export", "read", `+=`, `$((`, ...) mean a written heredoc body may run, so `export X=1; cat > f
  <<'EOF' .. rm -rf ~/x .. EOF` asked although no file ran, while `nohup ./f`, `trap ./f EXIT` and `find -exec {} \;`
  after the write were not seen as running it. `_body_may_run` now asks on the words that can rebuild or rename a
  command (`_MAYRUN_WORDS`: backslash-newline, `alias`, `shopt`/`expand_aliases`, `function`/`name()`, `ln`/`symlink`, a
  `.` command) plus `_RUNNER`; the pure assignment builtins (`export`, `read`, `declare`, `typeset`, `local`, `unset`,
  `let`, `getopts`, `mapfile`, `readarray`, `printf -v`, `wait -p`, `+=`, `$((..))`) no longer count by themselves,
  and `_RUNNER`'s `$(` skips an arithmetic `$((..))` made only of digits and operators. Review fix (B2): an
  arithmetic context DOES run code when it evaluates a variable's value (`X='a[$'; Y='(./f)]'; Z=$X$Y` then `let Z`,
  `declare -i W=Z`, `: $((Z))`, `echo $(( Z + 1 ))`, `[[ Z -eq 0 ]]` or `read "$Z"` runs `./f`, checked in bash), so the
  narrowing must not drop them: `_arith_may_eval` keeps `let` with a name or `$`, `declare`/`typeset`/`local -i`, a
  `$((..))`/`((..))` holding a name or `$`, `[[`, `$[`, subscripts, `${x:n}` and a `$` argument to the assignment
  builtins as may-run (13 new rows; 12 fail without it; `let N=1+1` and `echo $((1+1))` stay data). Whether a segment runs a written file is read after keywords and launchers are
  stripped through `_lib.unwrap_command` (`nohup`, `env`, `time`, `command`, `sudo`, `timeout 5`, `nice`, `caffeinate`,
  `setsid`, `chrt`, `then`, `do`, `!`), and `trap`, `hash`, `watch` and `find -exec`/`-execdir`/`-ok`/`-okdir` count as
  running a file named among their operands. One regex change: `\bof=` became `(?<![\w.-])of=`, so `--of=g` and
  `x.of=g` are not `dd` writes. 42 rows fail on HEAD (18 only-written rows: 15 assignment-builtin shapes and 3 `of=`
  shapes; 21 may-run rows: `shopt`, ten launcher spellings, `if`/`while`/`!`, `trap` x2, `hash`, `watch`, `find`
  x3; 3 `of=` unit rows); the guards (`ln -s f g; ./g`, `source`, `./f` after the write, `bash <<EOF`) already passed.
  Docs: module docstring and `gate-chain.md` gate 9 (f). Review fix: `_MAYRUN_WORDS` had no `name()`
  alternative although its docstring, this entry and `gate-chain.md` said so; it now matches a function defined without
  the keyword (`g() { ./f; }`, `g ( ) {..}`, `my-fn() {..}`), pinned by 5 rows that fail without it.

- **Gate 9 (`rm_scratch_gate`): a written heredoc body copied, moved or installed under another name and then run asks
  (#nnnn part b).** `cat > f <<'EOF' .. rm -rf ~/x .. EOF; cp f g; ./g` was allowed: the written name was tracked
  as `f` only, so the run of `g` was not seen (`dd if=f of=g; ./g` and `cp f dir/; dir/f` already asked). A `cp`, `mv`
  or `install` whose source is a tracked name now adds the destination's basename to the tracked names, to a bounded
  fixpoint (at most one pass per segment: `cp f g; cp g h; ./h`); `mv` keeps the old name; `-t DIR` /
  `--target-directory=DIR` keeps the source names and adds nothing; option words and value flags are skipped; a copy
  of a tracked file whose destination cannot be read (no destination, an expansion or glob, `-S`) counts as may-run
  (fail closed); an unrelated copy is no alias. 30 rows fail on HEAD (`cp`/`mv`/`install` then run, the chain, `dir/g`,
  `sudo ./g`, `nohup cp`, option and value-flag shapes, and the fail-closed shapes); the guards (`cp f dir/; dir/f`,
  `dd if=f of=g; ./g`, `-t` forms, `cp f g; sh g`) and the free rows (`cp other g; ./g`, a copy never run) already
  passed. Residuals, listed for filing: `rsync`, `ditto`, `tar`, `cpio` and interpreter copies (`python3 -c
  'shutil.copy(..)'`) still alias a written body unseen; three strict xfail rows pin them. Docs: module docstring and
  `gate-chain.md` gate 9 (f).

- **Contract 07, the gate-chain spec and the enforcement doctor stop saying the ASK gates "never deny" (#nnnn part
  a).** In a subagent gates 7, 8 and 9 emit a DENY with the same reason (`_ask_gates`; nobody can answer a prompt), and
  the escape-hatch waiver leaves gates 1 and 1c asking in the main session and denying in a subagent.
  `knowledge/contract/07_git_discipline_hard_enforced.md` now says "ASK gates 7-9 ask in the main session and deny in a
  subagent" and "(gates 1 and 1c still ask; a subagent is denied)"; to stay inside its 2048-byte budget the "Pruned
  2026-10-22" line is cut (2042 -> 1941 B; the budget does not move) and relocated verbatim into `contract_history.md`
  (own paragraph at the end of its section 7, before section 8). `contract_history.md`'s dated correction points
  at the short form and at `gate-chain.md` (+137 B, inside its budget; 80,798 B with the Pruned line, under 80,896).
  `gate-chain.md` gate 7 and gate 8 headings and
  table rows, the `enforcement_doctor.sh` gate 7 line and the dispatcher docstring items 7 and 8 no longer say "never
  deny". The relocation proof is a new unit ledger, `knowledge/relocation_ledgers/u6_contract_07_wording.json`: one
  `edited` row for the dispatcher paragraph (old = HEAD's text, 11 dropped "never deny" and "still ask" grams under an
  authority) while the Pruned line is covered as verbatim in `--dest knowledge/contract_history.md`; its unit run
  against `HEAD:knowledge/contract/07_git_discipline_hard_enforced.md` with `--dest knowledge/contract_history.md --dest
  docs/subsystems/gate-chain.md` is GREEN. Its `reviewed_by` is a pending marker the commit's reviewer replaces. The
  older `u6_contract_07.json` rows 0 and 1 (`edited`) carry the final paragraph as `new` again:
  `contract_relocation_check.py --cross-unit` was RED at HEAD (`edited-new-missing` on both rows, left by the
  #nnnn L5 wording change) and is GREEN. New `hooks/tests/test_contract_07_wording.py` pins the wording, the anchors
  (`record_review.py --pre-commit`, `git -C`, "Every deny names its reason") and the byte budget; it fails on HEAD's text.

- **An unreadable hook payload that mentions git or gcloud no longer allows silently (#nnnn L2).** The
  dispatcher's parse-error branch called `_finish` directly, so in log-only mode or with the escape hatch set it
  printed nothing. It now asks, or denies when the raw text names a non-empty `agent_id` (a subagent cannot be
  prompted), matching the gate-1/1c rule in `main`. Contract 07 no longer says the escape hatch authorizes exactly
  one command: it waives the deny for every command while it is set (#nnnn L5). Five new parse-error rows fail
  on HEAD.

- **`block_branch_ops.main()` and `block_gcloud_identity.main()` say they are not hooks (#nnnn part b).** Their
  `_finish` allows every block, parse errors included, silently in log-only mode, and with the escape hatch set
  every block except the `inline-escape-var-forbidden` tripwire (which `_finish` never waives and still denies when
  enforcing); the live ask or deny is the dispatcher's (#nnnn L2). Neither module is registered at HEAD (settings.json runs
  `bash_gate.sh` -> `pretooluse_bash.py` only), so the gap was latent. Each `main()` docstring now warns against
  registering the module directly (docstring-only, no behaviour change), `gate-chain.md` carries a one-line note,
  and the new `hooks/tests/test_hook_registration.py` fails if `settings.json`, `settings.local.json` or a `.sh`
  wrapper they run (followed through wrappers that run wrappers) invokes either module.

- **Gate 9 (`rm_scratch_gate`) stops asking about safe scratch deletes in structured commands (#nnnn).** The
  top source of operator prompts: any pipe, loop, `&&`-joined assignment or `$(` anywhere in a command made a recursive
  rm of a literal scratch path ask, and a `cat > f <<'EOF'` body holding rm asked whenever a later line started with
  `bash`. The gate now splits the whole command into segments and judges each: structure elsewhere is fine, an rm
  segment must hold no substitution and sit in no group, and `VAR=<literal path>` is trusted only when VAR is named once
  as a bare word, at top level, after `;`/newline, not piped or backgrounded. Arithmetic contexts and the
  assigning builtins ask once a recursive rm is found. A heredoc body is analysed when something can run it (a shell,
  eval, source, xargs, a substitution, a `$` command word, or running the file it wrote), which also closes `cat <<'EOF'
  | bash`, `source f` and `./f` shapes the old line rule let through; `xargs rm` always asks. `V=/`, `V=$(cmd)` and an
  unset variable still ask.
- **Gates 1 and 2 see through pass-through wrappers and nested commands (#nnnn).** `env git stash`, `sudo -u ci
  git stash`, `nice -n 5 git checkout main`, `time`/`command`/`exec`/`nohup`/`builtin`/`timeout 60`/`stdbuf -oL`
  before a git state verb, `{ git stash; }`, `if ...; then git stash; fi`, `bash -c 'git stash'`, `bash -lc ...`,
  `eval git stash`, `xargs git stash`, `env -S 'git stash'` and `env git commit -am x` were allowed silently
  (`git_segments` stripped only `ENV=val`); each is now denied like the bare command, and wrapped reads (`env git
  status`, `sudo git log`, `bash -c 'git log'`) stay free. The unwrap moved from gate 7 into `_lib`
  (`unwrap_command`, `nested_command`, `wrapper_option`) and gates 1, 2, 2b and 7 share it, so gate 7 also asks on
  `xargs -n 1 gh issue delete`, `xargs -I {} git push`, `sudo --us ci git push` (a long-option prefix) and `exec -a x
  git push`, and gate 2b denies `timeout`/`exec -a`/`stdbuf`-launched `safe_commit.py`. Wrapper names match
  case-insensitively. A long option that takes no value (`sudo --login`, `xargs --max-lines`) is not read as a
  prefix of one that does. Stacked wrappers have no pass limit. `eval --`, `bash -co pipefail`, BSD `xargs -J/-R/-S`,
  `env -P` and `coproc` are unwrapped in gates 1, 2, 1d and 7 (gate 2b shared only
  `unwrap_command`, and its own nested reader missed `eval --` and `bash -co`; fixed by #nnnn, see below). Gate 7 asks on a raw outward verb nested past depth 3 instead of failing open.
  Gates 3, 3b, 3c and 4 and `runtime_mirror_sync` read commits through `git_segments`, so they now see wrapped and
  nested commits too (no dedicated rows yet). `effective_git_cwd` still ignores `env -C`/`sudo -D` and a `cd` or
  `git -C` inside a nested body (#nnnn). This commit also lands the `_lib` helpers that gate 1d
  (`block_process_env_listing`, 59d8375) already called; at the earlier commit it denied every match with
  `gate-internal-error:AttributeError` (#nnnn). Tests: `test_lib` (wrapped shapes, data-only recovery rows, the depth limit),
  `test_block_branch_ops` (21 deny and 7 read rows; the old "eval bypass stays open" test now asserts the block),
  `test_block_unscoped_commit`, `test_outward_action_gate`, `test_pretooluse_bash` and
  `test_block_process_env_listing`; every new deny row fails on the
  old code. Docs: `docs/subsystems/gate-chain.md`.
- The `settings.json` template wired the deleted `hooks/no_artifact.py`, which blocked every
  Artifact tool call; that hook is no longer wired.
- `hooks/cycle_budget.py --help` crashed on Python 3.14: an unescaped `%` in an argparse help string.
- `hooks/record_review.py` in log-only mode printed "recorded" although it wrote nothing. It now says
  `NOT recorded`, names the switch that turns enforcement on, and exits non-zero.
- `scripts/lane.sh` now links `node_modules` from the main checkout up to five directory levels deep
  (it searched shallower and missed packages installed in nested sub-projects, so a lane's checks
  failed there). The search skips `.git` and `.claude/worktrees`, does not descend into a `node_modules`
  it has found, and keeps searching elsewhere; tests in `hooks/tests/test_lane_sh.py` pin the depth and the skips.
- Four hooks-suite tests were red (OtherApp #nnnn):
  - `code-reviewer-standard` and `marketing-domain-expert` descriptions now open "Use when" and fit in 300 characters.
  - `knowledge/research_ledger.jsonl` line 52 is a canonical row (RS-0052).
  - `test_agent_telemetry` skips the recent window only when the ccdash scan is stale (partition `all`, n=0, #nnnn).
    A broken account join or a code error still fails.

### Removed

- `scripts/legacy/` (superseded shell guards and their tests) leaves the public export; it remains in
  the author's runtime.
- `pytest.ini` (see Changed) and `scripts/test_kb_sync_report.py` (see Added).
- The `session-coordinator` agent, its `knowledge/model_policy.json` pin, its roster metadata and its
  explainer (one dispatch in the measured period; token-efficiency plan P2.4).

### Known gaps

- **Next refresh, not this release.** The GitHub Actions workflow and the issue and pull-request
  templates (`.github/`), the hooks-only installer `scripts/install_hooks.sh`, and the `demo/`
  walkthrough. Until the workflow exists, run the checks in [`CONTRIBUTING.md`](CONTRIBUTING.md) locally.
- **Files excluded from lint** until the in-flight change that holds each one lands
  (`[tool.ruff] extend-exclude` in `pyproject.toml`; each is removed from that list when its change
  lands):
  - `hooks/tests/test_repo_manifest.py`
  - `hooks/tests/test_codex_canary.py`
  - `hooks/tests/test_codex_review.py`
  - `scripts/repo_manifest.py`
  - `scripts/legacy/` (runtime-only, see below)

  `shellcheck` skips `scripts/codex_review.sh` for the same reason. The held change also carries the
  last hermeticity fixes for `hooks/tests/test_codex_review.py`: a skip for the check that needs a
  per-machine consent marker, and resolving its copy source without `$HOME`.
- **Formatting is deferred.** `ruff format --check` passes only because the files a one-time formatting
  pass would change are listed in `[tool.ruff.format] exclude`. One dedicated formatting commit will
  empty that list.
- **Ruff runs its default rule set only.** A wider set (import order, bugbear, pyupgrade, line length)
  is a planned, measured follow-up.
- **`scripts/legacy/` is runtime-only.** `hooks/wheel_launch_context.py` still names one script from it
  (`scripts/legacy/get_test_secret.sh`) in a deny rule for a launched session, so that rule names a script
  this repository does not ship.
- **Turn enforcement on only after creating `allowlist.json`.** Nothing seeds
  `live-testing/allowlist.json` yet (the hooks-only installer that will is in the next refresh). With
  enforcement on and no such file, the Playwright guard (`hooks/block_prod_mutations.py`) has no policy to
  match: it denies every interaction (click, type, form fill, `browser_evaluate`), while plain navigation
  and snapshots still pass. Copy the example first:
  `cp live-testing/allowlist.example.json live-testing/allowlist.json`.
- **Gates 1, 2, 3, 3b, 3c and 4 do not look inside `bash -c`, `sh -c` or `eval` strings.** `git stash` and
  `git add -A` are blocked as plain commands but not when wrapped, for example `bash -c 'git stash'`. A
  wrapped `git commit` also skips the pathspec check, the review gate and the commit claims, because those
  gates only run on a command they can see is a commit. Gate 1b catches a wrapped redirect over a
  historical blob except inside single quotes (`'…'` or `$'…'`, which it treats as literal), and gate 1c
  re-parses nested strings, but only for `gcloud`. Gate 5 (`gh issue close`) does not look inside either.
  Closing this is a separate, security-reviewed change to the tokenizer.
- **Gate-side fail-open `xfail`s.** `hooks/tests/test_pretooluse_task.py` carries `xfail(strict=True)`
  cases for an empty or unparseable `Task` payload: `hooks/model_pin_gate.py` documents that such a
  payload is allowed (fail-open) but denies it with `pin-inherit-drift` under enforcement. The gate fix
  is a separate, security-reviewed change; the markers come off when it lands.

## [0.1.1] - 2026-10-10

The October update.

### Added

- Plain-English explainers for four more agents (`devops-architect`, `observability-architect`,
  `session-coordinator`, `video-producer`), and `docs/patterns/estimate-feedback-loop.md`, a write-up of
  a domain-team pattern whose agents are not published.
- `scripts/kb_sync_report.py` and its test.

### Changed

- `hooks/block_prod_mutations.py` and its tests: a scoped, allowlist-driven way to permit interaction
  on an otherwise read-only production host.
- The `lane-start` and `lane-cleanup` skills were reworked; the `browser-ops`, `code-reviewer` and
  `plan-reviewer` agent definitions, the GTM, oversight and skills subsystem docs, and
  `knowledge/model_policy.json` were updated; `README.md` and `POSTMORTEM.md` were refreshed.

## [0.1.0] - 2026-10-02

First public release: the runtime as an exported, redacted bundle.

### Added

- The git gate chain: a numbered `PreToolUse:Bash` dispatcher (`hooks/pretooluse_bash.py`) whose gates
  block destructive git state changes, bulk staging, commits without an explicit pathspec, commits whose
  exact content has no recorded review, contested file claims, and fabricated issue closes.
- The `PreToolUse:Task` dispatcher (`hooks/pretooluse_task.py`): a model-pin gate and a fan-out pacer
  for sub-agent dispatch.
- Agent definitions (`agents/`): the dev-workflow roster, the oversight roster, and the GTM and venture
  departments, each with a plain-English explainer under `docs/agents/`.
- Subsystem reference docs (`docs/subsystems/`), saved workflow scripts (`workflows/`), the
  scheduled-job wrapper and templates (`schedules/`, `templates/`), and a spend-ledger schema and pricing
  table (`telemetry/`).
- `OPERATING_CONTRACT.md`, `POSTMORTEM.md`, `SUPPORT.md` and the MIT `LICENSE`.

[0.2.0]: ../../compare/f07166a...HEAD
[0.1.1]: ../../compare/10a9f32...f07166a
[0.1.0]: ../../commit/10a9f32
