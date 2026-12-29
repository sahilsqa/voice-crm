# Brief: refresh the GroundVoice product & technical deck to the current build

Repo `/home/sahil/voice-crm`, branch **`feat/deck-update`** from `master`.
Commit there; never merge/push; do not edit `docs/`, `.env`.

Deliverable: an updated **`pitch/GroundVoice-Product-and-Technical-Deck.pptx`** (and a PDF copy
`pitch/GroundVoice-Product-and-Technical-Deck.pdf` exported with
`soffice --headless --convert-to pdf --outdir pitch pitch/GroundVoice-Product-and-Technical-Deck.pptx`).

Update the generator **`pitch/build_complete_deck.py`** (12 slides, same visual system: dark/ink palette,
cards, pills, flow boxes — do not redesign, do not add new external images) so its content matches the
current code. Read the current `app/live_stt.py`, `app/coach.py`, `app/llm.py`, `app/db.py` and the
briefs `docs/NOISE-GATE-LATENCY-BRIEF.md`, `docs/FIX-BRIEF-SPEAK.md`, `docs/SMART-COACH-BRIEF.md`
before rewriting slide text — every figure you print must be true in the code (no invented numbers).

Changes to make (in the existing slide layout style, keep it tight — text must fit its boxes):

## Slide 7 — Real-time voice AI pipeline
Replace the old "Turn Merge: 450 ms endpointing / 1500 ms debounce" and the old "Turn-Merge Window
(TURN_MERGE_MS=1500)" bullets with the current design:
- Flow step 3 becomes **"Smart Turn Aggregator"**: complete sentences (`. ? ! ।` or >= 6 words, no trailing
  conjunction) flush in **250 ms** (`TURN_FAST_FLUSH_MS`), otherwise merge window **900 ms** (`TURN_MERGE_MS`),
  hard cap **2.2 s** (`TURN_MAX_HOLD_MS`); `vad.speech_start` never defers, a partial only defers when it
  carries **new words**.
- Add bullets for:
  - **Noise-robust VAD** (Sarvam Saaras v4 `endpointing=vad`): `threshold` 0.55, `min_speech_duration_ms` 350,
    `prefix_padding_ms` 300, `silence_duration_ms` 450 — all env-tunable (`LIVE_STT_*`).
  - **Server noise gate** (`NoiseGate` in `app/live_stt.py`): per 160 ms PCM chunk RMS in dBFS; adaptive floor
    (default -50 dBFS, EMA 5%, floor >= -70 dBFS) + 8 dB margin + 500 ms hangover; below threshold the frame is
    replaced with equal-length silence so the VAD timeline never starves; `NOISE_GATE_ENABLED=0` bypasses.
  - **Echo guard / filler strip**: a rep turn that echoes the coach's own TTS question (>= 85% token overlap) is
    ignored, and `clean_transcript()` removes fillers (`uh/um/hmm/...`), stutter repeats and duplicate sentences
    before anything is stored or synced.
  - Measured: 18.9 s sample + 7 s of pink noise → `final` 6 s before the noise ended, ~1 s after speech stopped.

## Slide 8 — AI extraction & safe CRM commits
- Add: **account resolution** — "I met Manu ji yesterday" + "He is from Metalab Solutions, CEO" creates/links the
  CRM account (fuzzy company match "metalab solutions" ≈ "meta labs solutions", honorifics stripped, filler-free
  names), auto-creates the prospect + deal when unknown.
- Slot list now: decision_maker, budget, timeline, competitor, pain, next_step, industry, amount, stage, **role**,
  **employees** — per-employee/per-month rates stay in `budget` (not `amount`) until a total is stated.
- **Question dedupe**: `asked_slots` per session skips a slot after 2 unanswered asks; a next question identical to
  an earlier one is replaced.
- **Human tone**: LLM prompt bans "Noted/Got it/Okay" openers, requires reacting to the specific fact, never repeats
  its previous reply; deterministic fallback rotated the same way.
- **Auto CRM sync**: full structured note (decision maker, role, industry, employees, budget, timeline, competitor,
  pain, next step, private notes), customer title/industry/employees, deal fields + task — written automatically when
  the brief completes and whenever new detail arrives; idempotent via `synced_state` (re-sync updates the same note
  and task).

## Slide 9 — ML scoring & coach intelligence
Keep the GBDT block; in the coach side mention the 11 slots, the ask-count skip rule, per-slot question priority,
proof by industry, IST best windows and the auto-sync.

## Slide 10 — Database schema & API surface
Update the schema list: `coach_sessions` now also has `asked_slots` (JSON), `last_asked_slot`, `synced_state`
(JSON: note_id/activity_id/deal_id/slots snapshot) — added by an idempotent `_ensure_column` migration in
`app/db.py`. Keep the endpoint list; add `POST /api/coach/{id}/sync-crm`.

## Slide 11 — Deployment, security & verification
- Two live deployments: Google Cloud Run (`https://groundvoice-420588449205.asia-southeast1.run.app`) **and**
  the Docker deployment on the Oracle VPS behind Caddy TLS (`https://voice.147.224.212.127.nip.io`).
- Replace the old "48 automated tests" with the **current pytest count** — run `.venv/bin/python -m pytest -q`
  and print the real number (it is 72 before the transcript-clean merge and higher after; use whatever the suite
  reports now — do not guess).
- Mention the test areas: API, coach, crisp replies, natural turn, turn flush, noise gate, transcript clean,
  smart coach, live STT, voice conversation, prediction.

## Slide 12 — Economics, roadmap & live demo
Refresh the roadmap so finished items are not listed as future: realtime streaming voice, noise-robust turn taking,
smart account resolution, question dedupe, auto CRM sync and filler-free transcripts are **done**; remaining future
items: auth/login gate, production database (Postgres/Firestore), multi-tenant CRM connectors (Odoo/Zoho), mobile PWA.

## Slide 1 — Cover
Keep both live URLs on the cover line (Cloud Run + VPS), keep the metric pills but update them if any number changed
(e.g. the test count if the slide prints it).

## Rules
- Same layout helpers (`add_rect`, `add_text`, `add_pill`, `add_card`, `add_flow_box`, `add_bullets`, `add_table`,
  `add_header`, `add_footer`). Keep 12 slides. No new dependencies outside `python-pptx`.
- Text must fit: no overlapping shapes; if a bullet list is long, split/shorten it rather than shrinking below 9 pt.
- After regenerating, verify: run the builder; `soffice --headless --convert-to pdf`; confirm 12 pages and file sizes;
  extract text back with python-pptx and confirm the new keywords appear (`NoiseGate`, `TURN_FAST_FLUSH_MS`,
  `asked_slots`, `synced_state`, `clean_transcript`, the current test count) and the obsolete strings
  (`TURN_MERGE_MS=1500`, `1500 ms debounce`, `48 automated tests`) are gone.
- Commit the updated script + pptx + pdf on `feat/deck-update`.

Report: committed files, new test count printed on slide 11, verification output.
