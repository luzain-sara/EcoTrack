# Hosted verification checklist: smart bin backend

**Status: NOT RUN.** Every step below is a plan. Nothing in the Member 1 backend has been run against the shared Supabase project, a deployed
service, or a device. The numbers in [TEAM_INTEGRATION_CHECKLIST.md](TEAM_INTEGRATION_CHECKLIST.md) are LOCAL (fakes and PGlite).

Run it only when **Luzain has confirmed** that migrations 006, 007, 005, 008, 009, 010 and 011 are applied, in that order (she coordinates the shared project; run the read-only preflight in the header of 011 first). Use fictional,
clearly labelled test data and record each result in the last column.

## Rules for the run
* Test bin id **`ZZ-TEST-001`**, label "Hosted verification, delete me", area "TEST". Never use `IND-001` until the real device is ready.
* Keep secrets in shell variables; never paste a token, admin key or device key into a document, ticket or chat. The device key is shown once.
* There is no delete endpoint: at the end, deactivate the bin and revoke its key (step 12). Test readings and alerts remain as history; agree with
  Luzain whether she removes them with SQL.
* Do not enable `BIN_API_URL` on the shared main API for this run: use a throwaway local or staging instance for step 9 (see below).

```bash
API=https://<main-api-host>            # the deployed main API (or http://localhost:8000 pointed at a NON-shared dev project)
BINSVC=https://<bin-service-host>      # the separate bin service (port 8100 locally)
# ADMIN_TOKEN: log in as an administrator in the browser and copy the access token from the session, or use the app's own login call.
# CITIZEN_TOKEN: the same for a citizen test account.
```

## Checklist

| # | Area | Do | Expect | Result |
|---|---|---|---|---|
| 0 | Preconditions | Luzain confirms 005, 006, 007, 008, 009 applied; `GET $API/health` | 200 healthy | |
| 1 | Authorization on the admin API | `GET $API/api/smart-bins` with no token; with `CITIZEN_TOKEN`; with `ADMIN_TOKEN` | 401; 403; 200 `{"items":[],"total":0,...}` (an empty list proves the tables exist). A 502 means 008 is missing | |
| 2 | Register a bin | `POST $API/api/smart-bins` as admin: `{"bin_id":"ZZ-TEST-001","label":"Hosted verification, delete me","area":"TEST","latitude":12.9716,"longitude":77.6412,"capacity_kg":40,"rated_kg":10}`; repeat the same call | 201; second call 409 `BIN_EXISTS`. A body with `warning_percent` 95 and `critical_percent` 90 is 422 `INVALID_CONFIGURATION` | |
| 3 | Issue a device key | `POST $API/api/smart-bins/ZZ-TEST-001/devices`; save `device_key` in `DEVICE_KEY`. `GET .../devices` | 201 with `device_key` starting `bdk_`; the list shows only the prefix, never the key | |
| 4 | Device authentication | `POST $API/api/telemetry/readings` with: no `X-Device-Key`; a wrong key; the right key but `"bin_id":"OTHER-1"` | 401 `INVALID_DEVICE_KEY`; 401 (same answer); 403 `BIN_MISMATCH` | |
| 5 | Ingestion and validation | with the right key: `{"bin_id":"ZZ-TEST-001","weight_kg":3.2,"fill_level_percent":40,"distance_cm":30}`; the same body again with a `timestamp` within 5 minutes of now, twice; `{"bin_id":"ZZ-TEST-001"}`; `"fill_level_percent":120`; `"weight_kg":99`; an unknown field; a body over 2 KB; non-JSON | 201 accepted; first 201, second 200 duplicate (duplicates are only detected when a usable `timestamp` is sent); 422 `NO_MEASUREMENT`; 422 `OUT_OF_RANGE`; 422 `WEIGHT_ABOVE_RATING`; 422 `UNKNOWN_FIELD`; 413; 400 `INVALID_JSON`. Rows in `smart_bin_readings` only for the accepted ones | |
| 6 | Thresholds and alerts | send fill 76, then 91, then 68 (pause a few seconds between) | 76: `FILL_WARNING` opened; 91: the warning is closed (`AUTO`) and `FILL_CRITICAL` opened; 68: the critical alert is resolved (`AUTO`). Sending 91 twice in a row opens **one** alert | |
| 7 | Alert resolution persists | send 91 (a new critical alert); `GET $API/api/smart-bins/alerts?status=OPEN`; `POST .../alerts/{id}/resolve` twice; re-list; open the dashboard in a second browser | 200 both times (idempotent); the alert is `RESOLVED` / `MANUAL` in both browsers and after reload; sending 91 once more does **not** re-open it; the audit log has a `smart_bin` entry | |
| 8 | Offline detection | stop sending; wait more than 90 s; `GET $API/api/smart-bins/ZZ-TEST-001`; then send one reading | `status` OFFLINE, `stale` true, last values kept, an `OFFLINE` alert opened, stamped about 90 s after the last reading; after the new reading the alert is resolved and the status is back to a level | |
| 9 | Bin lookup (Member 3's contract) | start the **separate** bin service with `BIN_API_KEY` set; `GET $BINSVC/api/bins/ZZ-TEST-001` with `X-Integration-Key`; with a wrong key; with no key configured on the service; an unknown id | 200 with `bin_id, label, area, latitude, longitude, fill_level_percent, weight_kg, last_updated`; 401; 503 `KEY_NOT_CONFIGURED`; 404 `BIN_NOT_FOUND`. Then, **on a throwaway or staging main API only**, set `BIN_API_URL`/`BIN_API_KEY` and file a complaint with bin id `ZZ-TEST-001`: its review page should show the real bin card instead of `MOCK DATA` | |
| 10 | History and analytics | `GET .../ZZ-TEST-001/readings?hours=1`; `...&bucket_minutes=5`; `GET $API/api/smart-bins/analytics?days=7` | readings newest first; buckets averaged; analytics counts the test bin, availability below 100 after the offline gap | |
| 11 | Dashboard connectivity | sign in as an admin; open `/municipal`; each of Smart Bins, City Map, Collection Alerts, Overview, Analytics. Resolve an alert in the UI. Stop the bin service/API or block `/api/smart-bins` in the browser tools. Sign in as a citizen and open `/municipal` | labels read "LIVE · ... (smart bin service)"; the test bin appears on table and map with correct status; Resolve persists after reload; with the service blocked the labels change to "DEMO DATA ... unreachable" and a red note shows the error; the citizen gets "You do not have permission" and no request to `/api/smart-bins` | |
| 12 | Revoke and clean up | `DELETE $API/api/smart-bins/ZZ-TEST-001/devices/{id}`; send a reading with the revoked key; `PATCH` the bin `{"is_active":false}` | 200 (twice is fine); the reading gets 401; the bin's open alerts are auto-resolved; further readings for it get 403 `BIN_INACTIVE` if a new key were issued | |
| 13 | Rate limit | 70 valid requests within a minute from one key | the first 60 accepted, then 429 with `Retry-After` (per process; with several workers the limit is per worker) | |
| 14 | Member 2 regression | Luzain's own hosted checks for 005-007 (cancellation guard, quote guard, callback recovery) and `m3_contract_check.py`, run **after** 008 is applied | unchanged results. 008 touches none of her objects | |
| 15 | Member 3 regression | file, verify, dispatch and cancel a complaint (fictional); resolve through the callback | unchanged behaviour; the complaint page still loads when the bin service is down | |

## Collection and dispatch checks (migrations 009 and 011 and a Member 2 instance): none done

Preconditions: 008, 009 **and 011** applied (the backend writes the columns of all three; 011 is the follow-up hold and the official-quantity attribution, and it is not applied anywhere yet); a **non-production** Member 2 instance reachable at `FLEET_URL` with `FLEET_MEMBER1_KEY` issued and the `bins` scope; the bin backend started with `BIN_FLEET_URL=$FLEET_URL`
and the key in its own environment only. Use the test bin `ZZ-TEST-001` (`capacity_kg` 40, `rated_kg` 10). Never set `BIN_FLEET_URL` on a shared or production configuration for this run. The fleet officer approves every truck by hand; this code never does.

| # | Do | Expect | Result |
|---|---|---|---|
| D1 | With `BIN_FLEET_URL` empty: send weight 36 kg (90 % of 40) | a cycle `ZZ-TEST-001-C1` appears in `GET /api/smart-bins/collections` with stage `INTEGRATION_OFF`; nothing reaches the fleet | |
| D2 | Set `BIN_FLEET_URL`, restart; run `POST /api/smart-bins/collections/run` | the cycle is sent: fleet request id `DR-...`, stage `PENDING_APPROVAL` (or `NO_TRUCK`), quantity 36 kg, `source SMART_BIN`, `source_id ZZ-TEST-001`, `reference` the cycle key | |
| D3 | Send more readings at or over the threshold | no second cycle, no second fleet request | |
| D4 | A fill-only reading (weight null, fill 95) on a bin with no recent weight | stage `AWAITING_WEIGHT`, nothing sent; send a valid weight: the cycle is sent | |
| D5 | Stop the fleet instance, trigger a cycle, restart the **bin backend** while it is down, start the fleet | the cycle survives the restart and is sent with the **same** body (compare reference and quantity); attempts and delays follow 30 s doubling | |
| D6 | The fleet approves a truck, the driver starts, then completes with a leftover | the dashboard shows `ASSIGNED`, `EN_ROUTE`, then `COLLECTED`; note whether the leftover (a `DRIVER_ASSISTANCE` child) is visible to the key (expect: not) | |
| D7 | After collection keep sending readings above 70 % for 10 minutes | no new cycle; the closed cycle is flagged "collected but still reports full" | |
| D8 | Send readings below 70 %, then at 90 % again | a new cycle `-C2` is created | |
| D9 | Cancel a cycle before the truck is en route (dashboard, with a reason); then try again once en route | the first cancel is accepted and the fleet request is `CANCELLED`; the second answers 409 `REQUEST_IN_PROGRESS` and the cycle stays open | |
| D10 | Fleet answers `NO_TRUCK_AVAILABLE` | an outcome, not an error: the cycle stays open and says "No truck available"; no retry storm | |
| D11 | A wrong `FLEET_MEMBER1_KEY` | 401/403 from the fleet; the cycle goes to `SEND_FAILED` with the fleet's code only; **Retry** works after the key is fixed | |
| D12 | Two bin-backend workers (or two `collections/run` calls at once) with one due cycle | exactly **one** fleet request (the lease and the unique indexes); the multi-connection race that PGlite cannot prove | |
| D13 | Kill the connection after the fleet accepted a request but before the reply is stored; then collect it before the retry | the retry **lists the bin's requests first** and adopts the one whose `reference` is the cycle key (also when it is `COLLECTED`): still one request, the cycle closes `COLLECTED`; check the fleet returns `reference` on the list and on the POST answer | |
| D14 | Quantity limits at the fleet: a cycle of 0.01 kg and of 2000 kg are accepted; the code never sends 0, a negative value or more than 2000; the quantity is always the bin's net weight (no field to type one) | as stated | |
| D17 | After `COLLECTED` (with a driver leftover): readings below 70 % for the bin | no new cycle, the dashboard shows "Awaiting re-arm"; tick the confirmation and press **Re-arm bin**: the bin re-arms only if its sensors are below 70 % at that moment | |
| D18 | Two bin-backend processes sharing one database, a pass of many due cycles with a slow fleet | one fleet request per cycle, no cycle sent twice after a failed attempt (backoff respected), leases never shorter than the pass of one cycle | |
| D15 | Citizen and driver tokens on every `/api/smart-bins/collection*` route; a device key on them | 403/401; the dashboard panel is admin only | |
| D16 | `/municipal` Smart Bins in a browser: panel, Retry, Cancel with a reason, manual request, integration-off note; Overview and City Map unchanged | as described in SMART_BIN_BACKEND.md 11.11; no demo data presented as live | |
| D19 | (needs migration 010) With an earlier collection of the test bin **COLLECTED with leftover** and its child `DRIVER_ASSISTANCE` request still open, trigger the next cycle | the fleet answers **409 `FOLLOW_UP_OPEN`** (record the exact status, code and body); the cycle shows "Waiting for earlier follow-up work to close", is **not** `FAILED`, `attempts` stays 0, `follow_up_checks` counts up, delays follow 30 s doubling to 15 min | |
| D20 | Restart the **bin backend** while the cycle is held; then close the child request in the fleet dashboard | after the restart the hold is still shown with its original `follow_up_blocked_since`; at the next due time the **same** payload and reference are sent once, one fleet request exists, the cycle continues as `PENDING_APPROVAL`; `follow_up_checks` and `follow_up_blocked_since` stay as history | |
| D21 | On a bin with no valid weight (load cell unplugged or stale) enter a measured quantity: 12.345 kg, tick "I measured this quantity", with a note | cycle sent with **12.35** kg, source `OFFICIAL`, who and when recorded, an audit entry; a second entry is refused; with a valid sensor weight present the same action answers 409 `SENSOR_WEIGHT_AVAILABLE`; 0, 0.009, 2000.01, text and a missing confirmation are refused with 422 | |
| D22 | While a cycle is held, cancel it from the dashboard; keep the block open, then close it | the cycle is `CANCELLED`, nothing is ever sent for it, no fleet request appears for its reference; a later cycle gets its own key | |
| D23 | Two bin-backend processes against one database, a held cycle, both passes at the same due time | exactly one asks the fleet (one `FOLLOW_UP_OPEN` answer in the fleet log), the other reports busy | |
| D24 | (needs 010) A cycle whose request is already `COLLECTED` or `CANCELLED` in the fleet, then the cycle is held and retried | the cycle is adopted and closed as that status; **no** second request, and the cancelled request is **not** re-opened | |

**Before any hosted SMART_BIN run**: migrations applied as above, `FLEET_MEMBER1_KEY` issued, and one backend worker with `CALLBACK_TIMEOUT_SECONDS=20` on the fleet service for the live phase (her recommendation). Keep `BIN_FLEET_URL` empty until then.

| # | Do | Expect | Result |
|---|---|---|---|
| D25 | A bin with an open follow-up: press **Confirm and re-arm** | refused (409 `FOLLOW_UP_OPEN_REMAINS`) with the counts; accepted after the child is closed | |
| D26 | A live request for the bin created by hand in the fleet, then a new cycle | 409 `ACTIVE_REQUEST_EXISTS`; our cycle is parked, the other request is unchanged | |

## Device checks (physical hardware): a separate list, none done

These need the real board and are **not** covered by anything above. See [HARDWARE_SETUP.md](HARDWARE_SETUP.md) section 9 for the full checklist.

| # | Do | Expect |
|---|---|---|
| H1 | Verify (compile) the sketch in the Arduino IDE | no errors; record core and library versions |
| H2 | Upload with telemetry **off**; serial `help`, `show` | banner and commands answer |
| H3 | Wiring, divider and rail voltages measured (HARDWARE_SETUP section 3) | 3.3 V on ECHO junction, no 5 V on any GPIO |
| H4 | `rated`, `tarekg`, `tare`, `cal`, `empty`, `full`, `interval 30`, `save` | readings within the stated tolerances |
| H5 | Dry run: `ENABLE_TELEMETRY 1`, `TELEMETRY_DRY_RUN 1` | the printed JSON matches the contract field for field |
| H6 | Real send to a **test** bin with a **test** key and the host's root CA | server answers 201; the reading appears on the dashboard |
| H7 | Unplug Wi-Fi for 2 minutes and restore | the queued readings are delivered (duplicates answered 200), the OFFLINE alert opened and resolved |
| H8 | Revoke the key on the server | the device logs the 401 message and stops sending; the real key is re-issued afterwards |

Record the date, who ran it, the commit, and the result of every row. A row that was not run stays blank; it is never marked passed.

### Two-bin device checks (dual-bin firmware, `hardware/esp32_dual_bin/`): none done

The whole firmware is **uncompiled**. See [HARDWARE_SETUP.md](HARDWARE_SETUP.md) section 12.10 for T1 to T14; the server-side items are below.

| # | Do | Expect |
|---|---|---|
| H9 | Register two test bins (5 kg and 10 kg), issue two keys, dry run with telemetry on | two payloads with their own `bin_id`; the sketch refuses identical keys |
| H10 | Real send of both bins to **test** bins with **test** keys | both appear with independent values and alerts |
| H11 | Send bin B's reading with bin A's key (test setup only) | 403 `BIN_MISMATCH` |
| H12 | Unplug the ultrasonic of one bin | that bin keeps sending its weight (`fill_level_percent` null); a weight-threshold cycle can still open; the other bin is unaffected |
| H13 | Unplug the load cell of one bin | that bin keeps sending its fill level; a cycle waits in `AWAITING_WEIGHT` until a valid weight returns (an official may meanwhile enter a quantity they measured, D21; nothing is ever defaulted) |
| H14 | Revoke one bin's key | that bin gets 401 and stops; the other keeps reporting |
