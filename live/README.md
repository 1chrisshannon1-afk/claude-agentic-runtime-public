# live/: the author's own `~/.claude` tooling

`experimental` — every file under `live/` runs in the author's `~/.claude`, at the same relative path
(`live/bin/rc-watch` is `~/.claude/bin/rc-watch`), and is owned by the rule below. The author's setup also runs
the **Lane Control Plane**, an external package installed separately into `~/.claude`. None of its
files are published, not even ones we changed: every change we made to that package is described in
Our changes, so none of ours is taken for the package's.

Files that carry the package's text, and files of ours that need one of them to run, exist only in the author's private
copy of this repository: installed into `~/.claude` from there, listed private by rule, and not in the public
repository. They include `agents/review-agent.md`, which the package's `bin/build-review-agent` generates, procedures and tests of ours that carry
the package's text, and files of ours that hold a copy of the package's code or prose made after it was installed, kept private until they are rewritten; the runtime map names each
one, and `docs/runtime-mirror/private-by-rule.json` gives each one's reason. The sync leaves a listed file out of the public clone's HEAD, removing it
there if an earlier sync published it; an earlier clone commit not yet pushed may still hold it, and `scan` and
`check` read HEAD only. So the clone's main is never pushed as is: the public repository's main gets one commit
carrying a checked tree, on top of what is already public; making that mechanical is still open. A guard refuses a published file that
repeats, verbatim, a run of 4 non-blank lines (at least 200 characters) of one of the package's files as it stands
in the author's `~/.claude` or `~/.codex`. It does not see a shorter run, a quoted, prefixed or reflowed copy, text
from an earlier version of a file, or a package file outside those two folders (the package's repository-layer files and
`~/.local/bin` scripts) or not on that machine ([mirror sync](../docs/subsystems/mirror-sync.md), the guard's
coverage limit).

[`docs/runtime-map.md`](../docs/runtime-map.md) lists every file of the runtime, marked **shipped** (it is here,
under `live/`), **kept private** (it carries the package's text, or needs a file that does: installed, not published) or
**described** (the package's files and private records, named but not shipped).

## What decides that a file is ours

One rule, in [`lib/owned_paths.py`](lib/owned_paths.py): a file under `agents/`, `hooks/`, `bin/`, `lib/`,
`commands/`, `procedures/`, `skills/` or `tests/` that is not on the package list (`~/.claude/lanes/installed.json`),
not on the Never list (private records, state, credentials), not dot-named, not a build or backup leftover, and
not vendored or synced.

## The bookkeeping files (top level of `live/`, never installed)

All but this page are in the author's private copy only; the public copy's `live/` holds this page at its top
level and no bookkeeping file.

| File | What it holds |
|---|---|
| `MANIFEST` | One line per owned file: `<mode> <sha256> <path>`. The installer copies exactly this set, with these modes. |
| `BASELINE` | The live sha256 of every owned file at the seed commit, read by the first install only, which accepts a live file that still matches it. `--manifest` drops a line once the install record names its path, and deletes the file once no line is left, so it is absent after install #1. |
| `SMOKE` | Test commands the installer runs against the installed files, with `{root}` standing for the install root. |
| `REBASED` | Paths that `scripts/live_seed.py --rebase` brought into `live/` (an in-place edit merged, or a file created in place added), each with its in-place sha: the installer's base for that path while the in-place file still holds it. |
| `README.md` | This page. |

## How a change gets into `~/.claude`

1. A lane edits or adds files under `live/` and runs `python3 scripts/live_seed.py --manifest`, so MANIFEST
   carries the new sha and mode, in the same commit.
2. The change is reviewed and merged into `master`.
3. `runtime-install` installs `origin/master`'s `live/` into `~/.claude`: it refuses a dirty tree, a HEAD that is
   not the fetched `origin/master`, a path that leaves `~/.claude`, a symlink target and a file edited in place
   since the last install; it takes a lock, backs every file up, writes hooks last, runs the smoke checks, and
   restores everything if any check fails.

An edit made in place in `~/.claude` is never copied back: `runtime-mirror status` reports it as drift, and a
lane brings it in with `scripts/live_seed.py --rebase [PATH ...]`: a three-way merge for an edited file, a copy for a
file created in place, and with PATHs only the paths named.

## Run the tests

```sh
python3 -m pytest live/tests -q -p no:cacheprovider -m "not live_machine and not private_repo"
```

`live_machine` tests read the real `~/.claude` (the package list, the package's own modules); `private_repo`
tests need `live/MANIFEST` and are skipped in the public copy, which carries no MANIFEST, BASELINE or SMOKE
(those hashes only make sense in the private repository). The counts change with every test added, so none is
written here: `pytest live/tests --collect-only -q` prints how many there are in all, and the same with the `-m`
expression above prints how many the command runs.
