"""A small DFSha cluster on this computer: one real process per node.

Two NameNodes and five DataNodes run the same code as in production and talk
REST and gRPC over 127.0.0.1. Only two things differ, and the interface says so:
the metadata lives in a SQLite file instead of PostgreSQL, and the timeouts are
shorter so a failure is noticed in seconds. Everything is deleted on close.
"""
from __future__ import annotations

import os
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
KIB = 1024

BLOCK_SIZE = 256 * KIB
DEAD_AFTER_S = 4
LEASE_S = 4
TIMINGS = {
    "HEARTBEAT_INTERVAL_S": 1,
    "DEAD_NODE_TIMEOUT_S": DEAD_AFTER_S,
    "BLOCK_REPORT_INTERVAL_S": 10,
    "LIVENESS_PERIOD_S": 1,
    "REPLICATION_PERIOD_S": 1,
    "LEASE_S": LEASE_S,
    "FAILOVER_GRACE_S": 6,  # a DataNode may try the dead NameNode twice before the new one
}
#: Variables of a real deployment that must not leak into the local cluster.
_FOREIGN = {"POSTGRES_DSN", "MAX_FILE_SIZE_BYTES", "TOKEN_TTL_S", "UPLOAD_TTL_S", "LOCK_DEFAULT_TTL_S"}


def free_ports(count: int) -> list[int]:
    """Ports that are free now, all held at once so none is repeated."""
    sockets = [socket.socket() for _ in range(count)]
    try:
        for item in sockets:
            item.bind(("127.0.0.1", 0))
        return [item.getsockname()[1] for item in sockets]
    finally:
        for item in sockets:
            item.close()


def ensure_stubs() -> None:
    """Generates the gRPC code on a fresh clone, where it is not committed."""
    if (ROOT / "proto" / "block_service_pb2_grpc.py").exists():
        return
    subprocess.run(
        [sys.executable, "-m", "grpc_tools.protoc", "-I.", "--python_out=.",
         "--grpc_python_out=.", "proto/block_service.proto"],
        cwd=ROOT, check=True,
    )


class LocalCluster:
    def __init__(self, namenodes: int = 2, datanodes: int = 5) -> None:
        self.dir = Path(tempfile.mkdtemp(prefix="dfsha-"))
        self.namenodes = [f"nn{i + 1}" for i in range(namenodes)]
        self.datanodes = [f"dn{i + 1}" for i in range(datanodes)]
        names = [*self.namenodes, *self.datanodes]
        self.ports = dict(zip(names, free_ports(len(names)), strict=True))
        self.urls = {n: f"http://127.0.0.1:{self.ports[n]}" for n in self.namenodes}
        self.admin = ("admin", secrets.token_urlsafe(12))
        self.processes: dict[str, subprocess.Popen] = {}
        self.wanted: set[str] = set()
        self._started_at: dict[str, float] = {}
        self._env = {k: v for k, v in os.environ.items() if k not in _FOREIGN}
        self._env.update({k: str(v) for k, v in TIMINGS.items()})
        self._env.update(
            BLOCK_SIZE=str(BLOCK_SIZE),
            BLOCK_CHUNK_SIZE=str(BLOCK_SIZE),
            REPLICATION_FACTOR="3",
            MIN_REPLICAS_COMMIT="2",
            BLOCK_TOKEN_SECRET=secrets.token_hex(32),
            NODE_KEY=secrets.token_hex(16),
            JWT_SECRET=secrets.token_hex(32),
            ADMIN_USER=self.admin[0],
            ADMIN_PASSWORD=self.admin[1],
            LOCAL_STORE_PATH=str(self.dir / "metadata.db"),
            NAMENODE_HOST="127.0.0.1",
            DFSHA_LOG_COLORS="never",
        )

    # ---- processes -------------------------------------------------------

    def start(self, name: str) -> None:
        if self.is_running(name):
            return
        env = dict(self._env)
        if name in self.namenodes:
            env.update(
                NAMENODE_ID=name, NAMENODE_URL=self.urls[name], NAMENODE_PORT=str(self.ports[name])
            )
            args = ["namenode"]
        else:
            args = ["datanode", "--id", name, "--port", str(self.ports[name]),
                    "--storage", str(self.dir / name),
                    "--namenode-urls", ",".join(self.urls.values())]
        executable, flags = sys.executable, 0
        if sys.platform == "win32":
            flags = subprocess.CREATE_NO_WINDOW
            # Skip the venv launcher, so killing the process kills the node and not a parent.
            executable = getattr(sys, "_base_executable", sys.executable)
            env["__PYVENV_LAUNCHER__"] = sys.executable
        with open(self.dir / f"{name}.log", "ab") as log:
            self.processes[name] = subprocess.Popen(
                [executable, "-m", "tui.child", *args],
                cwd=ROOT, env=env, stdin=subprocess.PIPE, stdout=log, stderr=log,
                creationflags=flags,
            )
        self.wanted.add(name)
        self._started_at[name] = time.monotonic()

    def start_all(self) -> None:
        """Starts everything but the standby NameNodes; see ``start_standbys``."""
        for name in [self.namenodes[0], *self.datanodes]:
            self.start(name)

    def start_standbys(self) -> None:
        """Called once the first NameNode leads.

        Loading the web server can take longer than the short lease used here, so
        starting both together would let the second one take over during startup.
        """
        for name in self.namenodes[1:]:
            self.start(name)

    def stop(self, name: str) -> None:
        """Kills the process with no warning, as a power cut would."""
        self.wanted.discard(name)
        process = self.processes.get(name)
        if process is not None and process.poll() is None:
            process.kill()
            process.wait(10)

    def is_running(self, name: str) -> bool:
        process = self.processes.get(name)
        return process is not None and process.poll() is None

    def supervise(self) -> None:
        """Restarts a node that ended by itself, like ``restart: unless-stopped``."""
        for name in list(self.wanted):
            if not self.is_running(name) and time.monotonic() - self._started_at[name] > 2:
                self.start(name)

    def log_tail(self, name: str, lines: int = 3) -> str:
        try:
            text = (self.dir / f"{name}.log").read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""
        return "\n".join(text.strip().splitlines()[-lines:])

    def close(self) -> None:
        self.wanted.clear()
        for process in self.processes.values():
            if process.poll() is None:
                process.kill()
        for process in self.processes.values():
            try:
                process.wait(10)
            except subprocess.TimeoutExpired:
                pass
            if process.stdin is not None:
                process.stdin.close()
        for _ in range(20):  # Windows can hold a file for a moment after its process ends
            shutil.rmtree(self.dir, ignore_errors=True)
            if not self.dir.exists():
                return
            time.sleep(0.1)
