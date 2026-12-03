"""Entry point: `poker` or `python -m poker_app`."""

from __future__ import annotations

import argparse
import os
import sys


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="poker",
        description="Texas Hold'em in your terminal. Run without arguments for the menu.",
    )
    parser.add_argument("-V", "--version", action="store_true", help="show the version")
    parser.add_argument(
        "--profile",
        metavar="NAME",
        help="use a separate profile (own settings, stats, identity); handy "
        "for a second instance on the same machine",
    )
    parser.add_argument(
        "--new", action="store_true", help="skip the menu and start a match with your saved settings"
    )
    parser.add_argument("--no-update", action="store_true", help="skip the update check")
    parser.add_argument("--resume", action="store_true", help="reopen the saved match right away")
    parser.add_argument(
        "--seats", type=int, metavar="N",
        help="table size (2-6); bots fill every seat without a person",
    )
    parser.add_argument(
        "--level", metavar="L", help="bot difficulty: easy|medium|hard|mixed"
    )
    parser.add_argument("--stack", type=int, metavar="CHIPS", help="starting chips per player")
    parser.add_argument("--seed", type=int, metavar="S", help="seed for the deck")
    parser.add_argument(
        "--name", metavar="NAME", help="set your player name (saved in the active profile)"
    )
    parser.add_argument(
        "--color", metavar="#RRGGBB",
        help="set your fixed player color (used as-is by everyone online)",
    )
    parser.add_argument(
        "--host", metavar="CODE",
        help="host an online match with this fixed room code (6 letters); an "
        "unfinished match with the same code resumes automatically",
    )
    parser.add_argument(
        "--join", metavar="CODE", help="join an online match with this room code right away"
    )
    parser.add_argument(
        "--autostart", action="store_true",
        help="with --host: skip the lobby. Bots fill the empty seats; people "
        "named with --expect get a seat and can join anytime",
    )
    parser.add_argument(
        "--expect", metavar="NAMES",
        help="with --host: comma-separated names (optionally name:#color) to "
        "seat right away, so the match starts without a lobby",
    )
    args = parser.parse_args()

    if args.profile:
        os.environ["POKER_PROFILE"] = args.profile

    if args.version:
        from . import __version__

        print(f"poker v{__version__}")
        return

    # Claude-style eager update: pull before the UI starts, then re-exec so
    # you are always ON the latest version, not merely notified about it.
    if not args.no_update:
        from .update import quick_sync_update

        if quick_sync_update():
            os.execv(
                sys.executable,
                [sys.executable, "-m", "poker_app", *sys.argv[1:], "--no-update"],
            )

    from . import config
    from .bots import LEVELS

    settings = config.load_settings()
    changed = False
    if args.name:
        settings["player_name"] = args.name.strip()[:16]
        changed = True
    if args.color:
        import re

        color = args.color.strip()
        if not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
            print(f"Not a valid color: {color} (expected #RRGGBB)")
            raise SystemExit(2)
        settings["player_color"] = color
        changed = True
    if args.seats is not None:
        settings["table_size"] = max(2, min(6, args.seats))
        changed = True
    if args.level:
        level = args.level.strip().lower()
        if level not in LEVELS + ["mixed"]:
            parser.error(f"unknown level: {level} (choose from {', '.join(LEVELS + ['mixed'])})")
        settings["difficulty"] = level
        changed = True
    if args.stack is not None:
        settings["stack"] = max(200, min(100000, args.stack))
        changed = True
    if changed:
        config.save_settings(settings)

    online = None
    if args.host or args.join:
        from . import net

        role = "host" if args.host else "join"
        code = (args.host or args.join).strip().upper()
        if not net.looks_like_code(code):
            print(f"Not a valid room code: {code} (6 letters/digits, e.g. ABC234)")
            raise SystemExit(2)
        expect = []
        for entry in (args.expect or "").split(","):
            entry = entry.strip()
            if not entry:
                continue
            name, _, color = entry.partition(":")
            expect.append((name.strip()[:16], color.strip()))
        online = (role, code, bool(args.autostart), expect)

    start_new = bool(
        args.new or args.seats is not None or args.level or args.stack is not None
        or args.seed is not None
    ) and online is None

    from .ui.app import run

    run(
        no_update=args.no_update,
        new=start_new,
        seed=args.seed,
        resume=args.resume and online is None,
        online=online,
    )


if __name__ == "__main__":
    main()
