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


def _parse_coach_budget(text: str) -> int | None:
    amt = _parse_inr_amount(text)
    if amt is not None:
        return amt
    m_bud_lakh = re.search(
        r"\b(?:budget|amount|price|pricing|quote|cost|spend|ticket|value)\s*(?:is|of|around|about|:|-|at)?\s*(?:₹|rs\.?|inr)?\s*(\d+(?:\.\d+)?)\s*(?:lakh|lakhs|lac|lacs)\b",
        text,
        re.IGNORECASE,
    )
    if m_bud_lakh:
        return int(round(float(m_bud_lakh.group(1)) * 100000))
    m_bud_k = re.search(
        r"\b(?:budget|amount|price|pricing|quote|cost|spend|ticket|value)\s*(?:is|of|around|about|:|-|at)?\s*(?:₹|rs\.?|inr)?\s*(\d+(?:\.\d+)?)\s*k\b",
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
    return None


def _extract_coach_slot_updates(rep_message: str, current_slots: dict[str, Any]) -> dict[str, str | int | bool | None]:
    msg = (rep_message or "").strip()
    if not msg:
        return {}
    low = msg.lower()
    updates: dict[str, str | int | bool | None] = {}

    # 1. Decision maker
    if re.search(
        r"\b(not\s+(?:the\s+)?decision\s*maker|need(?:s)?\s+to\s+ask\s+(?:boss|owner|director|md|partner)|no\s+decision\s*maker|only\s+evaluating|doesn'?t\s+sign\s+off)\b",
        low,
    ):
        updates["decision_maker"] = False
    elif re.search(
        r"\b(owner|founder|partner|director|proprietor|md|ceo|decision\s*maker|boss)\b.*\b(sign(?:s)?\s*off|approv\w*|decid\w*|confirm\w*|yes|on\s*board|join\w*|involved|himself|herself)\b"
        r"|\b(sign(?:s)?\s*off|approv\w*|authority)\b.*\b(owner|founder|partner|director|proprietor|md|ceo|decision\s*maker)\b"
        r"|\b(yes[, ]+(?:he|she|they|the\s+owner|owner|founder|director|partner)\s+(?:is|signs|approves|decides|will))\b"
        r"|\bdecision\s*maker\s*(?:is|:)?\s*(?:yes|confirmed|true|owner|founder|director|partner)\b",
        low,
    ):
        updates["decision_maker"] = True

    # 2. Budget / amount
    amt = _parse_coach_budget(msg)
    if amt is not None and amt > 0:
        updates["amount"] = amt
        updates["budget"] = str(amt)

    # 3. Timeline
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
    for pat in tl_patterns:
        tm = re.search(pat, low, re.IGNORECASE)
        if tm:
            val = re.sub(r"^(?:live\s+by|go\s+live\s+(?:by|in))\s+", "", tm.group(1).strip(" .,;"))
            updates["timeline"] = val
            break

    # 4. Competitor
    if re.search(r"\b(no\s+competitor|not\s+evaluating\s+anyone|only\s+looking\s+at\s+(?:us|meera)|none\s+other)\b", low):
        updates["competitor"] = "none"
    else:
        comp_m = re.search(
            r"\b(Competitor\s+[A-Z0-9]+|Zoho(?:\s+CRM)?|Freshsales|Salesforce|LeadSquared|HubSpot|Interakt|Tally|Vyapar|Odoo)\b",
            msg,
            re.IGNORECASE,
        )
        if comp_m:
            updates["competitor"] = comp_m.group(1).strip()

    # 5. Pain point
    pain_m = re.search(
        r"\b(?:pain|problem|challenge|issue|struggl\w*|bottleneck|frustrat\w*|losing|tracks?\s+on|manual\w*|stuck\s+with)\b([^.!?]{0,120})",
        msg,
        re.IGNORECASE,
    )
    if pain_m:
        snippet = pain_m.group(0).strip(" .,;")
        if len(snippet) >= 6:
            updates["pain"] = snippet[:140]
    elif re.search(r"\b(whatsapp|excel|spreadsheet|paper|missed\s+follow|no\s+visibility|rep\s+updates|erp\s+reporting|slow\s+quoting|manual\s+entry)\b", low):
        updates["pain"] = msg[:140]

    # 6. Next step
    ns_m = re.search(
        r"\b(?:next\s+step|will\s+send|going\s+to\s+send|schedule|book|demo|pilot|trial|sign[-\s]?off|proposal|quotation|follow[-\s]?up\s+call|onboarding)\b([^.!?]{0,90})",
        msg,
        re.IGNORECASE,
    )
    if ns_m:
        ns_val = ns_m.group(0).strip(" .,;")
        if len(ns_val) >= 4:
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

    # 8. Industry (useful for blank sessions)
    if not current_slots.get("industry"):
        ind_aliases = {
            "trading": "trading",
            "trader": "trading",
            "wholesale": "trading",
            "distributor": "trading",
            "manufacturing": "manufacturing",
            "factory": "manufacturing",
            "manufacturer": "manufacturing",
            "retail": "retail",
            "store": "retail",
            "interior": "interior_design",
            "logistics": "logistics",
            "freight": "logistics",
            "cold chain": "logistics",
            "it services": "it_services",
            "software": "it_services",
            "food": "food_processing",
            "spice": "food_processing",
            "healthcare": "healthcare",
            "pharma": "healthcare",
            "hospital": "healthcare",
            "clinic": "healthcare",
        }
        for kw, ind in ind_aliases.items():
            if kw in low:
                updates["industry"] = ind
                break

    return updates


def _local_extract_coach(prompt: str) -> dict[str, Any]:
    all_labels = (
        "CUSTOMER", "COMPANY", "TITLE", "CITY", "INDUSTRY", "STAGE", "AMOUNT",
        "CONVERSION_PCT", "CONVERSION_TIER", "BEST_TIME_WINDOW", "CURRENT_SLOTS_JSON",
        "PROOF_JSON", "CRM_NOTES", "ENRICHMENT", "RECENT_CHAT", "REP_MESSAGE",
        "SUGGESTED_NEXT_QUESTION",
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
    suggested_q = _grab("SUGGESTED_NEXT_QUESTION", "")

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

    slot_updates = _extract_coach_slot_updates(rep_message, current_slots)
    merged = {**current_slots, **slot_updates}

    # Build industry proof mention
    proof_line = ""
    first_proof = proof_list[0] if proof_list else None
    if first_proof:
        proof_line = (
            f"Clients like {first_proof.get('company')} in {str(first_proof.get('industry', industry)).replace('_', ' ')} "
            f"use Meera ({first_proof.get('benefit', 'streamlined field updates')})."
        )

    is_blank = not customer or customer.lower() in ("unknown", "none", "new prospect")
    comp_display = company or "this account"
    cust_display = customer or "the prospect"
    ind_display = (merged.get("industry") or industry or "B2B").replace("_", " ")
    amt_val = merged.get("amount") or amount_raw
    comp_competitor = merged.get("competitor")
    has_comp = bool(comp_competitor and str(comp_competitor).lower() not in ("none", "null", "n/a"))

    if is_blank and not rep_message:
        reply = (
            "Ready to prep your next call. Tell me which customer or company you are working on, "
            "and I will pull CRM context, win likelihood, and industry proof for Meera."
        )
        next_q = suggested_q or "Which customer or company are you preparing to call?"
    elif rep_message:
        ack_bits: list[str] = []
        if slot_updates.get("decision_maker") is True:
            ack_bits.append("decision-maker sign-off confirmed")
        if slot_updates.get("amount"):
            ack_bits.append(f"budget updated to INR {int(slot_updates['amount']):,}")
        if slot_updates.get("timeline"):
            ack_bits.append(f"target timeline set to {slot_updates['timeline']}")
        if slot_updates.get("competitor"):
            ack_bits.append(f"competitor noted ({slot_updates['competitor']})")
        if slot_updates.get("pain"):
            ack_bits.append("core pain captured")
        if slot_updates.get("next_step"):
            ack_bits.append(f"next step logged ({slot_updates['next_step']})")

        ack_text = (
            "Got it — " + ", ".join(ack_bits) + "."
            if ack_bits
            else f"Noted your update for {comp_display}."
        )
        outlook = f"Current win likelihood sits at {conv_pct} (Tier {conv_tier})."
        q_part = suggested_q or f"Shall we lock a call slot during {best_win}?"
        parts = [ack_text, outlook]
        if proof_line:
            parts.append(proof_line)
        parts.append(q_part)
        reply = " ".join(parts[:4])
        next_q = suggested_q or None
    else:
        intro = (
            f"Loaded {cust_display} at {comp_display} ({ind_display}, stage: {stage}"
            + (f", INR {int(amt_val):,}" if str(amt_val).isdigit() else "")
            + f"). Current conversion outlook is {conv_pct} (Tier {conv_tier})."
        )
        q_part = suggested_q or f"Want to schedule a call in the {best_win} window?"
        parts = [intro]
        if proof_line:
            parts.append(proof_line)
        parts.append(q_part)
        reply = " ".join(parts)
        next_q = suggested_q or None

    talking_points: list[str] = [
        f"Call during {best_win} and open with a concise 15-minute agenda focused on {comp_display}'s field team.",
    ]
    if first_proof:
        talking_points.append(
            f"Cite peer proof: {first_proof.get('company')} ({str(first_proof.get('industry', ind_display)).replace('_', ' ')}) uses Meera — {first_proof.get('benefit')}."
        )
    if has_comp:
        talking_points.append(
            f"Pre-empt {comp_competitor} objection: highlight Meera's 30-second voice-to-CRM flow with zero evening typing for ground reps."
        )
    else:
        talking_points.append(
            "Pre-empt adoption objection: show how field reps save ~4 minutes per visit with confirm-before-write voice updates on Meera."
        )
    if merged.get("timeline"):
        talking_points.append(
            f"Anchor onboarding backward from their {merged['timeline']} target so sign-off stays on track."
        )
    elif amt_val and str(amt_val).isdigit():
        talking_points.append(
            f"Confirm commercial scope around INR {int(amt_val):,} and propose a quick pilot start date."
        )

    known_summary_bits = [
        f"Account: {cust_display} ({comp_display}, {ind_display}).",
        f"Deal is in {stage} stage with {conv_pct} (Tier {conv_tier}) conversion probability.",
    ]
    if merged.get("decision_maker") is True:
        known_summary_bits.append("Decision-maker alignment is confirmed.")
    if merged.get("timeline"):
        known_summary_bits.append(f"Target go-live timeline: {merged['timeline']}.")
    if has_comp:
        known_summary_bits.append(f"Active competitor in play: {comp_competitor}.")
    if merged.get("pain"):
        known_summary_bits.append(f"Key pain noted: {merged['pain']}.")
    known_summary_bits.append(f"Recommended call window: {best_win}.")
    private_notes = " ".join(known_summary_bits[:5])

    first_name = cust_display.split()[0] if cust_display and not is_blank else "there"
    opening_line = (
        f"Hi {first_name}, thanks for taking a few minutes — I put together a quick Meera walkthrough tailored for {comp_display}"
        + (f" based on how {first_proof['company']} runs field updates." if first_proof else ".")
    )

    return {
        "slot_updates": slot_updates,
        "reply": reply,
        "next_question": next_q,
        "talking_points": talking_points[:5],
        "private_notes": private_notes,
        "opening_line": opening_line,
    }


def _local_fallback(prompt: str, schema: type[BaseModel] | dict[str, Any]) -> dict[str, Any]:
    json_schema = _schema_to_json(schema)
    props = json_schema.get("properties", {})
    if "slot_updates" in props and "talking_points" in props and "private_notes" in props:
        raw = _local_extract_coach(prompt)
    elif "questions" in props and "likely_objection" in props:
        raw = _local_extract_prep(prompt)
    else:
        raw = _local_extract_plan(prompt)
    return _validate_output(raw, schema)


def call_structured(prompt: str, schema: type[BaseModel] | dict[str, Any]) -> dict[str, Any]:
    """Execute structured JSON generation via Gemini -> OpenAI-compatible provider -> local rules."""
    gemini_key = get_gemini_api_key()
    if gemini_key:
        try:
            result = _call_gemini(prompt, schema, gemini_key)
            set_last_engine("gemini")
            return result
        except Exception as exc:
            logger.warning("Gemini structured call failed (%s); switching to fallback.", exc.__class__.__name__)

    fallback_key = get_fallback_api_key()
    if fallback_key:
        try:
            result = _call_openai_compatible(prompt, schema, fallback_key)
            set_last_engine(_fallback_engine_name())
            return result
        except Exception as exc:
            logger.warning("Fallback LLM API failed (%s); using deterministic local fallback.", exc.__class__.__name__)

    set_last_engine("local")
    return _local_fallback(prompt, schema)
