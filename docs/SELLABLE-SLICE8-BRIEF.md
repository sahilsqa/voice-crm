# Build brief — Slice 8: placeholder prospect UX (coach "stuck on Unnamed account")

Worktree `/tmp/gv-ph`, branch `feat/placeholder`. Backend only (`app/coach.py` + tests).
Do not touch `static/`.

## Bug (from a live session)

A rep tapped the mic with no customer selected and said "Hey so I just want to understand how
you can help me." then, next turn, "Continue." Result: `_prospect_fallback_if_needed` created a
placeholder customer `name='New prospect', company='Unnamed account'` (because the condition is
`if not has_signal and n_rep_msgs < 2: return` — at rep message #2 it creates unconditionally),
and the coach's next question read:

  "Before we build the pitch, let's confirm who actually signs off on this rollout at
   **Unnamed account** — is it the owner or someone else?"

The rep never named a company, so the coach skipped the `customer` slot (a customer row exists)
and started interrogating about "Unnamed account". From the rep's side the agent looks stuck.

## Fix

1. **`_prospect_fallback_if_needed`** (app/coach.py ~L2440): create the placeholder only when
   `has_signal` is true (same `_HAS_SIGNAL_SLOTS` check as today). Remove the
   `n_rep_msgs < 2 → return` escape that lets message #2 create one with zero signal. So:
   no signal → never create; signal → create as before.
2. **Placeholder recognition helper** (e.g. `_is_placeholder_customer(cust)` — name in
   {"New prospect", ""} and/or company == "Unnamed account", also names ending in " Contact"):
   - in `_pick_next_question` (and anywhere else that renders the contact/company into a
     question or prompt): treat a placeholder as **no customer** — ask the `customer` question
     ("Which company is this contact with?") while `_ask_count("customer") < 2`, and never print
     "Unnamed account" or "New prospect" in any coach text. If a name is shown, use
     "the contact"/"the account".
   - in `_init_slots` / slot hydration do NOT back-fill `customer` from a placeholder's
     name/company.
   - when the rep later gives a real company/name, the placeholder must be renamed (existing
     `decision_maker_name` rename already exists — extend so a captured company/name renames
     the placeholder to that company/contact).
3. The coach should still eventually sync (deal/note on the placeholder) — keep that path.

## Tests — new `tests/test_placeholder.py`

- Start a session with no customer, reply "Hey so I just want to understand how you can
  help me." then "Continue." → no customer row created, no "Unnamed account"/"New prospect" in
  any coach message, the coach asks which company.
- With a signal ("It's Mr. Arvind and he is.") → placeholder IS created (name Arvind or
  New prospect as today) and sync works.
- With a placeholder customer already in the DB, `_pick_next_question` never contains
  "Unnamed account"; and after the rep says "The company is Tata Power", the customer/name
  gets updated.

## Gate

`.venv/bin/python -m pytest -q` from `/tmp/gv-ph` — all existing tests + new green.
Commit on `feat/placeholder`: `fix(coach): never interrogate the rep about a placeholder account`.
Do not push/merge. Print a 5-line summary.
