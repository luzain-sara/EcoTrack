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

## Repository snapshot (checked 2026-12-17)
- `origin/main` and `origin/feature/truck-dispatch` both point at the initial README commit
  (`c5139ae`). No Member 1 branch exists on the remote. No other member has pushed backend APIs,
  tables, migrations or frontend code yet, so there was nothing to merge and nothing in conflict.
- Consequence: the bin and dispatch integrations are still **mock adapters** (`services/bins.py`,
  `services/dispatch.py`), labelled as mock in the UI. Real calls start when `BIN_API_URL` /
  `DISPATCH_API_URL` are set; the contracts are in [API.md](API.md).
- The only Supabase project visible to the author's account was an unrelated, inactive one, so no
  shared EcoTrack project exists yet and the migration has not been run on real Supabase.
- Re-check `git fetch --all` and the schema query in [SUPABASE_SETUP.md](SUPABASE_SETUP.md) step 2
  before running the migration: if a teammate has added `profiles`, `complaints`, `incidents` or
  `notifications` tables by then, agree on one schema first.

## Status

### Built
- [x] Registration, login, logout, profile, role-guarded routes, backend token verification
- [x] Citizen dashboard, complaint form (map, GPS, photo), my complaints, tracking
- [x] Official review: filters, photos, notes, verify/reject/duplicate, priority, dispatch approval
- [x] Serious incidents, officer review, simulated referral, summary export, audit log
- [x] Notifications (badge, list, mark read)
- [x] Mock adapters for Member 1 (bins) and Member 2 (dispatch)

### Tested locally
| What | How |
|---|---|
| API rules, permissions, lifecycle, uploads, incidents, notifications | `backend` → `pytest` (fake Supabase) |
| Migration, sign-up trigger, Row Level Security, grants | `supabase/tests` → `npm test` (PGlite, stand-in for Supabase's auth/storage schemas) |
| Every page renders; roles are blocked from other roles' pages | `frontend` → `npm test` |

### Not yet tested (needs the shared Supabase project)
- [ ] Migration on real Supabase
- [ ] Real registration, login and token verification
- [ ] Backend database queries against the real Supabase API
- [ ] Image upload and signed image links in real Storage
- [ ] Realtime notification updates
- [ ] Clicking through the app in a browser (maps, GPS, forms, mobile layout)

### Needs teammates
- [ ] Member 2: dispatch API per [API.md](API.md), then set `DISPATCH_API_URL`
- [ ] Member 1: bin API, then set `BIN_API_URL`; add our review pages to their dashboard
- [ ] Merge to `main` through a pull request

### Later
- [ ] Deploy to Render and Vercel
- [ ] Reverse geocoding (fill the address from the map pin)
- [ ] Database transactions for status change + history (currently separate calls)
