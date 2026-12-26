"""What a person can do from the interface, through the normal Python client.

These methods block, so the interface calls them from a thread. A failure is
raised as ``Problem`` with a sentence that says what happened and what to do.
"""
from __future__ import annotations

import argparse
import random
import secrets
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TypeVar

import grpc

from client import AuthenticationError, DFShaClient, DFShaError
from client.cli import _execute
from client.transfer import GrpcBlockTransport
from tui.cluster import BLOCK_SIZE, LocalCluster
from tui.commands import readable
from tui.monitor import GOOD, Monitor, listing, plural, short

T = TypeVar("T")

#: Demo transfers wait after each chunk, or they would end before anyone sees them.
DEMO_BYTES_PER_S = 720 * 1024
SAMPLE_SIZE = int(BLOCK_SIZE * 5.6)


class Problem(Exception):
    pass


def size_text(count: float) -> str:
    for unit in ("B", "KB", "MB"):
        if count < 1000 or unit == "MB":
            break
        count /= 1024
    return f"{count:.0f} {unit}" if unit != "MB" else f"{count:.1f} {unit}"


@dataclass
class Transfer:
    """Progress of the upload or download in course, measured in real bytes."""

    kind: str  # "write" | "read"
    path: str
    blocks: dict[str, tuple[str, float]] = field(default_factory=dict)  # block -> (addr, part done)
    touched: dict[str, float] = field(default_factory=dict)  # block -> monotonic time


class Session:
    def __init__(
        self,
        monitor: Monitor,
        users: dict[str, str],
        cluster: LocalCluster | None = None,
        slow: bool = True,
    ) -> None:
        self.monitor = monitor
        self.cluster = cluster
        self.passwords = users
        self.user = next(iter(users))
        self.selected: str | None = None  # path of the file on screen
        self.transfer: Transfer | None = None
        self.subject: str | None = None  # what a typed command is about, to explain its problems
        self.folder = f"/users/{self.user}"  # where typed commands start from
        self.locks: dict[str, str] = {}  # path -> lock id
        self.slow = slow and cluster is not None
        self._clients: dict[str, DFShaClient] = {}
        self._samples = 0

    # ---- plumbing --------------------------------------------------------

    def _on_chunk(self, kind: str, block_id: str, addr: str, done: int, total: int) -> None:
        transfer = self.transfer
        if transfer is None:
            return
        previous = transfer.blocks.get(block_id, ("", 0.0))[1] * total
        transfer.blocks[block_id] = (addr, done / total if total else 1.0)
        transfer.touched[block_id] = time.monotonic()
        if self.slow:
            time.sleep(max(0.0, done - previous) / DEMO_BYTES_PER_S / (1 if kind == "write" else 3))

    def _call(self, action: Callable[[DFShaClient], T], user: str | None = None) -> T:
        """Runs ``action`` as a user against the current leader."""
        user = user or self.user
        leader = self.monitor.leader
        if leader is None:
            raise Problem("No NameNode is leading right now. Try again in a few seconds.")
        client = self._clients.get(user)
        if client is None:
            client = DFShaClient(
                [n.url for n in self.monitor.namenodes.values()],
                block_transport=GrpcBlockTransport(chunk_size=16 * 1024, on_chunk=self._on_chunk),
            )
            self._clients[user] = client
        urls = [f"{n.url}/" for n in self.monitor.namenodes.values()]
        client.http.base_urls = sorted(urls, key=lambda url: url != f"{leader.url}/")
        try:
            if not client.authenticated:
                client.login(user, self.passwords[user])
            try:
                return action(client)
            except AuthenticationError as error:
                if error.status_code != 401:
                    raise
                client.login(user, self.passwords[user])
                return action(client)
        except (DFShaError, grpc.RpcError, OSError, ValueError) as error:
            raise Problem(self._explain(error, user)) from error

    def _explain(self, error: Exception, user: str) -> str:
        code = getattr(error, "code", None)
        name = short(self.subject or self.selected or "this file")
        sentences = {
            "FORBIDDEN": f"{user} has no permission to do that with {name}",
            "LOCKED": f"{name} is locked by someone else",
            "NOT_ENOUGH_DATANODES": "Not enough DataNodes are alive to store 3 copies",
            "ALREADY_EXISTS": "A file with that name already exists",
            "FILE_NOT_FOUND": "There is no file with that name",
            "USER_NOT_FOUND": "There is no user with that name",
            "INSUFFICIENT_REPLICAS": "Not enough copies were confirmed. Try again in a few seconds",
            "NOT_LEADER": "The leader is changing. Try again in a few seconds",
        }
        if isinstance(code, str) and code in sentences:
            return f"{sentences[code]} ({getattr(error, 'status_code', '')} {code})"
        if isinstance(error, grpc.RpcError) or "Replication failed" in str(error):
            return "A DataNode did not answer. The cluster needs a few seconds to notice, try again"
        if isinstance(error, FileNotFoundError):
            return f"There is no file {error.filename or error} on your computer"
        if isinstance(error, NotADirectoryError):
            return f"{error} is not a folder"
        if "live replicas" in str(error):
            lost = self.monitor.out_of_reach(self.subject or self.selected)
            if lost:
                numbers = [str(number) for _, number in lost]
                return (f"{name} can not be read now: {'block' if len(lost) == 1 else 'blocks'} {listing(numbers)} "
                        f"{'is' if len(lost) == 1 else 'are'} only on machines that are off")
            return f"A machine with blocks of {name} did not answer. Try again in a few seconds"
        return str(error)

    def _path(self) -> str:
        if self.selected is None:
            raise Problem("There is no file selected. Upload one first.")
        return self.selected

    # ---- setup -----------------------------------------------------------

    def prepare_demo(self) -> None:
        """Creates the two accounts and the sample files of a new local cluster."""
        for user, password in self.passwords.items():
            DFShaClient([self.monitor.leader.url]).register(user, password)
        slow, self.slow = self.slow, False
        try:
            for name, blocks, line in (
                ("voyage.log", 4.7, "{i:05d} wind {a} knots, heading {b}\n"),
                ("atlas.csv", 2.4, "{i},{a},{b}\n"),
                ("crew.json", 0.2, '{{"id": {i}, "cabin": {a}}}\n'),
            ):
                source = random.Random(name)
                rows, size, i = [], 0, 0
                while size < blocks * BLOCK_SIZE:
                    rows.append(line.format(i=i, a=source.randrange(40), b=source.randrange(360)))
                    size += len(rows[-1])
                    i += 1
                self._put_bytes("".join(rows).encode(), f"/users/{self.user}/{name}")
        finally:
            self.slow = slow

    # ---- files -----------------------------------------------------------

    def _put_bytes(self, data: bytes, path: str) -> None:
        with tempfile.TemporaryDirectory(prefix="dfsha-") as folder:
            source = Path(folder) / "data"
            source.write_bytes(data)
            self._put(source, path)

    def _put(self, source: Path, path: str) -> None:
        self.transfer = Transfer("write", path)
        try:
            self._call(lambda client: client.put_file(source, path))
        finally:
            self.transfer = None

    def upload(self) -> None:
        """Uploads a new sample file, big enough to watch its blocks."""
        before, taken = self.selected, {short(f["path"]) for f in self.monitor.files}
        while True:
            self._samples += 1
            name = f"sample-{self._samples}.bin"
            if name not in taken:
                break
        self.selected = path = f"/users/{self.user}/{name}"
        try:
            self._put_bytes(secrets.token_bytes(SAMPLE_SIZE), path)
        except Problem:
            self.selected = before
            raise

    def read_back(self) -> dict[str, Any]:
        """Reads the selected file and checks its SHA-256, without keeping it."""
        path = self._path()
        with tempfile.TemporaryDirectory(prefix="dfsha-") as folder:
            return self._call(lambda client: self._get(client, path, Path(folder) / "data"))

    def _get(self, client: DFShaClient, path: str, target: Path, keep: bool = False) -> dict[str, Any]:
        started = time.monotonic()
        self.transfer = Transfer("read", path)
        try:
            result = client.get_file(path, target)
            addresses = {addr for addr, _ in self.transfer.blocks.values()}
        finally:
            self.transfer = None
        nodes = sorted(n for n, d in self.monitor.datanodes.items() if d["addr"] in addresses)
        result.update(nodes=nodes, seconds=time.monotonic() - started)
        self.monitor.say(
            f"{short(path)} came back whole: {size_text(result['size'])}"
            f" from {listing(nodes) if nodes else 'the cluster'}, SHA-256 matches"
            + (f", saved in {target}" if keep else ""), GOOD)
        return result

    # ---- typed commands --------------------------------------------------

    def run(self, args: argparse.Namespace) -> list[str] | None:
        """Runs a command of the CLI. Returns the lines to show, if it answers something."""
        try:
            return self._call(lambda client: self._run(client, args))
        finally:
            self.subject = None

    def _run(self, client: DFShaClient, args: argparse.Namespace) -> list[str] | None:
        command = args.cmd
        given = next((getattr(args, key) for key in ("remote_path", "path", "src") if hasattr(args, key)), None)
        path = client.resolve_path(given) if given and given != "~" else None
        self.subject = path
        if command == "put":
            source, before = Path(args.local_path).expanduser(), self.selected
            if not source.is_file():
                raise Problem(f"There is no file {source} on your computer")
            if given.endswith("/"):
                path = f"{path}/{source.name}"
            self.transfer, self.selected = Transfer("write", path), path
            try:
                client.put_file(source, path, args.overwrite)
            except BaseException:
                self.selected = before
                raise
            finally:
                self.transfer = None
            return None
        if command == "get":
            target = Path(args.local_path).expanduser()
            self.selected = path
            self._get(client, path, target / short(path) if target.is_dir() else target, keep=True)
            return None
        if command == "unlock":
            wanted = client.resolve_path(args.lock_id)
            args.lock_id = self.locks.get(wanted, args.lock_id)
        result = _execute(client, args)
        self.folder = client.pwd()
        if command == "ls":
            return [e["name"] + ("/" if e.get("type") in {"dir", "directory"} else "") for e in result] or [
                "This folder is empty"]
        if command == "lock":
            self.locks[path] = result["lock_id"]
            self.monitor.say(f"{self.user} locked {short(path)} for {args.ttl} s, lock {result['lock_id']}")
        elif command == "unlock":
            self.locks = {k: v for k, v in self.locks.items() if v != args.lock_id}
            self.monitor.say("The lock is released")
        elif command == "mv":
            target = client.resolve_path(args.dst)
            self.selected = target if self.selected == path else self.selected
            self.monitor.say(f"{short(path)} is now {target}. Its blocks did not move")
        elif command == "rm":
            self.selected = None if self.selected == path else self.selected
            self.monitor.say(f"{short(path)} deleted by {self.user}")
        elif command == "share" or (command == "acl" and args.subject):
            self.monitor.say(f"{args.subject} now has {args.permission} on {short(path)}")
        elif command in {"mkdir", "rmdir", "touch", "cd"}:
            done = {"mkdir": "created", "rmdir": "deleted", "touch": "created, empty", "cd": "is the current folder"}
            self.monitor.say(f"{path or self.folder} {done[command]}")
        else:
            return readable(result)
        return None

    # ---- permissions and locks -------------------------------------------

    def become(self, user: str) -> None:
        if user not in self.passwords:
            raise Problem(f"You can act as {listing(sorted(self.passwords))}")
        self.user = user
        self.folder = self._clients[user].pwd() if user in self._clients else f"/users/{user}"
        self.monitor.say(f"You are {user} now")

    @property
    def other(self) -> str | None:
        """Who the share button is about: the other person of the demo."""
        return next((user for user in self.passwords if user != self.user), None)

    def toggle_share(self) -> None:
        self.share(self.other, "none" if self.is_shared() else "r")

    def is_shared(self) -> bool:
        shared = (self.monitor.file(self.selected) or {}).get("shared_with", {})
        return any(name.removeprefix("user:") == self.other and what != "none" for name, what in shared.items())

    def share(self, user: str, permission: str) -> None:
        if permission not in {"r", "rw", "none"}:
            raise Problem("The permission is r, rw or none")
        path = self._path()
        self._call(lambda client: client.set_acl(path, f"user:{user}", permission))
        what = {"r": "can read", "rw": "can read and change", "none": "can no longer open"}
        self.monitor.say(f"{user} {what[permission]} {short(path)}")

    # ---- processes (demo only) -------------------------------------------

    def _demo(self, name: str) -> LocalCluster:
        if self.cluster is None:
            raise Problem("Machines can only be turned off from here in the demo")
        if name not in self.cluster.ports:
            raise Problem(f"There is no machine called {name}")
        return self.cluster

    def stop(self, name: str) -> None:
        cluster = self._demo(name)
        if not cluster.is_running(name):
            raise Problem(f"{name} is already off")
        cluster.stop(name)
        self.monitor.say(f"{name} turned off", "bad")

    def start(self, name: str) -> None:
        cluster = self._demo(name)
        if cluster.is_running(name):
            raise Problem(f"{name} is already on")
        cluster.start(name)
        self.monitor.say(f"{name} turning on")

    def close(self) -> None:
        for client in self._clients.values():
            client.http.close()


__all__ = ["Problem", "Session", "Transfer", "plural", "size_text"]
