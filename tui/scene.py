"""The cluster drawn as a place: your computer, the NameNodes and the machines.

Blocks are numbered pieces that travel over the wire between them. Where a piece
is comes from the real transfer or from the block map; only the speed at which a
confirmed copy crosses the wire is chosen here, so that it can be seen.
"""
from __future__ import annotations

import textwrap
import time
from dataclasses import dataclass, field
from itertools import pairwise

from tui.canvas import Canvas, Rgb, mix
from tui.monitor import listing, plural, short
from tui.session import Session, size_text

MIN_WIDTH, MIN_HEIGHT = 90, 28
HOP_S = 0.55  # a confirmed copy crossing the wire
REPAIR_S = 1.1


@dataclass(frozen=True)
class Palette:
    base: Rgb
    card: Rgb
    line: Rgb
    ink: Rgb
    soft: Rgb
    faint: Rgb
    piece: Rgb  # a block at rest
    piece_ink: Rgb
    moving: Rgb  # a block on its way or just arrived
    moving_ink: Rgb
    focus: Rgb
    focus_ink: Rgb
    lost: Rgb


# Black and white. The only color is a brick red, and it always means that something is off.
BLACK = Palette((14, 14, 14), (24, 24, 24), (84, 84, 84), (240, 240, 240), (176, 176, 176), (128, 128, 128),
                (62, 62, 62), (236, 236, 236), (246, 246, 246), (12, 12, 12), (246, 246, 246), (12, 12, 12),
                (214, 116, 100))
WHITE = Palette((250, 250, 250), (242, 242, 242), (164, 164, 164), (18, 18, 18), (82, 82, 82), (114, 114, 114),
                (212, 212, 212), (18, 18, 18), (18, 18, 18), (250, 250, 250), (18, 18, 18), (250, 250, 250),
                (172, 58, 44))


@dataclass
class Target:
    """Something the highlight can stand on."""

    kind: str  # "action" | "node" | "file"
    value: str
    x: int
    y: int
    width: int
    height: int


@dataclass
class Look:
    focus: tuple[str, str] = ("action", "upload")
    targets: list[Target] = field(default_factory=list)
    actions: list[tuple[str, str, str]] = field(default_factory=list)  # value, label, what it does
    lesson: tuple[str, str, str] | None = None  # step, text, what Enter does
    prompt: str = ""
    cursor: int = 0
    tip: str = ""  # what the typed command does
    turn: str = ""  # what Enter does on the chosen machine
    sheet: tuple[str, list[str]] | None = None  # an answer or the help, over the map
    scroll: int = 0


def _card(c: Canvas, p: Palette, x: int, y: int, w: int, h: int, title: str, edge: Rgb, ink: Rgb,
          solid: bool = True, chosen: bool = False) -> None:
    c.fill(x, y, w, h, p.card if solid else p.base)
    across, down = ("─", "│") if solid else ("╌", "┆")
    corners = "╭╮╰╯"
    if chosen:  # also a different shape, not only a brighter line
        corners, across, down = "┏┓┗┛", "━" if solid else "╍", "┃" if solid else "┇"
    c.put(x, y, corners[0] + across * (w - 2) + corners[1], edge)
    for row in range(y + 1, y + h - 1):
        c.put(x, row, down, edge)
        c.put(x + w - 1, row, down, edge)
    c.put(x, y + h - 1, corners[2] + across * (w - 2) + corners[3], edge)
    c.put(x + 2, y, f" {title} ", ink, bold=True)


def _along(points: list[tuple[int, int]], part: float) -> tuple[int, int]:
    """The cell at a fraction of a path made of straight stretches."""
    lengths = [abs(b[0] - a[0]) + 2 * abs(b[1] - a[1]) for a, b in pairwise(points)]
    left = min(1.0, max(0.0, part)) * sum(lengths)
    for (a, b), length in zip(pairwise(points), lengths, strict=True):
        if left <= length and length:
            share = left / length
            return round(a[0] + (b[0] - a[0]) * share), round(a[1] + (b[1] - a[1]) * share)
        left -= length
    return points[-1]


def draw_scene(c: Canvas, session: Session, look: Look, p: Palette, status: str) -> None:
    look.targets.clear()
    if c.width < MIN_WIDTH or c.height < MIN_HEIGHT:
        c.center(c.height // 2, f"Make the window at least {MIN_WIDTH} by {MIN_HEIGHT}", p.soft)
        return
    monitor, now = session.monitor, time.monotonic()
    names = session.cluster.datanodes if session.cluster else monitor.seen
    span = min(c.width - 4, 150)
    x0 = (c.width - span) // 2
    gap = 2 if span >= 100 else 1
    room = (span + gap) // (9 + gap)
    if len(names) > room:
        status = f"{len(names) - room} more machines do not fit"
        names = names[:room]
    width = (span - gap * (len(names) - 1)) // max(1, len(names))
    spare = span - width * len(names) - gap * (len(names) - 1)
    places, at = {}, x0  # machine -> column and width, so that they fill the row exactly
    for i, name in enumerate(names):
        wide = width + (i < spare)
        places[name] = at, wide
        at += wide + gap
    tall = min(5, 2 + max(0, c.height - 30) // 5)  # rows of pieces in each machine
    top = 2 + max(0, c.height - (26 + tall)) // 2
    wire, shelf = top + 8, top + 10
    bottom = shelf + tall + 4

    c.put(x0, top - 1, "DFSha", p.ink, bold=True)
    c.right(x0 + span, top - 1, status, p.faint)

    file = monitor.file(session.selected)
    middles = {name: x + wide // 2 for name, (x, wide) in places.items()}
    home = _computer(c, session, look, p, file, x0, top + 1)
    chief = _namenodes(c, session, look, p, x0, span, top + 1, wire)
    _wires(c, session, p, middles, home, chief, x0, span, wire, shelf)
    for name, (x, wide) in places.items():
        _machine(c, session, look, p, file, name, x, shelf, wide, tall, now)
    _travellers(c, session, p, file, middles, home, wire, shelf, top, now)
    _voice(c, session, look, p, file, x0, span, bottom + 1)
    if look.lesson is None:
        draw_actions(c, look, p, x0, span, bottom + 5)
        draw_prompt(c, session, look, p, x0, span, bottom + 9)
    if look.sheet is not None:
        _sheet(c, look, p, x0, top, span, bottom + 4 - top)


def _focused(look: Look, kind: str, value: str) -> bool:
    return look.focus == (kind, value) and not look.prompt and look.sheet is None


def _computer(c: Canvas, session: Session, look: Look, p: Palette, file: dict | None, x: int, y: int) -> int:
    on = _focused(look, "file", "")
    _card(c, p, x, y, 30, 5, "files", p.focus if on else p.line, p.ink, chosen=on)
    look.targets.append(Target("file", "", x, y, 30, 5))
    if file is None:
        c.put(x + 2, y + 2, "nothing stored yet", p.faint)
        return x + 14
    paths = list(dict.fromkeys(f["path"] for f in session.monitor.files))
    c.put(x + 2, y + 1, short(file["path"]), p.ink, width=20, bold=True)
    if file["path"] in paths:
        c.right(x + 28, y + 1, f"{paths.index(file['path']) + 1} of {len(paths)}", p.faint)
    c.put(x + 2, y + 2, f"{size_text(file['size'])} cut into {plural(len(file['blocks']), 'block')}", p.soft)
    sent = session.transfer.blocks if session.transfer and session.transfer.kind == "write" else None
    lost = session.monitor.out_of_reach(file["path"])
    at = x + 2
    for block in file["blocks"][:6]:
        gone = sent is None or block["block_id"] in sent
        ink = p.lost if (file["path"], block["index"] + 1) in lost else p.faint if gone else p.piece_ink
        c.put(at, y + 3, f" {block['index'] + 1} ", ink, p.card if gone else p.piece)
        at += 4
    if len(file["blocks"]) > 6:
        c.put(at, y + 3, "…", p.faint)
    marks = ["shared"] * any(v != "none" for v in file["shared_with"].values())
    marks += ["locked"] * any(lock["path"] == file["path"] for lock in session.monitor.map["locks"])
    if marks:
        c.right(x + 28, y + 4, f" {' and '.join(marks)} ", p.soft)
    return x + 14


def _namenodes(c: Canvas, session: Session, look: Look, p: Palette, x0: int, span: int, y: int, wire: int) -> int | None:
    monitor, chief = session.monitor, None
    width = 25
    nodes = list(monitor.namenodes.values())
    for i, node in enumerate(nodes):
        x = x0 + span - (len(nodes) - i) * (width + 2) + 2
        if x < x0 + 31:
            continue
        on = _focused(look, "node", node.name)
        down = not session.cluster.is_running(node.name) if session.cluster else node.role == "down"
        leads = node is monitor.leader and not down
        edge = p.focus if on else p.lost if down else p.line
        _card(c, p, x, y, width, 5, node.name, edge, p.lost if down else p.ink, solid=not down, chosen=on)
        look.targets.append(Target("node", node.name, x, y, width, 5))
        if leads:
            c.put(x + 2, y + 1, "in charge", p.ink, bold=True)
            c.put(x + 2, y + 2, "knows where every", p.soft)
            c.put(x + 2, y + 3, "block is", p.soft)
            chief = x + width // 2
        elif down:
            c.put(x + 2, y + 2, "off", p.lost)
        elif node.role == "standby":
            c.put(x + 2, y + 1, "in reserve", p.soft)
            c.put(x + 2, y + 2, "takes over if the", p.faint)
            c.put(x + 2, y + 3, "other one fails", p.faint)
        else:
            c.put(x + 2, y + 2, "starting", p.faint)
    return chief


def _wires(c: Canvas, session: Session, p: Palette, middles: dict[str, int], home: int, chief: int | None,
           x0: int, span: int, wire: int, shelf: int) -> None:
    c.put(x0, wire, "─" * span, p.line)
    for y in range(shelf - 4, wire):
        c.put(home, y, "│", p.line)
        if chief is not None:
            c.put(chief, y, "│", p.line)
    c.put(home, wire, "┴", p.line)
    if chief is not None:
        c.put(chief, wire, "┴", p.line)
    for name, x in middles.items():
        node = session.monitor.datanodes.get(name)
        if node is None or not node["alive"]:
            c.put(x, wire + 1, "╵", p.lost)
            continue
        beat = max(0.0, 1 - node["seconds_since_heartbeat"] / 0.7)
        c.put(x, wire, "┬", mix(p.line, p.moving, beat))
        c.put(x, wire + 1, "│", mix(p.line, p.moving, beat))


def _machine(c: Canvas, session: Session, look: Look, p: Palette, file: dict | None, name: str, x: int, y: int,
             width: int, tall: int, now: float) -> None:
    monitor = session.monitor
    node = monitor.datanodes.get(name)
    running = session.cluster is None or session.cluster.is_running(name)
    alive = node is not None and node["alive"]
    silent = alive and not running
    off = not running and not alive
    on = _focused(look, "node", name)
    edge = p.focus if on else p.lost if off or silent else p.line
    _card(c, p, x, y, width, tall + 4, name, edge, p.lost if off or silent else p.ink, solid=not off, chosen=on)
    look.targets.append(Target("node", name, x, y, width, tall + 4))
    if silent:
        note, color = f"silent {node['seconds_since_heartbeat']:.0f} s", p.lost
    elif off:
        note, color = "off", p.lost
    elif not alive:
        note, color = ("reporting" if name in monitor.seen else "starting"), p.faint
    else:
        note, color = plural(node["blocks"], "block"), p.soft
    c.put(x + 2, y + tall + 2, note, color, width=width - 4)
    if file is None:
        return
    per_row = max(1, (width - 3) // 4)
    pieces = []
    for block in file["blocks"]:
        key = (block["block_id"], name)
        trip = monitor.trips.get(key)
        if name in block["replicas"]:
            if trip and trip[2] and now - trip[0] < HOP_S:
                continue  # still crossing the wire
            fresh = 1 - (now - monitor.gained.get(key, -99) - (HOP_S if trip else 0)) / 1.5
            transfer = session.transfer
            if transfer and transfer.kind == "read" and transfer.blocks.get(block["block_id"], ("",))[0] == node["addr"]:
                fresh = 1.0
            pieces.append((block["index"] + 1, mix(p.piece, p.moving, fresh), p.moving_ink if fresh > 0.5 else p.piece_ink))
        elif name in block["unreachable"]:
            pieces.append((block["index"] + 1, p.base, p.lost))
    if len(pieces) > per_row * tall:
        rest = len(pieces) - per_row * tall + 1
        pieces = pieces[: per_row * tall - 1]
        c.put(x + 2 + (per_row - 1) * 4, y + tall, f"+{rest}", p.faint)
    for i, (number, back, ink) in enumerate(pieces):
        c.put(x + 2 + i % per_row * 4, y + 1 + i // per_row, f"{number:^3}", ink, back)


def _travellers(c: Canvas, session: Session, p: Palette, file: dict | None, middles: dict[str, int], home: int,
                wire: int, shelf: int, top: int, now: float) -> None:
    if file is None:
        return
    monitor, transfer = session.monitor, session.transfer
    taken: set[tuple[int, int]] = set()
    for block in file["blocks"]:
        key, label = block["block_id"], f"{block['index'] + 1:^3}"
        spots = []
        if transfer and key in transfer.blocks:
            addr, part = transfer.blocks[key]
            node = next((n for n, d in monitor.datanodes.items() if d["addr"] == addr), None)
            waiting = transfer.kind == "write" and node not in block["replicas"]
            if node in middles and (waiting or (transfer.kind == "read" and now - transfer.touched[key] < 0.4)):
                path = [(home, top + 6), (home, wire), (middles[node], wire), (middles[node], shelf - 1)]
                if transfer.kind == "read":
                    path.reverse()
                    part = (now - transfer.touched[key]) / 0.4
                spots.append(_along(path, part))
        for (trip_block, target), (began, source, arrived) in monitor.trips.items():
            if trip_block != key or source not in middles or target not in middles:
                continue
            part = (now - began) / (HOP_S if arrived else REPAIR_S)
            if arrived and part >= 1:
                continue
            path = [(middles[source], shelf - 1), (middles[source], wire), (middles[target], wire), (middles[target], shelf - 1)]
            spots.append(_along(path, part if arrived else min(part, 0.92)))
        for x, y in spots:
            # Two pieces at the same point queue up side by side instead of covering each other.
            steps = [0, *(side * step for step in range(4, 41, 4) for side in (-1, 1))]
            x = next((x + s for s in steps if all(abs(x + s - other) >= 4 or y != row for other, row in taken)), x)
            taken.add((x, y))
            c.put(x - 1, y, label, p.moving_ink, p.moving, bold=True)


def narrate(session: Session, file: dict | None) -> tuple[str, bool]:
    """What is happening now, in one or two plain sentences, and whether it is a problem."""
    monitor, cluster = session.monitor, session.cluster
    if monitor.map is None:
        return "Starting the cluster. Each machine is a separate process on this computer.", False
    if monitor.leader is None or (cluster and not cluster.is_running(monitor.leader.name)):
        left = monitor.lease_until - time.time()
        when = f"in about {left:.0f} s" if left > 0.5 else "any moment now"
        return f"No NameNode is in charge. The one in reserve makes sure the other is really gone and takes over {when}.", True
    if monitor.rebuilding:
        return (f"{monitor.leader.name} is in charge now. Each machine is telling it which blocks it has."), False
    nodes, copies = monitor.datanodes, monitor.map["replication"]
    silent = [n for n, d in nodes.items() if d["alive"] and cluster and not cluster.is_running(n)]
    if silent:
        limit = monitor.map["dead_node_timeout_s"]
        return (f"{listing(silent)} stopped answering. Maybe it is only slow, so the cluster waits {limit} s "
                "before it gives it up."), True
    copying = sum(len(b["copying_to"]) for f in monitor.files for b in f["blocks"])
    off = [n for n in monitor.seen if n not in nodes or not nodes[n]["alive"]]
    lost = monitor.out_of_reach()
    if lost:
        one = len(lost) == 1
        paths = list(dict.fromkeys(path for path, _ in lost))
        where = listing([short(path) for path in paths]) if len(paths) < 3 else f"{len(paths)} files"
        return (f"{plural(len(lost), 'block')} of {where} can not be read now: all {'its' if one else 'their'} copies are "
                "on machines that are off. Nothing was deleted, turn them on and it comes back."), True
    if copying:
        many = len(off) > 1
        return (f"{listing(off) if off else 'A machine'} {'are' if many else 'is'} off. The others are making new copies "
                f"of the blocks {'they' if many else 'it'} had, without anyone asking."), True
    if monitor.short_of_copies():
        few = monitor.short_of_copies()
        return (f"{plural(few, 'block')} {'has' if few == 1 else 'have'} fewer copies than "
                f"{'it' if few == 1 else 'they'} should, and there is no free machine for a new one."), True
    transfer = session.transfer
    if transfer and transfer.kind == "write" and file:
        return ("Each block goes to one machine, and that machine passes it on to the others. "
                "You only send it once."), False
    if transfer and file:
        return "Bringing each block back from a machine that has it.", False
    if off:
        return (f"{listing(off)} {'is' if len(off) == 1 else 'are'} off and nothing was lost: every block is on "
                f"{copies} machines again."), False
    reserve = [n for n in monitor.namenodes.values() if n is not monitor.leader]
    if reserve and all(n.role == "down" for n in reserve):
        return (f"{listing([n.name for n in reserve])} is off and {monitor.leader.name} is in charge. The files are the "
                "same: both read them from one database."), False
    if file is None:
        return "Nothing is stored yet. Upload a file to see where it goes.", False
    if file["file_id"] in monitor.settling:
        return "Stored: two copies of each block were enough to be safe. The last ones are arriving.", False
    if cluster is None:
        return f"Every block of {short(file['path'])} is on {copies} different machines.", False
    return (f"Every block of {short(file['path'])} is on {copies} different machines. Turn one off and see what the "
            "others do."), False


def _voice(c: Canvas, session: Session, look: Look, p: Palette, file: dict | None, x: int, span: int, y: int) -> None:
    if look.lesson is not None:
        counter, text, action = look.lesson
        for i, line in enumerate(textwrap.wrap(text, min(span - 10, 100))[:4]):
            c.put(x + 10, y + i, line, p.ink)
        c.put(x, y, counter, p.soft)
        at = x + 10
        if action:
            at = c.put(at, y + 5, f"  {action}  ", p.focus_ink, p.focus, bold=True)
            look.targets.append(Target("lesson", "next", x + 10, y + 5, at - x - 10, 1))
            at = c.put(at + 2, y + 5, "Enter", p.soft) + 6
        c.put(at, y + 5, "Esc  leave the tour", p.faint)
        return
    text, trouble = narrate(session, file)
    c.put(x, y, "●", p.lost if trouble else p.ink)
    for i, line in enumerate(textwrap.wrap(text, min(span - 3, 100))[:2]):
        c.put(x + 2, y + i, line, p.ink)
    last = next((e for e in reversed(session.monitor.events)), None)
    if last is not None:
        c.put(x + 2, y + 2, f"{time.strftime('%H:%M:%S', time.localtime(last.at))}  {last.text}",
              p.lost if last.tone == "bad" else p.faint, width=span - 4)


def draw_actions(c: Canvas, look: Look, p: Palette, x: int, span: int, y: int) -> None:
    left = x
    for value, label, _ in look.actions:
        on = _focused(look, "action", value)
        text = f"  {label}  "
        c.put(left, y, text, p.focus_ink if on else p.ink, p.focus if on else p.piece, bold=on)
        look.targets.append(Target("action", value, left, y, len(text), 1))
        left += len(text) + 1
    c.put(x, y + 2, look.tip or hint(look), p.soft, width=span)


def hint(look: Look) -> str:
    kind, value = look.focus
    if look.sheet is not None:
        return "Enter  Close"
    if kind == "action":
        does = next((text for name, _, text in look.actions if name == value), "")
    elif kind == "file":
        does = "Show the next file"
    else:
        does = look.turn
    return f"Enter  {does}    ← → ↑ ↓  move"


def draw_prompt(c: Canvas, session: Session, look: Look, p: Palette, x: int, span: int, y: int) -> None:
    """The line that is always ready for a command."""
    before = f"{session.user} {session.folder} › "
    at = c.put(x, y, before, p.soft)
    room = x + span - at - 1
    start = max(0, look.cursor - room + 1)
    if look.prompt:
        c.put(at, y, look.prompt[start:start + room], p.ink)
    else:
        c.put(at + 1, y, "or type a command, such as help", p.faint)
    char = look.prompt[look.cursor] if look.cursor < len(look.prompt) else " "
    c.put(at + look.cursor - start, y, char, p.focus_ink, p.focus)


def _sheet(c: Canvas, look: Look, p: Palette, x: int, y: int, w: int, h: int) -> None:
    title, lines = look.sheet
    c.fill(x, y, w, h, p.base)
    _card(c, p, x, y, w, h, title, p.line, p.ink)
    shown: list[tuple[str, bool]] = []
    for line in lines:
        head = line.startswith("# ")
        indent = len(line) - len(line.lstrip())
        shown += [(part, head) for part in textwrap.wrap(
            line.removeprefix("# "), w - 6, subsequent_indent=" " * indent, drop_whitespace=True,
            replace_whitespace=False) or [""]]
    room = h - 4
    look.scroll = max(0, min(look.scroll, len(shown) - room))
    for i, (line, head) in enumerate(shown[look.scroll:look.scroll + room]):
        c.put(x + 3, y + 2 + i, line, p.ink if head else p.soft, bold=head)
    more = "↑ ↓  more    " if len(shown) > room else ""
    c.right(x + w - 2, y + h - 1, f" {more}Esc  close ", p.soft)
