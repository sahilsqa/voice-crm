"""Tests for workspace-scoped CSV import and export (Slice 6)."""

from __future__ import annotations

import csv
import io
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import csvio
from app.db import get_conn, init_db
from app.main import app
from scripts.seed import seed_db
from tests.auth_support import authenticate


@pytest.fixture()
def seeded_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    db_file = tmp_path / "test_csv_seeded.db"
    monkeypatch.setenv("DB_PATH", str(db_file))
    monkeypatch.setenv("AUTO_SEED", "0")
    monkeypatch.delenv("SARVAM_API_KEY", raising=False)
    monkeypatch.delenv("FALLBACK_API_KEY", raising=False)
    seed_db(db_path=db_file)
    return db_file


@pytest.fixture()
def empty_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    db_file = tmp_path / "test_csv_empty.db"
    monkeypatch.setenv("DB_PATH", str(db_file))
    monkeypatch.setenv("AUTO_SEED", "0")
    monkeypatch.delenv("SARVAM_API_KEY", raising=False)
    monkeypatch.delenv("FALLBACK_API_KEY", raising=False)
    init_db(db_file)
    return db_file


def _upload(tc: TestClient, content: bytes | str, *, dry_run: bool = False, filename: str = "leads.csv"):
    raw = content.encode("utf-8") if isinstance(content, str) else content
    params = {"dry_run": "true"} if dry_run else {}
    return tc.post(
        "/api/import/csv",
        params=params,
        files={"file": (filename, raw, "text/csv")},
    )


def _invite_and_accept(owner_tc: TestClient, email: str, role: str, name: str) -> TestClient:
    inv = owner_tc.post(
        "/api/workspace/invites",
        json={"email": email, "role": role},
    )
    assert inv.status_code == 201, inv.text
    token = inv.json()["token"]
    member_tc = TestClient(app)
    acc = member_tc.post(
        f"/api/invites/{token}/accept",
        json={"name": name, "password": "member-password-123"},
    )
    assert acc.status_code == 200, acc.text
    return member_tc


def test_1_dry_run_counts_and_writes_nothing(seeded_env: Path) -> None:
    """Dry-run on 3-row CSV (1 duplicate of seeded customer, 1 invalid, 1 good) writes nothing."""
    with TestClient(app) as tc:
        auth_data = authenticate(tc, email="owner1@test.local", name="Priya Nair")
        ws_id = auth_data["workspace"]["id"]

        with get_conn(seeded_env) as conn:
            before_customers = conn.execute(
                "SELECT COUNT(*) AS c FROM customers WHERE workspace_id = ?", (ws_id,)
            ).fetchone()["c"]
            before_deals = conn.execute(
                "SELECT COUNT(*) AS c FROM deals WHERE workspace_id = ?", (ws_id,)
            ).fetchone()["c"]
            seeded_cust = conn.execute(
                "SELECT name, company, email FROM customers WHERE workspace_id = ? ORDER BY id ASC LIMIT 1",
                (ws_id,),
            ).fetchone()
        assert before_customers > 0
        assert seeded_cust is not None

        csv_body = (
            "name,company,email,phone,amount,stage\n"
            f"Duplicate Lead,Other Co,{seeded_cust['email'].upper()},+91-90000-00001,20000,qualified\n"
            ",,not-an-email,9999999999,10000,proposal\n"
            "Neha Verma,Verma Logistics,neha@vermalogistics.in,+91-98201-11223,45000,proposal\n"
        )

        resp = _upload(tc, csv_body, dry_run=True)
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["dry_run"] is True
        assert data["total"] == 3
        assert data["valid"] == 1
        assert data["duplicates"] == 1
        assert data["invalid"] == 1
        assert len(data["errors"]) == 1
        assert data["errors"][0]["row"] == 2
        assert len(data["sample"]) == 1
        assert data["sample"][0]["name"] == "Neha Verma"
        assert data["sample"][0]["company"] == "Verma Logistics"
        assert data["sample"][0]["amount"] == 45000
        assert data["sample"][0]["stage"] == "proposal"
        assert data["sample"][0]["row_number"] == 3

        # Nothing written to DB
        with get_conn(seeded_env) as conn:
            after_customers = conn.execute(
                "SELECT COUNT(*) AS c FROM customers WHERE workspace_id = ?", (ws_id,)
            ).fetchone()["c"]
            after_deals = conn.execute(
                "SELECT COUNT(*) AS c FROM deals WHERE workspace_id = ?", (ws_id,)
            ).fetchone()["c"]
        assert after_customers == before_customers
        assert after_deals == before_deals


def test_2_real_import_and_second_import_skips_duplicates(empty_env: Path) -> None:
    """Real import inserts customers+deals with owner_rep=user name; re-importing skips all."""
    with TestClient(app) as tc:
        auth_data = authenticate(
            tc,
            email="owner2@test.local",
            name="Aarav Mehta",
            workspace_name="Mehta Corp",
        )
        ws_id = auth_data["workspace"]["id"]

        csv_body = (
            "name,company,email,phone,city,industry,title,notes,amount,stage,employees\n"
            "Sonal Desai,Desai Polymers,sonal@desaipolymers.in,+91 98220 55110,Pune,manufacturing,Director,Wants Q2 rollout,60000,proposal,85\n"
            "Karan Gill,Gill Freight,,9876543210,Chandigarh,logistics,Ops Head,Referred by partner,25000,negotiation,40\n"
            "Maya Iyer,Iyer Textiles,,,Coimbatore,textiles,Owner,,18000,won,25\n"
        )

        r1 = _upload(tc, csv_body)
        assert r1.status_code == 200, r1.text
        res1 = r1.json()
        assert res1["imported"] == 3
        assert res1["skipped"] == 0
        assert res1["invalid"] == 0
        assert res1["errors"] == []
        assert res1["deals_created"] == 3

        with get_conn(empty_env) as conn:
            custs = conn.execute(
                "SELECT * FROM customers WHERE workspace_id = ? ORDER BY id ASC", (ws_id,)
            ).fetchall()
            deals = conn.execute(
                "SELECT * FROM deals WHERE workspace_id = ? ORDER BY id ASC", (ws_id,)
            ).fetchall()
            notes = conn.execute(
                "SELECT * FROM notes WHERE workspace_id = ? ORDER BY id ASC", (ws_id,)
            ).fetchall()

        assert len(custs) == 3
        assert len(deals) == 3
        assert len(notes) == 2  # Maya Iyer had blank notes
        for c in custs:
            assert c["owner_rep"] == "Aarav Mehta"
            assert c["source"] == "csv_import"

        assert deals[0]["title"] == "Desai Polymers — Mera.work Plan"
        assert deals[0]["stage"] == "proposal"
        assert deals[0]["amount"] == 60000
        assert deals[2]["stage"] == "won"
        assert deals[2]["won"] == 1
        assert deals[2]["closed_at"] is not None

        # Second import of the exact same file -> all skipped (email, phone, company+name)
        r2 = _upload(tc, csv_body)
        assert r2.status_code == 200, r2.text
        res2 = r2.json()
        assert res2["imported"] == 0
        assert res2["skipped"] == 3
        assert res2["invalid"] == 0
        assert res2["deals_created"] == 0


def test_3_header_aliases_and_amount_parsing(empty_env: Path) -> None:
    """Header aliases (Contact Name, Company Name, Mobile, etc.) and ₹35,000 / 35k amounts parse."""
    with TestClient(app) as tc:
        auth_data = authenticate(tc, email="owner3@test.local", name="Deepak Rao")
        ws_id = auth_data["workspace"]["id"]

        csv_body = (
            "\ufeffContact Name,Company Name,Mobile,Email Address,Location,Sector,Designation,Deal Value,Deal Stage,Headcount,Comment\n"
            'Anjali Kulkarni,Kulkarni Steel,+91-98111-22334,anjali@kulkarnisteel.in,Nashik,manufacturing,VP Ops,"₹35,000",Negotiation,120,Interested in demo\n'
            "Vikram Joshi,Joshi Exports,9811199887,vikram@joshiexports.com,Surat,trading,Founder,35k,PROPOSAL,45,Follow up next week\n"
            "Meera Nair,Nair Clinic,9822211223,meera@nairclinic.in,Kochi,healthcare,Admin,,unknown_stage,\n"
        )

        resp = _upload(tc, csv_body)
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["imported"] == 3
        assert body["skipped"] == 0
        assert body["invalid"] == 0
        assert body["deals_created"] == 3

        with get_conn(empty_env) as conn:
            custs = conn.execute(
                "SELECT * FROM customers WHERE workspace_id = ? ORDER BY id ASC", (ws_id,)
            ).fetchall()
            deals = conn.execute(
                "SELECT * FROM deals WHERE workspace_id = ? ORDER BY id ASC", (ws_id,)
            ).fetchall()

        assert custs[0]["name"] == "Anjali Kulkarni"
        assert custs[0]["company"] == "Kulkarni Steel"
        assert custs[0]["phone"] == "+91-98111-22334"
        assert custs[0]["email"] == "anjali@kulkarnisteel.in"
        assert custs[0]["city"] == "Nashik"
        assert custs[0]["industry"] == "manufacturing"
        assert custs[0]["title"] == "VP Ops"
        assert custs[0]["employees"] == 120

        assert deals[0]["amount"] == 35000
        assert deals[0]["stage"] == "negotiation"
        assert deals[1]["amount"] == 35000
        assert deals[1]["stage"] == "proposal"
        assert deals[2]["amount"] is None
        assert deals[2]["stage"] == "qualified"


def test_4_role_enforcement_rep_403_manager_allowed(empty_env: Path) -> None:
    """Rep gets 403 on import; manager is allowed; rep can still export."""
    _ = empty_env
    owner_tc = TestClient(app)
    with owner_tc:
        authenticate(owner_tc, email="owner4@test.local", name="Owner User")
        rep_tc = _invite_and_accept(owner_tc, "rep4@test.local", "rep", "Rep User")
        mgr_tc = _invite_and_accept(owner_tc, "mgr4@test.local", "manager", "Manager User")

        sample_csv = "name,company,email\nLead One,One Corp,lead1@one.in\n"

        with rep_tc, mgr_tc:
            # Rep cannot dry-run or import
            r_rep_dry = _upload(rep_tc, sample_csv, dry_run=True)
            assert r_rep_dry.status_code == 403
            r_rep = _upload(rep_tc, sample_csv)
            assert r_rep.status_code == 403

            # Manager can import
            r_mgr = _upload(mgr_tc, sample_csv)
            assert r_mgr.status_code == 200, r_mgr.text
            assert r_mgr.json()["imported"] == 1

            # Rep IS allowed to export
            r_exp = rep_tc.get("/api/export/csv", params={"entity": "customers"})
            assert r_exp.status_code == 200
            assert "Lead One" in r_exp.text


def test_5_limits_rows_size_empty_and_garbage(empty_env: Path) -> None:
    """Limits: >5000 rows -> 400, >5 MB -> 413, non-CSV garbage -> 400, empty file -> 400."""
    _ = empty_env
    with TestClient(app) as tc:
        authenticate(tc, email="owner5@test.local", name="Limit Tester")

        # Empty file -> 400
        r_empty = _upload(tc, b"")
        assert r_empty.status_code == 400
        assert r_empty.json()["detail"]

        # Whitespace-only -> 400
        r_ws = _upload(tc, b"   \r\n  ")
        assert r_ws.status_code == 400

        # Non-CSV garbage (JSON / random text / binary) -> 400
        r_json = _upload(tc, b'{"hello": "world"}')
        assert r_json.status_code == 400

        r_bin = _upload(tc, b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR")
        assert r_bin.status_code == 400

        r_unknown_cols = _upload(tc, "foo,bar,baz\n1,2,3\n")
        assert r_unknown_cols.status_code == 400

        # > 5000 rows -> 400
        lines = ["name,company"] + [f"User {i},Company {i}" for i in range(csvio.MAX_CSV_ROWS + 1)]
        r_too_many = _upload(tc, "\n".join(lines) + "\n")
        assert r_too_many.status_code == 400
        assert "5000" in r_too_many.json()["detail"]

        # > 5 MB -> 413
        oversized = b"name,company\n" + (b"a,b\n" * (csvio.MAX_CSV_BYTES // 4 + 100))
        assert len(oversized) > csvio.MAX_CSV_BYTES
        r_big = _upload(tc, oversized)
        assert r_big.status_code == 413
        assert "5 MB" in r_big.json()["detail"]


def test_6_export_all_entities_bom_crlf_and_unknown_400(empty_env: Path) -> None:
    """Export produces BOM + CRLF + proper headers for customers/deals/notes/activities; unknown -> 400."""
    _ = empty_env
    with TestClient(app) as tc:
        authenticate(tc, email="owner6@test.local", name="Export Owner")

        # Create a prospect (creates customer + deal + note + activity)
        r_p = tc.post(
            "/api/prospects",
            json={
                "name": "Rohan Kapoor",
                "company": "Kapoor Industries",
                "email": "rohan@kapoorind.in",
                "phone": "+91-98100-12345",
                "city": "Mumbai",
                "industry": "manufacturing",
                "title": "CEO",
                "stage": "proposal",
                "amount": 75000,
                "notes": "Requested custom pilot pricing",
            },
        )
        assert r_p.status_code == 200, r_p.text

        expected_headers = {
            "customers": [
                "id", "name", "company", "email", "phone", "city",
                "industry", "title", "employees", "owner_rep", "created_at",
            ],
            "deals": [
                "id", "customer", "title", "stage", "amount", "currency",
                "competitor", "decision_maker", "next_step", "owner_rep", "created_at",
            ],
            "notes": ["id", "customer", "deal_id", "rep", "body", "created_at"],
            "activities": ["id", "deal_id", "customer", "title", "due_date", "status", "created_at"],
        }

        for entity, exp_hdr in expected_headers.items():
            resp = tc.get("/api/export/csv", params={"entity": entity})
            assert resp.status_code == 200, f"{entity}: {resp.text}"
            assert resp.headers["content-type"].startswith("text/csv")
            disp = resp.headers["content-disposition"]
            assert re.search(rf'filename="groundvoice-{entity}-\d{{8}}\.csv"', disp), disp

            raw = resp.content
            assert raw.startswith(b"\xef\xbb\xbf"), f"{entity} missing UTF-8 BOM"
            assert b"\r\n" in raw, f"{entity} missing CRLF line endings"

            text = raw.decode("utf-8-sig")
            parsed = list(csv.reader(io.StringIO(text, newline="")))
            assert parsed[0] == exp_hdr
            assert len(parsed) == 2  # header + 1 row

        # Spot-check values in customers and deals
        cust_rows = list(
            csv.DictReader(
                io.StringIO(
                    tc.get("/api/export/csv", params={"entity": "customers"}).content.decode("utf-8-sig"),
                    newline="",
                )
            )
        )
        assert cust_rows[0]["name"] == "Rohan Kapoor"
        assert cust_rows[0]["company"] == "Kapoor Industries"
        assert cust_rows[0]["owner_rep"] == "Export Owner"

        deal_rows = list(
            csv.DictReader(
                io.StringIO(
                    tc.get("/api/export/csv", params={"entity": "deals"}).content.decode("utf-8-sig"),
                    newline="",
                )
            )
        )
        assert deal_rows[0]["customer"] == "Kapoor Industries"
        assert deal_rows[0]["stage"] == "proposal"
        assert deal_rows[0]["amount"] == "75000"
        assert deal_rows[0]["owner_rep"] == "Export Owner"

        # Unknown entity -> 400
        r_bad = tc.get("/api/export/csv", params={"entity": "invoices"})
        assert r_bad.status_code == 400


def test_7_workspace_isolation_import_and_export(empty_env: Path) -> None:
    """Workspace B's export never contains Workspace A's imported data."""
    _ = empty_env
    client_a = TestClient(app)
    client_b = TestClient(app)

    with client_a, client_b:
        authenticate(
            client_a,
            email="alice@ws-a.local",
            name="Alice A",
            workspace_name="Workspace A",
        )
        authenticate(
            client_b,
            email="bob@ws-b.local",
            name="Bob B",
            workspace_name="Workspace B",
        )

        csv_a = (
            "name,company,email,phone,amount,notes\n"
            "Secret Client,Alpha Confidential,secret@alpha.in,9800000001,50000,Private Alpha note\n"
        )
        r_imp_a = _upload(client_a, csv_a)
        assert r_imp_a.status_code == 200, r_imp_a.text
        assert r_imp_a.json()["imported"] == 1

        # Workspace B exports customers/deals/notes -> none of A's rows
        for entity in ("customers", "deals", "notes", "activities"):
            exp_b = client_b.get("/api/export/csv", params={"entity": entity})
            assert exp_b.status_code == 200
            assert "Secret Client" not in exp_b.text
            assert "Alpha Confidential" not in exp_b.text
            rows_b = list(csv.reader(io.StringIO(exp_b.content.decode("utf-8-sig"), newline="")))
            assert len(rows_b) == 1  # header row only

        # Workspace B imports its own customer (even sharing an email with A is NOT a duplicate across workspaces)
        csv_b = "name,company,email\nBeta Lead,Beta Co,secret@alpha.in\n"
        r_imp_b = _upload(client_b, csv_b)
        assert r_imp_b.status_code == 200
        assert r_imp_b.json()["imported"] == 1

        exp_b_after = client_b.get("/api/export/csv", params={"entity": "customers"})
        assert "Beta Lead" in exp_b_after.text
        assert "Secret Client" not in exp_b_after.text

        exp_a_after = client_a.get("/api/export/csv", params={"entity": "customers"})
        assert "Secret Client" in exp_a_after.text
        assert "Beta Lead" not in exp_a_after.text


def test_8_invalid_email_row_reported_others_still_imported(empty_env: Path) -> None:
    """Invalid email row is listed in errors with its 1-based row number while valid rows import."""
    with TestClient(app) as tc:
        auth_data = authenticate(tc, email="owner8@test.local", name="Validator User")
        ws_id = auth_data["workspace"]["id"]

        csv_body = (
            "name,company,email,amount\n"
            "Good One,Good Co 1,good1@example.com,20000\n"
            "Bad Email Lead,Broken Co,not-a-valid-email,30000\n"
            "Good Two,Good Co 2,good2@example.com,40000\n"
        )

        resp = _upload(tc, csv_body)
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["imported"] == 2
        assert body["skipped"] == 0
        assert body["invalid"] == 1
        assert body["deals_created"] == 2
        assert len(body["errors"]) == 1
        assert body["errors"][0]["row"] == 2
        assert "email" in body["errors"][0]["error"].lower()

        with get_conn(empty_env) as conn:
            names = [
                r["name"]
                for r in conn.execute(
                    "SELECT name FROM customers WHERE workspace_id = ? ORDER BY id ASC",
                    (ws_id,),
                ).fetchall()
            ]
        assert names == ["Good One", "Good Two"]
