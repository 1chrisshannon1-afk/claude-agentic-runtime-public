"""CAR-5 criterion 3f: battery-warn keeps its own direct pmset read and says "power restored" once, keyed on its own
low-battery stamp."""
import json
import os
import subprocess
import sys
import time

HOOK = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "hooks", "battery-warn.py")
LOW = "Now drawing from 'Battery Power'\n -InternalBattery-0 (id=1)\t9%; discharging; 0:20 remaining\n"
AC = "Now drawing from 'AC Power'\n -InternalBattery-0 (id=1)\t60%; charging; 1:00 remaining\n"


def hook(tmp_path, pmset):
    env = dict(os.environ, BATTERY_WARN_PMSET_OUTPUT=pmset, BATTERY_WARN_STATE_DIR=str(tmp_path / "state"),
               HOME=str(tmp_path / "home"), BATTERY_WARN_AT="15")
    env.pop("BATTERY_WARN_OFF", None)
    p = subprocess.run([sys.executable, HOOK], input=json.dumps({"session_id": "s1", "hook_event_name": "PostToolUse"}),
                       capture_output=True, text=True, env=env, timeout=30)
    assert p.returncode == 0
    return p.stdout.strip()


def test_warn_then_restored_once(tmp_path):
    out = hook(tmp_path, LOW)
    assert "Battery at 9%" in json.loads(out)["systemMessage"]
    stamp = tmp_path / "state" / "s1.stamp"
    assert stamp.exists()
    out = hook(tmp_path, AC)
    assert json.loads(out)["systemMessage"].startswith("Power restored")
    assert not stamp.exists()
    assert hook(tmp_path, AC) == ""                   # once only


def test_an_old_stamp_is_removed_silently(tmp_path):
    hook(tmp_path, LOW)
    stamp = tmp_path / "state" / "s1.stamp"
    old = time.time() - 6 * 3600 - 5
    os.utime(stamp, (old, old))
    assert hook(tmp_path, AC) == ""
    assert not stamp.exists()


def test_on_ac_with_no_stamp_is_quiet(tmp_path):
    assert hook(tmp_path, AC) == ""
    assert not (tmp_path / "state").exists()
