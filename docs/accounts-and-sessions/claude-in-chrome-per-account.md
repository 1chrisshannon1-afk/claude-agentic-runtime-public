# Claude in Chrome: one Chrome profile per account

[Back to the guide](README.md)

## The constraint

The Claude in Chrome extension connects only to Claude Code signed in to the same claude.ai account and
organisation, and nothing follows an account switch
([code.claude.com/docs/en/chrome](https://code.claude.com/docs/en/chrome)). After a switch, a browser
signed in to the old account simply shows as not connected.

## The setup

```mermaid
flowchart LR
    subgraph Chrome
        P1["Profile A<br/>extension signed in to account 1"]
        P2["Profile B<br/>extension signed in to account 4"]
        P3["Profile C<br/>extension signed in to account 5"]
    end
    CC["Claude Code<br/>(signed in to account 5)"] -->|connects only to| P3
    M["chrome-profiles.json<br/>{account: profile folder}"] -->|on a switch: open| P3
```

- One Chrome profile per account, each with the extension signed in to that account.
- A small map, `~/.claude/state/chrome-profiles.json`, holds `{account email: Chrome profile folder}`.
  On an account switch the Remote Control watch opens the mapped profile at claude.ai, so its extension
  connects (`open_chrome_profile` in `live/lib/remote_control.py`). An unmapped account is
  logged, never an error.

## What macOS does not allow

A script cannot list Chrome's profiles: reading `~/Library/Application Support/Google/Chrome/` answers
"Operation not permitted" under macOS privacy protection. So a profile folder cannot be matched to its
account automatically. On the first day, profile folders a session created turned out to be signed in to
other accounts, and the map was cut back to the one profile that had been checked.

**So, until each profile is confirmed: keep each account's Chrome window open**, so its extension stays
connected, and add a map line only for a profile you have checked by hand.

## How it was tested

For each account folder, a print-mode session with Chrome enabled was asked to list the browsers it can
see:

```sh
CLAUDE_CONFIG_DIR=~/.claude-acct-<label> claude -p --chrome \
  "Call list_connected_browsers and print what it returns."
```

The answer lists only browsers connected to that account. On the first day: one account saw its own
browser, with a device id different from the main account's; two saw none until their extension was
signed in; two could not be tested while their weekly limits were spent.
