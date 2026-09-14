"""Supplier-invoice duplicate and conflict detection.

Matching is deterministic and explainable. Every new invoice becomes a case,
and any duplicate flag requires controller review. The module has no payment,
accounting-posting, supplier-message, or vendor-master write capability.
"""
from __future__ import annotations

import re
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field, field_validator

from .events import broadcaster
from .invoice_exceptions_db import VALID_REVIEW_DECISIONS, InvoiceExceptionStore

router = APIRouter()


def _key(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", value.casefold())


def _amount_cents(value: str | float | Decimal) -> int:
    try:
        decimal = Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError) as exc:
        raise ValueError("amount must be a valid number") from exc
    if decimal < 0:
        raise ValueError("amount must be non-negative")
    return int(decimal * 100)


def _store(request: Request) -> InvoiceExceptionStore:
    return request.app.state.invoice_exceptions


def compare_invoice(invoice: dict, candidates: list[dict]) -> dict:
    """Return the strongest explainable duplicate result."""
    for candidate in candidates:
        invoice_match = _key(candidate["invoice_number"]) == invoice["invoice_key"]
        amount_match = candidate["amount_cents"] == invoice["amount_cents"]
        po_match = bool(invoice["po_key"] and _key(candidate["po_number"]) == invoice["po_key"])
        if invoice_match and amount_match:
            fields = ["vendor_name", "invoice_number", "amount"]
            if po_match:
                fields.append("po_number")
            return {
                "status": "review_required", "classification": "exact_duplicate",
                "confidence": 1.0, "matched_invoice_id": candidate["id"],
                "matched_fields": fields,
                "summary": "A prior invoice has the same normalized vendor, invoice number, and amount. Controller review is required; no payment or posting action was taken.",
            }
        if invoice_match and not amount_match:
            return {
                "status": "review_required", "classification": "conflicting_duplicate",
                "confidence": 0.95, "matched_invoice_id": candidate["id"],
                "matched_fields": ["vendor_name", "invoice_number"],
                "summary": "A prior invoice has the same normalized vendor and invoice number but a different amount. Resolve the conflict before any payment or posting action.",
            }
        if po_match and amount_match:
            return {
                "status": "review_required", "classification": "probable_duplicate",
                "confidence": 0.8, "matched_invoice_id": candidate["id"],
                "matched_fields": ["vendor_name", "po_number", "amount"],
                "summary": "A prior invoice has the same normalized vendor, purchase order, and amount. The invoice numbers differ, so controller review is required.",
            }
    return {
        "status": "clear", "classification": "no_duplicate_found", "confidence": 1.0,
        "matched_invoice_id": "", "matched_fields": [],
        "summary": "No matching prior invoice was found using the configured deterministic rules. This is not payment or posting approval.",
    }


class InvoiceInput(BaseModel):
    vendor_name: str = Field(min_length=1, max_length=200)
    invoice_number: str = Field(min_length=1, max_length=100)
    po_number: str = Field(default="", max_length=100)
    amount: str | int | float
    currency: str = "CAD"
    invoice_date: str = ""
    received_at: str = ""
    source_ref: str = Field(min_length=1, max_length=500)
    source_type: str = "manual"

    @field_validator("currency")
    @classmethod
    def currency_code(cls, value: str) -> str:
        code = value.strip().upper()
        if not re.fullmatch(r"[A-Z]{3}", code):
            raise ValueError("currency must be a three-letter code")
        return code


class ReviewInput(BaseModel):
    decision: str
    reviewer: str = Field(min_length=1, max_length=200)
    note: str = Field(default="", max_length=2000)


@router.post("/api/invoice-exceptions/analyze")
async def analyze(request: Request, body: InvoiceInput) -> dict:
    invoice = body.model_dump()
    invoice.update({
        "vendor_key": _key(body.vendor_name),
        "invoice_key": _key(body.invoice_number),
        "po_key": _key(body.po_number),
        "amount_cents": _amount_cents(body.amount),
        "received_at": body.received_at or datetime.now(UTC).isoformat(),
    })
    candidates = _store(request).prior_candidates(invoice)
    result = _store(request).create_invoice_and_case(invoice, compare_invoice(invoice, candidates))
    broadcaster.publish("invoice_exception_analyzed", {
        "case_id": result["id"], "classification": result["classification"]
    })
    return result


@router.get("/api/invoice-exceptions")
async def list_cases(request: Request, status: str | None = None) -> list[dict]:
    return _store(request).list_cases(status=status)


@router.get("/api/invoice-exceptions/summary")
async def summary(request: Request) -> dict:
    return _store(request).summary()


@router.get("/api/invoice-exceptions/{case_id}")
async def get_case(request: Request, case_id: str) -> dict:
    result = _store(request).get_case(case_id)
    if result is None:
        raise HTTPException(404, "unknown invoice exception case")
    return result


@router.post("/api/invoice-exceptions/{case_id}/review")
async def review(request: Request, case_id: str, body: ReviewInput) -> dict:
    if body.decision not in VALID_REVIEW_DECISIONS:
        raise HTTPException(422, "invalid review decision")
    result = _store(request).review(
        case_id, decision=body.decision, reviewer=body.reviewer, note=body.note
    )
    if result is None:
        raise HTTPException(404, "unknown invoice exception case")
    broadcaster.publish("invoice_exception_reviewed", {
        "case_id": case_id, "decision": body.decision
    })
    return result

