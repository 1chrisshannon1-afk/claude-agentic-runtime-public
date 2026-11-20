#!/usr/bin/env python3
"""wip_snapshot: back up a worktree's uncommitted edits to a hidden git ref.

Approved 2026-10-29 after a Mac shutdown lost ~25 minutes of uncommitted work
(~/.claude/decisions-ledger.md, "2026-10-29 — no-lost-work protections").

A snapshot is a commit object whose parent is HEAD and whose tree is the worktree as it stands:
tracked edits and deletions, plus untracked files that .gitignore does not exclude. It is built
in a temporary index (a copy of the worktree's own index, in its git dir), so the real index,
the working tree, HEAD and every branch are never touched. It is stored under

    refs/wip/<lane-or-branch>/latest        the newest snapshot
    refs/wip/<lane-or-branch>/<UTC stamp>   the last KEEP snapshots (older ones are deleted)

and is never pushed. Restore with ~/.claude/bin/wip-restore.

Scope: a lane worktree (<repo>/.claude/worktrees/<name>, a linked worktree) or a repository's main
checkout when it is registered with the lane control plane (~/.claude/lanes/repos/*.json "checkout")
or holds lanes (a linked worktree under its .claude/worktrees/). Anything else, such as a scratch clone
under ~/.claude/plans/<topic>/work/ (persistent disk, which survives a shutdown), is skipped.

What is never captured: any file new against HEAD that is ignored (.env and the like, even if
force-added to the index), larger than MAX_UNTRACKED_BYTES, or named like a secret (SECRET_NAMES);
untracked nested repositories; the contents of submodules (only the superproject is snapshotted).
Files already committed in HEAD are snapshotted as they stand, whatever their name.

Failure is silent to the caller: every outcome is one line in
~/.claude/state/wip-snapshot/wip-snapshot.log (paths and refs only, never file contents).

CLI (used by the hooks; also by hand):
  wip_snapshot.py run <worktree-or-dir> [--force]    snapshot now if due (force ignores the interval;
                                                     --claimed: the caller already took the interval)
  wip_snapshot.py maybe <dir> [--force]              what the hooks call: resolve, check scope and
                                                     interval, then run in a detached background process
KNOBS (environment)
  WIP_SNAPSHOT_OFF=1             disable
  WIP_SNAPSHOT_STATE_DIR=<dir>   log location (tests)
  WIP_SNAPSHOT_REPOS_DIR=<dir>   registry of main checkouts (tests; default ~/.claude/lanes/repos)
  WIP_SNAPSHOT_SYNC=1            `maybe` runs inline instead of in the background (tests)
"""
import fcntl
import fnmatch
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import time

INTERVAL = 600                  # seconds between snapshots of one worktree
KEEP = 24                       # stamped snapshots kept per lane or branch
MAX_UNTRACKED_BYTES = 10 * 1024 * 1024
GIT_TIMEOUT = 120
SECRET_NAMES = ('.env', '.env.*', '*.env', '*.pem', '*.key', '*.p12', '*.pfx', '*.keystore', '*.jks',
                'id_rsa*', 'id_dsa*', 'id_ecdsa*', 'id_ed25519*', '*.ppk', '.netrc', '.npmrc', '.pypirc',
                'credentials', '*credentials*.json', '*secret*.json', '*secrets*.yaml', '*secrets*.yml',
                'secrets.*', 'service-account*.json', '*.tfvars', '*.tfstate*')
# Every git call: no repository hooks (a reference-transaction hook must not run on a snapshot's ref
# update), and never write a split index (that would create or prune sharedindex.* in the real git dir).
GIT_PREFIX = ['git', '-c', 'core.hooksPath=/dev/null', '-c', 'core.splitIndex=false']
STAMP_RE = re.compile(r'^\d{8}T\d{6}Z$')
LANE_RE = re.compile(r'^(.+)/\.claude/worktrees/([^/]+)$')


def home():
    return os.path.expanduser('~')


def state_dir():
    return os.environ.get('WIP_SNAPSHOT_STATE_DIR') or os.path.join(home(), '.claude', 'state', 'wip-snapshot')


def repos_dir():
    return (os.environ.get('WIP_SNAPSHOT_REPOS_DIR') or os.path.join(home(), '.claude', 'lanes', 'repos'))


def log(worktree, result, detail=''):
    """One line per outcome. Never raises."""
    try:
        d = state_dir()
        os.makedirs(d, exist_ok=True)
        path = os.path.join(d, 'wip-snapshot.log')
        try:
            if os.path.getsize(path) > 512 * 1024:
                with open(path, 'rb') as fh:
                    fh.seek(-256 * 1024, os.SEEK_END)
                    tail = fh.read()
                with open(path, 'wb') as fh:
                    fh.write(tail[tail.find(b'\n') + 1:])
        except OSError:
            pass
        line = '%s\t%s\t%s\t%s\n' % (time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()), worktree, result,
                                     ' '.join(str(detail).split())[:300])
        with open(path, 'a') as fh:
            fh.write(line)
    except Exception:
        pass


def git_env(extra=None):
    env = dict(os.environ)
    for k in ('GIT_DIR', 'GIT_WORK_TREE', 'GIT_INDEX_FILE', 'GIT_OBJECT_DIRECTORY', 'GIT_PREFIX'):
        env.pop(k, None)
    env.update({'GIT_OPTIONAL_LOCKS': '0', 'GIT_TERMINAL_PROMPT': '0', 'GIT_LITERAL_PATHSPECS': '1',
                'GIT_AUTHOR_NAME': 'wip-snapshot', 'GIT_AUTHOR_EMAIL': 'wip-snapshot@localhost',
                'GIT_COMMITTER_NAME': 'wip-snapshot', 'GIT_COMMITTER_EMAIL': 'wip-snapshot@localhost'})
    if extra:
        env.update(extra)
    return env


def git(args, cwd, env=None, input=None, check=True):
    p = subprocess.run(GIT_PREFIX + list(args), cwd=cwd, env=env or git_env(), input=input,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=GIT_TIMEOUT)
    if check and p.returncode != 0:
        # Never git's stderr: a clean filter or hook can echo file contents there, and this text is logged.
        raise RuntimeError('git %s exited %d' % (args[0], p.returncode))
    return p


def resolve(path):
    """(toplevel, gitdir, commondir) of the worktree holding path, or None."""
    d = path if os.path.isdir(path) else os.path.dirname(path)
    while d and not os.path.isdir(d):
        d = os.path.dirname(d)
    if not d:
        return None
    try:
        p = git(['rev-parse', '--path-format=absolute', '--show-toplevel', '--git-dir', '--git-common-dir'],
                cwd=d, check=False)
    except Exception:
        return None
    lines = p.stdout.decode('utf-8', 'replace').splitlines()
    if p.returncode != 0 or len(lines) != 3:
        return None
    return tuple(os.path.realpath(x) for x in lines)


def registered_checkouts():
    out = set()
    try:
        names = os.listdir(repos_dir())
    except OSError:
        return out
    for name in names:
        if not name.endswith('.json'):
            continue
        try:
            with open(os.path.join(repos_dir(), name)) as fh:
                checkout = json.load(fh).get('checkout')
            if isinstance(checkout, str) and checkout:
                out.add(os.path.realpath(os.path.expanduser(checkout)))
        except Exception:
            continue
    return out


def ref_key(name):
    """The refs/wip/<key>/ name for a lane or branch name: the name itself when it is a valid ref
    component path that cannot be mistaken for a snapshot ref, else a sanitized form plus a hash of
    the original, so two different names never share a key."""
    parts = name.split('/')
    if name and not any(p in ('latest', '') or STAMP_RE.match(p) for p in parts) and subprocess.run(
            GIT_PREFIX + ['check-ref-format', 'refs/wip/%s/latest' % name], stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, timeout=GIT_TIMEOUT).returncode == 0:
        return name
    clean = '-'.join(p for p in re.sub(r'[^A-Za-z0-9_-]+', '-', name).split('-') if p) or 'worktree'
    return '%s-%s' % (clean[:60], hashlib.sha256(name.encode('utf-8', 'surrogateescape')).hexdigest()[:20])


def is_main_checkout(toplevel, commondir):
    """A repository's main checkout in scope: registered with the lane control plane, or holding lanes,
    i.e. it has a linked worktree under <toplevel>/.claude/worktrees/ right now. (A tracked
    .claude/worktrees folder alone does not count: every clone of such a repo would carry it.)"""
    if toplevel in registered_checkouts():
        return True
    lanes = os.path.join(toplevel, '.claude', 'worktrees') + os.sep
    try:
        entries = os.listdir(os.path.join(commondir, 'worktrees'))
    except OSError:
        return False
    for name in entries:
        try:
            with open(os.path.join(commondir, 'worktrees', name, 'gitdir')) as fh:
                if os.path.realpath(fh.read().strip()).startswith(lanes):
                    return True
        except OSError:
            continue
    return False


def scope_key(toplevel, gitdir, commondir):
    """The ref name under refs/wip/ for an in-scope worktree, or None when out of scope."""
    m = LANE_RE.match(toplevel)
    if m and gitdir != commondir:
        return ref_key(m.group(2))
    if gitdir == commondir and is_main_checkout(toplevel, commondir):
        p = git(['symbolic-ref', '-q', '--short', 'HEAD'], cwd=toplevel, check=False)
        return ref_key(p.stdout.decode('utf-8', 'replace').strip() if p.returncode == 0 else 'detached-head')
    return None


def _lock(gitdir):
    """Take the worktree's snapshot lock, or None if another run holds it. An flock on a file that is
    never deleted: the kernel releases it when its holder exits, however it exits, so there is no stale
    lock to break and no race in breaking one. Returns the open fd."""
    fd = os.open(os.path.join(gitdir, 'wip-snapshot.lock'), os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        return None
    return fd


def _unlock(fd):
    try:
        os.close(fd)            # closing the fd releases the flock
    except OSError:
        pass


def due(git_dir, force):
    """True when a snapshot is due; claims the interval by touching the stamp."""
    stamp = os.path.join(git_dir, 'wip-snapshot.stamp')
    if not force:
        try:
            if time.time() - os.path.getmtime(stamp) < INTERVAL:
                return False
        except OSError:
            pass
    with open(stamp, 'w') as fh:
        fh.write(str(int(time.time())))
    return True


def _secret_name(path):
    base = os.path.basename(path).lower()
    return any(fnmatch.fnmatchcase(base, pat) for pat in SECRET_NAMES)


def rev(cwd, spec):
    p = git(['rev-parse', '-q', '--verify', spec], cwd=cwd, check=False)
    return p.stdout.decode().strip() if p.returncode == 0 else None


def _empty_tree(cwd):
    return git(['hash-object', '-t', 'tree', '--stdin'], cwd=cwd, input=b'').stdout.decode().strip()


def _clear_skip_flags(toplevel, env):
    """In the TEMP index only: clear assume-unchanged on every entry, and skip-worktree on every entry whose
    file is present, so `git add -u` looks at edits the real index was told to ignore. A skip-worktree
    entry with no file (sparse checkout) keeps its flag, so it is not recorded as a deletion."""
    listed = git(['ls-files', '-v', '-z'], cwd=toplevel, env=env).stdout
    assume, skip = [], []
    for raw in listed.split(b'\0'):
        if len(raw) < 3:
            continue
        tag, path = raw[:1], raw[2:]
        if tag.islower():
            assume.append(path)
        if tag.upper() == b'S' and os.path.lexists(os.path.join(toplevel, path.decode('utf-8', 'surrogateescape'))):
            skip.append(path)
    if assume:
        git(['update-index', '--no-assume-unchanged', '-z', '--stdin'], cwd=toplevel, env=env,
            input=b'\0'.join(assume) + b'\0')
    if skip:
        git(['update-index', '--no-skip-worktree', '-z', '--stdin'], cwd=toplevel, env=env,
            input=b'\0'.join(skip) + b'\0')


def _drop_new_secrets(toplevel, env):
    """Remove from the temp index every path that is new against HEAD and is ignored, secret-named or
    over the size cap, whoever staged it (a `git add -f .env` in the real index included). Returns the
    count dropped."""
    base = rev(toplevel, 'HEAD^{tree}') or _empty_tree(toplevel)
    new = [p for p in git(['diff-index', '--cached', '--no-renames', '--name-only', '-z', '--diff-filter=A', base],
                          cwd=toplevel, env=env).stdout.split(b'\0') if p]
    if not new:
        return 0
    ignored = set(p for p in git(['check-ignore', '--no-index', '-z', '--stdin'], cwd=toplevel, env=env,
                                 input=b'\0'.join(new) + b'\0', check=False).stdout.split(b'\0') if p)
    drop = []
    for raw in new:
        rel = raw.decode('utf-8', 'surrogateescape')
        full = os.path.join(toplevel, rel)
        try:
            big = not os.path.islink(full) and os.lstat(full).st_size > MAX_UNTRACKED_BYTES
        except OSError:
            big = False
        if raw in ignored or _secret_name(rel) or big:
            drop.append(raw)
    if drop:
        git(['rm', '--cached', '-q', '--ignore-unmatch', '--pathspec-from-file=-', '--pathspec-file-nul'],
            cwd=toplevel, env=env, input=b'\0'.join(drop) + b'\0')
    return len(drop)


def snapshot(toplevel, git_dir, key):
    """Build and store one snapshot. Returns (result, detail). Raises on git failure."""
    tmp_index = os.path.join(git_dir, 'wip-snapshot.index.%d' % os.getpid())
    try:
        real_index = os.path.join(git_dir, 'index')
        try:
            fd = os.open(real_index, os.O_RDONLY)
        except FileNotFoundError:
            fd = None
        if fd is not None:
            # Bytes and mtime from the same open file: git replaces the index by rename, so this fd is one
            # consistent version even if another session rewrites it meanwhile. The mtime must be kept:
            # git's racy-entry check compares each entry's mtime with the index file's, and a fresh mtime
            # would make an edit made in the same second as `git add` (same size) look unchanged, so the
            # snapshot would hold the staged text instead of the file's.
            with os.fdopen(fd, 'rb') as src:            # closes fd on every path
                st = os.fstat(src.fileno())
                with open(tmp_index, 'wb') as dst:
                    shutil.copyfileobj(src, dst)
            os.utime(tmp_index, ns=(st.st_atime_ns, st.st_mtime_ns))
        env = git_env({'GIT_INDEX_FILE': tmp_index})
        _clear_skip_flags(toplevel, env)
        git(['add', '-u'], cwd=toplevel, env=env)       # whole worktree (git >= 2.0)
        listed = git(['ls-files', '-z', '-o', '--exclude-standard'], cwd=toplevel, env=env).stdout
        add, skipped = [], 0
        for raw in listed.split(b'\0'):
            if not raw:
                continue
            rel = raw.decode('utf-8', 'surrogateescape')
            if rel.endswith('/') or _secret_name(rel):
                skipped += 1
                continue
            try:
                st = os.lstat(os.path.join(toplevel, rel))
            except OSError:
                continue
            if stat.S_ISLNK(st.st_mode):
                pass
            elif not stat.S_ISREG(st.st_mode) or st.st_size > MAX_UNTRACKED_BYTES:
                skipped += 1        # sockets, pipes and devices cannot go in an index; big files stay out
                continue
            add.append(raw)
        if add:
            git(['add', '--sparse', '--pathspec-from-file=-', '--pathspec-file-nul'], cwd=toplevel, env=env,
                input=b'\0'.join(add) + b'\0')
        skipped += _drop_new_secrets(toplevel, env)
        tree = git(['write-tree'], cwd=toplevel, env=env).stdout.decode().strip()
    finally:
        for p in (tmp_index, tmp_index + '.lock'):
            try:
                os.unlink(p)
            except OSError:
                pass
    head = rev(toplevel, 'HEAD^{commit}')
    base_tree = rev(toplevel, 'HEAD^{tree}') if head else _empty_tree(toplevel)
    if tree == base_tree:
        return 'clean', 'no uncommitted changes'
    latest = 'refs/wip/%s/latest' % key
    prev = rev(toplevel, latest + '^{commit}')
    if prev and rev(toplevel, prev + '^{tree}') == tree and rev(toplevel, prev + '^') == head:
        return 'unchanged', 'same as %s' % prev[:12]
    stamp = time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())
    msg = 'wip snapshot of %s at %s (HEAD %s)' % (toplevel, stamp, (head or 'unborn')[:12])
    args = ['commit-tree', '--no-gpg-sign', tree, '-m', msg]
    if head:
        args[2:2] = ['-p', head]
    commit = git(args, cwd=toplevel).stdout.decode().strip()
    git(['update-ref', '--create-reflog', '-m', 'wip-snapshot', latest, commit], cwd=toplevel)
    git(['update-ref', 'refs/wip/%s/%s' % (key, stamp), commit], cwd=toplevel)
    # keep the newest KEEP stamped refs of this key (direct children only)
    refs = git(['for-each-ref', '--format=%(refname)', 'refs/wip/%s/' % key], cwd=toplevel).stdout.decode().split()
    stamped = sorted(r for r in refs if STAMP_RE.match(r[len('refs/wip/%s/' % key):]))
    old = stamped[:-KEEP]
    if old:
        git(['update-ref', '--stdin'], cwd=toplevel, input=''.join('delete %s\n' % r for r in old).encode())
    return 'saved', '%s %s%s' % (latest, commit[:12], ' (%d untracked skipped)' % skipped if skipped else '')


def run(path, force=False, claimed=False):
    """Snapshot the worktree holding path if it is in scope and due (claimed: the caller already took
    the interval, as `maybe` does). Never raises. Returns the result word."""
    if os.environ.get('WIP_SNAPSHOT_OFF') == '1':
        return 'off'
    where = path
    lock = None
    try:
        r = resolve(path)
        if not r:
            return 'not-a-repo'
        toplevel, gitdir, commondir = r
        where = toplevel
        key = scope_key(toplevel, gitdir, commondir)
        if not key:
            return 'out-of-scope'
        lock = _lock(gitdir)
        if lock is None:
            log(where, 'busy', 'another snapshot is running')
            return 'busy'
        if not claimed and not due(gitdir, force):
            return 'not-due'
        result, detail = snapshot(toplevel, gitdir, key)
        log(where, result, detail)
        return result
    except Exception as exc:
        kind = type(exc).__name__
        log(where, 'failed', '%s: %s' % (kind, exc))
        return 'failed'
    finally:
        if lock is not None:
            _unlock(lock)


def maybe(path, force=False):
    """The hooks' entry point: cheap checks inline, the snapshot itself in a detached process.
    Returns the worktree a snapshot was started (or run) for, else None. Never raises."""
    if os.environ.get('WIP_SNAPSHOT_OFF') == '1':
        return None
    try:
        r = resolve(path)
        if not r:
            return None
        toplevel, gitdir, commondir = r
        if not scope_key(toplevel, gitdir, commondir):
            return None
        if not due(gitdir, force):          # claims the interval here, so one tool call spawns one run
            return None
        if os.environ.get('WIP_SNAPSHOT_SYNC') == '1':
            run(toplevel, force, claimed=True)
            return toplevel
        args = [sys.executable or 'python3', os.path.abspath(__file__), 'run', toplevel, '--claimed']
        devnull = subprocess.DEVNULL
        subprocess.Popen(args, stdin=devnull, stdout=devnull, stderr=devnull, close_fds=True,
                         start_new_session=True, cwd=toplevel, env=git_env())
        return toplevel
    except Exception as exc:
        kind = type(exc).__name__
        log(path, 'failed', 'spawn %s: %s' % (kind, exc))
        return None


def main(argv):
    if len(argv) < 2 or argv[0] not in ('run', 'maybe'):
        print(__doc__.split('CLI')[1] if 'CLI' in __doc__ else __doc__, file=sys.stderr)
        return 2
    force = '--force' in argv[2:]
    if argv[0] == 'run':
        print(run(os.path.abspath(argv[1]), force, claimed='--claimed' in argv[2:]))
    else:
        print(maybe(os.path.abspath(argv[1]), force) or '')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
