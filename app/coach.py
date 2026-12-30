"""Conversational sales coach engine for GroundVoice."""

from __future__ import annotations

from collections.abc import Iterator
from difflib import SequenceMatcher
import hashlib
import inspect
import json
import logging
import re
import uuid
from datetime import datetime
from typing import Any

from app import crm, enrich as enrich_mod, llm, planner, predict, profile as profile_mod
from app.config import STAGES, get_fallback_api_key
from app.db import get_conn, now_iso, row_to_dict, rows_to_dicts
from app.llm import clean_transcript
from app.models import CoachTurn, ExtractedCustomer

logger = logging.getLogger("groundvoice.coach")
_DEFAULT_STREAM_COACH_TURN = llm.stream_coach_turn
_DEFAULT_STREAM_STRUCTURED = llm.stream_structured

STAGE_RANK: dict[str, int] = {
    "won": 5,
    "negotiation": 4,
    "proposal": 3,
    "qualified": 2,
    "contacted": 1,
    "new": 0,
    "lost": -1,
}

SLOT_KEYS: tuple[str, ...] = (
    "decision_maker",
    "decision_maker_name",
    "budget",
    "timeline",
    "competitor",
    "pain",
    "next_step",
    "industry",
    "amount",
    "stage",
    "role",
    "employees",
)

_CONTINUING_TRAILING_FILLERS = frozenset(
    {
        "and",
        "but",
        "so",
        "also",
        "then",
        "because",
        "plus",
        "with",
        "like",
    }
)
_TERMINAL_PUNCTUATION = (".", "!", "?", "।")
_NUMBER_OR_AMOUNT_RE = re.compile(r"^[₹$]?\d[\d,]*(?:\.\d+)?[kKmMbB]?%?$")


def _is_continuing(message: str) -> bool:
    """Return True when a rep utterance looks unfinished / mid-briefing.

    Deterministic heuristic:
    1. Empty -> True.
    2. Ends with ellipsis ("..." / "…") -> True.
    3. Last word is a trailing conjunction/filler ("and", "but", "so", "also",
       "then", "because", "plus", "with", "like") -> True.
    4. Ends with terminal punctuation (., !, ?, ।) -> False (complete turn,
       regardless of word count).
    5. Fewer than 6 whitespace-separated words -> True (short unpunctuated
       fragments such as "budget is 90000" stay ack-only).
    6. Last token is not a number/amount -> True.
    7. Otherwise -> False (complete rep turn ready for a full coach reply).
    """
    trimmed = (message or "").strip()
    if not trimmed:
        return True

    if trimmed.endswith("...") or trimmed.endswith("…"):
        return True

    words = trimmed.split()
    last_raw = words[-1]
    last_alpha = re.sub(r"[^\w]+$", "", last_raw.lower())
    if last_alpha in _CONTINUING_TRAILING_FILLERS:
        return True

    if trimmed.endswith(_TERMINAL_PUNCTUATION):
        return False

    if len(words) < 6:
        return True

    last_clean = last_raw.strip(".,!?;:\"'()[]{}")
    last_is_number = bool(_NUMBER_OR_AMOUNT_RE.match(last_clean))
    if not last_is_number:
        return True

    return False


_CONTINUING_ACKS: tuple[str, ...] = (
    "Okay.",
    "Right, go on.",
    "Understood.",
    "Makes sense — continue.",
    "Got you.",
    "Listening — keep going.",
)


def _stable_hash_idx(seed_text: str, modulo: int) -> int:
    if modulo <= 1:
        return 0
    digest = hashlib.md5((seed_text or "").encode("utf-8")).hexdigest()[:8]
    return int(digest, 16) % modulo


def _norm_ws_lower(text: str | None) -> str:
    if not text:
        return ""
    return re.sub(r"\s+", " ", text).strip().lower()


def _normalize_question(text: str | None) -> str:
    if not text:
        return ""
    return re.sub(r"[^a-z0-9]+", "", text.lower())


def _build_continuing_ack(
    slot_updates: dict[str, Any],
    message: str = "",
    prev_reply: str = "",
) -> str:
    """Short deterministic ack (<= 6 words, <= 40 chars, no 'noted') while rep is mid-briefing."""
    seed = f"{message}|{sorted((slot_updates or {}).items())}"
    idx = _stable_hash_idx(seed, len(_CONTINUING_ACKS))
    chosen = _CONTINUING_ACKS[idx]
    if prev_reply and _norm_ws_lower(chosen) == _norm_ws_lower(prev_reply):
        chosen = _CONTINUING_ACKS[(idx + 1) % len(_CONTINUING_ACKS)]
    return chosen


def _compute_conversation_state(
    slots: dict[str, Any],
    customer: dict[str, Any] | None,
    deal: dict[str, Any] | None,
    *,
    continuing: bool,
    asked_slots: dict[str, int] | None = None,
    workspace_id: str | None = None,
) -> str:
    """Compute conversation_state for frontend turn-taking."""
    if continuing:
        return "listening_for_rep"
    missing_slot, _ = _pick_next_question(
        slots, customer, deal, asked_slots=asked_slots, workspace_id=workspace_id
    )
    if missing_slot is None:
        return "brief_complete"
    return "ready_for_question"


def _format_customer_card(cust: dict[str, Any] | None) -> dict[str, Any] | None:
    if not cust:
        return None
    return {
        "id": int(cust["id"]),
        "name": cust.get("name"),
        "company": cust.get("company"),
        "industry": cust.get("industry"),
        "city": cust.get("city"),
        "title": cust.get("title"),
        "seniority": cust.get("seniority"),
        "employees": cust.get("employees"),
    }


def _format_deal_card(deal: dict[str, Any] | None) -> dict[str, Any] | None:
    if not deal:
        return None
    return {
        "id": int(deal["id"]),
        "title": deal.get("title"),
        "stage": deal.get("stage"),
        "amount": deal.get("amount"),
        "competitor": deal.get("competitor"),
        "touches": deal.get("touches"),
        "next_step": deal.get("next_step"),
    }


_PLACEHOLDER_NAMES = frozenset({"", "new prospect", "unknown", "unnamed account contact"})
_PLACEHOLDER_COMPANIES = frozenset({"", "unnamed account", "unknown"})
_PLACEHOLDER_COMPANY_TEXT_RE = re.compile(r"\bunnamed account\b", re.IGNORECASE)
_PLACEHOLDER_NAME_TEXT_RE = re.compile(r"\bnew prospect\b", re.IGNORECASE)


def _is_placeholder_name(name: str | None) -> bool:
    s = (name or "").strip()
    low = s.lower()
    return low in _PLACEHOLDER_NAMES or low.endswith(" contact")


def _is_placeholder_company(company: str | None) -> bool:
    s = (company or "").strip()
    return s.lower() in _PLACEHOLDER_COMPANIES


def _is_placeholder_customer(cust: dict[str, Any] | None) -> bool:
    """Return True when a customer row is an unnamed placeholder account."""
    if not cust:
        return False
    company = (cust.get("company") or "").strip()
    name = (cust.get("name") or "").strip()
    if _is_placeholder_company(company):
        return True
    if name.lower() in ("", "new prospect"):
        return True
    return False


def _display_customer_name(cust: dict[str, Any] | None, default: str = "the contact") -> str:
    if not cust:
        return default
    name = (cust.get("name") or "").strip()
    if _is_placeholder_name(name):
        return default
    return name


def _display_company_name(cust: dict[str, Any] | None, default: str = "the account") -> str:
    if not cust:
        return default
    company = (cust.get("company") or "").strip()
    if _is_placeholder_company(company):
        return default
    return company


def _scrub_placeholder_text(text: str | None) -> str:
    if not text:
        return ""
    out = _PLACEHOLDER_COMPANY_TEXT_RE.sub("the account", text)
    out = _PLACEHOLDER_NAME_TEXT_RE.sub("the contact", out)
    return out


def _init_slots(customer: dict[str, Any] | None, deal: dict[str, Any] | None) -> dict[str, Any]:
    is_placeholder = _is_placeholder_customer(customer)
    dm: bool | None = None
    if deal is not None and deal.get("decision_maker"):
        dm = True

    amount = int(deal["amount"]) if (deal and deal.get("amount")) else None
    budget = str(amount) if amount is not None else None
    competitor = deal.get("competitor") if (deal and deal.get("competitor")) else None
    next_step = deal.get("next_step") if (deal and deal.get("next_step")) else None
    stage = (
        deal.get("stage")
        if (deal and deal.get("stage"))
        else ("new" if (customer and not is_placeholder) else None)
    )
    industry = None if is_placeholder else (customer.get("industry") if customer else None)
    employees = int(customer["employees"]) if (customer and customer.get("employees")) else None

    return {
        "decision_maker": dm,
        "decision_maker_name": None,
        "budget": budget,
        "timeline": None,
        "competitor": competitor,
        "pain": None,
        "next_step": next_step,
        "industry": industry,
        "amount": amount,
        "stage": stage,
        "role": None,
        "employees": employees,
    }


def _normalize_slot_updates(
    slots: dict[str, Any],
    updates: dict[str, Any] | None,
) -> dict[str, Any]:
    merged = dict(slots)
    for k in SLOT_KEYS:
        merged.setdefault(k, None)

    if not updates:
        return merged

    raw_budget_upd = str(updates.get("budget") or "").strip()
    budget_is_rate = bool(raw_budget_upd and llm._RATE_BUDGET_RE.search(raw_budget_upd))
    rate_number: int | None = None
    if budget_is_rate:
        m_rn = re.search(r"(\d[\d,]*)", raw_budget_upd)
        if m_rn:
            digits_rn = m_rn.group(1).replace(",", "")
            if digits_rn.isdigit():
                rate_number = int(digits_rn)

    for key, val in updates.items():
        if key not in SLOT_KEYS or val is None:
            continue
        if key == "decision_maker":
            if isinstance(val, bool):
                merged["decision_maker"] = val
            elif isinstance(val, str):
                low = val.strip().lower()
                if low in ("true", "yes", "1", "confirmed"):
                    merged["decision_maker"] = True
                elif low in ("false", "no", "0"):
                    merged["decision_maker"] = False
            elif isinstance(val, int):
                merged["decision_maker"] = bool(val)
        elif key == "decision_maker_name":
            norm_dm_name = llm.normalize_decision_maker_name(str(val))
            if norm_dm_name:
                merged["decision_maker_name"] = norm_dm_name
        elif key == "amount":
            try:
                amt = int(str(val).replace(",", "").strip())
                if budget_is_rate and rate_number is not None and amt == rate_number:
                    continue
                if amt > 0:
                    merged["amount"] = amt
                    existing_b = str(merged.get("budget") or "")
                    if not (existing_b and llm._RATE_BUDGET_RE.search(existing_b)):
                        merged["budget"] = str(amt)
            except (ValueError, TypeError):
                pass
        elif key == "budget":
            s_val = str(val).strip()
            if s_val:
                merged["budget"] = s_val
                if not llm._RATE_BUDGET_RE.search(s_val):
                    digits = "".join(ch for ch in s_val if ch.isdigit())
                    if digits.isdigit() and int(digits) > 0:
                        merged["amount"] = int(digits)
        elif key == "employees":
            try:
                emp = int(str(val).replace(",", "").strip())
                if emp > 0:
                    merged["employees"] = emp
            except (ValueError, TypeError):
                pass
        elif key == "stage":
            st = str(val).strip().lower()
            if st in STAGES:
                merged["stage"] = st
        else:
            s_val = str(val).strip()
            if s_val:
                merged[key] = s_val

    return merged


def best_time(
    deal: dict[str, Any] | None,
    customer: dict[str, Any] | None,
    now: datetime | None = None,
) -> list[dict[str, str]]:
    """Deterministic rule-based call timing recommendations (2-3 windows)."""
    _ = now or datetime.now()
    cust = customer or {}
    dl = deal or {}

    seniority = (cust.get("seniority") or "").strip().lower()
    title = (cust.get("title") or "").strip().lower()
    industry = (cust.get("industry") or "").strip().lower().replace(" ", "_")
    touches = int(dl.get("touches") or 1)
    latency = float(dl.get("reply_latency_hours") or 10.0)

    is_owner_or_dm = (
        seniority in ("owner", "director", "vp")
        or bool(dl.get("decision_maker"))
        or any(k in title for k in ("owner", "founder", "partner", "director", "proprietor", "md", "ceo"))
    )

    windows: list[dict[str, str]] = []
    seen: set[str] = set()

    def _add(window: str, why: str) -> None:
        if window not in seen:
            seen.add(window)
            windows.append({"window": window, "why": why})

    if touches >= 4:
        _add(
            "Today / Tomorrow 10:30–12:00 IST",
            f"Deal is at {touches} touches — follow up urgently today or tomorrow before momentum fades.",
        )

    if latency >= 20.0:
        _add(
            "Tue–Thu 09:30–11:00 IST",
            f"Reply latency averages {int(round(latency))}h — calling earlier in the day catches them before operational rush.",
        )

    if industry in ("retail", "trading"):
        _add(
            "Tue–Fri 15:00–17:00 IST",
            "Retail and trading teams avoid Monday mornings and Saturdays due to dispatches; mid-week afternoon gets higher pickup.",
        )

    if is_owner_or_dm:
        _add(
            "Tue–Thu 11:00–13:00 IST",
            "Owners and senior decision-makers are most reachable mid-week late morning after daily standups.",
        )

    if len(windows) < 2:
        _add(
            "Tue–Thu 11:00–13:00 IST",
            "Mid-week late morning consistently shows the highest B2B connect rate.",
        )

    if len(windows) < 3:
        _add(
            "Wed–Thu 16:00–17:30 IST",
            "Late-afternoon wrap-up slot works well for quick commercial confirmation.",
        )

    return windows[:3]


def _normalize_db_industry(industry: str | None) -> str | None:
    """Normalise slot industry labels to lowercase CRM industry values matching seed conventions."""
    if not industry:
        return None
    low = re.sub(r"[\s\-]+", "_", industry.strip().lower())
    mapping = {
        "it": "it_services",
        "it_services": "it_services",
        "software": "it_services",
        "saas": "it_services",
        "tech": "it_services",
        "technology": "it_services",
        "manufacturing": "manufacturing",
        "retail": "retail",
        "healthcare": "healthcare",
        "pharma": "pharma",
        "logistics": "logistics",
        "trading": "trading",
        "interior_design": "interior_design",
        "food_processing": "food_processing",
        "education": "education",
        "finance": "finance",
        "real_estate": "real_estate",
        "textiles": "textiles",
    }
    return mapping.get(low, low)


def get_proof_points(
    industry: str | None,
    exclude_customer_id: int | None = None,
    limit: int = 3,
    workspace_id: str | None = None,
) -> list[dict[str, Any]]:
    """Find 1-3 peer customers using the active product (preferring same industry, won/advanced stages)."""
    norm_ind = _normalize_db_industry(industry) or ""
    prof = profile_mod.get_profile(workspace_id)
    product_name = prof["product_name"]
    currency = prof.get("currency") or "INR"

    with get_conn() as conn:
        if workspace_id is not None:
            rows = rows_to_dicts(
                conn.execute(
                    """
                    SELECT
                        d.id AS deal_id,
                        d.title AS deal_title,
                        d.stage AS stage,
                        d.amount AS amount,
                        d.touches AS touches,
                        d.won AS won,
                        c.id AS customer_id,
                        c.name AS name,
                        c.company AS company,
                        c.industry AS industry,
                        c.city AS city,
                        c.employees AS employees,
                        c.revenue_inr AS revenue_inr,
                        c.domain AS domain,
                        c.email AS email,
                        c.title AS title,
                        c.seniority AS seniority
                    FROM deals d
                    JOIN customers c ON c.id = d.customer_id AND c.workspace_id = d.workspace_id
                    WHERE d.stage != 'lost' AND d.workspace_id = ?
                    """,
                    (workspace_id,),
                ).fetchall()
            )
        else:
            rows = rows_to_dicts(
                conn.execute(
                    """
                    SELECT
                        d.id AS deal_id,
                        d.title AS deal_title,
                        d.stage AS stage,
                        d.amount AS amount,
                        d.touches AS touches,
                        d.won AS won,
                        c.id AS customer_id,
                        c.name AS name,
                        c.company AS company,
                        c.industry AS industry,
                        c.city AS city,
                        c.employees AS employees,
                        c.revenue_inr AS revenue_inr,
                        c.domain AS domain,
                        c.email AS email,
                        c.title AS title,
                        c.seniority AS seniority
                    FROM deals d
                    JOIN customers c ON c.id = d.customer_id
                    WHERE d.stage != 'lost'
                    """
                ).fetchall()
            )

    candidates = [
        r
        for r in rows
        if (exclude_customer_id is None or int(r["customer_id"]) != int(exclude_customer_id))
        and not _is_placeholder_customer(r)
    ]

    def _sort_key(r: dict[str, Any]) -> tuple[int, int, int]:
        st = (r.get("stage") or "new").lower()
        rank = STAGE_RANK.get(st, 0)
        won_flag = 1 if (st == "won" or r.get("won") == 1) else 0
        return (won_flag, rank, int(r.get("amount") or 0))

    same_ind = [
        r
        for r in candidates
        if norm_ind and (r.get("industry") or "").strip().lower().replace(" ", "_") == norm_ind
    ]
    same_ind_adv = [r for r in same_ind if STAGE_RANK.get((r.get("stage") or "").lower(), 0) >= 2]

    if same_ind_adv:
        picked = sorted(same_ind_adv, key=_sort_key, reverse=True)[:limit]
    elif same_ind:
        picked = sorted(same_ind, key=_sort_key, reverse=True)[:limit]
    else:
        all_adv = [r for r in candidates if STAGE_RANK.get((r.get("stage") or "").lower(), 0) >= 2]
        pool = all_adv or candidates
        picked = sorted(pool, key=_sort_key, reverse=True)[:limit]

    proofs: list[dict[str, Any]] = []
    for item in picked:
        stage = (item.get("stage") or "qualified").lower()
        amount = int(item.get("amount") or 0)
        touches = int(item.get("touches") or 1)
        enr = enrich_mod.enrich(
            {
                "id": item["customer_id"],
                "name": item.get("name"),
                "company": item.get("company"),
                "domain": item.get("domain"),
                "industry": item.get("industry"),
                "employees": item.get("employees"),
                "revenue_inr": item.get("revenue_inr"),
                "city": item.get("city"),
                "title": item.get("title"),
                "seniority": item.get("seniority"),
                "email": item.get("email"),
            },
            workspace_id=workspace_id,
        )
        signals = (enr or {}).get("signals") or []

        parts: list[str] = []
        if stage == "won" or item.get("won") == 1:
            parts.append(f"closed on {product_name}")
            parts.append(f"went live in {touches} {'touch' if touches == 1 else 'touches'}")
        else:
            parts.append(f"in {stage} on {product_name}")
            parts.append(f"advanced in {touches} {'touch' if touches == 1 else 'touches'}")
        if amount > 0:
            parts.append(f"annual plan at {currency} {amount:,}")
        if signals:
            parts.append(str(signals[0]))

        proofs.append(
            {
                "company": item.get("company") or "Peer Account",
                "name": item.get("name") or "",
                "industry": item.get("industry") or norm_ind or "b2b",
                "stage": stage,
                "amount": amount,
                "benefit": "; ".join(parts),
            }
        )

    if not proofs and prof.get("proof_points"):
        for pp in (prof.get("proof_points") or [])[:limit]:
            ind_label = str(pp.get("industry") or norm_ind or "b2b")
            headline = str(pp.get("headline") or "").strip()
            metric = str(pp.get("metric") or "").strip()
            benefit = f"{headline}; {metric}" if metric else headline
            proofs.append(
                {
                    "company": f"{ind_label.replace('_', ' ').title()} peer",
                    "name": "",
                    "industry": ind_label,
                    "stage": "won",
                    "amount": 0,
                    "benefit": benefit or f"closed on {product_name}",
                }
            )
    return proofs


def crisp_reply(text: str | None, max_chars: int = 220) -> str:
    """Post-process coach replies so they stay short, plain, and speech-friendly."""
    return llm.crisp_reply(text, max_chars=max_chars)


def _clamp_turn_fields(
    turn: CoachTurn,
    final_next_q: str | None,
) -> tuple[str, str | None, dict[str, Any]]:
    reply_text = crisp_reply(_scrub_placeholder_text(turn.reply), max_chars=220)
    clamped_next_q = (
        (llm.clamp_text(_scrub_placeholder_text(final_next_q), 120) or None)
        if final_next_q
        else None
    )
    clamped_tps = [
        tp
        for tp in (
            llm.clamp_text(_scrub_placeholder_text(item), 140)
            for item in (turn.talking_points or [])
        )
        if tp
    ][:3]
    clamped_notes = llm.clamp_text(_scrub_placeholder_text(turn.private_notes), 320)
    clamped_opening = (
        (llm.clamp_text(_scrub_placeholder_text(turn.opening_line), 160) or None)
        if turn.opening_line
        else None
    )
    notes_obj = {
        "talking_points": clamped_tps,
        "private_notes": clamped_notes,
        "opening_line": clamped_opening,
    }
    return reply_text, clamped_next_q, notes_obj


def _pick_next_question(
    slots: dict[str, Any],
    customer: dict[str, Any] | None,
    deal: dict[str, Any] | None,
    asked_slots: dict[str, int] | None = None,
    workspace_id: str | None = None,
) -> tuple[str | None, str | None]:
    """Return (missing_slot_key, question_text) in strict priority order, skipping >=2-ask slots."""
    asked = asked_slots or {}
    prof = profile_mod.get_profile(workspace_id)
    product_name = prof["product_name"]
    currency = prof.get("currency") or "INR"
    dq = prof.get("discovery_questions") or {}

    def _ask_count(key: str) -> int:
        try:
            return int(asked.get(key, 0) or 0)
        except (ValueError, TypeError):
            return 0

    is_placeholder = _is_placeholder_customer(customer)
    cust_name = _display_customer_name(customer, default="the contact")
    company = _display_company_name(customer, default="the account")
    amount = slots.get("amount") or (deal.get("amount") if deal else None)
    amt_str = f"{currency} {int(amount):,}" if amount else "this rollout"

    def _render_slot_q(slot: str, default_a0: str, default_a1: str) -> str:
        if _ask_count(slot) == 0:
            tpl = dq.get(slot)
            if isinstance(tpl, str) and tpl.strip():
                return profile_mod.render_template_str(
                    tpl.strip(),
                    company=company,
                    customer=cust_name,
                    product=product_name,
                    product_name=product_name,
                    amount=amt_str,
                    currency=currency,
                )
            return default_a0
        return default_a1

    if (not customer or is_placeholder) and _ask_count("customer") < 2:
        q = _render_slot_q(
            "customer",
            "Which customer or company are you preparing to call?",
            "Which company is this contact with?",
        )
        return ("customer", q)

    if slots.get("decision_maker") is None and _ask_count("decision_maker") < 2:
        q = _render_slot_q(
            "decision_maker",
            f"Has {cust_name} confirmed who signs off on {amt_str} at {company}?",
            f"Who makes the final purchase decision at {company}?",
        )
        return ("decision_maker", q)

    if not slots.get("budget") and not slots.get("amount") and _ask_count("budget") < 2:
        q = _render_slot_q(
            "budget",
            f"What {currency} budget has {company} set aside for {product_name}?",
            f"Did {cust_name} share a ballpark budget range for {company}?",
        )
        return ("budget", q)

    if slots.get("budget") and not slots.get("amount") and _ask_count("amount") < 2:
        q = _render_slot_q(
            "amount",
            f"What's the total monthly amount {company} is expecting to spend?",
            f"Roughly what total deal value does that work out to for {company}?",
        )
        return ("amount", q)

    has_known_employees = bool(
        slots.get("employees") or (customer and not is_placeholder and customer.get("employees"))
    )
    if not has_known_employees and _ask_count("employees") < 2:
        q = _render_slot_q(
            "employees",
            f"What team size or scale at {company} will be covered by {product_name}?",
            f"What team size is {cust_name} planning to roll out?",
        )
        return ("employees", q)

    if not slots.get("timeline") and _ask_count("timeline") < 2:
        q = _render_slot_q(
            "timeline",
            f"When does {cust_name} need {product_name} live at {company}?",
            f"What go-live timeline is {company} aiming for?",
        )
        return ("timeline", q)

    if not slots.get("competitor") and _ask_count("competitor") < 2:
        q = _render_slot_q(
            "competitor",
            f"Is {company} evaluating any competitor alongside {product_name}?",
            f"Are any other options in the running alongside {product_name} at {company}?",
        )
        return ("competitor", q)

    if not slots.get("pain") and _ask_count("pain") < 2:
        q = _render_slot_q(
            "pain",
            f"What is the biggest challenge {company} wants to solve with {product_name}?",
            f"What main need pushed {cust_name} to look at {product_name}?",
        )
        return ("pain", q)

    if not slots.get("next_step") and _ask_count("next_step") < 2:
        q = _render_slot_q(
            "next_step",
            f"What concrete next step will move {company} forward after your call?",
            f"What follow-up call or action did you lock in with {cust_name}?",
        )
        return ("next_step", q)

    return None, None


def _score_conversion(
    slots: dict[str, Any],
    customer: dict[str, Any] | None,
    deal: dict[str, Any] | None,
    prev_probability: float | None = None,
    workspace_id: str | None = None,
) -> dict[str, Any]:
    base_deal = dict(deal or {"source": "field_visit", "reply_latency_hours": 10.0, "touches": 1})
    comp_val = slots.get("competitor")
    has_comp = bool(comp_val and str(comp_val).strip().lower() not in ("none", "no", "null", "n/a"))
    if not has_comp:
        base_deal["competitor"] = None

    dm_slot = slots.get("decision_maker")
    if dm_slot is False:
        base_deal["decision_maker"] = 0

    cust_for_score = dict(customer or {})
    if dm_slot is False:
        cust_for_score["seniority"] = "manager"
    if slots.get("industry") and (not cust_for_score.get("industry") or cust_for_score.get("source") == "voice_agent"):
        cust_for_score["industry"] = _normalize_db_industry(str(slots["industry"]))
    if slots.get("employees"):
        cust_for_score["employees"] = int(slots["employees"])
    if slots.get("role"):
        cust_for_score["title"] = str(slots["role"])

    feat_row = predict.build_deal_feature_row(
        deal=base_deal,
        customer=cust_for_score or None,
        signal_overrides={
            "stage": slots.get("stage") or base_deal.get("stage") or "qualified",
            "amount": slots.get("amount") or base_deal.get("amount") or 25000,
            "competitor": comp_val if has_comp else False,
            "decision_maker": True if dm_slot is True else False,
            "touches": base_deal.get("touches") or 1,
        },
    )
    if dm_slot is False:
        feat_row["decision_maker"] = 0

    scored = predict.score_features(
        feat_row,
        exclude_deal_id=int(deal["id"]) if deal and deal.get("id") else None,
        workspace_id=workspace_id,
    )
    prob = float(scored["probability"])
    movement = round(prob - float(prev_probability), 2) if prev_probability is not None else 0.0
    return {
        "probability": prob,
        "tier": scored["tier"],
        "drivers": scored["drivers"],
        "movement": movement,
        "engine": scored.get("engine", "gbdt"),
    }


def _build_coach_prompt(
    customer: dict[str, Any] | None,
    deal: dict[str, Any] | None,
    slots: dict[str, Any],
    conversion: dict[str, Any],
    best_windows: list[dict[str, str]],
    proof: list[dict[str, Any]],
    recent_notes: list[dict[str, Any]],
    enrichment: dict[str, Any] | None,
    recent_messages: list[dict[str, Any]],
    rep_message: str,
    suggested_next_question: str | None,
    rep_is_continuing: bool = False,
    next_slot: str | None = None,
    asked_questions: list[str] | None = None,
    last_asked_slot: str | None = None,
    workspace_id: str | None = None,
) -> str:
    is_placeholder = _is_placeholder_customer(customer)
    cust_name = _display_customer_name(customer, default="Unknown")
    company = _display_company_name(customer, default="Unknown")
    industry = (
        slots.get("industry")
        or (None if is_placeholder else (customer or {}).get("industry"))
        or "B2B"
    ).replace("_", " ")
    city = (customer or {}).get("city") or "India"
    title = slots.get("role") or (customer or {}).get("title") or "Contact"
    stage = slots.get("stage") or (deal or {}).get("stage") or "qualified"
    amount = slots.get("amount") or (deal or {}).get("amount") or ""
    prob_pct = f"{int(round(float(conversion.get('probability', 0.5)) * 100))}%"
    tier = conversion.get("tier", "B")
    top_win = best_windows[0]["window"] if best_windows else "Tue–Thu 11:00–13:00 IST"
    raw_notes_txt = " | ".join(n.get("body", "") for n in recent_notes[:3]) or (deal or {}).get("last_note") or "None"
    notes_txt = _scrub_placeholder_text(raw_notes_txt) or "None"
    enr_summary = "None" if is_placeholder else ((enrichment or {}).get("summary") or "None")
    history_lines = "\n".join(
        f"- {m['role']}: {m['content']}" for m in recent_messages[-4:]
    ) or "None yet"
    prev_coach_replies = [
        m["content"] for m in recent_messages if m.get("role") == "coach" and m.get("content")
    ][-2:]
    asked_q_list = list(asked_questions or [])
    all_slots_filled = suggested_next_question is None

    prof = profile_mod.get_profile(workspace_id)
    product_name = prof["product_name"]
    category = prof["category"]
    one_liner = prof.get("one_liner") or ""
    pricing_model = prof.get("pricing_model") or ""
    value_props = prof.get("value_props") or []
    product_desc = f"{product_name} ({category})"
    if one_liner:
        product_desc += f" — {one_liner}"
    if pricing_model:
        product_desc += f". Pricing: {pricing_model}"
    if value_props:
        product_desc += f". Key value props: {'; '.join(value_props[:5])}"

    return f"""You are GroundVoice, a conversational B2B sales coach for Indian sales reps selling {product_desc}.

CUSTOMER: {cust_name}
COMPANY: {company}
TITLE: {title}
CITY: {city}
INDUSTRY: {industry}
STAGE: {stage}
AMOUNT: {amount}
CONVERSION_PCT: {prob_pct}
CONVERSION_TIER: {tier}
BEST_TIME_WINDOW: {top_win}
CURRENT_SLOTS_JSON: {json.dumps(slots)}
PROOF_JSON: {json.dumps(proof)}
CRM_NOTES: {notes_txt}
ENRICHMENT: {enr_summary}
RECENT_CHAT:
{history_lines}
PREVIOUS_COACH_REPLIES: {json.dumps(prev_coach_replies)}
ASKED_QUESTIONS: {json.dumps(asked_q_list)}
LAST_ASKED_SLOT: {last_asked_slot or "null"}
NEXT_SLOT: {next_slot or "null"}
REP_MESSAGE: {rep_message}
REP_IS_CONTINUING: {"true" if rep_is_continuing else "false"}
ALL_SLOTS_FILLED: {"true" if all_slots_filled else "false"}
SUGGESTED_NEXT_QUESTION: {suggested_next_question or ""}

Rules:
1. Sound like a sharp colleague on a call, not a form. Never start with "Noted", "Got it", "Okay", or "Thanks" — and never use the word "noted" at all.
2. Never invent customer facts not in CRM, enrichment, or the rep's messages.
3. Extract any new deal facts from REP_MESSAGE into `slot_updates` (allowed keys: decision_maker, decision_maker_name, budget, timeline, competitor, pain, next_step, industry, amount, stage, role, employees). If the rep names the person who signs off, put the plain name in `decision_maker_name` and set `decision_maker` true. If REP_MESSAGE states a per-employee or monthly rate, put that phrase in `budget` and leave `amount` null until a total amount is stated.
4. React to the specific fact the rep just gave (a name, a number, a date, a concern) in your own words — do not copy the rep's sentence back. Vary your openers and sentence shapes between turns and never repeat PREVIOUS_COACH_REPLIES.
5. Never ask a question that appears in ASKED_QUESTIONS, and never ask about a slot already filled in CURRENT_SLOTS_JSON.
6. Keep `reply` to 1-2 short sentences (<= 30 words). When REP_IS_CONTINUING is true, give a brief 1-4 word acknowledgement (no "noted"), set `next_question` to null, and still extract `slot_updates`.
7. When NEXT_SLOT is not null and REP_IS_CONTINUING is false, end `reply` with the next question (using SUGGESTED_NEXT_QUESTION as a starting point, phrased naturally) and set `next_question` (<= 15 words). When NEXT_SLOT is null, do NOT ask any discovery question (`next_question` must be null; if ALL_SLOTS_FILLED is true, summarise the best call window + proof and close with "Want me to log this and book the call?").
8. `talking_points`: 2-3 items, each <= 12 words. `private_notes`: max 2 sentences (<= 35 words). `opening_line`: <= 18 words.
9. Never talk about yourself as a product or mention third-party API vendors.
"""


def _load_customer_context(
    conn: Any,
    customer_id: int | None,
    deal_id: int | None = None,
    workspace_id: str | None = None,
) -> tuple[
    dict[str, Any] | None,
    dict[str, Any] | None,
    list[dict[str, Any]],
    dict[str, Any] | None,
]:
    if customer_id is None:
        return None, None, [], None

    if workspace_id is not None:
        cust = row_to_dict(
            conn.execute(
                "SELECT * FROM customers WHERE id = ? AND workspace_id = ?",
                (int(customer_id), workspace_id),
            ).fetchone()
        )
    else:
        cust = row_to_dict(
            conn.execute("SELECT * FROM customers WHERE id = ?", (int(customer_id),)).fetchone()
        )
    if not cust:
        raise LookupError(f"Customer {customer_id} not found")

    eff_ws = workspace_id if workspace_id is not None else cust.get("workspace_id")
    deal: dict[str, Any] | None = None
    if deal_id is not None:
        if eff_ws is not None:
            deal = row_to_dict(
                conn.execute(
                    "SELECT * FROM deals WHERE id = ? AND workspace_id = ?",
                    (int(deal_id), eff_ws),
                ).fetchone()
            )
        else:
            deal = row_to_dict(conn.execute("SELECT * FROM deals WHERE id = ?", (int(deal_id),)).fetchone())
    if deal is None:
        if eff_ws is not None:
            deal = row_to_dict(
                conn.execute(
                    "SELECT * FROM deals WHERE customer_id = ? AND workspace_id = ? AND won IS NULL ORDER BY id DESC LIMIT 1",
                    (int(customer_id), eff_ws),
                ).fetchone()
            )
        else:
            deal = row_to_dict(
                conn.execute(
                    "SELECT * FROM deals WHERE customer_id = ? AND won IS NULL ORDER BY id DESC LIMIT 1",
                    (int(customer_id),),
                ).fetchone()
            )
    if deal is None:
        if eff_ws is not None:
            deal = row_to_dict(
                conn.execute(
                    "SELECT * FROM deals WHERE customer_id = ? AND workspace_id = ? ORDER BY id DESC LIMIT 1",
                    (int(customer_id), eff_ws),
                ).fetchone()
            )
        else:
            deal = row_to_dict(
                conn.execute(
                    "SELECT * FROM deals WHERE customer_id = ? ORDER BY id DESC LIMIT 1",
                    (int(customer_id),),
                ).fetchone()
            )

    if eff_ws is not None:
        notes = rows_to_dicts(
            conn.execute(
                "SELECT id, rep, body, created_at FROM notes WHERE customer_id = ? AND workspace_id = ? ORDER BY id DESC LIMIT 3",
                (int(customer_id), eff_ws),
            ).fetchall()
        )
    else:
        notes = rows_to_dicts(
            conn.execute(
                "SELECT id, rep, body, created_at FROM notes WHERE customer_id = ? ORDER BY id DESC LIMIT 3",
                (int(customer_id),),
            ).fetchall()
        )
    enrichment = enrich_mod.enrich(cust, workspace_id=eff_ws)
    return cust, deal, notes, enrichment


def _build_session_payload(
    session_id: str,
    rep: str,
    customer: dict[str, Any] | None,
    deal: dict[str, Any] | None,
    slots: dict[str, Any],
    conversion: dict[str, Any],
    next_question: str | None,
    best_windows: list[dict[str, str]],
    proof: list[dict[str, Any]],
    notes_obj: dict[str, Any],
    messages: list[dict[str, Any]],
    scheduled: dict[str, Any] | None,
    engine: str,
    ack_only: bool = False,
    conversation_state: str | None = None,
    asked_slots: dict[str, int] | None = None,
    last_asked_slot: str | None = None,
    workspace_id: str | None = None,
) -> dict[str, Any]:
    normalized_slots = dict(slots)
    for k in SLOT_KEYS:
        normalized_slots.setdefault(k, None)
    conv_state = conversation_state or _compute_conversation_state(
        normalized_slots,
        customer,
        deal,
        continuing=ack_only,
        asked_slots=asked_slots,
        workspace_id=workspace_id,
    )
    return {
        "session_id": session_id,
        "rep": rep,
        "customer": _format_customer_card(customer),
        "deal": _format_deal_card(deal),
        "stage": normalized_slots.get("stage") or (deal.get("stage") if deal else None),
        "slots": normalized_slots,
        "conversion": conversion,
        "prediction": conversion,
        "next_question": next_question,
        "asked_slots": dict(asked_slots or {}),
        "last_asked_slot": last_asked_slot,
        "ack_only": bool(ack_only),
        "conversation_state": conv_state,
        "best_time": best_windows,
        "proof": proof,
        "notes": notes_obj,
        "messages": [
            {
                "role": m["role"],
                "content": m["content"],
                **({"created_at": m["created_at"]} if m.get("created_at") else {}),
            }
            for m in messages
        ],
        "scheduled": scheduled,
        "engine": engine,
    }


def _try_match_customer_from_message(
    conn: Any,
    message: str,
    workspace_id: str | None = None,
) -> dict[str, Any] | None:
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
    all_customers = [c for c in all_customers if not _is_placeholder_customer(c)]
    res = planner.match_customer_records(ExtractedCustomer(), all_customers, transcript=message)
    if res.match is not None:
        return next((c for c in all_customers if int(c["id"]) == res.match.customer_id), None)
    return None


_BUSINESS_SUFFIXES = frozenset(
    {
        "solutions",
        "solution",
        "labs",
        "lab",
        "technologies",
        "technology",
        "systems",
        "system",
        "industries",
        "industry",
        "traders",
        "trader",
        "trading",
        "pvt",
        "ltd",
        "private",
        "limited",
        "inc",
        "corp",
        "corporation",
        "llp",
        "tech",
        "enterprises",
        "enterprise",
        "services",
        "logistics",
        "interiors",
        "packaging",
        "hardware",
        "foods",
        "pharma",
        "software",
        "consulting",
        "group",
        "motors",
        "tools",
        "meditech",
        "cloudworks",
        "electricals",
        "equipments",
        "distributors",
    }
)

_NON_COMPANY_WORDS = frozenset(
    {
        "him",
        "her",
        "them",
        "us",
        "me",
        "you",
        "his",
        "their",
        "our",
        "my",
        "there",
        "here",
        "home",
        "office",
        "work",
        "today",
        "yesterday",
        "tomorrow",
        "monday",
        "tuesday",
        "wednesday",
        "thursday",
        "friday",
        "saturday",
        "sunday",
        "january",
        "february",
        "march",
        "april",
        "may",
        "june",
        "july",
        "august",
        "september",
        "october",
        "november",
        "december",
        "next",
        "this",
        "last",
        "morning",
        "afternoon",
        "evening",
        "week",
        "month",
        "year",
        "call",
        "meeting",
        "india",
        "delhi",
        "mumbai",
        "bengaluru",
        "bangalore",
        "pune",
        "hyderabad",
        "chennai",
        "kolkata",
        "ahmedabad",
        "jaipur",
        "coimbatore",
        "surat",
        "indore",
        "kochi",
        "noida",
        "gurgaon",
        "gurugram",
        "it",
        "software",
        "retail",
        "manufacturing",
        "healthcare",
        "logistics",
        "education",
        "finance",
        "unknown",
        "unnamed",
        "none",
        "nothing",
        "not",
        "unsure",
        "tbd",
        "account",
        "prospect",
    }
)

_PERSON_STOPWORDS = frozenset(
    {
        "him",
        "her",
        "them",
        "us",
        "you",
        "the",
        "a",
        "an",
        "my",
        "our",
        "their",
        "his",
        "this",
        "that",
        "new",
        "client",
        "prospect",
        "lead",
        "customer",
        "account",
        "team",
        "someone",
        "somebody",
        "owner",
        "founder",
        "director",
        "ceo",
        "cto",
        "md",
        "manager",
        "partner",
        "today",
        "yesterday",
        "tomorrow",
        "up",
        "back",
        "again",
    }
)

_PERSON_SECOND_STOPWORDS = frozenset(
    {
        "at",
        "from",
        "of",
        "in",
        "on",
        "for",
        "with",
        "to",
        "about",
        "regarding",
        "and",
        "but",
        "who",
        "he",
        "she",
        "they",
        "is",
        "was",
        "wants",
        "wanted",
        "said",
        "told",
        "needs",
        "needed",
        "today",
        "yesterday",
        "tomorrow",
        "last",
        "this",
        "next",
        "morning",
        "afternoon",
        "evening",
        "monday",
        "tuesday",
        "wednesday",
        "thursday",
        "friday",
        "saturday",
        "sunday",
    }
)

_LEGAL_COMPANY_NOISE = frozenset(
    {"pvt", "ltd", "private", "limited", "llp", "inc", "corp", "corporation", "co", "company", "the", "and"}
)
_GENERIC_COMPANY_CATEGORY = frozenset(
    {
        "solution",
        "technology",
        "technologie",
        "system",
        "industry",
        "industrie",
        "trader",
        "trading",
        "enterprise",
        "service",
        "group",
        "consulting",
    }
)


_HONORIFIC_TOKENS = frozenset(
    {"mr", "mrs", "ms", "miss", "dr", "prof", "shri", "sri", "smt", "shrimati"}
)
_FILLER_WORD_RE = re.compile(rf"^{llm._FILLER_TOKEN_CORE}$", re.IGNORECASE)


def _is_filler_word(token: str) -> bool:
    cleaned = re.sub(r"[^a-zA-Z-]", "", (token or "")).lower()
    if not cleaned or cleaned == "uh-huh":
        return False
    return bool(_FILLER_WORD_RE.fullmatch(cleaned))


def _format_company_casing(raw_company: str) -> str:
    tokens = raw_company.split()
    out: list[str] = []
    for tok in tokens:
        low_clean = re.sub(r"[^a-z0-9]", "", tok.lower())
        if low_clean in ("llp", "it"):
            out.append(low_clean.upper())
        elif tok.islower():
            out.append(tok.capitalize())
        else:
            out.append(tok)
    return " ".join(out)


def _sanitize_company_name(raw_company: str | None) -> str | None:
    """Strip any filler tokens from an extracted company name; return None if invalid."""
    if not raw_company:
        return None
    words = [
        w.strip(" .,;:\"'")
        for w in raw_company.strip().split()
        if w.strip(" .,;:\"'") and not _is_filler_word(w)
    ]
    if not words:
        return None
    norm_words = [re.sub(r"[^a-z0-9]", "", w.lower()) for w in words]
    norm_words = [w for w in norm_words if w]
    if not norm_words:
        return None
    if len(norm_words) == 1 and (
        norm_words[0] in _NON_COMPANY_WORDS or norm_words[0] in _HONORIFIC_TOKENS
    ):
        return None
    if all(w in _NON_COMPANY_WORDS or w in _HONORIFIC_TOKENS for w in norm_words):
        return None
    return _format_company_casing(" ".join(words))


def _extract_company_from_message(msg: str) -> str | None:
    """Extract a company name from mid-conversation statements like 'He is from Metalab Solutions and he is the CEO.'"""
    text = clean_transcript(msg or "")
    if not text:
        return None

    explicit_patterns = (
        (
            False,
            r"\b(?:he|she|they)(?:'s|'re|\s+(?:is|are|was|were|works|work|working))\s+(?:from|at|with|for)\s+(.+)",
        ),
        (True, r"\b(?:his|her|their)\s+company(?:\s+name)?\s*(?:is|=|:)\s*(.+)"),
        (True, r"\bcompany(?:\s+name)?\s*(?:is|=|:)\s*(.+)"),
    )

    candidates: list[tuple[bool, bool, str]] = []
    for is_company_label, pat in explicit_patterns:
        m = re.search(pat, text, flags=re.IGNORECASE)
        if m:
            candidates.append((True, is_company_label, m.group(1)))

    for m_from in re.finditer(r"\bfrom\s+(.+)", text, flags=re.IGNORECASE):
        candidates.append((False, False, m_from.group(1)))

    for is_explicit, is_company_label, raw_tail in candidates:
        tail = raw_tail.strip()
        # Cut at punctuation boundaries (preserve internal dots like Pvt. or Co. only before space+lower/end)
        tail = re.split(r"[,;!?()\n]", tail, maxsplit=1)[0]
        tail = re.sub(r"\.\s*$", "", tail).strip()
        # Cut trailing clauses / verbs ("and he is the CEO", "is a private limited", etc.)
        tail = re.split(
            r"\s+and\s+(?!sons\b|brothers\b|co\b|company\b|associates\b|partners\b)"
            r"|\s+(?:but|who|where|which|that|because|so|since|while|though)\b"
            r"|\s+(?:is|are|was|were)\s+(?:a|an|the|in|looking|planning|evaluating|trying|based|private|public)\b"
            r"|\s+(?:he|she|they|we|i)\s+(?:is|are|was|were|has|have|wants?|wanted|needs?|said|told|mentioned|works?|will)\b"
            r"|\s+(?:today|yesterday|tomorrow|last\s+week|this\s+week|next\s+week|next\s+month)\b",
            tail,
            maxsplit=1,
            flags=re.IGNORECASE,
        )[0].strip()

        tail = re.sub(r"^(?:a\s+company\s+called|a\s+firm\s+called|the)\s+", "", tail, flags=re.IGNORECASE).strip()
        tail = tail.strip(" .,;:\"'")
        if not tail:
            continue

        words = [w for w in tail.split() if not _is_filler_word(w)]
        if not words or len(words) > 6:
            continue
        norm_words = [re.sub(r"[^a-z0-9]", "", w.lower()) for w in words]
        norm_words = [w for w in norm_words if w]
        if not norm_words:
            continue
        if len(norm_words) == 1 and (
            norm_words[0] in _NON_COMPANY_WORDS or norm_words[0] in _HONORIFIC_TOKENS
        ):
            continue
        if all(w in _NON_COMPANY_WORDS or w in _HONORIFIC_TOKENS for w in norm_words):
            continue

        has_suffix = any(w in _BUSINESS_SUFFIXES for w in norm_words)
        cap_count = sum(1 for w in words if w[:1].isupper())
        sanitized = _sanitize_company_name(" ".join(words))
        if not sanitized:
            continue

        if is_explicit:
            if has_suffix or cap_count >= 1 or is_company_label:
                if not _is_placeholder_company(sanitized):
                    return sanitized
        else:
            if has_suffix or (len(words) >= 2 and cap_count >= 2):
                if not _is_placeholder_company(sanitized):
                    return sanitized

    return None


def _cap_person_token(tok: str) -> str:
    if tok.lower() == "ji":
        return "ji"
    if tok.islower() or tok.isupper():
        return tok[:1].upper() + tok[1:].lower()
    return tok


def _sanitize_person_name(raw_name: str | None) -> str | None:
    """Strip leading honorifics (Mr., Mrs., Ms., Shri, Smt, ...) and filler words from a person name."""
    if not raw_name:
        return None
    raw_tokens = [t.strip(" .,;:\"'") for t in raw_name.strip().split()]
    tokens = [t for t in raw_tokens if t and not _is_filler_word(t)]
    while tokens and tokens[0].lower().rstrip(".") in _HONORIFIC_TOKENS:
        tokens.pop(0)
    tokens = [t for t in tokens if t.lower().rstrip(".") not in _HONORIFIC_TOKENS]
    if not tokens:
        return None

    first = tokens[0]
    first_low = first.lower()
    if (
        len(first) < 2
        or first_low in _PERSON_STOPWORDS
        or first_low in _BUSINESS_SUFFIXES
        or _is_filler_word(first)
    ):
        return None

    if len(tokens) >= 2:
        sec = tokens[1]
        sec_low = sec.lower()
        if sec_low == "ji":
            return f"{_cap_person_token(first)} ji"
        if (
            len(sec) >= 2
            and sec_low not in _PERSON_SECOND_STOPWORDS
            and sec_low not in _PERSON_STOPWORDS
            and sec_low not in _BUSINESS_SUFFIXES
            and not _is_filler_word(sec)
        ):
            return f"{_cap_person_token(first)} {_cap_person_token(sec)}"

    return _cap_person_token(first)


def _extract_person_name_from_message(msg: str) -> str | None:
    """Extract contact person name from phrases like 'I met Manu ji yesterday' or 'I met uh Mr. Rakesh yesterday'."""
    text = clean_transcript(msg or "")
    if not text:
        return None
    m = re.search(
        r"\b(?:met|meet|spoke\s+(?:with|to)|talked\s+(?:with|to)|called|visited|speaking\s+(?:with|to)|talking\s+(?:with|to)|meeting\s+with)\s+"
        r"(?:with\s+)?"
        rf"(?:(?:{llm._FILLER_TOKEN_CORE})[,\s]+)*"
        r"(?:(?:mr|mrs|ms|miss|dr|prof|shri|sri|smt|shrimati)\.?\s+)*"
        r"([A-Za-z][a-zA-Z]{1,20})(?:\s+([A-Za-z][a-zA-Z]{1,20}))?",
        text,
        flags=re.IGNORECASE,
    )
    if not m:
        return None

    first = m.group(1).strip(" .,;")
    second = (m.group(2) or "").strip(" .,;")
    candidate = first
    if second:
        sec_low = second.lower()
        if sec_low == "ji":
            candidate = f"{first} ji"
        elif (
            second[:1].isupper()
            and sec_low not in _PERSON_SECOND_STOPWORDS
            and sec_low not in _PERSON_STOPWORDS
            and sec_low not in _BUSINESS_SUFFIXES
            and sec_low.rstrip(".") not in _HONORIFIC_TOKENS
            and not _is_filler_word(second)
        ):
            candidate = f"{first} {second}"

    return _sanitize_person_name(candidate)


def _company_similarity_keys(name: str | None) -> tuple[str, set[str], str]:
    if not name:
        return "", set(), ""
    raw_tokens = [t for t in re.sub(r"[^a-z0-9]+", " ", name.lower()).split() if t]
    if not raw_tokens:
        return "", set(), ""
    non_legal = [t for t in raw_tokens if t not in _LEGAL_COMPANY_NOISE] or raw_tokens
    stemmed = [t[:-1] if (len(t) >= 4 and t.endswith("s")) else t for t in non_legal]
    core = [t for t in stemmed if t not in _GENERIC_COMPANY_CATEGORY] or stemmed
    return "".join(core), set(core), "".join(stemmed)


def _fuzzy_match_customer_by_company(
    conn: Any,
    company: str,
    workspace_id: str | None = None,
) -> dict[str, Any] | None:
    """Fuzzy-match an existing CRM customer by normalised company tokens ('metalab solutions' ≈ 'meta labs solutions')."""
    q_core_str, q_core_set, q_full_str = _company_similarity_keys(company)
    if not q_core_str and not q_full_str:
        return None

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
    best_score = 0.0
    best_cust: dict[str, Any] | None = None

    for cust in all_customers:
        if _is_placeholder_customer(cust):
            continue
        c_core_str, c_core_set, c_full_str = _company_similarity_keys(cust.get("company"))
        if not c_core_str and not c_full_str:
            continue

        core_ratio = (
            SequenceMatcher(None, q_core_str, c_core_str).ratio()
            if (len(q_core_str) >= 3 and len(c_core_str) >= 3)
            else 0.0
        )
        full_ratio = (
            SequenceMatcher(None, q_full_str, c_full_str).ratio()
            if (len(q_full_str) >= 3 and len(c_full_str) >= 3)
            else 0.0
        )
        dice = planner._dice_overlap(q_core_set, c_core_set)

        if core_ratio >= 0.86 or dice >= 0.80 or (full_ratio >= 0.88 and core_ratio >= 0.70):
            score = max(core_ratio, dice, full_ratio * 0.95)
            if score > best_score:
                best_score = score
                best_cust = cust

    return best_cust


def _insert_prospect_account(
    conn: Any,
    *,
    name: str,
    company: str,
    rep: str,
    note_snippet: str,
    slots: dict[str, Any] | None = None,
    workspace_id: str | None = None,
) -> dict[str, Any]:
    slot_map = slots or {}
    role_title = str(slot_map.get("role") or "").strip() or "Decision Maker"
    db_ind = _normalize_db_industry(slot_map.get("industry")) or "trading"
    emp_val = int(slot_map["employees"]) if slot_map.get("employees") else None
    amt_val = int(slot_map["amount"]) if slot_map.get("amount") else 0
    dm_val = 1 if slot_map.get("decision_maker") is True else 0
    stage_val = slot_map.get("stage") if slot_map.get("stage") in STAGES else "qualified"
    comp_val = (
        slot_map.get("competitor")
        if (slot_map.get("competitor") and str(slot_map.get("competitor")).lower() != "none")
        else None
    )
    next_val = slot_map.get("next_step") or None

    ts = now_iso()
    cur_c = conn.execute(
        """
        INSERT INTO customers (
            name, company, domain, email, phone, city,
            industry, employees, revenue_inr, seniority, title,
            owner_rep, source, created_at, workspace_id
        ) VALUES (?, ?, NULL, NULL, NULL, NULL, ?, ?, NULL, 'owner', ?, ?, 'voice_agent', ?, ?)
        """,
        (name, company, db_ind, emp_val, role_title, rep or "Priya", ts, workspace_id),
    )
    cid = int(cur_c.lastrowid)
    prof = profile_mod.get_profile(workspace_id)
    deal_title = profile_mod.format_deal_title(company, prof)
    deal_currency = prof.get("currency") or "INR"
    cur_d = conn.execute(
        """
        INSERT INTO deals (
            customer_id, title, stage, amount, currency,
            competitor, source, touches, reply_latency_hours,
            decision_maker, won, closed_at, created_at,
            next_step, last_note, workspace_id
        ) VALUES (?, ?, ?, ?, ?, ?, 'voice_agent', 1, 8.0, ?, NULL, NULL, ?, ?, ?, ?)
        """,
        (
            cid,
            deal_title,
            stage_val,
            amt_val,
            deal_currency,
            comp_val,
            dm_val,
            ts,
            next_val,
            note_snippet[:240],
            workspace_id,
        ),
    )
    did = int(cur_d.lastrowid)
    predict.score(did, persist=True, conn=conn, workspace_id=workspace_id)
    return row_to_dict(conn.execute("SELECT * FROM customers WHERE id = ?", (cid,)).fetchone())  # type: ignore[return-value]


_NEW_PROSPECT_RE = re.compile(
    r"(?i:\b(?:met|spoke\s+(?:with|to)|talked\s+(?:with|to)|called|meeting\s+with|new\s+(?:client|prospect|lead|customer)|prospect)\s+)"
    r"(?:(?i:mr|mrs|ms|miss|dr|prof|shri|sri|smt|shrimati)\.?\s+)*"
    r"([A-Z][a-z]+(?:\s+(?:ji|[A-Z][a-z]+)){0,2})\s+(?i:at|from|of)\s+"
    r"([A-Z][A-Za-z0-9&.\-]*(?:\s+[A-Z][A-Za-z0-9&.\-]*){0,3})"
)
_NEW_PROSPECT_LOWER_RE = re.compile(
    r"\b(?:met|spoke\s+(?:with|to)|talked\s+(?:with|to)|called|meeting\s+with)\s+"
    r"(?:(?:mr|mrs|ms|miss|dr|prof|shri|sri|smt|shrimati)\.?\s+)*"
    r"([a-z]+(?:\s+[a-z]+){0,2})\s+(?:at|from|of)\s+"
    r"([a-z0-9][a-z0-9&.\-]*(?:\s+[a-z0-9&.\-]*){0,3}?)(?=\s+(?:today|yesterday|this|last|about|regarding|for|and|who|he|she|they|wants|said|needs)\b|[.,;!?]|$)",
    re.IGNORECASE,
)
_COMPANY_ONLY_RE = re.compile(
    r"(?i:\b(?:met|visited|called|pitched|new\s+(?:client|prospect|account))\s+(?:the\s+team\s+at\s+)?)"
    r"([A-Z][A-Za-z0-9&.\-]*(?:\s+[A-Z][A-Za-z0-9&.\-]*){1,3})\b"
)


def _try_create_prospect_from_message(
    conn: Any,
    message: str,
    rep: str,
    slots: dict[str, Any] | None = None,
    prior_rep_messages: list[str] | None = None,
    workspace_id: str | None = None,
) -> dict[str, Any] | None:
    """When a rep talks about a brand-new person/company in a blank session, create the CRM account automatically."""
    msg = clean_transcript(message or "")
    if not msg:
        return None
    name: str | None = None
    company: str | None = None

    m = _NEW_PROSPECT_RE.search(msg)
    if m:
        raw_person = m.group(1).strip(" .,;")
        company = _sanitize_company_name(m.group(2).strip(" .,;"))
        name = _sanitize_person_name(raw_person)
        if company and not name:
            name = f"{company} Contact"
    else:
        m_low = _NEW_PROSPECT_LOWER_RE.search(msg)
        if m_low:
            cand_name = m_low.group(1).strip(" .,;")
            cand_comp = m_low.group(2).strip(" .,;")
            if cand_name.lower() not in _PERSON_STOPWORDS and len(cand_comp) >= 2:
                company = _sanitize_company_name(cand_comp)
                name = _sanitize_person_name(cand_name)
                if company and not name:
                    name = f"{company} Contact"
        if not name or not company:
            m2 = _COMPANY_ONLY_RE.search(msg)
            if m2:
                cand = _sanitize_company_name(m2.group(1).strip(" .,;"))
                if cand:
                    company = cand
                    for candidate_msg in [msg, *(prior_rep_messages or [])]:
                        extracted_p = _extract_person_name_from_message(candidate_msg)
                        if extracted_p:
                            name = extracted_p
                            break
                    if not name:
                        name = f"{cand} Contact"

    if not name or not company:
        return None

    return _insert_prospect_account(
        conn,
        name=name,
        company=company,
        rep=rep,
        note_snippet=msg,
        slots=slots,
        workspace_id=workspace_id,
    )



def _collect_asked_questions(messages: list[dict[str, Any]]) -> list[str]:
    """Return ordered list of questions already asked by the coach in this session."""
    questions: list[str] = []
    seen: set[str] = set()
    for m in messages:
        if m.get("role") != "coach":
            continue
        if m.get("payload"):
            try:
                meta = json.loads(m["payload"])
                nq = meta.get("next_question")
                if nq:
                    norm_nq = _normalize_question(str(nq))
                    if norm_nq and norm_nq not in seen:
                        seen.add(norm_nq)
                        questions.append(str(nq))
            except Exception:
                pass
        content = (m.get("content") or "").strip()
        if "?" in content:
            parts = [s.strip() for s in re.split(r"(?<=[.!?])\s+", content) if s.strip()]
            for part in parts:
                if part.endswith("?"):
                    norm_p = _normalize_question(part)
                    if norm_p and norm_p not in seen:
                        seen.add(norm_p)
                        questions.append(part)
    return questions


def _post_check_coach_reply(
    reply_text: str,
    prev_coach_reply: str | None,
    seed_text: str,
    *,
    ack_only: bool = False,
) -> str:
    """Guarantee coach replies never start with 'Noted' (or use 'noted') and never repeat the previous coach reply."""
    text = (reply_text or "").strip()
    if ack_only:
        if re.match(r"^noted\b", text, flags=re.IGNORECASE) or re.search(r"\bnoted\b", text, flags=re.IGNORECASE):
            text = _build_continuing_ack({}, message=seed_text, prev_reply=prev_coach_reply or "")
        if prev_coach_reply and _norm_ws_lower(text) == _norm_ws_lower(prev_coach_reply):
            for cand in _CONTINUING_ACKS:
                if _norm_ws_lower(cand) != _norm_ws_lower(prev_coach_reply):
                    return cand
        return text

    openers = ("Right", "Makes sense", "Clear", "Good", "Solid", "Understood")
    op_idx = _stable_hash_idx(seed_text, len(openers))

    m_noted = re.match(
        r"^(?:got\s+it\s*[—–\-:,.;]+\s*)?noted(?:\s*([—–\-:,.;!]+)\s*|\s+)(.*)$",
        text,
        flags=re.IGNORECASE,
    )
    if m_noted:
        sep = (m_noted.group(1) or "").strip()
        rest = (m_noted.group(2) or "").strip()
        opener = openers[op_idx]
        if not rest:
            text = f"{opener}."
        elif sep.startswith((".", "!")):
            text = f"{opener}. {rest[:1].upper() + rest[1:]}"
        else:
            text = f"{opener} — {rest}"
    elif re.match(r"^noted\b", text, flags=re.IGNORECASE):
        text = f"{openers[op_idx]}."

    if re.search(r"\bnoted\b", text, flags=re.IGNORECASE):
        text = re.sub(r"\bnoted\b", "clear", text, flags=re.IGNORECASE)

    if prev_coach_reply and _norm_ws_lower(text) == _norm_ws_lower(prev_coach_reply):
        # Swap leading opener or prepend a distinct opener
        stripped = re.sub(
            r"^(?:Right|Makes\s+sense|Clear(?:\s+enough)?|Good(?:\s+context)?|Solid(?:\s+context)?|Understood|Helpful\s+context|So)\s*(?:[—–\-:,.;!]+\s*)",
            "",
            text,
            count=1,
            flags=re.IGNORECASE,
        ).strip()
        for step in range(len(openers)):
            alt_opener = openers[(op_idx + 1 + step) % len(openers)]
            candidate = crisp_reply(f"{alt_opener} — {stripped or text}", max_chars=220)
            if _norm_ws_lower(candidate) != _norm_ws_lower(prev_coach_reply):
                text = candidate
                break

    return crisp_reply(text, max_chars=220)


def start_session(
    customer_id: int | None = None,
    rep: str = "Priya",
    workspace_id: str | None = None,
) -> dict[str, Any]:
    """Start a new sales coach session (for an existing customer or blank)."""
    rep_clean = (rep or "Priya").strip() or "Priya"
    with get_conn() as conn:
        cust, deal, recent_notes, enrichment = _load_customer_context(
            conn, customer_id, workspace_id=workspace_id
        )

    eff_ws = workspace_id if workspace_id is not None else (cust.get("workspace_id") if cust else None)
    slots = _init_slots(cust, deal)
    conversion = _score_conversion(
        slots, cust, deal, prev_probability=None, workspace_id=eff_ws
    )
    best_windows = best_time(deal, cust)
    proof = get_proof_points(
        slots.get("industry") or (cust.get("industry") if cust else None),
        exclude_customer_id=int(cust["id"]) if cust else None,
        workspace_id=eff_ws,
    )
    asked_slots: dict[str, int] = {}
    next_slot, suggested_q = _pick_next_question(
        slots, cust, deal, asked_slots=asked_slots, workspace_id=eff_ws
    )

    prompt = _build_coach_prompt(
        customer=cust,
        deal=deal,
        slots=slots,
        conversion=conversion,
        best_windows=best_windows,
        proof=proof,
        recent_notes=recent_notes,
        enrichment=enrichment,
        recent_messages=[],
        rep_message="",
        suggested_next_question=suggested_q,
        rep_is_continuing=False,
        next_slot=next_slot,
        asked_questions=[],
        last_asked_slot=None,
        workspace_id=eff_ws,
    )
    with profile_mod.workspace_scope(eff_ws):
        raw = llm.call_structured(prompt, CoachTurn)
    engine = llm.get_last_engine()
    turn = CoachTurn.model_validate(raw)

    # Always enforce priority-ordered missing slot question when a slot is missing
    raw_next_q = turn.next_question if (turn.next_question and suggested_q) else suggested_q
    reply_text, final_next_q, notes_obj = _clamp_turn_fields(turn, raw_next_q)
    reply_text = _post_check_coach_reply(reply_text, None, rep_clean, ack_only=False)

    emitted_slot = next_slot if (final_next_q and next_slot) else None
    if emitted_slot:
        asked_slots[emitted_slot] = 1
    last_asked_slot = emitted_slot
    conv_state = _compute_conversation_state(
        slots, cust, deal, continuing=False, asked_slots=asked_slots, workspace_id=eff_ws
    )

    session_id = f"cs_{uuid.uuid4().hex[:10]}"
    ts = now_iso()
    turn_meta = {
        "notes": notes_obj,
        "conversion": conversion,
        "next_question": final_next_q,
        "next_slot": emitted_slot,
        "ack_only": False,
        "conversation_state": conv_state,
        "engine": engine,
    }

    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO coach_sessions (
                id, customer_id, deal_id, rep, slots, last_probability, scheduled,
                asked_slots, last_asked_slot, synced_state, created_at, updated_at, workspace_id
            ) VALUES (?, ?, ?, ?, ?, ?, NULL, ?, ?, NULL, ?, ?, ?)
            """,
            (
                session_id,
                int(cust["id"]) if cust else None,
                int(deal["id"]) if deal else None,
                rep_clean,
                json.dumps(slots),
                conversion["probability"],
                json.dumps(asked_slots),
                last_asked_slot,
                ts,
                ts,
                eff_ws,
            ),
        )
        conn.execute(
            """
            INSERT INTO coach_messages (session_id, role, content, payload, created_at, workspace_id)
            VALUES (?, 'coach', ?, ?, ?, ?)
            """,
            (session_id, reply_text, json.dumps(turn_meta), ts, eff_ws),
        )

    messages = [{"role": "coach", "content": reply_text, "created_at": ts}]
    return _build_session_payload(
        session_id=session_id,
        rep=rep_clean,
        customer=cust,
        deal=deal,
        slots=slots,
        conversion=conversion,
        next_question=final_next_q,
        best_windows=best_windows,
        proof=proof,
        notes_obj=notes_obj,
        messages=messages,
        scheduled=None,
        engine=engine,
        ack_only=False,
        conversation_state=conv_state,
        asked_slots=asked_slots,
        last_asked_slot=last_asked_slot,
        workspace_id=eff_ws,
    )


def _echo_token_set(text: str | None) -> set[str]:
    if not text:
        return set()
    return set(re.findall(r"[a-z0-9]+", text.lower()))


def _jaccard_similarity(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    union = a | b
    if not union:
        return 0.0
    return len(a & b) / len(union)


def _is_coach_echo(
    clean_msg: str,
    last_coach_content: str | None,
    last_coach_question: str | None = None,
) -> bool:
    """Return True when clean_msg (>= 4 words) echoes the last coach message/question (Jaccard >= 0.85)."""
    if len(clean_msg.split()) < 4:
        return False
    rep_tokens = _echo_token_set(clean_msg)
    if len(rep_tokens) < 3:
        return False

    candidates: list[str] = []
    if last_coach_content:
        candidates.append(last_coach_content)
        if "?" in last_coach_content:
            sents = [
                s.strip()
                for s in llm._split_sentences_preserving_abbrevs(last_coach_content)
                if s.strip()
            ]
            if sents and sents[-1].endswith("?"):
                candidates.append(sents[-1])
    if last_coach_question:
        candidates.append(last_coach_question)

    for cand in candidates:
        if len(cand.split()) < 4:
            continue
        if _jaccard_similarity(rep_tokens, _echo_token_set(cand)) >= 0.85:
            return True
    return False


def reply(
    session_id: str,
    message: str,
    workspace_id: str | None = None,
) -> dict[str, Any]:
    """Process a rep message in an existing coach session and return updated state."""
    raw_msg = (message or "").strip()
    if not raw_msg:
        raise ValueError("Message cannot be empty.")

    clean_msg = clean_transcript(raw_msg)
    if not clean_msg:
        existing_payload = get_session(session_id, workspace_id=workspace_id)
        existing_payload["ack_only"] = True
        existing_payload["conversation_state"] = "listening_for_rep"
        return existing_payload

    echo_detected = False
    with get_conn() as conn:
        if workspace_id is not None:
            sess = row_to_dict(
                conn.execute(
                    "SELECT * FROM coach_sessions WHERE id = ? AND workspace_id = ?",
                    (session_id, workspace_id),
                ).fetchone()
            )
        else:
            sess = row_to_dict(
                conn.execute("SELECT * FROM coach_sessions WHERE id = ?", (session_id,)).fetchone()
            )
        if not sess:
            raise LookupError(f"Coach session {session_id} not found")

        eff_ws = workspace_id if workspace_id is not None else sess.get("workspace_id")
        customer_id = sess.get("customer_id")
        deal_id = sess.get("deal_id")
        slots = json.loads(sess.get("slots") or "{}")
        prev_prob = sess.get("last_probability")
        scheduled = json.loads(sess["scheduled"]) if sess.get("scheduled") else None
        asked_slots: dict[str, int] = json.loads(sess.get("asked_slots") or "{}")
        last_asked_slot: str | None = sess.get("last_asked_slot")
        synced_state: dict[str, Any] | None = (
            json.loads(sess["synced_state"]) if sess.get("synced_state") else None
        )

        existing_msgs = rows_to_dicts(
            conn.execute(
                "SELECT role, content, payload, created_at FROM coach_messages WHERE session_id = ? ORDER BY id ASC",
                (session_id,),
            ).fetchall()
        )

        prev_meta: dict[str, Any] = {}
        prev_coach_reply: str | None = None
        for m in reversed(existing_msgs):
            if m["role"] == "coach":
                if prev_coach_reply is None and m.get("content"):
                    prev_coach_reply = str(m["content"])
                if not prev_meta and m.get("payload"):
                    try:
                        prev_meta = json.loads(m["payload"])
                    except Exception:
                        pass
                if prev_coach_reply is not None and prev_meta:
                    break

        if _is_coach_echo(
            clean_msg,
            prev_coach_reply,
            str(prev_meta["next_question"]) if prev_meta.get("next_question") else None,
        ):
            echo_detected = True

    if echo_detected:
        existing_payload = get_session(session_id, workspace_id=eff_ws)
        existing_payload["ack_only"] = True
        existing_payload["conversation_state"] = "listening_for_rep"
        return existing_payload

    with get_conn() as conn:

        if not last_asked_slot and prev_meta.get("next_slot"):
            last_asked_slot = str(prev_meta["next_slot"])

        # Pre-extract deterministic slot updates first so role/industry/employees are ready if a new prospect is created
        det_updates = llm._extract_coach_slot_updates(
            clean_msg,
            slots,
            last_asked_slot=last_asked_slot,
            workspace_id=eff_ws,
        )
        provisional_slots = _normalize_slot_updates(slots, det_updates)

        created_new_prospect = False
        prior_rep_msgs = [
            str(m["content"]) for m in reversed(existing_msgs) if m.get("role") == "rep" and m.get("content")
        ]

        # If blank session, match an existing customer or resolve/create a newly mentioned company/prospect
        if customer_id is None:
            matched_cust = _try_match_customer_from_message(conn, clean_msg, workspace_id=eff_ws)
            if matched_cust is None:
                extracted_comp = _extract_company_from_message(clean_msg)
                if extracted_comp:
                    matched_cust = _fuzzy_match_customer_by_company(
                        conn, extracted_comp, workspace_id=eff_ws
                    )
                    if matched_cust is None:
                        person_name: str | None = None
                        for candidate_msg in [clean_msg, *prior_rep_msgs]:
                            person_name = _extract_person_name_from_message(candidate_msg)
                            if person_name:
                                break
                        matched_cust = _insert_prospect_account(
                            conn,
                            name=person_name or f"{extracted_comp} Contact",
                            company=extracted_comp,
                            rep=sess.get("rep") or "Priya",
                            note_snippet=clean_msg,
                            slots=provisional_slots,
                            workspace_id=eff_ws,
                        )
                        created_new_prospect = True
            if matched_cust is None:
                matched_cust = _try_create_prospect_from_message(
                    conn,
                    clean_msg,
                    sess.get("rep") or "Priya",
                    slots=provisional_slots,
                    prior_rep_messages=prior_rep_msgs,
                    workspace_id=eff_ws,
                )
                if matched_cust is not None:
                    created_new_prospect = True
            if matched_cust is not None:
                customer_id = int(matched_cust["id"])

        if customer_id is None:
            # Prospect fallback: never leave a call without a CRM account to sync into
            _cust_fb, _created_fb = _prospect_fallback_if_needed(
                conn,
                session_id,
                sess.get("rep") or "Priya",
                None,
                clean_msg,
                prior_rep_msgs,
                provisional_slots,
                len([m for m in existing_msgs if m.get("role") == "rep"]) + 1,
                workspace_id=eff_ws,
            )
            if _cust_fb is not None:
                customer_id = int(_cust_fb["id"])
                created_new_prospect = True

        cust, deal, recent_notes, enrichment = _load_customer_context(
            conn, customer_id, deal_id, workspace_id=eff_ws
        )
        if deal is not None and deal_id is None:
            deal_id = int(deal["id"])
        placeholder_renamed = False
        if cust is not None and (
            _is_placeholder_customer(cust) or _is_placeholder_name(cust.get("name"))
        ):
            cust, deal, renamed_now = _rename_placeholder_if_captured(
                conn,
                cust,
                deal,
                clean_msg,
                provisional_slots,
                prior_rep_msgs=prior_rep_msgs,
                workspace_id=eff_ws,
            )
            placeholder_renamed = placeholder_renamed or renamed_now
        if cust is not None and sess.get("customer_id") is None:
            if created_new_prospect:
                if provisional_slots.get("stage") is None:
                    provisional_slots["stage"] = deal.get("stage") if deal else "qualified"
            elif not _is_placeholder_customer(cust):
                # Existing CRM account matched: hydrate empty slots from CRM customer/deal
                crm_slots = _init_slots(cust, deal)
                for k, v in crm_slots.items():
                    if provisional_slots.get(k) is None and v is not None:
                        provisional_slots[k] = v

    provisional_conv = _score_conversion(
        provisional_slots, cust, deal, prev_probability=prev_prob, workspace_id=eff_ws
    )
    best_windows = best_time(deal, cust)
    proof = get_proof_points(
        provisional_slots.get("industry") or (cust.get("industry") if cust else None),
        exclude_customer_id=int(cust["id"]) if cust else None,
        workspace_id=eff_ws,
    )
    earlier_questions = _collect_asked_questions(existing_msgs)
    seen_norm_qs = {_normalize_question(q) for q in earlier_questions if _normalize_question(q)}

    continuing = _is_continuing(clean_msg)
    if continuing:
        # Short ack-only path while rep is mid-briefing: skip LLM call, keep existing notes,
        # emit next_question=None, persist both rep + ack messages, and update slots/score.
        final_slots = provisional_slots
        final_conv = provisional_conv
        final_proof = proof
        reply_text = _build_continuing_ack(
            det_updates,
            message=clean_msg,
            prev_reply=prev_coach_reply or "",
        )
        reply_text = _post_check_coach_reply(
            reply_text,
            prev_coach_reply,
            clean_msg,
            ack_only=True,
        )
        final_next_q = None
        emitted_slot: str | None = None
        new_last_asked_slot = last_asked_slot
        if new_last_asked_slot and final_slots.get(new_last_asked_slot) is not None:
            new_last_asked_slot = None
        notes_obj = prev_meta.get("notes") or {
            "talking_points": [],
            "private_notes": "",
            "opening_line": None,
        }
        engine = prev_meta.get("engine") or "local"
        ack_only = True
        conv_state = _compute_conversation_state(
            final_slots,
            cust,
            deal,
            continuing=True,
            asked_slots=asked_slots,
            workspace_id=eff_ws,
        )
    else:
        provisional_next_slot, suggested_q = _pick_next_question(
            provisional_slots, cust, deal, asked_slots=asked_slots, workspace_id=eff_ws
        )

        prompt = _build_coach_prompt(
            customer=cust,
            deal=deal,
            slots=provisional_slots,
            conversion=provisional_conv,
            best_windows=best_windows,
            proof=proof,
            recent_notes=recent_notes,
            enrichment=enrichment,
            recent_messages=existing_msgs,
            rep_message=clean_msg,
            suggested_next_question=suggested_q,
            rep_is_continuing=False,
            next_slot=provisional_next_slot,
            asked_questions=earlier_questions,
            last_asked_slot=last_asked_slot,
            workspace_id=eff_ws,
        )
        with profile_mod.workspace_scope(eff_ws):
            raw = llm.call_structured(prompt, CoachTurn)
        engine = llm.get_last_engine()
        turn = CoachTurn.model_validate(raw)

        # Merge LLM slot updates on top of deterministic extraction
        final_slots = _normalize_slot_updates(provisional_slots, turn.slot_updates)
        # Rename a placeholder prospect when a real company or contact name is captured.
        if cust is not None and (
            _is_placeholder_customer(cust) or _is_placeholder_name(cust.get("name"))
        ):
            with get_conn() as conn:
                cust, deal, renamed_post = _rename_placeholder_if_captured(
                    conn,
                    cust,
                    deal,
                    clean_msg,
                    final_slots,
                    prior_rep_msgs=prior_rep_msgs,
                    workspace_id=eff_ws,
                )
            placeholder_renamed = placeholder_renamed or renamed_post
        final_conv = _score_conversion(
            final_slots, cust, deal, prev_probability=prev_prob, workspace_id=eff_ws
        )
        final_proof = get_proof_points(
            final_slots.get("industry") or (cust.get("industry") if cust else None),
            exclude_customer_id=int(cust["id"]) if cust else None,
            workspace_id=eff_ws,
        )
        final_next_slot, final_suggested_q = _pick_next_question(
            final_slots, cust, deal, asked_slots=asked_slots, workspace_id=eff_ws
        )

        # Deduplicate next_question against all earlier coach questions in this session
        llm_next_q = (turn.next_question or "").strip() or None
        if not final_suggested_q:
            raw_next_q = None
        elif llm_next_q and _normalize_question(llm_next_q) not in seen_norm_qs:
            raw_next_q = llm_next_q
        elif _normalize_question(final_suggested_q) not in seen_norm_qs:
            raw_next_q = final_suggested_q
        else:
            raw_next_q = None

        # If turn.reply ended with a repeated question that we just replaced/dropped, align turn.reply too
        if turn.reply and "?" in turn.reply:
            sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", turn.reply.strip()) if s.strip()]
            if sentences and sentences[-1].endswith("?") and _normalize_question(sentences[-1]) in seen_norm_qs:
                prefix_sents = sentences[:-1]
                if raw_next_q:
                    turn.reply = (" ".join(prefix_sents) + " " + raw_next_q).strip()
                elif prefix_sents:
                    turn.reply = " ".join(prefix_sents)

        reply_text, final_next_q, notes_obj = _clamp_turn_fields(turn, raw_next_q)
        reply_text = _post_check_coach_reply(
            reply_text,
            prev_coach_reply,
            clean_msg,
            ack_only=False,
        )
        ack_only = False
        emitted_slot = final_next_slot if (final_next_q and final_next_slot) else None
        if emitted_slot:
            asked_slots[emitted_slot] = int(asked_slots.get(emitted_slot, 0) or 0) + 1
        new_last_asked_slot = emitted_slot
        conv_state = _compute_conversation_state(
            final_slots,
            cust,
            deal,
            continuing=False,
            asked_slots=asked_slots,
            workspace_id=eff_ws,
        )

    ts = now_iso()
    turn_meta = {
        "notes": notes_obj,
        "conversion": final_conv,
        "next_question": final_next_q,
        "next_slot": emitted_slot,
        "ack_only": ack_only,
        "conversation_state": conv_state,
        "engine": engine,
    }

    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO coach_messages (session_id, role, content, payload, created_at, workspace_id)
            VALUES (?, 'rep', ?, NULL, ?, ?)
            """,
            (session_id, clean_msg, ts, eff_ws),
        )
        conn.execute(
            """
            INSERT INTO coach_messages (session_id, role, content, payload, created_at, workspace_id)
            VALUES (?, 'coach', ?, ?, ?, ?)
            """,
            (session_id, reply_text, json.dumps(turn_meta), ts, eff_ws),
        )
        if eff_ws is not None:
            conn.execute(
                """
                UPDATE coach_sessions
                SET customer_id = ?, deal_id = ?, slots = ?, last_probability = ?,
                    asked_slots = ?, last_asked_slot = ?, updated_at = ?
                WHERE id = ? AND workspace_id = ?
                """,
                (
                    int(cust["id"]) if cust else None,
                    int(deal["id"]) if deal else None,
                    json.dumps(final_slots),
                    final_conv["probability"],
                    json.dumps(asked_slots),
                    new_last_asked_slot,
                    ts,
                    session_id,
                    eff_ws,
                ),
            )
        else:
            conn.execute(
                """
                UPDATE coach_sessions
                SET customer_id = ?, deal_id = ?, slots = ?, last_probability = ?,
                    asked_slots = ?, last_asked_slot = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    int(cust["id"]) if cust else None,
                    int(deal["id"]) if deal else None,
                    json.dumps(final_slots),
                    final_conv["probability"],
                    json.dumps(asked_slots),
                    new_last_asked_slot,
                    ts,
                    session_id,
                ),
            )

    all_msgs = existing_msgs + [
        {"role": "rep", "content": clean_msg, "created_at": ts},
        {"role": "coach", "content": reply_text, "created_at": ts},
    ]

    # If the rep explicitly asks to sync/log this conversation to CRM, write it immediately
    if cust is not None and _SYNC_INTENT_RE.search(clean_msg):
        sync_res = sync_to_crm(session_id, workspace_id=eff_ws)
        written_summary = "; ".join(sync_res.get("written") or ["Saved to CRM"])
        crm_label = profile_mod.get_profile(eff_ws)["crm_label"]
        confirm_reply = f"Done — synced to {crm_label}: {written_summary}."
        with get_conn() as conn:
            conn.execute(
                "UPDATE coach_messages SET content = ? WHERE id = (SELECT MAX(id) FROM coach_messages WHERE session_id = ? AND role = 'coach')",
                (confirm_reply, session_id),
            )
        refreshed = get_session(session_id, workspace_id=eff_ws)
        refreshed["synced"] = {
            "ok": True,
            "written": sync_res.get("written") or [],
            "deal_id": sync_res.get("deal_id"),
            "note_id": sync_res.get("note_id"),
            "activity_id": sync_res.get("activity_id"),
        }
        return refreshed

    payload = _build_session_payload(
        session_id=session_id,
        rep=sess.get("rep") or "Priya",
        customer=cust,
        deal=deal,
        slots=final_slots,
        conversion=final_conv,
        next_question=final_next_q,
        best_windows=best_windows,
        proof=final_proof,
        notes_obj=notes_obj,
        messages=all_msgs,
        scheduled=scheduled,
        engine=engine,
        ack_only=ack_only,
        conversation_state=conv_state,
        asked_slots=asked_slots,
        last_asked_slot=new_last_asked_slot,
        workspace_id=eff_ws,
    )

    # Auto-sync when customer is linked and either brief_complete or captured slots differ from synced_state
    prev_synced_slots = (synced_state or {}).get("slots")
    if cust is not None and (
        conv_state == "brief_complete"
        or final_slots != prev_synced_slots
        or placeholder_renamed
    ):
        sync_res = sync_to_crm(session_id, workspace_id=eff_ws)
        synced_sess = sync_res.get("session") or {}
        if synced_sess.get("customer"):
            payload["customer"] = synced_sess["customer"]
        if synced_sess.get("deal"):
            payload["deal"] = synced_sess["deal"]
        payload["synced"] = {
            "ok": True,
            "written": sync_res.get("written") or [],
            "deal_id": sync_res.get("deal_id"),
            "note_id": sync_res.get("note_id"),
            "activity_id": sync_res.get("activity_id"),
        }

    return payload



# ----------------------------------------------------------------------------
# Streaming reply support (reply/stream) + prospect fallback
# ----------------------------------------------------------------------------

_STREAM_SENT_SPLIT_RE = re.compile(r"(?<=[.!?।])\s+")
_HAS_SIGNAL_SLOTS = (
    "decision_maker",
    "decision_maker_name",
    "employees",
    "budget",
    "amount",
    "timeline",
    "competitor",
    "pain",
    "next_step",
)


def _split_reply_for_stream(text: str) -> list[str]:
    """Split a reply into speakable sentences (tiny trailing fragments merged into the previous sentence)."""
    cleaned = re.sub(r"\s+", " ", (text or "")).strip()
    if not cleaned:
        return []
    raw_parts = [part.strip() for part in _STREAM_SENT_SPLIT_RE.split(cleaned) if part.strip()]
    out: list[str] = []
    for part in raw_parts:
        if out and len(part.split()) <= 2 and not part.endswith(("?", "!")) and not out[-1].endswith("?"):
            out[-1] = f"{out[-1]} {part}".strip()
        else:
            out.append(part)
    return out


def _extract_prospect_identity_from_message(msg: str) -> tuple[str | None, str | None]:
    """Extract (person_name, company_name) from a rep utterance when explicitly stated."""
    cleaned = clean_transcript(msg or "")
    if not cleaned:
        return None, None

    company = _extract_company_from_message(cleaned)
    person = _extract_person_name_from_message(cleaned)

    if not company:
        m = _NEW_PROSPECT_RE.search(cleaned)
        if m:
            cand_comp = _sanitize_company_name(m.group(2).strip(" .,;"))
            if cand_comp and not _is_placeholder_company(cand_comp):
                company = cand_comp
            if not person:
                person = _sanitize_person_name(m.group(1).strip(" .,;"))
        else:
            m_low = _NEW_PROSPECT_LOWER_RE.search(cleaned)
            if m_low:
                cand_name = m_low.group(1).strip(" .,;")
                cand_comp = m_low.group(2).strip(" .,;")
                if cand_name.lower() not in _PERSON_STOPWORDS and len(cand_comp) >= 2:
                    san_comp = _sanitize_company_name(cand_comp)
                    if san_comp and not _is_placeholder_company(san_comp):
                        company = san_comp
                    if not person:
                        person = _sanitize_person_name(cand_name)
        if not company:
            m2 = _COMPANY_ONLY_RE.search(cleaned)
            if m2:
                san_comp = _sanitize_company_name(m2.group(1).strip(" .,;"))
                if san_comp and not _is_placeholder_company(san_comp):
                    company = san_comp

    if person and _is_placeholder_name(person):
        person = None
    if company and _is_placeholder_company(company):
        company = None
    return person, company


def _rename_placeholder_if_captured(
    conn: Any,
    cust: dict[str, Any] | None,
    deal: dict[str, Any] | None,
    clean_msg: str,
    slots: dict[str, Any] | None,
    prior_rep_msgs: list[str] | None = None,
    workspace_id: str | None = None,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None, bool]:
    """Rename a placeholder customer (and its placeholder deal title) once a real company or contact name is captured."""
    if cust is None:
        return cust, deal, False

    cur_name = str(cust.get("name") or "").strip()
    cur_company = str(cust.get("company") or "").strip()
    needs_company = _is_placeholder_company(cur_company)
    needs_name = _is_placeholder_name(cur_name)
    if not needs_company and not needs_name:
        return cust, deal, False

    captured_person, captured_company = _extract_prospect_identity_from_message(clean_msg)
    if not needs_company:
        captured_company = None

    if needs_name and not captured_person:
        dm_capture = str((slots or {}).get("decision_maker_name") or "").strip()
        if dm_capture and not _is_placeholder_name(dm_capture):
            captured_person = dm_capture
        elif captured_company and prior_rep_msgs:
            for prev_msg in prior_rep_msgs:
                p_prev = _extract_person_name_from_message(prev_msg)
                if p_prev and not _is_placeholder_name(p_prev):
                    captured_person = p_prev
                    break

    new_company = captured_company if (needs_company and captured_company) else cur_company
    new_name = cur_name
    if needs_name:
        if captured_person and not _is_placeholder_name(captured_person):
            new_name = captured_person
        elif needs_company and captured_company:
            new_name = f"{captured_company} Contact"

    if new_company == cur_company and new_name == cur_name:
        return cust, deal, False

    if workspace_id is not None:
        conn.execute(
            "UPDATE customers SET name = ?, company = ? WHERE id = ? AND workspace_id = ?",
            (new_name, new_company, int(cust["id"]), workspace_id),
        )
    else:
        conn.execute(
            "UPDATE customers SET name = ?, company = ? WHERE id = ?",
            (new_name, new_company, int(cust["id"])),
        )
    cust["name"] = new_name
    cust["company"] = new_company

    if deal is not None and needs_company and captured_company:
        old_title = str(deal.get("title") or "")
        if not old_title or _PLACEHOLDER_COMPANY_TEXT_RE.search(old_title):
            prof = profile_mod.get_profile(workspace_id)
            new_title = profile_mod.format_deal_title(captured_company, prof)
            if workspace_id is not None:
                conn.execute(
                    "UPDATE deals SET title = ? WHERE id = ? AND workspace_id = ?",
                    (new_title, int(deal["id"]), workspace_id),
                )
            else:
                conn.execute(
                    "UPDATE deals SET title = ? WHERE id = ?",
                    (new_title, int(deal["id"])),
                )
            deal["title"] = new_title

    return cust, deal, True


def _prospect_fallback_if_needed(
    conn: Any,
    session_id: str,
    session_rep: str,
    cust: dict[str, Any] | None,
    clean_msg: str,
    prior_rep_msgs: list[str],
    slots: dict[str, Any],
    n_rep_msgs: int,
    workspace_id: str | None = None,
) -> tuple[dict[str, Any] | None, bool]:
    """Create a placeholder CRM account only when real deal signal has been captured."""
    _ = (session_id, n_rep_msgs)
    if cust is not None:
        return cust, False
    dm_name = str(slots.get("decision_maker_name") or "").strip() or None
    has_signal = any(slots.get(k) not in (None, "", [], {}) for k in _HAS_SIGNAL_SLOTS)
    if not has_signal:
        return cust, False

    person: str | None = None
    for candidate_msg in [clean_msg, *reversed(prior_rep_msgs)]:
        person = _extract_person_name_from_message(candidate_msg)
        if person:
            break
    fallback_name = person or dm_name or "New prospect"
    created = _insert_prospect_account(
        conn,
        name=fallback_name,
        company="Unnamed account",
        rep=session_rep,
        note_snippet=clean_msg,
        slots=slots,
        workspace_id=workspace_id,
    )
    if dm_name and fallback_name == dm_name:
        created["name"] = dm_name
    return created, True


def _stream_preamble(
    session_id: str,
    message: str,
    workspace_id: str | None = None,
) -> tuple[str | None, dict[str, Any]]:
    """Shared guards for reply_stream(): cleanup, echo guard, session existence.

    Returns (clean_msg_or_None_when_no_stored_turn_should_happen, meta).
    """
    raw_msg = (message or "").strip()
    if not raw_msg:
        return None, {"reason": "empty"}
    clean_msg = clean_transcript(raw_msg)
    if not clean_msg:
        return None, {"reason": "filler_only"}
    with get_conn() as conn:
        if workspace_id is not None:
            sess = row_to_dict(
                conn.execute(
                    "SELECT * FROM coach_sessions WHERE id = ? AND workspace_id = ?",
                    (session_id, workspace_id),
                ).fetchone()
            )
        else:
            sess = row_to_dict(
                conn.execute("SELECT * FROM coach_sessions WHERE id = ?", (session_id,)).fetchone()
            )
        if not sess:
            raise LookupError(f"Coach session {session_id} not found")
        prev_coach: str | None = None
        prev_q: str | None = None
        for m in rows_to_dicts(
            conn.execute(
                "SELECT role, content, payload FROM coach_messages WHERE session_id = ? ORDER BY id ASC",
                (session_id,),
            ).fetchall()
        ):
            if m["role"] == "coach":
                if m.get("content"):
                    prev_coach = str(m["content"])
                if m.get("payload"):
                    try:
                        prev_meta = json.loads(m["payload"])
                        if prev_meta.get("next_question"):
                            prev_q = str(prev_meta["next_question"])
                    except Exception:
                        pass
    if _is_coach_echo(clean_msg, prev_coach, prev_q):
        return None, {"reason": "echo"}
    return clean_msg, {}


def _finalize_stream_turn(
    session_id: str,
    clean_msg: str,
    turn: CoachTurn,
    engine: str,
    workspace_id: str | None = None,
) -> dict[str, Any]:
    """Apply a validated LLM turn exactly like reply() does and return the updated session payload."""
    with get_conn() as conn:
        if workspace_id is not None:
            sess = row_to_dict(
                conn.execute(
                    "SELECT * FROM coach_sessions WHERE id = ? AND workspace_id = ?",
                    (session_id, workspace_id),
                ).fetchone()
            )
        else:
            sess = row_to_dict(
                conn.execute("SELECT * FROM coach_sessions WHERE id = ?", (session_id,)).fetchone()
            )
        if not sess:
            raise LookupError(f"Coach session {session_id} not found")

        eff_ws = workspace_id if workspace_id is not None else sess.get("workspace_id")
        customer_id = sess.get("customer_id")
        deal_id = sess.get("deal_id")
        slots = json.loads(sess.get("slots") or "{}")
        prev_prob = sess.get("last_probability")
        scheduled = json.loads(sess["scheduled"]) if sess.get("scheduled") else None
        asked_slots: dict[str, int] = json.loads(sess.get("asked_slots") or "{}")
        last_asked_slot: str | None = sess.get("last_asked_slot")
        synced_state: dict[str, Any] | None = (
            json.loads(sess["synced_state"]) if sess.get("synced_state") else None
        )
        existing_msgs = rows_to_dicts(
            conn.execute(
                "SELECT role, content, payload, created_at FROM coach_messages WHERE session_id = ? ORDER BY id ASC",
                (session_id,),
            ).fetchall()
        )

    prev_meta: dict[str, Any] = {}
    prev_coach_reply: str | None = None
    for m in reversed(existing_msgs):
        if m["role"] == "coach":
            if prev_coach_reply is None and m.get("content"):
                prev_coach_reply = str(m["content"])
            if not prev_meta and m.get("payload"):
                try:
                    prev_meta = json.loads(m["payload"])
                except Exception:
                    pass
            if prev_coach_reply is not None and prev_meta:
                break
    if not last_asked_slot and prev_meta.get("next_slot"):
        last_asked_slot = str(prev_meta["next_slot"])

    prior_rep_msgs = [
        str(m["content"]) for m in reversed(existing_msgs) if m.get("role") == "rep" and m.get("content")
    ]

    with get_conn() as conn:
        det_updates = llm._extract_coach_slot_updates(
            clean_msg, slots, last_asked_slot=last_asked_slot, workspace_id=eff_ws
        )
        provisional_slots = _normalize_slot_updates(slots, det_updates)

        cust, deal, recent_notes, enrichment = _load_customer_context(
            conn, customer_id, deal_id, workspace_id=eff_ws
        )
        if deal is not None and deal_id is None:
            deal_id = int(deal["id"])
        placeholder_renamed = False
        if customer_id is None:
            _cust_fb, _created_fb = _prospect_fallback_if_needed(
                conn,
                session_id,
                sess.get("rep") or "Priya",
                cust,
                clean_msg,
                prior_rep_msgs,
                provisional_slots,
                len([m for m in existing_msgs if m.get("role") == "rep"]) + 1,
                workspace_id=eff_ws,
            )
            if _cust_fb is not None:
                cust, deal, recent_notes, enrichment = _load_customer_context(
                    conn, int(_cust_fb["id"]), deal_id, workspace_id=eff_ws
                )
                if deal is not None:
                    deal_id = int(deal["id"])
                if provisional_slots.get("stage") is None:
                    provisional_slots["stage"] = deal.get("stage") if deal else "qualified"
        if cust is not None and (
            _is_placeholder_customer(cust) or _is_placeholder_name(cust.get("name"))
        ):
            cust, deal, renamed_now = _rename_placeholder_if_captured(
                conn,
                cust,
                deal,
                clean_msg,
                provisional_slots,
                prior_rep_msgs=prior_rep_msgs,
                workspace_id=eff_ws,
            )
            placeholder_renamed = placeholder_renamed or renamed_now

    best_windows = best_time(deal, cust)
    earlier_questions = _collect_asked_questions(existing_msgs)
    seen_norm_qs = {_normalize_question(q) for q in earlier_questions if _normalize_question(q)}

    final_slots = _normalize_slot_updates(provisional_slots, turn.slot_updates)
    # Rename a placeholder prospect when a real company or contact name is captured.
    if cust is not None and (
        _is_placeholder_customer(cust) or _is_placeholder_name(cust.get("name"))
    ):
        with get_conn() as conn:
            cust, deal, renamed_post = _rename_placeholder_if_captured(
                conn,
                cust,
                deal,
                clean_msg,
                final_slots,
                prior_rep_msgs=prior_rep_msgs,
                workspace_id=eff_ws,
            )
        placeholder_renamed = placeholder_renamed or renamed_post

    final_conv = _score_conversion(
        final_slots, cust, deal, prev_probability=prev_prob, workspace_id=eff_ws
    )
    final_proof = get_proof_points(
        final_slots.get("industry") or (cust.get("industry") if cust else None),
        exclude_customer_id=int(cust["id"]) if cust else None,
        workspace_id=eff_ws,
    )
    final_next_slot, final_suggested_q = _pick_next_question(
        final_slots, cust, deal, asked_slots=asked_slots, workspace_id=eff_ws
    )

    llm_next_q = (turn.next_question or "").strip() or None
    if not final_suggested_q:
        raw_next_q = None
    elif llm_next_q and _normalize_question(llm_next_q) not in seen_norm_qs:
        raw_next_q = llm_next_q
    elif _normalize_question(final_suggested_q) not in seen_norm_qs:
        raw_next_q = final_suggested_q
    else:
        raw_next_q = None

    if turn.reply and "?" in turn.reply:
        sentences = [sg.strip() for sg in re.split(r"(?<=[.!?])\s+", turn.reply.strip()) if sg.strip()]
        if sentences and sentences[-1].endswith("?") and _normalize_question(sentences[-1]) in seen_norm_qs:
            prefix_sents = sentences[:-1]
            if raw_next_q:
                turn.reply = (" ".join(prefix_sents) + " " + raw_next_q).strip()
            elif prefix_sents:
                turn.reply = " ".join(prefix_sents)

    reply_text, final_next_q, notes_obj = _clamp_turn_fields(turn, raw_next_q)
    reply_text = _post_check_coach_reply(reply_text, prev_coach_reply, clean_msg, ack_only=False)
    emitted_slot = final_next_slot if (final_next_q and final_next_slot) else None
    if emitted_slot:
        asked_slots[emitted_slot] = int(asked_slots.get(emitted_slot, 0) or 0) + 1
    new_last_asked_slot = emitted_slot
    conv_state = _compute_conversation_state(
        final_slots,
        cust,
        deal,
        continuing=False,
        asked_slots=asked_slots,
        workspace_id=eff_ws,
    )

    ts = now_iso()
    turn_meta = {
        "notes": notes_obj,
        "conversion": final_conv,
        "next_question": final_next_q,
        "next_slot": emitted_slot,
        "ack_only": False,
        "conversation_state": conv_state,
        "engine": engine,
    }
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO coach_messages (session_id, role, content, payload, created_at, workspace_id) VALUES (?, 'rep', ?, NULL, ?, ?)",
            (session_id, clean_msg, ts, eff_ws),
        )
        conn.execute(
            "INSERT INTO coach_messages (session_id, role, content, payload, created_at, workspace_id) VALUES (?, 'coach', ?, ?, ?, ?)",
            (session_id, reply_text, json.dumps(turn_meta), ts, eff_ws),
        )
        if eff_ws is not None:
            conn.execute(
                """
                UPDATE coach_sessions
                SET customer_id = ?, deal_id = ?, slots = ?, last_probability = ?,
                    asked_slots = ?, last_asked_slot = ?, updated_at = ?
                WHERE id = ? AND workspace_id = ?
                """,
                (
                    int(cust["id"]) if cust else None,
                    int(deal["id"]) if deal else None,
                    json.dumps(final_slots),
                    final_conv["probability"],
                    json.dumps(asked_slots),
                    new_last_asked_slot,
                    ts,
                    session_id,
                    eff_ws,
                ),
            )
        else:
            conn.execute(
                """
                UPDATE coach_sessions
                SET customer_id = ?, deal_id = ?, slots = ?, last_probability = ?,
                    asked_slots = ?, last_asked_slot = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    int(cust["id"]) if cust else None,
                    int(deal["id"]) if deal else None,
                    json.dumps(final_slots),
                    final_conv["probability"],
                    json.dumps(asked_slots),
                    new_last_asked_slot,
                    ts,
                    session_id,
                ),
            )

    all_msgs = existing_msgs + [
        {"role": "rep", "content": clean_msg, "created_at": ts},
        {"role": "coach", "content": reply_text, "created_at": ts},
    ]
    payload = _build_session_payload(
        session_id=session_id,
        rep=sess.get("rep") or "Priya",
        customer=cust,
        deal=deal,
        slots=final_slots,
        conversion=final_conv,
        next_question=final_next_q,
        best_windows=best_windows,
        proof=final_proof,
        notes_obj=notes_obj,
        messages=all_msgs,
        scheduled=scheduled,
        engine=engine,
        ack_only=False,
        conversation_state=conv_state,
        asked_slots=asked_slots,
        last_asked_slot=new_last_asked_slot,
        workspace_id=eff_ws,
    )
    prev_synced_slots = (synced_state or {}).get("slots")
    if cust is not None and (
        conv_state == "brief_complete"
        or final_slots != prev_synced_slots
        or placeholder_renamed
    ):
        sync_res = sync_to_crm(session_id, workspace_id=eff_ws)
        synced_sess = sync_res.get("session") or {}
        if synced_sess.get("customer"):
            payload["customer"] = synced_sess["customer"]
        if synced_sess.get("deal"):
            payload["deal"] = synced_sess["deal"]
        payload["synced"] = {
            "ok": True,
            "written": sync_res.get("written") or [],
            "deal_id": sync_res.get("deal_id"),
            "note_id": sync_res.get("note_id"),
            "activity_id": sync_res.get("activity_id"),
        }
    return payload


def _build_coach_turn_prompt(
    session_id: str,
    clean_msg: str,
    workspace_id: str | None = None,
) -> str:
    """Rebuild the exact prompt reply() would send for this message (state is unchanged since the last turn)."""
    with get_conn() as conn:
        if workspace_id is not None:
            sess = row_to_dict(
                conn.execute(
                    "SELECT * FROM coach_sessions WHERE id = ? AND workspace_id = ?",
                    (session_id, workspace_id),
                ).fetchone()
            )
        else:
            sess = row_to_dict(
                conn.execute("SELECT * FROM coach_sessions WHERE id = ?", (session_id,)).fetchone()
            )
        if not sess:
            raise LookupError(f"Coach session {session_id} not found")
        eff_ws = workspace_id if workspace_id is not None else sess.get("workspace_id")
        slots = json.loads(sess.get("slots") or "{}")
        prev_prob = sess.get("last_probability")
        asked_slots: dict[str, int] = json.loads(sess.get("asked_slots") or "{}")
        last_asked_slot: str | None = sess.get("last_asked_slot")
        existing_msgs = rows_to_dicts(
            conn.execute(
                "SELECT role, content, payload, created_at FROM coach_messages WHERE session_id = ? ORDER BY id ASC",
                (session_id,),
            ).fetchall()
        )
        prev_meta: dict[str, Any] = {}
        for m in reversed(existing_msgs):
            if m["role"] == "coach" and m.get("payload"):
                try:
                    prev_meta = json.loads(m["payload"])
                    break
                except Exception:
                    pass
        if not last_asked_slot and prev_meta.get("next_slot"):
            last_asked_slot = str(prev_meta["next_slot"])
        det_updates = llm._extract_coach_slot_updates(
            clean_msg, slots, last_asked_slot=last_asked_slot, workspace_id=eff_ws
        )
        provisional_slots = _normalize_slot_updates(slots, det_updates)
        cust, deal, recent_notes, enrichment = _load_customer_context(
            conn, sess.get("customer_id"), sess.get("deal_id"), workspace_id=eff_ws
        )
        if cust is None:
            # Match/create the account now so the prompt carries the customer card and to avoid
            # a second classification pass in _finalize_stream_turn.
            matched = _try_match_customer_from_message(conn, clean_msg, workspace_id=eff_ws)
            if matched is None:
                comp = _extract_company_from_message(clean_msg)
                if comp:
                    matched = _fuzzy_match_customer_by_company(conn, comp, workspace_id=eff_ws)
                    if matched is None:
                        person_name = _extract_person_name_from_message(clean_msg)
                        matched = _insert_prospect_account(
                            conn,
                            name=person_name or f"{comp} Contact",
                            company=comp,
                            rep=sess.get("rep") or "Priya",
                            note_snippet=clean_msg,
                            slots=provisional_slots,
                            workspace_id=eff_ws,
                        )
            if matched is None:
                matched = _try_create_prospect_from_message(
                    conn,
                    clean_msg,
                    sess.get("rep") or "Priya",
                    slots=provisional_slots,
                    prior_rep_messages=[
                        str(m["content"])
                        for m in reversed(existing_msgs)
                        if m.get("role") == "rep" and m.get("content")
                    ],
                    workspace_id=eff_ws,
                )
            if matched is not None:
                if eff_ws is not None:
                    conn.execute(
                        "UPDATE coach_sessions SET customer_id = ? WHERE id = ? AND workspace_id = ?",
                        (int(matched["id"]), session_id, eff_ws),
                    )
                else:
                    conn.execute(
                        "UPDATE coach_sessions SET customer_id = ? WHERE id = ?",
                        (int(matched["id"]), session_id),
                    )
                cust, deal, recent_notes, enrichment = _load_customer_context(
                    conn, int(matched["id"]), deal.get("id") if deal else None, workspace_id=eff_ws
                )
                if deal is not None and not sess.get("deal_id"):
                    if eff_ws is not None:
                        conn.execute(
                            "UPDATE coach_sessions SET deal_id = ? WHERE id = ? AND workspace_id = ?",
                            (int(deal["id"]), session_id, eff_ws),
                        )
                    else:
                        conn.execute(
                            "UPDATE coach_sessions SET deal_id = ? WHERE id = ?",
                            (int(deal["id"]), session_id),
                        )
        elif _is_placeholder_customer(cust) or _is_placeholder_name(cust.get("name")):
            cust, deal, _ = _rename_placeholder_if_captured(
                conn,
                cust,
                deal,
                clean_msg,
                provisional_slots,
                prior_rep_msgs=[
                    str(m["content"])
                    for m in reversed(existing_msgs)
                    if m.get("role") == "rep" and m.get("content")
                ],
                workspace_id=eff_ws,
            )

    provisional_conv = _score_conversion(
        provisional_slots, cust, deal, prev_probability=prev_prob, workspace_id=eff_ws
    )
    best_windows = best_time(deal, cust)
    proof = get_proof_points(
        provisional_slots.get("industry") or (cust.get("industry") if cust else None),
        exclude_customer_id=int(cust["id"]) if cust else None,
        workspace_id=eff_ws,
    )
    earlier_questions = _collect_asked_questions(existing_msgs)
    provisional_next_slot, suggested_q = _pick_next_question(
        provisional_slots, cust, deal, asked_slots=asked_slots, workspace_id=eff_ws
    )
    return _build_coach_prompt(
        customer=cust,
        deal=deal,
        slots=provisional_slots,
        conversion=provisional_conv,
        best_windows=best_windows,
        proof=proof,
        recent_notes=recent_notes,
        enrichment=enrichment,
        recent_messages=existing_msgs,
        rep_message=clean_msg,
        suggested_next_question=suggested_q,
        rep_is_continuing=False,
        next_slot=provisional_next_slot,
        asked_questions=earlier_questions,
        last_asked_slot=last_asked_slot,
        workspace_id=eff_ws,
    )


def reply_stream(
    session_id: str,
    message: str,
    workspace_id: str | None = None,
) -> Iterator[dict[str, Any]]:
    """Stream a coach turn: yields {"type": "sentence", "text": ...} then {"type": "session", "session": payload}.

    Same state, persistence and auto-sync as reply(); only the LLM call is streamed so the client can
    start speaking the first sentence early. Falls back to reply() for ack-only turns and without an LLM key.
    """
    clean_msg, meta = _stream_preamble(session_id, message, workspace_id=workspace_id)
    if clean_msg is None:
        session_payload = get_session(session_id, workspace_id=workspace_id)
        session_payload["ack_only"] = True
        session_payload["conversation_state"] = "listening_for_rep"
        yield {"type": "session", "session": session_payload}
        return

    if _is_continuing(clean_msg) or not get_fallback_api_key():
        payload = reply(session_id, message, workspace_id=workspace_id)
        if not payload.get("ack_only"):
            msgs = payload.get("messages") or []
            last_coach = next((m.get("content", "") for m in reversed(msgs) if m.get("role") == "coach"), "")
            for sent in _split_reply_for_stream(last_coach):
                yield {"type": "sentence", "text": sent}
        yield {"type": "session", "session": payload}
        return

    streamer = getattr(llm, "stream_coach_turn", None)
    if not callable(streamer):
        payload = reply(session_id, message, workspace_id=workspace_id)
        msgs = payload.get("messages") or []
        last_coach = next((m.get("content", "") for m in reversed(msgs) if m.get("role") == "coach"), "")
        for sent in _split_reply_for_stream(last_coach):
            yield {"type": "sentence", "text": sent}
        yield {"type": "session", "session": payload}
        return

    prompt = _build_coach_turn_prompt(session_id, clean_msg, workspace_id=workspace_id)
    emitted: list[str] = []
    turn_raw: dict[str, Any] | None = None
    engine_name = llm._fallback_engine_name()
    try:
        with profile_mod.workspace_scope(workspace_id):
            stream_it = iter(streamer(prompt))
        while True:
            with profile_mod.workspace_scope(workspace_id):
                try:
                    ev = next(stream_it)
                except StopIteration:
                    break
            etype = ev.get("type")
            if etype == "sentence":
                txt = str(ev.get("text") or "").strip()
                if txt:
                    emitted.append(txt)
                    yield {"type": "sentence", "text": txt}
            elif etype == "turn":
                turn_raw = ev.get("turn")
                engine_name = ev.get("engine") or engine_name
    except Exception as exc:  # stream failed before completing -> non-streaming fallback
        logger.warning("stream_coach_turn failed (%s); falling back to /reply path", exc.__class__.__name__)
        payload = reply(session_id, message, workspace_id=workspace_id)
        if not payload.get("ack_only"):
            msgs = payload.get("messages") or []
            last_coach = next((m.get("content", "") for m in reversed(msgs) if m.get("role") == "coach"), "")
            already = " ".join(emitted).strip()
            full = _split_reply_for_stream(last_coach)
            for sent in full:
                if not already or sent not in already:
                    yield {"type": "sentence", "text": sent}
        yield {"type": "session", "session": payload}
        return

    if turn_raw is None:
        payload = reply(session_id, message, workspace_id=workspace_id)
        yield {"type": "session", "session": payload}
        return

    try:
        turn = CoachTurn.model_validate(turn_raw)
        payload = _finalize_stream_turn(
            session_id, clean_msg, turn, engine_name, workspace_id=workspace_id
        )
    except Exception as exc:
        logger.warning("stream finalize failed (%s); falling back to reply()", exc.__class__.__name__)
        payload = reply(session_id, message, workspace_id=workspace_id)

    yield {"type": "session", "session": payload}


def get_session(
    session_id: str,
    workspace_id: str | None = None,
) -> dict[str, Any]:
    """Load persisted coach session state by ID."""
    with get_conn() as conn:
        if workspace_id is not None:
            sess = row_to_dict(
                conn.execute(
                    "SELECT * FROM coach_sessions WHERE id = ? AND workspace_id = ?",
                    (session_id, workspace_id),
                ).fetchone()
            )
        else:
            sess = row_to_dict(
                conn.execute("SELECT * FROM coach_sessions WHERE id = ?", (session_id,)).fetchone()
            )
        if not sess:
            raise LookupError(f"Coach session {session_id} not found")

        eff_ws = workspace_id if workspace_id is not None else sess.get("workspace_id")
        cust, deal, _, _ = _load_customer_context(
            conn, sess.get("customer_id"), sess.get("deal_id"), workspace_id=eff_ws
        )
        msgs = rows_to_dicts(
            conn.execute(
                "SELECT role, content, payload, created_at FROM coach_messages WHERE session_id = ? ORDER BY id ASC",
                (session_id,),
            ).fetchall()
        )

    slots = json.loads(sess.get("slots") or "{}")
    scheduled = json.loads(sess["scheduled"]) if sess.get("scheduled") else None
    asked_slots: dict[str, int] = json.loads(sess.get("asked_slots") or "{}")
    last_asked_slot: str | None = sess.get("last_asked_slot")

    last_meta: dict[str, Any] = {}
    for m in reversed(msgs):
        if m["role"] == "coach" and m.get("payload"):
            try:
                last_meta = json.loads(m["payload"])
                break
            except Exception:
                pass

    conversion = last_meta.get("conversion") or _score_conversion(
        slots, cust, deal, prev_probability=None, workspace_id=eff_ws
    )
    best_windows = best_time(deal, cust)
    proof = get_proof_points(
        slots.get("industry") or (cust.get("industry") if cust else None),
        exclude_customer_id=int(cust["id"]) if cust else None,
        workspace_id=eff_ws,
    )
    _, det_q = _pick_next_question(
        slots, cust, deal, asked_slots=asked_slots, workspace_id=eff_ws
    )
    next_q = last_meta.get("next_question") if "next_question" in last_meta else det_q
    notes_obj = last_meta.get("notes") or {
        "talking_points": [],
        "private_notes": "",
        "opening_line": None,
    }
    engine = last_meta.get("engine") or "fallback"
    ack_only = bool(last_meta.get("ack_only", False))
    conv_state = last_meta.get("conversation_state") or _compute_conversation_state(
        slots, cust, deal, continuing=ack_only, asked_slots=asked_slots, workspace_id=eff_ws
    )

    return _build_session_payload(
        session_id=session_id,
        rep=sess.get("rep") or "Priya",
        customer=cust,
        deal=deal,
        slots=slots,
        conversion=conversion,
        next_question=next_q,
        best_windows=best_windows,
        proof=proof,
        notes_obj=notes_obj,
        messages=msgs,
        scheduled=scheduled,
        engine=engine,
        ack_only=ack_only,
        conversation_state=conv_state,
        asked_slots=asked_slots,
        last_asked_slot=last_asked_slot,
        workspace_id=eff_ws,
    )


def list_sessions(
    limit: int = 20,
    workspace_id: str | None = None,
) -> list[dict[str, Any]]:
    """Return recent coach sessions with customer name/company and last message snippet."""
    cap = max(1, min(int(limit), 50))
    with get_conn() as conn:
        if workspace_id is not None:
            rows = rows_to_dicts(
                conn.execute(
                    """
                    SELECT
                        s.id,
                        s.customer_id,
                        s.deal_id,
                        s.rep,
                        s.updated_at,
                        c.name AS customer_name,
                        c.company AS company
                    FROM coach_sessions s
                    LEFT JOIN customers c ON c.id = s.customer_id AND c.workspace_id = s.workspace_id
                    WHERE s.workspace_id = ?
                    ORDER BY s.updated_at DESC
                    LIMIT ?
                    """,
                    (workspace_id, cap),
                ).fetchall()
            )
        else:
            rows = rows_to_dicts(
                conn.execute(
                    """
                    SELECT
                        s.id,
                        s.customer_id,
                        s.deal_id,
                        s.rep,
                        s.updated_at,
                        c.name AS customer_name,
                        c.company AS company
                    FROM coach_sessions s
                    LEFT JOIN customers c ON c.id = s.customer_id
                    ORDER BY s.updated_at DESC
                    LIMIT ?
                    """,
                    (cap,),
                ).fetchall()
            )
        out: list[dict[str, Any]] = []
        for r in rows:
            last_msg = conn.execute(
                "SELECT content FROM coach_messages WHERE session_id = ? ORDER BY id DESC LIMIT 1",
                (r["id"],),
            ).fetchone()
            snippet = (last_msg["content"] if last_msg else "")[:120]
            out.append(
                {
                    "id": r["id"],
                    "session_id": r["id"],
                    "customer_id": r.get("customer_id"),
                    "customer_name": r.get("customer_name") or "Blank session",
                    "company": r.get("company") or "",
                    "rep": r.get("rep") or "Priya",
                    "updated_at": r.get("updated_at"),
                    "last_message": snippet,
                }
            )
        return out


def schedule(
    session_id: str,
    start_iso: str,
    title: str | None = None,
    attendees: str | None = None,
    workspace_id: str | None = None,
) -> dict[str, Any]:
    """Create a meeting event (and follow-up activity) linked to the coach session's deal/customer."""
    start_clean = (start_iso or "").strip()
    if not start_clean:
        raise ValueError("Meeting start time is required.")

    title_clean = (title or "").strip() or "Follow-up call"
    end_iso = crm._add_30_minutes(start_clean)
    ts = now_iso()

    with get_conn() as conn:
        if workspace_id is not None:
            sess = row_to_dict(
                conn.execute(
                    "SELECT * FROM coach_sessions WHERE id = ? AND workspace_id = ?",
                    (session_id, workspace_id),
                ).fetchone()
            )
        else:
            sess = row_to_dict(
                conn.execute("SELECT * FROM coach_sessions WHERE id = ?", (session_id,)).fetchone()
            )
        if not sess:
            raise LookupError(f"Coach session {session_id} not found")

        eff_ws = workspace_id if workspace_id is not None else sess.get("workspace_id")
        cust_name = "Customer"
        if sess.get("customer_id"):
            if eff_ws is not None:
                c_row = conn.execute(
                    "SELECT name FROM customers WHERE id = ? AND workspace_id = ?",
                    (sess["customer_id"], eff_ws),
                ).fetchone()
            else:
                c_row = conn.execute(
                    "SELECT name FROM customers WHERE id = ?", (sess["customer_id"],)
                ).fetchone()
            if c_row and c_row["name"]:
                cust_name = _display_customer_name({"name": c_row["name"]}, default="Customer")

        att_clean = (attendees or "").strip() or cust_name
        deal_id = sess.get("deal_id")
        customer_id = sess.get("customer_id")

        cur = conn.execute(
            """
            INSERT INTO events (deal_id, title, start_at, end_at, attendees, created_at, workspace_id)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (deal_id, title_clean, start_clean, end_iso, att_clean, ts, eff_ws),
        )
        event_id = int(cur.lastrowid)

        conn.execute(
            """
            INSERT INTO activities (deal_id, customer_id, title, due_date, status, created_at, workspace_id)
            VALUES (?, ?, ?, ?, 'open', ?, ?)
            """,
            (deal_id, customer_id, title_clean, start_clean[:10], ts, eff_ws),
        )

        scheduled_obj = {
            "id": event_id,
            "start": start_clean,
            "end_at": end_iso,
            "title": title_clean,
            "attendees": att_clean,
        }
        if eff_ws is not None:
            conn.execute(
                "UPDATE coach_sessions SET scheduled = ?, updated_at = ? WHERE id = ? AND workspace_id = ?",
                (json.dumps(scheduled_obj), ts, session_id, eff_ws),
            )
        else:
            conn.execute(
                "UPDATE coach_sessions SET scheduled = ?, updated_at = ? WHERE id = ?",
                (json.dumps(scheduled_obj), ts, session_id),
            )

    event_payload = {
        "id": event_id,
        "deal_id": deal_id,
        "title": title_clean,
        "start": start_clean,
        "start_at": start_clean,
        "end_at": end_iso,
        "attendees": att_clean,
        "created_at": ts,
    }
    session_payload = get_session(session_id, workspace_id=eff_ws)
    return {"event": event_payload, "session": session_payload}


def save_note(
    session_id: str,
    workspace_id: str | None = None,
) -> dict[str, Any]:
    """Save the session's private sales notes as a real CRM note without creating a plan."""
    session_payload = get_session(session_id, workspace_id=workspace_id)
    private_notes = ((session_payload.get("notes") or {}).get("private_notes") or "").strip()
    if not private_notes:
        cust = session_payload.get("customer") or {}
        comp = _display_company_name(cust, default="the account")
        private_notes = f"Private sales coach summary for {comp}."

    ts = now_iso()
    with get_conn() as conn:
        if workspace_id is not None:
            sess = row_to_dict(
                conn.execute(
                    "SELECT * FROM coach_sessions WHERE id = ? AND workspace_id = ?",
                    (session_id, workspace_id),
                ).fetchone()
            )
        else:
            sess = row_to_dict(
                conn.execute("SELECT * FROM coach_sessions WHERE id = ?", (session_id,)).fetchone()
            )
        if not sess:
            raise LookupError(f"Coach session {session_id} not found")

        eff_ws = workspace_id if workspace_id is not None else sess.get("workspace_id")
        cur = conn.execute(
            """
            INSERT INTO notes (customer_id, deal_id, rep, body, transcript, created_at, workspace_id)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                sess.get("customer_id"),
                sess.get("deal_id"),
                sess.get("rep") or "Priya",
                private_notes,
                "[Sales Coach private note]",
                ts,
                eff_ws,
            ),
        )
        note_id = int(cur.lastrowid)
        if eff_ws is not None:
            conn.execute(
                "UPDATE coach_sessions SET updated_at = ? WHERE id = ? AND workspace_id = ?",
                (ts, session_id, eff_ws),
            )
        else:
            conn.execute("UPDATE coach_sessions SET updated_at = ? WHERE id = ?", (ts, session_id))

    refreshed = get_session(session_id, workspace_id=eff_ws)
    return {"note_id": note_id, "session": refreshed}


_SYNC_INTENT_RE = re.compile(
    r"\b(?:sync|log|save|push|update|write)\s+(?:this|it|all|the\s+deal|everything|notes?)?\s*(?:to|into|in)?\s*(?:the\s+)?crm\b"
    r"|\b(?:yes[, ]+)?(?:please\s+)?(?:log\s+this|log\s+it|save\s+this\s+deal|update\s+the\s+deal)\b",
    re.IGNORECASE,
)


def sync_to_crm(
    session_id: str,
    workspace_id: str | None = None,
) -> dict[str, Any]:
    """Commit everything learned in a conversational AI session into customers, deals, notes, activities, and predictions."""
    session_payload = get_session(session_id, workspace_id=workspace_id)
    slots = session_payload.get("slots") or {}
    notes_obj = session_payload.get("notes") or {}
    msgs = session_payload.get("messages") or []
    rep_utterances = [
        cleaned
        for m in msgs
        if m.get("role") == "rep" and m.get("content")
        for cleaned in (clean_transcript(str(m["content"])),)
        if cleaned
    ]
    transcript_text = " | ".join(rep_utterances) if rep_utterances else "[AI Agent conversation]"

    ts = now_iso()
    written: list[str] = []

    with get_conn() as conn:
        if workspace_id is not None:
            sess = row_to_dict(
                conn.execute(
                    "SELECT * FROM coach_sessions WHERE id = ? AND workspace_id = ?",
                    (session_id, workspace_id),
                ).fetchone()
            )
        else:
            sess = row_to_dict(
                conn.execute("SELECT * FROM coach_sessions WHERE id = ?", (session_id,)).fetchone()
            )
        if not sess:
            raise LookupError(f"Coach session {session_id} not found")

        eff_ws = workspace_id if workspace_id is not None else sess.get("workspace_id")
        customer_id = sess.get("customer_id")
        deal_id = sess.get("deal_id")
        rep_name = sess.get("rep") or "Priya"
        prev_synced: dict[str, Any] = (
            json.loads(sess["synced_state"]) if sess.get("synced_state") else {}
        )

        if customer_id is None:
            raise ValueError("Mention a client or company first so I know which CRM account to update.")

        if eff_ws is not None:
            cust = row_to_dict(
                conn.execute(
                    "SELECT * FROM customers WHERE id = ? AND workspace_id = ?",
                    (int(customer_id), eff_ws),
                ).fetchone()
            )
        else:
            cust = row_to_dict(
                conn.execute("SELECT * FROM customers WHERE id = ?", (int(customer_id),)).fetchone()
            )
        if not cust:
            raise LookupError(f"Customer {customer_id} not found")

        # 1. Update customers row (title <- role, industry <- industry, employees <- employees)
        cust_title = cust.get("title")
        slot_role = str(slots.get("role") or "").strip() or None
        if slot_role and (
            not cust_title
            or cust_title in ("Decision Maker", "Contact", "Founder / Manager", "Prospect")
            or cust.get("source") == "voice_agent"
            or slot_role != cust_title
        ):
            new_cust_title = slot_role
        else:
            new_cust_title = cust_title

        cust_industry = cust.get("industry")
        slot_ind_norm = _normalize_db_industry(slots.get("industry"))
        if slot_ind_norm and (
            not cust_industry
            or (cust.get("source") == "voice_agent" and cust_industry == "trading")
            or slot_ind_norm != cust_industry
        ):
            new_cust_industry = slot_ind_norm
        else:
            new_cust_industry = cust_industry

        cust_employees = cust.get("employees")
        slot_emp = int(slots["employees"]) if slots.get("employees") else None
        if slot_emp and slot_emp > 0 and (
            not cust_employees
            or cust.get("source") == "voice_agent"
            or slot_emp != int(cust_employees)
        ):
            new_cust_employees: int | None = slot_emp
        else:
            new_cust_employees = cust_employees

        if (
            new_cust_title != cust_title
            or new_cust_industry != cust_industry
            or new_cust_employees != cust_employees
        ):
            if eff_ws is not None:
                conn.execute(
                    """
                    UPDATE customers
                    SET title = ?, industry = ?, employees = ?
                    WHERE id = ? AND workspace_id = ?
                    """,
                    (new_cust_title, new_cust_industry, new_cust_employees, int(customer_id), eff_ws),
                )
            else:
                conn.execute(
                    """
                    UPDATE customers
                    SET title = ?, industry = ?, employees = ?
                    WHERE id = ?
                    """,
                    (new_cust_title, new_cust_industry, new_cust_employees, int(customer_id)),
                )
            cust["title"] = new_cust_title
            cust["industry"] = new_cust_industry
            cust["employees"] = new_cust_employees
            written.append(f"Updated customer ({cust.get('company') or cust.get('name')})")

        deal = None
        if deal_id is not None:
            if eff_ws is not None:
                deal = row_to_dict(
                    conn.execute(
                        "SELECT * FROM deals WHERE id = ? AND workspace_id = ?",
                        (int(deal_id), eff_ws),
                    ).fetchone()
                )
            else:
                deal = row_to_dict(conn.execute("SELECT * FROM deals WHERE id = ?", (int(deal_id),)).fetchone())
        if deal is None:
            if eff_ws is not None:
                deal = row_to_dict(
                    conn.execute(
                        "SELECT * FROM deals WHERE customer_id = ? AND workspace_id = ? AND won IS NULL ORDER BY id DESC LIMIT 1",
                        (int(customer_id), eff_ws),
                    ).fetchone()
                )
            else:
                deal = row_to_dict(
                    conn.execute(
                        "SELECT * FROM deals WHERE customer_id = ? AND won IS NULL ORDER BY id DESC LIMIT 1",
                        (int(customer_id),),
                    ).fetchone()
                )

        # 2. Build full structured CRM note summary from all captured details + private notes
        summary_parts: list[str] = []
        if slots.get("stage"):
            summary_parts.append(f"Stage: {slots['stage']}")

        dm_name = clean_transcript((slots.get("decision_maker_name") or "").strip()) or ""
        if not dm_name:
            c_name = clean_transcript((cust.get("name") or "").strip())
            if c_name and not _is_placeholder_name(c_name):
                dm_name = c_name
        dm_role = clean_transcript(slot_role or (cust.get("title") or "").strip())
        if dm_role == "Decision Maker":
            dm_role = ""
        if slots.get("decision_maker") is True:
            if dm_name and dm_role:
                summary_parts.append(f"Decision maker: {dm_name} ({dm_role})")
            elif dm_name or dm_role:
                summary_parts.append(f"Decision maker: {dm_name or dm_role}")
            else:
                summary_parts.append("Decision maker: confirmed")
        elif slots.get("decision_maker") is False:
            summary_parts.append("Decision maker: not confirmed")
        elif dm_role:
            summary_parts.append(f"Role: {dm_role}")

        if slots.get("industry"):
            ind_clean = clean_transcript(str(slots["industry"])) or str(slots["industry"]).strip()
            summary_parts.append(f"Industry: {ind_clean}")

        emp_for_note = slot_emp or cust.get("employees")
        if emp_for_note:
            summary_parts.append(f"Employees: {int(emp_for_note)}")

        budget_clean = clean_transcript(str(slots["budget"])) if slots.get("budget") else ""
        if slots.get("amount") and budget_clean and budget_clean != str(slots["amount"]):
            summary_parts.append(f"Budget: INR {int(slots['amount']):,} ({budget_clean})")
        elif slots.get("amount"):
            summary_parts.append(f"Budget: INR {int(slots['amount']):,}")
        elif budget_clean:
            summary_parts.append(f"Budget: {budget_clean}")

        if slots.get("timeline"):
            tl_clean = clean_transcript(str(slots["timeline"]))
            if tl_clean:
                summary_parts.append(f"Timeline: {tl_clean}")
        if slots.get("competitor") and str(slots["competitor"]).lower() != "none":
            comp_clean = clean_transcript(str(slots["competitor"]))
            if comp_clean:
                summary_parts.append(f"Competitor: {comp_clean}")
        elif slots.get("competitor") and str(slots["competitor"]).lower() == "none":
            summary_parts.append("Competitor: none")
        if slots.get("pain"):
            pain_clean = clean_transcript(str(slots["pain"]))
            if pain_clean:
                summary_parts.append(f"Pain: {pain_clean}")
        next_step_clean = clean_transcript(str(slots["next_step"])) if slots.get("next_step") else ""
        if next_step_clean:
            summary_parts.append(f"Next step: {next_step_clean}")

        private_summary = _scrub_placeholder_text(
            clean_transcript((notes_obj.get("private_notes") or "").strip())
        )
        raw_acct_label = (
            _display_company_name(cust, default="")
            or _display_customer_name(cust, default="the account")
        )
        acct_label = clean_transcript(raw_acct_label) or raw_acct_label
        if summary_parts and private_summary:
            note_body = (
                f"AI Conversation Sync ({acct_label}): "
                + " · ".join(summary_parts)
                + f". Private notes: {private_summary}"
            )
        elif summary_parts:
            note_body = (
                f"AI Conversation Sync ({acct_label}): "
                + " · ".join(summary_parts)
                + "."
            )
        elif private_summary:
            note_body = private_summary
        else:
            note_body = f"Conversation synced with {dm_name or cust.get('name')} ({acct_label})."

        # 3. Upsert deal (only store total `amount` when set — never store a per-employee rate as deal amount)
        already_synced_deal = bool(prev_synced.get("deal_id"))
        if deal is not None:
            deal_id = int(deal["id"])
            new_stage = slots.get("stage") if slots.get("stage") in STAGES else deal.get("stage")
            new_amount = int(slots["amount"]) if slots.get("amount") else int(deal.get("amount") or 0)
            new_comp = (
                slots["competitor"]
                if slots.get("competitor") and str(slots["competitor"]).lower() != "none"
                else deal.get("competitor")
            )
            if slots.get("decision_maker") is True:
                new_dm = 1
            elif slots.get("decision_maker") is False:
                new_dm = 0
            else:
                new_dm = 1 if deal.get("decision_maker") else 0
            new_next = next_step_clean or deal.get("next_step")
            base_touches = int(deal.get("touches") or 1)
            new_touches = base_touches if already_synced_deal else (base_touches + 1)
            won_val = 1 if new_stage == "won" else (0 if new_stage == "lost" else deal.get("won"))
            closed_at = ts if won_val is not None and not deal.get("closed_at") else deal.get("closed_at")

            if eff_ws is not None:
                conn.execute(
                    """
                    UPDATE deals
                    SET stage = ?, amount = ?, competitor = ?, decision_maker = ?,
                        next_step = ?, touches = ?, last_note = ?, won = ?, closed_at = ?
                    WHERE id = ? AND workspace_id = ?
                    """,
                    (
                        new_stage,
                        new_amount,
                        new_comp,
                        new_dm,
                        new_next,
                        new_touches,
                        note_body,
                        won_val,
                        closed_at,
                        deal_id,
                        eff_ws,
                    ),
                )
            else:
                conn.execute(
                    """
                    UPDATE deals
                    SET stage = ?, amount = ?, competitor = ?, decision_maker = ?,
                        next_step = ?, touches = ?, last_note = ?, won = ?, closed_at = ?
                    WHERE id = ?
                    """,
                    (
                        new_stage,
                        new_amount,
                        new_comp,
                        new_dm,
                        new_next,
                        new_touches,
                        note_body,
                        won_val,
                        closed_at,
                        deal_id,
                    ),
                )
            written.append(f"Updated deal ({new_stage}, INR {new_amount:,})")
        else:
            new_stage = slots.get("stage") if slots.get("stage") in STAGES else "qualified"
            new_amount = int(slots["amount"]) if slots.get("amount") else 0
            new_dm = 1 if slots.get("decision_maker") is True else 0
            new_comp = (
                slots.get("competitor")
                if (slots.get("competitor") and str(slots.get("competitor")).lower() != "none")
                else None
            )
            prof = profile_mod.get_profile(eff_ws)
            deal_title = profile_mod.format_deal_title(
                cust.get("company") or cust.get("name") or "Account",
                prof,
            )
            deal_currency = prof.get("currency") or "INR"
            cur_d = conn.execute(
                """
                INSERT INTO deals (
                    customer_id, title, stage, amount, currency,
                    competitor, source, touches, reply_latency_hours,
                    decision_maker, won, closed_at, created_at,
                    next_step, last_note, workspace_id
                ) VALUES (?, ?, ?, ?, ?, ?, 'voice_agent', 1, 8.0, ?, NULL, NULL, ?, ?, ?, ?)
                """,
                (
                    int(customer_id),
                    deal_title,
                    new_stage,
                    new_amount,
                    deal_currency,
                    new_comp,
                    new_dm,
                    ts,
                    next_step_clean or None,
                    note_body,
                    eff_ws,
                ),
            )
            deal_id = int(cur_d.lastrowid)
            if eff_ws is not None:
                conn.execute(
                    "UPDATE coach_sessions SET deal_id = ? WHERE id = ? AND workspace_id = ?",
                    (deal_id, session_id, eff_ws),
                )
            else:
                conn.execute("UPDATE coach_sessions SET deal_id = ? WHERE id = ?", (deal_id, session_id))
            written.append(f"Created deal ({new_stage}, INR {new_amount:,})")

        # 4. Idempotent note upsert: update stored note_id when re-syncing instead of inserting duplicates
        prev_note_id = prev_synced.get("note_id")
        existing_note = None
        if prev_note_id is not None:
            if eff_ws is not None:
                existing_note = conn.execute(
                    "SELECT id FROM notes WHERE id = ? AND workspace_id = ?",
                    (int(prev_note_id), eff_ws),
                ).fetchone()
            else:
                existing_note = conn.execute(
                    "SELECT id FROM notes WHERE id = ?",
                    (int(prev_note_id),),
                ).fetchone()

        if existing_note is not None:
            note_id = int(existing_note["id"])
            if eff_ws is not None:
                conn.execute(
                    """
                    UPDATE notes
                    SET customer_id = ?, deal_id = ?, rep = ?, body = ?, transcript = ?
                    WHERE id = ? AND workspace_id = ?
                    """,
                    (int(customer_id), deal_id, rep_name, note_body, transcript_text, note_id, eff_ws),
                )
            else:
                conn.execute(
                    """
                    UPDATE notes
                    SET customer_id = ?, deal_id = ?, rep = ?, body = ?, transcript = ?
                    WHERE id = ?
                    """,
                    (int(customer_id), deal_id, rep_name, note_body, transcript_text, note_id),
                )
            written.append("Updated conversation note")
        else:
            cur_n = conn.execute(
                """
                INSERT INTO notes (customer_id, deal_id, rep, body, transcript, created_at, workspace_id)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (int(customer_id), deal_id, rep_name, note_body, transcript_text, ts, eff_ws),
            )
            note_id = int(cur_n.lastrowid)
            written.append("Saved conversation note")

        # 5. Idempotent open activity for next_step
        activity_id: int | None = None
        next_step = next_step_clean
        if next_step:
            if eff_ws is not None:
                existing_act = conn.execute(
                    "SELECT id FROM activities WHERE deal_id = ? AND title = ? AND status = 'open' AND workspace_id = ? LIMIT 1",
                    (deal_id, next_step, eff_ws),
                ).fetchone()
            else:
                existing_act = conn.execute(
                    "SELECT id FROM activities WHERE deal_id = ? AND title = ? AND status = 'open' LIMIT 1",
                    (deal_id, next_step),
                ).fetchone()
            if existing_act:
                activity_id = int(existing_act["id"])
            else:
                prev_act_id = prev_synced.get("activity_id")
                if prev_act_id is not None:
                    if eff_ws is not None:
                        prev_open_act = conn.execute(
                            "SELECT id FROM activities WHERE id = ? AND status = 'open' AND workspace_id = ?",
                            (int(prev_act_id), eff_ws),
                        ).fetchone()
                    else:
                        prev_open_act = conn.execute(
                            "SELECT id FROM activities WHERE id = ? AND status = 'open'",
                            (int(prev_act_id),),
                        ).fetchone()
                else:
                    prev_open_act = None
                if prev_open_act:
                    activity_id = int(prev_open_act["id"])
                    if eff_ws is not None:
                        conn.execute(
                            "UPDATE activities SET deal_id = ?, customer_id = ?, title = ? WHERE id = ? AND workspace_id = ?",
                            (deal_id, int(customer_id), next_step, activity_id, eff_ws),
                        )
                    else:
                        conn.execute(
                            "UPDATE activities SET deal_id = ?, customer_id = ?, title = ? WHERE id = ?",
                            (deal_id, int(customer_id), next_step, activity_id),
                        )
                    written.append(f"Task updated: {next_step}")
                else:
                    due_date = (crm._now_ist_naive() + crm.timedelta(days=1)).strftime("%Y-%m-%d")
                    cur_a = conn.execute(
                        """
                        INSERT INTO activities (deal_id, customer_id, title, due_date, status, created_at, workspace_id)
                        VALUES (?, ?, ?, ?, 'open', ?, ?)
                        """,
                        (deal_id, int(customer_id), next_step, due_date, ts, eff_ws),
                    )
                    activity_id = int(cur_a.lastrowid)
                    written.append(f"Task added: {next_step}")
        elif prev_synced.get("activity_id") is not None:
            activity_id = int(prev_synced["activity_id"])

        slots_changed = prev_synced.get("slots") != slots or not already_synced_deal
        pred = predict.score(deal_id, persist=slots_changed, conn=conn, workspace_id=eff_ws)
        new_synced_state = {
            "note_id": note_id,
            "activity_id": activity_id,
            "deal_id": deal_id,
            "slots": dict(slots),
        }
        if eff_ws is not None:
            conn.execute(
                "UPDATE coach_sessions SET last_probability = ?, synced_state = ?, updated_at = ? WHERE id = ? AND workspace_id = ?",
                (pred["probability"], json.dumps(new_synced_state), ts, session_id, eff_ws),
            )
        else:
            conn.execute(
                "UPDATE coach_sessions SET last_probability = ?, synced_state = ?, updated_at = ? WHERE id = ?",
                (pred["probability"], json.dumps(new_synced_state), ts, session_id),
            )

    refreshed = get_session(session_id, workspace_id=eff_ws)
    return {
        "ok": True,
        "customer_id": int(customer_id),
        "deal_id": deal_id,
        "note_id": note_id,
        "activity_id": activity_id,
        "written": written,
        "session": refreshed,
    }

