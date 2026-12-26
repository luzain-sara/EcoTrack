# Member 1 (smart bins and municipal dashboard): requirements traceability and verification status

Written 2026-12-23 for `feature/member1-backend`. Owner of the module: Vaishnavi (Member 1). The backend, the dashboard corrections and the firmware on this branch were written by Member 3 (Rachana) at her request; her own branch `feature/municipal-dashboard` is untouched.

## How to read the status columns

Four different things are often called "tested". They are kept apart here and a cell is filled in only when the thing was actually done.

| Column | Meaning | Evidence it needs |
|---|---|---|
| **Implemented** | the code exists on this branch | file path |
| **Locally verified** | an automated test or a documented manual run on this machine passes, against fakes, an in-memory database, PGlite or a headless browser | test file or run described |
| **Hosted verified** | run against a real deployed service (shared Supabase project, deployed API, Luzain's fleet service) | **none exists for anything in this module**: no hosted migration was applied and no hosted service was called |
| **Physically verified** | observed on real hardware | **none exists**: no ESP32, sensor or load cell was available or used |

Legend: **Y** = done, **-** = not done, **n/a** = does not apply. Nothing in the hosted or physical columns may be changed to Y without a dated record of the run.

## 1. Requirements and where each is met

| # | Requirement | Implemented | Locally verified | Hosted | Physical | Evidence (tests are under `backend/tests/` unless stated) |
|---|---|---|---|---|---|---|
| R1 | A bin's device sends weight and fill readings with its own key; bad input is refused | Y `smartbins/validation.py`, `devices.py`, `routers.py` | Y | - | - | `test_smartbins_telemetry.py`, `test_smartbins_contract_safety.py` |
| R2 | Weight and ultrasonic fail independently: one signal alone is accepted, none is refused | Y `validation.py`, `ingest.py` | Y | - | - | `test_smartbins_telemetry.py`, `test_smartbins_firmware_emitted.py` (real firmware output) |
| R3 | Duplicates, retries, old and future device timestamps are handled | Y `ingest.py`, `validation.py` | Y. A reading **without** a device time is now recognised on retry by the firmware's `reading_id`, but only when `BIN_READING_ID_STORAGE` is on, which needs the column in the proposal `docs/proposals/smart_bin_reading_identity.proposal.sql` (not applied anywhere; off by default). Without the flag, or from the single-bin sketch, a clockless retry is still stored twice | - | - | `test_smartbins_telemetry.py`, `test_smartbins_reading_identity.py`, real PostgreSQL run (below) |
| R4 | Keys can be rotated and revoked; a revoked key stops working at once; a key writes only its own bin | Y `devices.py` | Y | - | - | `test_smartbins_telemetry.py` (rotation end to end, cross-bin 403) |
| R5 | Abuse limits: body size, per-key rate, also across workers | Y `devices.py` | Y (the cross-worker limit counts stored readings and overshot by 0 to 3 readings per 12 simultaneous requests on real PostgreSQL, measured and left as it is) | - | - | `test_smartbins_telemetry.py` |
| R6 | A silent bin is marked offline and an alert is raised even when nobody looks | Y `monitor.py`, `offline_watch.py` | Y | - | - | `test_smartbins_alerts.py`, `test_smartbins_offline_watch.py` |
| R7 | Alerts open on transitions, close automatically, can be resolved by an official, and the resolution survives refresh and polling | Y `alerts.py`, `monitor.py` | Y (also in a real browser against the real API over a fake database, 19 of 19 checks) | - | - | `test_smartbins_alerts.py`, `frontend/tests/municipal/render.test.mjs` |
| R8 | History and analytics over a chosen window, including windows larger than the row cap | Y `monitor.py` | Y | - | - | `test_smartbins_history_scale.py`, `test_smartbins_api.py` |
| R9 | Retention of old readings | Y opt-in, off by default | Y | - | n/a | `test_smartbins_retention.py` |
| R10 | A bin at its collection threshold creates a collection cycle and, when enabled, a request to the fleet service | Y `collection*.py`, `cycles.py`, `dispatcher.py`, `fleet_client.py` | Y against a fake of the fleet service and against Luzain's real routes driven in process | - (integration URL is empty; needs a hosted run, see section 4) | n/a | `test_smartbins_collection_*.py`, `test_smartbins_dispatch.py`, `test_smartbins_real_fleet_routes.py`, `supabase/tests/smart_bin_dispatch.test.mjs` |
| R11 | The finalized fleet refusals are handled by reason: an open follow-up holds the request, structural and competing cases are parked for an official, recovery reads the whole history, re-arm checks follow-up counts | Y `dispatcher.py`, `cycles.py`, `fleet_client.py` | Y, against her real routes (`58db937`) in a scratch combination and against a fake that mirrors them | - | n/a | `test_smartbins_follow_up_reasons.py`, `test_smartbins_recovery_and_paging.py`, `test_smartbins_blockers_real_routes.py` (runs only where her code is present) |
| R12 | Only officials can read or change bins, alerts, devices and collections; devices can only post readings | Y `routers.py`, `collection_routes.py` | Y (routes read from the application's own OpenAPI schema, so a new unguarded route fails) | - | n/a | `test_smartbins_api.py` (generated check) |
| R13 | A separate bin lookup service for Member 3 | Y `service_app.py` | Y (Member 3's real adapter runs against it in process) | - | n/a | `test_smartbins_api.py` |
| R14 | Dashboard: nine sections (Overview, Smart Bins, City Map, Collection Alerts, Truck Overview, Citizen Complaints, Collection History, Analytics, Settings) with Vaishnavi's design | Y `frontend/src/pages/municipal/MunicipalDashboard.jsx` | Y (79 render tests; headless browser at 390, 820 and 1280 px: every section loads, no horizontal overflow, no console error) | - | n/a | `frontend/tests/municipal/render.test.mjs` |
| R15 | Live data and demonstration data are never mixed, and each section says which it shows | Y (labels LIVE, DEMO DATA, UNAVAILABLE) | Y | - | n/a | `frontend/tests/municipal/render.test.mjs` |
| R16 | Honest loading, empty and error states; stale data is marked as stale | Y | Y (a stopped backend gives "last known readings may be out of date" and keeps the rows) | - | n/a | same |
| R17 | Search and filters; offline and "never reported" bins are distinguishable; weight and fill shown per bin | Y | Y | - | - | same |
| R18 | Accessibility basics: landmarks, named tables and controls, `aria-current`, keyboard-reachable menu | Y | Y for what a render test and a headless browser can see; **no screen reader or keyboard session was run** | - | n/a | same |
| R19 | One ESP32 reads two bins (two ultrasonic sensors, two load cells) with independent calibration, queues and retry | Y `hardware/esp32_dual_bin/` | Y compiled (four variants, no warnings) and host-tested; real payloads accepted by the backend | - | **-** | `hardware/tests/test_dual_core.cpp`, `test_smartbins_dual_firmware.py`, `test_smartbins_firmware_emitted.py` |
| R20 | One bin's sensor failing does not stop the other bin or the other sensor | Y | Y in the host test (scripted outage, key revocation, silent sensors) | - | **-** | `hardware/tests/test_dual_core.cpp` |
| R21 | Telemetry is off by default and the default binary holds no key, URL or Wi-Fi code | Y `config.h` | Y (`nm` and `strings` on the default binary) | - | n/a | run recorded in `HARDWARE_SETUP.md` 12.1 |
| R22 | The database objects (migrations 008, 009, 011) behave as the backend expects | Y `supabase/migrations/` | Y in PGlite (513 of 513 SQL tests); PGlite is a single connection, so concurrency was run separately on a throwaway local PostgreSQL 17 (`supabase/tests/realpg`, not the shared project) | **-** (not applied to any project) | n/a | `supabase/tests/` |

## 2. What was found and fixed in this verification pass (2026-12-23)

| Finding | Effect | Fix | Proof |
|---|---|---|---|
| Firmware telemetry queue stalled after 24.8 days of uptime | After `millis()` passed 2^31 the queue waited until it wrapped at 49.7 days: no readings sent for 25 days | `PayloadQueue::deferred` flag, wrap-safe comparison only for a real retry deadline | host program reproduced it (printed 0, expected 1); the old formula fails the new tests |
| Analytics kept the oldest 20000 rows | 7 days at 30 s is about 20160 readings, so the newest data was silently dropped | count first, sample 24 equal time slices when over the cap, report the true count and `sampled` | `test_smartbins_history_scale.py` |
| A manually resolved OFFLINE alert was reopened by the next poll | the official's resolution did not stick while the bin stayed silent | episode rule: one silence is one alert | `test_smartbins_alerts.py` |
| Offline alerts depended on someone polling | no alert with nobody looking | independent background watcher (`BIN_OFFLINE_SWEEP_SECONDS`) | `test_smartbins_offline_watch.py` |
| Rate limit was per worker | several workers multiplied the limit | count stored readings per bin | `test_smartbins_telemetry.py` |
| Alerts page showed "No open alerts" when the request had failed | false reassurance | error note, last known alerts kept | `render.test.mjs` |
| Settings "System status: Operational" was a fixed string | it said Operational while every section read UNAVAILABLE | the card reports Operational, Degraded, Demonstration or Checking from the real service state | `render.test.mjs` |
| "Retry now" shown with the integration switched off | a button that could only fail | hidden when the integration is disabled | `render.test.mjs` |
| Route-guard test listed 12 routes, the module has 15 | collection routes retry, cancel, rearm and collections/run were not covered | test generated from the OpenAPI schema | removing the guard from `/collections/run` fails it |

## 3. Known limits (not fixed, stated rather than hidden)

* **Readings without a usable device time** (clock not set, or unparseable, or too far from the server clock): the `(bin, measured_at)` rule cannot see their retry. **Addressed in code** by a per-reading `reading_id` from the two-bin firmware (unchanged across retries, independent per bin, new random part on every boot) and `BIN_READING_ID_STORAGE` (default off). It becomes effective only after the additive column of the **proposal** is applied by someone who owns the hosted project, in the right order, then the flag is switched on. The single-bin sketch and old firmware send no id.
* **Two simultaneous readings from one bin** overwrote `last_reading_at` and the latest values (found by the real-PostgreSQL run, which a single-connection database could not show). **Fixed**: the update is conditional on the `last_reading_at` it was decided from, and the loser decides again; removing the condition makes the test fail.
* **What the real-PostgreSQL run does not cover**: PostgREST (replaced by a psycopg adapter), several operating-system processes (threads), Supabase Auth, a hosted project. It is opt-in and never touches Supabase.
* **Device rate limit** under 12 simultaneous requests can store 0 to 3 more than the limit (measured, three runs). Left: an abuse limit.
* **Analytics still loads raw rows** (up to 20000 per bin, sampled above that). A SQL aggregate or a daily roll-up table would remove the cap.
* **Firmware**: `telemetry::tick` can block for about 10 s on a failed HTTP attempt, delaying both bins' measurements (not their delivery independence). Not measured on hardware.
* **Dashboard**: analytics are not auto-refreshed; the notification popover does not close on an outside click; the Overview fill bars did not render in headless screenshots (probably chart animation; not confirmed either way).
* **Migration proposals, deliberately without a number** (010 is Luzain's): (a) SQL aggregation or daily roll-up table for analytics and retention; (b) the reading-identity column, written as `docs/proposals/smart_bin_reading_identity.proposal.sql` (no number, not in `supabase/migrations`, not applied). (a) has not been written.

## 4. Genuine dependencies on Luzain

1. **Migrations**: her 010 is finalized but, like 005 to 009 and 011, not reported applied to any hosted project. Order: 001-004, 006, 007, 005, 008, 009, 010, 011. Before 011, run its read-only preflight (count of `OFFICIAL` cycles); the file is safe on existing rows either way.
2. **A hosted two-service run**: everything with the fleet service was run in process, against a fake, or directly in SQL. `BIN_FLEET_URL` stays empty until that run is agreed.
3. **The combined merge** of the three branches has only been done in a local scratch tree.

The two earlier hosted blockers (a repeated POST re-opening a cancelled request, and an untracked request after an expired lease) are closed by her migration 010 and by the recovery above.

## 5. Checks run for this document (2026-12-25, all local)

| Check | Result |
|---|---|
| Backend `pytest` (ZIG compiler set, so the firmware emitter tests run) | 1753 passed, 17 skipped: 8 opt-in real-PostgreSQL tests, 1 that needs Member 2's finalized code, 8 old-shape variants (the same tests run and pass with the current fields) |
| SQL tests (PGlite) | 560 passed, 1 skipped (needs her 010; it passes in the combined tree) |
| Frontend `npm test` | 272 of 272 |
| `npm run lint` / `npm run build` | exit 0 / built (a 500 kB chunk-size notice only) |
| Real PostgreSQL 17, local and throwaway (`node run.mjs`) | 8 of 8 |
| Browser harness (`npm run test:browser -- member1`), Supabase and database stubbed | 19 of 19 |
| Firmware | unchanged since 2026-12-23; compile results in `HARDWARE_SETUP.md` 12.1 |

**Combined scratch tree**: see `MEMBER3_TRACEABILITY.md` on `rach-m3` for the current result. SQL, frontend and real-PostgreSQL results above are from 2026-12-24; no SQL or frontend file changed since.

**Callback completion (2026-12-25).** This branch carries Member 3's corrected receiver: a collection report resolves a complaint only when the fleet's own record confirms it. The fleet copy bundled here predates migration 010 and reports no follow-up counts, so **on this branch alone no citizen complaint is completed by a callback** (it stays open, 409). Completion needs Member 2's `58db937`.
