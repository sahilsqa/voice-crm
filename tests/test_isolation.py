"""Multi-tenant workspace data isolation tests (Slice 3)."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import coach, db
from app.main import app
from scripts.seed import seed_db
from tests.auth_support import authenticate


@pytest.fixture()
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Set up a seeded DB with no external LLM keys and return the DB path."""
    db_file = tmp_path / "isolation.db"
    monkeypatch.setenv("DB_PATH", str(db_file))
    monkeypatch.setenv("AUTO_SEED", "0")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    seed_db(db_path=db_file)
    return db_file


def _make_client_pair():
    """Create two separate authenticated TestClients in two distinct workspaces."""
    client_a = TestClient(app)
    auth_a = authenticate(
        client_a,
        email="alice@alpha.local",
        password="alpha-password-123",
        name="Alice Menon",
        workspace_name="Alpha Sales",
    )

    client_b = TestClient(app)
    auth_b = authenticate(
        client_b,
        email="bob@beta.local",
        password="beta-password-123",
        name="Bob Kapoor",
        workspace_name="Beta Corp",
    )

    return client_a, auth_a, client_b, auth_b


def test_separate_workspaces_do_not_see_each_others_data(isolated_env: Path):
    client_a, auth_a, client_b, auth_b = _make_client_pair()

    # Workspace A (first signup) claims seeded data + creates a new deal via note -> confirm
    r_note = client_a.post(
        "/api/note",
        json={
            "transcript": (
                "Met Vikram Shah at Zenith Fabrics in Surat, 350 employees, "
                "budget 9 lakh, evaluating Keka, send proposal on Friday."
            ),
        },
    )
    assert r_note.status_code == 200, r_note.text
    plan_id = r_note.json()["plan"]["id"]
    r_confirm = client_a.post(f"/api/plans/{plan_id}/confirm", json={})
    assert r_confirm.status_code == 200, r_confirm.text

    # Workspace A starts a coach session and exchanges a turn
    r_start = client_a.post("/api/coach/start", json={})
    assert r_start.status_code == 200, r_start.text
    a_sid = r_start.json()["session_id"]
    r_rep = client_a.post(
        f"/api/coach/{a_sid}/reply",
        json={"message": "We spoke with Sunita Rao at Delta Motors about 200 employees and pricing."},
    )
    assert r_rep.status_code == 200, r_rep.text

    # Workspace A sees seeded + newly created data
    assert len(client_a.get("/api/deals").json()) >= 1
    assert len(client_a.get("/api/customers").json()) >= 1
    assert len(client_a.get("/api/coach").json()) >= 1

    # Workspace B sees NONE of A's rows across every listing / aggregate endpoint
    b_deals = client_b.get("/api/deals")
    assert b_deals.status_code == 200
    assert b_deals.json() == []

    b_customers = client_b.get("/api/customers")
    assert b_customers.status_code == 200
    assert b_customers.json() == []

    b_overview = client_b.get("/api/crm/overview")
    assert b_overview.status_code == 200
    ov = b_overview.json()
    assert ov["customers"] == []
    assert ov["deals"] == []
    assert ov["activities"] == []
    assert ov["notes"] == []
    assert ov["events"] == []
    assert ov["voice_captures"] == []
    assert ov["summary"]["customers"] == 0
    assert ov["summary"]["deals"] == 0
    assert ov["summary"]["notes"] == 0

    b_dash = client_b.get("/api/dashboard")
    assert b_dash.status_code == 200
    dash = b_dash.json()
    assert dash["hot_deals"] == []
    assert dash["meetings"] == []
    assert dash["activities"] == []
    assert dash["recent_captures"] == []
    assert dash["all_meetings_count"] == 0
    assert dash["kpis"]["active_deals"] == 0
    assert dash["kpis"]["total_customers"] == 0
    assert dash["kpis"]["notes_created"] == 0
    assert dash["kpis"]["open_pipeline_inr"] == 0

    b_stats = client_b.get("/api/stats")
    assert b_stats.status_code == 200
    st = b_stats.json()
    assert st["notes_created"] == 0
    assert st["deals_touched"] == 0
    assert st["minutes_saved"] == 0.0

    b_coach = client_b.get("/api/coach")
    assert b_coach.status_code == 200
    assert b_coach.json() == []

    assert auth_a["workspace"]["id"] != auth_b["workspace"]["id"]


def test_cross_tenant_ids_return_404(isolated_env: Path):
    client_a, _auth_a, client_b, _auth_b = _make_client_pair()

    # Grab an existing deal, customer, and activity in Workspace A
    a_deals = client_a.get("/api/deals").json()
    assert a_deals
    a_deal_id = a_deals[0]["id"]
    a_customer_id = a_deals[0]["customer_id"]

    a_overview = client_a.get("/api/crm/overview").json()
    a_activity_id = a_overview["activities"][0]["id"] if a_overview["activities"] else None

    # Create a pending plan in Workspace A (not yet confirmed)
    r_pending = client_a.post(
        "/api/note",
        json={"transcript": "Spoke to Kiran Joshi at Nova Logistics, 180 staff, budget 6 lakh, follow up tomorrow."},
    )
    assert r_pending.status_code == 200, r_pending.text
    a_plan_id = r_pending.json()["plan"]["id"]

    # Create a coach session in Workspace A
    r_start = client_a.post(
        "/api/coach/start",
        json={"customer_id": a_customer_id},
    )
    assert r_start.status_code == 200, r_start.text
    a_sid = r_start.json()["session_id"]

    # Every cross-tenant ID request from Workspace B must return 404 (never 200, never 500)
    checks = [
        client_b.get(f"/api/deals/{a_deal_id}"),
        client_b.post(f"/api/deals/{a_deal_id}/predict"),
        client_b.post(f"/api/deals/{a_deal_id}/prep"),
        client_b.get(f"/api/coach/{a_sid}"),
        client_b.post(f"/api/coach/{a_sid}/reply", json={"message": "Any update?"}),
        client_b.post(f"/api/coach/{a_sid}/reply/stream", json={"message": "Any update?"}),
        client_b.post(
            f"/api/coach/{a_sid}/schedule",
            json={"title": "Follow-up", "start": "2026-12-31T10:00:00"},
        ),
        client_b.post(f"/api/coach/{a_sid}/save-note"),
        client_b.post(f"/api/coach/{a_sid}/sync-crm"),
        client_b.post(f"/api/plans/{a_plan_id}/confirm", json={}),
        client_b.post(f"/api/plans/{a_plan_id}/cancel"),
        client_b.post(f"/api/plans/{a_plan_id}/prep"),
        client_b.post("/api/coach/start", json={"customer_id": a_customer_id}),
        client_b.post(
            "/api/meetings",
            json={"title": "Hijack", "start": "2026-12-31T11:00:00", "deal_id": a_deal_id},
        ),
        client_b.post(
            "/api/meetings",
            json={"title": "Hijack cust", "start": "2026-12-31T11:30:00", "customer_id": a_customer_id},
        ),
    ]
    if a_activity_id is not None:
        checks.append(client_b.patch(f"/api/activities/{a_activity_id}", json={"status": "done"}))

    for resp in checks:
        assert resp.status_code == 404, f"{resp.request.method} {resp.request.url} -> {resp.status_code}: {resp.text}"


def test_profiles_are_per_workspace(isolated_env: Path):
    client_a, _auth_a, client_b, _auth_b = _make_client_pair()

    # Workspace A configures a completely non-Mera product profile
    r_put = client_a.put(
        "/api/profile",
        json={
            "product_name": "SolarGrid EPC",
            "crm_label": "SolarCRM",
            "category": "Commercial rooftop solar EPC",
            "one_liner": "Turnkey industrial rooftop solar installations with 4-year payback",
            "currency": "USD",
            "competitors": ["Tata Power Solar", "CleanMax"],
        },
    )
    assert r_put.status_code == 200, r_put.text
    assert r_put.json()["profile"]["product_name"] == "SolarGrid EPC"

    # Workspace B still gets the default Mera.work profile
    b_prof = client_b.get("/api/profile")
    assert b_prof.status_code == 200
    assert b_prof.json()["profile"]["product_name"] == "Mera.work"
    assert b_prof.json()["profile"]["crm_label"] == "MeraCRM"
    assert b_prof.json()["template_slug"] == "mera-work"

    b_me = client_b.get("/api/me")
    assert b_me.status_code == 200
    assert b_me.json()["profile"]["product_name"] == "Mera.work"

    # Workspace B applies a template — must NOT affect Workspace A
    r_tpl = client_b.post("/api/profile/apply-template", json={"slug": "b2b-saas"})
    assert r_tpl.status_code == 200, r_tpl.text
    assert r_tpl.json()["template_slug"] == "b2b-saas"
    assert r_tpl.json()["profile"]["product_name"] != "SolarGrid EPC"

    a_prof_after = client_a.get("/api/profile")
    assert a_prof_after.status_code == 200
    assert a_prof_after.json()["profile"]["product_name"] == "SolarGrid EPC"
    assert a_prof_after.json()["profile"]["crm_label"] == "SolarCRM"
    assert a_prof_after.json()["profile"]["currency"] == "USD"

    # Profile propagation: CRM overview and newly created deal titles use each workspace's own profile
    assert client_a.get("/api/crm/overview").json()["crm_name"] == "SolarCRM"
    assert client_b.get("/api/crm/overview").json()["crm_name"] == r_tpl.json()["profile"]["crm_label"]
    r_deal_a = client_a.post(
        "/api/prospects",
        json={"name": "Ritu Verma", "company": "SunPeak Mills", "amount": 120000},
    )
    assert r_deal_a.status_code == 200, r_deal_a.text
    assert "SolarGrid EPC" in r_deal_a.json()["deal"]["title"]
    assert r_deal_a.json()["deal"]["currency"] == "USD"


def test_own_data_counts_and_rep_defaults_and_two_way_isolation(isolated_env: Path):
    client_a, auth_a, client_b, auth_b = _make_client_pair()

    # Record Workspace A's initial seeded counts
    a_deals_before = client_a.get("/api/deals").json()
    a_customers_before = client_a.get("/api/customers").json()
    a_overview_before = client_a.get("/api/crm/overview").json()
    a_stats_before = client_a.get("/api/stats").json()
    assert len(a_deals_before) > 0
    assert len(a_customers_before) > 0
    assert a_overview_before["summary"]["deals"] == len(a_deals_before)
    assert a_stats_before["notes_created"] == a_overview_before["summary"]["notes"]

    # Workspace B creates its own prospect, deal, and coach session (omitting rep -> defaults to Bob Kapoor)
    r_pros = client_b.post(
        "/api/prospects",
        json={
            "name": "Meera Iyer",
            "company": "Beta Textiles",
            "amount": 450000,
            "stage": "qualified",
            "notes": "Initial intro call done.",
        },
    )
    assert r_pros.status_code == 200, r_pros.text
    b_cust_id = r_pros.json()["customer"]["id"]
    b_deal_id = r_pros.json()["deal"]["id"]

    r_b_coach = client_b.post("/api/coach/start", json={"customer_id": b_cust_id})
    assert r_b_coach.status_code == 200, r_b_coach.text
    b_sid = r_b_coach.json()["session_id"]
    assert r_b_coach.json()["rep"] == "Bob Kapoor"

    # Explicit rep="Priya" is still honoured
    r_explicit_rep = client_b.post(
        "/api/coach/start",
        json={"customer_id": b_cust_id, "rep": "Priya"},
    )
    assert r_explicit_rep.status_code == 200, r_explicit_rep.text
    assert r_explicit_rep.json()["rep"] == "Priya"

    # Workspace B sees ONLY its own rows with accurate counts
    b_deals = client_b.get("/api/deals").json()
    b_customers = client_b.get("/api/customers").json()
    b_overview = client_b.get("/api/crm/overview").json()
    b_dash = client_b.get("/api/dashboard").json()
    assert len(b_deals) == 1
    assert b_deals[0]["id"] == b_deal_id
    assert len(b_customers) == 1
    assert b_customers[0]["id"] == b_cust_id
    assert b_overview["summary"]["customers"] == 1
    assert b_overview["summary"]["deals"] == 1
    assert b_overview["summary"]["notes"] == 1
    assert b_dash["kpis"]["active_deals"] == 1
    assert b_dash["kpis"]["open_pipeline_inr"] == 450000

    # Workspace A's counts did NOT change and A gets 404 on B's IDs
    a_deals_after = client_a.get("/api/deals").json()
    a_overview_after = client_a.get("/api/crm/overview").json()
    assert len(a_deals_after) == len(a_deals_before)
    assert a_overview_after["summary"]["customers"] == a_overview_before["summary"]["customers"]
    assert client_a.get(f"/api/deals/{b_deal_id}").status_code == 404
    assert client_a.get(f"/api/coach/{b_sid}").status_code == 404

    # Unit-level check: coach.get_session rejects another workspace's session with LookupError
    a_ws_id = auth_a["workspace"]["id"]
    b_ws_id = auth_b["workspace"]["id"]

    r_a_sess = client_a.post("/api/coach/start", json={})
    assert r_a_sess.status_code == 200
    a_sid = r_a_sess.json()["session_id"]

    with pytest.raises(LookupError):
        coach.get_session(a_sid, workspace_id=b_ws_id)

    a_sess = coach.get_session(a_sid, workspace_id=a_ws_id)
    assert a_sess["session_id"] == a_sid


def test_legacy_product_profiles_migration_and_second_signup_no_adoption(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Verify legacy single-row product_profiles migrates cleanly and second signup never adopts NULL rows."""
    db_file = tmp_path / "legacy_migrate.db"
    monkeypatch.setenv("DB_PATH", str(db_file))
    monkeypatch.setenv("AUTO_SEED", "0")

    # Build a legacy single-row product_profiles table + an existing workspace
    conn = sqlite3.connect(str(db_file))
    conn.execute(
        """
        CREATE TABLE workspaces (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            slug TEXT NOT NULL UNIQUE,
            plan_tier TEXT NOT NULL DEFAULT 'trial',
            seat_limit INTEGER NOT NULL DEFAULT 5,
            trial_ends_at TEXT,
            created_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        "INSERT INTO workspaces (id, name, slug, created_at) VALUES ('ws_legacy', 'Legacy Co', 'legacy-co', '2026-01-01T00:00:00')"
    )
    conn.execute(
        """
        CREATE TABLE product_profiles (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            template_slug TEXT,
            product_name TEXT NOT NULL,
            crm_label TEXT NOT NULL,
            category TEXT NOT NULL,
            one_liner TEXT NOT NULL,
            pricing_model TEXT NOT NULL,
            currency TEXT NOT NULL DEFAULT 'INR',
            greeting TEXT NOT NULL,
            default_deal_title_tpl TEXT NOT NULL,
            value_props TEXT NOT NULL DEFAULT '[]',
            competitors TEXT NOT NULL DEFAULT '[]',
            proof_points TEXT NOT NULL DEFAULT '[]',
            discovery_questions TEXT NOT NULL DEFAULT '{}',
            updated_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        INSERT INTO product_profiles (
            id, template_slug, product_name, crm_label, category, one_liner,
            pricing_model, currency, greeting, default_deal_title_tpl,
            value_props, competitors, proof_points, discovery_questions, updated_at
        ) VALUES (
            1, 'custom', 'LegacyProd', 'LegacyCRM', 'Legacy Cat', 'One liner',
            'Flat fee', 'USD', 'Hi', '{company} — {product_name}',
            '["Fast"]', '["CompA"]', '[]', '{}', '2026-01-01T00:00:00'
        )
        """
    )
    conn.commit()
    conn.close()

    db.init_db(db_file)

    with db.get_conn(db_file) as c:
        cols = [r["name"] for r in c.execute("PRAGMA table_info(product_profiles)").fetchall()]
        assert "workspace_id" in cols
        assert "id" not in cols
        migrated = c.execute(
            "SELECT workspace_id, template_slug, product_name, crm_label, currency FROM product_profiles WHERE workspace_id = 'ws_legacy'"
        ).fetchone()
        assert migrated is not None
        assert migrated["product_name"] == "LegacyProd"
        assert migrated["crm_label"] == "LegacyCRM"
        assert migrated["currency"] == "USD"

        # Insert a NULL-workspace orphan customer manually after workspace 1 already exists
        c.execute(
            "INSERT INTO customers (name, company, created_at, workspace_id) VALUES ('Orphan User', 'Orphan Co', '2026-01-01T00:00:00', NULL)"
        )

    # Second signup (workspaces count > 1) must NOT adopt the NULL orphan row
    client_new = TestClient(app)
    authenticate(
        client_new,
        email="second@new.local",
        password="second-password-123",
        name="Second User",
        workspace_name="Second Workspace",
    )
    assert client_new.get("/api/customers").json() == []
