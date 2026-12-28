# GroundVoice — faster voice turns via streamed TTS (build brief)

Repo `/home/sahil/voice-crm`, branch `feat/voice-stream` from current HEAD. Commit there. Do not push, merge, or edit `docs/`.

Problem: a voice turn currently waits for STT + LLM + **full TTS synthesis** before the browser gets anything (measured live ~10 s; reply caption also delayed). Fix: return the text turn as soon as the LLM finishes, then let the browser stream the spoken audio from Sarvam's HTTP streaming TTS endpoint so playback starts ~1 s later instead of waiting for the whole MP3.

Verified Sarvam facts:
- Streaming TTS: `POST https://api.sarvam.ai/text-to-speech/stream`, headers `api-subscription-key: <key>`, `Content-Type: application/json`, body same as REST: `{"text":"...", "language_code":"en-IN", "model":"bulbul:v4-flash", "speaker":"simran_en_customer", "output_audio_codec":"mp3"}` → response is **raw audio bytes streamed as generated** (`audio/mpeg`), up to 3,500 chars.
- REST TTS (existing `POST /text-to-speech`) stays for non-streaming callers.

## Backend changes

### `app/tts.py`
Add `stream_synthesize(text: str, language: str | None = None) -> Iterator[bytes]`:
- same key/text trimming (600 chars) / markdown strip as `synthesize`;
- `httpx.stream("POST", f"{base}/text-to-speech/stream", headers=..., json=...)` with `timeout=httpx.Timeout(60.0, connect=10.0)`;
- `raise_for_status()`, then `yield from resp.iter_bytes()` (use `with` context so the connection closes when the generator is exhausted/closed);
- `TTSUnavailableError` when no key.

### `app/main.py`
1. `GET /api/tts/stream` — query params `text: str` (required), optional `lang`. Returns `StreamingResponse(tts.stream_synthesize(text, lang), media_type="audio/mpeg")` with headers `Cache-Control: no-store`. 400 if text empty, 501 if TTS unavailable. Must not buffer (no `await response.read()`).
2. `POST /api/coach/{session_id}/voice` — add optional query param `speak: bool = Query(default=True)`. When `speak=false`, skip TTS entirely and return `audio_b64: null` (fast path: STT + coach.reply only). Default stays `true` so existing tests/clients are unchanged.

### Nothing else changes in the backend (same reply caps, same session payload).

## Frontend (`static/app.js`)

In the voice turn flow (`processCoachVoiceBlob` or its current equivalent):
1. Call `POST /api/coach/{id}/voice?speak=false` → get `{transcript, session}` fast; update session + captions immediately.
2. Then set the reply audio from a **streaming URL**: `const audio = new Audio('/api/tts/stream?text=' + encodeURIComponent(coachText) + '&t=' + Date.now());` — `coachText` = last coach message content. Play it; the existing `playing` / analyser / waveform / orb code must work with this Audio element (it is a normal HTMLAudioElement, but note it is a GET URL so no `data:` URI).
   - Keep the `Speaking…` state set when audio begins playing (`playing` event) and stop at `ended` → auto-listen again (existing flow).
   - If audio errors (`error` event) → toast "Voice reply unavailable" and continue text (existing fallback).
3. Keep the legacy path working: if the response *does* include `audio_b64` (some caller/tests), use it instead of the stream URL.
4. Because TTS no longer returns base64 in the normal path, make sure nothing reads `res.audio_b64` unconditionally. Update any tests that assert on the frontend? (no JS tests — only manual verification).

## Tests

- Add in `tests/test_voice_conversation.py` (or new `tests/test_tts_stream.py`):
  1. `POST /api/coach/{session_id}/voice?speak=false` with patched `stt.transcribe` → 200, `audio_b64 is None`, session has the new coach message (patched `coach.reply` or real with mocked LLM is fine — follow the existing test's monkeypatch style).
  2. `tts.stream_synthesize` yields the mocked chunks in order (mock `httpx.stream`), and raises `TTSUnavailableError` without a key.
  3. `GET /api/tts/stream?text=hello` with patched `tts.stream_synthesize` → 200, `content-type` starts with `audio/mpeg`, body equals the concatenated chunks.
- All existing tests must stay green (`.venv/bin/python -m pytest -q`, 29 passed).

## Verification

- Start local server with the repo `.env` (SARVAM + DeepSeek keys present, do not print them). Measure:
  - `POST /api/coach/{id}/voice?speak=false` total time for the 18.9 s sample audio at `~/.hermes/cache/documents/native-inputs/814069bee083ab8c2d8014003ca2aeb95d3f2b66e1372ca79b2440987d984b3d/audio_296a60a7767c.ogg`.
  - `GET /api/tts/stream?text=<reply>` time to **first byte** (`curl -N -w "ttfb=%{time_starttransfer}s total=%{time_total}s"`).
  - Report both numbers (baseline today: full `/voice` = 10 s live).
- Browser (headless, 390×844): call screen → voice turn — verify the reply caption appears before audio, audio plays, state goes Listening → Thinking → Speaking → Listening; 0 console errors.
- README: one line in the voice section about streaming TTS and the `speak=false` fast path.
