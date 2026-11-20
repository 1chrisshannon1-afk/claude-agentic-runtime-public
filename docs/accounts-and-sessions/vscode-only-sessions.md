# Sessions open only as VS Code tabs

[Back to the guide](README.md) · code: `live/hooks/no-terminal-sessions.py`

## Why

A lane started in Terminal was invisible beside the VS Code tabs the author works in, and after the next
account switch it had lost Remote Control with no way back except keystrokes. The author's words: "block
from opening sessions in the mac terminal. should always open new session in vs code."

## The guard

`no-terminal-sessions.py` is a PreToolUse hook on the Bash tool. It refuses:

- osascript that drives Terminal or iTerm to run a command (`do script`, `write text`, keystrokes);
- `open -a Terminal` or `open -a iTerm`, and `.command` / `.tool` launchers;
- `new-lane` (the Lane Control Plane's lane launcher, an external package's, credited in the README and not in this
  repository; refusing it from the shell is ours, listed in
  Our changes) in any mode that launches a session; `--setup-only`,
  `--dry-run`, `--list`, `--doctor`, `--cleanup` and `--help` stay allowed;
- an interactive `claude` launch from the shell, wherever `claude` sits in command position: after `;`,
  `&&`, `|` or `(`, behind assignments (`FOO=bar claude`), keywords (`then`, `do`, `!`) and wrappers
  (`command`, `env`, `exec`, `nohup`, `time`, `sudo`, `nice`, `caffeinate`, `timeout`, `xargs`, `script`,
  `npx`), and inside `bash -c "..."`, `env -S`, `eval`, `$(...)`, backticks and here-documents fed to a
  shell (`bash <<EOF`, `env bash <<EOF`, `cat <<EOF | sh`).
  `claude auth`, `mcp`, `config`, `doctor`, `update`, `setup-token`, `plugin`, and any call with
  `-p`/`--print`, `--help` or `--version` stay allowed.

Reading a Terminal window's text and closing Terminal windows stay allowed. Here-document and here-string
bodies count as data, unless they are fed to osascript or reach a shell that reads its commands from an fd
(stdin, `bash -`, or a script or sourced file named `/dev/stdin` or `/dev/fd/N`). The guard follows each fd
through the redirections in order, the way the shell does: a duplication such as `0<&3` copies what fd 3 holds,
`<&-` closes, and every input redirection on one fd counts, because zsh (the shell the Bash tool runs) reads them
all in turn, and the pipe with them, so `bash <<EOF </dev/null` still runs the body. An fd the command does not
set comes from the command before it in a pipeline, else from the group, loop, subshell or function around it
(`{ bash; } <<EOF`, `cat <<EOF | while ...; do bash; done`, `f() { bash; }; f <<EOF`), else from what an earlier
`exec 3<<EOF` left open. What a command or process substitution outputs counts as code in four places: in a
string run by `eval` or `bash -c` (`eval "$(cat <<EOF ...)"`), as a script (`bash <(cat <<EOF ...)`, zsh's
`bash =(...)`), and as the command word itself (`$(cat <<EOF ...)`). A shell inside a `-c` or `eval` string that
reads the stdin it inherits (`bash -c 'cat | bash' <<EOF`) is fed the outer command's stdin. The guard splits the command into words the way the
shell does, so only a word in command position counts: quoted text, `grep new-lane`, `echo claude` and
`command -v claude` are never a launch. Checked against 186,421 past Bash commands from the author's sessions:
no exception, and it refused no command the version before the fd tracking allowed.

**Known limit:** a launcher the guard does not list (`tmux new 'claude'`, `screen claude`, a script file
that runs claude), text other than a here-document piped into a shell (`echo claude | sh`), and code carried in
a variable (`x=$(cat <<EOF ...); $x`) are not seen. A fault inside the guard allows the command rather than block ordinary work.

## Starting, sending and resuming

```mermaid
flowchart LR
    N["open 'vscode://anthropic.claude-code/open?prompt=&lt;url-encoded message&gt;'"] --> T[New VS Code tab,<br/>message typed in, not sent]
    T --> E["Press Enter<br/>(or a script presses Return)"]
    R["open 'vscode://anthropic.claude-code/open?session=&lt;session id&gt;'"] --> O[That session's tab,<br/>focused or reopened]
```

- **New session:** `open "vscode://anthropic.claude-code/open?prompt=<url-encoded first message>"`.
- **Send it:** press Enter. From a script, `rc-restore`'s typing routine given the same text presses
  Return without retyping, because the box already holds exactly that text.
- **Resume:** `open "vscode://anthropic.claude-code/open?session=<session-id>"`.
- **Close:** `/exit` does not close a VS Code tab; a person closes it.
