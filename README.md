# Poker TUI

No-Limit Texas Hold'em in your terminal, in the same style as
[yahtzee](https://github.com/RaphaelA4U/yahtzee),
[solitaire](https://github.com/RaphaelA4U/solitaire) and
[sudoku](https://github.com/RaphaelA4U/sudoku): your terminal's own colors,
everything in ASCII, no buttons and no dialogs. The players sit around an oval
table with their stacks of striped chips. Fully playable with
**mouse**, **keyboard** and **slash commands**, against bots or online with
friends. Bots fill every seat without a person.

## Install

One line, every platform (macOS, Linux, WSL, iSH on iOS, web/SSH terminals,
and Git Bash on Windows):

```sh
U=https://raw.githubusercontent.com/RaphaelA4U/poker/main/install.sh; (curl -fsSL $U 2>/dev/null || wget -qO- $U) | sh
```

On native Windows without Git Bash, use PowerShell instead:

```powershell
iwr -useb https://raw.githubusercontent.com/RaphaelA4U/poker/main/install.ps1 | iex
```

Then start the game with `poker`. Requirements: `git` and `python3` 3.9+.
The installer puts everything in `~/.poker` and links the `poker` command
into `~/.local/bin`. The game updates itself when it starts, like the
other games.

## The match

A sit-and-go at one table of 2 to 6 players. Everyone starts with the same
chips, the blinds go up every few hands and the last player with chips
wins. The menu sets the table size, the bot level (easy, medium, hard or
mixed), the starting chips and how fast the blinds rise.

## How to play

Everything can be clicked, and has a key:

| Key | Action |
| --- | --- |
| `f` | fold |
| `c` | check, or call the bet |
| `r` | bet or raise: choose the amount, then `enter` |
| `a` | all-in (confirm with `enter`) |
| `left`/`right`, `down`/`up` | one or five big blinds less or more |
| `1` `2` `3` `4` | minimum, half the pot, the pot, all-in |
| `space` / `enter` | deal on right away instead of waiting out the pause |
| `h` | a hint: your win chance, the price of a call and what to do |
| `v` | review the match so far, decision by decision |
| `/` | command bar |
| `?` / `F1` | help |
| `esc` | menu (the match is saved), `ctrl+q` quit |

Commands: `/fold` `/check` `/call` `/raise 250` `/allin` `/hint` `/review` `/speed` `/help`
`/rules` `/stats` `/version` `/update` `/restart` `/menu` `/quit`.

"How to play" in the menu explains Texas Hold'em in one page.

## Match numbers, history and the review

Every match has a number (shown in the status bar). `poker --seed N` with the
same settings deals exactly the same match, bots included: they decide with
a generator that comes from the number too. Starting a number that is saved
and unfinished carries on with it.

Every match is one line in `~/.config/poker/games.jsonl`: the number, the
settings, the result and every action of yours with its time. Walking away
from a match keeps it there and counts as a loss. "Review last match" in the
menu (or `v` during a match) replays it and shows every decision with your
win chance at that moment, the price of a call, the hands where it went
wrong and tips. `poker --verify` reads such a line on stdin, replays it and
prints the result as JSON, the contract of the
[games](https://github.com/RaphaelA4U/games) library for history and
leaderboards. The score of a match is the place first, then for a win the
fewest hands and otherwise the most hands survived.

Win a match and fireworks go off (menu: Win animation); any key skips them.

## Bots

Three levels, all honest: a bot knows its own two cards and the board,
nothing else.

- **Easy** plays almost every hand and calls too much.
- **Medium** plays sensible starting hands and bets when it is ahead.
- **Hard** is tighter, respects big bets, bluffs now and then and goes
  all-in or folds when its stack gets short.

Before the flop a hand is rated with the Chen formula; after the flop the
bot estimates its chance to win by dealing out random opponents.

## Online multiplayer

Host a match from the menu: the lobby shows a 6-letter room code that works
from anywhere (through the pairing relay of the yahtzee repo, which all the
games share; press d for direct LAN/Tailscale addresses). Friends pick
"Join online game" and type the code. No accounts and no database. Bots
take the seats your friends do not fill.

**Hidden cards.** The host's game deals the cards. It never broadcasts the
table: every player gets their own view with only their own two cards in
it, and other hands only once they are shown at a showdown. The deck never
leaves the host. The host's device does hold the whole table (it has to
deal), so host a match yourself or let someone you trust do it.

**Players who drop out** keep their seat and their chips. After 20 seconds
their hand is checked or folded each turn; the host can press `b` on their
turn to let a bot play for them until they are back. Reconnecting with the
same room code takes the seat back. A host who closes the game can reopen
it with "Resume hosting" (or by hosting with the same code again).

Test on one machine with `poker --profile second` for the second instance.

### From the shell

```
poker --new                         a match with your saved settings
poker --seats 4 --level hard        table size and bot level
poker --stack 3000 --blinds slow    starting chips (1000/1500/3000), blind speed
poker --seed 4242                   match number 4242 (same number, same match)
poker --host ABC234                 host with a fixed room code (lobby)
poker --join ABC234                 join right away
poker --host ABC234 --autostart --expect Ann,Bob
                                    no lobby: Ann and Bob get a seat and
                                    can join anytime, bots fill the rest
```

`--autostart`/`--expect` are what BM Beheer's chat battles use. The match
waits for the expected players before the first hand; the host can press
`s` to start without them. While hosting, the game writes the standings
(names and chips, never cards) to `saved_online.json` in the profile, which
is what beheer's battle card reads.

## Development

```sh
python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/pytest -q
```

- `poker_app/cards.py`: cards and the hand evaluator.
- `poker_app/game.py`: the rules engine (blinds, betting rounds, side pots,
  showdown, the per-player view). No UI, no network.
- `poker_app/bots.py`: the bots.
- `poker_app/match.py`: building a table, the games.jsonl record, the replay,
  `--verify`, hints and the review (no UI, no network).
- `poker_app/net.py`: host and client, taken from yahtzee; the one change
  is that the host sends a view per seat instead of one state for all.
- `poker_app/ui/app.py`: the Textual app.

The tests play 40 random matches and check after every action that no chip
appears or disappears.
