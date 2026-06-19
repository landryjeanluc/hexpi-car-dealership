"""SQLite persistence for the Lead & Trade-in Desk module.

A lead = one inbound sales or trade-in inquiry: customer, source platform, the
vehicle of interest (sales) or the trade vehicle (year/make/model/trim/mileage/
VIN/condition), a list of still-missing fields, a drafted first reply, a timed
follow-up, and an audit trail. Own database file.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

VALID_KIND = {"sales", "trade_in"}
VALID_STATUS = {"new", "responded", "working", "appointment", "won", "lost"}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


_SCHEMA = """
CREATE TABLE IF NOT EXISTS leads (
    id              TEXT PRIMARY KEY,
    kind            TEXT NOT NULL DEFAULT 'sales',
    source          TEXT NOT NULL DEFAULT 'manual',
    platform        TEXT NOT NULL DEFAULT 'other',
    status          TEXT NOT NULL DEFAULT 'new',
    customer_name   TEXT NOT NULL DEFAULT '',
    customer_email  TEXT NOT NULL DEFAULT '',
    customer_phone  TEXT NOT NULL DEFAULT '',
    vehicle_interest TEXT NOT NULL DEFAULT '',
    trade_year      INTEGER,
    trade_make      TEXT NOT NULL DEFAULT '',
    trade_model     TEXT NOT NULL DEFAULT '',
    trade_trim      TEXT NOT NULL DEFAULT '',
    trade_mileage   INTEGER,
    trade_vin       TEXT NOT NULL DEFAULT '',
    trade_condition TEXT NOT NULL DEFAULT '',
    missing_info    TEXT NOT NULL DEFAULT '[]',
    reply_draft     TEXT NOT NULL DEFAULT '',
    notes           TEXT NOT NULL DEFAULT '',
    assigned_to     TEXT NOT NULL DEFAULT '',
    follow_up_at    TEXT NOT NULL DEFAULT '',
    due_notified    INTEGER NOT NULL DEFAULT 0,
    source_email_uid TEXT NOT NULL DEFAULT '',
    source_subject  TEXT NOT NULL DEFAULT '',
    source_from     TEXT NOT NULL DEFAULT '',
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS lead_audit (
    id       TEXT PRIMARY KEY,
    lead_id  TEXT NOT NULL,
    ts       TEXT NOT NULL,
    event    TEXT NOT NULL,
    detail   TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_lead_status ON leads(status);
CREATE INDEX IF NOT EXISTS idx_lead_uid ON leads(source_email_uid);
CREATE INDEX IF NOT EXISTS idx_lead_audit ON lead_audit(lead_id);
"""

_TEXT_FIELDS = {
    "customer_name", "customer_email", "customer_phone", "vehicle_interest",
    "trade_make", "trade_model", "trade_trim", "trade_vin", "trade_condition",
    "reply_draft", "notes", "assigned_to", "follow_up_at",
}
_INT_FIELDS = {"trade_year", "trade_mileage"}


class LeadStore:
    def __init__(self, path: str):
        self.path = Path(path)
        self._lock = threading.RLock()
        self._conn: sqlite3.Connection | None = None

    def open(self) -> None:
        if self.path.parent and str(self.path.parent) not in ("", "."):
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(_SCHEMA)
        self._conn.commit()

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None

    @property
    def conn(self) -> sqlite3.Connection:
        if self._conn is None:
            raise RuntimeError("lead store not opened")
        return self._conn

    # ── create / dedupe ──────────────────────────────────────────────────
    def find_by_email_uid(self, uid: str) -> dict | None:
        if not uid:
            return None
        with self._lock:
            row = self.conn.execute("SELECT id FROM leads WHERE source_email_uid=?", (uid,)).fetchone()
        return self.get_lead(row["id"]) if row else None

    def create_lead(self, fields: dict, *, audit_event: str = "created") -> dict:
        lid = _id("lead")
        now = _now()
        kind = fields.get("kind", "sales")
        with self._lock:
            self.conn.execute(
                """INSERT INTO leads
                   (id, kind, source, platform, status, customer_name, customer_email,
                    customer_phone, vehicle_interest, trade_year, trade_make, trade_model,
                    trade_trim, trade_mileage, trade_vin, trade_condition, missing_info,
                    reply_draft, notes, assigned_to, follow_up_at, source_email_uid,
                    source_subject, source_from, created_at, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (lid, kind if kind in VALID_KIND else "sales",
                 fields.get("source", "manual"), fields.get("platform", "other"),
                 fields.get("status", "new"), fields.get("customer_name", ""),
                 fields.get("customer_email", ""), fields.get("customer_phone", ""),
                 fields.get("vehicle_interest", ""), _int_or_none(fields.get("trade_year")),
                 fields.get("trade_make", ""), fields.get("trade_model", ""),
                 fields.get("trade_trim", ""), _int_or_none(fields.get("trade_mileage")),
                 fields.get("trade_vin", ""), fields.get("trade_condition", ""),
                 json.dumps(fields.get("missing_info", [])), fields.get("reply_draft", ""),
                 fields.get("notes", ""), fields.get("assigned_to", ""),
                 fields.get("follow_up_at", ""), fields.get("source_email_uid", ""),
                 fields.get("source_subject", ""), fields.get("source_from", ""), now, now))
            self.conn.execute(
                "INSERT INTO lead_audit (id, lead_id, ts, event, detail) VALUES (?,?,?,?,?)",
                (_id("la"), lid, now, audit_event, fields.get("source", "manual")))
            self.conn.commit()
        return self.get_lead(lid)  # type: ignore[return-value]

    # ── reads ────────────────────────────────────────────────────────────
    def get_lead(self, lid: str) -> dict | None:
        with self._lock:
            row = self.conn.execute("SELECT * FROM leads WHERE id=?", (lid,)).fetchone()
            if not row:
                return None
            d = _lead_dict(row)
            d["audit"] = [
                _audit_dict(r) for r in self.conn.execute(
                    "SELECT * FROM lead_audit WHERE lead_id=? ORDER BY ts", (lid,)).fetchall()
            ]
        return d

    def list_leads(self, *, kind: str | None = None, status: str | None = None) -> list[dict]:
        q = "SELECT * FROM leads"
        clauses, args = [], []
        if kind:
            clauses.append("kind=?"); args.append(kind)
        if status:
            clauses.append("status=?"); args.append(status)
        if clauses:
            q += " WHERE " + " AND ".join(clauses)
        q += " ORDER BY (status IN ('won','lost')), follow_up_at, created_at DESC"
        with self._lock:
            rows = self.conn.execute(q, args).fetchall()
        return [_lead_dict(r) for r in rows]

    def update_lead(self, lid: str, fields: dict, *, audit_event: str | None = None,
                    audit_detail: str = "") -> dict | None:
        sets, args = [], []
        for k, v in fields.items():
            if v is None:
                continue
            if k in _TEXT_FIELDS:
                sets.append(f"{k}=?"); args.append(str(v))
                if k == "follow_up_at":
                    sets.append("due_notified=?"); args.append(0)
            elif k in _INT_FIELDS:
                sets.append(f"{k}=?"); args.append(_int_or_none(v))
            elif k == "status" and v in VALID_STATUS:
                sets.append("status=?"); args.append(v)
            elif k == "kind" and v in VALID_KIND:
                sets.append("kind=?"); args.append(v)
            elif k == "missing_info" and isinstance(v, list):
                sets.append("missing_info=?"); args.append(json.dumps(v))
        if sets:
            sets.append("updated_at=?"); args.append(_now()); args.append(lid)
            with self._lock:
                self.conn.execute(f"UPDATE leads SET {', '.join(sets)} WHERE id=?", args)
                self.conn.commit()
        if audit_event:
            self.add_audit(lid, audit_event, audit_detail)
        return self.get_lead(lid)

    def add_audit(self, lid: str, event: str, detail: str = "") -> None:
        with self._lock:
            self.conn.execute(
                "INSERT INTO lead_audit (id, lead_id, ts, event, detail) VALUES (?,?,?,?,?)",
                (_id("la"), lid, _now(), event, detail))
            self.conn.commit()

    def mark_due_notified(self, lid: str) -> None:
        with self._lock:
            self.conn.execute("UPDATE leads SET due_notified=1 WHERE id=?", (lid,))
            self.conn.commit()

    def due_leads(self, *, now: datetime | None = None) -> list[dict]:
        now = now or datetime.now(timezone.utc)
        out = []
        with self._lock:
            rows = self.conn.execute(
                "SELECT * FROM leads WHERE status IN ('new','responded','working') "
                "AND due_notified=0").fetchall()
        for r in rows:
            fa = r["follow_up_at"]
            if not fa:
                continue
            try:
                if datetime.fromisoformat(fa) <= now:
                    out.append(_lead_dict(r))
            except ValueError:
                continue
        return out

    # ── summary ──────────────────────────────────────────────────────────
    def summary(self, *, now: datetime | None = None) -> dict:
        now = now or datetime.now(timezone.utc)
        with self._lock:
            rows = self.conn.execute("SELECT kind, status, follow_up_at FROM leads").fetchall()
        by_kind: dict[str, int] = {}
        by_status: dict[str, int] = {}
        open_count = due_now = 0
        for r in rows:
            by_kind[r["kind"]] = by_kind.get(r["kind"], 0) + 1
            by_status[r["status"]] = by_status.get(r["status"], 0) + 1
            if r["status"] not in ("won", "lost"):
                open_count += 1
                fa = r["follow_up_at"]
                if fa:
                    try:
                        if datetime.fromisoformat(fa) <= now:
                            due_now += 1
                    except ValueError:
                        pass
        return {"total": len(rows), "open": open_count, "due_now": due_now,
                "by_kind": by_kind, "by_status": by_status}


# ── helpers ─────────────────────────────────────────────────────────────────
def _int_or_none(v) -> int | None:
    if v is None or v == "":
        return None
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _lead_dict(r: sqlite3.Row) -> dict:
    return {
        "id": r["id"], "kind": r["kind"], "source": r["source"], "platform": r["platform"],
        "status": r["status"], "customer_name": r["customer_name"],
        "customer_email": r["customer_email"], "customer_phone": r["customer_phone"],
        "vehicle_interest": r["vehicle_interest"],
        "trade_year": r["trade_year"], "trade_make": r["trade_make"],
        "trade_model": r["trade_model"], "trade_trim": r["trade_trim"],
        "trade_mileage": r["trade_mileage"], "trade_vin": r["trade_vin"],
        "trade_condition": r["trade_condition"],
        "missing_info": _loads(r["missing_info"], []),
        "reply_draft": r["reply_draft"], "notes": r["notes"],
        "assigned_to": r["assigned_to"], "follow_up_at": r["follow_up_at"],
        "source_subject": r["source_subject"], "source_from": r["source_from"],
        "created_at": r["created_at"], "updated_at": r["updated_at"],
    }


def _audit_dict(r: sqlite3.Row) -> dict:
    return {"id": r["id"], "ts": r["ts"], "event": r["event"], "detail": r["detail"]}


def _loads(s: str, default):
    try:
        return json.loads(s)
    except (json.JSONDecodeError, TypeError):
        return default
