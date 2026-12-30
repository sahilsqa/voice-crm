# Build brief — Slice 6: CSV import & export for the CRM

You are working in `/tmp/gv-csv` (git worktree) on branch `feat/csv` (GroundVoice, FastAPI +
SQLite + vanilla SPA). Everything already on this branch: accounts/sign-in/roles, per-workspace
product profile, workspace-scoped data (`workspace_id` on all domain tables), Google Calendar.

Goal: a team can **bring its existing leads** into GroundVoice as CSV and **get its data out**
at any time. A buyer asks for both on day one.

**Backend only — do NOT edit `static/`** (a UI follow-up will wire the buttons). Follow the
existing code conventions: FastAPI routes in `app/main.py` gated by the auth middleware
(`request.state.user`, `request.state.workspace["id"]`, `request.state.role`), Pydantic models
in `app/models.py`, DB via `app.db.get_conn` / `now_iso`, workspace scoping everywhere.

## 1. New module `app/csvio.py`

### Import
- Function `parse_import_csv(data: bytes) -> tuple[list[dict], list[dict]]`: decode UTF-8 (with
  BOM support, fall back to latin-1), parse with the stdlib `csv` (DictReader), normalise
  headers (lowercase, strip, spaces/underscores → `_`), accept aliases:
  - name: `name`, `contact_name`, `full_name`, `contact`
  - company: `company`, `company_name`, `account`, `organization`
  - phone: `phone`, `mobile`, `phone_number`, `contact_number`
  - email: `email`, `email_address`
  - city: `city`, `location`
  - industry: `industry`, `sector`
  - title: `title`, `designation`, `role`
  - notes: `notes`, `note`, `comment`
  - amount: `amount`, `deal_value`, `value` (accept `₹35,000`, `35000`, `35k` → int; blank → None)
  - stage: `stage`, `deal_stage` (accept qualified/proposal/negotiation/won/lost, case-insensitive; default `qualified`)
  - employees: `employees`, `headcount` (int, optional)
  Return `(rows, errors)` where each row is the normalised dict + `row_number` (1-based data
  row); errors are `{"row": n, "error": "..."}`. A row is invalid when it has no name AND no
  company, or an email that doesn't look like an email.
- Limits: file ≤ 5 MB, ≤ 5000 data rows → 413 / 400 with a clear message.
- Duplicates: skip a row if an existing customer (same workspace) matches on email (case-insens)
  or phone (digits only) or (company + name) case-insensitively. Count them as `skipped`.
- Insert: for each accepted row → customer via the same shape the CRM uses (`crm.create_prospect`
  if it fits, else direct SQL) with `rep` = the current user's name and the current
  `workspace_id`; create one deal per row titled `{company or name} — {product_name} Plan`
  (use `app.profile.format_deal_title`), stage from the row, amount when present. Set
  `customers.source = 'csv_import'`. Wrap in one transaction; return counts.

### Export
- Function `build_export_csv(entity: str, workspace_id: str) -> tuple[str, str]` — returns
  `(filename, csv_text)` with UTF-8 BOM and `\r\n` line endings (Excel-friendly).
  - `customers` → columns: id, name, company, email, phone, city, industry, title, employees, owner_rep, created_at
  - `deals` → id, customer (company or name), title, stage, amount, currency, competitor, decision_maker, next_step, owner/rep — read `deals` + join customer company; include `created_at`
  - `notes` → id, customer, deal_id, rep, body, created_at
  - `activities` → id, deal_id, customer, title, due_date, status, created_at
  - All filtered by `workspace_id`; order by id. Unknown entity → `ValueError`.

## 2. Routes — `app/main.py`

| Route | Behaviour |
|---|---|
| `POST /api/import/csv` | multipart `file` (UploadFile) + query `dry_run: bool = False`. Roles: owner/manager only (`403` for rep). `dry_run=true` → `200 {"dry_run": true, "total": n, "valid": n, "duplicates": n, "invalid": n, "errors": [...max 20], "sample": [first 5 normalised rows]}` and writes nothing. Real import → `200 {"imported": n, "skipped": n, "invalid": n, "errors": [...], "deals_created": n}`. Bad CSV/empty/too large → 400/413 with detail. |
| `GET /api/export/csv?entity=customers` | any logged-in member; `entity` ∈ customers/deals/notes/activities, else 400. Returns `Response` with `media_type="text/csv; charset=utf-8"`, `Content-Disposition: attachment; filename="groundvoice-{entity}-{YYYYMMDD}.csv"`. Only the caller's workspace rows. |

Add a note in `README.md` (a short "CSV import/export" section) — allowed to edit README.

## 3. Tests — `tests/test_csv.py`

Use the fixtures style from `tests/test_isolation.py` / `tests/test_gcal.py` (sign up via
`authenticate(tc)`; another client for the second-tenant test). Cover:

1. Dry-run on a 3-row CSV (1 duplicate of a seeded customer, 1 invalid, 1 good) → counts
   correct, nothing inserted.
2. Real import: rows inserted (customers + deals), `owner_rep` = user name, response counts
   right; a second import of the same file → all skipped (duplicates).
3. Header aliases (`Contact Name`, `Company Name`, `Mobile`) and `₹35,000` / `35k` amounts parse.
4. Role: `rep` gets 403 on import; manager allowed.
5. Limits: > 5000 rows → 400; non-CSV garbage → 400/empty file → 400.
6. Export: `customers` CSV has the header row + BOM + CRLF, contains the workspace's rows only;
   `deals`, `notes`, `activities` work; unknown entity 400.
7. Isolation: workspace B's export does not contain workspace A's customers (A imports, B
   exports → empty/only B's rows).
8. Invalid email row → listed in `errors` with its row number, other rows still imported.

## Gate

- `.venv/bin/python -m pytest -q` from `/tmp/gv-csv` → all existing 138 tests + new ones green
  (existing tests must stay unmodified).
- No changes outside `app/`, `tests/`, `README.md` (not `static/`).
- Commit on `feat/csv`: `feat(crm): CSV import and export per workspace`. Do not push or merge.
- End with a 6-line summary: endpoints, payload shapes, test counts, what the UI needs to call.
