# Two-bin hardware: final assembly checklist

One ESP32 reading **two** bins (`IND-001` = bin A, `IND-002` = bin B), each with its own HC-SR04 and its own load cell + HX711. Work through it top to bottom and
**tick a box only when you have done and seen it**. Nothing below has been done on real hardware: no board was connected while this was written, nothing was flashed.

This page is the single ordered procedure. The reasons, the single-bin background and the long troubleshooting table are in
[HARDWARE_SETUP.md](HARDWARE_SETUP.md) (sections 3, 4, 7, 10 and 12), the telemetry contract in [HARDWARE_INTEGRATION.md](HARDWARE_INTEGRATION.md).

## 0. What has and has not been verified (read first)

| | Status |
|---|---|
| Firmware **compiles** (arduino-cli 1.6.1, `esp32:esp32` 4.0.0, HX711 0.7.0 by bogde, `--warnings all`, 0 warnings, 2026-12-23, after the reading-identity change) | **Yes**, five variants below |
| Decision logic **host-tested** on a PC (C++11 and C++17, `-Wall -Wextra -Wpedantic`) and the firmware's real payload bytes accepted by the real backend routes (fake database) | **Yes** |
| Uploaded to a board, wired, calibrated, measured, Wi-Fi tested, sent to any server | **No. None of it.** Every box in sections 3 to 10 is unticked |

| Variant (built from the committed sources) | Program size | SHA-256 of `*.ino.bin` (first 16 hex) | Contains |
|---|---|---|---|
| single-bin sketch, unchanged | 349 KB | `af8f04adf20f3131` | the old one-bin sketch (rollback target) |
| **dual, default (flash this first)** | 352 662 B (26 %) | `9695ed6f994fbad3` | no Wi-Fi, no HTTP, no URL, no key (checked by scanning the binary) |
| dual, telemetry **dry run** | 1 009 122 B (76 %) | `94168c825e9418af` | Wi-Fi + NTP + payload printing; the send path is optimised out; no URL or key |
| dual, live, plain `http://` lab variant (placeholders only) | 1 131 537 B (86 %) | `3d542a23d72e1707` | compile check only, **fake** keys and SSID |
| dual, live, `https://` variant (placeholders only) | 1 131 661 B (86 %) | `936cfd1eeb97eb32` | compile check only, **fake** keys and SSID |

The hashes identify these builds; another machine, path or tool version can give a different hash for the same source. Rebuild on your own computer and keep your own.

## 1. Components and quantities

- [ ] ESP32 DevKit V1 (ESP-WROOM-32): **1**
- [ ] HC-SR04 ultrasonic sensor, **5 V type**: **2** (if they say HC-SR04P / "3.3 V", see section 2: no dividers, and both must be the same type)
- [ ] Full-bridge 4-wire bar load cell, **5 kg or 10 kg, chosen per bin** (the two may differ): **2**
- [ ] HX711 amplifier module: **2**
- [ ] 1 kΩ resistor: **2** (one per ECHO divider, upper) and 2 kΩ resistor: **2** (lower). Buy a few spares
- [ ] Bin with a lid that can carry a sensor: **2**; platform board per bin (3-5 mm plywood or acrylic, larger than the bin foot): **2**; base board per bin: **2**
- [ ] Load cell mounting plates **4**, spacers 5-10 mm **4** (two per cell), screws and nuts **2 sets** (check thread size against the cell), overload stop (bolt or block) **2**
- [ ] Breadboard, 830 points (or two) **1**; jumper wires, about 24 used (male-male, male-female): **1 kit**
- [ ] 5 V supply, **at least 1 A** (2 A gives margin), and a **USB data cable** (not charge-only) that fits the board: **1 each**
- [ ] Tools you need: **multimeter**, kitchen scale (1-5 g), tape measure, **known masses** (5 kg cell: about 1-3 kg; 10 kg cell: about 2-6 kg; three different values), soldering iron if the modules have no headers, cable ties
- [ ] Optional: 100 nF + 10 µF capacitors across each HX711's 3V3 and GND (only if the weight jitters while Wi-Fi is on)

## 2. Voltage protection (do this before anything is plugged in)

The ESP32's pins are **3.3 V only and not 5 V tolerant**. Three places can put 5 V on a pin; each has a guard.

| Risk | Guard | Check, with a multimeter, **before** the ESP32 is connected |
|---|---|---|
| HC-SR04 ECHO is a **5 V** pulse | its **own** divider per sensor: **1 kΩ in series** with ECHO, **2 kΩ to GND**, junction to the GPIO | power only the sensor from 5 V and ping; the junction reads about **3.3 V** (never above 3.6 V). Expected: 5 V × 2/3 = 3.33 V |
| HX711 DOUT swings to the HX711's own supply | power each HX711 from **3V3**, never 5 V | 3.3 V on the HX711 VCC pin |
| Two supplies fighting | power the ESP32 from **one** source: the USB socket **or** VIN, never both | disconnect USB while the supply is on VIN |

- [ ] Each divider tested alone: bin A junction ____ V, bin B junction ____ V (expected about 3.3)
- [ ] 1 kΩ is the **series** resistor and 2 kΩ goes to ground (swapped, the pin sees 1.67 V and may read LOW)
- [ ] **Two separate dividers.** The two ECHO lines are never joined and never share a resistor
- [ ] Every GND is common: ESP32, both HC-SR04, both HX711, both dividers, the supply
- [ ] 3V3 is used only for the two HX711 boards; VIN (5 V) only for the two HC-SR04 VCC pins
- [ ] If a sensor is a 3.3 V part (HC-SR04P): power it from **3V3**, connect ECHO **directly**, omit its divider
- [ ] All wiring done with USB and supply **unplugged**; static discharge: touch grounded metal before handling the boards
- [ ] Never connect a 5 V signal, the supply's 5 V rail or a load cell wire to any GPIO

## 3. Wiring, exactly

Bin A keeps the single-bin pins, so a board wired for one bin stays correct and bin B is purely additive. Pins are fixed in `config.h` and checked at compile time
(eight different pins; outputs only where the pin can drive; no boot, flash or serial pins).

| Bin | Signal | ESP32 GPIO | Wire to | Note |
|---|---|---|---|---|
| A | HC-SR04 TRIG | **25** | sensor A TRIG | output; 3.3 V is enough to trigger |
| A | HC-SR04 ECHO | **26** | junction of divider A (1 kΩ from ECHO, 2 kΩ to GND) | never directly |
| A | HX711 DT | **32** | HX711 A DT/DOUT | |
| A | HX711 SCK | **33** | HX711 A SCK | |
| B | HC-SR04 TRIG | **27** | sensor B TRIG | |
| B | HC-SR04 ECHO | **34** | junction of divider B (its **own** 1 kΩ + 2 kΩ) | GPIO 34 is **input-only**: ECHO is an input, so this is right |
| B | HX711 DT | **35** | HX711 B DT/DOUT | input-only pin: DT is an input, so this is right |
| B | HX711 SCK | **16** | HX711 B SCK | an output: it must not be 34-39 |

| Power / ground | From | To |
|---|---|---|
| 5 V | ESP32 **VIN** | HC-SR04 A VCC and HC-SR04 B VCC |
| 3.3 V | ESP32 **3V3** | HX711 A VCC and HX711 B VCC |
| GND | ESP32 **GND** | common rail: HC-SR04 A and B GND, HX711 A and B GND, both dividers' 2 kΩ |

Load cell to HX711 (each bin): the **manufacturer's diagram of your cell wins**. A common colour code is red = E+, black = E-, green = A+, white = A-; colours
are not standardised. Leave the HX711's B+/B- open. A shield wire stays unconnected at the HX711. Swapping A+ and A- only makes the weight read negative
when loaded (calibration detects it and warns), but fix it.

```
 HC-SR04 A ECHO ──[ 1 kΩ ]──┬── GPIO 26          HC-SR04 B ECHO ──[ 1 kΩ ]──┬── GPIO 34
                            [ 2 kΩ ]                                         [ 2 kΩ ]
                             GND                                              GND
```

- [ ] Wiring checked against the table by a second person, wire by wire
- [ ] No GPIO 0, 2, 12, 15 (boot), 6-11 (flash), 1, 3 (serial) used
- [ ] Wire only **bin A first** for the first power-up if you prefer; bin B is additive

## 4. Load cell mounting (each bin, never both bins on one cell)

- [ ] Fixed end screwed to the **base** through spacer A; the free end carries the **platform** through spacer B; the free end does not touch the base and the platform does not touch the fixed end
- [ ] Force arrow on the cell points in the direction of the load; screws do not bottom out in the strain-gauge area and are not over-tightened (small bar cells are fragile: M4/M5 holes, check the length)
- [ ] The cable has a loose loop and never carries the load; the four wires stay together and away from the trigger line
- [ ] **Overload stop** fitted: the platform can move about 1-2 mm down before it rests on the base
- [ ] The bin is centred over the free end; the two bins' platforms are mechanically independent; nothing leans on either
- [ ] Platform + empty bin **weighed on the kitchen scale**: A ____ kg, B ____ kg. Over half the rating means a 5 kg cell is the wrong choice (use the 10 kg cell or a lighter bin)
- [ ] Each ultrasonic sensor under its own lid, facing straight down, centred, away from walls, nothing within 5 cm of its face, "100 % full" defined at least 8 cm below it; the two beams do not cross
- [ ] Electronics in a box with cable glands, away from damp; a breadboard is for these first tests only
- [ ] The rating of each cell (printed on the part) recorded: A ____ kg, B ____ kg

## 5. Build and upload (the default build sends nothing)

```
arduino-cli core update-index
arduino-cli core install esp32:esp32
arduino-cli lib install HX711
arduino-cli compile --fqbn esp32:esp32:esp32 hardware/esp32_dual_bin
arduino-cli upload  --fqbn esp32:esp32:esp32 -p <your port> hardware/esp32_dual_bin
arduino-cli monitor -p <your port> -c baudrate=115200
```

`hardware/esp32_dual_bin/config.h` ships with `ENABLE_TELEMETRY 0` and `TELEMETRY_DRY_RUN 1`, `BIN_ID_A "IND-001"`, `BIN_ID_B "IND-002"`. No `secrets.h` is needed for this build
(copy `secrets.example.h` to `secrets.h` only for section 10: with `ENABLE_TELEMETRY 1` the sketch does not compile without that file). Serial monitor: **115200 baud, line ending "Newline"**.

- [ ] Versions noted: arduino-cli ____, esp32 core ____, HX711 library ____
- [ ] Compile passes on **your** machine; upload passes (hold **BOOT** while "Connecting…" if it hangs)
- [ ] The monitor shows the banner `EcoTrack smart bins - DUAL BIN sketch 0.2.0-dual-bin` and `STATUS: compiled but not physically tested yet. Bins IND-001 (A) and IND-002 (B)`
- [ ] Both bins print a calibration block; with nothing calibrated, each says its rating, tare and scale are not set, and a bin whose rating was never entered sends **no weight**
- [ ] A missing HX711 prints `HX711 A/B is not answering yet…` and the sketch keeps running (the other bin is unaffected)
- [ ] To go back to one bin: flash `hardware/esp32_sensor_test/` again (its saved data is never touched by this sketch)

## 6. Serial monitor commands (per bin; every command names its bin)

`a …` is bin A, `b …` is bin B. A command without `a` or `b` is refused and changes nothing. `all` works only for `show`, `save`, `raw`, `interval`.

| Command | What it does |
|---|---|
| `help` | list the commands |
| `a show` / `b show` / `all show` | print that bin's rating, tare, scale, distances, interval and sensor state |
| `a rated 5` / `b rated 10` | the capacity printed on **that** bin's load cell (5 to 10 kg). **Do this first**; until then that bin sends no weight |
| `a tarekg 1.5` | weight of platform + bin on the kitchen scale (counts against the rating; warns above half the rating) |
| `a tare` | the platform with its (empty) bin on it, still: stores the zero (16 samples) |
| `a cal 2.0` | a known mass (kg) on the platform: stores counts per kg; refuses a mass that, with platform and bin, exceeds the rating, and one that moves the reading by under 2000 counts |
| `a empty` / `a empty 58.5` | bin empty, lid on: measure (or type the tape-measure value in cm) |
| `a full` / `a full 10` | the board held at the depth that counts as 100 %: measure (or type cm). Must be at least 5 cm less than `empty` |
| `a interval 30` | seconds between reports of that bin (5 to 3600, default 30) |
| `save` / `a save` / `b save` | keep the values across power cycles (flash namespace `bin0` for A, `bin1` for B) |
| `a reset` / `b reset` | forget that bin's saved values only |
| `a raw` / `b raw` / `all raw` | show or hide the raw HX711 counts |
| `a test` / `b test` | one slow verbose reading of that bin's sensors |

## 7. Independent tare and calibration (bin A first, then bin B)

Let the electronics run about **10 minutes** first. Calibrate **one bin at a time**, with the other bin's platform empty and still. Bin A and bin B keep separate values;
a `b …` command can never change A.

Per bin (replace `a` by `b` for the second bin; the two ratings may differ):
1. [ ] `a rated 5` (or `10`: the number printed on A's cell)
2. [ ] `a tarekg <kg>` with the value from section 4
3. [ ] Empty bin centred on its platform, nothing else touching it: `a tare`
4. [ ] A known mass, centred, 20-80 % of the rating **and** mass + platform + bin below the rating: `a cal 2.0` (the real value)
5. [ ] Check with a second and third mass: `a show` / the live line's `weight=` is within **±1 % of the rating** (5 kg cell: ±50 g; 10 kg cell: ±100 g). Worse: fix the mounting (section 4) before recalibrating
6. [ ] Position test: the same mass moved around the platform changes the reading by under about 2 % of the mass
7. [ ] Remove the mass: the weight returns to about 0.00 (a little below zero is normal and is sent as `0.00`)
8. [ ] `a empty` (bin empty, lid on) or `a empty <cm>`; hold a flat board at the "100 %" depth: `a full` or `a full <cm>`; the board at half depth reads about **50 %**
9. [ ] `a save`

Then **independence**:
- [ ] After bin B is calibrated, `a show` still shows A's values unchanged
- [ ] Pressing B's platform or covering B's sensor does not move A's weight or distance beyond its normal noise (and the other way round)
- [ ] Power-cycle the board: both bins' values return (`all show`)
- [ ] 1-hour soak with no load: no resets, weight drift under about 0.2 kg

## 8. Expected readings (what "normal" looks like)

| Reading | Expected | Worrying |
|---|---|---|
| Distance to a wall at 10 / 20 / 50 cm | within about ±1 cm; median of 5 pings, 5/5 valid | frequent `DIST_FEW_PINGS`, jumps of several cm |
| Fill level of a real bin | about ±10 % (soft or angled waste scatters the echo) | a fill that never changes |
| Empty bin, calibrated | fill 0-5 %; weight 0.00 (±0.01 kg) | weight stuck at a few hundred grams: re-`tare` |
| A known mass | within ±1 % of the rating (±50 g on 5 kg, ±100 g on 10 kg) | a drift of more than 0.2 kg per hour |
| Cycle time | about 2.6 s per measurement of both bins, shown every 3 s | `READ_INTERVAL_MS` below 3 s (refused at compile time) |
| Telemetry rate | 1 reading per bin every 30 s by default (2 a minute for the pair) | the backend refuses beyond 60 a minute per bin (429) |
| Weight a little below zero (under 2 % of the rating) | sent as `0.00` | a clearly negative weight is **not sent** (`weight_kg` null): check the tare or the wiring |

## 9. Sensor failure testing (nothing is tested yet)

Do each with the other bin untouched, and write down what you saw.

| # | Do | Expected | Seen |
|---|---|---|---|
| F1 | Unplug bin A's HC-SR04 ECHO | `DIST_TIMEOUT`; no hang; A still reports **weight only** (`fill_level_percent` and `distance_cm` null); bin B unaffected | ☐ |
| F2 | Plug it back, unplug bin A's load cell (or SCK/DT) | `HX711_TIMEOUT` (or `SATURATED`); A reports **fill only** (`weight_kg` null); B unaffected | ☐ |
| F3 | Unplug both sensors of bin B | B sends **nothing**; A continues; a silent sensor is probed every 5 s, backing off to 60 s, so it cannot slow A | ☐ |
| F4 | Cover bin A's sensor, then B's, while the other reads a still target | the other bin's reading does not move beyond its noise | ☐ |
| F5 | Swap a load cell's signal and excitation wires (powered down, then check) | saturated or nonsense reading, no damage at 3.3 V; fix against the diagram | ☐ |
| F6 | Press an unloaded platform firmly (within the stop) | weight rises, `NEAR_OVERLOAD`/`OVERLOAD` is never reached by hand; do **not** test with a real overload | ☐ |
| F7 | A bin whose rating was never entered | no weight is sent for it; fill still goes | ☐ |
| F8 | Move the sensor lid or tilt the sensor | `BEYOND_EMPTY` flag; re-aim and re-measure `empty` | ☐ |

## 10. Wi-Fi, reconnection and telemetry (only after sections 5-9 passed)

Use a **local test backend** with **test** bins and **test** keys. Never the shared Supabase project, never real keys in chat, never commit `secrets.h` (git-ignored).

1. [ ] On your own computer run the backend, register `IND-001` and `IND-002` (`rated_kg` equal to each cell) and issue **one key per bin** (`POST /api/smart-bins/{bin_id}/devices`; shown once). The two keys must differ
2. [ ] Copy `secrets.example.h` to `secrets.h`: 2.4 GHz Wi-Fi name and password (the ESP32 has no 5 GHz), `TELEMETRY_URL` of that computer, the two keys. An `http://` lab URL also needs `#define TELEMETRY_ALLOW_PLAIN_HTTP`; a public HTTPS host needs `TELEMETRY_ROOT_CA`
3. [ ] **Dry run:** `ENABLE_TELEMETRY 1`, `TELEMETRY_DRY_RUN 1` (the default). Upload. The monitor shows `Telemetry: DRY RUN`, and every interval `Telemetry DRY RUN bin A: would POST {...}` and the same for B, each with its own `bin_id`. Nothing leaves the board
4. [ ] The payload has exactly these fields, in this order, and a `reading_id` at the end:
   `{"bin_id":"IND-001","weight_kg":1.23,"fill_level_percent":42,"distance_cm":31.5,"timestamp":null,"reading_id":"9f3a51c2-1"}`.
   `timestamp` is `null` until NTP has set the clock; `reading_id` is `<8 hex digits chosen at random on every boot>-<that bin's own count>`, so bin B starts at `-1` as well, and after a restart the hex part changes
5. [ ] **Live send:** `TELEMETRY_DRY_RUN 0`, upload. Both bins appear in the dashboard with independent values (HTTP 201 `accepted`). A repeat of a reading answers 200 `duplicate`
6. [ ] **Wi-Fi reconnection:** switch the router off for 2 minutes with the board running. Expected: `Wi-Fi not connected, retrying with backoff`, readings kept per bin; reconnect attempts back off from 5 s to 60 s and send retries from 2 s to 30 s; when Wi-Fi returns, the queued readings arrive (a reading older than **4 minutes** is dropped unsent, and one is dropped after 20 failed attempts). Nothing blocks the sensors while offline
7. [ ] **Lost response:** the firmware resends the **same bytes** (same `reading_id`) when a response is lost. With the backend's `BIN_READING_ID_STORAGE` off (the default) the id is accepted and ignored: a clockless retry can still be stored twice. To make the backend refuse the repeat, apply the **proposal** `docs/proposals/smart_bin_reading_identity.proposal.sql` to your **local test database** first, **then** set `BIN_READING_ID_STORAGE=true` (before the column exists, every reading that carries an id fails with 502). Do not apply it to the shared project without the team's agreement
8. [ ] **Restart:** reset the board: the next payload's hex part is new and its count is 1 again; the backend stores it as a new reading
9. [ ] **Key problems:** bin B's reading sent with A's key is refused **403 `BIN_MISMATCH`** (the monitor: `HTTP 403 … are the two keys swapped?`); revoke B's key: B logs **401** and drops the reading, A continues
10. [ ] The default build still contains no key or URL (it is the build from section 5; keep `secrets.h` out of every commit)

| Backend answer | Meaning | What the firmware does |
|---|---|---|
| 201 `accepted` / 200 `duplicate` | stored / already stored | removes the reading from the queue |
| 401 | key invalid or revoked | drops it, does not retry; the other bin continues |
| 403 | key belongs to another bin, or the bin is deactivated | drops it |
| other 4xx, for example 422 | the values are refused (weight above the rating, malformed id) | drops it, never retries; check the calibration |
| 408, 429 | timeout, or too many readings for this bin in a minute | keeps it and retries later |
| 5xx / no answer | server or network problem | keeps it, retries with growing delay up to the limits above |

## 11. Troubleshooting (quick)

The full table is [HARDWARE_SETUP.md](HARDWARE_SETUP.md) section 10. Additional two-bin symptoms:

| Symptom | Likely cause | Do |
|---|---|---|
| Bin B's distance is always `DIST_TIMEOUT`, bin A fine | ECHO B not on GPIO **34**, divider open, TRIG B not on GPIO **27**, sensor B unpowered | re-check section 3 and measure the junction |
| Bin B's weight never changes | DT not on GPIO **35**, SCK not on GPIO **16**, HX711 B on 5 V | re-check; DT/SCK of the two HX711 must never be shared |
| Both bins' distances disturb each other | the beams cross or one sensor faces the other | re-aim; keep sensors side by side facing down |
| Upload hangs at "Connecting…" | not in download mode | hold **BOOT**; lower the upload speed; use a data cable |
| Random resets when Wi-Fi starts | weak 5 V supply or thin cable | 1-2 A supply, short thick cable |
| `Telemetry bin X will NOT send: …` | `secrets.h` missing a URL or a key, or both keys equal | fix `secrets.h` |
| Backend answers 502 after `BIN_READING_ID_STORAGE=true` | the reading-identity column was not applied | apply the proposal on the test database, or switch the flag off |
| Timestamps are `null` | NTP has not set the clock (Wi-Fi down or blocked) | normal; the receive time is used and `reading_id` still prevents duplicates |
| Garbage on the monitor / commands ignored | wrong baud rate / line ending not Newline | 115200, Newline |

## 12. Sign-off (leave blank until it is true)

| Item | Done by | Date |
|---|---|---|
| Sections 2-4 wiring, protection and mounting checked | | |
| Section 5 uploaded; banner seen | | |
| Section 7 bin A calibrated and verified | | |
| Section 7 bin B calibrated and verified; independence shown | | |
| Section 9 failure tests F1-F8 | | |
| Section 10 dry run, then live send to a **test** backend | | |

## 13. Still not known (until hardware exists)

Real accuracy of the bar cell under a real bin, temperature drift, ultrasonic range and noise in a real lid, crosstalk between the two sensors, the power draw
with Wi-Fi, outdoor and waterproofing behaviour, and the real behaviour of GPIO 27, 34, 35 and 16 on your particular board. Update
[HARDWARE_SETUP.md](HARDWARE_SETUP.md) section 1 only with what you actually measured.
