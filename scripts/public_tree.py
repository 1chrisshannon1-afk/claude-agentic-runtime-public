#!/usr/bin/env python3
"""public_tree: generate the public runtime repo's whole tree from this private repo, check the two for divergence,
and scan a tree for what must never be published (CAR-6, plan revision 3: WP1 and WP4).

  public_tree.py build --rev REV --out DIR    compose the complete public tree at REV into DIR (an empty folder)
  public_tree.py check REV PUBLIC             compare a public clone (its HEAD) or a built folder with REV
  public_tree.py apply --rev REV CLONE        write this tool's half of the tree into a public clone, commit locally
  public_tree.py scan PUBLIC [--rev REV]      refuse on any never-publish pattern in a clone (its HEAD) or a folder

  Every command takes --repo PATH (the private repo; default: the checkout holding this script) and --target NAME
  (the config target to build for; default: public). Exit 0 ok, 1 refused or drift, 2 usage.

Two owners, one clone. `runtime-mirror sync` (live/bin/runtime-mirror) owns live/**, lane-additions/** and its two
DOCS pages, built from the private repo at the install record's sha. This tool owns every other path and never writes
one the sync owns. `build` composes both halves at one revision: this tool's half, and the sync's half from
runtime-mirror's own build() (loaded from this checkout by path, never from ~/.claude/bin), run against a scratch
~/.claude holding an install record at that revision. So every receipt runs on the complete public tree.

This tool's half is every path `git ls-files` holds at REV, minus the sync-owned paths and minus what
docs/runtime-mirror/private-by-rule.json lists (each entry a path or glob with a reason). The list is parsed and matched
by runtime-mirror's private_list and listed, the same two functions its build() uses to leave listed live/ files out of
the sync's half, so both halves read the list the same way. Each path and its content is
scrubbed by runtime-mirror's rule chain, in its order: the machine-local config's replacements, then
docs/runtime-mirror/scrub.json's. scrub.json's `keep` is a list of exact [path, line] pairs, each refused unless its
path is a published .md page that the sync does not own and the scrub does not rename, and unless the line, with
every allowed token masked, scrubs to itself and has no scan hit. There are exactly three allowed-token kinds, held
here: the public repository's URL prefix (only the prefix: the rest of the URL is scrubbed and scanned like any
text), the owner's profile link, and the author credit literals (D-167). On a kept line only those tokens are masked
from the replacements, and a scan hit is exempt only when it lies wholly inside one of them, never the whole line.
Python must compile and JSON parse after scrubbing; a binary or non-UTF-8 file, a symlink, or two paths that scrub to
one name is refused.

The scan (`scan`, and the last step of `build`) refuses any hit of: the machine-local config's `forbidden` patterns,
runtime-mirror's SECRETS, the committed structural patterns in docs/runtime-mirror/scan.json, and the literal account
emails and Chrome profile folders in the private docs/accounts-and-sessions/live-accounts.md (one fenced json block,
{"accounts": [{"email": ..., "profile_folder": ...}]}; missing, blockless or unparsable fails closed). A hit on a line
scan.json's `allow` names exactly (path, line) is not a hit. Findings name the file, line and pattern, never the text.

The package-text guard (runtime-mirror's package_text_hits) runs over the whole composed tree in compose(), so build,
check and apply refuse, and in `scan`: a file sharing 4 consecutive non-blank lines of at least 200 characters with a
package file (docs/lane-control-plane/package-files.json at REV) is refused, naming file, line and package path. The
package files are read from the real ~/.claude and ~/.codex (RUNTIME_MIRROR_CLAUDE and RUNTIME_MIRROR_CODEX), read
before the scratch ~/.claude is made; every command prints how many it compared, and refuses when that is 0.

`check` on a clone of the public repository fails when no install record exists or its sha is not REV (the
sync-owned half can only match the revision installed); on a plain built folder (`build`'s output, not a clone) the
install record is not checked, since that folder's sync-owned half was written by the same build. Either way it
fails on each of: (a) a tracked private path that is neither published nor listed, (b) a shared path whose
scrubbed content or mode differs, (c) a public path with no private source. Output is grouped by cause.

`apply` takes runtime-mirror's lock (refusing while it is held), requires the clone on its target branch and clean,
writes this tool's half, `git rm`s the stale paths it owns, commits locally as the public repository's owner at
GitHub's noreply address (commit_identity(), never the ambient git identity) and never pushes; on any failure it puts
back every path it touched. The sync-owned half reaches the clone through `runtime-mirror sync`, as it does today.

Environment: RUNTIME_MIRROR_CONFIG, RUNTIME_MIRROR_CLAUDE, RUNTIME_MIRROR_STATE and RUNTIME_MIRROR_CODEX override the
config, the ~/.claude holding the install record and the package files, the mirror's state folder (its lock), and the
~/.codex holding the package's Codex files, exactly as they do for runtime-mirror.
"""

import argparse
import importlib.machinery
import importlib.util
import itertools
import json
import os
import py_compile
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.realpath(__file__))
REPO = os.path.dirname(HERE)
MIRROR_BIN = os.path.join(REPO, "live", "bin", "runtime-mirror")
LIST = "docs/runtime-mirror/private-by-rule.json"
PACKAGE_FILES = "docs/lane-control-plane/package-files.json"
SCAN = "docs/runtime-mirror/scan.json"
SCRUB = "docs/runtime-mirror/scrub.json"
ACCOUNTS = "docs/accounts-and-sessions/live-accounts.md"
# The three allowed-token kinds a `keep` line may carry (CAR-6 plan revision 6, Amendment A). This file is itself
# published, and the scrub rewrites the owner handle and the author's name, so the literals are built by
# concatenation: the public copy then holds them unchanged and runs the same keep validation
# (test_the_published_copy_runs_the_same_keep_validation). Tests monkeypatch OWNER and CREDITS.
OWNER = "1chri" + "sshan" + "non1-afk"
PUBLIC_SLUG = "claude-agentic-runtime-public"
CREDITS = (
    # The one credit for the lane system (CAR-119, 2026-11-20), on one line of README.md and of
    # docs/lane-control-plane/README.md, each with its keep pair in scrub.json.
    "Chr"
    + "is Sh"
    + "annon"
    + " and Jim Shannon developed the lane system in parallel; most of the package's code base is Jim Shannon's,"
    + " though not all of its ideas are his.",
    "*"
    + "Chr"
    + "is Sh"
    + "annon"
    + ", September 2026. Updated October 2026.*",  # the docs/POSTMORTEM.md:3 byline
)
SYNC_PREFIXES = ("live/", "lane-additions/")
MIRROR_ENV = (
    "RUNTIME_MIRROR_CLAUDE",
    "RUNTIME_MIRROR_CONFIG",
    "RUNTIME_MIRROR_STATE",
    "RUNTIME_MIRROR_CODEX",
)
_LOADS = itertools.count()


class Refused(Exception):
    def __init__(self, lines):
        self.lines = [lines] if isinstance(lines, str) else list(lines)
        super().__init__("\n".join(self.lines))


# ------------------------------------------------------------------------------------------------- environment
def env_paths():
    """(claude, config, state) as runtime-mirror resolves them."""
    claude = os.environ.get("RUNTIME_MIRROR_CLAUDE") or os.path.join(
        os.path.expanduser("~"), ".claude"
    )
    config = os.environ.get("RUNTIME_MIRROR_CONFIG") or os.path.join(
        claude, "runtime-mirror", "config.json"
    )
    state = os.environ.get("RUNTIME_MIRROR_STATE") or os.path.join(
        claude, "state", "runtime-mirror"
    )
    return claude, config, state


def package_roots():
    """(claude, codex): the real folders the package-text guard reads package files from, as runtime-mirror resolves
    them. Read before any scratch ~/.claude exists, and passed on explicitly (CAR-6 fix PR 1, plan revision 3, NB1)."""
    home = os.path.expanduser("~")
    return (
        os.environ.get("RUNTIME_MIRROR_CLAUDE") or os.path.join(home, ".claude"),
        os.environ.get("RUNTIME_MIRROR_CODEX") or os.path.join(home, ".codex"),
    )


_RULES_MIRROR = []


def rules_mirror():
    """This checkout's runtime-mirror, loaded once, for its pure helpers (private_list, listed). Loaded on first use,
    not at import, so a copy of this file outside the checkout can point MIRROR_BIN at the mirror first."""
    if not _RULES_MIRROR:
        _RULES_MIRROR.append(load_mirror(*env_paths()))
    return _RULES_MIRROR[0]


def load_mirror(claude, config, state, path=None):
    """A fresh copy of runtime-mirror, its module constants bound to these three folders. The environment is put back
    at once: the mirror reads it only at import."""
    saved = {k: os.environ.get(k) for k in MIRROR_ENV}
    os.environ.update(
        RUNTIME_MIRROR_CLAUDE=claude, RUNTIME_MIRROR_CONFIG=config, RUNTIME_MIRROR_STATE=state
    )
    try:
        name = "runtime_mirror_for_public_tree_%d" % next(_LOADS)
        loader = importlib.machinery.SourceFileLoader(name, path or MIRROR_BIN)
        spec = importlib.util.spec_from_loader(name, loader)
        mod = importlib.util.module_from_spec(spec)
        loader.exec_module(mod)
        return mod
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def load_config(config):
    try:
        with open(config) as f:
            return json.load(f)
    except (OSError, ValueError) as e:
        raise Refused("cannot read the mirror config %s (%s)" % (config, e.__class__.__name__))


def install_sha(claude):
    try:
        with open(os.path.join(claude, "state", "runtime-install", "installed.json")) as f:
            return json.load(f).get("sha")
    except (OSError, ValueError):
        return None


# ---------------------------------------------------------------------------------------------------------- git
def git(repo, *args, binary=False, check=True, data=None, env=None):
    p = subprocess.run(
        ["git", "-C", repo] + list(args), capture_output=True, input=data, text=not binary, env=env
    )
    if check and p.returncode != 0:
        err = p.stderr.decode("utf-8", "replace") if binary else p.stderr
        raise Refused("git %s failed: %s" % (" ".join(args[:2]), (err or "").strip()[:300]))
    return p.stdout


def resolve(repo, rev):
    return git(repo, "rev-parse", "--verify", "-q", rev + "^{commit}").strip()


def is_clone(path):
    return os.path.exists(os.path.join(path, ".git"))


def read_commit(repo, rev):
    """{path: (bytes, mode)} for every tracked path at rev. mode is 0o644, 0o755, or 0o120000 for a symlink."""
    entries = []
    for rec in git(repo, "ls-tree", "-r", "-z", "--full-tree", rev).split("\0"):
        if not rec:
            continue
        meta, path = rec.split("\t", 1)
        mode, kind, sha = meta.split()
        if kind != "blob":
            raise Refused(
                "%s: a %s (submodule) at %s; the public tree holds files only"
                % (path, kind, rev[:12])
            )
        entries.append((path, int(mode, 8), sha))
    out = {}
    if not entries:
        return out
    stream = git(
        repo,
        "cat-file",
        "--batch",
        binary=True,
        data="".join(s + "\n" for _p, _m, s in entries).encode(),
    )
    pos = 0
    for path, mode, _sha in entries:
        nl = stream.index(b"\n", pos)
        size = int(stream[pos:nl].split()[2])
        out[path] = (
            stream[nl + 1 : nl + 1 + size],
            0o120000 if mode == 0o120000 else (mode & 0o777),
        )
        pos = nl + 1 + size + 1
    return out


def read_public(public):
    """{path: (bytes, mode)}: a clone's HEAD, or every file under a folder (no .git)."""
    if is_clone(public):
        if not git(public, "rev-parse", "-q", "--verify", "HEAD", check=False).strip():
            return {}
        return read_commit(public, "HEAD")
    out = {}
    for root, dirs, names in os.walk(public):
        dirs[:] = [d for d in dirs if d != ".git"]
        for n in names:
            full = os.path.join(root, n)
            rel = os.path.relpath(full, public).replace(os.sep, "/")
            if os.path.islink(full):
                out[rel] = (os.readlink(full).encode(), 0o120000)
                continue
            with open(full, "rb") as f:
                out[rel] = (f.read(), 0o755 if os.stat(full).st_mode & 0o100 else 0o644)
    return out


# -------------------------------------------------------------------------------------------------------- rules
def sync_owned(path, docs):
    return path.startswith(SYNC_PREFIXES) or path in docs


def json_at(files, rel, required=True):
    if rel not in files:
        if required:
            raise Refused("%s is missing" % rel)
        return None
    try:
        return json.loads(files[rel][0].decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as e:
        raise Refused("%s is not valid JSON (%s)" % (rel, e))


def private_list(files):
    """[(pattern, reason)] from the private-by-rule list at a revision: runtime-mirror's private_list, the one parser
    (every entry carries a reason; an empty list is refused)."""
    mirror = rules_mirror()
    data = json_at(files, LIST)
    try:
        return mirror.private_list(data)
    except mirror.Blocked as e:
        raise Refused(str(e).splitlines())


def listed(path, entries):
    """runtime-mirror's listed, the one matcher: an exact path, a folder ending in /, or an fnmatchcase glob."""
    return rules_mirror().listed(path, entries)


def guard(mirror, files, roots, replacements, priv):
    """(problems, notes) of runtime-mirror's package-text guard over {path: bytes}, the package list read at the
    revision priv holds. The count note is always among the notes; 0 compared is a problem."""
    package = json_at(priv, PACKAGE_FILES)
    try:
        return mirror.package_text_hits(files, roots[0], roots[1], replacements, package)
    except mirror.Blocked as e:
        return str(e).splitlines(), []


def allowed_tokens():
    """[(kind, regex)]: the only spans a kept line may carry that the scrub or the scan would otherwise act on. The URL
    kind is the prefix alone, pinned to the public slug, so a tail (/issues/<ticket id>, ?q=<email>) is still scrubbed
    and scanned, and a private-repo URL never matches."""
    owner = re.escape(OWNER)
    out = [
        (
            "the public repository's URL prefix",
            r"https://github\.com/%s/%s(?![\w.-])" % (owner, re.escape(PUBLIC_SLUG)),
        ),
        ("the owner's profile link", r"\[@%s\]\(https://github\.com/%s\)" % (owner, owner)),
    ]
    if CREDITS:
        out.append(("the author credit", "|".join(re.escape(c) for c in CREDITS)))
    return out


def allowed_spans(line):
    """[(start, end)] of every allowed token in a line, non-overlapping, left to right."""
    rx = "|".join("(?:%s)" % r for _kind, r in allowed_tokens())
    return [m.span() for m in re.finditer(rx, line) if m.end() > m.start()]


def mask_line(line, tag):
    """The line with each allowed token replaced by a sentinel, and {sentinel: token} to put them back."""
    out, tokens, pos = [], {}, 0
    for k, (a, b) in enumerate(allowed_spans(line)):
        sentinel = "\x00KEEP%s.%d\x00" % (tag, k)
        tokens[sentinel] = line[a:b]
        out.append(line[pos:a] + sentinel)
        pos = b
    out.append(line[pos:])
    return "".join(out), tokens


def keep_rules(scrub_json, docs, files, entries, replacements, patterns):
    """{path: {exact line}} from scrub.json `keep`. A pair is refused unless its path is a published .md page that
    the sync does not own and the scrub does not rename (keep is keyed by private path, the scan by public path), and
    unless the line, its allowed tokens masked, scrubs to itself and has no scan hit. Refusals never quote the line."""
    out, bad = {}, []
    for n, e in enumerate(scrub_json.get("keep", []), 1):
        if not (isinstance(e, list) and len(e) == 2 and all(isinstance(x, str) and x for x in e)):
            bad.append("%s: keep entry %d must be [path, exact line]" % (SCRUB, n))
            continue
        path, line = e
        why = None
        if sync_owned(path, docs):
            why = "names %s, which runtime-mirror sync owns" % path
        elif not path.endswith(".md"):
            why = "names %s, which is not a .md page" % path
        elif path not in files or listed(path, entries):
            why = "names %s, which is not published" % path
        elif _scrub(path, replacements) != path:
            why = "names %s, which the scrub renames" % path
        elif "\n" in line:
            why = "(%s) holds more than one line" % path
        else:
            masked, _tokens = mask_line(line, n)
            hits = sorted({name for name, pat in patterns if re.search(pat, masked)})
            if _scrub(masked, replacements) != masked:
                why = "(%s): the line does not scrub to itself outside its allowed tokens" % path
            elif hits:
                why = "(%s): the line carries %s outside its allowed tokens" % (
                    path,
                    ", ".join(hits),
                )
        if why:
            bad.append("%s: keep entry %d %s" % (SCRUB, n, why))
        else:
            out.setdefault(path, set()).add(line)
    if bad:
        raise Refused(bad)
    return out


def scrub_text(text, replacements, kept, path="a file"):
    """The mirror's replacements, in order. On each kept line only its allowed tokens are masked first and put back
    after; the line must come out exactly as it went in, or the file is refused."""
    if not kept:
        return _scrub(text, replacements)
    lines, masked, kept_at = text.split("\n"), {}, {}
    for i, line in enumerate(lines):
        if line in kept:
            lines[i], tokens = mask_line(line, i)
            masked.update(tokens)
            kept_at[i] = line
    out = _scrub("\n".join(lines), replacements)
    for token, original in masked.items():
        if out.count(token) != 1:
            raise Refused("%s: a scrub rule altered a kept line's mask" % path)
        out = out.replace(token, original)
    got = out.split("\n")
    for i, line in kept_at.items():
        if i >= len(got) or got[i] != line:
            raise Refused("%s:%d: a scrub rule altered a kept line" % (path, i + 1))
    return out


def _scrub(text, replacements):
    for pat, rep in replacements:
        text = re.sub(pat, rep, text)
    return text


def account_literals(text):
    """[(name, literal)] from live-accounts.md's one fenced json block. Fails closed."""
    if text is None:
        raise Refused("%s is missing: the scan cannot check for live account values" % ACCOUNTS)
    blocks = re.findall(r"^```json[ \t]*\n(.*?)^```[ \t]*$", text, re.S | re.M)
    if len(blocks) != 1:
        raise Refused(
            "%s must hold exactly one fenced json block (found %d)" % (ACCOUNTS, len(blocks))
        )
    try:
        data = json.loads(blocks[0])
        accounts = data["accounts"]
        if not isinstance(accounts, list):
            raise TypeError
        out = []
        for a in accounts:
            for key, name in (
                ("email", "a live account email"),
                ("profile_folder", "a live Chrome profile folder"),
            ):
                v = a[key]
                if not isinstance(v, str) or not v.strip():
                    raise TypeError
                out.append((name, v))
        return out
    except (ValueError, KeyError, TypeError):
        raise Refused(
            '%s\'s json block does not parse as {"accounts": [{"email", "profile_folder"}]}'
            % ACCOUNTS
        )


def scan_rules(files, cfg, mirror):
    """(patterns [(name, regex)], allow {path: {exact line}}) for a scan, read from the private files at a revision."""
    scan = json_at(files, SCAN)
    patterns = [(n, p) for n, p in mirror.SECRETS]
    patterns += [(p[0], p[1]) for p in cfg.get("forbidden", [])]
    patterns += [(p[0], p[1]) for p in scan.get("patterns", [])]
    acct = files.get(ACCOUNTS)
    patterns += [
        (n, re.escape(v))
        for n, v in account_literals(acct[0].decode("utf-8", "replace") if acct else None)
    ]
    allow = {}
    for e in scan.get("allow", []):
        if not (
            isinstance(e, list) and len(e) == 3 and all(isinstance(x, str) and x.strip() for x in e)
        ):
            raise Refused("%s: every allow entry is [path, exact line, reason]" % SCAN)
        allow.setdefault(e[0], set()).add(e[1])
    for name, pat in patterns:
        try:
            re.compile(pat)
        except re.error:
            raise Refused("scan pattern %r does not compile" % name)
    return patterns, allow


def scan_files(files, patterns, allow, keep):
    """file:line: pattern for every hit. A hit on a line scan.json's `allow` names exactly is not a hit; on a line
    `keep` names, only a hit lying wholly inside one of its allowed tokens is exempt. Paths are scanned as well."""
    out = []
    for rel in sorted(files):
        data, _mode = files[rel]
        text = data.decode("utf-8", "replace")
        lines = text.split("\n")
        allowed = allow.get(rel, set())
        kept = keep.get(rel, set())
        spans, start = [], 0  # absolute (start, end) of every allowed token on a kept line
        for line in lines:
            if line in kept:
                spans += [(start + a, start + b) for a, b in allowed_spans(line)]
            start += len(line) + 1
        for name, pat in patterns:
            if re.search(pat, rel):
                out.append("%s (its path): %s" % (rel, name))
            for m in re.finditer(pat, text, re.M):
                n = text.count("\n", 0, m.start())
                if lines[n] in allowed and m.end() <= len("\n".join(lines[: n + 1])):
                    continue
                if any(a <= m.start() and m.end() <= b for a, b in spans):
                    continue
                out.append("%s:%d: %s" % (rel, n + 1, name))
    return out


# ------------------------------------------------------------------------------------------------------ compose
class Tree:
    def __init__(self):
        self.files = {}  # public path -> (bytes, mode)
        self.dest = {}  # private path -> public path (published) ; listed paths are absent
        self.listed = set()  # private paths on the private-by-rule list
        self.keep = {}
        self.docs = ()
        self.notes = []  # runtime-mirror build()'s notes, then the whole-tree guard's


def scratch_claude(repo, rev):
    """A throwaway ~/.claude for runtime-mirror's build(): the CAR checkout is repo, the install record is rev."""
    d = tempfile.mkdtemp(prefix="public-tree-claude-")
    os.makedirs(os.path.join(d, "lanes", "repos"))
    os.makedirs(os.path.join(d, "state", "runtime-install"))
    with open(os.path.join(d, "lanes", "repos", "CAR.json"), "w") as f:
        json.dump({"checkout": os.path.realpath(repo)}, f)
    with open(os.path.join(d, "state", "runtime-install", "installed.json"), "w") as f:
        json.dump({"sha": rev, "attempt": "public-tree", "files": {}}, f)
    return d


def compose(repo, rev, cfg, target_name="public", config_path=None, roots=None):
    """The complete public tree at rev, scrubbed and scanned. Raises Refused naming every problem (fail closed). roots
    is (claude, codex) for the package-text guard: by default the real ones (package_roots()), read before the scratch
    ~/.claude is made, and handed to runtime-mirror's build() too, which never reads them from its own CLAUDE."""
    roots = roots or package_roots()
    target = cfg.get("targets", {}).get(target_name)
    if not target:
        raise Refused("the mirror config has no target %r" % target_name)
    if not target.get("scrub"):
        raise Refused(
            "target %r is not a scrubbed target; the public tree is always scrubbed" % target_name
        )
    sha = resolve(repo, rev)
    priv = read_commit(repo, sha)
    claude = scratch_claude(repo, sha)
    try:
        mirror = load_mirror(
            claude,
            config_path or os.path.join(claude, "config.json"),
            os.path.join(claude, "state"),
        )
        tree = Tree()
        tree.docs = tuple(mirror.DOCS)
        scrub_json = json_at(priv, SCRUB)
        replacements = [tuple(r) for r in cfg.get("replacements", [])]
        replacements += [tuple(r) for r in scrub_json.get("replacements", [])]
        entries = private_list(priv)
        patterns, allow = scan_rules(priv, cfg, mirror)
        tree.keep = keep_rules(scrub_json, tree.docs, priv, entries, replacements, patterns)
        problems = []
        # the sync's half, by runtime-mirror's own build()
        try:
            sync_files, sync_modes, notes = mirror.build(
                cfg, target_name, target, record={"sha": sha}, package_roots=roots
            )
        except mirror.Blocked as e:
            raise Refused(["runtime-mirror build: " + line for line in str(e).splitlines()])
        tree.notes += ["runtime-mirror build: " + n for n in notes]
        for dest, data in sync_files.items():
            tree.files[dest] = (data, sync_modes[dest])
        for path in sorted(priv):
            if listed(path, entries):
                tree.listed.add(path)
                continue
            if sync_owned(path, tree.docs):
                # F1 (CAR-6 fix PR 4): the one destination function, so this membership check and build()'s
                # destination are the same path, refused the same way.
                dest, bad = mirror.scrub_path(path, replacements)
                if bad:
                    problems.append(bad)
                elif dest in sync_files:
                    tree.dest[path] = dest
                else:
                    problems.append(
                        "%s: not published by runtime-mirror sync and not on %s" % (path, LIST)
                    )
                continue
            data, mode = priv[path]
            # F1: refused before anything is written
            dest, bad = mirror.scrub_path(path, replacements)
            if bad:
                problems.append(bad)
                continue
            if mode == 0o120000:
                problems.append("%s: a symlink; list it private or replace it with a file" % path)
                continue
            try:
                text = data.decode("utf-8")
            except UnicodeDecodeError:
                problems.append("%s: not UTF-8 text; list it private or remove it" % path)
                continue
            if "\x00" in text:
                problems.append("%s: binary content; list it private or remove it" % path)
                continue
            if sync_owned(dest, tree.docs):
                problems.append("%s: scrubs to %s, a path runtime-mirror sync owns" % (path, dest))
                continue
            if dest in tree.files or any(
                _canon(dest) == _canon(d) for d in tree.files if d.lower() == dest.lower()
            ):
                problems.append("%s: two files scrub to the same path %s" % (path, dest))
                continue
            text = scrub_text(text, replacements, tree.keep.get(path, set()), path)
            problems += compile_problems(dest, text, mode)
            tree.files[dest] = (text.encode("utf-8"), mode)
            tree.dest[path] = dest
        problems += scan_files(tree.files, patterns, allow, tree.keep)
        # the package-text guard, once over the whole composed tree: this tool's half and the sync's together
        hits, notes = guard(
            mirror, {d: data for d, (data, _m) in tree.files.items()}, roots, replacements, priv
        )
        problems += hits
        tree.notes += notes
        if problems:
            raise Refused(problems)
        return tree
    finally:
        shutil.rmtree(claude, ignore_errors=True)


def _canon(p):
    import unicodedata

    return unicodedata.normalize("NFC", unicodedata.normalize("NFC", p).casefold())


def compile_problems(dest, text, mode):
    if dest.endswith(".py") or (mode & 0o111 and text.startswith("#!/usr/bin/env python")):
        fd, tmp = tempfile.mkstemp(suffix=".py")
        with os.fdopen(fd, "w") as tf:
            tf.write(text)
        try:
            py_compile.compile(tmp, cfile=tmp + "c", doraise=True)
        except py_compile.PyCompileError as err:
            return [
                "%s: does not compile after scrubbing (%s)"
                % (dest, str(err).splitlines()[-1][:120])
            ]
        finally:
            for p in (tmp, tmp + "c"):
                if os.path.exists(p):
                    os.unlink(p)
    elif dest.endswith(".json"):
        try:
            json.loads(text)
        except ValueError:
            return ["%s: not valid JSON after scrubbing" % dest]
    return []


def inside(root, rel):
    """runtime-mirror's inside(), the one containment check (CAR-6 fix PR 4, F1): os.path.join(root, rel), refused
    unless its real path, every symlink resolved, lies strictly under root's real path."""
    mirror = rules_mirror()
    try:
        return mirror.inside(root, rel)
    except mirror.Blocked as e:
        raise Refused(str(e))


def write_tree(files, out):
    for rel, (data, mode) in sorted(files.items()):
        dest = inside(out, rel)
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with open(dest, "wb") as f:
            f.write(data)
        os.chmod(dest, mode)


# ----------------------------------------------------------------------------------------------------- commands
def cmd_build(args, cfg, config):
    if os.path.exists(args.out) and os.listdir(args.out):
        raise Refused("%s is not empty; build writes only into an empty folder" % args.out)
    tree = compose(args.repo, args.rev, cfg, args.target, config)
    for n in tree.notes:
        print(n)
    os.makedirs(args.out, exist_ok=True)
    write_tree(tree.files, args.out)
    print(
        "built %d files at %s into %s (%d listed private)"
        % (len(tree.files), resolve(args.repo, args.rev)[:12], args.out, len(tree.listed))
    )
    return 0


def divergence(tree, public_files):
    """{cause: [lines]} between a composed tree and a public tree."""
    causes = {"unpublished": [], "content": [], "mode": [], "stale": []}
    for path, dest in sorted(tree.dest.items()):
        if dest not in public_files:
            causes["unpublished"].append(
                "%s (published as %s)" % (path, dest) if dest != path else path
            )
    for dest, (data, mode) in sorted(tree.files.items()):
        if dest not in public_files:
            continue
        pdata, pmode = public_files[dest]
        if pdata != data:
            causes["content"].append(dest)
        elif pmode != mode:
            causes["mode"].append("%s (%03o, want %03o)" % (dest, pmode & 0o777, mode & 0o777))
    causes["stale"] = sorted(p for p in public_files if p not in tree.files)
    return causes


CAUSE_TITLES = {
    "unpublished": "(a) tracked private path neither published nor listed",
    "content": "(b) scrubbed private content differs",
    "mode": "(b) file mode differs",
    "stale": "(c) public path with no private source",
}


def cmd_check(args, cfg, config):
    claude, _config, _state = env_paths()
    sha = resolve(args.repo, args.rev)
    installed = install_sha(claude)
    failures = 0
    clone = is_clone(args.public)
    if not clone:
        # A folder `build` wrote holds both halves composed from REV itself, so comparing it with REV is
        # self-consistent and no install can make it differ. The install record matters only for a clone, whose
        # sync-owned half runtime-mirror sync writes from the installed revision (CAR-68 step 8).
        print("precondition: install record not checked (built folder); checking %s" % sha[:12])
    else:
        print(
            "precondition: the sync-owned half can match only the revision installed; installed %s, checking %s"
            % ((installed or "none")[:12], sha[:12])
        )
    if clone and not installed:
        print(
            "sync-owned half: FAIL no install record (runtime-install has not run on this machine)"
        )
        failures += 1
    elif clone and installed != sha:
        print(
            "sync-owned half: FAIL the installed sha %s is not %s; runtime-mirror sync publishes the installed one"
            % (installed[:12], sha[:12])
        )
        failures += 1
    tree = compose(args.repo, sha, cfg, args.target, config)
    for n in tree.notes:
        print(n)
    causes = divergence(tree, read_public(args.public))
    for cause, lines in causes.items():
        if not lines:
            continue
        failures += 1
        own = [x for x in lines if not sync_owned(x.split(" ")[0], tree.docs)]
        print(
            "%s: %d (%d sync-owned, %d public_tree's)"
            % (CAUSE_TITLES[cause], len(lines), len(lines) - len(own), len(own))
        )
        for x in lines:
            print("  " + x)
    if failures:
        print("check: FAIL")
        return 1
    print(
        "check: ok, %d public files match %s (%d listed private)"
        % (len(tree.files), sha[:12], len(tree.listed))
    )
    return 0


def cmd_scan(args, cfg, config):
    roots = package_roots()  # the real ones, before the scratch ~/.claude exists
    sha = resolve(args.repo, args.rev)
    priv = read_commit(args.repo, sha)
    claude = scratch_claude(args.repo, sha)
    try:
        mirror = load_mirror(claude, config, os.path.join(claude, "state"))
        patterns, allow = scan_rules(priv, cfg, mirror)
        scrub_json = json_at(priv, SCRUB)
        replacements = [tuple(r) for r in cfg.get("replacements", [])]
        replacements += [tuple(r) for r in scrub_json.get("replacements", [])]
        keep = keep_rules(
            scrub_json, tuple(mirror.DOCS), priv, private_list(priv), replacements, patterns
        )
    finally:
        shutil.rmtree(claude, ignore_errors=True)
    files = read_public(args.public)
    hits = scan_files(files, patterns, allow, keep)
    package_hits, notes = guard(
        mirror, {rel: data for rel, (data, _m) in files.items()}, roots, replacements, priv
    )
    hits += package_hits
    for n in notes:
        print(n)
    for h in hits:
        print(h)
    if hits:
        print(
            "scan: REFUSED, %d hit(s) in %d file(s)"
            % (len(hits), len({h.split(":")[0] for h in hits}))
        )
        return 1
    print("scan: ok, %d files, %d patterns" % (len(files), len(patterns)))
    return 0


def cmd_apply(args, cfg, config):
    claude, _config, state = env_paths()
    mirror = load_mirror(claude, config, state)
    target = cfg.get("targets", {}).get(args.target) or {}
    lock = mirror.lock()
    if lock is None:
        raise Refused(
            "runtime-mirror's lock (%s) is held by a running sync; try again when it finishes"
            % os.path.join(state, "lock")
        )
    try:
        clone = args.clone
        if not is_clone(clone):
            raise Refused("%s is not a git clone" % clone)
        branch = git(clone, "rev-parse", "--abbrev-ref", "HEAD").strip()
        want = target.get("branch", "main")
        if branch != want:
            raise Refused("%s is on branch %s, not %s" % (clone, branch, want))
        if git(clone, "status", "--porcelain", "--untracked-files=all").strip():
            raise Refused(
                "%s has uncommitted changes; apply never writes over work in progress" % clone
            )
        tree = compose(args.repo, args.rev, cfg, args.target, config)
        for n in tree.notes:
            print(n)
        own = {d: v for d, v in tree.files.items() if not sync_owned(d, tree.docs)}
        tracked = [p for p in git(clone, "ls-files", "-z").split("\0") if p]
        mine = [p for p in tracked if not sync_owned(p, tree.docs)]
        by_canon = {_canon(d): d for d in own}
        renames = [p for p in mine if _canon(p) in by_canon and by_canon[_canon(p)] != p]
        if renames:
            raise Refused(
                [
                    "%s -> %s: a case- or form-only rename; rename it by hand with git mv, then apply again"
                    % (p, by_canon[_canon(p)])
                    for p in renames
                ]
            )
        stale = sorted(p for p in mine if p not in own)
        changed = []
        for rel, (data, mode) in sorted(own.items()):
            # F1: before the read, so a link in the clone is never read through
            full = inside(clone, rel)
            try:
                same = (
                    not os.path.islink(full)
                    and open(full, "rb").read() == data
                    and (0o755 if os.stat(full).st_mode & 0o100 else 0o644) == mode
                )
            except OSError:
                same = False
            if not same:
                changed.append(rel)
        if not changed and not stale:
            print(
                "apply: nothing to do; %s already holds public_tree's half at %s"
                % (clone, tree_sha(args))
            )
            return 0
        created = [rel for rel in changed if rel not in tracked]
        try:
            write_tree({rel: own[rel] for rel in changed}, clone)
            if stale:
                git(clone, "rm", "-q", "--", *stale)
            if changed:
                git(clone, "add", "--", *changed)
            msg = (
                "public-tree: the private repo at %s (%d written, %d removed)\n\nWritten by scripts/public_tree.py "
                "apply; runtime-mirror sync owns live/ and its pages.\n"
                % (tree_sha(args), len(changed), len(stale))
            )
            name, email = commit_identity()
            env = dict(
                os.environ,
                GIT_AUTHOR_NAME=name,
                GIT_AUTHOR_EMAIL=email,
                GIT_COMMITTER_NAME=name,
                GIT_COMMITTER_EMAIL=email,
            )
            git(
                clone,
                "-c",
                "user.name=" + name,
                "-c",
                "user.email=" + email,
                "commit",
                "-q",
                "-m",
                msg,
                env=env,
            )
        except BaseException:
            back = [rel for rel in changed if rel not in created] + stale
            if back:
                git(clone, "reset", "-q", "--", *back, check=False)
                git(clone, "checkout", "--", *back, check=False)
            for rel in created:
                git(clone, "rm", "-q", "--cached", "--ignore-unmatch", "--", rel, check=False)
                try:
                    # F1: a rollback never removes a file outside the clone
                    os.unlink(inside(clone, rel))
                except (OSError, Refused):
                    pass
            raise
        print(
            "apply: committed %s in %s (%d written, %d removed); not pushed"
            % (git(clone, "rev-parse", "--short", "HEAD").strip(), clone, len(changed), len(stale))
        )
        return 0
    finally:
        try:
            os.unlink(lock)
        except OSError:
            pass


OWNER_ID = "253916934"  # the owner account's numeric GitHub id (`gh api users/<OWNER> --jq .id`, read 2026-11-02)


def commit_identity():
    """(name, email) every `apply` commit is made as: the public repository's owner and GitHub's noreply address for
    that account, `<id>+<handle>@users.noreply.github.com`, the form GitHub gives accounts made after 2017-07-18 (this
    one was made in 2026); the id keeps the commits linked to the account if the handle is ever renamed. Never the
    ambient identity: the clone's or the user's git config, or a GIT_AUTHOR_*/GIT_COMMITTER_* variable, may hold a
    private address, and a commit's author and committer are published with it. Built from OWNER by concatenation,
    so the scrub leaves it unchanged in the published copy of this file."""
    return OWNER, OWNER_ID + "+" + OWNER + "@" + "users.noreply." + "github.com"


def tree_sha(args):
    return resolve(args.repo, args.rev)[:12]


def main(argv=None):
    ap = argparse.ArgumentParser(prog="public_tree.py", description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--repo", default=REPO, help="the private repo (default: this checkout)")
    common.add_argument(
        "--target", default="public", help="the mirror config target (default: public)"
    )
    b = sub.add_parser(
        "build", parents=[common], help="compose the complete public tree into an empty folder"
    )
    b.add_argument("--rev", required=True)
    b.add_argument("--out", required=True)
    c = sub.add_parser(
        "check", parents=[common], help="compare a public clone or folder with a revision"
    )
    c.add_argument("rev")
    c.add_argument("public")
    a = sub.add_parser(
        "apply",
        parents=[common],
        help="write public_tree's half into a public clone; commit locally",
    )
    a.add_argument("--rev", required=True)
    a.add_argument("clone")
    s = sub.add_parser(
        "scan", parents=[common], help="refuse on any never-publish pattern in a clone or folder"
    )
    s.add_argument("public")
    s.add_argument(
        "--rev", default="HEAD", help="the private revision whose scan rules apply (default: HEAD)"
    )
    args = ap.parse_args(argv)
    _claude, config, _state = env_paths()
    try:
        cfg = load_config(config)
        if args.cmd != "build" and args.cmd != "apply" and not os.path.exists(args.public):
            raise Refused("%s does not exist" % args.public)
        return {"build": cmd_build, "check": cmd_check, "apply": cmd_apply, "scan": cmd_scan}[
            args.cmd
        ](args, cfg, config)
    except Refused as e:
        for line in e.lines:
            print("public_tree: REFUSED " + line, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
