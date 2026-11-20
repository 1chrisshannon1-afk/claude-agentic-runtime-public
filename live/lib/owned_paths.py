"""owned_paths: the single definition of which ~/.claude files this repository owns (CAR-3, plan revision 3, A1).

A file is ours when it sits under one of OWNED_DIRS and none of these applies:
  - it is on the Lane Control Plane's package list (`~/.claude/lanes/installed.json` `files`, and
    `repo_layer.files`), in any spelling of case: Jim Shannon's files never enter this repository, even ones we
    changed (D-167);
  - it is on the description's Never list (private records, state, credentials);
  - a path component is dot-named (`skills/.trash/`, `.pytest_cache`), the mirror's own skip;
  - a path component is a build or backup leftover (`__pycache__`, `*.pyc`, `*.bak*`), matched on every
    component, so `lib/proof-video.bak-2026-10-28/` is out;
  - it is vendored or synced (`skills/synced/`, a `venv`, `node_modules` or `site-packages` folder).

`scripts/live_seed.py`, `live/lib/runtime_install.py`, `live/bin/runtime-mirror` and the tests all import this
module, so the rule is written once. Owned files sit in a subdirectory of `live/`; the top-level names in
RESERVED are the repository's own bookkeeping and are never owned files.

MANIFEST lines are `<mode> <sha256> <path>` (mode in octal, as found on the live file); BASELINE lines are
`<sha256> <path>`; REBASED lines are `<path> <in-place sha256>`.

Path identity (CAR-3, plan revision 4, A22-A23). The Mac's disk decides that two names are one file on the
case-folded, normalised name, so every rule here compares `canon(p) = NFC(casefold(NFC(p)))`, never the spelling:
package membership, the leftover, vendored and Never rules, and every lookup a caller makes by MANIFEST, BASELINE,
REBASED, record or journal path. canon only ever decides that two names are the same file; it never makes a
non-canonical spelling acceptable. A path the owned rule admits must already be in canonical form (`form_error`), and
every list this repository loads is refused when two entries share a canon, or when a path in one list is another
list's path spelt differently (`check_spellings`). Folding only ever makes fewer paths ours (fail closed).
"""
import hashlib
import json
import os
import posixpath
import re
import unicodedata

OWNED_DIRS = ("agents", "hooks", "bin", "lib", "commands", "procedures", "skills", "tests")
RESERVED = frozenset({"MANIFEST", "BASELINE", "SMOKE", "README.md", "REBASED"})
VENDORED = frozenset({"venv", "node_modules", "site-packages"})
SYNCED = ("skills/synced/",)

# The description's Never list, as paths relative to ~/.claude. None of these can sit under OWNED_DIRS today;
# the check is kept so that a MANIFEST line naming one is refused (installer refusal (c')) and so the B1a test
# has a rule to check live/ against.
NEVER_TOP = re.compile(r"^(decisions[^/]*|plans|state|projects|sessions)(/|$)")
NEVER_EXACT = frozenset({"lanes/accounts.json", "runtime-mirror/config.json"})
CREDENTIAL = re.compile(r"(^|/)(credentials?(\.json)?|[^/]*storage-state[^/]*|[^/]*\.(pem|key|p12))$", re.I)

_SHA = re.compile(r"^[0-9a-f]{64}$")


class ManifestError(ValueError):
    pass


class PathFormError(ManifestError):
    """A path that is not in canonical form, or two paths that are one file on the disk (A23). Callers refuse with
    exit 12, never repair."""


RENAME_FIX = ("if this is a rename that changes only case or Unicode form, revert it, then rename in two installs "
              "(through a different name)")


# ------------------------------------------------------------------------------------------ path identity (A22)
def canon(p):
    """The one identity form: NFC(casefold(NFC(p))). Two names with equal canon are one file on the Mac's disk."""
    return unicodedata.normalize("NFC", unicodedata.normalize("NFC", p).casefold())


def form_error(p):
    """None when p is in canonical form (A23), else the reason: p must equal NFC(normpath(p)), with no empty, `.` or
    `..` component, no leading or trailing slash, and no NUL or other control character (A30, check 1)."""
    if not isinstance(p, str) or not p:
        return "empty path"
    if any(unicodedata.category(ch) == "Cc" for ch in p):
        return "a NUL or other control character"
    if p.startswith("/") or p.endswith("/"):
        return "a leading or trailing slash"
    if any(part in ("", ".", "..") for part in p.split("/")):
        return "an empty, `.` or `..` component"
    if p != unicodedata.normalize("NFC", posixpath.normpath(p)):
        return "not in canonical form (NFC, normalised)"
    return None


def check_list(paths, what):
    """Refuse (PathFormError) a path not in canonical form, or two paths with equal canon, in one list."""
    seen, bad = {}, []
    for p in paths:
        err = form_error(p)
        if err:
            bad.append("%s %r: %s" % (what, p, err))
            continue
        c = canon(p)
        if c in seen:
            bad.append("%s %r: the same file as %r (the disk ignores case and Unicode form); %s"
                       % (what, p, seen[c], RENAME_FIX))
        else:
            seen[c] = p
    if bad:
        raise PathFormError("; ".join(bad))


def check_spellings(manifest_paths, others):
    """A23's cross-list rules. others is {name: iterable of paths}. Refuses (PathFormError):
      - a path in another list whose canon equals a MANIFEST path's but whose bytes differ (one spelling of each
        file everywhere, so a case-variant key never supplies a forged base);
      - two folder prefixes, in one list or across lists, equal in canonical form but different in bytes."""
    by_canon = {canon(p): p for p in manifest_paths}
    bad = []
    for name, paths in others.items():
        for p in paths:
            m = by_canon.get(canon(p))
            if m is not None and m != p:
                bad.append("%s %r: another spelling of MANIFEST's %r; %s" % (name, p, m, RENAME_FIX))
    folders = {}
    lists = [("MANIFEST", list(manifest_paths))] + [(n, list(ps)) for n, ps in others.items()]
    for name, paths in lists:
        for p in paths:
            parts = p.split("/")
            for i in range(1, len(parts)):
                prefix = "/".join(parts[:i])
                c = canon(prefix)
                first = folders.setdefault(c, (prefix, name, p))
                if first[0] != prefix:
                    bad.append("%s %r: its folder %r is %s's %r spelt differently; %s"
                               % (name, p, prefix, first[1], first[0], RENAME_FIX))
    if bad:
        raise PathFormError("; ".join(sorted(set(bad))))


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def sha256_file(path):
    """sha256 of a file's content, following a symlink (a link is judged by what it points at)."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def excluded_component(rel):
    """True when any component of rel is dot-named, a build leftover or a backup, in any spelling (A22)."""
    for part in canon(rel).split("/"):
        if part.startswith(".") or part == "__pycache__" or part.endswith(".pyc") or ".bak" in part:
            return True
    return False


def vendored(rel):
    c = canon(rel)
    return c.startswith(SYNCED) or any(part in VENDORED for part in c.split("/"))


def is_never(rel):
    c = canon(rel)
    return bool(NEVER_TOP.match(c)) or c in NEVER_EXACT or bool(CREDENTIAL.search(c))


# The installer's protected folders (A22): what an install must never delete, replace or add into, in any spelling.
PROTECTED_PREFIXES = ("state/runtime-install/", "backups/", "skills/synced/")
PROTECTED_PARTS = frozenset({"venv", "__pycache__"})


def protected(rel):
    c = canon(rel)
    return (any(c == p.rstrip("/") or c.startswith(p) for p in PROTECTED_PREFIXES)
            or any(part in PROTECTED_PARTS for part in c.split("/")))


def package_paths(claude_root):
    """The package list as paths relative to claude_root: installed.json `files` under ~/.claude, plus
    `repo_layer.files` (repo-relative paths, kept as given so a MANIFEST line naming one is refused).

    A missing or unreadable installed.json raises: without the list nothing can be called ours (fail closed)."""
    with open(os.path.join(claude_root, "lanes", "installed.json")) as f:
        data = json.load(f)
    out = set()
    for key in data.get("files", {}):
        if key.startswith("~/.claude/"):
            out.add(key[len("~/.claude/"):])
    for rel in data.get("repo_layer", {}).get("files", []):
        out.add(rel)
    return frozenset(out)


def is_owned_rule(rel, package):
    """True when rel (relative to ~/.claude, '/'-separated) is ours under the rule above. rel must already be in
    canonical form (A22: canon decides identity, it never makes a non-canonical spelling acceptable)."""
    if not isinstance(rel, str) or form_error(rel) or "\\" in rel:
        return False
    if rel.split("/", 1)[0] not in OWNED_DIRS or "/" not in rel:
        return False
    return not (excluded_component(rel) or vendored(rel) or is_never(rel) or protected(rel)
                or in_package(rel, package))


_PACKAGE_CANON = {}


def package_canon(package):
    """The package list in canonical form, cached per list (A22)."""
    try:
        got = _PACKAGE_CANON.get(package)
    except TypeError:                                   # an unhashable set: no cache
        return frozenset(canon(p) for p in package)
    if got is None:
        got = _PACKAGE_CANON[package] = frozenset(canon(p) for p in package)
    return got


def in_package(rel, package):
    """True when rel names a package-listed file in any spelling the disk treats as the same name: case, Unicode
    form, and the letters it folds (U+017F long s, U+212A Kelvin sign, ligatures) (A22). Fail closed."""
    return rel in package or canon(rel) in package_canon(package)


def _normal_form(rel):
    """rel as it would be in canonical form: NFC, normalised, a control character as `_` (A30 check 1 refuses control
    characters, so such a name is reported `noncanonical:`, never silently skipped)."""
    p = unicodedata.normalize("NFC", posixpath.normpath(rel))
    return "".join("_" if unicodedata.category(ch) == "Cc" else ch for ch in p)


def walk_owned(claude_root, package):
    """(owned, noncanonical): sorted relative paths of every file under claude_root that is ours, and of every file
    under an owned folder whose name is not in canonical form but would be ours once normalised (A23: reported as
    `noncanonical: <path>`, never silently skipped). A file symlink counts as a file (the 48 agent links are seeded
    as content); a directory symlink is not walked."""
    out, noncanon = [], []
    for top in OWNED_DIRS:
        base = os.path.join(claude_root, top)
        for root, dirs, files in os.walk(base):
            rel_root = os.path.relpath(root, claude_root)
            dirs[:] = sorted(d for d in dirs if not excluded_component(d))
            for name in files:
                rel = "/".join(os.path.join(rel_root, name).split(os.sep))
                if is_owned_rule(rel, package):
                    out.append(rel)
                elif form_error(rel) and is_owned_rule(_normal_form(rel), package):
                    noncanon.append(rel)
    return sorted(out), sorted(noncanon)


def owned_files(claude_root, package):
    """Sorted relative paths of every file under claude_root that is ours (walk_owned's first half)."""
    return walk_owned(claude_root, package)[0]


def is_reserved(rel_in_live):
    """True for live/'s own bookkeeping files (top level of live/ only)."""
    return "/" not in rel_in_live and rel_in_live in RESERVED


def git_mode(mode):
    """The mode git can store for a file of this mode: 755 when the owner may execute it, else 644."""
    return 0o755 if mode & 0o100 else 0o644


# ------------------------------------------------------------------------------------------- file formats
def parse_manifest(text):
    """[(mode, sha, path)] in file order. Raises ManifestError on a malformed line, and PathFormError on a path not
    in canonical form or two paths that are one file (A23)."""
    out = []
    for n, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        parts = line.split(" ", 2)
        if len(parts) != 3 or not re.fullmatch(r"[0-7]{3}", parts[0]) or not _SHA.match(parts[1]) or not parts[2]:
            raise ManifestError("MANIFEST line %d is malformed: %r" % (n, line[:120]))
        out.append((int(parts[0], 8), parts[1], parts[2]))
    check_list([p for _m, _s, p in out], "MANIFEST")
    return out


def format_manifest(entries):
    return "".join("%03o %s %s\n" % (mode, sha, path) for mode, sha, path in sorted(entries, key=lambda e: e[2]))


def parse_pairs(text, sha_first):
    """{path: sha} from BASELINE (`<sha> <path>`, sha_first) or REBASED (`<path> <sha>`). Raises PathFormError on a
    path not in canonical form or two paths that are one file (A23), a repeated path included."""
    out, order = {}, []
    for n, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        a, sep, b = line.partition(" ") if sha_first else line.rpartition(" ")
        sha, path = (a, b) if sha_first else (b, a)
        if not sep or not _SHA.match(sha) or not path:
            raise ManifestError("line %d is malformed: %r" % (n, line[:120]))
        out[path] = sha
        order.append(path)
    check_list(order, "BASELINE" if sha_first else "REBASED")
    return out


def by_canon(mapping):
    """{canon(path): value} for lookups by path in any spelling (A22). The lists are collision-free (A23), so no two
    keys meet."""
    return {canon(k): v for k, v in mapping.items()}


def format_baseline(pairs):
    return "".join("%s %s\n" % (pairs[p], p) for p in sorted(pairs))


def format_rebased(pairs):
    return "".join("%s %s\n" % (p, pairs[p]) for p in sorted(pairs))
