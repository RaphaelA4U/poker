import random

import pytest

from poker_app.bots import LEVELS, decide
from poker_app.game import Player, Table


def make(n=3, chips=1000, seed=1, **kw):
    players = [Player(f"P{i}", chips) for i in range(n)]
    table = Table(players, seed=seed, **kw)
    table.button = n - 1  # first hand: button moves to seat 0
    table.proceed()
    return table


def total(table):
    return sum(p.chips for p in table.players) + table.pot


def test_blinds_and_first_to_act():
    t = make(4)
    assert t.button == 0 and t.sb_idx == 1 and t.bb_idx == 2
    assert t.players[1].bet == 10 and t.players[2].bet == 20
    assert t.to_act == 3
    assert all(len(p.cards) == 2 for p in t.players)


def test_heads_up_button_is_small_blind_and_acts_first():
    t = make(2)
    assert t.sb_idx == t.button == 0 and t.bb_idx == 1
    assert t.to_act == 0
    assert t.act(0, "call")
    assert t.to_act == 1          # the big blind still has the option
    assert t.act(1, "check")
    assert t.pending == "street"
    t.proceed()
    assert t.street == "flop" and len(t.board) == 3
    assert t.to_act == 1          # after the flop the big blind acts first


def test_everyone_folds_big_blind_wins_the_blinds():
    t = make(3)
    assert t.to_act == 0
    t.act(0, "fold")
    t.act(1, "fold")
    assert t.pending == "next"
    assert t.players[2].chips == 1010
    assert t.results[0]["amount"] == 20
    assert total(t) == 3000


def test_wrong_turn_and_illegal_check_are_refused():
    t = make(3)
    assert not t.act(1, "call")
    assert not t.act(0, "check")
    assert t.to_act == 0


def test_min_raise_and_reraise():
    t = make(3)
    assert t.legal(0)["min_raise_to"] == 40
    t.act(0, "raise", 25)                 # too small: becomes the minimum
    assert t.players[0].bet == 40
    assert t.legal(1)["min_raise_to"] == 60
    t.act(1, "raise", 100)
    assert t.legal(2)["min_raise_to"] == 160


def test_short_all_in_does_not_reopen_the_betting():
    players = [Player("A", 1000), Player("B", 1000), Player("C", 130)]
    t = Table(players, seed=3)
    t.button = 2
    t.proceed()                            # button A, sb B, bb C
    assert t.to_act == 0
    t.act(0, "raise", 100)                 # full raise to 100
    t.act(1, "call")
    t.act(2, "allin")                      # 130: only 30 more, not a full raise
    assert t.to_act == 0
    assert t.legal(0)["min_raise_to"] == 0  # A may call or fold, not raise
    assert t.legal(0)["to_call"] == 30


def test_side_pots():
    players = [Player("A", 100), Player("B", 300), Player("C", 1000)]
    t = Table(players, seed=5)
    t.button = 2
    t.proceed()                            # button A, sb B, bb C; A acts first
    t.act(0, "allin")
    t.act(1, "allin")
    t.act(2, "call")
    assert t.reveal and t.pending == "street"
    pots = t.pots()
    assert pots == [
        {"amount": 300, "eligible": [0, 1, 2]},
        {"amount": 400, "eligible": [1, 2]},
    ]
    assert players[2].chips == 700         # nobody could call beyond 300
    while t.pending in ("street", "showdown"):
        t.proceed()
    assert sum(p.chips for p in players) == 1400
    assert sum(r["amount"] for r in t.results) == 700


def test_uncalled_bet_comes_back():
    t = make(2)
    t.act(0, "raise", 500)
    t.act(1, "fold")
    assert t.players[0].chips == 1020
    assert t.results[0]["amount"] == 40


def test_view_hides_other_hole_cards_and_the_deck():
    t = make(3)
    view = t.view(0)
    assert view["players"][0]["cards"] == t.players[0].cards
    assert view["players"][1]["cards"] == ["??", "??"]
    assert "deck" not in view
    text = repr(view)
    for other in (1, 2):
        for card in t.players[other].cards:
            assert card not in text
    assert t.view(1)["legal"] is None and view["legal"]["to_call"] == 20


def test_bust_order_and_winner():
    players = [Player("A", 50), Player("B", 80), Player("C", 1000)]
    t = Table(players, seed=11)
    t.button = 2
    t.proceed()
    t.act(0, "allin")
    t.act(1, "allin")
    t.act(2, "call")
    while t.pending in ("street", "showdown"):
        t.proceed()
    t.proceed()                            # close the hand
    assert sum(p.chips for p in players) + t.pot == 1130
    busted = [p for p in players if p.out]
    for p in busted:
        assert p.chips == 0 and p.place is not None
    if len(busted) == 2:
        # Out in the same hand: the bigger stack (B) places higher.
        assert players[1].place == 2 and players[0].place == 3
        assert t.finished and players[2].place == 1


def test_save_and_restore_round_trip():
    t = make(4)
    t.act(3, "raise", 60)
    clone = Table.from_dict(t.to_dict())
    assert clone.to_dict() == t.to_dict()
    assert clone.act(0, "call") and t.act(0, "call")
    assert clone.view(1) == t.view(1)


def test_match_ends_when_no_human_is_left():
    players = [Player("You", 20), Player("Bot1", 1000, is_bot=True), Player("Bot2", 1000, is_bot=True)]
    t = Table(players, seed=2)
    t.button = 1
    t.proceed()                            # button Bot2... you post a blind
    guard = 0
    while not t.finished and guard < 500:
        guard += 1
        if t.pending:
            t.proceed()
        else:
            i = t.to_act
            t.act(i, "fold" if i == 0 and t.legal(0)["to_call"] else "call")
    assert guard < 500


@pytest.mark.parametrize("seed", range(40))
def test_random_matches_conserve_chips_and_finish(seed):
    rng = random.Random(seed)
    n = rng.randint(2, 6)
    players = [Player(f"B{i}", 1500, is_bot=True, level=rng.choice(LEVELS)) for i in range(n)]
    t = Table(players, hands_per_level=3, seed=seed)
    steps = 0
    while not t.finished:
        steps += 1
        assert steps < 20000
        if t.pending:
            t.proceed()
        else:
            i = t.to_act
            if rng.random() < 0.15:
                legal = t.legal(i)
                kind = rng.choice(["fold", "call", "raise", "allin", "check"])
                amount = rng.randint(0, legal["max_raise_to"] or 1)
                if not t.act(i, kind, amount):
                    assert t.act(i, "call") or t.act(i, "fold")
            else:
                kind, amount = decide(t, i, players[i].level, rng)
                assert t.act(i, kind, amount), (kind, amount, t.legal(i))
        assert total(t) == 1500 * n
        assert all(p.chips >= 0 and p.bet >= 0 for p in players)
    places = sorted(p.place for p in players)
    assert places == list(range(1, n + 1))
    assert sum(p.chips for p in players) == 1500 * n
