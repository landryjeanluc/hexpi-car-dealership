"""Runtime configuration. RC_-prefixed env vars (fleet standard)."""
from __future__ import annotations

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_prefix="RC_", extra="ignore"
    )

    # ── Service ──────────────────────────────────────────────────────────
    host: str = "127.0.0.1"
    port: int = 8133  # 8132 = mutual-insurance; keep unique per plugin.
    db_path: str = "./data/dealership.db"          # Service Follow-up module
    review_db_path: str = "./data/reviews.db"       # Review Desk module
    lead_db_path: str = "./data/leads.db"           # Lead & Trade-in Desk module
    dealcheck_db_path: str = "./data/dealchecks.db" # Deal Disclosure Checker module
    invoice_exception_db_path: str = "./data/invoice_exceptions.db"
    # Default disclosure jurisdiction for new deal checks (ON | NB | NS | PE | NL
    # | GENERAL). Set to the dealership's province.
    default_jurisdiction: str = "GENERAL"

    # ── Chat-router (Hexxy) for LLM parse/draft ──────────────────────────
    # Falls back to heuristics if unreachable, so nothing hard-fails.
    hexxy_chat_url: str = "https://hexxymcp.hexpi.ca/api/chat"
    hexxy_tenant: str = "car-dealership"
    hexxy_timeout_s: float = 90.0
    requesting_agent: str = "hexpi-car-dealership"

    # ── PA backend (notifications) ───────────────────────────────────────
    pa_notifications_url: str = "http://hexxy:8790/admin/api/notifications/dispatch"
    pa_notifications_timeout_s: float = 5.0

    # ── Follow-up scheduler ──────────────────────────────────────────────
    scan_enabled: bool = True
    scan_interval_s: int = 3600
    # Days after a declined-service follow-up is created before it becomes
    # "due" (a good window to let the customer think it over). Used as the
    # default follow_up_at when none is supplied.
    followup_lead_days: int = 7


settings = Settings()
