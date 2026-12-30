"""Authentication, password hashing, session cookies, RBAC, and team invites."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import os
from pathlib import Path
import re
import secrets
from typing import Any

from fastapi import HTTPException, Request, Response, WebSocket
from fastapi.responses import JSONResponse

from app import profile as profile_mod
from app.db import DOMAIN_TABLES, get_conn, now_iso, row_to_dict, rows_to_dicts

COOKIE_NAME = "gv_session"
SESSION_TTL_DAYS = 30
SESSION_MAX_AGE = SESSION_TTL_DAYS * 24 * 3600
INVITE_TTL_DAYS = 7
TRIAL_DAYS = 14
DEFAULT_SEAT_LIMIT = 3

SCRYPT_N = 2**14
SCRYPT_R = 8
SCRYPT_P = 1
SCRYPT_DKLEN = 32
SCRYPT_MAXMEM = 64 * 1024 * 1024

VALID_ROLES: tuple[str, ...] = ("owner", "manager", "rep")
VALID_MEMBER_STATUSES: tuple[str, ...] = ("active", "deactivated")

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_SLUG_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")
_INVITE_ACCEPT_RE = re.compile(r"^/api/invites/[^/]+/accept$")


class AuthError(Exception):
    """Base auth/workspace domain error carrying an HTTP status code."""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def _now_utc() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def _parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def is_cookie_secure() -> bool:
    return os.environ.get("COOKIE_SECURE", "0") == "1"


def hash_password(password: str) -> str:
    """Hash a password with scrypt and a random 16-byte salt."""
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=SCRYPT_N,
        r=SCRYPT_R,
        p=SCRYPT_P,
        dklen=SCRYPT_DKLEN,
        maxmem=SCRYPT_MAXMEM,
    )
    return f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${salt.hex()}${dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    """Verify a plaintext password against a stored scrypt hash in constant time."""
    if not isinstance(password, str) or not isinstance(stored, str):
        return False
    parts = stored.split("$")
    if len(parts) != 6 or parts[0] != "scrypt":
        return False
    try:
        n = int(parts[1])
        r = int(parts[2])
        p = int(parts[3])
        salt = bytes.fromhex(parts[4])
        expected = bytes.fromhex(parts[5])
        if n <= 1 or r <= 0 or p <= 0 or not salt or not expected:
            return False
        actual = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=n,
            r=r,
            p=p,
            dklen=len(expected),
            maxmem=SCRYPT_MAXMEM,
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(actual, expected)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def normalize_email(email: str) -> str:
    return (email or "").strip().lower()


def validate_email(email: str) -> str:
    cleaned = normalize_email(email)
    if not cleaned or len(cleaned) > 254 or not _EMAIL_RE.match(cleaned):
        raise ValueError("Please enter a valid email address.")
    return cleaned


def validate_password(password: str) -> str:
    if not isinstance(password, str) or len(password) < 8:
        raise ValueError("Password must be at least 8 characters.")
    if len(password) > 256:
        raise ValueError("Password is too long.")
    return password


def validate_label(value: str, field_name: str) -> str:
    cleaned = (value or "").strip()
    if len(cleaned) < 1 or len(cleaned) > 80:
        raise ValueError(f"{field_name} must be between 1 and 80 characters.")
    return cleaned


def _slugify(name: str) -> str:
    slug = _SLUG_NON_ALNUM_RE.sub("-", name.strip().lower()).strip("-")
    if not slug:
        slug = "workspace"
    return slug[:48].rstrip("-") or "workspace"


def _unique_workspace_slug(conn: Any, name: str) -> str:
    base = _slugify(name)
    candidate = base
    for _ in range(8):
        exists = conn.execute(
            "SELECT 1 FROM workspaces WHERE slug = ?", (candidate,)
        ).fetchone()
        if not exists:
            return candidate
        candidate = f"{base}-{secrets.token_hex(2)}"
    return f"{base}-{secrets.token_hex(4)}"


def _public_user(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "name": row["name"],
        "email": row["email"],
    }


def _public_workspace(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "name": row["name"],
        "slug": row["slug"],
        "plan_tier": row["plan_tier"],
        "seat_limit": int(row["seat_limit"]),
        "trial_ends_at": row["trial_ends_at"],
    }


def set_session_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        key=COOKIE_NAME,
        value=token,
        httponly=True,
        samesite="lax",
        path="/",
        secure=is_cookie_secure(),
        max_age=SESSION_MAX_AGE,
    )


def clear_session_cookie(response: Response) -> None:
    response.set_cookie(
        key=COOKIE_NAME,
        value="",
        httponly=True,
        samesite="lax",
        path="/",
        secure=is_cookie_secure(),
        max_age=0,
        expires=0,
    )


def create_session(
    user_id: str,
    workspace_id: str,
    ip: str | None = None,
    user_agent: str | None = None,
    db_path: Path | None = None,
) -> tuple[str, dict[str, Any]]:
    """Create a 30-day session storing only the SHA-256 hash of the opaque token."""
    token = secrets.token_urlsafe(32)
    session_id = hash_token(token)
    created = _now_utc()
    expires = created + timedelta(days=SESSION_TTL_DAYS)
    created_iso = created.isoformat()
    expires_iso = expires.isoformat()

    with get_conn(db_path) as conn:
        conn.execute(
            """
            INSERT INTO sessions (id, user_id, workspace_id, created_at, expires_at, revoked_at, ip, user_agent)
            VALUES (?, ?, ?, ?, ?, NULL, ?, ?)
            """,
            (session_id, user_id, workspace_id, created_iso, expires_iso, ip, user_agent),
        )

    session_dict = {
        "id": session_id,
        "user_id": user_id,
        "workspace_id": workspace_id,
        "created_at": created_iso,
        "expires_at": expires_iso,
        "revoked_at": None,
        "ip": ip,
        "user_agent": user_agent,
    }
    return token, session_dict


def get_session_user(token: str | None, db_path: Path | None = None) -> dict[str, Any] | None:
    """Resolve a raw cookie token to user, workspace, membership, and role, or None."""
    if not token or not isinstance(token, str):
        return None
    session_id = hash_token(token)
    with get_conn(db_path) as conn:
        sess = row_to_dict(
            conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
        )
        if not sess or sess.get("revoked_at"):
            return None
        expires_dt = _parse_iso(sess.get("expires_at"))
        if expires_dt is None or expires_dt <= _now_utc():
            return None

        user = row_to_dict(
            conn.execute("SELECT * FROM users WHERE id = ?", (sess["user_id"],)).fetchone()
        )
        workspace = row_to_dict(
            conn.execute(
                "SELECT * FROM workspaces WHERE id = ?", (sess["workspace_id"],)
            ).fetchone()
        )
        membership = row_to_dict(
            conn.execute(
                "SELECT * FROM memberships WHERE workspace_id = ? AND user_id = ?",
                (sess["workspace_id"], sess["user_id"]),
            ).fetchone()
        )
        if not user or not workspace or not membership:
            return None
        if membership.get("status") != "active":
            return None

    return {
        "session": sess,
        "user": _public_user(user),
        "workspace": _public_workspace(workspace),
        "membership": membership,
        "role": membership["role"],
    }


def revoke_session(token: str | None, db_path: Path | None = None) -> bool:
    if not token or not isinstance(token, str):
        return False
    session_id = hash_token(token)
    with get_conn(db_path) as conn:
        cur = conn.execute(
            "UPDATE sessions SET revoked_at = ? WHERE id = ? AND revoked_at IS NULL",
            (now_iso(), session_id),
        )
        return cur.rowcount > 0


def revoke_user_sessions(
    user_id: str,
    workspace_id: str | None = None,
    db_path: Path | None = None,
) -> int:
    with get_conn(db_path) as conn:
        if workspace_id:
            cur = conn.execute(
                "UPDATE sessions SET revoked_at = ? WHERE user_id = ? AND workspace_id = ? AND revoked_at IS NULL",
                (now_iso(), user_id, workspace_id),
            )
        else:
            cur = conn.execute(
                "UPDATE sessions SET revoked_at = ? WHERE user_id = ? AND revoked_at IS NULL",
                (now_iso(), user_id),
            )
        return int(cur.rowcount)


def require_role(role: str | None, *allowed: str) -> None:
    if not role or role not in allowed:
        raise HTTPException(status_code=403, detail="Forbidden")


def current_user_from_request(request: Request) -> dict[str, Any]:
    user = getattr(request.state, "user", None)
    if not user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    return user


def authenticate_websocket(websocket: WebSocket) -> dict[str, Any] | None:
    token = websocket.cookies.get(COOKIE_NAME)
    return get_session_user(token)


def is_public_api_route(method: str, path: str) -> bool:
    upper = method.upper()
    if upper == "OPTIONS":
        return True
    if upper in ("GET", "HEAD") and path == "/api/health":
        return True
    if upper == "GET" and path == "/api/integrations/google/callback":
        return True
    if upper == "POST" and path in (
        "/api/auth/signup",
        "/api/auth/login",
        "/api/auth/logout",
    ):
        return True
    if upper == "POST" and _INVITE_ACCEPT_RE.match(path) is not None:
        return True
    return False


class AuthMiddleware:
    """ASGI middleware enforcing session-cookie auth on all protected /api/* routes."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "")
        method = str(scope.get("method", "GET")).upper()

        if method == "OPTIONS":
            await self.app(scope, receive, send)
            return

        if not (path == "/api" or path.startswith("/api/")):
            await self.app(scope, receive, send)
            return

        if is_public_api_route(method, path):
            await self.app(scope, receive, send)
            return

        req = Request(scope)
        token = req.cookies.get(COOKIE_NAME)
        ctx = get_session_user(token)
        if ctx is None:
            response = JSONResponse(
                status_code=401,
                content={"detail": "Not authenticated"},
            )
            await response(scope, receive, send)
            return

        state = scope.setdefault("state", {})
        state["user"] = ctx["user"]
        state["workspace"] = ctx["workspace"]
        state["membership"] = ctx["membership"]
        state["role"] = ctx["role"]
        state["session"] = ctx["session"]
        with profile_mod.workspace_scope(ctx["workspace"]["id"]):
            await self.app(scope, receive, send)


def _request_client_meta(request: Request) -> tuple[str | None, str | None]:
    ip = request.client.host if request.client else None
    ua = request.headers.get("user-agent")
    return ip, ua


def signup_owner(
    email: str,
    password: str,
    name: str,
    workspace_name: str,
    ip: str | None = None,
    user_agent: str | None = None,
    db_path: Path | None = None,
) -> tuple[str, dict[str, Any]]:
    clean_email = validate_email(email)
    clean_password = validate_password(password)
    clean_name = validate_label(name, "Name")
    clean_ws_name = validate_label(workspace_name, "Workspace name")

    now = _now_utc()
    created_iso = now.isoformat()
    trial_ends_iso = (now + timedelta(days=TRIAL_DAYS)).isoformat()
    ws_id = f"ws_{secrets.token_hex(4)}"
    user_id = f"usr_{secrets.token_hex(4)}"
    mem_id = f"mem_{secrets.token_hex(4)}"
    pw_hash = hash_password(clean_password)

    with get_conn(db_path) as conn:
        existing = conn.execute(
            "SELECT id FROM users WHERE email = ?", (clean_email,)
        ).fetchone()
        if existing:
            raise AuthError(409, "An account with this email already exists")

        slug = _unique_workspace_slug(conn, clean_ws_name)
        conn.execute(
            """
            INSERT INTO workspaces (id, name, slug, plan_tier, seat_limit, trial_ends_at, created_at)
            VALUES (?, ?, ?, 'trial', ?, ?, ?)
            """,
            (ws_id, clean_ws_name, slug, DEFAULT_SEAT_LIMIT, trial_ends_iso, created_iso),
        )
        conn.execute(
            """
            INSERT INTO users (id, email, name, password_hash, created_at, last_login_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (user_id, clean_email, clean_name, pw_hash, created_iso, created_iso),
        )
        conn.execute(
            """
            INSERT INTO memberships (id, workspace_id, user_id, role, status, created_at)
            VALUES (?, ?, ?, 'owner', 'active', ?)
            """,
            (mem_id, ws_id, user_id, created_iso),
        )

        # First workspace adopts any legacy/seeded rows that have workspace_id IS NULL.
        ws_count = int(
            conn.execute("SELECT COUNT(*) AS c FROM workspaces").fetchone()["c"]
        )
        if ws_count == 1:
            for table in DOMAIN_TABLES:
                conn.execute(
                    f"UPDATE {table} SET workspace_id = ? WHERE workspace_id IS NULL",
                    (ws_id,),
                )

    token, _ = create_session(
        user_id=user_id,
        workspace_id=ws_id,
        ip=ip,
        user_agent=user_agent,
        db_path=db_path,
    )
    return token, {
        "user": {"id": user_id, "name": clean_name, "email": clean_email},
        "workspace": {
            "id": ws_id,
            "name": clean_ws_name,
            "slug": slug,
            "plan_tier": "trial",
            "seat_limit": DEFAULT_SEAT_LIMIT,
            "trial_ends_at": trial_ends_iso,
        },
        "role": "owner",
    }


def login_user(
    email: str,
    password: str,
    ip: str | None = None,
    user_agent: str | None = None,
    db_path: Path | None = None,
) -> tuple[str, dict[str, Any]]:
    clean_email = normalize_email(email)
    if not clean_email or not isinstance(password, str) or not password:
        raise AuthError(401, "Email or password is incorrect")

    with get_conn(db_path) as conn:
        user = row_to_dict(
            conn.execute("SELECT * FROM users WHERE email = ?", (clean_email,)).fetchone()
        )
        if not user or not verify_password(password, user["password_hash"]):
            raise AuthError(401, "Email or password is incorrect")

        membership = row_to_dict(
            conn.execute(
                """
                SELECT * FROM memberships
                WHERE user_id = ? AND status = 'active'
                ORDER BY created_at ASC
                LIMIT 1
                """,
                (user["id"],),
            ).fetchone()
        )
        if not membership:
            raise AuthError(403, "Your workspace account is deactivated")

        workspace = row_to_dict(
            conn.execute(
                "SELECT * FROM workspaces WHERE id = ?", (membership["workspace_id"],)
            ).fetchone()
        )
        if not workspace:
            raise AuthError(401, "Email or password is incorrect")

        conn.execute(
            "UPDATE users SET last_login_at = ? WHERE id = ?",
            (now_iso(), user["id"]),
        )

    token, _ = create_session(
        user_id=user["id"],
        workspace_id=workspace["id"],
        ip=ip,
        user_agent=user_agent,
        db_path=db_path,
    )
    return token, {
        "user": _public_user(user),
        "workspace": _public_workspace(workspace),
        "role": membership["role"],
    }


def list_workspace_members(
    workspace_id: str, db_path: Path | None = None
) -> list[dict[str, Any]]:
    with get_conn(db_path) as conn:
        rows = rows_to_dicts(
            conn.execute(
                """
                SELECT m.id, m.user_id, u.name, u.email, m.role, m.status, m.created_at
                FROM memberships m
                JOIN users u ON u.id = m.user_id
                WHERE m.workspace_id = ?
                ORDER BY m.created_at ASC
                """,
                (workspace_id,),
            ).fetchall()
        )
    return rows


def create_invite(
    workspace_id: str,
    invited_by: str,
    actor_role: str,
    email: str,
    role: str,
    db_path: Path | None = None,
) -> dict[str, Any]:
    clean_email = validate_email(email)
    clean_role = (role or "").strip().lower()
    if clean_role not in VALID_ROLES:
        raise ValueError("Role must be one of: owner, manager, rep.")

    if actor_role == "owner":
        pass
    elif actor_role == "manager":
        if clean_role != "rep":
            raise AuthError(403, "Forbidden")
    else:
        raise AuthError(403, "Forbidden")

    now = _now_utc()
    now_str = now.isoformat()
    expires_str = (now + timedelta(days=INVITE_TTL_DAYS)).isoformat()
    invite_id = f"inv_{secrets.token_hex(4)}"
    raw_token = secrets.token_urlsafe(32)
    token_hash = hash_token(raw_token)

    with get_conn(db_path) as conn:
        workspace = row_to_dict(
            conn.execute("SELECT * FROM workspaces WHERE id = ?", (workspace_id,)).fetchone()
        )
        if not workspace:
            raise AuthError(404, "Workspace not found")

        existing_member = conn.execute(
            """
            SELECT m.id, m.status
            FROM memberships m
            JOIN users u ON u.id = m.user_id
            WHERE m.workspace_id = ? AND u.email = ? AND m.status = 'active'
            """,
            (workspace_id, clean_email),
        ).fetchone()
        if existing_member:
            raise AuthError(409, "This user is already an active member of the workspace")

        dup = conn.execute(
            """
            SELECT id FROM invites
            WHERE workspace_id = ? AND email = ? AND accepted_at IS NULL AND expires_at > ?
            """,
            (workspace_id, clean_email, now_str),
        ).fetchone()
        if dup:
            raise AuthError(409, "A pending invite already exists for this email")

        active_members = int(
            conn.execute(
                "SELECT COUNT(*) AS c FROM memberships WHERE workspace_id = ? AND status = 'active'",
                (workspace_id,),
            ).fetchone()["c"]
        )
        pending_invites = int(
            conn.execute(
                """
                SELECT COUNT(*) AS c FROM invites
                WHERE workspace_id = ? AND accepted_at IS NULL AND expires_at > ?
                """,
                (workspace_id, now_str),
            ).fetchone()["c"]
        )
        seat_limit = int(workspace["seat_limit"])
        if active_members + pending_invites >= seat_limit:
            raise AuthError(
                402,
                f"Seat limit reached ({seat_limit} seats). Upgrade your plan or revoke a pending invite to add more teammates.",
            )

        conn.execute(
            """
            INSERT INTO invites (id, workspace_id, email, role, token_hash, invited_by, expires_at, accepted_at, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, NULL, ?)
            """,
            (invite_id, workspace_id, clean_email, clean_role, token_hash, invited_by, expires_str, now_str),
        )

    return {
        "invite": {
            "id": invite_id,
            "email": clean_email,
            "role": clean_role,
            "expires_at": expires_str,
            "link": f"/invite/{raw_token}",
        },
        "token": raw_token,
    }


def list_pending_invites(
    workspace_id: str, db_path: Path | None = None
) -> list[dict[str, Any]]:
    now_str = now_iso()
    with get_conn(db_path) as conn:
        rows = rows_to_dicts(
            conn.execute(
                """
                SELECT id, email, role, invited_by, expires_at, created_at
                FROM invites
                WHERE workspace_id = ? AND accepted_at IS NULL AND expires_at > ?
                ORDER BY created_at DESC
                """,
                (workspace_id, now_str),
            ).fetchall()
        )
    return rows


def revoke_invite(
    workspace_id: str, invite_id: str, db_path: Path | None = None
) -> dict[str, Any]:
    with get_conn(db_path) as conn:
        cur = conn.execute(
            "DELETE FROM invites WHERE id = ? AND workspace_id = ? AND accepted_at IS NULL",
            (invite_id, workspace_id),
        )
        if cur.rowcount == 0:
            raise AuthError(404, "Pending invite not found")
    return {"ok": True, "id": invite_id}


def accept_invite(
    token: str,
    name: str | None,
    password: str,
    ip: str | None = None,
    user_agent: str | None = None,
    db_path: Path | None = None,
) -> tuple[str, dict[str, Any]]:
    if not token or not token.strip():
        raise AuthError(404, "Invite not found")
    token_hash = hash_token(token.strip())
    now = _now_utc()
    now_str = now.isoformat()

    with get_conn(db_path) as conn:
        invite = row_to_dict(
            conn.execute(
                "SELECT * FROM invites WHERE token_hash = ?", (token_hash,)
            ).fetchone()
        )
        if not invite:
            raise AuthError(404, "Invite not found")
        if invite.get("accepted_at"):
            raise AuthError(409, "Invite has already been accepted")
        expires_dt = _parse_iso(invite.get("expires_at"))
        if expires_dt is None or expires_dt <= now:
            raise AuthError(410, "Invite has expired")

        workspace = row_to_dict(
            conn.execute(
                "SELECT * FROM workspaces WHERE id = ?", (invite["workspace_id"],)
            ).fetchone()
        )
        if not workspace:
            raise AuthError(404, "Workspace not found")

        active_members = int(
            conn.execute(
                "SELECT COUNT(*) AS c FROM memberships WHERE workspace_id = ? AND status = 'active'",
                (workspace["id"],),
            ).fetchone()["c"]
        )
        seat_limit = int(workspace["seat_limit"])

        existing_user = row_to_dict(
            conn.execute(
                "SELECT * FROM users WHERE email = ?", (invite["email"],)
            ).fetchone()
        )

        if existing_user:
            if not password or not verify_password(password, existing_user["password_hash"]):
                raise AuthError(401, "Invalid password for existing account")
            user_id = existing_user["id"]
            user_name = existing_user["name"]

            existing_mem = row_to_dict(
                conn.execute(
                    "SELECT * FROM memberships WHERE workspace_id = ? AND user_id = ?",
                    (workspace["id"], user_id),
                ).fetchone()
            )
            if existing_mem and existing_mem.get("status") == "active":
                raise AuthError(409, "You are already a member of this workspace")
            if active_members >= seat_limit:
                raise AuthError(
                    402,
                    f"Seat limit reached ({seat_limit} seats). Ask your workspace owner to free a seat or upgrade.",
                )
            if existing_mem:
                conn.execute(
                    "UPDATE memberships SET role = ?, status = 'active' WHERE id = ?",
                    (invite["role"], existing_mem["id"]),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO memberships (id, workspace_id, user_id, role, status, created_at)
                    VALUES (?, ?, ?, ?, 'active', ?)
                    """,
                    (f"mem_{secrets.token_hex(4)}", workspace["id"], user_id, invite["role"], now_str),
                )
            conn.execute(
                "UPDATE users SET last_login_at = ? WHERE id = ?", (now_str, user_id)
            )
        else:
            if active_members >= seat_limit:
                raise AuthError(
                    402,
                    f"Seat limit reached ({seat_limit} seats). Ask your workspace owner to free a seat or upgrade.",
                )
            clean_name = validate_label(name or "", "Name")
            clean_password = validate_password(password)
            user_id = f"usr_{secrets.token_hex(4)}"
            user_name = clean_name
            conn.execute(
                """
                INSERT INTO users (id, email, name, password_hash, created_at, last_login_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    user_id,
                    invite["email"],
                    clean_name,
                    hash_password(clean_password),
                    now_str,
                    now_str,
                ),
            )
            conn.execute(
                """
                INSERT INTO memberships (id, workspace_id, user_id, role, status, created_at)
                VALUES (?, ?, ?, ?, 'active', ?)
                """,
                (f"mem_{secrets.token_hex(4)}", workspace["id"], user_id, invite["role"], now_str),
            )

        conn.execute(
            "UPDATE invites SET accepted_at = ? WHERE id = ?",
            (now_str, invite["id"]),
        )

    session_token, _ = create_session(
        user_id=user_id,
        workspace_id=workspace["id"],
        ip=ip,
        user_agent=user_agent,
        db_path=db_path,
    )
    return session_token, {
        "user": {"id": user_id, "name": user_name, "email": invite["email"]},
        "workspace": _public_workspace(workspace),
        "role": invite["role"],
    }


def update_member(
    workspace_id: str,
    target_user_id: str,
    role: str | None = None,
    status: str | None = None,
    db_path: Path | None = None,
) -> dict[str, Any]:
    if role is None and status is None:
        raise ValueError("Provide at least one of role or status to update.")
    if role is not None and role not in VALID_ROLES:
        raise ValueError("Role must be one of: owner, manager, rep.")
    if status is not None and status not in VALID_MEMBER_STATUSES:
        raise ValueError("Status must be one of: active, deactivated.")

    should_revoke = False
    with get_conn(db_path) as conn:
        member = row_to_dict(
            conn.execute(
                """
                SELECT m.id, m.workspace_id, m.user_id, u.name, u.email, m.role, m.status, m.created_at
                FROM memberships m
                JOIN users u ON u.id = m.user_id
                WHERE m.workspace_id = ? AND m.user_id = ?
                """,
                (workspace_id, target_user_id),
            ).fetchone()
        )
        if not member:
            raise AuthError(404, "Member not found")

        new_role = role if role is not None else member["role"]
        new_status = status if status is not None else member["status"]

        was_active_owner = member["role"] == "owner" and member["status"] == "active"
        will_be_active_owner = new_role == "owner" and new_status == "active"
        if was_active_owner and not will_be_active_owner:
            owner_count = int(
                conn.execute(
                    """
                    SELECT COUNT(*) AS c FROM memberships
                    WHERE workspace_id = ? AND role = 'owner' AND status = 'active'
                    """,
                    (workspace_id,),
                ).fetchone()["c"]
            )
            if owner_count <= 1:
                raise AuthError(400, "Cannot demote or deactivate the last active owner")

        if member["status"] != "active" and new_status == "active":
            workspace = row_to_dict(
                conn.execute(
                    "SELECT seat_limit FROM workspaces WHERE id = ?", (workspace_id,)
                ).fetchone()
            )
            active_members = int(
                conn.execute(
                    "SELECT COUNT(*) AS c FROM memberships WHERE workspace_id = ? AND status = 'active'",
                    (workspace_id,),
                ).fetchone()["c"]
            )
            if workspace and active_members >= int(workspace["seat_limit"]):
                raise AuthError(402, "Seat limit reached; cannot reactivate member")

        conn.execute(
            "UPDATE memberships SET role = ?, status = ? WHERE id = ?",
            (new_role, new_status, member["id"]),
        )
        should_revoke = new_status == "deactivated"

        updated = row_to_dict(
            conn.execute(
                """
                SELECT m.id, m.user_id, u.name, u.email, m.role, m.status, m.created_at
                FROM memberships m
                JOIN users u ON u.id = m.user_id
                WHERE m.id = ?
                """,
                (member["id"],),
            ).fetchone()
        )

    if should_revoke:
        revoke_user_sessions(target_user_id, workspace_id=workspace_id, db_path=db_path)

    return updated or {}
