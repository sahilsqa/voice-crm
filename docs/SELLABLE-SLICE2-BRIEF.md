# Build brief — Slice 2: Accounts, sign-in and roles

You are working in `/home/sahil/voice-crm` on branch `feat/auth` (branched from `feat/sellable`,
which already contains the Product Profile slice). Read `docs/SELLABLE-PRD.md` §2 and §5 first.

Goal of this slice: **make GroundVoice a real account-based product** — sign up, sign in, sign
out, session cookies, workspace membership, three roles (owner / manager / rep), team invites,
and a login screen. Everything after this slice assumes a logged-in user.

Out of scope for this slice (do not build): data scoping by workspace (slice 3), Postgres,
billing, password-by-email reset (no mail provider yet), CSRF tokens, rate limiting, invites
email delivery (the invite link is shown in the UI to copy).

## 1. Schema — `app/db.py` (`SCHEMA_SQL`, `init_db`)

```sql
CREATE TABLE IF NOT EXISTS workspaces (
    id TEXT PRIMARY KEY,                    -- 'ws_' + 8 hex
    name TEXT NOT NULL,
    slug TEXT NOT NULL UNIQUE,
    plan_tier TEXT NOT NULL DEFAULT 'trial',
    seat_limit INTEGER NOT NULL DEFAULT 3,
    trial_ends_at TEXT,
    created_at TEXT
);
CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,                    -- 'usr_' + 8 hex
    email TEXT NOT NULL UNIQUE,             -- stored lower-cased
    name TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    created_at TEXT,
    last_login_at TEXT
);
CREATE TABLE IF NOT EXISTS memberships (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('owner','manager','rep')),
    status TEXT NOT NULL DEFAULT 'active',
    created_at TEXT,
    UNIQUE (workspace_id, user_id)
);
CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,                    -- sha256 hex of the cookie token
    user_id TEXT NOT NULL,
    workspace_id TEXT NOT NULL,
    created_at TEXT,
    expires_at TEXT,
    revoked_at TEXT,
    ip TEXT,
    user_agent TEXT
);
CREATE TABLE IF NOT EXISTS invites (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    email TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('owner','manager','rep')),
    token_hash TEXT NOT NULL UNIQUE,
    invited_by TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    accepted_at TEXT,
    created_at TEXT
);
```

No workspace_id columns on the existing domain tables yet (slice 3). `init_db` stays
idempotent; existing databases must not break.

## 2. `app/auth.py` — passwords, sessions, current user, roles

- Passwords: `hashlib.scrypt` (n=2**14, r=8, p=1, dklen=32, random 16-byte salt) stored as
  `scrypt$n$r$p$<salt hex>$<hash hex>`; `verify_password(password, stored)` compares with
  `hmac.compare_digest`. No new third-party dependencies.
- Session token: `secrets.token_urlsafe(32)`; stored hashed (sha256) as `sessions.id`; TTL 30
  days. `create_session(...) -> (token, session)`, `get_session_user(token) -> dict | None`
  (returns user + workspace + membership + role, rejects expired/revoked), `revoke_session(token)`.
- Cookie: name `gv_session`; `httponly=True`, `samesite="lax"`, `path="/"`,
  `secure=os.environ.get("COOKIE_SECURE", "0") == "1"`, `max_age=30*24*3600`.
- **Enforcement**: a Starlette HTTP middleware (or a FastAPI global dependency — your call, but
  it must cover every `/api/*` route) that:
  - allows through without a session: `GET /api/health`, `POST /api/auth/signup`,
    `POST /api/auth/login`, `POST /api/auth/logout`, `POST /api/invites/{token}/accept`,
    and all non-`/api` paths (`/`, `/login`, `/signup`, static files);
  - for every other `/api/*` request: no valid `gv_session` cookie → `401 {"detail": "Not authenticated"}`;
    otherwise puts `request.state.user` / `request.state.workspace` / `request.state.role` on
    the request;
  - never answers 401 for `OPTIONS`.
- WebSocket `/ws/stt` (in `app/live_stt.py` registration or wherever it's defined): read the
  `gv_session` cookie from the handshake headers, close with code `4401` when invalid.
- Role helpers: `require_role(role, *allowed) -> None` raising `HTTPException(403, "Forbidden")`.
  Rules: `owner` — everything incl. workspace settings + inviting managers; `manager` — can
  invite `rep` only, can edit the product profile, can view members; `rep` — read-only on the
  profile (editing → 403), cannot invite, cannot change members.
- `app/auth.py` also exposes a tiny helper `current_user_from_request(request)` used by
  endpoints that need the user object.

## 3. Auth & workspace API — `app/main.py` (new routes; Pydantic models in `app/models.py`)

| Route | Body | Behaviour |
|---|---|---|
| `POST /api/auth/signup` | `{email, password, name, workspace_name}` | validate email format, password ≥ 8 chars, name/workspace 1–80 chars; existing email → `409 {"detail": "An account with this email already exists"}`; creates workspace (`plan_tier="trial"`, `seat_limit=3`, `trial_ends_at=now+14d`), user, membership(`owner`), session; sets cookie; returns `201 {"user": {...}, "workspace": {...}, "role": "owner"}`. |
| `POST /api/auth/login` | `{email, password}` | wrong email/password → `401 {"detail": "Email or password is incorrect"}` (same message for both); success updates `last_login_at`, creates session, sets cookie, returns `200 {"user": ..., "workspace": ..., "role": ...}`. |
| `POST /api/auth/logout` | — | revokes current session, clears cookie (`max_age=0`), returns `{"ok": true}`. Even without a valid session → 200. |
| `GET /api/me` | — | `{"user": {id, name, email}, "workspace": {id, name, slug, plan_tier, seat_limit, trial_ends_at}, "role": "...", "profile": {"product_name": ..., "crm_label": ...}}` for the session user. |
| `GET /api/workspace/members` | — | all memberships of the current workspace: `{id, user_id, name, email, role, status, created_at}`; any member can read. |
| `POST /api/workspace/invites` | `{email, role}` | owner: role ∈ owner/manager/rep; manager: role must be `rep` (else 403); rep → 403. Duplicate pending invite for same email → 409. Rejects when active members + pending invites ≥ `seat_limit` → 402 with a clear message. Creates invite (7-day expiry), returns `{"invite": {id, email, role, expires_at, link: "/invite/<raw token>"}, "token": "<raw token>"}` (raw token only returned once). |
| `GET /api/workspace/invites` | — | pending (unaccepted, unexpired) invites: owner/manager only, else 403. |
| `POST /api/invites/{token}/accept` | `{name, password}` | public. Unknown/expired/used token → `404`/`410`/`409` respectively with clear detail. Existing user email → attach membership to that user (verify password if the user already has an account, else 401); new email → create user, membership with the invite role, mark accepted, create session + cookie. Enforce seat limit again. |
| `PATCH /api/workspace/members/{user_id}` | `{role?, status?}` | owner only (else 403). `role` ∈ owner/manager/rep, `status` ∈ active/deactivated. Refuse demoting/deactivating the last active owner → 400. Deactivating a member revokes their sessions. |
| `DELETE /api/workspace/invites/{id}` | — | owner/manager revoke a pending invite. |

Also: `PUT /api/profile` (existing endpoint) must become owner/manager only — a `rep` gets 403.
Making an owner/manager edit is allowed; `GET /api/profile` stays readable by any logged-in user.

## 4. Login / signup UI

- New `static/login.html` — a single self-contained page (link the existing `/static/styles.css`
  or inline a small clean card style; it must look at home next to the app: light, calm, mobile
  first). Two tabs: **Sign in** (email, password) and **Create account** (name, work email,
  password, company name). Calls `/api/auth/login` / `/api/auth/signup` with `fetch`, shows
  inline error text on failure, on success `location.replace("/")`.
- Routes: `GET /login` and `GET /signup` both serve `static/login.html`
  (`/signup` opens with the Create account tab preselected — a tiny query/hash flag is fine).
  `GET /` keeps serving `static/index.html`.
- SPA (`static/app.js`, `static/index.html`):
  - on boot, call `GET /api/me`; on `401` → `window.location.replace("/login")`; on success
    store it on `state` (user, workspace, role, profile labels);
  - header: show the signed-in user's name/initials (replace the placeholder "Priya" / "P"
    initials with the real user at boot);
  - the "Rep name" input in the rep popover becomes read-only and shows the account name;
  - add a **Sign out** button in that popover → `POST /api/auth/logout` → redirect to `/login`.

## 5. Tests

**Existing 113 tests must keep passing.** They call the API without cookies, so add a small
helper and call it from every HTTP fixture:

- new `tests/auth_support.py`:
  ```python
  def authenticate(tc) -> dict:
      """Sign up a default owner and leave the session cookie on the TestClient."""
      r = tc.post("/api/auth/signup", json={"email": "owner@test.local", "password": "test-password-123",
                                            "name": "Priya Nair", "workspace_name": "Test Workspace"})
      assert r.status_code == 201, r.text
      return r.json()
  ```
- in each test file that builds a `TestClient` (`tests/test_api.py`, `test_coach.py`,
  `test_crisp_replies.py`, `test_home_crm.py`, `test_live_stt.py`, `test_natural_turn.py`,
  `test_noise_gate.py`, `test_smart_coach.py`, `test_transcript_clean.py`, `test_tts_speech.py`
  (if HTTP), `test_voice_conversation.py`, `test_voice_speed.py`, `test_product_profile.py`,
  `test_predict.py` if HTTP): call `authenticate(tc)` right after creating the `TestClient`,
  inside the `with` block, before `yield`. If websocket tests in `test_live_stt.py` lose the
  cookie, pass it explicitly (`headers={"cookie": f"gv_session={tc.cookies.get('gv_session')}"}`
  or the TestClient cookie arg) — do not weaken the server-side WS check.
- new `tests/test_auth.py` covering: signup (201, cookie set, `/api/me` shows owner + workspace +
  profile labels), duplicate email 409, bad email/short password 400, login success/failure,
  logout invalidates the session (old cookie → 401), unauthenticated `/api/deals` → 401 while
  `/api/health` stays 200, invite → accept flow (new user joins as rep; `/api/me` role rep),
  role enforcement (rep cannot `PUT /api/profile` → 403, rep cannot invite → 403, manager can
  invite rep but not owner → 403), seat limit 402, invite expiry/used token, deactivating a
  member revokes their session, last-owner guard.

## Gate before you finish

- `.venv/bin/python -m pytest -q` → everything green (113 existing + new auth tests).
- `node --check static/app.js`.
- No new pip dependencies.
- Commit on `feat/auth`: `feat(auth): accounts, sign-in, sessions, roles and invites`.
  Do not push, do not merge.
- End with a 6-line summary: files changed, test counts, exact behaviour of the auth middleware
  for public vs protected routes, and what the next slice should do (workspace data scoping).
