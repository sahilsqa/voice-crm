# GroundVoice — crisp replies + lively voice conversation UI + faster turns (build brief)

Repo `/home/sahil/voice-crm`, branch: create `feat/voice-ux` from current HEAD (`feat/voice-conversation`). Commit there. Do not push, merge, or edit `docs/`.

Three problems to fix, all in one pass:

1. **Replies are long and rambling** (350–450 chars → 30 s of audio). They must be crisp: 1–2 short sentences, ≤ 30 words.
2. **The conversation UI is boring** (plain bubbles, thin status strip). Make the Coach chat feel alive without breaking the clean light theme.
3. **Voice turns are slow** (measured 6.2 s: STT 0.7 s + LLM 2.3 s + TTS 3.2 s). Short replies + token caps + tighter timing should bring a turn to ~2.5–3.5 s.

## 1. Backend — crisp, bounded replies

### app/coach.py `_build_coach_prompt`
Replace the reply/talking-point rules with:
- `reply`: **1–2 short sentences, ≤ 30 words total**. One acknowledgement of what the rep said + one insight or proof mention + at most ONE short question (only if `SUGGESTED_NEXT_QUESTION` is non-empty). No filler ("Certainly", "Great question", "I'd be happy to"), no restating the deal numbers unless essential, no bullet lists.
- `next_question`: ≤ 15 words, plain question.
- `talking_points`: 2–3 items, each ≤ 12 words.
- `private_notes`: max 2 sentences (≤ 35 words).
- `opening_line`: ≤ 18 words.
- Never talk about yourself as a product or mention third-party API vendors.

### Post-processing guard (do not rely on the LLM)
Add `crisp_reply(text)` (e.g. in `app/coach.py`, used for both `start_session` and `reply` before storing/returning):
- collapse whitespace; strip markdown `**`, backticks, leading dashes.
- If length > 220 chars: keep only the first 2 sentences (split on `. `, `! `, `? `) then, if still > 220, cut at the last word boundary before 220 and append `…`.
- Also clamp `next_question` to 120 chars, `talking_points` to 3 items × 140 chars, `private_notes` to 320 chars, `opening_line` to 160 chars.
- Apply the same clamp to the deterministic local fallback output in `app/llm.py` `_local_extract_coach` so behaviour is identical without keys (its reply templates should already be short — single sentence + one question).

### app/llm.py `_call_openai_compatible`
Add `"max_tokens": 400` to the payload (keeps JSON complete but caps rambling).

### app/tts.py
Cap text passed to TTS at 600 chars (was 1500) — with the crisp reply cap this is just a backstop.

## 2. Frontend — make the conversation feel alive (light theme, emerald accent as-is)

Keep every existing behaviour and id (`btn-coach-voice`, `btn-coach-voice-end`, `coach-voice-status`, suggestion chip, schedule sheet, save note). Files: `static/app.js`, `static/styles.css`, `static/index.html`.

### Chat bubbles
- Coach bubbles: white surface, 1px `--line`, 16px radius, small emerald avatar dot; show a tiny "Coach" label only on the first bubble of a coach group.
- Rep bubbles: emerald-soft background (`--accent-soft`), ink text, right aligned.
- Tiny muted timestamp (HH:MM) under the last bubble of each group only.
- Entry animation: 180 ms fade + 6px slide-up on new bubbles; disabled under `prefers-reduced-motion`.
- Auto-scroll to the newest message after every render.

### Thinking indicator
While a text reply or voice turn is pending, append a temporary coach bubble with three bouncing dots (`typing-dots`) — replaces nothing; removed when the reply lands.

### Voice sheet (replaces the thin status strip while voice mode is active)
Anchor above the composer (same place as the current status strip; keep id `coach-voice-status` on it):
- Rounded card (surface, `--line`, 20px radius, soft shadow) containing:
  - **Mic orb**: 64px circle, emerald gradient `#10b981 → #0E9F6E`, white mic icon; two concentric pulse rings animating outward while `listening`; slower breathing glow while `speaking`; static while `thinking` (orb gets a subtle rotating conic ring or pulsing dot).
  - **Waveform**: 24 thin vertical bars (height 4–28px) reacting to real audio level via `requestAnimationFrame`: while listening use the existing VAD `AnalyserNode` RMS (store the analyser in `state.coachVoice.analyser`); while speaking attach an `AudioContext.createMediaElementSource(audio)` → `AnalyserNode` to the reply audio element and animate from that (create one shared AudioContext; if unavailable fall back to a CSS keyframe animation on the bars). Bars use `transform: scaleY()` with transitions off.
  - **State line**: `Listening…` / `Thinking…` / `Speaking…` + hint: "Tap the orb to interrupt" (speaking) / "Speak now" (listening).
  - Top-right **End** pill button (`btn-coach-voice-end`).
  - Tapping the orb during voice mode = same action as `btn-coach-voice` (barge-in / stop).
- The composer's mic button (`btn-coach-voice`) stays for entering voice mode; hide the suggestion chip while voice mode is active; show the normal composer again on End.
- Smooth height transition when the sheet appears (~200 ms).

### Idle empty state in a fresh session
Under the coach's first message, show a small muted hint "Tap the mic to talk, or type below" (only when there are ≤1 messages).

### Motion polish
- Send button: slight scale on press; disabled state dimmed.
- Orb pulse keyframes; shimmer on the thinking dots. All animations guarded by `@media (prefers-reduced-motion: reduce)`.

## 3. Latency

- Frontend VAD: `SILENCE_MS` 1200 → 800; auto-listen delay after playback 300 ms → 200 ms.
- Keep the single `/api/coach/{id}/voice` round-trip (STT → LLM → TTS).
- Report measured timings after the change (curl `time_total` for `/api/coach/{id}/voice` with the 18.9 s sample in `~/.hermes/cache/documents/native-inputs/814069bee083ab8c2d8014003ca2aeb95d3f2b66e1372ca79b2440987d984b3d/audio_296a60a7767c.ogg`, and the reply char count + audio duration via ffprobe).

## 4. Tests

- Keep the 24 existing tests passing.
- Add `tests/test_crisp_replies.py`:
  1. Patch `llm.call_structured` to return a 600-char reply with 4 sentences → `coach.reply()` result's last message is ≤ 220 chars and ≤ 2 sentences.
  2. Patch to return long `talking_points` (5 × 200 chars), long `private_notes`, long `next_question` → session payload clamps to 3 items/140 chars, 320 chars, 120 chars.
  3. `tts.synthesize` with 2000 chars sends ≤ 600 chars to the API (inspect the patched httpx payload).
  4. `_call_openai_compatible` payload includes `max_tokens: 400` (mock httpx post, inspect json kwarg).

## 5. Docs

README: note the crisp-reply contract (≤ 30 words, 1–2 sentences) and the voice sheet UI.

## Acceptance

- `.venv/bin/python -m pytest -q` green (24 old + new).
- Browser at 390×844 and 1280×800: voice mode shows the animated voice sheet (orb + waveform + state), bubbles have the new styling, thinking dots appear while waiting, no horizontal overflow, no console errors.
- Live voice turn (text reply length) demonstrably shorter: reply ≤ 220 chars, audio ≤ ~15 s, total `/api/coach/{id}/voice` time reported and lower than the 6.2 s baseline.
