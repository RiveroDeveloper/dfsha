"""The one minute tour: each step does something real and waits for it to happen."""
from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass

from tui.monitor import listing, short
from tui.session import Problem, Session, size_text

ASK, WAIT, TOLD = "ask", "wait", "told"
PATIENCE_S = 30


@dataclass
class Step:
    ask: str
    keys: str = ""
    act: Callable[[], None] | None = None  # runs in a thread
    done: Callable[[], bool] = lambda: True
    wait: Callable[[], str] = lambda: ""
    told: Callable[[], str] = lambda: ""


class Tour:
    def __init__(self, session: Session, choose: Callable[[str], None]) -> None:
        self.s, self.choose = session, choose
        self.index, self.phase = 0, ASK
        self.error = ""
        self.began = self.took = 0.0
        self.victim = self.old_leader = ""
        self.lost = 0
        self.stopped: list[str] = []
        self.read: dict = {}
        self.acting = False
        self.steps = [self._map, self._upload, self._stop, self._read, self._lead, self._share, self._end]
        self.step = self.steps[0]()

    # ---- steps -----------------------------------------------------------

    def _file(self) -> dict:
        return self.s.monitor.file(self.s.selected) or {"blocks": [], "size": 0, "path": "", "owner": ""}

    def _name(self) -> str:
        return short(self._file()["path"])

    def _map(self) -> Step:
        return Step(f"{self._name()} is cut into {len(self._file()['blocks'])} numbered blocks. The boxes "
                    f"{listing(self.s.monitor.seen)} are machines, and every block is kept on 3 of them. "
                    f"{self.s.monitor.leader.name if self.s.monitor.leader else 'nn1'} does not store files: it "
                    "remembers where each block is.", "Next")

    def _upload(self) -> Step:
        return Step(
            "Upload a new file and watch its blocks travel. You send each one to a single machine, "
            "and the machines pass it on to each other.",
            "Upload a file",
            self.s.upload,
            lambda: self._file()["blocks"] != [] and self._file()["status"] == "COMMITTED",
            lambda: "The blocks leave one after another. When one enters a machine, that machine has "
                    "confirmed its copy.",
            lambda: f"Stored in {self.took:.1f} s. It counts as saved only because at least 2 machines "
                    "confirmed each block.",
        )

    def _stop(self) -> Step:
        held = {n: sum(n in b["replicas"] for b in self._file()["blocks"]) for n in self.s.monitor.datanodes}
        self.victim = max(held, key=lambda n: held[n]) if held else ""
        self.lost = held.get(self.victim, 0)
        self.choose(self.victim)

        def act() -> None:
            self.s.stop(self.victim)
            self.stopped.append(self.victim)

        def dead() -> bool:
            node = self.s.monitor.datanodes.get(self.victim)
            return node is not None and not node["alive"]

        def wait() -> str:
            limit = self.s.monitor.map["dead_node_timeout_s"] if self.s.monitor.map else 0
            if not dead():
                return (f"{self.victim} went silent. It may only be slow, so the NameNode waits {limit} s "
                        "without a heartbeat before it gives the machine up.")
            return "Given up. Now the machines that still hold those blocks copy them to another one."

        return Step(
            f"{self.victim} holds {self.lost} of these {len(self._file()['blocks'])} blocks. Turn it off "
            "with no warning, as if the power went out.",
            f"Turn {self.victim} off", act,
            lambda: dead() and self.s.monitor.short_of_copies() == 0,
            wait,
            lambda: f"Repaired by itself, {self.took:.1f} s after the failure. "
                    "Every block has 3 copies again and nobody had to step in.",
        )

    def _read(self) -> Step:
        def act() -> None:
            self.read = self.s.read_back()

        return Step(
            f"Is the file still whole without {self.victim}? Read it back and compare it with the original.",
            "Read it back", act, lambda: bool(self.read),
            lambda: "Reading each block from a machine that has it.",
            lambda: f"Yes. {size_text(self.read['size'])} came from {listing(self.read['nodes'] or ['the cluster'])}"
                    ", and the SHA-256 is the same one saved during the upload.",
        )

    def _lead(self) -> Step:
        leader = self.s.monitor.leader
        self.old_leader = leader.name if leader else ""
        self.choose(self.old_leader)

        def act() -> None:
            self.s.stop(self.old_leader)
            self.stopped.append(self.old_leader)

        def done() -> bool:
            now, monitor = self.s.monitor.leader, self.s.monitor
            return (now is not None and now.name != self.old_leader and monitor.map is not None
                    and monitor.map["node_id"] == now.name and not monitor.rebuilding
                    and monitor.short_of_copies() == 0)

        def wait() -> str:
            now = self.s.monitor.leader
            if now is None or now.name == self.old_leader:
                return ("Nobody is in charge for a moment. The other NameNode has to wait until the turn of the "
                        "first one runs out, so there are never two in charge.")
            return f"{now.name} is in charge now. Every machine is telling it which blocks it has."

        return Step(
            f"{self.old_leader} is the NameNode that knows where each block is. Turn it off too.",
            f"Turn {self.old_leader} off", act, done, wait,
            lambda: f"{self.s.monitor.leader.name if self.s.monitor.leader else 'The other one'} was ready to work in "
                    f"{self.took:.1f} s with the same files. If the old one came back now, its orders "
                    "would be ignored.",
        )

    def _share(self) -> Step:
        owner = self._file()["owner"]
        other = next((u for u in self.s.passwords if u != owner), owner)
        result: dict[str, str] = {}

        def act() -> None:
            self.s.user = other
            try:
                self.s.read_back()
            except Problem as problem:
                result["refused"] = str(problem)
            finally:
                self.s.user = owner
            self.s.share(other, "r")

        return Step(
            f"The file belongs to {owner}. Try to open it as {other}, and then let {other} read it.",
            f"Try as {other}", act,
            lambda: "refused" in result and bool(self._file().get("shared_with")),
            lambda: f"Trying as {other}.",
            lambda: f"{result['refused']}. After that {owner} shared it, so now {other} can read it "
                    "but not change it.",
        )

    def _end(self) -> Step:
        names = listing(self.stopped) if self.stopped else ""
        return Step(
            f"That is DFSha. Press Enter to bring {names} back: the copies that are now extra will be deleted. "
            "Now it is yours: choose any machine with the arrows and turn it off, or type help.",
            "Finish",
        )

    # ---- control ---------------------------------------------------------

    @property
    def lesson(self) -> tuple[str, str, str]:
        counter = f"{self.index + 1} of {len(self.steps)}"
        if self.phase == ASK:
            text, keys = self.error or self.step.ask, self.step.keys
        elif self.phase == WAIT:
            text, keys = self.step.wait(), ""
            if self.late:
                text, keys = "This is taking longer than usual. You can go on.", "Next"
        else:
            text, keys = self.step.told(), "Next"
        return counter, text, keys

    @property
    def late(self) -> bool:
        return time.monotonic() - self.began > PATIENCE_S

    def advance(self) -> bool:
        """Moves to the next step. False when there are no more."""
        self.index += 1
        self.phase, self.error = ASK, ""
        if self.index == len(self.steps):
            return False
        self.step = self.steps[self.index]()
        return True

    def begin(self) -> None:
        self.phase, self.error, self.began, self.acting = WAIT, "", time.monotonic(), True

    def acted(self, error: str = "") -> None:
        self.acting = False
        if error:
            self.phase, self.error = ASK, f"{error}. Press Enter to try again."

    def tick(self) -> None:
        if self.phase == WAIT and not self.acting and self.step.done():
            self.took = time.monotonic() - self.began
            self.phase = TOLD
