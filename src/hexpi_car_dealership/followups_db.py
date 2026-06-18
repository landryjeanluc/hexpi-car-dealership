"""SQLite persistence for the Service Follow-up / Fixed-Ops module.

A follow-up = one customer's declined/recommended service worth chasing: the
customer + vehicle + RO header, the declined line items (with prices), a timed
`follow_up_at`, a drafted outreach message, and an audit log. The estimated
value is the sum of declined line items — the revenue in the pipeline.
"""
from __future__ import annotations

import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

VALID_STATUS = {"new", "scheduled", "contacted", "booked", "closed"}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


_SCHEMA = """
CREATE TABLE IF NOT EXISTS followups (
    id              TEXT PRIMARY KEY,
    source          TEXT NOT NULL DEFAULT 'manual',
    status          TEXT NOT NULL DEFAULT 'new',
    customer_name   TEXT NOT NULL DEFAULT '',
    customer_email  TEXT NOT NULL DEFAULT '',
    customer_phone  TEXT NOT NULL DEFAULT '',
    vehicle         TEXT NOT NULL DEFAULT '',
    vin             TEXT NOT NULL DEFAULT '',
    ro_number       TEXT NOT NULL DEFAULT '',
    service_advisor TEXT NOT NULL DEFAULT '',
    summary         TEXT NOT NULL DEFAULT '',
    estimated_value REAL NOT NULL DEFAULT 0,
    follow_up_at    TEXT NOT NULL DEFAULT '',
    outreach_draft  TEXT NOT NULL DEFAULT '',
    notes           TEXT NOT NULL DEFAULT '',
    due_notified    INTEGER NOT NULL DEFAULT 0,
    source_email_uid TEXT NOT NULL DEFAULT '',
    source_subject  TEXT NOT NULL DEFAULT '',
    source_from     TEXT NOT NULL DEFAULT '',
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS declined_services (
    id          TEXT PRIMARY KEY,
    followup_id TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    price       REAL NOT NULL DEFAULT 0,
    urgency     TEXT NOT NULL DEFAULT '',
    booked      INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS followup_audit (
    id          TEXT PRIMARY KEY,
    followup_id TEXT NOT NULL,
    ts          TEXT NOT NULL,
    event       TEXT NOT NULL,
    detail      TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_fu_status ON followups(status);
CREATE INDEX IF NOT EXISTS idx_fu_uid ON followups(source_email_uid);
CREATE INDEX IF NOT EXISTS idx_ds_fu ON declined_services(followup_id);
CREATE INDEX IF NOT EXISTS idx_fa_fu ON followup_audit(followup_id);
"""

_TEXT_FIELDS = {
    "customer_name", "customer_email", "customer_phone", "vehicle", "vin",
    "ro_number", "service_advisor", "summary", "outreach_draft", "notes",
    "follow_up_at",
}


class FollowupStore:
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
            raise RuntimeError("followup store not opened")
        return self._conn

    # ── create / dedupe ──────────────────────────────────────────────────
    def find_by_email_uid(self, uid: str) -> dict | None:
        if not uid:
            return None
        with self._lock:
            row = self.conn.execute(
                "SELECT id FROM followups WHERE source_email_uid=?", (uid,)).fetchone()
        return self.get_followup(row["id"]) if row else None

    def create_followup(self, fields: dict, *, declined: list[dict] | None = None,
                        audit_event: str = "created") -> dict:
        fid = _id("fu")
        now = _now()
        declined = declined or []
        est = round(sum(float(d.get("price") or 0) for d in declined), 2)
        with self._lock:
            self.conn.execute(
                """INSERT INTO followups
                   (id, source, status, customer_name, customer_email, customer_phone,
                    vehicle, vin, ro_number, service_advisor, summary, estimated_value,
                    follow_up_at, outreach_draft, notes, source_email_uid,
                    source_subject, source_from, created_at, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (fid, fields.get("source", "manual"), fields.get("status", "new"),
                 fields.get("customer_name", ""), fields.get("customer_email", ""),
                 fields.get("customer_phone", ""), fields.get("vehicle", ""),
                 fields.get("vin", ""), fields.get("ro_number", ""),
                 fields.get("service_advisor", ""), fields.get("summary", ""),
                 est, fields.get("follow_up_at", ""),
                 fields.get("outreach_draft", ""), fields.get("notes", ""),
                 fields.get("source_email_uid", ""), fields.get("source_subject", ""),
                 fields.get("source_from", ""), now, now),
            )
            for d in declined:
                self.conn.execute(
                    "INSERT INTO declined_services (id, followup_id, description, price, urgency) VALUES (?,?,?,?,?)",
                    (_id("ds"), fid, d.get("description", ""),
                     float(d.get("price") or 0), d.get("urgency", "")))
            self.conn.execute(
                "INSERT INTO followup_audit (id, followup_id, ts, event, detail) VALUES (?,?,?,?,?)",
                (_id("au"), fid, now, audit_event, fields.get("source", "manual")))
            self.conn.commit()
        return self.get_followup(fid)  # type: ignore[return-value]

    # ── reads ────────────────────────────────────────────────────────────
    def get_followup(self, fid: str) -> dict | None:
        with self._lock:
            row = self.conn.execute("SELECT * FROM followups WHERE id=?", (fid,)).fetchone()
            if not row:
                return None
            d = _followup_dict(row)
            d["declined_services"] = [
                _declined_dict(r) for r in self.conn.execute(
                    "SELECT * FROM declined_services WHERE followup_id=?", (fid,)).fetchall()
            ]
            d["audit"] = [
                _audit_dict(r) for r in self.conn.execute(
                    "SELECT * FROM followup_audit WHERE followup_id=? ORDER BY ts", (fid,)).fetchall()
            ]
        return d

    def list_followups(self, *, status: str | None = None) -> list[dict]:
        q = "SELECT * FROM followups"
        args: tuple = ()
        if status:
            q += " WHERE status=?"
            args = (status,)
        # Open items first, soonest follow-up first.
        q += " ORDER BY (status IN ('booked','closed')), follow_up_at, created_at"
        with self._lock:
            rows = self.conn.execute(q, args).fetchall()
            out = []
            for r in rows:
                d = _followup_dict(r)
                d["declined_count"] = self.conn.execute(
                    "SELECT COUNT(*) c FROM declined_services WHERE followup_id=?",
                    (r["id"],)).fetchone()["c"]
                out.append(d)
        return out

    def update_followup(self, fid: str, fields: dict, *, audit_event: str | None = None,
                       audit_detail: str = "") -> dict | None:
        sets, args = [], []
        for k, v in fields.items():
            if v is None:
                continue
            if k in _TEXT_FIELDS:
                sets.append(f"{k}=?"); args.append(str(v))
                if k == "follow_up_at":
                    # New follow-up time → re-arm the due notification.
                    sets.append("due_notified=?"); args.append(0)
            elif k == "status" and v in VALID_STATUS:
                sets.append("status=?"); args.append(v)
        if sets:
            sets.append("updated_at=?"); args.append(_now()); args.append(fid)
            with self._lock:
                self.conn.execute(f"UPDATE followups SET {', '.join(sets)} WHERE id=?", args)
                self.conn.commit()
        if audit_event:
            self.add_audit(fid, audit_event, audit_detail)
        return self.get_followup(fid)

    def add_audit(self, fid: str, event: str, detail: str = "") -> None:
        with self._lock:
            self.conn.execute(
                "INSERT INTO followup_audit (id, followup_id, ts, event, detail) VALUES (?,?,?,?,?)",
                (_id("au"), fid, _now(), event, detail))
            self.conn.commit()

    def mark_due_notified(self, fid: str) -> None:
        with self._lock:
            self.conn.execute("UPDATE followups SET due_notified=1 WHERE id=?", (fid,))
            self.conn.commit()

    def due_followups(self, *, now: datetime | None = None) -> list[dict]:
        """Open follow-ups whose follow_up_at has arrived and that haven't been
        nudged yet."""
        now = now or datetime.now(timezone.utc)
        out = []
        with self._lock:
            rows = self.conn.execute(
                "SELECT * FROM followups WHERE status IN ('new','scheduled') AND due_notified=0").fetchall()
        for r in rows:
            fa = r["follow_up_at"]
            if not fa:
                continue
            try:
                if datetime.fromisoformat(fa) <= now:
                    out.append(_followup_dict(r))
            except ValueError:
                continue
        return out

    # ── summary ──────────────────────────────────────────────────────────
    def summary(self, *, now: datetime | None = None) -> dict:
        now = now or datetime.now(timezone.utc)
        with self._lock:
            rows = self.conn.execute(
                "SELECT status, estimated_value, follow_up_at FROM followups").fetchall()
        by_status: dict[str, int] = {}
        open_value = 0.0
        won_value = 0.0
        due_now = 0
        for r in rows:
            by_status[r["status"]] = by_status.get(r["status"], 0) + 1
            if r["status"] == "booked":
                won_value += float(r["estimated_value"] or 0)
            elif r["status"] not in ("closed",):
                open_value += float(r["estimated_value"] or 0)
                fa = r["follow_up_at"]
                if fa:
                    try:
                        if datetime.fromisoformat(fa) <= now:
                            due_now += 1
                    except ValueError:
                        pass
        return {
            "total": len(rows), "by_status": by_status,
            "open_value": round(open_value, 2), "won_value": round(won_value, 2),
            "due_now": due_now,
        }


# ── row → dict ─────────────────────────────────────────────────────────────
def _followup_dict(r: sqlite3.Row) -> dict:
    return {
        "id": r["id"], "source": r["source"], "status": r["status"],
        "customer_name": r["customer_name"], "customer_email": r["customer_email"],
        "customer_phone": r["customer_phone"], "vehicle": r["vehicle"],
        "vin": r["vin"], "ro_number": r["ro_number"],
        "service_advisor": r["service_advisor"], "summary": r["summary"],
        "estimated_value": float(r["estimated_value"] or 0),
        "follow_up_at": r["follow_up_at"], "outreach_draft": r["outreach_draft"],
        "notes": r["notes"], "source_subject": r["source_subject"],
        "source_from": r["source_from"],
        "created_at": r["created_at"], "updated_at": r["updated_at"],
    }


def _declined_dict(r: sqlite3.Row) -> dict:
    return {"id": r["id"], "description": r["description"],
            "price": float(r["price"] or 0), "urgency": r["urgency"],
            "booked": bool(r["booked"])}


def _audit_dict(r: sqlite3.Row) -> dict:
    return {"id": r["id"], "ts": r["ts"], "event": r["event"], "detail": r["detail"]}
