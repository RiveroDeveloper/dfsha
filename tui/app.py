"""The application: keys, commands, and the order in which the cluster starts."""
from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.color import Color
from textual.events import Click, Key, MouseScrollDown, MouseScrollUp, Paste, Resize
from textual.strip import Strip
from textual.widget import Widget

from tui.canvas import Canvas
from tui.commands import GROUPS, available, parse, split
from tui.home import draw_home
from tui.monitor import BAD, Monitor, short
from tui.scene import BLACK, WHITE, Look, Target, draw_scene
from tui.session import Problem, Session
from tui.tour import ASK, TOLD, WAIT, Tour

START_LIMIT_S = 60
ARROWS = ("left", "right", "up", "down")


class Stage(Widget):
    """Shows the last drawing. All the drawing happens in ``tui.home`` and ``tui.scene``."""

    DEFAULT_CSS = "Stage { width: 100%; height: 100%; }"

    def __init__(self) -> None:
        super().__init__()
        self.strips: list[Strip] = []

    def render_line(self, y: int) -> Strip:
        return self.strips[y] if y < len(self.strips) else Strip.blank(self.size.width)


class DfshaApp(App[None]):
    TITLE = "DFSha"
    ENABLE_COMMAND_PALETTE = False
    BINDINGS = (Binding("ctrl+c,ctrl+q", "quit", "Quit", priority=True, show=False),)

    def __init__(self, monitor: Monitor, session: Session, light: bool = False) -> None:
        super().__init__()
        self.monitor, self.session = monitor, session
        self.palette = WHITE if light else BLACK
        self.look = Look()
        self.stage = Stage()
        self.tour: Tour | None = None
        self.at_home = True
        self.ready = False
        self.busy = False
        self.failure: str | None = None  # shown after closing if the cluster never started
        self._want_tour = False
        self._storing = False
        self._rows: list[Any] = []
        self._history: list[str] = []
        self._past = 0
        self.show_home()

    @property
    def demo(self) -> bool:
        return self.session.cluster is not None

    def compose(self) -> ComposeResult:
        yield self.stage

    def on_mount(self) -> None:
        self.screen.styles.background = Color(*self.palette.base)
        self.set_interval(1 / 12, self.paint)
        self.run_worker(self.monitor.run(), exit_on_error=True)
        self.run_worker(self._start_demo() if self.demo else self._open_remote())

    # ---- start -----------------------------------------------------------

    async def _start_demo(self) -> None:
        cluster = self.session.cluster
        began = time.monotonic()

        async def until(condition: Callable[[], bool]) -> None:
            while not condition():
                if time.monotonic() - began > START_LIMIT_S:
                    raise TimeoutError
                await asyncio.sleep(0.1)

        await asyncio.to_thread(cluster.start_all)
        self.set_interval(1, cluster.supervise)
        try:
            await until(lambda: self.monitor.leader is not None)
            await asyncio.to_thread(cluster.start_standbys)
            await until(lambda: len(self.monitor.datanodes) == len(cluster.datanodes))
            self._storing = True
            await asyncio.to_thread(self.session.prepare_demo)
            await until(lambda: len(self.monitor.files) >= 3)
        except (TimeoutError, Problem) as error:
            name = cluster.namenodes[0]
            self.failure = f"The demo cluster could not start. {error}\n{cluster.log_tail(name, 12)}"
            self.exit()
            return
        self._become_ready(f"/users/{self.session.user}/voyage.log")

    async def _open_remote(self) -> None:
        while self.monitor.map is None:
            await asyncio.sleep(0.1)
        self._become_ready(self.monitor.files[0]["path"] if self.monitor.files else None)

    def _become_ready(self, selected: str | None) -> None:
        self.ready = True
        self.session.selected = self.session.selected or selected
        if self._want_tour:
            self.start_tour()

    @property
    def status(self) -> str:
        cluster = self.session.cluster
        if cluster is None:
            return "Ready" if self.ready else "Waiting for the cluster"
        if self.ready:
            return "Ready. Every machine is a real process on this computer. Leaving deletes everything."
        if self._storing:
            return "Storing three sample files"
        if self.monitor.leader is None:
            return f"Starting {len(cluster.ports)} processes"
        return f"{len(self.monitor.datanodes)} of {len(cluster.datanodes)} machines are on"

    # ---- drawing ---------------------------------------------------------

    def paint(self) -> None:
        width, height = self.size
        if not width or not height:
            return
        if self.tour is not None:
            self.tour.tick()
        self.look.lesson = self.tour.lesson if self.tour is not None else None
        self.look.actions = self._actions()
        kind, value = self.look.focus
        if kind == "node":
            on = self.demo and self.session.cluster.is_running(value)
            self.look.turn = f"Turn {value} {'off' if on else 'on'}" if self.demo else "Only the demo turns machines off"
        canvas = Canvas(width, height, self.palette.ink, self.palette.base)
        if self.at_home:
            draw_home(canvas, self.session, self.look, self.palette, self.status)
        else:
            self._pick_file()
            where = "demo on this computer, slowed to be seen" if self.demo else ""
            draw_scene(canvas, self.session, self.look, self.palette, where)
        if canvas.rows != self._rows:  # repaint only what a person could notice
            self._rows = canvas.rows
            self.stage.strips = canvas.strips()
            self.stage.refresh()

    def _actions(self) -> list[tuple[str, str, str]]:
        """The buttons: value, label and what each one does right now."""
        tour = [("tour", "Show me how it works", "Follow a file step by step, in about a minute")] if self.demo else []
        end = [("help", "Help", "How to use this, and every command"),
               ("quit", "Quit", "Turn everything off and leave" if self.demo else "Leave")]
        if self.at_home:
            return [*tour, ("map", "Open the map", "See the machines and try it yourself"), *end]
        s = self.session
        name = short(s.selected) if s.selected else "the file"
        if len(name) > 24:
            name = name[:23] + "…"
        if self.demo:
            upload = "Send a new sample file and watch its blocks"
            share = f"Take {name} back from {s.other}" if s.is_shared() else f"Let {s.other} read {name}"
        else:
            upload, share = "Choose a file of yours", f"Choose who can open {name}"
        tour = [(value, "How it works", text) for value, _, text in tour]
        return [*tour, ("upload", "Upload a file", upload),
                ("read", "Read it back", f"Bring {name} from the machines and check it is whole"),
                ("share", "Stop sharing" if self.demo and s.is_shared() else "Share it", share), *end]

    def on_resize(self, _: Resize) -> None:
        self.call_after_refresh(self.paint)

    def _pick_file(self) -> None:
        """Keeps something on screen when the selected file disappears."""
        files = self.monitor.files
        if self.ready and files and not self.busy and self.monitor.file(self.session.selected) is None:
            self.session.selected = files[0]["path"]

    # ---- actions ---------------------------------------------------------

    def do(self, action: Callable[..., Any], *args: Any, exclusive: bool = True,
           then: Callable[[str], None] | None = None) -> None:
        """Runs a blocking action in a thread and reports its problem, if any."""
        if exclusive and self.busy:
            self.monitor.say("Wait for the current operation to finish")
            return
        self.busy = self.busy or exclusive

        def work() -> None:
            error = ""
            try:
                action(*args)
            except Problem as problem:
                error = str(problem)
            except Exception as unexpected:  # noqa: BLE001  (a broken action must not close the screen)
                error = f"{type(unexpected).__name__}: {unexpected}"
            finally:
                if exclusive:
                    self.busy = False
            if then is not None:
                then(error)
            elif error:
                self.monitor.say(error, BAD)

        self.run_worker(work, thread=True)

    def show_home(self) -> None:
        self.at_home, self.look.sheet = True, None
        self.look.focus = ("action", "tour" if self.demo else "map")

    def show_map(self) -> None:
        if self.at_home:
            self.look.focus = ("action", "upload")
        self.at_home, self.look.sheet = False, None

    def show_help(self) -> None:
        self.show_map()
        self.look.sheet, self.look.scroll = ("help", self._help()), 0

    def _help(self) -> list[str]:
        lines = [
            "# What you see",
            ("Each file is cut into numbered blocks. The boxes at the bottom (dn1, dn2…) are the machines that "
             "keep them, and every block is on several of them."),
            ("The NameNode (nn1) does not keep files: it remembers where each block is. The other one (nn2) "
             "waits in reserve and takes its place if it fails."),
            ("With 3 copies, two machines can fail at the same time and every file can still be read. If you turn off "
             "a third one before the copies are made again (about 6 seconds), some blocks have to wait until one "
             "of those machines is back."),
            "",
            "# How to use it",
            "Move with the arrows and press Enter, or click. The line under the buttons says what Enter will do.",
            "On a machine, Enter turns it off or on. On the files, it shows the next one.",
            "To upload a file of yours, drag it onto this window and press Enter.",
            "To type a command, just start typing. Tab completes it, ↑ brings back the last ones, Esc clears it.",
            "",
        ]
        titles = {"files": "Files", "folders": "Folders", "people": "People and permissions", "locks": "Locks",
                  "failures": "Failures", "screen": "This screen"}
        commands = available(self.demo)
        for group in GROUPS:
            mine = [c for c in commands if c[0] == group]
            if mine:
                lines.append(f"# {titles[group]}")
            for _, name, argument, text in mine:
                usage = f"{name} {argument}".strip()
                lines += [f"{usage:<34}{text}"] if len(usage) < 33 else [usage, " " * 34 + text]
            if mine:
                lines.append("")
        return lines[:-1]

    def start_tour(self) -> None:
        if not self.demo:
            self.monitor.say("The tour turns machines off, so it only runs in the demo", BAD)
            return
        self.show_map()
        if not self.ready:
            self._want_tour = True
            self.monitor.say("The tour starts as soon as every machine is on")
            return
        if self.busy:
            self.monitor.say("Wait for the current operation to finish")
            return
        self._want_tour = False
        for name in self.session.cluster.ports:  # the tour needs every node
            if not self.session.cluster.is_running(name):
                self.session.start(name)
        self._set_prompt("")
        self.look.focus = ("", "")
        self.tour = Tour(self.session, self._choose)

    def _choose(self, name: str) -> None:
        self.look.focus = ("node", name)

    def _end_tour(self) -> None:
        self.tour, self.look.focus = None, ("action", "upload")

    def activate(self) -> None:
        """Does what the highlighted thing promises."""
        kind, value = self.look.focus
        s = self.session
        if kind == "file":
            paths = list(dict.fromkeys(f["path"] for f in self.monitor.files))
            if paths:
                now = paths.index(s.selected) if s.selected in paths else -1
                s.selected = paths[(now + 1) % len(paths)]
        elif kind == "node":
            on = self.demo and s.cluster.is_running(value)
            self.do(s.stop if on or not self.demo else s.start, value, exclusive=False)
        elif value == "quit":
            self.exit()
        elif value in ("tour", "map", "help"):
            {"tour": self.start_tour, "map": self.show_map, "help": self.show_help}[value]()
        elif not self.ready:
            self.monitor.say("Wait until every machine is on")
        elif value == "upload" and not self.demo:
            self._set_prompt("put ")
        elif value == "share" and not self.demo:
            self._set_prompt(f'share "{s.selected or ""}" user:')
        else:
            self.do({"upload": s.upload, "read": s.read_back, "share": s.toggle_share}[value])

    # ---- keys ------------------------------------------------------------

    def on_key(self, event: Key) -> None:
        event.stop()
        event.prevent_default()
        key, look = event.key, self.look
        if self.tour is not None:
            self._tour_key(key)
        elif look.sheet is not None and key in ("escape", "enter", "up", "down", "pageup", "pagedown"):
            step = {"up": -1, "down": 1, "pageup": -10, "pagedown": 10}.get(key)
            if step:
                look.scroll += step
            else:
                look.sheet = None
        elif look.prompt or (event.is_printable and event.character and event.character != " "):
            look.sheet = None
            self._prompt_key(event)
        elif key == "enter":
            self.activate()
        elif key in ARROWS:
            self._move(key)
        elif key in ("tab", "shift+tab"):
            self._next(1 if key == "tab" else -1)
        elif key == "escape" and not self.at_home:
            self.show_home()
        self.paint()

    def _tour_key(self, key: str) -> None:
        tour = self.tour
        if key == "escape":
            self._end_tour()
        elif key == "enter":
            if tour.phase == TOLD or (tour.phase == ASK and tour.step.act is None) or (
                tour.phase == WAIT and tour.late
            ):
                self.look.focus = ("", "")
                if not tour.advance():
                    self._end_tour()
                    for name in tour.stopped:
                        if not self.session.cluster.is_running(name):
                            self.do(self.session.start, name, exclusive=False)
            elif tour.phase == ASK and not self.busy:
                tour.begin()
                self.do(tour.step.act, then=tour.acted)

    def _here(self) -> Target | None:
        return next((t for t in self.look.targets if (t.kind, t.value) == self.look.focus), None)

    def _next(self, step: int) -> None:
        targets = self.look.targets
        if targets:
            now = targets.index(self._here()) if self._here() else 0
            chosen = targets[(now + step) % len(targets)]
            self.look.focus = chosen.kind, chosen.value

    def _move(self, key: str) -> None:
        """To the nearest thing in that direction."""
        here, targets = self._here(), self.look.targets
        if here is None:
            self._next(0)
            return
        middle = here.x + here.width / 2
        if key in ("left", "right"):
            sign = 1 if key == "right" else -1
            options = [t for t in targets if t.y == here.y and (t.x - here.x) * sign > 0]
        else:
            sign = 1 if key == "down" else -1
            options = [t for t in targets if (t.y - here.y) * sign > 0]
        if options:
            best = min(options, key=lambda t: (abs(t.y - here.y), abs(t.x + t.width / 2 - middle)))
            self.look.focus = best.kind, best.value

    # ---- commands --------------------------------------------------------

    def _set_prompt(self, text: str) -> None:
        self.look.prompt, self.look.cursor = text, len(text)
        self._match()

    def _matches(self) -> list[tuple[str, str, str, str]]:
        typed = self.look.prompt.strip().removeprefix("/").split(" ")[0]
        whole = " " in self.look.prompt.strip()
        return [c for c in available(self.demo) if (c[1] == typed if whole else c[1].startswith(typed))]

    def _match(self) -> None:
        found = self._matches() if self.look.prompt else []
        exact = [c for c in found if c[1] == self.look.prompt.strip().removeprefix("/").split(" ")[0]]
        if not self.look.prompt:
            self.look.tip = ""
        elif not found:
            self.look.tip = "There is no command like that. Type help to see them all"
        elif len(found) == 1 or exact:
            _, name, argument, text = (exact or found)[0]
            self.look.tip = f"{name} {argument}".strip() + f"    {text}"
        else:
            self.look.tip = "Tab completes    " + "  ".join(c[1] for c in found)

    def _insert(self, text: str) -> None:
        look = self.look
        look.prompt = look.prompt[: look.cursor] + text + look.prompt[look.cursor:]
        look.cursor += len(text)
        self._match()

    def on_paste(self, event: Paste) -> None:
        """Terminals paste the path of a file that is dragged onto them."""
        if self.tour is not None:
            return
        text = " ".join(event.text.split("\n")).strip()
        self.look.sheet = None
        path = Path(text.strip("\"'"))
        try:
            is_file = not self.look.prompt and path.is_file()
        except (OSError, ValueError):
            is_file = False
        self._insert(f'put "{path}" "{path.name}"' if is_file else text)
        self.paint()

    def _prompt_key(self, event: Key) -> None:
        key, look = event.key, self.look
        if key == "escape":
            self._set_prompt("")
        elif key == "enter":
            line = look.prompt
            self._set_prompt("")
            self.run_command(line)
        elif key == "tab":
            found = self._matches()
            if found and " " not in look.prompt.strip():
                self._set_prompt(f"{found[0][1]} ")
        elif key in ("up", "down"):
            if self._history:
                self._past = max(0, min(len(self._history), self._past + (1 if key == "down" else -1)))
                self._set_prompt(self._history[self._past] if self._past < len(self._history) else "")
        elif key == "backspace":
            if look.cursor:
                look.prompt = look.prompt[: look.cursor - 1] + look.prompt[look.cursor:]
                look.cursor -= 1
                self._match()
        elif key == "delete":
            look.prompt = look.prompt[: look.cursor] + look.prompt[look.cursor + 1:]
            self._match()
        elif key in ("left", "right"):
            look.cursor = max(0, min(len(look.prompt), look.cursor + (1 if key == "right" else -1)))
        elif key in ("home", "end"):
            look.cursor = 0 if key == "home" else len(look.prompt)
        elif event.is_printable and event.character:
            if not look.prompt:
                self._past = len(self._history)
            self._insert(event.character)

    def run_command(self, line: str) -> None:
        words = split(line)
        if not words:
            return
        self._history.append(line)
        self._past = len(self._history)
        name = words[0] = words[0].lower()
        name = words[0] = {"exit": "quit", "?": "help"}.get(name, name)
        known = {command[1]: command for command in available(self.demo)}
        own = {"quit": self.exit, "help": self.show_help, "home": self.show_home, "map": self.show_map,
               "tour": self.start_tour, "theme": self.switch_theme}
        if name in own and name in known:
            own[name]()
            return
        self.show_map()  # whatever it does, it is seen there
        s = self.session
        if name not in known:
            self.monitor.say(f"There is no command {name}. Type help to see them all", BAD)
        elif not self.ready:
            self.monitor.say("Wait until every machine is on", BAD)
        elif name in ("stop", "start", "as"):
            if len(words) != 2:
                self._usage(known[name])
            else:
                self.do({"stop": s.stop, "start": s.start, "as": s.become}[name], words[1], exclusive=name == "as")
        elif (args := parse(words)) is None:
            self._usage(known[name])
        else:
            self.do(self._answer, line, args)

    def _usage(self, command: tuple[str, str, str, str]) -> None:
        self.monitor.say(f"Use it like this: {command[1]} {command[2]}".rstrip(), BAD)

    def _answer(self, line: str, args: Any) -> None:
        lines = self.session.run(args)
        if lines is not None:
            self.look.sheet, self.look.scroll = (line.strip(), lines), 0

    def switch_theme(self) -> None:
        self.palette = WHITE if self.palette is BLACK else BLACK
        self.screen.styles.background = Color(*self.palette.base)

    # ---- mouse -----------------------------------------------------------

    def on_click(self, event: Click) -> None:
        if self.look.sheet is not None:
            self.look.sheet = None
        else:
            for t in reversed(self.look.targets):
                if t.x <= event.screen_x < t.x + t.width and t.y <= event.screen_y < t.y + t.height:
                    if self.tour is not None:
                        if t.kind == "lesson":
                            self._tour_key("enter")
                    else:
                        self.look.focus = t.kind, t.value
                        self.activate()
                    break
        self.paint()

    def on_mouse_scroll_down(self, _: MouseScrollDown) -> None:
        self.look.scroll += 2

    def on_mouse_scroll_up(self, _: MouseScrollUp) -> None:
        self.look.scroll -= 2
