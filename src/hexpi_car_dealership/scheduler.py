"""Background loop: nudge service follow-ups as they come due."""
from __future__ import annotations

import asyncio
import logging

from .config import settings
from .followups import notify_due
from .followups_db import FollowupStore

log = logging.getLogger("hexpi_car_dealership.scheduler")


async def run_scanner(store: FollowupStore) -> None:
    log.info("follow-up scanner started (interval=%ss)", settings.scan_interval_s)
    while True:
        try:
            await notify_due(store)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001 — never let the loop die
            log.warning("follow-up scan error: %s", e)
        await asyncio.sleep(settings.scan_interval_s)
