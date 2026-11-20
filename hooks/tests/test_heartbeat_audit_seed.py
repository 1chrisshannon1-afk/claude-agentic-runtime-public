"""A fresh install's single example job must keep the audit quiet.

The audit's expected set comes from the job list JSON
(`schedules/launchd_jobs.json`, via `scripts/launchd_jobs.py`'s loader). These
tests model the smallest possible list -- one example job, `unloaded` -- and
assert (a) no `jobs-file-invalid` finding and no finding about the example
label while it stays unloaded, and (b) the paired recovery twin: flipping it to
`loaded` (label still absent from launchctl) DOES fire `expected-but-unloaded`,
proving the check is live and it is the `unloaded` value keeping it quiet.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import heartbeat_audit as ha  # noqa: E402
from _jobs_fixture import write_jobs_file  # noqa: E402

_LABEL = "com.oversight.example.daily"


def _run_audit(tmp_path: Path, state: str, *, loaded_labels: set[str]) -> list[str]:
    """check() over an empty heartbeats dir, fed by the real _gather() loader path."""
    jobs = write_jobs_file(tmp_path / "launchd_jobs.json", [(_LABEL, state, "05:10 daily")])
    labels, cadences, states, error = ha._gather(
        str(jobs), str(tmp_path / "hb"), str(tmp_path / "logs"), str(tmp_path / "la")
    )[:4]
    return ha.check(
        labels,
        error,
        {},
        {},
        loaded_labels,
        table_cadences=cadences,
        table_expected_states=states,
    )


def test_unloaded_example_job_yields_no_finding_and_no_invalid_list(tmp_path):
    violations = _run_audit(tmp_path, "unloaded", loaded_labels=set())
    assert not any(_LABEL in line for line in violations)
    assert not any(line.startswith("jobs-file-invalid") for line in violations)


def test_recovery_twin_flipping_expected_state_to_loaded_fires_expected_but_unloaded(tmp_path):
    violations = _run_audit(tmp_path, "loaded", loaded_labels=set())
    hits = [line for line in violations if line.startswith("expected-but-unloaded")]
    assert len(hits) == 1
    assert _LABEL in hits[0]
