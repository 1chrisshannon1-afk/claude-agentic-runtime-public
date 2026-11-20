# Machine health: one cached reading of the Mac and the agents

`experimental` — one module, `live/lib/machine_health.py` (kept private: it needs files that carry the
external package's text, [runtime map](../runtime-map.md)), reads the
Mac's state and the agents' state, keeps the reading in one cache, and every reader shows that reading with its
age. Nothing else probes, and nothing it reads makes anything happen: it never changes a mode, kills a process,
switches an account or reconnects anything.

## What it reads

| Signal | From | ok / warn / red |
|---|---|---|
| power | `pmset -g batt` | ok on AC; warn on battery; red on battery at 15% or less. An "unplugged" or "plugged in" event, with its time, when the source changes |
| sleep/wake | `sysctl kern.boottime kern.sleeptime kern.waketime`, and `pmset -g log`'s last Sleep and Wake entries or its "Sleep/Wakes since boot:N" line (re-read only after a sleep or wake) | ok with the times, or "no sleep or wake since boot at <t>", or the count alone when the kernel marks do not fall between boot and now; unknown when the log holds neither |
| CPU | `top -l 2 -n 0 -s 1`, the second sample | warn at 85% busy, red at 95%; the load average shown beside it, never as the CPU figure |
| memory | `memory_pressure -Q` | warn below 25% free, red below 10% |
| disk | `df -k /System/Volumes/Data` | warn at 85% used, red at 92% |
| screen | `remote_control.screen_locked()` and `idle_seconds()` | ok; unknown when ioreg cannot be read |
| internet | a HEAD to `api.github.com`, `api.anthropic.com` and `oauth2.googleapis.com`, in parallel; any HTTP answer counts | red "internet down" when all three (or DNS for all three) fail; warn "<service> unreachable" for each one failing |
| clock | `sntp -t 2 time.apple.com` (this Mac's `sntp` rejects `-q`) | warn above 30 s of offset |
| gate and slots | the pre-push gate's wait records, per registered repo that configures them | warn when a holder is not running; unknown when no repo configures them |
| Claude | lane-state's `account_in_use()`, and the 5-hour and weekly room of that account; live sessions | red when signed out or a window is at 99% (where rc-auto switches); warn at 90%; unknown with no current reading |
| Codex | `codex-quota --json` (its windows; a reading over 6 h old is unknown) and the last `codex-available` result, with its age | red at 100% used or a limit Codex reports, or when the two newest results, from any caller, both failed 25 to 90 s apart (the newest under 15 minutes old): "last two codex-available runs failed … not an outage receipt". Never "down": that is `codex-available`'s own receipt. Warn when low, or for one failure or a local problem; ok with room or a fresh pass |
| Chrome | one `ps` call | ok when running, warn when not |
| Claude in Chrome | the last connection check rc-auto logged for the default folder | warn "not connected at <t>" for 0 browsers; unknown "<n> browser(s) seen at <t>; connection not confirmed" for 1 or more; unknown otherwise; never ok |
| Remote Control | `remote_control.off_sessions()` | warn when a session is off |
| subagent watch | each live session against one `ps` listing for `agent-watch <session id>` | ok, each session marked armed or not |

Each probe is cut off at 3 s (a killed command reads "killed after …", a stuck one "abandoned at the 3 s
deadline") and all run at once, so one slow probe delays none of the others. A probe that fails reads
`unknown` with the reason, and carries no value from an earlier reading. Two carries are kept on purpose, each
still an observation: the sleep/wake reading while the kernel's sleep and wake marks are unchanged (nothing slept or
woke since), and the last observed power source, the baseline for the next "unplugged" or "plugged in" event.
Claude in Chrome's age is the age of rc-auto's own check. Stdlib only; no command needs a macOS privacy grant.

## The cache

`~/.claude/state/machine-health/`: `current.json` (the last reading), `history.jsonl` (one short line per reading,
7 days kept), `refresh.lock`, and `codex-available.jsonl` (one line per `codex-available` run).

A reader asks for a reading no older than some age. A fresh enough cache is returned as is. Otherwise one caller
takes the lock, probes and writes the new reading atomically, so no reader ever sees half a file; the others wait
up to a few seconds and take that reading. If the lock cannot be had or the folder cannot be written, the previous
reading comes back marked stale, with the reason.

## Who reads it

- `machine-health show` prints every signal with its status and age (`--json` for the whole reading); it refreshes a
  reading older than a minute and always exits 0.
- `lane-state` prints a `MACHINE` strip above HEALTH, and the Lane Console shows the same strip. A reading older than
  3 minutes shows "stale since <time>"; a missing signal shows "no reading".
- The session-start hook adds one line when a signal is red, in any folder, and starts a background refresh when
  the reading is over a minute old, without waiting for it.
- rc-watch refreshes the reading at the end of each tick when it is over 2 minutes old, as a subprocess with a hard
  timeout. Nothing new is scheduled: no launchd job, no cron entry.
- battery-warn keeps its own `pmset` read and now says "Power restored" once when AC comes back after it warned.

Changes to the Lane Control Plane's own files (`lane-state`, the Console page, the session-start hook,
`codex-available`) are listed in Our changes, A5.13.
