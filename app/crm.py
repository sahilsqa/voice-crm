"""Transactional CRM writes (confirm/cancel plan) and read queries (deals, customers, stats)."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from typing import Any

from app import enrich as enrich_mod
from app import predict, prep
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
) -> dict[str, Any]:
    """Transactionally write a pending plan to customers, deals, notes, activities, and events."""
    with get_conn() as conn:
        plan_row = row_to_dict(conn.execute("SELECT * FROM plans WHERE id = ?", (plan_id,)).fetchone())
        if not plan_row:
            raise LookupError(f"Plan {plan_id} not found")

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
            cust_row = row_to_dict(
                conn.execute("SELECT * FROM customers WHERE id = ?", (resolved_cid,)).fetchone()
            )
            if not cust_row:
                raise LookupError(f"Customer {resolved_cid} not found")
            new_company = cust_row.get("company") or extracted_cust.get("company")
            new_phone = cust_row.get("phone") or extracted_cust.get("phone")
            new_email = cust_row.get("email") or extracted_cust.get("email")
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
                    owner_rep, source, created_at
                ) VALUES (?, ?, NULL, ?, ?, NULL, 'trading', 25, NULL, 'owner', 'Contact', ?, 'voice_note', ?)
                """,
                (
                    new_name,
                    new_company,
                    extracted_cust.get("email"),
                    extracted_cust.get("phone"),
                    rep,
                    ts,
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
            cand_deal = row_to_dict(
                conn.execute("SELECT * FROM deals WHERE id = ?", (int(plan_deal_id),)).fetchone()
            )
            if cand_deal and int(cand_deal["customer_id"]) == resolved_cid:
                existing_deal = cand_deal

        if existing_deal is None:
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
            new_title = deal_block.get("product") or f"{comp_label} Plan"
            new_dm = 1 if signals.get("decision_maker") else 0
            cur = conn.execute(
                """
                INSERT INTO deals (
                    customer_id, title, stage, amount, currency,
                    competitor, source, touches, reply_latency_hours,
                    decision_maker, won, closed_at, created_at,
                    next_step, last_note
                ) VALUES (?, ?, ?, ?, 'INR', ?, 'voice_note', 1, 8.0, ?, ?, ?, ?, ?, ?)
                """,
                (
                    resolved_cid,
                    new_title,
                    stage_after,
                    new_amount,
                    deal_block.get("competitor"),
                    new_dm,
                    won_val,
                    closed_at,
                    ts,
                    next_step,
                    note_body,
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
            INSERT INTO notes (customer_id, deal_id, rep, body, transcript, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (resolved_cid, deal_id, rep, note_body, plan_row["transcript"], ts),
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
                INSERT INTO activities (deal_id, customer_id, title, due_date, status, created_at)
                VALUES (?, ?, ?, ?, 'open', ?)
                """,
                (deal_id, resolved_cid, t_title, t_due, ts),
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
                INSERT INTO events (deal_id, title, start_at, end_at, attendees, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (deal_id, m_title, m_start, m_end, attendees_str, ts),
            )
            event_id = int(cur_ev.lastrowid)
            written.append(f"Meeting: {m_title} ({m_start})")

        # 6. Re-score conversion prediction with updated deal state
        predict.score(deal_id, persist=True, conn=conn)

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

        conn.execute(
            "UPDATE plans SET status = 'confirmed', confirmed_at = ?, payload = ? WHERE id = ?",
            (ts, json.dumps(payload), plan_id),
        )
        return receipt


def cancel_plan(plan_id: str) -> dict[str, Any]:
    with get_conn() as conn:
        row = row_to_dict(conn.execute("SELECT * FROM plans WHERE id = ?", (plan_id,)).fetchone())
        if not row:
            raise LookupError(f"Plan {plan_id} not found")
        if row["status"] == "confirmed":
            raise ValueError("Cannot cancel an already confirmed plan.")
        payload = json.loads(row["payload"])
        payload["status"] = "cancelled"
        conn.execute(
            "UPDATE plans SET status = 'cancelled', payload = ? WHERE id = ?",
            (json.dumps(payload), plan_id),
        )
    return {"ok": True, "id": plan_id, "status": "cancelled"}


def search_customers(query: str = "", limit: int = 10) -> list[dict[str, Any]]:
    q = (query or "").strip()
    cap = max(1, min(int(limit), 10))
    with get_conn() as conn:
        if not q:
            rows = conn.execute(
                "SELECT * FROM customers ORDER BY id ASC LIMIT ?",
                (cap,),
            ).fetchall()
            return rows_to_dicts(rows)
        like = f"%{q}%"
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


def _latest_prediction_for_deal(conn: Any, deal_id: int) -> dict[str, Any]:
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
    return predict.score(deal_id, persist=True, conn=conn)


def list_deals(stage: str | None = None) -> list[dict[str, Any]]:
    with get_conn() as conn:
        if stage and stage.strip():
            rows = conn.execute(
                "SELECT * FROM deals WHERE stage = ? ORDER BY id ASC",
                (stage.strip().lower(),),
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM deals ORDER BY id ASC").fetchall()

        deals = rows_to_dicts(rows)
        out: list[dict[str, Any]] = []
        for d in deals:
            cust = None
            if d.get("customer_id"):
                cust = row_to_dict(
                    conn.execute("SELECT * FROM customers WHERE id = ?", (d["customer_id"],)).fetchone()
                )
            pred = _latest_prediction_for_deal(conn, int(d["id"]))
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


def get_deal_detail(deal_id: int) -> dict[str, Any]:
    with get_conn() as conn:
        deal = row_to_dict(conn.execute("SELECT * FROM deals WHERE id = ?", (deal_id,)).fetchone())
        if not deal:
            raise LookupError(f"Deal {deal_id} not found")

        cust = None
        if deal.get("customer_id"):
            cust = row_to_dict(
                conn.execute("SELECT * FROM customers WHERE id = ?", (deal["customer_id"],)).fetchone()
            )
        notes = rows_to_dicts(
            conn.execute("SELECT * FROM notes WHERE deal_id = ? ORDER BY id DESC", (deal_id,)).fetchall()
        )
        activities = rows_to_dicts(
            conn.execute("SELECT * FROM activities WHERE deal_id = ? ORDER BY id DESC", (deal_id,)).fetchall()
        )
        events = rows_to_dicts(
            conn.execute("SELECT * FROM events WHERE deal_id = ? ORDER BY id DESC", (deal_id,)).fetchall()
        )
        pred = _latest_prediction_for_deal(conn, deal_id)

    enrichment = enrich_mod.enrich(cust) if cust else None
    cached_prep = prep.get_cached_prep(deal_id)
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


def get_stats() -> dict[str, Any]:
    with get_conn() as conn:
        notes_cnt = int(conn.execute("SELECT COUNT(*) AS c FROM notes").fetchone()["c"])
        deals_cnt = int(
            conn.execute("SELECT COUNT(*) AS c FROM deals WHERE touches >= 1").fetchone()["c"]
        )
    return {
        "notes_created": notes_cnt,
        "deals_touched": deals_cnt,
        "minutes_saved": round(notes_cnt * 4.0, 1),
    }
