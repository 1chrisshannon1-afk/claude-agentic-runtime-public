#!/usr/bin/env python3
"""permissions_growth_report -- SessionStart: report growth of any settings `permissions.allow` list.

WHY: a "Yes, don't ask again" click is written to settings*.json by the client itself, never through
the Edit tool, so no PreToolUse write gate can see it. Over time those saved one-off approvals
accumulated (CSA 116, Product 94 on 2026-10-14). This hook diffs every watched allow list against a
committed baseline and prints ONE line when an allow list grew, naming the new entries.

WATCHED: ~/.claude/settings.json and, for the two product repos, .claude/settings.json and
.claude/settings.local.json (see WATCHED). Baseline: ~/.claude/knowledge/settings_allow_baseline.json
(per file: entry count + a short sha1 per entry; local files are gitignored so only hashes are stored,
never the entries). New entries are reported by their text (truncated), which is already in the
operator's own settings file.

BASELINE UPDATE: `python3 permissions_growth_report.py --update` rewrites the baseline from the
current files. Run it only after the operator approved the current lists (it is the explicit
"these are accepted" act); commit the result.

Ask beats allow: a saved allow can never bypass a `permissions.ask` gate; this report exists so the
saved allows are still visible and pruned. Fails open: any error -> exit 0, no output.
Honors CSA_DISABLE_HOOKS=1.
"""
import hashlib
import json
import os
import sys

HOME = os.path.expanduser('~')
BASELINE = os.path.join(HOME, '.claude', 'knowledge', 'settings_allow_baseline.json')
WATCHED = [
    ('runtime', os.path.join(HOME, '.claude', 'settings.json')),
    ('product', os.path.join(HOME, 'Desktop', 'Product', '.claude', 'settings.json')),
    ('product-local', os.path.join(HOME, 'Desktop', 'Product', '.claude', 'settings.local.json')),
    ('csa', os.path.join(HOME, 'Desktop', 'ExampleApp', '.claude', 'settings.json')),
    ('csa-local', os.path.join(HOME, 'Desktop', 'ExampleApp', '.claude', 'settings.local.json')),
]


def _h(entry):
    return hashlib.sha1(entry.encode('utf-8', 'replace')).hexdigest()[:10]


def current(watched=None):
    out = {}
    for name, path in (watched or WATCHED):
        try:
            allow = json.load(open(path)).get('permissions', {}).get('allow', [])
        except (OSError, ValueError):
            continue
        out[name] = {'entries': [a for a in allow if isinstance(a, str)]}
    return out


def snapshot(cur):
    return {n: {'count': len(v['entries']), 'hashes': sorted(_h(a) for a in v['entries'])} for n, v in cur.items()}


def new_entries(cur, base):
    """{name: [new entry text]} for entries absent from the baseline. A file with no baseline yet is skipped."""
    res = {}
    for n, v in cur.items():
        b = base.get(n)
        if not b:
            continue
        known = set(b.get('hashes', []))
        fresh = [a for a in v['entries'] if _h(a) not in known]
        if fresh:
            res[n] = fresh
    return res


def _brief(entry):
    """Verb only (`Bash(curl`), never the arguments: a saved allow string may embed a secret."""
    if ' ' in entry:
        return entry.split(' ', 1)[0][:40] + ' ...'
    return entry.split('(', 1)[0][:40] + '(...)'


def format_line(new):
    parts = []
    for n, entries in new.items():
        shown = '; '.join(_brief(e) for e in entries[:3])
        more = f' (+{len(entries) - 3} more)' if len(entries) > 3 else ''
        parts.append(f'{n}: {len(entries)} new [{shown}{more}]')
    return ('[permissions-growth] allow list grew since the approved baseline: ' + ' | '.join(parts)
            + '. Prune saved one-off approvals; ask rules still apply.')


def main(argv=None, baseline_path=None, watched=None):
    argv = sys.argv[1:] if argv is None else argv
    bp = baseline_path or BASELINE
    cur = current(watched)
    if '--update' in argv:
        os.makedirs(os.path.dirname(bp), exist_ok=True)
        with open(bp, 'w') as f:
            json.dump(snapshot(cur), f, indent=1, sort_keys=True)
            f.write('\n')
        print('baseline updated:', {n: len(v['entries']) for n, v in cur.items()})
        return 0
    if os.environ.get('CSA_DISABLE_HOOKS') == '1':
        return 0
    try:
        base = json.load(open(bp))
    except (OSError, ValueError):
        return 0
    new = new_entries(cur, base)
    if new:
        print(json.dumps({'systemMessage': format_line(new)}))
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except Exception:
        sys.exit(0)
