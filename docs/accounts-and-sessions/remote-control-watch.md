# The Remote Control watch

[Back to the guide](README.md) · code: [`live/`](../../live/README.md)

The author's rule, in their words: "remote control is on for all sessions always". And why: "I hate it
when I'm out grocery shopping and realize that I did not turn on remote control after I switched
accounts."

## The parts

```mermaid
flowchart LR
    subgraph Hook["rc-record.py (hook)"]
        H1["UserPromptSubmit"]
        H2["PostToolUse"]
        H3["Stop"]
    end
    R["~/.claude/sessions/&lt;pid&gt;.json<br/>(Claude Code's own registry:<br/>bridgeSessionId set = connected)"]
    S["state/remote-control/sessions.json"]
    T["rc-watch (timer, one copy,<br/>exits 10 min after the last session)"]
    X["rc-restore"]
    Hook -->|reads| R
    Hook -->|records| S
    Hook -->|starts if not running| T
    H3 -->|this session off or misnamed| X
    T -->|every minute: account change? rename?| X
    T -->|every 10 minutes: any session off?| X
```

- **What "on" means.** Claude Code writes `bridgeSessionId` into its registry file for each session while
  that session has a Remote Control connection, and clears it on disconnect. The watch reads only whether
  it is set; it never keeps the id and never opens the `.key` files beside the registry entries.
- **The hook** runs on every prompt, every tool call and every end of turn. It is silent, takes a few
  milliseconds, and always exits 0.
- **The timer** is not a launchd job. The hook starts it; it keeps one copy; it exits 10 minutes after the
  last session closes.

## Reconnecting without typing

VS Code's Claude extension watches `~/.claude/settings.json`. Flipping `"remoteControlAtStartup": true` to
`false` and back to `true` reconnects every disconnected VS Code session, busy ones included, with no
focus change and no keystrokes. In testing it brought back 14 of 14 VS Code sessions.

```mermaid
sequenceDiagram
    participant R as rc-restore
    participant F as settings.json
    participant V as VS Code extension
    R->>F: remoteControlAtStartup: true → false (atomic replace)
    Note over R: then writes a "stranded" marker
    R->>R: wait 5 s
    R->>F: false → true (up to 5 tries)
    F-->>V: file changed
    V-->>V: every VS Code session reconnects
    R->>R: remove marker (or notify, and the next run repairs it)
```

It acts only when the file holds exactly one `"remoteControlAtStartup": true`, and the result is checked to
be valid JSON before it is written.

## When typing is the only way

A Terminal session (and every `/rename`) needs keystrokes. `rc-restore` then:

- reaches a VS Code tab through the tab bar, never through a `vscode://` link (that link opens a new,
  blank tab when the window it lands in lacks the session: CAR-90). It reads every window's editor tab
  titles once per run (System Events accessibility) and types only when exactly one tab and exactly one
  live session carry the name, in a window that is not minimized; it counts again just before, raises that
  window, presses the tab, then checks the front window's title and that focus is in the "Message input"
  box. No single visible tab is a deferral (tried again later), never a failure;
- reaches a Terminal session only through the one Terminal tab whose tty is the session's controlling tty,
  with the session in that tty's foreground;
- skips a box holding a draft, and a session showing a question or choice, and reads the typed text back
  before pressing Return;
- never types `/remote-control` into a session that is already connected: there it disconnects;
- needs macOS Accessibility for the app it runs under, and Automation for Terminal. A refusal posts one
  notification naming the app.

## Checking by hand

- `rc-status` — every live session: on, off or unknown, its folder and account.
- `rc-restore --dry-run` — what a run would do and why it would skip each session.
- Logs in `~/.claude/state/remote-control/`: `restore.jsonl`, `rename.jsonl`, `alerts.jsonl`.
