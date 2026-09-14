import pytest
from fastapi.testclient import TestClient

from hexpi_car_dealership import reviews
from hexpi_car_dealership.reviews_db import ReviewStore


@pytest.fixture()
def store(tmp_path):
    s = ReviewStore(str(tmp_path / "rev.db"))
    s.open()
    yield s
    s.close()


@pytest.fixture()
def client(tmp_path, monkeypatch):
    from hexpi_car_dealership import config, main
    monkeypatch.setattr(config.settings, "db_path", str(tmp_path / "d.db"))
    monkeypatch.setattr(main.settings, "db_path", str(tmp_path / "d.db"))
    monkeypatch.setattr(config.settings, "review_db_path", str(tmp_path / "r.db"))
    monkeypatch.setattr(main.settings, "review_db_path", str(tmp_path / "r.db"))
    monkeypatch.setattr(config.settings, "invoice_exception_db_path", str(tmp_path / "i.db"))
    monkeypatch.setattr(main.settings, "invoice_exception_db_path", str(tmp_path / "i.db"))
    monkeypatch.setattr(main.settings, "scan_enabled", False)
    monkeypatch.setattr(config.settings, "pa_notifications_url", "")

    async def fake_ask_json(**kwargs):
        return {"platform": "google", "reviewer_name": "Chris B", "rating": 2,
                "review_text": "Service took all day and nobody called.",
                "department": "service", "sentiment": "negative"}

    async def fake_ask(**kwargs):
        return "We're sorry about the wait — please reach out to our service manager."

    monkeypatch.setattr(reviews.llm, "ask_json", fake_ask_json)
    monkeypatch.setattr(reviews.llm, "ask", fake_ask)
    with TestClient(main.app) as c:
        yield c


# ── heuristics ──────────────────────────────────────────────────────────────
def test_platform_rating_sentiment_department():
    assert reviews._platform_from("notify@dealerrater.com", "New review") == "dealerrater"
    assert reviews._platform_from("noreply@google.com", "review") == "google"
    assert reviews._rating_from("They gave 5 out of 5") == 5
    assert reviews._rating_from("★★★") == 3
    assert reviews._sentiment_from(5, "") == "positive"
    assert reviews._sentiment_from(1, "") == "negative"
    assert reviews._sentiment_from(None, "the staff were rude and it was terrible") == "negative"
    assert reviews._department_from("the service advisor and oil change were great") == "service"
    assert reviews._department_from("my salesperson during the purchase was great") == "sales"


def test_heuristic_parse():
    f = reviews._heuristic_parse(
        "You have a new 2-star review",
        "★★ Bought a car, the salesperson was unprofessional.",
        "reviews@cars.com")
    assert f["platform"] == "cars.com"
    assert f["rating"] == 2
    assert f["sentiment"] == "negative"
    assert f["department"] == "sales"


# ── store ───────────────────────────────────────────────────────────────────
def test_store_create_dedupe_summary(store):
    a = store.create_review({"platform": "google", "rating": 5, "sentiment": "positive",
                             "source_email_uid": "u1"})
    assert store.find_by_email_uid("u1")["id"] == a["id"]
    store.create_review({"platform": "yelp", "rating": 1, "sentiment": "negative"})
    s = store.summary()
    assert s["total"] == 2
    assert s["avg_rating"] == 3.0
    assert s["negatives_open"] == 1
    assert s["awaiting_response"] == 2


def test_status_update(store):
    r = store.create_review({"platform": "google", "rating": 4, "sentiment": "positive"})
    store.update_review(r["id"], {"status": "responded", "response_posted": True})
    got = store.get_review(r["id"])
    assert got["status"] == "responded" and got["response_posted"] is True
    assert any(e["event"] == "created" for e in got["audit"])


# ── API ─────────────────────────────────────────────────────────────────────
def test_from_email_drafts_and_flags_negative(client):
    r = client.post("/api/reviews/from_email", json={
        "subject": "New review on Google", "body": "2 stars, bad service",
        "from_address": "noreply@google.com", "email_uid": "rev-1"})
    assert r.status_code == 200
    rev = r.json()
    assert rev["platform"] == "google"
    assert rev["sentiment"] == "negative"
    assert rev["response_draft"]
    assert rev["status"] == "drafted"
    # dedupe
    again = client.post("/api/reviews/from_email", json={"subject": "x", "body": "y", "email_uid": "rev-1"})
    assert again.json().get("deduped") is True


def test_responded_and_summary(client):
    rid = client.post("/api/reviews/from_email", json={
        "subject": "s", "body": "b", "from_address": "noreply@google.com", "email_uid": "rev-2"}).json()["id"]
    assert client.post(f"/api/reviews/{rid}/responded").json()["status"] == "responded"
    s = client.get("/api/reviews/summary").json()
    assert s["total"] >= 1
    assert client.get("/api/reviews/nope").status_code == 404


def test_request_draft(client):
    out = client.post("/api/reviews/request_draft", json={
        "customer_name": "Dana", "context": "oil change", "platform_link": "http://g.co/x"}).json()
    assert out["message"]
