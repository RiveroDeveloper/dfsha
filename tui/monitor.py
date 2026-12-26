"""Watches the cluster through its REST API and notices what changed.

Nothing here is invented for the screen: every state comes from ``/v1/ha/status``
and ``/v1/admin/cluster``, and every event is a difference between two answers.
"""
from __future__ import annotations

import asyncio
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import httpx

#: A file is committed with 2 of its 3 copies; the last one is confirmed a moment later.
SETTLE_S = 3.0

NORMAL, GOOD, BAD = "normal", "good", "bad"


def plural(count: int, word: str) -> str:
    return f"{count} {word}" + ("" if count == 1 else "s")


def copies(count: int) -> str:
    return f"{count} cop" + ("y" if count == 1 else "ies")


def listing(names: list[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def short(path: str) -> str:
    return path.rsplit("/", 1)[-1]


@dataclass
class Event:
    text: str
    tone: str = NORMAL
    at: float = field(default_factory=time.time)


@dataclass
class NameNode:
    name: str
    url: str
    role: str = "starting"  # starting | leader | standby | down
    term: int = 0


class Monitor:
    def __init__(self, urls: dict[str, str], credentials: tuple[str, str], interval: float) -> None:
        self.namenodes = {name: NameNode(name, url) for name, url in urls.items()}
        self.credentials = credentials
        self.interval = interval
        self.map: dict[str, Any] | None = None
        self.events: deque[Event] = deque(maxlen=200)
        self.gained: dict[tuple[str, str], float] = {}  # (block, node) -> when the copy appeared
        #: (block, node) -> (when it left, source, whether it already arrived)
        self.trips: dict[tuple[str, str], tuple[float, str, bool]] = {}
        self.changed = 0  # grows with every new answer, so a view knows when to repaint
        self.lease_until = 0.0  # when the last known leader stops being one if it is not heard
        self._token: str | None = None
        self._last_leader: str | None = None
        self._down: set[str] = set()
        self.settling: dict[str, float] = {}  # new file -> when to stop expecting its last copies
        self.seen: list[str] = []  # every DataNode ever reported: a new leader forgets the dead ones

    # ---- questions the view asks -----------------------------------------

    @property
    def leader(self) -> NameNode | None:
        leaders = [n for n in self.namenodes.values() if n.role == "leader"]
        return max(leaders, key=lambda n: n.term) if leaders else None

    @property
    def files(self) -> list[dict[str, Any]]:
        return self.map["files"] if self.map else []

    @property
    def datanodes(self) -> dict[str, dict[str, Any]]:
        return {n["node_id"]: n for n in self.map["datanodes"]} if self.map else {}

    @property
    def rebuilding(self) -> bool:
        return bool(self.map and self.map["rebuilding"])

    def file(self, path: str | None) -> dict[str, Any] | None:
        found = [f for f in self.files if f["path"] == path]
        return found[-1] if found else None  # a pending overwrite sorts after the old version

    def short_of_copies(self, path: str | None = None) -> int:
        """Blocks of stored files with fewer live copies than they should have."""
        return sum(
            len(block["replicas"]) < file["replication"]
            for file in self.files
            if file["status"] == "COMMITTED" and path in (None, file["path"])
            and file["file_id"] not in self.settling
            for block in file["blocks"]
        )

    def out_of_reach(self, path: str | None = None) -> list[tuple[str, int]]:
        """Blocks that no machine that is on can give, as (path, number)."""
        if self.rebuilding:
            return []  # the new leader has not been told yet who has them
        return [(file["path"], block["index"] + 1) for file in self.files
                if file["status"] == "COMMITTED" and path in (None, file["path"])
                for block in file["blocks"] if not block["replicas"]]

    def say(self, text: str, tone: str = NORMAL) -> None:
        self.events.append(Event(text, tone))
        self.changed += 1

    # ---- polling ---------------------------------------------------------

    async def run(self) -> None:
        # One client per task: a dead NameNode must not delay the others.
        await asyncio.gather(
            *(self._watch_namenode(node) for node in self.namenodes.values()), self._watch_map()
        )

    async def _watch_namenode(self, node: NameNode) -> None:
        async with httpx.AsyncClient(timeout=1.0) as http:
            while True:
                before = (node.role, node.term)
                try:
                    status = (await http.get(f"{node.url}/v1/ha/status")).raise_for_status().json()
                except (httpx.HTTPError, ValueError):
                    if node.role != "starting":
                        node.role = "down"
                else:
                    node.role, node.term = status["role"], status["term"]
                    if node.role == "leader" and status.get("lease_expires_at"):
                        self.lease_until = datetime.fromisoformat(status["lease_expires_at"]).timestamp()
                if before != (node.role, node.term):
                    self.changed += 1
                    self._note_leader()
                await asyncio.sleep(0.4)

    def _note_leader(self) -> None:
        leader = self.leader
        if leader is None or leader.name == self._last_leader:
            return
        if self._last_leader is not None:
            self.say(f"{leader.name} leads now, term {leader.term}", GOOD)
        self._last_leader = leader.name

    async def _watch_map(self) -> None:
        async with httpx.AsyncClient(timeout=3.0) as http:
            while True:
                leader = self.leader
                if leader is not None:
                    try:
                        answer = await self._read_map(http, leader)
                    except (httpx.HTTPError, ValueError):
                        answer = None  # the next status check decides whether the leader is down
                    if answer is not None:
                        self.update(answer)
                await asyncio.sleep(self.interval)

    async def _read_map(self, http: httpx.AsyncClient, leader: NameNode) -> dict[str, Any] | None:
        if self._token is None:
            username, password = self.credentials
            answer = await http.post(
                f"{leader.url}/v1/auth/login", json={"username": username, "password": password}
            )
            self._token = answer.raise_for_status().json()["access_token"]
        answer = await http.get(
            f"{leader.url}/v1/admin/cluster", headers={"Authorization": f"Bearer {self._token}"}
        )
        if answer.status_code == 401:
            self._token = None
            return None
        return answer.raise_for_status().json()

    # ---- differences -----------------------------------------------------

    def update(self, new: dict[str, Any]) -> None:
        old, self.map = self.map, new
        self.seen = sorted({*self.seen, *(n["node_id"] for n in new["datanodes"])})
        self.changed += 1
        if old is None:
            return
        self._compare_nodes(old, new)
        if old["term"] == new["term"]:
            self._compare_files(old, new)

    def _arrive(self, block: dict[str, Any], node: str, now: float) -> None:
        """Remembers where a new copy came from: the plan of the upload or of the repair."""
        key, line = (block["block_id"], node), block["pipeline"]
        if key in self.trips:
            began, source, _ = self.trips[key]
            self.trips[key] = (began, source, True)
        elif node in line[1:]:
            self.trips[key] = (now, line[line.index(node) - 1], True)

    def _compare_nodes(self, old: dict[str, Any], new: dict[str, Any]) -> None:
        before = {n["node_id"]: n["alive"] for n in old["datanodes"]}
        for node in new["datanodes"]:
            name, was = node["node_id"], before.get(node["node_id"])
            if was and not node["alive"]:
                limit = new["dead_node_timeout_s"]
                self.say(f"{name} is down: no heartbeat in {limit} s", BAD)
                self._down.add(name)
            elif node["alive"] and name in self._down:  # a new leader may not have known it
                self.say(f"{name} is back", GOOD)
                self._down.discard(name)

    def _compare_files(self, old: dict[str, Any], new: dict[str, Any]) -> None:
        now = time.monotonic()
        alive = {n["node_id"] for n in new["datanodes"] if n["alive"]}
        known = {b["block_id"]: b for f in old["files"] for b in f["blocks"]}
        stored = {f["file_id"] for f in old["files"] if f["status"] == "COMMITTED"}
        short_before = short_after = trimmed = 0
        for file in new["files"]:
            started: set[str] = set()
            blocks = 0
            if file["status"] == "COMMITTED" and file["file_id"] not in stored:
                self.settling[file["file_id"]] = now + SETTLE_S
            settling = file["file_id"] in self.settling
            if new["rebuilding"] and file["file_id"] in stored and not settling:
                continue  # a new leader learns the copies again; that is not a change in them
            for block in file["blocks"]:
                was = known.get(block["block_id"])
                has = set(block["replicas"])
                had = set(was["replicas"]) if was else set()
                for node in has - had:
                    self.gained[block["block_id"], node] = now
                    self._arrive(was or block, node, now)
                for node in set(block["copying_to"]) - set(was["copying_to"] if was else ()):
                    self.trips[block["block_id"], node] = (now, block["copying_from"].get(node, ""), False)
                if was is None or settling or file["file_id"] not in stored:
                    continue
                targets = set(block["copying_to"]) - set(was["copying_to"])
                started |= targets
                blocks += bool(targets)
                short_before += len(had) < file["replication"]
                short_after += len(has) < file["replication"]
                trimmed += len((had - has) & alive) if len(has) >= file["replication"] else 0
            if started:
                self.say(f"copying {plural(blocks, 'block')} of {short(file['path'])}"
                         f" to {listing(sorted(started))}")
            total = sum(len(b["replicas"]) for b in file["blocks"])
            whole = total >= file["replication"] * len(file["blocks"])
            if settling and (whole or now > self.settling[file["file_id"]]):
                del self.settling[file["file_id"]]
                self.say(f"{short(file['path'])} stored: {plural(len(file['blocks']), 'block')},"
                         f" {copies(total)}", GOOD)
        if short_before and not short_after:
            self.say(f"every block has its {new['replication']} copies again", GOOD)
        if trimmed:
            self.say(f"{trimmed} extra {'copy' if trimmed == 1 else 'copies'} deleted")
        self.trips = {key: trip for key, trip in self.trips.items() if now - trip[0] < 5}
        self.gained = {key: at for key, at in self.gained.items() if now - at < 5}
