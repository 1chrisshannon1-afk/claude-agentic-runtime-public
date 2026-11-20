"""Tests for outward_action_gate (plan P1.3): every outward shape asks; reads stay free; deny gates still win."""
import json
import os
import shlex
import subprocess
import sys
import tempfile

import pytest

HOOKS = os.path.join(os.path.dirname(__file__), '..')
sys.path.insert(0, HOOKS)
import outward_action_gate as oag  # noqa: E402

DISPATCHER = os.path.join(HOOKS, 'pretooluse_bash.py')

OUTWARD = [
    "caffeinate git push",  # #nnnn part c: launchers the shared unwrap did not read
    "setsid gh pr merge 5",
    "taskset -c 0 git push origin main",
    "chrt -f 10 git push",
    "script -q /dev/null git push",
    "unbuffer gh pr merge 5",
    "chrt --made-up 5 git push",  # an unknown launcher flag fails closed
    # one positive per pattern family
    'git push',
    'git push origin HEAD:refs/heads/x',
    'gh pr create --title t',
    'gh pr merge 12 --squash',
    'gh api -X POST repos/o/r/git/refs -f ref=refs/heads/x',
    'gh api -X PATCH repos/o/r/branches/main/protection',
    'gh api --method=PUT repos/o/r/pulls/3/merge',
    'gh api -XDELETE repos/o/r/git/refs/heads/x',
    'gh api repos/o/r/git/refs -f ref=refs/heads/x',
    "gh api graphql -f query='mutation { x }'",
    'gh release create v1',
    'gh workflow run ci.yml',
    'gh repo delete o/r --yes',
    'gcloud run deploy svc --image i',
    'gcloud run services update svc --memory 1Gi',
    'gcloud auth login',
    'gcloud auth activate-service-account --key-file k',
    'gcloud auth revoke',
    'gcloud auth application-default login',
    'gcloud config set project p',
    'firebase deploy --only hosting',
    'bq rm -f -t ds.t',
    # shapes the old prefix rules missed
    'git -C /repo push',
    'git -c user.name=x push',
    'cd /repo && git push',
    'FOO=1 git push',
    "bash -c 'git push'",
    'bash -lc "cd x && gh pr merge 5"',
    'sudo -E git push',
    'env -i git push',
    'ls | gh pr merge 3',
    'python3 /p/mk_release_pr.py --x',
    'bash scripts/deploy-fee-intake.sh',
    'gcloud --project=p run services update-traffic svc --to-latest',
    'gcloud run jobs deploy j --image i',
    "gh api -X PATCH 'repos/o/r/git/refs/heads/main?z=/comments/' -f sha=abc -F force=true",
    "gh api -X POST 'repos/o/r/merges?x=/issues/' -f base=main",
    'gh api -X DELETE repos/o/r/issues/5',
    'gh pr create --title help',
    'git push origin help',
    'for b in a b; do git push origin $b; done',
    'if true; then git push; fi',
    'while true; do git push; done',
    '{ git push; }',
    'true && { git push ; }',
    '! git push',
    'gh pr merge 5 --subject -h --squash',
    'gh pr create --title -h --body x',
    'gh api -X PATCH repos/o/r/issues/../pulls/3/merge',
    'gh api --method POST /repos/o/r/labels/../../git/refs',
    'gh api -X POST repos/o/r/issues/%2e%2e/pulls/3/merge',
    'gcloud builds submit --config=c.yaml',
    'gh repo create o/r',
    'gh secret set X',
    'gh workflow disable ci.yml',
    'eval "git push"',
    'echo origin | xargs git push',
    "python3 -c \"import subprocess; subprocess.run(['git','push'])\"",
    # git branch changes (2026-10-22: replaces the blanket `Bash(git branch:*)` ask rule)
    'git branch feature-x',
    'git branch feature-x origin/main',
    'git -C /repo branch feature-x',
    'git branch -m old new',
    'git branch -M new',
    'git branch --move old new',
    'git branch -c a b',
    'git branch -f main HEAD~1',
    'git branch --force main HEAD~1',
    'git branch -u origin/main',
    'git branch --set-upstream-to=origin/main',
    'git branch --unset-upstream',
    'git branch -t x origin/x',
    'git branch -vf main HEAD~1',
    'git branch -D x',
    'git branch --list -m old new',
    'cd /repo && git branch feature-x',
    # abbreviated long options git accepts (code-reviewer 2026-10-22, each verified against real git)
    'git branch --set-upstream-t=up',
    'git branch --unset-up',
    'git branch -a --cop main zz2',
    'git branch -r --del origin/x',
    'git branch --edit-desc',
    'git branch -rd origin/y',
    # #nnnn: the deletes the settings ask rules covered, canonical and prefix-evading
    'git filter-branch --tree-filter x HEAD',
    'git -C d filter-branch --force',
    'gh issue delete 5 --yes',
    'gcloud run services delete svc --region r',
    'gcloud run revisions delete rev',
    'gcloud run jobs delete j',
    'gcloud projects delete p',
    'cd x && gcloud -q secrets delete s',
    'gcloud secrets versions destroy 3 --secret s',
    'firebase firestore:delete /c --recursive',
    "bash -c 'firebase firestore:delete /c --recursive'",
    # unbalanced quoting falls back to the regex
    'git filter-branch "x',
    'gh issue delete 5 "x',
    'gcloud secrets delete "s',
    'gcloud secrets versions destroy "3',
    'firebase firestore:delete "/c',
    # #nnnn follow-up: flags and values before or between command words, and value-taking wrappers
    'gh issue -R o/r delete 5',
    'gh -R o/r issue delete 5',
    'gh --repo o/r pr merge 3',
    'gh pr --repo=o/r merge 3',
    'gh -R o/r api -X DELETE repos/o/r/issues/5',
    'gcloud run --project p services delete svc',
    'gcloud run --region r deploy svc --image i',
    'gcloud -q run --project p services delete svc',
    'gcloud secrets --project p versions destroy 3 --secret s',
    'gcloud auth --verbosity debug login',
    'timeout 60 gcloud secrets delete s',
    'timeout -s KILL 5m git push',
    'nice -n 5 gcloud projects delete p',
    'sudo -u ci git push',
    'sudo -u ci -E gh pr merge 3',
    'env -u HOME git push',
    'stdbuf -oL git push',
    'npx firebase-tools firestore:delete /c --recursive',
    'npx -y firebase-tools deploy --only hosting',
    'firebase firestore:databases:delete db',
    # trust-architect round 1: a gh value flag before the group, stdbuf values, npx pkg@version, bundled sudo
    # flags, command-string flags, and the unbalanced-quote fallback for the new shapes
    'gh -X POST api repos/o/r/pulls',
    'gh --method POST api repos/o/r/pulls',
    'gh -f title=x api repos/o/r/pulls',
    'gh --title t pr create',
    'gh -R o/r --title t pr create',
    'stdbuf -o L git push',
    'stdbuf -e 0 -o L gh pr merge 1',
    'npx firebase-tools@latest deploy',
    'npx -y firebase-tools@latest deploy',
    'npx firebase-tools@13 firestore:delete /c',
    'bunx firebase-tools@latest deploy',
    'sudo -iu ci git push',
    'sudo -Eu ci gh pr merge 1',
    'sudo -R /r git push',
    'time -o f git push',
    "npx -c 'git push'",
    "npx --call 'cd x && git push'",
    "env -S 'git push'",
    'env --split-string=git push',
    'gh -R o/r issue delete "5',
    'gh -R o/r pr merge "3',
    'firebase firestore:databases:delete "db',
    'gcloud --project p run deploy "svc',
    # round 2: a short flag with its value attached is read the way getopt does
    'sudo -uroot git push',
    'sudo -ugit git push',
    'sudo -uubuntu gh pr merge 1',
    'sudo -ggit git push',
    'time -oinfo git push',
    "env -iS 'git push'",
    "env -vS 'git push'",
    "env -S'git push'",
    # #nnnn: the shared _lib unwrap skips xargs option values, a shell's value flags, sudo long prefixes
    'echo 5 | xargs -n 1 gh issue delete',
    'echo x | xargs -I {} git push origin {}',
    "bash -o pipefail -c 'git push'",
    "sh -e -c 'gh pr merge 1'",
    'sudo --us ci git push',
    'exec -a x git push',
    'sudo --login git push',
    'echo x | xargs --max-lines git push',
    'eval -- git push',
    'coproc git push',
    # #nnnn: `coproc NAME <compound command>`: NAME names the coprocess, it is not the program.
    'coproc NAME { git push; }',  # red@HEAD
    'coproc NAME { cd /r && git push origin main; }',  # guard: `&&` starts a fresh segment
    'coproc NAME { gh pr merge 1; }',  # red@HEAD
    'coproc NAME if git push; then :; fi',  # red@HEAD
    'coproc NAME while git push; do :; done',  # red@HEAD
    'coproc NAME ( git push )',  # guard: the splitter already cuts at `(`
    'coproc { git push; }',  # guard
    'env ' * 9 + 'git push',
    # #nnnn: a gh api flag VALUE is never the endpoint, the graphql marker or the method. Each row is tagged
    # `red@HEAD` (find_outward returned None before the fix) or `guard` (already asked; pinned so it stays asking).
    'gh api -H repos/o/r/issues repos/o/r/git/refs -f ref=x',  # red@HEAD: header value read as the routine endpoint
    'gh -H repos/o/r/issues api repos/o/r/git/refs -f ref=x',  # red@HEAD: same, flag before `api`
    'gh api -H graphql repos/o/r/git/refs -f ref=x',  # red@HEAD: header value read as the graphql marker
    'gh api repos/o/r/git/refs -f ref=x -H -XGET',  # red@HEAD: header text `-XGET` read as an explicit GET
    "gh api -H 'Accept: x' -X POST repos/o/r/git/refs -f ref=x",  # guard
    'gh api -iXPOST repos/o/r/git/refs',  # red@HEAD: bundled boolean + attached method
    'gh api -iX POST repos/o/r/git/refs',  # red@HEAD: bundled boolean + method as the next word
    'gh api -if ref=x repos/o/r/git/refs',  # red@HEAD: bundled boolean + implied POST
    'gh api -iFref=x repos/o/r/git/refs',  # red@HEAD: bundled boolean + attached field
    'gh api --raw-field=ref=x repos/o/r/git/refs',  # red@HEAD: long field with `=`
    'gh api --field=ref=x repos/o/r/git/refs',  # red@HEAD
    'gh api --input=b.json repos/o/r/git/refs',  # red@HEAD
    'gh api -X=POST repos/o/r/git/refs',  # guard: pflag reads `-X=POST` as the value POST
    'gh api -iX=POST repos/o/r/git/refs',  # red@HEAD
    'gh api -XPOST -XGET repos/o/r/git/refs',  # guard: any mutating -X asks (gh itself would use the last)
    'gh api -H "Accept: x" -XDELETE repos/o/r/issues/5',  # guard: DELETE is never routine
    'gh api repos/o/r/issues -f title=t repos/o/r/git/refs',  # red@HEAD: a second endpoint must not ride on a routine first
    'gh -R o/r api -X POST repos/o/r/git/refs',  # guard
    'gh api -X "$M" repos/o/r/git/refs',  # red@HEAD: a method this gate cannot read asks
    'gh api -X OPTIONSX repos/o/r/git/refs',  # red@HEAD: an unrecognised method asks
    'gh api --frobnicate repos/o/r/git/refs',  # red@HEAD: an unknown flag fails closed
    'gh api repos/o/r/git/refs -H',  # red@HEAD: a value flag with no value fails closed
    'gh api repos/o/r/issues -f title=t -X "$M"',  # red@HEAD: the routine-issues exemption needs a method it can read
    # #nnnn R1: a GraphQL body this gate cannot read asks (a variable `$name` in a query text does not)
    'gh api graphql -F query=@q.graphql',  # red@HEAD
    'gh api graphql -f query=@-',  # red@HEAD
    'gh api graphql --input q.json',  # red@HEAD
    'gh api graphql --input=q.json',  # red@HEAD
    'gh api graphql -f query=$(cat q.graphql)',  # red@HEAD: the substitution splits off, leaving `query=`
    'gh api graphql -f query="$(cat q.graphql)"',  # red@HEAD
    'gh api graphql -f query=`cat q.graphql`',  # red@HEAD
    'gh api graphql -f query="$Q"',  # red@HEAD: the whole document comes from a shell variable
    'gh api graphql -f query="mut$(echo ation) { x }"',  # red@HEAD: a substitution inside the text
]

READS = [
    'git status',
    'git push --help',
    'git log --oneline',
    'gh pr view 3',
    'gh pr list',
    'gh api repos/o/r/pulls',
    'gh api -X GET repos/o/r -f a=b',
    "gh api graphql -f query='query { viewer { login } }'",
    'gh issue close 5',
    'gh api -X POST repos/o/r/issues -f title=x',
    'gh api -X PATCH repos/o/r/issues/5 -f state=closed',
    'gh api repos/o/r/issues/5/comments -f body=x',
    'bash .claude/scripts/safe_commit.sh -m x',
    'bash .claude/scripts/lane.sh open 5',
    'git commit -m "mention git push"',
    'grep "git push" notes.md',
    'python3 -c "print(1)"',
    'gh release list',
    'gcloud auth print-access-token',
    'gcloud auth list',
    'gcloud run services list',
    'bq ls',
    'bq query "select 1"',
    "echo 'git push'",
    'ls -la',
    'coproc NAME { echo git push; }',  # #nnnn guard: text only
    'firebase projects:list',
    # git branch listing / inspection stays free
    'git branch',
    'git branch --show-current',
    'git branch -a',
    'git branch -r',
    'git branch -vv',
    'git branch --list',
    "git branch --list 'work/*'",
    'git branch -l work/2026',
    'git branch --contains abc123',
    'git branch --merged main',
    'git branch --no-merged origin/main',
    'git branch --points-at HEAD',
    "git branch --format='%(refname:short)' --sort=-committerdate",
    'git branch --sort -committerdate',
    'git -C /repo branch --show-current',
    'git branch --help',
    'gcloud secrets list',
    'gcloud run services describe svc',
    'gh issue view 5',
    'firebase firestore:indexes',
    'git filter-branch --help',
    # the gap-tolerant matching stays scoped to flag values and the command words
    'gh issue -R o/r view 5',
    'gh -R o/r pr list',
    'gh pr view merge',
    'gcloud run services list --filter delete',
    'gcloud run --project p services describe svc',
    'timeout 60 git status',
    'sudo -u ci git log',
    'nice -n 5 gcloud secrets list',
    'npx firebase-tools projects:list',
    'stdbuf -o L git status',
    'sudo -uroot git status',
    'sudo --us ci git log',
    # #nnnn: flag values are consumed, so these stay free. `red@HEAD` rows asked before the fix (an over-ask the
    # parser removes); `guard` rows were already free and must stay so.
    "gh api -H 'Accept: application/vnd.github+json' repos/o/r/issues -f title=t",  # red@HEAD: routine issue POST
    "gh api repos/o/r/pulls -H 'X-Foo: bar'",  # guard
    "gh api -X GET -H 'Accept: x' repos/o/r/pulls",  # guard
    "gh api -X GET -H 'Accept: x' repos/o/r/git/refs",  # guard (G2): explicit GET with a header stays free
    "gh api -iX GET repos/o/r/git/refs -f a=b",  # red@HEAD: bundled -iX GET is an explicit GET
    "gh api -iXGET repos/o/r/git/refs -f a=b",  # red@HEAD
    "gh api -XGET repos/o/r/git/refs -f a=b",  # guard
    "gh api --method=GET repos/o/r/git/refs -F a=b",  # guard
    "gh api -X HEAD repos/o/r/pulls",  # guard
    "gh -R o/r api repos/o/r/issues -f title=x",  # red@HEAD: -R's value is not the endpoint
    "gh api -H 'Accept: x' -X PATCH repos/o/r/issues/5 -f state=closed",  # red@HEAD: routine PATCH with a header
    "gh api graphql -f query='query($owner:String!){ viewer { login } }'",  # guard: `$` in a query is a GraphQL variable
    "gh api graphql -f query='query { viewer { login } }' --jq .data",  # guard
    'gh api --paginate repos/o/r/pulls',  # guard
    'gh api repos/o/r/pulls --paginate --slurp',  # guard
    'gh api -i repos/o/r/pulls',  # guard
    'gh api --cache 1h --hostname github.com repos/o/r/pulls',  # guard
    "gh api repos/o/r/pulls --jq '.[].number'",  # guard
    "gh api -q '.[].title' repos/o/r/pulls",  # guard
    'gh api repos/o/r/issues?state=open',  # guard
]


@pytest.mark.parametrize('cmd', OUTWARD)
def test_outward_shapes_ask(cmd):
    assert oag.find_outward(cmd), cmd


# CAR-22 (plan 5b, flipped tests): rows that were READS and now ask under the protected-target check, each with the
# rule that asks (D-127: the same command, moved to the list its new verdict belongs to). Over-asks are named.
PT_ASKS = [
    ('bash -c "echo hi"', 'A-2'),
    ("bash -o pipefail -c 'git status'", 'A-2'),
    ('coproc NAME git push', 'E-9, an over-ask: NAME is the program, its arguments name git and push'),
    ('sudo -iu ci git log', 'D-6: sudo -i changes the directory and runs a login shell'),
    ("npx -c 'git status'", 'A-8'),
    ("env -S 'git log'", 'A-8'),
    ("env -iS 'git log'", 'A-8'),
    ('echo x | xargs -n 1 git log', 'A-1'),
    ('gh -X GET api repos/o/r/pulls', 'I-1, an over-ask'),
    ('gh --title delete issue view 5', 'I-1, an over-ask'),
    ('eval eval eval eval eval git log', 'A-1'),
    ('eval "echo \\$HOME \\`date\\`"', 'A-1'),
    ('bash -c "echo \\${x}"', 'A-2'),
    ('npx firebase-tools@latest projects:list', 'D-7 (G5), an over-ask: the `@` makes the program word non-literal'),
    ('ls *(om[1,3])', 'B-2 + D-7, an over-ask: the zsh qualifier list is read as a program word the shell builds'),
]

# CAR-22 (coordinator ruling on C2's diff): the two over-asks above were READS before; each asks for the
# shell-built-word rule, and the qualifier row is NOT the code-qualifier ask (plan 5b :570 called :600-614
# unchanged; that claim was wrong for `ls *(om[1,3])`).
PT_NONLIT_OVERASKS = ['npx firebase-tools@latest projects:list', 'ls *(om[1,3])']


@pytest.mark.parametrize('cmd,rule', PT_ASKS, ids=[r[0] for r in PT_ASKS])
def test_protected_target_check_asks_on_these_shapes(cmd, rule):
    reason = oag.find_outward(cmd)
    assert reason and oag.is_protected_target_reason(reason), (cmd, rule, reason)


@pytest.mark.parametrize('cmd', PT_NONLIT_OVERASKS)
def test_the_former_reads_over_ask_as_a_shell_built_word(cmd):
    reason = oag.find_outward(cmd)
    assert reason == oag.PT_PREFIX + oag.R_NONLIT, (cmd, reason)
    assert reason != oag._lib.CODE_QUALIFIER_TEXT, cmd


@pytest.mark.parametrize('form', ['2>&1', '>&2', '<&3', '&>/dev/null', '>&-'])
@pytest.mark.parametrize(
    'shape', ['{f} git push origin main', 'git {f} push origin main', '{f} gh pr merge 5', '{f} gh pr create']
)
def test_a_redirect_ampersand_does_not_hide_an_outward_action(form, shape):
    """#nnnn part a, round 8, B3: the shared splitter read the `&` of `2>&1` as a background operator, so the
    outward verb behind a leading redirect (or after one between `git` and its subcommand) was never asked about."""
    cmd = shape.format(f=form)
    assert oag.find_outward(cmd), cmd


@pytest.mark.parametrize('cmd', READS)
def test_read_shapes_are_free(cmd):
    assert oag.find_outward(cmd) is None, cmd


def _gh_api(argv):
    """Parse `gh api <argv>` the way _gh_api_is_mutating receives it: ['gh', 'api', ...]."""
    return oag._gh_api_parse(['gh', 'api'] + argv)


# #nnnn: the parser consumes flag values (pflag semantics), so a value is never read as the endpoint, the
# graphql marker or the method. Each row: argv after `gh api` -> (positionals, explicit methods, has_body).
GH_API_PARSE = [
    (['repos/o/r/pulls'], ['repos/o/r/pulls'], [], False),
    (['-H', 'repos/o/r/issues', 'repos/o/r/git/refs'], ['repos/o/r/git/refs'], [], False),
    (['-H', 'graphql', 'repos/o/r/git/refs'], ['repos/o/r/git/refs'], [], False),
    # a value flag takes the next word even when it starts with a dash
    (['repos/o/r/git/refs', '-H', '-XGET'], ['repos/o/r/git/refs'], [], False),
    (['-H', '--', 'repos/o/r/git/refs'], ['repos/o/r/git/refs'], [], False),
    (['-X', '-f', 'repos/o/r/git/refs'], ['repos/o/r/git/refs'], ['-F'], False),  # the "method" is the text `-f`
    # method spellings
    (['-X', 'post', 'e'], ['e'], ['POST'], False),
    (['-XPOST', 'e'], ['e'], ['POST'], False),
    (['-X=POST', 'e'], ['e'], ['POST'], False),
    (['--method', 'PATCH', 'e'], ['e'], ['PATCH'], False),
    (['--method=PUT', 'e'], ['e'], ['PUT'], False),
    (['-XPOST', '-XGET', 'e'], ['e'], ['POST', 'GET'], False),
    # bundled short flags: booleans, then the first value flag takes the rest of the bundle or the next word
    (['-iXPOST', 'e'], ['e'], ['POST'], False),
    (['-iX', 'POST', 'e'], ['e'], ['POST'], False),
    (['-iX=POST', 'e'], ['e'], ['POST'], False),
    (['-iX', '-f', 'e'], ['e'], ['-F'], False),
    (['-if', 'ref=x', 'e'], ['e'], [], True),
    (['-iFref=x', 'e'], ['e'], [], True),
    (['-if=ref=x', 'e'], ['e'], [], True),
    (['-ih', 'e'], ['e'], [], False),
    # body fields in every spelling
    (['-f', 'a=b', 'e'], ['e'], [], True),
    (['-F', 'a=b', 'e'], ['e'], [], True),
    (['-fa=b', 'e'], ['e'], [], True),
    (['--raw-field', 'a=b', 'e'], ['e'], [], True),
    (['--raw-field=a=b', 'e'], ['e'], [], True),
    (['--field', 'a=b', 'e'], ['e'], [], True),
    (['--field=a=b', 'e'], ['e'], [], True),
    (['--input', 'b.json', 'e'], ['e'], [], True),
    (['--input=b.json', 'e'], ['e'], [], True),
    # a header or jq value that merely looks like a body flag is not a body
    (['-H', '-f', 'e'], ['e'], [], False),
    (['--jq', '-F', 'e'], ['e'], [], False),
    # values that never become positionals
    (['-q', '.[].n', '-t', 'tpl', '-p', 'x', '--hostname', 'h', '--cache', '1h', 'e'], ['e'], [], False),
    (['--jq=.x', '--template=t', '--preview=p', '--hostname=h', '--cache=1h', 'e'], ['e'], [], False),
    (['-R', 'o/r', 'e'], ['e'], [], False),
    (['--repo', 'o/r', 'e'], ['e'], [], False),
    # booleans consume nothing
    (['-i', '--include', '--paginate', '--silent', '--verbose', '--slurp', 'e'], ['e'], [], False),
    (['--paginate=false', 'e'], ['e'], [], False),
    # `--` ends the flags; a lone `-` is a word
    (['--', '-f', 'a=b'], ['-f', 'a=b'], [], False),
    (['-', 'e'], ['-', 'e'], [], False),
]


@pytest.mark.parametrize('argv,positionals,methods,has_body', GH_API_PARSE)
def test_gh_api_parse_consumes_flag_values(argv, positionals, methods, has_body):
    p = _gh_api(argv)
    assert p.ok, argv
    assert list(p.positionals) == positionals, argv
    assert list(p.methods) == methods, argv
    assert p.has_body is has_body, argv


@pytest.mark.parametrize('argv', [
    ['--frobnicate', 'e'],  # unknown long flag
    ['-Z', 'e'],  # unknown short flag
    ['-iZ', 'e'],  # unknown flag inside a bundle
    ['e', '-H'],  # value flag at the end with no value
    ['e', '-iX'],
    ['e', '--method'],
    ['e', '--input'],
])
def test_gh_api_parse_fails_closed_on_what_it_cannot_read(argv):
    assert not _gh_api(argv).ok, argv


@pytest.mark.parametrize('argv,method', [
    (['e'], 'GET'),
    (['-f', 'a=b', 'e'], 'POST'),
    (['--input', 'b', 'e'], 'POST'),
    (['-XPATCH', '-f', 'a=b', 'e'], 'PATCH'),
    (['-X', 'GET', '-f', 'a=b', 'e'], 'GET'),
    (['-H', '-XPOST', 'e'], 'GET'),  # the header's text is not a method
    (['-XPOST', '-XGET', 'e'], 'GET'),  # pflag: the last -X wins
])
def test_gh_api_parse_effective_method(argv, method):
    assert _gh_api(argv).method == method, argv


@pytest.mark.parametrize('argv,expected', [
    (['graphql'], True),
    (['/graphql'], True),
    (['graphql?x=1'], True),
    (['api/graphql'], True),
    (['-H', 'graphql', 'repos/o/r/pulls'], False),  # a header value is not the endpoint
    (['repos/o/r/pulls', 'graphql'], False),  # only the first positional is the endpoint
    (['repos/o/r/graphqlx'], False),
    ([], False),
])
def test_gh_api_parse_graphql_marker_is_the_endpoint_only(argv, expected):
    assert _gh_api(argv).is_graphql is expected, argv


def _emulate_nest(inner, depth=5):
    # five nested `emulate zsh -c` bodies: Table A does not read emulate, and B-1 does not trigger on firebase
    for _ in range(depth):
        inner = "emulate zsh -c " + shlex.quote(inner)
    return inner


def test_nesting_past_the_depth_limit_asks_on_an_outward_verb():
    # #nnnn review r1: too deep to unwrap must not fail open. CAR-22: the `eval` chain now asks earlier, under A-1
    # (R-T1); the depth limit keeps its own row on a nesting the protected-target check does not read.
    assert oag.find_outward('eval eval eval eval eval git push') == oag.PT_PREFIX + oag.R_T1
    assert oag.find_outward(_emulate_nest('firebase deploy')) == 'outward command nested past the unwrap depth limit'


def test_nesting_past_the_depth_limit_stays_free_for_a_read():
    # CAR-22: the `eval` chain moved to PT_ASKS (A-1); the "free" claim is kept on the same five-deep nesting.
    assert oag.find_outward(_emulate_nest('firebase projects:list')) is None


def _dispatch(cmd, env=None, cwd=None, agent_id=None, gh_base=None, full=False):
    # Hermetic: a throwaway HOME (so the operator's ~/.claude markers and log are never read or written), no
    # inherited CSA_* switch, and enforcement pinned on so the deny-wins row does not depend on ~/.claude/.enforce.
    # CAR-22: a stub gh goes first on PATH (plan 6d, 6e), printing `gh_base` for a base read or exiting 1, so the
    # merge check never runs the real gh. `cwd` is the event's cwd (default: the throwaway HOME); `agent_id` makes it
    # a subagent event.
    with tempfile.TemporaryDirectory(prefix='oag_home_') as home:
        os.makedirs(os.path.join(home, '.claude'))
        stub = os.path.join(home, 'bin')
        os.makedirs(stub)
        with open(os.path.join(stub, 'gh'), 'w') as f:
            f.write('#!/bin/sh\n' + (f'echo {shlex.quote(gh_base)}\n' if gh_base else 'exit 1\n'))
        os.chmod(os.path.join(stub, 'gh'), 0o755)
        payload = {'tool_name': 'Bash', 'tool_input': {'command': cmd}, 'cwd': cwd or home, 'session_id': 't'}
        if agent_id:
            payload['agent_id'] = agent_id
        e = {k: v for k, v in os.environ.items() if not k.startswith('CSA_')}
        e.update({'HOME': home, 'CSA_ENFORCE': '1', 'PATH': stub + os.pathsep + os.environ.get('PATH', '')})
        e.update(env or {})
        r = subprocess.run([sys.executable, DISPATCHER], input=json.dumps(payload), capture_output=True, text=True,
                           env=e)
    out = json.loads(r.stdout)['hookSpecificOutput'] if r.stdout.strip() else None
    if full:
        return out
    return out['permissionDecision'] if out else None


def test_dispatcher_asks_for_push_and_is_silent_for_reads():
    assert _dispatch('git push origin HEAD') == 'ask'
    assert _dispatch('cd /tmp && gh pr merge 4') == 'ask'
    assert _dispatch('ls -la') is None
    assert _dispatch('git branch feature-x') == 'ask'
    assert _dispatch('git branch --show-current') is None


def _lane_repo(tmp_path):
    # a repo on a working branch with a local bare origin that holds main and feat/x
    def g(*a, cwd):
        subprocess.run(['git', *a], cwd=cwd, check=True, capture_output=True,
                       env=dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM='1'))
    origin, repo = str(tmp_path / 'origin.git'), str(tmp_path / 'repo')
    g('init', '-q', '--bare', origin, cwd=str(tmp_path))
    g('init', '-q', '-b', 'main', repo, cwd=str(tmp_path))
    g('-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '--allow-empty', '-m', 'x', cwd=repo)
    g('remote', 'add', 'origin', origin, cwd=repo)
    g('checkout', '-q', '-b', 'feat/x', cwd=repo)
    return repo


@pytest.mark.parametrize('cmd,gh_base', [
    ('git push origin main', None),
    ('gh pr create --base main --title t --body b', None),
    ('gh pr merge 5', 'main'),
])
def test_dispatcher_asks_in_main_and_denies_in_a_subagent_for_a_protected_target(tmp_path, cmd, gh_base):
    # CAR-22 C2: a push, PR open or merge into a protected branch asks in the main session and is denied in a subagent.
    repo = _lane_repo(tmp_path)
    main = _dispatch(cmd, cwd=repo, gh_base=gh_base, full=True)
    assert main['permissionDecision'] == 'ask', cmd
    assert 'protected' in main['permissionDecisionReason'], main
    sub = _dispatch(cmd, cwd=repo, gh_base=gh_base, agent_id='a1', full=True)
    assert sub['permissionDecision'] == 'deny', cmd
    assert 'subagent' in sub['permissionDecisionReason'], sub


@pytest.mark.parametrize('cmd,gh_base', [
    ('git push origin feat/x', None),
    ('git push -u origin HEAD', None),
    ('gh pr create --base feat/base --head feat/x --title t --body b', None),
    ('gh pr merge 5', 'work/2026-07-13'),
])
def test_dispatcher_is_silent_for_a_working_branch_target(tmp_path, cmd, gh_base):
    # CAR-22 C2: the same verbs into a working branch raise no prompt, in the main session and in a subagent.
    repo = _lane_repo(tmp_path)
    assert _dispatch(cmd, cwd=repo, gh_base=gh_base) is None, cmd
    assert _dispatch(cmd, cwd=repo, gh_base=gh_base, agent_id='a1') is None, cmd


def test_dispatcher_merge_asks_when_the_base_read_fails(tmp_path):
    # the stub gh exits 1: the base is unknown, so the merge asks (and is denied in a subagent)
    repo = _lane_repo(tmp_path)
    assert _dispatch('gh pr merge 5', cwd=repo) == 'ask'
    assert _dispatch('gh pr merge 5', cwd=repo, agent_id='a1') == 'deny'


# CAR-22 (coordinator ruling 2026-11-04 on plan 5b :143): G0 skips a comment as the shell does. Outside quotes and a
# heredoc body, a `#` that begins a word starts a comment to the end of the line, and its text is neither a program word
# nor an argument; an apostrophe in it opens no quote.
COMMENT_SILENT = [
    '# check status\ngit status',
    '# run tests\npython3 -m pytest hooks/tests/test_lib.py -q',
    'for f in a b; do # loop\n echo $f\ndone',
    "# it's the base\ngit diff --stat",
    '# push the branch\ngit push origin feat/x',
]


@pytest.mark.parametrize('cmd', COMMENT_SILENT)
def test_a_comment_is_skipped_so_ordinary_work_raises_no_prompt(tmp_path, cmd):
    repo = _lane_repo(tmp_path)
    assert oag.find_outward(cmd, repo, cwd_trusted=True) is None, cmd
    if "it's" in cmd:
        # gate 1's own false deny on an apostrophe comment before a git segment, pinned as a strict xfail in
        # test_comment_readings.KNOWN_LIVE_FALSE_DENIES and unchanged by CAR-22: gate 7 adds nothing to it
        for agent_id in (None, 'a1'):
            out = _dispatch(cmd, cwd=repo, agent_id=agent_id, full=True)
            assert out['permissionDecisionReason'].startswith('block_branch_ops:'), out
        return
    assert _dispatch(cmd, cwd=repo) is None, cmd
    assert _dispatch(cmd, cwd=repo, agent_id='a1') is None, cmd


@pytest.mark.parametrize('cmd', ['# x\ngit push origin main', 'git push origin main # done'])
def test_a_comment_beside_a_protected_push_leaves_the_push_ask_unchanged(tmp_path, cmd):
    repo = _lane_repo(tmp_path)
    plain = _dispatch('git push origin main', cwd=repo, full=True)
    main = _dispatch(cmd, cwd=repo, full=True)
    assert main == plain and main['permissionDecision'] == 'ask', main
    assert _dispatch(cmd, cwd=repo, agent_id='a1') == 'deny', cmd


# A `#` the shell does not read as a comment start must not hide what follows it: inside a word, inside `${...}`, after
# an escaped blank, after `(` (a zsh glob flag) and, inside backticks, only up to the closing backtick.
COMMENT_LOOKALIKES = [
    'echo a#b; git push origin main',
    'echo ${x:-a #b}; git push origin main',
    'echo x \\ #; git push origin main',
    'ls (#i)*.txt; git push origin main',
    'echo `# c` ; git push origin main',
    'echo `true # c` ; git push origin main',
]


@pytest.mark.parametrize('cmd', COMMENT_LOOKALIKES)
def test_a_hash_that_starts_no_comment_hides_nothing(tmp_path, cmd):
    repo = _lane_repo(tmp_path)
    assert oag.find_outward(cmd, repo, cwd_trusted=True) is not None, cmd


def test_deny_gate_still_wins_over_ask():
    # A state-verb deny must not be downgraded to an ask by a later outward match in the same command.
    assert _dispatch('git checkout main && git push') == 'deny'


def test_ask_is_recoverable_via_kill_switch():
    # The pairing required by the contract: ask can be bypassed only by the gate's own env switch.
    assert _dispatch('gh release create v1', env={'CSA_NO_OUTWARD_ASK': '1'}) is None
    # CAR-22: a protected-target ask is not suppressible (revision 4, Components 2).
    assert _dispatch('git push', env={'CSA_NO_OUTWARD_ASK': '1'}) == 'ask'


@pytest.mark.parametrize(
    'cmd',
    [
        '{ true } always { git push origin main }',
        '{ true; } always { git push origin main; }',
        '{ true } always { gh pr merge 5 }',
        '{ git push origin main } always { true }',
        '{ true } always { { gh pr create } }',
    ],
)
def test_an_outward_action_inside_an_always_block_asks(cmd):
    """#nnnn part a, round 6, B2: the second block of `{ try } always { cleanup }` was never a command position."""
    assert oag.find_outward(cmd), cmd


@pytest.mark.parametrize(
    'cmd',
    [
        "echo $'\\'' && git push origin main && echo \\'",
        "echo $'\\'' && gh pr merge 1 && echo \\'",
        "echo $'a; b' && git push origin main",
        "echo $'\\'' && git push origin main",
        "trap $'\\x63d T #\\'' DEBUG; echo \\'; git push origin main",
    ],
)
def test_an_outward_action_after_an_ansi_c_string_asks(cmd):
    r"""#nnnn part a, round 8, B1: `$'\''` (ANSI-C quoting) was read as an open single quote, hiding the rest."""
    assert oag.find_outward(cmd), cmd


@pytest.mark.parametrize('cmd', ["echo $'git push origin main'", "echo $'\\'' && git status && echo \\'"])
def test_text_inside_an_ansi_c_string_and_a_read_after_one_stay_free(cmd):
    assert not oag.find_outward(cmd), cmd


@pytest.mark.parametrize('cmd', ['{ true } always { git status }', '{ true } always { git log }'])
def test_a_read_inside_an_always_block_stays_free(cmd):
    assert not oag.find_outward(cmd), cmd



@pytest.mark.parametrize(
    'cmd',
    [
        '2>/dev/null $(echo cd T) && git push origin main',
        'x= $(echo cd T) && git push origin main',
        "''$(echo cd T) && gh pr merge 5",
        'repeat 1 $(echo cd T) && git push origin main',
        'case x in (x) $(echo cd T);; esac && git push origin main',
        "trap 'alias git=true; git push origin main' EXIT",
        "trap 'functions[git]=true; gh pr merge 5' EXIT",
    ],
)
def test_an_outward_action_behind_a_substitution_prefix_or_an_opaque_trap_body_asks(cmd):
    """#nnnn part a, round 7, B1 and B2: the commit-directory walk reads these shapes as unresolved now; the outward
    gate never depended on the directory, and a push or a merge behind them (or in a trap body that holds an alias or a
    write to the function table) must still ask."""
    assert oag.find_outward(cmd), cmd


@pytest.mark.parametrize(
    'cmd,reason',
    [
        ('2>/dev/null $(echo cd T) && git status', 'R_NONLIT'),
        ('x= $(echo cd T) && git log', 'R_NONLIT'),
        ("trap 'alias git=true; git status' EXIT", 'R_OTHER'),
    ],
)
def test_a_read_behind_a_substitution_prefix_or_an_opaque_trap_body_asks(cmd, reason):
    # CAR-22 (plan 5b): these were free; the protected-target check now asks: D-7 (the program word is a
    # substitution) for the first two, E-9 (the trap body names git) for the third.
    assert oag.find_outward(cmd) == oag.PT_PREFIX + getattr(oag, reason), cmd


@pytest.mark.parametrize(
    'cmd',
    [
        ": *(e:'git stash':)",
        ": *(e:'git checkout main':)",
        ": *(e:'git push origin main':)",
        ": *(e:'git add -A':)",
        ": *(e:'gh pr merge 1':)",
        ': *(e{git stash})',
        ": *(e'git stash')",
        ': a.py(e:"gh pr merge 1":) && true',
        "echo hi; : *(e:'git push':)",
    ],
)
def test_a_git_or_gh_verb_inside_a_code_running_glob_qualifier_asks(cmd):
    """#nnnn part a, round 8, B1: `(e:code:)`, `(e{code})` and `(e'code')` run their code in the current shell while
    the filename is generated and the splitter cuts at the `(`, so a push or a merge in one was invisible (find_outward
    answered None, ALLOWED end to end). The command is now asked as a whole, naming the class."""
    assert oag.find_outward(cmd) == oag._lib.CODE_QUALIFIER_TEXT, cmd


@pytest.mark.parametrize(
    'cmd',
    [
        'ls *(.)',
        'git status; ls *(.N)',
        "echo '*(e:git push:)'",
        'echo "*(e:gh pr merge 1:)"',
        "git commit -m 'x *(e:git push:)' -- a.py",
        "cat <<'EOF'\n*(e:git push:)\nEOF",
        "git commit -m 'set -o globsubst; x=$y' -- a.py",
        "setopt extendedglob; ls *(.)",
    ],
)
def test_a_plain_qualifier_quoted_text_or_a_qualifier_with_no_git_stays_free(cmd):
    assert not oag.find_outward(cmd), cmd


def test_the_qualifier_ask_names_the_class_in_its_message():
    msg = oag.message_for(oag._lib.CODE_QUALIFIER_TEXT)
    assert "qualifier" in msg.lower(), msg


@pytest.mark.parametrize(
    'cmd',
    [
        ": *(e:'firebase deploy':)",
        ": *(e:'gcloud run deploy x --image y':)",
        ": *(e:'gcloud app deploy':)",
        ": *(e:'bq rm -f -t d.t':)",
        ": *(e{firebase deploy})",
        ": *(e'gcloud run deploy x')",
        ": *(+deployfn)",
        "ls *(e:cd T:)",
        ": *`:`(e:'firebase deploy':)",
        "x=e; : *($x:'firebase deploy':)",
        ": *($'\\145':'gcloud run deploy x':)",
        "x='*(e:firebase deploy:)'; : ${~x}",
        "x='*(e:firebase deploy:)'; : $~x",
        "setopt globsubst; x='*(e:gcloud run deploy x:)'; : $x",
        "emulate sh; x='*(e:firebase deploy:)'; : $x",
        "eval ': *(e:\"firebase deploy\":)'",
        "x='*(e:firebase deploy:)'; bash -c ': ${~x}'",
    ],
)
def test_any_code_running_qualifier_asks_whatever_verb_it_holds_round8b(cmd):
    """#nnnn part a, round 8b, B1b: gate 7 asked only when the command named git or gh, so a deploy (`firebase`,
    `gcloud run deploy`, `bq`, a wrapper) inside a qualifier was ALLOWED. The qualifier code is unreadable, so the ask is on
    the class, and the three shapes round 8 missed (backtick, GLOB_SUBST, a built letter) ask the same."""
    assert oag.find_outward(cmd) == oag._lib.CODE_QUALIFIER_TEXT, cmd


@pytest.mark.parametrize(
    'cmd',
    [
        "firebase deploy --only hosting",
        "gcloud run services list",
        "ls *(.) && echo deploy",
        "echo '*(e:firebase deploy:)'",
        "x=1; echo $x; ls *(N)",
    ],
)
def test_round8b_controls(cmd):
    reason = oag.find_outward(cmd)
    assert reason != oag._lib.CODE_QUALIFIER_TEXT, cmd


@pytest.mark.parametrize("verb", ["gh pr merge 1", "git push origin main", "firebase deploy", "gcloud run deploy", "git stash"])
@pytest.mark.parametrize(
    "template",
    [
        ": /dev/fd/<->(e:'@V@':)",
        ": /dev/fd/<0-9>(e{@V@})",
        ": /dev/fd/0{(e:'@V@':),}",
        ": > 'z$'; : *\\$(e:'@V@':)",
        "x='/dev/fd/0(e:@V@:)'; : ${(@)~x}",
        "x='/dev/fd/0(e:@V@:)'; : ${(s: :)~x}",
        "x='@V@'; : ${(e)~x}",
        "x='@V@'; : ${(e)x}",
        "options[globsubst]=on; x='/dev/fd/0(e:@V@:)'; : $x",
        "set -A options globsubst on; x='/dev/fd/0(e:@V@:)'; : $x",
    ],
)
def test_qualifier_glue_and_globsubst_shapes_ask_on_the_class_round8c(template, verb):
    """#nnnn part a, round 8c, B1 and B2: a numeric range closed by `>`, a `{` inside a word, an escaped `$`, a `~` after a
    parameter-flag group, `${(e)...}` and a write to `options[...]` all hid the verb from find_outward (ALLOWED before)."""
    assert oag.find_outward(template.replace("@V@", verb)) == oag._lib.CODE_QUALIFIER_TEXT, (template, verb)


@pytest.mark.parametrize(
    "cmd",
    [
        "ls /dev/fd/<->",
        "ls {a,b} && echo deploy",
        "echo \\$HOME",
        "echo ${(j:,:)x}",
        "echo ${(s:e:)x}",
        "echo >(cat)",
        "options[xtrace]=on; echo $x",
    ],
)
def test_round8c_controls_do_not_ask_on_the_class(cmd):
    assert oag.find_outward(cmd) != oag._lib.CODE_QUALIFIER_TEXT, cmd


@pytest.mark.parametrize("verb", ["gh pr merge 1", "firebase deploy", "git push origin main", "gcloud run deploy x"])
@pytest.mark.parametrize(
    "template",
    [
        'eval ": \\`@V@\\`"',
        'eval "x=\\`@V@\\`"',
        'bash -c ": \\`@V@\\`"',
        'zsh -c "echo \\`@V@\\`"',
        'sh -c "echo \\`@V@\\`"',
        'trap ": \\`@V@\\`" DEBUG',
        "x='*(e:@V@:)'; eval \": \\${~x}\"",
        "x='*(e:@V@:)'; eval \": \\$~x\"",
        "x='*(e:@V@:)'; trap \": \\${~x}\" DEBUG",
        "x='*(e:@V@:)'; f() { eval \": \\${~x}\"; }; f",
        "x='*(e:@V@:)'; bash -c \": \\${~x}\"",
        "x='*(e:@V@:)'; zsh -c \": \\${~x}\"",
        "x='*(e:@V@:)'; sh -c \": \\$~x\"",
        "x='$(@V@)'; eval \": \\${(e)x}\"",
    ],
)
def test_an_escaped_backtick_or_expansion_in_a_double_quoted_body_asks_round9b1(template, verb):
    """#nnnn part a, round 9, B-1: a backslash before a backtick or `$` inside double quotes is removed by the shell, so the
    body an `eval`, `trap`, `bash -c`, `zsh -c` or `sh -c` runs holds a live substitution or `${~x}`. The tokenizer kept the
    backslash and the scan read the text as literal: ALLOWED. Every row asks now (the verb itself, or the class)."""
    assert oag.find_outward(template.replace("@V@", verb)), (template, verb)


@pytest.mark.parametrize("verb", ["gh pr merge 1", "firebase deploy", "git push origin main"])
@pytest.mark.parametrize(
    "enabler",
    [
        "setopt -m '*subst' ; : $x",
        "setopt -m 'GLOB*' ; : $x",
        "setopt globsubst; eval ': $x'",
        "eval 'setopt globsubst'; : $x",
        "trap 'setopt globsubst' DEBUG; : $x",
        "setopt globsubst; trap ': $x' DEBUG",
        "emulate zsh -o globsubst -c 'x=1; : $x'",
        "emulate sh -c ': $x'",
        "zsh -o globsubst -c ': $x'",
        "zsh -o glob_subst -c ': $x'",
        "zsh --globsubst -c ': $x'",
    ],
)
def test_globsubst_is_command_wide_state_round9b2(enabler, verb):
    """#nnnn part a, round 9, B-2: an enabler anywhere in the text (a quoted `eval` / `trap` / `emulate -c` body, a `-m`
    pattern, a child shell's `-o` or `--globsubst`) makes every unquoted expansion in the command a possible qualifier list."""
    assert oag.find_outward(f"x='*(e:{verb}:)'; {enabler}") == oag._lib.CODE_QUALIFIER_TEXT, (enabler, verb)


@pytest.mark.parametrize("verb", ["gh pr merge 1", "git push origin main", "firebase deploy"])
def test_an_emulate_c_body_is_read_for_outward_verbs_round9(verb):
    assert oag.find_outward(f"emulate zsh -c '{verb}'"), verb


@pytest.mark.parametrize(
    "cmd",
    [
        'eval "echo \\$HOME \\`date\\`"',
        'bash -c "echo \\${x}"',
        'trap "echo \\$x" DEBUG',
        "setopt extendedglob; echo $x",
        "grep -o $x file",
        "emulate zsh -c 'echo $x'",
    ],
)
def test_round9_controls_do_not_ask_on_the_class(cmd):
    # CAR-22 (plan 5b): the `eval` and `bash -c` rows now ask under A-1 and A-2 (in PT_ASKS), so for them the claim
    # this test is named for is asserted: they do not ask on the code-qualifier class.
    if cmd in ('eval "echo \\$HOME \\`date\\`"', 'bash -c "echo \\${x}"'):
        assert oag.find_outward(cmd) != oag._lib.CODE_QUALIFIER_TEXT, cmd
        return
    assert oag.find_outward(cmd) is None, cmd
