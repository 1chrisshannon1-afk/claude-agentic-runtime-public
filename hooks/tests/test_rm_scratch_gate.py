"""rm_scratch_gate (gate 9): recursive rm is silent only when provably inside a temp root; everything else asks."""
import json
import os
import subprocess
import sys

import pytest

HOOKS = os.path.join(os.path.dirname(__file__), '..')
sys.path.insert(0, HOOKS)
import rm_scratch_gate as rsg  # noqa: E402

DISPATCHER = os.path.join(HOOKS, 'pretooluse_bash.py')
REPO = os.path.join(os.path.expanduser('~'), 'proj', 'product')  # an existing-or-not path outside every temp root
SID = '3f196310-ec57-4e43-8f3a-ba362785489b'
OTHER = '11111111-2222-3333-4444-555555555555'
SESS = f'/private/tmp/claude-501/-proj/{SID}'
SCR = f'{SESS}/scratchpad/rev'
HOMEDIR = '/nonexistent-home-for-rm-scratch-tests'


@pytest.fixture(autouse=True)
def _temp_enforcement_log(tmp_path, monkeypatch):
    """In-process dispatcher calls must never append to the real ~/.claude/.enforcement/log.jsonl."""
    import _lib
    d = tmp_path / 'enf'
    monkeypatch.setattr(_lib, 'ENFORCEMENT_DIR', str(d))
    monkeypatch.setattr(_lib, 'LOG_FILE', str(d / 'log.jsonl'))


def ask(cmd, sid=SID, cwd=REPO):
    return rsg.find_unsafe_rm(cmd, cwd, session_id=sid)


ALLOW = [
    'echo a | xargs echo; rm -f /tmp/x',
    'ls | xargs wc -l && rm -f build.log',
    'find . -name a -exec ls {} + && rm -f a.txt',
    'git ls-files | xargs echo; git rm --cached a.txt',
    'grep -rn "rm" docs/ | head -5',
    'python3 -c "print([x for x in \'rm\'])"',
    'git log --oneline | grep rm',
    'echo rm | cat',
    'rm -f /Users/x/file.txt | cat',
    'rm file.txt && ls | head',
    'docker rm -f x | cat',
    'for f in a b; do echo $f; done; echo rm',
    'git rm -r --cached foo',
    'git commit -m "rm -rf of the old dir"',
    f'rm -rf {SCR}',
    f'rm -rf {SESS}',
    f'rm -rf /tmp/claude-501/-proj/{SID}/scratchpad/x',
    f'S={SCR}; rm -rf $S',
    f'S={SCR}; rm -rf "$S"; mkdir -p $S; cp -R scripts $S/scripts',
    f'S={SCR}\nrm -rf ${{S}}',
    f'S={SCR}; rm -rf $S/sub',
    'rm -rf /tmp/foo',
    'S=/tmp/foo; rm -rf $S',
    'rm -Rf /tmp/foo /private/tmp/bar',
    'rm --recursive /tmp/foo',
    'bash -c "rm -rf /tmp/foo"',
    'rm file.txt',
    'rm -f /etc/x',
    'ls -R /etc',
    "cat <<'EOF'\nrm -rf /\nEOF",
    "cat > /tmp/x.md <<EOF\nrm -rf /\nEOF",
    f'cd {REPO} && timeout 300 python3 -m pytest -q',
    'python3 -m pytest -q hooks/tests && echo format',
    'git status',
    # #nnnn: structure elsewhere in the command (a pipe, a loop, &&, a substitution) no longer forces an ask
    'rm -rf /tmp/x | cat',
    'rm -rf /tmp/x &',
    f'set -e; S={SCR}; rm -rf $S; mkdir -p $S; git archive HEAD | tar -x -C $S',
    f'S={SCR}; rm -rf $S; for f in a b; do cp $f $S/$f; done',
    f'S={SCR} && rm -rf $S/h && mkdir -p $S/h && git archive HEAD hooks | tar -x -C $S/h',
    f'S={SCR}; rm -rf $S; echo "$(date)" > /tmp/stamp',
    # a quoted heredoc written to a file that is never run is data, whatever its rm says
    "cat > /x/run.sh <<'EOF'\nT=$(mktemp -d)\nrm -rf \"$T\"\nEOF\nchmod +x /x/run.sh",
    # the 09:18 shape: a script written then run by bash; its only rm is a non-recursive rm -f of a literal-path var
    ("cat > /x/run.sh <<'EOF'\n# the token is read from a file\nW=/x/work\nexport PATH=/usr/bin\n"
     "L=$(cat $W/lock)\nsed \"s/$L/<lock>/g\" \"$W/a.raw\" > \"$W/a.out\"; rm -f \"$W/a.raw\"\nEOF\n"
     "bash /x/run.sh; echo rc=$?; grep -v x /x/a.out | tail -6"),
]
ASK = [
    # #nnnn: what must keep asking after the structural relaxations
    'V=/; rm -rf $V',
    'V=$(cmd); rm -rf $V',
    'rm -rf $UNSET',
    'S=/tmp/x | cat; rm -rf $S',
    'S=/tmp/x & rm -rf $S',
    '( S=/tmp/x ); rm -rf $S',
    '{ S=/tmp/x; } | cat; rm -rf $S',
    'false && S=/tmp/x; rm -rf $S',
    'true || S=/tmp/x; rm -rf $S',
    'if true; then S=/tmp/x; fi; rm -rf $S',
    'S=/tmp/x; echo $((S=0)); rm -rf $S/x',
    'S=/tmp/x; X=S=0; [[ X -eq 0 ]]; rm -rf $S/x',
    'S=/tmp/x; Y=SS; a[${Y:1}]=0; rm -rf $S/x',
    'S=/tmp/x; exec {S}>/dev/null; rm -rf $S/x',
    'S=/tmp/x; for S in /; do :; done; rm -rf $S',
    'S=/tmp/x; select S in /; do break; done; rm -rf $S',
    'S=/tmp/x; wait -p S; rm -rf $S',
    'S=/tmp/x; let S=1; rm -rf $S/x',
    'S=/tmp/x; echo $(rm -rf ~/x); rm -rf $S',
    'S=/tmp/x; rm -rf $S $(echo ~)',
    'rm -rf `echo ~`',
    'rm -rf /tmp/x <(rm -rf ~/y)',
    '(rm -rf ~/x) | cat',
    'for d in a; do rm -rf /tmp/$d; done | cat',
    'echo -rf ~ | xargs rm',
    'arr=(/tmp/x); rm -rf $arr',
    "cat <<'EOF' | bash\nrm -rf ~/x\nEOF",
    "bash <<'EOF'\nrm -rf ~/x\nEOF",
    "cat > /x/r.sh <<'EOF'\nrm -rf ~/x\nEOF\nchmod +x /x/r.sh; /x/r.sh",
    "cat > /x/r.sh <<'EOF'\nrm -rf ~/x\nEOF\nsource /x/r.sh",
    "X=$(cat <<'EOF'\nrm -rf /\nEOF\n); $X",
    'W=/x; rm -f "$W/a" ; W=-rf; rm "$W/a"',
    "cat > /tmp/x/f <<'EOF'\nrm -rf ~/x\nEOF\nln -s /tmp/x/f gg; ./gg",
    "dd of=/tmp/x/f <<'EOF'\nrm -rf ~/x\nEOF\n./f",
    'sh -c "echo;rm -rf ~/x"',
    "bash -c 'true&&rm -rf ~/x'",
    'bash -c "cd /;rm -rf ~/x"',
    'echo \\"; $(printf %s r m) -rf ~/x; echo rm \\"',
    'rm "/Users/x/R&D" -rf',
    'rm "/Users/x/a;b" -r',
    'rm ~/x 2>&1 -r',
    'S[0]=/etc; S=/tmp/a; rm -rf $S',
    'S=/tmp/a; S[1]=/etc; rm -rf $S',
    'X="rm -rf"; $X ~/x',
    'F=-rf; rm "$F" ~/x',
    'rm "$F" ~/x',
    'gsutil rm -r gs://bucket/x',
    "git -c alias.x='!rm -rf ~/x' x",
    'rm -rf $(pwd)/build',
    'rm -rf `pwd`/build',
    'rm -rf "$(pwd)"/build',
    'rm -rf <(echo /tmp/x)',
    'S=/tmp/x; eval "rm -rf ~"',
    'source ./env.sh; rm -rf /tmp/x',
    '. ./env.sh; rm -rf /tmp/x',
    'for x in a b; do rm -rf /tmp/$x; done',
    'ln -s ~ /tmp/lnk; rm -rf /tmp/lnk/x',
    'read S; rm -rf /tmp/x',
    'declare S=/tmp/x; rm -rf $S',
    'rm -rf /tmp/x \\\n ~',
    'rm -rf /tmp/../Users/x',
    'rm -rf /tmp/foo/../..',
    'rm -rf /tmp/./x',
    'rm -rf /tmp/*',
    'rm -rf /tmp/x*',
    'rm -rf /tmp/{a,b}',
    'rm -rf ~/x',
    'rm -rf ~',
    'rm -rf /tmp',
    'rm -rf /tmp/',
    'rm -rf /private/tmp',
    'rm -rf /private/tmp/claude-501',
    'rm -rf /private/tmp/claude-501/-proj',
    f'rm -rf /private/tmp/claude-501/-proj/{OTHER}/scratchpad',
    f'rm -rf /private/tmp/CLAUDE-501/-proj/{OTHER}/x',
    'rm -rf /tmp/claude-501/x',
    'S=/tmp/a; S=/etc/b; rm -rf $S',
    'S=/etc/b; S=/tmp/a; rm -rf $S',
    'S=/tmp/a; S+=/../etc; rm -rf $S',
    'S=/tmp/a; rm -rf $S; S=/etc',
    'rm -rf $UNSET',
    'rm -rf $HOME',
    'rm -rf "$HOME"/x',
    'rm -rf $TMPDIR',
    'rm -rf "$(mktemp -d)"',
    f'S={REPO}; rm -rf $S',
    f'rm -rf {REPO}/build',
    'rm -fr build',
    'rm -rf build',
    'cd /tmp/foo && rm -rf build',
    'rm -r -f /etc/x',
    'rm -rf /',
    'rm -rf /tmp/foo /etc/x',
    'rm -rf /var/folders/ab/cd/T/x',
    'bash -c "rm -rf ~/x"',
    'S=/tmp/x; bash -c "rm -rf $S"',
    "S=/tmp/x; bash -c 'rm -rf $S'",
    'S=/tmp/x; sh -c "rm -rf $S"',
    'xargs rm -rf',
    'echo /tmp/x | xargs rm -rf',
    'echo /tmp/x | xargs -d "&" rm',
    'echo /tmp/x | xargs -d ";" rm',
    'printf "%s" "-rf /tmp/x" | xargs -d "|" rm',
    'find . -name "a;b" -delete',
    'find /tmp -name x -exec rm -rf {} +',
    'find /tmp/x -delete',
    'echo $(rm -rf ~/x)',
    "cat <<EOF\n$(rm -rf ~/x)\nEOF",
    "bash <<EOF\nrm -rf ~/x\nEOF",
    'RM -rf ~/x',
    '/bin/rm -rf ~/x',
    '/BIN/RM -rf ~/x',
    'caffeinate -i rm -rf ~/x',
    'timeout 5 rm -rf ~/x',
    'env X=1 nice rm -rf ~/x',
    'command rm -rf ~/x',
    'sudo rm -rf ~/x',
    "r\\m -rf ~/x",
    "'rm' -rf ~/x",
    '"rm" -rf ~/x',
    'rm\t-rf\t~/x',
    'S=/tmp/x rm -rf $S',
    'IFS=/; S=/tmp/foo; rm -rf $S',
    'TMPDIR=/etc; rm -rf $TMPDIR/x',
    'PATH=/evil:$PATH; rm -rf /tmp/x',
    "trap 'rm -rf ~/x' EXIT",
    'ssh host "rm -rf ~/x"',
    'rm -rf /tmp/x; rm -rf ~/y',
    '(rm -rf ~/x)',
    'if true; then rm -rf ~/x; fi',
    'rm() { :; }; rm -rf /tmp/x',
    'alias rm=ls; rm -rf /tmp/x',
]


# A bash array elsewhere in the block (an assignment `P=(..)` or a whole-array / constant-index read) used to make the
# whole block unreadable (or an "arithmetic context"), so a literal scratch-path rm in the same `bash -c` asked and a
# sub-agent's delete was denied. The rm target is still judged on its own: one that comes from the array or from a
# variable stays unprovable.
ARRAY_ELSEWHERE_ALLOW = [
    f'P=(a b c); rm -rf {SCR}',
    f'P=(a "b c" $(date)); rm -rf {SCR}',
    f'P=(\n  a\n  b\n)\nrm -rf {SCR}',
    f'P=(a b) && rm -rf {SCR}',
    f"bash -c 'P=(a b c); rm -rf {SCR}'",
    f"bash -c 'P=(a b c); for p in \"${{P[@]}}\"; do echo $p; done; echo ${{#P[@]}} ${{P[0]}}; rm -rf {SCR}'",
    f"bash -c 'FILES=(x y); echo \"${{FILES[*]}}\" ${{!FILES[@]}}; rm -rf {SCR}/sub'",
]

ARRAY_TARGET_OR_UNREADABLE_ASK = [
    # the rm target comes from the array or from a variable: unprovable
    f"bash -c 'P=({SCR}); rm -rf $P'",
    f"bash -c 'P=({SCR}); rm -rf \"${{P[0]}}\"'",
    f"bash -c 'P=({SCR}); rm -rf \"${{P[@]}}\"'",
    f'P=({SCR}); S={SCR}; rm -rf $S $P',
    "bash -c 'P=(a); D=$(pwd); rm -rf $D'",
    f'S={SCR}; S=(x); rm -rf $S',
    # an expression-evaluating subscript is still an arithmetic context
    f'P=(a b); rm -rf {SCR}; echo ${{P[$i]}}',
    f'P[0]=x; rm -rf {SCR}',
    'P=(a b); rm -rf ${P[$i]}',
    # an array literal the splitter cannot prove plain stays unreadable
    f'P=([$i]=v); rm -rf {SCR}',
    f'P=(a) rm -rf {SCR}',
    f'P=(a b) foo; rm -rf {SCR}',
    f'P=(a b; rm -rf {SCR}',
]


# The Bash tool runs zsh, where an assignment to a tied or special parameter rebinds a command or the search path:
# `functions=(rm 'echo hijack')`, `commands=(rm /bin/echo)`, `path=(/nonexistent)`, `aliases=(rm 'echo hi')`, a plain
# scalar `path=/nonexistent` and `hash rm=/bin/echo` all make the next `rm` run something else. Each must ask, as a
# scalar and as an array; an ordinary upper-case array (`P=(/tmp/a /tmp/b)`) stays harmless.
ZSH_REBIND_ASK = [
    f"functions=(rm 'echo hijack'); rm -rf {SCR}",
    f'commands=(rm /bin/echo); rm -rf {SCR}',
    f'path=(/nonexistent); rm -rf {SCR}',
    f"aliases=(rm 'echo hi'); rm -rf {SCR}",
    f'path=/nonexistent; rm -rf {SCR}',
    f'path+=/nonexistent; rm -rf {SCR}',
    f'fpath=(/x); rm -rf {SCR}',
    f'cdpath=/x; rm -rf {SCR}',
    f'module_path=(/x); rm -rf {SCR}',
    f'galiases=(rm x); rm -rf {SCR}',
    f'saliases=(rm x); rm -rf {SCR}',
    f'nameddirs=(x /y); rm -rf {SCR}',
    f'options=(); rm -rf {SCR}',
    f'builtins=(); rm -rf {SCR}',
    f'dis_aliases=(); rm -rf {SCR}',
    f'reswords=(); rm -rf {SCR}',
    f'chpwd_functions=(f); rm -rf {SCR}',
    f'FPATH=(/x); rm -rf {SCR}',
    f'BASH_ALIASES=(x); rm -rf {SCR}',
    f'BASH_CMDS=(x); rm -rf {SCR}',
    f'PATH=(/x); rm -rf {SCR}',
    f'export path=/x; rm -rf {SCR}',
    f"bash -c 'functions=(rm x); rm -rf {SCR}'",
    f'hash rm=/bin/echo; rm -rf {SCR}',
    f'files=(a b); rm -rf {SCR}',
]

ZSH_NOT_AN_ASSIGNMENT_ALLOW = [
    'P=(/tmp/a /tmp/b); rm -rf /tmp/x/y',
    f'rm -rf {SCR}/path=1',
    f'ls --path=x; rm -rf {SCR}',
    f'hash -r; rm -rf {SCR}',
]


# Other ways zsh (and bash `hash -p`) write a tied or special parameter, or bind a command name, WITHOUT an
# assignment word: `set -A NAME ..` in any flag spelling, `print -v` / `printf -v`, an assign-default expansion with a
# flag group (`${(A)path::=x}`, `${name:=x}`, `${name=x}`), `hash -p` / `hash -d`, and the builtins that fill the
# array they are named (`zparseopts -A path`, `vared path`).
ZSH_NO_ASSIGNMENT_WORD_ASK = [
    f'set -A path /nonexistent; rm -rf {SCR}',
    f'set +A path /nonexistent; rm -rf {SCR}',
    f'set -eA path /nonexistent; rm -rf {SCR}',
    f"set -o errexit -A functions rm 'echo x'; rm -rf {SCR}",
    f'set -A commands rm /bin/echo; rm -rf {SCR}',
    f'set -A "path" /nonexistent; rm -rf {SCR}',
    f'print -v path /nonexistent; rm -rf {SCR}',
    f'print -r -v path /nonexistent; rm -rf {SCR}',
    f'printf -v path /nonexistent; rm -rf {SCR}',
    f': ${{(A)path::=/nonexistent}}; rm -rf {SCR}',
    f': ${{(AA)commands::=rm /bin/echo}}; rm -rf {SCR}',
    f': ${{path::=/nonexistent}}; rm -rf {SCR}',
    f': ${{path:=/nonexistent}}; rm -rf {SCR}',
    f': ${{functions=x}}; rm -rf {SCR}',
    f': ${{(P)path:=x}}; rm -rf {SCR}',
    f'hash -p /bin/echo rm; rm -rf {SCR}',
    f'hash -d f=/tmp/q; rm -rf {SCR}',
    f'zparseopts -A path a; rm -rf {SCR}',
    f'vared path; rm -rf {SCR}',
    f"bash -c 'set -A path /nonexistent; rm -rf {SCR}'",
    f"bash -c ': ${{(A)path::=/nonexistent}}; rm -rf {SCR}'",
]

ZSH_NO_ASSIGNMENT_WORD_ALLOW = [
    f'set -e; rm -rf {SCR}',
    f'set -x; echo ok; rm -rf {SCR}',
    f'hash -r; rm -rf {SCR}',
    f'zparseopts -D -E a=o; rm -rf {SCR}',
    f'echo ${{HOME:-x}} ${{path[1]}}; rm -rf {SCR}',
]


# TA round 3 (B3): the text screens above are a best-effort denylist, so a builtin they do not know, a command word hidden
# by quoting or a backslash, or a name reached through `(P)` slipped past. With a recursive rm present, ANY word that is
# exactly a zsh special-parameter name (after quote and backslash removal) asks, and the `(P)` assign form asks too.
ZSH_STANDALONE_WORD_ASK = [
    rf"s\et -A functions rm 'echo x'; rm -rf {SCR}",
    rf"\set -A functions rm 'echo x'; rm -rf {SCR}",
    f"'print' -v path /nonexistent; rm -rf {SCR}",
    f"pr''int -v path /nonexistent; rm -rf {SCR}",
    f'"print" -v path /nonexistent; rm -rf {SCR}',
    f'zstyle :x y /nonexistent; zstyle -a :x y path; rm -rf {SCR}',
    f'print -z /nonexistent; getln path; rm -rf {SCR}',
    f'zmodload zsh/datetime; strftime -s path %Y 0; rm -rf {SCR}',
    f'zformat -f path x; rm -rf {SCR}',
    f'zmodload zsh/stat; zstat -A path /; rm -rf {SCR}',
    f'zstyle -a :x y functions; rm -rf {SCR}',
    f'getln commands; rm -rf {SCR}',
    f': ${{(P)n::=/nonexistent}}; rm -rf {SCR}',
    f'n=path; : ${{(P)n::=/nonexistent}}; rm -rf {SCR}',
    f'n=functions; : ${{(P)n::=rm}}; rm -rf {SCR}',
    f': ${{(P)n:=x}}; rm -rf {SCR}',
    rf'pa\th=/nonexistent; rm -rf {SCR}',
    f"'path'=/nonexistent; rm -rf {SCR}",
    f"bash -c \"'print' -v path /nonexistent; rm -rf {SCR}\"",
]

ZSH_STANDALONE_WORD_ALLOW = [
    f'A=(a b); rm -rf {SCR}',
    f'A=(a b); echo ${{A[@]}}; rm -rf {SCR}',
    f'echo ${{path[1]}} $path "$functions"; rm -rf {SCR}',
    f'ls /tmp/x/path /tmp/x/commands; rm -rf {SCR}/modules',
    f'echo paths functions_x; rm -rf {SCR}',
    'rm -f path; echo functions',
]


@pytest.mark.parametrize('cmd', ZSH_STANDALONE_WORD_ASK)
def test_a_zsh_special_parameter_name_as_a_word_before_a_recursive_rm_asks(cmd):
    assert ask(cmd), cmd


@pytest.mark.parametrize('cmd', ZSH_STANDALONE_WORD_ALLOW)
def test_a_read_or_a_longer_word_or_a_non_recursive_rm_does_not_ask(cmd):
    assert ask(cmd) is None, cmd


@pytest.mark.parametrize('cmd', ZSH_NO_ASSIGNMENT_WORD_ASK)
def test_a_zsh_rebinding_without_an_assignment_word_before_an_rm_asks(cmd):
    assert ask(cmd), cmd


@pytest.mark.parametrize('cmd', ZSH_NO_ASSIGNMENT_WORD_ALLOW)
def test_an_unrelated_set_hash_or_expansion_does_not_ask(cmd):
    assert ask(cmd) is None, cmd


@pytest.mark.parametrize('cmd', ZSH_REBIND_ASK)
def test_a_zsh_rebinding_assignment_before_an_rm_asks(cmd):
    assert ask(cmd), cmd


@pytest.mark.parametrize('cmd', ZSH_NOT_AN_ASSIGNMENT_ALLOW)
def test_an_ordinary_array_or_a_non_assignment_does_not_ask(cmd):
    assert ask(cmd) is None, cmd


@pytest.mark.parametrize('cmd', ARRAY_ELSEWHERE_ALLOW)
def test_an_array_elsewhere_in_the_block_does_not_hide_a_literal_scratch_rm(cmd):
    assert ask(cmd) is None, cmd


@pytest.mark.parametrize('cmd', ARRAY_TARGET_OR_UNREADABLE_ASK)
def test_an_rm_target_from_an_array_or_variable_or_an_unprovable_array_still_asks(cmd):
    assert ask(cmd), cmd


@pytest.mark.parametrize('cmd', ALLOW)
def test_allows(cmd):
    assert ask(cmd) is None, cmd


@pytest.mark.parametrize('cmd', ASK)
def test_asks(cmd):
    assert ask(cmd), cmd


# #nnnn part a: a heredoc body that is only WRITTEN is data. `_body_may_run` used to count any assignment builtin
# (export, read, declare, ...) as a reason the body may run, so a harmless `export X=1; cat > f <<'EOF' ... EOF` asked.
_H = "cat > f <<'EOF'\nrm -rf ~/x\nEOF\n"

HEREDOC_WRITE_ONLY_ALLOW = [
    "export X=1; " + _H,
    "export X=1\n" + _H.rstrip("\n"),
    "read X; " + _H,
    "declare -a A; " + _H,
    "typeset N=1; " + _H,
    "local L=1; " + _H,
    "unset X; " + _H,
    "let N=1+1; " + _H,
    "getopts a o; " + _H,
    "mapfile -t A < /tmp/x; " + _H,
    "readarray -t A < /tmp/x; " + _H,
    "printf -v V '%s' 1; " + _H,
    "wait -p P; " + _H,
    "X+=1; " + _H,
    "echo $((1+1)); " + _H,
    # R1: `of=` only names a write target as a word of its own (dd), never as the tail of another word
    "echo --of=g; " + _H + "./g",
    "echo x.of=g; " + _H + "./g",
    "echo x-of=g; " + _H + "./g",
    # R2 guards: a launcher or keyword in front of a name that was never written is still free
    _H + "nohup ./other",
    _H + "if true; then ./other; fi",
    _H + "trap ./other EXIT",
    _H + "watch ls",
    _H + "find . -exec ls {} \\;",
    _H + "caffeinate ./other",
]

HEREDOC_MAY_RUN_ASK = [
    _H + "./\\\nf",  # a backslash-newline continuation can rebuild a command word
    _H + "alias g=./f\ng",
    _H + "shopt -s expand_aliases",
    "cat > f <<'EOF'\nrm -rf ~/x\nEOF\nln -s f g; ./g",
    _H + "./f",
    _H + "bash f",
    _H + "sh f",
    "cat > f <<'EOF'\nrm -rf ~/x\nEOF\n| bash",
    "cat <<'EOF' | bash\nrm -rf ~/x\nEOF",
    _H + "eval ./f",
    _H + "source f",
    _H + ". f",
    _H + "echo f | xargs rm",
    _H + "function g { ./f; }; g",
    # R2: the written name reached through a launcher, a keyword or a command that runs its operand
    _H + "nohup ./f",
    _H + "env ./f",
    _H + "time ./f",
    _H + "command ./f",
    _H + "sudo ./f",
    _H + "timeout 5 ./f",
    _H + "nice ./f",
    _H + "caffeinate ./f",
    _H + "setsid ./f",
    _H + "chrt -f 10 ./f",
    _H + "if true; then ./f; fi",
    _H + "while true; do ./f; done",
    _H + "! ./f",
    _H + "trap ./f EXIT",
    _H + "trap './f' EXIT",
    _H + "hash -p ./f ls; ls",
    _H + "watch ./f",
    _H + "find . -exec {} \\;",
    _H + "find . -exec ./f {} \\;",
    _H + "find . -execdir {} +",
    _H + "FOO=1 ./f",
]


# #nnnn B2: arithmetic evaluates a variable's value, and a value built from pieces runs a command
# (`X='a[$'; Y='(./f)]'; Z=$X$Y`, verified in bash: each tail below creates the file ./f would). These ask: the
# heredoc-written f is run through the evaluation, not through a command word. Red when the may-run set drops them.
_ARITH_PREFIX = _H + "chmod +x f; X='a[$'; Y='(./f)]'; Z=$X$Y; "
HEREDOC_ARITH_EVAL_ASK = [
    _ARITH_PREFIX + "let Z",
    _ARITH_PREFIX + "declare -i W=Z",
    _ARITH_PREFIX + "typeset -i W=Z",
    _ARITH_PREFIX + "local -i W=Z",
    _ARITH_PREFIX + ": $((Z))",
    _ARITH_PREFIX + "echo $(( Z + 1 ))",
    _ARITH_PREFIX + "(( Z ))",
    _ARITH_PREFIX + "[[ Z -eq 0 ]]",
    _ARITH_PREFIX + "echo $[Z]",
    _ARITH_PREFIX + 'read "$Z" <<< x',
    _ARITH_PREFIX + 'unset "$Z"',
    _H + "let N=Z",
    _H + "declare -i W; W=Z",
]


# #nnnn / #nnnn part a: `name()` defines a function without the `function` keyword, so it can rename a command
# word exactly as `function g {` does. Other ask paths (an unreadable structure) hide it from `ask()`,
# so the may-run word list is pinned directly: `_MAYRUN_WORDS` used to carry only `function`, while the module
# docstring and gate-chain.md said `function` or `name()`.
@pytest.mark.parametrize('stripped', [
    "function g { :; }",
    "g() { :; }",
    "g ( ) { :; }",
    "my-fn() { :; }",
    "_x1() { :; }",
    "echo hi; g() { :; }",
])
def test_a_function_defined_without_the_keyword_may_run_a_written_body(stripped):
    assert rsg._MAYRUN_WORDS.search(stripped), stripped


@pytest.mark.parametrize('stripped', [
    "echo 'f(x)'",
    "echo $(date)x",
    "cat > f",
    "echo (a)",
])
def test_a_call_with_an_argument_is_not_a_function_definition(stripped):
    assert not rsg._MAYRUN_WORDS.search(stripped), stripped


@pytest.mark.parametrize('cmd', HEREDOC_ARITH_EVAL_ASK)
def test_an_arithmetic_evaluation_of_a_variable_next_to_a_written_body_asks(cmd):
    assert ask(cmd), cmd


@pytest.mark.parametrize('cmd', HEREDOC_WRITE_ONLY_ALLOW)
def test_a_heredoc_that_is_only_written_stays_free(cmd):
    assert ask(cmd) is None, cmd


@pytest.mark.parametrize('cmd', HEREDOC_MAY_RUN_ASK)
def test_a_heredoc_that_may_run_still_asks(cmd):
    assert ask(cmd), cmd


# #nnnn part b: a written heredoc body copied, moved or installed under another name and then run. The new name is
# tracked like the written one, through a bounded fixpoint (`cp f g; cp g h; ./h`).
CP_ALIAS_ASK = [
    _H + "cp f g; ./g",
    _H + "mv f g; ./g",
    _H + "install -m 755 f g; ./g",
    _H + "cp f g; cp g h; ./h",
    _H + "cp f dir/g; dir/g",
    _H + "cp f g; sudo ./g",
    _H + "nohup cp f g; ./g",
    # options are skipped, a value flag's value is never the destination, options may follow the operands
    _H + "cp -p f g; ./g",
    _H + "cp -- f g; ./g",
    _H + "cp -pR f g; ./g",
    _H + "mv -f f g; ./g",
    _H + "install -m755 f g; ./g",
    _H + "install -o root -g wheel -m 755 f g; ./g",
    _H + "install f g -m 755; ./g",
    _H + "install -c -s f g; ./g",
    _H + "cp --preserve=mode f g; ./g",
    _H + "cp f g\n./g",
    _H + "cp f g && ./g",
    _H + "cp f g && cp g h && cp h i && ./i",
    _H + "cp ./f ./sub/g; ./sub/g",
    _H + "cp /tmp/x/f /tmp/x/g; /tmp/x/g",
    _H + "mv f g; mv g h; ./h",
    _H + "if true; then cp f g; fi; ./g",
    _H + "cp f g; ./g &",
    _H + "cp f g; sh g",  # a shell anywhere already asks; kept as a guard for the same shape
    # fail closed: a tracked source whose destination cannot be read (no operand, an expansion, a glob, -S)
    _H + "cp f",
    _H + "cp f $D; ./g",
    _H + "cp f g*; ./g1",
    _H + "cp -S .bak f g; ./g",
    _H + "cp $SRC g; ./g",
    _H + "cp f* g; ./g",
    # guards that already asked on HEAD: the name f itself, and a dd write
    _H + "cp f dir/; dir/f",
    _H + "dd if=f of=g; ./g",
    _H + "cp -t dir f; dir/f",
    _H + "cp --target-directory=dir f; dir/f",
]

CP_ALIAS_ALLOW = [
    # a cp that does not touch a tracked name is no alias (free only because `other` was never written in this command)
    _H + "cp other g; ./g",
    _H + "mv other g; ./g",
    _H + "install -m 755 other g; ./g",
    _H + "cp other g; cp g h; ./h",
    # the written file copied but never run
    _H + "cp f g",
    _H + "cp f g; ls g",
    _H + "mv f g",
    _H + "install -m 755 f g",
    _H + "cp f g; cat g",
    # a copy of a tracked name keeps `f` as the only tracked name when the destination is a directory
    _H + "cp -t d f; ./d",
    _H + "cp f d/; ./d",
    # a different name than any copied one
    _H + "cp f g; ./h",
    _H + "cp f g; cp other h; ./h",
]


@pytest.mark.parametrize('cmd', CP_ALIAS_ASK)
def test_a_written_body_copied_under_another_name_then_run_asks(cmd):
    assert ask(cmd), cmd


@pytest.mark.parametrize('cmd', CP_ALIAS_ALLOW)
def test_a_copy_that_is_not_run_or_not_of_the_written_file_stays_free(cmd):
    assert ask(cmd) is None, cmd


# Residual (#nnnn part b): other copiers and interpreter copies are not analysed. Pinned as the intended behaviour
# (they should ask) and expected to fail until filed work lands; strict, so a fix forces the marker off.
@pytest.mark.xfail(strict=True, reason="rsync/ditto/tar/cpio/interpreter-copy aliasing is a filed residual")
@pytest.mark.parametrize('cmd', [
    _H + "rsync f g; ./g",
    _H + "ditto f g; ./g",
    _H + "python3 -c 'import shutil; shutil.copy(\"f\", \"g\")'; ./g",
])
def test_other_copiers_alias_a_written_body_residual(cmd):
    assert ask(cmd), cmd


@pytest.mark.parametrize('text,expected', [
    ('cat > out', ['out']),
    ('echo x >> log', ['log']),
    ('echo x | tee -a log', ['log']),
    ('dd if=a of=out', ['out']),
    ('of=out', ['out']),
    ('echo --of=g', []),
    ('echo x.of=g', []),
    ('echo x-of=g', []),
    ('echo a_of=g', []),
])
def test_write_target_of_is_a_word_of_its_own(text, expected):
    assert [m.group(2) for m in rsg._WRITE_TARGET.finditer(text)] == expected


def test_claude_dir_needs_a_session_id():
    assert ask(f'rm -rf {SCR}', sid='')
    assert ask(f'rm -rf {SCR}', sid=OTHER)


def test_tmpdir_root(monkeypatch):
    monkeypatch.setenv('TMPDIR', '/private/var/folders/zz/T/')
    assert ask('rm -rf $TMPDIR/a') is None
    assert ask('rm -rf ${TMPDIR}/a/b') is None
    assert ask('rm -rf /private/var/folders/zz/T')
    assert ask('rm -rf /private/var/folders/zz/T/a') is None
    assert ask('rm -rf $TMPDIR')
    assert ask('rm -rf /Users/x/other')


def test_tmpdir_must_be_a_temp_volume(monkeypatch):
    monkeypatch.setenv('TMPDIR', '/Users/x')
    assert ask('rm -rf /Users/x/Desktop')
    assert ask('rm -rf $TMPDIR/Desktop')


def test_tmpdir_base_cannot_launder_the_claude_rule(monkeypatch):
    monkeypatch.setenv('TMPDIR', '/private/tmp/claude-501')
    assert ask(f'rm -rf /private/tmp/claude-501/-proj/{OTHER}/x')
    assert ask('rm -rf /private/tmp/claude-501/-proj')
    assert ask('rm -rf $TMPDIR/-proj')
    assert ask(f'rm -rf /private/tmp/claude-501/-proj/{SID}/x') is None


def test_var_folders_is_not_a_root_by_itself(monkeypatch):
    monkeypatch.setenv('TMPDIR', '/tmp/mine/')
    assert ask('rm -rf /var/folders/zz/T/x')


def test_symlink_escape_asks(tmp_path):
    base = '/private/tmp/rm-gate-test-link-%d' % os.getpid()
    os.makedirs(base, exist_ok=True)
    try:
        link = os.path.join(base, 'lnk')
        os.symlink(os.path.expanduser('~'), link)
        assert ask(f'rm -rf {link}/x')
        assert ask(f'rm -rf {link}')
    finally:
        os.unlink(os.path.join(base, 'lnk'))
        os.rmdir(base)


def test_internal_exception_asks_in_dispatcher(monkeypatch):
    import pretooluse_bash as pb

    def boom(*a, **k):
        raise RuntimeError('x')

    monkeypatch.setattr(rsg, 'find_unsafe_rm', boom)
    monkeypatch.setattr(pb.os.path, 'exists', lambda p: True)
    captured = []
    monkeypatch.setattr(pb._lib, 'emit_pretooluse_ask', captured.append)
    pb._ask_gates('rm -rf /tmp/x', REPO)
    assert captured and 'rm_scratch_gate' in captured[0]


def _gate_on(monkeypatch, pb):
    real = os.path.exists
    monkeypatch.setattr(pb.os.path, 'exists', lambda p: True if str(p).endswith('.rm_gate_on') else real(p))


def test_subagent_ask_becomes_deny_and_main_session_still_asks(monkeypatch):
    import pretooluse_bash as pb
    _gate_on(monkeypatch, pb)
    asks, denies = [], []
    monkeypatch.setattr(pb._lib, 'emit_pretooluse_ask', asks.append)
    monkeypatch.setattr(pb._lib, 'emit_pretooluse_deny', denies.append)
    pb._ask_gates(f'rm -rf {REPO}/build', REPO, SID, in_subagent=True)
    assert denies and not asks and 'rm_scratch_gate' in denies[0]
    asks.clear(); denies.clear()
    pb._ask_gates(f'rm -rf {REPO}/build', REPO, SID, in_subagent=False)
    assert asks and not denies and 'rm_scratch_gate' in asks[0]


def test_load_failure_asks_and_is_logged(monkeypatch):
    import _lib
    import pretooluse_bash as pb
    _gate_on(monkeypatch, pb)
    monkeypatch.setitem(sys.modules, 'rm_scratch_gate', None)  # import raises ImportError
    captured = []
    monkeypatch.setattr(pb._lib, 'emit_pretooluse_ask', captured.append)
    pb._ask_gates('rm -rf /tmp/x', REPO)
    assert captured and 'failed to load' in captured[0]
    assert 'gate failed to load' in open(_lib.LOG_FILE).read()


def test_garbage_input_does_not_crash():
    for cmd in ('rm -rf "unterminated', 'rm -rf \x00', 'rm -rf ' + 'a/' * 5000, "rm -rf $'\\x2e'"):
        assert ask(cmd)


def _run(cmd, home, extra_env=None, **evx):
    ev = {'tool_name': 'Bash', 'tool_input': {'command': cmd}, 'cwd': REPO, 'session_id': SID, **evx}
    env = {**os.environ, 'HOME': str(home)}
    env.pop('CSA_DISABLE_HOOKS', None)
    env.update(extra_env or {})
    return subprocess.run([sys.executable, DISPATCHER], input=json.dumps(ev), capture_output=True, text=True,
                          env=env, timeout=60)


@pytest.fixture
def home_on(tmp_path):
    (tmp_path / '.claude').mkdir()
    (tmp_path / '.claude' / '.rm_gate_on').write_text('')
    return tmp_path


def test_gate_is_off_without_the_flag_file(tmp_path):
    for cmd in ('rm -rf ~/x', 'rm -rf $(pwd)/build', f'rm -rf {REPO}/build'):
        r = _run(cmd, tmp_path)
        assert r.returncode == 0
        assert 'rm_scratch_gate' not in r.stdout, cmd


def test_dispatcher_asks_and_allows_with_flag(home_on):
    r = _run(f'rm -rf {REPO}/build', home_on)
    assert r.returncode == 0
    out = json.loads(r.stdout)
    assert out['hookSpecificOutput']['permissionDecision'] == 'ask'
    assert 'rm_scratch_gate' in out['hookSpecificOutput']['permissionDecisionReason']
    assert 'rm_scratch_gate' not in _run(f'S={SCR}; rm -rf $S', home_on).stdout
    assert 'rm_scratch_gate' not in _run('rm file.txt', home_on).stdout


def test_agent_id_in_event_denies_through_the_dispatcher(home_on):
    r = _run(f'rm -rf {REPO}/build', home_on, agent_id='a1b2c3', agent_type='general-purpose')
    out = json.loads(r.stdout)
    assert out['hookSpecificOutput']['permissionDecision'] == 'deny'
    assert 'rm_scratch_gate' in out['hookSpecificOutput']['permissionDecisionReason']


def test_other_session_dir_asks_through_the_dispatcher(home_on):
    r = _run(f'rm -rf /private/tmp/claude-501/-proj/{OTHER}/scratchpad', home_on)
    assert 'rm_scratch_gate' in r.stdout


def test_disable_hooks_is_noop(home_on):
    assert _run('rm -rf ~/x', home_on, {'CSA_DISABLE_HOOKS': '1'}).stdout.strip() == ''


def test_chain_exception_does_not_skip_gate_9(monkeypatch, capsys):
    import pretooluse_bash as pb
    _gate_on(monkeypatch, pb)

    def boom(*a, **k):
        raise RuntimeError('earlier gate broke')

    monkeypatch.setattr(pb, 'resolve_block', boom)
    import io
    ev = {'tool_name': 'Bash', 'cwd': REPO, 'session_id': SID, 'tool_input': {'command': 'rm -rf /Users/x'}}
    monkeypatch.setattr(sys, 'stdin', io.StringIO(json.dumps(ev)))
    asks = []
    monkeypatch.setattr(pb._lib, 'emit_pretooluse_ask', asks.append)
    pb.main()
    assert asks and 'rm_scratch_gate' in asks[0]


def test_non_string_or_empty_agent_id_still_asks(home_on):
    for aid in ('', 7, None, ['x']):
        out = json.loads(_run(f'rm -rf {REPO}/build', home_on, agent_id=aid).stdout)
        assert out['hookSpecificOutput']['permissionDecision'] == 'ask', aid


def test_gate_off_subagent_rm_emits_nothing(tmp_path):
    r = _run(f'rm -rf {REPO}/build', tmp_path, agent_id='a1')
    assert r.stdout.strip() == ''


def test_gate_7_and_8_asks_become_denies_in_a_subagent(home_on):
    out = json.loads(_run('gh pr create --title x', home_on, agent_id='a1').stdout)
    assert out['hookSpecificOutput']['permissionDecision'] == 'deny'
    out = json.loads(_run('gh pr create --title x', home_on).stdout)
    assert out['hookSpecificOutput']['permissionDecision'] == 'ask'


def test_gate_8_subagent_deny(monkeypatch):
    import pretooluse_bash as pb
    import write_gate
    import write_gate_bash as wgb
    monkeypatch.setattr(write_gate, 'active', lambda: True)
    monkeypatch.setattr(wgb, 'find_gated_write', lambda c, w: 'governed path')
    asks, denies = [], []
    monkeypatch.setattr(pb._lib, 'emit_pretooluse_ask', asks.append)
    monkeypatch.setattr(pb._lib, 'emit_pretooluse_deny', denies.append)
    pb._ask_gates('echo x > CLAUDE.md', REPO, SID, in_subagent=True)
    assert denies and not asks
    pb._ask_gates('echo x > CLAUDE.md', REPO, SID, in_subagent=False)
    assert asks


def test_gate_7_and_9_share_one_message(monkeypatch):
    import pretooluse_bash as pb
    _gate_on(monkeypatch, pb)
    asks = []
    monkeypatch.setattr(pb._lib, 'emit_pretooluse_ask', asks.append)
    pb._ask_gates(f'gh pr create --title x; rm -rf {REPO}/build', REPO, SID)
    assert len(asks) == 1 and 'rm_scratch_gate' in asks[0] and ' Also: ' in asks[0]


def test_exactly_one_decision_object_when_finish_emit_prints_then_raises(monkeypatch, capsys):
    import io
    import pretooluse_bash as pb
    _gate_on(monkeypatch, pb)

    def deny_then_raise(*a, **k):
        pb._lib.emit_pretooluse_deny('earlier gate says no')
        raise RuntimeError('after printing')

    monkeypatch.setattr(pb, '_finish_emit', deny_then_raise)
    ev = {'tool_name': 'Bash', 'cwd': REPO, 'session_id': SID, 'tool_input': {'command': f'rm -rf {REPO}/build'}}
    monkeypatch.setattr(sys, 'stdin', io.StringIO(json.dumps(ev)))
    pb.main()
    lines = [ln for ln in capsys.readouterr().out.splitlines() if ln.strip()]
    assert len(lines) == 1
    assert json.loads(lines[0])['hookSpecificOutput']['permissionDecision'] == 'deny'


def test_lib_unarmed_emits_every_object_and_armed_emits_one(capsys):
    import _lib
    _lib.emit_pretooluse_deny('a')
    _lib.emit_pretooluse_deny('b')  # unarmed (every hook but the dispatcher): unchanged behaviour
    assert len([ln for ln in capsys.readouterr().out.splitlines() if ln.strip()]) == 2
    _lib.arm_single_decision()
    _lib.emit_pretooluse_deny('one')
    _lib.emit_pretooluse_ask('two')
    _lib.emit_pretooluse_deny('three')
    lines = [ln for ln in capsys.readouterr().out.splitlines() if ln.strip()]
    assert len(lines) == 1
    assert json.loads(lines[0])['systemMessage'] == 'one'  # first wins


def test_ask_gates_not_run_after_a_deny_was_printed(monkeypatch, capsys):
    import io
    import pretooluse_bash as pb
    _gate_on(monkeypatch, pb)
    calls = []

    def deny_then_raise(*a, **k):
        pb._lib.emit_pretooluse_deny('earlier gate says no')
        raise RuntimeError('after printing')

    monkeypatch.setattr(pb, '_finish_emit', deny_then_raise)
    monkeypatch.setattr(pb, '_ask_gates', lambda *a, **k: calls.append(1))
    ev = {'tool_name': 'Bash', 'cwd': REPO, 'session_id': SID, 'tool_input': {'command': f'rm -rf {REPO}/build'}}
    monkeypatch.setattr(sys, 'stdin', io.StringIO(json.dumps(ev)))
    pb.main()
    assert calls == []


def test_each_main_run_gets_its_own_decision(monkeypatch, capsys):
    import io
    import pretooluse_bash as pb
    _gate_on(monkeypatch, pb)
    real_finish = pb._finish_emit
    ev = {'tool_name': 'Bash', 'cwd': REPO, 'session_id': SID, 'tool_input': {'command': f'rm -rf {REPO}/build'}}

    def deny_then_raise(*a, **k):
        pb._lib.emit_pretooluse_deny('run one says no')
        raise RuntimeError('after printing')

    monkeypatch.setattr(pb, '_finish_emit', deny_then_raise)
    monkeypatch.setattr(sys, 'stdin', io.StringIO(json.dumps(ev)))
    pb.main()
    first = [ln for ln in capsys.readouterr().out.splitlines() if ln.strip()]
    monkeypatch.setattr(pb, '_finish_emit', real_finish)
    monkeypatch.setattr(sys, 'stdin', io.StringIO(json.dumps(ev)))
    pb.main()
    second = [ln for ln in capsys.readouterr().out.splitlines() if ln.strip()]
    assert [json.loads(x)['hookSpecificOutput']['permissionDecision'] for x in first] == ['deny']
    assert [json.loads(x)['hookSpecificOutput']['permissionDecision'] for x in second] == ['ask']
