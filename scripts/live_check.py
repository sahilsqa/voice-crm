#!/usr/bin/env python3
"""End-to-end streaming check against the GroundVoice `/ws/stt` relay.

Converts the sample audio to 16 kHz mono Int16 PCM via ffmpeg, streams it in
real-time chunks to `/ws/stt`, and prints timestamps for ready, speech_start,
first partial, audio_end, and final transcript.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

import websockets

DEFAULT_SAMPLE_AUDIO = Path(
    os.path.expanduser(
        "~/.hermes/cache/documents/native-inputs/"
        "814069bee083ab8c2d8014003ca2aeb95d3f2b66e1372ca79b2440987d984b3d/"
        "audio_296a60a7767c.ogg"
    )
)
SAMPLE_RATE = 16000
BYTES_PER_SAMPLE = 2  # linear16 mono
CHUNK_MS = 160
CHUNK_BYTES = int(SAMPLE_RATE * BYTES_PER_SAMPLE * CHUNK_MS / 1000)  # 5120 bytes


def decode_to_pcm16(audio_path: Path) -> bytes:
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        raise RuntimeError("ffmpeg is required on PATH to decode sample audio.")
    if not audio_path.exists():
        raise FileNotFoundError(f"Sample audio not found: {audio_path}")

    cmd = [
        ffmpeg_bin,
        "-v",
        "error",
        "-i",
        str(audio_path),
        "-f",
        "s16le",
        "-acodec",
        "pcm_s16le",
        "-ar",
        str(SAMPLE_RATE),
        "-ac",
        "1",
        "pipe:1",
    ]
    proc = subprocess.run(cmd, capture_output=True)
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg failed: {proc.stderr.decode('utf-8', errors='replace')}")
    return proc.stdout


async def run_check(ws_url: str, audio_path: Path, trailing_silence_s: float = 0.8) -> int:
    pcm = decode_to_pcm16(audio_path)
    audio_duration_s = len(pcm) / (SAMPLE_RATE * BYTES_PER_SAMPLE)
    print(f"Audio: {audio_path} ({audio_duration_s:.2f}s, {len(pcm)} bytes PCM16 @ 16kHz)")
    print(f"Connecting to {ws_url} ...")

    t_connect = time.monotonic()
    ready_ev = asyncio.Event()
    finals: list[dict[str, object]] = []
    first_speech_start_s: float | None = None
    first_partial_s: float | None = None
    partial_count = 0
    audio_end_s: float | None = None
    error_msg: str | None = None

    async with websockets.connect(ws_url, open_timeout=15) as ws:
        print(f"[{time.monotonic() - t_connect:6.3f}s] ws connected")

        async def receiver() -> None:
            nonlocal first_speech_start_s, first_partial_s, partial_count, error_msg
            async for raw in ws:
                if not isinstance(raw, str):
                    continue
                now_s = time.monotonic() - t_connect
                msg = json.loads(raw)
                mtype = msg.get("type")
                if mtype == "ready":
                    print(f"[{now_s:6.3f}s] ready")
                    ready_ev.set()
                elif mtype == "speech_start":
                    if first_speech_start_s is None:
                        first_speech_start_s = now_s
                    print(f"[{now_s:6.3f}s] speech_start (server_at={msg.get('at')}ms)")
                elif mtype == "partial":
                    partial_count += 1
                    if first_partial_s is None:
                        first_partial_s = now_s
                        print(f"[{now_s:6.3f}s] first_partial: {msg.get('text')!r}")
                elif mtype == "final":
                    finals.append({"at_s": now_s, "text": msg.get("text"), "server_at": msg.get("at")})
                    since_end = (
                        f" (+{now_s - audio_end_s:.3f}s after audio_end)"
                        if audio_end_s is not None
                        else ""
                    )
                    print(f"[{now_s:6.3f}s] final{since_end}: {msg.get('text')!r}")
                elif mtype == "error":
                    error_msg = str(msg.get("message") or "unknown error")
                    print(f"[{now_s:6.3f}s] error: {error_msg}", file=sys.stderr)
                    ready_ev.set()

        recv_task = asyncio.create_task(receiver())
        try:
            await asyncio.wait_for(ready_ev.wait(), timeout=15.0)
            if error_msg:
                return 1

            stream_t0 = time.monotonic()
            total_chunks = (len(pcm) + CHUNK_BYTES - 1) // CHUNK_BYTES
            for idx in range(total_chunks):
                chunk = pcm[idx * CHUNK_BYTES : (idx + 1) * CHUNK_BYTES]
                await ws.send(chunk)
                target_elapsed = (idx + 1) * (CHUNK_MS / 1000.0)
                sleep_for = target_elapsed - (time.monotonic() - stream_t0)
                if sleep_for > 0:
                    await asyncio.sleep(sleep_for)

            audio_end_s = time.monotonic() - t_connect
            print(f"[{audio_end_s:6.3f}s] audio_end (streamed {total_chunks} chunks)")

            # Send short trailing silence so VAD endpointing triggers cleanly
            silence_chunks = max(1, int(trailing_silence_s / (CHUNK_MS / 1000.0)))
            zero_chunk = b"\x00" * CHUNK_BYTES
            for _ in range(silence_chunks):
                await ws.send(zero_chunk)
                await asyncio.sleep(CHUNK_MS / 1000.0)

            await ws.send(json.dumps({"type": "end"}))
            try:
                await asyncio.wait_for(recv_task, timeout=10.0)
            except asyncio.TimeoutError:
                recv_task.cancel()
        finally:
            if not recv_task.done():
                recv_task.cancel()
                with contextlib.suppress(Exception):
                    await recv_task

    print("\n--- Summary ---")
    print(f"speech_start : {first_speech_start_s:.3f}s" if first_speech_start_s is not None else "speech_start : none")
    print(f"first_partial: {first_partial_s:.3f}s (total partials={partial_count})" if first_partial_s is not None else f"first_partial: none (total partials={partial_count})")
    print(f"audio_end    : {audio_end_s:.3f}s" if audio_end_s is not None else "audio_end    : none")
    if finals:
        combined = " ".join(str(f["text"] or "").strip() for f in finals).strip()
        last_final_s = float(finals[-1]["at_s"])
        delta = (last_final_s - audio_end_s) if audio_end_s is not None else 0.0
        print(f"final        : {last_final_s:.3f}s (after audio_end: {delta:+.3f}s, utterances={len(finals)})")
        print(f"transcript   : {combined}")
        return 0
    print("final        : NONE (failed)", file=sys.stderr)
    return 1


def main() -> int:
    parser = argparse.ArgumentParser(description="Stream sample audio through /ws/stt and print timestamps.")
    port = os.environ.get("PORT", "3012")
    parser.add_argument("--url", default=f"ws://127.0.0.1:{port}/ws/stt", help="WebSocket URL")
    parser.add_argument("--audio", type=Path, default=DEFAULT_SAMPLE_AUDIO, help="Path to sample audio file")
    args = parser.parse_args()
    return asyncio.run(run_check(args.url, args.audio))


if __name__ == "__main__":
    raise SystemExit(main())
