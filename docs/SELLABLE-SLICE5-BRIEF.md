# Build brief — Slice 5: Settings, product-profile editor, onboarding, brand-aware UI

You are working in `/tmp/gv-ui` (git worktree) on branch `feat/ui`. GroundVoice is a
FastAPI + vanilla-JS SPA (no build step). **Edit only files under `static/`** (`index.html`,
`app.js`, `styles.css`). Backend files (`app/*.py`) are being changed by other agents in
parallel — do not touch them.

Read the existing SPA first (`static/index.html` — header, 4 tabs Home / AI Agent / Pipeline /
CRM; `static/app.js` — `state`, `el()`, `apiJson()`, boot sequence; `static/styles.css`).
Keep its conventions (light UI, `.surface-card`, `.btn`, `.field-input`, `.filter-pill`,
`.rep-popover`, toasts via `showToast`). Node syntax check: `node --check static/app.js`.

## A. Brand-aware labels (no hard-coded product names)

`GET /api/me` returns `{user, workspace, role, profile: {product_name, crm_label}}`; the boot
code already stores `state.user` / `state.workspace` — also store `state.profile` (and default
`{product_name: "GroundVoice", crm_label: "CRM"}` if absent).

Replace every user-visible hard-coded "MeraCRM" with the workspace CRM label
(`state.profile.crm_label`), every "Mera Coach" with "AI Agent", and any literal "Mera.work" in
copy with `state.profile.product_name`. Known spots: `static/index.html` lines ~168, 236, 245;
`static/app.js` ~1103, 2091, 2761, 2938, 3177, 3178, 3252, 3347, 4228, 4304, 4692, 4806, 5101,
5161, 5176, 5226, 5314 (grep for `Mera`). Use a tiny helper (e.g. `crmLabel()` /
`productName()`) rather than repeating ternaries. After the edit `grep -n "Mera" static/*` must
return nothing.

## B. Settings screen

Add a **Settings** button in the account popover (`#rep-popover`, above "Sign out"), id
`btn-open-settings`, label "Settings & product". It opens a full-screen sheet/panel (own
overlay, close × and Esc), scrollable, mobile-first (390px). Three sections:

**1. Product profile** (drives the AI coach, call prep and CRM labels)
- Template cards from `GET /api/profile/templates` → `{templates: [{slug, name, description,
  profile}]}`: render name + description + a "Use this template" button →
  `POST /api/profile/apply-template {slug}` → re-render the form with the returned
  `profile` + `template_slug`, toast "Template applied".
- Form fields bound to `GET /api/profile` (`{profile, template_slug}`):
  `product_name` (required), `category`, `one_liner`, `pricing_model`, `crm_label`, `greeting`,
  `value_props` (textarea, one per line → array), `competitors` (comma-separated → array).
  Leave other fields (proof_points, discovery_questions, default_deal_title_tpl …) untouched:
  send them back exactly as received from GET.
- "Save changes" → `PUT /api/profile` with the **full profile object** → toast "Profile saved",
  refresh `state.profile` and re-apply the labels from section A.
- Roles: `state.role` "rep" → inputs disabled + hint "Ask an owner or manager to edit the
  product profile". A `403` from the API → toast with the detail.

**2. Google Calendar** (endpoints are being built by another agent — code against this
contract and degrade gracefully)
- `GET /api/integrations/google/status` → `{configured, connected, email, connected_at}`.
  If the request fails or returns 404 → hide this whole section.
- `configured === false` → muted line "Google Calendar isn't configured on this server."
- connected → "Connected as {email}" + "Disconnect" button → `POST
  /api/integrations/google/disconnect` → refresh the section.
- not connected → "Connect Google Calendar" → `GET /api/integrations/google/connect` →
  `window.location.href = auth_url` (503 → toast the detail).
- If the page was loaded with `?calendar=connected` → toast "Google Calendar connected";
  `?calendar=error` → toast "Google Calendar connection failed" (use the `reason` param if
  present); then strip the query string with `history.replaceState`.

**3. Team**
- `GET /api/workspace/members` → list `{name, email, role, status}` (small rows with role pill).
- Invite form (owner/manager only — hide for rep): email input + role select (owner: owner /
  manager / rep; manager: rep only) → `POST /api/workspace/invites {email, role}` → show the
  returned `invite.link` (absolute URL: `location.origin + invite.link`) with a "Copy link"
  button and the note "Share this link with your teammate — it expires in 7 days." Show API
  errors (e.g. 402 seat limit) as a toast/inline error.

## C. Onboarding wizard (first run)

On boot, after `/api/me`: if `GET /api/customers?q=` returns an empty list **and**
`localStorage.getItem("gv_onboarding_done") !== "1"` → open a 3-step modal wizard:

1. **What do you sell?** — template chips (from the templates list: name only) + 3 fields
   (product name, category, one-liner) → "Continue" saves via `PUT /api/profile` (merge into
   the full profile from GET).
2. **Add your first prospect** — name, company, phone (optional) → `POST /api/prospects`
   (check the payload shape in `app/main.py` / `app/models.py` `CreateProspectRequest`) →
   "Continue"; a "Skip" link moves on without creating.
3. **Record your first debrief** — 3 short lines explaining: tap the mic on AI Agent, talk for
   30 seconds after a meeting, review and confirm → button "Open AI Agent" → close modal,
   switch to the AI Agent tab (`#nav-coach` click).

Progress dots, "Skip tour" link, × close. Setting `gv_onboarding_done = "1"` on finish/skip.
Style: same surface-card/btn language as the app.

## D. Polish

- Empty states: Pipeline, CRM and Home lists show a calm card with a one-line CTA instead of a
  blank area (e.g. Pipeline: "No deals yet — record your first debrief on AI Agent.").
- Any remaining literal "Priya" as a fallback name → `state.user.name`.
- Check the phone layout (the sheet must scroll; nothing clipped).

## Gate

- `node --check static/app.js` passes.
- `git status` → only files under `static/` changed (plus this brief if you commit it).
- Commit on `feat/ui`: `feat(ui): settings, product-profile editor, onboarding and brand-aware labels`.
  Do not push, do not merge.
- End with a 6-line summary: what was added where (ids/sections), labels replaced, endpoints
  consumed, anything you could not do.
