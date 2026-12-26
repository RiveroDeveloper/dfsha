"""A grid of characters with colors, turned into Textual strips."""
from __future__ import annotations

from functools import lru_cache

from rich.segment import Segment
from rich.style import Style
from textual.strip import Strip

Rgb = tuple[int, int, int]



def mix(a: Rgb, b: Rgb, amount: float) -> Rgb:
    amount = min(1.0, max(0.0, amount))
    return tuple(round(x + (y - x) * amount) for x, y in zip(a, b, strict=True))  # type: ignore[return-value]


@lru_cache(maxsize=4096)
def _style(ink: Rgb, back: Rgb, bold: bool) -> Style:
    return Style(color="rgb({},{},{})".format(*ink), bgcolor="rgb({},{},{})".format(*back), bold=bold)


class Canvas:
    def __init__(self, width: int, height: int, ink: Rgb, back: Rgb) -> None:
        self.width, self.height = width, height
        self.ink = ink
        self.rows = [[(" ", ink, back, False)] * width for _ in range(height)]

    def put(self, x: int, y: int, text: str, ink: Rgb, back: Rgb | None = None,
            bold: bool = False, width: int | None = None) -> int:
        """Writes ``text`` and returns the column after it. Cuts what does not fit."""
        if width is not None and len(text) > width:
            text = text[: max(0, width - 1)] + "…" if width > 0 else ""
        if 0 <= y < self.height:
            row = self.rows[y]
            for i, char in enumerate(text, start=x):
                if 0 <= i < self.width:
                    row[i] = (char, ink, back if back is not None else row[i][2], bold)
        return x + len(text)

    def right(self, x: int, y: int, text: str, ink: Rgb, back: Rgb | None = None) -> int:
        """Writes ``text`` so it ends before column ``x`` and returns where it starts."""
        self.put(x - len(text), y, text, ink, back)
        return x - len(text)

    def center(self, y: int, text: str, ink: Rgb) -> None:
        self.put((self.width - len(text)) // 2, y, text, ink)

    def fill(self, x: int, y: int, width: int, height: int, back: Rgb) -> None:
        for row in range(max(0, y), min(self.height, y + height)):
            for col in range(max(0, x), min(self.width, x + width)):
                self.rows[row][col] = (" ", self.ink, back, False)

    def strips(self) -> list[Strip]:
        out = []
        for row in self.rows:
            segments, text, current = [], "", None
            for char, ink, back, bold in row:
                key = (ink, back, bold)
                if key != current and text:
                    segments.append(Segment(text, _style(*current)))
                    text = ""
                current = key
                text += char
            segments.append(Segment(text, _style(*current)))
            out.append(Strip(segments, self.width))
        return out
