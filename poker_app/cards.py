"""Cards and the hand evaluator.

A card is a two-character string: rank + suit, e.g. "As", "Td", "7h".
`evaluate` scores the best five-card hand out of five to seven cards as a
tuple that compares correctly with <, == and >.
"""

from __future__ import annotations

RANKS = "23456789TJQKA"
SUITS = "shdc"
RANK_VALUE = {r: i + 2 for i, r in enumerate(RANKS)}
FULL_DECK = [r + s for r in RANKS for s in SUITS]
HIDDEN = "??"

CATEGORY_NAMES = [
    "high card",
    "pair",
    "two pair",
    "three of a kind",
    "straight",
    "flush",
    "full house",
    "four of a kind",
    "straight flush",
]

_RANK_WORD = {
    2: "two", 3: "three", 4: "four", 5: "five", 6: "six", 7: "seven", 8: "eight",
    9: "nine", 10: "ten", 11: "jack", 12: "queen", 13: "king", 14: "ace",
}
_RANK_PLURAL = {**_RANK_WORD, 6: "sixe"}


def new_deck() -> list[str]:
    return list(FULL_DECK)


def _plural(rank: int) -> str:
    return _RANK_PLURAL[rank] + "s"


def _straight_high(ranks) -> int:
    """Highest card of the best straight in these ranks, or 0."""
    mask = 0
    for r in ranks:
        mask |= 1 << r
    if mask & (1 << 14):
        mask |= 1 << 1  # the ace also plays low (wheel)
    for hi in range(14, 4, -1):
        want = 0x1F << (hi - 4)
        if mask & want == want:
            return hi
    return 0


def evaluate(cards: list[str]) -> tuple:
    """Score the best five-card hand in `cards` (five to seven cards)."""
    ranks = [RANK_VALUE[c[0]] for c in cards]
    by_suit: dict[str, list[int]] = {}
    for c in cards:
        by_suit.setdefault(c[1], []).append(RANK_VALUE[c[0]])
    flush = None
    for suited in by_suit.values():
        if len(suited) >= 5:
            flush = sorted(suited, reverse=True)
    if flush:
        hi = _straight_high(flush)
        if hi:
            return (8, hi)
    counts: dict[int, int] = {}
    for r in ranks:
        counts[r] = counts.get(r, 0) + 1
    top_rank, top_count = max(counts.items(), key=lambda kv: (kv[1], kv[0]))
    if top_count == 4:
        kicker = max((r for r in counts if r != top_rank), default=0)
        return (7, top_rank, kicker)
    if top_count == 3:
        pair = max((r for r, c in counts.items() if r != top_rank and c >= 2), default=0)
        if pair:
            return (6, top_rank, pair)
    if flush:
        return (5, *flush[:5])
    hi = _straight_high(ranks)
    if hi:
        return (4, hi)
    if top_count == 3:
        kickers = sorted((r for r in counts if r != top_rank), reverse=True)[:2]
        return (3, top_rank, *kickers)
    if top_count == 2:
        pairs = sorted((r for r, c in counts.items() if c == 2), reverse=True)
        if len(pairs) >= 2:
            high, low = pairs[:2]
            kicker = max((r for r in counts if r not in (high, low)), default=0)
            return (2, high, low, kicker)
        kickers = sorted((r for r in counts if r != top_rank), reverse=True)[:3]
        return (1, top_rank, *kickers)
    return (0, *sorted(ranks, reverse=True)[:5])


def hand_name(score: tuple) -> str:
    """A readable name for an `evaluate` score."""
    cat = score[0]
    if cat == 8:
        return "a royal flush" if score[1] == 14 else f"a straight flush, {_RANK_WORD[score[1]]} high"
    if cat == 7:
        return f"four of a kind, {_plural(score[1])}"
    if cat == 6:
        return f"a full house, {_plural(score[1])} full of {_plural(score[2])}"
    if cat == 5:
        return f"a flush, {_RANK_WORD[score[1]]} high"
    if cat == 4:
        return f"a straight, {_RANK_WORD[score[1]]} high"
    if cat == 3:
        return f"three of a kind, {_plural(score[1])}"
    if cat == 2:
        return f"two pair, {_plural(score[1])} and {_plural(score[2])}"
    if cat == 1:
        return f"a pair of {_plural(score[1])}"
    return f"{_RANK_WORD[score[1]]} high"


def describe(hole: list[str], board: list[str]) -> str:
    """What a player holds right now, in words."""
    if len(hole) != 2 or HIDDEN in hole:
        return ""
    if len(board) >= 3:
        return hand_name(evaluate(hole + board))
    a, b = sorted((RANK_VALUE[hole[0][0]], RANK_VALUE[hole[1][0]]), reverse=True)
    if a == b:
        return f"pocket {_plural(a)}"
    suited = "suited" if hole[0][1] == hole[1][1] else "offsuit"
    return f"{_RANK_WORD[a]}-{_RANK_WORD[b]} {suited}"
