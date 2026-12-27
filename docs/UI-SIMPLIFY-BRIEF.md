# GroundVoice — UI/UX simplification (build brief)

Repo: `/home/sahil/voice-crm`, branch: create `feat/clean-ui` from current HEAD (`feat/remove-gemini`). Commit there. Do not push, do not merge, do not edit `docs/`. All work is **frontend only** (`static/index.html`, `static/styles.css`, `static/app.js`) — do not change API contracts in `app/`. Backend tests must stay green (`.venv/bin/python -m pytest -q`, 17 passed).

Problem: the app is visually overwhelming on a phone — topbar + engine badge + stats strip + 3 tabs, then cards stacked with chips, badges, session IDs, numbered sections, checklists and a form inside a card. A field rep needs: **open → see who I'm meeting → talk to the coach → log a call → confirm.** Nothing else.

## Design direction

Clean, light, airy, modern SaaS (think Linear / Notion / Stripe mobile): off-white canvas, white surfaces, one emerald accent, generous spacing, few pills, no gradients, no glows, no dark navy background.

Tokens (use CSS variables):
- `--bg: #F6F7F5`, `--surface: #FFFFFF`, `--ink: #101613`, `--muted: #68736C`, `--line: #E6E9E4`, `--soft: #EEF1ED`
- `--accent: #0E9F6E`, `--accent-soft: #E4F5EC`, `--warn: #B45309`, `--warn-soft: #FEF3E2`, `--danger: #B91C1C`
- radius: cards 20px, inputs/buttons 12px, pills 999px. Shadow: `0 1px 2px rgba(16,22,19,.04)` only.
- font: `-apple-system, BlinkMacSystemFont, "Segoe UI", Inter, Roboto, sans-serif` (no CDN). h1 22px/700, h2 17px/600, body 15px/1.5, caption 12.5px `--muted`.
- gutters 16px on mobile; content max-width 520px (note/pipeline) or 1040px (coach on desktop); 44px min touch targets.

## Information architecture — 3 bottom tabs (mobile) / top tabs (desktop ≥ 900px)

Fixed bottom nav with 3 icon+label tabs; icons inline SVG (no icon font): **Coach** (chat bubble), **Log** (mic), **Pipeline** (list). Active = accent text + accent-soft pill behind icon. Desktop: same items as a slim horizontal tab bar under the header.

Header (mobile): wordmark **GroundVoice** left, small round "rep" chip right showing the rep's first initial (tap → tiny popover with a text input to change rep name; persist in `state.rep`, default "Priya"). **Remove** the engine badge, the stats strip, the `Coach: DeepSeek` / `Session cs_…` chips from the main UI. Put engine info in the rep popover footer as one line: `AI: DeepSeek · enrichment: Apollo` (or `Local rules` when `engines.llm === "local"`).

### Tab 1 — Coach (default)

**Empty state (picker):**
- H1 "Who are you meeting?" + one line muted "Your coach knows their history, spots the gaps, and tells you how to win it."
- Single search input, placeholder "Search customer or company", full width, 48px, autofocus. Typing filters via `GET /api/customers?q=`.
- Below: "Recent" label, then **5 rows max** grouped in one rounded white list: 36px round avatar with initial, name (600), company · industry (muted, one line, ellipsis), chevron right. Whole row is the button (no per-row "Coach" pill). Tapping starts `POST /api/coach/start {customer_id}`.
- Text link "Start a blank chat" centered below the list (calls start with no customer_id).
- Recent coach sessions: keep functionality but render as a second compact list under "Continue" (only if `GET /api/coach` returns any): row = customer name + last message snippet (1 line, ellipsis), tap resumes via `GET /api/coach/{id}`.

**Session view (chat-first):**
- Top row: back button "‹ Coach" (returns to picker) — no "Change customer" button.
- **Customer header** (no card chrome, just text): "S. Kumar · Kumar & Sons" h1; muted line "Director · manufacturing · Coimbatore"; one meta row: stage pill (Negotiation) + `INR 85,000` + `vs Zoho CRM` (only if competitor). No "Enterprise Field Rep Rollout" title chip, no duplicate fields.
- **Win chance** block: a horizontal progress bar (8px, rounded, accent if ≥65%, amber 35–64%, red <35%) with `19%` large and a plain label: A → "Likely to convert", B → "Possible", C → "Needs work". Do **not** show "Tier C", "gbdt" or the drivers list inline — drivers go inside a collapsed "Why this score" accordion. Show a small "▲ 8 pts" / "▼ 3 pts" next to the % when `conversion.movement` ≠ 0.
- **Chat thread** is the main canvas: coach bubbles left (accent-soft background, ink text), rep bubbles right (ink background, white text), 15px, 14px radius. Show the coach's opening message + all messages. Auto-scroll to bottom on new message.
- **Suggestion chip** pinned just above the composer whenever `next_question` is non-null: a soft outlined row "Ask: {next_question}" with a "Send" affordance; tapping it sends the question as a rep message. (Replaces the big "What you missed" card + quick-answer input.)
- **Insight accordions** below the thread (4 rows in one rounded list, chevron rotates, 16px gap between; only one open at a time is fine):
  1. "Deal gaps" — compact 6-row checklist (label left, `✓ Confirmed` / `Missing` right in muted/accent); missing rows show the label in ink. No boxes grid.
  2. "Best time to call" — summary right shows the first window; expanded shows all windows with their `why` in muted 13px.
  3. "What to say" — expanded: Opening line, 3–5 talking points as simple bullets, one proof point block ("Narmada Packaging · manufacturing — benefit").
  4. "Why this score" — drivers as three thin rows with +/- percentages.
- **Composer** fixed to bottom above the nav: pill input "Message your coach" + circular send button (arrow icon). Left of the input, two 40px icon buttons: calendar → opens a bottom sheet (mobile) with `datetime-local` (default tomorrow 11:00), optional title input, "Book meeting" primary button → `POST /api/coach/{id}/schedule`; note icon → `POST /api/coach/{id}/save-note`, then a toast "Private note saved to CRM". After booking show a slim inline confirmation strip under the header: "Meeting booked · 29 Dec, 11:00".
- Remove: "Schedule meeting & save notes" card, the big "Save private note" button, talking-points block visible by default, session id, engine chip.
- Desktop (≥ 900px): 2 columns — chat on the left (flex 1.4), insights on the right (360px) sticky; header spans both.

### Tab 2 — Log (was "New note")

- H1 "Log a call", muted line "Say or type what happened. Nothing is saved until you confirm."
- Big centred mic button (64px circle, accent, white mic icon, soft pulse ring when active) with status text under it ("Tap to record" / "Listening… tap to stop" / recording timer). Keep the existing MediaRecorder → `/api/voice` flow and the browser dictation fallback when `engines.stt === "none"` **exactly as implemented** (only restyle).
- Below: textarea (3 rows, radius 16, no visible border until focus) placeholder "Met Rakesh at Acme Traders…", a text link "Use demo note" and a full-width primary button "Create update" (existing `submitTypedNote`). Remove the `Rep` field here (rep comes from header state).
- **Review sheet** (after submit) replaces the numbered 1–5 plan card:
  - Header: "Review update" + muted "Nothing is saved yet".
  - One customer row: matched name · company + a "Change" text link (opens the candidate list only if candidates exist); if new customer, show a small "New customer" pill.
  - Conversion row: single line `Win chance 62%` with tinted dot (no separate "Will it convert" section, no drivers inline).
  - Compact fields: Stage (6-option segmented pill group, wraps), Amount (number input prefixed INR), Note (textarea, 2 rows), Next task (single title + date row), Meeting (only if extracted: datetime input + title).
  - One collapsed "Details" accordion containing: enrichment summary line, similar won deals, and "Why this score" drivers. (Nothing else.)
  - Sticky footer: "Cancel" (ghost) + "Confirm & write" (primary, full width). After confirm: success sheet — big check, "Saved", "Logged in {X}s — typing takes ~4 min", buttons "View deal" and "Log another".
- Remove: numbered sections, "LLM: DeepSeek", "Enrich: mock-apollo", "Confidence 85%", the separate "Talking points & private notes" block, "Call prep" section (lives in Coach only). Keep the "clarify" hints if `needs_clarification` is non-empty — render as one amber line above the fields.

### Tab 3 — Pipeline

- H1 "Pipeline" + muted one-line stats "14 deals · 4 notes · 16 min saved" from `/api/stats`.
- Filter: compact segmented control All / Hot / Warm / Cold (map A/B/C) — no chips row.
- List: one rounded list, each row = company (600) + contact name (muted, 13px) on the left; right column = amount (600, 14px) and a small chance pill (e.g. `72%` in accent-soft, `48%` amber-soft, `18%` red-soft). Tap → detail.
- Detail: back "‹ Pipeline"; company h1, contact line; meta row stage pill + amount; win-chance bar + label (same component as Coach); then three collapsed-by-default sections: "Activity" (open tasks + upcoming meeting, simple rows), "Notes" (note bodies with date, max 3 then "Show all"), "History" (stage changes if available). Footer buttons: "Prep call" (primary → switches to Coach tab and starts a session for that customer if it has one, else opens coach picker filtered) and "Log a note" (secondary → Log tab). Keep `Re-score` as a small text link next to win chance.
- Remove tier filter chips labels "Tier A/B/C" and the old card grid styling; use list rows.

## Behaviour constraints
- Keep all existing API calls, state and flows working: `/api/health`, `/api/stats`, `/api/customers`, `/api/note`, `/api/voice`, `/api/plans/{id}/confirm|cancel|prep`, `/api/coach`, `/api/coach/start`, `/api/coach/{id}`, `/api/coach/{id}/reply|schedule|save-note`, `/api/deals`, `/api/deals/{id}`, `/api/deals/{id}/predict|prep`.
- No CDNs, no build step, no frameworks. Vanilla JS, inline SVG icons, CSS variables.
- Keep IDs used by existing JS logic where practical, or update the JS consistently (single file rewrite of `static/` is fine).
- Toasts: small rounded bottom-centre dark pill, auto-dismiss 3s; errors same style but red.
- Focus-visible outlines (`2px solid var(--accent)` offset 2px). `aria-live` for toasts and loading. No layout shift when sending messages.
- 390×844 and 1280×800 must both look intentional; no horizontal scroll; no console errors.

## Verification (do this yourself)
- Run the server: `PORT=4614 DB_PATH=/tmp/ui-test.db AUTO_SEED=0 .venv/bin/uvicorn app.main:app --port 4614` after `cp data/app.db /tmp/ui-test.db`; drive with headless Chromium at 390×844 and 1280×800: picker → start session (customer 4) → send a reply → open each accordion → book a meeting → save note → Log tab note → confirm → Pipeline → open deal. Assert 0 console errors and 0 horizontal overflow at 390.
- `pytest -q` → 17 passed.
- Also include the old flows still work (new-customer note flow).

## README
Add a short "UI" section: 3 tabs (Coach, Log, Pipeline) one paragraph each; design tokens list.
