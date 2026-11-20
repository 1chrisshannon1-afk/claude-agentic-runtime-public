# One config folder per account, and signing in without a code

[Back to the guide](README.md)

## Why a folder per account

Claude Code keeps one sign-in per config folder. To read several accounts' usage at once, test a
browser extension per account, or run a session on a chosen account, each account needs its own
folder. The author's setup makes them as `~/.claude-acct-<label>`.

```mermaid
flowchart LR
    M["~/.claude<br/>(settings, agents, hooks,<br/>skills, plugins, CLAUDE.md)"]
    F1["~/.claude-acct-4"] -->|links| M
    F2["~/.claude-acct-5"] -->|links| M
    F3["~/.claude-acct-info"] -->|links| M
    F1 -.own sign-in and history.- F1
```

Each account folder links a fixed list of shared items back to `~/.claude` (settings, `CLAUDE.md`,
agents, commands, hooks, skills, plugins, the status line, key bindings). So every folder behaves the
same; only the sign-in and the history differ. The folder is made by the account tool's
`setup <label>` command (part of the author's account rotation, which needs the Lane Control Plane's
Token Bank and is not in this repo; the rotation is ours, rows A6.1 to A6.4 of Our changes). It never creates or links a sign-in file.

## Signing a folder in without pasting a code

`claude auth login --email <account>` pre-fills the account on the sign-in page. Claude Code opens that
page by running `$BROWSER <url>`. Point `BROWSER` at a two-line script that keeps the URL instead:

```sh
#!/bin/sh
# capture-url.sh: write the sign-in URL to a file instead of opening a browser
printf '%s\n' "$1" > "$HOME/signin-<label>.url"
```

```sh
CLAUDE_CONFIG_DIR=~/.claude-acct-<label> BROWSER=/path/to/capture-url.sh \
  claude auth login --email <n>@<your-domain>
# leave it running: it is waiting for the answer
```

```mermaid
sequenceDiagram
    participant You
    participant CLI as claude auth login<br/>(waiting)
    participant Chrome as Chrome profile<br/>of that account
    participant Site as claude.ai
    CLI->>You: URL written to a file (via BROWSER)
    You->>Chrome: open the URL in the account's own profile
    Chrome->>Site: Authorize
    Site->>CLI: answer sent to the localhost callback
    CLI-->>You: signed in, nothing pasted back
```

The URL sends its answer to a `localhost` address that the waiting command listens on, so clicking
**Authorize** in the right browser profile finishes the sign-in. Delete the `.url` file afterwards.

Check it: `CLAUDE_CONFIG_DIR=~/.claude-acct-<label> claude auth status`.

## When a folder is signed in to the wrong account

If you authorize in the wrong browser profile, the folder is signed in to whichever account that
profile was using. Undo it with:

```sh
CLAUDE_CONFIG_DIR=~/.claude-acct-<label> claude auth logout
```

then sign in again from the right profile. In the author's setup this happened once on the first day.
Two folders signed in to the same account stop the account picker from choosing at all, by design.

## What never to do

- Never read the credential store, a Keychain entry or a credentials file to "check" a sign-in.
  `claude auth status` is the check.
- Never paste the sign-in URL anywhere shared; it is short-lived, but it is yours.
