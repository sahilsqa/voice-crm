"""Call preparation brief generator with SQLite snapshot caching."""

from __future__ import annotations

import json
from typing import Any

from app import llm
from app.db import get_conn, now_iso, row_to_dict, rows_to_dicts
from app.models import PrepBrief


def _snapshot_key(deal: dict[str, Any]) -> str:
    return (
        f"{deal.get('stage')}|{deal.get('amount')}|{deal.get('competitor')}|"
        f"{deal.get('touches')}|{deal.get('last_note')}"
    )


def get_cached_prep(deal_id: int) -> dict[str, Any] | None:
    with get_conn() as conn:
        deal = row_to_dict(conn.execute("SELECT * FROM deals WHERE id = ?", (deal_id,)).fetchone())
        if not deal:
            return None
        row = row_to_dict(
            conn.execute(
                "SELECT engine, payload, deal_snapshot FROM prep_briefs WHERE deal_id = ? ORDER BY id DESC LIMIT 1",
                (deal_id,),
            ).fetchone()
        )
        if not row or row.get("deal_snapshot") != _snapshot_key(deal):
            return None
        try:
            brief = json.loads(row["payload"])
            brief["engine"] = row.get("engine") or brief.get("engine") or "fallback"
            return brief
        except Exception:
            return None


def call_prep(deal_id: int, force_refresh: bool = False) -> dict[str, Any]:
    """Generate or retrieve cached call prep brief for a deal."""
    if not force_refresh:
        cached = get_cached_prep(deal_id)
        if cached:
            return cached

    with get_conn() as conn:
        deal = row_to_dict(conn.execute("SELECT * FROM deals WHERE id = ?", (deal_id,)).fetchone())
        if not deal:
            raise LookupError(f"Deal {deal_id} not found")

        customer = None
        if deal.get("customer_id"):
            customer = row_to_dict(
                conn.execute("SELECT * FROM customers WHERE id = ?", (deal["customer_id"],)).fetchone()
            )
        recent_notes = rows_to_dicts(
            conn.execute(
                "SELECT body, created_at FROM notes WHERE deal_id = ? ORDER BY id DESC LIMIT 3",
                (deal_id,),
            ).fetchall()
        )
        open_tasks = rows_to_dicts(
            conn.execute(
                "SELECT title, due_date FROM activities WHERE deal_id = ? AND status = 'open' ORDER BY id DESC LIMIT 3",
                (deal_id,),
            ).fetchall()
        )

    cust_name = (customer or {}).get("name") or "Customer"
    company = (customer or {}).get("company") or deal.get("title") or "Account"
    industry = ((customer or {}).get("industry") or "B2B").replace("_", " ")
    employees = (customer or {}).get("employees") or "unknown"
    title = (customer or {}).get("title") or "Decision Maker"
    notes_summary = " | ".join(n["body"] for n in recent_notes) if recent_notes else (deal.get("last_note") or "Initial outreach")
    tasks_summary = ", ".join(f"{t['title']} ({t.get('due_date') or 'no date'})" for t in open_tasks) or "None"

    prompt = f"""Prepare a concise B2B call prep brief for selling Mera.work (employee monitoring: attendance, timesheets, activity tracking) to the next customer.

CUSTOMER: {cust_name} ({title})
COMPANY: {company}
INDUSTRY: {industry} ({employees} staff)
STAGE: {deal.get('stage')}
AMOUNT: {deal.get('amount') or 15000}
COMPETITOR: {deal.get('competitor') or 'none'}
TOUCHES: {deal.get('touches') or 1}
RECENT_NOTES: {notes_summary}
OPEN_TASKS: {tasks_summary}

Requirements:
- `questions`: array of EXACTLY 3 sharp discovery/closing questions specific to this deal and stage.
- `offer`: 1-2 sentences positioning the commercial offer in INR.
- `likely_objection`: the single likeliest objection (mentioning competitor if active) and a 1-sentence counter.
- `opening_line`: natural, warm 1-sentence call opener referencing recent context.
- `checklist`: 3-4 short pre-call action items.
"""

    raw = llm.call_structured(prompt, PrepBrief)
    engine = llm.get_last_engine()
    parsed = PrepBrief.model_validate(raw)
    if len(parsed.questions) < 3:
        while len(parsed.questions) < 3:
            parsed.questions.append(f"What timeline does {company} have for going live?")
    elif len(parsed.questions) > 3:
        parsed.questions = parsed.questions[:3]

    result = parsed.model_dump()
    result["engine"] = engine

    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO prep_briefs (deal_id, engine, payload, deal_snapshot, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (deal_id, engine, json.dumps(result), _snapshot_key(deal), now_iso()),
        )

    return result
