"""Tests for Sarvam STT (Saaras v4), Bulbul TTS, /api/tts, /api/coach/{id}/voice, and /api/health."""

from __future__ import annotations

import base64
from pathlib import Path
import shutil
import subprocess
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app import stt, tts
from app.main import app
from scripts.seed import seed_db
from scripts.train import train_and_save
from tests.auth_support import authenticate


@pytest.fixture(scope="session", autouse=True)
def ensure_trained_model() -> None:
    train_and_save()


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    db_file = tmp_path / "test_voice.db"
    monkeypatch.setenv("DB_PATH", str(db_file))
    monkeypatch.setenv("AUTO_SEED", "0")
    monkeypatch.delenv("SARVAM_API_KEY", raising=False)
    monkeypatch.delenv("STT_LANGUAGE", raising=False)
    monkeypatch.delenv("TTS_MODEL", raising=False)
    monkeypatch.delenv("TTS_SPEAKER", raising=False)
    monkeypatch.delenv("TTS_LANGUAGE", raising=False)
    monkeypatch.delenv("STT_API_KEY", raising=False)
    monkeypatch.delenv("STT_BASE_URL", raising=False)
    monkeypatch.delenv("STT_MODEL", raising=False)
    monkeypatch.delenv("FALLBACK_API_KEY", raising=False)
    monkeypatch.delenv("APOLLO_API_KEY", raising=False)

    seed_db(db_path=db_file)
    with TestClient(app) as tc:
        authenticate(tc)
        yield tc


def test_sarvam_stt_transcribe(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SARVAM_API_KEY", "test")
    monkeypatch.delenv("STT_API_KEY", raising=False)
    monkeypatch.setenv("STT_LANGUAGE", "en-IN")

    captured: dict[str, Any] = {}

    class FakeResp:
        status_code = 200
        text = '{"transcript": "Met Rakesh at Acme Traders"}'

        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict[str, Any]:
            return {
                "transcript": "Met Rakesh at Acme Traders",
                "language_code": "en-IN",
                "request_id": "req_123",
            }

    def fake_post(self: Any, url: str, **kwargs: Any) -> FakeResp:
        captured["url"] = url
        captured["headers"] = kwargs.get("headers")
        captured["data"] = kwargs.get("data")
        captured["files"] = kwargs.get("files")
        return FakeResp()

    monkeypatch.setattr(httpx.Client, "post", fake_post)

    result = stt.transcribe(b"fake-webm-bytes", "audio/webm")
    assert result == "Met Rakesh at Acme Traders"
    assert captured["url"].endswith("/speech-to-text")
    assert captured["headers"] == {"api-subscription-key": "test"}
    assert captured["data"]["model"] == "saaras:v4"
    assert captured["data"]["language_code"] == "en-IN"
    assert captured["data"]["mode"] == "transcribe"


def test_sarvam_stt_chunks_over_30s_and_requires_ffmpeg(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SARVAM_API_KEY", "test")
    monkeypatch.delenv("STT_API_KEY", raising=False)

    class TooLongResp:
        status_code = 400
        text = (
            '{"error":{"code":"invalid_request_error",'
            '"message":"Audio duration exceeds the maximum limit of 30 seconds."}}'
        )

        def raise_for_status(self) -> None:
            raise AssertionError("Should chunk instead of raising on 30s limit")

        def json(self) -> dict[str, Any]:
            return {"error": {"message": "Audio duration exceeds the maximum limit of 30 seconds."}}

    # Case 1: missing ffmpeg -> clear ValueError
    monkeypatch.setattr(shutil, "which", lambda _name: None)
    monkeypatch.setattr(httpx.Client, "post", lambda self, url, **kwargs: TooLongResp())
    with pytest.raises(ValueError, match="ffmpeg"):
        stt.transcribe(b"long-audio-bytes", "audio/wav")

    # Case 2: ffmpeg splits into 2 chunks -> joins transcripts
    monkeypatch.setattr(shutil, "which", lambda _name: "/usr/bin/ffmpeg")

    def fake_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        out_pattern = Path(cmd[-1])
        out_dir = out_pattern.parent
        (out_dir / "chunk_000.wav").write_bytes(b"RIFF0")
        (out_dir / "chunk_001.wav").write_bytes(b"RIFF1")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)

    calls: list[dict[str, Any]] = []

    class ChunkResp:
        status_code = 200
        text = ""

        def __init__(self, transcript: str) -> None:
            self._transcript = transcript

        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict[str, Any]:
            return {"transcript": self._transcript}

    def fake_post(self: Any, url: str, **kwargs: Any) -> Any:
        calls.append({"url": url, "files": kwargs.get("files")})
        if len(calls) == 1:
            return TooLongResp()
        if len(calls) == 2:
            return ChunkResp("First part of the note.")
        return ChunkResp("Second part of the note.")

    monkeypatch.setattr(httpx.Client, "post", fake_post)

    combined = stt.transcribe(b"long-audio-bytes", "audio/webm")
    assert combined == "First part of the note. Second part of the note."
    assert len(calls) == 3
    assert calls[1]["files"]["file"][0] == "chunk_000.wav"
    assert calls[1]["files"]["file"][2] == "audio/wav"
    assert calls[2]["files"]["file"][0] == "chunk_001.wav"


def test_tts_synthesize_and_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SARVAM_API_KEY", raising=False)
    with pytest.raises(tts.TTSUnavailableError):
        tts.synthesize("Hello")

    monkeypatch.setenv("SARVAM_API_KEY", "test")
    captured: dict[str, Any] = {}
    encoded = base64.b64encode(b"abc").decode("ascii")

    class FakeTTSResp:
        status_code = 200

        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict[str, Any]:
            return {"audios": [encoded]}

    def fake_post(self: Any, url: str, **kwargs: Any) -> FakeTTSResp:
        captured["url"] = url
        captured["headers"] = kwargs.get("headers")
        captured["json"] = kwargs.get("json")
        return FakeTTSResp()

    monkeypatch.setattr(httpx.Client, "post", fake_post)

    out = tts.synthesize("Hello **world** `code`")
    assert out == b"abc"
    assert captured["url"].endswith("/text-to-speech")
    assert captured["headers"] == {"api-subscription-key": "test"}
    assert captured["json"]["text"] == "Hello world code"
    assert captured["json"]["model"] == "bulbul:v4-flash"
    assert captured["json"]["speaker"] == "simran_en_customer"
    assert captured["json"]["output_audio_codec"] == "mp3"


def test_tts_endpoint(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    # 501 when SARVAM_API_KEY is unset
    r_unavail = client.post("/api/tts", json={"text": "Hello"})
    assert r_unavail.status_code == 501

    monkeypatch.setattr(tts, "synthesize", lambda text, language=None: b"MP3DATA")
    r_ok = client.post("/api/tts", json={"text": "Hello"})
    assert r_ok.status_code == 200
    body = r_ok.json()
    assert body["mime"] == "audio/mpeg"
    assert base64.b64decode(body["audio_b64"]) == b"MP3DATA"


def test_coach_voice_turn_success(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    start = client.post("/api/coach/start", json={"customer_id": 4, "rep": "Priya"}).json()
    sid = start["session_id"]

    monkeypatch.setattr(stt, "transcribe", lambda audio_bytes, mime="audio/webm": "We need it live by next month")
    monkeypatch.setattr(tts, "synthesize", lambda text, language=None: b"MP3")

    resp = client.post(
        f"/api/coach/{sid}/voice",
        data={"rep": "Priya"},
        files={"audio": ("note.webm", b"fake-audio", "audio/webm")},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["transcript"] == "We need it live by next month"
    assert body["mime"] == "audio/mpeg"
    assert base64.b64decode(body["audio_b64"]) == b"MP3"
    assert body["session"]["session_id"] == sid
    assert body["session"]["messages"][-2]["role"] == "rep"
    assert body["session"]["messages"][-2]["content"] == "We need it live by next month"
    assert body["session"]["messages"][-1]["role"] == "coach"
    assert body["session"]["slots"]["timeline"] is not None


def test_coach_voice_turn_tts_failure_returns_null_audio(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    start = client.post("/api/coach/start", json={"customer_id": 4, "rep": "Priya"}).json()
    sid = start["session_id"]

    monkeypatch.setattr(stt, "transcribe", lambda audio_bytes, mime="audio/webm": "We need it live by next month")

    def boom(text: str, language: str | None = None) -> bytes:
        raise tts.TTSUnavailableError("No TTS key")

    monkeypatch.setattr(tts, "synthesize", boom)

    resp = client.post(
        f"/api/coach/{sid}/voice",
        data={"rep": "Priya"},
        files={"audio": ("note.webm", b"fake-audio", "audio/webm")},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["transcript"] == "We need it live by next month"
    assert body["audio_b64"] is None
    assert body["mime"] == "audio/mpeg"
    assert body["session"]["messages"][-2]["role"] == "rep"


def test_health_engines_sarvam(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Without SARVAM_API_KEY
    r_none = client.get("/api/health")
    assert r_none.status_code == 200
    engines_none = r_none.json()["engines"]
    assert engines_none["stt"] == "none"
    assert engines_none["tts"] == "none"

    # With SARVAM_API_KEY
    monkeypatch.setenv("SARVAM_API_KEY", "test")
    r_sarvam = client.get("/api/health")
    assert r_sarvam.status_code == 200
    engines_sarvam = r_sarvam.json()["engines"]
    assert engines_sarvam["stt"] == "sarvam-saaras"
    assert engines_sarvam["tts"] == "sarvam-bulbul"


def test_tts_stream_synthesize_and_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SARVAM_API_KEY", raising=False)
    with pytest.raises(tts.TTSUnavailableError):
        tts.stream_synthesize("Hello")

    monkeypatch.setenv("SARVAM_API_KEY", "test")
    with pytest.raises(ValueError):
        tts.stream_synthesize("   ***  ")

    captured: dict[str, Any] = {"closed": False}

    class FakeStreamResp:
        status_code = 200

        def __enter__(self) -> "FakeStreamResp":
            return self

        def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
            captured["closed"] = True

        def raise_for_status(self) -> None:
            return None

        def iter_bytes(self):
            yield b"ID3"
            yield b"-chunk1-"
            yield b"chunk2"

    def fake_stream(method: str, url: str, **kwargs: Any) -> FakeStreamResp:
        captured["method"] = method
        captured["url"] = url
        captured["headers"] = kwargs.get("headers")
        captured["json"] = kwargs.get("json")
        captured["timeout"] = kwargs.get("timeout")
        return FakeStreamResp()

    monkeypatch.setattr(httpx, "stream", fake_stream)

    long_text = "Hello **world** `code` " + ("x" * 700)
    chunks = list(tts.stream_synthesize(long_text, language="hi-IN"))
    assert chunks == [b"ID3", b"-chunk1-", b"chunk2"]
    assert captured["closed"] is True
    assert captured["method"] == "POST"
    assert captured["url"].endswith("/text-to-speech/stream")
    assert captured["headers"] == {
        "api-subscription-key": "test",
        "Content-Type": "application/json",
    }
    assert captured["json"]["text"].startswith("Hello world code ")
    assert len(captured["json"]["text"]) <= tts.MAX_TTS_CHARS
    assert captured["json"]["language_code"] == "hi-IN"
    assert captured["json"]["model"] == "bulbul:v4-flash"
    assert captured["json"]["speaker"] == "simran_en_customer"
    assert captured["json"]["output_audio_codec"] == "mp3"
    assert isinstance(captured["timeout"], httpx.Timeout)
    assert captured["timeout"].connect == 10.0
    assert captured["timeout"].read == 60.0


def test_tts_stream_endpoint(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    # 400 when text is empty
    r_empty = client.get("/api/tts/stream", params={"text": "   "})
    assert r_empty.status_code == 400

    # 501 when SARVAM_API_KEY is unset
    r_unavail = client.get("/api/tts/stream", params={"text": "hello"})
    assert r_unavail.status_code == 501

    seen: dict[str, Any] = {}

    def fake_stream(text: str, language: str | None = None):
        seen["text"] = text
        seen["language"] = language
        yield b"MP3-"
        yield b"STREAM-"
        yield b"OK"

    monkeypatch.setattr(tts, "stream_synthesize", fake_stream)

    r_ok = client.get("/api/tts/stream", params={"text": "hello", "lang": "en-IN"})
    assert r_ok.status_code == 200
    assert r_ok.headers["content-type"].startswith("audio/mpeg")
    assert r_ok.headers.get("cache-control") == "no-store"
    assert r_ok.content == b"MP3-STREAM-OK"
    assert seen == {"text": "hello", "language": "en-IN"}


def test_coach_voice_turn_speak_false_skips_tts(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    start = client.post("/api/coach/start", json={"customer_id": 4, "rep": "Priya"}).json()
    sid = start["session_id"]

    monkeypatch.setattr(
        stt,
        "transcribe",
        lambda audio_bytes, mime="audio/webm": "Budget is around 15,000 per year",
    )

    def should_not_call_tts(*args: Any, **kwargs: Any) -> bytes:
        raise AssertionError("tts.synthesize must not be called when speak=false")

    monkeypatch.setattr(tts, "synthesize", should_not_call_tts)

    resp = client.post(
        f"/api/coach/{sid}/voice?speak=false",
        data={"rep": "Priya"},
        files={"audio": ("note.webm", b"fake-audio", "audio/webm")},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["transcript"] == "Budget is around 15,000 per year"
    assert body["audio_b64"] is None
    assert body["mime"] == "audio/mpeg"
    assert body["session"]["session_id"] == sid
    assert body["session"]["messages"][-2]["role"] == "rep"
    assert body["session"]["messages"][-2]["content"] == "Budget is around 15,000 per year"
    assert body["session"]["messages"][-1]["role"] == "coach"
    assert body["session"]["messages"][-1]["content"]
