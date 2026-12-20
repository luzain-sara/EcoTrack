# Smart bin backend (Member 1): registry, telemetry, alerts, analytics

Implemented by Member 3 (Rachana) on the branch `feature/member1-backend`, at Vaishnavi's request, because she had reached her
tool usage limit. It is a **proposal for Vaishnavi to review**: where her branch had no backend, the design below is Member 3's
reading of the agreed hardware contract ([HARDWARE_INTEGRATION.md](HARDWARE_INTEGRATION.md)). Her branch
`feature/municipal-dashboard` was not modified. Nothing here has been applied to the shared Supabase project, deployed, or run
against hardware.

| Part | Where |
|---|---|
| Migration (additive, nothing else is touched) | `supabase/migrations/008_member1_smart_bins.sql`, tests `supabase/tests/smart_bins.test.mjs` |
| Backend package | `backend/app/smartbins/` (one hook in `app/main.py`: `register_smartbins(app)`) |
| Separate bin lookup service | `backend/app/smartbins/service_app.py` |
| Dashboard data layer | `frontend/src/lib/smartBins.js`, `frontend/src/pages/municipal/MunicipalDashboard.jsx` |
| Firmware | `hardware/esp32_sensor_test/` (see section 9) |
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
  section 10). Limits are `BIN_MAX_BODY_BYTES`, `BIN_DEVICE_RATE_PER_MINUTE` in `.env`.

## 4. API contract

Errors are `{"detail": "...", "code": "...", ...}`. Admin routes need an admin JWT (`Authorization: Bearer ...`); citizens and
drivers get 403, no token gets 401.

### Device

`POST /api/telemetry/readings`, header `X-Device-Key`, JSON body (all numbers finite, no extra fields):

```json
{"bin_id": "IND-001", "weight_kg": 3.42, "fill_level_percent": 76, "distance_cm": 21.5, "timestamp": "2026-12-20T09:59:30Z"}
```

`bin_id` is required and must equal the key's bin. At least one of `weight_kg`, `fill_level_percent`, `distance_cm`. If only
`distance_cm` is sent the server computes the fill level from the bin's calibration. `weight_kg` may not exceed the bin's own
`rated_kg` (a reading above the rating is a faulty sensor, `422 WEIGHT_ABOVE_RATING`; one at 90% of it raises a
`WEIGHT_NEAR_RATING` alert). A device clock more than 300 s from the server's is ignored and reported (`timestamp_ignored`); the
server's receive time is always kept.

| Answer | Meaning |
|---|---|
| `201 {"status":"accepted","bin_id","received_at","level_state","online":true,"alerts_opened":[...],"alerts_resolved":n}` | stored |
| `200 {"status":"duplicate",...}` | same `(bin, timestamp)` seen before; nothing changed (safe to drop from the queue) |
| `401` / `403` / `413` / `429` | see section 3 |
| `422 VALIDATION_ERROR` + `errors[]` (`INVALID_BIN_ID`, `NOT_A_NUMBER`, `NOT_FINITE`, `NOT_AN_INTEGER`, `OUT_OF_RANGE`, `UNKNOWN_FIELD`, `NO_MEASUREMENT`, `WEIGHT_ABOVE_RATING`) | nothing stored; a retry can never succeed |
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

A bin is offline when its last reading is older than `offline_after_seconds` (default 3 x the 30 s interval). There is **no
background scheduler**: the check runs whenever an official lists bins, alerts or analytics, and on `POST /sweep`; the OFFLINE
alert is stamped at the moment the bin became overdue, not when someone looked. A reading from an offline bin resolves the alert.
The dashboard polls every 15 s, so while it is open this is effectively continuous. If an alert must also fire with nobody
looking, call `POST /api/smart-bins/sweep` from a scheduler (Render cron, Supabase pg_cron through a function, etc.).

## 8. History and analytics

`/readings` returns stored points (limit and paging) or averages per `bucket_minutes`. `/analytics` returns for a window of
1-90 days: how many bins are online, offline, never reported, normal, warning, critical; average fill of bins reporting now;
per bin the number of readings, average and maximum fill and weight, **availability** (readings received / readings expected at
its interval) and alerts opened; a daily series; and **collections detected** (a fall of >= 40 percentage points between
consecutive readings; a heuristic, not a record of a truck visit).

## 9. Firmware integration (ESP32)

Nothing below was compiled or run on a board: no toolchain was available and the parts have not arrived. The contract test
`backend/tests/test_smartbins_firmware_contract.py` reads the firmware sources and checks they match this server (field names,
header, path, key prefix, defaults), and the host unit test in `hardware/tests/` covers the arithmetic (also not run here).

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
* **Not tested on hardware.** Firmware not compiled; sensor ranges, calibration and the Wi-Fi/TLS path are unproven.
* **Vaishnavi's review**: the endpoint name and header, thresholds (75/90/70), the 3 x interval offline rule, weight rule and
  the alert model are proposals.
* **No automatic dispatch** from a critical bin to Member 2's `SMART_BIN` requests: Member 2's trigger and its duplicate rule are
  not agreed. The transition-based alert model gives that trigger a clean "bin became critical" event when it is wanted.
* **No retention policy** for `smart_bin_readings` (at 30 s a bin adds about 2,880 rows a day); decide on a purge or roll-up.
* **The rate limiter is in-process**: with several API workers the limit is per worker.
* **Offline detection is lazy** (section 7).
* **HTTPS from the device** needs the root CA of the host; `http://` is refused unless a lab switch is set.
* **The bin service must be deployed** and `BIN_API_URL`/`BIN_API_KEY` set on Member 3's side (both empty today).
