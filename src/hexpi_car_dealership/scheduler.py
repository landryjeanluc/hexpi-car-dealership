"""Background loop: nudge service follow-ups and sales/trade-in leads as they
come due."""
from __future__ import annotations

import asyncio
import logging

from .config import settings
from .followups import notify_due as followups_notify_due
from .followups_db import FollowupStore
from .leads import notify_due as leads_notify_due
from .leads_db import LeadStore

log = logging.getLogger("hexpi_car_dealership.scheduler")


async def run_scanner(store: FollowupStore, leads: LeadStore | None = None) -> None:
    log.info("scanner started (interval=%ss)", settings.scan_interval_s)
    while True:
        try:
            await followups_notify_due(store)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001 — never let the loop die
            log.warning("follow-up scan error: %s", e)
        if leads is not None:
            try:
                await leads_notify_due(leads)
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                log.warning("lead scan error: %s", e)
        await asyncio.sleep(settings.scan_interval_s)
