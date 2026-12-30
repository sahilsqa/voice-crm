# Build brief — Slice 3: Workspace data isolation (multi-tenancy)

You are working in `/home/sahil/voice-crm` on branch `feat/scope` (branched from `feat/auth`).
Read `docs/SELLABLE-PRD.md` §4 (`REQ-DATA-2`) first.

Goal: **every row a workspace owns is private to that workspace.** Two accounts signed up on
the same server must never see or touch each other's customers, deals, notes, activities,
events, enrichments, plans, predictions, prep briefs, coach sessions/messages or product
profile. Another workspace's IDs must behave as if they don't exist (404).

This slice is backend only — no UI changes, no Postgres, no billing, and **no change to the
`rep` request-parameter semantics** (tests pass `rep: "Priya"` explicitly; keep honouring it).
Only default `rep` to the authenticated user's name when the client omits it.

## 1. Schema — `app/db.py`

Add `workspace_id TEXT` (nullable) to all 11 domain tables via `_ensure_column`
(`customers, deals, notes, activities, events, enrichments, plans, predictions, prep_briefs,
coach_sessions, coach_messages`) and add an index on `(workspace_id)` for each.

`product_profiles` becomes **per workspace**: drop the `id INTEGER PRIMARY KEY CHECK (id = 1)`
single-row shape and give it `workspace_id TEXT NOT NULL UNIQUE` (rebuild the table in
`init_db` when the old shape is detected: create the new table, copy an existing row into the
first existing workspace if there is one, otherwise drop it — `get_profile(workspace_id)`
falls back to defaults anyway).

Every `INSERT` in the domain tables must now write `workspace_id`.

## 2. How the workspace reaches the DB layer

- HTTP routes: `ws_id = request.state.workspace["id"]` (set by `AuthMiddleware` in `app/auth.py`)
  and pass `workspace_id=ws_id` down.
- Module functions gain an optional `workspace_id: str | None = None` parameter (default None =
  no filter, for direct unit-test calls only). HTTP routes must always pass it — never `None`.
- `app/profile.py`: `get_profile(workspace_id)`, `save_profile(updates, workspace_id)`,
  `apply_template(slug, workspace_id)`, `get_profile_meta(workspace_id)` — the 4 profile routes
  in `app/main.py` pass `request.state.workspace["id"]`.
- Where `llm.py` / `coach.py` / `prep.py` currently call `get_profile()` with no argument, pass
  the workspace through the same call chain so each workspace's prompts use **its own** profile.

## 3. Files that need scoping work

`app/crm.py`, `app/coach.py`, `app/planner.py`, `app/prep.py`, `app/enrich.py`,
`app/predict.py`, `app/profile.py`, `app/main.py` — every SELECT / UPDATE / DELETE / INSERT on
the 11 domain tables: add `workspace_id = ?` to the WHERE, and `workspace_id` to the column
list on INSERT. Watch for:

- `coach_messages` has no workspace column of its own in queries — join/verify through
  `coach_sessions.workspace_id`; `get_session(session_id, workspace_id)` must raise
  `LookupError` for a session in another workspace.
- lookups by primary key used by routes (`/api/deals/{id}`, `/api/plans/{id}/confirm`,
  `/api/coach/{id}/...`, `/api/plans/{id}/prep`, `/api/coach/{id}/schedule`, `/save-note`,
  `/sync-crm`) must 404 when the row belongs to another workspace.
- aggregate/dashboard helpers (`get_dashboard`, `get_stats`, `get_crm_overview`, `predict.*`
  similar-deals queries) filter by workspace too.

### Claiming legacy rows on first signup (keeps existing tests + the live demo DB working)

`auth.signup_owner` (in `app/auth.py`): after creating the workspace, if **this is the first
workspace** (workspaces count == 1), adopt orphan rows: for the 11 domain tables
`UPDATE <table> SET workspace_id = ? WHERE workspace_id IS NULL`. New signups after that never
adopt anything. This is what makes the existing seeded test data and the live demo data belong
to the first account — and what keeps the 122 existing tests passing with their current
`seed_db` + `authenticate(tc)` flow.

## 4. New tests — `tests/test_isolation.py`

Using the same fixtures style as `tests/test_auth.py` / `test_api.py`:

1. **Separate workspaces:** user A signs up (first workspace — claims seeded rows), creates a
   customer/deal via the normal APIs (e.g. `POST /api/note` or `/api/coach/start` → confirm).
   Then user B signs up (fresh TestClient / second workspace). B sees none of A's rows in
   `GET /api/deals`, `/api/customers`, `/api/crm/overview`, `/api/dashboard`, `/api/stats`,
   `/api/coach`.
2. **Cross-tenant IDs 404:** B requesting A's `GET /api/deals/{id}`, `POST /api/deals/{id}/predict`,
   `POST /api/deals/{id}/prep`, `GET /api/coach/{session_id}`, `POST /api/coach/{sid}/reply`,
   `POST /api/plans/{plan_id}/confirm`, `POST /api/coach/{sid}/sync-crm` → 404 (never 200, never 500).
3. **Profiles are per workspace:** A sets a non-Mera profile; B's `/api/profile` still returns
   the default Mera.work; B applying a template doesn't change A's.
4. **Own data still works:** A still sees its own rows; counts are correct.
5. Unit level: `coach.get_session(a_session, workspace_id=b_ws)` raises `LookupError`.

## 5. Gate before you finish

- `.venv/bin/python -m pytest -q` → all existing 122 tests (they must pass **unmodified**) plus
  the new isolation tests green.
- `node --check static/app.js` (untouched).
- No new pip dependencies.
- Commit on `feat/scope`: `feat(scope): isolate CRM, coach and profile data per workspace`.
  Do not push, do not merge.
- End with a 6-line summary: tables/columns added, how the workspace is threaded through,
  any behaviour change visible to a single workspace, test counts, and what remains for the
  next slice (onboarding + profile editor UI).
