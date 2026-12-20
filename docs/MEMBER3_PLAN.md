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
- *Update 2026-12-20:* Member 2 pushed `origin/feature/truck-dispatch` (`8f4dc7d`: fleet API, migrations 002-004,
  `docs/member2/*`). A scratch merge of it with this branch had no conflicts. Member 1 still has no branch.
  The dispatch adapter now follows her documented contract; the bin integration is still a mock.
- On 2026-12-19 `origin/main` and `origin/feature/truck-dispatch` both pointed at the initial README commit
  (`c5139ae`), so the integrations were **mock adapters** (`services/bins.py`, `services/dispatch.py`), labelled
  `MOCK DATA` in the UI. Real calls start when `BIN_API_URL` / `DISPATCH_API_URL` are set; contracts in [API.md](API.md).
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
- [x] **M3-R1** dispatch error handling and safe retry: typed errors (business / network / timeout / upstream),
  plain messages, expired/refused recommendations cannot be approved, "ask again" / "new recommendation",
  double-click and retry safety (single-flight in the page; Member 2's idempotent create / approve / cancel)
- [x] **M3-R3** cancellation sync: rejecting or marking duplicate a dispatched complaint cancels the fleet request
  first (fail-closed), retry/reconcile for uncertain outcomes, late callbacks cannot revive a cancelled complaint,
  audit trail of every attempt. Needs migration `005_member3_dispatch_sync.sql` (**written, not applied**)
- [x] **Final integration corrections** (after Member 2's review of `aa57d35`, see INTEGRATION_GUIDE):
  - *Cancellation safety:* a reject/duplicate first reads the fleet status; EN_ROUTE/ARRIVED (or request `IN_PROGRESS`) is refused
    with 409 `REQUEST_IN_PROGRESS` without calling cancel or touching the complaint. Member 2's own `409 REQUEST_IN_PROGRESS` on the
    cancel is authoritative and handled the same way; fleet administrators keep their separate authority.
  - *Structured eligibility errors:* `TRUCK_NOT_ELIGIBLE.extra.reasons` as `[{code, message}]` (and bare codes) become readable
    sentences in our own words; malformed input degrades to the general sentence; upstream text is never shown.
  - *Reassignment:* an `ASSIGNED` complaint whose fleet request is back to `OPEN`/`PENDING_APPROVAL`/`NO_TRUCK_AVAILABLE` returns to
    `VERIFIED` (conditional, audited, history kept); stale truck, version and recommendation are cleared; the request id is kept so a
    fresh recommendation never makes a duplicate; an old callback gets 409 `COMPLAINT_NOT_ASSIGNED`. A started collection is never reverted.

### Tested locally (no real database)
| What | How |
|---|---|
| API rules, permissions, lifecycle, uploads, incidents, notifications | `backend` → `pytest` (fake Supabase) — 273 passed, 4 skipped (the real-routes module, which runs only after Member 2's `app.fleet` is merged, and 3 swap variants that need her additive fields). Covers: the 41 original tests, dispatch client, flow, cancellation, and the final corrections (pre-check, authoritative 409, eligibility reasons, reassignment including a truck swapped by the fleet, stale callbacks), run for both the pushed and the additive status shape. With her code merged 46 real-route tests run as well |
| Migration, sign-up trigger, Row Level Security, grants | `supabase/tests` → `npm test` (PGlite, stand-in for Supabase's auth/storage schemas) — 50 tests (22 for 001, 28 for migration 005 incl. the reassignment write) |
| Every page renders; roles are blocked from other roles' pages | `frontend` → `npm test` — 61 tests (31 new: dispatch errors, single-flight, expired/no-truck/refused/reassigned states, cancellation banners, fleet checks); `npm run lint` clean; production build OK (with placeholder `VITE_SUPABASE_*`, otherwise Vite compiles an empty app) |
| Scratch merge with `feature/truck-dispatch` @ `8f4dc7d` | throwaway worktree: backend 599, database 258, frontend 125 pass (three-way trial incl. Vaishnavi's dashboard: see INTEGRATION_GUIDE), lint and build clean (three stub signatures in her tests and the `package.json` merge conflict patched in the scratch copy only) |
| Re-trial: ours + `feature/truck-dispatch` @ `c413107` + Vaishnavi `7d78353` (throwaway worktree) | backend 666 passed (3 skipped), database 296, frontend 158, lint and build clean; migrations 001-006 apply in five different orders on PGlite. **All local; no hosted test run** |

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

### Registration test on the real shared project (2026-12-19, *Confirm email* off)
Luzain switched *Confirm email* off for the classroom demo (`/auth/v1/settings` →
`mailer_autoconfirm: true`). Real sign-up through the form at `/register` in Chrome, local frontend and
backend against project `urhrlenxavrdiwkkrecv`:

| Check | Result |
|---|---|
| Register a new citizen (fictional name, deliverable-domain address) | Accepted; app went straight to the citizen dashboard, no "check your email" step |
| Account in Supabase Auth | Created, `email_confirmed_at` set at creation, provider `email` |
| Profile row | Created by the trigger: `role = citizen`, `is_incident_officer = false` |
| Dashboard | `GET /users/me`, `/complaints/my`, `/complaints/my/stats`, `/notifications` all 200; no console errors |
| Logout, then dashboard URL | Session cleared, redirected to `/login` |
| Log in again | Dashboard opens; same 200 responses |
| Citizen opens `/admin/complaints` | "You do not have permission to open this page" |
| Hostile sign-up (`role: admin`, `is_incident_officer: true` in metadata) | Profile still `citizen` / `false` |
| Browser-key `PATCH`/`POST` on `profiles` | 403 (no grant) |
| `PATCH /users/me` with `role` or `is_incident_officer` | 422 |
| `GET /admin/complaints`, `GET /admin/incidents` as that user | 403 |
| Auth `updateUser({data:{role:'admin'}})` | Accepted by Auth, but the profile role stays `citizen` (roles come from `profiles`, never from metadata) |

The three throwaway accounts used for this were deleted afterwards (profiles cascade); the five
`m3test.*` accounts were left untouched. Same day, with a throwaway user: Row Level Security returns
only the user's own profile and notifications, the seven staff tables return 403 to the browser key,
browser inserts are denied, and a Realtime `INSERT` on `notifications` reached the subscribed browser client.

### Not tested / known limits
- [ ] **Real two-service run** (our backend + Member 2's fleet API + shared Supabase with migrations 002-005):
  not done. M3-R1/R3 are verified against a stateful mock of her documented contract and, in a scratch merge,
  against her real routers in-process (39 tests pass there; her whole suite plus ours: 475 passed once three
  stub signatures are updated, see INTEGRATION_GUIDE). Her SQL for approve/cancel is covered only by her own tests.
- [ ] Migration 005 is **not applied** to the shared Supabase (needs team agreement); `backend/scripts/e2e_real_supabase.py`
  dispatch steps that write the new columns will fail until it is.
- [ ] Cancelling an `IN_PROGRESS` collection: refused (open item C6). Member 2's guard (409 `REQUEST_IN_PROGRESS` in a transaction; fleet admins may still cancel) and
  the additive fields are **pushed** (`c413107`) and exercised in-process against her real routers with scripted SQL; the guard itself needs migration 006 on the shared
  project, **not applied yet**, so its live behaviour (incl. the cancel-vs-en-route race) is unverified. Until 006 is applied every source-key cancel fails closed with 503 (uncertain, retryable).
- [ ] A truck withdrawn **after** the collection started (`IN_PROGRESS`) is reported to the officer, never reverted (no agreed transition).
- [ ] A withdrawn truck is noticed when an officer opens the complaint or presses *Check fleet status* (nothing is pushed to us, and a
  citizen page never calls the fleet). Until then the citizen still sees the old truck. Her callback has no assignment id, so an
  old report already in flight when a new truck is approved cannot be told apart from a new one.
- [ ] `ASSIGNED → VERIFIED` for a withdrawn truck is **our** reading of her contract ("request returns to OPEN, new approval required"),
  not a status she defined: her handoff @ `c413107` still does not confirm it (she says the reconcile branch is "Member 3 work"): awaiting her confirmation.
- [ ] The 900 s recommendation lifetime is our own policy, not Member 2's.
- [ ] The *Confirm email ON* sign-up path with a real inbox (the app shows "check your email"). Turn it
  back on and re-test before any use beyond the classroom demo.
- [ ] Reading the project's migration history, policy catalog and Realtime publication directly. The
  Supabase connector had no permission on this project on 2026-12-19 and no database connection string
  was available, so the checks above are behavioural. Use the SQL editor to confirm
  `select * from supabase_migrations.schema_migrations;` (it may be empty: the migration was pasted into
  the SQL editor) and `select pg_get_functiondef('public.handle_new_user'::regproc), has_function_privilege('authenticated','public.handle_new_user()','execute');`
  (expect `false`).
- [ ] GPS ("Use my current location") — needs a real device / permission prompt
- [ ] Phone browsers (only a 390 px viewport was checked)
- [ ] Supabase "Leaked password protection" is off (Pro plan only)

### Three-way integration status (2026-12-20, re-trial after `c413107`)
- Luzain's Phase 5/6A (transactional guard `fleet_cancel_request_guarded`, additive fields, retry scheduler, migration 006, driver portal, GPS simulator) **is on `origin/feature/truck-dispatch`** (`c413107`); her handoff now answers all eight questions. Migrations 005/006 are **not applied** to the shared project (hers to apply; we did not touch it).
- This round fixed two Member 3 bugs (officer wording for `REQUEST_IN_PROGRESS`; a truck swapped by the fleet between two checks) and mirrored her seven RPC renames on this branch. Combined local results: backend 666, database 296, frontend 158, lint and build clean. Hosted tests: none run.
- First trial (kept for the record):
- Luzain's Phase 6A (transactional guard, additive fields, scheduler, migration 006) was **not on `origin/feature/truck-dispatch`** then (`8f4dc7d`).
- Vaishnavi's `feature/municipal-dashboard` (`7d78353`) is a frontend-only dashboard on sample data: no bin API, no login, no calls to our API.
- Merged trial: no duplicate routes, migrations 001-005 apply in order, all local suites pass once her dashboard is lazy-loaded. No hosted test could be run (no connector permission, migrations unconfirmed).
- Out-of-order `IN_PROGRESS` after `COLLECTED` is now acknowledged instead of retried.

### Needs teammates
- [ ] Member 2: dispatch API per [API.md](API.md), then set `DISPATCH_API_URL`
- [ ] Member 1: bin API, then set `BIN_API_URL`; add our review pages to their dashboard
- [ ] Merge to `main` through a pull request

### Later
- [ ] Deploy to Render and Vercel
- [ ] Reverse geocoding (fill the address from the map pin)
- [ ] Database transactions for status change + history (currently separate calls)
