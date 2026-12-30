"""Tests for salesperson homepage KPIs, meetings, prospects, tasks, and Sample CRM overview."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from scripts.seed import seed_db
from scripts.train import train_and_save
from tests.auth_support import authenticate


@pytest.fixture(scope="session", autouse=True)
def ensure_trained_model() -> None:
    train_and_save()


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    db_file = tmp_path / "test_home_crm.db"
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


def test_dashboard_kpis_meetings_and_notifications(client: TestClient) -> None:
    resp = client.get("/api/dashboard", params={"rep": "Priya"})
    assert resp.status_code == 200
    body = resp.json()

    kpis = body["kpis"]
    assert kpis["meetings_this_week"] >= 5
    assert kpis["meetings_due"] >= 1
    assert kpis["meetings_upcoming"] >= 1
    assert kpis["meetings_completed"] >= 1
    assert kpis["open_pipeline_inr"] > 0
    assert kpis["open_tasks"] >= 3
    assert kpis["voice_captures"] >= 2

    assert len(body["meetings"]) == kpis["meetings_this_week"]
    assert len(body["notifications"]) >= 3
    assert all(n["title"] and n["cta_label"] and n["action"] for n in body["notifications"])
    assert len(body["recent_captures"]) >= 2


def test_create_prospect_and_meeting_sync_to_sample_crm(client: TestClient) -> None:
    # 1. Add a new prospect directly to CRM
    p_resp = client.post(
        "/api/prospects",
        json={
            "name": "Neha Kulkarni",
            "company": "Deccan Precision Tools",
            "title": "Operations Director",
            "industry": "manufacturing",
            "city": "Pune",
            "phone": "+91-98220-55110",
            "email": "neha@deccanprecision.in",
            "stage": "qualified",
            "amount": 42000,
            "notes": "Needs attendance & shift reports for 65 shop-floor staff.",
            "rep": "Priya",
        },
    )
    assert p_resp.status_code == 200
    p_body = p_resp.json()
    assert p_body["ok"] is True
    cid = p_body["customer"]["id"]
    assert p_body["customer"]["company"] == "Deccan Precision Tools"
    assert p_body["deal"]["amount"] == 42000
    assert 0.0 <= p_body["prediction"]["probability"] <= 1.0

    # 2. Log an upcoming meeting for this prospect
    now_ist = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(hours=5, minutes=30)
    tomorrow_dt = (now_ist + timedelta(days=1)).replace(hour=14, minute=0, second=0, microsecond=0)
    m_resp = client.post(
        "/api/meetings",
        json={
            "customer_id": cid,
            "title": "Plant attendance demo with Neha",
            "start": tomorrow_dt.strftime("%Y-%m-%dT%H:%M"),
            "attendees": "Neha Kulkarni, Plant HR",
            "notes": "Prepare manufacturing proof points.",
            "rep": "Priya",
        },
    )
    assert m_resp.status_code == 200
    m_body = m_resp.json()
    assert m_body["ok"] is True
    assert m_body["customer_id"] == cid

    # 3. Also log a meeting for an inline brand-new prospect
    inline_m = client.post(
        "/api/meetings",
        json={
            "customer_name": "Arvind Menon",
            "company": "Malabar Logistics",
            "title": "Intro discovery call",
            "start": (now_ist + timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M"),
            "rep": "Priya",
        },
    )
    assert inline_m.status_code == 200
    assert inline_m.json()["ok"] is True

    # 4. Inspect Sample CRM overview
    crm_resp = client.get("/api/crm/overview")
    assert crm_resp.status_code == 200
    crm = crm_resp.json()
    companies = {c["company"] for c in crm["customers"]}
    assert "Deccan Precision Tools" in companies
    assert "Malabar Logistics" in companies
    assert any(ev["title"] == "Plant attendance demo with Neha" for ev in crm["events"])

    # 5. Complete an open activity and verify status updates
    open_act = next(a for a in crm["activities"] if a["status"] == "open")
    patch_resp = client.patch(f"/api/activities/{open_act['id']}", json={"status": "done"})
    assert patch_resp.status_code == 200
    assert patch_resp.json()["activity"]["status"] == "done"


def test_voice_note_capture_appears_in_sample_crm(client: TestClient) -> None:
    note_resp = client.post(
        "/api/note",
        json={
            "transcript": "Met Meera Iyer at Lumina Interiors. She approved INR 22,000 annual plan and wants onboarding next Tuesday.",
            "rep": "Priya",
        },
    )
    assert note_resp.status_code == 200
    plan_id = note_resp.json()["plan"]["id"]

    confirm_resp = client.post(f"/api/plans/{plan_id}/confirm", json={})
    assert confirm_resp.status_code == 200

    crm = client.get("/api/crm/overview").json()
    capture = next((c for c in crm["voice_captures"] if c["id"] == plan_id), None)
    assert capture is not None
    assert capture["status"] == "confirmed"
    assert "Lumina Interiors" in capture["transcript"]
    field_names = {f["field"] for f in capture["captured_fields"]}
    assert "Account" in field_names
    assert "Deal stage" in field_names


def test_dashboard_includes_enriched_historical_notes_and_activities(client: TestClient) -> None:
    dash = client.get("/api/dashboard", params={"rep": "Priya"}).json()
    crm = client.get("/api/crm/overview").json()

    # Seeded rich historical notes & open + completed activities
    assert len(crm["notes"]) >= 14
    assert len(dash["activities"]) >= 12
    done_acts = [a for a in dash["activities"] if a["status"] == "done"]
    open_acts = [a for a in dash["activities"] if a["status"] != "done"]
    assert len(done_acts) >= 5
    assert len(open_acts) >= 5

    # Meetings carry deal_last_note context so KPI drill-downs show what happened
    assert any(m.get("deal_last_note") for m in dash["meetings"])

    # KPI voice_captures matches MeraCRM captures length
    assert dash["kpis"]["voice_captures"] == len(crm["voice_captures"])


def test_conversational_ai_creates_new_prospect_and_syncs_to_crm(client: TestClient) -> None:
    # 1. Start a blank Conversational AI session
    start_resp = client.post("/api/coach/start", json={"rep": "Priya"})
    assert start_resp.status_code == 200
    sid = start_resp.json()["session_id"]

    # 2. Introduce a brand-new prospect naturally in conversation
    reply1 = client.post(
        f"/api/coach/{sid}/reply",
        json={
            "message": "Met Vikram Rao at Nova Solar Systems today. He wants a ₹36,000 annual plan for his field technicians and needs a proposal by Friday."
        },
    )
    assert reply1.status_code == 200
    s1 = reply1.json()
    assert s1["customer"] is not None
    assert "Vikram" in s1["customer"]["name"] or "Nova Solar" in (s1["customer"]["company"] or "")
    assert s1["deal"] is not None

    # 3. Ask the AI conversationally to sync to CRM
    reply2 = client.post(
        f"/api/coach/{sid}/reply",
        json={"message": "Great, please sync this to CRM now."},
    )
    assert reply2.status_code == 200
    s2 = reply2.json()
    assert s2.get("synced") is not None
    assert s2["synced"]["ok"] is True

    # 4. Also verify explicit /sync-crm endpoint works idempotently
    sync_resp = client.post(f"/api/coach/{sid}/sync-crm")
    assert sync_resp.status_code == 200
    assert sync_resp.json()["ok"] is True

    # 5. Verify MeraCRM reflects the newly created prospect, note, and AI capture
    crm = client.get("/api/crm/overview").json()
    assert any(
        "Nova Solar" in (c.get("company") or "") or "Vikram" in (c.get("name") or "")
        for c in crm["customers"]
    )
    assert any(c["id"] == sid for c in crm["voice_captures"])
    assert any(
        "Nova Solar" in (n.get("company") or "") or "Vikram" in (n.get("customer_name") or "")
        for n in crm["notes"]
    )

