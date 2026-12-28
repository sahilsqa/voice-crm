# Brief: make the coach conversation smarter and sync every captured detail to CRM

Repo `/home/sahil/voice-crm`, branch **`feat/smart-coach`** from `master` (HEAD `2d17f5c`).
Commit there; never merge/push; do not edit `docs/`, `pitch/`, `.env`.

## What the user says after a real call

1. "It's asking repeated questions which are already answered earlier in the conversation."
2. "It's saying 'noted' every time and repeating the same thing."
3. "Make it more human."
4. "Need to add all details to CRM."

## Evidence: a real live session transcript (VPS DB, session cs_b3e2100737)

```
coach | Got it — which customer or company are you preparing to call?
rep   | Hey, so I met Manu ji yesterday.
coach | Noted — you met Manu ji yesterday. Which company is he from, and what's his role?
rep   | Manuj.
coach | Noted — Manuj ji. Which company is he from, and what's his role?
rep   | He is from Metalab Solutions and he is the CEO.
coach | Noted — Manuj ji, CEO at Metalab Solutions. What's the main pain he mentioned on the call?
rep   | He wanted to monitor his employees.
coach | Noted — Manuj ji at Metalab Solutions wants to monitor employees. What's the team size and his timeline?
rep   | But he don't want to tell them that they are being monitored.
coach | Noted — covert monitoring, so he wants it discreet. What team size and timeline is he working with?
rep   | He has 150 employees and he is planning to go live next month.
coach | Noted — 150 employees, going live next month. Who's the decision maker on this, and what's the budget range?
rep   | He is the decision maker and he has a budget of 200 INR per employee.
coach | Noted — decision maker confirmed, budget INR 200 per employee. What's the total monthly amount he's expecting to spend?
rep   | About 35000.
coach | Noted — about INR 35,000 monthly, which matches 150 employees at INR 200 each. What industry is this company in?
rep   | They are in IT.
coach | Noted — IT company, 150 employees, going live next month. What's the main pain driving this purchase?   <-- pain ALREADY answered twice
rep   | So they want to basically monitor the productivity or the work their employees are doing.
coach | Noted — productivity monitoring is the core pain. What's the next step you agreed with him?
rep   | So we are going to get on a call this Friday, 11 a.m.
coach | Noted — Friday 11 a.m. call locked in. Who's the decision maker you'll be speaking with?                    <-- decision maker ALREADY answered
rep   | And we'll discuss the commercial agreement.
coach | Noted — commercials will be discussed on Friday's call. Who's the decision maker you'll be speaking with?   <-- again
rep   | Manuj only.
coach | Noted — Manuj is the decision maker for Friday's call. Which company are you calling?                        <-- customer got LOST
```

So four distinct defects, fix all of them:

### D1. The session loses / never gets its CRM account
Blank session: "Hey, so I met Manu ji yesterday." (no company) → later "He is from Metalab Solutions and he is the CEO." —
no customer is matched or created, so at the end the session has `customer_id = NULL`, the coach falls back to asking
"Which company are you calling?", and `sync_to_crm` raises "Mention a client or company first" → **nothing reaches CRM**.

- Add `_extract_company_from_message(msg)` in `app/coach.py`: match `(he|she|they) (is|are|'s|works|work) (from|at|with|for) <Company>`,
  `(his|her|their) company is <Company>`, `company (is|=|:) <Company>`, `from <Company>`; accept multi-word names with
  capitalised tokens or business suffixes (Solutions, Labs, Technologies, Systems, Industries, Traders, Pvt, Ltd, Inc, Corp, LLP, Tech).
  Trim trailing punctuation/verbs ("is a private limited", "and he is the CEO" must not leak into the name).
- In `reply()` when `cust is None`: after the existing planner match, try `_extract_company_from_message(clean_msg)`; if a company is
  found: (a) fuzzy-match an existing customer by normalised company tokens (lowercase, strip punctuation; "metalab solutions" ≈
  "meta labs solutions"); link that customer if found; (b) otherwise create the prospect (reuse `_try_create_prospect_from_message`
  machinery, taking the person name from any earlier rep message in the session — e.g. "met Manu ji" → "Manu ji" — and
  defaulting to "<Company> Contact"); link session `customer_id` and create/open a deal; (c) fill the new customer's `title`,
  `industry`, `employees` from slots already captured.
- Also make the person-name extraction work for "I met Manu ji" / "spoke to Manuj" (lowercase, with ji suffix) so the prospect
  is named "Manu ji"/"Manuj" rather than a generic contact.

### D2. Slot extraction misses clear answers → the same question is asked again
In `app/llm.py::_extract_coach_slot_updates()` (deterministic) add / widen:

- `decision_maker`: predicate forms — `(he|she|they)('s| is| are) (the )?(decision[ -]?maker|owner|founder|director|ceo|cto|md|managing director|partner|boss|proprietor)`
  → True; `(he|she|they) (takes?|makes?) the decision` → True; `decision maker (is|:) <Name>` → True.
  Also **context-aware answer**: add an optional `last_asked_slot: str | None = None` parameter to
  `_extract_coach_slot_updates`. When `last_asked_slot == "decision_maker"` and the message is an answer
  ("yes", "yes he is", "he is", "he's the one", "only him", "<Name> only", "manuj only", "he will decide") → True;
  "no", "not him", "need to check with X" → False. In `reply()` pass the slot the previous coach question was about
  (see D3 — persist it in the turn meta as `next_slot`).
- new slots in `SLOT_KEYS`: `role` (text, e.g. "CEO", "Director", captured from the same predicates, never asked) and
  `employees` (int, from `\b(\d{1,5})\s+(employees|staff|people|team members|users|seats)\b`, `team (of|size) (\d+)`,
  `\b(\d{1,5})\s*-\s*(strong|person) team`). Add `_init_slots` defaults (None; from customer `employees` if present → but
  **only** use it to avoid asking, keep the slot value numeric).
- `pain`: also capture monitoring / tracking pain vocabulary when no explicit "pain/problem" keyword is present:
  `monitor(ing)?\s+(the\s+)?(employees|staff|team|work|productivity|attendance)`, `track(ing)?\s+(attendance|productivity|work|employees|field\s+staff)`,
  `wants?\s+to\s+(monitor|track|see)`, `(attendance|timesheets?|productivity|screen|idle\s+time)`, `(hide|covert|discreet|secret|don.?t\s+want\s+them\s+to\s+know)`.
  The stored pain must be the rep's own words (trim to 140 chars).
- `industry`: deterministic map for common phrases — `(we|they|he|she)('re| are| is)? in (IT|software|retail|manufacturing|healthcare|logistics|education|finance|real estate|textiles|pharma)`,
  `IT (company|firm|services)`, `software (company|firm)`. Normalise to a short label ("IT", "manufacturing", ...).
- `budget` vs `amount`: if the amount phrase is a **rate** — contains `per employee|per seat|per user|per month|/month|a month|monthly|each` —
  do NOT set `amount` (total). Store `budget` as the rep's phrase (e.g. "INR 200 per employee") and leave `amount` unset so
  the next question can be "What's the total monthly amount?" (as the transcript did). A plain total ("about 35000", "35,000 a year",
  "budget 1.5 lakh") still sets `amount`.

Existing tests that pin old behaviour (e.g. `test_natural_turn.py`, `test_crisp_replies.py`, `test_coach.py`) must keep passing;
only change an assertion if the brief's rule explicitly supersedes it (the per-employee rule and employee slot are new).

### D3. Stop asking questions that were already asked / answered
- Persist the question history per session: add columns to `coach_sessions` via an idempotent migration in `app/db.py`
  (a small `_ensure_column(conn, table, name, ddl)` helper using `PRAGMA table_info`, called from `init_db`):
  - `asked_slots TEXT` — JSON `{"<slot>": <times_asked>, ...}`
  - `last_asked_slot TEXT`
  - `synced_state TEXT` — JSON `{"note_id":..., "activity_id":..., "deal_id":..., "slots": {...}}` (for D5)
- `_pick_next_question(slots, customer, deal, asked_slots=None)` skips a slot whose ask count is already **>= 2** while it
  stays unfilled (move on to the next missing slot instead of repeating verbatim). Keep the same priority order.
- Every coach turn stores `next_slot` (the slot key the question is about, or null) in the coach message payload
  (`turn_meta["next_slot"]`) and bumps `asked_slots[next_slot]`; `last_asked_slot` is set when the question is emitted.
- After the LLM returns `next_question`: if its normalised text (lowercase, strip punctuation/whitespace) matches ANY earlier
  coach question in this session, replace it with the deterministic suggested question (if that one is new) — otherwise null.
- `_build_session_payload` must keep exposing `next_question` as today (frontend depends on it).

### D4. Sound like a human, not a template
- LLM prompt (`_build_coach_prompt`): add the last two coach messages under `PREVIOUS_COACH_REPLIES` and `ASKED_QUESTIONS`
  (list of questions already asked this session) and `NEXT_SLOT`. New rules:
  - Sound like a sharp colleague on a call, not a form. Never start with "Noted", "Got it", "Okay" or "Thanks" — and never
    use the word "noted" at all.
  - React to the specific fact the rep just gave (a name, a number, a date, a concern) in your own words — do not
    copy the rep's sentence back. Vary your openers and sentence shapes between turns.
  - Never ask a question that appears in ASKED_QUESTIONS, and never ask about a slot already filled in CURRENT_SLOTS_JSON.
  - Keep the reply to 1-2 short sentences (<= 30 words) and end with the next question when `NEXT_SLOT` is not null
    (use the suggested question as the starting point but you may phrase it naturally); do not end with a question when
    `NEXT_SLOT` is null.
- Local fallback (`app/llm.py` rule engine): replace every "Noted — …" template with varied, non-repetitive phrasing
  (e.g. "So Manuj is the CEO at Metalab — that helps.", "Right, 150 staff going live next month.", "Good — that's the
  decision maker sorted."). Rotate the acknowledgement by a stable hash of the rep message so two consecutive turns
  never produce the same opening. Update any test that asserts the old fallback wording.
- `_build_continuing_ack(...)` (ack-only turns): stop using "Got it — noted." — pick from at least 5 natural short acks
  ("Okay.", "Right, go on.", "Understood.", "Makes sense — continue.", "Got you.") — still <= 6 words, no "noted",
  varied by a stable hash of the slot updates / message.
- In `reply()` add a small post-check: if the reply text starts with "Noted" or equals the previous coach reply
  (case-insensitive, whitespace-normalised), replace the opener with a varied natural ack rather than shipping it.

### D5. Sync everything to CRM, automatically
- `sync_to_crm(session_id)` must write **all** captured detail, not just a subset:
  - customers row: `title` ← slot `role` (or existing if empty), `industry` ← slot `industry` (normalise to the
    lower-case industry label if the industry column expects it — check existing seed values), `employees` ← slot
    `employees`. Only overwrite when the slot has a better value than the current/default one (e.g. default "trading"
    for auto-created prospects should be replaced).
  - deal: stage, amount (only when `amount` set; never store a per-employee rate as the deal amount), competitor,
    decision_maker, next_step, touches, last_note.
  - note body: a full structured summary — Decision maker (name/role), Employees, Budget, Timeline, Competitor, Pain,
    Next step, plus private notes (`notes.private_notes`) when present — not only the subset it writes today. The note
    `transcript` stays the rep utterances joined by " | ".
  - activity for `next_step` (existing logic), prediction re-score (existing).
- **Auto-sync** from `reply()`: after a turn, if the session has a customer AND (`conversation_state == "brief_complete"`
  OR the captured slots differ from `synced_state["slots"]`) → call `sync_to_crm` automatically, put the result in the
  returned payload under `synced` (same shape as the manual path: `{ok, written, deal_id, note_id, activity_id}`), and
  store `synced_state`. When re-syncing after more info arrives, **update the existing note row** (stored `note_id`)
  rather than inserting a duplicate, and reuse the existing open activity if the next_step is unchanged.
- The explicit `POST /api/coach/{session_id}/sync-crm` route and the "sync this to CRM" voice intent keep working and
  return the same shape; repeated calls must not duplicate the note/activity (idempotent via `synced_state`).
- The frontend already reacts to `updated.synced.ok` (toast "Synced to MeraCRM" + refresh); no frontend change needed
  unless the payload shape differs.

## Tests (pytest, no network — the existing `client` fixture removes FALLBACK_API_KEY so the local engine runs)

Add `tests/test_smart_coach.py` covering, at minimum:
1. Blank session script (the transcript above, abbreviated): after "I met Manu ji yesterday" + "He is from Metalab
   Solutions and he is the CEO." the session payload has `customer` != None, company mentions "Metalab", `customer.title`
   / slot role is CEO; later "Which company are you calling?" is never asked.
2. "He is the decision maker." → slot `decision_maker` is True and no later `next_question` asks about the decision maker.
3. "He wanted to monitor his employees." → `pain` slot is filled; the coach does not ask the pain question again.
4. "Manuj only." right after a decision-maker question → `decision_maker` True.
5. "He has 150 employees and he is planning to go live next month." → `employees` 150, `timeline` captured.
6. "200 INR per employee" sets `budget` text and leaves `amount` unset; "About 35000." then sets `amount` 35000.
7. No coach message in a multi-turn script starts with "Noted" and no two consecutive coach replies are identical.
8. `asked_slots` is persisted (reload session; same question never asked 3rd time; a 2-ask slot is skipped).
9. Sync: after the scripted conversation `POST /api/coach/{sid}/sync-crm` → deal amount 35000, decision_maker 1,
   next_step mentions "Friday"; customer title CEO, industry IT, employees 150; note body contains the pain, timeline,
   employees, budget, next step and private notes; activity created; calling sync again does not add a second note.
10. Auto-sync: when the brief becomes complete the reply payload contains `synced.ok == True` without the rep asking,
    and a later reply with no new slots does not create another note.

All existing tests (62) must stay green: `.venv/bin/python -m pytest -q`. Also `node --check static/app.js`.

## Report

Files changed, the exact new columns/prompt rules, test tail, commit hash on `feat/smart-coach`, anything not verified.
