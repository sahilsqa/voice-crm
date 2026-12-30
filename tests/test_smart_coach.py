"""Comprehensive tests for Smart Coach (D1 account resolution, D2 slot extraction,
D3 asked_slots & question dedupe, D4 human tone, D5 full idempotent auto CRM sync).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app import coach, llm
from app.db import connect, get_conn, init_db, row_to_dict, rows_to_dicts
from app.main import app
from scripts.seed import seed_db
from scripts.train import train_and_save
from tests.auth_support import authenticate


@pytest.fixture(scope="session", autouse=True)
def ensure_trained_model() -> None:
    train_and_save()


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    db_file = tmp_path / "test_smart_coach.db"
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


def test_1_blank_session_resolves_account_role_and_fuzzy_matches_company(client: TestClient) -> None:
    """Scenario 1: Blank session links/creates Metalab Solutions + Manu ji + CEO and never loses account."""
    start = client.post("/api/coach/start", json={"rep": "Priya"}).json()
    sid = start["session_id"]
    assert start["customer"] is None

    r1 = client.post(
        f"/api/coach/{sid}/reply",
        json={"message": "I met Manu ji yesterday"},
    ).json()
    assert r1["customer"] is None

    r2 = client.post(
        f"/api/coach/{sid}/reply",
        json={"message": "He is from Metalab Solutions and he is the CEO."},
    ).json()
    assert r2["customer"] is not None
    assert "metalab" in (r2["customer"]["company"] or "").lower()
    assert r2["customer"]["name"] == "Manu ji"
    assert r2["slots"]["role"] == "CEO"
    assert r2["customer"]["title"] == "CEO"
    first_cid = r2["customer"]["id"]

    # Later turns never fall back to asking which company/customer is being called
    for msg in (
        "He wanted to monitor his employees.",
        "He has 150 employees and he is planning to go live next month.",
        "So we are going to get on a call this Friday, 11 a.m.",
    ):
        turn = client.post(f"/api/coach/{sid}/reply", json={"message": msg}).json()
        assert turn["customer"] is not None
        assert turn["customer"]["id"] == first_cid
        nq = (turn.get("next_question") or "").lower()
        assert "which company" not in nq
        assert "which customer" not in nq
        assert "which company" not in turn["messages"][-1]["content"].lower()

    # Fuzzy company match ("meta labs solutions" ≈ "metalab solutions") + trailing verb trimming
    start2 = client.post("/api/coach/start", json={"rep": "Priya"}).json()
    sid2 = start2["session_id"]
    client.post(f"/api/coach/{sid2}/reply", json={"message": "spoke to manuj."})
    fuzzy = client.post(
        f"/api/coach/{sid2}/reply",
        json={"message": "His company is meta labs solutions is a private limited."},
    ).json()
    assert fuzzy["customer"] is not None
    assert fuzzy["customer"]["id"] == first_cid


def test_2_predicate_decision_maker_sets_true_and_never_reasks(client: TestClient) -> None:
    """Scenario 2: 'He is the decision maker.' sets decision_maker=True and suppresses DM questions."""
    start = client.post("/api/coach/start", json={"rep": "Priya"}).json()
    sid = start["session_id"]
    client.post(
        f"/api/coach/{sid}/reply",
        json={"message": "Met Manuj at Apex Tech Labs yesterday."},
    )

    resp = client.post(
        f"/api/coach/{sid}/reply",
        json={"message": "He is the decision maker."},
    ).json()
    assert resp["slots"]["decision_maker"] is True

    for follow in (
        "He has 80 employees and wants to go live next month.",
        "Budget is about 40000.",
    ):
        nxt = client.post(f"/api/coach/{sid}/reply", json={"message": follow}).json()
        nq = (nxt.get("next_question") or "").lower()
        assert "decision maker" not in nq
        assert "signs off" not in nq
        assert "purchase decision" not in nq


def test_3_monitoring_pain_captured_without_explicit_pain_keyword(client: TestClient) -> None:
    """Scenario 3: 'He wanted to monitor his employees.' fills pain slot and never asks pain question."""
    start = client.post("/api/coach/start", json={"customer_id": 4, "rep": "Priya"}).json()
    sid = start["session_id"]

    r1 = client.post(
        f"/api/coach/{sid}/reply",
        json={"message": "He wanted to monitor his employees."},
    ).json()
    assert r1["slots"]["pain"] is not None
    assert "monitor his employees" in r1["slots"]["pain"].lower()
    assert len(r1["slots"]["pain"]) <= 140

    # Follow-up covert refinement + timeline fill -> pain question is never asked
    r2 = client.post(
        f"/api/coach/{sid}/reply",
        json={"message": "But he don't want to tell them that they are being monitored."},
    ).json()
    nq2 = (r2.get("next_question") or "").lower()
    assert "bottleneck" not in nq2
    assert "pain" not in nq2

    r3 = client.post(
        f"/api/coach/{sid}/reply",
        json={"message": "They plan to go live next month."},
    ).json()
    assert r3["next_question"] is None


def test_4_context_aware_decision_maker_answer_manuj_only(client: TestClient) -> None:
    """Scenario 4: 'Manuj only.' right after a decision-maker question sets decision_maker=True."""
    start = client.post("/api/coach/start", json={"rep": "Priya"}).json()
    sid = start["session_id"]

    # Link a new account without stating role/decision-maker -> coach asks decision_maker next
    linked = client.post(
        f"/api/coach/{sid}/reply",
        json={"message": "Met Manuj at Orbit Systems yesterday."},
    ).json()
    assert linked["customer"] is not None
    assert linked["slots"]["decision_maker"] is None
    assert linked["last_asked_slot"] == "decision_maker"

    ans = client.post(
        f"/api/coach/{sid}/reply",
        json={"message": "Manuj only."},
    ).json()
    assert ans["slots"]["decision_maker"] is True
    assert ans["last_asked_slot"] != "decision_maker"

    # Also verify negative context-aware answer on another session
    start_neg = client.post("/api/coach/start", json={"rep": "Priya"}).json()
    sid_neg = start_neg["session_id"]
    linked_neg = client.post(
        f"/api/coach/{sid_neg}/reply",
        json={"message": "Met Rahul at Horizon Systems yesterday."},
    ).json()
    assert linked_neg["last_asked_slot"] == "decision_maker"

    neg = client.post(
        f"/api/coach/{sid_neg}/reply",
        json={"message": "Need to check with his partner."},
    ).json()
    assert neg["slots"]["decision_maker"] is False


def test_5_employees_numeric_and_timeline_extracted(client: TestClient) -> None:
    """Scenario 5: 'He has 150 employees and he is planning to go live next month.' -> employees=150, timeline."""
    start = client.post("/api/coach/start", json={"rep": "Priya"}).json()
    sid = start["session_id"]
    client.post(
        f"/api/coach/{sid}/reply",
        json={"message": "He is from Metalab Solutions and he is the CEO."},
    )

    resp = client.post(
        f"/api/coach/{sid}/reply",
        json={"message": "He has 150 employees and he is planning to go live next month."},
    ).json()
    assert resp["slots"]["employees"] == 150
    assert isinstance(resp["slots"]["employees"], int)
    assert resp["slots"]["timeline"] is not None
    assert "next month" in resp["slots"]["timeline"].lower()


def test_6_rate_budget_leaves_amount_unset_until_total_given(client: TestClient) -> None:
    """Scenario 6: '200 INR per employee' sets budget text only; 'About 35000.' then sets amount=35000."""
    start = client.post("/api/coach/start", json={"rep": "Priya"}).json()
    sid = start["session_id"]
    client.post(
        f"/api/coach/{sid}/reply",
        json={"message": "He is from Metalab Solutions and he is the CEO."},
    )

    r_rate = client.post(
        f"/api/coach/{sid}/reply",
        json={"message": "He is the decision maker and he has a budget of 200 INR per employee."},
    ).json()
    assert r_rate["slots"]["budget"] is not None
    assert "200" in r_rate["slots"]["budget"]
    assert "per employee" in r_rate["slots"]["budget"].lower()
    assert r_rate["slots"]["amount"] is None
    # Next question asks for total amount
    assert "total" in (r_rate["next_question"] or "").lower() or "amount" in (r_rate["next_question"] or "").lower()
    # Deal amount in CRM must NOT store the per-employee rate 200
    assert (r_rate["deal"]["amount"] or 0) != 200

    r_tot = client.post(
        f"/api/coach/{sid}/reply",
        json={"message": "About 35000."},
    ).json()
    assert r_tot["slots"]["amount"] == 35000
    assert "200" in (r_tot["slots"]["budget"] or "")
    assert r_tot["deal"]["amount"] == 35000


def test_7_human_tone_no_noted_and_no_consecutive_duplicate_replies(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Scenario 7: Multi-turn script never starts with 'Noted', never contains 'noted', and never repeats replies."""
    start = client.post("/api/coach/start", json={"rep": "Priya"}).json()
    sid = start["session_id"]

    script = [
        "Hey, so I met Manu ji yesterday.",
        "Manuj.",
        "He is from Metalab Solutions and he is the CEO.",
        "He wanted to monitor his employees.",
        "But he don't want to tell them that they are being monitored.",
        "He has 150 employees and he is planning to go live next month.",
        "He has a budget of 200 INR per employee.",
        "About 35000.",
        "They are in IT.",
        "budget is 35000",  # continuing ack-only turn
        "and also",  # second continuing ack-only turn
        "So we are going to get on a call this Friday, 11 a.m.",
    ]

    last_Payload: dict[str, Any] = start
    for utterance in script:
        last_Payload = client.post(f"/api/coach/{sid}/reply", json={"message": utterance}).json()

    coach_msgs = [m["content"] for m in last_Payload["messages"] if m["role"] == "coach"]
    assert len(coach_msgs) == len(script) + 1
    for idx, text in enumerate(coach_msgs):
        assert not text.lower().startswith("noted"), f"Turn {idx} started with Noted: {text}"
        assert "noted" not in text.lower(), f"Turn {idx} used word 'noted': {text}"
        if idx > 0:
            prev_norm = " ".join(coach_msgs[idx - 1].lower().split())
            curr_norm = " ".join(text.lower().split())
            assert curr_norm != prev_norm, f"Turn {idx} duplicated previous reply: {text}"

    # Post-check also strips 'Noted' if an external LLM returns it
    def fake_noted_llm(prompt: str, schema: Any) -> dict[str, Any]:
        llm.set_last_engine("deepseek")
        return {
            "slot_updates": {},
            "reply": "Noted — commercials on Friday. Is any competitor in play?",
            "next_question": "Is any competitor in play?",
            "talking_points": ["Confirm scope."],
            "private_notes": "Good progress.",
            "opening_line": "Hi Manuj, quick commercial walkthrough.",
        }

    monkeypatch.setattr(llm, "call_structured", fake_noted_llm)
    post_checked = client.post(
        f"/api/coach/{sid}/reply",
        json={"message": "And we'll discuss the commercial agreement."},
    ).json()
    latest_coach = post_checked["messages"][-1]["content"]
    assert not latest_coach.lower().startswith("noted")
    assert "noted" not in latest_coach.lower()


def test_8_asked_slots_persisted_and_skips_after_two_asks_and_migration(
    client: TestClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Scenario 8: asked_slots persists across reloads; a 2-ask unanswered slot is skipped on the 3rd turn."""
    # Verify idempotent _ensure_column migration on a legacy coach_sessions schema
    legacy_db = tmp_path / "legacy_schema.db"
    conn = connect(legacy_db)
    conn.execute(
        """
        CREATE TABLE coach_sessions (
            id TEXT PRIMARY KEY,
            customer_id INT,
            deal_id INT,
            rep TEXT,
            slots TEXT,
            last_probability REAL,
            scheduled TEXT,
            created_at TEXT,
            updated_at TEXT
        )
        """
    )
    conn.commit()
    conn.close()
    init_db(legacy_db)
    with get_conn(legacy_db) as check_conn:
        cols = {r["name"] for r in check_conn.execute("PRAGMA table_info(coach_sessions)").fetchall()}
    assert {"asked_slots", "last_asked_slot", "synced_state"}.issubset(cols)

    # Customer 4 only misses 'timeline' (1st) and 'pain' (2nd)
    start = client.post("/api/coach/start", json={"customer_id": 4, "rep": "Priya"}).json()
    sid = start["session_id"]
    assert start["asked_slots"].get("timeline") == 1
    q1 = start["next_question"]
    assert q1 is not None

    # Turn 1: rep gives vague comment that does NOT answer timeline -> timeline asked 2nd time (rephrased)
    t1 = client.post(
        f"/api/coach/{sid}/reply",
        json={"message": "We had a quick introductory chat with their operations team."},
    ).json()
    assert t1["asked_slots"].get("timeline") == 2
    q2 = t1["next_question"]
    assert q2 is not None
    assert coach._normalize_question(q2) != coach._normalize_question(q1)

    # Reload session and verify asked_slots persistence
    reloaded = client.get(f"/api/coach/{sid}").json()
    assert reloaded["asked_slots"].get("timeline") == 2

    # Turn 2: still no timeline -> 'timeline' (ask count == 2) MUST be skipped in favour of 'pain'
    t2 = client.post(
        f"/api/coach/{sid}/reply",
        json={"message": "They were friendly during our brief visit."},
    ).json()
    assert t2["asked_slots"].get("timeline") == 2
    assert t2["asked_slots"].get("pain") == 1
    assert t2["last_asked_slot"] == "pain"
    q3 = (t2["next_question"] or "").lower()
    assert "bottleneck" in q3 or "tracking" in q3 or "monitoring" in q3

    # Also verify duplicate LLM next_question is replaced
    def dup_llm(prompt: str, schema: Any) -> dict[str, Any]:
        llm.set_last_engine("deepseek")
        return {
            "slot_updates": {},
            "reply": f"Right, helpful context. {q1}",
            "next_question": q1,  # already asked on start_session!
            "talking_points": ["Focus on tracking pain."],
            "private_notes": "Follow up soon.",
            "opening_line": "Hi S. Kumar, quick check-in.",
        }

    monkeypatch.setattr(llm, "call_structured", dup_llm)
    t3 = client.post(
        f"/api/coach/{sid}/reply",
        json={"message": "Still gathering more context from their floor supervisor."},
    ).json()
    assert coach._normalize_question(t3["next_question"]) != coach._normalize_question(q1)


def test_9_full_crm_sync_writes_customer_deal_note_activity_idempotently(client: TestClient) -> None:
    """Scenario 9: Full transcript syncs customer (CEO, IT, 150), deal (35000, DM=1, Friday), full note, activity."""
    start = client.post("/api/coach/start", json={"rep": "Priya"}).json()
    sid = start["session_id"]

    turns = [
        "Hey, so I met Manu ji yesterday.",
        "He is from Metalab Solutions and he is the CEO.",
        "He wanted to monitor his employees.",
        "But he don't want to tell them that they are being monitored.",
        "He has 150 employees and he is planning to go live next month.",
        "He is the decision maker and he has a budget of 200 INR per employee.",
        "About 35000.",
        "They are in IT.",
        "So we are going to get on a call this Friday, 11 a.m.",
        "And we'll discuss the commercial agreement.",
    ]
    for msg in turns:
        resp = client.post(f"/api/coach/{sid}/reply", json={"message": msg})
        assert resp.status_code == 200

    sync1 = client.post(f"/api/coach/{sid}/sync-crm")
    assert sync1.status_code == 200
    s1 = sync1.json()
    assert s1["ok"] is True
    cid = s1["customer_id"]
    did = s1["deal_id"]
    nid = s1["note_id"]
    aid = s1["activity_id"]
    assert isinstance(aid, int)

    with get_conn() as conn:
        cust = row_to_dict(conn.execute("SELECT * FROM customers WHERE id = ?", (cid,)).fetchone())
        deal = row_to_dict(conn.execute("SELECT * FROM deals WHERE id = ?", (did,)).fetchone())
        notes_before = rows_to_dicts(conn.execute("SELECT * FROM notes WHERE customer_id = ?", (cid,)).fetchall())
        acts_before = rows_to_dicts(conn.execute("SELECT * FROM activities WHERE deal_id = ?", (did,)).fetchall())

    assert cust is not None
    assert cust["title"] == "CEO"
    assert "it" in (cust["industry"] or "").lower()
    assert cust["employees"] == 150

    assert deal is not None
    assert deal["amount"] == 35000
    assert deal["decision_maker"] == 1
    assert "friday" in (deal["next_step"] or "").lower()

    assert len(notes_before) == 1
    note_body = notes_before[0]["body"]
    assert "monitor" in note_body.lower()
    assert "next month" in note_body.lower()
    assert "150" in note_body
    assert "35,000" in note_body
    assert "200" in note_body
    assert "friday" in note_body.lower()
    assert "private notes:" in note_body.lower()

    assert len(acts_before) == 1
    assert "friday" in acts_before[0]["title"].lower()

    # Calling sync again is idempotent: updates the same note_id without inserting a second note or activity
    sync2 = client.post(f"/api/coach/{sid}/sync-crm")
    assert sync2.status_code == 200
    s2 = sync2.json()
    assert s2["note_id"] == nid
    assert s2["activity_id"] == aid

    with get_conn() as conn:
        notes_after = rows_to_dicts(conn.execute("SELECT * FROM notes WHERE customer_id = ?", (cid,)).fetchall())
        acts_after = rows_to_dicts(conn.execute("SELECT * FROM activities WHERE deal_id = ?", (did,)).fetchall())
    assert len(notes_after) == 1
    assert len(acts_after) == 1


def test_10_auto_sync_on_brief_complete_and_no_duplicate_note_on_later_reply(client: TestClient) -> None:
    """Scenario 10: Reaching brief_complete auto-syncs (synced.ok == True), and later no-new-slot turn adds no note."""
    # Customer 4 only lacks timeline and pain
    start = client.post("/api/coach/start", json={"customer_id": 4, "rep": "Priya"}).json()
    sid = start["session_id"]
    did = start["deal"]["id"]

    with get_conn() as conn:
        initial_note_cnt = int(
            conn.execute("SELECT COUNT(*) AS c FROM notes WHERE deal_id = ?", (did,)).fetchone()["c"]
        )

    r1 = client.post(
        f"/api/coach/{sid}/reply",
        json={"message": "We need Mera.work live by next month."},
    ).json()
    assert r1["conversation_state"] == "ready_for_question"

    r2 = client.post(
        f"/api/coach/{sid}/reply",
        json={"message": "Their main bottleneck is tracking attendance across two factory shifts."},
    ).json()
    assert r2["conversation_state"] == "brief_complete"
    assert r2.get("synced") is not None
    assert r2["synced"]["ok"] is True
    first_note_id = r2["synced"]["note_id"]
    assert isinstance(first_note_id, int)

    with get_conn() as conn:
        after_complete_cnt = int(
            conn.execute("SELECT COUNT(*) AS c FROM notes WHERE deal_id = ?", (did,)).fetchone()["c"]
        )
    assert after_complete_cnt == initial_note_cnt + 1

    # Later reply with no new slots must not create another note
    r3 = client.post(
        f"/api/coach/{sid}/reply",
        json={"message": "Sounds good, I will give him a ring shortly."},
    ).json()
    with get_conn() as conn:
        after_followup_cnt = int(
            conn.execute("SELECT COUNT(*) AS c FROM notes WHERE deal_id = ?", (did,)).fetchone()["c"]
        )
    assert after_followup_cnt == after_complete_cnt
    if r3.get("synced"):
        assert r3["synced"]["note_id"] == first_note_id
