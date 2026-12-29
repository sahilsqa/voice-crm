#!/usr/bin/env python3
"""Latency check for the coach reply path.

Start a local server (e.g. PORT=4620 DB_PATH=/tmp/x.db AUTO_SEED=0 uvicorn app.main:app --port 4620)
then:  .venv/bin/python scripts/latency_check.py --url http://127.0.0.1:4620

Prints: /reply total, /reply/stream time-to-first-sentence, time-to-session, and the TTS stream TTFB
for the first sentence (so you can see total first-audio latency).
"""

from __future__ import annotations

import argparse
import json
import sys
import time

import httpx

SAMPLE_TURN = "They have 150 employees and they want it live next month with a budget of 35000."


def main() -> int:
    ap = argparse.ArgumentParser(description="Measure coach reply + TTS latency.")
    ap.add_argument("--url", default="http://127.0.0.1:4620")
    ap.add_argument("--customer-id", type=int, default=4)
    ap.add_argument("--message", default=SAMPLE_TURN)
    args = ap.parse_args()
    base = args.url.rstrip("/")

    with httpx.Client(timeout=60.0) as c:
        t0 = time.perf_counter()
        st = c.post(f"{base}/api/coach/start", json={"customer_id": args.customer_id, "rep": "Priya"})
        st.raise_for_status()
        sid = st.json()["session_id"]
        print(f"start      : {time.perf_counter()-t0:.2f}s")

        # --- non-streaming /reply
        t0 = time.perf_counter()
        r = c.post(f"{base}/api/coach/{sid}/reply", json={"message": args.message})
        r.raise_for_status()
        reply_total = time.perf_counter() - t0
        msgs = r.json().get("messages") or []
        coach_text = next((m["content"] for m in reversed(msgs) if m.get("role") == "coach"), "")
        print(f"/reply     : total={reply_total:.2f}s  engine={r.json().get('engine')}")

        # --- streaming
        st2 = c.post(f"{base}/api/coach/start", json={"customer_id": args.customer_id, "rep": "Priya"}).json()
        sid2 = st2["session_id"]
        t0 = time.perf_counter()
        first_sentence = None
        session_at = None
        sentences: list[str] = []
        with c.stream("POST", f"{base}/api/coach/{sid2}/reply/stream", json={"message": args.message}) as resp:
            resp.raise_for_status()
            buf = ""
            for chunk in resp.iter_text():
                buf += chunk
                while "\n" in buf:
                    line, buf = buf.split("\n", 1)
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        ev = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if ev.get("type") == "sentence":
                        dt = time.perf_counter() - t0
                        if first_sentence is None:
                            first_sentence = dt
                        sentences.append(ev["text"])
                        print(f"  sentence @ {dt:.2f}s: {ev['text'][:70]}")
                    elif ev.get("type") == "session":
                        session_at = time.perf_counter() - t0
        print(f"/reply/stream: first_sentence={first_sentence}s  session={session_at}s")

        first = sentences[0] if sentences else coach_text[:80]
        t0 = time.perf_counter()
        with c.stream("GET", f"{base}/api/tts/stream", params={"text": first}) as tr:
            tr.raise_for_status()
            first_byte = None
            total = 0
            for b in tr.iter_bytes():
                if first_byte is None:
                    first_byte = time.perf_counter() - t0
                total += len(b)
        print(f"/api/tts/stream: ttfb={first_byte}s  total={time.perf_counter()-t0:.2f}s  bytes={total}")
        if first_sentence is not None and first_byte is not None:
            print(f"FIRST AUDIO (stream path): {first_sentence + first_byte:.2f}s after the rep's final")
        print(f"FIRST AUDIO (reply path) : {reply_total + (first_byte or 0):.2f}s after the rep's final")
    return 0


if __name__ == "__main__":
    sys.exit(main())
