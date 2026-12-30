# Build brief — Slice 7: Refresh the pitch deck for the sellable product

You are working in `/tmp/gv-deck` (git worktree) on branch `feat/deck-sellable`.
Read `pitch/build_complete_deck.py` (12 slides, python-pptx, hand-positioned) and the current
`README.md` / `docs/SELLABLE-PRD.md` first.

The product has moved from "hackathon demo for Mera.work" to **a multi-tenant SaaS any B2B
field-sales team can buy**. Refresh the deck so it sells that, keeping its visual language
(palette, add_header/add_card/add_table/add_bullets/add_pill helpers, footer page numbers).

What is now true (verified in code):

- **Accounts & roles:** email + password signup, HttpOnly session cookies, workspaces,
  memberships with 3 roles (owner / manager / rep), team invites with links, login page,
  role checks on profile edits, invites and member management, `/api/me`.
- **Product profile / vertical templates:** every workspace configures what it sells —
  product name, category, pricing model, value props, competitors, proof points, discovery
  questions, CRM label; 4 ship-in templates (Mera.work = default; B2B SaaS; industrial &
  wholesale distribution; agency & professional services); editor UI in Settings.
- **Workspace isolation:** every row (customers, deals, notes, activities, events, plans,
  predictions, prep briefs, coach sessions, product profile) is scoped by `workspace_id`;
  cross-tenant IDs return 404 (tested); first signup adopts legacy demo data.
- **Onboarding:** 3-step first-run wizard (what do you sell → add first prospect → record first
  debrief); SMS/… no — keep to what exists: tour with skippable steps, template cards.
- **Google Calendar:** OAuth connect in Settings, tokens encrypted at rest (Fernet), every
  meeting booked via the app (manual `/api/meetings` or coach scheduler) is pushed to the rep's
  Google Calendar automatically, `google_event_id`/link stored, sync endpoint for unsynced
  meetings, `.ics` download fallback that works with no Google account.
- **Privacy/security:** auth middleware protects all `/api/*` except signup/login/logout/
  health/calendar callback + invite accept; `/ws/stt` checks the session cookie; password
  hashing scrypt; sessions stored hashed; DELETE endpoints scoped by workspace.
- **Test suite:** 138 pytest tests (will be ~150 after the CSV slice lands — use "130+" or
  count at build time; safest: say "138+").
- **Pricing (from the PRD):** 14-day free trial, 3 seats; Starter ₹999/seat/mo, Growth
  ₹1,999, Scale ₹3,499 (annual 20% off) — GST extra. Billing via Razorpay is the next
  milestone (not built yet — say "planned", don't claim it ships today).
- **Known next steps to show as roadmap:** CSV import/export, usage caps per plan, billing
  (Razorpay), external CRM sync (Zoho/HubSpot), Postgres.

## What to change (guidance, not exhaustive)

Keep 12 slides unless you need one extra (then 13; update `add_footer(..., total_pages=N)`).
Re-target the story so a judge sees a company, not a hackathon entry:

1. **Slide 1 cover** — title/subtitle: "Voice-first CRM copilot for B2B field sales" — remove
   the Mera.work-only framing from the subtitle; keep the product name and the voice-first wedge.
2. **Slide 2 problem** — keep the rep-admin-pain framing but make it generic for any B2B field
   team (not only "selling Mera.work"); add the "no CRM hygiene / no coaching / no proof" angle.
3. **Slide 3 product overview** — four tabs, now plus "workspaces, roles, product profile".
4. **NEW emphasis (can take one full slide, e.g. reuse slide 4 or add a slide)** — "Configured
   for any product in 5 minutes": the product-profile concept + 4 templates + the Mera.work
   preset; the same app speaking for a solar EPC company (no hard-coded strings).
5. **Team & access slide** — owner/manager/rep matrix, invites, login/session security,
   workspace isolation (404 cross-tenant), data exports.
6. **Integrations slide** — Google Calendar OAuth (auto-push meetings + .ics fallback), with a
   small flow: confirm deal → meeting created → appears in rep's Google Calendar.
7. **Architecture** — add the auth middleware (session cookie), workspace scoping, profile,
   gcal module; keep the voice pipeline accurate (turn flush, VAD, noise gate, streaming
   reply, TTS).
8. **Metrics/QA** — 138+ tests, cross-tenant tests, the latency numbers already in the deck.
9. **Economics/roadmap** — replace any "Mera.work pricing" with the 3 paid tiers + 14-day trial,
   unit-economics line, and a roadmap of CSV import/export, usage caps, Razorpay billing,
   CRM sync (Zoho/HubSpot), Postgres.

Do not overstuff: every slide must still fit (check for overflow by rendering the PDF to PNG
and viewing a few pages, or at least verify text frames don't exceed the slide area).

## Build & verify

Use the project python that has python-pptx installed:
`~/.hermes/tools/python-3.14.9+20261021-linux-x64/bin/python3 pitch/build_complete_deck.py`
(if it errors on imports, try `/home/sahil/.hermes/tools/python-3.14.9+20261021-linux-x64/bin/python3`).
Then convert to PDF: `soffice --headless --convert-to pdf --outdir pitch pitch/GroundVoice-Product-and-Technical-Deck.pptx`.
Verify: `pdfinfo` page count = 12 (or 13), no missing glyphs, page footers "x / y" correct.
Check the rendered pages for overflow (pdftoppm a few pages, look at them if you can — at least
confirm with python-pptx that no text frame's bottom exceeds the slide height and long words
are not cut).

## Gate

- Only `pitch/build_complete_deck.py`, `pitch/GroundVoice-Product-and-Technical-Deck.pptx`
  and `.pdf` changed (no app code, no `static/`).
- Commit on `feat/deck-sellable`: `docs(pitch): refresh deck for the sellable multi-tenant product`.
  Do not push or merge.
- End with a 6-line summary: slides changed/added, page count, test metrics stated, anything
  you could not verify.
