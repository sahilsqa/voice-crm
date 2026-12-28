"""Seed SQLite database from data/seed_customers.json (idempotent)."""

from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import get_db_path, get_history_deals_path, get_seed_customers_path
from app.db import get_conn, init_db
from app.predict import score
from scripts.make_data import generate_all


def seed_db(
    db_path: Path | None = None,
    customers_path: Path | None = None,
    deals_csv_path: Path | None = None,
) -> dict[str, int]:
    target_db = db_path or get_db_path()
    c_path = customers_path or get_seed_customers_path()
    d_path = deals_csv_path or get_history_deals_path()

    if not c_path.exists() or not d_path.exists():
        generate_all(customers_path=c_path, deals_csv_path=d_path)

    init_db(target_db)
    customers = json.loads(c_path.read_text(encoding="utf-8"))
    base_time = datetime(2026, 12, 10, 9, 0, tzinfo=timezone.utc)

    deals_inserted = 0
    notes_inserted = 0
    deal_ids: list[int] = []

    with get_conn(target_db) as conn:
        for table in (
            "predictions",
            "prep_briefs",
            "plans",
            "enrichments",
            "events",
            "activities",
            "notes",
            "deals",
            "customers",
        ):
            conn.execute(f"DELETE FROM {table}")
        conn.execute("DELETE FROM sqlite_sequence")

        for idx, cust in enumerate(customers):
            created_ts = (base_time + timedelta(hours=idx * 6)).isoformat()
            conn.execute(
                """
                INSERT INTO customers (
                    id, name, company, domain, email, phone, city,
                    industry, employees, revenue_inr, seniority, title,
                    owner_rep, source, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    cust["id"],
                    cust["name"],
                    cust["company"],
                    cust.get("domain"),
                    cust.get("email"),
                    cust.get("phone"),
                    cust.get("city"),
                    cust.get("industry"),
                    cust.get("employees"),
                    cust.get("revenue_inr"),
                    cust.get("seniority"),
                    cust.get("title"),
                    cust.get("owner_rep", "Priya"),
                    cust.get("source", "field_visit"),
                    created_ts,
                ),
            )

            deal_spec = cust.get("initial_deal")
            current_deal_id = None
            if deal_spec:
                cur = conn.execute(
                    """
                    INSERT INTO deals (
                        customer_id, title, stage, amount, currency,
                        competitor, source, touches, reply_latency_hours,
                        decision_maker, won, closed_at, created_at,
                        next_step, last_note
                    ) VALUES (?, ?, ?, ?, 'INR', ?, ?, ?, ?, ?, NULL, NULL, ?, ?, ?)
                    """,
                    (
                        cust["id"],
                        deal_spec["title"],
                        deal_spec["stage"],
                        deal_spec["amount"],
                        deal_spec.get("competitor"),
                        cust.get("source", "field_visit"),
                        deal_spec.get("touches", 1),
                        deal_spec.get("reply_latency_hours", 10.0),
                        deal_spec.get("decision_maker", 0),
                        created_ts,
                        deal_spec.get("next_step"),
                        deal_spec.get("last_note"),
                    ),
                )
                current_deal_id = int(cur.lastrowid)
                deal_ids.append(current_deal_id)
                deals_inserted += 1

            for n_idx, note_spec in enumerate(cust.get("initial_notes", [])):
                note_ts = (base_time + timedelta(days=2 + n_idx, hours=idx)).isoformat()
                conn.execute(
                    """
                    INSERT INTO notes (customer_id, deal_id, rep, body, transcript, created_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        cust["id"],
                        current_deal_id,
                        note_spec.get("rep", "Priya"),
                        note_spec["body"],
                        note_spec.get("transcript", ""),
                        note_ts,
                    ),
                )
                notes_inserted += 1

        # Map customer_id -> deal_id for seeded meetings, tasks, and voice captures
        cust_deal_map: dict[int, int] = {}
        for row in conn.execute("SELECT id, customer_id FROM deals ORDER BY id ASC").fetchall():
            cust_deal_map[int(row["customer_id"])] = int(row["id"])

        now_ist = (datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(hours=5, minutes=30)).replace(
            minute=0, second=0, microsecond=0
        )

        def _fmt_dt(dt_val: datetime) -> str:
            return dt_val.strftime("%Y-%m-%dT%H:%M")

        def _fmt_end(dt_val: datetime) -> str:
            return (dt_val + timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M")

        def _fmt_date(dt_val: datetime) -> str:
            return dt_val.strftime("%Y-%m-%d")

        seed_events = [
            # Completed earlier this week
            (
                cust_deal_map.get(1),
                "Warehouse attendance walkthrough",
                now_ist - timedelta(days=2, hours=2),
                "Rakesh Sharma, Priya",
            ),
            (
                cust_deal_map.get(3),
                "Showroom site-visit workflow review",
                now_ist - timedelta(days=2) + timedelta(hours=1),
                "Meera Iyer, Priya",
            ),
            # Wrapped up earlier today -> Due for post-call voice log
            (
                cust_deal_map.get(2),
                "Distributor discovery call",
                now_ist - timedelta(hours=2),
                "Rakesh Kumar, Priya",
            ),
            # Upcoming later today -> Prep with Coach
            (
                cust_deal_map.get(1),
                "Mera.work commercial proposal walkthrough",
                now_ist + timedelta(hours=2),
                "Rakesh Sharma, Finance Partner, Priya",
            ),
            # Upcoming tomorrow
            (
                cust_deal_map.get(4),
                "Negotiation & IT security sign-off",
                (now_ist + timedelta(days=1)).replace(hour=11, minute=30),
                "S. Kumar, IT Lead, Priya",
            ),
            # Upcoming in 2 days
            (
                cust_deal_map.get(5),
                "Field team timesheet pilot kickoff",
                (now_ist + timedelta(days=2)).replace(hour=15, minute=0),
                "Ananya Deshmukh, Ops Head, Priya",
            ),
        ]
        events_inserted = 0
        for did, title, start_dt, attendees in seed_events:
            if not did:
                continue
            conn.execute(
                """
                INSERT INTO events (deal_id, title, start_at, end_at, attendees, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (did, title, _fmt_dt(start_dt), _fmt_end(start_dt), attendees, base_time.isoformat()),
            )
            events_inserted += 1

        seed_activities = [
            (
                cust_deal_map.get(3),
                3,
                "Send revised 15-seat annual quote to Meera Iyer",
                _fmt_date(now_ist - timedelta(days=1)),
                "open",
            ),
            (
                cust_deal_map.get(4),
                4,
                "Share Narmada Packaging case study before security call",
                _fmt_date(now_ist),
                "open",
            ),
            (
                cust_deal_map.get(1),
                1,
                "Confirm Rakesh's partner attendance for proposal review",
                _fmt_date(now_ist + timedelta(days=1)),
                "open",
            ),
            (
                cust_deal_map.get(5),
                5,
                "Prepare 7-day pilot onboarding checklist",
                _fmt_date(now_ist + timedelta(days=2)),
                "open",
            ),
            (
                cust_deal_map.get(1),
                1,
                "Complete Okhla warehouse mobile demo",
                _fmt_date(now_ist - timedelta(days=2)),
                "done",
            ),
        ]
        activities_inserted = 0
        for did, cid, title, due_str, status in seed_activities:
            if not did:
                continue
            conn.execute(
                """
                INSERT INTO activities (deal_id, customer_id, title, due_date, status, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (did, cid, title, due_str, status, base_time.isoformat()),
            )
            activities_inserted += 1

        # Sample confirmed voice-agent captures so Sample CRM immediately demonstrates live voice-to-CRM mapping
        sample_plans = [
            (
                "plan_seed_acme_01",
                "Priya",
                "Did a quick 15 minute mobile demo with Rakesh Sharma at Acme Traders. He liked automatic attendance with shift times and monthly reports for 8 warehouse staff, ready for INR 15,000 annual proposal.",
                {
                    "id": "plan_seed_acme_01",
                    "rep": "Priya",
                    "engine": "local",
                    "status": "confirmed",
                    "customer": {
                        "match": {
                            "customer_id": 1,
                            "name": "Rakesh Sharma",
                            "company": "Acme Traders",
                        },
                        "extracted": {"name": "Rakesh Sharma", "company": "Acme Traders"},
                    },
                    "deal_id": cust_deal_map.get(1),
                    "deal": {
                        "stage": "qualified",
                        "amount": 15000,
                        "product": "Attendance & Timesheet Plan",
                        "competitor": None,
                    },
                    "note": "Completed 15-min mobile demo with Rakesh Sharma; strong interest in automatic attendance & monthly shift reports for 8 warehouse staff.",
                    "tasks": [
                        {
                            "title": "Confirm Rakesh's partner attendance for proposal review",
                            "due": _fmt_date(now_ist + timedelta(days=1)),
                        }
                    ],
                    "meeting": {
                        "title": "Mera.work commercial proposal walkthrough",
                        "start": _fmt_dt(now_ist + timedelta(hours=2)),
                        "attendees": ["Rakesh Sharma", "Finance Partner"],
                    },
                    "signals": {
                        "decision_maker": True,
                        "budget_discussed": True,
                        "competitor_mentioned": False,
                        "timeline": "this week",
                    },
                    "receipt": {
                        "ok": True,
                        "customer_id": 1,
                        "deal_id": cust_deal_map.get(1),
                        "stage_before": "contacted",
                        "stage_after": "qualified",
                        "written": [
                            "Deal #1: contacted -> qualified",
                            "Note added",
                            "Meeting: Mera.work commercial proposal walkthrough",
                        ],
                    },
                },
                (now_ist - timedelta(days=1, hours=3)).isoformat(),
            ),
            (
                "plan_seed_lumina_02",
                "Priya",
                "Spoke with Meera Iyer at Lumina Interiors after showroom walkthrough. Sent 15-seat annual proposal at INR 15,000, she wants site-visit attendance tracking before signing.",
                {
                    "id": "plan_seed_lumina_02",
                    "rep": "Priya",
                    "engine": "local",
                    "status": "confirmed",
                    "customer": {
                        "match": {
                            "customer_id": 3,
                            "name": "Meera Iyer",
                            "company": "Lumina Interiors",
                        },
                        "extracted": {"name": "Meera Iyer", "company": "Lumina Interiors"},
                    },
                    "deal_id": cust_deal_map.get(3),
                    "deal": {
                        "stage": "proposal",
                        "amount": 15000,
                        "product": "Studio CRM Annual Plan",
                        "competitor": None,
                    },
                    "note": "Sent 15-seat annual proposal after showroom walkthrough; Meera wants site-visit attendance workflow confirmation.",
                    "tasks": [
                        {
                            "title": "Send revised 15-seat annual quote to Meera Iyer",
                            "due": _fmt_date(now_ist - timedelta(days=1)),
                        }
                    ],
                    "meeting": None,
                    "signals": {
                        "decision_maker": True,
                        "budget_discussed": True,
                        "competitor_mentioned": False,
                        "timeline": "end of month",
                    },
                    "receipt": {
                        "ok": True,
                        "customer_id": 3,
                        "deal_id": cust_deal_map.get(3),
                        "stage_before": "qualified",
                        "stage_after": "proposal",
                        "written": [
                            "Deal #3: qualified -> proposal",
                            "Note added",
                            "Task: Send revised 15-seat annual quote to Meera Iyer",
                        ],
                    },
                },
                (now_ist - timedelta(days=2, hours=1)).isoformat(),
            ),
        ]
        for pid, rep_name, transcript, payload_obj, ts_str in sample_plans:
            conn.execute(
                """
                INSERT INTO plans (id, rep, transcript, payload, status, created_at, confirmed_at)
                VALUES (?, ?, ?, ?, 'confirmed', ?, ?)
                """,
                (pid, rep_name, transcript, json.dumps(payload_obj), ts_str, ts_str),
            )

        for did in deal_ids:
            score(did, persist=True, conn=conn)

    return {
        "customers": len(customers),
        "deals": deals_inserted,
        "notes": notes_inserted,
        "events": events_inserted,
        "activities": activities_inserted,
    }


if __name__ == "__main__":
    counts = seed_db()
    print(
        f"Seeded {counts['customers']} customers, "
        f"{counts['deals']} live deals, {counts['notes']} historical notes, "
        f"{counts['events']} meetings, {counts['activities']} tasks."
    )
