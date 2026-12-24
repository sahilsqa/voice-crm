# GroundVoice

Voice-first CRM copilot for B2B ground sales reps (**meera.work × Odoo** demo).  
A field rep talks for 30–60 seconds (or types a quick note) after a customer meeting; GroundVoice matches the customer, drafts a structured CRM update (deal stage, INR amount, summary note, follow-up task, calendar meeting), enriches the account, scores conversion likelihood with a Gradient Boosted Decision Tree model, and prepares a next-call brief. **Nothing is written to the CRM until the rep taps Confirm & write.**

---

## Stack

- **Backend**: Python 3.12+, FastAPI, Uvicorn, SQLite (`data/app.db`, WAL mode)
- **AI Layer**:
  - Primary LLM + Audio STT: Google Gemini (`google-genai`, default `gemini-2.5-flash`)
  - Automatic Fallback LLM: OpenAI-compatible `/chat/completions` (`FALLBACK_BASE_URL`, default `https://api.deepseek.com` / `deepseek-chat`), plus an offline deterministic extractor when no API keys are configured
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
| `GEMINI_API_KEY` | *(unset)* | Enables Gemini structured extraction, call prep, and `/api/voice` audio STT |
| `GEMINI_MODEL` | `gemini-2.5-flash` | Gemini model name |
| `FALLBACK_API_KEY` | *(unset)* | Enables OpenAI-compatible fallback LLM when Gemini is unset or fails |
| `FALLBACK_BASE_URL` | `https://api.deepseek.com` | Base URL for fallback `/chat/completions` |
| `FALLBACK_MODEL` | `deepseek-chat` | Model name for fallback LLM |
| `APOLLO_API_KEY` | *(unset)* | Enables live Apollo.io enrichment (uses `mock-apollo` when unset) |
| `DB_PATH` | `data/app.db` | SQLite database file path |
| `MODEL_PATH` | `app/model.joblib` | Trained `joblib` model bundle path |

---

## 5-Step Demo Script

1. **Check active engine**: Open `http://localhost:3012` and verify the top-bar engine badge (`Gemini` or `DeepSeek fallback · mock-apollo`).
2. **Capture call note**: Tap **Use demo note** (or record via the mic button):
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
