"""Shared rig for the reference-transaction land-guard tests (test_reftx_*.py).

A throwaway local_merge repo with a real `git`, the hook installed into THAT repo only
(by the installer under test), a main tree on base `work/base`, and lanes as linked
worktrees.  Nothing here touches the user's ~/.claude, any real repo, or the network.

`Rig.land()` plays the part of `lane.sh land`'s token protocol by running the real
bash functions in scripts/lane_reftx_token.sh, so the token written and the way the
nonce reaches `git update-ref` are the shipped code, not a re-implementation.
"""

from __future__ import annotations

import json
import os
import secrets
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Dict, List, Mapping, Optional, Sequence

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
INSTALL = SCRIPTS / "lane_reftx_install.py"
AUDIT = SCRIPTS / "lane_reftx_audit.py"
GUARD = SCRIPTS / "lane_reftx_guard.py"
TOKEN_LIB = SCRIPTS / "lane_reftx_token.sh"
PYTHON = "/opt/homebrew/bin/python3" if os.access("/opt/homebrew/bin/python3", os.X_OK) else sys.executable
BASE = "work/base"
BASE_REF = f"refs/heads/{BASE}"
ZERO = "0" * 40
SEARCH_PATH = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"


def hardened_env(home: Path) -> Dict[str, str]:
    return {
        "PATH": SEARCH_PATH,
        "HOME": str(home),
        "LC_ALL": "C",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.invalid",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.invalid",
    }


class Rig:
    def __init__(self, tmp: Path, *, mode: str = "local_merge", base: str = BASE, install: bool = True, name: str = "repo") -> None:
        self.tmp = tmp
        self.home = tmp / "home"
        self.home.mkdir(exist_ok=True)
        self.root = tmp / name
        self.base = base
        self.base_ref = f"refs/heads/{base}"
        self.env = hardened_env(self.home)
        self.mode = mode
        subprocess.run(["git", "init", "-q", "-b", base, str(self.root)], env=self.env, check=True)
        (self.root / ".claude" / "oversight").mkdir(parents=True)
        self.write_manifest(mode, base)
        (self.root / "README").write_text("base\n")
        self.git("add", ".")
        self.git("commit", "-q", "-m", "init")
        if install:
            self.install()

    # ---- plumbing -------------------------------------------------------------

    def git(self, *args: str, cwd: Optional[Path] = None, env: Optional[Mapping[str, str]] = None, check: bool = True) -> subprocess.CompletedProcess[str]:
        full = {**self.env, **(env or {})}
        proc = subprocess.run(["git", *args], cwd=str(cwd or self.root), env=full, capture_output=True, text=True, check=False)
        if check and proc.returncode != 0:
            raise AssertionError(f"git {' '.join(args)} failed rc={proc.returncode}: {proc.stderr.strip()}")
        return proc

    def out(self, *args: str, cwd: Optional[Path] = None) -> str:
        return self.git(*args, cwd=cwd).stdout.strip()

    def write_manifest(self, mode: str, base: str, commit: bool = False) -> None:
        text = json.dumps({"lane": {"land_mode": mode, "base_ref": base}}, indent=1)
        (self.root / ".claude" / "oversight" / "manifest.json").write_text(text + "\n")
        if commit:
            self.git("add", ".claude/oversight/manifest.json")
            self.git("commit", "-q", "-m", f"manifest: {mode} {base}", "--", ".claude/oversight/manifest.json")

    def sha(self, rev: str) -> str:
        return self.out("rev-parse", rev)

    def has_ref(self, ref: str) -> bool:
        return self.git("rev-parse", "--verify", "-q", ref, check=False).returncode == 0

    @property
    def tip(self) -> str:
        return self.sha(self.base_ref)

    @property
    def common(self) -> Path:
        return self.root / ".git"

    @property
    def hooks(self) -> Path:
        return self.common / "hooks"

    @property
    def shim(self) -> Path:
        return self.hooks / "reference-transaction"

    @property
    def log_path(self) -> Path:
        return self.common / "lane-base-moves.log"

    def log_rows(self) -> List[Dict[str, object]]:
        if not self.log_path.exists():
            return []
        return [json.loads(line) for line in self.log_path.read_text().splitlines() if line]

    def log_bytes(self) -> bytes:
        return self.log_path.read_bytes() if self.log_path.exists() else b""

    def pending_files(self) -> List[str]:
        return sorted(p.name for p in self.common.glob("lane-base-move.pending.*"))

    # ---- commits and lanes ----------------------------------------------------

    def commit(self, name: str, cwd: Optional[Path] = None, content: str = "x\n", message: str = "") -> subprocess.CompletedProcess[str]:
        where = cwd or self.root
        (where / name).write_text(content + name)
        self.git("add", name, cwd=where)
        return self.git("commit", "-q", "-m", message or f"add {name}", cwd=where, check=False)

    def lane(self, name: str, commits: int = 1, from_ref: Optional[str] = None) -> Path:
        path = self.tmp / name
        self.git("worktree", "add", "-q", "-b", name, str(path), from_ref or self.base_ref)
        for i in range(commits):
            proc = self.commit(f"{name}-{i}.txt", cwd=path)
            assert proc.returncode == 0, proc.stderr
        return path

    def run_install(self, *extra: str, env: Optional[Mapping[str, str]] = None) -> subprocess.CompletedProcess[str]:
        full = {**self.env, **(env or {})}
        return subprocess.run(
            [PYTHON, "-I", str(INSTALL), "--repo", str(self.root), *extra],
            env=full,
            capture_output=True,
            text=True,
            check=False,
        )

    def install(self, *extra: str, env: Optional[Mapping[str, str]] = None) -> subprocess.CompletedProcess[str]:
        proc = self.run_install("install", *extra, env=env)
        assert proc.returncode == 0, proc.stdout + proc.stderr
        return proc

    def status(self) -> subprocess.CompletedProcess[str]:
        return self.run_install("status")

    def audit(self, ledger: Sequence[str] = (), *extra: str) -> subprocess.CompletedProcess[str]:
        ledger_file = self.tmp / "ledger.txt"
        ledger_file.write_text("".join(f"{line}\n" for line in ledger))
        return subprocess.run(
            [PYTHON, "-I", str(AUDIT), "--repo", str(self.root), "--ledger", str(ledger_file), *extra],
            env=self.env,
            capture_output=True,
            text=True,
            check=False,
        )

    def skip_hooks(self, *args: str, cwd: Optional[Path] = None) -> subprocess.CompletedProcess[str]:
        return self.git("-c", "core.hooksPath=/dev/null", *args, cwd=cwd)

    def bake(self) -> Dict[str, str]:
        import re

        out: Dict[str, str] = {}
        for raw in self.shim.read_text().splitlines():
            m = re.match(r"^([A-Z_0-9]+)='((?:[^']|'\\'')*)'$", raw)
            if m:
                out[m.group(1)] = m.group(2)
        return out

    def rebake(self, **changes: str) -> None:
        """Rewrite baked values in place (the corrupt-bake tests)."""
        lines = self.shim.read_text().splitlines()
        for i, raw in enumerate(lines):
            key = raw.split("=", 1)[0]
            if key in changes and raw.endswith("'"):
                lines[i] = f"{key}='{changes[key]}'"
        self.shim.write_text("\n".join(lines) + "\n")

    # ---- the land protocol ----------------------------------------------------

    def land_commit(self, lane: str, message: str = "land") -> str:
        """The land commit as lane.sh builds it: commit-tree L^{tree} -p H -p L."""
        head = self.tip
        lane_tip = self.sha(lane)
        return self.out("commit-tree", f"{lane_tip}^{{tree}}", "-p", head, "-p", lane_tip, "-m", message)

    def land(
        self,
        lane: str,
        *,
        issue: str = "123",
        env: Optional[Mapping[str, str]] = None,
        cwd: Optional[Path] = None,
        merge: Optional[str] = None,
        fail_first: bool = False,
    ) -> subprocess.CompletedProcess[str]:
        """Run the token protocol exactly as land_finish_ref does (shipped bash library)."""
        head = self.tip
        new = merge or self.land_commit(lane)
        script = f"""
set -u
. '{TOKEN_LIB}'
reftx_token_write '{self.common}' '{issue}' '{self.base_ref}' '{head}' '{new}'
rc=1
for attempt in 1 2 3; do
  if reftx_update_ref '{self.base_ref}' '{new}' '{head}'; then rc=0; break; fi
  sleep 1
done
reftx_token_clear '{self.common}'
exit $rc
"""
        full = {**self.env, **(env or {})}
        return subprocess.run(["bash", "-c", script], cwd=str(cwd or self.root), env=full, capture_output=True, text=True, check=False)

    # ---- forged tokens and the guard run directly ------------------------------

    def forge_token(self, *, old: str, new: str, nonce: str = "", mode: int = 0o600, **override: object) -> str:
        """Write a token for THIS test process (live pid, true start time) with fields overridden."""
        nonce = nonce or secrets.token_hex(16)
        import hashlib

        started = subprocess.run(
            ["/bin/ps", "-o", "lstart=", "-p", str(os.getpid())],
            env={"LC_ALL": "C", "TZ": "UTC"},
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        token: Dict[str, object] = {
            "v": 1,
            "nonce_sha256": hashlib.sha256(nonce.encode()).hexdigest(),
            "issue": "123",
            "base": self.base_ref,
            "old": old,
            "new": new,
            "pid": os.getpid(),
            "pid_start": started,
            "host": socket.gethostname(),
            "expires": int(time.time()) + 600,
        }
        token.update(override)
        path = self.common / "lane-land-token"
        path.write_text(json.dumps(token) + "\n")
        os.chmod(path, mode)
        return nonce

    def update_ref_with_nonce(self, new: str, old: str, nonce: Optional[str]) -> subprocess.CompletedProcess[str]:
        env = {"LANE_LAND_NONCE": nonce} if nonce is not None else None
        return self.git("update-ref", self.base_ref, new, old, env=env, check=False)

    def guard(self, state: str, stdin: str, *, ppid: int = 4242, cwd: Optional[Path] = None, extra: Optional[Mapping[str, str]] = None) -> subprocess.CompletedProcess[str]:
        """Run the installed guard directly, the way the shim does (isolated interpreter, clean env)."""
        bake = self.bake()
        env = {
            "PATH": "/usr/bin:/bin",
            "LC_ALL": "C",
            "LANE_BASE": bake["BASE"],
            "LANE_GIT_BIN": bake["GIT_BIN"],
            "LANE_PS_BIN": bake["PS_BIN"],
            **(extra or {}),
        }
        return subprocess.run(
            [bake["PY_BIN"], "-I", "-B", str(self.hooks / "lane_reftx_guard.py"), state, "--ppid", str(ppid)],
            input=stdin,
            cwd=str(cwd or self.root),
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )

    def fresh_commit(self, parent: Optional[str] = None, message: str = "fresh") -> str:
        """A commit object in no ref: what `git commit` has just written when `prepared` runs."""
        par = parent or self.tip
        return self.out("commit-tree", f"{par}^{{tree}}", "-p", par, "-m", message)

    def forge_row(self, **fields: object) -> int:
        """Append a hash-chained row through the guard's own writer (a forged move row)."""
        sys.path.insert(0, str(SCRIPTS))
        try:
            import lane_reftx_guard as guard_mod  # type: ignore[import-not-found]
        finally:
            sys.path.pop(0)
        return int(guard_mod.append_row(str(self.common), dict(fields)))
