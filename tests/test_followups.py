from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from hexpi_car_dealership import followups


@pytest.fixture()
def client(tmp_path, monkeypatch):
    from hexpi_car_dealership import config, main
    p = str(tmp_path / "d.db")
    monkeypatch.setattr(config.settings, "db_path", p)
    monkeypatch.setattr(main.settings, "db_path", p)
    ip = str(tmp_path / "invoice_exceptions.db")
    monkeypatch.setattr(config.settings, "invoice_exception_db_path", ip)
    monkeypatch.setattr(main.settings, "invoice_exception_db_path", ip)
    monkeypatch.setattr(main.settings, "scan_enabled", False)
    monkeypatch.setattr(config.settings, "pa_notifications_url", "")

    async def fake_ask_json(**kwargs):
        return {
            "customer_name": "Pat Driver",
            "customer_email": "pat@example.com",
            "vehicle": "2019 Honda CR-V",
            "vin": "2HKRW2H59KH000000",
            "ro_number": "RO12345",
            "service_advisor": "Dana",
            "summary": "Declined brakes + alignment.",
            "declined": [
                {"description": "Rear brake pads & rotors", "price": 620.0, "urgency": "soon"},
                {"description": "4-wheel alignment", "price": 130.0, "urgency": "routine"},
            ],
        }

    async def fake_ask(**kwargs):
        return "Hi Pat, about your CR-V — we'd love to get you booked for that brake work."

    monkeypatch.setattr(followups.llm, "ask_json", fake_ask_json)
    monkeypatch.setattr(followups.llm, "ask", fake_ask)
    with TestClient(main.app) as c:
        yield c


# ── heuristic parse (no LLM) ────────────────────────────────────────────────
def test_heuristic_parse_extracts_declined_lines():
    body = (
        "Customer: Sam\n"
        "VIN 1HGCM82633A004352\n"
        "RO #88231\n"
        "Recommended: Replace serpentine belt $210.00 (declined)\n"
        "Recommended: Cabin air filter $59 - customer deferred\n"
        "Completed: Oil change $79.99\n"
    )
    f = followups._heuristic_parse("Service summary", body, "svc@dealer.com")
    assert f["vin"] == "1HGCM82633A004352"
    assert f["ro_number"] == "88231"
    descs = " ".join(d["description"] for d in f["declined"]).lower()
    assert "serpentine" in descs and "cabin air filter" in descs
    # the completed oil change is NOT a declined line
    assert "oil change" not in descs
    prices = sorted(d["price"] for d in f["declined"])
    assert prices == [59.0, 210.0]


# ── store ───────────────────────────────────────────────────────────────────
def test_store_value_and_dedupe(store):
    fu = store.create_followup(
        {"customer_name": "A", "source_email_uid": "u1"},
        declined=[{"description": "x", "price": 100}, {"description": "y", "price": 50.5}])
    assert fu["estimated_value"] == 150.5
    assert store.find_by_email_uid("u1")["id"] == fu["id"]
    full = store.get_followup(fu["id"])
    assert len(full["declined_services"]) == 2
    assert full["audit"][0]["event"] == "created"


def test_due_logic_and_renotify_reset(store):
    past = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    fu = store.create_followup({"customer_name": "B", "status": "scheduled", "follow_up_at": past})
    due = store.due_followups()
    assert any(d["id"] == fu["id"] for d in due)
    store.mark_due_notified(fu["id"])
    assert not any(d["id"] == fu["id"] for d in store.due_followups())
    # snoozing (updating follow_up_at) re-arms the nudge
    store.update_followup(fu["id"], {"follow_up_at": past})
    assert any(d["id"] == fu["id"] for d in store.due_followups())


# ── API ─────────────────────────────────────────────────────────────────────
def test_from_email_parses_and_values(client):
    r = client.post("/api/followups/from_email", json={
        "subject": "Your service visit", "body": "RO with declined work",
        "from_name": "Service", "from_address": "svc@dealer.com", "email_uid": "m1"})
    assert r.status_code == 200
    fu = r.json()
    assert fu["customer_name"] == "Pat Driver"
    assert fu["estimated_value"] == 750.0  # 620 + 130
    assert fu["status"] == "scheduled"
    assert fu["outreach_draft"]
    assert fu["follow_up_at"]
    # dedupe
    again = client.post("/api/followups/from_email", json={"subject": "x", "body": "y", "email_uid": "m1"})
    assert again.json().get("deduped") is True


def test_lifecycle_and_summary(client):
    fid = client.post("/api/followups/from_email", json={
        "subject": "s", "body": "b", "from_address": "p@e.com", "email_uid": "m2"}).json()["id"]
    assert client.post(f"/api/followups/{fid}/contacted").json()["status"] == "contacted"
    assert client.post(f"/api/followups/{fid}/booked", json={"note": "in Tuesday"}).json()["status"] == "booked"
    s = client.get("/api/followups/summary").json()
    assert s["total"] >= 1
    assert s["won_value"] >= 750.0
    assert client.get("/api/followups/nope").status_code == 404


def test_snooze_rearms(client):
    fid = client.post("/api/followups", json={"customer_name": "Z", "vehicle": "Civic"}).json()["id"]
    snoozed = client.post(f"/api/followups/{fid}/snooze", json={"days": 14}).json()
    assert snoozed["status"] == "scheduled"
    assert snoozed["follow_up_at"]
