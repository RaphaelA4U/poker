"""The Poker TUI, in the same style as the other terminal games.

Design rules:
- The terminal's own colors: default background and foreground everywhere,
  with purple as the selection/focus accent.
- Everything is text and ASCII. No buttons, no dialogs, no popups: menus are
  arrow-navigable text and help/stats are full pages you leave with escape.
- Every action has a key and can be clicked.
- A game screen only draws a "view": what one player may see. The host
  builds a view per seat from the real table; a joined player just receives
  theirs. So the same screen code serves local, hosted and joined games,
  and other players' cards are simply never there to draw.
"""

from __future__ import annotations

import asyncio
import os
import random
import re
import sys
import time
from pathlib import Path
from typing import Optional

from rich.text import Text
from textual import events, on, work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Center, Vertical, VerticalScroll
from textual.message import Message
from textual.reactive import reactive
from textual.screen import Screen
from textual.widget import Widget
from textual.css.query import NoMatches
from textual.widgets import Input, RichLog, Static

from .. import __version__, net
from ..bots import LEVEL_INFO, LEVEL_LABELS, LEVELS
from ..bots import play as bot_play
from ..cards import HIDDEN, describe
from ..config import (
    BLIND_SPEEDS,
    SPEEDS,
    STACKS,
    TABLE_SIZES,
    append_history,
    clear_saved_game,
    load_game_snapshot,
    load_history,
    load_online_snapshot,
    load_settings,
    record_match,
    save_game_snapshot,
    save_online_snapshot,
    save_settings,
    stats_summary,
)
from ..game import Player, Table, ordinal
from .. import match as M
from ..match import PLAYER_COLOR_POOL, new_table
from ..update import REPO_DIR, check_and_update
from . import fireworks as fx
from . import table_art as art
from .fireworks import FX_DT, Fireworks

ACCENT = "#875fff"   # Claude-style purple, leaning slightly blue
RED = "#ff5f5f"      # hearts and diamonds
GOOD = "#4dd0e1"     # cyan: a win, as in the other games
HINT = "#ff9e3d"     # orange: a hint
FELT = "#3fa66b"     # the table's edge
CHIP_COLORS = ["#ff5f5f", "#5fb0ff", "#a3e635", "#e6e6e6"]   # casino chips: red, blue, green, white
SUIT = {"s": "♠", "h": "♥", "d": "♦", "c": "♣"}
SEAT_W = 28          # a seat with its chip stack
SEAT_W_COMPACT = 25  # a seat in two lines, no art
LABEL_W = 15   # the menu's label column: "Win animation" plus room, one constant for width and drawing
OFFLINE_GRACE = 20.0  # seconds a disconnected player gets before check/fold

LOGO = """\
                    █████
                   ░░███
 ████████   ██████  ░███ █████  ██████  ████████
░░███░░███ ███░░███ ░███░░███  ███░░███░░███░░███
 ░███ ░███░███ ░███ ░██████░  ░███████  ░███ ░░░
 ░███ ░███░███ ░███ ░███░░███ ░███░░░   ░███
 ░███████ ░░██████  ████ █████░░██████  █████
 ░███░░░   ░░░░░░  ░░░░ ░░░░░  ░░░░░░  ░░░░░
 ░███
 █████
░░░░░
"""


# ---------------------------------------------------------------------------
# Drawing cards and the table
# ---------------------------------------------------------------------------


_CARD_RE = re.compile(r"\b([2-9TJQKA])([shdc])\b")


def _rank(card: str) -> str:
    return "10" if card[0] == "T" else card[0]


def _card_style(card: str, dim: bool = False) -> str:
    if dim:
        return "dim"
    return f"bold {RED}" if card[1] in "hd" else "bold"


def small_card(card: str, dim: bool = False) -> list[Text]:
    """A white card, 5 wide and 3 high (a blue back when hidden)."""
    return art.card_lines(card, big=False, dim=dim)


def big_card(card: Optional[str], dim: bool = False) -> list[Text]:
    if card is None:   # an empty place on the board, drawn as solitaire draws its slots
        return [Text(".-----.", "dim")] + [Text(":     :", "dim")] * 3 + [Text("'-----'", "dim")]
    return art.card_lines(card, big=True, dim=dim)
    edge = "dim" if dim else ""
    if card == HIDDEN:
        row = Text("|░░░░░|", "dim")
        return [Text(".-----.", "dim"), row, row, row, Text("'-----'", "dim")]
    style = _card_style(card, dim)
    rank, suit = _rank(card), SUIT[card[1]]

    def row(inner: str) -> Text:
        line = Text("|", edge)
        line.append(inner, style)
        line.append("|", edge)
        return line

    return [
        Text(".-----.", edge),
        row(f"{rank:<2}   "),
        row(f"  {suit}  "),
        row(f"   {rank:>2}"),
        Text("'-----'", edge),
    ]


def chip_stack(n: int, color: str, height: int) -> list[Text]:
    """n casino chips seen from the side, bottom-aligned in `height` lines,
    in the chip color closest to `color`."""
    return art.stack_lines(max(0, min(n, height)), art._chip_of(color), height)


def chip_pile(stacks: list[tuple[int, str]], height: int) -> list[Text]:
    """Several stacks side by side, each its own color."""
    if not stacks:
        return [Text("")] * height
    return hjoin([chip_stack(n, c, height) for n, c in stacks], gap=0)


def _stack_size(chips: int, average: float, most: int) -> int:
    """How many chips to draw for a stack: the average stack is half the room."""
    if chips <= 0 or average <= 0:
        return 0
    return max(1, min(most, round(chips / average * most / 2)))


def _average_stack(view: dict) -> float:
    players = view["players"]
    alive = [p for p in players if not p.get("out")] or players
    total = sum(p["chips"] + (p.get("bet") or 0) for p in players) + (view.get("pot") or 0)
    return total / max(1, len(alive))


def pot_pile(view: dict, height: int) -> list[Text]:
    """The pot as a few stacks of mixed chips, growing with the pot."""
    pot = view.get("pot") or 0
    if not pot:
        return [Text("")] * height
    room = height - 1
    chips = max(1, min(3 * room, round(pot / max(1.0, _average_stack(view)) * 2 * room)))
    stacks, k = [], 0
    while chips > 0 and k < 3:
        take = min(room, chips if k == 2 else max(1, -(-chips // (3 - k))))
        stacks.append((take, CHIP_COLORS[k % len(CHIP_COLORS)]))
        chips -= take
        k += 1
    return chip_pile(sorted(stacks, key=lambda s: -s[0]), height)


def hjoin(blocks: list[list[Text]], gap: int = 1) -> list[Text]:
    """Put blocks of lines side by side."""
    height = max((len(b) for b in blocks), default=0)
    lines = []
    for y in range(height):
        line = Text(no_wrap=True)
        for k, block in enumerate(blocks):
            if k:
                line.append(" " * gap)
            width = max((part.cell_len for part in block), default=0)
            part = block[y].copy() if y < len(block) else Text("")
            part.pad_right(max(0, width - part.cell_len))
            line.append_text(part)
        lines.append(line)
    return lines


def _fit(line: Text, width: int) -> Text:
    line = line.copy()
    line.truncate(width, pad=True)
    return line


def player_color(view: dict, idx: int) -> str:
    p = view["players"][idx]
    if idx == view.get("you") and not p.get("color"):
        return ACCENT
    return p.get("color") or "bold"


def _tags(view: dict, idx: int) -> str:
    tags = []
    if view.get("street") != "idle" or view.get("results"):
        if idx == view.get("button"):
            tags.append("D")
        if idx == view.get("sb"):
            tags.append("SB")
        if idx == view.get("bb"):
            tags.append("BB")
    return " ".join(tags)


def _status(view: dict, idx: int, me: bool = False) -> Text:
    p = view["players"][idx]
    if p.get("out"):
        return Text(f"out, {ordinal(p['place'])} place" if p.get("place") else "out", "dim")
    if p.get("won"):
        return Text(f"won {p['won']:,}", f"bold {GOOD}")
    if p.get("all_in"):
        return Text("ALL-IN", f"bold {RED}")
    if p.get("folded"):
        return Text("folded", "dim")
    if p.get("offline"):
        return Text("offline", RED)
    return Text(p.get("last") or "", "" if me else "dim")


def seat_block(view: dict, idx: int) -> list[Text]:
    p = view["players"][idx]
    turn = view.get("to_act") == idx
    color = player_color(view, idx)
    head = Text(no_wrap=True)
    head.append("> " if turn else "  ", f"bold {ACCENT}")
    head.append(p["name"], f"bold {color}" + (" underline" if turn else ""))
    tags = _tags(view, idx)
    if tags:
        head.append(f" {tags}", "bold")
    if p.get("is_bot"):
        head.append(" bot", "dim")
    if p.get("out"):
        body = [Text(""), Text("  ") + _status(view, idx), Text("")]
        return [_fit(line, SEAT_W) for line in [head] + body + [Text("")]]
    stack = chip_stack(_stack_size(p["chips"], _average_stack(view), 2),
                       color if color.startswith("#") else "white", 3)
    side = [   # the count beside the bottom chip, a bet just above it
        Text(""),
        Text(f"bet {p['bet']:,}" if p.get("bet") else "", "dim"),
        Text(f"{p['chips']:,}", "bold"),
    ]
    # Cards first; a seat without cards (folded, between hands) keeps its
    # chips next to its name instead of floating after an empty gap.
    cards = [hjoin([small_card(c) for c in p["cards"]], gap=1)] if p["cards"] else []
    body = hjoin([[Text("  ")] * 3] + cards + [stack, side], gap=1)
    foot = Text("  ") + _status(view, idx)
    return [_fit(line, SEAT_W) for line in [head] + body + [foot]]


def inline_card(card: str) -> Text:
    """A card in one cell pair, for the compact table: "K♦" or "░░"."""
    if card == HIDDEN:
        return Text("░░", "dim")
    return Text(_rank(card) + SUIT[card[1]], _card_style(card))


def seat_compact(view: dict, idx: int) -> list[Text]:
    """A seat in two lines, for terminals without room for the card art."""
    p = view["players"][idx]
    full = seat_block(view, idx)
    head = full[0]
    line = Text("  ", no_wrap=True)
    if p.get("out"):
        line.append_text(_status(view, idx))
        return [head, _fit(line, SEAT_W_COMPACT)]
    for k, card in enumerate(p["cards"] or []):
        if k:
            line.append(" ")
        line.append_text(inline_card(card))
    if not p["cards"]:
        line.append("     ")
    line.append(f"  {p['chips']:,}", "bold")
    status = _status(view, idx)
    if p.get("bet"):
        line.append(f" bet {p['bet']:,}")
    elif status.plain:
        line.append(" ")
        line.append_text(status)
    return [head, _fit(line, SEAT_W_COMPACT)]


def merged_results(view: dict) -> list[Text]:
    """One line per winner and hand: a main pot and a side pot for the same
    player are one win of their total, not two lines."""
    players = view["players"]
    merged: dict = {}
    for r in view.get("results") or []:
        key = (tuple(r["winners"]), r.get("hand") or "")
        entry = merged.setdefault(key, [0, 0])
        entry[0] += r["amount"]
        entry[1] += 1
    out = []
    for (winners, hand), (amount, pots) in merged.items():
        names = " and ".join(players[i]["name"] for i in winners)
        verb = "split" if len(winners) > 1 else "wins"
        text = f"   {names} {verb} {amount:,}"
        if pots > 1:
            text += f" ({pots} pots)"
        if hand:
            text += f" with {hand}"
        out.append(Text(text, f"bold {GOOD}"))
    return out


def felt(content: list[Text]) -> list[Text]:
    """The board on an oval table:
          .-----------.
         /  content    \
        |   content     |
         \  content    /
          '-----------'
    Content keeps one column in every row, slanted or straight."""
    width = max((line.cell_len for line in content), default=0)
    k = width + 2
    edge = f"bold {FELT}"

    def row(left: str, line: Text, right: str, pad: int) -> Text:
        out = Text(no_wrap=True)
        out.append(left, edge)
        out.append(" " * pad)
        body = line.copy()
        body.pad_right(width - body.cell_len)
        out.append_text(body)
        out.append(" " * pad)
        out.append(right, edge)
        return out

    lines = [Text("  ." + "-" * k + ".  ", edge)]
    for r, line in enumerate(content):
        if r == 0:
            lines.append(row(" /", line, "\\ ", 2))
        elif r == len(content) - 1:
            lines.append(row(" \\", line, "/ ", 2))
        else:
            lines.append(row("|", line, "|", 3))
    lines.append(Text("  '" + "-" * k + "'  ", edge))
    return lines


def _steady(lines: list[Text], width: int) -> list[Text]:
    """Pad a column to a fixed width, so a centered block does not shift
    each time its text gets longer or shorter."""
    out = []
    for line in lines:
        line = line.copy()
        line.pad_right(max(0, width - line.cell_len))
        out.append(line)
    return out


def render_arena(view: dict, width: int) -> Optional[list[Text]]:
    """The players around a felt table (None when the screen is too narrow)."""
    players = view["players"]
    me = view.get("you")

    def seat_text(idx: int):
        p = players[idx]
        turn = view.get("to_act") == idx
        color = player_color(view, idx)
        head = Text(no_wrap=True)
        head.append("> " if turn else "  ", f"bold {ACCENT}")
        head.append(p["name"], f"bold {color}" + (" underline" if turn else ""))
        tags = " ".join(t for t in _tags(view, idx).split() if t != "D")
        if tags:
            head.append(f" {tags}", "bold")
        if p.get("is_bot"):
            head.append(" bot", "dim")
        return head, Text("") + _status(view, idx), color

    def you_text():
        p = players[me]
        turn = view.get("to_act") == me
        color = player_color(view, me)
        head = Text(no_wrap=True)
        head.append("> " if turn else "  ", f"bold {ACCENT}")
        head.append(p["name"], f"bold {color}")
        head.append("  (you)", "dim")
        tags = " ".join(t for t in _tags(view, me).split() if t != "D")
        if tags:
            head.append(f"  {tags}", "bold")
        board = list(view.get("board") or [])
        hole = p.get("cards") or []
        holding = describe(hole, board) if hole and not p.get("folded") and not p.get("out") else ""
        lines = [
            head,
            Text(f"  Chips  {p['chips']:,}", "bold"),
            Text(""),
            Text(f"  You have {holding}" if holding else "", "dim"),
            Text("  ") + _status(view, me, me=True),
        ]
        return lines, color

    return art.render_arena(view, width, seat_text, you_text, merged_results(view))


def center_block(lines: list[Text], width: int) -> list[Text]:
    """Shift a block of lines to the middle, as one piece."""
    widest = max((line.cell_len for line in lines), default=0)
    pad = max(0, (width - widest) // 2)
    return [Text(" " * pad) + line if line.cell_len else line for line in lines]


def render_table(view: dict, width: int, compact: bool = False, arena: bool = True) -> Text:
    if arena and not compact:
        lines = render_arena(view, width)
        if lines is not None:
            out = Text(no_wrap=True)
            for line in lines:
                out.append_text(line)
                out.append("\n")
            return out
    players = view["players"]
    n = len(players)
    me = view.get("you")
    order = [(me + 1 + k) % n for k in range(n - 1)] if me is not None else list(range(n))
    blocks = [(seat_compact if compact else seat_block)(view, i) for i in order]
    seat_w = SEAT_W_COMPACT if compact else SEAT_W
    fits = max(1, (max(width, seat_w) + 1) // (seat_w + 1))
    rows = -(-len(blocks) // fits)
    per_row = -(-len(blocks) // rows) if blocks else 1   # 5 seats: 3 + 2, not 4 + 1
    lines: list[Text] = []
    for start in range(0, len(blocks), per_row):
        if start and not compact:
            lines.append(Text(""))
        lines += center_block(hjoin(blocks[start:start + per_row], gap=1), width)
    lines.append(Text(""))

    board = list(view.get("board") or [])
    street = view.get("street", "idle")
    info = [
        Text(f"Pot  {view.get('pot', 0):,}", "bold") if view.get("pot") else Text(""),
        Text("" if street == "idle" else street.capitalize(), "dim"),
    ]
    if compact:
        slots = [small_card(c) for c in board] + [
            [Text(".---.", "dim"), Text(":   :", "dim"), Text("'---'", "dim")]] * (5 - len(board))
        lines += center_block(hjoin(slots + [[Text(" ")] * 3, info + [Text("")]], gap=1), width)
    else:
        slots = [big_card(c) for c in board] + [big_card(None)] * (5 - len(board))
        pot = hjoin([pot_pile(view, 5), [Text("")] * 3 + info], gap=1)
        pot = [line.copy() for line in pot]
        for line in pot:
            line.pad_right(27 - line.cell_len)   # room for a big pot, so the table keeps its size
        lines += center_block(felt(hjoin(slots + [[Text(" ")] * 5, pot], gap=1)), width)

    result_lines = [Text(line.plain.strip(), line.style) for line in merged_results(view)]
    room = 2 if compact else 3
    lines += [center_block([line], width)[0] for line in result_lines[:room]]
    lines += [Text("")] * (room - min(room, len(result_lines)))

    if me is not None:
        p = players[me]
        turn = view.get("to_act") == me
        head = Text(no_wrap=True)
        head.append("> " if turn else "  ", f"bold {ACCENT}")
        head.append(p["name"], f"bold {player_color(view, me)}")
        head.append("  (you)", "dim")
        tags = _tags(view, me)
        if tags:
            head.append(f"  {tags}", "bold")
        card = small_card if compact else big_card
        empty = (lambda: [Text(".---.", "dim"), Text(":   :", "dim"), Text("'---'", "dim")]) if compact \
            else (lambda: big_card(None))
        if p.get("out"):
            cards = hjoin([empty(), empty()], gap=1)
            holding = ""
        else:
            hole = p["cards"] or []
            cards = hjoin(
                [card(c, dim=bool(p.get("folded"))) for c in hole] or [empty(), empty()],
                gap=1,
            )
            holding = describe(hole, board) if hole and not p.get("folded") else ""
        chips = Text(f"  Chips  {p['chips']:,}", "bold")
        if compact:
            if p.get("bet"):
                chips.append(f"   Bet {p['bet']:,}", "")
            status = _status(view, me, me=True)
            side = [head, chips, Text(f"  {holding}", "dim") if holding and not status.plain
                    else Text("  ") + status]
            lines += center_block(hjoin([cards, _steady(side, 34)], gap=1), width)
        else:
            side = [
                head,
                chips,
                Text(f"  Bet    {p['bet']:,}" if p.get("bet") else ""),
                Text(f"  You have {holding}" if holding else "", "dim"),
                Text("  ") + _status(view, me, me=True),
            ]
            mine = chip_stack(_stack_size(p["chips"], _average_stack(view), 4),
                              player_color(view, me), 5) if not p.get("out") else [Text("")] * 5
            lines += center_block(hjoin([cards, [Text(" ")] * 5, mine, _steady(side, 34)], gap=1),
                                  width)
    out = Text(no_wrap=True)
    for line in lines:
        out.append_text(line)
        out.append("\n")
    return out


# ---------------------------------------------------------------------------
# Arrow-navigable ASCII menu, footer bar and text pages (no buttons)
# ---------------------------------------------------------------------------


class MenuItem:
    def __init__(self, id: str, label: str, kind: str = "action",
                 choices: Optional[list] = None, index: int = 0) -> None:
        self.id = id
        self.label = label
        self.kind = kind  # "action" | "choice"
        self.choices = choices or []
        self.index = index
        self.visible = True
        self.gap_before = False   # an empty line above: the menu reads in groups

    @property
    def value(self):
        return self.choices[self.index][1] if self.choices else None

    @property
    def value_label(self) -> str:
        return self.choices[self.index][0] if self.choices else ""


class AsciiMenu(Widget, can_focus=True):
    """A Claude-terminal style menu: text lines, arrows, hover, click."""

    BINDINGS = [
        Binding("up", "move(-1)", "Up", show=False),
        Binding("down", "move(1)", "Down", show=False),
        Binding("left", "adjust(-1)", "Left", show=False),
        Binding("right", "adjust(1)", "Right", show=False),
        Binding("space,enter", "activate", "Select", show=False),
    ]

    selected: reactive[int] = reactive(0)
    hovered: reactive[Optional[int]] = reactive(None)

    class Activated(Message):
        def __init__(self, item_id: str) -> None:
            self.item_id = item_id
            super().__init__()

    class Changed(Message):
        def __init__(self, item_id: str, value) -> None:
            self.item_id = item_id
            self.value = value
            super().__init__()

    class Highlighted(Message):
        def __init__(self, item_id: str) -> None:
            self.item_id = item_id
            super().__init__()

    def __init__(self, items: list[MenuItem], id: Optional[str] = None) -> None:
        super().__init__(id=id)
        self.items = items
        self.gaps = True   # off on short terminals, where every line counts

    def visible_items(self) -> list[MenuItem]:
        return [i for i in self.items if i.visible]

    def get_content_width(self, container, viewport) -> int:
        width = 10
        for item in self.items:
            if item.kind == "choice":
                widest = max((len(lbl) for lbl, _ in item.choices), default=0)
                width = max(width, 2 + LABEL_W + 2 + widest + 2)
            else:
                width = max(width, 2 + len(item.label))
        return width + 1

    def rows(self) -> list[Optional[int]]:
        """Screen line -> index into visible_items (None on a gap line)."""
        rows: list[Optional[int]] = []
        for idx, item in enumerate(self.visible_items()):
            if item.gap_before and rows and self.gaps:
                rows.append(None)
            rows.append(idx)
        return rows

    def get_content_height(self, container, viewport, width) -> int:
        return len(self.rows())

    def item(self, item_id: str) -> MenuItem:
        return next(i for i in self.items if i.id == item_id)

    def set_visible(self, item_id: str, visible: bool) -> None:
        self.item(item_id).visible = visible
        vis = self.visible_items()
        self.selected = min(self.selected, len(vis) - 1)
        self.refresh(layout=True)

    def current_item(self) -> Optional[MenuItem]:
        vis = self.visible_items()
        return vis[self.selected] if vis else None

    def render(self) -> Text:
        out = Text(no_wrap=True)
        vis = self.visible_items()
        for idx in self.rows():
            if idx is None:
                out.append("\n")
                continue
            item = vis[idx]
            selected = idx == self.selected and self.has_focus
            hovered = idx == self.hovered
            style = f"bold {ACCENT}" if selected else ("bold" if hovered else "")
            out.append("> " if selected else "  ", style=f"bold {ACCENT}" if selected else "")
            if item.kind == "choice":
                out.append(f"{item.label:<{LABEL_W}}", style=style)
                out.append("< ", style="dim")
                out.append(item.value_label, style=style if selected or hovered else "")
                out.append(" >", style="dim")
            else:
                out.append(item.label, style=style)
            out.append("\n")
        return out

    def action_move(self, step: int) -> None:
        vis = self.visible_items()
        if vis:
            self.selected = (self.selected + step) % len(vis)

    def action_adjust(self, step: int) -> None:
        item = self.current_item()
        if item and item.kind == "choice" and item.choices:
            item.index = (item.index + step) % len(item.choices)
            self.refresh()
            self.post_message(self.Changed(item.id, item.value))

    def action_activate(self) -> None:
        item = self.current_item()
        if item is None:
            return
        if item.kind == "choice":
            self.action_adjust(1)
        else:
            self.post_message(self.Activated(item.id))

    def _row_at(self, y: int) -> Optional[int]:
        rows = self.rows()
        return rows[y] if 0 <= y < len(rows) else None

    def on_click(self, event: events.Click) -> None:
        idx = self._row_at(event.y)
        if idx is not None:
            self.focus()
            self.selected = idx
            self.action_activate()

    def on_mouse_move(self, event: events.MouseMove) -> None:
        self.hovered = self._row_at(event.y)

    def on_leave(self) -> None:
        self.hovered = None

    def watch_selected(self, _) -> None:
        self.refresh()
        item = self.current_item()
        if item:
            self.post_message(self.Highlighted(item.id))

    def watch_hovered(self, _) -> None:
        self.refresh()

    def on_focus(self) -> None:
        self.refresh()

    def on_blur(self) -> None:
        self.refresh()


class ActionBar(Static):
    """A line of key hints; the ones bound to an action are clickable."""

    hovered_idx: reactive[Optional[int]] = reactive(None)

    class Invoked(Message):
        def __init__(self, action: str) -> None:
            self.action = action
            super().__init__()

    def __init__(self, segments: list, id: Optional[str] = None) -> None:
        super().__init__(id=id)
        self.segments = segments
        self._ranges: list[tuple[int, int, int]] = []

    def set_segments(self, segments: list) -> None:
        if segments == self.segments:
            return
        self.segments = segments
        self.hovered_idx = None
        self.refresh()

    def render(self) -> Text:
        out = Text(" ", no_wrap=True)
        self._ranges = []
        for idx, (label, action) in enumerate(self.segments):
            start = len(out.plain)
            if action is None:
                out.append(label, style="dim")
            elif idx == self.hovered_idx:
                out.append(label, style=f"bold underline {ACCENT}")
            else:
                out.append(label)
            self._ranges.append((start, len(out.plain), idx))
            out.append("   ")
        return out

    def _idx_at(self, x: int) -> Optional[int]:
        for start, end, idx in self._ranges:
            if start <= x < end and self.segments[idx][1] is not None:
                return idx
        return None

    def on_mouse_move(self, event: events.MouseMove) -> None:
        self.hovered_idx = self._idx_at(event.x)

    def on_leave(self) -> None:
        self.hovered_idx = None

    def on_click(self, event: events.Click) -> None:
        idx = self._idx_at(event.x)
        if idx is not None:
            self.post_message(self.Invoked(self.segments[idx][1]))

    def watch_hovered_idx(self, _) -> None:
        self.refresh()


class TextPage(Screen):
    """A scrollable full-screen text page. Escape (or q) goes back."""

    BINDINGS = [Binding("escape,q,backspace", "go_back", "Back")]

    def __init__(self, title: str, body: str) -> None:
        super().__init__()
        self.title_text = title
        self.body = body

    def compose(self) -> ComposeResult:
        yield Static(f" {self.title_text}", id="page-title", markup=True)
        with VerticalScroll(id="page-scroll"):
            yield Static(self.body, id="page-body", markup=True)
        yield ActionBar([("up/down scroll", None), ("esc back", "back")], id="page-footer")

    def on_mount(self) -> None:
        self.query_one("#page-scroll", VerticalScroll).focus()

    def on_action_bar_invoked(self, event) -> None:
        if event.action == "back":
            self.app.pop_screen()

    def action_go_back(self) -> None:
        self.app.pop_screen()


HELP_TEXT = f"""[b]POKER v{__version__}[/b]  No-Limit Texas Hold'em

[b]The match[/b]
  A sit-and-go at one table: everyone starts with the same chips, the
  blinds go up every few hands, and the last player with chips wins.
  Bots fill every seat without a person.

[b]Keys[/b] (everything can also be clicked)
  f            fold
  c            check, or call the bet
  r            bet or raise: choose the amount, then enter
  a            all-in (confirm with enter)
  space/enter  deal on right away, instead of waiting out the pause
  h            a hint: your win chance, the price of a call, what to do
  v            review the match so far, decision by decision

[b]Choosing an amount[/b]
  left/right   one big blind less or more
  down/up      five big blinds less or more
  1 2 3 4      minimum, half the pot, the pot, all-in
  enter        confirm     esc  cancel

[b]Commands[/b] (press /)
  /fold /check /call /raise 250 /allin /hint /review
  /speed slow|normal|fast|instant
  /help /rules /stats /version /update /restart /menu /quit

[b]Match numbers[/b]
  Every match has a number (the status bar shows it). poker --seed N with
  the same settings deals exactly the same match, bots included. Every
  match is kept in ~/.config/poker/games.jsonl, so it can be reviewed.

[b]Online[/b]
  Host a match from the menu and share the 6-letter room code; friends
  pick "Join online game" and type it. The host's game deals the cards and
  sends every player only their own, so nobody can see another hand. A
  player who drops out keeps the seat: after {int(OFFLINE_GRACE)} seconds their hand is
  checked or folded, and the host can press b to let a bot play for them.

  Other keys: ? help   esc menu (the match is saved)   ctrl+q quit   F2 screenshot
"""

RULES_TEXT = """[b]Texas Hold'em in one page[/b]

  Every player gets two cards of their own. Five shared cards come on the
  table in three steps: the flop (3), the turn (1) and the river (1). Your
  hand is the best five cards out of those seven.

[b]A hand[/b]
  The two players left of the dealer button (D) post the small blind (SB)
  and the big blind (BB). Then there are four betting rounds: before the
  flop, after the flop, after the turn and after the river. In a round you
  can check (bet nothing, if nobody has bet), bet or raise, call a bet, or
  fold and give up the hand.

  With two players the dealer posts the small blind and acts first before
  the flop; after the flop the other player acts first.

[b]Raising[/b]
  A raise must be at least as big as the previous bet or raise in that
  round. You can always go all-in for less; that does not reopen the
  betting for players who already acted.

[b]All-in and side pots[/b]
  You can only win from each player what you put in yourself. When a short
  stack is all-in, the others keep betting in a side pot the short stack
  cannot win. A bet nobody calls goes back to the bettor.

[b]Hands, best first[/b]
  royal flush        A K Q J 10 of one suit
  straight flush     five in a row of one suit
  four of a kind
  full house         three of a kind plus a pair
  flush              five of one suit
  straight           five in a row (the ace counts high or low)
  three of a kind
  two pair
  pair
  high card

  Equal hands split the pot. Suits never break a tie.
"""

MENU_INFO = {
    "continue": "Pick up the match where you left it.",
    "new": "Start a match against bots with the settings below.",
    "seats": "Seats at the table, you included. Bots take the seats without a person.",
    "stack": "The chips everyone starts with.",
    "blinds": "How quickly the blinds go up: every 5, 8 or 12 hands.",
    "speed": "How long bots think and how long a finished hand stays on screen.",
    "host": "Host an online match; friends join with a room code. Bots fill the rest.",
    "join": "Join a friend's match with their room code.",
    "resume-host": "Reopen the online match you were hosting.",
    "rejoin": "Rejoin the online match you were in.",
    "whatsnew": "The changelog.",
    "help": "Keys, commands and how online play works.",
    "rules": "Texas Hold'em explained in one page.",
    "stats": "Your matches so far: wins, places and streaks.",
    "review": "Every decision of your last match, with your win chance and tips.",
    "fireworks": "Fireworks when you win a match. Any key skips them.",
    "quit": "Quit poker.",
}


def changelog_text() -> str:
    try:
        text = (Path(REPO_DIR) / "CHANGELOG.md").read_text(encoding="utf-8")
    except OSError:
        return "No changelog found."
    out = []
    for line in text.splitlines():
        if line.startswith("# "):
            continue
        if line.startswith("## "):
            out.append(f"[b]{line[3:]}[/b]")
        else:
            out.append(line.replace("[", r"\["))
    return "\n".join(out).strip()


# ---------------------------------------------------------------------------
# Building a table
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Menu
# ---------------------------------------------------------------------------


def _index(choices: list, value, default: int = 0) -> int:
    return next((i for i, (_, v) in enumerate(choices) if v == value), default)


def menu_logo() -> Text:
    """The logo between stacks of chips that stand on its baseline."""
    logo = [Text(line) for line in LOGO.split("\n")]
    base = 8                                  # "poker" stands on line 8, the p hangs below
    below = [Text("")] * (len(logo) - base)
    left = chip_pile([(5, CHIP_COLORS[0]), (3, CHIP_COLORS[1])], base) + below
    right = chip_pile([(4, CHIP_COLORS[2]), (6, CHIP_COLORS[3])], base) + below
    out = Text(no_wrap=True)
    for k, line in enumerate(hjoin([left, logo, right], gap=3)):
        if k:
            out.append("\n")
        out.append_text(line)
    return out


def menu_art() -> list[Text]:
    """A royal flush, for the menu header when there is room."""
    return hjoin([small_card(c) for c in ("Ts", "Js", "Qs", "Ks", "As")], gap=1)


class MenuScreen(Screen):
    BINDINGS = [
        Binding("question_mark,f1", "help", "Help"),
        Binding("escape,ctrl+q", "quit_app", "Quit"),
    ]

    def compose(self) -> ComposeResult:
        settings = load_settings()
        seats = [(f"{n} players", n) for n in TABLE_SIZES]
        levels = [(LEVEL_LABELS[lv], lv) for lv in LEVELS] + [("Mixed", "mixed")]
        stacks = [(label, value) for value, label in STACKS]
        blinds = [(name, name) for name in BLIND_SPEEDS]
        speeds = [(name, name) for name in SPEEDS]
        items = [
            MenuItem("continue", "Continue last match"),
            MenuItem("new", "New match"),
            MenuItem("seats", "Table", "choice", seats, _index(seats, settings.get("table_size"), 4)),
            MenuItem("difficulty", "Bots", "choice", levels,
                     _index(levels, settings.get("difficulty"), 1)),
            MenuItem("stack", "Chips", "choice", stacks, _index(stacks, settings.get("stack"), 1)),
            MenuItem("blinds", "Blinds", "choice", blinds, _index(blinds, settings.get("blinds"), 1)),
            MenuItem("speed", "Speed", "choice", speeds, _index(speeds, settings.get("speed"), 1)),
            MenuItem("fireworks", "Win animation", "choice", [("on", True), ("off", False)],
                     0 if settings.get("fireworks", True) else 1),
            MenuItem("host", "Host online game"),
            MenuItem("join", "Join online game"),
            MenuItem("resume-host", "Resume hosting"),
            MenuItem("rejoin", "Rejoin online game"),
            MenuItem("rules", "How to play"),
            MenuItem("whatsnew", "What's new"),
            MenuItem("help", "Help"),
            MenuItem("review", "Review last match"),
            MenuItem("stats", "Statistics"),
            MenuItem("quit", "Quit"),
        ]
        for item in items:
            item.gap_before = item.id in ("seats", "host", "rules")
        art = Text(no_wrap=True)
        for line in menu_art():
            art.append_text(line)
            art.append("\n")
        with Center(id="menu-center"):
            with Vertical(id="menu-box"):
                # Every part centered on its own: the menu reads as one column.
                with Center(classes="menu-row"):
                    yield Static(menu_logo(), id="menu-logo")
                with Center(classes="menu-row"):
                    yield Static("P O K E R", id="menu-logo-small")
                with Center(classes="menu-row"):
                    yield Static(art, id="menu-cards")
                with Center(classes="menu-row"):
                    yield Static(f"Texas Hold'em   v{__version__}", id="menu-version")
                with Center(classes="menu-row"):
                    yield AsciiMenu(items, id="menu")
                yield Static("", id="menu-info", markup=True)
                with Center(classes="menu-row"):
                    yield ActionBar(
                        [
                            ("↑↓ select", None),
                            ("←→ change", None),
                            ("enter confirm", "activate"),
                            ("? help", "help"),
                            ("q quit", "quit"),
                        ],
                        id="menu-footer",
                    )

    def on_mount(self) -> None:
        self._refresh_items()
        self.query_one(AsciiMenu).focus()
        self._update_info()
        self._fit_art()

    def on_resize(self, event) -> None:
        self._fit_art()

    def _fit_art(self) -> None:
        """Shrink the header art on short terminals so the menu always fits."""
        height = self.size.height
        menu = self.query_one(AsciiMenu)
        items = len(menu.visible_items())
        gaps = sum(1 for k, i in enumerate(menu.visible_items()) if k and i.gap_before)
        need = items + 3 + 1                    # the menu, its info lines, the footer
        version = height >= need + 3
        need += 3 if version else 0
        logo_h = LOGO.count("\n") + 1
        big = height >= need + gaps + logo_h + 2
        need += gaps + logo_h + 2 if big else 2
        cards = big and height >= need + 4
        self.query_one("#menu-cards", Static).display = cards
        self.query_one("#menu-logo", Static).display = big
        self.query_one("#menu-logo-small", Static).display = not big
        self.query_one("#menu-version", Static).display = version
        if menu.gaps != big:
            menu.gaps = big
            menu.refresh(layout=True)

    def on_screen_resume(self) -> None:
        self._refresh_items()
        self._fit_art()

    def _refresh_items(self) -> None:
        menu = self.query_one(AsciiMenu)
        snapshot = load_game_snapshot()
        menu.set_visible("continue", bool(snapshot) and not snapshot.get("finished"))
        online = load_online_snapshot()
        menu.set_visible("resume-host", bool(online) and not online.get("finished"))
        menu.set_visible("rejoin", bool(load_settings().get("last_online")))
        menu.set_visible("review", any(r.get("log") and not r.get("online") for r in load_history()))

    def _update_info(self) -> None:
        item = self.query_one(AsciiMenu).current_item()
        if item is None:
            return
        if item.id == "difficulty":
            info = LEVEL_INFO[str(item.value)]
        else:
            info = MENU_INFO.get(item.id, "")
        self.query_one("#menu-info", Static).update(f"[dim]{info}[/dim]")

    @on(AsciiMenu.Highlighted)
    def _highlighted(self, _: AsciiMenu.Highlighted) -> None:
        self._update_info()

    @on(AsciiMenu.Changed)
    def _changed(self, event: AsciiMenu.Changed) -> None:
        key = {"seats": "table_size", "difficulty": "difficulty", "stack": "stack",
               "blinds": "blinds", "speed": "speed", "fireworks": "fireworks"}.get(event.item_id)
        if key:
            settings = load_settings()
            settings[key] = event.value
            save_settings(settings)
        self._update_info()

    @on(AsciiMenu.Activated)
    def _activated(self, event: AsciiMenu.Activated) -> None:
        app = self.app
        assert isinstance(app, PokerApp)
        item = event.item_id
        if item == "continue":
            app.continue_local()
        elif item == "new":
            app.start_local()
        elif item == "host":
            app.push_screen(HostLobbyScreen())
        elif item == "join":
            app.push_screen(JoinLobbyScreen())
        elif item == "resume-host":
            self.run_worker(app.resume_hosting(), exclusive=False)
        elif item == "rejoin":
            last = load_settings().get("last_online") or {}
            app.push_screen(JoinLobbyScreen(prefill=str(last.get("target", "")), auto=True))
        elif item == "whatsnew":
            app.push_screen(TextPage("What's new", changelog_text()))
        elif item == "review":
            app.show_review()
        elif item == "help":
            app.push_screen(TextPage("Help", HELP_TEXT))
        elif item == "rules":
            app.push_screen(TextPage("How to play", RULES_TEXT))
        elif item == "stats":
            app.push_screen(TextPage("Statistics", "\n".join(stats_summary())))
        elif item == "quit":
            app.exit()

    def action_help(self) -> None:
        self.app.push_screen(TextPage("Help", HELP_TEXT))

    def action_quit_app(self) -> None:
        self.app.exit()

    def on_action_bar_invoked(self, event) -> None:
        if event.action == "activate":
            self.query_one(AsciiMenu).action_activate()
        elif event.action == "help":
            self.action_help()
        elif event.action == "quit":
            self.app.exit()


# ---------------------------------------------------------------------------
# The game screen: draws a view, collects the player's action
# ---------------------------------------------------------------------------

FOOTER = [("h hint", "hint"), ("v review", "review"), ("/ cmd", "cmd"), ("? help", "help"),
          ("esc menu", "menu"), ("ctrl+q quit", "quit")]


class GameScreen(Screen):
    """Base screen. Subclasses provide the view and take the action."""

    online = False
    allow_skip = False
    AUTO_FOCUS = ""  # nothing focused: the keys go to the table, not the command line

    BINDINGS = [
        Binding("f", "fold", show=False),
        Binding("c", "call", show=False),
        Binding("r", "raise", show=False),
        Binding("a", "allin", show=False),
        Binding("left", "adjust(-1)", show=False),
        Binding("right", "adjust(1)", show=False),
        Binding("down", "adjust(-5)", show=False),
        Binding("up", "adjust(5)", show=False),
        Binding("1", "preset('min')", show=False),
        Binding("2", "preset('half')", show=False),
        Binding("3", "preset('pot')", show=False),
        Binding("4", "preset('max')", show=False),
        Binding("enter,space", "confirm", show=False),
        Binding("escape", "back", show=False),
        Binding("slash", "command", show=False),
        Binding("question_mark,f1", "help", show=False),
        Binding("n", "new_match", show=False),
        Binding("m", "menu_key", show=False),
        Binding("h", "hint", show=False),
        Binding("v", "review", show=False),
        Binding("ctrl+q", "quit_app", show=False),
    ]

    def __init__(self) -> None:
        super().__init__()
        self.view: dict = {}
        self._raise: Optional[int] = None
        self._recorded = False
        self._note = ""
        self._ready = False
        self._hints = 0
        self._fx_timer = None

    def compose(self) -> ComposeResult:
        yield Static("", id="statusbar", markup=True)
        yield Static("", id="table")
        log = RichLog(id="log", wrap=True, markup=True, highlight=False)
        log.can_focus = False
        yield log
        yield Static("", id="prompt", markup=True)
        yield ActionBar([], id="actions")
        yield Input(placeholder="command, e.g. /raise 250 or /help", id="command")
        yield ActionBar(FOOTER, id="footer-keys")
        yield Fireworks(id="fireworks")

    def on_mount(self) -> None:
        self.query_one("#command", Input).display = False
        self._ready = True

    def match_seed(self) -> Optional[int]:
        return None

    # -- hints, the review, the history --------------------------------------

    def action_hint(self) -> None:
        view, legal, me = self.view, self.legal, self.me
        if not legal or me is None:
            self.log_write(f"[{HINT}]A hint is for your turn.[/]")
            return
        p = view["players"][me]
        in_hand = sum(1 for i, q in enumerate(view["players"])
                      if i != me and q.get("cards") and not q.get("folded"))
        a = M.advice(p["cards"], view.get("board") or [], in_hand, legal, view.get("street", ""))
        self._hints += 1
        self.log_write(f"[{HINT}]Hint: {M.hint_text(a)}[/]")
        self.refresh_view()

    def review_record(self) -> Optional[dict]:
        """The record of this match so far, for `v` (None when this device
        does not run the table)."""
        return None

    def action_review(self) -> None:
        record = self.review_record()
        if record is None:
            self.log_write("[dim]The review is for matches on this device; the host has the cards.[/dim]")
            return
        app = self.app
        assert isinstance(app, PokerApp)
        app.show_review(record)

    def history_record(self) -> Optional[dict]:
        return None

    # -- win fireworks -------------------------------------------------------

    def _celebrate(self, detail: str) -> None:
        if not load_settings().get("fireworks", True):
            return
        self.call_after_refresh(self._start_fireworks, detail)

    def _start_fireworks(self, detail: str) -> None:
        if not self.is_mounted or self._fx_timer is not None or self.app.screen is not self:
            return
        try:
            backdrop = self._compositor.render_strips()
        except Exception:  # noqa: BLE001 - the show works on a blank backdrop too
            backdrop = []
        fx.ACCENT = ACCENT
        self.query_one(Fireworks).start(detail, backdrop)
        self._fx_timer = self.set_interval(FX_DT, self._fx_step)

    def _fx_step(self) -> None:
        if not self.query_one(Fireworks).step():
            self.stop_fireworks()

    def stop_fireworks(self) -> None:
        if self._fx_timer is not None:
            self._fx_timer.stop()
        self._fx_timer = None
        try:
            self.query_one(Fireworks).stop()
        except NoMatches:
            pass

    @on(Fireworks.Skip)
    def _skip_fx(self, _: Fireworks.Skip) -> None:
        self.stop_fireworks()

    def check_action(self, action: str, parameters: tuple) -> Optional[bool]:
        # During the fireworks no binding runs: a key only skips the show.
        if getattr(self, "_fx_timer", None) is not None:
            return False
        return True

    # -- the view ----------------------------------------------------------

    @property
    def me(self) -> Optional[int]:
        return self.view.get("you")

    @property
    def legal(self) -> Optional[dict]:
        return self.view.get("legal")

    def log_write(self, text: str) -> None:
        try:
            self.query_one("#log", RichLog).write(text)
        except Exception:  # noqa: BLE001 - screen not composed yet
            pass

    def _log_event(self, line: str) -> None:
        if line.startswith(("Flop:", "Turn:", "River:")) or " shows " in line:
            line = _CARD_RE.sub(lambda m: _rank(m.group(0)) + SUIT[m.group(2)], line)
        safe = line.replace("[", r"\[")
        if line.startswith("Hand "):
            self.log_write(f"\n[b]{safe}[/b]")
        elif " wins " in line or " split " in line or line.endswith("wins the match!"):
            self.log_write(f"[{GOOD}]{safe}[/{GOOD}]")
        elif " is out " in line:
            self.log_write(f"[{RED}]{safe}[/{RED}]")
        elif line.startswith(("Flop", "Turn", "River", "Blinds")):
            self.log_write(f"[b]{safe}[/b]")
        else:
            self.log_write(safe)

    def apply_view(self, view: dict, lines: Optional[list] = None) -> None:
        self.view = view
        if not self.legal:
            self._raise = None
        for line in lines or []:
            self._log_event(line)
        if view.get("finished") and not self._recorded:
            self._recorded = True
            self._match_over()
        self.refresh_view()

    def _match_over(self) -> None:
        players = self.view.get("players", [])
        ranked = sorted(
            (p for p in players if p.get("place")), key=lambda p: p["place"]
        )
        # The places on one line of their own under the heading: short enough to
        # stay whole next to the table, and still in view above the actions.
        standing = "   ".join(f"{p['place']}. {p['name']}" for p in ranked)
        self.log_write(f"\n[b]Final standings[/b]\n{standing}")
        me = self.me
        if me is None or not players[me].get("place"):
            return
        place = players[me]["place"]
        self.log_write(
            f"\n[b {ACCENT}]You won the match![/]" if place == 1
            else f"\n[b]You finished {ordinal(place)} of {len(players)}.[/b]"
        )
        first = record_match(
            {
                "match_id": self.view.get("match_id"),
                "place": place,
                "players": len(players),
                "won": place == 1,
                "hands": self.view.get("hand_no", 0),
                "best_pot": self.view.get("biggest_pot", 0),
                "bots": sum(1 for p in players if p.get("is_bot")),
                "online": self.online,
            }
        )
        record = self.history_record() if first else None
        if record is not None:
            append_history(record)
        if self.review_record() is not None:
            self.log_write("[dim]v reviews the match: every decision with your win chance.[/dim]")
        if place == 1 and first:
            self._celebrate(f"1st of {len(players)}   {self.view.get('hand_no', 0)} hands")

    def status_extra(self) -> str:
        return ""

    def refresh_view(self) -> None:
        if not self._ready or not self.view:
            return
        view = self.view
        sb, bb = view.get("blinds", [0, 0])
        left = sum(1 for p in view["players"] if not p.get("out"))
        head = Text.from_markup(f" [b {ACCENT}]POKER[/]")
        head.append(f"  Hand {view.get('hand_no', 0)}  Blinds {sb}/{bb}", "dim")
        up = view.get("level_up_in")
        if up and not view.get("finished"):
            head.append(f", up in {up} hand{'s' if up != 1 else ''}", "dim")
        seed = self.match_seed()
        if seed:
            head.append(f"  Match #{seed}", "dim")
        right = Text()
        extra = self.status_extra()
        if extra:
            right.append_text(Text.from_markup(extra))
            right.append("   ")
        right.append(f"{left} of {len(view['players'])} left", "dim")
        right.append("   Hints ", "dim")
        right.append(str(self._hints), "bold")
        right.append(" ")
        width = self.size.width or 80
        pad = max(1, width - head.cell_len - right.cell_len)
        self.query_one("#statusbar", Static).update(head + Text(" " * pad) + right)
        table = render_table(view, width)
        # The action line and the footer must always show: without the room
        # for the table picture the seats stack in rows, and without room
        # for any card art the table draws compact.
        room = self.size.height - 9   # statusbar, margins, two log lines, the gap, prompt, actions, footer
        if self.size.height and table.plain.count("\n") > room:
            table = render_table(view, width, arena=False)
        if self.size.height and table.plain.count("\n") > room:
            table = render_table(view, width, compact=True)
        self.query_one("#table", Static).update(table)
        self._refresh_actions()

    def on_resize(self, event) -> None:
        self.refresh_view()

    def _refresh_actions(self) -> None:
        view, legal = self.view, self.legal
        prompt = self.query_one("#prompt", Static)
        bar = self.query_one("#actions", ActionBar)
        if view.get("finished"):
            prompt.update("[b]Match over.[/b]")
            bar.set_segments([("n new match", "new"), ("m menu", "menu")])
        elif legal and self._raise is not None:
            verb = "Raise to" if legal["current_bet"] else "Bet"
            prompt.update(
                f"[b {ACCENT}]{verb} {self._raise:,}[/]  [dim]min {legal['min_raise_to']:,}"
                f", max {legal['max_raise_to']:,}, arrows change the amount[/dim]"
            )
            bar.set_segments(
                [
                    ("- less", "dec"), ("+ more", "inc"), ("1 min", "rmin"),
                    ("2 half pot", "rhalf"), ("3 pot", "rpot"), ("4 all-in", "rmax"),
                    ("enter confirm", "confirm"), ("esc cancel", "cancel"),
                ]
            )
        elif legal:
            to_call = legal["to_call"]
            chips = view["players"][self.me]["chips"]
            prompt.update(
                f"[b {ACCENT}]YOUR TURN[/]"
                + (f"  [dim]{to_call:,} to call, pot {legal['pot']:,}[/dim]" if to_call else "")
            )
            segments = []
            if to_call:
                segments.append(("f fold", "fold"))
                label = f"c call {to_call:,}" + (" (all-in)" if to_call >= chips else "")
                segments.append((label, "call"))
            else:
                segments.append(("c check", "call"))
            if legal["min_raise_to"]:
                segments.append(("r raise" if legal["current_bet"] else "r bet", "raise"))
                segments.append((f"a all-in {legal['max_raise_to']:,}", "allin"))
            bar.set_segments(segments)
        else:
            to_act = view.get("to_act")
            if self._note:
                prompt.update(self._note)
            elif to_act is not None:
                prompt.update(f"[dim]Waiting for {view['players'][to_act]['name']}...[/dim]")
            elif view.get("pending") == "next" and view.get("hand_no"):
                prompt.update("[dim]Next hand coming up...[/dim]")
            else:
                prompt.update("")
            skip = self.allow_skip and view.get("pending") and view.get("hand_no")
            bar.set_segments([("space deal on", "skip")] if skip else [])

    # -- the player's action ------------------------------------------------

    def submit(self, kind: str, amount: int = 0) -> None:
        raise NotImplementedError

    def skip_pause(self) -> None:
        pass

    def _clamp(self, amount: int) -> int:
        legal = self.legal or {}
        return max(legal.get("min_raise_to", 0), min(int(amount), legal.get("max_raise_to", 0)))

    def _preset(self, name: str) -> int:
        legal = self.legal or {}
        base = legal.get("current_bet", 0)
        pot = legal.get("pot", 0) + legal.get("to_call", 0)
        target = {
            "min": legal.get("min_raise_to", 0),
            "half": base + pot // 2,
            "pot": base + pot,
            "max": legal.get("max_raise_to", 0),
        }[name]
        return self._clamp(target)

    def _send(self, kind: str, amount: int = 0) -> None:
        if not self.legal:
            return
        self._raise = None
        self.submit(kind, amount)

    def action_fold(self) -> None:
        if self.legal and self._raise is None:
            self._send("fold")

    def action_call(self) -> None:
        if self.legal and self._raise is None:
            self._send("call")

    def action_raise(self) -> None:
        if self.legal and self.legal["min_raise_to"]:
            self._raise = self._preset("half" if not self.legal["current_bet"] else "min")
            self._refresh_actions()

    def action_allin(self) -> None:
        if not self.legal:
            return
        if self.legal["min_raise_to"]:
            self._raise = self._preset("max")
            self._refresh_actions()
        elif self.legal["to_call"]:
            self._send("call")

    def action_adjust(self, steps: int) -> None:
        if self.legal and self._raise is not None:
            self._raise = self._clamp(self._raise + steps * self.legal["big_blind"])
            self._refresh_actions()

    def action_preset(self, name: str) -> None:
        if self.legal and self._raise is not None:
            self._raise = self._preset(name)
            self._refresh_actions()

    def action_confirm(self) -> None:
        if self.legal and self._raise is not None:
            self._send("raise", self._raise)
        elif not self.legal:
            self.skip_pause()

    def action_back(self) -> None:
        command = self.query_one("#command", Input)
        if command.display:
            command.display = False
            command.value = ""
            self.set_focus(None)
        elif self._raise is not None:
            self._raise = None
            self._refresh_actions()
        else:
            self.action_to_menu()

    def action_command(self) -> None:
        command = self.query_one("#command", Input)
        command.display = True
        command.value = "/"
        command.focus()
        command.cursor_position = 1

    def action_help(self) -> None:
        self.app.push_screen(TextPage("Help", HELP_TEXT))

    def action_new_match(self) -> None:
        if self.view.get("finished"):
            self.new_match()

    def action_menu_key(self) -> None:
        if self.view.get("finished"):
            self.action_to_menu()

    def new_match(self) -> None:
        pass

    def action_to_menu(self) -> None:
        self.app.pop_screen()

    def action_quit_app(self) -> None:
        self.app.exit()

    @on(ActionBar.Invoked)
    def _bar(self, event: ActionBar.Invoked) -> None:
        action = event.action
        simple = {
            "fold": self.action_fold, "call": self.action_call, "raise": self.action_raise,
            "allin": self.action_allin, "confirm": self.action_confirm,
            "cancel": self.action_back, "skip": self.skip_pause, "cmd": self.action_command,
            "help": self.action_help, "menu": self.action_to_menu, "quit": self.action_quit_app,
            "new": self.action_new_match, "hint": self.action_hint,
            "review": self.action_review,
        }
        if action in simple:
            simple[action]()
        elif action in ("dec", "inc"):
            self.action_adjust(-1 if action == "dec" else 1)
        elif action in ("rmin", "rhalf", "rpot", "rmax"):
            self.action_preset(action[1:])

    @on(Input.Submitted, "#command")
    def _command_submitted(self, event: Input.Submitted) -> None:
        text = event.value.strip()
        event.input.value = ""
        event.input.display = False
        self.set_focus(None)
        if text:
            self.handle_command(text)

    def handle_command(self, text: str) -> None:
        parts = text.lstrip("/").split()
        if not parts:
            return
        cmd, args = parts[0].lower(), parts[1:]
        app = self.app
        assert isinstance(app, PokerApp)
        if cmd in ("fold", "f"):
            self.action_fold()
        elif cmd in ("check", "call", "c"):
            self.action_call()
        elif cmd in ("raise", "bet", "r"):
            if not self.legal or not self.legal["min_raise_to"]:
                self.log_write("[dim]You cannot raise right now.[/dim]")
            elif args and args[0].replace(",", "").replace(".", "").isdigit():
                self._send("raise", self._clamp(int(args[0].replace(",", "").replace(".", ""))))
            else:
                self.action_raise()
        elif cmd in ("allin", "all-in", "shove"):
            if self.legal:
                self._send("allin")
        elif cmd == "speed":
            if args and args[0].lower() in SPEEDS:
                settings = load_settings()
                settings["speed"] = args[0].lower()
                save_settings(settings)
                self.log_write(f"Speed: {args[0].lower()}.")
            else:
                self.log_write(f"Usage: /speed {'|'.join(SPEEDS)}")
        elif cmd in ("help", "?"):
            self.action_help()
        elif cmd in ("hint", "h"):
            self.action_hint()
        elif cmd in ("review", "v"):
            self.action_review()
        elif cmd == "rules":
            app.push_screen(TextPage("How to play", RULES_TEXT))
        elif cmd == "stats":
            app.push_screen(TextPage("Statistics", "\n".join(stats_summary())))
        elif cmd == "version":
            self.log_write(f"poker v{__version__}")
        elif cmd == "update":
            self.log_write("[dim]Checking for updates...[/dim]")
            app.manual_update(self)
        elif cmd == "restart":
            app.request_restart(resume=not self.online and not self.view.get("finished"))
        elif cmd == "new":
            self.new_match()
        elif cmd == "menu":
            self.action_to_menu()
        elif cmd in ("quit", "q", "exit"):
            self.action_quit_app()
        else:
            self.log_write(f"[dim]Unknown command: /{cmd}. Try /help.[/dim]")


class LocalGameScreen(GameScreen):
    """This device runs the table: you in seat 0, bots in the others."""

    allow_skip = True

    def __init__(self, table: Table, resumed: bool = False, settings: Optional[dict] = None,
                 hints: int = 0) -> None:
        super().__init__()
        self.table = table
        self._resumed = resumed
        self._driving = False
        self._skip = asyncio.Event()
        # The settings this match was dealt with, as in games.jsonl.
        self.match_settings = dict(settings or M.match_settings(load_settings()))
        self._hints = hints
        self._last_input = time.monotonic()

    def match_seed(self) -> Optional[int]:
        return self.table.seed

    def review_record(self) -> Optional[dict]:
        return M.make_record(self.table, M.to_saved(self.match_settings), online=self.online,
                             hints=self._hints)

    def history_record(self) -> Optional[dict]:
        return self.review_record()

    def on_mount(self) -> None:
        super().on_mount()
        if self._resumed:
            self.log_write("[dim]Match resumed.[/dim]")
        self._sync()
        self.kick()

    # -- publishing the state ----------------------------------------------

    def my_view(self) -> dict:
        return self.table.view(0)

    def _publish(self, lines: list) -> None:
        pass

    def _persist(self) -> None:
        if self.table.finished:
            clear_saved_game()
        else:
            save_game_snapshot({"table": self.table.to_dict(), "finished": False,
                                "settings": self.match_settings, "hints": self._hints})

    def _sync(self) -> None:
        lines = self.table.drain_events()
        self._publish(lines)
        self.apply_view(self.my_view(), lines)
        self._persist()

    # -- running the table ---------------------------------------------------

    def _actor(self, idx: int) -> str:
        """Who decides for this seat: "human" (this device), "bot", "remote"
        (a connected player) or "away" (a player who is not there)."""
        return "bot" if self.table.players[idx].is_bot else "human"

    def _bot_level(self, idx: int) -> str:
        return self.table.players[idx].level or "medium"

    def _held(self) -> bool:
        return False

    def kick(self) -> None:
        """Let the table run on until it needs a person again."""
        if not self._driving and self._ready:
            self._driving = True
            self.run_worker(self._drive(), exclusive=False)

    async def _pause(self, seconds: float, skippable: bool = False) -> None:
        if seconds <= 0:
            await asyncio.sleep(0)
            return
        if skippable and self.allow_skip:
            self._skip.clear()
            try:
                await asyncio.wait_for(self._skip.wait(), timeout=seconds)
            except asyncio.TimeoutError:
                pass
        else:
            await asyncio.sleep(seconds)

    def skip_pause(self) -> None:
        self._skip.set()

    async def _drive(self) -> None:
        table = self.table
        try:
            while not table.finished and not self._held():
                think, street, hand_end = SPEEDS.get(
                    str(load_settings().get("speed", "normal")), SPEEDS["normal"]
                )
                if table.pending:
                    first = table.pending == "next" and table.hand_no == 0
                    wait = 0 if first else (hand_end if table.pending == "next" else street)
                    await self._pause(wait, skippable=True)
                    table.proceed()
                    self._sync()
                    continue
                idx = table.to_act
                if idx is None:
                    return
                actor = self._actor(idx)
                if actor == "bot":
                    await self._pause(think)
                    if table.to_act != idx or table.pending:
                        continue
                    bot_play(table, idx, self._bot_level(idx))
                    self._sync()
                elif actor == "away":
                    waited = 0.0
                    grace = self._grace(idx)
                    while (
                        waited < grace and table.to_act == idx and not table.pending
                        and self._actor(idx) == "away"
                    ):
                        await asyncio.sleep(0.5)
                        waited += 0.5
                    if table.to_act != idx or table.pending or self._actor(idx) != "away":
                        continue
                    table.act(idx, "check" if table.legal(idx)["to_call"] == 0 else "fold")
                    self._sync()
                else:
                    return  # a person's turn: their action kicks the table again
        finally:
            self._driving = False

    def _grace(self, idx: int) -> float:
        return 0.0

    def submit(self, kind: str, amount: int = 0) -> None:
        table = self.table
        now = time.monotonic()
        # Play time without the idle stretches: a pause counts at most 2 minutes.
        table.elapsed += min(now - self._last_input, 120.0)
        self._last_input = now
        if table.act(0, kind, amount):
            table.log.append(M.log_entry(table.elapsed, kind, amount))
            self._sync()
            self.kick()

    def new_match(self) -> None:
        app = self.app
        assert isinstance(app, PokerApp)
        app.pop_screen()
        app.start_local()

    def action_to_menu(self) -> None:
        self._persist()
        self.app.pop_screen()


# ---------------------------------------------------------------------------
# The app
# ---------------------------------------------------------------------------


class PokerApp(App):
    TITLE = f"Poker v{__version__}"

    BINDINGS = [Binding("f2", "screenshot", "Screenshot", show=False)]

    CSS = """
    Screen { background: ansi_default; color: ansi_default; }

    /* Menu */
    #menu-center { align: center middle; height: 1fr; }
    #menu-box {
        width: 100%; height: auto; max-height: 100%; overflow-y: auto; scrollbar-size-vertical: 0;
    }
    #menu-logo { width: auto; }
    #menu-logo-small { width: auto; text-style: bold; color: $accent; margin-bottom: 1; }
    #menu-cards { width: auto; height: 3; margin-top: 1; }
    #menu-version { width: auto; color: ansi_bright_black; margin-top: 1; margin-bottom: 1; }
    AsciiMenu { width: auto; height: auto; }
    #menu-info { width: 100%; height: 2; margin-top: 1; text-align: center; }
    .menu-row { width: 100%; height: auto; }
    #menu-footer { color: ansi_bright_black; width: auto; }

    /* Game */
    GameScreen { layers: default fx; }
    Fireworks { layer: fx; width: 100%; height: 100%; display: none; }
    #statusbar { height: 1; }
    #table { height: auto; margin-top: 1; }
    #log {
        height: 1fr; min-height: 2; padding: 0 2; margin-bottom: 1; background: ansi_default;
        scrollbar-size-vertical: 0;
    }
    #prompt { height: 1; padding-left: 1; }
    #actions { height: 1; }
    #command { border: none; height: 1; padding: 0 1; background: ansi_default; }
    #footer-keys { height: 1; color: ansi_bright_black; }

    /* Online lobbies */
    #lobby-box { width: 1fr; height: 1fr; padding: 1 2; }
    .lobby-label { margin-top: 1; color: ansi_bright_black; }
    #lobby-box Input { border: none; height: 1; padding: 0; background: ansi_default; max-width: 40; }
    #lobby-players { margin-top: 1; }
    #join-status { margin-top: 1; }
    #lobby-footer, #join-footer { height: 1; color: ansi_bright_black; }

    /* Text pages */
    #page-title { height: 1; text-style: bold; }
    #page-scroll {
        height: 1fr; scrollbar-size-vertical: 1;
        scrollbar-background: ansi_default; scrollbar-color: ansi_bright_black;
        scrollbar-background-hover: ansi_default; scrollbar-color-hover: ansi_white;
        scrollbar-background-active: ansi_default; scrollbar-color-active: ansi_white;
    }
    #page-body { padding: 1 2; }
    #page-footer { height: 1; color: ansi_bright_black; }
    """

    def __init__(
        self,
        no_update: bool = False,
        new: bool = False,
        seed: Optional[int] = None,
        resume: bool = False,
        online: Optional[tuple] = None,
    ) -> None:
        # An explicit --color (chat battles) themes the whole accent, not
        # just the name. Set before super().__init__, which reads the CSS
        # variables.
        global ACCENT
        own = net.player_color()
        if own:
            ACCENT = own
        self._accent = ACCENT
        super().__init__(ansi_color=True)
        self.no_update = no_update
        self.new = new
        self.seed = seed
        self.resume = resume
        self.online = online  # ("host"|"join", ROOMCODE, autostart, expect)
        self._restart_args: Optional[list[str]] = None

    def get_css_variables(self) -> dict[str, str]:
        variables = super().get_css_variables()
        variables["accent"] = self._accent
        return variables

    def action_screenshot(self) -> None:
        import datetime

        try:
            target = Path.home() / "Downloads"
            if not target.is_dir():
                target = Path.home()
            stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
            path = target / f"poker-{stamp}.svg"
            path.write_text(self.export_screenshot())
            self.notify(f"Screenshot saved: {path}", timeout=6)
        except Exception:  # noqa: BLE001
            self.notify("Screenshot failed.", severity="warning", timeout=6)

    def on_mount(self) -> None:
        self.push_screen(MenuScreen())
        if self.online:
            self.run_worker(self._online_entry(), exclusive=False)
        elif self.new:
            self.start_local(seed=self.seed)
        elif self.resume:
            self.continue_local()
        self._whats_new()
        if not self.no_update:
            self._update_check()

    # -- local matches -----------------------------------------------------

    def start_local(self, seed: Optional[int] = None) -> None:
        settings = load_settings()
        ms = M.match_settings(settings)
        snapshot = load_game_snapshot()
        if snapshot and not snapshot.get("finished"):
            try:
                old = Table.from_dict(snapshot["table"])
            except (KeyError, TypeError, ValueError):
                old = None
            if old is not None and seed is not None and old.seed == seed \
                    and snapshot.get("settings") == ms:
                # The same match number again (a battle, a restarted
                # terminal): carry on, do not deal it anew.
                self.continue_local()
                return
            if old is not None and old.log:
                # Walking away from a match counts as a loss, and it stays
                # in the history like every other match.
                old_ms = snapshot.get("settings") or ms
                append_history(M.make_record(old, M.to_saved(old_ms), abandoned=True,
                                             hints=int(snapshot.get("hints") or 0)))
                record_match({"match_id": old.match_id, "place": None, "won": False,
                              "players": len(old.players), "hands": old.hand_no,
                              "abandoned": True, "online": False})
            clear_saved_game()
        name = net.player_name() or "You"
        seed = seed if seed is not None else M.new_seed()
        table = new_table(name, settings, host_color=net.player_color(), seed=seed)
        self.push_screen(LocalGameScreen(table, settings=ms))

    def continue_local(self) -> None:
        snapshot = load_game_snapshot()
        if not snapshot or snapshot.get("finished"):
            return
        try:
            table = Table.from_dict(snapshot["table"])
        except (KeyError, TypeError, ValueError):
            clear_saved_game()
            self.notify("The saved match could not be read.", severity="warning")
            return
        self.push_screen(LocalGameScreen(table, resumed=True, settings=snapshot.get("settings"),
                                         hints=int(snapshot.get("hints") or 0)))

    def show_review(self, record: Optional[dict] = None) -> None:
        """The review of a match (default: the last one in the history)."""
        if record is None:
            history = [r for r in load_history() if r.get("log") and not r.get("online")]
            if not history:
                self.notify("No match to review yet.", timeout=4)
                return
            record = history[-1]
        self.notify("Replaying the match...", timeout=2)
        self._review_worker(record)

    @work(thread=True, exclusive=True, group="review")
    def _review_worker(self, record: dict) -> None:
        lines = M.review(record, name=net.player_name() or "You")
        title = f"Review of match #{record.get('seed')}"
        self.call_from_thread(self._show_page, title, "\n".join(lines))

    def _show_page(self, title: str, body: str) -> None:
        # Built here, on the app's own loop: a Screen made in a worker
        # thread has no event loop on Python 3.9.
        self.push_screen(TextPage(title, body))

    # -- online ------------------------------------------------------------

    async def _open_server(self, server: net.HostServer, code: str) -> None:
        # The direct LAN port is a best-effort bonus; the relay drives the
        # match either way, so a busy port must not block it.
        try:
            await server.start()
        except OSError:
            pass
        server.relay = net.RelaySlots(server, code)
        self.run_worker(server.relay.run(), exclusive=False)

    async def resume_hosting(self) -> bool:
        """Reopen an unfinished online match; seats stay reserved by device."""
        snap = load_online_snapshot()
        if not snap or snap.get("finished"):
            return False
        try:
            table = Table.from_dict(snap["table"])
        except (KeyError, TypeError, ValueError):
            return False
        meta = snap.get("online_host") or {}
        server = net.HostServer(str(meta.get("host_name") or table.players[0].name))
        server.started = True
        uuids: dict[int, str] = {}
        for idx, dev in enumerate(snap.get("uuids", [])):
            if idx == 0 or not dev or idx >= len(table.players):
                continue
            uuids[idx] = str(dev)
            server.seats.append(net.Seat(uuid=str(dev), name=table.players[idx].name,
                                         color=table.players[idx].color))
        await self._open_server(server, str(meta.get("room") or net.make_room_code()))
        self.push_screen(OnlineHostScreen(table, server, uuids, resumed=True))
        return True

    async def _online_entry(self) -> None:
        """CLI-driven online start: --host CODE / --join CODE."""
        role, code, autostart, expect, seed = (tuple(self.online or ()) + ("", "", False, [], None))[:5]
        self._host_seed = seed
        if role == "join":
            self.push_screen(JoinLobbyScreen(prefill=code, auto=True))
            return
        # Hosting: an unfinished match with this code resumes seamlessly, so
        # a killed session (chat battles run in tmux) picks up where it was.
        snap = load_online_snapshot() or {}
        if (snap.get("online_host") or {}).get("room") == code and await self.resume_hosting():
            return
        if expect or autostart:
            await self.host_with_roster(code, list(expect or []))
            return
        self.push_screen(HostLobbyScreen(room=code))

    async def host_with_roster(self, code: str, expect: list) -> None:
        """Chat battles: no lobby. The expected people get a seat right away
        (they bind to it when they join) and bots fill the rest."""
        server = net.HostServer(net.player_name() or "Host")
        server.started = True
        remotes = []
        for name, color in expect[: server.max_remote]:
            server.seats.append(net.Seat(uuid=f"expect:{name}", name=name, color=color))
            remotes.append((name, color))
        table = new_table(server.host_name, load_settings(), remotes, net.player_color(),
                          seed=getattr(self, "_host_seed", None) or M.new_seed())
        uuids = {i + 1: seat.uuid for i, seat in enumerate(server.seats)}
        await self._open_server(server, code)
        self.push_screen(OnlineHostScreen(table, server, uuids, hold=bool(remotes)))

    # -- updates -----------------------------------------------------------

    def request_restart(self, resume: bool = False) -> None:
        """Exit and relaunch into the (possibly just-updated) code."""
        self._restart_args = ["--no-update"] + (["--resume"] if resume else [])
        self.exit()

    def _whats_new(self) -> None:
        from ..config import SETTINGS_FILE

        first_run = not SETTINGS_FILE.exists()
        settings = load_settings()
        if settings.get("last_seen_version") == __version__:
            return
        settings["last_seen_version"] = __version__
        save_settings(settings)
        if first_run:
            return
        summary = _changelog_summary(__version__)
        if summary:
            self.notify(summary, title=f"What's new in v{__version__}", timeout=12)

    @work(thread=True, exclusive=True, group="update")
    def _update_check(self) -> None:
        result = check_and_update()
        if result.status == "updated":
            self.call_from_thread(self._apply_background_update, result)

    def _apply_background_update(self, result) -> None:
        if not any(isinstance(s, GameScreen) for s in self.screen_stack):
            self.request_restart(resume=False)
            return
        self.notify(
            f"Update installed: v{result.new_version or '?'}. Type /restart to apply it now.",
            title="Update",
            timeout=10,
        )

    def manual_update(self, screen: GameScreen) -> None:
        self._manual_update(screen)

    @work(thread=True, exclusive=True, group="update")
    def _manual_update(self, screen: GameScreen) -> None:
        result = check_and_update()
        self.call_from_thread(screen.log_write, result.message)


def _changelog_summary(version: str, max_lines: int = 6) -> Optional[str]:
    """First lines of this version's CHANGELOG.md section."""
    try:
        lines = (Path(REPO_DIR) / "CHANGELOG.md").read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    out: list[str] = []
    in_section = False
    for line in lines:
        if line.startswith("## "):
            if in_section:
                break
            in_section = version in line
            continue
        if in_section and line.strip():
            out.append(line.strip().lstrip("- "))
            if len(out) >= max_lines:
                break
    return "\n".join(out) if out else None


def run(
    no_update: bool = False,
    new: bool = False,
    seed: Optional[int] = None,
    resume: bool = False,
    online: Optional[tuple] = None,
) -> None:
    app = PokerApp(no_update=no_update, new=new, seed=seed, resume=resume, online=online)
    app.run()
    if app._restart_args is not None:
        # Terminal state is restored at this point; swap in the new code.
        os.execv(sys.executable, [sys.executable, "-m", "poker_app", *app._restart_args])


# ---------------------------------------------------------------------------
# Online multiplayer (host-authoritative; see poker_app/net.py)
# ---------------------------------------------------------------------------


class HostLobbyScreen(Screen):
    """Host a match: shows the room code and who has joined."""

    BINDINGS = [
        Binding("escape", "leave", "Back"),
        Binding("up", "app.focus_previous", show=False),
        Binding("down", "app.focus_next", show=False),
    ]

    def __init__(self, room: Optional[str] = None) -> None:
        super().__init__()
        # A pre-agreed room code is reused instead of rerolled, so joiners
        # who got it out-of-band always land in this match.
        self._fixed_room = (room or "").upper() or None

    def compose(self) -> ComposeResult:
        yield Static(" Host online game   [b]you are in the lobby[/b]", id="page-title", markup=True)
        with Vertical(id="lobby-box"):
            yield Static("Your name:", classes="lobby-label")
            yield Input(value=net.player_name() or "Host", id="lobby-name")
            yield Static("[dim]Getting a room code...[/dim]", id="lobby-code", markup=True)
            yield Static("", id="lobby-players", markup=True)
            yield ActionBar([("d direct connections (lan/tailscale)", "direct")], id="lobby-direct-toggle")
            yield Static("", id="lobby-direct", markup=True)
        yield ActionBar(
            [("enter start match", "start"), ("c new code", "newcode"), ("esc back", "leave")],
            id="lobby-footer",
        )

    def on_mount(self) -> None:
        self.server = net.HostServer(net.player_name() or "Host")
        self._started = False
        self._direct_lines: list[str] = ["[dim]starting...[/dim]"]
        self._show_direct = False
        self.room = ""
        self._render_players()
        self.run_worker(self._boot(), exclusive=False)
        self.run_worker(self._consume(), exclusive=False)

    async def _boot(self) -> None:
        try:
            port = await self.server.start()
            self._direct_lines = [
                f"  {ip}:{port}   [dim]{label}[/dim]" for label, ip in net.local_addresses()
            ] or ["  [dim]no direct address found[/dim]"]
        except OSError as exc:
            self._direct_lines = [f"  [dim]no direct port ({exc}); the room code still works[/dim]"]
        self._render_direct()
        await self._new_room()

    async def _new_room(self) -> None:
        if getattr(self.server, "relay", None) is not None:
            self.server.relay.stop()
        self.room = self._fixed_room or net.make_room_code()
        self.server.relay = net.RelaySlots(self.server, self.room)
        self.app.run_worker(self.server.relay.run(), exclusive=False)
        self.query_one("#lobby-code", Static).update("[dim]Getting a room code...[/dim]")
        self.run_worker(self._relay_status(), exclusive=False)

    async def _relay_status(self) -> None:
        room = self.room
        for _ in range(80):
            if self.server.relay.ok is not None or self.room != room:
                break
            await asyncio.sleep(0.25)
        if self.room != room or not self.is_mounted:
            return
        code = self.query_one("#lobby-code", Static)
        if self.server.relay.ok:
            spaced = " ".join(self.room)
            code.update(
                f"\nRoom code:   [b reverse {ACCENT}]  {spaced}  [/b reverse {ACCENT}]\n"
                f"[dim]Friends: open poker -> Join online game -> type this code. "
                f"Works from anywhere.[/dim]"
            )
        else:
            code.update(
                "[red]Relay not reachable;[/red] [dim]use a direct address below (press d).[/dim]"
            )

    def _render_direct(self) -> None:
        panel = self.query_one("#lobby-direct", Static)
        if self._show_direct:
            panel.update(
                "[b]Direct addresses[/b] [dim](same network, Tailscale or ZeroTier; "
                "no relay needed)[/dim]\n" + "\n".join(self._direct_lines)
            )
        else:
            panel.update("")

    async def _consume(self) -> None:
        while not self._started:
            kind, *_ = await self.server.events.get()
            if kind in ("join", "leave"):
                self._render_players()

    def _render_players(self) -> None:
        lines = [
            "[b]At the table:[/b]",
            f"  [{ACCENT}]{self.server.host_name}[/{ACCENT}] [dim](you, host)[/dim]",
        ]
        for i, seat in enumerate(self.server.seats, start=1):
            state = "" if seat.connected else "  [red]offline[/red]"
            lines.append(f"  {seat.name}{state}  [dim](press {i} to remove)[/dim]")
        if not self.server.seats:
            lines.append("  [dim]nobody else yet - share the code above[/dim]")
        settings = load_settings()
        size = int(settings.get("table_size", 6))
        bots = max(size - 1 - len(self.server.seats), 1 if not self.server.seats else 0)
        lines.append(
            f"\n[dim]Table for {size}: {bots} bot{'s' if bots != 1 else ''} "
            f"({settings.get('difficulty', 'medium')}) fill the empty seats. "
            f"{int(settings.get('stack', 1500)):,} chips each. Change it in the menu.[/dim]"
        )
        self.query_one("#lobby-players", Static).update("\n".join(lines))

    @on(Input.Changed, "#lobby-name")
    def _name_changed(self, event: Input.Changed) -> None:
        self.server.host_name = event.value.strip()[:16] or "Host"
        self._render_players()

    @on(Input.Submitted, "#lobby-name")
    def _name_submitted(self) -> None:
        self.action_start()

    def on_key(self, event) -> None:
        if self.query_one("#lobby-name", Input).has_focus:
            return
        if event.key == "c":
            self.run_worker(self._new_room(), exclusive=False)
        elif event.key == "d":
            self._show_direct = not self._show_direct
            self._render_direct()
        elif event.key == "enter":
            self.action_start()
        elif event.key in "12345":
            idx = int(event.key) - 1
            if idx < len(self.server.seats):
                seat = self.server.seats[idx]
                self.run_worker(self.server.kick(seat.uuid), exclusive=False)
                self.notify(f"{seat.name} removed.", timeout=4)
                self._render_players()

    def on_action_bar_invoked(self, event) -> None:
        if event.action == "start":
            self.action_start()
        elif event.action == "leave":
            self.action_leave()
        elif event.action == "newcode":
            self.run_worker(self._new_room(), exclusive=False)
        elif event.action == "direct":
            self._show_direct = not self._show_direct
            self._render_direct()

    def action_start(self) -> None:
        if self._started:
            return
        name = self.query_one("#lobby-name", Input).value.strip()[:16] or "Host"
        net.save_player_name(name)
        self.server.host_name = name
        self._started = True
        self.server.started = True
        remotes = [(seat.name, seat.color) for seat in self.server.seats]
        table = new_table(name, load_settings(), remotes, net.player_color(), seed=M.new_seed())
        uuids = {i + 1: seat.uuid for i, seat in enumerate(self.server.seats)}
        app = self.app
        app.pop_screen()
        app.push_screen(OnlineHostScreen(table, self.server, uuids))

    def action_leave(self) -> None:
        if not self._started:
            self.run_worker(self.server.stop(), exclusive=False)
        self.app.pop_screen()


class JoinLobbyScreen(Screen):
    """Join a friend's match by room code or address."""

    BINDINGS = [
        Binding("escape", "leave", "Back"),
        Binding("up", "app.focus_previous", show=False),
        Binding("down", "app.focus_next", show=False),
    ]

    def __init__(self, prefill: str = "", auto: bool = False) -> None:
        super().__init__()
        self._prefill = prefill
        self._auto = auto
        self._target = ""

    def compose(self) -> ComposeResult:
        yield Static(" Join online game", id="page-title")
        with Vertical(id="lobby-box"):
            yield Static(
                "[b]Room code[/b] [dim](6 letters, from the host)[/dim] or a "
                f"direct address [dim](ip:{net.DEFAULT_PORT})[/dim]:",
                classes="lobby-label",
                markup=True,
            )
            yield Input(placeholder="e.g. 8SLBGL", id="join-address")
            yield Static("Your name:", classes="lobby-label")
            yield Input(value=net.player_name() or "", placeholder="e.g. Raphael", id="join-name")
            yield Static("", id="join-status", markup=True)
        yield ActionBar([("enter connect", "connect"), ("esc back", "leave")], id="join-footer")

    def on_mount(self) -> None:
        self.client: Optional[net.GameClient] = None
        self._handed_over = False
        if self._prefill:
            self.query_one("#join-address", Input).value = self._prefill
        self.query_one("#join-address", Input).focus()
        if self._auto and self._prefill and (net.player_name() or ""):
            self.call_after_refresh(self.action_connect)

    @on(Input.Submitted)
    def _submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "join-address" and not self.query_one("#join-name", Input).value:
            self.query_one("#join-name", Input).focus()
        else:
            self.action_connect()

    def on_action_bar_invoked(self, event) -> None:
        if event.action == "connect":
            self.action_connect()
        elif event.action == "leave":
            self.action_leave()

    def action_connect(self) -> None:
        if self.client is not None:
            return
        name = self.query_one("#join-name", Input).value.strip()[:16]
        address = self.query_one("#join-address", Input).value.strip()
        # Safety: a room code typed into the name field is clearly the code.
        if not address and net.looks_like_code(name):
            name, address = "", name
            self.query_one("#join-address", Input).value = address
            self.query_one("#join-name", Input).value = ""
        if not name or not address:
            self.query_one("#join-status", Static).update(
                "[red]Fill in the code (or address) and a name first.[/red]"
            )
            return
        net.save_player_name(name)
        self._target = address
        self.client = net.GameClient(address, name, color=net.player_color())
        self.query_one("#join-status", Static).update("Connecting...")
        self.app.run_worker(self.client.run(), exclusive=False)
        self.run_worker(self._consume(), exclusive=False)

    async def _consume(self) -> None:
        status = self.query_one("#join-status", Static)
        while not self._handed_over:
            kind, payload = await self.client.events.get()
            if kind == "net":
                if payload == "up":
                    status.update("[green]Connected.[/green] Waiting for the host to start...")
                elif payload == "down":
                    status.update("[red]Connection lost, retrying...[/red]")
                elif str(payload).startswith("refused"):
                    reason = str(payload).split(":", 1)[1]
                    text = {
                        "full": "That table is full.",
                        "started": "That match has already started.",
                        "version": "Host runs a different app version; both should update.",
                    }.get(reason, f"Connection refused ({reason}).")
                    status.update(f"[red]{text}[/red]")
                    self.client = None
                    return
            elif kind == "msg":
                if payload.get("t") == "state" and payload.get("state"):
                    self._handed_over = True
                    # Remember the session so the menu offers 'Rejoin online game'.
                    settings = load_settings()
                    settings["last_online"] = {"target": self._target}
                    save_settings(settings)
                    app = self.app
                    app.pop_screen()
                    app.push_screen(OnlineClientScreen(self.client, payload["state"]))
                    return

    def action_leave(self) -> None:
        if self.client is not None and not self._handed_over:
            self.client.close()
        self.app.pop_screen()


class OnlineHostScreen(LocalGameScreen):
    """The host runs the real table; remote players act through the server."""

    online = True
    allow_skip = False

    BINDINGS = [
        Binding("b", "stand_in", show=False),
        Binding("s", "start_now", show=False),
    ]

    def __init__(
        self,
        table: Table,
        server: net.HostServer,
        uuids: dict,
        hold: bool = False,
        resumed: bool = False,
    ) -> None:
        super().__init__(table, resumed=False)
        self.server = server
        self._uuids: dict[int, str] = dict(uuids)  # seat index -> device id
        self._hold = hold          # wait for the expected players before dealing
        self._was_resumed = resumed
        self._takeover: set[int] = set()
        self._seen: set[int] = set()  # seats whose player has been here
        # Starts at the clock so the sequence keeps rising across a resume.
        self._seq = int(time.time() * 1000)
        server.view_for = self._view_for_device

    @property
    def room(self) -> str:
        return str(getattr(getattr(self.server, "relay", None), "room", "") or "")

    def status_extra(self) -> str:
        return f"room [b]{self.room}[/b]" if self.room else ""

    def on_mount(self) -> None:
        self.run_worker(self._consume(), exclusive=False)
        if self._was_resumed:
            self.log_write(
                f"[b]Match resumed.[/b] Players can rejoin with code [b]{self.room}[/b]."
            )
        else:
            self.log_write(
                "[b]You are hosting an online match.[/b] It runs as long as you "
                "keep this open."
            )
        super().on_mount()
        self._refresh_hold()

    # -- who is where --------------------------------------------------------

    def _seat(self, idx: int) -> Optional[net.Seat]:
        dev = self._uuids.get(idx)
        return self.server.seat_by_uuid(dev) if dev else None

    def _idx_of(self, dev: str) -> Optional[int]:
        return next((i for i, d in self._uuids.items() if d == dev), None)

    def _actor(self, idx: int) -> str:
        if self.table.players[idx].is_bot or idx in self._takeover:
            return "bot"
        if idx == 0:
            return "human"
        seat = self._seat(idx)
        return "remote" if seat is not None and seat.connected else "away"

    def _bot_level(self, idx: int) -> str:
        return self.table.players[idx].level or "hard"  # the stand-in plays well

    def _grace(self, idx: int) -> float:
        # Someone who was here gets time to come back; a seat nobody ever
        # took (the host started without them) is checked or folded at once.
        return OFFLINE_GRACE if idx in self._seen else 0.0

    def _held(self) -> bool:
        return self._hold

    def _missing(self) -> list[str]:
        return [
            self.table.players[i].name for i, dev in self._uuids.items()
            if dev.startswith("expect:")
        ]

    def _refresh_hold(self) -> None:
        if not self._hold:
            self._note = ""
        else:
            missing = self._missing()
            if not missing:
                self._hold = False
                self._note = ""
                self.kick()
            else:
                self._note = (
                    f"[b]Waiting for {', '.join(missing)}.[/b] [dim]Press s to start "
                    "without them; they can still join.[/dim]"
                )
        self.refresh_view()

    def action_start_now(self) -> None:
        if self._hold:
            self._hold = False
            self._note = ""
            self.log_write("[dim]Started. Players who are not here yet check or fold.[/dim]")
            self.refresh_view()
            self.kick()

    def action_stand_in(self) -> None:
        """Let a bot play for the remote player whose turn it is (or take it
        back)."""
        idx = self.table.to_act
        if idx is None or idx == 0 or self.table.players[idx].is_bot:
            return
        name = self.table.players[idx].name
        if idx in self._takeover:
            self._takeover.discard(idx)
            self.table.say(f"The bot stand-in for {name} is off.")
        else:
            self._takeover.add(idx)
            self.table.say(f"A bot plays for {name} until they are back.")
        self._sync()
        self.kick()

    # -- publishing ----------------------------------------------------------

    def _decorate(self, view: dict) -> dict:
        for idx in self._uuids:
            seat = self._seat(idx)
            if seat is not None and seat.color:
                self.table.players[idx].color = seat.color
                view["players"][idx]["color"] = seat.color
            if self._actor(idx) == "away" and not self.table.players[idx].out:
                view["players"][idx]["offline"] = True
        view["room"] = self.room
        view["seq"] = self._seq
        return view

    def my_view(self) -> dict:
        return self._decorate(self.table.view(0))

    def _view_for_device(self, dev: str) -> Optional[dict]:
        idx = self._idx_of(dev)
        return None if idx is None else self._decorate(self.table.view(idx))

    def _publish(self, lines: list) -> None:
        # A monotonic sequence so a client can drop a re-delivered view.
        self._seq += 1
        views = {dev: self._decorate(self.table.view(idx)) for idx, dev in self._uuids.items()}
        self.run_worker(self.server.send_views(views, lines), exclusive=False)

    def _persist(self) -> None:
        players = self.table.players
        save_online_snapshot(
            {
                "table": self.table.to_dict(),
                "uuids": ["host"] + [self._uuids.get(i, "") for i in range(1, len(players))],
                "online_host": {"room": self.room, "host_name": self.server.host_name},
                # For an outbound-only watcher (beheer's battle card): the
                # standings, never any cards. current_idx points past the
                # players on purpose: poker turns are too short to notify.
                "players": [{"name": p.name} for p in players],
                "names": [p.name for p in players],
                "totals": [p.chips for p in players],
                "current_idx": len(players),
                "round": self.table.hand_no,
                "game_no": 1,
                "n_games": 1,
                "finished": self.table.finished,
            }
        )

    # -- remote players ------------------------------------------------------

    async def _consume(self) -> None:
        # Runs until the screen unmounts (Textual cancels the worker).
        while True:
            event = await self.server.events.get()
            kind = event[0]
            if kind == "rebind":
                # A reserved seat got its real device when the player joined.
                idx = self._idx_of(event[1])
                if idx is not None:
                    self._uuids[idx] = event[2]
            elif kind == "join":
                idx = self._idx_of(event[1])
                if idx is not None:
                    self._seen.add(idx)
                    self._takeover.discard(idx)
                    self.table.say(f"{self.table.players[idx].name} joined.")
                    self._sync()
                    self._refresh_hold()
                    self.kick()
            elif kind == "leave":
                idx = self._idx_of(event[1])
                if idx is not None and not self.table.players[idx].out:
                    self.table.say(f"{self.table.players[idx].name} lost connection.")
                    self._sync()
                    self.kick()
            elif kind == "action":
                idx = self._idx_of(event[1])
                msg = event[2]
                if idx is None:
                    continue
                self._takeover.discard(idx)  # acting yourself ends the stand-in
                if self.table.act(idx, str(msg.get("kind", "")), msg.get("amount", 0)):
                    self._sync()
                    self.kick()

    def new_match(self) -> None:
        self.action_to_menu()

    def action_to_menu(self) -> None:
        self._persist()
        self.run_worker(self.server.stop(), exclusive=False)
        self.app.pop_screen()

    def action_quit_app(self) -> None:
        self._persist()
        self.run_worker(self.server.stop(), exclusive=False)
        self.app.exit()


class OnlineClientScreen(GameScreen):
    """A joined player: shows the view the host sends, sends actions back."""

    online = True

    def __init__(self, client: net.GameClient, state: dict) -> None:
        super().__init__()
        self.client = client
        self._first = state
        self._last_seq = -1
        self._down = False

    def status_extra(self) -> str:
        if self._down:
            return f"[{RED}]connection lost, retrying...[/]"
        room = self.view.get("room")
        return f"room [b]{room}[/b]" if room else ""

    def on_mount(self) -> None:
        super().on_mount()
        self.log_write("[b]You joined an online match.[/b]")
        self._take(self._first, [])
        self.run_worker(self._consume(), exclusive=False)

    def _take(self, state: dict, lines: list) -> None:
        seq = int(state.get("seq", 0))
        if state.get("match_id") == self.view.get("match_id") and seq < self._last_seq:
            return  # an older view delivered late
        fresh = seq > self._last_seq
        self._last_seq = seq
        self.apply_view(state, lines if fresh else [])

    async def _consume(self) -> None:
        while True:
            kind, payload = await self.client.events.get()
            if kind == "net":
                if payload == "up":
                    self._down = False
                elif payload == "down":
                    self._down = True
                elif str(payload).startswith("refused"):
                    self._down = True
                    self.log_write(f"[{RED}]The host closed your seat.[/]")
                self.refresh_view()
            elif kind == "msg" and payload.get("t") == "state" and payload.get("state"):
                self._take(payload["state"], list(payload.get("events") or []))

    def submit(self, kind: str, amount: int = 0) -> None:
        self.run_worker(
            self.client.send_action({"kind": kind, "amount": int(amount)}), exclusive=False
        )

    def new_match(self) -> None:
        self.action_to_menu()

    def action_to_menu(self) -> None:
        self.client.close()
        self.app.pop_screen()

    def action_quit_app(self) -> None:
        self.client.close()
        self.app.exit()
