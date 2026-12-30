"""Tests for accounts, sign-in, session cookies, RBAC, invites, and WS auth."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app import auth
from app.db import get_conn
from app.main import app


@pytest.fixture()
def db_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    db_file = tmp_path / "test_auth.db"
    monkeypatch.setenv("DB_PATH", str(db_file))
    monkeypatch.setenv("AUTO_SEED", "0")
    monkeypatch.delenv("COOKIE_SECURE", raising=False)
    monkeypatch.delenv("SARVAM_API_KEY", raising=False)
    monkeypatch.delenv("FALLBACK_API_KEY", raising=False)
    return db_file


def _new_client() -> TestClient:
    return TestClient(app)


def test_password_scrypt_hash_and_verify() -> None:
    hashed = auth.hash_password("strong-pass-123")
    parts = hashed.split("$")
    assert len(parts) == 6
    assert parts[0] == "scrypt"
    assert int(parts[1]) == 2**14
    assert int(parts[2]) == 8
    assert int(parts[3]) == 1
    assert len(bytes.fromhex(parts[4])) == 16
    assert len(bytes.fromhex(parts[5])) == 32

    assert auth.verify_password("strong-pass-123", hashed) is True
    assert auth.verify_password("wrong-pass-123", hashed) is False
    assert auth.verify_password("strong-pass-123", "not-a-valid-hash") is False


def test_signup_sets_cookie_and_populates_me(db_env: Path) -> None:
    with _new_client() as tc:
        resp = tc.post(
            "/api/auth/signup",
            json={
                "email": "Ananya@Acme.IN",
                "password": "my-secret-password",
                "name": "Ananya Rao",
                "workspace_name": "Acme Industrial",
            },
        )
        assert resp.status_code == 201, resp.text
        assert auth.COOKIE_NAME in resp.cookies
        set_cookie = resp.headers.get("set-cookie", "").lower()
        assert "httponly" in set_cookie
        assert "samesite=lax" in set_cookie

        body = resp.json()
        assert body["role"] == "owner"
        assert body["user"]["id"].startswith("usr_")
        assert body["user"]["email"] == "ananya@acme.in"
        assert body["user"]["name"] == "Ananya Rao"
        assert body["workspace"]["id"].startswith("ws_")
        assert body["workspace"]["name"] == "Acme Industrial"
        assert body["workspace"]["slug"] == "acme-industrial"
        assert body["workspace"]["plan_tier"] == "trial"
        assert body["workspace"]["seat_limit"] == 3
        assert body["workspace"]["trial_ends_at"]

        me = tc.get("/api/me")
        assert me.status_code == 200, me.text
        me_body = me.json()
        assert me_body["user"] == body["user"]
        assert me_body["workspace"] == body["workspace"]
        assert me_body["role"] == "owner"
        assert me_body["profile"]["product_name"]
        assert me_body["profile"]["crm_label"]

        # Verify session token is stored hashed, never plaintext
        raw_token = resp.cookies.get(auth.COOKIE_NAME)
        with get_conn(db_env) as conn:
            row = conn.execute("SELECT id FROM sessions").fetchone()
            assert row is not None
            assert row["id"] == auth.hash_token(raw_token)
            assert row["id"] != raw_token


def test_signup_duplicate_email_409_and_validation_400(db_env: Path) -> None:
    _ = db_env
    with _new_client() as tc:
        # Bad email -> 400
        r1 = tc.post(
            "/api/auth/signup",
            json={
                "email": "not-an-email",
                "password": "password123",
                "name": "Ravi",
                "workspace_name": "Ravi Co",
            },
        )
        assert r1.status_code == 400

        # Short password -> 400
        r2 = tc.post(
            "/api/auth/signup",
            json={
                "email": "ravi@example.com",
                "password": "short",
                "name": "Ravi",
                "workspace_name": "Ravi Co",
            },
        )
        assert r2.status_code == 400

        # Blank name -> 400
        r3 = tc.post(
            "/api/auth/signup",
            json={
                "email": "ravi@example.com",
                "password": "password123",
                "name": "   ",
                "workspace_name": "Ravi Co",
            },
        )
        assert r3.status_code == 400

        # Valid signup -> 201
        ok = tc.post(
            "/api/auth/signup",
            json={
                "email": "ravi@example.com",
                "password": "password123",
                "name": "Ravi",
                "workspace_name": "Ravi Co",
            },
        )
        assert ok.status_code == 201

        # Duplicate email (different case) -> 409
        dup = tc.post(
            "/api/auth/signup",
            json={
                "email": "RAVI@Example.com",
                "password": "another-password",
                "name": "Ravi Two",
                "workspace_name": "Other Co",
            },
        )
        assert dup.status_code == 409
        assert dup.json()["detail"] == "An account with this email already exists"


def test_login_and_logout_invalidate_session(db_env: Path) -> None:
    _ = db_env
    with _new_client() as tc:
        tc.post(
            "/api/auth/signup",
            json={
                "email": "owner@co.in",
                "password": "valid-password-99",
                "name": "Meera",
                "workspace_name": "Meera Sales",
            },
        )

    # Fresh unauthenticated client
    with _new_client() as tc:
        # Wrong email and wrong password give the exact same 401 message
        bad_email = tc.post(
            "/api/auth/login",
            json={"email": "nobody@co.in", "password": "valid-password-99"},
        )
        bad_pw = tc.post(
            "/api/auth/login",
            json={"email": "owner@co.in", "password": "wrong-password"},
        )
        assert bad_email.status_code == 401
        assert bad_pw.status_code == 401
        assert bad_email.json()["detail"] == "Email or password is incorrect"
        assert bad_pw.json()["detail"] == "Email or password is incorrect"

        # Logout without a session still returns 200
        anon_logout = tc.post("/api/auth/logout")
        assert anon_logout.status_code == 200
        assert anon_logout.json() == {"ok": True}

        # Valid login -> 200 + cookie
        ok = tc.post(
            "/api/auth/login",
            json={"email": "OWNER@co.in", "password": "valid-password-99"},
        )
        assert ok.status_code == 200
        old_token = ok.cookies.get(auth.COOKIE_NAME)
        assert old_token
        assert tc.get("/api/me").status_code == 200

        # Logout revokes session and clears cookie
        lo = tc.post("/api/auth/logout")
        assert lo.status_code == 200
        assert lo.json() == {"ok": True}
        assert "max-age=0" in lo.headers.get("set-cookie", "").lower()

        # Replaying the old cookie returns 401
        tc.cookies.set(auth.COOKIE_NAME, old_token)
        assert tc.get("/api/me").status_code == 401


def test_public_vs_protected_routes_and_ws_auth(db_env: Path) -> None:
    _ = db_env
    with _new_client() as tc:
        # Public routes work without cookie
        assert tc.get("/api/health").status_code == 200
        assert tc.get("/").status_code == 200
        assert tc.get("/login").status_code == 200
        assert tc.get("/signup").status_code == 200
        assert "Sign in" in tc.get("/login").text
        assert "Create account" in tc.get("/signup").text

        # OPTIONS never answers 401
        opt = tc.options("/api/deals")
        assert opt.status_code != 401

        # Protected API routes require auth -> 401
        deals = tc.get("/api/deals")
        assert deals.status_code == 401
        assert deals.json() == {"detail": "Not authenticated"}
        assert tc.get("/api/me").status_code == 401
        assert tc.get("/api/profile").status_code == 401

        # WebSocket /ws/stt without cookie closes with 4401
        with pytest.raises(WebSocketDisconnect) as exc_info:
            with tc.websocket_connect("/ws/stt") as ws:
                ws.receive_text()
        assert exc_info.value.code == 4401

        # WebSocket /ws/stt with invalid cookie closes with 4401
        with pytest.raises(WebSocketDisconnect) as exc_info2:
            with tc.websocket_connect("/ws/stt", headers={"cookie": "gv_session=bogus-token"}) as ws:
                ws.receive_text()
        assert exc_info2.value.code == 4401

        # After signup, WebSocket /ws/stt passes auth (returns unavailable error JSON because no SARVAM_API_KEY)
        r = tc.post(
            "/api/auth/signup",
            json={
                "email": "ws@co.in",
                "password": "password-1234",
                "name": "WS User",
                "workspace_name": "WS Co",
            },
        )
        assert r.status_code == 201
        with tc.websocket_connect("/ws/stt") as ws:
            msg = ws.receive_json()
            assert msg["type"] == "error"


def test_invite_accept_role_enforcement_and_existing_user(db_env: Path) -> None:
    _ = db_env
    owner_tc = _new_client()
    rep_tc = _new_client()
    mgr_tc = _new_client()

    with owner_tc, rep_tc, mgr_tc:
        signup = owner_tc.post(
            "/api/auth/signup",
            json={
                "email": "owner@team.in",
                "password": "owner-pass-123",
                "name": "Kavita",
                "workspace_name": "Team Workspace",
            },
        )
        assert signup.status_code == 201

        # Owner invites a rep
        inv_rep = owner_tc.post(
            "/api/workspace/invites",
            json={"email": "rep1@team.in", "role": "rep"},
        )
        assert inv_rep.status_code == 201, inv_rep.text
        inv_data = inv_rep.json()
        rep_token = inv_data["token"]
        assert inv_data["invite"]["link"] == f"/invite/{rep_token}"
        assert inv_data["invite"]["role"] == "rep"

        # Duplicate pending invite -> 409
        dup_inv = owner_tc.post(
            "/api/workspace/invites",
            json={"email": "REP1@team.in", "role": "rep"},
        )
        assert dup_inv.status_code == 409

        # Pending invites list hides raw token
        listed = owner_tc.get("/api/workspace/invites")
        assert listed.status_code == 200
        pending = listed.json()["invites"]
        assert len(pending) == 1
        assert pending[0]["email"] == "rep1@team.in"
        assert "token" not in pending[0]
        assert "token_hash" not in pending[0]

        # New user accepts invite -> joins as rep
        acc = rep_tc.post(
            f"/api/invites/{rep_token}/accept",
            json={"name": "Rohan", "password": "rep-password-123"},
        )
        assert acc.status_code == 200, acc.text
        assert acc.json()["role"] == "rep"

        rep_me = rep_tc.get("/api/me")
        assert rep_me.status_code == 200
        assert rep_me.json()["role"] == "rep"
        assert rep_me.json()["user"]["name"] == "Rohan"

        # Rep can read profile & members, cannot edit profile, invite, list invites, or update members
        assert rep_tc.get("/api/profile").status_code == 200
        assert rep_tc.get("/api/workspace/members").status_code == 200
        assert rep_tc.put("/api/profile", json={"product_name": "Hack"}).status_code == 403
        assert rep_tc.post("/api/profile/apply-template", json={"slug": "b2b-saas"}).status_code == 403
        assert rep_tc.post("/api/workspace/invites", json={"email": "x@team.in", "role": "rep"}).status_code == 403
        assert rep_tc.get("/api/workspace/invites").status_code == 403

        # Reusing accepted invite token -> 409
        reuse = rep_tc.post(
            f"/api/invites/{rep_token}/accept",
            json={"name": "Again", "password": "rep-password-123"},
        )
        assert reuse.status_code == 409

        # Owner invites a manager
        inv_mgr = owner_tc.post(
            "/api/workspace/invites",
            json={"email": "mgr@team.in", "role": "manager"},
        )
        assert inv_mgr.status_code == 201
        mgr_token = inv_mgr.json()["token"]

        acc_mgr = mgr_tc.post(
            f"/api/invites/{mgr_token}/accept",
            json={"name": "Deepak", "password": "mgr-password-123"},
        )
        assert acc_mgr.status_code == 200
        assert acc_mgr.json()["role"] == "manager"

        # Manager CAN edit profile
        upd = mgr_tc.put("/api/profile", json={"product_name": "GridFlow"})
        assert upd.status_code == 200
        assert upd.json()["profile"]["product_name"] == "GridFlow"

        # Manager CANNOT invite owner or manager (403)
        assert mgr_tc.post("/api/workspace/invites", json={"email": "o2@team.in", "role": "owner"}).status_code == 403
        assert mgr_tc.post("/api/workspace/invites", json={"email": "m2@team.in", "role": "manager"}).status_code == 403

        # Manager CANNOT change member roles (403)
        rep_uid = rep_me.json()["user"]["id"]
        assert mgr_tc.patch(f"/api/workspace/members/{rep_uid}", json={"role": "manager"}).status_code == 403

        # Increase seat_limit so manager can invite a rep and verify 201
        ws_id = signup.json()["workspace"]["id"]
        with get_conn(db_env) as conn:
            conn.execute("UPDATE workspaces SET seat_limit = 5 WHERE id = ?", (ws_id,))

        mgr_inv = mgr_tc.post(
            "/api/workspace/invites",
            json={"email": "rep2@team.in", "role": "rep"},
        )
        assert mgr_inv.status_code == 201

        # Manager can revoke a pending invite
        del_resp = mgr_tc.delete(f"/api/workspace/invites/{mgr_inv.json()['invite']['id']}")
        assert del_resp.status_code == 200
        assert del_resp.json()["ok"] is True


def test_seat_limit_402_and_invite_expiry_and_unknown(db_env: Path) -> None:
    with _new_client() as owner_tc, _new_client() as join_tc:
        owner_tc.post(
            "/api/auth/signup",
            json={
                "email": "lead@limit.in",
                "password": "password-1234",
                "name": "Lead",
                "workspace_name": "Limit Co",
            },
        )
        # Default seat_limit is 3; owner takes 1 seat -> 2 pending invites fit, 3rd returns 402
        i1 = owner_tc.post("/api/workspace/invites", json={"email": "a@limit.in", "role": "rep"})
        i2 = owner_tc.post("/api/workspace/invites", json={"email": "b@limit.in", "role": "rep"})
        i3 = owner_tc.post("/api/workspace/invites", json={"email": "c@limit.in", "role": "rep"})
        assert i1.status_code == 201
        assert i2.status_code == 201
        assert i3.status_code == 402

        # Unknown token -> 404
        unk = join_tc.post(
            "/api/invites/nonexistent-token/accept",
            json={"name": "Ghost", "password": "password-1234"},
        )
        assert unk.status_code == 404

        # Expire invite i1 in DB -> accepting returns 410
        expired_iso = (datetime.now(timezone.utc) - timedelta(hours=1)).replace(microsecond=0).isoformat()
        with get_conn(db_env) as conn:
            conn.execute(
                "UPDATE invites SET expires_at = ? WHERE id = ?",
                (expired_iso, i1.json()["invite"]["id"]),
            )
        exp = join_tc.post(
            f"/api/invites/{i1.json()['token']}/accept",
            json={"name": "Late", "password": "password-1234"},
        )
        assert exp.status_code == 410

        # Since i1 expired, seat is now free -> inviting c@limit.in succeeds
        i3_retry = owner_tc.post("/api/workspace/invites", json={"email": "c@limit.in", "role": "rep"})
        assert i3_retry.status_code == 201


def test_existing_user_accept_invite_verifies_password(db_env: Path) -> None:
    _ = db_env
    with _new_client() as ws1_tc, _new_client() as ws2_tc, _new_client() as accept_tc:
        # User already has an account in Workspace 1
        ws1_tc.post(
            "/api/auth/signup",
            json={
                "email": "existing@multi.in",
                "password": "existing-password-1",
                "name": "Existing User",
                "workspace_name": "WS One",
            },
        )
        # Workspace 2 owner invites existing@multi.in
        ws2_tc.post(
            "/api/auth/signup",
            json={
                "email": "owner2@multi.in",
                "password": "owner2-password-1",
                "name": "Owner Two",
                "workspace_name": "WS Two",
            },
        )
        inv = ws2_tc.post(
            "/api/workspace/invites",
            json={"email": "existing@multi.in", "role": "rep"},
        )
        assert inv.status_code == 201
        tok = inv.json()["token"]

        # Wrong password -> 401
        bad = accept_tc.post(
            f"/api/invites/{tok}/accept",
            json={"name": "Existing User", "password": "wrong-password-1"},
        )
        assert bad.status_code == 401

        # Correct password -> 200 and attaches membership to WS Two
        ok = accept_tc.post(
            f"/api/invites/{tok}/accept",
            json={"name": "Existing User", "password": "existing-password-1"},
        )
        assert ok.status_code == 200
        assert ok.json()["workspace"]["name"] == "WS Two"
        assert ok.json()["role"] == "rep"


def test_deactivating_member_revokes_session_and_last_owner_guard(db_env: Path) -> None:
    _ = db_env
    with _new_client() as owner_tc, _new_client() as rep_tc:
        s = owner_tc.post(
            "/api/auth/signup",
            json={
                "email": "boss@guard.in",
                "password": "boss-password-123",
                "name": "Boss",
                "workspace_name": "Guard Co",
            },
        )
        assert s.status_code == 201
        owner_id = s.json()["user"]["id"]

        # Last-owner guard: cannot demote or deactivate sole active owner
        assert owner_tc.patch(f"/api/workspace/members/{owner_id}", json={"role": "manager"}).status_code == 400
        assert owner_tc.patch(f"/api/workspace/members/{owner_id}", json={"status": "deactivated"}).status_code == 400

        # Invite + accept a rep
        inv = owner_tc.post("/api/workspace/invites", json={"email": "rep@guard.in", "role": "rep"})
        acc = rep_tc.post(
            f"/api/invites/{inv.json()['token']}/accept",
            json={"name": "Rep One", "password": "rep-password-123"},
        )
        assert acc.status_code == 200
        rep_id = acc.json()["user"]["id"]
        assert rep_tc.get("/api/me").status_code == 200

        # Owner deactivates rep -> rep's existing session is immediately revoked
        deact = owner_tc.patch(
            f"/api/workspace/members/{rep_id}",
            json={"status": "deactivated"},
        )
        assert deact.status_code == 200
        assert deact.json()["member"]["status"] == "deactivated"
        assert rep_tc.get("/api/me").status_code == 401

        # Deactivated rep cannot log back in
        relogin = rep_tc.post(
            "/api/auth/login",
            json={"email": "rep@guard.in", "password": "rep-password-123"},
        )
        assert relogin.status_code == 403

        # Reactivate and promote rep to owner -> now original owner CAN be demoted
        react = owner_tc.patch(
            f"/api/workspace/members/{rep_id}",
            json={"status": "active", "role": "owner"},
        )
        assert react.status_code == 200
        demote = owner_tc.patch(
            f"/api/workspace/members/{owner_id}",
            json={"role": "manager"},
        )
        assert demote.status_code == 200
        assert demote.json()["member"]["role"] == "manager"
