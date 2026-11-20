# subagent_stall

Flags background subagents that stopped on a tool call nobody answered.

`agent_budget.py status` carries `stalled_subagents`: every subagent, in any session, whose latest model turn
left a tool call with no result, and whose transcript has gone 15 or more minutes without a write
(#nnnn). A call left unanswered by an earlier turn is an orphan, not a stall. Workflow agents
are included. Foreground subagents are not told apart from background ones. The list is `[]` on
any fault, and the same scan runs on its own:

```sh
python3 ~/.claude/hooks/subagent_stall.py [--idle-min 15] [--max-age-hours 6] [--json]
# STALLED 37m session=62faff4f agent=a002693a488d6ab87 Bash: cd ; rm ; mkdir [stuck on a prompt: settings permissions.ask Bash(rm -rf:*)]
```

A row whose pending call matches a `permissions.ask` rule names that rule. Rules are merged
from the user layer (`~/.claude/settings.json`) and the project layers the subagent ran under.
Those are the `.claude/settings.json` and `.claude/settings.local.json` in the nearest directory
holding either, found by walking up from the last `cwd` the transcript records. The home directory
is skipped, since its file is the user layer, and a transcript with no `cwd` gets the user layer
only (#nnnn). The match covers a `Bash(<prefix>:*)` prefix, a `Bash(<cmd> *)` glob, an exact `Bash(<cmd>)`, or a
bare tool name. It is checked against each subcommand, as split by a small shell tokenizer. A quoted string,
newlines included, stays one word; backslash-newline joins lines; and leading `NAME=value` words,
redirections and heredoc bodies are skipped. An ask rule prompts even in bypass mode, and nobody answers a prompt
inside a background subagent, so that agent will never resume. Stop it and re-dispatch it with a
brief that avoids the command. A row with no reason is a hung command or an unknown cause.

Output names only the program word of each Bash subcommand, and only when that word is a shell
keyword or builtin, a command on PATH, or an existing executable path (shown as its basename).
Any other word prints as `?`. This is an allowlist, so a construct the tokenizer misreads cannot
print payload text. A file tool (Read, Edit, Write, NotebookEdit, Grep, Glob) shows its file's
basename, and any other tool shows nothing. Arguments, values and env never appear.
The tokenizer skips comments and `$((...))`, splits backticks like `$(`, and drops a
leading reserved word (`do`, `then`, `{`, `!`, `time` ...). It does not split a `$(...)` or a
backtick inside double quotes, and it does not see through wrappers such as `sudo`, `command`
or `env`. An ask rule hidden in one of those gets no reason, but the stall itself is still
reported. The `transcript` path in
the `--json` row leads to the full call. Transcripts idle for more than 6 hours are skipped. The
scan only reads, and it exits 0 on any scan result (2 only on a bad argument).
