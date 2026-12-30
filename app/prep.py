"""Call preparation brief generator with SQLite snapshot caching."""

from __future__ import annotations

import json
from typing import Any

from app import llm, profile as profile_mod
from app.db import get_conn, now_iso, row_to_dict, rows_to_dicts
from app.models import PrepBrief


def _snapshot_key(deal: dict[str, Any], profile_updated_at: str | None = None) -> str:
    return (
        f"{deal.get('stage')}|{deal.get('amount')}|{deal.get('competitor')}|"
        f"{deal.get('touches')}|{deal.get('last_note')}|{profile_updated_at or ''}"
    )


def get_cached_prep(
    deal_id: int,
    workspace_id: str | None = None,
) -> dict[str, Any] | None:
    with get_conn() as conn:
        if workspace_id is not None:
            deal = row_to_dict(
                conn.execute(
                    "SELECT * FROM deals WHERE id = ? AND workspace_id = ?",
                    (deal_id, workspace_id),
                ).fetchone()
            )
        else:
            deal = row_to_dict(
                conn.execute("SELECT * FROM deals WHERE id = ?", (deal_id,)).fetchone()
            )
        if not deal:
            return None
        eff_ws = workspace_id if workspace_id is not None else deal.get("workspace_id")
        prof_meta = profile_mod.get_profile_meta(eff_ws)
        if eff_ws is not None:
            row = row_to_dict(
                conn.execute(
                    "SELECT engine, payload, deal_snapshot FROM prep_briefs WHERE deal_id = ? AND workspace_id = ? ORDER BY id DESC LIMIT 1",
                    (deal_id, eff_ws),
                ).fetchone()
            )
        else:
            row = row_to_dict(
                conn.execute(
                    "SELECT engine, payload, deal_snapshot FROM prep_briefs WHERE deal_id = ? ORDER BY id DESC LIMIT 1",
                    (deal_id,),
                ).fetchone()
            )
        if not row or row.get("deal_snapshot") != _snapshot_key(deal, prof_meta.get("updated_at")):
            return None
        try:
            brief = json.loads(row["payload"])
            brief["engine"] = row.get("engine") or brief.get("engine") or "fallback"
            return brief
        except Exception:
            return None


def call_prep(
    deal_id: int,
    force_refresh: bool = False,
    workspace_id: str | None = None,
) -> dict[str, Any]:
    """Generate or retrieve cached call prep brief for a deal."""
    if not force_refresh:
        cached = get_cached_prep(deal_id, workspace_id=workspace_id)
        if cached:
            return cached

    with get_conn() as conn:
        if workspace_id is not None:
            deal = row_to_dict(
                conn.execute(
                    "SELECT * FROM deals WHERE id = ? AND workspace_id = ?",
                    (deal_id, workspace_id),
                ).fetchone()
            )
        else:
            deal = row_to_dict(
                conn.execute("SELECT * FROM deals WHERE id = ?", (deal_id,)).fetchone()
            )
        if not deal:
            raise LookupError(f"Deal {deal_id} not found")

        eff_ws = workspace_id if workspace_id is not None else deal.get("workspace_id")

        customer = None
        if deal.get("customer_id"):
            if eff_ws is not None:
                customer = row_to_dict(
                    conn.execute(
                        "SELECT * FROM customers WHERE id = ? AND workspace_id = ?",
                        (deal["customer_id"], eff_ws),
                    ).fetchone()
                )
            else:
                customer = row_to_dict(
                    conn.execute(
                        "SELECT * FROM customers WHERE id = ?",
                        (deal["customer_id"],),
                    ).fetchone()
                )
        if eff_ws is not None:
            recent_notes = rows_to_dicts(
                conn.execute(
                    "SELECT body, created_at FROM notes WHERE deal_id = ? AND workspace_id = ? ORDER BY id DESC LIMIT 3",
                    (deal_id, eff_ws),
                ).fetchall()
            )
            open_tasks = rows_to_dicts(
                conn.execute(
                    "SELECT title, due_date FROM activities WHERE deal_id = ? AND workspace_id = ? AND status = 'open' ORDER BY id DESC LIMIT 3",
                    (deal_id, eff_ws),
                ).fetchall()
            )
        else:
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

    prof_meta = profile_mod.get_profile_meta(eff_ws)
    prof = prof_meta["profile"]
    product_name = prof["product_name"]
    category = prof["category"]
    pricing_model = prof.get("pricing_model") or "Standard B2B plan"
    currency = prof.get("currency") or "INR"
    value_props = "; ".join(prof.get("value_props") or []) or "N/A"
    known_comps = ", ".join(prof.get("competitors") or []) or "None listed"

    prompt = f"""Prepare a concise B2B call prep brief for selling {product_name} ({category}) to the next customer.

PRODUCT: {product_name}
CATEGORY: {category}
PRICING_MODEL: {pricing_model}
VALUE_PROPS: {value_props}
KNOWN_COMPETITORS: {known_comps}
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
- `offer`: 1-2 sentences positioning the commercial offer in {currency}.
- `likely_objection`: the single likeliest objection (mentioning competitor if active) and a 1-sentence counter.
- `opening_line`: natural, warm 1-sentence call opener referencing recent context.
- `checklist`: 3-4 short pre-call action items.
"""

    with profile_mod.workspace_scope(eff_ws):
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
            INSERT INTO prep_briefs (deal_id, engine, payload, deal_snapshot, created_at, workspace_id)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (deal_id, engine, json.dumps(result), _snapshot_key(deal, prof_meta.get("updated_at")), now_iso(), eff_ws),
        )

    return result
