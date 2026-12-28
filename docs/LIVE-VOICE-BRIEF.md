# GroundVoice — real-time streaming voice turn (build brief)

Repo `/home/sahil/voice-crm`, branch: create `feat/live-voice` from current HEAD (`feat/voice-stream`). Commit there. Do not push, merge, or edit `docs/`.

Goal: kill the "record → upload → wait → reply" turn model. Today a voice turn is: browser records the full utterance (VAD waits 800 ms of silence) → POST the whole blob → server runs STT (rest, ~2 s) → LLM (~1–2 s) → returns text → browser opens a second request for streamed TTS. Result: ~5 s of dead air between the rep stopping and the coach speaking.

New design: **stream the mic audio to Sarvam Realtime STT over a WebSocket while the rep talks**, finalise on Sarvam's own VAD event, immediately call the coach, and **stream TTS back sentence-by-sentence**. Target: first coach audio ≈ 1.0–1.5 s after the rep stops talking (measured; report the number).

## Verified Sarvam facts (do not re-research)

- **Realtime STT**: `wss://api.sarvam.ai/speech-to-text-realtime/ws` — auth via query/header; connect params (sarvam docs): `language_code` (e.g. `en-IN`, `auto`), `model` (`saaras:v4` or `saaras:v3-realtime`), `stream_type=fast`, `input_audio_codec=linear16`, `sample_rate=16000` (also accepts 8000/24000/48000), `vad` params in ms: `threshold`, `silence_duration_ms`, `min_speech_duration_ms`. Send each chunk as JSON `{"event":"audio_input","audio":"<base64 linear16 PCM>"}` or raw binary frames. Server events: `session.begin`, `vad.speech_start`, `vad.speech_end`, `transcript.partial` (`text`), `transcript.final` (`text`), `end`/`session.end`, `error` (`code`, `is_fatal`, `message`). Send `{"event":"ping"}` to keep alive; `{"event":"end"}` for graceful close.
  - Check the SARVAM docs page for the exact auth mechanism and required params before coding: https://docs.sarvam.ai/api/api-guides-tutorials/speech-to-text/realtime-streaming.md and https://docs.sarvam.ai/api-reference/speech-to-text/transcribe/realtime/ws (and the `sarvamai` Python SDK's `speech_to_text_realtime_streaming` — installing the `sarvamai` package is acceptable and preferred if it makes auth/queries reliable; pin the version in requirements.txt).
- **TTS WebSocket** (optional second stage): `GET /text-to-speech/ws` streams mp3 per text message (≤2500 chars each, <500 recommended). Keep using the existing HTTP stream (`/api/tts/stream`) for now unless the WS is trivial — the sentence split is the important part.

## Backend design

### New module `app/live_stt.py`
- `async def stream_transcribe(ws_client, ...)`? Simpler shape: the **browser** talks to our FastAPI over its own WebSocket `/ws/stt` (the browser cannot hold the Sarvam key). Our server opens the Sarvam realtime WS (using `websockets` or `httpx-ws`; pick whichever installs cleanly on py3.12 — pin in `requirements.txt`), forwards the browser's audio chunks (binary PCM16 16 kHz mono) as base64 JSON to Sarvam, and forwards Sarvam events back to the browser as JSON text:
  - `{"type":"partial","text":"..."}` on `transcript.partial`
  - `{"type":"speech_start","at":<ms since connect>}` on `vad.speech_start`
  - `{"type":"final","text":"...","at":<ms>}` on `transcript.final` (also marks the turn boundary)
  - `{"type":"error","message":"..."}` on upstream error / unexpected close
  - `{"type":"ready"}` once Sarvam session.begin is received.
- Config: `LIVE_STT_URL` (default the Sarvam realtime endpoint), `LIVE_STT_MODEL` (default `saaras:v4` — pass model in the connect query; if the endpoint rejects `saaras:v4`, fall back to `saaras:v3-realtime` and log), `LIVE_STT_SILENCE_MS` (default 450 — keep turns snappy; Sarvam's min may clamp), `LIVE_STT_LANGUAGE` (default from `get_stt_language()`), `LIVE_STT_ENABLED` derived from `SARVAM_API_KEY` present.
- `/api/health` — add `live_stt: "sarvam-realtime" | "none"`.

### Existing HTTP endpoint stays
`POST /api/coach/{id}/voice` (speak on/off), `/api/voice`, `/api/tts/stream` keep working — used as fallback when the live socket fails to connect.

### Faster TTS: sentence streaming
In `app/main.py` add `GET /api/tts/stream` already returns mp3; add `GET /api/tts/stream?text=...&split=sentence`? No — keep server simple: the **browser** splits the coach reply into sentences and requests `/api/tts/stream?text=<sentence>` for each, pre-fetching the next sentence while the current one plays. (First sentence = lowest latency; subsequent ones hide behind playback.) Nothing to change server-side for this.

### Coach turn latency
- In `coach.reply`, measure and store nothing new; keep it as-is.
- Make sure `MAX_TTS_CHARS` (600) doesn't block: each sentence is ≤ 250 chars.

## Frontend design (`static/app.js`, call view `#coach-call`)

When the call screen is open (voice mode active), replace the MediaRecorder + `/voice` upload loop with:

1. **Connect**: on call start (or after the first successful mic permission), open mic via `getUserMedia({audio:{sampleRate:16000, channelCount:1, echoCancellation:true, noiseSuppression:true}})` → create an `AudioContext({sampleRate:16000})`, `createMediaStreamSource`, `AudioWorkletNode` (or `ScriptProcessorNode` fallback) to grab Float32 frames → convert to **Int16 PCM** → `WebSocket("wss://<host>/ws/stt")` (same-origin `ws://`/`wss://`) → send binary chunks of ~100–200 ms.
   - State: `Connecting…` → on `{"type":"ready"}` → `Listening…`.
   - On `speech_start`: stop any queued coach audio (barge-in), clear the temp caption, switch status to `Listening…`.
   - On `partial`: live caption "YOU" updates (one-line).
   - On `final`: freeze the rep caption, set status `Thinking…`, call `POST /api/coach/{id}/reply` with `{message: final.text}` (text endpoint — no STT round-trip).
2. **Coach reply**: take the reply text, split into sentences (`/(?<=[.!?])\s+/`), show the full caption immediately; then
   - `const a1 = new Audio('/api/tts/stream?text=' + encodeURIComponent(sentence1))`, play it; while it plays, pre-create `new Audio(...)` for sentence 2 and wait on `canplaythrough` (or simply start loading by assigning src), play next on `ended`; chain all sentences.
   - Set status `Speaking…`, drive the orb/waveform from the playing `AudioContext.createMediaElementSource(audio)` analyser (already exists — keep it working).
   - When the last sentence ends → wait 150 ms → ensure mic stream is still live (it is; keep it connected the whole call) → status back to `Listening…` (do NOT reconnect the socket per turn — reuse it).
3. **Mute**: stops sending audio chunks (do not close the socket or the mic stream); status `Muted`. Unmute resumes sending.
4. **End call**: close the WS, stop mic tracks, close AudioContext, stop TTS audio, close call view (existing behaviour + timer toast).
5. **Fallbacks**: if the WS fails to open or errors fatally, fall back to the existing record-upload loop (`/api/coach/{id}/voice?speak=false` + `/api/tts/stream`) and show a small toast "Live mode unavailable — using upload mode".
6. Keep captions/notes/win-chance/suggestion-chip/session view unchanged. Suggestion chip click still sends text via `/api/coach/{id}/reply` + TTS (no mic).

### Buttons/ids to keep
`btn-call-end`, `btn-call-mute`, `btn-call-notes`, `btn-call-minimize`, `call-status`, `call-timer`, `coach-call`, `btn-coach-voice`, suggestion chip, composer.

## Verification

- Unit tests (`tests/test_live_stt.py`): frame conversion helper (Float32 → Int16 PCM bytes, correct length & clamp), sentence splitter (`split_sentences`), WS relay handles `vad.speech_end` + `transcript.final` events (use FastAPI `TestClient.websocket_connect` against a fake upstream — monkeypatch the upstream connector). Keep the other 32 tests green.
- Browser (headless, 390×844) on a local dev server with the Sarvam key: open call screen, confirm WS connects (`ready`), speak is not possible headless — so ALSO write a tiny `scripts/live_check.py` that connects to `/ws/stt`, streams the 18.9 s sample audio (converted to 16 kHz mono PCM16 via ffmpeg) in real time chunks, and prints the timestamps of: connection ready, speech_start, first partial, final — proving the pipeline works end to end. Report those numbers.
- Measure and report: time from `final` received → first coach audio request start (should be ~0) and from `final` → first TTS byte (curl TTFB for sentence 1), plus the API `/api/coach/{id}/reply` latency.
- README: document the live WS mode, the fallback mode, and the new env vars.

## Acceptance
- `pytest -q` green (32 + new).
- `scripts/live_check.py` produces a final transcript from the sample audio via the WS relay.
- Call screen uses live streaming by default when `SARVAM_API_KEY` is set; falls back cleanly otherwise; 0 console errors; no horizontal scroll at 390 px.

## Verified facts (measured today by the operator — use these)

- `sarvamai==0.1.52` is installed in `.venv` and `websockets 17.4` is available.
- SDK call that worked end-to-end with the sample audio:
  ```python
  async with client.speech_to_text_realtime_streaming.connect(
      language_code="en-IN", model="saaras:v4", stream_type="fast",
      endpointing="vad", encoding="linear16", sample_rate="16000",
      silence_duration_ms="450",
  ) as ws:
      await ws.send_realtime_audio_input(RealtimeAudioInput(audio=base64_pcm16_chunk))
      ...
      await ws.send_realtime_end(RealtimeEnd())
  ```
  Events observed: `session.begin`, `vad.speech_start`, many `transcript.partial` (with `text`), `vad.speech_end`, `transcript.final` (with `text`), `session.end`.
- Timing from that run (18.9 s sample): `vad.speech_end` 0.06 s after audio ended; `transcript.final` 0.41 s after audio ended. So end-of-turn → text is ~0.4 s with this WS vs ~2 s with the REST call.
- TTS streaming first-sentence TTFB measured 0.27 s (total 0.79 s for a 78-char sentence).
- Therefore the target turn: ~0.4 s (final) + ~1.2 s LLM reply + ~0.3 s TTS TTFB ≈ **2 s to first audio**, continuing to stream — vs ~5–10 s today.
