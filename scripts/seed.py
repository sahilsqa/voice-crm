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

        for did in deal_ids:
            score(did, persist=True, conn=conn)

    return {
        "customers": len(customers),
        "deals": deals_inserted,
        "notes": notes_inserted,
    }


if __name__ == "__main__":
    counts = seed_db()
    print(
        f"Seeded {counts['customers']} customers, "
        f"{counts['deals']} live deals, {counts['notes']} historical notes."
    )
