"""End-to-end API tests: health, note -> plan -> confirm -> CRM state, idempotency, prediction, prep."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app import llm, stt
from app.db import get_conn
from app.main import app
from scripts.seed import seed_db
from scripts.train import train_and_save
from tests.auth_support import authenticate

DEMO_TRANSCRIPT = (
    "Met Rakesh at Acme Traders. He's interested in the ₹15,000 annual plan, "
    "wants the proposal by Thursday, and his partner will join the next call. "
    "He mentioned he's also talking to Competitor X."
)


@pytest.fixture(scope="session", autouse=True)
def ensure_trained_model() -> None:
    train_and_save()


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    db_file = tmp_path / "test_app.db"
    monkeypatch.setenv("DB_PATH", str(db_file))
    monkeypatch.setenv("AUTO_SEED", "0")
    monkeypatch.delenv("SARVAM_API_KEY", raising=False)
    monkeypatch.delenv("STT_API_KEY", raising=False)
    monkeypatch.delenv("STT_BASE_URL", raising=False)
    monkeypatch.delenv("STT_MODEL", raising=False)
    monkeypatch.delenv("FALLBACK_API_KEY", raising=False)
    monkeypatch.delenv("APOLLO_API_KEY", raising=False)

    seed_db(db_path=db_file)
    with TestClient(app) as tc:
        authenticate(tc)
        yield tc


def test_health_and_customer_search(client: TestClient) -> None:
    resp = client.get("/api/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["engines"] == {
        "llm": "local",
        "stt": "none",
        "live_stt": "none",
        "tts": "none",
        "enrich": "mock-apollo",
    }
    assert body["model_loaded"] is True

    search = client.get("/api/customers", params={"q": "Rakesh"})
    assert search.status_code == 200
    matches = search.json()
    assert len(matches) >= 2
    names = {c["name"] for c in matches}
    assert "Rakesh Sharma" in names
    assert "Rakesh Kumar" in names


def test_voice_returns_501_without_stt_key(client: TestClient) -> None:
    resp = client.post(
        "/api/voice",
        data={"rep": "Priya"},
        files={"audio": ("clip.webm", b"fake-webm-bytes", "audio/webm")},
    )
    assert resp.status_code == 501
    body = resp.json()
    assert body["ok"] is False
    assert "STT_API_KEY" in body["detail"]


def test_stt_transcribe_and_health_engine(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import httpx

    monkeypatch.setenv("STT_API_KEY", "test-stt-key")
    monkeypatch.setenv("STT_BASE_URL", "https://api.groq.com/openai/v1")
    monkeypatch.setenv("STT_MODEL", "whisper-large-v3-turbo")

    health_groq = client.get("/api/health").json()
    assert health_groq["engines"]["stt"] == "groq-whisper"

    captured: dict[str, Any] = {}

    class FakeSTTResp:
        status_code = 200

        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict[str, Any]:
            return {"text": "Met Rakesh at Acme Traders. He wants the ₹15,000 annual plan."}

    def fake_post(self: Any, url: str, **kwargs: Any) -> FakeSTTResp:
        captured["url"] = url
        captured["headers"] = kwargs.get("headers")
        captured["data"] = kwargs.get("data")
        captured["files"] = kwargs.get("files")
        return FakeSTTResp()

    monkeypatch.setattr(httpx.Client, "post", fake_post)

    transcript = stt.transcribe(b"fake-webm-bytes", "audio/webm;codecs=opus")
    assert transcript == "Met Rakesh at Acme Traders. He wants the ₹15,000 annual plan."
    assert captured["url"] == "https://api.groq.com/openai/v1/audio/transcriptions"
    assert captured["headers"] == {"Authorization": "Bearer test-stt-key"}
    assert captured["data"] == {
        "model": "whisper-large-v3-turbo",
        "language": "en",
        "response_format": "json",
    }
    assert captured["files"] == {"file": ("note.webm", b"fake-webm-bytes", "audio/webm")}

    monkeypatch.setenv("STT_BASE_URL", "https://api.openai.com/v1")
    health_openai = client.get("/api/health").json()
    assert health_openai["engines"]["stt"] == "openai-whisper"


def test_end_to_end_note_plan_confirm_idempotency_and_crm_state(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Stub call_structured so test never touches network
    def stub_call_structured(prompt: str, schema: Any) -> dict[str, Any]:
        llm.set_last_engine("local")
        return {
            "customer": {
                "name": "Rakesh Sharma",
                "company": "Acme Traders",
                "phone": None,
                "email": None,
            },
            "deal": {
                "stage": "proposal",
                "amount": 15000,
                "product": "Annual plan",
                "competitor": "Competitor X",
            },
            "note": "Met with Rakesh Sharma at Acme Traders regarding the INR 15,000 annual plan. He requested a proposal by Thursday and noted Competitor X.",
            "tasks": [{"title": "Send proposal", "due": "2026-12-26"}],
            "meeting": {
                "title": "Follow-up call",
                "start": "2026-12-26T11:00",
                "attendees": ["Rakesh", "his partner"],
            },
            "signals": {
                "decision_maker": True,
                "budget_discussed": True,
                "competitor_mentioned": True,
                "timeline": "this week",
            },
            "confidence": 0.88,
            "needs_clarification": [],
        }

    monkeypatch.setattr(llm, "call_structured", stub_call_structured)

    stats_before = client.get("/api/stats").json()

    # 1. Create plan from note
    note_resp = client.post(
        "/api/note",
        json={"transcript": DEMO_TRANSCRIPT, "rep": "Priya"},
    )
    assert note_resp.status_code == 200
    payload = note_resp.json()
    assert payload["transcript"] == DEMO_TRANSCRIPT

    plan = payload["plan"]
    assert plan["id"].startswith("plan_")
    assert plan["engine"] == "local"
    assert plan["status"] == "pending"
    assert plan["customer"]["match"]["customer_id"] == 1
    assert plan["customer"]["match"]["company"] == "Acme Traders"
    assert plan["customer"]["new_customer"] is False
    assert plan["deal"]["stage"] == "proposal"
    assert plan["deal"]["amount"] == 15000
    assert plan["enrichment"]["provider"] == "mock-apollo"
    assert 0.0 <= plan["prediction"]["probability"] <= 1.0
    assert plan["prediction"]["tier"] in ("A", "B", "C")
    assert len(plan["prediction"]["drivers"]) == 3

    # Verify nothing written to CRM before confirm
    deal_before = client.get(f"/api/deals/{plan['deal_id']}").json()
    assert deal_before["stage"] == "qualified"

    # 2. Confirm plan
    confirm_resp = client.post(f"/api/plans/{plan['id']}/confirm", json={})
    assert confirm_resp.status_code == 200
    receipt = confirm_resp.json()
    assert receipt["ok"] is True
    assert receipt["already"] is False
    assert receipt["customer_id"] == 1
    assert receipt["deal_id"] == plan["deal_id"]
    assert receipt["stage_before"] == "qualified"
    assert receipt["stage_after"] == "proposal"
    assert isinstance(receipt["note_id"], int)
    assert len(receipt["activity_ids"]) == 1
    assert isinstance(receipt["event_id"], int)
    assert len(receipt["written"]) >= 4

    # 3. Verify SQLite state updated across deals, notes, activities, events
    with get_conn() as conn:
        deal_row = conn.execute("SELECT * FROM deals WHERE id = ?", (receipt["deal_id"],)).fetchone()
        assert deal_row["stage"] == "proposal"
        assert deal_row["amount"] == 15000
        assert deal_row["competitor"] == "Competitor X"

        note_row = conn.execute("SELECT * FROM notes WHERE id = ?", (receipt["note_id"],)).fetchone()
        assert note_row is not None
        assert "Acme Traders" in note_row["body"]

        act_row = conn.execute(
            "SELECT * FROM activities WHERE id = ?",
            (receipt["activity_ids"][0],),
        ).fetchone()
        assert act_row is not None
        assert act_row["title"] == "Send proposal"
        assert act_row["due_date"] == "2026-12-26"

        ev_row = conn.execute("SELECT * FROM events WHERE id = ?", (receipt["event_id"],)).fetchone()
        assert ev_row is not None
        assert ev_row["title"] == "Follow-up call"
        assert ev_row["start_at"] == "2026-12-26T11:00"
        assert ev_row["end_at"] == "2026-12-26T11:30"

    # 4. Second confirm is idempotent and sets already=True
    second_resp = client.post(f"/api/plans/{plan['id']}/confirm", json={})
    assert second_resp.status_code == 200
    second = second_resp.json()
    assert second["ok"] is True
    assert second["already"] is True
    assert second["note_id"] == receipt["note_id"]
    assert second["deal_id"] == receipt["deal_id"]

    # 5. Stats incremented accurately
    stats_after = client.get("/api/stats").json()
    assert stats_after["notes_created"] == stats_before["notes_created"] + 1
    assert stats_after["minutes_saved"] == stats_after["notes_created"] * 4.0


def test_ambiguous_customer_picker_and_cancel_plan(client: TestClient) -> None:
    # Uses built-in deterministic fallback extractor (no keys required, zero network)
    ambig_resp = client.post(
        "/api/note",
        json={"transcript": "Met Rakesh today. He wants a proposal for ₹20,000 annual plan.", "rep": "Priya"},
    )
    assert ambig_resp.status_code == 200
    plan = ambig_resp.json()["plan"]
    assert plan["customer"]["needs_customer_choice"] is True
    assert len(plan["customer"]["candidates"]) >= 2

    # Confirming without customer_id must fail with 400
    bad_confirm = client.post(f"/api/plans/{plan['id']}/confirm", json={})
    assert bad_confirm.status_code == 400

    # Confirming with explicit customer_id=2 (Rakesh Kumar / Balaji Hardware) succeeds
    good_confirm = client.post(f"/api/plans/{plan['id']}/confirm", json={"customer_id": 2})
    assert good_confirm.status_code == 200
    assert good_confirm.json()["customer_id"] == 2

    # Create another plan and cancel it -> nothing written
    cancel_note = client.post(
        "/api/note",
        json={"transcript": "Met Meera Iyer at Lumina Interiors about the ₹15,000 plan.", "rep": "Priya"},
    ).json()["plan"]
    c_res = client.post(f"/api/plans/{cancel_note['id']}/cancel")
    assert c_res.status_code == 200
    assert c_res.json()["ok"] is True

    after_cancel = client.post(f"/api/plans/{cancel_note['id']}/confirm", json={})
    assert after_cancel.status_code == 400


def test_deals_list_predict_and_prep(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    deals_resp = client.get("/api/deals")
    assert deals_resp.status_code == 200
    deals = deals_resp.json()
    assert len(deals) >= 10
    first = deals[0]
    assert "probability" in first
    assert 0.0 <= first["probability"] <= 1.0
    assert first["tier"] in ("A", "B", "C")
    assert first["customer"] is not None

    deal_id = first["id"]

    # Re-score endpoint
    pred_resp = client.post(f"/api/deals/{deal_id}/predict")
    assert pred_resp.status_code == 200
    pred_body = pred_resp.json()
    assert 0.0 <= pred_body["probability"] <= 1.0
    assert len(pred_body["drivers"]) == 3

    # Prep brief endpoint (monkeypatched LLM + verify caching avoids second LLM call)
    calls = {"count": 0}

    def stub_prep_llm(prompt: str, schema: Any) -> dict[str, Any]:
        calls["count"] += 1
        llm.set_last_engine("local")
        return {
            "questions": [
                "How do your field reps currently log dealer visits?",
                "What timeline is your partner targeting for rollout?",
                "Can we kick off a 7-day pilot on Monday?",
            ],
            "offer": "Annual plan at INR 15,000 with free team onboarding.",
            "likely_objection": "Reps hate typing — emphasize 30s voice notes with tap-to-confirm.",
            "opening_line": "Appreciate your time today — let's review your field rollout in 10 minutes.",
            "checklist": ["Confirm seat count", "Demo voice capture", "Lock pilot start date"],
        }

    monkeypatch.setattr(llm, "call_structured", stub_prep_llm)

    prep_resp = client.post(f"/api/deals/{deal_id}/prep")
    assert prep_resp.status_code == 200
    brief = prep_resp.json()
    assert len(brief["questions"]) == 3
    assert brief["offer"]
    assert brief["likely_objection"]
    assert brief["opening_line"]
    assert len(brief["checklist"]) >= 3
    assert calls["count"] == 1

    # Second call hits SQLite snapshot cache without re-invoking LLM
    prep_cached = client.post(f"/api/deals/{deal_id}/prep")
    assert prep_cached.status_code == 200
    assert calls["count"] == 1


def test_new_customer_creation_and_fallback_http_llm(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import json as _json
    import httpx

    monkeypatch.setenv("FALLBACK_API_KEY", "test-dummy-key")
    monkeypatch.setenv("FALLBACK_BASE_URL", "https://api.deepseek.com")

    class FakeResp:
        status_code = 200

        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict[str, Any]:
            content = _json.dumps(
                {
                    "customer": {
                        "name": "Vikram Rao",
                        "company": "Nova Solar Systems",
                        "phone": "+91-98111-22334",
                        "email": "vikram@novasolar.in",
                    },
                    "deal": {
                        "stage": "proposal",
                        "amount": 48000,
                        "product": "Solar Field Plan",
                        "competitor": None,
                    },
                    "note": "Met Vikram Rao at Nova Solar Systems; he requested a proposal for the INR 48,000 plan.",
                    "tasks": [{"title": "Email solar proposal", "due": "2026-12-28"}],
                    "meeting": None,
                    "signals": {
                        "decision_maker": True,
                        "budget_discussed": True,
                        "competitor_mentioned": False,
                        "timeline": "next week",
                    },
                    "confidence": 0.9,
                    "needs_clarification": [],
                }
            )
            return {"choices": [{"message": {"content": content}}]}

    monkeypatch.setattr(httpx.Client, "post", lambda self, url, **kwargs: FakeResp())

    note_res = client.post(
        "/api/note",
        json={"transcript": "Met Vikram Rao at Nova Solar Systems, wants ₹48,000 solar plan proposal.", "rep": "Arjun"},
    )
    assert note_res.status_code == 200
    plan = note_res.json()["plan"]
    assert plan["engine"] == "deepseek"  # OpenAI-compatible fallback provider is reported by name
    assert plan["customer"]["new_customer"] is True

    confirm_res = client.post(f"/api/plans/{plan['id']}/confirm")
    assert confirm_res.status_code == 200
    receipt = confirm_res.json()
    assert receipt["ok"] is True
    assert receipt["stage_before"] is None
    assert receipt["stage_after"] == "proposal"
    assert receipt["customer_id"] > 26

