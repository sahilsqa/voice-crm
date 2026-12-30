"""Plan builder: LLM transcript extraction + fuzzy customer matching + enrichment + conversion prediction."""

from __future__ import annotations

import json
import re
import uuid
from datetime import datetime
from typing import Any

from app import enrich as enrich_mod
from app import llm, predict, profile as profile_mod
from app.config import STAGES
from app.db import get_conn, now_iso, row_to_dict, rows_to_dicts
from app.models import (
    CustomerMatch,
    DealSignals,
    ExtractedCustomer,
    ExtractedDeal,
    LLMPlanExtraction,
    MeetingItem,
    PlanCustomerResolution,
    TaskItem,
)

_COMPANY_STOPWORDS = {"pvt", "ltd", "private", "limited", "llp", "inc", "co", "company", "the", "and"}


def _tokenize(text: str | None, drop_company_suffixes: bool = False) -> set[str]:
    if not text:
        return set()
    cleaned = re.sub(r"[^\w\s]", " ", text.lower())
    tokens = {t for t in cleaned.split() if len(t) > 1 or t.isdigit()}
    if drop_company_suffixes and len(tokens - _COMPANY_STOPWORDS) >= 1:
        tokens = tokens - _COMPANY_STOPWORDS
    return tokens


def _digits_only(phone: str | None) -> str:
    if not phone:
        return ""
    d = re.sub(r"\D+", "", phone)
    return d[-10:] if len(d) >= 10 else d


def _dice_overlap(q_tokens: set[str], t_tokens: set[str]) -> float:
    if not q_tokens or not t_tokens:
        return 0.0
    inter = len(q_tokens & t_tokens)
    if inter == 0:
        return 0.0
    return (2.0 * inter) / (len(q_tokens) + len(t_tokens))


def match_customer_records(
    extracted: ExtractedCustomer,
    customers: list[dict[str, Any]],
    transcript: str = "",
) -> PlanCustomerResolution:
    """Fuzzy-match extracted customer against CRM customers (token overlap >= 0.6)."""
    q_name = _tokenize(extracted.name)
    q_comp = _tokenize(extracted.company, drop_company_suffixes=True)
    q_phone = _digits_only(extracted.phone)
    q_email = (extracted.email or "").strip().lower()

    # Fallback: if LLM missed both name and company, check if any DB company/full name appears verbatim in transcript
    if not q_name and not q_comp and transcript:
        t_low = re.sub(r"[^\w\s]", " ", transcript.lower())
        t_words = set(t_low.split())
        for c in customers:
            c_comp = _tokenize(c.get("company"), drop_company_suffixes=True)
            c_name = _tokenize(c.get("name"))
            if c_comp and c_comp.issubset(t_words):
                q_comp = c_comp
                extracted.company = c.get("company")
                break
            if len(c_name) >= 2 and c_name.issubset(t_words):
                q_name = c_name
                extracted.name = c.get("name")
                break

    primary_matches: list[tuple[float, bool, dict[str, Any]]] = []
    name_only_alternates: list[tuple[float, dict[str, Any]]] = []

    for cust in customers:
        c_name = _tokenize(cust.get("name"))
        c_comp = _tokenize(cust.get("company"), drop_company_suffixes=True)
        c_phone = _digits_only(cust.get("phone"))
        c_email = (cust.get("email") or "").strip().lower()

        if q_email and c_email and q_email == c_email:
            primary_matches.append((1.0, True, cust))
            continue
        if q_phone and len(q_phone) == 10 and q_phone == c_phone:
            primary_matches.append((0.99, True, cust))
            continue

        name_ov = _dice_overlap(q_name, c_name)
        comp_ov = _dice_overlap(q_comp, c_comp)

        if q_name and q_comp:
            if comp_ov >= 0.6 and name_ov >= 0.5:
                score = round(0.55 * comp_ov + 0.45 * name_ov, 2)
                primary_matches.append((max(score, 0.85), True, cust))
            elif comp_ov >= 0.6:
                primary_matches.append((round(comp_ov * 0.85, 2), True, cust))
            elif name_ov >= 0.6:
                # Name matched (e.g. Rakesh Kumar when Rakesh at Acme Traders was spoken)
                name_only_alternates.append((round(name_ov, 2), cust))
        elif q_name:
            if name_ov >= 0.6:
                primary_matches.append((round(name_ov, 2), False, cust))
        elif q_comp:
            if comp_ov >= 0.6:
                primary_matches.append((round(comp_ov, 2), True, cust))

    primary_matches.sort(key=lambda item: item[0], reverse=True)
    name_only_alternates.sort(key=lambda item: item[0], reverse=True)

    def _to_cm(conf: float, c: dict[str, Any]) -> CustomerMatch:
        return CustomerMatch(
            customer_id=int(c["id"]),
            name=c["name"],
            company=c.get("company"),
            phone=c.get("phone"),
            email=c.get("email"),
            city=c.get("city"),
            confidence=round(float(conf), 2),
        )

    # If no primary match had company confirmation, fall back to name_only_alternates as primary candidates
    if not primary_matches and name_only_alternates:
        primary_matches = [(sc, False, c) for sc, c in name_only_alternates]
        name_only_alternates = []

    if len(primary_matches) == 0:
        return PlanCustomerResolution(
            match=None,
            candidates=[],
            new_customer=True,
            needs_customer_choice=False,
            extracted=extracted,
        )

    if len(primary_matches) == 1:
        top_score, _, top_cust = primary_matches[0]
        matched = _to_cm(top_score, top_cust)
        # Include any close name collision candidates so rep can switch if needed
        alt_candidates = [_to_cm(top_score, top_cust)] + [
            _to_cm(sc, c) for sc, c in name_only_alternates[:3] if c["id"] != top_cust["id"]
        ]
        return PlanCustomerResolution(
            match=matched,
            candidates=alt_candidates if len(alt_candidates) > 1 else [matched],
            new_customer=False,
            needs_customer_choice=False,
            extracted=extracted,
        )

    # >1 primary matches: check if #1 strictly dominates (e.g. exact full name + company vs partial)
    top_score, top_comp_ok, top_cust = primary_matches[0]
    second_score, _, _ = primary_matches[1]
    all_cands = [_to_cm(sc, c) for sc, _, c in primary_matches[:5]]

    if top_comp_ok and (top_score - second_score >= 0.2):
        matched = _to_cm(top_score, top_cust)
        return PlanCustomerResolution(
            match=matched,
            candidates=all_cands,
            new_customer=False,
            needs_customer_choice=False,
            extracted=extracted,
        )

    return PlanCustomerResolution(
        match=None,
        candidates=all_cands,
        new_customer=False,
        needs_customer_choice=True,
        extracted=extracted,
    )


def _build_extraction_prompt(
    transcript: str,
    today: datetime,
    workspace_id: str | None = None,
) -> str:
    today_iso = today.date().isoformat()
    weekday_name = today.strftime("%A")
    prof = profile_mod.get_profile(workspace_id)
    product_name = prof["product_name"]
    category = prof["category"]
    currency = prof.get("currency") or "INR"
    return f"""Extract a structured CRM update plan from this Indian sales rep voice note ({product_name} — {category}; currency: {currency}).

TODAY_DATE: {today_iso} ({weekday_name})

Rules:
1. Resolve relative dates ("Thursday", "tomorrow", "next week") against TODAY_DATE ({today_iso}, {weekday_name}) into ISO format (YYYY-MM-DD for task due dates, YYYY-MM-DDTHH:MM for meeting start; default time 11:00 if unspecified).
2. deal.stage MUST be one of: {', '.join(STAGES)} — or null if unclear.
3. Never invent numbers, phone numbers, emails, or customer names not present in the transcript; output null when omitted.
4. Write `note` as a crisp 1-3 sentence summary in third person, past tense.
5. Set `signals` booleans accurately (`decision_maker`, `budget_discussed`, `competitor_mentioned`, `timeline`).
6. Add items to `needs_clarification` only when important information is genuinely ambiguous or missing.

TRANSCRIPT:
{transcript}
"""


def build_plan(
    transcript: str,
    rep: str = "Priya",
    workspace_id: str | None = None,
) -> dict[str, Any]:
    """Create and persist a pending CRM write plan with enrichment and win prediction."""
    clean_transcript = (transcript or "").strip()
    if not clean_transcript:
        raise ValueError("Transcript cannot be empty.")

    today = datetime.now()
    prompt = _build_extraction_prompt(clean_transcript, today, workspace_id=workspace_id)
    with profile_mod.workspace_scope(workspace_id):
        raw_extracted = llm.call_structured(prompt, LLMPlanExtraction)
    engine = llm.get_last_engine()

    parsed = LLMPlanExtraction.model_validate(raw_extracted)

    # Enforce allowed stage values
    if parsed.deal.stage:
        st_norm = parsed.deal.stage.strip().lower()
        parsed.deal.stage = st_norm if st_norm in STAGES else None

    with get_conn() as conn:
        if workspace_id is not None:
            all_customers = rows_to_dicts(
                conn.execute(
                    "SELECT * FROM customers WHERE workspace_id = ? ORDER BY id ASC",
                    (workspace_id,),
                ).fetchall()
            )
        else:
            all_customers = rows_to_dicts(
                conn.execute("SELECT * FROM customers ORDER BY id ASC").fetchall()
            )
        resolution = match_customer_records(parsed.customer, all_customers, transcript=clean_transcript)

        matched_cust_row: dict[str, Any] | None = None
        existing_deal: dict[str, Any] | None = None

        if resolution.match is not None:
            matched_cust_row = next(
                (c for c in all_customers if int(c["id"]) == resolution.match.customer_id),
                None,
            )
            if workspace_id is not None:
                existing_deal = row_to_dict(
                    conn.execute(
                        "SELECT * FROM deals WHERE customer_id = ? AND workspace_id = ? AND won IS NULL ORDER BY id DESC LIMIT 1",
                        (resolution.match.customer_id, workspace_id),
                    ).fetchone()
                )
            else:
                existing_deal = row_to_dict(
                    conn.execute(
                        "SELECT * FROM deals WHERE customer_id = ? AND won IS NULL ORDER BY id DESC LIMIT 1",
                        (resolution.match.customer_id,),
                    ).fetchone()
                )
        elif resolution.candidates:
            # Tentatively use top candidate context for preview scoring while keeping needs_customer_choice=True
            matched_cust_row = next(
                (c for c in all_customers if int(c["id"]) == resolution.candidates[0].customer_id),
                None,
            )

    # Prefill missing deal stage/amount from existing open deal when customer matched
    stage_before: str | None = existing_deal["stage"] if existing_deal else None
    effective_stage = parsed.deal.stage or stage_before or "qualified"
    # If rep only said "met/spoke" (defaulted to contacted) on an already-advanced deal, don't regress stage accidentally
    if (
        existing_deal
        and parsed.deal.stage == "contacted"
        and stage_before in ("qualified", "proposal", "negotiation")
    ):
        effective_stage = stage_before

    effective_amount = (
        parsed.deal.amount
        if parsed.deal.amount is not None
        else (existing_deal["amount"] if existing_deal else None)
    )
    effective_competitor = parsed.deal.competitor or (existing_deal.get("competitor") if existing_deal else None)
    effective_product = parsed.deal.product or (existing_deal.get("title") if existing_deal else None)

    deal_payload = ExtractedDeal(
        stage=effective_stage,
        amount=effective_amount,
        product=effective_product,
        competitor=effective_competitor,
    )

    # Enrichment
    if resolution.match is not None and matched_cust_row is not None:
        enrichment = enrich_mod.enrich(matched_cust_row, workspace_id=workspace_id)
    elif resolution.needs_customer_choice and matched_cust_row is not None:
        enrichment = enrich_mod.enrich(matched_cust_row, workspace_id=workspace_id)
    else:
        enrichment = enrich_mod.enrich(parsed.customer.model_dump(), workspace_id=workspace_id)

    # Conversion prediction on proposed post-call deal state
    proposed_touches = (int(existing_deal["touches"]) + 1) if existing_deal else 1
    feature_row = predict.build_deal_feature_row(
        deal=existing_deal or {"source": "field_visit", "reply_latency_hours": 8.0},
        customer=matched_cust_row,
        signal_overrides={
            "stage": effective_stage,
            "amount": effective_amount or 25000,
            "competitor": effective_competitor or parsed.signals.competitor_mentioned,
            "touches": proposed_touches,
            "decision_maker": parsed.signals.decision_maker,
        },
    )
    prediction = predict.score_features(
        feature_row,
        exclude_deal_id=int(existing_deal["id"]) if existing_deal else None,
        workspace_id=workspace_id,
    )

    plan_id = f"plan_{uuid.uuid4().hex[:12]}"
    plan_dict: dict[str, Any] = {
        "id": plan_id,
        "rep": rep or "Priya",
        "transcript": clean_transcript,
        "engine": engine,
        "customer": {
            "match": resolution.match.model_dump() if resolution.match else None,
            "candidates": [c.model_dump() for c in resolution.candidates],
            "new_customer": resolution.new_customer,
            "needs_customer_choice": resolution.needs_customer_choice,
            "extracted": resolution.extracted.model_dump(),
        },
        "deal_id": int(existing_deal["id"]) if (existing_deal and resolution.match) else None,
        "stage_before": stage_before if resolution.match else None,
        "deal": deal_payload.model_dump(),
        "note": parsed.note,
        "tasks": [TaskItem.model_validate(t).model_dump() for t in parsed.tasks],
        "meeting": MeetingItem.model_validate(parsed.meeting).model_dump() if parsed.meeting else None,
        "signals": DealSignals.model_validate(parsed.signals).model_dump(),
        "confidence": round(float(parsed.confidence), 2),
        "needs_clarification": list(parsed.needs_clarification),
        "enrichment": enrichment,
        "prediction": prediction,
        "status": "pending",
    }

    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO plans (id, rep, transcript, payload, status, created_at, confirmed_at, workspace_id)
            VALUES (?, ?, ?, ?, 'pending', ?, NULL, ?)
            """,
            (plan_id, rep or "Priya", clean_transcript, json.dumps(plan_dict), now_iso(), workspace_id),
        )

    return plan_dict
