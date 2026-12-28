"""Real-time streaming speech-to-text bridge via Sarvam Realtime WebSocket SDK.

Relays binary 16 kHz mono Int16 PCM chunks from browser clients on `/ws/stt` to
Sarvam's real-time STT WebSocket and forwards normalized JSON events back.
"""

from __future__ import annotations

import array
import asyncio
import base64
from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import AsyncExitStack, asynccontextmanager, suppress
import json
import logging
import math
import re
import struct
import sys
import time
from typing import Any

from fastapi import WebSocket
from sarvamai import AsyncSarvamAI
from sarvamai.environment import SarvamAIEnvironment
from sarvamai.types import (
    RealtimeAudioInput,
    RealtimeEnd,
    RealtimeFlush,
    RealtimePing,
)

from app.config import (
    get_live_stt_language,
    get_live_stt_min_speech_ms,
    get_live_stt_model,
    get_live_stt_prefix_padding_ms,
    get_live_stt_silence_ms,
    get_live_stt_url,
    get_live_stt_vad_threshold,
    get_noise_gate_enabled,
    get_noise_gate_floor_dbfs,
    get_noise_gate_hangover_ms,
    get_noise_gate_margin_db,
    get_noise_gate_min_floor_dbfs,
    get_sarvam_api_key,
    get_turn_fast_flush_ms,
    get_turn_max_hold_ms,
    get_turn_merge_ms,
    is_live_stt_enabled,
)

logger = logging.getLogger("groundvoice.live_stt")

DEFAULT_LIVE_STT_URL = "wss://api.sarvam.ai/speech-to-text-realtime/ws"
DEFAULT_LIVE_STT_MODEL = "saaras:v4"
FALLBACK_LIVE_STT_MODEL = "saaras:v3-realtime"
KEEPALIVE_INTERVAL_S = 20.0

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")
_TERMINAL_PUNCT = (".", "?", "!", "…", "।")
_CONTINUATION_PUNCT = (",", ";", ":")
_CONTINUATION_WORDS = frozenset(
    {
        "and",
        "but",
        "so",
        "also",
        "then",
        "basically",
        "because",
        "plus",
        "or",
        "um",
        "uh",
        "hmm",
    }
)
_EDGE_PUNCT_RE = re.compile(r"^[.,!?;:…।\"'()\[\]{}\-]+|[.,!?;:…।\"'()\[\]{}\-]+$")


class LiveSTTUnavailableError(Exception):
    """Raised when live streaming STT is disabled or SARVAM_API_KEY is missing."""


def float32_to_pcm16(samples: Sequence[float]) -> bytes:
    """Convert normalized Float32 audio samples [-1.0, 1.0] to little-endian Int16 PCM bytes."""
    if not samples:
        return b""
    out = bytearray(len(samples) * 2)
    idx = 0
    for sample in samples:
        s = float(sample)
        if s >= 1.0:
            val = 32767
        elif s <= -1.0:
            val = -32768
        elif s < 0.0:
            val = int(round(s * 32768.0))
            if val < -32768:
                val = -32768
        else:
            val = int(round(s * 32767.0))
            if val > 32767:
                val = 32767
        struct.pack_into("<h", out, idx, val)
        idx += 2
    return bytes(out)


def split_sentences(text: str) -> list[str]:
    """Split coach reply text into trimmed non-empty sentences for pipelined TTS."""
    cleaned = re.sub(r"\s+", " ", (text or "")).strip()
    if not cleaned:
        return []
    return [part.strip() for part in _SENTENCE_SPLIT_RE.split(cleaned) if part.strip()]


def _word_count(text: str) -> int:
    cleaned = (text or "").strip()
    return len(cleaned.split()) if cleaned else 0


def is_complete_utterance(text: str) -> bool:
    """Return True if pending final text looks like a complete turn (fast flush)."""
    cleaned = (text or "").strip()
    if not cleaned:
        return False
    if cleaned.endswith(_CONTINUATION_PUNCT):
        return False
    words = cleaned.split()
    last_word = _EDGE_PUNCT_RE.sub("", words[-1]).lower()
    if last_word in _CONTINUATION_WORDS:
        return False
    if cleaned.endswith(_TERMINAL_PUNCT):
        return True
    return len(words) >= 6


def compute_flush_delay_ms(
    text: str,
    *,
    fast_flush_ms: int | None = None,
    merge_ms: int | None = None,
) -> int:
    """Choose fast flush or normal merge delay (ms) based on pending text completeness."""
    fast_ms = get_turn_fast_flush_ms() if fast_flush_ms is None else max(0, int(fast_flush_ms))
    normal_ms = get_turn_merge_ms() if merge_ms is None else max(0, int(merge_ms))
    if is_complete_utterance(text):
        return min(fast_ms, normal_ms)
    return normal_ms


class TurnAggregator:
    """Bounded turn-end aggregator that merges consecutive finals with smart flush delays."""

    def __init__(
        self,
        *,
        fast_flush_ms: int | None = None,
        merge_ms: int | None = None,
        max_hold_ms: int | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._fast_flush_ms = fast_flush_ms
        self._merge_ms = merge_ms
        self._max_hold_ms = max_hold_ms
        self._clock: Callable[[], float] = clock or time.monotonic

        self.pending_text: str = ""
        self.pending_first_at: float | None = None
        self.flush_deadline: float | None = None
        self._deferred_words: int = 0

    @property
    def fast_flush_ms(self) -> int:
        if self._fast_flush_ms is None:
            return get_turn_fast_flush_ms()
        return max(0, int(self._fast_flush_ms))

    @property
    def merge_ms(self) -> int:
        if self._merge_ms is None:
            return get_turn_merge_ms()
        return max(0, int(self._merge_ms))

    @property
    def max_hold_ms(self) -> int:
        if self._max_hold_ms is None:
            return get_turn_max_hold_ms()
        return max(0, int(self._max_hold_ms))

    def _schedule_from(self, now: float) -> float:
        desired_ms = compute_flush_delay_ms(
            self.pending_text,
            fast_flush_ms=self.fast_flush_ms,
            merge_ms=self.merge_ms,
        )
        desired_s = desired_ms / 1000.0
        first_at = self.pending_first_at if self.pending_first_at is not None else now
        max_hold_s = self.max_hold_ms / 1000.0
        remaining_s = max(0.0, (first_at + max_hold_s) - now)
        delay_s = min(desired_s, remaining_s)
        self.flush_deadline = now + delay_s
        return delay_s

    def on_final(self, text: str) -> float | None:
        """Buffer a transcript.final (merging with any pending text) and return flush delay (s)."""
        cleaned = (text or "").strip()
        if not cleaned:
            return None
        now = self._clock()
        if self.pending_text:
            self.pending_text = f"{self.pending_text} {cleaned}"
        else:
            self.pending_text = cleaned
            self.pending_first_at = now
        self._deferred_words = _word_count(self.pending_text)
        return self._schedule_from(now)

    def on_partial(self, text: str) -> float | None:
        """Defer pending flush ONLY if partial adds real new words beyond pending/seen text."""
        if not self.pending_text:
            return None
        cleaned = (text or "").strip()
        if not cleaned:
            return None
        wc = _word_count(cleaned)
        threshold_wc = max(_word_count(self.pending_text), self._deferred_words)
        if wc <= threshold_wc:
            return None
        self._deferred_words = wc
        now = self._clock()
        return self._schedule_from(now)

    def on_speech_start(self) -> float | None:
        """Speech start alone carries no new words, so never defer a pending flush."""
        return None

    def is_due(self, now: float | None = None) -> bool:
        if not self.pending_text or self.flush_deadline is None:
            return False
        ts = self._clock() if now is None else float(now)
        return ts + 1e-9 >= self.flush_deadline

    def pop_pending(self) -> str:
        """Immediately return pending text (if any) and clear aggregator state."""
        text = self.pending_text.strip()
        self.pending_text = ""
        self.pending_first_at = None
        self.flush_deadline = None
        self._deferred_words = 0
        return text

    def flush_if_due(self, now: float | None = None) -> str | None:
        if self.is_due(now):
            return self.pop_pending()
        return None


def pcm16_dbfs(chunk: bytes) -> float:
    """Compute RMS level in dBFS for little-endian 16-bit signed PCM mono audio."""
    even_len = len(chunk) - (len(chunk) % 2)
    if even_len <= 0:
        return -100.0
    samples = array.array("h")
    samples.frombytes(chunk[:even_len])
    if sys.byteorder != "little":
        samples.byteswap()
    sum_sq = sum(s * s for s in samples)
    if sum_sq <= 0:
        return -100.0
    rms = math.sqrt(sum_sq / len(samples))
    return 20.0 * math.log10(rms / 32768.0)


class NoiseGate:
    """Adaptive RMS/dBFS noise gate for 16 kHz mono Int16 PCM chunks."""

    def __init__(
        self,
        *,
        enabled: bool | int | None = None,
        floor_dbfs: float | None = None,
        min_floor_dbfs: float | None = None,
        margin_db: float | None = None,
        hangover_ms: int | None = None,
        ema_alpha: float = 0.05,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.enabled: bool = (
            get_noise_gate_enabled() if enabled is None else bool(enabled)
        )
        self.min_floor_dbfs: float = (
            get_noise_gate_min_floor_dbfs()
            if min_floor_dbfs is None
            else float(min_floor_dbfs)
        )
        init_floor = (
            get_noise_gate_floor_dbfs()
            if floor_dbfs is None
            else float(floor_dbfs)
        )
        self.floor_dbfs: float = max(self.min_floor_dbfs, init_floor)
        self.margin_db: float = (
            get_noise_gate_margin_db() if margin_db is None else float(margin_db)
        )
        self.hangover_ms: int = (
            get_noise_gate_hangover_ms()
            if hangover_ms is None
            else max(0, int(hangover_ms))
        )
        self.ema_alpha: float = max(0.0, min(1.0, float(ema_alpha)))
        self._clock: Callable[[], float] = clock or time.monotonic
        self.last_speech_at: float | None = None

    @property
    def threshold_dbfs(self) -> float:
        return self.floor_dbfs + self.margin_db

    def process(self, chunk: bytes, *, now: float | None = None) -> bytes:
        """Pass speech/hangover chunks unchanged; zero out room-noise chunks of equal length."""
        if not self.enabled or not chunk:
            return chunk
        ts = self._clock() if now is None else float(now)
        frame_dbfs = pcm16_dbfs(chunk)
        threshold = self.floor_dbfs + self.margin_db
        if frame_dbfs >= threshold:
            self.last_speech_at = ts
            return chunk

        updated_floor = (1.0 - self.ema_alpha) * self.floor_dbfs + self.ema_alpha * frame_dbfs
        self.floor_dbfs = max(self.min_floor_dbfs, updated_floor)

        if (
            self.last_speech_at is not None
            and (ts - self.last_speech_at) * 1000.0 <= self.hangover_ms + 1e-6
        ):
            return chunk
        return bytes(len(chunk))


def _environment_for_url(url: str) -> SarvamAIEnvironment:
    cleaned = (url or DEFAULT_LIVE_STT_URL).strip()
    suffix = "/speech-to-text-realtime/ws"
    if cleaned.endswith(suffix):
        prod_base = cleaned[: -len(suffix)].rstrip("/")
    else:
        prod_base = cleaned.rstrip("/")
    if not prod_base or prod_base == SarvamAIEnvironment.PRODUCTION.production:
        return SarvamAIEnvironment.PRODUCTION
    return SarvamAIEnvironment(
        base=SarvamAIEnvironment.PRODUCTION.base,
        creative=SarvamAIEnvironment.PRODUCTION.creative,
        production=prod_base,
    )


@asynccontextmanager
async def open_sarvam_realtime_ws(
    *,
    api_key: str | None = None,
    language_code: str | None = None,
    model: str | None = None,
    silence_duration_ms: int | None = None,
    threshold: str | float | None = None,
    min_speech_duration_ms: str | int | None = None,
    prefix_padding_ms: str | int | None = None,
    url: str | None = None,
) -> AsyncIterator[Any]:
    """Open an authenticated Sarvam Realtime STT WebSocket connection via the SDK."""
    key = (api_key or get_sarvam_api_key()).strip()
    if not key:
        raise LiveSTTUnavailableError(
            "Live streaming STT requires SARVAM_API_KEY (Sarvam Realtime)."
        )

    lang = (language_code or get_live_stt_language()).strip() or "en-IN"
    chosen_model = (model or get_live_stt_model()).strip() or DEFAULT_LIVE_STT_MODEL
    silence_ms = (
        get_live_stt_silence_ms()
        if silence_duration_ms is None
        else int(silence_duration_ms)
    )
    vad_threshold = (
        get_live_stt_vad_threshold() if threshold is None else str(threshold)
    )
    min_speech_ms = (
        get_live_stt_min_speech_ms()
        if min_speech_duration_ms is None
        else str(max(0, int(min_speech_duration_ms)))
    )
    prefix_pad_ms = (
        get_live_stt_prefix_padding_ms()
        if prefix_padding_ms is None
        else str(max(0, int(prefix_padding_ms)))
    )
    target_url = (url or get_live_stt_url()).strip() or DEFAULT_LIVE_STT_URL

    env = _environment_for_url(target_url)
    client = AsyncSarvamAI(api_subscription_key=key, environment=env)

    connect_kwargs: dict[str, Any] = {
        "language_code": lang,
        "model": chosen_model,
        "stream_type": "fast",
        "endpointing": "vad",
        "encoding": "linear16",
        "sample_rate": "16000",
        "threshold": vad_threshold,
        "min_speech_duration_ms": min_speech_ms,
        "prefix_padding_ms": prefix_pad_ms,
        "silence_duration_ms": str(silence_ms),
    }

    stack = AsyncExitStack()
    try:
        try:
            ws = await stack.enter_async_context(
                client.speech_to_text_realtime_streaming.connect(**connect_kwargs)
            )
        except Exception as exc:
            status_code = getattr(exc, "status_code", None)
            if chosen_model == DEFAULT_LIVE_STT_MODEL and status_code != 401:
                logger.warning(
                    "Sarvam realtime WS rejected model %s (%s); falling back to %s",
                    chosen_model,
                    exc,
                    FALLBACK_LIVE_STT_MODEL,
                )
                fallback_kwargs = dict(connect_kwargs, model=FALLBACK_LIVE_STT_MODEL)
                ws = await stack.enter_async_context(
                    client.speech_to_text_realtime_streaming.connect(**fallback_kwargs)
                )
            else:
                raise
        yield ws
    finally:
        await stack.aclose()


def _normalize_event(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if hasattr(raw, "model_dump"):
        try:
            return raw.model_dump()
        except Exception:
            pass
    if hasattr(raw, "dict"):
        try:
            return raw.dict()
        except Exception:
            pass
    out: dict[str, Any] = {}
    for attr in ("event", "type", "text", "message", "code", "is_fatal", "utterance_idx"):
        if hasattr(raw, attr):
            out[attr] = getattr(raw, attr)
    return out


async def _safe_send_json(ws: WebSocket, payload: dict[str, Any]) -> bool:
    try:
        await ws.send_json(payload)
        return True
    except Exception:
        return False


async def relay_websocket(
    ws_client: WebSocket,
    *,
    language_code: str | None = None,
) -> None:
    """Accept browser WebSocket `/ws/stt` and relay audio/events with Sarvam Realtime STT."""
    await ws_client.accept()

    if not is_live_stt_enabled():
        await _safe_send_json(
            ws_client,
            {
                "type": "error",
                "message": "Live streaming STT is unavailable (SARVAM_API_KEY not configured).",
            },
        )
        with suppress(Exception):
            await ws_client.close(code=1011)
        return

    started_at = time.monotonic()
    client_disconnected = asyncio.Event()
    client_ended = asyncio.Event()

    try:
        async with open_sarvam_realtime_ws(language_code=language_code) as upstream:
            upstream_ended_cleanly = False
            aggregator = TurnAggregator()
            noise_gate = NoiseGate()
            merge_timer_task: asyncio.Task[None] | None = None

            async def flush_pending_final(*, cancel_timer: bool = True) -> None:
                nonlocal merge_timer_task
                if (
                    cancel_timer
                    and merge_timer_task is not None
                    and not merge_timer_task.done()
                ):
                    merge_timer_task.cancel()
                    with suppress(asyncio.CancelledError, Exception):
                        await merge_timer_task
                if cancel_timer or (merge_timer_task is not None and merge_timer_task.done()):
                    merge_timer_task = None
                text_to_send = aggregator.pop_pending()
                if text_to_send and not client_disconnected.is_set():
                    elapsed_ms = int((time.monotonic() - started_at) * 1000)
                    await _safe_send_json(
                        ws_client,
                        {"type": "final", "text": text_to_send, "at": elapsed_ms},
                    )

            async def _debounce_fire(delay_s: float) -> None:
                try:
                    if delay_s > 0:
                        await asyncio.sleep(delay_s)
                    await flush_pending_final(cancel_timer=False)
                except asyncio.CancelledError:
                    raise

            def schedule_merge_flush(delay_s: float) -> None:
                nonlocal merge_timer_task
                if merge_timer_task is not None and not merge_timer_task.done():
                    merge_timer_task.cancel()
                merge_timer_task = asyncio.create_task(_debounce_fire(delay_s))

            async def upstream_to_client() -> None:
                nonlocal upstream_ended_cleanly
                try:
                    async for raw_ev in upstream:
                        if client_disconnected.is_set():
                            break
                        if isinstance(raw_ev, (bytes, bytearray)):
                            continue
                        ev = _normalize_event(raw_ev)
                        etype = str(ev.get("event") or ev.get("type") or "").strip()
                        elapsed_ms = int((time.monotonic() - started_at) * 1000)

                        if etype == "session.begin":
                            await _safe_send_json(ws_client, {"type": "ready"})
                        elif etype == "vad.speech_start":
                            delay_s = aggregator.on_speech_start()
                            if delay_s is not None:
                                schedule_merge_flush(delay_s)
                            await _safe_send_json(
                                ws_client,
                                {"type": "speech_start", "at": elapsed_ms},
                            )
                        elif etype == "vad.speech_end":
                            logger.debug("Sarvam vad.speech_end at %dms", elapsed_ms)
                        elif etype == "transcript.partial":
                            text = str(ev.get("text") or "").strip()
                            if text:
                                delay_s = aggregator.on_partial(text)
                                if delay_s is not None:
                                    schedule_merge_flush(delay_s)
                                await _safe_send_json(
                                    ws_client,
                                    {"type": "partial", "text": text},
                                )
                        elif etype == "transcript.final":
                            text = str(ev.get("text") or "").strip()
                            if text:
                                delay_s = aggregator.on_final(text)
                                if delay_s is not None:
                                    schedule_merge_flush(delay_s)
                        elif etype in ("session.end", "end"):
                            upstream_ended_cleanly = True
                            await flush_pending_final()
                            break
                        elif etype == "error":
                            await flush_pending_final()
                            msg = str(
                                ev.get("message") or ev.get("code") or "Upstream STT error"
                            )
                            await _safe_send_json(
                                ws_client,
                                {"type": "error", "message": msg},
                            )
                            if ev.get("is_fatal", True):
                                upstream_ended_cleanly = True
                                break
                except asyncio.CancelledError:
                    await flush_pending_final()
                    raise
                except Exception as exc:
                    await flush_pending_final()
                    if not client_disconnected.is_set():
                        logger.warning("Upstream STT stream error: %s", exc)
                        await _safe_send_json(
                            ws_client,
                            {"type": "error", "message": str(exc)},
                        )
                    return

                await flush_pending_final()

                if (
                    not upstream_ended_cleanly
                    and not client_disconnected.is_set()
                    and not client_ended.is_set()
                ):
                    await _safe_send_json(
                        ws_client,
                        {
                            "type": "error",
                            "message": "Upstream STT connection closed unexpectedly.",
                        },
                    )

            async def client_to_upstream() -> None:
                try:
                    while True:
                        msg = await ws_client.receive()
                        if msg.get("type") == "websocket.disconnect":
                            client_disconnected.set()
                            if merge_timer_task is not None and not merge_timer_task.done():
                                merge_timer_task.cancel()
                            with suppress(Exception):
                                await upstream.send_realtime_end(RealtimeEnd())
                            break

                        chunk = msg.get("bytes")
                        if chunk:
                            if client_ended.is_set():
                                continue
                            gated_chunk = noise_gate.process(chunk)
                            b64 = base64.b64encode(gated_chunk).decode("ascii")
                            await upstream.send_realtime_audio_input(
                                RealtimeAudioInput(audio=b64)
                            )
                            continue

                        text_msg = msg.get("text")
                        if text_msg:
                            try:
                                payload = json.loads(text_msg)
                            except json.JSONDecodeError:
                                continue
                            if not isinstance(payload, dict):
                                continue
                            action = str(
                                payload.get("type") or payload.get("event") or ""
                            ).strip().lower()
                            if action == "end":
                                if not client_ended.is_set():
                                    client_ended.set()
                                    with suppress(Exception):
                                        await upstream.send_realtime_end(RealtimeEnd())
                            elif action == "flush":
                                await flush_pending_final()
                                if hasattr(upstream, "send_realtime_flush"):
                                    with suppress(Exception):
                                        await upstream.send_realtime_flush(RealtimeFlush())
                            elif action == "ping":
                                if hasattr(upstream, "send_realtime_ping"):
                                    with suppress(Exception):
                                        await upstream.send_realtime_ping(RealtimePing())
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    client_disconnected.set()
                    logger.debug("Client WS receive ended: %s", exc)
                    with suppress(Exception):
                        await upstream.send_realtime_end(RealtimeEnd())

            async def keepalive() -> None:
                try:
                    while not client_disconnected.is_set() and not client_ended.is_set():
                        await asyncio.sleep(KEEPALIVE_INTERVAL_S)
                        if client_disconnected.is_set() or client_ended.is_set():
                            break
                        if hasattr(upstream, "send_realtime_ping"):
                            await upstream.send_realtime_ping(RealtimePing())
                except asyncio.CancelledError:
                    raise
                except Exception:
                    pass

            up_task = asyncio.create_task(upstream_to_client())
            down_task = asyncio.create_task(client_to_upstream())
            ping_task = asyncio.create_task(keepalive())

            try:
                done, pending = await asyncio.wait(
                    {up_task, down_task},
                    return_when=asyncio.FIRST_COMPLETED,
                )
                for task in pending:
                    task.cancel()
                ping_task.cancel()
                await asyncio.gather(*pending, ping_task, return_exceptions=True)
                for task in done:
                    with suppress(Exception):
                        task.result()
            finally:
                for task in (up_task, down_task, ping_task):
                    if not task.done():
                        task.cancel()
                await asyncio.gather(up_task, down_task, ping_task, return_exceptions=True)
                await flush_pending_final()
    except LiveSTTUnavailableError as exc:
        await _safe_send_json(ws_client, {"type": "error", "message": str(exc)})
    except Exception as exc:
        logger.warning("Live STT bridge failed: %s", exc)
        if not client_disconnected.is_set():
            await _safe_send_json(ws_client, {"type": "error", "message": str(exc)})
    finally:
        if not client_disconnected.is_set():
            with suppress(Exception):
                await ws_client.close()
