"""Customer & company enrichment adapter (Apollo.io with 30-day SQLite cache + mock-apollo fallback)."""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx

from app.config import get_apollo_api_key, get_seed_customers_path
from app.db import get_conn, now_iso, row_to_dict

logger = logging.getLogger("groundvoice.enrich")


def _norm(val: str | None) -> str:
    if not val:
        return ""
    return re.sub(r"[^a-z0-9]+", " ", val.lower()).strip()


def _employees_band(n: int | None) -> str:
    if not n or n <= 0:
        return "11-50"
    if n <= 10:
        return "1-10"
    if n <= 50:
        return "11-50"
    if n <= 200:
        return "51-200"
    if n <= 500:
        return "201-500"
    return "500+"


def _revenue_band(rev_inr: int | None) -> str:
    if not rev_inr or rev_inr <= 0:
        return "₹1-5 Cr"
    cr = rev_inr / 10_000_000.0
    if cr < 1.0:
        return "<₹1 Cr"
    if cr <= 5.0:
        return "₹1-5 Cr"
    if cr <= 20.0:
        return "₹5-20 Cr"
    return "₹20+ Cr"


def _count_past_notes(
    customer_id: int | None,
    workspace_id: str | None = None,
) -> int:
    if not customer_id:
        return 0
    try:
        with get_conn() as conn:
            if workspace_id is not None:
                row = conn.execute(
                    "SELECT COUNT(*) AS cnt FROM notes WHERE customer_id = ? AND workspace_id = ?",
                    (customer_id, workspace_id),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT COUNT(*) AS cnt FROM notes WHERE customer_id = ?",
                    (customer_id,),
                ).fetchone()
            return int(row["cnt"]) if row else 0
    except Exception:
        return 0


def _crm_badge(note_count: int) -> str:
    if note_count <= 0:
        return "crm: 0 past notes"
    if note_count == 1:
        return "crm: 1 past note"
    return f"crm: {note_count} past notes"


def _load_cached_enrichment(
    customer_id: int | None,
    expected_provider: str,
    workspace_id: str | None = None,
) -> dict[str, Any] | None:
    if not customer_id:
        return None
    try:
        with get_conn() as conn:
            if workspace_id is not None:
                row = row_to_dict(
                    conn.execute(
                        "SELECT provider, payload, fetched_at FROM enrichments WHERE customer_id = ? AND workspace_id = ? ORDER BY id DESC LIMIT 1",
                        (customer_id, workspace_id),
                    ).fetchone()
                )
            else:
                row = row_to_dict(
                    conn.execute(
                        "SELECT provider, payload, fetched_at FROM enrichments WHERE customer_id = ? ORDER BY id DESC LIMIT 1",
                        (customer_id,),
                    ).fetchone()
                )
        if not row or row.get("provider") != expected_provider:
            return None
        fetched = datetime.fromisoformat(row["fetched_at"])
        if fetched.tzinfo is None:
            fetched = fetched.replace(tzinfo=timezone.utc)
        if datetime.now(timezone.utc) - fetched > timedelta(days=30):
            return None
        payload = json.loads(row["payload"])
        # Refresh dynamic CRM note count badge
        note_cnt = _count_past_notes(customer_id, workspace_id=workspace_id)
        badges = [b for b in payload.get("source_badges", []) if not b.startswith("crm:")]
        badges.append(_crm_badge(note_cnt))
        payload["source_badges"] = badges
        return payload
    except Exception:
        return None


def _save_cached_enrichment(
    customer_id: int | None,
    provider: str,
    payload: dict[str, Any],
    workspace_id: str | None = None,
) -> None:
    if not customer_id or provider == "none":
        return
    try:
        with get_conn() as conn:
            conn.execute(
                "INSERT INTO enrichments (customer_id, provider, payload, fetched_at, workspace_id) VALUES (?, ?, ?, ?, ?)",
                (customer_id, provider, json.dumps(payload), now_iso(), workspace_id),
            )
    except Exception:
        pass


def _build_summary(
    comp_name: str,
    industry: str,
    employees: int | None,
    city: str,
    rev_band: str,
    contact_name: str,
    contact_title: str,
    description: str | None = None,
) -> str:
    ind_clean = (industry or "B2B").replace("_", " ")
    first = description.strip().rstrip(".") + "." if description else (
        f"{comp_name or 'Company'} is a {city or 'regional'} {ind_clean} business"
        + (f" with ~{employees} staff" if employees else "")
        + f" ({rev_band} revenue band)."
    )
    second = (
        f"{contact_name or 'Primary contact'} serves as {contact_title or 'key contact'}"
        + (f" in {city}, overseeing {employees}-person operations ({rev_band})." if description and employees else ".")
    )
    return f"{first} {second}".strip()


def _enrich_via_apollo(customer: dict[str, Any], api_key: str, note_cnt: int) -> dict[str, Any]:
    headers = {
        "x-api-key": api_key,
        "Content-Type": "application/json",
        "Cache-Control": "no-cache",
    }
    name = customer.get("name") or ""
    company = customer.get("company") or ""
    domain = customer.get("domain") or ""

    person: dict[str, Any] = {}
    org: dict[str, Any] = {}

    with httpx.Client(timeout=12.0) as client:
        if name or company or domain:
            match_body: dict[str, Any] = {}
            if name:
                match_body["name"] = name
            if company:
                match_body["organization_name"] = company
            if domain:
                match_body["domain"] = domain
            resp = client.post("https://api.apollo.io/v1/people/match", headers=headers, json=match_body)
            if resp.status_code == 200:
                data = resp.json()
                person = data.get("person") or {}
                org = person.get("organization") or data.get("organization") or {}

        if not org and domain:
            resp_org = client.get(
                "https://api.apollo.io/v1/organizations/enrich",
                headers=headers,
                params={"domain": domain},
            )
            if resp_org.status_code == 200:
                org = resp_org.json().get("organization") or {}

    if not person and not org:
        raise LookupError("No matching Apollo record found.")

    employees = org.get("estimated_num_employees") or customer.get("employees") or 25
    annual_rev = org.get("annual_revenue")
    rev_inr = int(annual_rev * 84) if isinstance(annual_rev, (int, float)) else customer.get("revenue_inr")
    rev_band = _revenue_band(rev_inr)
    comp_name = org.get("name") or company
    city = org.get("city") or customer.get("city") or ""
    industry = org.get("industry") or customer.get("industry") or "B2B"
    contact_name = person.get("name") or name
    contact_title = person.get("title") or customer.get("title") or "Contact"
    seniority = person.get("seniority") or customer.get("seniority") or "manager"
    tech_raw = org.get("current_technologies") or []
    tech = [t.get("name", str(t)) if isinstance(t, dict) else str(t) for t in tech_raw[:5]]

    signals: list[str] = []
    if org.get("founded_year"):
        signals.append(f"operating since {org['founded_year']}")
    if tech:
        signals.append(f"stack: {', '.join(tech[:3])}")

    return {
        "provider": "apollo",
        "company": {
            "name": comp_name,
            "domain": org.get("primary_domain") or domain,
            "industry": industry,
            "employees": int(employees),
            "employees_band": _employees_band(int(employees)),
            "revenue_band": rev_band,
            "city": city,
            "founded": org.get("founded_year"),
            "tech": tech,
        },
        "contact": {
            "name": contact_name,
            "title": contact_title,
            "seniority": seniority,
            "linkedin": person.get("linkedin_url"),
            "email": person.get("email") or customer.get("email"),
        },
        "signals": signals or ["active B2B organization"],
        "summary": _build_summary(
            comp_name,
            industry,
            int(employees),
            city,
            rev_band,
            contact_name,
            contact_title,
            org.get("short_description"),
        ),
        "source_badges": ["apollo: organization", _crm_badge(note_cnt)],
    }


def _find_seed_record(customer: dict[str, Any]) -> dict[str, Any] | None:
    seed_path = get_seed_customers_path()
    if not seed_path.exists():
        return None
    try:
        records = json.loads(seed_path.read_text(encoding="utf-8"))
    except Exception:
        return None

    cid = customer.get("id") or customer.get("customer_id")
    if cid is not None:
        for rec in records:
            if rec.get("id") == int(cid):
                return rec

    q_comp = _norm(customer.get("company"))
    q_domain = _norm(customer.get("domain"))
    q_name = _norm(customer.get("name"))

    for rec in records:
        if q_domain and q_domain == _norm(rec.get("domain")):
            return rec
        if q_comp and q_comp == _norm(rec.get("company")):
            return rec

    for rec in records:
        if q_name and q_name == _norm(rec.get("name")):
            return rec
    return None


def _enrich_via_mock(customer: dict[str, Any], note_cnt: int) -> dict[str, Any]:
    seed = _find_seed_record(customer)
    if not seed and not (customer.get("id") or customer.get("customer_id")):
        return {
            "provider": "none",
            "error": "No seeded profile found for new prospect",
        }

    prof = (seed or {}).get("profile") or {}
    comp_name = (seed or {}).get("company") or customer.get("company") or "Unknown Company"
    domain = (seed or {}).get("domain") or customer.get("domain") or ""
    industry = prof.get("industry") or customer.get("industry") or "trading"
    employees = int(prof.get("employees") or customer.get("employees") or 25)
    rev_inr = prof.get("revenue_inr") or customer.get("revenue_inr")
    rev_band = _revenue_band(rev_inr)
    city = prof.get("city") or customer.get("city") or "India"
    founded = prof.get("founded")
    tech = list(prof.get("tech") or [])
    contact_name = (seed or {}).get("name") or customer.get("name") or ""
    contact_title = prof.get("contact_title") or customer.get("title") or "Owner"
    seniority = prof.get("seniority") or customer.get("seniority") or "owner"
    email = (seed or {}).get("email") or customer.get("email")
    signals = list(prof.get("signals") or [f"{city} field operations"])

    summary = _build_summary(
        comp_name=comp_name,
        industry=industry,
        employees=employees,
        city=city,
        rev_band=rev_band,
        contact_name=contact_name,
        contact_title=contact_title,
        description=prof.get("description"),
    )

    return {
        "provider": "mock-apollo",
        "company": {
            "name": comp_name,
            "domain": domain,
            "industry": industry.replace("_", " "),
            "employees": employees,
            "employees_band": _employees_band(employees),
            "revenue_band": rev_band,
            "city": city,
            "founded": founded,
            "tech": tech,
        },
        "contact": {
            "name": contact_name,
            "title": contact_title,
            "seniority": seniority,
            "linkedin": None,
            "email": email,
        },
        "signals": signals,
        "summary": summary,
        "source_badges": ["mock-apollo: organization", _crm_badge(note_cnt)],
    }


def enrich(
    customer: dict[str, Any] | None,
    workspace_id: str | None = None,
) -> dict[str, Any]:
    """Enrich a customer record via Apollo.io or deterministic mock-apollo."""
    if not customer:
        return {"provider": "none", "error": "No customer details to enrich"}

    try:
        eff_ws = (
            workspace_id
            if workspace_id is not None
            else (customer.get("workspace_id") if isinstance(customer, dict) else None)
        )
        cid = customer.get("id") or customer.get("customer_id")
        cid_int = int(cid) if cid is not None else None
        note_cnt = _count_past_notes(cid_int, workspace_id=eff_ws)
        apollo_key = get_apollo_api_key()
        target_provider = "apollo" if apollo_key else "mock-apollo"

        cached = _load_cached_enrichment(
            cid_int, expected_provider=target_provider, workspace_id=eff_ws
        )
        if cached:
            return cached

        if apollo_key:
            try:
                result = _enrich_via_apollo(customer, apollo_key, note_cnt)
                _save_cached_enrichment(cid_int, "apollo", result, workspace_id=eff_ws)
                return result
            except Exception as exc:
                logger.warning("Apollo enrichment failed (%s); falling back to mock-apollo.", exc.__class__.__name__)

        result = _enrich_via_mock(customer, note_cnt)
        if result.get("provider") == "mock-apollo":
            _save_cached_enrichment(cid_int, "mock-apollo", result, workspace_id=eff_ws)
        return result
    except Exception as exc:
        logger.warning("Enrichment error: %s", exc.__class__.__name__)
        return {"provider": "none", "error": "Enrichment unavailable"}
