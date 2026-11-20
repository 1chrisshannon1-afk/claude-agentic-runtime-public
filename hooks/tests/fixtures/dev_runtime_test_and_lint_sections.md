<!-- Pinned excerpt of Product .claude/oversight/dev-runtime.md (sections "Test commands + gates" and "Lint / format commands"), copied 2026-10-24 for test_main_session_work_gate.py. Re-pin when those sections change. -->
## Test commands + gates

- Backend, one module (blueprint pattern — VERIFIED, `app/CLAUDE.md` "Blueprint pattern"):
  `pytest app/backend/<module_name>/tests/ -v --tb=short` (sample confirmed present:
  `app/backend/llm/tests/`).
- Backend, fast unit tier (`make test-backend-fast`, real command — VERIFIED, `Makefile`):
  `cd product && python -m pytest backend/tests/ -m "not integration" -x --no-cov -q --ignore=backend/tests/e2e_llm`
- Frontend unit + coverage (`make test-frontend`): `cd product && npm run test:coverage` → `vitest run
  --coverage` (VERIFIED, `app/package.json` scripts).
- Playwright E2E: `make test-e2e-api` → `bash app/scripts/local_ci_api_tests.sh` (requires local
  stack on :8200); `make test-e2e-ui` → `bash app/scripts/local_ci_ui_tests.sh` (mocked tier,
  `@real-llm` excluded); `make test-e2e-real-llm` → costs tokens, requires `RUN_LLM_E2E=1` +
  `E2E_CONSULTANT_PASSWORD` + `GOOGLE_APPLICATION_CREDENTIALS`.
- Full local-CI fast tier (mirrors GH CI PR tier, **required before push**): `make ci` →
  `bash app/scripts/local_ci.sh`. Full tier (adds integration + Playwright E2E): `make ci-full` →
  `bash app/scripts/local_ci.sh --full`.
- Pytest markers (VERIFIED, `app/pyproject.toml` `[tool.pytest.ini_options]`): `unit`,
  `integration`, `e2e`, `regression`. Default `addopts` excludes `e2e` (`-m 'not e2e'`) and disables
  `pytest-randomly` (`-p no:randomly` — deliberate: this branch has real two-directional test-
  isolation coupling; deterministic order is the chosen gate until that debt is paid down).

**Coverage — TWO distinct gates, not one (rewritten 2026-08-31 after review; re-VERIFIED against
live CI/local-CI, not the pyproject.toml comment the previous version of this section cited).**
`routes.py`/`app.py`/`__main__.py` are excluded from both (need integration tests instead). There is
no repo-wide "100% pass rate" flag distinct from ordinary CI green — CI blocks on any failing test in
the shards it runs, same as any suite.

**(a) `coverage-gate` — a flat 70% floor on the FULL backend, effectively never live on a normal
PR.** `pytest backend/tests/ --cov=backend --cov-fail-under=70` (`.github/workflows/ci.yml`'s
`coverage-gate` job, lines 1801–1832, `--cov-fail-under=70` at line 1822; mirrored locally by
`app/scripts/local_ci.sh` lines 2119–2135, BLOCKING only when `RUN_COVERAGE=1` is set — off by
default so the local loop stays fast). This workflow's own `on:` trigger (ci.yml lines 21–23) is
`pull_request` + `workflow_dispatch` only — it never fires on `push` at all — while `coverage-gate`'s
own `if:` (line 1810) requires `github.event_name == 'push' || github.event_name == 'workflow_dispatch'`.
Since `push` can never be this workflow's trigger, `coverage-gate` structurally SKIPS on every normal
PR run and only ever executes via a manual `workflow_dispatch`. Do not treat "70% backend floor" as a
live PR gate — it isn't, except when manually dispatched.

**(b) The coverage RATCHET — the mechanism that actually blocks a normal PR.** Two data-collection
jobs (`unit-tests-python`'s matrix and `unit-tests-python-orphans`, ci.yml lines 1074 and 1158) both
run `--cov=backend.llm --cov=backend.shared --cov=backend.decisions --cov=backend.firestore_client
--cov=backend.access --cov-report=` — five logic-heavy modules, EMPTY `--cov-report`, i.e. pure data
collection with no per-run threshold — and upload `.coverage.*` fragments that `coverage-combine-python`
(ci.yml lines 2021–2051) merges and checks via `scripts/ci/coverage_ratchet.py --suite python
--baseline app/coverage-baseline.json` against that file's committed floors: `python: 80.0`,
`node: 50.0`, `admin_app: 52.0` (`app/coverage-baseline.json`, VERIFIED directly).
`coverage-ratchet-node`/`coverage-ratchet-admin-app` do the equivalent for the two frontend trees.
All three feed `gate-coverage-ratchet` (ci.yml line 2067), which is wired into `[Core] CI Summary`
(ci.yml line ~2097+) and IS merge-blocking via branch protection. Raise a floor only via
`app/docs/COVERAGE_RATCHET.md`'s documented process; never lower one without operator sign-off
(both that doc and the baseline file's own `note` field say so explicitly).

**Correction — the previous "80% on 5 modules" claim here came from a dead COMMENT, not a live
gate.** `app/pyproject.toml` lines 45–50 is a comment describing an aspirational "Gated unit run
(default CI)" profile (`-m unit ... --cov-fail-under=80`) that is NOT what any live CI/local-CI
command actually runs — VERIFIED: `--cov-fail-under=80` appears nowhere in
`.github/workflows/ci.yml` or `app/scripts/local_ci.sh` (grepped directly, 2026-08-31); the only
live `--cov-fail-under` value in either file is the unrelated 70%-on-full-backend `coverage-gate` in
(a) above. `app/pyproject.toml` line 78 (`[tool.coverage.report]`) says the real state explicitly:
"Threshold intentionally unset here; pass --cov-fail-under=<N> on the CI command line after measuring
the baseline" — no such flag is actually passed anywhere live. The real, live 80% number on these same
five modules comes from the RATCHET's `coverage-baseline.json` floor in (b) — a different mechanism
entirely (a comparison against a committed baseline that can only be raised, never a hardcoded CLI
flag). The two happen to net out to the same number today; conflating them as one gate is exactly
what the prior version of this section got wrong.

**Test-collection gotcha — a new test dir is NOT auto-collected.** `app/pyproject.toml`'s
`testpaths` is a curated subset and its own comment says so explicitly: "CI reaches [these] through
`scripts/ci/test_shards.py`'s ROOTS (which is the actual gate — testpaths alone is NOT run by either
CI surface)." **The real gate is `scripts/ci/test_shards.py`'s `ROOTS` list** (**118 entries** on 2026-09-28; re-derive
with `len(ROOTS)` directly. `tests/hooks` is deliberately NOT in ROOTS: it runs as its
own local-CI step, G0.27 (mirrored on GitHub by ci.yml quality-hook-tests), because collecting it beside `scripts/tests` collides the `tests`
package name, #nnnn — a prior pass of this doc said "~70," undercounted; one per module's `tests/`
dir), consumed by `local_ci.sh` (it runs `python3 scripts/ci/test_shards.py --orphans-only --of 16
--write-shards DIR` once and hands each of the 16 orphan shards its list, split by predicted cost, GH #nnnn)
while GitHub's unit legs run the TIA hash buckets, which draw the same universe from `legacy_roots` in
`scripts/ci/tia/buckets.json` (kept equal to `ROOTS` by `test_buckets.py`). A module's `tests/` dir with no `ROOTS` entry is collected by
**nothing** — this is a real, previously-hit failure mode (`test_shards.py`'s own comments cite
GH #nnnn: 133 tests once shipped collected by zero shards). Adding a new module's test dir requires
adding it to `ROOTS`, or use `test_ci_collection_completeness.py`'s guard to catch the omission.
`REPO / "scripts" / "tests"` IS in `ROOTS` (repo-root tooling tests, including
`scripts/tests/test_sync_agent_rules.py` — see "RESOLVED" below); `.claude/hooks/tests/` is
**NOT** in `ROOTS` and is not wired into `local_ci.sh`/`ci.yml`/`.pre-commit-config.yaml` anywhere —
its own docstring says to run it hermetically by hand (`python3 -m pytest
.claude/hooks/tests/test_scope_parity_sync.py -c /dev/null -p no:cacheprovider -q`); treat it as a
manually-run regression suite for the git-hooks/scope-parity system, not a CI-gated one.

- Frontend tests are co-located with the module they test (`Foo.jsx` + `Foo.test.jsx`), NOT under a
  central `tests/` dir — VERIFIED, `app/src/CLAUDE.md` "Stack"/"Directory layout". `app/src/test/`
  is reserved for global Vitest setup + the few cross-cutting tests with no single co-location
  target. Playwright E2E smoke tests live at `app/e2e-smoke/`.

*Provenance: `Makefile` targets `test-backend-fast`/`test-frontend`/`test-e2e-*`/`ci`/`ci-full`
(read directly); `app/pyproject.toml` lines 1–79 (lines 45–50 comment vs. line 78 live config,
re-verified 2026-08-31); `app/CLAUDE.md` "Blueprint pattern"; `app/src/CLAUDE.md`
"Stack"/"Directory layout"; `scripts/ci/test_shards.py` lines 53–222 (`ROOTS` + its inline #nnnn
postmortem comments); `app/scripts/local_ci.sh` lines 1553, 2119–2135; `.github/workflows/ci.yml`
lines 20–23, 1074, 1158, 1801–1832, 2021–2051, 2067, 2097; `app/coverage-baseline.json` (full
read); `app/docs/COVERAGE_RATCHET.md` (read directly) — all read/grepped directly, 2026-08-31.*

## Lint / format commands

**Real CI-mirroring scope is narrower than, and different from, the `Makefile`'s own `lint`/
`lint-check` targets — do not use the Makefile targets as the CI-parity command.** `Makefile`'s
`lint`/`lint-check` only run `ruff check --fix departments/` / `ruff check departments/ && ruff
format --check departments/` — scoped to `departments/` only. The actual CI-mirroring gate
(`local_ci.sh`'s S1, run from `app/`) is:
```bash
cd product && ruff check backend/ scripts/ && ruff format --check backend/ scripts/ && python3 -m compileall -q backend/ scripts/
```
Ruff config lives at the **repo-root** `pyproject.toml` (`[tool.ruff]`: `required-version =
"==0.15.18"`, `target-version = "py313"`, `line-length = 120`, `select = ["E","F","W","I"]`, `ignore
= ["E501"]`) — VERIFIED no separate `ruff.toml` exists in this repo (unlike ExampleApp). Both
a bare `ruff check .` and the pinned pre-commit `ruff-pre-commit` hook (`.pre-commit-config.yaml`,
`rev: v0.15.18`, matching CI's pin) auto-discover this root config with no `--config` flag needed.

Frontend (from `app/`): `npm run lint` (eslint `.`), `npm run lint:css` (stylelint — exits 0 on
advisory `warning`-severity strict-value issues per `.stylelintrc.json`; `standard`-severity errors
block), `npx tsc --noEmit -p tsconfig.json`. Mirrors `local_ci.sh` S2 exactly.

Pre-commit hook mechanics (#nnnn): once `scripts/hooks/install_precommit_snapshot.sh --install`
has run, hooks execute in a private snapshot of the commit's index, not the shared tree. Not installed
yet: install waits on #nnnn's T12 differential run and the runtime §2 carve-out. Check with
`--status`. Full detail: `.claude/standards/DEVELOPMENT_WORKFLOW.md` § "Hooks run in a snapshot".

Instruction-size ratchet: the always-run pre-commit hook `check-instruction-budget`
(`scripts/hooks/check_instruction_budget.py`) blocks a commit when `CLAUDE.md`,
`departments/agent_rules/UNIVERSAL.md`, `app/CLAUDE.md`, `app/src/CLAUDE.md` or an `@import`
target is over its byte budget in `scripts/hooks/instruction_budget.json`. A file that has to
shrink gets its detail moved to a doc it points at (a module README or `app/docs/`), and its
budget lowered in the same commit. A raise takes a staged `raises` entry in the budget file plus
`INSTRUCTION_BUDGET_RAISE_REASON=<reason>` on that one commit. No `CLAUDE.md` may `@import`
anything (GH #nnnn: every `CLAUDE.md` is a pointer index and an import re-adds its bytes to every
turn): a staged root file's import and any nested file's import fail the commit, and a root import
of a file outside the repo (`~/`, absolute, `../`) fails even unstaged; the reviewed exception list is
`allowed_imports` in the budget file. The same hook caps the unscoped `.claude/rules/**` files at
8,192 bytes (`rules_dirs`; path-scoped rules are exempt, and a rule file never imports) and puts
growth ceilings on the files the root index points at (`pointed_files`). Detail:
`scripts/hooks/README.md` section 8.

Secret scan: `.pre-commit-config.yaml`'s `detect-secrets` hook runs `detect-secrets-hook --baseline
.secrets.baseline` (v1.5.0) with `app/config/personas.json` excluded (generated artifact,
separately scanned by the PII hook) and `--exclude-lines` skipping a line that is exactly
`"body_sha256": "<64 lowercase hex>"` (optional comma), in every scanned file: the /trust page-body
digest in `site-ia.json` (GH #nnnn).

PII scan (root `CLAUDE.md` completion-checklist item 35): `python3 scripts/hooks/pii_scan.py
<changed-files>` must exit 0 before declaring any task done.

*Provenance: `Makefile` lines 30–35; `app/scripts/local_ci.sh` lines 1101–1113; root
`pyproject.toml` lines 1–29; `.pre-commit-config.yaml` lines 39–56; `app/package.json` scripts —
all read/grepped directly, 2026-08-31.*

