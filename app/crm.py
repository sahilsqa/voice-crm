"""Transactional CRM writes (confirm/cancel plan) and read queries (deals, customers, stats)."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any

from app import enrich as enrich_mod
from app import llm, predict, prep, profile as profile_mod
from app.config import STAGES
from app.db import get_conn, now_iso, row_to_dict, rows_to_dicts


def _add_30_minutes(start_iso: str) -> str:
    clean = start_iso.strip()
    for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M"):
        try:
            dt = datetime.strptime(clean[:19], fmt)
            return (dt + timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M")
        except ValueError:
            continue
    try:
        dt = datetime.fromisoformat(clean)
        return (dt + timedelta(minutes=30)).isoformat(timespec="minutes")
    except ValueError:
        return clean


def apply_plan(
    plan_id: str,
    customer_id: int | None = None,
    overrides: dict[str, Any] | None = None,
    workspace_id: str | None = None,
) -> dict[str, Any]:
    """Transactionally write a pending plan to customers, deals, notes, activities, and events."""
    with get_conn() as conn:
        if workspace_id is not None:
            plan_row = row_to_dict(
                conn.execute(
                    "SELECT * FROM plans WHERE id = ? AND workspace_id = ?",
                    (plan_id, workspace_id),
                ).fetchone()
            )
        else:
            plan_row = row_to_dict(
                conn.execute("SELECT * FROM plans WHERE id = ?", (plan_id,)).fetchone()
            )
        if not plan_row:
            raise LookupError(f"Plan {plan_id} not found")

        eff_ws = workspace_id if workspace_id is not None else plan_row.get("workspace_id")
        payload: dict[str, Any] = json.loads(plan_row["payload"])

        # Idempotent re-confirm returns identical receipt with already=True
        if plan_row["status"] == "confirmed":
            saved_receipt = dict(payload.get("receipt") or {})
            saved_receipt["ok"] = True
            saved_receipt["already"] = True
            return saved_receipt

        if plan_row["status"] == "cancelled":
            raise ValueError("Cannot confirm a cancelled plan.")

        # Apply inline UI overrides if provided
        ov = overrides or {}
        if ov.get("deal") is not None:
            merged_deal = dict(payload.get("deal") or {})
            for k, v in ov["deal"].items():
                if v is not None or k in ("competitor", "amount"):
                    merged_deal[k] = v
            payload["deal"] = merged_deal
        if ov.get("note") is not None:
            payload["note"] = ov["note"]
        if ov.get("tasks") is not None:
            payload["tasks"] = ov["tasks"]
        if "meeting" in ov and ov["meeting"] is not None:
            payload["meeting"] = ov["meeting"]

        cust_block = payload.get("customer") or {}
        extracted_cust = cust_block.get("extracted") or {}
        match_obj = cust_block.get("match")

        resolved_cid: int | None = customer_id
        if resolved_cid is None and match_obj:
            resolved_cid = int(match_obj["customer_id"])

        if resolved_cid is None and cust_block.get("needs_customer_choice"):
            raise ValueError("Multiple customers matched; please select customer_id before confirming.")

        ts = now_iso()
        rep = plan_row.get("rep") or payload.get("rep") or "Priya"
        written: list[str] = []

        # 1. Customer upsert (fill blanks or create new)
        cust_row: dict[str, Any] | None = None
        if resolved_cid is not None:
            if eff_ws is not None:
                cust_row = row_to_dict(
                    conn.execute(
                        "SELECT * FROM customers WHERE id = ? AND workspace_id = ?",
                        (resolved_cid, eff_ws),
                    ).fetchone()
                )
            else:
                cust_row = row_to_dict(
                    conn.execute("SELECT * FROM customers WHERE id = ?", (resolved_cid,)).fetchone()
                )
            if not cust_row:
                raise LookupError(f"Customer {resolved_cid} not found")
            new_company = cust_row.get("company") or extracted_cust.get("company")
            new_phone = cust_row.get("phone") or extracted_cust.get("phone")
            new_email = cust_row.get("email") or extracted_cust.get("email")
            if eff_ws is not None:
                conn.execute(
                    "UPDATE customers SET company = ?, phone = ?, email = ? WHERE id = ? AND workspace_id = ?",
                    (new_company, new_phone, new_email, resolved_cid, eff_ws),
                )
            else:
                conn.execute(
                    "UPDATE customers SET company = ?, phone = ?, email = ? WHERE id = ?",
                    (new_company, new_phone, new_email, resolved_cid),
                )
            cust_row["company"] = new_company
            cust_row["phone"] = new_phone
            cust_row["email"] = new_email
        else:
            new_name = extracted_cust.get("name") or extracted_cust.get("company") or "New Prospect"
            new_company = extracted_cust.get("company") or f"{new_name} Account"
            cur = conn.execute(
                """
                INSERT INTO customers (
                    name, company, domain, email, phone, city,
                    industry, employees, revenue_inr, seniority, title,
                    owner_rep, source, created_at, workspace_id
                ) VALUES (?, ?, NULL, ?, ?, NULL, 'trading', 25, NULL, 'owner', 'Contact', ?, 'voice_note', ?, ?)
                """,
                (
                    new_name,
                    new_company,
                    extracted_cust.get("email"),
                    extracted_cust.get("phone"),
                    rep,
                    ts,
                    eff_ws,
                ),
            )
            resolved_cid = int(cur.lastrowid)
            cust_row = row_to_dict(
                conn.execute("SELECT * FROM customers WHERE id = ?", (resolved_cid,)).fetchone()
            )
            written.append(f"Customer created: {new_name} ({new_company})")

        # 2. Deal update or insert
        deal_block = payload.get("deal") or {}
        target_stage = (deal_block.get("stage") or "qualified").strip().lower()
        if target_stage not in STAGES:
            target_stage = "qualified"

        existing_deal: dict[str, Any] | None = None
        plan_deal_id = payload.get("deal_id")
        if plan_deal_id:
            if eff_ws is not None:
                cand_deal = row_to_dict(
                    conn.execute(
                        "SELECT * FROM deals WHERE id = ? AND workspace_id = ?",
                        (int(plan_deal_id), eff_ws),
                    ).fetchone()
                )
            else:
                cand_deal = row_to_dict(
                    conn.execute("SELECT * FROM deals WHERE id = ?", (int(plan_deal_id),)).fetchone()
                )
            if cand_deal and int(cand_deal["customer_id"]) == resolved_cid:
                existing_deal = cand_deal

        if existing_deal is None:
            if eff_ws is not None:
                existing_deal = row_to_dict(
                    conn.execute(
                        "SELECT * FROM deals WHERE customer_id = ? AND workspace_id = ? AND won IS NULL ORDER BY id DESC LIMIT 1",
                        (resolved_cid, eff_ws),
                    ).fetchone()
                )
            else:
                existing_deal = row_to_dict(
                    conn.execute(
                        "SELECT * FROM deals WHERE customer_id = ? AND won IS NULL ORDER BY id DESC LIMIT 1",
                        (resolved_cid,),
                    ).fetchone()
                )

        tasks_list = [t for t in (payload.get("tasks") or []) if t.get("title")]
        meeting_obj = payload.get("meeting")
        note_body = (payload.get("note") or plan_row["transcript"]).strip()
        next_step = (
            tasks_list[0]["title"]
            if tasks_list
            else (meeting_obj.get("title") if meeting_obj else None)
        )
        signals = payload.get("signals") or {}
        won_val = 1 if target_stage == "won" else (0 if target_stage == "lost" else None)
        closed_at = ts if won_val is not None else None

        if existing_deal:
            deal_id = int(existing_deal["id"])
            stage_before = existing_deal.get("stage")
            stage_after = target_stage
            new_amount = (
                int(deal_block["amount"])
                if deal_block.get("amount") is not None
                else (existing_deal.get("amount") or 0)
            )
            new_title = deal_block.get("product") or existing_deal.get("title") or "B2B Deal"
            new_comp = (
                deal_block.get("competitor")
                if deal_block.get("competitor")
                else existing_deal.get("competitor")
            )
            new_touches = int(existing_deal.get("touches") or 1) + 1
            new_dm = 1 if (signals.get("decision_maker") or existing_deal.get("decision_maker")) else 0
            if eff_ws is not None:
                conn.execute(
                    """
                    UPDATE deals
                    SET title = ?, stage = ?, amount = ?, competitor = ?,
                        touches = ?, decision_maker = ?, won = ?, closed_at = ?,
                        next_step = ?, last_note = ?
                    WHERE id = ? AND workspace_id = ?
                    """,
                    (
                        new_title,
                        stage_after,
                        new_amount,
                        new_comp,
                        new_touches,
                        new_dm,
                        won_val,
                        closed_at,
                        next_step or existing_deal.get("next_step"),
                        note_body,
                        deal_id,
                        eff_ws,
                    ),
                )
            else:
                conn.execute(
                    """
                    UPDATE deals
                    SET title = ?, stage = ?, amount = ?, competitor = ?,
                        touches = ?, decision_maker = ?, won = ?, closed_at = ?,
                        next_step = ?, last_note = ?
                    WHERE id = ?
                    """,
                    (
                        new_title,
                        stage_after,
                        new_amount,
                        new_comp,
                        new_touches,
                        new_dm,
                        won_val,
                        closed_at,
                        next_step or existing_deal.get("next_step"),
                        note_body,
                        deal_id,
                    ),
                )
        else:
            stage_before = None
            stage_after = target_stage
            new_amount = int(deal_block["amount"]) if deal_block.get("amount") is not None else 0
            comp_label = (cust_row or {}).get("company") or (cust_row or {}).get("name") or "Account"
            prof = profile_mod.get_profile(eff_ws)
            new_title = deal_block.get("product") or profile_mod.format_deal_title(comp_label, prof)
            deal_currency = prof.get("currency") or "INR"
            new_dm = 1 if signals.get("decision_maker") else 0
            cur = conn.execute(
                """
                INSERT INTO deals (
                    customer_id, title, stage, amount, currency,
                    competitor, source, touches, reply_latency_hours,
                    decision_maker, won, closed_at, created_at,
                    next_step, last_note, workspace_id
                ) VALUES (?, ?, ?, ?, ?, ?, 'voice_note', 1, 8.0, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    resolved_cid,
                    new_title,
                    stage_after,
                    new_amount,
                    deal_currency,
                    deal_block.get("competitor"),
                    new_dm,
                    won_val,
                    closed_at,
                    ts,
                    next_step,
                    note_body,
                    eff_ws,
                ),
            )
            deal_id = int(cur.lastrowid)

        if stage_before and stage_before != stage_after:
            written.append(f"Deal #{deal_id}: {stage_before} -> {stage_after}")
        else:
            written.append(f"Deal #{deal_id} -> {stage_after}")

        # 3. Note row
        cur_note = conn.execute(
            """
            INSERT INTO notes (customer_id, deal_id, rep, body, transcript, created_at, workspace_id)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (resolved_cid, deal_id, rep, note_body, plan_row["transcript"], ts, eff_ws),
        )
        note_id = int(cur_note.lastrowid)
        written.append("Note added")

        # 4. Tasks -> activities
        activity_ids: list[int] = []
        for task in tasks_list:
            t_title = task["title"].strip()
            t_due = task.get("due")
            cur_act = conn.execute(
                """
                INSERT INTO activities (deal_id, customer_id, title, due_date, status, created_at, workspace_id)
                VALUES (?, ?, ?, ?, 'open', ?, ?)
                """,
                (deal_id, resolved_cid, t_title, t_due, ts, eff_ws),
            )
            activity_ids.append(int(cur_act.lastrowid))
            written.append(f"Task: {t_title}" + (f" (due {t_due})" if t_due else ""))

        # 5. Meeting -> events
        event_id: int | None = None
        if meeting_obj and meeting_obj.get("title") and meeting_obj.get("start"):
            m_title = meeting_obj["title"].strip()
            m_start = meeting_obj["start"].strip()
            m_end = _add_30_minutes(m_start)
            attendees_raw = meeting_obj.get("attendees") or []
            attendees_str = (
                ", ".join(str(a) for a in attendees_raw)
                if isinstance(attendees_raw, list)
                else str(attendees_raw)
            )
            cur_ev = conn.execute(
                """
                INSERT INTO events (deal_id, title, start_at, end_at, attendees, created_at, workspace_id)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (deal_id, m_title, m_start, m_end, attendees_str, ts, eff_ws),
            )
            event_id = int(cur_ev.lastrowid)
            written.append(f"Meeting: {m_title} ({m_start})")

        # 6. Re-score conversion prediction with updated deal state
        predict.score(deal_id, persist=True, conn=conn, workspace_id=eff_ws)

        receipt = {
            "ok": True,
            "already": False,
            "customer_id": resolved_cid,
            "deal_id": deal_id,
            "stage_before": stage_before,
            "stage_after": stage_after,
            "note_id": note_id,
            "activity_ids": activity_ids,
            "event_id": event_id,
            "written": written,
        }
        payload["status"] = "confirmed"
        payload["receipt"] = receipt

        if eff_ws is not None:
            conn.execute(
                "UPDATE plans SET status = 'confirmed', confirmed_at = ?, payload = ? WHERE id = ? AND workspace_id = ?",
                (ts, json.dumps(payload), plan_id, eff_ws),
            )
        else:
            conn.execute(
                "UPDATE plans SET status = 'confirmed', confirmed_at = ?, payload = ? WHERE id = ?",
                (ts, json.dumps(payload), plan_id),
            )
        return receipt


def cancel_plan(plan_id: str, workspace_id: str | None = None) -> dict[str, Any]:
    with get_conn() as conn:
        if workspace_id is not None:
            row = row_to_dict(
                conn.execute(
                    "SELECT * FROM plans WHERE id = ? AND workspace_id = ?",
                    (plan_id, workspace_id),
                ).fetchone()
            )
        else:
            row = row_to_dict(conn.execute("SELECT * FROM plans WHERE id = ?", (plan_id,)).fetchone())
        if not row:
            raise LookupError(f"Plan {plan_id} not found")
        if row["status"] == "confirmed":
            raise ValueError("Cannot cancel an already confirmed plan.")
        payload = json.loads(row["payload"])
        payload["status"] = "cancelled"
        if workspace_id is not None:
            conn.execute(
                "UPDATE plans SET status = 'cancelled', payload = ? WHERE id = ? AND workspace_id = ?",
                (json.dumps(payload), plan_id, workspace_id),
            )
        else:
            conn.execute(
                "UPDATE plans SET status = 'cancelled', payload = ? WHERE id = ?",
                (json.dumps(payload), plan_id),
            )
    return {"ok": True, "id": plan_id, "status": "cancelled"}


def search_customers(
    query: str = "",
    limit: int = 10,
    workspace_id: str | None = None,
) -> list[dict[str, Any]]:
    q = (query or "").strip()
    cap = max(1, min(int(limit), 10))
    with get_conn() as conn:
        if not q:
            if workspace_id is not None:
                rows = conn.execute(
                    "SELECT * FROM customers WHERE workspace_id = ? ORDER BY id ASC LIMIT ?",
                    (workspace_id, cap),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM customers ORDER BY id ASC LIMIT ?",
                    (cap,),
                ).fetchall()
            return rows_to_dicts(rows)
        like = f"%{q}%"
        if workspace_id is not None:
            rows = conn.execute(
                """
                SELECT * FROM customers
                WHERE workspace_id = ?
                  AND (name LIKE ? OR company LIKE ? OR phone LIKE ? OR email LIKE ?)
                ORDER BY id ASC
                LIMIT ?
                """,
                (workspace_id, like, like, like, like, cap),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT * FROM customers
                WHERE name LIKE ? OR company LIKE ? OR phone LIKE ? OR email LIKE ?
                ORDER BY id ASC
                LIMIT ?
                """,
                (like, like, like, like, cap),
            ).fetchall()
        return rows_to_dicts(rows)


def _latest_prediction_for_deal(
    conn: Any,
    deal_id: int,
    workspace_id: str | None = None,
) -> dict[str, Any]:
    if workspace_id is not None:
        pred_row = row_to_dict(
            conn.execute(
                "SELECT * FROM predictions WHERE deal_id = ? AND workspace_id = ? ORDER BY id DESC LIMIT 1",
                (deal_id, workspace_id),
            ).fetchone()
        )
    else:
        pred_row = row_to_dict(
            conn.execute(
                "SELECT * FROM predictions WHERE deal_id = ? ORDER BY id DESC LIMIT 1",
                (deal_id,),
            ).fetchone()
        )
    if pred_row:
        return {
            "probability": float(pred_row["probability"]),
            "tier": pred_row["tier"],
            "drivers": json.loads(pred_row["drivers"] or "[]"),
            "similar": json.loads(pred_row["similar"] or "[]"),
            "engine": pred_row["engine"],
        }
    return predict.score(deal_id, persist=True, conn=conn, workspace_id=workspace_id)


def list_deals(
    stage: str | None = None,
    workspace_id: str | None = None,
) -> list[dict[str, Any]]:
    with get_conn() as conn:
        if stage and stage.strip():
            st = stage.strip().lower()
            if workspace_id is not None:
                rows = conn.execute(
                    "SELECT * FROM deals WHERE stage = ? AND workspace_id = ? ORDER BY id ASC",
                    (st, workspace_id),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM deals WHERE stage = ? ORDER BY id ASC",
                    (st,),
                ).fetchall()
        else:
            if workspace_id is not None:
                rows = conn.execute(
                    "SELECT * FROM deals WHERE workspace_id = ? ORDER BY id ASC",
                    (workspace_id,),
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM deals ORDER BY id ASC").fetchall()

        deals = rows_to_dicts(rows)
        out: list[dict[str, Any]] = []
        for d in deals:
            cust = None
            if d.get("customer_id"):
                if workspace_id is not None:
                    cust = row_to_dict(
                        conn.execute(
                            "SELECT * FROM customers WHERE id = ? AND workspace_id = ?",
                            (d["customer_id"], workspace_id),
                        ).fetchone()
                    )
                else:
                    cust = row_to_dict(
                        conn.execute(
                            "SELECT * FROM customers WHERE id = ?", (d["customer_id"],)
                        ).fetchone()
                    )
            pred = _latest_prediction_for_deal(conn, int(d["id"]), workspace_id=workspace_id)
            out.append(
                {
                    **d,
                    "customer": {
                        "id": cust["id"],
                        "name": cust["name"],
                        "company": cust.get("company"),
                        "city": cust.get("city"),
                        "industry": cust.get("industry"),
                        "employees": cust.get("employees"),
                        "title": cust.get("title"),
                    }
                    if cust
                    else None,
                    "probability": pred["probability"],
                    "tier": pred["tier"],
                    "prediction": pred,
                }
            )
        # Sort highest conversion probability first for actionable pipeline view
        out.sort(key=lambda item: (item["probability"], -int(item["id"])), reverse=True)
        return out


def get_deal_detail(deal_id: int, workspace_id: str | None = None) -> dict[str, Any]:
    with get_conn() as conn:
        if workspace_id is not None:
            deal = row_to_dict(
                conn.execute(
                    "SELECT * FROM deals WHERE id = ? AND workspace_id = ?",
                    (deal_id, workspace_id),
                ).fetchone()
            )
        else:
            deal = row_to_dict(conn.execute("SELECT * FROM deals WHERE id = ?", (deal_id,)).fetchone())
        if not deal:
            raise LookupError(f"Deal {deal_id} not found")

        eff_ws = workspace_id if workspace_id is not None else deal.get("workspace_id")
        cust = None
        if deal.get("customer_id"):
            if eff_ws is not None:
                cust = row_to_dict(
                    conn.execute(
                        "SELECT * FROM customers WHERE id = ? AND workspace_id = ?",
                        (deal["customer_id"], eff_ws),
                    ).fetchone()
                )
            else:
                cust = row_to_dict(
                    conn.execute("SELECT * FROM customers WHERE id = ?", (deal["customer_id"],)).fetchone()
                )
        if eff_ws is not None:
            notes = rows_to_dicts(
                conn.execute(
                    "SELECT * FROM notes WHERE deal_id = ? AND workspace_id = ? ORDER BY id DESC",
                    (deal_id, eff_ws),
                ).fetchall()
            )
            activities = rows_to_dicts(
                conn.execute(
                    "SELECT * FROM activities WHERE deal_id = ? AND workspace_id = ? ORDER BY id DESC",
                    (deal_id, eff_ws),
                ).fetchall()
            )
            events = rows_to_dicts(
                conn.execute(
                    "SELECT * FROM events WHERE deal_id = ? AND workspace_id = ? ORDER BY id DESC",
                    (deal_id, eff_ws),
                ).fetchall()
            )
        else:
            notes = rows_to_dicts(
                conn.execute("SELECT * FROM notes WHERE deal_id = ? ORDER BY id DESC", (deal_id,)).fetchall()
            )
            activities = rows_to_dicts(
                conn.execute(
                    "SELECT * FROM activities WHERE deal_id = ? ORDER BY id DESC", (deal_id,)
                ).fetchall()
            )
            events = rows_to_dicts(
                conn.execute("SELECT * FROM events WHERE deal_id = ? ORDER BY id DESC", (deal_id,)).fetchall()
            )
        pred = _latest_prediction_for_deal(conn, deal_id, workspace_id=eff_ws)

    enrichment = enrich_mod.enrich(cust, workspace_id=eff_ws) if cust else None
    cached_prep = prep.get_cached_prep(deal_id, workspace_id=eff_ws)
    return {
        "deal": deal,
        "customer": cust,
        "notes": notes,
        "activities": activities,
        "events": events,
        "prediction": pred,
        "enrichment": enrichment,
        "prep": cached_prep,
    }


def get_stats(workspace_id: str | None = None) -> dict[str, Any]:
    with get_conn() as conn:
        if workspace_id is not None:
            notes_cnt = int(
                conn.execute(
                    "SELECT COUNT(*) AS c FROM notes WHERE workspace_id = ?",
                    (workspace_id,),
                ).fetchone()["c"]
            )
            deals_cnt = int(
                conn.execute(
                    "SELECT COUNT(*) AS c FROM deals WHERE touches >= 1 AND workspace_id = ?",
                    (workspace_id,),
                ).fetchone()["c"]
            )
        else:
            notes_cnt = int(conn.execute("SELECT COUNT(*) AS c FROM notes").fetchone()["c"])
            deals_cnt = int(
                conn.execute("SELECT COUNT(*) AS c FROM deals WHERE touches >= 1").fetchone()["c"]
            )
    return {
        "notes_created": notes_cnt,
        "deals_touched": deals_cnt,
        "minutes_saved": round(notes_cnt * 4.0, 1),
    }


_IST_OFFSET = timedelta(hours=5, minutes=30)


def _now_ist_naive() -> datetime:
    return (datetime.now(timezone.utc).replace(tzinfo=None) + _IST_OFFSET).replace(microsecond=0)


def _parse_local_dt(raw: str | None) -> datetime | None:
    if not raw or not str(raw).strip():
        return None
    text = str(raw).strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
        if dt.tzinfo is not None:
            dt = (dt.astimezone().replace(tzinfo=None))
        return dt
    except ValueError:
        pass
    for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(text[: len(fmt)], fmt)
        except ValueError:
            continue
    return None


def _parse_due_date(raw: str | None) -> datetime | None:
    if not raw or not str(raw).strip():
        return None
    dt = _parse_local_dt(raw)
    if dt is not None:
        return dt
    return None


def create_prospect(
    *,
    name: str,
    company: str,
    email: str | None = None,
    phone: str | None = None,
    city: str | None = None,
    industry: str | None = None,
    title: str | None = None,
    deal_title: str | None = None,
    stage: str = "contacted",
    amount: int = 15000,
    notes: str | None = None,
    rep: str = "Priya",
    workspace_id: str | None = None,
) -> dict[str, Any]:
    """Create a new CRM prospect (customer + initial open deal + optional note)."""
    clean_name = (name or "").strip()
    clean_company = (company or "").strip()
    if not clean_name or not clean_company:
        raise ValueError("Prospect name and company are required.")

    target_stage = (stage or "contacted").strip().lower()
    if target_stage not in STAGES:
        target_stage = "contacted"

    ts = now_iso()
    clean_rep = (rep or "Priya").strip() or "Priya"
    clean_notes = (notes or "").strip() or None
    prof = profile_mod.get_profile(workspace_id)
    deal_name = (deal_title or "").strip() or profile_mod.format_deal_title(clean_company, prof)
    deal_currency = prof.get("currency") or "INR"
    deal_amount = max(0, int(amount or 0))
    won_val = 1 if target_stage == "won" else (0 if target_stage == "lost" else None)
    closed_at = ts if won_val is not None else None

    with get_conn() as conn:
        cur_c = conn.execute(
            """
            INSERT INTO customers (
                name, company, domain, email, phone, city,
                industry, employees, revenue_inr, seniority, title,
                owner_rep, source, created_at, workspace_id
            ) VALUES (?, ?, NULL, ?, ?, ?, ?, 30, NULL, 'owner', ?, ?, 'manual_prospect', ?, ?)
            """,
            (
                clean_name,
                clean_company,
                (email or "").strip() or None,
                (phone or "").strip() or None,
                (city or "").strip() or None,
                (industry or "trading").strip().lower() or "trading",
                (title or "Founder / Manager").strip() or "Founder / Manager",
                clean_rep,
                ts,
                workspace_id,
            ),
        )
        customer_id = int(cur_c.lastrowid)

        cur_d = conn.execute(
            """
            INSERT INTO deals (
                customer_id, title, stage, amount, currency,
                competitor, source, touches, reply_latency_hours,
                decision_maker, won, closed_at, created_at,
                next_step, last_note, workspace_id
            ) VALUES (?, ?, ?, ?, ?, NULL, 'manual_prospect', 1, 10.0, 1, ?, ?, ?, ?, ?, ?)
            """,
            (
                customer_id,
                deal_name,
                target_stage,
                deal_amount,
                deal_currency,
                won_val,
                closed_at,
                ts,
                "Schedule discovery call",
                clean_notes or f"New prospect added by {clean_rep}.",
                workspace_id,
            ),
        )
        deal_id = int(cur_d.lastrowid)

        note_id = None
        if clean_notes:
            cur_n = conn.execute(
                """
                INSERT INTO notes (customer_id, deal_id, rep, body, transcript, created_at, workspace_id)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (customer_id, deal_id, clean_rep, clean_notes, "", ts, workspace_id),
            )
            note_id = int(cur_n.lastrowid)

        # Create an initial follow-up activity due tomorrow so it shows up in tasks/notifications
        due_str = (_now_ist_naive() + timedelta(days=1)).strftime("%Y-%m-%d")
        conn.execute(
            """
            INSERT INTO activities (deal_id, customer_id, title, due_date, status, created_at, workspace_id)
            VALUES (?, ?, ?, ?, 'open', ?, ?)
            """,
            (
                deal_id,
                customer_id,
                f"First outreach to {clean_name} ({clean_company})",
                due_str,
                ts,
                workspace_id,
            ),
        )

        pred = predict.score(deal_id, persist=True, conn=conn, workspace_id=workspace_id)
        customer = row_to_dict(
            conn.execute("SELECT * FROM customers WHERE id = ?", (customer_id,)).fetchone()
        )
        deal = row_to_dict(conn.execute("SELECT * FROM deals WHERE id = ?", (deal_id,)).fetchone())

    return {
        "ok": True,
        "customer": customer,
        "deal": deal,
        "note_id": note_id,
        "prediction": pred,
    }


def create_meeting(
    *,
    title: str,
    start: str,
    customer_id: int | None = None,
    deal_id: int | None = None,
    customer_name: str | None = None,
    company: str | None = None,
    attendees: str | None = None,
    notes: str | None = None,
    rep: str = "Priya",
    workspace_id: str | None = None,
) -> dict[str, Any]:
    """Log or schedule a meeting directly into the CRM events table (and link customer/deal)."""
    clean_title = (title or "").strip()
    clean_start = (start or "").strip()
    if not clean_title:
        raise ValueError("Meeting title is required.")
    if not clean_start:
        raise ValueError("Meeting date and time is required.")

    ts = now_iso()
    clean_rep = (rep or "Priya").strip() or "Priya"
    clean_notes = (notes or "").strip() or None
    end_at = _add_30_minutes(clean_start)

    with get_conn() as conn:
        resolved_cid = customer_id
        resolved_did = deal_id
        cust_row: dict[str, Any] | None = None

        if resolved_did is not None:
            if workspace_id is not None:
                deal_row = row_to_dict(
                    conn.execute(
                        "SELECT * FROM deals WHERE id = ? AND workspace_id = ?",
                        (int(resolved_did), workspace_id),
                    ).fetchone()
                )
            else:
                deal_row = row_to_dict(
                    conn.execute("SELECT * FROM deals WHERE id = ?", (int(resolved_did),)).fetchone()
                )
            if not deal_row:
                raise LookupError(f"Deal {resolved_did} not found")
            if resolved_cid is None:
                resolved_cid = int(deal_row["customer_id"])

        if resolved_cid is not None:
            if workspace_id is not None:
                cust_row = row_to_dict(
                    conn.execute(
                        "SELECT * FROM customers WHERE id = ? AND workspace_id = ?",
                        (int(resolved_cid), workspace_id),
                    ).fetchone()
                )
            else:
                cust_row = row_to_dict(
                    conn.execute("SELECT * FROM customers WHERE id = ?", (int(resolved_cid),)).fetchone()
                )
            if not cust_row:
                raise LookupError(f"Customer {resolved_cid} not found")
        else:
            c_name = (customer_name or "").strip()
            c_comp = (company or "").strip()
            if not c_name and not c_comp:
                raise ValueError("Select an existing customer or enter a new prospect name/company.")
            c_name = c_name or c_comp
            c_comp = c_comp or f"{c_name} Account"
            cur_c = conn.execute(
                """
                INSERT INTO customers (
                    name, company, domain, email, phone, city,
                    industry, employees, revenue_inr, seniority, title,
                    owner_rep, source, created_at, workspace_id
                ) VALUES (?, ?, NULL, NULL, NULL, NULL, 'trading', 25, NULL, 'owner', 'Contact', ?, 'manual_meeting', ?, ?)
                """,
                (c_name, c_comp, clean_rep, ts, workspace_id),
            )
            resolved_cid = int(cur_c.lastrowid)
            cust_row = row_to_dict(
                conn.execute("SELECT * FROM customers WHERE id = ?", (resolved_cid,)).fetchone()
            )

        if resolved_did is None:
            if workspace_id is not None:
                existing_deal = row_to_dict(
                    conn.execute(
                        "SELECT * FROM deals WHERE customer_id = ? AND workspace_id = ? AND won IS NULL ORDER BY id DESC LIMIT 1",
                        (resolved_cid, workspace_id),
                    ).fetchone()
                )
            else:
                existing_deal = row_to_dict(
                    conn.execute(
                        "SELECT * FROM deals WHERE customer_id = ? AND won IS NULL ORDER BY id DESC LIMIT 1",
                        (resolved_cid,),
                    ).fetchone()
                )
            if existing_deal:
                resolved_did = int(existing_deal["id"])
            else:
                comp_label = (cust_row or {}).get("company") or (cust_row or {}).get("name") or "Account"
                prof = profile_mod.get_profile(workspace_id)
                cur_d = conn.execute(
                    """
                    INSERT INTO deals (
                        customer_id, title, stage, amount, currency,
                        competitor, source, touches, reply_latency_hours,
                        decision_maker, won, closed_at, created_at,
                        next_step, last_note, workspace_id
                    ) VALUES (?, ?, 'qualified', 15000, ?, NULL, 'manual_meeting', 1, 8.0, 1, NULL, NULL, ?, ?, ?, ?)
                    """,
                    (
                        resolved_cid,
                        profile_mod.format_deal_title(comp_label, prof),
                        prof.get("currency") or "INR",
                        ts,
                        clean_title,
                        clean_notes or clean_title,
                        workspace_id,
                    ),
                )
                resolved_did = int(cur_d.lastrowid)
                predict.score(resolved_did, persist=True, conn=conn, workspace_id=workspace_id)

        attendees_str = (attendees or "").strip()
        if not attendees_str and cust_row:
            attendees_str = f"{cust_row['name']}, {clean_rep}"

        cur_ev = conn.execute(
            """
            INSERT INTO events (deal_id, title, start_at, end_at, attendees, created_at, workspace_id)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (resolved_did, clean_title, clean_start, end_at, attendees_str, ts, workspace_id),
        )
        event_id = int(cur_ev.lastrowid)

        # Bump touches and next_step on the deal
        if workspace_id is not None:
            conn.execute(
                "UPDATE deals SET touches = COALESCE(touches, 0) + 1, next_step = ? WHERE id = ? AND workspace_id = ?",
                (clean_title, resolved_did, workspace_id),
            )
        else:
            conn.execute(
                "UPDATE deals SET touches = COALESCE(touches, 0) + 1, next_step = ? WHERE id = ?",
                (clean_title, resolved_did),
            )

        note_id = None
        if clean_notes:
            cur_n = conn.execute(
                """
                INSERT INTO notes (customer_id, deal_id, rep, body, transcript, created_at, workspace_id)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (resolved_cid, resolved_did, clean_rep, clean_notes, "", ts, workspace_id),
            )
            note_id = int(cur_n.lastrowid)
            if workspace_id is not None:
                conn.execute(
                    "UPDATE deals SET last_note = ? WHERE id = ? AND workspace_id = ?",
                    (clean_notes, resolved_did, workspace_id),
                )
            else:
                conn.execute("UPDATE deals SET last_note = ? WHERE id = ?", (clean_notes, resolved_did))

        event_row = row_to_dict(conn.execute("SELECT * FROM events WHERE id = ?", (event_id,)).fetchone())

    return {
        "ok": True,
        "event": event_row,
        "customer_id": resolved_cid,
        "deal_id": resolved_did,
        "note_id": note_id,
    }


def update_activity_status(
    activity_id: int,
    status: str,
    workspace_id: str | None = None,
) -> dict[str, Any]:
    clean_status = (status or "").strip().lower()
    if clean_status not in ("open", "done"):
        raise ValueError("Status must be 'open' or 'done'.")
    with get_conn() as conn:
        if workspace_id is not None:
            row = row_to_dict(
                conn.execute(
                    "SELECT * FROM activities WHERE id = ? AND workspace_id = ?",
                    (int(activity_id), workspace_id),
                ).fetchone()
            )
        else:
            row = row_to_dict(
                conn.execute("SELECT * FROM activities WHERE id = ?", (int(activity_id),)).fetchone()
            )
        if not row:
            raise LookupError(f"Activity {activity_id} not found")
        if workspace_id is not None:
            conn.execute(
                "UPDATE activities SET status = ? WHERE id = ? AND workspace_id = ?",
                (clean_status, int(activity_id), workspace_id),
            )
            updated = row_to_dict(
                conn.execute(
                    "SELECT * FROM activities WHERE id = ? AND workspace_id = ?",
                    (int(activity_id), workspace_id),
                ).fetchone()
            )
        else:
            conn.execute(
                "UPDATE activities SET status = ? WHERE id = ?",
                (clean_status, int(activity_id)),
            )
            updated = row_to_dict(
                conn.execute("SELECT * FROM activities WHERE id = ?", (int(activity_id),)).fetchone()
            )
    return {"ok": True, "activity": updated}


def _enrich_events(
    conn: Any,
    now_dt: datetime,
    workspace_id: str | None = None,
) -> list[dict[str, Any]]:
    if workspace_id is not None:
        rows = rows_to_dicts(
            conn.execute(
                """
                SELECT e.*, d.customer_id, d.title AS deal_title, d.stage AS deal_stage,
                       d.amount AS deal_amount, d.last_note AS deal_last_note,
                       c.name AS customer_name, c.company AS company,
                       c.title AS customer_title, c.industry AS industry, c.city AS city
                FROM events e
                LEFT JOIN deals d ON d.id = e.deal_id AND d.workspace_id = e.workspace_id
                LEFT JOIN customers c ON c.id = d.customer_id AND c.workspace_id = e.workspace_id
                WHERE e.workspace_id = ?
                ORDER BY e.start_at ASC
                """,
                (workspace_id,),
            ).fetchall()
        )
        note_rows = conn.execute(
            "SELECT deal_id, MAX(created_at) AS latest_note FROM notes WHERE deal_id IS NOT NULL AND workspace_id = ? GROUP BY deal_id",
            (workspace_id,),
        ).fetchall()
    else:
        rows = rows_to_dicts(
            conn.execute(
                """
                SELECT e.*, d.customer_id, d.title AS deal_title, d.stage AS deal_stage,
                       d.amount AS deal_amount, d.last_note AS deal_last_note,
                       c.name AS customer_name, c.company AS company,
                       c.title AS customer_title, c.industry AS industry, c.city AS city
                FROM events e
                LEFT JOIN deals d ON d.id = e.deal_id
                LEFT JOIN customers c ON c.id = d.customer_id
                ORDER BY e.start_at ASC
                """
            ).fetchall()
        )
        note_rows = conn.execute(
            "SELECT deal_id, MAX(created_at) AS latest_note FROM notes WHERE deal_id IS NOT NULL GROUP BY deal_id"
        ).fetchall()
    latest_note_by_deal: dict[int, datetime | None] = {
        int(r["deal_id"]): _parse_local_dt(r["latest_note"]) for r in note_rows if r["deal_id"] is not None
    }

    week_min = (now_dt - timedelta(days=3)).replace(hour=0, minute=0, second=0, microsecond=0)
    week_max = (now_dt + timedelta(days=5)).replace(hour=23, minute=59, second=59, microsecond=0)

    out: list[dict[str, Any]] = []
    for ev in rows:
        start_dt = _parse_local_dt(ev.get("start_at"))
        this_week = bool(start_dt and week_min <= start_dt <= week_max)
        deal_id = ev.get("deal_id")
        latest_note = latest_note_by_deal.get(int(deal_id)) if deal_id is not None else None
        logged_after = bool(start_dt and latest_note and latest_note >= start_dt)

        if start_dt is None:
            status = "upcoming"
            status_label = "Upcoming"
        elif start_dt < now_dt:
            hours_ago = (now_dt - start_dt).total_seconds() / 3600.0
            if hours_ago <= 30.0 and not logged_after:
                status = "overdue"
                status_label = "Due · Log notes"
            else:
                status = "completed"
                status_label = "Completed"
        else:
            if start_dt.date() == now_dt.date():
                status = "due_today"
                status_label = "Today"
            else:
                status = "upcoming"
                status_label = "Upcoming"

        out.append(
            {
                **ev,
                "status": status,
                "status_label": status_label,
                "this_week": this_week,
                "logged_after": logged_after,
            }
        )

    # Sort order: overdue -> due_today -> upcoming -> completed
    rank = {"overdue": 0, "due_today": 1, "upcoming": 2, "completed": 3}
    out.sort(key=lambda m: (rank.get(m["status"], 9), m.get("start_at") or ""))
    return out


def get_dashboard(
    rep: str | None = None,
    workspace_id: str | None = None,
) -> dict[str, Any]:
    """Return salesperson homepage KPIs, weekly meetings, actionable notifications, and recent captures."""
    now_dt = _now_ist_naive()
    today_date = now_dt.date()

    with get_conn() as conn:
        all_meetings = _enrich_events(conn, now_dt, workspace_id=workspace_id)
        week_meetings = [m for m in all_meetings if m["this_week"]]

        if workspace_id is not None:
            open_deals_rows = rows_to_dicts(
                conn.execute(
                    "SELECT * FROM deals WHERE won IS NULL AND workspace_id = ? ORDER BY id ASC",
                    (workspace_id,),
                ).fetchall()
            )
            customers_map = {
                int(c["id"]): c
                for c in rows_to_dicts(
                    conn.execute(
                        "SELECT * FROM customers WHERE workspace_id = ?",
                        (workspace_id,),
                    ).fetchall()
                )
            }
        else:
            open_deals_rows = rows_to_dicts(
                conn.execute("SELECT * FROM deals WHERE won IS NULL ORDER BY id ASC").fetchall()
            )
            customers_map = {
                int(c["id"]): c
                for c in rows_to_dicts(conn.execute("SELECT * FROM customers").fetchall())
            }

        open_deals_enriched: list[dict[str, Any]] = []
        open_pipeline_inr = 0
        hot_deals_count = 0
        for d in open_deals_rows:
            pred = _latest_prediction_for_deal(conn, int(d["id"]), workspace_id=workspace_id)
            amt = int(d.get("amount") or 0)
            open_pipeline_inr += amt
            if pred["tier"] == "A":
                hot_deals_count += 1
            cust = customers_map.get(int(d["customer_id"])) if d.get("customer_id") else None
            open_deals_enriched.append(
                {
                    **d,
                    "customer": cust,
                    "probability": pred["probability"],
                    "tier": pred["tier"],
                }
            )
        open_deals_enriched.sort(key=lambda x: x["probability"], reverse=True)

        if workspace_id is not None:
            activities_rows = rows_to_dicts(
                conn.execute(
                    """
                    SELECT a.*, c.name AS customer_name, c.company AS company,
                           d.title AS deal_title, d.stage AS deal_stage, d.amount AS deal_amount
                    FROM activities a
                    LEFT JOIN customers c ON c.id = a.customer_id AND c.workspace_id = a.workspace_id
                    LEFT JOIN deals d ON d.id = a.deal_id AND d.workspace_id = a.workspace_id
                    WHERE a.workspace_id = ?
                    ORDER BY CASE WHEN a.status = 'open' THEN 0 ELSE 1 END,
                             COALESCE(a.due_date, '9999-12-31') ASC,
                             a.id DESC
                    """,
                    (workspace_id,),
                ).fetchall()
            )
        else:
            activities_rows = rows_to_dicts(
                conn.execute(
                    """
                    SELECT a.*, c.name AS customer_name, c.company AS company,
                           d.title AS deal_title, d.stage AS deal_stage, d.amount AS deal_amount
                    FROM activities a
                    LEFT JOIN customers c ON c.id = a.customer_id
                    LEFT JOIN deals d ON d.id = a.deal_id
                    ORDER BY CASE WHEN a.status = 'open' THEN 0 ELSE 1 END,
                             COALESCE(a.due_date, '9999-12-31') ASC,
                             a.id DESC
                    """
                ).fetchall()
            )
        open_activities = [a for a in activities_rows if a.get("status") != "done"]

        overdue_tasks = 0
        due_today_tasks = 0
        for act in open_activities:
            due_dt = _parse_due_date(act.get("due_date"))
            if due_dt:
                if due_dt.date() < today_date:
                    act["urgency"] = "overdue"
                    overdue_tasks += 1
                elif due_dt.date() == today_date:
                    act["urgency"] = "today"
                    due_today_tasks += 1
                else:
                    act["urgency"] = "upcoming"
            else:
                act["urgency"] = "upcoming"

        if workspace_id is not None:
            notes_cnt = int(
                conn.execute(
                    "SELECT COUNT(*) AS c FROM notes WHERE workspace_id = ?",
                    (workspace_id,),
                ).fetchone()["c"]
            )
            plans_confirmed_cnt = int(
                conn.execute(
                    "SELECT COUNT(*) AS c FROM plans WHERE status = 'confirmed' AND workspace_id = ?",
                    (workspace_id,),
                ).fetchone()["c"]
            )
            coach_sessions_cnt = int(
                conn.execute(
                    "SELECT COUNT(*) AS c FROM coach_sessions WHERE workspace_id = ?",
                    (workspace_id,),
                ).fetchone()["c"]
            )
        else:
            notes_cnt = int(conn.execute("SELECT COUNT(*) AS c FROM notes").fetchone()["c"])
            plans_confirmed_cnt = int(
                conn.execute("SELECT COUNT(*) AS c FROM plans WHERE status = 'confirmed'").fetchone()["c"]
            )
            coach_sessions_cnt = int(
                conn.execute("SELECT COUNT(*) AS c FROM coach_sessions").fetchone()["c"]
            )
        customers_cnt = len(customers_map)

        # Build prioritized actionable notifications telling the rep exactly what to do
        notifications: list[dict[str, Any]] = []

        # 1. Past meetings needing post-call AI debrief
        for m in week_meetings:
            if m["status"] == "overdue":
                who = m.get("customer_name") or m.get("company") or m["title"]
                comp = m.get("company") or ""
                notifications.append(
                    {
                        "id": f"notif_log_ev_{m['id']}",
                        "priority": "high",
                        "kind": "log_meeting",
                        "badge": "Debrief due",
                        "title": f"Debrief meeting with {who}" + (f" ({comp})" if comp and comp != who else ""),
                        "detail": f"\"{m['title']}\" wrapped up — tell the AI Agent what happened so stage, notes, and follow-ups sync to CRM.",
                        "cta_label": "Talk to AI",
                        "action": {
                            "type": "coach",
                            "customer_id": m.get("customer_id"),
                            "deal_id": m.get("deal_id"),
                            "prefill": f"Just finished {m['title']} with {who}"
                            + (f" at {comp}" if comp else "")
                            + ". ",
                        },
                    }
                )

        # 2. Meetings due today -> prep with AI Agent
        active_product_name = profile_mod.get_profile(workspace_id)["product_name"]
        for m in week_meetings:
            if m["status"] == "due_today":
                who = m.get("customer_name") or m.get("company") or m["title"]
                comp = m.get("company") or ""
                start_dt = _parse_local_dt(m.get("start_at"))
                time_str = start_dt.strftime("%H:%M") if start_dt else "today"
                notifications.append(
                    {
                        "id": f"notif_prep_ev_{m['id']}",
                        "priority": "high",
                        "kind": "prep_meeting",
                        "badge": f"Today · {time_str}",
                        "title": f"Prep before meeting {who}" + (f" ({comp})" if comp and comp != who else ""),
                        "detail": f"Review deal gaps, {active_product_name} peer proof, and objection counters for \"{m['title']}\".",
                        "cta_label": "Prep with AI",
                        "action": {
                            "type": "coach",
                            "customer_id": m.get("customer_id"),
                            "deal_id": m.get("deal_id"),
                        },
                    }
                )

        # 3. Overdue & due-today CRM tasks
        for act in open_activities:
            if act.get("urgency") in ("overdue", "today"):
                is_overdue = act["urgency"] == "overdue"
                comp = act.get("company") or act.get("customer_name") or "CRM Account"
                notifications.append(
                    {
                        "id": f"notif_act_{act['id']}",
                        "priority": "high" if is_overdue else "medium",
                        "kind": "task_overdue" if is_overdue else "task_due",
                        "badge": f"Overdue · {act['due_date']}" if is_overdue else "Due today",
                        "title": act["title"],
                        "detail": f"{comp}"
                        + (f" · {act['deal_stage'].title()} stage" if act.get("deal_stage") else "")
                        + (f" · INR {int(act['deal_amount']):,}" if act.get("deal_amount") else ""),
                        "cta_label": "Mark done",
                        "secondary_label": "View deal" if act.get("deal_id") else None,
                        "action": {
                            "type": "complete_task",
                            "activity_id": act["id"],
                            "deal_id": act.get("deal_id"),
                            "customer_id": act.get("customer_id"),
                        },
                    }
                )

        # 4. Top upcoming meeting prep if we have fewer than 4 notifications
        for m in week_meetings:
            if len(notifications) >= 6:
                break
            if m["status"] == "upcoming":
                who = m.get("customer_name") or m.get("company") or m["title"]
                comp = m.get("company") or ""
                start_dt = _parse_local_dt(m.get("start_at"))
                day_str = start_dt.strftime("%a %d %b, %H:%M") if start_dt else (m.get("start_at") or "")
                notifications.append(
                    {
                        "id": f"notif_up_ev_{m['id']}",
                        "priority": "medium",
                        "kind": "prep_meeting",
                        "badge": f"Upcoming · {day_str}",
                        "title": f"Prepare for {who}" + (f" ({comp})" if comp and comp != who else ""),
                        "detail": f"Upcoming meeting: \"{m['title']}\". Run a quick AI check to fill discovery gaps.",
                        "cta_label": "Prep call",
                        "action": {
                            "type": "coach",
                            "customer_id": m.get("customer_id"),
                            "deal_id": m.get("deal_id"),
                        },
                    }
                )

        # 5. Hot deal follow-up nudge if notifications still light
        if len(notifications) < 5 and open_deals_enriched:
            top_hot = open_deals_enriched[0]
            cust = top_hot.get("customer") or {}
            pct = int(round(top_hot["probability"] * 100))
            notifications.append(
                {
                    "id": f"notif_hot_deal_{top_hot['id']}",
                    "priority": "low",
                    "kind": "deal_hot",
                    "badge": f"Hot deal · {pct}%",
                    "title": f"Follow up on {cust.get('company') or top_hot['title']}",
                    "detail": top_hot.get("next_step")
                    or f"High conversion odds ({pct}%) in {top_hot['stage']} stage — lock next commitment.",
                    "cta_label": "Open deal",
                    "action": {
                        "type": "deal",
                        "deal_id": top_hot["id"],
                        "customer_id": top_hot.get("customer_id"),
                    },
                }
            )

        # Recent captures pulse (unified count matches CRM -> AI Captures)
        all_captures = _build_voice_captures(conn, workspace_id=workspace_id)
        recent_captures = all_captures[:4]

    meetings_overdue = sum(1 for m in week_meetings if m["status"] == "overdue")
    meetings_due_today = sum(1 for m in week_meetings if m["status"] == "due_today")
    meetings_upcoming = sum(1 for m in week_meetings if m["status"] == "upcoming")
    meetings_completed = sum(1 for m in week_meetings if m["status"] == "completed")

    return {
        "rep": rep or "Priya",
        "now_ist": now_dt.isoformat(timespec="minutes"),
        "kpis": {
            "meetings_this_week": len(week_meetings),
            "meetings_due": meetings_overdue + meetings_due_today,
            "meetings_overdue": meetings_overdue,
            "meetings_due_today": meetings_due_today,
            "meetings_upcoming": meetings_upcoming,
            "meetings_completed": meetings_completed,
            "open_pipeline_inr": open_pipeline_inr,
            "active_deals": len(open_deals_enriched),
            "hot_deals": hot_deals_count,
            "open_tasks": len(open_activities),
            "overdue_tasks": overdue_tasks,
            "due_today_tasks": due_today_tasks,
            "total_customers": customers_cnt,
            "voice_captures": len(all_captures),
            "notes_created": notes_cnt,
            "minutes_saved": round(notes_cnt * 4.0, 1),
        },
        "meetings": week_meetings,
        "all_meetings_count": len(all_meetings),
        "activities": activities_rows,
        "notifications": notifications[:7],
        "hot_deals": open_deals_enriched[:3],
        "recent_captures": recent_captures,
    }


def _build_voice_captures(
    conn: Any,
    workspace_id: str | None = None,
) -> list[dict[str, Any]]:
    """Collect unified voice-agent and coach interactions showing exact CRM fields captured."""
    captures: list[dict[str, Any]] = []
    if workspace_id is not None:
        customers_map = {
            int(c["id"]): c
            for c in rows_to_dicts(
                conn.execute(
                    "SELECT * FROM customers WHERE workspace_id = ?",
                    (workspace_id,),
                ).fetchall()
            )
        }
        plan_rows = rows_to_dicts(
            conn.execute(
                "SELECT * FROM plans WHERE workspace_id = ? ORDER BY created_at DESC LIMIT 40",
                (workspace_id,),
            ).fetchall()
        )
    else:
        customers_map = {
            int(c["id"]): c
            for c in rows_to_dicts(conn.execute("SELECT * FROM customers").fetchall())
        }
        plan_rows = rows_to_dicts(
            conn.execute("SELECT * FROM plans ORDER BY created_at DESC LIMIT 40").fetchall()
        )
    for pr in plan_rows:
        try:
            payload = json.loads(pr.get("payload") or "{}")
        except json.JSONDecodeError:
            payload = {}
        receipt = payload.get("receipt") or {}
        cust_block = payload.get("customer") or {}
        match_obj = cust_block.get("match") or {}
        extracted_cust = cust_block.get("extracted") or {}
        deal_obj = payload.get("deal") or {}
        signals = payload.get("signals") or {}
        tasks = payload.get("tasks") or []
        meeting = payload.get("meeting")

        cid = receipt.get("customer_id") or match_obj.get("customer_id")
        cust = customers_map.get(int(cid)) if cid else None
        cname = (cust or {}).get("name") or match_obj.get("name") or extracted_cust.get("name") or "New Prospect"
        comp = (cust or {}).get("company") or match_obj.get("company") or extracted_cust.get("company") or ""

        captured_fields: list[dict[str, str]] = []
        if cname or comp:
            captured_fields.append({"field": "Account", "value": f"{cname} · {comp}" if comp else cname})
        if deal_obj.get("stage"):
            stage_val = deal_obj["stage"]
            if receipt.get("stage_before") and receipt["stage_before"] != receipt.get("stage_after"):
                stage_val = f"{receipt['stage_before']} → {receipt['stage_after']}"
            captured_fields.append({"field": "Deal stage", "value": stage_val})
        if deal_obj.get("amount"):
            captured_fields.append({"field": "Value", "value": f"INR {int(deal_obj['amount']):,}"})
        if deal_obj.get("competitor"):
            captured_fields.append({"field": "Competitor", "value": str(deal_obj["competitor"])})
        if signals.get("decision_maker"):
            captured_fields.append({"field": "Decision maker", "value": "Confirmed"})
        if signals.get("timeline"):
            captured_fields.append({"field": "Timeline", "value": str(signals["timeline"])})
        if tasks:
            t_str = "; ".join(
                f"{t.get('title')}" + (f" (due {t['due']})" if t.get("due") else "")
                for t in tasks
                if t.get("title")
            )
            if t_str:
                captured_fields.append({"field": "Tasks created", "value": t_str})
        if meeting and meeting.get("title"):
            m_str = meeting["title"] + (f" ({meeting['start']})" if meeting.get("start") else "")
            captured_fields.append({"field": "Meeting booked", "value": m_str})

        captures.append(
            {
                "id": pr["id"],
                "channel": "Voice / Log Agent",
                "status": pr.get("status") or "pending",
                "rep": pr.get("rep") or "Priya",
                "engine": payload.get("engine") or "local",
                "timestamp": pr.get("confirmed_at") or pr.get("created_at"),
                "customer_id": cid,
                "customer_name": cname,
                "company": comp,
                "deal_id": receipt.get("deal_id") or payload.get("deal_id"),
                "transcript": pr.get("transcript") or "",
                "summary_note": payload.get("note") or "",
                "captured_fields": captured_fields,
                "written_items": receipt.get("written") or [],
            }
        )

    # 2. Coach sessions (Voice / Chat Sales Coach discovery slots + booked meetings)
    if workspace_id is not None:
        session_rows = rows_to_dicts(
            conn.execute(
                "SELECT * FROM coach_sessions WHERE workspace_id = ? ORDER BY updated_at DESC LIMIT 30",
                (workspace_id,),
            ).fetchall()
        )
    else:
        session_rows = rows_to_dicts(
            conn.execute("SELECT * FROM coach_sessions ORDER BY updated_at DESC LIMIT 30").fetchall()
        )
    for sr in session_rows:
        try:
            slots = json.loads(sr.get("slots") or "{}")
        except json.JSONDecodeError:
            slots = {}
        try:
            scheduled = json.loads(sr.get("scheduled") or "null")
        except json.JSONDecodeError:
            scheduled = None

        rep_msgs = rows_to_dicts(
            conn.execute(
                "SELECT content FROM coach_messages WHERE session_id = ? AND role = 'rep' ORDER BY id ASC",
                (sr["id"],),
            ).fetchall()
        )
        # Skip empty untouched sessions unless they have slots, scheduled meeting, or rep messages
        has_slot_data = any(v not in (None, "", False) for v in slots.values())
        if not rep_msgs and not has_slot_data and not scheduled:
            continue

        cid = sr.get("customer_id")
        cust = customers_map.get(int(cid)) if cid else None
        cname = (cust or {}).get("name") or "Blank Session"
        comp = (cust or {}).get("company") or ""

        captured_fields = []
        if cname or comp:
            captured_fields.append({"field": "Account", "value": f"{cname} · {comp}" if comp else cname})
        if slots.get("role"):
            captured_fields.append({"field": "Role", "value": str(slots["role"])})
        dm_name_str = str(slots.get("decision_maker_name") or "").strip()
        if slots.get("decision_maker") is True:
            dm_val = f"{dm_name_str} — confirmed" if dm_name_str else "Confirmed"
            captured_fields.append({"field": "Decision maker", "value": dm_val})
        elif dm_name_str:
            captured_fields.append({"field": "Decision maker", "value": dm_name_str})
        if slots.get("industry"):
            captured_fields.append({"field": "Industry", "value": str(slots["industry"])})
        if slots.get("employees"):
            captured_fields.append({"field": "Employees", "value": str(slots["employees"])})
        if slots.get("amount") and slots.get("budget") and str(slots["budget"]) != str(slots["amount"]):
            captured_fields.append(
                {"field": "Budget / Amount", "value": f"INR {int(slots['amount']):,} ({slots['budget']})"}
            )
        elif slots.get("amount"):
            captured_fields.append({"field": "Budget / Amount", "value": f"INR {int(slots['amount']):,}"})
        elif slots.get("budget"):
            captured_fields.append({"field": "Budget", "value": str(slots["budget"])})
        if slots.get("timeline"):
            captured_fields.append({"field": "Timeline", "value": str(slots["timeline"])})
        if slots.get("competitor"):
            captured_fields.append({"field": "Competitor", "value": str(slots["competitor"])})
        if slots.get("pain"):
            captured_fields.append({"field": "Pain point", "value": str(slots["pain"])})
        if slots.get("next_step"):
            captured_fields.append({"field": "Next step", "value": str(slots["next_step"])})
        if scheduled and scheduled.get("start"):
            captured_fields.append(
                {
                    "field": "Meeting booked",
                    "value": f"{scheduled.get('title') or 'Follow-up'} ({scheduled['start']})",
                }
            )
        if sr.get("last_probability") is not None:
            captured_fields.append(
                {"field": "Win score", "value": f"{int(round(float(sr['last_probability']) * 100))}%"}
            )

        transcript_text = " | ".join(
            cleaned
            for m in rep_msgs
            if m.get("content")
            for cleaned in (llm.clean_transcript(str(m["content"])),)
            if cleaned
        )
        captures.append(
            {
                "id": sr["id"],
                "channel": "Conversational AI",
                "status": "synced",
                "rep": sr.get("rep") or "Priya",
                "engine": "coach",
                "timestamp": sr.get("updated_at") or sr.get("created_at"),
                "customer_id": cid,
                "customer_name": cname,
                "company": comp,
                "deal_id": sr.get("deal_id"),
                "transcript": transcript_text or "(Discovery session context loaded from CRM)",
                "summary_note": slots.get("pain") or slots.get("next_step") or "",
                "captured_fields": captured_fields,
                "written_items": [f"{f['field']}: {f['value']}" for f in captured_fields],
            }
        )

    captures.sort(key=lambda c: c.get("timestamp") or "", reverse=True)
    return captures


def get_crm_overview(workspace_id: str | None = None) -> dict[str, Any]:
    """Return full Sample CRM state so the user can inspect all captured voice & manual CRM records."""
    now_dt = _now_ist_naive()
    with get_conn() as conn:
        if workspace_id is not None:
            customers_raw = rows_to_dicts(
                conn.execute(
                    "SELECT * FROM customers WHERE workspace_id = ? ORDER BY id DESC",
                    (workspace_id,),
                ).fetchall()
            )
            deals_raw = rows_to_dicts(
                conn.execute(
                    "SELECT * FROM deals WHERE workspace_id = ? ORDER BY id DESC",
                    (workspace_id,),
                ).fetchall()
            )
            events = _enrich_events(conn, now_dt, workspace_id=workspace_id)
            activities = rows_to_dicts(
                conn.execute(
                    """
                    SELECT a.*, c.name AS customer_name, c.company AS company,
                           d.title AS deal_title, d.stage AS deal_stage
                    FROM activities a
                    LEFT JOIN customers c ON c.id = a.customer_id AND c.workspace_id = a.workspace_id
                    LEFT JOIN deals d ON d.id = a.deal_id AND d.workspace_id = a.workspace_id
                    WHERE a.workspace_id = ?
                    ORDER BY CASE WHEN a.status = 'open' THEN 0 ELSE 1 END,
                             COALESCE(a.due_date, '9999-12-31') ASC,
                             a.id DESC
                    """,
                    (workspace_id,),
                ).fetchall()
            )
            notes = rows_to_dicts(
                conn.execute(
                    """
                    SELECT n.*, c.name AS customer_name, c.company AS company,
                           d.title AS deal_title, d.stage AS deal_stage
                    FROM notes n
                    LEFT JOIN customers c ON c.id = n.customer_id AND c.workspace_id = n.workspace_id
                    LEFT JOIN deals d ON d.id = n.deal_id AND d.workspace_id = n.workspace_id
                    WHERE n.workspace_id = ?
                    ORDER BY n.id DESC
                    """,
                    (workspace_id,),
                ).fetchall()
            )
            voice_captures = _build_voice_captures(conn, workspace_id=workspace_id)
        else:
            customers_raw = rows_to_dicts(
                conn.execute("SELECT * FROM customers ORDER BY id DESC").fetchall()
            )
            deals_raw = rows_to_dicts(conn.execute("SELECT * FROM deals ORDER BY id DESC").fetchall())
            events = _enrich_events(conn, now_dt)
            activities = rows_to_dicts(
                conn.execute(
                    """
                    SELECT a.*, c.name AS customer_name, c.company AS company,
                           d.title AS deal_title, d.stage AS deal_stage
                    FROM activities a
                    LEFT JOIN customers c ON c.id = a.customer_id
                    LEFT JOIN deals d ON d.id = a.deal_id
                    ORDER BY CASE WHEN a.status = 'open' THEN 0 ELSE 1 END,
                             COALESCE(a.due_date, '9999-12-31') ASC,
                             a.id DESC
                    """
                ).fetchall()
            )
            notes = rows_to_dicts(
                conn.execute(
                    """
                    SELECT n.*, c.name AS customer_name, c.company AS company,
                           d.title AS deal_title, d.stage AS deal_stage
                    FROM notes n
                    LEFT JOIN customers c ON c.id = n.customer_id
                    LEFT JOIN deals d ON d.id = n.deal_id
                    ORDER BY n.id DESC
                    """
                ).fetchall()
            )
            voice_captures = _build_voice_captures(conn)

        customers_map = {int(c["id"]): c for c in customers_raw}
        deal_by_cid: dict[int, dict[str, Any]] = {}
        deals_enriched: list[dict[str, Any]] = []
        for d in deals_raw:
            pred = _latest_prediction_for_deal(conn, int(d["id"]), workspace_id=workspace_id)
            cust = customers_map.get(int(d["customer_id"])) if d.get("customer_id") else None
            enriched = {
                **d,
                "customer_name": (cust or {}).get("name"),
                "company": (cust or {}).get("company"),
                "industry": (cust or {}).get("industry"),
                "probability": pred["probability"],
                "tier": pred["tier"],
            }
            deals_enriched.append(enriched)
            if d.get("customer_id") and int(d["customer_id"]) not in deal_by_cid:
                deal_by_cid[int(d["customer_id"])] = enriched

        notes_count_by_cid: dict[int, int] = {}
        for n in notes:
            if n.get("customer_id"):
                cid = int(n["customer_id"])
                notes_count_by_cid[cid] = notes_count_by_cid.get(cid, 0) + 1

        events_count_by_cid: dict[int, int] = {}
        for ev in events:
            if ev.get("customer_id"):
                cid = int(ev["customer_id"])
                events_count_by_cid[cid] = events_count_by_cid.get(cid, 0) + 1

        customers_enriched: list[dict[str, Any]] = []
        for c in customers_raw:
            cid = int(c["id"])
            latest_deal = deal_by_cid.get(cid)
            customers_enriched.append(
                {
                    **c,
                    "deal_id": latest_deal["id"] if latest_deal else None,
                    "deal_stage": latest_deal["stage"] if latest_deal else None,
                    "deal_amount": latest_deal["amount"] if latest_deal else None,
                    "deal_probability": latest_deal["probability"] if latest_deal else None,
                    "notes_count": notes_count_by_cid.get(cid, 0),
                    "meetings_count": events_count_by_cid.get(cid, 0),
                }
            )

    open_tasks = sum(1 for a in activities if a.get("status") != "done")
    done_tasks = sum(1 for a in activities if a.get("status") == "done")

    return {
        "crm_name": profile_mod.get_profile(workspace_id)["crm_label"],
        "summary": {
            "customers": len(customers_enriched),
            "deals": len(deals_enriched),
            "events": len(events),
            "open_tasks": open_tasks,
            "completed_tasks": done_tasks,
            "notes": len(notes),
            "voice_captures": len(voice_captures),
        },
        "voice_captures": voice_captures,
        "customers": customers_enriched,
        "deals": deals_enriched,
        "events": events,
        "activities": activities,
        "notes": notes,
    }

