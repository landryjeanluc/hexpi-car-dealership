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


async def push_new_lead(*, lead_id: str, kind: str, customer: str, platform: str) -> bool:
    label = "trade-in" if kind == "trade_in" else "sales"
    title = f"New {label} lead: {customer or 'customer'}"
    body = f"From {platform or 'the web'} — draft a reply and respond."
    return await _dispatch({
        "title": title, "body": body, "urgency": "noted", "source": SOURCE,
        "action": {"kind": "open_lead", "lead_id": lead_id}, "action_url": "", "silent": True,
    }, log_msg=f"new lead: {customer} ({label})")


async def push_lead_due(*, lead_id: str, customer: str, kind: str) -> bool:
    label = "trade-in" if kind == "trade_in" else "sales"
    title = f"Follow up: {customer or 'lead'}"
    body = f"Time for the next touch on this {label} lead."
    return await _dispatch({
        "title": title, "body": body, "urgency": "noted", "source": SOURCE,
        "action": {"kind": "open_lead", "lead_id": lead_id}, "action_url": "", "silent": True,
    }, log_msg=f"lead due: {customer}")


async def push_disclosure_gap(*, dealcheck_id: str, vehicle: str, missing: int) -> bool:
    """A deal check came in with missing required disclosures — flag before close."""
    title = f"Disclosure gaps: {vehicle or 'deal'}"
    body = f"{missing} required disclosure(s) not yet addressed — review before the deal closes."
    return await _dispatch({
        "title": title, "body": body, "urgency": "noted", "source": SOURCE,
        "action": {"kind": "open_dealcheck", "dealcheck_id": dealcheck_id},
        "action_url": "", "silent": True,
    }, log_msg=f"disclosure gaps: {vehicle} ({missing})")


async def push_negative_review(*, review_id: str, platform: str, reviewer: str,
                               rating: int | None) -> bool:
    """A negative review landed — surface it urgently for fast service recovery."""
    stars = f"{rating}★ " if rating is not None else ""
    title = f"Negative review: {stars}{platform}".strip()
    body = f"{reviewer or 'A customer'} left a critical review — draft a reply and respond."
    return await _dispatch({
        "title": title, "body": body, "urgency": "urgent", "source": SOURCE,
        "action": {"kind": "open_review", "review_id": review_id},
        "action_url": "", "silent": False,
    }, log_msg=f"negative review: {platform} ({reviewer})")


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
