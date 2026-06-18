"""Push notifications to the PA backend (Ledger's bridge pattern). Silent on
failure — a notification must never break the caller."""
from __future__ import annotations

import logging

import httpx

from .config import settings

log = logging.getLogger("hexpi_car_dealership.notifications")

SOURCE = "car-dealership"


async def push_followup_due(*, followup_id: str, customer: str, vehicle: str,
                            value: float, advisor: str = "") -> bool:
    """A declined-service follow-up has come due — nudge the advisor/operator."""
    title = f"Follow-up due: {customer or 'customer'}"
    bits = []
    if vehicle:
        bits.append(vehicle)
    if value > 0:
        bits.append(f"~${value:,.0f} declined work")
    if advisor:
        bits.append(advisor)
    body = " · ".join(bits) if bits else "Time to follow up on declined service."
    return await _dispatch({
        "title": title, "body": body, "urgency": "noted", "source": SOURCE,
        "action": {"kind": "open_followup", "followup_id": followup_id},
        "action_url": "", "silent": True,
    }, log_msg=f"followup due: {customer} (${value:.0f})")


async def push_new_followup(*, followup_id: str, customer: str, value: float) -> bool:
    title = f"New service follow-up: {customer or 'customer'}"
    body = (f"~${value:,.0f} of declined work captured." if value > 0
            else "Declined-service follow-up captured.")
    return await _dispatch({
        "title": title, "body": body, "urgency": "noted", "source": SOURCE,
        "action": {"kind": "open_followup", "followup_id": followup_id},
        "action_url": "", "silent": True,
    }, log_msg=f"new followup: {customer}")


async def _dispatch(payload: dict, *, log_msg: str) -> bool:
    url = settings.pa_notifications_url.strip()
    if not url:
        return False
    try:
        async with httpx.AsyncClient(timeout=settings.pa_notifications_timeout_s) as client:
            r = await client.post(url, json=payload)
            if r.status_code >= 400:
                log.warning("PA notification failed: HTTP %d %s", r.status_code, r.text[:200])
                return False
            log.info("dispatched %s", log_msg)
            return True
    except httpx.HTTPError as e:
        log.warning("PA notification HTTP error: %s", e)
    except Exception as e:  # defensive
        log.warning("PA notification unexpected error: %s", e)
    return False
