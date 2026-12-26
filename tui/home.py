"""The first screen: what this is, what is running and what can be done."""
from __future__ import annotations

from tui.canvas import Canvas
from tui.cluster import BLOCK_SIZE
from tui.commands import GROUPS, available
from tui.scene import MIN_HEIGHT, MIN_WIDTH, Look, Palette, draw_actions, draw_prompt
from tui.session import Session, size_text

NAME = ("┳━━┓ ┏━━━ ┏━━━ ╻", "┃  ┃ ┣━━  ┗━━┓ ┣━━┓ ┏━━┓", "┻━━┛ ╹    ━━━┛ ╹  ╹ ┗━━┻")
#: Three blocks on five machines, three copies of each: the idea of the system in one drawing.
IDEA = ((1, 2), (2, 3), (1, 3), (1, 2), (3,))
LEFT = 35


def draw_home(c: Canvas, session: Session, look: Look, p: Palette, status: str) -> None:
    look.targets.clear()
    if c.width < MIN_WIDTH or c.height < MIN_HEIGHT:
        c.center(c.height // 2, f"Make the window at least {MIN_WIDTH} by {MIN_HEIGHT}", p.soft)
        return
    span = min(c.width - 4, 100)
    x, y = (c.width - span) // 2, 1 + (c.height - MIN_HEIGHT) // 2
    for i, line in enumerate(NAME):
        c.put(x, y + i, line, p.ink)
    c.put(x + 28, y, "A file system spread over several machines.", p.ink)
    c.put(x + 28, y + 1, "Each file is cut into blocks, with 3 copies of each one,", p.soft)
    c.put(x + 28, y + 2, "so when a machine fails your files are still there.", p.soft)

    top, high = y + 4, 15
    c.fill(x, top, span, high, p.card)
    c.put(x, top, "┌" + "─" * (LEFT - 1) + "┬" + "─" * (span - LEFT - 2) + "┐", p.line)
    for row in range(top + 1, top + high - 1):
        for at in (x, x + LEFT, x + span - 1):
            c.put(at, row, "│", p.line)
    c.put(x, top + high - 1, "└" + "─" * (LEFT - 1) + "┴" + "─" * (span - LEFT - 2) + "┘", p.line)
    _idea(c, session, p, x + 2, top + 1)
    _options(c, session, p, x + LEFT + 3, top + 1, span - LEFT - 5)

    c.put(x, top + high + 1, status, p.soft, width=span)
    draw_actions(c, look, p, x, span, top + high + 3)
    draw_prompt(c, session, look, p, x, span, top + high + 7)


def _idea(c: Canvas, session: Session, p: Palette, x: int, y: int) -> None:
    monitor = session.monitor
    c.put(x, y, "one file, three blocks", p.faint)
    for i in range(3):
        c.put(x + 9 + i * 4, y + 1, f" {i + 1} ", p.moving_ink, p.moving, bold=True)
    c.put(x + 14, y + 2, "│", p.line)
    c.put(x + 2, y + 3, "┌─────┬─────┼─────┬─────┐", p.line)
    names = session.cluster.datanodes if session.cluster else monitor.seen
    for i, blocks in enumerate(IDEA):
        # In the demo each column is a real machine, and it lights up when it joins the cluster.
        name = names[i] if i < len(names) else ""
        node = monitor.datanodes.get(name)
        awake = node is not None and node["alive"]
        c.put(x + 1 + i * 6, y + 4, name[:5], p.ink if awake else p.faint, bold=awake)
        for row, block in enumerate(blocks):
            c.put(x + 1 + i * 6, y + 5 + row, f" {block} ", p.piece_ink if awake else p.faint,
                  p.piece if awake else p.base)
    c.put(x, y + 8, "every block on three machines", p.faint)
    leader = monitor.leader
    if session.cluster:
        facts = [("cluster", f"{len(session.cluster.ports)} processes here"),
                 ("blocks", f"of {size_text(BLOCK_SIZE)}")]
    else:
        facts = [("cluster", f"{len(monitor.namenodes)} NameNodes"), ("machines", str(len(monitor.seen)))]
    facts += [("in charge", leader.name if leader else "nobody yet"), ("you are", session.user)]
    for i, (name, value) in enumerate(facts):
        c.put(x, y + 9 + i, name, p.faint)
        c.put(x + 11, y + 9 + i, value, p.soft, width=LEFT - 14)


def _options(c: Canvas, session: Session, p: Palette, x: int, y: int, width: int) -> None:
    commands = available(session.cluster is not None)
    c.put(x, y, "What you can do", p.ink, bold=True)
    row = y + 2
    for group in GROUPS:
        names = "  ".join(name for kind, name, _, _ in commands if kind == group)
        if names:
            c.put(x, row, group, p.faint)
            c.put(x + 11, row, names, p.ink, width=width - 11)
            row += 1
    row += 1
    for line in ("You do not need to learn them: the map has", "buttons for the main ones. Type help and",
                 "you will see each one explained."):
        c.put(x, row, line, p.soft, width=width)
        row += 1
