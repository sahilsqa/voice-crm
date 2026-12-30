"""SQLite connection management, schema initialization, and query helpers."""

from __future__ import annotations

try:
    import sqlite3
except ImportError:
    import pysqlite3 as sqlite3  # type: ignore[no-redef]
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from app.config import get_db_path

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS customers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT,
    company TEXT,
    domain TEXT,
    email TEXT,
    phone TEXT,
    city TEXT,
    industry TEXT,
    employees INTEGER,
    revenue_inr INTEGER,
    seniority TEXT,
    title TEXT,
    owner_rep TEXT,
    source TEXT,
    created_at TEXT
);

CREATE TABLE IF NOT EXISTS deals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_id INT,
    title TEXT,
    stage TEXT,
    amount INTEGER,
    currency TEXT DEFAULT 'INR',
    competitor TEXT,
    source TEXT,
    touches INTEGER DEFAULT 1,
    reply_latency_hours REAL,
    decision_maker INT DEFAULT 0,
    won INT NULL,
    closed_at TEXT NULL,
    created_at TEXT,
    next_step TEXT,
    last_note TEXT
);

CREATE TABLE IF NOT EXISTS notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_id INT,
    deal_id INT,
    rep TEXT,
    body TEXT,
    transcript TEXT,
    created_at TEXT
);

CREATE TABLE IF NOT EXISTS activities (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    deal_id INT,
    customer_id INT,
    title TEXT,
    due_date TEXT,
    status TEXT DEFAULT 'open',
    created_at TEXT
);

CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    deal_id INT,
    title TEXT,
    start_at TEXT,
    end_at TEXT,
    attendees TEXT,
    created_at TEXT,
    google_event_id TEXT,
    google_html_link TEXT,
    google_synced_at TEXT,
    google_sync_error TEXT
);

CREATE TABLE IF NOT EXISTS enrichments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_id INT,
    provider TEXT,
    payload TEXT,
    fetched_at TEXT
);

CREATE TABLE IF NOT EXISTS plans (
    id TEXT PRIMARY KEY,
    rep TEXT,
    transcript TEXT,
    payload TEXT,
    status TEXT DEFAULT 'pending',
    created_at TEXT,
    confirmed_at TEXT
);

CREATE TABLE IF NOT EXISTS predictions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    deal_id INT,
    probability REAL,
    tier TEXT,
    drivers TEXT,
    similar TEXT,
    engine TEXT,
    created_at TEXT
);

CREATE TABLE IF NOT EXISTS prep_briefs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    deal_id INT,
    engine TEXT,
    payload TEXT,
    deal_snapshot TEXT,
    created_at TEXT
);

CREATE TABLE IF NOT EXISTS coach_sessions (
    id TEXT PRIMARY KEY,
    customer_id INT,
    deal_id INT,
    rep TEXT,
    slots TEXT,
    last_probability REAL,
    scheduled TEXT,
    asked_slots TEXT,
    last_asked_slot TEXT,
    synced_state TEXT,
    created_at TEXT,
    updated_at TEXT
);

CREATE TABLE IF NOT EXISTS coach_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT,
    role TEXT,
    content TEXT,
    payload TEXT,
    created_at TEXT
);

CREATE TABLE IF NOT EXISTS product_profiles (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    template_slug TEXT,
    product_name TEXT NOT NULL,
    crm_label TEXT NOT NULL,
    category TEXT NOT NULL,
    one_liner TEXT NOT NULL DEFAULT '',
    pricing_model TEXT NOT NULL DEFAULT '',
    currency TEXT NOT NULL DEFAULT 'INR',
    greeting TEXT NOT NULL DEFAULT '',
    default_deal_title_tpl TEXT NOT NULL DEFAULT '{company} — {product_name} Plan',
    value_props TEXT NOT NULL DEFAULT '[]',
    competitors TEXT NOT NULL DEFAULT '[]',
    proof_points TEXT NOT NULL DEFAULT '[]',
    discovery_questions TEXT NOT NULL DEFAULT '{}',
    updated_at TEXT
);

CREATE TABLE IF NOT EXISTS workspaces (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    slug TEXT NOT NULL UNIQUE,
    plan_tier TEXT NOT NULL DEFAULT 'trial',
    seat_limit INTEGER NOT NULL DEFAULT 3,
    trial_ends_at TEXT,
    created_at TEXT
);

CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    email TEXT NOT NULL UNIQUE,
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
    id TEXT PRIMARY KEY,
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

CREATE TABLE IF NOT EXISTS google_calendar_accounts (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL UNIQUE,
    workspace_id TEXT NOT NULL,
    google_email TEXT,
    access_token TEXT,
    refresh_token TEXT,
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
"""


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def connect(db_path: Path | None = None) -> sqlite3.Connection:
    target = db_path or get_db_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(target), timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=OFF;")
    return conn


@contextmanager
def get_conn(db_path: Path | None = None) -> Iterator[sqlite3.Connection]:
    conn = connect(db_path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _ensure_column(conn: sqlite3.Connection, table: str, name: str, ddl: str) -> None:
    cols = {str(row["name"]) for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    if name not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")


def init_db(db_path: Path | None = None) -> None:
    import json
    from app.profile import DEFAULT_PROFILE, DEFAULT_TEMPLATE_SLUG

    with get_conn(db_path) as conn:
        conn.executescript(SCHEMA_SQL)
        _ensure_column(conn, "coach_sessions", "asked_slots", "TEXT")
        _ensure_column(conn, "coach_sessions", "last_asked_slot", "TEXT")
        _ensure_column(conn, "coach_sessions", "synced_state", "TEXT")
        _ensure_column(conn, "events", "google_event_id", "TEXT")
        _ensure_column(conn, "events", "google_html_link", "TEXT")
        _ensure_column(conn, "events", "google_synced_at", "TEXT")
        _ensure_column(conn, "events", "google_sync_error", "TEXT")
        conn.execute(
            """
            INSERT OR IGNORE INTO product_profiles (
                id, template_slug, product_name, crm_label, category, one_liner,
                pricing_model, currency, greeting, default_deal_title_tpl,
                value_props, competitors, proof_points, discovery_questions, updated_at
            ) VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                DEFAULT_TEMPLATE_SLUG,
                DEFAULT_PROFILE["product_name"],
                DEFAULT_PROFILE["crm_label"],
                DEFAULT_PROFILE["category"],
                DEFAULT_PROFILE["one_liner"],
                DEFAULT_PROFILE["pricing_model"],
                DEFAULT_PROFILE["currency"],
                DEFAULT_PROFILE["greeting"],
                DEFAULT_PROFILE["default_deal_title_tpl"],
                json.dumps(DEFAULT_PROFILE["value_props"], ensure_ascii=False),
                json.dumps(DEFAULT_PROFILE["competitors"], ensure_ascii=False),
                json.dumps(DEFAULT_PROFILE["proof_points"], ensure_ascii=False),
                json.dumps(DEFAULT_PROFILE["discovery_questions"], ensure_ascii=False),
                now_iso(),
            ),
        )


def row_to_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return dict(row)


def rows_to_dicts(rows: list[sqlite3.Row]) -> list[dict[str, Any]]:
    return [dict(r) for r in rows]
