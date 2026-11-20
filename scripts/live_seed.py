#!/usr/bin/env python3
"""live_seed: keep live/ (this repository's copy of the ~/.claude files it owns) in step with the live tree.

  live_seed.py --seed [--exclude PATH ...]   one time: copy every owned file into live/, write MANIFEST and BASELINE
  live_seed.py --check                       report owned files missing from or extra in MANIFEST, and drift
  live_seed.py --manifest                    rewrite MANIFEST (sha and mode) for live/ files a lane changed or added,
                                             and drop REBASED entries the install record now covers
  live_seed.py --rebase [PATH ...]           bring edits made in place in ~/.claude into live/ by a three-way merge;
                                             with PATHs, only those paths (each must have something to bring in)

What is "ours" is defined once, in live/lib/owned_paths.py (CAR-3, plan revision 3, A1).

--seed copies with `cp -L` semantics (a symlinked agent comes in as its content) and keeps the live file's mode in
MANIFEST (git stores only 644 or 755). BASELINE records the live sha256 of every owned file at the seed, including
any left out with --exclude (A2: a file with a real-practice, staff-name or secret-pattern hit is never staged; it
arrives in a later commit already fixed, and the first install accepts its live form through BASELINE).

--rebase (A4, A16, A21). For each MANIFEST path whose live copy differs from its base (the install record's sha, or
BASELINE's before any install, or REBASED's for a path rebased since the last install):
  - the live copy is merged into live/<path> with `git merge-file`: base = the content at the installed commit (or
    the seed commit), ours = live/<path>, theirs = the live file. Where the base content is not in git (A2's files,
    a path already rebased), the check is two-way and stops unless the live file still equals the base;
  - a file deleted in place is removed from live/ and MANIFEST, unless the lane changed it (a conflict);
  - an owned file created in place and missing from MANIFEST is copied in.
A conflict stops the run, lists every conflicted path and writes nothing at all. A merged path is recorded in
live/REBASED as `<path> <in-place sha>`, so the installer takes that sha as its base and replaces the in-place copy
with the merged one, which already contains it. An added path is recorded the same way (CAR-31): a lane may then
adapt its live/ copy, and the installer still takes the in-place sha as the base and replaces the in-place file
(with no line it would refuse it: "exists in place, but the base has no such file"). A verbatim add installs as an
accept either way, and --manifest drops the line once the install record holds the MANIFEST sha.
Known window: until a --manifest run after an install prunes it, a REBASED line still makes its in-place sha the
base, so a file later restored in place to exactly that sha would be taken as the base again and replaced (the
installer backs the file up first); any --manifest run after the install closes the window.

With PATHs (CAR-31), only the named paths are brought in, so a lane can take its own in-place change and leave
another session's in place. Names are matched in canonical form; actions and conflicts are both filtered before a
conflict stops the run, so a conflict on an unnamed path does not stop it and one on a named path does. A named path
with nothing to bring in exits 2 and writes nothing. The filter limits what is brought in, not --manifest's pruning,
which runs as after any rebase.
"""
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.realpath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(REPO, "live", "lib"))
import owned_paths as op  # noqa: E402

CLAUDE = os.path.expanduser("~/.claude")
RECORD_REL = os.path.join("state", "runtime-install", "installed.json")


class Conflict(Exception):
    def __init__(self, paths):
        super().__init__("conflict: " + ", ".join(paths))
        self.paths = paths


class NothingToBring(Exception):
    """--rebase PATH named a path with no action (not edited, created or deleted in place). Nothing written."""

    def __init__(self, paths):
        super().__init__("nothing to bring in: " + ", ".join(paths))
        self.paths = paths


class BadName(SystemExit):
    """A23 at the source: a name not in canonical form, or two names that are one file on the disk. Nothing written."""


def refuse_bad_names(paths, others=None, noncanonical=()):
    """Raise BadName unless paths (the MANIFEST to be written) are canonical and collision-free, every path in others
    ({name: paths}) is spelt as MANIFEST spells the same file, folder prefixes agree, and no noncanonical name was
    found on the disk (A23: the seed, --manifest and --rebase never write such a name)."""
    lines = ["noncanonical: %s (rename it to its canonical form first)" % p for p in noncanonical]
    try:
        op.check_list(list(paths), "MANIFEST")
        op.check_spellings(list(paths), others or {})
    except op.PathFormError as e:
        lines.append(str(e))
    if lines:
        raise BadName("live_seed: refused, nothing was written:\n  " + "\n  ".join(lines))


# ------------------------------------------------------------------------------------------------ helpers
def _git(repo, *args, check=True, binary=False):
    p = subprocess.run(["git", "-C", repo] + list(args), capture_output=True, text=not binary)
    if check and p.returncode != 0:
        err = p.stderr if not binary else p.stderr.decode("utf-8", "replace")
        raise RuntimeError("git %s failed: %s" % (" ".join(args[:2]), err.strip()[:300]))
    return p


def _read(path):
    with open(path, "rb") as f:
        return f.read()


def _write(path, data, mode=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)
    if mode is not None:
        os.chmod(path, mode)


def live_dir(repo):
    return os.path.join(repo, "live")


def read_manifest(repo):
    path = os.path.join(live_dir(repo), "MANIFEST")
    return op.parse_manifest(_read(path).decode()) if os.path.exists(path) else []


def read_pairs(repo, name, sha_first):
    path = os.path.join(live_dir(repo), name)
    return op.parse_pairs(_read(path).decode(), sha_first) if os.path.exists(path) else {}


def load_record(claude):
    try:
        with open(os.path.join(claude, RECORD_REL)) as f:
            return json.load(f)
    except FileNotFoundError:
        return None


def seed_commit(repo):
    """The commit that added live/BASELINE (the seed), or None before it is committed."""
    out = _git(repo, "log", "--diff-filter=A", "--format=%H", "--", "live/BASELINE", check=False).stdout.split()
    return out[-1] if out else None


def live_files(repo):
    """Relative paths of every owned file under live/ (reserved names and build leftovers aside)."""
    base = live_dir(repo)
    out = []
    for root, dirs, files in os.walk(base):
        dirs[:] = [d for d in dirs if not op.excluded_component(d)]
        for name in files:
            rel = "/".join(os.path.relpath(os.path.join(root, name), base).split(os.sep))
            if op.is_reserved(rel) or op.excluded_component(rel):
                continue
            out.append(rel)
    return sorted(out)


def bases(claude, repo):
    """({path: base sha or None}, base commit or None) for every MANIFEST path, per A3/A16/A17."""
    record = load_record(claude)
    rebased = read_pairs(repo, "REBASED", sha_first=False)
    # Lookups by path are in canonical form (A22), the installer's rule.
    if record:
        files = op.by_canon(record.get("files", {}))
        out = {p: (files[op.canon(p)]["sha"] if op.canon(p) in files else None) for _m, _s, p in read_manifest(repo)}
        commit = record.get("sha")
    else:
        baseline = op.by_canon(read_pairs(repo, "BASELINE", sha_first=True))
        out = {p: baseline.get(op.canon(p)) for _m, _s, p in read_manifest(repo)}
        commit = seed_commit(repo)
    manifest_sha = {op.canon(p): s for _m, s, p in read_manifest(repo)}
    recorded = op.by_canon((record or {}).get("files", {}))
    by = {op.canon(p): p for p in out}
    for p, sha in rebased.items():
        c = op.canon(p)
        if c in by and not (c in recorded and recorded[c].get("sha") == manifest_sha.get(c)) \
                and _live_sha(claude, by[c]) == sha:
            out[by[c]] = sha                 # the installer's rule: only while the target holds the rebased sha
    return out, commit


def _live_sha(claude, rel):
    """The sha of <claude>/<rel>, or None when it is absent or a symlink."""
    path = os.path.join(claude, rel)
    return op.sha256_file(path) if os.path.isfile(path) and not os.path.islink(path) else None


# ------------------------------------------------------------------------------------------------ actions
def seed(claude, repo, exclude=()):
    if os.path.exists(os.path.join(live_dir(repo), "MANIFEST")):
        raise SystemExit("live_seed: live/MANIFEST exists; the seed runs once (use --rebase or --manifest)")
    package = op.package_paths(claude)
    owned, noncanon = op.walk_owned(claude, package)
    refuse_bad_names(owned, noncanonical=noncanon)
    unknown = sorted(set(exclude) - set(owned))
    if unknown:
        raise SystemExit("live_seed: --exclude names a path that is not owned: %s" % ", ".join(unknown))
    manifest, baseline = [], {}
    for rel in owned:
        src = os.path.join(claude, rel)
        data = _read(src)
        sha = op.sha256_bytes(data)
        baseline[rel] = sha
        if rel in exclude:
            continue
        mode = os.stat(src).st_mode & 0o777
        _write(os.path.join(live_dir(repo), rel), data, op.git_mode(mode))
        manifest.append((mode, sha, rel))
    _write(os.path.join(live_dir(repo), "MANIFEST"), op.format_manifest(manifest).encode())
    _write(os.path.join(live_dir(repo), "BASELINE"), op.format_baseline(baseline).encode())
    return manifest, baseline


def rewrite_manifest(claude, repo):
    """MANIFEST from live/'s files: a kept entry keeps its recorded mode while git's view of it is unchanged.

    BASELINE prunes with REBASED (plan revision 5): the installer reads BASELINE only on the first install, so a line
    whose path the install record names exactly is dropped. Without that, a file renamed in two installs (lib/Foo.py
    to lib/Foo2.py to lib/foo.py) would meet its old BASELINE line under the one-spelling rule (A23) forever. Only an
    exact key is pruned: a BASELINE line spelt differently from a recorded path is still refused below."""
    old = {p: m for m, _s, p in read_manifest(repo)}
    names = live_files(repo)
    baseline = read_pairs(repo, "BASELINE", sha_first=True)
    recorded = (load_record(claude) or {}).get("files", {})
    kept_baseline = {p: s for p, s in baseline.items() if p not in recorded}
    refuse_bad_names(names, {"BASELINE": list(kept_baseline),
                             "REBASED": list(read_pairs(repo, "REBASED", sha_first=False))})
    bpath = os.path.join(live_dir(repo), "BASELINE")
    if kept_baseline != baseline:
        if kept_baseline:
            _write(bpath, op.format_baseline(kept_baseline).encode())
        else:
            os.unlink(bpath)
    entries = []
    for rel in names:
        path = os.path.join(live_dir(repo), rel)
        fs_mode = os.stat(path).st_mode & 0o777
        mode = old[rel] if rel in old and op.git_mode(old[rel]) == op.git_mode(fs_mode) else op.git_mode(fs_mode)
        entries.append((mode, op.sha256_file(path), rel))
    _write(os.path.join(live_dir(repo), "MANIFEST"), op.format_manifest(entries).encode())
    rebased = read_pairs(repo, "REBASED", sha_first=False)
    record = load_record(claude) or {}
    recorded = record.get("files", {})
    now = {p: s for _m, s, p in entries}
    keep = {p: s for p, s in rebased.items()
            if p in now and not (p in recorded and recorded[p].get("sha") == now[p]) and _live_sha(claude, p) == s}
    rpath = os.path.join(live_dir(repo), "REBASED")
    if keep:
        _write(rpath, op.format_rebased(keep).encode())
    elif os.path.exists(rpath):
        os.unlink(rpath)
    return entries


def check(claude, repo):
    """Lines describing the name-set difference and every drifted path; empty when in step."""
    package = op.package_paths(claude)
    owned_list, noncanon = op.walk_owned(claude, package)
    owned = {op.canon(p): p for p in owned_list}
    listed = {op.canon(p): p for _m, _s, p in read_manifest(repo)}
    lines = ["missing from live/: %s" % owned[c] for c in sorted(set(owned) - set(listed))]
    lines += ["in live/ but not owned in ~/.claude: %s" % listed[c] for c in sorted(set(listed) - set(owned))]
    lines += ["noncanonical: %s" % p for p in noncanon]
    base, _commit = bases(claude, repo)
    for p in sorted(listed[c] for c in set(listed) & set(owned)):
        live = op.sha256_file(os.path.join(claude, p))
        if base.get(p) is not None and live != base[p]:
            lines.append("edited in place since the base: %s" % p)
    return lines


def _base_content(repo, commit, path, base_sha):
    """The base's bytes from git, or None when git does not hold content with that sha (two-way case)."""
    if not commit or base_sha is None:
        return None
    p = _git(repo, "show", "%s:live/%s" % (commit, path), check=False, binary=True)
    if p.returncode != 0 or op.sha256_bytes(p.stdout) != base_sha:
        return None
    return p.stdout


def plan_rebase(claude, repo, paths=None):
    """{path: ('write', bytes, mode, in_place_sha) | ('delete',) | ('add', bytes, mode, in_place_sha)}; raises Conflict,
    or NothingToBring when paths (a list of names, or None for every path) names one with no action."""
    package = op.package_paths(claude)
    base, commit = bases(claude, repo)
    manifest = {p: (m, s) for m, s, p in read_manifest(repo)}
    actions, conflicts = {}, []
    for p in sorted(manifest):
        live_path = os.path.join(claude, p)
        ours_path = os.path.join(live_dir(repo), p)
        ours = _read(ours_path)
        ours_sha = op.sha256_bytes(ours)
        b = base.get(p)
        if not os.path.lexists(live_path):
            if b is None:
                continue                                     # a lane's new file, not installed yet
            if ours_sha == b:
                actions[p] = ("delete",)                     # deleted in place, unchanged by the lane (A21)
            else:
                conflicts.append(p)
            continue
        theirs = _read(live_path)
        theirs_sha = op.sha256_bytes(theirs)
        if theirs_sha == b or theirs_sha == ours_sha:
            continue                                         # not edited in place, or already the same
        if b is None:
            conflicts.append(p)                              # created in place and by the lane, differently
            continue
        base_bytes = _base_content(repo, commit, p, b)
        if base_bytes is None:
            conflicts.append(p)                              # two-way: the base content is not in git
            continue
        merged = _merge(ours, base_bytes, theirs)
        if merged is None:
            conflicts.append(p)
            continue
        actions[p] = ("write", merged, manifest[p][0], theirs_sha)
    owned, noncanon = op.walk_owned(claude, package)
    listed = {op.canon(p) for p in manifest}
    for rel in owned:
        if op.canon(rel) not in listed:
            src = os.path.join(claude, rel)
            data = _read(src)
            actions[rel] = ("add", data, os.stat(src).st_mode & 0o777, op.sha256_bytes(data))
    if paths is not None:
        named = {op.canon(p): p for p in paths}
        actions = {p: a for p, a in actions.items() if op.canon(p) in named}
        conflicts = [p for p in conflicts if op.canon(p) in named]
    if conflicts:
        raise Conflict(conflicts)
    if paths is not None:
        acted = {op.canon(p) for p in actions}
        idle = sorted(p for c, p in named.items() if c not in acted)
        if idle:
            raise NothingToBring(idle)
    after = sorted((set(manifest) | {p for p, a in actions.items() if a[0] == "add"})
                   - {p for p, a in actions.items() if a[0] == "delete"})
    rebased = read_pairs(repo, "REBASED", sha_first=False)
    rebased.update({p: a[3] for p, a in actions.items() if a[0] in ("write", "add")})
    refuse_bad_names(after, {"BASELINE": list(read_pairs(repo, "BASELINE", sha_first=True)),
                             "REBASED": list(rebased)}, noncanonical=noncanon)
    return actions


def _merge(ours, base, theirs):
    with tempfile.TemporaryDirectory() as d:
        paths = []
        for name, data in (("ours", ours), ("base", base), ("theirs", theirs)):
            path = os.path.join(d, name)
            _write(path, data)
            paths.append(path)
        p = subprocess.run(["git", "merge-file", "-p"] + paths, capture_output=True)
    return p.stdout if p.returncode == 0 else None


def rebase(claude, repo, paths=None):
    actions = plan_rebase(claude, repo, paths)               # raises before any write
    rebased = read_pairs(repo, "REBASED", sha_first=False)
    for p, act in sorted(actions.items()):
        path = os.path.join(live_dir(repo), p)
        if act[0] == "delete":
            os.unlink(path)
            rebased.pop(p, None)
        elif act[0] == "write":
            _write(path, act[1], op.git_mode(act[2]))
            rebased[p] = act[3]
        else:
            _write(path, act[1], op.git_mode(act[2]))
            rebased[p] = act[3]                              # CAR-31: the installer's base for an adapted copy
    if rebased:
        _write(os.path.join(live_dir(repo), "REBASED"), op.format_rebased(rebased).encode())
    old_modes = {p: m for m, _s, p in read_manifest(repo)}
    rewrite_manifest(claude, repo)
    # A new file keeps the live file's mode (a 700 stays 700), which rewrite_manifest cannot see from git.
    adds = {p: a[2] for p, a in actions.items() if a[0] == "add"}
    if adds:
        entries = [(adds.get(p, old_modes.get(p, m)), s, p) for m, s, p in read_manifest(repo)]
        _write(os.path.join(live_dir(repo), "MANIFEST"), op.format_manifest(entries).encode())
    return actions


def main(argv):
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0 if argv else 2
    cmd = argv[0]
    if cmd == "--seed":
        rest = argv[1:]
        exclude = [rest[i + 1] for i, a in enumerate(rest) if a == "--exclude" and i + 1 < len(rest)]
        manifest, baseline = seed(CLAUDE, REPO, exclude)
        print("seeded %d files into live/ (%d in BASELINE; %d left out: %s)"
              % (len(manifest), len(baseline), len(exclude), ", ".join(exclude) or "none"))
        return 0
    if cmd == "--check":
        lines = check(CLAUDE, REPO)
        print("\n".join(lines) if lines else "live/ is in step with ~/.claude")
        return 1 if lines else 0
    if cmd == "--manifest":
        print("MANIFEST rewritten: %d files" % len(rewrite_manifest(CLAUDE, REPO)))
        return 0
    if cmd == "--rebase":
        try:
            actions = rebase(CLAUDE, REPO, argv[1:] or None)
        except Conflict as e:
            print("live_seed --rebase stopped; nothing was written. Conflicted paths:\n  " + "\n  ".join(e.paths),
                  file=sys.stderr)
            return 1
        except NothingToBring as e:
            print("live_seed --rebase stopped; nothing was written. Nothing to bring in for:\n  "
                  + "\n  ".join(e.paths), file=sys.stderr)
            return 2
        for p, a in sorted(actions.items()):
            print("%s: %s" % ({"write": "merged", "delete": "deleted", "add": "added"}[a[0]], p))
        print("%d path(s) brought in" % len(actions))
        return 0
    print("live_seed: unknown command %r" % cmd, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
