# Brief: faster voice (stream the reply), capture the decision-maker by name, sync every call

Repo `/home/sahil/voice-crm`, branch **`feat/voice-speed`** from `master` (HEAD `a9282ff`).
Commit there; never merge/push; do not edit `docs/`, `pitch/`, `.env`.

## User report (after the latest live calls)

1. "The voice is still very slow — I see the text very early but voice comes after a few seconds delay."
2. "The info I provided in the call is not captured correctly — the decision maker I mentioned was Arvind but I see it's not confirmed."
3. "Every call should be synced with CRM automatically."

## Measured today on the live VPS

- `POST /api/coach/{id}/reply` (DeepSeek, real prompt): **2.25 s** total; `POST /api/coach/start` 2.37 s.
- `GET /api/tts/stream` first byte: **0.95 s**.
- So after the rep's `final`, first audio is ≈ 3.2 s away (reply non-streaming, then TTS).

## Live session evidence (cs_b03b394824, the Arvind call)

```
rep   | Hey so I want to record a deal that I just.
rep   | Met a customer yesterday.
coach | ... Who's the contact there, and have they confirmed who signs off on the rollout?
rep   | It's Mr. Arvind and he is.
coach | Arvind's the name to anchor on — is he the one who signs off, or does someone above him approve? ...
...
rep   | He has a budget of about like 30000 INR per year for.
...
coach | ... Want me to log this and book the call?
```

DB state afterwards: `customer_id = NULL`, `deal_id = NULL`, `slots.decision_maker = null`, no
`decision_maker_name` at all, `synced_state` empty → **nothing in the CRM**. The rep named the decision
maker ("It's Mr. Arvind and he is.") and the extractor never set `decision_maker` or a name; the rep never
named a company, so no account was ever resolved and the auto-sync never ran.

---

## Part 1 — Faster first audio: stream the coach turn

### 1a. Streaming LLM call (`app/llm.py`)
- Add `stream_structured(prompt, schema, api_key) -> Iterator[str]` (or a small generator class): same
  `_call_openai_compatible` request but with `"stream": true`; parse the SSE lines (`data: {...}`,
  stop on `data: [DONE]`), yield `choices[0].delta.content` deltas. Raise on HTTP error so the caller can
  fall back.
- Add `stream_coach_turn(prompt) -> Iterator[dict]` that yields:
  - `{"type": "sentence", "text": "<complete sentence>"}` as soon as a sentence of the JSON `reply` field is
    complete, and
  - `{"type": "turn", "turn": <validated dict>, "engine": "deepseek"}` once at the end (reuse
    `_validate_output` / `_strip_json_fences`).
- **Incremental JSON reply extractor** (make it a pure, unit-testable helper in `app/llm.py`):
  consume deltas, find `"reply"\s*:\s*"` in the accumulated buffer, then decode the JSON string piecewise
  (handle `\"`, `\\`, `\n`, `\uXXXX`, surrogate pairs), accumulating the reply text; split it into sentences
  at `.` `?` `!` `।` when followed by whitespace or end-of-string (do not split inside numbers like `35,000`
  or `1.5`, not after `Mr.`/`Dr.`/`Rs.`/`e.g.`). Emit each finished sentence; when the reply's closing quote
  arrives, emit the last partial sentence if non-empty. If the stream ends before any `"reply"` was found, or
  JSON parsing fails at the end, fall back gracefully (the caller falls back to `call_structured`).
- Keep `call_structured` unchanged for every other feature (planner, prep, note) — only the coach turn
  streams.

### 1b. `coach.reply_stream(session_id, message) -> Iterator[dict]` (`app/coach.py`)
- Same preamble as `reply()`: strip tags, `clean_transcript`, echo guard, filler-only guard, persist the rep
  message the same way. If the deterministic `_is_continuing` ack-only path applies (or the local rule
  engine is in use because there is no `FALLBACK_API_KEY`), compute the turn with the existing code and
  yield either the ack-only behaviour (no sentence events, just the `session` event) or the turn's sentences
  (split the final reply text on sentence boundaries) followed by the `session` event.
- For the LLM path: build the prompt exactly as `reply()` does (refactor the shared prep + the shared
  post-processing — slot merge, scoring, notes, DB inserts, auto-sync, `_build_session_payload` — into
  helpers both `reply()` and `reply_stream()` call, so `/reply` behaviour is unchanged).
  - `reply_stream` yields the `sentence` events coming from `stream_coach_turn`, then finishes the turn
    (validate → merge slots → score → store → auto-sync → payload) and yields
    `{"type": "session", "session": <the exact payload /reply returns>}`.
  - If the stream raises before any sentence was emitted → fall back to `reply()` and yield its sentences +
    session (and if it fails mid-way, still finish the turn from the partial text: at minimum emit the
    `session` event; never leave the client hanging without a terminal event).
- `app/main.py`: add **`POST /api/coach/{session_id}/reply/stream`** → `StreamingResponse` with
  `media_type="application/x-ndjson"`, one JSON object per line (`sentence`, `session`, `error`), no
  buffering (`Cache-Control: no-store`, `X-Accel-Buffering: no`). Validate the session exists → 404.
  `/reply` stays exactly as it is (text-mode UI keeps using it).

### 1c. Client (`static/app.js`)
- In live voice mode, `handleLiveFinalTranscript` should POST to `/reply/stream` with `fetch` and read the
  body with a `TextDecoder` + newline buffer instead of awaiting one JSON:
  - On each `sentence` event: enqueue it into the existing sentence-playback chain (`createPreloadedAudio` /
    `buildTtsStreamUrl`) so the first sentence starts playing **as soon as it arrives** (the chain is the
    same one `playCoachReplySentences` uses today; refactor it to accept a growing queue). Keep the 150–200 ms
    gap between sentences, `cv.audioEl` / `cv.preloadedAudio` bookkeeping, the AnalyserNode hookup, mute
    handling, and `token !== cv.turnToken` bail-outs.
  - On the `session` event: do the same post-processing the current code does after `/reply` (set
    `state.coachSession`, captions, `renderCoachSession`, notes sheet, `synced` toast + dashboard refresh,
    `ack_only` handling: if `ack_only` is true never play audio, just listen again).
  - If the stream request fails (network / non-200) or returns no events → fall back to the existing
    `POST /reply` + `playCoachReplySentences` path (toast once).
  - Set `cv.phase = "thinking"` immediately when the final transcript arrives so the UI responds instantly;
    keep barge-in/abort working (`cv.abortController.abort()` aborts the fetch reader).
- `node --check static/app.js` must pass. No other frontend redesign.

### 1d. Cut the fixed cost too
- Trim prompt tokens a little: recent coach/recent_messages history to the last **4** messages (was 6);
  keep the rest. Set the coach-call `max_tokens` to **220** (replies are ≤ 30 words) — add an optional
  `max_tokens` parameter to `call_structured`/`_call_openai_compatible` and use 220 only for the coach turn,
  leaving all other callers at 400.
- Target: first `sentence` event ≤ ~1.0 s after the rep final, first TTS audio ≤ ~1.8 s. Provide measured
  numbers with a small script `scripts/latency_check.py --url http://127.0.0.1:<port>` that starts a coach
  session (use the seeded customer 4), posts a reply to both `/reply` and `/reply/stream`, and prints:
  reply total, time to first `sentence` event, time to `session` event, and the `/api/tts/stream` TTFB for
  the first sentence.

---

## Part 2 — Capture the decision-maker's name (Arvind)

- Add a new slot **`decision_maker_name`** (text) to `SLOT_KEYS` / `_init_slots` / prompt schema
  (`CoachTurn.slot_updates` doc line) — it is captured opportunistically, **never asked as a question**.
- `_extract_coach_slot_updates` (deterministic, `app/llm.py`):
  - `<name> is the decision maker` / `the decision maker is <name>` / `decision maker: <name>` /
    `(he|she) is the one who (signs off|decides|approves)` with a preceding name →
    `decision_maker_name = <name>` and `decision_maker = True`.
  - After honorifics (`Mr.`, `Mr`, `Mrs.`, `Ms.`, `Shri`, `Smt`) strip them from the stored name
    ("Mr. Arvind" → "Arvind"). Capitalise properly ("arvind" → "Arvind").
  - **Context-aware** (when `last_asked_slot == "decision_maker"`): a message that is just a name/answer
    ("It's Mr. Arvind and he is.", "Arvind", "It's Arvind", "Mr Arvind only", "Arvind himself") →
    `decision_maker_name = Arvind` AND `decision_maker = True` (the trailing "and he is" / "only" /
    "himself" counts as confirmation; a bare "Arvind" after that question is the answer to it).
    "It's Mr. Arvind" with no confirmation phrase still sets the name, and confirmation should default True
    when the rep names a single person as the answer to the "who signs off / who decides" question.
  - Never overwrite an existing name with a pronoun ("he", "him", "me", "them").
- LLM prompt: add `decision_maker_name` to the allowed `slot_updates` keys with a one-line rule ("if the rep
  names the person who signs off, put the plain name here and set decision_maker true").
- Show it everywhere the decision maker appears:
  - `sync_to_crm` note body: `Decision maker: Arvind (confirmed)` (name + confirmed) instead of just
    "Decision maker confirmed"; deal `decision_maker = 1`; when a prospect was auto-created and its `name`
    is a placeholder ("<Company> Contact"), set the customer's `name` to the decision-maker name.
  - `crm.py` `_build_voice_captures`: `Decision maker` field value = `"Arvind — confirmed"` when the name exists.
  - `coach.py` `_build_session_payload`: expose `slots.decision_maker_name` (slots are already in the payload).
- Tests: "It's Mr. Arvind and he is." after the decision-maker question → `decision_maker is True`,
  `decision_maker_name == "Arvind"`; "Arvind is the decision maker." likewise; "decision maker is Mr. Arvind
  only." likewise; "he is the decision maker" (no name) leaves the name None; a later "Actually it's Sunita"
  overwrites to "Sunita".

---

## Part 3 — Every call must reach the CRM automatically

- **Never leave a call with no account.** In `reply()`/`reply_stream()` after slot updates: if `cust is None`
  and the session has any captured signal (`decision_maker_name`, any non-empty slot such as employees /
  budget / timeline / pain / next_step, or >= 2 rep messages), create a lightweight prospect
  (`name` = `decision_maker_name` or the best contact name or `"New prospect"`, `company` = extracted
  company or `"Unnamed account"`, source `voice_agent`) and link session `customer_id` + a deal, so the sync
  has a target. Do this once per session (if the session already has a customer, do nothing).
- **Auto-sync condition** stays: customer exists AND (slots differ from `synced_state["slots"]` OR
  `conversation_state == "brief_complete"`). With the prospect fallback above, the Arvind session must end
  with a deal, a note (Decision maker: Arvind (confirmed), Employees 20, Budget about INR 30,000 per year,
  Timeline next month, Competitor Time Champ, Next step), and a task if next_step exists — and the note must
  be updated in place on later turns (no duplicates).
- **On call end** (`static/app.js` `endCoachCall` and the minimize/notes close paths): fire
  `POST /api/coach/{session_id}/sync-crm` once (keep queueing/`state.coachSyncBusy` safe; ignore errors
  silently or show a small toast) so a call that ends without reaching the brief-complete state is still
  written to the CRM. Add a final "Synced to MeraCRM" toast only if it actually wrote something.

### Tests (pytest, offline; the `client` fixture runs the local engine)
1. Streaming endpoint with the local engine: `POST /api/coach/{sid}/reply/stream` → status 200,
   `application/x-ndjson`, ≥ 1 `sentence` line, a final `session` line whose payload matches what
   `/reply` would produce for the same state (keys: session_id, messages, slots, next_question, conversation_state, ack_only).
2. Unit-test the incremental JSON reply extractor with a fake delta stream (including escaped quotes and
   `35,000` numbers): the sentence list equals the full reply split by sentence.
3. Arvind capture cases from Part 2 (deterministic extractor + one end-to-end reply).
4. No-company call: a blank session with "Met a customer yesterday." / "It's Mr. Arvind and he is." /
   "He has a budget of about 30000 INR per year." / "20 of his employees." / "He is evaluating Time Champ." →
   after the turns: session `customer` is not None, deal exists, `synced.ok` true, CRM overview shows the
   customer (name Arvind or New prospect), deal ₹30,000, decision_maker 1, note contains "Arvind" and
   "Time Champ". Re-sync does not duplicate the note.
5. `POST /api/coach/{sid}/sync-crm` called twice is idempotent (one note row).
6. All existing 79 tests stay green.

Run `.venv/bin/python -m pytest -q` and `node --check static/app.js`. Report the latency numbers from
`scripts/latency_check.py` (before/after if you can), files changed, commit hash on `feat/voice-speed`.
