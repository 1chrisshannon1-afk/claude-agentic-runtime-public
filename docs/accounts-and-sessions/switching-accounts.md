# Switching accounts

[Back to the guide](README.md)

> **What this page describes, and what it cites.** It describes the switch as the code does it after the
> KEY-8583 fix, which reached this repository's `live/` later: the Chrome check comes *before* the
> sign-in, the mapped Chrome profile is opened by the switch itself, and the map is filled only through
> `rc-auto chrome-map`. Every step is cited to that code as `live/<path>:<line>`.

On this page:
[one account per Mac](#what-this-page-covers-and-the-one-account-per-mac-rule) ·
[account folders](#the-account-folders-and-accountsjson) ·
[usage and "spent"](#reading-usage-and-what-spent-means) ·
[the next account](#choosing-the-next-account) ·
[Chrome profiles](#one-chrome-profile-per-account-and-the-map) ·
[the switch](#the-switch-step-by-step) ·
[the halt](#the-halt-on-a-failed-sign-in) ·
[logs](#what-is-logged-where) ·
[after the switch](#what-happens-after-the-switch) ·
[keep-awake](#keep-awake) ·
[adding an account](#adding-an-account) ·
[troubleshooting](#troubleshooting)

## What this page covers, and the one-account-per-Mac rule

This page covers how the account setup is made and how it runs: the folders, the account list, reading
usage, choosing the next account, the Chrome profiles and their map, the automatic switch and its halt,
the logs, what follows a switch, keep-awake, adding an account, and what to do when something goes wrong.

**One account per Mac.** Every session on the Mac runs on one account: the account that the default
folder, `~/.claude`, is signed in to. The operator chose this ("Main-folder switch (Recommended)"):
every session stays on the default folder, and a switch signs that folder in to another account. Per-tab
rotation is off for good, so a switch never closes or reopens a tab (`live/lib/lane_auto.py:8-9`). VS
Code's per-tab process wrapper is built but not set (`live/procedures/accounts-and-sessions.md` section 5).
So every session follows a switch at once.

A switch is either made by hand ([switching by hand](#switching-by-hand)) or, when its mode is on, by lane
automation's **switch step** (step 0) once the account in use is spent. The rest of this page describes
the automatic switch, which is the one that needs explaining.

## The account folders and accounts.json

**Account folders.** Each account also has its own folder, `~/.claude-acct-<label>`
(`live/lib/account_pick.py:43`). No session works in it. It exists so the Mac can read that account's
usage and drive that account's Chrome without switching the default folder. `claude-account setup
<label>` makes it (`live/bin/claude-account:14`, `live/lib/account_pick.py:682-715`):

- the label is lowercase letters, digits and dashes (`live/lib/account_pick.py:55`, `:686-687`);
- the folder is mode 0700 (`live/lib/account_pick.py:692`);
- it links a fixed list of shared items back to `~/.claude`: settings, `CLAUDE.md`, agents, commands,
  hooks, skills, plugins, the status line, key bindings (`live/lib/account_pick.py:53-54`, `:694-704`);
- it writes an `account-label` file and registers the Playwright MCP server there
  (`live/lib/account_pick.py:705-713`);
- it never creates or links a sign-in file, and the sign-in is left to a person
  (`live/lib/account_pick.py:683-685`, `:714`).

Only real folders count, never a link (`live/lib/account_pick.py:116-119`). Signing a folder in is
described in [account folders and sign-in](account-folders-and-sign-in.md).

**`accounts.json`.** The account list lives in `~/.claude/lanes/accounts.json`, mode 0600. It holds only
what a person adds with `lane-state accounts set <email> ...` (`live/procedures/accounts-and-sessions.md`
section 2). Two parts matter here:

- `"accounts"`: one entry per account. `rc-auto signin <label>` finds an account through this list: the
  one entry whose email's local part equals the label (`live/lib/lane_auto.py:4883-4891`). So **name each
  folder after its account's email local part**.
- `"automation"`: each lane-automation step's mode. The steps `switch`, `titles` and `queue` take `off`,
  `dry-run` or `on`; the `awake` gate takes `on` or `off` only ([keep-awake](#keep-awake))
  (`live/lib/lane_auto.py:130-133`). Anything missing or unknown reads as `off` (`:372-383`).
  `rc-auto mode <step|all> <mode>` writes it under the list's own lock and keeps the file at 0600
  (`:386-415`). `rc-auto mode all off` is the kill switch (`live/bin/rc-auto:12`). The coordinator session
  may only turn a step off: turning one on is the operator's call (`live/hooks/coordinator-guard.py:1267-1273`).

**Where the real values live.** Real addresses and profile folders live only on the Mac: in
`~/.claude/lanes/accounts.json`, in `~/.claude/state/chrome-profiles.json`, and in each folder's own
sign-in. They are never in a tracked file, of this public repository or of its private source
(`live/procedures/accounts-and-sessions.md`, its opening section). The private repository's
live-accounts record is deliberately empty: those two files on the Mac are the live record (the operator,
2026-11-02). Every address on this page is a placeholder such as
`<account-a@example.com>`, and every folder `<folder>`.

## Reading usage, and what "spent" means

**The sweep.** `account-usage-sweep` reads every account folder and then the default folder
(`live/bin/account-usage-sweep:84-91`). The default folder is still read last, but since 2026-11-02 that
order no longer matters to the Token Bank's limit pause, which follows the default folder's own sign-in rather than
the newest reading's account (`live/bin/account-usage-sweep:86-88`). For each
folder it:

1. checks the sign-in with `claude auth status`, and lists a signed-out folder as such
   (`live/bin/account-usage-sweep:72-79`, `:92-95`);
2. skips a folder whose account a halted sign-in excluded (`live/bin/account-usage-sweep:96-98`;
   see [the halt](#the-halt-on-a-failed-sign-in));
3. runs `/usage` in print mode, which the script's own notes say reads the limits locally and sends no
   prompt to a model (`live/bin/account-usage-sweep:7`, `:53-56`);
4. parses the "Current session" and "Current week (all models)" lines
   (`live/bin/account-usage-sweep:26-27`, `:59-66`);
5. records them in the Token Bank through `lane-state limits`, tagged with that folder's account
   (`live/bin/account-usage-sweep:105-108`). `--dry-run` prints them instead (`:83`, `:105`).

The Token Bank and its `lane-state` are part of the Lane Control Plane, not this repository
(the Token Bank page).

**When the sweep runs.** There is no fixed timer. Each minute's tick starts `rc-auto sweep-worker`, at
most once every 30 minutes, and only while the switch step is on, nothing is halted and no switch is
running (`live/lib/lane_auto.py:4273-4278`, `:4318-4319`, `:4427-4435`, `:4462-4470`), when either:

- no next account can be picked only because the readings are stale (`live/lib/lane_auto.py:4436`); or
- the account in use reads 95% or more while another enabled, signed-in account's newest reading is
  older than 30 minutes, so the pick at 99% is made on fresh numbers (`live/lib/lane_auto.py:164`,
  `:573-574`, `:4437-4438`).

**Spent.** The switch fires for one reason: the current account is **spent**. An account is spent when either:

- the operator marked it out until a time (`--out-until`, also written by `claude-account mark-full`;
  `live/bin/claude-account:277-292`); or
- a limit window that is still running (its reset is in the future) has a fresh reading at the Token
  Bank's pause line or above (`live/lib/lane_auto.py:439-468`). The operator set that line at 99%:
  "switch accounts with 1% left" (`live/lib/lane_auto.py:7`). The constant itself, `PAUSE_AT`, is
  lane-state's, which is not in this repository.

A stale reading never makes an account spent (`live/lib/lane_auto.py:456`), and a signed-out account
folder is not spent either: the default folder is still signed in (`:442-443`). The account in use is the
one the Token Bank sees on the default folder (`live/lib/lane_auto.py:431-436`).

## Choosing the next account

`next_account()` is the one pick (`live/lib/lane_auto.py:532-632`). The switch uses it, and the Token
Bank's **Use next** shows it, so the card and the switch cannot disagree (`:533`, `:541`). `rc-auto next`
prints it (`live/bin/rc-auto:65-67`).

1. **Candidates.** Account rotation's own reading of the account folders, with its on/off switch ignored
   (`live/lib/account_pick.py:377-433`). Rotation stands aside (a "passthrough") until at least two
   account folders are signed in to a subscription (`live/lib/account_pick.py:400-402`, `:429-431`). It
   refuses to pick at all when a sign-in override is set (`:403-406`) or one account is signed in to two
   folders (`:417-420`). It drops a folder whose sign-in and Token Bank name different accounts
   (`:421-427`). The default folder is never a candidate (`live/lib/account_pick.py:11-12`).
2. **Only accounts the switch can reach.** A candidate must be enabled, signed in, have a fresh reading,
   and have a **confirmed** Chrome profile in the map ([the map](#one-chrome-profile-per-account-and-the-map))
   (`live/lib/lane_auto.py:584-587`, `:597`). An account with no map entry, or an unconfirmed one, is never
   picked (`:607-612`).
3. **Left out.** The account in use, a spent account, and an account a halt excluded
   (`live/lib/lane_auto.py:493-494`, `:582-583`).
4. **Ranked** by rotation's built rule, `rescued_room` (`live/lib/account_schedule.py:902`;
   `live/lib/lane_auto.py:598`): first the account with the most room that would otherwise expire during a
   lane's run, then the soonest weekly reset, then priority (`live/lib/account_schedule.py:351-357`).
5. **Passed over goes last.** An account a recent switch passed over (its Chrome check found no browser,
   or more than one) goes behind the untried ones for an hour, unless the map has changed since
   (`live/lib/lane_auto.py:162`, `:521-529`, `:599-603`).
6. **Below the margin.** When no account passes rotation's safety margin for a whole lane but some still
   have room under 99%, the first of those by the same rule is named, and the answer says so
   (`live/lib/lane_auto.py:600-602`, `:618-621`).
7. **Kept.** One answer per set of inputs is kept for five minutes in `switch-next.json`
   (`live/lib/lane_auto.py:498-510`, `:554-559`); the switch worker asks again without it (`:4612`).

When nothing has room, the answer says when the first account frees up (`live/lib/lane_auto.py:629-630`).

## One Chrome profile per account, and the map

The switch clicks **Authorize** in the target account's own Chrome, through Claude in Chrome, run from
that account's folder. Claude in Chrome connects only to Claude Code signed in to the same account, so
each account needs its own Chrome profile with the extension signed in to that account
([Claude in Chrome per account](claude-in-chrome-per-account.md)).

**The map.** `~/.claude/state/chrome-profiles.json` maps each account, by its email in lower case, to its
profile folder:

```json
{"<account-a@example.com>": {"folder": "<folder>", "source": "chrome://version Profile Path", "at": 1700000000}}
```

The folder is Chrome's own internal name for the profile, which does not follow the account's number or
label. An older entry written as a bare folder string is still read, as an unconfirmed one
(`live/lib/remote_control.py:486-488`, `:502-537`).

**Filled only through `rc-auto chrome-map`.** It is the map's one command writer
(`live/lib/remote_control.py:488`); nothing fills it from Chrome on its own, because macOS refuses these
sessions' reads of Chrome's data folder ("Operation not permitted"), so no script can list the profiles
or tell which account one holds (`live/lib/lane_auto.py:4928-4929`). A person reads the folder in that
account's own Chrome window and gives it to the command:

1. In the account's Chrome window, open `chrome://version` and read the last part of the **Profile Path**
   line.
2. `rc-auto chrome-map <label|email> <folder>`. A folder named `Default` or `Profile <n>` is taken as
   read; any other name needs `--confirmed`, given only after reading it in that window as in step 1
   (`live/lib/lane_auto.py:4996-5000`; `live/lib/remote_control.py:497`, `:540-544`).
3. The command refuses a folder that is not one path part (`live/lib/lane_auto.py:4994-4995`), or that
   another account already maps (`:5003-5005`). It writes the whole file under its lock, reads it back,
   logs the change to `chrome-profile.jsonl` (`:5010-5017`), and never overwrites a map it cannot read
   (`:4963-4978`).

`rc-auto chrome-map` with no arguments lists every account in `accounts.json` with its folder or
"unmapped" (`live/lib/lane_auto.py:4944-4960`); `rc-auto chrome-map --remove <label|email>` drops one
entry (`:5020-5041`; `live/bin/rc-auto:74-83`).

**Opening a profile.** Both the switch and the account-change watch open an account's profile the same
way: `open -na "Google Chrome" --args --profile-directory=<folder> https://claude.ai/`, so its extension
connects (`live/lib/remote_control.py:567-612`, the open at `:596-597`; called from
`live/lib/lane_auto.py:4535` and `live/lib/remote_control.py:623`). An unmapped or unconfirmed entry is
never opened, and each attempt is logged to `chrome-profile.jsonl` (opened, no profile mapped, skipped,
or failed) (`live/lib/remote_control.py:582-587`, `:607-609`).

## The switch, step by step

The switch runs only while the `switch` step's mode is `on`. In `dry-run` it writes what it would do and
signs nothing in (`live/lib/lane_auto.py:4291`, `:4618-4626`).

1. **Each minute**, `rc-watch` looks for account changes, then runs lane automation's tick
   (`live/bin/rc-watch:275-277`). The tick does nothing while every step is off
   (`live/lib/lane_auto.py:4241-4243`).
2. **Plan.** `plan_switch` returns nothing to do while the switch is halted, or while the account in use
   is not spent (`live/lib/lane_auto.py:784-799`). It asks for a "no room" notification when no account
   has room (`:806-808`), at most once an hour (`:140`, `:3962-3972`, `:4279-4282`). Otherwise it plans a
   switch (`:812`), and the tick starts `rc-auto switch-worker`, detached, unless `switch.lock` is held
   (`:4291-4293`, `:4318-4328`). Phone titles and lane cleanups wait for the switch to land (`:4294`).
3. **The worker plans again.** It takes `switch.lock` (or reports "another switch is running") and walks
   the ranked accounts (`live/lib/lane_auto.py:4603-4636`): at most 3 accounts and 30 minutes in one run,
   skipping excluded ones, stopping at the first switch or at any halt (`:160-161`, `:4556-4600`).
4. **Check the target's Chrome first, before any sign-in.** For the account in hand, it runs one headless
   `claude -p --chrome` from that account's own folder, allowed only to list the connected browsers
   (`live/lib/lane_auto.py:4491-4516`, `:4419-4421`).
   - **One browser connected:** go on to the sign-in (`:4544-4546`, `:4584-4586`).
   - **No browser:** it opens the account's mapped profile at claude.ai, waits 20 seconds, and checks once
     more (`:152`, `:4534-4541`).
   - **Still none, more than one, or the check failed:** the account is passed over (recorded with the
     reason and a stamp of the map as it stood), and the walk moves to the next account (`:4539-4545`,
     `:4549-4553`, `:4597-4598`). Nothing has been signed in, so nothing needs undoing.
5. **Start the sign-in, capturing the link.** In a private folder (mode 0700, old files cleared)
   (`live/lib/lane_auto.py:4639-4671`), it starts `claude auth login --claudeai --email <target>` for the
   default folder: `CLAUDE_CONFIG_DIR` unset, and `BROWSER` set to `rc-capture-url` (`:4672-4679`), which
   writes the authorize link to a private file and opens nothing (`live/bin/rc-capture-url:2-7`). It waits
   up to 30 seconds for the link; none, and the switch [halts](#the-halt-on-a-failed-sign-in)
   (`live/lib/lane_auto.py:154`, `:4682-4695`).
6. **Authorize in the target's Chrome.** It runs one `claude -p --chrome` from the target's own folder
   (which has room), with the prompt and link on standard input, never on the command line, and a
   5-minute limit (`live/lib/lane_auto.py:153`, `:4696-4705`). The prompt: open the link in a new tab, stop
   if the page shows another account, click **Authorize** and nothing else, never type a password or code
   (`:4387-4401`). It is never retried.
7. **Read the result back.** It waits up to 90 seconds for the sign-in to finish
   (`live/lib/lane_auto.py:155`, `:4723-4726`), then runs `claude auth status` on the default folder
   (`:4366-4370`, `:4727`; `live/lib/account_pick.py:122-155`).
   - The default folder reports the target: the switch is recorded (`switch.last`) and one notification
     says "Claude Code switched to" the account (`live/lib/lane_auto.py:4729-4734`).
   - The authorize run found no browser after all: it stops the sign-in, and if the default folder is
     still on the old account the target is passed over, as in step 4 (`:4708-4722`).
   - Anything else [halts](#the-halt-on-a-failed-sign-in) the switch (`:4735-4738`).
8. **Clean up.** It stops its own sign-in process, keeps a short redacted tail of the sign-in's output
   (links and long tokens removed), deletes the link and output files (`live/lib/lane_auto.py:4740-4750`,
   `:4797-4805`), logs the record to `auto.jsonl` and releases the lock (`:4632-4636`).

No model call is made on the spent account: the checks and the authorize run go from the target's
folder (`live/lib/lane_auto.py:4482-4488`, `:4504`, `:4696`). No Keychain or credential entry is read or
copied (`live/lib/lane_auto.py:34-35`; the module has no Keychain call).

```mermaid
sequenceDiagram
    participant W as rc-watch
    participant T as lane automation tick
    participant S as rc-auto switch-worker
    participant C as claude -p --chrome<br/>(target's own folder)
    participant B as Chrome profile<br/>of the target
    participant L as claude auth login<br/>(default folder)
    participant K as auto-book.json
    W->>T: each minute, after the account look
    T->>T: plan the switch: not halted, account in use spent at 99%, an account with room
    T->>S: start it detached, unless switch.lock is held
    S->>S: take switch.lock, walk the ranked accounts (at most 3, 30 minutes)
    loop each account until one switches or a halt
        S->>C: check: list the connected browsers
        opt no browser
            S->>B: open the mapped profile at claude.ai, wait 20 s
            S->>C: check once more
        end
        alt not exactly one browser
            S->>K: passed over, with the reason, then the next account
        else one browser
            S->>L: start it with BROWSER set to rc-capture-url
            L-->>S: authorize link in a private file, within 30 s
            S->>C: authorize prompt and link on stdin
            C->>B: new tab, click Authorize
            B-->>L: answer at the localhost callback
            S->>S: wait up to 90 s, then claude auth status on the default folder
            alt the default folder reports the target
                S->>K: switch.last, then one notification
            else anything else
                S->>K: switch.halt and switch.excluded for the target
            end
        end
    end
    S->>S: delete the link and output files, log to auto.jsonl
    W->>W: next tick, the account look sees the change and records switched_at
    W->>W: start rc-restore --reason account-change --and-rename
```

## The halt on a failed sign-in

A failed sign-in is never retried, and nothing signs in again until a person has looked (FOUNDATIONS
1.9). The switch halts when `claude auth login` gave no authorize link, or when, after the authorize run,
the default folder does not report the target, whatever Chrome said (`live/lib/lane_auto.py:4692-4695`,
`:4712-4717`, `:4735-4738`).

**What a halt does.** `_halt` writes `switch.halt` (when and why) and, in the same write, excludes the
target account (`switch.excluded`), then posts one notification saying a person clears it
(`live/lib/lane_auto.py:4646-4660`). While halted, the switch plans nothing and no sweep runs
(`:794-795`, `:4434`). An excluded account is never a switch target (`:493-494`, `:809-811`,
`:4578-4579`), and the usage sweep skips its folder (`live/bin/account-usage-sweep:96-98`).

**Only the operator clears it**, in two separate steps:

1. **Lift the halt:** `rc-auto clear-halt`. It removes the halt and logs that a person cleared it. The
   excluded account stays excluded (`live/lib/lane_auto.py:4875-4880`; `live/bin/rc-auto:113-115`). The
   coordinator session's guard refuses this command: only a person clears a halted switch
   (`live/hooks/coordinator-guard.py:1275-1276`).
2. **Lift the exclusion:** sign the account's folder in again by hand
   (`live/procedures/accounts-and-sessions.md` section 3), then run `rc-auto signin <label>` from a
   terminal. It signs nothing in. It reads the folder back with `claude auth status`, and only when the
   folder reports its own account, and the command was run by a person (an interactive terminal, or
   `--by-person`), does it lift the exclusion (`live/lib/lane_auto.py:4894-4922`; `live/bin/rc-auto:104-112`).

Before clearing, read why it halted: `rc-auto plan` prints it (`live/lib/lane_auto.py:795`, `:5166-5167`),
and the switch's record in `auto.jsonl` holds what Chrome said, what the default folder reported and the
redacted sign-in output (`:4707`, `:4711`, `:4728`, `:4745`, `:4632-4633`). Check the
default folder's own sign-in (`claude auth status`) before anything else: a halt can leave it on neither
account.

## What is logged where

All under `~/.claude/state/remote-control/` (`live/lib/remote_control.py:89-90`) unless the row says
otherwise.

| File | What it records |
|---|---|
| `auto.jsonl` | Every lane-automation action, one line each (`live/lib/lane_auto.py:308-310`), including every switch run: its plan, each Chrome check and profile open, what `claude auth status` reported, the result, the redacted sign-in tail, the notifications, and a person's clear-halt and signin (`:4514-4515`, `:4536`, `:4632-4633`, `:3977`, `:4879`, `:4921`). |
| `auto-dry-run.jsonl`, `auto-dry-last.json` | What a `dry-run` step would do, written only when the plan changes, and the plan's fingerprint (`live/lib/lane_auto.py:4252-4257`). |
| `auto-book.json` (and `auto-book.lock`) | The switch's memory: `switch.halt`, `switch.excluded`, `switch.passed_over` (each with when, why and a stamp of the map), `switch.last`, `switch.sweep_at`, and when each notification last went out (`live/lib/lane_auto.py:4653-4657`, `:4549-4553`, `:4731`, `:4462-4467`, `:3966-3970`). Written only under its lock (`:313-359`). |
| `switch-next.json` | The next-account answer, kept five minutes (`live/lib/lane_auto.py:554-559`). |
| `switch.lock` | Held while a switch worker runs (`live/lib/lane_auto.py:4607-4610`). |
| `switch-tmp/` | Mode 0700. Holds the authorize link and the sign-in output during a switch, deleted at its end (`live/lib/lane_auto.py:4639-4643`, `:4746-4750`). |
| `keepawake.json` | The keep-awake child: its pid, start time, command and restarts ([keep-awake](#keep-awake)) (`live/lib/lane_auto.py:5132-5134`). |
| `sessions.json` | Per config folder: the account last seen, since when, and `switched_at`, the time its account last really changed (`live/lib/remote_control.py:446-456`). |
| `chrome-profile.jsonl` | Each open of an account's Chrome profile (opened, no profile mapped, skipped, failed) and each `rc-auto chrome-map` change (`live/lib/remote_control.py:607-609`; `live/lib/lane_auto.py:5016`, `:5040`). |
| `chrome-open.json` | When each account's profile was last opened, so the watch does not open a second tab within 10 minutes of the switch's own (`live/lib/remote_control.py:492`, `:589-602`). |
| `alerts.jsonl`, `alerts-last.json` | The "Account switched" and "Remote Control is OFF" alerts, and their 10-minute debounce (`live/lib/remote_control.py:74`, `:667-705`). |
| `restore.jsonl`, `rename.jsonl`, `restore-pending.json` | Each `rc-restore` run after a switch, and a run waiting for a pause in typing (`live/bin/rc-restore:52-53`). |
| `titles-book.json` | Phone titles set, tries, and folders whose Chrome was not connected (`live/lib/remote_control.py:1456`; `live/lib/lane_auto.py:4852-4853`, `:4860-4866`). |
| `watch-errors.jsonl` | Any error the watch or the tick caught (`live/bin/rc-watch:250`, `:260`). |
| `~/.claude/lanes/accounts.json` | The account list and each step's mode (`live/lib/lane_auto.py:296-297`). |
| `~/.claude/state/chrome-profiles.json` | The account-to-profile map (`live/lib/remote_control.py:502-503`). |
| `~/.claude/state/lane-console/` | The Token Bank's last look at each folder's account (`live/lib/remote_control.py:127-128`). |

Notifications are macOS notifications, posted with `osascript`. With `RC_DRY_RUN=1` they go to
`dry-run.jsonl` instead (`live/lib/remote_control.py:712-722`). The switch sends: switched; halted (a
person clears it); "No Claude account has room"; the map cannot be read; and switching cannot work
(`live/lib/lane_auto.py:4733`, `:4659`, `:4279-4290`). The last three go out at most once an hour each
(`:140`, `:3962-3972`).

## What happens after the switch

1. **The account change is seen.** The watch's next minute compares each folder's account with the last
   one seen, records the folder's `switched_at` in `sessions.json`, then acts on the change
   (`live/lib/remote_control.py:459-482`). If a session's hook fires first, the `rc-record` hook does the
   same (`live/hooks/rc-record.py:7-9`, `:32`).
2. **The account's Chrome profile opens**, if mapped and confirmed, unless the switch itself opened it in
   the last 10 minutes (`live/lib/remote_control.py:492`, `:615-623`, `:586-593`).
3. **One alert,** titled "Remote Control is OFF in n sessions", its message starting "Account switched.",
   at most once per 10 minutes (`live/lib/remote_control.py:74`, `:667-705`).
4. **Remote Control comes back.** `rc-restore --reason account-change --wait 5 --and-rename
   --require-idle 2` starts at once, ahead of any other restore that minute
   (`live/lib/remote_control.py:1128-1138`; `live/bin/rc-watch:36-40`). Every session of the switched
   folder now counts as off (`live/lib/remote_control.py:656-664`). It types `/remote-control` into each
   idle session that is off, then renames lane sessions (their desktop names), in 2-second pauses in your
   typing (`live/bin/rc-restore:585-589`). It never flips the all-sessions setting
   (`live/lib/remote_control.py:1129-1133`). A busy session is caught by the 10-minute poll. Details:
   [the Remote Control watch](remote-control-watch.md).
5. **Phone titles are set again.** Each session reconnects as a new claude.ai session, so its phone title
   must be set again ([session names](session-names.md)). When the `titles` step is on, a later tick finds
   the sessions connected since `switched_at` (`live/lib/lane_auto.py:1064-1098`) and runs one
   `claude -p --chrome` per config folder to rename them (`:4295-4300`, `:4808-4870`). A folder whose
   Chrome is not connected is recorded and not retried until a new session, a switch, a change to the
   Chrome profile map, or an hour (`:163`, `:1102-1110`, `:4851-4856`).
6. **The Token Bank** shows each account's own readings, tagged by the sweep with the folder's account
   (`live/bin/account-usage-sweep:2-3`).

Check it by hand: `rc-status` shows every session on, and `rc-title-plan` lists every title.

## Keep-awake

A sleeping Mac runs no tick, so no switch happens while it sleeps. Keep-awake keeps it from sleeping
while lane automation runs.

- **The mode.** `awake` is a gate with two values, `on` and `off` (no `dry-run`: it is refused and read
  as off) (`live/lib/lane_auto.py:133`, `:379`, `:393-394`). `rc-auto mode awake on|off` sets it.
  `rc-auto mode all off` turns it off too; `all on` and `all dry-run` leave it as it is (`:388-390`,
  `:403-404`). The Mac is kept awake only while both `awake` and the `queue` step are on (`:5094`).
- **The caffeinate child.** Each pass of the running `rc-watch` loop (the one holding `watch.lock`, never
  `rc-watch --once`) keeps one child process: `/usr/bin/caffeinate -dims -w <rc-watch's pid>`
  (`live/bin/rc-watch:253-258`, `:382`, `:403`; `live/lib/lane_auto.py:5046-5052`). It keeps the display,
  the system and the disk awake while the watch lives, and ends by itself if the watch dies. It sends no
  input to the Mac (no `-u`) (`live/lib/lane_auto.py:5050-5051`).
- **Its record.** `keepawake.json` holds the child's pid, start time and command. Each pass checks it
  with one `ps`; a child that has died is started again and logged (`live/lib/lane_auto.py:5055-5066`,
  `:5095-5103`, `:5116-5137`).
- **Stopping it.** When `awake` or the `queue` step is off, the child is stopped with SIGTERM, but only if
  its pid, start time and command all match the record; a pid that does not match is never signalled.
  Then the record is dropped (`live/lib/lane_auto.py:5101`, `:5104-5115`).
- **What `rc-auto plan` shows.** Its `[keep-awake]` section says `on, caffeinate pid <n> since <time>`,
  or `off` with the reason (which of `awake` and `queue` is off, or no child recorded yet)
  (`live/lib/lane_auto.py:5140-5149`, `:5232`).

The watch itself runs as a LaunchAgent that starts at login and restarts if it exits
([the Remote Control watch](remote-control-watch.md)).

## What `rc-auto plan` shows

`rc-auto plan` prints what each step would do now, and why, without doing it: a header with the time and
the modes, then `[step 0: switch]` (the next account, and whether it would switch, notify, or has
nothing to do, with a halt's reason), `[step 2: queue]`, `[resumed copies]`, `[keep-awake]` and
`[step 3: phone titles]` (`live/lib/lane_auto.py:3985-4015`, `:5153-5244`). `rc-auto plan --json` prints
the same plan as data (`live/bin/rc-auto:50-53`).

## Adding an account

1. **Make the folder**, named after the account's email local part (so `rc-auto signin` can find it):
   `~/.claude/bin/claude-account setup <label>` (`live/lib/account_pick.py:682-715`).
2. **Sign it in** to that account, authorizing in that account's own Chrome profile:
   [account folders and sign-in](account-folders-and-sign-in.md)
   (`live/procedures/accounts-and-sessions.md` section 3).
3. **Check it:** `CLAUDE_CONFIG_DIR=~/.claude-acct-<label> claude auth status` names the account. Two
   folders on one account stop picking (`live/lib/account_pick.py:417-420`).
4. **Add it to the list:** `lane-state accounts set <account-a@example.com> ...`, with `--enabled no`
   for a free-plan account so it is never picked (`live/procedures/accounts-and-sessions.md` section 2).
5. **Make its Chrome profile:** a new Chrome profile, signed in to claude.ai as that account, with Claude
   in Chrome installed and signed in to the same account.
6. **Map it:** in that profile's window open `chrome://version`, read the last part of **Profile Path**,
   and run `rc-auto chrome-map <label> <folder>` (add `--confirmed` for a name other than `Default` or
   `Profile <n>`) (`live/lib/lane_auto.py:4981-5017`). Never edit `chrome-profiles.json` by hand: the
   command is its one command writer (`live/lib/remote_control.py:488`).
7. **Read its usage:** `account-usage-sweep`, then confirm the Token Bank shows a fresh reading
   (`live/bin/account-usage-sweep:82-108`).
8. **Check the pick:** `rc-auto chrome-map` lists it as mapped (`live/lib/lane_auto.py:4944-4960`), and
   `rc-auto next` and `rc-auto plan` show whether it is a candidate, and why not if it is not
   (`:575-576`, `:610-614`, `:631`, `:5158`).

## Troubleshooting

| Symptom | Cause | What to do |
|---|---|---|
| Notification "Claude account switch halted"; `rc-auto plan` says "halted" | A sign-in failed: no link, or the default folder did not report the target (`live/lib/lane_auto.py:4646-4660`, `:795`) | Read the record in `auto.jsonl`; check `claude auth status` on the default folder; fix the cause; then the operator runs `rc-auto clear-halt` ([the halt](#the-halt-on-a-failed-sign-in)). |
| `rc-auto next` says an account is excluded after a halted sign-in | The halt excluded it, and clear-halt does not lift that (`live/lib/lane_auto.py:576`, `:4875-4880`) | Sign its folder in by hand, then `rc-auto signin <label>` from a terminal. |
| `rc-auto signin` says the label names 0 accounts | `accounts.json` has no entry whose email's local part is the label (`live/lib/lane_auto.py:4883-4891`) | Add the account with `lane-state accounts set`, or use the label that matches its email. |
| The account in use is at 99% and nothing happens | The `switch` mode is not `on`; or the reading is stale, which never counts as spent (`live/lib/lane_auto.py:4291`, `:456`) | `rc-auto modes`; run `account-usage-sweep`; `rc-auto plan` says why. |
| Notification "No Claude account has room" | Every other account is spent or excluded, or has no fresh reading (`live/lib/lane_auto.py:582-583`, `:629-630`, `:806-808`) | Wait for the time it names, run `account-usage-sweep`, or add an account. |
| Notification "Claude account switching cannot work" | Every account with room was passed over in the last hour, or has no confirmed Chrome map entry (`live/lib/lane_auto.py:623-628`, `:803-805`, `:4286-4290`) | `rc-auto next` names each one and why; map it, or fix its Chrome profile, as in the rows below. |
| An account is never picked though it has room | It has no Chrome map entry, or an unconfirmed one (`live/lib/lane_auto.py:584-587`) | `rc-auto chrome-map` lists it as unmapped; map it as in [adding an account](#adding-an-account), step 6. |
| Claude in Chrome not connected: the account is passed over | The check found no browser after opening the profile, or found more than one (`live/lib/lane_auto.py:4534-4545`) | Open that account's Chrome profile and sign its extension in to the same account; close a second window on the same profile. The account goes behind the others for an hour, or until the map changes (`:162`, `:521-529`). |
| Notification that the Chrome profile map cannot be read | `chrome-profiles.json` does not parse (`live/lib/remote_control.py:506-537`; `live/lib/lane_auto.py:4283-4285`) | Fix the file's JSON; `rc-auto chrome-map` never overwrites an unreadable map (`live/lib/lane_auto.py:4969-4971`). |
| `rc-auto next` says rotation needs two | Fewer than two account folders are signed in to a subscription (`live/lib/account_pick.py:400-402`) | Sign in the account folders. |
| `rc-auto next` says a folder is signed into the same account as another | One account in two folders stops picking (`live/lib/account_pick.py:417-420`) | Sign one of them out and in to its own account. |
| Sessions stay "off" after a switch | They were busy, or Accessibility is refused (`live/lib/remote_control.py:1141-1150`) | Wait for the 10-minute poll, or `rc-restore --pid <pid>` ([the Remote Control watch](remote-control-watch.md)). |
| Phone titles not set after a switch | The `titles` step is off, or that folder's Chrome was not connected (`live/lib/lane_auto.py:4295-4300`, `:1102-1121`) | `rc-auto plan` lists each folder's titles and why (`:5233-5238`); or walk `rc-title-plan` by hand ([session names](session-names.md)). |
| `rc-auto switch-worker` says another switch is running | `switch.lock` is held (`live/lib/lane_auto.py:4607-4610`) | Wait for that run to finish. |
| No switch overnight | The Mac slept: `awake` or the `queue` step is off, or the watch was not running (`live/lib/lane_auto.py:5094`) | `rc-auto plan`'s `[keep-awake]` section says which (`:5140-5149`); `rc-auto mode awake on` (and `queue` on). |

## Switching by hand

The manual switch still works and needs no automation:

1. Pick the account from **Use next** (or `rc-auto next`). Run the usage sweep first if its reading is old.
2. Sign the default folder in to it: `claude auth login --email <account-a@example.com>`, with no
   `CLAUDE_CONFIG_DIR`. Authorize in that account's Chrome profile.
3. The watch does the rest, as in [what happens after the switch](#what-happens-after-the-switch).
4. Set the phone titles again if the `titles` step is off ([session names](session-names.md)).
5. Check: `rc-status` shows every session on; `rc-title-plan` lists every title and link.

For a few seconds after a switch, Claude Code's registry can still hold each session's old Remote
Control id. Any record not rewritten since its folder's `switched_at` counts as off, so the restore runs
after every switch.
