"""Match numbers, the history in games.jsonl, the replay, the review and
`poker --verify` (the contract all games share, see games/docs/ONLINE.md)."""

import json
import subprocess
import sys
import types

import pytest

import poker_app.config as cfg
import poker_app.ui.app as ui
from poker_app import match as M
from poker_app.bots import play as bot_play
from poker_app.game import Table
from poker_app.ui.app import AsciiMenu, LocalGameScreen, MenuScreen, PokerApp, TextPage

SETTINGS = {"table_size": 4, "difficulty": "mixed", "stack": 1000, "blinds": "fast"}


def play_scripted(table: Table, choose, until_hand: int = 10**6) -> Table:
    """Run a table like the UI does; seat 0 acts through `choose`."""
    clock = table.elapsed
    for _ in range(100000):
        if table.finished or table.hand_no > until_hand:
            break
        if table.pending:
            table.proceed()
            continue
        idx = table.to_act
        if table.players[idx].is_bot:
            bot_play(table, idx, table.players[idx].level)
            continue
        clock += 1.5
        table.elapsed = clock
        kind, amount = choose(table)
        assert table.act(0, kind, amount)
        table.log.append(M.log_entry(clock, kind, amount))
    return table


def caller(table):
    legal = table.legal(0)
    if table.street == "river" and legal["min_raise_to"] and table.hand_no % 3 == 0:
        return "raise", legal["min_raise_to"]
    return "call", 0


def record_of(table):
    return M.make_record(table, SETTINGS)


def test_same_seed_same_match_bots_included():
    a = play_scripted(M.new_table("Ann", SETTINGS, seed=4242), caller)
    b = play_scripted(M.new_table("Bob", SETTINGS, seed=4242), caller)
    assert [p.name for p in a.players[1:]] == [p.name for p in b.players[1:]]
    assert [p.level for p in a.players] == [p.level for p in b.players]
    assert a.hand_no == b.hand_no and [p.place for p in a.players] == [p.place for p in b.players]
    c = play_scripted(M.new_table("Ann", SETTINGS, seed=4243), caller)
    assert (c.hand_no, [p.place for p in c.players]) != (a.hand_no, [p.place for p in a.players]) \
        or [p.name for p in c.players] != [p.name for p in a.players]


def test_a_person_called_like_a_bot_gets_the_same_match():
    plain = M.new_table("Raphael", SETTINGS, seed=77)
    bot = plain.players[1].name
    clash = M.new_table(bot, SETTINGS, seed=77)
    assert bot not in [p.name for p in clash.players[1:]]
    assert [p.level for p in clash.players] == [p.level for p in plain.players]


def test_a_finished_match_verifies():
    table = play_scripted(M.new_table("You", SETTINGS, seed=99), caller)
    assert table.finished
    answer = M.verify(json.dumps(record_of(table)))
    assert answer["ok"], answer
    assert answer["won"] == (table.players[0].place == 1)
    assert answer["score"] == M.score_of(table.players[0].place, 4, table.hand_no)


def test_a_saved_and_resumed_match_still_verifies():
    table = play_scripted(M.new_table("You", SETTINGS, seed=5), caller, until_hand=4)
    resumed = Table.from_dict(json.loads(json.dumps(table.to_dict())))
    assert resumed.seed == 5 and resumed.log == table.log
    play_scripted(resumed, caller)
    assert M.verify(json.dumps(record_of(resumed)))["ok"]


def test_verify_catches_a_cooked_record():
    table = play_scripted(M.new_table("You", SETTINGS, seed=1234), caller)
    good = record_of(table)
    for change, reason in [
        ({"won": not good["won"]}, "claimed result"),
        ({"seed": None}, "no seed"),
        ({"level": "godlike"}, "unknown level"),
        ({"log": good["log"] + ["@9999.0 call"]}, "after the end"),
        ({"log": ["@0.1 call"] * len(good["log"])}, ""),
        ({"online": True}, "online"),
    ]:
        answer = M.verify(json.dumps(dict(good, **change)))
        assert not answer["ok"], change
        assert reason in answer["reason"], (change, answer["reason"])


def test_cli_verify_reads_stdin_and_touches_nothing(tmp_path):
    table = play_scripted(M.new_table("You", SETTINGS, seed=31), caller)
    out = subprocess.run([sys.executable, "-m", "poker_app", "--verify"],
                         input=json.dumps(record_of(table)), capture_output=True, text=True,
                         env={"HOME": str(tmp_path), "PATH": "/usr/bin:/bin"}, timeout=60)
    answer = json.loads(out.stdout.strip().splitlines()[-1])
    assert out.returncode == 0 and answer["ok"] and answer["game"] == "poker"
    assert not (tmp_path / ".config").exists()
    bad = subprocess.run([sys.executable, "-m", "poker_app", "--verify"], input="{}",
                         capture_output=True, text=True, timeout=60)
    assert bad.returncode == 1 and json.loads(bad.stdout)["reason"] == "no seed"


def test_review_explains_the_decisions():
    table = play_scripted(M.new_table("You", SETTINGS, seed=8), caller)
    lines = "\n".join(M.review(record_of(table)))
    assert "The match" in lines and "Hand by hand" in lines and "Tips" in lines
    assert "win chance" in lines


def test_a_hint_never_changes_the_match():
    plain = play_scripted(M.new_table("You", SETTINGS, seed=61), caller)

    def with_hints(table):
        M.table_advice(table, 0, iters=50)
        return caller(table)

    hinted = play_scripted(M.new_table("You", SETTINGS, seed=61), with_hints)
    assert hinted.log == plain.log and hinted.hand_no == plain.hand_no


# -- through the real app ------------------------------------------------------


def fast_clock(monkeypatch):
    """Every action two seconds after the last, so the log looks human."""
    state = {"t": 0.0}

    def monotonic():
        state["t"] += 2.0
        return state["t"]

    monkeypatch.setattr(ui, "time", types.SimpleNamespace(monotonic=monotonic, time=lambda: 0))


def instant():
    settings = cfg.load_settings()
    settings.update(speed="instant", table_size=3, player_name="Tester", fireworks=False)
    cfg.save_settings(settings)


async def play_out(pilot, screen):
    table = screen.table
    for _ in range(4000):
        if table.finished:
            break
        if screen.legal:
            await pilot.press("c")
        await pilot.pause(0.002)


@pytest.mark.asyncio
async def test_a_match_in_the_app_lands_in_the_history_and_verifies(monkeypatch):
    instant()
    fast_clock(monkeypatch)
    app = PokerApp(no_update=True, new=True, seed=4242)
    async with app.run_test(size=(140, 45)) as pilot:
        await pilot.pause()
        screen = app.screen
        assert isinstance(screen, LocalGameScreen) and screen.table.seed == 4242
        await play_out(pilot, screen)
        assert screen.table.finished
    history = cfg.load_history()
    assert len(history) == 1
    record = history[0]
    assert record["seed"] == 4242 and record["seats"] == "3" and record["log"]
    for key in ("won", "date", "time", "score", "version", "level", "stack", "blinds"):
        assert key in record
    assert M.verify(json.dumps(record))["ok"]


@pytest.mark.asyncio
async def test_hint_and_review_keys(monkeypatch):
    instant()
    fast_clock(monkeypatch)
    app = PokerApp(no_update=True, new=True, seed=12)
    async with app.run_test(size=(140, 45)) as pilot:
        await pilot.pause()
        screen = app.screen
        for _ in range(400):
            if screen.legal:
                break
            await pilot.pause(0.01)
        await pilot.press("h")
        assert screen._hints == 1
        await pilot.press("c")
        await pilot.press("v")
        for _ in range(400):
            if isinstance(app.screen, TextPage):
                break
            await pilot.pause(0.02)
        assert isinstance(app.screen, TextPage)
        assert "Hand by hand" in app.screen.body


@pytest.mark.asyncio
async def test_walking_away_counts_as_a_loss_and_the_same_number_resumes(monkeypatch):
    instant()
    fast_clock(monkeypatch)
    app = PokerApp(no_update=True, new=True, seed=500)
    async with app.run_test(size=(140, 45)) as pilot:
        await pilot.pause()
        screen = app.screen
        for _ in range(400):
            if screen.legal:
                break
            await pilot.pause(0.01)
        await pilot.press("c")
        await pilot.pause(0.05)
        log = list(screen.table.log)
        await pilot.press("escape")
        await pilot.pause()
        # The same number again: carry on.
        app.start_local(seed=500)
        await pilot.pause()
        assert app.screen.table.log[: len(log)] == log
        await pilot.press("escape")
        await pilot.pause()
        # Another match: the first one is a loss in the history.
        app.start_local(seed=501)
        await pilot.pause()
    history = cfg.load_history()
    assert len(history) == 1 and history[0]["abandoned"] and not history[0]["won"]
    assert cfg.load_stats()["games"][-1]["abandoned"]


@pytest.mark.asyncio
async def test_the_actions_always_show_on_a_small_terminal():
    instant()
    app = PokerApp(no_update=True, new=True, seed=3)
    async with app.run_test(size=(80, 24)) as pilot:
        await pilot.pause()
        screen = app.screen
        for _ in range(400):
            if screen.legal:
                break
            await pilot.pause(0.01)
        await pilot.pause(0.05)
        for wid in ("#prompt", "#actions", "#footer-keys"):
            region = screen.query_one(wid).region
            assert region.height == 1 and region.bottom <= 24, (wid, region)
        assert "c call" in screen.query_one("#actions").render().plain or \
            "c check" in screen.query_one("#actions").render().plain


@pytest.mark.asyncio
async def test_menu_has_review_and_win_animation():
    app = PokerApp(no_update=True)
    async with app.run_test(size=(140, 45)) as pilot:
        await pilot.pause()
        assert isinstance(app.screen, MenuScreen)
        menu = app.screen.query_one(AsciiMenu)
        assert menu.item("fireworks") is not None and menu.item("review") is not None


def test_house_style_no_middots_and_no_yellow():
    from pathlib import Path

    root = Path(ui.__file__).resolve().parents[1]
    for path in list(root.rglob("*.py")) + [root.parent / "README.md"]:
        text = path.read_text(encoding="utf-8")
        assert "·" not in text and "—" not in text, path
        assert "yellow" not in text.lower(), path
    assert "#e6c85a" not in "".join(M.PLAYER_COLOR_POOL)


@pytest.mark.asyncio
async def test_menu_groups_with_gaps_only_when_there_is_room():
    for size, gaps in (((140, 45), True), ((80, 24), False)):
        app = PokerApp(no_update=True)
        async with app.run_test(size=size) as pilot:
            await pilot.pause()
            menu = app.screen.query_one(AsciiMenu)
            assert (None in menu.rows()) is gaps
            # A click lands on the item drawn on that line, gaps or not.
            line = menu.rows().index(menu.visible_items().index(menu.item("stats")))
            await pilot.click(AsciiMenu, offset=(4, line))
            await pilot.pause()
            assert isinstance(app.screen, TextPage) and "Statistics" in app.screen.title_text


def test_chips_on_the_table():
    table = M.new_table("You", SETTINGS, seed=9)
    table.start_hand()
    view = table.view(0)
    # A full table at 120 columns: an oval in lines, ASCII cards, striped chips.
    arena = ui.render_arena(view, 120)
    assert arena is not None and len(arena) <= 26
    plain = "\n".join(line.plain for line in arena)
    assert "▄▄▄▄▄" in plain and "POT" in plain and ".-----." in plain and "/" in plain
    assert all(line.cell_len <= 120 for line in arena)
    # House style: the terminal's own colors, nothing drawn with a background.
    styles = [str(span.style) for line in arena for span in line.spans] + [str(line.style) for line in arena]
    assert not any(" on " in f" {st} " or st.startswith("on ") for st in styles)
    # Too narrow for the felt: the seats stack in rows above the board.
    assert ui.render_arena(view, 100) is None
    assert "Pot" in ui.render_table(view, 100).plain
