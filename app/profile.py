"""Workspace Product Profile storage, validation, vertical templates, and rendering helpers."""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
import json
from pathlib import Path
import re
from typing import Any, Iterator

from app.config import get_db_path
from app.db import get_conn, init_db, now_iso, row_to_dict

_ACTIVE_WORKSPACE_ID: ContextVar[str | None] = ContextVar(
    "gv_active_workspace_id", default=None
)
_DEFAULT_WORKSPACE_KEY = "__default__"


@contextmanager
def workspace_scope(workspace_id: str | None) -> Iterator[None]:
    """Bind an active workspace_id for nested profile reads when not passed explicitly."""
    if workspace_id is None:
        yield
        return
    token = _ACTIVE_WORKSPACE_ID.set(workspace_id)
    try:
        yield
    finally:
        _ACTIVE_WORKSPACE_ID.reset(token)

MAX_PAYLOAD_BYTES = 32 * 1024
MAX_PRODUCT_NAME_LEN = 80
MAX_SCALAR_LEN = 2000
MAX_LIST_ITEMS = 25
DEFAULT_TEMPLATE_SLUG = "mera-work"

PROFILE_FIELDS: tuple[str, ...] = (
    "product_name",
    "crm_label",
    "category",
    "one_liner",
    "pricing_model",
    "currency",
    "greeting",
    "default_deal_title_tpl",
    "value_props",
    "competitors",
    "proof_points",
    "discovery_questions",
)

_SCALAR_FIELDS: frozenset[str] = frozenset(
    {
        "product_name",
        "crm_label",
        "category",
        "one_liner",
        "pricing_model",
        "currency",
        "greeting",
        "default_deal_title_tpl",
    }
)

_JSON_FIELDS: frozenset[str] = frozenset(
    {"value_props", "competitors", "proof_points", "discovery_questions"}
)

DEFAULT_PROFILE: dict[str, Any] = {
    "product_name": "Mera.work",
    "crm_label": "MeraCRM",
    "category": "employee monitoring software — attendance, timesheets, activity monitoring, productivity reporting",
    "one_liner": "Automatic attendance, timesheets, and workforce activity visibility for growing teams.",
    "pricing_model": "annual per-seat INR plan, typically ₹15,000–₹1,20,000 per year",
    "currency": "INR",
    "greeting": "Ready to prep your Mera.work sales call and keep MeraCRM up to date.",
    "default_deal_title_tpl": "{company} — {product_name} Plan",
    "value_props": [
        "Automatic attendance and timesheets with zero manual follow-up",
        "Real-time activity and productivity reporting for office, remote, and field teams",
        "Payroll-ready shift and attendance exports without paper registers",
        "Fast 7-day guided rollout with minimal manager overhead",
        "Simple annual per-seat INR pricing built for Indian SMB and mid-market teams",
    ],
    "competitors": [
        "Time Champ",
        "Time Doctor",
        "DeskTime",
        "Hubstaff",
        "ActivTrak",
        "We360.ai",
        "EmpMonitor",
        "Teramind",
        "Insightful",
    ],
    "proof_points": [
        {
            "industry": "manufacturing",
            "headline": "Automated shift attendance and floor timesheets across multi-plant teams",
            "metric": "Cut monthly payroll reconciliation time by 70%",
        },
        {
            "industry": "it_services",
            "headline": "Moved hybrid engineering teams off manual spreadsheets to automated activity logs",
            "metric": "18% lift in billable utilization within 60 days",
        },
        {
            "industry": "trading",
            "headline": "Unified branch and field sales attendance under one manager dashboard",
            "metric": "Rolled out to 45 staff in under 1 week",
        },
    ],
    "discovery_questions": {
        "customer": "Which customer or company are you preparing to call?",
        "decision_maker": "Has {customer} confirmed who signs off on {amount} at {company}?",
        "budget": "What annual {currency} budget has {company} set aside for {product}?",
        "amount": "What's the total monthly amount {company} is expecting to spend?",
        "employees": "How many employees at {company} will be covered on {product}?",
        "timeline": "When does {customer} need {product} live at {company}?",
        "competitor": "Is {company} evaluating any competitor alongside {product}?",
        "pain": "What is the biggest team tracking bottleneck {company} wants to fix first?",
        "next_step": "What concrete next step will move {company} forward after your call?",
    },
}

_B2B_SAAS_PROFILE: dict[str, Any] = {
    "product_name": "CloudOps Suite",
    "crm_label": "Workspace CRM",
    "category": "B2B workflow automation and operations SaaS",
    "one_liner": "Automates approvals, reporting, and cross-team handoffs in one cloud workspace.",
    "pricing_model": "annual per-seat SaaS subscription, typically ₹60,000–₹6,00,000 per year",
    "currency": "INR",
    "greeting": "Ready to prep your CloudOps Suite call and update Workspace CRM.",
    "default_deal_title_tpl": "{company} — {product_name} Subscription",
    "value_props": [
        "Eliminates spreadsheet and WhatsApp bottlenecks across operations teams",
        "Launches with ready-made workflows and role-based permissions in under 14 days",
        "Live executive dashboards for SLA tracking and approval turnaround",
        "API and webhook connectors for ERP, accounting, and ticketing tools",
    ],
    "competitors": [
        "Freshworks",
        "Monday.com",
        "ClickUp",
        "Asana",
        "Kissflow",
        "Zoho Creator",
    ],
    "proof_points": [
        {
            "industry": "it_services",
            "headline": "Replaced fragmented ticket spreadsheets with automated client onboarding workflows",
            "metric": "42% faster project kickoff turnaround",
        },
        {
            "industry": "finance",
            "headline": "Standardized multi-level vendor approvals across regional branches",
            "metric": "Zero missed SLA escalations in Q1",
        },
    ],
    "discovery_questions": {
        "customer": "Which customer or company are you preparing to call?",
        "decision_maker": "Has {customer} confirmed who owns budget sign-off on {amount} at {company}?",
        "budget": "What annual {currency} software budget has {company} allocated for {product}?",
        "amount": "What total contract value does that work out to for {company}?",
        "employees": "How many user seats at {company} will onboard onto {product}?",
        "timeline": "When does {customer} want {product} live across {company}?",
        "competitor": "Is {company} evaluating any other platform alongside {product}?",
        "pain": "What workflow bottleneck is {company} most eager to automate with {product}?",
        "next_step": "What concrete next step will move {company} toward a pilot or sign-off?",
    },
}

_DISTRIBUTION_PROFILE: dict[str, Any] = {
    "product_name": "SupplyLink Industrial",
    "crm_label": "Dealer CRM",
    "category": "industrial and wholesale supply distribution",
    "one_liner": "Reliable bulk industrial materials, rate contracts, and on-time plant dispatch.",
    "pricing_model": "volume-tiered rate contracts and repeat dispatch orders, typically ₹1,00,000–₹25,00,000",
    "currency": "INR",
    "greeting": "Ready to prep your SupplyLink Industrial buyer call and update Dealer CRM.",
    "default_deal_title_tpl": "{company} — {product_name} Rate Contract",
    "value_props": [
        "Guaranteed 48-hour regional warehouse dispatch for stocked SKUs",
        "Consolidated GST invoicing and transparent quarterly rate-lock contracts",
        "Certified batch quality reports with zero short-supply surprises",
        "Dedicated account desk for urgent plant replenishment orders",
    ],
    "competitors": [
        "Moglix",
        "OfBusiness",
        "Infra.Market",
        "Industrybuying",
        "Local Distributors",
    ],
    "proof_points": [
        {
            "industry": "manufacturing",
            "headline": "Consolidated 14 local vendors into one quarterly plant rate contract",
            "metric": "98.6% on-time dispatch across 6 months",
        },
        {
            "industry": "logistics",
            "headline": "Standardized packaging and safety consumables across 8 regional hubs",
            "metric": "11% reduction in landed procurement cost",
        },
    ],
    "discovery_questions": {
        "customer": "Which buyer or company are you preparing to visit or call?",
        "decision_maker": "Has {customer} confirmed who approves the {amount} purchase order at {company}?",
        "budget": "What monthly or annual {currency} procurement spend does {company} have for {product}?",
        "amount": "What total order or contract value is {company} expecting?",
        "employees": "How many plants, sites, or outlets at {company} will {product} supply?",
        "timeline": "When does {customer} need the first {product} delivery at {company}?",
        "competitor": "Which current supplier or distributor is {company} comparing against {product}?",
        "pain": "What supply, lead-time, or pricing gap is {company} looking to fix with {product}?",
        "next_step": "What next step — sample, rate sheet, or plant visit — moves {company} forward?",
    },
}

_SERVICES_PROFILE: dict[str, Any] = {
    "product_name": "GrowthDesk Advisory",
    "crm_label": "Client CRM",
    "category": "B2B consulting, agency, and managed professional services",
    "one_liner": "Dedicated strategy and execution pods delivering measurable commercial outcomes.",
    "pricing_model": "monthly retainer or fixed-scope engagement, typically ₹1,00,000–₹12,00,000",
    "currency": "INR",
    "greeting": "Ready to prep your GrowthDesk Advisory client call and update Client CRM.",
    "default_deal_title_tpl": "{company} — {product_name} Engagement",
    "value_props": [
        "Senior domain specialists assigned from week one — no junior handoffs",
        "Clear 90-day milestone roadmap tied directly to pipeline or delivery KPIs",
        "Weekly executive reviews with transparent deliverable tracking",
        "Flexible retainer or fixed-scope SOW tailored to client growth stage",
    ],
    "competitors": [
        "In-house Team",
        "Boutique Agencies",
        "Big 4 Advisory",
        "Freelance Consultants",
    ],
    "proof_points": [
        {
            "industry": "retail",
            "headline": "Redesigned regional GTM and demand generation program for multi-city brand",
            "metric": "2.4x qualified inbound pipeline in 90 days",
        },
        {
            "industry": "healthcare",
            "headline": "Delivered end-to-end digital ops turnaround across 12 clinic locations",
            "metric": "Cut patient onboarding drop-offs by 35%",
        },
    ],
    "discovery_questions": {
        "customer": "Which client or company are you preparing to speak with?",
        "decision_maker": "Has {customer} confirmed who signs the SOW for {amount} at {company}?",
        "budget": "What retainer or project {currency} budget has {company} planned for {product}?",
        "amount": "What total engagement value is {company} expecting?",
        "employees": "How large is the stakeholder team at {company} partnering with {product}?",
        "timeline": "When does {customer} want {product} to kick off at {company}?",
        "competitor": "Is {company} comparing any other agency or in-house option alongside {product}?",
        "pain": "What business outcome or execution gap pushed {company} to explore {product}?",
        "next_step": "What next step — scoping workshop or SOW review — did you align on with {company}?",
    },
}

TEMPLATES: dict[str, dict[str, Any]] = {
    "mera-work": {
        "slug": "mera-work",
        "name": "Mera.work (Employee Monitoring)",
        "description": "Default preset for Mera.work workforce attendance, timesheet, and productivity software.",
        "profile": deepcopy(DEFAULT_PROFILE),
    },
    "b2b-saas": {
        "slug": "b2b-saas",
        "name": "B2B SaaS",
        "description": "Cloud B2B software sold on annual or seat-based subscriptions to founders, IT, and ops buyers.",
        "profile": deepcopy(_B2B_SAAS_PROFILE),
    },
    "distribution": {
        "slug": "distribution",
        "name": "Industrial & Wholesale Distribution",
        "description": "Industrial supplies, rate contracts, and wholesale B2B distribution for plant and dealer buyers.",
        "profile": deepcopy(_DISTRIBUTION_PROFILE),
    },
    "services": {
        "slug": "services",
        "name": "Agency & Professional Services",
        "description": "B2B consulting, agency retainers, and fixed-scope professional service engagements.",
        "profile": deepcopy(_SERVICES_PROFILE),
    },
}


def _check_payload_size(payload: dict[str, Any]) -> None:
    encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    if len(encoded) > MAX_PAYLOAD_BYTES:
        raise ValueError(f"Profile payload exceeds maximum size of {MAX_PAYLOAD_BYTES} bytes.")


def _validate_field_value(key: str, val: Any) -> Any:
    if key == "product_name":
        if not isinstance(val, str):
            raise ValueError("product_name must be a string.")
        cleaned = val.strip()
        if not cleaned or len(cleaned) > MAX_PRODUCT_NAME_LEN:
            raise ValueError(
                f"product_name is required and must be 1–{MAX_PRODUCT_NAME_LEN} characters."
            )
        return cleaned

    if key in _SCALAR_FIELDS:
        if not isinstance(val, str):
            raise ValueError(f"{key} must be a string.")
        cleaned = val.strip()
        if len(cleaned) > MAX_SCALAR_LEN:
            raise ValueError(f"{key} must be at most {MAX_SCALAR_LEN} characters.")
        if key == "default_deal_title_tpl":
            if "{company}" not in cleaned and "{product_name}" not in cleaned:
                raise ValueError(
                    "default_deal_title_tpl must contain '{company}' or '{product_name}'."
                )
        if key in ("crm_label", "category") and not cleaned:
            raise ValueError(f"{key} cannot be empty.")
        if key == "currency" and not cleaned:
            raise ValueError("currency cannot be empty.")
        return cleaned

    if key in ("value_props", "competitors"):
        if not isinstance(val, list):
            raise ValueError(f"{key} must be a list of strings.")
        if len(val) > MAX_LIST_ITEMS:
            raise ValueError(f"{key} may contain at most {MAX_LIST_ITEMS} items.")
        out: list[str] = []
        for idx, item in enumerate(val):
            if not isinstance(item, str):
                raise ValueError(f"{key}[{idx}] must be a string.")
            cleaned_item = item.strip()
            if not cleaned_item:
                raise ValueError(f"{key}[{idx}] cannot be empty.")
            if len(cleaned_item) > MAX_SCALAR_LEN:
                raise ValueError(f"{key}[{idx}] exceeds {MAX_SCALAR_LEN} characters.")
            out.append(cleaned_item)
        return out

    if key == "proof_points":
        if not isinstance(val, list):
            raise ValueError("proof_points must be a list of objects.")
        if len(val) > MAX_LIST_ITEMS:
            raise ValueError(f"proof_points may contain at most {MAX_LIST_ITEMS} items.")
        out_pp: list[dict[str, str]] = []
        for idx, item in enumerate(val):
            if not isinstance(item, dict):
                raise ValueError(f"proof_points[{idx}] must be an object with 'industry' and 'headline'.")
            ind = item.get("industry")
            headline = item.get("headline")
            metric = item.get("metric", "")
            if not isinstance(ind, str) or not ind.strip():
                raise ValueError(f"proof_points[{idx}].industry must be a non-empty string.")
            if not isinstance(headline, str) or not headline.strip():
                raise ValueError(f"proof_points[{idx}].headline must be a non-empty string.")
            if metric is None:
                metric = ""
            if not isinstance(metric, str):
                raise ValueError(f"proof_points[{idx}].metric must be a string.")
            if (
                len(ind.strip()) > MAX_SCALAR_LEN
                or len(headline.strip()) > MAX_SCALAR_LEN
                or len(metric.strip()) > MAX_SCALAR_LEN
            ):
                raise ValueError(f"proof_points[{idx}] fields exceed {MAX_SCALAR_LEN} characters.")
            out_pp.append(
                {
                    "industry": ind.strip(),
                    "headline": headline.strip(),
                    "metric": metric.strip(),
                }
            )
        return out_pp

    if key == "discovery_questions":
        if not isinstance(val, dict):
            raise ValueError("discovery_questions must be an object mapping slot names to question templates.")
        if len(val) > MAX_LIST_ITEMS:
            raise ValueError(f"discovery_questions may contain at most {MAX_LIST_ITEMS} entries.")
        out_dq: dict[str, str] = {}
        for slot_k, q_v in val.items():
            if not isinstance(slot_k, str) or not slot_k.strip():
                raise ValueError("discovery_questions keys must be non-empty strings.")
            if not isinstance(q_v, str):
                raise ValueError(f"discovery_questions['{slot_k}'] must be a string.")
            cleaned_q = q_v.strip()
            if len(cleaned_q) > MAX_SCALAR_LEN:
                raise ValueError(f"discovery_questions['{slot_k}'] exceeds {MAX_SCALAR_LEN} characters.")
            if cleaned_q:
                out_dq[slot_k.strip()] = cleaned_q
        return out_dq

    raise ValueError(f"Unknown profile field: {key}")


def validate_profile(payload: dict[str, Any]) -> dict[str, Any]:
    """Validate a complete product profile payload; raise ValueError with a precise message on error."""
    if not isinstance(payload, dict):
        raise ValueError("Profile payload must be a JSON object.")

    _check_payload_size(payload)

    unknown = [k for k in payload.keys() if k not in PROFILE_FIELDS]
    if unknown:
        raise ValueError(f"Unknown profile field(s): {', '.join(sorted(unknown))}")

    if "product_name" not in payload:
        raise ValueError("product_name is required.")

    validated: dict[str, Any] = {}
    for key in PROFILE_FIELDS:
        if key in payload:
            validated[key] = _validate_field_value(key, payload[key])
        else:
            validated[key] = deepcopy(DEFAULT_PROFILE[key])

    _check_payload_size(validated)
    return validated


def _row_to_profile(row: dict[str, Any]) -> dict[str, Any]:
    merged = deepcopy(DEFAULT_PROFILE)
    for key in _SCALAR_FIELDS:
        val = row.get(key)
        if val is not None and (key not in ("product_name", "crm_label", "category", "currency", "default_deal_title_tpl") or str(val).strip()):
            merged[key] = str(val)

    for key in _JSON_FIELDS:
        raw = row.get(key)
        if raw is None:
            continue
        if isinstance(raw, str):
            try:
                parsed = json.loads(raw)
            except Exception:
                continue
        else:
            parsed = raw
        if key in ("value_props", "competitors", "proof_points") and isinstance(parsed, list):
            merged[key] = parsed
        elif key == "discovery_questions" and isinstance(parsed, dict):
            merged[key] = parsed

    return merged


def get_profile_meta(
    workspace_id: str | None = None,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """Read the current product profile along with template_slug and updated_at."""
    eff_ws = workspace_id if workspace_id is not None else _ACTIVE_WORKSPACE_ID.get()
    lookup_ws = eff_ws if eff_ws is not None else _DEFAULT_WORKSPACE_KEY
    target = db_path or get_db_path()
    if not target.exists():
        return {
            "profile": deepcopy(DEFAULT_PROFILE),
            "template_slug": "mera-work",
            "updated_at": None,
        }
    try:
        with get_conn(target) as conn:
            row = row_to_dict(
                conn.execute(
                    "SELECT * FROM product_profiles WHERE workspace_id = ?",
                    (lookup_ws,),
                ).fetchone()
            )
    except Exception:
        return {
            "profile": deepcopy(DEFAULT_PROFILE),
            "template_slug": "mera-work",
            "updated_at": None,
        }

    if not row:
        return {
            "profile": deepcopy(DEFAULT_PROFILE),
            "template_slug": "mera-work",
            "updated_at": None,
        }

    return {
        "profile": _row_to_profile(row),
        "template_slug": row.get("template_slug"),
        "updated_at": row.get("updated_at"),
    }


def get_profile(
    workspace_id: str | None = None,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """Return the active product profile dict (fresh DB read, merged over defaults)."""
    return get_profile_meta(workspace_id=workspace_id, db_path=db_path)["profile"]


def save_profile(
    updates: dict[str, Any],
    workspace_id: str | None = None,
    *,
    template_slug: str | None = "custom",
    db_path: Path | None = None,
) -> dict[str, Any]:
    """Validate partial or full updates, merge with current profile, and persist to DB."""
    if not isinstance(updates, dict):
        raise ValueError("Profile updates must be a JSON object.")

    _check_payload_size(updates)

    unknown = [k for k in updates.keys() if k not in PROFILE_FIELDS]
    if unknown:
        raise ValueError(f"Unknown profile field(s): {', '.join(sorted(unknown))}")

    # Validate every explicitly provided field before merging so e.g. empty product_name fails immediately.
    cleaned_updates: dict[str, Any] = {}
    for k, v in updates.items():
        cleaned_updates[k] = _validate_field_value(k, v)

    eff_ws = workspace_id if workspace_id is not None else _ACTIVE_WORKSPACE_ID.get()
    store_ws = eff_ws if eff_ws is not None else _DEFAULT_WORKSPACE_KEY

    target = db_path or get_db_path()
    init_db(target)

    current = get_profile(workspace_id=store_ws, db_path=target)
    merged = {**current, **cleaned_updates}
    validated = validate_profile(merged)
    ts = now_iso()

    with get_conn(target) as conn:
        conn.execute(
            """
            INSERT INTO product_profiles (
                workspace_id, template_slug, product_name, crm_label, category, one_liner,
                pricing_model, currency, greeting, default_deal_title_tpl,
                value_props, competitors, proof_points, discovery_questions, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(workspace_id) DO UPDATE SET
                template_slug = excluded.template_slug,
                product_name = excluded.product_name,
                crm_label = excluded.crm_label,
                category = excluded.category,
                one_liner = excluded.one_liner,
                pricing_model = excluded.pricing_model,
                currency = excluded.currency,
                greeting = excluded.greeting,
                default_deal_title_tpl = excluded.default_deal_title_tpl,
                value_props = excluded.value_props,
                competitors = excluded.competitors,
                proof_points = excluded.proof_points,
                discovery_questions = excluded.discovery_questions,
                updated_at = excluded.updated_at
            """,
            (
                store_ws,
                template_slug,
                validated["product_name"],
                validated["crm_label"],
                validated["category"],
                validated["one_liner"],
                validated["pricing_model"],
                validated["currency"],
                validated["greeting"],
                validated["default_deal_title_tpl"],
                json.dumps(validated["value_props"], ensure_ascii=False),
                json.dumps(validated["competitors"], ensure_ascii=False),
                json.dumps(validated["proof_points"], ensure_ascii=False),
                json.dumps(validated["discovery_questions"], ensure_ascii=False),
                ts,
            ),
        )

    return validated


def apply_template(
    slug: str,
    workspace_id: str | None = None,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """Apply a built-in vertical template by slug and persist it as the active profile."""
    clean_slug = (slug or "").strip()
    tpl = TEMPLATES.get(clean_slug)
    if tpl is None:
        raise LookupError(f"Unknown product profile template: '{clean_slug}'")
    return save_profile(
        deepcopy(tpl["profile"]),
        workspace_id=workspace_id,
        template_slug=clean_slug,
        db_path=db_path,
    )


def list_templates() -> list[dict[str, Any]]:
    """Return all built-in vertical profile templates."""
    return [deepcopy(tpl) for tpl in TEMPLATES.values()]


def render_template_str(template: str, **kwargs: str) -> str:
    """Safely substitute {key} placeholders without raising on stray braces or unknown keys."""
    result = template
    for key, value in kwargs.items():
        result = result.replace("{" + key + "}", str(value))
    return result


def format_deal_title(company: str, profile: dict[str, Any] | None = None) -> str:
    """Format a default deal title from the profile's default_deal_title_tpl."""
    prof = profile if profile is not None else get_profile()
    tpl = str(prof.get("default_deal_title_tpl") or "{company} — {product_name} Plan")
    product_name = str(prof.get("product_name") or "Product")
    clean_company = (company or "").strip() or "Account"
    return render_template_str(
        tpl,
        company=clean_company,
        product_name=product_name,
        product=product_name,
    )


def self_brand_words(profile: dict[str, Any] | None = None) -> set[str]:
    """Derive lowercase self-brand tokens from the active product_name for exclusion guards."""
    prof = profile if profile is not None else get_profile()
    name = str(prof.get("product_name") or "").strip().lower()
    if not name:
        return set()
    words: set[str] = {name}
    compact = re.sub(r"[\s._-]+", "", name)
    if compact:
        words.add(compact)
    for tok in re.split(r"[\s._-]+", name):
        tok = tok.strip()
        if len(tok) >= 3:
            words.add(tok)
    # Handle common STT phonetic drift for the default Mera.work preset
    if name == "mera.work":
        words.update({"mira", "mirawork"})
    return words


_DOMAIN_STOPWORDS = frozenset(
    {
        "about", "activity", "after", "again", "against", "across", "annual", "automatic", "based",
        "built", "clear", "client", "clients", "cloud", "company", "current", "customer",
        "customers", "daily", "dedicated", "deliver", "delivery", "direct", "directly",
        "driven", "employee", "employees", "every", "exports", "first", "fixed", "flexible",
        "follow", "growing", "guided", "indian", "large", "level", "lightweight", "local",
        "manager", "managers", "manual", "market", "minimal", "monthly", "multi", "office",
        "online", "other", "overhead", "platform", "pricing", "product", "program", "quick",
        "ready", "regional", "reliable", "remote", "repeat", "reporting", "reports", "rollout",
        "sales", "senior", "service", "services", "simple", "single", "small", "software",
        "solution", "solutions", "staff", "standard", "system", "systems", "tailored", "teams",
        "their", "there", "these", "those", "through", "total", "transparent", "under", "unified",
        "using", "value", "visibility", "weekly", "where", "which", "while", "without", "within",
        "workforce", "years",
    }
)


def profile_domain_keywords(profile: dict[str, Any] | None = None) -> list[str]:
    """Extract distinctive lowercase domain keywords from category, one_liner, and value_props."""
    prof = profile if profile is not None else get_profile()
    chunks = [
        str(prof.get("category") or ""),
        str(prof.get("one_liner") or ""),
        *(str(v) for v in (prof.get("value_props") or [])),
    ]
    seen: set[str] = set()
    keywords: list[str] = []
    for text in chunks:
        for tok in re.findall(r"[a-zA-Z]{5,}", text.lower()):
            if tok in _DOMAIN_STOPWORDS or tok in seen:
                continue
            seen.add(tok)
            keywords.append(tok)
    return keywords[:20]
