"""The poker table as a picture: a green felt with a wooden rail, white
cards, striped casino chips and the players around the table.

Everything is drawn on a small canvas of cells (character, colors, bold) and
turned into rich Text lines, so the felt can sit under the cards and the
chips. Outside the felt nothing has a background: the terminal shows through.
"""

from __future__ import annotations

import re
from typing import Callable, Optional

from rich.text import Text

from ..cards import HIDDEN

SUIT = {"s": "♠", "h": "♥", "d": "♦", "c": "♣"}

FELT = "#1d6b42"        # the cloth
FELT_SPOT = "#258050"   # a printed place for a card on the cloth
FELT_INK = "#a9d8bc"    # quiet text on the cloth
RAIL = "#6b4226"        # the wooden edge
RAIL_EDGE = "#8a5a36"
CARD = "#f3efe6"        # a card's face
CARD_DIM = "#8f8c86"    # a folded card
INK = "#1c1c1c"         # black on a card
RED_INK = "#d0302f"     # red on a card
BACK = "#2f55b0"        # a card's back
BACK_PATTERN = "#6d8fe0"
WIN = "#4dd0e1"         # cyan: a win, as in the other games

# Casino chips: (body, stripes on the edge), in the house colors.
CHIPS = [
    ("#d63a3a", "#f3efe6"),   # red
    ("#3a7bd5", "#f3efe6"),   # blue
    ("#2a2a2a", "#f3efe6"),   # black
    ("#e9e6df", "#3a7bd5"),   # white with blue stripes
    ("#2fa36b", "#f3efe6"),   # green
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
    return RED_INK if card[1] in "hd" else INK


# -- cards -----------------------------------------------------------------------


def draw_big_card(cv: Canvas, x: int, y: int, card: Optional[str], dim: bool = False) -> None:
    """A card 7 wide and 5 high: half rows on top and bottom round it off."""
    if card is None:   # a printed place on the cloth
        cv.put(x, y, "▄" * 7, FELT_SPOT)
        cv.fill(x, y + 1, 7, 3, FELT_SPOT)
        cv.put(x, y + 4, "▀" * 7, FELT_SPOT)
        return
    face = CARD_DIM if dim else CARD
    cv.put(x, y, "▄" * 7, face)
    cv.put(x, y + 4, "▀" * 7, face)
    if card == HIDDEN:
        for r in range(1, 4):
            cv.put(x, y + r, " ", "", face)
            cv.put(x + 1, y + r, "░░░░░", BACK_PATTERN, BACK)
            cv.put(x + 6, y + r, " ", "", face)
        return
    ink = "#55524d" if dim else _ink(card)
    rank, suit = _rank(card), SUIT[card[1]]
    cv.put(x, y + 1, f" {rank:<2}    ", ink, face, True)
    cv.put(x, y + 2, f"   {suit}   ", ink, face, True)
    cv.put(x, y + 3, f"    {rank:>2} ", ink, face, True)


def draw_small_card(cv: Canvas, x: int, y: int, card: Optional[str], dim: bool = False) -> None:
    """A card 5 wide and 3 high: rank and suit on one white line."""
    if card is None:
        cv.put(x, y, "▄" * 5, FELT_SPOT)
        cv.put(x, y + 1, " " * 5, "", FELT_SPOT)
        cv.put(x, y + 2, "▀" * 5, FELT_SPOT)
        return
    face = CARD_DIM if dim else CARD
    cv.put(x, y, "▄" * 5, face)
    cv.put(x, y + 2, "▀" * 5, face)
    if card == HIDDEN:
        cv.put(x, y + 1, " ", "", face)
        cv.put(x + 1, y + 1, "░░░", BACK_PATTERN, BACK)
        cv.put(x + 4, y + 1, " ", "", face)
        return
    ink = "#55524d" if dim else _ink(card)
    cv.put(x, y + 1, f" {_rank(card) + SUIT[card[1]]:<4}", ink, face, True)


def card_lines(card: Optional[str], big: bool, dim: bool = False) -> list[Text]:
    """A card as Text lines, for layouts that are not on the felt."""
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
    lower half block, so the thin gap above it shows, and the edge carries
    the stripes of a casino chip."""
    body, stripe = CHIPS[chip % len(CHIPS)]
    for k in range(n):
        y = bottom - k
        for i, fg in enumerate((body, stripe, body, stripe, body)):
            cv.put(x + i, y, "▄", fg)


def stack_lines(n: int, chip: int, height: int) -> list[Text]:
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
    """A bet on the cloth: a few chips seen from above, then the amount."""
    count = max(1, min(4, round(amount / max(1, unit))))
    out = []
    for k in range(count):
        body, _ = CHIPS[k % len(CHIPS)]
        out.append(("●", body, FELT))
    out.append((f" {amount:,}", "#ffffff", FELT))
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
    """A rounded table: wooden rail around green cloth."""
    for r in range(h):
        ins = stadium_inset(r, h)
        left, right = x + ins, x + w - ins
        if r == 0:
            cv.put(left, y, "▄" * (right - left), RAIL_EDGE)
        elif r == h - 1:
            cv.put(left, y + r, "▀" * (right - left), RAIL_EDGE)
        else:
            cv.put(left, y + r, " " * (right - left), "", RAIL)
            rail = 2 if 1 < r < h - 2 else 1
            inner_l = left + rail
            inner_r = right - rail
            if r in (1, h - 2):
                ins2 = stadium_inset(r + (1 if r == 1 else -1), h)
                inner_l, inner_r = x + ins2 + 2, x + w - ins2 - 2
                cv.put(left, y + r, " " * (right - left), "", RAIL)
                cv.put(inner_l, y + r, "▄" * (inner_r - inner_l) if r == 1 else
                       "▀" * (inner_r - inner_l), FELT, RAIL)
                continue
            cv.put(inner_l, y + r, " " * (inner_r - inner_l), "", FELT)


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
        n_chips = stack_size(p["chips"], 3)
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
        cv.put(px, by, "POT", FELT_INK, None, True)
        cv.put(px + 4, by, f"{pot:,}", "#ffffff", None, True)
    if street != "idle":
        cv.put(px, by + 1 if not pot else by + 1, street.capitalize(), FELT_INK)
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
            cv.put(dx, by_, " D ", INK, CARD, True)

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
    cv.put(x, y, ".-----.", "#5a5a5a")
    for r in range(1, 4):
        cv.put(x, y + r, ":     :", "#5a5a5a")
    cv.put(x, y + 4, "'-----'", "#5a5a5a")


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
        return 3
    best, chip = None, 0
    for k, (body, _) in enumerate(CHIPS):
        br, bg_, bb = (int(body.lstrip("#")[i:i + 2], 16) for i in (0, 2, 4))
        d = (r - br) ** 2 + (g - bg_) ** 2 + (b - bb) ** 2
        if best is None or d < best:
            best, chip = d, k
    _PLAYER_CHIP[color] = chip
    return chip
