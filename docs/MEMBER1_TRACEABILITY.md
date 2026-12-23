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
| R3 | Duplicates, retries, old and future device timestamps are handled | Y `ingest.py`, `validation.py` | Y (known gap: a retry of a reading **without** a device time is stored twice, see section 3) | - | - | `test_smartbins_telemetry.py` |
| R4 | Keys can be rotated and revoked; a revoked key stops working at once; a key writes only its own bin | Y `devices.py` | Y | - | - | `test_smartbins_telemetry.py` (rotation end to end, cross-bin 403) |
| R5 | Abuse limits: body size, per-key rate, also across workers | Y `devices.py` | Y (the cross-worker limit counts stored readings and can overshoot under true concurrency) | - | - | `test_smartbins_telemetry.py` |
| R6 | A silent bin is marked offline and an alert is raised even when nobody looks | Y `monitor.py`, `offline_watch.py` | Y | - | - | `test_smartbins_alerts.py`, `test_smartbins_offline_watch.py` |
| R7 | Alerts open on transitions, close automatically, can be resolved by an official, and the resolution survives refresh and polling | Y `alerts.py`, `monitor.py` | Y (also in a real browser against the real API over a fake database, 19 of 19 checks) | - | - | `test_smartbins_alerts.py`, `frontend/tests/municipal/render.test.mjs` |
| R8 | History and analytics over a chosen window, including windows larger than the row cap | Y `monitor.py` | Y | - | - | `test_smartbins_history_scale.py`, `test_smartbins_api.py` |
| R9 | Retention of old readings | Y opt-in, off by default | Y | - | n/a | `test_smartbins_retention.py` |
| R10 | A bin at its collection threshold creates a collection cycle and, when enabled, a request to the fleet service | Y `collection*.py`, `cycles.py`, `dispatcher.py`, `fleet_client.py` | Y against a fake of the fleet service and against Luzain's real routes driven in process | - (integration URL is empty; **blocked on Luzain**, see section 4) | n/a | `test_smartbins_collection_*.py`, `test_smartbins_dispatch.py`, `test_smartbins_real_fleet_routes.py`, `supabase/tests/smart_bin_dispatch.test.mjs` |
| R11 | A held request (FOLLOW_UP_OPEN) is never failed and never loses its identity | Y `dispatcher.py` | Y, **provisional**: it follows Luzain's unfinished migration 010 | - | n/a | `test_smartbins_follow_up.py`, `supabase/tests/smart_bin_follow_up.test.mjs` |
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
| R22 | The database objects (migrations 008, 009, 011) behave as the backend expects | Y `supabase/migrations/` | Y in PGlite (513 of 513 SQL tests); **PGlite is a single connection, so real concurrency is untested** | **-** (not applied to any project) | n/a | `supabase/tests/` |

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

* **Readings without a usable device time** (clock not set, or unparseable, or too far from the server clock, in which case the time is ignored and the receive time used): the duplicate rule needs `measured_at`, so a retry after a lost answer is stored twice. Averages are barely affected. Fix needs a new dedupe key.
* **Two truly simultaneous readings from one bin** could let the older overwrite `last_reading_at`. A device posts sequentially, so the window is tiny, but there is no real-PostgreSQL concurrency test.
* **Analytics still loads raw rows** (up to 20000 per bin, sampled above that). A SQL aggregate or a daily roll-up table would remove the cap.
* **Firmware**: `telemetry::tick` can block for about 10 s on a failed HTTP attempt, delaying both bins' measurements (not their delivery independence). Not measured on hardware.
* **Dashboard**: analytics are not auto-refreshed; the notification popover does not close on an outside click; the Overview fill bars did not render in headless screenshots (probably chart animation; not confirmed either way).
* **Migration proposals, deliberately without a number** (010 is Luzain's): (a) SQL aggregation or daily roll-up table for analytics and retention; (b) a dedupe key for readings without a device time. Neither is needed for current behaviour and neither has been written.

## 4. Genuine dependencies on Luzain

1. **Migration 010 and the FOLLOW_UP_OPEN contract.** The hold behaviour here follows her draft and is provisional. Nothing in this branch assumes or writes migration 010.
2. **Repeated POST of a cancelled request** and **expired-lease orphans** are recorded as hosted integration blockers (`docs/SMART_BIN_BACKEND.md` section 11.13/11.14). They cannot be settled on this side.
3. **Her fleet routes in a hosted run**: everything with the fleet service here was run in process or against a fake; `BIN_FLEET_URL` stays empty until a hosted run is agreed.
4. **Migration order**: 008, 009 and 011 must be applied with her 005 to 007 in the agreed order, by her, before any hosted use.

## 5. Checks run for this document (2026-12-23, all local)

| Check | Result |
|---|---|
| Backend `pytest` (all of `backend/tests`, with a C++ compiler available) | 1426 passed, 8 skipped. All 8 skips are Member 3 integration tests that wait for Member 2's additive fields (`truck_id`, assignment status) in her pushed shape: a dependency on Luzain, not on this module |
| SQL tests (PGlite) | 513 of 513 passed |
| Frontend `npm test` | 268 of 268 passed |
| `npm run lint` / `npm run build` | exit 0 / built (a 500 kB chunk-size notice only) |
| Firmware compile, `arduino-cli` 1.6.1, `esp32:esp32` 4.0.0, HX711 0.7.0, `--warnings all` | default, dual with telemetry dry run, and two live-send variants: exit 0, no warnings (sizes in `HARDWARE_SETUP.md` 12.1) |
| Host C++ tests, C++11 and C++17, `-Wall -Wextra -Wpedantic` | pass, no warnings |
