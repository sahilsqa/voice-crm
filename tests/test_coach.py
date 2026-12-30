"""End-to-end tests for the conversational Sales Coach feature (no API keys required)."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import coach
from app.main import app
from scripts.seed import seed_db
from scripts.train import train_and_save
from tests.auth_support import authenticate


@pytest.fixture(scope="session", autouse=True)
def ensure_trained_model() -> None:
    train_and_save()


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    db_file = tmp_path / "test_coach.db"
    monkeypatch.setenv("DB_PATH", str(db_file))
    monkeypatch.setenv("AUTO_SEED", "0")
    monkeypatch.delenv("SARVAM_API_KEY", raising=False)
    monkeypatch.delenv("STT_API_KEY", raising=False)
    monkeypatch.delenv("FALLBACK_API_KEY", raising=False)
    monkeypatch.delenv("APOLLO_API_KEY", raising=False)

    seed_db(db_path=db_file)
    with TestClient(app) as tc:
        authenticate(tc)
        yield tc


def test_coach_start_existing_customer(client: TestClient) -> None:
    resp = client.post("/api/coach/start", json={"customer_id": 4, "rep": "Priya"})
    assert resp.status_code == 200
    body = resp.json()

    assert body["session_id"].startswith("cs_")
    assert body["engine"] == "local"
    assert body["customer"]["id"] == 4
    assert body["customer"]["company"] == "Kumar & Sons"
    assert body["customer"]["industry"] == "manufacturing"
    assert body["deal"]["id"] is not None
    assert body["deal"]["stage"] == "negotiation"
    assert body["next_question"] is not None and len(body["next_question"]) > 10

    assert len(body["proof"]) >= 1
    assert all(p["industry"] == "manufacturing" for p in body["proof"])
    assert any(p["company"] == "Narmada Packaging" for p in body["proof"])

    assert len(body["best_time"]) >= 2
    assert all(w["window"] and w["why"] for w in body["best_time"])

    conv = body["conversion"]
    assert 0.0 <= conv["probability"] <= 1.0
    assert conv["tier"] in ("A", "B", "C")
    assert len(conv["drivers"]) == 3
    assert len(body["messages"]) == 1
    assert body["messages"][0]["role"] == "coach"
    assert body["notes"]["private_notes"]
    assert len(body["notes"]["talking_points"]) >= 2


def test_coach_reply_updates_slots_conversion_and_next_question(client: TestClient) -> None:
    start_resp = client.post("/api/coach/start", json={"customer_id": 4})
    assert start_resp.status_code == 200
    start_body = start_resp.json()
    sid = start_body["session_id"]
    initial_q = start_body["next_question"]
    initial_msg_count = len(start_body["messages"])

    reply_resp = client.post(
        f"/api/coach/{sid}/reply",
        json={
            "message": "Yes, the owner signs off and budget is 90,000, we need it live by next month",
        },
    )
    assert reply_resp.status_code == 200
    body = reply_resp.json()

    assert body["slots"]["decision_maker"] is True
    assert body["slots"]["timeline"] is not None
    assert "next month" in body["slots"]["timeline"].lower()
    assert body["slots"]["amount"] == 90000
    assert body["slots"]["budget"] == "90000"

    assert 0.0 <= body["conversion"]["probability"] <= 1.0
    assert "movement" in body["conversion"]
    assert len(body["messages"]) == initial_msg_count + 2
    assert body["messages"][-2]["role"] == "rep"
    assert body["messages"][-1]["role"] == "coach"
    assert body["next_question"] != initial_q

    # Persisted session can be fetched and listed
    get_resp = client.get(f"/api/coach/{sid}")
    assert get_resp.status_code == 200
    assert get_resp.json()["slots"]["timeline"] == body["slots"]["timeline"]

    list_resp = client.get("/api/coach")
    assert list_resp.status_code == 200
    sessions = list_resp.json()
    assert any(s["id"] == sid and s["company"] == "Kumar & Sons" for s in sessions)


def test_coach_reply_is_conversational_when_all_slots_filled(client: TestClient) -> None:
    """Regression: an empty SUGGESTED_NEXT_QUESTION must not echo the prompt's 'Rules:' text."""
    start_body = client.post("/api/coach/start", json={"customer_id": 4}).json()
    sid = start_body["session_id"]

    reply = client.post(
        f"/api/coach/{sid}/reply",
        json={
            "message": (
                "We need it live by next month, by 15 January. "
                "Also our main pain is reps not updating CRM."
            )
        },
    ).json()

    coach_msg = reply["messages"][-1]["content"]
    assert "Rules:" not in coach_msg
    assert "Never invent customer facts" not in coach_msg
    assert "SUGGESTED_NEXT_QUESTION" not in coach_msg
    # Pain + timeline were captured, so the next question must be null (nothing left to ask)
    assert reply["slots"]["timeline"] is not None
    assert reply["slots"]["pain"] is not None
    assert reply["next_question"] is None


def test_coach_schedule_creates_deal_event(client: TestClient) -> None:
    start_body = client.post("/api/coach/start", json={"customer_id": 4}).json()
    sid = start_body["session_id"]
    deal_id = start_body["deal"]["id"]

    sched_resp = client.post(
        f"/api/coach/{sid}/schedule",
        json={
            "start": "2026-12-29T11:00",
            "title": "Commercial terms review",
            "attendees": "S. Kumar, IT Lead",
        },
    )
    assert sched_resp.status_code == 200
    payload = sched_resp.json()
    assert payload["event"]["start"] == "2026-12-29T11:00"
    assert payload["event"]["title"] == "Commercial terms review"
    assert payload["session"]["scheduled"]["start"] == "2026-12-29T11:00"

    deal_detail = client.get(f"/api/deals/{deal_id}").json()
    assert any(
        ev["start_at"] == "2026-12-29T11:00" and ev["title"] == "Commercial terms review"
        for ev in deal_detail["events"]
    )


def test_coach_save_note_persists_to_deal_notes(client: TestClient) -> None:
    start_body = client.post("/api/coach/start", json={"customer_id": 4, "rep": "Arjun"}).json()
    sid = start_body["session_id"]
    deal_id = start_body["deal"]["id"]
    expected_private = start_body["notes"]["private_notes"]
    assert expected_private

    save_resp = client.post(f"/api/coach/{sid}/save-note")
    assert save_resp.status_code == 200
    saved = save_resp.json()
    assert isinstance(saved["note_id"], int)

    deal_detail = client.get(f"/api/deals/{deal_id}").json()
    note_bodies = [n["body"] for n in deal_detail["notes"]]
    assert expected_private in note_bodies


def test_coach_error_handling_404_and_400(client: TestClient) -> None:
    # Unknown customer -> 404
    bad_start = client.post("/api/coach/start", json={"customer_id": 99999})
    assert bad_start.status_code == 404

    # Unknown session -> 404
    assert client.get("/api/coach/cs_doesnotexist").status_code == 404
    assert client.post("/api/coach/cs_doesnotexist/reply", json={"message": "hi"}).status_code == 404

    # Empty reply -> 400
    start_body = client.post("/api/coach/start", json={"customer_id": 4}).json()
    sid = start_body["session_id"]
    empty_reply = client.post(f"/api/coach/{sid}/reply", json={"message": "   "})
    assert empty_reply.status_code == 400

    # Empty schedule start -> 400
    bad_sched = client.post(f"/api/coach/{sid}/schedule", json={"start": "  "})
    assert bad_sched.status_code == 400


def test_coach_blank_session_and_best_time_rules(client: TestClient) -> None:
    blank = client.post("/api/coach/start", json={}).json()
    assert blank["customer"] is None
    assert blank["next_question"] is not None
    assert "customer" in blank["next_question"].lower() or "company" in blank["next_question"].lower()
    assert len(blank["proof"]) >= 1

    # Mentioning an existing customer links them into the blank session
    linked = client.post(
        f"/api/coach/{blank['session_id']}/reply",
        json={"message": "Prepping for a call with Meera Iyer at Lumina Interiors"},
    )
    assert linked.status_code == 200
    assert linked.json()["customer"]["company"] == "Lumina Interiors"

    # Deterministic best_time rules
    urgent_windows = coach.best_time(
        deal={"touches": 5, "reply_latency_hours": 28.0, "decision_maker": 1},
        customer={"seniority": "owner", "industry": "trading"},
    )
    assert len(urgent_windows) == 3
    assert "today" in urgent_windows[0]["window"].lower()
    assert any("09:30" in w["window"] for w in urgent_windows)
    assert any("15:00" in w["window"] for w in urgent_windows)
