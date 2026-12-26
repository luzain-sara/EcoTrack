# Member 1 viva: smart bins, telemetry and the municipal dashboard

Written 2026-12-23. Answers are short on purpose and each points at the evidence. Where the honest answer is "not proven", it says so; examiners respect that more than a guess. Status words follow [MEMBER1_TRACEABILITY.md](MEMBER1_TRACEABILITY.md).

## A. What the system is

**1. In one minute, what does Member 1 build?**
A smart bin: an ESP32 reads an ultrasonic sensor (how full) and a load cell (how heavy) and posts readings to the backend. The backend validates and stores them, raises alerts (nearly full, overweight, offline), computes history and analytics, and can open a collection request for the fleet service. The municipal dashboard shows all of it to officials. One ESP32 can serve two bins.

**2. Why two sensors per bin?**
They answer different questions and fail in different ways. Fill level can read "full" for a bin holding light bulky waste; weight protects the load cell and tells how much waste is really there. Either alone is accepted by the backend, so one broken sensor does not blind the bin (`test_smartbins_telemetry.py`).

**3. How does the dashboard know whether it is showing real or demonstration data?**
Every section carries a label: LIVE, DEMO DATA or UNAVAILABLE. The two are never mixed in one section, and demonstration bins appear only while the smart bin service cannot be reached.

## B. Telemetry and security

**4. How does a device prove who it is?**
Each bin has its own key (`bdk_` plus 43 random characters) sent in `X-Device-Key`. Only a hash is stored; the key is shown once. Unknown, malformed and revoked keys all get the same 401, so an attacker learns nothing about which keys exist.

**5. What stops one bin writing another bin's data?**
The key belongs to one bin. A reading naming a different bin is refused (403 `BIN_MISMATCH`, or 422 first if the values do not fit that bin's rating) and nothing is stored. Tested with real firmware payloads.

**6. How are keys rotated?**
Issue a second key, put it on the device, then revoke the old one; a revoked key fails on its next request (`test_smartbins_telemetry.py`, rotation end to end).

**7. What about a flood of requests?**
Body size is capped, each key has a per-minute limit, and a second limit counts readings already stored for the bin, so it holds even with several API workers. Known limit: under truly simultaneous requests it can overshoot by the number in flight.

**8. What if the same reading is sent twice, or arrives late?**
A reading with a valid device time is deduplicated on (bin, time). A device time that cannot be parsed, or is too far from the server's clock (an unsynchronised ESP32), is **ignored, not refused**: the reading is accepted and stamped with its receive time. Such a reading, and one sent before the ESP32 has the clock, has no time to deduplicate on. The two-bin firmware therefore gives every reading an identity (`<random boot value>-<that bin's count>`, made once and resent unchanged on every retry; each bin counts separately; a restart changes the random part; no flash state). The backend can refuse a repeat of that identity, but only when `BIN_READING_ID_STORAGE` is on, and that needs an additive column that exists only as a **proposal with no migration number** (`docs/proposals/`); it is off by default and not applied anywhere. Until then, and for the single-bin sketch, such a retry is still stored twice (averages barely affected). Measured on a local PostgreSQL: 12 identical simultaneous retries store one row with the column and the flag, and twelve without.

## C. Alerts, offline and analytics

**9. When is an alert raised, and why not on every reading?**
On a transition: entering WARNING (75 %), CRITICAL (90 %), weight near the load cell's rating (90 %), or going offline. Hysteresis clears WARNING only below 70 %, so a reading bouncing around 75 does not flap. A bin that stays critical does not create an alert every 30 seconds.

**10. A bin loses power. Who notices?**
A bin is offline when its last reading is older than three reporting intervals. The status shown is computed from the last reading on every read. The alert itself is raised by a sweep, and since this verification pass an independent background watcher runs it every 60 seconds, so an alert appears with nobody looking at the dashboard.

**11. An official resolves an offline alert while the bin is still dead. Does it come back?**
No. One silence is one alert; a new alert needs the bin to report again and then go silent a second time (`test_smartbins_alerts.py`). Before this pass, the next dashboard poll reopened it.

**12. How big can the history get and what do you do about it?**
At 30 s a bin adds 2,880 rows a day. Analytics read at most 20,000 rows per bin; when a window holds more, they sample 24 equal time slices of the whole window, report the true count, and the dashboard says it is a sample. (The old code kept the oldest 20,000 rows, silently dropping the newest.) Retention is opt-in (`BIN_READING_RETENTION_DAYS`, minimum 30, off by default). A SQL aggregate or a daily roll-up table would remove the cap; it needs a migration, proposed, not written.

**13. Why a watcher inside the API process and not a cron job?**
It is the same pattern as the dispatch scheduler and needs no extra service. With several workers each runs it; the unique index keeps the alert idempotent, but it is not coordinated. `POST /sweep` exists for an external cron.

## D. Collection requests

**14. When does a bin ask for a truck?**
When fill or weight (as a share of the bin's capacity) reaches the collection threshold (default 90 %), a cycle opens. A request is sent to the fleet service only when `BIN_FLEET_URL` is set; it is empty by default.

**15. What is FOLLOW_UP_OPEN?**
The fleet service's refusal of a new request while an earlier collection of the same bin has follow-up work. Its `reason` decides: `OPEN_FOLLOW_UP` is temporary, so the request is held with the same key and retried on a backoff without using up attempts. A broken chain (`CHAIN_TOO_DEEP`, `CHAIN_MALFORMED`, or an unknown reason) cannot be fixed by waiting, so it is parked for an official. This follows Luzain's finalized migration 010.

**16. Has the automatic request ever reached a real truck?**
No. It ran against a fake of the fleet service and against Luzain's real routes driven in process. There has been no two-service run and no hosted run.

## E. Hardware

**17. Has the firmware run on a board?**
No. It compiles (default, telemetry dry run and two live-send variants; arduino-cli 1.6.1, esp32 core 4.0.0, HX711 0.7.0, no warnings) and its decision code passes a PC test. Nothing has been flashed or measured. Say "compiled and host-tested, not physically tested".

**18. What did the PC test actually find?**
A real bug: after about 24.8 days of uptime (`millis()` above 2^31) the telemetry queue would have stopped sending until `millis()` wrapped at 49.7 days. Fixed, with tests that fail on the old formula.

**19. How do the two bins avoid disturbing each other?**
One ping in the air at a time, at least 60 ms between pings of one sensor and 100 ms between bin A's last and bin B's first. Each bin has its own calibration, flash namespace, queue, key and retry clock. A silent sensor is probed only every 5 s, doubling to 60 s, so it cannot slow the other bin. Unproven on hardware: crosstalk and timing.

**20. Why a voltage divider on ECHO?**
The HC-SR04 echoes at 5 V and ESP32 pins tolerate 3.3 V. Two 1 kΩ-2 kΩ dividers, one per sensor, never shared. This is on paper; the junctions must be measured before connecting (HARDWARE_SETUP.md 12.11).

## F. Limits to state before the examiner finds them

* Nothing was run against the shared Supabase project or any hosted service; migrations 008 to 011 have not been applied to the shared project by us.
* PGlite is a single connection, so concurrency was run separately on a throwaway local PostgreSQL 17 (`supabase/tests/realpg`; threads, a psycopg adapter in place of PostgREST, never Supabase). It found a real lost update (an older reading overwriting the "last reading" time), which is fixed and guarded by a test that fails without the fix. Not covered: PostgREST, several processes, a hosted project. The per-device rate limit can still store up to 3 above its limit under 12 simultaneous requests (measured).
* No hardware test of any kind: accuracy, drift, range, power, waterproofing, mounting.
* Accessibility was checked with render tests and a headless browser, not a screen reader or a keyboard session.
* The fleet side is Luzain's finalized migration 010: tested locally (her routes in process, her SQL on a throwaway PostgreSQL), never as two live services or on a hosted project.
