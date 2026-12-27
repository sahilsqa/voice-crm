# GroundVoice

Voice-first CRM copilot for B2B ground sales reps (**meera.work × Odoo** demo).  
A field rep talks for 30–60 seconds (or types a quick note) after a customer meeting; GroundVoice matches the customer, drafts a structured CRM update (deal stage, INR amount, summary note, follow-up task, calendar meeting), enriches the account, scores conversion likelihood with a Gradient Boosted Decision Tree model, and prepares a next-call brief. **Nothing is written to the CRM until the rep taps Confirm & write.**

---

## Stack

- **Backend**: Python 3.12+, FastAPI, Uvicorn, SQLite (`data/app.db`, WAL mode)
- **AI Layer**:
  - LLM (provider-agnostic): any OpenAI-compatible `/chat/completions` endpoint via `FALLBACK_BASE_URL` / `FALLBACK_MODEL` / `FALLBACK_API_KEY` — **DeepSeek is the default** (`https://api.deepseek.com` / `deepseek-chat`), also works with OpenAI, Groq, OpenRouter, Together, Ollama. With no keys at all it falls back to a deterministic offline rule engine (`local`).
  - Speech-to-text: OpenAI-compatible `/audio/transcriptions` via `STT_API_KEY` / `STT_BASE_URL` / `STT_MODEL` (Groq Whisper default or OpenAI Whisper). When `STT_API_KEY` is unset, the mic button automatically uses browser Web Speech dictation into the note box (Chrome/Edge).
  - Enrichment: Apollo.io (`APOLLO_API_KEY`) with 30-day SQLite cache, automatically falling back to `mock-apollo` seeded Indian B2B profiles
- **ML Conversion Scoring**: `scikit-learn` `GradientBoostingClassifier` trained on `data/history_deals.csv` → `app/model.joblib` (committed and regenerated during `docker build` via `scripts/train.py`, with heuristic fallback if absent)
- **Frontend**: Mobile-first (`390×844` and `1280×720`) vanilla HTML/CSS/JS SPA served at `/` (zero build step, zero external CDNs)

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
| `STT_API_KEY` | *(unset)* | Enables server `/api/voice` audio transcription via Groq Whisper or OpenAI Whisper (when unset, the mic uses browser Web Speech dictation) |
| `STT_BASE_URL` | `https://api.groq.com/openai/v1` | Base URL for OpenAI-compatible `/audio/transcriptions` |
| `STT_MODEL` | `whisper-large-v3-turbo` | Whisper model name for `/api/voice` |
| `FALLBACK_API_KEY` | *(unset)* | Key for the OpenAI-compatible LLM (DeepSeek default; also OpenAI/Groq/OpenRouter/Together/Ollama) — falls back to local rules when unset or unreachable |
| `FALLBACK_BASE_URL` | `https://api.deepseek.com` | Base URL for `/chat/completions` |
| `FALLBACK_MODEL` | `deepseek-chat` | Model name for the OpenAI-compatible LLM |
| `APOLLO_API_KEY` | *(unset)* | Enables live Apollo.io enrichment (uses `mock-apollo` when unset) |
| `DB_PATH` | `data/app.db` | SQLite database file path |
| `MODEL_PATH` | `app/model.joblib` | Trained `joblib` model bundle path |

---

## Sales Coach

The **Coach** screen is the default landing view in GroundVoice (alongside **New note** and **Pipeline**). Use it **before or during a deal** to prepare calls, uncover discovery gaps, check live win odds, get industry proof for **Meera** (`meera.work`), save private notes, and schedule meetings directly into the CRM.

### How to Open

1. Start the server (`PORT=3012 uvicorn app.main:app --host 0.0.0.0 --port 3012`) and open `http://localhost:3012` — it lands directly on the **Coach** tab.
2. Search for an existing CRM customer (e.g., *Kumar*, *Acme*, *Lumina*) and click to launch a session, resume a recent session, or click **Start blank chat** to begin without pre-selecting an account.

### What Each Card Shows

- **Customer & Deal Header**: Customer name, company, industry, city, title, deal stage pill, INR amount, and active competitor.
- **What You Missed**: Highlights the single highest-value unanswered discovery question with an inline quick-answer input, plus a live 6-slot checklist (`decision_maker`, `budget`, `timeline`, `competitor`, `pain`, `next_step`) where known facts display a `✓`.
- **Can It Convert?**: Live GBDT conversion probability, Tier pill (`A` / `B` / `C`), top 3 drivers, and session score movement (`▲` / `▼`) as new answers arrive.
- **Best Time to Call**: 2–3 recommended IST call windows with concise rationales.
- **Industry Proof (Meera)**: 1–3 peer customers in the same industry using Meera with concrete stage/value/signal benefits to cite on the call.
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

### Sales Coach API Endpoints

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/coach` | List recent coach sessions (customer/company, timestamp, last message snippet) |
| `POST` | `/api/coach/start` | Start a session (`{customer_id?, rep?}`) and return full session payload |
| `GET` | `/api/coach/{session_id}` | Fetch persisted session state |
| `POST` | `/api/coach/{session_id}/reply` | Send rep message (`{message}`), extract slot updates, re-score conversion, and get coach reply |
| `POST` | `/api/coach/{session_id}/schedule` | Book a meeting (`{start, title?, attendees?}`) into `events` & `activities` |
| `POST` | `/api/coach/{session_id}/save-note` | Persist the session's private notes into CRM `notes` |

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

## Running Tests

```bash
python -m pytest -q
```
