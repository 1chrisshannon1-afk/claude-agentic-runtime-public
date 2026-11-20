#!/usr/bin/env bash
# lane-console-remote-start.sh -- keep the phone path to the Lane Console running after a restart.
#
# Starts, when not already running: tailscaled (userspace networking: no sudo, no VPN profile, state under
# ~/.claude/state/tailscale), `lane-console remote`, and the `tailscale serve` rule that publishes the console on the
# tailnet (never Funnel). Registered as a SessionStart hook; nothing is scheduled (no launchd, no cron).
#
# Replaces a running `lane-console remote` whose code is older than the files on disk (CAR-11): its code stamp, from
# remote-pid.json, differs from `lane-console code-stamp`, or is unknown (no pid file, or one naming another pid).
# Only the one process `lsof` names as holding remote.lock, and only when its argv is exactly
# <python> <realpath of lane-console> remote ...; its identity and start time are re-checked before each signal.
# SIGTERM, then after 10 s SIGKILL; then it starts again on the same port, and the server keeps remote-conf.json's
# token (this hook never opens that file). No code-stamp (a package rolled back to before it): never replaces.
#
# Contract: exits 0 always and prints NOTHING (SessionStart stdout becomes model context); the foreground only checks
# the switches and detaches a worker (python3 os.setsid, macOS has no setsid(1)). Off switch: touch
# ~/.claude/.lane-console-remote-off. Does nothing until Tailscale was set up here (the state folder exists).
# Procedure: ~/.claude/procedures/accounts-and-sessions.md, "Lane Console on the phone".

exec </dev/null >/dev/null 2>&1

[ "${CSA_DISABLE_HOOKS:-0}" = "1" ] && exit 0
[ -e "$HOME/.claude/.lane-console-remote-off" ] && exit 0
[ -n "${CODEX_SANDBOX:-}" ] && exit 0

SELF="${BASH_SOURCE[0]}"
case "$SELF" in /*) ;; *) SELF="$PWD/$SELF" ;; esac

if [ "${1:-}" != "--worker" ]; then
  PY="$(command -v python3 2>/dev/null)"
  if [ -n "$PY" ]; then
    nohup "$PY" -I -c 'import os, sys; os.setsid(); os.execv("/bin/bash", ["/bin/bash", sys.argv[1], "--worker"])' \
      "$SELF" </dev/null >/dev/null 2>&1 &
  else
    nohup /bin/bash "$SELF" --worker </dev/null >/dev/null 2>&1 &
  fi
  exit 0
fi

TS_DIR="$HOME/.claude/state/tailscale"
TS_BIN="${TAILSCALE_BIN_DIR:-/opt/homebrew/opt/tailscale/bin}"
LC="${LANE_CONSOLE_BIN:-$HOME/.claude/bin/lane-console}"
PORT="${LANE_CONSOLE_REMOTE_PORT:-47731}"   # the override is for tests; the tailscale serve rule points at 47731
# ps by absolute path, not from PATH; the override is for tests, which give it a ps that answers one read differently.
PS="${LANE_CONSOLE_PS:-/bin/ps}"
SOCK="$TS_DIR/tailscaled.sock"
LOCK="$TS_DIR/start.lock"

[ -d "$TS_DIR" ] || exit 0
[ -x "$TS_BIN/tailscaled" ] || exit 0
[ -x "$LC" ] || exit 0

# One worker at a time: ten sessions starting together start things once. A lock older than two minutes is stale.
if ! ( set -o noclobber; echo $$ > "$LOCK" ) 2>/dev/null; then
  [ -n "$(find "$LOCK" -mmin +2 2>/dev/null)" ] || exit 0
  rm -f "$LOCK"
  ( set -o noclobber; echo $$ > "$LOCK" ) 2>/dev/null || exit 0
fi
trap 'rm -f "$LOCK"' EXIT

LOG="$HOME/.claude/state/lane-console/remote.log"
WIN="$HOME/.claude/state/lane-console/window"
LC_REAL="$(/bin/realpath "$LC" 2>/dev/null)"
[ -n "$LC_REAL" ] || LC_REAL="$LC"
mkdir -p "$(dirname "$LOG")"

note() { printf '%s lane-console-remote-start: %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*" >> "$LOG"; }
running() { "$LC" remote-status 2>/dev/null | grep -q "is running"; }
# The server is started by its real path, so the argv check below can match it exactly.
start() { nohup "$LC_REAL" remote --port "$PORT" >> "$LOG" 2>&1 & }

# The one process holding remote.lock, or nothing when none or more than one does.
holder() {
  local pids
  pids="$(/usr/sbin/lsof -t "$WIN/remote.lock" 2>/dev/null)"
  [ -n "$pids" ] && [ "$(printf '%s\n' "$pids" | wc -l | tr -d ' ')" = 1 ] && printf '%s' "$pids"
}
# Exactly <python> <realpath of $LC> remote ...: argv[0]'s basename starts Python or python, argv[1] is $LC_REAL,
# argv[2] is remote. No substring match: another script whose path merely contains lane-console is not it.
argv_ok() {
  local a0 a1 a2 rest
  read -r a0 a1 a2 rest <<< "$("$PS" -ww -p "$1" -o args= 2>/dev/null)"
  case "${a0##*/}" in Python*|python*) ;; *) return 1 ;; esac
  [ "$a1" = "$LC_REAL" ] && [ "$a2" = "remote" ]
}
started_at() { "$PS" -p "$1" -o lstart= 2>/dev/null; }
# The same pid still holds the lock, with the same argv and the same start time: not a reused pid.
same() { [ "$(holder)" = "$1" ] && argv_ok "$1" && [ "$(started_at "$1")" = "$2" ]; }

replace_if_stale() {
  local pid t0 file_pid stamp running_stamp=""
  pid="$(holder)"
  if [ -z "$pid" ] || ! argv_ok "$pid"; then
    note "remote.lock is held by ${pid:-no single process}, not by this lane-console remote: left alone"
    return
  fi
  t0="$(started_at "$pid")"
  file_pid="$(sed -n 's/.*"pid": *\([0-9][0-9]*\).*/\1/p' "$WIN/remote-pid.json" 2>/dev/null)"
  stamp="$(sed -n 's/.*"stamp": *"\([0-9a-f]*\)".*/\1/p' "$WIN/remote-pid.json" 2>/dev/null)"
  [ "$file_pid" = "$pid" ] && running_stamp="$stamp"      # a stale file from a killed server is not trusted
  [ -n "$running_stamp" ] && [ "$running_stamp" = "$STAMP" ] && return
  if ! same "$pid" "$t0"; then
    note "the holder of remote.lock changed between lookup and signal: left alone"
    return
  fi
  kill -TERM "$pid" 2>/dev/null
  for _ in $(seq 1 20); do running || break; sleep 0.5; done
  if running; then
    if ! same "$pid" "$t0"; then
      note "after SIGTERM to $pid another process holds remote.lock: left alone"
      return
    fi
    kill -KILL "$pid" 2>/dev/null
    for _ in $(seq 1 10); do running || break; sleep 0.5; done
  fi
  if running; then
    note "pid $pid did not stop: left running"
    return
  fi
  start
  note "replaced pid $pid (code ${running_stamp:-unknown}) to run code $STAMP"
}

STAMP="$("$LC" code-stamp 2>/dev/null)"
if ! running; then
  start
elif [ -n "$STAMP" ]; then
  replace_if_stale
fi

pgrep -f "tailscaled --tun=userspace-networking" >/dev/null || \
  nohup "$TS_BIN/tailscaled" --tun=userspace-networking --statedir "$TS_DIR" --socket "$SOCK" \
    >> "$TS_DIR/tailscaled.log" 2>&1 &

for _ in $(seq 1 20); do [ -S "$SOCK" ] && break; sleep 0.5; done

# tailscaled keeps the serve rule across restarts; assert it only when the node is signed in and the rule is missing.
if "$TS_BIN/tailscale" --socket "$SOCK" status >/dev/null 2>&1; then
  "$TS_BIN/tailscale" --socket "$SOCK" serve status 2>/dev/null | grep -q "127.0.0.1:$PORT" || \
    "$TS_BIN/tailscale" --socket "$SOCK" serve --bg --https=443 "http://127.0.0.1:$PORT" >/dev/null 2>&1
fi
exit 0
