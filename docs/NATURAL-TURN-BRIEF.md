# GroundVoice — natural conversational turn-taking (no interruptions)

Repo `/home/sahil/voice-crm`, branch: create `feat/natural-turn` from current HEAD (`feat/live-voice`). Commit there. Do not push, merge, or edit `docs/`.

User feedback: *"the voice agent is overlapping and not letting me complete… once he has all the details from the sales person, then only he should talk about other deals or other queries. It should be a very natural conversation."*

Root cause observed today:
1. Sarvam emits `transcript.final` on any short pause — including mid-sentence pauses — and the browser immediately POSTs it to `/api/coach/{id}/reply`, which **always** produces a new coach reply + TTS, so the agent interrupts the rep constantly.
2. The coach reply always ends with a question (the gap-priority question or a suggestion chip question), and the frontend auto-restarts listening 150 ms after playback ends with no regard for what the rep already said.
3. The reply prompt tells the model to always "ask at most ONE question (SUGGESTED_NEXT_QUESTION)" — it never lets the rep finish their thought.

Target: the rep can speak a whole multi-sentence briefing; the coach only responds when the rep has actually finished (a real pause), acknowledges + captures facts, asks ONE follow-up at a time, and only moves to other topics/suggestions once the briefing is complete.

## A. Server-side: don't react to every `final`

### `app/live_stt.py`
- Add a **turn-end debounce/merge**: instead of forwarding every Sarvam `transcript.final` as its own `final` event, hold finals briefly and merge consecutive utterances that arrive without a coach reply in between:
  - Keep `pending_final_text` and `pending_final_at` (monotonic).
  - On `transcript.final`: if `pending_final_text` exists, append `" " + text`; else set it. Start/reset a debounce timer of **`TURN_MERGE_MS` (default 1500 ms)**, configurable via env `TURN_MERGE_MS` (`get_turn_merge_ms()` in `app/config.py`).
  - When the timer fires (no new `transcript.final` in that window), emit a single `{"type":"final","text":"<merged>","at":ms}` to the client and clear the pending state.
  - On `session.end` / client end / disconnect: flush any pending merge immediately before closing.
  - Keep `partial` events unchanged (live caption still updates per partial).
  - Keep `speech_start` forwarding, but: **do not** forward `speech_start` as a "barge-in kill" if the coach is mid-reply and the rep is just continuing their same briefing — the client will handle barge-in itself only when the rep speaks for > 600 ms (see B). Simpler: keep forwarding `speech_start`, the client decides.
- Note: Sarvam `silence_duration_ms` also drives the endpointing; keep 450 ms (rep gets `final` fast) but our merge window of 1500 ms means the coach only acts ~1.5 s after the rep is genuinely done. Make this configurable (`TURN_MERGE_MS`).

### `app/coach.py` prompt (`_build_coach_prompt`)
Rewrite rule 3–5 for natural conversation:
- `reply`: 1–2 short sentences (≤ 30 words). **Do not ask a question when the rep is still describing the call** — acknowledge + confirm what you captured, and only ask the next question when `REP_MESSAGE` looks like a complete answer or when the rep asks something.
- Add a new input line `REP_IS_CONTINUING: true|false` (computed by the router in B below: true when the message reads like an unfinished/streaming utterance, e.g. ends without punctuation, very short, or contains continuation cues "and…", "also…", "basically…", "so…", "then…").
- When `REP_IS_CONTINUING: true`: `reply` = a short acknowledgement only ("Got it — noted." / "Okay, keep going."), `next_question: null`, `slot_updates` still extracted.
- When all 6 slots are filled** and `REP_IS_CONTINUING` is false: `reply` should summarise + give the suggestion (best time window, what to say, proof) and only ask "Want me to log this and book the call?" — do NOT invent new discovery questions.

### `app/coach.py` reply routing
- Add helper `_is_continuing(message: str) -> bool`: true when the trimmed message is < 6 words, OR doesn't end with terminal punctuation and the last token isn't a number/amount, OR ends with a conjunction filler ("and", "but", "so", "also", "then", "because", "plus", "with", "like"). (Keep it simple & deterministic.)
- In `reply()`: compute `continuing = _is_continuing(clean_msg)`. If `continuing`:
  - still run slot extraction + scoring (state updates as usual),
  - set `next_question = None` and reply text = short ack (don't call the LLM for text at all — deterministic "Got it — noted." style, ≤ 6 words),
  - persist the rep message and the ack as the coach message (so the transcript is coherent),
  - return session payload with `next_question: None`.
- If not continuing: normal LLM flow. In `_pick_next_question`, still strict priority order, but if ALL slots are filled return `(None, None)` and the reply should hand over the suggestion (best window + proof) rather than a new question.
- Session payload: add `"conversation_state": "listening_for_rep" | "ready_for_question" | "brief_complete"` — computed from slots + continuing flag (useful for the frontend). Optional but nice.

## B. Frontend: let the rep finish; only then reply

### `static/app.js` (call view, live WS mode)
- **Barge-in** (rep talks over the coach): currently `msg.type === "speech_start"` immediately kills playback. Keep that (a human does talk over), but only after real speech: track partial text length growth; if `speech_start` arrives and no `partial` with ≥ 2 new words within 700 ms, ignore it and let the coach keep talking.
- **No auto-question loop**: when playback of the coach's reply finishes → wait for the rep; do NOT force a new listening turn if the last rep message was `continuing` (server said so via ack reply) — the mic is already live in live WS mode (audio keeps flowing). Just set `phase = "listening"` and leave the socket open. (This is already the case for live mode — verify nothing reconnects.)
- **Suggestion chip**: only show/enable when `session.conversation_state === "brief_complete"` or `next_question` non-null AND the last message role is coach (not rep). While the rep is mid-briefing (their last message is rep and state is `listening_for_rep`), hide the chip and the caption "Ask: …".
- **Rep talking indicator**: while partials are streaming in, show `Listening…` and the rep caption; never let a new coach reply start while a partial is still arriving within the last 800 ms (guard: if a `final` arrives and `Date.now() - lastPartialAt < 400ms` and the server didn't merge it, skip the reply POST — the merge on the server should prevent this; belt & braces).
- `handleLiveFinalTranscript`: if the returned session has `conversation_state === "listening_for_rep"` (ack-only, no question), do NOT play audio for the ack — just show the caption briefly and keep listening. Play audio only when the reply contains real content (i.e. `next_question` non-null or reply length > 12 chars and not an ack phrase). Mark ack replies with a flag: server returns `"ack_only": true` in the session payload when it took the continuing shortcut.
- Keep everything else: timer, orb, waveform, captions, mute/end/notes, fallback upload mode.

## C. Tests

- `tests/test_natural_turn.py`:
  1. `_is_continuing` unit cases: "We need it live by next month" → False (ends with punctuation? no — ensure the rule uses word count (<6 = True) so a 5-word reply is continuing: test with a 7-word sentence + punctuation → False; "and also" → True; "basically they said the price is high" → True). Document the exact heuristic in code comments.
  2. `coach.reply` with a continuing message (patched `llm.call_structured` not called) → `ack_only: True`, `next_question is None`, reply length ≤ 40 chars, slots still updated from the message (e.g. "budget is 90000").
  3. `coach.reply` with a complete message → `ack_only` false, normal flow.
  4. `relay_websocket` merge: feed two `transcript.final` events 300 ms apart via a fake upstream → client receives ONE `final` with merged text after ~1.5 s (use monkeypatched `TURN_MERGE_MS` small, e.g. 100 ms in the test, read from env/config).
- All existing tests (39) must stay green. `.venv/bin/python -m pytest -q`.

## D. Verification (real stack)

- Local server with keys: use `scripts/live_check.py` or write a small check that streams TWO short utterances via the WS (e.g. cut the 18.9 s sample into two 9 s halves, 0.3 s apart) → assert the client gets ONE merged `final` containing both halves' text (or at least only one `final`, after the merge window).
- Browser (headless 390×844): call screen live mode — confirm `Listening…`, partial captions update, no `Thinking…` while partials stream, and after the merged final the coach replies once.
- Report the measured merge timing (time from last `transcript.final` from Sarvam to the merged `final` delivered to the client: should be ≈ `TURN_MERGE_MS` = 1.5 s).
- README: document the turn-taking rules (merge window, ack-only while continuing, suggestion only when brief complete).

## Acceptance
- Rep can speak several sentences with pauses and gets ONE coach reply after finishing, not one per pause.
- While mid-briefing the coach sends only short acks and never new questions; once the briefing is complete it gives the next question / suggestion.
- `pytest -q` green; call UI verified; timings reported.
