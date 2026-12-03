"""Settings, saved games and statistics in ~/.config/poker/.

Set POKER_PROFILE (or run `poker --profile name`) to use a separate profile
directory: its own settings, stats, saved game and device id. Handy for
testing online play with two terminals on one machine.
"""

from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path
from typing import Any

CONFIG_DIR = Path.home() / ".config" / "poker"
_profile = os.environ.get("POKER_PROFILE", "").strip()
if _profile:
    CONFIG_DIR = CONFIG_DIR / "profiles" / _profile
SETTINGS_FILE = CONFIG_DIR / "settings.json"
STATS_FILE = CONFIG_DIR / "stats.json"
SAVE_FILE = CONFIG_DIR / "saved_game.json"
ONLINE_SAVE_FILE = CONFIG_DIR / "saved_online.json"

DEFAULT_SETTINGS: dict[str, Any] = {
    "table_size": 6,            # seats; bots fill the ones without a person
    "difficulty": "medium",     # easy | medium | hard | mixed
    "stack": 1500,              # starting chips
    "blinds": "normal",         # how fast the blinds go up
    "speed": "normal",          # slow | normal | fast | instant
    "last_seen_version": None,  # for the what's-new message after updates
}

TABLE_SIZES = [2, 3, 4, 5, 6]
STACKS = [(1000, "1,000 (short)"), (1500, "1,500"), (3000, "3,000 (deep)")]
BLIND_SPEEDS = {"fast": 5, "normal": 8, "slow": 12}  # hands per blind level

# Seconds: a bot's thinking time, the pause before the next street, and the
# pause after a hand so everyone can read the result.
SPEEDS = {
    "slow": (1.4, 1.4, 6.0),
    "normal": (0.8, 1.0, 4.0),
    "fast": (0.35, 0.5, 2.0),
    "instant": (0.0, 0.0, 0.0),
}


def _read_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return default


def _write_json(path: Path, data: Any) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False))
    except OSError:
        pass


def load_settings() -> dict[str, Any]:
    settings = dict(DEFAULT_SETTINGS)
    settings.update(_read_json(SETTINGS_FILE, {}))
    return settings


def save_settings(settings: dict[str, Any]) -> None:
    _write_json(SETTINGS_FILE, settings)


def load_stats() -> dict[str, Any]:
    stats = _read_json(STATS_FILE, {})
    if not isinstance(stats, dict):
        stats = {}
    stats.setdefault("games", [])
    return stats


def save_game_snapshot(snapshot: dict[str, Any]) -> None:
    _write_json(SAVE_FILE, snapshot)


def load_game_snapshot() -> dict[str, Any] | None:
    snapshot = _read_json(SAVE_FILE, None)
    return snapshot if isinstance(snapshot, dict) else None


def clear_saved_game() -> None:
    try:
        SAVE_FILE.unlink(missing_ok=True)
    except OSError:
        pass


def save_online_snapshot(snapshot: dict[str, Any]) -> None:
    _write_json(ONLINE_SAVE_FILE, snapshot)


def load_online_snapshot() -> dict[str, Any] | None:
    snapshot = _read_json(ONLINE_SAVE_FILE, None)
    return snapshot if isinstance(snapshot, dict) else None


def record_match(entry: dict[str, Any]) -> bool:
    """Record one finished match. A match is recorded once, also when its
    final state arrives again after a reconnect or a resume."""
    stats = load_stats()
    match_id = entry.get("match_id")
    if match_id and any(g.get("match_id") == match_id for g in stats["games"]):
        return False
    stats["games"].append(dict(entry, date=datetime.now().isoformat(timespec="seconds")))
    _write_json(STATS_FILE, stats)
    return True


def stats_summary() -> list[str]:
    games = load_stats()["games"]
    if not games:
        return ["No matches recorded yet. A match counts once it is played to the end."]
    n = len(games)
    wins = sum(1 for g in games if g.get("won"))
    places = [g.get("place", 0) for g in games if g.get("place")]
    lines = [
        "[b]Overall[/b]",
        f"  Matches played  {n}   won {wins} ({100 * wins / n:.0f}%)",
    ]
    if places:
        lines.append(f"  Average place   {sum(places) / len(places):.1f}")
    pots = [g.get("best_pot", 0) for g in games]
    if any(pots):
        lines.append(f"  Biggest pot won {max(pots):,}")
    by_size: dict[int, list[dict]] = {}
    for g in games:
        by_size.setdefault(int(g.get("players", 0)), []).append(g)
    lines += ["", "[b]By table size[/b]"]
    for size in sorted(by_size):
        group = by_size[size]
        won = sum(1 for g in group if g.get("won"))
        lines.append(
            f"  {size} players   {len(group):>3} matches   won {100 * won / len(group):>3.0f}%"
        )
    online = [g for g in games if g.get("online")]
    if online:
        won = sum(1 for g in online if g.get("won"))
        lines += ["", f"[b]Online[/b]  {len(online)} matches, won {won}"]
    lines += ["", "[b]Last matches[/b]"]
    for g in games[-8:][::-1]:
        place = g.get("place")
        lines.append(
            f"  {str(g.get('date', ''))[:10]}  place {place} of {g.get('players', '?')}"
            f"  after {g.get('hands', '?')} hands"
        )
    return lines
