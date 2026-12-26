"""The live block map for monitors, and the locks of API.md Section 4.4."""
from __future__ import annotations

import pytest
from argon2 import PasswordHasher
from fastapi.testclient import TestClient

from server.common.config import MiB
from server.common.errors import ErrorCode
from server.nodes.namenode.api.app import create_app
from server.nodes.namenode.auth_models import User
from server.nodes.namenode.tests.helpers import (
    add_nodes,
    code_of,
    commit_body,
    confirm_all,
    upload,
)


@pytest.fixture(autouse=True)
def home(nn, clock) -> None:
    nn.store.mkdir("/users/ana", "ana", clock.time())


def test_map_follows_an_upload_a_failure_and_the_repair(nn, clock):
    nodes = add_nodes(nn, 4)
    plan = nn.prepare_file_upload("/users/ana/a", 5 * MiB, "ana")
    file = nn.describe_cluster()["files"][0]
    assert file["status"] == "PENDING"
    assert all(len(b["pipeline"]) == 3 and not b["replicas"] for b in file["blocks"])

    confirm_all(nn, plan)
    nn.commit_file_upload(plan.file.file_id, commit_body(plan))
    block = nn.describe_cluster()["files"][0]["blocks"][0]
    dead = block["replicas"][0]
    clock.advance(nn.settings.dead_node_timeout_s + 1)
    for node in nodes:
        if node != dead:
            nn.record_heartbeat(node, 10**9, 0)
    nn.check_liveness()
    nn.scan_replication()

    state = nn.describe_cluster()
    block = state["files"][0]["blocks"][0]
    assert dead not in block["replicas"] and block["unreachable"] == [dead]
    assert len(block["copying_to"]) == 1
    assert {n["node_id"]: n["alive"] for n in state["datanodes"]}[dead] is False


def test_map_counts_what_each_node_holds_and_limits_files(nn):
    add_nodes(nn, 3)
    upload(nn, "/users/ana/a", 5 * MiB)
    upload(nn, "/users/ana/b", MiB)
    state = nn.describe_cluster(limit=1)
    assert state["total_files"] == 2 and [f["path"] for f in state["files"]] == ["/users/ana/a"]
    assert [(n["blocks"], n["bytes"]) for n in state["datanodes"]] == [(3, 6 * MiB)] * 3


def test_only_an_administrator_sees_the_map(nn, clock):
    nn.auth_store.create_user(User(
        "root", PasswordHasher(time_cost=1, memory_cost=8192).hash("root-password"), "admin", clock.time()))
    client = TestClient(create_app(nn))

    def ask(name: str, password: str) -> int:
        token = client.post("/v1/auth/login", json={"username": name, "password": password}).json()
        return client.get("/v1/admin/cluster", headers={"Authorization": f"Bearer {token['access_token']}"}).status_code

    assert client.get("/v1/admin/cluster").status_code == 401
    assert ask("ana", "test-password") == 403
    assert ask("root", "root-password") == 200


def test_no_repair_is_ordered_until_every_node_could_report(nn, clock):
    nodes = add_nodes(nn, 4)
    upload(nn, "/users/ana/a", MiB)
    nn.begin_failover_grace()
    nn.cluster.replicas.clear()
    nn.record_block_received(nodes[0], nn.store.files()[0].blocks[0].block_id, MiB, "0" * 64)
    assert nn.scan_replication().scheduled == 0
    assert nn.describe_cluster()["rebuilding"] is True
    clock.advance(nn.settings.failover_grace_s + 1)
    assert nn.scan_replication().scheduled == 1


@pytest.fixture
def shared(nn, clock):
    """A file of ana that leo may read and change."""
    add_nodes(nn, 3)
    nn.auth_store.create_user(User("leo", "x", "user", clock.time()))
    upload(nn, "/users/ana/a", MiB)
    nn.set_acl("/users/ana", "user:leo", "rw")
    return "/users/ana/a"


def test_an_exclusive_lock_stops_reads_and_changes_by_others(nn, clock, shared):
    nn.lock_path(shared, "ana", "exclusive", ttl_s=60)
    assert code_of(lambda: nn.get_file_blocks(shared, "leo")) is ErrorCode.LOCKED
    assert code_of(lambda: nn.rm(shared, user="leo")) is ErrorCode.LOCKED
    assert code_of(
        lambda: nn.prepare_file_upload(shared, 1, "leo", overwrite=True, user="leo")) is ErrorCode.LOCKED
    assert nn.get_file_blocks(shared, "ana").path == shared  # never blocked by your own lock
    clock.advance(61)
    assert nn.get_file_blocks(shared, "leo").path == shared


def test_a_shared_lock_still_lets_others_read(nn, shared):
    nn.lock_path(shared, "ana", "shared")
    assert nn.get_file_blocks(shared, "leo").path == shared
    assert code_of(lambda: nn.rm(shared, user="leo")) is ErrorCode.LOCKED
