# Member 3 — Citizen Portal, Complaints, Incidents & Security

Branch: `rach-m3`. API contracts: [API.md](API.md). Database setup: [SUPABASE_SETUP.md](SUPABASE_SETUP.md).

## Structure
```
backend/app/        main.py, config.py, db.py, auth.py, constants.py, schemas.py
  routers/          users, complaints, admin_complaints, incidents, notifications, integrations
  services/         complaints, events (history/notify/audit), storage, dispatch, bins
backend/scripts/    set_role.py (create admin / officer / driver)
backend/tests/      API tests with an in-memory fake Supabase
frontend/src/       App.jsx (routes), context/, components/, hooks/, lib/
  pages/            auth/, citizen/, admin/, Notifications.jsx, Profile.jsx
frontend/tests/     page rendering and role-guard tests
supabase/           migrations/ and tests/
```

## How it works (for the viva)
1. **Login:** the browser signs in with Supabase Auth and receives a token (JWT). Our code never
   stores passwords.
2. **Every API call** sends that token. FastAPI asks Supabase Auth to verify it, then reads the role
   from the `profiles` table (`backend/app/auth.py`).
3. **Data** is read and written only by FastAPI, using the service-role key kept on the server.
4. **Second lock:** a logged-in browser can read only profiles and notifications directly, filtered
   by Row Level Security. It can write nothing.
5. **Roles:** every sign-up becomes `citizen` (database trigger). Only someone with the server key
   can promote an account.
6. **Status changes** follow a fixed table (`constants.py`); each one writes history and a
   notification.
7. **Serious incidents** are a separate table and separate screens, visible to the reporter and
   incident officers only, never sent to trucks. Police referrals are simulated records.

## Database
| Table | Purpose |
|---|---|
| `profiles` | name, phone, ward, role, is_incident_officer (`id` → `auth.users`) |
| `complaints` | complaint, status, priority, dispatch details (`BLR-CMP-1001…`) |
| `complaint_images` | storage paths of photos |
| `complaint_history` | status changes and notes (`is_internal` = staff only) |
| `incidents`, `incident_history` | serious incidents (`BLR-INC-101…`) |
| `police_referrals` | simulated referrals |
| `notifications` | in-app notifications |
| `audit_logs` | record of official actions and incident views |

`users` from the brief is called `profiles` so it does not clash with Supabase's `auth.users`.

## Repository snapshot (re-checked 2026-12-19)
- `origin/main` and `origin/feature/truck-dispatch` both still point at the initial README commit
  (`c5139ae`). No Member 1 branch exists on the remote. No other member has pushed backend APIs,
  tables, migrations or frontend code, so there was nothing to merge and nothing in conflict.
- Consequence: the bin and dispatch integrations are still **mock adapters** (`services/bins.py`,
  `services/dispatch.py`), labelled `MOCK DATA` in the UI. Real calls start when `BIN_API_URL` /
  `DISPATCH_API_URL` are set; the contracts are in [API.md](API.md).
- The shared Supabase project (`urhrlenxavrdiwkkrecv`, "EcoTrack") was **empty** when the migration
  was applied on 2026-12-19: no tables, policies, functions, triggers, buckets or users, so nothing
  of a teammate's could conflict or be overwritten.
- Re-check `git fetch --all` and the schema query in [SUPABASE_SETUP.md](SUPABASE_SETUP.md) step 2
  before any further migration: if a teammate has added `profiles`, `complaints`, `incidents` or
  `notifications` tables by then, agree on one schema first.

## Status

### Built
- [x] Registration, login, logout, profile, role-guarded routes, backend token verification
- [x] Citizen dashboard, complaint form (map, GPS, photo), my complaints, tracking
- [x] Official review: filters, photos, notes, verify/reject/duplicate, priority, dispatch approval
- [x] Serious incidents, officer review, simulated referral, summary export, audit log
- [x] Notifications (badge, list, mark read)
- [x] Mock adapters for Member 1 (bins) and Member 2 (dispatch)

### Tested locally (no real database)
| What | How |
|---|---|
| API rules, permissions, lifecycle, uploads, incidents, notifications | `backend` → `pytest` (fake Supabase) — 40 tests |
| Migration, sign-up trigger, Row Level Security, grants | `supabase/tests` → `npm test` (PGlite, stand-in for Supabase's auth/storage schemas) — 22 tests |
| Every page renders; roles are blocked from other roles' pages | `frontend` → `npm test` — 30 tests |

### Tested on the real shared Supabase project (2026-12-19)
Run with `backend` → `python -m scripts.e2e_real_supabase` against a running backend (162 checks):

- [x] Migration applied to real Supabase; 9 tables with RLS, 2 private buckets, Realtime on `notifications`
- [x] Login, wrong password, token verification (no / garbage token → 401), role from `profiles`
- [x] Role cannot be set by profile update, by sign-up metadata, or through PostgREST
- [x] All 7 complaint categories; validation (422/413); photo upload, signed URL, private bucket
- [x] Citizen isolation (404 on another citizen's complaint, photo, notification, incident)
- [x] Admin review, filters, verify / reject (reason required) / duplicate, internal notes hidden from citizens
- [x] Dispatch request + approval (MOCK truck), collection callback `IN_PROGRESS` → `RESOLVED`,
  integration-key separation (the outgoing dispatch / bin keys are rejected on the callback)
- [x] Notifications at each stage, mark read / read-all; Realtime badge updates within ~1 s (browser)
- [x] Serious incidents: officer-only access, private notes, audit trail, simulated referral,
  export, no report details in notifications, never reachable from the complaint / dispatch API
- [x] Direct database access with the browser key: no reads of staff tables for any role, no writes
- [x] Spam limits (incidents 5/hour → 429)
- [x] Browser (Chrome): login/logout, dashboard, complaint form with map pin + photo, tracking page,
  notifications, profile edit, incident form + emergency guidance, admin review + dispatch,
  officer incident queue, role-blocked pages, mobile widths (320, 360, 390 px) without horizontal scroll and with every nav tab visible,
  no console errors, no 5xx from the backend

### Not tested / known limits
- [ ] **Real registration through the sign-up form.** Supabase rejects non-deliverable email
  domains and the shared project currently has *Confirm email* **on**, so a new citizen cannot log in
  until they click a mail link. Test accounts were created with the admin API instead. Decide with
  Luzain whether to turn *Confirm email* off for the demo (see [SUPABASE_SETUP.md](SUPABASE_SETUP.md)).
- [ ] GPS ("Use my current location") — needs a real device / permission prompt
- [ ] Phone browsers (only a 390 px viewport was checked)
- [ ] Supabase "Leaked password protection" is off (Pro plan only)

### Needs teammates
- [ ] Member 2: dispatch API per [API.md](API.md), then set `DISPATCH_API_URL`
- [ ] Member 1: bin API, then set `BIN_API_URL`; add our review pages to their dashboard
- [ ] Merge to `main` through a pull request

### Later
- [ ] Deploy to Render and Vercel
- [ ] Reverse geocoding (fill the address from the map pin)
- [ ] Database transactions for status change + history (currently separate calls)
