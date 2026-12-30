"""Tests for the streaming coach reply, decision-maker name capture and always-sync behaviour."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app import coach, llm
from app.main import app
from scripts.seed import seed_db
from scripts.train import train_and_save
from tests.auth_support import authenticate


@pytest.fixture(scope="session", autouse=True)
def ensure_trained_model() -> None:
    train_and_save()


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    db_file = tmp_path / "test_speed.db"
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


def _parse_ndjson(text: str) -> list[dict[str, Any]]:
    return [json.loads(line) for line in text.strip().split("\n") if line.strip()]


# --------------------------------------------------------------------------- extractor


def test_incremental_reply_extractor_splits_sentences_with_numbers_and_escapes() -> None:
    reply = 'Good — ₹35,000 is a solid budget. He said "yes" to the demo. When does he want it live?'
    full_json = json.dumps({"slot_updates": {"amount": 35000}, "reply": reply, "next_question": None})
    # feed in tiny chunks to simulate token streaming
    deltas = [full_json[i : i + 3] for i in range(0, len(full_json), 3)]
    out = list(llm.extract_reply_sentences(deltas))
    assert out == [
        "Good — ₹35,000 is a solid budget.",
        'He said "yes" to the demo.',
        "When does he want it live?",
    ]


# --------------------------------------------------------------------------- streaming endpoint


def test_reply_stream_endpoint_ndjson_local_engine(client: TestClient) -> None:
    start = client.post("/api/coach/start", json={"customer_id": 4, "rep": "Priya"}).json()
    sid = start["session_id"]
    resp = client.post(f"/api/coach/{sid}/reply/stream", json={"message": "He wants it live next month and the budget is 35000."})
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("application/x-ndjson")
    events = _parse_ndjson(resp.text)
    types = [e["type"] for e in events]
    assert "session" in types
    assert types[-1] == "session"
    sentences = [e["text"] for e in events if e["type"] == "sentence"]
    assert sentences, "expected at least one streamed sentence"
    session = events[-1]["session"]
    for key in ("session_id", "messages", "slots", "next_question", "conversation_state", "ack_only"):
        assert key in session
    # the streamed sentences correspond to the stored coach message
    coach_msg = [m for m in session["messages"] if m["role"] == "coach"][-1]["content"]
    assert coach_msg.split("?")[0][:20] in " ".join(sentences)


def test_reply_stream_unknown_session_404(client: TestClient) -> None:
    resp = client.post("/api/coach/cs_missing/reply/stream", json={"message": "hello there friend"})
    assert resp.status_code == 404


def test_reply_stream_falls_back_when_stream_fails(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    start = client.post("/api/coach/start", json={"customer_id": 4, "rep": "Priya"}).json()
    sid = start["session_id"]
    monkeypatch.setenv("FALLBACK_API_KEY", "test-key")
    monkeypatch.setattr(llm, "get_fallback_api_key", lambda: "test-key")

    def broken_stream(prompt: str):
        raise RuntimeError("stream boom")
        yield  # pragma: no cover

    monkeypatch.setattr(llm, "stream_coach_turn", broken_stream)

    def fake_call(prompt: str, schema: Any, max_tokens: int = 400) -> dict[str, Any]:
        llm.set_last_engine("deepseek")
        return {
            "slot_updates": {"timeline": "next month"},
            "reply": "Next month works for a pilot. What budget did they mention?",
            "next_question": "What budget did they mention?",
            "talking_points": ["Pilot in 30 days"],
            "private_notes": "Timeline confirmed.",
            "opening_line": "Hi, about next month.",
        }

    monkeypatch.setattr(llm, "call_structured", fake_call)
    resp = client.post(f"/api/coach/{sid}/reply/stream", json={"message": "They want it live next month."})
    assert resp.status_code == 200
    events = _parse_ndjson(resp.text)
    assert events[-1]["type"] == "session"
    assert any(e["type"] == "sentence" for e in events)
    session = events[-1]["session"]
    assert session["slots"]["timeline"] == "next month"


def test_reply_stream_uses_streamed_sentences(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    start = client.post("/api/coach/start", json={"customer_id": 4, "rep": "Priya"}).json()
    sid = start["session_id"]
    monkeypatch.setattr(coach, "get_fallback_api_key", lambda: "test-key")
    monkeypatch.setattr(llm, "stream_coach_turn", lambda prompt: (_ for _ in ()).throw(RuntimeError("stream boom")))

    def fake_stream(prompt: str):
        yield {"type": "sentence", "text": "Thirty-five thousand works well."}
        yield {"type": "sentence", "text": "Who signs off on the budget?"}
        yield {
            "type": "turn",
            "engine": "deepseek",
            "turn": {
                "slot_updates": {"amount": 35000, "timeline": "next month"},
                "reply": "Thirty-five thousand works well. Who signs off on the budget?",
                "next_question": "Who signs off on the budget?",
                "talking_points": ["35k budget"],
                "private_notes": "Budget confirmed.",
                "opening_line": "Hi about the 35k",
            },
        }

    monkeypatch.setattr(llm, "stream_coach_turn", fake_stream)
    resp = client.post(f"/api/coach/{sid}/reply/stream", json={"message": "Budget is 35000 for next month."})
    assert resp.status_code == 200
    events = _parse_ndjson(resp.text)
    sentences = [e["text"] for e in events if e["type"] == "sentence"]
    assert sentences == ["Thirty-five thousand works well.", "Who signs off on the budget?"]
    session = events[-1]["session"]
    assert session["engine"] == "deepseek"
    assert session["slots"]["amount"] == 35000


# --------------------------------------------------------------------------- decision maker name


@pytest.mark.parametrize(
    "message,last_asked",
    [
        ("It's Mr. Arvind and he is.", "decision_maker"),
        ("Arvind is the decision maker.", None),
        ("The decision maker is Mr. Arvind only.", None),
        ("decision maker: arvind", None),
    ],
)
def test_decision_maker_name_extraction(message: str, last_asked: str | None) -> None:
    upd = llm._extract_coach_slot_updates(message, {"decision_maker": None}, last_asked_slot=last_asked)
    assert upd.get("decision_maker") is True
    assert upd.get("decision_maker_name") == "Arvind"


def test_decision_maker_name_not_set_without_name() -> None:
    upd = llm._extract_coach_slot_updates("He is the decision maker.", {"decision_maker": None})
    assert upd.get("decision_maker") is True
    assert not upd.get("decision_maker_name")


def test_decision_maker_name_overwrite() -> None:
    upd = llm._extract_coach_slot_updates(
        "Actually it's Sunita.", {"decision_maker": True, "decision_maker_name": "Arvind"}, last_asked_slot="decision_maker"
    )
    assert upd.get("decision_maker_name") == "Sunita"


def test_decision_maker_name_in_session_reply(client: TestClient) -> None:
    start = client.post("/api/coach/start", json={"rep": "Priya"}).json()
    sid = start["session_id"]
    r1 = client.post(f"/api/coach/{sid}/reply", json={"message": "Met a customer yesterday."}).json()
    assert r1["next_question"]
    asked = r1["next_question"]
    r2 = client.post(f"/api/coach/{sid}/reply", json={"message": "It's Mr. Arvind and he is."}).json()
    assert r2["slots"]["decision_maker"] is True
    assert r2["slots"]["decision_maker_name"] == "Arvind"
    assert asked != r2.get("next_question")


# --------------------------------------------------------------------------- always sync


def test_no_company_call_still_syncs_to_crm(client: TestClient) -> None:
    start = client.post("/api/coach/start", json={"rep": "Priya"}).json()
    sid = start["session_id"]
    turns = [
        "Met a customer yesterday.",
        "It's Mr. Arvind and he is.",
        "He has a budget of about 30000 INR per year.",
        "20 of his employees.",
        "He is evaluating Time Champ.",
    ]
    session = None
    for msg in turns:
        session = client.post(f"/api/coach/{sid}/reply", json={"message": msg}).json()
    assert session is not None
    assert session["customer"] is not None, "a prospect must be created even without a company name"
    assert session["deal"] is not None
    assert session.get("synced", {}).get("ok") is True
    assert session["slots"]["decision_maker"] is True
    assert session["slots"]["decision_maker_name"] == "Arvind"

    crm = client.get("/api/crm/overview").json()
    deal = next((d for d in crm["deals"] if d["id"] == session["deal"]["id"]), None)
    assert deal is not None
    assert deal["amount"] == 30000
    assert deal["decision_maker"] == 1
    assert deal.get("competitor") == "Time Champ"
    notes = [n for n in crm["notes"] if n.get("deal_id") == session["deal"]["id"]]
    assert notes, "conversation note must be written"
    body = notes[0]["body"]
    assert "Arvind" in body and "Time Champ" in body and "20" in body

    # idempotent: second sync does not duplicate the note
    res = client.post(f"/api/coach/{sid}/sync-crm")
    assert res.status_code == 200
    crm2 = client.get("/api/crm/overview").json()
    notes2 = [n for n in crm2["notes"] if n.get("deal_id") == session["deal"]["id"]]
    assert len(notes2) == len(notes)
