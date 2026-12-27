# GroundVoice — Conversational Sales Coach (build brief)

Repo: `/home/sahil/voice-crm`. Branch: create `feat/sales-coach` from current `feat/groundvoice` HEAD and commit there. Never push, never merge, do not edit `docs/`.

## Goal

Today the rep types/pastes a post-call note and the app extracts a CRM plan; call prep only appears *after* a note. We now want a **conversational sales coach**: the rep talks with the AI about a customer **before / during the deal**, and the AI:

1. Knows existing customers (CRM history, deal stage, notes, industry, competitor, prior enrichment) and the **win/loss history model**.
2. Asks the **questions the rep forgot to ask** (gaps in the deal, discovery questions, decision-maker, budget, timeline, competitor, next-step) — one or two at a time, conversationally.
3. Says **whether it thinks the deal can convert** (probability + tier + top drivers, live, updated as answers come in).
4. Tells the rep **the right time to call** (best slot / window) and **what to say** — including industry proof: "clients like X in your industry use Meera and got benefit Y".
5. Produces **private sales notes** (only visible in-app) and lets the rep **schedule the meeting** from the chat.

The old "New note" post-call flow must keep working unchanged (all 9 existing tests pass).

Brand: the product in the demo is **Meera** (meera.work) — industry peers "using Meera" are prior customers in the same industry whose deals are won or advanced in the CRM/history.

## Data available (SQLite `data/app.db`, seeded by `scripts/seed.py`)

- `customers(id, name, company, domain, email, phone, city, industry, employees, revenue_inr, seniority, title, owner_rep, source)` — 26 customers across 8 industries: trading, manufacturing, retail, interior_design, logistics, it_services, food_processing, healthcare.
- `deals(id, customer_id, title, stage, amount, competitor, touches, reply_latency_hours, decision_maker, won, created_at, next_step, last_note)` — 14 open deals; `won` NULL for all.
- `notes(id, customer_id, deal_id, rep, body, transcript, created_at)`.
- `activities`, `events`, `enrichments` (mock-apollo payloads), `predictions`.
- `data/history_deals.csv` — 300 historical deals (110 won) with the 10 model features; `app/predict.py` exposes `score_features(row)` → `{probability, tier, drivers, similar}` and `build_deal_feature_row(...)`.
- `app/enrich.py` `enrich(customer)` → industry, employees, city, revenue band, tech stack, signals, summary (mock-apollo when no key).
- `app/llm.py` `call_structured(prompt, schema)` → Gemini (if `GEMINI_API_KEY`) → OpenAI-compatible fallback (if `FALLBACK_API_KEY`) → deterministic local fallback. **It must keep working with NO API keys** (tests run with keys deleted) — so add a deterministic local fallback branch for the new schema too, like `_local_extract_prep`.

## Backend design

### New module `app/coach.py`

Session state persisted in a new SQLite table (create in `app/db.py` schema, `CREATE TABLE IF NOT EXISTS coach_sessions (id TEXT PRIMARY KEY, customer_id INT, deal_id INT, rep TEXT, created_at TEXT, updated_at TEXT)` and `coach_messages (id INTEGER PK, session_id TEXT, role TEXT, content TEXT, payload TEXT, created_at TEXT)`).

- `start_session(customer_id: int | None, rep: str = "Priya") -> dict` — if `customer_id` given, load customer + open deal + last 3 notes + enrichment + prediction; if None, start a blank session (coach asks who the customer is). Returns `{session_id, customer, deal, stage, prediction, slots, next_question, messages}`.
- **Slot filling / deal context** — maintain a `slots` dict for the session: `decision_maker`, `budget`, `timeline`, `competitor`, `pain`, `next_step`, `industry`, `amount`, `stage`. Initial values come from CRM; the coach extracts updates from each rep reply (LLM structured call when key present, regex/keyword fallback otherwise).
- **Gap questions** — `next_question` picks the highest-value missing slot, in this priority: customer identity (if unknown) → decision_maker → budget/amount → timeline → competitor → pain → next_step. Question text should be specific to the customer/industry (LLM-generated when available; deterministic template fallback). Never ask about a slot already known.
- **Conversion view** — re-score with `predict.score_features(build_deal_feature_row(...))` using current slots (stage, amount, competitor, decision_maker, touches). Return `{probability, tier, drivers, movement}` where `movement` is the delta vs the previous score in the session (e.g. `+8%`).
- **Call timing** — deterministic rule-based `best_time(deal, customer, now)` → list of 2–3 recommended call windows, e.g. "Tue–Thu 11:00–13:00 IST" (owner/decision-maker = mid-week late morning; retail/trading = avoid Mon morning & Sat; slow reply latency = earlier in day; touches>=4 = urgent today/tomorrow). Include a short `why`. An LLM may rephrase, but the underlying slots must be deterministic so tests can assert.
- **Proof points** — from the same-industry customers: pick won/advanced deals in `customers.industry == session industry` (fallback: all won/advanced deals). Each proof: `{company, name, industry, stage, amount, benefit}` where `benefit` is derived deterministically from the deal (e.g. stage won → "closed", amount → "annual plan at INR X", touches → "went live in N touches") plus the enrichment signals when present. Provide 1–3.
- **Talking points / notes** — `notes` object with `talking_points` (3–5 bullets: what to say, which proof to cite, which objection to pre-empt), `private_notes` (3–5 sentence internal summary the rep can save — visible only inside the app), `opening_line`.
- `reply(session_id, message: str) -> dict` — appends the rep message, extracts slot updates, persists the coach reply, returns the updated session-state payload below.
- `schedule(session_id, start_iso: str, title: str | None, attendees: str | None) -> dict` — creates an `events` row (and an `activities` follow-up if appropriate) linked to the session's deal/customer; returns the event. Must be reachable via API and the UI.
- `save_note(session_id) -> dict` — writes the private note into `notes` (rep = session rep) without creating a deal plan; returns `{note_id}`. (A chat note is a real CRM note; keep it separate from plan confirm.)

### Structured LLM schema (add to `app/models.py`)

`CoachTurn` (pydantic): `slot_updates: dict[str, str|int|bool|None]`, `reply: str` (2–4 sentences, conversational, asks at most ONE question), `next_question: str | None`, `talking_points: list[str]`, `private_notes: str`, `opening_line: str | None`.

Prompt: include customer card, current slots, prediction, proof points, recent chat turns, rep message, and rules: never invent customer facts; ask the most important missing question; be concise; reference proof points by company name; Indian B2B context; INR.

### API (`app/main.py`)

- `GET /api/coach` → list of sessions (id, customer name/company, updated_at, last message snippet).
- `POST /api/coach/start` body `{customer_id?: int, rep?: str}` → session payload (see below).
- `POST /api/coach/{session_id}/reply` body `{message: str}` → session payload.
- `POST /api/coach/{session_id}/schedule` body `{start: str, title?: str, attendees?: str}` → `{event: {...}, session: payload}`.
- `POST /api/coach/{session_id}/save-note` → `{note_id, session: payload}`.
- `GET /api/coach/{session_id}` → session payload.

Session payload shape (client renders all of this):

```json
{
  "session_id": "cs_ab12...",
  "customer": {"id": 4, "name": "S. Kumar", "company": "Kumar & Sons", "industry": "manufacturing", "city": "Coimbatore", "title": "Owner"},
  "deal": {"id": 4, "title": "Enterprise Field Rep Rollout", "stage": "negotiation", "amount": 85000, "competitor": "Zoho CRM"},
  "slots": {"decision_maker": true, "budget": "85000", "timeline": null, "competitor": "Zoho CRM", "pain": null},
  "conversion": {"probability": 0.62, "tier": "B", "drivers": [{"label": "...", "impact": 0.12}], "movement": 0.04},
  "next_question": "Has S. Kumar confirmed who else signs off on the 85,000 rollout?",
  "best_time": [{"window": "Tue–Thu 11:00–13:00 IST", "why": "..."}],
  "proof": [{"company": "Narmada Packaging", "name": "Ananya Patel", "industry": "manufacturing", "stage": "qualified", "amount": 24000, "benefit": "..."}],
  "notes": {"talking_points": ["..."], "private_notes": "...", "opening_line": "..."},
  "messages": [{"role": "coach", "content": "..."}, {"role": "rep", "content": "..."}],
  "scheduled": {"start": "2026-12-29T11:00", "title": "Follow-up call"},
  "engine": "gemini"
}
```

`engine` is the resolved engine name (gemini/fallback/local) — show it; never claim AI when the local fallback ran (use `fallback`).

### Tests (`tests/test_coach.py`, + keep old ones)

With `GEMINI_API_KEY`/`FALLBACK_API_KEY` removed (same fixture pattern as `test_api.py`):
1. `POST /api/coach/start {customer_id: 4}` → 200, has customer Kumar & Sons, non-null `next_question`, `proof` non-empty and same industry, `best_time` non-empty, `conversion.probability` between 0 and 1.
2. `POST /api/coach/start {customer_id: 4}` then `reply "Yes, the owner signs off and budget is 90,000, we need it live by next month"` → 200, `slots.decision_maker` true or `timeline` set, `conversion` present, `messages` length grows by 2, `next_question` changes/not the same slot.
3. `schedule` → event row exists (via `GET /api/deals/{deal_id}` detail or DB), response has `event.start`.
4. `save-note` → `GET /api/deals/{deal_id}` detail's notes include the private note.
5. Unknown customer id → 404 on start. Empty reply message → 400.
6. Existing `test_api.py` and `test_predict.py` still pass unchanged.

## Frontend (`static/index.html`, `static/app.js`, `static/styles.css`)

Add a third nav button **"Coach"** (id `nav-coach`, screen `screen-coach`) as the **default landing screen**; keep "New note" and "Pipeline".

Coach screen (mobile-first 390×844, no horizontal scroll; also 1280×720):
- Header/customer picker: search box (reuse `/api/customers?q=`) showing matches; selecting one calls `/api/coach/start` and renders the session; a "Start blank chat" link too.
- Session card: customer card (name, company, industry, city), deal stage chip, amount, competitor.
- **Conversion meter**: big % + tier pill + driver list + movement arrow (▲/▼) when movement ≠ 0.
- **"What you missed"** card: the `next_question` prominently, with a quick-reply input; plus a live **slots checklist** (decision maker / budget / timeline / competitor / pain / next step) where known slots get a ✓.
- **Call timing** card: list of windows with `why`.
- **Proof points** card: company + industry + benefit chips ("clients like X using Meera — benefit").
- **Talking points / private notes** card: collapsible `<details>`; private notes labelled "Private — only visible to you".
- **Chat** thread (bubbles; coach left, rep right) + input + Send. Enter sends. Typing indicator while waiting. On error, show alert (existing `showAlert`).
- **Schedule meeting** inline form: date/time (`datetime-local`), title default "Follow-up call", button → `/api/coach/{id}/schedule`, then show the booked event.
- **Save private note** button → `/api/coach/{id}/save-note` with a small success toast.
- Engine badge must reflect health engines as before.

Keep it clean and consistent with existing CSS variables/classes (`.card`, `.btn`, `.chip-btn`, `.small-badge`, `.tier-pill`, `.prob-bar-*`). No CDNs, no build step.

## README

Add a "Sales Coach" section: how to open, what each card shows, the gap-question priority, best-time rules, proof-point rule, API endpoints.

## Acceptance

- `.venv/bin/python -m pytest -q` all green (old 9 + new ≥6).
- Server runs with NO API keys (local fallback engine) and coach works end-to-end: start → reply → schedule → save-note.
- No horizontal scroll at 390px; no console errors on the Coach screen.
