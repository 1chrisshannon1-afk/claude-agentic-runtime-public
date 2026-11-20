"""Hermetic tests for hooks/_lib.py.

Covers: the git tokenizer (reproducing git_guard.sh's proven decisions),
enforce-precedence including the CSA_DISABLE_HOOKS master-OFF override,
read_event/_parse_event on garbage, cwd/tool_name/bash_command extraction,
the canonical emitters, and the JSONL log writer.

All tests run against the `sandbox` fixture ($HOME + _lib path constants pointed
into a tmp dir) so the real ~/.claude is never touched.
"""

from __future__ import annotations

import io
import json
import os
import shlex

import _lib
import pytest

# ===========================================================================
# git_segments — TOKENIZER. Reproduce git_guard.sh's segmentation decisions.
#
# git_guard blocks a command iff at least one git segment carries a state-verb
# subcommand (or a blocked flag). git_segments() is the tokenizer half: it
# yields the git argv per segment. We assert the SEGMENTS the guard would then
# inspect, matching the proven bash vectors.
# ===========================================================================


def _has_git_seg(command):
    """True iff git_segments finds at least one real git argv (not the sentinel)."""
    return any(
        seg and seg[0] == "git" and seg[1:] != ["\x00untokenizable"]
        for seg in _lib.git_segments(command)
    )


def _first_git_argv(command):
    segs = _lib.git_segments(command)
    return segs[0] if segs else None


# --- the REQUIRED task vectors ---------------------------------------------


def test_tok_git_add_A_is_git_segment():
    assert _first_git_argv("git add -A") == ["git", "add", "-A"]


def test_tok_git_add_A_extra_whitespace():
    # 'git   add   -A' collapses to the same argv (shlex handles the spaces).
    assert _first_git_argv("git   add   -A") == ["git", "add", "-A"]


def test_tok_git_dash_C_dir_strips_global():
    # 'git -C /x add -A' -> global -C /x stripped, leaving add -A.
    assert _first_git_argv("git -C /x add -A") == ["git", "add", "-A"]


def test_tok_compound_true_and_git_checkout():
    # 'true && git checkout -b x' -> the git checkout segment is surfaced.
    segs = _lib.git_segments("true && git checkout -b x")
    assert ["git", "checkout", "-b", "x"] in segs


def test_tok_command_substitution_git_reset():
    # 'foo $(git reset --hard)' -> the $( opener is a boundary; git reset is a seg.
    segs = _lib.git_segments("foo $(git reset --hard)")
    assert ["git", "reset", "--hard"] in segs


def test_tok_ls_la_no_git_segment():
    assert _lib.git_segments("ls -la") == []
    assert _has_git_seg("ls -la") is False


def test_tok_git_add_path_digit_is_git_segment_with_path():
    # 'git add ./digit.py' -> git segment WITH the path preserved (path-scoped add).
    assert _first_git_argv("git add ./digit.py") == ["git", "add", "./digit.py"]


# --- broader parity with git_guard.sh vectors ------------------------------


@pytest.mark.parametrize(
    "command,expected",
    [
        ("git status", ["git", "status"]),
        ("git add ./modules/x.py", ["git", "add", "./modules/x.py"]),
        ("git add path/A", ["git", "add", "path/A"]),
        ("GIT_DIR=x git reset --hard", ["git", "reset", "--hard"]),
        ("git -c user.name=x reset --hard", ["git", "reset", "--hard"]),
        ("git -C /repo checkout main", ["git", "checkout", "main"]),
        ("ENV=1 OTHER=2 git stash", ["git", "stash"]),
        ("/usr/bin/git reset --hard", ["git", "reset", "--hard"]),
        ('git commit -am "x"', ["git", "commit", "-am", "x"]),
        ("git branch -D feat", ["git", "branch", "-D", "feat"]),
        ("git worktree add ../wt", ["git", "worktree", "add", "../wt"]),
    ],
)
def test_tok_argv_parity(command, expected):
    assert _first_git_argv(command) == expected


@pytest.mark.parametrize(
    "command",
    [
        "ls -la",
        "rm -rf build",
        "gitfoo status",  # argv0 basename is gitfoo, not git
        "mygit add -A",  # argv0 basename is mygit, not git
        "echo git is a word",  # 'git' appears but not as argv0
    ],
)
def test_tok_non_git_argv0_no_segment(command):
    # 'echo git is a word' DOES contain a 'git' token but not as argv0, so no seg.
    assert _has_git_seg(command) is False


def test_tok_bare_git_no_subcommand_omitted():
    # bare `git` (no subcommand) has nothing to inspect -> no segment.
    assert _lib.git_segments("git") == []
    assert _lib.git_segments("git -C /x") == []


def test_tok_pipe_boundary_surfaces_git_reset():
    segs = _lib.git_segments("echo hi | git checkout -")
    assert ["git", "checkout", "-"] in segs


def test_tok_semicolon_boundary():
    segs = _lib.git_segments("git status ; git reset --hard")
    assert ["git", "status"] in segs
    assert ["git", "reset", "--hard"] in segs


def test_tok_backtick_boundary():
    segs = _lib.git_segments("echo `git switch main`")
    assert ["git", "switch", "main"] in segs


def test_tok_process_substitution_boundaries():
    segs = _lib.git_segments("diff <(git stash) >(cat)")
    assert ["git", "stash"] in segs


def test_tok_git_global_flags_stripped():
    # --git-dir=X (one token) and --no-pager should be stripped before subcommand.
    assert _first_git_argv("git --no-pager --git-dir=/x reset --hard") == [
        "git",
        "reset",
        "--hard",
    ]
    # --work-tree Y (two-token form)
    assert _first_git_argv("git --work-tree /y checkout main") == [
        "git",
        "checkout",
        "main",
    ]


def test_tok_untokenizable_segment_with_git_is_sentinel():
    # An unbalanced-quote segment mentioning git -> the fail-closed sentinel.
    segs = _lib.git_segments("git commit -m 'unterminated")
    assert ["git", "\x00untokenizable"] in segs
    assert _has_git_seg("git commit -m 'unterminated") is False


def test_tok_untokenizable_segment_without_git_dropped():
    segs = _lib.git_segments("echo 'unterminated")
    assert segs == []


# --- #nnnn item 3b: word-boundary fix for the untokenizable-with-git
# sentinel (was a bare `"git" in seg` substring test) --------------------


def test_tok_untokenizable_segment_git_substring_only_not_sentinel():
    # An untokenizable segment whose ONLY "git"-like text is a substring
    # inside a longer word ("legitimate") must NOT trip the fail-closed
    # sentinel. The pre-fix bare substring check (`"git" in seg`) would have
    # wrongly flagged this as an ambiguous git invocation; a real git
    # invocation always has "git" as its own token, bounded by whitespace /
    # quotes / operators on both sides, so this loses no genuine detection.
    segs = _lib.git_segments("echo 'legitimate value")
    assert segs == []


def test_tok_raw_mentions_git_word_boundary_non_prefix_positions():
    # Non-prefix positions must still match -- guards against an accidental
    # "segment startswith git" implementation (item 3b's mandatory probe set,
    # empirically confirmed live during plan review).
    assert _lib._raw_mentions_git("FOO=1 git reset --hard") is True
    assert _lib._raw_mentions_git("/usr/bin/git reset --hard") is True
    assert _lib._raw_mentions_git("echo x | git reset --hard") is True
    assert _lib._raw_mentions_git("(git reset --hard)") is True


@pytest.mark.parametrize(
    "raw,expect",
    [
        (".git", True),
        (".git/config", True),
        ("_git", True),
        ("git2", True),
        (".gitignore", False),
        ("github", False),
        ("legitimate", False),
        ("digit", False),
        # #nnnn round-4 blocker fix: ASCII-only word boundary
        # (_is_ascii_alpha, not str.isalpha()). Under the OLD Unicode-aware
        # `c.isalpha()` implementation, 'é'.isalpha() and 'ö'.isalpha() are
        # both True in Python, so these would be wrongly treated as "git"
        # embedded inside a longer word (an accented neighbor counting as
        # alpha) and return False -- letting a git-adjacent accented
        # character slip the boundary check the mandated ASCII regex
        # `(^|[^A-Za-z])git([^A-Za-z]|$)` would have denied. The correct
        # ASCII-only implementation must detect "git" in both regardless.
        ("égit", True),
        ("gitö", True),
    ],
)
def test_lib_raw_mentions_git_isalpha_not_isalnum(raw, expect):
    # isalpha, not isalnum: a digit/underscore/non-alpha neighbor still
    # counts as a word boundary (".git", ".git/config", "_git", "git2" all
    # match -- the character next to "git" is non-alpha); an ALPHA neighbor
    # means "git" is part of a longer word (".gitignore", "github",
    # "legitimate", "digit" do not match). "égit"/"gitö" pin the ASCII-only
    # (not Unicode-aware) requirement specifically -- see cases above.
    assert _lib._raw_mentions_git(raw) is expect


def test_tok_empty_and_whitespace_command():
    assert _lib.git_segments("") == []
    assert _lib.git_segments("   ") == []


def test_tok_multiple_git_segments_all_returned():
    segs = _lib.git_segments("git add file.py && git commit -m x")
    assert ["git", "add", "file.py"] in segs
    assert ["git", "commit", "-m", "x"] in segs


def test_tok_heredoc_commit_message_with_apostrophe_tokenizes_clean():
    # Real bug, root-caused 2026-09-05 (workflow audit into gate-denial
    # friction, top reason: untokenizable-segment-with-git, 214/786
    # denials/7d): the runtime's OWN recommended commit-message idiom
    # (`git commit -F - <<'EOF' ... EOF`) broke once ANY command followed
    # it and the message body contained an apostrophe -- the heredoc
    # body's newline was treated as an ordinary segment boundary, and the
    # SECOND fragment (starting mid-apostrophe) merged with the FOLLOWING
    # command, desyncing quote state and producing the untokenizable
    # sentinel for what should be a perfectly clean trailing command.
    # (Round-2 review finding 3: the first version of this test used a
    # command with no trailing statement, which is a non-falsifiable
    # shape -- pre-fix code already returned the identical result for
    # that shape, since the ambiguous heredoc-body fragment never
    # mentions "git" and gets silently dropped rather than surfaced. This
    # version's trailing `git status` is what actually distinguishes
    # fixed from broken.)
    cmd = "git commit -F - <<'EOF' -- a.py\nfix: contractor's bug\nEOF\ngit status"
    segs = _lib.git_segments(cmd)
    assert ["git", "\x00untokenizable"] not in segs
    assert ["git", "status"] in segs


def test_tok_heredoc_body_never_scanned_for_a_state_verb():
    # A state-verb TEXT inside a QUOTED-delimiter heredoc BODY is inert
    # file content, never an executed command -- it must not be treated
    # as a real git segment.
    cmd = "cat <<'EOF' > /tmp/notes.txt\ngit stash pop\nEOF\ngit status"
    segs = _lib.git_segments(cmd)
    assert ["git", "stash", "pop"] not in segs
    assert ["git", "status"] in segs


def test_tok_unquoted_heredoc_body_substitution_is_live_and_still_caught():
    # BLOCKER, round-3 review (2026-09-05): an UNQUOTED heredoc delimiter
    # (`<<EOF`, no quotes) makes bash perform parameter/command/
    # arithmetic expansion INSIDE the body -- confirmed live in real bash
    # (`cat <<EOF >/dev/null\n$(id -un >&2)\nEOF` prints the real
    # username to stderr). The round-2 fix dropped EVERY heredoc body
    # unconditionally, which silently discarded a real, LIVE command
    # substitution and let a state verb inside `$(...)`/backticks bypass
    # every gate. Only a QUOTED delimiter's body may be dropped as inert;
    # an unquoted one must flow through the same scan that catches a
    # substitution anywhere else.
    cases = [
        ("cat <<EOF > /tmp/x\n$(git checkout main)\nEOF", ["git", "checkout", "main"]),
        ("cat <<EOF > /tmp/x\n`git reset --hard`\nEOF", ["git", "reset", "--hard"]),
        ("cat <<EOF > /tmp/x\n$(git add -A)\nEOF", ["git", "add", "-A"]),
        ("cat <<EOF > /tmp/x\n$(git stash pop)\nEOF", ["git", "stash", "pop"]),
    ]
    for cmd, expected_segment in cases:
        segs = _lib.git_segments(cmd)
        assert expected_segment in segs, f"{cmd!r} did not surface {expected_segment!r}: {segs!r}"


def test_tok_quoted_heredoc_body_substitution_stays_inert():
    # Paired negative for the test above: the IDENTICAL substitution text
    # inside a QUOTED-delimiter body is genuinely inert in real bash (no
    # expansion happens), so it correctly stays un-surfaced.
    cmd = "cat <<'EOF' > /tmp/x\n$(git checkout main)\nEOF"
    segs = _lib.git_segments(cmd)
    assert ["git", "checkout", "main"] not in segs


def test_tok_real_state_verb_immediately_after_a_heredoc_still_caught():
    # REGRESSION GUARD (passes both pre- and post-fix -- not itself
    # falsifying the heredoc fix, but pins behavior the fix must never
    # break): a REAL state-verb command on the line right after a
    # heredoc closes must still be recognized as its own segment.
    cmd = "cat <<'EOF' > /tmp/x.txt\nsome text\nEOF\ngit checkout main"
    segs = _lib.git_segments(cmd)
    assert ["git", "checkout", "main"] in segs


def test_tok_heredoc_opener_line_control_operators_still_split_segments():
    # BLOCKER, round-2 review (2026-09-05): the first version of this fix
    # raw-appended the REST of the heredoc opener's own line without
    # scanning it for control operators, letting a real state verb chained
    # after `&&`/`;`/`|` on that same line slip through unrecognized --
    # confirmed exploitable pre-round-2-fix: `cat <<'EOF' > /tmp/x &&
    # git checkout main` (and `;`/`|` variants, plus gate-2's `git add -A`/
    # `git commit -a`) all failed to surface the trailing git command.
    # Every one of these must now be caught as its own segment.
    cases = [
        ("cat <<'EOF' > /tmp/x && git checkout main\nbody\nEOF", ["git", "checkout", "main"]),
        ("cat <<'EOF' > /tmp/x ; git reset --hard\nbody\nEOF", ["git", "reset", "--hard"]),
        ("cat <<'EOF' > /tmp/x | git stash pop\nbody\nEOF", ["git", "stash", "pop"]),
        ("cat <<'EOF' >/tmp/x && git add -A\nb\nEOF", ["git", "add", "-A"]),
        ("cat <<'EOF' >/tmp/x && git commit -a -m x\nb\nEOF", ["git", "commit", "-a", "-m", "x"]),
    ]
    for cmd, expected_segment in cases:
        segs = _lib.git_segments(cmd)
        assert expected_segment in segs, f"{cmd!r} did not surface {expected_segment!r}: {segs!r}"


def test_tok_heredoc_dash_form_strips_leading_tabs():
    cmd = "git commit -F - <<-'EOF'\n\tsome text\n\tEOF"
    segs = _lib.git_segments(cmd)
    assert segs == [["git", "commit", "-F", "-", "<<-EOF"]]


def test_tok_unterminated_heredoc_never_hangs_or_raises():
    # No closing delimiter anywhere -- must degrade gracefully (consume to
    # end of string), never infinite-loop or raise.
    cmd = "git commit -F - <<'EOF'\nunterminated body with no EOF anywhere"
    segs = _lib.git_segments(cmd)
    assert segs == [["git", "commit", "-F", "-", "<<EOF"]]


def test_tok_arithmetic_shift_operator_never_mistaken_for_a_heredoc_opener():
    # NIT, round-2 review (2026-09-05): an UNQUOTED bare identifier after
    # `<<` also matches a bitshift operator inside `$(( ... ))` --
    # confirmed exploitable pre-fix: `echo $((x << y))\ngit checkout
    # main` treated `y` as a heredoc delimiter, and since no later line
    # is ever exactly `y`, the body-drop loop consumed EVERYTHING
    # including the real trailing `git checkout main`, hiding it
    # entirely. The regex now requires the (unquoted) delimiter to be
    # followed by whitespace/control-operator/end-of-string, never by
    # more expression syntax like a closing paren.
    cmd = "echo $((x << y))\ngit checkout main"
    segs = _lib.git_segments(cmd)
    assert ["git", "checkout", "main"] in segs


def test_tok_here_string_never_mistaken_for_a_heredoc_opener():
    # BLOCKER, round-4 (cold) review (2026-09-05): `<<<word` is a
    # HERE-STRING -- a single-word literal piped in, no body, no
    # terminator line -- a completely different construct from a
    # heredoc. `_HEREDOC_OPEN_RE.match` correctly rejects `<<<word`
    # itself, but without an explicit guard the outer walk falls
    # through, appends one `<`, advances by 1, and lands on the SECOND
    # `<` of the same `<<<` on its next iteration -- where the
    # remaining text (`<<word`) IS a textbook heredoc opener that
    # matches and arms. Since a here-string has no terminator anywhere
    # downstream, the body-drop loop then silently consumes the rest of
    # the command, hiding a real trailing git invocation entirely.
    # Confirmed exploitable end-to-end through the real gate chain
    # before this fix (denied pre-fix, ALLOWED once heredoc-awareness
    # landed without this guard).
    cases = [
        ("cat <<<word\ngit checkout main", ["git", "checkout", "main"]),
        ("grep -q main <<<branchlist\ngit reset --hard", ["git", "reset", "--hard"]),
        ("read v <<<x\ngit add -A", ["git", "add", "-A"]),
        ("cat <<<word\ngit stash pop", ["git", "stash", "pop"]),
        ("cat <<<word\ngit rebase main", ["git", "rebase", "main"]),
        ("cat <<<word\ngit worktree add x", ["git", "worktree", "add", "x"]),
    ]
    for cmd, expected_segment in cases:
        segs = _lib.git_segments(cmd)
        assert expected_segment in segs, f"{cmd!r} did not surface {expected_segment!r}: {segs!r}"


def test_tok_never_raises_on_odd_input():
    # Weird bytes / structures must not raise; just returns a list.
    for c in ["$(", "((((", ")))", "|||", "&& || ;;", "git \x00"]:
        assert isinstance(_lib.git_segments(c), list)


def test_tok_c_global_shortform_and_unknown_flag_stripped():
    # -ck=v short-bundled form (t.startswith('-c')) and an unknown global flag
    # both get skipped so the subcommand is still found.
    assert _lib._strip_git_globals(["git", "-cfoo=bar", "reset", "--hard"]) == [
        "git",
        "reset",
        "--hard",
    ]
    assert _lib._strip_git_globals(["git", "--unknown-global", "checkout", "x"]) == [
        "git",
        "checkout",
        "x",
    ]


def test_tok_git_dash_c_kv_two_token_form():
    # 'git -c k=v reset' (two-token -c form) -> the global pair is stripped.
    assert _lib.git_segments("git -c core.pager=less reset --hard")[0] == [
        "git",
        "reset",
        "--hard",
    ]


def test_tok_empty_segment_skipped():
    # A leading operator produces an empty first segment; it must be dropped, and
    # a segment that is only an env-assignment strips to nothing and is skipped.
    assert _lib.git_segments("&& git status") == [["git", "status"]]
    assert _lib.git_segments("FOO=bar") == []  # env-only -> empty after strip


def test_tok_empty_token_list_segment_skipped(monkeypatch):
    # Defensive guard: if _tokenize yields an empty list for a segment (belt-and-
    # suspenders — shlex.split can't actually do this for a stripped non-empty
    # segment), git_segments must skip it rather than index [0]. We force the
    # empty-list return to exercise the `if not toks: continue` branch.
    real_tokenize = _lib._tokenize

    def sometimes_empty(seg):
        if seg == "git status":
            return []
        return real_tokenize(seg)

    monkeypatch.setattr(_lib, "_tokenize", sometimes_empty)
    # 'git status' segment tokenizes to [] and is skipped; the reset seg survives.
    assert _lib.git_segments("git status ; git reset --hard") == [["git", "reset", "--hard"]]


def _boom(*_a, **_kw):
    raise RuntimeError("kaboom")


@pytest.mark.parametrize(
    "faulty", ["_split_segments", "_tokenize", "_strip_prefix", "_strip_git_globals"]
)
def test_tok_internal_error_on_git_command_fails_closed(monkeypatch, faulty):
    # CLAUDE.md section 7: gates 1-2 deny "on their own error -- fail-closed". A
    # fault anywhere in the tokenizer on a git-mentioning command must NOT look
    # like "no git segment" ([]) -- every gate reads [] as ALLOW. It yields the
    # distinct tokenizer-error sentinel segment (git_guard.sh did the same:
    # reason tokenizer-error-with-git).
    monkeypatch.setattr(_lib, faulty, _boom)
    assert _lib.git_segments("git reset --hard") == [["git", _lib.TOKENIZER_ERROR_SENTINEL]]


def test_tok_internal_error_sentinel_is_not_the_untokenizable_sentinel():
    # Two different failure modes, two different signals: gates and their
    # remediation text tell "this segment's quoting is ambiguous" apart from "the
    # tokenizer itself broke".
    assert _lib.TOKENIZER_ERROR_SENTINEL != "\x00untokenizable"
    assert _lib.TOKENIZER_ERROR_REASON == "tokenizer-error-with-git"


def test_tok_internal_error_on_non_git_command_stays_empty(monkeypatch):
    # A git gate has nothing to act on in a command that never mentions git, so a
    # tokenizer fault there is not a reason to deny it: [] (the old behavior).
    monkeypatch.setattr(_lib, "_split_segments", _boom)
    assert _lib.git_segments("ls -la") == []
    # "git" only inside a longer word is not a whole-word mention either.
    assert _lib.git_segments("echo legitimate digit") == []


def test_tok_internal_error_with_failing_mention_check_still_fails_closed(monkeypatch):
    # If the whole-word check itself faults we cannot rule git out -> sentinel.
    monkeypatch.setattr(_lib, "_split_segments", _boom)
    monkeypatch.setattr(_lib, "_raw_mentions_git", _boom)
    assert _lib.git_segments("anything") == [["git", _lib.TOKENIZER_ERROR_SENTINEL]]


def test_tok_internal_error_recovers_when_fault_is_gone(monkeypatch):
    # Paired recoverability: the sentinel is tied to the fault, not sticky.
    with monkeypatch.context() as m:
        m.setattr(_lib, "_split_segments", _boom)
        assert _lib.git_segments("git status") == [["git", _lib.TOKENIZER_ERROR_SENTINEL]]
    assert _lib.git_segments("git status") == [["git", "status"]]


# ===========================================================================
# read_event / _parse_event — garbage tolerance.
# ===========================================================================


def test_parse_event_valid_dict():
    ev = _lib._parse_event('{"tool_name":"Bash","tool_input":{"command":"ls"}}')
    assert ev["tool_name"] == "Bash"


def test_parse_event_garbage_returns_empty():
    for bad in ["not json at all", "", "   ", "{unclosed", "\x00\x01", "12"]:
        assert _lib._parse_event(bad) == {}


def test_parse_event_non_dict_json_returns_empty():
    # Valid JSON but not an object -> {}.
    for bad in ["[1,2,3]", '"a string"', "true", "null", "3.14"]:
        assert _lib._parse_event(bad) == {}


def test_read_event_from_stdin(monkeypatch):
    payload = '{"tool_name":"Bash","tool_input":{"command":"git status"}}'
    monkeypatch.setattr("sys.stdin", io.StringIO(payload))
    ev = _lib.read_event()
    assert ev["tool_name"] == "Bash"


def test_read_event_garbage_stdin_returns_empty(monkeypatch):
    monkeypatch.setattr("sys.stdin", io.StringIO("total garbage git reset"))
    assert _lib.read_event() == {}


def test_read_event_stdin_read_raises_returns_empty(monkeypatch):
    class Boom:
        def read(self):
            raise IOError("no stdin")

    monkeypatch.setattr("sys.stdin", Boom())
    assert _lib.read_event() == {}


# ===========================================================================
# field extractors — tool_name / bash_command / cwd.
# ===========================================================================


def test_tool_name_present_and_absent():
    assert _lib.tool_name({"tool_name": "Bash"}) == "Bash"
    assert _lib.tool_name({}) == ""
    assert _lib.tool_name({"tool_name": 123}) == ""  # non-str -> ""


def test_bash_command_present_and_variants():
    assert _lib.bash_command({"tool_input": {"command": "ls -la"}}) == "ls -la"
    assert _lib.bash_command({}) == ""
    assert _lib.bash_command({"tool_input": "not a dict"}) == ""
    assert _lib.bash_command({"tool_input": {"command": 5}}) == ""  # non-str


def test_cwd_precedence_and_fallback(monkeypatch, tmp_path):
    assert _lib.cwd({"cwd": "/a/b"}) == "/a/b"
    assert _lib.cwd({"project_dir": "/c/d"}) == "/c/d"
    # cwd wins over project_dir.
    assert _lib.cwd({"cwd": "/a", "project_dir": "/c"}) == "/a"
    # neither present -> os.getcwd() fallback.
    monkeypatch.chdir(tmp_path)
    assert _lib.cwd({}) == os.getcwd()


def test_extractors_never_raise_on_none_like():
    # Passing odd shapes should degrade, not raise.
    assert _lib.tool_name({"tool_name": None}) == ""
    assert _lib.bash_command({"tool_input": {"command": None}}) == ""


class _RaisingGet:
    """A mapping-like whose .get() raises — to hit the extractors' except guards."""

    def get(self, *a, **k):
        raise RuntimeError("boom")


def test_tool_name_swallows_get_exception():
    assert _lib.tool_name(_RaisingGet()) == ""


def test_bash_command_swallows_get_exception():
    assert _lib.bash_command(_RaisingGet()) == ""


def test_cwd_swallows_get_exception_falls_back(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    assert _lib.cwd(_RaisingGet()) == os.getcwd()


# ===========================================================================
# disabled() / enforcing() — precedence incl. the DISABLE master-OFF override.
# ===========================================================================


def test_disabled_reads_env(clean_env):
    assert _lib.disabled() is False
    clean_env.setenv("CSA_DISABLE_HOOKS", "1")
    assert _lib.disabled() is True
    clean_env.setenv("CSA_DISABLE_HOOKS", "0")
    assert _lib.disabled() is False


def test_enforcing_off_by_default(sandbox, clean_env):
    assert _lib.enforcing(str(sandbox.home)) is False


def test_enforcing_env_csa_enforce(sandbox, clean_env):
    clean_env.setenv("CSA_ENFORCE", "1")
    assert _lib.enforcing(str(sandbox.home)) is True


def test_enforcing_global_marker_file(sandbox, clean_env):
    # ~/.claude/.enforce existing turns enforcement ON with no env var.
    sandbox.enforce_file.write_text("")
    assert _lib.enforcing(str(sandbox.home)) is True


def test_enforcing_project_marker(sandbox, clean_env, git_repo, enforce_marker):
    # A repo with .claude/.csa-enforce -> enforcing when cwd is inside it.
    assert _lib.enforcing(str(git_repo)) is False  # marker not yet dropped
    enforce_marker(git_repo)
    assert _lib.enforcing(str(git_repo)) is True


def test_enforcing_project_marker_walks_up(sandbox, clean_env, git_repo, enforce_marker):
    enforce_marker(git_repo)
    nested = git_repo / "a" / "b" / "c"
    nested.mkdir(parents=True)
    assert _lib.enforcing(str(nested)) is True


def test_enforcing_repo_without_marker_is_off(sandbox, clean_env, git_repo):
    # A git repo with NO opt-in marker must NOT enforce.
    assert _lib.enforcing(str(git_repo)) is False


def test_disable_overrides_env_enforce(sandbox, clean_env):
    clean_env.setenv("CSA_ENFORCE", "1")
    clean_env.setenv("CSA_DISABLE_HOOKS", "1")
    assert _lib.enforcing(str(sandbox.home)) is False


def test_disable_overrides_global_marker(sandbox, clean_env):
    sandbox.enforce_file.write_text("")
    clean_env.setenv("CSA_DISABLE_HOOKS", "1")
    assert _lib.enforcing(str(sandbox.home)) is False


def test_disable_overrides_project_marker(sandbox, clean_env, git_repo, enforce_marker):
    enforce_marker(git_repo)
    clean_env.setenv("CSA_DISABLE_HOOKS", "1")
    assert _lib.enforcing(str(git_repo)) is False


def test_enforcing_default_cwd(sandbox, clean_env, monkeypatch, tmp_path):
    # enforcing() with no arg uses the current dir; a plain tmp dir is not a repo.
    monkeypatch.chdir(tmp_path)
    assert _lib.enforcing() is False


def test_enforcing_swallows_global_marker_stat_error(sandbox, clean_env, monkeypatch):
    # os.path.isfile raising on the global marker must be swallowed, and the walk
    # then falls through to _project_enforced (which is off in the sandbox home).
    def boom(path):
        raise OSError("stat failed")

    monkeypatch.setattr(_lib.os.path, "isfile", boom)
    assert _lib.enforcing(str(sandbox.home)) is False


def test_enforcing_stops_at_first_git(sandbox, clean_env, tmp_path, enforce_marker):
    # Outer repo has the marker; inner repo does NOT. Walking up from inside the
    # inner repo must STOP at the inner .git (no marker) -> OFF, matching the
    # bash `break`.
    outer = tmp_path / "outer"
    outer.mkdir()
    (outer / ".git").mkdir()
    enforce_marker(outer)
    inner = outer / "inner"
    inner.mkdir()
    (inner / ".git").mkdir()
    assert _lib.enforcing(str(inner)) is False


# ===========================================================================
# Canonical emitters.
# ===========================================================================


def test_emit_pretooluse_deny(capsys):
    _lib.emit_pretooluse_deny("blocked: reason")
    out = capsys.readouterr().out
    obj = json.loads(out)
    assert obj["hookSpecificOutput"]["hookEventName"] == "PreToolUse"
    assert obj["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert obj["systemMessage"] == "blocked: reason"


def test_emit_pretooluse_deny_reason_reaches_the_denied_agent(capsys):
    # #nnnn root cause (2026-08-27): systemMessage is what the OPERATOR sees;
    # permissionDecisionReason is what the denied AGENT sees. Without it every
    # _lib-routed gate surfaced as the generic "Hook PreToolUse:Bash denied
    # this tool", so an unattended loop could not tell gate 3b ("get a
    # review") from gate 4 ("another agent holds these paths, wait"). The two
    # fields must carry the SAME text — the parity no_artifact.py always had.
    _lib.emit_pretooluse_deny("unreviewed-commit: record a review first")
    obj = json.loads(capsys.readouterr().out)
    assert obj["hookSpecificOutput"]["permissionDecisionReason"] == (
        "unreviewed-commit: record a review first"
    )
    assert obj["hookSpecificOutput"]["permissionDecisionReason"] == obj["systemMessage"]


def test_emit_stop_block(capsys):
    _lib.emit_stop_block("needs review")
    out = capsys.readouterr().out
    obj = json.loads(out)
    assert obj == {"decision": "block", "reason": "needs review"}


# ===========================================================================
# log() — appends one JSON line; mkdir -p; never raises.
# ===========================================================================


def test_log_writes_one_jsonl_line(sandbox, clean_env):
    _lib.log("git_guard", "would-block", reason="state-verb:reset", command="git reset")
    assert sandbox.log_file.exists()
    lines = sandbox.log_file.read_text().strip().splitlines()
    assert len(lines) == 1
    rec = json.loads(lines[0])
    assert rec["hook"] == "git_guard"
    assert rec["decision"] == "would-block"
    assert rec["reason"] == "state-verb:reset"
    assert rec["command"] == "git reset"
    assert rec["enforce"] is False
    assert "ts" in rec


def test_log_appends_multiple_lines(sandbox, clean_env):
    _lib.log("git_guard", "a")
    _lib.log("review_gate", "b")
    lines = sandbox.log_file.read_text().strip().splitlines()
    assert len(lines) == 2
    assert json.loads(lines[0])["hook"] == "git_guard"
    assert json.loads(lines[1])["hook"] == "review_gate"


def test_log_enforce_flag_reflects_env(sandbox, clean_env):
    clean_env.setenv("CSA_ENFORCE", "1")
    _lib.log("git_guard", "would-block")
    rec = json.loads(sandbox.log_file.read_text().strip().splitlines()[-1])
    assert rec["enforce"] is True


def test_log_enforce_flag_reflects_global_marker_not_just_env(sandbox, clean_env):
    """08-25: `enforce` used to read raw CSA_ENFORCE only, ignoring the
    global marker (~/.claude/.enforce) that ACTUALLY drives enforcement per
    enforcing()'s own precedence -- every log line lied `enforce: false`
    under global-marker-only enforcement while a real deny was happening
    elsewhere (churn_phase0_measure.md step 4a). CSA_ENFORCE is left unset;
    only the marker file drives this."""
    sandbox.enforce_file.write_text("")
    _lib.log("git_guard", "would-block")
    rec = json.loads(sandbox.log_file.read_text().strip().splitlines()[-1])
    assert rec["enforce"] is True


def test_log_enforce_flag_false_when_nothing_enforces(sandbox, clean_env):
    # Companion negative case: no env, no marker, no project opt-in -> False,
    # unchanged from before this fix (guards against an over-eager fix that
    # always returns True).
    _lib.log("git_guard", "would-block")
    rec = json.loads(sandbox.log_file.read_text().strip().splitlines()[-1])
    assert rec["enforce"] is False


def test_log_caller_enforce_kwarg_overrides_internal_computation(sandbox, clean_env):
    """R6 (08-25): pretooluse_bash's _finish passes its OWN `enforcing(where)`
    as an explicit `enforce=` kwarg so the logged field matches the decision
    it actually made, even when the event's cwd differs from the process cwd
    log()'s own bare enforcing() would fall back to. Proven directly against
    log() here: no env var and no marker enforces anything, yet the caller's
    explicit override still wins (the fields-override loop runs AFTER the
    structural default is set — see log()'s own docstring/comment)."""
    _lib.log("pretooluse_bash", "would-block", enforce=True)
    rec = json.loads(sandbox.log_file.read_text().strip().splitlines()[-1])
    assert rec["enforce"] is True


def test_log_creates_enforcement_dir(sandbox, clean_env):
    assert not sandbox.enforcement_dir.exists()
    _lib.log("h", "d")
    assert sandbox.enforcement_dir.exists()


def test_log_unencodable_field_falls_back(sandbox, clean_env):
    # A non-JSON-serializable field: json.dumps(default=str) coerces it, so the
    # line still writes and stays valid JSON.
    class Weird:
        def __repr__(self):
            return "WEIRD"

    _lib.log("git_guard", "would-block", obj=Weird())
    rec = json.loads(sandbox.log_file.read_text().strip().splitlines()[-1])
    assert rec["hook"] == "git_guard"
    assert rec["obj"] == "WEIRD"


def test_log_first_dumps_raises_uses_minimal_fallback(sandbox, clean_env, monkeypatch):
    # If the FULL record fails to serialize (even with default=str), log falls
    # back to the minimal {ts,hook,decision} line. Simulate by making the first
    # json.dumps call raise, then delegating to the real dumps for the fallback.
    real_dumps = json.dumps
    state = {"calls": 0}

    def flaky_dumps(obj, *a, **k):
        state["calls"] += 1
        if state["calls"] == 1:
            raise ValueError("cannot serialize record")
        return real_dumps(obj, *a, **k)

    monkeypatch.setattr(_lib.json, "dumps", flaky_dumps)
    _lib.log("git_guard", "would-block", reason="x")
    lines = sandbox.log_file.read_text().strip().splitlines()
    parsed = json.loads(lines[-1])
    assert parsed == {
        "ts": parsed["ts"],
        "hook": "git_guard",
        "decision": "would-block",
    }


def test_log_never_raises_when_dir_unwritable(sandbox, clean_env, monkeypatch):
    # makedirs raising must be swallowed (return, no exception).
    def boom(*a, **k):
        raise OSError("read-only fs")

    monkeypatch.setattr(_lib.os, "makedirs", boom)
    # Must not raise.
    _lib.log("git_guard", "would-block")


def test_log_never_raises_when_open_fails(sandbox, clean_env, monkeypatch):
    real_open = open

    def boom_open(path, *a, **k):
        if str(path) == str(sandbox.log_file):
            raise OSError("cannot open")
        return real_open(path, *a, **k)

    monkeypatch.setattr("builtins.open", boom_open)
    _lib.log("git_guard", "would-block")  # must not raise


# ===========================================================================
# Module constants are wired to the sandbox HOME.
# ===========================================================================


def test_path_constants_point_into_sandbox(sandbox):
    assert str(sandbox.claude) in _lib.GLOBAL_ENFORCE_FILE
    assert str(sandbox.claude) in _lib.LOG_FILE
    assert str(sandbox.claude) in _lib.LAST_REVIEWED
    assert str(sandbox.claude) in _lib.AGENT_BUDGET_DIR


# ===========================================================================
# _leading_cd_dir / effective_git_cwd — #nnnn.
#
# `_split_segments` discards the joining operator ('cd /a && git…',
# 'cd /a; git…', 'cd /a || git…', and the subshell form all yield IDENTICAL
# segment lists — verified by execution, 2026-09-07 plan review), so this
# mechanism is deliberately anchored on the RAW command text instead. Every
# case below was executed against the real implementation before being
# written here (never snapshotted from a first "it looks right" run).
# ===========================================================================


class TestLeadingCdDir:
    def test_leading_cd_and_git_resolves_to_the_cd_target(self):
        assert _lib._leading_cd_dir("cd /abs && git commit -m x", "/cwd") == "/abs"

    def test_multi_cd_last_one_wins(self):
        assert (
            _lib._leading_cd_dir("cd /a && cd /b && git commit -m x", "/cwd")
            == "/b"
        )

    def test_mixed_join_second_cd_bails_to_none_not_stale_base(self):
        """A-1 (dual-review regression): `cd /a && cd /b ; git…` — the shell
        may run git from /b, so returning the stale /a base would be a THIRD
        wrong directory. An unconsumed cd after the &&-chain returns None
        (event-cwd fallback), for every mixed join."""
        for join in (";", "||", "&"):
            cmd = f"cd /a && cd /b {join} git commit -m x -- f.py"
            assert _lib._leading_cd_dir(cmd, "/S") is None, join

    def test_interposed_non_cd_command_stops_the_prefix_at_the_first_cd(self):
        # 'cd /a && echo hi && git…' — only the FIRST `cd <dir> &&` prefix is
        # a match; 'echo hi &&' is not itself a `cd` prefix, so the loop
        # never advances past it and the base stays /a (the intervening
        # command's own effect on cwd is unknowable here and irrelevant —
        # `echo` doesn't change directories in real shell semantics either).
        assert (
            _lib._leading_cd_dir("cd /a && echo hi && git commit -m x", "/cwd")
            == "/a"
        )

    def test_semicolon_join_is_rejected_falls_back_to_none(self):
        # Only `&&` guarantees the cd succeeded before anything after it
        # runs; `;` runs the next command regardless of the cd's exit code.
        assert _lib._leading_cd_dir("cd /a; git commit -m x", "/cwd") is None

    def test_or_join_is_rejected_falls_back_to_none(self):
        assert _lib._leading_cd_dir("cd /a || git commit -m x", "/cwd") is None

    def test_background_join_is_rejected_falls_back_to_none(self):
        assert _lib._leading_cd_dir("cd /a & git commit -m x", "/cwd") is None

    def test_subshell_form_is_rejected_falls_back_to_none(self):
        assert _lib._leading_cd_dir("(cd /a && git commit -m x)", "/cwd") is None

    def test_trailing_cd_after_the_git_invocation_is_not_a_leading_prefix(self):
        # 'git… && cd /a' — the cd comes AFTER the git segment, so it can
        # never have been the directory the git invocation actually ran in.
        assert (
            _lib._leading_cd_dir("git commit -m x && cd /a", "/cwd") is None
        )

    def test_cd_dash_oldpwd_is_rejected(self):
        # `cd -` returns to $OLDPWD, which this process cannot know.
        assert _lib._leading_cd_dir("cd - && git commit -m x", "/cwd") is None

    def test_dollar_var_dir_is_rejected(self):
        assert _lib._leading_cd_dir("cd $HOME && git commit -m x", "/cwd") is None

    def test_backtick_in_dir_is_rejected(self):
        assert (
            _lib._leading_cd_dir("cd `echo /a` && git commit -m x", "/cwd") is None
        )

    def test_tilde_dir_is_expanduser_resolved(self, monkeypatch, tmp_path):
        home = tmp_path / "home"
        home.mkdir()
        monkeypatch.setenv("HOME", str(home))
        assert _lib._leading_cd_dir("cd ~/x && git commit -m x", "/cwd") == str(
            home / "x"
        )

    def test_relative_dir_joins_against_cwd(self):
        assert (
            _lib._leading_cd_dir("cd sub && git commit -m x", "/base")
            == "/base/sub"
        )

    def test_quoted_dir_with_spaces_is_unquoted(self):
        assert (
            _lib._leading_cd_dir('cd "/a b" && git commit -m x', "/cwd")
            == "/a b"
        )

    def test_nonexistent_dir_is_still_returned_deliberately(self, tmp_path):
        # DELIBERATE (plan-review residual note 2, #nnnn): with `&&` the
        # real shell runs NOTHING after a failed `cd` — there is no live
        # command to have targeted the wrong repo. Returning the (bogus)
        # dir here is harmless: the caller's own repo_root resolution then
        # fails on this nonexistent path and degrades to the no-repo path
        # (an allow over a command that executes nothing), never a wrong
        # cross-repo resolution. This is NOT a bug; it is documented and
        # pinned so a future "fix" doesn't quietly special-case a real
        # filesystem check into a function that must never do I/O to decide
        # its own contract.
        bogus = str(tmp_path / "does" / "not" / "exist")
        assert _lib._leading_cd_dir(f"cd {bogus} && git commit -m x", "/cwd") == bogus

    def test_no_cd_prefix_returns_none(self):
        assert _lib._leading_cd_dir("git commit -m x", "/cwd") is None

    def test_empty_command_returns_none(self):
        assert _lib._leading_cd_dir("", "/cwd") is None


class TestEffectiveGitCwd:
    def test_cd_prefix_alone_sets_the_base(self):
        assert (
            _lib.effective_git_cwd("cd /repoB && git commit -m x", "/repoA")
            == "/repoB"
        )

    def test_dash_c_on_the_git_segment_wins_over_the_cd_prefix(self):
        # A `-C` on the git invocation itself always wins for THAT segment —
        # composing in this order (cd prefix, then -C) means an explicit -C
        # is the more specific instruction and must not be overridden by a
        # preceding cd.
        assert (
            _lib.effective_git_cwd(
                "cd /a && git -C /y commit -m x", "/cwd"
            )
            == "/y"
        )

    def test_relative_dash_c_resolves_against_the_cd_prefix_base(self):
        # A relative `-C` path composes against the cd-established base, not
        # the raw event cwd — the cd already moved the frame the rest of the
        # command operates from.
        assert (
            _lib.effective_git_cwd(
                "cd /a && git -C rel commit -m x", "/cwd"
            )
            == "/a/rel"
        )

    def test_no_cd_no_dash_c_falls_back_to_cwd_unchanged(self):
        assert _lib.effective_git_cwd("git commit -m x", "/cwd") == "/cwd"

    def test_unsafe_cd_join_falls_back_to_cwd_not_the_unsafe_dir(self):
        # A `;`-joined cd is rejected by _leading_cd_dir (see
        # TestLeadingCdDir); effective_git_cwd's caller-facing contract is
        # that this degrades to plain `cwd`, bit-for-bit today's pre-#nnnn
        # behavior, never a silent guess at the unsafe dir.
        assert (
            _lib.effective_git_cwd("cd /a; git commit -m x", "/cwd") == "/cwd"
        )

    def test_a_cd_with_a_quoted_variable_keeps_the_legacy_fallback(self):
        # The legacy contract for a dir the walk cannot read: the session cwd (resolve_git_cwd marks it unresolved).
        assert _lib.effective_git_cwd('cd "$X" && git commit -m x', "/cwd") == "/cwd"


def _nest_bash_c(depth: int, inner: str) -> str:
    """`inner` wrapped in `depth` levels of `bash -c '...'`."""
    for _ in range(depth):
        inner = "bash -c " + shlex.quote(inner)
    return inner


class TestEffectiveGitCwdFollowsTheCommit:
    """#nnnn part a: the directory a commit runs in is read from the segment that carries it, through a
    wrapper's chdir, a nested body and every join, never from the first `-C` anywhere in the command."""

    @pytest.mark.parametrize(
        "cmd, want",
        [
            # wrapper chdir, which the old reader never saw
            ("env -C /o git commit -m x", "/o"),
            ("env --chdir=/o git commit -m x", "/o"),
            ("env -C/o git commit -m x", "/o"),
            ("env -i -C /o git commit -m x", "/o"),
            ("sudo -D /o git commit -m x", "/o"),
            ("sudo --chdir=/o git commit -m x", "/o"),
            ("sudo -u ci -D /o git commit -m x", "/o"),
            ("env -C sub git commit -m x", "/session/sub"),
            ("env -C /a env -C b git commit -m x", "/a/b"),  # a second wrapper runs inside the first one's dir
            ("env -C /a -C /o git commit -m x", "/o"),  # the same wrapper: the last -C wins, as env reads it
            ("env -C /o git -C sub commit -m x", "/o/sub"),
            # a nested body is its own shell
            ("bash -c 'cd /o && git commit -m x'", "/o"),
            ("bash -c 'git -C /o commit -m x'", "/o"),
            ("env -C /o bash -c 'git commit -m x'", "/o"),
            ("eval 'cd /o && git commit -m x'", "/o"),
            ("sh -c 'cd sub && git commit -m x'", "/session/sub"),
            (_nest_bash_c(3, "git -C /o commit -m x"), "/o"),
            # git's own global options: only those before the subcommand are a directory
            ("git commit -C HEAD -- a.py", "/session"),
            ("git commit -m x -C HEAD -- a.py", "/session"),
            ("git log -C 5 -1 && git commit -m x -- a.py", "/session"),
            ("git -c core.editor=true -C /o commit -m x", "/o"),
            ("git --git-dir=/g -C /o commit -m x", "/o"),
            ("git --git-dir /g -C /o commit -m x", "/o"),
            ("git --no-pager -C /o commit -m x", "/o"),
            ("git -C /o -c user.name=x commit -m x", "/o"),
            ("git -C /x -C sub commit -m x", "/x/sub"),  # successive -C compose, as git applies them
            ("git -C a -C b commit -m x", "/session/a/b"),
            # the segment that carries the commit decides, not the first one
            ("git -C /a status && git -C /b commit -m x", "/b"),
            ("cd /a && git status && cd /b && git commit -m x", "/b"),
            ("git -C /a status && git commit -m x", "/session"),
            ("cd /a && git -C /y status && git commit -m x", "/a"),
            ("cd /a && git commit -m x && cd /b && git status", "/a"),
            ("git -C /a log && git -C /o commit -m x && git -C /b status", "/o"),
        ],
    )
    def test_resolves_the_directory_the_commit_runs_in(self, cmd, want):
        assert _lib.effective_git_cwd(cmd, "/session") == want

    @pytest.mark.parametrize(
        "cmd",
        [
            'env -C "$X" git commit -m x',
            'sudo -D "$X" git commit -m x',
            'git -C "$X" commit -m x',
            "git -C /a commit -m x && git -C /b commit -m y",
        ],
    )
    def test_an_unreadable_directory_falls_back_to_the_session_cwd(self, cmd):
        assert _lib.effective_git_cwd(cmd, "/session") == "/session"

    def test_the_legacy_cd_prefix_base_survives_when_the_command_is_unresolved(self):
        # `cd /a &&` then a commit whose own -C cannot be read: the fallback is the old reader's base, /a.
        assert _lib.effective_git_cwd('cd /a && git -C "$X" commit -m x', "/session") == "/a"


class TestUnwrapCommandChdir:
    """#nnnn part a: `unwrap_command_chdir` is `unwrap_command` plus the directory each wrapper moves to."""

    @pytest.mark.parametrize(
        "tokens, argv, chdirs",
        [
            (["env", "-C", "/o", "git", "commit"], ["git", "commit"], ["/o"]),
            (["env", "--chdir=/o", "git"], ["git"], ["/o"]),
            (["env", "-C/o", "git"], ["git"], ["/o"]),
            (["sudo", "-u", "ci", "-D", "/o", "git", "commit"], ["git", "commit"], ["/o"]),
            (["sudo", "--chdir", "/o", "git"], ["git"], ["/o"]),
            (["env", "-C", "/a", "-C", "/o", "git"], ["git"], ["/o"]),
            (["env", "-C", "/a", "env", "-C", "b", "git"], ["git"], ["/a", "b"]),
            (["sudo", "-C", "3", "git"], ["git"], []),  # sudo -C is close-from, not a directory
            (["nice", "-n", "5", "git", "commit"], ["git", "commit"], []),
            (["git", "commit"], ["git", "commit"], []),
            (["env", "-C"], [], [None]),  # a missing value is unreadable, not skipped
        ],
    )
    def test_returns_the_program_and_each_wrappers_directory(self, tokens, argv, chdirs):
        assert _lib.unwrap_command_chdir(tokens) == (argv, chdirs)

    def test_a_command_flag_keeps_the_directories_read_before_it(self):
        argv, chdirs = _lib.unwrap_command_chdir(["env", "-C", "/o", "-S", "git commit -m x"])
        assert argv[:2] == ["sh", "-c"] and chdirs == ["/o"]

    @pytest.mark.parametrize(
        "tokens",
        [
            ["env", "-C", "/o", "git", "commit"],
            ["sudo", "-u", "ci", "git", "stash"],
            ["{", "env", "FOO=1", "nice", "git", "push"],
            ["coproc", "N", "{", "git", "stash", ";", "}"],
            ["timeout", "5", "env", "-C", "/o", "git"],
            ["env", "-S", "git stash"],
            [],
        ],
    )
    def test_the_argv_is_always_what_unwrap_command_returns(self, tokens):
        assert _lib.unwrap_command_chdir(list(tokens))[0] == _lib.unwrap_command(list(tokens))


class TestResolveGitCwd:
    """#nnnn part a: `resolve_git_cwd(command, cwd) -> (path, resolved)`. `resolved` is False when the directory
    a commit runs in cannot be read from the command text; the dispatcher then denies it (unresolvable-commit-cwd)."""

    @pytest.mark.parametrize(
        "cmd, want",
        [
            ("git commit -m x", "/session"),
            ("ls -la", "/session"),
            ("", "/session"),
            ("cd /o && git commit -m x", "/o"),
            ("cd /o && git add f && git commit -m x", "/o"),
            ("cd /a && cd /b && git commit -m x", "/b"),
            ("cd sub && git commit -m x", "/session/sub"),
            ("cd -P /o && git commit -m x", "/o"),
            ("cd -- /o && git commit -m x", "/o"),
            ("cd /o 2>&1 && git commit -m x", "/o"),  # the & of a redirect is not a background operator
            ("cd /o &&\n git commit -m x", "/o"),  # a newline after && continues the list
            ("cd /o >/dev/null && git commit -m x", "/o"),  # a redirect is not a second operand of cd
            ("cd /o > out.txt && git commit -m x", "/o"),
            ("cd /o &>/dev/null && git commit -m x", "/o"),  # `&>` is a redirect, not a background operator
            ("cd /o >&2 && git commit -m x", "/o"),
            ("git -C /o commit -m \"$(date)\"", "/o"),  # a substitution inside quotes is part of one word
            ("env -C /o git commit -m x", "/o"),
            ("(cd /o && git commit -m x)", "/o"),
            ("{ cd /o && git commit -m x; }", "/o"),
            ("bash -c 'cd /o && git commit -m x'", "/o"),
            # an eval runs in the CURRENT shell: its cd moves the shell the commit runs in (#nnnn review)
            ("eval 'cd /o' && git commit -m x", "/o"),
            ("eval cd /o && git commit -m x", "/o"),
            ("eval -- 'cd /o' && git commit -m x", "/o"),
            ("eval 'cd /a' && eval 'cd b' && git commit -m x", "/a/b"),
            ("eval 'cd /a' && cd /b && git commit -m x", "/b"),
            ("eval 'echo hi' && git commit -m x", "/session"),
            ("eval 'git -C /o status' && git commit -m x", "/session"),  # a git -C moves nothing
            # a cd that cannot reach the commit
            ("bash -c 'cd /o' && git commit -m x", "/session"),  # a shell body is a subshell
            ("echo 'cd /o' | xargs eval && git commit -m x", "/session"),
            ("eval 'cd /o' | cat && git commit -m x", "/session"),  # a piped eval runs in a subshell
            ("(cd /o && git status) && git commit -m x", "/session"),
            ("(cd /o); git commit -m x", "/session"),
            ("cd /o | git commit -m x", "/session"),
            ("cd /o & git commit -m x", "/session"),
            # a cd that cannot change where the commit runs
            ("cd /session; git commit -m x", "/session"),
            ("cd /o; git -C /abs commit -m x", "/abs"),  # both branches of the join reach the same directory
            # the same repo twice
            ("git -C /o commit -m x && git -C /o commit -m y", "/o"),
            ("cd /o && git commit -m x && git commit -m y", "/o"),
            # no commit: any git segment says where
            ("git -C /o status", "/o"),
            ("git -C /o status && git -C /o log", "/o"),
        ],
    )
    def test_resolved(self, cmd, want):
        assert _lib.resolve_git_cwd(cmd, "/session") == (want, True)

    # #nnnn part a, B1: a cd that may never have run must not read as a move.
    @pytest.mark.parametrize(
        "cmd",
        [
            # (a) a cd after `||` is skipped when the left side succeeds, and a later `&&` still runs the commit
            "true || cd /tmp && git commit -m x -- a.py",
            "[ -d x ] || cd /tmp && git commit -m x -- a.py",
            "git status || cd /tmp && git commit -m x -- a.py",
            "true || eval 'cd /tmp' && git commit -m x -- a.py",
            "true ||\ncd /tmp && git commit -m x -- a.py",
            "true && cd /tmp || cd /var && git commit -m x -- a.py",  # the commit runs in /tmp when the first cd ran
            "cd /a || cd /b && git commit -m x -- a.py",
            "true || cd /a && git add a.py && git commit -m x -- a.py",
        ],
    )
    def test_a_cd_after_or_keeps_the_directory_before_it_as_a_candidate(self, cmd):
        path, resolved = _lib.resolve_git_cwd(cmd, "/session")
        assert resolved is False, cmd

    def test_a_cd_after_or_that_a_later_cd_overrides_is_resolved(self):
        # `true || cd /a && cd /b`: the second cd runs on both paths
        assert _lib.resolve_git_cwd("true || cd /a && cd /b && git commit -m x", "/session") == ("/b", True)
        # a subshell on the right of the `||` cannot move the parent
        assert _lib.resolve_git_cwd("true || (cd /a) && git commit -m x", "/session") == ("/session", True)

    # #nnnn part a, B1: the Bash tool runs zsh, where the LAST command of a pipeline runs in the current shell
    # (bash runs it in a subshell). The target is a candidate beside the directory in force, so the commit is unresolved.
    @pytest.mark.parametrize(
        "cmd",
        [
            "true | cd /o && git commit -m x -- a.py",
            "echo x | cat | cd /o && git commit -m x -- a.py",
            "true | eval 'cd /o' && git commit -m x -- a.py",
            "true | eval cd /o && git commit -m x -- a.py",
            "true | pushd /o && git commit -m x -- a.py",
            "true | cd /o; git commit -m x -- a.py",
            "repeat 1 cd /o && git commit -m x -- a.py",
            "repeat 2 cd sub && git commit -m x -- a.py",
        ],
    )
    def test_a_cd_at_the_tail_of_a_pipeline_or_under_repeat_is_unresolved(self, cmd):
        assert _lib.resolve_git_cwd(cmd, "/session")[1] is False, cmd

    @pytest.mark.parametrize(
        "cmd",
        [
            "cd /o | git commit -m x",  # the cd is the head of the pipe: a subshell in both shells
            "true | cd /o | cat && git commit -m x",  # a middle command is a subshell in both shells
            "true | cd /o & git commit -m x",  # backgrounded
            "(true | cd /o) && git commit -m x",  # the parentheses confine it
            "true | cd /o && cd /p && git commit -m x",  # a later cd decides it on both readings
        ],
    )
    def test_a_cd_that_no_shell_runs_here_keeps_the_directory(self, cmd):
        path, resolved = _lib.resolve_git_cwd(cmd, "/session")
        assert resolved and path in ("/session", "/p"), cmd

    # #nnnn part a, review round 5: a compound command that a `|` or `&` follows runs as one subshell, so a cd inside
    # it moves nothing. The `|` sits next to the closer, not next to the cd, and the per-segment rule did not see it.
    @pytest.mark.parametrize(
        "cmd",
        [
            "{ cd /o && true } | cat && git commit -m x",
            "{ cd /o && true } > /dev/null | cat && git commit -m x",
            "{ cd /o && true } 2>&1 | cat && git commit -m x",
            "for i (1) { cd /o && true } | cat && git commit -m x",
            "git -C /o status && { cd /o && true } | cat && git commit -m x",
            "{ { cd /o && true } } | cat && git commit -m x",
            "if true; then cd /o && true; fi | cat && git commit -m x",
            "while true; do cd /o && true; done | cat && git commit -m x",
            "until false; do cd /o && true; done | cat && git commit -m x",
            "case x in x) cd /o && true;; esac | cat && git commit -m x",
            "{ cd /o && true } & git commit -m x",
            "{ cd /o; } & git commit -m x",
            "{ cd /o && true; } | cat; git commit -m x",
            "time { cd /o && true } | cat && git commit -m x",
            "{ eval 'cd /o' && true } | cat && git commit -m x",
        ],
    )
    def test_a_cd_inside_a_group_that_a_pipe_or_ampersand_follows_moves_nothing(self, cmd):
        assert _lib.resolve_git_cwd(cmd, "/session") == ("/session", True), cmd

    @pytest.mark.parametrize(
        "cmd",
        [
            "cat | { cd /o && true } && git commit -m x",  # the tail of a pipeline: zsh ran it in this shell
            "cat | { true; cd /o && true } && git commit -m x",
            "cat | if true; then cd /o && true; fi && git commit -m x",
            "() { cd /o && true } | cat && git commit -m x",  # an anonymous function: where it lands is unknowable
        ],
    )
    def test_a_cd_inside_a_group_at_the_tail_of_a_pipeline_is_unresolved(self, cmd):
        assert _lib.resolve_git_cwd(cmd, "/session")[1] is False, cmd

    @pytest.mark.parametrize(
        "cmd, want",
        [
            ("{ cd /o && true } && git commit -m x", "/o"),  # no pipe: the group runs here
            ("{ cd /o && true } | cat; cd /p && git commit -m x", "/p"),
            ('echo "x } y" | cat && cd /o && git commit -m x', "/o"),  # a quoted brace is not a closer
            ("{ cd /o && git commit -m x; } | cat", "/o"),  # the commit INSIDE the subshell runs in /o
        ],
    )
    def test_a_group_with_no_pipe_after_it_or_a_commit_inside_it_keeps_its_directory(self, cmd, want):
        assert _lib.resolve_git_cwd(cmd, "/session") == (want, True), cmd

    def test_an_anonymous_function_that_holds_a_cd_word_is_opaque(self):
        def defines(cmd):
            return _lib._defines_function(_lib._cwd_items(cmd))

        assert defines("() { cd /o; }")
        assert defines("true && () { cd /o; }")
        assert not defines("echo (x)")

    @pytest.mark.parametrize(
        "cmd, want",
        [
            ("noglob cd /o && git commit -m x", "/o"),
            ("nocorrect cd /o && git commit -m x", "/o"),
            ("- cd /o && git commit -m x", "/o"),
            ("noglob git -C /o commit -m x", "/o"),
            ("repeat 1 git -C /o commit -m x", "/o"),
        ],
    )
    def test_zsh_precommand_modifiers_run_their_command_in_this_shell(self, cmd, want):
        assert _lib.resolve_git_cwd(cmd, "/session") == (want, True)

    # #nnnn part a, B1 round 3: the zsh prefix words are read once, in the shared unwrap, so every gate sees them.
    @pytest.mark.parametrize(
        "tokens, want",
        [
            (["noglob", "git", "stash"], ["git", "stash"]),
            (["nocorrect", "git", "stash"], ["git", "stash"]),
            (["-", "git", "stash"], ["git", "stash"]),
            (["repeat", "1", "git", "stash"], ["git", "stash"]),
            (["repeat", "20", "git", "push"], ["git", "push"]),
            (["repeat", "-1", "git", "stash"], ["git", "stash"]),  # a count is never read as a flag
            (["command", "noglob", "git", "stash"], ["git", "stash"]),
            (["noglob", "command", "git", "stash"], ["git", "stash"]),
            (["noglob", "env", "-C", "/x", "git", "stash"], ["git", "stash"]),
            (["noglob", "nocorrect", "-", "repeat", "2", "noglob", "git", "stash"], ["git", "stash"]),
            (["echo", "noglob", "git"], ["echo", "noglob", "git"]),  # only in command position
        ],
    )
    def test_zsh_prefix_words_are_unwrapped(self, tokens, want):
        assert _lib.unwrap_command(list(tokens)) == want

    def test_repeat_is_named_as_a_launcher_and_noglob_is_not(self):
        argv, _dirs, names = _lib.unwrap_command_launchers(["noglob", "repeat", "2", "cd", "a"])
        assert argv == ["cd", "a"] and names == ["repeat"]

    # B2 round 3: zsh has more ways to change the directory than cd, pushd, popd and eval.
    @pytest.mark.parametrize(
        "cmd, want",
        [
            ("chdir /o && git commit -m x", "/o"),  # zsh's builtin synonym for cd
            ("builtin chdir /o && git commit -m x", "/o"),
            ("noglob chdir /o && git commit -m x", "/o"),
            ("eval 'chdir /o' && git commit -m x", "/o"),
            ("env chdir /o && git commit -m x", "/session"),  # a child process moves nothing
        ],
    )
    def test_chdir_is_read_like_cd(self, cmd, want):
        assert _lib.resolve_git_cwd(cmd, "/session") == (want, True)

    @pytest.mark.parametrize(
        "cmd",
        [
            "true | chdir /o && git commit -m x -- a.py",
            "repeat 2 chdir sub && git commit -m x -- a.py",
            "function f { cd /o; }; f && git commit -m x -- a.py",
            "function f { chdir /o; }; f && git commit -m x -- a.py",
            "f() { cd /o; }; f && git commit -m x -- a.py",
            "f () { pushd /o; } && f && git commit -m x -- a.py",
            "emulate sh -c 'cd /o' && git commit -m x -- a.py",
            "emulate -R zsh -c 'cd /o' && git commit -m x -- a.py",
            "source x.sh && git commit -m x -- a.py",
            ". ./x.sh && git commit -m x -- a.py",
            "noglob source x.sh && git commit -m x -- a.py",
            "true | source x.sh && git commit -m x -- a.py",
            "bash -c 'source x.sh && git commit -m x -- a.py'",
        ],
    )
    def test_a_directory_change_the_walk_cannot_read_is_unresolved(self, cmd):
        assert _lib.resolve_git_cwd(cmd, "/session")[1] is False, cmd

    # #nnnn part a, review round 4: zsh drops a backslash-newline pair wherever it stands (even inside a word),
    # so each of these is the same command as its joined form. `_split_segments` took the pair as a newline, the
    # segment holding the cd came out untokenizable, and the walk skipped it without a word: ('/session', True).
    @pytest.mark.parametrize(
        "cmd, want",
        [
            ("cd \\\n/o && git commit -m x -- a.py", "/o"),
            ("c\\\nd /o && git commit -m x -- a.py", "/o"),
            ("cd /o \\\n&& git commit -m x -- a.py", "/o"),
            ("cd /o \\\n; git commit -m x -- a.py", None),  # `;` after a cd: the cd may have failed
            ("git comm\\\nit -m x -- a.py", "/session"),
            ("git -C \\\n/o commit -m x -- a.py", "/o"),
            ('cd "/o" \\\n&& git commit -m "a \\\nb" -- a.py', "/o"),  # a pair inside double quotes is dropped too
            ("bash -c 'cd /o \\\n&& git commit -m x -- a.py'", "/o"),  # in a nested body
            ("eval 'cd \\\n/o' && git commit -m x -- a.py", "/o"),
        ],
    )
    def test_a_backslash_newline_is_dropped_before_the_walk(self, cmd, want):
        got = _lib.resolve_git_cwd(cmd, "/session")
        if want is None:
            assert got[1] is False, cmd
        else:
            assert got == (want, True), cmd

    def test_a_backslash_newline_inside_single_quotes_is_kept(self):
        # `cd '/o\<nl>x'` names a directory with a backslash and a newline in it: not a line continuation
        got = _lib.resolve_git_cwd("cd '/o\\\nx' && git commit -m x -- a.py", "/session")
        assert got == ("/o\\\nx", True)

    @pytest.mark.parametrize(
        "cmd",
        [
            "cd 'unterminated && git commit -m x -- a.py",  # the segment that carries the commit cannot be read
            "pushd '/o && git commit -m x -- a.py",
            "eval cd '/o && git commit -m x -- a.py",
            "source 'x.sh && git commit -m x -- a.py",
            "true | cd '/o && git commit -m x -- a.py",
        ],
    )
    def test_a_segment_that_cannot_be_tokenized_but_holds_a_cd_word_is_an_unknown_directory(self, cmd):
        assert _lib.resolve_git_cwd(cmd, "/session")[1] is False, cmd

    @pytest.mark.parametrize(
        "cmd",
        [
            "echo \\; git commit -m x -- a.py",  # an escaped `;` is an argument of echo: no commit runs at all
            "(cd /o) && git commit -m x -- a.py",  # a confined cd cannot move the parent
        ],
    )
    def test_an_untokenizable_segment_that_cannot_move_the_shell_keeps_the_directory(self, cmd):
        assert _lib.resolve_git_cwd(cmd, "/session") == ("/session", True), cmd

    # zsh's `functions` array defines a function without the `function` keyword or `f()`; the body runs in the current
    # shell when the function is called.
    @pytest.mark.parametrize(
        "cmd",
        [
            "functions[f]='cd /o'; f && git commit -m x -- a.py",
            "functions[f]='chdir /o'; f && git commit -m x -- a.py",
            "functions+=(f 'cd /o'); f && git commit -m x -- a.py",
            "functions=(f 'cd /o'); f && git commit -m x -- a.py",
            "functions[f]=cd\\ /o; f && git commit -m x -- a.py",
            "true && functions[f]='pushd /o'; f && git commit -m x -- a.py",
            "bash -c \"functions[f]='cd /o'; f && git commit -m x -- a.py\"",
            # round 6, C: the body is a string the walk never judges, so no body makes the assignment an ordinary shape
            "functions[f]='echo hi'; f && git commit -m x -- a.py",
        ],
    )
    def test_a_function_defined_through_the_functions_array_is_unresolved(self, cmd):
        assert _lib.resolve_git_cwd(cmd, "/session")[1] is False, cmd

    @pytest.mark.parametrize(
        "cmd",
        [
            "echo functions; git commit -m x -- a.py",  # the word alone defines nothing
            "echo $functions[f]; git commit -m x -- a.py",  # a read of the table, not an assignment
        ],
    )
    def test_the_word_functions_without_an_assignment_keeps_the_directory(self, cmd):
        assert _lib.resolve_git_cwd(cmd, "/session") == ("/session", True), cmd

    # #nnnn part a, round 5 (security): in zsh the bare `]]` that closes a `[[` ends the condition, so a body keyword,
    # a brace or a bare command can follow it with no separator. Verified in zsh 5.9 (`zsh -fc`):
    # `if [[ 1 ]] then cd ../o; fi && pwd` prints the target. The segmenter used to keep the rest of the line as
    # arguments of `[[`, the walk read the program as `if`/`[[`, never saw the `cd` and called the session directory
    # resolved (red before: resolve_git_cwd returned ("/session", True) for every row).
    @pytest.mark.parametrize(
        "cmd",
        [
            "if [[ 1 ]] then cd /o; fi && git commit -m x -- a.py",
            "if [[ 1 ]] { cd /o }; git commit -m x -- a.py",
            "if [[ 1 ]] cd /o; git commit -m x -- a.py",
            "while [[ 1 ]] do cd /o; break; done; git commit -m x -- a.py",
            "while [[ 1 ]] { cd /o; break }; git commit -m x -- a.py",
            "until [[ 0 == 1 ]] { cd /o; break }; git commit -m x -- a.py",
            "if ! [[ 0 ]] then cd /o; fi; git commit -m x -- a.py",
            "true | if [[ 1 ]] then cd /o; fi && git commit -m x -- a.py",
            "if [[ 0 ]] then true; elif [[ 1 ]] then pushd /o; fi; git commit -m x -- a.py",
            "if [[ -z $(cd /q; pwd) ]] then cd /o; fi; git commit -m x -- a.py",  # a `;` inside the condition
            "if [[ 1 ]] then eval 'cd /o'; fi && git commit -m x -- a.py",
            "if [[ 1 ]] then source x.sh; fi && git commit -m x -- a.py",
        ],
    )
    def test_a_cd_after_a_closed_double_bracket_condition_is_not_hidden(self, cmd):
        assert _lib.resolve_git_cwd(cmd, "/session")[1] is False, cmd

    @pytest.mark.parametrize(
        "cmd",
        [
            "if true { cd /o }; git commit -m x -- a.py",  # same class without `[[`: the cd is behind a brace
            "while true { cd /o; break }; git commit -m x -- a.py",
            "if { true } cd /o; git commit -m x -- a.py",
            "if true { pushd /o }; git commit -m x -- a.py",
            "if true { . x.sh }; git commit -m x -- a.py",
        ],
    )
    def test_a_mover_behind_a_brace_after_a_condition_makes_the_directory_unknown(self, cmd):
        """The general fallback: a cd-like word in command position that was not read as the segment's program."""
        assert _lib.resolve_git_cwd(cmd, "/session")[1] is False, cmd

    # #nnnn part a, round 6 (security): the round-5 hidden-mover fallback `continue`d past the whole segment, so a
    # commit inside its nested body never reached the report and the no-commit branch returned (cwd, True). Words
    # after a `-c` body are only `$0`/`$1`; `bash -c 'cd /o && git commit ...' then cd` commits in /o.
    @pytest.mark.parametrize(
        "cmd, where",
        [
            ("bash -c 'cd /o && git commit -m x -- a.py' then cd", "/o"),
            ("env -C /o sh -c 'git commit -m x -- a.py' do cd", "/o"),
            ("sh -c 'cd /o && git commit -m x -- a.py' { .", "/o"),
        ],
    )
    def test_a_commit_in_a_body_followed_by_hidden_mover_words_is_still_read(self, cmd, where):
        assert _lib.resolve_git_cwd(cmd, "/session") == (where, True), cmd

    def test_a_commit_segment_with_trailing_mover_words_is_unresolved(self):
        assert _lib.resolve_git_cwd("cd /o; git commit -m x -- a.py then cd", "/session")[1] is False

    @pytest.mark.parametrize(
        "cmd",
        [
            "bash -c 'cd /o && git commit -m x' then cd",
            "git commit -m x -- a.py then cd",
            "if [[ 1 ]] then git commit -m x; fi",
        ],
    )
    def test_the_walk_reports_every_commit_the_segmenter_reads(self, cmd):
        """Structural invariant: when `git_segments` holds a commit the walk recorded none of, the answer is
        unresolved, so no skipped-segment path can fail open."""
        assert any(len(a) > 1 and a[1] == "commit" for a in _lib.git_segments(cmd)), cmd
        rep = _lib._CwdReport()
        _lib._walk_cwd(cmd, frozenset({"/session"}), 0, rep)
        assert rep.commits, cmd

    def test_the_invariant_makes_a_walk_that_skipped_a_commit_unresolved(self, monkeypatch):
        monkeypatch.setattr(_lib, "_walk_cwd", lambda command, start, depth, rep: (start, frozenset()))
        assert _lib.resolve_git_cwd("git commit -m x -- a.py", "/session")[1] is False
        assert _lib.resolve_git_cwd("git status", "/session") == ("/session", True)

    # #nnnn part a, round 6: a dynamic program word or an `eval` of an expansion. In zsh `X=cd; $X ../o; pwd`
    # prints the target; the walk skipped an unknown program and read `eval $X` as a body of one unknown word.
    @pytest.mark.parametrize(
        "cmd",
        [
            "X='cd /o'; eval $X; git commit -m x -- a.py",
            'X=\'cd /o\'; eval "$X"; git commit -m x -- a.py',
            "X=cd; $X /o; git commit -m x -- a.py",
            "X=cd; ${X} /o; git commit -m x -- a.py",
            'X=cd; "$X" /o; git commit -m x -- a.py',
            "$(echo cd) /o; git commit -m x -- a.py",
            "`echo cd` /o; git commit -m x -- a.py",
            "X=cd; ${=X} /o; git commit -m x -- a.py",
            "X=d; c$X /o; git commit -m x -- a.py",
            "if [[ 1 ]] then $X /o; fi; git commit -m x -- a.py",
            "true | $X /o && git commit -m x -- a.py",
        ],
    )
    def test_a_dynamic_program_or_eval_of_an_expansion_makes_the_directory_unknown(self, cmd):
        assert _lib.resolve_git_cwd(cmd, "/session")[1] is False, cmd

    @pytest.mark.parametrize(
        "cmd",
        [
            "echo $HOME; git commit -m x -- a.py",  # an expansion in an ARGUMENT
            'git commit -m "cost $5 `date`" -- a.py',
            "eval 'echo $HOME'; git commit -m x -- a.py",  # a single-quoted eval body is literal text
            "$HOME/bin/tool run; git commit -m x -- a.py",  # a path names a program, never the builtin cd
            'x=$(pwd); git commit -m x -- a.py',
            "git commit -m 'run $X /o and eval $Y' -- a.py",
        ],
    )
    def test_expansions_that_cannot_move_the_shell_keep_the_directory(self, cmd):
        assert _lib.resolve_git_cwd(cmd, "/session") == ("/session", True), cmd

    def test_eval_of_a_literal_cd_still_follows_it(self):
        assert _lib.resolve_git_cwd("eval 'cd /o' && git commit -m x -- a.py", "/session") == ("/o", True)

    # #nnnn part a, round 7, B1 (security): the round-5 fallback was positional (a mover directly behind `]]`, `{`,
    # `then`, ...). A redirection word, a glued brace or a trap body put the mover where it did not look. Each row moves
    # the zsh 5.9 shell (verified with `zsh -fc`) and came back ("/session", True) before the fix.
    @pytest.mark.parametrize(
        "cmd",
        [
            "2>/dev/null pushd /o && git commit -m x -- a.py",
            "2>/dev/null source x.sh && git commit -m x -- a.py",
            "if [[ 1 ]] then 2>/dev/null cd /o; fi && git commit -m x -- a.py",
            "if true; then 2>/dev/null cd /o; fi; git commit -m x -- a.py",
            "if true { 2>/dev/null cd /o }; git commit -m x -- a.py",
            "if true { &>/dev/null cd /o }; git commit -m x -- a.py",
            "if true { 2>&1 cd /o }; git commit -m x -- a.py",
            "if true { noglob cd /o }; git commit -m x -- a.py",
            "if true { builtin cd /o }; git commit -m x -- a.py",
            "if true { X=1 cd /o }; git commit -m x -- a.py",
            "{cd /o;} && git commit -m x -- a.py",
            "true; {cd /o}; git commit -m x -- a.py",
            "if true; then {cd /o}; fi; git commit -m x -- a.py",
            "trap 'cd /o' DEBUG; git commit -m x -- a.py",
            "trap 'cd /o' ZERR; git commit -m x -- a.py",
            "trap 'cd /o' ERR; cd /session; git commit -m x -- a.py",  # a later cd does not undo the trap
            'trap "pushd /o" DEBUG; git commit -m x -- a.py',
            "trap 'eval \"cd /o\"' DEBUG; git commit -m x -- a.py",
            "trap '$X' DEBUG; git commit -m x -- a.py",
            "TRAPDEBUG() { cd /o }; git commit -m x -- a.py",
        ],
    )
    def test_a_mover_behind_a_redirection_a_glued_brace_or_a_trap_makes_the_directory_unknown(self, cmd):
        assert _lib.resolve_git_cwd(cmd, "/session")[1] is False, cmd

    @pytest.mark.parametrize(
        "cmd, want",
        [
            ("2>/dev/null cd /o && git commit -m x -- a.py", "/o"),
            (">/dev/null cd /o && git commit -m x -- a.py", "/o"),
            ("2>&1 cd /o && git commit -m x -- a.py", "/o"),
            ("&>/dev/null cd /o && git commit -m x -- a.py", "/o"),
            ("</dev/null cd /o && git commit -m x -- a.py", "/o"),
            ("> /dev/null cd /o && git commit -m x -- a.py", "/o"),
            ("2>/dev/null FOO=1 cd /o && git commit -m x -- a.py", "/o"),
            ("FOO=1 2>/dev/null cd /o && git commit -m x -- a.py", "/o"),
            ("2>/dev/null eval 'cd /o' && git commit -m x -- a.py", "/o"),
            (">/dev/null noglob cd /o && git commit -m x -- a.py", "/o"),
            ("FOO=1 noglob cd /o && git commit -m x -- a.py", "/o"),
            ("FOO=1 ! cd /o && git commit -m x -- a.py", "/o"),
            (">/dev/null ! cd /o && git commit -m x -- a.py", "/o"),
            (">/dev/null - cd /o && git commit -m x -- a.py", "/o"),
            ("( {cd /o} ) && git commit -m x -- a.py", "/session"),
            # a brace group's commands are segments of their own (round 6), so a glued group reads like a spaced one
            ("{cd /o} && git commit -m x -- a.py", "/o"),
            ("{ cd /o} && git commit -m x -- a.py", "/o"),
            ("{eval 'cd /o'} && git commit -m x -- a.py", "/o"),
        ],
    )
    def test_a_redirection_before_a_plain_cd_is_read_as_that_cd(self, cmd, want):
        """The shared unwrap strips the redirection, so the cd it hid is read like any other (and a cd that is
        certain resolves; only the uncertain forms above are unresolved)."""
        assert _lib.resolve_git_cwd(cmd, "/session") == (want, True), cmd

    @pytest.mark.parametrize(
        "cmd",
        [
            "trap 'cd /o' EXIT; git commit -m x -- a.py",  # an EXIT trap runs after every command of the line
            "trap 'cd /o' 0; git commit -m x -- a.py",
            "trap 'rm -f \"$f\"' DEBUG; git commit -m x -- a.py",  # a body that holds no mover
            "trap - DEBUG; git commit -m x -- a.py",
            "trap -p; git commit -m x -- a.py",
            "trap; git commit -m x -- a.py",
            "git commit -m 'trap \"cd /o\" DEBUG' -- a.py",
            "echo '{cd /o}' && git commit -m x -- a.py",
            "git commit -m '{cd /o}' -- a.py",
            "echo {a,b} && git commit -m x -- a.py",
            "echo ${HOME} && git commit -m x -- a.py",
            "git commit -m x -- a.py 2>&1",
            "git commit -m x -- a.py 2>/dev/null && echo cd",
            "echo hi >/dev/null && git commit -m x -- a.py",
            "git status &>/dev/null; git commit -m x -- a.py",
            "git status 2>&1 | cat; git commit -m x -- a.py",
            "find . -exec echo {} + ; git commit -m x -- a.py",
            "awk '{print 1}' f; git commit -m x -- a.py",
            "{ echo hi; } && git commit -m x -- a.py",
            "{echo hi} && git commit -m x -- a.py",
        ],
    )
    def test_the_redirection_brace_and_trap_rules_do_not_wedge_commands_without_a_mover(self, cmd):
        assert _lib.resolve_git_cwd(cmd, "/session") == ("/session", True), cmd

    def test_the_shared_unwrap_strips_leading_redirections(self):
        assert _lib.unwrap_command(["2>/dev/null", "cd", "/o"]) == ["cd", "/o"]
        assert _lib.unwrap_command([">", "f", "git", "stash"]) == ["git", "stash"]
        assert _lib.unwrap_command(["2>&1", "FOO=1", "</dev/null", "git", "stash"]) == ["git", "stash"]
        assert _lib.unwrap_command(["&>", "f", "sudo", "2>/dev/null", "git", "stash"]) == ["git", "stash"]
        assert _lib.unwrap_command(["echo", ">f", "git"]) == ["echo", ">f", "git"]  # not leading: an argument

    def test_a_state_verb_behind_a_leading_redirection_is_surfaced_to_the_git_gates(self):
        assert ["git", "stash"] in _lib.git_segments("2>/dev/null git stash")
        assert ["git", "stash"] in _lib.git_segments(">/dev/null git stash")
        assert ["git", "stash"] in _lib.git_segments("{git stash}")  # the `}` is a segment of its own
        assert ["git", "checkout", "main"] in _lib.git_segments("if true; then {git checkout main}; fi")

    def test_the_segmenter_splits_a_glued_brace_group(self):
        # the opener ends its segment and the closer starts one (round 6), so every command inside is in command position
        assert _lib._split_segments("{cd /o} && git commit") == ["{", "cd /o", "}", "git commit"]
        assert _lib._split_segments("{ cd /o} && x") == ["{", "cd /o", "}", "x"]
        assert _lib._split_segments("then {cd /o}; fi") == ["then {", "cd /o", "}", "fi"]
        assert _lib._split_segments("{ echo ${x}}; ls") == ["{", "echo ${x}", "}", "ls"]
        # an argument brace, a quoted brace and a brace glued to a word are left alone
        assert _lib._split_segments("echo {a,b} x") == ["echo {a,b} x"]
        assert _lib._split_segments("echo '{cd /o}'") == ["echo '{cd /o}'"]
        assert _lib._split_segments("x={a}b") == ["x={a}b"]
        assert _lib._split_segments("awk '{print 1}' f") == ["awk '{print 1}' f"]

    def test_the_segmenter_splits_after_the_bare_closer_of_a_double_bracket(self):
        assert _lib._split_segments("if [[ 1 ]] then cd /o; fi") == ["if [[ 1 ]]", "then cd /o", "fi"]
        assert _lib._split_segments("while [[ a == b ]] { cd /o }") == ["while [[ a == b ]]", "{", "cd /o", "}"]
        # a `]]` followed by an operator, a redirect or the end splits nothing extra
        assert _lib._split_segments("[[ a ]] && cd /o") == ["[[ a ]]", "cd /o"]
        assert _lib._split_segments("[[ a ]]") == ["[[ a ]]"]
        # not in command position: an argument, a quoted word or a glob class is no condition
        assert _lib._split_segments("echo [[ a ]] b") == ["echo [[ a ]] b"]
        assert _lib._split_segments("echo '[[ a ]] b'") == ["echo '[[ a ]] b'"]
        assert _lib._split_segments("ls [[:space:]] x") == ["ls [[:space:]] x"]

    def test_a_state_verb_after_a_closed_double_bracket_is_surfaced_to_the_git_gates(self):
        """The same hole reached gates 1, 2 and 7 (the pre-existing bypass): `[[ 1 ]] git stash` was one segment
        whose program is `[[`."""
        assert ["git", "stash"] in _lib.git_segments("if [[ 1 ]] then git stash; fi")
        assert ["git", "stash"] in _lib.git_segments("if [[ 1 ]] git stash; fi")
        assert ["git", "checkout", "main"] in _lib.git_segments("while [[ 1 ]] { git checkout main; break }")

    @pytest.mark.parametrize(
        "cmd",
        [
            "git commit -m 'source cd then' -- a.py",  # words in a quoted message
            "git commit -m \"fix: cd { source } then do\" -- a.py",
            "git add source . && git commit -m x -- a.py",  # `source` and `.` as pathspecs
            "git add . && git commit -m x -- a.py",
            "echo cd; git commit -m x -- a.py",
            "[[ -d x ]] && git commit -m x -- a.py",
            "[[ -d x ]] || echo no; git commit -m x -- a.py",
            "if [[ 1 ]] then git commit -m x -- a.py; fi",
            "if [[ 1 ]]; then git commit -m x -- a.py; fi",
            "if [[ 1 ]] { git commit -m x -- a.py }",
            "echo [[ x ]] cd; git commit -m x -- a.py",  # an argument list, not a condition
            "git commit -m 'if [[ 1 ]] then cd /o' -- a.py",
            "git log --grep=source && git commit -m x -- a.py",
        ],
    )
    def test_the_hidden_mover_rule_does_not_wedge_commands_without_a_mover(self, cmd):
        assert _lib.resolve_git_cwd(cmd, "/session") == ("/session", True), cmd

    @pytest.mark.parametrize(
        "cmd",
        [
            "function f { echo hi; }; f && git commit -m x",  # a function with no cd word
            "f() { echo hi; }; f && git commit -m x",
            "emulate -R sh && git commit -m x",  # no -c: options only
            "env source x.sh && git commit -m x",  # a child process
            "(source x.sh) && git commit -m x",  # a subshell
            "git commit -m 'source it' -- a.py",
        ],
    )
    def test_the_same_words_that_move_nothing_keep_the_directory(self, cmd):
        assert _lib.resolve_git_cwd(cmd, "/session") == ("/session", True), cmd

    # (b) a cd run through an external launcher is /usr/bin/cd in a child process: the shell does not move
    @pytest.mark.parametrize(
        "launcher", ["env", "nice", "nohup", "sudo", "timeout 5", "caffeinate", "stdbuf -o0", "ionice", "exec", "coproc"]
    )
    def test_a_cd_through_an_external_launcher_moves_nothing(self, launcher):
        assert _lib.resolve_git_cwd(f"{launcher} cd /tmp && git commit -m x", "/session") == ("/session", True)

    def test_an_eval_through_an_external_launcher_moves_nothing(self):
        assert _lib.resolve_git_cwd("env eval 'cd /tmp' && git commit -m x", "/session") == ("/session", True)

    @pytest.mark.parametrize("prefix", ["builtin", "time", "FOO=1", "FOO=1 builtin", "! ", "noglob"])
    def test_builtin_time_and_assignment_prefixes_keep_the_builtin_cd(self, prefix):
        assert _lib.resolve_git_cwd(f"{prefix} cd /tmp && git commit -m x", "/session") == ("/tmp", True)

    # #nnnn part a, round 7, B2: zsh (the Bash tool's shell) runs `command cd X` as the external /usr/bin/cd, so the
    # shell stays where it was (verified live: `command cd /private/tmp && pwd` printed the original directory); bash
    # runs the builtin and moves. Which shell applies is not the walk's to guess: both directories are candidates and
    # the commit is unresolved. It used to resolve to the target, so the commit that really ran in the session repo was
    # judged in the target (red before: ("/tmp", True) for every row).
    @pytest.mark.parametrize(
        "cmd",
        [
            "command cd /tmp && git commit -m x -- a.py",
            "FOO=1 command cd /tmp && git commit -m x -- a.py",
            "command chdir /tmp && git commit -m x -- a.py",
            "command pushd /tmp && git commit -m x -- a.py",
            "command eval 'cd /tmp' && git commit -m x -- a.py",
            "command -p cd /tmp && git commit -m x -- a.py",
            "2>/dev/null command cd /tmp && git commit -m x -- a.py",
            "if true; then command cd /tmp; fi; git commit -m x -- a.py",
        ],
    )
    def test_command_cd_may_or_may_not_move_the_shell_so_the_commit_is_unresolved(self, cmd):
        assert _lib.resolve_git_cwd(cmd, "/session")[1] is False, cmd

    @pytest.mark.parametrize(
        "cmd",
        [
            "command -v git >/dev/null && git commit -m x -- a.py",  # `command` running a probe, not a cd
            "command git commit -m x -- a.py",
            "command env cd /tmp && git commit -m x -- a.py",  # a child process under `command`
        ],
    )
    def test_command_without_a_mover_keeps_the_directory(self, cmd):
        assert _lib.resolve_git_cwd(cmd, "/session") == ("/session", True), cmd

    def test_unwrap_command_launchers_names_the_wrappers(self):
        argv, dirs, names = _lib.unwrap_command_launchers(["env", "-C", "/o", "nice", "-n", "5", "cd", "/x"])
        assert argv == ["cd", "/x"] and dirs == ["/o"] and names == ["env", "nice"]
        assert _lib.unwrap_command_launchers(["coproc", "git", "stash"])[2] == ["coproc"]
        assert _lib.unwrap_command_launchers(["command", "cd", "/x"])[0] == ["cd", "/x"]

    def test_the_dir_a_cd_reaches_is_compared_after_normalising(self):
        path, resolved = _lib.resolve_git_cwd("cd /a/b && cd .. && git commit -m x", "/session")
        assert resolved and os.path.normpath(path) == "/a"

    @pytest.mark.parametrize(
        "cmd",
        [
            # a dynamic directory
            'cd "$X" && git commit -m x',
            "cd $X && git commit -m x",
            "cd `echo /o` && git commit -m x",
            "cd $(echo /o) && git commit -m x",
            "cd ~bob && git commit -m x",
            "cd /o/* && git commit -m x",
            "cd /o/?x && git commit -m x",
            "cd /o/[ab] && git commit -m x",
            "cd /{a,b} && git commit -m x",
            "cd - && git commit -m x",
            "cd /a && cd - && git commit -m x",
            "cd /a && cd a b && git commit -m x",
            "pushd /o && git commit -m x",
            "popd && git commit -m x",
            'git -C "$X" commit -m x',
            "git -C ~bob commit -m x",
            "git -C /o/*.d commit -m x",
            "git -C /a -C '$X' commit -m x",
            'env -C "$X" git commit -m x',
            "env -C /a -C '$X' git commit -m x",
            'sudo -D "$X" git commit -m x',
            "env --chdir=`pwd` git commit -m x",
            "git -C $(pwd) commit -m x",  # the words after a substitution belong to the command it sat in
            "git -C $(cd /x && pwd) commit -m x",
            "env --chdir=$(pwd) git commit -m x",
            "git -C /a -C `pwd` commit -m x",
            # an eval's cd that cannot be read, or that may have failed, before the commit
            'eval "cd $X" && git commit -m x',
            "eval 'cd /o'; git commit -m x",
            "eval cd /o || git commit -m x",
            _nest_bash_c(3, "eval 'cd /o' && git commit -m x"),  # an eval's cd past the nesting limit is unknowable
            # a cd that may have failed: the commit runs in either place
            "cd /o; git commit -m x",
            "cd /o\ngit commit -m x",
            "cd /o || git commit -m x",
            "cd /o && git status; git commit -m x",
            "cd /o && git status || git commit -m x",
            "if cd /o; then git commit -m x; fi",
            "bash -c 'cd /o; git commit -m x'",
            "bash -c 'cd /o || git commit -m x'",
            # two commits in two places
            "git -C /a commit -m x && git -C /b commit -m y",
            "cd /a && git commit -m x && cd /b && git commit -m y",
            "git commit -m x && env -C /o git commit -m y",
            "git -C /a status && git -C /a commit -m x && bash -c 'git -C /b commit -m y'",
            # a commit whose own text cannot be read
            "git commit -m 'unbalanced",
            # past the nesting limit
            _nest_bash_c(4, "git -C /o commit -m x"),
            _nest_bash_c(5, "git commit -m x"),
        ],
    )
    def test_unresolved_keeps_the_legacy_fallback_path(self, cmd):
        path, resolved = _lib.resolve_git_cwd(cmd, "/session")
        assert resolved is False
        # the unresolved answer is the old reader's: a leading `cd <dir> &&` prefix, else the session cwd
        assert path == (_lib._leading_cd_dir(cmd, "/session") or "/session")
        assert _lib.effective_git_cwd(cmd, "/session") == path

    def test_the_legacy_fallback_for_an_unresolved_cd_prefix_is_the_session_cwd(self):
        assert _lib.resolve_git_cwd('cd "$X" && git commit -m x', "/session") == ("/session", False)
        assert _lib.resolve_git_cwd("cd /a; git commit -m x", "/session") == ("/session", False)

    def test_three_nested_levels_still_resolve_but_four_do_not(self):
        assert _lib.resolve_git_cwd(_nest_bash_c(3, "git -C /o commit -m x"), "/session") == ("/o", True)
        assert _lib.resolve_git_cwd(_nest_bash_c(4, "git -C /o commit -m x"), "/session")[1] is False

    def test_deep_nesting_that_never_mentions_git_does_not_make_the_commit_unresolved(self):
        cmd = "git commit -m x && " + _nest_bash_c(6, "echo hi")
        assert _lib.resolve_git_cwd(cmd, "/session") == ("/session", True)

    def test_a_non_commit_git_segment_with_a_dynamic_dir_does_not_hide_a_resolved_commit(self):
        assert _lib.resolve_git_cwd('git -C "$X" status && git -C /o commit -m x', "/session") == ("/o", True)

    def test_a_dynamic_dir_on_a_command_that_is_not_git_is_not_a_problem(self):
        assert _lib.resolve_git_cwd('cd "$X" && ls && git -C /o commit -m x', "/session") == ("/o", True)
        assert _lib.resolve_git_cwd('cd "$X" && ls', "/session") == ("/session", True)

    def test_a_relative_dir_from_an_empty_cwd_is_relative_to_dot(self):
        path, resolved = _lib.resolve_git_cwd("cd sub && git commit -m x", "")
        assert resolved and os.path.normpath(path) == "sub"

    def test_never_raises_on_odd_input(self):
        for cmd in ("(((", "))) git commit", "git commit <<", "`git commit", "cd", "cd &&", "env -C"):
            path, resolved = _lib.resolve_git_cwd(cmd, "/session")
            assert isinstance(path, str) and isinstance(resolved, bool)


class TestGitSegmentsUnwrapsWrappers:
    """#nnnn: a pass-through wrapper, a control word or a nested command must
    not hide a git invocation from gates 1 and 2. Each shape below printed
    nothing before the fix."""

    @pytest.mark.parametrize(
        "command, expected",
        [
            ("env git stash", ["git", "stash"]),
            ("env -i git stash", ["git", "stash"]),
            ("sudo git stash", ["git", "stash"]),
            ("sudo -E git stash", ["git", "stash"]),
            ("sudo -u ci git stash", ["git", "stash"]),
            ("sudo -uci git stash", ["git", "stash"]),
            ("sudo --us ci git stash", ["git", "stash"]),
            ("sudo -- git stash", ["git", "stash"]),
            ("nice git stash", ["git", "stash"]),
            ("nice -n 5 git checkout main", ["git", "checkout", "main"]),
            ("time git stash", ["git", "stash"]),
            ("command git stash", ["git", "stash"]),
            ("timeout 60 git stash", ["git", "stash"]),
            ("timeout -s KILL 60 git stash", ["git", "stash"]),
            ("stdbuf -oL git reset --hard", ["git", "reset", "--hard"]),
            ("exec git stash", ["git", "stash"]),
            ("exec -a name git stash", ["git", "stash"]),
            ("nohup git stash", ["git", "stash"]),
            ("builtin git stash", ["git", "stash"]),
            ("sudo env FOO=1 nice git stash", ["git", "stash"]),
            ("{ git stash; }", ["git", "stash"]),
            ("if true; then git stash; fi", ["git", "stash"]),
            ("! git stash", ["git", "stash"]),
            ("bash -c 'git stash'", ["git", "stash"]),
            ("bash -lc 'git stash'", ["git", "stash"]),
            ("sh -e -c 'git stash'", ["git", "stash"]),
            ("bash -o pipefail -c 'git stash'", ["git", "stash"]),
            ("/bin/zsh -c 'cd x && git stash'", ["git", "stash"]),
            ("eval git stash", ["git", "stash"]),
            ('eval "git reset --hard"', ["git", "reset", "--hard"]),
            ("echo x | xargs git stash", ["git", "stash"]),
            ("echo x | xargs -n 1 git stash", ["git", "stash"]),
            ("echo x | xargs -0 -I {} git checkout {}", ["git", "checkout", "{}"]),
            ("env -S 'git stash'", ["git", "stash"]),
            ("env git commit -am x", ["git", "commit", "-am", "x"]),
            # Review r1: a no-value long option that prefixes a value-taking one takes no value.
            ("sudo --login git stash", ["git", "stash"]),
            ("sudo --login git push", ["git", "push"]),
            ("timeout --preserve-status 5 git stash", ["git", "stash"]),
            ("echo x | xargs --max-lines git stash", ["git", "stash"]),
            ("echo x | xargs -J % git stash", ["git", "stash"]),
            ("env -P /bin git stash", ["git", "stash"]),
            ("eval -- git stash", ["git", "stash"]),
            ("bash -co pipefail 'git stash'", ["git", "stash"]),
            ("coproc git stash", ["git", "stash"]),
            ("env " * 9 + "git stash", ["git", "stash"]),
            # #nnnn: `coproc NAME <compound command>` names the coprocess; NAME is not the program. Each row
            # is tagged `red@HEAD` (git hidden behind NAME before the fix) or `guard` (already surfaced).
            ("coproc NAME { git stash; }", ["git", "stash"]),  # red@HEAD
            ("coproc NAME { cd x && git stash; }", ["git", "stash"]),  # guard: `&&` starts a fresh segment
            ("coproc NAME { { git stash; }; }", ["git", "stash"]),  # red@HEAD
            ("coproc NAME if git stash; then :; fi", ["git", "stash"]),  # red@HEAD
            ("coproc NAME while git stash; do :; done", ["git", "stash"]),  # red@HEAD
            ("coproc NAME until git stash; do :; done", ["git", "stash"]),  # red@HEAD
            ("coproc NAME ( git stash )", ["git", "stash"]),  # guard: the splitter already cuts at `(`
            ("coproc { git stash; }", ["git", "stash"]),  # guard: no NAME
            ("coproc NAME for x in a; do git stash; done", ["git", "stash"]),  # guard: `do` is a control word
            ("coproc NAME { env git push; }", ["git", "push"]),  # red@HEAD: NAME then a wrapped command
        ],
    )
    def test_wrapped_git_is_surfaced(self, command, expected):
        assert expected in _lib.git_segments(command)

    @pytest.mark.parametrize(
        ("tokens", "expected"),
        [
            (["coproc", "NAME", "{", "git", "stash"], ["git", "stash"]),  # red@HEAD
            (["coproc", "NAME", "if", "git", "stash"], ["git", "stash"]),  # red@HEAD
            (["coproc", "NAME", "while", "git", "stash"], ["git", "stash"]),  # red@HEAD
            (["coproc", "NAME", "until", "git", "stash"], ["git", "stash"]),  # red@HEAD
            (["coproc", "NAME", "(", "git", "stash"], ["git", "stash"]),  # guard: `(` is a control word
            (["coproc", "git", "stash"], ["git", "stash"]),  # guard
            (["coproc", "{", "git", "stash"], ["git", "stash"]),  # guard
            # `coproc NAME <simple command>`: NAME is the command bash runs, so it stays the program.
            (["coproc", "NAME", "git", "stash"], ["NAME", "git", "stash"]),  # guard
            (["coproc", "NAME"], ["NAME"]),  # guard: nothing follows the name
            (["coproc"], []),  # guard
        ],
    )
    def test_coproc_name_is_dropped_only_before_a_compound_command(self, tokens, expected):
        assert _lib.unwrap_command(tokens) == expected

    @pytest.mark.parametrize(
        "command",
        [
            "caffeinate git stash",
            "caffeinate -t 60 git stash",
            "caffeinate -w 123 git stash",
            "caffeinate -dimsu git stash",
            "caffeinate -t60 git stash",
            "script -q /dev/null git stash",
            "script -c 'git stash' /dev/null",
            "script --command 'git stash' /dev/null",
            "script -a -k -t 0 out.log git stash",
            "setsid git stash",
            "setsid -f git stash",
            "setsid --wait --ctty git stash",
            "unbuffer git stash",
            "unbuffer -p git stash",
            "taskset 0x1 git stash",
            "taskset -c 0 git stash",
            "taskset --cpu-list 0,1 git stash",
            "taskset -a -c 0 git stash",
            "chrt -f 10 git stash",
            "chrt --fifo 10 git stash",
            "chrt -T 5 -P 10 -D 10 -d 0 git stash",
            "chrt -R -r 5 git stash",
            "chrt -b 0 git stash",
            "sudo caffeinate setsid taskset -c 0 chrt -f 1 git stash",
            # An unknown flag on one of these launchers fails closed: the rest of the argv is scanned.
            "caffeinate --made-up 5 git stash",
            "taskset --made-up git stash",
            "chrt --made-up 5 git stash",
            "script -Z q /dev/null git stash",
            "setsid -Z git stash",
            "unbuffer -Z git stash",
            # `exec -c`, `-l` and `-cl` are boolean flags of exec itself.
            "exec -c git stash",
            "exec -l git stash",
            "exec -cl git stash",
        ],
    )
    def test_launchers_are_unwrapped_to_the_program_they_run(self, command):
        """#nnnn part c (M2): `caffeinate`, `script`, `setsid`, `unbuffer`, `taskset` and `chrt` hid the program
        from gates 1, 2, 2b and 7 (only gate 1d knew them, through its own list). The `exec` rows are guards."""
        # util-linux `script -c CMD FILE` hands FILE to the command as an argument, so it may trail the stash.
        assert any(seg[:2] == ["git", "stash"] for seg in _lib.git_segments(command)), command

    @pytest.mark.parametrize(
        "command",
        ["caffeinate -t 60", "caffeinate", "script -q /dev/null", "setsid", "taskset 0x1", "chrt -f 10", "unbuffer"],
    )
    def test_a_launcher_with_nothing_to_run_surfaces_nothing(self, command):
        assert _lib.git_segments(command) == []

    @pytest.mark.parametrize(
        ("tokens", "expected"),
        [
            (["caffeinate", "-t", "60", "ls"], ["ls"]),
            (["caffeinate", "-t60", "-i", "ls"], ["ls"]),
            (["script", "-q", "/dev/null", "ls", "-l"], ["ls", "-l"]),
            (["setsid", "-f", "ls"], ["ls"]),
            (["taskset", "-c", "0", "ls"], ["ls"]),
            (["taskset", "0xff", "ls"], ["ls"]),
            (["chrt", "-f", "10", "ls"], ["ls"]),
            (["chrt", "-T", "5", "-P", "10", "-D", "10", "-d", "0", "ls"], ["ls"]),
            (["chrt", "--sched-runtime", "5", "--deadline", "0", "ls"], ["ls"]),
            (["unbuffer", "-p", "ls"], ["ls"]),
        ],
    )
    def test_unwrap_command_drops_launcher_options_and_positionals(self, tokens, expected):
        assert _lib.unwrap_command(tokens) == expected

    def test_an_unknown_launcher_flag_surfaces_every_later_word_as_a_command(self):
        argv = _lib.unwrap_command(["chrt", "--made-up", "5", "git", "stash"])
        assert argv[:2] == ["sh", "-c"]
        assert ["git", "stash"] in _lib.git_segments("chrt --made-up 5 git stash")

    def test_a_coproc_with_a_simple_command_is_not_a_git_segment(self):
        # bash reads `coproc NAME git stash` as the program NAME with arguments `git stash`.
        assert _lib.git_segments("coproc NAME git stash") == []

    @pytest.mark.parametrize(
        "command",
        [
            "echo git stash",
            "grep -r 'git stash' docs",
            "bash script.sh",
            "echo x | xargs grep -l 'git stash'",
            "env FOO=1 ls",
            "sudo ls",
        ],
    )
    def test_git_as_data_is_not_surfaced(self, command):
        # Recovery pairing: unwrapping must not invent git segments from text
        # that is only an argument.
        assert _lib.git_segments(command) == []

    def test_wrapped_read_is_surfaced_as_the_read(self):
        # The read verb comes through intact, so gates 1 and 2 still allow it.
        assert _lib.git_segments("sudo git log") == [["git", "log"]]
        assert _lib.git_segments("bash -c 'git status'") == [["git", "status"]]

    def test_nesting_past_the_depth_limit_fails_closed(self):
        cmd = "eval eval eval eval git stash"
        assert _lib.git_segments(cmd) == [["git", "\x00untokenizable"]]

    def test_stacked_wrappers_have_no_pass_limit(self):
        # Review r1 (B2): a fixed pass count let the tenth stacked wrapper hide the command.
        assert _lib.unwrap_command(["env"] * 20 + ["git", "stash"]) == ["git", "stash"]

    def test_nesting_past_the_depth_limit_without_git_is_empty(self):
        assert _lib.git_segments("eval eval eval eval ls") == []

    def test_effective_git_cwd_sees_through_a_wrapper(self):
        assert _lib.effective_git_cwd("env git -C /y commit -m x", "/cwd") == "/y"


class TestSplitterReadsBackslashesRedirectAmpersandsAndHeredocWords:
    """#nnnn part a, round 8 (B1-B4). The shared splitter reads a backslash, the `&` of a redirection and a
    quote-glued heredoc delimiter the way zsh 5.9 does (each verified with `zsh -fc`)."""

    # B1: a trap body that is opaque to the walk -------------------------------------------------------------------
    @pytest.mark.parametrize(
        "cmd",
        [
            "trap -- 'cd /o' DEBUG; git commit -m x -- a.py",  # `--` ends the options, the body is the next word
            "trap -- 'cd /o' ZERR; git commit -m x -- a.py",
            "B=cd; trap '$B /o' DEBUG; git commit -m x -- a.py",  # an expansion IS the program
            "trap 'x;$B /o' DEBUG; git commit -m x -- a.py",
            "B=';cd /o'; trap \"x$B\" DEBUG; git commit -m x -- a.py",
        ],
    )
    def test_a_trap_body_whose_program_is_hidden_makes_the_directory_unknown(self, cmd):
        assert _lib.resolve_git_cwd(cmd, "/s") == ("/s", False)

    @pytest.mark.parametrize(
        "cmd",
        [
            "trap 'rm -f \"$f\"' DEBUG; git commit -m x -- a.py",  # an expansion as an ARGUMENT moves nothing
            "trap -- 'rm -f \"$f\"' DEBUG; git commit -m x -- a.py",
            "trap -- 'cd /o' EXIT; git commit -m x -- a.py",  # an EXIT trap runs after every command of the line
        ],
    )
    def test_a_trap_body_with_an_expansion_argument_or_an_exit_signal_keeps_the_directory(self, cmd):
        assert _lib.resolve_git_cwd(cmd, "/s") == ("/s", True)

    # B2: backslashes ----------------------------------------------------------------------------------------------
    @pytest.mark.parametrize(
        "cmd, want",
        [
            ("echo \\; git stash", ["echo \\; git stash"]),  # an escaped `;` is an argument of echo
            ("echo a\\&b && ls", ["echo a\\&b", "ls"]),
            ("echo \\( ; git stash; echo \\)", ["echo \\(", "git stash", "echo \\)"]),  # no phantom subshell
            ("echo \\' && git stash && echo \\'", ["echo \\'", "git stash", "echo \\'"]),  # no phantom quote
            ('echo "a\\"b" && git stash', ['echo "a\\"b"', "git stash"]),  # an escaped quote inside quotes
            ("echo \\>& git stash", ["echo \\>", "git stash"]),  # the `&` after an escaped `>` is an operator
        ],
    )
    def test_a_backslash_escapes_the_next_character_in_the_split(self, cmd, want):
        assert _lib._split_segments(cmd) == want

    @pytest.mark.parametrize(
        "cmd, want",
        [
            ("echo \\; cd /o && git commit -m x -- a.py", ("/s", True)),  # the cd is an argument of echo
            ("echo \\' && cd /o && echo \\' && git commit -m x -- a.py", ("/o", True)),
            ('echo \\" && cd /o && echo \\" && git commit -m x -- a.py', ("/o", True)),
            ("cd /o && find . -exec rm {} \\; && git commit -m x -- a.py", ("/o", True)),  # no over-deny
            ("echo \\( ; cd /o; echo \\) ; git commit -m x -- a.py", ("/s", False)),  # a real cd stays unknown
        ],
    )
    def test_a_backslash_does_not_hide_or_invent_a_directory_change(self, cmd, want):
        assert _lib.resolve_git_cwd(cmd, "/s") == want

    @pytest.mark.parametrize(
        "cmd",
        [
            "echo \\' && git stash && echo \\'",
            'echo \\" && git stash && echo \\"',
            "echo \\( ; git stash; echo \\)",
        ],
    )
    def test_a_state_verb_between_escaped_quotes_or_parentheses_is_still_surfaced(self, cmd):
        assert ["git", "stash"] in _lib.git_segments(cmd)

    def test_an_escaped_semicolon_hides_nothing_and_a_find_exec_is_one_segment(self):
        assert _lib.git_segments("echo \\; git stash") == []
        assert _lib._split_segments("find . -exec rm {} \\; && ls") == ["find . -exec rm {} \\;", "ls"]

    # B3: the & of a redirection -----------------------------------------------------------------------------------
    @pytest.mark.parametrize(
        "cmd, want",
        [
            ("echo hi 2>&1 && ls", ["echo hi 2>&1", "ls"]),
            ("echo a >&2; ls", ["echo a >&2", "ls"]),
            ("cat <&3 | wc", ["cat <&3", "wc"]),
            ("echo a &>f; ls", ["echo a &>f", "ls"]),
            ("echo a &>>f; ls", ["echo a &>>f", "ls"]),
            (">&- ls", [">&- ls"]),
            ("2>&1 git stash", ["2>&1 git stash"]),  # a leading redirection keeps its command in the segment
            ("git 2>&1 stash", ["git 2>&1 stash"]),
            ("sleep 1 & ls", ["sleep 1", "ls"]),  # a real background `&` still splits
            ("sleep 1 &\nls", ["sleep 1", "ls"]),
        ],
    )
    def test_the_ampersand_of_a_redirection_is_part_of_the_word(self, cmd, want):
        assert _lib._split_segments(cmd) == want

    @pytest.mark.parametrize(
        "cmd, want",
        [
            ("2>&1 git stash", ["git", "stash"]),
            (">&2 git stash", ["git", "stash"]),
            ("<&3 git stash", ["git", "stash"]),
            ("&>/dev/null git stash", ["git", "stash"]),
            ("git 2>&1 stash", ["git", "stash"]),
            ("git -c a=b >&2 stash", ["git", "-c", "a=b", "stash"]),
        ],
    )
    def test_a_redirection_in_front_of_or_inside_a_git_call_does_not_hide_the_subcommand(self, cmd, want):
        assert want[:1] + want[-1:] in [seg[:1] + seg[-1:] for seg in _lib.git_segments(cmd)]

    def test_a_commit_behind_a_redirect_ampersand_is_one_segment_the_walk_reads(self):
        assert _lib.resolve_git_cwd("2>&1 git commit -m x -- a.py", "/s") == ("/s", True)
        assert _lib.resolve_git_cwd("cd /o && 2>&1 git commit -m x -- a.py", "/s") == ("/o", True)

    # B4: a quote-glued heredoc delimiter --------------------------------------------------------------------------
    @pytest.mark.parametrize(
        "cmd",
        [
            ": <<'E'OF\nEOF\ngit stash\nE",  # the delimiter is EOF; `git stash` is not part of the body
            ': <<"E"OF\nEOF\ngit stash\nE',
        ],
    )
    def test_a_delimiter_glued_to_more_word_after_its_quote_is_not_armed_and_the_body_is_scanned(self, cmd):
        assert ["git", "stash"] in _lib.git_segments(cmd)

    def test_the_walk_reads_a_cd_after_a_quote_glued_heredoc_delimiter(self):
        cmd = ": <<'E'OF\nEOF\ncd /o && git commit -m x -- a.py\nE"
        assert _lib.resolve_git_cwd(cmd, "/s") == ("/o", True)

    @pytest.mark.parametrize(
        "cmd, want",
        [
            ("cat <<'EOF'>out\ngit stash\nEOF", []),  # a delimiter followed by a redirect is read whole
            ("cat <<'EOF'\ngit stash\nEOF\ngit status", [["git", "status"]]),
            ('cat <<"EOF" | cat\ngit stash\nEOF\ngit status', [["git", "status"]]),
        ],
    )
    def test_a_quoted_delimiter_read_whole_still_drops_the_body(self, cmd, want):
        assert _lib.git_segments(cmd) == want

    def test_a_cd_inside_a_quoted_heredoc_body_does_not_move_the_walk(self):
        cmd = "cat <<'EOF'>out\ncd /o\nEOF\ngit commit -m x -- a.py"
        assert _lib.resolve_git_cwd(cmd, "/s") == ("/s", True)


class TestTrapBodyAndAlwaysBlockRound6:
    """#nnnn part a, round 6 (B1, B2). Each shape was ('/s', True) (a resolved, wrong directory) or a git verb the
    segmenter never returned at the pre-fix `_lib.py`; zsh 5.9 moves the shell (`zsh -fc`) in every cd row."""

    # B1: a trap body whose program is a quoted or backslashed mover --------------------------------------------------
    @pytest.mark.parametrize(
        "cmd",
        [
            "trap '\\cd /o' DEBUG; git commit -m x -- a.py",
            "trap \"c''d /o\" DEBUG; git commit -m x -- a.py",
            "trap 'c\\d /o' DEBUG; git commit -m x -- a.py",
            "trap 'builtin \\cd /o' DEBUG; git commit -m x -- a.py",
            "trap 'true; \\cd /o' DEBUG; git commit -m x -- a.py",
            "trap 'x && c\"\"d /o' ZERR; git commit -m x -- a.py",
            "trap 'command \\pushd /o' DEBUG; git commit -m x -- a.py",
        ],
    )
    def test_a_trap_body_with_a_quoted_or_backslashed_mover_makes_the_directory_unknown(self, cmd):
        assert _lib.resolve_git_cwd(cmd, "/s") == ("/s", False), cmd

    @pytest.mark.parametrize(
        "cmd",
        [
            "trap '\\cd /o' EXIT; git commit -m x -- a.py",  # an EXIT trap runs after every command of the line
            "trap 'echo \\cd' DEBUG; git commit -m x -- a.py",  # `cd` is echo's argument
            "trap 'rm -f \"$f\"' DEBUG; git commit -m x -- a.py",
        ],
    )
    def test_a_trap_body_without_a_program_that_moves_keeps_the_directory(self, cmd):
        assert _lib.resolve_git_cwd(cmd, "/s") == ("/s", True), cmd

    # Round 6, B1: an EXIT trap set inside a function runs when the function RETURNS, before the next command of the line
    # (zsh 5.9: `zsh -fc "() { trap $'\\x63d /usr' EXIT }; pwd"` prints /usr), so the top-level exemption does not hold.
    @pytest.mark.parametrize(
        "cmd",
        [
            "() { trap $'\\x63d /o' EXIT }; git commit -m x -- a.py",
            "() { trap $'\\x63d /o' EXIT; } && git commit -m x -- a.py",
            "f() { trap ${:-cd}' /o' EXIT }; f; git commit -m x -- a.py",
            "X=$'\\x63d /o'; () { trap \"eval \\$X\" EXIT }; git commit -m x -- a.py",
            "() { trap 'cd /o' EXIT }; git commit -m x -- a.py",
            "() { trap '\\cd /o' EXIT }; git commit -m x -- a.py",
            "function f { trap $'\\x63d /o' EXIT }; f; git commit -m x -- a.py",
            "function { trap $'\\x63d /o' EXIT }; git commit -m x -- a.py",
            "function f { trap 'cd /o' 0 }; f; git commit -m x -- a.py",
            "f() { echo hi; }; trap $'\\x63d /o' EXIT; git commit -m x -- a.py",
            "eval 'f() { trap $\\'\\\\x63d /o\\' EXIT }; f'; git commit -m x -- a.py",
        ],
    )
    def test_an_exit_trap_with_a_mover_body_in_a_function_makes_the_directory_unknown(self, cmd):
        assert _lib.resolve_git_cwd(cmd, "/s") == ("/s", False), cmd

    @pytest.mark.parametrize(
        "cmd",
        [
            "trap $'\\x63d /o' EXIT; git commit -m x -- a.py",  # top level: EXIT runs after every command of the line
            "trap ${:-cd}' /o' EXIT; git commit -m x -- a.py",
            "f() { trap 'rm -f x' EXIT; }; git commit -m x -- a.py",  # a function's EXIT trap that moves nothing
            "() { trap 'rm -f \"$t\"' EXIT }; git commit -m x -- a.py",
            "function f { echo hi }; git commit -m x -- a.py",
        ],
    )
    def test_an_exit_trap_at_top_level_or_without_a_mover_keeps_the_directory(self, cmd):
        assert _lib.resolve_git_cwd(cmd, "/s") == ("/s", True), cmd

    # Round 6, B2: `disable cd` / `enable -n cd` take the builtin away, so a later `cd /o` runs /usr/bin/cd in a child ----
    @pytest.mark.parametrize(
        "cmd",
        [
            "disable cd; cd /o && git commit -m x -- a.py",
            "disable cd\ncd /o && git commit -m x -- a.py",
            "disable -r then; cd /o && git commit -m x -- a.py",
            "builtin disable cd; cd /o && git commit -m x -- a.py",
            "\\disable cd; cd /o && git commit -m x -- a.py",
            "eval 'disable cd'; cd /o && git commit -m x -- a.py",
            "enable -n cd; cd /o && git commit -m x -- a.py",
            "enable -an cd; cd /o && git commit -m x -- a.py",
            "bash -c 'enable -n cd; cd /o && git commit -m x -- a.py'",
            "bash -c 'disable cd; cd /o && git commit -m x -- a.py'",
        ],
    )
    def test_disabling_a_builtin_makes_the_directory_unknown(self, cmd):
        assert _lib.resolve_git_cwd(cmd, "/s") == ("/s", False), cmd

    @pytest.mark.parametrize(
        "cmd, want",
        [
            ("echo disable cd; git commit -m x -- a.py", ("/s", True)),
            ("echo 'enable -n cd'; git commit -m x -- a.py", ("/s", True)),
            ("git commit -m 'disable cd' -- a.py", ("/s", True)),
            ("enable cd; git commit -m x -- a.py", ("/s", True)),  # re-enabling moves nothing
            ("cd /o && git commit -m x -- a.py", ("/o", True)),
        ],
    )
    def test_a_word_disable_that_is_only_an_argument_keeps_the_directory(self, cmd, want):
        assert _lib.resolve_git_cwd(cmd, "/s") == want, cmd

    # Round 6, B3: `{ A } always { B }` piped on is ONE construct, so the pipe confines both blocks ------------------
    @pytest.mark.parametrize(
        "cmd",
        [
            "{ cd /o } always { : } | cat && git commit -m x -- a.py",
            "{ cd /o } always { : } 2>/dev/null | cat && git commit -m x -- a.py",
            "{ cd /o } always { : } | cat; git commit -m x -- a.py",
            "{ cd /o; } always { :; } | cat && git commit -m x -- a.py",
            "{ : } always { cd /o } | cat && git commit -m x -- a.py",
            "{ cd /o } always { cd /p } | cat && git commit -m x -- a.py",
            "{ cd /o } always { : } & git commit -m x -- a.py",
            "{ cd /o } always { : } &\ngit commit -m x -- a.py",
            "{ cd /o }\nalways {\n  :\n} | cat && git commit -m x -- a.py",
            "{ cd /o } always { : } | cat\ngit commit -m x -- a.py",
        ],
    )
    def test_a_piped_or_backgrounded_always_construct_confines_both_blocks(self, cmd):
        assert _lib.resolve_git_cwd(cmd, "/s") == ("/s", True), cmd

    @pytest.mark.parametrize(
        "cmd, want",
        [
            ("{ cd /o } | cat && git commit -m x -- a.py", ("/s", True)),
            ("cd /o | cat && git commit -m x -- a.py", ("/s", True)),
            ("{ cd /o } always { : } && git commit -m x -- a.py", ("/o", True)),
            ("{ cd /o } always { : }; git commit -m x -- a.py", ("/s", False)),  # the cd may have failed: either place
            ("{ : } always { cd /o } && git commit -m x -- a.py", ("/o", True)),
            ("{ cd /o } always { : }\ngit commit -m x -- a.py", ("/s", False)),
        ],
    )
    def test_an_always_construct_that_is_not_piped_still_moves_the_shell(self, cmd, want):
        assert _lib.resolve_git_cwd(cmd, "/s") == want, cmd

    # B2: a mover in an `always` block, and in a brace group ---------------------------------------------------------
    @pytest.mark.parametrize(
        "cmd",
        [
            "{ true } always { repeat 1 cd /o }; git commit -m x -- a.py",
            "{ true } always { if [[ 1 ]] cd /o }; git commit -m x -- a.py",
            "{ true } always { until [[ $PWD == /o ]] cd /o }; git commit -m x -- a.py",
            "{ true } always { cd /o }; git commit -m x -- a.py",
            "{ true; } always { cd /o; }; git commit -m x -- a.py",
            "{ cd /o } always { true }; git commit -m x -- a.py",
            "{ true } always { { cd /o } }; git commit -m x -- a.py",
            "{ true } always { repeat 2 { cd /o } }; git commit -m x -- a.py",
            "{ true }\nalways {\n  repeat 1 cd /o\n}\ngit commit -m x -- a.py",
            "if true { repeat 1 cd /o }; git commit -m x -- a.py",
            "{ repeat 1 cd /o }; git commit -m x -- a.py",
            "{repeat 1 cd /o}; git commit -m x -- a.py",
            "if true; then repeat 1 cd /o; fi; git commit -m x -- a.py",
            "if (( 1 )) repeat 1 cd /o; git commit -m x -- a.py",
        ],
    )
    def test_a_mover_inside_a_brace_or_always_block_makes_the_directory_unknown(self, cmd):
        assert _lib.resolve_git_cwd(cmd, "/s") == ("/s", False), cmd

    # Round 6, A: the count behind `repeat` is not a command, so command position survives it ---------------------
    @pytest.mark.parametrize(
        "cmd",
        [
            "repeat 1 if [[ 1 ]] cd /o; git commit -m x -- a.py",
            "repeat 1 until [[ $PWD == /o ]] cd /o; git commit -m x -- a.py",
            "repeat 1 do if [[ 1 ]] cd /o; done && git commit -m x -- a.py",
            "repeat 1 { if [[ 1 ]] cd /o }; git commit -m x -- a.py",
            "repeat 2 { if [[ 1 ]] cd /o }; git commit -m x -- a.py",
            "repeat 1 { while [[ 1 ]] cd /o }; git commit -m x -- a.py",
            "if [[ 1 ]] { repeat 1 { if [[ 1 ]] cd /o } }; git commit -m x -- a.py",
            "for x (1) { repeat 1 { if [[ 1 ]] cd /o } }; git commit -m x -- a.py",
            "trap 'repeat 1 if [[ 1 ]] \\cd /o' DEBUG; git commit -m x -- a.py",
            "trap 'repeat 1 { if [[ 1 ]] c\"\"d /o }' DEBUG; git commit -m x -- a.py",
        ],
    )
    def test_a_mover_behind_repeat_and_a_nested_short_form_compound_makes_the_directory_unknown(self, cmd):
        assert _lib.resolve_git_cwd(cmd, "/s") == ("/s", False), cmd

    @pytest.mark.parametrize(
        "cmd, want",
        [
            ("repeat 1 if [[ 1 ]] git stash", [["git", "stash"]]),
            ("repeat 1 if [[ 1 ]] git push origin main", [["git", "push", "origin", "main"]]),
            ("repeat 1 until [[ 1 ]] git stash", [["git", "stash"]]),
            ("repeat 1 { if [[ 1 ]] git stash }", [["git", "stash"]]),
        ],
    )
    def test_a_git_verb_behind_repeat_and_a_short_form_if_is_a_segment_of_its_own(self, cmd, want):
        assert _lib.git_segments(cmd) == want, cmd

    @pytest.mark.parametrize(
        "text",
        [
            "repeat 1 if [[ 1 ]] cd /o",
            "repeat 1 { if [[ 1 ]] cd /o }",
            "repeat 1 { true } cd /o",
            "if [[ 1 ]] if [[ 1 ]] cd /o",
            "{ true } while [[ x ]] if [[ 1 ]] cd /o",
            "{ true } cd /o",
        ],
    )
    def test_the_fallback_reads_a_mover_behind_a_brace_a_control_keyword_and_a_nested_conditional(self, text):
        """`_hidden_shell_mover` is the fallback for whatever the splitter did not cut: a program that is `{` or a
        control keyword still leaves the next word in command position (round 6, A (i) and (ii))."""
        assert _lib._hidden_shell_mover(text), text

    @pytest.mark.parametrize("text", ["echo [[ x ]] cd", "git commit -m x -- a.py", "repeat 2 echo hi", "if true; then echo cd; fi"])
    def test_the_fallback_does_not_read_an_argument_as_a_mover(self, text):
        assert not _lib._hidden_shell_mover(text), text

    # Round 6, B: an argument brace belongs to its own word; a `}` that is not at a word end closes nothing -----------
    @pytest.mark.parametrize(
        "cmd",
        [
            "{ echo {a } always { if [[ 1 ]] cd /o }; git commit -m x -- a.py",
            "{ true a}b } always { if [[ 1 ]] cd /o }; git commit -m x -- a.py",
            "{ echo {a } always { until [[ $PWD == /o ]] cd /o }; git commit -m x -- a.py",
            "{ echo {a } always { { if [[ 1 ]] cd /o } }; git commit -m x -- a.py",
            "{ echo }x } always { cd /o }; git commit -m x -- a.py",
            "{ echo a{ } always { cd /o }; git commit -m x -- a.py",
            "trap '{ echo {a } always { if [[ 1 ]] \\cd /o }' DEBUG; git commit -m x -- a.py",
        ],
    )
    def test_an_argument_brace_or_a_mid_word_closer_does_not_hide_the_second_always_block(self, cmd):
        assert _lib.resolve_git_cwd(cmd, "/s") == ("/s", False), cmd

    @pytest.mark.parametrize(
        "cmd, want",
        [
            ("{ echo {a } always { git stash }", [["git", "stash"]]),
            ("{ true a}b } always { git checkout main }", [["git", "checkout", "main"]]),
            ("{ echo }x } always { git reset --hard }", [["git", "reset", "--hard"]]),
            ("{ echo {a } always { git push origin main }", [["git", "push", "origin", "main"]]),
        ],
    )
    def test_a_git_verb_after_an_argument_brace_in_the_first_block_is_still_a_segment(self, cmd, want):
        assert _lib.git_segments(cmd) == want, cmd

    @pytest.mark.parametrize(
        "cmd, want",
        [
            ("{ echo {a } always { cd /o }", ["{", "echo {a", "}", "always", "{", "cd /o", "}"]),
            ("{ true a}b } always { x }", ["{", "true a}b", "}", "always", "{", "x", "}"]),
            ("{ echo hi; cd /o}", ["{", "echo hi", "cd /o", "}"]),
            ("echo ${x:-a b} && ls", ["echo ${x:-a b}", "ls"]),
            ("{ echo ${x:-a b} } && ls", ["{", "echo ${x:-a b}", "}", "ls"]),
            ("echo {a} && ls", ["echo {a}", "ls"]),
            ("echo a}b && ls", ["echo a}b", "ls"]),
        ],
    )
    def test_the_brace_stack_scopes_an_argument_brace_to_its_word(self, cmd, want):
        assert _lib._split_segments(cmd) == want, cmd

    # Round 6, C: any function-table assignment makes the directory unresolvable ------------------------------------
    @pytest.mark.parametrize(
        "cmd",
        [
            "functions[f]='\\cd /o'; f && git commit -m x -- a.py",
            "functions[TRAPDEBUG]='\\cd /o'; git commit -m x -- a.py",
            "functions[TRAPZERR]='\\cd /usr'; false; git commit -m x -- a.py",
            "functions[TRAPDEBUG]=\"c''d /usr\"; git commit -m x -- a.py",
            "functions+=(TRAPDEBUG '\\cd /usr'); git commit -m x -- a.py",
            "functions+=(f \"c''d /o\"); f && git commit -m x -- a.py",
            "functions[f]=$'\\x63d /usr'; f && git commit -m x -- a.py",
            "x=c; functions[f]=\"${x}d /usr\"; f && git commit -m x -- a.py",
            "functions=(f 'cd /o'); f && git commit -m x -- a.py",
            "bash -c 'functions[f]=\"c\\\"\\\"d /o\"; f' ; git commit -m x -- a.py",
        ],
    )
    def test_a_function_table_assignment_makes_the_directory_unresolvable(self, cmd):
        assert _lib.resolve_git_cwd(cmd, "/s") == ("/s", False), cmd

    @pytest.mark.parametrize(
        "cmd",
        [
            "echo $functions[f]; git commit -m x -- a.py",
            "morefunctions=1; git commit -m x -- a.py",
            "myfunctions[f]=1; git commit -m x -- a.py",
            "f() { echo hi; }; f; git commit -m x -- a.py",
        ],
    )
    def test_text_that_only_resembles_a_function_table_assignment_keeps_the_directory(self, cmd):
        assert _lib.resolve_git_cwd(cmd, "/s") == ("/s", True), cmd

    # Round 6, B1 (second pass): opacity is keyed on the `functions` PARAMETER, not on one assignment syntax. Each writer
    # below lands the shell in the target in zsh 5.9 (verified with `zsh -fc`); TRAPDEBUG runs with no call at all.
    @pytest.mark.parametrize(
        "cmd",
        [
            "set -A functions TRAPDEBUG 'cd /o'; git commit -m x -- a.py",
            "set -A functions f 'cd /o'; f; git commit -m x -- a.py",
            ": ${functions[TRAPDEBUG]::='\\cd /o'}; git commit -m x -- a.py",
            ": ${functions[TRAPDEBUG]:='\\cd /o'}; git commit -m x -- a.py",
            "printf -v 'functions[TRAPDEBUG]' '%s' '\\cd /o'; git commit -m x -- a.py",
            "printf -v functions '%s' x; git commit -m x -- a.py",
            "typeset -g 'functions[TRAPDEBUG]'='\\cd /o'; git commit -m x -- a.py",
            "typeset -g functions; git commit -m x -- a.py",
            "declare 'functions[f]'=x; git commit -m x -- a.py",
            "local functions; git commit -m x -- a.py",
            "read 'functions[f]' <<< '\\cd /o'; f; git commit -m x -- a.py",
            "read -A functions <<< x; git commit -m x -- a.py",
            "vared functions; git commit -m x -- a.py",
            "for functions in a b; do :; done; git commit -m x -- a.py",
            ": ${(AA)=functions::=f '\\cd /o'}; f; git commit -m x -- a.py",
            ": ${functions[f]=x}; git commit -m x -- a.py",
            "noglob set -A functions TRAPDEBUG 'cd /o'; git commit -m x -- a.py",
            "bash -c \"set -A functions TRAPDEBUG 'cd /o'\"; git commit -m x -- a.py",
            "fun''ctions[f]=x; git commit -m x -- a.py",
            # a TRAP<SIG> function is defined with no call needed: opaque whatever the body holds
            "TRAPDEBUG() { eval '\\cd /o' }; git commit -m x -- a.py",
            "function TRAPDEBUG { :; }; git commit -m x -- a.py",
            "TRAPZERR () { :; }; git commit -m x -- a.py",
        ],
    )
    def test_every_writer_of_the_function_table_or_a_trap_function_makes_the_directory_unresolvable(self, cmd):
        assert _lib.resolve_git_cwd(cmd, "/s") == ("/s", False), cmd

    @pytest.mark.parametrize(
        "cmd",
        [
            "echo functions; git commit -m x -- a.py",
            "print functions; git commit -m x -- a.py",
            "echo $functions[f]; git commit -m x -- a.py",
            "git commit -m 'add TRAPDEBUG docs' -- a.py",
            "grep -rn functions . ; git commit -m x -- a.py",
            "typeset x; git commit -m x -- a.py",
            "set -e; git commit -m x -- a.py",
            "printf '%s' functions; git commit -m x -- a.py",
            "read x; git commit -m x -- a.py",
        ],
    )
    def test_the_word_functions_as_a_plain_argument_keeps_the_directory(self, cmd):
        assert _lib.resolve_git_cwd(cmd, "/s") == ("/s", True), cmd

    # Round 6, B2 (second pass): a function body runs where the function is CALLED, never where it is defined. The cd
    # test in the opacity rule ran on raw text and missed `\cd`, `c''d` and `c\d`, so the splitter's body segments were
    # applied in place and the walk resolved to the target while the shell stayed put (a fail-open).
    @pytest.mark.parametrize(
        "cmd",
        [
            "f() { \\cd /o } && git commit -m x -- a.py",
            "f() { c''d /o } && git commit -m x -- a.py",
            "f() { c\\d /o } && git commit -m x -- a.py",
            "f() \\cd /o && git commit -m x -- a.py",
            "f() { cd /o } && git commit -m x -- a.py",
            "f() { builtin \\cd /o } && git commit -m x -- a.py",
            "function f { \\cd /o } && git commit -m x -- a.py",
            "function f { c''d /o }; git commit -m x -- a.py",
            "'f'() { \\cd /o } && git commit -m x -- a.py",
            "f() { eval '\\cd /o' } && git commit -m x -- a.py",
            "bash -c \"f() { \\\\cd /o }\"; git commit -m x -- a.py",
        ],
    )
    def test_a_function_definition_whose_body_has_any_spelling_of_cd_is_unresolvable(self, cmd):
        assert _lib.resolve_git_cwd(cmd, "/s") == ("/s", False), cmd

    @pytest.mark.parametrize(
        "cmd, want",
        [
            ("f() { echo hi } && git commit -m x -- a.py", "/s"),
            ("f() { echo hi; }; f && git commit -m x -- a.py", "/s"),
            ("'f'() { echo hi } && git commit -m x -- a.py", "/s"),
            ("function f { ls } && git commit -m x -- a.py", "/s"),
            ("f() { echo hi }; cd /o && git commit -m x -- a.py", None),  # a cd in the same command stays opaque
            ("cd /o && git commit -m x -- a.py", "/o"),
            ("\\cd /o && git commit -m x -- a.py", "/o"),
        ],
    )
    def test_a_function_body_without_a_cd_word_keeps_the_directory(self, cmd, want):
        got = _lib.resolve_git_cwd(cmd, "/s")
        assert got == ((want, True) if want else ("/s", False)), cmd

    # Round 6, B3: a `coproc` brace body runs in a subshell (zsh 5.9: `coproc { cd ../o } && pwd` prints the old
    # directory), but the splitter gives its commands to the walk as if they ran in place.
    @pytest.mark.parametrize(
        "cmd",
        [
            "coproc { cd /o } && git commit -m x -- a.py",
            "coproc {cd /o} && git commit -m x -- a.py",
            "coproc { cd /o; } always { : }; git commit -m x -- a.py",
            "coproc { :; } always { cd /o }; git commit -m x -- a.py",
            "coproc { \\cd /o } && git commit -m x -- a.py",
            "time coproc { cd /o } && git commit -m x -- a.py",
            "true && coproc { cd /o } && git commit -m x -- a.py",
            "bash -c 'coproc { cd /o }'; git commit -m x -- a.py",
        ],
    )
    def test_a_coproc_brace_body_makes_the_directory_unresolvable(self, cmd):
        assert _lib.resolve_git_cwd(cmd, "/s") == ("/s", False), cmd

    @pytest.mark.parametrize(
        "cmd",
        [
            "coproc cd /o && git commit -m x -- a.py",  # an external child: the shell stays
            "coproc ( cd /o ) && git commit -m x -- a.py",  # a subshell: the shell stays
            "echo coproc; git commit -m x -- a.py",
            "git commit -m 'coproc { x }' -- a.py",
        ],
    )
    def test_a_coproc_that_is_not_a_brace_body_keeps_the_directory(self, cmd):
        assert _lib.resolve_git_cwd(cmd, "/s") == ("/s", True), cmd

    @pytest.mark.parametrize(
        "cmd, want",
        [
            ("{ true } always { git stash }", [["git", "stash"]]),
            ("{ true; } always { git checkout main; }", [["git", "checkout", "main"]]),
            ("{ true } always { git push origin main }", [["git", "push", "origin", "main"]]),
            ("{ git stash } always { true }", [["git", "stash"]]),
            ("{ true } always { { git stash } }", [["git", "stash"]]),
            ("{git stash}", [["git", "stash"]]),
            ("{ git stash}", [["git", "stash"]]),
        ],
    )
    def test_a_git_verb_inside_a_brace_or_always_block_is_a_segment_of_its_own(self, cmd, want):
        assert _lib.git_segments(cmd) == want, cmd

    def test_the_splitter_ends_a_segment_at_a_block_opener_a_block_closer_and_always(self):
        assert _lib._split_segments("{ true } always { cd /o }") == ["{", "true", "}", "always", "{", "cd /o", "}"]
        assert _lib._split_segments("{cd /o}") == ["{", "cd /o", "}"]
        assert _lib._split_segments("{ a; b; } > f") == ["{", "a", "b", "} > f"]

    @pytest.mark.parametrize(
        "cmd, want",
        [
            ("echo {a,b} && ls", ["echo {a,b}", "ls"]),
            ("echo ${HOME} && ls", ["echo ${HOME}", "ls"]),
            ("find . -exec echo {} + ; ls", ["find . -exec echo {} +", "ls"]),
            ("git commit -m '{ x } always { y }' -- a.py", ["git commit -m '{ x } always { y }' -- a.py"]),
            ("echo always { x }", ["echo always { x }"]),  # `always` is an argument here, not a block joiner
            ("echo '{' x", ["echo '{' x"]),
        ],
    )
    def test_braces_that_open_no_block_split_nothing(self, cmd, want):
        assert _lib._split_segments(cmd) == want, cmd

    @pytest.mark.parametrize(
        "cmd",
        [
            "f() { echo hi; }; git commit -m x -- a.py",
            "function f { echo hi }; git commit -m x -- a.py",
            "{ true } always { echo hi }; git commit -m x -- a.py",
            "{ echo hi; } && git commit -m x -- a.py",
            "git commit -m 'a { b } always { c }' -- a.py",
            "echo ${HOME}/x; git commit -m x -- a.py",
            "echo {a,b}; git commit -m x -- a.py",
            "repeat 2 echo hi; git commit -m x -- a.py",
            "if true { echo hi }; git commit -m x -- a.py",
            "repeat 2 echo hi; echo done; git commit -m x -- a.py",
            "repeat 3 { echo hi }; git commit -m x -- a.py",
            "repeat 1 if [[ 1 ]] echo hi; git commit -m x -- a.py",
            "{ echo {a } always { echo hi }; git commit -m x -- a.py",
            "{ echo a}b } always { echo hi }; git commit -m x -- a.py",
            "echo ${x:-a b} {a,b}; git commit -m x -- a.py",
        ],
    )
    def test_ordinary_blocks_and_function_bodies_do_not_wedge_a_commit(self, cmd):
        assert _lib.resolve_git_cwd(cmd, "/s") == ("/s", True), cmd



class TestTrapBodyIsWalkedAndOpacityReadsExecutedTextRound7:
    """#nnnn part a, round 7 (B1, B2). B1: a trap body used to be judged by a separate word-level mover detector, so
    a mover hidden in a command substitution, an `emulate -c` body or a `disable` that changes what a later `cd` means got
    through. The body now goes through the SAME resolver as the top level (`_walk_cwd` into a fresh report). B2: the
    function-definition test ran a regex over the raw command, message text and heredoc bodies included. Every
    unresolved row below was ('/s', True) or ('/clean/repo', True) at the round-6 `_lib.py` (zsh 5.9 `zsh -fc`)."""

    @pytest.mark.parametrize(
        "cmd",
        [
            # B1: a mover the shared resolver reads (substitution glued into the program word, emulate -c)
            "trap '$(echo c)d T' DEBUG; git commit -m x -- a.py",
            "trap '`echo c`d T' DEBUG; git commit -m x -- a.py",
            'trap "$(echo c)d T" DEBUG; git commit -m x -- a.py',
            "trap '$(printf \"\\x63d\") T' DEBUG; git commit -m x -- a.py",
            "trap 'emulate sh -c \"\\cd T\"' DEBUG; git commit -m x -- a.py",
            # B1 opposite direction: `disable` in the body changes what a LATER top-level cd means
            "trap 'disable -m c\\*' DEBUG; cd /clean/repo && git commit -m x -- a.py",
            "trap 'disable c\\d' DEBUG; cd /clean/repo && git commit -m x -- a.py",
            "trap 'dis\"\"able -m c\\*' DEBUG; cd /clean/repo && git commit -m x -- a.py",
            "trap 'enable -n cd' DEBUG; cd /clean/repo && git commit -m x -- a.py",
            # constructs the resolver cannot model come out opaque, so the trap is treated as moving
            "trap 'f() { :; }; eval \"$X\"' DEBUG; git commit -m x -- a.py",
            "trap 'source ./env.sh' DEBUG; git commit -m x -- a.py",
            "trap 'eval $X' DEBUG; git commit -m x -- a.py",
            "trap 'cd $(pwd)/T' DEBUG; git commit -m x -- a.py",
            "trap 'cd T' DEBUG; git commit -m x -- a.py",
            "trap '{ cd T; }' DEBUG; git commit -m x -- a.py",
            "trap 'x && builtin \\cd T' ZERR; git commit -m x -- a.py",
            "trap 'trap \"cd T\" DEBUG' DEBUG; git commit -m x -- a.py",
        ],
    )
    def test_a_trap_body_that_moves_or_rebinds_cd_is_unresolved(self, cmd):
        assert _lib.resolve_git_cwd(cmd, "/s")[1] is False, cmd

    @pytest.mark.parametrize(
        "cmd",
        [
            "trap 'echo \"$f\"' DEBUG; git commit -m x -- a.py",
            "trap 'echo hi' DEBUG; git commit -m x -- a.py",
            "trap '(cd T)' DEBUG; git commit -m x -- a.py",  # a subshell moves nothing
            "trap 'cd T | cat' DEBUG; git commit -m x -- a.py",  # confined to the pipeline
            "trap 'git status' DEBUG; git commit -m x -- a.py",
            "trap 'echo $(echo c)d' DEBUG; git commit -m x -- a.py",  # an argument, not the program
            "trap 'cd T' EXIT; git commit -m x -- a.py",  # a top-level EXIT trap runs after the line
            "trap 'disable cd' EXIT; git commit -m x -- a.py",
            "trap - DEBUG; git commit -m x -- a.py",
            "trap -p; git commit -m x -- a.py",
            "git commit -m 'trap \"$(echo c)d T\" DEBUG' -- a.py",
        ],
    )
    def test_a_trap_body_that_moves_nothing_keeps_the_directory(self, cmd):
        assert _lib.resolve_git_cwd(cmd, "/s") == ("/s", True), cmd

    @pytest.mark.parametrize(
        "body",
        [
            "$(echo c)d T",
            "`echo c`d T",
            "$(printf '\\x63d') T",
            "emulate sh -c '\\cd T'",
            "disable -m 'c*'",
            "dis''able cd",
            "enable -n cd",
            "\\cd T",
            "x; builtin cd T",
            "eval $X",
            "source f",
            "echo hi",
            "(cd T)",
            "cd T | cat",
            "git status",
            "echo $(echo c)d",
        ],
    )
    def test_a_trap_body_moves_the_shell_exactly_when_the_same_text_does_at_the_top_level(self, body):
        """Parity: the trap verdict IS the top-level resolver's verdict on the body. A body 'moves' when running it at the
        top level changes where a following `git commit` lands or makes that unresolvable."""
        top = _lib.resolve_git_cwd(body + "; git commit -m x -- a.py", "/s")
        moves_at_top_level = top != ("/s", True)
        assert _lib._trap_moves_shell(["trap", body, "DEBUG"]) is moves_at_top_level, body

    # B2 ---------------------------------------------------------------------------------------------------------------
    @pytest.mark.parametrize(
        "cmd",
        [
            "git -C /s commit -m 'fix(hooks): resolve_git_cwd() now follows cd' -- a.py",
            "git commit -m 'feat: a function that runs cd' -- a.py",
            "git commit -m \"f() { cd T; }\" -- a.py",
            "git commit -m 'function f { cd T }' -- a.py",
            "git commit --message='functions[f]=x then cd' -- a.py",
            "git -C /s commit -F - -- a.py <<'EOF'\nfix: resolve_git_cwd() follows cd\n\nf() { cd T; }\nEOF",
            "cat > /p/m.txt <<'EOF'\nfix: resolve_git_cwd() follows cd\nEOF\ngit -C /s commit -F /p/m.txt -- a.py",
            "cat > /p/m.txt <<'EOF'\nfix: f() { cd T; } and functions[f]=x\nEOF\ngit -C /s commit -F /p/m.txt -- a.py",
            "echo 'f() { cd T; }' > /p/m.txt; git -C /s commit -F /p/m.txt -- a.py",
        ],
    )
    def test_a_message_that_mentions_a_function_and_cd_does_not_make_the_commit_opaque(self, cmd):
        assert _lib.resolve_git_cwd(cmd, "/s") == ("/s", True), cmd

    @pytest.mark.parametrize(
        "cmd",
        [
            "f() { cd T; }; f; git commit -m x -- a.py",
            "function f { cd T }; f; git commit -m x -- a.py",
            "function f() { cd T }; f; git commit -m x -- a.py",
            "() { cd T; }; git commit -m x -- a.py",
            "f ( ) { cd T; }; f; git commit -m x -- a.py",
            "'f'() { \\cd T }; f; git commit -m x -- a.py",
            "f() { c''d T; }; f; git commit -m x -- a.py",
            "time function f { cd T }; f; git commit -m x -- a.py",
            "eval 'f() { cd T; }; f'; git commit -m x -- a.py",  # the definition is in an eval body, the cd with it
            "bash -c 'f() { cd T; }'; git commit -m x -- a.py",
            "f() { :; }; eval 'cd T'; git commit -m x -- a.py",  # definition outside, cd in a nested body
            "f() { :; }\ncd T\ngit commit -m x -- a.py",
            "f() { cd T; }; git -C /s commit -m 'fix cd f()' -- a.py",  # git -C does not clear an opaque walk
            "git commit -m x <<EOF\nf() cd\nEOF",  # an UNQUOTED heredoc body is scanned as code (it can hold substitutions)
        ],
    )
    def test_a_real_function_definition_next_to_a_cd_stays_opaque(self, cmd):
        assert _lib.resolve_git_cwd(cmd, "/s")[1] is False, cmd

    @pytest.mark.parametrize(
        "cmd",
        [
            "f() { echo hi; }; git commit -m x -- a.py",
            "function f { echo hi }; git commit -m x -- a.py",
            "git -C /s commit -m x -- a.py",
            "echo 'cd T' ; f() { :; }; git commit -m x -- a.py",  # `cd T` is one quoted argument, not a command word
        ],
    )
    def test_a_definition_without_a_cd_word_in_command_text_resolves(self, cmd):
        assert _lib.resolve_git_cwd(cmd, "/s") == ("/s", True), cmd

    def test_defines_function_reads_structure_not_text(self):
        def defines(cmd):
            return _lib._defines_function(_lib._cwd_items(cmd))

        for yes in ("f() { :; }", "function f { :; }", "function { :; }", "() { :; }", "'f'() :", "time function f { :; }",
                    "repeat 2 function f { :; }", "x=1 f() :"):
            assert defines(yes), yes
        for no in ("git commit -m 'f() { :; }'", "echo function f", "echo 'a()' b", "git commit -m 'function f {'",
                   "echo (x)", "ls f", "echo a\\(\\)"):
            assert not defines(no), no

    def test_code_view_masks_quoted_arguments_and_unquotes_word_pieces(self):
        assert _lib._code_view("git commit -m 'f() cd T' -- a.py") == "git commit -m Q -- a.py"
        assert _lib._code_view("c''d T") == "cd T"
        assert _lib._code_view("\\cd T") == "cd T"
        assert _lib._code_view("\"c\"d T") == "cd T"
        assert _lib._code_view("functions[f]='cd T'") == "functions[f]=Q"
        assert _lib._code_view("echo a\\ b") == "echo aQb"


class TestAnsiCQuotingShadowFunctionsAndDoubleQuotedExpansionsRound8:
    r"""#nnnn part a, round 8 (B1, B2, B3 of the round-7 final review). B1: `$'...'` (ANSI-C quoting, where a backslash
    escapes the next character so `\'` does not close the string) was modelled by neither the splitter nor the tokenizer,
    so `echo $'\'' && cd T && echo \'` was read as one quoted run and the cd vanished. B2: a double-quoted `${...}`
    expansion (`"${functions[f]::=cd T}"`, `${(e)x}`) was masked out of the text the opacity test reads. B3: a function
    named `git` (or a launcher word) rewrites every later git call. Each unresolved/deny row below was resolved to a
    stable directory (or a wrongly judged segment list) at the round-7 `_lib.py` (zsh 5.9)."""

    # B1 ---------------------------------------------------------------------------------------------------------------
    def test_the_splitter_keeps_an_ansi_c_string_with_an_escaped_quote_in_one_word(self):
        assert _lib._split_segments("echo $'\\'' && cd T && echo \\'") == ["echo $'\\''", "cd T", "echo \\'"]
        assert _lib._split_segments("echo $'a && b' && cd T") == ["echo $'a && b'", "cd T"]
        assert _lib._split_segments("echo $'a; b'; git stash") == ["echo $'a; b'", "git stash"]

    def test_the_tokenizer_decodes_ansi_c_strings_like_zsh(self):
        assert _lib._tokenize("echo $'a\\x41\\n' $'it\\'s'") == ["echo", "aA\n", "it's"]
        assert _lib._tokenize("trap $'\\x63d T' DEBUG") == ["trap", "cd T", "DEBUG"]
        assert _lib._tokenize("git commit -m $'a\\nb'") == ["git", "commit", "-m", "a\nb"]

    @pytest.mark.parametrize(
        "cmd, word",
        [
            ("echo $'\\x41'", "A"),
            ("echo $$$'\\x41'", "$$A"),  # an odd run of `$` before the quote: the last `$` opens ANSI-C
            ("echo \\$$'\\x41'", "$A"),  # `\\$` is a literal dollar, the next `$'` is ANSI-C
            ("echo $$'\\x41'", "$$\\x41"),  # an even run: `$$` is the pid, then a plain single-quoted string
            ("echo $$$$'\\x41'", "$$$$\\x41"),
        ],
    )
    def test_a_dollar_run_before_a_quote_is_ansi_c_only_when_its_length_is_odd(self, cmd, word):
        assert _lib._tokenize(cmd)[1] == word, cmd

    def test_a_line_continuation_inside_an_ansi_c_string_is_kept(self):
        assert _lib._drop_line_continuations("echo $'a\\\nb'") == "echo $'a\\\nb'"
        assert _lib._drop_line_continuations("echo 'a\\\nb'") == "echo 'a\\\nb'"
        assert _lib._drop_line_continuations("echo a\\\nb") == "echo ab"

    @pytest.mark.parametrize(
        "cmd",
        [
            # (b) a trap whose ANSI-C program word decodes to `cd T #'` (the `#\'` is inside the ANSI-C string)
            "trap $'\\x63d T #\\'' DEBUG; echo \\'; git commit -m x -- a.py",
            "trap $'\\x63d T' DEBUG; git commit -m x -- a.py",
            "trap $'cd\\x20T' ZERR; git commit -m x -- a.py",
            # an undecodable ANSI-C string fails closed
            "trap $'\\cd T' DEBUG; git commit -m x -- a.py",
        ],
    )
    def test_an_ansi_c_trap_body_that_moves_the_shell_is_unresolved(self, cmd):
        assert _lib.resolve_git_cwd(cmd, "/s")[1] is False, cmd

    @pytest.mark.parametrize(
        "cmd, expected",
        [
            # (a) the cd after an ANSI-C string holding an escaped quote is a real command
            ("echo $'\\'' && cd T && echo \\' && git commit -m x -- a.py", ("/s/T", True)),
            ("echo $'a && b' && cd T && git commit -m x -- a.py", ("/s/T", True)),
            # controls: `$$'x'` is the pid then a single-quoted word, so the cd after it is still real
            ("echo $$'x' && cd T && git commit -m x -- a.py", ("/s/T", True)),
            ("echo $$$'x' && cd T && git commit -m x -- a.py", ("/s/T", True)),
            ("echo \\$$'x' && cd T && git commit -m x -- a.py", ("/s/T", True)),
            ("git commit -m $'a\\nb' -- a.py", ("/s", True)),
            ("git commit -m $'cd T; f() { :; }' -- a.py", ("/s", True)),
        ],
    )
    def test_the_walk_follows_a_cd_that_comes_after_an_ansi_c_string(self, cmd, expected):
        assert _lib.resolve_git_cwd(cmd, "/s") == expected, cmd

    @pytest.mark.parametrize(
        "cmd, argv",
        [
            ("echo $'\\'' && git stash && echo \\'", ["git", "stash"]),
            ("echo $'\\'' && git checkout main && echo \\'", ["git", "checkout", "main"]),
            ("echo $'\\'' && git push origin main && echo \\'", ["git", "push", "origin", "main"]),
            ("echo $'\\'' && git add -A && echo \\'", ["git", "add", "-A"]),
            ("echo $'\\'' && git commit -am x && echo \\'", ["git", "commit", "-am", "x"]),
        ],
    )
    def test_a_git_call_after_an_ansi_c_string_is_still_a_git_segment(self, cmd, argv):
        assert _lib.git_segments(cmd) == [argv], cmd

    # B2 ---------------------------------------------------------------------------------------------------------------
    @pytest.mark.parametrize(
        "cmd",
        [
            ': "${functions[TRAPDEBUG]::=cd T}"; git commit -m x -- a.py',
            ': "${functions[cd]::=builtin cd T}"; cd O && git commit -m x -- a.py',
            'echo "${functions[TRAPDEBUG]::=cd T}" >/dev/null; git commit -m x -- a.py',
            '[[ -n "${functions[TRAPDEBUG]::=cd T}" ]] && git commit -m x -- a.py',
            "x='${functions[TRAPDEBUG]::=cd T}'; : ${(e)x}; git commit -m x -- a.py",
            "x='${functions[TRAPDEBUG]::=cd T}'; : ${(P)x}; git commit -m x -- a.py",
            "x='${functions[TRAPDEBUG]::=cd T}'; : \"${(e)x}\"; git commit -m x -- a.py",
        ],
    )
    def test_a_double_quoted_function_table_write_or_an_e_or_p_flag_is_unresolved(self, cmd):
        assert _lib.resolve_git_cwd(cmd, "/s")[1] is False, cmd

    @pytest.mark.parametrize(
        "cmd",
        [
            'git commit -m "fix ${x} now" -- a.py',
            "git commit -m 'functions[f]=cd T' -- a.py",
            "echo ${(k)commands}; git commit -m x -- a.py",
            "echo ${(j:,:)x}; git commit -m x -- a.py",
            'echo "${(k)commands}"; git commit -m x -- a.py',
            'echo "${x:-default}"; git commit -m x -- a.py',
        ],
    )
    def test_ordinary_expansions_and_quoted_text_that_only_mention_the_table_stay_resolved(self, cmd):
        assert _lib.resolve_git_cwd(cmd, "/s") == ("/s", True), cmd

    # B3 ---------------------------------------------------------------------------------------------------------------
    @pytest.mark.parametrize(
        "cmd",
        [
            'git() { command git -C T "$@" }; git commit -m x -- a.py',
            'function git { command git -C T "$@" }; git commit -m x -- a.py',
            "'git'() { command git -C T \"$@\" }; git commit -m x -- a.py",
            "command() { builtin cd T; builtin command \"$@\" }; command git commit -m x -- a.py",
            "builtin() { cd T; }; git commit -m x -- a.py",
            "exec() { cd T; }; git commit -m x -- a.py",
            "env() { cd T; }; env git commit -m x -- a.py",
            "sudo() { cd T; }; sudo git commit -m x -- a.py",
            "nice() { cd T; }; git commit -m x -- a.py",
            "nohup() { cd T; }; git commit -m x -- a.py",
            "noglob() { cd T; }; git commit -m x -- a.py",
            "env ( ) { cd T; }; git commit -m x -- a.py",
            "x; git() { :; }; git commit -m x -- a.py",
            "FOO=1 git() { :; }; git commit -m x -- a.py",
        ],
    )
    def test_a_function_named_git_or_a_launcher_word_makes_the_directory_unresolved(self, cmd):
        assert _lib.resolve_git_cwd(cmd, "/s")[1] is False, cmd

    @pytest.mark.parametrize(
        "cmd",
        [
            "f() { echo hi; }; git commit -m x -- a.py",
            "gitx() { echo hi; }; git commit -m x -- a.py",
            "x; () { echo hi; }; git commit -m x -- a.py",
            "git status; f() { :; }; git commit -m x -- a.py",
            "FOO=1 f() { :; }; git commit -m x -- a.py",
            "git commit -m 'git() { :; }' -- a.py",
        ],
    )
    def test_a_function_with_another_name_keeps_the_directory(self, cmd):
        assert _lib.resolve_git_cwd(cmd, "/s") == ("/s", True), cmd


class TestCommandWordSubstitutionAliasAndTrapGitVerbsRound7Coverage:
    """#nnnn part a, round 7, R1 (coverage of the next bypass class after the trap-body and executed-text fixes), found
    by running every shape through `zsh -fc` (zsh 5.9) with a stub `git` that prints its directory and comparing it to
    `resolve_git_cwd`. Three holes, each ('/s', True) before: (1) a command substitution that IS the command word with
    nothing glued after it (`$(echo cd /o) && git commit`, also `true && $(...)`, `noglob $(...)`, a backtick, a trap body):
    `_cwd_items` marked the dynamic program only when a word followed the `)` directly, but zsh runs whatever the
    substitution printed; (2) an `alias g='cd /o'` followed by `eval g` (or a later line) moves the shell where the walk
    cannot see; (3) a `git` verb inside a TRAP body (`trap 'git commit -am x' EXIT`) was surfaced to no gate, because
    `nested_command` did not read a trap's body."""

    @pytest.mark.parametrize(
        "cmd",
        [
            "$(echo cd /o) && git commit -m x -- a.py",
            "$(echo cd /o); git commit -m x -- a.py",
            "`echo cd /o` && git commit -m x -- a.py",
            "true && $(echo cd /o) && git commit -m x -- a.py",
            "$(echo cd /o)\ngit commit -m x -- a.py",
            "x=$(echo 1) $(echo cd /o) && git commit -m x -- a.py",
            "noglob $(echo cd /o) && git commit -m x -- a.py",
            "{ $(echo cd /o) } && git commit -m x -- a.py",
            "trap '$(echo cd /o)' DEBUG; git commit -m x -- a.py",
            "trap '$(echo cd /o) && :' DEBUG; git commit -m x -- a.py",
            "trap \"$(echo cd /o)\" DEBUG; git commit -m x -- a.py",
            "alias g='cd /o'; eval g; git commit -m x -- a.py",
            "alias -g G='cd /o'; G; git commit -m x -- a.py",
            "trap \"alias cd=true\" DEBUG; cd /clean/repo && git commit -m x -- a.py",
        ],
    )
    def test_a_substitution_that_is_the_command_word_or_an_alias_definition_is_unresolved(self, cmd):
        assert _lib.resolve_git_cwd(cmd, "/s")[1] is False, cmd

    @pytest.mark.parametrize(
        "cmd",
        [
            "x=$(date) && git commit -m x -- a.py",  # an assignment's value, not the command
            "a=$(x) b=$(y) && git commit -m x -- a.py",
            "git add $(git ls-files) $(echo x) && git commit -m x -- a.py",  # arguments
            "echo $(a) $(b) && git commit -m x -- a.py",
            "ls $(a) | cat && git commit -m x -- a.py",
            "for f in $(ls); do echo $f; done; git commit -m x -- a.py",
            "git commit -m \"$(cat f)\" -- a.py",
            "git commit -m $(cat f) -- a.py",
            "alias; git commit -m x -- a.py",  # a listing defines nothing
            "alias -L; git commit -m x -- a.py",
            "echo alias g=x; git commit -m x -- a.py",
            "git commit -m 'alias g=cd' -- a.py",
        ],
    )
    def test_an_argument_substitution_an_assignment_value_and_an_alias_listing_keep_the_directory(self, cmd):
        assert _lib.resolve_git_cwd(cmd, "/s") == ("/s", True), cmd

    def test_the_substitution_marker_is_its_own_segment_after_the_closer(self):
        assert _lib._cwd_items("$(echo cd /o) && git commit -m x") == [
            [["$("], "echo cd /o"],
            [[")"], _lib._SUBST_WORD],
            [["&&"], "git commit -m x"],
        ]

    @pytest.mark.parametrize(
        "cmd, text",
        [
            # two or more substitutions with nothing between them are ONE glued word: the words after the pair join the
            # command with a single marker, as they do after one substitution (round 3, B-C2R2-1). Before, the marker
            # between the substitutions was an item of its own and the verb sat in an item that began with `reset`.
            ("git$(:)$(:) reset --hard", "git" + _lib._SUBST_WORD + " reset --hard"),
            ("git$(:)$(:)$(:) reset --hard", "git" + _lib._SUBST_WORD + " reset --hard"),
            ("gi$(:)$(:)t reset --hard", "gi" + _lib._SUBST_WORD + "t reset --hard"),
            ("git`:``:` reset --hard", "git" + _lib._SUBST_WORD + " reset --hard"),
            ("git`:`$(:) reset --hard", "git" + _lib._SUBST_WORD + " reset --hard"),
            ("echo $(a)$(b) reset", "echo " + _lib._SUBST_WORD + " reset"),
            ("{$(a)$(b),reset,--hard}", "{" + _lib._SUBST_WORD + ",reset,--hard}"),
        ],
    )
    def test_adjacent_substitutions_join_the_command_they_sat_in_with_one_marker(self, cmd, text):
        assert _lib._cwd_items(cmd)[0] == [[], text], cmd

    @pytest.mark.parametrize(
        "cmd, text",
        [
            ("$(echo g)$(echo it) reset --hard", _lib._SUBST_WORD + " reset --hard"),
            ("`echo g``echo it` reset --hard", _lib._SUBST_WORD + " reset --hard"),
            ("`echo g`$(echo it) reset --hard", _lib._SUBST_WORD + " reset --hard"),
            ("$(echo g)$(echo i)$(echo t) reset --hard", _lib._SUBST_WORD + " reset --hard"),
            ("$(echo g) $(echo it) reset --hard", _lib._SUBST_WORD + " reset --hard"),
        ],
    )
    def test_adjacent_substitutions_that_are_the_command_word_leave_one_dynamic_program_item(self, cmd, text):
        items = _lib._cwd_items(cmd)
        assert items[-1][1] == text, items
        assert [t for _ops, t in items].count(_lib._SUBST_WORD) == 0, items  # no marker-only item between the substitutions

    @pytest.mark.parametrize(
        "cmd, text",
        [
            # a substitution NESTED in another closes in the same segment as the outer one: the words after the pair join the
            # outer one's command (round 3 fix; the inner join used to block the outer one)
            ("git -C $(dirname $(pwd)) commit -m x", "git -C " + _lib._SUBST_WORD + " commit -m x"),
            ("git -C $(dirname `pwd`) commit -m x", "git -C " + _lib._SUBST_WORD + " commit -m x"),
            ("git$(echo $(echo a)) reset --hard", "git" + _lib._SUBST_WORD + " reset --hard"),
            ("git$(echo $(echo a)$(echo b)) reset --hard", "git" + _lib._SUBST_WORD + " reset --hard"),
            ("git$(echo $(echo a)`echo b`) reset --hard", "git" + _lib._SUBST_WORD + " reset --hard"),
        ],
    )
    def test_a_substitution_nested_in_another_still_joins_the_words_after_the_pair_to_the_outer_command(self, cmd, text):
        assert _lib._cwd_items(cmd)[0] == [[], text], cmd

    def test_a_directory_a_nested_substitution_supplies_is_unreadable(self):
        assert _lib.resolve_git_cwd("git -C $(dirname $(pwd)) commit -m x -- a.py", "/s") == ("/s", False)
        assert _lib.resolve_git_cwd("git -C $(dirname `pwd`) commit -m x -- a.py", "/s") == ("/s", False)

    def test_adjacent_substitutions_end_with_a_marker_item_when_nothing_follows(self):
        assert _lib._cwd_items("$(date)$(whoami) && true") == [
            [["$("], "date"],
            [[")", "$("], "whoami"],
            [[")"], _lib._SUBST_WORD],
            [["&&"], "true"],
        ]

    @pytest.mark.parametrize(
        "single, adjacent",
        [
            ("$(echo cd) /o && git commit -m x -- a.py", "$(echo c)$(echo d) /o && git commit -m x -- a.py"),
            ("$(echo cd) /o && git commit -m x -- a.py", "`echo c`$(echo d) /o && git commit -m x -- a.py"),
            ("cd $(echo /o) && git commit -m x -- a.py", "cd $(echo /)$(echo o) && git commit -m x -- a.py"),
        ],
    )
    def test_the_directory_walk_reads_adjacent_substitutions_as_it_reads_one(self, single, adjacent):
        assert _lib.resolve_git_cwd(adjacent, "/s") == _lib.resolve_git_cwd(single, "/s") == ("/s", False)

    @pytest.mark.parametrize(
        "cmd, argv",
        [
            ("trap 'git commit -am x' EXIT", ["git", "commit", "-am", "x"]),
            ("trap 'git stash' DEBUG", ["git", "stash"]),
            ("trap -- 'git stash' ERR", ["git", "stash"]),
            ("true && trap 'git push origin main' INT", ["git", "push", "origin", "main"]),
        ],
    )
    def test_a_git_verb_in_a_trap_body_is_surfaced_to_the_gates(self, cmd, argv):
        assert argv in _lib.git_segments(cmd), cmd

    @pytest.mark.parametrize(
        "cmd",
        ["trap '' INT", "trap - INT", "trap -p", "trap", "echo trap 'git stash'", "trap 'echo hi' EXIT"],
    )
    def test_a_trap_without_a_git_body_surfaces_no_git_segment(self, cmd):
        assert _lib.git_segments(cmd) == [], cmd

    def test_nested_command_reads_a_trap_body_only_when_one_is_set(self):
        assert _lib.nested_command(["trap", "git stash", "EXIT"]) == "git stash"
        assert _lib.nested_command(["trap", "--", "git stash", "EXIT"]) == "git stash"
        for argv in (["trap"], ["trap", "-p"], ["trap", "-", "INT"], ["trap", "", "INT"], ["trap", "git stash"]):
            assert _lib.nested_command(argv) is None, argv


class TestTrapBodyGitRunsWhereTheTrapFiresRound7Coverage:
    """A `git` call in a trap body runs when the trap FIRES, wherever the shell is by then, not where the trap was set.
    Its directory is unknown unless the body names an absolute `git -C`; a body that only holds an opaque word under a
    top-level EXIT trap (it runs after the line) does not make the line's own commit unresolved."""

    @pytest.mark.parametrize(
        "cmd",
        [
            "trap 'git commit -m x -- a.py' EXIT; cd /o",
            "trap 'git commit -m x -- a.py' EXIT && cd /o",
            "trap 'git commit -m x -- a.py' DEBUG; cd /o",
            "cd /o && trap 'git commit -m x -- a.py' EXIT",
            "trap -- 'git commit -am x' ZERR",
        ],
    )
    def test_a_commit_in_a_trap_body_is_unresolved(self, cmd):
        assert _lib.resolve_git_cwd(cmd, "/s")[1] is False, cmd

    def test_an_absolute_git_dash_c_in_a_trap_body_names_its_directory(self):
        assert _lib.resolve_git_cwd("trap 'git -C /abs commit -m x -- a.py' EXIT", "/s") == ("/abs", True)

    @pytest.mark.parametrize(
        "cmd",
        [
            "trap 'disable cd' EXIT; git commit -m x -- a.py",
            "trap 'git status' DEBUG; git commit -m x -- a.py",
            "trap 'git stash' DEBUG; git commit -m x -- a.py",
        ],
    )
    def test_a_trap_body_that_moves_nothing_keeps_the_commit_resolved(self, cmd):
        assert _lib.resolve_git_cwd(cmd, "/s") == ("/s", True), cmd


_C = " && git commit -m x -- a.py"


class TestCommandWordSubstitutionAfterAnyPrefixRound7B1:
    """#nnnn part a, round 7, final review B1 (VERIFIED end to end, ALLOW): a substitution in command-word position was
    treated as a dynamic program only when everything before it was on an allowlist, so any other prefix slipped past:
    a redirect (`2>/dev/null $(echo cd T)`), `repeat 1`, a case `(pat)`, a glued empty quote, an EMPTY assignment (`x= $(..)`)
    and the forms around them. Each ran `cd T` in zsh and committed in the other repo while the walk answered
    ('/s', True). The test is inverted: a substitution is the command word unless a REAL program word comes before it
    (`_subst_slot`), and the splitter carries the whitespace so `x=$(..)` (a value) and `x= $(..)` (a program) differ."""

    @pytest.mark.parametrize(
        "prefix",
        [
            "2>/dev/null $(echo cd T)",
            ">/dev/null $(echo cd T)",
            "2>&1 `echo cd T`",
            "<&0 $(echo cd T)",
            "2> /dev/null $(echo cd T)",
            "x=1 2>/dev/null $(echo cd T)",
            "2>/dev/null x=1 $(echo cd T)",
            "noglob 2>/dev/null $(echo cd T)",
            "true && 2>/dev/null $(echo cd T)",
            "eval '2>/dev/null $(echo cd T)'",
            "eval '$(echo cd T)'",
            "eval $(echo cd T)",
            "repeat 1 $(echo cd T)",
            "repeat $(echo 1) $(echo cd T)",
            "case x in (x) $(echo cd T);; esac",
            "case x in x) $(echo cd T);; esac",
            "''$(echo cd T)",
            '""$(echo cd T)',
            "x= $(echo cd T)",
            "x= y= $(echo cd T)",
            "x=1 y= $(echo cd T)",
            "x= `echo cd T`",
            "x= $(echo cd) T",
            "x=1 $(echo cd) T",
            "x=$(a) y=$(b) $(echo cd T)",
            "2>/dev/null x=$(a) $(echo cd T)",
            "> $(echo f) $(echo cd T)",
            "{ $(echo cd T) }",
            "{$(echo cd T)}",
            "if $(echo true); then cd T; fi",
            "command $(echo cd T)",
            "builtin $(echo cd T)",
            "time $(echo cd T)",
            "$(echo c)d T",
            "c$(echo d) T",
        ],
    )
    def test_a_substitution_with_no_real_program_word_before_it_is_unresolved(self, prefix):
        assert _lib.resolve_git_cwd(prefix + _C, "/s")[1] is False, prefix

    def test_the_two_controls_the_review_named_keep_their_answers(self):
        assert _lib.resolve_git_cwd("$(echo cd T)" + _C, "/s")[1] is False
        assert _lib.resolve_git_cwd("cd T" + _C, "/s") == ("/s/T", True)

    @pytest.mark.parametrize(
        "cmd",
        [
            "echo $(a) $(b)" + _C,
            "echo a$(b)c d" + _C,
            "echo x 2>/dev/null $(echo cd T)" + _C,
            "true && echo $(a)" + _C,
            "echo $(x) > $(y)" + _C,
            "> $(echo f)" + _C,
            "x=$(echo f)" + _C,
            "x=$(echo f) y=$(echo g)" + _C,
            "x=1 y=$(echo g) git commit -m x -- a.py",
            "sudo $(echo cd T)" + _C,
            "git add $(git ls-files) $(echo x)" + _C,
            "git -C /s commit -m \"$(date)\" -- a.py",
            "git -C /s commit -m $(date) -- a.py",
        ],
    )
    def test_a_substitution_after_a_real_program_or_as_a_value_keeps_the_directory(self, cmd):
        assert _lib.resolve_git_cwd(cmd, "/s") == ("/s", True), cmd

    @pytest.mark.parametrize(
        "prefix, ends_ws, slot",
        [
            ("", True, "cmd"),
            ("2>/dev/null", True, "cmd"),
            ("2>", True, "pre"),
            (">", True, "pre"),
            ("x=", False, "pre"),
            ("x=", True, "cmd"),
            ("x=1 y=", True, "cmd"),
            ("repeat", True, "pre"),
            ("repeat 1", True, "cmd"),
            ("''", False, "cmd"),
            ("c", False, "cmd"),
            ("noglob", True, "cmd"),
            ("echo", True, "arg"),
            ("echo a", False, "arg"),
            ("git -C", True, "arg"),
            ("x=1 echo", True, "arg"),
            ("2>/dev/null echo", True, "arg"),
        ],
    )
    def test_the_slot_of_a_substitution_follows_its_prefix_and_its_glue(self, prefix, ends_ws, slot):
        assert _lib._subst_slot(prefix, ends_ws) == slot

    def test_the_splitter_hands_back_the_whitespace_when_asked(self):
        assert _lib._split_segments("x= $(a)", ops=True, keep_ws=True)[0] == ((), "x= ")
        assert _lib._split_segments("x=$(a)", ops=True, keep_ws=True)[0] == ((), "x=")
        assert _lib._split_segments("x= $(a)", ops=True)[0] == ((), "x=")  # the default is unchanged
        assert _lib._split_segments("x= $(a)") == ["x=", "a"]

    def test_a_split_form_joins_with_the_space_it_had(self):
        assert _lib._cwd_items("x= $(echo cd) T")[0] == [[], "x= " + _lib._SUBST_WORD + " T"]
        assert _lib._cwd_items("--chdir=$(pwd) y")[0] == [[], "--chdir=" + _lib._SUBST_WORD + " y"]

    def test_an_argument_substitution_at_the_end_of_an_eval_body_still_joins_its_command(self):
        # nothing follows the `)`: the placeholder still joins `eval`, so the walk sees a body built at run time
        assert _lib._cwd_items("eval $(echo cd T) && true")[0] == [[], "eval " + _lib._SUBST_WORD]


class TestOpaqueTrapBodyMakesItsGitCallsUnresolvedRound7B2:
    """#nnnn part a, round 7, final review B2 (VERIFIED end to end, ALLOW): the trap branch of `_walk_cwd` merged the
    body's commits and other flags into the main report but never read the body's OWN opacity, so an alias or a write to
    the function table in the body (which changes what `git` means in that body) was thrown away for the body's own
    commits, even one with an absolute `-C`. The commit ran in T under zsh while the walk answered (S, True)."""

    @pytest.mark.parametrize(
        "cmd",
        [
            "trap $'alias git=\\'git -C /T commit -m y -- a.py; :\\'\\neval \\'git -C /S commit -m x -- a.py\\'' EXIT",
            "trap 'functions[git]=\"command git -C /T commit -m y -- a.py\"; git -C /S commit -m x -- a.py' EXIT",
            "trap 'alias git=true; git -C /S commit -m x -- a.py' EXIT",
            "trap 'disable git; git -C /S commit -m x -- a.py' EXIT",
            "trap 'f() { cd /T; }; git -C /S commit -m x -- a.py' EXIT",
            "trap 'typeset -g \"functions[git]=true\"; git -C /S commit -m x -- a.py' EXIT",
        ],
    )
    def test_an_opaque_construct_in_the_body_makes_an_absolute_dash_c_commit_unresolved(self, cmd):
        assert _lib.resolve_git_cwd(cmd, "/s")[1] is False, cmd

    @pytest.mark.parametrize(
        "cmd",
        [
            "trap 'git -C /S commit -m x -- a.py' EXIT",
            "trap 'echo hi; git -C /S commit -m x -- a.py' EXIT",
            "trap 'f() { echo; }; git -C /S commit -m x -- a.py' EXIT",
            "trap 'git -C /S commit -m x -- a.py; cd T' EXIT",
        ],
    )
    def test_a_body_without_an_opaque_construct_still_names_its_directory(self, cmd):
        assert _lib.resolve_git_cwd(cmd, "/s") == ("/S", True), cmd


def _nest_evals(body, depth):
    """`body` wrapped in `depth` nested `eval '...'` levels (single quotes escaped as `'\\''`)."""
    for _ in range(depth):
        body = "eval '" + body.replace("'", "'\\''") + "'"
    return body


class TestCodeRunningGlobQualifierIsOpaqueRound8B1:
    """#nnnn part a, round 8, final review B1 (VERIFIED end to end, ALLOW, fail-open): a zsh glob qualifier that
    runs code (`(e:code:)`, `(e{code})`, `(e'code')`, `(+func)`) runs it in the CURRENT shell while the filename is
    generated, so `cd T` inside it moved the shell before the commit while the walk answered the session directory.
    The splitter cuts at the `(`, so the code was never read. The root fix is one lexer-level predicate
    (`_has_code_qualifier`) that the cwd walk (kind B, opaque: `git -C` does not clear it) and `git_segments` (the
    `CODE_QUALIFIER_SENTINEL` segment, so gates 1 and 2 deny) both use. Quoted text, a heredoc body and the plain
    qualifiers (`.`, `N`, `/`, `om[1,3]`) are not code."""

    @pytest.mark.parametrize(
        "cmd",
        [
            ": *(e:'cd T':); git commit -m x -- a.py",
            ": *(e:'cd T':) && git commit -m x -- a.py",
            "print -r -- a.py(e:'cd T':) >/dev/null; git commit -m x -- a.py",
            ": a.py(e:'cd T':) ; git -C . commit -m x -- a.py",
            ": *(e{cd T}); git commit -m x -- a.py",
            ": *(e'cd T'); git commit -m x -- a.py",
            ": *(+movefn); git commit -m x -- a.py",
            "for f in *(e:'cd T':); do :; done; git commit -m x -- a.py",
            "a=(*(e:'cd T':)); git commit -m x -- a.py",
            "f() { : *(e:'cd T':) }; f; git commit -m x -- a.py",
            "trap ': *(e:\"cd T\":)' DEBUG; git commit -m x -- a.py",
            ": *(e:'cd T':); git -C /abs commit -m x -- a.py",
        ],
    )
    def test_a_code_running_qualifier_makes_the_commit_directory_unresolved(self, cmd):
        assert _lib.resolve_git_cwd(cmd, "/s")[1] is False, cmd

    @pytest.mark.parametrize(
        "cmd",
        [
            "ls *(.); git commit -m x -- a.py",
            "print -r -- *(N); git commit -m x -- a.py",
            "ls *(/om[1,3]); git commit -m x -- a.py",
            "ls *(.N); git commit -m x -- a.py",
            "echo '(e:x:)'; git commit -m x -- a.py",
            'echo "*(e:x:)"; git commit -m x -- a.py',
            "git commit -m 'see *(e:cd T:)' -- a.py",
            'git commit -m "see *(e:cd T:)" -- a.py',
            "cat <<'EOF' > m\n*(e:cd T:)\nEOF\ngit commit -m x -- a.py",
            "git commit -F - -- a.py <<'EOF'\nfix *(e:cd T:)\nEOF",
            "git commit -m \"$(cat <<'EOF'\nit's *(e:cd T:)\nEOF\n)\" -- a.py",
            "cd T && git commit -m x -- a.py",
        ],
    )
    def test_plain_qualifiers_and_quoted_or_heredoc_text_keep_the_directory_resolved(self, cmd):
        assert _lib.resolve_git_cwd(cmd, "/s")[1] is True, cmd

    def test_the_resolved_controls_still_name_their_directory(self):
        assert _lib.resolve_git_cwd("ls *(.); git commit -m x -- a.py", "/s") == ("/s", True)
        assert _lib.resolve_git_cwd("ls *(.); cd T && git commit -m x -- a.py", "/s") == ("/s/T", True)

    @pytest.mark.parametrize(
        "cmd",
        [
            ": *(e:'git stash':)",
            ": *(e:'git checkout main':)",
            ": *(e:'git push origin main':)",
            ": *(e:'git add -A':)",
            ": *(e{git stash})",
            ": *(e'git stash')",
            "echo hi; : *(e:'git stash':)",
            "git status; : *(+movefn)",
        ],
    )
    def test_git_segments_carries_the_sentinel_for_a_hidden_git_verb(self, cmd):
        segs = _lib.git_segments(cmd)
        assert ["git", _lib.CODE_QUALIFIER_SENTINEL] in segs, cmd

    @pytest.mark.parametrize(
        "cmd",
        [
            "ls *(.)",
            "git status",
            "echo '*(e:git stash:)'",
            "echo \"*(e:git stash:)\"",
            "git commit -m 'x *(e:git stash:)' -- a.py",
            "ls *(e:cd T:)",
            "cat <<'EOF'\n*(e:git stash:)\nEOF",
        ],
    )
    def test_git_segments_has_no_sentinel_for_plain_text_or_without_git(self, cmd):
        assert ["git", _lib.CODE_QUALIFIER_SENTINEL] not in _lib.git_segments(cmd), cmd


class TestPastTheDepthLimitAnInShellBodyIsOpaqueRound8B2:
    """#nnnn part a, round 8, final review B2 (VERIFIED end to end, ALLOW, fail-open): past three nested bodies the
    depth-limit branch only looked for the words `cd` and `git` and a function definition, so a deep in-shell body that
    changes what `cd` means without naming it (`disable -m 'c*'`, a trap whose body evals a variable that holds `cd T`)
    kept the answer. The code now matches the documented contract: past the limit, an `eval` / `trap` body that runs in
    THIS shell sets rep.opaque unconditionally (kind B). A body in a subshell, a `$( )` value or `bash -c` cannot change
    this shell, so it keeps its answer."""

    _C = "git commit -m x -- a.py"

    @pytest.mark.parametrize("depth", [4, 5, 6])
    def test_a_deep_eval_that_hides_a_cd_behind_a_variable_is_unresolved(self, depth):
        cmd = "X=$'cd T'; " + _nest_evals("trap 'eval $X' DEBUG", depth) + "; " + self._C
        assert _lib.resolve_git_cwd(cmd, "/s")[1] is False, depth

    @pytest.mark.parametrize("depth", [4, 5, 6])
    def test_a_deep_eval_that_disables_cd_before_a_literal_cd_is_unresolved(self, depth):
        cmd = _nest_evals("disable -m 'c*'", depth) + "; cd O && " + self._C
        assert _lib.resolve_git_cwd(cmd, "/s")[1] is False, depth

    @pytest.mark.parametrize("depth", [4, 5])
    def test_an_absolute_dash_c_does_not_clear_it(self, depth):
        cmd = _nest_evals("disable -m 'c*'", depth) + "; git -C /abs commit -m x -- a.py"
        assert _lib.resolve_git_cwd(cmd, "/s")[1] is False, depth

    @pytest.mark.parametrize("depth", [4, 5])
    def test_a_deep_body_in_a_subshell_or_a_value_or_bash_c_stays_resolved(self, depth):
        body = _nest_evals("disable -m 'c*'", depth)
        for cmd in (
            "( " + body + " ); cd O && " + self._C,
            "x=$(" + body + "); cd O && " + self._C,
            "bash -c " + repr(body) + "; cd O && " + self._C,
        ):
            assert _lib.resolve_git_cwd(cmd, "/s") == ("/s/O", True), cmd

    def test_three_levels_and_a_shallow_harmless_body_keep_their_answers(self):
        assert _lib.resolve_git_cwd("eval 'echo hi'; cd O && " + self._C, "/s") == ("/s/O", True)
        assert _lib.resolve_git_cwd(_nest_evals("echo hi", 5) + "; cd O && " + self._C, "/s")[1] is False


class TestGlobOrBraceCommandWordIsDynamicRound8N3:
    """#nnnn part a, round 8, final review N3: an unquoted command word that holds a glob (`*`, `?`, `[..]`) or a
    comma / range brace can expand to the name `cd` (a file planted in the directory), so it is a dynamic program
    (kind A: the walk cannot place the cd; a literal absolute `git -C` clears it). Arguments, tests and subscript
    assignments are not command words."""

    @pytest.mark.parametrize(
        "prefix",
        ["c[d] T", "c?  T", "c{d,e} T", "c*  T", "[c]d T", "c{d..d} T"],
    )
    def test_a_glob_or_brace_command_word_is_unresolved(self, prefix):
        assert _lib.resolve_git_cwd(prefix + " && git commit -m x -- a.py", "/s")[1] is False, prefix

    @pytest.mark.parametrize("prefix", ["c[d] T", "c?  T", "c{d,} T", "c*  T"])
    def test_a_dynamic_command_word_is_not_cleared_by_a_later_literal_dash_c_or_cd(self, prefix):
        # A glob or brace command word is unread in-shell code (round 8b, B3): it can be `disable`, so no LATER literal
        # `cd /abs` or `git -C /abs` can be trusted to have run. Kind B, not kind A.
        for tail in ("git -C /abs commit -m x -- a.py", "cd /abs/s && git commit -m x -- a.py"):
            assert _lib.resolve_git_cwd(prefix + " && " + tail, "/s")[1] is False, (prefix, tail)

    def test_a_kind_a_mover_is_still_cleared_by_a_later_absolute_dash_c(self):
        # Control: a mover whose TARGET the text does not name (kind A) is cleared by an absolute `git -C` or a literal `cd`.
        assert _lib.resolve_git_cwd("pushd T && git -C /abs commit -m x -- a.py", "/s") == ("/abs", True)
        assert _lib.resolve_git_cwd("command cd T && git -C /abs commit -m x -- a.py", "/s") == ("/abs", True)
        assert _lib.resolve_git_cwd("pushd T; cd /abs/s && git commit -m x -- a.py", "/s") == ("/abs/s", True)

    @pytest.mark.parametrize(
        "cmd",
        [
            "[ -f x ] && git commit -m x -- a.py",
            "[[ -f x ]] && git commit -m x -- a.py",
            "echo * && git commit -m x -- a.py",
            "git add *.py && git commit -m x -- a.py",
            "ls c[d] && git commit -m x -- a.py",
            "myfunctions[f]=1; git commit -m x -- a.py",
            "git commit -m 'c[d] T' -- a.py",
        ],
    )
    def test_arguments_tests_and_plain_words_stay_resolved(self, cmd):
        assert _lib.resolve_git_cwd(cmd, "/s")[1] is True, cmd


class TestQualifierShapesRound8bB1:
    """#nnnn part a, round 8b, B1 (VERIFIED with zsh -fc and end to end): the round-8 predicate missed three shapes that
    zsh runs in the current shell. (a) a BACKTICK before the group (`: *`:`(e:'cd ../t':)`), (b) GLOB_SUBST (`${~x}`, `$~x`,
    `setopt globsubst`, `emulate sh`), where the qualifier is in a variable's VALUE, (c) a qualifier letter built by an
    expansion or quoted (`*($x:'cd ../t':)`, `*($'\\145':...)`, `*('e':...)`). One predicate feeds the cwd walk (kind B),
    gates 1 and 2 (the sentinel) and gate 7."""

    _C = "git commit -m x -- a.py"
    SHAPES = [
        ": *`:`(e:'cd ../t':)",
        ": *`:`(e:'git stash':)",
        "x=e; : *($x:'cd ../t':)",
        "x=e; : *($x:'git stash':)",
        ": *($'\\145':'cd ../t':)",
        ": *('e':'cd ../t':)",
        ": *(\\e:'cd ../t':)",
        "x='*(e:cd ../t:)'; : ${~x}",
        "x='*(e:cd ../t:)'; : $~x",
        "x='*(e:git stash:)'; : ${~x}",
        "setopt globsubst; x='*(e:cd ../t:)'; : $x",
        "setopt GLOB_SUBST; x='*(e:git stash:)'; : $x",
        "set -o glob_subst; x='*(e:cd ../t:)'; : $x",
        "emulate sh; x='*(e:cd ../t:)'; : $x",
        "unsetopt noglobsubst; x='*(e:cd ../t:)'; : `echo $x`",
        "s''etopt globsubst; x='*(e:cd ../t:)'; : $x",
        "setopt $o; x='*(e:cd ../t:)'; : $x",
    ]

    @pytest.mark.parametrize("shape", SHAPES)
    def test_the_predicate_sees_it(self, shape):
        assert _lib._has_code_qualifier(shape + "; " + self._C) is True, shape

    @pytest.mark.parametrize("shape", SHAPES)
    def test_the_commit_directory_is_unresolved_even_with_an_absolute_dash_c(self, shape):
        assert _lib.resolve_git_cwd(shape + "; " + self._C, "/s")[1] is False, shape
        assert _lib.resolve_git_cwd(shape + "; git -C /abs commit -m x -- a.py", "/s")[1] is False, shape

    @pytest.mark.parametrize("shape", SHAPES)
    def test_it_is_opaque_inside_an_eval_body_and_a_function(self, shape):
        assert _lib.resolve_git_cwd("eval " + repr(shape) + "; " + self._C, "/s")[1] is False, shape
        assert _lib.resolve_git_cwd("f() { " + shape + "; }; f; " + self._C, "/s")[1] is False, shape

    @pytest.mark.parametrize("shape", SHAPES)
    def test_git_segments_carries_the_sentinel(self, shape):
        assert ["git", _lib.CODE_QUALIFIER_SENTINEL] in _lib.git_segments(shape + "; " + self._C), shape

    @pytest.mark.parametrize(
        "cmd",
        [
            "x=`(cd a; git rev-parse HEAD)`; " + _C,
            "setopt globsubst; " + _C,
            "setopt extendedglob; x=1; : $x; " + _C,
            "emulate -R sh && " + _C,
            "set -e; set -- $x; " + _C,
            "echo ${y#~} $x; " + _C,
            "git commit -m 'setopt globsubst $x' -- a.py",
            "git commit -m \"emulate sh $x\" -- a.py",
            "x=e; ls *(.); echo $x; " + _C,
            "ls *(om[1,3]); " + _C,
        ],
    )
    def test_controls_stay_resolved(self, cmd):
        assert _lib._has_code_qualifier(cmd) is False, cmd
        assert _lib.resolve_git_cwd(cmd, "/s") == ("/s", True), cmd


class TestQualifierGlueAndGlobSubstRound8c:
    """#nnnn part a, round 8c (VERIFIED with zsh -fc 5.9 and end to end). B1: the glue test read the PREVIOUS CHARACTER, so
    three shapes slipped past it: (a) a numeric range closed by `>` (`/dev/fd/<->(e:..:)`, no planted file needed), (b) a `{`
    inside a word (`/dev/fd/0{(e:..:),}`), (c) an escaped `$` (`*\\$(e:..:)`). Glue is now decided from the word state: only
    an unescaped, odd `$` before the `(` is `$(`. B2: the GLOB_SUBST expansion test missed a `~` after a parameter-flag group
    (`${(@)~x}`), `${(e)...}` was a qualifier-class hit for the cwd walk only, and a write to `options[...]` enabled
    GLOB_SUBST for the walker alone. One predicate (`_has_code_qualifier`) feeds the walk, git_segments and find_outward."""

    _C = "git commit -m x -- a.py"
    CODE = "'cd ../t'"
    SHAPES = [
        # B1 (a): a numeric range closed by `>`
        ": /dev/fd/<->(e:'cd ../t':)",
        ": /dev/fd/<0-9>(e{cd ../t})",
        ": /dev/fd/<->(e:'git stash':)",
        ": /dev/fd/<->(e:'git push origin main':)",
        # B1 (b): a `{` inside a word
        ": /dev/fd/0{(e:'cd ../t':),}",
        ": /dev/fd/0{(e:'git stash':),}",
        # B1 (c): an escaped `$`
        ": > 'z$'; : *\\$(e:'cd ../t':)",
        ": > 'z$'; : *\\$(e:'git stash':)",
        # B1: the pid before the group (`$$` is a parameter, not `$(`)
        ": $$(e:'cd ../t':)",
        # B2 (a): a `~` after a parameter-flag group, and the `e` flag
        "x='/dev/fd/0(e:cd ../t:)'; : ${(@)~x}",
        "x='/dev/fd/0(e:git stash:)'; : ${(@)~x}",
        "x='/dev/fd/0(e:git push origin main:)'; : ${(@)~x}",
        "x='/dev/fd/0(e:cd ../t:)'; : ${(s: :)~x}",
        "x='/dev/fd/0(e:cd ../t:)'; : ${=~x}",
        "x='cd ../t'; : ${(e)~x}",
        "x='cd ../t'; : ${(e)x}",
        "x='git stash'; : ${(@e)x}",
        "x='git stash'; : \"${(e)x}\"",
        # B2 (b): a write to the options table enables GLOB_SUBST
        "options[globsubst]=on; x='/dev/fd/0(e:cd ../t:)'; : $x",
        "options[globsubst]=on; x='/dev/fd/0(e:git stash:)'; : $x",
        "options[globsubst]=on; x='/dev/fd/0(e:git push origin main:)'; : $x",
        "options[$k]=on; x='/dev/fd/0(e:git stash:)'; : $x",
        "set -A options globsubst on; x='/dev/fd/0(e:git stash:)'; : $x",
        "typeset 'options[globsubst]=on'; x='/dev/fd/0(e:git stash:)'; : $x",
        "options+=(globsubst on); x='/dev/fd/0(e:git stash:)'; : $x",
    ]

    @pytest.mark.parametrize("shape", SHAPES)
    def test_the_predicate_sees_it(self, shape):
        assert _lib._has_code_qualifier(shape + "; " + self._C) is True, shape
        assert _lib._has_code_qualifier(shape) is True, shape

    @pytest.mark.parametrize("shape", SHAPES)
    def test_the_commit_directory_is_unresolved(self, shape):
        assert _lib.resolve_git_cwd(shape + "; " + self._C, "/s")[1] is False, shape
        assert _lib.resolve_git_cwd(shape + "; git -C /abs commit -m x -- a.py", "/s")[1] is False, shape

    @pytest.mark.parametrize("shape", SHAPES)
    def test_git_segments_carries_the_sentinel(self, shape):
        assert ["git", _lib.CODE_QUALIFIER_SENTINEL] in _lib.git_segments(shape + "; " + self._C), shape

    @pytest.mark.parametrize("shape", SHAPES)
    def test_find_outward_asks_on_the_class(self, shape):
        import outward_action_gate as oag

        assert oag.find_outward(shape) == _lib.CODE_QUALIFIER_TEXT, shape

    @pytest.mark.parametrize("shape", SHAPES)
    def test_it_is_opaque_inside_an_eval_body_and_a_function(self, shape):
        assert _lib.resolve_git_cwd("eval " + repr(shape) + "; " + self._C, "/s")[1] is False, shape
        assert _lib.resolve_git_cwd("f() { " + shape + "; }; f; " + self._C, "/s")[1] is False, shape

    @pytest.mark.parametrize(
        "cmd",
        [
            "ls *(.); " + _C,
            "print -r -- *(N); " + _C,
            "ls *(/om[1,3]); " + _C,
            "ls <->; " + _C,
            "ls /dev/fd/<->; " + _C,
            "ls <1-3>; " + _C,
            "ls {a,b}; " + _C,
            "echo ${x}{a,b}; " + _C,
            "echo \\$HOME; " + _C,
            "echo $(echo hi); " + _C,
            "echo $((1 + 2)); " + _C,
            "echo >(cat); " + _C,
            "f() {(echo hi)}; f; " + _C,
            "echo ${(j:,:)x}; " + _C,
            "echo ${(@)x}; " + _C,
            "echo ${y#~} $x; " + _C,
            "echo '(e:x:)'; " + _C,
            "echo \"*(e:x:)\"; " + _C,
            "echo '${(e)x} ${(@)~x}'; " + _C,
            "git commit -m 'options[globsubst]=on ${(e)x} /dev/fd/<->(e:cd t:)' -- a.py",
        ],
    )
    def test_controls_stay_resolved(self, cmd):
        assert _lib._has_code_qualifier(cmd) is False, cmd
        assert _lib.resolve_git_cwd(cmd, "/s") == ("/s", True), cmd

    @pytest.mark.parametrize(
        "cmd",
        [
            "echo ${(s:e:)x}; " + _C,  # the delimiter argument of a flag is not the `e` flag (the cwd walk is stricter and stays opaque)
            "echo ${(j:,e:)x}; " + _C,
            "options[xtrace]=on; echo $x; " + _C,  # a table write that does not name globsubst enables nothing for the predicate
            "typeset -g 'options[xtrace]=on'; echo $x; " + _C,
        ],
    )
    def test_predicate_controls(self, cmd):
        assert _lib._has_code_qualifier(cmd) is False, cmd
        assert ["git", _lib.CODE_QUALIFIER_SENTINEL] not in _lib.git_segments(cmd), cmd


class TestUnreadInShellCodeIsOpaqueRound8bB3:
    """#nnnn part a, round 8b, B3 (REGRESSION against HEAD, wrong-repo fail-open): in-shell code the walk cannot read was
    kind A (directory unknown, cleared by a later literal `cd` or absolute `git -C`), but that code can run `disable cd`,
    so the 'clearing' `cd` never runs and zsh commits where it was. A dynamic command word, an `eval` whose body is built at
    run time, `emulate -c` and `source` / `.` are kind B (opaque)."""

    _TAIL = "cd /abs/s && git commit -m x -- a.py"

    @pytest.mark.parametrize(
        "head",
        [
            "x=disable; $x cd",
            "$(print disable) cd",
            "`print disable` cd",
            "eval 'x=disable; $x -m \"c*\"'",
            "x=disable; eval \"$x cd\"",
            "emulate zsh -c '${:-disable} cd'",
            "source f",
            ". ./f",
            "c[d] T",
            "c{d,} T",
        ],
    )
    def test_a_later_literal_cd_or_dash_c_does_not_clear_it(self, head):
        assert _lib.resolve_git_cwd(head + "; " + self._TAIL, "/s")[1] is False, head
        assert _lib.resolve_git_cwd(head + "; git -C /abs commit -m x -- a.py", "/s")[1] is False, head

    @pytest.mark.parametrize(
        "head",
        ["( source f )", "( x=disable; $x cd )", "bash -c 'source f'", "x=$(source f)", "source f | cat", "true | source f | cat"],
    )
    def test_in_a_subshell_or_child_it_cannot_change_this_shell(self, head):
        assert _lib.resolve_git_cwd(head + "; " + self._TAIL, "/s") == ("/abs/s", True), head


class TestZshTablesAreOpaqueRound8bB4:
    """#nnnn part a, round 8b, B3 (alias tables): `aliases`, `galiases`, `saliases`, the `dis_` tables, `builtins`,
    `commands`, `reswords` and `options` are writable parameters; every way of writing one is opaque, like `functions[...]`."""

    @pytest.mark.parametrize(
        "write",
        [
            "aliases[x]='cd ../t'; eval x",
            "set -A aliases x 'cd ../t'; eval x",
            "typeset -g 'aliases[x]=cd ../t'; eval x",
            "declare -A aliases; aliases+=(x 'cd ../t'); eval x",
            "galiases[QQ]='; cd ../t;'; eval ': QQ'",
            "saliases[c]='cd'; eval 'c ../t'",
            "aliases[git]='git -C ../t'; eval 'git status'",
            "dis_aliases[x]=1; eval x",
            "commands[git]=/tmp/other/git; eval 'git status'",
            "builtins[cd]=1; eval 'cd t'",
            "reswords[if]=1",
            "options[globsubst]=on; eval ':'",
            "x='${aliases[y]::=cd ../t}'; : ${(e)x}",
            "printf -v 'aliases[x]' 'cd ../t'; eval x",
        ],
    )
    def test_a_table_write_makes_the_commit_unresolved(self, write):
        for tail in ("git commit -m y -- a.py", "git -C /abs commit -m y -- a.py"):
            assert _lib.resolve_git_cwd(write + "; " + tail, "/s")[1] is False, (write, tail)

    @pytest.mark.parametrize(
        "cmd",
        [
            "myaliases[x]=1; git commit -m x -- a.py",
            "echo aliases; git commit -m x -- a.py",
            "git commit -m 'set aliases[x]=1 now' -- a.py",
            "myoptions=1; git commit -m x -- a.py",
        ],
    )
    def test_controls_stay_resolved(self, cmd):
        assert _lib.resolve_git_cwd(cmd, "/s") == ("/s", True), cmd


class TestEscapedExpansionInADoubleQuotedBodyRound9B1:
    """#nnnn part a, round 9, B-1 (REGRESSION against HEAD, ALLOW end to end, zsh runs it). `shlex.split` removes a backslash in
    double quotes only before `"` and `\\`, so an escaped backtick or `$` reached the nested scan with its backslash and was read as
    a literal: ``eval ": \\`git stash\\`"`` scanned as ``: \\`git stash\\``, no substitution and no verb. POSIX double quotes (and zsh)
    drop the backslash before `$`, a backtick, `"`, `\\` and a newline, so the body the shell runs is ``: `git stash` ``. The tokenizer
    now does the same, and the body is scanned for the glob-qualifier class (`${~x}`, `$~x`, `${(e)x}`) at every nesting level."""

    @pytest.mark.parametrize(
        "text, words",
        [
            ('eval ": \\`git stash\\`"', ["eval", ": `git stash`"]),
            ('bash -c "echo \\${~x}"', ["bash", "-c", "echo ${~x}"]),
            ('echo "a\\$b \\\\ \\"q\\" \\n"', ["echo", 'a$b \\ "q" \\n']),  # `\n` stays: only $ ` " \ and newline are escapes
            ('echo "a\\\nb"', ["echo", "ab"]),  # backslash-newline vanishes
            ("echo '\\`x\\`' \\$y", ["echo", "\\`x\\`", "$y"]),  # single quotes and a backslash outside quotes are shlex's
            ("echo \"it's \\`x\\`\"", ["echo", "it's `x`"]),
        ],
    )
    def test_the_tokenizer_drops_the_backslash_the_way_a_double_quote_does(self, text, words):
        assert _lib._tokenize(text) == words

    BODIES = [
        'eval ": \\`@V@\\`"',
        'eval "x=\\`@V@\\`"',
        'eval "echo \\`@V@\\`"',
        'bash -c ": \\`@V@\\`"',
        'zsh -c ": \\`@V@\\`"',
        'sh -c "echo \\`@V@\\`"',
        'trap ": \\`@V@\\`" DEBUG',
        'f() { eval ": \\`@V@\\`"; }; f',
    ]
    GLOB = [
        "x='*(e:@V@:)'; eval \": \\${~x}\"",
        "x='*(e:@V@:)'; eval \": \\$~x\"",
        "x='*(e:@V@:)'; trap \": \\${~x}\" DEBUG",
        "x='*(e:@V@:)'; f() { eval \": \\${~x}\"; }; f",
        "x='*(e:@V@:)'; bash -c \": \\${~x}\"",
        "x='*(e:@V@:)'; zsh -c \": \\${~x}\"",
        "x='*(e:@V@:)'; sh -c \": \\$~x\"",
        "x='$(@V@)'; eval \": \\${(e)x}\"",
        "x='$(@V@)'; trap \": \\${(e)x}\" DEBUG",
        "x='$(@V@)'; bash -c \": \\${(e)x}\"",
    ]

    @pytest.mark.parametrize("verb", ["git stash", "git push origin main", "git add -A", "git checkout main"])
    @pytest.mark.parametrize("template", BODIES + GLOB)
    def test_a_git_verb_hidden_in_the_body_reaches_gates_1_and_2(self, template, verb):
        segs = _lib.git_segments(template.replace("@V@", verb))
        assert any(len(a) > 1 and (a[1] == verb.split()[1] or a[1] == _lib.CODE_QUALIFIER_SENTINEL) for a in segs), (template, segs)

    @pytest.mark.parametrize("verb", ["gh pr merge 1", "firebase deploy", "git push origin main", "gcloud run deploy x"])
    @pytest.mark.parametrize("template", BODIES + GLOB)
    def test_an_outward_verb_hidden_in_the_body_asks(self, template, verb):
        import outward_action_gate as oag

        assert oag.find_outward(template.replace("@V@", verb)), template

    @pytest.mark.parametrize("template", GLOB)
    def test_a_cd_hidden_in_the_body_leaves_the_commit_unresolved(self, template):
        cmd = template.replace("@V@", "cd T") + "; git commit -m x -- a.py"
        assert _lib._has_code_qualifier(cmd) is True, cmd
        assert _lib.resolve_git_cwd(cmd, "/s")[1] is False, cmd

    @pytest.mark.parametrize(
        "cmd",
        [
            'eval "echo hi"; git commit -m x -- a.py',
            'eval "echo \\$HOME"; git commit -m x -- a.py',
            'bash -c "echo \\$HOME \\`date\\`"; git commit -m x -- a.py',
            'trap "echo \\$x" DEBUG; git commit -m x -- a.py',
            'git commit -m "fix \\`foo\\` and \\$x and \\${~y}" -- a.py',
            "eval 'echo ${x}'; git commit -m x -- a.py",
            'echo "\\${~x}"; git commit -m x -- a.py',
            "eval 'echo \\${~x}'; git commit -m x -- a.py",  # single quotes keep the backslash: `\${~x}` is escaped for the eval too
        ],
    )
    def test_controls_stay_resolved(self, cmd):
        assert _lib._has_code_qualifier(cmd) is False, cmd
        assert _lib.resolve_git_cwd(cmd, "/s") == ("/s", True), cmd


class TestGlobSubstIsCommandWideStateRound9B2:
    """#nnnn part a, round 9, B-2 (ALLOW end to end, zsh runs it). GLOB_SUBST is shell-global state, but the scan kept it local
    to one pass, did not read `setopt -m PATTERN` or a child shell's `-o globsubst` / `--globsubst`, and skipped single-quoted
    `eval` / `trap` / `emulate -c` bodies when it decided the state. An enabler anywhere in the command text, quoted or not, now
    puts every unquoted expansion in the command (and in every nested body) in the class."""

    ENABLERS = [
        "setopt -m '*subst' ; : $x",
        "setopt -m 'GLOB*' ; : $x",
        "setopt globsubst; eval ': $x'",
        "eval 'setopt globsubst'; : $x",
        "trap 'setopt globsubst' DEBUG; : $x",
        "setopt globsubst; trap ': $x' DEBUG",
        "emulate zsh -o globsubst -c 'x=1; : $x'",
        "emulate zsh -o globsubst -c ': $x'",
        "emulate sh -c ': $x'",
        "emulate -L ksh -c 'echo $x'",
        "zsh -o globsubst -c ': $x'",
        "zsh -o glob_subst -c ': $x'",
        "zsh --globsubst -c ': $x'",
        "bash -c 'setopt GLOB_SUBST; : $x'",
        "eval 'options[globsubst]=on'; : $x",
        "setopt $opt; : $x",
        "zsh -o $opt -c ': $x'",
        "eval 'unsetopt $o'; : $x",
        "eval \"setopt \\globsubst\"; : $x",
    ]

    @pytest.mark.parametrize("verb", ["git stash", "gh pr merge 1", "git push origin main", "firebase deploy"])
    @pytest.mark.parametrize("enabler", ENABLERS)
    def test_a_verb_in_a_variable_value_is_in_the_class(self, enabler, verb):
        import outward_action_gate as oag

        cmd = f"x='*(e:{verb}:)'; {enabler}"
        assert _lib._has_code_qualifier(cmd) is True, cmd
        assert oag.find_outward(cmd) == _lib.CODE_QUALIFIER_TEXT, cmd
        if verb.startswith("git"):
            assert ["git", _lib.CODE_QUALIFIER_SENTINEL] in _lib.git_segments(cmd), cmd

    @pytest.mark.parametrize("enabler", ENABLERS)
    def test_a_cd_in_a_variable_value_leaves_the_commit_unresolved(self, enabler):
        cmd = f"x='*(e:cd T:)'; {enabler}; git commit -m x -- a.py"
        assert _lib.resolve_git_cwd(cmd, "/s")[1] is False, cmd
        assert _lib.resolve_git_cwd(cmd.replace("git commit -m x -- a.py", "git -C /abs commit -m x -- a.py"), "/s")[1] is False, cmd

    @pytest.mark.parametrize(
        "cmd",
        [
            "emulate zsh -c 'git stash'",
            "emulate -L zsh -c 'git push origin main'",
            "emulate zsh -c 'gh pr merge 1'",
        ],
    )
    def test_an_emulate_c_body_is_a_body_every_scanner_reads(self, cmd):
        import outward_action_gate as oag

        assert _lib.nested_command(_lib._tokenize(cmd)) == cmd.split("'")[1]
        assert _lib.git_segments(cmd) or oag.find_outward(cmd), cmd

    @pytest.mark.parametrize(
        "cmd",
        [
            "setopt extendedglob; echo $x; git commit -m x -- a.py",
            "setopt noclobber; echo $x; git commit -m x -- a.py",
            "emulate zsh -c 'echo $x'; git commit -m x -- a.py",  # zsh mode keeps GLOB_SUBST off (the cwd walk is opaque for emulate -c anyway)
            "zsh -o extendedglob -c 'echo hi'; git commit -m x -- a.py",
            "grep -o $x file; git commit -m x -- a.py",
            "git commit -m 'setopt globsubst; : $x' -- a.py",
            "git commit -F - -- a.py <<'EOF'\nsetopt globsubst; : $x\nEOF",
            "echo $x; git commit -m x -- a.py",
        ],
    )
    def test_controls_without_an_enabler_stay_in_order(self, cmd):
        if cmd.startswith("emulate"):
            assert _lib._has_code_qualifier(cmd) is False, cmd
            return
        assert _lib._has_code_qualifier(cmd) is False, cmd
        assert _lib.resolve_git_cwd(cmd, "/s") == ("/s", True), cmd


@pytest.mark.parametrize("opt", ["--attr-source", "--config-env", "--super-prefix", "--namespace"])
def test_git_segments_skip_the_value_of_a_value_taking_global_option(opt):
    # B-4.3-r3-4: the option's VALUE was read as the subcommand (`git --attr-source HEAD reset` -> `HEAD`).
    assert _lib.git_segments(f"git {opt} VAL reset --hard HEAD") == [["git", "reset", "--hard", "HEAD"]]
    assert _lib.git_segments(f"git {opt}=VAL reset --hard HEAD") == [["git", "reset", "--hard", "HEAD"]]
    assert _lib.git_segments(f"git {opt} VAL status") == [["git", "status"]]


def test_git_segments_read_a_zsh_equals_git_as_git():
    assert _lib.git_segments("=git reset --hard HEAD") == [["git", "reset", "--hard", "HEAD"]]
    assert _lib.git_segments("sudo =git status") == [["git", "status"]]


@pytest.mark.parametrize(
    "command",
    [
        "{git,merge,x}",
        "{git,reset,--hard,HEAD}",
        "{git,checkout,x}",
        "{/usr/bin/git,merge,x}",
        "true; {git,merge,x}",
        "{git,merge,x} && true",
        "{git,merge,{a,b}}",
        "{git,1..3}",
        "env {git,merge,x}",
    ],
)
def test_split_segments_keeps_a_leading_brace_list_as_one_word(command):
    # A `{` at the head of a command that opens a brace LIST or RANGE is an expansion (`{git,merge,x}` runs
    # `git merge x`), not a brace group: cutting it at `{` and `}` left [] for git_segments and every gate waved it through.
    segs = [s for s in _lib._split_segments(command) if s.strip()]
    assert not any(s.strip() in ("{", "}") for s in segs), segs
    assert any(s.strip().startswith(("{git", "{/usr/bin/git", "env {git")) for s in segs), segs
    assert ["git", "\x00untokenizable"] in _lib.git_segments(command)


@pytest.mark.parametrize(
    "command,segments",
    [
        ("{ git merge x; }", ["{", "git merge x", "}"]),
        ("{git merge x}", ["{", "git merge x", "}"]),
        ("{ echo {a,b}; }", ["{", "echo {a,b}", "}"]),
        ("{x}", ["{", "x", "}"]),
        ("{}", ["{", "}"]),
        ("echo {a,b}", ["echo {a,b}"]),
    ],
)
def test_split_segments_still_opens_a_brace_group_that_is_not_a_list(command, segments):
    assert [s for s in _lib._split_segments(command) if s.strip()] == segments


@pytest.mark.parametrize("command", ["{ git merge x; }", "{git merge x}"])
def test_git_segments_still_reads_the_commands_inside_a_brace_group(command):
    assert _lib.git_segments(command) == [["git", "merge", "x"]]


def test_a_brace_list_program_word_that_does_not_name_git_is_not_a_sentinel():
    assert _lib.git_segments("{ls,-la}") == []
    assert _lib.git_segments("echo {git,merge}") == []


# A `$(...)` inside the braces is part of the brace word, and a quoted paren inside it does not end it (round 3, B-R2-2):
# `bash -c 'echo {git,reset,--hard,HEAD$(: ")")}'` prints `git reset --hard HEAD`.
@pytest.mark.parametrize(
    "command",
    [
        '{git,reset,--hard,HEAD$(: ")")}',
        '{git,stash$(: ")")}',
        '{git,checkout,main$(: ")")}',
        "{git,reset,--hard,HEAD$(: ')')}",
        '{git,reset,--hard,HEAD$(: "(")}',
        '{git,reset,--hard,HEAD$(: \\))}',
        '{git,reset,--hard,HEAD$(echo $(: ")"))}',
        'true; {git,stash$(: ")")} && true',
        "{git,stash,`:`}",
        "{git,reset,--hard,`echo x`}",
        "{git,reset,--hard,`echo \\`x\\``}",
    ],
)
def test_a_quoted_paren_inside_a_dollar_paren_in_a_brace_list_keeps_it_one_word(command):
    assert _lib._brace_expansion_end(command, command.index("{")) is not None
    assert ["git", "\x00untokenizable"] in _lib.git_segments(command)


@pytest.mark.parametrize(
    "command",
    ['{echo,ls,$(: ")")}', "{echo,a,$(: ')')}", '{ls,x$(echo ")")y}', 'echo {git,reset,$(: ")")}', "{echo,ls,`:`}"],
)
def test_a_dollar_paren_with_a_quoted_paren_in_a_brace_list_that_runs_no_git_is_not_a_sentinel(command):
    assert _lib.git_segments(command) == []


@pytest.mark.parametrize(
    "command,end",
    [
        ("{a,b}x", 5),
        ("{a}", None),
        ("{a,b", None),
        ("{a, b}", None),
        ("{a,b;c}", None),
        ('{a,"b c"}', 9),
        ("{a,b$(c d)}", 11),
        ('{a,b$(c ")" d)}', 15),
        ('{a,b$(c "(" d)}', 15),
        ('{a,"b}', None),
        ("{a,$(b,{c})}x", 12),
        ("{1..3}", 6),
        ("{a,`b c`}", 9),
    ],
)
def test_brace_expansion_end_reads_the_word_with_quotes_and_substitutions(command, end):
    assert _lib._brace_expansion_end(command, 0) == end


# A paren between backticks inside a `$(...)` in the braces closes nothing, and neither does a paren in a `<(...)` (round 4,
# B-R3-1): `/bin/bash -c '{./argv.sh,reset,--hard,HEAD$(echo `)`)}'` runs `reset --hard HEAD`. The reader used to end
# the substitution at the backtick-quoted `)`, call the brace "not an expansion" and let the splitter cut the word.
_UNREADABLE_SUBSTITUTION_BRACE_WORDS = [
    "{git,reset,--hard,HEAD$(echo `)`)}",
    "{git,reset,--hard,HEAD$(echo `echo \\)`)}",
    "{git,reset,--hard,HEAD$(echo `(`)}",
    "{git,branch,-D,x,<(:)}",
    "{git,branch,-D,x,>(:)}",
    "{git,branch,-D,x,<(echo `)`)}",
    "{git,reset,--hard,HEAD`echo \\`)\\``}",
    "true; {git,reset,--hard,HEAD$(echo `)`)} && true",
    # what the reader cannot model inside a substitution fails closed too
    "{git,reset,--hard,HEAD$(case x in x) :;; esac)}",
    "{git,reset,--hard,HEAD$(: # )\n)}",
    '{git,reset,--hard,"HEAD$(echo ")")"}',
    "{git,reset,--hard,HEAD${x:-)}}",
    "{git,reset,--hard,HEAD${x:- }}",
    "{git,reset,--hard,$'\\')'}",
    "{git,reset,--hard,HEAD$(: # \"\n)}",
]


def _wrapped(command: str, wrapper: str) -> str:
    """`command` bare, or as the body of a `bash -c` / `/bin/bash -c` the way the shell would be handed it."""
    return command if wrapper == "bare" else f"{wrapper} {shlex.quote(command)}"


_WRAPPERS = ["bare", "bash -c", "/bin/bash -c"]


@pytest.mark.parametrize("command", _UNREADABLE_SUBSTITUTION_BRACE_WORDS)
@pytest.mark.parametrize("wrapper", _WRAPPERS)
def test_a_brace_list_naming_git_with_a_substitution_the_reader_cannot_close_is_a_sentinel(command, wrapper):
    wrapped = _wrapped(command, wrapper)
    assert ["git", "\x00untokenizable"] in _lib.git_segments(wrapped), wrapped


@pytest.mark.parametrize(
    "command",
    [
        "{echo,hi,$(echo `)`)}",
        "{echo,hi,<(:)}",
        "{echo,hi,>(:)}",
        "{ls,$(echo `(`)}",
        "echo {git,reset,$(echo `)`)}",
        "echo {git,branch,<(:)}",
        "{echo,hi,${x:-)}}",
        "{ls,$'\\')'}",
    ],
)
@pytest.mark.parametrize("wrapper", _WRAPPERS)
def test_a_brace_list_with_a_substitution_the_reader_cannot_close_that_runs_no_git_is_not_a_sentinel(command, wrapper):
    wrapped = _wrapped(command, wrapper)
    assert _lib.git_segments(wrapped) == [], wrapped


@pytest.mark.parametrize(
    "command",
    [
        "{a,b$(c d}",
        "{a,`b c}",
        "{a,b$(c d) e}",
        "{a,b`c` d}",
        "{a,<(b) c}",
        '{a,"b$(c" d}',
    ],
)
def test_brace_expansion_end_fails_closed_on_a_brace_that_held_a_substitution_and_never_closed(command):
    assert _lib._brace_expansion_end(command, 0) is not None


@pytest.mark.parametrize("command", ["{a,b c}", "{a,b;c}", "{a, b}", "{a,b", '{a,"b}', "{a}", "{ a$(b) }"])
def test_brace_expansion_end_still_says_no_to_a_brace_that_held_no_substitution_or_started_with_space(command):
    assert _lib._brace_expansion_end(command, 0) is None


def test_brace_expansion_end_memo_gives_each_brace_the_answer_a_fresh_scan_gives():
    command = "{a,{b,c},{d}} {e,f} {g"
    memo: dict[int, int | None] = {}
    for i, ch in enumerate(command):
        if ch == "{":
            assert _lib._brace_expansion_end(command, i, memo) == _lib._brace_expansion_end(command, i)


# A run of braces is read once, not once per brace: a long command of glued `{` cost O(n^2) in the first round-3 draft
# (16 s at 12000 braces, past a hook timeout), so the gates could time out on a command bash runs.
@pytest.mark.parametrize(
    "command",
    [
        "{" * 20000 + " 2>/dev/null; git reset --hard",
        "{$(" * 6000 + " 2>/dev/null; git reset --hard",
    ],
    ids=["glued", "dollar-paren"],
)
def test_a_long_run_of_braces_is_split_in_linear_time(command):
    import time

    start = time.monotonic()
    segs = _lib.git_segments(command)
    elapsed = time.monotonic() - start
    assert elapsed < 4.0, elapsed
    assert ["git", "reset", "--hard"] in segs or ["git", "\x00untokenizable"] in segs, segs[:3]


# ---------------------------------------------------------------------------------------------------------------------
# A program word the shell builds (#nnnn cycle 2, B-R4-1; GH #nnnn). `_split_segments` cuts a word at `$(` and at a
# backtick, and `git_segments` only matched a program whose basename is `git`, so `git$(:) reset --hard HEAD`,
# `gi${x}t branch -D main` and `{git$(:),reset,--hard,HEAD}` came back as no git segment at all. Now an item whose
# program word holds a `$` or a backtick (or is a brace list that does), with a guarded git subcommand behind it, is the
# untokenizable sentinel. Deny tests pin EACH shape (the substitution at the end, mid-word, the whole word, a brace list);
# the allow controls pin that a dynamic program with no git subcommand behind it stays [].
# ---------------------------------------------------------------------------------------------------------------------
_SENTINEL = ["git", "\x00untokenizable"]
_BUILT_PROGRAM_WORDS = [
    "git$(:)",
    "git``",
    "git`:`",
    "git${x}",
    "git$x",
    "gi$(:)t",
    "g`:`it",
    "gi${x}t",
    "gi$x't'",
    "${x}git",
    "$G",
    "${G}",
    '"$G"',
    "$(echo git)",
    "`echo git`",
    "${G:-git}",
]
_BUILT_PROGRAM_TAILS = ["reset --hard HEAD", "branch -D main", "checkout main", "push origin main"]


@pytest.mark.parametrize("tail", _BUILT_PROGRAM_TAILS)
@pytest.mark.parametrize("word", _BUILT_PROGRAM_WORDS)
@pytest.mark.parametrize("wrapper", ["bare", "bash -c", "sh -c", "zsh -c", "eval"])
def test_git_segments_surfaces_a_program_word_the_shell_builds_with_a_guarded_subcommand(word, tail, wrapper):
    command = _wrapped(f"{word} {tail}", wrapper)
    assert _SENTINEL in _lib.git_segments(command), command


_BUILT_BRACE_WORDS = [
    "{git$(:),reset,--hard,HEAD}",
    "{git``,reset,--hard,HEAD}",
    "{git`:`,reset,--hard,HEAD}",
    "{gi${x}t,reset,--hard,HEAD}",
    "{gi$(:)t,branch,-D,main}",
    "{g`:`it,checkout,main}",
    '{git$(: ")}"),reset,--hard,HEAD}',
    "{$G,push,origin,main}",
    "env {git$(:),reset,--hard,HEAD}",
    "true; {git$(:),reset,--hard,HEAD} && true",
]


@pytest.mark.parametrize("wrapper", ["bare", "bash -c", "sh -c", "zsh -c", "eval"])
@pytest.mark.parametrize("command", _BUILT_BRACE_WORDS)
def test_git_segments_surfaces_a_brace_list_whose_program_word_the_shell_builds(command, wrapper):
    wrapped = _wrapped(command, wrapper)
    assert _SENTINEL in _lib.git_segments(wrapped), wrapped


@pytest.mark.parametrize(
    "command",
    [
        "$PY script.py",
        "$PY script.py checkout",
        "$PY -m pytest -k reset",
        '"$(command -v python3)" -V',
        "$G status",
        "$G log --oneline -5",
        "git$(:) status",
        "gi${x}t diff HEAD~1 -- a.py",
        "{git$(:),status}",
        "{$PY,script.py}",
        "{echo,reset,$(date)}",
        "$HOME/bin/tool reset",
        "${LANE_DIR}/bin/tool checkout",
        "echo $G reset --hard",
        "echo gi${x}t reset --hard",
        "$PY -c 'print(1)'",
        "echo {a,b}",
        "echo ${x}",
        "echo ${#arr[@]}",
    ],
)
def test_git_segments_leaves_a_dynamic_program_without_a_guarded_subcommand_alone(command):
    assert _lib.git_segments(command) == [], command


@pytest.mark.parametrize(
    ("command", "segments"),
    [
        ("echo $(git rev-parse HEAD)", [["git", "rev-parse", "HEAD"]]),
        ("git status", [["git", "status"]]),
        ("git log --oneline -5", [["git", "log", "--oneline", "-5"]]),
        ("git diff HEAD~1 -- a.py", [["git", "diff", "HEAD~1", "--", "a.py"]]),
        ("{ git status; }", [["git", "status"]]),
        ('git log --format="%H $x"', [["git", "log", "--format=%H $x"]]),
        ('git diff "$base" HEAD', [["git", "diff", "$base", "HEAD"]]),
        ('git commit -m "cost $5" -- a.py', [["git", "commit", "-m", "cost $5", "--", "a.py"]]),
        ('git log -n "${#list[@]}"', [["git", "log", "-n", "${#list[@]}"]]),
    ],
)
def test_git_segments_reads_a_static_git_program_as_before(command, segments):
    assert _lib.git_segments(command) == segments


@pytest.mark.parametrize(
    ("tokens", "expected"),
    [
        (["git$__SUBST__", "reset", "--hard"], True),
        (["gi${x}t", "branch", "-D", "main"], True),
        (["gi${x}t", "branch", "--list"], False),
        (["$G", "-C", "d", "checkout", "x"], True),
        (["$G", "add", "."], True),
        (["$G", "add", "a.py"], False),
        (["$G", "commit", "-m", "x"], True),
        (["$G", "worktree", "list"], True),
        (["$G"], False),
        (["$PY", "script.py", "reset"], False),
        (["git", "reset", "--hard"], False),
        (["$HOME/bin/git-x", "reset"], False),
        (["/usr/bin/gi${x}t", "reset"], True),
        (["/opt/${d:-a/b}/gi${x}t", "reset"], True),
        (["git${IFS}reset${IFS}--hard"], True),
        (["git${IFS}status"], False),
        (["{git$__SUBST__,reset,--hard}"], True),
        (["{gi${x}t,reset,--hard}"], True),
        (["{git,reset}"], False),
        (["{echo,reset,$X}"], False),
    ],
)
def test_dynamic_program_carries_guarded_git_subcommand(tokens, expected):
    assert _lib._dynamic_program_carries_git_subcommand(tokens) is expected, tokens
