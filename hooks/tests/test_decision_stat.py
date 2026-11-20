"""Tests for scripts/decision_stat.py (OtherApp #nnnn, lane local-land plan Phase 5: decision log and stats).

Runs the real, tracked script as a subprocess with HOME pointed at a temp dir, so the suite never reads or writes
the real ~/.claude/decisions.md or ~/.claude/state. The spec asserted here is the plan's Phase 5 text and
knowledge/decision_log.md: three event kinds in a five-column TSV, a quiet no-op when ~/.claude/state is missing,
settled share = use / (use + escalate), overturn rate = override / use, and a 25-entry / 20 KB log budget.
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

REAL_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "decision_stat.py"
HEADER = "ts\tevent\tentry\trepo\tissue"


def _load(monkeypatch: pytest.MonkeyPatch, stats_dir: Path):
    """The script as a module, for fault injection a subprocess cannot reach."""
    monkeypatch.setenv("DECISION_STATS_DIR", str(stats_dir))
    spec = importlib.util.spec_from_file_location("decision_stat_under_test", REAL_SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run(home: Path, *args: str, stats_dir: Path | None = None) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if k != "DECISION_STATS_DIR"}
    env["HOME"] = str(home)
    if stats_dir is not None:
        env["DECISION_STATS_DIR"] = str(stats_dir)
    return subprocess.run(
        [sys.executable, str(REAL_SCRIPT), *args],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )


def _rows(stats_dir: Path) -> list[list[str]]:
    return [line.split("\t") for line in (stats_dir / "events.tsv").read_text().splitlines()]


def test_each_event_appends_one_five_column_row_under_a_single_header(tmp_path: Path) -> None:
    stats = tmp_path / "stats"
    assert _run(tmp_path, "escalate", "101", "--repo", "Org/repo", stats_dir=stats).returncode == 0
    assert (
        _run(tmp_path, "use", "D-001", "102", "--repo", "Org/other", stats_dir=stats).returncode
        == 0
    )
    assert (
        _run(tmp_path, "override", "D-001", "103", "--repo", "Org/repo", stats_dir=stats).returncode
        == 0
    )
    rows = _rows(stats)
    assert "\t".join(rows[0]) == HEADER
    assert [r[1:] for r in rows[1:]] == [
        ["escalate", "-", "Org/repo", "101"],
        ["use", "D-001", "Org/other", "102"],
        ["override", "D-001", "Org/repo", "103"],
    ]
    for r in rows[1:]:
        assert len(r[0]) == 20 and r[0].endswith("Z"), r[0]


def test_a_write_is_a_quiet_no_op_when_the_runtime_state_dir_is_missing(tmp_path: Path) -> None:
    """The CI case: no DECISION_STATS_DIR and no ~/.claude/state -> exit 0, no output, nothing created."""
    result = _run(tmp_path, "escalate", "7")
    assert (result.returncode, result.stdout, result.stderr) == (0, "", "")
    assert not (tmp_path / ".claude").exists()


def test_a_write_lands_under_the_runtime_state_dir_when_it_exists(tmp_path: Path) -> None:
    (tmp_path / ".claude" / "state").mkdir(parents=True)
    assert _run(tmp_path, "escalate", "7").returncode == 0
    events = tmp_path / ".claude" / "state" / "decisions-stats" / "events.tsv"
    assert events.read_text().splitlines()[1].split("\t")[1:] == ["escalate", "-", "", "7"]


def test_bad_arguments_are_usage_errors_and_write_nothing(tmp_path: Path) -> None:
    stats = tmp_path / "stats"
    for args in (
        ("use", "D-1", "5", "--repo", "Org/repo"),
        ("use", "decision", "5", "--repo", "Org/repo"),
        ("use", "D-001", "5"),
        ("override", "D-001", "5"),
        ("escalate", "0"),
        ("escalate", "-3"),
        ("escalate", "05"),
        ("escalate", "\uff15"),
        ("escalate", "1\uff15"),
        ("escalate", "5\n"),
        ("use", "D-001\n", "5", "--repo", "Org/repo"),
        ("override", "D-001", "x", "--repo", "Org/repo"),
        ("escalate", "5", "--repo", "not-a-repo"),
        ("escalate", "5", "--repo", "Org/repo\n"),
        ("escalate", "5", "--repo", "\u00f6rg/repo"),
        ("report", "--since", "2026-13-40"),
        ("report", "--since", "2026-1-5"),
    ):
        result = _run(tmp_path, *args, stats_dir=stats)
        assert result.returncode == 2, (args, result.stderr)
    assert not stats.exists()


def test_an_unwritable_state_path_exits_1_without_leaking_the_path(tmp_path: Path) -> None:
    blocker = tmp_path / "is_a_file"
    blocker.write_text("")
    result = _run(tmp_path, "escalate", "5", stats_dir=blocker / "stats")
    assert result.returncode == 1
    assert "could not record escalate" in result.stderr
    assert str(tmp_path) not in result.stderr


def test_report_computes_settled_share_overturn_rate_and_per_entry_counts(tmp_path: Path) -> None:
    stats = tmp_path / "stats"
    stats.mkdir()
    (stats / "events.tsv").write_text(
        HEADER + "\n"
        "2026-10-01T00:00:00Z\tescalate\t-\t\t1\n"
        "2026-10-02T00:00:00Z\tuse\tD-001\tOrg/repo\t2\n"
        "2026-10-03T00:00:00Z\tuse\tD-001\tOrg/repo\t3\n"
        "2026-10-04T00:00:00Z\tuse\tD-002\tOrg/repo\t4\n"
        "2026-10-05T00:00:00Z\toverride\tD-001\tOrg/repo\t3\n"
        "not a row\n"
        "2026-10-06T00:00:00Z\tvote\tD-001\tOrg/repo\t9\n"
        "2026-10-06T00:00:00Z\tuse\tD-001\tOrg/repo\tNaN\n"
        "2026-10-06T00:00:00Z\tuse\tD-001\tOrg/repo\t1\u0665\n"
        "2026-10-06T00:00:00Z\tuse\tD-001\t\t9\n"
        "2026-10-06T00:00:00Z\tescalate\tD-001\tOrg/repo\t9\n"
        "2026-10-06\tuse\tD-001\tOrg/repo\t9\n"
        "2026-10-06T00:00:00Z\tuse\tD-1\tOrg/repo\t9\n"
    )
    with (stats / "events.tsv").open("ab") as fh:
        fh.write(b"2026-10-06T00:00:00Z\tuse\tD-001\tOrg/repo\t9\xff\n")
    report = json.loads(_run(tmp_path, "report", "--json", stats_dir=stats).stdout)
    assert (report["escalate"], report["use"], report["override"]) == (1, 3, 1)
    assert report["settled_share"] == 0.75
    assert report["overturn_rate"] == 0.333
    assert report["per_entry"] == {
        "D-001": {"use": 2, "override": 1},
        "D-002": {"use": 1, "override": 0},
    }
    assert report["malformed_rows"] == 9
    assert [(u["entry"], u["repo"], u["issue"]) for u in report["uses"]] == [
        ("D-001", "Org/repo", 2),
        ("D-001", "Org/repo", 3),
        ("D-002", "Org/repo", 4),
    ]
    assert report["uses"][0]["ts"] == "2026-10-02T00:00:00Z"

    text = _run(tmp_path, "report", stats_dir=stats).stdout
    assert "  D-001: 2 use, 1 override\n" in text
    assert "  D-002: 1 use, 0 override\n" in text
    assert "skipped 9 malformed row(s)" in text

    since = json.loads(
        _run(tmp_path, "report", "--json", "--since", "2026-10-04", stats_dir=stats).stdout
    )
    assert (since["escalate"], since["use"], since["override"]) == (0, 1, 1)


def test_report_with_no_events_has_no_rates(tmp_path: Path) -> None:
    report = json.loads(_run(tmp_path, "report", "--json", stats_dir=tmp_path / "none").stdout)
    assert report["settled_share"] is None and report["overturn_rate"] is None
    text = _run(tmp_path, "report", stats_dir=tmp_path / "none").stdout
    assert "settled without the operator: n/a" in text
    assert "decision log: not created yet" in text


def test_report_flags_a_log_over_25_entries_or_20_kb(tmp_path: Path) -> None:
    log = tmp_path / ".claude" / "decisions.md"
    log.parent.mkdir()
    log.write_text(
        "# Decision log\n"
        + "".join(f"## D-{i:03d} kind {i}\n\nIntent: x\n\n" for i in range(1, 26))
    )
    within = json.loads(_run(tmp_path, "report", "--json", stats_dir=tmp_path / "s").stdout)["log"]
    assert (within["entries"], within["over_budget"]) == (25, False)

    log.write_text(log.read_text() + "## D-026 one more\n")
    over = json.loads(_run(tmp_path, "report", "--json", stats_dir=tmp_path / "s").stdout)["log"]
    assert (over["entries"], over["over_budget"]) == (26, True)
    assert "OVER BUDGET" in _run(tmp_path, "report", stats_dir=tmp_path / "s").stdout

    head = "## D-001 big\n"
    log.write_text(head + "x" * (20 * 1024 - len(head)))
    edge = json.loads(_run(tmp_path, "report", "--json", stats_dir=tmp_path / "s").stdout)["log"]
    assert (edge["bytes"], edge["over_budget"]) == (20480, False)

    log.write_text(head + "x" * (20 * 1024 - len(head) + 1))
    big = json.loads(_run(tmp_path, "report", "--json", stats_dir=tmp_path / "s").stdout)["log"]
    assert (big["entries"], big["bytes"], big["over_budget"]) == (1, 20481, True)


def test_concurrent_writers_produce_one_header_and_every_row(tmp_path: Path) -> None:
    stats = tmp_path / "stats"
    with ThreadPoolExecutor(max_workers=12) as pool:
        results = list(
            pool.map(lambda n: _run(tmp_path, "escalate", str(n), stats_dir=stats), range(1, 25))
        )
    assert all(r.returncode == 0 for r in results)
    rows = _rows(stats)
    assert sum("\t".join(r) == HEADER for r in rows) == 1 and "\t".join(rows[0]) == HEADER
    assert sorted(int(r[4]) for r in rows[1:]) == list(range(1, 25))


def test_losing_the_header_race_appends_after_the_winner_and_leaves_no_temp_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Deterministic form of the race: the file appears between the exists() check and the link."""
    stats = tmp_path / "stats"
    stats.mkdir()
    events = stats / "events.tsv"
    events.write_text(HEADER + "\n2026-10-01T00:00:00Z\tescalate\t-\t\t1\n")
    mod = _load(monkeypatch, stats)
    real_exists = Path.exists
    monkeypatch.setattr(
        Path, "exists", lambda self, **kw: False if self == events else real_exists(self, **kw)
    )
    assert mod.record("escalate", "-", 2) is True
    assert sorted(p.name for p in stats.iterdir()) == ["events.tsv"]
    rows = _rows(stats)
    assert "\t".join(rows[0]) == HEADER and sum("\t".join(r) == HEADER for r in rows) == 1
    assert [r[4] for r in rows[1:]] == ["1", "2"]


@pytest.mark.parametrize("failure", ["raises", "short"])
def test_a_failed_header_write_publishes_nothing_and_a_retry_succeeds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture, failure: str
) -> None:
    stats = tmp_path / "stats"
    mod = _load(monkeypatch, stats)
    real_write = os.write
    header = (HEADER + "\n").encode()

    def flaky_write(fd: int, data: bytes) -> int:
        if data == header:
            if failure == "raises":
                raise OSError(28, "No space left on device")
            return 0
        return real_write(fd, data)

    monkeypatch.setattr(mod.os, "write", flaky_write)
    assert mod.record("escalate", "-", 5) is False
    assert "could not record escalate" in capsys.readouterr().err
    assert list(stats.iterdir()) == []

    monkeypatch.setattr(mod.os, "write", real_write)
    assert mod.record("escalate", "-", 6) is True
    assert sorted(p.name for p in stats.iterdir()) == ["events.tsv"]
    assert [r[1:] for r in _rows(stats)[1:]] == [["escalate", "-", "", "6"]]
