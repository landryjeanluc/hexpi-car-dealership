"""SQLite persistence for the Review Desk module.

A review = one inbound customer review (from a platform notification email or
pasted manually): platform, reviewer, rating, text, department (sales/service),
sentiment, a drafted response, and an audit trail. Own database file.
"""
from __future__ import annotations

import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

VALID_STATUS = {"new", "drafted", "responded", "resolved"}
VALID_SENTIMENT = {"positive", "neutral", "negative", "unknown"}
VALID_DEPARTMENT = {"sales", "service", "parts", "other", "unknown"}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


_SCHEMA = """
CREATE TABLE IF NOT EXISTS reviews (
    id              TEXT PRIMARY KEY,
    source          TEXT NOT NULL DEFAULT 'manual',
    platform        TEXT NOT NULL DEFAULT 'other',
    reviewer_name   TEXT NOT NULL DEFAULT '',
    rating          INTEGER,
    review_text     TEXT NOT NULL DEFAULT '',
    department      TEXT NOT NULL DEFAULT 'unknown',
    sentiment       TEXT NOT NULL DEFAULT 'unknown',
    status          TEXT NOT NULL DEFAULT 'new',
    response_draft  TEXT NOT NULL DEFAULT '',
    response_posted INTEGER NOT NULL DEFAULT 0,
    notes           TEXT NOT NULL DEFAULT '',
    source_email_uid TEXT NOT NULL DEFAULT '',
    source_subject  TEXT NOT NULL DEFAULT '',
    source_from     TEXT NOT NULL DEFAULT '',
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS review_audit (
    id         TEXT PRIMARY KEY,
    review_id  TEXT NOT NULL,
    ts         TEXT NOT NULL,
    event      TEXT NOT NULL,
    detail     TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_rev_status ON reviews(status);
CREATE INDEX IF NOT EXISTS idx_rev_uid ON reviews(source_email_uid);
CREATE INDEX IF NOT EXISTS idx_rev_audit ON review_audit(review_id);
"""

_TEXT_FIELDS = {"reviewer_name", "review_text", "response_draft", "notes"}


class ReviewStore:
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
            raise RuntimeError("review store not opened")
        return self._conn

    # ── create / dedupe ──────────────────────────────────────────────────
    def find_by_email_uid(self, uid: str) -> dict | None:
        if not uid:
            return None
        with self._lock:
            row = self.conn.execute(
                "SELECT id FROM reviews WHERE source_email_uid=?", (uid,)).fetchone()
        return self.get_review(row["id"]) if row else None

    def create_review(self, fields: dict, *, audit_event: str = "created") -> dict:
        rid = _id("rev")
        now = _now()
        rating = fields.get("rating")
        try:
            rating = int(rating) if rating is not None and str(rating) != "" else None
        except (TypeError, ValueError):
            rating = None
        sentiment = fields.get("sentiment", "unknown")
        dept = fields.get("department", "unknown")
        with self._lock:
            self.conn.execute(
                """INSERT INTO reviews
                   (id, source, platform, reviewer_name, rating, review_text,
                    department, sentiment, status, response_draft, notes,
                    source_email_uid, source_subject, source_from, created_at, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (rid, fields.get("source", "manual"), fields.get("platform", "other"),
                 fields.get("reviewer_name", ""), rating, fields.get("review_text", ""),
                 dept if dept in VALID_DEPARTMENT else "unknown",
                 sentiment if sentiment in VALID_SENTIMENT else "unknown",
                 fields.get("status", "new"), fields.get("response_draft", ""),
                 fields.get("notes", ""), fields.get("source_email_uid", ""),
                 fields.get("source_subject", ""), fields.get("source_from", ""), now, now))
            self.conn.execute(
                "INSERT INTO review_audit (id, review_id, ts, event, detail) VALUES (?,?,?,?,?)",
                (_id("ra"), rid, now, audit_event, fields.get("source", "manual")))
            self.conn.commit()
        return self.get_review(rid)  # type: ignore[return-value]

    # ── reads ────────────────────────────────────────────────────────────
    def get_review(self, rid: str) -> dict | None:
        with self._lock:
            row = self.conn.execute("SELECT * FROM reviews WHERE id=?", (rid,)).fetchone()
            if not row:
                return None
            d = _review_dict(row)
            d["audit"] = [
                _audit_dict(r) for r in self.conn.execute(
                    "SELECT * FROM review_audit WHERE review_id=? ORDER BY ts", (rid,)).fetchall()
            ]
        return d

    def list_reviews(self, *, status: str | None = None, sentiment: str | None = None) -> list[dict]:
        q = "SELECT * FROM reviews"
        clauses, args = [], []
        if status:
            clauses.append("status=?"); args.append(status)
        if sentiment:
            clauses.append("sentiment=?"); args.append(sentiment)
        if clauses:
            q += " WHERE " + " AND ".join(clauses)
        # Unresponded + negative first, then newest.
        q += (" ORDER BY (status IN ('responded','resolved')), "
              "(sentiment='negative') DESC, created_at DESC")
        with self._lock:
            rows = self.conn.execute(q, args).fetchall()
        return [_review_dict(r) for r in rows]

    def update_review(self, rid: str, fields: dict, *, audit_event: str | None = None,
                      audit_detail: str = "") -> dict | None:
        sets, args = [], []
        for k, v in fields.items():
            if v is None:
                continue
            if k in _TEXT_FIELDS:
                sets.append(f"{k}=?"); args.append(str(v))
            elif k == "status" and v in VALID_STATUS:
                sets.append("status=?"); args.append(v)
            elif k == "department" and v in VALID_DEPARTMENT:
                sets.append("department=?"); args.append(v)
            elif k == "sentiment" and v in VALID_SENTIMENT:
                sets.append("sentiment=?"); args.append(v)
            elif k == "response_posted":
                sets.append("response_posted=?"); args.append(1 if v else 0)
        if sets:
            sets.append("updated_at=?"); args.append(_now()); args.append(rid)
            with self._lock:
                self.conn.execute(f"UPDATE reviews SET {', '.join(sets)} WHERE id=?", args)
                self.conn.commit()
        if audit_event:
            self.add_audit(rid, audit_event, audit_detail)
        return self.get_review(rid)

    def add_audit(self, rid: str, event: str, detail: str = "") -> None:
        with self._lock:
            self.conn.execute(
                "INSERT INTO review_audit (id, review_id, ts, event, detail) VALUES (?,?,?,?,?)",
                (_id("ra"), rid, _now(), event, detail))
            self.conn.commit()

    # ── summary ──────────────────────────────────────────────────────────
    def summary(self) -> dict:
        with self._lock:
            rows = self.conn.execute("SELECT status, sentiment, rating FROM reviews").fetchall()
        by_sentiment: dict[str, int] = {}
        awaiting = negatives_open = 0
        rating_sum = rating_n = 0
        for r in rows:
            by_sentiment[r["sentiment"]] = by_sentiment.get(r["sentiment"], 0) + 1
            if r["status"] not in ("responded", "resolved"):
                awaiting += 1
                if r["sentiment"] == "negative":
                    negatives_open += 1
            if r["rating"] is not None:
                rating_sum += int(r["rating"]); rating_n += 1
        return {
            "total": len(rows),
            "awaiting_response": awaiting,
            "negatives_open": negatives_open,
            "avg_rating": round(rating_sum / rating_n, 2) if rating_n else None,
            "by_sentiment": by_sentiment,
        }


# ── row → dict ─────────────────────────────────────────────────────────────
def _review_dict(r: sqlite3.Row) -> dict:
    return {
        "id": r["id"], "source": r["source"], "platform": r["platform"],
        "reviewer_name": r["reviewer_name"], "rating": r["rating"],
        "review_text": r["review_text"], "department": r["department"],
        "sentiment": r["sentiment"], "status": r["status"],
        "response_draft": r["response_draft"], "response_posted": bool(r["response_posted"]),
        "notes": r["notes"], "source_subject": r["source_subject"],
        "source_from": r["source_from"],
        "created_at": r["created_at"], "updated_at": r["updated_at"],
    }


def _audit_dict(r: sqlite3.Row) -> dict:
    return {"id": r["id"], "ts": r["ts"], "event": r["event"], "detail": r["detail"]}
