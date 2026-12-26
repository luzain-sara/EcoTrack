# Two bins on one ESP32: feasibility and design (NOT built, NOT decided)

**Status: APPROVED by Luzain and WRITTEN, COMPILED 2026-12-20 (arduino-cli 1.6.1, esp32:esp32 4.0.0, HX711 0.7.0), NOT flashed or tested on hardware.** The team approved building the two-bin variant (relayed by Rachana, 2026-12-20). It lives in the **separate folder**
`hardware/esp32_dual_bin/`. **One bin remains the default configuration**, and the single-bin firmware in `hardware/esp32_sensor_test/` is **unchanged** (a test pins its files byte for byte), so a rollback is just flashing the old sketch.
The sections below are the original design; section 13 records what was built and where it differs. Nothing here was compiled, wired, measured or run on a board; GPIO suitability is argued from the ESP32 DevKit V1 pin roles and must be checked on the real board and its datasheet.

Prepared 2026-12-20 by Member 3 for Luzain's question: can one ESP32 monitor two bins with 1 ESP32, 2 HC-SR04, 2 HX711 and 2 five or ten kilogram
full-bridge load cells? Companion documents: [HARDWARE_SETUP.md](HARDWARE_SETUP.md) (single-bin wiring, calibration, tests),
[HARDWARE_INTEGRATION.md](HARDWARE_INTEGRATION.md), [SMART_BIN_BACKEND.md](SMART_BIN_BACKEND.md).

## 1. Answer

* **Hardware: feasible.** The ESP32 has enough free GPIO for two ultrasonic sensors and two HX711 modules (8 signal pins; the single bin uses 4). Power is within a 5 V / 1 A supply on paper (section 6).
* **Existing firmware: does NOT support two bins; it requires modification.** It is single-bin by construction (section 3).
* **Backend: needs no change.** Two bins, two keys, independent alerts and calibration limits already work (section 9).
* **Cost of two bins:** a firmware refactor (a few hundred lines), more parts, a longer bench test, and a shared point of failure (one board, one Wi-Fi link).

## 2. Configurations compared

| | **A. One bin (current plan)** | **B. Two bins (this proposal)** |
|---|---|---|
| Bin ids | `IND-001` | `IND-001` and `IND-002` |
| Device keys | 1 | 2 (one per bin; a key is valid for one bin only) |
| ESP32 DevKit V1 | 1 | 1 |
| HC-SR04 (5 V version) | 1 | 2 |
| HX711 module | 1 | 2 |
| 5 kg or 10 kg full-bridge 4-wire load cell | 1 | 2 (each may be 5 or 10; set per bin with `rated`) |
| 1 kΩ resistor (ECHO divider, upper) | 1 | 2 |
| 2 kΩ resistor (ECHO divider, lower) | 1 | 2 |
| Bin (with lid for the sensor) | 1 | 2 |
| Load cell mounting plates | 2 | 4 |
| Spacers 5-10 mm (2 per cell) | 2 | 4 |
| Mounting screws and nuts | 1 set | 2 sets |
| Overload stop (bolt or block) | 1 | 2 |
| Base board and platform board | 1 set | 2 sets |
| Breadboard | 1 | 1 larger (830 points) or 2 |
| Jumper wire kit | 1 (about 12 wires used) | 1 (about 24 wires used) |
| USB data cable | 1 | 1 |
| 5 V power supply, at least 1 A | 1 | 1 (2 A gives margin) |
| Project box, cable ties, tape | 1 | 1 larger or 2 |
| Soldering iron and solder | 1 | 1 |
| Multimeter | 1 | 1 |
| Kitchen scale, known weights, tape measure | 1 set | 1 set (shared) |
| Optional 100 nF and 10 µF capacitors at each HX711 | 1 pair | 2 pairs |
| Serial ports used / Wi-Fi links | 1 / 1 | 1 / 1 |
| Failure of the ESP32 or Wi-Fi | one bin offline | **both** bins offline together |
| Firmware | existing, unchanged | new, to be written and tested |

If the HC-SR04 modules are the 3.3 V type (HC-SR04P), connect ECHO directly and omit the divider resistors (HARDWARE_SETUP.md 3.2). Both sensors must be the same type, or each divider decision is made per sensor.

## 3. What the existing firmware does today (why it is single-bin)

Read from `hardware/esp32_sensor_test/`:

| Property | Where | Consequence |
|---|---|---|
| One `BIN_ID "IND-001"` | `config.h` | the payload names one bin |
| Fixed pins `PIN_TRIG 25`, `PIN_ECHO 26`, `PIN_HX_DOUT 32`, `PIN_HX_SCK 33` | `config.h` | one sensor pair |
| One `static HX711 loadCell` | `.ino` | one load cell |
| One `static Calibration cal`, one flash namespace `"bintest"` | `.ino` | one set of tare, scale, rated capacity, distances, interval |
| One `Reading lastReading`, one `takeReading()` | `.ino` | one measurement per cycle |
| One telemetry queue of 10 and one `TELEMETRY_DEVICE_KEY` | `telemetry.h`, `secrets.example.h` | one key, one bin |
| Serial commands act on "the" bin | `.ino` | no way to choose a bin |

## 4. Proposed GPIO allocation

Existing pins are kept for bin A, so a board wired for one bin stays correct and bin B is purely additive.

| Signal | Direction (ESP32) | **Bin A** (unchanged) | **Bin B** (new) | Why this pin |
|---|---|---|---|---|
| HC-SR04 TRIG | output | GPIO 25 | **GPIO 27** | ordinary output pin, no boot function |
| HC-SR04 ECHO (through its divider) | input | GPIO 26 | **GPIO 34** | input-only pin: ideal for a read-only signal; it has no internal pull-up, which is fine because the divider's 2 kΩ pulls to ground |
| HX711 DOUT | input | GPIO 32 | **GPIO 35** | input-only pin, read-only signal driven by the HX711 |
| HX711 SCK | output | GPIO 33 | **GPIO 16** | ordinary output pin, free on the ESP-WROOM-32 DevKit V1 (no PSRAM on this module), idle low |

Pins avoided on purpose: GPIO 0, 2, 12, 15 (boot strapping), 6-11 (flash), 1 and 3 (the serial monitor), 36 and 39 (kept free), and 14 (outputs a signal at boot). Spare, usable alternatives if a pin is a problem on your board: outputs 13, 17, 18, 19, 21, 22, 23; inputs 36, 39. GPIO 34-39 cannot be outputs, so TRIG and SCK never go there.
**Each HX711 needs its own SCK and DOUT**: do not share lines (a clock held high for about 60 µs powers the chip down).

### 4.1 Complete wire list

| From | To | Note |
|---|---|---|
| ESP32 **VIN** (5 V) | HC-SR04 **A** VCC and HC-SR04 **B** VCC | 5 V sensors; both from the board's 5 V pin |
| ESP32 **3V3** | HX711 **A** VCC and HX711 **B** VCC | 3.3 V so DOUT swings to 3.3 V |
| ESP32 **GND** | common GND rail: both HC-SR04 GND, both HX711 GND, both dividers' 2 kΩ | one common ground |
| ESP32 GPIO 25 | HC-SR04 **A** TRIG | |
| HC-SR04 **A** ECHO | **divider A** top (1 kΩ) | see 4.2 |
| divider A junction | ESP32 GPIO 26 | about 3.3 V |
| ESP32 GPIO 27 | HC-SR04 **B** TRIG | |
| HC-SR04 **B** ECHO | **divider B** top (1 kΩ) | |
| divider B junction | ESP32 GPIO 34 | about 3.3 V |
| HX711 **A** DT | ESP32 GPIO 32 | |
| HX711 **A** SCK | ESP32 GPIO 33 | |
| HX711 **B** DT | ESP32 GPIO 35 | |
| HX711 **B** SCK | ESP32 GPIO 16 | |
| Load cell **A**: E+, E-, A+, A- | HX711 **A**: E+, E-, A+, A- | **the load cell manufacturer's diagram wins** (HARDWARE_SETUP.md 3.4) |
| Load cell **B**: E+, E-, A+, A- | HX711 **B**: E+, E-, A+, A- | the same; channel B of each HX711 (B+/B-) is left open |

### 4.2 Separate voltage dividers, one per ECHO

```
 HC-SR04 A ECHO ──[ 1 kΩ ]──┬── GPIO 26          HC-SR04 B ECHO ──[ 1 kΩ ]──┬── GPIO 34
                            [ 2 kΩ ]                                         [ 2 kΩ ]
                             GND                                              GND
```

* Each divider gives 5 V × 2 kΩ / (1 kΩ + 2 kΩ) = **3.33 V** (same maths as the single bin). The 1 kΩ is in series with ECHO; the 2 kΩ goes to ground.
* **Two independent dividers.** Never join the two ECHO lines or share a divider: the sensors would drive each other.
* TRIG is driven at 3.3 V, which the HC-SR04 accepts (HARDWARE_SETUP.md 3.2).
* Measure each junction with a multimeter while its sensor pings (about 3.3 V) **before** the board is connected to it.

## 5. Sequential measurement (no interference)

Two ultrasonic sensors that ping at the same time hear each other's echoes. Rules for the new firmware:

1. **One ping in the air at a time.** A single scheduler measures bin A completely, then bin B. No timer, interrupt or second task may ping.
2. Keep the existing `PING_GAP_MS` (60 ms) between consecutive pings of the same sensor, and **at least 100 ms of silence between bin A's last ping and bin B's first** (echoes from the previous ping have faded).
3. The HX711 reads are separate chips on separate pins: they run **after** the pings of the same bin (or after both bins), never during a ping, so supply ripple from the load does not matter for timing.
4. Order per cycle: ping A (5 pings), settle, ping B (5 pings), read HX711 A (8 samples), read HX711 B (8 samples), build two payloads, queue them.
5. **Timing:** one distance reading is up to 5 x (30 ms echo timeout + 60 ms gap) = 450 ms; 8 HX711 samples at 10 samples/s is about 0.8 s. One bin is about 1.3 s, **two about 2.6 s per cycle**, so the serial display interval (`READ_INTERVAL_MS`, 1 s today) must be at least 3 s, and the telemetry interval (30 s) is unaffected.
6. Physical: point the two sensors at their own bins and keep their beams from crossing (a side-by-side bin layout is fine, a sensor facing the other bin's sensor is not). Test it: cover sensor A while B reads; B must not change (section 11).

## 6. Power

| Consumer | Typical current | One bin | Two bins |
|---|---|---|---|
| ESP32, Wi-Fi idle to transmit bursts | about 80-240 mA, peaks to about 500 mA | 1 | 1 |
| HC-SR04 | about 15 mA | 1 | 2 |
| HX711 and load cell at 3.3 V | about 5 mA | 1 | 2 |
| **Worst case total** | | **about 0.6 A** | **about 0.62 A** |

* The Wi-Fi peak dominates, so the **5 V / 1 A supply is still enough on paper**; a 2 A supply and a short, thick USB cable give margin against voltage drop.
* The DevKit's 3V3 regulator (about 600 mA) feeds two HX711 and two cells (about 10 mA total): ample. The 5 V pin feeds both HC-SR04 (about 30 mA).
* Wi-Fi transmit bursts can ripple the 3.3 V rail and make weights jitter; the optional 100 nF and 10 µF capacitors at each HX711 are the first remedy (HARDWARE_SETUP.md section 10).
* Measure the real supply voltage under Wi-Fi load with the multimeter: **not measured**.

## 7. Independent calibration

Every value that the single-bin sketch stores in the `Calibration` struct becomes per bin and is saved in **its own flash namespace**:

| Per bin | Saved as | Serial command |
|---|---|---|
| tare offset, scale (counts per kg) | `bin0` / `bin1` | `tare`, `cal <kg>` |
| load cell rating (5 or 10 kg, **can differ between bins**), platform and bin weight | | `rated <kg>`, `tarekg <kg>` |
| empty and full distance | | `empty`, `full` |
| reporting interval | | `interval <s>` |

Proposed commands select the bin first: `a tare`, `b cal 2.0`, `b rated 10`, `a show`, `all show`, `save` (saves both), `help`. A command without a bin letter is refused with a message, so a calibration can never go to the wrong bin. Each bin follows the same calibration procedure as HARDWARE_SETUP.md section 7, one at a time, with the other bin's platform empty and still.

**Preserving the old calibration:** the existing sketch stores everything under the namespace `bintest`. The new firmware reads `bintest` **once, read-only**, into bin A **if `bin0` is empty**, and never writes or erases `bintest`, so flashing the old single-bin sketch back still finds its calibration.

## 8. Separate bin ids and per-bin device authentication

* Two registrations in the backend: `IND-001` and `IND-002`, each with its own `rated_kg`, `capacity_kg`, distances, interval and coordinates.
* Two device keys, issued separately (`POST /api/smart-bins/IND-001/devices`, `.../IND-002/devices`), **each valid for its own bin only**. Both live in `secrets.h` (git-ignored), for example `TELEMETRY_DEVICE_KEY_A` and `TELEMETRY_DEVICE_KEY_B`, plus `BIN_ID_A` and `BIN_ID_B`. **No Supabase key and no shared key.**
* Each POST carries `X-Device-Key` of **its own** bin and the matching `bin_id`. Sending bin B's payload with bin A's key is answered **403 `BIN_MISMATCH`** by the server: a wiring-in-software mistake is caught, not silently accepted.
* Revoking or rotating one key (`DELETE .../devices/{id}`) stops only that bin; the other keeps reporting. The firmware prints the 401 and 403 messages per channel.
* The server's rate limit is per key (60 requests a minute); two bins send two POSTs per interval, about 4 a minute at 30 s.

## 9. Independent readings and telemetry

* Each channel has its own `Reading`, flags and last-good value. A fault in one (sensor timeout, HX711 saturated, overload) sets only that channel's flags; the other channel's reading is **not skipped or delayed** beyond its own measurement time.
* Each channel has its **own queue** (10 payloads, same drop-oldest rule) so a long outage of one bin's key (for example revoked) cannot push out the other bin's pending readings.
* The telemetry code sends **one POST per loop** (existing rule), alternating channels, 5 s connect and 5 s read timeout: the worst case with both failing is about 20 s per round, well inside a 30 s interval; keep the interval at 30 s or more for two bins.
* Reporting intervals are per bin and independent (`a interval 30`, `b interval 60`); the backend's `report_interval_seconds` and `offline_after_seconds` for each bin should match.
* **Backend: no change needed.** Two bins, two keys, separate alerts, offline detection, analytics and dashboard rows already work. The payload and endpoint are unchanged. Both ids appear in the dashboard, the map (with each bin's own coordinates) and the alerts.

## 10. Firmware modifications required (if two bins are confirmed)

All in a new folder; the single-bin sketch is not edited.

1. `hardware/esp32_dual_bin/`: `esp32_dual_bin.ino`, `config.h`, `bin_math.h` (copied, then shared by reference or a common header if the team prefers), `telemetry.h`, `secrets.example.h`.
2. A `BinChannel` struct: pins, `HX711` instance, `Calibration`, `Reading`, last-report time, queue, key, bin id, flash namespace; an array of two.
3. A scheduler that runs the measurement sequence of section 5 and is the only code that pings.
4. Per-channel calibration load and save, the one-time read-only import of `bintest` (section 7).
5. Serial commands with the bin selector.
6. Per-channel telemetry queue, key and error messages; the 403 hint names the channel.
7. `secrets.example.h` with two key and two id placeholders; `config.h` keeps telemetry **off and dry-run by default**.
8. Update `bin_math.h`'s host test only if shared code changes; add a host test for the channel scheduling (no pings overlap, gaps respected) and the contract test `backend/tests/test_smartbins_firmware_contract.py` to check both channels against the server.
9. The documentation: wiring table (section 4), the dual calibration procedure, and the extended test checklist (section 11).

Estimated size: a few hundred lines, mostly moving globals into the struct. **Not written, not compiled.**

## 11. Test checklist for a two-bin build (all NOT RUN; bench tests that need hardware are separate from automated ones)

| # | Check | Pass when |
|---|---|---|
| T1 | Verify (compile) the dual sketch; record the board package and HX711 library versions | no errors |
| T2 | Single channel first: wire only bin A, run `a` commands | identical behaviour to the single-bin sketch |
| T3 | Add bin B wiring; measure both divider junctions with the sensors pinging | about 3.3 V each, no 5 V on any GPIO |
| T4 | Pins on the real board: confirm GPIO 27, 34, 35 and 16 behave (input-only pins read, outputs drive) | as designed |
| T5 | Crosstalk: cover sensor A (and then B) while the other reads a still target | the other reading does not move beyond its normal noise |
| T6 | Timing: log ping timestamps for both bins | never two pings in flight; gaps at least as in section 5 |
| T7 | Calibrate A, then B, with different load cells (5 and 10) if available | each within about 1% of its own rating; changing A's calibration does not change B's saved values |
| T8 | Power loss and restart | both calibrations return; the old `bintest` is unchanged |
| T9 | Dry run for both channels | two JSON payloads, each with its own `bin_id`, matching the server contract |
| T10 | Real send to **test** bins with **test** keys | two bins appear on the dashboard with independent values |
| T11 | Send B's payload with A's key (deliberately, on a test setup) | 403 `BIN_MISMATCH` |
| T12 | Revoke B's key | B stops and reports 401; A continues unaffected |
| T13 | Unplug bin B's load cell or sensor | B's flags appear and B is "No data" or offline per its readings; A continues |
| T14 | Wi-Fi outage for 2 minutes | both queues deliver afterwards; duplicates answered 200 |

## 12. Decisions for the team (nothing is decided)

| # | Question | Default assumed |
|---|---|---|
| F1 | Build two bins at all, or stay with one? | **one** |
| F2 | If two: new folder with new firmware (proposed), or modify the single-bin sketch? | new folder; the old sketch stays as it is |
| F3 | Bin ids and coordinates of the second bin | `IND-002`, to be given |
| F4 | Load cell ratings: 5 and 5, 10 and 10, or one of each | any; set per bin |
| F5 | Pins for bin B as in section 4, to be confirmed on the actual board | GPIO 27, 34, 35, 16 |
| F6 | Accept that one board failing takes both bins offline | accepted for the demo |
| F7 | The four resistors and the second sensor type (5 V HC-SR04 versus 3.3 V HC-SR04P) | 5 V type with dividers |
| F8 | Whether the sketch should stay `ENABLE_TELEMETRY 0` and dry run until reviewed | yes |

Hosted and hardware tests of any of this are **not done**; see [HOSTED_VERIFICATION_CHECKLIST.md](HOSTED_VERIFICATION_CHECKLIST.md) (device section) for the single-bin list, which section 11 extends.

## 13. Implementation (2026-12-20) and differences from the design

Files: `esp32_dual_bin.ino` (setup, loop, serial commands, hardware access), `dual_core.h` (decisions with no Arduino calls, host-testable), `telemetry.h` (optional Wi-Fi/HTTP, per-bin queues), `config.h`, `secrets.example.h`, `bin_math.h` (an identical copy of the single-bin header,
checked by a test, so the folder is self-contained for the Arduino IDE). Host unit test: `hardware/tests/test_dual_core.cpp` (**run, passes**; since 2026-12-23 it also guards the uptime-above-2^31 telemetry stall that it found, and a 400-step outage timeline). Backend contract tests: `backend/tests/test_smartbins_dual_firmware.py` (run, pass; they read the sources and drive the real backend code with a Python mirror of the rules) and `test_smartbins_firmware_emitted.py` (compiles the real payload builder and posts its output to the real routes).
**Compilation: DONE** (re-run 2026-12-23: default, telemetry dry-run and two live-send variants, arduino-cli 1.6.1 / esp32:esp32 4.0.0 / HX711 0.7.0, no warnings; sizes in [HARDWARE_SETUP.md](HARDWARE_SETUP.md) section 12.1). **Not flashed, not run on a board.**

Decisions F1 to F8 (section 12): F1 two bins: **yes**; F2 new folder: **yes**; F3 second id `IND-002` (placeholder in `config.h`, coordinates to be given); F4 any mix of 5 and 10 kg, set per bin; F5 pins GPIO 27, 34, 35, 16 for bin B (a compile-time check refuses duplicates, strapping, flash and serial pins and an input-only pin used as an output);
F6 accepted; F7 5 V HC-SR04 with one divider per ECHO; F8 telemetry **off and dry-run by default**.

What matches the design: pins and wire list (section 4), sequential pinging with 60 ms between pings and 100 ms between the bins (section 5, enforced by one `PingGuard`; the measurement interval is at least 3 s, enforced at compile time), per-bin calibration in the namespaces `bin0` and `bin1`
with a one-time **read-only** import of `bintest` into bin A (section 7), two ids and two keys with one queue each (sections 8 and 9), commands that must name the bin.

Differences and additions:

1. **Per-signal usability.** The single-bin sketch sends nothing unless both signals are usable. The dual sketch judges them separately: **weight only** when the ultrasonic fails, **fill only** when the load cell fails, and a bin never blocks the other. The payload format string is byte for byte the single-bin one; an unusable signal is `null`.
2. **Nothing from an uncalibrated sensor.** No weight until the bin is tared, scaled and its rating entered; no fill level until `empty` and `full` are measured. The backend turns a signal at the collection threshold into a collection request, so placeholder values must never leave the device.
3. **Weights are never negative on the wire** (the backend accepts 0 and above): noise below 2 % of the rating below zero is sent as 0.00, a clearly negative weight is flagged and withheld.
4. **A silent sensor is probed less often** (after 3 silent cycles, every 5 s doubling to 60 s), so a dead sensor on one bin cannot slow the other bin down.
5. **Bounded retries**: ten readings per bin, readings older than 4 minutes dropped, at most 20 attempts per reading, 2 s doubling to 30 s per bin; 401, 403 and other 4xx (except 408, 429) are dropped with a message naming the bin; the two keys must differ.
6. **Commands**: `save` (both bins) and `help` need no bin letter, everything else does; `all` is limited to `show`, `save`, `raw` and `interval`, so one command can never calibrate both bins. `reset` erases one bin's namespace only and never `bintest`.

Still to do on hardware: the checklist in section 11 (T1 to T14), all **NOT RUN**.
