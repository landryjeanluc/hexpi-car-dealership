import pytest
from fastapi.testclient import TestClient

from hexpi_car_dealership import dealchecks
from hexpi_car_dealership import disclosure_templates as tmpl
from hexpi_car_dealership.dealchecks_db import DealCheckStore, missing_required


@pytest.fixture()
def store(tmp_path):
    s = DealCheckStore(str(tmp_path / "dc.db"))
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

    async def fake_ask_json(**kwargs):
        return {"vehicle_year": "2018", "vehicle_make": "Ford", "vehicle_model": "Escape",
                "customer_name": "Sam", "items": {"odometer": "present", "liens": "present"}}

    monkeypatch.setattr(dealchecks.llm, "ask_json", fake_ask_json)
    with TestClient(main.app) as c:
        yield c


# ── templates ───────────────────────────────────────────────────────────────
def test_ontario_is_statutory_and_rich():
    on = tmpl.items_for("ON")
    assert len(on) >= 15
    codes = {it["code"] for it in on}
    assert "distance" in codes and "branding" in codes and "repairs_over_3000" in codes
    assert all(it["required"] for it in on)  # ON items are all mandatory
    assert tmpl.meta_for("ON")["statutory"] is True


def test_atlantic_is_best_practice_not_statutory():
    for jur in ("NB", "NS", "PE", "NL", "GENERAL"):
        assert tmpl.meta_for(jur)["statutory"] is False
    # NB uniquely marks water-damage required (the confirmed obligation)
    nb = {it["code"]: it for it in tmpl.items_for("NB")}
    assert nb["water_damage"]["required"] is True
    ns = {it["code"]: it for it in tmpl.items_for("NS")}
    assert ns["water_damage"]["required"] is False


def test_unknown_jurisdiction_falls_back_to_general():
    assert tmpl.items_for("ZZ")  # non-empty (GENERAL)


# ── store ───────────────────────────────────────────────────────────────────
def test_create_assigns_item_ids_and_missing(store):
    items = tmpl.items_for("ON")
    c = store.create_check({"jurisdiction": "ON", "vehicle_make": "Honda"}, items)
    assert all(it["id"] for it in c["items"])
    # nothing marked yet → all required are missing
    assert missing_required(c["items"]) == len([i for i in items if i["required"]])


def test_set_item_satisfies_required(store):
    items = tmpl.items_for("GENERAL")
    c = store.create_check({"jurisdiction": "GENERAL"}, items)
    before = missing_required(c["items"])
    # mark the first required item present
    req_item = next(it for it in c["items"] if it["required"])
    c2 = store.set_item(c["id"], req_item["id"], status="present")
    assert missing_required(c2["items"]) == before - 1
    # n-a also satisfies
    req2 = next(it for it in c2["items"] if it["required"] and it["status"] != "present")
    c3 = store.set_item(c["id"], req2["id"], status="na")
    assert missing_required(c3["items"]) == before - 2


# ── API ─────────────────────────────────────────────────────────────────────
def test_jurisdictions_endpoint(client):
    js = client.get("/api/dealchecks/jurisdictions").json()
    codes = {j["code"] for j in js}
    assert {"ON", "NB", "NS", "PE", "NL", "GENERAL"} <= codes


def test_from_email_prefills(client):
    r = client.post("/api/dealchecks/from_email", json={
        "subject": "Deal doc", "body": "VIN 1HGCM82633A004352, odometer verified, lien cleared",
        "from_address": "fi@dealer.com", "email_uid": "dc-1", "jurisdiction": "NB"})
    assert r.status_code == 200
    c = r.json()
    assert c["vehicle_make"] == "Ford"
    by_code = {it["code"]: it for it in c["items"]}
    assert by_code["odometer"]["status"] == "present"
    assert by_code["liens"]["status"] == "present"
    assert "missing_required" in c and "meta" in c
    again = client.post("/api/dealchecks/from_email", json={"subject": "x", "body": "y", "email_uid": "dc-1"})
    assert again.json().get("deduped") is True


def test_lifecycle_and_close(client):
    c = client.post("/api/dealchecks", json={"jurisdiction": "GENERAL", "vehicle_make": "Kia"}).json()
    did = c["id"]
    item = c["items"][0]
    toggled = client.post(f"/api/dealchecks/{did}/items/{item['id']}",
                          json={"status": "present"}).json()
    assert toggled["items"][0]["status"] == "present"
    closed = client.post(f"/api/dealchecks/{did}/close").json()
    assert closed["status"] == "closed"
    assert "closed_with_gaps" in closed
    s = client.get("/api/dealchecks/summary").json()
    assert s["total"] >= 1
    assert client.get("/api/dealchecks/nope").status_code == 404
