"""Smoke tests: boot the TUI, navigate the menu, play a whole match.

Uses Textual's Pilot to drive the real app headlessly.
"""

import asyncio

import pytest

import poker_app.config as cfg
from poker_app.game import Player, Table
from poker_app.ui.app import (
    AsciiMenu,
    LocalGameScreen,
    MenuScreen,
    PokerApp,
    TextPage,
    render_table,
)


def instant():
    settings = cfg.load_settings()
    settings.update(speed="instant", table_size=4, player_name="Tester")
    cfg.save_settings(settings)


async def until(pilot, condition, tries=400):
    for _ in range(tries):
        if condition():
            return True
        await pilot.pause(0.01)
    return False


@pytest.mark.asyncio
async def test_menu_boots_and_starts_a_match():
    instant()
    app = PokerApp(no_update=True)
    async with app.run_test(size=(140, 45)) as pilot:
        await pilot.pause()
        assert isinstance(app.screen, MenuScreen)
        menu = app.screen.query_one(AsciiMenu)
        assert menu.has_focus
        assert menu.visible_items()[0].id == "new"   # nothing saved yet
        await pilot.press("enter")
        await pilot.pause()
        assert isinstance(app.screen, LocalGameScreen)
        assert len(app.screen.table.players) == 4
        assert sum(1 for p in app.screen.table.players if p.is_bot) == 3


@pytest.mark.asyncio
async def test_menu_choices_are_saved():
    app = PokerApp(no_update=True)
    async with app.run_test(size=(140, 45)) as pilot:
        await pilot.pause()
        menu = app.screen.query_one(AsciiMenu)
        menu.selected = menu.visible_items().index(menu.item("seats"))
        before = menu.item("seats").value
        await pilot.press("left")
        await pilot.pause()
        assert menu.item("seats").value != before
        assert cfg.load_settings()["table_size"] == menu.item("seats").value


@pytest.mark.asyncio
async def test_help_is_a_page():
    app = PokerApp(no_update=True)
    async with app.run_test(size=(140, 45)) as pilot:
        await pilot.pause()
        await pilot.press("question_mark")
        await pilot.pause()
        assert isinstance(app.screen, TextPage)
        await pilot.press("escape")
        await pilot.pause()
        assert isinstance(app.screen, MenuScreen)


@pytest.mark.asyncio
async def test_a_whole_match_can_be_played_with_the_keys():
    instant()
    app = PokerApp(no_update=True, new=True, seed=7)
    async with app.run_test(size=(140, 45)) as pilot:
        await pilot.pause()
        screen = app.screen
        assert isinstance(screen, LocalGameScreen)
        table = screen.table
        total = sum(p.chips for p in table.players) + table.pot
        for _ in range(3000):
            if table.finished:
                break
            if screen.legal:
                # Shove every hand: the match ends quickly either way.
                await pilot.press("a")
                await pilot.press("enter")
                if screen.legal and screen._raise is None:
                    await pilot.press("c")
            await pilot.pause(0.005)
        assert table.finished
        assert sum(p.chips for p in table.players) == total
        games = cfg.load_stats()["games"]
        assert len(games) == 1 and games[0]["players"] == 4
        assert cfg.load_game_snapshot() is None   # a finished match is not "continued"


@pytest.mark.asyncio
async def test_raise_amount_keys():
    instant()
    app = PokerApp(no_update=True, new=True, seed=3)
    async with app.run_test(size=(140, 45)) as pilot:
        await pilot.pause()
        screen = app.screen
        assert await until(pilot, lambda: bool(screen.legal))
        legal = screen.legal
        if not legal["min_raise_to"]:
            return
        await pilot.press("r")
        assert screen._raise is not None
        await pilot.press("1")
        assert screen._raise == legal["min_raise_to"]
        await pilot.press("right")
        assert screen._raise == min(legal["min_raise_to"] + legal["big_blind"], legal["max_raise_to"])
        await pilot.press("4")
        assert screen._raise == legal["max_raise_to"]
        await pilot.press("escape")
        assert screen._raise is None and isinstance(app.screen, LocalGameScreen)


@pytest.mark.asyncio
async def test_leaving_saves_and_continue_restores():
    instant()
    app = PokerApp(no_update=True, new=True, seed=5)
    async with app.run_test(size=(140, 45)) as pilot:
        await pilot.pause()
        screen = app.screen
        assert await until(pilot, lambda: bool(screen.legal))
        saved = screen.table.to_dict()
        await pilot.press("escape")
        await pilot.pause()
        assert isinstance(app.screen, MenuScreen)
        menu = app.screen.query_one(AsciiMenu)
        assert menu.visible_items()[0].id == "continue"
        await pilot.press("enter")
        await pilot.pause()
        assert isinstance(app.screen, LocalGameScreen)
        assert app.screen.table.to_dict()["players"] == saved["players"]


def test_table_renders_at_every_width_without_other_cards():
    players = [Player("You", 1500)] + [Player(f"Bot{i}", 1500, is_bot=True) for i in range(5)]
    table = Table(players, seed=1)
    table.proceed()
    for width in (40, 80, 100, 160):
        text = render_table(table.view(0), width).plain
        assert "You" in text and "Bot1" in text
        for other in players[1:]:
            for card in other.cards:
                rank = "10" if card[0] == "T" else card[0]
                mine = [("10" if c[0] == "T" else c[0]) + c[1] for c in players[0].cards]
                assert rank + card[1] not in text or rank + card[1] in mine
