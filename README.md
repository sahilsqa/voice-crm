# GroundVoice

Voice-first CRM copilot for B2B sales reps selling **Mera.work** (mera.work), an employee monitoring solution (attendance, timesheets, activity monitoring, productivity reporting).  
A sales rep talks for 30–60 seconds (or types a quick note) after a customer meeting; GroundVoice matches the customer, drafts a structured CRM update (deal stage, INR amount, summary note, follow-up task, calendar meeting), enriches the account, scores conversion likelihood with a Gradient Boosted Decision Tree model, and prepares a next-call brief. **Nothing is written to the CRM until the rep taps Confirm & write.**

---

## Stack

- **Backend**: Python 3.12+, FastAPI, Uvicorn, SQLite (`data/app.db`, WAL mode)
- **AI Layer**:
  - LLM (provider-agnostic): any OpenAI-compatible `/chat/completions` endpoint via `FALLBACK_BASE_URL` / `FALLBACK_MODEL` / `FALLBACK_API_KEY` — **DeepSeek is the default** (`https://api.deepseek.com` / `deepseek-chat`), also works with OpenAI, Groq, OpenRouter, Together, Ollama. With no keys at all it falls back to a deterministic offline rule engine (`local`).
  - Speech-to-text: **Sarvam Saaras v4** (`SARVAM_API_KEY`, `saaras:v4`, with automatic 25s ffmpeg chunking for recordings over 30s) first; falls back to OpenAI-compatible `/audio/transcriptions` via `STT_API_KEY` / `STT_BASE_URL` / `STT_MODEL` (Groq Whisper default or OpenAI Whisper). When neither is set, the Log tab mic automatically uses browser Web Speech dictation into the note box (Chrome/Edge).
  - Text-to-speech: **Sarvam Bulbul v4 Flash** (`SARVAM_API_KEY`, `bulbul:v4-flash`, MP3 output) for spoken coach replies in hands-free voice conversation mode.
  - Enrichment: Apollo.io (`APOLLO_API_KEY`) with 30-day SQLite cache, automatically falling back to `mock-apollo` seeded Indian B2B profiles
- **ML Conversion Scoring**: `scikit-learn` `GradientBoostingClassifier` trained on `data/history_deals.csv` → `app/model.joblib` (committed and regenerated during `docker build` via `scripts/train.py`, with heuristic fallback if absent)
- **Frontend**: Mobile-first (`390×844` and `1280×800`) clean light 3-tab vanilla HTML/CSS/JS SPA served at `/` (zero build step, zero external CDNs)

---

## Quick Start (Local)

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# 1. Generate deterministic dataset, train GBDT model, and seed SQLite
python scripts/make_data.py
python scripts/train.py
python scripts/seed.py

# 2. Configure optional API keys
cp .env.example .env

# 3. Start server (defaults to PORT=3012)
PORT=3012 uvicorn app.main:app --host 0.0.0.0 --port 3012
```

Open `http://localhost:3012`.

---

## Docker

```bash
docker build -t groundvoice .
docker compose up -d
```

During `docker build`, `scripts/make_data.py`, `scripts/train.py`, and `scripts/seed.py` run automatically so `app/model.joblib` and `data/app.db` are ready out of the box.

---

## Environment Variables

All configuration is read through `app/config.py` (see `.env.example`):

| Variable | Default | Purpose |
|---|---|---|
| `PORT` | `3012` | HTTP listen port |
| `SARVAM_API_KEY` | *(unset)* | Enables **Sarvam Saaras v4** STT (`sarvam-saaras`), **Sarvam Realtime** live streaming STT (`sarvam-realtime`), and **Sarvam Bulbul v4 Flash** TTS (`sarvam-bulbul`) for hands-free Coach voice calls and `/api/voice` |
| `STT_LANGUAGE` | `en-IN` | Sarvam STT language code (`en-IN`, `hi-IN`, or `unknown` for auto-detect) |
| `LIVE_STT_URL` | `wss://api.sarvam.ai/speech-to-text-realtime/ws` | Sarvam Realtime STT WebSocket endpoint used by `/ws/stt` |
| `LIVE_STT_MODEL` | `saaras:v4` | Sarvam Realtime STT model (falls back to `saaras:v3-realtime` if rejected) |
| `LIVE_STT_SILENCE_MS` | `450` | Server-side VAD silence duration (ms) for end-of-turn detection |
| `LIVE_STT_VAD_THRESHOLD` | `0.55` | Sarvam Realtime VAD sensitivity threshold (`0.0`–`1.0`; higher rejects more room noise) |
| `LIVE_STT_MIN_SPEECH_MS` | `350` | Minimum speech burst duration (ms) before Sarvam VAD triggers speech start |
| `LIVE_STT_PREFIX_PADDING_MS` | `300` | Leading audio padding (ms) kept before detected speech start |
| `TURN_MERGE_MS` | `900` | Normal merge window (ms) in `/ws/stt` when pending final text looks like the rep may continue |
| `TURN_FAST_FLUSH_MS` | `250` | Fast flush delay (ms) when pending final text looks like a complete sentence/turn |
| `TURN_MAX_HOLD_MS` | `2200` | Hard cap (ms) on how long the oldest buffered final can be held before flushing |
| `NOISE_GATE_ENABLED` | `1` | Enable (`1`) or bypass (`0`) the server-side adaptive PCM noise gate on `/ws/stt` |
| `NOISE_GATE_FLOOR_DBFS` | `-50` | Initial adaptive noise floor (dBFS) for the server noise gate |
| `NOISE_GATE_MIN_FLOOR_DBFS` | `-70` | Minimum clamped adaptive noise floor (dBFS) |
| `NOISE_GATE_MARGIN_DB` | `8` | Margin (dB) above the adaptive noise floor required to pass a frame as speech |
| `NOISE_GATE_HANGOVER_MS` | `500` | Hangover window (ms) after speech so word tails are not clipped |
| `LIVE_STT_LANGUAGE` | `STT_LANGUAGE` (`en-IN`) | Language code for live streaming STT (`en-IN`, `hi-IN`, `auto`, etc.) |
| `LIVE_STT_ENABLED` | derived from `SARVAM_API_KEY` | Set to `0`/`false` to explicitly disable live WS mode and force upload fallback |
| `TTS_MODEL` | `bulbul:v4-flash` | Sarvam TTS model name |
| `TTS_SPEAKER` | `simran_en_customer` | Sarvam TTS voice speaker name |
| `TTS_LANGUAGE` | `en-IN` | Sarvam TTS language code |
| `STT_API_KEY` | *(unset)* | Fallback server `/api/voice` audio transcription via Groq Whisper or OpenAI Whisper when `SARVAM_API_KEY` is unset (when both are unset, Log mic uses browser Web Speech dictation) |
| `STT_BASE_URL` | `https://api.groq.com/openai/v1` | Base URL for OpenAI-compatible `/audio/transcriptions` |
| `STT_MODEL` | `whisper-large-v3-turbo` | Whisper model name for `/api/voice` |
| `FALLBACK_API_KEY` | *(unset)* | Key for the OpenAI-compatible LLM (DeepSeek default; also OpenAI/Groq/OpenRouter/Together/Ollama) — falls back to local rules when unset or unreachable |
| `FALLBACK_BASE_URL` | `https://api.deepseek.com` | Base URL for `/chat/completions` |
| `FALLBACK_MODEL` | `deepseek-chat` | Model name for the OpenAI-compatible LLM |
| `APOLLO_API_KEY` | *(unset)* | Enables live Apollo.io enrichment (uses `mock-apollo` when unset) |
| `DB_PATH` | `data/app.db` | SQLite database file path |
| `MODEL_PATH` | `app/model.joblib` | Trained `joblib` model bundle path |

### Health Engines (`/api/health`)

`GET /api/health` reports the active engines under `engines` without exposing keys:

- `llm`: detected provider (`deepseek`, `openai`, `groq`, `openrouter`, `together`, `fireworks`, `ollama`, `fallback`) or `local`
- `stt`: `sarvam-saaras` when `SARVAM_API_KEY` is set, else `groq-whisper` / `openai-whisper` / `whisper` when `STT_API_KEY` is set, else `none`
- `live_stt`: `sarvam-realtime` when `SARVAM_API_KEY` is set (and `LIVE_STT_ENABLED` is not disabled), else `none`
- `tts`: `sarvam-bulbul` when `SARVAM_API_KEY` is set, else `none`
- `enrich`: `apollo` when `APOLLO_API_KEY` is set, else `mock-apollo`

---

## UI

GroundVoice ships a clean, light, mobile-first single-page app built with vanilla HTML/CSS/JS and inline SVG icons — fixed bottom tabs on mobile (`< 900px`) and a slim horizontal tab bar under the header on desktop (`≥ 900px`). A compact rep chip in the top-right opens a popover to switch rep name and view the active AI and enrichment engines.

- **Coach**: Opens directly to a customer picker with live search, up to five recent accounts, a blank-chat link, and resumable sessions under *Continue*. Picking a customer opens a chat-first workspace (single column on mobile; chat left with a sticky 360px insights column on desktop) featuring a plain win-chance progress bar, a one-tap suggestion chip above the composer, four single-open insight accordions (*Deal gaps*, *Best time to call*, *What to say*, *Why this score*), a bottom-sheet meeting scheduler, and one-tap private note saving.
- **Log**: Combines a centered voice mic button (server Whisper via `/api/voice` or automatic browser Web Speech dictation fallback) with a borderless call-note box, a demo note shortcut, and a full-width *Create update* action. Submitting opens a compact *Review update* sheet with customer matching/disambiguation, a single win-chance indicator, wrapping stage pills, INR amount, note, next task, optional meeting, a collapsed *Details* accordion, and a sticky *Cancel* / *Confirm & write* footer leading to a *Saved* confirmation sheet.
- **Pipeline**: Summarizes workspace activity (`deals · notes · min saved`) above an `All / Hot / Warm / Cold` segmented control and a clean list showing each account's company, contact, INR value, and color-coded chance pill. Tapping a deal opens a focused detail view with the shared win-chance bar and *Re-score* link, three collapsed-by-default accordions (*Activity*, *Notes*, *History*), and *Prep call* / *Log a note* footer actions.

### Design Tokens

- **Colors**: `--bg: #F6F7F5`, `--surface: #FFFFFF`, `--ink: #101613`, `--muted: #68736C`, `--line: #E6E9E4`, `--soft: #EEF1ED`, `--accent: #0E9F6E`, `--accent-soft: #E4F5EC`, `--warn: #B45309`, `--warn-soft: #FEF3E2`, `--danger: #B91C1C`, `--danger-soft: #FDECEC`
- **Radii & Elevation**: cards `20px`, inputs/buttons `12px`, pills `999px`, shadow `0 1px 2px rgba(16, 22, 19, 0.04)`
- **Typography & Layout**: system sans stack (`-apple-system, BlinkMacSystemFont, "Segoe UI", Inter, Roboto, sans-serif`), `h1` `22px/700`, `h2` `17px/600`, body `15px/1.5`, caption `12.5px`; `16px` mobile gutters, `520px` narrow / `1040px` desktop coach max-width, `44px` minimum touch targets

---

## Sales Coach

The **Coach** screen is the default landing view in GroundVoice (alongside **New note** and **Pipeline**). Use it **before or during a deal** to prepare calls, uncover discovery gaps, check live win odds, get industry proof for **Mera.work** (`mera.work`), save private notes, and schedule meetings directly into the CRM.

### How to Open

1. Start the server (`PORT=3012 uvicorn app.main:app --host 0.0.0.0 --port 3012`) and open `http://localhost:3012` — it lands directly on the **Coach** tab.
2. Search for an existing CRM customer (e.g., *Kumar*, *Acme*, *Lumina*) and click to launch a session, resume a recent session, or click **Start blank chat** to begin without pre-selecting an account.

### What Each Card Shows

- **Customer & Deal Header**: Customer name, company, industry, city, title, deal stage pill, INR amount, and active competitor.
- **What You Missed**: Highlights the single highest-value unanswered discovery question with an inline quick-answer input, plus a live 6-slot checklist (`decision_maker`, `budget`, `timeline`, `competitor`, `pain`, `next_step`) where known facts display a `✓`.
- **Can It Convert?**: Live GBDT conversion probability, Tier pill (`A` / `B` / `C`), top 3 drivers, and session score movement (`▲` / `▼`) as new answers arrive.
- **Best Time to Call**: 2–3 recommended IST call windows with concise rationales.
- **Industry Proof (Mera.work)**: 1–3 peer customers in the same industry using Mera.work with concrete stage/value/signal benefits to cite on the call.
- **Talking Points & Private Notes**: Collapsible brief with an opening line, 3–5 talking points, and an internal summary marked **Private — only visible to you**.
- **Coach Chat**: Multi-turn chat thread (coach left, rep right) with Enter-to-send and typing indicator.
- **Schedule Meeting & Save Notes**: Inline `datetime-local` scheduler (writes to `events` and `activities`) and **Save private note** button (writes to `notes` without creating a deal plan).

### Gap-Question Priority

The coach never re-asks a slot that is already filled in CRM or chat. Missing slots are asked one at a time in strict priority order:

1. `customer` identity (blank sessions only)
2. `decision_maker`
3. `budget` / `amount`
4. `timeline`
5. `competitor`
6. `pain`
7. `next_step`

### Best-Time Rules (Deterministic)

`app/coach.py:best_time(deal, customer, now)` produces 2–3 deterministic IST call windows:

- `touches >= 4` → urgent **Today / Tomorrow 10:30–12:00 IST** window before momentum cools.
- Slow reply latency (`reply_latency_hours >= 20`) → earlier morning **Tue–Thu 09:30–11:00 IST** window.
- `retail` or `trading` industry → **Tue–Fri 15:00–17:00 IST** (avoids Monday mornings and Saturday dispatches).
- Owner / senior decision-maker → **Tue–Thu 11:00–13:00 IST** mid-week late morning.
- Fallback wrap-up window → **Wed–Thu 16:00–17:30 IST**.

### Proof-Point Rule

Peer proof points are selected from other CRM customers in the **same industry** whose deals are won or in advanced stages (`won > negotiation > proposal > qualified`), falling back to all won/advanced deals when no same-industry peer exists. Each proof derives its benefit from deal stage, INR amount, touch count, and enrichment signals.

### UI

GroundVoice ships a clean, light, mobile-first single-page app built with vanilla HTML/CSS/JS and inline SVG icons — fixed bottom tabs on mobile (`< 900px`) and a slim horizontal tab bar under the header on desktop (`≥ 900px`). A compact rep chip in the top-right opens a popover to switch rep name and view the active AI and enrichment engines.

- **Coach**: Opens directly to a customer picker with live search, up to five recent accounts, a blank-chat link, and resumable sessions under *Continue*. Picking a customer opens a chat-first workspace (single column on mobile; chat left with a sticky 360px insights column on desktop) featuring a plain win-chance progress bar, a one-tap suggestion chip above the composer, four single-open insight accordions (*Deal gaps*, *Best time to call*, *What to say*, *Why this score*), a bottom-sheet meeting scheduler, and one-tap private note saving.
- **Log**: Combines a centered voice mic button (server Whisper via `/api/voice` or automatic browser Web Speech dictation fallback) with a borderless call-note box, a demo note shortcut, and a full-width *Create update* action. Submitting opens a compact *Review update* sheet with customer matching/disambiguation, a single win-chance indicator, wrapping stage pills, INR amount, note, next task, optional meeting, a collapsed *Details* accordion, and a sticky *Cancel* / *Confirm & write* footer leading to a *Saved* confirmation sheet.
- **Pipeline**: Summarizes workspace activity (`deals · notes · min saved`) above an `All / Hot / Warm / Cold` segmented control and a clean list showing each account's company, contact, INR value, and color-coded chance pill. Tapping a deal opens a focused detail view with the shared win-chance bar and *Re-score* link, three collapsed-by-default accordions (*Activity*, *Notes*, *History*), and *Prep call* / *Log a note* footer actions.

### Design Tokens

- **Colors**: `--bg: #F6F7F5`, `--surface: #FFFFFF`, `--ink: #101613`, `--muted: #68736C`, `--line: #E6E9E4`, `--soft: #EEF1ED`, `--accent: #0E9F6E`, `--accent-soft: #E4F5EC`, `--warn: #B45309`, `--warn-soft: #FEF3E2`, `--danger: #B91C1C`, `--danger-soft: #FDECEC`
- **Radii & Elevation**: cards `20px`, inputs/buttons `12px`, pills `999px`, shadow `0 1px 2px rgba(16, 22, 19, 0.04)`
- **Typography & Layout**: system sans stack (`-apple-system, BlinkMacSystemFont, "Segoe UI", Inter, Roboto, sans-serif`), `h1` `22px/700`, `h2` `17px/600`, body `15px/1.5`, caption `12.5px`; `16px` mobile gutters, `520px` narrow / `1040px` desktop coach max-width, `44px` minimum touch targets

---

## Voice conversation

The **Coach** tab supports hands-free, multi-turn voice calls powered by **Sarvam Saaras v4** (STT) and **Sarvam Bulbul v4 Flash** (TTS), keeping the existing DeepSeek / local LLM for deal coaching.

- **Crisp-reply contract**: Coach replies are prompted and post-processed (`crisp_reply`) to **1–2 short sentences (≤ 30 words, hard-capped at 220 chars)** with `max_tokens: 400` on OpenAI-compatible LLM calls and a **600-char** TTS backstop cap. Supporting brief fields are also clamped (`next_question` ≤ 120 chars, `talking_points` max 3 × 140 chars, `private_notes` ≤ 320 chars, `opening_line` ≤ 160 chars) so spoken turns stay fast and punchy.
- **Entry points**: Pick a customer (or open an existing session) in the **Coach** tab, then tap the emerald **Call** pill button (`#btn-coach-voice`) on the left of the composer — or on desktop (`≥ 900px`) fresh sessions, click **Start voice call** above the thread. Opening the call view hides the bottom tab bar and launches the full-screen call overlay (`#coach-call`, centered 440px column on a dimmed backdrop on desktop), automatically starting the hands-free voice loop.
- **Call screen & live visuals**:
  - **Top bar**: Minimize chevron (`#btn-call-minimize`) on the left, live `mm:ss` call duration timer (`#call-timer`) in the centre, and a **Notes** pill (`#btn-call-notes`) on the right.
  - **Centre stage**: Customer avatar circle, contact & company name, live status (`Connecting…`, `Listening…`, `Thinking…`, `Speaking…`, `Muted`), a **132px radial emerald orb** (pulsing rings while listening, rotating shimmer while thinking, breathing glow + audio-reactive rings while speaking, dimmed static state while muted), and a **28-bar live waveform** driven by WebAudio `AnalyserNode`.
  - **Live captions**: Centered beneath the waveform (`YOU` + last rep transcript and `MERA COACH` + last coach reply), replacing chat bubbles during the call. Rep transcripts appear immediately on response, and the previous coach caption stays visible until replaced by the next reply.
- **Call controls**:
  - **Mute** (`#btn-call-mute`): Pauses the microphone and VAD loop, switches to a slashed-mic icon with status `Muted`; tapping again unmutes and resumes listening.
  - **End call** (`#btn-call-end`): Red phone-down button that stops recording/playback/timers, aborts any in-flight turn, closes the call overlay, shows a `Call ended · mm:ss` toast, and returns to the session view.
  - **Orb tap (barge-in)**: Tap the orb while **Speaking…** to interrupt playback immediately and start listening, or tap while **Listening…** to send right away.
  - **Session notes sheet** (`#call-notes-sheet`): Opened from the top-right **Notes** pill or the bottom-right **Notes** button without leaving the call; shows the live win-chance bar, all four insight accordions (*Deal gaps*, *Best time to call*, *What to say*, *Why this score*), and working **Book meeting** and **Save note** actions.
- **Natural conversational turn-taking (no interruptions)**:
  - **Bounded turn aggregator (`TURN_FAST_FLUSH_MS` / `TURN_MERGE_MS` / `TURN_MAX_HOLD_MS`)**: Sarvam Realtime still endpoints quickly (`LIVE_STT_SILENCE_MS=450`), and `app/live_stt.py` merges consecutive `transcript.final` events with a smart flush delay: **250 ms** when the buffered text looks complete (terminal punctuation `.` `?` `!` `…` `।` or `≥ 6` words without a continuation cue), or **900 ms** when it ends on a comma/colon/conjunction/filler. Only partials that add new words beyond the pending final may defer the timer, and a hard cap (`TURN_MAX_HOLD_MS=2200`) guarantees room noise can never stall a turn forever.
  - **Ack-only while continuing**: `app/coach.py` classifies short/unfinished fragments (`_is_continuing`: `< 6` words, trailing conjunction/filler like `"and"`/`"so"`/`"also"`, or missing terminal punctuation on a non-numeric ending) as mid-briefing. Continuing turns still extract slots and re-score conversion, but skip the LLM call and return a deterministic short acknowledgement (`≤ 40` chars, `next_question: null`, `ack_only: true`, `conversation_state: "listening_for_rep"`). The frontend displays the caption briefly without playing TTS audio, hides the `Ask:` suggestion chip while mid-briefing, and keeps the live mic/WebSocket open.
  - **Suggestions only when the briefing is complete**: Once all 6 discovery slots are filled and the rep finishes speaking (`conversation_state: "brief_complete"`), `next_question` becomes `null` and the coach summarises + delivers the call-window/proof suggestion (`"Want me to log this and book the call?"`) without inventing new discovery questions.
  - **Frontend barge-in**: While the coach is speaking, `speech_start` only interrupts playback if a `partial` grows by `≥ 2` words within `700 ms` (preventing false noise barge-ins). The server turn aggregator is authoritative for `final` emission.
- **Voice tuning**:
  - **Noisy room / fan / echo stalling replies**: Raise `LIVE_STT_VAD_THRESHOLD` (e.g. `0.55` → `0.65`), raise `LIVE_STT_MIN_SPEECH_MS` (e.g. `350` → `450`), or raise `NOISE_GATE_MARGIN_DB` (`8` → `10`–`12`) / `NOISE_GATE_FLOOR_DBFS` (`-50` → `-45`) so room noise is zeroed before reaching Sarvam VAD. Lower `TURN_MAX_HOLD_MS` (default `2200`) for a tighter upper bound on turn latency.
  - **Soft voice / clipped word starts or tails**: Lower `LIVE_STT_VAD_THRESHOLD` (e.g. `0.55` → `0.45`), lower `NOISE_GATE_MARGIN_DB` (`8` → `5`–`6`), raise `NOISE_GATE_HANGOVER_MS` (`500` → `650`), or set `NOISE_GATE_ENABLED=0` to bypass the gate completely. Raise `LIVE_STT_PREFIX_PADDING_MS` (default `300`) if initial syllables clip.
  - **Faster replies vs. fewer mid-sentence splits**: Lower `TURN_FAST_FLUSH_MS` (default `250`) or `LIVE_STT_SILENCE_MS` (default `450`) to start coach replies sooner; raise `TURN_MERGE_MS` (default `900`) if slow pauses mid-sentence are split into separate turns.
- **What happens each turn (live streaming WS mode — default when `SARVAM_API_KEY` is set)**:
  1. **Connecting… → Listening…** — On call start, the browser opens 16 kHz mono mic capture (`AudioWorkletNode` with `ScriptProcessorNode` fallback), converts Float32 frames to Int16 PCM, and streams ~160 ms binary chunks over a persistent WebSocket to `WS /ws/stt`. The FastAPI bridge (`app/live_stt.py`, backed by `sarvamai` `AsyncSarvamAI`) relays audio to Sarvam Realtime STT (`saaras:v4`, `stream_type=fast`, `endpointing=vad`, `silence_duration_ms=450`) and streams `{ready, speech_start, partial, final, error}` events back.
  2. **Live partials & barge-in** — As you speak, `partial` events update the `YOU` caption in real time; `speech_start` interrupts queued coach TTS audio only once real speech progress (`≥ 2` new words within `700 ms`) is confirmed.
  3. **Thinking…** — After `TURN_MERGE_MS` of quiet, `/ws/stt` emits a single merged `final` for the rep's turn, the rep caption freezes, and the browser posts `{message}` to `POST /api/coach/{session_id}/reply` (skipping audio upload and REST STT round-trip). If the reply is `ack_only`, no TTS plays and the call stays in `Listening…`.
  4. **Speaking… (sentence-streamed TTS)** — The full coach reply appears immediately in captions, chat, and Session notes while the browser splits the reply into sentences and plays each via `GET /api/tts/stream?text=...`, preloading the next sentence while the current one plays and driving the waveform/orb from WebAudio `AnalyserNode`. `150 ms` after the final sentence ends, status returns to `Listening…` on the same persistent WebSocket.
  5. **Mute & End** — Muting stops sending PCM chunks while keeping the WebSocket and mic stream open (`Muted`); End closes the WebSocket, stops mic tracks/AudioContext/TTS, and shows `Call ended · mm:ss`.
- **Upload fallback mode**: If `SARVAM_API_KEY` is unset, `LIVE_STT_ENABLED=0`, or `/ws/stt` fails to connect or errors, the call screen shows *"Live mode unavailable — using upload mode"* and automatically falls back to the MediaRecorder + WebAudio VAD loop (`POST /api/coach/{session_id}/voice?speak=false` + sentence-streamed `GET /api/tts/stream`).
- **End-to-end live check**: With the server running and `SARVAM_API_KEY` configured, run `python scripts/live_check.py` to stream sample audio through `/ws/stt` and print `ready`, `speech_start`, `first_partial`, `audio_end`, and `final` timestamps.
- **Estimated Sarvam API costs**: STT **₹0.49/min** (`saaras:v4`) + TTS **₹2 / 1,000 chars** (`bulbul:v4-flash`).

---

## Sales Coach API Endpoints

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/coach` | List recent coach sessions (customer/company, timestamp, last message snippet) |
| `POST` | `/api/coach/start` | Start a session (`{customer_id?, rep?}`) and return full session payload |
| `GET` | `/api/coach/{session_id}` | Fetch persisted session state |
| `POST` | `/api/coach/{session_id}/reply` | Send rep message (`{message}`), extract slot updates, re-score conversion, and get coach reply |
| `POST` | `/api/coach/{session_id}/voice` | Multipart voice turn (`audio`, optional `rep`, optional `?speak=false` to skip TTS): transcribe → coach reply → optional TTS MP3 (`transcript`, `session`, `audio_b64`, `mime`) — used as upload fallback |
| `WS` | `/ws/stt` | Real-time streaming STT WebSocket: accepts binary 16 kHz mono PCM16 chunks and emits `{ready, speech_start, partial, final, error}` JSON events via Sarvam Realtime |
| `POST` | `/api/coach/{session_id}/schedule` | Book a meeting (`{start, title?, attendees?}`) into `events` & `activities` |
| `POST` | `/api/coach/{session_id}/save-note` | Persist the session's private notes into CRM `notes` |
| `POST` | `/api/tts` | Standalone text-to-speech (`{text, language?}`) returning `{audio_b64, mime}` (`501` if `SARVAM_API_KEY` is unset) |
| `GET` | `/api/tts/stream` | Streaming text-to-speech (`?text=...&lang=...`) returning chunked `audio/mpeg` (`400` if empty, `501` if `SARVAM_API_KEY` is unset) |

---

## 5-Step Demo Script

1. **Check active engine**: Open `http://localhost:3012` and verify the top-bar engine badge — it names the provider actually answering: `DeepSeek · mock-apollo` when the DeepSeek key is set, or `Local rules · mock-apollo` when no key is configured.
2. **Capture call note**: Tap **Use demo note** or tap the mic button (uses server Whisper when `STT_API_KEY` is configured, or browser Web Speech dictation into the textarea when unset):
   > *"Met Rakesh at Acme Traders. He's interested in the ₹15,000 annual plan, wants the proposal by Thursday, and his partner will join the next call. He mentioned he's also talking to Competitor X."*
   Tap **Draft CRM update**.
3. **Review Plan card**: Inspect the matched customer (**Rakesh Sharma · Acme Traders**, plus the **Rakesh Kumar · Balaji Hardware** candidate), stage transition (`qualified -> proposal`), amount (`INR 15,000`), structured note, follow-up task (`Send proposal`), scheduled meeting, `mock-apollo` enrichment profile, conversion probability + top 3 drivers, and similar won deals. Edit any field inline if needed.
4. **Generate call prep**: Expand **5. Call prep** and tap **Generate call prep** to get 3 tailored discovery questions, commercial offer positioning, likely competitor objection counter, and opening line.
5. **Confirm & inspect pipeline**: Tap **Confirm & write** to commit transactionally. Review the green **Receipt** card (`Took X s · would take ~4 min to type`), then tap **View deal** to open the updated deal in the **Pipeline** view with its new stage, logged note timeline, open task, scheduled meeting, and refreshed conversion score.

---

## CSV import/export

Workspace owners and managers can bulk-import existing leads, and any authenticated workspace member can export CRM data as Excel-friendly CSV (UTF-8 BOM + CRLF):

- **`POST /api/import/csv`** (owner/manager only; `403` for reps): accepts multipart `file` (≤ 5 MB, ≤ 5,000 rows) and optional `?dry_run=true` query flag. Supports common header aliases (`Contact Name`, `Company Name`, `Mobile`, `Email Address`, `Deal Value`, `Deal Stage`, `Headcount`, etc.), INR/shorthand amounts (`₹35,000`, `35000`, `35k`), and per-workspace duplicate detection by email, digits-only phone, or `(company, name)`. With `dry_run=true`, validates and previews without writing; otherwise creates customers (`source='csv_import'`), deals titled via the workspace product profile, and notes in a single transaction.
- **`GET /api/export/csv?entity=customers`** (any logged-in member): exports workspace-scoped rows ordered by ID for `entity` ∈ `customers`, `deals`, `notes`, `activities` as `groundvoice-{entity}-{YYYYMMDD}.csv`.

---

## Running Tests

```bash
python -m pytest -q
```
