# Hotfix brief: the coach went silent after the fast turn flush

Repo `/home/sahil/voice-crm`, branch **`feat/speak-fix`** from `master` (HEAD `3243f07`).
Commit there; never merge or push; do not edit `docs/`, `pitch/`, `.env`.

## Live symptom (seen in production logs right after the noise-gate deploy)

In a real call the coach spoke the first one or two turns and then stopped speaking entirely:
`POST /api/coach/{id}/reply` kept returning 200 but the browser requested **no** `/api/tts/stream`
URL for the later turns. Reproduced against the API:

```
POST /api/coach/start {"customer_id":4,"rep":"Priya"}
POST /api/coach/<sid>/reply {"message":"He is the Director."}
-> ack_only: true, conversation_state: "listening_for_rep", next_question: null
   reply: "Got it — noted."
```

The browser correctly skips TTS for an ack-only turn (`isAckOnly` in `static/app.js`), so the
agent is silent on every short-but-complete sentence.

## Root cause

`app/coach.py::_is_continuing()` returns True for **any** message with fewer than 6 words (rule 1),
even when it ends with terminal punctuation. That heuristic was written for the old 1.5 s turn merge,
where several sentences were glued into one long final. The new fast flush (250 ms for sentences that
end with `. ? ! … ।`) now delivers each short sentence as its own turn, so nearly every rep sentence
hits the ack-only path (no LLM reply, `next_question: null`, client plays no audio) and the coach
goes silent.

## Fix (minimal, behaviour-preserving elsewhere)

In `app/coach.py::_is_continuing()` reorder the checks so terminal punctuation wins over the word
count, **after** the ellipsis and trailing-filler checks:

1. empty → True (unchanged)
2. ends with `...` or `…` → True (unchanged)
3. last word is a trailing conjunction/filler → True (unchanged — `"He liked the demo a lot so."`
   must stay True)
4. **ends with terminal punctuation (`.`, `!`, `?`, `।`) → False** (complete turn) — regardless of how
   many words it has
5. fewer than 6 words → True (short unpunctuated fragments such as `"budget is 90000"` stay ack-only)
6. existing numeric-ending rule → unchanged for the rest
7. otherwise False

Keep `_build_continuing_ack`, the ack-only path and `_compute_conversation_state` untouched.

## Tests

- `tests/test_natural_turn.py::test_is_continuing_heuristic_cases`: update the "short fragments"
  expectations that contradict the new rule — `"We need it next month."` is now **False** (it is a
  punctuated sentence). Keep `"budget is 90000"` and `"and also"` True; keep the filler/ellipsis
  cases True.
- Add cases: `"He is the Director."` → False, `"Yes."` → False, `"budget is 90000."` → False.
- Add a reply test (like the existing reply tests in that file, without network): after
  `POST /api/coach/start`, replying `"He is the Director."` returns `ack_only` **False**,
  `conversation_state != "listening_for_rep"`, a non-null `next_question`, and a coach message that
  is not the "Got it — noted." ack. Also assert the existing unpunctuated fragment still takes the
  ack-only path (e.g. `"budget is 90000"` → `ack_only` True).
- All existing tests must stay green.

## Verify

```
cd /home/sahil/voice-crm
.venv/bin/python -m pytest -q
node --check static/app.js
```

Report: the diff summary, test tail, commit hash on `feat/speak-fix`.
