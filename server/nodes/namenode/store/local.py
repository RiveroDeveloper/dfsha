"""SQLite-backed hard state shared by the NameNodes of one machine.

A development alternative to PostgreSQL: it lets two NameNode processes on the
same computer share the namespace, the accounts and the leader lease through one
file, so failover can be run and tested without a database server. It is **not**
meant for several machines, and it has no replication of its own.

The lease and its fencing follow the same rules as ``PostgresDatabase``: a write
is accepted only from the holder of the current, unexpired term, and that check
happens inside the same transaction as the write. Each mutation stores the whole
state as JSON, which is simple and fast enough for the small trees of a demo.
"""
from __future__ import annotations

import json
import sqlite3
import time
from collections import deque
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import asdict
from datetime import UTC, datetime
from typing import TypeVar

from server.common.errors import DfshaError, ErrorCode
from server.common.paths import split_path
from server.nodes.namenode.auth_models import (
    AclEntry,
    ApiKey,
    AuditEntry,
    Group,
    Permission,
    User,
)
from server.nodes.namenode.auth_store import InMemoryAuthStore
from server.nodes.namenode.models import (
    BlockMetadata,
    DirectoryMetadata,
    FileMetadata,
    FileStatus,
)
from server.nodes.namenode.store.memory import InMemoryMetadataStore
from server.nodes.namenode.store.postgres import LeaderGuard, LeaderLease

T = TypeVar("T")

#: The audit trail of a local cluster is kept in memory and bounded.
AUDIT_LIMIT = 1000


class LocalDatabase:
    """One SQLite file with the leader lease and the serialized hard state."""

    def __init__(self, path: str) -> None:
        self.path = path
        self.leader_guard: LeaderGuard | None = None
        self.fencing_required = False
        with self._transaction() as connection:
            connection.execute(
                "CREATE TABLE IF NOT EXISTS leader (singleton INTEGER PRIMARY KEY, "
                "holder TEXT, url TEXT, term INTEGER NOT NULL, expires_at REAL NOT NULL)"
            )
            connection.execute("INSERT OR IGNORE INTO leader VALUES (1, NULL, NULL, 0, 0)")
            connection.execute("CREATE TABLE IF NOT EXISTS state (name TEXT PRIMARY KEY, body TEXT)")

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(self.path, timeout=5, isolation_level=None)
        try:
            connection.execute("PRAGMA synchronous = OFF")  # it only has to outlive the process
            connection.execute("BEGIN IMMEDIATE")
            try:
                yield connection
            except BaseException:
                connection.execute("ROLLBACK")
                raise
            connection.execute("COMMIT")
        finally:
            connection.close()

    @contextmanager
    def write_transaction(self) -> Iterator[sqlite3.Connection]:
        """A transaction that only the current leader may open."""
        with self._transaction() as connection:
            lease = self._read_lease(connection)
            guard = self.leader_guard
            if guard is not None:
                valid = (
                    lease.holder == guard.holder
                    and lease.term == guard.term
                    and lease.lease_expires_at.timestamp() > time.time()
                )
                if not valid:
                    raise DfshaError(
                        ErrorCode.NOT_LEADER, "stale or expired leader lease", leader_url=lease.url
                    )
            elif self.fencing_required:
                raise DfshaError(
                    ErrorCode.NOT_LEADER,
                    "this NameNode has not acquired the leader lease",
                    leader_url=lease.url,
                )
            yield connection

    # ---- leader lease ----------------------------------------------------

    @staticmethod
    def _read_lease(connection: sqlite3.Connection) -> LeaderLease:
        holder, url, term, expires_at = connection.execute(
            "SELECT holder, url, term, expires_at FROM leader"
        ).fetchone()
        return LeaderLease(holder, url, term, datetime.fromtimestamp(expires_at, UTC))

    def acquire_leader(self, holder: str, url: str, lease_s: int) -> LeaderLease | None:
        """Take an expired lease with a new term, or renew this same identity."""
        now = time.time()
        with self._transaction() as connection:
            lease = self._read_lease(connection)
            valid = lease.lease_expires_at.timestamp() > now
            if valid and lease.holder != holder:
                return None
            connection.execute(
                "UPDATE leader SET holder = ?, url = ?, term = ?, expires_at = ?",
                (holder, url, lease.term if valid else lease.term + 1, now + lease_s),
            )
            return self._read_lease(connection)

    def renew_leader(self, holder: str, term: int, lease_s: int) -> LeaderLease | None:
        now = time.time()
        with self._transaction() as connection:
            updated = connection.execute(
                "UPDATE leader SET expires_at = ? WHERE holder = ? AND term = ? AND expires_at > ?",
                (now + lease_s, holder, term, now),
            )
            return self._read_lease(connection) if updated.rowcount else None

    def release_leader(self, holder: str, term: int) -> bool:
        with self._transaction() as connection:
            updated = connection.execute(
                "UPDATE leader SET holder = NULL, url = NULL, expires_at = 0 "
                "WHERE holder = ? AND term = ?",
                (holder, term),
            )
            return updated.rowcount > 0

    def current_leader(self) -> LeaderLease:
        with self._transaction() as connection:
            return self._read_lease(connection)

    # ---- serialized state ------------------------------------------------

    def read_state(self, name: str) -> dict | None:
        with self._transaction() as connection:
            row = connection.execute("SELECT body FROM state WHERE name = ?", (name,)).fetchone()
        return json.loads(row[0]) if row is not None else None

    def mutate(
        self, name: str, operation: Callable[[], T], dump: Callable[[], dict], reload: Callable[[], object]
    ) -> T:
        """Applies ``operation`` in memory and stores the result, or neither of them."""
        try:
            with self.write_transaction() as connection:
                result = operation()
                connection.execute(
                    "INSERT OR REPLACE INTO state VALUES (?, ?)", (name, json.dumps(dump()))
                )
                return result
        except sqlite3.Error:
            reload()
            raise


class LocalMetadataStore(InMemoryMetadataStore):
    """The in-memory namespace, stored in a ``LocalDatabase`` after every change."""

    def __init__(self, database: LocalDatabase, now: float = 0.0) -> None:
        self._ready = False  # the base constructor creates /users before anyone leads
        self.database = database
        super().__init__(now=now)
        self._ready = True

    def load_snapshot(self) -> None:
        """Rebuilds the namespace from the file. A new leader calls this first."""
        state = self.database.read_state("metadata")
        if state is None:
            return
        fresh = InMemoryMetadataStore()
        for path, owner, created_at, modified_at in sorted(
            state["dirs"], key=lambda row: len(split_path(row[0]))
        ):
            segments = split_path(path)
            node = fresh.root if not segments else fresh.stat(path)
            if node is None:
                node = fresh.mkdir(path, owner, created_at)
            node.owner, node.created_at = owner, created_at
        for path, fields in state["files"]:
            blocks = [BlockMetadata(**block) for block in fields.pop("blocks")]
            committed = fields.pop("status") == FileStatus.COMMITTED.value
            file = FileMetadata(**fields, blocks=blocks)
            fresh.create_pending_file(path, file)
            if committed:
                fresh.commit_file(file.file_id, file.modified_at)
        for path, _, _, modified_at in state["dirs"]:  # linking files touched these
            fresh.resolve_dir(path).modified_at = modified_at
        for name in ("root", "_files", "_blocks", "_block_file", "_file_dir", "_pending"):
            setattr(self, name, getattr(fresh, name))

    def _dump(self) -> dict:
        dirs, stack = [], [self.root]
        while stack:
            node = stack.pop()
            dirs.append((node.path(), node.owner, node.created_at, node.modified_at))
            stack.extend(node.children.values())
        # Aborted uploads are not kept: a late report for one is handled as an unknown block.
        # Committed files go first so a pending overwrite of the same path loads after them.
        files = sorted(
            (f for f in self._files.values() if f.status is not FileStatus.ABORTED),
            key=lambda f: f.status is FileStatus.PENDING,
        )
        return {
            "dirs": dirs,
            "files": [
                (self.path_of(f.file_id), {**asdict(f), "status": f.status.value}) for f in files
            ],
        }

    def _mutate(self, operation: Callable[[], T]) -> T:
        if not self._ready:
            return operation()
        return self.database.mutate("metadata", operation, self._dump, self.load_snapshot)

    def mkdir(self, path: str, owner: str, now: float, parents: bool = False) -> DirectoryMetadata:
        return self._mutate(lambda: InMemoryMetadataStore.mkdir(self, path, owner, now, parents))

    def remove_file(self, path: str, now: float) -> FileMetadata:
        return self._mutate(lambda: InMemoryMetadataStore.remove_file(self, path, now))

    def remove_dir(self, path: str, recursive: bool, now: float) -> list[FileMetadata]:
        return self._mutate(lambda: InMemoryMetadataStore.remove_dir(self, path, recursive, now))

    def mv(self, src: str, dst: str, now: float) -> FileMetadata | DirectoryMetadata:
        return self._mutate(lambda: InMemoryMetadataStore.mv(self, src, dst, now))

    def create_pending_file(self, path: str, file: FileMetadata) -> None:
        self._mutate(lambda: InMemoryMetadataStore.create_pending_file(self, path, file))

    def commit_file(self, file_id: str, now: float) -> FileMetadata | None:
        return self._mutate(lambda: InMemoryMetadataStore.commit_file(self, file_id, now))

    def abort_file(self, file_id: str, now: float) -> None:
        self._mutate(lambda: InMemoryMetadataStore.abort_file(self, file_id, now))

    def purge_aborted(self, older_than: float) -> list[FileMetadata]:
        return InMemoryMetadataStore.purge_aborted(self, older_than)  # never stored


class LocalAuthStore(InMemoryAuthStore):
    """Accounts, groups and ACLs, stored in a ``LocalDatabase`` after every change."""

    def __init__(self, database: LocalDatabase) -> None:
        super().__init__()
        self.database = database
        self.degraded = False
        self._audit = deque(maxlen=AUDIT_LIMIT)

    def set_degraded(self, degraded: bool) -> None:
        self.degraded = degraded

    def load_cache(self) -> None:
        state = self.database.read_state("auth") or {"users": [], "keys": [], "groups": [], "acls": []}
        self._users = {row["username"]: User(**row) for row in state["users"]}
        self._api_keys = {row["key_id"]: ApiKey(**row) for row in state["keys"]}
        self._api_keys_by_hash = {key.key_hash: key.key_id for key in self._api_keys.values()}
        self._groups = {
            name: Group(name, owner, set(members)) for name, owner, members in state["groups"]
        }
        self._acls = {
            (path, subject): AclEntry(path, subject, Permission(value))
            for path, subject, value in state["acls"]
        }

    def _dump(self) -> dict:
        return {
            "users": [asdict(user) for user in self._users.values()],
            "keys": [asdict(key) for key in self._api_keys.values()],
            "groups": [(g.name, g.owner, sorted(g.members)) for g in self._groups.values()],
            "acls": [(a.path, a.subject, int(a.permission)) for a in self._acls.values()],
        }

    def _mutate(self, operation: Callable[[], T]) -> T:
        return self.database.mutate("auth", operation, self._dump, self.load_cache)

    def create_user(self, user: User) -> None:
        self._mutate(lambda: InMemoryAuthStore.create_user(self, user))

    def create_api_key(self, api_key: ApiKey) -> None:
        self._mutate(lambda: InMemoryAuthStore.create_api_key(self, api_key))

    def revoke_api_key(self, key_id: str, now: float) -> ApiKey | None:
        return self._mutate(lambda: InMemoryAuthStore.revoke_api_key(self, key_id, now))

    def create_group(self, group: Group) -> None:
        self._mutate(lambda: InMemoryAuthStore.create_group(self, group))

    def update_group_members(self, name: str, members: set[str]) -> Group:
        return self._mutate(lambda: InMemoryAuthStore.update_group_members(self, name, members))

    def set_acl(self, entry: AclEntry) -> None:
        self._mutate(lambda: InMemoryAuthStore.set_acl(self, entry))

    def remove_acl_subtree(self, path: str) -> None:
        self._mutate(lambda: InMemoryAuthStore.remove_acl_subtree(self, path))

    def audit_entries(self) -> list[AuditEntry]:
        return list(self._audit)


__all__ = ["LocalAuthStore", "LocalDatabase", "LocalMetadataStore"]
