#!/usr/bin/env bash
# bash_gate.sh — pure-bash fast-path for the PreToolUse:Bash guard.
#
# The vast majority of Bash tool calls are NOT git/gcloud commands and have
# nothing to guard. Spawning python3 for every one of them costs ~45ms of
# interpreter start for a guaranteed allow. This gate reads the hook payload
# from stdin ONCE and, unless it could possibly be a git op or a gcloud
# identity mutation, exits 0 WITHOUT touching python — so an unrelated
# command costs ~0.
#
# Only when the payload contains 'git' (any git invocation; also once its quotes and backslashes are removed, so a word
# split as gi''t or g\it counts, see the SPLIT-GIT check), a '$' or a backtick together with a
# guarded git subcommand word (a program word the shell builds, see the BUILT-WORD arm), 'safe_commit' in any
# letter case (the scripts/safe_commit.py commit wrapper — gate 2b, GH OtherApp #nnnn), 'gcloud' (any
# gcloud invocation — #nnnn's block_gcloud_identity gate, which mutates
# the machine-wide ambient gcloud identity/ADC file exactly like git-state
# ops mutate the shared working tree), the literal 'CSA_ALLOW_GIT_STATE_OPS'
# (the inline-bypass tripwire every gate below must catch), looks like a
# `gh issue close ...` invocation (the gh_issue_close_gate fabricated-
# resolution / deploy-ancestry guard — orthogonal to the git/gcloud-focused
# gates, see pretooluse_bash.py), looks like a `gh issue create ...` or
# `gh_issue.sh create ...` invocation (issue_create_observer.py, #nnnn — the
# PURE-OBSERVER issue-creation quality gate; never denies, but
# it must still actually SEE the command to log anything), or looks like it
# could ADD an item to a protected GitHub Projects (v2) board
# (protected_board_guard, gate 5b — see pretooluse_bash.py and
# protected_board_guard.py; operator directive 2026-09-14, GH #nnnn), or
# mentions `pgrep`, `/environ` or a `ps` command word (block_process_env_listing,
# gate 1d, OtherApp #nnnn: a listing that prints a with-secret child's environment), or could
# KILL by pattern or by search (gate 1d, OtherApp #nnnn: `pkill`, `killall`, a kill fed by
# pidof/lsof/xargs, a kill of PID -1; see the PROCESS-KILL arm) do we
# pay for the single python3 spawn that runs pretooluse_bash.py — the ONE
# consolidated dispatcher for every Bash guard.
#
# Deny is expressed by the dispatcher via its JSON object. This wrapper exits 0 when it dispatches nothing, and
# otherwise exits with the dispatcher's own status (CAR-22 round 6): the dispatcher exits 0 after any decision, so a
# nonzero status means it could not start or crashed, and the template's `"onFailure": "block"` on this entry
# (settings.json) then blocks the call rather than letting it run unguarded. Every dispatch arm below ends in
# `exit $?` right after the dispatch pipeline, whose status (no pipefail) is python3's.
#
# Deliberately NOT `set -euo pipefail`: this shim runs on EVERY Bash tool call
# machine-wide, and its only job is to reach the final `exit 0` / dispatch below.
# `-e` would turn an unreadable stdin or a failing interpreter spawn into a hook
# crash on every call; `-u` and `pipefail` add failure paths with nothing to gain on
# a control flow this short. The matched-command set is pinned by
# hooks/tests/test_bash_gate_patterns.sh, which also asserts this shim stays non-strict.

# Master OFF switch first: a global no-op, no stdin read, no python.
[ "${CSA_DISABLE_HOOKS:-0}" = "1" ] && exit 0

# Read the entire payload once (it is small — a single JSON object).
payload="$(cat)"

# Fast-path: nothing below matches anywhere in the payload -> nothing any
# guard could act on -> allow immediately, no python.
#   *git*                    — any git invocation (gates 1/1b/2/3/3b/3c/4/6).
#   *gcloud*                 — any gcloud invocation (gate 1c). A plain
#                              substring match, same posture as *git* —
#                              gcloud has no comparably common false-positive-
#                              prone substring the way "gh" alone would (see
#                              below), so a bare substring is proportionate.
#   *CSA_ALLOW_GIT_STATE_OPS*  — the inline-bypass tripwire every gate above
#                              must catch regardless of which gate it rides in on.
#   *gh*issue*close*         — a `gh ... issue ... close` shape (gate 5,
#                              gh_issue_close_gate). Intentionally narrow
#                              (requires all three tokens, in order) rather
#                              than a bare `*gh*` — that would spawn python
#                              for every ordinary command containing "gh" as
#                              a substring (e.g. "high", "though") and defeat
#                              this fast-path's purpose.
#   *gh*project*             — a `gh project ...` invocation — item-add,
#                              item-create, item-edit, view, etc. (gate 5b,
#                              shape (a); reads are let through to python too
#                              since the arm can't cheaply distinguish them,
#                              but pbg.decide() itself allows a read — this
#                              only costs one python spawn, never a false
#                              deny). Same "all tokens present, in order"
#                              narrowing as the issue*close arm above, for
#                              the identical "gh" substring reason.
#   *addProjectV2*           — the GraphQL add-item/draft-issue mutation
#                              names themselves (gate 5b, shape (b):
#                              `addProjectV2ItemById` / `addProjectV2DraftIssue`).
#                              Distinctive enough on its own (no plausible
#                              false-positive substring) to match without
#                              also requiring "gh" or "api".
#   *--add-project* | *--project=* | *"--project"*
#                             — the `--project`/`--add-project` flag shapes
#                              `gh issue|pr create/edit` and `gh_issue.sh`
#                              use to target a board (gate 5b, shapes (c)/(d)).
#                              Narrow flag-literal matches, not a bare *gh*,
#                              so an unrelated command mentioning "project" in
#                              prose text alone still needs the actual flag
#                              spelling to route to python.
#   *gh*create*-p* | *gh*edit*-p*
#                             — the SHORT `-p` spelling of `--project` that
#                              `gh issue create`/`gh issue edit`/`gh pr
#                              create`/`gh pr edit` also document (`-p,
#                              --project title`) — gate 5b shape (c). A bare
#                              `*-p*` alone would match nearly every payload
#                              (any word containing "p"), so this requires
#                              both `gh` AND `create`/`edit` to also appear,
#                              in that relative order, before it counts —
#                              same "all tokens present, in order" narrowing
#                              as the `*gh*issue*close*`/`*gh*project*` arms
#                              above, for the identical substring-collision
#                              reason.
#   *gh*issue*create*
#                             — a `gh ... issue ... create` shape. This also
#                              covers this runtime's own `gh_issue.sh create`
#                              helper under ANY path prefix (issue_create_
#                              observer.py, #nnnn): the filename `gh_issue.sh`
#                              itself holds `gh`, then `issue`, so a payload
#                              with `gh_issue.sh ... create` already satisfies
#                              "gh, then issue, then create, in order". An
#                              earlier explicit `*gh_issue.sh*create*` arm
#                              could therefore never match anything this arm
#                              missed (shellcheck SC2221/SC2222); it was
#                              removed with the matched set unchanged, which
#                              hooks/tests/test_bash_gate_patterns.sh pins.
#                              Same "all tokens present, in order" narrowing
#                              as the `*gh*issue*close*` arm above.
#   *[Ss][Aa][Ff][Ee]_[Cc][Oo][Mm][Mm][Ii][Tt]*
#                            — the Product commit wrapper scripts/safe_commit.py (gate 2b,
#                              block_commit_wrapper, GH OtherApp #nnnn). It runs git
#                              itself, so a payload invoking it holds no 'git' token and no
#                              other arm matched: gates 3/3b/3c/4 were skipped and no
#                              enforcement row was written. A plain substring, same posture
#                              as *git* and *gcloud*: the name is distinctive, and a mere
#                              mention (cat/grep/pytest of the file) costs one python spawn
#                              whose gate then allows it. Spelled as a bracket glob so it
#                              matches CASE-INSENSITIVELY WITHOUT nocasematch (that would
#                              widen every other arm in this case): this machine's volume is
#                              case-insensitive, so `Safe_Commit.py` runs the wrapper too.
#                              Keep in step with pretooluse_bash._invokes_commit_wrapper's
#                              lower-cased "safe_commit" prefilter.
#   *[Rr][Mm]\ -*[rR]* | ... | *-delete*
#                            — a possibly-recursive `rm` (rm_scratch_gate, gate 9), any case: `rm ` + a flag
#                              word holding r/R, --recursive, `rm<TAB>` (JSON `rm\t`), the quote and
#                              backslash spellings r\m, r''m, r""m, 'rm', "rm", and `find ... -delete`.
#                              Never a bare `rm` substring: the payload's own "permission_mode" field has
#                              `rm` but none of these. Over-matching (e.g. "confirm -x r") costs one spawn.
#   *[\ \"\;\&\|\(\`\'\\]hub\ * | ... | */gt\ *
#                            — the hub and gt PR clients (gate 7's protected-target check, CAR-22 plan 6c,
#                              Table E rows E-3b and E-4b): `hub pull-request`, `hub push`, `gt submit`, `gt ss`.
#                              Neither names git or gh, so no other arm sends them. Bounded the way the gh arm is:
#                              the word starts the payload's command text or follows a blank, a quote, a
#                              separator, a backslash, a JSON newline (\n) or a `/` (a path such as /opt/x/hub),
#                              and a space follows it. There is no bare *hub* or *gt*: "github" is already sent by
#                              *git*, and "length", "strength" and `[ 1 -gt 0 ]` stay a fast allow.
#   *[\ \"\;\&\|\(\`\'\\=:/]main[...]* | ... | *$'\n'SUBMIT[...]*
#                            — the PR words main, master, pull-request, pr and submit (gate 7, E-9's word rule,
#                              CAR-22 plan 6c addendum O4 and 6d): an unrecognised PR client that names a
#                              protected branch or a PR verb (`newtool pull-request -b main`, `y --base=main`,
#                              `z push origin/main`). Bounded on both sides: preceded by a blank, a quote, a
#                              separator, a backslash, `=`, `:` or `/` (so --base=main, HEAD:main, origin/main
#                              and refs/heads/main are read), or by a JSON or raw newline; followed by a blank,
#                              a quote, a separator, a backslash (a JSON \n, \t or \") or the end of the command
#                              (the payload's closing quote). There is no bare *main*: "remain", "domain",
#                              "mainly" and "submitted" stay a fast allow. Each word is spelled three ways, lower
#                              case, first letter upper and all upper (main, Main, MAIN); python reads the word
#                              case-insensitively, so another mixed case (mAin) is a reach limit of this shim
#                              alone. An E-9 program whose argument carries a word for another reason (make main,
#                              go run ./cmd/main) costs one spawn, and gate 7 asks once (the operator's O4 choice).
# P1.3 outward_action_gate arms (ask gate, pretooluse_bash.py gate 7): gh pr create/merge, gh api,
# gh release create, gh workflow run, gh repo delete, firebase, bq rm, `sh -c`/`bash -lc` wrappers
# and the pushing wrapper scripts. Over-matching only costs one python spawn; keep in step with
# outward_action_gate.FAST_PATH_TOKENS and pin in tests/test_bash_gate_patterns.sh.
# P6 write gate arms (Gate 8, pretooluse_bash.py -> write_gate_bash.py; plan P6.3). Substring floor for
# the governed-path families in knowledge/write_gate_paths.json: CLAUDE.md, memory dirs, agent_rules, the
# governed .claude SUBTREES (agents, rules, standards, oversight), primers, SKILL.md, .mdc, settings*.
# NOT a bare `.claude/`: EVERY hook payload carries transcript_path under ~/.claude/projects/, so that arm
# would have handed every Bash call to python the moment the gate went active. The last arm is the cwd
# form: a session whose cwd IS a .claude directory spells governed files relatively (`agents/x.md`); the
# JSON string value ends `/.claude"` there, and a command's own quotes are escaped (`\"`), so only a
# genuine string end matches.
# GUARDED by the activation marker so the cost is one `[ -e ]` test while the gate is inactive (marker
# absent => none of these arms can match, ever). Matching is CASE-INSENSITIVE (nocasematch, bash >= 3.1):
# this machine's volume is case-insensitive, so `claude.md` / `Settings.json` are the governed files.
# Keep in step with write_gate_bash.FAST_PATH_SUBSTRINGS; test_write_gate.py pins the two lists equal and
# tests/test_bash_gate_patterns.sh pins the behavior.
if [ -e "$HOME/.claude/.write_gate_on" ]; then
  shopt -s nocasematch
  case "$payload" in
    *CLAUDE.md* | *agent_rules* | *.claude/agents* | *.claude/rules* | *.claude/standards* \
      | *.claude/oversight* | *_primer.md* | *SKILL.md* | *.mdc* | *settings* \
      | */memory* | *memory/* | */.claude\"* \
      | *knowledge/contract* | *contract_history* | *oversight_roster* | *oversight_install* | *agent_registry_history* | *review-ladder* | *agent_pacer* | *playwright_toolset_pin* | *knowledge/archive*)
      shopt -u nocasematch
      printf '%s' "$payload" | python3 "$HOME/.claude/hooks/pretooluse_bash.py"
      exit $?
      ;;
  esac
  shopt -u nocasematch
fi

# BUILT-WORD arm (#nnnn cycle 2, B1; GH #nnnn). A program word the shell builds (`$G checkout main`,
# `{$G,reset,--hard,HEAD}`, a `${x}` or a backtick pair spliced into the word `git`, `G=gi; ${G}t merge x`) holds no
# literal `git`, so the `*git*` arm below never saw it and the dispatcher (whose gates 1 and 2c DO read such a word)
# was never run. This arm hands the payload to python when it holds a `$` or a backtick (a word the shell builds needs
# one of the two; a bare brace list `{git,reset}` holds the literal word, which the main arm catches) AND a git
# subcommand word the gates guard: the state verbs of gate 1 (reset checkout switch stash rebase worktree restore
# clean), `push`, `commit`, `branch`, `add` (gates 1, 2, 3 and 7) and the landing verbs of gate 2c (merge pull revert
# read-tree update-ref commit-tree symbolic-ref cherry-pick, and `am` only as a whole word: a bare `am` is in many
# other words). The verb is looked for in a copy of the payload with its quotes and backslashes removed, so a verb
# split by quotes (res''et) is found like `reset`. Over-matching (a `$HOME` command that says "address") costs one
# python spawn whose gates then allow it; a verb that stops matching waives the guard for that shape. Pinned row by row
# in tests/test_bash_gate_patterns.sh and end to end (the real dispatcher behind this shim, every program-word shape
# in every wrapper) in tests/test_block_branch_ops.py.
case "$payload" in
  *\$* | *\`*)
    # tr, not ${payload//[\'\"\\]/}: that substitution is quadratic on bash 3.2 (GH #nnnn: 0.39 s at 2 KB, 2.9 s at
    # 4 KB, 22 s at 8 KB for a payload with a `$`), and a failed tr dispatches (never a silent allow).
    unquoted="$(printf '%s' "$payload" | LC_ALL=C tr -d "'\"\\\\")" || {
      printf '%s' "$payload" | python3 "$HOME/.claude/hooks/pretooluse_bash.py"
      exit $?
    }
    case "$unquoted" in
      *reset* | *checkout* | *switch* | *stash* | *rebase* | *worktree* | *restore* | *clean* | *push* | *commit* \
        | *branch* | *add* | *merge* | *pull* | *revert* | *read-tree* | *update-ref* | *symbolic-ref* | *cherry-pick*)
        printf '%s' "$payload" | python3 "$HOME/.claude/hooks/pretooluse_bash.py"
        exit $?
        ;;
    esac
    # `am` is looked for in the raw payload: its end can be a JSON escape (`am\n`, `am\"`) that the copy above lost.
    case "$payload" in
      *[\ \;\&\|\(\`]am[\ \;\&\|\)\`\\\"$'\n'$'\t']*)
        printf '%s' "$payload" | python3 "$HOME/.claude/hooks/pretooluse_bash.py"
        exit $?
        ;;
    esac
    ;;
esac

case "$payload" in
  *git* | *gcloud* | *CSA_ALLOW_GIT_STATE_OPS* | *gh*issue*close* | *gh*project* \
    | *addProjectV2* | *--add-project* | *--project=* | *"--project"* \
    | *gh*create*-p* | *gh*edit*-p* | *gh*issue*create* \
    | *[\ \"\;\&\|\(\`\'\\]gh\ * | *\\ngh\ * | *$'\n'gh\ * | */gh\ * | *firebase* | *bq*rm* \
    | *\\tgh\ * | *$'\t'gh\ * | *[\ \"\;\&\|\(\`\'\\/]gh\\t* | *\\ngh\\t* | *\\tgh\\t* | *[\ \"\;\&\|\(\`\'\\/]gh$'\t'* | *$'\n'gh$'\t'* | *$'\t'gh$'\t'* \
    | *[\ \"\;\&\|\(\`\'\\]hub\ * | *\\nhub\ * | *$'\n'hub\ * | */hub\ * \
    | *\\thub\ * | *$'\t'hub\ * | *[\ \"\;\&\|\(\`\'\\/]hub\\t* | *\\nhub\\t* | *\\thub\\t* | *[\ \"\;\&\|\(\`\'\\/]hub$'\t'* | *$'\n'hub$'\t'* | *$'\t'hub$'\t'* \
    | *[\ \"\;\&\|\(\`\'\\]gt\ * | *\\ngt\ * | *$'\n'gt\ * | */gt\ * \
    | *\\tgt\ * | *$'\t'gt\ * | *[\ \"\;\&\|\(\`\'\\/]gt\\t* | *\\ngt\\t* | *\\tgt\\t* | *[\ \"\;\&\|\(\`\'\\/]gt$'\t'* | *$'\n'gt$'\t'* | *$'\t'gt$'\t'* \
    | *[\ \"\;\&\|\(\`\'\\=:/]main[\ \"\;\&\|\)\`\'\\$'\n'$'\t']* | *\\nmain[\ \"\;\&\|\)\`\'\\$'\n'$'\t']* | *$'\n'main[\ \"\;\&\|\)\`\'\\$'\n'$'\t']* | *\\tmain[\ \"\;\&\|\)\`\'\\$'\n'$'\t']* | *$'\t'main[\ \"\;\&\|\)\`\'\\$'\n'$'\t']* \
    | *[\ \"\;\&\|\(\`\'\\=:/]Main[\ \"\;\&\|\)\`\'\\$'\n'$'\t']* | *\\nMain[\ \"\;\&\|\)\`\'\\$'\n'$'\t']* | *$'\n'Main[\ \"\;\&\|\)\`\'\\$'\n'$'\t']* | *\\tMain[\ \"\;\&\|\)\`\'\\$'\n'$'\t']* | *$'\t'Main[\ \"\;\&\|\)\`\'\\$'\n'$'\t']* \
    | *[\ \"\;\&\|\(\`\'\\=:/]MAIN[\ \"\;\&\|\)\`\'\\$'\n'$'\t']* | *\\nMAIN[\ \"\;\&\|\)\`\'\\$'\n'$'\t']* | *$'\n'MAIN[\ \"\;\&\|\)\`\'\\$'\n'$'\t']* | *\\tMAIN[\ \"\;\&\|\)\`\'\\$'\n'$'\t']* | *$'\t'MAIN[\ \"\;\&\|\)\`\'\\$'\n'$'\t']* \
    | *[\ \"\;\&\|\(\`\'\\=:/]master[\ \"\;\&\|\)\`\'\\$'\n'$'\t']* | *\\nmaster[\ \"\;\&\|\)\`\'\\$'\n'$'\t']* | *$'\n'master[\ \"\;\&\|\)\`\'\\$'\n'$'\t']* | *\\tmaster[\ \"\;\&\|\)\`\'\\$'\n'$'\t']* | *$'\t'master[\ \"\;\&\|\)\`\'\\$'\n'$'\t']* \
    | *[\ \"\;\&\|\(\`\'\\=:/]Master[\ \"\;\&\|\)\`\'\\$'\n'$'\t']* | *\\nMaster[\ \"\;\&\|\)\`\'\\$'\n'$'\t']* | *$'\n'Master[\ \"\;\&\|\)\`\'\\$'\n'$'\t']* | *\\tMaster[\ \"\;\&\|\)\`\'\\$'\n'$'\t']* | *$'\t'Master[\ \"\;\&\|\)\`\'\\$'\n'$'\t']* \
    | *[\ \"\;\&\|\(\`\'\\=:/]MASTER[\ \"\;\&\|\)\`\'\\$'\n'$'\t']* | *\\nMASTER[\ \"\;\&\|\)\`\'\\$'\n'$'\t']* | *$'\n'MASTER[\ \"\;\&\|\)\`\'\\$'\n'$'\t']* | *\\tMASTER[\ \"\;\&\|\)\`\'\\$'\n'$'\t']* | *$'\t'MASTER[\ \"\;\&\|\)\`\'\\$'\n'$'\t']* \
    | *[\ \"\;\&\|\(\`\'\\=:/]pull-request[\ \"\;\&\|\)\`\'\\$'\n'$'\t']* | *\\npull-request[\ \"\;\&\|\)\`\'\\$'\n'$'\t']* | *$'\n'pull-request[\ \"\;\&\|\)\`\'\\$'\n'$'\t']* | *\\tpull-request[\ \"\;\&\|\)\`\'\\$'\n'$'\t']* | *$'\t'pull-request[\ \"\;\&\|\)\`\'\\$'\n'$'\t']* \
    | *[\ \"\;\&\|\(\`\'\\=:/]Pull-request[\ \"\;\&\|\)\`\'\\$'\n'$'\t']* | *\\nPull-request[\ \"\;\&\|\)\`\'\\$'\n'$'\t']* | *$'\n'Pull-request[\ \"\;\&\|\)\`\'\\$'\n'$'\t']* | *\\tPull-request[\ \"\;\&\|\)\`\'\\$'\n'$'\t']* | *$'\t'Pull-request[\ \"\;\&\|\)\`\'\\$'\n'$'\t']* \
    | *[\ \"\;\&\|\(\`\'\\=:/]PULL-REQUEST[\ \"\;\&\|\)\`\'\\$'\n'$'\t']* | *\\nPULL-REQUEST[\ \"\;\&\|\)\`\'\\$'\n'$'\t']* | *$'\n'PULL-REQUEST[\ \"\;\&\|\)\`\'\\$'\n'$'\t']* | *\\tPULL-REQUEST[\ \"\;\&\|\)\`\'\\$'\n'$'\t']* | *$'\t'PULL-REQUEST[\ \"\;\&\|\)\`\'\\$'\n'$'\t']* \
    | *[\ \"\;\&\|\(\`\'\\=:/]pr[\ \"\;\&\|\)\`\'\\$'\n'$'\t']* | *\\npr[\ \"\;\&\|\)\`\'\\$'\n'$'\t']* | *$'\n'pr[\ \"\;\&\|\)\`\'\\$'\n'$'\t']* | *\\tpr[\ \"\;\&\|\)\`\'\\$'\n'$'\t']* | *$'\t'pr[\ \"\;\&\|\)\`\'\\$'\n'$'\t']* \
    | *[\ \"\;\&\|\(\`\'\\=:/]Pr[\ \"\;\&\|\)\`\'\\$'\n'$'\t']* | *\\nPr[\ \"\;\&\|\)\`\'\\$'\n'$'\t']* | *$'\n'Pr[\ \"\;\&\|\)\`\'\\$'\n'$'\t']* | *\\tPr[\ \"\;\&\|\)\`\'\\$'\n'$'\t']* | *$'\t'Pr[\ \"\;\&\|\)\`\'\\$'\n'$'\t']* \
    | *[\ \"\;\&\|\(\`\'\\=:/]PR[\ \"\;\&\|\)\`\'\\$'\n'$'\t']* | *\\nPR[\ \"\;\&\|\)\`\'\\$'\n'$'\t']* | *$'\n'PR[\ \"\;\&\|\)\`\'\\$'\n'$'\t']* | *\\tPR[\ \"\;\&\|\)\`\'\\$'\n'$'\t']* | *$'\t'PR[\ \"\;\&\|\)\`\'\\$'\n'$'\t']* \
    | *[\ \"\;\&\|\(\`\'\\=:/]submit[\ \"\;\&\|\)\`\'\\$'\n'$'\t']* | *\\nsubmit[\ \"\;\&\|\)\`\'\\$'\n'$'\t']* | *$'\n'submit[\ \"\;\&\|\)\`\'\\$'\n'$'\t']* | *\\tsubmit[\ \"\;\&\|\)\`\'\\$'\n'$'\t']* | *$'\t'submit[\ \"\;\&\|\)\`\'\\$'\n'$'\t']* \
    | *[\ \"\;\&\|\(\`\'\\=:/]Submit[\ \"\;\&\|\)\`\'\\$'\n'$'\t']* | *\\nSubmit[\ \"\;\&\|\)\`\'\\$'\n'$'\t']* | *$'\n'Submit[\ \"\;\&\|\)\`\'\\$'\n'$'\t']* | *\\tSubmit[\ \"\;\&\|\)\`\'\\$'\n'$'\t']* | *$'\t'Submit[\ \"\;\&\|\)\`\'\\$'\n'$'\t']* \
    | *[\ \"\;\&\|\(\`\'\\=:/]SUBMIT[\ \"\;\&\|\)\`\'\\$'\n'$'\t']* | *\\nSUBMIT[\ \"\;\&\|\)\`\'\\$'\n'$'\t']* | *$'\n'SUBMIT[\ \"\;\&\|\)\`\'\\$'\n'$'\t']* | *\\tSUBMIT[\ \"\;\&\|\)\`\'\\$'\n'$'\t']* | *$'\t'SUBMIT[\ \"\;\&\|\)\`\'\\$'\n'$'\t']* \
    | *[Rr][Mm]\ -*[rR]* | *[Rr][Mm]\ *\ -*[rR]* | *[Rr][Mm]\ *--recursive* | *[Rr][Mm]\\t* | *[Rr][Mm]$'\t'* \
    | *r\\\\m* | *r\'\'m* | *r\\\"\\\"m* | *\'[Rr][Mm]\'* | *\\\"[Rr][Mm]\\\"* | *-delete* | *sh\ -c* | *sh\ -[a-z]c* | *mk_release_pr* | *deploy* | *release_chain* \
    | *hotfix-to-production* | *promote* | *merge_* | *wire_push_subscription* \
    | *[Pp][Gg][Rr][Ee][Pp]* | *[Pp]\'[Gg]\'[Rr][Ee][Pp]* | */environ* | *[\ \"\;\&\|\(\`\'/][Pp][Ss][\ \'\"\\]* \
    | *\\n[Pp][Ss][\ \'\"\\]* | *\\t[Pp][Ss][\ \'\"\\]* | *$'\n'[Pp][Ss][\ \'\"\\]* | *$'\t'[Pp][Ss][\ \'\"\\]* \
    | *[\ \"\;\&\|\(\`\'/][Pp][Ss]$'\t'* | *$'\n'[Pp][Ss]$'\t'* | *$'\t'[Pp][Ss]$'\t'* \
    | *[Ss][Aa][Ff][Ee]_[Cc][Oo][Mm][Mm][Ii][Tt]*)
    # Possible git op, gcloud identity mutation, an inline-tripwire attempt,
    # a gh-issue-close, an issue-create (bare gh or the gh_issue.sh helper),
    # a process listing that could print a secret-holding environment (gate 1d, OtherApp #nnnn),
    # a safe_commit.py wrapper run, or a protected-board add attempt — hand the payload to the single
    # python dispatcher, which reads it on stdin and decides.
    printf '%s' "$payload" | python3 "$HOME/.claude/hooks/pretooluse_bash.py"
    exit $?
    ;;
  *)
    # PROCESS-KILL arm (OtherApp #nnnn, gate 1d). Runs ONLY for a payload no arm above dispatched: whatever already reaches
    # python never pays for it, so it is never the first cost of a git, gh or outward command.
    # The fleet rule is "kill only PIDs you started": the gate denies the pkill / killall / killall5 shapes it can read (see
    # block_process_env_listing.py for the ones it cannot), a kill whose pids come from pgrep / pidof / ps / lsof (a
    # substitution or an xargs pipeline) and a kill of PID -1. `pgrep` and a `ps` command word already reach python
    # through the arms above, so this arm adds the rest: (1) the words pkill and killall, and (2) the word kill
    # together with pidof, lsof, xargs, a -1 / -00 / -01 operand or an arithmetic expansion (`$((` or `$[`: it may compute -1). CHOICE: arms, not a bare `*kill*`. "kill" is a
    # substring of "skill", "skills" and "killed" (this repo has .claude/skills/ and SKILL.md), so a bare `*kill*` would
    # spawn python for every command that touches a skill; a plain `kill 1234`, `kill $pid` or `kill %1` has no
    # companion word and stays a fast allow.
    # LINEAR TIME is a requirement: this shim runs on every Bash call under macOS /bin/bash 3.2, where an extglob
    # `*([\'"\\])` between the letters of each word, and `${payload//x/}`, both grow quadratically with the payload (r1
    # measured 13 s at 40 KB of skill-dense prose and 21 s at 80 KB of git plus heredoc, with the hook timeout, whose
    # effect on the command is not verified, still to come). So: ONE `tr -d` fork deletes the quote and backslash
    # characters (a split p'kill', pk""ill, p\kill or "killall" becomes the plain word; the JSON escapes \" and \\ go with
    # them), then plain bracket-glob `case` patterns, each a single literal run between two stars, so every match is one
    # left-to-right pass. The bracket globs are case-insensitive without nocasematch (this volume is case-insensitive:
    # `PKILL` runs pkill). `*-0[01]*` is the operand -00 / -01 (spellings of -1); the r1 `*-0*1*` also fast-matched
    # `kill -0 1234` and needed two free stars. LC_ALL=C keeps tr and sed from refusing a byte sequence that is not UTF-8.
    # Three more passes run only when the payload holds the characters they read, each ONE sed fork (linear):
    #   (1) BEFORE the tr, for a payload with `$'`, `$"` (JSON: `$\"`) or a backslash-newline (JSON: three backslashes and an
    #       n): an ANSI-C or locale quote loses its `$` (so `k$'i'll` is the word kill), a line continuation is joined, and an
    #       ANSI-C quote that holds a backslash escape (`p$'\x6b'ill`, `$'\n'`) is replaced by the word pkill, so the
    #       payload goes to python, which decodes it; this over-matches on purpose, every `$'\n'` costs one python spawn
    #       whose gate then allows it. Without this the tr leaves `k$ill`, which pass (2) deletes as a variable.
    #   (2) INSTEAD OF a second tr, for a payload with a `$` or a backtick: deletes the parts the shell fills in (`${NAME:-default}`
    #       becomes its default, `${NAME:+alt}` its alternate and `${NAME/pat/rep}` (also `//`) its replacement, the rule run
    #       four times so a default inside a default (`${K:-${J:-pk}}ill`) is read four levels deep; `${...}`,
    #       `$(...)` four levels deep, backtick pairs, `$name`, `$1` go), THEN the quote and
    #       backslash characters, the same set the tr deletes (the order matters: in `pk$x''ill` the name ends at the quote,
    #       and the tr-first order of round 2 glued it into `$xill`). A program word built from
    #       a substitution or a variable (`p$(:)kill`, `pk${x}ill`, `k${x}ill -9 -1`, `${K:-pk}ill`) is read as the word it
    #       builds. The built word is looked for in this copy; the companion words (pidof, lsof, xargs, -1) in the copy
    #       with the expansions still in (`k$(:)ill -9 $(pidof x)` loses its pidof to the strip) AND in this copy (`kill -9
    #       -${x}1` is the operand -1 only once `${x}` is gone).
    # A tr or sed that fails dispatches to python (the gate decides); a failure never allows. Forks on a payload that reaches
    # this arm: none for one with no `$`, backtick, `'` or backslash (`ls`, `cat README.md`), one `tr` when it holds a
    # quote or backslash, one `sed` more for a `$` or backtick (the `tr` copy is the BUILT-WORD arm's `unquoted`, not a
    # second fork), one pre-pass `sed` more for an ANSI-C or locale quote or a continuation: at most three.
    # Over-matching costs one python spawn whose gate then allows it: "pkill" in prose, `kill -l $(pidof x)`, and the
    # whole-payload `*-1*` test, which also fires on a `-1` inside the session_id, transcript_path or tool_use_id
    # fields, so a payload that says "skill" and carries such a UUID spawns python for nothing. A word that stops
    # matching waives the guard for that shape. This arm hands the shapes in the gate's docstring to python and no more; it
    # does not read: a program word built from a variable the command sets (`K=pk; $K""ill x`), a brace list or a glob
    # that spells the name (`p{k,}ill`, `pk?ll`), a word a command computes (`$(echo pk)ill`), a substitution nested five
    # deep or more (`p$(a $(b $(c $(d $(e)))))kill x`: allowed here, a pinned "KNOWN MISS" row; the gate itself would
    # deny it, but this arm never hands it over). A pid that is -1 only after the shell computes it (`X=-1; kill -9 $X`,
    # `kill -9 $(echo -1)`) reaches the gate through the literal `-1`, and the gate allows it. The gate's docstring ("Not
    # handled") lists the same residuals; each is a pinned row in the tests.
    # The cost is pinned by the timing rows of tests/test_bash_gate_patterns.sh (200 KB payloads finish in 0.2 to 0.3 s
    # on this machine, the bound is 1 s); the matched set row by row there and end to end in tests/test_block_process_env_listing.py.
    kill_route() {
      # $1: the text the program words are looked for in; $2: the text the companion words are looked for in
      case "$1" in
        *[Pp][Kk][Ii][Ll][Ll]* | *[Kk][Ii][Ll][Ll][Aa][Ll][Ll]*) return 0 ;;
        *[Kk][Ii][Ll][Ll]*)
          case "$2" in
            *[Pp][Ii][Dd][Oo][Ff]* | *[Ll][Ss][Oo][Ff]* | *[Xx][Aa][Rr][Gg][Ss]* | *-1* | *-0[01]* | *\$\(\(* | *\$\[*) return 0 ;;
          esac
          ;;
      esac
      return 1
    }
    # `pre_is_payload` is a flag local to this shim, set here and nowhere else (never read from the environment): 1 while
    # `pre` is the payload itself, which is what lets the next lines skip a fork.
    pre="$payload"
    pre_is_payload=1
    case "$payload" in
      *\$\'* | *\$\\\"* | *\\\\\\n*)
        pre="$(printf '%s' "$payload" | LC_ALL=C sed -E \
          -e $'s/\\$\'([^\']*\\\\\\\\[^\']*)\'/pkill/g' \
          -e $'s/\\$\'/\'/g' -e 's/\$\\"/\\"/g' -e 's/\\\\\\n//g')" || pre="pkill"
        pre_is_payload=0
        ;;
    esac
    # killcheck: `pre` without its quote and backslash characters. Three ways to get it, cheapest first:
    #   - `pre` is the payload and holds a `$` or a backtick: the BUILT-WORD arm above already made exactly this copy
    #     (`unquoted`, the same `tr -d`) or dispatched and exited, so it is reused. The gate is the payload's own content
    #     and the flag, never `${unquoted+x}`: an inherited environment variable of that name must not be trusted.
    #   - `pre` holds no `'` and no backslash: every `"` in it is a JSON string delimiter (a quote that belongs to the
    #     command is escaped, `\"`, and holds a backslash), none splits a word of the command, so `pre` is the copy.
    #   - otherwise one `tr` fork.
    if [ "$pre_is_payload" = 1 ]; then
      case "$payload" in
        *\$* | *\`*) killcheck="$unquoted" ;;
        *\'* | *\\*) killcheck="$(printf '%s' "$pre" | LC_ALL=C tr -d "'\"\\\\")" || killcheck="pkill" ;;
        *) killcheck="$pre" ;;
      esac
    else
      case "$pre" in
        *\'* | *\\*) killcheck="$(printf '%s' "$pre" | LC_ALL=C tr -d "'\"\\\\")" || killcheck="pkill" ;;
        *) killcheck="$pre" ;;
      esac
    fi
    # SPLIT-GIT check (CAR-22 M1). A git word split by quotes or a backslash (`gi''t push`, `g\it push`, `"gi"t push`)
    # holds no literal `git`, so the main arm above missed it, and with no `$` or backtick the BUILT-WORD arm never ran:
    # it fell to here and exited 0, and the template has no push ask entry behind gate 7 since CAR-22. So the payload
    # goes to the dispatcher when its unquoted copy contains `git`. That copy is `killcheck`, made just above: the `tr`
    # runs only when the payload holds a `'` or a backslash, because a word split by quoting needs one of the two (a `"`
    # of the command is `\"` in the JSON payload, so it holds a backslash); a payload with neither is its own copy, and
    # it holds no `git` or the main arm would have sent it. A `$` payload reuses the BUILT-WORD arm's `unquoted`. No
    # fork is added. A failed `tr` leaves `killcheck` as "pkill", which `kill_route` below dispatches: never an allow.
    # Matched in lower case only, the same posture as the main arm's `*git*`.
    case "$killcheck" in
      *git*)
        printf '%s' "$payload" | python3 "$HOME/.claude/hooks/pretooluse_bash.py"
        exit $?
        ;;
    esac
    if kill_route "$killcheck" "$killcheck"; then
      printf '%s' "$payload" | python3 "$HOME/.claude/hooks/pretooluse_bash.py"
      exit $?
    fi
    case "$pre" in
      *\$* | *\`*)
        built="$(printf '%s' "$pre" | LC_ALL=C sed -E \
          -e 's/\$\{[A-Za-z_][A-Za-z0-9_]*(:?[-=+]|\/\/?[^}]*\/)([^}]*)\}/\2/g' \
          -e 's/\$\{[A-Za-z_][A-Za-z0-9_]*(:?[-=+]|\/\/?[^}]*\/)([^}]*)\}/\2/g' \
          -e 's/\$\{[A-Za-z_][A-Za-z0-9_]*(:?[-=+]|\/\/?[^}]*\/)([^}]*)\}/\2/g' \
          -e 's/\$\{[A-Za-z_][A-Za-z0-9_]*(:?[-=+]|\/\/?[^}]*\/)([^}]*)\}/\2/g' \
          -e 's/\$[A-Za-z_][A-Za-z0-9_]*//g' -e 's/\$[0-9@*#?!$-]//g' \
          -e 's/\$\{[^}]*\}//g' \
          -e 's/\$\([^()]*\)//g' -e 's/\$\([^()]*\)//g' -e 's/\$\([^()]*\)//g' -e 's/\$\([^()]*\)//g' \
          -e 's/`[^`]*`//g' \
          -e $'s/[\\\\"\']//g')" || built="pkill"
        # The companions are read twice: in `killcheck` (expansions still in: `k$(:)ill -9 $(pidof x)` keeps its pidof) and
        # in `built` (expansions out: `kill -9 -${x}1` is the operand -1 only once `${x}` is gone). No extra fork.
        if kill_route "$built" "$killcheck" || kill_route "$built" "$built"; then
          printf '%s' "$payload" | python3 "$HOME/.claude/hooks/pretooluse_bash.py"
          exit $?
        fi
        ;;
    esac
    exit 0
    ;;
esac
