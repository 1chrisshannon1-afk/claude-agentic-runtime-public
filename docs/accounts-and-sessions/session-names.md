# Session names: desktop, phone, and "(archive)"

[Back to the guide](README.md) · code: [`live/`](../../live/README.md)

With a dozen sessions open, names are how you tell them apart. There are two separate names, and they
are set in two separate ways.

| Where you see it | What sets it | Automatic? |
|---|---|---|
| The VS Code tab and the desktop session list | `/rename <name>` typed into the session | Yes, by the Remote Control watch |
| The phone app and claude.ai | The claude.ai session's own title | No: renamed in the browser from a printed list |

## 1. Desktop names: the lane number

Every session working in a lane is named with just the ticket number, for example `7229`. The lane comes
from the session's working folder: `<registered checkout>/.claude/worktrees/<key>-<n>[-slug]`. A session
anywhere else is never renamed.

```mermaid
flowchart TD
    S[A live session] --> L{"Folder is a lane worktree?<br/>&lt;checkout&gt;/.claude/worktrees/&lt;key&gt;-&lt;n&gt;"}
    L -- no --> X[Never renamed]
    L -- yes --> A{"Lane finished?<br/>worktree gone, or session id<br/>listed in archived.json"}
    A -- yes --> NA["Wanted: &lt;n&gt; (archive)"]
    A -- no --> NN["Wanted: &lt;n&gt;"]
    NA --> H{Already named that?}
    NN --> H
    H -- yes --> Done[Nothing typed]
    H -- no --> W{"Showing a question?<br/>Busy in Terminal?<br/>Name held by another session?"}
    W -- yes --> Skip[Skipped; reason logged]
    W -- no --> T["/rename typed in a<br/>2-second pause in your typing"]
    T --> C{"Registry shows the new name<br/>within 20 seconds?"}
    C -- yes --> OK["Done; if the session was connected,<br/>the settings toggle reconnects it"]
    C -- no --> B["Try booked: at most 3 tries,<br/>30 minutes apart"]
```

- A VS Code tab accepts `/rename` even while it is busy; a Terminal session only when idle; a session
  showing a question never.
- The timer renames one session at a time until one rename has been confirmed, and a rename that does not
  take switches the timer's renames off until a person clears it.
- By hand: `rc-restore --rename --dry-run` shows the plan and every skip reason; `rc-restore --rename`
  runs it.

## 2. Finished lanes: "(archive)"

A finished lane's session is kept open as history, renamed `<n> (archive)`. In the author's words:
"keep the lane number that is already there but then add (archive) after it. so like 1454 (archive)".

A session counts as finished when its lane's worktree folder is gone (merged and cleaned up), or when its
session id is a key in `~/.claude/state/remote-control/archived.json`. Use the file for a lane that was
re-cut into a new session, so the old session stops competing for the number. (The author's setup has an
`rc-archive` command for this; it is not shipped here, so edit the file by hand.)

A VS Code tab cannot be closed from a script (`/exit` does not close it), so a person closes finished
tabs; the "(archive)" name marks which.

## 3. Phone titles: a separate step

The phone shows each claude.ai session's own title, not the desktop name:

- a reconnect reattaches the same claude.ai session, which keeps its old title;
- VS Code's `/remote-control` takes no name;
- after an account switch every session gets a new claude.ai session, on the new account.

In the author's words: "phone session names are totally independent of names on desktop. they are never
connected. must be changed another way."

```mermaid
flowchart LR
    P["rc-title-plan"] --> L["title · claude.ai URL · branch hint · pid<br/>(one line per live session)"]
    L --> C["Claude in Chrome, in the Chrome profile<br/>signed in to the SAME account"]
    C --> E["open the URL → click the title<br/>(its button reads '..., rename session')"]
    E --> B["check the branch in the Environment panel<br/>matches the lane"]
    B --> T["select all, type the title, Enter"]
```

Do this after every account switch and after a new lane starts. It is a manual walk today; on the first
day twelve titles were set this way.
