# Scratchpad mirror

Module: `hooks/scratchpad_mirror.py`. Tests: `hooks/tests/test_scratchpad_mirror.py` and
`hooks/tests/test_disk_janitor_mirror.sh` and `hooks/tests/test_disk_janitor_live_sessions.sh`.

## At a glance

When the hook copies a session's scratchpad to the durable mirror, when it copies it back, and what reaps it.

```mermaid
flowchart LR
    S["Stop, SubagentStop or PreCompact"] --> M["scratchpad_mirror.py mirror"]
    M --> F["find the scratchpad by session id"]
    F --> RS["rsync -a, never --delete,<br/>at most 200 MB by size tiers"]
    RS --> MR["the mirror folder .scratch_mirror"]
    B["SessionStart"] --> RE["scratchpad_mirror.py restore"]
    MR --> RE
    RE --> P["a missing or empty scratchpad<br/>is copied back"]
    J["scripts/disk_janitor.sh stage f"] -- "reaps old mirrors of sessions not live" --> MR
```

## Why
macOS clears `/private/tmp` on boot. On 2026-10-20 a restart emptied a session's
`/private/tmp/claude-501/<encoded-cwd>/<session-id>/scratchpad/` mid-task and the files were
recovered only by replaying tool calls from transcripts. This hook keeps a durable copy.

## Path resolution
The scratchpad is found by SESSION ID: `glob <tmp root>/*/<session-id>/scratchpad`. The session
id must match `^[0-9a-f-]{36}$` and the result must realpath under the tmp root. The folder name
is whatever the harness chose (it encodes the cwd it STARTED in: `/` and `.` both become `-`,
e.g. `/Users/x/.claude` -> `-Users-x--claude`, and long names are cut), so the payload `cwd`
(the CURRENT folder, wrong after a `cd` or in a worktree) is never trusted. The mirror uses the
matched folder name. A `tool_input.file_path` under the tmp root is a fallback only when the
payload has no valid session id (no `..` components, realpath under the tmp root).

Loss window: the mirror runs at Stop, SubagentStop and PreCompact only, so a reboot in the middle of a turn loses that turn's scratchpad writes (accepted trade, GH #nnnn).

## Modes
| Mode | Registered on | What it does |
|---|---|---|
| `mirror` | SubagentStop, Stop, PreCompact (timeout 30 s); no per-tool-call event is registered | `rsync -a --max-size=50m` (never `--delete`) to `~/.claude/.scratch_mirror/<folder>/<session-id>/scratchpad/`. Stop, SubagentStop and PreCompact always mirror; the 20 s per-session throttle applies only to an unregistered event, so a stray registration stays cheap. **Invariant: after any pass, the mirror holds at most 200 MB.** rsync never deletes, so each pass first counts the bytes already in the mirror that the pass would not overwrite (retained, e.g. files since removed from the source), then takes the first tier where retained + tier bytes <= 200 MB: all files <= 50 MB, then files <= 2 MB, then text-like files <= 2 MB (`*.md *.txt *.json *.jsonl *.csv *.py *.sh *.html *.yaml *.yml *.toml *.log`); if none fits it skips with one log line. Rotating file names therefore cannot grow the mirror without bound. A symlinked mirror root is not mirrored to at all. A failed rsync (other than 23/24) still writes the stamp, so retries and the log stay throttled. Excludes `.git`, `node_modules`, `__pycache__`, `.venv*` (any depth), `*.mp4`, `*.mov`; ordinary output folders such as `out/` are kept and bounded by the size caps. Silent. rsync exit 23/24 counts as success; a timeout still writes the stamp. |
| `restore` | SessionStart (timeout 15 s) | If this session's scratchpad is missing or empty and a mirror exists, copies it back and prints one line. Only when the SessionStart `source` is `startup`/`resume` (or absent); on `clear`/`compact` only if the scratchpad dir is newer than the last mirror stamp, so a deliberately emptied pad is not resurrected. Never overwrites a non-empty scratchpad. Prints one extra line when no OTHER session dir exists under the tmp root (a reboot signature) and other mirrored sessions exist. Folder names in output are stripped of non-printable characters. |
| `status` | manual | Lists mirrored sessions: files, size, last mirror time. |
| `prune --days N [--apply]` | manual | Dry-run by default (14 days). |

Test seams: `CLAUDE_SCRATCH_TMP_ROOT`, `CLAUDE_SCRATCH_MIRROR_ROOT`, `CLAUDE_SCRATCH_SKIP_TMUTIL`,
and `CLAUDE_SCRATCHPAD_DIR` (test seam only; the harness never sets it).

A relocated mirror root (`CLAUDE_SCRATCH_MIRROR_ROOT`) must be a real directory: if the root is a symlink, hardening is skipped entirely. The Time Machine marker is re-verified daily; `mirror.log` is opened with `O_NOFOLLOW`.

## Fail-open rule
Any exception, missing `rsync`, bad JSON or other non-zero rsync exit: no stdout, exit 0, at
most one line in `~/.claude/.scratch_mirror/mirror.log`. `CSA_DISABLE_HOOKS=1` is honoured by the
settings.json command prefix. The module emits no deny.

## Cost (measured 2026-10-20)
- Throttled skip: ~30 ms.
- First mirror of 5 files / 19.5 MB: ~90 ms; steady re-mirror of the same: ~36 ms.
- First mirror of 3,005 small files: ~620 ms; steady re-mirror of 3,005 files: ~290 ms.
- One pass walks the source once: the 2 MB and text-only tiers are filtered from the single listing, not re-walked. The destination is walked before rsync and again by the permission pass, which must see what rsync wrote. Passes run only at Stop, SubagentStop and PreCompact, so there is no per-tool-call cost.
- Cost scales with file count (rsync stat walk plus the size walk). Mirroring only at turn end, subagent stop and compaction bounds how often it runs, the recomputed 200 MB cap (full, then <= 2 MB, then text-only tiers; a repo-shaped pad of 23k files / 844 MB under 2 MB each is reduced to text-like files or skipped) bounds the copy, and rsync calls time out at 25 s
  (restore 10 s), below the 30 s / 15 s hook timeouts.

## Data handling
The mirror copies whatever the scratchpad held, which can include PHI or secrets a task wrote
there. It lives only on this machine under `~/.claude/.scratch_mirror/`; every folder is mode
0700 and files 0600 (files with the owner-exec bit come back 0700, so scripts stay runnable; group/other bits are always dropped). Modes are enforced on every run, including for a root created earlier; symlinks are never chmod'ed (their targets may be outside the mirror). The root is excluded from Time Machine on every run if `tmutil isexcluded` says otherwise (success cached in `.tm_excluded`); `mirror.log` is 0600. Retention is the janitor (below).

## Retention
`scripts/disk_janitor.sh` stage (f) `scratch-mirror` reaps `<root>/<folder>/<session-id>/` dirs (UUID-named, containing `scratchpad/` or `.last_mirror`; the root must resolve to exactly `$CLAUDE_DIR/.scratch_mirror`; a symlinked or look-alike root refuses the whole stage)
whose newest file (stamp included) is older than `--session-age-days` (same threshold as dead
scratchpads) AND whose session id has no live pid in `~/.claude/sessions/<pid>.json` (GH #nnnn: a live
session's mirror is never reaped; a missing, unreadable or unparseable registry, or an absent `python3`, makes the stage delete nothing and log why;
a readable empty registry means no live sessions). Dry run by default; fail-closed (a `find` failure or a symlink skips). Skip with
`--skip-scratch-mirror`; root override `SCRATCH_MIRROR_ROOT`. Stage (a) (`/private/tmp/claude-<uid>/<project>/<dir>`) uses the same live-session rule for UUID dirs and also reaps stale non-UUID agent work dirs, only when nothing inside was modified within the age, no process cwd/argv names them and no process has a file open inside (a failed, timed-out or empty `lsof` snapshot keeps them and logs `skip-open-files-unknown`). Dirs with recent contents are not logged per dir; each run logs one `skip-recent-inside-count`. The scheduled plist flags are
UNCHANGED; the job row in `~/.claude/knowledge/oversight_install.md` (seeded from `templates/knowledge/`) was edited to say its `--apply` now
includes stage (f), so a re-arm decision accounts for it (the job is loaded: launchd `com.oversight.diskjanitor` runs daily at 04:10). `prune` is the manual twin.

## Open questions
- UNVERIFIED: whether the harness creates the tmp root before SessionStart hooks run (affects the reboot notice, which keys on 'no other session dirs').
- UNVERIFIED: whether `claude --resume` keeps the original session id (and thus finds its
mirror). If it mints a new id, recover manually (below).

## Recovering another session's files after a reboot
1. `python3 ~/.claude/hooks/scratchpad_mirror.py status` to find the session.
2. Copy from `~/.claude/.scratch_mirror/<folder>/<session-id>/scratchpad/`.
