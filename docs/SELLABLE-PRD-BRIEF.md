# Brief: Requirements doc — turning GroundVoice into a sellable SaaS

You are working in `/home/sahil/voice-crm` on branch `feat/sellable`.

## Your task

Write **one document**: `docs/SELLABLE-PRD.md` — a product requirements doc for turning the
existing GroundVoice hackathon build into a **sellable multi-tenant SaaS product**.

Do not change any application code in this task. Only add the document. Read the codebase as
needed so every requirement is grounded in what actually exists today (routes, tables, prompts,
tabs, deployment).

## Product today (read README.md and the code for detail)

GroundVoice is a voice-first CRM copilot. A B2B field-sales rep speaks (or types) 30–60 seconds
after a customer meeting. The app:

- transcribes (Sarvam Saaras via REST or live WebSocket `/ws/stt`),
- runs a "coach" conversational agent (`/api/coach/start`, `/api/coach/{id}/reply`,
  `/api/coach/{id}/reply/stream`, `/api/coach/{id}/voice`, `/api/coach/{id}/schedule`,
  `/api/coach/{id}/save-note`, `/api/coach/{id}/sync-crm`) that fills 11 discovery slots
  (customer, decision maker, budget, amount, employees, timeline, competitor, pain, next step…),
- creates a draft plan (`/api/plans/{id}/confirm`) for customer/deal/note/task/meeting,
- scores win probability with a GradientBoosting model (`app/predict.py`, `app/model.joblib`),
- enriches accounts via Apollo (`app/enrich.py`, mock fallback),
- writes to its own small CRM ("MeraCRM") idempotently via `synced_state` (`app/crm.py`),
- speaks back with Sarvam Bulbul TTS (sentence-streamed, `/api/tts/stream`).

Stack: FastAPI + SQLite (WAL) + vanilla-JS SPA (`static/app.js`, `static/index.html`,
`static/styles.css`), Docker on a VPS behind Caddy, ~106 pytest tests in `tests/`.

**Today it is a demo, not a product:**

- single implicit workspace; no users, no auth, no sessions, no roles;
- one seeded dataset (customers, deals, notes, "sample CRM") baked into the DB;
- product knowledge is hard-coded for **Mera.work** (employee monitoring) inside `app/llm.py`
  prompts (e.g. line ~92 and the proof/messaging strings), `app/prep.py`, and the UI copy;
- no billing, no plan limits, no usage metering, no landing/marketing page, no signup;
- no data import/export, no outbound integrations (webhook / CSV / CRM sync);
- ops = manual tar + scp + `docker compose up --build`.

## Direction (already decided — do not re-litigate)

- **SaaS for any B2B field-sales team.** Mera.work stays as the *built-in default/vertical
  template*, and every workspace gets a **product profile** (product name, category, one-liner,
  pricing/appointment model, key value props, objections, competitors, industry proof points,
  discovery questions, greeting) so the coach, prep, scoring and UI speak about *their* product.
- India-first pricing in INR, self-serve signup, 14-day trial, then paid per-seat plans.
  Card/net-banking via a payment gateway (compare Razorpay vs Stripe India; pick one primary).
- Solo-founder operability: one FastAPI app + one Postgres (or a justified SQLite decision),
  Docker on the existing VPS, minimal new infrastructure.

## What the doc must contain

Use numbered requirements (`REQ-<AREA>-<n>`, e.g. `REQ-AUTH-3`) with priority **P0 / P1 / P2**
and phase mapping, so it can be executed as milestone tickets. Cover at minimum:

1. **Vision & positioning** — one-liner, ICP, buyer vs user, jobs-to-be-done, differentiation;
   what "sellable" means in one testable sentence (a stranger signs up, sets up, gets value and
   pays without our help).
2. **Personas & roles** — owner/admin, manager, rep; permission matrix per action.
3. **Product profile / vertical templates** — data model for a workspace's product profile,
   the Mera.work preset shipped as default, how prompts/coach/prep/proof read from it instead of
   hard-coded constants (name the exact files/functions that need to change), profile editor UI.
4. **Multi-tenancy & data model** — `workspaces`, `users`, `memberships`, invites, sessions,
   per-workspace scoping of customers/deals/notes/plans/coach_sessions/model, migration from the
   current single DB, Postgres vs SQLite recommendation with reasoning.
5. **Auth & security** — signup/login (magic link vs password; pick), password hashing, session
   cookies, CSRF, rate limiting, password reset, invite flow, role checks, audit log, data
   retention/export/delete (DPDP Act 2023 + GDPR basics), PII in transcripts, encryption at rest.
6. **Onboarding** — first-run wizard (workspace → product profile → import leads via CSV →
   sample data toggle → first capture), empty states, activation checklist.
7. **Billing & packaging** — plan table with INR prices and included quotas (captures/month
   per seat, seats, retention); trial rules; gateway choice + webhooks + GST fields + dunning;
   seat metering; what is paywalled; unit economics with real cost drivers (LLM tokens, Sarvam
   STT per minute, TTS per character) and the margin at each tier; annual vs monthly; free tier?
8. **Usage metering & limits** — what to meter (captures, live voice minutes, TTS chars, LLM
   tokens), where enforced, soft/hard caps, operator admin view of usage.
9. **CRM surface & integrations** — native CRM polish, CSV import/export, webhook out,
   e-mail/calendar, external CRM sync (HubSpot/Zoho/Pipedrive) shaping for P2; API keys.
10. **Marketing site** — landing + pricing + demo/how-it-works + signup, what a visitor must
    see to buy; relationship between marketing page and app routes.
11. **Admin/back-office (operator)** — workspaces list, usage, plan status, support actions.
12. **Reliability & release** — migrations, backups, monitoring/alerting, staging, CI, deploy.
13. **Metrics** — activation funnel, trial→paid, retention, per-workspace cost, NPS-ish.
14. **Phase plan** — Phase 1 (sellable MVP), Phase 2, Phase 3 with concrete deliverables,
    acceptance criteria per phase, and an explicit **out of scope** list.
15. **Risks & open questions** — max 8, each with a recommended default.

## Quality bar

- Concrete: cite actual files/routes/tables; propose actual table definitions (columns, keys)
  and API paths; give real funnel steps; real prices and quotas (₹, seats, %, margin).
- Honest about tradeoffs (e.g. Postgres migration cost vs SQLite lock contention; Razorpay vs
  Stripe for Indian SMBs; magic links vs passwords).
- Practical for ONE developer + AI agent: no "hire a sales team" items; each phase must be
  shippable in days, not months.
- 400–700 lines of markdown. No fluff, no marketing adjectives, no repetition.
- Use tables where they compress (plans, permissions, phases).
- Do **not** invent features that contradict the existing design (voice-first, confirmation
  before CRM write, idempotent sync).

## Done means

- `docs/SELLABLE-PRD.md` exists, is complete per the list above, and is self-consistent.
- No other files changed.
- Commit on `feat/sellable` with message `docs: sellable SaaS requirements (PRD)`.
- Print a 10-line summary of the phase plan and the top 5 open questions at the end.
