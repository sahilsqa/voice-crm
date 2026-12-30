"""Tests for bounded server turn aggregator, smart flush delays, and Sarvam VAD config."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
import time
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
    db_file = tmp_path / "test_turn_flush.db"
    monkeypatch.setenv("DB_PATH", str(db_file))
    monkeypatch.setenv("AUTO_SEED", "0")
    monkeypatch.delenv("SARVAM_API_KEY", raising=False)
    monkeypatch.delenv("TURN_MERGE_MS", raising=False)
    monkeypatch.delenv("TURN_FAST_FLUSH_MS", raising=False)
    monkeypatch.delenv("TURN_MAX_HOLD_MS", raising=False)
    monkeypatch.delenv("LIVE_STT_VAD_THRESHOLD", raising=False)
    monkeypatch.delenv("LIVE_STT_MIN_SPEECH_MS", raising=False)
    monkeypatch.delenv("LIVE_STT_PREFIX_PADDING_MS", raising=False)
    seed_db(db_path=db_file)
    with TestClient(app) as tc:
        authenticate(tc)
        yield tc


class FakeClock:
    def __init__(self, start: float = 100.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance_ms(self, ms: float) -> None:
        self.now += ms / 1000.0


def test_smart_flush_delay_complete_vs_continuing() -> None:
    clock = FakeClock(10.0)
    agg = live_stt.TurnAggregator(
        fast_flush_ms=250,
        merge_ms=900,
        max_hold_ms=2200,
        clock=clock,
    )

    # Complete sentences with terminal punctuation -> fast flush (250 ms)
    for text in (
        "Met Rakesh at Acme Traders.",
        "Can we call on Thursday?",
        "Great news!",
        "Wait…",
        "हम गुरुवार को बात करेंगे।",
        "I met the client on Monday",  # >= 6 words, no continuation cue
    ):
        agg.pop_pending()
        delay_s = agg.on_final(text)
        assert delay_s == pytest.approx(0.250), f"expected fast flush for {text!r}"

    # Incomplete / continuing cues -> normal merge window (900 ms)
    for text in (
        "I met the client on Monday and",
        "We talked about pricing,",
        "Two things;",
        "Here is the plan:",
        "He liked the demo so",
        "They want annual billing because",
        "Also we discussed um",
        "Met Rakesh",  # < 6 words without terminal punctuation
    ):
        agg.pop_pending()
        delay_s = agg.on_final(text)
        assert delay_s == pytest.approx(0.900), f"expected merge window for {text!r}"


def test_noise_partials_do_not_move_deadline_and_max_hold_caps_deferrals() -> None:
    clock = FakeClock(50.0)
    agg = live_stt.TurnAggregator(
        fast_flush_ms=250,
        merge_ms=900,
        max_hold_ms=2200,
        clock=clock,
    )

    # Initial complete final buffered at t=50.0 -> deadline at 50.250
    delay_s = agg.on_final("Met Rakesh at Acme Traders.")
    assert delay_s == pytest.approx(0.250)
    original_deadline = agg.flush_deadline
    assert original_deadline == pytest.approx(50.250)

    # Stream of noise partials (shorter, equal word count, repeated) + speech_start
    # must NOT move the deadline.
    for noise_partial in ("uh", "Met Rakesh", "Met Rakesh at Acme Traders.", "hmm yeah"):
        clock.advance_ms(50)
        assert agg.on_speech_start() is None
        assert agg.on_partial(noise_partial) is None
        assert agg.flush_deadline == pytest.approx(original_deadline)

    # Advance to t=50.250 -> due and emitted right on time (250 ms)
    clock.advance_ms(50)
    assert agg.flush_if_due() == "Met Rakesh at Acme Traders."
    assert agg.pending_text == ""
    assert agg.flush_deadline is None

    # Now test continuous real-speech partials (growing word count): hard-capped at TURN_MAX_HOLD_MS
    clock = FakeClock(200.0)
    agg2 = live_stt.TurnAggregator(
        fast_flush_ms=250,
        merge_ms=900,
        max_hold_ms=2200,
        clock=clock,
    )
    start_t = clock.now
    agg2.on_final("I met the client on Monday and")  # 7 words, continuing -> 900 ms
    assert agg2.pending_first_at == pytest.approx(start_t)
    assert agg2.flush_deadline == pytest.approx(start_t + 0.900)

    emitted: str | None = None
    words = ["I", "met", "the", "client", "on", "Monday", "and"]
    for i in range(1, 20):
        clock.advance_ms(200)
        emitted = agg2.flush_if_due()
        if emitted is not None:
            break
        words.append(f"word{i}")
        agg2.on_partial(" ".join(words))
        assert agg2.flush_deadline is not None
        assert agg2.flush_deadline <= start_t + 2.200 + 1e-9

    assert emitted == "I met the client on Monday and"
    assert (clock.now - start_t) <= 2.200 + 1e-9


def test_two_consecutive_finals_merge_into_one() -> None:
    clock = FakeClock(10.0)
    agg = live_stt.TurnAggregator(
        fast_flush_ms=250,
        merge_ms=900,
        max_hold_ms=2200,
        clock=clock,
    )

    d1 = agg.on_final("I met the client on Monday")
    assert d1 == pytest.approx(0.250)

    clock.advance_ms(100)
    assert agg.flush_if_due() is None

    d2 = agg.on_final("and he wants pricing")
    assert d2 == pytest.approx(0.250)  # 10 words, does not end on continuation cue
    assert agg.pending_first_at == pytest.approx(10.0)

    clock.advance_ms(250)
    assert agg.flush_if_due() == "I met the client on Monday and he wants pricing"


def test_flush_pending_final_emits_immediately_and_clears_state(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SARVAM_API_KEY", "test-key")
    monkeypatch.setenv("TURN_MERGE_MS", "5000")
    monkeypatch.setenv("TURN_FAST_FLUSH_MS", "5000")

    class FlushActionUpstreamWS:
        def __init__(self) -> None:
            self._queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
            self._queue.put_nowait({"event": "session.begin"})
            self._queue.put_nowait({"event": "transcript.final", "text": "Client wants pricing and"})
            self.flush_called = False

        async def send_realtime_flush(self, _msg: Any) -> None:
            self.flush_called = True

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

    fake_upstream = FlushActionUpstreamWS()

    @asynccontextmanager
    async def fake_connector(**_kwargs: Any):
        yield fake_upstream

    monkeypatch.setattr(live_stt, "open_sarvam_realtime_ws", fake_connector)

    t0 = time.monotonic()
    with client.websocket_connect("/ws/stt") as ws:
        assert ws.receive_json() == {"type": "ready"}
        # Give upstream loop a tick to buffer the pending final, then force immediate flush
        time.sleep(0.05)
        ws.send_json({"type": "flush"})
        ev = ws.receive_json()
        assert ev["type"] == "final"
        assert ev["text"] == "Client wants pricing and"
        assert isinstance(ev["at"], int)
        # End session — must not re-emit the already-flushed pending text
        ws.send_json({"type": "end"})
        extra_finals = []
        while True:
            try:
                more = ws.receive_json()
                if more.get("type") == "final":
                    extra_finals.append(more)
            except Exception:
                break

    assert (time.monotonic() - t0) < 1.5
    assert fake_upstream.flush_called is True
    assert extra_finals == []


def test_relay_emits_fast_final_despite_noise_partials(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SARVAM_API_KEY", "test-key")
    monkeypatch.setenv("TURN_FAST_FLUSH_MS", "120")
    monkeypatch.setenv("TURN_MERGE_MS", "900")
    monkeypatch.setenv("TURN_MAX_HOLD_MS", "2200")

    class NoisyPartialsUpstreamWS:
        def __init__(self) -> None:
            self._queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
            self._started = False

        async def _produce(self) -> None:
            await self._queue.put({"event": "session.begin"})
            await self._queue.put(
                {"event": "transcript.final", "text": "Met Rakesh at Acme Traders."}
            )
            # Keep emitting short noise partials & speech_start every 40 ms for 320 ms
            for _ in range(8):
                await asyncio.sleep(0.04)
                await self._queue.put({"event": "vad.speech_start"})
                await self._queue.put({"event": "transcript.partial", "text": "uh"})
            await self._queue.put({"event": "session.end"})
            await self._queue.put(None)

        async def send_realtime_end(self, _msg: Any) -> None:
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
        yield NoisyPartialsUpstreamWS()

    monkeypatch.setattr(live_stt, "open_sarvam_realtime_ws", fake_connector)

    t0 = time.monotonic()
    final_at: float | None = None
    final_text: str | None = None
    with client.websocket_connect("/ws/stt") as ws:
        while True:
            try:
                ev = ws.receive_json()
                if ev.get("type") == "final":
                    final_at = time.monotonic() - t0
                    final_text = ev["text"]
            except Exception:
                break

    assert final_text == "Met Rakesh at Acme Traders."
    assert final_at is not None
    # Emitted well before the 320 ms noise stream finished (proves noise partials did not defer it)
    assert final_at < 0.30


def test_vad_and_turn_config_getters_and_sarvam_connect_kwargs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for key in (
        "TURN_MERGE_MS",
        "TURN_FAST_FLUSH_MS",
        "TURN_MAX_HOLD_MS",
        "LIVE_STT_VAD_THRESHOLD",
        "LIVE_STT_MIN_SPEECH_MS",
        "LIVE_STT_PREFIX_PADDING_MS",
        "LIVE_STT_SILENCE_MS",
    ):
        monkeypatch.delenv(key, raising=False)

    assert config.get_turn_merge_ms() == 900
    assert config.get_turn_fast_flush_ms() == 250
    assert config.get_turn_max_hold_ms() == 2200
    assert config.get_live_stt_vad_threshold() == "0.55"
    assert config.get_live_stt_min_speech_ms() == "350"
    assert config.get_live_stt_prefix_padding_ms() == "300"
    assert config.get_live_stt_silence_ms() == 450

    # Validation and clamping
    monkeypatch.setenv("LIVE_STT_VAD_THRESHOLD", "1.7")
    assert config.get_live_stt_vad_threshold() == "1.0"
    monkeypatch.setenv("LIVE_STT_VAD_THRESHOLD", "-0.3")
    assert config.get_live_stt_vad_threshold() == "0.0"
    monkeypatch.setenv("LIVE_STT_VAD_THRESHOLD", "nan")
    assert config.get_live_stt_vad_threshold() == "0.55"
    monkeypatch.setenv("LIVE_STT_VAD_THRESHOLD", "bad")
    assert config.get_live_stt_vad_threshold() == "0.55"

    monkeypatch.setenv("LIVE_STT_MIN_SPEECH_MS", "-50")
    assert config.get_live_stt_min_speech_ms() == "0"
    monkeypatch.setenv("LIVE_STT_MIN_SPEECH_MS", "oops")
    assert config.get_live_stt_min_speech_ms() == "350"

    monkeypatch.setenv("LIVE_STT_PREFIX_PADDING_MS", "-10")
    assert config.get_live_stt_prefix_padding_ms() == "0"
    monkeypatch.setenv("LIVE_STT_PREFIX_PADDING_MS", "oops")
    assert config.get_live_stt_prefix_padding_ms() == "300"

    # Verify connect() receives all four VAD kwargs as strings
    monkeypatch.setenv("SARVAM_API_KEY", "test-key")
    monkeypatch.delenv("LIVE_STT_VAD_THRESHOLD", raising=False)
    monkeypatch.delenv("LIVE_STT_MIN_SPEECH_MS", raising=False)
    monkeypatch.delenv("LIVE_STT_PREFIX_PADDING_MS", raising=False)

    captured: list[dict[str, Any]] = []

    class FakeStreamingClient:
        @asynccontextmanager
        async def connect(self, **kwargs: Any):
            captured.append(kwargs)
            yield "FAKE_WS"

    class FakeSarvamAI:
        def __init__(self, **_kwargs: Any) -> None:
            self.speech_to_text_realtime_streaming = FakeStreamingClient()

    monkeypatch.setattr(live_stt, "AsyncSarvamAI", FakeSarvamAI)

    async def _open() -> str:
        async with live_stt.open_sarvam_realtime_ws() as ws:
            return ws

    assert asyncio.run(_open()) == "FAKE_WS"
    assert len(captured) == 1
    kw = captured[0]
    assert kw["threshold"] == "0.55"
    assert kw["min_speech_duration_ms"] == "350"
    assert kw["prefix_padding_ms"] == "300"
    assert kw["silence_duration_ms"] == "450"
