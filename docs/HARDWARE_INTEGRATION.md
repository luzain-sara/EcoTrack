# Smart bin hardware: telemetry contract and integration

Prepared 2026-12-20 by Member 3 (Rachana) **for Vaishnavi (Member 1) to confirm**. Companion to [HARDWARE_SETUP.md](HARDWARE_SETUP.md).

**Ownership is unchanged.** Member 1 owns sensor ingestion, bin monitoring and the municipal dashboard. Member 2 owns truck allocation, driver
tracking and dispatch. Member 3 owns citizen complaints, incident reports and notifications. Nothing here implements Member 1's backend,
touches a teammate's branch, applies a migration or sends a request anywhere. Everything below marked *proposed* needs Vaishnavi's answer.

> **Update, branch `feature/member1-backend`:** the backend that this document proposed now exists as a **proposal for Vaishnavi to review**
> (endpoint `POST /api/telemetry/readings`, header `X-Device-Key`, per-bin hashed and revocable keys, thresholds 75/90 with hysteresis
> to 70, offline after 3 x the interval, weight limited by the bin's own `rated_kg`, transition-based persistent alerts). Contract,
> migration 008, setup and limits: [SMART_BIN_BACKEND.md](SMART_BIN_BACKEND.md). The firmware's `interval` setting, key checks and
> URL checks were added to match it. Statuses below are unchanged: **nothing is confirmed by Vaishnavi, applied to a hosted
> database, compiled or tested on hardware.** Section 6's questions still stand: the implementation is one possible answer to each, for Vaishnavi to accept or change.

## 1. Status of each statement

| Statement | Status |
|---|---|
| One physical bin, hardware list, ESP32 + HC-SR04 + HX711 + full-bridge 4-wire load cell | **Confirmed** (Vaishnavi) |
| Load cell capacity: **5 kg or 10 kg** | **Undecided**: chosen when the part is bought. The firmware takes it as a saved setting (`rated <kg>`); the contract below must not hard-code it |
| Bin id `IND-001`, 30 s interval, five payload fields | **Proposed** (by the team, not yet confirmed by Vaishnavi) |
| Everything in section 4 (endpoint, auth, validation, thresholds, registration) | **Proposed or open**: only Vaishnavi can decide |
| `GET /api/bins/{bin_id}` at `BIN_API_URL`, `GET /api/admin/complaints` with admin auth, admin-only `/municipal` | **Agreed by Vaishnavi** (backend still in development) |
| Firmware | **Compiled, not flashed, not physically tested** (see HARDWARE_SETUP section 1) |
| The Wi-Fi/HTTP code | **Example only**: off by default, dry run by default, no endpoint configured |

## 2. Hardware-to-backend data flow (proposed)

```
 ┌─────────────────────────┐   HTTPS POST, every 30 s        ┌──────────────────────────────┐
 │ ESP32  bin IND-001      │   JSON, per-device key          │ Member 1 ingestion API       │  NOT BUILT YET
 │ HC-SR04 + HX711 + cell  │ ───────────────────────────────►│ validate, store, mark online │  endpoint = her decision
 └─────────────────────────┘                                 └───────────────┬──────────────┘
                                                                             │ her own tables / migration
                                       ┌─────────────────────────────────────┼───────────────────────────────┐
                                       ▼                                     ▼                               ▼
                         municipal dashboard (/municipal)      GET /api/bins/{bin_id}            threshold crossing (CRITICAL)
                         admin only, Member 1                  = BIN_API_URL, X-Integration-Key   Member 1 → Member 2
                                                               read by Member 3's complaint page  POST /api/dispatch/requests
                                                               (our mock adapter until it exists)  source SMART_BIN, key FLEET_MEMBER1_KEY
                                                                                                   status: GET /api/dispatch/requests?source=SMART_BIN&source_id=IND-001
```

* The ESP32 talks only to Member 1's ingestion API. It never talks to Member 2 or Member 3, and never to Supabase.
* Member 3 reads bin details only through `GET {BIN_API_URL}/api/bins/{bin_id}` (read-only, for display next to a complaint). That is unchanged.
* Member 2 receives a dispatch request only from Member 1's backend (never from the device).
* The device has no GPS. The bin's position is static data in Member 1's bin registry; truck GPS is Member 2's simulator.

## 3. The proposed telemetry payload

```json
{
  "bin_id": "IND-001",
  "weight_kg": 12.5,
  "fill_level_percent": 65,
  "distance_cm": 14.0,
  "timestamp": "2026-12-20T10:15:30Z"
}
```

| Field | Type, unit | Source | Notes |
|---|---|---|---|
| `bin_id` | string | firmware constant `BIN_ID` | upper case; matches Member 1's sample ids (`IND-001`) |
| `weight_kg` | number, kg, 2 decimals | HX711, after tare and scale | waste + whatever was not tared away; never negative when the cell is wired and tared correctly. `null` while uncalibrated. Range depends on the cell (5 or 10 kg, including platform and bin) |
| `fill_level_percent` | integer 0-100 | HC-SR04 distance, empty and full calibration on the device | `null` when no valid distance |
| `distance_cm` | number, cm, 1 decimal | HC-SR04 (median of 5 pings, temperature corrected) | raw, so the server can recompute the fill level with its own calibration |
| `timestamp` | ISO-8601 UTC string, or `null` | device clock set by NTP | **`null` when the clock is not synchronised**; the device never invents a time |
| `reading_id` | string, 1-40 of `A-Za-z0-9._-`, **optional** (two-bin firmware only, only when telemetry is enabled) | `<8 hex digits chosen at random on every boot>-<that bin's own count>`, for example `9f3a51c2-17` | the identity of **this reading**, made once and **identical on every retry** of it, so the backend can refuse a repeat even when `timestamp` is `null`. The two bins count separately (both start at `-1`; the server scopes it by bin), a restart changes the hex part, no flash state is used, and a clash needs the same 32-bit boot value twice (about 1 in 4 billion per restart). Older firmware and the single-bin sketch never send it. Sent last, after `timestamp` |

**Retry identity (`reading_id`).** Without it, a reading sent before the clock is set has no `(bin, timestamp)` key, so a retry after a lost response was stored twice. With it the backend stores the id
and a unique index per bin refuses the second copy (`200 duplicate`). That needs the additive column in `docs/proposals/smart_bin_reading_identity.proposal.sql` (a proposal, not a migration, no number) and
`BIN_READING_ID_STORAGE=true`; with the default `false` the id is accepted and ignored and nothing changes for any client.

**Interval:** 30 s. The sketch prints one payload every 30 s; with telemetry enabled it would queue and send it. At 30 s a bin produces 2880 readings a day.

**The sketch never sends a reading it considers unusable** (missing distance, missing or saturated weight, a distance beyond "empty", or a load above the load cell's rating): it prints a
`PAYLOAD skipped` line instead, so the server learns about a failing sensor by silence (stale handling, section 4.7). Whether Vaishnavi would rather receive
an explicit fault report (for example an added `status` field) is question 14.

## 4. Review against the existing contracts

### 4.1 Member 3 (this repository)

* `complaints.bin_id` accepts free text, upper-cased, up to 40 characters: `IND-001` fits. Nothing about complaints needs to change.
* Our adapter ([`backend/app/services/bins.py`](../backend/app/services/bins.py)) expects, from `GET {BIN_API_URL}/api/bins/{bin_id}`:
  `{bin_id, label, area, latitude, longitude, fill_level_percent, weight_kg, last_updated}` with header `X-Integration-Key`.
  Mapping from the device: `fill_level_percent` and `weight_kg` are the same names (good); the device `timestamp` corresponds to `last_updated`
  (Vaishnavi's **GET** response, not the ingest payload, must use `last_updated`, or we adapt, her choice).
  `label`, `area`, `latitude`, `longitude` are **not sensed**: they are registry data.
* **Path clash:** our admin route `GET /api/bins/{bin_id}` has the same path she agreed to expose. Her API must run as a **separate service at `BIN_API_URL`**, unless the team agrees a different routing architecture. If it were ever mounted inside this app, the two routes would collide and our adapter would call itself.
* **Demo gap (not changed):** our mock directory has `BIN-001`..`BIN-003`, not `IND-001`. A complaint filed against `IND-001` will show no bin card until `BIN_API_URL` points at her real API. Adding an `IND-001` sample row is a one-line optional change for Member 3 if the demo needs it before her API exists; it has **not** been made.
* The separate secrets stay separate: `BIN_API_KEY` (Member 3 reads bins) is not the device key and must not be reused for it.

### 4.2 Member 2 (`docs/member2/API_CONTRACT.md`, `c413107`)

When Member 1's backend asks for a truck for a full bin it sends `POST /api/dispatch/requests` with `source: "SMART_BIN"`, `source_id` = the bin id,
bin coordinates, `category: "OVERFLOWING_BIN"`, `priority` by fill level and optionally `estimated_quantity_kg`, using her own key `FLEET_MEMBER1_KEY` in `X-Integration-Key`.
Consequences for the hardware design:

| Contract fact | What it means for the bin |
|---|---|
| `source_id` is 1-64 characters and the idempotency key together with `source` | `IND-001` fits. Creating again for an open request returns the same request |
| `estimated_quantity_kg` must be **1-2000** if sent | a weight below 1 kg must be sent as 1 or left out; do not send 0. This bin holds at most a few kilograms, far below Member 2's default demo quantity (180 kg), so send the measured weight (at least 1) rather than a category default, or trucks with little free capacity are rejected for the wrong reason |
| For `SMART_BIN`, a request that is already **COLLECTED** creates a **new** request | a bin that still reads "critical" right after collection (the load cell has not caught up, or the surface still reads high) would raise a **second, duplicate** request. Member 1 needs a re-arm rule: only request on the transition into CRITICAL, only when no open request exists for the bin, and re-arm after the level has dropped below WARNING |
| Source key callers are refused once the truck is EN_ROUTE/ARRIVED (`409 REQUEST_IN_PROGRESS`) | irrelevant to the device; Member 1's backend must handle it if it cancels |
| No push for SMART_BIN; Member 1 polls `GET /api/dispatch/requests?source=SMART_BIN&source_id=IND-001` | open decision D4/C3 in her contract |

### 4.3 Member 1 (`feature/municipal-dashboard` @ `7d78353`, frontend only)

Her dashboard's sample bins have `id` (`IND-001`), `area`, `location`, `weight`, `capacity` (60), `fill`, `status` (Normal/Warning/Critical), `online`, `time`, `lat`, `lng`.
Mapping: `fill` = `fill_level_percent`, `weight` = `weight_kg`, `time` = time since the last reading, `online` = reading recent enough (section 4.7).
The sample shows Normal at 68 %, Warning at 76 %, Critical at 91 % and 96 %, which suggests thresholds near 75 and 90 (proposed, question 11).

**Capacity mismatch:** the sample capacity is **60 kg**, but the load cell will be **5 kg or 10 kg, rated for the platform and the bin as well as the waste**. The physical demo bin holds only a few kilograms of waste
(for example about 3 kg on a 5 kg cell or 8 kg on a 10 kg cell, with a light 1.5 kg platform and bin; see HARDWARE_SETUP.md 4.3). Its percentage must come from the ultrasonic fill level, never from `weight / 60`, and the
bin registry needs its **own** capacity per bin (`rated_kg` of the cell and the usable waste capacity), not a global 60 kg.

### 4.4 Other observations

* **Weight is not needed for the fill level**; the ultrasonic distance is. Weight is secondary information (and what Member 2 uses for `estimated_quantity_kg`).
* A bin whose lid is open or whose sensor is tilted can read "beyond empty"; the firmware flags that and does not send it.
* The device must never hold a Supabase service-role key, an anon key, `FLEET_MEMBER1_KEY`, `BIN_API_KEY`, `INTEGRATION_API_KEY` or `DISPATCH_API_KEY`. It holds exactly one **per-device ingestion key**, valid for that endpoint only. The example code refuses a key that looks like a JWT.

## 5. What the example firmware does with the network (all off by default)

| Setting (`config.h` / `secrets.h`) | Default | Effect |
|---|---|---|
| `ENABLE_TELEMETRY` | 0 | `telemetry.h` is not even compiled in; the device never touches Wi-Fi |
| `TELEMETRY_DRY_RUN` | 1 | with telemetry enabled, only prints "would POST …"; no HTTP request is made |
| `TELEMETRY_URL` | `"REPLACE_ME"` | an unapproved endpoint is refused |
| `TELEMETRY_DEVICE_KEY` | `"REPLACE_ME"` | a placeholder or a JWT-looking key is refused |
| `https://` | needs `TELEMETRY_ROOT_CA` | certificate checking can only be skipped by a deliberate lab switch (`TELEMETRY_ALLOW_INSECURE_TLS`) |
| `http://` | refused | unless the lab switch `TELEMETRY_ALLOW_PLAIN_HTTP` is set (the key would travel unencrypted) |

Behaviour when enabled and approved (proposed, not run): Wi-Fi connects without blocking and retries with backoff (5 s doubling to 60 s); NTP is started once connected;
unsent readings wait in a queue of 10 (the oldest is dropped when full, about 5 minutes at 30 s); at most one POST is attempted per loop
(5 s connect timeout and 5 s read timeout), so a dead server cannot freeze the sensors for long; `2xx` clears the reading, `4xx` (except 408 and 429) drops it with a loud message
(a retry could never succeed), anything else keeps it for the next attempt.

## 6. Questions for Vaishnavi (please answer; nothing is wired until you do)

**Endpoint and transport**
1. What is the **telemetry ingestion endpoint** (URL and path) and where will it run? Suggestion only: a path that cannot be confused with `GET /api/bins/{bin_id}`, for example `POST /api/telemetry/readings` with `bin_id` in the body, or `POST /api/bins/{bin_id}/readings`.
2. **HTTP method**: POST with a JSON body (the sketch is written for that). Does she want `PUT` or MQTT instead?
3. **HTTPS**: which certificate will the server present (so we can embed the right root certificate)? Is a lab-only plain HTTP server acceptable for the first bench test?

**Authentication and registration**
4. **Device authentication**: a per-device key in a header (proposed `X-Device-Key`), stored hashed on the server and revocable? Or a shared ingestion key for the demo? It must differ from `BIN_API_KEY` and `FLEET_MEMBER1_KEY`.
5. **Device registration**: how does `IND-001` get registered (a bin registry row with label, area, latitude, longitude, capacity, and the key)? Who issues and rotates the key? What happens to a reading from an unknown `bin_id`?
6. Who owns the **calibration**: the device (empty/full distances and the scale stored in its flash, the current design) or the server (device sends raw `distance_cm` and the server computes the fill level)? The payload carries both so either works.

**Data and validation**
7. **Database field names**: does she keep `fill_level_percent`, `weight_kg`, `distance_cm`, and store the device `timestamp` as `measured_at` and the receipt time as `received_at`? What are the table names (her own migration; note **005 and 006 are taken**, so a Member 1 migration needs the next free number and must not be applied to the shared project without the team)?
8. **Validation rules** (proposed): `bin_id` matches the registry; `fill_level_percent` integer 0-100; `weight_kg` from 0 up to the bin's own `rated_kg` in the registry (5 or 10 for this bin, **not** a global limit; a value above it is a fault, and the device itself refuses to send an overloaded reading); `distance_cm` 2-400; `timestamp` within ±5 minutes of the server clock or ignored; body smaller than 1 KB; unknown fields ignored or rejected?
9. **Response format**: proposed `201` or `202` with `{"status":"accepted","received_at":"…"}`; `401/403` bad key, `404` unknown bin, `422` invalid body with a machine-readable `code`; `429/5xx` meaning "try again". The firmware treats `2xx` as delivered and 4xx (except 408/429) as "never retry".
10. **Server-generated timestamps**: she should stamp `received_at` herself. Is the device `timestamp` advisory only? The device has no real-time clock; it uses NTP and sends `null` until it has synchronised. A reading queued during an outage and sent late will carry its own time (if known) or `null` (then `received_at` would be too new). Shall the device add an `age_s` or `seq` field, or discard readings older than the queue?

**Thresholds and states**
11. **Fill and weight thresholds**: proposed WARNING at ≥ 75 % and CRITICAL at ≥ 90 % (from her sample data). Does she want hysteresis (for example back to NORMAL below 70 %)? Is there a weight threshold at all? The cell will be 5 kg or 10 kg and the sample capacity is 60 kg, so if there is one it should be a **per-bin value** from the registry (proposed: weight is informational, and the dashboard flags only a reading at or above 90 % of the bin's `rated_kg` as a fault, never as "nearly full").
12. **Offline and stale readings**: proposed `online = false` when the newest reading is older than 3 × 30 s = 90 s; the dashboard shows the time since the last reading and never presents an old fill level as current; a bin that comes back is marked online again with a note. Does she agree?
13. **When is a truck requested** (CRITICAL on a fresh reading, N consecutive readings, manual by an officer) and what stops a duplicate request after a collection (re-arm rule, section 4.2)? Which `priority` for which fill level, and does she send `estimated_quantity_kg` (1-2000)?
14. Should a failing sensor be reported explicitly (an added `status` field such as `"HX711_TIMEOUT"`) or only by missing readings, as the sketch does now?

**Interface**
15. Which service reads the bin for the complaint page: confirm that her API runs **separately at `BIN_API_URL`** with header `X-Integration-Key`, and that `GET /api/bins/{bin_id}` returns `last_updated` (and `label`, `area`, `latitude`, `longitude`).
16. **Per-bin capacity in the registry**: will the bin registry hold `rated_kg` (the load cell, 5 or 10 for `IND-001`, to be confirmed after purchase) and the weight of the platform + bin, so that the server can validate weights and show the right capacity? I will give you the final values when the part is bought.
17. Data retention for 2880 readings a day per bin (keep the latest plus history for N days, or downsample)?
18. Does she want `IND-001` added to Member 3's mock directory until her API is available?

## 7. Remaining dependencies

| Dependency | Owner | Blocks |
|---|---|---|
| Components arrive and are assembled | team | everything physical |
| First **Verify/compile** of the sketch with the Arduino IDE (or `arduino-cli`), fixing whatever it reports | whoever opens it first | any claim that the firmware works |
| Physical tests (HARDWARE_SETUP section 9) and calibration | team | trusting any reading |
| Answers to section 6 | Vaishnavi | the telemetry code, the payload's final shape |
| Member 1 ingestion API, bin registry and `GET /api/bins/{bin_id}` as a separate service | Vaishnavi | sending real data, the complaint page's real bin card |
| Migrations 005 and 006 applied to the shared project | Luzain | Member 2 hosted integration (independent of the hardware) |
| Member 1's dispatch trigger with a duplicate-request rule | Vaishnavi + Luzain | SMART_BIN dispatch |

Member 3 needs nothing further from the hardware work. Optional, only if the demo needs it before her API exists: one sample `IND-001` entry in our mock bin directory (not done).

## 8. Two bins on one ESP32 (dual-bin firmware)

Approved by Luzain; written and **compiled, not run on a board**. Wiring and the build commands are in [HARDWARE_SETUP.md](HARDWARE_SETUP.md) section 12, the design in [DUAL_BIN_FIRMWARE_DESIGN.md](DUAL_BIN_FIRMWARE_DESIGN.md).

* **Backend: no change for the telemetry contract.** Two bins are two registrations (`IND-001`, `IND-002`), each with its own `rated_kg` (5 or 10), `capacity_kg`, distances and interval, and **two device keys**
  (`POST /api/smart-bins/{bin_id}/devices` for each). A key is valid for its own bin only: a reading sent with the other bin's key is answered **403 `BIN_MISMATCH`**; a revoked key is **401** and stops only that bin.
* **Same payload, same endpoint** (`POST /api/telemetry/readings`, header `X-Device-Key`): the format string of the dual sketch is byte for byte the single-bin one, one POST per bin per interval.
* **Weight-only and fill-only are valid payloads.** If the ultrasonic sensor fails, a bin sends `{"bin_id":"IND-001","weight_kg":3.21,"fill_level_percent":null,"distance_cm":null,"timestamp":null}`; if the load cell fails,
  `weight_kg` is `null` and the fill level and distance go. Neither is ever invented. With nothing usable no payload is built (the backend answers 422 `NO_MEASUREMENT` to an empty one). The backend keeps a
  separate "last weight" and "last fill" time per bin, and the automatic collection rules use only the signals that are fresh ([SMART_BIN_BACKEND.md](SMART_BIN_BACKEND.md)).
* **Weights are 0 and above.** The backend refuses a negative `weight_kg` (422). The dual sketch reports noise a little under zero (below 2 % of the rating) as `0.00` and withholds a clearly negative weight (it also flags it).
* **Nothing from an uncalibrated sensor.** Because a weight or fill level at the collection threshold creates a collection request, the dual sketch sends no weight until the bin is tared, scaled and its rating entered, and no fill level until `empty` and `full` are measured.
* **Per-bin queues and retries.** Ten readings per bin, oldest dropped first, readings older than 4 minutes dropped (the backend ignores device clocks more than 5 minutes off), at most 20 attempts per reading, a retry delay per bin
  of 2 s doubling to 30 s. `401`, `403` and other `4xx` (except 408 and 429) are dropped with a message naming the bin; network errors, 408, 429 and `5xx` are retried. One HTTP request per loop, alternating bins; Wi-Fi reconnects with backoff.
* **Two keys in `secrets.h`** (`TELEMETRY_DEVICE_KEY_A`, `TELEMETRY_DEVICE_KEY_B`), git-ignored, never in a tracked file; the sketch refuses to send if the keys are placeholders, JWT-looking or **identical**. Telemetry is off and dry-run by default.
* **Hosted and hardware verification: none.** The firmware tests read the sources and drive the backend code with a fake database; see [HOSTED_VERIFICATION_CHECKLIST.md](HOSTED_VERIFICATION_CHECKLIST.md).
