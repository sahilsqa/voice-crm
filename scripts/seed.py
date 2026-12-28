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
            "coach_messages",
            "coach_sessions",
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

        # Rich historical notes across accounts so reps can inspect full context of what happened
        extra_historical_notes = [
            (
                2,
                "Met Rakesh Kumar at the Jaipur hardware expo. Balaji Hardware runs two warehouses (Sitapura + VKI) and tracks 18 staff on WhatsApp check-ins; requested pricing brochure.",
                "Met Rakesh Kumar from Balaji Hardware at Jaipur expo, 18 staff across two warehouses using WhatsApp for check-ins.",
                now_ist - timedelta(days=5, hours=3),
            ),
            (
                3,
                "Walked through Indiranagar showroom with Meera Iyer. Lumina Interiors has 15 project consultants visiting client sites daily and needs GPS-verified site check-in + timesheets.",
                "Visited Meera Iyer at Lumina Interiors showroom, 15 site consultants need mobile check-in and weekly timesheets.",
                now_ist - timedelta(days=4, hours=2),
            ),
            (
                3,
                "Sent INR 15,000 Studio CRM Annual Plan proposal to Meera. She confirmed budget is approved pending site-visit photo verification workflow.",
                "Sent Meera the 15,000 annual quote, budget looks good once we confirm site-visit attendance flow.",
                now_ist - timedelta(days=2, hours=1),
            ),
            (
                4,
                "Product walkthrough with S. Kumar and factory floor supervisor at Kumar & Sons (Coimbatore). 120 staff across 2 shifts; strong interest in biometric-free mobile attendance & overtime reports.",
                "Demoed shift attendance and overtime tracking to S. Kumar at Kumar & Sons for 120 manufacturing staff.",
                now_ist - timedelta(days=6, hours=1),
            ),
            (
                4,
                "Commercial terms discussion: S. Kumar requested INR 85,000 annual enterprise package with IT security review before final PO sign-off.",
                "S. Kumar agreed on 85,000 annual scope pending IT security review next call.",
                now_ist - timedelta(days=3, hours=4),
            ),
            (
                5,
                "Discovery call with Ananya Deshmukh (Ops Head, Sahyadri Logistics Pune). 55 dispatch & hub coordinators lack live shift visibility; currently losing 6 hours/week reconciling Excel timesheets.",
                "Spoke to Ananya at Sahyadri Logistics, 55 hub staff reconciling Excel sheets manually every week.",
                now_ist - timedelta(days=4, hours=5),
            ),
            (
                5,
                "Shared INR 42,000 annual proposal + 7-day pilot plan with Ananya. She wants Pune Chakan hub to pilot first before western corridor rollout.",
                "Sent 42,000 proposal to Sahyadri Logistics, Ananya wants a 7-day Chakan hub pilot first.",
                now_ist - timedelta(days=1, hours=6),
            ),
            (
                6,
                "Met Ananya Patel at Narmada Packaging (Ahmedabad). 45 packaging unit workers + 6 dispatch reps; interested in Mera.work attendance & productivity dashboards at INR 24,000/yr.",
                "Met Ananya Patel at Narmada Packaging, interested in 24,000 plan for 45 plant staff.",
                now_ist - timedelta(days=5, hours=1),
            ),
            (
                7,
                "Deep-dive with Vikram Malhotra at NorthStar Meditech (Gurugram). Field medical device engineers across NCR need automated visit logs + daily activity summaries (INR 54,000 deal).",
                "Detailed call with Vikram Malhotra at NorthStar Meditech, needs field engineer activity logs for 54,000.",
                now_ist - timedelta(days=3, hours=2),
            ),
            (
                7,
                "Completed DPDP & data-residency security review with NorthStar IT. Procurement asked for redlined MSA before Friday close.",
                "Cleared NorthStar Meditech IT security check, procurement wants final MSA redline.",
                now_ist - timedelta(days=1, hours=4),
            ),
            (
                8,
                "Introductory call with Harish Nair (Malabar Spice Exports, Kochi). Exploring Mera.work for 70 grading & cold-storage staff; currently using manual punch cards.",
                "Intro call with Harish Nair at Malabar Spice Exports, 70 staff on punch cards, budget around 65,000.",
                now_ist - timedelta(days=4, hours=3),
            ),
            (
                9,
                "Shared Tally Prime payroll export demo with Deepak Agarwal at Shreeji Steel & Tubes (Kolkata). Proposal of INR 22,000 under partner review.",
                "Showed Tally payroll export to Deepak Agarwal at Shreeji Steel, 22,000 proposal with partner.",
                now_ist - timedelta(days=2, hours=5),
            ),
            (
                10,
                "Qualified Deccan CloudWorks (Hyderabad) with Kavita Reddy. Hybrid engineering team of 60 wants automated timesheets & productivity reporting (INR 36,000).",
                "Qualified Kavita Reddy at Deccan CloudWorks, 60 hybrid engineers need automated timesheets.",
                now_ist - timedelta(days=3, hours=6),
            ),
            (
                12,
                "Negotiation call with Farhan Shaikh at Konkan ColdChain (Mumbai). Pilot across 22 cold-chain drivers reduced late check-ins by 38%; reviewing INR 32,000 annual contract.",
                "Konkan ColdChain pilot cut late check-ins by 38 percent, Farhan reviewing 32,000 annual contract.",
                now_ist - timedelta(days=1, hours=2),
            ),
        ]
        for cid, body, transcript, note_dt in extra_historical_notes:
            did = cust_deal_map.get(cid)
            if not did:
                continue
            conn.execute(
                """
                INSERT INTO notes (customer_id, deal_id, rep, body, transcript, created_at)
                VALUES (?, ?, 'Priya', ?, ?, ?)
                """,
                (cid, did, body, transcript, note_dt.isoformat()),
            )
            notes_inserted += 1

        seed_activities = [
            # Open overdue / due-today / upcoming tasks
            (
                cust_deal_map.get(3),
                3,
                "Send revised 15-seat annual quote to Meera Iyer",
                _fmt_date(now_ist - timedelta(days=1)),
                "open",
            ),
            (
                cust_deal_map.get(7),
                7,
                "Share redlined MSA with NorthStar Meditech procurement",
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
                cust_deal_map.get(12),
                12,
                "Collect signed INR 32,000 annual PO from Farhan Shaikh",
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
                "Prepare 7-day Chakan hub pilot onboarding checklist",
                _fmt_date(now_ist + timedelta(days=2)),
                "open",
            ),
            (
                cust_deal_map.get(9),
                9,
                "Follow up with Deepak Agarwal on partner quote approval",
                _fmt_date(now_ist + timedelta(days=2)),
                "open",
            ),
            # Completed historical activities (shows what already happened!)
            (
                cust_deal_map.get(1),
                1,
                "Completed Okhla warehouse mobile attendance demo",
                _fmt_date(now_ist - timedelta(days=2)),
                "done",
            ),
            (
                cust_deal_map.get(3),
                3,
                "Sent Studio CRM Annual Plan proposal & showroom walkthrough summary",
                _fmt_date(now_ist - timedelta(days=2)),
                "done",
            ),
            (
                cust_deal_map.get(4),
                4,
                "Completed 2-shift manufacturing demo with S. Kumar & floor supervisor",
                _fmt_date(now_ist - timedelta(days=4)),
                "done",
            ),
            (
                cust_deal_map.get(5),
                5,
                "Delivered INR 42,000 proposal & 7-day pilot rollout timeline",
                _fmt_date(now_ist - timedelta(days=1)),
                "done",
            ),
            (
                cust_deal_map.get(7),
                7,
                "Passed NorthStar Meditech IT & DPDP data-residency questionnaire",
                _fmt_date(now_ist - timedelta(days=1)),
                "done",
            ),
            (
                cust_deal_map.get(9),
                9,
                "Sent Tally Prime monthly attendance export sample",
                _fmt_date(now_ist - timedelta(days=2)),
                "done",
            ),
            (
                cust_deal_map.get(12),
                12,
                "Wrapped 22-driver cold-chain attendance pilot (38% fewer late check-ins)",
                _fmt_date(now_ist - timedelta(days=1)),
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

        # Sample synced AI Agent sessions so MeraCRM immediately showcases conversational AI capture
        sample_coach_sessions = [
            (
                "cs_seed_sahyadri_01",
                5,
                cust_deal_map.get(5),
                "Priya",
                {
                    "decision_maker": True,
                    "budget": "42000",
                    "amount": 42000,
                    "timeline": "this month",
                    "competitor": "Excel spreadsheets",
                    "pain": "55 hub coordinators spend 6 hrs/week manually reconciling Excel timesheets",
                    "next_step": "Prepare 7-day Chakan hub pilot onboarding checklist",
                    "industry": "logistics",
                    "stage": "proposal",
                },
                0.79,
                None,
                (now_ist - timedelta(days=1, hours=5)).isoformat(),
                "Spoke with Ananya Deshmukh at Sahyadri Logistics. She signs off on the 42,000 annual plan, wants a 7-day pilot at their Chakan hub this month to replace manual Excel timesheets.",
                "Great progress — Ananya is confirmed as decision-maker at INR 42,000 with a clear Chakan hub pilot. Synced to MeraCRM and added your pilot checklist task.",
            ),
            (
                "cs_seed_northstar_02",
                7,
                cust_deal_map.get(7),
                "Priya",
                {
                    "decision_maker": True,
                    "budget": "54000",
                    "amount": 54000,
                    "timeline": "this Friday",
                    "competitor": "Zoho",
                    "pain": "No real-time visibility into NCR field biomedical engineer visits",
                    "next_step": "Share redlined MSA with NorthStar Meditech procurement",
                    "industry": "healthcare",
                    "stage": "negotiation",
                },
                0.86,
                None,
                (now_ist - timedelta(days=1, hours=2)).isoformat(),
                "Vikram Malhotra at NorthStar Meditech cleared IT security and wants the redlined MSA to close our 54,000 deal by Friday instead of Zoho.",
                "Strong closing signal — NorthStar cleared security at INR 54,000 against Zoho. Synced to MeraCRM and flagged the redlined MSA task.",
            ),
        ]
        for sid, cid, did, rep_name, slots_obj, prob, sched_obj, ts_str, rep_text, ai_text in sample_coach_sessions:
            if not did:
                continue
            conn.execute(
                """
                INSERT INTO coach_sessions (id, customer_id, deal_id, rep, slots, last_probability, scheduled, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (sid, cid, did, rep_name, json.dumps(slots_obj), prob, sched_obj, ts_str, ts_str),
            )
            conn.execute(
                "INSERT INTO coach_messages (session_id, role, content, payload, created_at) VALUES (?, 'rep', ?, NULL, ?)",
                (sid, rep_text, ts_str),
            )
            conn.execute(
                "INSERT INTO coach_messages (session_id, role, content, payload, created_at) VALUES (?, 'coach', ?, ?, ?)",
                (sid, ai_text, json.dumps({"engine": "local", "notes": {"private_notes": ai_text, "talking_points": []}}), ts_str),
            )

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
