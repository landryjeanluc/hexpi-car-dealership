import pytest
from fastapi.testclient import TestClient

from hexpi_car_dealership.invoice_exceptions import _amount_cents, _key, compare_invoice
from hexpi_car_dealership.invoice_exceptions_db import InvoiceExceptionStore


@pytest.fixture()
def store(tmp_path):
    result = InvoiceExceptionStore(str(tmp_path / "invoices.db"))
    result.open()
    yield result
    result.close()


@pytest.fixture()
def client(tmp_path, monkeypatch):
    from hexpi_car_dealership import config, main

    for attr in (
        "db_path", "review_db_path", "lead_db_path", "dealcheck_db_path",
        "invoice_exception_db_path",
    ):
        path = str(tmp_path / f"{attr}.db")
        monkeypatch.setattr(config.settings, attr, path)
        monkeypatch.setattr(main.settings, attr, path)
    monkeypatch.setattr(main.settings, "scan_enabled", False)
    with TestClient(main.app) as test_client:
        yield test_client


def payload(**overrides):
    base = {
        "vendor_name": "Northstar Parts Supply",
        "invoice_number": "NPS-10482",
        "po_number": "PO-7781",
        "amount": "4318.87",
        "currency": "CAD",
        "invoice_date": "2026-09-03",
        "received_at": "2026-09-03T14:00:00Z",
        "source_ref": "synthetic://invoice/NPS-10482/first",
    }
    base.update(overrides)
    return base


def test_normalization_and_money_are_deterministic():
    assert _key(" NPS-10 482 ") == "nps10482"
    assert _amount_cents("4318.875") == 431888
    with pytest.raises(ValueError):
        _amount_cents("not-money")


def test_first_invoice_is_clear_and_not_an_approval(client):
    response = client.post("/api/invoice-exceptions/analyze", json=payload())
    assert response.status_code == 200
    case = response.json()
    assert case["classification"] == "no_duplicate_found"
    assert case["status"] == "clear"
    assert "not payment or posting approval" in case["summary"]
    assert case["audit"][0]["event"] == "analyzed"


def test_exact_duplicate_requires_controller_review(client):
    client.post("/api/invoice-exceptions/analyze", json=payload())
    duplicate = client.post("/api/invoice-exceptions/analyze", json=payload(
        received_at="2026-09-08T14:00:00Z",
        source_ref="synthetic://invoice/NPS-10482/second",
    )).json()
    assert duplicate["classification"] == "exact_duplicate"
    assert duplicate["status"] == "review_required"
    assert duplicate["confidence"] == 1.0
    assert set(duplicate["matched_fields"]) == {
        "vendor_name", "invoice_number", "po_number", "amount"
    }
    assert duplicate["matched_invoice"]["source_ref"].endswith("/first")
    assert duplicate["required_approval_role"] == "Controller"


def test_same_invoice_number_different_amount_is_conflict(client):
    client.post("/api/invoice-exceptions/analyze", json=payload())
    conflict = client.post("/api/invoice-exceptions/analyze", json=payload(
        amount="4418.87", source_ref="synthetic://invoice/NPS-10482/correction"
    )).json()
    assert conflict["classification"] == "conflicting_duplicate"
    assert conflict["matched_fields"] == ["vendor_name", "invoice_number"]


def test_same_vendor_po_amount_is_probable_duplicate(client):
    client.post("/api/invoice-exceptions/analyze", json=payload())
    probable = client.post("/api/invoice-exceptions/analyze", json=payload(
        invoice_number="NPS-10482-R", source_ref="synthetic://invoice/reissued"
    )).json()
    assert probable["classification"] == "probable_duplicate"
    assert probable["confidence"] == 0.8


def test_controller_review_is_audited_without_external_action(client):
    client.post("/api/invoice-exceptions/analyze", json=payload())
    duplicate = client.post("/api/invoice-exceptions/analyze", json=payload(
        source_ref="synthetic://invoice/duplicate"
    )).json()
    reviewed = client.post(
        f"/api/invoice-exceptions/{duplicate['id']}/review",
        json={"decision": "confirmed_duplicate", "reviewer": "Test Controller", "note": "Hold for AP review"},
    ).json()
    assert reviewed["status"] == "reviewed"
    assert reviewed["review_decision"] == "confirmed_duplicate"
    assert reviewed["reviewer"] == "Test Controller"
    assert reviewed["audit"][-1]["event"] == "controller_reviewed"


def test_summary_and_capability(client):
    client.post("/api/invoice-exceptions/analyze", json=payload())
    client.post("/api/invoice-exceptions/analyze", json=payload(
        source_ref="synthetic://invoice/duplicate"
    ))
    assert client.get("/api/invoice-exceptions/summary").json() == {
        "total": 2, "review_required": 1, "duplicate_flags": 1
    }
    modules = client.get("/api/capabilities").json()["modules"]
    assert "invoice-exception" in modules


def test_invalid_review_and_missing_case(client):
    case = client.post("/api/invoice-exceptions/analyze", json=payload()).json()
    assert client.post(
        f"/api/invoice-exceptions/{case['id']}/review",
        json={"decision": "pay_now", "reviewer": "Someone"},
    ).status_code == 422
    assert client.get("/api/invoice-exceptions/missing").status_code == 404


def test_comparison_prefers_exact_match():
    invoice = {
        "vendor_key": "vendor", "invoice_key": "100", "po_key": "po1", "amount_cents": 1000
    }
    candidates = [{
        "id": "old", "invoice_number": "100", "po_number": "PO-1", "amount_cents": 1000
    }]
    assert compare_invoice(invoice, candidates)["classification"] == "exact_duplicate"

