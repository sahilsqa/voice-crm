"""Tests for Google Calendar OAuth, token encryption/refresh, auto-sync, and .ics export."""

from __future__ import annotations

import os
import stat
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

from app import gcal
from app.db import get_conn, init_db
from app.main import app
from tests.auth_support import authenticate


class _FakeResponse:
    def __init__(self, status_code: int = 200, json_data: dict[str, Any] | None = None, text: str = "") -> None:
        self.status_code = status_code
        self._json = json_data if json_data is not None else {}
        self.text = text or str(self._json)

    def json(self) -> dict[str, Any]:
        return self._json


@pytest.fixture()
def gcal_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    db_file = tmp_path / "test_gcal.db"
    monkeypatch.setenv("DB_PATH", str(db_file))
    monkeypatch.setenv("AUTO_SEED", "0")
    monkeypatch.delenv("GOOGLE_OAUTH_CLIENT_ID", raising=False)
    monkeypatch.delenv("GOOGLE_OAUTH_CLIENT_SECRET", raising=False)
    monkeypatch.delenv("PUBLIC_BASE_URL", raising=False)
    monkeypatch.setenv("APP_ENCRYPTION_KEY", "test-gcal-encryption-secret")
    monkeypatch.delenv("SARVAM_API_KEY", raising=False)
    monkeypatch.delenv("FALLBACK_API_KEY", raising=False)
    init_db(db_file)
    return db_file


def _enable_google_oauth(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GOOGLE_OAUTH_CLIENT_ID", "test-client-id.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_OAUTH_CLIENT_SECRET", "test-client-secret-xyz")
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://app.groundvoice.test")


def _connect_user_via_oauth(
    tc: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    *,
    email: str = "rep@gmail.com",
    access_token: str = "ya29.raw-access-token-12345",
    refresh_token: str = "1//raw-refresh-token-67890",
    expires_in: int = 3600,
) -> tuple[str, dict[str, Any]]:
    """Run connect -> unauthenticated callback with mocked Google endpoints; returns (state, captured)."""
    captured: dict[str, Any] = {"posts": [], "gets": []}

    def fake_post(url: str, *, data=None, json=None, headers=None, timeout=10.0):
        captured["posts"].append({"url": url, "data": data, "json": json, "headers": headers})
        if url == gcal.GOOGLE_TOKEN_URL:
            return _FakeResponse(
                200,
                {
                    "access_token": access_token,
                    "refresh_token": refresh_token,
                    "expires_in": expires_in,
                    "token_type": "Bearer",
                },
            )
        if url == gcal.GOOGLE_REVOKE_URL:
            return _FakeResponse(200, {})
        raise AssertionError(f"Unexpected POST {url}")

    def fake_get(url: str, *, headers=None, params=None, timeout=10.0):
        captured["gets"].append({"url": url, "headers": headers, "params": params})
        if url == gcal.GOOGLE_USERINFO_URL:
            return _FakeResponse(200, {"email": email, "sub": "google-sub-123"})
        raise AssertionError(f"Unexpected GET {url}")

    monkeypatch.setattr(gcal, "_http_post", fake_post)
    monkeypatch.setattr(gcal, "_http_get", fake_get)

    r_conn = tc.get("/api/integrations/google/connect")
    assert r_conn.status_code == 200, r_conn.text
    auth_url = r_conn.json()["auth_url"]
    qs = parse_qs(urlparse(auth_url).query)
    state = qs["state"][0]

    # Callback must work WITHOUT session cookie (public route)
    with TestClient(app) as anon_tc:
        r_cb = anon_tc.get(
            "/api/integrations/google/callback",
            params={"code": "google-auth-code-abc", "state": state},
            follow_redirects=False,
        )
    assert r_cb.status_code == 302
    assert r_cb.headers["location"] == "/?calendar=connected"
    return state, captured


def test_unconfigured_status_and_connect_503(gcal_env: Path) -> None:
    _ = gcal_env
    with TestClient(app) as anon_tc:
        assert anon_tc.get("/api/integrations/google/status").status_code == 401
        assert anon_tc.get("/api/integrations/google/connect").status_code == 401
        assert anon_tc.post("/api/integrations/google/disconnect").status_code == 401
        assert anon_tc.post("/api/integrations/google/sync").status_code == 401
        assert anon_tc.get("/api/events/1/ics").status_code == 401
        # Callback is public and returns 302 error redirect instead of 401
        r_pub = anon_tc.get("/api/integrations/google/callback", follow_redirects=False)
        assert r_pub.status_code == 302
        assert "calendar=error" in r_pub.headers["location"]

    with TestClient(app) as tc:
        authenticate(tc)
        r_status = tc.get("/api/integrations/google/status")
        assert r_status.status_code == 200
        assert r_status.json() == {
            "configured": False,
            "connected": False,
            "email": None,
            "connected_at": None,
        }

        r_connect = tc.get("/api/integrations/google/connect")
        assert r_connect.status_code == 503
        assert r_connect.json()["detail"] == "Google Calendar is not configured on this server"


def test_connect_builds_valid_google_auth_url(gcal_env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _ = gcal_env
    _enable_google_oauth(monkeypatch)

    with TestClient(app) as tc:
        authenticate(tc)
        r_status = tc.get("/api/integrations/google/status")
        assert r_status.status_code == 200
        assert r_status.json()["configured"] is True
        assert r_status.json()["connected"] is False

        r = tc.get("/api/integrations/google/connect")
        assert r.status_code == 200
        auth_url = r.json()["auth_url"]
        parsed = urlparse(auth_url)
        assert f"{parsed.scheme}://{parsed.netloc}{parsed.path}" == gcal.GOOGLE_AUTH_URL
        qs = parse_qs(parsed.query)
        assert qs["client_id"] == ["test-client-id.apps.googleusercontent.com"]
        assert qs["redirect_uri"] == ["https://app.groundvoice.test/api/integrations/google/callback"]
        assert qs["response_type"] == ["code"]
        assert qs["access_type"] == ["offline"]
        assert qs["prompt"] == ["consent"]
        assert qs["include_granted_scopes"] == ["true"]
        assert "https://www.googleapis.com/auth/calendar.events" in qs["scope"][0]
        assert "openid" in qs["scope"][0]
        assert "email" in qs["scope"][0]
        assert len(qs["state"][0]) >= 20


def test_callback_stores_encrypted_tokens_and_rejects_replay_expired_and_bad_code(
    gcal_env: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _enable_google_oauth(monkeypatch)
    raw_access = "ya29.super-secret-access-token"
    raw_refresh = "1//super-secret-refresh-token"

    with TestClient(app) as tc:
        auth_data = authenticate(tc)
        user_id = auth_data["user"]["id"]

        state, captured = _connect_user_via_oauth(
            tc,
            monkeypatch,
            email="priya.calendar@gmail.com",
            access_token=raw_access,
            refresh_token=raw_refresh,
        )

        # Verify token exchange payload sent form-encoded expected fields
        token_post = captured["posts"][0]
        assert token_post["url"] == gcal.GOOGLE_TOKEN_URL
        assert token_post["data"]["code"] == "google-auth-code-abc"
        assert token_post["data"]["client_id"] == "test-client-id.apps.googleusercontent.com"
        assert token_post["data"]["client_secret"] == "test-client-secret-xyz"
        assert token_post["data"]["redirect_uri"] == "https://app.groundvoice.test/api/integrations/google/callback"
        assert token_post["data"]["grant_type"] == "authorization_code"

        # Account row exists and tokens are encrypted (not plaintext)
        with get_conn(gcal_env) as conn:
            row = conn.execute(
                "SELECT * FROM google_calendar_accounts WHERE user_id = ?",
                (user_id,),
            ).fetchone()
        assert row is not None
        assert row["id"].startswith("gca_")
        assert row["google_email"] == "priya.calendar@gmail.com"
        assert row["access_token"] != raw_access
        assert row["refresh_token"] != raw_refresh
        assert raw_access not in row["access_token"]
        assert raw_refresh not in row["refresh_token"]
        assert gcal.decrypt_token(row["access_token"]) == raw_access
        assert gcal.decrypt_token(row["refresh_token"]) == raw_refresh

        # Status now connected with email
        r_status = tc.get("/api/integrations/google/status")
        assert r_status.status_code == 200
        body = r_status.json()
        assert body["configured"] is True
        assert body["connected"] is True
        assert body["email"] == "priya.calendar@gmail.com"
        assert body["connected_at"]

        # 1) Replaying the same state -> 302 error redirect
        r_replay = tc.get(
            "/api/integrations/google/callback",
            params={"code": "google-auth-code-abc", "state": state},
            follow_redirects=False,
        )
        assert r_replay.status_code == 302
        assert r_replay.headers["location"].startswith("/?calendar=error&reason=")

        # 2) Expired state -> 302 error redirect
        r_conn2 = tc.get("/api/integrations/google/connect")
        expired_state = parse_qs(urlparse(r_conn2.json()["auth_url"]).query)["state"][0]
        past_iso = (datetime.now(timezone.utc) - timedelta(minutes=15)).isoformat()
        with get_conn(gcal_env) as conn:
            conn.execute(
                "UPDATE google_oauth_states SET expires_at = ? WHERE nonce = ?",
                (past_iso, expired_state),
            )
        r_exp = tc.get(
            "/api/integrations/google/callback",
            params={"code": "any-code", "state": expired_state},
            follow_redirects=False,
        )
        assert r_exp.status_code == 302
        assert "calendar=error" in r_exp.headers["location"]
        assert "state_expired" in r_exp.headers["location"]

        # 3) Bad code (Google returns 400 invalid_grant) -> 302 error redirect
        r_conn3 = tc.get("/api/integrations/google/connect")
        bad_code_state = parse_qs(urlparse(r_conn3.json()["auth_url"]).query)["state"][0]

        def fail_token_post(url: str, *, data=None, json=None, headers=None, timeout=10.0):
            return _FakeResponse(400, {"error": "invalid_grant", "error_description": "Bad code"})

        monkeypatch.setattr(gcal, "_http_post", fail_token_post)
        r_bad = tc.get(
            "/api/integrations/google/callback",
            params={"code": "bad-code", "state": bad_code_state},
            follow_redirects=False,
        )
        assert r_bad.status_code == 302
        assert "calendar=error" in r_bad.headers["location"]
        assert "invalid_grant" in r_bad.headers["location"]


def test_expired_access_token_refreshes_and_invalid_grant_revokes(
    gcal_env: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _enable_google_oauth(monkeypatch)
    with TestClient(app) as tc:
        auth_data = authenticate(tc)
        user_id = auth_data["user"]["id"]
        _connect_user_via_oauth(
            tc,
            monkeypatch,
            access_token="ya29.old-expired-token",
            refresh_token="1//valid-refresh-token",
        )

        # Force token_expires_at into the past (within 60s refresh window)
        past = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
        with get_conn(gcal_env) as conn:
            conn.execute(
                "UPDATE google_calendar_accounts SET token_expires_at = ? WHERE user_id = ?",
                (past, user_id),
            )

        calls: list[dict[str, Any]] = []

        def fake_post_refresh_and_create(url: str, *, data=None, json=None, headers=None, timeout=10.0):
            calls.append({"url": url, "data": data, "json": json, "headers": headers})
            if url == gcal.GOOGLE_TOKEN_URL:
                assert data["grant_type"] == "refresh_token"
                assert data["refresh_token"] == "1//valid-refresh-token"
                return _FakeResponse(200, {"access_token": "ya29.fresh-token-999", "expires_in": 3600})
            if "/calendars/primary/events" in url:
                assert headers["Authorization"] == "Bearer ya29.fresh-token-999"
                return _FakeResponse(
                    200,
                    {"id": "gcal_ev_refreshed", "htmlLink": "https://calendar.google.com/event?eid=refreshed"},
                )
            raise AssertionError(f"Unexpected POST {url}")

        monkeypatch.setattr(gcal, "_http_post", fake_post_refresh_and_create)
        created = gcal.create_event(
            user_id,
            title="Refreshed token call",
            description="Demo",
            start_at="2026-12-31T15:00",
            end_at="2026-12-31T15:30",
        )
        assert created == {
            "event_id": "gcal_ev_refreshed",
            "html_link": "https://calendar.google.com/event?eid=refreshed",
        }
        assert len(calls) == 2
        assert calls[0]["url"] == gcal.GOOGLE_TOKEN_URL
        assert "/calendars/primary/events" in calls[1]["url"]

        # Verify updated encrypted token was persisted
        with get_conn(gcal_env) as conn:
            row = conn.execute(
                "SELECT access_token FROM google_calendar_accounts WHERE user_id = ?",
                (user_id,),
            ).fetchone()
        assert gcal.decrypt_token(row["access_token"]) == "ya29.fresh-token-999"

        # Now expire again and simulate invalid_grant from Google
        with get_conn(gcal_env) as conn:
            conn.execute(
                "UPDATE google_calendar_accounts SET token_expires_at = ? WHERE user_id = ?",
                (past, user_id),
            )

        def fake_post_invalid_grant(url: str, *, data=None, json=None, headers=None, timeout=10.0):
            assert url == gcal.GOOGLE_TOKEN_URL
            return _FakeResponse(400, {"error": "invalid_grant"})

        monkeypatch.setattr(gcal, "_http_post", fake_post_invalid_grant)
        with pytest.raises(gcal.GCalError) as exc_info:
            gcal.create_event(
                user_id,
                title="Should fail invalid_grant",
                description="",
                start_at="2026-12-31T16:00",
                end_at="2026-12-31T16:30",
            )
        assert exc_info.value.status == 401
        assert "invalid_grant" in exc_info.value.detail

        # Account should be marked revoked and status connected=False
        with get_conn(gcal_env) as conn:
            row = conn.execute(
                "SELECT revoked_at FROM google_calendar_accounts WHERE user_id = ?",
                (user_id,),
            ).fetchone()
        assert row["revoked_at"] is not None
        assert tc.get("/api/integrations/google/status").json()["connected"] is False


def test_create_meeting_auto_syncs_and_handles_google_500_gracefully(
    gcal_env: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _enable_google_oauth(monkeypatch)
    with TestClient(app) as tc:
        authenticate(tc)
        _connect_user_via_oauth(tc, monkeypatch, email="priya@acme.in")

        sent_events: list[dict[str, Any]] = []

        def fake_post_ok(url: str, *, data=None, json=None, headers=None, timeout=10.0):
            sent_events.append({"url": url, "json": json, "headers": headers})
            return _FakeResponse(
                200,
                {
                    "id": "gcal_ev_101",
                    "htmlLink": "https://calendar.google.com/event?eid=101",
                },
            )

        monkeypatch.setattr(gcal, "_http_post", fake_post_ok)

        future_dt = (datetime.now(timezone.utc) + timedelta(days=2)).strftime("%Y-%m-%dT11:30")
        resp = tc.post(
            "/api/meetings",
            json={
                "customer_name": "Ramesh Gupta",
                "company": "Gupta Logistics",
                "title": "Demo with Ramesh",
                "start": future_dt,
                "attendees": "ramesh@gupta.in, Priya",
                "notes": "Show attendance shift reports.",
                "rep": "Priya",
            },
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        ev = body["event"]
        assert ev["google_event_id"] == "gcal_ev_101"
        assert ev["google_html_link"] == "https://calendar.google.com/event?eid=101"
        assert ev["google_synced_at"] is not None
        assert ev["google_sync_error"] is None

        assert len(sent_events) == 1
        g_payload = sent_events[0]["json"]
        assert g_payload["summary"] == "Demo with Ramesh"
        assert g_payload["start"] == {"dateTime": f"{future_dt}:00", "timeZone": "Asia/Kolkata"}
        assert g_payload["end"]["timeZone"] == "Asia/Kolkata"
        assert g_payload["end"]["dateTime"].endswith(":00")
        # Only valid emails forwarded to Google attendees list
        assert g_payload["attendees"] == [{"email": "ramesh@gupta.in"}]

        # Dashboard and CRM overview include google_html_link
        dash = tc.get("/api/dashboard").json()
        matched_dash = [m for m in dash["meetings"] if m["id"] == ev["id"]]
        assert matched_dash and matched_dash[0]["google_html_link"] == "https://calendar.google.com/event?eid=101"

        overview = tc.get("/api/crm/overview").json()
        matched_ov = [m for m in overview["events"] if m["id"] == ev["id"]]
        assert matched_ov and matched_ov[0]["google_html_link"] == "https://calendar.google.com/event?eid=101"

        # Now Google returns 500 -> POST /api/meetings still returns 200 and saves google_sync_error
        def fake_post_500(url: str, *, data=None, json=None, headers=None, timeout=10.0):
            return _FakeResponse(500, {"error": {"message": "Internal error"}})

        monkeypatch.setattr(gcal, "_http_post", fake_post_500)
        resp2 = tc.post(
            "/api/meetings",
            json={
                "customer_name": "Kiran Patel",
                "company": "Patel Foods",
                "title": "Follow-up with Kiran",
                "start": future_dt,
                "rep": "Priya",
            },
        )
        assert resp2.status_code == 200, resp2.text
        ev2 = resp2.json()["event"]
        assert ev2["google_event_id"] is None
        assert ev2["google_sync_error"]
        assert "500" in ev2["google_sync_error"]

        # Verify persisted in SQLite
        with get_conn(gcal_env) as conn:
            db_ev2 = conn.execute("SELECT * FROM events WHERE id = ?", (ev2["id"],)).fetchone()
        assert db_ev2["google_event_id"] is None
        assert db_ev2["google_sync_error"] is not None


def test_coach_schedule_auto_syncs_and_manual_sync_endpoint(
    gcal_env: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _ = gcal_env
    _enable_google_oauth(monkeypatch)
    with TestClient(app) as tc:
        authenticate(tc)

        # Create one upcoming meeting BEFORE connecting Google so /sync has work to do
        future_dt_1 = (datetime.now(timezone.utc) + timedelta(days=3)).strftime("%Y-%m-%dT10:00")
        r_pre = tc.post(
            "/api/meetings",
            json={
                "customer_name": "Pre Connect",
                "company": "Pre Co",
                "title": "Unsynced Upcoming Meeting",
                "start": future_dt_1,
                "rep": "Priya",
            },
        )
        assert r_pre.status_code == 200
        pre_ev_id = r_pre.json()["event"]["id"]
        assert r_pre.json()["event"]["google_event_id"] is None

        # Now connect Google
        _connect_user_via_oauth(tc, monkeypatch, email="coach@acme.in")

        counter = {"n": 0}

        def fake_post_create(url: str, *, data=None, json=None, headers=None, timeout=10.0):
            counter["n"] += 1
            return _FakeResponse(
                200,
                {
                    "id": f"gcal_auto_{counter['n']}",
                    "htmlLink": f"https://calendar.google.com/event?eid=auto_{counter['n']}",
                },
            )

        monkeypatch.setattr(gcal, "_http_post", fake_post_create)

        # Coach schedule auto-syncs
        r_start = tc.post("/api/coach/start", json={"rep": "Priya"})
        assert r_start.status_code == 200
        sess_id = r_start.json()["session_id"]

        future_dt_2 = (datetime.now(timezone.utc) + timedelta(days=4)).strftime("%Y-%m-%dT15:00")
        r_sched = tc.post(
            f"/api/coach/{sess_id}/schedule",
            json={"start": future_dt_2, "title": "Coach Follow-up Call", "attendees": "Priya"},
        )
        assert r_sched.status_code == 200, r_sched.text
        sched_ev = r_sched.json()["event"]
        assert sched_ev["google_event_id"] == "gcal_auto_1"
        assert sched_ev["google_html_link"] == "https://calendar.google.com/event?eid=auto_1"

        # Manual /sync pushes the pre-existing unsynced upcoming event (and skips already synced)
        r_sync = tc.post("/api/integrations/google/sync")
        assert r_sync.status_code == 200
        assert r_sync.json() == {"synced": 1, "failed": 0}

        with get_conn(gcal_env) as conn:
            pre_row = conn.execute("SELECT * FROM events WHERE id = ?", (pre_ev_id,)).fetchone()
        assert pre_row["google_event_id"] == "gcal_auto_2"
        assert pre_row["google_html_link"] == "https://calendar.google.com/event?eid=auto_2"


def test_not_connected_meeting_does_not_call_google(
    gcal_env: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _ = gcal_env
    _enable_google_oauth(monkeypatch)
    called = {"count": 0}

    def fail_if_called(*args, **kwargs):
        called["count"] += 1
        raise AssertionError("Google HTTP should not be called when user is not connected")

    monkeypatch.setattr(gcal, "_http_post", fail_if_called)
    monkeypatch.setattr(gcal, "_http_get", fail_if_called)

    with TestClient(app) as tc:
        authenticate(tc)
        resp = tc.post(
            "/api/meetings",
            json={
                "customer_name": "Anita Sharma",
                "company": "Sharma Textiles",
                "title": "Intro call",
                "start": "2026-12-31T11:00",
                "rep": "Priya",
            },
        )
        assert resp.status_code == 200
        assert resp.json()["event"]["google_event_id"] is None
        assert called["count"] == 0


def test_ics_download_endpoint_and_rfc5545_formatting(gcal_env: Path) -> None:
    _ = gcal_env
    with TestClient(app) as tc:
        authenticate(tc)
        resp = tc.post(
            "/api/meetings",
            json={
                "customer_name": "Suresh Verma",
                "company": "Verma Motors",
                "title": "Q4 Review, Pricing; Demo \\ Walkthrough",
                "start": "2026-06-15T14:30",
                "attendees": "Suresh Verma, Priya",
                "notes": "Line 1\nLine 2; with, comma and " + ("very long description text " * 6),
                "rep": "Priya",
            },
        )
        assert resp.status_code == 200
        ev_id = resp.json()["event"]["id"]

        r_ics = tc.get(f"/api/events/{ev_id}/ics")
        assert r_ics.status_code == 200
        assert r_ics.headers["content-type"].startswith("text/calendar")
        assert "charset=utf-8" in r_ics.headers["content-type"].lower()
        assert f'filename="meeting-{ev_id}.ics"' in r_ics.headers["content-disposition"]

        raw_ics = r_ics.text
        assert "\r\n" in raw_ics
        # Every line <= 75 octets per RFC 5545
        for line in raw_ics.split("\r\n"):
            assert len(line.encode("utf-8")) <= 75, f"Unfolded line > 75 octets: {line!r}"

        # Unfold to inspect logical fields
        unfolded = raw_ics.replace("\r\n ", "")
        assert "BEGIN:VCALENDAR\r\n" in unfolded
        assert "VERSION:2.0\r\n" in unfolded
        assert "PRODID:-//GroundVoice//EN\r\n" in unfolded
        assert "BEGIN:VEVENT\r\n" in unfolded
        assert "END:VEVENT\r\n" in unfolded
        assert "END:VCALENDAR\r\n" in unfolded
        # 2026-06-15T14:30 IST (+05:30) == 20260615T090000Z; +30m == 20260615T093000Z
        assert "DTSTART:20260615T090000Z\r\n" in unfolded
        assert "DTEND:20260615T093000Z\r\n" in unfolded
        assert r"SUMMARY:Q4 Review\, Pricing\; Demo \\ Walkthrough" in unfolded

        # Unknown event id -> 404
        r_404 = tc.get("/api/events/999999/ics")
        assert r_404.status_code == 404


def test_disconnect_revokes_and_stops_auto_sync(
    gcal_env: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _ = gcal_env
    _enable_google_oauth(monkeypatch)
    with TestClient(app) as tc:
        authenticate(tc)
        _connect_user_via_oauth(tc, monkeypatch, email="priya@acme.in")

        revoke_calls: list[dict[str, Any]] = []

        def fake_post_revoke(url: str, *, data=None, json=None, headers=None, timeout=10.0):
            revoke_calls.append({"url": url, "data": data})
            return _FakeResponse(200, {})

        monkeypatch.setattr(gcal, "_http_post", fake_post_revoke)
        r_disc = tc.post("/api/integrations/google/disconnect")
        assert r_disc.status_code == 200
        assert r_disc.json() == {"ok": True}
        assert len(revoke_calls) == 1
        assert revoke_calls[0]["url"] == gcal.GOOGLE_REVOKE_URL

        st = tc.get("/api/integrations/google/status").json()
        assert st["connected"] is False
        assert st["email"] is None

        # Next meeting must not call Google
        def forbid_http(*args, **kwargs):
            raise AssertionError("Google HTTP must not be called after disconnect")

        monkeypatch.setattr(gcal, "_http_post", forbid_http)
        r_m = tc.post(
            "/api/meetings",
            json={
                "customer_name": "Deepak Nair",
                "company": "Nair Tools",
                "title": "Post-disconnect meeting",
                "start": "2026-12-31T14:00",
                "rep": "Priya",
            },
        )
        assert r_m.status_code == 200
        assert r_m.json()["event"]["google_event_id"] is None


def test_accounts_are_isolated_between_users(
    gcal_env: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _ = gcal_env
    _enable_google_oauth(monkeypatch)
    with TestClient(app) as tc_a, TestClient(app) as tc_b:
        authenticate(tc_a, email="usera@acme.in", workspace_name="Workspace A")
        authenticate(tc_b, email="userb@beta.in", workspace_name="Workspace B")

        _connect_user_via_oauth(tc_a, monkeypatch, email="a.google@gmail.com")

        st_a = tc_a.get("/api/integrations/google/status").json()
        assert st_a["connected"] is True
        assert st_a["email"] == "a.google@gmail.com"

        st_b = tc_b.get("/api/integrations/google/status").json()
        assert st_b["configured"] is True
        assert st_b["connected"] is False
        assert st_b["email"] is None
        assert st_b["connected_at"] is None


def test_auto_generated_key_file_when_env_unset(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_file = tmp_path / "keytest.db"
    monkeypatch.setenv("DB_PATH", str(db_file))
    monkeypatch.delenv("APP_ENCRYPTION_KEY", raising=False)

    enc = gcal.encrypt_token("secret-oauth-token")
    assert enc and enc != "secret-oauth-token"
    assert gcal.decrypt_token(enc) == "secret-oauth-token"

    key_file = tmp_path / ".gcal.key"
    assert key_file.exists()
    mode = stat.S_IMODE(os.stat(key_file).st_mode)
    assert mode == 0o600
