#!/usr/bin/env python3
"""outward_action_gate -- PreToolUse:Bash ASK gate for outward / irreversible actions (plan P1.3).

WHY: `permissions.ask` prefix rules (`Bash(git push:*)` ...) only match the command's literal prefix, so
`git -C dir push`, `cd x && git push`, `ENV=1 git push`, `bash -c 'git push'` and any wrapper script
that pushes inside itself were never prompted. This gate parses the command with the same tokenizer
the other Bash gates use and returns permissionDecision "ask" (never deny) for every outward shape.
Ask is the point: the operator approves each outward action, remotely if away (ruling 15). A push, a PR open and a
merge are the exception (CAR-22, the KEY-8638 answer): `protected_target_ask` judges them, and gate 7 asks only for
one into a protected branch, or one it cannot read; one into a working branch raises no prompt. The live hook
live/hooks/protected-branch-ask.py runs the same function from byte-copies of this module and _lib.py.

Reached via pretooluse_bash.py AFTER every deny gate (an approved prompt must never skip a deny).
Reads `bash_gate.sh` fast-path widening: that shim only hands commands containing the tokens listed in
FAST_PATH_TOKENS to the dispatcher; keep the two in step (test_bash_gate_patterns.sh pins it).

EXEMPT: hooks/runtime_mirror_sync.py (ruling 14) runs as a hook subprocess, not a Bash tool call, so
this gate never sees it.

Patterns (see _match): git push; git filter-branch; git branch create/rename/copy/force/track (listing stays free);
gh pr create|merge; gh issue delete; gh api with a mutating method (-X/--method POST|PATCH|PUT|DELETE, or an implied
POST via a body flag in any spelling: -f/-F/--raw-field/--field/--input, bundled or `--flag=v`) or a GraphQL
`mutation` (or a GraphQL body this gate cannot read: --input, `query=@file`, a `query=` that is empty or starts
with `$`, a `$(` or backtick in a word); gh release create; gh workflow run; gh repo delete;
gcloud run deploy|services update; gcloud auth
login|activate-service-account|revoke|application-default login; gcloud config set; gcloud run services|revisions|jobs delete, projects delete, secrets delete, secrets versions
destroy; firebase deploy; firebase firestore:delete (and firestore:databases:delete, also as `npx firebase-tools`);
bq rm; and the WRAPPERS below. Reads stay free (gh api GET, git push --help, gcloud auth print-access-token).
gh api arguments are parsed the way gh (pflag) parses them by _gh_api_parse (#nnnn): the VALUE of a value flag
(-H/--header, -X/--method, -f/-F/--raw-field/--field, --input, -q/--jq, -t/--template, -p/--preview, --hostname,
--cache, -R/--repo) is consumed, never read as the endpoint, the GraphQL marker or the method, `--flag=v`, `-Xv`,
`-X=v` and bundled shorthand (`-iXPOST`, `-iX POST`, `-if ref=x`) are read, and `--` ends the flags. The method is
the parsed -X/--method value only, else POST with a body flag, else GET. An unknown flag, a value flag with no value
or a method other than GET/HEAD/OPTIONS asks (fail closed). The routine issues/labels exemption (gh_issue.* edits)
applies only when there is at least one positional, EVERY positional matches `repos/<o>/<r>/(issues|labels)` once its
`?query` is stripped, none holds `..` or `%2e` (any case), and no explicit method is DELETE or unreadable. GraphQL is
recognised from the first positional (`graphql`, `/graphql`, `.../graphql`), never from a flag value.
gh flags (`-R/--repo VALUE`, `-X POST`, `--title t`) may sit before or between the gh command words, and gcloud
flag values (`--project p`) between the gcloud command words; a word right after a flag counts as a possible value,
so these matches can only over-ask. Pass-through programs are unwrapped with their option values, bundled short
flags included (`sudo -u U`, `sudo -iu U`, `nice -n N`, `timeout [-s SIG] DURATION`, `env -u NAME`, `stdbuf -o L`,
`time -o F`, `ionice`, `npx`/`bunx -p PKG`, and the launchers `caffeinate`, `script`, `setsid`, `unbuffer`, `taskset`
and `chrt` with their option values and positional operand, an unknown launcher flag failing closed: #nnnn part
c); a `pkg@version` program name counts as `pkg`; and a command-string
value (`npx -c 'cmd'`, `env -S 'cmd'`) is checked as a `sh -c` body.

The dispatcher (pretooluse_bash.py gate 7) owns the live behaviour: a fault there asks on anything that could
be outward, and CSA_NO_OUTWARD_ASK=1 suppresses only the main-session ask (a subagent is still denied), and never a protected-target ask. This
module's own main() is not registered as a hook; it exits 0 on any error or with CSA_NO_OUTWARD_ASK=1.
CSA_DISABLE_HOOKS=1 disables everything.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
import time
from dataclasses import dataclass
from typing import NamedTuple

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _lib  # noqa: E402

HOOK_NAME = "outward_action_gate"

# Executable basenames (script names) that push / merge / deploy inside themselves. Filled from
# plans/token_audit_2026-10-14/P0_push_forensics.md.
# Source-confirmed pushing wrappers (P0_push_forensics.md section 6/9). NOT lane.sh, safe_commit.*, kit.sh,
# gh_issue.* (verified non-pushing). A name match is a floor; the verb gates above are the real control.
WRAPPER_RE = re.compile(
    r"^(mk_release_pr\.py|deploy-[\w.-]+\.sh|deploy_[\w.]+\.(sh|py)|wire_push_subscription\.sh|release_chain\.sh"
    r"|merge_[\w.]+\.(sh|py)|hotfix-to-production[\w.-]*|promote[\w.-]*\.sh)$"
)
WRAPPERS: tuple[str, ...] = ("mk_release_pr", "deploy-", "deploy_", "wire_push_subscription", "release_chain",
                             "merge_", "hotfix-to-production", "promote")

# Substrings the bash_gate.sh fast path must match so this gate is reached at all. "gh ", "hub " and "gt " are
# bounded words there, not bare substrings; so are the PRWORDS (CAR-22 C3), which the shim spells lower case, first
# letter upper and all upper.
FAST_PATH_TOKENS: tuple[str, ...] = ("gh ", "hub ", "gt ", "firebase", "bq ", "sh -c") + WRAPPERS

# Control words, pass-through wrappers and nested commands are read by the shared _lib helpers
# (unwrap_command, nested_command), the same ones git_segments() uses for gates 1 and 2 (#nnnn).
# gh flags that take a value and may sit before or between the command words (`gh -R o/r issue delete 5`).
_GH_VALUE_FLAGS = {"-R", "--repo"}
_HELP = {"--help", "-h", "--version"}


def _basename(tok: str) -> str:
    return os.path.basename(tok)


# --- gh api argument parsing (#nnnn) ---------------------------------------------------------------
# gh reads its flags with spf13/pflag, so the gate must read them the same way: a value flag takes the NEXT word
# whatever that word looks like (`-H -XGET` is a header whose text is `-XGET`; `-H graphql` a header whose text is
# `graphql`), short flags bundle (`-iXPOST`, `-iX POST`, `-if ref=x`: booleans, then the first value flag takes the
# rest of the bundle or the next word), a value attaches as `--flag=v`, `-Xv` or `-X=v`, and `--` ends the flags.
# Anything this table does not know fails closed (see _gh_api_is_mutating), never "boolean".
_GH_API_SHORT_VALUE = frozenset("HXfFqtpR")  # -H -X -f -F -q -t -p, and -R (kept for `gh -R o/r api ...`)
_GH_API_SHORT_BOOL = frozenset("ih")  # -i/--include, -h/--help
_GH_API_LONG_VALUE = frozenset({"--header", "--method", "--raw-field", "--field", "--input", "--jq", "--template",
                                "--preview", "--hostname", "--cache", "--repo"})
_GH_API_LONG_BOOL = frozenset({"--include", "--paginate", "--silent", "--verbose", "--slurp", "--help", "--version"})
# What a value flag means for the decision: the HTTP method, a body field (implies POST) or a body file.
_GH_API_KIND = {"X": "method", "--method": "method", "f": "field", "F": "field", "--raw-field": "field",
                "--field": "field", "--input": "input"}
# Methods that read; every other explicit method (or one this gate cannot read, `-X "$M"`) asks.
_READ_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
# The routine issue/label exemption holds for these explicit methods only (never DELETE, never an unreadable one).
_ROUTINE_METHODS = _READ_METHODS | {"POST", "PATCH", "PUT"}


class _GhApi(NamedTuple):
    positionals: tuple[str, ...]  # the words that are not flags and not flag values (gh takes exactly one: the endpoint)
    methods: tuple[str, ...]  # every explicit -X/--method value, upper-cased, in order
    fields: tuple[str, ...]  # every -f/-F/--field/--raw-field value (`key=value`)
    has_input: bool  # --input given (the body comes from a file or stdin)
    ok: bool  # False: an unknown flag or a value flag with no value, so the command cannot be read

    @property
    def has_body(self) -> bool:
        """Any -f/-F/--raw-field/--field/--input, in any spelling."""
        return bool(self.fields) or self.has_input

    @property
    def method(self) -> str:
        """The effective method: the last explicit one (pflag keeps the last), else POST with a body, else GET."""
        return self.methods[-1] if self.methods else ("POST" if self.has_body else "GET")

    @property
    def is_graphql(self) -> bool:
        """The endpoint (the first positional) is GraphQL: `graphql`, `/graphql` or `.../graphql`."""
        if not self.positionals:
            return False
        ep = self.positionals[0].split("?", 1)[0].strip("/")
        return ep == "graphql" or ep.endswith("/graphql")


def _gh_api_parse(tokens: list[str]) -> _GhApi:
    """Parse `[gh, api, *args]` the way gh does, consuming every flag value (see the table above)."""
    args = tokens[2:]
    positionals: list[str] = []
    methods: list[str] = []
    fields: list[str] = []
    has_input = False
    ok = True
    flags_done = False
    n = len(args)
    i = 0

    def note(flag: str, value: str) -> None:
        nonlocal has_input
        kind = _GH_API_KIND.get(flag)
        if kind == "method":
            methods.append(value.upper())
        elif kind == "field":
            fields.append(value)
        elif kind == "input":
            has_input = True

    while i < n:
        t = args[i]
        i += 1
        if flags_done or t == "-" or not t.startswith("-"):
            positionals.append(t)
        elif t == "--":
            flags_done = True
        elif t.startswith("--"):
            name, eq, value = t.partition("=")
            if name in _GH_API_LONG_BOOL:
                continue
            if name not in _GH_API_LONG_VALUE:
                ok = False
                continue
            if not eq:
                if i >= n:
                    ok = False
                    break
                value = args[i]
                i += 1
            note(name, value)
        else:
            j = 1
            while j < len(t):
                c = t[j]
                if c in _GH_API_SHORT_BOOL:
                    j += 1
                    continue
                if c not in _GH_API_SHORT_VALUE:
                    ok = False
                    break
                rest = t[j + 1:]
                if len(rest) > 1 and rest[0] == "=":
                    value = rest[1:]  # `-X=POST`
                elif rest:
                    value = rest  # `-XPOST`, `-iFref=x`
                elif i < n:
                    value = args[i]  # `-X POST`, `-iX POST`: the next word, even one that starts with `-`
                    i += 1
                else:
                    ok = False
                    break
                note(c, value)
                break
    return _GhApi(tuple(positionals), tuple(methods), tuple(fields), has_input, ok)


_ROUTINE_ENDPOINT = re.compile(r"^/?repos/[^/]+/[^/]+/(issues|labels)(/|$)")


def _routine_endpoint(endpoint: str) -> bool:
    """`repos/<o>/<r>/(issues|labels)...` with the query string stripped and no `..` / `%2e` traversal
    (`?x=/issues/` must not exempt a push)."""
    if ".." in endpoint or "%2e" in endpoint.lower():
        return False
    return bool(_ROUTINE_ENDPOINT.match(endpoint.split("?", 1)[0]))


def _gh_api_opaque_graphql(p: _GhApi, tokens: list[str]) -> bool:
    """A GraphQL body this gate cannot read, so it cannot tell a query from a mutation: a body file or stdin
    (`--input`, `-F query=@q.graphql`, `-f query=@-`), a `query=` that is empty or starts with `$` (the text comes
    from a shell substitution or variable; an unquoted `$(...)` splits off, leaving `query=`), or a `$(` / backtick
    inside a word. A bare `$` elsewhere is NOT a trigger: GraphQL variables (`query($owner: String!)`) use it."""
    if p.has_input:
        return True
    for f in p.fields:
        key, _, value = f.partition("=")
        if key == "query" and (not value.strip() or value.lstrip()[0] in "@$"):
            return True
    return any("$(" in t or "`" in t for t in tokens[2:])


def _gh_api_is_mutating(tokens: list[str]) -> str | None:
    p = _gh_api_parse(tokens)
    if not p.ok:
        return "gh api with a flag this gate cannot read"
    # Routine issue/label edits (gh_issue.* does these constantly) stay free: every positional must be a routine
    # endpoint and the method a readable non-DELETE one.
    if p.positionals and all(m in _ROUTINE_METHODS for m in p.methods) and all(map(_routine_endpoint, p.positionals)):
        return None
    if p.is_graphql:
        # GraphQL is always sent as POST, so -f/-F do not imply a write: only a `mutation` does.
        if _gh_api_opaque_graphql(p, tokens):
            return "gh api GraphQL with a query this gate cannot read"
        return "gh api GraphQL mutation" if any(re.search(r"\bmutation\b", t) for t in tokens[2:]) else None
    if any(m not in _READ_METHODS for m in p.methods):
        return "gh api with a mutating method"
    if not p.methods and p.has_body:
        return "gh api with body fields (implied POST)"
    if any(re.search(r"\bmutation\b", t) for t in tokens[2:]):
        return "gh api GraphQL mutation"
    return None


def _gcloud_words(rest: list[str]) -> list[tuple[str, bool]]:
    """gcloud's non-flag tokens, each paired with whether it may be a flag's VALUE (it directly follows a
    `--flag` / `-f` token with no `=`), since gcloud lets `--project p` sit between command words."""
    out = []
    for i, t in enumerate(rest):
        if not t.startswith("-"):
            prev = rest[i - 1] if i else ""
            out.append((t, prev.startswith("-") and "=" not in prev))
    return out


def _has_cmd_seq(words: list[tuple[str, bool]], seq: tuple[str, ...]) -> bool:
    """`seq` appears in order, with only possible flag values between its words (`run --project p services
    delete`). Over-matching (a boolean flag followed by a stray word) only ever adds an ask."""
    for i, (w, _) in enumerate(words):
        if w != seq[0]:
            continue
        k, j = 1, i + 1
        while k < len(seq) and j < len(words):
            if words[j][0] == seq[k]:
                k += 1
            elif not words[j][1]:
                break
            j += 1
        if k == len(seq):
            return True
    return False


def _gh_words(rest: list[str]) -> list[tuple[str, set[str], int]]:
    """Every possible (command group, possible second words, index of the group in `rest`) for a gh command.
    Drops `-R/--repo VALUE` and other flags wherever they sit. A word right after an unknown flag may be that
    flag's value (`gh -X POST api`, `gh pr --title t create`), so the word after it is a candidate too, for the
    group and for the second word alike (only ever adds an ask)."""
    pos: list[tuple[int, str, bool]] = []
    skip = False
    for i, t in enumerate(rest):
        if skip:
            skip = False
            continue
        if t in _GH_VALUE_FLAGS:
            skip = True
            continue
        if t.startswith("-"):
            continue
        prev = rest[i - 1] if i else ""
        pos.append((i, t, prev.startswith("-") and "=" not in prev))
    out = []
    for g, (gi, group, group_maybe_value) in enumerate(pos):
        seconds = set()
        for _, w, maybe_value in pos[g + 1:]:
            seconds.add(w)
            if not maybe_value:
                break
        out.append((group, seconds, gi))
        if not group_maybe_value:
            break
    return out


# `git branch` (2026-10-22, operator): listing and inspection stay free; creating, renaming, copying,
# force-moving or re-tracking a branch asks. block_branch_ops denies the plain -d/-D/--delete forms first;
# every other delete spelling (-rd, --del) asks here. Replaces the blanket `Bash(git branch:*)` ask rule,
# which a prefix rule cannot narrow (create = a bare positional name). git accepts any unambiguous prefix of
# a long option (`--cop` = `--copy`), so a long token that prefixes any change flag counts as a change.
_BRANCH_LIST_FLAGS = {"-l", "--list", "-a", "--all", "-r", "--remotes", "--show-current", "--contains",
                      "--no-contains", "--merged", "--no-merged", "--points-at"}
_BRANCH_VALUE_FLAGS = {"--contains", "--no-contains", "--merged", "--no-merged", "--points-at", "--format",
                       "--sort"}
_BRANCH_CHANGE_FLAGS = {"-m", "-M", "--move", "-c", "-C", "--copy", "-f", "--force", "-u",
                        "--set-upstream-to", "--unset-upstream", "--edit-description", "-t", "--track",
                        "--no-track", "--create-reflog", "--recurse-submodules", "-d", "-D", "--delete"}
_BRANCH_CHANGE_SHORT = set("mMcCfutdD")
_BRANCH_CHANGE_LONG = {f for f in _BRANCH_CHANGE_FLAGS if f.startswith("--")}
_BRANCH_KNOWN_LONG = _BRANCH_CHANGE_LONG | {f for f in _BRANCH_LIST_FLAGS | _BRANCH_VALUE_FLAGS
                                            if f.startswith("--")}


def _resolve_long(flag: str) -> str:
    """Map an abbreviated long option to its full name; a prefix of any change flag resolves to a change."""
    if flag in _BRANCH_KNOWN_LONG or flag == "--":
        return flag
    hits = [f for f in _BRANCH_KNOWN_LONG if f.startswith(flag)]
    change = [f for f in hits if f in _BRANCH_CHANGE_LONG]
    if change:
        return change[0]
    return hits[0] if len(hits) == 1 else flag


def _git_branch_change(args: list[str]) -> str | None:
    listing = False
    positional = False
    skip = False
    for t in args:
        if skip:
            skip = False
            continue
        flag = t.split("=", 1)[0]
        if flag.startswith("--"):
            flag = _resolve_long(flag)
        if flag in _BRANCH_CHANGE_FLAGS:
            return "git branch create/rename/move"
        if t.startswith("-") and not t.startswith("--") and len(t) > 2 and set(t[1:]) & _BRANCH_CHANGE_SHORT:
            return "git branch create/rename/move"
        if flag in _BRANCH_LIST_FLAGS:
            listing = True
        if flag in _BRANCH_VALUE_FLAGS and "=" not in t:
            skip = True
            continue
        if not t.startswith("-"):
            positional = True
    return "git branch create/rename/move" if positional and not listing else None


def _match(tokens: list[str]) -> str | None:
    """Return a reason string when this single command (already prefix-stripped) is outward."""
    if not tokens:
        return None
    prog = re.sub(r"(?<=.)@[^/]*$", "", _basename(tokens[0]))  # `npx firebase-tools@latest` names firebase-tools
    rest = tokens[1:]
    if any(t in _HELP and (i == 0 or not rest[i - 1].startswith("-")) for i, t in enumerate(rest)):
        # A real help flag. A help-looking token directly after another flag (`--title -h`) is that flag's
        # VALUE, so it does not skip the ask.
        return None
    if prog == "git":
        g = _lib._strip_git_globals(tokens)
        if len(g) >= 2 and g[1] == "push":
            return "git push"
        if len(g) >= 2 and g[1] == "filter-branch":
            return "git filter-branch"
        if len(g) >= 2 and g[1] == "branch":
            return _git_branch_change(g[2:])
        return None
    if prog == "gh" and rest:
        verbs = {"pr": ("create", "merge"), "issue": ("delete",), "release": ("create", "delete", "edit", "upload"),
                 "workflow": ("run", "enable", "disable"), "repo": ("delete", "create", "edit", "archive", "rename"),
                 "secret": ("set", "delete"), "variable": ("set", "delete")}
        for a, bs, ai in _gh_words(rest):
            for b in sorted(bs):
                if b in verbs.get(a, ()):
                    return f"gh {a} {b}"
            if a == "api":
                # every other token, including flags given before `api` (`gh -X POST api ...`)
                r = _gh_api_is_mutating([tokens[0], "api"] + rest[:ai] + rest[ai + 1:])
                if r:
                    return r
        return None
    if prog == "gcloud":
        words = _gcloud_words(rest)
        seqs = [("run", "deploy"), ("run", "services", "update"), ("run", "services", "update-traffic"),
                ("run", "services", "replace"), ("run", "jobs", "deploy"), ("run", "jobs", "update"),
                ("builds", "submit"), ("functions", "deploy"), ("app", "deploy"), ("scheduler", "jobs", "create"),
                ("scheduler", "jobs", "update")]
        if any(_has_cmd_seq(words, q) for q in seqs):
            return "gcloud deploy/update"
        delseqs = [("run", "services", "delete"), ("run", "revisions", "delete"), ("run", "jobs", "delete"),
                   ("projects", "delete"), ("secrets", "delete"), ("secrets", "versions", "destroy")]
        if any(_has_cmd_seq(words, q) for q in delseqs):
            return "gcloud delete"
        authseqs = [("auth", "login"), ("auth", "activate-service-account"), ("auth", "revoke"),
                    ("auth", "application-default", "login"), ("auth", "application-default", "revoke")]
        if any(_has_cmd_seq(words, q) for q in authseqs):
            return "gcloud auth identity change"
        if _has_cmd_seq(words, ("config", "set")) or _has_cmd_seq(words, ("config", "configurations", "activate")):
            return "gcloud config change"
        return None
    if prog in ("firebase", "firebase-tools") and "deploy" in rest:
        return "firebase deploy"
    if prog in ("firebase", "firebase-tools") and ("firestore:delete" in rest or "firestore:databases:delete" in rest):
        return "firebase firestore:delete"
    if prog == "bq" and "rm" in rest:
        return "bq rm"
    if WRAPPER_RE.match(prog):
        return f"wrapper {prog}"
    if prog.startswith(("python", "bash", "sh", "zsh", "node")):
        # `python3 path/mk_release_pr.py ...`, `bash scripts/deploy-x.sh ...`
        for t in rest:
            if WRAPPER_RE.match(_basename(t)):
                return f"wrapper {_basename(t)}"
            if not t.startswith("-"):
                break
        # `python3 -c "subprocess.run(['git','push'])"` style interpreters shelling out to an outward verb
        if any(t in ("-c", "-e") for t in rest[:2]):
            body = " ".join(rest)
            if re.search(r"subprocess|os\.system|exec", body) and re.search(
                    r"git['\", ]+push|gh['\", ]+pr['\", ]+(create|merge)|gcloud.*(deploy|update)", body):
                return "interpreter shelling out to an outward command"
    return None


# Raw-text outward verbs, for text the tokenizer cannot read and for nesting past the depth limit.
_RAW_OUTWARD = re.compile(r"\bgit\b.*\bpush\b|\bgh\s+(pr\s+(create|merge)|api|release|workflow)|gcloud\s+(run|auth|config)|\bgcloud\b.*\b(delete|destroy)\b|\bgit\b.*\bfilter-branch\b|\bgh\s+issue\s+delete|\bgh\s.*\b(delete|merge|create|api)\b|\bgcloud\b.*\bdeploy\b|firebase\S*\s+deploy|firestore:(databases:)?delete|\bbq\s+rm")


def find_outward(command: str, cwd: str | None = None, _depth: int = 0, _judged: bool = False,
                 cwd_trusted: bool = True) -> str | None:
    """Reason string if any segment of `command` is an outward action, else None.

    CAR-22 (gate 7 narrowed under the KEY-8638 answer): a push, a PR open and a merge are judged once, at depth 0, by
    `protected_target_ask` over the whole text, in the directory `cwd` (None: unknown, so every push and PR asks, which
    is what a caller that passes no directory got before). Its reason carries PT_PREFIX. When it is silent, `_match`'s
    "git push", "gh pr create" and "gh pr merge" are skipped (at every depth: the depth-0 judgment already read the whole
    text), and every other outward verb asks as before."""
    if not command:
        return None
    if _lib._has_code_qualifier(command):
        # A zsh glob qualifier that runs code (`*(e:'gh pr merge 1':)`, `*(e:'firebase deploy':)`, `*(+func)`, or a GLOB_SUBST
        # expansion that lets a variable hold one) hides its code from every segment and runs in this shell. The code can hold
        # ANY outward verb (git, gh, gcloud, firebase, bq, a wrapper), so the ask is on the class, not on a verb set the gate
        # would have to read out of text it cannot parse (#nnnn part a, round 8b, B1b). One predicate feeds gates 1, 2, 7
        # and the cwd resolver.
        return _lib.CODE_QUALIFIER_TEXT
    if _depth == 0 and not _judged:
        try:
            pt = protected_target_ask(command, cwd, FLOOR_SETS, cwd_trusted=cwd_trusted)
        except Exception as e:  # noqa: BLE001 - protected_target_ask already asks on its own errors; this is belt and braces
            pt = R_FAIL(e)
        if pt:
            return PT_PREFIX + pt
    if _depth > 3:
        # Too deep to unwrap: ask on any raw outward verb rather than fail open (#nnnn review r1).
        return "outward command nested past the unwrap depth limit" if _RAW_OUTWARD.search(command) else None
    for seg in _lib._split_segments(command):
        tokens = _lib._tokenize(seg)
        if tokens is None:
            # Unbalanced quoting: ask if the raw text mentions an outward verb at all.
            if _RAW_OUTWARD.search(seg):
                return "outward command with unparseable quoting"
            continue
        tokens = _lib.unwrap_command(tokens)
        if not tokens:
            continue
        nested = _lib.nested_command(tokens)  # `bash -c '...'`, `bash -lc '...'`, `eval ...`, `xargs ...`
        if nested is not None:
            inner = find_outward(nested, cwd, _depth + 1, True, cwd_trusted)
            if inner:
                return inner
            continue
        r = _match(tokens)
        if r in _PT_JUDGED:
            # judged above by protected_target_ask, which was silent on it
            continue
        if r:
            return r
    return None


# `_match`'s reasons for the three actions protected_target_ask judges (CAR-22).
_PT_JUDGED = frozenset({"git push", "gh pr create", "gh pr merge"})


# --- Protected-target ask (CAR-22) -----------------------------------------------------------------------------------
# WHY: gate 7 asked on every `git push`, `gh pr create` and `gh pr merge`, and so did the template's permissions.ask
# prefix strings. Under the KEY-8638 answer a push, PR or merge into a working branch needs no prompt, while one into a
# protected branch keeps it. `protected_target_ask` is the one function that decides which, read by gate 7
# (find_outward) and by the live hook (live/hooks/protected-branch-ask.py), so both give one verdict. It never allows:
# it returns an ask reason or None, and each caller decides what None means. Threat model T1 (CAR-22 plan revision
# 5b): a careless or confused agent, not one that assembles a push at run time; text this gate cannot read asks.
# The rule tables it implements (A to K) are the plan's, cited by row id in the comments below.

PT_PREFIX = "protected target: "
PT_HINT = (
    "If this push or PR is not into a protected branch, run it in a Bash call of its own, with nothing beside it "
    "but a literal `cd <dir> &&` before it and read-only steps after it."
)
# P2-M2 (CAR-22, 2026-11-03; transcripts and SUMMARY.txt in the lane's proofs/m2 folder, recorded in the PR body):
# rows M2-2 and M2-3 show the main session's event cwd follows a `cd` made in an earlier Bash call, in bypass and in
# auto mode (Table K, K-5); rows M2-4 to M2-6 show a subagent's shell is reset to its starting directory before every
# call, so its event cwd and its shell's cwd agree (K-6c; the agent ids are in the transcripts, not here).
# Callers pass cwd_trusted = SUBAGENT_CWD_TRUSTED if in a subagent else EVENT_CWD_FOLLOWS_CD (K-7).
EVENT_CWD_FOLLOWS_CD = True
SUBAGENT_CWD_TRUSTED = True

R_T1 = "a command that runs words this gate cannot read (eval, xargs, parallel, or a shell reading -c, -s or stdin)"
R_UNBAL = "unbalanced quoting or an unreadable heredoc in a command that names git, gh or a push"
R_SUBST = (
    "a command substitution beside a push, PR, shell or built program word, or one whose body names git, gh "
    "or a push"
)
R_ENV = "a command that sets the shell or git environment"
R_NONLIT = "a program, git subcommand or gh word the shell builds"
R_WRAPDIR = "a wrapper that moves the command to another directory or shell"
R_INTERP = "interpreter code that names git, gh or a push, or code read from a pipe"
R_OTHER = "a program this gate does not recognise, with an argument naming git, gh or a push"
R_OPT = "an option that runs a program"
R_GITGLOBAL = "a git global option"
R_GITSUB = "a git subcommand this gate does not recognise"
R_CONFIG = "a config write to a key that runs commands or redirects a push"
R_GHFLAG = "a gh flag before the command"
R_GHSUB = "a gh command this gate does not recognise"
R_CURL = "an HTTP write to GitHub"
R_PRWORD = "an unrecognised program names a protected branch or a PR verb"
R_SYNC = "gh repo sync: a sync that writes a branch"
R_REVERT = "gh pr revert: opens a PR that reverts into the base. " + PT_HINT


def R_FAIL(exc: BaseException) -> str:
    return f"protected-target check failed ({type(exc).__name__})"


def _r_push(detail: str) -> str:
    return f"git push: {detail}. {PT_HINT}"


def _r_pr(detail: str, prog: str = "gh pr create") -> str:
    return f"{prog}: {detail}. {PT_HINT}"


def _r_merge(detail: str) -> str:
    return f"gh pr merge: {detail}"


def _r_alone(cls: str) -> str:
    return f"git push / gh pr create shares its Bash call with {cls}. {PT_HINT}"


def is_protected_target_reason(r) -> bool:
    """A reason CSA_NO_OUTWARD_ASK never suppresses: one protected_target_ask gave (PT_PREFIX), or the code-qualifier
    reason, which find_outward returns before protected_target_ask runs and which protected_target_ask gives itself
    for the same command: the qualifier hides code that may push, open a PR or merge into a protected branch, so the
    target cannot be read (CAR-22 round 5, trust-architect B1)."""
    return isinstance(r, str) and (r.startswith(PT_PREFIX) or r == _lib.CODE_QUALIFIER_TEXT)


def pt_cwd(ev) -> str | None:
    """Table K, K-1: the event's cwd when it is an absolute path to an existing directory, else unknown (None)."""
    c = ev.get("cwd") if isinstance(ev, dict) else None
    if isinstance(c, str) and os.path.isabs(c) and os.path.isdir(c):
        return c
    return None


# Table B. TRIGGER is revision 4's, with `hub`, `gt` and `pull-request` (revision 6b). PRWORDS is read only by E-9's
# word rule (revision 6d), never by TRIGGER, Table F, B-3 or E-6.
PT_TRIGGER = re.compile(
    r"(?<![a-z0-9_-])(?:git|gh|push|pr|pulls|pullrequests?|graphql|refs|merges|curl|wget|https?|xh|hub|gt|pull-request)"
    r"(?![0-9a-z_-])|(?<![0-9a-z_])git-[a-z]|send-pack|receive-pack"
)
PRWORDS = frozenset({"main", "master", "pull-request", "pr", "submit"})
_PRWORDS_RE = re.compile(r"(?<![a-z0-9_-])(?:main|master|pull-request|pr|submit)(?![a-z0-9_-])")
_INTERP_WORD_RE = re.compile(
    r"(?<![\w/.-])(?:python[0-9.]*|pypy3?|node|nodejs|bun|deno|perl|ruby|php|lua|osascript|expect|tclsh|wish|awk|gawk"
    r"|mawk|nawk|bash|sh|zsh|dash|ksh|fish|csh|tcsh)(?![\w-])"
)
_T1_WORD_RE = re.compile(
    r"(?<![\w/.-])(?:eval|xargs|parallel|bash|sh|zsh|dash|ksh|fish|csh|tcsh)(?![\w-])"
)
_LIT_RE = re.compile(r"^[A-Za-z0-9._/+-]+$")
_REFSPEC_RE = re.compile(r"^[A-Za-z0-9._/-]+$")
_REMOTE_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_GIT_SUB_RE = re.compile(r"^[a-z][a-z0-9-]*$")
_K2_RE = re.compile(r"^\s*cd\s+(~/[A-Za-z0-9._/+-]*|[A-Za-z0-9._/+-]+)\s*&&")
_PR_URL_RE = re.compile(r"^https://github\.com/([A-Za-z0-9._-]+)/([A-Za-z0-9._-]+)/pull/\d+$")
_GH_URL_RE = re.compile(r"github\.com[:/]([^/]+)/([^/]+?)(?:\.git)?/?$", re.I)
_ENV_ASSIGN_RE = re.compile(r"^(?:GIT|GH)_[A-Za-z0-9_]*\+?=")


def _pt_norm(t: str) -> str:
    """G0 step 8: delete quotes and backslashes, then lower-case."""
    return re.sub(r"['\"\\]", "", t).lower()


def _lit(raw: str) -> bool:
    """D-7 (G5): a literal program word, git subcommand or gh word, read on the raw word."""
    return (
        bool(_LIT_RE.match(raw))
        or (raw.startswith("~/") and bool(_LIT_RE.match(raw[2:])))
        or raw in ("[", "[[", ":")
    )


def _prog(tok: str) -> str:
    """Table A's program name: one leading `=` stripped, the basename, lower-cased (`_lib._unwrap` reads it so)."""
    t = tok[1:] if tok.startswith("=") else tok
    return t.rsplit("/", 1)[-1].lower()


# --- the ask sets ---------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Sets:
    """The branches a push (push_set) or a PR or merge (pr_set) may not target without a prompt, lower-cased.
    master_base_repos holds (realpath of checkout, "owner/repo") for each registered repo whose base is master: only
    there may a PR or merge into master go without a prompt ("Master drop, amended"). registry_ok False makes every
    push, PR and merge ask. live adds the live runner's delete forms (G-8)."""

    push_set: frozenset
    pr_set: frozenset
    master_base_repos: tuple = ()
    registry_ok: bool = True
    live: bool = False


FLOOR_SETS = Sets(frozenset({"main", "master"}), frozenset({"main", "master"}))


def _strip_remote(b: str) -> str:
    """A registry base names its remote (`origin/work/2026-07-13`): the branch is the part after the first `/`."""
    return b.split("/", 1)[1] if "/" in b else b


def build_sets(repos, live: bool = False) -> Sets:
    """The ask sets from the lane registry's repo entries (a dict of entries, or a list of them). The floor (main,
    master) is always in both sets. Any malformed entry makes registry_ok False, so every push, PR and merge asks."""
    push = {"main", "master"}
    pr = {"main", "master"}
    masters = []
    ok = True
    entries = list(repos.values()) if isinstance(repos, dict) else list(repos or [])
    for e in entries:
        try:
            if not isinstance(e, dict):
                raise ValueError("entry")
            base = e.get("base")
            prot = e.get("protected_branches", [])
            hot = e.get("hotfix_base")
            if not isinstance(base, str) or not base:
                raise ValueError("base")
            if not isinstance(prot, list) or not all(isinstance(p, str) and p for p in prot):
                raise ValueError("protected_branches")
            if isinstance(hot, dict) or hot is None:
                hot = None  # {"not_applicable": ...}: no hotfix base is registered for this repo
            elif not isinstance(hot, str) or not hot:
                raise ValueError("hotfix_base")
            own = _strip_remote(base).lower()
            mine = {p.lower() for p in prot}
            push |= mine | {base.lower(), own}
            if hot:
                push |= {hot.lower(), _strip_remote(hot).lower()}
                mine.add(_strip_remote(hot).lower())
            pr |= mine - {own}
            if own == "master":
                gh = e.get("github")
                checkout = e.get("checkout")
                if (
                    isinstance(gh, dict)
                    and isinstance(gh.get("owner"), str)
                    and isinstance(gh.get("repo"), str)
                    and isinstance(checkout, str)
                    and os.path.isabs(checkout)
                ):
                    masters.append((os.path.realpath(checkout), f"{gh['owner']}/{gh['repo']}"))
        except Exception:  # noqa: BLE001 - a malformed entry fails closed: every push, PR and merge asks
            ok = False
    return Sets(frozenset(push), frozenset(pr), tuple(masters), ok, live)


# --- reads (Reads budget) -------------------------------------------------------------------------------------------
# Every read goes through `_read`: memoised per process by (kind, dir, argv), one 6 s deadline from the first read and
# a cap of 32 distinct reads, so the dispatcher's three readings make at most one set of reads. The readers are looked
# up in the module globals at call time, so a test injects one; no test reaches the network (the suite's conftest
# installs a failing gh reader and a stub `gh` first on PATH).


def _git_reader(d: str, argv: list[str]):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    p = subprocess.run(
        ["git", "-C", d] + list(argv),
        capture_output=True,
        text=True,
        timeout=2,
        stdin=subprocess.DEVNULL,
        env=env,
    )
    return p.returncode, p.stdout


def _gh_base_reader(d: str | None, argv: list[str]):
    p = subprocess.run(
        ["gh"] + list(argv),
        capture_output=True,
        text=True,
        timeout=3,
        stdin=subprocess.DEVNULL,
        cwd=d or None,
    )
    return p.returncode, p.stdout


_GIT_READER = _git_reader
_GH_BASE_READER = _gh_base_reader
_READ_DEADLINE_S = 6.0
_READ_CAP = 32
_reads: dict = {}
_read_state = {"start": None, "count": 0}


def _reset_reads() -> None:
    _reads.clear()
    _read_state["start"] = None
    _read_state["count"] = 0


def _read(kind: str, d: str | None, argv: list[str]):
    """(returncode, stdout), or None when the read failed, timed out or is past the budget: the caller asks."""
    key = (kind, d, tuple(argv))
    if key in _reads:
        return _reads[key]
    now = time.monotonic()
    if _read_state["start"] is None:
        _read_state["start"] = now
    if now - _read_state["start"] > _READ_DEADLINE_S or _read_state["count"] >= _READ_CAP:
        return None
    if kind == "git" and not d:
        return None
    _read_state["count"] += 1
    reader = globals()["_GIT_READER" if kind == "git" else "_GH_BASE_READER"]
    try:
        r = reader(d, list(argv))
        if not (
            isinstance(r, tuple) and len(r) == 2 and isinstance(r[0], int) and isinstance(r[1], str)
        ):
            r = None
    except Exception:  # noqa: BLE001 - a read that fails asks
        r = None
    _reads[key] = r
    return r


# --- G0: read the text ----------------------------------------------------------------------------------------------

_CAT_LITERAL_RE = re.compile(r"\s*cat\s+<<-?\s*(['\"])([A-Za-z_][A-Za-z0-9_]*)\1[ \t]*\n")
_CMDLIKE = ("base", "sub", "paren", "bt")


class _G0:
    """G0 (plan revision 5b, steps 1-8). S is the scanned text; H the heredoc bodies; U the substitution records
    (opener, ctx, body), where ctx is "cmd" only when every enclosing context is a command context; herestrings the
    here-string words; unbalanced and unreadable the C-1 and C-2 flags."""

    def __init__(self, text: str):
        self.H: list[str] = []
        self.U: list[dict] = []
        self.herestrings: list[str] = []
        self.unbalanced = False
        self.unreadable = False
        self.S = self._scan(text)
        self.norm = _pt_norm(self.S)
        self.norm_code = "\n".join(
            [self.norm] + [_pt_norm(b) for b in self.H] + [_pt_norm(w) for w in self.herestrings]
        )

    # A word's end (quote-aware): the here-string's word, and `$~x` / `$=x` / `$^x` without braces.
    @staticmethod
    def _word_end(t: str, i: int) -> int:
        n = len(t)
        while i < n and t[i] in " \t":
            i += 1
        while i < n and t[i] not in " \t\n;&|<>()":
            c = t[i]
            if c == "\\":
                i += 2
            elif c == "'":
                j = t.find("'", i + 1)
                i = j + 1 if j >= 0 else n
            elif c == '"':
                j = i + 1
                while j < n and t[j] != '"':
                    j += 2 if t[j] == "\\" else 1
                i = min(j + 1, n)
            else:
                i += 1
        return min(i, n)

    @staticmethod
    def _brace_end(t: str, i: int) -> int:
        """Index just past the `}` matching the `{` at or before i (nesting counted), or len(t)."""
        depth, n = 0, len(t)
        while i < n:
            c = t[i]
            if c == "\\":
                i += 2
                continue
            if c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
                if depth <= 0:
                    return i + 1
            i += 1
        return n

    @staticmethod
    def _expansion_end(t: str, i: int) -> int:
        """Step 7: the end of the expansion opened at t[i] in an unquoted heredoc body, matched with quote-aware depth."""
        n = len(t)
        if t.startswith("$((", i):
            depth, j = 0, i + 1
            while j < n:
                if t[j] == "(":
                    depth += 1
                elif t[j] == ")":
                    depth -= 1
                    if depth == 0:
                        return j + 1
                j += 1
            return n
        if t.startswith("$(", i):
            depth, j = 0, i + 1
            while j < n:
                c = t[j]
                if c == "\\":
                    j += 2
                    continue
                if c == "'":
                    k = t.find("'", j + 1)
                    j = n if k < 0 else k + 1
                    continue
                if c == '"':
                    k = j + 1
                    while k < n and t[k] != '"':
                        k += 2 if t[k] == "\\" else 1
                    j = k + 1
                    continue
                if c == "(":
                    depth += 1
                elif c == ")":
                    depth -= 1
                    if depth == 0:
                        return j + 1
                j += 1
            return n
        if t[i] == "`":
            j = i + 1
            while j < n and t[j] != "`":
                j += 2 if t[j] == "\\" else 1
            return min(j + 1, n)
        if t.startswith("${", i):
            return _G0._brace_end(t, i + 1)
        # $~x, $=x, $^x: braces or the end of the word
        if i + 2 < n and t[i + 2] == "{":
            return _G0._brace_end(t, i + 2)
        j = i + 2
        while j < n and (t[j].isalnum() or t[j] == "_"):
            j += 1
        return j

    def _unquoted_body(self, body: str) -> str:
        """Step 7: only the expansions of an unquoted heredoc body reach S, each as `: <expansion>` on its own line."""
        out = []
        i, n = 0, len(body)
        while i < n:
            c = body[i]
            if c == "\\":
                i += 2
                continue
            if (
                c == "$"
                and i + 1 < n
                and (body[i + 1] == "(" or body.startswith("${(", i) or body[i + 1] in "~=^")
            ) or c == "`":
                j = self._expansion_end(body, i)
                out.append(": " + self._scan(body[i:j]) + "\n")
                i = j
                continue
            i += 1
        return "".join(out)

    def _scan(self, t: str) -> str:
        out: list[str] = []
        stack: list[list] = [
            ["base", None]
        ]  # [kind, record or None]; arith carries [kind, record, depth]
        queue: list[dict] = []  # heredocs waiting for the end of their opener's line
        i, n = 0, len(t)
        # Comments (plan 5b :143, "G0 does not read comments", ruled 2026-11-04 to mean G0 skips them as the shell
        # does): in a command context, a `#` that begins a word starts a comment to the end of its line, and its text
        # is neither a program word nor an argument. esc_end is the index just past the last backslash escape, so a
        # `#` after an escaped blank (`\ #`) or a line continuation stays word text; pb counts open `${` braces, so a
        # `#` inside `${x:-a #b}` stays word text. Every doubtful position is read as a word (an over-ask, never a
        # hidden line): only the start of the text, a blank, a newline, `;`, `&` or `|` before it make a comment.
        # Not `(`: zsh reads `(#i)` as a glob flag under EXTENDED_GLOB, and `{` is a word character in bash.
        esc_end = -1
        pb = 0

        def top():
            return stack[-1][0]

        def pure_cmd():
            return all(s[0] in _CMDLIKE for s in stack)

        def open_rec(opener: str, body_start: int, kind: str):
            ctx = "cmd" if pure_cmd() else ("dq" if any(s[0] == "dq" for s in stack) else "arith")
            rec = {"opener": opener, "ctx": ctx, "start": body_start, "body": None, "src": t}
            self.U.append(rec)
            if kind == "arith":
                stack.append(["arith", rec, 0])
            else:
                stack.append([kind, rec])
            return rec

        def close_top(end: int):
            s = stack.pop()
            rec = s[1]
            if rec is not None:
                rec["body"] = t[rec["start"] : end]

        def try_cat_literal(i: int):
            """Step 2: `$(cat <<'D'` ... D `)`: the span is written as CSALITERALBODY. Returns the index past `)`."""
            m = _CAT_LITERAL_RE.match(t, i + 2)
            if not m:
                return None
            delim = m.group(2)
            tabs = "<<-" in t[i + 2 : m.end()]
            j = m.end()
            while True:
                nl = t.find("\n", j)
                line = t[j:] if nl < 0 else t[j:nl]
                if (line.lstrip("\t") if tabs else line) == delim:
                    k = len(t) if nl < 0 else nl
                    m2 = re.compile(r"\s*\)").match(t, k)
                    return m2.end() if m2 else None
                if nl < 0:
                    return None
                j = nl + 1

        def consume_heredocs(nl: int) -> int:
            """Step 5 at the newline `nl` ending an opener's line: consume each queued body. Returns the scan index."""
            j = nl + 1
            for qi, q in enumerate(queue):
                lines_start = j
                found = None
                k = j
                while True:
                    e = t.find("\n", k)
                    line = t[k:] if e < 0 else t[k:e]
                    if (line.lstrip("\t") if q["tabs"] else line) == q["delim"]:
                        found = (k, len(t) if e < 0 else e + 1)
                        break
                    if e < 0:
                        break
                    k = e + 1
                if found is None:
                    # 5a: no exact delimiter line. The opener goes back into S, here and for every heredoc still
                    # queued, and the text after the opener's line is scanned as shell text.
                    self.unreadable = True
                    for r in queue[qi:]:
                        out[r["out"]] = r["opener"]
                    queue.clear()
                    return j
                body = t[lines_start : found[0]]
                self.H[q["k"]] = body
                if not q["quoted"]:
                    prev = body[:-1] if body.endswith("\n") else body
                    last = prev.rsplit("\n", 1)[-1] if prev else ""
                    if (len(last) - len(last.rstrip("\\"))) % 2 == 1:
                        self.unreadable = True
                    out.append("\n" + self._unquoted_body(body))
                j = found[1]
            queue.clear()
            if not out or not out[-1].endswith("\n"):
                out.append("\n")
            return j

        while i < n:
            c = t[i]
            k = top()
            if k == "sq":
                j = t.find("'", i)
                if j < 0:
                    out.append(t[i:])
                    i = n
                    break
                out.append(t[i : j + 1])
                stack.pop()
                i = j + 1
                continue
            if k == "dq":
                if c == "\\":
                    if i + 1 < n and t[i + 1] == "\n":
                        i += 2
                        continue
                    out.append(t[i : i + 2])
                    i += 2
                    continue
                if c == '"':
                    out.append(c)
                    stack.pop()
                    i += 1
                    continue
                if t.startswith("$((", i):
                    out.append("$((")
                    open_rec("$((", i + 3, "arith")
                    i += 3
                    continue
                if t.startswith("$(", i):
                    e = try_cat_literal(i)
                    if e is not None:
                        out.append("CSALITERALBODY")
                        i = e
                        continue
                    out.append("$(")
                    open_rec("$(", i + 2, "sub")
                    i += 2
                    continue
                if c == "`":
                    out.append(c)
                    open_rec("`", i + 1, "bt")
                    i += 1
                    continue
                if t.startswith("${(", i) or (c == "$" and i + 1 < n and t[i + 1] in "~=^"):
                    e = self._expansion_end(t, i)
                    self.U.append(
                        {
                            "opener": t[i : i + 2],
                            "ctx": "dq",
                            "start": i + 2,
                            "body": t[i + 2 : e],
                            "src": t,
                        }
                    )
                    out.append(t[i:e])
                    i = e
                    continue
                out.append(c)
                i += 1
                continue
            if k == "arith":
                if c in "'\"":
                    out.append(c)
                    stack.append(["sq" if c == "'" else "dq", None])
                    i += 1
                    continue
                if t.startswith("$((", i):
                    out.append("$((")
                    open_rec("$((", i + 3, "arith")
                    i += 3
                    continue
                if t.startswith("$(", i):
                    out.append("$(")
                    open_rec("$(", i + 2, "sub")
                    i += 2
                    continue
                if c == "`":
                    out.append(c)
                    open_rec("`", i + 1, "bt")
                    i += 1
                    continue
                if c == "(":
                    stack[-1][2] += 1
                elif c == ")":
                    if stack[-1][2] > 0:
                        stack[-1][2] -= 1
                    elif t.startswith("))", i):
                        out.append("))")
                        close_top(i)
                        i += 2
                        continue
                out.append(c)
                i += 1
                continue
            # command-like contexts: base, sub, paren, bt
            if c == "\\":
                esc_end = i + 2
                if i + 1 < n and t[i + 1] == "\n":
                    i += 2
                    continue
                out.append(t[i : i + 2])
                i += 2
                continue
            if c == "#" and pb == 0 and (i == 0 or (t[i - 1] in " \t\n;&|" and esc_end != i)):
                # a comment: skip to the end of its line (the newline itself is read as usual, so a queued heredoc
                # still starts there); inside backquotes the closing backquote ends it first
                e = t.find("\n", i)
                e = n if e < 0 else e
                if k == "bt":
                    b = t.find("`", i, e)
                    e = e if b < 0 else b
                i = e
                continue
            if c == "\n" and queue:
                out.append("\n")
                i = consume_heredocs(i)
                continue
            if c == "'":
                out.append(c)
                stack.append(["sq", None])
                i += 1
                continue
            if c == "$" and _lib._ansi_c_opens(t, i):
                e, closed = _lib._ansi_c_end(t, i)
                if not closed:
                    self.unbalanced = True
                out.append(t[i:e])
                i = e
                continue
            if c == '"':
                out.append(c)
                stack.append(["dq", None])
                i += 1
                continue
            if t.startswith("$((", i):
                out.append("$((")
                open_rec("$((", i + 3, "arith")
                i += 3
                continue
            if t.startswith("$(", i):
                e = try_cat_literal(i)
                if e is not None:
                    out.append("CSALITERALBODY")
                    i = e
                    continue
                out.append("$(")
                open_rec("$(", i + 2, "sub")
                i += 2
                continue
            if c == "`":
                out.append(c)
                if k == "bt":
                    close_top(i)
                else:
                    open_rec("`", i + 1, "bt")
                i += 1
                continue
            if t.startswith("<(", i) or t.startswith(">(", i):
                out.append(t[i : i + 2])
                open_rec(t[i : i + 2], i + 2, "sub")
                i += 2
                continue
            if t.startswith("((", i):
                out.append("((")
                stack.append(["arith", None, 0])
                i += 2
                continue
            if c == "(":
                out.append(c)
                stack.append(["paren", None])
                i += 1
                continue
            if c == ")":
                out.append(c)
                if k in ("sub", "paren"):
                    close_top(i)
                i += 1
                continue
            if t.startswith("${(", i) or (c == "$" and i + 1 < n and t[i + 1] in "~=^"):
                e = self._expansion_end(t, i)
                self.U.append(
                    {
                        "opener": t[i : i + 2],
                        "ctx": "cmd" if pure_cmd() else "dq",
                        "start": i + 2,
                        "body": t[i + 2 : e],
                        "src": t,
                        "braced": True,
                    }
                )
                out.append(t[i:e])
                i = e
                continue
            if t.startswith("${", i):
                pb += 1
                out.append("${")
                i += 2
                continue
            if pb and c == "{":
                pb += 1
            elif pb and c == "}":
                pb -= 1
            if t.startswith("<<<", i):
                e = self._word_end(t, i + 3)
                self.herestrings.append(t[i + 3 : e].strip())
                out.append("<<<")
                i += 3
                continue
            if t.startswith("<<", i):
                m = _lib._HEREDOC_OPEN_RE.match(t, i)
                if not m:
                    self.unreadable = True
                    out.append("<<")
                    i += 2
                    continue
                kidx = len(self.H)
                self.H.append("")
                queue.append(
                    {
                        "k": kidx,
                        "delim": m.group(2) or m.group(3),
                        "tabs": m.group(0).startswith("<<-"),
                        "quoted": m.group(2) is not None,
                        "out": len(out),
                        "opener": m.group(0),
                    }
                )
                out.append(f"<CSAHEREDOC<{kidx}")
                i = m.end()
                continue
            out.append(c)
            i += 1
        if queue:
            # the text ended on the opener's line: no body and no delimiter line (5a)
            self.unreadable = True
            for r in queue:
                out[r["out"]] = r["opener"]
        if len(stack) > 1:
            self.unbalanced = True
            for s in stack[1:]:
                if s[1] is not None and s[1]["body"] is None:
                    s[1]["body"] = t[s[1]["start"] :]
        return "".join(out)


# --- Table D: items -------------------------------------------------------------------------------------------------

_REDIR_OPS = ("&>>", "<<<", "<<-", ">>", ">|", "<>", "<&", ">&", "&>", "<<", "<", ">")
_HD_OP_RE = re.compile(r"<CSAHEREDOC<(\d+)")
_SINKS = frozenset({"/dev/null", "/dev/stdout", "/dev/stderr"})


def _op_at(t: str, i: int):
    m = _HD_OP_RE.match(t, i)
    if m:
        return m.group(0)
    for o in _REDIR_OPS:
        if t.startswith(o, i):
            return o
    return None


def _raw_words(text: str) -> list[tuple]:
    """D-2: ("w", word) and ("r", fd, op, attached target) in order. Quote state uses G0's rules; an operator inside
    quotes or after a backslash is text."""
    words: list[tuple] = []
    buf: list[str] = []
    plain_digits = True  # buf holds only unquoted digits so far
    i, n = 0, len(text)

    def flush():
        nonlocal plain_digits
        if buf:
            words.append(("w", "".join(buf)))
            buf.clear()
        plain_digits = True

    def read_word(i: int) -> int:
        while i < n and text[i] not in " \t\n" and _op_at(text, i) is None:
            c = text[i]
            if c == "\\":
                i += 2
            elif c == "'":
                j = text.find("'", i + 1)
                i = n if j < 0 else j + 1
            elif c == "$" and _lib._ansi_c_opens(text, i):
                i = _lib._ansi_c_end(text, i)[0]
            elif c == '"':
                j = i + 1
                while j < n and text[j] != '"':
                    j += 2 if text[j] == "\\" else 1
                i = min(j + 1, n)
            else:
                i += 1
        return min(i, n)

    while i < n:
        c = text[i]
        if c in " \t\n":
            flush()
            i += 1
            continue
        op = _op_at(text, i)
        if op is not None:
            fd = ""
            if buf and plain_digits:
                fd = "".join(buf)
                buf.clear()
            else:
                flush()
            i += len(op)
            if op.startswith("<CSAHEREDOC<"):
                words.append(("r", fd, op, ""))
                continue
            j = read_word(i)
            words.append(("r", fd, op, text[i:j]))
            i = j
            continue
        j = read_word(i)
        if j == i:  # defensive: always advance
            j = i + 1
        chunk = text[i:j]
        if not chunk.isdigit():
            plain_digits = False
        buf.append(chunk)
        i = j
        # a word followed directly by an operator: digits stay as a possible fd
    flush()
    return words


class _Item:
    __slots__ = (
        "ops",
        "text",
        "ok",
        "tokens",
        "raws",
        "argv",
        "araws",
        "prefix",
        "dirs",
        "names",
        "suffix",
        "redirs",
        "heredocs",
        "herestrings",
        "stdin_pipe",
        "P",
        "idx",
    )


def _parse_item(idx: int, ops: list, text: str) -> _Item:
    it = _Item()
    it.idx, it.ops, it.text = idx, list(ops), text
    it.ok, it.tokens, it.raws, it.argv, it.araws, it.prefix = True, [], [], [], [], []
    it.dirs, it.names, it.suffix, it.redirs, it.heredocs, it.herestrings = [], [], True, [], [], []
    it.stdin_pipe = bool(it.ops) and (it.ops[-1] == "|" or it.ops[-2:] == ["|", "&"])
    it.P = ""
    words = _raw_words(text)
    plain: list[str] = []
    j = 0
    while j < len(words):
        w = words[j]
        if w[0] == "w":
            plain.append(w[1])
            j += 1
            continue
        _, fd, op, tgt = w
        j += 1
        m = _HD_OP_RE.match(op)
        if m:
            it.heredocs.append(int(m.group(1)))
            it.redirs.append(("input", op, ""))
            continue
        if tgt == "" and j < len(words) and words[j][0] == "w":
            tgt = words[j][1]
            j += 1
        tt = _lib._tokenize(tgt) if tgt else [""]
        tv = tt[0] if tt and len(tt) == 1 else tgt
        if op == "<&":
            cls = "fddup" if tv == "-" else "input"
        elif op == ">&":
            cls = "fddup" if (tv.isdigit() or tv == "-") else ("sink" if tv in _SINKS else "output")
        elif op in ("<", "<<<", "<>", "<<", "<<-"):
            cls = "input"
        else:
            cls = "sink" if tv in _SINKS else "output"
        if op == "<<<":
            it.herestrings.append(tv)
        it.redirs.append((cls, op, tv))
    for raw in plain:
        tk = _lib._tokenize(raw)
        if tk is None or len(tk) != 1:
            it.ok = False
            return it
        it.tokens.append(tk[0])
        it.raws.append(raw)
    argv, dirs, names = _lib.unwrap_command_launchers(list(it.tokens))
    it.dirs, it.names = dirs, names
    L = len(it.tokens) - len(argv)
    if argv and (L < 0 or it.tokens[L:] != argv):
        it.suffix = False
        it.argv = argv
        return it
    it.argv = argv
    it.araws = it.raws[L:] if argv else []
    it.prefix = it.tokens[:L] if argv else list(it.tokens)
    it.P = _prog(argv[0]) if argv else ""
    return it


# --- the tables -----------------------------------------------------------------------------------------------------

_SHELLS = frozenset({"bash", "sh", "zsh", "dash", "ksh", "fish", "csh", "tcsh"})
_DATA = frozenset(
    {
        "echo",
        "printf",
        "grep",
        "egrep",
        "fgrep",
        "rg",
        "cat",
        "head",
        "tail",
        "wc",
        "jq",
        "true",
        "false",
        "test",
        "[",
        "[[",
        ":",
        "ls",
        "pwd",
        "sort",
        "uniq",
        "cut",
        "tr",
        "diff",
        "cmp",
        "basename",
        "dirname",
        "realpath",
        "date",
        "sleep",
        "which",
        "type",
        "wait",
    }
)
_DIRP = frozenset({"cd", "pushd", "popd"})
_NEUTRAL = frozenset({"for", "case", "select", "fi", "done", "esac"})
_CURLS = frozenset({"curl", "wget", "http", "https", "xh"})
_ENV_WORDS = frozenset(
    {
        "export",
        "declare",
        "typeset",
        "local",
        "readonly",
        "source",
        ".",
        "alias",
        "unalias",
        "function",
    }
)
_KNOWN_GIT = frozenset(
    "status log diff show add commit rev-parse rev-list fetch pull merge-base ls-files ls-tree ls-remote cat-file "
    "describe blame grep shortlog reflog for-each-ref show-ref symbolic-ref branch tag config remote worktree stash "
    "reset checkout switch restore clean merge cherry-pick revert init clone mv rm notes var help version check-ignore "
    "check-attr name-rev count-objects fsck gc prune range-diff format-patch apply am update-index update-ref "
    "hash-object write-tree commit-tree mktree read-tree sparse-checkout diff-tree diff-index merge-tree show-branch "
    "cherry check-ref-format".split()
)
_J3_GIT_READS = frozenset(
    "status log diff show rev-parse rev-list fetch ls-files ls-tree ls-remote cat-file describe blame grep shortlog "
    "for-each-ref show-ref merge-base name-rev count-objects check-ignore check-attr var help version range-diff "
    "diff-tree diff-index merge-tree show-branch cherry check-ref-format".split()
)
_GIT_OK_GLOBALS = frozenset({"--no-pager", "-P", "--no-optional-locks", "--literal-pathspecs"})
_GIT_PRINT_GLOBALS = frozenset(
    {"--version", "--help", "-h", "--html-path", "--man-path", "--info-path"}
)
_MERGE_STRATEGIES = frozenset({"ort", "recursive", "resolve", "octopus", "ours", "subtree"})
_PUSH_OK_OPTS = frozenset(
    {
        "-u",
        "--set-upstream",
        "-n",
        "--dry-run",
        "-v",
        "--verbose",
        "-q",
        "--quiet",
        "--porcelain",
        "--progress",
        "--no-progress",
    }
)
_FWL_RE = re.compile(r"^--force-with-lease=refs/heads/([A-Za-z0-9._/-]+):[0-9a-f]{40}$")
_GH_TOPS = frozenset(
    "auth browse codespace gist issue org pr project release repo cache run search secret ssh-key "
    "gpg-key variable workflow label ruleset attestation api completion config status help "
    "version".split()
)
_GH_PR_SUBS = frozenset(
    "create new edit view list status checks diff comment review close reopen ready merge "
    "checkout lock unlock update-branch revert".split()
)
_PRC_VAL = frozenset(
    {
        "--title",
        "-t",
        "--body",
        "-b",
        "--body-file",
        "-F",
        "--base",
        "-B",
        "--head",
        "-H",
        "--label",
        "-l",
        "--assignee",
        "-a",
        "--reviewer",
        "-r",
        "--milestone",
        "-m",
        "--project",
        "-p",
        "--template",
        "-T",
        "--recover",
    }
)
_PRC_BOOL = frozenset(
    {
        "--draft",
        "-d",
        "--fill",
        "-f",
        "--fill-first",
        "--fill-verbose",
        "--no-maintainer-edit",
        "--dry-run",
        "--web",
        "-w",
        "--editor",
        "-e",
        "--help",
        "-h",
    }
)
_PRM_VAL = frozenset(
    {
        "-t",
        "-b",
        "-F",
        "-A",
        "--subject",
        "--body",
        "--body-file",
        "--author-email",
        "--match-head-commit",
        "-R",
        "--repo",
    }
)
_PRM_BOOL = frozenset(
    {
        "-s",
        "-m",
        "-r",
        "-d",
        "-h",
        "--squash",
        "--merge",
        "--rebase",
        "--delete-branch",
        "--auto",
        "--admin",
        "--help",
    }
)
_PRE_VAL = frozenset(
    {
        "--add-assignee",
        "--add-label",
        "--add-project",
        "--add-reviewer",
        "-B",
        "--base",
        "-b",
        "--body",
        "-F",
        "--body-file",
        "-m",
        "--milestone",
        "--remove-assignee",
        "--remove-label",
        "--remove-project",
        "--remove-reviewer",
        "-t",
        "--title",
    }
)
_PRE_BOOL = frozenset({"--remove-milestone", "-h", "--help"})
_HUB_PR_VAL = frozenset(
    {
        "-m",
        "--message",
        "-F",
        "--file",
        "-b",
        "--base",
        "-h",
        "--head",
        "-a",
        "--assign",
        "-M",
        "--milestone",
        "-l",
        "--labels",
        "-r",
        "--reviewer",
        "-i",
        "--issue",
    }
)
_HUB_PR_BOOL = frozenset(
    {
        "-d",
        "--draft",
        "-e",
        "--edit",
        "-o",
        "--browse",
        "-c",
        "--copy",
        "-f",
        "--force",
        "--no-edit",
    }
)
_GT_SUBMIT = frozenset({"submit", "ss", "s", "merge"})
_CFG_SUBS = frozenset({"list", "get", "set", "unset", "rename-section", "remove-section", "edit"})
_CFG_WRITE_MODES = frozenset(
    {
        "--add",
        "--replace-all",
        "--unset",
        "--unset-all",
        "--rename-section",
        "--remove-section",
        "-e",
        "--edit",
    }
)
_CFG_READ_MODES = frozenset(
    {
        "--get",
        "--get-all",
        "--get-regexp",
        "--get-urlmatch",
        "--get-color",
        "--get-colorbool",
        "-l",
        "--list",
    }
)
_CFG_NOVAL = frozenset(
    {
        "--global",
        "--system",
        "--local",
        "--worktree",
        "--bool",
        "--int",
        "--bool-or-int",
        "--bool-or-str",
        "--path",
        "--expiry-date",
        "--all",
        "--regexp",
        "--fixed-value",
        "--append",
        "-z",
        "--null",
        "--name-only",
        "--show-origin",
        "--show-scope",
        "--show-names",
        "--includes",
    }
)
_CFG_VAL = frozenset(
    {"-f", "--file", "--blob", "-t", "--type", "--default", "--comment", "--value", "--url"}
)
_CFG_FAMILY_RE = re.compile(
    r"^(core\.(fsmonitor|pager|sshcommand|hookspath|editor|askpass|gitproxy)|sequence\.editor|diff\.external"
    r"|.*\.textconv|alias\..*|remote\..*|url\..*|include\.path|includeif\..*\.path|credential\..*|diff\..*\.command"
    r"|merge\..*\.driver|filter\..*|gpg\.program|gpg\..*\.program|pager\..*|branch\..*\.pushremote|push\..*)$"
)


def _long_prefix(tok: str, name: str, minlen: int = 4) -> bool:
    f = tok.split("=", 1)[0]
    return f.startswith("--") and len(f) >= minlen and name.startswith(f)


def _reduced_hit(argv: list[str]) -> bool:
    """Revision 4's reduced-token rule: a token's norm, or a path-like token's last component, matches TRIGGER."""
    for t in argv:
        if re.match(r"^[A-Za-z0-9._/~+-]+$", t) and "/" in t:
            r = _pt_norm(t.rstrip("/").rsplit("/", 1)[-1])
        else:
            r = _pt_norm(t)
        if PT_TRIGGER.search(r):
            return True
    return False


def _prword_hit(argv: list[str]) -> bool:
    """E-9's word rule (revision 6c addendum, as 6d amends it): a piece of a word, split on `=` and `:`, stripped of
    `refs/heads/` or `heads/` and cut to its last `/`-component, is in PRWORDS."""
    for t in argv:
        for piece in re.split(r"[=:]", t.lower()):
            for pre in ("refs/heads/", "heads/"):
                if piece.startswith(pre):
                    piece = piece[len(pre) :]
                    break
            if piece.rstrip("/").rsplit("/", 1)[-1] in PRWORDS:
                return True
    return False


def _shell_opts(rest: list[str]):
    """Table A's shell option reading (as `_lib.nested_command` skips them): (has_c, has_s, operand index)."""
    has_c = has_s = False
    i = 0
    while len(rest) > i:
        t = rest[i]
        if t == "--":
            i += 1
            break
        if t in _lib._SHELL_VALUE_FLAGS:
            i += 2
            continue
        if t == "--command":
            has_c = True
            i += 1
            continue
        if t.startswith("--"):
            i += 1
            continue
        if len(t) > 1 and t[0] in "-+":
            cl = t[1:]
            has_c = has_c or "c" in cl
            has_s = has_s or "s" in cl
            i += 1 + sum(1 for ch in cl if ch in "oO")
            continue
        break
    return has_c, has_s, i


def _table_a(it: _Item) -> str | None:
    """Table A, the T1 any-command phase. Marks A-6 items (a shell with a literal script)."""
    if not it.ok:
        return R_T1 if _T1_WORD_RE.search(_pt_norm(it.text)) else None
    if not it.suffix:
        return R_T1  # A-8: the unwrap made a `sh -c` (env -S, npx -c, script -c, a strict launcher's unknown flag)
    if not it.argv:
        return None
    if it.P in ("eval", "xargs", "parallel"):
        return R_T1
    if it.P in _SHELLS:
        rest = it.argv[1:]
        if rest in (["--version"], ["--help"]):
            return None
        has_c, has_s, oi = _shell_opts(rest)
        if has_c or has_s:
            return R_T1
        if oi >= len(rest) or rest[oi] in ("-", "/dev/stdin", "/dev/fd/0"):
            return R_T1
        if not _lit(it.araws[1 + oi]):
            return R_T1
        # A-6: a literal script is silent here; C-6 and Table J read it again (_is_a6)
    return None


def _is_a6(it: _Item) -> bool:
    if not (it.ok and it.suffix and it.argv and it.P in _SHELLS):
        return False
    rest = it.argv[1:]
    has_c, has_s, oi = _shell_opts(rest)
    return (
        not has_c
        and not has_s
        and oi < len(rest)
        and rest[oi] not in ("-", "/dev/stdin", "/dev/fd/0")
        and _lit(it.araws[1 + oi])
    )


def _has_output(it: _Item) -> bool:
    return any(r[0] == "output" for r in it.redirs)


def _join_dir(d: str | None, sub: str):
    p = os.path.expanduser(sub)
    if os.path.isabs(p):
        return p, True
    return (os.path.join(d, p) if d else None), False


def _resolve_head(d: str):
    """(rc, branch) from `git symbolic-ref --short -q HEAD`, or None when the read failed."""
    r = _read("git", d, ["symbolic-ref", "--short", "-q", "HEAD"])
    if r is None:
        return None
    return r[0], r[1].strip()


def _ref_ok(b: str) -> bool:
    """G-8 refspec shape: literal ref characters, none of `: + * { [ @ ^ ~ ?`, no refs/, heads/ or tags/ prefix."""
    if not _REFSPEC_RE.match(b) or b.startswith("-"):
        return False
    lb = b.lower()
    return not lb.startswith(("refs/", "heads/", "tags/"))


def _protected(b: str, s: frozenset) -> bool:
    lb = b.lower()
    return lb in s or any(p in s for p in lb.split("/"))


class _Ctx:
    __slots__ = ("sets", "cwd", "cwd_trusted", "d0", "abs_cd", "k2_item", "H", "herestrings")


def _git_globals(rest: list[str], araws_rest: list[str]):
    """G-1 to G-3. Returns (reason or None, silent, index of the subcommand, -C values)."""
    i = 0
    cdirs: list[str] = []
    while i < len(rest) and rest[i].startswith("-"):
        t = rest[i]
        if t == "-C":
            if i + 1 >= len(rest) or not _lit(araws_rest[i + 1]):
                return R_GITGLOBAL, False, i, cdirs
            cdirs.append(rest[i + 1])
            i += 2
            continue
        if t in _GIT_OK_GLOBALS:
            i += 1
            continue
        if t in _GIT_PRINT_GLOBALS and i == len(rest) - 1:
            return None, True, i, cdirs
        return R_GITGLOBAL, False, i, cdirs
    return None, i >= len(rest), i, cdirs


def _git_f2(sub: str, args: list[str]) -> bool:
    """F-2: a KNOWN git subcommand's option that runs a program."""
    for j, t in enumerate(args):
        short = t.startswith("-") and not t.startswith("--") and len(t) > 1
        if sub in ("fetch", "pull", "ls-remote", "clone") and _long_prefix(t, "--upload-pack"):
            return True
        if sub in ("clone", "ls-remote") and short and "u" in t[1:]:
            return True
        if sub == "clone" and (
            _long_prefix(t, "--template", 5)
            or _long_prefix(t, "--config", 5)
            or (short and "c" in t[1:])
        ):
            return True
        if sub in ("merge", "pull"):
            v = None
            if t == "--strategy" or t == "-s":
                v = args[j + 1] if j + 1 < len(args) else ""
            elif t.startswith("--strategy="):
                v = t.split("=", 1)[1]
            elif short and "s" in t[1:]:
                rest = t[t.index("s", 1) + 1 :]
                v = rest if rest else (args[j + 1] if j + 1 < len(args) else "")
            if v is not None and v not in _MERGE_STRATEGIES:
                return True
        if sub == "grep" and (_long_prefix(t, "--open-files-in-pager") or (short and "O" in t[1:])):
            return True
    return False


def _data_f2(P: str, args: list[str]) -> bool:
    if P == "rg":
        return any(t == "--pre" or t.startswith("--pre=") for t in args)
    if P == "sort":
        return any(_long_prefix(t, "--compress-program") for t in args)
    return False


def _config_class(args: list[str], araws: list[str]):
    """Table H, H-1 for `git config`: (reason or None, "read" | "write")."""
    sub = None
    mode = None
    pos: list[tuple[str, str]] = []
    i = 0
    while i < len(args):
        t = args[i]
        if t.startswith("--"):
            name, eq, _v = t.partition("=")
            if name in _CFG_WRITE_MODES:
                mode = (
                    "write"
                    if name not in ("--rename-section", "--remove-section", "--edit")
                    else "h3"
                )
            elif name in _CFG_READ_MODES:
                mode = mode or "read"
            elif name in _CFG_NOVAL:
                pass
            elif name in _CFG_VAL:
                if not eq:
                    i += 1
            elif name.startswith("--no-") and ("--" + name[5:]) in (_CFG_NOVAL | _CFG_VAL):
                pass
            else:
                return R_CONFIG, "write"
            i += 1
            continue
        if t.startswith("-") and len(t) > 1:
            k = 1
            while k < len(t):
                ch = t[k]
                if ch in "ft":
                    if k == len(t) - 1:
                        i += 1
                    break
                if ch == "l":
                    mode = mode or "read"
                elif ch == "e":
                    mode = "h3"
                elif ch == "z":
                    pass
                else:
                    return R_CONFIG, "write"
                k += 1
            i += 1
            continue
        if sub is None and not pos and t in _CFG_SUBS:
            sub = t
        else:
            pos.append((t, araws[i] if i < len(araws) else t))
        i += 1
    if sub in ("edit", "rename-section", "remove-section") or mode == "h3":
        return R_CONFIG, "write"  # H-3
    if sub in ("set", "unset") or mode == "write":
        cls = "write"
    elif sub in ("get", "list") or mode == "read":
        cls = "read"
    else:
        cls = "write" if len(pos) >= 2 else "read"
    if cls == "write":
        if pos:
            key, raw = pos[0]
            if not _lit(raw) or _CFG_FAMILY_RE.match(key.lower()):
                return R_CONFIG, "write"
    return None, cls


def _gh_config(args: list[str]) -> str | None:
    """H-6 to H-8."""
    if not args:
        return R_CONFIG
    sub = args[0]
    if sub in ("get", "list", "clear-cache"):
        return None
    if sub == "set":
        rest = args[1:]
        i = 0
        while len(rest) > i:
            t = rest[i]
            if t in ("-h", "--host"):
                i += 2
                continue
            if t.startswith("--host=") or t.startswith("-"):
                i += 1
                continue
            return R_CONFIG if t.lower() in ("editor", "pager", "browser") else None
        return None
    return R_CONFIG


def _master_drop(
    ctx: _Ctx, d: str | None, trusted: bool, has_repo: bool, url_slug: str | None = None
) -> bool:
    """Master drop, amended (F-B3): every condition must hold for `master` to leave the PR set."""
    if has_repo or "GH_REPO" in os.environ or "GH_HOST" in os.environ:
        return False
    if not trusted or not d or not ctx.sets.master_base_repos:
        return False
    rd = os.path.realpath(d)
    slug = None
    for root, s in ctx.sets.master_base_repos:
        if rd == root or rd.startswith(root.rstrip(os.sep) + os.sep):
            slug = s
            break
    if slug is None:
        return False
    if url_slug is not None and url_slug.lower() != slug.lower():
        return False
    r = _read("git", d, ["config", "--get-regexp", r"^remote\..*\.url$"])
    if r is None or r[0] != 0:
        return False
    lines = [ln for ln in r[1].splitlines() if ln.strip()]
    if not lines:
        return False
    for ln in lines:
        parts = ln.split(None, 1)
        m = _GH_URL_RE.search(parts[1].strip()) if len(parts) == 2 else None
        if not m or f"{m.group(1)}/{m.group(2)}".lower() != slug.lower():
            return False
    r2 = _read("git", d, ["config", "--get-regexp", r"^remote\..*\.gh-resolved$"])
    if r2 is None or r2[0] != 1:
        return False
    return True


def _pr_set(ctx: _Ctx, drop: bool) -> frozenset:
    return ctx.sets.pr_set - {"master"} if drop else ctx.sets.pr_set


def _source_checks(d: str, b: str) -> str | None:
    for argv, want in (
        (["show-ref", "--verify", "--quiet", f"refs/heads/{b}"], 0),
        (["symbolic-ref", "-q", f"refs/heads/{b}"], 1),
        (["show-ref", "--verify", "--quiet", f"refs/tags/{b}"], 1),
    ):
        r = _read("git", d, argv)
        if r is None:
            return _r_push("read failed")
        if r[0] != want:
            return _r_push("source branch check")
    return None


def _push_config(d: str, remote: str) -> str | None:
    pat = r"^(remote\." + re.escape(remote) + r"\.(push|pushurl|mirror)|url\..*\.pushinsteadof)$"
    r = _read("git", d, ["config", "--get-regexp", pat])
    if r is None:
        return _r_push("read failed")
    if r[0] != 1:
        return _r_push("push config")
    return None


def _push_rules(args: list[str], d: str | None, trusted: bool, ctx: _Ctx) -> str | None:
    """G-8, the push rules."""
    sets = ctx.sets
    if not sets.registry_ok:
        return _r_push("registry unavailable")
    pos = [a for a in args if not a.startswith("-")]
    opts = [a for a in args if a.startswith("-")]
    if args and all(a in ("-h", "--help", "--help-all") for a in args):
        return None
    delete = False
    fwl = None
    for o in opts:
        if o in _PUSH_OK_OPTS:
            continue
        if sets.live and o == "--delete":
            delete = True
            continue
        if sets.live and _FWL_RE.match(o):
            fwl = _FWL_RE.match(o).group(1)
            continue
        return _r_push("option")
    if not pos or not _REMOTE_RE.match(pos[0]):
        return _r_push("remote")
    remote, refs = pos[0], pos[1:]
    if sets.live and (delete or fwl is not None or (len(refs) == 1 and refs[0].startswith(":"))):
        # the live delete forms: `--delete B` or `:B`, with an optional matching --force-with-lease
        if len(refs) != 1:
            return _r_push("refspec shape")
        b = refs[0][1:] if refs[0].startswith(":") else refs[0]
        if (refs[0].startswith(":") and delete) or not (delete or refs[0].startswith(":")):
            return _r_push("option")
        if not _ref_ok(b) or b.upper() == "HEAD" or (fwl is not None and fwl != b):
            return _r_push("refspec shape")
        if _protected(b, sets.push_set):
            return _r_push("protected target")
        if d is None:
            return _r_push("directory unknown")
        return _push_config(d, remote)
    if not 1 <= len(refs) <= 8:
        return _r_push("refspec shape")
    for b in refs:
        if not _ref_ok(b):
            return _r_push("refspec shape")
        if b == "HEAD" and len(refs) != 1:
            return _r_push("refspec shape")
        if _protected(b, sets.push_set):
            return _r_push("protected target")
    branches = []
    if refs == ["HEAD"]:
        if not trusted or d is None:
            return _r_push("directory unknown")
        h = _resolve_head(d)
        if h is None:
            return _r_push("read failed")
        if h[0] != 0 or not h[1]:
            return _r_push("HEAD unresolved")
        if not _ref_ok(h[1]):
            return _r_push("refspec shape")
        if _protected(h[1], sets.push_set):
            return _r_push("protected target")
        branches = [h[1]]
    else:
        if d is None:
            return _r_push("directory unknown")
        branches = refs
    for b in branches:
        r = _source_checks(d, b)
        if r:
            return r
    return _push_config(d, remote)


def _parse_flags(args: list[str], val: frozenset, boolf: frozenset):
    """create's parser (I-4, I-7): (values {flag: [v...]}, positionals, unknown token or None). Value flags take the
    next token even when it starts with `-`; `--f=v`, `-Xv`, `-X v`, and a leading `=` on a short value is dropped."""
    vals: dict[str, list[str]] = {}
    pos: list[str] = []
    i = 0
    while i < len(args):
        t = args[i]
        if t.startswith("--") and len(t) > 2:
            name, eq, v = t.partition("=")
            if name in val:
                if not eq:
                    if i + 1 >= len(args):
                        return vals, pos, t
                    v = args[i + 1]
                    i += 1
                vals.setdefault(name, []).append(v)
            elif name in boolf and not eq:
                vals.setdefault(name, []).append("")
            else:
                return vals, pos, t
            i += 1
            continue
        if t.startswith("-") and len(t) >= 2:
            name = t[:2]
            if name in val:
                if len(t) > 2:
                    v = t[2:]
                    if v.startswith("="):
                        v = v[1:]
                else:
                    if i + 1 >= len(args):
                        return vals, pos, t
                    v = args[i + 1]
                    i += 1
                vals.setdefault(name, []).append(v)
            elif name in boolf and len(t) == 2:
                vals.setdefault(name, []).append("")
            else:
                return vals, pos, t
            i += 1
            continue
        pos.append(t)
        i += 1
    return vals, pos, None


def _strip_heads(b: str) -> str:
    lb = b.lower()
    for pre in ("refs/heads/", "heads/"):
        if lb.startswith(pre):
            return b[len(pre) :]
    return b


def _pr_create(
    args: list[str],
    d: str | None,
    trusted: bool,
    ctx: _Ctx,
    *,
    prog: str = "gh pr create",
    val=_PRC_VAL,
    boolf=_PRC_BOOL,
    base_flags=("--base", "-B"),
    head_flags=("--head", "-H"),
    owner_prefix: bool = False,
) -> str | None:
    """I-4 (and E-3b's `hub pull-request`, with hub's flag table and `OWNER:BRANCH`)."""
    if not ctx.sets.registry_ok:
        return _r_pr("registry unavailable", prog)
    if not owner_prefix:
        for t in args:
            if (
                t in ("-R", "--repo")
                or t.startswith("--repo=")
                or (t.startswith("-R") and len(t) > 2)
            ):
                return _r_pr("--repo", prog)
    vals, pos, bad = _parse_flags(args, val, boolf)
    if bad is not None or pos:
        return _r_pr("unknown token", prog)
    bases = [v for f in base_flags for v in vals.get(f, [])]
    heads = [v for f in head_flags for v in vals.get(f, [])]
    if not bases:
        return _r_pr("base missing", prog)
    if len(bases) > 1:
        return _r_pr("base repeated", prog)
    base = bases[0]
    owned = False
    if owner_prefix and ":" in base:
        base = base.split(":", 1)[1]
        owned = True
    base = _strip_heads(base).lower()
    if not _REFSPEC_RE.match(base):
        return _r_pr("unknown token", prog)
    drop = (not owned) and _master_drop(ctx, d, trusted, False) if base == "master" else False
    if base in _pr_set(ctx, drop):
        return _r_pr("protected base", prog)
    if len(heads) > 1:
        return _r_pr("head", prog)
    if heads:
        h = heads[0]
        if owner_prefix and ":" in h:
            h = h.split(":", 1)[1]
        if not _ref_ok(h) or h == "HEAD" or _protected(h, ctx.sets.push_set):
            return _r_pr("head", prog)
        return None
    if not trusted or d is None:
        return _r_pr("directory unknown", prog)
    hh = _resolve_head(d)
    if (
        hh is None
        or hh[0] != 0
        or not hh[1]
        or not _ref_ok(hh[1])
        or _protected(hh[1], ctx.sets.push_set)
    ):
        return _r_pr("head", prog)
    return None


def _pr_merge(
    args: list[str], araws: list[str], d: str | None, trusted: bool, ctx: _Ctx, pre_repo: str | None
) -> str | None:
    """I-6 as revision 6c replaces it, with 6d's options and base-read directory rule."""
    disable_auto = False
    vals: dict[str, list[str]] = {}
    pos: list[tuple[str, str]] = []
    i = 0
    while i < len(args):
        t = args[i]
        if t.startswith("--") and len(t) > 2:
            name, eq, v = t.partition("=")
            if name in _PRM_VAL:
                if not eq:
                    if i + 1 >= len(args):
                        return _r_merge("unknown option")
                    v = args[i + 1]
                    if name == "--repo" and not _lit(araws[i + 1]):
                        return _r_merge("selector the gate cannot read")
                    i += 1
                elif name == "--repo" and not _lit(v):
                    return _r_merge("selector the gate cannot read")
                vals.setdefault(name, []).append(v)
            elif name in _PRM_BOOL and not eq:
                pass
            elif name == "--disable-auto" and not eq:
                disable_auto = True
            else:
                return _r_merge("unknown option")
            i += 1
            continue
        if t.startswith("-") and len(t) >= 2:
            name = t[:2]
            if name in _PRM_VAL:
                if len(t) > 2:
                    v = t[2:].lstrip("=") if t[2:3] == "=" else t[2:]
                    if name == "-R" and not _lit(v):
                        return _r_merge("selector the gate cannot read")
                else:
                    if i + 1 >= len(args):
                        return _r_merge("unknown option")
                    v = args[i + 1]
                    if name == "-R" and not _lit(araws[i + 1]):
                        return _r_merge("selector the gate cannot read")
                    i += 1
                vals.setdefault(name, []).append(v)
            elif name in _PRM_BOOL and len(t) == 2:
                pass
            else:
                return _r_merge("unknown option")
            i += 1
            continue
        pos.append((t, araws[i]))
        i += 1
    if disable_auto:
        return None  # 6d: the flag only turns auto-merge off; it merges nothing
    if len(pos) > 1:
        return _r_merge("more than one selector")
    sel = pos[0][0] if pos else None
    url = _PR_URL_RE.match(sel) if sel else None
    if sel is not None and not url and not _lit(pos[0][1]):
        return _r_merge("selector the gate cannot read")
    repos = vals.get("-R", []) + vals.get("--repo", []) + ([pre_repo] if pre_repo else [])
    if len(repos) > 1:
        return _r_merge("more than one selector")
    repo = repos[0] if repos else None
    if "GH_REPO" in os.environ or "GH_HOST" in os.environ:
        return _r_merge("GH_REPO or GH_HOST set")
    if not ctx.sets.registry_ok:
        return _r_merge("registry unavailable")
    known_dir = bool(d) and trusted
    if not (known_dir or repo or url):
        return _r_merge("directory unknown")
    argv = (
        ["pr", "view"]
        + ([sel] if sel else [])
        + (["-R", repo] if repo else [])
        + ["--json", "baseRefName", "-q", ".baseRefName"]
    )
    r = _read("gh", d if known_dir else None, argv)
    if r is None or r[0] != 0:
        return _r_merge("base read failed")
    out = r[1].strip()
    if not out or "\n" in out:
        return _r_merge("base read failed")
    base = _strip_heads(out).lower()
    url_slug = f"{url.group(1)}/{url.group(2)}" if url else None
    drop = base == "master" and known_dir and _master_drop(ctx, d, trusted, bool(repo), url_slug)
    if base in _pr_set(ctx, drop):
        return _r_merge(f"a merge into a protected branch (base {out})")
    return None


def _pr_edit(args: list[str]) -> str | None:
    """I-7."""
    vals, pos, bad = _parse_flags(args, _PRE_VAL, _PRE_BOOL)
    if bad is not None:
        if bad.split("=", 1)[0] in ("--base", "-B") or bad.startswith("-B"):
            return _r_pr("base change", "gh pr edit")
        return _r_pr("unknown token", "gh pr edit")
    if vals.get("--base") or vals.get("-B"):
        return _r_pr("base change", "gh pr edit")
    if len(pos) > 1:
        return _r_pr("unknown token", "gh pr edit")
    return None


def _curl_write(P: str, argv: list[str]) -> bool:
    args = argv[1:]
    for j, t in enumerate(args):
        if t.startswith("--"):
            name, eq, v = t.partition("=")
            if name == "--request":
                v = v if eq else (args[j + 1] if j + 1 < len(args) else "")
                if v.upper() != "GET":
                    return True
            if (
                name.startswith("--data")
                or name.startswith("--form")
                or name in ("--json", "--upload-file", "--raw")
            ):
                return True
            if P == "wget" and (
                name.startswith("--post-") or name == "--body-data" or name == "--body-file"
            ):
                return True
            if P == "wget" and name == "--method":
                v = v if eq else (args[j + 1] if j + 1 < len(args) else "")
                if v.upper() != "GET":
                    return True
            if P in ("http", "https", "xh") and name in ("--form", "--multipart"):
                return True
            continue
        if t.startswith("-") and len(t) > 1:
            for k, ch in enumerate(t[1:], 1):
                if ch == "X":
                    v = t[k + 1 :] or (args[j + 1] if j + 1 < len(args) else "")
                    if v.upper() != "GET":
                        return True
                    break
                if ch in "dFT" and P in ("curl", "wget"):
                    return True
                if ch == "f" and P in ("http", "https", "xh"):
                    return True
            continue
    if P in ("http", "https", "xh"):
        pos = [t for t in args if not t.startswith("-")]
        for t in pos:
            if t.upper() in ("POST", "PUT", "PATCH", "DELETE"):
                return True
            if "github.com" in t.lower():
                continue
            if "=" in t or "@" in t:
                return True
    return False


def _interp(it: _Item, ctx: _Ctx) -> str | None:
    """Table F, F-1."""
    P = it.P
    args = it.argv[1:]
    code: str | None = None
    script = False
    i = 0
    if re.match(r"^(python[0-9.]*|pypy3?)$", P):
        while i < len(args):
            t = args[i]
            if t == "--":
                script = i + 1 < len(args) and args[i + 1] != "-"
                break
            if t.startswith("--"):
                i += 1
                continue
            if t.startswith("-") and len(t) > 1:
                k, done = 1, False
                while k < len(t):
                    ch = t[k]
                    if ch == "c":
                        code = t[k + 1 :] or (args[i + 1] if i + 1 < len(args) else "")
                        done = True
                        break
                    if ch == "m":
                        script = True
                        done = True
                        break
                    if ch in "WX":
                        if k == len(t) - 1:
                            i += 1
                        break
                    k += 1
                if done:
                    break
                i += 1
                continue
            script = t != "-"
            break
    elif P in ("node", "nodejs", "bun"):
        while i < len(args):
            t = args[i]
            name, eq, v = t.partition("=")
            if name in ("-e", "--eval", "-p", "--print"):
                code = v if eq else (args[i + 1] if i + 1 < len(args) else "")
                break
            if name in ("-r", "--require"):
                i += 1 if eq else 2
                continue
            if t.startswith("-"):
                i += 1
                continue
            script = t != "-"
            break
    elif P == "deno":
        pos = [t for t in args if not t.startswith("-")]
        if pos and pos[0] == "eval":
            code = pos[1] if len(pos) > 1 else ""
        elif pos:
            script = True
    elif P in ("perl", "ruby", "lua", "php", "osascript", "expect", "tclsh", "wish"):
        letters = {
            "perl": "eE",
            "ruby": "e",
            "lua": "e",
            "php": "rBRE",
            "osascript": "e",
            "expect": "c",
        }.get(P, "")
        codes: list[str] = []
        while i < len(args):
            t = args[i]
            if t == "--":
                script = i + 1 < len(args)
                break
            if t.startswith("-") and len(t) > 1 and not t.startswith("--"):
                hit = False
                for k, ch in enumerate(t[1:], 1):
                    if ch in letters and (P not in ("php", "lua", "osascript", "expect") or k == 1):
                        rest = t[k + 1 :]
                        if rest:
                            codes.append(rest)
                        else:
                            codes.append(args[i + 1] if i + 1 < len(args) else "")
                            i += 1
                        hit = True
                        break
                    if P == "expect" and ch == "f":
                        script = True
                        hit = True
                        break
                if P == "expect" and script:
                    break
                i += 1
                if hit and P != "osascript":
                    break
                continue
            if t.startswith("--"):
                i += 1
                continue
            if not codes:
                script = t != "-"
            break
        if codes:
            code = "\n".join(codes)
    elif P in ("awk", "gawk", "mawk", "nawk"):
        has_f = False
        while i < len(args):
            t = args[i]
            if t == "--":
                i += 1
                break
            if t in ("-e", "--source") and P == "gawk":
                code = args[i + 1] if i + 1 < len(args) else ""
                i += 2
                continue
            if t.startswith("--source=") and P == "gawk":
                code = t.split("=", 1)[1]
                i += 1
                continue
            if t[:2] in ("-F", "-v", "-f", "-i", "-l") and t.startswith("-"):
                if t[:2] == "-f":
                    has_f = True
                i += 1 if len(t) > 2 else 2
                continue
            if t.startswith("-") and len(t) > 1:
                i += 1
                continue
            break
        if has_f:
            script = True
        elif code is None and i < len(args):
            code = args[i]
    if code is None and not script:
        if it.heredocs:
            code = "\n".join(ctx.H[k] for k in it.heredocs if k < len(ctx.H))
        elif it.herestrings:
            code = "\n".join(it.herestrings)
    if code is not None:
        return R_INTERP if PT_TRIGGER.search(_pt_norm(code)) else None
    if script:
        return R_OTHER if _reduced_hit(it.argv[1:]) else None
    if it.stdin_pipe:
        return R_INTERP
    return None


_INTERP_NAME_RE = re.compile(
    r"^(python[0-9.]*|pypy3?|node|nodejs|bun|deno|perl|ruby|php|lua|osascript|expect|tclsh"
    r"|wish|awk|gawk|mawk|nawk)$"
)


def _gh_item(it: _Item, d: str | None, trusted: bool, ctx: _Ctx):
    """Table I. Returns (reason, kind, label)."""
    rest = it.argv[1:]
    rr = it.araws[1:]
    i = 0
    pre_repo = None
    while i < len(rest) and rest[i].startswith("-"):
        t = rest[i]
        if t in ("-h", "--help"):
            i += 1
            continue
        if t in ("-R", "--repo"):
            if i + 1 >= len(rest) or not _lit(rr[i + 1]):
                return R_GHFLAG, "other", "gh"
            pre_repo = rest[i + 1]
            i += 2
            continue
        if t.startswith("--repo=") or (t.startswith("-R") and len(t) > 2):
            v = t.split("=", 1)[1] if t.startswith("--repo=") else t[2:]
            if not _lit(v) or not re.match(r"^(-R|--repo=)[A-Za-z0-9._/+-]+$", rr[i]):
                return R_GHFLAG, "other", "gh"
            pre_repo = v
            i += 1
            continue
        return R_GHFLAG, "other", "gh"
    if i >= len(rest):
        return None, "ghread", "gh"
    if not _lit(rr[i]):
        return R_NONLIT, "other", "gh"
    top = rest[i]
    if top not in _GH_TOPS:
        return R_GHSUB, "other", f"gh {top}"
    sub = rest[i + 1] if i + 1 < len(rest) else None
    args = rest[i + 2 :]
    aargs = rr[i + 2 :]
    label = f"gh {top} {sub}" if sub else f"gh {top}"
    if top == "pr":
        if sub is None:
            return None, "ghread", label
        if not _lit(rr[i + 1]):
            return R_GHSUB, "other", label
        if sub.startswith("-"):
            return (None, "ghread", label) if sub in ("-h", "--help") else (R_GHSUB, "other", label)
        if sub not in _GH_PR_SUBS:
            return R_GHSUB, "other", label
        if sub in ("create", "new"):
            if pre_repo is not None:
                return _r_pr("--repo"), "pushpr", label
            return _pr_create(args, d, trusted, ctx), "pushpr", label
        if sub == "merge":
            return _pr_merge(args, aargs, d, trusted, ctx, pre_repo), "pushpr", label
        if sub == "edit":
            return _pr_edit(args), "other", label
        if sub == "revert":
            return R_REVERT, "other", label
        return (
            None,
            ("ghread" if sub in ("view", "list", "status", "checks", "diff") else "other"),
            label,
        )
    if top == "repo" and sub == "sync":
        return R_SYNC, "other", label
    if top == "api":
        ai = i
        r = _gh_api_is_mutating(["gh", "api"] + rest[:ai] + rest[ai + 1 :])
        return r, ("other" if r else "ghread"), "gh api"
    if top == "config":
        return _gh_config(rest[i + 1 :]), "other", label
    reads = {
        "repo": ("view",),
        "issue": ("view", "list"),
        "run": ("view", "list", "watch"),
        "release": ("view", "list"),
        "workflow": ("view", "list"),
        "auth": ("status",),
    }
    if top == "search" or (sub in reads.get(top, ())):
        return None, "ghread", label
    return None, "other", label


def _git_item(
    it: _Item, argv: list[str], araws: list[str], d0: str | None, ctx: _Ctx, prog: str = "git"
):
    """Table G. Returns (reason, kind, label)."""
    rest, rr = argv[1:], araws[1:]
    r, silent, i, cdirs = _git_globals(rest, rr)
    if r:
        return r, "other", prog
    if silent:
        return None, "gitread", prog
    if not _GIT_SUB_RE.match(rr[i]):
        return R_NONLIT, "other", prog
    sub = rest[i]
    args = rest[i + 1 :]
    aargs = rr[i + 1 :]
    label = f"git {sub}"
    if args == ["--help"]:
        return None, "gitread", label
    d, abs_c = d0, False
    for c in cdirs:
        d, ab = _join_dir(d, c)
        abs_c = abs_c or ab
    trusted = ctx.cwd_trusted or ctx.abs_cd or abs_c
    if sub == "push":
        return _push_rules(args, d, trusted, ctx), "pushpr", label
    if sub == "config":
        r, cls = _config_class(args, aargs)
        return r, ("gitread" if cls == "read" else "other"), label
    if sub in _KNOWN_GIT:
        if _git_f2(sub, args):
            return R_OPT, "other", label
        return None, ("gitread" if _git_read(sub, args) else "other"), label
    return R_GITSUB, "other", label


def _git_read(sub: str, args: list[str]) -> bool:
    """J-3."""
    if sub in _J3_GIT_READS:
        return True
    if sub == "branch":
        return _git_branch_change(args) is None
    if sub == "tag":
        return not [a for a in args if not a.startswith("-")] or "-l" in args or "--list" in args
    if sub == "reflog":
        return not args or args[0].startswith("-") or args[0] == "show"
    if sub == "stash":
        return bool(args) and args[0] in ("list", "show")
    if sub == "worktree":
        return bool(args) and args[0] == "list"
    if sub == "remote":
        return not args or args[0] in ("-v", "--verbose", "show", "get-url")
    return False


def _hub_item(it: _Item, d0: str | None, ctx: _Ctx):
    """E-3b."""
    rest, rr = it.argv[1:], it.araws[1:]
    r, silent, i, cdirs = _git_globals(rest, rr)
    if r:
        return r, "other", "hub"
    if silent:
        return None, "other", "hub"
    if not _lit(rr[i]):
        return R_NONLIT, "other", "hub"
    sub = rest[i]
    args = rest[i + 1 :]
    label = f"hub {sub}"
    d, abs_c = d0, False
    for c in cdirs:
        d, ab = _join_dir(d, c)
        abs_c = abs_c or ab
    trusted = ctx.cwd_trusted or ctx.abs_cd or abs_c
    if sub == "pull-request":
        return (
            _pr_create(
                args,
                d,
                trusted,
                ctx,
                prog="hub pull-request",
                val=_HUB_PR_VAL,
                boolf=_HUB_PR_BOOL,
                base_flags=("-b", "--base"),
                head_flags=("-h", "--head"),
                owner_prefix=True,
            ),
            "pushpr",
            label,
        )
    if sub == "push":
        return _push_rules(args, d, trusted, ctx), "pushpr", label
    if sub == "api":
        rr2 = _gh_api_is_mutating(["hub", "api"] + args)
        return rr2, "other", label
    if sub in ("merge", "release", "create", "fork", "delete", "gist"):
        return R_OTHER, "other", label
    if sub in ("sync", "ci-status", "browse", "compare"):
        return None, "other", label
    if sub == "issue":
        if args and args[0] in ("create", "update", "transfer"):
            return R_OTHER, "other", label
        return None, "other", label
    return _git_item(it, ["git"] + rest, ["git"] + rr, d0, ctx, prog="hub")


def _gt_item(it: _Item):
    """E-4b."""
    args = it.argv[1:]
    i = 0
    while i < len(args):
        t = args[i]
        if t == "--cwd":
            i += 2
            continue
        if t.startswith("-"):
            i += 1
            continue
        if t in _GT_SUBMIT:
            return R_OTHER, "pushpr", "gt"
        i += 1
    return None, "other", "gt"


# sudo's long options that take a separated value (sudo(8)); a dash-led next word is still scanned as a flag.
_SUDO_LONG_VAL = (
    "--user",
    "--group",
    "--close-from",
    "--chdir",
    "--chroot",
    "--prompt",
    "--role",
    "--type",
    "--other-user",
    "--command-timeout",
    "--host",
    "--login-class",
)


def _sudo_login(it: _Item) -> bool:
    """D-6: a sudo whose own flags hold -i, --login, -s or --shell."""
    toks = it.tokens[: len(it.tokens) - len(it.argv)] if it.argv else it.tokens
    in_sudo = False
    operand = False
    for t in toks:
        if _prog(t) == "sudo":
            in_sudo, operand = True, False
            continue
        if not in_sudo:
            continue
        if operand:
            operand = False
            if not t.startswith("-"):
                continue  # the value of the option before it (`-u root`), not the command
        if not t.startswith("-"):
            in_sudo = False
            continue
        if t.startswith("--"):
            if _long_prefix(t, "--login") or _long_prefix(t, "--shell"):
                return True
            if "=" not in t and any(_long_prefix(t, n) for n in _SUDO_LONG_VAL):
                operand = True
            continue
        for j, ch in enumerate(t[1:], 1):
            if ch in "is":
                return True
            if ch in "ugCDprtUTRhc":
                operand = j == len(t) - 1
                break
    return False


def _judge_item(it: _Item, ctx: _Ctx):
    """G3 for one item: (reason, kind, label). kind is one of pushpr, neutral, k2cd, data, gitread, ghread, other."""
    if not it.text.strip():
        return None, "neutral", ""
    if not it.ok:
        return R_UNBAL, "other", "a command"
    if not it.argv:
        return None, "neutral", ""
    if it.dirs or _sudo_login(it):
        return R_WRAPDIR, "other", it.P
    if not _lit(it.araws[0]):
        return R_NONLIT, "other", it.P
    P = it.P
    if P in _NEUTRAL:
        return None, "neutral", P
    if P in _DATA:
        if _data_f2(P, it.argv[1:]):
            return R_OPT, "other", P
        return (
            None,
            ("other" if _has_output(it) else "data"),
            ("an output redirection" if _has_output(it) else P),
        )
    if P in _DIRP:
        return None, ("k2cd" if it.idx == ctx.k2_item else "other"), P
    out_label = None
    if P == "git":
        r, kind, label = _git_item(it, it.argv, it.araws, ctx.d0, ctx)
    elif P == "hub":
        r, kind, label = _hub_item(it, ctx.d0, ctx)
    elif P == "gh":
        trusted = ctx.cwd_trusted or ctx.abs_cd
        r, kind, label = _gh_item(it, ctx.d0, trusted, ctx)
    elif P == "gt":
        r, kind, label = _gt_item(it)
    elif P in _CURLS:
        hit = any("github.com" in t.lower() for t in it.argv)
        r = R_CURL if hit and _curl_write(P, it.argv) else None
        kind, label = "other", P
    elif P in _SHELLS:
        r = R_OTHER if _reduced_hit(it.argv[1:]) else None
        kind, label = "other", P
    elif _INTERP_NAME_RE.match(P):
        r = _interp(it, ctx)
        kind, label = "other", P
    elif P == "find" and any(t in ("-exec", "-execdir", "-ok", "-okdir") for t in it.argv):
        r, kind, label = R_OTHER, "other", P
    else:
        if _prword_hit(it.argv):
            return R_PRWORD, "other", P
        r = R_OTHER if _reduced_hit(it.argv) else None
        kind, label = "other", P
    if kind in ("gitread", "ghread", "data") and _has_output(it):
        kind, out_label = "other", "an output redirection"
    return r, kind, out_label or label


def _is_e9(it: _Item) -> bool:
    P = it.P
    if (
        not it.argv
        or P in _NEUTRAL
        or P in _DATA
        or P in _DIRP
        or P in ("git", "hub", "gh", "gt")
        or P in _CURLS
    ):
        return False
    if P in _SHELLS or _INTERP_NAME_RE.match(P) or P in ("eval", "xargs", "parallel"):
        return False
    if P == "find" and any(t in ("-exec", "-execdir", "-ok", "-okdir") for t in it.argv):
        return False
    return True


def _record_split(g: _G0, items: list[_Item]) -> list[bool]:
    """C-6 (iv): which records `_cwd_items` split into items of their own, matched greedily in opener order."""
    split = [False] * len(g.U)
    openers: list[
        tuple[int, str]
    ] = []  # (item index, opener) for each item whose operators end with an opener
    bt_open = False
    for it in items:
        last_open = None
        for op in it.ops:
            if op == "`":
                bt_open = not bt_open
                last_open = "`" if bt_open else None
            elif op in ("$(", "<(", ">("):
                last_open = op
            else:
                last_open = None
        if last_open:
            openers.append((it.idx, last_open))
    p = 0
    for ri, rec in enumerate(g.U):
        if rec["ctx"] != "cmd" or rec["opener"] not in ("$(", "`", "<(", ">(") or rec.get("braced"):
            continue
        q = p
        while q < len(openers) and openers[q][1] != rec["opener"]:
            q += 1
        if q < len(openers):
            split[ri] = True
            p = q + 1
    return split


def _pt_ask(command: str, cwd: str | None, sets: Sets, cwd_trusted: bool) -> str | None:
    if not command:
        return None
    # 1. the code qualifier, first, as find_outward checks it
    if _lib._has_code_qualifier(command):
        return _lib.CODE_QUALIFIER_TEXT
    # 2. G0
    g = _G0(command)
    S = g.S
    # D-1: the items, read on S
    items = [_parse_item(k, ops, text) for k, (ops, text) in enumerate(_lib._cwd_items(S))]
    # 3. Table A, on every command
    for it in items:
        r = _table_a(it)
        if r:
            return r
    # 4. Table B, the trigger
    triggered = (
        bool(PT_TRIGGER.search(g.norm))
        or any(it.ok and it.argv and it.suffix and not _lit(it.araws[0]) for it in items)
        or (bool(PT_TRIGGER.search(g.norm_code)) and bool(_INTERP_WORD_RE.search(g.norm)))
    )
    if not triggered:
        # the PRWORDS path (revision 6e): Tables A, D and E only
        for it in items:
            if not it.ok:
                if _PRWORDS_RE.search(_pt_norm(it.text)):
                    return R_UNBAL
                continue
            if _is_e9(it) and _prword_hit(it.argv):
                return R_PRWORD
        return None
    # 5. C-1, C-2
    if g.unbalanced or g.unreadable:
        return R_UNBAL
    # 6. C-3, C-4
    for it in items:
        if not it.ok:
            continue
        toks = list(it.tokens)
        while toks and toks[0] in _lib.CONTROL_WORDS:
            toks = toks[1:]
        if toks:
            w = toks[0]
            if w in _ENV_WORDS:
                return R_ENV
            if w == "set" and any(
                (t.startswith("-") and not t.startswith("--") and "a" in t[1:]) for t in toks[1:]
            ):
                return R_ENV
            if w == "set" and any(
                t == "-o" and k + 2 < len(toks) + 1 and toks[1:][k + 1 : k + 2] == ["allexport"]
                for k, t in enumerate(toks[1:])
            ):
                return R_ENV
        if any(_ENV_ASSIGN_RE.match(t) for t in it.prefix):
            return R_ENV
    # Table K: the directory
    ctx = _Ctx()
    ctx.sets, ctx.cwd, ctx.cwd_trusted, ctx.H = sets, cwd, cwd_trusted, g.H
    ctx.herestrings = g.herestrings
    ctx.abs_cd, ctx.k2_item = False, None
    d0 = cwd
    m = _K2_RE.match(S)
    if m and m.group(1) != "-" and items and items[0].ok and items[0].P == "cd":
        lit = os.path.expanduser(m.group(1))
        if os.path.isabs(lit):
            d0, ctx.abs_cd = lit, True
        else:
            d0 = os.path.join(cwd, lit) if cwd else None
        ctx.k2_item = 0
    for it in items:
        if it.ok and it.argv and it.P in _DIRP and it.idx != ctx.k2_item:
            d0, ctx.abs_cd = None, False
    ctx.d0 = d0
    # 7. G3, per item
    judged = []
    for it in items:
        r, kind, label = _judge_item(it, ctx)
        if r:
            return r
        judged.append((it, kind, label))
    # 8. Table J: a push or PR stands alone
    if any(kind == "pushpr" for _, kind, _ in judged):
        for it, kind, label in judged:
            if kind in ("pushpr", "neutral", "k2cd", "data", "gitread", "ghread"):
                continue
            return _r_alone(label or "another command")
    # 9. C-6
    if g.U:
        split = _record_split(g, items)
        if (
            any(kind == "pushpr" for _, kind, _ in judged)
            or any(
                _is_a6(it)
                or (
                    it.ok
                    and it.P == "find"
                    and any(t in ("-exec", "-execdir", "-ok", "-okdir") for t in it.argv)
                )
                for it in items
            )
            or any(it.ok and it.argv and it.suffix and not _lit(it.araws[0]) for it in items)
            or any(
                not split[ri]
                and rec["body"] is not None
                and PT_TRIGGER.search(_pt_norm(rec["body"]))
                for ri, rec in enumerate(g.U)
            )
        ):
            return R_SUBST
    return None


def protected_target_ask(
    command: str, cwd: str | None, sets: Sets, *, cwd_trusted: bool = True
) -> str | None:
    """The protected-target verdict for one reading of a Bash command: an ask reason (without PT_PREFIX), or None.
    It never allows; any exception asks (R-FAIL)."""
    try:
        return _pt_ask(command, cwd, sets, cwd_trusted)
    except Exception as e:  # noqa: BLE001 - an internal error asks, never allows
        return R_FAIL(e)


def message_for(reason: str) -> str:
    if reason == _lib.CODE_QUALIFIER_TEXT:
        return (f"{HOOK_NAME}: {reason}. The code in a glob qualifier list runs in the current shell and the gate cannot "
                "read it, so it cannot tell whether this command is an outward action. Approve only if you know what "
                "the qualifier runs; otherwise quote the glob or put the git or gh step in a Bash call of its own.")
    return (f"{HOOK_NAME}: {reason}. This is an outward / irreversible action; the operator approves "
            "each one (CLAUDE.md section 4). Approve only if this exact action was requested.")


def main() -> int:
    if _lib.disabled():
        return 0
    try:
        ev = _lib.read_event()
        if _lib.tool_name(ev) != "Bash":
            return 0
        command = _lib.bash_command(ev)
        in_sub = bool(isinstance(ev.get("agent_id"), str) and ev.get("agent_id"))
        reason = find_outward(command, pt_cwd(ev),
                              cwd_trusted=SUBAGENT_CWD_TRUSTED if in_sub else EVENT_CWD_FOLLOWS_CD)
        # CSA_NO_OUTWARD_ASK suppresses every gate-7 ask but a protected-target one (CAR-22)
        if reason and os.environ.get("CSA_NO_OUTWARD_ASK") == "1" and not is_protected_target_reason(reason):
            return 0
        if reason:
            _lib.log(HOOK_NAME, "ask", reason=reason, command=command[:500])
            _lib.emit_pretooluse_ask(message_for(reason))
    except Exception:
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
