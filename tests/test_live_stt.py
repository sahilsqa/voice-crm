"""Tests for live streaming STT (PCM16 conversion, sentence split, config/health, WS relay)."""

from __future__ import annotations

import asyncio
import base64
from contextlib import asynccontextmanager
from pathlib import Path
import struct
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app import config, live_stt
from app.main import app
from scripts.seed import seed_db
from scripts.train import train_and_save
from tests.auth_support import authenticate


@pytest.fixture(scope="session", autouse=True)
def ensure_trained_model() -> None:
    train_and_save()


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    db_file = tmp_path / "test_live_stt.db"
    monkeypatch.setenv("DB_PATH", str(db_file))
    monkeypatch.setenv("AUTO_SEED", "0")
    monkeypatch.delenv("SARVAM_API_KEY", raising=False)
    monkeypatch.delenv("LIVE_STT_URL", raising=False)
    monkeypatch.delenv("LIVE_STT_MODEL", raising=False)
    monkeypatch.delenv("LIVE_STT_SILENCE_MS", raising=False)
    monkeypatch.delenv("LIVE_STT_LANGUAGE", raising=False)
    monkeypatch.delenv("LIVE_STT_ENABLED", raising=False)
    monkeypatch.delenv("STT_LANGUAGE", raising=False)
    monkeypatch.delenv("FALLBACK_API_KEY", raising=False)

    seed_db(db_path=db_file)
    with TestClient(app) as tc:
        authenticate(tc)
        yield tc


def test_float32_to_pcm16_length_and_clamp() -> None:
    assert live_stt.float32_to_pcm16([]) == b""

    samples = [0.0, 0.5, -0.5, 1.0, -1.0, 1.75, -2.5]
    raw = live_stt.float32_to_pcm16(samples)
    assert len(raw) == len(samples) * 2

    vals = struct.unpack(f"<{len(samples)}h", raw)
    assert vals[0] == 0
    assert vals[1] in (16383, 16384)
    assert vals[2] == -16384
    assert vals[3] == 32767
    assert vals[4] == -32768
    assert vals[5] == 32767
    assert vals[6] == -32768


def test_split_sentences() -> None:
    assert live_stt.split_sentences("") == []
    assert live_stt.split_sentences("   ") == []
    assert live_stt.split_sentences("Single phrase without period") == [
        "Single phrase without period"
    ]
    assert live_stt.split_sentences(
        "Ask about budget first.  Confirm who signs off! Ready for a Thursday call?"
    ) == [
        "Ask about budget first.",
        "Confirm who signs off!",
        "Ready for a Thursday call?",
    ]


def test_live_stt_config_and_health(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Default with no SARVAM_API_KEY
    assert config.get_live_stt_url() == "wss://api.sarvam.ai/speech-to-text-realtime/ws"
    assert config.get_live_stt_model() == "saaras:v4"
    assert config.get_live_stt_silence_ms() == 450
    assert config.get_live_stt_language() == "en-IN"
    assert config.is_live_stt_enabled() is False

    r_none = client.get("/api/health")
    assert r_none.status_code == 200
    assert r_none.json()["engines"]["live_stt"] == "none"

    # With SARVAM_API_KEY + overrides
    monkeypatch.setenv("SARVAM_API_KEY", "test-key")
    monkeypatch.setenv("LIVE_STT_MODEL", "saaras:v3-realtime")
    monkeypatch.setenv("LIVE_STT_SILENCE_MS", "600")
    monkeypatch.setenv("STT_LANGUAGE", "hi-IN")
    assert config.get_live_stt_model() == "saaras:v3-realtime"
    assert config.get_live_stt_silence_ms() == 600
    assert config.get_live_stt_language() == "hi-IN"
    assert config.is_live_stt_enabled() is True

    monkeypatch.setenv("LIVE_STT_LANGUAGE", "auto")
    assert config.get_live_stt_language() == "auto"

    r_ok = client.get("/api/health")
    assert r_ok.status_code == 200
    assert r_ok.json()["engines"]["live_stt"] == "sarvam-realtime"

    # Explicit disable via LIVE_STT_ENABLED=0
    monkeypatch.setenv("LIVE_STT_ENABLED", "0")
    assert config.is_live_stt_enabled() is False
    assert client.get("/api/health").json()["engines"]["live_stt"] == "none"


def test_ws_stt_unavailable_without_key(client: TestClient) -> None:
    with client.websocket_connect("/ws/stt") as ws:
        ev = ws.receive_json()
        assert ev["type"] == "error"
        assert "SARVAM_API_KEY" in ev["message"]


def test_ws_stt_relay_handles_vad_and_final(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SARVAM_API_KEY", "test-key")

    received_audio: list[bytes] = []
    ended = {"called": False}

    class FakeUpstreamWS:
        def __init__(self) -> None:
            self._queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
            self._queue.put_nowait({"event": "session.begin", "request_id": "req-1"})

        async def send_realtime_audio_input(self, msg: Any) -> None:
            raw = base64.b64decode(msg.audio)
            received_audio.append(raw)
            if len(received_audio) == 1:
                await self._queue.put({"event": "vad.speech_start", "utterance_idx": 0})
                await self._queue.put(
                    {"event": "transcript.partial", "utterance_idx": 0, "text": "Met Rakesh"}
                )
            elif len(received_audio) == 2:
                await self._queue.put({"event": "vad.speech_end", "utterance_idx": 0})
                await self._queue.put(
                    {
                        "event": "transcript.final",
                        "utterance_idx": 0,
                        "text": "Met Rakesh at Acme Traders.",
                    }
                )

        async def send_realtime_end(self, _msg: Any) -> None:
            ended["called"] = True
            await self._queue.put({"event": "session.end", "request_id": "req-1"})
            await self._queue.put(None)

        async def send_realtime_ping(self, _msg: Any) -> None:
            return None

        def __aiter__(self):
            return self

        async def __anext__(self) -> dict[str, Any]:
            item = await self._queue.get()
            if item is None:
                raise StopAsyncIteration
            return item

    fake_upstream = FakeUpstreamWS()

    @asynccontextmanager
    async def fake_connector(**_kwargs: Any):
        yield fake_upstream

    monkeypatch.setattr(live_stt, "open_sarvam_realtime_ws", fake_connector)

    chunk1 = live_stt.float32_to_pcm16([0.1, -0.1, 0.25, -0.25])
    chunk2 = live_stt.float32_to_pcm16([0.0, 0.0, 0.0, 0.0])

    with client.websocket_connect("/ws/stt") as ws:
        ev_ready = ws.receive_json()
        assert ev_ready == {"type": "ready"}

        ws.send_bytes(chunk1)
        ev_start = ws.receive_json()
        assert ev_start["type"] == "speech_start"
        assert isinstance(ev_start["at"], int)

        ev_partial = ws.receive_json()
        assert ev_partial == {"type": "partial", "text": "Met Rakesh"}

        ws.send_bytes(chunk2)
        ev_final = ws.receive_json()
        assert ev_final["type"] == "final"
        assert ev_final["text"] == "Met Rakesh at Acme Traders."
        assert isinstance(ev_final["at"], int)

        ws.send_json({"type": "end"})

    assert received_audio == [chunk1, chunk2]
    assert ended["called"] is True


def test_ws_stt_forwards_upstream_error(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SARVAM_API_KEY", "test-key")

    class ErrorUpstreamWS:
        def __init__(self) -> None:
            self._items = [
                {"event": "session.begin"},
                {"event": "error", "code": "bad_audio", "message": "Invalid PCM", "is_fatal": True},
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
        yield ErrorUpstreamWS()

    monkeypatch.setattr(live_stt, "open_sarvam_realtime_ws", fake_connector)

    with client.websocket_connect("/ws/stt") as ws:
        assert ws.receive_json() == {"type": "ready"}
        err = ws.receive_json()
        assert err == {"type": "error", "message": "Invalid PCM"}


def test_open_sarvam_realtime_ws_fallback_model(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SARVAM_API_KEY", "test-key")
    monkeypatch.delenv("LIVE_STT_MODEL", raising=False)
    monkeypatch.delenv("LIVE_STT_SILENCE_MS", raising=False)

    attempts: list[dict[str, Any]] = []

    class FakeStreamingClient:
        @asynccontextmanager
        async def connect(self, **kwargs: Any):
            attempts.append(kwargs)
            if kwargs["model"] == "saaras:v4":
                raise RuntimeError("model saaras:v4 rejected")
            yield "FAKE_WS"

    class FakeSarvamAI:
        def __init__(self, **_kwargs: Any) -> None:
            self.speech_to_text_realtime_streaming = FakeStreamingClient()

    monkeypatch.setattr(live_stt, "AsyncSarvamAI", FakeSarvamAI)

    async def _run() -> str:
        async with live_stt.open_sarvam_realtime_ws() as ws:
            return ws

    result = asyncio.run(_run())
    assert result == "FAKE_WS"
    assert len(attempts) == 2
    assert attempts[0]["model"] == "saaras:v4"
    assert attempts[0]["stream_type"] == "fast"
    assert attempts[0]["endpointing"] == "vad"
    assert attempts[0]["encoding"] == "linear16"
    assert attempts[0]["sample_rate"] == "16000"
    assert attempts[0]["silence_duration_ms"] == "450"
    assert attempts[1]["model"] == "saaras:v3-realtime"
