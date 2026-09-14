"""SQLite persistence for supplier-invoice duplicate exceptions.

The module records invoice facts, deterministic duplicate comparisons, a
controller review decision, and an audit trail. It cannot post accounting
entries, change vendor banking details, or release payment.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from datetime import UTC, datetime
from pathlib import Path

VALID_REVIEW_DECISIONS = {"confirmed_duplicate", "not_duplicate", "needs_information"}


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


_SCHEMA = """
CREATE TABLE IF NOT EXISTS supplier_invoices (
    id              TEXT PRIMARY KEY,
    vendor_name     TEXT NOT NULL,
    vendor_key      TEXT NOT NULL,
    invoice_number  TEXT NOT NULL,
    invoice_key     TEXT NOT NULL,
    po_number       TEXT NOT NULL DEFAULT '',
    po_key           TEXT NOT NULL DEFAULT '',
    amount_cents    INTEGER NOT NULL,
    currency        TEXT NOT NULL DEFAULT 'CAD',
    invoice_date    TEXT NOT NULL DEFAULT '',
    received_at     TEXT NOT NULL,
    source_ref      TEXT NOT NULL,
    source_type     TEXT NOT NULL DEFAULT 'manual',
    created_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS invoice_exception_cases (
    id                 TEXT PRIMARY KEY,
    invoice_id         TEXT NOT NULL,
    status             TEXT NOT NULL,
    classification     TEXT NOT NULL,
    confidence         REAL NOT NULL,
    matched_invoice_id TEXT NOT NULL DEFAULT '',
    matched_fields     TEXT NOT NULL DEFAULT '[]',
    summary            TEXT NOT NULL,
    required_approval_role TEXT NOT NULL DEFAULT 'Controller',
    review_decision    TEXT NOT NULL DEFAULT '',
    reviewer           TEXT NOT NULL DEFAULT '',
    review_note        TEXT NOT NULL DEFAULT '',
    created_at         TEXT NOT NULL,
    updated_at         TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS invoice_exception_audit (
    id        TEXT PRIMARY KEY,
    case_id   TEXT NOT NULL,
    ts        TEXT NOT NULL,
    event     TEXT NOT NULL,
    detail    TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_si_vendor_invoice
    ON supplier_invoices(vendor_key, invoice_key);
CREATE INDEX IF NOT EXISTS idx_si_vendor_po_amount
    ON supplier_invoices(vendor_key, po_key, amount_cents);
CREATE INDEX IF NOT EXISTS idx_ie_status ON invoice_exception_cases(status);
CREATE INDEX IF NOT EXISTS idx_ie_audit ON invoice_exception_audit(case_id);
"""


class InvoiceExceptionStore:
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
            raise RuntimeError("invoice exception store not opened")
        return self._conn

    def prior_candidates(self, invoice: dict) -> list[dict]:
        with self._lock:
            rows = self.conn.execute(
                """SELECT * FROM supplier_invoices
                   WHERE vendor_key=? AND (
                       invoice_key=? OR
                       (po_key<>'' AND po_key=? AND amount_cents=?)
                   ) ORDER BY created_at DESC""",
                (invoice["vendor_key"], invoice["invoice_key"], invoice["po_key"],
                 invoice["amount_cents"]),
            ).fetchall()
        return [_invoice_dict(row) for row in rows]

    def create_invoice_and_case(self, invoice: dict, comparison: dict) -> dict:
        invoice_id = _id("inv")
        case_id = _id("iex")
        now = _now()
        with self._lock:
            self.conn.execute(
                """INSERT INTO supplier_invoices
                   (id, vendor_name, vendor_key, invoice_number, invoice_key,
                    po_number, po_key, amount_cents, currency, invoice_date,
                    received_at, source_ref, source_type, created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (invoice_id, invoice["vendor_name"], invoice["vendor_key"],
                 invoice["invoice_number"], invoice["invoice_key"],
                 invoice["po_number"], invoice["po_key"], invoice["amount_cents"],
                 invoice["currency"], invoice["invoice_date"], invoice["received_at"],
                 invoice["source_ref"], invoice["source_type"], now),
            )
            self.conn.execute(
                """INSERT INTO invoice_exception_cases
                   (id, invoice_id, status, classification, confidence,
                    matched_invoice_id, matched_fields, summary,
                    required_approval_role, created_at, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                (case_id, invoice_id, comparison["status"], comparison["classification"],
                 comparison["confidence"], comparison.get("matched_invoice_id", ""),
                 json.dumps(comparison.get("matched_fields", [])), comparison["summary"],
                 "Controller", now, now),
            )
            self.conn.execute(
                """INSERT INTO invoice_exception_audit
                   (id, case_id, ts, event, detail) VALUES (?,?,?,?,?)""",
                (_id("iea"), case_id, now, "analyzed", comparison["classification"]),
            )
            self.conn.commit()
        return self.get_case(case_id)  # type: ignore[return-value]

    def get_case(self, case_id: str) -> dict | None:
        with self._lock:
            row = self.conn.execute(
                """SELECT c.*, i.vendor_name, i.invoice_number, i.po_number,
                          i.amount_cents, i.currency, i.invoice_date, i.received_at,
                          i.source_ref, i.source_type
                   FROM invoice_exception_cases c
                   JOIN supplier_invoices i ON i.id=c.invoice_id
                   WHERE c.id=?""",
                (case_id,),
            ).fetchone()
            if not row:
                return None
            result = _case_dict(row)
            match_id = result["matched_invoice_id"]
            if match_id:
                match = self.conn.execute(
                    "SELECT * FROM supplier_invoices WHERE id=?", (match_id,)
                ).fetchone()
                result["matched_invoice"] = _invoice_dict(match) if match else None
            else:
                result["matched_invoice"] = None
            result["audit"] = [
                dict(record) for record in self.conn.execute(
                    "SELECT id, ts, event, detail FROM invoice_exception_audit "
                    "WHERE case_id=? ORDER BY ts", (case_id,)
                ).fetchall()
            ]
        return result

    def list_cases(self, status: str | None = None) -> list[dict]:
        query = "SELECT id FROM invoice_exception_cases"
        args: tuple[str, ...] = ()
        if status:
            query += " WHERE status=?"
            args = (status,)
        query += " ORDER BY created_at DESC"
        with self._lock:
            ids = [row["id"] for row in self.conn.execute(query, args).fetchall()]
        return [case for case_id in ids if (case := self.get_case(case_id)) is not None]

    def review(self, case_id: str, *, decision: str, reviewer: str, note: str = "") -> dict | None:
        if decision not in VALID_REVIEW_DECISIONS:
            raise ValueError("invalid review decision")
        now = _now()
        status = "reviewed" if decision != "needs_information" else "needs_information"
        with self._lock:
            exists = self.conn.execute(
                "SELECT 1 FROM invoice_exception_cases WHERE id=?", (case_id,)
            ).fetchone()
            if not exists:
                return None
            self.conn.execute(
                """UPDATE invoice_exception_cases
                   SET status=?, review_decision=?, reviewer=?, review_note=?, updated_at=?
                   WHERE id=?""",
                (status, decision, reviewer, note, now, case_id),
            )
            self.conn.execute(
                """INSERT INTO invoice_exception_audit
                   (id, case_id, ts, event, detail) VALUES (?,?,?,?,?)""",
                (_id("iea"), case_id, now, "controller_reviewed",
                 f"{decision} by {reviewer}: {note}".strip()),
            )
            self.conn.commit()
        return self.get_case(case_id)

    def summary(self) -> dict:
        with self._lock:
            total = self.conn.execute("SELECT COUNT(*) FROM invoice_exception_cases").fetchone()[0]
            review_required = self.conn.execute(
                "SELECT COUNT(*) FROM invoice_exception_cases WHERE status='review_required'"
            ).fetchone()[0]
            duplicates = self.conn.execute(
                """SELECT COUNT(*) FROM invoice_exception_cases
                   WHERE classification IN ('exact_duplicate','probable_duplicate','conflicting_duplicate')"""
            ).fetchone()[0]
        return {"total": total, "review_required": review_required, "duplicate_flags": duplicates}


def _invoice_dict(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"], "vendor_name": row["vendor_name"],
        "invoice_number": row["invoice_number"], "po_number": row["po_number"],
        "amount_cents": row["amount_cents"], "currency": row["currency"],
        "invoice_date": row["invoice_date"], "received_at": row["received_at"],
        "source_ref": row["source_ref"], "source_type": row["source_type"],
    }


def _case_dict(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"], "invoice_id": row["invoice_id"], "status": row["status"],
        "classification": row["classification"], "confidence": row["confidence"],
        "matched_invoice_id": row["matched_invoice_id"],
        "matched_fields": json.loads(row["matched_fields"]), "summary": row["summary"],
        "required_approval_role": row["required_approval_role"],
        "review_decision": row["review_decision"], "reviewer": row["reviewer"],
        "review_note": row["review_note"], "vendor_name": row["vendor_name"],
        "invoice_number": row["invoice_number"], "po_number": row["po_number"],
        "amount_cents": row["amount_cents"], "currency": row["currency"],
        "invoice_date": row["invoice_date"], "received_at": row["received_at"],
        "source_ref": row["source_ref"], "source_type": row["source_type"],
        "created_at": row["created_at"], "updated_at": row["updated_at"],
    }

