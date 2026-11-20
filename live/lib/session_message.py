"""session_message: rc-auto's sender for a Claude Code session's message socket (CAR-13, plan r2 piece 1, r3).

Operator, 2026-11-01 21:5xZ (coordinator session, widening of CAR-13): "Every time a new session opens to do a Lane
start or a Lane clear ... send a direct message to that session ... it just needs to be automatic." So rc-auto, a plain
process with no model, delivers a lane's instruction to the tab it opened, over the same per-session inbox the
SendMessage tool writes to, and never by a keystroke.

The protocol is the harness's own (Claude Code 2.1.314; its startup log prints the reference client:
`{"type":"auth","token":...}` then `{"type":"user","message":{"role":"user","content":...}}`, one JSON object per line,
over `uds:/tmp/cc-socks/<pid>.sock`). It is undocumented and version-specific, so every precondition below turns a
mismatch into "not sent" (the coordinator's own SendMessage then carries the instruction), never into a wrong send:
  - the session record says `peerProtocol` 1, a Claude Code at or above MIN_MESSAGE_VERSION, and a socket path that is
    exactly SOCK_DIR/<pid>.sock;
  - the connected endpoint's pid (LOCAL_PEERPID) is the record's pid, else nothing is written;
  - the frame carries the record's `session_id`: the receiver drops a frame whose id is not its own, which is the guard
    against a pid recycled since the record was read;
  - an auth line with the session's `peerToken`, read from <config folder>/sessions/<pid>.<sha256(socket path)>.key
    (0600, the harness's own key file), when it can be read; auth is optional on darwin, so an unreadable key sends
    without it. The token is never logged or returned.
Proven 2026-11-02 07:17Z on this Mac: a plain python3 process sent one frame to a fresh tab (pid 52801) and the tab's
transcript recorded it as a peer user turn (origin {"kind": "peer", "from": "rc-auto", "verifiedPeerPid": ...}) and
answered it (CAR-13 lane receipts on the ticket).

Admission is the receiver's `crossSessionInbound` setting, read before any permission-mode check: `accept` delivers,
`hold` parks the message for a person, `refuse` turns it away, unset delivers only between sessions of the same mode
class. `inbound_policy` reads it the way the receiver resolves it for a tab in a checkout: managed settings win; the
user's own settings, then the checkout's `.claude/settings.json` and `.claude/settings.local.json`, which can only
tighten it (the harness lists crossSessionInbound as a setting project files may only make more restrictive). rc-auto
sends only when the result is `accept`.

Standard library only. Tests replace nothing here: they run a real AF_UNIX listener in a temporary folder.
"""
import hashlib
import json
import os
import socket
import struct
import sys

SOCK_DIR = "/tmp/cc-socks"
PEER_PROTOCOL = 1
MIN_MESSAGE_VERSION = (2, 1, 314)     # the release the protocol was read from and proven on
CONNECT_TIMEOUT = 2                   # seconds: connect, and the peer-pid read
WRITE_TIMEOUT = 2                     # seconds: the two lines and the half-close
SEND_COST = CONNECT_TIMEOUT + WRITE_TIMEOUT
SOL_LOCAL = 0                         # <sys/un.h>: the socket level for local-domain options (darwin)
LOCAL_PEERPID = 2                     # <sys/un.h>: the pid of the connected peer (darwin)
POLICY_ORDER = ("accept", "hold", "refuse")       # least to most restrictive
MANAGED_SETTINGS = "/Library/Application Support/ClaudeCode/managed-settings.json"


def version_tuple(v):
    parts = [p for p in str(v or "").split(".") if p.isdigit()]
    return tuple(int(p) for p in parts[:3]) if len(parts) >= 3 else None


def socket_path_for(pid):
    return os.path.join(SOCK_DIR, "%d.sock" % int(pid))


def check(rec):
    """None when the session record can be sent to, else why not (a short reason, no secret)."""
    if not isinstance(rec, dict) or not rec.get("pid"):
        return "no session record"
    proto = rec.get("peerProtocol")
    if proto != PEER_PROTOCOL:
        return "peerProtocol %r is not %d" % (proto, PEER_PROTOCOL)
    version = rec.get("version")
    vt = version_tuple(version)
    if vt is None or vt < MIN_MESSAGE_VERSION:
        return "Claude Code %s predates the proven message protocol (%s)" % (
            version, ".".join(map(str, MIN_MESSAGE_VERSION)))
    path = rec.get("messagingSocketPath")
    if path != socket_path_for(rec["pid"]):
        return "socket path %r is not %s" % (path, socket_path_for(rec["pid"]))
    if not rec.get("sessionId"):
        return "no session id"
    return None


def key_path(config_dir, pid, sock_path):
    return os.path.join(config_dir, "sessions", "%d.%s.key" % (int(pid), hashlib.sha256(sock_path.encode()).hexdigest()))


def _token(config_dir, pid, sock_path):
    """The session's peerToken, or None when its key file cannot be read (auth is optional on darwin)."""
    try:
        with open(key_path(config_dir, pid, sock_path)) as f:
            d = json.load(f)
    except (OSError, ValueError):
        return None
    tok = d.get("peerToken") if isinstance(d, dict) else None
    return tok if isinstance(tok, str) and tok else None


def _peer_pid(s):
    """The connected endpoint's pid (darwin LOCAL_PEERPID), or None when it cannot be read."""
    try:
        return struct.unpack("i", s.getsockopt(SOL_LOCAL, LOCAL_PEERPID, 4))[0]
    except (OSError, struct.error):
        return None


def frames(rec, text, token=None, sender="rc-auto"):
    """The exact bytes written: an optional auth line, then one user frame; each line newline-terminated."""
    lines = []
    if token:
        lines.append(json.dumps({"type": "auth", "token": token}))
    lines.append(json.dumps({"type": "user", "session_id": rec["sessionId"], "from": sender,
                             "message": {"role": "user", "content": text}}))
    return ("\n".join(lines) + "\n").encode()


def send(rec, text, sender="rc-auto", config_dir=None):
    """Send `text` to the session `rec` (a remote_control.registry record). Returns (sent, why): (True, None) when both
    lines were written and the write side closed; (False, why) when nothing was sent or the send failed part-way.
    A False after the connect is never retried by the caller: the frame may still have landed (FOUNDATIONS 1.3)."""
    why = check(rec)
    if why:
        return False, why
    path = rec["messagingSocketPath"]
    if sys.platform != "darwin":
        return False, "the peer-pid check needs darwin"
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        s.settimeout(CONNECT_TIMEOUT)
        try:
            s.connect(path)
        except FileNotFoundError:
            return False, "no socket yet"
        except OSError as e:
            return False, "connect: %s" % type(e).__name__
        peer = _peer_pid(s)
        if peer != int(rec["pid"]):
            return False, "the socket's peer is pid %s, not %s" % (peer, rec["pid"])
        tok = _token(config_dir or rec.get("config_dir") or os.path.expanduser("~/.claude"), rec["pid"], path)
        s.settimeout(WRITE_TIMEOUT)
        try:
            s.sendall(frames(rec, text, tok, sender))
            s.shutdown(socket.SHUT_WR)
        except OSError as e:
            return False, "write: %s" % type(e).__name__
        return True, None
    finally:
        s.close()


def _setting(path):
    """(found, value) of crossSessionInbound in one settings file; an unreadable file is not found."""
    try:
        with open(path) as f:
            d = json.load(f)
    except (OSError, ValueError):
        return False, None
    if not isinstance(d, dict) or "crossSessionInbound" not in d:
        return False, None
    return True, d.get("crossSessionInbound")


def inbound_policy(config_dir, checkout, managed=None):
    """(policy, source): the crossSessionInbound a tab in `checkout` started from config folder `config_dir` runs with:
    "accept", "hold", "refuse", or "unset" (mode parity), or "invalid" (an unknown value, which the receiver treats as
    hold, or refuse in managed settings). Managed settings win; else the user's settings.json, tightened by the
    checkout's .claude/settings.json and .claude/settings.local.json."""
    managed = MANAGED_SETTINGS if managed is None else managed
    found, v = _setting(managed)
    if found:
        return (v if v in POLICY_ORDER else "invalid"), managed
    found, v = _setting(os.path.join(config_dir, "settings.json"))
    policy, source = ("unset", None) if not found else ((v if v in POLICY_ORDER else "invalid"),
                                                        os.path.join(config_dir, "settings.json"))
    for name in ("settings.json", "settings.local.json"):
        p = os.path.join(checkout or "", ".claude", name)
        found, v = _setting(p)
        if not found:
            continue
        if v not in POLICY_ORDER:
            return "invalid", p
        if v == "accept" or (policy in POLICY_ORDER and POLICY_ORDER.index(v) <= POLICY_ORDER.index(policy)):
            continue                                 # a project file can only tighten: its accept never loosens
        policy, source = v, p
    return policy, source
