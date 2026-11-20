#!/usr/bin/env bash
# test_bash_gate_patterns.sh -- table test for hooks/bash_gate.sh's matched-command set.
#
# WHY THIS EXISTS: bash_gate.sh is the pure-bash fast path in front of the PreToolUse:Bash
# guard chain (pretooluse_bash.py). It reads the hook payload once and spawns the python
# dispatcher ONLY when the payload could be a git op, a gcloud identity change, the inline
# bypass tripwire, a `gh issue close`, an issue-create, or a protected-board add. Everything
# else must be allowed WITHOUT a python spawn. Two failure modes matter, and they are
# opposite: a pattern that stops matching silently waives a guard for that command shape
# (the dangerous direction); a pattern that over-matches only costs a python spawn.
#
# The linter once flagged SC2221/SC2222 on that case statement (a later alternative fully
# shadowed by an earlier one). Removing a shadowed alternative must keep the matched set
# IDENTICAL; this table is how that is proven, and it stays as the guard against a later
# edit narrowing the set by accident. The expectations are the gate's decisions as they
# stand today (route to the dispatcher vs fast-allow), checked row by row against the case
# statement's own arms, not a snapshot of whatever a rewrite happens to output.
#
# Method: run the REAL gate with a stub `python3` first on PATH and an isolated $HOME. The
# stub records that it was invoked (and with which script); the gate's decision is "dispatch"
# if the stub ran, "allow" otherwise. The real dispatcher is never run here.
#
# Env: BASH_GATE_SRC=<path> points the table at a candidate or mutant copy of the gate
# (default: ../bash_gate.sh next to this file's tests dir).
#
# Run: bash hooks/tests/test_bash_gate_patterns.sh      Exit: 0 all pass, 1 otherwise.
set -u

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
GATE="${BASH_GATE_SRC:-$HERE/../bash_gate.sh}"
[ -f "$GATE" ] || { echo "FATAL: gate not found: $GATE" >&2; exit 1; }

WORK="$(mktemp -d "${TMPDIR:-/tmp}/bash_gate_patterns.XXXXXX")" || { echo "FATAL: mktemp" >&2; exit 1; }
trap 'rm -rf "$WORK"' EXIT
mkdir -p "$WORK/bin" "$WORK/home/.claude/hooks"

# Stub interpreter: drains stdin (the gate pipes the payload in), records its argv.
cat > "$WORK/bin/python3" <<STUB
#!/bin/sh
cat > /dev/null
printf '%s\n' "\$*" >> "$WORK/dispatched"
exit 0
STUB
chmod +x "$WORK/bin/python3"

PASS=0
FAIL=0
DECISION=""
GATE_RC=0

# decide <command> [VAR=value ...]  -> sets DECISION (dispatch|allow) and GATE_RC.
decide() {
  local cmd="$1"
  shift
  local esc payload
  esc="${cmd//\\/\\\\}"
  esc="${esc//\"/\\\"}"
  # NL_JSON=1: a real hook payload is JSON, where a newline is the two characters backslash-n, never a raw newline.
  if [ "${NL_JSON:-0}" = 1 ]; then
    local bs='\'
    esc="${esc//$'\n'/${bs}n}"
  fi
  # TAB_JSON=1: likewise a tab is the two characters backslash-t in a real payload (CAR-22, round 5).
  if [ "${TAB_JSON:-0}" = 1 ]; then
    local bs='\'
    esc="${esc//$'\t'/${bs}t}"
  fi
  # Neutral scaffolding: none of these fields contains git/gcloud/gh/project, so a bare
  # `ls` row proves the envelope itself never triggers a dispatch. transcript_path is a REAL field of every
  # hook payload (under ~/.claude/projects/); it must never be what dispatches a command (P6 review finding 2).
  # GATE_CWD lets a row place the session in a different cwd.
  payload="{\"session_id\":\"s1\",\"transcript_path\":\"/home/u/.claude/projects/-x/s1.jsonl\",\"cwd\":\"${GATE_CWD:-/work/proj}\",\"hook_event_name\":\"PreToolUse\",\"tool_name\":\"Bash\",\"tool_input\":{\"command\":\"$esc\"}}"
  rm -f "$WORK/dispatched"
  printf '%s' "$payload" \
    | env -u CSA_DISABLE_HOOKS env "$@" HOME="$WORK/home" PATH="$WORK/bin:$PATH" bash "$GATE" >/dev/null 2>&1
  GATE_RC=$?
  if [ -e "$WORK/dispatched" ]; then DECISION="dispatch"; else DECISION="allow"; fi
}

# row <expected> <command> <why> [VAR=value ...]
row() {
  local want="$1" cmd="$2" why="$3"
  shift 3
  decide "$cmd" "$@"
  if [ "$DECISION" = "$want" ] && [ "$GATE_RC" -eq 0 ]; then
    PASS=$((PASS + 1))
    printf '  PASS  %-8s %s  [%s]\n' "$want" "$cmd" "$why"
  else
    FAIL=$((FAIL + 1))
    printf '  FAIL  want=%s got=%s rc=%s  %s  [%s]\n' "$want" "$DECISION" "$GATE_RC" "$cmd" "$why"
  fi
}

echo "controls -- commands no guard acts on must fast-allow (no python spawn)"
row allow 'ls -la' 'plain listing'
row allow 'echo hello' 'plain echo'
row allow 'npm test' 'unrelated tool'
row allow 'python3 -m pytest hooks/tests -q' 'unrelated python'
row dispatch $'cd /r\ngh pr merge 1' 'gh on its own line (JSON backslash-n)'
row dispatch 'echo `gh pr merge 1`' 'gh inside backticks'
row dispatch 'echo $(gh pr merge 1)' 'gh inside $()'
row allow 'echo high though' '"gh" only as a substring of ordinary words'
row allow 'echo project plan' '"project" in prose without gh'
row allow 'python3 -m pytest -p no:cacheprovider create' '-p and create but no gh token'
row dispatch 'gh close issue' 'gh word now always reaches python; the issue-close gate itself ignores out-of-order tokens'
row allow 'bash scripts/gh_issue.sh resolve 5' 'gh_issue.sh without create or close'
row allow 'bash scripts/gh_issue.sh transition 5 --column Done' 'gh_issue.sh transition'

echo "recursive rm (rm_scratch_gate, gate 9)"
row dispatch 'rm -rf /tmp/x' 'rm -rf'
row dispatch 'rm -fr build' 'rm -fr'
row dispatch 'rm -Rf build' 'rm -Rf'
row dispatch 'rm -r -f build' 'rm -r -f'
row dispatch 'rm --recursive --force build' 'rm --recursive'
row dispatch 'rm build -r' 'flag after operand'
row dispatch 'xargs rm -rf' 'xargs rm -rf'
row dispatch 'RM -rf build' 'upper-case RM'
row dispatch '/bin/rm -rf build' 'absolute path'
row dispatch 'r\m -rf build' 'backslash inside the word'
row dispatch "'rm' -rf build" 'single-quoted rm'
row dispatch '"rm" -rf build' 'double-quoted rm'
row dispatch "r''m -rf build" 'empty quotes inside the word'
row dispatch 'r""m -rf build' 'empty double quotes inside the word'
row dispatch "$(printf 'rm\t-rf build')" 'real tab after rm'
row dispatch 'find /tmp/x -delete' 'find -delete'
# JSON-escaped tab (what a real payload carries for a TAB in the command)
decide 'placeholder'
rm -f "$WORK/dispatched"
printf '%s' '{"session_id":"s1","cwd":"/work/proj","tool_name":"Bash","tool_input":{"command":"rm\t-rf\tbuild"}}' \
  | env -u CSA_DISABLE_HOOKS env HOME="$WORK/home" PATH="$WORK/bin:$PATH" bash "$GATE" >/dev/null 2>&1
if [ -e "$WORK/dispatched" ]; then PASS=$((PASS + 1)); echo '  PASS  dispatch rm<JSON tab>'; else FAIL=$((FAIL + 1)); echo '  FAIL  rm<JSON tab> not dispatched'; fi
row allow 'rm file.txt' 'plain rm needs no python'
rm -f "$WORK/dispatched"
printf '%s' '{"session_id":"s1","cwd":"/work/proj","permission_mode":"bypassPermissions","tool_name":"Bash","tool_input":{"command":"ls"}}' \
  | env -u CSA_DISABLE_HOOKS env HOME="$WORK/home" PATH="$WORK/bin:$PATH" bash "$GATE" >/dev/null 2>&1
if [ -e "$WORK/dispatched" ]; then FAIL=$((FAIL + 1)); echo '  FAIL  permission_mode envelope dispatched'; else PASS=$((PASS + 1)); echo '  PASS  allow    permission_mode envelope never matches'; fi
row allow 'rm -f file.txt' 'rm -f without r'
row allow 'echo confirm now' 'rm only as substring'

echo "gh reads now reach the dispatcher (a boundary-anchored gh arm; python decides, over-match costs one spawn)"
row dispatch 'gh pr view 5' 'gh read'
row dispatch 'gh issue list' 'gh issue read'
row dispatch 'cd /x && gh secret set X' 'gh secret set after cd'
row dispatch 'gh release delete v1' 'gh release delete'
row dispatch 'gh repo create o/r' 'gh repo create'
row dispatch 'gh workflow disable ci.yml' 'gh workflow disable'
row dispatch 'bash scripts/release_chain.sh' 'release_chain wrapper'
row dispatch 'bash scripts/merge_5538.sh' 'merge_ wrapper'
row dispatch 'bash scripts/promote-prod.sh' 'promote wrapper'
row dispatch 'bash hotfix-to-production' 'hotfix wrapper'
row dispatch 'bash wire_push_subscription.sh' 'push subscription wrapper'
row allow 'echo high though' 'gh only inside ordinary words stays fast'

echo "git -- every git invocation routes to the dispatcher (state verbs, staging, commits)"
row dispatch 'git checkout main' 'state verb: checkout'
row dispatch 'git switch -c topic' 'state verb: switch'
row dispatch 'git stash' 'state verb: stash'
row dispatch 'git stash pop' 'state verb: stash pop'
row dispatch 'git reset --hard HEAD' 'state verb: reset'
row dispatch 'git rebase -i HEAD~3' 'state verb: rebase'
row dispatch 'git restore --staged a.py' 'restore, index-only form (dispatcher allows it)'
row dispatch 'git restore a.py' 'restore, working-tree form (dispatcher denies it)'
row dispatch 'git add -A' 'bulk staging: add -A'
row dispatch 'git add .' 'bulk staging: add .'
row dispatch 'git commit -a -m x' 'commit -a'
row dispatch 'git commit -m x -- a.py' 'commit with pathspec'
row dispatch 'git commit -m x' 'commit without pathspec'
row dispatch 'git worktree list' 'worktree list (allowed form)'
row dispatch 'git worktree add ../x' 'worktree add (blocked form)'
row dispatch 'git -C /repo status' 'git -C prefix'
row dispatch 'cat .gitignore' 'substring posture: "git" inside a filename'
row dispatch 'echo digital' 'substring posture: "git" inside an ordinary word'

echo "gcloud / inline tripwire"
row dispatch 'gcloud config set account someone@example.com' 'gcloud identity mutation'
row dispatch 'gcloud auth login' 'gcloud auth'
row dispatch 'CSA_ALLOW_GIT_STATE_OPS=1 true' 'inline bypass tripwire (uppercase GIT: only the tripwire arm matches)'

echo "gh issue close / create (gates 5 and the create observer)"
row dispatch 'gh issue close 12 --comment x' 'gh issue close'
row dispatch 'gh --repo o/r issue close 12' 'gh issue close, flags between tokens'
row dispatch 'bash scripts/gh_issue.sh close 12' 'helper close: gh_issue.sh close (gh..issue..close)'
row dispatch 'gh issue create --title t' 'gh issue create'
row dispatch 'gh_issue.sh create --title t' 'helper create, bare name'
row dispatch '/opt/x/bin/gh_issue.sh create --related 5' 'helper create, any path prefix'
row dispatch './gh_issue.sh    create --title t' 'helper create, extra spaces'
row dispatch 'bash ~/.claude/scripts/gh_issue.sh --force-new create' 'helper create, flag before verb'

echo "outward actions (gate 7, ask): every shape must reach the dispatcher"
row dispatch 'gh pr create --title t' 'gh pr create'
row dispatch 'gh pr merge 5 --squash' 'gh pr merge'
row dispatch 'gh api -X POST repos/o/r/issues' 'gh api mutating'
row dispatch 'gh api repos/o/r/pulls' 'gh api read (python decides; over-match is fine)'
row dispatch 'gh release create v1' 'gh release create'
row dispatch 'gh workflow run ci.yml' 'gh workflow run'
row dispatch 'gh repo delete o/r --yes' 'gh repo delete'
row dispatch 'firebase deploy --only hosting' 'firebase deploy'
row dispatch 'bq rm -f -t ds.t' 'bq rm'
row dispatch "bash -c 'gh pr merge 5'" 'bash -c wrapper'
row dispatch 'bash -lc "cd x && gh pr merge 5"' 'bash -lc wrapper'
row dispatch 'python3 scripts/mk_release_pr.py --x' 'release PR wrapper'
row dispatch 'bash scripts/deploy-fee-intake.sh' 'deploy wrapper'

echo "PR clients gate 7 reads with no git or gh word (CAR-22 plan 6c, O4, 6d): hub, gt and the PR words, bounded"
row dispatch 'hub pull-request' 'hub pull-request (E-3b)'
row dispatch 'hub push origin main' 'hub push'
row dispatch '/opt/x/hub push' 'hub by absolute path'
row dispatch 'cd /r && hub pull-request -b feat/x' 'hub after a separator'
row dispatch 'gt submit' 'gt submit (E-4b)'
row dispatch 'gt ss' 'gt ss'
row dispatch 'echo `gt submit`' 'gt inside backticks'
row allow 'echo length' '"gt" only inside a word'
row allow '[ 1 -gt 0 ]' 'the -gt test operator'
row allow 'strength' '"gt" inside a word'
row allow 'echo hubris' '"hub" inside a word'
row dispatch 'newtool pull-request -b main' 'PR verb and a protected branch word (E-9)'
row dispatch 'x submit' 'submit as the last word of the command'
row dispatch 'y --base=main' 'main after ='
row dispatch 'z push origin/main' 'main after /'
row dispatch 'z push HEAD:main' 'main after :'
row dispatch 'z push refs/heads/master' 'master after /'
row dispatch 'newtool pr create' 'pr verb'
row dispatch 'newtool create --base "main"' 'a quoted main (JSON \")'
row dispatch 'newtool create --base main; ls' 'main before a separator'
row dispatch 'NEWTOOL PR --BASE=MAIN' 'all upper case'
row dispatch 'Newtool Pr --base=Main' 'first letter upper'
row dispatch $'cd /r\nsubmit' 'submit on its own line (raw newline)'
NL_JSON=1 row dispatch $'cd /r\nsubmit' 'submit on its own line (JSON backslash-n)'
# CAR-22 round 5 (Codex): a tab is a valid separator, and the payload carries it as backslash-t.
TAB_JSON=1 row dispatch $'gt\tsubmit' 'gt then a tab (JSON backslash-t)'
TAB_JSON=1 row dispatch $'gt\tss' 'gt ss with a tab (JSON backslash-t)'
TAB_JSON=1 row dispatch $'hub\tpull-request' 'hub then a tab (JSON backslash-t)'
TAB_JSON=1 row dispatch $'gh\tpr merge 12' 'gh then a tab (JSON backslash-t)'
TAB_JSON=1 row dispatch $'cd /r &&\tgt submit' 'a tab before gt (JSON backslash-t)'
TAB_JSON=1 row dispatch $'x\tsubmit' 'a tab before submit (JSON backslash-t)'
TAB_JSON=1 row dispatch $'newtool create --base\tmain' 'a tab before main (JSON backslash-t)'
row dispatch $'gt\tsubmit' 'gt then a raw tab'
row dispatch $'x\tsubmit' 'a raw tab before submit'
TAB_JSON=1 row allow $'echo\tlength' '"gt" only inside a word, after a tab'
TAB_JSON=1 row allow $'echo\tsubmitted' '"submit" at the start of a word, after a tab'
row allow 'echo remain' '"main" inside a word'
row allow 'domain' '"main" inside a word'
row allow 'mainly' '"main" at the start of a word'
row allow 'submitted' '"submit" at the start of a word'
row allow 'echo print' '"pr" at the start of a word'
row allow 'echo prmain' 'two words run together'
row allow 'echo mAin' 'a mixed case the shim does not spell (reach limit; python reads it case-insensitively)'

echo "protected-board add shapes (gate 5b)"
row dispatch 'gh project item-add 1 --owner o --url u' 'gh project'
row dispatch "gh api graphql -f query='mutation{addProjectV2ItemById(input:{})}'" 'addProjectV2 mutation'
row dispatch 'somecmd addProjectV2DraftIssue' 'addProjectV2 alone (no gh needed)'
row dispatch 'gh issue edit 5 --add-project Board' '--add-project flag'
row dispatch 'gh pr create --project=Board --title x' '--project= flag'
row dispatch 'somecmd --project Board' '--project flag, no gh at all'
row dispatch 'gh pr create -p Board --title x' 'short -p on gh create (only the *gh*create*-p* arm)'
row dispatch 'gh pr edit 3 -p Board' 'short -p on gh edit (only the *gh*edit*-p* arm)'

echo "commit wrapper arm (gate 2b, GH OtherApp #nnnn): scripts/safe_commit.py spawns git itself, so no git token reaches the gate"
row dispatch 'python3 scripts/safe_commit.py -m x -- a.py' 'wrapper invoked through python3 (no git token in the payload)'
row dispatch 'cd /r && python3 scripts/safe_commit.py -F /tmp/m -- a.py' 'wrapper after a cd'
row dispatch "bash -c 'python3 scripts/safe_commit.py -m x -- a.py'" 'wrapper nested in bash -c'
row dispatch 'python -m scripts.safe_commit -m x -- a.py' 'wrapper through -m'
row dispatch 'scripts/safe_commit.py -m x -- a.py' 'wrapper executed directly (shebang)'
row dispatch 'python3 scripts/Safe_Commit.py -m x -- a.py' 'case-variant name routes: the volume is case-insensitive, so it runs the wrapper'
row dispatch 'PYTHON3 SCRIPTS/SAFE_COMMIT.PY -m x -- a.py' 'upper-case name routes (case-insensitive arm, not nocasematch)'
row dispatch "bash <<< 'python3 scripts/safe_commit.py -m x -- a.py'" 'wrapper fed to bash as a here-string'
row dispatch 'python3 -- scripts/safe_commit.py -m x -- a.py' 'wrapper behind the end-of-options marker'
row dispatch 'cat scripts/safe_commit.py' 'a mere mention routes too: the dispatcher allows it, over-match costs one spawn'
row dispatch 'python3 -m pytest scripts/tests/test_safe_commit.py -q' 'testing the wrapper routes too; the dispatcher allows it'
row allow 'python3 scripts/safe-commit.py' 'near-miss spelling (hyphen) is not the wrapper: fast-allow'
row allow 'python3 scripts/Safe-Commit.py' 'case-variant near-miss (hyphen) is still not the wrapper: fast-allow'
row allow 'echo SAFE COMMIT' 'a space is not the underscore: the case-insensitive arm does not widen into prose'
row allow 'safe_commit.py' 'CSA_DISABLE_HOOKS=1 beats the wrapper arm' CSA_DISABLE_HOOKS=1

echo "P6 write gate arms (gate 8): reach the dispatcher ONLY while the activation marker exists"
# decide() runs the gate under an isolated HOME, so the marker is created/removed there per row.
touch_marker() { mkdir -p "$WORK/home/.claude"; : > "$WORK/home/.claude/.write_gate_on"; }
rm_marker() { rm -f "$WORK/home/.claude/.write_gate_on"; }
for c in 'echo x > CLAUDE.md' 'echo x >> /r/memory/MEMORY.md' 'cp a /r/departments/agent_rules/U.md' \
         'tee /r/.claude/agents/x.md' 'sed -i s/a/b/ SKILL.md' 'echo x > a.mdc' 'echo x > settings.json' \
         'echo x > /r/.claude/standards/a.md' 'echo x > /r/.claude/rules/a.md' 'echo x > /r/.claude/oversight/a.md' \
         'echo x > knowledge/foo_primer.md' 'cd /r/memory && echo y > MEMORY.md' 'echo x > memory/MEMORY.md'; do
  rm_marker; row allow "$c" 'inactive: marker absent => fast-allow (cost zero)'
  touch_marker; row dispatch "$c" 'active: governed-path substring reaches the dispatcher'
done
echo "P6 write gate arms: the relocated-contract files, the toolset pin and the phase 2 archive (knowledge/archive/**)"
for c in 'echo x > ~/.claude/knowledge/contract/00_preamble.md' 'echo x > ~/.claude/knowledge/archive/phase2_moved_2026-10-21.md' \
         'cat a >> /r/knowledge/Archive/Phase2_Moved.md'; do
  rm_marker; row allow "$c" 'inactive: marker absent => fast-allow (cost zero)'
  touch_marker; row dispatch "$c" 'active: relocated-text / archive path substring reaches the dispatcher'
done
touch_marker
row allow 'ls -la' 'active but no governed-path substring (payload carries a real transcript_path): still fast-allow'
row allow 'ls ~/.claude/hooks' 'a .claude path that is not a governed subtree: fast-allow (bare .claude/ arm is gone)'
row allow 'cat ~/.claude/plans/x.md' 'plans under .claude are not governed: fast-allow'
row allow 'python3 -m pytest hooks/tests/test_write_gate.py -q' 'unrelated command under an active gate: fast-allow'
row allow 'echo x > CLAUDE.md' 'CSA_DISABLE_HOOKS=1 beats the write arms' CSA_DISABLE_HOOKS=1
echo "P6 write gate arms: matching is case-insensitive (the volume is)"
for c in 'echo x > claude.md' 'echo x > Settings.json' 'cp a ~/.Claude/Agents/x.md' 'echo x > SKILL.MD' 'echo x > A.MDC' \
         'echo x > /r/DEPARTMENTS/AGENT_RULES/u.md' 'echo x > /r/Memory/m.md'; do
  rm_marker; row allow "$c" 'inactive: case variant still fast-allows without the marker'
  touch_marker; row dispatch "$c" 'active: case variant of a governed path reaches the dispatcher'
done
echo "P6 write gate arms: a session whose cwd IS a .claude directory spells governed files relatively"
touch_marker
GATE_CWD="/home/u/.claude" row dispatch 'sed -i s/a/b/ agents/x.md' 'cwd ends /.claude: relative agents/ path reaches the dispatcher'
GATE_CWD="/r/.claude" row dispatch 'ls' 'any repo-local .claude cwd'
GATE_CWD="/r/memory" row dispatch 'echo y > MEMORY.md' 'cwd is a memory dir: relative write reaches the dispatcher'
GATE_CWD="/r/.claude/agents" row dispatch 'echo y > x.md' 'cwd is an agents dir'
GATE_CWD="/home/u/.claude/hooks" row allow 'ls' 'cwd under .claude but not a governed subtree and not .claude itself'
row allow 'ls "/home/u/.claude"' 'a quoted path ending .claude inside a COMMAND is JSON-escaped (\") and does not match the cwd arm'
rm_marker
row allow 'echo x > CLAUDE.md' 'recoverable: marker removed => inert again'

echo "gate 1d -- process listings that print an environment (OtherApp #nnnn)"
row dispatch 'pgrep -fl spec' 'pgrep reaches the dispatcher'
row dispatch 'ps eww 123' 'ps at command start reaches the dispatcher'
row dispatch 'ls; ps -E' 'ps after a separator reaches the dispatcher'
row dispatch 'echo $(ps auxe)' 'ps inside $( ) reaches the dispatcher'
row dispatch 'cat /proc/1/environ' '/environ reaches the dispatcher'
row dispatch "'ps' -E" 'single-quoted ps reaches the dispatcher'
row dispatch '"ps" -E' 'double-quoted ps reaches the dispatcher'
row dispatch $'ps\t-E' 'ps followed by a tab reaches the dispatcher'
row dispatch $'if true; then\n\tps -E\nfi' 'ps after a newline and tab reaches the dispatcher'
row dispatch 'PS -E' 'upper-case PS reaches the dispatcher (case-insensitive volume)'
row dispatch 'PGREP -fl x' 'upper-case PGREP reaches the dispatcher'
row dispatch "p'g'rep -fl x" 'a quote-split pgrep reaches the dispatcher'
row allow 'npm run lint' 'a word ending in ps is not the ps command'
row allow 'echo steps' 'a word ending in ps at the end is not the ps command'
row allow 'python3 -m pytest hooks/tests/test_steps.py -q' 'unrelated command still fast-allows'

echo "gate 1d kill arms -- pkill, killall, search-fed kills and kill of PID -1 (OtherApp #nnnn)"
# None of these holds git, gcloud, gh, pgrep, ps or any other arm's substring: only the kill arms can send them.
row dispatch 'pkill -f spec' 'pkill reaches the dispatcher'
row dispatch 'pkill -P 1234' 'pkill -P reaches the dispatcher'
row dispatch 'killall python3' 'killall reaches the dispatcher'
row dispatch 'killall5 -9' 'killall5 reaches the dispatcher'
row dispatch 'PKILL -f x' 'upper-case PKILL (case-insensitive volume)'
row dispatch 'KillAll node' 'mixed-case KillAll'
row dispatch "p'kill' -f x" 'a quote-split pkill'
row dispatch 'pk""ill -f x' 'a double-quote-split pkill'
row dispatch "'pkill' -f x" 'a single-quoted pkill'
row dispatch '"killall" node' 'a double-quoted killall'
row dispatch 'p\kill -f x' 'a backslash-split pkill'
row dispatch 'kil\lall node' 'a backslash-split killall'
row dispatch '/usr/bin/pkill -f x' 'a path-spelled pkill'
row dispatch 'sudo killall node' 'killall behind sudo'
row dispatch 'bash -c "pkill -f x"' 'pkill inside bash -c'
row dispatch 'echo spec | xargs pkill' 'pkill behind xargs'
row dispatch 'kill $(pidof python3)' 'kill fed by pidof'
row dispatch 'kill -9 $(lsof -t -i :8080)' 'kill fed by lsof'
row dispatch 'kill `pidof x`' 'kill fed by a backtick pidof'
row dispatch 'lsof -t -i :80 | xargs kill' 'xargs kill fed by lsof'
row dispatch 'pidof x | xargs kill' 'xargs kill fed by pidof'
row dispatch 'echo 1234 | xargs kill' 'xargs kill: dispatched, the gate decides (it allows a plain list)'
row dispatch 'kill -9 -1' 'kill of PID -1'
row dispatch 'kill -- -1' 'kill -- -1'
row dispatch 'kill -s KILL -1' 'kill -s KILL -1'
row dispatch 'kill -9 -01' 'kill of PID -01 (read as -1)'
row dispatch "k'ill' -9 -1" 'a quote-split kill of PID -1'
row dispatch 'xargs ki"ll" -9 < p' 'a quote-split xargs kill'
row dispatch 'kill -1 1234' 'over-match kept on purpose: the -1 arm sees the operand of a SIGHUP to a pid; the gate then allows it'
row dispatch 'kill -0 -1' 'over-match kept on purpose: a probe of PID -1 is denied by the gate too'
row dispatch 'kill -l $(pidof x)' 'over-match kept on purpose: listing signals next to a pidof'
row dispatch 'kill -9 -00' 'kill of PID -00 (read as -1)'
# round 2: the shapes the shim reads only after the quote/backslash strip and the expansion strip
row dispatch 'find . -exec pkill -f x \;' 'find -exec pkill'
row dispatch 'find . -execdir killall node {} +' 'find -execdir killall, + form'
row dispatch "bash <<< 'pkill -f x'" 'a shell fed a here-string'
row dispatch 'echo pkill | sh' 'a shell fed by echo'
row dispatch 'parallel pkill ::: x' 'parallel as launcher'
row dispatch 'chronic pkill x' 'chronic as launcher'
row dispatch 'pgrep x |& xargs kill' 'a |& pipe'
row dispatch '$(which pkill) -f x' 'a program word built by a substitution (pkill is literal)'
row dispatch '`which killall` node' 'a program word built by backticks'
row dispatch '${x}pkill -f x' 'a ${x} before the word'
row dispatch 'pk${x}ill -f x' 'a ${x} inside the word'
row dispatch 'p$(:)kill -f x' 'a $( ) inside the word'
row dispatch 'p`:`kill -f x' 'a backtick pair inside the word'
row dispatch 'p$(a $(b))kill x' 'nested substitution inside the word'
row dispatch 'p$(a $(b $(c $(d))))kill x' 'four levels of substitution inside the word (the deepest the shim strips)'
row dispatch 'k${x}ill -9 -1' 'kill of PID -1 with a built program word'
row dispatch 'K=pkill; $K -f x' 'a program word held in a variable (pkill is literal)'
row dispatch 'p$x${y}k${z}ill x' 'variables spliced between the letters'
# round 3: B1 (the program word is a quoted substitution; a variable filled from a lookup)
row dispatch '"$(which pkill)" -f x' 'a quoted substitution as the program word (pkill is literal)'
row dispatch '"$(command -v killall)" node' 'a quoted command -v lookup as the program word'
row dispatch 'P=$(which pkill); $P -f x' 'a variable filled from a lookup, then run'
# round 3: B2 (ANSI-C and locale quotes: tr used to drop the quote and leave $ill, which the sed pass then removed)
row dispatch "k\$'i'll -9 -1" 'ANSI-C quote inside the word kill, PID -1'
row dispatch "pk\$'i'll -f x" 'ANSI-C quote inside pkill'
row dispatch "p\$'\\x6b'ill -f x" 'ANSI-C hex escape inside pkill: any ANSI-C quote with a backslash escape is handed to python (over-match kept)'
row dispatch "p\$'\\153'ill -f x" 'ANSI-C octal escape inside pkill'
row dispatch "\$'pkill' -f x" 'an ANSI-C quoted pkill'
row dispatch "pk\$x\$'i'll -f x" 'an ANSI-C quote next to an expansion in one word: the pre-pass must run before the strip (the strip alone would read pk$ill)'
row dispatch 'pk$"i"ll -f x' 'a locale quote inside pkill'
row dispatch "IFS=\$'\\n' read -r x" 'over-match kept on purpose: an ANSI-C escape such as $'"'"'\n'"'"' costs one python spawn, then the gate allows it'
row allow "echo \$'abc' \$\"def\"" 'ANSI-C and locale quotes with no escape and no kill word'
row allow "x=\$'abc'; ls skills/\$x" 'an ANSI-C quote next to skills'
# round 3: B3 (the quote or backslash after a variable name ends the name; a default value; a line continuation; a built kill fed by a search)
row dispatch "pk\$x''ill -f x" 'quotes right after a variable name (tr used to glue them into the name)'
row dispatch 'pk$x\ill -f x' 'a backslash right after a variable name'
row dispatch '${K:-pkill} -f x' 'a default value that is pkill (literal)'
row dispatch '${K:-pk}ill -f x' 'a default value that completes the word'
NL_JSON=1
row dispatch $'pk\\\nill -f x' 'a line continuation inside pkill (JSON: backslash backslash backslash n)'
row dispatch $'kill\\\nall node' 'a line continuation inside killall'
row allow $'echo pk\\\nfoo' 'a line continuation that does not join a kill word'
NL_JSON=0
row dispatch 'k$(:)ill -9 $(pidof x)' 'a built kill word fed by pidof (the strip must not remove the pidof)'
row dispatch 'k$(:)ill $(lsof -t -i :80)' 'a built kill word fed by lsof'
row dispatch 'xargs k$(:)ill < pids' 'a built xargs kill word'
row allow 'ls k$(:)ill' 'a built word kill with no companion word'
row allow 'p{k,}ill -f x' 'KNOWN MISS: brace expansion that splits the name (docstring: Not handled)'
row allow '/usr/bin/pk?ll -f x' 'KNOWN MISS: a glob program word (docstring: Not handled)'
row allow '$(echo pk)ill -f x' 'KNOWN MISS: a program word a command computes (docstring: Not handled)'
row allow 'p$(a $(b $(c $(d $(e)))))kill x' 'KNOWN MISS: a substitution nested five deep is beyond the shim strip (docstring: Not handled)'
row allow 'K=pk; ${K}ill -f x' 'KNOWN MISS: a program word built from a variable the command sets (docstring: Not handled)'
# round 4, B2(a): an alternate or a pattern substitution is part of the program word (the shim's sed used to turn
# ${HOME:+pk}ill into ill and fast-allow it)
row dispatch '${HOME:+pk}ill -f x' 'an alternate that starts the word pkill'
row dispatch '${HOME+pk}ill -f x' 'an alternate without the colon'
row dispatch '${HOME/*/pk}ill -f x' 'a pattern substitution whose replacement starts pkill'
row dispatch '${HOME//o/pk}ill -f x' 'a global pattern substitution whose replacement starts pkill'
row dispatch '${HOME:+k}ill -9 -1' 'an alternate that starts the word kill, PID -1'
row dispatch '${HOME:-pk}ill -f x' 'a default that starts pkill'
row dispatch '${HOME:=pk}ill -f x' 'an assigned default that starts pkill'
row dispatch '${HOME:+pkill} -f x' 'an alternate that is the whole word pkill'
row allow 'echo ${HOME:+x}' 'an alternate with no kill word'
row allow 'echo ${x/a/b}' 'a pattern substitution with no kill word'
row dispatch 'echo ${FOO:-pkill}' 'over-match kept on purpose: the default pkill is kept by the strip and costs one spawn, then the gate allows the echo'
# OtherApp #nnnn (round-4 nit 2): a default or alternate value that holds another expansion is still part of the program word
row dispatch '${K:-pk${J}}ill -f x' 'a default that holds a plain expansion'
row dispatch '${K:-${J:-pk}}ill -f x' 'a default nested in a default'
row dispatch '${HOME:+${HOME:+pk}}ill -f x' 'an alternate nested in an alternate'
row dispatch '${a:-${b:-${c:-${d:-pk}}}}ill -f x' 'a default nested four deep (the shim strips four levels)'
row allow '${a:-${b:-${c:-${d:-${e:-pk}}}}}ill -f x' 'KNOWN MISS: a default nested five deep is beyond the shim strip (the python rule reads nine; docstring: Not handled)'
row allow 'echo ${K:-${J:-x}}' 'nested defaults with no kill word'
# OtherApp #nnnn (round-4 nit 1): a minus glued to an expansion then a 1; the -1 check used to run before the strip
row dispatch 'kill -9 -${x}1' 'kill of -${x}1: the check also runs on the stripped copy'
row dispatch 'kill -9 -${x:-}1' 'kill of -${x:-}1'
row allow 'kill -9 ${x}1' 'an expansion then 1 with no minus: a pid, no spawn'
# OtherApp #nnnn (round-4 blocker): a shell whose option scan crosses a redirect still reads its script from stdin
row dispatch "bash -euo <<< 'pkill -f x'" 'a dangling -o before the here-string'
row dispatch "sh -euo <<< 'pkill -f x'" 'a dangling -o before the here-string, sh'
row dispatch "bash -O <<< 'pkill -f x'" 'a dangling -O before the here-string'
row dispatch "bash -euo 2>/dev/null pipefail <<< 'pkill -f x'" 'a redirect between the -o and its operand'
row dispatch "bash -o 2>&1 pipefail <<< 'pkill -f x'" 'a dup redirect between the -o and its operand'
row dispatch "echo 'pkill -f x' | bash -euo <<< x" 'a pipe sibling that holds pkill'
row dispatch "bash -euo 2>&1 pipefail <<< 'kill -9 -1'" 'the same shape with kill -1'
row dispatch "bash -s >|out <<< 'pkill -f x'" 'a noclobber redirect (>|) is not a pipe'
row allow 'bash -o 2>/dev/null pipefail run.sh <<< x' 'a script file named after the redirect: no kill word, no spawn'
row allow 'bash -euo pipefail script.sh 2>&1' 'an option cluster, a script file and a redirect: no kill word, no spawn'
# OtherApp #nnnn (round-4 nit 3): process substitution hands the shell a /dev/fd path; the shim still sees the kill word
row dispatch "bash <(echo 'pkill -f x')" 'process substitution feeding a shell: the shim dispatches on the literal pkill (the python rule misses it; docstring: Not handled)'
# OtherApp #nnnn round 2 (TA r1 B1): a redirection operator glued to a word hides the word from the python gate; the shim must still hand it over
row dispatch 'pkill>/dev/null -f x' 'B1 glued redirection operator'
row dispatch 'killall>/dev/null node' 'B1 glued redirection operator'
row dispatch 'sudo pkill>/dev/null -f x' 'B1 glued redirection operator'
row dispatch 'xargs pkill<list' 'B1 glued redirection operator'
row dispatch 'kill -9 -1>/dev/null' 'B1 glued redirection operator'
row dispatch 'kill -- -1>/dev/null' 'B1 glued redirection operator'
row dispatch 'kill>/dev/null -9 -1' 'B1 glued redirection operator'
row dispatch 'kill>/dev/null $(pgrep x)' 'B1 glued redirection operator'
row dispatch 'pgrep x | xargs kill>/dev/null' 'B1 glued redirection operator'
row dispatch "bash<<<'pkill -f x'" 'B1 glued redirection operator'
NL_JSON=1
row dispatch $'bash<<EOF\npkill -f x\nEOF' 'B1 glued redirection operator'
NL_JSON=0
row dispatch "echo 'pkill -f x' | bash>/dev/null" 'B1 glued redirection operator'
row dispatch 'p$(:)kill>/dev/null -f x' 'B1 glued redirection operator'
row dispatch 'pkill 2>/dev/null -f x' 'B1 glued redirection operator'
row dispatch 'pkill -f x>/dev/null' 'B1 glued redirection operator'
row dispatch 'pkill<&- -f x' 'B1 glued redirection operator'
row dispatch '/usr/bin/pkill>/dev/null -f x' 'B1 glued redirection operator'
row dispatch 'kill -9 -1 >/dev/null' 'B1 glued redirection operator'
row dispatch 'kill -s KILL -1>&2' 'B1 glued redirection operator'
row dispatch 'kill -9 $(pgrep x)>/dev/null' 'B1 glued redirection operator'
row dispatch 'pgrep x | xargs>/dev/null kill' 'B1 glued redirection operator'
row dispatch 'pgrep x>/dev/null | xargs kill' 'B1 glued redirection operator'
row dispatch "sh<<<'pkill -f x'" 'B1 glued redirection operator'
row dispatch "zsh<<<'pkill -f x'" 'B1 glued redirection operator'
row dispatch "bash 0<<<'pkill -f x'" 'B1 glued redirection operator'
row dispatch "bash 2>/dev/null<<<'pkill -f x'" 'B1 glued redirection operator'
row dispatch "echo 'pkill -f x'|bash>/dev/null" 'B1 glued redirection operator'
row dispatch "echo 'pkill -f x'>/dev/stdout | bash" 'B1 glued redirection operator'
row dispatch 'find . -exec pkill -f x \;>/dev/null' 'B1 glued redirection operator'
# OtherApp #nnnn round 2 (TA r1 B2): zsh redirection suffixes, a named fd, zsh --emulate
row dispatch "bash >! out <<< 'pkill -f x'" 'B2 zsh operator, named fd or --emulate'
row dispatch "bash >>! out <<< 'pkill -f x'" 'B2 zsh operator, named fd or --emulate'
row dispatch "bash >&| out <<< 'pkill -f x'" 'B2 zsh operator, named fd or --emulate'
row dispatch "bash >&! out <<< 'pkill -f x'" 'B2 zsh operator, named fd or --emulate'
row dispatch "bash &>! out <<< 'pkill -f x'" 'B2 zsh operator, named fd or --emulate'
row dispatch "bash {fd}>out <<< 'pkill -f x'" 'B2 zsh operator, named fd or --emulate'
row dispatch "bash -euo {fd}>/dev/null pipefail <<< 'pkill -f x'" 'B2 zsh operator, named fd or --emulate'
row dispatch "zsh --emulate sh <<< 'pkill -f x'" 'B2 zsh operator, named fd or --emulate'
row dispatch "bash -o {fd}>/dev/null pipefail <<< 'pkill -f x'" 'B2 zsh operator, named fd or --emulate'
row dispatch "bash -o {fd}> out pipefail <<< 'pkill -f x'" 'B2 zsh operator, named fd or --emulate'
row dispatch "bash -O {fd}>&2 <<< 'pkill -f x'" 'B2 zsh operator, named fd or --emulate'
row dispatch "bash {fd}>&2 <<< 'pkill -f x'" 'B2 zsh operator, named fd or --emulate'
row dispatch "bash {fd}<&0 <<< 'pkill -f x'" 'B2 zsh operator, named fd or --emulate'
row dispatch "bash {fd}>out -euo pipefail <<< 'kill -9 -1'" 'B2 zsh operator, named fd or --emulate'
row dispatch "zsh --emulate sh <<< 'kill -9 -1'" 'B2 zsh operator, named fd or --emulate'
row dispatch "zsh -f --emulate sh <<< 'pkill -f x'" 'B2 zsh operator, named fd or --emulate'
row dispatch "echo 'pkill -f x' | zsh --emulate sh" 'B2 zsh operator, named fd or --emulate'
row dispatch "bash --rcfile x <<< 'pkill -f x'" 'B2 zsh operator, named fd or --emulate'
row dispatch "bash --init-file x <<< 'pkill -f x'" 'B2 zsh operator, named fd or --emulate'
# OtherApp #nnnn round 2 (TA r1 B3): an apostrophe in a comment or heredoc body before the kill
NL_JSON=1
row dispatch $'echo hi # don\'t\nkill -9 -1' 'B3 comment or heredoc apostrophe before the kill'
row dispatch $'cat <<EOF > notes.md\ndon\'t\nEOF\nkill -9 -1' 'B3 comment or heredoc apostrophe before the kill'
row dispatch $'echo hi # it\'s\npgrep x | xargs kill' 'B3 comment or heredoc apostrophe before the kill'
row dispatch $'cat <<EOF > n.md\nit\'s\nEOF\npgrep -f x | xargs kill' 'B3 comment or heredoc apostrophe before the kill'
row dispatch $'cat <<EOF > n.md\nit\'s\nEOF\nlsof -t -i :80 | xargs kill -9' 'B3 comment or heredoc apostrophe before the kill'
row dispatch $'echo hi # don\'t\nbash -s <<< \'pkill -f x\'' 'B3 comment or heredoc apostrophe before the kill'
row dispatch $'echo start # don\'t\necho a; echo b; echo c; echo d; pkill -f x' 'B3 comment or heredoc apostrophe before the kill'
NL_JSON=0
row dispatch $'bash -s $\'\\\'\' >| out <<< \'pkill -f x\'' 'B3 comment or heredoc apostrophe before the kill'
NL_JSON=1
row dispatch $'echo hi # don\'t\npkill -f x' 'B3 comment or heredoc apostrophe before the kill'
row dispatch $'echo hi # don\'t\nkillall node' 'B3 comment or heredoc apostrophe before the kill'
row dispatch $'echo hi # it\'s\nkill $(pgrep x)' 'B3 comment or heredoc apostrophe before the kill'
row dispatch $'echo hi # don\'t\nkill -9 $(lsof -t -i :80)' 'B3 comment or heredoc apostrophe before the kill'
row dispatch $'echo hi # don\'t\nxargs kill < <(pgrep -f x)' 'B3 comment or heredoc apostrophe before the kill'
row dispatch $'echo hi # don\'t\nbash -s >| out <<< \'pkill -f x\'' 'B3 comment or heredoc apostrophe before the kill'
row dispatch $'cat <<EOF\ndon\'t\nEOF\npkill -f x' 'B3 comment or heredoc apostrophe before the kill'
row dispatch $'cat <<EOF\ndon\'t\nEOF\nkill -9 -1' 'B3 comment or heredoc apostrophe before the kill'
row dispatch $'cat <<EOF\ndon\'t\nEOF\nbash -s <<< \'pkill -f x\'' 'B3 comment or heredoc apostrophe before the kill'
row dispatch $'cat <<EOF\ndon\'t\nEOF\nbash -s >| out <<< \'pkill -f x\'' 'B3 comment or heredoc apostrophe before the kill'
row dispatch $'cat <<-EOF\n\tdon\'t\n\tEOF\nkill -9 -1' 'B3 comment or heredoc apostrophe before the kill'
row dispatch $'cat <<EOF; kill -9 -1\ndon\'t\nEOF' 'B3 comment or heredoc apostrophe before the kill'
row dispatch $'cat <<\'EOF\' > n.md\nit\'s\nEOF\npkill -f x' 'B3 comment or heredoc apostrophe before the kill'
row dispatch $'echo \'it\'\'s\' # don\'t\nkill -9 -1' 'B3 comment or heredoc apostrophe before the kill'
NL_JSON=0
row dispatch $'echo $\'it\\\'s\' ; bash >| out <<< \'pkill -f x\'' 'B3 comment or heredoc apostrophe before the kill'
NL_JSON=1
row dispatch $'echo hi # "quote\nkill -9 -1' 'B3 comment or heredoc apostrophe before the kill'
row dispatch $'echo hi # don\'t\npkill>/dev/null -f x' 'B3 comment or heredoc apostrophe before the kill'
row dispatch $'cat <<EOF\ndon\'t\nEOF\nbash>/dev/null <<< \'pkill -f x\'' 'B3 comment or heredoc apostrophe before the kill'
row dispatch $'echo hi # don\'t\nbash>/dev/null <<EOF\npkill -f x\nEOF' 'B3 comment or heredoc apostrophe before the kill'
row dispatch $'echo hi # don\'t\nsh>/dev/null <<EOF\nkill -9 -1\nEOF' 'B3 comment or heredoc apostrophe before the kill'
row dispatch $'echo hi # don\'t\ncat <<<EOF\nkill -9 -1' 'B3 comment or heredoc apostrophe before the kill'
row dispatch $'echo hi # don\'t\ncat <<<EOF\npkill -f x\nEOF' 'B3 comment or heredoc apostrophe before the kill'
row dispatch $'echo hi # don\'t\ncat <<< x\nEOF\npkill -f x' 'B3 comment or heredoc apostrophe before the kill'
NL_JSON=0
# round 4, B2(c): spellings of PID -1 and an arithmetic operand (the gate does not evaluate arithmetic)
row dispatch 'kill -9 -$((1))' 'a minus glued to an arithmetic expansion'
row dispatch 'kill -9 $((-1))' 'an arithmetic operand'
row dispatch 'kill -9 -$[1]' 'a minus glued to the old $[ ] arithmetic'
row dispatch 'kill -9 $[-1]' 'the old $[ ] arithmetic operand'
row dispatch 'kill $((pid))' 'an arithmetic pid: possibly -1, so the gate decides (it denies)'
row dispatch "kill -9 ' -1'" 'a blank-padded -1 (bash accepts it as -1)'
row dispatch 'kill -9 $"-1"' 'a locale-quoted -1'
row dispatch 'kill -9 -1$x' 'a -1 glued to an expansion'
row dispatch 'kill 1234; echo $((1))' 'over-match kept on purpose: a kill word beside an arithmetic expansion reaches the gate, which allows it'
row allow 'echo $((1)) $[2]' 'arithmetic with no kill word'
# round 4, B2(b): a killer variable used inside a nested body
row dispatch 'K=pkill; eval "$K -f x"' 'a variable set to pkill, used in eval'
row dispatch 'K=pkill; bash -c "$K -f x"' 'a variable set to pkill, used in bash -c'
row dispatch 'P=$(which pkill); eval "$P -f x"' 'a variable filled from a lookup, used in eval'
# round 4, B1: a shell reading its script from stdin through an option cluster or an explicit stdin path
row dispatch "bash -euo pipefail <<< 'pkill -f x'" 'bash -euo pipefail, here-string'
row dispatch "echo 'pkill -f x' | bash -euo pipefail" 'bash -euo pipefail, pipe'
row dispatch "zsh -eo pipefail <<< 'killall node'" 'zsh -eo pipefail, here-string'
row dispatch "bash /dev/stdin <<< 'pkill -f x'" 'bash /dev/stdin, here-string'
row dispatch "printf 'kill -9 -1' | sh -eu -o pipefail /dev/stdin" 'sh -eu -o pipefail /dev/stdin, pipe, kill -1'
row dispatch "bash -xo pipefail <<< 'kill -9 -1'" 'bash -xo pipefail, here-string, kill -1'
NL_JSON=1
row dispatch $'bash -euo pipefail <<\'EOF\'\nkill -9 -1\nEOF' 'bash -euo pipefail, heredoc, kill -1 (JSON newlines)'
row dispatch $'bash -xo pipefail <<\'EOF\'\npkill -f x\nEOF' 'bash -xo pipefail, heredoc, pkill (JSON newlines)'
NL_JSON=0
row allow "bash -euo pipefail run.sh <<< x" 'a shell running a script file with an option cluster and no kill word'
# round 4, nit 1: the second fork is skipped and the BUILT-WORD arm's quote-free copy is reused, so a companion word that
# is hidden by a quote ('-1' with a quoted 1) must still be found in the quote-free copy
row dispatch "kill -9 -'1' \$x" 'a quoted 1 in -1 beside an expansion: the companion word is read from the quote-free copy'
row dispatch "kill -9 -\"1\" \$x" 'a double-quoted 1 in -1 beside an expansion'
row dispatch "k'ill' -9 -'1' \$x" 'a quote-split kill and -1 beside an expansion'
# a companion word hidden by a quote INSIDE an expansion that the strip would remove: only the quote-free copy that still holds
# the expansions can see it (the stripped copy has lost the whole substitution)
row dispatch "k\$(:)ill -9 \$(pi'dof' x)" 'a quote-split pidof inside a substitution, kill word built'
row dispatch 'k$(:)ill -9 $(pi\dof x)' 'a backslash-split pidof inside a substitution, kill word built'
row dispatch "k\$(:)ill \$(l\"sof\" -t -i :80)" 'a double-quote-split lsof inside a substitution, kill word built'
row allow 'kill -0 1234' 'probe of a pid: no kill arm matches (the r1 *-0*1* arm over-matched it)'
row allow 'kill -0 $pid' 'probe of a variable pid'
row allow 'echo $HOME $(date) `date`' 'expansions with no kill word'
row allow 'echo ${HOME}/skills/killed.md' 'a ${} next to skill words'
row allow 'x=$(date); ls skills/$x' 'a substitution next to skills'
row allow 'ls .claude/skills' 'skills directory'
row allow 'cat SKILL.md' 'SKILL.md'
row allow 'kill 1234' 'a literal pid: no kill arm, no spawn'
row allow 'kill -9 1234' 'a signal and a literal pid'
row allow 'kill $pid' 'a variable pid'
row allow 'kill "$!"' 'the last background pid'
row allow 'kill %1' 'a job'
row allow 'kill -- -$pgid' 'a process group in a variable'
row allow 'kill -l' 'listing signals'
row allow 'kill $(cat /tmp/runner.pid)' 'pids from a pidfile'
row allow 'ls skills/' 'skills holds the substring kill but no pkill/killall/companion word: no spawn'
row allow 'echo skilled' 'skilled: kill substring alone, no companion word'
row allow 'kill ${pid} $$' 'braced and special variables only'

echo "built-word arm (#nnnn cycle 2, B1): a program word the shell builds holds no literal git, so a \$ or a backtick plus a guarded subcommand word must reach the dispatcher"
# Every row below holds NO literal `git`, no `sh -c` and none of the other arms' substrings: only the built-word arm
# can send it to python. Before the arm they were all fast-allowed with no gate run.
row dispatch '{gi${x}t,reset,--hard,HEAD}' 'brace list, a ${x} spliced into the word, reset'
row dispatch '$G reset --hard' 'a variable as the program word, reset'
row dispatch 'gi${x}t branch -D main' 'a ${x} mid-word, branch -D'
row dispatch 'g`:`it reset --hard' 'a backtick pair mid-word, reset'
row dispatch 'gi$(:)t checkout main' 'a $( ) mid-word, checkout'
row dispatch '$(echo gi)t reset --hard' 'a substitution as the start of the word, reset'
row dispatch "eval 'gi\${x}t reset --hard'" 'eval of a built word, reset'
row dispatch 'eval "\$G reset --hard"' 'eval of a variable program, reset'
row dispatch "\$SH -c 'g\`:\`it stash'" 'a built shell running a built word, stash'
row dispatch 'G=gi; ${G}t push origin main' 'an assignment then ${G}t, push'
row dispatch '$G switch main' 'switch'
row dispatch '$G rebase main' 'rebase'
row dispatch '$G worktree add ../w' 'worktree'
row dispatch '$G restore f' 'restore'
row dispatch '$G clean -fd' 'clean'
row dispatch '$G commit -m x' 'commit'
row dispatch '$G add -A' 'add'
row dispatch '$G res""et --hard' 'a verb split by double quotes'
row dispatch "\$G re''set --hard" 'a verb split by single quotes'
row dispatch '$G re\set --hard' 'a verb split by a backslash'
row dispatch 'G=gi; ${G}t merge x' 'the land door: a landing verb behind a built word, merge'
row dispatch '$G pull origin main' 'the land door: pull'
row dispatch '$G revert -m 1 HEAD' 'the land door: revert'
row dispatch '$G read-tree -u HEAD' 'the land door: read-tree'
row dispatch '$G update-ref refs/heads/main HEAD' 'the land door: update-ref'
row dispatch '$G commit-tree T' 'the land door: commit-tree'
row dispatch '$G symbolic-ref HEAD refs/heads/x' 'the land door: symbolic-ref'
row dispatch '$G cherry-pick abc' 'the land door: cherry-pick'
row dispatch '$G am p.patch' 'the land door: am between spaces'
row dispatch '$G am' 'the land door: am at the end of the command'
row dispatch $'$G am\nls' 'the land door: am before a raw newline'
row dispatch '$G am\nls' 'the land door: am before a JSON backslash-n'
row dispatch $'$G am\tls' 'the land door: am before a raw tab'
row dispatch 'x=1; $G am;ls' 'the land door: am before a semicolon'
row allow 'echo $HOME' 'a $ and no guarded subcommand word'
row allow 'ls "$(pwd)"' 'a substitution and no guarded subcommand word'
row allow '"$PY" script.py' 'a variable program and no guarded subcommand word'
row allow 'echo `date`' 'a backtick pair and no guarded subcommand word'
row allow 'echo "$x" | wc -l' 'a quoted variable and no guarded subcommand word'
row allow 'echo $amount' 'am only inside a longer word, with a $'
row allow 'reset --hard' 'a guarded word with neither a $ nor a backtick and no git (no built word, nothing to read)'
row allow 'cd x && echo am' 'am as a whole word but no $ or backtick'

echo "split program word (CAR-22 M1): a git word split by quotes or a backslash, with no \$, no backtick and no PR word, must reach the dispatcher"
# Each dispatching row holds no literal `git`, no `$` or backtick (so the BUILT-WORD arm never runs) and no PR word, so
# the main arm misses it: before the check it fell to `*)` and exited 0, and on `main` the push ran with no prompt (the
# template has no push ask entry behind gate 7 since CAR-22).
row dispatch "gi''t push origin HEAD" 'empty single quotes inside the git word'
row dispatch 'g\it push origin HEAD' 'a backslash inside the git word'
row dispatch '"gi"t push' 'a double-quoted part of the git word (JSON: \"gi\"t)'
row dispatch "'g'it push origin HEAD" 'a single-quoted first letter'
row allow "echo 'hello world'" 'a quote and no git word: stays a fast allow'
row allow 'ls "a b"' 'a double quote (a backslash in JSON) and no git word: stays a fast allow'
row allow "echo 'g' it" 'g and it split by a blank are two words, not git: stays a fast allow'

echo "latency -- the built-word arm must stay linear in the payload (OtherApp #nnnn): macOS /bin/bash 3.2 is quadratic on \${payload//[..]/}"
# The arm runs on every Bash call whose payload holds a `$` or a backtick. Its quote-stripping copy was a bash substitution
# that took 0.39 s at 2 KB, 2.87 s at 4 KB and 21.89 s at 8 KB. Each row builds a JSON payload of the named size, runs the
# gate with the stub dispatcher and checks BOTH the decision and the best-of-two wall time. A run is killed after 5 s and
# scored 99999 ms, so a quadratic gate fails fast instead of stalling the table. The bound is 1000 ms; the linear gate
# measures well under that. The dispatching rows hold no literal `git`, so only the built-word arm can send them to python.
LAT_BOUND_MS=1000
if command -v perl >/dev/null 2>&1; then
  # lat_ms <payload-file>: wall time of one gate run in ms, 99999 if it did not finish in 5 s
  lat_ms() {
    env -u CSA_DISABLE_HOOKS HOME="$WORK/home" PATH="$WORK/bin:$PATH" GATE="$GATE" \
      perl -MTime::HiRes=time -e '
        my $s = time; my $pid = fork;
        if (!$pid) { open(STDOUT, ">", "/dev/null"); open(STDERR, ">", "/dev/null"); exec("bash", $ENV{GATE}); }
        $SIG{ALRM} = sub { kill 9, $pid; waitpid($pid, 0); print "99999\n"; exit 0 };
        alarm 5; waitpid($pid, 0); printf "%d\n", (time - $s) * 1000;' < "$1"
  }
  # timed_decide_row <want> <label> <unit> <kb> [suffix]: the unit repeated to about <kb> KB, then an optional suffix, in
  # the command of a hook payload. The unit is JSON text (a quote in it is already written \"). It goes through the
  # environment, not awk -v, so a backslash in it is not interpreted.
  timed_decide_row() {
    local want="$1" label="$2" unit="$3" kb="$4" suffix="${5-}" body f a b best got
    body="$(U="$unit" awk -v n=$(( kb * 1024 / ${#unit} + 1 )) 'BEGIN { for (i = 0; i < n; i++) printf "%s", ENVIRON["U"] }')"
    f="$WORK/lat_payload"
    printf '%s' "{\"session_id\":\"s1\",\"cwd\":\"/work/proj\",\"tool_name\":\"Bash\",\"tool_input\":{\"command\":\"${body}${suffix}\"}}" > "$f"
    rm -f "$WORK/dispatched"
    a="$(lat_ms "$f")"
    if [ -e "$WORK/dispatched" ]; then got=dispatch; else got=allow; fi
    rm -f "$WORK/dispatched"
    b="$(lat_ms "$f")"
    best=$a; [ "$b" -lt "$best" ] && best=$b
    if [ "$got" = "$want" ] && [ "$best" -lt "$LAT_BOUND_MS" ]; then
      PASS=$((PASS + 1)); printf '  PASS  %-8s %-44s %4d KB  %5d ms  (< %d ms)\n' "$want" "$label" "$kb" "$best" "$LAT_BOUND_MS"
    else
      FAIL=$((FAIL + 1)); printf '  FAIL  want=%s got=%s %-44s %4d KB  %5d ms  (bound %d ms)\n' "$want" "$got" "$label" "$kb" "$best" "$LAT_BOUND_MS"
    fi
  }
  timed_decide_row allow '200 KB $HOME prose, no verb' 'echo $HOME then words ' 200
  timed_decide_row allow '200 KB quotes, backtick and $' 'echo \"$HOME\" `date` it'"'"'s \"words\" ' 200
  timed_decide_row dispatch '200 KB $ prose, built-word commit at the end' 'echo $HOME then words ' 200 ' $G commit -m x'
  timed_decide_row dispatch '200 KB $ prose, quote-split verb at the end' 'echo $HOME then words ' 200 ' $G res'"''"'et --hard'
  timed_decide_row dispatch '200 KB quotes prose, JSON-quote-split verb' 'echo \"$HOME\" `date` words ' 200 ' g$(:)it re\"\"set'

  echo "latency -- the shim must stay linear in the payload (OtherApp #nnnn r2, B1): macOS /bin/bash 3.2 is quadratic on multi-star globs"
  # r1's extglob kill arm took 21 s on an 80 KB git plus heredoc payload and 13 s on 40 KB of skill-dense prose, on every Bash call.
  # Each row builds a payload of the named size, runs the gate with the stub dispatcher, and takes the best of two runs.
  # A run is killed after 5 s and scored 99999 ms, so a quadratic gate fails fast instead of stalling the table.
  # The bound is 1000 ms. The linear gate measures 150 to 300 ms here; the quadratic one needs 13 s or more.
  # timed_row <label> <unit text> <kb> [prefix]: repeats the unit to about <kb> KB, after an optional prefix
  timed_row() {
    local label="$1" unit="$2" kb="$3" prefix="${4-}" body f a b best
    body="$(U="$unit" awk -v n=$(( kb * 1024 / ${#unit} + 1 )) 'BEGIN { u = ENVIRON["U"]; for (i = 0; i < n; i++) printf "%s", u }')"
    f="$WORK/lat_payload"
    printf '%s' "{\"session_id\":\"s1\",\"cwd\":\"/work/proj\",\"tool_name\":\"Bash\",\"tool_input\":{\"command\":\"${prefix}${body}\"}}" > "$f"
    a="$(lat_ms "$f")"; b="$(lat_ms "$f")"
    best=$a; [ "$b" -lt "$best" ] && best=$b
    if [ "$best" -lt "$LAT_BOUND_MS" ]; then
      PASS=$((PASS + 1)); printf '  PASS  %-34s %4d KB  %5d ms  (< %d ms)\n' "$label" "$kb" "$best" "$LAT_BOUND_MS"
    else
      FAIL=$((FAIL + 1)); printf '  FAIL  %-34s %4d KB  %5d ms  (bound %d ms)\n' "$label" "$kb" "$best" "$LAT_BOUND_MS"
    fi
  }
  timed_row '200 KB skill-dense prose' 'skill skills killed skilled killing kill-switch Skill SKILL killer ' 200
  timed_row '200 KB ordinary prose' 'The quick brown fox jumps over the lazy dog and keeps writing ordinary prose for a while. ' 200
  timed_row '80 KB git + heredoc' 'skill killed ordinary words -0 -0 -0 ' 80 "git commit -F /tmp/m -- a.py; cat > f.md <<'X' "
  timed_row '200 KB dollar-dense, no kill word' 'echo $HOME and $PATH then skill killed ' 200
  timed_row '200 KB near-miss operands' 'kill -0 -00x kill-x 0 -0 -0 -0 ' 200
  timed_row '200 KB near-miss pkill' 'pkil pki p-kill pk ill ' 200
  # round 3: the passes added for ANSI-C and locale quotes, line continuations, defaults and quotes after a variable name
  timed_row '200 KB ANSI-C and locale quotes' "echo \$'abc' \$\\\"def\\\" skill " 200
  timed_row '200 KB ANSI-C escapes (dispatches)' "IFS=\$'\\\\n' skill " 200
  timed_row '200 KB line continuations' 'ls a\\\n skill ' 200
  timed_row '200 KB defaults, quotes after names' "echo \${HOME:-x} \$x'' \$y\\\"\\\" skill " 200
  timed_row '200 KB unclosed openers' 'echo $( ${x ` skill ' 200
  # round 4: alternates, pattern substitutions and arithmetic expansions beside a kill-ish word
  timed_row '200 KB alternates, substitutions' 'echo ${HOME:+x} ${x/a/b} ${y//c/d} skill ' 200
  timed_row '200 KB arithmetic beside kill' 'echo $((1)) $[2] skill ' 200
else
  echo "  SKIP  latency rows: perl not installed"
fi
echo "latency -- the quote-stripping copy: a split verb still dispatches, and a failed tr dispatches (never a silent allow)"
row dispatch '$G res'"''"'et' 'a verb split by single quotes, no other arm matches'
row dispatch 'g$(:)it re\"set' 'a $( ) mid-word and a verb split by an escaped quote'
row dispatch 'g$(:)it re"set' 'a $( ) mid-word and a verb split by a bare quote'
row allow 'echo "$HOME" it'"'"'s' 'quotes and a $ but no guarded subcommand word: still fast-allow'
# A `tr` that fails, first on PATH: the copy cannot be made, so the gate must hand the payload to python.
cat > "$WORK/bin/tr" <<'TRSTUB'
#!/bin/sh
cat > /dev/null
exit 1
TRSTUB
chmod +x "$WORK/bin/tr"
row dispatch 'echo $HOME' 'tr fails: a $ command with no guarded word dispatches rather than being allowed unread'
row dispatch 'echo `date`' 'tr fails: a backtick command dispatches'
row allow 'echo hello' 'tr fails but no $ or backtick: the arm is not entered, fast-allow'
rm -f "$WORK/bin/tr"
row allow 'echo $HOME' 'tr restored: the same command fast-allows again'

echo "failing tools -- when tr or sed fails the shim dispatches (fail closed), it never allows on an empty result"
# A directory holding a `tr` (or `sed`) that exits 1 goes first on PATH for these rows only.
mkdir -p "$WORK/failtr" "$WORK/failsed"
printf '#!/bin/sh\ncat > /dev/null\nexit 1\n' > "$WORK/failtr/tr"; chmod +x "$WORK/failtr/tr"
printf '#!/bin/sh\ncat > /dev/null\nexit 1\n' > "$WORK/failsed/sed"; chmod +x "$WORK/failsed/sed"
SAVED_PATH="$PATH"
PATH="$WORK/failtr:$SAVED_PATH"
row dispatch "ls 'a b'" 'tr fails on a quote-bearing payload with no $: the quote-free copy is unavailable, so dispatch'
row dispatch 'ls a\\b' 'tr fails on a backslash-bearing payload with no $: dispatch'
PATH="$SAVED_PATH"
PATH="$WORK/failsed:$SAVED_PATH"
row dispatch 'echo $HOME' 'sed fails on the expansion strip: dispatch'
row dispatch "echo \$'a\\n'" 'sed fails on the ANSI-C pre-pass: dispatch'
PATH="$SAVED_PATH"
row allow "ls 'a b'" 'the same quote-bearing payload with a working tr is allowed'

echo "a dispatcher that cannot start -- every dispatch arm exits with its status, so onFailure block fires (CAR-22 round 6)"
# The stub python3 records the dispatch and exits 127, as the shell does when python3 cannot be found. Every arm that
# dispatches must then exit non-zero; an arm that dispatched and then ran `exit 0` made settings.json's
# `"onFailure": "block"` unreachable on that path (Codex, trust-architect and review-agent, round 6).
cp "$WORK/bin/python3" "$WORK/python3.ok"
cat > "$WORK/bin/python3" <<STUB
#!/bin/sh
cat > /dev/null
printf '%s\n' "\$*" >> "$WORK/dispatched"
exit 127
STUB
chmod +x "$WORK/bin/python3"
# deadrow <command> <arm> [VAR=value ...]: the gate must dispatch AND exit non-zero.
deadrow() {
  local cmd="$1" why="$2"
  shift 2
  decide "$cmd" "$@"
  if [ "$DECISION" = dispatch ] && [ "$GATE_RC" -ne 0 ]; then
    PASS=$((PASS + 1)); printf '  PASS  dead-py  rc=%-3s %s  [%s]\n' "$GATE_RC" "$cmd" "$why"
  else
    FAIL=$((FAIL + 1)); printf '  FAIL  dead-py  got=%s rc=%s  %s  [%s]\n' "$DECISION" "$GATE_RC" "$cmd" "$why"
  fi
}
deadrow 'git push origin main' 'the main arm'
deadrow 'G=gi; ${G}t push origin main' 'the BUILT-WORD arm, a guarded verb ($ arm)'
deadrow 'x=1; $G am p.patch' 'the BUILT-WORD arm, the am word'
deadrow 'gh pr merge "$N"' 'the BUILT-WORD arm, a quoted variable'
PATH="$WORK/failtr:$SAVED_PATH"
deadrow 'echo $HOME' 'the BUILT-WORD arm, the failed-tr dispatch'
PATH="$SAVED_PATH"
touch_marker
deadrow 'cat CLAUDE.md' 'the write-gate arm'
rm_marker
deadrow 'pkill -f x' 'the PROCESS-KILL arm, a literal program word'
deadrow 'pk${x}ill -f x' 'the PROCESS-KILL arm, the built-word copy'
deadrow "gi''t push origin HEAD" 'the split-git check, empty single quotes'
deadrow 'g\it push origin HEAD' 'the split-git check, a backslash'
deadrow '"gi"t push' 'the split-git check, a double-quoted part'
row allow 'ls -la' 'a call that dispatches nothing still exits 0 while the dispatcher is broken'
row allow 'kill %1' 'the PROCESS-KILL arm with nothing to dispatch still exits 0 while the dispatcher is broken'
cp "$WORK/python3.ok" "$WORK/bin/python3"

echo "kill switch"
row allow 'git stash' 'CSA_DISABLE_HOOKS=1 is a global no-op' CSA_DISABLE_HOOKS=1
row allow 'gh issue close 12' 'CSA_DISABLE_HOOKS=1 beats every arm' CSA_DISABLE_HOOKS=1
row dispatch 'git stash' 'CSA_DISABLE_HOOKS=0 does not disable' CSA_DISABLE_HOOKS=0

echo "dispatcher contract"
decide 'git stash'
if grep -q 'pretooluse_bash.py' "$WORK/dispatched" 2>/dev/null; then
  PASS=$((PASS + 1)); echo "  PASS  a dispatch runs \$HOME/.claude/hooks/pretooluse_bash.py"
else
  FAIL=$((FAIL + 1)); echo "  FAIL  a dispatch must run pretooluse_bash.py (got: $(cat "$WORK/dispatched" 2>/dev/null))"
fi
if grep -q "^$WORK/home/.claude/hooks/pretooluse_bash.py\$" "$WORK/dispatched" 2>/dev/null; then
  PASS=$((PASS + 1)); echo "  PASS  the dispatcher path is resolved from \$HOME (check_safety_core_parity reads this literal)"
else
  FAIL=$((FAIL + 1)); echo "  FAIL  the dispatcher path must be \$HOME/.claude/hooks/pretooluse_bash.py (got: $(cat "$WORK/dispatched" 2>/dev/null))"
fi
if grep -Fq 'python3 "$HOME/.claude/hooks/pretooluse_bash.py"' "$GATE"; then
  PASS=$((PASS + 1)); echo "  PASS  source keeps the literal python3 \"\$HOME/.claude/hooks/pretooluse_bash.py\" invocation"
else
  FAIL=$((FAIL + 1)); echo "  FAIL  source lost the literal dispatcher invocation check_safety_core_parity.py scans for"
fi

echo "shim hygiene -- the three live gate shims must stay out of strict mode"
# Per the hook contract only exit code 2 blocks a tool call; any other nonzero exit is a
# NON-blocking hook error. So strict mode inside a shim does not deny anything: it makes the
# guard the shim fronts silently NOT run for that call, and adds an error to every call. The
# shims exist to reach their final `exit 0` / dispatch, so none of them takes `set -e`, `-u`
# or `pipefail`. POST_BASH_GATE_SRC / AGENT_ROUTER_PATH_SRC point at candidate copies, like
# BASH_GATE_SRC does for the gate under test.
SHIM_NAMES=(bash_gate.sh post_bash_gate.sh agent_router_path.sh)
SHIM_PATHS=("$GATE" "${POST_BASH_GATE_SRC:-$HERE/../post_bash_gate.sh}" "${AGENT_ROUTER_PATH_SRC:-$HERE/../agent_router_path.sh}")
for i in 0 1 2; do
  name="${SHIM_NAMES[$i]}"
  shim="${SHIM_PATHS[$i]}"
  if [ ! -f "$shim" ]; then
    FAIL=$((FAIL + 1)); echo "  FAIL  $name: not found at $shim"
    continue
  fi
  if grep -Ev '^[[:space:]]*#' "$shim" | grep -Eq '^[[:space:]]*set[[:space:]]+-[A-Za-z]*[eu]|set[[:space:]]+-o[[:space:]]+(errexit|nounset|pipefail)'; then
    FAIL=$((FAIL + 1)); echo "  FAIL  $name must not enable set -e / -u / pipefail"
  else
    PASS=$((PASS + 1)); echo "  PASS  $name: no set -e / -u / pipefail outside comments"
  fi
  if bash -n "$shim" 2>/dev/null; then
    PASS=$((PASS + 1)); echo "  PASS  $name: bash -n"
  else
    FAIL=$((FAIL + 1)); echo "  FAIL  $name: bash -n reports a syntax error"
  fi
  if command -v shellcheck >/dev/null 2>&1; then
    if shellcheck -S warning "$shim" >/dev/null 2>&1; then
      PASS=$((PASS + 1)); echo "  PASS  $name: shellcheck -S warning clean"
    else
      FAIL=$((FAIL + 1)); echo "  FAIL  $name: shellcheck -S warning reports findings"
    fi
  else
    echo "  SKIP  $name: shellcheck not installed"
  fi
done

echo
echo "passed=$PASS failed=$FAIL"
[ "$FAIL" -eq 0 ]
