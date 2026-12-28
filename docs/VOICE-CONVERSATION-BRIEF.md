# GroundVoice — voice conversation with the coach (build brief)

Repo `/home/sahil/voice-crm`, branch: create `feat/voice-conversation` from current HEAD (`feat/clean-ui`). Commit there; do not push, merge, or edit `docs/`.

User goal: **hands-free voice conversation with the coach inside the app** — the rep taps a mic, talks, the coach answers *out loud* and listens again automatically, turn after turn (with interruption). This replaces "browser dictation" and is not a one-way read-aloud button. Powered by **Sarvam** (key is configured as `SARVAM_API_KEY`): Saaras v4 STT + Bulbul v4 Flash TTS. The LLM remains DeepSeek via the existing `app/llm.py`.

## Verified Sarvam API facts (do not re-research)

STT REST — `POST https://api.sarvam.ai/speech-to-text`, header `api-subscription-key: <key>`, multipart:
`file` (audio), `model=saaras:v4`, `language_code=<en-IN | hi-IN | unknown>`, `mode=transcribe`.
Response JSON: `{"transcript": "...", "language_code": "en-IN", "request_id": "..."}`.
Max **30 seconds** per REST request — longer audio returns HTTP 400:
`{"error":{"code":"invalid_request_error","message":"Audio duration exceeds the maximum limit of 30 seconds. Please use the batch API for longer audio files."}}`
Accepted formats include webm, ogg, wav, mp3.

TTS REST — `POST https://api.sarvam.ai/text-to-speech`, header `api-subscription-key: <key>`, JSON:
`{"text":"...", "language_code":"en-IN", "model":"bulbul:v4-flash", "speaker":"simran_en_customer", "output_audio_codec":"mp3"}`
Response JSON `{"audios":["<base64 mp3>"]}`. Max 2,500 chars.

## 1. Backend

### config.py
- `get_sarvam_api_key()` ← `SARVAM_API_KEY`.
- `get_stt_language()` ← `STT_LANGUAGE` (default `en-IN`; pass through, `unknown` = auto-detect).
- `get_tts_model()` ← `TTS_MODEL` default `bulbul:v4-flash`; `get_tts_speaker()` ← `TTS_SPEAKER` default `simran_en_customer`; `get_tts_language()` ← `TTS_LANGUAGE` default `en-IN`.
- `detect_engines()` returns keys `llm`, `stt`, `tts`, `enrich`:
  - `stt`: `sarvam-saaras` if `SARVAM_API_KEY`, else existing `groq-whisper`/`openai-whisper` if `STT_API_KEY`, else `none`.
  - `tts`: `sarvam-bulbul` if `SARVAM_API_KEY`, else `none`.

### stt.py — Sarvam first
`transcribe(audio_bytes, mime)`:
1. If `SARVAM_API_KEY`: call Sarvam REST as above (multipart, `httpx`, timeout 60s). Read `transcript`. On HTTP 400 whose body mentions `30 seconds` → **chunk**: write audio to a temp file, run ffmpeg (`shutil.which("ffmpeg")`; if missing raise ValueError with a clear message "Audio longer than 30s requires ffmpeg") to split into ~25s mono 16 kHz WAV chunks: `ffmpeg -y -i in -vf "aresample=16000" -ac 1 -f segment -segment_time 25 -reset_timestamps 1 chunk_%03d.wav`, transcribe each chunk (same REST call, file `chunk_000.wav`, mime `audio/wav`), join transcripts with a space. Clean up temp dir.
2. Else existing OpenAI-compatible Whisper path (`STT_API_KEY` etc.) unchanged.
3. Else `STTUnavailableError` (message mentions SARVAM_API_KEY).
Send `language_code` from `get_stt_language()`.

### tts.py (new)
`synthesize(text: str, language: str | None = None) -> bytes` → returns MP3 bytes from Sarvam TTS; trim text to 1500 chars; strip markdown asterisks/backticks before speaking; if no `SARVAM_API_KEY` raise `TTSUnavailableError`.

### main.py
- `POST /api/tts` body `{"text": "..."}` → `{"audio_b64": "...", "mime": "audio/mpeg"}`; 501 if no TTS.
- `POST /api/coach/{session_id}/voice` — multipart `audio` file (+ optional `rep` form) →
  1. transcribe via `stt.transcribe` (400 on empty, 501 on STT unavailable);
  2. `coach.reply(session_id, transcript)` (same logic as the text reply — slot extraction, scoring, next question);
  3. `tts.synthesize(last coach message text)` — if TTS unavailable or fails, set `audio_b64` to null (do not fail the request);
  4. respond `{"transcript": "...", "session": <session payload>, "audio_b64": "..."|null, "mime": "audio/mpeg"}`.
- `/api/health` now includes `tts` engine (update existing tests accordingly).
- `/api/voice` (Log tab) automatically gains Sarvam STT through stt.py; no shape change.

### Packaging
- `Dockerfile`: install ffmpeg (`apt-get update && apt-get install -y --no-install-recommends ffmpeg && rm -rf /var/lib/apt/lists/*`) before pip install.
- `.env.example`: add `SARVAM_API_KEY=`, `STT_LANGUAGE=en-IN`, `TTS_MODEL=bulbul:v4-flash`, `TTS_SPEAKER=simran_en_customer`, `TTS_LANGUAGE=en-IN`.
- `docker-compose.yml`: pass the same five env vars into the container.

## 2. Frontend — Coach tab voice mode (`static/app.js`, `static/index.html`, `static/styles.css`)

Keep the approved clean light UI exactly as is; only add voice controls.

- In the coach composer bar add a **mic button** (id `btn-coach-voice`, circular accent, mic SVG) as the first tool button, aria-label "Start voice conversation". When voice mode is active it turns into a stop/interrupt control (state driven).
- Voice mode status strip sits directly above the composer (id `coach-voice-status`), hidden unless active: shows a pulsing dot + text `Listening…` / `Thinking…` / `Speaking…` and a small **End** text button (id `btn-coach-voice-end`). Styling consistent with the light theme (white pill, `--line` border, accent dot).
- **Loop** (`startVoiceTurn()`):
  1. `Listening…`: getUserMedia(audio) + MediaRecorder (audio/webm) + WebAudio `AnalyserNode` VAD: wait for speech (RMS > 0.02), then detect end when RMS stays < 0.02 for 1.2 s, hard stop at 25 s. On stop → blob.
  2. Send `FormData` (`audio`, filename `note.webm`) to `POST /api/coach/{id}/voice`. Show `Thinking…`.
  3. Response: update `state.coachSession = res.session`, re-render the session (existing `renderCoachSession`) so the rep transcript and coach reply appear as normal chat bubbles.
  4. If `res.audio_b64` → `Speaking…`: play `new Audio("data:audio/mpeg;base64," + audio_b64)`; on `ended` → wait 300 ms → `startVoiceTurn()` again (continuous conversation). If `audio_b64` is null → stop voice mode and toast "Voice reply unavailable — continuing in text".
  5. Errors (mic permission, network): toast the message, exit voice mode cleanly.
- **Barge-in**: while `Speaking…`, tapping `btn-coach-voice` stops the audio immediately and starts listening for the next turn. While `Listening…`, tapping it stops recording and processes what was said.
- **End**: `btn-coach-voice-end` (also switching tab or clicking back) stops audio, stops recorder, resets state, hides the strip, restores the mic icon. Release the mic stream tracks on stop.
- Guard: voice mode requires a session (`state.coachSession.session_id`); if no session, toast "Pick a customer first".
- Do not block typing while voice mode is active (send text still works; sending text exits voice mode).
- Log tab stays as is: its mic uses `/api/voice` (now Sarvam).

## 3. Tests (no real network)

- `tests/test_voice_conversation.py`:
  1. `stt.transcribe` with monkeypatched `httpx.Client.post` returning `{"transcript": "Met Rakesh at Acme Traders"}` and `SARVAM_API_KEY=test` → returns that text; assert the request URL ends `/speech-to-text` and form data includes `model=saaras:v4`.
  2. `tts.synthesize("Hello")` with patched post returning `{"audios":[base64("abc")]}` → returns `b"abc"`; no key → `TTSUnavailableError`.
  3. `POST /api/coach/{session_id}/voice` with patched `stt.transcribe` → "We need it live by next month", patched `tts.synthesize` → b"MP3": 200, `transcript` matches, `session.messages[-2].role == "rep"`, `audio_b64` decodes to b"MP3".
  4. Same endpoint with TTS raising → 200 and `audio_b64` null.
  5. `/api/health` engines include `stt: "sarvam-saaras"`, `tts: "sarvam-bulbul"` when `SARVAM_API_KEY` set (and `tts: "none"` when not).
- Update `tests/test_api.py` health assertion for the new `tts` key (keys deleted → `{"llm":"local","stt":"none","tts":"none","enrich":"mock-apollo"}`).
- All tests must pass: `.venv/bin/python -m pytest -q`.

## 4. Docs

README: new "Voice conversation" section (how to start, what happens each turn, barge-in, costs: STT ₹0.49/min + TTS ₹2/1000 chars), env table rows for the new vars, health engines list.

## Acceptance

- `pytest -q` green (old 17 + new).
- Local run with `SARVAM_API_KEY` from `~/sarvam-key` (ask the operator; do NOT hardcode or print the key): `/api/health` shows `stt: sarvam-saaras`, `tts: sarvam-bulbul`; `POST /api/voice` with an .ogg voice sample returns an accurate transcript; `POST /api/coach/{id}/voice` with a short audio clip returns transcript + audio_b64 that decodes to an MP3; frontend voice mode shows Listening → Thinking → Speaking and auto-listens again.
