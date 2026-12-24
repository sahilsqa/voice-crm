"""Structured LLM caller with automatic fallback chain:
1. Google Gemini (`google-genai`) when GEMINI_API_KEY is present
2. OpenAI-compatible `/chat/completions` (e.g. DeepSeek) when FALLBACK_API_KEY is present
3. Deterministic local rule-based extractor when no external keys are configured or reachable
"""

from __future__ import annotations

import contextvars
import json
import logging
import re
from datetime import date, datetime, timedelta
from typing import Any, Literal

import httpx
from pydantic import BaseModel

from app.config import (
    STAGES,
    get_fallback_api_key,
    get_fallback_base_url,
    get_fallback_model,
    get_gemini_api_key,
    get_gemini_model,
)

logger = logging.getLogger("groundvoice.llm")

_LAST_ENGINE: contextvars.ContextVar[Literal["gemini", "fallback"]] = contextvars.ContextVar(
    "last_llm_engine",
    default="fallback",
)


def get_last_engine() -> Literal["gemini", "fallback"]:
    return _LAST_ENGINE.get()


def set_last_engine(engine: Literal["gemini", "fallback"]) -> None:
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


def _call_gemini(prompt: str, schema: type[BaseModel] | dict[str, Any], api_key: str) -> dict[str, Any]:
    from google import genai
    from google.genai import types

    client = genai.Client(api_key=api_key)
    config_kwargs: dict[str, Any] = {
        "response_mime_type": "application/json",
        "temperature": 0.1,
    }
    if isinstance(schema, type) and issubclass(schema, BaseModel):
        config_kwargs["response_schema"] = schema
    else:
        config_kwargs["response_json_schema"] = schema

    resp = client.models.generate_content(
        model=get_gemini_model(),
        contents=prompt,
        config=types.GenerateContentConfig(**config_kwargs),
    )
    raw_text = resp.text or ""
    parsed = json.loads(_strip_json_fences(raw_text))
    return _validate_output(parsed, schema)


def _call_openai_compatible(
    prompt: str,
    schema: type[BaseModel] | dict[str, Any],
    api_key: str,
) -> dict[str, Any]:
    base_url = get_fallback_base_url()
    endpoint = f"{base_url}/chat/completions"
    json_schema = _schema_to_json(schema)
    system_msg = (
        "You are a precise JSON extraction engine for an Indian B2B field-sales CRM. "
        "Return ONLY valid JSON conforming strictly to this JSON schema:\n"
        + json.dumps(json_schema)
    )
    payload = {
        "model": get_fallback_model(),
        "messages": [
            {"role": "system", "content": system_msg},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.1,
        "response_format": {"type": "json_object"},
    }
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

    # Match plain number followed by plan/deal/worth/annual/per year
    m_ctx = re.search(r"\b(\d{1,3}(?:,\d{2,3})+|\d{4,8})\s+(?:annual|monthly|plan|package|deal|quote|proposal)\b", text, re.IGNORECASE)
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


def _local_extract_plan(prompt: str) -> dict[str, Any]:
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

    if not company:
        comp_m = re.search(
            r"\b(?:at|from)\s+([A-Z][A-Za-z0-9&]+(?:\s+[A-Z][A-Za-z0-9&]+){0,3})\b",
            transcript,
        )
        if comp_m:
            cand_comp = comp_m.group(1).strip()
            if cand_comp.lower() not in _WEEKDAYS:
                company = cand_comp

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
    comp_patterns = [
        r"(?:talking\s+to|evaluating|speaking\s+with|comparing\s+with|looking\s+at|using|mentioned)\s+(Competitor\s+[A-Z0-9]+|Zoho(?:\s+CRM)?|Freshsales|Salesforce|LeadSquared|HubSpot|Interakt|Tally)",
        r"\b(Competitor\s+[A-Z0-9]+|Zoho\s+CRM|Freshsales|Salesforce|LeadSquared|HubSpot|Interakt)\b",
    ]
    for cp in comp_patterns:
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


def _local_extract_prep(prompt: str) -> dict[str, Any]:
    def _grab(label: str, default: str = "") -> str:
        m = re.search(rf"{label}:\s*(.+)", prompt)
        return m.group(1).strip() if m else default

    cust = _grab("CUSTOMER", "the customer")
    company = _grab("COMPANY", "their team")
    stage = _grab("STAGE", "proposal")
    amount_raw = _grab("AMOUNT", "15000")
    competitor = _grab("COMPETITOR", "none")
    industry = _grab("INDUSTRY", "B2B operations")

    has_comp = competitor.lower() not in ("", "none", "null", "n/a")
    comp_clause = (
        f"Compared against {competitor}, emphasize zero-typing 30-second voice updates for field staff with confirm-before-write safety."
        if has_comp
        else "Highlight 4 minutes saved per field call and immediate pipeline visibility without evening data-entry backlog."
    )

    return {
        "questions": [
            f"When {company}'s reps finish client visits today, where do deal updates get lost before reaching billing or leadership?",
            (
                f"Alongside {competitor}, what single workflow must work effortlessly on mobile for your partner to sign off this week?"
                if has_comp
                else "Who else signs off on the annual rollout so we can align onboarding dates on this call?"
            ),
            f"If we lock the INR {amount_raw} tier for your active ground team, can we start a live 7-day field pilot this Monday?",
        ],
        "offer": (
            f"Annual plan at INR {amount_raw} with guided onboarding for {company}'s field reps, "
            f"WhatsApp/Hindi-English voice capture, and free setup of {industry} pipeline stages."
        ),
        "likely_objection": (
            f"\"{competitor} already bundles basic CRM seats\" — {comp_clause}"
            if has_comp
            else f"\"Our field reps rarely update software consistently\" — {comp_clause}"
        ),
        "opening_line": (
            f"Thanks for making time, {cust.split()[0]} — I brought a concise {stage} walkthrough tailored to {company}'s field workflow so you and your team can decide in 15 minutes."
        ),
        "checklist": [
            f"Confirm final seat count and INR {amount_raw} commercial summary",
            "Demo 30-second voice note to CRM confirmation flow",
            f"Address {competitor} comparison openly" if has_comp else "Confirm decision-maker approval timeline",
            "Lock exact start date for onboarding call",
        ],
    }


def _local_fallback(prompt: str, schema: type[BaseModel] | dict[str, Any]) -> dict[str, Any]:
    json_schema = _schema_to_json(schema)
    props = json_schema.get("properties", {})
    if "questions" in props and "likely_objection" in props:
        raw = _local_extract_prep(prompt)
    else:
        raw = _local_extract_plan(prompt)
    return _validate_output(raw, schema)


def call_structured(prompt: str, schema: type[BaseModel] | dict[str, Any]) -> dict[str, Any]:
    """Execute structured JSON generation via Gemini -> fallback API -> local fallback."""
    gemini_key = get_gemini_api_key()
    if gemini_key:
        try:
            result = _call_gemini(prompt, schema, gemini_key)
            set_last_engine("gemini")
            return result
        except Exception as exc:
            logger.warning("Gemini structured call failed (%s); switching to fallback.", exc.__class__.__name__)

    set_last_engine("fallback")
    fallback_key = get_fallback_api_key()
    if fallback_key:
        try:
            return _call_openai_compatible(prompt, schema, fallback_key)
        except Exception as exc:
            logger.warning("Fallback LLM API failed (%s); using deterministic local fallback.", exc.__class__.__name__)

    return _local_fallback(prompt, schema)
