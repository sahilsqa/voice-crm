# GroundVoice — build brief

**Voice-first CRM copilot for ground staff (meera.work × Odoo demo).** A field rep talks for 30–60 s after a customer call; the app identifies the customer, drafts a structured CRM write (deal stage, amount, note, task, meeting), enriches the customer, predicts conversion likelihood, and prepares the rep for the next call. Nothing is written until the rep taps **Confirm**.

Repo: `/home/sahil/voice-crm` (git-initialised; this brief is committed on `master`).
Work on branch `feat/groundvoice`. Commit there. Never push, never merge, never edit `docs/`.

---

## 1. Stack & constraints

- **Python 3.12+, FastAPI + uvicorn**, SQLite (`data/app.db`), **vanilla JS/HTML/CSS** frontend (no build step, no CDN), pytest.
- **Gemini is the primary AI layer** (`google-genai`). Keys come from env — never hardcode, never commit:
  - `GEMINI_API_KEY` → model `GEMINI_MODEL` (default `gemini-2.5-flash`)
  - **Fallback LLM** (used automatically when `GEMINI_API_KEY` is missing or a Gemini call fails): `FALLBACK_API_KEY` + `FALLBACK_BASE_URL` (default `https://api.deepseek.com`) + `FALLBACK_MODEL` (default `deepseek-chat`) via OpenAI-compatible `/chat/completions`.
  - `APOLLO_API_KEY` → Apollo.io enrichment; when missing use the **mock Apollo** adapter (seeded profiles) — same output shape, field `provider: "apollo" | "mock-apollo"`.
  - Everything reads env via `app/config.py`. Provide `.env.example` (no real keys). Never print key values in logs.
- Server must honour `PORT` (default 3012). Serve the SPA at `/`.
- Mobile-first (390×844, no horizontal scroll) and usable at 1280×720.
- No fake "AI" claims in UI: show which engine answered (`Gemini` / `fallback` / `mock-apollo`) in a small badge.

## 2. Files

```
requirements.txt              fastapi uvicorn[standard] httpx pytest python-multipart google-genai scikit-learn numpy joblib python-dotenv
app/__init__.py
app/config.py                 env + engine detection (gemini? fallback? apollo?)
app/db.py                     sqlite connection, schema create, helpers
app/models.py                 pydantic schemas (Plan, CustomerMatch, Prediction, PrepBrief…)
app/llm.py                    call_structured(prompt, schema) → dict  (gemini → fallback chain)
app/stt.py                    transcribe(audio_bytes, mime) → text  (gemini audio → 501 if no key)
app/enrich.py                 enrich(customer) → profile  (apollo → mock-apollo → website scrape optional)
app/planner.py                build_plan(transcript, rep) → plan dict (LLM extraction + customer match)
app/predict.py                load model, score(deal_id → features) → {probability, tier, drivers, similar}
app/prep.py                   call_prep(deal_id) → brief (LLM)
app/crm.py                    apply_plan(plan) → receipt (writes deals/notes/activities/events) ; list_deals()
app/main.py                   FastAPI app + routes + static files
scripts/seed.py               seeds sqlite from data/seed_customers.json + data/history_deals.csv
scripts/train.py              trains model from history_deals.csv → app/model.joblib
scripts/make_data.py          deterministic generator for both data files (so the dataset is reproducible)
data/seed_customers.json      ≥25 customers (Indian B2B names, some ambiguous name collisions on purpose)
data/history_deals.csv        ~300 historical deals (won/lost) with the feature columns below
tests/test_api.py             end-to-end: note → plan → confirm → CRM state; prediction; prep
tests/test_predict.py         model loads, probabilities 0..1, drivers ordered
Dockerfile, docker-compose.yml
static/index.html, static/app.js, static/styles.css
README.md                     how to run, env vars, demo script (5 steps)
```

## 3. SQLite schema (create on startup if missing)

```
customers(id INTEGER PK, name TEXT, company TEXT, domain TEXT, email TEXT, phone TEXT, city TEXT,
          industry TEXT, employees INTEGER, revenue_inr INTEGER, seniority TEXT, title TEXT,
          owner_rep TEXT, source TEXT, created_at TEXT)
deals(id INTEGER PK, customer_id INT, title TEXT, stage TEXT, amount INTEGER, currency TEXT DEFAULT 'INR',
      competitor TEXT, source TEXT, touches INTEGER DEFAULT 1, reply_latency_hours REAL,
      decision_maker INT DEFAULT 0, won INT NULL, closed_at TEXT NULL, created_at TEXT,
      next_step TEXT, last_note TEXT)
notes(id INTEGER PK, customer_id INT, deal_id INT, rep TEXT, body TEXT, transcript TEXT, created_at TEXT)
activities(id INTEGER PK, deal_id INT, customer_id INT, title TEXT, due_date TEXT, status TEXT DEFAULT 'open', created_at TEXT)
events(id INTEGER PK, deal_id INT, title TEXT, start_at TEXT, end_at TEXT, attendees TEXT, created_at TEXT)
enrichments(id INTEGER PK, customer_id INT, provider TEXT, payload TEXT, fetched_at TEXT)
plans(id TEXT PK, rep TEXT, transcript TEXT, payload TEXT, status TEXT DEFAULT 'pending', created_at TEXT, confirmed_at TEXT)
predictions(id INTEGER PK, deal_id INT, probability REAL, tier TEXT, drivers TEXT, similar TEXT, engine TEXT, created_at TEXT)
```

Stages (ordered): `new, contacted, qualified, proposal, negotiation, won, lost`.

## 4. LLM extraction contract (`app/planner.py`)

Input: a free-text transcript from the rep (Indian-English, possibly Hinglish). Output — strict JSON:

```json
{
  "customer": {"name": "Rakesh Sharma", "company": "Acme Traders", "phone": null, "email": null},
  "deal": {"stage": "proposal", "amount": 15000, "product": "Annual plan", "competitor": "Competitor X"},
  "note": "1–3 sentence summary of what was discussed, third person, past tense.",
  "tasks": [{"title": "Send proposal", "due": "2026-12-26"}],
  "meeting": {"title": "Follow-up call", "start": "2026-12-26T11:00", "attendees": ["Rakesh", "his partner"]},
  "signals": {"decision_maker": true, "budget_discussed": true, "competitor_mentioned": true, "timeline": "this week"},
  "confidence": 0.82,
  "needs_clarification": []
}
```

- Resolve relative dates ("Thursday", "tomorrow") against **today's date passed in the prompt**. Output ISO dates.
- `stage` must be one of the stage list; omit a field (null) rather than inventing a number/customer that isn't in the transcript.
- **Customer matching** happens server-side after extraction: fuzzy match on name/company/phone/email against `customers` (normalise case, strip punctuation; token overlap ≥ 0.6). Response:
  - 1 match → `match: {customer_id, name, company, confidence}` and the plan is prefilled.
  - >1 match → `candidates: [...]` and `needs_customer_choice: true` (the UI shows a picker; confirm requires `customer_id`).
  - 0 matches → `new_customer: true` (confirm creates the customer).
- `needs_clarification` (LLM list) is surfaced as a small warning strip in the card, not a blocker.

## 5. Enrichment (`app/enrich.py`)

`enrich(customer)` → 
```json
{"provider":"apollo|mock-apollo","company":{"name":"","domain":"","industry":"","employees":45,"employees_band":"11-50",
 "revenue_band":"₹1-5 Cr","city":"","founded":null,"tech":["Shopify"]},
 "contact":{"name":"","title":"Owner","seniority":"owner","linkedin":null,"email":null},
 "signals":["hiring: 3 sales roles","recent news"] , "summary":"2-3 sentence company + contact summary",
 "source_badges":["apollo: organization","crm: 2 past notes"]}
```
- Apollo path: `POST https://api.apollo.io/v1/people/match` (name + organization/domain) and/or `GET https://api.apollo.io/v1/organizations/enrich?domain=`, header `x-api-key`. Map to the shape above; cache in `enrichments` table for 30 days (skip network if fresh).
- Mock path: look up the seeded company profile from `data/seed_customers.json` (`profile` object per customer) — deterministic; mark provider `mock-apollo`.
- Never fail the request if enrichment fails: return `{provider:"none", error:"…"}` and the UI shows "not enriched".
- `summary` can be LLM-generated (1 call) or template from the fields.

## 6. Prediction (`app/predict.py` + `scripts/train.py`)

- Train on `data/history_deals.csv` (columns: `employees, industry_code, seniority_code, amount, stage_at_capture, competitor, touches, reply_latency_hours, decision_maker, source_code, won`).
- Model: `sklearn.ensemble.GradientBoostingClassifier` (or `HistGradientBoostingClassifier`) with `random_state=42`; fit a small `Pipeline` with ordinal encoding (use simple numeric codes assigned in `scripts/make_data.py` and stored in `app/model.joblib` as a dict with `model`, `features`, `encoders`, `metrics`). Print accuracy + ROC-AUC in `train.py`.
- `score(deal_id)` → `{probability: 0.68, tier: "B", drivers:[{"label":"Small company (≤50 staff)","impact":0.12}, …3], similar:[{deal_id,title,company,amount,won,similarity}…3], engine:"gbdt"}`
  - Drivers: permutation importance on the single row (or a simple one-feature-at-a-time delta) — top 3 by absolute effect, label each in plain English.
  - Similar deals: nearest 3 **won** deals by normalised feature distance.
  - Tier: A ≥ 0.65, B 0.35–0.65, C < 0.35.
- **No model yet** fallback: heuristic probability from stage/amount/competitor/touches and `engine:"heuristic"` — so the app runs before `train.py`.
- Endpoint `POST /api/deals/{id}/predict` re-scores using the latest note signals (decision_maker etc.), stores in `predictions`.

## 7. Confirm → CRM write (`app/crm.py`)

`apply_plan(plan_id, customer_id?)` transactionally:
1. customer: update existing (fill blanks) or insert new.
2. deal: if `deal_id` on plan → update stage/amount/product/competitor/next_step/last_note + `touches += 1`; else insert (stage, amount…, `touches = 1`).
3. note: insert a `notes` row (body = plan.note, transcript).
4. tasks: one `activities` row each (open, due_date).
5. meeting: `events` row (title, start_at, end_at = start + 30 min, attendees joined).
6. mark plan `confirmed`; return receipt `{ok:true, customer_id, deal_id, stage_before, stage_after, note_id, activity_ids:[…], event_id, written:[…]}`.
- Idempotent: confirming an already-confirmed plan returns the same receipt (`already:true`).
- `POST /api/plans/{id}/cancel` → status `cancelled` (nothing written).

## 8. HTTP API

| method | path | purpose |
|---|---|---|
| GET | `/` | SPA |
| GET | `/api/health` | `{ok, engines:{llm:"gemini"|"fallback", stt:"gemini"|"none", enrich:"apollo"|"mock-apollo"}, model_loaded}` |
| GET | `/api/customers?q=` | search (name/company/phone), max 10 |
| POST | `/api/voice` | multipart `audio` (webm/wav) + `rep` → `{transcript, plan}` (501 if no STT engine) |
| POST | `/api/note` | JSON `{transcript, rep}` → `{transcript, plan}` |
| POST | `/api/plans/{id}/confirm` | JSON `{customer_id?}` → receipt |
| POST | `/api/plans/{id}/cancel` | → `{ok}` |
| GET | `/api/deals?stage=` | list with `probability`, `tier`, `customer`, `amount` |
| GET | `/api/deals/{id}` | deal + notes + activities + events + prediction |
| POST | `/api/deals/{id}/predict` | re-score |
| POST | `/api/deals/{id}/prep` | → prep brief `{questions:[3], offer, likely_objection, opening_line, checklist:[…]}` (LLM, cached in plan-like table or column) |
| GET | `/api/stats` | `{notes_created, deals_touched, minutes_saved}` (minutes_saved = notes_created × 4.0) |

`plan` object returned by `/api/note` & `/api/voice`:
```
{id, transcript, engine:"gemini"|"fallback", customer:{match|null, candidates:[…], new_customer:bool},
 deal:{stage, amount, product, competitor}, note, tasks:[…], meeting|null, signals:{…},
 confidence, needs_clarification:[…],
 enrichment:{…}|null, prediction:{probability,tier,drivers,similar,engine}|null, status:"pending"}
```
Enrichment + prediction are computed server-side during plan creation (so the card shows them before confirm).

## 9. UI (single page, vanilla JS)

**Top bar**: "GroundVoice" wordmark + tiny badge `Gemini` / `DeepSeek fallback`; nav: **New note** · **Pipeline**.

**New note screen**
- One big round mic button (tap = start, tap = stop). While recording show a timer + pulsing ring.
- Under it: "or type the note" textarea (always available) + a "Use demo note" button that fills a canned transcript.
- Submit → spinner "Understanding…" → **Plan card**.

**Plan card** (mobile-first, sections collapsible on small screens):
1. **Customer** — matched name/company (or a picker with candidates, or "new customer"), small "change" link that opens a search box (`/api/customers?q=`).
2. **What I'll write** — stage (chips with the stage list, current highlighted), amount, product, competitor, note text, tasks list, meeting row. Editable inline (at least: stage chips, amount, note textarea, task due date).
3. **Who they are** — enrichment summary, company facts (industry, employees band, city, revenue band), contact title/seniority, source badges (`apollo: organization`, `crm: 2 past notes`).
4. **Will it convert** — big % + tier badge (A/B/C) + horizontal bar, 3 driver rows with +/- impact, "similar won deals" (3 rows).
5. **Call prep** — collapsed: "Generate call prep" button → 3 questions, offer, likely objection, opening line; loading state.
- Footer: **Confirm & write** (primary) · **Cancel** (secondary) · shows confirmation summary "writes 1 deal · 1 note · 1 task · 1 meeting".
- After confirm: green **Receipt** card listing exactly what was written (`Deal #12 → proposal`, `Note added`, `Task: Send proposal (due 26 Dec)`, `Meeting: Follow-up call 26 Dec 11:00`), a "View deal" link, a "New note" button, and "Took X s · would take ~4 min to type".

**Pipeline screen** — list of deals: company, stage chip, amount, probability bar + tier; filter chips (all / A / B / C); tap → deal detail (same info + prediction + prep + notes timeline).

**Design**: dark slate background (#0f172a-ish), one accent (amber #f59e0b or emerald #10b981), white cards, rounded 14px, system font stack, generous spacing, no emojis in UI copy, no external fonts/images. Cards readable at 390 px. Buttons min 44px tap targets.

## 10. Data generation (`scripts/make_data.py`)

Deterministic (`random.seed(7)`):
- **25 customers**: Indian B2B names like *Rakesh Sharma (Acme Traders, Delhi, trading, 12 staff)*, *Meera Iyer (Lumina Interiors, Bengaluru, interior design, 40 staff)*, *S. Kumar (Kumar & Sons, Coimbatore, manufacturing, 120 staff)* … include **two customers sharing a first name** ("Rakesh Sharma / Acme Traders" and "Rakesh Kumar / Balaji Hardware") so the picker path can be demoed. Each customer has a `profile` block (industry, employees, revenue_inr, city, founded, tech, contact_title, seniority, description) for mock Apollo.
- **history_deals.csv**: 300 rows for training — features as above (`won` 0/1, ~30% win rate). Make it *learnable*: win rate higher for smaller companies, owner/decision-maker contacts, lower reply latency, fewer touches (1–3), no competitor, higher stage; add noise.
- 10–15 of those deals also seeded live in `deals` with `won = NULL` (the pipeline the demo works on), one of them with stage `proposal` and amount 15000 for the demo note.

`scripts/seed.py` runs `make_data.py` if files missing, then loads customers + live deals into sqlite (idempotent: `DELETE` then insert, or upsert by id).
`scripts/train.py` trains and writes `app/model.joblib`.

## 11. Demo script (README)

1. Open the app → engine badge visible.
2. Tap **Use demo note** (or talk): *"Met Rakesh at Acme Traders. He's interested in the ₹15,000 annual plan, wants the proposal by Thursday, and his partner will join the next call. He mentioned he's also talking to Competitor X."*
3. Plan card shows: matched customer (plus the Rakesh Kumar candidate), stage `proposal → negotiation`, amount ₹15,000, note, task "Send proposal – Thu", meeting, enrichment, 68% conversion, drivers, similar deals.
4. **Generate call prep** → 3 questions, offer, objection.
5. **Confirm & write** → receipt → View deal (pipeline shows the updated deal with the new probability).

## 12. Verification (must pass before you report)

1. `python -m pytest -q` — all tests pass, including `tests/test_api.py` covering: `/api/health`, `/api/note` (fallback LLM path, or mock if no key at all — tests must monkeypatch/stub the LLM so they don't need network), plan shape, confirm receipt, deal stage updated, note/activity/event rows exist, second confirm returns `already`, `/api/deals` includes probability, `/api/deals/{id}/prep` returns a brief.
2. `python scripts/train.py` runs and prints accuracy/AUC (≥0.7 on the synthetic set expected; if lower, tune data via make_data seed, not by faking metrics).
3. Start server `PORT=4600 uvicorn app.main:app` then: `curl -s localhost:4600/api/health` → ok; `curl -s -X POST localhost:4600/api/note -H 'content-type: application/json' -d '{"transcript":"…demo note…","rep":"Priya"}'` returns a plan; confirm with that plan id → receipt; `curl -s localhost:4600/api/deals` shows it.
4. Headless browser at 390×844 and 1280×720: home renders with no console errors and no horizontal scroll; run the demo-note path through the UI (click "Use demo note" → plan card → confirm → receipt) and save screenshots to `docs/screenshots/` (ignored by git).
5. `docker build -t groundvoice .` succeeds.
6. Stop any server you started. Leave `data/app.db` seeded and trained (`app/model.joblib` committed or generated by train step at build time — document in README).

## 13. Working rules

- Branch `feat/groundvoice`; conventional commits; **no push, no merge, no edits under `docs/`**.
- No invented API data: mock Apollo must be clearly labelled `mock-apollo` in responses.
- If Gemini env is missing at runtime, the app must still work via fallback and say so in `/api/health`.
- Keep it tight: no auth, no multi-tenant, no telephony.
