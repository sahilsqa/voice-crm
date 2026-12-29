# Brief: remove the Log tab from the GroundVoice deck

Repo `/home/sahil/voice-crm`, branch **`feat/deck-remove-log`** from `master` (HEAD `a9282ff`).
Commit there; never merge/push; do not edit `docs/`, `.env`.

## Context

The app's nav now has **4 tabs only** (`static/index.html`): Home, AI Agent (Coach), Pipeline, CRM.
The standalone "Log" tab was removed from the application. The deck (`pitch/build_complete_deck.py`, 12 slides,
plus generated `pitch/GroundVoice-Product-and-Technical-Deck.pptx` and `.pdf`) still presents five tabs and
describes the Log tab / 30-second voice-log flow. Update the deck so it matches the current app.

Check the current code first (`static/index.html`, `static/app.js` nav, `app/main.py` routes) so any
statement you write is true of the app as it is: the AI Agent flow (conversational coach) handles both
existing accounts and new prospects and syncs to the CRM automatically; the Home KPIs / Home tab still
exist as the landing view.

## Changes to `pitch/build_complete_deck.py`

1. **Slide 3 (product overview, "Five focused workspaces…")**
   - Change the slide title to four workspaces: e.g. "Four focused workspaces engineered around voice".
   - Remove the **"03 Log — 30s Voice-to-CRM"** card entirely.
   - Renumber the remaining cards in order: `TAB 01` Home, `TAB 02` AI Agent (use the app's label "AI Agent",
     sub-line unchanged or "Hands-Free Call Prep"), `TAB 03` Pipeline, `TAB 04` MeraCRM.
   - Layout: 4 cards across the same band — recompute `card_w`/`gap` so they span the same total width and
     the card content still fits (no text overflow; bullets may be shortened). Keep the same accent colours.
   - Home bullets: replace "One-tap Start Voice Log for existing or new clients" with a step description of
     the same length that is true of the app (e.g. "One-tap Start AI Agent for existing or new clients").
   - AI Agent bullets: keep/refresh to the current behaviour (live voice call UI, 11 slots + question dedupe,
     auto CRM sync; proof + IST windows).
   - Pipeline bullets: replace "One-tap Re-score, Prep Call, or Log Note" with the actions the app really
     offers on a deal row (check `static/app.js`; e.g. "One-tap Re-score, Prep Call, or Start AI Agent").
   - MeraCRM card: fine as-is, but make sure it doesn't mention the Log tab.

2. **Slide 4 ("Daily workflow: before, during, and after every meeting")** — currently 4 steps where step 3 is
   "Post-Meeting Voice Log / 30-Second Debrief" and step 4 "Confirm & Live Sync". Rewrite to the current flow,
   still 4 time-boxed steps in the same card layout:
   - Step 3 → "3. Post-Call AI Agent Debrief": the rep talks naturally to the AI Agent (voice) about the
     meeting; it captures decision maker (by name), budget, timeline, competitor, employees, pain, next step.
   - Step 4 → "4. Auto-Sync to MeraCRM": no manual confirm — slot changes auto-sync (idempotent via
     `synced_state`); note, deal, task, ML score and Home KPIs update immediately; ending the call also
     triggers a sync.
   Keep the bottom voice-example strip but make its arrow line reflect auto-sync rather than "Confirm".
   Keep the step timings/emoji-free style.

3. **Slide 5 (before/after table)** — the first data row "Post-meeting CRM logging … 30 sec voice note + 1-tap
   Confirm" → describe the AI Agent call + automatic sync ("Talk to the AI Agent for ~30 s → auto-synced deal,
   note & task", impact column still ~85% time saved). The "New prospect onboarding" row's "Mention name &
   company while talking" is still true — keep.

4. **Slide 8 (extraction & safe CRM commits)** — replace the bullet block that describes the Log tab pending
   plan review (`"3 · Log Tab Pending Plan Review"`, `POST /api/note & /api/voice stage a Pydantic-validated
   draft in plans …`) with the current reality: the AI Agent auto-syncs with `synced_state` (idempotent,
   updates the same note/task), question dedupe via `asked_slots`, echo guard + `clean_transcript`, and the
   prospect fallback when no company is named. (The key sequence list on the same slide currently has
   "3 · Log Tab Pending Plan Review" — renumber it so it reads as the coach auto-sync commit path.)
   Keep `POST /api/note` in the API table on slide 10 only if that route still exists in `app/main.py`.

5. **Slide 10 API surface** — if the API table lists `/api/note` or `/api/voice` as "Log tab" features, relabel
   them accurately (they are the note/voice capture endpoints); add `POST /api/coach/{id}/sync-crm` if absent.

6. **Slide 11 security/verification** — the line "Log tab requires explicit Confirm & write" → replace with
   "Coach auto-sync updates in place via synced_state (idempotent — no duplicate notes/tasks)".

7. **Slide 12 roadmap/demo** — the live-demo line "Home KPIs → Coach Live Voice Call (or Log Tab demo note) →
   …" → "Home KPIs → AI Agent Live Voice Call → Auto-synced customer, deal, structured note & task in MeraCRM."
   The subtitle "Sub-₹2 per voice-logged call…" → "Sub-₹2 per AI-agent call…".

8. **Slide 1 cover** — the "30 sec / Voice-to-CRM Log / Replaces ~4 min of manual form entry per meeting"
   pill → "30 sec / AI Agent Call / Auto-synced to CRM — replaces ~4 min of form entry".

After editing the generator, regenerate both files:

```
cd /home/sahil/voice-crm
~/.hermes/tools/python-3.14.9+20261021-linux-x64/bin/python3 pitch/build_complete_deck.py
soffice --headless --convert-to pdf --outdir pitch pitch/GroundVoice-Product-and-Technical-Deck.pptx
```

(python-pptx is installed in that Hermes python, not in the repo venv.)

## Verify

- Text-extract the new pptx and confirm: **no** occurrences of `TAB 03 ... Log`, `Voice-to-CRM Log`,
  `Post-Meeting Voice Log`, `Log Tab`, `Log tab`, `TAB 05`, `Five focused`. And confirm slide 3 has exactly
  four `TAB 0x` pills on consecutive numbers 01..04 (Home, AI Agent, Pipeline, MeraCRM).
- Render the PDF pages 1, 3, 4, 5, 8, 11, 12 to PNG (`pdftoppm -r 80 -png`) and **inspect them** for
  overflow / overlapping text (slide 3's four cards especially) — fix the text if it does not fit.
- Commit `pitch/build_complete_deck.py`, the regenerated `.pptx` and `.pdf` on `feat/deck-remove-log`.

Report: slides changed, before/after slide 3 card list, verification output.
