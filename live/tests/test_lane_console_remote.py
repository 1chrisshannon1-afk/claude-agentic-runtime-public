"""lane-console remote: the windowless server a private tunnel points at (Host rule, token, no client timeout)."""
import http.client
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import pytest  # noqa: E402

pytestmark = pytest.mark.live_machine   # runs Lane Control Plane code (A7)

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from livepaths import combined_root  # noqa: E402

ROOT = combined_root()          # bin/lane-console is a package file; it runs beside our lib/ and bin/
BIN = os.path.join(ROOT, "bin", "lane-console")
NAME = "lane-console.example.ts.net"


def server_env(home):
    """The environment a test server runs in: this HOME, and no CLAUDE_CONFIG_DIR from the session running the tests
    (test-architect M1), which would point lane-state at a real config folder."""
    env = {k: v for k, v in os.environ.items() if k != "CLAUDE_CONFIG_DIR"}
    env["HOME"] = home
    return env


class RemoteConsole(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.home = tempfile.mkdtemp()
        os.makedirs(os.path.join(cls.home, ".claude"))
        for d in ("bin", "lib"):  # the script resolves its siblings from $HOME/.claude
            os.symlink(os.path.join(ROOT, d), os.path.join(cls.home, ".claude", d))
        cls.env = server_env(cls.home)
        cls.proc = subprocess.Popen([sys.executable, BIN, "remote", "--host", NAME], env=cls.env,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        cls.dir = os.path.join(cls.home, ".claude/state/lane-console/window")
        cls.state = os.path.join(cls.dir, "remote-conf.json")
        for _ in range(40):
            if os.path.exists(cls.state):
                break
            time.sleep(0.25)
        if not os.path.exists(cls.state):              # never came up: stop it and leave no HOME behind
            cls.proc.kill()
            out = cls.proc.communicate(timeout=10)[0]
            shutil.rmtree(cls.home, True)
            raise AssertionError("the remote server wrote no conf: %r" % out[-400:])
        st = json.load(open(cls.state))
        cls.port, cls.token = st["port"], st["token"]

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate()
        cls.proc.wait(10)
        shutil.rmtree(cls.home, True)

    def get(self, path, host):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.putrequest("GET", path, skip_host=True)
        c.putheader("Host", host)
        c.endheaders()
        return c.getresponse().status

    def test_allowed_hosts_with_token(self):
        for host in ("127.0.0.1:%d" % self.port, NAME):
            self.assertEqual(self.get("/?t=" + self.token, host), 200, host)

    def test_other_host_refused_even_with_token(self):
        self.assertEqual(self.get("/?t=" + self.token, "evil.example"), 403)

    def test_token_required_on_every_host(self):
        for host in ("127.0.0.1:%d" % self.port, NAME):
            self.assertEqual(self.get("/", host), 403)
            self.assertEqual(self.get("/?t=wrong", host), 403)

    def test_conf_keeps_token_port_and_hosts_for_a_restart(self):
        conf = json.load(open(self.state))
        self.assertEqual((conf["token"], conf["port"], conf["hosts"]), (self.token, self.port, [NAME]))

    def test_state_file_private_and_server_survives_without_clients(self):
        self.assertEqual(os.stat(self.state).st_mode & 0o777, 0o600)
        time.sleep(3)  # window mode would be waiting on a client; remote mode has none and keeps serving
        self.assertIsNone(self.proc.poll())



class CrashRestart(unittest.TestCase):
    """The requirement: the phone's URL survives any restart, and exactly one server runs."""

    def setUp(self):
        self.home = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.home, ".claude"))
        for d in ("bin", "lib"):
            os.symlink(os.path.join(ROOT, d), os.path.join(self.home, ".claude", d))
        self.env = server_env(self.home)
        self.dir = os.path.join(self.home, ".claude/state/lane-console/window")
        self.conf = os.path.join(self.dir, "remote-conf.json")
        self.procs = []

    def tearDown(self):
        for p in self.procs:
            if p.poll() is None:
                p.kill()
            p.wait(10)
        shutil.rmtree(self.home, True)

    def start(self, *args):
        p = subprocess.Popen([sys.executable, BIN, "remote", *args], env=self.env, stdout=subprocess.DEVNULL)
        self.procs.append(p)
        for _ in range(40):
            if os.path.exists(self.conf):
                time.sleep(0.3)
                break
            time.sleep(0.25)
        return p

    def status(self):
        return subprocess.run([sys.executable, BIN, "remote-status"], env=self.env, capture_output=True, text=True).stdout

    def code(self, port, host, token):
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        c.putrequest("GET", "/?t=" + token, skip_host=True)
        c.putheader("Host", host)
        c.endheaders()
        return c.getresponse().status

    def test_sigkill_then_restart_keeps_the_bookmarked_url(self):
        p = self.start("--host", NAME)
        first = json.load(open(self.conf))
        self.assertIn("running", self.status())
        p.kill(); p.wait(10)                          # a crash: nothing runs its cleanup
        self.assertIn("not running", self.status())  # the OS freed the lock
        p2 = self.start()                             # no arguments: everything comes from the conf
        self.assertEqual(json.load(open(self.conf)), first)
        self.assertEqual(self.code(first["port"], NAME, first["token"]), 200)
        self.assertEqual(self.code(first["port"], NAME, "wrong"), 403)
        self.assertIsNone(p2.poll())

    def test_concurrent_second_start_loses_the_lock(self):
        p = self.start()
        out = subprocess.run([sys.executable, BIN, "remote"], env=self.env, capture_output=True, text=True, timeout=20)
        self.assertIn("already running", out.stdout)
        # a start that skips the status check and takes the lock itself is refused too
        code = ("import fcntl,sys,os;f=open(os.path.expanduser('~/.claude/state/lane-console/window/remote.lock'),'a');"
                "fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)")
        held = subprocess.run([sys.executable, "-c", code], env=self.env, capture_output=True)
        self.assertNotEqual(held.returncode, 0)
        self.assertIsNone(p.poll())

    def test_the_stop_route_and_command_are_gone(self):
        p = self.start()
        port = json.load(open(self.conf))["port"]
        token = json.load(open(self.conf))["token"]
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        c.request("POST", "/stop?t=" + token)
        self.assertEqual(c.getresponse().status, 404)
        self.assertIsNone(p.poll())
        out = subprocess.run([sys.executable, BIN, "remote-stop"], env=self.env, capture_output=True, text=True)
        self.assertNotEqual(out.returncode, 0)


class LinkAllowList(unittest.TestCase):
    def test_finished_lanes_pr_and_ticket_links_may_be_opened(self):
        """CAR-11: a finished lane's PR and ticket buttons open, so their links are in the server's allow-list."""
        from importlib.machinery import SourceFileLoader
        mod = SourceFileLoader("lane_console_links_mod", BIN).load_module()
        snap = {"lanes": [{"links": {"pr": "https://x.example/pull/1", "ticket": None, "session": None}}],
                "finishedLanes": [{"links": {"pr": "https://x.example/pull/47", "ticket": "https://x.example/issues/9"}}]}
        got = set(mod.links(snap))
        self.assertTrue({"https://x.example/pull/1", "https://x.example/pull/47", "https://x.example/issues/9"} <= got)


class OpenRoute(unittest.TestCase):
    """trust-architect M1 and L1: /open hands the opener only a link the snapshot names as one (never a URL that only
    appears in a finished lane's title or a history line), and only an https:// or claude:// one."""

    def setUp(self):
        import threading
        from http.server import ThreadingHTTPServer
        from importlib.machinery import SourceFileLoader
        self.mod = SourceFileLoader("lane_console_open_mod", BIN).load_module()
        self.opened = os.path.join(tempfile.mkdtemp(prefix="lc-open-"), "opened")
        opener = self.opened + ".sh"
        with open(opener, "w") as f:
            f.write('#!/bin/sh\necho "$1" >> "%s"\n' % self.opened)
        os.chmod(opener, 0o755)
        self.mod.OPENER = opener
        snap = {"lanes": [{"links": {"pr": "https://x.example/pull/1", "session": "claude://claude.ai/epitaxy/abc",
                                     "ticket": "file:///etc/passwd"}}],
                "finishedLanes": [{"title": "see https://evil.example/only-in-title",
                                   "links": {"pr": "https://x.example/pull/47", "ticket": None}}],
                "history": [{"text": "PR https://evil.example/only-in-history merged"}],
                "waiting": [{"link": "http://x.example/plain-http"}]}
        console = self.mod.Console()
        console.links = {u for u in self.mod.links(snap) if u}
        self.token = console.token
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), None)
        self.port = self.server.server_address[1]
        self.server.RequestHandlerClass = self.mod.handler(console, {"127.0.0.1:%d" % self.port})
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        shutil.rmtree(os.path.dirname(self.opened), True)

    def post(self, url):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request("POST", "/open?t=" + self.token, body=json.dumps({"url": url}),
                  headers={"Host": "127.0.0.1:%d" % self.port, "Content-Type": "application/json"})
        return c.getresponse().status

    def opened_urls(self):
        try:
            return open(self.opened).read().split()
        except OSError:
            return []

    def test_a_url_only_in_a_title_or_a_history_line_is_refused(self):
        self.assertEqual(self.post("https://evil.example/only-in-title"), 400)
        self.assertEqual(self.post("https://evil.example/only-in-history"), 400)
        self.assertEqual(self.opened_urls(), [])

    def test_a_link_with_another_scheme_is_refused_even_when_the_snapshot_names_it(self):
        self.assertEqual(self.post("file:///etc/passwd"), 400)
        self.assertEqual(self.post("http://x.example/plain-http"), 400)
        self.assertEqual(self.opened_urls(), [])

    def test_https_and_claude_links_of_the_snapshot_open(self):
        self.assertEqual(self.post("https://x.example/pull/47"), 204)
        self.assertEqual(self.post("claude://claude.ai/epitaxy/abc"), 204)
        self.assertEqual(self.opened_urls(), ["https://x.example/pull/47", "claude://claude.ai/epitaxy/abc"])


class DeferredExit(unittest.TestCase):
    """deep-soundness L2: a SIGTERM that lands while remote-conf.json is being written waits for the write, so a
    first start stopped then still leaves the token the phone's URL needs; and a write that fails still stops."""

    RUN = r"""
import os, signal, sys
from importlib.machinery import SourceFileLoader
mod = SourceFileLoader("lc", sys.argv[1]).load_module()
real, fail = mod.write_private, sys.argv[2] == "fail"
def write_private(path, obj):
    if path == mod.REMOTE_CONF:
        os.kill(os.getpid(), signal.SIGTERM)      # the stop arrives mid-write
        if fail:
            raise OSError("disk full")
    return real(path, obj)
mod.write_private = write_private
mod.remote(["--port", "0"])
sys.exit(3)                                       # serve_forever returned: the stop was lost
"""

    def run_case(self, mode):
        home = os.path.realpath(tempfile.mkdtemp(prefix="lc-defer-"))
        try:
            lc = install_console(home)
            script = os.path.join(home, "run.py")
            with open(script, "w") as f:
                f.write(self.RUN)
            p = subprocess.run([sys.executable, script, lc, mode], env=server_env(home), capture_output=True,
                               text=True, timeout=30)
            conf = os.path.join(home, ".claude/state/lane-console/window/remote-conf.json")
            pid_file = os.path.join(home, ".claude/state/lane-console/window/remote-pid.json")
            return p, (json.load(open(conf)) if os.path.exists(conf) else None), os.path.exists(pid_file)
        finally:
            shutil.rmtree(home, True)

    def test_a_stop_during_the_conf_write_waits_for_it(self):
        p, conf, pid_left = self.run_case("ok")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue(conf and conf.get("token"), "the token was written before the stop")
        self.assertFalse(pid_left, "the stop still removed its pid file")

    def test_a_failed_conf_write_does_not_swallow_the_stop(self):
        p, conf, pid_left = self.run_case("fail")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIsNone(conf)
        self.assertFalse(pid_left)


class MaskTest(unittest.TestCase):
    def test_remote_snapshot_hides_account_email_domains(self):
        from importlib.machinery import SourceFileLoader
        mod = SourceFileLoader("lane_console_mod", BIN).load_module()
        out = mod.mask_emails('{"a": "2@example.com", "b": "info@example.com: spent"}')
        self.assertNotIn("example.com", out)
        self.assertIn("2@…", out)
        self.assertIn("info@…: spent", out)


class ServerCode(unittest.TestCase):
    """CAR-11 AC4: the server serves the code stamp it started from; `code-stamp` prints the stamp of the files."""

    def test_the_snapshot_served_carries_the_servers_code_stamp(self):
        from importlib.machinery import SourceFileLoader
        mod = SourceFileLoader("lane_console_code_mod", BIN).load_module()
        mod.STARTED_STAMP = "0123456789abcdef"
        real = subprocess.run
        try:
            mod.subprocess.run = lambda *a, **k: subprocess.CompletedProcess(a, 0, '{"meta": {"consolePage": "p"}}', "")
            snap, err = mod.Console().state(force=True)
        finally:
            mod.subprocess.run = real
        self.assertIsNone(err)
        self.assertEqual(snap["meta"], {"consolePage": "p", "serverCode": "0123456789abcdef"})

    def test_code_stamp_covers_the_script_and_the_page(self):
        import hashlib
        home = os.path.realpath(tempfile.mkdtemp(prefix="lc-stamp-"))
        try:
            lc = install_console(home)
            page = os.path.join(home, ".claude", "lib", "lane-console", "console.html")
            env = hook_env(home)
            stamp = lambda: subprocess.run([lc, "code-stamp"], env=env, capture_output=True, text=True).stdout.strip()
            want = hashlib.sha256(open(lc, "rb").read() + open(page, "rb").read()).hexdigest()[:16]
            self.assertEqual(stamp(), want)
            with open(page, "a") as f:
                f.write(" ")
            self.assertNotEqual(stamp(), want)
        finally:
            shutil.rmtree(home, True)


# ------------------------------------------------------------------------------ the SessionStart hook (CAR-11)
HOOK = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "hooks", "lane-console-remote-start.sh")


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def install_console(home):
    """A private ~/.claude holding copies (not links) of lane-console, its page and lane_shared, so a byte appended to
    the HOME's lane-console changes only this HOME's code stamp."""
    c = os.path.join(home, ".claude")
    for d in ("bin", "lib/lane-console", "state/tailscale", "state/lane-console/window"):
        os.makedirs(os.path.join(c, d), exist_ok=True)
    shutil.copy(BIN, os.path.join(c, "bin", "lane-console"))
    os.chmod(os.path.join(c, "bin", "lane-console"), 0o755)
    shutil.copy(os.path.join(ROOT, "lib", "lane_shared.py"), os.path.join(c, "lib", "lane_shared.py"))
    shutil.copy(os.path.join(ROOT, "lib", "lane-console", "console.html"), os.path.join(c, "lib", "lane-console"))
    return os.path.join(c, "bin", "lane-console")


def hook_env(home, **extra):
    env = {k: v for k, v in os.environ.items()
           if k not in ("CSA_DISABLE_HOOKS", "CODEX_SANDBOX", "LANE_CONSOLE_BIN", "CLAUDE_CONFIG_DIR")}
    env.update(HOME=home, **extra)
    return env


class HookReplacesAStaleServer(unittest.TestCase):
    """CAR-11 AC6, AC7: real processes in a private HOME on a free port, with stub tailscale binaries. The hook's
    worker runs in the foreground here; nothing reaches the real ~/.claude, its server or its tailnet."""

    def setUp(self):
        # Under /tmp: the socket's path must stay inside AF_UNIX's 104 bytes, which macOS's $TMPDIR exceeds.
        self.home = os.path.realpath(tempfile.mkdtemp(prefix="lch-", dir="/tmp"))
        self.lc = install_console(self.home)
        self.win = os.path.join(self.home, ".claude/state/lane-console/window")
        self.conf, self.pidfile = os.path.join(self.win, "remote-conf.json"), os.path.join(self.win, "remote-pid.json")
        self.log = os.path.join(self.home, ".claude/state/lane-console/remote.log")
        ts = os.path.join(self.home, "tsbin")
        os.makedirs(ts)
        for name in ("tailscaled", "tailscale"):           # tailscale status fails: the serve rule is never touched
            with open(os.path.join(ts, name), "w") as f:
                f.write("#!/bin/sh\nexit 1\n")
            os.chmod(os.path.join(ts, name), 0o755)
        self.sock = socket.socket(socket.AF_UNIX)           # the hook waits for tailscaled's socket; it is there
        self.sock.bind(os.path.join(self.home, ".claude/state/tailscale/tailscaled.sock"))
        self.port = free_port()
        self.env = hook_env(self.home, TAILSCALE_BIN_DIR=ts, LANE_CONSOLE_REMOTE_PORT=str(self.port))
        self.extra, self.procs = [], []

    def tearDown(self):
        # Everything this HOME started, whether or not it still holds the lock (test-architect M2): the holders, the
        # pid file's pid, and every process whose argv names this HOME.
        found = subprocess.run(["/usr/bin/pgrep", "-f", self.home], capture_output=True, text=True).stdout.split()
        for pid in set(self.holders() + self.extra + [self.pid_file().get("pid") or 0] + [int(x) for x in found]):
            if pid and pid != os.getpid():
                try:
                    os.kill(pid, signal.SIGKILL)
                except OSError:
                    pass
        for p in self.procs:
            p.wait(10)
        time.sleep(0.2)
        self.sock.close()
        shutil.rmtree(self.home, True)

    # -- helpers
    def holders(self):
        out = subprocess.run(["/usr/sbin/lsof", "-t", os.path.join(self.win, "remote.lock")], capture_output=True,
                             text=True).stdout.split()
        return [int(p) for p in out]

    def hook(self, env=None):
        subprocess.run(["/bin/bash", HOOK, "--worker"], env=env or self.env, timeout=60, check=True)

    def wait_server(self, not_pid=None):
        """The one pid holding the lock once its pid file names it (and it is not `not_pid`)."""
        for _ in range(80):
            h = self.holders()
            pf = self.pid_file()
            if len(h) == 1 and h[0] != not_pid and pf.get("pid") == h[0] and os.path.exists(self.conf):
                return h[0]
            time.sleep(0.1)
        self.fail("no server came up: holders %s, pid file %s, log %s" % (self.holders(), self.pid_file(), self.log_text()))

    def pid_file(self):
        try:
            return json.load(open(self.pidfile))
        except (OSError, ValueError):
            return {}

    def log_text(self):
        try:
            return open(self.log).read()
        except OSError:
            return ""

    def gone(self, pid):
        for _ in range(100):
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return True
            except PermissionError:
                return False
            # a dead child that nobody reaped still answers kill(0); the server is not ours to reap (nohup'd)
            if subprocess.run(["ps", "-p", str(pid), "-o", "stat="], capture_output=True, text=True).stdout.strip() in ("", "Z"):
                return True
            time.sleep(0.1)
        return False

    def stamp(self):
        return subprocess.run([self.lc, "code-stamp"], env=self.env, capture_output=True, text=True).stdout.strip()

    def new_code(self):
        with open(self.lc, "a") as f:
            f.write("\n# a byte of new code\n")

    def started(self):
        self.hook()
        return self.wait_server()

    # -- the three stamps (AC6)
    def test_no_server_one_is_started_with_its_pid_file(self):
        pid = self.started()
        pf = self.pid_file()
        self.assertEqual((pf["pid"], pf["stamp"]), (pid, self.stamp()))
        self.assertEqual(os.stat(self.pidfile).st_mode & 0o777, 0o600)
        self.assertNotIn("token", pf)
        self.assertEqual(json.load(open(self.conf))["port"], self.port)

    def test_a_matching_stamp_is_left_alone(self):
        pid = self.started()
        self.hook()
        time.sleep(0.5)
        self.assertEqual(self.holders(), [pid])

    def test_a_changed_stamp_is_replaced_on_the_same_port_keeping_the_token(self):
        pid = self.started()
        conf = open(self.conf, "rb").read()
        self.new_code()
        self.hook()
        new = self.wait_server(not_pid=pid)
        self.assertNotEqual(new, pid)
        self.assertTrue(self.gone(pid), "the old server is gone")
        self.assertEqual(open(self.conf, "rb").read(), conf, "remote-conf.json (token, port, hosts) byte-identical")
        self.assertEqual(json.load(open(self.conf))["port"], self.port)
        self.assertEqual(self.pid_file()["stamp"], self.stamp())
        self.assertNotIn(json.loads(conf)["token"], self.log_text(), "the token is never written to the log")

    # -- finding the holder (AC7)
    def test_a_server_with_no_pid_file_is_replaced_through_lsof(self):
        pid = self.started()
        os.remove(self.pidfile)                          # a server from before this change writes none
        self.hook()
        self.assertNotEqual(self.wait_server(not_pid=pid), pid)
        self.assertTrue(self.gone(pid))

    def test_a_stale_pid_file_naming_another_pid_is_not_trusted(self):
        pid = self.started()
        with open(self.pidfile, "w") as f:               # the current stamp, but a pid that does not hold the lock
            json.dump({"pid": os.getpid(), "stamp": self.stamp(), "startedAt": 0}, f)
        self.hook()
        self.assertNotEqual(self.wait_server(not_pid=pid), pid)

    def ps_changing_at(self, n):
        """A ps whose n-th start-time read, and every one after, sees another process (LANE_CONSOLE_PS)."""
        stub = os.path.join(self.home, "ps-stub")
        count = os.path.join(self.home, "lstart-calls")
        with open(stub, "w") as f:
            f.write('#!/bin/bash\ncase "$*" in *lstart=*) n=$(($(cat "%s" 2>/dev/null || echo 0) + 1)); echo $n > "%s";'
                    ' [ $n -ge %d ] && { echo "Thu Jan  1 00:00:00 1970"; exit 0; } ;; esac\nexec /bin/ps "$@"\n'
                    % (count, count, n))
        os.chmod(stub, 0o755)
        return dict(self.env, LANE_CONSOLE_PS=stub)

    def test_a_holder_whose_start_time_changed_before_the_signal_is_not_signalled(self):
        pid = self.started()
        self.new_code()
        self.hook(self.ps_changing_at(2))                  # the second start-time read sees another process
        time.sleep(0.5)
        self.assertEqual(self.holders(), [pid])
        self.assertIn("changed between lookup and signal", self.log_text())

    def test_the_hook_reads_ps_by_absolute_path_not_from_path(self):
        """trust-architect nit: a ps first on PATH is never the one the hook asks."""
        pid = self.started()
        self.new_code()
        stub = os.path.join(self.home, "psbin")
        os.makedirs(stub)
        with open(os.path.join(stub, "ps"), "w") as f:     # would make every holder look like another process
            f.write('#!/bin/sh\necho "Thu Jan  1 00:00:00 1970"\n')
        os.chmod(os.path.join(stub, "ps"), 0o755)
        self.hook(dict(self.env, PATH=stub + ":" + self.env.get("PATH", "/usr/bin:/bin")))
        self.assertNotEqual(self.wait_server(not_pid=pid), pid)

    # -- a holder that does not stop, or changes, or is not alone (trust-architect M2)
    def deaf_server(self):
        """A real `lane-console remote` from this HOME that ignores SIGTERM: a sitecustomize turns the handler it
        installs for SIGTERM into SIG_IGN. Its argv is the hook's exact match."""
        site = os.path.join(self.home, "deaf")
        os.makedirs(site)
        with open(os.path.join(site, "sitecustomize.py"), "w") as f:
            f.write("import signal\n_real = signal.signal\n"
                    "signal.signal = lambda s, h: _real(s, signal.SIG_IGN if s == signal.SIGTERM else h)\n")
        p = subprocess.Popen([sys.executable, os.path.realpath(self.lc), "remote", "--port", str(self.port)],
                             env=dict(self.env, PYTHONPATH=site), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.procs.append(p)
        self.assertEqual(self.wait_server(), p.pid)
        return p

    def test_a_holder_that_ignores_sigterm_is_sigkilled_then_replaced(self):
        old = self.deaf_server()
        self.new_code()
        self.hook()
        new = self.wait_server(not_pid=old.pid)
        self.assertNotEqual(new, old.pid)
        old.wait(10)
        self.assertEqual(old.returncode, -signal.SIGKILL, "it took the SIGKILL")
        self.assertIn("replaced pid %d" % old.pid, self.log_text())

    def test_a_holder_that_changes_between_the_two_signals_is_left_alone(self):
        old = self.deaf_server()
        self.new_code()
        self.hook(self.ps_changing_at(3))                  # the read before SIGKILL sees another process
        self.assertIsNone(old.poll(), "not killed")
        self.assertEqual(self.holders(), [old.pid])
        self.assertIn("after SIGTERM to %d another process holds remote.lock: left alone" % old.pid, self.log_text())

    def test_two_holders_of_the_lock_are_both_left_alone(self):
        code = ("import fcntl, os, sys, time\nf = open(sys.argv[1], 'a')\nfcntl.flock(f, fcntl.LOCK_EX)\n"
                "os.fork()\ntime.sleep(60)\n")              # the child inherits the locked descriptor
        p = subprocess.Popen([sys.executable, "-c", code, os.path.join(self.win, "remote.lock")])
        self.procs.append(p)
        for _ in range(50):
            if len(self.holders()) == 2:
                break
            time.sleep(0.1)
        both = self.holders()
        self.assertEqual(len(both), 2)
        self.hook()
        time.sleep(0.5)
        self.assertEqual(sorted(self.holders()), sorted(both), "neither was signalled")
        self.assertIn("held by no single process", self.log_text())

    # -- one worker at a time, and the conf is the server's (test-architect L5)
    def test_a_fresh_start_lock_keeps_a_second_worker_out(self):
        lock = os.path.join(self.home, ".claude/state/tailscale/start.lock")
        with open(lock, "w") as f:
            f.write("12345\n")
        self.hook()
        time.sleep(0.5)
        self.assertEqual(self.holders(), [], "another worker holds start.lock: this one did nothing")
        old = time.time() - 180
        os.utime(lock, (old, old))                         # a lock older than two minutes is stale
        self.hook()
        self.wait_server()

    def test_the_hook_never_names_remote_conf_outside_comments(self):
        code = [line.split(" #")[0] for line in open(HOOK) if not line.lstrip().startswith("#")]
        self.assertTrue(any("remote-pid.json" in line for line in code), "the scan reads the hook's code")
        self.assertEqual([line for line in code if "remote-conf" in line], [])

    def test_a_holder_whose_argv_only_resembles_the_server_is_left_alone(self):
        other = self.lc + "-other"                       # a path that merely contains the real one
        with open(other, "w") as f:
            f.write("import fcntl, os, sys, time\nf = open(sys.argv[2], 'a')\nfcntl.flock(f, fcntl.LOCK_EX)\n"
                    "open(sys.argv[3], 'w').write('{}')\ntime.sleep(60)\n")
        p = subprocess.Popen([sys.executable, other, "remote", os.path.join(self.win, "remote.lock"), self.conf])
        self.extra.append(p.pid)
        for _ in range(50):
            if self.holders() == [p.pid]:
                break
            time.sleep(0.1)
        self.assertEqual(self.holders(), [p.pid])
        self.hook()
        time.sleep(0.5)
        self.assertIsNone(p.poll(), "not signalled")
        self.assertEqual(self.holders(), [p.pid])
        self.assertIn("not by this lane-console remote: left alone", self.log_text())
        p.kill(); p.wait(10)

    def test_no_code_stamp_leaves_the_server_alone(self):
        pid = self.started()
        self.new_code()
        page = os.path.join(self.home, ".claude/lib/lane-console/console.html")
        os.chmod(page, 0)                                # code-stamp cannot read the page: prints nothing
        try:
            self.assertEqual(self.stamp(), "")
            self.hook()
            time.sleep(0.5)
            self.assertEqual(self.holders(), [pid])
        finally:
            os.chmod(page, 0o644)

    def test_two_hook_runs_at_once_start_one_server(self):
        runs = [subprocess.Popen(["/bin/bash", HOOK, "--worker"], env=self.env) for _ in range(2)]
        for r in runs:
            r.wait(60)
        self.wait_server()
        time.sleep(1)
        self.assertEqual(len(self.holders()), 1)

    def test_sigterm_exits_within_a_second_and_removes_its_pid_file(self):
        pid = self.started()
        t = time.time()
        os.kill(pid, signal.SIGTERM)
        self.assertTrue(self.gone(pid))
        self.assertLess(time.time() - t, 1.0)
        self.assertFalse(os.path.exists(self.pidfile))


if __name__ == "__main__":
    unittest.main()
