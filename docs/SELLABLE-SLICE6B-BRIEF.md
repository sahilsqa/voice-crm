# Build brief — Slice 6b: wire CSV import & export into the UI

You are working in `/tmp/gv-csvui` on branch `feat/csv-ui`. **Only edit `static/` files**
(`static/app.js`, `static/index.html`, `static/styles.css`) — the backend already exists on this
branch (merged from `feat/csv`):
- `POST /api/import/csv` — multipart form field `file`, optional `?dry_run=true`. Owner/manager
  only (rep → 403). Responses:
  - dry-run: `{dry_run, total, valid, duplicates, invalid, errors: [{row, error}], sample: [...]}`
  - commit: `{imported, skipped, invalid, errors, deals_created}`
- `GET /api/export/csv?entity=customers|deals|notes|activities` — file download (any member).

Read the Settings sheet code in `static/app.js` (built in slice 5: "Product profile", "Google
Calendar", "Team" sections) and follow its markup/CSS conventions.

## A. Settings → "Import & export" section

Add a fourth section to the Settings sheet, between Team and the footer:

- **Import leads (CSV)** — visible only when `state.role` is `owner` or `manager` (a `rep` sees a
  muted line "Ask an owner or manager to import leads."):
  - a file input (`accept=".csv,text/csv"`) + text "Columns: name, company, phone, email, city,
    industry, title, notes, amount, stage — extra columns are ignored". Include a
    "Download template CSV" link (a small data-URL/blob CSV with the header row + one example
    row, pure client-side).
  - on file select → `POST /api/import/csv?dry_run=true` with `FormData`; show a preview card:
    "N rows · X valid · Y duplicates (skipped) · Z invalid" with the first ~5 sample rows
    (company / name / phone) and the first few errors ("Row 4: invalid email"). Button
    **"Import X leads"**.
  - clicking it → `POST /api/import/csv` → on success show "Imported N leads (Y deals created,
    Z skipped)" and a "View pipeline" button that closes the sheet and switches to the Pipeline
    tab; refresh the CRM/pipeline data (re-run whatever `loadDashboard()`/CRM renderers exist).
  - handle 400/413/403 with a toast/inline error.
- **Export** — four buttons: Customers, Deals, Notes, Activities → `window.location.href =
  '/api/export/csv?entity=<entity>'` (or a temporary `<a download>` click). Visible to all roles.
  Hint text: "Excel-ready CSV of this workspace's data."

## B. Onboarding wizard — step 2 alternative

In step 2 ("Add your first prospect") add a secondary link/button **"Import a CSV instead"**
that jumps to the same import block (reuse the component or simply close onboarding and open
Settings focused on the Import section). Keep it simple; don't break the wizard.

## C. Gate

- `node --check static/app.js`.
- `git status` shows only `static/` changes (plus this brief if committed).
- Commit on `feat/csv-ui`: `feat(ui): CSV import preview + export actions in Settings`.
  Do not push or merge; do not touch `app/`, `tests/`.
- End with a 6-line summary: where the section is, the flow, element ids, anything not done.
