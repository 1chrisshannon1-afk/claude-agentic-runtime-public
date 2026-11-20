"""Validated, atomic appender for the GTM dissent ledger — `<gtm.missions_dir>/gtm_reviewed.jsonl`.

**Provenance:** ported from the product repo's `scripts/gtm/append_dissent.py` (GH #nnnn, P3(b)) into
the runtime (OtherApp #nnnn, Unit E2) so there is ONE implementation, next to the evaluator it
validates against. Validation, atomicity and locking are unchanged; the only behavioral difference
is that the default ledger path is resolved from the calling repo's manifest instead of a path baked
into the module (see "Default ledger path").

**Why this exists:** the dissent ledger's schema is parse-strict — the sibling `exit_contract.py`'s
`_parse_ledger_lines` refuses any row missing a required field, carrying an invalid
`verdict`/`severity`, a DISSENT with no resolvable `evidence`, or a blocker-severity DISSENT with no
`cause_key`. Before this module existed, the ONLY writer of a ledger row was `marketing-director`
hand-typing raw JSON via its `Bash` tool grant, re-deriving that schema from scratch every round and
paying a full gate-3b Opus review on every bookkeeping write. This module is the single validated
entry point: it applies the SAME parse rules the evaluator enforces, BEFORE writing, so a row that
would make the evaluator refuse the ledger is rejected here first with a clear, actionable error —
never written and discovered broken later.

**Who calls this and how:** `marketing-director` invokes this via its EXISTING `Bash` tool grant
(`python3 ~/.claude/tools/gtm/append_dissent.py ...`). This does NOT require adding Write/Edit to the
director's tool list — the appender is a validated, narrow-purpose CLI, not a general file-editing
capability, exactly the same shape as `exit_contract.py` being invoked via Bash to read the ledger.
The ledger schema is documented in `~/.claude/tools/gtm/MISSION_SCHEMA.md` ("Dissent ledger").

**Default ledger path:** when `--ledger-path` is omitted, the path is resolved at runtime through the
repo manifest — `python3 ~/.claude/scripts/repo_manifest.py get gtm.missions_dir` run from the
caller's cwd, plus `gtm_reviewed.jsonl` — by reusing the evaluator's own
`exit_contract._resolve_default_ledger_path`, so the appender and the evaluator can never resolve
different default ledgers. A resolution failure (no manifest, no `gtm.missions_dir` key, cwd not
inside a repo, resolver could not run) is fail-loud and never a guessed path: the resolver's own
diagnostic is already on stderr, and `main()` relays its exit code exactly as the evaluator's CLI
does — 3 (no manifest, missing `gtm.missions_dir` key, cwd not inside a repo, resolver could not
run) or 4 (a manifest exists but is invalid: `manifest-invalid`, relayed from `repo_manifest.py`).
A resolver `SystemExit` carrying any OTHER code — notably 0, which a caller would read as success
with nothing appended — is remapped to 3 with a diagnostic on stderr.
Validation runs BEFORE resolution, so a bad row is reported (exit 1) regardless of manifest state.
Usage errors, an empty or blank `--ledger-path` included, are reported (exit 2) before row validation,
so an empty path plus a bad row exits 2.

**Atomicity:** every append writes the ledger's ENTIRE new content (existing lines + the new row)
to a temp file created in the SAME directory as the target ledger (so the final rename is on the
same filesystem, never cross-device), fsyncs the temp file's contents to disk, then atomically
renames it over the target path (`os.replace`, POSIX-atomic). A reader — including
`exit_contract.py`, opened concurrently or immediately after — never observes a partial write: it
sees either the complete pre-append ledger or the complete post-append ledger, never a truncated
or interleaved intermediate state.

**Concurrent WRITERS (mutual exclusion, not just atomic replace):** `os.replace` alone is only
atomic for *readers*. The append sequence is read-existing-content -> compute new content ->
write-temp -> replace, which is a classic read-modify-write race for concurrent *writers*: two
processes that both read the pre-append content before either has replaced it will each compute a
new content that includes only their own row, and the second `os.replace` silently discards the
first append with a zero exit code (measured: 40 concurrent threads lost 33 of 40 rows; 12
concurrent processes, the realistic `marketing-director`/Bash invocation shape, lost 3 of 12).
This is exactly the false-convergence class this subsystem exists to prevent, applied to the
ledger-write path instead of the ledger-read path — so `append_row` holds a blocking exclusive
`fcntl.flock` (`LOCK_EX`, released only after the `os.replace` completes) on a sidecar
`<ledger>.lock` file, spanning the *entire* read-modify-tempfile-replace sequence, before it ever
reads the ledger's existing content. The lock is process-safe (not just thread-safe): `fcntl.flock`
serializes across separate OS processes, which is the real shape of concurrent
`marketing-director` dispatches invoking this CLI via separate `Bash` calls. A sidecar lock file is
used rather than locking the ledger path directly because the ledger inode changes identity on
every `os.replace` (the old inode becomes the pre-replace snapshot a concurrent reader may still
hold open) — locking a stable sidecar path is the same pattern already used by the product repo's
`scripts/playwright_pool.py` `_Lock` for its own flock-atomic registry.

**Ledger schema** (mirrors `MISSION_SCHEMA.md`'s "Dissent ledger" section and
`exit_contract.py`'s `REQUIRED_FIELDS`/`VALID_VERDICTS`/`VALID_SEVERITIES`, which remain the single
source of truth — this module imports its validation constants directly from that evaluator rather
than redeclaring them, so the two can never drift):

    {"mission_id": "...", "round": N, "artifact_id": "...", "judge": "...",
     "verdict": "CONCUR"|"DISSENT", "severity": "blocker"|"major"|"minor",
     "cause_key": "..." (required iff verdict=DISSENT and severity=blocker),
     "evidence": "..." (required iff verdict=DISSENT), "ts": "<ISO-8601 UTC>"}
"""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import stat
import sys
import tempfile
from datetime import datetime, timezone

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
if _THIS_DIR not in sys.path:
    sys.path.insert(0, _THIS_DIR)

from exit_contract import (  # noqa: E402
    REQUIRED_FIELDS,
    VALID_SEVERITIES,
    VALID_VERDICTS,
    LedgerError,
    _parse_ledger_lines,
    _resolve_default_ledger_path,
)

_SCHEMA_DOC = "~/.claude/tools/gtm/MISSION_SCHEMA.md"


class DissentRowError(Exception):
    """Raised when a row fails validation before it is ever written. Callers of `build_row` /
    `append_row` should treat this the same as a CLI usage error: fix the inputs and retry."""


def build_row(
    *,
    mission_id: str,
    round_no: int,
    artifact_id: str,
    judge: str,
    verdict: str,
    severity: str,
    cause_key: str | None = None,
    evidence: str | None = None,
    ts: str | None = None,
) -> dict:
    """Construct and validate a single dissent-ledger row dict, without writing it anywhere.

    Validation mirrors `exit_contract.py`'s `_parse_ledger_lines` exactly — a row that passes here
    is guaranteed to also pass the evaluator's own parser. Raises `DissentRowError` with a clear,
    specific message on any violation; never silently coerces or drops a bad field.
    """
    if not isinstance(mission_id, str) or not mission_id.strip():
        raise DissentRowError("mission_id is required and must be a non-empty string")
    if not isinstance(artifact_id, str) or not artifact_id.strip():
        raise DissentRowError("artifact_id is required and must be a non-empty string")
    if not isinstance(judge, str) or not judge.strip():
        raise DissentRowError("judge is required and must be a non-empty string")
    try:
        round_no = int(round_no)
    except (TypeError, ValueError) as exc:
        raise DissentRowError(f"round must be an integer, got {round_no!r}") from exc
    if verdict not in VALID_VERDICTS:
        raise DissentRowError(f"verdict must be one of {sorted(VALID_VERDICTS)}, got {verdict!r}")
    if severity not in VALID_SEVERITIES:
        raise DissentRowError(f"severity must be one of {sorted(VALID_SEVERITIES)}, got {severity!r}")
    if ts is not None:
        # Round-trip through fromisoformat so a garbage --ts is rejected here rather than silently
        # written to the ledger and only discovered broken later by exit_contract.py (or never
        # discovered at all, since `ts` is not itself schema-validated by _parse_ledger_lines beyond
        # "is a string"). datetime.fromisoformat does not accept a trailing "Z" before Python 3.11,
        # so normalize that one documented suffix before validating.
        _ts_for_validation = ts[:-1] + "+00:00" if ts.endswith("Z") else ts
        try:
            datetime.fromisoformat(_ts_for_validation)
        except ValueError as exc:
            raise DissentRowError(
                f"ts must be a parseable ISO-8601 timestamp (e.g. 2026-09-10T20:00:00Z), got {ts!r}"
            ) from exc

    # Evidence-or-refuse (the schema doc's binding rule, enforced identically to the evaluator's
    # parser): a DISSENT with no resolvable evidence field is rejected here, before it ever reaches
    # disk.
    if verdict == "DISSENT" and not (isinstance(evidence, str) and evidence.strip()):
        raise DissentRowError(
            f"a DISSENT row requires a non-empty --evidence string (evidence-or-refuse rule; see {_SCHEMA_DOC})"
        )

    # cause_key-or-refuse for blocker-severity DISSENTs only (mirrors exit_contract.py exactly:
    # GTM-CONV-01's recurrence check can only ever see a blocker as "recurring" via its cause_key).
    if verdict == "DISSENT" and severity == "blocker" and not (isinstance(cause_key, str) and cause_key.strip()):
        raise DissentRowError(
            "a blocker-severity DISSENT row requires a non-empty --cause-key "
            f"(required so GTM-CONV-01's recurrence check can see it; see {_SCHEMA_DOC})"
        )

    # A whitespace-only optional field (e.g. cause_key="   ") is neither a real value nor genuinely
    # absent — silently dropping it (treating it as None) would contradict this function's own
    # "never silently coerces or drops a bad field" guarantee. Reject it explicitly instead of
    # papering over ambiguous input.
    if cause_key is not None and cause_key != "" and not cause_key.strip():
        raise DissentRowError("cause_key must not be whitespace-only; omit it entirely or provide a real value")
    if evidence is not None and evidence != "" and not evidence.strip():
        raise DissentRowError("evidence must not be whitespace-only; omit it entirely or provide a real value")

    stamp = ts if ts else datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    row: dict = {
        "mission_id": mission_id,
        "round": round_no,
        "artifact_id": artifact_id,
        "judge": judge,
        "verdict": verdict,
        "severity": severity,
        "ts": stamp,
    }
    if cause_key is not None and str(cause_key).strip():
        row["cause_key"] = cause_key
    if evidence is not None and str(evidence).strip():
        row["evidence"] = evidence

    # Final gate: re-parse the row through the evaluator's OWN parser (single source of truth,
    # never duplicated logic drifting from it) to guarantee this row, once appended, will not make
    # exit_contract.py refuse the whole ledger. Any field this function's own checks above missed
    # is caught here instead of silently reaching disk.
    try:
        _parse_ledger_lines([json.dumps(row)])
    except LedgerError as exc:
        raise DissentRowError(f"row failed evaluator-parity validation: {exc}") from exc

    missing_required = [f for f in REQUIRED_FIELDS if f not in row]
    if missing_required:  # pragma: no cover - defensive; build_row always sets these above
        raise DissentRowError(f"row missing required field(s): {', '.join(missing_required)}")

    return row


_DEFAULT_LEDGER_MODE = 0o644  # used only when the ledger does not yet exist (fresh file)


def append_row(ledger_path: str, row: dict) -> None:
    """Atomically append `row` as one JSON line to the ledger at `ledger_path`.

    Creates the ledger's parent directory and the file itself if either is missing (a fresh
    ledger's first row is exactly how the file comes into existence). Writes the ENTIRE new content
    (prior lines, byte-for-byte, plus the new line) to a temp file in the same directory, fsyncs
    it, then `os.replace`s it over the target path — so a concurrent or immediately-following
    reader never observes a partial write (see module docstring "Atomicity").

    **Mutual exclusion across concurrent WRITERS (not just atomic replace):** the whole
    read-existing-content -> compute-new-content -> write-temp -> replace sequence runs while
    holding a blocking exclusive `fcntl.flock` on a sidecar `<ledger_path>.lock` file, so two
    concurrent callers (threads OR separate processes — real `marketing-director` invocations are
    separate `Bash`-spawned processes) can never both read the same pre-append content and each
    overwrite the other's row. See module docstring "Concurrent WRITERS".

    Raises ValueError for an empty or blank `ledger_path`, before any directory, lock or file is
    created (the CLI maps that to a usage error, exit 2, before it ever gets here).
    """
    if not ledger_path or not ledger_path.strip():
        raise ValueError("ledger_path must not be empty or blank")
    ledger_dir = os.path.dirname(os.path.abspath(ledger_path))
    os.makedirs(ledger_dir, exist_ok=True)

    lock_path = ledger_path + ".lock"
    lock_fh = open(lock_path, "w")
    try:
        fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX)
        try:
            _append_row_locked(ledger_path, ledger_dir, row)
        finally:
            fcntl.flock(lock_fh.fileno(), fcntl.LOCK_UN)
    finally:
        lock_fh.close()


def _append_row_locked(ledger_path: str, ledger_dir: str, row: dict) -> None:
    """The read-modify-write-replace body of `append_row`, run only while the caller already holds
    the exclusive sidecar lock. Never call this directly outside `append_row`."""
    ledger_existed = os.path.exists(ledger_path)
    existing_content = ""
    target_mode = _DEFAULT_LEDGER_MODE
    if ledger_existed:
        with open(ledger_path, encoding="utf-8") as f:
            existing_content = f.read()
        # Preserve the target's real permission bits across the replace. tempfile.mkstemp creates
        # its file at 0600; os.replace carries the REPLACING file's mode onto the target path, so
        # without this the ledger silently downgrades from (e.g.) 0644 to 0600 on every append.
        target_mode = stat.S_IMODE(os.stat(ledger_path).st_mode)

    new_line = json.dumps(row)
    if existing_content and not existing_content.endswith("\n"):
        existing_content += "\n"
    new_content = existing_content + new_line + "\n"

    fd, tmp_path = tempfile.mkstemp(prefix=".gtm_reviewed.", suffix=".tmp", dir=ledger_dir)
    try:
        os.chmod(tmp_path, target_mode)
        with os.fdopen(fd, "w", encoding="utf-8") as tmp_f:
            tmp_f.write(new_content)
            tmp_f.flush()
            os.fsync(tmp_f.fileno())
        os.replace(tmp_path, ledger_path)
    except BaseException:
        # Clean up the temp file on any failure (validation already happened before this point,
        # so failures here are I/O-level) so a failed append never leaves stray temp files behind.
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
        raise


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Validated, atomic appender for the GTM dissent ledger "
            "(<gtm.missions_dir>/gtm_reviewed.jsonl). Rejects any row the evaluator "
            "(exit_contract.py) would refuse, before writing. "
            "Exit codes: 0 = appended; 1 = row rejected or I/O error; 2 = usage error (including an "
            "empty or blank --ledger-path); "
            "3 = --ledger-path omitted and the default could not be resolved (no manifest, missing "
            "gtm.missions_dir key, cwd not inside a repo, or the resolver could not run); "
            "4 = --ledger-path omitted and the repo manifest is malformed (manifest-invalid, "
            "relayed from repo_manifest.py)."
        )
    )
    parser.add_argument(
        "--mission-id", required=True, help="Mission id, e.g. gtm_2026_09_10_otherapp_pricing_page_pass"
    )
    parser.add_argument("--round", required=True, type=int, dest="round_no", help="Round number (integer)")
    parser.add_argument("--artifact-id", required=True, help="Artifact id this row judges, e.g. spec-004")
    parser.add_argument("--judge", required=True, help="Seat name recording this verdict, e.g. brand-architect")
    parser.add_argument("--verdict", required=True, choices=sorted(VALID_VERDICTS), help="CONCUR or DISSENT")
    parser.add_argument("--severity", required=True, choices=sorted(VALID_SEVERITIES), help="blocker, major, or minor")
    parser.add_argument(
        "--cause-key",
        default=None,
        help="Short, stable root-cause cluster key. Required when --verdict DISSENT and --severity blocker.",
    )
    parser.add_argument(
        "--evidence",
        default=None,
        help="Resolvable citation (file path + locator, URL, or attributed quote). Required when --verdict DISSENT.",
    )
    parser.add_argument(
        "--ts",
        default=None,
        help="ISO-8601 UTC timestamp, e.g. 2026-09-10T20:00:00Z. Defaults to now (UTC) when omitted.",
    )
    parser.add_argument(
        "--ledger-path",
        default=None,
        help=(
            "Path to gtm_reviewed.jsonl. When omitted, resolved at runtime from the repo manifest's "
            "gtm.missions_dir (python3 ~/.claude/scripts/repo_manifest.py get gtm.missions_dir) "
            "— never a hardcoded product-repo default."
        ),
    )
    return parser


# Exit codes `repo_manifest.py get` (via the evaluator's `_resolve_default_ledger_path`) uses for a
# genuine resolution failure: 3 = not-a-repo / manifest-missing / key-missing / resolver could not
# run, 4 = manifest-invalid. Both are relayed as-is; anything else is remapped to 3.
_RESOLVER_RELAYED_EXIT_CODES = (3, 4)


def main(argv: list[str] | None = None) -> int:
    """Run the CLI and return its process exit code (never raises SystemExit).

    Exit codes:
      0 — the row was validated and appended.
      1 — the row was rejected before writing (`REJECTED` on stderr), or the append hit an I/O error.
      2 — usage error (argparse: missing/invalid flag, or an empty/blank `--ledger-path`, refused
          before any lock or file is created).
      3 — `--ledger-path` omitted and the default ledger could not be resolved: no manifest, no
          `gtm.missions_dir` key, cwd not inside a repo, or the resolver could not run. Also the
          remap for any resolver exit outside the relayed set (3, 4), including a bare 0.
      4 — `--ledger-path` omitted and the repo manifest is invalid (`manifest-invalid`), relayed
          from `repo_manifest.py`.
    The row is validated BEFORE the default ledger path is resolved, so a bad row exits 1 even when
    no manifest resolves.
    """
    parser = _build_arg_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        # argparse already printed a clear usage/error message to stderr for a missing/invalid
        # flag; just propagate its exit code (nonzero on error) rather than masking it.
        return exc.code if isinstance(exc.code, int) else 2

    if args.ledger_path is not None and not args.ledger_path.strip():
        # An empty or blank path is not "omitted" (that resolves the default) and not a ledger: left
        # alone it would reach `append_row`, whose sidecar `.lock` would land in the cwd before the
        # write failed. Refuse it as a usage error before anything is created.
        print(
            "append_dissent: --ledger-path must not be empty or blank (omit the flag to use the "
            "manifest default)",
            file=sys.stderr,
        )
        return 2

    try:
        row = build_row(
            mission_id=args.mission_id,
            round_no=args.round_no,
            artifact_id=args.artifact_id,
            judge=args.judge,
            verdict=args.verdict,
            severity=args.severity,
            cause_key=args.cause_key,
            evidence=args.evidence,
            ts=args.ts,
        )
    except DissentRowError as exc:
        print(f"append_dissent: REJECTED — {exc}", file=sys.stderr)
        return 1

    try:
        ledger_path = args.ledger_path if args.ledger_path is not None else _resolve_default_ledger_path()
    except SystemExit as exc:
        # The resolver prints its own diagnostic to stderr and exits 3 or 4 on a genuine manifest /
        # repo failure; relay that code rather than letting SystemExit escape main()'s int
        # contract (same convention as the argparse branch above). Any other SystemExit — a bare
        # 0 (which would read as success with nothing appended), None, a string, or an unexpected
        # nonzero — is not the resolver's contract: remap it to 3 and say so on stderr.
        code = exc.code
        if isinstance(code, int) and code in _RESOLVER_RELAYED_EXIT_CODES:
            return code
        print(
            f"append_dissent: default ledger resolution failed (unexpected resolver exit {code!r}); "
            "treating as exit 3",
            file=sys.stderr,
        )
        return 3

    try:
        append_row(ledger_path, row)
    except OSError as exc:
        print(f"append_dissent: I/O error writing ledger: {exc}", file=sys.stderr)
        return 1

    print(
        f"append_dissent: appended {row['artifact_id']}/{row['judge']} round {row['round']} "
        f"({row['verdict']}) to {ledger_path}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
