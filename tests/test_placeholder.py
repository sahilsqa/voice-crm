"""Tests for Slice 8: placeholder prospect UX (never interrogate about 'Unnamed account')."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app import coach, llm
from app.db import get_conn, now_iso, row_to_dict
from app.main import app
from scripts.seed import seed_db
from scripts.train import train_and_save
from tests.auth_support import authenticate


@pytest.fixture(scope="session", autouse=True)
def ensure_trained_model() -> None:
    train_and_save()


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    db_file = tmp_path / "test_placeholder.db"
    monkeypatch.setenv("DB_PATH", str(db_file))
    monkeypatch.setenv("AUTO_SEED", "0")
    monkeypatch.delenv("SARVAM_API_KEY", raising=False)
    monkeypatch.delenv("STT_API_KEY", raising=False)
    monkeypatch.delenv("FALLBACK_API_KEY", raising=False)
    monkeypatch.delenv("APOLLO_API_KEY", raising=False)
    seed_db(db_path=db_file)
    with TestClient(app) as tc:
        authenticate(tc)
        yield tc


def _assert_no_placeholder_text(payload: dict[str, Any]) -> None:
    texts: list[str] = []
    for m in payload.get("messages") or []:
        if m.get("role") == "coach" and m.get("content"):
            texts.append(str(m["content"]))
    if payload.get("next_question"):
        texts.append(str(payload["next_question"]))
    notes = payload.get("notes") or {}
    if notes.get("private_notes"):
        texts.append(str(notes["private_notes"]))
    if notes.get("opening_line"):
        texts.append(str(notes["opening_line"]))
    for tp in notes.get("talking_points") or []:
        texts.append(str(tp))

    for txt in texts:
        low = txt.lower()
        assert "unnamed account" not in low, f"Found 'Unnamed account' in coach text: {txt!r}"
        assert "new prospect" not in low, f"Found 'New prospect' in coach text: {txt!r}"


def _active_workspace_id() -> str | None:
    with get_conn() as conn:
        row = conn.execute("SELECT workspace_id FROM customers LIMIT 1").fetchone()
    return row["workspace_id"] if row else None


def _insert_placeholder_row(
    *,
    name: str = "New prospect",
    company: str = "Unnamed account",
    with_deal: bool = True,
) -> tuple[int, int | None]:
    ws_id = _active_workspace_id()
    ts = now_iso()
    with get_conn() as conn:
        cur_c = conn.execute(
            """
            INSERT INTO customers (
                name, company, domain, email, phone, city,
                industry, employees, revenue_inr, seniority, title,
                owner_rep, source, created_at, workspace_id
            ) VALUES (?, ?, NULL, NULL, NULL, NULL, 'trading', NULL, NULL, 'owner', 'Decision Maker', 'Priya', 'voice_agent', ?, ?)
            """,
            (name, company, ts, ws_id),
        )
        cid = int(cur_c.lastrowid)
        did: int | None = None
        if with_deal:
            cur_d = conn.execute(
                """
                INSERT INTO deals (
                    customer_id, title, stage, amount, currency,
                    competitor, source, touches, reply_latency_hours,
                    decision_maker, won, closed_at, created_at,
                    next_step, last_note, workspace_id
                ) VALUES (?, ?, 'qualified', 0, 'INR', NULL, 'voice_agent', 1, 8.0, 0, NULL, NULL, ?, NULL, NULL, ?)
                """,
                (cid, f"{company} — Mera.work Plan", ts, ws_id),
            )
            did = int(cur_d.lastrowid)
    return cid, did


def test_no_signal_turns_never_create_placeholder_and_ask_company(client: TestClient) -> None:
    with get_conn() as conn:
        before_count = int(conn.execute("SELECT COUNT(*) AS c FROM customers").fetchone()["c"])

    start = client.post("/api/coach/start", json={"rep": "Priya"}).json()
    sid = start["session_id"]
    assert start["customer"] is None
    _assert_no_placeholder_text(start)
    assert "company" in (start.get("next_question") or "").lower()

    r1 = client.post(
        f"/api/coach/{sid}/reply",
        json={"message": "Hey so I just want to understand how you can help me."},
    )
    assert r1.status_code == 200
    b1 = r1.json()
    assert b1["customer"] is None
    _assert_no_placeholder_text(b1)
    assert "company" in (b1.get("next_question") or "").lower()

    r2 = client.post(f"/api/coach/{sid}/reply", json={"message": "Continue."})
    assert r2.status_code == 200
    b2 = r2.json()
    assert b2["customer"] is None
    _assert_no_placeholder_text(b2)

    # Even a third no-signal turn must never create a placeholder customer row
    r3 = client.post(f"/api/coach/{sid}/reply", json={"message": "Just testing how this works."})
    assert r3.status_code == 200
    b3 = r3.json()
    assert b3["customer"] is None
    _assert_no_placeholder_text(b3)

    with get_conn() as conn:
        after_count = int(conn.execute("SELECT COUNT(*) AS c FROM customers").fetchone()["c"])
    assert after_count == before_count


def test_signal_creates_placeholder_and_syncs_cleanly(client: TestClient) -> None:
    start = client.post("/api/coach/start", json={"rep": "Priya"}).json()
    sid = start["session_id"]

    r1 = client.post(
        f"/api/coach/{sid}/reply",
        json={"message": "It's Mr. Arvind and he is."},
    )
    assert r1.status_code == 200
    b1 = r1.json()

    assert b1["customer"] is not None
    assert b1["customer"]["name"] == "Arvind"
    assert b1["customer"]["company"] == "Unnamed account"
    assert b1["deal"] is not None
    assert b1.get("synced", {}).get("ok") is True
    assert b1["slots"]["decision_maker"] is True
    assert b1["slots"]["decision_maker_name"] == "Arvind"
    _assert_no_placeholder_text(b1)
    # Placeholder still treated as no company -> asks which company while ask count < 2
    assert "company" in (b1.get("next_question") or "").lower()

    # Synced note in CRM must not leak "Unnamed account" or "New prospect"
    with get_conn() as conn:
        notes = conn.execute(
            "SELECT body FROM notes WHERE deal_id = ?",
            (int(b1["deal"]["id"]),),
        ).fetchall()
    assert notes
    for n in notes:
        low = (n["body"] or "").lower()
        assert "unnamed account" not in low
        assert "new prospect" not in low
        assert "arvind" in low


def test_placeholder_helpers_and_pick_next_question_never_say_unnamed_account(
    client: TestClient,
) -> None:
    _ = client
    ph_default = {"id": 1, "name": "New prospect", "company": "Unnamed account", "industry": "trading"}
    ph_named = {"id": 2, "name": "Arvind", "company": "Unnamed account", "industry": "trading"}
    real_contact_only = {"id": 3, "name": "Tata Power Contact", "company": "Tata Power", "industry": "trading"}
    real_full = {"id": 4, "name": "Meera Iyer", "company": "Lumina Interiors", "industry": "interior_design"}

    assert coach._is_placeholder_customer(ph_default) is True
    assert coach._is_placeholder_customer(ph_named) is True
    assert coach._is_placeholder_customer({"name": "", "company": ""}) is True
    assert coach._is_placeholder_customer(real_contact_only) is False
    assert coach._is_placeholder_name(real_contact_only["name"]) is True
    assert coach._is_placeholder_customer(real_full) is False

    # _init_slots must not back-fill industry or default stage from a placeholder
    init_slots = coach._init_slots(ph_default, None)
    assert init_slots["industry"] is None
    assert init_slots["stage"] is None

    # While ask_count('customer') < 2, placeholder is treated as no customer
    slot0, q0 = coach._pick_next_question(init_slots, ph_default, None, asked_slots={})
    assert slot0 == "customer"
    assert q0 and "unnamed account" not in q0.lower() and "new prospect" not in q0.lower()

    slot1, q1 = coach._pick_next_question(init_slots, ph_default, None, asked_slots={"customer": 1})
    assert slot1 == "customer"
    assert q1 and "company" in q1.lower()
    assert "unnamed account" not in q1.lower() and "new prospect" not in q1.lower()

    # Once customer slot has been asked twice, subsequent slots use "the contact"/"the account"
    slot_dm, q_dm = coach._pick_next_question(init_slots, ph_default, None, asked_slots={"customer": 2})
    assert slot_dm == "decision_maker"
    assert q_dm and "unnamed account" not in q_dm.lower() and "new prospect" not in q_dm.lower()
    assert "the account" in q_dm.lower()

    # Walk every remaining slot with the placeholder customer and verify zero placeholder leakage
    progression_slots: dict[str, Any] = dict(init_slots)
    asked: dict[str, int] = {"customer": 2}
    for _ in range(10):
        slot_k, q_txt = coach._pick_next_question(progression_slots, ph_default, None, asked_slots=asked)
        if slot_k is None:
            break
        assert q_txt is not None
        assert "unnamed account" not in q_txt.lower()
        assert "new prospect" not in q_txt.lower()
        asked[slot_k] = 2


def test_existing_placeholder_in_db_renames_when_company_given(client: TestClient) -> None:
    cid, did = _insert_placeholder_row(name="New prospect", company="Unnamed account", with_deal=True)

    start = client.post("/api/coach/start", json={"customer_id": cid, "rep": "Priya"}).json()
    sid = start["session_id"]
    _assert_no_placeholder_text(start)
    assert start["last_asked_slot"] == "customer"
    assert "company" in (start.get("next_question") or "").lower()

    # Even without trailing punctuation, giving the company updates the placeholder row in DB
    r1 = client.post(
        f"/api/coach/{sid}/reply",
        json={"message": "The company is Tata Power"},
    )
    assert r1.status_code == 200
    b1 = r1.json()
    _assert_no_placeholder_text(b1)
    assert b1["customer"]["id"] == cid
    assert b1["customer"]["company"] == "Tata Power"
    assert b1["customer"]["name"] == "Tata Power Contact"
    assert "Tata Power" in (b1["deal"]["title"] or "")
    assert "Unnamed account" not in (b1["deal"]["title"] or "")

    with get_conn() as conn:
        db_cust = row_to_dict(conn.execute("SELECT * FROM customers WHERE id = ?", (cid,)).fetchone())
        db_deal = row_to_dict(conn.execute("SELECT * FROM deals WHERE id = ?", (did,)).fetchone())
    assert db_cust is not None
    assert db_cust["company"] == "Tata Power"
    assert db_cust["name"] == "Tata Power Contact"
    assert db_deal is not None
    assert "Tata Power" in (db_deal["title"] or "")

    # Follow-up naming the decision maker updates the placeholder contact name to the real person
    r2 = client.post(
        f"/api/coach/{sid}/reply",
        json={"message": "It's Mr. Arvind and he is."},
    )
    assert r2.status_code == 200
    b2 = r2.json()
    _assert_no_placeholder_text(b2)
    assert b2["customer"]["company"] == "Tata Power"
    assert b2["customer"]["name"] == "Arvind"
    assert "which company" not in (b2.get("next_question") or "").lower()


def test_existing_named_placeholder_keeps_person_name_on_company_capture(
    client: TestClient,
) -> None:
    cid, _ = _insert_placeholder_row(name="Arvind", company="Unnamed account", with_deal=True)
    start = client.post("/api/coach/start", json={"customer_id": cid, "rep": "Priya"}).json()
    sid = start["session_id"]
    _assert_no_placeholder_text(start)
    assert start["last_asked_slot"] == "customer"

    r1 = client.post(
        f"/api/coach/{sid}/reply",
        json={"message": "The company is Tata Power."},
    )
    assert r1.status_code == 200
    b1 = r1.json()
    _assert_no_placeholder_text(b1)
    assert b1["customer"]["company"] == "Tata Power"
    assert b1["customer"]["name"] == "Arvind"
    assert "Tata Power" in (b1.get("next_question") or "")


def test_llm_output_scrubbed_of_placeholder_labels(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cid, _ = _insert_placeholder_row(name="New prospect", company="Unnamed account", with_deal=True)
    start = client.post("/api/coach/start", json={"customer_id": cid, "rep": "Priya"}).json()
    sid = start["session_id"]

    def leaky_llm(prompt: str, schema: Any) -> dict[str, Any]:
        _ = schema
        assert "Unnamed account" not in prompt
        assert "New prospect" not in prompt
        llm.set_last_engine("deepseek")
        return {
            "slot_updates": {"employees": 50},
            "reply": "Before we build the pitch, who signs off at Unnamed account — is it New prospect?",
            "next_question": "Who signs off at Unnamed account?",
            "talking_points": ["Confirm scope at Unnamed account."],
            "private_notes": "New prospect at Unnamed account has 50 staff.",
            "opening_line": "Hi New prospect, quick call about Unnamed account.",
        }

    monkeypatch.setattr(llm, "call_structured", leaky_llm)
    r1 = client.post(
        f"/api/coach/{sid}/reply",
        json={"message": "They have 50 employees in their operations team."},
    )
    assert r1.status_code == 200
    b1 = r1.json()
    _assert_no_placeholder_text(b1)
