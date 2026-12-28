"""Conversational sales coach engine for GroundVoice (Mera.work / mera.work)."""

from __future__ import annotations

import json
import re
import uuid
from datetime import datetime
from typing import Any

from app import crm, enrich as enrich_mod, llm, planner, predict
from app.config import STAGES
from app.db import get_conn, now_iso, row_to_dict, rows_to_dicts
from app.models import CoachTurn, ExtractedCustomer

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
    "budget",
    "timeline",
    "competitor",
    "pain",
    "next_step",
    "industry",
    "amount",
    "stage",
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


def _build_continuing_ack(slot_updates: dict[str, Any]) -> str:
    """Short deterministic ack (<= 6 words, <= 40 chars) while rep is mid-briefing."""
    if slot_updates:
        return "Got it — noted, keep going."
    return "Got it — noted."


def _compute_conversation_state(
    slots: dict[str, Any],
    customer: dict[str, Any] | None,
    deal: dict[str, Any] | None,
    *,
    continuing: bool,
) -> str:
    """Compute conversation_state for frontend turn-taking."""
    if continuing:
        return "listening_for_rep"
    missing_slot, _ = _pick_next_question(slots, customer, deal)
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


def _init_slots(customer: dict[str, Any] | None, deal: dict[str, Any] | None) -> dict[str, Any]:
    dm: bool | None = None
    if deal is not None and deal.get("decision_maker"):
        dm = True

    amount = int(deal["amount"]) if (deal and deal.get("amount")) else None
    budget = str(amount) if amount is not None else None
    competitor = deal.get("competitor") if (deal and deal.get("competitor")) else None
    next_step = deal.get("next_step") if (deal and deal.get("next_step")) else None
    stage = deal.get("stage") if (deal and deal.get("stage")) else ("new" if customer else None)
    industry = customer.get("industry") if customer else None

    return {
        "decision_maker": dm,
        "budget": budget,
        "timeline": None,
        "competitor": competitor,
        "pain": None,
        "next_step": next_step,
        "industry": industry,
        "amount": amount,
        "stage": stage,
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
        elif key == "amount":
            try:
                amt = int(str(val).replace(",", "").strip())
                if amt > 0:
                    merged["amount"] = amt
                    merged["budget"] = str(amt)
            except (ValueError, TypeError):
                pass
        elif key == "budget":
            s_val = str(val).strip()
            if s_val:
                merged["budget"] = s_val
                digits = "".join(ch for ch in s_val if ch.isdigit())
                if digits.isdigit() and int(digits) > 0:
                    merged["amount"] = int(digits)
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


def get_proof_points(
    industry: str | None,
    exclude_customer_id: int | None = None,
    limit: int = 3,
) -> list[dict[str, Any]]:
    """Find 1-3 peer customers using Mera.work (preferring same industry, won/advanced stages)."""
    norm_ind = (industry or "").strip().lower().replace(" ", "_")

    with get_conn() as conn:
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
        r for r in rows if exclude_customer_id is None or int(r["customer_id"]) != int(exclude_customer_id)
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
            }
        )
        signals = (enr or {}).get("signals") or []

        parts: list[str] = []
        if stage == "won" or item.get("won") == 1:
            parts.append("closed on Mera.work")
            parts.append(f"went live in {touches} {'touch' if touches == 1 else 'touches'}")
        else:
            parts.append(f"in {stage} on Mera.work")
            parts.append(f"advanced in {touches} {'touch' if touches == 1 else 'touches'}")
        if amount > 0:
            parts.append(f"annual plan at INR {amount:,}")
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
    return proofs


def crisp_reply(text: str | None, max_chars: int = 220) -> str:
    """Post-process coach replies so they stay short, plain, and speech-friendly."""
    return llm.crisp_reply(text, max_chars=max_chars)


def _clamp_turn_fields(
    turn: CoachTurn,
    final_next_q: str | None,
) -> tuple[str, str | None, dict[str, Any]]:
    reply_text = crisp_reply(turn.reply, max_chars=220)
    clamped_next_q = (llm.clamp_text(final_next_q, 120) or None) if final_next_q else None
    clamped_tps = [
        tp for tp in (llm.clamp_text(item, 140) for item in (turn.talking_points or [])) if tp
    ][:3]
    clamped_notes = llm.clamp_text(turn.private_notes, 320)
    clamped_opening = (
        (llm.clamp_text(turn.opening_line, 160) or None) if turn.opening_line else None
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
) -> tuple[str | None, str | None]:
    """Return (missing_slot_key, question_text) in strict priority order."""
    if not customer:
        return (
            "customer",
            "Which customer or company are you preparing to call?",
        )

    cust_name = customer.get("name") or "the contact"
    company = customer.get("company") or "the account"
    amount = slots.get("amount") or (deal.get("amount") if deal else None)
    amt_str = f"INR {int(amount):,}" if amount else "this rollout"

    if slots.get("decision_maker") is None:
        return (
            "decision_maker",
            f"Has {cust_name} confirmed who signs off on {amt_str} at {company}?",
        )

    if not slots.get("budget") and not slots.get("amount"):
        return (
            "budget",
            f"What annual INR budget has {company} set aside for Mera.work?",
        )

    if not slots.get("timeline"):
        return (
            "timeline",
            f"When does {cust_name} need Mera.work live at {company}?",
        )

    if not slots.get("competitor"):
        return (
            "competitor",
            f"Is {company} evaluating any competitor alongside Mera.work?",
        )

    if not slots.get("pain"):
        return (
            "pain",
            f"What is the biggest team tracking bottleneck {company} wants to fix first?",
        )

    if not slots.get("next_step"):
        return (
            "next_step",
            f"What concrete next step will move {company} forward after your call?",
        )

    return None, None


def _score_conversion(
    slots: dict[str, Any],
    customer: dict[str, Any] | None,
    deal: dict[str, Any] | None,
    prev_probability: float | None = None,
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
    if slots.get("industry") and not cust_for_score.get("industry"):
        cust_for_score["industry"] = slots["industry"]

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
) -> str:
    cust_name = (customer or {}).get("name") or "Unknown"
    company = (customer or {}).get("company") or "Unknown"
    industry = (slots.get("industry") or (customer or {}).get("industry") or "B2B").replace("_", " ")
    city = (customer or {}).get("city") or "India"
    title = (customer or {}).get("title") or "Contact"
    stage = slots.get("stage") or (deal or {}).get("stage") or "qualified"
    amount = slots.get("amount") or (deal or {}).get("amount") or ""
    prob_pct = f"{int(round(float(conversion.get('probability', 0.5)) * 100))}%"
    tier = conversion.get("tier", "B")
    top_win = best_windows[0]["window"] if best_windows else "Tue–Thu 11:00–13:00 IST"
    notes_txt = " | ".join(n.get("body", "") for n in recent_notes[:3]) or (deal or {}).get("last_note") or "None"
    enr_summary = (enrichment or {}).get("summary") or "None"
    history_lines = "\n".join(
        f"- {m['role']}: {m['content']}" for m in recent_messages[-6:]
    ) or "None yet"
    all_slots_filled = suggested_next_question is None

    return f"""You are GroundVoice, a conversational B2B sales coach for Indian sales reps selling Mera.work (mera.work), an employee monitoring solution (attendance tracking, screen/activity monitoring, timesheets, and workforce productivity reporting for teams).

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
REP_MESSAGE: {rep_message}
REP_IS_CONTINUING: {"true" if rep_is_continuing else "false"}
ALL_SLOTS_FILLED: {"true" if all_slots_filled else "false"}
SUGGESTED_NEXT_QUESTION: {suggested_next_question or ""}

Rules:
1. Never invent customer facts not in CRM, enrichment, or the rep's messages.
2. Extract any new deal facts from REP_MESSAGE into `slot_updates` (allowed keys: decision_maker, budget, timeline, competitor, pain, next_step, industry, amount, stage).
3. `reply`: 1-2 short sentences (<= 30 words total). Do not ask a question when the rep is still describing the call — acknowledge and confirm what you captured, and only ask the next question when REP_MESSAGE looks like a complete answer or when the rep asks something. No filler ("Certainly", "Great question", "I'd be happy to"), no restating deal numbers unless essential, no bullet lists.
4. When REP_IS_CONTINUING is true: `reply` must be a short acknowledgement only ("Got it — noted." / "Okay, keep going."), `next_question` must be null, and still extract `slot_updates`.
5. When ALL_SLOTS_FILLED is true and REP_IS_CONTINUING is false: summarise and give the concrete suggestion (best time window, what to say, proof) and only ask "Want me to log this and book the call?" — set `next_question` to null and do NOT invent new discovery questions. Otherwise `next_question` <= 15 words, plain question (never ask about a slot already filled in CURRENT_SLOTS_JSON).
6. `talking_points`: 2-3 items, each <= 12 words.
7. `private_notes`: max 2 sentences (<= 35 words).
8. `opening_line`: <= 18 words.
9. Never talk about yourself as a product or mention third-party API vendors.
"""


def _load_customer_context(conn: Any, customer_id: int | None, deal_id: int | None = None) -> tuple[
    dict[str, Any] | None,
    dict[str, Any] | None,
    list[dict[str, Any]],
    dict[str, Any] | None,
]:
    if customer_id is None:
        return None, None, [], None

    cust = row_to_dict(conn.execute("SELECT * FROM customers WHERE id = ?", (int(customer_id),)).fetchone())
    if not cust:
        raise LookupError(f"Customer {customer_id} not found")

    deal: dict[str, Any] | None = None
    if deal_id is not None:
        deal = row_to_dict(conn.execute("SELECT * FROM deals WHERE id = ?", (int(deal_id),)).fetchone())
    if deal is None:
        deal = row_to_dict(
            conn.execute(
                "SELECT * FROM deals WHERE customer_id = ? AND won IS NULL ORDER BY id DESC LIMIT 1",
                (int(customer_id),),
            ).fetchone()
        )
    if deal is None:
        deal = row_to_dict(
            conn.execute(
                "SELECT * FROM deals WHERE customer_id = ? ORDER BY id DESC LIMIT 1",
                (int(customer_id),),
            ).fetchone()
        )

    notes = rows_to_dicts(
        conn.execute(
            "SELECT id, rep, body, created_at FROM notes WHERE customer_id = ? ORDER BY id DESC LIMIT 3",
            (int(customer_id),),
        ).fetchall()
    )
    enrichment = enrich_mod.enrich(cust)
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
) -> dict[str, Any]:
    conv_state = conversation_state or _compute_conversation_state(
        slots, customer, deal, continuing=ack_only
    )
    return {
        "session_id": session_id,
        "rep": rep,
        "customer": _format_customer_card(customer),
        "deal": _format_deal_card(deal),
        "stage": slots.get("stage") or (deal.get("stage") if deal else None),
        "slots": slots,
        "conversion": conversion,
        "prediction": conversion,
        "next_question": next_question,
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


def _try_match_customer_from_message(conn: Any, message: str) -> dict[str, Any] | None:
    all_customers = rows_to_dicts(conn.execute("SELECT * FROM customers ORDER BY id ASC").fetchall())
    res = planner.match_customer_records(ExtractedCustomer(), all_customers, transcript=message)
    if res.match is not None:
        return next((c for c in all_customers if int(c["id"]) == res.match.customer_id), None)
    return None


_NEW_PROSPECT_RE = re.compile(
    r"(?i:\b(?:met|spoke\s+(?:with|to)|talked\s+(?:with|to)|called|meeting\s+with|new\s+(?:client|prospect|lead|customer)|prospect)\s+)"
    r"([A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,2})\s+(?i:at|from|of)\s+"
    r"([A-Z][A-Za-z0-9&.\-]*(?:\s+[A-Z][A-Za-z0-9&.\-]*){0,3})"
)
_NEW_PROSPECT_LOWER_RE = re.compile(
    r"\b(?:met|spoke\s+(?:with|to)|talked\s+(?:with|to)|called|meeting\s+with)\s+"
    r"([a-z]+(?:\s+[a-z]+){0,2})\s+(?:at|from|of)\s+"
    r"([a-z0-9][a-z0-9&.\-]*(?:\s+[a-z0-9&.\-]*){0,3}?)(?=\s+(?:today|yesterday|this|last|about|regarding|for|and|who|he|she|they|wants|said|needs)\b|[.,;!?]|$)",
    re.IGNORECASE,
)
_COMPANY_ONLY_RE = re.compile(
    r"(?i:\b(?:met|visited|called|pitched|new\s+(?:client|prospect|account))\s+(?:the\s+team\s+at\s+)?)"
    r"([A-Z][A-Za-z0-9&.\-]*(?:\s+[A-Z][A-Za-z0-9&.\-]*){1,3})\b"
)


def _try_create_prospect_from_message(conn: Any, message: str, rep: str) -> dict[str, Any] | None:
    """When a rep talks about a brand-new person/company in a blank session, create the CRM account automatically."""
    msg = (message or "").strip()
    if not msg:
        return None
    name: str | None = None
    company: str | None = None

    m = _NEW_PROSPECT_RE.search(msg)
    if m:
        name = m.group(1).strip(" .,;")
        company = m.group(2).strip(" .,;")
    else:
        m_low = _NEW_PROSPECT_LOWER_RE.search(msg)
        if m_low:
            cand_name = m_low.group(1).strip(" .,;")
            cand_comp = m_low.group(2).strip(" .,;")
            if cand_name.lower() not in ("him", "her", "them", "the", "a", "an", "my", "our") and len(cand_comp) >= 2:
                name = cand_name.title()
                company = cand_comp.title()
        if not name or not company:
            m2 = _COMPANY_ONLY_RE.search(msg)
            if m2:
                cand = m2.group(1).strip(" .,;")
                if cand.lower() not in ("today", "yesterday", "tomorrow", "monday", "tuesday", "wednesday", "thursday", "friday"):
                    company = cand
                    name = f"{cand} Contact"

    if not name or not company:
        return None

    ts = now_iso()
    cur_c = conn.execute(
        """
        INSERT INTO customers (
            name, company, domain, email, phone, city,
            industry, employees, revenue_inr, seniority, title,
            owner_rep, source, created_at
        ) VALUES (?, ?, NULL, NULL, NULL, NULL, 'trading', 25, NULL, 'owner', 'Decision Maker', ?, 'voice_agent', ?)
        """,
        (name, company, rep or "Priya", ts),
    )
    cid = int(cur_c.lastrowid)
    cur_d = conn.execute(
        """
        INSERT INTO deals (
            customer_id, title, stage, amount, currency,
            competitor, source, touches, reply_latency_hours,
            decision_maker, won, closed_at, created_at,
            next_step, last_note
        ) VALUES (?, ?, 'qualified', 15000, 'INR', NULL, 'voice_agent', 1, 8.0, 0, NULL, NULL, ?, ?, ?)
        """,
        (cid, f"{company} — Mera.work Plan", ts, "Follow up after initial conversation", msg[:240]),
    )
    did = int(cur_d.lastrowid)
    predict.score(did, persist=True, conn=conn)
    return row_to_dict(conn.execute("SELECT * FROM customers WHERE id = ?", (cid,)).fetchone())



def start_session(customer_id: int | None = None, rep: str = "Priya") -> dict[str, Any]:
    """Start a new sales coach session (for an existing customer or blank)."""
    rep_clean = (rep or "Priya").strip() or "Priya"
    with get_conn() as conn:
        cust, deal, recent_notes, enrichment = _load_customer_context(conn, customer_id)

    slots = _init_slots(cust, deal)
    conversion = _score_conversion(slots, cust, deal, prev_probability=None)
    best_windows = best_time(deal, cust)
    proof = get_proof_points(
        slots.get("industry") or (cust.get("industry") if cust else None),
        exclude_customer_id=int(cust["id"]) if cust else None,
    )
    _, suggested_q = _pick_next_question(slots, cust, deal)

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
    )
    raw = llm.call_structured(prompt, CoachTurn)
    engine = llm.get_last_engine()
    turn = CoachTurn.model_validate(raw)

    # Always enforce priority-ordered missing slot question when a slot is missing
    raw_next_q = turn.next_question if (turn.next_question and suggested_q) else suggested_q
    reply_text, final_next_q, notes_obj = _clamp_turn_fields(turn, raw_next_q)
    conv_state = _compute_conversation_state(slots, cust, deal, continuing=False)

    session_id = f"cs_{uuid.uuid4().hex[:10]}"
    ts = now_iso()
    turn_meta = {
        "notes": notes_obj,
        "conversion": conversion,
        "next_question": final_next_q,
        "ack_only": False,
        "conversation_state": conv_state,
        "engine": engine,
    }

    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO coach_sessions (
                id, customer_id, deal_id, rep, slots, last_probability, scheduled, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, NULL, ?, ?)
            """,
            (
                session_id,
                int(cust["id"]) if cust else None,
                int(deal["id"]) if deal else None,
                rep_clean,
                json.dumps(slots),
                conversion["probability"],
                ts,
                ts,
            ),
        )
        conn.execute(
            """
            INSERT INTO coach_messages (session_id, role, content, payload, created_at)
            VALUES (?, 'coach', ?, ?, ?)
            """,
            (session_id, reply_text, json.dumps(turn_meta), ts),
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
    )


def reply(session_id: str, message: str) -> dict[str, Any]:
    """Process a rep message in an existing coach session and return updated state."""
    clean_msg = (message or "").strip()
    if not clean_msg:
        raise ValueError("Message cannot be empty.")

    with get_conn() as conn:
        sess = row_to_dict(conn.execute("SELECT * FROM coach_sessions WHERE id = ?", (session_id,)).fetchone())
        if not sess:
            raise LookupError(f"Coach session {session_id} not found")

        customer_id = sess.get("customer_id")
        deal_id = sess.get("deal_id")
        slots = json.loads(sess.get("slots") or "{}")
        prev_prob = sess.get("last_probability")
        scheduled = json.loads(sess["scheduled"]) if sess.get("scheduled") else None

        # If blank session, match an existing customer or auto-create a newly mentioned prospect
        if customer_id is None:
            matched_cust = _try_match_customer_from_message(conn, clean_msg)
            if matched_cust is None:
                matched_cust = _try_create_prospect_from_message(
                    conn, clean_msg, sess.get("rep") or "Priya"
                )
            if matched_cust is not None:
                customer_id = int(matched_cust["id"])

        cust, deal, recent_notes, enrichment = _load_customer_context(conn, customer_id, deal_id)
        if deal is not None and deal_id is None:
            deal_id = int(deal["id"])
        if cust is not None and sess.get("customer_id") is None:
            # Hydrate any empty slots from newly linked CRM customer/deal
            crm_slots = _init_slots(cust, deal)
            for k, v in crm_slots.items():
                if slots.get(k) is None and v is not None:
                    slots[k] = v

        existing_msgs = rows_to_dicts(
            conn.execute(
                "SELECT role, content, payload, created_at FROM coach_messages WHERE session_id = ? ORDER BY id ASC",
                (session_id,),
            ).fetchall()
        )

    # Pre-extract deterministic slot updates so state + scoring always reflect newly answered slots
    det_updates = llm._extract_coach_slot_updates(clean_msg, slots)
    provisional_slots = _normalize_slot_updates(slots, det_updates)
    provisional_conv = _score_conversion(provisional_slots, cust, deal, prev_probability=prev_prob)
    best_windows = best_time(deal, cust)
    proof = get_proof_points(
        provisional_slots.get("industry") or (cust.get("industry") if cust else None),
        exclude_customer_id=int(cust["id"]) if cust else None,
    )

    continuing = _is_continuing(clean_msg)
    if continuing:
        # Short ack-only path while rep is mid-briefing: skip LLM call, keep existing notes,
        # emit next_question=None, persist both rep + ack messages, and update slots/score.
        prev_meta: dict[str, Any] = {}
        for m in reversed(existing_msgs):
            if m["role"] == "coach" and m.get("payload"):
                try:
                    prev_meta = json.loads(m["payload"])
                    break
                except Exception:
                    pass

        final_slots = provisional_slots
        final_conv = provisional_conv
        final_proof = proof
        reply_text = _build_continuing_ack(det_updates)
        final_next_q = None
        notes_obj = prev_meta.get("notes") or {
            "talking_points": [],
            "private_notes": "",
            "opening_line": None,
        }
        engine = prev_meta.get("engine") or "local"
        ack_only = True
        conv_state = _compute_conversation_state(final_slots, cust, deal, continuing=True)
    else:
        _, suggested_q = _pick_next_question(provisional_slots, cust, deal)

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
        )
        raw = llm.call_structured(prompt, CoachTurn)
        engine = llm.get_last_engine()
        turn = CoachTurn.model_validate(raw)

        # Merge LLM slot updates on top of deterministic extraction
        final_slots = _normalize_slot_updates(provisional_slots, turn.slot_updates)
        final_conv = _score_conversion(final_slots, cust, deal, prev_probability=prev_prob)
        final_proof = get_proof_points(
            final_slots.get("industry") or (cust.get("industry") if cust else None),
            exclude_customer_id=int(cust["id"]) if cust else None,
        )
        _, final_suggested_q = _pick_next_question(final_slots, cust, deal)
        raw_next_q = (
            turn.next_question
            if (turn.next_question and final_suggested_q)
            else final_suggested_q
        )
        reply_text, final_next_q, notes_obj = _clamp_turn_fields(turn, raw_next_q)
        ack_only = False
        conv_state = _compute_conversation_state(final_slots, cust, deal, continuing=False)

    ts = now_iso()
    turn_meta = {
        "notes": notes_obj,
        "conversion": final_conv,
        "next_question": final_next_q,
        "ack_only": ack_only,
        "conversation_state": conv_state,
        "engine": engine,
    }

    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO coach_messages (session_id, role, content, payload, created_at)
            VALUES (?, 'rep', ?, NULL, ?)
            """,
            (session_id, clean_msg, ts),
        )
        conn.execute(
            """
            INSERT INTO coach_messages (session_id, role, content, payload, created_at)
            VALUES (?, 'coach', ?, ?, ?)
            """,
            (session_id, reply_text, json.dumps(turn_meta), ts),
        )
        conn.execute(
            """
            UPDATE coach_sessions
            SET customer_id = ?, deal_id = ?, slots = ?, last_probability = ?, updated_at = ?
            WHERE id = ?
            """,
            (
                int(cust["id"]) if cust else None,
                int(deal["id"]) if deal else None,
                json.dumps(final_slots),
                final_conv["probability"],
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
        sync_res = sync_to_crm(session_id)
        written_summary = "; ".join(sync_res.get("written") or ["Saved to CRM"])
        confirm_reply = f"Done — synced to MeraCRM: {written_summary}."
        with get_conn() as conn:
            conn.execute(
                "UPDATE coach_messages SET content = ? WHERE id = (SELECT MAX(id) FROM coach_messages WHERE session_id = ? AND role = 'coach')",
                (confirm_reply, session_id),
            )
        refreshed = get_session(session_id)
        refreshed["synced"] = {
            "ok": True,
            "written": sync_res.get("written") or [],
            "deal_id": sync_res.get("deal_id"),
            "note_id": sync_res.get("note_id"),
            "activity_id": sync_res.get("activity_id"),
        }
        return refreshed

    return _build_session_payload(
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
    )


def get_session(session_id: str) -> dict[str, Any]:
    """Load persisted coach session state by ID."""
    with get_conn() as conn:
        sess = row_to_dict(conn.execute("SELECT * FROM coach_sessions WHERE id = ?", (session_id,)).fetchone())
        if not sess:
            raise LookupError(f"Coach session {session_id} not found")

        cust, deal, _, _ = _load_customer_context(conn, sess.get("customer_id"), sess.get("deal_id"))
        msgs = rows_to_dicts(
            conn.execute(
                "SELECT role, content, payload, created_at FROM coach_messages WHERE session_id = ? ORDER BY id ASC",
                (session_id,),
            ).fetchall()
        )

    slots = json.loads(sess.get("slots") or "{}")
    scheduled = json.loads(sess["scheduled"]) if sess.get("scheduled") else None

    last_meta: dict[str, Any] = {}
    for m in reversed(msgs):
        if m["role"] == "coach" and m.get("payload"):
            try:
                last_meta = json.loads(m["payload"])
                break
            except Exception:
                pass

    conversion = last_meta.get("conversion") or _score_conversion(slots, cust, deal, prev_probability=None)
    best_windows = best_time(deal, cust)
    proof = get_proof_points(
        slots.get("industry") or (cust.get("industry") if cust else None),
        exclude_customer_id=int(cust["id"]) if cust else None,
    )
    _, det_q = _pick_next_question(slots, cust, deal)
    next_q = last_meta.get("next_question") if "next_question" in last_meta else det_q
    notes_obj = last_meta.get("notes") or {
        "talking_points": [],
        "private_notes": "",
        "opening_line": None,
    }
    engine = last_meta.get("engine") or "fallback"
    ack_only = bool(last_meta.get("ack_only", False))
    conv_state = last_meta.get("conversation_state") or _compute_conversation_state(
        slots, cust, deal, continuing=ack_only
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
    )


def list_sessions(limit: int = 20) -> list[dict[str, Any]]:
    """Return recent coach sessions with customer name/company and last message snippet."""
    cap = max(1, min(int(limit), 50))
    with get_conn() as conn:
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
) -> dict[str, Any]:
    """Create a meeting event (and follow-up activity) linked to the coach session's deal/customer."""
    start_clean = (start_iso or "").strip()
    if not start_clean:
        raise ValueError("Meeting start time is required.")

    title_clean = (title or "").strip() or "Follow-up call"
    end_iso = crm._add_30_minutes(start_clean)
    ts = now_iso()

    with get_conn() as conn:
        sess = row_to_dict(conn.execute("SELECT * FROM coach_sessions WHERE id = ?", (session_id,)).fetchone())
        if not sess:
            raise LookupError(f"Coach session {session_id} not found")

        cust_name = "Customer"
        if sess.get("customer_id"):
            c_row = conn.execute("SELECT name FROM customers WHERE id = ?", (sess["customer_id"],)).fetchone()
            if c_row and c_row["name"]:
                cust_name = c_row["name"]

        att_clean = (attendees or "").strip() or cust_name
        deal_id = sess.get("deal_id")
        customer_id = sess.get("customer_id")

        cur = conn.execute(
            """
            INSERT INTO events (deal_id, title, start_at, end_at, attendees, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (deal_id, title_clean, start_clean, end_iso, att_clean, ts),
        )
        event_id = int(cur.lastrowid)

        conn.execute(
            """
            INSERT INTO activities (deal_id, customer_id, title, due_date, status, created_at)
            VALUES (?, ?, ?, ?, 'open', ?)
            """,
            (deal_id, customer_id, title_clean, start_clean[:10], ts),
        )

        scheduled_obj = {
            "id": event_id,
            "start": start_clean,
            "end_at": end_iso,
            "title": title_clean,
            "attendees": att_clean,
        }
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
    session_payload = get_session(session_id)
    return {"event": event_payload, "session": session_payload}


def save_note(session_id: str) -> dict[str, Any]:
    """Save the session's private sales notes as a real CRM note without creating a plan."""
    session_payload = get_session(session_id)
    private_notes = ((session_payload.get("notes") or {}).get("private_notes") or "").strip()
    if not private_notes:
        cust = session_payload.get("customer") or {}
        comp = cust.get("company") or "prospect"
        private_notes = f"Private sales coach summary for {comp}."

    ts = now_iso()
    with get_conn() as conn:
        sess = row_to_dict(conn.execute("SELECT * FROM coach_sessions WHERE id = ?", (session_id,)).fetchone())
        if not sess:
            raise LookupError(f"Coach session {session_id} not found")

        cur = conn.execute(
            """
            INSERT INTO notes (customer_id, deal_id, rep, body, transcript, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                sess.get("customer_id"),
                sess.get("deal_id"),
                sess.get("rep") or "Priya",
                private_notes,
                "[Sales Coach private note]",
                ts,
            ),
        )
        note_id = int(cur.lastrowid)
        conn.execute("UPDATE coach_sessions SET updated_at = ? WHERE id = ?", (ts, session_id))

    refreshed = get_session(session_id)
    return {"note_id": note_id, "session": refreshed}


_SYNC_INTENT_RE = re.compile(
    r"\b(?:sync|log|save|push|update|write)\s+(?:this|it|all|the\s+deal|everything|notes?)?\s*(?:to|into|in)?\s*(?:the\s+)?crm\b"
    r"|\b(?:yes[, ]+)?(?:please\s+)?(?:log\s+this|log\s+it|save\s+this\s+deal|update\s+the\s+deal)\b",
    re.IGNORECASE,
)


def sync_to_crm(session_id: str) -> dict[str, Any]:
    """Commit everything learned in a conversational AI session into deals, notes, activities, and predictions."""
    session_payload = get_session(session_id)
    slots = session_payload.get("slots") or {}
    notes_obj = session_payload.get("notes") or {}
    msgs = session_payload.get("messages") or []
    rep_utterances = [m["content"].strip() for m in msgs if m.get("role") == "rep" and m.get("content")]
    transcript_text = " | ".join(rep_utterances) if rep_utterances else "[AI Agent conversation]"

    ts = now_iso()
    written: list[str] = []

    with get_conn() as conn:
        sess = row_to_dict(conn.execute("SELECT * FROM coach_sessions WHERE id = ?", (session_id,)).fetchone())
        if not sess:
            raise LookupError(f"Coach session {session_id} not found")

        customer_id = sess.get("customer_id")
        deal_id = sess.get("deal_id")
        rep_name = sess.get("rep") or "Priya"

        if customer_id is None:
            raise ValueError("Mention a client or company first so I know which CRM account to update.")

        cust = row_to_dict(conn.execute("SELECT * FROM customers WHERE id = ?", (int(customer_id),)).fetchone())
        if not cust:
            raise LookupError(f"Customer {customer_id} not found")

        deal = None
        if deal_id is not None:
            deal = row_to_dict(conn.execute("SELECT * FROM deals WHERE id = ?", (int(deal_id),)).fetchone())
        if deal is None:
            deal = row_to_dict(
                conn.execute(
                    "SELECT * FROM deals WHERE customer_id = ? AND won IS NULL ORDER BY id DESC LIMIT 1",
                    (int(customer_id),),
                ).fetchone()
            )

        # Build concise structured CRM summary from captured conversation slots
        summary_parts: list[str] = []
        if slots.get("stage"):
            summary_parts.append(f"Stage: {slots['stage']}")
        if slots.get("amount"):
            summary_parts.append(f"Budget: INR {int(slots['amount']):,}")
        if slots.get("decision_maker") is True:
            summary_parts.append("Decision maker confirmed")
        if slots.get("timeline"):
            summary_parts.append(f"Timeline: {slots['timeline']}")
        if slots.get("competitor") and str(slots["competitor"]).lower() != "none":
            summary_parts.append(f"Competitor: {slots['competitor']}")
        if slots.get("pain"):
            summary_parts.append(f"Pain: {slots['pain']}")
        if slots.get("next_step"):
            summary_parts.append(f"Next step: {slots['next_step']}")

        private_summary = (notes_obj.get("private_notes") or "").strip()
        if summary_parts:
            note_body = f"AI Conversation Sync ({cust.get('company') or cust.get('name')}): " + " · ".join(summary_parts) + "."
        elif private_summary:
            note_body = private_summary
        else:
            note_body = f"Conversation synced with {cust.get('name')} ({cust.get('company')})."

        if deal is not None:
            deal_id = int(deal["id"])
            new_stage = slots.get("stage") if slots.get("stage") in STAGES else deal.get("stage")
            new_amount = int(slots["amount"]) if slots.get("amount") else int(deal.get("amount") or 0)
            new_comp = (
                slots["competitor"]
                if slots.get("competitor") and str(slots["competitor"]).lower() != "none"
                else deal.get("competitor")
            )
            new_dm = 1 if (slots.get("decision_maker") is True or deal.get("decision_maker")) else 0
            new_next = slots.get("next_step") or deal.get("next_step")
            new_touches = int(deal.get("touches") or 1) + 1
            won_val = 1 if new_stage == "won" else (0 if new_stage == "lost" else deal.get("won"))
            closed_at = ts if won_val is not None and not deal.get("closed_at") else deal.get("closed_at")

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
            new_amount = int(slots["amount"]) if slots.get("amount") else 15000
            new_dm = 1 if slots.get("decision_maker") is True else 0
            cur_d = conn.execute(
                """
                INSERT INTO deals (
                    customer_id, title, stage, amount, currency,
                    competitor, source, touches, reply_latency_hours,
                    decision_maker, won, closed_at, created_at,
                    next_step, last_note
                ) VALUES (?, ?, ?, ?, 'INR', ?, 'voice_agent', 1, 8.0, ?, NULL, NULL, ?, ?, ?)
                """,
                (
                    int(customer_id),
                    f"{cust.get('company') or cust.get('name')} — Mera.work Plan",
                    new_stage,
                    new_amount,
                    slots.get("competitor"),
                    new_dm,
                    ts,
                    slots.get("next_step") or "Follow up",
                    note_body,
                ),
            )
            deal_id = int(cur_d.lastrowid)
            conn.execute("UPDATE coach_sessions SET deal_id = ? WHERE id = ?", (deal_id, session_id))
            written.append(f"Created deal ({new_stage}, INR {new_amount:,})")

        cur_n = conn.execute(
            """
            INSERT INTO notes (customer_id, deal_id, rep, body, transcript, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (int(customer_id), deal_id, rep_name, note_body, transcript_text, ts),
        )
        note_id = int(cur_n.lastrowid)
        written.append("Saved conversation note")

        activity_id: int | None = None
        next_step = (slots.get("next_step") or "").strip()
        if next_step:
            existing_act = conn.execute(
                "SELECT id FROM activities WHERE deal_id = ? AND title = ? AND status = 'open' LIMIT 1",
                (deal_id, next_step),
            ).fetchone()
            if not existing_act:
                due_date = (crm._now_ist_naive() + crm.timedelta(days=1)).strftime("%Y-%m-%d")
                cur_a = conn.execute(
                    """
                    INSERT INTO activities (deal_id, customer_id, title, due_date, status, created_at)
                    VALUES (?, ?, ?, ?, 'open', ?)
                    """,
                    (deal_id, int(customer_id), next_step, due_date, ts),
                )
                activity_id = int(cur_a.lastrowid)
                written.append(f"Task added: {next_step}")

        pred = predict.score(deal_id, persist=True, conn=conn)
        conn.execute(
            "UPDATE coach_sessions SET last_probability = ?, updated_at = ? WHERE id = ?",
            (pred["probability"], ts, session_id),
        )

    refreshed = get_session(session_id)
    return {
        "ok": True,
        "customer_id": int(customer_id),
        "deal_id": deal_id,
        "note_id": note_id,
        "activity_id": activity_id,
        "written": written,
        "session": refreshed,
    }

