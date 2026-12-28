# GroundVoice — voice call UI (replace chat-style voice experience)

Repo `/home/sahil/voice-crm`, branch: create `feat/voice-call-ui` from current HEAD (after the voice-ux work). Commit there. Do not push, merge, or edit `docs/`.

User feedback: **"the UI should look like voice call, not chat."** The voice conversation must feel like a phone call / ChatGPT voice mode — big orb, live waveform, captions, call controls — not chat bubbles with a status strip.

## 1. New full-screen call view

Add `<section id="coach-call" class="call-screen hidden">` — `position: fixed; inset: 0; z-index: 60` above the tab bar (hide the bottom nav while open). Light theme, keep existing tokens (bg `#F6F7F5`, ink `#101613`, accent `#0E9F6E`).

### Top bar
- Left: minimize/close chevron button `id="btn-call-minimize"` — ends the call and returns to the session view.
- Center: "Voice call" eyebrow + live timer `id="call-timer"` (`mm:ss`, starts at call connect).
- Right: "Notes" pill `id="btn-call-notes"` — opens a bottom sheet (`#call-notes-sheet`) containing the session insights: win-chance bar + label, the four accordions (Deal gaps / Best time to call / What to say / Why this score), and the two actions (Book meeting, Save note). Reuse the existing render helpers and handlers so behaviour is identical; the sheet has a drag-handle style header "Session notes" and a close X.

### Middle (flex: 1, vertically centered)
- Customer avatar circle (56px, initial) + name line "S. Kumar · Kumar & Sons" (16px, 600) + status line `id="call-status"`:
  - "Connecting…" (before first listen), "Listening…", "Thinking…", "Speaking…", "Muted".
- **Orb**: 132px circle, radial emerald gradient (`#34D399 → #10b981 → #0E9F6E`), soft inner shadow, white mic icon in the centre. Animated:
  - concentric rings pulsing out while listening;
  - slow breathing glow + active rings driven by playback level while speaking;
  - small rotating shimmer while thinking;
  - static dim while muted.
  Tapping the orb = barge-in / interrupt (same action as `btn-coach-voice` click did).
- **Waveform**: 28 thin rounded bars (4→32px) under the orb, rAF-driven from the live analyser RMS while listening and playback level while speaking (reuse the AudioContext approach from the voice-ux work; new analyser can be shared).

### Captions (replace chat bubbles during the call)
- Bottom of the middle area, max-width 340px, centred:
  - "YOU" label (10px, letter-spacing, muted) + last rep transcript (14px, muted, 2-line clamp).
  - "MERA COACH" label + last coach reply (18px, ink, 3-line clamp).
- Update live: when the rep finishes speaking show their transcript immediately (optimistic from response), and the coach caption on reply arrival. On a new turn, keep the previous coach caption until the new one replaces it.

### Bottom controls (3 across, safe-area padding)
- **Mute** `id="btn-call-mute"`: 56px round surface button with mic icon; toggles to slashed-mic + status "Muted". While muted, do not start listening (VAD loop paused). Unmute resumes listening.
- **End call** `id="btn-call-end"`: 64px round `#DC2626` button with white phone-down icon. Stops audio/recorder/timers, closes overlay, shows toast "Call ended · {mm:ss}", returns to the session view.
- **Notes** (third slot): same action as top-right Notes (opens the notes sheet) — icon of list/notes. (Keep top-right Notes too or drop it; one must remain.)

### Behaviour
- Opening the call view automatically starts the hands-free loop (`startVoiceTurn()` from the voice-ux work: listen → upload `/api/coach/{id}/voice` → play reply → auto-listen). Subsequent turns keep the same session.
- Keep the crisp-reply behaviour and audio playback logic from the previous work; playback goes through the existing Audio element (so the speaking analyser works).
- Ending or minimizing stops media cleanly (existing `stopCoachVoice`, `cleanupCoachVoiceMedia`). If a turn is in flight, abort it.
- Do NOT reuse the old inline voice-sheet/status strip in the session view any more — remove it. The session view below the call overlay is the normal chat + insights view; the call is the voice surface.

## 2. Session view adjustments

- The mic button in the composer (`btn-coach-voice`, keep the id) now opens the call view instead of the inline voice mode. Make it visually distinct: a pill button "Call" with mic icon placed to the left of the composer input (accent fill), or keep the round icon button but add a tooltip "Start voice call". On desktop, also show a secondary button "Start voice call" at the top of the chat panel when the session has ≤ 1 messages.
- Session view keeps: text composer, suggestion chip, insight accordions, header, win-chance bar. Chat bubbles keep the upgraded styling.
- On a fresh session show a small muted hint under the first coach message: "Tap Call to talk, or type below".

## 3. Visual rules

- Full-screen call background: `var(--bg)` with a soft radial emerald tint behind the orb (`radial-gradient(closest-side, rgba(16,185,129,.16), transparent 70%)`); no dark mode.
- Everything sized with `clamp()`/rem so it works from 360px to 1280px (desktop: call overlay renders a centred 440px column on a dimmed backdrop).
- No horizontal scroll at 390×844. All motion guarded with `@media (prefers-reduced-motion: reduce)`.
- Focus styles for buttons; aria-labels ("End call", "Mute microphone", "Session notes", "Minimize call").

## 4. Verification

- All existing tests still pass (`.venv/bin/python -m pytest -q`), including the crisp-reply tests.
- Headless Chromium at 390×844 and 1280×800: open a session, open the call view, check — overlay visible, timer counts, status text changes, Notes sheet opens with the four accordions + Book meeting / Save note working, End call closes the overlay and returns to the session, 0 console errors, no horizontal overflow. Take screenshots of the call view (listening state at minimum) and the notes sheet.
- README: replace the voice-sheet description with the call-screen description (entry points, controls, captions, notes sheet).
