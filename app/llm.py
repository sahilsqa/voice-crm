"""Structured LLM caller with automatic fallback chain:
1. OpenAI-compatible `/chat/completions` (e.g. DeepSeek) when FALLBACK_API_KEY is present
2. Deterministic local rule-based extractor when no external keys are configured or reachable
"""

from __future__ import annotations

import contextvars
import hashlib
import json
import logging
import re
from collections.abc import Iterable, Iterator
from datetime import date, datetime, timedelta
from typing import Any, Literal

import httpx
from pydantic import BaseModel

from app import profile as profile_mod
from app.config import (
    STAGES,
    get_fallback_api_key,
    get_fallback_base_url,
    get_fallback_model,
)

logger = logging.getLogger("groundvoice.llm")

_LAST_ENGINE: contextvars.ContextVar[str] = contextvars.ContextVar(
    "last_llm_engine",
    default="local",
)


def _fallback_engine_name() -> str:
    """Label for the OpenAI-compatible provider actually configured (e.g. deepseek)."""
    base = get_fallback_base_url().lower()
    model = get_fallback_model().lower()
    for name in ("deepseek", "openai", "groq", "openrouter", "together", "fireworks", "ollama"):
        if name in base or name in model:
            return name
    return "fallback"


def get_last_engine() -> str:
    return _LAST_ENGINE.get()


def set_last_engine(engine: str) -> None:
    _LAST_ENGINE.set(engine)


def _schema_to_json(schema: type[BaseModel] | dict[str, Any]) -> dict[str, Any]:
    if isinstance(schema, dict):
        return schema
    if hasattr(schema, "model_json_schema"):
        return schema.model_json_schema()
    raise TypeError(f"Unsupported schema type: {type(schema)}")


def _strip_json_fences(raw_text: str) -> str:
    text = raw_text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text)
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end != -1 and end > start:
        return text[start : end + 1]
    return text


def _validate_output(
    data: dict[str, Any],
    schema: type[BaseModel] | dict[str, Any],
) -> dict[str, Any]:
    if isinstance(schema, type) and issubclass(schema, BaseModel):
        validated = schema.model_validate(data)
        return validated.model_dump()
    return data


def _build_openai_chat_payload(
    prompt: str,
    schema: type[BaseModel] | dict[str, Any],
    *,
    max_tokens: int = 400,
    stream: bool = False,
    workspace_id: str | None = None,
) -> dict[str, Any]:
    json_schema = _schema_to_json(schema)
    prof = profile_mod.get_profile(workspace_id)
    product_name = prof["product_name"]
    category = prof["category"]
    system_msg = (
        f"You are a precise JSON extraction engine for an Indian B2B sales CRM ({product_name}, {category}). "
        "Return ONLY valid JSON conforming strictly to this JSON schema:\n"
        + json.dumps(json_schema)
    )
    payload: dict[str, Any] = {
        "model": get_fallback_model(),
        "messages": [
            {"role": "system", "content": system_msg},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.1,
        "max_tokens": int(max_tokens),
        "response_format": {"type": "json_object"},
    }
    if stream:
        payload["stream"] = True
    return payload


def _call_openai_compatible(
    prompt: str,
    schema: type[BaseModel] | dict[str, Any],
    api_key: str,
    max_tokens: int = 400,
    workspace_id: str | None = None,
) -> dict[str, Any]:
    base_url = get_fallback_base_url()
    endpoint = f"{base_url}/chat/completions"
    payload = _build_openai_chat_payload(
        prompt, schema, max_tokens=max_tokens, stream=False, workspace_id=workspace_id
    )
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    with httpx.Client(timeout=25.0) as client:
        resp = client.post(endpoint, headers=headers, json=payload)
        resp.raise_for_status()
        body = resp.json()
    content = body["choices"][0]["message"]["content"]
    parsed = json.loads(_strip_json_fences(content))
    return _validate_output(parsed, schema)


def stream_structured(
    prompt: str,
    schema: type[BaseModel] | dict[str, Any],
    api_key: str,
    max_tokens: int = 220,
    workspace_id: str | None = None,
) -> Iterator[str]:
    """Stream content deltas from an OpenAI-compatible `/chat/completions` SSE response."""
    if not api_key:
        raise ValueError("Missing API key for streaming LLM request.")
    base_url = get_fallback_base_url()
    endpoint = f"{base_url}/chat/completions"
    payload = _build_openai_chat_payload(
        prompt, schema, max_tokens=max_tokens, stream=True, workspace_id=workspace_id
    )
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    with httpx.Client(timeout=25.0) as client:
        with client.stream("POST", endpoint, headers=headers, json=payload) as resp:
            resp.raise_for_status()
            for raw_line in resp.iter_lines():
                line = (raw_line or "").strip()
                if not line or not line.startswith("data:"):
                    continue
                data_str = line[5:].strip()
                if data_str == "[DONE]":
                    break
                try:
                    chunk = json.loads(data_str)
                except json.JSONDecodeError:
                    continue
                choices = chunk.get("choices")
                if not choices:
                    continue
                delta = choices[0].get("delta") or {}
                content = delta.get("content")
                if content:
                    yield str(content)


# --- Deterministic rule-based local fallback (used when no API keys are configured) ---

_WEEKDAYS = {
    "monday": 0,
    "mon": 0,
    "tuesday": 1,
    "tue": 1,
    "tues": 1,
    "wednesday": 2,
    "wed": 2,
    "thursday": 3,
    "thu": 3,
    "thur": 3,
    "thurs": 3,
    "friday": 4,
    "fri": 4,
    "saturday": 5,
    "sat": 5,
    "sunday": 6,
    "sun": 6,
}


def _extract_reference_date(prompt: str) -> date:
    m = re.search(r"TODAY_DATE:\s*(\d{4}-\d{2}-\d{2})", prompt)
    if not m:
        m = re.search(r"(\d{4}-\d{2}-\d{2})", prompt)
    if m:
        try:
            return date.fromisoformat(m.group(1))
        except ValueError:
            pass
    return datetime.now().date()


def _resolve_relative_date(text: str, ref_date: date) -> tuple[str | None, str | None]:
    low = text.lower()
    if "day after tomorrow" in low or "parson" in low:
        return (ref_date + timedelta(days=2)).isoformat(), "in 2 days"
    if "tomorrow" in low or re.search(r"\bkal\b", low):
        return (ref_date + timedelta(days=1)).isoformat(), "tomorrow"
    if "today" in low or "tonight" in low or re.search(r"\baaj\b", low):
        return ref_date.isoformat(), "today"

    for name, wk in _WEEKDAYS.items():
        if re.search(rf"\b{name}\b", low):
            delta = (wk - ref_date.weekday()) % 7
            if delta == 0:
                delta = 7
            return (ref_date + timedelta(days=delta)).isoformat(), f"by {name.capitalize()}"

    if "next week" in low:
        return (ref_date + timedelta(days=7)).isoformat(), "next week"
    if "this week" in low:
        return (ref_date + timedelta(days=2)).isoformat(), "this week"
    return None, None


def _parse_inr_amount(text: str) -> int | None:
    # Match lakh / lac expressions first (e.g. 1.5 lakh, ₹2 lakhs)
    m_lakh = re.search(r"(?:₹|rs\.?|inr)?\s*(\d+(?:\.\d+)?)\s*(?:lakh|lakhs|lac|lacs)\b", text, re.IGNORECASE)
    if m_lakh:
        return int(round(float(m_lakh.group(1)) * 100000))

    # Match k shorthand (e.g. ₹15k, 25k)
    m_k = re.search(r"(?:₹|rs\.?|inr)?\s*(\d+(?:\.\d+)?)\s*k\b", text, re.IGNORECASE)
    if m_k:
        return int(round(float(m_k.group(1)) * 1000))

    # Match explicit currency numbers (e.g. ₹15,000 or Rs 15,000 or INR 15000)
    m_curr = re.search(r"(?:₹|rs\.?|inr)\s*([\d,]{3,12})", text, re.IGNORECASE)
    if m_curr:
        digits = m_curr.group(1).replace(",", "")
        if digits.isdigit():
            return int(digits)

    # Match plain number followed by optional currency and plan/deal/worth/annual/per year
    m_ctx = re.search(
        r"\b(\d{1,3}(?:,\d{2,3})+|\d{4,8})(?:\s*(?:₹|rs\.?|inr|rupees))?\s+(?:annual|annually|a\s+year|per\s+year|yearly|per\s+annum|monthly|plan|package|deal|quote|proposal|total)\b",
        text,
        re.IGNORECASE,
    )
    if m_ctx:
        digits = m_ctx.group(1).replace(",", "")
        if digits.isdigit():
            return int(digits)
    return None


def _extract_transcript_from_prompt(prompt: str) -> str:
    marker = "TRANSCRIPT:"
    if marker in prompt:
        after = prompt.split(marker, 1)[1].strip()
        if "\n---" in after:
            after = after.split("\n---", 1)[0].strip()
        return after.strip().strip('"')
    return prompt.strip()


def _local_extract_plan(
    prompt: str,
    workspace_id: str | None = None,
) -> dict[str, Any]:
    ref_date = _extract_reference_date(prompt)
    transcript = _extract_transcript_from_prompt(prompt)
    low = transcript.lower()

    # 1. Phone & email
    email_m = re.search(r"[\w.+-]+@[\w-]+\.[\w.-]+", transcript)
    email = email_m.group(0) if email_m else None

    phone_m = re.search(r"(?:\+91[-\s]?)?[6-9]\d{4}[-\s]?\d{5}\b", transcript)
    phone = phone_m.group(0) if phone_m else None

    # 2. Customer name & company
    cust_name: str | None = None
    company: str | None = None

    patterns = [
        r"(?i:met|spoke\s+(?:to|with)|talked\s+(?:to|with)|called|visited|with)\s+([A-Z][a-zA-Z.]*(?:\s+[A-Z][a-zA-Z]+){0,2})\s+(?i:at|from|of)\s+([A-Z][A-Za-z0-9&' -]{1,40}?)(?=[.,;]|(?:\s+(?i:today|yesterday|he|she|they|who|and|regarding|about|for)\b)|$)",
        r"(?i:met|spoke\s+(?:to|with)|talked\s+(?:to|with)|called|visited)\s+([A-Z][a-zA-Z.]*(?:\s+[A-Z][a-zA-Z]+){0,2})\s*\(([^)]+)\)",
        r"(?i:met|spoke\s+(?:to|with)|talked\s+(?:to|with)|called|visited)\s+([A-Z][a-zA-Z.]*(?:\s+[A-Z][a-zA-Z]+){0,2}?)(?=[.,;]|(?:\s+(?i:today|yesterday|this|on|about|regarding|for|he|she|they|wants|is|was)\b)|$)",
    ]
    for idx, pat in enumerate(patterns):
        m = re.search(pat, transcript)
        if m:
            cust_name = m.group(1).strip(" .,")
            if idx in (0, 1) and m.lastindex and m.lastindex >= 2:
                company = m.group(2).strip(" .,")
            break

    if cust_name:
        cust_name = re.sub(
            r"^(?:(?:mr|mrs|ms|miss|dr|prof|shri|sri|smt)\.?\s+)+",
            "",
            cust_name,
            flags=re.IGNORECASE,
        ).strip(" .,") or None
        if cust_name and re.fullmatch(_FILLER_TOKEN_CORE, cust_name, flags=re.IGNORECASE):
            cust_name = None

    if not company:
        comp_m = re.search(
            r"\b(?:at|from)\s+([A-Z][A-Za-z0-9&]+(?:\s+[A-Z][A-Za-z0-9&]+){0,3})\b",
            transcript,
        )
        if comp_m:
            cand_comp = comp_m.group(1).strip()
            if cand_comp.lower() not in _WEEKDAYS:
                company = cand_comp

    if company:
        comp_tokens = [
            tok
            for tok in company.split()
            if not re.fullmatch(_FILLER_TOKEN_CORE, tok.strip(".,;"), flags=re.IGNORECASE)
        ]
        company = " ".join(comp_tokens).strip(" .,") or None

    # 3. Amount & product
    amount = _parse_inr_amount(transcript)
    product: str | None = None
    prod_m = re.search(
        r"\b(annual\s+plan|starter\s+plan|enterprise\s+plan|monthly\s+plan|pilot\s+plan|field\s+suite|team\s+plan|[a-z]+\s+plan)\b",
        transcript,
        re.IGNORECASE,
    )
    if prod_m:
        raw_prod = prod_m.group(1).strip()
        # Strip leading articles/Filler words
        raw_prod = re.sub(r"^(?:the|a|an|in|for|our)\s+", "", raw_prod, flags=re.IGNORECASE)
        product = raw_prod[:1].upper() + raw_prod[1:]

    # 4. Competitor
    competitor: str | None = None
    prof = profile_mod.get_profile(workspace_id)
    for cp in _build_plan_competitor_patterns(prof):
        cm = re.search(cp, transcript, re.IGNORECASE)
        if cm:
            competitor = cm.group(1).strip()
            break

    # 5. Stage
    stage: str | None = None
    if re.search(r"\b(signed|closed\s+won|paid|order\s+confirmed|deal\s+won)\b", low):
        stage = "won"
    elif re.search(r"\b(lost|not\s+interested|went\s+with|dropped|rejected)\b", low):
        stage = "lost"
    elif re.search(r"\b(negotiat\w*|discount|counter\s*offer|final\s+terms|bargain\w*)\b", low):
        stage = "negotiation"
    elif re.search(r"\b(proposal|quotation|quote|pricing\s+sheet|estimate)\b", low):
        stage = "proposal"
    elif re.search(r"\b(interested|qualified|demo\s+done|liked\s+the\s+demo|budget)\b", low):
        stage = "qualified"
    elif re.search(r"\b(spoke|called|met|visited|contacted|reached\s+out)\b", low):
        stage = "contacted"

    if stage not in STAGES:
        stage = "contacted"

    # 6. Relative date, tasks, meeting
    due_iso, timeline_label = _resolve_relative_date(transcript, ref_date)
    tasks: list[dict[str, Any]] = []
    if re.search(r"\b(wants\s+(?:the\s+)?proposal|send\s+(?:the\s+)?proposal|share\s+(?:the\s+)?proposal)\b", low):
        tasks.append({"title": "Send proposal", "due": due_iso or (ref_date + timedelta(days=2)).isoformat()})
    elif re.search(r"\b(send\s+(?:the\s+)?quote|share\s+(?:the\s+)?quote|quotation)\b", low):
        tasks.append({"title": "Send commercial quote", "due": due_iso or (ref_date + timedelta(days=2)).isoformat()})
    elif re.search(r"\b(brochure|case\s+study|deck)\b", low):
        tasks.append({"title": "Share product deck and case study", "due": due_iso or (ref_date + timedelta(days=1)).isoformat()})
    elif due_iso:
        tasks.append({"title": "Follow up with customer", "due": due_iso})

    meeting: dict[str, Any] | None = None
    if re.search(r"\b(next\s+call|follow[-\s]?up\s+call|join\s+the\s+(?:next\s+)?call|meeting|schedule\s+a\s+call|demo\s+call)\b", low):
        meet_day = due_iso or (ref_date + timedelta(days=2)).isoformat()
        time_str = "11:00"
        tm = re.search(r"\bat\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\b", low)
        if tm:
            hr = int(tm.group(1))
            mn = int(tm.group(2) or "0")
            ampm = tm.group(3)
            if ampm == "pm" and hr < 12:
                hr += 12
            elif ampm == "am" and hr == 12:
                hr = 0
            if 0 <= hr <= 23:
                time_str = f"{hr:02d}:{mn:02d}"
        attendees: list[str] = []
        if cust_name:
            attendees.append(cust_name.split()[0])
        if "partner" in low:
            attendees.append("his partner" if "his partner" in low else ("her partner" if "her partner" in low else "partner"))
        elif "founder" in low:
            attendees.append("founder")
        elif re.search(r"\bmd\b", low):
            attendees.append("MD")
        meeting = {
            "title": "Follow-up call",
            "start": f"{meet_day}T{time_str}",
            "attendees": attendees or ["Customer"],
        }

    # 7. Signals
    dm_signal = bool(
        re.search(r"\b(partner|owner|founder|director|md|proprietor|decision|approve)\b", low)
        or amount is not None
    )
    signals = {
        "decision_maker": dm_signal,
        "budget_discussed": amount is not None or "budget" in low or "price" in low,
        "competitor_mentioned": competitor is not None,
        "timeline": timeline_label or ("this week" if due_iso else None),
    }

    # 8. Third-person past-tense summary note (1-3 sentences)
    subj = cust_name or "the customer"
    if company:
        subj = f"{subj} at {company}"
    summary_parts = [f"Met with {subj} to discuss requirements"]
    if product or amount:
        plan_desc = product.lower() if product else "plan"
        if amount:
            summary_parts[0] = f"Met with {subj}; discussed interest in the INR {amount:,} {plan_desc}."
        else:
            summary_parts[0] = f"Met with {subj}; discussed the {plan_desc}."
    else:
        summary_parts[0] += "."

    follow_bits: list[str] = []
    if tasks:
        t0 = tasks[0]
        follow_bits.append(f"requested {t0['title'].lower()}" + (f" by {t0['due']}" if t0.get("due") else ""))
    if meeting:
        extra_att = [a for a in meeting["attendees"] if not cust_name or a != cust_name.split()[0]]
        if extra_att:
            follow_bits.append(f"confirmed {', '.join(extra_att)} will join the next call")
        else:
            follow_bits.append("agreed to a follow-up call")
    if competitor:
        follow_bits.append(f"noted active evaluation of {competitor}")

    if follow_bits:
        summary_parts.append("The customer " + ", and ".join([", ".join(follow_bits[:-1]), follow_bits[-1]] if len(follow_bits) > 1 else follow_bits) + ".")

    note_text = " ".join(summary_parts)

    clarifications: list[str] = []
    if not cust_name and not company:
        clarifications.append("Customer name and company were not detected in transcript.")
    if stage in ("proposal", "negotiation") and amount is None:
        clarifications.append("Deal value was not mentioned for proposal/negotiation stage.")

    confidence = 0.86 if (cust_name and (amount or stage != "contacted")) else 0.68
    return {
        "customer": {
            "name": cust_name,
            "company": company,
            "phone": phone,
            "email": email,
        },
        "deal": {
            "stage": stage,
            "amount": amount,
            "product": product,
            "competitor": competitor,
        },
        "note": note_text,
        "tasks": tasks,
        "meeting": meeting,
        "signals": signals,
        "confidence": confidence,
        "needs_clarification": clarifications,
    }


def _local_extract_prep(
    prompt: str,
    workspace_id: str | None = None,
) -> dict[str, Any]:
    def _grab(label: str, default: str = "") -> str:
        m = re.search(rf"{label}:\s*(.+)", prompt)
        return m.group(1).strip() if m else default

    cust = _grab("CUSTOMER", "the customer")
    company = _grab("COMPANY", "their team")
    stage = _grab("STAGE", "proposal")
    amount_raw = _grab("AMOUNT", "15000")
    competitor = _grab("COMPETITOR", "none")

    prof = profile_mod.get_profile(workspace_id)
    product_name = prof["product_name"]
    currency = prof.get("currency") or "INR"
    value_props = prof.get("value_props") or []
    primary_vp = value_props[0] if value_props else (prof.get("one_liner") or f"{product_name}'s core workflow")
    secondary_vp = value_props[1] if len(value_props) > 1 else primary_vp

    has_comp = competitor.lower() not in ("", "none", "null", "n/a")
    comp_clause = (
        f"Compared against {competitor}, emphasize {product_name}: {primary_vp}."
        if has_comp
        else f"Highlight {product_name}: {primary_vp}."
    )

    return {
        "questions": [
            f"Where does {company}'s current workflow lose the most time before leadership gets clear visibility?",
            (
                f"Alongside {competitor}, what single requirement must {product_name} nail for {company} to sign off this week?"
                if has_comp
                else f"Who else signs off on the {product_name} rollout so we can align onboarding dates on this call?"
            ),
            f"If we lock the {currency} {amount_raw} scope for {company}, can we confirm a kickoff date this week?",
        ],
        "offer": (
            f"{product_name} plan at {currency} {amount_raw} with guided onboarding for {company}'s team — "
            f"{primary_vp}."
        ),
        "likely_objection": (
            f"\"{competitor} already covers our basic workflow\" — {comp_clause}"
            if has_comp
            else f"\"Our team is used to our current manual process\" — {comp_clause}"
        ),
        "opening_line": (
            f"Thanks for making time, {cust.split()[0]} — I brought a concise {stage} walkthrough of {product_name} tailored to {company} so your team can decide in 15 minutes."
        ),
        "checklist": [
            f"Confirm scope and {currency} {amount_raw} commercial summary for {product_name}",
            f"Walk through {secondary_vp}",
            f"Address {competitor} comparison openly" if has_comp else "Confirm decision-maker approval timeline",
            "Lock exact start date for kickoff call",
        ],
    }


_RATE_BUDGET_RE = re.compile(
    r"\b(?:per\s+(?:employee|seat|user|person|head|staff|member|month)|a\s+month|monthly|each)\b"
    r"|/\s*(?:month|mo|employee|seat|user)\b",
    re.IGNORECASE,
)

_RATE_PHRASE_RE = re.compile(
    r"((?:(?:₹|rs\.?|inr)\s*)?\d[\d,]*(?:\.\d+)?(?:\s*(?:k|lakh|lakhs|lac|lacs))?"
    r"(?:\s*(?:₹|rs\.?|inr|rupees))?\s*"
    r"(?:per\s+(?:employee|seat|user|person|head|staff|member|month)|/\s*(?:month|mo|employee|seat|user)|a\s+month|monthly|each)"
    r"(?:\s*(?:per\s+month|/\s*month|a\s+month|monthly))?)",
    re.IGNORECASE,
)

_ROLE_MAP: dict[str, str] = {
    "ceo": "CEO",
    "chief executive officer": "CEO",
    "cto": "CTO",
    "chief technology officer": "CTO",
    "cfo": "CFO",
    "coo": "COO",
    "md": "MD",
    "managing director": "Managing Director",
    "co-founder": "Co-Founder",
    "cofounder": "Co-Founder",
    "founder": "Founder",
    "owner": "Owner",
    "director": "Director",
    "managing partner": "Managing Partner",
    "partner": "Partner",
    "proprietor": "Proprietor",
    "vp": "VP",
}

_INDUSTRY_LABEL_MAP: dict[str, str] = {
    "it": "IT",
    "it services": "IT",
    "it_services": "IT",
    "software": "IT",
    "saas": "IT",
    "tech": "IT",
    "technology": "IT",
    "retail": "retail",
    "manufacturing": "manufacturing",
    "manufacturer": "manufacturing",
    "factory": "manufacturing",
    "healthcare": "healthcare",
    "hospital": "healthcare",
    "clinic": "healthcare",
    "pharma": "pharma",
    "pharmaceutical": "pharma",
    "pharmaceuticals": "pharma",
    "logistics": "logistics",
    "freight": "logistics",
    "cold chain": "logistics",
    "education": "education",
    "edtech": "education",
    "finance": "finance",
    "fintech": "finance",
    "real estate": "real estate",
    "textiles": "textiles",
    "textile": "textiles",
    "trading": "trading",
    "trader": "trading",
    "wholesale": "trading",
    "distributor": "trading",
    "interior": "interior_design",
    "interior design": "interior_design",
    "food": "food_processing",
    "food processing": "food_processing",
    "spice": "food_processing",
}


def _stable_index(seed_text: str, modulo: int) -> int:
    if modulo <= 1:
        return 0
    digest = hashlib.md5((seed_text or "").encode("utf-8")).hexdigest()[:8]
    return int(digest, 16) % modulo


def _parse_coach_budget(text: str, last_asked_slot: str | None = None) -> int | None:
    amt = _parse_inr_amount(text)
    if amt is not None:
        return amt
    m_bud_lakh = re.search(
        r"\b(?:budget|amount|price|pricing|quote|cost|spend|ticket|value|about|around|roughly|approx(?:imately)?|total)\s*(?:is|of|around|about|:|-|at)?\s*(?:₹|rs\.?|inr)?\s*(\d+(?:\.\d+)?)\s*(?:lakh|lakhs|lac|lacs)\b",
        text,
        re.IGNORECASE,
    )
    if m_bud_lakh:
        return int(round(float(m_bud_lakh.group(1)) * 100000))
    m_bud_k = re.search(
        r"\b(?:budget|amount|price|pricing|quote|cost|spend|ticket|value|about|around|roughly|approx(?:imately)?|total)\s*(?:is|of|around|about|:|-|at)?\s*(?:₹|rs\.?|inr)?\s*(\d+(?:\.\d+)?)\s*k\b",
        text,
        re.IGNORECASE,
    )
    if m_bud_k:
        return int(round(float(m_bud_k.group(1)) * 1000))
    m_bud = re.search(
        r"\b(?:budget|amount|price|pricing|quote|cost|spend|ticket|value)\s*(?:is|of|around|about|:|-|at)?\s*(?:₹|rs\.?|inr)?\s*([\d,]{3,12})\b",
        text,
        re.IGNORECASE,
    )
    if m_bud:
        digits = m_bud.group(1).replace(",", "")
        if digits.isdigit():
            return int(digits)
    m_approx = re.search(
        r"\b(?:about|around|roughly|approx(?:imately)?|nearly|total(?:\s+is|\s+of)?)\s*(?:₹|rs\.?|inr)?\s*(\d{1,3}(?:,\d{2,3})+|\d{4,10})\b"
        r"(?!\s*(?:employees?|staff|people|users?|seats?|members?|team)\b)",
        text,
        re.IGNORECASE,
    )
    if m_approx:
        digits = m_approx.group(1).replace(",", "")
        if digits.isdigit():
            return int(digits)
    if last_asked_slot in ("amount", "budget"):
        m_ctx_num = re.search(
            r"\b(\d{1,3}(?:,\d{2,3})+|\d{3,10})\b"
            r"(?!\s*(?:employees?|staff|people|users?|seats?|members?|team|days?|weeks?|months?)\b)",
            text,
            re.IGNORECASE,
        )
        if m_ctx_num:
            digits = m_ctx_num.group(1).replace(",", "")
            if digits.isdigit():
                return int(digits)
    return None


_DM_HONORIFICS = frozenset(
    {"mr", "mrs", "ms", "miss", "dr", "prof", "shri", "sri", "smt", "shrimati"}
)

_DM_NON_NAME_TOKENS = frozenset(
    {
        "he",
        "him",
        "his",
        "himself",
        "she",
        "her",
        "hers",
        "herself",
        "they",
        "them",
        "their",
        "theirs",
        "themselves",
        "me",
        "i",
        "my",
        "myself",
        "we",
        "us",
        "our",
        "ours",
        "you",
        "your",
        "yours",
        "it",
        "its",
        "yes",
        "yeah",
        "yep",
        "yup",
        "no",
        "nope",
        "not",
        "none",
        "null",
        "true",
        "false",
        "confirmed",
        "unknown",
        "tbd",
        "sure",
        "correct",
        "definitely",
        "absolutely",
        "only",
        "also",
        "actually",
        "basically",
        "someone",
        "somebody",
        "anyone",
        "nobody",
        "else",
        "owner",
        "founder",
        "cofounder",
        "co-founder",
        "director",
        "ceo",
        "cto",
        "cfo",
        "coo",
        "md",
        "vp",
        "partner",
        "boss",
        "proprietor",
        "manager",
        "head",
        "management",
        "decision",
        "maker",
        "client",
        "customer",
        "prospect",
        "lead",
        "contact",
        "account",
        "company",
        "team",
        "staff",
        "employees",
        "employee",
        "budget",
        "timeline",
        "today",
        "yesterday",
        "tomorrow",
        "next",
        "this",
        "last",
        "week",
        "month",
        "year",
        "inr",
        "rs",
    }
)

_DM_TRAILING_STOP_TOKENS = frozenset(
    {
        "and",
        "or",
        "but",
        "is",
        "are",
        "was",
        "were",
        "will",
        "who",
        "only",
        "himself",
        "herself",
        "at",
        "from",
        "of",
        "in",
        "on",
        "for",
        "with",
        "to",
        "signs",
        "sign",
        "signed",
        "decides",
        "decide",
        "approves",
        "approve",
        "approved",
        "takes",
        "makes",
        "has",
        "have",
        "wants",
    }
)

_GENERIC_CRM_COMPETITORS: tuple[str, ...] = (
    r"Competitor\s+[A-Z0-9]+",
    r"Zoho(?:\s+CRM)?",
    r"Freshsales",
    r"Salesforce",
    r"LeadSquared",
    r"HubSpot",
    r"Interakt",
    r"Tally",
    r"Vyapar",
    r"Odoo",
)

_GENERIC_BARE_CRM_COMPETITORS: tuple[str, ...] = (
    r"Competitor\s+[A-Z0-9]+",
    r"Zoho\s+CRM",
    r"Freshsales",
    r"Salesforce",
    r"LeadSquared",
    r"HubSpot",
    r"Interakt",
)


def _escape_competitor_name(name: str) -> str:
    clean = (name or "").strip()
    if not clean:
        return ""
    escaped = re.escape(clean)
    escaped = re.sub(r"\\ ", r"\\s*", escaped)
    escaped = re.sub(r"\\\.(ai|io|com|in|co)$", r"(?:\\.\1)?", escaped, flags=re.IGNORECASE)
    return escaped


def _profile_competitor_alts(prof: dict[str, Any]) -> list[str]:
    comps = prof.get("competitors") or []
    pats = [_escape_competitor_name(str(c)) for c in comps if str(c).strip()]
    return sorted({p for p in pats if p}, key=len, reverse=True)


def _build_competitor_re(prof: dict[str, Any] | None = None) -> re.Pattern[str]:
    active = prof if prof is not None else profile_mod.get_profile()
    alts = list(_GENERIC_CRM_COMPETITORS) + _profile_competitor_alts(active)
    return re.compile(r"\b(" + "|".join(alts) + r")\b", re.IGNORECASE)


def _build_plan_competitor_patterns(prof: dict[str, Any] | None = None) -> list[str]:
    active = prof if prof is not None else profile_mod.get_profile()
    prof_alts = _profile_competitor_alts(active)
    verb_alts = list(_GENERIC_CRM_COMPETITORS) + prof_alts
    bare_alts = list(_GENERIC_BARE_CRM_COMPETITORS) + prof_alts
    return [
        r"(?:talking\s+to|evaluating|speaking\s+with|comparing\s+with|looking\s+at|using|mentioned)\s+("
        + "|".join(verb_alts)
        + r")",
        r"\b(" + "|".join(bare_alts) + r")\b",
    ]


_COMPETITOR_STOPWORDS = frozenset(
    {
        "us",
        "our",
        "anyone",
        "anybody",
        "someone",
        "nobody",
        "none",
        "nothing",
        "other",
        "others",
        "options",
        "tools",
        "tool",
        "software",
        "solutions",
        "vendors",
        "them",
        "it",
        "this",
        "that",
    }
)


def _cap_dm_token(token: str) -> str:
    if token.lower() == "ji":
        return "ji"
    return token[:1].upper() + token[1:].lower()


def normalize_decision_maker_name(
    raw_name: str | None,
    workspace_id: str | None = None,
) -> str | None:
    """Normalise a candidate decision-maker person name: strip honorifics, capitalise, reject pronouns."""
    if not raw_name:
        return None
    cleaned = str(raw_name).strip(" \t\r\n.,;!?:\"'()[]")
    if not cleaned:
        return None

    # Strip leading conversational wrappers
    cleaned = re.sub(
        r"^(?:(?:yes|yeah|yep|yup|actually|sorry|correction|well|so|uh+|um+|hmm+)[,\s]+)+",
        "",
        cleaned,
        flags=re.IGNORECASE,
    ).strip()
    cleaned = re.sub(
        r"^(?:(?:the\s+)?decision[ -]?maker\s*(?:is|:)\s*|it(?:'s|\s+is)\s+|that(?:'s|\s+is)\s+|only\s+)+",
        "",
        cleaned,
        flags=re.IGNORECASE,
    ).strip(" .,;!?:\"'")
    # Strip trailing confirmation clauses
    cleaned = re.sub(
        r"(?:\s*,?\s+and\s+(?:he|she)\s+is.*|\s+(?:only|himself|herself)\b.*)$",
        "",
        cleaned,
        flags=re.IGNORECASE,
    ).strip(" .,;!?:\"'")

    if not cleaned or re.search(r"\d", cleaned):
        return None

    raw_tokens = [t.strip(" .,;!?:\"'") for t in cleaned.split() if t.strip(" .,;!?:\"'")]
    # Strip leading honorifics ("Mr.", "Mr", "Mrs.", "Ms.", "Shri", "Smt", ...)
    while raw_tokens and raw_tokens[0].lower().rstrip(".") in _DM_HONORIFICS:
        raw_tokens.pop(0)

    name_tokens: list[str] = []
    for tok in raw_tokens:
        low_tok = tok.lower().rstrip(".")
        if not low_tok:
            continue
        if low_tok in _DM_HONORIFICS:
            continue
        if low_tok in _DM_TRAILING_STOP_TOKENS:
            break
        if not re.fullmatch(r"[A-Za-z][A-Za-z'-]{0,24}", tok):
            return None
        name_tokens.append(tok)
        if len(name_tokens) >= 3:
            break

    if not name_tokens:
        return None

    self_brand = profile_mod.self_brand_words(profile_mod.get_profile(workspace_id))
    non_name_tokens = _DM_NON_NAME_TOKENS | self_brand

    first_low = name_tokens[0].lower()
    if (
        len(first_low) < 2
        or first_low in non_name_tokens
        or first_low in _WEEKDAYS
        or first_low in _INDUSTRY_LABEL_MAP
        or re.fullmatch(_FILLER_TOKEN_CORE, first_low, flags=re.IGNORECASE)
    ):
        return None

    kept: list[str] = [_cap_dm_token(name_tokens[0])]
    for extra in name_tokens[1:]:
        ex_low = extra.lower()
        if ex_low == "ji":
            kept.append("ji")
            break
        if (
            len(ex_low) < 2
            or ex_low in non_name_tokens
            or ex_low in _WEEKDAYS
            or ex_low in _INDUSTRY_LABEL_MAP
            or re.fullmatch(_FILLER_TOKEN_CORE, ex_low, flags=re.IGNORECASE)
        ):
            break
        kept.append(_cap_dm_token(extra))
        if len(kept) >= 2:
            break

    return " ".join(kept)


def _extract_decision_maker_name(
    msg: str,
    current_slots: dict[str, Any],
    last_asked_slot: str | None,
    *,
    neg_dm: bool,
) -> tuple[str | None, bool]:
    """Return (decision_maker_name, implies_dm_true) from rep utterance."""
    if neg_dm:
        return None, False

    honorific_pat = r"(?:(?:mr|mrs|ms|miss|dr|prof|shri|sri|smt|shrimati)\.?\s+)*"
    name_core_pat = rf"({honorific_pat}[A-Za-z][a-zA-Z'-]{{1,20}}(?:\s+(?:ji|[A-Za-z][a-zA-Z'-]{{1,20}}))?)"

    # 1. "<name> is the decision maker"
    m_is_dm = re.search(
        rf"(?:^|[.,;]\s*|\b(?:it(?:'s|\s+is)|and|actually)\s+){name_core_pat}\s+is\s+(?:also\s+)?(?:the\s+|a\s+|an\s+)?(?:sole\s+|final\s+|main\s+)?decision[ -]?maker\b",
        msg,
        re.IGNORECASE,
    )
    if m_is_dm:
        cand = normalize_decision_maker_name(m_is_dm.group(1))
        if cand:
            return cand, True

    # 2. "the decision maker is <name>" / "decision maker: <name>" / "decision maker is Mr. Arvind only"
    m_dm_is = re.search(
        rf"\b(?:the\s+)?decision[ -]?maker\s*(?:is|:)\s*{name_core_pat}(?:\s+(?:only|himself|herself))?\b",
        msg,
        re.IGNORECASE,
    )
    if m_dm_is:
        cand = normalize_decision_maker_name(m_dm_is.group(1))
        if cand:
            return cand, True

    # 3. "It's Mr. Arvind and he is [the one who signs off/decides/approves]"
    m_and_he_is = re.search(
        rf"(?:^|\b(?:it(?:'s|\s+is)|that(?:'s|\s+is))\s+){name_core_pat}\s*,?\s+and\s+(?:he|she)(?:'s|\s+is)(?:\s+the\s+one(?:\s+who\s+(?:signs?\s*off|decides?|approves?))?|\s*(?:[.!?,;]|$))",
        msg,
        re.IGNORECASE,
    )
    if m_and_he_is:
        cand = normalize_decision_maker_name(m_and_he_is.group(1))
        if cand:
            return cand, True

    # 4. Preceding name + "(he|she) is the one who (signs off|decides|approves)" or "<name> is the one who signs off" / "<name> signs off"
    m_preceding = re.search(
        rf"{name_core_pat}[.,;\s]+(?:and\s+)?(?:he|she)(?:'s|\s+is)\s+the\s+one\s+who\s+(?:signs?\s*off|decides?|approves?)\b",
        msg,
        re.IGNORECASE,
    )
    if m_preceding:
        cand = normalize_decision_maker_name(m_preceding.group(1))
        if cand:
            return cand, True

    m_direct_signoff = re.search(
        rf"(?:^|[.,;]\s*|\b(?:it(?:'s|\s+is))\s+){name_core_pat}\s+(?:(?:himself|herself)\s+)?(?:is\s+the\s+one\s+who\s+)?(?:signs?\s*off|makes?\s+the\s+(?:final\s+)?decisions?|approves?\s+(?:the\s+(?:budget|rollout|deal|purchase)|this|it))\b",
        msg,
        re.IGNORECASE,
    )
    if m_direct_signoff:
        cand = normalize_decision_maker_name(m_direct_signoff.group(1))
        if cand:
            return cand, True

    # 5. Correction phrase ("Actually it's Sunita" / "It's Sunita" when DM name already exists)
    m_corr = re.match(
        rf"^\s*(?:(?:actually|sorry|correction)[,\s]+)(?:it(?:'s|\s+is)\s+|the\s+decision[ -]?maker\s+is\s+)?{name_core_pat}\s*(?:only|himself|herself)?\s*[.!?]*\s*$",
        msg,
        re.IGNORECASE,
    )
    if m_corr and not _KNOWN_COMP_GUARD(m_corr.group(1)):
        cand = normalize_decision_maker_name(m_corr.group(1))
        if cand:
            return cand, True

    if current_slots.get("decision_maker_name") or current_slots.get("decision_maker") is not None:
        m_its_override = re.match(
            rf"^\s*it(?:'s|\s+is)\s+{name_core_pat}\s*(?:only|himself|herself)?\s*[.!?]*\s*$",
            msg,
            re.IGNORECASE,
        )
        if m_its_override and not _KNOWN_COMP_GUARD(m_its_override.group(1)):
            cand = normalize_decision_maker_name(m_its_override.group(1))
            if cand:
                return cand, True

    # 6. Context-aware answer right after a decision_maker question
    if last_asked_slot == "decision_maker":
        clean_ans = msg.strip()
        if not re.search(
            r"^(?:no|nope)\b|\b(?:not\s+(?:him|her|them|really|sure|yet)|need(?:s)?\s+to\s+(?:check|ask|confirm)\s+with|someone\s+else)\b",
            clean_ans,
            re.IGNORECASE,
        ):
            m_ctx_name = re.match(
                rf"^\s*(?:(?:yes|yeah|yep|yup|actually|well)[,\s]+)?(?:(?:it(?:'s|\s+is)|that(?:'s|\s+is)|only)\s+)?{name_core_pat}(?:\s+(?:only|himself|herself)|\s*,?\s+and\s+(?:he|she)\s+is)?\s*[.!?]*\s*$",
                clean_ans,
                re.IGNORECASE,
            )
            if m_ctx_name and not _KNOWN_COMP_GUARD(m_ctx_name.group(1)):
                cand = normalize_decision_maker_name(m_ctx_name.group(1))
                if cand:
                    return cand, True

    return None, False


def _KNOWN_COMP_GUARD(text: str) -> bool:
    return bool(_build_competitor_re().search(text or ""))


def _extract_coach_slot_updates(
    rep_message: str,
    current_slots: dict[str, Any],
    last_asked_slot: str | None = None,
    workspace_id: str | None = None,
) -> dict[str, str | int | bool | None]:
    msg = (rep_message or "").strip()
    if not msg:
        return {}
    low = msg.lower()
    updates: dict[str, str | int | bool | None] = {}

    # 1. Role & Decision maker (and decision_maker_name)
    neg_dm = bool(
        re.search(
            r"\b(?:not\s+(?:the\s+)?(?:decision[ -]?maker|owner|founder|director|ceo|md)"
            r"|(?:he|she)\s+isn'?t\s+(?:the\s+)?(?:decision[ -]?maker|owner|director|ceo)"
            r"|need(?:s)?\s+to\s+(?:ask|check\s+with)\s+(?:his\s+|her\s+|their\s+|the\s+)?(?:boss|owner|director|md|partner|ceo|management|head)"
            r"|no\s+decision[ -]?maker|only\s+evaluating|doesn'?t\s+(?:sign\s+off|decide|make\s+the\s+decision))\b",
            low,
        )
    )

    if not neg_dm:
        role_m = re.search(
            r"\b(?:(?:he|she|they)(?:'s|'re|\s+is|\s+are)\s+(?:also\s+)?(?:the\s+|a\s+|an\s+)?"
            r"|(?:his|her|their)\s+(?:role|title|designation|position)\s+is\s+(?:the\s+|a\s+|an\s+)?)"
            r"(managing\s+director|chief\s+executive\s+officer|chief\s+technology\s+officer|managing\s+partner|"
            r"co-?founder|founder|owner|director|ceo|cto|cfo|coo|md|partner|proprietor|vp)\b",
            low,
        )
        if role_m:
            norm_r = re.sub(r"\s+", " ", role_m.group(1).strip().lower())
            if norm_r in _ROLE_MAP:
                updates["role"] = _ROLE_MAP[norm_r]

    dm_name, dm_from_name = _extract_decision_maker_name(
        msg,
        current_slots,
        last_asked_slot,
        neg_dm=neg_dm,
    )
    if dm_name:
        updates["decision_maker_name"] = dm_name

    if neg_dm:
        updates["decision_maker"] = False
    elif dm_from_name or re.search(
        r"\b(?:he|she|they)(?:'s|'re|\s+is|\s+are)\s+(?:also\s+)?(?:the\s+|a\s+|an\s+)?(?:sole\s+|final\s+|main\s+)?"
        r"(?:decision[ -]?maker|owner|co-?founder|founder|director|ceo|cto|md|managing\s+director|managing\s+partner|partner|boss|proprietor)\b"
        r"|\b(?:he|she|they)\s+(?:also\s+|will\s+)?(?:takes?|makes?|take|make)\s+the\s+(?:final\s+)?decisions?\b"
        r"|\b(?:he|she)\s+is\s+the\s+one\s+who\s+(?:signs?\s*off|decides?|approves?)\b"
        r"|\bdecision[ -]?maker\s*(?:is|:)\s*(?!not\b|no\b|none\b|unknown\b|tbd\b)[a-z]{2,}\b"
        r"|\b(owner|founder|partner|director|proprietor|md|ceo|cto|decision[ -]?maker|boss)\b.*\b(sign(?:s)?\s*off|approv\w*|decid\w*|confirm\w*|yes|on\s*board|join\w*|involved|himself|herself)\b"
        r"|\b(sign(?:s)?\s*off|approv\w*|authority)\b.*\b(owner|founder|partner|director|proprietor|md|ceo|cto|decision[ -]?maker)\b"
        r"|\b(yes[, ]+(?:he|she|they|the\s+owner|owner|founder|director|partner|ceo)\s+(?:is|signs|approves|decides|will))\b"
        r"|\bdecision[ -]?maker\s*(?:is|:)?\s*(?:yes|confirmed|true|owner|founder|director|partner|ceo)\b",
        low,
    ):
        updates["decision_maker"] = True
    elif last_asked_slot == "decision_maker":
        clean_ans = re.sub(r"^[,\s]+|[.!?,;\s]+$", "", low)
        if re.search(
            r"^(?:no|nope)\b|\b(?:not\s+(?:him|her|them|really|sure|yet)|need(?:s)?\s+to\s+(?:check|ask|confirm)\s+with|someone\s+else)\b",
            clean_ans,
        ):
            updates["decision_maker"] = False
        elif (
            re.search(
                r"^(?:yes|yeah|yep|yup|correct|confirmed|definitely|absolutely)\b"
                r"|\b(?:yes\s+(?:he|she|they)\s+(?:is|are)|(?:he|she)'s\s+the\s+one|(?:he|she|they)\s+will\s+(?:decide|approve|sign\s*off)"
                r"|(?:he|she)\s+(?:himself|herself)|only\s+(?:him|her|them)|(?:him|her)\s+only)\b",
                clean_ans,
            )
            or clean_ans in ("he is", "she is", "they are", "himself", "herself")
            or bool(re.match(r"^(?:it(?:'s|\s+is)\s+)?[a-z]+(?:\s+(?:ji|[a-z]+))?\s+only$", clean_ans))
            or bool(re.match(r"^only\s+[a-z]+(?:\s+ji)?$", clean_ans))
        ):
            updates["decision_maker"] = True

    # 1b. Employees / team size
    emp_m = (
        re.search(
            r"\b(\d{1,5})\s+(?:of\s+(?:his|her|their|our|the)\s+)?(?:employees?|staff|people|team\s+members?|users?|seats?|workers?)\b",
            low,
        )
        or re.search(r"\bteam\s+(?:of|size(?:\s+is|\s+of|:)?)\s*(\d{1,5})\b", low)
        or re.search(r"\b(\d{1,5})\s*-\s*(?:strong|person|people|member|seat)\s+team\b", low)
    )
    if not emp_m and last_asked_slot == "employees":
        emp_m = re.match(r"^\s*(?:about|around|roughly|approx(?:imately)?|only|just)?\s*(\d{1,5})\s*[.!?]*\s*$", low)
    if emp_m:
        emp_n = int(emp_m.group(1))
        if 1 <= emp_n <= 99999:
            updates["employees"] = emp_n

    # 2. Budget / amount (distinguish per-employee / monthly rate from total amount)
    rate_m = _RATE_PHRASE_RE.search(msg)
    if not rate_m and _RATE_BUDGET_RE.search(msg):
        m_monthly_prefix = re.search(
            r"(\bmonthly\s+(?:budget|spend|cost|amount)?\s*(?:of\s+|is\s+)?(?:₹|rs\.?|inr)?\s*\d[\d,]*)",
            msg,
            re.IGNORECASE,
        )
        rate_m = m_monthly_prefix
    if rate_m:
        updates["budget"] = rate_m.group(1).strip(" .,;")
    else:
        amt = _parse_coach_budget(msg, last_asked_slot=last_asked_slot)
        if amt is not None and amt > 0:
            updates["amount"] = amt
            existing_budget = str(current_slots.get("budget") or "")
            if not (existing_budget and _RATE_BUDGET_RE.search(existing_budget)):
                updates["budget"] = str(amt)

    # 3. Timeline (avoid overwriting an existing go-live timeline with a call-scheduling day like "call this Friday")
    is_call_scheduling_only = bool(
        re.search(r"\b(?:get\s+on\s+a\s+call|schedule\s+a\s+call|book\s+a\s+call|call\s+this|meet\s+this|speaking\s+this)\b", low)
        and not re.search(r"\b(?:live|rollout|launch|timeline|deploy|onboard\w*)\b", low)
    )
    tl_patterns = [
        r"\b(live\s+by\s+[a-z0-9 ,/-]{3,35})",
        r"\b(go\s+live\s+(?:by|in)\s+[a-z0-9 ,/-]{3,35})",
        r"\b(by\s+(?:next|this)\s+(?:week|month|quarter|year|monday|tuesday|wednesday|thursday|friday|saturday))\b",
        r"\b(end\s+of\s+(?:this\s+|next\s+)?(?:week|month|quarter|year))\b",
        r"\b(within\s+\d+\s+(?:days?|weeks?|months?))\b",
        r"\b(in\s+\d+\s+(?:days?|weeks?|months?))\b",
        r"\b((?:next|this)\s+(?:week|month|quarter))\b",
        r"\b(q[1-4](?:\s*20\d{2})?)\b",
        r"\b(by\s+(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*(?:\s+\d{1,2})?)\b",
        r"\b(immediately|asap|this\s+friday|tomorrow)\b",
    ]
    if not (is_call_scheduling_only and current_slots.get("timeline")):
        for pat in tl_patterns:
            if is_call_scheduling_only and "this\\s+friday" in pat:
                continue
            tm = re.search(pat, low, re.IGNORECASE)
            if tm:
                val = re.sub(r"^(?:live\s+by|go\s+live\s+(?:by|in))\s+", "", tm.group(1).strip(" .,;"))
                updates["timeline"] = val
                break

    # 4. Competitor
    prof = profile_mod.get_profile(workspace_id)
    self_brand = profile_mod.self_brand_words(prof)
    self_brand_alts = "|".join(re.escape(w) for w in sorted(self_brand, key=len, reverse=True) if w)
    only_us_group = f"(?:us|{self_brand_alts})" if self_brand_alts else "us"
    if re.search(rf"\b(no\s+competitor|not\s+evaluating\s+anyone|only\s+looking\s+at\s+{only_us_group}|none\s+other)\b", low):
        updates["competitor"] = "none"
    else:
        comp_m = _build_competitor_re(prof).search(msg)
        if comp_m:
            updates["competitor"] = comp_m.group(1).strip()
        else:
            eval_m = re.search(
                r"\b(?:evaluating|comparing(?:\s+with)?|looking\s+at|switching\s+from|currently\s+using)\s+"
                r"([A-Z][A-Za-z0-9.]+(?:\s+[A-Z][A-Za-z0-9.]+){0,2})\b",
                msg,
            )
            if eval_m:
                cand_comp = eval_m.group(1).strip(" .,;")
                if cand_comp and cand_comp.lower() not in (_COMPETITOR_STOPWORDS | self_brand):
                    updates["competitor"] = cand_comp
            elif last_asked_slot == "competitor" and re.match(r"^(?:no|none|nope|nobody|no\s+one|nothing)[.!?]*$", low):
                updates["competitor"] = "none"

    # 5. Pain point (explicit pain keywords + profile-derived domain vocabulary)
    pain_m = re.search(
        r"\b(?:pain|problem|challenge|issue|struggl\w*|bottleneck|frustrat\w*|losing|tracks?\s+on|manual\w*|stuck\s+with)\b([^.!?]{0,120})",
        msg,
        re.IGNORECASE,
    )
    is_covert_refinement = bool(
        re.search(
            r"\b(?:hide|covert|discreet|secret|stealth)\b|\bdon.?t\s+want\s+(?:them\s+to\s+know|to\s+tell\s+them)\b",
            low,
        )
    )
    domain_kws = profile_mod.profile_domain_keywords(prof)
    domain_kw_alts: list[str] = []
    for kw in domain_kws:
        if kw.endswith("ing") and len(kw) >= 7:
            domain_kw_alts.append(re.escape(kw[:-3]) + r"(?:ing|ed|s)?")
        elif kw.endswith("s") and len(kw) >= 6:
            domain_kw_alts.append(re.escape(kw[:-1]) + r"s?")
        else:
            domain_kw_alts.append(re.escape(kw))
    domain_kw_hit = bool(
        domain_kw_alts and re.search(r"\b(?:" + "|".join(domain_kw_alts) + r")\b", low)
    )
    explicit_workflow_pain = bool(
        re.search(
            r"\bwant(?:s|ed|ing)?\s+to\s+(?:basically\s+)?(?:monitor|track|see|automate|reduce|cut|replace|fix|solve|install)\b"
            r"|\b(?:whatsapp|excel|spreadsheet|paper|missed\s+follow|no\s+visibility|rep\s+updates|erp\s+reporting|slow\s+quoting|manual\s+entry|idle\s+time)\b",
            low,
        )
    )
    has_domain_pain = bool(explicit_workflow_pain or domain_kw_hit or is_covert_refinement)
    if pain_m:
        snippet = pain_m.group(0).strip(" .,;")
        if len(snippet) >= 6:
            updates["pain"] = snippet[:140]
    elif has_domain_pain:
        own_words = msg.strip()[:140]
        existing_pain = str(current_slots.get("pain") or "").strip()
        if is_covert_refinement and existing_pain:
            if own_words.lower() in existing_pain.lower():
                updates["pain"] = existing_pain[:140]
            else:
                updates["pain"] = f"{existing_pain.rstrip('. ')}; {own_words}"[:140]
        elif not existing_pain or explicit_workflow_pain or is_covert_refinement:
            updates["pain"] = own_words

    # 6. Next step
    ns_m = re.search(
        r"\b(?:next\s+step|will\s+send|going\s+to\s+send|get(?:ting)?\s+on\s+a\s+call|going\s+to\s+(?:get\s+on\s+a\s+call|call|meet|discuss|share)"
        r"|we(?:'ll|\s+will)\s+(?:call|meet|connect|discuss|send|share|review)|schedule|book|demo|pilot|trial|sign[-\s]?off|proposal|quotation|follow[-\s]?up\s+call|onboarding)"
        r"\b((?:(?![.!?](?:\s|$)).){0,100})",
        msg,
        re.IGNORECASE,
    )
    if ns_m:
        ns_val = ns_m.group(0).strip(" .,;")
        if len(ns_val) >= 4:
            existing_ns = str(current_slots.get("next_step") or "").strip()
            if existing_ns and ns_val.lower() in existing_ns.lower():
                updates["next_step"] = existing_ns[:120]
            elif (
                existing_ns
                and existing_ns != "Follow up after initial conversation"
                and re.match(r"^(?:and|also|plus|we'll|we\s+will)\b", low)
            ):
                updates["next_step"] = f"{existing_ns.rstrip('. ')}; {ns_val}"[:120]
            else:
                updates["next_step"] = ns_val[:120]

    # 7. Stage (only if explicitly stated)
    if re.search(r"\b(closed\s+won|signed\s+the\s+contract|paid\s+the\s+invoice)\b", low):
        updates["stage"] = "won"
    elif re.search(r"\b(negotiating|negotiation|final\s+terms|discount\s+discussion)\b", low):
        updates["stage"] = "negotiation"
    elif re.search(r"\b(sent\s+(?:the\s+)?proposal|proposal\s+stage|commercial\s+quote\s+sent)\b", low):
        updates["stage"] = "proposal"
    elif re.search(r"\b(qualified|demo\s+completed)\b", low):
        updates["stage"] = "qualified"

    # 8. Industry (deterministic phrase map + fallback keywords)
    ind_phrase_m = (
        re.search(
            r"\b(?:we|they|he|she|company|firm|client)(?:'re|\s+are|\s+is)?\s+(?:working\s+|operating\s+|based\s+)?in\s+(?:the\s+)?"
            r"(IT\s+services|IT|software|saas|tech|technology|retail|manufacturing|healthcare|logistics|education|finance|fintech|real\s+estate|textiles?|pharma(?:ceuticals?)?|trading|wholesale|interior\s+design|food\s+processing)"
            r"(?:\s+(?:sector|industry|space|domain|business|field))?\b",
            msg,
            re.IGNORECASE,
        )
        or re.search(
            r"\b(IT|software|saas|retail|manufacturing|healthcare|logistics|education|finance|real\s+estate|textiles?|pharma|trading)"
            r"\s+(?:company|firm|services|business|startup|enterprise|agency|industry|sector)\b",
            msg,
            re.IGNORECASE,
        )
    )
    if not ind_phrase_m and last_asked_slot == "industry":
        ind_phrase_m = re.search(
            r"^(?:in\s+)?(IT|software|retail|manufacturing|healthcare|logistics|education|finance|real\s+estate|textiles?|pharma|trading)[.!?]*$",
            msg.strip(),
            re.IGNORECASE,
        )
    if ind_phrase_m:
        raw_ind = re.sub(r"\s+", " ", ind_phrase_m.group(1).strip().lower())
        mapped = _INDUSTRY_LABEL_MAP.get(raw_ind)
        if mapped:
            updates["industry"] = mapped
    elif not current_slots.get("industry"):
        kw_m = re.search(
            r"\b(trading|trader|wholesale|distributor|manufacturing|factory|manufacturer|retail|"
            r"interior\s+design|interior|logistics|freight|cold\s+chain|it\s+services|software|"
            r"food\s+processing|food|spice|healthcare|pharma|hospital|clinic)\b",
            low,
        )
        if kw_m:
            raw_kw = re.sub(r"\s+", " ", kw_m.group(1).strip().lower())
            if raw_kw in _INDUSTRY_LABEL_MAP:
                updates["industry"] = _INDUSTRY_LABEL_MAP[raw_kw]

    return updates


def _clean_plain_text(text: str | None) -> str:
    """Collapse whitespace and strip markdown **, backticks, and leading dashes."""
    if not text:
        return ""
    cleaned = re.sub(r"(?m)^\s*[-–—•]+\s*", "", str(text))
    cleaned = cleaned.replace("**", "").replace("`", "")
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    cleaned = re.sub(r"^[-–—•]+\s*", "", cleaned).strip()
    return cleaned


_UHHUH_RE = re.compile(r"\buh[-\s]+huh\b", re.IGNORECASE)
_FILLER_TOKEN_CORE = r"(?:uh+|um+|uhm+|ah+|eh+|er|erm|hm+|mm+|mhm)"
_FILLER_PHRASE_CORE = (
    r"(?:you\s+know|i\s+mean|sort\s+of|kind\s+of|basically|actually|literally|like\s+i\s+said|as\s+i\s+said)"
)
_SENT_START_FILLER_TOKEN_RE = re.compile(
    rf"^{_FILLER_TOKEN_CORE}\b(?:\s*,)?\s*",
    re.IGNORECASE,
)
_SENT_START_FILLER_PHRASE_COMMA_RE = re.compile(
    rf"^{_FILLER_PHRASE_CORE}\s*,\s*",
    re.IGNORECASE,
)
_SENT_START_FILLER_PHRASE_BARE_RE = re.compile(
    r"^(?:(?:basically|actually|literally|like\s+i\s+said|as\s+i\s+said|sort\s+of|kind\s+of)\s+"
    r"|i\s+mean(?!\s+to\b)\s+"
    r"|you\s+know\s+(?=(?:i|he|she|they|we|it|there|this|that's|mr|mrs|ms|shri|smt)\b))",
    re.IGNORECASE,
)
_COMMA_BOUNDED_FILLER_RE = re.compile(
    rf"(\b[A-Za-z']+\b)?\s*,\s*(?:{_FILLER_TOKEN_CORE}|{_FILLER_PHRASE_CORE})\b\s*,",
    re.IGNORECASE,
)
_TRAILING_COMMA_FILLER_RE = re.compile(
    rf",\s*(?:{_FILLER_TOKEN_CORE}|{_FILLER_PHRASE_CORE})\b\s*(?=(?:\.\.\.|[…!?।.])?$)",
    re.IGNORECASE,
)
_MID_FILLER_TOKEN_RE = re.compile(
    rf"\b{_FILLER_TOKEN_CORE}\b(?:\s*,)?",
    re.IGNORECASE,
)
_MID_KIND_SORT_OF_RE = re.compile(
    r"(?:(\b[A-Za-z']+\b)\s+)?\b(?:kind|sort)\s+of\b(?:\s*,)?",
    re.IGNORECASE,
)
_REPEAT_3W_RE = re.compile(
    r"\b([A-Za-z]+(?:'[A-Za-z]+)?\s+[A-Za-z]+(?:'[A-Za-z]+)?\s+[A-Za-z]+(?:'[A-Za-z]+)?)(?:\s+\1)+\b",
    re.IGNORECASE,
)
_REPEAT_2W_RE = re.compile(
    r"\b([A-Za-z]+(?:'[A-Za-z]+)?\s+[A-Za-z]+(?:'[A-Za-z]+)?)(?:\s+\1)+\b",
    re.IGNORECASE,
)
_REPEAT_1W_RE = re.compile(
    r"\b([A-Za-z]+(?:'[A-Za-z]+)?)(?:\s+\1)+\b",
    re.IGNORECASE,
)
_NO_COMMA_AFTER_WORDS = frozenset(
    {
        "from",
        "at",
        "in",
        "into",
        "of",
        "to",
        "for",
        "with",
        "by",
        "on",
        "about",
        "regarding",
        "the",
        "a",
        "an",
        "my",
        "our",
        "his",
        "her",
        "their",
        "this",
        "that",
        "i",
        "he",
        "she",
        "they",
        "we",
        "you",
        "it",
        "who",
        "is",
        "are",
        "was",
        "were",
        "am",
        "be",
        "been",
        "has",
        "have",
        "had",
        "will",
        "would",
        "can",
        "could",
        "should",
        "met",
        "meet",
        "called",
        "visited",
        "and",
        "or",
        "but",
        "so",
        "because",
        "than",
        "as",
    }
)
_KIND_OF_NOUN_PRECEDERS = frozenset(
    {
        "a",
        "an",
        "the",
        "this",
        "that",
        "these",
        "those",
        "what",
        "which",
        "some",
        "any",
        "no",
        "every",
        "each",
        "all",
        "same",
        "different",
        "other",
        "another",
        "certain",
        "one",
        "new",
    }
)
_NON_SPLIT_ABBREVS = frozenset(
    {
        "mr",
        "mrs",
        "ms",
        "miss",
        "dr",
        "prof",
        "shri",
        "sri",
        "smt",
        "sr",
        "jr",
        "rs",
        "inr",
        "pvt",
        "ltd",
        "co",
        "inc",
        "corp",
        "vs",
        "etc",
        "no",
        "st",
        "fig",
        "approx",
        "e.g",
        "i.e",
    }
)


def _split_sentences_preserving_abbrevs(text: str) -> list[str]:
    """Split text on sentence boundaries while keeping Mr., S., Rs., 11 a.m., etc. intact."""
    parts: list[str] = []
    start = 0
    for m in re.finditer(r"(\.\.\.|[.!?।]+)(\s+)", text):
        punct = m.group(1)
        if punct == ".":
            prefix = text[start : m.start(1)]
            pw_m = re.search(r"([A-Za-z]+(?:\.[A-Za-z]+)*)$", prefix)
            if pw_m:
                pw_low = pw_m.group(1).lower()
                if pw_low in _NON_SPLIT_ABBREVS:
                    continue
                if pw_low in ("a.m", "p.m"):
                    after_idx = m.end(2)
                    if after_idx < len(text) and text[after_idx].islower():
                        continue
                if len(pw_low) == 1 and not re.search(
                    r"\b(?:tier|competitor|option|phase|part|plan)\s+[A-Za-z]$",
                    prefix,
                    re.IGNORECASE,
                ):
                    continue
        chunk = text[start : m.end(1)].strip()
        if chunk:
            parts.append(chunk)
        start = m.end(2)
    tail = text[start:].strip()
    if tail:
        parts.append(tail)
    return parts


def _restore_uhhuh(text: str, protected: list[str]) -> str:
    if not protected:
        return text

    def _repl(m: re.Match[str]) -> str:
        idx = int(m.group(1))
        orig = protected[idx]
        if m.group(0)[0].isupper() and orig[0].islower():
            return orig[0].upper() + orig[1:]
        return orig

    return re.sub(r"\b[Uu]hhuhkeep(\d+)x\b", _repl, text)


def _clean_single_sentence(
    sent: str,
    protected: list[str],
    *,
    is_first_sentence: bool,
    orig_first_alpha_upper: bool,
) -> str:
    orig_masked = sent.strip()
    if not orig_masked:
        return ""
    orig_unmasked = _restore_uhhuh(orig_masked, protected)
    orig_ends_comma = orig_masked.endswith(",")

    def _comma_filler_repl(m: re.Match[str]) -> str:
        prev_w = m.group(1)
        if prev_w and prev_w.lower() in _NO_COMMA_AFTER_WORDS:
            return f"{prev_w} "
        if prev_w:
            return f"{prev_w}, "
        return ", "

    def _mid_kind_repl(m: re.Match[str]) -> str:
        prev_w = m.group(1)
        if prev_w and prev_w.lower() in _KIND_OF_NOUN_PRECEDERS:
            return m.group(0)
        if prev_w:
            return f"{prev_w} "
        return " "

    s = orig_masked
    for _ in range(5):
        prev = s
        s = re.sub(r"^[,;:\-–—\s]+", "", s)
        s = _SENT_START_FILLER_TOKEN_RE.sub("", s)
        s = _SENT_START_FILLER_PHRASE_COMMA_RE.sub("", s)
        s = _SENT_START_FILLER_PHRASE_BARE_RE.sub("", s)
        s = _COMMA_BOUNDED_FILLER_RE.sub(_comma_filler_repl, s)
        s = _TRAILING_COMMA_FILLER_RE.sub("", s)
        s = _MID_FILLER_TOKEN_RE.sub(" ", s)
        s = _MID_KIND_SORT_OF_RE.sub(_mid_kind_repl, s)
        s = re.sub(r"\s+", " ", s).strip()
        if s == prev:
            break

    for _ in range(3):
        prev = s
        s = _REPEAT_3W_RE.sub(r"\1", s)
        s = _REPEAT_2W_RE.sub(r"\1", s)
        s = _REPEAT_1W_RE.sub(r"\1", s)
        if s == prev:
            break

    s = re.sub(r"\s+", " ", s).strip()
    s = re.sub(r"\s+([.,!?;:।…])", r"\1", s)
    s = re.sub(r"(?:,\s*){2,}", ", ", s)
    s = re.sub(r",(?=[^\s\d.,!?;:।…])", ", ", s)
    s = re.sub(r",\s*(\.\.\.|[…!?।.])", r"\1", s)
    s = re.sub(r"^[,;:\-–—\s]+", "", s)
    if not orig_ends_comma:
        s = re.sub(r",\s*$", "", s)
    s = s.strip()

    if not re.search(r"[^\W_]", s):
        return ""

    s = _restore_uhhuh(s, protected)

    should_cap = (
        (not is_first_sentence)
        or orig_first_alpha_upper
        or (s != orig_unmasked)
        or bool(re.search(r"[.!?।]", s))
    )
    if should_cap and s and s[0].isalpha() and s[0].islower():
        s = s[0].upper() + s[1:]
    return s


def clean_transcript(text: str) -> str:
    """Deterministically strip speech fillers, stutters, and duplicate sentences from STT text."""
    if not text:
        return ""
    raw = re.sub(r"\s+", " ", str(text)).strip()
    if not raw:
        return ""

    orig_first_alpha_upper = raw[0].isupper()
    protected: list[str] = []

    def _mask_uhhuh(m: re.Match[str]) -> str:
        idx = len(protected)
        tok = m.group(0)
        protected.append(tok)
        prefix = "Uhhuhkeep" if tok[0].isupper() else "uhhuhkeep"
        return f"{prefix}{idx}x"

    masked = _UHHUH_RE.sub(_mask_uhhuh, raw)
    raw_sentences = _split_sentences_preserving_abbrevs(masked)
    if not raw_sentences:
        return ""

    cleaned_sentences: list[str] = []
    seen_norms: set[str] = set()
    for idx, raw_sent in enumerate(raw_sentences):
        cleaned = _clean_single_sentence(
            raw_sent,
            protected,
            is_first_sentence=(idx == 0 and len(cleaned_sentences) == 0),
            orig_first_alpha_upper=orig_first_alpha_upper,
        )
        if not cleaned:
            continue
        norm_key = re.sub(r"[^a-z0-9\u0900-\u097F]+", " ", cleaned.lower()).strip()
        if norm_key and norm_key in seen_norms:
            continue
        if norm_key:
            seen_norms.add(norm_key)
        cleaned_sentences.append(cleaned)

    return " ".join(cleaned_sentences).strip()


def clamp_text(text: str | None, max_chars: int) -> str:
    """Clean text and clamp to max_chars at a word boundary with ellipsis."""
    cleaned = _clean_plain_text(text)
    if len(cleaned) <= max_chars:
        return cleaned
    limit = max(1, max_chars - 1)
    cutoff = cleaned[:limit]
    if " " in cutoff:
        cutoff = cutoff.rsplit(" ", 1)[0]
    cutoff = cutoff.rstrip(" ,;:-–—")
    if not cutoff:
        cutoff = cleaned[:limit].rstrip()
    return cutoff + "…"


def crisp_reply(text: str | None, max_chars: int = 220) -> str:
    """Keep coach replies crisp: plain text, <=2 sentences if over cap, <=max_chars."""
    cleaned = _clean_plain_text(text)
    if len(cleaned) <= max_chars:
        return cleaned
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", cleaned) if s.strip()]
    shortened = " ".join(sentences[:2]).strip() if sentences else cleaned
    if len(shortened) <= max_chars:
        return shortened
    return clamp_text(shortened, max_chars)


def _build_local_human_ack(
    rep_message: str,
    slot_updates: dict[str, Any],
    cust_display: str,
    comp_display: str,
    is_blank: bool,
    prev_replies: list[str],
    workspace_id: str | None = None,
) -> str:
    """Build a natural, varied, non-'Noted' reaction to the rep's latest turn."""
    last_prev = (prev_replies[-1] if prev_replies else "").strip().lower()
    low_msg = rep_message.lower()

    fact_bits: list[str] = []
    if slot_updates.get("role"):
        if not is_blank:
            fact_bits.append(f"{cust_display} is the {slot_updates['role']} at {comp_display}")
        else:
            fact_bits.append(f"speaking with the {slot_updates['role']}")
    elif slot_updates.get("decision_maker") is True:
        if slot_updates.get("decision_maker_name"):
            fact_bits.append(f"{slot_updates['decision_maker_name']} signs off")
        else:
            fact_bits.append("that's the decision-maker sorted")
    elif slot_updates.get("decision_maker") is False:
        fact_bits.append("we'll need the final approver looped in")

    if slot_updates.get("employees") and slot_updates.get("timeline"):
        fact_bits.append(f"{slot_updates['employees']} staff going live {slot_updates['timeline']}")
    else:
        if slot_updates.get("employees"):
            fact_bits.append(f"{slot_updates['employees']} employees in scope")
        if slot_updates.get("timeline"):
            fact_bits.append(f"aiming for {slot_updates['timeline']}")

    if slot_updates.get("amount"):
        fact_bits.append(f"around INR {int(slot_updates['amount']):,} total")
    elif slot_updates.get("budget"):
        fact_bits.append(f"budget at {slot_updates['budget']}")

    if slot_updates.get("industry"):
        fact_bits.append(f"{slot_updates['industry']} team")
    if slot_updates.get("competitor"):
        comp_val = str(slot_updates["competitor"])
        if comp_val.lower() == "none":
            fact_bits.append("no rival tool in the mix")
        else:
            fact_bits.append(f"evaluating {comp_val}")
    if slot_updates.get("pain"):
        prof_ack = profile_mod.get_profile(workspace_id)
        if any(k in low_msg for k in ("covert", "discreet", "secret", "hide", "don't want", "dont want")):
            fact_bits.append("discreet rollout is a clear requirement")
        else:
            short_cat = (prof_ack.get("category") or "").split("—")[0].split("-")[0].strip()
            if short_cat and len(short_cat) <= 45:
                fact_bits.append(f"{short_cat} is the core need")
            else:
                fact_bits.append(f"{prof_ack['product_name']} addresses the core need")
    if slot_updates.get("next_step"):
        fact_bits.append("follow-up plan locked in")

    if fact_bits:
        summary = ", ".join(fact_bits[:2])
        templates = (
            f"Right — {summary}.",
            f"Good, {summary}.",
            f"Makes sense — {summary}.",
            f"Solid context: {summary}.",
            f"Clear enough, {summary}.",
            f"So {summary} — that helps.",
        )
    elif is_blank:
        templates = (
            "Good start — let's pin down the account.",
            "Right, let's pull up their company details.",
            "Sounds like a promising conversation.",
            "Makes sense — let's map out this prospect.",
            "Clear, let's anchor the company context first.",
        )
    else:
        templates = (
            f"Helpful context on {comp_display}.",
            f"Makes sense for {comp_display}.",
            f"Right, keeping that in mind for {cust_display}.",
            f"Good context before your call with {cust_display}.",
            f"Clear enough on {comp_display}'s situation.",
            f"Understood on {comp_display}'s side.",
        )

    idx = _stable_index(rep_message, len(templates))
    chosen = templates[idx]
    if last_prev and last_prev.startswith(chosen.lower()[:12]):
        chosen = templates[(idx + 1) % len(templates)]
    return chosen


def _local_extract_coach(
    prompt: str,
    workspace_id: str | None = None,
) -> dict[str, Any]:
    all_labels = (
        "CUSTOMER", "COMPANY", "TITLE", "CITY", "INDUSTRY", "STAGE", "AMOUNT",
        "CONVERSION_PCT", "CONVERSION_TIER", "BEST_TIME_WINDOW", "CURRENT_SLOTS_JSON",
        "PROOF_JSON", "CRM_NOTES", "ENRICHMENT", "RECENT_CHAT", "PREVIOUS_COACH_REPLIES",
        "ASKED_QUESTIONS", "NEXT_SLOT", "LAST_ASKED_SLOT", "REP_MESSAGE",
        "REP_IS_CONTINUING", "ALL_SLOTS_FILLED", "SUGGESTED_NEXT_QUESTION",
    )
    label_guard = "|".join(all_labels)

    def _grab(label: str, default: str = "") -> str:
        # Value must share the label's line; an empty label line must NOT swallow the next line
        # (e.g. "SUGGESTED_NEXT_QUESTION:\n\nRules:" would otherwise return "Rules:").
        m = re.search(rf"^{label}:[ \t]*(\S.*)$", prompt, re.MULTILINE)
        if not m:
            return default
        val = m.group(1).strip()
        if val == "Rules:" or re.match(rf"^(?:{label_guard}):", val):
            return default
        return val

    customer = _grab("CUSTOMER", "")
    company = _grab("COMPANY", "")
    industry = _grab("INDUSTRY", "B2B")
    stage = _grab("STAGE", "qualified")
    amount_raw = _grab("AMOUNT", "")
    conv_pct = _grab("CONVERSION_PCT", "50%")
    conv_tier = _grab("CONVERSION_TIER", "B")
    best_win = _grab("BEST_TIME_WINDOW", "Tue–Thu 11:00–13:00 IST")
    rep_message = _grab("REP_MESSAGE", "")
    rep_is_continuing = _grab("REP_IS_CONTINUING", "false").lower() == "true"
    suggested_q = _grab("SUGGESTED_NEXT_QUESTION", "")
    last_asked_raw = _grab("LAST_ASKED_SLOT", "")
    last_asked_slot = None if last_asked_raw in ("", "null", "None") else last_asked_raw

    current_slots: dict[str, Any] = {}
    slots_raw = _grab("CURRENT_SLOTS_JSON", "{}")
    try:
        current_slots = json.loads(slots_raw)
    except Exception:
        current_slots = {}

    proof_list: list[dict[str, Any]] = []
    proof_raw = _grab("PROOF_JSON", "[]")
    try:
        proof_list = json.loads(proof_raw)
    except Exception:
        proof_list = []

    prev_replies: list[str] = []
    prev_raw = _grab("PREVIOUS_COACH_REPLIES", "[]")
    try:
        parsed_prev = json.loads(prev_raw)
        if isinstance(parsed_prev, list):
            prev_replies = [str(x) for x in parsed_prev if x]
    except Exception:
        prev_replies = []

    slot_updates = _extract_coach_slot_updates(
        rep_message,
        current_slots,
        last_asked_slot=last_asked_slot,
        workspace_id=workspace_id,
    )
    merged = {**current_slots, **slot_updates}

    first_proof = proof_list[0] if proof_list else None
    is_blank = not customer or customer.lower() in ("unknown", "none", "new prospect")
    comp_display = company if (company and company.lower() != "unknown") else "this account"
    cust_display = customer if not is_blank else "the prospect"
    comp_competitor = merged.get("competitor")
    has_comp = bool(comp_competitor and str(comp_competitor).lower() not in ("none", "null", "n/a"))

    if is_blank and not rep_message:
        next_q: str | None = suggested_q or "Which customer or company are you preparing to call?"
        reply = f"Ready to prep your call. {next_q}"
    elif rep_message:
        ack_text = _build_local_human_ack(
            rep_message=rep_message,
            slot_updates=slot_updates,
            cust_display=cust_display,
            comp_display=comp_display,
            is_blank=is_blank,
            prev_replies=prev_replies,
            workspace_id=workspace_id,
        )
        if rep_is_continuing:
            short_acks = (
                "Right, go on.",
                "Understood.",
                "Makes sense — continue.",
                "Got you.",
                "Listening — keep going.",
            )
            reply = short_acks[_stable_index(rep_message, len(short_acks))]
            next_q = None
        elif suggested_q:
            reply = f"{ack_text} {suggested_q}"
            next_q = suggested_q
        elif first_proof:
            reply = (
                f"{ack_text} Cite {first_proof.get('company')} during {best_win}. "
                "Want me to log this and book the call?"
            )
            next_q = None
        else:
            reply = (
                f"{ack_text} Best window is {best_win}. "
                "Want me to log this and book the call?"
            )
            next_q = None
    else:
        proof_note = (
            f" Cite {first_proof.get('company')} as peer proof."
            if first_proof and not suggested_q
            else ""
        )
        intro = f"{cust_display} at {comp_display} sits at {conv_pct} (Tier {conv_tier})."
        if suggested_q:
            reply = f"{intro} {suggested_q}"
            next_q = suggested_q
        else:
            reply = f"{intro}{proof_note} Ready to book {best_win}?"
            next_q = None

    prof = profile_mod.get_profile(workspace_id)
    product_name = prof["product_name"]
    value_props = prof.get("value_props") or []
    lead_vp = value_props[0] if value_props else (prof.get("one_liner") or f"{product_name}'s core workflow")

    talking_points: list[str] = [
        f"Call during {best_win} with a tight 15-minute agenda.",
    ]
    if first_proof:
        talking_points.append(
            f"Cite {first_proof.get('company')} using {product_name}."
        )
    if has_comp:
        talking_points.append(
            f"Differentiate {product_name} vs {comp_competitor}: {lead_vp}."
        )
    else:
        talking_points.append(
            f"Highlight {lead_vp}."
        )

    summary_parts = [
        f"{cust_display} ({comp_display}, {stage}) sits at {conv_pct} (Tier {conv_tier}).",
        f"Best call window: {best_win}.",
    ]
    if has_comp:
        summary_parts[1] = f"Competing with {comp_competitor}; best window {best_win}."
    elif merged.get("timeline"):
        summary_parts[1] = f"Target go-live {merged['timeline']}; best window {best_win}."
    private_notes = " ".join(summary_parts)

    first_name = cust_display.split()[0] if cust_display and not is_blank else "there"
    opening_line = (
        f"Hi {first_name}, brought a quick {product_name} walkthrough for {comp_display}."
    )

    clamped_tps = [clamp_text(tp, 140) for tp in talking_points if clamp_text(tp, 140)][:3]
    clamped_next_q = clamp_text(next_q, 120) or None if next_q else None
    clamped_opening = clamp_text(opening_line, 160) or None

    return {
        "slot_updates": slot_updates,
        "reply": crisp_reply(reply),
        "next_question": clamped_next_q,
        "talking_points": clamped_tps,
        "private_notes": clamp_text(private_notes, 320),
        "opening_line": clamped_opening,
    }


def _local_fallback(
    prompt: str,
    schema: type[BaseModel] | dict[str, Any],
    workspace_id: str | None = None,
) -> dict[str, Any]:
    json_schema = _schema_to_json(schema)
    props = json_schema.get("properties", {})
    if "slot_updates" in props and "talking_points" in props and "private_notes" in props:
        raw = _local_extract_coach(prompt, workspace_id=workspace_id)
    elif "questions" in props and "likely_objection" in props:
        raw = _local_extract_prep(prompt, workspace_id=workspace_id)
    else:
        raw = _local_extract_plan(prompt, workspace_id=workspace_id)
    return _validate_output(raw, schema)


def call_structured(
    prompt: str,
    schema: type[BaseModel] | dict[str, Any],
    max_tokens: int = 400,
    workspace_id: str | None = None,
) -> dict[str, Any]:
    """Execute structured JSON generation via OpenAI-compatible provider -> local rules."""
    fallback_key = get_fallback_api_key()
    if fallback_key:
        try:
            result = _call_openai_compatible(
                prompt, schema, fallback_key, max_tokens=max_tokens, workspace_id=workspace_id
            )
            set_last_engine(_fallback_engine_name())
            return result
        except Exception as exc:
            logger.warning("LLM API call failed (%s); using deterministic local fallback.", exc.__class__.__name__)

    set_last_engine("local")
    return _local_fallback(prompt, schema, workspace_id=workspace_id)


# --- Incremental JSON `reply` sentence extractor & streaming coach turn ---

_REPLY_KEY_RE = re.compile(r'(?:^|[{,])\s*"reply"\s*:\s*"')
_JSON_SIMPLE_ESCAPES: dict[str, str] = {
    '"': '"',
    "\\": "\\",
    "/": "/",
    "b": "\b",
    "f": "\f",
    "n": "\n",
    "r": "\r",
    "t": "\t",
}
_REPLY_SENTENCE_BOUNDARY_RE = re.compile(r'([.!?।]+["\')\]]?)(\s+)')


def _is_non_split_period(prefix: str, buf: str, after_ws_idx: int) -> tuple[bool, bool]:
    """Return (skip_split, need_more_chars) for a single-period boundary."""
    pw_m = re.search(r"([A-Za-z]+(?:\.[A-Za-z]+)*)$", prefix)
    if not pw_m:
        return False, False
    pw_low = pw_m.group(1).lower()
    if pw_low in _NON_SPLIT_ABBREVS:
        return True, False
    if pw_low in ("a.m", "p.m"):
        if after_ws_idx >= len(buf):
            return False, True
        if buf[after_ws_idx].islower():
            return True, False
        return False, False
    if len(pw_low) == 1 and not re.search(
        r"\b(?:tier|competitor|option|phase|part|plan)\s+[A-Za-z]$",
        prefix,
        re.IGNORECASE,
    ):
        return True, False
    return False, False


def _drain_reply_sentences(buf: str, *, final: bool) -> tuple[list[str], str]:
    """Split completed sentences out of `buf`, keeping unfinished trailing text."""
    out: list[str] = []
    start = 0
    for m in _REPLY_SENTENCE_BOUNDARY_RE.finditer(buf):
        punct_full = m.group(1)
        punct_core = punct_full.rstrip("\"')\\]")
        if punct_core == ".":
            prefix = buf[start : m.start(1)]
            skip, need_more = _is_non_split_period(prefix, buf, m.end(2))
            if need_more and not final:
                break
            if skip:
                continue
        chunk = buf[start : m.end(1)].strip()
        if chunk:
            out.append(chunk)
        start = m.end(2)

    rem = buf[start:]
    if final:
        tail = rem.strip()
        if tail:
            out.append(tail)
        return out, ""
    return out, rem


def split_reply_sentences(text: str) -> list[str]:
    """Split a complete coach reply into speech sentences using the streaming boundary rules."""
    if not text or not text.strip():
        return []
    sents, _ = _drain_reply_sentences(text.strip(), final=True)
    return sents


class IncrementalReplyExtractor:
    """Incrementally extract and sentence-split the JSON `reply` string from streamed LLM deltas."""

    def __init__(self) -> None:
        self._raw_buf: str = ""
        self._cursor: int = 0
        self.found_reply: bool = False
        self._reply_done: bool = False
        self._flushed: bool = False
        self._decoded_parts: list[str] = []
        self._pending_buf: str = ""
        self.sentences: list[str] = []

    @property
    def reply_text(self) -> str:
        return "".join(self._decoded_parts)

    def feed(self, delta: str) -> list[str]:
        if not delta:
            return []
        self._raw_buf += delta

        if not self.found_reply:
            m = _REPLY_KEY_RE.search(self._raw_buf)
            if not m:
                return []
            self.found_reply = True
            self._cursor = m.end()

        if not self._reply_done:
            self._decode_available_string_chars()

        if self._reply_done and not self._flushed:
            self._flushed = True
            emitted, self._pending_buf = _drain_reply_sentences(self._pending_buf, final=True)
        elif not self._reply_done:
            emitted, self._pending_buf = _drain_reply_sentences(self._pending_buf, final=False)
        else:
            emitted = []

        if emitted:
            self.sentences.extend(emitted)
        return emitted

    def finish(self) -> list[str]:
        if not self.found_reply or self._flushed:
            return []
        self._flushed = True
        emitted, self._pending_buf = _drain_reply_sentences(self._pending_buf, final=True)
        if emitted:
            self.sentences.extend(emitted)
        return emitted

    def _decode_available_string_chars(self) -> None:
        buf = self._raw_buf
        n = len(buf)
        i = self._cursor
        new_chars: list[str] = []

        while i < n:
            ch = buf[i]
            if ch == '"':
                i += 1
                self._reply_done = True
                break
            if ch != "\\":
                new_chars.append(ch)
                i += 1
                continue

            # Escape sequence starting at i
            if i + 1 >= n:
                break
            esc = buf[i + 1]
            if esc in _JSON_SIMPLE_ESCAPES:
                new_chars.append(_JSON_SIMPLE_ESCAPES[esc])
                i += 2
                continue
            if esc == "u":
                if i + 6 > n:
                    break
                hex_part = buf[i + 2 : i + 6]
                try:
                    code = int(hex_part, 16)
                except ValueError:
                    new_chars.append(hex_part)
                    i += 6
                    continue
                if 0xD800 <= code <= 0xDBFF:
                    # High surrogate: wait for possible low surrogate \uDC00..\uDFFF
                    if i + 7 <= n and buf[i + 6] != "\\":
                        new_chars.append(chr(code))
                        i += 6
                        continue
                    if i + 8 <= n and buf[i + 6 : i + 8] != "\\u":
                        new_chars.append(chr(code))
                        i += 6
                        continue
                    if i + 12 > n:
                        break
                    low_hex = buf[i + 8 : i + 12]
                    try:
                        low_code = int(low_hex, 16)
                    except ValueError:
                        low_code = 0
                    if 0xDC00 <= low_code <= 0xDFFF:
                        cp = 0x10000 + ((code - 0xD800) << 10) + (low_code - 0xDC00)
                        new_chars.append(chr(cp))
                        i += 12
                        continue
                new_chars.append(chr(code))
                i += 6
                continue

            new_chars.append(esc)
            i += 2

        self._cursor = i
        if new_chars:
            piece = "".join(new_chars)
            self._decoded_parts.append(piece)
            self._pending_buf += piece


def extract_reply_sentences(deltas: Iterable[str]) -> Iterator[str]:
    """Pure generator helper: consume streamed JSON deltas and yield complete `reply` sentences."""
    extractor = IncrementalReplyExtractor()
    for delta in deltas:
        for sent in extractor.feed(delta):
            yield sent
    for sent in extractor.finish():
        yield sent


def stream_coach_turn(
    prompt: str,
    workspace_id: str | None = None,
) -> Iterator[dict[str, Any]]:
    """Stream a `CoachTurn` from the LLM, yielding `sentence` events as `reply` arrives and `turn` at the end."""
    from app.models import CoachTurn

    api_key = get_fallback_api_key()
    extractor = IncrementalReplyExtractor()
    chunks: list[str] = []

    for delta in stream_structured(
        prompt, CoachTurn, api_key, max_tokens=220, workspace_id=workspace_id
    ):
        chunks.append(delta)
        for sent in extractor.feed(delta):
            cleaned_sent = _clean_plain_text(sent)
            if cleaned_sent:
                yield {"type": "sentence", "text": cleaned_sent}

    for sent in extractor.finish():
        cleaned_sent = _clean_plain_text(sent)
        if cleaned_sent:
            yield {"type": "sentence", "text": cleaned_sent}

    if not extractor.found_reply:
        raise ValueError("Stream ended before JSON 'reply' field was found.")

    full_raw = "".join(chunks)
    parsed = json.loads(_strip_json_fences(full_raw))
    validated = _validate_output(parsed, CoachTurn)
    engine = _fallback_engine_name()
    set_last_engine(engine)
    yield {"type": "turn", "turn": validated, "engine": engine}
