"""enforcement_doctor.sh reports the reviewer-identity mode, dates and operator pause (OtherApp #nnnn)."""

from __future__ import annotations

import os
import re
import subprocess
import time
from pathlib import Path

import _identity_fixtures as fx

HOOKS = Path(__file__).resolve().parents[1]
DOCTOR = HOOKS.parent / "scripts" / "enforcement_doctor.sh"


def _run(home: Path) -> str:
    env = {"PATH": os.environ.get("PATH", ""), "HOME": str(home)}
    res = subprocess.run(["bash", str(DOCTOR)], capture_output=True, text=True, env=env, timeout=60)
    assert res.returncode == 0, res.stderr
    return res.stdout


def _home(tmp_path: Path) -> Path:
    hooks = tmp_path / ".claude" / "hooks"
    hooks.mkdir(parents=True)
    text = (HOOKS / "reviewer_identity.py").read_text(encoding="utf-8")
    # Hermetic against the activation commit: a pause only counts before PAUSE_HARD_STOP.
    text = re.sub(r"(?m)^PAUSE_HARD_STOP: str \| None = .*$", 'PAUSE_HARD_STOP: str | None = "2999-01-01T00:00:00Z"', text)
    (hooks / "reviewer_identity.py").write_text(text, encoding="utf-8")
    return tmp_path


def test_reports_mode_and_dates(tmp_path):
    out = _run(_home(tmp_path))
    assert "[ reviewer identity" in out
    assert "mode now : " in out
    assert "ENFORCE_FROM=" in out


def test_reports_an_active_operator_pause(tmp_path):
    home = _home(tmp_path)
    state = home / ".claude" / ".review_state"
    state.mkdir(parents=True)
    (state / "identity_verify_pause").write_text(fx.iso(time.time() + 3600) + "\n")
    assert "PAUSE ACTIVE until" in _run(home)


def test_reports_no_pause_when_the_file_is_absent(tmp_path):
    assert "pause    : not active (absent)" in _run(_home(tmp_path))


def test_missing_module_is_reported_not_hidden(tmp_path):
    (tmp_path / ".claude" / "hooks").mkdir(parents=True)
    assert "reviewer_identity.py not installed" in _run(tmp_path)
