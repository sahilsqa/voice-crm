"""Tests for natural conversational turn-taking (continuing heuristic, ack-only path, WS turn merge)."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
import time
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app import coach, config, live_stt, llm
from app.main import app
from scripts.seed import seed_db
from scripts.train import train_and_save
from tests.auth_support import authenticate


@pytest.fixture(scope="session", autouse=True)
def ensure_trained_model() -> None:
    train_and_save()


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    db_file = tmp_path / "test_natural_turn.db"
    monkeypatch.setenv("DB_PATH", str(db_file))
    monkeypatch.setenv("AUTO_SEED", "0")
    monkeypatch.delenv("SARVAM_API_KEY", raising=False)
    monkeypatch.delenv("FALLBACK_API_KEY", raising=False)
    monkeypatch.delenv("APOLLO_API_KEY", raising=False)
    monkeypatch.delenv("TURN_MERGE_MS", raising=False)
    seed_db(db_path=db_file)
    with TestClient(app) as tc:
        authenticate(tc)
        yield tc


def test_turn_merge_ms_config(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TURN_MERGE_MS", raising=False)
    assert config.get_turn_merge_ms() == 900

    monkeypatch.setenv("TURN_MERGE_MS", "250")
    assert config.get_turn_merge_ms() == 250

    monkeypatch.setenv("TURN_MERGE_MS", "invalid")
    assert config.get_turn_merge_ms() == 900


def test_is_continuing_heuristic_cases() -> None:
    # Complete sentences with terminal punctuation -> False (regardless of word count)
    assert coach._is_continuing("We need it live by next month.") is False
    assert coach._is_continuing("Are they evaluating any competitor right now?") is False
    assert coach._is_continuing("We need it next month.") is False
    assert coach._is_continuing("He is the Director.") is False
    assert coach._is_continuing("Yes.") is False
    assert coach._is_continuing("budget is 90000.") is False

    # >= 6-word message ending in a number/amount -> False
    assert coach._is_continuing("Yes the owner approved budget of 90000") is False

    # Short unpunctuated fragments (< 6 words) -> True
    assert coach._is_continuing("budget is 90000") is True
    assert coach._is_continuing("and also") is True

    # No terminal punctuation on non-numeric ending -> True
    assert coach._is_continuing("basically they said the price is high") is True
    assert coach._is_continuing("We need it live by next month") is True

    # Trailing conjunction / filler words and ellipsis -> True
    assert coach._is_continuing("We met Rakesh at Acme Traders and") is True
    assert coach._is_continuing("He liked the demo a lot so.") is True
    assert coach._is_continuing("They want to evaluate Mera.work first...") is True

    # Empty -> True
    assert coach._is_continuing("   ") is True


def test_coach_reply_short_punctuated_sentence_speaks_and_unpunctuated_acks(
    client: TestClient,
) -> None:
    start = client.post("/api/coach/start", json={"customer_id": 4, "rep": "Priya"}).json()
    sid = start["session_id"]

    # Short punctuated sentence must be treated as a complete turn (not ack-only)
    resp = client.post(f"/api/coach/{sid}/reply", json={"message": "He is the Director."})
    assert resp.status_code == 200
    body = resp.json()

    assert body["ack_only"] is False
    assert body["conversation_state"] != "listening_for_rep"
    assert body["next_question"] is not None
    coach_msg = body["messages"][-1]
    assert coach_msg["role"] == "coach"
    assert coach_msg["content"] != "Got it — noted."
    assert coach_msg["content"] != "Got it — noted, keep going."

    # Short unpunctuated fragment still takes the ack-only path
    frag = client.post(f"/api/coach/{sid}/reply", json={"message": "budget is 90000"})
    assert frag.status_code == 200
    frag_body = frag.json()
    assert frag_body["ack_only"] is True
    assert frag_body["conversation_state"] == "listening_for_rep"
    assert frag_body["next_question"] is None


def test_coach_reply_continuing_ack_only_skips_llm_and_extracts_slots(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    start = client.post("/api/coach/start", json={"customer_id": 4, "rep": "Priya"}).json()
    sid = start["session_id"]
    assert start["ack_only"] is False
    assert start["conversation_state"] == "ready_for_question"

    def should_not_call_llm(*args: Any, **kwargs: Any) -> dict[str, Any]:
        raise AssertionError("llm.call_structured must not be called on continuing ack-only turn")

    monkeypatch.setattr(llm, "call_structured", should_not_call_llm)

    resp = client.post(f"/api/coach/{sid}/reply", json={"message": "budget is 90000"})
    assert resp.status_code == 200
    body = resp.json()

    assert body["ack_only"] is True
    assert body["conversation_state"] == "listening_for_rep"
    assert body["next_question"] is None
    assert body["slots"]["amount"] == 90000
    assert body["slots"]["budget"] == "90000"

    ack_msg = body["messages"][-1]
    assert ack_msg["role"] == "coach"
    assert 0 < len(ack_msg["content"]) <= 40
    assert len(ack_msg["content"].split()) <= 6
    assert body["messages"][-2]["role"] == "rep"
    assert body["messages"][-2]["content"] == "budget is 90000"

    # Reloaded session preserves ack_only and conversation_state
    persisted = client.get(f"/api/coach/{sid}").json()
    assert persisted["ack_only"] is True
    assert persisted["conversation_state"] == "listening_for_rep"
    assert persisted["next_question"] is None
    assert persisted["slots"]["amount"] == 90000


def test_coach_reply_complete_message_runs_normal_flow_and_brief_complete(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    start = client.post("/api/coach/start", json={"customer_id": 4, "rep": "Priya"}).json()
    sid = start["session_id"]

    seen_prompts: list[str] = []
    real_call = llm.call_structured

    def spy_call(prompt: str, schema: Any) -> dict[str, Any]:
        seen_prompts.append(prompt)
        return real_call(prompt, schema)

    monkeypatch.setattr(llm, "call_structured", spy_call)

    # 1. Complete answer that fills timeline (pain still missing -> ready_for_question)
    r1 = client.post(
        f"/api/coach/{sid}/reply",
        json={"message": "We need Mera.work live by next month."},
    )
    assert r1.status_code == 200
    body1 = r1.json()
    assert len(seen_prompts) == 1
    assert "REP_IS_CONTINUING: false" in seen_prompts[0]
    assert body1["ack_only"] is False
    assert body1["conversation_state"] == "ready_for_question"
    assert body1["slots"]["timeline"] is not None
    assert body1["next_question"] is not None

    # 2. Complete answer filling the last missing slot (pain) -> brief_complete, no new question
    r2 = client.post(
        f"/api/coach/{sid}/reply",
        json={"message": "Their biggest pain is manual attendance tracking across field teams."},
    )
    assert r2.status_code == 200
    body2 = r2.json()
    assert len(seen_prompts) == 2
    assert "ALL_SLOTS_FILLED: true" in seen_prompts[1]
    assert body2["ack_only"] is False
    assert body2["conversation_state"] == "brief_complete"
    assert body2["next_question"] is None
    assert "log this and book the call" in body2["messages"][-1]["content"].lower()


def test_relay_websocket_merges_consecutive_finals(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SARVAM_API_KEY", "test-key")
    monkeypatch.setenv("TURN_MERGE_MS", "220")

    class TwoUtteranceUpstreamWS:
        def __init__(self) -> None:
            self._queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
            self._started = False

        async def _produce(self) -> None:
            await self._queue.put({"event": "session.begin", "request_id": "req-merge"})
            await asyncio.sleep(0.02)
            await self._queue.put({"event": "vad.speech_start", "utterance_idx": 0})
            await self._queue.put(
                {"event": "transcript.partial", "utterance_idx": 0, "text": "Met Rakesh"}
            )
            await self._queue.put(
                {
                    "event": "transcript.final",
                    "utterance_idx": 0,
                    "text": "Met Rakesh at Acme Traders.",
                }
            )
            # Second utterance arrives within the TURN_MERGE_MS window
            await asyncio.sleep(0.08)
            await self._queue.put(
                {
                    "event": "transcript.final",
                    "utterance_idx": 1,
                    "text": "He wants the annual plan by Thursday.",
                }
            )
            # Wait past TURN_MERGE_MS so debounce timer fires before session.end
            await asyncio.sleep(0.40)
            await self._queue.put({"event": "session.end", "request_id": "req-merge"})
            await self._queue.put(None)

        async def send_realtime_end(self, _msg: Any) -> None:
            await self._queue.put({"event": "session.end"})
            await self._queue.put(None)

        def __aiter__(self):
            if not self._started:
                self._started = True
                asyncio.create_task(self._produce())
            return self

        async def __anext__(self) -> dict[str, Any]:
            item = await self._queue.get()
            if item is None:
                raise StopAsyncIteration
            return item

    @asynccontextmanager
    async def fake_connector(**_kwargs: Any):
        yield TwoUtteranceUpstreamWS()

    monkeypatch.setattr(live_stt, "open_sarvam_realtime_ws", fake_connector)

    events: list[dict[str, Any]] = []
    t0 = time.monotonic()
    with client.websocket_connect("/ws/stt") as ws:
        while True:
            try:
                ev = ws.receive_json()
                events.append(ev)
            except Exception:
                break
    elapsed = time.monotonic() - t0

    finals = [e for e in events if e.get("type") == "final"]
    partials = [e for e in events if e.get("type") == "partial"]
    assert len(partials) == 1
    assert len(finals) == 1
    assert finals[0]["text"] == (
        "Met Rakesh at Acme Traders. He wants the annual plan by Thursday."
    )
    assert elapsed >= 0.25


def test_relay_websocket_flushes_pending_final_on_session_end(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SARVAM_API_KEY", "test-key")
    # Very large merge window to prove session.end flushes immediately without waiting 5s
    monkeypatch.setenv("TURN_MERGE_MS", "5000")

    class QuickEndUpstreamWS:
        def __init__(self) -> None:
            self._items = [
                {"event": "session.begin"},
                {"event": "transcript.final", "text": "Part one."},
                {"event": "transcript.final", "text": "Part two."},
                {"event": "session.end"},
            ]

        async def send_realtime_end(self, _msg: Any) -> None:
            return None

        def __aiter__(self):
            return self

        async def __anext__(self) -> dict[str, Any]:
            if not self._items:
                raise StopAsyncIteration
            return self._items.pop(0)

    @asynccontextmanager
    async def fake_connector(**_kwargs: Any):
        yield QuickEndUpstreamWS()

    monkeypatch.setattr(live_stt, "open_sarvam_realtime_ws", fake_connector)

    t0 = time.monotonic()
    events: list[dict[str, Any]] = []
    with client.websocket_connect("/ws/stt") as ws:
        while True:
            try:
                events.append(ws.receive_json())
            except Exception:
                break
    elapsed = time.monotonic() - t0

    finals = [e for e in events if e.get("type") == "final"]
    assert len(finals) == 1
    assert finals[0]["text"] == "Part one. Part two."
    assert elapsed < 1.5
