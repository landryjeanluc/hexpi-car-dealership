"""SQLite persistence for the Deal Disclosure Checker module.

A deal-check = one used-vehicle deal's disclosure checklist for a chosen
jurisdiction: the vehicle/customer, the list of disclosure items (each
present / missing / n-a), and an audit trail. Items are stored as JSON on the
row (a small fixed set per deal). Own database file.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

VALID_STATUS = {"open", "closed"}
VALID_ITEM_STATUS = {"pending", "present", "missing", "na"}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


_SCHEMA = """
CREATE TABLE IF NOT EXISTS dealchecks (
    id             TEXT PRIMARY KEY,
    jurisdiction   TEXT NOT NULL DEFAULT 'GENERAL',
    status         TEXT NOT NULL DEFAULT 'open',
    customer_name  TEXT NOT NULL DEFAULT '',
    vehicle_year   INTEGER,
    vehicle_make   TEXT NOT NULL DEFAULT '',
    vehicle_model  TEXT NOT NULL DEFAULT '',
    vehicle_vin    TEXT NOT NULL DEFAULT '',
    stock_number   TEXT NOT NULL DEFAULT '',
    items          TEXT NOT NULL DEFAULT '[]',
    notes          TEXT NOT NULL DEFAULT '',
    source         TEXT NOT NULL DEFAULT 'manual',
    source_email_uid TEXT NOT NULL DEFAULT '',
    source_subject TEXT NOT NULL DEFAULT '',
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS dealcheck_audit (
    id           TEXT PRIMARY KEY,
    dealcheck_id TEXT NOT NULL,
    ts           TEXT NOT NULL,
    event        TEXT NOT NULL,
    detail       TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_dc_status ON dealchecks(status);
CREATE INDEX IF NOT EXISTS idx_dc_uid ON dealchecks(source_email_uid);
CREATE INDEX IF NOT EXISTS idx_dc_audit ON dealcheck_audit(dealcheck_id);
"""


def missing_required(items: list[dict]) -> int:
    """Required items not yet satisfied (present or n-a counts as satisfied)."""
    return sum(1 for it in items
               if it.get("required") and it.get("status") not in ("present", "na"))


class DealCheckStore:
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
            raise RuntimeError("dealcheck store not opened")
        return self._conn

    # ── create / dedupe ──────────────────────────────────────────────────
    def find_by_email_uid(self, uid: str) -> dict | None:
        if not uid:
            return None
        with self._lock:
            row = self.conn.execute("SELECT id FROM dealchecks WHERE source_email_uid=?", (uid,)).fetchone()
        return self.get_check(row["id"]) if row else None

    def create_check(self, fields: dict, items: list[dict], *, audit_event: str = "created") -> dict:
        did = _id("dc")
        now = _now()
        # Give each item a stable id + default status.
        seeded = []
        for it in items:
            seeded.append({
                "id": _id("it"), "code": it.get("code", ""), "label": it.get("label", ""),
                "category": it.get("category", ""), "required": bool(it.get("required")),
                "status": it.get("status", "pending"), "note": it.get("note", ""),
            })
        with self._lock:
            self.conn.execute(
                """INSERT INTO dealchecks
                   (id, jurisdiction, status, customer_name, vehicle_year, vehicle_make,
                    vehicle_model, vehicle_vin, stock_number, items, notes, source,
                    source_email_uid, source_subject, created_at, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (did, fields.get("jurisdiction", "GENERAL"), "open",
                 fields.get("customer_name", ""), _int_or_none(fields.get("vehicle_year")),
                 fields.get("vehicle_make", ""), fields.get("vehicle_model", ""),
                 fields.get("vehicle_vin", ""), fields.get("stock_number", ""),
                 json.dumps(seeded), fields.get("notes", ""), fields.get("source", "manual"),
                 fields.get("source_email_uid", ""), fields.get("source_subject", ""), now, now))
            self.conn.execute(
                "INSERT INTO dealcheck_audit (id, dealcheck_id, ts, event, detail) VALUES (?,?,?,?,?)",
                (_id("da"), did, now, audit_event, fields.get("jurisdiction", "GENERAL")))
            self.conn.commit()
        return self.get_check(did)  # type: ignore[return-value]

    # ── reads ────────────────────────────────────────────────────────────
    def get_check(self, did: str) -> dict | None:
        with self._lock:
            row = self.conn.execute("SELECT * FROM dealchecks WHERE id=?", (did,)).fetchone()
            if not row:
                return None
            d = _check_dict(row)
            d["audit"] = [
                _audit_dict(r) for r in self.conn.execute(
                    "SELECT * FROM dealcheck_audit WHERE dealcheck_id=? ORDER BY ts", (did,)).fetchall()
            ]
        return d

    def list_checks(self, *, status: str | None = None) -> list[dict]:
        q = "SELECT * FROM dealchecks"
        args: tuple = ()
        if status:
            q += " WHERE status=?"
            args = (status,)
        q += " ORDER BY (status='closed'), created_at DESC"
        with self._lock:
            rows = self.conn.execute(q, args).fetchall()
            out = []
            for r in rows:
                d = _check_dict(r)
                d["missing_required"] = missing_required(d["items"])
                d["item_count"] = len(d["items"])
                out.append(d)
        return out

    def update_check(self, did: str, fields: dict, *, audit_event: str | None = None,
                     audit_detail: str = "") -> dict | None:
        cols = {"customer_name", "vehicle_make", "vehicle_model", "vehicle_vin",
                "stock_number", "notes"}
        sets, args = [], []
        for k, v in fields.items():
            if v is None:
                continue
            if k in cols:
                sets.append(f"{k}=?"); args.append(str(v))
            elif k == "vehicle_year":
                sets.append("vehicle_year=?"); args.append(_int_or_none(v))
            elif k == "status" and v in VALID_STATUS:
                sets.append("status=?"); args.append(v)
        if sets:
            sets.append("updated_at=?"); args.append(_now()); args.append(did)
            with self._lock:
                self.conn.execute(f"UPDATE dealchecks SET {', '.join(sets)} WHERE id=?", args)
                self.conn.commit()
        if audit_event:
            self.add_audit(did, audit_event, audit_detail)
        return self.get_check(did)

    def set_item(self, did: str, item_id: str, *, status: str, note: str | None = None) -> dict | None:
        if status not in VALID_ITEM_STATUS:
            status = "pending"
        with self._lock:
            row = self.conn.execute("SELECT items FROM dealchecks WHERE id=?", (did,)).fetchone()
            if not row:
                return None
            items = _loads(row["items"], [])
            label = ""
            for it in items:
                if it.get("id") == item_id:
                    it["status"] = status
                    if note is not None:
                        it["note"] = note
                    label = it.get("label", "")
                    break
            self.conn.execute("UPDATE dealchecks SET items=?, updated_at=? WHERE id=?",
                              (json.dumps(items), _now(), did))
            self.conn.execute(
                "INSERT INTO dealcheck_audit (id, dealcheck_id, ts, event, detail) VALUES (?,?,?,?,?)",
                (_id("da"), did, _now(), "item_set", f"{label}: {status}"))
            self.conn.commit()
        return self.get_check(did)

    def add_audit(self, did: str, event: str, detail: str = "") -> None:
        with self._lock:
            self.conn.execute(
                "INSERT INTO dealcheck_audit (id, dealcheck_id, ts, event, detail) VALUES (?,?,?,?,?)",
                (_id("da"), did, _now(), event, detail))
            self.conn.commit()

    # ── summary ──────────────────────────────────────────────────────────
    def summary(self) -> dict:
        with self._lock:
            rows = self.conn.execute("SELECT status, items FROM dealchecks").fetchall()
        open_count = 0
        open_with_gaps = 0
        for r in rows:
            if r["status"] == "open":
                open_count += 1
                if missing_required(_loads(r["items"], [])) > 0:
                    open_with_gaps += 1
        return {"total": len(rows), "open": open_count, "open_with_gaps": open_with_gaps}


# ── helpers ─────────────────────────────────────────────────────────────────
def _int_or_none(v):
    if v is None or v == "":
        return None
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _check_dict(r: sqlite3.Row) -> dict:
    return {
        "id": r["id"], "jurisdiction": r["jurisdiction"], "status": r["status"],
        "customer_name": r["customer_name"], "vehicle_year": r["vehicle_year"],
        "vehicle_make": r["vehicle_make"], "vehicle_model": r["vehicle_model"],
        "vehicle_vin": r["vehicle_vin"], "stock_number": r["stock_number"],
        "items": _loads(r["items"], []), "notes": r["notes"],
        "source": r["source"], "source_subject": r["source_subject"],
        "created_at": r["created_at"], "updated_at": r["updated_at"],
    }


def _audit_dict(r: sqlite3.Row) -> dict:
    return {"id": r["id"], "ts": r["ts"], "event": r["event"], "detail": r["detail"]}


def _loads(s: str, default):
    try:
        return json.loads(s)
    except (json.JSONDecodeError, TypeError):
        return default
