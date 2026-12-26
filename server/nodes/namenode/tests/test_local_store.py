"""The SQLite store that lets two NameNodes of one machine share state and lease."""
from __future__ import annotations

import time

import pytest

from server.common.config import ConfigError, MiB, Settings
from server.common.errors import DfshaError, ErrorCode
from server.nodes.namenode.auth_context import reset_principal, set_principal
from server.nodes.namenode.core import Namenode
from server.nodes.namenode.models import FileStatus
from server.nodes.namenode.store.local import LocalDatabase
from server.nodes.namenode.tests.helpers import add_nodes, checksum_of, code_of, upload


def make(path, name: str, lease_s: int = 2) -> Namenode:
    return Namenode(Settings(
        block_size=4 * MiB, block_token_secret="s", jwt_secret="j" * 32, lease_s=lease_s,
        namenode_id=name, namenode_url=f"http://{name}", admin_user="ana",
        admin_password="test-password", local_store_path=str(path / "meta.db"),
    ))


def test_postgres_and_local_store_are_exclusive():
    with pytest.raises(ConfigError):
        Settings(postgres_dsn="postgresql://x", local_store_path="y")


def test_only_one_node_holds_the_lease_and_each_takeover_raises_the_term(tmp_path):
    database = LocalDatabase(str(tmp_path / "meta.db"))
    first = database.acquire_leader("nn1", "u1", 30)
    assert first.term == 1
    assert database.acquire_leader("nn2", "u2", 30) is None
    assert database.renew_leader("nn1", 1, 30).term == 1
    assert database.renew_leader("nn2", 1, 30) is None
    assert database.release_leader("nn1", 1)
    second = database.acquire_leader("nn2", "u2", 30)
    assert (second.holder, second.term) == ("nn2", 2)


async def test_the_standby_takes_over_with_files_accounts_and_permissions(tmp_path):
    one, two = make(tmp_path, "nn1"), make(tmp_path, "nn2")
    await one.refresh_leadership()
    await two.refresh_leadership()
    assert one.is_leader and not two.is_leader
    add_nodes(one, 4)
    one.register_user("leo", "test-password")
    one.mkdir("/users/ana/logs", "ana", user="ana")
    token = set_principal("ana")
    try:
        plan = upload(one, "/users/ana/logs/a.bin", 9 * MiB)
        pending = one.prepare_file_upload("/users/ana/b.bin", MiB, "ana")
    finally:
        reset_principal(token)
    one.set_acl("/users/ana/logs/a.bin", "user:leo", "r", user="ana")

    time.sleep(2.1)  # nn1 stops renewing, as if it had been killed
    await two.refresh_leadership()

    assert two.is_leader and two.term == 2
    file = two.stat("/users/ana/logs/a.bin", user="leo")
    assert [b.checksum for b in file.blocks] == [checksum_of(p.block.block_id) for p in plan.blocks]
    assert two.store.get_file_by_id(pending.file.file_id).status is FileStatus.PENDING
    assert two.login("ana", "test-password")["access_token"]
    # the old leader wakes up believing it still leads: its writes are refused
    assert code_of(lambda: one.mkdir("/users/ana/late", "ana", user="ana")) is ErrorCode.NOT_LEADER
    assert two.store.stat("/users/ana/late") is None


async def test_a_failed_change_is_not_stored(tmp_path):
    node = make(tmp_path, "nn1", lease_s=30)
    await node.refresh_leadership()
    with pytest.raises(DfshaError):
        node.mkdir("/users/ana/a/b/c", "ana", user="ana")
    node.store.load_snapshot()
    assert node.store.stat("/users/ana/a") is None
