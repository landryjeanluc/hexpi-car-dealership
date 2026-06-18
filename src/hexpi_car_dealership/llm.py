"""Thin chat-router (Hexxy) client. One (system, user) exchange → reply.
Callers wrap in try/except and fall back to heuristics on failure.
"""
from __future__ import annotations

import json
import logging
from typing import Any

import httpx

from .config import settings

log = logging.getLogger("hexpi_car_dealership.llm")


async def ask(*, system: str, user: str, label: str,
              timeout: float | None = None,
              reasoning_effort: str | None = None) -> str:
    payload: dict[str, Any] = {
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "tenant": settings.hexxy_tenant,
        "user": label,
        "allow_tools": False,
        "requesting_agent": settings.requesting_agent,
    }
    if reasoning_effort is not None:
        payload["reasoning_effort"] = reasoning_effort
    async with httpx.AsyncClient(
        timeout=timeout if timeout is not None else settings.hexxy_timeout_s
    ) as client:
        resp = await client.post(settings.hexxy_chat_url, json=payload)
        resp.raise_for_status()
        return (resp.json().get("reply") or "").strip()


def strip_json_fence(raw: str) -> str:
    raw = (raw or "").strip()
    if raw.startswith("```"):
        raw = raw.strip("`")
        if raw.lower().startswith("json"):
            raw = raw[4:]
        raw = raw.strip()
    return raw


async def ask_json(*, system: str, user: str, label: str,
                   timeout: float | None = None,
                   reasoning_effort: str | None = None) -> Any:
    raw = await ask(system=system, user=user, label=label,
                    timeout=timeout, reasoning_effort=reasoning_effort)
    raw = strip_json_fence(raw)
    try:
        return json.loads(raw)
    except (json.JSONDecodeError, ValueError):
        log.debug("router reply not JSON: %r", raw[:200])
        return None
