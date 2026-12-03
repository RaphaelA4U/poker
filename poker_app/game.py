"""The rules engine: a No-Limit Texas Hold'em sit-and-go at one table.

Everyone starts with the same stack, the blinds go up every few hands and
the last player with chips wins. The engine is synchronous and has no UI:

- `act(idx, kind, amount)` applies a player's action.
- When a betting round, a hand or the match needs to move on, `pending`
  says so and `proceed()` does the next step. The UI calls it after a pause,
  so cards appear one street at a time.
- `view(viewer)` is everything one player may see. Hole cards of others are
  only in it once they are shown. The host sends each player their own view
  and never the deck.
"""

from __future__ import annotations

import random
import uuid
from dataclasses import asdict, dataclass, field
from typing import Any, Optional

from .cards import HIDDEN, evaluate, hand_name, new_deck

BLIND_LEVELS = [
    (10, 20), (15, 30), (25, 50), (50, 100), (75, 150), (100, 200), (150, 300),
    (200, 400), (300, 600), (400, 800), (500, 1000), (750, 1500), (1000, 2000),
]
STREETS = ["preflop", "flop", "turn", "river"]
MAX_PLAYERS = 6


def ordinal(n: int) -> str:
    if 10 <= n % 100 <= 20:
        return f"{n}th"
    return f"{n}{ {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th') }"


def chips_text(n: int) -> str:
    return f"{n:,}"


@dataclass
class Player:
    name: str
    chips: int
    is_bot: bool = False
    level: Optional[str] = None  # bot difficulty
    color: str = ""
    cards: list = field(default_factory=list)
    bet: int = 0      # chips in front of the player this betting round
    total: int = 0    # chips put in during this hand
    folded: bool = False
    all_in: bool = False
    out: bool = False  # busted
    place: Optional[int] = None
    last: str = ""    # last action, for the table
    won: int = 0      # chips won in the hand that just ended


class Table:
    def __init__(
        self,
        players: list[Player],
        hands_per_level: int = 8,
        seed: Optional[int] = None,
        levels: Optional[list] = None,
    ) -> None:
        if not 2 <= len(players) <= MAX_PLAYERS:
            raise ValueError(f"a table seats 2 to {MAX_PLAYERS} players")
        self.players = players
        self.hands_per_level = max(1, int(hands_per_level))
        self.levels = [tuple(lv) for lv in (levels or BLIND_LEVELS)]
        # A seed makes the whole match reproducible: the deck and the button
        # come from `rng`, every bot decision from `bot_rng`. Same seed, same
        # settings and the same actions of the person = the same match, which
        # is what the history, the review and `poker --verify` rely on.
        self.seed = seed
        self.rng: Any = random.Random(seed) if seed is not None else random.SystemRandom()
        self.bot_rng = random.Random(seed * 7919 + 17) if seed is not None else random.Random()
        self.log: list[str] = []   # the person's actions in seat 0: "@12.3 raise 240"
        self.elapsed = 0.0         # seconds of play, idle stretches capped
        self.match_id = uuid.uuid4().hex[:12]
        self.button = -1
        self.sb_idx = -1
        self.bb_idx = -1
        self.hand_no = 0
        self.level = 0
        self.street = "idle"
        self.board: list[str] = []
        self.deck: list[str] = []
        self.current_bet = 0
        self.min_raise = self.levels[0][1]
        self.to_act: Optional[int] = None
        self.acted: set[int] = set()
        self.capped: set[int] = set()  # may call or fold, not raise again
        self.pending: Optional[str] = "next"  # "street" | "showdown" | "next"
        self.reveal = False
        self.results: list[dict] = []
        self.finished = False
        self.events: list[str] = []
        self.biggest_pot: dict[int, int] = {}
        self._start_chips = [p.chips for p in players]

    # -- small helpers -----------------------------------------------------

    @property
    def blinds(self) -> tuple[int, int]:
        return self.levels[self.level]

    @property
    def pot(self) -> int:
        return sum(p.total for p in self.players)

    def say(self, text: str) -> None:
        self.events.append(text)

    def drain_events(self) -> list[str]:
        out, self.events = self.events, []
        return out

    def _in_hand(self) -> list[int]:
        return [i for i, p in enumerate(self.players) if p.cards and not p.folded]

    def _next_alive(self, idx: int) -> int:
        n = len(self.players)
        for k in range(1, n + 1):
            i = (idx + k) % n
            if not self.players[i].out:
                return i
        return idx

    def alive(self) -> list[int]:
        return [i for i, p in enumerate(self.players) if not p.out]

    # -- a new hand --------------------------------------------------------

    def start_hand(self) -> None:
        alive = self.alive()
        self.hand_no += 1
        level = min((self.hand_no - 1) // self.hands_per_level, len(self.levels) - 1)
        if level != self.level and self.hand_no > 1:
            self.say(f"Blinds go up to {self.levels[level][0]}/{self.levels[level][1]}.")
        self.level = level
        sb_amount, bb_amount = self.blinds
        if self.button < 0:
            self.button = self.rng.choice(alive)
        else:
            self.button = self._next_alive(self.button)
        for p in self.players:
            p.cards, p.bet, p.total, p.won = [], 0, 0, 0
            p.folded, p.all_in, p.last = False, False, ""
        self._start_chips = [p.chips for p in self.players]
        self.deck = new_deck()
        self.rng.shuffle(self.deck)
        # Heads-up the button posts the small blind and acts first preflop.
        self.sb_idx = self.button if len(alive) == 2 else self._next_alive(self.button)
        self.bb_idx = self._next_alive(self.sb_idx)
        order = [self.sb_idx]
        while len(order) < len(alive):
            order.append(self._next_alive(order[-1]))
        for _ in range(2):
            for i in order:
                self.players[i].cards.append(self.deck.pop())
        self.board = []
        self.street = "preflop"
        self.results = []
        self.reveal = False
        self.acted, self.capped = set(), set()
        self.pending = None
        self.say(f"Hand {self.hand_no}. Blinds {sb_amount}/{bb_amount}.")
        self._post(self.sb_idx, sb_amount, "small blind")
        self._post(self.bb_idx, bb_amount, "big blind")
        self.current_bet = bb_amount
        self.min_raise = bb_amount
        self._advance(self.bb_idx)

    def _post(self, idx: int, amount: int, label: str) -> None:
        p = self.players[idx]
        pay = min(amount, p.chips)
        p.chips -= pay
        p.bet += pay
        p.total += pay
        p.all_in = p.chips == 0
        p.last = f"{label} {pay}"

    # -- actions -----------------------------------------------------------

    def legal(self, idx: int) -> dict:
        """What the player may do now: the amount to call and the raise range
        (as a total bet for this round; 0 when raising is not allowed)."""
        p = self.players[idx]
        to_call = min(max(0, self.current_bet - p.bet), p.chips)
        others = any(
            i != idx and not self.players[i].all_in for i in self._in_hand()
        )
        can_raise = idx not in self.capped and p.chips > self.current_bet - p.bet and others
        max_to = p.bet + p.chips
        return {
            "to_call": to_call,
            "min_raise_to": min(self.current_bet + self.min_raise, max_to) if can_raise else 0,
            "max_raise_to": max_to if can_raise else 0,
            "current_bet": self.current_bet,
            "pot": self.pot,
            "big_blind": self.blinds[1],
        }

    def act(self, idx: int, kind: str, amount: int = 0) -> bool:
        """Apply an action. Returns False when it is not this player's turn or
        the action is not allowed; nothing changes then."""
        if self.finished or self.pending or idx != self.to_act:
            return False
        p = self.players[idx]
        legal = self.legal(idx)
        to_call = legal["to_call"]
        if kind == "allin":
            kind, amount = ("raise", legal["max_raise_to"]) if legal["max_raise_to"] else ("call", 0)
        if kind == "fold" and to_call == 0:
            kind = "check"  # folding for free is never what anyone means
        if kind == "call" and to_call == 0:
            kind = "check"
        if kind == "check":
            if to_call > 0:
                return False
            p.last = "check"
            self.say(f"{p.name} checks.")
        elif kind == "fold":
            p.folded = True
            p.last = "fold"
            self.say(f"{p.name} folds.")
        elif kind == "call":
            p.chips -= to_call
            p.bet += to_call
            p.total += to_call
            p.all_in = p.chips == 0
            p.last = f"all-in {p.bet}" if p.all_in else f"call {to_call}"
            self.say(
                f"{p.name} calls {to_call}" + (" and is all-in." if p.all_in else ".")
            )
        elif kind == "raise":
            if not legal["min_raise_to"]:
                return False
            try:
                amount = int(amount)
            except (TypeError, ValueError):
                return False
            amount = max(legal["min_raise_to"], min(amount, legal["max_raise_to"]))
            opening = self.current_bet == 0
            size = amount - self.current_bet
            pay = amount - p.bet
            p.chips -= pay
            p.bet = amount
            p.total += pay
            p.all_in = p.chips == 0
            if size >= self.min_raise:
                self.min_raise = size
                self.capped = set()
            else:
                # An all-in for less than a full raise does not reopen the
                # betting for those who already acted: they may call or fold.
                self.capped |= self.acted
            self.acted = set()
            self.current_bet = amount
            if p.all_in:
                p.last = f"all-in {amount}"
                self.say(f"{p.name} goes all-in for {amount}.")
            elif opening:
                p.last = f"bet {amount}"
                self.say(f"{p.name} bets {amount}.")
            else:
                p.last = f"raise to {amount}"
                self.say(f"{p.name} raises to {amount}.")
        else:
            return False
        self.acted.add(idx)
        self._advance(idx)
        return True

    def _advance(self, after: int) -> None:
        """Find who acts next, or close the betting round."""
        live = self._in_hand()
        if len(live) == 1:
            self._refund_uncalled()
            self._award_uncontested(live[0])
            return
        can = [i for i in live if not self.players[i].all_in]
        pend = [
            i for i in can
            if self.players[i].bet < self.current_bet
            or (i not in self.acted and len(can) > 1)
        ]
        if pend:
            n = len(self.players)
            for k in range(1, n + 1):
                i = (after + k) % n
                if i in pend:
                    self.to_act = i
                    return
        self._refund_uncalled()
        self.to_act = None
        if len(can) <= 1:
            self.reveal = True  # nobody left to bet: cards on the table
        self.pending = "showdown" if self.street == "river" else "street"

    def _refund_uncalled(self) -> None:
        """Give back the part of the highest bet that nobody matched."""
        bets = sorted(((p.bet, i) for i, p in enumerate(self.players) if p.bet > 0), reverse=True)
        if not bets:
            return
        top, idx = bets[0]
        second = bets[1][0] if len(bets) > 1 else 0
        extra = top - second
        if extra <= 0:
            return
        p = self.players[idx]
        p.bet -= extra
        p.total -= extra
        p.chips += extra
        p.all_in = False
        self.current_bet = second

    # -- moving on ---------------------------------------------------------

    def proceed(self) -> None:
        """Do the pending step: deal the next street, show down, or start the
        next hand."""
        if self.finished:
            return
        if self.pending == "street":
            for p in self.players:
                p.bet = 0
                if not p.folded and not p.all_in:
                    p.last = ""
            self.current_bet = 0
            self.min_raise = self.blinds[1]
            self.acted, self.capped = set(), set()
            self.pending = None
            if self.street == "preflop":
                self.board += [self.deck.pop() for _ in range(3)]
                self.street = "flop"
            elif self.street == "flop":
                self.board.append(self.deck.pop())
                self.street = "turn"
            else:
                self.board.append(self.deck.pop())
                self.street = "river"
            self.say(f"{self.street.capitalize()}: {' '.join(self.board)}")
            self._advance(self.button)
        elif self.pending == "showdown":
            self._showdown()
        elif self.pending == "next":
            self._close_hand()
            if not self.finished:
                self.start_hand()

    def pots(self) -> list[dict]:
        """Main pot and side pots, each with the players who can win it."""
        live = self._in_hand()
        totals = [p.total for p in self.players]
        levels = sorted({totals[i] for i in live})
        out: list[dict] = []
        prev = 0
        for lv in levels:
            amount = sum(min(t, lv) - min(t, prev) for t in totals)
            eligible = [i for i in live if totals[i] >= lv]
            if amount > 0:
                if out and out[-1]["eligible"] == eligible:
                    out[-1]["amount"] += amount
                else:
                    out.append({"amount": amount, "eligible": eligible})
            prev = lv
        extra = sum(max(0, t - prev) for t in totals)
        if extra and out:
            out[-1]["amount"] += extra
        return out

    def _note_win(self, idx: int, amount: int) -> None:
        self.biggest_pot[idx] = max(self.biggest_pot.get(idx, 0), amount)

    def _award_uncontested(self, winner: int) -> None:
        amount = self.pot
        p = self.players[winner]
        p.chips += amount
        p.won = amount
        self._note_win(winner, amount)
        self.results = [{"amount": amount, "winners": [winner], "hand": ""}]
        self.say(f"{p.name} wins {chips_text(amount)}.")
        for q in self.players:
            q.bet, q.total = 0, 0
        self.current_bet = 0
        self.to_act = None
        self.pending = "next"

    def _showdown(self) -> None:
        self.reveal = True
        live = self._in_hand()
        scores = {i: evaluate(self.players[i].cards + self.board) for i in live}
        n = len(self.players)
        for i in live:
            p = self.players[i]
            self.say(f"{p.name} shows {' '.join(p.cards)}: {hand_name(scores[i])}.")
        self.results = []
        pots = self.pots()
        for k, pot in enumerate(pots):
            best = max(scores[i] for i in pot["eligible"])
            winners = [i for i in pot["eligible"] if scores[i] == best]
            # Odd chips go to the first winners left of the button.
            winners.sort(key=lambda i: (i - self.button - 1) % n)
            share, odd = divmod(pot["amount"], len(winners))
            for k, i in enumerate(winners):
                gain = share + (1 if k < odd else 0)
                self.players[i].chips += gain
                self.players[i].won += gain
                self._note_win(i, gain)
            self.results.append(
                {"amount": pot["amount"], "winners": winners, "hand": hand_name(best)}
            )
            names = " and ".join(self.players[i].name for i in winners)
            verb = "split" if len(winners) > 1 else "wins"
            what = chips_text(pot["amount"])
            if len(pots) > 1:
                what = ("the main pot of " if k == 0 else "a side pot of ") + what
            self.say(f"{names} {verb} {what} with {hand_name(best)}.")
        for p in self.players:
            p.bet, p.total = 0, 0
        self.current_bet = 0
        self.to_act = None
        self.pending = "next"

    def _close_hand(self) -> None:
        """Seat out whoever went broke and see whether the match is over."""
        before = self.alive()
        busted = [i for i in before if self.players[i].chips == 0]
        if busted:
            remaining = len(before) - len(busted)
            # Out in the same hand: the bigger starting stack places higher.
            busted.sort(key=lambda i: self._start_chips[i], reverse=True)
            for k, i in enumerate(busted):
                p = self.players[i]
                p.out = True
                p.place = remaining + 1 + k
                p.cards = []
                self.say(f"{p.name} is out in {ordinal(p.place)} place.")
        alive = self.alive()
        has_humans = any(not p.is_bot for p in self.players)
        humans_left = any(not self.players[i].is_bot for i in alive)
        if len(alive) <= 1 or (has_humans and not humans_left):
            # Bots do not play on among themselves: rank them by chips.
            alive.sort(key=lambda i: self.players[i].chips, reverse=True)
            for k, i in enumerate(alive):
                self.players[i].place = k + 1
            self.finished = True
            self.pending = None
            self.to_act = None
            self.street = "idle"
            if alive:
                self.say(f"{self.players[alive[0]].name} wins the match!")

    # -- what a player sees ------------------------------------------------

    def view(self, viewer: Optional[int] = None) -> dict:
        players = []
        for i, p in enumerate(self.players):
            if not p.cards:
                cards: list[str] = []
            elif i == viewer or (self.reveal and not p.folded):
                cards = list(p.cards)
            elif p.folded:
                cards = []
            else:
                cards = [HIDDEN, HIDDEN]
            players.append(
                {
                    "name": p.name, "chips": p.chips, "bet": p.bet, "is_bot": p.is_bot,
                    "level": p.level, "color": p.color, "cards": cards,
                    "folded": p.folded, "all_in": p.all_in, "out": p.out,
                    "place": p.place, "last": p.last, "won": p.won,
                }
            )
        next_up = self.hands_per_level - ((self.hand_no - 1) % self.hands_per_level)
        return {
            "match_id": self.match_id,
            "you": viewer,
            "hand_no": self.hand_no,
            "street": self.street,
            "board": list(self.board),
            "pot": self.pot,
            "blinds": list(self.blinds),
            "level": self.level + 1,
            "level_up_in": next_up if self.level < len(self.levels) - 1 else 0,
            "button": self.button,
            "sb": self.sb_idx,
            "bb": self.bb_idx,
            "to_act": self.to_act,
            "pending": self.pending,
            "results": [dict(r) for r in self.results],
            "finished": self.finished,
            "players": players,
            "legal": self.legal(viewer) if viewer is not None and viewer == self.to_act else None,
            "biggest_pot": self.biggest_pot.get(viewer, 0) if viewer is not None else 0,
        }

    # -- saving ------------------------------------------------------------

    def to_dict(self) -> dict:
        """The whole table, deck and all hole cards included. Only for the
        save file of the device that runs the game; never sent to players."""
        return {
            "players": [asdict(p) for p in self.players],
            "hands_per_level": self.hands_per_level,
            "levels": [list(lv) for lv in self.levels],
            "match_id": self.match_id,
            "button": self.button, "sb_idx": self.sb_idx, "bb_idx": self.bb_idx,
            "hand_no": self.hand_no, "level": self.level, "street": self.street,
            "board": list(self.board), "deck": list(self.deck),
            "current_bet": self.current_bet, "min_raise": self.min_raise,
            "to_act": self.to_act, "acted": sorted(self.acted), "capped": sorted(self.capped),
            "pending": self.pending, "reveal": self.reveal,
            "results": [dict(r) for r in self.results], "finished": self.finished,
            "biggest_pot": {str(k): v for k, v in self.biggest_pot.items()},
            "start_chips": list(self._start_chips),
            "seed": self.seed,
            "rng": _rng_state(self.rng),
            "bot_rng": _rng_state(self.bot_rng),
            "log": list(self.log),
            "elapsed": round(self.elapsed, 1),
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Table":
        players = [Player(**p) for p in data["players"]]
        table = cls(players, hands_per_level=data.get("hands_per_level", 8), levels=data.get("levels"),
                    seed=data.get("seed"))
        _set_rng_state(table.rng, data.get("rng"))
        _set_rng_state(table.bot_rng, data.get("bot_rng"))
        table.log = [str(x) for x in data.get("log") or []]
        table.elapsed = float(data.get("elapsed") or 0)
        table.match_id = data.get("match_id", table.match_id)
        for key in ("button", "sb_idx", "bb_idx", "hand_no", "level", "street", "current_bet",
                    "min_raise", "to_act", "pending", "reveal", "finished"):
            setattr(table, key, data[key])
        table.board = list(data.get("board", []))
        table.deck = list(data.get("deck", []))
        table.acted = set(data.get("acted", []))
        table.capped = set(data.get("capped", []))
        table.results = [dict(r) for r in data.get("results", [])]
        table.biggest_pot = {int(k): int(v) for k, v in (data.get("biggest_pot") or {}).items()}
        table._start_chips = list(data.get("start_chips") or [p.chips for p in players])
        return table


def _rng_state(rng: Any) -> Optional[list]:
    """A Random's state as JSON (None for the OS generator, which has none)."""
    try:
        version, internal, gauss = rng.getstate()
    except (AttributeError, NotImplementedError):
        return None
    return [version, list(internal), gauss]


def _set_rng_state(rng: Any, state: Optional[list]) -> None:
    if not state or not hasattr(rng, "setstate"):
        return
    try:
        rng.setstate((state[0], tuple(state[1]), state[2]))
    except (NotImplementedError, TypeError, ValueError, IndexError):
        pass
