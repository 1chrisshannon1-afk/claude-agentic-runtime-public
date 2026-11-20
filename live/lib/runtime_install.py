"""runtime_install: install origin/master's live/ into ~/.claude (CAR-3, plan revision 3 with A16-A21).

The command is live/bin/runtime-install (installed: ~/.claude/bin/runtime-install). It takes no --repo and no
--target (A6): the repo is the registered CAR checkout and the target is ~/.claude. Tests call install() and
check_pin() through this module, never through the command line, so the shipped command has no test switch.

Exit codes: 0 ok, 2 usage or not the registered repo, 10 dirty tree, 11 HEAD is not the fetched origin/master (or the
fetch failed), 12 a bad path, 13 a symlink, 14 lock held, 15 drift in the target, 16 staging mismatch, 17 a smoke
check failed (everything rolled back), 18 a crashed run was resolved (re-run to install), 19 interrupted by SIGTERM or
SIGHUP before the commit point (everything rolled back).

Order of one install:
  1. Refusals, before any write, in --dry-run too: (a) dirty tree; (b) the fetch fails or HEAD is not what it fetched;
     (c) a MANIFEST path, or a path the install record would delete, that is absolute, has `..`, normalises outside
     the target or has a parent whose realpath leaves it; (c') such a path that is not ours by
     live/lib/owned_paths.py (package-listed, Never-listed, reserved, outside the owned folders: so settings.json is
     never written or deleted); (d) a target file or a parent inside the
     target that is a symlink (the one exception: --adopt-links on the first install, below).
  2. The lock: flock on <target>/state/runtime-install/lock, waiting up to LOCK_WAIT seconds, then exit 14. A dead
     holder's lock is released by the kernel; the file stays by design.
  3. Resume: every `in-progress` journal from a crashed run is first checked whole, held to the forward install's
     rules (A28, A30; check_journal): paths canonical, in MANIFEST's spelling, clean, inside the target and owned;
     every restore or re-creation from a backup whose bytes have a sha a reviewed MANIFEST, BASELINE or REBASED line
     named for that path (reviewed_set: every such line reachable from HEAD; a REBASED sha is an in-place sha git may
     never have held), hooked paths included; a link only on an adopt entry of a journal with no previous record, whose link text equals the prefix
     path <agents prefix>/<same name> (A30.10: raw text, never normalised or resolved); no mode bit outside 0o777;
     every backup inside the journal's own attempt folder, no level of which is a symlink or a non-folder (lstat,
     A30 check 9); the previous record passing the record's own checks; and no claim of "no previous record" while a
     record that is not the journal's own is on disk (check 8). Any failure refuses with exit 12 and writes nothing;
     a person decides (D-153). A checked journal is marked done when the record on disk hashes to the digest the
     journal stored before any write (A26: the record is the commit point), else rolled back. Either way: report,
     exit 18 (exit 12 when the rollback left an entry in place, below). Resume needs the network: it runs after
     step 1's fetch.
  4. Staging: `git archive HEAD live/` into <target>/state/runtime-install/stage-<attempt>/ (a temp dir outside the
     target for --dry-run); every MANIFEST sha is verified there, and a missing or extra file exits 16.
  5. The drift rule (A3, A16, A17, A20, A21). Per MANIFEST path, base = the record's `sha` for it (BASELINE's on the
     first install; REBASED's for a path a lane rebased since the record):
       target == incoming                         accept (no write unless the mode differs)
       target absent, no base                     add
       target absent, incoming == base            hold, deleted in place  (record: held null)
       target absent, incoming != base            refuse
       target present, no base                    refuse (made in place and by a lane, differently)
       incoming == base, target != base           hold, edited in place   (record: held <live sha>)
       incoming != base, target == base           replace
       incoming != base, target not in {base, incoming}   refuse
     Any refusal exits 15 listing every path, writing nothing. An owned file in the target that is in neither
     MANIFEST nor the record is reported `unrecorded:` on the first install (A20) and refused on every later one.
     Tombstones (recorded paths gone from MANIFEST) are deleted only when unchanged since the record; the first
     install deletes nothing; a path settings.json references is never deleted (exit 12).
  6. Journal and backups in <target>/backups/runtime-install/<sha>/<UTC timestamp>/ (A13): every replaced or deleted
     file is backed up (a link as a link) and fsynced, the previous record is kept, the journal is held to the same
     whole check a resume applies (A30.10: check_journal, before it is first written; a refusal removes the attempt
     folder and exits 12 with nothing written), then the journal says `in-progress`. Writes are atomic (temp file
     in the same folder, fsync, chmod, os.replace): everything outside hooks/ first, then tombstones, then hooks/.
     Just before each write the target is hashed again (A5, A21): a replaced file must still match its backup's sha,
     an add's path must still be absent; a mismatch rolls back (exit 15). Known limit: an edit landing between that
     re-hash and os.replace is lost silently.
  7. Smoke checks on the installed files: py_compile (bytecode to a temp dir), `bash -n`, JSON parse, every
     live/SMOKE line with {root} set to the target (each in its own session, its whole process group killed on any
     exception, a timeout included, so no grandchild runs on while a rollback restores files), and every
     settings.json hook command path inside the target exists. Until the record is written (step 8), ~/.claude
     holds the new files beside the old record: mixed generations for the whole smoke run, which may be minutes (a
     SMOKE line may run 900 s), not a few seconds (L2). A failure rolls back everything: each replaced or deleted file restored byte-equal with its mode less
     group and other write (A30), an adopted file as its link, each added file removed, the previous record
     restored; exit 17. The in-memory journal passes the same whole check first (A30, defence in depth).
     Tombstones are deleted only when their bytes are a reviewed version of them (A30 check 7).
  Path identity (plan revision 4, A22-A28). Every comparison is in canonical form (owned_paths.canon). MANIFEST,
  BASELINE, REBASED, record and journal paths must be canonical and name each file once, in one spelling across
  every list (exit 12). In plan(), before any hash, and again just before each write, the disk is asked for each
  target's own name (F_GETPATH under O_NOFOLLOW_ANY; an adopt op opens the link itself with O_SYMLINK): a name that
  differs from the planned path, a package, vendored, leftover or protected path, a directory, a hooked path
  (deletes), or an inode of any of those is refused (exit 12; a symlink on the path, 13). An add's nearest existing
  folder must be spelt exactly as planned, and no entry of its parent may share its canon. A delete is refused when
  its path appears anywhere in settings.json or settings.local.json on a token boundary (A27). Inside a rollback a
  refused entry is left as found and reported, the rest restored, the journal stays in-progress, exit 12; this
  includes an add that settings.json already names. A name under an owned folder that is not canonical is reported
  `noncanonical:` and refuses. Elsewhere than macOS (no F_GETPATH) realpath stands in, a weaker check.
  8. The commit point: the record <target>/state/runtime-install/installed.json, written atomically:
     {sha, repo, installed_at, attempt, files: {path: {"sha": ...} or {"sha": base, "held": <live sha or null>}}}.
     Then the journal is marked done and attempts beyond the last KEEP_ATTEMPTS are pruned (never an in-progress one).
     A30 check 9: the attempt folder backups/runtime-install/<sha>/<timestamp>/ is checked level by level with lstat
     before the first write, and prune walks with lstat, never through a link: a symlink or non-folder level refuses
     the install before any write (exit 12), or, elsewhere under backups/runtime-install, the prune (the install
     stands, nothing is removed, exit 12). The prune also removes state/runtime-install/stage-* folders other than
     this run's (a killed run's staging), under the lock, by the same lstat rule (L3).
  Signals (A31.3, M1). From just before the journal is first written until the commit point, SIGTERM and SIGHUP
  raise InstallInterrupted (a BaseException, so no `except OSError` or `except Exception` swallows it): everything
  is rolled back and the run exits 19, "interrupted by <signal>: rolled back". The first signal disarms the
  handlers; they are disarmed too at the start of every rollback and just before the record is written, so a signal
  then is only recorded: the rollback or the commit finishes, and the exit names the signal. After the commit point
  the previous handlers are back, so a signal there never undoes a committed install (the next run marks its journal
  done, step 3). A SIGHUP ignored by the caller (nohup) stays ignored. Python runs a handler between bytecodes, so an
  os.replace is never split; a signal between mkstemp and the write in _atomic_write can leave one dot-named
  `.runtime-install-*` temp file, which is not an owned path (owned_paths ignores dot-names) and is not removed. A
  SIGKILL cannot be caught: the journal stays in-progress, runtime-mirror reports `crashed install: run
  runtime-install`, and the next run rolls it back (exit 18).
  --dry-run with an in-progress journal (L3) takes one non-blocking probe of the lock (lock_probe) and writes
  nothing: lock held, "an install is running" (exit 14); a journal a real run would refuse, exit 12; otherwise "a
  crashed install is in progress: a real run would roll it back first" (exit 18).

--adopt-links (first install only; refused once a record exists): a target that is a symlink is replaced by a regular
file only when it is an agents/ path whose link text equals the prefix path <agents prefix>/<same name>
(~/Code/claude-agentic-runtime/agents/<name>), compared as raw text with no normalisation and no resolving (A30.10),
and its content equals the base or the incoming sha. A link spelt with `..`, `.`, `//`, a relative path or through
another symlinked folder is refused (exit 13), an honest one too: the real agent links are spelt exactly so. Nothing
is written through a link; on rollback the link is restored as a link, under the same text rule, and only when the
file holds a reviewed version.

Threat model (plan revision 5, A30; reworded in CAR-3 plan A31 round 2). The installer fails safe on stale or
accidental state. The coordinator cannot write backups/ or state/runtime-install through any command form its guard
models (hooks/coordinator-guard.py, protected_dirs and allowed_dirs). CAR-10's open escapes (B1-B4: xxd, curl -w,
sort and uniq output operands, and a `-`-led file name after the first operand) let it write wherever a same-user
writer can, the installer's own code included, so until CAR-10 lands the installer's protection against the
coordinator is the guard's, not the installer's own. It does not defend against a same-user writer, who can already
edit ~/.claude/hooks/* directly; like the guards, it is a guardrail, not a sandbox. Within that, and only while the
installer's own code (lib/runtime_install.py, bin/runtime-install) is intact, a forged journal or record written by
another session of the same user can at most: set an owned file, hooked or not, to a
version of it whose sha reviewed git recorded; remove an owned file whose current bytes are such a version; on a first
install only, create a link from an agents/ path to the same-named file under ~/Code/claude-agentic-runtime/agents/;
restore a previous record that passes the record's checks; remove an owned folder that is empty (an add's
created_dirs); and stop every later install (exit 12) until a person reads the disk and clears it. It can never write
unreviewed bytes into an owned file, a link anywhere else, or a mode with setuid, setgid, or group or other write, and
it never makes the prune or the backups follow a link out of backups/runtime-install (check 9).
"""
import datetime
import errno
import fcntl
import glob
import json
import os
import pwd
import py_compile
import re
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import unicodedata

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import owned_paths as op  # noqa: E402

OK, USAGE, DIRTY, HEAD, BADPATH, SYMLINK, LOCKED, DRIFT, STAGE, SMOKE, RESUMED = 0, 2, 10, 11, 12, 13, 14, 15, 16, 17, 18
INTERRUPTED = 19
LOCK_WAIT = 10.0
KEEP_ATTEMPTS = 5
STATE_REL = os.path.join("state", "runtime-install")
BACKUP_REL = os.path.join("backups", "runtime-install")
REAL_HOME = pwd.getpwuid(os.getuid()).pw_dir
AGENTS_PREFIX = os.path.join(REAL_HOME, "Code", "claude-agentic-runtime", "agents")
# A hook command's path under ~/.claude, in any spelling of `.claude`, with `$HOME` or `${HOME}` bare or quoted (A27).
# The path comes back as the command spells it (the smoke check opens it); identity is judged by canon.
HOOK_PATH = re.compile(r"(?:~|\"?\$HOME\"?|\"?\$\{HOME\}\"?)/\.claude/([^\s;'\"|&)<>]+)", re.IGNORECASE)
# The characters that end a path token in settings text (A27), so `bin/x` never matches inside `bin/x-y`.
TOKEN_SEP = frozenset("/\\ \t\r\n'\";|&()<>=:,`${}[]*")
O_NOFOLLOW_ANY = getattr(os, "O_NOFOLLOW_ANY", 0)
O_SYMLINK = getattr(os, "O_SYMLINK", None)
HAVE_GETPATH = hasattr(fcntl, "F_GETPATH")


class Refused(Exception):
    def __init__(self, code, lines):
        self.code = code
        self.lines = [lines] if isinstance(lines, str) else list(lines)
        super().__init__("; ".join(self.lines))


class _Moved(Exception):
    """A target changed between the drift check and its write (A5): roll back."""


class _SmokeFailed(Exception):
    pass


class _DiskRefused(Exception):
    """A24's check just before a write refused it: roll back, exit with its code."""

    def __init__(self, code, reason):
        super().__init__(reason)
        self.code, self.reason = code, reason


class InstallInterrupted(BaseException):
    """SIGTERM or SIGHUP during _apply, before the commit point (A31.3, M1). A BaseException, so smoke()'s
    `except (OSError, TimeoutExpired)` and the post-commit `except Exception` cannot swallow it: it reaches the
    rollback."""

    def __init__(self, name):
        super().__init__("interrupted by %s" % name)
        self.name = name


class _Signals:
    """SIGTERM and SIGHUP while _apply writes (A31.3). Armed, the first signal raises InstallInterrupted and disarms;
    disarmed, a signal is only recorded (`got`, the first one's name) and the code carries on. A SIGHUP the caller
    ignored (a nohup run) stays ignored. signal.signal works only in the main thread: elsewhere nothing is installed,
    and a signal does what it did before."""
    SIGNALS = (signal.SIGTERM, signal.SIGHUP)

    def __init__(self):
        self.armed, self.got, self.old = False, None, {}

    def _handle(self, signum, _frame):
        self.got = self.got or signal.Signals(signum).name
        if self.armed:
            self.armed = False
            raise InstallInterrupted(signal.Signals(signum).name)

    def arm(self):
        self.armed = True                 # before the handlers, so a signal the moment one is installed still raises
        for sig in self.SIGNALS:
            try:
                old = signal.getsignal(sig)
                if sig == signal.SIGHUP and old == signal.SIG_IGN:
                    continue
                signal.signal(sig, self._handle)
                self.old[sig] = old
            except ValueError:            # not the main thread
                pass

    def disarm(self):
        self.armed = False

    def restore(self):
        while self.old:
            sig, old = self.old.popitem()
            signal.signal(sig, old if old is not None else signal.SIG_DFL)


# ---------------------------------------------------------------------------------------------- the pin (A19)
def parse_remote(url):
    """(host, owner, repo) from an https, ssh or scp-style remote URL, a trailing .git dropped; None if unparsable."""
    url = url.strip()
    m = (re.match(r"^(?:https?|ssh|git)://(?:[^@/]+@)?([^/:]+)(?::\d+)?/([^/]+)/([^/]+?)(?:\.git)?/?$", url)
         or re.match(r"^(?:[^@/]+@)?([^/:]+):([^/]+)/([^/]+?)(?:\.git)?/?$", url))
    if not m:
        return None
    return m.group(1).lower(), m.group(2).lower(), m.group(3).lower()


def check_pin(repo_path, origin_url, car_json):
    """Raise Refused(USAGE) unless repo_path is the registered CAR checkout and origin is its registered GitHub repo."""
    gh = car_json.get("github") or {}
    want = (str(gh.get("host", "")).lower(), str(gh.get("owner", "")).lower(), str(gh.get("repo", "")).lower())
    got = parse_remote(origin_url or "")
    if not all(want) or got != want:
        raise Refused(USAGE, "origin %r is not the registered repo %s/%s/%s" % (origin_url, *want))
    checkout = car_json.get("checkout")
    if not checkout or os.path.realpath(os.path.expanduser(checkout)) != os.path.realpath(repo_path):
        raise Refused(USAGE, "%s is not the registered CAR checkout (%s)" % (repo_path, checkout))


# --------------------------------------------------------------------------------------------------- helpers
def _git(repo, *args, binary=False):
    return subprocess.run(["git", "-C", repo] + list(args), capture_output=True, text=not binary)


def _now():
    return datetime.datetime.now(datetime.timezone.utc)


def _fsync_dir(path):
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _atomic_write(path, data, mode):
    """Write data to path atomically with mode: temp file in the same folder, fsync, chmod, os.replace."""
    d = os.path.dirname(path)
    fd, tmp = tempfile.mkstemp(prefix=".runtime-install-", dir=d)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    _fsync_dir(d)


def _atomic_link(path, link_target):
    d = os.path.dirname(path)
    tmp = os.path.join(d, ".runtime-install-link-%d" % os.getpid())
    if os.path.lexists(tmp):
        os.unlink(tmp)
    os.symlink(link_target, tmp)
    os.replace(tmp, path)
    _fsync_dir(d)


def _remove(path):
    os.unlink(path)
    _fsync_dir(os.path.dirname(path))


def _sha_or_none(path):
    return op.sha256_file(path) if os.path.exists(path) else None


def _read_json(path):
    try:
        with open(path) as f:
            return json.load(f)
    except FileNotFoundError:
        return None


def _write_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    _atomic_write(path, (json.dumps(obj, indent=1, sort_keys=True) + "\n").encode(), 0o644)


def record_path(target):
    return os.path.join(target, STATE_REL, "installed.json")


# ---------------------------------------------------------------------------------------- step 1: refusals
def _git_file(repo, rel):
    p = _git(repo, "show", "HEAD:" + rel, binary=True)
    return p.stdout.decode() if p.returncode == 0 else None


def check_repo(repo, fetch=True):
    """(a) and (b). Returns HEAD's sha."""
    p = _git(repo, "status", "--porcelain")
    if p.returncode != 0:
        raise Refused(DIRTY, "cannot read the repo's status: %s" % p.stderr.strip()[:200])
    if p.stdout.strip():
        raise Refused(DIRTY, ["the repo has uncommitted changes:"] + p.stdout.splitlines()[:20])
    head = _git(repo, "rev-parse", "HEAD").stdout.strip()
    if fetch:
        f = _git(repo, "fetch", "--quiet", "origin", "master")
        if f.returncode != 0:
            raise Refused(HEAD, "git fetch origin master failed: %s" % f.stderr.strip()[:200])
        fetched = _git(repo, "rev-parse", "FETCH_HEAD").stdout.strip()
        if head != fetched:
            raise Refused(HEAD, "HEAD %s is not the fetched origin/master %s" % (head[:12], fetched[:12]))
    return head


def agent_link_text(rel, link_prefix):
    """The one link text an agents/ path may carry to be adopted or restored (A30.10): <prefix>/<same name>, exactly as
    the real agent links are spelt (readlink on all 48 matched it). Compared as raw text, never normalised or resolved:
    a link spelt with `..`, `.`, `//`, a relative path or another symlinked folder is not this link."""
    return os.path.join(link_prefix, os.path.basename(rel))


def _link_adoptable(path, rel, base_sha, incoming_sha, link_prefix):
    """--adopt-links: the link at path is adopted only when it is an agents/ path whose link text is exactly
    agent_link_text (A30.10, the same rule rollback's _link_ok holds), names a regular file, and that file's content,
    hashed through the path, is the base or the incoming sha."""
    if not rel.startswith("agents/"):
        return False
    try:
        if os.readlink(path) != agent_link_text(rel, link_prefix):
            return False
    except OSError:
        return False
    if not os.path.isfile(path):
        return False
    return op.sha256_file(path) in {s for s in (base_sha, incoming_sha) if s}


def check_paths(target, paths, package):
    """(c), (c') and the parent half of (d) for every MANIFEST path, and for every path the install record would
    delete (plan() prefixes those refusal lines with the record's location)."""
    root = os.path.realpath(target)
    bad, links = [], []
    for rel in paths:
        if not isinstance(rel, str) or not rel or os.path.isabs(rel) or ".." in rel.split("/") or "\\" in rel:
            bad.append("%s: not a clean relative path" % (rel,))
            continue
        full = os.path.normpath(os.path.join(root, rel))
        if not full.startswith(root + os.sep):
            bad.append("%s: normalises outside the target" % rel)
            continue
        d = os.path.dirname(full)
        while d != root and d.startswith(root + os.sep):
            if os.path.lexists(d):
                if not os.path.realpath(d).startswith(root + os.sep):
                    bad.append("%s: parent %s resolves outside the target" % (rel, os.path.relpath(d, root)))
                    break
                if os.path.islink(d):
                    links.append("%s: parent %s is a symlink" % (rel, os.path.relpath(d, root)))
                    break
            d = os.path.dirname(d)
        if not op.is_owned_rule(rel, package):
            bad.append("%s: not an owned path (package-listed, Never-listed, reserved or outside the owned folders)"
                       % rel)
    if bad:
        raise Refused(BADPATH, bad)
    if links:
        raise Refused(SYMLINK, links)


# ------------------------------------------------------------------------------------------ settings (A8 ME)
def settings_hook_paths(target):
    """Relative paths inside the target that a settings.json hook command names, as the command spells them (A27:
    `.claude` in any case, `$HOME` and `${HOME}` bare or quoted, an absolute path matched in canonical form)."""
    data = _read_json(os.path.join(target, "settings.json")) or {}
    out = set()
    root = os.path.realpath(target)
    croot = op.canon(root) + "/"
    for entries in (data.get("hooks") or {}).values():
        for entry in entries or []:
            for h in entry.get("hooks") or []:
                cmd = unicodedata.normalize("NFC", h.get("command") or "")
                out.update(m.group(1) for m in HOOK_PATH.finditer(cmd))
                for tok in re.findall(r"[^\s;'\"|&)<>]+", cmd):
                    if tok.startswith(root + os.sep):
                        out.add(os.path.relpath(tok, root))
                    elif op.canon(tok).startswith(croot):                  # the root in another spelling
                        out.add(op.canon(tok)[len(croot):])
    return out


def _strings(obj):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for k, v in obj.items():
            yield k
            yield from _strings(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _strings(v)


def hooked_index(target):
    """(canonical hook paths, canonical settings strings) from settings.json and settings.local.json (A27). A settings
    file that exists but is not JSON refuses (exit 12): with it unread, no delete is safe (fail closed)."""
    texts = []
    for name in ("settings.json", "settings.local.json"):
        path = os.path.join(target, name)
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except FileNotFoundError:
            continue
        except (OSError, ValueError) as e:
            raise Refused(BADPATH, "%s cannot be read (%s): no delete is safe while it is unread" % (name, e))
        for s in _strings(data):
            c = op.canon(s)
            while True:                                   # `a//b` and `a/./b` name a/b on the disk
                n = re.sub(r"/\.(?=/)", "", re.sub(r"/{2,}", "/", c))
                if n == c:
                    break
                c = n
            texts.append(c)
    try:
        paths = {op.canon(p) for p in settings_hook_paths(target)}
    except ValueError:
        paths = set()
    return paths, texts


def is_hooked(rel, index):
    """True when rel's canonical form is a hook path, or appears anywhere in the canonical settings text on a path-token
    boundary (A27, fail closed)."""
    paths, texts = index
    c = op.canon(rel)
    if c in paths:
        return True
    for s in texts:
        i = s.find(c)
        while i >= 0:
            before = s[i - 1] if i else "/"
            after = s[i + len(c)] if i + len(c) < len(s) else "/"
            if before in TOKEN_SEP and after in TOKEN_SEP:
                return True
            i = s.find(c, i + 1)
    return False


# ------------------------------------------------------------------------------ A24: ask the disk before writing
def _getpath_fd(fd):
    return fcntl.fcntl(fd, fcntl.F_GETPATH, b"\0" * 1024).rstrip(b"\0").decode("utf-8", "surrogateescape")


def root_spelling(target):
    """The target root as the disk spells it: F_GETPATH, which (unlike realpath) does not keep the case as typed.
    Elsewhere than macOS: realpath (the PR states the weaker check)."""
    if not HAVE_GETPATH:
        return os.path.realpath(target)
    fd = os.open(target, os.O_RDONLY)
    try:
        return _getpath_fd(fd)
    finally:
        os.close(fd)


def disk_name(root, path, link=False):
    """(path relative to root as the disk spells it, NFC; its lstat). link: open the symlink itself (O_SYMLINK, for an
    adopt op); otherwise O_NOFOLLOW and O_NOFOLLOW_ANY, so a symlink anywhere on the path raises ELOOP. Raises OSError
    (FileNotFoundError when absent)."""
    if link and O_SYMLINK is not None:
        flags = os.O_RDONLY | O_SYMLINK
    else:
        # O_NOFOLLOW_ANY (no symlink anywhere on the path, the last component included) where the system has it; the
        # kernel refuses it combined with O_NOFOLLOW (EINVAL), so it is one or the other.
        flags = os.O_RDONLY | ((O_NOFOLLOW_ANY or os.O_NOFOLLOW) if not link else os.O_NOFOLLOW)
    fd = os.open(path, flags)
    try:
        st = os.fstat(fd)
        disk = _getpath_fd(fd) if HAVE_GETPATH else os.path.join(os.path.realpath(os.path.dirname(path)),
                                                                 os.path.basename(path))
    finally:
        os.close(fd)
    return unicodedata.normalize("NFC", os.path.relpath(disk, root)), st


def protected_inodes(target, package, hook_paths):
    """({(st_dev, st_ino)} of every existing package, vendored, leftover or protected path; the same for every hooked
    path), from lstat. Built once per plan() and once per rollback; each op is a lookup, never a sweep (A24)."""
    prot, hooked = set(), set()

    def add(s, path):
        try:
            st = os.lstat(path)
        except OSError:
            return
        s.add((st.st_dev, st.st_ino))

    for rel in package:
        add(prot, os.path.join(target, rel))
    for rel in hook_paths:
        add(hooked, os.path.join(target, rel))
    for top in op.OWNED_DIRS + ("backups", "state/runtime-install"):
        base = os.path.join(target, top)
        for dirpath, dirs, files in os.walk(base):
            for name in dirs + files:
                full = os.path.join(dirpath, name)
                rel = "/".join(os.path.relpath(full, target).split(os.sep))
                if (top not in op.OWNED_DIRS or op.excluded_component(rel) or op.vendored(rel) or op.protected(rel)
                        or op.in_package(rel, package)):
                    add(prot, full)
    return prot, hooked


def disk_check(ctx, rel, kind):
    """A24, for an existing target about to be deleted (kind "delete"), replaced ("write") or adopted ("adopt").
    Returns None when the disk agrees, "missing" when it is absent, else (exit code, reason)."""
    path = os.path.join(ctx["target"], rel)
    try:
        disk, st = disk_name(ctx["root"], path, link=(kind == "adopt"))
    except FileNotFoundError:
        return "missing"
    except OSError as e:
        if e.errno == errno.ELOOP:
            return SYMLINK, "%s: is a symlink, or has one on its path" % rel
        return BADPATH, "%s: cannot be opened to read its name on the disk (%s)" % (rel, e.strerror)
    if stat.S_ISDIR(st.st_mode):
        return BADPATH, "%s: is a directory; the installer writes and deletes files only" % rel
    if disk != rel:
        return BADPATH, "%s: the disk names it %r; %s" % (rel, disk, op.RENAME_FIX)
    if not op.is_owned_rule(disk, ctx["package"]):
        return BADPATH, "%s: on the disk this is a package, vendored, leftover or protected path" % rel
    if kind == "delete" and is_hooked(disk, ctx["hooked"]):
        return BADPATH, "%s: settings.json references it; it is not deleted" % rel
    ino = (st.st_dev, st.st_ino)
    if ino in ctx["inodes"] or (kind == "delete" and ino in ctx["hooked_inodes"]):
        return BADPATH, "%s: the same file (inode) as a package, vendored, leftover, protected or hooked path" % rel
    return None


def add_check(ctx, rel):
    """A24 for an add (a new file, or a deleted file restored): the nearest existing ancestor must be a folder the disk
    spells exactly as planned, and no entry of the parent may share the new name's canon. None or (code, reason)."""
    target = ctx["target"]
    if os.path.lexists(os.path.join(target, rel)):
        return DRIFT, "%s: appeared before its write" % rel
    parts = rel.split("/")
    i = len(parts) - 1
    while i > 0 and not os.path.lexists(os.path.join(target, *parts[:i])):
        i -= 1
    if i > 0:
        anc = "/".join(parts[:i])
        try:
            disk, st = disk_name(ctx["root"], os.path.join(target, anc))
        except OSError as e:
            if e.errno == errno.ELOOP:
                return SYMLINK, "%s: folder %s is a symlink, or has one on its path" % (rel, anc)
            return BADPATH, "%s: folder %s cannot be read (%s)" % (rel, anc, e.strerror)
        if not stat.S_ISDIR(st.st_mode):
            return BADPATH, "%s: %s is not a folder" % (rel, anc)
        if disk != anc:
            return BADPATH, "%s: the disk names its folder %r, not %r; %s" % (rel, disk, anc, op.RENAME_FIX)
        if not op.is_owned_rule("/".join([disk] + parts[i:]), ctx["package"]):
            return BADPATH, "%s: on the disk this is not an owned path" % rel
        if i == len(parts) - 1:
            want = op.canon(parts[-1])
            for name in os.listdir(os.path.join(target, anc)):
                if op.canon(unicodedata.normalize("NFC", name)) == want:
                    return BADPATH, "%s: the folder already holds %r, the same name on the disk; %s" % (
                        rel, name, op.RENAME_FIX)
    return None


def disk_context(target, package):
    """What A24 needs, read once: root spelling, package, settings index and the inode sets."""
    hooked = hooked_index(target)
    try:
        hook_paths = settings_hook_paths(target)
    except ValueError:
        hook_paths = set()
    prot, hooked_inodes = protected_inodes(target, package, hook_paths)
    return {"target": target, "root": root_spelling(target), "package": package, "hooked": hooked,
            "inodes": prot, "hooked_inodes": hooked_inodes}


# --------------------------------------------------------------------------------------------- step 4: stage
def stage(repo, dest, manifest):
    """Extract HEAD's live/ into dest and verify it against MANIFEST. Returns dest/live."""
    p = subprocess.run(["git", "-C", repo, "archive", "--format=tar", "HEAD", "live/"], capture_output=True)
    if p.returncode != 0:
        raise Refused(STAGE, "git archive failed: %s" % p.stderr.decode("utf-8", "replace").strip()[:200])
    tar_path = os.path.join(dest, "live.tar")
    with open(tar_path, "wb") as f:
        f.write(p.stdout)
    with tarfile.open(tar_path) as t:
        kw = {"filter": "data"} if hasattr(tarfile, "data_filter") else {}
        t.extractall(dest, **kw)
    os.unlink(tar_path)
    live = os.path.join(dest, "live")
    problems = []
    listed = set()
    for _mode, sha, rel in manifest:
        listed.add(rel)
        path = os.path.join(live, rel)
        if not os.path.isfile(path) or os.path.islink(path):
            problems.append("%s: missing from the staged tree" % rel)
        elif op.sha256_file(path) != sha:
            problems.append("%s: staged sha differs from MANIFEST" % rel)
    for dirpath, _dirs, files in os.walk(live):
        for name in files:
            rel = "/".join(os.path.relpath(os.path.join(dirpath, name), live).split(os.sep))
            if rel not in listed and not op.is_reserved(rel):
                problems.append("%s: staged but not in MANIFEST" % rel)
    if problems:
        raise Refused(STAGE, problems)
    return live


# -------------------------------------------------------------------------------------- step 5: drift rule
def check_record(target, record, manifest_paths, baseline, rebased, package):
    """The install record is state on disk, not a trusted input (round 2 B5, A23). Every `files` key is checked like a
    MANIFEST path before anything is planned: canonical form, no two keys one file, one spelling of each file across
    MANIFEST, BASELINE, REBASED and the record, folder prefixes spelt alike, clean, inside the target and owned. A bad
    key refuses the install (exit 12) naming the record; the record is never repaired automatically."""
    if record is None:
        return {}
    files = record.get("files") if isinstance(record, dict) else None
    try:
        if not isinstance(files, dict):
            raise Refused(BADPATH, "`files` is not an object")
        bad = ["%s: entry is not {\"sha\": <sha256>, ...}" % k for k, v in files.items()
               if not isinstance(v, dict) or not isinstance(v.get("sha"), str) or not op._SHA.match(v["sha"])
               or ("held" in v and v["held"] is not None and not (isinstance(v["held"], str)
                                                                   and op._SHA.match(v["held"])))]
        if bad:
            raise Refused(BADPATH, bad)
        try:
            op.check_list(list(files), "record")
            op.check_spellings(manifest_paths, {"BASELINE": list(baseline), "REBASED": list(rebased),
                                                "record": list(files)})
        except op.PathFormError as e:
            raise Refused(BADPATH, str(e))
        check_paths(target, sorted(files), package)
    except Refused as e:
        raise Refused(BADPATH, ["install record %s: %s" % (os.path.relpath(record_path(target), target), line)
                                for line in e.lines]
                      + ["a person checks the record and removes or repairs that entry before installing again"])
    return files


def plan(target, manifest, baseline, rebased, record, package, adopt_links, link_prefix, reviewed):
    """{"ops": [(action, rel, mode, incoming, target sha seen)], "files": {rel: entry}, "report": [...],
    "tombstones": [(rel, sha seen)], "ctx": the A24 context}.
    Raises Refused(BADPATH / SYMLINK / DRIFT) before anything is written. Every path is asked of the disk (A24) before
    it is hashed, so --dry-run reports every refusal and a directory never reaches sha256_file. reviewed is
    reviewed_set(repo): a tombstone is deleted only when its bytes are a version of it reviewed git held (A30 check 7),
    so a forged record never deletes an owned file that was never reviewed."""
    incoming = {rel: (mode, sha) for mode, sha, rel in manifest}
    recorded = check_record(target, record, list(incoming), baseline, rebased, package)
    rec_c, base_c, reb_c = op.by_canon(recorded), op.by_canon(baseline), op.by_canon(rebased)
    ctx = disk_context(target, package)
    ops, files, report, refuse, links, bad = [], {}, [], [], [], []

    def judged(res):
        if res is None or res == "missing":
            return False
        (links if res[0] == SYMLINK else bad).append(res[1])
        return True

    for rel in sorted(incoming):
        mode, inc = incoming[rel]
        c = op.canon(rel)
        if record is not None:
            base = rec_c[c]["sha"] if c in rec_c else None
        else:
            base = base_c.get(c)
        path = os.path.join(target, rel)
        is_link = os.path.islink(path)
        if os.path.lexists(path):
            adopt = is_link and adopt_links and record is None
            if judged(disk_check(ctx, rel, "adopt" if adopt else "write")):
                continue
        # A16: a merged rebase installs. The line is the base only while the target still holds the rebased sha:
        # once an install has written the merged copy, an old committed line would otherwise make every later
        # change to the file look like an edit in place (review round 1).
        if c in reb_c and not (c in rec_c and rec_c[c].get("sha") == inc) \
                and not is_link and _sha_or_none(path) == reb_c[c]:
            base = reb_c[c]
        if is_link:
            if not adopt_links or record is not None or not _link_adoptable(path, rel, base, inc, link_prefix):
                links.append("%s: is a symlink" % rel)
                continue
        t = _sha_or_none(path)
        if is_link:
            ops.append(("adopt", rel, mode, inc, t))
            files[rel] = {"sha": inc}
        elif t == inc:
            if (os.stat(path).st_mode & 0o777) != mode:
                ops.append(("replace", rel, mode, inc, t))      # same bytes, new mode
            files[rel] = {"sha": inc}
        elif t is None:
            if base is None:
                if judged(add_check(ctx, rel)):
                    continue
                ops.append(("add", rel, mode, inc, None))
                files[rel] = {"sha": inc}
            elif inc == base:
                files[rel] = {"sha": base, "held": None}
                report.append("held: %s (deleted in place)" % rel)
            else:
                refuse.append("%s: deleted in place, and this install changes it" % rel)
        elif base is None:
            refuse.append("%s: exists in place, but the base has no such file" % rel)
        elif inc == base:
            files[rel] = {"sha": base, "held": t}
            report.append("held: %s (edited in place, installed %s)" % (rel, base[:12]))
        elif t == base:
            ops.append(("replace", rel, mode, inc, t))
            files[rel] = {"sha": inc}
        else:
            refuse.append("%s: edited in place since the base %s" % (rel, base[:12]))
    # Tombstones: record keys minus MANIFEST, in canonical form (A22). Each passed check_record; each is asked of the
    # disk before it is hashed: the disk's own spelling must be the recorded one, owned, not hooked, not a protected
    # inode (A24). A missing tombstone is not deleted.
    inc_c = {op.canon(r) for r in incoming}
    tombstones = []
    for rel in sorted(k for k in recorded if op.canon(k) not in inc_c):
        path = os.path.join(target, rel)
        res = disk_check(ctx, rel, "delete")
        if res == "missing":
            continue
        if res is not None:
            (links if res[0] == SYMLINK else bad).append(res[1] + (" (tombstone)" if res[0] == SYMLINK else ""))
            continue
        cur = op.sha256_file(path)
        if "held" not in recorded[rel] and cur == recorded[rel]["sha"]:
            if cur in reviewed.get(op.canon(rel), ()):
                tombstones.append((rel, recorded[rel]["sha"]))
            else:                                                        # A30 check 7: only reviewed bytes go
                bad.append("%s: the install record names it for deletion, but its bytes are no version of it that "
                           "reviewed git held (MANIFEST, BASELINE or REBASED history); not deleted: a person checks "
                           "the record" % rel)
        else:
            refuse.append("%s: removed from MANIFEST but edited in place" % rel)
    known = {op.canon(p) for p in list(incoming) + list(recorded)}
    owned, noncanon = op.walk_owned(target, package)
    bad += ["noncanonical: %s (a name not in canonical form under an owned folder; rename it)" % r for r in noncanon]
    for rel in owned:
        if op.canon(rel) not in known:
            if record is None:
                report.append("unrecorded: %s" % rel)               # A20
            else:
                refuse.append("%s: unrecorded owned file (a lane must add it to live/)" % rel)
    if bad:
        raise Refused(BADPATH, bad)
    if links:
        raise Refused(SYMLINK, links)
    if refuse:
        raise Refused(DRIFT, refuse)
    return {"ops": ops, "files": files, "report": report, "tombstones": tombstones, "ctx": ctx}


# --------------------------------------------------------------------------- A30: the reviewed set, the journal rules
REVIEWED_FILES = ("live/MANIFEST", "live/BASELINE", "live/REBASED")


def _reviewed_line(out, name, line):
    """Add one MANIFEST, BASELINE or REBASED line's sha to out[canon(path)]; any other line adds nothing."""
    if name == "live/MANIFEST":
        parts = line.split(" ", 2)
        if len(parts) != 3 or not re.fullmatch(r"[0-7]{3}", parts[0]):
            return
        sha, path = parts[1], parts[2]
    elif name == "live/BASELINE":
        sha, _sep, path = line.partition(" ")
    else:
        path, _sep, sha = line.rpartition(" ")
    if path and op._SHA.match(sha):
        out.setdefault(op.canon(path), set()).add(sha)


def reviewed_set(repo):
    """A30 check 2: {canon(path): {sha256}}, every sha a line of live/MANIFEST, live/BASELINE or live/REBASED gave that
    path in all history reachable from HEAD, HEAD included: each a sha a reviewed MANIFEST, BASELINE or REBASED line
    named. Not every one is content git held: a REBASED line names an in-place sha, which a merged write never commits.
    That is the installed bytes' own domain (stage() checks staged bytes against MANIFEST; a record's sha is always a
    MANIFEST or BASELINE sha). Read with one `git log --full-history -p` in the pinned repo (every parent of a merge,
    the root commit, no replace objects, textconv, external diff or binary attribute; lines split on "\\n" only), plus
    HEAD's own three files. The lookup itself is
    offline; resume() runs after _prepare's fetch, so recovering a crash needs the network. Raises Refused(BADPATH) when
    git cannot read it: with the set unread no journal is trusted (fail closed)."""
    env = dict(os.environ, GIT_NO_REPLACE_OBJECTS="1")
    # --text: a gitattributes -diff/binary rule (core.attributesFile, info/attributes) would print "Binary files
    # differ" instead of the lines; --diff-merges=separate: log.diffMerges could make a merge `diff --cc`.
    p = subprocess.run(["git", "-C", repo, "log", "--full-history", "--diff-merges=separate", "--root", "-p", "--text",
                        "--no-color", "--no-ext-diff", "--no-textconv", "--no-renames", "--src-prefix=a/",
                        "--dst-prefix=b/", "--format=", "HEAD", "--"] + list(REVIEWED_FILES), capture_output=True,
                       env=env)
    if p.returncode != 0:
        raise Refused(BADPATH, "the reviewed history (git log of live/MANIFEST, BASELINE and REBASED) cannot be read: %s"
                      % p.stderr.decode("utf-8", "replace").strip()[:200])
    out, current = {}, None
    for line in p.stdout.decode("utf-8", "surrogateescape").split("\n"):
        if line.startswith("diff --git "):
            current = next((n for n in REVIEWED_FILES if line == "diff --git a/%s b/%s" % (n, n)), None)
        elif current and line.startswith("+") and not line.startswith("+++ "):
            _reviewed_line(out, current, line[1:])
    for name in REVIEWED_FILES:
        s = subprocess.run(["git", "-C", repo, "show", "HEAD:" + name], capture_output=True, env=env)
        if s.returncode == 0:
            for line in s.stdout.decode("utf-8", "surrogateescape").split("\n"):
                _reviewed_line(out, name, line)
    return out


def journal_rules(repo, target, package, link_prefix, manifest=None, baseline=None, rebased=None, reviewed=None):
    """What A30 holds a journal to, read once: the reviewed set, the agents link prefix, the package list, and HEAD's
    MANIFEST paths, BASELINE and REBASED (the previous record is checked against them as check_record checks the
    record). Raises Refused when HEAD's lists or the history cannot be read."""
    if manifest is None:
        manifest = _read_manifest(repo)
        baseline = _read_pairs(repo, "BASELINE", sha_first=True)
        rebased = _read_pairs(repo, "REBASED", sha_first=False)
    return {"reviewed": reviewed_set(repo) if reviewed is None else reviewed, "link_prefix": link_prefix,
            "manifest_paths": [rel for _m, _s, rel in manifest], "baseline": baseline or {}, "rebased": rebased or {},
            "package": package}


def _is_reviewed(rules, rel, digest):
    return digest in rules["reviewed"].get(op.canon(rel), ())


def _restore_mode(old_mode):
    """A30 check 4: a restore never sets setuid or setgid (refused earlier: no bit outside 0o777), nor group or other
    write. This narrows "restored with its mode": a file that was group- or other-writable comes back without it."""
    return old_mode & ~0o022


def _read_backup(attempt_dir, e):
    with open(os.path.join(attempt_dir, e["backup"]), "rb") as f:
        return f.read()


def _link_ok(target, e, link_prefix):
    """A30 check 3 (A30.10): an adopt entry's link is an agents/ path's, and its text equals agent_link_text, compared
    as raw text: no normpath, no realpath. Rollback writes that text, so the text is what is judged, never what it
    resolves to today: `zz/../` (zz later a symlink), `//`, `/./`, a relative spelling and a spelling through another
    symlinked folder are all refused, an honest link spelt that way too (the real agent links are spelt exactly so,
    and _link_adoptable holds the same rule, so the install never adopts a link its rollback would refuse). The sha
    half is not asked: rollback writes a link, not bytes, and the agents file may have moved on since the crash.
    target is unused: the rule needs no folder to resolve against."""
    rel = e["path"]
    return rel.startswith("agents/") and e["link"] == agent_link_text(rel, link_prefix)


def _previous_record(target, attempt_dir, rules):
    """A30 check 7: previous-installed.json's bytes, read once, when they pass the record's own checks (A23, the
    one-spelling rule against HEAD's lists, A26's form: check_record). Raises Refused(BADPATH) or OSError otherwise."""
    with open(os.path.join(attempt_dir, "previous-installed.json"), "rb") as f:
        data = f.read()
    try:
        rec = json.loads(data.decode("utf-8"))
    except ValueError as e:
        raise Refused(BADPATH, "it is not JSON (%s)" % e)
    if not isinstance(rec, dict):
        raise Refused(BADPATH, "it is not a record object")
    check_record(target, rec, rules["manifest_paths"], rules["baseline"], rules["rebased"], rules["package"])
    return data


# ---------------------------------------------------------------------------------------- journal, rollback
def _journal_path(attempt_dir):
    return os.path.join(attempt_dir, "journal.json")


def _write_journal(attempt_dir, journal):
    _write_json(_journal_path(attempt_dir), journal)


def rollback(target, attempt_dir, journal, rules, out=print, ctx=None):
    """Undo one attempt: put back every path this attempt wrote. Judged by content, so it is idempotent and safe
    after a crash: a replaced or adopted path that holds the new bytes is restored from its backup (an adopted path as
    its link); a deleted path that is absent is re-created; an added path that holds the new bytes is removed. A path
    in neither its old nor its new state was changed by someone else: it is left as found and reported. The previous
    record is restored.

    A30: the journal, whether read from disk by resume() or held in memory by the install that wrote it, is first
    checked whole by check_journal (exit 12 on any failure, nothing written). Then, per entry:
      - a restore or re-creation reads its backup once, hashes those bytes, and writes exactly those bytes, only when
        they are a version of that path reviewed git once held (reviewed_set), hooked paths included;
      - the mode written is the journal's old_mode without group or other write (_restore_mode): a file that was
        group- or other-writable is restored without it, and setuid or setgid never comes back (the whole-journal
        check refuses any bit outside 0o777);
      - only an adopt entry restores a link, and only with the link text <agents prefix>/<same name>, exactly
        (_link_ok, A30.10); and only when the file it replaces holds a reviewed version of the path (as check 6 for
        an add: per entry, otherwise left as found and reported);
      - an add is removed only while it holds its new bytes and those bytes are a reviewed version of the path; an add
        the user edited after the crash is left as found and reported, never a refusal of the whole journal;
      - the previous record is written back only when it passes the record's own checks (A23, A26).
    Every write and delete is also asked of the disk (A24, A28). An entry refused here is left as found and reported,
    and the rollback carries on with the rest; "roll back if writing has started" never applies inside a rollback. The
    expected case is a hooked add: an add that settings.json names is not removed. Returns the refused paths; when
    there are any, the journal stays `in-progress` with their list under `refused` (the mirror reports it), and the
    caller exits 12. Raises Refused(BADPATH) when the whole-journal check fails."""
    check_journal(target, attempt_dir, journal, rules)
    if ctx is None:
        ctx = disk_context(target, rules["package"])
    refused = []

    def refuse(rel, reason):
        refused.append(rel)
        out("runtime-install: rollback left %s in place: %s" % (rel, reason))

    for e in reversed(journal["entries"]):
        rel = e["path"]
        path = os.path.join(target, rel)
        regular = os.path.isfile(path) and not os.path.islink(path)
        cur = op.sha256_file(path) if regular else None
        if e["op"] == "add":
            if cur == e["new_sha"]:
                if not _is_reviewed(rules, rel, cur):                      # A30 check 6
                    refuse(rel, "it holds bytes reviewed git never held for it, so it is not removed")
                    continue
                res = disk_check(ctx, rel, "delete")
                if res not in (None, "missing"):
                    refuse(rel, res[1])
                    continue
                _remove(path)
            elif os.path.lexists(path):
                out("runtime-install: rollback left %s as found (not what this install wrote)" % rel)
            for d in reversed(e.get("created_dirs", [])):
                try:
                    os.rmdir(os.path.join(target, d))
                except OSError:
                    pass
            continue
        link = e.get("link")
        if e["op"] == "delete":
            wrote = not os.path.lexists(path)
        else:
            mode_now = (os.stat(path).st_mode & 0o777) if regular else None
            wrote = cur == e["new_sha"] and (link is not None or e["new_sha"] != e["old_sha"] or mode_now == e["mode"])
            old_state = (os.path.islink(path) and os.readlink(path) == link) if link is not None \
                else (cur == e["old_sha"] and mode_now in (e["old_mode"], _restore_mode(e["old_mode"])))
            if not wrote and not old_state:
                out("runtime-install: rollback left %s as found (not what this install wrote)" % rel)
        if not wrote:
            continue
        if e["op"] == "adopt" and not _is_reviewed(rules, rel, cur):        # round 7: as check 6 for an add
            refuse(rel, "it holds bytes reviewed git never held for it, so it is not replaced by its link")
            continue
        res = add_check(ctx, rel) if e["op"] == "delete" else disk_check(ctx, rel, "write")
        if res not in (None, "missing"):
            refuse(rel, res[1])
            continue
        if link is not None:
            _atomic_link(path, link)                                     # checked whole: an adopt entry only (A30)
            continue
        data = _read_backup(attempt_dir, e)                              # read once: hashed, then exactly these bytes
        if not _is_reviewed(rules, rel, op.sha256_bytes(data)):
            refuse(rel, "its backup is not a version of this file reviewed git held")
            continue
        os.makedirs(os.path.dirname(path), exist_ok=True)
        _atomic_write(path, data, _restore_mode(e["old_mode"]))
    rp = record_path(target)
    if journal.get("previous_record"):
        try:
            data = _previous_record(target, attempt_dir, rules)
        except (Refused, OSError) as x:
            refuse(os.path.relpath(rp, target), "previous-installed.json fails the record's checks (%s)" % x)
        else:
            _atomic_write(rp, data, 0o644)
    elif os.path.exists(rp):
        _remove(rp)
    if refused:
        journal["refused"] = refused
        _write_journal(attempt_dir, journal)                             # still in-progress, for a person (D-153)
        return refused
    journal["status"] = "rolled-back"
    _write_journal(attempt_dir, journal)
    return []


JOURNAL_OPS = frozenset({"add", "replace", "adopt", "delete"})


def _inside(path, folder):
    real, root = os.path.realpath(path), os.path.realpath(folder)
    return real.startswith(root + os.sep)


def _entry_problems(target, attempt_dir, e, prev, rules):
    """A30 checks 2-5 for one well-formed entry (its path already in canonical form). Returns problem lines."""
    p, o, link = e["path"], e["op"], e.get("link")
    if not isinstance(e.get("new_sha" if o != "delete" else "old_sha"), str):
        return ["%s: no sha" % p]
    if o == "add":
        dirs = e.get("created_dirs", [])
        bad = []
        if not isinstance(dirs, list) or any(not isinstance(d, str) or d == p or not p.startswith(d + "/")
                                             for d in dirs):
            bad.append("%s: created_dirs are not folders of this path" % p)
        if link is not None:
            bad.append("%s: a link on an add entry (only an adopt entry restores a link)" % p)
        return bad
    if o == "adopt":                                                     # check 3; its backup is its link (check 5)
        bad = []
        if prev:
            bad.append("%s: an adopt entry, but adopt is first-install only and this journal kept a previous record" % p)
        if not isinstance(link, str) or not link or any(unicodedata.category(ch) == "Cc" for ch in link):
            bad.append("%s: an adopt entry without a usable link" % p)
        elif not _link_ok(target, e, rules["link_prefix"]):
            bad.append("%s: its link %r does not name the same agent under %s" % (p, link, rules["link_prefix"]))
        return bad
    if link is not None:                                                 # check 3
        return ["%s: a link on a %s entry (only an adopt entry restores a link)" % (p, o)]
    bad = []
    if not isinstance(e.get("old_sha"), str):
        bad.append("%s: no sha" % p)
    m = e.get("old_mode")                                                # check 4
    if not isinstance(m, int) or isinstance(m, bool) or not 0 <= m <= 0o777:
        bad.append("%s: old_mode %s has a bit outside 0o777, or is not a mode"
                   % (p, oct(m) if isinstance(m, int) and not isinstance(m, bool) else repr(m)))
    if o == "replace" and (not isinstance(e.get("mode"), int) or isinstance(e.get("mode"), bool)):
        bad.append("%s: a replace entry without its mode (rollback compares it)" % p)       # round 7 M1
    b = e.get("backup")                                                  # check 5
    if not isinstance(b, str) or not b or "\0" in b or os.path.isabs(b) \
            or not _inside(os.path.join(attempt_dir, b), attempt_dir):
        return bad + ["%s: its backup %r is missing or outside this journal's attempt folder" % (p, b)]
    try:                                                                 # check 2
        data = _read_backup(attempt_dir, e)
    except OSError as x:
        return bad + ["%s: its backup %s cannot be read (%s)" % (p, b, x.strerror)]
    if not _is_reviewed(rules, p, op.sha256_bytes(data)):
        bad.append("%s: its backup is not a version of this file reviewed git held (no MANIFEST, BASELINE or REBASED "
                   "line in HEAD's history has its sha)" % p)
    return bad


def check_journal(target, attempt_dir, journal, rules):
    """A28 and A30: a journal is held to the forward install's rules, whole, before any rollback write. An entry fails
    when (A30's numbering):
      1. its path is not canonical (A23; a NUL or other control character included), is not clean and inside the
         target (check_paths), or is not owned;
      2. it restores or re-creates a file (replace, delete) from a backup whose bytes are not a version of that path
         reviewed git once held (reviewed_set): one content rule, on every path, hooked ones included;
      3. it carries a non-null link and is not an adopt entry; it is an adopt entry and the journal kept a previous
         record (adopt is first-install only); or its path is not under agents/, or its link text is not the prefix
         path <agents prefix>/<same name> (A30.10: raw text, no normalisation, nothing resolved);
      4. its old_mode has a bit outside 0o777, or a replace entry has no int mode (rollback compares it);
      5. a replace or delete has no backup, or one outside this journal's own attempt folder (an adopt entry's backup
         is its link and is exempt);
      7. the previous record kept with the journal fails the record's own checks (A23, A26);
      8. the journal says it kept no previous record, while a record is on disk whose sha256 is not the journal's
         record_sha256: an honest such journal reaches a rollback only with no record on disk (a crash before the
         commit point) or with its own (marked done first, A26), so this one would remove a record it did not write
         and could adopt a link on a later install.
      9. its folder is not backups/runtime-install/<sha>/<timestamp>/, or a level of it is a symlink or not a folder
         (attempt_folder_problems, lstat: A30.10, so a resume never reaches a journal through a link).
    Check 6 (removing an add) is per entry, in rollback(), never a refusal of the whole journal. _apply holds its own
    journal to this check before it first writes it (A30.10), so an install never acts on a journal its rollback
    would refuse. Raises Refused(BADPATH) listing every problem; nothing is
    written and the journal stays in-progress."""
    bad = []
    if not _inside(attempt_dir, os.path.join(target, BACKUP_REL)) or \
            os.path.relpath(os.path.realpath(attempt_dir), os.path.realpath(os.path.join(target, BACKUP_REL))).count(
                os.sep) != 1:
        bad.append("its folder is not backups/runtime-install/<sha>/<timestamp>/")
    bad += attempt_folder_problems(target, attempt_dir)                 # A30 check 9 (A30.10): every level, lstat
    entries = journal.get("entries") if isinstance(journal, dict) else None
    if not isinstance(entries, list) or not all(isinstance(e, dict) for e in entries):
        raise Refused(BADPATH, bad + ["the journal is not readable as {entries: [...]}"])
    prev = bool(journal.get("previous_record"))
    paths = []
    for e in entries:
        p = e.get("path")
        if e.get("op") not in JOURNAL_OPS or not isinstance(p, str):
            bad.append("%r: not an entry this installer writes" % (p,))
            continue
        paths.append(p)
        if op.form_error(p):
            continue                                                     # check_list below names it (check 1)
        try:
            bad += _entry_problems(target, attempt_dir, e, prev, rules)
        except (ValueError, TypeError) as x:
            bad.append("%s: the entry cannot be read (%s)" % (p, x))
    if not prev:                                                         # check 8 (plan amendment, 2026-11-01)
        digest = record_digest(target)
        if digest is not None and digest != journal.get("record_sha256"):
            bad.append("it says the install kept no previous record, but a record that is not its own is on disk: "
                       "its rollback would remove that record, and adopt is first-install only")
    if prev:
        if not _inside(os.path.join(attempt_dir, "previous-installed.json"), attempt_dir):
            bad.append("previous-installed.json is outside this journal's attempt folder")
        else:
            try:
                _previous_record(target, attempt_dir, rules)
            except Refused as r:
                bad += ["previous-installed.json: %s" % line for line in r.lines]
            except OSError as x:
                bad.append("previous-installed.json cannot be read (%s)" % x.strerror)
    try:
        op.check_list(paths, "journal")
    except op.PathFormError as e:
        bad.append(str(e))
    try:                                         # A23's one-spelling rule, as for the record: one spelling per file
        op.check_spellings(rules["manifest_paths"], {"journal": [p for p in paths if not op.form_error(p)]})
    except op.PathFormError as e:
        bad.append(str(e))
    try:
        check_paths(target, [p for p in paths if not op.form_error(p)], rules["package"])
    except Refused as r:
        bad += r.lines
    if bad:
        raise Refused(BADPATH, bad)


def in_progress_journals(target):
    """[(attempt folder, journal)] for every journal that is in progress. A journal that cannot be read is listed with
    None: it may be in progress, so it is refused, never skipped (A28)."""
    out = []
    for jp in sorted(glob.glob(os.path.join(target, BACKUP_REL, "*", "*", "journal.json"))):
        try:
            j = _read_json(jp)
        except (OSError, ValueError):
            out.append((os.path.dirname(jp), None))
            continue
        if isinstance(j, dict) and j.get("status") == "in-progress":
            out.append((os.path.dirname(jp), j))
        elif not isinstance(j, dict):
            out.append((os.path.dirname(jp), None))
    return out


def record_digest(target):
    try:
        with open(record_path(target), "rb") as f:
            return op.sha256_bytes(f.read())
    except FileNotFoundError:
        return None


def resume(target, out, package, link_prefix, repo, rules=None):
    """Step 3. None when no install is in progress; RESUMED when every crashed attempt was resolved; raises
    Refused(BADPATH) when a journal fails its whole check (A28, A30: nothing written); BADPATH when a rollback left an
    entry it refused (the journal stays in-progress). A crashed install is marked done only when the record on disk
    hashes to the digest its journal wrote before any write (A26): the attempt id alone is readable in the journal, so
    a forged record could carry it. link_prefix and repo are the install's own (the agents prefix, the pinned repo
    whose history is the reviewed set); rules, when given, is journal_rules() already read."""
    found = in_progress_journals(target)
    if not found:
        return None
    if rules is None:
        rules = journal_rules(repo, target, package, link_prefix)
    bad = []
    for attempt_dir, j in found:
        where = os.path.relpath(os.path.join(attempt_dir, "journal.json"), target)
        try:
            if j is None:
                raise Refused(BADPATH, "it cannot be read as JSON")
            check_journal(target, attempt_dir, j, rules)
        except Refused as e:
            bad += ["install journal refused: %s: %s" % (where, line) for line in e.lines]
    if bad:
        raise Refused(BADPATH, bad + ["nothing was written and the journal stays in-progress: a person reads what the "
                                      "disk holds, then removes or repairs the files by hand (D-153)"])
    ctx = disk_context(target, package)
    code = RESUMED
    for attempt_dir, j in found:
        digest = j.get("record_sha256")
        if isinstance(digest, str) and digest and record_digest(target) == digest:
            j["status"] = "done"
            _write_journal(attempt_dir, j)
            out("runtime-install: a crashed install (%s) had written its record; marked done" % j.get("attempt"))
            continue
        refused = rollback(target, attempt_dir, j, rules, out, ctx=ctx)
        if refused:
            out("runtime-install: a crashed install (%s) was rolled back except %s, left in place; the journal stays "
                "in-progress for a person (D-153)" % (j.get("attempt"), ", ".join(refused)))
            code = BADPATH
        else:
            out("runtime-install: a crashed install (%s) was rolled back" % j.get("attempt"))
    return code


def _level_problem(target, rel):
    """A30 check 9 for one level of backups/runtime-install/<sha>/<timestamp>/: None when it is absent or a real
    folder (asked with lstat, never through a link); otherwise why it is refused."""
    try:
        st = os.lstat(os.path.join(target, rel))
    except FileNotFoundError:
        return None
    except NotADirectoryError:                                           # A30.10: a level above it is not a folder
        return "%s has a level above it that is not a folder (A30 check 9)" % rel
    except OSError as e:                                                 # L-1: any other lstat failure refuses too
        return "%s cannot be examined (%s) (A30 check 9)" % (rel, e.strerror or e)
    if stat.S_ISLNK(st.st_mode):
        return "%s is a symlink: the attempt folders are never reached through a link (A30 check 9)" % rel
    if not stat.S_ISDIR(st.st_mode):
        return "%s is not a folder (A30 check 9)" % rel
    return None


def attempt_folder_problems(target, attempt_dir):
    """A30 check 9, the attempt-folder rule check_journal applies, for a folder _apply is about to create: it must be
    backups/runtime-install/<sha>/<timestamp>/ under the target, and no level of it may be a symlink or anything but
    a folder (lstat). A planted link there would put the journal and backups wherever it points."""
    rel = os.path.relpath(attempt_dir, target)
    parts = rel.split(os.sep)
    if len(parts) != 4 or os.path.join(parts[0], parts[1]) != BACKUP_REL or any(x in ("", ".", "..") for x in parts):
        return ["%s is not backups/runtime-install/<sha>/<timestamp>/" % rel]
    return [p for p in (_level_problem(target, os.path.join(*parts[:i])) for i in range(1, 5)) if p]


def prune(target, keep_stage=None):
    """Remove done attempts beyond the last KEEP_ATTEMPTS (never an in-progress one, nor one whose journal cannot be
    read). A30 check 9: backups/runtime-install/ is walked with lstat, never through a link; a symlink (or anything
    but a folder) at the backups, runtime-install, <sha> or <timestamp> level refuses the whole prune, nothing
    removed, and is returned for the caller to report (exit 12): rmtree through it would remove what it points to.
    L3: it also removes every state/runtime-install/stage-* folder but keep_stage (this run's, which install()
    removes itself): a killed run's staging, left behind. The same rule: the state and runtime-install levels and
    each stage-* entry are examined with lstat; a link or a non-folder there refuses the whole prune."""
    bad = [p for p in (_level_problem(target, "backups"), _level_problem(target, BACKUP_REL),
                       _level_problem(target, "state"), _level_problem(target, STATE_REL)) if p]
    stages = []
    sdir = os.path.join(target, STATE_REL)
    for n in ([] if bad or not os.path.isdir(sdir) else sorted(os.listdir(sdir))):
        if not n.startswith("stage-") or n == keep_stage:
            continue
        p = _level_problem(target, os.path.join(STATE_REL, n))
        if p:
            bad.append(p)
        else:
            stages.append(os.path.join(sdir, n))
    attempts = []
    base = os.path.join(target, BACKUP_REL)
    for s in ([] if bad or not os.path.isdir(base) else sorted(os.listdir(base))):
        sd = os.path.join(base, s)
        if stat.S_ISLNK(os.lstat(sd).st_mode):
            bad.append(_level_problem(target, os.path.join(BACKUP_REL, s)))
            continue
        if not stat.S_ISDIR(os.lstat(sd).st_mode):
            continue
        for t in sorted(os.listdir(sd)):
            d = os.path.join(sd, t)
            if stat.S_ISLNK(os.lstat(d).st_mode):
                bad.append(_level_problem(target, os.path.join(BACKUP_REL, s, t)))
                continue
            jp = os.path.join(d, "journal.json")
            if not stat.S_ISDIR(os.lstat(d).st_mode) or not os.path.isfile(jp):
                continue
            try:
                j = _read_json(jp)
            except (OSError, ValueError):
                j = None
            attempts.append((t, d, j.get("status") if isinstance(j, dict) else "in-progress"))
    if bad:
        return bad
    for d in stages:
        shutil.rmtree(d, ignore_errors=True)
    attempts.sort()
    for _ts, d, status in attempts[:-KEEP_ATTEMPTS] if len(attempts) > KEEP_ATTEMPTS else []:
        if status != "in-progress":
            shutil.rmtree(d, ignore_errors=True)
            try:
                os.rmdir(os.path.dirname(d))
            except OSError:
                pass
    return []


# ----------------------------------------------------------------------------------------------- the lock
def lock_probe(target):
    """One non-blocking look at the install lock, for runtime-mirror and --dry-run (A31.3, amending A12: they never
    WAIT on the lock). Returns (held, journals):
      - (None, in_progress_journals) when the lock file does not exist: it is never created here;
      - (True, None) when another process holds it: an install is running;
      - (False, journals) when it is free: the in-progress journals re-read while holding it, so an install that
        finished between a caller's first read and this probe is not called crashed.
    The lock is released before returning, so before any caller runs git (journal_rules): held through git, a
    starting install could wait past LOCK_WAIT into exit 14. An install that starts during the probe waits at most for
    the probe's glob and reads."""
    path = os.path.join(target, STATE_REL, "lock")
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except FileNotFoundError:
        return None, in_progress_journals(target)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as e:
            if e.errno in (errno.EWOULDBLOCK, errno.EAGAIN):
                return True, None
            raise
        try:
            return False, in_progress_journals(target)
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def acquire_lock(target, wait=None):
    d = os.path.join(target, STATE_REL)
    os.makedirs(d, exist_ok=True)
    f = open(os.path.join(d, "lock"), "a")
    deadline = time.monotonic() + (LOCK_WAIT if wait is None else wait)
    while True:
        try:
            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return f
        except OSError:
            if time.monotonic() >= deadline:
                f.close()
                return None
            time.sleep(0.1)


# ----------------------------------------------------------------------------------------------- smoke
SMOKE_TIMEOUT = 900


def _smoke_line(cmd, target, env):
    """Run one SMOKE line in its own session (A31.3). On any exception, a timeout or InstallInterrupted included, its
    whole process group is killed before the exception goes on: subprocess.run kills only the direct child, and a
    grandchild left running could write while the rollback restores files. Returns (exit code, stdout + stderr)."""
    p = subprocess.Popen(cmd, cwd=target, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                         start_new_session=True)
    try:
        out, err = p.communicate(timeout=SMOKE_TIMEOUT)
    except BaseException:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except OSError:
            pass
        try:
            p.communicate(timeout=10)
        except Exception:  # noqa: BLE001 - reaping is best effort; the group is already killed
            pass
        raise
    return p.returncode, (out or "") + (err or "")


def smoke(target, manifest, smoke_lines, skip=()):
    """skip: paths held as deleted in place (absent by design)."""
    problems = []
    with tempfile.TemporaryDirectory() as tmp:
        for _mode, _sha, rel in manifest:
            if rel in skip:
                continue
            path = os.path.join(target, rel)
            try:
                with open(path, "rb") as f:
                    head = f.readline()
            except OSError as e:
                problems.append("%s: unreadable after install (%s)" % (rel, e.strerror))
                continue
            if rel.endswith(".py") or (head.startswith(b"#!") and b"python" in head):
                try:
                    py_compile.compile(path, cfile=os.path.join(tmp, "c.pyc"), doraise=True)
                except py_compile.PyCompileError as e:
                    problems.append("%s: does not compile (%s)" % (rel, str(e).splitlines()[-1][:120]))
            elif rel.endswith(".sh") or (head.startswith(b"#!") and (b"bash" in head or head.rstrip().endswith(b"/sh"))):
                p = subprocess.run(["bash", "-n", path], capture_output=True, text=True)
                if p.returncode != 0:
                    problems.append("%s: bash -n failed: %s" % (rel, p.stderr.strip()[:120]))
            elif rel.endswith(".json"):
                try:
                    with open(path) as f:
                        json.load(f)
                except ValueError:
                    problems.append("%s: not valid JSON" % rel)
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONPYCACHEPREFIX=tmp)
        for line in smoke_lines:
            cmd = shlex.split(line.replace("{root}", shlex.quote(target)))
            try:
                rc, output = _smoke_line(cmd, target, env)
            except (OSError, subprocess.TimeoutExpired) as e:
                problems.append("SMOKE `%s`: %s" % (line, e))
                continue
            if rc != 0:
                problems.append("SMOKE `%s` exited %d:\n%s" % (line, rc, output[-1500:]))
    for rel in sorted(settings_hook_paths(target)):
        if not os.path.exists(os.path.join(target, rel)):
            problems.append("settings.json names %s, which does not exist" % rel)
    if problems:
        raise _SmokeFailed("\n".join(problems))


# --------------------------------------------------------------------------------------------- the install
def _read_manifest(repo):
    text = _git_file(repo, "live/MANIFEST")
    if text is None:
        raise Refused(STAGE, "HEAD has no live/MANIFEST")
    try:
        return op.parse_manifest(text)
    except op.ManifestError as e:
        raise Refused(BADPATH, str(e))


def _read_pairs(repo, name, sha_first):
    text = _git_file(repo, "live/" + name)
    try:
        return op.parse_pairs(text, sha_first) if text else {}
    except op.PathFormError as e:
        raise Refused(BADPATH, "live/%s: %s" % (name, e))                     # A23: a bad path, exit 12
    except op.ManifestError as e:
        raise Refused(STAGE, "live/%s: %s" % (name, e))


def _prepare(repo, target, adopt_links, fetch=True):
    """Refusals (a)-(c') and A23, before anything is planned. Returns (head, manifest, package, baseline, rebased)."""
    head = check_repo(repo, fetch=fetch)
    manifest = _read_manifest(repo)
    baseline = _read_pairs(repo, "BASELINE", sha_first=True)
    rebased = _read_pairs(repo, "REBASED", sha_first=False)
    try:
        package = op.package_paths(target)
    except (OSError, ValueError) as e:
        raise Refused(BADPATH, "cannot read the package list in %s/lanes/installed.json (%s)" % (target, e))
    paths = [rel for _m, _s, rel in manifest]
    try:
        op.check_spellings(paths, {"BASELINE": list(baseline), "REBASED": list(rebased)})
    except op.PathFormError as e:
        raise Refused(BADPATH, str(e))
    notours = ["live/%s %s: not an owned path" % (name, p) for name, pairs in (("BASELINE", baseline),
                                                                                ("REBASED", rebased))
               for p in sorted(pairs) if not op.is_owned_rule(p, package)]
    if notours:
        raise Refused(BADPATH, notours)
    check_paths(target, paths, package)
    return head, manifest, package, baseline, rebased


def install(repo, target, dry_run=False, adopt_links=False, link_prefix=AGENTS_PREFIX, out=print):
    """Install repo's HEAD live/ into target. Returns the exit code."""
    target = os.path.realpath(target)
    repo = os.path.realpath(repo)
    try:
        head, manifest, package, baseline, rebased = _prepare(repo, target, adopt_links)
        smoke_text = _git_file(repo, "live/SMOKE") or ""
        smoke_lines = [ln for ln in smoke_text.splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
        # Every refusal, staging and the drift rule run once read-only before the lock is taken, so a refusal
        # writes nothing under the target (B2), and --dry-run stops here. Skipped when a crashed run left an
        # in-progress journal: its half-written state is resolved under the lock first (exit 18).
        reviewed = reviewed_set(repo)                                    # A30: once per run, offline
        if dry_run and in_progress_journals(target):
            code = _dry_run_pending(repo, target, package, link_prefix, manifest, baseline, rebased, reviewed, out)
            if code is not None:
                return code
        if dry_run or not in_progress_journals(target):
            record = _read_json(record_path(target))
            if adopt_links and record is not None:
                raise Refused(USAGE, "--adopt-links is for the first install only; a record exists")
            with tempfile.TemporaryDirectory(prefix="runtime-install-dry-") as d:
                stage(repo, d, manifest)
            p = plan(target, manifest, baseline, rebased, record, package, adopt_links, link_prefix, reviewed)
            if dry_run:
                _print_plan(p, out, head, dry=True)
                return OK
    except Refused as r:
        out("runtime-install: refused (exit %d):\n  %s" % (r.code, "\n  ".join(r.lines)))
        return r.code
    rules = journal_rules(repo, target, package, link_prefix, manifest, baseline, rebased, reviewed)
    lock = acquire_lock(target)
    if lock is None:
        out("runtime-install: refused (exit %d): another install holds the lock" % LOCKED)
        return LOCKED
    stage_dir = None
    try:
        try:
            resumed = resume(target, out, package, link_prefix, repo, rules=rules)
        except Refused as r:
            out("runtime-install: refused (exit %d):\n  %s" % (r.code, "\n  ".join(r.lines)))
            return r.code
        if resumed == RESUMED:
            out("runtime-install: run it again to install")
            return RESUMED
        if resumed is not None:
            out("runtime-install: refused (exit %d): a rollback left entries in place (above)" % resumed)
            return resumed
        try:
            check_paths(target, [rel for _m, _s, rel in manifest], package)      # again, under the lock
            record = _read_json(record_path(target))
            if adopt_links and record is not None:
                raise Refused(USAGE, "--adopt-links is for the first install only; a record exists")
            attempt = "%s-%d" % (_now().strftime("%Y%m%dT%H%M%S.%fZ"), os.getpid())
            stage_dir = os.path.join(target, STATE_REL, "stage-" + attempt)
            os.makedirs(stage_dir)
            live = stage(repo, stage_dir, manifest)
            p = plan(target, manifest, baseline, rebased, record, package, adopt_links, link_prefix, reviewed)
        except Refused as r:
            out("runtime-install: refused (exit %d):\n  %s" % (r.code, "\n  ".join(r.lines)))
            return r.code
        return _apply(repo, target, head, attempt, live, manifest, p, record, smoke_lines, out, rules)
    finally:
        if stage_dir:
            shutil.rmtree(stage_dir, ignore_errors=True)
        lock.close()


def _dry_run_pending(repo, target, package, link_prefix, manifest, baseline, rebased, reviewed, out):
    """L3: what a real run would do first about an in-progress journal, said by --dry-run, which writes nothing. One
    non-blocking probe of the lock (lock_probe; never waits, never creates the lock file), then the journals re-read
    under it are checked as resume() checks them. None when the journal finished meanwhile (the plan is printed)."""
    held, found = lock_probe(target)
    if held:
        out("runtime-install --dry-run: an install is running (exit %d)" % LOCKED)
        return LOCKED
    if not found:
        return None
    rules = journal_rules(repo, target, package, link_prefix, manifest, baseline, rebased, reviewed)
    bad, done = [], 0
    for attempt_dir, j in found:
        where = os.path.relpath(os.path.join(attempt_dir, "journal.json"), target)
        try:
            if j is None:
                raise Refused(BADPATH, "it cannot be read as JSON")
            check_journal(target, attempt_dir, j, rules)
            if j.get("refused"):
                raise Refused(BADPATH, "a rollback left %s in place for a person (D-153)"
                              % ", ".join(str(p) for p in j["refused"]))
        except Refused as e:
            bad += ["install journal refused: %s: %s" % (where, line) for line in e.lines]
            continue
        digest = j.get("record_sha256")
        done += isinstance(digest, str) and bool(digest) and record_digest(target) == digest
    if bad:
        out("runtime-install --dry-run: a real run would refuse (exit %d), nothing written:\n  %s"
            % (BADPATH, "\n  ".join(bad)))
        return BADPATH
    if done == len(found):
        out("runtime-install --dry-run: a crashed install had written its record: a real run would mark it done "
            "first (exit %d)" % RESUMED)
    else:
        out("runtime-install --dry-run: a crashed install is in progress: a real run would roll it back first "
            "(exit %d)" % RESUMED)
    return RESUMED


def _print_plan(p, out, head, dry):
    lines = ["%s: %s" % (o[0], o[1]) for o in p["ops"]] + ["delete: %s" % r for r, _s in p["tombstones"]]
    lines += p["report"]
    out("runtime-install%s: %s at %s" % (" --dry-run" if dry else "", "would install" if dry else "installed",
                                         head[:12]))
    for ln in lines:
        out("  " + ln)
    out("  (%d write(s), %d delete(s), %d file(s) recorded)" % (len(p["ops"]), len(p["tombstones"]), len(p["files"])))


def _apply(repo, target, head, attempt, live, manifest, p, record, smoke_lines, out, rules):
    ts = attempt.split("-")[0]
    attempt_dir = os.path.join(target, BACKUP_REL, head, ts)
    bad = attempt_folder_problems(target, attempt_dir)                  # A30 check 9, before any write
    if bad:
        out("runtime-install: refused (exit %d), nothing written:\n  %s" % (BADPATH, "\n  ".join(bad)))
        return BADPATH
    levels = [os.path.join(target, "backups"), os.path.join(target, BACKUP_REL), os.path.dirname(attempt_dir)]
    fresh = [d for d in levels if not os.path.lexists(d)]                # removed again if the journal is refused
    os.makedirs(os.path.join(attempt_dir, "files"))
    entries = []
    moved = []
    for action, rel, mode, inc, seen in p["ops"]:
        path = os.path.join(target, rel)
        e = {"op": action, "path": rel, "mode": mode, "new_sha": inc}
        if action in ("replace", "adopt"):
            e.update(_backup(path, rel, attempt_dir))
            if e["old_sha"] != seen:
                moved.append(rel)                          # changed between the drift check and its backup
        else:
            created, d = [], os.path.dirname(rel)
            while d and not os.path.isdir(os.path.join(target, d)):
                created.append(d)
                d = os.path.dirname(d)
            e["created_dirs"] = list(reversed(created))
        entries.append(e)
    for rel, seen in p["tombstones"]:
        e = {"op": "delete", "path": rel}
        e.update(_backup(os.path.join(target, rel), rel, attempt_dir))
        if e["old_sha"] != seen:
            moved.append(rel)
        entries.append(e)
    if moved:
        shutil.rmtree(attempt_dir, ignore_errors=True)
        out("runtime-install: changed during the install, before any write (exit %d): %s" % (DRIFT, ", ".join(moved)))
        return DRIFT
    rp = record_path(target)
    if os.path.exists(rp):
        shutil.copyfile(rp, os.path.join(attempt_dir, "previous-installed.json"))
        with open(os.path.join(attempt_dir, "previous-installed.json"), "rb+") as f:
            os.fsync(f.fileno())
    _fsync_dir(os.path.join(attempt_dir, "files"))
    order = ([e for e in entries if e["op"] != "delete" and not e["path"].startswith("hooks/")]
             + [e for e in entries if e["op"] == "delete"]
             + [e for e in entries if e["op"] != "delete" and e["path"].startswith("hooks/")])
    # A26: the record's exact bytes, installed_at included, are built before the journal, and the journal carries
    # their digest: resume() marks a crashed install done only when the record on disk hashes to it.
    new_record = {"sha": head, "repo": repo, "attempt": attempt, "files": p["files"],
                  "installed_at": _now().isoformat(timespec="seconds")}
    record_bytes = (json.dumps(new_record, indent=1, sort_keys=True) + "\n").encode()
    journal = {"attempt": attempt, "sha": head, "repo": repo, "status": "in-progress", "order": [e["path"] for e in order],
               "entries": order, "previous_record": os.path.exists(rp),
               "record_sha256": op.sha256_bytes(record_bytes)}
    # A30.10: the journal is held to check_journal before it is first written, so the forward install and its rollback
    # can never disagree about an entry: a journal the rollback would refuse (a link re-spelt between the plan's
    # readlink and the backup's, say) is never acted on. Nothing has been written to the target yet.
    try:
        check_journal(target, attempt_dir, journal, rules)
    except Refused as r:
        shutil.rmtree(attempt_dir, ignore_errors=True)
        for d in reversed(fresh):
            try:
                os.rmdir(d)
            except OSError:
                pass
        out("runtime-install: refused (exit %d), nothing written: the install's own journal fails the check its "
            "rollback would apply:\n  %s" % (BADPATH, "\n  ".join(r.lines)))
        return BADPATH
    ctx = p["ctx"]
    sig = _Signals()
    try:
        try:
            try:
                sig.arm()                                         # A31.3: before the journal is first written
                _write_journal(attempt_dir, journal)
                _forward(target, order, ctx, live, manifest, smoke_lines, p)
                sig.disarm()          # the commit write is never interrupted: a signal from here on is only recorded
                os.makedirs(os.path.dirname(rp), exist_ok=True)
                _atomic_write(rp, record_bytes, 0o644)                    # the commit point
            except BaseException as exc:
                sig.disarm()                              # a signal during the rollback is recorded, never raised
                return _rolled_back(exc, target, attempt_dir, journal, rules, out, ctx, sig)
        except InstallInterrupted as exc:     # the one signal landed between a failure and the disarm just above
            return _rolled_back(exc, target, attempt_dir, journal, rules, out, ctx, sig)
        sig.restore()                         # the commit point: the caller's handlers are back
    finally:
        sig.restore()
    left = []
    try:
        journal["status"] = "done"
        _write_journal(attempt_dir, journal)
        left = prune(target, keep_stage="stage-" + attempt)
    except Exception as e:  # noqa: BLE001 - the record is written: the install stands; the next run resumes the journal
        out("runtime-install: installed, but the journal could not be closed (%s); the next run marks it done" % e)
    _print_plan(p, out, head, dry=False)
    if sig.got:
        out("runtime-install: %s arrived while the record was written; the install stands" % sig.got)
    if left:                                                             # A30 check 9: the install stands
        out("runtime-install: installed, but no old attempt was pruned (exit %d); a person reads the disk and clears "
            "it by hand:\n  %s" % (BADPATH, "\n  ".join(left)))
        return BADPATH
    return OK


def _forward(target, order, ctx, live, manifest, smoke_lines, p):
    """Step 6's writes, in order, each re-checked just before it is made, then step 7's smoke checks."""
    for e in order:
        path = os.path.join(target, e["path"])
        # A24 again, just before the write: the disk's own spelling, owned, not hooked (deletes), no protected inode
        res = add_check(ctx, e["path"]) if e["op"] == "add" else disk_check(
            ctx, e["path"], {"delete": "delete", "adopt": "adopt"}.get(e["op"], "write"))
        if res is not None and res != "missing" and not (e["op"] == "add" and res[0] == DRIFT):
            raise _DiskRefused(*res)
        if e["op"] == "delete":
            if _sha_or_none(path) != e["old_sha"]:
                raise _Moved(e["path"])
            _remove(path)
            continue
        if e["op"] == "add":
            if os.path.lexists(path):
                raise _Moved(e["path"])
            for d in e["created_dirs"]:
                os.makedirs(os.path.join(target, d), exist_ok=True)
        else:
            same_link = (e.get("link") is None) == (not os.path.islink(path)) and (
                e.get("link") is None or os.readlink(path) == e["link"])
            if not same_link or _sha_or_none(path) != e["old_sha"]:
                raise _Moved(e["path"])
        with open(os.path.join(live, e["path"]), "rb") as f:
            data = f.read()
        _atomic_write(path, data, e["mode"])
    smoke(target, manifest, smoke_lines,
          skip={r for r, f in p["files"].items() if "held" in f and f["held"] is None})


def _rolled_back(exc, target, attempt_dir, journal, rules, out, ctx, sig):
    """Roll back after <exc> and return the exit code. A signal recorded before or during the rollback (sig.got) is
    named, and the exit is INTERRUPTED unless an entry was left for a person (12)."""
    try:
        refused = rollback(target, attempt_dir, journal, rules, out, ctx=ctx)
    except Refused as r:          # A30: the in-memory journal failed the whole check; nothing was restored
        out("runtime-install: %s: %s; the rollback was refused, nothing restored, and the journal stays "
            "in-progress for a person (D-153) (exit %d):\n  %s" % (type(exc).__name__, exc, BADPATH,
                                                                   "\n  ".join(r.lines)))
        return BADPATH
    except BaseException as rb:  # noqa: BLE001 - say so; the journal stays in-progress for the next run
        out("runtime-install: ROLLBACK FAILED (%s: %s); the next run resumes it" % (type(rb).__name__, rb))
        raise
    if refused:
        out("runtime-install: %s: %s; rolled back except %s, left in place and reported above; the journal stays "
            "in-progress for a person (D-153) (exit %d)" % (type(exc).__name__, exc, ", ".join(refused), BADPATH))
        return BADPATH
    if sig.got:
        if not isinstance(exc, InstallInterrupted):
            out("runtime-install: %s: %s" % (type(exc).__name__, str(exc).splitlines()[0] if str(exc) else ""))
        out("runtime-install: interrupted by %s: rolled back (exit %d)" % (sig.got, INTERRUPTED))
        return INTERRUPTED
    if isinstance(exc, _DiskRefused):
        out("runtime-install: refused (exit %d): %s; everything restored" % (exc.code, exc.reason))
        return exc.code
    if isinstance(exc, _SmokeFailed):
        out("runtime-install: smoke check failed; everything restored (exit %d):\n%s" % (SMOKE, exc))
        return SMOKE
    if isinstance(exc, _Moved):
        out("runtime-install: %s changed during the install; everything restored (exit %d)" % (exc, DRIFT))
        return DRIFT
    if isinstance(exc, Exception):
        kind = type(exc).__name__
        out("runtime-install: %s: %s; everything restored" % (kind, exc))
        return 1
    if isinstance(exc, InstallInterrupted):          # not reached while sig.got is set; kept for its exit code
        out("runtime-install: %s: rolled back (exit %d)" % (exc, INTERRUPTED))
        return INTERRUPTED
    raise exc


def _backup(path, rel, attempt_dir):
    dest = os.path.join(attempt_dir, "files", rel)
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    if os.path.islink(path):
        link = os.readlink(path)
        os.symlink(link, dest)
        return {"backup": os.path.join("files", rel), "link": link, "old_sha": op.sha256_file(path),
                "old_mode": None}
    shutil.copyfile(path, dest)
    with open(dest, "rb+") as f:
        os.fsync(f.fileno())
    _fsync_dir(os.path.dirname(dest))
    return {"backup": os.path.join("files", rel), "link": None, "old_sha": op.sha256_file(path),
            "old_mode": os.stat(path).st_mode & 0o777}


# ------------------------------------------------------------------------------------------------ the command
def main(argv, car_json_path=None, target=None, script_repo=None):
    """The command layer: `runtime-install [--dry-run] [--adopt-links]`. Keyword arguments exist for tests of this
    layer (a fake registration); the command line itself takes no repo or target."""
    allowed = {"--dry-run", "--adopt-links"}
    if any(a not in allowed for a in argv) or len(set(argv)) != len(argv):
        print("usage: runtime-install [--dry-run] [--adopt-links]", file=sys.stderr)
        return USAGE
    car_json_path = car_json_path or os.path.join(REAL_HOME, ".claude", "lanes", "repos", "CAR.json")
    try:
        with open(car_json_path) as f:
            car = json.load(f)
    except (OSError, ValueError) as e:
        print("runtime-install: cannot read the CAR registration %s (%s)" % (car_json_path, e), file=sys.stderr)
        return USAGE
    repo = os.path.realpath(os.path.expanduser(car.get("checkout") or ""))
    if script_repo and os.path.realpath(script_repo) != repo:
        print("runtime-install: run from %s, which is not the registered CAR checkout %s" % (script_repo, repo),
              file=sys.stderr)
        return USAGE
    # The configured URL, not `remote get-url` (which applies url.*.insteadOf rewrites).
    origin = _git(repo, "config", "--get", "remote.origin.url").stdout.strip() if os.path.isdir(repo) else ""
    try:
        check_pin(repo, origin, car)
    except Refused as r:
        print("runtime-install: refused (exit %d): %s" % (r.code, r), file=sys.stderr)
        return r.code
    return install(repo, target or os.path.join(REAL_HOME, ".claude"), dry_run="--dry-run" in argv,
                   adopt_links="--adopt-links" in argv)
