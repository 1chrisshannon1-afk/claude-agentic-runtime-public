# Accounts and sessions: a beginner's guide

`experimental` — how one person runs several Claude accounts and a dozen Claude Code sessions at once on
one Mac, keeps every session reachable from a phone, and always knows which session is which.

It was built on 2026-10-29 beside the **Lane Control Plane**, an external lane package
installed separately into `~/.claude`. A *lane* is one ticket worked in its own git worktree by its
own Claude Code session. That package is not in this repository; where a page depends on it, it says so. The
[Lane Control Plane overview](../lane-control-plane/README.md) describes that system as it runs.
The code that runs without it is in [`live/`](../../live/README.md).

## The big picture

```mermaid
flowchart TB
    subgraph Accounts["Accounts"]
        A1["Account 1"] --- A2["Account 2"] --- A3["Account n"]
    end
    subgraph Mac["The Mac"]
        D["~/.claude<br/>(the folder every VS Code tab uses)"]
        F["~/.claude-acct-&lt;label&gt;<br/>(one folder per account)"]
        V["VS Code tabs:<br/>one Claude Code session per lane"]
        W["Remote Control watch<br/>(hook + timer)"]
        C["Chrome: one profile per account,<br/>Claude in Chrome signed in to it"]
    end
    P["Phone / claude.ai"]
    TB["Token Bank<br/>(usage per account, Use next)"]

    Accounts -->|sign in| D
    Accounts -->|sign in| F
    F -->|usage sweep| TB
    D --> V
    V -->|Remote Control| P
    W -->|reconnect, rename| V
    W -->|open the account's profile| C
    C -->|rename phone titles| P
```

## Pages

Read them in this order the first time.

| Page | What it covers |
|---|---|
| [`account-folders-and-sign-in.md`](account-folders-and-sign-in.md) | One config folder per account, and signing each in without pasting a code. |
| [`switching-accounts.md`](switching-accounts.md) | The account setup and the automatic switch step by step: folders, usage, the Chrome profile map, the halt, keep-awake, what follows a switch, adding an account, troubleshooting. |
| [`machine-health.md`](machine-health.md) | One cached reading of the Mac and the agents: what it reads, the cache, and who shows it. |
| [`remote-control-watch.md`](remote-control-watch.md) | Keeping Remote Control on in every session, with no keystrokes where possible. |
| [`session-names.md`](session-names.md) | Desktop names (the lane number), phone titles (a separate step), and "(archive)" for finished lanes. |
| [`claude-in-chrome-per-account.md`](claude-in-chrome-per-account.md) | One Chrome profile per account, how it was tested, and what macOS does not allow. |
| [`vscode-only-sessions.md`](vscode-only-sessions.md) | Why sessions open only as VS Code tabs, the guard that enforces it, and how to start, send and resume. |
| [`check-bypass-guard.md`](check-bypass-guard.md) | The guard that stops an agent switching off a check on its own. |

## Words used on these pages

| Word | Meaning |
|---|---|
| Account | One paid Claude subscription, with its own 5-hour window and weekly limit. Written `<n>@<your-domain>`. |
| Config folder | Where Claude Code keeps a sign-in, history and settings. Default `~/.claude`; another is chosen with `CLAUDE_CONFIG_DIR`. |
| Remote Control | Claude Code's link from a desktop session to claude.ai and the phone app. |
| Coordinator | One long-running session that watches the lanes and starts new ones. |
| Lane | One ticket's worktree, `<repo>/.claude/worktrees/<key>-<n>`, worked by one session. |
