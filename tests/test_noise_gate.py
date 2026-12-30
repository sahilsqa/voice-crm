"""Tests for the server-side adaptive PCM NoiseGate in app/live_stt.py."""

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
    db_file = tmp_path / "test_noise_gate.db"
    monkeypatch.setenv("DB_PATH", str(db_file))
    monkeypatch.setenv("AUTO_SEED", "0")
    monkeypatch.delenv("SARVAM_API_KEY", raising=False)
    for key in (
        "NOISE_GATE_ENABLED",
        "NOISE_GATE_FLOOR_DBFS",
        "NOISE_GATE_MIN_FLOOR_DBFS",
        "NOISE_GATE_MARGIN_DB",
        "NOISE_GATE_HANGOVER_MS",
    ):
        monkeypatch.delenv(key, raising=False)
    seed_db(db_path=db_file)
    with TestClient(app) as tc:
        authenticate(tc)
        yield tc


def make_pcm16_frame(dbfs: float, n_samples: int = 1600) -> bytes:
    """Create little-endian Int16 PCM square wave with exact RMS level in dBFS."""
    amp = int(round(32768.0 * (10.0 ** (dbfs / 20.0))))
    amp = max(0, min(32767, amp))
    samples = [amp if i % 2 == 0 else -amp for i in range(n_samples)]
    return struct.pack(f"<{n_samples}h", *samples)


class FakeClock:
    def __init__(self, start: float = 10.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance_ms(self, ms: float) -> None:
        self.now += ms / 1000.0


def test_noise_gate_zeros_noise_passes_speech_and_respects_hangover() -> None:
    clock = FakeClock(1.0)
    gate = live_stt.NoiseGate(
        enabled=True,
        floor_dbfs=-50.0,
        min_floor_dbfs=-70.0,
        margin_db=8.0,
        hangover_ms=500,
        clock=clock,
    )

    noise = make_pcm16_frame(-60.0)
    speech = make_pcm16_frame(-20.0)
    zeros = bytes(len(noise))

    # Steady -60 dBFS noise before any speech is immediately zeroed
    assert gate.process(noise) == zeros
    clock.advance_ms(100)
    assert gate.process(noise) == zeros

    # Louder speech frame passes unchanged
    clock.advance_ms(100)
    assert gate.process(speech) == speech

    # Within 500 ms hangover after speech, quiet frames still pass unchanged (word tail kept)
    clock.advance_ms(200)
    assert gate.process(noise) == noise
    clock.advance_ms(300)  # exactly 500 ms after speech
    assert gate.process(noise) == noise

    # Past 500 ms hangover, steady -60 dBFS noise is zeroed again
    clock.advance_ms(50)  # 550 ms after speech
    assert gate.process(noise) == zeros


def test_noise_gate_disabled_empty_and_odd_length_inputs() -> None:
    clock = FakeClock(5.0)
    noise = make_pcm16_frame(-60.0, n_samples=100)
    speech = make_pcm16_frame(-18.0, n_samples=100)

    # enabled=0 is a byte-identical no-op
    disabled_gate = live_stt.NoiseGate(enabled=0, clock=clock)
    floor_before = disabled_gate.floor_dbfs
    assert disabled_gate.process(noise) == noise
    assert disabled_gate.process(b"") == b""
    assert disabled_gate.floor_dbfs == floor_before

    # Enabled gate: empty chunk returns empty unchanged
    gate = live_stt.NoiseGate(enabled=1, clock=clock)
    assert gate.process(b"") == b""

    # Odd-length noise chunk: handled safely, exact same length, zeroed
    odd_noise = noise + b"\x7f"
    out_odd_noise = gate.process(odd_noise)
    assert len(out_odd_noise) == len(odd_noise)
    assert out_odd_noise == bytes(len(odd_noise))

    # Single trailing byte: handled safely without raising
    single_byte = gate.process(b"\x42")
    assert single_byte == b"\x00"

    # Odd-length speech chunk: passes unchanged
    odd_speech = speech + b"\x55"
    assert gate.process(odd_speech) == odd_speech


def test_noise_gate_adaptive_floor_rises_and_clamps_min() -> None:
    clock = FakeClock(20.0)
    gate = live_stt.NoiseGate(
        enabled=True,
        floor_dbfs=-50.0,
        min_floor_dbfs=-70.0,
        margin_db=8.0,
        hangover_ms=500,
        clock=clock,
    )

    initial_threshold = gate.threshold_dbfs
    assert initial_threshold == pytest.approx(-42.0)

    # Noisy room period at -44 dBFS (above -50 floor, below -42 threshold)
    room_noise = make_pcm16_frame(-44.0)
    for _ in range(50):
        clock.advance_ms(100)
        out = gate.process(room_noise)
        assert out == bytes(len(room_noise))

    # Floor and threshold have adapted upward toward -44 / -36 dBFS
    assert gate.floor_dbfs > -45.0
    assert gate.threshold_dbfs > initial_threshold + 5.0

    # Quiet speech at -32 dBFS (above raised threshold ~-36.5) still passes unchanged
    quiet_speech = make_pcm16_frame(-32.0)
    clock.advance_ms(100)
    assert gate.process(quiet_speech) == quiet_speech

    # Very quiet / silent period clamps floor >= min_floor_dbfs (-70 dBFS)
    silent_gate = live_stt.NoiseGate(
        enabled=True,
        floor_dbfs=-50.0,
        min_floor_dbfs=-70.0,
        margin_db=8.0,
        hangover_ms=500,
        clock=clock,
    )
    silence = bytes(3200)
    for _ in range(200):
        clock.advance_ms(100)
        assert silent_gate.process(silence) == silence
    assert silent_gate.floor_dbfs == pytest.approx(-70.0)


def test_noise_gate_config_getters(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in (
        "NOISE_GATE_ENABLED",
        "NOISE_GATE_FLOOR_DBFS",
        "NOISE_GATE_MIN_FLOOR_DBFS",
        "NOISE_GATE_MARGIN_DB",
        "NOISE_GATE_HANGOVER_MS",
    ):
        monkeypatch.delenv(key, raising=False)

    assert config.get_noise_gate_enabled() is True
    assert config.get_noise_gate_floor_dbfs() == -50.0
    assert config.get_noise_gate_min_floor_dbfs() == -70.0
    assert config.get_noise_gate_margin_db() == 8.0
    assert config.get_noise_gate_hangover_ms() == 500

    monkeypatch.setenv("NOISE_GATE_ENABLED", "0")
    assert config.get_noise_gate_enabled() is False
    monkeypatch.setenv("NOISE_GATE_FLOOR_DBFS", "invalid")
    assert config.get_noise_gate_floor_dbfs() == -50.0
    monkeypatch.setenv("NOISE_GATE_MARGIN_DB", "-5")
    assert config.get_noise_gate_margin_db() == 0.0
    monkeypatch.setenv("NOISE_GATE_HANGOVER_MS", "-10")
    assert config.get_noise_gate_hangover_ms() == 500


def test_relay_applies_noise_gate_before_upstream_send(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SARVAM_API_KEY", "test-key")
    monkeypatch.setenv("NOISE_GATE_ENABLED", "1")

    received: list[bytes] = []

    class CaptureUpstreamWS:
        def __init__(self) -> None:
            self._queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
            self._queue.put_nowait({"event": "session.begin"})

        async def send_realtime_audio_input(self, msg: Any) -> None:
            received.append(base64.b64decode(msg.audio))

        async def send_realtime_end(self, _msg: Any) -> None:
            await self._queue.put({"event": "session.end"})
            await self._queue.put(None)

        def __aiter__(self):
            return self

        async def __anext__(self) -> dict[str, Any]:
            item = await self._queue.get()
            if item is None:
                raise StopAsyncIteration
            return item

    @asynccontextmanager
    async def fake_connector(**_kwargs: Any):
        yield CaptureUpstreamWS()

    monkeypatch.setattr(live_stt, "open_sarvam_realtime_ws", fake_connector)

    noise = make_pcm16_frame(-60.0, n_samples=400)
    speech = make_pcm16_frame(-18.0, n_samples=400)

    with client.websocket_connect("/ws/stt") as ws:
        assert ws.receive_json() == {"type": "ready"}
        ws.send_bytes(noise)
        ws.send_bytes(speech)
        ws.send_json({"type": "end"})

    assert len(received) == 2
    assert received[0] == bytes(len(noise))
    assert received[1] == speech
