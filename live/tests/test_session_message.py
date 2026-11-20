#!/usr/bin/env python3
"""lib/session_message.py (CAR-13): rc-auto's sender for a Claude Code session's message socket.

Every send goes to a real AF_UNIX listener this test runs in a temporary folder (never /tmp/cc-socks): the listener is
this process, so the connected peer's pid (LOCAL_PEERPID, darwin) is os.getpid(). Settings files are temporary too.
"""
import json
import os
import shutil
import socket
import sys
import tempfile
import threading
import unittest

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "lib"))
import session_message as sm  # noqa: E402

TOKEN = "SYNTHETIC-PEER-TOKEN-0000"


class Listener:
    """One accept on a real unix socket; the bytes the client wrote, read to EOF."""

    def __init__(self, path):
        self.path, self.data, self.accepted = path, b"", threading.Event()
        self.s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.s.bind(path)
        self.s.listen(1)
        self.s.settimeout(1)                         # a listener nobody connects to gives up in a second
        self.t = threading.Thread(target=self.run, daemon=True)
        self.t.start()

    def run(self):
        try:
            c, _ = self.s.accept()
        except OSError:
            return
        self.accepted.set()
        c.settimeout(5)
        with c:
            while True:
                try:
                    b = c.recv(65536)
                except OSError:
                    break
                if not b:
                    break
                self.data += b

    def close(self):
        self.s.close()
        self.t.join(6)

    def frames(self):
        return [json.loads(x) for x in self.data.decode().splitlines() if x]


class Base(unittest.TestCase):
    def setUp(self):
        # A short folder: a unix socket path must stay under 104 bytes on darwin.
        self.dir = tempfile.mkdtemp(prefix="smt", dir="/tmp")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.saved = sm.SOCK_DIR
        sm.SOCK_DIR = os.path.join(self.dir, "s")
        os.makedirs(sm.SOCK_DIR)
        self.cfg = os.path.join(self.dir, "cfg")
        os.makedirs(os.path.join(self.cfg, "sessions"))
        self.listeners = []

    def tearDown(self):
        sm.SOCK_DIR = self.saved
        for x in self.listeners:
            x.close()

    def rec(self, pid=None, **kw):
        pid = os.getpid() if pid is None else pid
        d = {"pid": pid, "sessionId": "0a1b2c3d-0000-4000-8000-0000000000aa", "peerProtocol": 1, "version": "2.1.314",
             "messagingSocketPath": sm.socket_path_for(pid)}
        d.update(kw)
        return d

    def listen(self, pid=None):
        x = Listener(sm.socket_path_for(os.getpid() if pid is None else pid))
        self.listeners.append(x)
        return x

    def key(self, pid=None):
        pid = os.getpid() if pid is None else pid
        p = sm.key_path(self.cfg, pid, sm.socket_path_for(pid))
        with open(p, "w") as f:
            json.dump({"peerToken": TOKEN}, f)
        os.chmod(p, 0o600)


@unittest.skipUnless(sys.platform == "darwin", "LOCAL_PEERPID is darwin's")
class Send(Base):
    def test_a_send_writes_the_auth_line_then_one_user_frame_and_never_returns_the_token(self):
        self.key()
        x = self.listen()
        sent, why = sm.send(self.rec(), "run the lane-start skill for KEY-5", config_dir=self.cfg)
        x.close()
        self.assertEqual((sent, why), (True, None))
        self.assertEqual(x.frames(), [
            {"type": "auth", "token": TOKEN},
            {"type": "user", "session_id": "0a1b2c3d-0000-4000-8000-0000000000aa", "from": "rc-auto",
             "message": {"role": "user", "content": "run the lane-start skill for KEY-5"}}])
        self.assertTrue(x.data.endswith(b"\n"))

    def test_an_unreadable_key_sends_the_frame_without_auth(self):
        x = self.listen()
        self.assertEqual(sm.send(self.rec(), "hello", config_dir=self.cfg), (True, None))
        x.close()
        self.assertEqual([f["type"] for f in x.frames()], ["user"])

    def test_a_socket_whose_peer_is_another_process_gets_nothing(self):
        """A pid recycled since the record was read: the socket at <pid>.sock is answered by some other process."""
        other = os.getppid()
        self.key(other)
        x = self.listen(other)                       # bound by this process, named for the parent's pid
        sent, why = sm.send(self.rec(other), "hello", config_dir=self.cfg)
        x.close()
        self.assertFalse(sent)
        self.assertIn("not %d" % other, why)
        self.assertEqual(x.data, b"", "nothing written to the wrong peer")
        self.assertNotIn(TOKEN, why)

    def test_no_socket_and_a_dead_socket_are_not_sent(self):
        self.assertEqual(sm.send(self.rec(), "hello", config_dir=self.cfg), (False, "no socket yet"))
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.bind(sm.socket_path_for(os.getpid()))
        s.close()                                    # the file stays, nobody listens
        sent, why = sm.send(self.rec(), "hello", config_dir=self.cfg)
        self.assertEqual((sent, why), (False, "connect: ConnectionRefusedError"))


class Check(Base):
    def test_each_precondition_refuses_before_any_connect(self):
        x = Listener(sm.socket_path_for(os.getpid())) if sys.platform == "darwin" else None
        if x:
            self.listeners.append(x)
        for kw, want in (({"peerProtocol": 2}, "peerProtocol 2 is not 1"),
                         ({"version": "2.1.313"}, "predates"),
                         ({"version": None}, "predates"),
                         ({"messagingSocketPath": "/tmp/elsewhere.sock"}, "is not"),
                         ({"sessionId": None}, "no session id")):
            sent, why = sm.send(self.rec(**kw), "hello", config_dir=self.cfg)
            self.assertFalse(sent, kw)
            self.assertIn(want, why, kw)
        self.assertEqual(sm.check(None), "no session record")
        if x:
            self.assertFalse(x.accepted.is_set(), "no precondition failure ever connects")

    def test_version_tuple(self):
        self.assertEqual(sm.version_tuple("2.1.314"), (2, 1, 314))
        self.assertIsNone(sm.version_tuple("2.1"))
        self.assertGreaterEqual(sm.version_tuple("2.2.0"), sm.MIN_MESSAGE_VERSION)


class Policy(Base):
    def put(self, path, value):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            json.dump(value, f)

    def test_resolution_order_and_invalid_values(self):
        managed = os.path.join(self.dir, "managed.json")
        checkout = os.path.join(self.dir, "repo")
        user = os.path.join(self.cfg, "settings.json")
        self.assertEqual(sm.inbound_policy(self.cfg, checkout, managed), ("unset", None))
        self.put(user, {"crossSessionInbound": "accept"})
        self.assertEqual(sm.inbound_policy(self.cfg, checkout, managed), ("accept", user))
        self.put(os.path.join(checkout, ".claude", "settings.json"), {"crossSessionInbound": "hold"})
        self.assertEqual(sm.inbound_policy(self.cfg, checkout, managed)[0], "hold")
        self.put(os.path.join(checkout, ".claude", "settings.local.json"), {"crossSessionInbound": "sometimes"})
        self.assertEqual(sm.inbound_policy(self.cfg, checkout, managed)[0], "invalid")
        self.put(managed, {"crossSessionInbound": "refuse"})
        self.assertEqual(sm.inbound_policy(self.cfg, checkout, managed), ("refuse", managed))
        self.put(managed, {"crossSessionInbound": 3})
        self.assertEqual(sm.inbound_policy(self.cfg, checkout, managed)[0], "invalid")

    def test_an_unreadable_settings_file_is_not_found(self):
        user = os.path.join(self.cfg, "settings.json")
        with open(user, "w") as f:
            f.write("{not json")
        self.assertEqual(sm.inbound_policy(self.cfg, os.path.join(self.dir, "repo"),
                                           os.path.join(self.dir, "none.json")), ("unset", None))


if __name__ == "__main__":
    unittest.main()
