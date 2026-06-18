"""Command-line entry point: `hexpi-car-dealership serve` (+ a one-shot
`notify-due` for testing the follow-up nudges)."""
from __future__ import annotations

import argparse
import asyncio
import sys

from .config import settings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="hexpi-car-dealership")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_serve = sub.add_parser("serve", help="run the HTTP service")
    p_serve.add_argument("--host", default=settings.host)
    p_serve.add_argument("--port", type=int, default=settings.port)
    p_serve.add_argument("--reload", action="store_true")

    sub.add_parser("notify-due", help="run one follow-up due nudge pass and exit")

    args = parser.parse_args(argv)

    if args.cmd == "serve":
        import uvicorn
        uvicorn.run("hexpi_car_dealership.main:app", host=args.host,
                    port=args.port, reload=args.reload)
        return 0

    if args.cmd == "notify-due":
        from .followups import notify_due
        from .followups_db import FollowupStore
        store = FollowupStore(settings.db_path)
        store.open()
        try:
            fired = asyncio.run(notify_due(store))
            print(f"nudged {fired} due follow-up(s)")
        finally:
            store.close()
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
