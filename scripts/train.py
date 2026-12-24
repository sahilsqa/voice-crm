"""Train GradientBoostingClassifier on data/history_deals.csv -> app/model.joblib."""

from __future__ import annotations

import csv
import json
import sys
from pathlib import Path
from typing import Any

import joblib
import numpy as np
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import GradientBoostingClassifier
from sklearn.metrics import accuracy_score, roc_auc_score
from sklearn.model_selection import StratifiedKFold, cross_val_predict
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OrdinalEncoder

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import get_history_deals_path, get_model_path, get_seed_customers_path
from app.predict import (
    FEATURES,
    INDUSTRY_MAP,
    SENIORITY_MAP,
    SOURCE_MAP,
    STAGE_ORDER,
)
from scripts.make_data import generate_all

REFERENCE_COMPANIES = [
    ("Vardhman Traders", "Annual Field Plan"),
    ("Kaveri Hardware & Tools", "Distributor CRM Pack"),
    ("Studio Prana Interiors", "Design Team Suite"),
    ("Deccan Industrial Supply", "Field Visit Copilot"),
    ("Shivalik Fasteners", "Sales Team Annual"),
    ("Annapurna Agro Processors", "Territory Voice CRM"),
    ("Meenakshi Electricals", "Dealer Network Plan"),
    ("Saraswati Packaging", "B2B Quote Tracker"),
    ("navbharat Medico", "Medical Rep Copilot"),
    ("Godavari Cold Logistics", "Fleet Sales Plan"),
    ("Rajputana Steel Mart", "Annual Team Plan"),
    (" Nilgiri Spice Co", "Distributor Rollout"),
]


def train_and_save(
    csv_path: Path | None = None,
    customers_path: Path | None = None,
    model_path: Path | None = None,
) -> dict[str, Any]:
    d_path = csv_path or get_history_deals_path()
    c_path = customers_path or get_seed_customers_path()
    m_path = model_path or get_model_path()

    if not d_path.exists() or not c_path.exists():
        generate_all(customers_path=c_path, deals_csv_path=d_path)

    X_rows: list[list[Any]] = []
    numeric_matrix: list[list[float]] = []
    y_list: list[int] = []
    raw_dicts: list[dict[str, Any]] = []

    with d_path.open("r", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            parsed = {
                "employees": int(row["employees"]),
                "industry_code": int(row["industry_code"]),
                "seniority_code": int(row["seniority_code"]),
                "amount": int(row["amount"]),
                "stage_at_capture": row["stage_at_capture"].strip(),
                "competitor": int(row["competitor"]),
                "touches": int(row["touches"]),
                "reply_latency_hours": float(row["reply_latency_hours"]),
                "decision_maker": int(row["decision_maker"]),
                "source_code": int(row["source_code"]),
                "won": int(row["won"]),
            }
            raw_dicts.append(parsed)
            X_rows.append([parsed[col] for col in FEATURES])
            stage_num = float(STAGE_ORDER.index(parsed["stage_at_capture"]))
            numeric_matrix.append(
                [
                    float(parsed["employees"]),
                    float(parsed["industry_code"]),
                    float(parsed["seniority_code"]),
                    float(parsed["amount"]),
                    stage_num,
                    float(parsed["competitor"]),
                    float(parsed["touches"]),
                    float(parsed["reply_latency_hours"]),
                    float(parsed["decision_maker"]),
                    float(parsed["source_code"]),
                ]
            )
            y_list.append(parsed["won"])

    y = np.array(y_list, dtype=int)
    num_arr = np.array(numeric_matrix, dtype=float)

    preprocessor = ColumnTransformer(
        transformers=[
            (
                "stage_ord",
                OrdinalEncoder(
                    categories=[STAGE_ORDER],
                    handle_unknown="use_encoded_value",
                    unknown_value=-1,
                ),
                [FEATURES.index("stage_at_capture")],
            )
        ],
        remainder="passthrough",
    )

    pipeline = Pipeline(
        steps=[
            ("prep", preprocessor),
            (
                "gbdt",
                GradientBoostingClassifier(
                    n_estimators=120,
                    learning_rate=0.05,
                    max_depth=3,
                    subsample=0.85,
                    random_state=42,
                ),
            ),
        ]
    )

    cv = StratifiedKFold(n_splits=5, shuffle=True, random_state=42)
    oof_probs = cross_val_predict(pipeline, X_rows, y, cv=cv, method="predict_proba")[:, 1]
    oof_preds = (oof_probs >= 0.5).astype(int)
    acc = float(accuracy_score(y, oof_preds))
    auc = float(roc_auc_score(y, oof_probs))

    pipeline.fit(X_rows, y)

    # Compute baselines and won reference records for similarity search
    stages_counts: dict[str, int] = {}
    for r in raw_dicts:
        stages_counts[r["stage_at_capture"]] = stages_counts.get(r["stage_at_capture"], 0) + 1
    median_stage = max(stages_counts.items(), key=lambda kv: kv[1])[0]

    medians = {
        "employees": int(np.median(num_arr[:, 0])),
        "industry_code": int(np.median(num_arr[:, 1])),
        "seniority_code": int(np.median(num_arr[:, 2])),
        "amount": int(np.median(num_arr[:, 3])),
        "stage_at_capture": median_stage,
        "competitor": int(np.median(num_arr[:, 5])),
        "touches": int(np.median(num_arr[:, 6])),
        "reply_latency_hours": round(float(np.median(num_arr[:, 7])), 1),
        "decision_maker": int(np.median(num_arr[:, 8])),
        "source_code": int(np.median(num_arr[:, 9])),
    }
    feature_stds = [round(float(s), 4) for s in np.std(num_arr, axis=0)]

    seed_companies: list[str] = []
    if c_path.exists():
        try:
            customers_data = json.loads(c_path.read_text(encoding="utf-8"))
            seed_companies = [c["company"] for c in customers_data if c.get("company")]
        except Exception:
            seed_companies = []

    won_reference: list[dict[str, Any]] = []
    won_idx = 0
    for idx, (r, vec) in enumerate(zip(raw_dicts, numeric_matrix), start=1):
        if r["won"] != 1:
            continue
        comp_pair = REFERENCE_COMPANIES[won_idx % len(REFERENCE_COMPANIES)]
        company_name = comp_pair[0].strip()
        if won_idx >= len(REFERENCE_COMPANIES) and seed_companies:
            company_name = seed_companies[won_idx % len(seed_companies)]
        title = comp_pair[1]
        won_reference.append(
            {
                "deal_id": 1000 + idx,
                "title": title,
                "company": company_name,
                "amount": r["amount"],
                "won": True,
                "features": vec,
            }
        )
        won_idx += 1

    bundle = {
        "model": pipeline,
        "features": FEATURES,
        "encoders": {
            "industry": INDUSTRY_MAP,
            "seniority": SENIORITY_MAP,
            "source": SOURCE_MAP,
            "stage": {s: i for i, s in enumerate(STAGE_ORDER)},
        },
        "metrics": {
            "accuracy": round(acc, 4),
            "roc_auc": round(auc, 4),
            "n_samples": len(raw_dicts),
            "win_rate": round(float(np.mean(y)), 4),
        },
        "medians": medians,
        "feature_stds": feature_stds,
        "won_reference": won_reference,
    }

    m_path.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(bundle, m_path)
    return bundle["metrics"]


if __name__ == "__main__":
    metrics = train_and_save()
    print(
        f"Trained GBDT model on {metrics['n_samples']} deals "
        f"(win_rate={metrics['win_rate']:.2%}) -> "
        f"Accuracy: {metrics['accuracy']:.4f} | ROC-AUC: {metrics['roc_auc']:.4f}"
    )
