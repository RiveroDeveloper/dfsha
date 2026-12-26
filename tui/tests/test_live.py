"""The interface driven by keys over a real cluster of local processes."""
from __future__ import annotations

import asyncio
import time

import pytest

from tui.app import DfshaApp
from tui.cluster import LocalCluster
from tui.monitor import Monitor
from tui.session import Session
from tui.tour import ASK, TOLD


async def until(condition, limit: float = 40) -> None:
    end = time.monotonic() + limit
    while not condition():
        assert time.monotonic() < end, "it never happened"
        await asyncio.sleep(0.05)


@pytest.fixture
async def app():
    cluster = LocalCluster()
    monitor = Monitor(cluster.urls, cluster.admin, 0.15)
    session = Session(monitor, {"ana": "ana-password", "leo": "leo-password"}, cluster)
    yield DfshaApp(monitor, session)
    session.close()
    await asyncio.to_thread(cluster.close)
    assert not cluster.dir.exists()
    assert not any(cluster.is_running(name) for name in cluster.ports)


def said(app: DfshaApp, words: str) -> bool:
    return any(words in event.text for event in app.monitor.events)


async def command(app: DfshaApp, pilot, line: str, answer: str) -> None:
    """Types a command and waits for its answer, in the messages or over the map."""
    app.look.sheet = None
    known = len(app.monitor.events)
    app._set_prompt(line)
    await pilot.press("enter")

    def answered() -> bool:
        lines = app.look.sheet[1] if app.look.sheet else []
        return not app.busy and (any(answer in e.text for e in list(app.monitor.events)[known:])
                                 or any(answer in text for text in lines))

    try:
        await until(answered, 15)
    except AssertionError:
        raise AssertionError(f"{line}: {[e.text for e in app.monitor.events]} {app.look.sheet}") from None


@pytest.mark.integration
async def test_the_tour_from_start_to_end_with_enter(app):
    async with app.run_test(size=(96, 30)) as pilot:
        await pilot.press("enter")  # the first button, before the cluster is ready: it has to wait
        await until(lambda: app.tour is not None)
        cluster, seen = app.session.cluster, []
        while app.tour is not None:
            tour = app.tour
            assert tour.phase == ASK and not tour.error, tour.error
            seen.append(tour.step.ask)
            await pilot.press("enter")
            if app.tour is None or tour.index == len(seen):
                continue
            await until(lambda now=tour: now.phase == TOLD or now.error)
            assert not tour.error, tour.error
            assert "longer than usual" not in tour.lesson[1]
            await pilot.press("enter")
        assert len(seen) == 7
        assert app.monitor.leader.name == "nn2" and app.monitor.leader.term == 2
        assert said(app, "SHA-256 matches") and said(app, "leo can read sample-1.bin")
        await until(lambda: all(cluster.is_running(name) for name in cluster.ports))
        await until(lambda: sum(n["alive"] for n in app.monitor.datanodes.values()) == 5)
        await until(lambda: app.monitor.short_of_copies() == 0 and not app.monitor.rebuilding)


@pytest.mark.integration
async def test_everything_the_cli_does_can_be_done_here(app, tmp_path):
    mine, back = tmp_path / "mine.txt", tmp_path / "back.txt"
    mine.write_bytes(b"hello " * 60_000)
    async with app.run_test(size=(120, 36)) as pilot:
        await until(lambda: app.ready)

        async def run(line: str, answer: str) -> None:
            await command(app, pilot, line, answer)

        await run("ls", "voyage.log")
        await run("mkdir -p trips/2026", "/users/ana/trips/2026 created")
        await run("cd trips", "/users/ana/trips is the current folder")
        await run("pwd", "/users/ana/trips")
        await run(f'put "{mine}" mine.txt', "mine.txt stored: 2 blocks, 6 copies")
        await run(f'put "{mine}" mine.txt', "409 ALREADY_EXISTS")
        await run(f'put "{mine}" mine.txt --overwrite', "mine.txt stored")
        await run("put nowhere.txt a", "There is no file nowhere.txt on your computer")
        await run("stat mine.txt", "360000")
        await run("touch empty.txt", "empty.txt created")
        await run("ls", "empty.txt")
        await run("rm empty.txt", "empty.txt deleted")

        await run("as leo", "You are leo now")
        await run("get /users/ana/trips/mine.txt x", "403 FORBIDDEN")
        await run("as ana", "You are ana now")
        await run("share mine.txt user:leo rw", "user:leo now has rw on mine.txt")
        await run("acl mine.txt", "leo")
        await run("lock mine.txt --mode exclusive --ttl 40", "ana locked mine.txt for 40 s")
        await run("as leo", "You are leo now")
        await run("get /users/ana/trips/mine.txt x", "423 LOCKED")
        await run("as ana", "You are ana now")
        await run("unlock mine.txt", "The lock is released")
        await run(f'get mine.txt "{back}"', "SHA-256 matches, saved in")
        assert back.read_bytes() == mine.read_bytes()

        await run("mv mine.txt yours.txt", "mine.txt is now /users/ana/trips/yours.txt")
        await run("rm yours.txt", "yours.txt deleted by ana")
        await run("cd ..", "/users/ana is the current folder")
        await run("rmdir -r trips", "/users/ana/trips deleted")
        await run("group crew --create", "crew")
        await run("group crew --add leo", "leo")
        await run("apikey create laptop", "dfsha_live_")
        await run("apikey list", "laptop")
        await run("frob", "There is no command frob")

        await run("stop dn1", "dn1 turned off")
        await run("start dn1", "dn1 turning on")
