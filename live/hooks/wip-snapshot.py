#!/usr/bin/env python3
# wip-snapshot: PostToolUse(Edit|Write|NotebookEdit|Bash) hook that backs up a worktree's uncommitted
# edits to a hidden ref, at most every 10 minutes per worktree. Approved 2026-10-29
# (~/.claude/decisions-ledger.md, "2026-10-29 — no-lost-work protections"), after a Mac shutdown lost
# ~25 minutes of uncommitted work.
#
# No launchd, no cron: it rides the tool calls a working session already makes. The work is in
# ~/.claude/lib/wip_snapshot.py; this hook only finds the worktree (the session's cwd, and for
# Edit/Write/NotebookEdit the edited file's), checks the interval stamp in its git dir and starts the
# snapshot in a detached background process, so a tool call never waits on it.
#
# Snapshots go to refs/wip/<lane-or-branch>/latest (+ the last 24 stamped refs). Never pushed; the
# real index, working tree, HEAD and branches are never touched. Restore: ~/.claude/bin/wip-restore.
#
# NEVER blocks and never prints: every path exits 0; failures are one line in
# ~/.claude/state/wip-snapshot/wip-snapshot.log.
#
# KNOBS: WIP_SNAPSHOT_OFF=1 disables (see the library for the rest).
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), 'lib'))


def main():
    try:
        import wip_snapshot
    except Exception:
        return 0
    try:
        payload = json.load(sys.stdin)
    except Exception:
        return 0
    if not isinstance(payload, dict):
        return 0
    paths = []
    cwd = payload.get('cwd')
    if isinstance(cwd, str) and os.path.isabs(cwd):
        paths.append(cwd)
    tool_input = payload.get('tool_input') or {}
    if isinstance(tool_input, dict):
        for field in ('file_path', 'notebook_path'):
            fp = tool_input.get(field)
            if isinstance(fp, str) and os.path.isabs(fp):
                paths.append(fp)
    seen = set()
    for path in paths:
        try:
            wt = wip_snapshot.resolve(path)
        except Exception:
            wt = None
        if not wt or wt[0] in seen:
            continue
        seen.add(wt[0])
        wip_snapshot.maybe(wt[0])
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except Exception:
        sys.exit(0)
