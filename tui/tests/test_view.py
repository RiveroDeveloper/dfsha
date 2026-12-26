"""The screen against a made-up cluster state: fast, and with no processes."""
from __future__ import annotations

import random

import pytest
from textual.events import Paste

from client.cli import _build_parser
from tui.app import DfshaApp
from tui.commands import CLI, available, parse, readable, split
from tui.monitor import Monitor
from tui.session import Session


def cluster_map(nodes: int = 5, blocks: int = 5, **changes) -> dict:
    names = [f"dn{i + 1}" for i in range(nodes)]
    state = {
        "node_id": "nn1", "term": 1, "rebuilding": False, "block_size": 1, "replication": 3,
        "dead_node_timeout_s": 4, "total_files": 1, "locks": [],
        "datanodes": [{"node_id": n, "addr": n, "alive": True, "seconds_since_heartbeat": 0.2,
                       "blocks": 3, "bytes": 3 << 18, "free_bytes": 1} for n in names],
        "files": [{"file_id": "f", "path": "/users/ana/a.log", "owner": "ana", "size": blocks << 18,
                   "status": "COMMITTED", "replication": 3, "checksum": "c", "shared_with": {},
                   "blocks": [{"block_id": f"b{i}", "index": i, "size": 1 << 18, "checksum": "c",
                               "replicas": [names[(i + k) % nodes] for k in range(3)], "unreachable": [],
                               "pipeline": [], "copying_to": [], "copying_from": {}} for i in range(blocks)]}],
    }
    state.update(changes)
    return state


@pytest.fixture
def app() -> DfshaApp:
    monitor = Monitor({"nn1": "http://127.0.0.1:9", "nn2": "http://127.0.0.1:9"}, ("a", "b"), 9)
    app = DfshaApp(monitor, Session(monitor, {"ana": "x", "leo": "y"}))
    monitor.namenodes["nn1"].role, monitor.namenodes["nn1"].term = "leader", 1
    monitor.update(cluster_map())

    async def idle() -> None:
        pass

    monitor.run = idle  # nothing to poll here
    return app


def text(app: DfshaApp) -> str:
    app.paint()
    return "\n".join("".join(cell[0] for cell in row) for row in app._rows)


@pytest.mark.parametrize("size", [(90, 28), (96, 30), (200, 60)])
@pytest.mark.parametrize("nodes, blocks", [(3, 1), (5, 6), (8, 40)])
async def test_the_whole_picture_fits(app, size, nodes, blocks):
    app.monitor.update(cluster_map(nodes, blocks))
    async with app.run_test(size=size) as pilot:
        assert "What you can do" in text(app) and "type a command" in text(app)
        app.ready = True
        app.session.selected = "/users/ana/a.log"
        await pilot.press("enter")
        screen = text(app)
        assert "in charge" in screen and "in reserve" not in screen  # nn2 has not answered yet
        assert all(f"dn{i + 1}" in screen for i in range(nodes))
        assert f"cut into {blocks} block" in screen and "Quit" in screen and "ana /users/ana ›" in screen
        assert ("+" in screen) == (blocks == 40 and size[0] < 200)


async def test_a_small_window_asks_for_more_room(app):
    async with app.run_test(size=(60, 20)) as pilot:
        assert "at least 90 by 28" in text(app)
        await pilot.press("enter")
        assert "at least 90 by 28" in text(app)


async def test_a_failure_is_told_with_words_and_not_only_colors(app):
    async with app.run_test(size=(96, 30)) as pilot:
        await pilot.press("enter")
        down = cluster_map()
        down["datanodes"][0]["alive"] = False
        block = down["files"][0]["blocks"][0]
        block.update(replicas=["dn2", "dn3"], unreachable=["dn1"], copying_to=["dn4"], copying_from={"dn4": "dn2"})
        app.monitor.update(down)
        screen = text(app)
        assert "dn1 is off. The others are making new copies" in screen
        assert "copying 1 block of a.log to dn4" in screen
        app.monitor.update(cluster_map())
        assert "every block has its 3 copies again" in text(app)


async def test_a_block_with_no_copy_left_is_not_called_safe(app):
    async with app.run_test(size=(96, 30)) as pilot:
        await pilot.press("enter")
        down = cluster_map()
        down["files"][0]["blocks"][0].update(replicas=[], unreachable=["dn1", "dn2", "dn3"])
        app.monitor.update(down)
        assert "1 block of a.log can not be read now" in text(app) and "nothing was lost" not in text(app)


async def test_several_machines_off_are_told_right(app):
    async with app.run_test(size=(96, 30)) as pilot:
        await pilot.press("enter")
        down = cluster_map()
        for node in down["datanodes"][:2]:
            node["alive"] = False
        down["files"][0]["blocks"][0].update(replicas=["dn3"], unreachable=["dn1", "dn2"], copying_to=["dn4"],
                                             copying_from={"dn4": "dn3"})
        app.monitor.update(down)
        screen = " ".join(text(app).split())
        assert "dn1 and dn2 are off." in screen and "of the blocks they had" in screen


async def test_a_normal_upload_never_looks_like_a_failure(app):
    async with app.run_test(size=(96, 30)) as pilot:
        await pilot.press("enter")
        app.monitor.update(cluster_map(files=[]))
        assert "Nothing is stored yet" in text(app)
        almost = cluster_map()
        almost["files"][0]["blocks"][0]["replicas"].pop()
        app.monitor.update(almost)
        app.session.selected = "/users/ana/a.log"
        screen = text(app)
        assert "The last ones are arriving" in screen
        assert "fewer copies" not in screen and "stored:" not in screen
        app.monitor.update(cluster_map())
        screen = text(app)
        assert "a.log stored: 5 blocks, 15 copies" in screen and "again" not in screen


async def test_a_file_stored_while_the_leader_gets_ready_is_told(app):
    async with app.run_test(size=(96, 30)) as pilot:
        await pilot.press("enter")
        app.monitor.update(cluster_map(files=[], rebuilding=True))
        app.monitor.update(cluster_map(rebuilding=True))
        assert "a.log stored: 5 blocks, 15 copies" in text(app)


async def test_a_new_leader_does_not_look_like_a_disaster(app):
    async with app.run_test(size=(96, 30)) as pilot:
        await pilot.press("enter")
        new = cluster_map(term=2, rebuilding=True, node_id="nn2", datanodes=[])
        for block in new["files"][0]["blocks"]:
            block["replicas"] = []
        app.monitor.update(new)
        screen = text(app)
        assert "telling it which blocks it has" in screen
        assert "can not be read" not in screen and "is off" not in screen
        assert all(f"dn{i}" in screen for i in range(1, 6))  # nobody vanishes from the map


async def test_arrows_reach_everything_and_the_line_below_says_what_enter_does(app):
    app.session.selected = "/users/ana/a.log"
    async with app.run_test(size=(96, 30)) as pilot:
        await pilot.press("enter")
        text(app)
        reached = set()
        for key in ["left"] * 5 + ["right"] * 5 + ["up", "right", "right", "right", "right", "left", "left", "left",
                                                   "left", "up", "right", "right", "left", "left"]:
            await pilot.press(key)
            assert "Enter  " in text(app)
            reached.add(app.look.focus)
        assert reached == {(t.kind, t.value) for t in app.look.targets}


async def test_a_click_does_what_the_button_says(app):
    async with app.run_test(size=(96, 30)) as pilot:
        text(app)
        button = next(t for t in app.look.targets if t.value == "help")
        await pilot.click(offset=(button.x + 1, button.y))
        assert app.look.sheet and "How to use it" in text(app)
        await pilot.press("escape")
        assert app.look.sheet is None


async def test_typing_completes_and_explains(app):
    async with app.run_test(size=(96, 30)) as pilot:
        await pilot.press("s", "h")
        assert "share <name> user:<who> <r|rw|none>" in text(app)
        await pilot.press("tab")
        assert app.look.prompt == "share "
        app.ready = True
        await pilot.press("enter")
        assert "Use it like this: share <name>" in text(app)
        await pilot.press(*"stop", "enter")  # not a demo cluster
        assert "There is no command stop" in text(app)
        await pilot.press("x", "up", "up")
        assert app.look.prompt == "share "
        await pilot.press("escape")
        assert app.look.prompt == ""


async def test_a_dragged_file_becomes_a_command(app, tmp_path):
    (tmp_path / "my notes.txt").write_text("x")
    async with app.run_test(size=(96, 30)):
        app.on_paste(Paste(f'"{tmp_path / "my notes.txt"}"'))
        assert split(app.look.prompt) == ["put", str(tmp_path / "my notes.txt"), "my notes.txt"]


async def test_black_and_white_swap(app):
    async with app.run_test(size=(96, 30)) as pilot:
        text(app)
        assert max(app._rows[0][0][2]) < 40
        await pilot.press(*"theme", "enter")
        text(app)
        assert min(app._rows[0][0][2]) > 200


def test_every_command_of_the_cli_is_here():
    actions = next(a for a in _build_parser()._actions if isinstance(a.choices, dict))
    session_only = {"shell", "login", "logout"}  # the interface already opened the session
    assert set(actions.choices) - session_only == {command[1] for command in CLI}


def test_words_are_read_as_the_cli_reads_them():
    assert split(r'/put "C:\My files\a b.txt" new.txt') == ["put", r"C:\My files\a b.txt", "new.txt"]
    assert split("/") == [] and split("  ") == []
    assert parse(["lock", "a", "--ttl", "5"]).ttl == 5
    assert parse(["lock"]) is None and parse(["ls", "--help"]) is None
    assert readable([]) == ["Nothing here yet"] and readable({"a_b": None}) == ["a b  none"]


@pytest.mark.parametrize("seed", [1, 2, 3])
async def test_random_keys_never_break_the_screen(app, seed):
    source = random.Random(seed)
    app.do = lambda *_, **__: None  # keys only: no cluster behind
    app.exit = lambda *_, **__: None
    keys = ["left", "right", "up", "down", "enter", "escape", "tab", "backspace", "slash", "home", "end",
            "delete", "pageup", "pagedown", "space", "ñ", "日", *"kurtqo", *(c[1][0] for c in available(True))]
    async with app.run_test(size=(96, 30)) as pilot:
        for i in range(150):
            if i % 25 == 24:
                await pilot.resize_terminal(*source.choice([(40, 10), (90, 28), (180, 50)]))
                app.monitor.update(cluster_map(source.choice([1, 5, 9]), source.choice([1, 20])))
            await pilot.press(source.choice(keys))
            text(app)
