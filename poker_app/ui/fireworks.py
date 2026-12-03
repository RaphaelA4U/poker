"""The win fireworks, copied from yahtzee: rockets climb and burst into suits
and sparks over a frozen picture of the table. Any key or click skips the
show and does nothing else."""

from __future__ import annotations

import math
import random
from functools import lru_cache

from rich.segment import Segment
from rich.style import Style
from textual import events
from textual.message import Message
from textual.strip import Strip
from textual.widget import Widget

FX_DT = 0.05            # seconds per frame
FX_DURATION = 7.0       # seconds, unless a key or click skips it
FX_GRAVITY = 14.0       # cells per second squared
FX_SYMBOLS = "♠♥♦♣*+."
WINC = "#4dd0e1"
HINT = "#ff9e3d"
ACCENT = "#875fff"


def fx_colors() -> list[str]:
    return [ACCENT, "red", WINC, HINT, "bold"]


@lru_cache(maxsize=64)
def _fx_style(style: str) -> Style:
    return Style.parse(style) if style else Style()


class Fireworks(Widget, can_focus=True):
    """The win fireworks, on their own layer over the whole game screen.

    Like in yahtzee there is no single canvas to draw on, so this widget
    covers the screen instead: when the
    show starts it freezes a picture of what is beneath and draws the
    rockets, the bursting suits and the banner over it. The rest of the time
    it is hidden (display: none) and never takes a click. While it runs it
    holds the focus: any key or click skips the show and does nothing else.
    """

    class Skip(Message):
        """A key or click during the fireworks."""

    def __init__(self, id: str | None = None) -> None:
        super().__init__(id=id)
        self.banner: tuple[str, str] | None = None
        self.particles: list[list] = []  # [x, y, vx, vy, char, style, life, rocket]
        self._fx_time = 0.0
        self._fx_next_rocket = 0.0
        self._fx_rng = random.Random()
        self._backdrop: list[Strip] = []
        self._cells: dict[int, dict[int, tuple[str, Style]]] = {}
        self._return_focus: Widget | None = None

    @property
    def active(self) -> bool:
        return self.banner is not None

    def start(self, detail: str, backdrop: list[Strip]) -> None:
        self.banner = ("Y O U   W O N !", detail)
        self.particles = []
        self._fx_time = 0.0
        self._fx_next_rocket = 0.0
        self._backdrop = list(backdrop)
        self._return_focus = self.screen.focused
        self.display = True
        self._paint()
        self.focus()

    def stop(self) -> None:
        was_active = self.banner is not None
        self.banner = None
        self.particles = []
        self._backdrop = []
        self._cells = {}
        self.display = False
        target, self._return_focus = self._return_focus, None
        if was_active and target is not None and target.is_attached:
            target.focus()

    def step(self) -> bool:
        """Advance one frame; False when the show is over."""
        rng = self._fx_rng
        w, h = max(self.size.width, 20), max(self.size.height, 10)
        self._fx_time += FX_DT
        if self._fx_time < FX_DURATION - 1.5 and self._fx_time >= self._fx_next_rocket:
            self._fx_next_rocket = self._fx_time + rng.uniform(0.15, 0.45)
            climb = rng.uniform(0.35, 0.8) * h
            vy = -(2 * FX_GRAVITY * climb) ** 0.5
            self.particles.append([rng.uniform(4, w - 4), h - 1, rng.uniform(-3, 3), vy,
                                   "|", "bold", 9.0, True])
        alive = []
        for p in self.particles:
            p[0] += p[2] * FX_DT
            p[1] += p[3] * FX_DT
            p[3] += FX_GRAVITY * FX_DT
            p[6] -= FX_DT
            if p[7] and p[3] >= -1.0:
                # Apex: burst into a ring of suits and sparks in one color.
                color = rng.choice(fx_colors())
                for _ in range(rng.randint(14, 22)):
                    angle = rng.uniform(0, 6.2832)
                    speed = rng.uniform(5, 12)
                    alive.append([p[0], p[1], math.cos(angle) * speed * 2, math.sin(angle) * speed - 3,
                                  rng.choice(FX_SYMBOLS), color, rng.uniform(1.0, 2.0), False])
                continue
            if p[6] > 0 and -2 < p[0] < w + 2 and p[1] < h + 1:
                alive.append(p)
        self.particles = alive
        self._paint()
        return self._fx_time < FX_DURATION or bool(self.particles) and self._fx_time < FX_DURATION + 2

    # -- drawing ---------------------------------------------------------
    def _put(self, x: int, y: int, text: str, style: str = "") -> None:
        w, h = self.size.width, self.size.height
        if not 0 <= y < h:
            return
        row = self._cells.setdefault(y, {})
        parsed = _fx_style(style)
        for i, ch in enumerate(text):
            if 0 <= x + i < w:
                row[x + i] = (ch, parsed)

    def _paint(self) -> None:
        """Lay out this frame's cells (sparks first, the banner on top)."""
        self._cells = {}
        for x, y, _vx, _vy, ch, style, life, rocket in self.particles:
            if rocket:
                self._put(int(x), int(y), ch, style)
                self._put(int(x), int(y) + 1, "'", "dim")
            else:
                self._put(int(x), int(y), ch, style if life > 0.45 else f"dim {style}")
        if self.banner:
            title, detail = self.banner
            inner = max(len(title), len(detail)) + 8
            x = max(0, (self.size.width - inner - 2) // 2)
            y = max(0, (self.size.height - 6) // 2)
            edge = "+" + "-" * inner + "+"
            self._put(x, y, edge, f"bold {WINC}")
            for r, (text, style) in enumerate([("", ""), (title, f"bold {WINC}"),
                                                (detail, "bold"), ("", "")], start=1):
                self._put(x, y + r, "|", f"bold {WINC}")
                self._put(x + 1, y + r, f"{text:^{inner}}", style)
                self._put(x + inner + 1, y + r, "|", f"bold {WINC}")
            self._put(x, y + 5, edge, f"bold {WINC}")
        self.refresh()

    def render_line(self, y: int) -> Strip:
        width = self.size.width
        if y < len(self._backdrop):
            base = self._backdrop[y].crop_extend(0, width, None)
        else:
            base = Strip.blank(width)
        row = self._cells.get(y)
        if not row:
            return base
        segments: list[Segment] = []
        pos = 0
        for x in sorted(row):
            ch, style = row[x]
            if x > pos:
                segments.extend(base.crop(pos, x))
            # Keep the background of the cell beneath, so a spark over a
            # highlighted row does not punch a hole in it.
            under = list(base.crop(x, x + 1))
            bg = under[0].style.bgcolor if under and under[0].style else None
            segments.append(Segment(ch, Style(bgcolor=bg) + style if bg else style))
            pos = x + 1
        if pos < width:
            segments.extend(base.crop(pos, width))
        return Strip(segments, width)

    # -- input: skip the show, nothing else ------------------------------
    def on_key(self, event: events.Key) -> None:
        event.stop()
        event.prevent_default()
        self.post_message(self.Skip())

    # The press and release land here too; the skip waits for the click
    # (on release), so it never falls through to what is beneath.
    def on_mouse_down(self, event: events.MouseDown) -> None:
        event.stop()

    def on_mouse_up(self, event: events.MouseUp) -> None:
        event.stop()

    def on_click(self, event: events.Click) -> None:
        event.stop()
        if self.active:
            self.post_message(self.Skip())


