# Build brief — Slice 1: Workspace Product Profile (remove the hard-coded Mera.work)

You are working in `/home/sahil/voice-crm` on branch `feat/profile` (branched from `feat/sellable`).

Context: `docs/SELLABLE-PRD.md` §3 (`REQ-PROF-1`, `REQ-PROF-2`) defines this slice. Read it first.
GroundVoice is being turned into a multi-tenant SaaS for any B2B field-sales team. Today the
product is hard-coded to sell **Mera.work** (employee monitoring) in prompts, proof lines,
competitor regexes, deal titles and CRM labels. This slice makes every one of those strings come
from a **Product Profile** stored in the DB, seeded with the Mera.work preset so current
behaviour is unchanged until someone edits the profile.

**Scope of this slice: backend only.** No auth, no workspaces tables, no UI changes
(`static/*` untouched — the settings UI comes in a later slice). No Postgres migration.

## 1. New module `app/profile.py`

- `DEFAULT_PROFILE: dict` — the **Mera.work preset**, with at least:
  `product_name` ("Mera.work"), `crm_label` ("MeraCRM"), `category`
  ("employee monitoring software — attendance, timesheets, activity monitoring, productivity
  reporting"), `one_liner`, `pricing_model` ("annual per-seat INR plan, typically
  ₹15,000–₹1,20,000 per year"), `currency` ("INR"), `greeting`,
  `default_deal_title_tpl` ("{company} — {product_name} Plan"),
  `value_props` (list[str], 4–5, matching the current Mera.work messaging),
  `competitors` (list[str]: Time Champ, Time Doctor, DeskTime, Hubstaff, ActivTrak, We360.ai,
  EmpMonitor, Teramind, Insightful), `proof_points` (list[dict {industry, headline, metric}]),
  `discovery_questions` (dict slot → template string; slots: customer, decision_maker, budget,
  amount, employees, timeline, competitor, pain, next_step; templates may use `{company}`,
  `{customer}`, `{product}` placeholders and must reproduce today's Mera.work questions by
  default).
- `TEMPLATES: dict[str, dict]` — at least 4 presets, each `{slug, name, description, profile}`:
  `mera-work` (the default above), `b2b-saas`, `distribution` (industrial / wholesale
  distribution), `services` (agency / professional services). Non-Mera templates must be complete
  and realistic (product name, category, competitors, value props, questions) — they are what a
  new customer picks in onboarding.
- Functions: `get_profile() -> dict` (read row, merge over defaults so missing keys fall back),
  `save_profile(updates: dict) -> dict` (validate then persist), `apply_template(slug) -> dict`
  (404-able), `validate_profile(payload) -> dict` (raise ValueError with a precise message).
  Add a module `PROFILE_FIELDS` listing allowed keys. Do **not** cache across DB paths (tests use
  a fresh `DB_PATH` per test); a plain read per call is fine.
- Validation rules: `product_name` required, 1–80 chars; scalar strings ≤ 2000 chars;
  `value_props`/`competitors` lists of strings (max 25); `proof_points` list of dicts with
  `industry` + `headline`; `default_deal_title_tpl` must contain `{company}` or `{product_name}`;
  reject unknown keys; payload ≤ 32 KB.

## 2. DB — `app/db.py`

Add to `SCHEMA_SQL`:

```sql
CREATE TABLE IF NOT EXISTS product_profiles (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    template_slug TEXT,
    product_name TEXT NOT NULL,
    crm_label TEXT NOT NULL,
    category TEXT NOT NULL,
    one_liner TEXT NOT NULL DEFAULT '',
    pricing_model TEXT NOT NULL DEFAULT '',
    currency TEXT NOT NULL DEFAULT 'INR',
    greeting TEXT NOT NULL DEFAULT '',
    default_deal_title_tpl TEXT NOT NULL DEFAULT '{company} — {product_name} Plan',
    value_props TEXT NOT NULL DEFAULT '[]',
    competitors TEXT NOT NULL DEFAULT '[]',
    proof_points TEXT NOT NULL DEFAULT '[]',
    discovery_questions TEXT NOT NULL DEFAULT '{}',
    updated_at TEXT
);
```

`init_db()` seeds the default row when the table is empty (`INSERT OR IGNORE`), so a fresh DB and
every existing test DB behave exactly like Mera.work today.

## 3. API — `app/main.py`

- `GET /api/profile` → `{"profile": {...}, "template_slug": "mera-work"}`.
- `PUT /api/profile` (Pydantic model, all fields optional, unknown fields rejected) → validate,
  save, return the same shape; invalid → `400` with a clear detail.
- `GET /api/profile/templates` → `{"templates": [{"slug","name","description","profile"}]}`.
- `POST /api/profile/apply-template` `{"slug": "..."}` → `404` unknown slug, else saves + returns
  `{"profile": ..., "template_slug": ...}`.

## 4. Refactor — every hard-coded Mera.work / employee-monitoring string

Read the profile in each place (from `app.profile.get_profile()`), never a literal:

| File | Where | Change |
|---|---|---|
| `app/llm.py` | system prompt (~L92), competitor regexes (~L345, L817), `_local_extract_prep` (~L487–535), `_extract_coach_slot_updates` (~L1202–1238), `_build_local_human_ack` (~L1759), `_local_extract_coach` (~L1926–1949) | inject `product_name`/`category`; competitor regex = generic CRM names + `re.escape` of profile competitors; self-brand exclusion from `product_name`; local fallbacks use profile value props / product name instead of Mera.work & employee-monitoring talk. |
| `app/coach.py` | `get_proof_points` (~L403–509), `_pick_next_question` (~L539–632), `_build_coach_prompt` (~L690–765), `_insert_prospect_account` (~L1405), `reply` (~L2066), `sync_to_crm` (~L3086) | peer proof says "closed on {product_name}"; questions render from `profile["discovery_questions"]` with `{company}/{customer}/{product}` substitution and a generic fallback; prompt describes the profile's product; deal title from `default_deal_title_tpl`; "synced to {crm_label}". |
| `app/prep.py` | `call_prep` (~L79) | prompt built from product_name, category, pricing_model, value_props, competitors. |
| `app/planner.py` | `_build_extraction_prompt` (~L187) | product_name, category, currency. |
| `app/main.py` | `plan_prep` (~L240) | same as prep. |
| `app/crm.py` | `create_prospect` (~L525), `get_dashboard` (~L956), `get_crm_overview` (~L1348) | deal title template; product-aware detail text; `crm_name` = `profile["crm_label"]`. |

Rules:
- Default profile = Mera.work → **all 106 existing tests must still pass unmodified.** If a test
  breaks because a string changed, you changed behaviour — fix the code, not the test.
- After the refactor, `grep -n "Mera" app/*.py` must only hit `app/profile.py` (preset data and
  docstrings) — zero hits in llm/coach/crm/prep/planner/main.
- Keep the module style of the repo (typing `from __future__ import annotations`, small helpers,
  no new dependencies).

## 5. Tests — new `tests/test_product_profile.py`

Copy the client/fixture pattern from `tests/test_voice_speed.py` (tmp `DB_PATH`, `AUTO_SEED=0`,
no API keys, `seed_db`, `train_and_save`). The local rule engine is what runs with no keys.

1. `GET /api/profile` on a fresh DB → product_name `Mera.work`, crm_label `MeraCRM`; templates
   list has ≥4 slugs incl. `mera-work`, `b2b-saas`, `distribution`, `services`.
2. `PUT /api/profile` with a non-Mera product ("SolarGrid EPC", rooftop solar EPC, own
   competitors/value props/questions) → 200, persists, GET returns it.
3. Validation: empty `product_name` → 400; `default_deal_title_tpl` without a placeholder → 400;
   unknown key → 400.
4. `POST /api/profile/apply-template` with `b2b-saas` → 200 and profile switches; unknown slug
   (or missing `slug`) → 404 / 400.
5. **No-leak test** — with the SolarGrid profile set (local engine):
   - `POST /api/note` with "Had a call with Tata Power about a 2 MW rooftop plant, budget 45
     lakh, they want it live in March." → 200 and the JSON body contains no `mera`
     (case-insensitive) and no "employee monitoring"/"attendance";
   - `POST /api/coach/start` → 200: response (incl. first question/opening) has no `mera` and
     mentions the new product where a question is asked; then `POST /api/coach/{id}/reply` with
     "Budget is 45 lakh and the timeline is March" → no `mera`, no "employee monitoring";
   - `GET /api/crm/overview` → `crm_name` is the profile's `crm_label`, body has no `mera`;
   - confirm a plan (after step 5a yields a plan id) and check the created deal title uses the
     new product, and no `mera` in `GET /api/deals`.
6. Switching back (`apply-template mera-work`) restores `Mera.work` / `MeraCRM`.
7. `PUT /api/profile` is partial-safe: sending only `{"product_name": "X"}` keeps the rest.

## Gate before you finish

- `.venv/bin/python -m pytest -q` → all existing tests green **plus** the new file.
- `node --check static/app.js` (untouched, just to prove nothing broke).
- `grep -n "Mera" app/*.py` → only `app/profile.py`.
- Commit on `feat/profile`: `feat(profile): workspace product profile replaces hard-coded Mera.work`.
  Do not push, do not merge, do not edit `static/`, `pitch/`, `tests/` files other than the new one.
- End with a 6-line summary: files changed, test counts, any behaviour change on the default
  profile, and what is left for the next slice.
