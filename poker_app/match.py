"""Building a table, the history record of a match, replaying it, the review
and `poker --verify`. No UI and no network here, so the verifier (which runs
in a sandbox without network) and the tests can use all of it.

The contract shared by all games (see `games/docs/ONLINE.md` in the games
repo): `--seed N` plus the setting flags start exactly that match, and every
match ever played is one line in `~/.config/poker/games.jsonl` with the seed,
every setting, the result and the log of the person's actions. Bots decide
with the table's own seeded generator, so the log is all a replay needs.
"""

from __future__ import annotations

import json
import random
import sys
from datetime import datetime
from typing import Any, Callable, Optional

from . import __version__
from .bots import LEVELS, bot_names, chen, equity
from .bots import play as bot_play
from .cards import describe
from .config import BLIND_SPEEDS
from .game import Player, Table, chips_text, ordinal

SEED_MAX = 999999

# Player colors, distinct from the UI palette (purple = you, cyan = a win,
# orange = a hint, red = hearts and all-in). The same pool as yahtzee.
PLAYER_COLOR_POOL = [
    "#ff6e9c", "#35c9b0", "#5fb0ff", "#a3e635",
    "#ff8fd2", "#f47983", "#84e8b0", "#62d3f5",
]

# The settings that change the match, as `poker --<flag> <value>`. Their ids
# are the keys in games.jsonl and in the `play` block of the games registry.
SETTINGS = {
    "seats": {"key": "table_size", "choices": ["2", "3", "4", "5", "6"], "default": "6"},
    "level": {"key": "difficulty", "choices": ["easy", "medium", "hard", "mixed"], "default": "medium"},
    "stack": {"key": "stack", "choices": ["1000", "1500", "3000"], "default": "1500"},
    "blinds": {"key": "blinds", "choices": ["fast", "normal", "slow"], "default": "normal"},
}


def new_seed() -> int:
    return random.randint(1, SEED_MAX)


def match_settings(settings: dict) -> dict:
    """The saved settings as the contract's setting ids and string values."""
    out = {}
    for sid, spec in SETTINGS.items():
        value = str(settings.get(spec["key"], spec["default"]))
        out[sid] = value if value in spec["choices"] else spec["default"]
    return out


def to_saved(ms: dict) -> dict:
    """Setting ids back to the keys in settings.json."""
    out: dict[str, Any] = {}
    for sid, spec in SETTINGS.items():
        value = str(ms.get(sid, spec["default"]))
        if value not in spec["choices"]:
            value = spec["default"]
        out[spec["key"]] = int(value) if sid in ("seats", "stack") else value
    return out


def new_table(
    host_name: str,
    settings: dict,
    remotes: Optional[list] = None,
    host_color: str = "",
    seed: Optional[int] = None,
) -> Table:
    """A fresh table: the host in seat 0, then the joined people, then bots
    until the table is full (always at least one opponent).

    With a seed the bots (names, levels) and every card follow from it. The
    names of the people play no part in that, so a replay under another name
    is the same match."""
    remotes = remotes or []
    stack = int(settings.get("stack", 1500))
    rng = random.Random(seed) if seed is not None else random.Random()
    players = [Player(host_name, stack, color=host_color)]
    pool = [c for c in PLAYER_COLOR_POOL if c != host_color]
    for name, color in remotes:
        players.append(Player(name, stack, color=color or pool[(len(players) - 1) % len(pool)]))
    size = max(2, min(6, int(settings.get("table_size", 6))))
    n_bots = max(size - len(players), 1 if len(players) < 2 else 0)
    difficulty = str(settings.get("difficulty", "medium"))
    names = bot_names(n_bots, rng=rng)
    taken = {p.name.lower() for p in players}
    spare = [n for n in bot_names(16, rng=random.Random(seed or 0)) if n.lower() not in taken]
    for name in names:
        if name.lower() in taken:   # a person who calls themselves Ace
            name = next(n for n in spare if n not in names)
            spare.remove(name)
        level = rng.choice(LEVELS) if difficulty not in LEVELS else difficulty
        color = pool[(len(players) - 1) % len(pool)]
        players.append(Player(name, stack, is_bot=True, level=level, color=color))
    hands = BLIND_SPEEDS.get(str(settings.get("blinds", "normal")), 8)
    return Table(players[:6], hands_per_level=hands, seed=seed)


# ---------------------------------------------------------------------------
# The record
# ---------------------------------------------------------------------------


def score_of(place: Optional[int], players: int, hands: int) -> int:
    """One number per match for the leaderboard: the place first, then for a
    win fewer hands and otherwise more hands survived."""
    if not place:
        return 0
    hands = max(0, min(int(hands), 999))
    return (players - place) * 1000 + (999 - hands if place == 1 else hands)


def log_entry(seconds: float, kind: str, amount: int = 0) -> str:
    entry = f"@{seconds:.1f} {kind}"
    return f"{entry} {int(amount)}" if kind == "raise" else entry


def parse_log(log: list) -> list[tuple[float, str, int]]:
    out = []
    for raw in log:
        parts = str(raw).split()
        if len(parts) < 2 or not parts[0].startswith("@"):
            raise ValueError(f"bad log entry: {raw!r}")
        t = float(parts[0][1:])
        kind = parts[1]
        if kind not in ("fold", "check", "call", "raise", "allin"):
            raise ValueError(f"unknown action: {kind}")
        amount = int(parts[2]) if kind == "raise" and len(parts) > 2 else 0
        out.append((t, kind, amount))
    return out


def make_record(table: Table, settings: dict, online: bool = False, abandoned: bool = False,
                hints: int = 0) -> dict:
    """The games.jsonl line for the match on this table (seat 0 = you)."""
    me = table.players[0]
    place = me.place if table.finished else None
    players = len(table.players)
    record: dict[str, Any] = {"game": "poker", "seed": table.seed}
    record.update(match_settings(settings))
    record.update({
        "won": bool(place == 1),
        "place": place,
        "players": players,
        "hands": table.hand_no,
        "score": score_of(place, players, table.hand_no),
        "time": int(round(table.elapsed)),
        "best_pot": table.biggest_pot.get(0, 0),
        "hints": hints,
        "online": online,
        "abandoned": abandoned,
        "match_id": table.match_id,
        "date": datetime.now().isoformat(timespec="seconds"),
        "version": __version__,
        "log": list(table.log),
    })
    return record


# ---------------------------------------------------------------------------
# Replaying a record
# ---------------------------------------------------------------------------


class ReplayError(Exception):
    pass


def table_for(record: dict, name: str = "You") -> Table:
    seed = record.get("seed")
    if not isinstance(seed, int) or isinstance(seed, bool) or not 1 <= seed <= SEED_MAX:
        raise ReplayError("no seed")
    ms = {}
    for sid, spec in SETTINGS.items():
        value = str(record.get(sid, spec["default"]))
        if value not in spec["choices"]:
            raise ReplayError(f"unknown {sid}: {value}")
        ms[sid] = value
    return new_table(name, to_saved(ms), seed=seed)


def replay(record: dict, on_decision: Optional[Callable] = None, name: str = "You") -> Table:
    """Play the match again from its seed, settings and log. `on_decision`
    is called before each of the person's actions with (table, t, kind,
    amount). Raises ReplayError when the record does not hold up."""
    if record.get("online"):
        raise ReplayError("an online match cannot be replayed")
    table = table_for(record, name)
    try:
        log = parse_log(record.get("log") or [])
    except ValueError as exc:
        raise ReplayError(str(exc)) from None
    i, last = 0, 0.0
    for _ in range(200000):
        if table.finished:
            break
        if table.pending:
            table.proceed()
            continue
        idx = table.to_act
        if idx is None:
            break
        p = table.players[idx]
        if p.is_bot:
            bot_play(table, idx, p.level or "medium")
            continue
        if i >= len(log):
            break   # an unfinished match: the log ends here
        t, kind, amount = log[i]
        i += 1
        if t < last:
            raise ReplayError("the clock goes backwards")
        last = t
        if on_decision:
            on_decision(table, t, kind, amount)
        if not table.act(0, kind, amount):
            raise ReplayError(f"illegal move: {kind} in hand {table.hand_no}")
    if i < len(log):
        raise ReplayError("moves after the end of the match")
    return table


def verify(text: str) -> dict:
    """`poker --verify`: one games.jsonl line in, one JSON answer out."""
    answer: dict[str, Any] = {"ok": False, "game": "poker", "seed": None, "settings": {},
                              "won": False, "time": None, "score": None, "moves": 0,
                              "version": __version__, "reason": ""}
    try:
        record = json.loads(text)
        if not isinstance(record, dict):
            raise ReplayError("not a record")
        answer["seed"] = record.get("seed")
        answer["settings"] = {sid: record.get(sid) for sid in SETTINGS}
        log = record.get("log") or []
        table = replay(record)
        moves = len(log)
        answer["moves"] = moves
        place = table.players[0].place if table.finished else None
        won = place == 1
        score = score_of(place, len(table.players), table.hand_no)
        time = int(round(parse_log(log)[-1][0])) if log else 0
        answer.update(won=won, time=time, score=score)
        if bool(record.get("won")) != won:
            raise ReplayError("the log does not end in the claimed result")
        if record.get("place") not in (None, place) and table.finished:
            raise ReplayError("the log does not end in the claimed place")
        if moves and time < 0.3 * moves:
            raise ReplayError("faster than the moves allow")
        answer["ok"] = True
    except (ReplayError, ValueError, TypeError, KeyError) as exc:
        answer["reason"] = str(exc) or exc.__class__.__name__
    return answer


def verify_main() -> int:
    answer = verify(sys.stdin.read())
    print(json.dumps(answer))
    return 0 if answer["ok"] else 1


# ---------------------------------------------------------------------------
# Hints and the review
# ---------------------------------------------------------------------------


def start_rating(hole: list) -> tuple[str, str]:
    """A starting hand in words, from the Chen formula (as the bots use it)."""
    score = chen(hole)
    if score >= 12:
        return "a premium starting hand", "raise"
    if score >= 9:
        return "a strong starting hand", "raise"
    if score >= 7:
        return "a playable hand", "call a normal raise, or raise when nobody did"
    if score >= 5:
        return "a marginal hand", "only play it cheap, or from late position"
    return "a weak hand", "fold unless you can check"


def advice(cards: list, board: list, n_opp: int, legal: dict, street: str,
           rng: Optional[random.Random] = None, iters: int = 400) -> dict:
    """What a coach would say now: the win chance against random hands, the
    price of a call and a suggestion. Works from what the player can see, so
    it serves a joined player too, and it has its own generator: asking for
    a hint never changes the match."""
    rng = rng or random.Random()
    n_opp = max(1, n_opp)
    to_call = legal["to_call"]
    pot = legal["pot"]
    need = to_call / (pot + to_call) if to_call else 0.0
    eq = equity(list(cards), list(board), n_opp, iters, rng)
    if street == "preflop":
        words, plan = start_rating(cards)
    else:
        words, plan = describe(cards, board), ""
    if street == "preflop":
        # Before the flop the price alone says little (everyone is behind a
        # random hand at a full table): rate the two cards instead.
        score = chen(cards)
        bb = legal.get("big_blind") or 1
        cheap = to_call <= bb
        if score >= 9 and legal["min_raise_to"]:
            verdict = "raise"
        elif to_call == 0:
            verdict = "check"
        elif score >= 7 and to_call <= 4 * bb or score >= 5 and cheap or score >= 12:
            verdict = "call"
        else:
            verdict = "fold"
    elif to_call == 0:
        verdict = "bet" if eq >= {1: 0.6, 2: 0.5}.get(n_opp, 0.42) else "check"
    elif eq >= need + 0.2 and legal["min_raise_to"]:
        verdict = "raise"
    elif eq >= need:
        verdict = "call"
    else:
        verdict = "fold"
    return {"equity": eq, "need": need, "to_call": to_call, "pot": pot, "opponents": n_opp,
            "words": words, "plan": plan, "verdict": verdict}


def table_advice(table: Table, idx: int = 0, rng: Optional[random.Random] = None,
                 iters: int = 400) -> dict:
    p = table.players[idx]
    return advice(p.cards, table.board, len(table._in_hand()) - 1, table.legal(idx),
                  table.street, rng, iters)


def hint_text(a: dict) -> str:
    opp = f"{a['opponents']} opponent{'s' if a['opponents'] != 1 else ''}"
    text = f"You have {a['words']}. Win chance about {a['equity']:.0%} against {opp}"
    if a["to_call"]:
        text += f"; calling {chips_text(a['to_call'])} needs {a['need']:.0%}"
    text += "."
    verdict = {
        "bet": "Bet for value.", "check": "Check and see a free card.",
        "raise": "Raise: you are well ahead of the price.", "call": "A call pays off.",
        "fold": "Fold: the call costs more than the hand is worth.",
    }[a["verdict"]]
    if a.get("plan") and a["verdict"] != "fold":
        verdict += f" ({a['plan']})"
    return f"{text} {verdict}"


_CARD = {"s": "♠", "h": "♥", "d": "♦", "c": "♣"}


def cards_text(cards: list) -> str:
    return " ".join(("10" if c[0] == "T" else c[0]) + _CARD[c[1]] for c in cards)


def review(record: dict, name: str = "You") -> list[str]:
    """The review of a match: every decision of yours with the win chance
    at that moment and the price, the hands where it went wrong, and tips.
    Returns lines with Rich markup (cyan = good, orange = a tip)."""
    decisions: list[dict] = []
    hands: dict[int, dict] = {}

    def note(table: Table, t: float, kind: str, amount: int) -> None:
        a = table_advice(table, 0, rng=random.Random(table.hand_no * 101 + len(table.board)), iters=300)
        me = table.players[0]
        info = hands.setdefault(table.hand_no, {"cards": list(me.cards), "start": me.chips + me.total})
        info["board"] = list(table.board)
        decisions.append(dict(a, hand=table.hand_no, street=table.street, kind=kind, amount=amount,
                              board=list(table.board), cards=list(me.cards)))

    try:
        table = replay(record, note, name=name)
    except ReplayError as exc:
        return [f"This match cannot be replayed: {exc}."]
    if not decisions:
        return ["You made no decisions in this match yet."]

    lines: list[str] = []
    mistakes: list[dict] = []
    good = 0
    for d in decisions:
        kind = d["kind"]
        if kind == "allin":
            kind = "raise"
        if kind in ("call", "fold") and not d["to_call"]:
            kind = "check"
        d["shown"] = kind
        verdict, eq, need = d["verdict"], d["equity"], d["need"]
        flag = ""
        if d["street"] == "preflop":
            if kind == "call" and verdict == "fold":
                flag = f"called {chips_text(d['to_call'])} with {d['words']}"
            elif kind == "fold" and verdict in ("raise", "call") and chen(d["cards"]) >= 9:
                flag = f"folded {d['words']}"
        elif kind == "fold" and d["to_call"] and eq >= need + 0.15:
            flag = f"folded with {eq:.0%} while {need:.0%} was enough"
        elif kind == "call" and d["to_call"] and eq < need - 0.12:
            flag = f"called with {eq:.0%} while it needed {need:.0%}"
        elif kind in ("check", "call") and not d["to_call"] and verdict == "bet" and eq >= 0.7:
            flag = f"checked with {eq:.0%}: a bet would have won more"
        elif kind == "raise" and eq < 0.25 and d["street"] != "preflop":
            flag = f"raised with {eq:.0%}: a bluff, fine now and then, costly as a habit"
        if flag:
            mistakes.append(dict(d, flag=flag))
        else:
            good += 1

    per_hand_result: dict[int, int] = {}
    # How many chips each hand cost or won: replay once more and look at the
    # chips before each hand starts.
    chips_at: dict[int, int] = {}

    def track(t: Table, *_):
        chips_at.setdefault(t.hand_no, t.players[0].chips + t.players[0].total)

    try:
        replay(record, track, name=name)
    except ReplayError:
        pass
    ordered = sorted(chips_at)
    for k, hand in enumerate(ordered):
        after = chips_at[ordered[k + 1]] if k + 1 < len(ordered) else table.players[0].chips
        per_hand_result[hand] = after - chips_at[hand]

    me = table.players[0]
    total = len(decisions)
    lines.append("[b]The match[/b]")
    if table.finished and me.place:
        lines.append(f"  You finished {ordinal(me.place)} of {len(table.players)} after "
                     f"{table.hand_no} hands.")
    else:
        lines.append(f"  Still going after {table.hand_no} hands.")
    lines.append(f"  {total} decisions, {good} of them sound, {len(mistakes)} worth a second look.")
    if per_hand_result:
        best = max(per_hand_result, key=per_hand_result.get)
        worst = min(per_hand_result, key=per_hand_result.get)
        if per_hand_result[best] > 0:
            lines.append(f"  [#4dd0e1]Best hand: hand {best}, +{chips_text(per_hand_result[best])}[/].")
        if per_hand_result[worst] < 0:
            lines.append(f"  Where it went wrong: hand {worst}, "
                         f"{chips_text(per_hand_result[worst])}.")

    if mistakes:
        lines += ["", "[b]Worth a second look[/b]"]
        for d in mistakes[:12]:
            board = f" on {cards_text(d['board'])}" if d["board"] else ""
            lines.append(f"  Hand {d['hand']}, {d['street']}: {cards_text(d['cards'])}{board}")
            lines.append(f"    [#ff9e3d]You {d['flag']}.[/]")
        if len(mistakes) > 12:
            lines.append(f"  ... and {len(mistakes) - 12} more.")

    lines += ["", "[b]Hand by hand[/b]"]
    by_hand: dict[int, list] = {}
    for d in decisions:
        by_hand.setdefault(d["hand"], []).append(d)
    for hand in sorted(by_hand):
        ds = by_hand[hand]
        result = per_hand_result.get(hand, 0)
        sign = f"[#4dd0e1]+{chips_text(result)}[/]" if result > 0 else (
            chips_text(result) if result < 0 else "even")
        lines.append(f"  Hand {hand}  {cards_text(ds[0]['cards'])}  {sign}")
        for d in ds:
            act = d["shown"] + (f" {chips_text(d['amount'])}" if d["shown"] == "raise" else "")
            price = f", {chips_text(d['to_call'])} to call" if d["to_call"] else ""
            lines.append(f"    {d['street']:<8} {act:<12} win chance {d['equity']:.0%}{price}")

    tips = []
    loose = sum(1 for m in mistakes if m["flag"].startswith("called") and m["street"] != "preflop")
    weak = sum(1 for m in mistakes if m["flag"].startswith("called") and m["street"] == "preflop")
    tight = sum(1 for m in mistakes if m["flag"].startswith("folded"))
    passive = sum(1 for m in mistakes if m["flag"].startswith("checked"))
    if loose >= 2:
        tips.append("You called too often without the odds. Compare your win chance with the "
                    "price (h shows both).")
    if tight >= 2:
        tips.append("You folded hands that were worth a call. When the price is low, a call pays.")
    if weak >= 2:
        tips.append("You played too many weak starting hands. Fold them before the flop; "
                    "h rates your two cards.")
    if passive >= 2:
        tips.append("With a strong hand, bet: checking lets the others see free cards.")
    if not tips:
        tips.append("Solid play. Short-stacked (under 10 big blinds) it is all-in or fold.")
    lines += ["", "[b]Tips[/b]"] + [f"  [#ff9e3d]{t}[/]" for t in tips]
    lines += ["", "[dim]Win chances are against random hands, as the bots see it; "
              "they do not peek at the real cards.[/dim]"]
    return lines
