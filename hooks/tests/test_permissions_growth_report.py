"""Tests for permissions_growth_report: growth is reported by entry text, shrink/unchanged is silent, errors fail open."""
import io
import json
import os
import sys
import contextlib

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
import permissions_growth_report as pgr  # noqa: E402


def _write(path, allow):
    with open(path, 'w') as f:
        json.dump({'permissions': {'allow': allow}}, f)


def _run(argv, bp, watched):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = pgr.main(argv, baseline_path=bp, watched=watched)
    return rc, buf.getvalue()


def test_growth_is_reported_with_new_entry_text(tmp_path):
    f = tmp_path / 's.json'
    _write(f, ['Bash(ls:*)'])
    bp = str(tmp_path / 'base.json')
    w = [('x', str(f))]
    _run(['--update'], bp, w)
    _write(f, ['Bash(ls:*)', 'Bash(git push --force origin main)'])
    rc, out = _run([], bp, w)
    assert rc == 0
    msg = json.loads(out)['systemMessage']
    assert 'x: 1 new' in msg and 'Bash(git' in msg
    assert 'force' not in msg  # arguments are never echoed: an allow string may embed a secret


def test_unchanged_and_shrunk_lists_are_silent(tmp_path):
    f = tmp_path / 's.json'
    _write(f, ['a', 'b'])
    bp = str(tmp_path / 'base.json')
    w = [('x', str(f))]
    _run(['--update'], bp, w)
    assert _run([], bp, w)[1] == ''
    _write(f, ['a'])
    assert _run([], bp, w)[1] == ''


def test_missing_baseline_or_file_fails_open(tmp_path):
    w = [('x', str(tmp_path / 'nope.json'))]
    assert _run([], str(tmp_path / 'nobase.json'), w) == (0, '')
    f = tmp_path / 'bad.json'
    f.write_text('{not json')
    assert _run([], str(tmp_path / 'nobase.json'), [('y', str(f))]) == (0, '')


def test_file_without_baseline_entry_is_skipped_until_update(tmp_path):
    f = tmp_path / 's.json'
    _write(f, ['a'])
    bp = tmp_path / 'base.json'
    bp.write_text('{}')
    assert _run([], str(bp), [('x', str(f))])[1] == ''


def test_disable_env_is_silent(tmp_path, monkeypatch):
    f = tmp_path / 's.json'
    _write(f, ['a'])
    bp = str(tmp_path / 'base.json')
    w = [('x', str(f))]
    _run(['--update'], bp, w)
    _write(f, ['a', 'b'])
    monkeypatch.setenv('CSA_DISABLE_HOOKS', '1')
    assert _run([], bp, w)[1] == ''
