"""The poker table as a picture, in the style of the other terminal games:
ASCII lines in the terminal's own colors, nothing with a background.

The players sit around an oval table drawn in green lines, the board lies in
the middle as solitaire draws its cards, bets lie in front of the players as
chips, the dealer button moves round, and every stack is a little pile of
chips seen from the side with the stripes of a casino chip. Everything is drawn on a small canvas of cells and
turned into rich Text lines.
"""

from __future__ import annotations

import re
from typing import Callable, Optional

from rich.text import Text

from ..cards import HIDDEN

SUIT = {"s": "♠", "h": "♥", "d": "♦", "c": "♣"}

TABLE = "#3fa66b"       # the table's edge, the green of a poker table
QUIET = "#8a8a8a"       # empty places, a folded hand, the street
RED = "#ff5f5f"         # hearts and diamonds, as in the other games
BACK = "#5fb0ff"        # the pattern on a card's back
WIN = "#4dd0e1"         # cyan: a win, as in the other games

# Casino chips: (body, stripes on the edge). "" is the terminal's own color,
# so a white chip is white on a dark terminal and dark on a light one.
CHIPS = [
    ("#ff5f5f", ""),          # red
    ("#5fb0ff", ""),          # blue
    ("#a3e635", ""),          # green
    ("", "#5fb0ff"),          # white with blue stripes
]

class Canvas:
    """Cells of (char, fg, bg, bold); drawn on, then read out as Text."""

    def __init__(self, width: int, height: int) -> None:
        self.w, self.h = max(1, width), max(1, height)
        self.cells = [[(" ", "", "", False) for _ in range(self.w)] for _ in range(self.h)]

    def bg_at(self, x: int, y: int) -> str:
        if 0 <= y < self.h and 0 <= x < self.w:
            return self.cells[y][x][2]
        return ""

    def put(self, x: int, y: int, text: str, fg: str = "", bg: Optional[str] = None,
            bold: bool = False) -> None:
        """Write text; bg None keeps whatever background is there already."""
        if not 0 <= y < self.h:
            return
        for i, ch in enumerate(text):
            xx = x + i
            if 0 <= xx < self.w:
                keep = self.cells[y][xx][2] if bg is None else bg
                self.cells[y][xx] = (ch, fg, keep, bold)

    def fill(self, x: int, y: int, w: int, h: int, bg: str) -> None:
        for yy in range(y, y + h):
            self.put(x, yy, " " * w, "", bg)

    def put_text(self, x: int, y: int, line: Text) -> None:
        """Copy a styled Text line, keeping the canvas background under it."""
        pos = x
        for span_text, style in _spans(line):
            fg, bg, bold = _style_parts(style)
            self.put(pos, y, span_text, fg, bg, bold)
            pos += len(span_text)

    def lines(self) -> list[Text]:
        out = []
        for row in self.cells:
            line = Text(no_wrap=True)
            run, buf = None, ""
            for ch, fg, bg, bold in row:
                key = (fg, bg, bold)
                if key != run and buf:
                    line.append(buf, _style(*run))
                    buf = ""
                run = key
                buf += ch
            if buf:
                line.append(buf, _style(*run))
            # Drop the empty tail, but never a cell with a background (a
            # card's white, the felt): rstrip() would eat those spaces too.
            last = max((i for i, (ch, _, bg, _) in enumerate(row) if ch != " " or bg),
                       default=-1)
            line.truncate(last + 1)
            out.append(line)
        return out


def _style(fg: str, bg: str, bold: bool) -> str:
    parts = []
    if bold:
        parts.append("bold")
    if fg:
        parts.append(fg)
    if bg:
        parts.append(f"on {bg}")
    return " ".join(parts)


def _spans(line: Text):
    """(text, style string) pieces of a Text, in order."""
    plain = line.plain
    styles = [str(line.style or "")] * len(plain)
    for span in line.spans:
        for i in range(span.start, min(span.end, len(plain))):
            styles[i] = f"{styles[i]} {span.style}".strip()
    i = 0
    while i < len(plain):
        j = i
        while j < len(plain) and styles[j] == styles[i]:
            j += 1
        yield plain[i:j], styles[i]
        i = j


def _style_parts(style: str) -> tuple[str, Optional[str], bool]:
    fg, bg, bold = "", None, False
    words = style.split()
    k = 0
    while k < len(words):
        w = words[k]
        if w == "bold":
            bold = True
        elif w == "on" and k + 1 < len(words):
            bg = words[k + 1]
            k += 1
        elif w == "dim":
            fg = fg or "#8a8a8a"
        elif w.startswith("#") or w in ("white", "red", "cyan"):
            fg = w
        k += 1
    return fg, bg, bold


def _rank(card: str) -> str:
    return "10" if card[0] == "T" else card[0]


def _ink(card: str) -> str:
    return RED if card[1] in "hd" else ""


# -- cards -----------------------------------------------------------------------


def draw_big_card(cv: Canvas, x: int, y: int, card: Optional[str], dim: bool = False) -> None:
    """A card 7 wide and 5 high, drawn as solitaire draws its cards."""
    if card is None:   # an empty place on the board
        draw_big_card_outline(cv, x, y)
        return
    edge = QUIET if dim else ""
    cv.put(x, y, ".-----.", edge)
    cv.put(x, y + 4, "'-----'", edge)
    for r in range(1, 4):
        cv.put(x, y + r, "|", edge)
        cv.put(x + 6, y + r, "|", edge)
    if card == HIDDEN:
        for r in range(1, 4):
            cv.put(x + 1, y + r, "░░░░░", QUIET if dim else BACK)
        return
    ink = QUIET if dim else _ink(card)
    rank, suit = _rank(card), SUIT[card[1]]
    cv.put(x + 1, y + 1, f"{rank:<2}   ", ink, None, not dim)
    cv.put(x + 1, y + 2, f"  {suit}  ", ink, None, not dim)
    cv.put(x + 1, y + 3, f"   {rank:>2}", ink, None, not dim)


def draw_small_card(cv: Canvas, x: int, y: int, card: Optional[str], dim: bool = False) -> None:
    """A card 5 wide and 3 high: rank and suit on one line."""
    if card is None:
        cv.put(x, y, ".---.", QUIET)
        cv.put(x, y + 1, ":   :", QUIET)
        cv.put(x, y + 2, "'---'", QUIET)
        return
    edge = QUIET if dim else ""
    cv.put(x, y, ".---.", edge)
    cv.put(x, y + 2, "'---'", edge)
    cv.put(x, y + 1, "|", edge)
    cv.put(x + 4, y + 1, "|", edge)
    if card == HIDDEN:
        cv.put(x + 1, y + 1, "░░░", QUIET if dim else BACK)
        return
    cv.put(x + 1, y + 1, f"{_rank(card) + SUIT[card[1]]:<3}", QUIET if dim else _ink(card), None, not dim)


def card_lines(card: Optional[str], big: bool, dim: bool = False) -> list[Text]:
    """A card as Text lines, for layouts that are not the full table."""
    w, h = (7, 5) if big else (5, 3)
    cv = Canvas(w, h)
    (draw_big_card if big else draw_small_card)(cv, 0, 0, card, dim)
    lines = cv.lines()
    for line in lines:
        line.pad_right(w - line.cell_len)
    return lines


# -- chips -----------------------------------------------------------------------


def draw_stack(cv: Canvas, x: int, bottom: int, n: int, chip: int) -> None:
    """n chips seen from the side, the lowest on row `bottom`: every chip is a
    lower half block, so a thin gap shows between them, and the edge carries
    the stripes of a casino chip. Only the characters have a color."""
    body, stripe = CHIPS[chip % len(CHIPS)]
    for k in range(n):
        for i, fg in enumerate((body, stripe, body, stripe, body)):
            cv.put(x + i, bottom - k, "▄", fg)


def stack_lines(n: int, chip: int, height: int) -> list[Text]:
    """A stack bottom-aligned in `height` lines."""
    cv = Canvas(5, height)
    draw_stack(cv, 0, height - 1, min(n, height), chip)
    lines = cv.lines()
    for line in lines:
        line.pad_right(5 - line.cell_len)
    return lines


def chips_for(amount: int, unit: int, most: int) -> list[tuple[int, int]]:
    """Split an amount into a few stacks: (chips, chip color), big ones first."""
    if amount <= 0:
        return []
    units = max(1, round(amount / max(1, unit)))
    stacks, chip = [], 0
    for _ in range(3):
        if units <= 0:
            break
        take = min(most, units)
        stacks.append((take, chip))
        units -= take
        chip += 1
    return stacks


def bet_marker(amount: int, unit: int) -> list[tuple[str, str, str]]:
    """A bet in front of a player: a few chips seen from above, then the amount."""
    count = max(1, min(4, round(amount / max(1, unit))))
    out = [("●", CHIPS[k % len(CHIPS)][0], "") for k in range(count)]
    out.append((f" {amount:,}", "", ""))
    return out


# -- the table -------------------------------------------------------------------

SIDE_W = 26       # a seat beside the felt: two cards, a stack and its count
TOP_W = 26        # a seat above the felt
FELT_H = 13
POT_W = 15


def stadium_inset(r: int, h: int) -> int:
    steps = [5, 2, 1]
    k = min(r, h - 1 - r)
    return steps[k] if k < len(steps) else 0


def draw_felt(cv: Canvas, x: int, y: int, w: int, h: int) -> None:
    """The edge of an oval table in green lines; inside, the terminal shows."""
    g = TABLE
    cv.put(x + 5, y, "." + "-" * (w - 12) + ".", g)
    cv.put(x + 2, y + 1, ".-'", g)
    cv.put(x + w - 5, y + 1, "'-.", g)
    cv.put(x + 1, y + 2, "/", g)
    cv.put(x + w - 2, y + 2, "\\", g)
    for r in range(3, h - 3):
        cv.put(x, y + r, "|", g)
        cv.put(x + w - 1, y + r, "|", g)
    cv.put(x + 1, y + h - 3, "\\", g)
    cv.put(x + w - 2, y + h - 3, "/", g)
    cv.put(x + 2, y + h - 2, "'-.", g)
    cv.put(x + w - 5, y + h - 2, ".-'", g)
    cv.put(x + 5, y + h - 1, "'" + "-" * (w - 12) + "'", g)


def positions(n_opp: int) -> list[str]:
    """Where the opponents sit, clockwise from your left."""
    return {
        0: [],
        1: ["top1"],
        2: ["top0", "top2"],
        3: ["left", "top1", "right"],
        4: ["left", "top0", "top2", "right"],
        5: ["left", "top0", "top1", "top2", "right"],
    }.get(n_opp, ["left", "top0", "top1", "top2", "right"])


def arena_size(n_opp: int) -> tuple[int, int, int]:
    """(total width, felt width, height) of the table picture."""
    felt_w = 62
    sides = any(p in ("left", "right") for p in positions(n_opp))
    width = felt_w + (2 * (SIDE_W + 2) if sides else 0)
    return width, felt_w, 6 + FELT_H + 1 + 5


def render_arena(view: dict, width: int, seat_text: Callable, you_text: Callable,
                 results: list[Text]) -> Optional[list[Text]]:
    """The whole table, or None when the screen is too narrow for it.

    seat_text(idx) -> (lines, cards, stack): name/status Text lines plus what
    to draw; you_text() -> list of Text lines beside your own cards."""
    players = view["players"]
    n = len(players)
    me = view.get("you")
    order = [(me + 1 + k) % n for k in range(n - 1)] if me is not None else list(range(n))
    spots = positions(len(order))
    total, felt_w, height = arena_size(len(order))
    if width < total:
        return None
    cv = Canvas(width, height)
    x0 = (width - total) // 2
    sides = any(p in ("left", "right") for p in spots)
    fx = x0 + (SIDE_W + 2 if sides else 0)
    fy = 6
    draw_felt(cv, fx, fy, felt_w, FELT_H)

    alive = [p for p in players if not p.get("out")] or players
    total_chips = sum(p["chips"] + (p.get("bet") or 0) for p in players) + (view.get("pot") or 0)
    average = total_chips / max(1, len(alive))
    big_blind = (view.get("blinds") or [0, 0])[-1] or 1

    def stack_size(chips: int, most: int) -> int:
        if chips <= 0:
            return 0
        return max(1, min(most, round(chips / average * most / 2)))

    def draw_seat(idx: int, sx: int, sy: int, w: int) -> None:
        p = players[idx]
        head, status, color = seat_text(idx)
        cv.put_text(sx, sy, head)
        if p.get("out"):
            cv.put_text(sx + 2, sy + 2, status)
            return
        cx = sx + 2
        cards = p.get("cards") or []
        for k, card in enumerate(cards):
            draw_small_card(cv, cx + k * 6, sy + 1, card)
        stack_x = cx + (12 if cards else 0)
        n_chips = stack_size(p["chips"], 3)   # at most the height of a card
        draw_stack(cv, stack_x, sy + 3, n_chips, _chip_of(color))
        cv.put(stack_x + 6, sy + 3, f"{p['chips']:,}", "", None, True)
        cv.put_text(sx + 2, sy + 4, status)

    top_slots = [s for s in spots if s.startswith("top")]
    top_x = {
        "top0": x0 + total // 6 - TOP_W // 2 + (4 if sides else 0),
        "top1": x0 + total // 2 - TOP_W // 2,
        "top2": x0 + total - total // 6 - TOP_W // 2 - (4 if sides else 0),
    }
    if len(top_slots) == 2 and not sides:
        top_x["top0"] = x0 + total // 4 - TOP_W // 2
        top_x["top2"] = x0 + 3 * total // 4 - TOP_W // 2
    bet_spot: dict[int, tuple[int, int, str]] = {}
    for idx, spot in zip(order, spots):
        if spot.startswith("top"):
            sx = top_x[spot]
            draw_seat(idx, sx, 0, TOP_W)
            spot_x = min(max(sx + TOP_W // 2 - 4, fx + 5), fx + felt_w - 16)
            bet_spot[idx] = (spot_x, fy + 2, "left")
        elif spot == "left":
            draw_seat(idx, x0, fy + 3, SIDE_W)
            bet_spot[idx] = (fx + 4, fy + 6, "left")
        else:
            draw_seat(idx, fx + felt_w + 2, fy + 3, SIDE_W)
            bet_spot[idx] = (fx + felt_w - 4, fy + 6, "right")
    if me is not None:
        bet_spot[me] = (fx + felt_w // 2 - 3, fy + FELT_H - 3, "left")

    # The board, the pot and the results on the cloth.
    board = list(view.get("board") or [])
    board_w = 5 * 7 + 4
    bx = fx + (felt_w - board_w - POT_W - 2) // 2
    by = fy + 4
    for k in range(5):
        draw_big_card(cv, bx + k * 8, by, board[k] if k < len(board) else None)
    px = bx + board_w + 2
    pot = view.get("pot") or 0
    street = view.get("street", "idle")
    if pot:
        stacks = chips_for(pot, max(1.0, average / 5), 3)[:2]
        for k, (count, chip) in enumerate(stacks):
            draw_stack(cv, px + k * 6, by + 4, count, chip)
        cv.put(px, by, "POT", QUIET, None, True)
        cv.put(px + 4, by, f"{pot:,}", "", None, True)
    if street != "idle":
        cv.put(px, by + 1 if not pot else by + 1, street.capitalize(), QUIET)
    result_row = fy + FELT_H - 3
    if results:
        # On the cloth, under the board; "(2 pots)" is detail the log keeps.
        line = results[0].copy()
        plain = re.sub(r" \(\d+ pots\)", "", line.plain.strip())
        if len(plain) > felt_w - 8:      # "a full house, queens full of kings": the log has the rest
            plain = plain.split(", ")[0]
        line = Text(plain, line.style)
        line = _fit(line, felt_w - 8)
        cv.put_text(fx + (felt_w - line.cell_len) // 2, result_row, line)

    # Bets in front of the players, and the dealer button.
    button = view.get("button")
    for idx, (bx_, by_, side) in bet_spot.items():
        p = players[idx]
        marker = bet_marker(p["bet"], big_blind) if p.get("bet") else []
        text_w = sum(len(t) for t, _, _ in marker)
        x = bx_ if side == "left" else bx_ - text_w
        if results and by_ == result_row:
            continue   # the result line has that row
        for t, fg, bg in marker:
            cv.put(x, by_, t, fg, None, t.startswith(" "))
            x += len(t)
        if idx == button and street != "idle" or idx == button and results:
            dx = x + 1 if marker else (bx_ if side == "left" else bx_ - 3)
            cv.put(dx, by_, "(D)", "", None, True)

    # You, below the table.
    if me is not None:
        p = players[me]
        yy = fy + FELT_H + 1
        side = you_text()
        cards = p.get("cards") or []
        ux = fx + felt_w // 2 - 22
        if p.get("out"):
            for k in range(2):
                draw_big_card_outline(cv, ux + k * 8, yy)
        else:
            for k in range(2):
                card = cards[k] if k < len(cards) else None
                if card is None:
                    draw_big_card_outline(cv, ux + k * 8, yy)
                else:
                    draw_big_card(cv, ux + k * 8, yy, card, dim=bool(p.get("folded")))
            draw_stack(cv, ux + 17, yy + 4, stack_size(p["chips"], 4), _chip_of(side[1]))
        for r, line in enumerate(side[0][:5]):
            cv.put_text(ux + 24, yy + r, line)
    return cv.lines()


def draw_big_card_outline(cv: Canvas, x: int, y: int) -> None:
    """An empty place for a card, as solitaire draws its slots."""
    cv.put(x, y, ".-----.", QUIET)
    for r in range(1, 4):
        cv.put(x, y + r, ":     :", QUIET)
    cv.put(x, y + 4, "'-----'", QUIET)


def _fit(line: Text, width: int) -> Text:
    line = line.copy()
    line.truncate(width)
    return line


_PLAYER_CHIP: dict[str, int] = {}


def _chip_of(color: str) -> int:
    """Each player's own chip color, as close to their name color as we have."""
    if color in _PLAYER_CHIP:
        return _PLAYER_CHIP[color]
    try:
        r, g, b = (int(color.lstrip("#")[i:i + 2], 16) for i in (0, 2, 4))
    except ValueError:
        return len(CHIPS) - 1
    best, chip = None, 0
    for k, (body, _) in enumerate(CHIPS):
        if not body:
            continue
        br, bg_, bb = (int(body.lstrip("#")[i:i + 2], 16) for i in (0, 2, 4))
        d = (r - br) ** 2 + (g - bg_) ** 2 + (b - bb) ** 2
        if best is None or d < best:
            best, chip = d, k
    _PLAYER_CHIP[color] = chip
    return chip
