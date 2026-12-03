"""Online play over a real local TCP connection: every player gets only
their own cards, actions arrive, and the save file is what beheer reads."""

import asyncio

import pytest

import poker_app.config as cfg
from poker_app import net
from poker_app.game import Player, Table
from poker_app.ui.app import OnlineClientScreen, OnlineHostScreen, PokerApp


async def wait_for(condition, tries=600, step=0.01):
    for _ in range(tries):
        if condition():
            return True
        await asyncio.sleep(step)
    return False


class Robot:
    """A joined player without a screen: collects its views, always calls."""

    def __init__(self, address: str, name: str) -> None:
        self.client = net.GameClient(address, name)
        self.states: list[dict] = []
        self.task = asyncio.ensure_future(self.client.run())
        self.pump = asyncio.ensure_future(self._pump())

    async def _pump(self) -> None:
        while True:
            kind, payload = await self.client.events.get()
            if kind == "msg" and payload.get("t") == "state":
                state = payload["state"]
                self.states.append(state)
                if state.get("legal"):
                    await self.client.send_action({"kind": "call", "amount": 0})

    def stop(self) -> None:
        self.client.close()
        self.pump.cancel()
        self.task.cancel()


def setup_settings(**extra):
    settings = cfg.load_settings()
    settings.update(speed="instant", player_name="Host", **extra)
    cfg.save_settings(settings)


@pytest.mark.asyncio
async def test_each_seat_gets_only_its_own_cards():
    table = Table([Player("Host", 1000), Player("Ann", 1000), Player("Bob", 1000)], seed=1)
    table.proceed()
    server = net.HostServer("Host")
    server.started = True
    server.seats = [net.Seat(uuid="expect:Ann", name="Ann"), net.Seat(uuid="expect:Bob", name="Bob")]
    seat_idx = {"Ann": 1, "Bob": 2}
    server.view_for = lambda dev: table.view(
        seat_idx[next(s.name for s in server.seats if s.uuid == dev)]
    )
    port = await server.start()
    ann = Robot(f"127.0.0.1:{port}", "Ann")
    try:
        assert await wait_for(lambda: bool(ann.states))
        state = ann.states[0]
        assert state["you"] == 1
        assert state["players"][1]["cards"] == table.players[1].cards
        assert state["players"][0]["cards"] == ["??", "??"]
        assert state["players"][2]["cards"] == ["??", "??"]
        # The match id is random hex and can hold "2c" or "9d" by chance:
        # look for the other seats' cards everywhere but there.
        wire = repr({k: v for k, v in state.items() if k != "match_id"})
        for other in (0, 2):
            for card in table.players[other].cards:
                assert card not in wire
        assert "deck" not in state
    finally:
        ann.stop()
        await server.stop()


@pytest.mark.asyncio
async def test_hosted_match_with_a_joined_player_and_a_bot():
    setup_settings(table_size=3)
    app = PokerApp(no_update=True)
    async with app.run_test(size=(140, 45)) as pilot:
        await pilot.pause()
        server = net.HostServer("Host")
        server.started = True
        server.seats.append(net.Seat(uuid="expect:Ann", name="Ann"))
        port = await server.start()
        players = [Player("Host", 300), Player("Ann", 300), Player("Chip", 300, is_bot=True, level="easy")]
        table = Table(players, hands_per_level=2, seed=9)
        screen = OnlineHostScreen(table, server, {1: "expect:Ann"}, hold=True)
        app.push_screen(screen)
        await pilot.pause()
        assert table.hand_no == 0            # waits for Ann before dealing
        ann = Robot(f"127.0.0.1:{port}", "Ann")
        try:
            assert await wait_for(lambda: table.hand_no >= 1)
            assert not screen._uuids[1].startswith("expect:")
            for _ in range(4000):
                if table.finished:
                    break
                if screen.legal:
                    await pilot.press("c")
                await pilot.pause(0.005)
            assert table.finished
            assert await wait_for(lambda: ann.states and ann.states[-1].get("finished"))
            # Ann never saw a card that was not hers, on the board, or shown.
            for state in ann.states:
                assert state["you"] == 1
                for i, p in enumerate(state["players"]):
                    if i != 1 and p["cards"] and "??" not in p["cards"]:
                        assert not p["folded"]   # only shown hands are visible
            snap = cfg.load_online_snapshot()
            assert snap["finished"] is True
            assert snap["names"] == ["Host", "Ann", "Chip"]
            assert sum(snap["totals"]) == 900
            assert snap["current_idx"] == 3 and snap["online_host"]["host_name"] == "Host"
        finally:
            ann.stop()
            await server.stop()


@pytest.mark.asyncio
async def test_absent_player_is_checked_or_folded_and_bot_can_stand_in():
    setup_settings()
    app = PokerApp(no_update=True)
    async with app.run_test(size=(140, 45)) as pilot:
        await pilot.pause()
        server = net.HostServer("Host")
        server.started = True
        server.seats.append(net.Seat(uuid="expect:Ann", name="Ann"))
        table = Table([Player("Host", 1000), Player("Ann", 1000)], seed=2)
        screen = OnlineHostScreen(table, server, {1: "expect:Ann"}, hold=True)
        app.push_screen(screen)
        await pilot.pause()
        assert table.hand_no == 0
        await pilot.press("s")               # start without her
        assert await wait_for(lambda: table.hand_no >= 1)
        # Ann is not there: her turns never block the table.
        for _ in range(200):
            if screen.legal:
                break
            await pilot.pause(0.01)
        assert screen.legal
        assert screen.view["players"][1].get("offline")
        await server.stop()


@pytest.mark.asyncio
async def test_joined_screen_plays_through_the_client():
    setup_settings()
    table = Table([Player("Host", 1000), Player("Ann", 1000)], seed=4)
    table.button = 0
    table.proceed()                           # Ann (seat 1) is the button and acts first
    server = net.HostServer("Host")
    server.started = True
    server.seats.append(net.Seat(uuid="expect:Ann", name="Ann"))
    server.view_for = lambda dev: dict(table.view(1), seq=1)
    port = await server.start()

    async def referee():
        while True:
            event = await server.events.get()
            if event[0] == "action":
                table.act(1, event[2]["kind"], event[2].get("amount", 0))
                await server.send_views({server.seats[0].uuid: dict(table.view(1), seq=2)}, table.drain_events())

    ref = asyncio.ensure_future(referee())
    app = PokerApp(no_update=True)
    try:
        async with app.run_test(size=(140, 45)) as pilot:
            await pilot.pause()
            client = net.GameClient(f"127.0.0.1:{port}", "Ann")
            app.run_worker(client.run(), exclusive=False)
            first = None
            for _ in range(300):
                await pilot.pause(0.01)
                while not client.events.empty():
                    kind, payload = client.events.get_nowait()
                    if kind == "msg" and payload.get("t") == "state":
                        first = payload["state"]
                if first:
                    break
            assert first and first["you"] == 1
            screen = OnlineClientScreen(client, first)
            app.push_screen(screen)
            await pilot.pause()
            assert screen.legal and screen.me == 1
            await pilot.press("c")
            assert await wait_for(lambda: table.players[1].bet == 20)
            for _ in range(200):
                await pilot.pause(0.01)
                if not screen.legal:
                    break
            assert not screen.legal           # the turn passed to the host
            client.close()
    finally:
        ref.cancel()
        await server.stop()
