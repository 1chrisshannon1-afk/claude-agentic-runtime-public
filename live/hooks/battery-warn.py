#!/usr/bin/env python3
# battery-warn: tell every session when the Mac is on battery at 15% or less, and back its work up.
# Approved 2026-10-29 (~/.claude/decisions-ledger.md, "2026-10-29 — no-lost-work protections"),
# after a Mac shutdown lost ~25 minutes of uncommitted work.
#
# Wired to UserPromptSubmit and PostToolUse (every tool). Reads `pmset -g batt` (no privacy grant
# needed; ~10 ms). Quiet on AC power or above the threshold. When low, at most once every 5 minutes
# per session it:
#   - injects "Battery at N%: commit or WIP-snapshot your work now" (systemMessage + context), and
#   - starts a WIP snapshot of the session's worktree at once, ignoring the 10-minute interval
#     (~/.claude/lib/wip_snapshot.py; lane worktrees and registered main checkouts only).
# NEVER blocks: every path exits 0.
#
# POWER RESTORED (CAR-5, criterion 3f): on AC power, a low-battery stamp of this session younger than 6 hours makes
# it say "Power restored" once and remove the stamp, so the next run is quiet; an older stamp is removed silently
# (a session that warned yesterday hears nothing about it today). The stamp is battery-warn's own, so this keeps its
# own direct pmset read and never reads the machine-health cache.
#
# KNOBS
#   BATTERY_WARN_OFF=1                 disable
#   BATTERY_WARN_AT=<percent>          threshold (default 15)
#   BATTERY_WARN_PMSET_OUTPUT=<text>   use this instead of running pmset (tests)
#   BATTERY_WARN_STATE_DIR=<dir>       per-session stamps (tests; default ~/.claude/state/battery-warn)
import json
import os
import re
import subprocess
import sys
import time

INTERVAL = 300
RESTORED_WITHIN = 6 * 3600     # CAR-5: a stamp younger than this says "power restored" once on AC
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), 'lib'))


def reading():
    """(on_battery, percent) or None."""
    text = os.environ.get('BATTERY_WARN_PMSET_OUTPUT')
    if text is None:
        try:
            p = subprocess.run(['/usr/bin/pmset', '-g', 'batt'], stdout=subprocess.PIPE,
                               stderr=subprocess.DEVNULL, timeout=3)
            text = p.stdout.decode('utf-8', 'replace')
        except Exception:
            return None
    source = re.search(r"drawing from '([^']+)'", text)
    pct = re.search(r'(\d{1,3})%', text)
    if not source or not pct:
        return None
    return source.group(1) == 'Battery Power', int(pct.group(1))


def main():
    if os.environ.get('BATTERY_WARN_OFF') == '1':
        return 0
    try:
        payload = json.load(sys.stdin)
    except Exception:
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    r = reading()
    try:
        threshold = int(os.environ.get('BATTERY_WARN_AT', '15'))
    except ValueError:
        threshold = 15
    sid = re.sub(r'[^\w.-]', '_', str(payload.get('session_id') or 'unknown'))
    state = os.environ.get('BATTERY_WARN_STATE_DIR') or os.path.expanduser('~/.claude/state/battery-warn')
    stamp = os.path.join(state, sid + '.stamp')
    if r and not r[0]:
        return restored(stamp, payload)
    if not r or r[1] > threshold:
        return 0
    pct = r[1]
    try:
        if time.time() - os.path.getmtime(stamp) < INTERVAL:
            return 0
    except OSError:
        pass
    try:
        os.makedirs(state, exist_ok=True)
        with open(stamp, 'w') as fh:
            fh.write(str(int(time.time())))
    except OSError:
        pass        # a full disk or unwritable state dir must not swallow the warning itself

    started = None
    cwd = payload.get('cwd')
    if isinstance(cwd, str) and os.path.isabs(cwd):
        try:
            import wip_snapshot
            started = wip_snapshot.maybe(cwd, force=True)
        except Exception:
            started = None
    short = 'Battery at %d%%: commit or WIP-snapshot your work now' % pct
    context = short + '. The Mac is on battery and may shut down; uncommitted work is lost if it does.'
    if started:
        context += (' A WIP snapshot of %s was started now (refs/wip/...; check with '
                    '`~/.claude/bin/wip-restore %s --list`). It is a local backup only: commit what is ready.'
                    % (started, started))
    else:
        context += ' No automatic WIP snapshot covers this session\'s folder: commit what you can.'
    event = payload.get('hook_event_name') or 'PostToolUse'
    print(json.dumps({'systemMessage': short,
                      'hookSpecificOutput': {'hookEventName': event, 'additionalContext': context}}))
    return 0


def restored(stamp, payload):
    """On AC: this session's low-battery stamp, if any, is removed; when it was younger than RESTORED_WITHIN the
    session is told once that power is back. Exits 0 on every path."""
    try:
        age = time.time() - os.path.getmtime(stamp)
    except OSError:
        return 0
    try:
        os.unlink(stamp)
    except OSError:
        return 0                # not removed: stay quiet rather than repeat the message on every call
    if age >= RESTORED_WITHIN:
        return 0
    short = 'Power restored: the Mac is on AC power again'
    event = payload.get('hook_event_name') or 'PostToolUse'
    print(json.dumps({'systemMessage': short,
                      'hookSpecificOutput': {'hookEventName': event,
                                             'additionalContext': short + ' (the low-battery warning is over).'}}))
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except Exception:
        sys.exit(0)
