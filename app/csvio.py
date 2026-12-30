"""CSV import and export helpers for workspace-scoped CRM data."""

from __future__ import annotations

import csv
import io
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app import profile as profile_mod
from app.db import get_conn, now_iso

MAX_CSV_BYTES = 5 * 1024 * 1024  # 5 MB
MAX_CSV_ROWS = 5000

VALID_IMPORT_STAGES: frozenset[str] = frozenset(
    {"qualified", "proposal", "negotiation", "won", "lost"}
)

EXPORT_ENTITIES: tuple[str, ...] = ("customers", "deals", "notes", "activities")

HEADER_ALIASES: dict[str, str] = {
    # name
    "name": "name",
    "contact_name": "name",
    "full_name": "name",
    "contact": "name",
    # company
    "company": "company",
    "company_name": "company",
    "account": "company",
    "organization": "company",
    # phone
    "phone": "phone",
    "mobile": "phone",
    "phone_number": "phone",
    "contact_number": "phone",
    # email
    "email": "email",
    "email_address": "email",
    # city
    "city": "city",
    "location": "city",
    # industry
    "industry": "industry",
    "sector": "industry",
    # title
    "title": "title",
    "designation": "title",
    "role": "title",
    # notes
    "notes": "notes",
    "note": "notes",
    "comment": "notes",
    # amount
    "amount": "amount",
    "deal_value": "amount",
    "value": "amount",
    # stage
    "stage": "stage",
    "deal_stage": "stage",
    # employees
    "employees": "employees",
    "headcount": "employees",
}

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_AMOUNT_RE = re.compile(
    r"^(\d+(?:\.\d+)?)\s*(k|l|lac|lakh|lakhs|cr|crore|crores|m)?$",
    re.IGNORECASE,
)
_CURRENCY_PREFIX_RE = re.compile(
    r"^(?:₹|rs\.?|inr|\$|usd|€|eur|£|gbp)\s*",
    re.IGNORECASE,
)
_HEADER_SEP_RE = re.compile(r"[\s_\-]+")
_NON_DIGIT_RE = re.compile(r"\D+")

_AMOUNT_MULTIPLIERS: dict[str, int] = {
    "k": 1_000,
    "l": 100_000,
    "lac": 100_000,
    "lakh": 100_000,
    "lakhs": 100_000,
    "m": 1_000_000,
    "cr": 10_000_000,
    "crore": 10_000_000,
    "crores": 10_000_000,
}


class CSVImportError(Exception):
    """Raised when an uploaded CSV fails file-level validation."""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def _normalize_header(raw: str | None) -> str:
    if not raw:
        return ""
    cleaned = raw.strip().lstrip("\ufeff").lower()
    return _HEADER_SEP_RE.sub("_", cleaned).strip("_")


def _clean_str(val: Any) -> str | None:
    if val is None:
        return None
    s = str(val).strip()
    return s if s else None


def _parse_amount(raw: str | None) -> int | None:
    if raw is None:
        return None
    s = raw.strip()
    if not s or s.lower() in ("-", "—", "n/a", "na", "none", "null"):
        return None

    # Strip leading currency symbols/codes (possibly repeated with spaces)
    prev = None
    while prev != s:
        prev = s
        s = _CURRENCY_PREFIX_RE.sub("", s).strip()

    s = s.replace(",", "").strip()
    if not s:
        return None

    m = _AMOUNT_RE.match(s)
    if not m:
        raise ValueError(f"Invalid amount value: '{raw.strip()}'")

    num = float(m.group(1))
    suffix = (m.group(2) or "").lower()
    mult = _AMOUNT_MULTIPLIERS.get(suffix, 1)
    return int(round(num * mult))


def _parse_stage(raw: str | None) -> str:
    if not raw:
        return "qualified"
    s = raw.strip().lower()
    return s if s in VALID_IMPORT_STAGES else "qualified"


def _parse_employees(raw: str | None) -> int | None:
    if raw is None:
        return None
    s = raw.strip()
    if not s or s.lower() in ("-", "—", "n/a", "na", "none", "null"):
        return None
    s = s.replace(",", "").rstrip("+").strip()
    if re.match(r"^\d+(?:\.0+)?$", s):
        return int(float(s))
    return None


def _phone_keys(phone: str | None) -> set[str]:
    if not phone:
        return set()
    digits = _NON_DIGIT_RE.sub("", phone)
    if not digits:
        return set()
    keys = {digits}
    if len(digits) == 12 and digits.startswith("91"):
        keys.add(digits[2:])
    return keys


def _company_name_key(company: str | None, name: str | None) -> tuple[str, str]:
    return ((company or "").strip().lower(), (name or "").strip().lower())


def parse_import_csv(data: bytes) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Decode, validate, and normalise an import CSV into (valid_rows, errors).

    Raises CSVImportError (413 for >5 MB, 400 for >5000 rows or malformed/empty CSV).
    """
    if len(data) > MAX_CSV_BYTES:
        raise CSVImportError(
            413,
            f"CSV file exceeds the {MAX_CSV_BYTES // (1024 * 1024)} MB size limit.",
        )
    if not data or not data.strip():
        raise CSVImportError(400, "CSV file is empty.")
    if b"\x00" in data:
        raise CSVImportError(400, "File does not appear to be a valid text CSV.")

    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("latin-1")
        if text.startswith("\ufeff"):
            text = text[1:]

    if not text.strip():
        raise CSVImportError(400, "CSV file is empty.")

    try:
        reader = csv.DictReader(io.StringIO(text, newline=""))
        fieldnames = reader.fieldnames
    except csv.Error as exc:
        raise CSVImportError(400, f"Could not parse CSV: {exc}") from exc

    if not fieldnames or not any((h or "").strip() for h in fieldnames):
        raise CSVImportError(400, "CSV file has no header row.")

    col_map: list[tuple[str, str]] = []
    for raw_col in fieldnames:
        if raw_col is None:
            continue
        norm = _normalize_header(raw_col)
        canonical = HEADER_ALIASES.get(norm)
        if canonical:
            col_map.append((raw_col, canonical))

    if not col_map:
        raise CSVImportError(
            400,
            "CSV header does not contain any recognized CRM columns "
            "(expected e.g. name, company, email, phone).",
        )

    rows: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    data_row_count = 0

    try:
        for raw_row in reader:
            data_row_count += 1
            if data_row_count > MAX_CSV_ROWS:
                raise CSVImportError(
                    400,
                    f"CSV exceeds the maximum limit of {MAX_CSV_ROWS} data rows.",
                )

            extracted: dict[str, str | None] = {
                "name": None,
                "company": None,
                "phone": None,
                "email": None,
                "city": None,
                "industry": None,
                "title": None,
                "notes": None,
                "amount": None,
                "stage": None,
                "employees": None,
            }
            for raw_col, canonical in col_map:
                if extracted[canonical] is None:
                    val = _clean_str(raw_row.get(raw_col))
                    if val is not None:
                        extracted[canonical] = val

            row_errors: list[str] = []

            name = extracted["name"]
            company = extracted["company"]
            if not name and not company:
                row_errors.append("Row must have at least a name or company")

            email = extracted["email"]
            if email is not None:
                if len(email) > 254 or not _EMAIL_RE.match(email):
                    row_errors.append(f"Invalid email address: '{email}'")

            amount_val: int | None = None
            try:
                amount_val = _parse_amount(extracted["amount"])
            except ValueError as exc:
                row_errors.append(str(exc))

            if row_errors:
                errors.append({"row": data_row_count, "error": "; ".join(row_errors)})
                continue

            rows.append(
                {
                    "row_number": data_row_count,
                    "name": name,
                    "company": company,
                    "phone": extracted["phone"],
                    "email": email,
                    "city": extracted["city"],
                    "industry": extracted["industry"],
                    "title": extracted["title"],
                    "notes": extracted["notes"],
                    "amount": amount_val,
                    "stage": _parse_stage(extracted["stage"]),
                    "employees": _parse_employees(extracted["employees"]),
                }
            )
    except csv.Error as exc:
        raise CSVImportError(400, f"Malformed CSV at row {data_row_count + 1}: {exc}") from exc

    if data_row_count == 0:
        raise CSVImportError(400, "CSV file contains no data rows.")

    return rows, errors


def _partition_duplicates(
    rows: list[dict[str, Any]],
    workspace_id: str,
    conn: Any,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Split valid rows into (accepted, duplicates) against workspace customers and earlier rows."""
    existing = conn.execute(
        "SELECT name, company, email, phone FROM customers WHERE workspace_id = ?",
        (workspace_id,),
    ).fetchall()

    seen_emails: set[str] = set()
    seen_phones: set[str] = set()
    seen_cn: set[tuple[str, str]] = set()

    for cust in existing:
        if cust["email"]:
            em = str(cust["email"]).strip().lower()
            if em:
                seen_emails.add(em)
        seen_phones.update(_phone_keys(cust["phone"]))
        cn = _company_name_key(cust["company"], cust["name"])
        if cn != ("", ""):
            seen_cn.add(cn)

    accepted: list[dict[str, Any]] = []
    duplicates: list[dict[str, Any]] = []

    for row in rows:
        em = row["email"].strip().lower() if row.get("email") else ""
        p_keys = _phone_keys(row.get("phone"))
        cn = _company_name_key(row.get("company"), row.get("name"))

        is_dup = (
            (bool(em) and em in seen_emails)
            or bool(p_keys and (p_keys & seen_phones))
            or (cn != ("", "") and cn in seen_cn)
        )
        if is_dup:
            duplicates.append(row)
            continue

        accepted.append(row)
        if em:
            seen_emails.add(em)
        seen_phones.update(p_keys)
        if cn != ("", ""):
            seen_cn.add(cn)

    return accepted, duplicates


def import_csv(
    *,
    data: bytes,
    workspace_id: str,
    rep: str,
    dry_run: bool = False,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """Parse and (unless dry_run=True) transactionally import CSV leads into a workspace."""
    rows, errors = parse_import_csv(data)
    total = len(rows) + len(errors)

    if dry_run:
        with get_conn(db_path) as conn:
            accepted, duplicates = _partition_duplicates(rows, workspace_id, conn)
        return {
            "dry_run": True,
            "total": total,
            "valid": len(accepted),
            "duplicates": len(duplicates),
            "invalid": len(errors),
            "errors": errors[:20],
            "sample": accepted[:5],
        }

    prof = profile_mod.get_profile(workspace_id, db_path=db_path)
    deal_currency = str(prof.get("currency") or "INR")
    clean_rep = (rep or "").strip() or "Rep"
    ts = now_iso()

    deals_created = 0
    with get_conn(db_path) as conn:
        accepted, duplicates = _partition_duplicates(rows, workspace_id, conn)

        for row in accepted:
            cur_c = conn.execute(
                """
                INSERT INTO customers (
                    workspace_id, name, company, domain, email, phone, city,
                    industry, employees, revenue_inr, seniority, title,
                    owner_rep, source, created_at
                ) VALUES (?, ?, ?, NULL, ?, ?, ?, ?, ?, NULL, NULL, ?, ?, 'csv_import', ?)
                """,
                (
                    workspace_id,
                    row["name"],
                    row["company"],
                    row["email"],
                    row["phone"],
                    row["city"],
                    row["industry"],
                    row["employees"],
                    row["title"],
                    clean_rep,
                    ts,
                ),
            )
            customer_id = int(cur_c.lastrowid)

            stage = row["stage"]
            won_val = 1 if stage == "won" else (0 if stage == "lost" else None)
            closed_at = ts if won_val is not None else None
            deal_label = row["company"] or row["name"] or "Account"
            deal_title = profile_mod.format_deal_title(deal_label, prof)

            cur_d = conn.execute(
                """
                INSERT INTO deals (
                    workspace_id, customer_id, title, stage, amount, currency,
                    competitor, source, touches, reply_latency_hours,
                    decision_maker, won, closed_at, created_at,
                    next_step, last_note
                ) VALUES (?, ?, ?, ?, ?, ?, NULL, 'csv_import', 1, NULL, 0, ?, ?, ?, NULL, ?)
                """,
                (
                    workspace_id,
                    customer_id,
                    deal_title,
                    stage,
                    row["amount"],
                    deal_currency,
                    won_val,
                    closed_at,
                    ts,
                    row["notes"],
                ),
            )
            deal_id = int(cur_d.lastrowid)
            deals_created += 1

            if row["notes"]:
                conn.execute(
                    """
                    INSERT INTO notes (
                        workspace_id, customer_id, deal_id, rep, body, transcript, created_at
                    ) VALUES (?, ?, ?, ?, ?, '', ?)
                    """,
                    (
                        workspace_id,
                        customer_id,
                        deal_id,
                        clean_rep,
                        row["notes"],
                        ts,
                    ),
                )

    return {
        "imported": len(accepted),
        "skipped": len(duplicates),
        "invalid": len(errors),
        "errors": errors[:50],
        "deals_created": deals_created,
    }


def build_export_csv(
    entity: str,
    workspace_id: str,
    db_path: Path | None = None,
) -> tuple[str, str]:
    """Export a workspace's CRM entity rows as UTF-8 BOM + CRLF CSV.

    Returns (filename, csv_text). Raises ValueError on unknown entity.
    """
    ent = (entity or "").strip().lower()
    if ent not in EXPORT_ENTITIES:
        raise ValueError(
            f"Unknown export entity '{entity}'. Expected one of: {', '.join(EXPORT_ENTITIES)}."
        )

    with get_conn(db_path) as conn:
        if ent == "customers":
            headers = [
                "id",
                "name",
                "company",
                "email",
                "phone",
                "city",
                "industry",
                "title",
                "employees",
                "owner_rep",
                "created_at",
            ]
            db_rows = conn.execute(
                """
                SELECT id, name, company, email, phone, city, industry, title,
                       employees, owner_rep, created_at
                FROM customers
                WHERE workspace_id = ?
                ORDER BY id ASC
                """,
                (workspace_id,),
            ).fetchall()
        elif ent == "deals":
            headers = [
                "id",
                "customer",
                "title",
                "stage",
                "amount",
                "currency",
                "competitor",
                "decision_maker",
                "next_step",
                "owner_rep",
                "created_at",
            ]
            db_rows = conn.execute(
                """
                SELECT d.id,
                       COALESCE(NULLIF(TRIM(c.company), ''), c.name, '') AS customer,
                       d.title,
                       d.stage,
                       d.amount,
                       d.currency,
                       d.competitor,
                       d.decision_maker,
                       d.next_step,
                       c.owner_rep,
                       d.created_at
                FROM deals d
                LEFT JOIN customers c
                    ON c.id = d.customer_id AND c.workspace_id = d.workspace_id
                WHERE d.workspace_id = ?
                ORDER BY d.id ASC
                """,
                (workspace_id,),
            ).fetchall()
        elif ent == "notes":
            headers = ["id", "customer", "deal_id", "rep", "body", "created_at"]
            db_rows = conn.execute(
                """
                SELECT n.id,
                       COALESCE(NULLIF(TRIM(c.company), ''), c.name, '') AS customer,
                       n.deal_id,
                       n.rep,
                       n.body,
                       n.created_at
                FROM notes n
                LEFT JOIN customers c
                    ON c.id = n.customer_id AND c.workspace_id = n.workspace_id
                WHERE n.workspace_id = ?
                ORDER BY n.id ASC
                """,
                (workspace_id,),
            ).fetchall()
        else:  # activities
            headers = ["id", "deal_id", "customer", "title", "due_date", "status", "created_at"]
            db_rows = conn.execute(
                """
                SELECT a.id,
                       a.deal_id,
                       COALESCE(NULLIF(TRIM(c.company), ''), c.name, '') AS customer,
                       a.title,
                       a.due_date,
                       a.status,
                       a.created_at
                FROM activities a
                LEFT JOIN customers c
                    ON c.id = a.customer_id AND c.workspace_id = a.workspace_id
                WHERE a.workspace_id = ?
                ORDER BY a.id ASC
                """,
                (workspace_id,),
            ).fetchall()

    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\r\n")
    writer.writerow(headers)
    for r in db_rows:
        writer.writerow(["" if r[col] is None else r[col] for col in headers])

    date_str = datetime.now(timezone.utc).strftime("%Y%m%d")
    filename = f"groundvoice-{ent}-{date_str}.csv"
    csv_text = "\ufeff" + buf.getvalue()
    return filename, csv_text
