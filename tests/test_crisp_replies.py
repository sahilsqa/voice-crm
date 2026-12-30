"""Tests for crisp coach replies, output clamping, LLM max_tokens, and TTS length cap."""

from __future__ import annotations

import base64
import json
import re
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app import coach, llm, tts
from app.main import app
from app.models import CoachTurn
from scripts.seed import seed_db
from scripts.train import train_and_save


@pytest.fixture(scope="session", autouse=True)
def ensure_trained_model() -> None:
    train_and_save()


@pytest.fixture()
def db_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    db_file = tmp_path / "test_crisp.db"
    monkeypatch.setenv("DB_PATH", str(db_file))
    monkeypatch.setenv("AUTO_SEED", "0")
    monkeypatch.delenv("SARVAM_API_KEY", raising=False)
    monkeypatch.delenv("STT_API_KEY", raising=False)
    monkeypatch.delenv("FALLBACK_API_KEY", raising=False)
    monkeypatch.delenv("APOLLO_API_KEY", raising=False)
    seed_db(db_path=db_file)
    return db_file


def _count_sentences(text: str) -> int:
    cleaned = text.strip()
    if not cleaned:
        return 0
    parts = [s for s in re.split(r"(?<=[.!?])\s+", cleaned) if s.strip()]
    return len(parts)


def test_coach_reply_clamps_long_four_sentence_reply(
    db_env: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _ = db_env
    session = coach.start_session(customer_id=4, rep="Priya")
    sid = session["session_id"]

    long_reply = (
        "**Certainly**, here is a thorough breakdown of the Kumar & Sons opportunity in manufacturing "
        "covering `Mera.work` attendance and activity tracking. "
        "We see strong momentum with peer accounts like Narmada Packaging already live across multiple teams. "
        "You should definitely bring up automated timesheets, GPS check-ins, and manager dashboards during your next call "
        "while also confirming procurement timelines and legal review steps. "
        "Finally, let us also double-check whether the finance director needs a separate demo before final commercial sign-off "
        "so there are no last-minute surprises before month end!"
    )
    assert len(long_reply) > 550
    assert _count_sentences(long_reply) == 4

    def fake_call_structured(prompt: str, schema: Any) -> dict[str, Any]:
        llm.set_last_engine("deepseek")
        return {
            "slot_updates": {},
            "reply": long_reply,
            "next_question": "When do they want Mera.work live?",
            "talking_points": ["Lead with peer proof.", "Confirm go-live date."],
            "private_notes": "Keep call focused on timeline.",
            "opening_line": "Hi S. Kumar, quick update on Mera.work.",
        }

    monkeypatch.setattr(llm, "call_structured", fake_call_structured)

    updated = coach.reply(sid, "Met the team briefly today to review the rollout.")
    last_msg = updated["messages"][-1]
    assert last_msg["role"] == "coach"
    content = last_msg["content"]
    assert len(content) <= 220
    assert _count_sentences(content) <= 2
    assert "**" not in content
    assert "`" not in content


def test_coach_reply_clamps_talking_points_private_notes_and_next_question(
    db_env: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _ = db_env
    session = coach.start_session(customer_id=4, rep="Priya")
    sid = session["session_id"]

    long_tps = [f"- **Point {i}** " + ("detail " * 35) for i in range(1, 6)]
    assert len(long_tps) == 5
    assert all(len(tp) > 200 for tp in long_tps)

    long_private_notes = "Internal summary note " * 25
    long_next_question = "Could you please verify with the entire leadership committee whether " + ("budget approval " * 12) + "?"
    long_opening = "Hello there and thank you so much for taking time out of your very busy schedule " * 4

    def fake_call_structured(prompt: str, schema: Any) -> dict[str, Any]:
        llm.set_last_engine("deepseek")
        return {
            "slot_updates": {},
            "reply": "Noted. Confirm their go-live date?",
            "next_question": long_next_question,
            "talking_points": long_tps,
            "private_notes": long_private_notes,
            "opening_line": long_opening,
        }

    monkeypatch.setattr(llm, "call_structured", fake_call_structured)

    updated = coach.reply(sid, "They want to move quickly on this rollout.")
    notes = updated["notes"]

    assert len(notes["talking_points"]) == 3
    assert all(len(tp) <= 140 for tp in notes["talking_points"])
    assert len(notes["private_notes"]) <= 320
    assert updated["next_question"] is not None
    assert len(updated["next_question"]) <= 120
    assert notes["opening_line"] is not None
    assert len(notes["opening_line"]) <= 160


def test_tts_synthesize_caps_text_at_600_chars(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SARVAM_API_KEY", "test-key")
    captured: dict[str, Any] = {}
    encoded = base64.b64encode(b"MP3BYTES").decode("ascii")

    class FakeResp:
        status_code = 200

        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict[str, Any]:
            return {"audios": [encoded]}

    def fake_post(self: Any, url: str, **kwargs: Any) -> FakeResp:
        captured["url"] = url
        captured["json"] = kwargs.get("json")
        return FakeResp()

    monkeypatch.setattr(httpx.Client, "post", fake_post)

    long_text = "A" * 2000
    audio = tts.synthesize(long_text)
    assert audio == b"MP3BYTES"
    assert len(captured["json"]["text"]) <= 600
    assert len(captured["json"]["text"]) == 600


def test_call_openai_compatible_sets_max_tokens_400(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FALLBACK_BASE_URL", "https://api.deepseek.com")
    monkeypatch.setenv("FALLBACK_MODEL", "deepseek-chat")
    captured: dict[str, Any] = {}

    turn_json = json.dumps(
        {
            "slot_updates": {},
            "reply": "Got it. When do they go live?",
            "next_question": "When do they go live?",
            "talking_points": ["Lead with peer proof."],
            "private_notes": "Solid momentum.",
            "opening_line": "Hi there, quick Mera.work walkthrough.",
        }
    )

    class FakeResp:
        status_code = 200

        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict[str, Any]:
            return {"choices": [{"message": {"content": turn_json}}]}

    def fake_post(self: Any, url: str, **kwargs: Any) -> FakeResp:
        captured["url"] = url
        captured["json"] = kwargs.get("json")
        return FakeResp()

    monkeypatch.setattr(httpx.Client, "post", fake_post)

    res = llm._call_openai_compatible("test prompt", CoachTurn, api_key="sk-test")
    assert res["reply"] == "Got it. When do they go live?"
    assert captured["json"]["max_tokens"] == 400


def test_crisp_reply_strips_markdown_and_local_fallback_is_crisp(db_env: Path) -> None:
    _ = db_env
    cleaned = coach.crisp_reply("  - **Great**   `Mera.work`   update!\n- Ready?  ")
    assert cleaned == "Great Mera.work update! Ready?"

    # Very long single sentence gets cut cleanly at word boundary with ellipsis
    one_long = "word " * 80
    cut = coach.crisp_reply(one_long)
    assert len(cut) <= 220
    assert cut.endswith("…")

    # Local fallback start + reply stays crisp without external keys
    from tests.auth_support import authenticate

    with TestClient(app) as tc:
        authenticate(tc)
        start = tc.post("/api/coach/start", json={"customer_id": 4}).json()
        assert len(start["messages"][0]["content"]) <= 220
        assert len(start["notes"]["talking_points"]) <= 3
        assert len(start["notes"]["private_notes"]) <= 320

        rep = tc.post(
            f"/api/coach/{start['session_id']}/reply",
            json={"message": "We want to go live next month and pain is manual attendance"},
        ).json()
        assert len(rep["messages"][-1]["content"]) <= 220
        assert len(rep["notes"]["talking_points"]) <= 3
        assert len(rep["notes"]["private_notes"]) <= 320
