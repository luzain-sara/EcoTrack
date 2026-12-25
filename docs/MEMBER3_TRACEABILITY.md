# Member 3 (citizen portal, complaints, incidents, security): requirements traceability and verification status

Written 2026-12-23 for branch `rach-m3`. Owner: Rachana (Member 3). The design and the older test record are in [MEMBER3_PLAN.md](MEMBER3_PLAN.md); this file adds what was re-checked on 2026-12-23 and keeps the four kinds of "verified" apart.

## Status columns

| Column | Meaning |
|---|---|
| **Implemented** | the code exists on this branch |
| **Locally verified** | an automated test passes, or a documented run in a real browser, against a fake database or an in-memory stand-in (no Supabase involved) |
| **Hosted verified** | run against the real shared Supabase project. **All such runs date from 2026-12-19 (162 checks) and were not repeated today**; nothing added on 2026-12-23 has been run hosted |
| **Physically verified** | observed on a real phone or device. Only a 390 px **emulated** viewport was used; a real phone browser and the GPS prompt were not |

**Y** = done, **-** = not done, **n/a** = does not apply.

## 1. Requirements and evidence

| # | Requirement | Implemented | Locally verified | Hosted (2026-12-19) | Real device | Evidence |
|---|---|---|---|---|---|---|
| R1 | Register and log in; every sign-up is a citizen; the role comes from the database, never from the browser | Y `auth.py`, trigger in migration 001 | Y | Y (sign-up with *Confirm email* off) | - | `test_api.py`, `supabase/tests/migration.test.mjs`. The *Confirm email ON* path with a real inbox was never run |
| R2 | A citizen cannot change their own role or officer flag | Y | Y | Y | n/a | `test_api.py::test_user_cannot_change_own_role` |
| R3 | View and edit own profile | Y | Y | Y | - | `test_api.py`, browser run 2026-12-23 (profile page loads at 390 px) |
| R4 | Submit a complaint with category, location, description and an optional photo | Y | Y (also in a real browser with a real PNG upload) | Y | - (GPS button needs a device) | `test_api.py`, `e2e` browser run |
| R5 | Photo security: only JPEG, PNG, WEBP by content (not by name or declared type), at most 5 MB, random storage name, private bucket, short-lived signed links | Y `storage.py` | Y (a text file renamed `.png` is refused with 422 in the browser and by the test) | Y | n/a | `test_api.py::test_reject_fake_image`, `test_reject_oversized_image` |
| R6 | Track a complaint: status, history, photos; a citizen sees only their own, and never internal notes | Y | Y (another citizen gets "not found" in the browser) | Y | - | `test_api.py::test_citizen_cannot_see_others_complaint`, `test_internal_notes_hidden_from_citizen` |
| R7 | Report an illegal-dumping or serious incident; separate from complaints; visible to the reporter and incident officers only | Y `incidents.py` | Y (browser: report, other citizen refused, ordinary admin refused, officer sees it) | Y | - | `test_api.py::test_incident_*` |
| R8 | Official reviews: start review, verify, reject (reason required), mark duplicate (must name a real complaint, not itself) | Y `admin_complaints.py` | Y (browser: start review then verify, citizen sees the new status; Reject stays disabled without a reason) | Y | n/a | `test_api.py::test_full_lifecycle`, `test_reject_needs_reason_and_notifies`, `test_mark_duplicate` |
| R9 | Impossible status jumps are refused, and two officials clicking at once cannot both win | Y `constants.py`, conditional update | Y | Y for the refused jumps; **the simultaneous-click race was shown locally only** (no concurrent hosted run is recorded) | n/a | `test_api.py::test_illegal_status_jumps` |
| R10 | Officer incident handling: review, private notes, status changes, simulated police referral (clearly labelled simulated), summary export, audit trail | Y | Y (browser: note kept private from the reporter) | Y | n/a | `test_api.py::test_incident_referral_flow` |
| R11 | Notifications for every stage, mark read, live badge | Y | Y (the page and the unread count; the **live** Realtime push was not exercised in the 2026-12-23 browser run because Supabase was stubbed) | Y (~1 s) | - | `test_api.py::test_mark_notifications_read` |
| R12 | Role-based access control on every route | Y | Y: generated matrix over **every** route (88 cases) plus hand-written tests | Y | n/a | `backend/tests/test_authorization_matrix.py` |
| R13 | A login the server no longer accepts returns the user to the login page with an explanation | Y `lib/session.js`, `lib/api.js` (2026-12-23) | Y: 19 unit tests, and a real-browser run (a rejected token lands on `/login` with "Your session has ended", sign-out is local and happens once) | **-** (the stand-in session stood for Supabase; whether a "sign out everywhere" in the real project makes the server answer 401 immediately was not tested) | n/a | `frontend/tests/session.test.mjs` |
| R14 | Logout | Y | Y | Y | - | browser run 2026-12-19 |
| R15 | Error recovery: network error, server error and refusals are shown in words, with a retry where it makes sense | Y | Y (the "Cannot reach the server" message and **Try again** appear when the backend is down or CORS blocks it; observed in the 2026-12-23 run) | Y | - | `frontend/tests/render.test.mjs` |
| R16 | Mobile layout: no horizontal scroll, navigation reachable | Y | Y: citizen, admin and officer pages at 390 px, no overflow, no console error (2026-12-23); 320, 360, 390 px (2026-12-19) | Y | **-** (emulated only) | browser runs |
| R17 | Abuse limits: complaints 10/hour and incidents 5/hour per user | Y | Y | Y (incidents) | n/a | `test_api.py::test_submission_rate_limit` |
| R18 | Dispatch to Member 2's fleet service, with cancellation and reconciliation. A collection callback resolves a complaint only when the fleet's own record confirms it: this complaint's request, `COLLECTED`, a completed assignment with its truck, no open or cancelled follow-ups | Y | Y against a stateful fake of her contract and her real routes in process (`58db937`) | **-** (her migrations are not applied to the shared project; needs a hosted run) | n/a | `test_completion_verification.py`, `test_partial_collection.py`, `test_collection_reconcile.py`, `test_dispatch_*.py`, `test_integration_member2_real_routes.py` |
| R19 | Bin lookup for a complaint about a bin (Member 1's bin service) | Y adapter `services/bins.py` | Y (Member 1's real service run in process) | - (`BIN_API_URL` empty) | n/a | `test_smartbins_api.py` on the Member 1 branch |
| R20 | The browser never holds a privileged key, and reads nothing but its own profile and notifications | Y | Y (RLS tests in PGlite) | Y | n/a | `supabase/tests/migration.test.mjs` |

## 2. Review findings on 2026-12-23

| Area | Finding | Action |
|---|---|---|
| Session handling | A 401 from the API with a live browser session left the user on a page showing an error for every request (signed out on another device, account removed) | **Fixed** (R13) |
| Route guards | the hand-written list named a few routes; later routes would not have been covered | **Added** the generated matrix (R12); checked by removing `require_admin` from `/dispatch/refresh` |
| Cross-user exposure | complaint, incident, notification and image access all filter on the caller or answer 404 (not 403, so ids cannot be probed); response models contain no truck internals, dispatch data, priority or reporter details for citizens | no defect found |
| Upload | magic-byte check, 5 MB cap read in bounded form, server-generated names, private buckets | no defect found |
| Privilege escalation | role read from `profiles` on every request; profile update schema refuses `role`, `is_incident_officer` and `id` | no defect found |
| Integration endpoint | constant-time key comparison, 503 when unset, separate from user tokens | no defect found |
| Rate limits | count then insert: two simultaneous submissions could both pass the check at the limit | **Fixed** (2026-12-23, `app/services/rate_limit.py`): after the insert the rows are counted again with the new row included; if the count is above the limit the new row (and its photo) is withdrawn and the request answers 429 before any history or notification is written. No migration. Tested deterministically (12 tests, 5 fail if the recount is removed) and with simultaneous requests on a throwaway local PostgreSQL: a control run without the recount stored up to 5 against a limit of 3, with it never more than 3. **Trade-off**: under simultaneous requests at the limit, a request can be refused although fewer than the limit remain (about 1 round in 5 in the test) and a tracking number can be skipped; a failure of the recount or the withdrawal keeps the stored submission. Not covered: PostgREST, several processes, hosted Supabase |
| Performance | every authenticated request makes one Supabase Auth round trip plus one profile query; the notification badge polls every 30 s as a fallback to Realtime; list endpoints are capped (200 complaints, 100 incidents) | **Not changed**: caching tokens would delay revocation; the cost is the documented "2 to 4 seconds on the free plan" |
| Stats | `/complaints/my/stats` counts all of a citizen's complaints while `/complaints/my` returns the newest 200 | cosmetic, only above 200 complaints |

## 3. Genuine dependencies and limits

* **Luzain**: her contract is finalized (migration 010, `58db937`), but migrations 005, 006, 007 and 010 are not reported applied to the shared project, so the real dispatch path is unverified end to end. Tests that need her routes are skipped on this branch alone and run when the branches are combined.
* **Supabase**: the *Confirm email ON* path, "sign out everywhere" behaviour, leaked-password protection (Pro plan) and reading the live policy catalog were not tested.
* **Devices**: GPS and a real phone browser were not tested.
* **Concurrency evidence**: the complaint and incident limit race was run on a local PostgreSQL through a psycopg adapter in threads. PostgREST, multiple processes, Supabase Auth and Storage (stubbed) and the hosted project were not involved.

## 4. Checks run on `rach-m3` on 2026-12-25 (all local)

| Check | Result |
|---|---|
| Backend `pytest` | 654 passed, 14 skipped: 5 opt-in real-PostgreSQL tests, 1 module that needs Member 2's code, 8 old-shape variants (the same tests run and pass with the current fields) |
| SQL tests (PGlite) | 50 of 50 |
| Frontend `npm test` | 80 of 80 |
| `npm run lint` / `npm run build` | exit 0 / built |
| Real PostgreSQL 17, local and throwaway (`node run.mjs`) | 5 of 5 |
| Browser harness (`npm run test:browser -- member3`), Supabase and database stubbed | 37 of 37 |

**Combined scratch tree** (this branch, the Member 1 branch and `feature/truck-dispatch` `58db937`, never pushed): backend 2221 passed, 21 skipped (13 opt-in real-PostgreSQL tests, 8 old-shape variants). It needs the test-only patch kept on the Member 1 branch (`docs/proposals/combined_merge_member2_tests.patch`). SQL, frontend and real-PostgreSQL results are from 2026-12-24; no SQL or frontend file changed since.
