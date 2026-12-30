# Build brief — Slice 4: Google Calendar integration

You are working in `/tmp/gv-gcal` (git worktree) on branch `feat/gcal`. The repo is GroundVoice
(FastAPI + SQLite + vanilla-JS SPA). Read `README.md` and the relevant files before editing.

Goal: a signed-in rep connects their Google account once and every meeting the app creates is
pushed to their **Google Calendar** automatically. Without a connection (or without OAuth
credentials on the server) the same meeting can still be downloaded as an `.ics` file.

**Scope: backend only — do NOT edit anything under `static/`** (another agent is working on the
UI; a later merge wires the buttons). No Postgres, no billing.

## Contract the UI will be written against (keep exactly)

| Method | Path | Response |
|---|---|---|
| GET | `/api/integrations/google/status` | `{"configured": bool, "connected": bool, "email": str\|null, "connected_at": str\|null}` |
| GET | `/api/integrations/google/connect` | `{"auth_url": "https://accounts.google.com/..."}`; `503 {"detail": "Google Calendar is not configured on this server"}` when env is missing |
| GET | `/api/integrations/google/callback?code&state` | public route (no session) → `302` to `/?calendar=connected` on success, `/?calendar=error&reason=...` on failure |
| POST | `/api/integrations/google/disconnect` | `{"ok": true}` |
| POST | `/api/integrations/google/sync` | `{"synced": int, "failed": int}` — pushes the current user's upcoming events that have no `google_event_id` |
| GET | `/api/events/{event_id}/ics` | `text/calendar; charset=utf-8`, `Content-Disposition: attachment; filename="meeting-{id}.ics"`; `404` unknown id |

## 1. Config — `app/config.py`

```python
get_google_client_id()   -> str   # env GOOGLE_OAUTH_CLIENT_ID
get_google_client_secret() -> str # env GOOGLE_OAUTH_CLIENT_SECRET
get_public_base_url()    -> str   # env PUBLIC_BASE_URL, default "http://localhost:3012"
get_google_redirect_uri() -> str  # f"{base.rstrip('/')}/api/integrations/google/callback"
is_google_calendar_configured() -> bool  # id + secret both set
```

Add the env vars to `.env.example` with a comment (client id/secret from Google Cloud Console →
APIs & Services → Credentials → OAuth client ID (Web), authorised redirect URI = the value of
`get_google_redirect_uri()`).

## 2. Schema — `app/db.py` (`SCHEMA_SQL`, `_ensure_column` calls)

```sql
CREATE TABLE IF NOT EXISTS google_calendar_accounts (
    id TEXT PRIMARY KEY,               -- 'gca_' + hex
    user_id TEXT NOT NULL UNIQUE,
    workspace_id TEXT NOT NULL,
    google_email TEXT,
    access_token TEXT,                 -- Fernet-encrypted
    refresh_token TEXT,                -- Fernet-encrypted
    token_expires_at TEXT,
    calendar_id TEXT NOT NULL DEFAULT 'primary',
    created_at TEXT,
    updated_at TEXT,
    revoked_at TEXT
);
CREATE TABLE IF NOT EXISTS google_oauth_states (
    nonce TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    workspace_id TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    used_at TEXT,
    created_at TEXT
);
```

`events` table: add columns via `_ensure_column`: `google_event_id TEXT`,
`google_html_link TEXT`, `google_synced_at TEXT`, `google_sync_error TEXT`.

## 3. New module `app/gcal.py`

- Google endpoints: auth `https://accounts.google.com/o/oauth2/v2/auth`, token
  `https://oauth2.googleapis.com/token`, revoke `https://oauth2.googleapis.com/revoke`,
  userinfo `https://www.googleapis.com/oauth2/v3/userinfo`, events
  `https://www.googleapis.com/calendar/v3/calendars/{calendarId}/events`.
  Scope: `https://www.googleapis.com/auth/calendar.events openid email`.
  `access_type=offline`, `prompt=consent`, `include_granted_scopes=true`.
- **State**: random `secrets.token_urlsafe(24)` nonce stored in `google_oauth_states` with
  10-minute expiry (single use: mark `used_at`). Callback rejects unknown/expired/used → error.
- **Token encryption**: Fernet (`cryptography`, already installed — add `cryptography>=41` to
  `requirements.txt`). Key: derive from env `APP_ENCRYPTION_KEY` via
  `base64.urlsafe_b64encode(sha256(secret).digest())`; if env unset, create/load
  `data/.gcal.key` (32 random bytes base64, chmod 600). Tokens are never stored or logged in
  clear.
- **Token refresh**: before a Google API call, if `token_expires_at` is within 60 s, POST the
  refresh token to the token endpoint, save the new access token + expiry. If Google answers
  `invalid_grant` → mark the account revoked and raise `GCalError`.
- **HTTP**: use `httpx` (already a dependency) with short timeouts (10 s). All network calls go
  through small helpers (`_http_post(url, data=..., timeout=10)`, `_http_get(url, headers=...)`)
  so tests can monkeypatch them.
- `build_auth_url(user_id, workspace_id) -> str`
- `handle_callback(code, state) -> dict` — validates state, exchanges code (form-encoded:
  `code, client_id, client_secret, redirect_uri, grant_type=authorization_code`), fetches
  userinfo for `google_email`, upserts `google_calendar_accounts` (user_id unique), returns
  `{"email": ..., "connected": True}`; raises `GCalError(status, detail)`.
- `get_status(user_id) -> dict` (contract above; `configured=False` when env missing).
- `disconnect(user_id) -> None` — best-effort revoke at Google, then delete the row.
- `create_event(user_id, *, title, description, start_at, end_at, location=None, attendees=None)
  -> dict | None` — returns `{"event_id": ..., "html_link": ...}` or `None` when the user has no
  connected account. Times: the app stores `start_at`/`end_at` as ISO-8601 local IST strings
  (`YYYY-MM-DDTHH:MM` or with seconds); send Google `{"dateTime": "...", "timeZone":
  "Asia/Kolkata"}` (append `:00` when seconds are missing).
- `push_meeting(user_id, event_row, *, description="") -> dict | None` — wrapper that **never
  raises**: calls `create_event`, writes `events.google_event_id / google_html_link /
  google_synced_at` or `events.google_sync_error` on failure, returns the event dict or None.
- `build_ics(*, summary, description, start_at, end_at, location=None, uid=None) -> str` —
  RFC 5545 (`BEGIN:VCALENDAR` / `VERSION:2.0` / `PRODID:-//GroundVoice//EN`, `BEGIN:VEVENT`,
  `UID`, `DTSTAMP`, `DTSTART`, `DTEND` in UTC `YYYYMMDDTHHMMSSZ` — treat naive inputs as
  Asia/Kolkata (+05:30), `SUMMARY`, optional `DESCRIPTION`/`LOCATION`, text escaping of
  `\\ ; , \n`, CRLF line endings, fold lines > 75 octets).

## 4. Routes — `app/main.py`

- Add the 6 routes from the contract above. `status`, `connect`, `disconnect`, `sync` require a
  logged-in user (`request.state.user`); `callback` is public; `ics` requires a logged-in user.
- `app/auth.py` middleware: exempt `GET /api/integrations/google/callback` from the auth check
  (add it to the public-route logic next to the other public routes).
- **Auto-sync hook** — every place a meeting/event row is created:
  - `POST /api/meetings` (`create_meeting`);
  - `POST /api/coach/{session_id}/schedule` (the coach scheduling a meeting);
  after the `events` row is saved, call `gcal.push_meeting(user_id, event_row)` when a user is
  available (use `request.state.user["id"]`; if those handlers don't take `request` yet, add
  it). Wrap in try/except so a Google failure can never fail the request; the row keeps its
  `google_sync_error`.
- `POST /api/integrations/google/sync`: select this user's events (`events` rows — if the table
  has no user column, use all events whose `google_event_id IS NULL` and `start_at` in the
  future, limit 25), push them, update the rows, return counts.
- Extend the response of the meetings/events endpoints with `google_html_link` where rows are
  returned (e.g. `GET /api/dashboard`, `GET /api/crm/overview` activities/meetings lists) if
  cheap.

## 5. Tests — `tests/test_gcal.py`

Sign up with `authenticate(tc)` from `tests/auth_support.py`. **Never hit the network** —
monkeypatch `app.gcal` HTTP helpers. Cover:

1. `GET /api/integrations/google/status` → `configured: false, connected: false` without env;
   `connect` → `503`.
2. With env set: `connect` → `auth_url` contains `client_id`, `redirect_uri`, `state`,
   `scope=...calendar.events`, `access_type=offline`, `prompt=consent`.
3. Callback with mocked token+userinfo → 302 to `/?calendar=connected`; account row exists,
   stored tokens are **not** equal to the raw token (encrypted), status → connected + email;
   replaying the same state → error redirect; expired state → error redirect; bad code →
   error redirect.
4. Expired access token → a `create_event` call refreshes via the token endpoint and uses the
   new token; `invalid_grant` → account revoked, call returns error.
5. `POST /api/meetings` with a connected account → mocked Google create called with the right
   title/dateTime/timeZone and the event row stores `google_event_id` + `google_html_link`.
   Google 500 → meeting still `200`, row has `google_sync_error`.
6. Not connected → `POST /api/meetings` creates the row without calling Google.
7. `GET /api/events/{id}/ics` → 200, `text/calendar`, contains `BEGIN:VCALENDAR`,
   `BEGIN:VEVENT`, `SUMMARY:`, `DTSTART:` (UTC, ends with `Z`), CRLF; unknown id → 404.
8. `POST /api/integrations/google/disconnect` → status connected false; next meeting does not
   call Google.
9. Other users' accounts don't leak: user B's status is not connected after user A connects.

## Gate

- `.venv/bin/python -m pytest -q` — everything green (existing 122 tests + new ones).
- `grep -rn "static/" app/gcal.py` — no static edits; `git status` shows no `static/` changes.
- No new dependency other than `cryptography>=41` in `requirements.txt`.
- Commit on `feat/gcal`: `feat(gcal): Google Calendar OAuth, meeting auto-sync and .ics fallback`.
  Do not push, do not merge.
- End with a 6-line summary: files added/changed, the exact Google Cloud Console setup needed
  (redirect URI string + env vars), test counts, and any limitation.
