"""Unit tests for conversion prediction model (app/predict.py & scripts/train.py)."""

from __future__ import annotations

from pathlib import Path

from app import predict
from scripts.train import train_and_save


def test_model_bundle_loads_with_strong_metrics() -> None:
    bundle = predict.load_model_bundle()
    if bundle is None:
        train_and_save()
        bundle = predict.load_model_bundle()

    assert bundle is not None
    assert "model" in bundle
    assert "features" in bundle
    assert "encoders" in bundle
    assert "metrics" in bundle
    assert bundle["metrics"]["accuracy"] >= 0.70
    assert bundle["metrics"]["roc_auc"] >= 0.70
    assert predict.is_model_loaded() is True


def test_probabilities_bounded_and_drivers_ordered() -> None:
    sample_profiles = [
        {
            "employees": 12,
            "industry_code": 0,
            "seniority_code": 4,
            "amount": 15000,
            "stage_at_capture": "proposal",
            "competitor": 1,
            "touches": 2,
            "reply_latency_hours": 4.5,
            "decision_maker": 1,
            "source_code": 0,
        },
        {
            "employees": 240,
            "industry_code": 1,
            "seniority_code": 0,
            "amount": 185000,
            "stage_at_capture": "new",
            "competitor": 1,
            "touches": 7,
            "reply_latency_hours": 54.0,
            "decision_maker": 0,
            "source_code": 2,
        },
        {
            "employees": 40,
            "industry_code": 3,
            "seniority_code": 4,
            "amount": 25000,
            "stage_at_capture": "negotiation",
            "competitor": 0,
            "touches": 2,
            "reply_latency_hours": 3.0,
            "decision_maker": 1,
            "source_code": 1,
        },
    ]

    probs: list[float] = []
    for prof in sample_profiles:
        res = predict.score_features(prof)
        prob = res["probability"]
        probs.append(prob)

        assert res["engine"] == "gbdt"
        assert 0.0 <= prob <= 1.0
        assert res["tier"] in ("A", "B", "C")

        drivers = res["drivers"]
        assert len(drivers) == 3
        magnitudes = [abs(d["impact"]) for d in drivers]
        assert magnitudes == sorted(magnitudes, reverse=True), f"Drivers not ordered by abs impact: {drivers}"
        for d in drivers:
            assert isinstance(d["label"], str) and len(d["label"]) > 3

        similar = res["similar"]
        assert len(similar) == 3
        for s in similar:
            assert s["won"] is True
            assert 0.0 < s["similarity"] <= 1.0
            assert s["amount"] > 0

    # High-intent small owner deal should score materially higher than cold large enterprise deal
    assert probs[2] > probs[1]
    assert probs[0] > probs[1]


def test_heuristic_fallback_when_model_missing(tmp_path: Path) -> None:
    missing_model = tmp_path / "nonexistent_model.joblib"
    res = predict.score_features(
        {
            "employees": 20,
            "amount": 15000,
            "stage_at_capture": "proposal",
            "competitor": 0,
            "touches": 2,
            "decision_maker": 1,
        },
        model_path=missing_model,
    )
    assert res["engine"] == "heuristic"
    assert 0.0 <= res["probability"] <= 1.0
    assert res["tier"] in ("A", "B", "C")
    assert len(res["drivers"]) == 3
    mags = [abs(d["impact"]) for d in res["drivers"]]
    assert mags == sorted(mags, reverse=True)
