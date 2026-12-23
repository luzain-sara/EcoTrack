# Smart bin backend (Member 1): registry, telemetry, alerts, analytics

Implemented by Member 3 (Rachana) on the branch `feature/member1-backend`, at Vaishnavi's request, because she had reached her
tool usage limit. It is a **proposal for Vaishnavi to review**: where her branch had no backend, the design below is Member 3's
reading of the agreed hardware contract ([HARDWARE_INTEGRATION.md](HARDWARE_INTEGRATION.md)). Her branch
`feature/municipal-dashboard` was not modified. Nothing here has been applied to the shared Supabase project, deployed, or run
against hardware.

**Update 2026-12-20: automatic collection requests (migration 009), dashboard panel and the dual-bin firmware were added** after Luzain approved the
SMART_BIN dispatch architecture ([section 11](#11-automatic-collection-requests-smart_bin-dispatch-migration-009), [SMART_BIN_DISPATCH_PROPOSAL.md](SMART_BIN_DISPATCH_PROPOSAL.md),
[DUAL_BIN_FIRMWARE_DESIGN.md](DUAL_BIN_FIRMWARE_DESIGN.md)). **This version needs migrations 008 AND 009 applied together** (ingestion now writes the per-signal
timestamps added by 009). Both are LOCAL-tested only: nothing was applied to the shared Supabase project, no hosted service was called and no hardware was used.

**Update 2026-12-21: FOLLOW_UP_OPEN handling and an official's measured quantity (migration 011, local only, not applied).** The sender now recognises the fleet's structured `FOLLOW_UP_OPEN` conflict (HTTP 409) as a temporary hold, never a failure, and an authorised official may enter a quantity they measured while a bin has no valid weight
([section 11.13](#1113-follow_up_open-a-new-cycle-blocked-by-an-earlier-collections-open-follow-up-provisional-luzains-migration-010-is-not-final) and [11.3](#113-quantity-estimated_quantity_kg)). The fleet side of FOLLOW_UP_OPEN is **Luzain's unfinished migration 010 and is treated as provisional**; this branch does not implement, assume or apply it. **This version needs migration 011 after 009** (the sender writes its columns); 010 is left to Luzain.

| Part | Where |
|---|---|
| Migration (additive, nothing else is touched) | `supabase/migrations/008_member1_smart_bins.sql`, tests `supabase/tests/smart_bins.test.mjs` |
| Backend package | `backend/app/smartbins/` (one hook in `app/main.py`: `register_smartbins(app)`) |
| Separate bin lookup service | `backend/app/smartbins/service_app.py` |
| Dashboard data layer | `frontend/src/lib/smartBins.js`, `frontend/src/pages/municipal/MunicipalDashboard.jsx` |
| Migration 011 (additive; FOLLOW_UP_OPEN hold record, official quantity attribution) | `supabase/migrations/011_member1_smart_bin_follow_up_and_official_quantity.sql`, tests `supabase/tests/smart_bin_follow_up.test.mjs`. **Not applied anywhere; 010 is Luzain's** |
| Migration 009 (additive; collection cycles and thresholds) | `supabase/migrations/009_member1_smart_bin_dispatch.sql`, tests `supabase/tests/smart_bin_dispatch.test.mjs`. **Not applied anywhere** |
| Collection and dispatch code | `backend/app/smartbins/{collection,cycles,dispatcher,fleet_client,collection_routes}.py` (section 11) |
| Firmware (one bin) | `hardware/esp32_sensor_test/` (see section 9) |
| Firmware (two bins, one ESP32) | `hardware/esp32_dual_bin/` ([HARDWARE_SETUP.md](HARDWARE_SETUP.md) section 12; compiled, not flashed or run) |
| Tests | `backend/tests/test_smartbins_*.py`, `frontend/tests/municipal/`, `supabase/tests/smart_bins.test.mjs` |

## 1. Architecture

```
ESP32 --X-Device-Key--> POST /api/telemetry/readings  --\
                                                         +--> main API (app.main)  --> Supabase (service role, backend only)
Official (admin JWT) -> /api/smart-bins/...  ------------/            ^
Dashboard (/municipal) -> /api/smart-bins/...                         |
Member 3's complaint page -X-Integration-Key-> GET /api/bins/{bin_id} -> bin service (app.smartbins.service_app, separate process)
```

* The telemetry and admin endpoints are mounted in the main API. **`GET /api/bins/{bin_id}` is not**: Member 3's main API already
  has an admin route with that path (`routers/integrations.py`), so the lookup runs in its own small service and Member 3's
  `BIN_API_URL` points at it. The two never share a path.
* No table is readable by browsers: RLS is on with no policies, and `anon`/`authenticated` have no grants. Everything goes
  through the backend with the service role. **The firmware never holds a Supabase key**, only its own device key.

Run the lookup service: `uvicorn app.smartbins.service_app:app --port 8100` (same `.env`). Then, on Member 3's side:
`BIN_API_URL=http://<host>:8100` and `BIN_API_KEY=<secret>`; the service checks the same `BIN_API_KEY`. Both stay empty until the
team decides to enable it (empty means Member 3 keeps using its labelled mock bins).

## 2. Migration 008

Depends only on migration 001 (`set_updated_at`). Additive and idempotent (`if not exists`, guarded constraints). **Not applied
anywhere.** It is independent of 005/006/007, so the chain order does not matter (tested: 006 > 005 > 008 and four more orders,
with and without Supabase's automatic grants, and a second run changes nothing).

| Table | Purpose / key rules |
|---|---|
| `smart_bins` | Registry. `bin_id` unique (`^[A-Z0-9][A-Z0-9-]{1,38}[A-Z0-9]$`, 3-40, fits the complaint `bin_id` limit). Location, `capacity_kg` (usable waste), `rated_kg` (load cell rating, 0-1000), `tare_kg`, calibration distances `empty_distance_cm` > `full_distance_cm`, thresholds `clear < warning < critical <= 100` (default 70/75/90), `report_interval_seconds` 5-3600 (default 30), `offline_after_seconds` >= interval (default 90), `is_active`, latest state (`level_state`, `weight_alarm`, `last_*`) |
| `smart_bin_devices` | One row per issued key: `key_prefix` and a SHA-256 `key_hash` (unique). Never the key. `status` ACTIVE or REVOKED |
| `smart_bin_readings` | History. Fill 0-100, weight >= 0, distance 2-400 cm, at least one measurement. Unique `(bin_id, measured_at)` makes a retried reading harmless; index `(bin_id, received_at desc)` serves history |
| `smart_bin_alerts` | `FILL_WARNING`, `FILL_CRITICAL`, `OFFLINE`, `WEIGHT_NEAR_RATING`; OPEN or RESOLVED (AUTO or MANUAL, who and when). A partial unique index allows **one OPEN alert per bin and type** |

**Numbering (for Luzain to confirm):** 005 = Member 3 dispatch sync, 006 = Member 2 cancel guard, 007 = Member 2 Phase 6B
(`007_member2_quote_guard_and_callback_recovery.sql`, on her remote at `89995ea`; it is merged into this branch for the tests), **008 =
this migration**. 008 does not reference any of them, so the order does not matter: it is tested after 007, between 006 and 007,
before 005/006/007, straight after 001, and without 007, each with a full re-run of the chain (note Luzain's warning in 007: re-running
004 after 007 restores the old `fleet_approve_quoted`, so 007 must follow any re-run of 004). Hosted application is Luzain's call, in her
agreed order 006, 007, 005 (008 anywhere after 001; suggested last).

## 3. Device authentication

* An official creates the bin, then `POST /api/smart-bins/{bin_id}/devices`. The response contains `device_key`
  (`bdk_...`, 43 random characters) **once**. Only its hash is stored; a lost key is replaced, never recovered.
* The device sends `X-Device-Key: bdk_...`. Unknown, malformed and revoked keys all get the same `401 INVALID_DEVICE_KEY`
  (nothing tells an attacker which keys exist). A valid key for another bin is `403 BIN_MISMATCH`; a deactivated bin is
  `403 BIN_INACTIVE`.
* Rotation: issue a second key, put it on the device, then `DELETE /api/smart-bins/{bin_id}/devices/{device_id}` the old one
  (idempotent). A revoked key stops working on its next request.
* Abuse limits: body at most 2048 bytes (413), at most 60 requests a minute per key (429 with `Retry-After`; in-process, see
  section 10). Limits are `BIN_MAX_BODY_BYTES`, `BIN_DEVICE_RATE_PER_MINUTE` in `.env`. Besides that per-process limiter there is a **cross-worker limit**: a bin that already has
  `BIN_DEVICE_RATE_PER_MINUTE` readings *stored* in the last 60 s gets `429 RATE_LIMITED` with `Retry-After: 30` whatever worker the request lands on (one count query per request;
  retries and duplicates are not stored so they never count; with many truly simultaneous requests it can overshoot by the number in flight).

## 4. API contract

Errors are `{"detail": "...", "code": "...", ...}`. Admin routes need an admin JWT (`Authorization: Bearer ...`); citizens and
drivers get 403, no token gets 401.

### Device

`POST /api/telemetry/readings`, header `X-Device-Key`, JSON body (all numbers finite, no extra fields):

```json
{"bin_id": "IND-001", "weight_kg": 3.42, "fill_level_percent": 76, "distance_cm": 21.5, "timestamp": "2026-12-20T09:59:30Z"}
```

`reading_id` is an **optional** sixth field (1-40 of `A-Za-z0-9._-`, else `422 INVALID_READING_ID`) that the two-bin firmware sends and keeps identical on every retry of one reading (section 10: "Retry identity"). Clients that do not send it are unaffected.

`bin_id` is required and must equal the key's bin. At least one of `weight_kg`, `fill_level_percent`, `distance_cm`. If only
`distance_cm` is sent the server computes the fill level from the bin's calibration. `weight_kg` may not exceed the bin's own
`rated_kg` (a reading above the rating is a faulty sensor, `422 WEIGHT_ABOVE_RATING`; one at 90% of it raises a
`WEIGHT_NEAR_RATING` alert). A device clock more than 300 s from the server's is ignored and reported (`timestamp_ignored`); the
server's receive time is always kept.

| Answer | Meaning |
|---|---|
| `201 {"status":"accepted","bin_id","received_at","level_state","online":true,"alerts_opened":[...],"alerts_resolved":n}` | stored |
| `200 {"status":"duplicate",...}` | same `(bin, timestamp)` seen before, or (only with `BIN_READING_ID_STORAGE` on) the same `(bin, reading_id)`; nothing changed (safe to drop from the queue). A reading that carried an id is answered with `reading_id_dedupe: true/false`, which says whether the repeat protection is on |
| `401` / `403` / `413` / `429` | see section 3 |
| `422 VALIDATION_ERROR` + `errors[]` (`INVALID_BIN_ID`, `NOT_A_NUMBER`, `NOT_FINITE`, `NOT_AN_INTEGER`, `OUT_OF_RANGE`, `UNKNOWN_FIELD`, `NO_MEASUREMENT`, `WEIGHT_ABOVE_RATING`, `INVALID_READING_ID`) | nothing stored; a retry can never succeed |
| `400 INVALID_JSON` | not JSON |

### Admin (`/api/smart-bins`)

| Method and path | What |
|---|---|
| `GET /api/smart-bins?include_inactive=` | `{items:[bin view], total, generated_at}`; also runs the offline sweep |
| `POST /api/smart-bins` | register: `bin_id`, `label`, `latitude`, `longitude` required; `area`, `address`, `capacity_kg`, `rated_kg`, `tare_kg`, `empty_distance_cm`, `full_distance_cm`, thresholds, `report_interval_seconds`, `offline_after_seconds` optional. 201; `409 BIN_EXISTS`; `422 INVALID_CONFIGURATION` |
| `GET /api/smart-bins/{bin_id}` / `PATCH` | one view / change settings. `is_active:false` auto-resolves its open alerts |
| `GET /api/smart-bins/{bin_id}/readings?hours=&limit=&bucket_minutes=` | history (newest first, or averaged into buckets) |
| `GET/POST /api/smart-bins/{bin_id}/devices`, `DELETE .../devices/{device_id}` | list (prefixes only), issue (key shown once), revoke |
| `GET /api/smart-bins/alerts?status=OPEN\|RESOLVED\|ALL&bin_id=&limit=` | alerts, newest first |
| `POST /api/smart-bins/alerts/{id}/resolve` `{"note"?}` | persistent, idempotent, audited (`smart_bin` in the existing audit log) |
| `GET /api/smart-bins/analytics?days=1..90` | summary, per-bin availability and averages, daily fill series, collections detected |
| `POST /api/smart-bins/sweep` | run the offline sweep now |

A bin view carries `bin_id, label, area, address, latitude, longitude, capacity_kg, rated_kg, tare_kg, fill_level_percent,
weight_kg, distance_cm, last_updated, last_received_at, seconds_since_last_reading, level_state, online, stale, status,
weight_alarm, thresholds, report_interval_seconds, offline_after_seconds, is_active, has_data, open_alerts`.
`status` is `NORMAL`, `WARNING`, `CRITICAL`, `OFFLINE` or `NO_DATA`. **A bin that never reported is `NO_DATA` (online = null),
never "Normal"**; an offline bin keeps its last values with `stale: true`.

### Bin lookup (separate service, for Member 3)

`GET {BIN_API_URL}/api/bins/{bin_id}` with `X-Integration-Key: <BIN_API_KEY>` (compared in constant time; `503` if the service has
no key configured, `401` if wrong, `404 BIN_NOT_FOUND`). Read-only. Returns exactly what Member 3's adapter reads:
`{bin_id, label, area, latitude, longitude, fill_level_percent, weight_kg, last_updated}` plus `status`, `online`, `stale`.
A test runs Member 3's real adapter against this service in-process.

## 5. Fill level, thresholds and weight

Per bin, with hysteresis so a reading that bounces around a limit does not flap:

* NORMAL becomes WARNING at fill >= 75 and CRITICAL at >= 90.
* WARNING returns to NORMAL only below 70 (`clear_percent`).
* CRITICAL stays until the fill is below 75 (then WARNING) or below 70 (then NORMAL).
* Weight is **not** a fill level (waste density varies). It is monitored against the load cell: >= 90% of `rated_kg` opens
  `WEIGHT_NEAR_RATING`, cleared again below 80%. `capacity_kg` is information (shown as `x / capacity kg`) and is not used for
  alerts, so the demo bin's 5 or 10 kg load cell never has to pretend to be a 60 kg bin.

## 6. Alerts

Alerts are opened **on a transition** (entering WARNING or CRITICAL, going offline, weight near rating) and closed
automatically (`AUTO`) when the condition clears, or by an official (`MANUAL`). Because they open only on transitions, a manually
resolved alert is not raised again for the same episode, and a bin that stays critical does not create a new alert every 30
seconds. Concurrent readings raise one alert (conditional update plus the unique index). Alert resolution is saved, so it survives
refreshes and other officials see it.

## 7. Offline detection

A bin is offline when its last reading is older than `offline_after_seconds` (default 3 x the 30 s interval). The status shown on any
read is **computed from the last reading**, so it is right whether or not anything ran in the background. The OFFLINE *alert* is created by a sweep, and the sweep
runs (1) whenever an official lists bins, alerts or analytics, (2) on `POST /sweep`, and (3) in an **independent background watcher** (`offline_watch.py`, started by the
application lifespan next to the dispatch scheduler; `BIN_OFFLINE_SWEEP_SECONDS`, default 60, minimum 15, `0` = off) so an alert is raised with nobody looking. The alert is stamped
at the moment the bin became overdue, not when someone looked. A reading from an offline bin resolves the alert.

**Episodes.** One silence is one alert. If an official resolves the OFFLINE alert while the bin is still silent, no later poll, analytics call or sweep reopens it; when the bin
reports again and then goes silent a second time, that is a new episode and a new alert. A sweep makes no INSERT for a bin that already has an alert for the current silence.

The watcher is in-process: with several workers each runs it, which is harmless (the unique index makes the alert idempotent) but not coordinated. If you want exactly one, set
`BIN_OFFLINE_SWEEP_SECONDS=0` on all but one worker or call `POST /sweep` from a cron.

## 8. History and analytics

`/readings` returns stored points (limit and paging) or averages per `bucket_minutes`. `/analytics` returns for a window of
1-90 days: how many bins are online, offline, never reported, normal, warning, critical; average fill of bins reporting now;
per bin the number of readings, average and maximum fill and weight, **availability** (readings received / readings expected at
its interval) and alerts opened; a daily series; and **collections detected** (a fall of >= 40 percentage points between
consecutive readings; a heuristic, not a record of a truck visit).

**Big windows.** Readings are counted first. At most 20000 rows are used per bin; when the window holds more (7 days at 30 s is about 20160), 24 equal time slices are read so the whole
window is represented (the earlier code kept the oldest 20000 and silently dropped the newest data). Then `sampled` is `true`, `readings` and `availability_percent` use the true count,
`daily[].readings` is `null`, and the dashboard says so. Aggregating in SQL or keeping a roll-up table would remove the cap but needs a migration (see section 10, proposals).

**Retention (opt-in).** `BIN_READING_RETENTION_DAYS` (default `0` = keep everything; if set, at least 30) makes the background watcher delete readings older than that, hourly, in batches of
`BIN_RETENTION_BATCH` (2000). Nothing references reading rows, alerts and cycles are kept. Sizing: 2,880 rows a day per bin at 30 s, so 30 days is about 86,400 rows per bin.

## 9. Firmware integration (ESP32)

Not run on a board (the parts have not arrived). What *has* been verified: both sketches compile (arduino-cli 1.6.1, esp32:esp32 4.0.0, HX711 0.7.0; see `docs/HARDWARE_SETUP.md` section 12.1); the host unit tests in
`hardware/tests/` pass; `backend/tests/test_smartbins_firmware_contract.py` and `test_smartbins_dual_firmware.py` check the sources against this server; and
`backend/tests/test_smartbins_firmware_emitted.py` compiles the **real** `dual_core.h` payload builder (`hardware/tests/emit_payloads.cpp`) and posts the bytes it produces to the real routes
(skipped when no C++ compiler is installed; set `ZIG=<path>` to use `zig c++`).

1. **Register the bin** (admin): `POST /api/smart-bins` with `bin_id` `IND-001` (the same as `BIN_ID` in
   `hardware/esp32_sensor_test/config.h`), location, `rated_kg` 5 or 10 (the load cell you actually bought), `capacity_kg`.
2. **Issue the key**: `POST /api/smart-bins/IND-001/devices`; copy `device_key` now.
3. **Create `secrets.h`** from `secrets.example.h` (it is git-ignored): Wi-Fi, `TELEMETRY_URL
   "https://<api-host>/api/telemetry/readings"`, `TELEMETRY_DEVICE_KEY "bdk_..."`, and the server's root CA for HTTPS. Never put a
   Supabase key in the firmware: the firmware refuses a key that does not start with `bdk_`.
4. **Calibrate over serial** (115200 baud), then `save`: `rated 5|10`, `tare`, `cal <known_kg>`, `empty`, `full`, and
   `interval <seconds>` (5-3600, default 30; set `report_interval_seconds` on the bin to the same value and
   `offline_after_seconds` to about three times it).
5. **Enable deliberately**: `ENABLE_TELEMETRY 1` and `TELEMETRY_DRY_RUN 0` in `config.h` (both default to off/dry run). With dry
   run on, the device prints the exact JSON it would send, which can be compared with section 4.
6. Check the bin on the dashboard (`/municipal`, Smart Bins): it moves from "No data" to its real state after the first reading.

Device behaviour on errors: a `4xx` other than 408/429 drops the reading with a loud message (a retry could never succeed;
`401` means the key was revoked, `403` a wrong bin id or a deactivated bin); anything else is retried from a queue of 10.

## 10. Remaining dependencies and honest limits

* **Not verified on hosted infrastructure.** All tests use fakes and PGlite. Migration 008 must be applied by Luzain (with 005/006/007 in
  her agreed order) before any of this works against the shared project; until then the bin endpoints answer
  `502 The database service returned an error` (the main app's generic upstream-error answer; nothing smart-bin-specific is added to it)
  and the dashboard shows its labelled demonstration bins with the error.
* **Not tested on hardware.** The firmware compiles (and its host tests pass) but was never flashed; sensor ranges, calibration and the Wi-Fi/TLS path are unproven.
* **Vaishnavi's review**: the endpoint name and header, thresholds (75/90/70), the 3 x interval offline rule, weight rule and
  the alert model are proposals.
* **Automatic dispatch exists now (section 11), switched off by default** (`BIN_FLEET_URL` empty). It has been exercised only against a fake of Member 2's
  service and against her real routes driven in-process with scripted database calls. **No two-service run, no hosted run.** Open contract questions are in section 11.12.
* **Retention is opt-in and off** (`BIN_READING_RETENTION_DAYS`, section 8); at 30 s a bin adds about 2,880 rows a day. Pick a number before a long deployment.
* **Rate limiting**: the in-process limiter is per worker; the shared limit counts stored readings, then stores (check, then insert), so it can overshoot by the number of requests in flight. **Measured** on real PostgreSQL (limit 5 a minute, 12 simultaneous readings, three runs of 8 rounds): 0-3 readings above the limit per round (means 1.1, 0.2, 0.4). Left as it is: an abuse limit, not a safety limit.
* **Offline detection** has an independent in-process watcher (section 7); it is not leader-elected across workers.
* **Real concurrency is now tested, opt-in** (`supabase/tests/realpg/`: a throwaway local PostgreSQL 17 started by `node run.mjs`, the real routes over a psycopg adapter, one connection per thread; never Supabase). It found and the code now fixes
  a **lost update**: two simultaneous readings from one bin could let the older overwrite `last_reading_at` and the latest values (the conditional update only protected level and weight alarm). The update now also requires `last_reading_at` to be
  what the decision was made from, and the loser decides again (6 attempts; the test fails if the condition is removed). What the harness does **not** prove: PostgREST (replaced by the adapter), several processes (threads in one), a hosted project.
  Measured with 12 simultaneous readings: exactly one stored for identical retries, exactly one open collection cycle, exactly one open alert per (bin, type).
* **Retry identity (`reading_id`).** A reading without a device time has `measured_at` null, so the `(bin_id, measured_at)` index cannot recognise its retry. The two-bin firmware now sends `reading_id`; with `BIN_READING_ID_STORAGE=true` it is stored and a unique
  `(bin_id, device_reading_id)` index refuses the second copy, whichever worker it reaches (measured: 12 identical simultaneous retries store one; without the id they store 12). **It stays off by default** and needs the additive column of
  `docs/proposals/smart_bin_reading_identity.proposal.sql`, a **proposal with no migration number** (tested on PGlite after 008/009/011 and on real PostgreSQL; not applied anywhere). Switching the flag on before the column exists makes every reading that carries an id fail with 502.
  The single-bin sketch and older firmware send no id, so a clockless retry from them is still stored twice (harmless for averages).
* **Migration proposals (no number allocated; nothing is applied):** (a) SQL aggregation or a daily roll-up table for analytics and for retention (keeps history after raw rows are purged); (b) the reading-identity column above. Migration 010 is Luzain's.
* **HTTPS from the device** needs the root CA of the host; `http://` is refused unless a lab switch is set.
* **The bin service must be deployed** and `BIN_API_URL`/`BIN_API_KEY` set on Member 3's side (both empty today).

## 11. Automatic collection requests (SMART_BIN dispatch, migration 009)

Approved by Luzain (Member 2) as relayed by Rachana on 2026-12-20; the architecture was first written down in [SMART_BIN_DISPATCH_PROPOSAL.md](SMART_BIN_DISPATCH_PROPOSAL.md), and
where that file disagrees with this section, **this section is what was built**. Implemented on `feature/member1-backend`; **not applied, not hosted-verified**.

### 11.1 Decisions this implements

* A bin asks the fleet for a truck **automatically** when a fresh, valid signal reaches its **collection threshold** (default **90 %** for weight utilisation and for fill level; per bin: `collect_weight_percent`, `collect_fill_percent`).
* **Weight utilisation = latest NET waste weight / the bin's operational `capacity_kg`.** The load cell's `rated_kg` is a hardware limit and is not the denominator. Without `capacity_kg` the weight signal is never turned into a percentage.
* The **ultrasonic is optional**: a weight-only bin dispatches on weight; a fill-only bin dispatches on fill (but needs a quantity, 11.3).
* **No duplicate cycles**: one open cycle per bin (database-enforced); a new automatic cycle needs the bin to be seen **below the re-arm threshold** (default **70 %**, `rearm_weight_percent`, `rearm_fill_percent`) with fresh valid readings.
* Invalid, stale or out-of-range readings are rejected or ignored (a value older than the bin's `offline_after_seconds` never triggers anything). Existing alerts and their rules are unchanged.
* **Manual approval stays with the fleet.** This code never approves, assigns or reserves a truck and implements **no allocation logic**. It only creates a `SMART_BIN` request and then reads its status.
* **No automatic cancellation from sensor values.** A cancel happens only when an official asks, and only through Member 2's cancel API.

### 11.2 When a cycle opens

`ingest` stores the reading first (a reading is never lost or failed because of dispatch), then evaluates the bin. If no cycle is open, the bin is armed and a fresh signal is at or over its collection threshold,
one cycle `<BIN_ID>-C<n>` is created with the trigger (`WEIGHT`, `FILL`, `WEIGHT_AND_FILL` or `MANUAL`), the readings that caused it and the priority `HIGH` (approved by Luzain: a request exists only because a bin reached its threshold; a hint only, Member 2 decides everything else).
Telemetry **never calls the fleet**: sending is done by the dispatcher (11.5). A late (older than the newest stored) or contended reading is not evaluated.

### 11.3 Quantity (`estimated_quantity_kg`)

The quantity is the **latest valid net weight, rounded to 2 decimals**, never fabricated: not a capacity, not a default (there is no default quantity anywhere in the code, and a test scans for one), not a fill-percentage guess. Verified against Member 2's code (`b0c2ec1`): `estimated_quantity_kg` must be `>= 0.01` and `<= 2000`
(stored `numeric(9,2)`, rounded to 2 decimals), so the smallest value that can be sent is **0.01 kg**. A cycle whose bin has no usable weight waits in **`AWAITING_WEIGHT`** and sends nothing; it is sent as soon as a valid weight arrives.

**Only while the bin has no valid sensor weight** an authorised official (admin JWT) may enter a quantity they have **measured**: `POST /api/smart-bins/{bin_id}/collection` with `{"measured_quantity_kg": 12.5, "confirm_measured": true, "note": "weighed on the depot scale"}` (the note is optional, at most 200 characters). It completes the waiting cycle, or opens a manual one when none is open.
The server validates it the way the fleet does: a JSON number (not text, not a boolean, not `NaN`), at least 0.01 and at most 2000 kg **before** rounding, then rounded half-up to 2 decimals; anything else is 422 `QUANTITY_INVALID` or `QUANTITY_OUT_OF_RANGE`, and a quantity without `confirm_measured: true` is 422 `MEASUREMENT_CONFIRMATION_REQUIRED`.
**A valid, fresh sensor weight always wins**: a typed quantity while one exists is refused with 409 `SENSOR_WEIGHT_AVAILABLE`. The cycle records `estimate_source = 'OFFICIAL'`, who entered it (`estimate_entered_by`), when (`estimate_entered_at`) and the note; the database freezes that attribution together with the payload, the dashboard labels the figure "measured and entered by an official", and
the audit log gets a `SMART_BIN_COLLECTION_REQUESTED` entry with the quantity and its source. Without a sensor weight **and** without an official's quantity nothing is created or sent (409 `NO_VALID_WEIGHT`); the cycle stays pending. A load cell reading about 0 kg while the fill level says full is reported as a probable sensor fault; an official who has measured the waste may still enter that measured quantity.
(Migration `011` adds the three attribution columns; migration 009 already allowed `OFFICIAL` as a source. The earlier version of this branch refused every typed quantity; that was changed on request, and the validation above is the replacement for that refusal.)

### 11.4 The request sent to the fleet

`POST {BIN_FLEET_URL}/api/dispatch/requests` with header `X-Integration-Key: <FLEET_MEMBER1_KEY>` (the key is backend-only: it is never returned by any endpoint, stored in the database or logged; the firmware never sees it).
Body: `source "SMART_BIN"`, `source_id <bin id>`, `reference <cycle key>`, `latitude`, `longitude`, `category "OVERFLOWING_BIN"`, `priority`, `estimated_quantity_kg`, and `area`/`address` when known.
The body is **built once and frozen** (a database trigger forbids changing it) and re-sent unchanged on every retry, so a retry is the same idempotent request. `201` = created, `200` = already known or `NO_TRUCK_AVAILABLE`
(an outcome, not an error: the cycle stays open and the official sees "No truck available"). The integration is **disabled by default**: with `BIN_FLEET_URL` empty (or no key) cycles are created and wait, nothing is sent.

### 11.5 Lifecycle, durable retries and restart recovery

States (`smart_bin_collection_cycles.state`): `AWAITING_WEIGHT` > `PENDING_SEND` > `ACTIVE` > `COLLECTED`, with `FAILED` (can be retried) and `CANCELLED`. The dashboard shows a finer **stage**:
`AWAITING_WEIGHT`, `WAITING_TO_SEND`, `RETRYING`, `SEND_FAILED`, `INTEGRATION_OFF`, `RECOMMENDING`, `NO_TRUCK`, `PENDING_APPROVAL`, `ASSIGNED`, `EN_ROUTE`, `COLLECTED`, `CANCELLED`.

* **Durable**: everything is in the database. A background pass every `BIN_DISPATCH_PASS_SECONDS` (60) sends due cycles and polls active ones; a restart loses nothing. It is a no-op while the integration is off.
* **Retries**: timeout 10 s; up to 8 attempts; delay 30 s doubling to 15 minutes (`BIN_DISPATCH_*`); then `FAILED` (`FLEET_RETRIES_EXHAUSTED`) and an official presses **Retry**. A non-retryable answer (a 4xx the fleet will not change its mind about)
  goes straight to `FAILED` with the fleet's code only (its free text is never shown). A missing key waits without burning attempts.
* **Claims**: a sender takes a compare-and-set lease (`claim_token`, `claim_until`) before calling the fleet, so two workers (or a worker and an official pressing Retry) cannot send the same cycle at once. The claim is conditional on the row **as it was read**
  (state, lease holder and attempt count), so a worker with a stale batch row cannot send again right after another worker's failed attempt, and every later write is conditional on the lease token. The lease covers the lookup **and** the POST, so it is
  `BIN_DISPATCH_CLAIM_SECONDS` (default 120) or twice the worst-case HTTP call plus 15 s, whichever is longer (85 s with the 10 s timeout); a send whose pre-send lookup used up the lease does not POST (`FLEET_SLOW`, retried). Each cycle in a pass is stamped
  with the real time, not the time the pass began. If a lease still expired during a POST (a stalled process) and the cycle was then cancelled locally, the request that POST created is an **orphan in the fleet**: the log names it and a fleet officer cancels it; it is never cancelled automatically from here.
* **Lost response**: if a send may have reached the fleet (`send_uncertain`), the next attempt first lists the bin's requests and adopts the one whose **`reference` is this cycle's key** (unique per cycle), whatever its status; a `COLLECTED` one is adopted and the cycle
  closes as collected, never replaced by a new request. A request of another cycle is never adopted (even when it is still open), and the answer to a POST is refused too when its `reference` is another cycle's (the fleet's idempotency can return one):
  the send stays pending (`FLEET_OTHER_OPEN_REQUEST`) and is retried. If the lookup fails, or a request created after the cycle was frozen carries no reference and cannot be attributed (`FLEET_LOOKUP_UNDECIDABLE`), **nothing is posted**: it is retried and, if it persists, parked as `FAILED` for an official.
  This is a safe behaviour, not a confirmed contract: it still depends on Luzain's answers to questions 1 and 8 in 11.12.
* **Concurrency guarantees** (SQL level, tested in PGlite on a single connection): one open cycle per bin (partial unique index), unique `(bin_id, cycle_no)`, unique `cycle_key`, one cycle per fleet request id, the frozen-payload trigger and an
  edge-checked state trigger. A true multi-connection race is **not** proven by PGlite and is on the hosted checklist.

### 11.6 Progress, partial collection and repeat cycles

* **Polling** (`GET /api/dispatch/requests/{id}` every 60 s with back-off to 15 minutes on failures): the cycle follows the fleet's status (`PENDING_APPROVAL`, `NO_TRUCK_AVAILABLE`, `ASSIGNED` + truck, `IN_PROGRESS`/`EN_ROUTE`, reassignments counted). A failed poll is shown, never treated as an answer, and never closes a cycle.
* **Collected** closes the cycle (`COLLECTED`). **Cancelled in the fleet** closes it (`CANCELLED`).
* **Repeat cycles**: after a close, `rearmed_at` is set the first time fresh valid readings show the bin below its re-arm thresholds; only then may the next automatic cycle open. A silent or broken sensor can never re-arm a bin: every signal that can be judged must be below, **and the sensor(s) that triggered the cycle must themselves be fresh and below**
  (a load cell that went silent cannot be replaced by the fill sensor, nor the reverse). The two sensors still trigger independently: a dead weight sensor never stops a fill-level trigger, and the stale weight is never used as a quantity.
* **After `COLLECTED`, an official confirms the re-arm** (`BIN_AUTO_REARM_AFTER_COLLECTED`, **off** by default). A driver's leftover creates a child `DRIVER_ASSISTANCE` request the Member 1 key cannot see, so a bin that reads empty is not proof that all related work is finished. The collected cycle stays on the dashboard
  ("Awaiting re-arm") until an official ticks that no leftover or assistance work remains and presses **Re-arm bin** (`POST /api/smart-bins/{bin_id}/collection/rearm`); the sensors must also show the bin below its re-arm level at that moment (the confirmation never overrides them).
  A cancelled request has no leftover, so it still re-arms by itself; a manual request is possible at any time. Switch the setting on only after Luzain confirms that `COLLECTED` is never reported while child work is open, or that the key can see it (11.12 question 2).
* **"Collected but still reports full"**: if, `BIN_STILL_FULL_GRACE_SECONDS` (600) after a collection, a fresh reading is again at or over the threshold, the closed cycle is flagged (`still_full_at`) and the dashboard asks an official to check the bin.
  Partial collection by a driver creates a child `DRIVER_ASSISTANCE` request in the fleet that the Member 1 key **cannot see** (11.12 question 2); the mitigation is the confirmation above, the re-arm rule and this flag. Nothing here creates, reads or closes assistance requests.
* The quantity stays frozen while a bin keeps filling; officials see the current weight next to the estimate.

### 11.7 Cancellation

An official cancels from the dashboard with a reason (up to 200 characters). Before a fleet request exists the cycle is cancelled locally. Otherwise `POST /api/dispatch/requests/{id}/cancel` is called with the Member 1 key:
`409 REQUEST_IN_PROGRESS` once the truck is en route or arrived (the cycle stays open and the refusal is shown), `409 REQUEST_ALREADY_COLLECTED` if it was collected, and an unclear answer (timeout) leaves the cycle open with `cancel_state UNCERTAIN`,
reconciled by the next poll. Sensors never cancel anything.

### 11.8 Admin API (admin JWT; nothing here is reachable by a device key)

| Method and path | What |
|---|---|
| `GET /api/smart-bins/collections` | open cycles (and recently collected ones still flagged), newest attention first, with the integration status |
| `GET /api/smart-bins/{bin_id}/collection?history=` | the bin's current cycle and its history |
| `POST /api/smart-bins/{bin_id}/collection` (empty body, or `{measured_quantity_kg, confirm_measured, note?}` while the bin has no valid weight, 11.3) | manual request with the bin's fresh net weight, or the official's measured quantity; 409 `NO_VALID_WEIGHT` with neither, 409 `SENSOR_WEIGHT_AVAILABLE` when a typed quantity meets a valid sensor weight; attempts the first send at once |
| `POST /api/smart-bins/{bin_id}/collection/rearm` `{confirm_no_related_work: true}` | an official confirms no leftover or assistance work remains after a `COLLECTED` request; 409 `BIN_NOT_BELOW_REARM_LEVEL` while the sensors do not show the bin below its re-arm level |
| `POST /api/smart-bins/{bin_id}/collection/retry` | retry a `FAILED` or waiting cycle now |
| `POST /api/smart-bins/{bin_id}/collection/cancel` `{reason}` | cancel (11.7) |
| `POST /api/smart-bins/collections/run` | one sender-and-poller pass now (the same code the scheduler runs) |

There is **no approve route**. Every action is written to the existing audit log. The bin view gained `collection_thresholds`, `warnings` (for example a capacity so high the load cell would exceed its rating before the threshold, which makes the weight trigger unreachable) and `utilization`
(weight and fill percentages, freshness, "signals disagree" when they differ by 40 points; informational only).
Bin registration and `PATCH` accept `collect_fill_percent`, `collect_weight_percent`, `rearm_fill_percent`, `rearm_weight_percent` (re-arm below collect, collect at most 100).

### 11.9 Weight accounting changed with this version

`weight_kg` from the device is the **net** waste weight (the empty bin and platform are tared out). The load cell carries net + `tare_kg`, so the rating check now compares **net + tare** with `rated_kg` (a reading whose gross load would exceed the rating is still rejected as a sensor fault; `WEIGHT_ABOVE_RATING`).
The weight-near-rating alert uses the same gross figure.

### 11.10 Settings (`backend/.env`, all optional)

| Variable | Default | Meaning |
|---|---|---|
| `BIN_FLEET_URL` | empty = **disabled** | base URL of Member 2's service, for example `http://localhost:8000` locally. Never set it on the shared or hosted configuration before the hosted checks |
| `FLEET_MEMBER1_KEY` | empty | the Member 1 integration key issued by Member 2 (scope `bins`: create, read and cancel `SMART_BIN` requests only). Backend only |
| `BIN_DISPATCH_TIMEOUT_SECONDS` / `_MAX_ATTEMPTS` | 10 / 8 | per call timeout, attempts before `FAILED` |
| `BIN_DISPATCH_BACKOFF_BASE_SECONDS` / `_MAX_SECONDS` | 30 / 900 | retry delay: base times 2 per attempt, capped |
| `BIN_DISPATCH_CLAIM_SECONDS` | 120 | lease on a cycle being sent (lookup and POST); raised automatically to twice the worst-case call plus 15 s |
| `BIN_READING_ID_STORAGE` | `false` | store a device's `reading_id` and refuse a repeat of it. **Switch on only after** the reading-identity column exists (proposal in `docs/proposals/`); with `false` an id is accepted and ignored |
| `BIN_AUTO_REARM_AFTER_COLLECTED` | `false` | `true` lets a collected bin re-arm by itself; leave off until the fleet confirms what `COLLECTED` means for leftover work |
| `BIN_DISPATCH_PASS_SECONDS` / `_POLL_SECONDS` / `_POLL_MAX_BACKOFF_SECONDS` | 60 / 60 / 900 | scheduler pass, status poll, poll back-off cap |
| `BIN_DISPATCH_BATCH` | 25 | cycles handled per pass |
| `BIN_STILL_FULL_GRACE_SECONDS` | 600 | wait before "collected but still full" can be flagged |
| `BIN_SIGNAL_DISAGREE_POINTS` | 40 | weight vs fill gap shown as a warning |
| `BIN_MAX_ESTIMATE_KG` | 2000 | upper bound (the fleet's own limit) |

### 11.11 Dashboard

`/municipal` > Smart Bins (admin only, all nine sections kept): the bins table gains a **Collection** column and, under the weight, "x % of capacity, collects at y %"; a **Collection requests** panel lists each open request with its quantity,
stage, fleet request id, truck and assignment state, reassignment count, "waiting for a truck", partial or still-full flag, error code, attempt counter, **Retry**, **Cancel** (with a reason) and a manual request form (a bin only, **no quantity field**), and for a collected bin waiting for an official a **Confirm and re-arm** step with a checkbox. It polls separately from the bins every 15 s, shows a note when the integration is off,
and **never appears for the labelled demo bins**. There is no approve control.

### 11.12 Open contract questions for Luzain (nothing below blocks local use; two items block hosted integration, see 11.13)

Status after the verification of `711c653` against her `b0c2ec1`: a fix that is safe whatever she answers is in place for each, and the automation that depends on an answer stays off or fails safe.

1. **Lost response then `COLLECTED`** *(open; safe behaviour in place)*: for `SMART_BIN` the key `(source, source_id)` is free once a request is `COLLECTED`. We list the bin's requests before any repeat POST and adopt only the request whose `reference` is our cycle key; if the list fails or a request cannot be attributed we post nothing (11.5). Please confirm that `reference` is stored and returned unchanged on both the POST answer and the list, or add a client reference that makes a repeat POST return the same request.
2. **Leftover visibility** *(open; automatic re-arm after `COLLECTED` is OFF)*: when a driver reports `leftover_kg > 0` the fleet creates a child `DRIVER_ASSISTANCE` request that the `bins`-scoped key cannot read, and the status view has no parent, leftover or actual-kg fields. Could the `GET` response gain optional fields (`leftover_request_id`, `actual_kg`) for the key's own requests, or can you confirm `COLLECTED` is only reported once child work is finished? Until then an official confirms every re-arm.
3. **Quantity lower bound** *(resolved by `b0c2ec1`)*: `estimated_quantity_kg` is `0.01` to `2000` and rounded to 2 decimals on her side; we send the net weight rounded the same way, never less than 0.01.
4. **`reference`** carries our cycle key (`<BIN_ID>-C<n>`, at most 64 characters): please confirm it is free-form (it is now also how we recognise our own request).
5. **Priority** *(resolved)*: always `HIGH` at the collection threshold, as approved. Open detail: manual requests also send `HIGH`; tell us if they should differ.
6. Where the sender should run when the fleet service is a separate deployment (its base URL goes in `BIN_FLEET_URL`).
7. **Quantity** *(resolved)*: the measured net waste weight; only when none exists, a quantity an official has measured (0.01 to 2000 kg, attributed, 11.3). Never an estimate and never a default.
8. **Idempotent POST with another cycle's reference** *(open)*: a POST for a bin that still has an open `SMART_BIN` request returns that request (and, while `OPEN`, `PENDING_APPROVAL` or `NO_TRUCK_AVAILABLE`, **updates** its estimate and clears its quote). We refuse to track a request whose reference is not ours, and for a cycle that was held or whose send was uncertain we look first and **post nothing** while another cycle's request for the bin is still open (11.13), so our stale payload is not written over it. A first send of an ordinary cycle has no earlier request to collide with (one open cycle per bin is enforced locally). We cannot undo an update made by someone else on her side. Please confirm that this is intended, or that a different `reference` should be a conflict.

9. **FOLLOW_UP_OPEN and migration 010** *(provisional, 11.13)*: please send the finished contract (exact code and status, what a repeat POST for a `COLLECTED` or `CANCELLED` reference returns, whether the 409 or the status view names the blocking request for the key's own requests, whether finished requests stay in the list), and tell us if 011 is the right number for our migration.

### 11.13 FOLLOW_UP_OPEN: a new cycle blocked by an earlier collection's open follow-up (PROVISIONAL, Luzain's migration 010 is not final)

**The contract as we were told it** (nothing else is assumed, no other code or field is read): cancelled and collected SMART_BIN cycles remain historical; retrying an existing historical cycle must not create another request; a stale payload must not overwrite or wrongly adopt a newer cycle; a **new** collection cycle is blocked while an earlier collection has an open descendant request; that refusal is **HTTP 409 with the structured code `FOLLOW_UP_OPEN`**.
Treat every statement here as provisional until Luzain publishes the finished contract; the tests model exactly "a 409 and its code".

**What the sender does** (`backend/app/smartbins/dispatcher.py`; the same sender, worker lease and backoff as every other send, no second mechanism):

| Situation | Behaviour |
|---|---|
| HTTP 409 with code `FOLLOW_UP_OPEN` | The cycle is **held**: it stays `PENDING_SEND` under its original key, frozen payload and idempotency identity, with `last_error_code = FLEET_FOLLOW_UP_OPEN`, `follow_up_checks` +1, `follow_up_blocked_since` set at the first hold, and `next_attempt_at` moved on the existing backoff (`BIN_DISPATCH_BACKOFF_BASE_SECONDS`, doubling, capped at `BIN_DISPATCH_BACKOFF_MAX_SECONDS`, default 30 s up to 15 min). It is **never** `FAILED`, and a hold **does not use up an attempt**, so it can last any time and the cycle still goes out when the block ends. Officials see the stage "Waiting for earlier follow-up work to close". |
| Any other 409 (`REQUEST_ALREADY_COLLECTED`, `REQUEST_IN_PROGRESS`, `CONFLICT`, an unknown code, no code) or the same code on another status | Unchanged: the existing refusal, retry or failure mapping. Only the exact pair 409 + `FOLLOW_UP_OPEN` is a hold. |
| Restart of the backend | The hold is a row in the database (`state`, `last_error_code`, `follow_up_*`, `next_attempt_at`): any process picks it up when it is due; nothing is kept in memory. |
| Before every later POST of a cycle that was ever held (or whose last POST was uncertain) | The fleet is asked what it already holds for this bin. A request whose `reference` is this cycle's key is **adopted and the cycle follows it**: an open one is tracked, a `COLLECTED` or `CANCELLED` one closes the cycle as such. Nothing is posted again and nothing is reopened. |
| ... and another cycle's request for the bin is still open | **Nothing is posted** (`FLEET_OTHER_OPEN_REQUEST`, retried later): because the fleet's create is idempotent per bin, a POST would update that open request with this cycle's stale payload. A finished request of another cycle is history, neither adopted nor an obstacle. |
| Immediately before the POST | The row is read again: it must still be this cycle, still `PENDING_SEND`, still leased by this worker and still the bin's one open cycle; otherwise nothing is posted (`superseded`). |
| Two workers | The claim is a compare-and-set on state, lease token, attempt count **and scheduled time**, so a worker holding a stale batch row cannot ask again straight after another worker's hold (a hold changes the scheduled time, not the attempt count). |
| The block ends | The next due attempt does the lookup above, finds nothing of ours, POSTs the **same frozen payload with the same reference**, and the cycle continues normally (`ACTIVE`). `follow_up_checks` and `follow_up_blocked_since` stay as history; the moment it was sent is `last_attempt_at`. |
| An official | May press **Retry now** (asks at once, same lookup) or **Cancel** (a held cycle has no fleet request, so it is cancelled locally and is never sent). A cancelled or collected cycle is never retried and never re-sent. |

What it deliberately does **not** do: read any parent, chain, root or descendant field (none is defined for us yet; when the finished contract defines authorised chain-level fields on the `bins`-scoped key's own requests the held-cycle message can name the blocking request); read or list `DRIVER_ASSISTANCE` requests (`FLEET_MEMBER1_KEY` keeps its `SMART_BIN`-only scope, stays on the server and is never sent to a browser, a log or a cycle row);
approve a truck; cancel anything because a sensor said so; invent a new fleet code or response field.

**Stored by migration 011** (not applied anywhere; numbered 011 because 010 is reserved for Luzain): `follow_up_blocked_since`, `follow_up_checks`, and the attribution of an official's quantity (11.3). It adds no table and edits no earlier migration; it replaces the 009 guard function by the same function plus two more frozen columns.
Tests: `backend/tests/test_smartbins_follow_up.py`, `supabase/tests/smart_bin_follow_up.test.mjs`, the frontend render and API tests under `frontend/tests/municipal/`.

**Open for Luzain's migration 010 and final contract** (we cannot answer these ourselves): the exact final wording of the code and status; what a POST for a reference that is already `COLLECTED` or `CANCELLED` returns (today a `CANCELLED` request is re-opened by a repeat POST and a `COLLECTED` one frees the key; we avoid both by looking first, but only for held or uncertain cycles); whether the 409 body will carry the blocking request id or its chain for the key's own requests; whether `FOLLOW_UP_OPEN` can be returned for a cycle whose reference already exists (we then adopt that request instead of retrying); whether the lookup (`GET ...?source=SMART_BIN&source_id=...`, newest 100) will still contain the finished requests of this bin; and the migration 010 and 011 numbering.

**Hosted integration blockers** (the integration stays switched off, `BIN_FLEET_URL` empty, until both are closed by Luzain's published contract; we do not work around them by guessing a fleet contract):

1. **Cancelled-request reopening.** Her `b0c2ec1` re-opens a `CANCELLED` request when a POST repeats its `(source, source_id)`. We avoid that only for a cycle that is held or whose last send was uncertain (the fleet is listed first and a `CANCELLED` request is closed, never re-POSTed). The ordinary first POST of a new cycle does no lookup, so before migration 010 an earlier cycle's `CANCELLED` request could be re-opened by it. Closing this needs her migration 010 behaviour; none is assumed here.
2. **Expired-lease orphan request.** If the sender's lease expires while a POST is in flight, another worker may take the cycle. The late POST can still reach the fleet and leave a request that no cycle row is tracking. Today it is only logged. It can be recognised by its reference only when that cycle is next looked up (a held or uncertain cycle), and we do not delete or cancel it (nothing here cancels from a sensor). Closing this needs a way to recognise or void such a request in the fleet contract.

Partial collection and leftover work (Member 1 lifecycle): a bin does not re-arm, and never opens an independent cycle, from sensor readings alone after `COLLECTED`; the automatic re-arm is OFF and an official confirms it (`/collection/rearm`) once no leftover or assistance work remains. The `bins` key cannot see a child `DRIVER_ASSISTANCE` request, so this guard rests on the official's confirmation, not on reading that work (tests: `test_smartbins_contract_safety.py`, `test_smartbins_collection_lifecycle.py`, `test_smartbins_real_fleet_routes.py`).

### 11.14 What is not verified

LOCAL: the rules, the sender, the poller and the lifecycle against a fake that mirrors Member 2's verified behaviour, her real routes driven in-process, the SQL in PGlite, the dashboard in a render harness. **Not done**: migrations 008 and 009 on any Supabase project,
a real two-service run, real concurrency across connections, a browser run of the panel against the real backend, any flashed hardware. The panel itself was exercised in Chrome (2026-12-20) against **controlled fake API answers** (every stage, retry, cancel with a reason, a refused cancel, the re-arm confirmation, a manual request, integration off, a failed load, 390 px width); that found and fixed an empty "kg" for a request waiting for a weight and a Details column spilling under the Actions column. See [HOSTED_VERIFICATION_CHECKLIST.md](HOSTED_VERIFICATION_CHECKLIST.md).
