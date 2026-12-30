"""Conversion prediction engine (GBDT model with heuristic fallback)."""

from __future__ import annotations

import json
try:
    import sqlite3
except ImportError:
    import pysqlite3 as sqlite3  # type: ignore[no-redef]
from pathlib import Path
from typing import Any

import joblib
import numpy as np

from app.config import get_model_path
from app.db import get_conn, now_iso, row_to_dict

INDUSTRY_MAP: dict[str, int] = {
    "trading": 0,
    "manufacturing": 1,
    "retail": 2,
    "interior_design": 3,
    "logistics": 4,
    "it_services": 5,
    "food_processing": 6,
    "healthcare": 7,
}
INDUSTRY_NAMES: dict[int, str] = {v: k.replace("_", " ") for k, v in INDUSTRY_MAP.items()}

SENIORITY_MAP: dict[str, int] = {
    "junior": 0,
    "manager": 1,
    "director": 2,
    "vp": 3,
    "owner": 4,
}
SENIORITY_NAMES: dict[int, str] = {v: k for k, v in SENIORITY_MAP.items()}

SOURCE_MAP: dict[str, int] = {
    "field_visit": 0,
    "referral": 1,
    "inbound": 2,
    "whatsapp": 3,
    "trade_show": 4,
}
SOURCE_NAMES: dict[int, str] = {v: k.replace("_", " ") for k, v in SOURCE_MAP.items()}

STAGE_ORDER: list[str] = [
    "new",
    "contacted",
    "qualified",
    "proposal",
    "negotiation",
    "won",
    "lost",
]

FEATURES: list[str] = [
    "employees",
    "industry_code",
    "seniority_code",
    "amount",
    "stage_at_capture",
    "competitor",
    "touches",
    "reply_latency_hours",
    "decision_maker",
    "source_code",
]

DEFAULT_BASELINES: dict[str, Any] = {
    "employees": 55,
    "industry_code": 1,
    "seniority_code": 2,
    "amount": 45000,
    "stage_at_capture": "qualified",
    "competitor": 0,
    "touches": 3,
    "reply_latency_hours": 16.0,
    "decision_maker": 0,
    "source_code": 0,
}

FALLBACK_WON_DEALS: list[dict[str, Any]] = [
    {
        "deal_id": 1001,
        "title": "Annual Plan",
        "company": "Vardhman Traders",
        "amount": 18000,
        "won": True,
        "features": [16, 0, 4, 18000, 3, 0, 2, 5.0, 1, 0],
    },
    {
        "deal_id": 1002,
        "title": "Field Sales Suite",
        "company": "Kaveri Hardware & Tools",
        "amount": 24000,
        "won": True,
        "features": [28, 2, 4, 24000, 3, 1, 2, 6.5, 1, 1],
    },
    {
        "deal_id": 1003,
        "title": "Team CRM Rollout",
        "company": "Studio Prana Interiors",
        "amount": 35000,
        "won": True,
        "features": [38, 3, 3, 35000, 4, 0, 3, 8.0, 1, 2],
    },
    {
        "deal_id": 1004,
        "title": "Distributor Portal",
        "company": "Deccan Industrial Supply",
        "amount": 60000,
        "won": True,
        "features": [85, 1, 3, 60000, 4, 0, 3, 10.0, 1, 1],
    },
]

_MODEL_CACHE: dict[str, Any] = {"path": None, "mtime": None, "bundle": None}


def load_model_bundle(model_path: Path | None = None) -> dict[str, Any] | None:
    target = model_path or get_model_path()
    if not target.exists():
        return None
    mtime = target.stat().st_mtime
    if _MODEL_CACHE["path"] == str(target) and _MODEL_CACHE["mtime"] == mtime and _MODEL_CACHE["bundle"] is not None:
        return _MODEL_CACHE["bundle"]
    try:
        bundle = joblib.load(target)
        _MODEL_CACHE["path"] = str(target)
        _MODEL_CACHE["mtime"] = mtime
        _MODEL_CACHE["bundle"] = bundle
        return bundle
    except Exception:
        return None


def is_model_loaded(model_path: Path | None = None) -> bool:
    return load_model_bundle(model_path) is not None


def probability_to_tier(prob: float) -> str:
    if prob >= 0.65:
        return "A"
    if prob >= 0.35:
        return "B"
    return "C"


def encode_industry(industry: str | None) -> int:
    if not industry:
        return 0
    norm = industry.strip().lower().replace(" ", "_").replace("-", "_")
    if norm in INDUSTRY_MAP:
        return INDUSTRY_MAP[norm]
    for key, code in INDUSTRY_MAP.items():
        if key in norm or norm in key:
            return code
    return 0


def encode_seniority(seniority: str | None) -> int:
    if not seniority:
        return 2
    norm = seniority.strip().lower()
    if norm in SENIORITY_MAP:
        return SENIORITY_MAP[norm]
    if any(k in norm for k in ("owner", "founder", "partner", "proprietor", "md", "ceo")):
        return 4
    if "vp" in norm or "vice" in norm or "head" in norm:
        return 3
    if "director" in norm or "gm" in norm:
        return 2
    if "manager" in norm or "lead" in norm:
        return 1
    return 0


def encode_source(source: str | None) -> int:
    if not source:
        return 0
    norm = source.strip().lower().replace(" ", "_").replace("-", "_")
    return SOURCE_MAP.get(norm, 0)


def normalize_stage_for_scoring(stage: str | None) -> str:
    if not stage:
        return "qualified"
    s = stage.strip().lower()
    if s in ("new", "contacted", "qualified", "proposal", "negotiation"):
        return s
    if s == "won":
        return "negotiation"
    if s == "lost":
        return "new"
    return "qualified"


def _feature_label(feat: str, val: Any) -> str:
    if feat == "employees":
        n = int(val)
        if n <= 50:
            return "Small company (<=50 staff)"
        if n <= 150:
            return "Mid-sized company (51-150 staff)"
        return "Large organization (>150 staff)"
    if feat == "decision_maker":
        return "Decision-maker engaged" if int(val) == 1 else "Decision-maker not confirmed"
    if feat == "competitor":
        return "Active competitor in deal" if int(val) == 1 else "No active competitor"
    if feat == "stage_at_capture":
        s = str(val)
        if s in ("proposal", "negotiation"):
            return f"Advanced stage ({s})"
        if s == "qualified":
            return "Qualified opportunity"
        return f"Early stage ({s})"
    if feat == "reply_latency_hours":
        h = float(val)
        if h <= 8:
            return "Fast customer response (<8h)"
        if h <= 24:
            return "Same-day reply cadence"
        return "Slow reply turnaround (>24h)"
    if feat == "touches":
        t = int(val)
        if t <= 3:
            return f"Focused momentum ({t} touches)"
        return f"Extended cycle ({t} touches)"
    if feat == "seniority_code":
        c = int(val)
        if c >= 4:
            return "Owner / partner contact"
        if c == 3:
            return "VP-level contact"
        if c == 2:
            return "Director-level contact"
        return "Operational-level contact"
    if feat == "amount":
        amt = int(val)
        if amt <= 30000:
            return f"Fast-approval ticket (INR {amt:,})"
        if amt <= 80000:
            return f"Mid-market ticket (INR {amt:,})"
        return f"Enterprise ticket (INR {amt:,})"
    if feat == "industry_code":
        name = INDUSTRY_NAMES.get(int(val), "general B2B")
        return f"Industry segment ({name})"
    if feat == "source_code":
        name = SOURCE_NAMES.get(int(val), "field")
        return f"Lead source ({name})"
    return feat


def _numeric_vector(row: dict[str, Any]) -> np.ndarray:
    stage_idx = STAGE_ORDER.index(normalize_stage_for_scoring(row.get("stage_at_capture")))
    return np.array(
        [
            float(row["employees"]),
            float(row["industry_code"]),
            float(row["seniority_code"]),
            float(row["amount"]),
            float(stage_idx),
            float(row["competitor"]),
            float(row["touches"]),
            float(row["reply_latency_hours"]),
            float(row["decision_maker"]),
            float(row["source_code"]),
        ],
        dtype=float,
    )


def _workspace_won_reference(
    workspace_id: str,
    exclude_deal_id: int | None = None,
    conn: sqlite3.Connection | None = None,
) -> list[dict[str, Any]]:
    """Load won deals belonging exclusively to workspace_id for similar-deal comparisons."""
    def _query(c: sqlite3.Connection) -> list[dict[str, Any]]:
        rows = c.execute(
            """
            SELECT d.*, c.company AS company, c.employees AS employees,
                   c.industry AS industry, c.seniority AS seniority,
                   c.title AS cust_title, c.source AS cust_source
            FROM deals d
            LEFT JOIN customers c ON c.id = d.customer_id AND c.workspace_id = d.workspace_id
            WHERE d.workspace_id = ? AND (d.won = 1 OR d.stage = 'won')
            ORDER BY d.id DESC
            LIMIT 50
            """,
            (workspace_id,),
        ).fetchall()
        refs: list[dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            if exclude_deal_id is not None and int(d["id"]) == exclude_deal_id:
                continue
            cust_stub = {
                "employees": d.get("employees"),
                "industry": d.get("industry"),
                "seniority": d.get("seniority"),
                "title": d.get("cust_title"),
                "source": d.get("cust_source"),
            }
            feat_row = build_deal_feature_row(d, cust_stub)
            refs.append(
                {
                    "deal_id": int(d["id"]),
                    "title": str(d.get("title") or "Won Deal"),
                    "company": str(d.get("company") or "Account"),
                    "amount": int(d.get("amount") or 0),
                    "won": True,
                    "features": _numeric_vector(feat_row).tolist(),
                }
            )
        return refs

    try:
        if conn is not None:
            return _query(conn)
        with get_conn() as c:
            return _query(c)
    except Exception:
        return []


def _find_similar_won(
    row: dict[str, Any],
    bundle: dict[str, Any] | None,
    exclude_deal_id: int | None = None,
    workspace_id: str | None = None,
    conn: sqlite3.Connection | None = None,
) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    if workspace_id is not None:
        ws_won = _workspace_won_reference(
            workspace_id, exclude_deal_id=exclude_deal_id, conn=conn
        )
        if len(ws_won) >= 3:
            candidates = ws_won
    if not candidates:
        candidates = (bundle or {}).get("won_reference") or FALLBACK_WON_DEALS
    stds = np.array(
        (bundle or {}).get("feature_stds")
        or [60.0, 2.2, 1.3, 45000.0, 1.2, 0.5, 2.2, 14.0, 0.5, 1.4],
        dtype=float,
    )
    stds = np.where(stds <= 1e-6, 1.0, stds)
    target_vec = _numeric_vector(row)

    scored: list[tuple[float, dict[str, Any]]] = []
    for item in candidates:
        if exclude_deal_id is not None and item.get("deal_id") == exclude_deal_id:
            continue
        vec = np.array(item["features"], dtype=float)
        # Weight stage, amount, employees, and decision_maker slightly higher for intuitive matches
        weights = np.array([1.2, 0.8, 0.9, 1.3, 1.1, 0.7, 0.7, 0.6, 1.0, 0.5])
        dist = float(np.linalg.norm(((target_vec - vec) / stds) * weights))
        similarity = round(float(1.0 / (1.0 + 0.35 * dist)), 2)
        scored.append(
            (
                dist,
                {
                    "deal_id": int(item["deal_id"]),
                    "title": str(item["title"]),
                    "company": str(item["company"]),
                    "amount": int(item["amount"]),
                    "won": True,
                    "similarity": similarity,
                },
            )
        )
    scored.sort(key=lambda pair: pair[0])
    return [entry for _, entry in scored[:3]]


def _heuristic_score(
    row: dict[str, Any],
    exclude_deal_id: int | None = None,
    workspace_id: str | None = None,
    conn: sqlite3.Connection | None = None,
) -> dict[str, Any]:
    stage_bonus = {
        "new": -0.18,
        "contacted": -0.10,
        "qualified": 0.02,
        "proposal": 0.14,
        "negotiation": 0.24,
    }
    base = 0.42
    contributions: list[tuple[str, float]] = []

    st = normalize_stage_for_scoring(row["stage_at_capture"])
    s_imp = stage_bonus.get(st, 0.0)
    contributions.append((_feature_label("stage_at_capture", st), s_imp))

    emp_imp = 0.11 if row["employees"] <= 50 else (-0.08 if row["employees"] > 150 else 0.02)
    contributions.append((_feature_label("employees", row["employees"]), emp_imp))

    dm_imp = 0.13 if row["decision_maker"] == 1 else -0.07
    contributions.append((_feature_label("decision_maker", row["decision_maker"]), dm_imp))

    comp_imp = -0.08 if row["competitor"] == 1 else 0.06
    contributions.append((_feature_label("competitor", row["competitor"]), comp_imp))

    touch_imp = 0.06 if row["touches"] <= 3 else -0.06
    contributions.append((_feature_label("touches", row["touches"]), touch_imp))

    amt_imp = 0.04 if row["amount"] <= 40000 else (-0.05 if row["amount"] > 120000 else 0.0)
    contributions.append((_feature_label("amount", row["amount"]), amt_imp))

    prob = float(np.clip(base + sum(v for _, v in contributions), 0.05, 0.95))
    prob = round(prob, 2)
    contributions.sort(key=lambda item: abs(item[1]), reverse=True)
    drivers = [{"label": lbl, "impact": round(val, 3)} for lbl, val in contributions[:3]]
    return {
        "probability": prob,
        "tier": probability_to_tier(prob),
        "drivers": drivers,
        "similar": _find_similar_won(
            row,
            None,
            exclude_deal_id=exclude_deal_id,
            workspace_id=workspace_id,
            conn=conn,
        ),
        "engine": "heuristic",
    }


def score_features(
    raw_features: dict[str, Any],
    exclude_deal_id: int | None = None,
    model_path: Path | None = None,
    workspace_id: str | None = None,
    conn: sqlite3.Connection | None = None,
) -> dict[str, Any]:
    """Score a feature dictionary using GBDT model (or heuristic fallback)."""
    row: dict[str, Any] = {
        "employees": int(raw_features.get("employees") or 35),
        "industry_code": int(raw_features.get("industry_code", 0)),
        "seniority_code": int(raw_features.get("seniority_code", 2)),
        "amount": int(raw_features.get("amount") or 25000),
        "stage_at_capture": normalize_stage_for_scoring(raw_features.get("stage_at_capture")),
        "competitor": 1 if raw_features.get("competitor") else 0,
        "touches": max(1, int(raw_features.get("touches") or 1)),
        "reply_latency_hours": float(raw_features.get("reply_latency_hours") or 12.0),
        "decision_maker": 1 if raw_features.get("decision_maker") else 0,
        "source_code": int(raw_features.get("source_code", 0)),
    }

    bundle = load_model_bundle(model_path)
    if bundle is None or "model" not in bundle:
        return _heuristic_score(
            row,
            exclude_deal_id=exclude_deal_id,
            workspace_id=workspace_id,
            conn=conn,
        )

    model = bundle["model"]
    baselines = {**DEFAULT_BASELINES, **(bundle.get("medians") or {})}

    def _to_row_list(d: dict[str, Any]) -> list[list[Any]]:
        return [[d[f] for f in FEATURES]]

    base_prob = float(model.predict_proba(_to_row_list(row))[0, 1])

    # One-feature-at-a-time delta against neutral/counterfactual reference
    counterfactuals: dict[str, Any] = {
        "employees": 120 if row["employees"] <= 60 else 25,
        "industry_code": baselines["industry_code"],
        "seniority_code": 1 if row["seniority_code"] >= 3 else 4,
        "amount": 95000 if row["amount"] <= 45000 else 22000,
        "stage_at_capture": "contacted" if row["stage_at_capture"] in ("proposal", "negotiation") else "proposal",
        "competitor": 1 - row["competitor"],
        "touches": 6 if row["touches"] <= 3 else 2,
        "reply_latency_hours": 36.0 if row["reply_latency_hours"] <= 14.0 else 5.0,
        "decision_maker": 1 - row["decision_maker"],
        "source_code": baselines["source_code"],
    }

    deltas: list[dict[str, Any]] = []
    for feat in FEATURES:
        alt = dict(row)
        ref_val = baselines.get(feat)
        if alt[feat] == ref_val or feat in ("decision_maker", "competitor"):
            alt[feat] = counterfactuals[feat]
            alt_prob = float(model.predict_proba(_to_row_list(alt))[0, 1])
            # Half the full binary/swing gap represents effect relative to midpoint
            impact = (base_prob - alt_prob) * 0.5
        else:
            alt[feat] = ref_val
            alt_prob = float(model.predict_proba(_to_row_list(alt))[0, 1])
            impact = base_prob - alt_prob
        deltas.append(
            {
                "label": _feature_label(feat, row[feat]),
                "impact": round(float(impact), 3),
            }
        )

    deltas.sort(key=lambda d: abs(d["impact"]), reverse=True)
    top_drivers = deltas[:3]

    prob_rounded = round(float(np.clip(base_prob, 0.01, 0.99)), 2)
    return {
        "probability": prob_rounded,
        "tier": probability_to_tier(prob_rounded),
        "drivers": top_drivers,
        "similar": _find_similar_won(
            row,
            bundle,
            exclude_deal_id=exclude_deal_id,
            workspace_id=workspace_id,
            conn=conn,
        ),
        "engine": "gbdt",
    }


def build_deal_feature_row(
    deal: dict[str, Any],
    customer: dict[str, Any] | None = None,
    signal_overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    cust = customer or {}
    sigs = signal_overrides or {}
    has_comp = bool(sigs.get("competitor") or deal.get("competitor"))
    dm = (
        1
        if (
            sigs.get("decision_maker")
            or deal.get("decision_maker")
            or encode_seniority(cust.get("seniority")) >= 4
        )
        else 0
    )
    return {
        "employees": cust.get("employees") or 35,
        "industry_code": encode_industry(cust.get("industry")),
        "seniority_code": encode_seniority(cust.get("seniority") or cust.get("title")),
        "amount": sigs.get("amount") or deal.get("amount") or 25000,
        "stage_at_capture": sigs.get("stage") or deal.get("stage") or "qualified",
        "competitor": 1 if has_comp else 0,
        "touches": sigs.get("touches") or deal.get("touches") or 1,
        "reply_latency_hours": deal.get("reply_latency_hours") or 9.0,
        "decision_maker": dm,
        "source_code": encode_source(deal.get("source") or cust.get("source")),
    }


def score(
    deal_id: int,
    persist: bool = True,
    conn: sqlite3.Connection | None = None,
    workspace_id: str | None = None,
) -> dict[str, Any]:
    """Score a persisted deal by ID and optionally record in predictions table."""
    def _run(c: sqlite3.Connection) -> dict[str, Any]:
        if workspace_id is not None:
            deal_row = row_to_dict(
                c.execute(
                    "SELECT * FROM deals WHERE id = ? AND workspace_id = ?",
                    (deal_id, workspace_id),
                ).fetchone()
            )
        else:
            deal_row = row_to_dict(
                c.execute("SELECT * FROM deals WHERE id = ?", (deal_id,)).fetchone()
            )
        if not deal_row:
            raise ValueError(f"Deal {deal_id} not found")

        eff_ws = workspace_id if workspace_id is not None else deal_row.get("workspace_id")

        cust_row = None
        if deal_row.get("customer_id"):
            if eff_ws is not None:
                cust_row = row_to_dict(
                    c.execute(
                        "SELECT * FROM customers WHERE id = ? AND workspace_id = ?",
                        (deal_row["customer_id"], eff_ws),
                    ).fetchone()
                )
            else:
                cust_row = row_to_dict(
                    c.execute(
                        "SELECT * FROM customers WHERE id = ?",
                        (deal_row["customer_id"],),
                    ).fetchone()
                )

        # Handle closed deals explicitly while still providing explanatory drivers
        feat_row = build_deal_feature_row(deal_row, cust_row)
        result = score_features(
            feat_row,
            exclude_deal_id=deal_id,
            workspace_id=eff_ws,
            conn=c,
        )
        if deal_row.get("stage") == "won" or deal_row.get("won") == 1:
            result["probability"] = 1.0
            result["tier"] = "A"
        elif deal_row.get("stage") == "lost" or deal_row.get("won") == 0:
            result["probability"] = 0.0
            result["tier"] = "C"

        if persist:
            c.execute(
                """
                INSERT INTO predictions (deal_id, probability, tier, drivers, similar, engine, created_at, workspace_id)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    deal_id,
                    result["probability"],
                    result["tier"],
                    json.dumps(result["drivers"]),
                    json.dumps(result["similar"]),
                    result["engine"],
                    now_iso(),
                    eff_ws,
                ),
            )
        return result

    if conn is not None:
        return _run(conn)
    with get_conn() as c:
        return _run(c)
