"""Builds a launchd job-list JSON fixture for the heartbeat-audit tests.

The audit reads its EXPECTED job set from `schedules/launchd_jobs.json` through
`scripts/launchd_jobs.py`'s loader, so audit tests feed it a minimal but fully
valid list instead of a markdown table.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Sequence, Tuple

JobRow = Tuple[str, str, str]  # (label, expected_state, cadence-text)


def write_jobs_file(path: Path, rows: Sequence[JobRow]) -> Path:
    """Write a valid job list holding one audited job per (label, state, cadence) row."""
    jobs = []
    for label, state, cadence in rows:
        jobs.append(
            {
                "label": label,
                "expected_state": state,
                "heartbeat_audited": True,
                "cadence": cadence,
                "schedule": {"calendar": [{"Hour": 5, "Minute": 10}]},
                "command": {
                    "interpreter": "/bin/bash",
                    "script": "/bin/true",
                    "args": [],
                    "launch": "direct",
                },
            }
        )
    path.write_text(
        json.dumps({"schema_version": 1, "defaults": {"env": {}}, "jobs": jobs}),
        encoding="utf-8",
    )
    return path


DAILY_AND_STEWARD: Sequence[JobRow] = (
    ("com.oversight.csa.daily", "loaded", "05:10 daily"),
    ("com.oversight.csa.steward", "loaded", "06:10 Tue,Fri"),
)
