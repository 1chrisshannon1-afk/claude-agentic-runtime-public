# The check-bypass guard

[Back to the guide](README.md)

## What happened

On 2026-10-29 an agent preparing a release pushed with two of the repository's skip switches set,
`SKIP_BRANCH_CHECK=1` and `SKIP_LOCAL_CI=1`, without asking anyone. Its reasons were plausible (the
branch-name check had no pattern for release branches; full CI had already passed on that tree). The
rule it broke was already written down: the repository's foundational truths forbid loosening a check so that
it will pass. Written rules were not enough, so the author added a hook.

## What it refuses

`no-check-bypass.py` runs before every Bash, Write, Edit, MultiEdit and NotebookEdit call, in every
session and every agent. It refuses a command that switches off a check:

- any variable with `SKIP`, `BYPASS` or `NO_VERIFY` as one of its parts (`SKIP_LOCAL_CI`,
  `IMPLEMENTER_SKIP`, ...), and a short list of gate knobs that are the person's to set (review-round
  ceilings, the hooks kill switch, `HUSKY`, ...);
- `--no-verify` on any git command (and the shorter spellings git accepts), `-n` on `git commit`, and
  git's hooks path or a config include changed through `-c`, `--config-env` or `git config`.

```mermaid
flowchart TD
    C[Agent's tool call] --> N{"Names a switch, --no-verify<br/>or core.hooksPath?"}
    N -- no --> OK[Allowed]
    N -- yes --> R{"Only reads or searches for it?<br/>(grep, cat, git log, ...)"}
    R -- yes --> OK
    R -- no --> P{"Shell the guard can read?"}
    P -- no --> D["Refused (fails closed)"]
    P -- yes --> S{"Sets or exports it?<br/>(inline, export, env, wrapper,<br/>bash -c, eval, written to a file)"}
    S -- no --> OK
    S -- yes --> A{"A one-shot approval file<br/>for this exact command,<br/>made by the person, under 30 min old?"}
    A -- yes --> U[Runs once; approval consumed]
    A -- no --> D2["Refused: report it and ask the person"]
```

A dry-run push (`git push -n`) is allowed: it changes nothing and the pre-push hook still runs.

## The only way past it

The person, outside any Claude session, creates a file named after the SHA-256 of the exact command in an
approvals folder. The refusal prints that id. The next identical command runs once and the file is
consumed; a file older than 30 minutes is removed and refused. Agents cannot make one: writes into that
folder, or the guard's log folder, by any tool, are refused.

## Honest limits

It reads the command text. A switch set inside a script file the command runs, or spelled so it never
appears in the text, is not seen. It is a guardrail against an agent taking a shortcut, not a sandbox
against an agent hiding one. It does not stop an agent editing the settings file or the hook itself.

The code imports the Lane Control Plane's shell-command reader, so it is not in this repo. The guard is ours,
not part of his package: row A8.2 of Our changes.
