"""Google Calendar OAuth 2.0 integration, event sync, and RFC 5545 .ics export."""

from __future__ import annotations

import base64
import hashlib
import logging
import os
import re
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlencode

import httpx
from cryptography.fernet import Fernet, InvalidToken

from app.config import (
    get_app_encryption_key,
    get_db_path,
    get_google_client_id,
    get_google_client_secret,
    get_google_redirect_uri,
    is_google_calendar_configured,
)
from app.db import get_conn, now_iso, row_to_dict, rows_to_dicts

logger = logging.getLogger("groundvoice.gcal")

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_REVOKE_URL = "https://oauth2.googleapis.com/revoke"
GOOGLE_USERINFO_URL = "https://www.googleapis.com/oauth2/v3/userinfo"
GOOGLE_EVENTS_URL_TPL = "https://www.googleapis.com/calendar/v3/calendars/{calendar_id}/events"
GOOGLE_SCOPES = "https://www.googleapis.com/auth/calendar.events openid email"

STATE_TTL_MINUTES = 10
REFRESH_LEEWAY_SECONDS = 60
DEFAULT_EVENT_DURATION_MINUTES = 30
IST = timezone(timedelta(hours=5, minutes=30))

_EMAIL_RE = re.compile(r"^[^@\s,;<>]+@[^@\s,;<>]+\.[^@\s,;<>]+$")
_NO_SECONDS_ISO_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$")
_DATE_ONLY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class GCalError(Exception):
    """Domain error for Google Calendar OAuth and API failures."""

    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.status_code = status
        self.detail = detail


def _now_utc() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def _parse_iso_utc(value: str | None) -> datetime | None:
    if not value:
        return None
    raw = value.strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _parse_local_ist(value: str | None) -> datetime | None:
    if not value:
        return None
    raw = value.strip()
    if not raw:
        return None
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    if " " in raw and "T" not in raw:
        raw = raw.replace(" ", "T", 1)
    if _DATE_ONLY_RE.match(raw):
        raw = f"{raw}T09:00:00"
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=IST)
    return dt


def _format_google_datetime(value: str) -> str:
    raw = (value or "").strip()
    if " " in raw and "T" not in raw:
        raw = raw.replace(" ", "T", 1)
    if _DATE_ONLY_RE.match(raw):
        return f"{raw}T09:00:00"
    if _NO_SECONDS_ISO_RE.match(raw):
        return f"{raw}:00"
    return raw


def _default_end_at(start_at: str) -> str:
    dt = _parse_local_ist(start_at)
    if dt is None:
        return _format_google_datetime(start_at)
    end_dt = dt + timedelta(minutes=DEFAULT_EVENT_DURATION_MINUTES)
    if start_at.strip().endswith("Z") or ("+" in start_at[10:] or "-" in start_at[10:]):
        return end_dt.replace(microsecond=0).isoformat()
    return end_dt.strftime("%Y-%m-%dT%H:%M:%S")


def _key_file_path() -> Path:
    return get_db_path().parent / ".gcal.key"


def _get_fernet() -> Fernet:
    env_secret = get_app_encryption_key()
    if env_secret:
        derived = base64.urlsafe_b64encode(hashlib.sha256(env_secret.encode("utf-8")).digest())
        return Fernet(derived)

    key_path = _key_file_path()
    key_path.parent.mkdir(parents=True, exist_ok=True)
    if key_path.exists():
        key_bytes = key_path.read_bytes().strip()
        return Fernet(key_bytes)

    key_bytes = base64.urlsafe_b64encode(secrets.token_bytes(32))
    try:
        fd = os.open(str(key_path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            os.write(fd, key_bytes)
        finally:
            os.close(fd)
        os.chmod(key_path, 0o600)
    except FileExistsError:
        key_bytes = key_path.read_bytes().strip()
    return Fernet(key_bytes)


def encrypt_token(plaintext: str | None) -> str | None:
    if not plaintext:
        return None
    return _get_fernet().encrypt(plaintext.encode("utf-8")).decode("ascii")


def decrypt_token(ciphertext: str | None) -> str | None:
    if not ciphertext:
        return None
    try:
        return _get_fernet().decrypt(ciphertext.encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError) as exc:
        raise GCalError(500, "Failed to decrypt stored Google Calendar credentials") from exc


def _http_post(
    url: str,
    *,
    data: dict[str, Any] | None = None,
    json: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 10.0,
) -> httpx.Response:
    return httpx.post(url, data=data, json=json, headers=headers, timeout=timeout)


def _http_get(
    url: str,
    *,
    headers: dict[str, str] | None = None,
    params: dict[str, Any] | None = None,
    timeout: float = 10.0,
) -> httpx.Response:
    return httpx.get(url, headers=headers, params=params, timeout=timeout)


def _safe_json(resp: Any) -> dict[str, Any]:
    try:
        parsed = resp.json()
        return parsed if isinstance(parsed, dict) else {}
    except Exception:
        return {}


def build_auth_url(
    user_id: str,
    workspace_id: str,
    *,
    db_path: Path | None = None,
) -> str:
    """Create a single-use OAuth state nonce and return the Google consent URL."""
    if not is_google_calendar_configured():
        raise GCalError(503, "Google Calendar is not configured on this server")

    nonce = secrets.token_urlsafe(24)
    now = _now_utc()
    created_iso = now.isoformat()
    expires_iso = (now + timedelta(minutes=STATE_TTL_MINUTES)).isoformat()

    with get_conn(db_path) as conn:
        conn.execute(
            """
            INSERT INTO google_oauth_states (nonce, user_id, workspace_id, expires_at, used_at, created_at)
            VALUES (?, ?, ?, ?, NULL, ?)
            """,
            (nonce, user_id, workspace_id, expires_iso, created_iso),
        )

    params = {
        "client_id": get_google_client_id(),
        "redirect_uri": get_google_redirect_uri(),
        "response_type": "code",
        "scope": GOOGLE_SCOPES,
        "access_type": "offline",
        "prompt": "consent",
        "include_granted_scopes": "true",
        "state": nonce,
    }
    return f"{GOOGLE_AUTH_URL}?{urlencode(params)}"


def handle_callback(
    code: str,
    state: str,
    *,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """Validate OAuth state, exchange authorization code, fetch userinfo, and store encrypted tokens."""
    clean_code = (code or "").strip()
    clean_state = (state or "").strip()
    if not clean_code or not clean_state:
        raise GCalError(400, "missing_params")
    if not is_google_calendar_configured():
        raise GCalError(503, "not_configured")

    now = _now_utc()
    now_str = now.isoformat()

    with get_conn(db_path) as conn:
        st_row = row_to_dict(
            conn.execute(
                "SELECT * FROM google_oauth_states WHERE nonce = ?",
                (clean_state,),
            ).fetchone()
        )
        if not st_row:
            raise GCalError(400, "invalid_state")
        if st_row.get("used_at"):
            raise GCalError(400, "state_already_used")
        exp_dt = _parse_iso_utc(st_row.get("expires_at"))
        if exp_dt is None or exp_dt <= now:
            raise GCalError(400, "state_expired")

        cur = conn.execute(
            "UPDATE google_oauth_states SET used_at = ? WHERE nonce = ? AND used_at IS NULL",
            (now_str, clean_state),
        )
        if cur.rowcount != 1:
            raise GCalError(400, "state_already_used")

        user_id = str(st_row["user_id"])
        workspace_id = str(st_row["workspace_id"])

    token_form = {
        "code": clean_code,
        "client_id": get_google_client_id(),
        "client_secret": get_google_client_secret(),
        "redirect_uri": get_google_redirect_uri(),
        "grant_type": "authorization_code",
    }
    try:
        token_resp = _http_post(GOOGLE_TOKEN_URL, data=token_form, timeout=10.0)
    except httpx.HTTPError as exc:
        logger.warning("Google token exchange network error: %s", type(exc).__name__)
        raise GCalError(502, "token_exchange_network_error") from exc

    token_body = _safe_json(token_resp)
    if token_resp.status_code != 200 or not token_body.get("access_token"):
        err_code = str(token_body.get("error") or "token_exchange_failed")
        logger.warning("Google token exchange rejected: status=%s error=%s", token_resp.status_code, err_code)
        raise GCalError(400, err_code)

    access_token = str(token_body["access_token"])
    refresh_token = token_body.get("refresh_token")
    refresh_token_str = str(refresh_token) if refresh_token else None
    try:
        expires_in = int(token_body.get("expires_in", 3600))
    except (TypeError, ValueError):
        expires_in = 3600
    token_expires_at = (_now_utc() + timedelta(seconds=expires_in)).isoformat()

    try:
        ui_resp = _http_get(
            GOOGLE_USERINFO_URL,
            headers={"Authorization": f"Bearer {access_token}"},
            timeout=10.0,
        )
    except httpx.HTTPError as exc:
        logger.warning("Google userinfo network error: %s", type(exc).__name__)
        raise GCalError(502, "userinfo_network_error") from exc

    ui_body = _safe_json(ui_resp)
    if ui_resp.status_code != 200:
        logger.warning("Google userinfo rejected: status=%s", ui_resp.status_code)
        raise GCalError(502, "userinfo_failed")

    google_email = str(ui_body.get("email") or "").strip() or None
    enc_access = encrypt_token(access_token)
    enc_refresh = encrypt_token(refresh_token_str)
    ts = now_iso()

    with get_conn(db_path) as conn:
        existing = row_to_dict(
            conn.execute(
                "SELECT id, refresh_token FROM google_calendar_accounts WHERE user_id = ?",
                (user_id,),
            ).fetchone()
        )
        if existing:
            conn.execute(
                """
                UPDATE google_calendar_accounts
                SET workspace_id = ?,
                    google_email = ?,
                    access_token = ?,
                    refresh_token = COALESCE(?, refresh_token),
                    token_expires_at = ?,
                    updated_at = ?,
                    revoked_at = NULL
                WHERE user_id = ?
                """,
                (workspace_id, google_email, enc_access, enc_refresh, token_expires_at, ts, user_id),
            )
        else:
            acc_id = f"gca_{secrets.token_hex(6)}"
            conn.execute(
                """
                INSERT INTO google_calendar_accounts (
                    id, user_id, workspace_id, google_email,
                    access_token, refresh_token, token_expires_at,
                    calendar_id, created_at, updated_at, revoked_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'primary', ?, ?, NULL)
                """,
                (acc_id, user_id, workspace_id, google_email, enc_access, enc_refresh, token_expires_at, ts, ts),
            )

    return {"email": google_email, "connected": True}


def get_status(user_id: str, *, db_path: Path | None = None) -> dict[str, Any]:
    """Return Google Calendar integration status for a user."""
    configured = is_google_calendar_configured()
    if not configured:
        return {
            "configured": False,
            "connected": False,
            "email": None,
            "connected_at": None,
        }

    with get_conn(db_path) as conn:
        row = row_to_dict(
            conn.execute(
                """
                SELECT google_email, created_at, updated_at
                FROM google_calendar_accounts
                WHERE user_id = ? AND revoked_at IS NULL
                """,
                (user_id,),
            ).fetchone()
        )

    if not row:
        return {
            "configured": True,
            "connected": False,
            "email": None,
            "connected_at": None,
        }

    return {
        "configured": True,
        "connected": True,
        "email": row.get("google_email"),
        "connected_at": row.get("updated_at") or row.get("created_at"),
    }


def disconnect(user_id: str, *, db_path: Path | None = None) -> None:
    """Best-effort revoke Google token and delete the user's connected account row."""
    with get_conn(db_path) as conn:
        row = row_to_dict(
            conn.execute(
                "SELECT * FROM google_calendar_accounts WHERE user_id = ?",
                (user_id,),
            ).fetchone()
        )

    if row:
        token_to_revoke: str | None = None
        try:
            token_to_revoke = decrypt_token(row.get("refresh_token")) or decrypt_token(row.get("access_token"))
        except GCalError:
            token_to_revoke = None

        if token_to_revoke:
            try:
                _http_post(GOOGLE_REVOKE_URL, data={"token": token_to_revoke}, timeout=10.0)
            except Exception as exc:
                logger.warning("Best-effort Google token revoke failed for user %s: %s", user_id, type(exc).__name__)

        with get_conn(db_path) as conn:
            conn.execute("DELETE FROM google_calendar_accounts WHERE user_id = ?", (user_id,))


def _get_valid_access_token(
    account: dict[str, Any],
    *,
    db_path: Path | None = None,
) -> str:
    """Return a valid access token, refreshing via Google if expiring within 60 seconds."""
    access_token = decrypt_token(account.get("access_token"))
    expires_dt = _parse_iso_utc(account.get("token_expires_at"))
    now = _now_utc()

    if access_token and expires_dt and expires_dt > (now + timedelta(seconds=REFRESH_LEEWAY_SECONDS)):
        return access_token

    refresh_token = decrypt_token(account.get("refresh_token"))
    if not refresh_token:
        raise GCalError(401, "Google Calendar refresh token missing; please reconnect.")
    if not is_google_calendar_configured():
        raise GCalError(503, "Google Calendar is not configured on this server")

    form = {
        "client_id": get_google_client_id(),
        "client_secret": get_google_client_secret(),
        "refresh_token": refresh_token,
        "grant_type": "refresh_token",
    }
    try:
        resp = _http_post(GOOGLE_TOKEN_URL, data=form, timeout=10.0)
    except httpx.HTTPError as exc:
        logger.warning("Google token refresh network error: %s", type(exc).__name__)
        raise GCalError(502, "Google token refresh failed due to network error") from exc

    body = _safe_json(resp)
    if resp.status_code >= 400:
        err_code = str(body.get("error") or "")
        if err_code == "invalid_grant":
            ts = now_iso()
            with get_conn(db_path) as conn:
                conn.execute(
                    "UPDATE google_calendar_accounts SET revoked_at = ?, updated_at = ? WHERE id = ?",
                    (ts, ts, account["id"]),
                )
            raise GCalError(401, "Google Calendar authorization revoked (invalid_grant). Please reconnect.")
        raise GCalError(502, f"Google token refresh failed ({resp.status_code}: {err_code or 'error'})")

    new_access = str(body.get("access_token") or "").strip()
    if not new_access:
        raise GCalError(502, "Google token refresh did not return an access_token")

    try:
        expires_in = int(body.get("expires_in", 3600))
    except (TypeError, ValueError):
        expires_in = 3600
    new_expires_at = (_now_utc() + timedelta(seconds=expires_in)).isoformat()
    new_refresh = body.get("refresh_token")
    enc_access = encrypt_token(new_access)
    enc_refresh = encrypt_token(str(new_refresh)) if new_refresh else None
    ts = now_iso()

    with get_conn(db_path) as conn:
        conn.execute(
            """
            UPDATE google_calendar_accounts
            SET access_token = ?,
                refresh_token = COALESCE(?, refresh_token),
                token_expires_at = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (enc_access, enc_refresh, new_expires_at, ts, account["id"]),
        )

    return new_access


def _extract_attendee_emails(attendees: list[str] | str | None) -> list[dict[str, str]]:
    if not attendees:
        return []
    raw_items: list[str] = []
    if isinstance(attendees, str):
        raw_items = [part.strip() for part in re.split(r"[,;]", attendees) if part.strip()]
    else:
        for item in attendees:
            if isinstance(item, str) and item.strip():
                raw_items.append(item.strip())
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in raw_items:
        candidate = item
        if "<" in item and ">" in item:
            candidate = item[item.index("<") + 1 : item.index(">")].strip()
        lower = candidate.lower()
        if _EMAIL_RE.match(lower) and lower not in seen:
            seen.add(lower)
            out.append({"email": lower})
    return out


def create_event(
    user_id: str,
    *,
    title: str,
    description: str = "",
    start_at: str,
    end_at: str | None = None,
    location: str | None = None,
    attendees: list[str] | str | None = None,
    db_path: Path | None = None,
) -> dict[str, Any] | None:
    """Create a Google Calendar event for the user, or return None if not connected."""
    with get_conn(db_path) as conn:
        account = row_to_dict(
            conn.execute(
                "SELECT * FROM google_calendar_accounts WHERE user_id = ? AND revoked_at IS NULL",
                (user_id,),
            ).fetchone()
        )
    if not account:
        return None

    access_token = _get_valid_access_token(account, db_path=db_path)
    start_dt = _format_google_datetime(start_at)
    end_dt = _format_google_datetime(end_at) if (end_at and str(end_at).strip()) else _default_end_at(start_at)

    event_body: dict[str, Any] = {
        "summary": title,
        "description": description or "",
        "start": {"dateTime": start_dt, "timeZone": "Asia/Kolkata"},
        "end": {"dateTime": end_dt, "timeZone": "Asia/Kolkata"},
    }
    if location and location.strip():
        event_body["location"] = location.strip()
    attendee_objs = _extract_attendee_emails(attendees)
    if attendee_objs:
        event_body["attendees"] = attendee_objs

    calendar_id = str(account.get("calendar_id") or "primary")
    url = GOOGLE_EVENTS_URL_TPL.format(calendar_id=quote(calendar_id, safe=""))
    try:
        resp = _http_post(
            url,
            json=event_body,
            headers={"Authorization": f"Bearer {access_token}"},
            timeout=10.0,
        )
    except httpx.HTTPError as exc:
        logger.warning("Google Calendar create event network error: %s", type(exc).__name__)
        raise GCalError(502, "Google Calendar create event failed due to network error") from exc

    body = _safe_json(resp)
    if resp.status_code >= 400:
        err_msg = ""
        err_obj = body.get("error")
        if isinstance(err_obj, dict):
            err_msg = str(err_obj.get("message") or err_obj.get("status") or "")
        elif err_obj:
            err_msg = str(err_obj)
        raise GCalError(
            resp.status_code,
            f"Google Calendar API error ({resp.status_code})" + (f": {err_msg}" if err_msg else ""),
        )

    return {
        "event_id": body.get("id"),
        "html_link": body.get("htmlLink"),
    }


def push_meeting(
    user_id: str | None,
    event_row: dict[str, Any] | None,
    *,
    description: str = "",
    db_path: Path | None = None,
) -> dict[str, Any] | None:
    """Push a local events row to Google Calendar. Never raises; records sync metadata or error."""
    if not user_id or not event_row:
        return None
    local_event_id = event_row.get("id")
    try:
        res = create_event(
            user_id,
            title=str(event_row.get("title") or "Meeting"),
            description=description,
            start_at=str(event_row.get("start_at") or event_row.get("start") or ""),
            end_at=event_row.get("end_at"),
            location=event_row.get("location"),
            attendees=event_row.get("attendees"),
            db_path=db_path,
        )
        if res is None:
            return None
        synced_at = now_iso()
        if local_event_id is not None:
            with get_conn(db_path) as conn:
                conn.execute(
                    """
                    UPDATE events
                    SET google_event_id = ?,
                        google_html_link = ?,
                        google_synced_at = ?,
                        google_sync_error = NULL
                    WHERE id = ?
                    """,
                    (res.get("event_id"), res.get("html_link"), synced_at, int(local_event_id)),
                )
        return res
    except Exception as exc:
        err_text = str(exc)[:500] or type(exc).__name__
        logger.warning("push_meeting failed for event %s: %s", local_event_id, err_text)
        if local_event_id is not None:
            try:
                with get_conn(db_path) as conn:
                    conn.execute(
                        "UPDATE events SET google_sync_error = ? WHERE id = ?",
                        (err_text, int(local_event_id)),
                    )
            except Exception:
                logger.warning("Failed to record google_sync_error for event %s", local_event_id)
        return None


def sync_upcoming_events(
    user_id: str,
    *,
    limit: int = 25,
    db_path: Path | None = None,
) -> dict[str, int]:
    """Push upcoming events without a google_event_id to the user's Google Calendar."""
    with get_conn(db_path) as conn:
        account = row_to_dict(
            conn.execute(
                "SELECT id FROM google_calendar_accounts WHERE user_id = ? AND revoked_at IS NULL",
                (user_id,),
            ).fetchone()
        )
        if not account:
            return {"synced": 0, "failed": 0}

        candidates = rows_to_dicts(
            conn.execute(
                """
                SELECT e.*, d.last_note AS deal_last_note, c.name AS customer_name,
                       c.company AS company, c.city AS location
                FROM events e
                LEFT JOIN deals d ON d.id = e.deal_id
                LEFT JOIN customers c ON c.id = d.customer_id
                WHERE e.google_event_id IS NULL
                ORDER BY e.start_at ASC
                """
            ).fetchall()
        )

    now_ist = datetime.now(IST)
    upcoming: list[dict[str, Any]] = []
    for ev in candidates:
        start_dt = _parse_local_ist(ev.get("start_at"))
        if start_dt is not None and start_dt > now_ist:
            upcoming.append(ev)
            if len(upcoming) >= limit:
                break

    synced = 0
    failed = 0
    for ev in upcoming:
        desc_parts: list[str] = []
        if ev.get("customer_name") or ev.get("company"):
            who = " — ".join(p for p in (ev.get("customer_name"), ev.get("company")) if p)
            desc_parts.append(f"Account: {who}")
        if ev.get("attendees"):
            desc_parts.append(f"Attendees: {ev['attendees']}")
        if ev.get("deal_last_note"):
            desc_parts.append(str(ev["deal_last_note"]))
        description = "\n".join(desc_parts)

        res = push_meeting(user_id, ev, description=description, db_path=db_path)
        if res is not None:
            synced += 1
        else:
            failed += 1

    return {"synced": synced, "failed": failed}


def _escape_ics_text(value: str) -> str:
    text = value.replace("\r\n", "\n").replace("\r", "\n")
    text = text.replace("\\", "\\\\")
    text = text.replace(";", "\\;")
    text = text.replace(",", "\\,")
    text = text.replace("\n", "\\n")
    return text


def _fold_ics_line(line: str, limit_octets: int = 75) -> str:
    raw_bytes = line.encode("utf-8")
    if len(raw_bytes) <= limit_octets:
        return line

    chunks: list[str] = []
    current_chars: list[str] = []
    current_bytes = 0
    max_bytes = limit_octets

    for ch in line:
        ch_bytes = len(ch.encode("utf-8"))
        if current_bytes + ch_bytes > max_bytes and current_chars:
            chunks.append("".join(current_chars))
            current_chars = [ch]
            current_bytes = 1 + ch_bytes  # account for leading space on continuation line
            max_bytes = limit_octets
        else:
            current_chars.append(ch)
            current_bytes += ch_bytes

    if current_chars:
        chunks.append("".join(current_chars))

    return "\r\n ".join(chunks)


def build_ics(
    *,
    summary: str,
    description: str = "",
    start_at: str,
    end_at: str | None = None,
    location: str | None = None,
    uid: str | None = None,
) -> str:
    """Build an RFC 5545 iCalendar string (.ics) with UTC timestamps and CRLF line folding."""
    start_dt = _parse_local_ist(start_at)
    if start_dt is None:
        raise ValueError(f"Invalid start_at datetime: {start_at!r}")
    start_utc = start_dt.astimezone(timezone.utc)

    end_dt = _parse_local_ist(end_at) if (end_at and str(end_at).strip()) else None
    if end_dt is None:
        end_dt = start_dt + timedelta(minutes=DEFAULT_EVENT_DURATION_MINUTES)
    end_utc = end_dt.astimezone(timezone.utc)

    dtstamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    dtstart = start_utc.strftime("%Y%m%dT%H%M%SZ")
    dtend = end_utc.strftime("%Y%m%dT%H%M%SZ")
    event_uid = (uid or "").strip() or f"{uuid.uuid4()}@groundvoice.local"

    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//GroundVoice//EN",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        "BEGIN:VEVENT",
        f"UID:{_escape_ics_text(event_uid)}",
        f"DTSTAMP:{dtstamp}",
        f"DTSTART:{dtstart}",
        f"DTEND:{dtend}",
        f"SUMMARY:{_escape_ics_text(summary or 'Meeting')}",
    ]
    if description and description.strip():
        lines.append(f"DESCRIPTION:{_escape_ics_text(description.strip())}")
    if location and location.strip():
        lines.append(f"LOCATION:{_escape_ics_text(location.strip())}")
    lines.extend(["END:VEVENT", "END:VCALENDAR"])

    folded = [_fold_ics_line(ln) for ln in lines]
    return "\r\n".join(folded) + "\r\n"
