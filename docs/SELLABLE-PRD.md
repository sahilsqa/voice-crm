# GroundVoice — Sellable Multi-Tenant SaaS Product Requirements (PRD)

**Status:** Draft for execution · **Branch:** `feat/sellable` · **Target:** Solo founder + AI coding agent  
**Baseline:** FastAPI (`app/main.py`, 31 routes), SQLite WAL (`app/db.py`, 11 tables), vanilla-JS SPA (`static/index.html` — 4 tabs: Home, AI Agent, Pipeline, CRM; `static/app.js`), GBDT scoring (`app/predict.py`, `app/model.joblib`), Sarvam Saaras v4 / Bulbul v4 Flash + DeepSeek, Docker + Caddy VPS, 14 pytest modules (`tests/`).

---

## 1. Vision & Positioning

**One-liner:** Voice-first CRM copilot that turns a field sales rep's 45-second post-meeting debrief into structured CRM updates, deal-gap coaching, win odds, and next-call prep—configured for any B2B product in 5 minutes.

**Sellable definition (testable):** A B2B sales leader who has never met us lands on `groundvoice.in`, creates a workspace, enters their product profile, invites 3 reps, imports leads via CSV, completes a voice debrief with confirmed CRM sync, and converts to a paid plan within 14 days without founder intervention (online payment deferred to Phase 2; early customers are invoiced manually and the operator sets the plan tier).

- **ICP:** Indian B2B field-sales teams of 3–50 reps (SaaS, industrial distribution, medical/pharma equipment, building materials, logistics, commercial interiors, HR/ERP vendors) selling ₹15k–₹10L ACV deals where reps live on mobile and hate desktop CRM entry.
- **Buyer vs. User:** **Buyer** is the Founder / VP Sales / Sales Manager (pays for pipeline visibility, faster rep onboarding, cleaner CRM data). **User** is the Field Sales Rep (uses hands-free voice debrief + pre-call coach on mobile; gets 4-minute CRM entry cut to 30 seconds).
- **Jobs-to-be-Done:** (1) Rep: *"Log my client visit while walking to my bike without typing into forms, and remind me what I forgot to ask."* (2) Manager: *"See real deal status, missing discovery slots, and win odds across my team without chasing reps on WhatsApp."*
- **Differentiation:** Built for Indian accents/Hinglish (`en-IN` / `hi-IN` via Sarvam Saaras v4 + Bulbul v4 Flash), conversational gap-filling coach (`app/coach.py`) rather than passive note transcription, deterministic confirmation before CRM write (`POST /api/plans/{id}/confirm`, `POST /api/coach/{id}/sync-crm`), and ₹999/seat pricing vs. US tools ($49–$100/seat).

| ID | Priority | Phase | Requirement |
|---|---|---|---|
| `REQ-VIS-1` | P0 | P1 | Remove all hard-coded Mera.work / MeraCRM / "Priya" assumptions from runtime code; every workspace runs on its own Product Profile and authenticated user identity. |
| `REQ-VIS-2` | P0 | P1 | Preserve core product invariants across all phases: voice-first capture, explicit confirmation before mutating CRM records, and idempotent CRM sync (`synced_state` / `plans.status`). |

---

## 2. Personas & Roles

Three workspace roles stored on `memberships.role`: `owner` (includes billing/admin; workspaces may have ≥1 `owner` or `admin`—merged into `owner` for Phase 1 simplicity, optional `admin` alias in Phase 2), `manager`, and `rep`.

| Action / Resource | `owner` | `manager` | `rep` |
|---|:---:|:---:|:---:|
| Manage billing, plan, GST details, delete workspace | ✓ | ✗ | ✗ |
| Invite/remove users, change roles | ✓ | Invite `rep` only | ✗ |
| Edit Product Profile & vertical template | ✓ | ✓ | Read-only |
| Manage webhooks, API keys, CRM integrations | ✓ | Read-only | ✗ |
| Import CSV leads / toggle sample dataset | ✓ | ✓ | ✗ |
| Export workspace CSV / JSON | ✓ | Team scope | Own records |
| View all deals, notes, dashboard KPIs, coach sessions | All workspace | Team / all reps | Own (`owner_user_id`) + shared accounts |
| Create/edit customers, deals, meetings, activities | All | All | Own + assigned |
| Run Voice/Note capture, AI Coach, Prep, Confirm sync | ✓ | ✓ | ✓ |
| View audit log & per-seat usage | ✓ | Team usage only | Own usage only |

| ID | Priority | Phase | Requirement |
|---|---|---|---|
| `REQ-ROLE-1` | P0 | P1 | Enforce RBAC via a FastAPI dependency `require_role(*roles)` derived from server-side session + active `workspace_id`; reject unauthorized actions with `403`. |
| `REQ-ROLE-2` | P0 | P1 | Replace all `rep: str = "Priya"` query/form/body parameters (`app/main.py`, `app/models.py`, `app/coach.py`, `app/crm.py`, `app/planner.py`) with authenticated `user.id` and `user.name`; remove the client-side `#rep-name-input` switcher from `static/index.html`. |
| `REQ-ROLE-3` | P1 | P2 | Add `manager_id` team scoping and a Manager Pipeline View filter (`All reps` / per-rep breakdown) on `/api/dashboard` and `/api/deals`. |

---

## 3. Product Profile & Vertical Templates

Every workspace owns a `product_profiles` record that parameterizes prompts, local rule fallbacks, discovery questions, proof copy, and UI labels. **Mera.work** ships as a seeded read-only template in `vertical_templates` (alongside 3 starter templates: *B2B SaaS*, *Industrial / Wholesale Distribution*, *Services / Agency*) so demo/existing behavior remains intact when selected.

### Schema: `product_profiles` & `vertical_templates`

```sql
CREATE TABLE product_profiles (
    id              UUID PRIMARY KEY,
    workspace_id    UUID NOT NULL UNIQUE REFERENCES workspaces(id) ON DELETE CASCADE,
    template_slug   TEXT NULL,                 -- e.g. 'mera-work', 'b2b-saas', 'custom'
    product_name    TEXT NOT NULL,             -- e.g. 'Mera.work'
    crm_label       TEXT NOT NULL DEFAULT 'Workspace CRM',
    category        TEXT NOT NULL,             -- e.g. 'employee monitoring software'
    one_liner       TEXT NOT NULL,             -- <= 200 chars
    pricing_model   TEXT NOT NULL,             -- e.g. 'Annual per-seat INR plan (₹15k–₹1.2L)'
    currency        TEXT NOT NULL DEFAULT 'INR',
    value_props     JSONB NOT NULL DEFAULT '[]',       -- list[str], 3-5 bullets
    objections      JSONB NOT NULL DEFAULT '[]',       -- list[{objection, counter}]
    competitors     JSONB NOT NULL DEFAULT '[]',       -- list[str], fed into competitor regex
    proof_points    JSONB NOT NULL DEFAULT '[]',       -- list[{industry, headline, metric}]
    discovery_slots JSONB NOT NULL DEFAULT '[]',       -- overrides for the 6-11 slot questions
    greeting        TEXT NOT NULL,             -- coach/home intro copy
    default_deal_title_tpl TEXT NOT NULL DEFAULT '{company} — {product_name} Plan',
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
```

### Exact Code Refactor Map (Hard-Coded Mera.work Removal)

| File | Symbol(s) | Current Hard-Coded Behavior | Required Change |
|---|---|---|---|
| `app/llm.py` | `_build_openai_chat_payload` (L92), `_local_extract_prep` (L487–535), `_KNOWN_COMPETITORS_RE` / `_SELF_BRAND_WORDS` (L769, L816–826), `_extract_coach_slot_updates` (L1202, L1235), `_build_local_human_ack` (L1759), `_local_extract_coach` (L1926–1949) | Hard-codes `"Mera.work"`, employee monitoring pain regexes, Hubstaff/DeskTime/We360 competitors, and Mera.work talking points. | Accept `profile: ProductProfile` parameter; build system prompt, competitor matcher (merging `profile.competitors` + generic CRM names), self-brand exclusion (`profile.product_name`), and fallback talking points/objections dynamically. |
| `app/coach.py` | `get_proof_points` (L403–509), `_pick_next_question` (L539–632), `_build_coach_prompt` (L690–765), `_insert_prospect_account` (L1405), `reply` (L2066), `sync_to_crm` (L3086) | Injects `"Mera.work"` in questions, proof strings (`"closed on Mera.work"`), default deal titles, and `"synced to MeraCRM"`. | Load workspace `ProductProfile`; render slot questions from `profile.discovery_slots` (falling back to generic B2B templates using `profile.product_name`); blend workspace CRM won deals with `profile.proof_points` when CRM has <2 peers; use `profile.crm_label`. |
| `app/prep.py` | `call_prep` (L79) | Hard-coded Mera.work prompt string. | Inject `profile.product_name`, `category`, `pricing_model`, `value_props`, `objections`; include `profile.updated_at` in `_snapshot_key()` so profile edits invalidate stale briefs. |
| `app/planner.py` | `_build_extraction_prompt` (L187) | Hard-coded `"Mera.work employee monitoring deals"`. | Inject `profile.product_name`, `profile.category`, and `profile.currency`. |
| `app/main.py` | `plan_prep` (L240), `lifespan` (L67–76) | Hard-coded Mera.work prompt; unconditional `AUTO_SEED` of Mera.work data. | Read workspace `ProductProfile` in `plan_prep`; remove global auto-seeding of Mera.work into production DB (seed only on explicit workspace sample-data toggle). |
| `app/crm.py` | `create_prospect` (L525), `get_dashboard` (L956), `get_crm_overview` (L1348) | Hard-codes `"{company} — Mera.work Plan"`, `"Mera.work peer proof"`, `"MeraCRM (Sample Live CRM)"`. | Format deal titles via `profile.default_deal_title_tpl`; use `profile.product_name` and `profile.crm_label`. |
| `static/index.html`, `static/app.js` | `#screen-crm` heading (L239), `#screen-coach` subcopy (L162), toasts & captions (`app.js` L1079, L2067, L2914, L3153, L4204, L5077, L5137) | Displays `"MeraCRM"`, `"Mera Coach"`, `"Priya"`. | Hydrate brand/CRM/coach labels and current user name from `GET /api/me` on SPA boot. |

| ID | Priority | Phase | Requirement |
|---|---|---|---|
| `REQ-PROF-1` | P0 | P1 | Create `product_profiles` + `vertical_templates` (including `mera-work`, `b2b-saas`, `distribution`, `services`) and `GET/PUT /api/workspace/profile` + `GET /api/templates`. |
| `REQ-PROF-2` | P0 | P1 | Refactor every file in the table above to accept `ProductProfile`; add regression test proving a non-Mera workspace (e.g. "SolarGrid EPC") produces zero `"Mera"` strings across plan, coach, prep, and CRM APIs. |
| `REQ-PROF-3` | P0 | P1 | Ship a Settings → Product Profile editor UI (template picker, fields for product name, category, one-liner, pricing model, value props, competitors, objections, proof points, and a live "Test coach opener" preview). |
| `REQ-PROF-4` | P2 | P3 | Support multiple product profiles per workspace (e.g. Product Line A vs B selectable per deal). |

---

## 4. Multi-Tenancy & Data Model

### Postgres vs. SQLite Decision

**Recommendation: Migrate to PostgreSQL 16 (single container in `docker-compose.yml`) in Phase 1.**

| Dimension | SQLite WAL (Current) | PostgreSQL 16 (Recommended) |
|---|---|---|
| Concurrency | Single writer; concurrent `/ws/stt` + `/api/coach/*/reply/stream` + Razorpay webhook + usage increment risks `database is locked` beyond ~10 active workspaces. | MVCC + row-level `SELECT ... FOR UPDATE` for atomic quota enforcement and idempotent webhook processing. |
| Schema evolution | Manual `_ensure_column` hacks in `app/db.py`; `PRAGMA foreign_keys=OFF`. | Alembic transactional DDL migrations; enforced `FOREIGN KEY (workspace_id)` constraints. |
| Backups & isolation | File-copy / Litestream; no per-tenant query plans or JSONB indexing. | `pg_dump` / WAL archiving to S3/R2; indexed `JSONB`; native UUIDs & `TIMESTAMPTZ`. |
| Solo-founder ops cost | Zero extra container. | +15 lines in `docker-compose.yml` (`postgres:16-alpine` on same VPS); ~1.5 days upfront port of `app/db.py` (`psycopg` v3 + `psycopg_pool`). |

*Tradeoff acknowledged:* Porting ~60 SQL queries in `app/crm.py`, `app/coach.py`, `app/planner.py`, `app/prep.py`, `app/enrich.py`, `app/predict.py` from `?` placeholders and `sqlite3.Row` to `psycopg` (`%s`, `dict_row`) takes ~1.5 days, but doing it once in Phase 1 avoids a painful live-data migration after the first paying customers sign up.

### Core Multi-Tenant Schema

All existing 11 domain tables (`customers`, `deals`, `notes`, `activities`, `events`, `enrichments`, `plans`, `predictions`, `prep_briefs`, `coach_sessions`, `coach_messages`) gain `workspace_id UUID NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE` plus composite index `(workspace_id, id)` (and `(workspace_id, created_at DESC)` for timeline queries). `customers`, `deals`, `notes`, `plans`, `coach_sessions` also gain `owner_user_id UUID REFERENCES users(id)` and `is_sample BOOLEAN NOT NULL DEFAULT false` (to wipe sample data cleanly).

```sql
CREATE TABLE workspaces (
    id                      UUID PRIMARY KEY,
    name                    TEXT NOT NULL,
    slug                    TEXT NOT NULL UNIQUE,
    plan_tier               TEXT NOT NULL DEFAULT 'trial', -- trial|starter|growth|scale|suspended
    seat_limit              INT NOT NULL DEFAULT 3,
    trial_ends_at           TIMESTAMPTZ NOT NULL,
    gstin                   TEXT NULL,
    billing_email           TEXT NULL,
    billing_address         JSONB NULL,
    sample_seeded           BOOLEAN NOT NULL DEFAULT false,
    signup_utm              JSONB NULL,
    onboarding_completed_at TIMESTAMPTZ NULL,
    profile_completed_at    TIMESTAMPTZ NULL,
    first_capture_at        TIMESTAMPTZ NULL,
    first_confirm_at        TIMESTAMPTZ NULL,
    converted_at            TIMESTAMPTZ NULL,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT now(),
    deleted_at              TIMESTAMPTZ NULL
);

CREATE TABLE users (
    id              UUID PRIMARY KEY,
    email           TEXT NOT NULL UNIQUE,          -- stored lowercase
    name            TEXT NOT NULL,
    password_hash   TEXT NOT NULL,                 -- Argon2id
    email_verified  BOOLEAN NOT NULL DEFAULT false,
    is_superadmin   BOOLEAN NOT NULL DEFAULT false,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_login_at   TIMESTAMPTZ NULL
);

CREATE TABLE memberships (
    id              UUID PRIMARY KEY,
    workspace_id    UUID NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    user_id         UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    role            TEXT NOT NULL CHECK (role IN ('owner','manager','rep')),
    manager_user_id UUID NULL REFERENCES users(id),
    status          TEXT NOT NULL DEFAULT 'active', -- active|deactivated
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (workspace_id, user_id)
);

CREATE TABLE invites (
    id              UUID PRIMARY KEY,
    workspace_id    UUID NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    email           TEXT NOT NULL,
    role            TEXT NOT NULL CHECK (role IN ('owner','manager','rep')),
    token_hash      TEXT NOT NULL UNIQUE,          -- SHA-256 of opaque token
    invited_by      UUID NOT NULL REFERENCES users(id),
    expires_at      TIMESTAMPTZ NOT NULL,          -- 7 days
    accepted_at     TIMESTAMPTZ NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE sessions (
    id              TEXT PRIMARY KEY,              -- SHA-256 of 32-byte cookie token
    user_id         UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    workspace_id    UUID NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    ip_address      TEXT NULL,
    user_agent      TEXT NULL,
    expires_at      TIMESTAMPTZ NOT NULL,          -- 30-day sliding
    revoked_at      TIMESTAMPTZ NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
```

### Conversion Model (`app/predict.py`, `app/model.joblib`) Scoping

- **Phase 1–2:** Shared global base `app/model.joblib` scores every workspace; `similar` won deals in `predict.score_features()` **must** be filtered strictly by `workspace_id` (falling back to anonymized synthetic benchmark stats only when the workspace has <3 won deals—never leaking another tenant's company names or deal values).
- **Phase 3:** Per-workspace fine-tuned `models/{workspace_id}.joblib` triggered automatically once a workspace accumulates ≥50 closed deals (`won IS NOT NULL`).

| ID | Priority | Phase | Requirement |
|---|---|---|---|
| `REQ-DATA-1` | P0 | P1 | Provision Postgres 16 in `docker-compose.yml`, migrate `app/db.py` to `psycopg` v3 + connection pool, and manage schema via Alembic (`alembic/`). |
| `REQ-DATA-2` | P0 | P1 | Add `workspace_id` to all 11 existing tables and enforce tenant scoping in every query helper (`crm.py`, `coach.py`, `planner.py`, `prep.py`, `enrich.py`, `predict.py`); write automated cross-tenant isolation tests verifying Tenant B receives `404` for every Tenant A resource ID. |
| `REQ-DATA-3` | P0 | P1 | Write one-time migration script `scripts/migrate_sqlite_to_pg.py` to import the existing demo SQLite DB into a dedicated `demo` workspace so zero legacy data is lost. |
| `REQ-DATA-4` | P0 | P1 | Remove cross-tenant leak risk in `app/predict.py`: scope `similar` deals query to `workspace_id` and make `FALLBACK_WON_DEALS` clearly labeled generic benchmarks (or omit until workspace has won deals). |
| `REQ-DATA-5` | P2 | P3 | Add per-workspace background retraining job (`scripts/train.py --workspace-id`) for Scale/Pro workspaces with ≥50 closed deals. |

---

## 5. Auth & Security

### Login Method Decision: Email + Password (Primary)

**Choice:** Email + Password (`argon2-cffi`, Argon2id) with email verification and password-reset links (Phase 1); Google OAuth / magic link added as optional convenience in Phase 2.  
**Tradeoff:** Magic-link-only is simpler to build, but Indian field reps switching between desktop work email and mobile 4G browsers experience high friction and spam-filter delays. Passwords paired with a 30-day sliding `HttpOnly` cookie minimize daily re-auth while supporting instant mobile login.

### Security Architecture & Endpoints

- **Auth routes:** `POST /api/auth/signup`, `POST /api/auth/login`, `POST /api/auth/logout`, `GET /api/me`, `POST /api/auth/verify-email`, `POST /api/auth/forgot-password`, `POST /api/auth/reset-password`, `POST /api/workspace/invites`, `POST /api/invites/{token}/accept`.
- **Sessions & Cookies:** Opaque 32-byte random token (`secrets.token_urlsafe(32)`), SHA-256 hashed in `sessions.id`; cookie `gv_session` set `HttpOnly`, `Secure` (prod), `SameSite=Lax`, `Path=/`, 30-day sliding TTL. WebSocket `/ws/stt` validates the same `gv_session` cookie on handshake and closes with `4401` if unauthenticated.
- **CSRF:** `SameSite=Lax` + double-submit `X-CSRF-Token` header on all state-changing `POST`/`PATCH`/`PUT`/`DELETE` API routes (exempting `/api/webhooks/*` which verify HMAC signatures, and `/api/v1/*` bearer API keys).
- **Rate Limiting:** In-process token bucket (or Postgres/Redis-free sliding window middleware) keyed by IP + user/workspace: auth endpoints `10 req/min/IP`, `/api/voice` & `/api/coach/*/voice` `20 req/min/user`, `/ws/stt` max `2 concurrent sockets/user`.
- **Audit Log:** Append-only `audit_logs (id, workspace_id, actor_user_id, action, target_type, target_id, metadata JSONB, ip, created_at)` recording logins, role changes, invites, billing changes, CSV imports/exports, API key creation, and workspace deletion.
- **DPDP Act 2023 & GDPR Basics:**
  - Explicit consent checkbox at signup + link to Privacy Policy & Terms naming subprocessors (Sarvam AI, DeepSeek, Apollo, Razorpay, transactional email provider).
  - **PII in transcripts:** Audio buffers are processed in memory/tempdir (`app/stt.py`) and immediately deleted—never stored persistently. Raw transcripts in `notes.transcript`, `plans.transcript`, `coach_messages.content` are auto-purged past workspace retention window (`90d` / `1y` / `3y`) by a daily cron, keeping structured CRM fields intact.
  - **Data export & deletion:** `GET /api/workspace/export` streams a ZIP of workspace JSON/CSV tables (owner only); `DELETE /api/workspace` soft-deletes immediately, revokes all sessions, cancels Razorpay subscription, and hard-purges rows after 14 days (DPDP right to erasure).
  - **Encryption at rest:** LUKS/cloud block-volume encryption on VPS Postgres volume + AES-256-GCM application-level encryption (`cryptography.fernet` using `APP_ENCRYPTION_KEY`) for stored webhook signing secrets, third-party OAuth tokens, and API keys.

| ID | Priority | Phase | Requirement |
|---|---|---|---|
| `REQ-AUTH-1` | P0 | P1 | Implement email+password signup/login/logout, Argon2id hashing, email verification, and password reset via transactional email (Resend / Postmark / SES). |
| `REQ-AUTH-2` | P0 | P1 | Implement `HttpOnly` `SameSite=Lax` session cookies, CSRF header validation, and `/ws/stt` WebSocket authentication. |
| `REQ-AUTH-3` | P0 | P1 | Implement team invite flow (`POST /api/workspace/invites` → email link → set password + join workspace) respecting `workspaces.seat_limit`. |
| `REQ-AUTH-4` | P0 | P1 | Add per-IP and per-user rate limiting middleware on auth, voice, TTS, and LLM endpoints. |
| `REQ-AUTH-5` | P0 | P1 | Add `audit_logs` table, consent capture at signup, subprocessor disclosure, owner full-workspace export (`GET /api/workspace/export`), and workspace deletion + 14-day purge job. |
| `REQ-AUTH-6` | P1 | P2 | Add automated transcript retention purge job matching plan tier (90d / 1y / 3y) and optional PII redaction toggle (mask phone/email in LLM prompts). |

---

## 6. Onboarding

First-time users must reach their **"aha" moment (first voice/text debrief → confirmed CRM update)** in under 5 minutes without calling support.

### First-Run Wizard Flow (`GET /app/onboarding`)

1. **Workspace & Role (30s):** Company name, team size band, primary language (`en-IN` / `hi-IN` / auto).
2. **Product Profile (90s):** Pick a vertical preset (*Mera.work*, *B2B SaaS*, *Industrial Distribution*, *Services*) or fill 4 required fields (Product name, 1-line pitch, pricing range, top 2 competitors). AI auto-drafts initial value props, objections, and discovery questions; user reviews & saves.
3. **Leads Setup (60s):** Choose **Import CSV** (column mapper for Name, Company, Phone, Email, Stage, Amount), **Load 8 sample accounts** (tagged `is_sample=true` with a persistent banner *"Sample data active — Clear sample data"*), or **Start empty**.
4. **First Capture (60s):** Guided prompt on the AI Agent screen: tap the mic (or paste a 1-sentence note) → review extracted plan → click **Confirm & write** → celebrate with receipt (`Saved · Took 18s`).

### Empty States & Activation Checklist

- **Empty states:** Pipeline, Home Meetings, and CRM tabs render crisp action cards (*"Import leads CSV"*, *"Add your first prospect"*, *"Record a 30s debrief"*) rather than blank lists or Mera.work sample rows.
- **Persistent 4-step Activation Checklist** on Home tab (dismissible once 4/4 done): (1) Configure product profile, (2) Add or import ≥1 customer, (3) Complete & confirm 1 voice/note capture, (4) Invite a teammate (optional for 1-seat Starter).

| ID | Priority | Phase | Requirement |
|---|---|---|---|
| `REQ-ONB-1` | P0 | P1 | Build 4-step onboarding wizard gated by `workspaces.onboarding_completed_at IS NULL`, saving progress per step. |
| `REQ-ONB-2` | P0 | P1 | Add `POST /api/workspace/sample-data` (seed 8 vertical-matched sample records with `is_sample=true`) and `DELETE /api/workspace/sample-data` (wipe only `is_sample=true` rows, preserving real captures). |
| `REQ-ONB-3` | P0 | P1 | Replace all hardcoded empty views in `static/app.js` with actionable empty states and a dismissible Home activation checklist. |

---

## 7. Billing & Packaging

> **Decision (30 Dec 2026): online billing is deferred out of Phase 1.** Phase 1 ships the plan/pricing model, the trial clock, seat and usage limits, and an operator-set `plan_tier` (manual invoice / comp). Razorpay checkout, webhooks, GST invoicing and dunning move to Phase 2. The rest of this section stays as the target design for that phase.

### Pricing & Plan Tiers (INR, excl. 18% GST)

Annual billing gives **20% off** (2 months free). **No permanent free tier**—live STT/TTS has non-zero per-minute COGS and free voice endpoints attract abuse. Instead: **14-day full-featured free trial** (no credit card upfront; capped at 3 seats, 30 captures, 45 live voice min, 25k TTS chars → worst-case trial COGS ₹95/workspace).

| Attribute | Trial (14 days) | Starter | Growth (Recommended) | Scale |
|---|---|---|---|---|
| **Monthly / seat** | ₹0 | **₹999** | **₹1,999** | **₹3,499** |
| **Annual / seat** | — | **₹799** (₹9,588/yr) | **₹1,599** (₹19,188/yr) | **₹2,799** (₹33,588/yr) |
| **Seat bounds** | Up to 3 | 1–5 seats | Min 3 seats (up to 25) | Min 5 seats (unlimited) |
| **Captures / seat / mo** | 30 total | 100 | 300 | 750 |
| **Live voice STT / seat / mo** | 45 min total | 120 min | 360 min | 750 min |
| **TTS spoken / seat / mo** | 25k chars total | 60k chars | 180k chars | 400k chars |
| **LLM tokens / seat / mo** | 200k total | 500k | 1.5M | 3.5M |
| **Transcript retention** | 14 days | 90 days | 1 year | 3 years |
| **Enrichment** | Mock/basic | Basic domain | Apollo live (50/seat/mo) | Apollo live (100/seat/mo) |
| **Features unlocked** | All Growth features | Built-in CRM, 1 profile, CSV import/export | + Manager rollups, Webhooks, API keys, custom templates | + External CRM sync (P2), per-workspace ML model (P3), Audit export |

### Unit Economics (Per Seat / Month, Monthly Plan)

Verified unit costs from current stack (`README.md`, provider pricing):
- **Sarvam Saaras v4 STT:** ₹0.49 / min
- **Sarvam Bulbul v4 Flash TTS:** ₹2.00 / 1,000 chars
- **DeepSeek (`deepseek-chat`) LLM:** ~₹55 / 1M blended tokens (~80% input ₹23/M + 20% output ₹95/M; ~₹0.25 per 3-turn session)
- **Apollo live lookup:** ~₹3.50 / uncached account (30-day cache in `enrichments`)
- **Razorpay fee:** 2.36% of gross (2% + 18% GST on fee)
- **VPS + Postgres + backups:** ~₹3,000/mo fixed (~₹60/seat at 50 paying seats; ₹15/seat at 200 seats)

| Tier (Price/seat) | Typical Use (45% quota) COGS | Typical Gross Margin | Worst-Case (100% quota) COGS | Worst-Case Margin |
|---|---:|---:|---:|---:|
| **Starter (₹999)** | ₹27 STT + ₹54 TTS + ₹12 LLM + ₹24 PG = **₹117** | **88.3%** | ₹59 + ₹120 + ₹28 + ₹24 = **₹231** | **76.9%** |
| **Growth (₹1,999)** | ₹79 STT + ₹162 TTS + ₹37 LLM + ₹79 Apollo + ₹47 PG = **₹404** | **79.8%** | ₹176 + ₹360 + ₹83 + ₹175 + ₹47 = **₹841** | **57.9%** |
| **Scale (₹3,499)** | ₹165 STT + ₹360 TTS + ₹87 LLM + ₹158 Apollo + ₹83 PG = **₹853** | **75.6%** | ₹368 + ₹800 + ₹193 + ₹350 + ₹83 = **₹1,794** | **48.7%** |

*Even at 100% worst-case quota saturation on annual pricing (20% lower revenue), every tier remains ≥36% gross margin.*

### Payment Gateway Choice: Razorpay (Primary) vs. Stripe India

**Choice: Razorpay Subscriptions** for Phase 1–2; keep behind `app/billing_provider.py` interface so Stripe can be added in Phase 3 for USD/global workspaces.  
**Reasoning:** Stripe India remains invite-only for new Indian entities and has friction with RBI e-mandates. Razorpay provides instant Indian entity onboarding, UPI AutoPay + cards + netbanking recurring mandates, T+2 INR settlement, and GST-compliant invoice generation.

### Trial Rules, Seat Metering, GST & Dunning

- **Trial expiry:** Days 11 and 13 trigger reminder emails + in-app banner. On Day 15 without an active subscription, workspace enters **read-only mode** (can browse/export CRM data, cannot start voice/AI captures or write updates) for 30 days before archival.
- **Seat metering:** Active `memberships` (`status='active'`) + pending invites count toward `seat_limit`. Adding a seat mid-cycle updates Razorpay subscription quantity with immediate proration; removing a seat reduces quantity at next billing cycle.
- **GST invoicing:** Capture legal company name, optional 15-char `GSTIN` (validated by regex), and billing state (determines CGST+SGST 9%+9% for intra-state vs. IGST 18% inter-state; SAC code `998314`).
- **Webhooks & Dunning:** `POST /api/webhooks/razorpay` verifies `X-Razorpay-Signature` (HMAC-SHA256), stores `event_id` in `billing_events` for idempotency, handles `subscription.activated`, `subscription.charged`, `subscription.pending`, `subscription.halted`, `subscription.cancelled`. Failed renewals allow a 7-day grace period with retries on Days 1, 3, 5 before switching to read-only.

```sql
CREATE TABLE subscriptions (
    id                  UUID PRIMARY KEY,
    workspace_id        UUID NOT NULL UNIQUE REFERENCES workspaces(id) ON DELETE CASCADE,
    provider            TEXT NOT NULL DEFAULT 'razorpay',
    provider_cust_id    TEXT NULL,
    provider_sub_id     TEXT NULL UNIQUE,
    plan_tier           TEXT NOT NULL,            -- starter|growth|scale
    billing_cycle       TEXT NOT NULL,            -- monthly|annual
    seats               INT NOT NULL DEFAULT 1,
    status              TEXT NOT NULL,            -- trialing|active|past_due|halted|cancelled
    current_period_start TIMESTAMPTZ NULL,
    current_period_end  TIMESTAMPTZ NULL,
    cancel_at_period_end BOOLEAN NOT NULL DEFAULT false,
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);
```

| ID | Priority | Phase | Requirement |
|---|---|---|---|
| `REQ-BILL-1` | P0 | P2 | Integrate Razorpay Subscriptions (`POST /api/billing/checkout`, `POST /api/billing/seats`, `POST /api/billing/cancel`, `POST /api/webhooks/razorpay`) with HMAC verification and idempotent `billing_events` log. |
| `REQ-BILL-2` | P0 | P2 | Enforce 14-day trial window, automated Day 11/13 expiry emails, and read-only lock on expired/halted workspaces while preserving data export. |
| `REQ-BILL-3` | P0 | P2 | Build Settings → Billing UI showing current plan, seat count, usage meters, upgrade/downgrade modal, GSTIN/billing address form, and downloadable GST invoice links. |
| `REQ-BILL-4` | P2 | P3 | Add Stripe adapter behind `app/billing_provider.py` for USD/non-INR international workspaces. |

---

## 8. Usage Metering & Limits

Every paid AI/voice call writes a lightweight usage row and updates the workspace's monthly counter table atomically so caps are enforced in <5 ms.

```sql
CREATE TABLE usage_events (
    id              BIGSERIAL PRIMARY KEY,
    workspace_id    UUID NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    user_id         UUID NULL REFERENCES users(id),
    metric          TEXT NOT NULL, -- capture|stt_seconds|tts_chars|llm_input_tokens|llm_output_tokens|apollo_lookup
    quantity        INT NOT NULL,
    est_cost_paise  INT NOT NULL DEFAULT 0,
    ref_id          TEXT NULL,     -- session_id / plan_id
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE usage_monthly (
    workspace_id    UUID NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    period_ym       TEXT NOT NULL, -- e.g. '2026-12'
    captures        INT NOT NULL DEFAULT 0,
    stt_seconds     INT NOT NULL DEFAULT 0,
    tts_chars       INT NOT NULL DEFAULT 0,
    llm_tokens      INT NOT NULL DEFAULT 0,
    apollo_lookups  INT NOT NULL DEFAULT 0,
    est_cost_paise  INT NOT NULL DEFAULT 0,
    PRIMARY KEY (workspace_id, period_ym)
);
```

- **Where metered & enforced:**
  - `captures`: incremented on `POST /api/note`, `POST /api/voice`, and `POST /api/coach/start` (pre-check before LLM call).
  - `stt_seconds`: metered in `app/stt.py` (audio duration) and `app/live_stt.py` (PCM byte count ÷ `32000` bytes/sec on `/ws/stt` flush/close; active WS enforces a 15-min single-call cap).
  - `tts_chars`: metered in `app/tts.py` (`len(cleaned)` in `_prepare_request`).
  - `llm_tokens`: read from OpenAI-compatible `body["usage"]` in `app/llm.py` (`_call_openai_compatible` and `stream_structured` with `stream_options: {"include_usage": true}`), falling back to `len(text)//4`.
- **Soft vs. Hard caps:** Workspace quota = `plan_seat_quota × active_seats` (pooled across the workspace so heavy reps don't stall while light reps sit idle).
  - **80% soft cap:** In-app amber banner + email to workspace `owner`.
  - **100% hard cap:** Returns HTTP `402 Payment Required` (or WS close `4402`) with upgrade CTA; **graceful degradation** option: when TTS or live STT cap hits 100%, text-mode coach and CRM reads continue working if capture/LLM budget remains.

| ID | Priority | Phase | Requirement |
|---|---|---|---|
| `REQ-USE-1` | P0 | P1 | Create `usage_events` and `usage_monthly`, instrument `app/stt.py`, `app/live_stt.py`, `app/tts.py`, `app/llm.py`, and `app/enrich.py`, and record estimated cost in paise. |
| `REQ-USE-2` | P0 | P1 | Enforce pooled workspace soft (80% warning) and hard (100% `402` / WS `4402`) limits via a shared `check_quota(workspace_id, metric)` guard before invoking external paid APIs. |
| `REQ-USE-3` | P0 | P1 | Expose `GET /api/workspace/usage` for the Billing UI progress bars and per-rep breakdown. |

---

## 9. CRM Surface & Integrations

GroundVoice must work standalone as a crisp lightweight CRM for SMBs without one, while playing cleanly with existing CRMs as teams grow.

- **Native CRM polish (Tab 3 `#screen-crm` + Tab 2 `#screen-pipeline`):**
  - Inline edit/delete for customers, deals (stage, amount, owner, competitor, close date), notes, tasks, and meetings; bulk assign owner rep; stage-filter + search + pagination (current `list_deals` and `get_crm_overview` return unbounded lists).
- **CSV Import & Export (P0 / P1):**
  - `POST /api/import/csv`: upload CSV (≤5 MB / 5,000 rows), dry-run preview with column mapping (`name`, `company`, `phone`, `email`, `city`, `industry`, `stage`, `amount`), duplicate detection by email/phone/company, transactional insert.
  - `GET /api/export/csv?entity=customers|deals|notes|activities`: UTF-8 BOM CSV download scoped to workspace & role.
- **Outbound Webhooks & API Keys (P1 / Phase 2):**
  - `webhooks (id, workspace_id, url, secret_enc, events JSONB, active, created_at)` firing signed (`X-GroundVoice-Signature`) JSON payloads with 3x exponential retry on `plan.confirmed`, `coach.synced`, `deal.stage_changed`, `meeting.created`.
  - `api_keys (id, workspace_id, name, prefix, key_hash, scopes, last_used_at, revoked_at)` authenticating `/api/v1/*` endpoints (read deals/notes, push leads from web forms/IndiaMART/WhatsApp bots via Zapier/Make).
- **Calendar & Email (P1 / Phase 2):**
  - Phase 1: `.ics` calendar file download + `mailto:` follow-up draft button on every confirmed meeting/plan (zero OAuth complexity).
  - Phase 2: Optional Google Calendar OAuth push for booked meetings (`events` → Google Calendar event ID stored on `events.external_id`).
- **External CRM Sync (P2 / Phase 3):**
  - Bi-directional contact pull + idempotent deal/note/task push for **Zoho CRM** (highest Indian SMB share), **HubSpot**, and **Pipedrive** via a pluggable `CRMAdapter` interface mapping `synced_state` keys to external record IDs.

| ID | Priority | Phase | Requirement |
|---|---|---|---|
| `REQ-CRM-1` | P0 | P1 | Add pagination, edit/delete endpoints (`PATCH/DELETE /api/customers/{id}`, `PATCH/DELETE /api/deals/{id}`), and CSV import/export (`POST /api/import/csv`, `GET /api/export/csv`). |
| `REQ-CRM-2` | P0 | P1 | Add `.ics` download (`GET /api/events/{id}/ics`) for meetings booked via Coach or Log plan. |
| `REQ-CRM-3` | P1 | P2 | Implement workspace API keys (`/api/workspace/api-keys`) and signed outbound webhooks with retry queue (`webhook_deliveries`). |
| `REQ-CRM-4` | P1 | P2 | Add Google Calendar OAuth sync for meetings scheduled in GroundVoice. |
| `REQ-CRM-5` | P2 | P3 | Implement external CRM adapters (Zoho CRM first, then HubSpot, Pipedrive) reusing `coach_sessions.synced_state` and `plans.status` idempotency. |

---

## 10. Marketing Site & Route Architecture

Served by the same FastAPI app (zero extra hosting, zero JS framework build step) using static HTML/CSS in `static/marketing/` so SEO pages render instantly with full meta/OG tags.

### URL & Route Split

| Path | Auth | Purpose |
|---|---|---|
| `/` | Public (redirects to `/app` if valid `gv_session`) | Landing page |
| `/pricing` | Public | INR plan comparison table, monthly/annual toggle, FAQ |
| `/how-it-works` | Public | 60-second embedded demo video + interactive audio sample ("Before: 40s Hinglish voice clip → After: Confirmed CRM update + win score") |
| `/login`, `/signup`, `/forgot-password`, `/invite/{token}` | Public | Auth flows |
| `/legal/privacy`, `/legal/terms` | Public | DPDP Act 2023 privacy policy, subprocessors, terms, refund policy |
| `/app` (and `/app/*`) | Authenticated (`gv_session`) | Current GroundVoice SPA (`static/index.html`) |
| `/admin` | Authenticated (`is_superadmin=true`) | Operator back-office |

### What a Visitor Must See to Buy

1. **Above-the-fold clarity:** 1-sentence value prop, 30-second silent autoplay loop/video of a mobile voice debrief updating a deal, and a single **"Start 14-day free trial (No card needed)"** CTA.
2. **Proof it works on Indian accents:** Playable real Hinglish/Indian-English voice clip paired with the exact extracted deal stage, INR amount, follow-up task, and coach gap question.
3. **Transparent INR pricing:** Exact ₹999 / ₹1,999 / ₹3,499 per-seat numbers with GST note and calculator for 5/10/20 reps.
4. **Trust & control:** Explicit callout *"Nothing touches your CRM until the rep taps Confirm"*, DPDP compliance summary, and instant CSV export guarantee.

| ID | Priority | Phase | Requirement |
|---|---|---|---|
| `REQ-MKT-1` | P0 | P1 | Move authenticated SPA from `/` to `/app` (`app/main.py`) and serve static marketing pages at `/`, `/pricing`, `/how-it-works`, `/legal/privacy`, `/legal/terms`. |
| `REQ-MKT-2` | P0 | P1 | Include interactive sample voice-to-CRM demo widget (pre-recorded, zero API cost) and direct `/signup` funnel with UTM parameter persistence onto `workspaces.signup_utm`. |

---

## 11. Operator Admin / Back-Office

A minimal server-rendered or vanilla-JS panel at `/admin` gated by `users.is_superadmin = true` (plus optional IP allowlist / basic-auth layer in Caddy) so the solo founder can support customers without running raw SQL in production.

| View / Action | Endpoint | Purpose |
|---|---|---|
| Workspaces overview | `GET /api/admin/workspaces` | Filterable table: workspace name, owner email, plan tier, status, seats, trial end, MTD captures, MTD est. API cost (₹), last active timestamp. |
| Workspace detail & usage | `GET /api/admin/workspaces/{id}` | Per-metric MTD burn vs. quota, estimated gross margin, recent `billing_events`, recent errors. |
| Support actions | `POST /api/admin/workspaces/{id}/extend-trial` | Extend trial by N days (writes to `audit_logs`). |
| Quota / plan override | `POST /api/admin/workspaces/{id}/override` | Temporarily bump quota or grant comped seats for pilot customers. |
| Suspend / reactivate | `POST /api/admin/workspaces/{id}/status` | Kill-switch abusive workspace (blocks paid APIs immediately). |
| Read-only impersonation | `POST /api/admin/impersonate` | Time-boxed (15 min) read-only support view with visible red banner and mandatory reason logged to `audit_logs`. |

| ID | Priority | Phase | Requirement |
|---|---|---|---|
| `REQ-ADM-1` | P0 | P1 | Build `/admin` dashboard and `/api/admin/*` routes gated by `is_superadmin` with workspace list, MTD usage/COGS, extend-trial, quota override, and suspend actions. |
| `REQ-ADM-2` | P1 | P2 | Add 15-minute audited read-only impersonation and one-click failed-webhook replay. |

---

## 12. Reliability, CI & Release Engineering

Replace manual `tar + scp + docker compose up --build` with boring, repeatable solo-founder ops on the existing VPS.

- **Migrations:** Alembic runs automatically as a pre-start step (`alembic upgrade head`) in a dedicated release command or container entrypoint with an advisory lock (`pg_advisory_lock`) so deploys never corrupt schema.
- **Backups:** Daily `pg_dump -Fc` cron compressed + encrypted (`age`/`gpg`) and uploaded via `rclone` to Cloudflare R2 / S3 (30-day retention) + weekly automated restore test into a scratch Postgres container.
- **Monitoring & Alerting:**
  - Enhance `GET /api/health` to verify Postgres connectivity (`SELECT 1`) and return `503` if degraded (without leaking secrets).
  - External uptime check (UptimeRobot / BetterStack free tier) pinging `/api/health` every 60s → Telegram/email alert.
  - Sentry (free tier) for Python unhandled exceptions + JS errors; structured JSON request logging (`request_id`, `workspace_id`, `user_id`, `latency_ms`, `engine`).
  - Daily budget watchdog cron alerting founder if daily Sarvam/DeepSeek spend exceeds threshold (e.g. ₹2,000/day).
- **Staging & CI/CD:**
  - GitHub Actions on PR/push: `ruff check`, `pytest` (against ephemeral Postgres service container), Docker image build check.
  - Staging environment at `staging.groundvoice.in` (separate Compose stack + DB on same VPS or small secondary VPS) auto-deployed on `main`; production deployed via tagged release (`v*`) pulling prebuilt GHCR image with zero-downtime Caddy reload and one-command rollback (`docker compose up -d` on previous image tag).

| ID | Priority | Phase | Requirement |
|---|---|---|---|
| `REQ-OPS-1` | P0 | P1 | Add GitHub Actions CI (`pytest` with Postgres, lint, Docker build) and tag-based SSH deploy workflow replacing manual `tar + scp`. |
| `REQ-OPS-2` | P0 | P1 | Set up automated daily encrypted `pg_dump` to R2/S3, Sentry error tracking, structured JSON logs, and `/api/health` DB check + uptime alerting. |
| `REQ-OPS-3` | P1 | P2 | Provision `staging.groundvoice.in` stack with Razorpay test-mode keys and automated weekly backup restore verification. |

---

## 13. Metrics & Instrumentation

Computed nightly from Postgres (`workspaces`, `usage_events`, `plans`, `coach_sessions`, `subscriptions`) and surfaced in `/admin/metrics` (no heavy third-party BI tool needed in Phase 1).

| Category | Metric | Formula / Source | Phase 1 Target |
|---|---|---|---|
| **Activation Funnel** | Signup → Profile → First Capture → Confirmed Sync | % of new workspaces completing each step within 48h | ≥40% reach Confirmed Sync |
| **Conversion** | Trial → Paid (14-day) | Active paid subs ÷ trials ended | ≥12% self-serve |
| **Engagement** | Weekly Active Reps (WAR) | Users with ≥3 confirmed captures/syncs in last 7d | ≥60% of paid seats |
| **Retention** | 30-day Logo & Net Dollar Retention | Workspaces still active/paying at Day 30 / Month 3 | ≥85% M1 retention |
| **Unit Economics** | Per-Workspace Gross Margin | `(MRR - Razorpay_fee - sum(est_cost_paise)) / MRR` | ≥75% blended |
| **Voice Quality** | Turn latency & Fallback rate | P95 `/ws/stt` → first TTS audio; % sessions falling back from WS to upload | P95 <2.5s; fallback <10% |
| **Sentiment** | Micro-NPS / CSAT | Single in-app 1–5 prompt after 10th confirmed capture + optional text | ≥4.2 / 5 |

| ID | Priority | Phase | Requirement |
|---|---|---|---|
| `REQ-MET-1` | P0 | P1 | Track funnel timestamps on `workspaces` (`profile_completed_at`, `first_capture_at`, `first_confirm_at`, `converted_at`) and display cohort funnel + margin table in `/admin`. |
| `REQ-MET-2` | P1 | P2 | Add non-intrusive 1–5 satisfaction prompt after a rep's 10th confirmed capture (`feedback_responses` table). |

---

## 14. Phase Plan & Out of Scope

Sized for **one developer + AI coding agent** working full-time (~3–4 weeks total to launch Phase 1).

| Phase | Target Duration | Core Deliverables | Exit / Acceptance Criteria |
|---|---|---|---|
| **Phase 1: Sellable MVP** | 12–15 days | Core invariants (`REQ-VIS-1..2`); Postgres 16 + Alembic (`REQ-DATA-1..4`); Auth/RBAC/Security (`REQ-AUTH-1..5`, `REQ-ROLE-1..2`); Product Profile + Mera.work preset refactor (`REQ-PROF-1..3`); Onboarding + Sample toggle (`REQ-ONB-1..3`); Trial clock + plan/seat/usage limits with operator-set plan tier (`REQ-BILL-2` logic only, no gateway); Usage metering & caps (`REQ-USE-1..3`); Native CRM polish + CSV + `.ics` (`REQ-CRM-1..2`); Marketing site (`REQ-MKT-1..2`); Admin & Ops (`REQ-ADM-1`, `REQ-OPS-1..2`, `REQ-MET-1`). | A stranger signs up on prod, configures a non-Mera product profile, imports a 20-row CSV, invites 1 rep, runs a live voice debrief + confirmed CRM write, sees zero `"Mera"` leaks, hits quota warnings cleanly, and is moved to a paid tier by the operator (manual invoice). All pytest suites + tenant-isolation tests pass in CI. |
| **Phase 2: Team Growth & Stickiness** | 7–10 days | Razorpay Subscriptions + GST invoicing + trial/dunning emails (`REQ-BILL-1..3`, deferred from Phase 1); Manager team scoping & rep rollups (`REQ-ROLE-3`); API keys & signed outbound webhooks (`REQ-CRM-3`); Google Calendar sync (`REQ-CRM-4`); Transcript retention purge + PII masking (`REQ-AUTH-6`); Staging stack (`REQ-OPS-3`); Admin impersonation (`REQ-ADM-2`); Micro-NPS (`REQ-MET-2`); Google SSO login. | Teams of 5–20 reps run manager reviews without exporting spreadsheets; Zapier/Make webhook delivers confirmed updates in <5s; staging catches migrations before prod. |
| **Phase 3: Scale & Ecosystem** | 10–14 days | External CRM sync: Zoho CRM, HubSpot, Pipedrive (`REQ-CRM-5`); Per-workspace ML retraining (`REQ-DATA-5`); Multi-product profiles (`REQ-PROF-4`); Stripe USD billing (`REQ-BILL-4`). | A Zoho CRM workspace pulls contacts and pushes confirmed voice updates idempotently with zero duplicates; 50+ closed-deal workspaces score with their own `model.joblib`. |

### Explicitly Out of Scope (Do Not Build in Phases 1–3)

- Native iOS / Android apps (mobile-first PWA + browser mic/WebAudio covers 95% of field use; revisit only after ₹5L MRR).
- Telephony / auto-dialer / live PSTN call recording & bot joining Zoom/Meet (GroundVoice is post-meeting rep debrief + pre-call coach, not Gong/Chorus).
- Multi-region data residency clusters or Kubernetes/microservices (single VPS + Postgres scales past 500 paying workspaces).
- Enterprise SAML/SCIM, custom legal MSA workflows, or dedicated CSM tooling.
- WhatsApp Business API bot ingestion (can be wired via Phase 2 `/api/v1` API keys + Make/Zapier first to validate demand).

---

## 15. Risks & Open Questions

| # | Risk / Open Question | Impact | Recommended Default |
|---|---|---|---|
| 1 | **Sarvam Realtime WS stability & cost spikes** under concurrent multi-tenant calls (noisy rooms keeping VAD open). | Margin erosion or dropped calls on mobile 4G. | Enforce 15-min hard single-call timeout, existing server noise gate (`NOISE_GATE_ENABLED=1`), pooled monthly STT minute cap, and keep upload fallback (`/api/coach/{id}/voice`). |
| 2 | **Razorpay UPI AutoPay / e-mandate limits** (RBI AFA cap ₹15,000 per mandate; larger annual team invoices exceed ₹15k). | Annual Growth/Scale checkouts (e.g. 10 seats × ₹19,188) fail on UPI AutoPay. | Use Razorpay Subscriptions for ≤₹15k/cycle (cards + UPI AutoPay) and Razorpay Payment Links / GST invoices (NEFT/card) for annual orders >₹15k. |
| 3 | **LLM prompt quality across diverse verticals** when Mera.work constants are replaced with user-written profiles. | Generic or off-tone coaching if users enter 3-word product descriptions. | Ship 4 battle-tested vertical presets + an onboarding "Auto-enrich profile" step that expands user inputs into concrete value props, objections, and slot questions. |
| 4 | **Postgres migration breaking existing 14 test suites** (`tests/` uses SQLite temp files via `DB_PATH`). | Slows Phase 1 velocity if tests become brittle. | Run Postgres in local Docker + GitHub Actions for integration tests, with a per-test transaction rollback fixture in `tests/conftest.py` keeping full suite <15s. |
| 5 | **Cold-start conversion scoring** (`app/model.joblib` was trained on synthetic Mera.work INR deals). | Win probabilities may feel miscalibrated for ₹5L+ enterprise or non-SaaS deals. | Label scores as *"Estimated likelihood (B2B benchmark)"* until a workspace reaches 50 closed deals (Phase 3 per-workspace retraining), and let reps see the 3 transparent drivers. |
| 6 | **Mobile browser mic permissions & iOS Safari WebAudio quirks** during hands-free `/ws/stt` calls. | First-capture activation drop on iPhones. | Run an explicit mic-check step in onboarding + auto-fallback to upload mode (`MediaRecorder`) if `AudioWorklet` fails, plus instant text-note fallback. |
| 7 | **DPDP Act 2023 rules finalization** around voice/transcript storage and consent notices. | Compliance rework if audio is retained. | Never persist raw audio files; auto-purge transcripts per plan retention window; keep subprocessor list and one-click delete/export live from Day 1. |
| 8 | **Domain, legal entity & GST registration readiness** for Razorpay live KYC and transactional email SPF/DKIM. | Blocks live payments even when code is ready. | Start Razorpay KYC + GST registration + domain DNS (`groundvoice.in`) on Day 1 of Phase 1 in parallel with engineering. |
