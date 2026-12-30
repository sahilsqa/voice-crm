"""Tests for deterministic STT transcript cleaning, honorific/filler stripping, and coach echo guard."""

from __future__ import annotations

from pathlib import Path
import re

import pytest
from fastapi.testclient import TestClient

from app import coach, llm, predict, stt, tts
from app.db import get_conn, now_iso, row_to_dict, rows_to_dicts
from app.main import app
from scripts.seed import seed_db
from scripts.train import train_and_save
from tests.auth_support import authenticate

ABLY_SOFT_UTTERANCE = (
    "Yeah, so I met uh Mr. Rakesh yesterday. uh He's interested in Mira work. He's from uh Ably Soft."
)
ABLY_SOFT_CLEAN = (
    "Yeah, so I met Mr. Rakesh yesterday. He's interested in Mira work. He's from Ably Soft."
)
MANISH_UTTERANCE = "uh, Mr. Manish is there and I have a meeting with him on this Friday."
MANISH_CLEAN = "Mr. Manish is there and I have a meeting with him on this Friday."

_FILLER_CHECK_RE = re.compile(r"\b(?:uh+|um+|uhm+|erm|hmm+|mhm)\b", re.IGNORECASE)


@pytest.fixture(scope="session", autouse=True)
def ensure_trained_model() -> None:
    if not predict.is_model_loaded():
        train_and_save()


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    db_file = tmp_path / "test_transcript_clean.db"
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


def test_clean_transcript_examples_idempotency_and_edge_cases() -> None:
    assert coach.clean_transcript is llm.clean_transcript

    cases = [
        (ABLY_SOFT_UTTERANCE, ABLY_SOFT_CLEAN),
        (MANISH_UTTERANCE, MANISH_CLEAN),
        ("Um, he he wants the the demo, um, by Friday.", "He wants the demo, by Friday."),
        ("He likes the demo.", "He likes the demo."),
        ("They like the demo.", "They like the demo."),
        ("We said yes, uh-huh.", "We said yes, uh-huh."),
        ("Uh-huh, we agreed on Friday.", "Uh-huh, we agreed on Friday."),
        ("We said yes, uh huh.", "We said yes, uh huh."),
        (
            "Basically, you know, they kind of want to want to see the demo.",
            "They want to see the demo.",
        ),
        (
            "He kind of wants to see the demo, I mean, tomorrow.",
            "He wants to see the demo, tomorrow.",
        ),
        (
            "What kind of plan do they need?",
            "What kind of plan do they need?",
        ),
        (
            "He wants a demo on Friday. He wants a demo on Friday.",
            "He wants a demo on Friday.",
        ),
        (
            "uh we need it live by next month",
            "We need it live by next month",
        ),
    ]

    for raw, expected in cases:
        cleaned = llm.clean_transcript(raw)
        assert cleaned == expected
        # Idempotency check
        assert llm.clean_transcript(cleaned) == cleaned

    for filler_only in ("", "   ", "um", "um…", "um...", "uh, um, hmm...", "ah, er, mhm?"):
        assert llm.clean_transcript(filler_only) == ""
        assert llm.clean_transcript(llm.clean_transcript(filler_only)) == ""


def test_name_and_company_extractors_strip_honorifics_and_fillers(
    client: TestClient,
) -> None:
    _ = client
    assert coach._extract_company_from_message("He's from uh Ably Soft.") == "Ably Soft"
    assert coach._extract_company_from_message("He is from Uh Ably Soft.") == "Ably Soft"
    assert coach._extract_person_name_from_message("I met uh Mr. Rakesh yesterday") == "Rakesh"
    assert coach._extract_person_name_from_message("Spoke with Mrs. Kavita Reddy today") == "Kavita Reddy"
    assert coach._extract_person_name_from_message("Met Ms. Pooja yesterday") == "Pooja"
    assert coach._extract_person_name_from_message("Met Shri Manish yesterday") == "Manish"
    assert coach._extract_person_name_from_message("Called Smt. Meera yesterday") == "Meera"
    assert coach._sanitize_person_name("Uh Mr") is None

    with get_conn() as conn:
        created = coach._try_create_prospect_from_message(
            conn,
            "Met Uh Mr at Uh Ably Soft yesterday.",
            rep="Priya",
        )
    assert created is not None
    assert created["company"] == "Ably Soft"
    assert created["name"] == "Ably Soft Contact"


def test_blank_session_ably_soft_and_manish_scripted_flow(client: TestClient) -> None:
    start = client.post("/api/coach/start", json={"rep": "Priya"}).json()
    sid = start["session_id"]
    assert start["customer"] is None

    r1 = client.post(
        f"/api/coach/{sid}/reply",
        json={"message": ABLY_SOFT_UTTERANCE},
    )
    assert r1.status_code == 200
    b1 = r1.json()

    rep_msgs_1 = [m["content"] for m in b1["messages"] if m["role"] == "rep"]
    assert rep_msgs_1 == [ABLY_SOFT_CLEAN]
    assert _FILLER_CHECK_RE.search(rep_msgs_1[0]) is None

    assert b1["customer"] is not None
    assert b1["customer"]["company"] == "Ably Soft"
    assert b1["customer"]["name"] == "Rakesh"

    r2 = client.post(
        f"/api/coach/{sid}/reply",
        json={"message": MANISH_UTTERANCE},
    )
    assert r2.status_code == 200
    b2 = r2.json()

    rep_msgs_2 = [m["content"] for m in b2["messages"] if m["role"] == "rep"]
    assert rep_msgs_2[-1] == MANISH_CLEAN
    assert all(_FILLER_CHECK_RE.search(m) is None for m in rep_msgs_2)
    assert b2["customer"]["company"] == "Ably Soft"
    assert b2["customer"]["name"] == "Rakesh"


def test_echo_guard_ignores_coach_question_then_accepts_real_answer(
    client: TestClient,
) -> None:
    start = client.post("/api/coach/start", json={"rep": "Priya"}).json()
    sid = start["session_id"]

    # Advance session so coach asks an account-specific question (e.g. employees / decision maker)
    s1 = client.post(
        f"/api/coach/{sid}/reply",
        json={
            "message": (
                "I met Rakesh yesterday. He's from Ably Soft, he is the owner and budget is 35000."
            )
        },
    ).json()
    prev_question = s1["next_question"]
    prev_full_coach = s1["messages"][-1]["content"]
    before_count = len(s1["messages"])
    assert prev_question is not None
    assert len(prev_question.split()) >= 4

    # 1. Reply with the exact previous coach question -> ignored as TTS echo
    echo_q = client.post(
        f"/api/coach/{sid}/reply",
        json={"message": prev_question},
    )
    assert echo_q.status_code == 200
    echo_body = echo_q.json()
    assert echo_body["ack_only"] is True
    assert echo_body["conversation_state"] == "listening_for_rep"
    assert len(echo_body["messages"]) == before_count

    # 2. Reply with the full last coach message (even wrapped in a filler) -> also ignored as echo
    echo_full = client.post(
        f"/api/coach/{sid}/reply",
        json={"message": f"uh, {prev_full_coach}"},
    )
    assert echo_full.status_code == 200
    echo_full_body = echo_full.json()
    assert echo_full_body["ack_only"] is True
    assert echo_full_body["conversation_state"] == "listening_for_rep"
    assert len(echo_full_body["messages"]) == before_count

    with get_conn() as conn:
        db_msg_count = int(
            conn.execute(
                "SELECT COUNT(*) AS c FROM coach_messages WHERE session_id = ?",
                (sid,),
            ).fetchone()["c"]
        )
    assert db_msg_count == before_count

    # 3. Normal short answer "150 employees." still works and updates employees slot
    normal = client.post(
        f"/api/coach/{sid}/reply",
        json={"message": "150 employees."},
    )
    assert normal.status_code == 200
    normal_body = normal.json()
    assert len(normal_body["messages"]) == before_count + 2
    assert normal_body["slots"]["employees"] == 150


def test_filler_only_message_skips_rep_row_and_returns_ack_only(
    client: TestClient,
) -> None:
    start = client.post("/api/coach/start", json={"customer_id": 4, "rep": "Priya"}).json()
    sid = start["session_id"]
    initial_count = len(start["messages"])

    for filler_msg in ("um…", "uh, um...", "hmm"):
        resp = client.post(f"/api/coach/{sid}/reply", json={"message": filler_msg})
        assert resp.status_code == 200
        body = resp.json()
        assert body["ack_only"] is True
        assert body["conversation_state"] == "listening_for_rep"
        assert len(body["messages"]) == initial_count

    with get_conn() as conn:
        rows = rows_to_dicts(
            conn.execute(
                "SELECT role, content FROM coach_messages WHERE session_id = ?",
                (sid,),
            ).fetchall()
        )
    assert len(rows) == initial_count
    assert all(r["role"] != "rep" for r in rows)


def test_sync_to_crm_strips_fillers_including_legacy_rep_rows(
    client: TestClient,
) -> None:
    start = client.post("/api/coach/start", json={"rep": "Priya"}).json()
    sid = start["session_id"]

    r1 = client.post(
        f"/api/coach/{sid}/reply",
        json={"message": ABLY_SOFT_UTTERANCE},
    ).json()
    cid = r1["customer"]["id"]

    # Inject a legacy rep row with raw fillers directly into SQLite (simulating older sessions)
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO coach_messages (session_id, role, content, payload, created_at)
            VALUES (?, 'rep', ?, NULL, ?)
            """,
            (
                sid,
                "uh, um, he also wants uh automated attendance reports by Friday.",
                now_iso(),
            ),
        )

    sync_resp = client.post(f"/api/coach/{sid}/sync-crm")
    assert sync_resp.status_code == 200
    sync_body = sync_resp.json()
    assert sync_body["ok"] is True
    note_id = sync_body["note_id"]

    with get_conn() as conn:
        note_row = row_to_dict(
            conn.execute("SELECT body, transcript FROM notes WHERE id = ?", (note_id,)).fetchone()
        )
    assert note_row is not None
    assert _FILLER_CHECK_RE.search(note_row["transcript"]) is None
    assert _FILLER_CHECK_RE.search(note_row["body"]) is None
    assert "automated attendance reports by Friday." in note_row["transcript"]

    overview = client.get("/api/crm/overview").json()
    cap = next(c for c in overview["voice_captures"] if c["id"] == sid)
    assert _FILLER_CHECK_RE.search(cap["transcript"]) is None
    cust_row = next(c for c in overview["customers"] if c["id"] == cid)
    assert cust_row["name"] == "Rakesh"
    assert cust_row["company"] == "Ably Soft"


def test_voice_endpoints_clean_stt_transcript(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1. /api/voice cleans stt.transcribe output before plan extraction and response
    monkeypatch.setattr(
        stt,
        "transcribe",
        lambda audio_bytes, mime="audio/webm": (
            "Um, met uh Mr. Rakesh at Acme Traders. uh He wants the ₹15,000 annual plan."
        ),
    )
    v_resp = client.post(
        "/api/voice",
        data={"rep": "Priya"},
        files={"audio": ("clip.webm", b"fake-webm", "audio/webm")},
    )
    assert v_resp.status_code == 200
    v_body = v_resp.json()
    assert v_body["transcript"] == "Met Mr. Rakesh at Acme Traders. He wants the ₹15,000 annual plan."
    assert v_body["plan"]["transcript"] == v_body["transcript"]
    assert _FILLER_CHECK_RE.search(v_body["transcript"]) is None

    # 2. /api/coach/{id}/voice returns cleaned transcript too
    start = client.post("/api/coach/start", json={"customer_id": 4, "rep": "Priya"}).json()
    sid = start["session_id"]
    monkeypatch.setattr(
        stt,
        "transcribe",
        lambda audio_bytes, mime="audio/webm": "Um, we we need it live, uh, by next month.",
    )
    monkeypatch.setattr(tts, "synthesize", lambda text, language=None: b"MP3")

    cv_resp = client.post(
        f"/api/coach/{sid}/voice",
        data={"rep": "Priya"},
        files={"audio": ("turn.webm", b"fake-webm", "audio/webm")},
    )
    assert cv_resp.status_code == 200
    cv_body = cv_resp.json()
    assert cv_body["transcript"] == "We need it live, by next month."
    assert cv_body["session"]["messages"][-2]["content"] == "We need it live, by next month."
