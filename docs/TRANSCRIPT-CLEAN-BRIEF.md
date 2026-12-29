# Brief: strip speech fillers / pauses before anything is stored or sent to CRM

Repo `/home/sahil/voice-crm`, branch **`feat/transcript-clean`** from `master` (HEAD `78f41ef`).
Commit there; never merge/push; do not edit `docs/`, `pitch/`, `.env`.

## User report

"Its getting better but is taking um and pauses also and adding as data in crm"

## Evidence from the LIVE database (session cs_77ea2ab3c6)

Rep utterances as stored (raw Saaras STT output, fillers included):

```
rep | Yeah, so I met uh Mr. Rakesh yesterday. uh He's interested in Mira work. He's from uh Ably Soft.
rep | uh, Mr. Manish is there and I have a meeting with him on this Friday.
```

Consequences in CRM (customer id 28, auto-created from that first message):

```
name = 'Uh Mr' , company = 'Uh Ably Soft', title = 'Decision Maker', industry = 'trading'
```

So "uh" ended up as part of the **customer name and company** (and the raw filler text is saved as the
rep messages / the CRM note transcript). The coach's replies themselves are fine.

## What to build

### 1. `clean_transcript(text: str) -> str` (new deterministic helper — put it in `app/llm.py`, re-export via `app/coach.py`)

Normalise spoken STT text before it is stored, extracted from, or shown. Rules (deterministic, no LLM):

- **Drop standalone filler tokens** (case-insensitive, word boundaries, optional trailing comma):
  `uh, uhh, uh-huh` is NOT a filler (it means yes — keep as "yes" or leave it), `um, umm, uhm, uhhh, ah, ahh, eh, er, erm, hmm, hm, hmmm, mm, mmm, mhm`.
  Careful with `uh-huh` / `uh huh` → leave untouched (do not delete the `uh` inside it).
- **Drop filler phrases**: `you know`, `i mean`, `sort of`, `kind of`, `basically`, `actually`, `literally`,
  `like i said`, `as i said` — only when they are a parenthetical / clause filler (start of sentence, or surrounded
  by commas), never when the word is content ("he kind of ..." is a filler → drop "kind of"; but "they like the demo"
  must keep "like"; do not remove "like" at all — it is too ambiguous).
- **Collapse stutters / repeats**: immediate repeated words ("the the", "I I", "he he") → one word;
  immediate repeated short phrases ("want to want to") → one.
- **Collapse duplicate sentences** inside one message ("X. X." → "X.").
- **Whitespace/punctuation tidy**: collapse multiple spaces, remove spaces before `.,!?`, remove doubled commas,
  remove leading commas/connectors left dangling by filler removal; capitalise the first letter; keep the final
  punctuation as it was (do not add one if absent — `_is_continuing` depends on punctuation presence).
- Elisions: never rewrite words; only delete the fillers listed above, collapse repeats, and tidy punctuation.
- Empty result → return `""` (callers must handle: a message that was *only* fillers is treated as no answer —
  in `reply()` skip the turn: do not insert a rep message, return the existing session payload with
  `ack_only: true`, `conversation_state: "listening_for_rep"`).

Examples to satisfy (use these in tests):
- `"Yeah, so I met uh Mr. Rakesh yesterday. uh He's interested in Mira work. He's from uh Ably Soft."`
  → `"Yeah, so I met Mr. Rakesh yesterday. He's interested in Mira work. He's from Ably Soft."`
- `"uh, Mr. Manish is there and I have a meeting with him on this Friday."`
  → `"Mr. Manish is there and I have a meeting with him on this Friday."`
- `"Um, he he wants the the demo, um, by Friday."` → `"He wants the demo, by Friday."`
- `"He likes the demo."` → unchanged (keep "likes").
- `"We said yes, uh-huh."` → `"We said yes, uh-huh."` (uh-huh preserved).

### 2. Apply it everywhere a rep transcript enters the system

- `coach.reply(session_id, message)`: clean the incoming message at the very top (`clean_msg = clean_transcript(message)`), before
  `_is_continuing`, slot extraction, prospect/company/name extraction, LLM prompt and the INSERT into `coach_messages`.
  Stored rep message + stored coach turn + transcript in `notes` are therefore clean.
- `app/main.py` `/api/voice` (the note → plan capture path, around line 121): clean the `stt.transcribe` result before it is
  handed to the planner/store, and the `/api/coach/{id}/voice` endpoint's returned `transcript` too (coach.reply will clean
  again — make the function idempotent).
- `coach.sync_to_crm`: clean each rep utterance when building `transcript_text` (covers legacy sessions already stored with
  fillers) and clean the note body fields.
- `_extract_person_name_from_message` / `_extract_company_from_message` / `_try_create_prospect_from_message`: strip leading
  honorifics (`Mr.`, `Mr`, `Mrs.`, `Ms.`, `Shri`, `Smt`) and any leftover filler word from the extracted **name**
  ("Mr. Rakesh" → "Rakesh", "Uh Mr" → reject/fallback to the company contact); **company** must not contain filler tokens.
  "He's from uh Ably Soft." → company "Ably Soft"; "I met uh Mr. Rakesh yesterday" → name "Rakesh".
- `clean_transcript` must be idempotent (`clean(clean(x)) == clean(x)`).

### 3. Don't treat the coach's own voice as a rep answer (echo guard, small)

In the live transcript the rep message was an exact copy of the previous coach question
(`rep | How many employees at Ably Soft will be covered on Mera.work?` right after the coach asked it) — the
microphone picked up the TTS. In `coach.reply()` after cleaning: if the cleaned message has >= 4 words and
normalised-token Jaccard similarity with the **last coach message** in the session is >= 0.85, treat it as echo:
store nothing (no rep message, no coach message), return the current session payload unchanged plus
`ack_only: True`, `conversation_state: "listening_for_rep"`. (Real short answers like "yes" or "35000" are < 4 words → unaffected.)

## Tests (pytest, no network — the `client` fixture removes FALLBACK_API_KEY so the local engine runs)

Add `tests/test_transcript_clean.py`:
- the five examples above + idempotency + `"uh-huh"` preservation + `"likes"` preservation + empty/filler-only input.
- `POST /api/coach/start` (blank) then reply with the Ably Soft message above → stored rep message has no "uh"; session
  `customer` has company `"Ably Soft"`, name `"Rakesh"` (not "Uh Mr"/"Uh Ably Soft").
- Scripted flow: "…Mr. Manish is there and I have a meeting with him on this Friday." → rep message stored clean.
- Echo guard: reply exactly the previous coach question → no new rep/coach rows (message count unchanged), response
  `ack_only` True, state `listening_for_rep`; then a normal "150 employees." still works.
- `sync_to_crm` transcript contains no `uh`/`um` tokens (also when a legacy rep row with fillers exists).
- Filler-only message ("um…") does not create a rep row and returns ack_only.

All existing 72 tests must stay green: `.venv/bin/python -m pytest -q`. Also `node --check static/app.js`.

## Report
Files changed, cleaned-behaviour summary, test tail, commit hash on `feat/transcript-clean`.
