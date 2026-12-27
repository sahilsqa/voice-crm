# Remove Gemini entirely (build brief)

Repo: `/home/sahil/voice-crm`, branch: create `feat/remove-gemini` from current HEAD and commit there. Never push, never merge, do not edit `docs/`.

Goal: the app must have **zero dependency on Google Gemini** — no `google-genai` package, no `GEMINI_*` env vars, no Gemini code paths, no Gemini text in UI/docs. The LLM already runs on DeepSeek via the OpenAI-compatible path (keep that as the single LLM provider path: `FALLBACK_API_KEY` / `FALLBACK_BASE_URL` / `FALLBACK_MODEL`).

## 1. Backend: delete Gemini

- `app/llm.py`: delete `_call_gemini` and the Gemini-first branch in `call_structured`. Chain becomes: OpenAI-compatible provider (if `FALLBACK_API_KEY`) → local rule engine (`set_last_engine("local")`). No `from google import genai` anywhere.
- `app/config.py`: delete `get_gemini_api_key`, `get_gemini_model`; remove gemini from `detect_engines` (llm = provider name from base url/model, e.g. `deepseek`/`openai`/`groq`/`openrouter`/`local`).
- `requirements.txt`: remove `google-genai`.
- Grep for `gemini`/`GEMINI`/`google.genai` and remove every remaining occurrence in `app/`, `scripts/`, `tests/`, `.env.example`, `docker-compose.yml`, `README.md`.

## 2. Speech-to-text without Gemini (`app/stt.py`)

Implement a generic OpenAI-compatible transcription call:

- Env: `STT_API_KEY` (required for server STT), `STT_BASE_URL` (default `https://api.groq.com/openai/v1`), `STT_MODEL` (default `whisper-large-v3-turbo`). Config getters `get_stt_api_key()`, `get_stt_base_url()`, `get_stt_model()`.
- `transcribe(audio_bytes, mime)`: `POST {STT_BASE_URL}/audio/transcriptions` with `httpx` multipart: `file` (filename `note.webm`, content-type from mime), `model`, `language=en`, `response_format=json`. Return `text`. Works for Groq (same API shape) and OpenAI.
- No key → raise `STTUnavailableError("Speech-to-text requires STT_API_KEY (Groq Whisper or OpenAI Whisper); type a note or configure STT.")` → `/api/voice` keeps returning 501 `{ok:false, detail}`.
- `/api/health` `engines.stt`: `"groq-whisper"` / `"openai-whisper"` when the STT key is set (detect from base url), else `"none"`.
- `.env.example`: replace the Gemini block with `STT_API_KEY=`, `STT_BASE_URL=https://api.groq.com/openai/v1`, `STT_MODEL=whisper-large-v3-turbo`.
- `docker-compose.yml`: replace `GEMINI_API_KEY`/`GEMINI_MODEL` with the three `STT_*` vars.

## 3. Browser dictation fallback (so the mic works with no STT key)

In `static/app.js` `toggleMic()`: if the server has no STT (`state.health.engines.stt === "none"`), do **not** upload audio. Instead use the browser Web Speech API (`window.SpeechRecognition || window.webkitSpeechRecognition`) to dictate into `#note-textarea`:

- tap mic → start recognition (`lang = "en-IN"`, `continuous = true`, `interimResults = true`); mic ring gets `.recording`; `#mic-status` shows "Listening… tap to stop"; interim text appends to the textarea (replace the last interim chunk, don't duplicate).
- tap again → `stop()`; on `onresult` final text stays in `#note-textarea`; user then taps "Draft CRM update" (existing `submitTypedNote`) — do not auto-submit.
- `onerror` (e.g. `not-allowed`, `no-speech`) → `showAlert(...)` and reset UI.
- If `SpeechRecognition` is unavailable (Firefox), keep the existing alert: "Microphone capture is unavailable in this browser. Type your note below."
- When server STT **is** configured, keep the current MediaRecorder → `/api/voice` flow unchanged.

## 4. Tests

- Update `tests/test_api.py`: rename/replace the gemini-named test with `test_voice_returns_501_without_stt_key` (health engines now `{"llm": "local", "stt": "none", "enrich": "mock-apollo"}` with keys deleted).
- Add a test for `stt.transcribe` with a monkeypatched `httpx.Client.post` returning `{"text": "Met Rakesh at Acme Traders..."}` and `STT_API_KEY` set → returns the text, and `/api/health` reports the STT engine.
- All existing tests (16) must still pass: `.venv/bin/python -m pytest -q`.

## 5. Docs

README: stack/LLM section describes DeepSeek (OpenAI-compatible) only; env table swaps `GEMINI_*` for `STT_*`; mention mic works either via server Whisper (STT_API_KEY) or browser dictation when no key; remove every "Gemini" mention.

## Acceptance

- `grep -ri gemini app static tests requirements.txt docker-compose.yml .env.example README.md` → no matches.
- `.venv/bin/python -m pip install -r requirements.txt` succeeds (google-genai uninstalled) and `pytest -q` all green.
- Server runs with only `FALLBACK_API_KEY` (DeepSeek) set: Coach works, `/api/health` shows `llm: deepseek, stt: none, enrich: mock-apollo`; mic button in Chrome uses browser dictation into the textarea.
