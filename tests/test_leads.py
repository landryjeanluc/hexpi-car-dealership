import pytest
from fastapi.testclient import TestClient

from hexpi_car_dealership import leads
from hexpi_car_dealership.leads_db import LeadStore

_ADF = """
<?adf version="1.0"?>
<adf>
  <prospect>
    <requestdate>2026-06-18T10:00:00</requestdate>
    <vehicle interest="buy" status="used">
      <year>2021</year><make>Toyota</make><model>RAV4</model><trim>XLE</trim>
    </vehicle>
    <vehicle interest="trade" status="used">
      <year>2014</year><make>Honda</make><model>Civic</model><trim>LX</trim>
      <odometer units="km">160000</odometer><vin>2HGFB2F50EH000000</vin>
    </vehicle>
    <customer><contact>
      <name part="first">Jamie</name><name part="last">Doe</name>
      <email>jamie@example.com</email><phone>506-555-0199</phone>
    </contact></customer>
    <provider><name>AutoTrader.ca</name></provider>
  </prospect>
</adf>
""".strip()


@pytest.fixture()
def store(tmp_path):
    s = LeadStore(str(tmp_path / "leads.db"))
    s.open()
    yield s
    s.close()


@pytest.fixture()
def client(tmp_path, monkeypatch):
    from hexpi_car_dealership import config, main
    for attr in ("db_path", "review_db_path", "lead_db_path", "dealcheck_db_path",
                 "invoice_exception_db_path"):
        p = str(tmp_path / f"{attr}.db")
        monkeypatch.setattr(config.settings, attr, p)
        monkeypatch.setattr(main.settings, attr, p)
    monkeypatch.setattr(main.settings, "scan_enabled", False)
    monkeypatch.setattr(config.settings, "pa_notifications_url", "")

    async def fake_ask(**kwargs):
        return "Thanks for reaching out — we'd be glad to help!"

    async def fake_ask_json(**kwargs):
        return None  # force heuristic path for non-ADF

    monkeypatch.setattr(leads.llm, "ask", fake_ask)
    monkeypatch.setattr(leads.llm, "ask_json", fake_ask_json)
    with TestClient(main.app) as c:
        yield c


# ── ADF parse (deterministic, no LLM) ───────────────────────────────────────
def test_adf_parse_extracts_trade_and_interest():
    d = leads.parse_adf(_ADF)
    assert d is not None
    assert d["kind"] == "trade_in"
    assert d["customer_name"] == "Jamie Doe"
    assert d["customer_email"] == "jamie@example.com"
    assert d["customer_phone"] == "506-555-0199"
    assert d["platform"] == "autotrader.ca"
    assert d["vehicle_interest"].startswith("2021 Toyota RAV4")
    assert d["trade_make"] == "Honda" and d["trade_model"] == "Civic"
    assert d["trade_vin"] == "2HGFB2F50EH000000"
    assert d["trade_mileage"] == "160000"


def test_adf_returns_none_for_plain_email():
    assert leads.parse_adf("Hi, do you have any RAV4s in stock?") is None


def test_heuristic_trade_detection_and_missing():
    f = leads._finish(leads._heuristic_parse(
        "What's my car worth?",
        "I want to trade in my 2015 vehicle, VIN 1HGCM82633A004352. Call 902-555-1212",
        "joe@x.com"))
    assert f["kind"] == "trade_in"
    assert f["trade_vin"] == "1HGCM82633A004352"
    assert f["customer_phone"].startswith("902")
    assert "make" in f["missing_info"]  # year present, make/model missing


# ── store ───────────────────────────────────────────────────────────────────
def test_store_dedupe_and_summary(store):
    a = store.create_lead({"kind": "sales", "customer_name": "A", "source_email_uid": "u1",
                           "status": "new", "follow_up_at": "2020-01-01T00:00:00+00:00"})
    assert store.find_by_email_uid("u1")["id"] == a["id"]
    store.create_lead({"kind": "trade_in", "customer_name": "B", "status": "won"})
    s = store.summary()
    assert s["total"] == 2
    assert s["by_kind"]["sales"] == 1 and s["by_kind"]["trade_in"] == 1
    assert s["open"] == 1  # the won one isn't open
    assert s["due_now"] == 1  # A's follow_up_at is in the past


def test_due_and_renotify_reset(store):
    a = store.create_lead({"customer_name": "C", "status": "new",
                           "follow_up_at": "2020-01-01T00:00:00+00:00"})
    assert any(x["id"] == a["id"] for x in store.due_leads())
    store.mark_due_notified(a["id"])
    assert not any(x["id"] == a["id"] for x in store.due_leads())
    store.update_lead(a["id"], {"follow_up_at": "2020-02-01T00:00:00+00:00"})
    assert any(x["id"] == a["id"] for x in store.due_leads())  # re-armed


# ── API ─────────────────────────────────────────────────────────────────────
def test_from_email_adf_flow(client):
    r = client.post("/api/leads/from_email", json={
        "subject": "New lead", "body": _ADF, "from_address": "leads@autotrader.ca",
        "email_uid": "lead-1"})
    assert r.status_code == 200
    lead = r.json()
    assert lead["kind"] == "trade_in"
    assert lead["trade_make"] == "Honda"
    assert lead["reply_draft"]
    assert lead["follow_up_at"]
    again = client.post("/api/leads/from_email", json={"subject": "x", "body": "y", "email_uid": "lead-1"})
    assert again.json().get("deduped") is True


def test_lifecycle_and_listing(client):
    lid = client.post("/api/leads", json={
        "kind": "sales", "customer_name": "Pat", "vehicle_interest": "2022 F-150"}).json()["id"]
    assert client.post(f"/api/leads/{lid}/responded").json()["status"] == "responded"
    assert client.post(f"/api/leads/{lid}/snooze", json={"days": 3}).json()["follow_up_at"]
    s = client.get("/api/leads/summary").json()
    assert s["total"] >= 1
    listing = client.post("/api/leads/listing_draft", json={
        "year": "2021", "make": "Toyota", "model": "RAV4", "trim": "XLE"}).json()
    assert listing["description"]
    assert client.get("/api/leads/nope").status_code == 404
