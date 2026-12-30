"""Tests for Workspace Product Profile CRUD, templates, validation, and zero-leak isolation."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.main import app
from scripts.seed import seed_db
from scripts.train import train_and_save
from tests.auth_support import authenticate


SOLARGRID_PROFILE: dict[str, Any] = {
    "product_name": "SolarGrid EPC",
    "crm_label": "SolarCRM",
    "category": "rooftop solar EPC — commercial and industrial solar installations",
    "one_liner": "Turnkey commercial rooftop solar EPC with guaranteed kWh generation SLAs.",
    "pricing_model": "turnkey capex or OPEX PPA, typically ₹20 lakh–₹2 crore per plant",
    "currency": "INR",
    "greeting": "Ready to prep your SolarGrid EPC pitch and update SolarCRM.",
    "default_deal_title_tpl": "{company} — {product_name} Project",
    "value_props": [
        "3.5-year typical payback on commercial rooftop solar plants",
        "Tier-1 mono-PERC panels and string inverters with 25-year output warranty",
        "Zero-downtime structural installation and DISCOM net-metering clearance",
        "Live SCADA generation telemetry with proactive O&M alerts",
    ],
    "competitors": [
        "Tata Power Solar",
        "Fourth Partner Energy",
        "CleanMax",
        "Amplus Solar",
    ],
    "proof_points": [
        {
            "industry": "manufacturing",
            "headline": "Commissioned 1.5 MW rooftop solar plant across two Pune factory sheds",
            "metric": "Cut monthly grid power bills by 38%",
        },
        {
            "industry": "logistics",
            "headline": "Delivered 800 kW warehouse solar EPC with DISCOM net-metering in 9 weeks",
            "metric": "3.2-year payback achieved",
        },
    ],
    "discovery_questions": {
        "customer": "Which industrial plant or company are you preparing to pitch SolarGrid EPC to?",
        "decision_maker": "Has {customer} confirmed who signs off on the {product} capex at {company}?",
        "budget": "What capex {currency} budget has {company} planned for {product}?",
        "amount": "What total EPC contract value does that work out to for {company}?",
        "employees": "What rooftop area or sanctioned load does {company} have for {product}?",
        "timeline": "When does {customer} want {product} commissioned at {company}?",
        "competitor": "Is {company} comparing any other solar EPC vendor alongside {product}?",
        "pain": "What power-cost or reliability challenge pushed {company} to explore {product}?",
        "next_step": "What next step — site survey or load analysis — moves {company} forward?",
    },
}


@pytest.fixture(scope="session", autouse=True)
def ensure_trained_model() -> None:
    train_and_save()


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    db_file = tmp_path / "test_profile_seeded.db"
    monkeypatch.setenv("DB_PATH", str(db_file))
    monkeypatch.setenv("AUTO_SEED", "0")
    monkeypatch.delenv("SARVAM_API_KEY", raising=False)
    monkeypatch.delenv("STT_API_KEY", raising=False)
    monkeypatch.delenv("FALLBACK_API_KEY", raising=False)
    monkeypatch.delenv("APOLLO_API_KEY", raising=False)
    seed_db(db_path=db_file)
    with TestClient(app) as tc:
        authenticate(tc)
        yield tc


@pytest.fixture()
def fresh_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    """Clean, unseeded DB (no Mera.work sample CRM rows) for strict zero-leak checks."""
    db_file = tmp_path / "test_profile_fresh.db"
    monkeypatch.setenv("DB_PATH", str(db_file))
    monkeypatch.setenv("AUTO_SEED", "0")
    monkeypatch.delenv("SARVAM_API_KEY", raising=False)
    monkeypatch.delenv("STT_API_KEY", raising=False)
    monkeypatch.delenv("FALLBACK_API_KEY", raising=False)
    monkeypatch.delenv("APOLLO_API_KEY", raising=False)
    with TestClient(app) as tc:
        authenticate(tc)
        yield tc


def _assert_no_mera_leak(payload: Any, *, check_monitoring: bool = True) -> None:
    blob = json.dumps(payload, ensure_ascii=False).lower()
    assert "mera" not in blob, f"Found unexpected 'mera' leak in response: {blob[:400]}"
    if check_monitoring:
        assert "employee monitoring" not in blob, f"Found 'employee monitoring' leak: {blob[:400]}"
        assert "attendance" not in blob, f"Found 'attendance' leak: {blob[:400]}"


# 1. Default profile & templates on a fresh DB
def test_default_profile_and_templates_on_fresh_db(fresh_client: TestClient) -> None:
    resp = fresh_client.get("/api/profile")
    assert resp.status_code == 200
    body = resp.json()
    assert body["template_slug"] == "mera-work"
    prof = body["profile"]
    assert prof["product_name"] == "Mera.work"
    assert prof["crm_label"] == "MeraCRM"
    assert len(prof["competitors"]) >= 5
    assert len(prof["value_props"]) >= 4

    tpl_resp = fresh_client.get("/api/profile/templates")
    assert tpl_resp.status_code == 200
    templates = tpl_resp.json()["templates"]
    assert len(templates) >= 4
    slugs = {t["slug"] for t in templates}
    assert {"mera-work", "b2b-saas", "distribution", "services"}.issubset(slugs)
    for t in templates:
        assert t["name"] and t["description"]
        assert t["profile"]["product_name"]
        assert t["profile"]["category"]
        assert t["profile"]["value_props"]
        assert t["profile"]["competitors"]
        assert t["profile"]["discovery_questions"]


# 2. PUT /api/profile persists a non-Mera product
def test_put_profile_persists_non_mera_product(client: TestClient) -> None:
    put_resp = client.put("/api/profile", json=SOLARGRID_PROFILE)
    assert put_resp.status_code == 200
    saved = put_resp.json()["profile"]
    assert saved["product_name"] == "SolarGrid EPC"
    assert saved["crm_label"] == "SolarCRM"
    assert "rooftop solar EPC" in saved["category"]
    assert saved["competitors"] == SOLARGRID_PROFILE["competitors"]
    assert saved["value_props"] == SOLARGRID_PROFILE["value_props"]

    get_resp = client.get("/api/profile")
    assert get_resp.status_code == 200
    assert get_resp.json()["profile"] == saved


# 3. Validation rules
def test_profile_validation_rejects_bad_inputs(client: TestClient) -> None:
    r_empty = client.put("/api/profile", json={"product_name": ""})
    assert r_empty.status_code == 400

    r_whitespace = client.put("/api/profile", json={"product_name": "   "})
    assert r_whitespace.status_code == 400

    r_tpl = client.put("/api/profile", json={"default_deal_title_tpl": "Static Deal Title"})
    assert r_tpl.status_code == 400

    r_unknown = client.put("/api/profile", json={"unknown_key": "nope"})
    assert r_unknown.status_code == 400

    r_too_many = client.put("/api/profile", json={"competitors": [f"Comp {i}" for i in range(26)]})
    assert r_too_many.status_code == 400

    r_bad_proof = client.put("/api/profile", json={"proof_points": [{"industry": "solar"}]})
    assert r_bad_proof.status_code == 400


# 4. Apply template (valid, unknown -> 404, missing -> 400)
def test_apply_template_switches_and_handles_errors(client: TestClient) -> None:
    res = client.post("/api/profile/apply-template", json={"slug": "b2b-saas"})
    assert res.status_code == 200
    body = res.json()
    assert body["template_slug"] == "b2b-saas"
    assert body["profile"]["product_name"] != "Mera.work"
    assert body["profile"]["crm_label"] != "MeraCRM"

    fetched = client.get("/api/profile").json()
    assert fetched["template_slug"] == "b2b-saas"
    assert fetched["profile"]["product_name"] == body["profile"]["product_name"]

    r_404 = client.post("/api/profile/apply-template", json={"slug": "does-not-exist"})
    assert r_404.status_code == 404

    r_missing = client.post("/api/profile/apply-template", json={})
    assert r_missing.status_code == 400

    r_blank = client.post("/api/profile/apply-template", json={"slug": "   "})
    assert r_blank.status_code == 400


# 5. End-to-end no-leak test with SolarGrid EPC profile (local rule engine)
def test_no_mera_leak_across_note_coach_crm_and_deals(fresh_client: TestClient) -> None:
    put_resp = fresh_client.put("/api/profile", json=SOLARGRID_PROFILE)
    assert put_resp.status_code == 200

    # 5a. POST /api/note
    note_resp = fresh_client.post(
        "/api/note",
        json={
            "transcript": (
                "Had a call with Tata Power about a 2 MW rooftop plant, "
                "budget 45 lakh, they want it live in March."
            ),
            "rep": "Priya",
        },
    )
    assert note_resp.status_code == 200
    note_body = note_resp.json()
    _assert_no_mera_leak(note_body)
    plan_id = note_body["plan"]["id"]

    # Confirm plan -> created deal title uses the new product and GET /api/deals has no 'mera'
    confirm_resp = fresh_client.post(f"/api/plans/{plan_id}/confirm", json={})
    assert confirm_resp.status_code == 200
    receipt = confirm_resp.json()
    _assert_no_mera_leak(receipt)
    deal_id = receipt["deal_id"]
    customer_id = receipt["customer_id"]

    deals_resp = fresh_client.get("/api/deals")
    assert deals_resp.status_code == 200
    deals = deals_resp.json()
    _assert_no_mera_leak(deals)
    created_deal = next((d for d in deals if d["id"] == deal_id), None)
    assert created_deal is not None
    assert "SolarGrid EPC" in created_deal["title"]

    # 5b. POST /api/coach/start (blank + customer-linked) and /reply
    blank_start = fresh_client.post("/api/coach/start", json={"rep": "Priya"})
    assert blank_start.status_code == 200
    blank_body = blank_start.json()
    _assert_no_mera_leak(blank_body)
    assert "SolarGrid EPC" in json.dumps(blank_body)

    start_resp = fresh_client.post(
        "/api/coach/start",
        json={"customer_id": customer_id, "rep": "Priya"},
    )
    assert start_resp.status_code == 200
    start_body = start_resp.json()
    _assert_no_mera_leak(start_body)
    assert "SolarGrid EPC" in (start_body.get("next_question") or "") or "SolarGrid EPC" in (
        (start_body.get("notes") or {}).get("opening_line") or ""
    )

    sid = start_body["session_id"]
    reply_resp = fresh_client.post(
        f"/api/coach/{sid}/reply",
        json={"message": "Budget is 45 lakh and the timeline is March"},
    )
    assert reply_resp.status_code == 200
    reply_body = reply_resp.json()
    _assert_no_mera_leak(reply_body)

    # Also verify deal prep has zero leak
    prep_resp = fresh_client.post(f"/api/deals/{deal_id}/prep")
    assert prep_resp.status_code == 200
    prep_body = prep_resp.json()
    _assert_no_mera_leak(prep_body)
    assert "SolarGrid EPC" in json.dumps(prep_body)

    # 5c. GET /api/crm/overview -> crm_name is SolarCRM, zero 'mera'
    crm_resp = fresh_client.get("/api/crm/overview")
    assert crm_resp.status_code == 200
    crm_body = crm_resp.json()
    assert crm_body["crm_name"] == "SolarCRM"
    _assert_no_mera_leak(crm_body)


# 6. Switching back restores Mera.work / MeraCRM
def test_apply_mera_work_template_restores_defaults(client: TestClient) -> None:
    assert client.put("/api/profile", json=SOLARGRID_PROFILE).status_code == 200
    assert client.get("/api/profile").json()["profile"]["product_name"] == "SolarGrid EPC"

    restore = client.post("/api/profile/apply-template", json={"slug": "mera-work"})
    assert restore.status_code == 200
    body = restore.json()
    assert body["template_slug"] == "mera-work"
    assert body["profile"]["product_name"] == "Mera.work"
    assert body["profile"]["crm_label"] == "MeraCRM"

    crm = client.get("/api/crm/overview").json()
    assert crm["crm_name"] == "MeraCRM"


# 7. PUT /api/profile is partial-safe
def test_put_profile_partial_update_preserves_other_fields(client: TestClient) -> None:
    assert client.put("/api/profile", json=SOLARGRID_PROFILE).status_code == 200
    before = client.get("/api/profile").json()["profile"]

    partial = client.put("/api/profile", json={"product_name": "SunPeak Solar"})
    assert partial.status_code == 200
    after = partial.json()["profile"]

    assert after["product_name"] == "SunPeak Solar"
    for key in (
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
    ):
        assert after[key] == before[key], f"Partial update unexpectedly changed '{key}'"
