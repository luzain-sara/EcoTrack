# Member 1 demonstration script: smart bins and the municipal dashboard (about 12 minutes)

Written 2026-12-23. Presenter: Vaishnavi (Member 1). Companion documents: [MEMBER1_TRACEABILITY.md](MEMBER1_TRACEABILITY.md) (what is proven and what is not), [MEMBER1_VIVA_QA.md](MEMBER1_VIVA_QA.md), and for the physical bins [HARDWARE_SETUP.md](HARDWARE_SETUP.md) section 12.11.

## 0. Choose the mode before you start, and say which one you are in

The dashboard labels every section **LIVE**, **DEMO DATA** or **UNAVAILABLE**. Whatever the screen says is what you may claim.

| Mode | When it applies | What the audience sees | What you may say |
|---|---|---|---|
| **A. Demonstration data** | the smart bin service cannot be reached, or migration 008 is not applied to the project the backend uses (today's state of the shared project) | the bins, alerts, trucks and analytics are fictional; each section shows **DEMO DATA** and the page says the service is unreachable | "This is the designed screen with illustrative data. Nothing here is a real bin." |
| **B. Live, no hardware** | the backend runs against a database that has migrations 008, 009 and 011 applied, and bins were registered by an official | real rows; readings come from whatever posts to `/api/telemetry/readings`, for example a script with a **test** device key | "These are real database rows. The readings were posted by a test script, not by a sensor." |
| **C. Live with the hardware** | mode B and the dual-bin ESP32 bench is working (all of [HARDWARE_SETUP.md](HARDWARE_SETUP.md) 12.11 steps done in private first) | readings from the two bins | only what the bench checklist (12.10) has recorded as passed |

At the time of writing neither B nor C has been done on a hosted project or on hardware. If you are asked, say so. Do not switch mode silently during the demo.

## 1. Before you start (10 minutes, not on stage)

1. Start the backend (`backend/`) and the frontend (`frontend/`) from the README, log in as an **admin** account (a citizen account cannot open `/municipal`).
2. Open `/municipal`. Read the labels at the top: they tell you the mode (section 0).
3. Mode B only: register two **test** bins `IND-001` (Indiranagar, `rated_kg` 5 or 10, `capacity_kg` as agreed) and `IND-002`, issue one key each (the key is shown once; keep it off the screen), and post a first reading for each with your script. Keep `BIN_FLEET_URL` **empty** unless the fleet service is deliberately part of the demo.
4. Mode C only: finish the bench checks first. Never demonstrate a step you have not rehearsed with the same cable and Wi-Fi.
5. Use a window 1280 px wide for the main run; keep a phone or a 390 px window ready for the responsive moment.

## 2. The run

| Min | Screen | Do | Say | Check on screen |
|---|---|---|---|---|
| 0-1 | **Overview** | point at the source labels, then the stat cards | "Every number here says whether it is live or demonstration data. The two are never mixed in one section." | labels present; in mode B the totals match the registry |
| 1-3 | **Smart Bins** | search `IND`, filter by area and by status, open the weight and fill columns | "Each bin reports two things: how full (ultrasonic) and how heavy (load cell). They fail independently." | search narrows rows; a bin that never reported shows **No data**, a silent one shows **Offline** with its last-seen time; the two are different |
| 3-4 | **City Map** | change the status filter, include **Offline** and **No data** | "A bin with no reading is not drawn as normal." | markers colour by status; filter options include Offline and No data when live |
| 4-6 | **Collection Alerts** | resolve one alert, reload the page, wait one refresh (15 s) | "An official's resolution is saved. It survives a refresh, and a still-silent bin does not raise the same alert again until it has recovered and gone silent a second time." | the resolved alert is still resolved after reload; open count drops by one |
| 6-7 | **Collection Alerts**, mode B | post a reading with fill above 90 % for a test bin | "Crossing the collection threshold opens a collection cycle. The request to the fleet service is sent only if the integration is switched on; today it is off, so the cycle is recorded and shown, nothing is sent." | alert appears; the cycle shows its state; **Retry now** is hidden while the integration is off (Cancel remains) |
| 7-8 | **Truck Overview**, **Citizen Complaints**, **Collection History** | open each | "These belong to Luzain's and Rachana's modules; the dashboard only displays them. The label says whether they are live." | each section carries its own LIVE or DEMO DATA label |
| 8-9 | **Analytics** | change the reporting period to the longest | "For a long window we count the readings and sample the whole window; the page tells you when it is a sample." | a note appears when the window is sampled; none for a short window |
| 9-10 | **Settings** | open it, point at the System status card | "The status card reports what the smart bin service actually answered: Operational, Degraded when it shows last known data, Demonstration when it cannot be reached. The profile and notification switches here belong to this browser session only; they are not saved to the account." | card matches the mode from section 0; the page says preferences are session-only |
| 10-11 | **Failure on purpose** (mode B) | stop the backend for 20 seconds, then start it | "We keep the last known readings and say they may be out of date. We do not blank the page and we do not pretend it is current." | warning "The bins could not be refreshed, so the last known readings are shown and may be out of date."; data stays |
| 11-12 | **Responsive** | narrow the window to 390 px, open the menu button | "Same sections, one column, the menu becomes a button." | no horizontal scrollbar; the menu button has a label |

## 3. If something goes wrong

| Symptom | Likely cause | What to do |
|---|---|---|
| Every section says DEMO DATA | backend unreachable or migration 008 not applied | say "we are in demonstration mode", continue with the designed screens; do not claim live data |
| `/municipal` redirects to login | not an admin | log in as the admin account |
| A reading is rejected with 401 | wrong or revoked key | check the key belongs to that bin; keys are shown once at creation, issue a new one |
| A reading is rejected with 422 | a value outside the allowed ranges, or no measurement at all | the message names the field |
| 429 on a reading | more than the per-minute limit for that bin | wait the `Retry-After` seconds |
| Alert did not appear | thresholds are WARNING at 75 %, CRITICAL at 90 %, cleared below 70 %; the offline alert needs about three reporting intervals | check the numbers, wait one background pass (up to 60 s) |
| The fleet request is not sent | the integration URL is empty on purpose | that is the designed default; say so |

## 4. What not to claim

* That any bin was measured physically or that the firmware has run on a board, unless the bench checklist (HARDWARE_SETUP.md 12.10) says so with a date.
* That any of this ran against the shared Supabase project, a deployed API or Luzain's deployed fleet service. It did not.
* That the automatic collection request reaches a truck. It is off by default and unproven end to end.
* Weight accuracy, drift with temperature, outdoor ultrasonic range, power draw and waterproofing: none was measured.

## 5. After the demo

Revoke any test device key you issued (`DELETE /api/smart-bins/{bin_id}/devices/{device_id}`), deactivate the test bins, and make sure no `secrets.h` or key was committed or pasted into a chat.
