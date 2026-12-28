"""Real-time streaming speech-to-text bridge via Sarvam Realtime WebSocket SDK.

Relays binary 16 kHz mono Int16 PCM chunks from browser clients on `/ws/stt` to
Sarvam's real-time STT WebSocket and forwards normalized JSON events back.
"""

from __future__ import annotations

import asyncio
import base64
from collections.abc import AsyncIterator, Sequence
from contextlib import AsyncExitStack, asynccontextmanager, suppress
import json
import logging
import re
import struct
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
    get_live_stt_model,
    get_live_stt_silence_ms,
    get_live_stt_url,
    get_sarvam_api_key,
    get_turn_merge_ms,
    is_live_stt_enabled,
)

logger = logging.getLogger("groundvoice.live_stt")

DEFAULT_LIVE_STT_URL = "wss://api.sarvam.ai/speech-to-text-realtime/ws"
DEFAULT_LIVE_STT_MODEL = "saaras:v4"
FALLBACK_LIVE_STT_MODEL = "saaras:v3-realtime"
KEEPALIVE_INTERVAL_S = 20.0

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")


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
            pending_final_text = ""
            pending_final_at: float | None = None
            merge_timer_task: asyncio.Task[None] | None = None

            async def flush_pending_final(*, cancel_timer: bool = True) -> None:
                nonlocal pending_final_text, pending_final_at, merge_timer_task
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
                text_to_send = pending_final_text.strip()
                pending_final_text = ""
                pending_final_at = None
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

            def schedule_merge_flush() -> None:
                nonlocal merge_timer_task
                if merge_timer_task is not None and not merge_timer_task.done():
                    merge_timer_task.cancel()
                delay_s = get_turn_merge_ms() / 1000.0
                merge_timer_task = asyncio.create_task(_debounce_fire(delay_s))

            async def upstream_to_client() -> None:
                nonlocal upstream_ended_cleanly, pending_final_text, pending_final_at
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
                            if pending_final_text:
                                # Rep started speaking again before debounce expired — defer flush
                                schedule_merge_flush()
                            await _safe_send_json(
                                ws_client,
                                {"type": "speech_start", "at": elapsed_ms},
                            )
                        elif etype == "vad.speech_end":
                            logger.debug("Sarvam vad.speech_end at %dms", elapsed_ms)
                        elif etype == "transcript.partial":
                            text = str(ev.get("text") or "").strip()
                            if text:
                                if pending_final_text:
                                    # Still actively speaking — keep deferring pending merge flush
                                    schedule_merge_flush()
                                await _safe_send_json(
                                    ws_client,
                                    {"type": "partial", "text": text},
                                )
                        elif etype == "transcript.final":
                            text = str(ev.get("text") or "").strip()
                            if text:
                                if pending_final_text:
                                    pending_final_text = f"{pending_final_text} {text}"
                                else:
                                    pending_final_text = text
                                pending_final_at = time.monotonic()
                                schedule_merge_flush()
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
                            b64 = base64.b64encode(chunk).decode("ascii")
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
