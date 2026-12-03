# Changelog

## v1.1.0

- Match numbers: `--seed N` with the same settings deals the same match,
  bots included, and a saved match with that number carries on.
- Every match is kept in `games.jsonl` (also one you walk away from, which
  counts as a loss), and `poker --verify` replays a line of it.
- Review: every decision of a match with your win chance, the price of a
  call, where it went wrong and tips (`v`, or "Review last match").
- Hints (`h`): your win chance, what a call costs and what to do.
- Fireworks when you win a match (menu: Win animation).
- Statistics show the top-three rate and win streaks.
- `--blinds fast|normal|slow`; `--stack` takes 1000, 1500 or 3000.
- On a small terminal (80x24) the table draws compact, so the actions always
  show. Five bots sit 3 + 2 instead of 4 + 1.
- A main and a side pot for the same player read as one win.
- House style: no middots, no yellow player color, cyan for a win.
- A new look: the menu is centered and in groups, with a royal flush between
  stacks of chips. At the table every player has a stack of chips in their
  own color, and the pot is a pile that grows with the bets.
- A blank line between the match log and the lines at the bottom.

## v1.0.0

- No-Limit Texas Hold'em as a sit-and-go at one table of 2 to 6 players:
  blinds that go up, side pots, split pots and a showdown.
- Bots at three levels (easy, medium, hard) fill every seat without a
  person.
- Online multiplayer with a room code, like yahtzee. Every player only
  receives their own cards; a player who drops out keeps the seat and the
  host can let a bot stand in.
- `--host`, `--join`, `--autostart` and `--expect` for chat battles in BM
  Beheer, which reads the standings from the host's save file.
- Mouse, keys and slash commands, a help page and the rules in one page.
