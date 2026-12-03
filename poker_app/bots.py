"""The bots that fill the empty seats.

Three levels, all honest: a bot only knows its own two cards and the board.

- easy: plays far too many hands, calls too much and rarely raises.
- medium: plays decent starting hands and bets when it is ahead.
- hard: tighter before the flop, respects big bets, bluffs now and then and
  goes all-in or folds when its stack gets short.

Before the flop a hand is rated with the Chen formula; after the flop the
bot estimates its chance to win by dealing out random opponents many times.
"""

from __future__ import annotations

import random
from typing import Any, Optional

from .cards import FULL_DECK, RANK_VALUE, evaluate

LEVELS = ["easy", "medium", "hard"]
LEVEL_LABELS = {"easy": "Easy", "medium": "Medium", "hard": "Hard"}
LEVEL_INFO = {
    "easy": "Plays almost every hand and calls too much.",
    "medium": "Plays sensible hands and bets when ahead.",
    "hard": "Tight, aggressive, respects big bets and bluffs sometimes.",
    "mixed": "A different level at every seat.",
}

# No "Flop", "Turn" or "River" here: those are lines in the game log.
BOT_NAMES = [
    "Ace", "Bluff", "Chip", "Duke", "Lucky", "Maverick", "Kicker", "Muck",
    "Nuts", "Queenie", "Rake", "Stack", "Tilt", "Shark", "Jack", "Doyle",
]

_ITERS = {"easy": 60, "medium": 150, "hard": 300}


def bot_names(n: int, taken: Optional[set] = None, rng: Any = random) -> list[str]:
    pool = [name for name in BOT_NAMES if name not in (taken or set())]
    rng.shuffle(pool)
    return pool[:n]


def chen(hole: list[str]) -> float:
    """Chen formula: a quick strength score for two hole cards (AA = 20)."""
    a, b = sorted((RANK_VALUE[hole[0][0]], RANK_VALUE[hole[1][0]]), reverse=True)
    high = {14: 10.0, 13: 8.0, 12: 7.0, 11: 6.0}.get(a, a / 2)
    if a == b:
        return max(5.0, high * 2)
    score = high
    if hole[0][1] == hole[1][1]:
        score += 2
    gap = a - b - 1
    score -= {0: 0, 1: 1, 2: 2, 3: 4}.get(gap, 5)
    if gap <= 1 and a < 12:
        score += 1
    return score


def equity(hole: list[str], board: list[str], n_opp: int, iters: int, rng: Any = random) -> float:
    """Chance to win against `n_opp` random hands (ties count as a share)."""
    known = set(hole) | set(board)
    deck = [c for c in FULL_DECK if c not in known]
    need = 5 - len(board)
    total = 0.0
    for _ in range(iters):
        draw = rng.sample(deck, need + 2 * n_opp)
        full = board + draw[:need]
        mine = evaluate(hole + full)
        tied = 1
        lost = False
        for k in range(n_opp):
            theirs = evaluate(draw[need + 2 * k: need + 2 * k + 2] + full)
            if theirs > mine:
                lost = True
                break
            if theirs == mine:
                tied += 1
        if not lost:
            total += 1.0 / tied
    return total / iters


def _raise_or_call(legal: dict, target: int) -> tuple[str, int]:
    if not legal["min_raise_to"]:
        return ("call", 0)
    amount = max(legal["min_raise_to"], min(int(target), legal["max_raise_to"]))
    # Nearly the whole stack anyway: just push it in.
    if amount >= 0.7 * legal["max_raise_to"]:
        amount = legal["max_raise_to"]
    return ("raise", amount)


def _passive(legal: dict) -> tuple[str, int]:
    return ("check", 0) if legal["to_call"] == 0 else ("fold", 0)


def decide(table, idx: int, level: str = "medium", rng: Any = random) -> tuple[str, int]:
    """The bot's action for the player whose turn it is: (kind, amount)."""
    level = level if level in LEVELS else "medium"
    player = table.players[idx]
    legal = table.legal(idx)
    n_opp = max(1, len(table._in_hand()) - 1)
    if table.street == "preflop":
        return _preflop(table, player, legal, n_opp, level, rng)
    return _postflop(table, player, legal, n_opp, level, rng)


def _preflop(table, player, legal, n_opp, level, rng) -> tuple[str, int]:
    bb = legal["big_blind"]
    to_call = legal["to_call"]
    score = chen(player.cards)
    if level == "easy":
        score += rng.uniform(-3, 3)
    stack_bb = (player.chips + player.bet) / bb
    raised = legal["current_bet"] > bb
    if level == "hard" and stack_bb <= 10:
        # Short stack: all-in or fold, no small bets.
        need = 7 if n_opp <= 2 else 9
        if raised:
            need += 2
        if score >= need:
            return _raise_or_call(legal, legal["max_raise_to"])
        return _passive(legal)
    raise_at = {"easy": 11, "medium": 9, "hard": 8}[level]
    call_at = {"easy": 3, "medium": 6, "hard": 6}[level]
    if level == "hard" and n_opp <= 2:
        raise_at -= 1
        call_at -= 1
    if raised:
        cost_bb = to_call / bb
        if score >= 12 and level != "easy":
            return _raise_or_call(legal, legal["current_bet"] * 3)
        if score >= call_at + min(6.0, cost_bb / 2) and to_call <= player.chips * 0.4:
            return ("call", 0)
        if score >= 14:
            return ("call", 0)
        return _passive(legal)
    if score >= raise_at:
        limpers = max(0, round((legal["pot"] - bb * 1.5) / bb))
        return _raise_or_call(legal, int(bb * (3 + limpers)))
    if to_call == 0:
        return ("check", 0)
    if score >= call_at:
        return ("call", 0)
    return ("fold", 0)


def _postflop(table, player, legal, n_opp, level, rng) -> tuple[str, int]:
    to_call = legal["to_call"]
    pot = legal["pot"]
    eq = equity(player.cards, table.board, n_opp, _ITERS[level], rng)
    if level == "easy":
        eq += rng.uniform(-0.15, 0.15)
    value_at = {1: 0.62, 2: 0.5}.get(n_opp, 0.42)
    bluff = {"easy": 0.03, "medium": 0.07, "hard": 0.14}[level]
    if to_call == 0:
        if eq >= value_at:
            return _raise_or_call(legal, legal["current_bet"] + int(pot * rng.uniform(0.5, 0.8)))
        if rng.random() < bluff and n_opp <= 2:
            return _raise_or_call(legal, legal["current_bet"] + int(pot * 0.5))
        return ("check", 0)
    if level == "hard":
        # A big bet usually means a real hand: trust it a little.
        eq -= 0.1 * min(1.0, to_call / max(1, pot - to_call))
    odds = to_call / (pot + to_call)
    margin = {"easy": -0.06, "medium": 0.03, "hard": 0.05}[level]
    if eq >= value_at + 0.18 and level != "easy":
        return _raise_or_call(legal, legal["current_bet"] + int((pot + to_call) * rng.uniform(0.6, 1.0)))
    if eq >= odds + margin:
        return ("call", 0)
    if level == "hard" and rng.random() < bluff / 2 and to_call <= pot * 0.4:
        return _raise_or_call(legal, legal["current_bet"] + int((pot + to_call) * 0.75))
    return ("fold", 0)


def play(table, idx: int, level: str = "medium") -> None:
    """Let the bot in seat `idx` act, with the table's own bot generator so a
    seeded match plays out the same every time (the UI, the review and
    `poker --verify` all go through here)."""
    kind, amount = decide(table, idx, level, rng=table.bot_rng)
    if not table.act(idx, kind, amount):
        table.act(idx, "call") or table.act(idx, "fold")
