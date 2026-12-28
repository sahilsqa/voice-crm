# Brief: stop noise from stalling turns, and make the reply start faster (GroundVoice live voice)

Repo: `/home/sahil/voice-crm`. Work on a NEW branch `feat/noise-gate-latency` created from `master`
(current HEAD `e6d2bbb`). Commit there. Never merge/push. Do not edit `docs/`, `pitch/`, `.env`.

## User-reported symptoms (live, on a real mike in a noisy room)

1. "The conversation is still very sensitive and slow on responding."
2. "If there is any background noise then the agent keeps waiting." — i.e. with a fan / room noise /
   echo the call sits in listening forever and the coach never answers the last thing the rep said.

## Root causes already identified (do not re-diagnose, fix these)

### A. Server turn-merge can be deferred forever by noise (`app/live_stt.py`)
`relay_websocket()` holds a completed `transcript.final` in `pending_final_text` and re-arms the
`TURN_MERGE_MS` (1500 ms) debounce on every incoming `transcript.partial` **and** every
`vad.speech_start` while `pending_final_text` is set. With background noise Sarvam keeps emitting
partials / speech starts, so the debounce never expires and NO `final` is ever sent to the browser.

Required behaviour — replace the debounce with a small, bounded turn aggregator:

- Keep the merge feature: consecutive `transcript.final` texts that arrive before the flush are
  concatenated with a space (this is what stops mid-sentence pauses from being treated as turn ends).
- **Smart flush delay.** When scheduling a flush for the pending text, choose the delay by looking at
  the merged pending text:
  - *complete* → fast flush `TURN_FAST_FLUSH_MS` (default **250 ms**): text ends with `.` `?` `!` `…`
    or Devanagari danda `।`, OR it has **>= 6 words** and does **not** end on a continuation cue.
  - *possibly continuing* → normal merge window `TURN_MERGE_MS` (default **900 ms**, lower the
    current 1500): ends with `,` `;` `:` or a continuation word
    (`and|but|so|also|then|basically|because|plus|or|um|uh|hmm`).
- **Only real new speech may defer the flush.** A `vad.speech_start` or a `transcript.partial` must
  reschedule the flush ONLY if the partial's word count is greater than the word count of the pending
  final text (i.e. the rep actually said new words). Noise / repeated / shorter partials must be
  ignored — do not touch the timer.
- **Hard cap.** Track when the oldest held final was first buffered (`pending_first_at`). No flush may
  be delayed past `TURN_MAX_HOLD_MS` (default **2200 ms**) from that moment — clamp the scheduled
  delay so `pending_first_at + delay <= now + max_hold_remaining`.
- When a new `final` arrives while one is pending for a *complete* previous sentence…
  keep it simple: always concatenate into one pending final (existing behaviour), recompute the delay.
- `flush_pending_final(cancel_timer=...)` / end-of-stream / disconnect / `flush` action semantics stay
  as they are (flush immediately). `session.end` must still flush.
- Keep all existing emitted event shapes: `{"type":"final","text":...,"at":<ms>}`.

### B. Sarvam VAD is at its default sensitivity (`app/live_stt.py` `open_sarvam_realtime_ws`)
The connect call only passes `silence_duration_ms`. Sarvam defaults are `threshold=0.3` (very
sensitive — room noise trips speech start), `min_speech_duration_ms=250`, `prefix_padding_ms=300`.
Pass all four, env-configurable, with these defaults:

- `threshold`: `LIVE_STT_VAD_THRESHOLD` default **"0.55"** (higher = needs louder/clearer speech)
- `min_speech_duration_ms`: `LIVE_STT_MIN_SPEECH_MS` default **"350"**
- `prefix_padding_ms`: `LIVE_STT_PREFIX_PADDING_MS` default **"300"**
- `silence_duration_ms`: keep `LIVE_STT_SILENCE_MS` default **450** (do not raise: it is latency)

Validate/clamp the numbers in the config getters (threshold float 0..1; the ms values int >= 0) so a
bad env value cannot break the connect call. `threshold`/`min_speech_duration_ms`/`prefix_padding_ms`
are strings on the wire (`connect()` takes `str`), same as `silence_duration_ms`.

### C. No server-side noise gate — raw room noise is relayed to the STT VAD
In `client_to_upstream()` every browser chunk is base64'd and sent upstream as-is. Add a small
`NoiseGate` in `app/live_stt.py` applied per binary chunk before encoding:

- Input: little-endian Int16 PCM mono 16 kHz bytes (chunk sizes ~100–160 ms). Compute RMS → dBFS
  (`20*log10(rms/32768)`).
- Maintain an adaptive noise floor `floor_dbfs` (start at `NOISE_GATE_FLOOR_DBFS` default **-50**):
  frames below the current threshold update it with a slow EMA (e.g. 0.95 old / 0.05 new), clamped to
  `>= NOISE_GATE_MIN_FLOOR_DBFS` default **-70**.
- Threshold = `floor_dbfs + NOISE_GATE_MARGIN_DB` default **8**.
- If frame dBFS >= threshold → speech: pass the original bytes, set `last_speech_at = now`.
- Else if `now - last_speech_at <= NOISE_GATE_HANGOVER_MS` (default **500**) → pass original bytes
  (word tails are not clipped).
- Else → send **zeros of the same length** (silence), so the upstream VAD still receives a real-time
  audio timeline (it must not starve / stall) but never sees the room noise.
- `NOISE_GATE_ENABLED` default `1`; set `0` to bypass (pass everything) — must be a pure no-op then.
- The gate must be clock-injectable for tests (pass a `now` or a `time.monotonic` callable) and
  work on any chunk length (multiple of 2 bytes; ignore an odd trailing byte safely).
- Keep it cheap: `array('h')`/`memoryview` or `struct.unpack`, no numpy dependency.

### D. Client drops the fast `final` (`static/app.js`)
In the `ws.onmessage` handler, the `"final"` branch ignores any final that arrives `< 400 ms` after the
last `partial` (`if (cv.lastPartialAt && Date.now() - cv.lastPartialAt < 400) return;`). With the new
250 ms fast flush that would discard legitimate finals and leave the call waiting again.
Remove that time-based drop. The server aggregator is now authoritative; the only final-drop guard
needed is the existing per-call token/`cv.ws !== ws` checks. Still show the final caption and call
`handleLiveFinalTranscript(finalText)`.

## Config (`app/config.py`)

Add getters (env names exactly as above, same defensive style as `get_turn_merge_ms`):

- `get_turn_merge_ms()` → default **900** (was 1500)
- `get_turn_fast_flush_ms()` → `TURN_FAST_FLUSH_MS`, default **250**
- `get_turn_max_hold_ms()` → `TURN_MAX_HOLD_MS`, default **2200**
- `get_live_stt_vad_threshold()` → `LIVE_STT_VAD_THRESHOLD`, default **"0.55"**
- `get_live_stt_min_speech_ms()` → `LIVE_STT_MIN_SPEECH_MS`, default **"350"**
- `get_live_stt_prefix_padding_ms()` → `LIVE_STT_PREFIX_PADDING_MS`, default **"300"**
- `get_noise_gate_enabled()` → `NOISE_GATE_ENABLED`, default **1**
- `get_noise_gate_floor_dbfs()`, `get_noise_gate_min_floor_dbfs()`, `get_noise_gate_margin_db()`,
  `get_noise_gate_hangover_ms()`

Add the new env vars with defaults to `.env.example` (commented defaults are fine) and a short
"Voice tuning" section in `README.md` describing what each knob does and the direction to turn it
(sensitivity vs latency).

## Tests (pytest, no network)

New `tests/test_turn_flush.py`:
- complete sentence final → flush scheduled at `TURN_FAST_FLUSH_MS`, incomplete (ends with "and") →
  `TURN_MERGE_MS`.
- a stream of noise partials that do not add words must NOT move the flush deadline — drive the
  aggregator with a fake clock (inject monotonic) and assert the final is emitted within
  `TURN_MAX_HOLD_MS` even while partials keep arriving.
- two consecutive finals ("I met the client on Monday" + "and he wants pricing") merge into one final.
- `flush_pending_final()` still emits immediately and clears state.

New `tests/test_noise_gate.py`:
- steady -60 dBFS noise frames are zeroed after the hangover; louder speech frames pass unchanged;
  the 500 ms hangover keeps the tail of speech; `enabled=0` is a byte-identical no-op; disabled gate
  or an empty chunk returns input unchanged; odd-length input is handled.
- adaptive floor: after a noisy period the threshold rises and quiet speech above it still passes.

All 50 existing tests must still pass (`50 passed`+). Do not weaken or delete existing tests.

## Verification commands (run these, paste the tail of output in your report)

```
cd /home/sahil/voice-crm
.venv/bin/python -m pytest -q
node --check static/app.js
```

If you can, also drive the relay locally with the existing `scripts/live_check.py` style script (needs
`SARVAM_API_KEY` from `.env`; it is optional for this brief — tests + syntax are the required gate).

## Report

Write your final report to stdout: files changed, the exact defaults used, the test output tail, and
anything you could not verify. Commit on `feat/noise-gate-latency` with a message like
`fix(voice): noise-robust turn flush, VAD tuning and server noise gate`.
