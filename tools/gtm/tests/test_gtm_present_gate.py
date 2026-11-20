"""Tests for the PRESENT gate in tools/gtm/exit_contract.py (plan gtm-6139-resolution, Unit E1b).

Written from the plan's spec, not from the implementation: the PRESENT table and its suffixes, the
`gtm.present_gate` posture (`report` default, `enforce`), `--require-converged`, the refusal of
`--round` / `--mission-file` overrides under the gate, the `presentation.operator_acceptance`
validation rules, the exit-3 resolver failures, the stricter-posture rule when the cwd repo and the
ledger repo differ, and the eval-log-is-the-mission-file refusal.

Every test drives the real CLI as a subprocess against a real throwaway git repo with a real
`.claude/oversight/manifest.json`, so the printed `PRESENT:` line and the exit code are the actual
contract callers see. Each gate (exit 5, exit 3, a rejected acceptance) is paired with the
recovery that reaches the intended state: a converged mission, a valid acceptance, the default
mission file, or a corrected manifest.
"""

from __future__ import annotations

import itertools
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import exit_contract  # noqa: E402  (import after sys.path shim)

MISSION_ID = "gtm_2026_10_16_present"
JUDGE = "brand-architect"
GITHUB_REPO = "your-org/your-repo"
GOOD_EVIDENCE = "marketing/website/templates/index.html:1-10 cites the old price ladder"
PROSE_EVIDENCE = "this looks wrong"  # non-empty but points at nothing checkable

EXIT_OK = 0
EXIT_UNEVALUABLE = 2
EXIT_RESOLVER_FAILURE = 3
EXIT_GATE_REFUSED = 5

REFUSAL_LINE = "PRESENT: NOT READY (gate refuses --round/--mission-file/--max-rounds override)"

_EXIT_CONTRACT_PATH = Path(exit_contract.__file__).resolve()
_TOOLS_GTM_DIR = _EXIT_CONTRACT_PATH.parent
_RUNTIME_ROOT = _TOOLS_GTM_DIR.parent.parent  # the CLAUDE_DIR that holds scripts/repo_manifest.py

_UNSET = object()  # "do not write this key"


@pytest.fixture(autouse=True)
def _hermetic_environment(tmp_path, monkeypatch):
    """Pin the two ambient inputs the CLI reads: `CLAUDE_DIR` -> this runtime tree (so the
    manifest resolver never depends on the caller's HOME) and `GIT_CEILING_DIRECTORIES` -> pytest's
    per-session tmp root (so a cwd or ledger under `tmp_path` can never discover an enclosing
    repository and silently pick up its manifest)."""
    monkeypatch.setenv("CLAUDE_DIR", str(_RUNTIME_ROOT))
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))


# ---------------------------------------------------------------------------
# Fixtures: repos, manifests, ledgers, mission files
# ---------------------------------------------------------------------------


def _manifest(
    *, present_gate=_UNSET, operator_kind=None, eval_log_path=None, github_repo=GITHUB_REPO
) -> dict:
    manifest: dict = {
        "schema_version": 1,
        "product": {"name": "ExampleApp", "slug": "exampleapp"},
        "gtm": {"missions_dir": "missions", "inbox_label": "dept:marketing"},
    }
    if github_repo is not None:  # None: the manifest carries no github.repo at all
        manifest["github"] = {"repo": github_repo}
    if present_gate is not _UNSET:
        manifest["gtm"]["present_gate"] = present_gate
    if eval_log_path is not None:
        manifest["gtm"]["eval_log_path"] = eval_log_path
    if operator_kind is not None:
        manifest["operator_input"] = {"kind": operator_kind}
    return manifest


def _manifest_path(repo: Path) -> Path:
    return repo / ".claude" / "oversight" / "manifest.json"


def _build_repo(
    tmp_path,
    name,
    *,
    manifest=True,
    present_gate=_UNSET,
    operator_kind=None,
    eval_log_path=None,
    github_repo=GITHUB_REPO,
) -> Path:
    """A real git repo with a `missions/` directory and (by default) a manifest. `manifest=False`
    leaves the manifest absent entirely."""
    repo = tmp_path / name
    (repo / "missions").mkdir(parents=True)
    subprocess.run(["git", "init", "-q"], cwd=str(repo), check=True)
    if manifest:
        _manifest_path(repo).parent.mkdir(parents=True)
        _manifest_path(repo).write_text(
            json.dumps(
                _manifest(
                    present_gate=present_gate,
                    operator_kind=operator_kind,
                    eval_log_path=eval_log_path,
                    github_repo=github_repo,
                )
            ),
            encoding="utf-8",
        )
    return repo


def _loose_missions_dir(tmp_path, name="loose") -> Path:
    """A directory that is not inside any git repository."""
    path = tmp_path / name
    path.mkdir()
    return path


# Each scenario: the artifacts the mission mandates and the ledger rows (round, artifact, verdict).
# Judge is always JUDGE. Expected outcomes below were derived from the GTM-CONV definitions, not
# from the evaluator's output.
_SCENARIOS = {
    # Two clean rounds: converged (streak 2 >= the 2-round minimum), 3 of 3.
    "converged": (["spec-1"], [(1, "spec-1", "CONCUR"), (2, "spec-1", "CONCUR")]),
    # Three clean rounds: the clean-round count in the line must be 3, not the minimum.
    "converged3": (
        ["spec-1"],
        [(1, "spec-1", "CONCUR"), (2, "spec-1", "CONCUR"), (3, "spec-1", "CONCUR")],
    ),
    # Four clean rounds: converged exactly AT the default round cap of 4 (halt reason max_rounds,
    # still CONVERGED).
    "converged_cap": (["spec-1"], [(r, "spec-1", "CONCUR") for r in (1, 2, 3, 4)]),
    # One round with an open dissent: GTM-CONV-03 fails (2 of 3); CONTINUE under the default cap.
    "dirty": (["spec-1"], [(1, "spec-1", "DISSENT")]),
    # The same pair stays open for four rounds (no new pair, so no snowball): the ledger really
    # reaches the default cap of 4 without converging. HALT max_rounds, 2 of 3.
    "dirty4": (["spec-1"], [(r, "spec-1", "DISSENT") for r in (1, 2, 3, 4)]),
    # Round 2 opens a second pair while the first stays open (2 open > 1 open): snowball HALT,
    # and GTM-CONV-03 fails (2 of 3).
    "snowball": (["spec-1", "spec-2"], [(1, "spec-1", "DISSENT"), (2, "spec-2", "DISSENT")]),
}


def _ledger_row(mission_id, round_no, artifact, verdict, evidence) -> dict:
    row = {
        "mission_id": mission_id,
        "round": round_no,
        "artifact_id": artifact,
        "judge": JUDGE,
        "verdict": verdict,
        "severity": "minor",
        "ts": "2026-10-16T00:00:00Z",
    }
    if verdict == "DISSENT":
        row["evidence"] = evidence
    return row


def _install(
    missions_dir: Path,
    scenario: str,
    *,
    mission_id: str = MISSION_ID,
    evidence: str = GOOD_EVIDENCE,
    scope: str = "declared",
    extra_judges: tuple[str, ...] = (),
    presentation: dict | None = None,
) -> Path:
    """Append the scenario's rows to `<missions_dir>/gtm_reviewed.jsonl` and write the mission file
    at the default path `<missions_dir>/<mission_id>.json`. Returns the mission-file path.

    `scope` picks how the per-round judge set is proven: `declared` (`rounds[].mandated_judges`,
    no SCOPE fallback), `inferred` (converge-phase dispatches) or `legacy` (dispatches with no
    phase/round)."""
    artifacts, rows = _SCENARIOS[scenario]
    round_numbers = sorted({r for r, _a, _v in rows})
    judges = [JUDGE, *extra_judges]
    with open(missions_dir / "gtm_reviewed.jsonl", "a", encoding="utf-8") as f:
        for round_no, artifact, verdict in rows:
            f.write(json.dumps(_ledger_row(mission_id, round_no, artifact, verdict, evidence)) + "\n")
    payload: dict = {
        "mission_id": mission_id,
        "artifacts": [{"artifact_id": a} for a in artifacts],
        "dispatches": [],
    }
    if scope == "declared":
        payload["rounds"] = [{"round": r, "mandated_judges": judges} for r in round_numbers]
    elif scope == "inferred":
        payload["dispatches"] = [
            {"agent_type": j, "phase": "converge", "round": r} for r in round_numbers for j in judges
        ]
    elif scope == "legacy":
        payload["dispatches"] = [{"agent_type": j} for j in judges]
    elif scope == "mixed":  # round 1 falls back to the legacy rule, the later rounds to converge
        payload["dispatches"] = [
            {"agent_type": j, **({} if r == 1 else {"phase": "converge"}), "round": r}
            for r in round_numbers
            for j in judges
        ]
    else:
        raise AssertionError(f"unknown scope {scope!r}")
    if presentation is not None:
        payload["presentation"] = presentation
    path = missions_dir / f"{mission_id}.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def _set_presentation(mission_file: Path, presentation: dict | None) -> None:
    payload = json.loads(mission_file.read_text(encoding="utf-8"))
    if presentation is None:
        payload.pop("presentation", None)
    else:
        payload["presentation"] = presentation
    mission_file.write_text(json.dumps(payload), encoding="utf-8")


def _acceptance(**overrides) -> dict:
    """A valid `operator_acceptance` for the `snowball` scenario in a `github_issues` repo
    (current result: round 2, 2 of 3). A value of `_UNSET` removes that key."""
    acceptance = {
        "surface": "github_issues",
        "card_id": "#7",
        "answer_verbatim": "Present it, labelled NOT CONVERGED.",
        "answer_source": "resolution",
        "round": 2,
        "met_count_accepted": 2,
        "recorded_by": "dispatching-session",
        "ts": "2026-10-16T12:00:00Z",
    }
    acceptance.update(overrides)
    return {k: v for k, v in acceptance.items() if v is not _UNSET}


def _run_cli(cwd, args, extra_env=None):
    env = dict(os.environ)
    env.setdefault("CLAUDE_DIR", str(_RUNTIME_ROOT))
    if extra_env:
        env.update(extra_env)
    return subprocess.run(
        [sys.executable, str(_EXIT_CONTRACT_PATH), *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        env=env,
    )


def _gate(cwd, missions_dir, *flags, mission_id=MISSION_ID):
    return _run_cli(
        cwd,
        ["--ledger", str(missions_dir / "gtm_reviewed.jsonl"), "--mission-id", mission_id, *flags],
    )


def _describe(result) -> str:
    return f"exit={result.returncode} stdout={result.stdout!r} stderr={result.stderr!r}"


def _present_line(result) -> str:
    """The one and only `PRESENT:` line on stdout (every evaluable run prints exactly one)."""
    lines = [line for line in result.stdout.splitlines() if line.startswith("PRESENT:")]
    assert len(lines) == 1, f"expected exactly one PRESENT line, got {lines!r}: {_describe(result)}"
    assert result.stdout.rstrip("\n").splitlines()[-1] == lines[0], (
        f"the PRESENT line must be the last line of stdout: {_describe(result)}"
    )
    return lines[0]


def _summary_met(result) -> int:
    match = re.search(r"^GTM convergence: (\d) of 3 assertions met$", result.stdout, re.MULTILINE)
    assert match, f"no summary line: {_describe(result)}"
    return int(match.group(1))


# Expected PRESENT lines, built from the plan's table.
def _converged_line(clean_rounds: int) -> str:
    return f"PRESENT: CONVERGED (3 of 3, {clean_rounds} clean rounds)"


def _not_ready_line(met: int, round_no: int) -> str:
    return f"PRESENT: NOT READY (CONTINUE, {met} of 3, round {round_no})"


def _not_converged_line(reason: str, met: int) -> str:
    return (
        f"PRESENT: NOT CONVERGED (HALT {reason}, {met} of 3). "
        "Label this presentation NOT CONVERGED."
    )


def _accepted_line(surface: str, card_id: str, round_no: int, met: int) -> str:
    return (
        f"PRESENT: NOT CONVERGED, OPERATOR-ACCEPTED ({surface} card {card_id}, "
        f"round {round_no}, {met} of 3; verify the card before relying on it)"
    )


# ---------------------------------------------------------------------------
# The PRESENT table: every row and suffix (default `report` posture)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("scenario", "clean_rounds"), [("converged", 2), ("converged3", 3)], ids=["two", "three"]
)
def test_converged_row_reports_the_actual_clean_round_count(tmp_path, scenario, clean_rounds):
    repo = _build_repo(tmp_path, "repo")
    _install(repo / "missions", scenario)

    result = _gate(repo, repo / "missions")

    assert result.returncode == EXIT_OK, _describe(result)
    assert _present_line(result) == _converged_line(clean_rounds)
    assert result.stdout.startswith("GTM convergence: 3 of 3 assertions met")


def test_converged_row_survives_the_round_cap_and_passes_the_gate(tmp_path):
    """A mission that converges exactly at the default round cap halts as max_rounds, but it is
    still CONVERGED, and the enforcing gate must let it through (exit 0)."""
    repo = _build_repo(tmp_path, "repo", present_gate="enforce")
    _install(repo / "missions", "converged_cap", mission_id="m_cap")
    _install(repo / "missions", "converged3", mission_id="m_below")

    at_cap = _gate(repo, repo / "missions", mission_id="m_cap")
    below_cap = _gate(repo, repo / "missions", mission_id="m_below")

    assert "HALT (max_rounds)" in at_cap.stdout, _describe(at_cap)  # it really is the cap case
    assert at_cap.returncode == EXIT_OK, _describe(at_cap)
    assert _present_line(at_cap) == _converged_line(4)
    assert below_cap.returncode == EXIT_OK, _describe(below_cap)
    assert _present_line(below_cap) == _converged_line(3)


def test_default_round_cap_is_four():
    assert exit_contract.DEFAULT_MAX_ROUNDS == 4


@pytest.mark.parametrize(
    ("scenario", "extra_args", "reason"),
    [("snowball", [], "snowball"), ("dirty4", [], "max_rounds")],
    ids=["snowball", "max_rounds"],
)
def test_not_converged_halt_row_without_acceptance(tmp_path, scenario, extra_args, reason):
    repo = _build_repo(tmp_path, "repo")
    _install(repo / "missions", scenario)

    result = _gate(repo, repo / "missions", *extra_args)

    assert f"HALT ({reason})" in result.stdout, _describe(result)
    assert _summary_met(result) == 2
    assert result.returncode == EXIT_OK, _describe(result)  # report posture
    assert _present_line(result) == _not_converged_line(reason, 2)


def test_not_ready_row_for_a_continue_result(tmp_path):
    repo = _build_repo(tmp_path, "repo")
    _install(repo / "missions", "dirty")

    result = _gate(repo, repo / "missions")

    assert "CONTINUE:" in result.stdout, _describe(result)
    assert _summary_met(result) == 2
    assert result.returncode == EXIT_OK, _describe(result)
    assert _present_line(result) == _not_ready_line(2, 1)


def test_degraded_grounding_suffix_is_added_and_absent_when_grounding_is_sound(tmp_path):
    degraded_repo = _build_repo(tmp_path, "degraded")
    _install(degraded_repo / "missions", "dirty", evidence=PROSE_EVIDENCE)
    sound_repo = _build_repo(tmp_path, "sound")
    _install(sound_repo / "missions", "dirty")

    degraded = _gate(degraded_repo, degraded_repo / "missions")
    sound = _gate(sound_repo, sound_repo / "missions")

    assert "DEGRADED-GROUNDING:" in degraded.stdout, _describe(degraded)  # fixture sanity
    assert _present_line(degraded) == _not_ready_line(2, 1) + " · DEGRADED-GROUNDING"
    assert "DEGRADED-GROUNDING" not in _present_line(sound)


def test_degraded_grounding_suffix_on_a_not_converged_line(tmp_path):
    repo = _build_repo(tmp_path, "repo")
    _install(repo / "missions", "dirty4", evidence=PROSE_EVIDENCE)

    result = _gate(repo, repo / "missions")

    line = _present_line(result)
    assert line.startswith("PRESENT: NOT CONVERGED (HALT max_rounds, 2 of 3)"), line
    assert "DEGRADED-GROUNDING" in line


@pytest.mark.parametrize("fallback", ["inferred", "legacy"])
def test_scope_fallback_suffix_names_the_source_on_a_converged_line(tmp_path, fallback):
    repo = _build_repo(tmp_path, "repo")
    _install(repo / "missions", "converged", scope=fallback)

    result = _gate(repo, repo / "missions")

    assert f"SCOPE: {fallback} rounds [1, 2]" in result.stdout, _describe(result)  # fixture sanity
    assert result.returncode == EXIT_OK, _describe(result)
    assert _present_line(result) == _converged_line(2) + f" · SCOPE {fallback}"


def test_scope_fallback_suffix_on_a_not_ready_line_and_no_suffix_when_declared(tmp_path):
    inferred_repo = _build_repo(tmp_path, "inferred")
    _install(inferred_repo / "missions", "dirty", scope="inferred")
    declared_repo = _build_repo(tmp_path, "declared")
    _install(declared_repo / "missions", "dirty", scope="declared")

    inferred = _gate(inferred_repo, inferred_repo / "missions")
    declared = _gate(declared_repo, declared_repo / "missions")

    assert _present_line(inferred) == _not_ready_line(2, 1) + " · SCOPE inferred"
    assert _present_line(declared) == _not_ready_line(2, 1)


def test_degraded_grounding_and_scope_suffixes_combine_in_that_order(tmp_path):
    repo = _build_repo(tmp_path, "repo")
    _install(repo / "missions", "dirty", evidence=PROSE_EVIDENCE, scope="inferred")

    result = _gate(repo, repo / "missions")

    assert _present_line(result) == (
        _not_ready_line(2, 1) + " \u00b7 DEGRADED-GROUNDING \u00b7 SCOPE inferred"
    )


def test_scope_suffix_names_both_sources_when_rounds_fell_back_two_ways(tmp_path):
    """Round 1 judged by the legacy rule, round 2 by converge-phase dispatches: both fallbacks
    decided the verdict, so the suffix names both."""
    repo = _build_repo(tmp_path, "repo")
    _install(repo / "missions", "converged", scope="mixed")

    result = _gate(repo, repo / "missions")

    assert "SCOPE: inferred rounds [2]; legacy rounds [1]" in result.stdout, _describe(result)
    assert _present_line(result) == _converged_line(2) + " \u00b7 SCOPE inferred/legacy"


# ---------------------------------------------------------------------------
# Posture: report vs enforce, --require-converged
# ---------------------------------------------------------------------------

# name -> (scenario, extra CLI args, expected PRESENT line, does the result clear the gate?)
_GATE_OUTCOMES = {
    "converged": ("converged", [], _converged_line(2), True),
    "converged_at_cap": ("converged_cap", [], _converged_line(4), True),
    "not_ready": ("dirty", [], _not_ready_line(2, 1), False),
    "not_converged_max_rounds": ("dirty4", [], _not_converged_line("max_rounds", 2), False),
    "not_converged_snowball": ("snowball", [], _not_converged_line("snowball", 2), False),
}

_POSTURES = {"absent": _UNSET, "report": "report", "enforce": "enforce"}


def _posture_cases():
    for posture, require_flag, outcome in itertools.product(
        _POSTURES, (False, True), _GATE_OUTCOMES
    ):
        yield pytest.param(
            posture,
            require_flag,
            outcome,
            id=f"{posture}-{'require_converged' if require_flag else 'no_flag'}-{outcome}",
        )


@pytest.mark.parametrize(("posture", "require_flag", "outcome"), list(_posture_cases()))
def test_exit_code_follows_posture_and_require_converged_flag(
    tmp_path, posture, require_flag, outcome
):
    """`report` (and an absent key) exits 0 for every evaluable result; `enforce` or
    `--require-converged` exits 5 for NOT READY and for NOT CONVERGED without a valid acceptance,
    and 0 for CONVERGED. The PRESENT line is the same in every posture."""
    scenario, extra_args, expected_line, clears_gate = _GATE_OUTCOMES[outcome]
    repo = _build_repo(tmp_path, "repo", present_gate=_POSTURES[posture])
    _install(repo / "missions", scenario)
    flags = [*extra_args, *(["--require-converged"] if require_flag else [])]

    result = _gate(repo, repo / "missions", *flags)

    gated = posture == "enforce" or require_flag
    expected_exit = EXIT_GATE_REFUSED if (gated and not clears_gate) else EXIT_OK
    assert result.returncode == expected_exit, _describe(result)
    assert _present_line(result) == expected_line


def test_default_ledger_resolution_is_gated_from_a_subdirectory(tmp_path):
    """No `--ledger`: the ledger and the posture both come from the cwd's repo manifest."""
    repo = _build_repo(tmp_path, "repo", present_gate="enforce")
    _install(repo / "missions", "dirty", mission_id="m_dirty")
    _install(repo / "missions", "converged", mission_id="m_clean")
    sub = repo / "sub"
    sub.mkdir()

    refused = _run_cli(sub, ["--mission-id", "m_dirty"])
    recovered = _run_cli(sub, ["--mission-id", "m_clean"])

    assert refused.returncode == EXIT_GATE_REFUSED, _describe(refused)
    assert _present_line(refused) == _not_ready_line(2, 1)
    assert recovered.returncode == EXIT_OK, _describe(recovered)
    assert _present_line(recovered) == _converged_line(2)


@pytest.mark.parametrize("flags", [[], ["--require-converged"]], ids=["enforce", "require_flag"])
def test_unevaluable_stays_exit_2_under_the_gate_and_recovers_with_a_real_mission(tmp_path, flags):
    repo = _build_repo(tmp_path, "repo", present_gate="enforce")
    _install(repo / "missions", "converged")

    refused = _gate(repo, repo / "missions", *flags, mission_id="no_such_mission")
    recovered = _gate(repo, repo / "missions", *flags)

    assert refused.returncode == EXIT_UNEVALUABLE, _describe(refused)
    assert refused.stdout.startswith("UNEVALUABLE:")
    assert recovered.returncode == EXIT_OK, _describe(recovered)
    assert _present_line(recovered) == _converged_line(2)


# ---------------------------------------------------------------------------
# Override refusal under the gate (--round, --mission-file)
# ---------------------------------------------------------------------------

_GATING = {
    "enforce": ({"present_gate": "enforce"}, []),
    "require_flag": ({}, ["--require-converged"]),
}


@pytest.mark.parametrize("gating", list(_GATING))
def test_gate_refuses_a_round_override_and_accepts_the_highest_round(tmp_path, gating):
    repo_kwargs, gate_flags = _GATING[gating]
    repo = _build_repo(tmp_path, "repo", **repo_kwargs)
    _install(repo / "missions", "converged")

    refused = _gate(repo, repo / "missions", *gate_flags, "--round", "1")
    highest = _gate(repo, repo / "missions", *gate_flags, "--round", "2")

    assert refused.returncode == EXIT_GATE_REFUSED, _describe(refused)
    assert _present_line(refused) == REFUSAL_LINE
    assert "PRESENT: CONVERGED" not in refused.stdout
    assert highest.returncode == EXIT_OK, _describe(highest)
    assert _present_line(highest) == _converged_line(2)


def test_report_posture_allows_a_round_override_and_still_prints_the_line(tmp_path):
    repo = _build_repo(tmp_path, "repo")
    _install(repo / "missions", "converged")

    result = _gate(repo, repo / "missions", "--round", "1")

    assert result.returncode == EXIT_OK, _describe(result)
    assert _present_line(result) == _not_ready_line(3, 1)  # round 1 alone is one clean round


@pytest.mark.parametrize("gating", list(_GATING))
def test_gate_refuses_a_mission_file_override_that_would_converge(tmp_path, gating):
    """The default mission file mandates a second judge that never reviewed, so the real verdict
    is NOT READY. A lenient mission file would make the same ledger converge: the override is the
    laundering route the gate must close."""
    repo_kwargs, gate_flags = _GATING[gating]
    repo = _build_repo(tmp_path, "repo", **repo_kwargs)
    default_file = _install(repo / "missions", "converged", extra_judges=("seo-architect",))
    lenient = tmp_path / "lenient.json"
    lenient.write_text(
        json.dumps(
            {
                "mission_id": MISSION_ID,
                "artifacts": [{"artifact_id": "spec-1"}],
                "dispatches": [],
                "rounds": [
                    {"round": 1, "mandated_judges": [JUDGE]},
                    {"round": 2, "mandated_judges": [JUDGE]},
                ],
            }
        ),
        encoding="utf-8",
    )

    refused = _gate(repo, repo / "missions", *gate_flags, "--mission-file", str(lenient))
    honest = _gate(repo, repo / "missions", *gate_flags)

    assert refused.returncode == EXIT_GATE_REFUSED, _describe(refused)
    assert _present_line(refused) == REFUSAL_LINE
    assert "PRESENT: CONVERGED" not in refused.stdout
    assert honest.returncode == EXIT_GATE_REFUSED, _describe(honest)
    assert _present_line(honest) == _not_ready_line(2, 2)  # the real, unlaundered verdict
    assert default_file.exists()


def test_report_posture_allows_a_mission_file_override(tmp_path):
    repo = _build_repo(tmp_path, "repo")
    _install(repo / "missions", "converged", extra_judges=("seo-architect",))
    lenient = tmp_path / "lenient.json"
    lenient.write_text(
        json.dumps(
            {
                "mission_id": MISSION_ID,
                "artifacts": [{"artifact_id": "spec-1"}],
                "dispatches": [],
                "rounds": [
                    {"round": 1, "mandated_judges": [JUDGE]},
                    {"round": 2, "mandated_judges": [JUDGE]},
                ],
            }
        ),
        encoding="utf-8",
    )

    result = _gate(repo, repo / "missions", "--mission-file", str(lenient))

    assert result.returncode == EXIT_OK, _describe(result)
    assert _present_line(result) == _converged_line(2)


@pytest.mark.parametrize("gating", list(_GATING))
def test_gate_refuses_an_identical_copy_at_another_path_but_takes_the_default_path(
    tmp_path, gating
):
    """Only the default path is honoured. A byte-identical copy elsewhere is still an override.
    Naming the default path explicitly (absolute, or through a `..` alias that resolves to it)
    is not an override."""
    repo_kwargs, gate_flags = _GATING[gating]
    repo = _build_repo(tmp_path, "repo", **repo_kwargs)
    missions = repo / "missions"
    default_file = _install(missions, "converged")
    copy = tmp_path / "copy.json"
    copy.write_bytes(default_file.read_bytes())
    (missions / "sub").mkdir()
    alias = missions / "sub" / ".." / default_file.name
    symlink = tmp_path / "link.json"
    symlink.symlink_to(default_file)

    refused = _gate(repo, missions, *gate_flags, "--mission-file", str(copy))
    explicit = _gate(repo, missions, *gate_flags, "--mission-file", str(default_file))
    aliased = _gate(repo, missions, *gate_flags, "--mission-file", str(alias))
    linked = _gate(repo, missions, *gate_flags, "--mission-file", str(symlink))

    assert refused.returncode == EXIT_GATE_REFUSED, _describe(refused)
    assert _present_line(refused) == REFUSAL_LINE
    for accepted in (explicit, aliased, linked):
        assert accepted.returncode == EXIT_OK, _describe(accepted)
        assert _present_line(accepted) == _converged_line(2)


def test_refused_override_writes_no_eval_log_line_and_a_plain_run_does(tmp_path):
    repo = _build_repo(tmp_path, "repo", present_gate="enforce")
    default_file = _install(repo / "missions", "converged")
    copy = tmp_path / "copy.json"
    copy.write_bytes(default_file.read_bytes())
    log = tmp_path / "eval_log.jsonl"

    refused = _gate(
        repo, repo / "missions", "--eval-log", str(log), "--mission-file", str(copy)
    )
    refused_text = log.read_text(encoding="utf-8") if log.exists() else ""
    plain = _gate(repo, repo / "missions", "--eval-log", str(log))

    assert refused.returncode == EXIT_GATE_REFUSED, _describe(refused)
    assert refused_text == ""
    assert plain.returncode == EXIT_OK, _describe(plain)
    assert len(log.read_text(encoding="utf-8").splitlines()) == 1


def test_round_override_for_a_mission_with_no_rows_is_unevaluable_not_a_refusal(tmp_path):
    repo = _build_repo(tmp_path, "repo", present_gate="enforce")
    _install(repo / "missions", "converged")

    result = _gate(repo, repo / "missions", "--round", "1", mission_id="no_such_mission")

    assert result.returncode == EXIT_UNEVALUABLE, _describe(result)
    assert result.stdout.startswith("UNEVALUABLE:")


def test_both_overrides_together_are_refused_with_the_single_refusal_line(tmp_path):
    repo = _build_repo(tmp_path, "repo", present_gate="enforce")
    default_file = _install(repo / "missions", "converged")
    copy = tmp_path / "copy.json"
    copy.write_bytes(default_file.read_bytes())

    result = _gate(repo, repo / "missions", "--round", "1", "--mission-file", str(copy))

    assert result.returncode == EXIT_GATE_REFUSED, _describe(result)
    assert _present_line(result) == REFUSAL_LINE


# ---------------------------------------------------------------------------
# --max-rounds is part of the gated inputs, and must be a positive number
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("gating", list(_GATING))
@pytest.mark.parametrize("value", ["1", "3", "5", "50"], ids=["one", "lower", "higher", "much_higher"])
def test_gate_refuses_a_max_rounds_override_that_would_make_an_acceptance_apply(
    tmp_path, gating, value
):
    """`--max-rounds 1` turns a CONTINUE round-1 result into a HALT, which is exactly what lets an
    operator acceptance apply. Under the gate any value other than the default is refused with
    the refusal line (exit 5); with the default (omitted, or spelled out) the honest verdict,
    NOT READY, stands."""
    repo_kwargs, gate_flags = _GATING[gating]
    repo = _build_repo(tmp_path, "repo", operator_kind="github_issues", **repo_kwargs)
    mission_file = _install(repo / "missions", "dirty")
    _set_presentation(
        mission_file, {"operator_acceptance": _acceptance(round=1, met_count_accepted=2)}
    )

    refused = _gate(repo, repo / "missions", *gate_flags, "--max-rounds", value)
    honest = _gate(repo, repo / "missions", *gate_flags)
    explicit_default = _gate(
        repo, repo / "missions", *gate_flags, "--max-rounds", str(exit_contract.DEFAULT_MAX_ROUNDS)
    )

    assert refused.returncode == EXIT_GATE_REFUSED, _describe(refused)
    assert _present_line(refused) == REFUSAL_LINE
    assert "OPERATOR-ACCEPTED" not in refused.stdout
    for default_run in (honest, explicit_default):
        assert default_run.returncode == EXIT_GATE_REFUSED, _describe(default_run)
        assert _present_line(default_run) == _not_ready_line(2, 1)


@pytest.mark.parametrize("gating", list(_GATING))
def test_gate_accepts_the_default_max_rounds_value_spelled_out(tmp_path, gating):
    repo_kwargs, gate_flags = _GATING[gating]
    repo = _build_repo(tmp_path, "repo", **repo_kwargs)
    _install(repo / "missions", "converged_cap")

    result = _gate(
        repo, repo / "missions", *gate_flags, "--max-rounds", str(exit_contract.DEFAULT_MAX_ROUNDS)
    )

    assert result.returncode == EXIT_OK, _describe(result)
    assert _present_line(result) == _converged_line(4)


def test_report_posture_allows_a_max_rounds_override(tmp_path):
    repo = _build_repo(tmp_path, "repo")
    _install(repo / "missions", "dirty")

    lower = _gate(repo, repo / "missions", "--max-rounds", "1")
    higher = _gate(repo, repo / "missions", "--max-rounds", "9")

    assert lower.returncode == EXIT_OK, _describe(lower)
    assert _present_line(lower) == _not_converged_line("max_rounds", 2)
    assert higher.returncode == EXIT_OK, _describe(higher)
    assert _present_line(higher) == _not_ready_line(2, 1)


@pytest.mark.parametrize("value", ["0", "-1", "-5"])
@pytest.mark.parametrize("gating", ["report", "enforce", "require_flag"])
def test_non_positive_max_rounds_is_a_usage_error_and_a_positive_value_recovers(
    tmp_path, gating, value
):
    repo_kwargs, gate_flags = _GATING.get(gating, ({}, []))
    repo = _build_repo(tmp_path, "repo", **repo_kwargs)
    _install(repo / "missions", "converged")

    failed = _gate(repo, repo / "missions", *gate_flags, "--max-rounds", value)
    recovered = _gate(repo, repo / "missions", *gate_flags, "--max-rounds", "4")

    assert failed.returncode == EXIT_UNEVALUABLE, _describe(failed)  # argparse usage error: 2
    assert "usage:" in failed.stderr
    assert "PRESENT:" not in failed.stdout
    assert "GTM convergence:" not in failed.stdout
    assert recovered.returncode == EXIT_OK, _describe(recovered)
    assert _present_line(recovered) == _converged_line(2)


# ---------------------------------------------------------------------------
# Operator acceptance
# ---------------------------------------------------------------------------


def _snowball_repo(tmp_path, *, operator_kind="github_issues", present_gate="enforce", name="repo"):
    repo = _build_repo(tmp_path, name, present_gate=present_gate, operator_kind=operator_kind)
    mission_file = _install(repo / "missions", "snowball")
    return repo, mission_file


@pytest.mark.parametrize("flags", [[], ["--require-converged"]], ids=["enforce", "require_flag"])
def test_valid_acceptance_renders_the_accepted_line_and_clears_the_gate(tmp_path, flags):
    repo, mission_file = _snowball_repo(tmp_path)
    plain = _gate(repo, repo / "missions", *flags)  # no acceptance yet: the gate holds
    _set_presentation(mission_file, {"operator_acceptance": _acceptance()})

    accepted = _gate(repo, repo / "missions", *flags)

    assert plain.returncode == EXIT_GATE_REFUSED, _describe(plain)
    assert _present_line(plain) == _not_converged_line("snowball", 2)
    assert accepted.returncode == EXIT_OK, _describe(accepted)
    assert _present_line(accepted) == _accepted_line("github_issues", "#7", 2, 2)


def test_valid_acceptance_also_covers_a_max_rounds_halt(tmp_path):
    """The ledger genuinely reaches the default cap of 4 (no `--max-rounds` override)."""
    repo = _build_repo(tmp_path, "repo", present_gate="enforce", operator_kind="github_issues")
    mission_file = _install(repo / "missions", "dirty4")
    _set_presentation(
        mission_file, {"operator_acceptance": _acceptance(round=4, met_count_accepted=2)}
    )

    result = _gate(repo, repo / "missions")

    assert "HALT (max_rounds)" in result.stdout, _describe(result)
    assert result.returncode == EXIT_OK, _describe(result)
    assert _present_line(result) == _accepted_line("github_issues", "#7", 4, 2)


def test_valid_acceptance_under_report_posture_still_renders_the_accepted_line(tmp_path):
    repo, mission_file = _snowball_repo(tmp_path, present_gate=_UNSET)
    _set_presentation(mission_file, {"operator_acceptance": _acceptance()})

    result = _gate(repo, repo / "missions")

    assert result.returncode == EXIT_OK, _describe(result)
    assert _present_line(result) == _accepted_line("github_issues", "#7", 2, 2)


_COMMENT_URL = f"https://github.com/{GITHUB_REPO}/issues/7#issuecomment-4242424242"

_INVALID_ACCEPTANCES = {
    "wrong_surface": _acceptance(surface="decisions_json"),
    "unknown_surface": _acceptance(surface="slack"),
    "card_id_without_hash": _acceptance(card_id="7"),
    "card_id_trailing_text": _acceptance(card_id="#7a"),
    "card_id_empty": _acceptance(card_id=""),
    "card_id_free_text": _acceptance(card_id="Q-7"),
    "answer_empty": _acceptance(answer_verbatim=""),
    "answer_missing": _acceptance(answer_verbatim=_UNSET),
    "answer_whitespace_only": _acceptance(answer_verbatim="  \n\t "),
    "stale_round_earlier": _acceptance(round=1),
    "stale_round_later": _acceptance(round=3),
    "stale_met_count_higher": _acceptance(met_count_accepted=3),
    "stale_met_count_lower": _acceptance(met_count_accepted=1),
    "recorded_by_director": _acceptance(recorded_by="marketing-director"),
    "recorded_by_operator": _acceptance(recorded_by="operator"),
    "recorded_by_missing": _acceptance(recorded_by=_UNSET),
    "source_free_text": _acceptance(answer_source="the operator said so in chat"),
    "source_empty": _acceptance(answer_source=""),
    "source_missing": _acceptance(answer_source=_UNSET),
    "source_comment_on_another_issue": _acceptance(
        answer_source=f"https://github.com/{GITHUB_REPO}/issues/8#issuecomment-4242424242"
    ),
    "source_comment_on_another_repo": _acceptance(
        answer_source="https://github.com/other-org/other-repo/issues/7#issuecomment-4242424242"
    ),
}


@pytest.mark.parametrize("name", list(_INVALID_ACCEPTANCES))
def test_invalid_acceptance_is_ignored_by_the_gate_and_a_valid_one_recovers(tmp_path, name):
    repo, mission_file = _snowball_repo(tmp_path)
    _set_presentation(mission_file, {"operator_acceptance": _INVALID_ACCEPTANCES[name]})

    rejected = _gate(repo, repo / "missions")
    _set_presentation(mission_file, {"operator_acceptance": _acceptance()})
    recovered = _gate(repo, repo / "missions")

    assert rejected.returncode == EXIT_GATE_REFUSED, _describe(rejected)
    assert _present_line(rejected) == _not_converged_line("snowball", 2)
    assert recovered.returncode == EXIT_OK, _describe(recovered)
    assert _present_line(recovered) == _accepted_line("github_issues", "#7", 2, 2)


def test_acceptance_that_is_not_an_object_is_ignored_without_crashing(tmp_path):
    repo, mission_file = _snowball_repo(tmp_path)
    _set_presentation(mission_file, {"operator_acceptance": "accepted"})

    rejected = _gate(repo, repo / "missions")

    assert rejected.returncode == EXIT_GATE_REFUSED, _describe(rejected)
    assert "Traceback" not in rejected.stderr
    assert _present_line(rejected) == _not_converged_line("snowball", 2)


def test_comment_url_on_the_same_issue_is_a_valid_answer_source(tmp_path):
    repo, mission_file = _snowball_repo(tmp_path)
    _set_presentation(mission_file, {"operator_acceptance": _acceptance(answer_source=_COMMENT_URL)})

    result = _gate(repo, repo / "missions")

    assert result.returncode == EXIT_OK, _describe(result)
    assert _present_line(result) == _accepted_line("github_issues", "#7", 2, 2)


@pytest.mark.parametrize(
    ("kind", "card_id", "valid"),
    [
        ("github_issues", "#12", True),
        ("github_issues", "12", False),
        ("github_issues", "dec-12", False),
        ("decisions_json", "#12", True),
        ("decisions_json", "12", False),
        ("decisions_json", "dec-12", False),
        ("decisions_markdown", "#12", True),
        ("decisions_markdown", "dec-12", True),
        ("decisions_markdown", "Q 3 of batch 2026-09", True),
        ("decisions_markdown", "", False),
    ],
)
def test_card_id_form_depends_on_the_repos_surface_kind(tmp_path, kind, card_id, valid):
    repo, mission_file = _snowball_repo(tmp_path, operator_kind=kind)
    _set_presentation(
        mission_file, {"operator_acceptance": _acceptance(surface=kind, card_id=card_id)}
    )

    result = _gate(repo, repo / "missions")

    if valid:
        assert result.returncode == EXIT_OK, _describe(result)
        assert _present_line(result) == _accepted_line(kind, card_id, 2, 2)
    else:
        assert result.returncode == EXIT_GATE_REFUSED, _describe(result)
        assert _present_line(result) == _not_converged_line("snowball", 2)


@pytest.mark.parametrize("kind", ["decisions_json", "decisions_markdown"])
def test_comment_url_answer_source_is_rejected_on_a_surface_with_no_github_issue(tmp_path, kind):
    """Only a github_issues card has a GitHub comment to point at; `resolution` still works."""
    repo, mission_file = _snowball_repo(tmp_path, operator_kind=kind)
    _set_presentation(
        mission_file,
        {"operator_acceptance": _acceptance(surface=kind, answer_source=_COMMENT_URL)},
    )

    rejected = _gate(repo, repo / "missions")
    _set_presentation(
        mission_file,
        {"operator_acceptance": _acceptance(surface=kind, answer_source="resolution")},
    )
    recovered = _gate(repo, repo / "missions")

    assert rejected.returncode == EXIT_GATE_REFUSED, _describe(rejected)
    assert _present_line(rejected) == _not_converged_line("snowball", 2)
    assert recovered.returncode == EXIT_OK, _describe(recovered)
    assert _present_line(recovered) == _accepted_line(kind, "#7", 2, 2)


def test_comment_url_answer_source_is_rejected_when_the_manifest_has_no_github_repo(tmp_path):
    repo = _build_repo(
        tmp_path, "repo", present_gate="enforce", operator_kind="github_issues", github_repo=None
    )
    mission_file = _install(repo / "missions", "snowball")
    _set_presentation(mission_file, {"operator_acceptance": _acceptance(answer_source=_COMMENT_URL)})

    rejected = _gate(repo, repo / "missions")
    _set_presentation(mission_file, {"operator_acceptance": _acceptance()})
    recovered = _gate(repo, repo / "missions")

    assert rejected.returncode == EXIT_GATE_REFUSED, _describe(rejected)
    assert _present_line(rejected) == _not_converged_line("snowball", 2)
    assert recovered.returncode == EXIT_OK, _describe(recovered)
    assert _present_line(recovered) == _accepted_line("github_issues", "#7", 2, 2)


@pytest.mark.parametrize("bad_round", [True, 1.0, "1"], ids=["bool", "float", "string"])
def test_round_in_an_acceptance_must_be_a_plain_integer(tmp_path, bad_round):
    """A round-1 HALT needs `--max-rounds 1`, which only the report posture allows, so this runs
    under report. `True` equals 1 in Python; it must still not count as round 1."""
    repo = _build_repo(tmp_path, "repo", operator_kind="github_issues")
    mission_file = _install(repo / "missions", "dirty")
    _set_presentation(
        mission_file, {"operator_acceptance": _acceptance(round=bad_round, met_count_accepted=2)}
    )

    rejected = _gate(repo, repo / "missions", "--max-rounds", "1")
    _set_presentation(
        mission_file, {"operator_acceptance": _acceptance(round=1, met_count_accepted=2)}
    )
    recovered = _gate(repo, repo / "missions", "--max-rounds", "1")

    assert _present_line(rejected) == _not_converged_line("max_rounds", 2)
    assert _present_line(recovered) == _accepted_line("github_issues", "#7", 1, 2)


def test_surface_must_match_the_ledger_repos_current_kind_not_just_any_kind(tmp_path):
    """The same acceptance is valid in a repo whose kind matches its surface and invalid in one
    whose kind differs, so the check reads the ledger repo's manifest."""
    matching, matching_file = _snowball_repo(tmp_path, operator_kind="decisions_json", name="a")
    other, other_file = _snowball_repo(tmp_path, operator_kind="github_issues", name="b")
    acceptance = _acceptance(surface="decisions_json", card_id="#7")
    _set_presentation(matching_file, {"operator_acceptance": acceptance})
    _set_presentation(other_file, {"operator_acceptance": acceptance})

    accepted = _gate(matching, matching / "missions")
    rejected = _gate(other, other / "missions")

    assert accepted.returncode == EXIT_OK, _describe(accepted)
    assert _present_line(accepted) == _accepted_line("decisions_json", "#7", 2, 2)
    assert rejected.returncode == EXIT_GATE_REFUSED, _describe(rejected)
    assert _present_line(rejected) == _not_converged_line("snowball", 2)


def test_acceptance_is_invalid_when_the_ledger_repo_names_no_operator_surface(tmp_path):
    repo, mission_file = _snowball_repo(tmp_path, operator_kind=None)
    _set_presentation(mission_file, {"operator_acceptance": _acceptance()})

    rejected = _gate(repo, repo / "missions")

    assert rejected.returncode == EXIT_GATE_REFUSED, _describe(rejected)
    assert _present_line(rejected) == _not_converged_line("snowball", 2)


def test_acceptance_cannot_redeem_a_continue_result(tmp_path):
    """Only a HALT can be accepted. A mission that still has rounds to run stays NOT READY."""
    repo = _build_repo(tmp_path, "repo", present_gate="enforce", operator_kind="github_issues")
    mission_file = _install(repo / "missions", "dirty")
    _set_presentation(
        mission_file, {"operator_acceptance": _acceptance(round=1, met_count_accepted=2)}
    )

    result = _gate(repo, repo / "missions")

    assert "CONTINUE:" in result.stdout, _describe(result)
    assert result.returncode == EXIT_GATE_REFUSED, _describe(result)
    assert _present_line(result) == _not_ready_line(2, 1)


def test_acceptance_does_not_change_a_converged_line(tmp_path):
    repo = _build_repo(tmp_path, "repo", present_gate="enforce", operator_kind="github_issues")
    mission_file = _install(repo / "missions", "converged")
    _set_presentation(
        mission_file, {"operator_acceptance": _acceptance(round=2, met_count_accepted=3)}
    )

    result = _gate(repo, repo / "missions")

    assert result.returncode == EXIT_OK, _describe(result)
    assert _present_line(result) == _converged_line(2)


# ---------------------------------------------------------------------------
# Resolver failures (exit 3): invalid posture, unreadable manifest
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("bad_value", "fragment"),
    [
        ("block", "UNREADABLE present_gate: block"),
        ("ENFORCE", "UNREADABLE present_gate: ENFORCE"),
        ("", "UNREADABLE present_gate"),
        (5, "UNREADABLE present_gate"),
    ],
    ids=["unknown_word", "wrong_case", "empty", "number"],
)
@pytest.mark.parametrize("flags", [[], ["--require-converged"]], ids=["no_flag", "require_flag"])
def test_invalid_present_gate_value_exits_3_and_a_valid_posture_recovers(
    tmp_path, bad_value, fragment, flags
):
    repo = _build_repo(tmp_path, "repo", present_gate=bad_value)
    _install(repo / "missions", "converged")

    failed = _gate(repo, repo / "missions", *flags)
    _manifest_path(repo).write_text(
        json.dumps(_manifest(present_gate="enforce")), encoding="utf-8"
    )
    recovered = _gate(repo, repo / "missions", *flags)

    assert failed.returncode == EXIT_RESOLVER_FAILURE, _describe(failed)
    assert fragment in failed.stderr
    assert "Traceback" not in failed.stderr
    assert "PRESENT:" not in failed.stdout
    assert "GTM convergence:" not in failed.stdout
    assert recovered.returncode == EXIT_OK, _describe(recovered)
    assert _present_line(recovered) == _converged_line(2)


@pytest.mark.parametrize("null_value", [None, "null"], ids=["json_null", "string_null"])
@pytest.mark.parametrize("flags", [[], ["--require-converged"]], ids=["no_flag", "require_flag"])
def test_null_present_gate_exits_3_instead_of_silently_meaning_report(tmp_path, null_value, flags):
    """`repo_manifest.py get` prints a JSON null and the string "null" identically, so neither may be
    read as an absent key (the lenient default): both exit 3 with an explicit cause. Omitting the key
    is the recovery and still means `report`."""
    repo = _build_repo(tmp_path, "repo", present_gate=null_value)
    _install(repo / "missions", "dirty")

    failed = _gate(repo, repo / "missions", *flags)
    assert failed.returncode == EXIT_RESOLVER_FAILURE, _describe(failed)
    assert failed.stderr.startswith("unreadable: UNREADABLE present_gate: null"), failed.stderr
    assert "omitting the key" in failed.stderr
    assert "PRESENT:" not in failed.stdout
    assert "GTM convergence:" not in failed.stdout

    _manifest_path(repo).write_text(json.dumps(_manifest()), encoding="utf-8")  # key omitted
    lenient = _gate(repo, repo / "missions")
    flagged = _gate(repo, repo / "missions", "--require-converged")
    assert lenient.returncode == EXIT_OK, _describe(lenient)
    assert _present_line(lenient) == _not_ready_line(2, 1)
    assert flagged.returncode == EXIT_GATE_REFUSED, _describe(flagged)  # the flag still gates


def test_null_present_gate_in_the_cwd_repo_exits_3_even_when_the_ledger_repo_is_fine(tmp_path):
    cwd_repo = _build_repo(tmp_path, "cwd_side", present_gate=None)
    ledger_repo = _build_repo(tmp_path, "ledger_side", present_gate="report")
    _install(ledger_repo / "missions", "converged")

    failed = _gate(cwd_repo, ledger_repo / "missions")
    assert failed.returncode == EXIT_RESOLVER_FAILURE, _describe(failed)
    assert failed.stderr.startswith("unreadable: UNREADABLE present_gate: null"), failed.stderr
    assert "PRESENT:" not in failed.stdout

    _manifest_path(cwd_repo).write_text(json.dumps(_manifest()), encoding="utf-8")
    recovered = _gate(cwd_repo, ledger_repo / "missions")
    assert recovered.returncode == EXIT_OK, _describe(recovered)
    assert _present_line(recovered) == _converged_line(2)


@pytest.mark.parametrize("flags", [[], ["--require-converged"]], ids=["no_flag", "require_flag"])
def test_unreadable_cwd_repo_manifest_exits_3_even_when_the_ledger_repo_is_fine(tmp_path, flags):
    cwd_repo = _build_repo(tmp_path, "cwd_side", present_gate="report")
    ledger_repo = _build_repo(tmp_path, "ledger_side", present_gate="report")
    _install(ledger_repo / "missions", "converged")
    _manifest_path(cwd_repo).write_text("{this is not json", encoding="utf-8")

    failed = _gate(cwd_repo, ledger_repo / "missions", *flags)
    _manifest_path(cwd_repo).write_text(
        json.dumps(_manifest(present_gate="report")), encoding="utf-8"
    )
    recovered = _gate(cwd_repo, ledger_repo / "missions", *flags)

    assert failed.returncode == EXIT_RESOLVER_FAILURE, _describe(failed)
    assert failed.stderr.startswith("unreadable"), failed.stderr
    assert "PRESENT:" not in failed.stdout
    assert recovered.returncode == EXIT_OK, _describe(recovered)
    assert _present_line(recovered) == _converged_line(2)


@pytest.mark.parametrize(
    "manifest_text", ["{this is not json", "[1, 2, 3]"], ids=["invalid_json", "not_an_object"]
)
@pytest.mark.parametrize("flags", [[], ["--require-converged"]], ids=["no_flag", "require_flag"])
def test_unreadable_ledger_repo_manifest_exits_3_never_falling_back_to_report(
    tmp_path, manifest_text, flags
):
    repo = _build_repo(tmp_path, "repo", present_gate="enforce")
    _install(repo / "missions", "dirty")
    _manifest_path(repo).write_text(manifest_text, encoding="utf-8")

    failed = _gate(repo, repo / "missions", *flags)
    _manifest_path(repo).write_text(
        json.dumps(_manifest(present_gate="enforce")), encoding="utf-8"
    )
    recovered = _gate(repo, repo / "missions", *flags)

    assert failed.returncode == EXIT_RESOLVER_FAILURE, _describe(failed)
    assert failed.stderr.startswith("unreadable"), failed.stderr
    assert "PRESENT:" not in failed.stdout
    assert "GTM convergence:" not in failed.stdout
    assert recovered.returncode == EXIT_GATE_REFUSED, _describe(recovered)  # enforce, NOT READY
    assert _present_line(recovered) == _not_ready_line(2, 1)


# ---------------------------------------------------------------------------
# Stricter posture when the cwd repo and the ledger repo differ
# ---------------------------------------------------------------------------

_LOCATION_KINDS = ("enforce", "report", "no_manifest", "not_a_repo")


def _make_location(tmp_path, name, kind):
    """A directory of the given kind: a repo whose manifest says enforce/report, a repo with no
    manifest, or a directory outside any repo."""
    if kind == "not_a_repo":
        return _loose_missions_dir(tmp_path, name)
    return _build_repo(
        tmp_path,
        name,
        manifest=kind != "no_manifest",
        present_gate=kind if kind in ("enforce", "report") else _UNSET,
    )


@pytest.mark.parametrize(
    ("cwd_kind", "ledger_kind"), list(itertools.product(_LOCATION_KINDS, _LOCATION_KINDS))
)
def test_stricter_of_cwd_repo_and_ledger_repo_posture_applies(tmp_path, cwd_kind, ledger_kind):
    """`enforce` beats `report`; a repo with no manifest and a directory outside any repo both
    count as `report`. A converged mission clears the gate in every combination."""
    cwd = _make_location(tmp_path, "cwd_side", cwd_kind)
    ledger_home = _make_location(tmp_path, "ledger_side", ledger_kind)
    missions = ledger_home if ledger_kind == "not_a_repo" else ledger_home / "missions"
    _install(missions, "dirty", mission_id="m_dirty")
    _install(missions, "converged", mission_id="m_clean")

    gated = _gate(cwd, missions, mission_id="m_dirty")
    cleared = _gate(cwd, missions, mission_id="m_clean")

    enforced = "enforce" in (cwd_kind, ledger_kind)
    assert gated.returncode == (EXIT_GATE_REFUSED if enforced else EXIT_OK), _describe(gated)
    assert _present_line(gated) == _not_ready_line(2, 1)
    assert cleared.returncode == EXIT_OK, _describe(cleared)
    assert _present_line(cleared) == _converged_line(2)


# ---------------------------------------------------------------------------
# An eval log must never be the mission file
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("how", ["flag_default_path", "flag_explicit_file", "flag_alias", "manifest_key"])
def test_eval_log_that_is_the_mission_file_exits_3_and_leaves_the_file_intact(tmp_path, how):
    """Appending an evaluation record to the mission JSON would corrupt it for every later
    reader. The run is refused before anything is written; an ordinary log path recovers."""
    repo = _build_repo(
        tmp_path,
        "repo",
        eval_log_path=f"missions/{MISSION_ID}.json" if how == "manifest_key" else None,
    )
    missions = repo / "missions"
    mission_file = _install(missions, "converged")
    (missions / "sub").mkdir()
    original = mission_file.read_bytes()
    other_file = tmp_path / "other_mission.json"
    other_file.write_bytes(original)

    if how == "flag_default_path":
        bad = ["--eval-log", str(mission_file)]
    elif how == "flag_explicit_file":
        bad = ["--mission-file", str(other_file), "--eval-log", str(other_file)]
    elif how == "flag_alias":
        bad = ["--eval-log", str(missions / "sub" / ".." / mission_file.name)]
    else:
        bad = []
    good_log = tmp_path / "eval_log.jsonl"

    failed = _gate(repo, missions, *bad)
    recovered = _gate(repo, missions, "--eval-log", str(good_log))

    assert failed.returncode == EXIT_RESOLVER_FAILURE, _describe(failed)
    assert failed.stderr.startswith("unreadable"), failed.stderr
    assert "PRESENT:" not in failed.stdout
    assert mission_file.read_bytes() == original
    assert other_file.read_bytes() == original
    assert recovered.returncode == EXIT_OK, _describe(recovered)
    assert _present_line(recovered) == _converged_line(2)
    assert len(good_log.read_text(encoding="utf-8").splitlines()) == 1
    assert mission_file.read_bytes() == original
