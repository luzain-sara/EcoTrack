# Smart bin hardware: setup, wiring, firmware and calibration

Prepared 2026-12-20, **before the components have arrived**. Owner of the bin and its software: Member 1 (Vaishnavi).
This document and the sketch under [`hardware/`](../hardware/) only prepare the physical side; nothing here talks to
any backend, Supabase project or teammate's service. The data contract is in [HARDWARE_INTEGRATION.md](HARDWARE_INTEGRATION.md).

## 1. What is confirmed, proposed, compiled and tested

Read this table before trusting anything else in this document.

| Item | Status | Meaning |
|---|---|---|
| Bill of materials (section 2) | **Confirmed** | agreed parts, one of each: ESP32, HC-SR04, HX711 and a **5 kg or 10 kg** full-bridge 4-wire load cell (the rest of the list is as approved by Vaishnavi) |
| Load cell capacity (5 kg or 10 kg) | **Undecided** | decided when the part is bought. The firmware supports both; nothing in this repository may assume which (section 4.3) |
| GPIO assignments, voltage divider, power plan | **Proposed, reviewed on paper** | checked by reasoning against the usual datasheet values of these parts; **not measured**. Confirm against the datasheets of the modules you actually receive |
| Load cell wire colours | **Unconfirmed** | the load cell manufacturer's diagram always wins (section 3.4) |
| Firmware `hardware/esp32_sensor_test/` | **Compiled (2026-12-20), NOT flashed, NOT run** | `arduino-cli compile --fqbn esp32:esp32:esp32` succeeded with arduino-cli 1.6.1, board package esp32:esp32 4.0.0, library HX711 0.7.0 (bogde): 349242 bytes (26 % of flash), 24876 bytes of RAM (7 %), no warnings. Compiling proves the syntax and the library calls, nothing about the sensors |
| `hardware/tests/test_bin_math.cpp` | **Compiled and run, passes** (zig c++ 0.17.1, C++11 and C++17) | PC unit test of the arithmetic; the expected numbers were calculated independently in Python |
| Telemetry example `telemetry.h` | **Proposed example, off by default; compiles** | not connected to any endpoint |
| Dual-bin firmware `hardware/esp32_dual_bin/` (section 12) | **Compiled (default, telemetry dry-run and the two live-send variants), host-tested, NOT flashed, NOT run on a board** | approved by Luzain; the single-bin sketch is unchanged; its real payload bytes are accepted by the backend routes in a test (compiler + fake database), which proves agreement in software only |
| Physical behaviour (readings, calibration, mounting, noise, range) | **NOT tested** | nothing has been assembled |
| Telemetry contract | **Proposed, now implemented in the backend (unreviewed)** | `feature/member1-backend` implements it ([SMART_BIN_BACKEND.md](SMART_BIN_BACKEND.md)) and a test checks the firmware sources against the server; Vaishnavi has not confirmed it, and nothing has been run end to end with a device |

Nothing in this repository claims the firmware works until a Verify, an upload and the checklist in section 9 have been done on real hardware.
When they are, change the table above and note the Arduino core and library versions used.

## 2. Bill of materials (confirmed) and compatibility

One physical bin, bin id **`IND-001`** (proposed).

| # | Part | Qty | Compatibility verdict |
|---|---|---|---|
| 1 | ESP32 DevKit V1 (ESP-WROOM-32) | 1 | Fine. 3.3 V logic, **not 5 V tolerant**. Wi-Fi is 2.4 GHz only. Board package: "ESP32 Dev Module" |
| 2 | HC-SR04 ultrasonic sensor | 1 | Fine **if it is the 5 V version**. Its ECHO is 5 V, so it needs the divider (3.2). If the module says **HC-SR04P / RCWL-1601 / "3.3 V"**, power it from 3V3 and **do not use the divider** (it would drop ECHO to 2.2 V, below the ESP32's input-high level) |
| 3 | **5 kg or 10 kg** full-bridge 4-wire load cell (bar type; capacity decided at purchase) | 1 | Fine with the HX711. The platform and the bin count against the rating, so a small cell leaves little for waste (see 4.3). Choose the capacity from the weight of the real bin and platform |
| 4 | HX711 amplifier module | 1 | Fine. Run it from **3.3 V** so its DOUT swings to 3.3 V (3.5) |
| 5 | Breadboard | 1 | Fine, but a DevKit V1 covers most of the holes on a half-size board; check how many free holes each ESP32 pin keeps. Jumper wires reach the rest |
| 6 | Mixed jumper wire kit | 1 | Fine (male-male, male-female, female-female) |
| 7 | 1 kΩ resistor | 1 | Exactly the upper resistor of the ECHO divider |
| 8 | 2 kΩ resistor | 1 | Exactly the lower resistor of the ECHO divider |
| 9 | USB data cable | 1 | Fine. It must be a **data** cable (a charge-only cable shows no serial port) and its plug must match the board (micro-USB on most DevKit V1) |
| 10 | 5 V power supply | 1 | Fine if it delivers **at least 1 A** (ESP32 Wi-Fi bursts reach about 0.5 A). Connector not stated: see "to confirm" below |
| 11 | Garbage bin | 1 | Needs a lid you may drill or glue the sensor under. **Its weight, plus the platform, is subtracted from a 5 or 10 kg rating**: a small, light bin suits this cell, a full-size household bin does not (4.3) |
| 12 | Load cell mounting plates | 2 | See 4.2: a bar load cell also needs **spacers** for clearance |
| 13 | Mounting screws and nuts | 1 set | Check the length against the load cell's threaded holes (4.2) |

### Genuinely missing or unconfirmed

Nothing needs to be bought automatically; this is for you and Vaishnavi to decide.

| Item | Why | Priority |
|---|---|---|
| **Soldering iron and solder** (or a pre-soldered HX711 with screw terminals) | The load cell wires normally have to be soldered onto the HX711 pads, and many HX711 and HC-SR04 modules ship with unsoldered headers | **Required unless the modules are pre-soldered** |
| **Spacers / standoffs, 5-10 mm** (or washers) | A bar load cell only works if its free end does not touch the base and its fixed end does not touch the platform. Two spacers per cell. The "mounting plates" may or may not provide this clearance | **Required**; check what the plates give you |
| **Known weights** that suit the cell: for a 5 kg cell about 1-3 kg (for example 1-3 sealed 1 L water bottles); for a 10 kg cell about 2-6 kg (for example a 2 kg and a 5 kg bag of rice, each checked on a kitchen scale). Three different weights are better than one | You cannot calibrate a load cell without knowing the weight | **Required for calibration** |
| A **kitchen scale** (1 g or 5 g resolution) | To weigh the platform plus the empty bin (`tarekg`, 4.3) and to check your calibration weights | **Required** |
| A mechanical **overload stop** (a bolt or block that limits the platform's travel to about 1-2 mm) | A 5 or 10 kg cell is easy to overload with a hand or a dropped bag; a stop protects it | Strongly recommended |
| **Multimeter** | To check the 3.3 V at the divider and continuity before powering | Strongly recommended |
| **Tape measure or ruler** | Empty and full distances, and checking the ultrasonic readings | **Required for calibration** |
| A rigid, flat **base board and platform board** (wood or metal) | Bolt the plates to something stiff; the platform must be larger than the bin foot. The two "plates" may be exactly these | Check on arrival |
| Cable ties, hot glue or double-sided tape, a small project box | Strain relief, fixing the sensor under the lid, keeping moisture off the electronics. A bin is a damp, dirty place | Recommended |
| 100 nF and 10 µF capacitors across the HX711's 3V3 and GND | Optional extra smoothing if the weight jitters while Wi-Fi is active (section 10) | Optional, only if needed |

To confirm with Vaishnavi: (a) the HC-SR04's exact model (5 V or 3.3 V version); (b) how the 5 V supply connects (USB adapter into the
same USB cable, or a barrel or screw plug for the VIN pin); (c) what the two mounting plates are (base and platform, or spacer blocks);
(d) the load cell's maker, **rated capacity** (5 or 10 kg), mounting-hole size and wiring diagram (3.4). No GPS module is needed: the bin is fixed and its location is static registry data.
No extra sensors are proposed.

## 3. Wiring

### 3.1 Complete wiring table

| From | To | Wire | Notes |
|---|---|---|---|
| HC-SR04 **VCC** | ESP32 **VIN** (5 V) | red | VIN carries the 5 V from USB or the supply. **Not** 3V3 (a 5 V HC-SR04 is unreliable at 3.3 V) |
| HC-SR04 **GND** | common **GND** rail | black | |
| HC-SR04 **TRIG** | ESP32 **GPIO 25** | | 3.3 V output is enough to trigger the module; no divider needed on this line |
| HC-SR04 **ECHO** | **1 kΩ**, then the **junction node** | | **never straight to the ESP32**: ECHO is 5 V |
| junction node | ESP32 **GPIO 26** | | |
| junction node | **2 kΩ** to common **GND** | | |
| HX711 **VCC** | ESP32 **3V3** | red | **3.3 V, not 5 V** (3.5) |
| HX711 **GND** | common **GND** rail | black | |
| HX711 **DT / DOUT** | ESP32 **GPIO 32** | | input to the ESP32 |
| HX711 **SCK** | ESP32 **GPIO 33** | | output from the ESP32 |
| Load cell red | HX711 **E+** | | **only if the load cell's own diagram agrees** (3.4) |
| Load cell black | HX711 **E-** | | |
| Load cell green | HX711 **A+** | | |
| Load cell white | HX711 **A-** | | |
| HX711 **B+ / B-** | nothing | | channel B is unused; leave open |
| ESP32 **GND** | common **GND** rail | black | one shared ground for everything |
| 5 V supply | ESP32 USB socket (or VIN and GND) | | **one** source at a time (3.6) |

### 3.2 Voltage divider for ECHO

```
 HC-SR04 ECHO ──[ 1 kΩ ]──┬──────────────► ESP32 GPIO 26
   (5 V pulse)            │
                       [ 2 kΩ ]
                          │
                         GND

 Vout = 5 V × 2 kΩ / (1 kΩ + 2 kΩ) = 3.33 V        (the ESP32 pin tolerates up to about 3.6 V)
```

* The **1 kΩ is in series** with ECHO and the **2 kΩ goes to ground**. Swapped, the pin sees 1.67 V, which the ESP32 may not read as HIGH.
* With 5 % resistors and a 5.25 V supply the worst case is about 3.5 V, still inside the limit. Use a multimeter to check about 3.3 V on GPIO 26 with the sensor pinging.
* If the sensor is a 3.3 V part (HC-SR04P), connect ECHO directly and omit the divider.

### 3.3 Power and common ground

```
 5 V supply ──► ESP32 USB ──► [ESP32 VIN pin = 5 V] ───► HC-SR04 VCC
                    │         [ESP32 3V3 pin = 3.3 V] ──► HX711 VCC ──► load cell excitation
                    └─ GND ──────────────── common GND rail ── HC-SR04 GND, HX711 GND, divider 2 kΩ
```

| Consumer | Typical current |
|---|---|
| ESP32 (Wi-Fi idle / transmitting bursts) | about 80-240 mA, short peaks up to about 500 mA |
| HC-SR04 | about 15 mA |
| HX711 and load cell (3.3 V, about 1 kΩ bridge) | about 5 mA |
| **Total, worst case** | **about 0.6 A, so a 5 V / 1 A supply** |

The 3V3 pin is the DevKit's on-board regulator (about 600 mA available), which is ample for the HX711.

### 3.4 Load cell wiring: the manufacturer's diagram wins

Wire colours on load cells are **not standardised**. Red/black for excitation and green/white for signal is a common convention, but some
makers swap the signal pair or use yellow or blue. Therefore:

1. Use the diagram or datasheet that came with **your** load cell.
2. Without one, use a multimeter with the cell unpowered: the excitation pair and the signal pair each read a resistance close to the bridge resistance
   (several hundred ohms to about 1 kΩ), and the pair that reads slightly higher is usually excitation. Do not guess if the readings are unclear; ask the seller.
3. **Swapping A+ and A- is harmless**: the weight just reads negative as the load increases. The calibration command detects this and still works (it prints a warning), but fix the wiring.
4. Swapping an excitation wire with a signal wire gives a saturated or nonsense reading; at 3.3 V it is unlikely to damage anything, but check before powering.
5. A shield wire (bare or silver) on some cells stays unconnected at the HX711 (or goes to GND at the HX711 end only).

### 3.5 ESP32 and HX711 compatibility considerations

* **Pins**: GPIO 25, 26, 32 and 33 are normal input/output pins. None is a boot-strapping pin (0, 2, 5, 12, 15), none is connected to the flash (6-11), and none is input-only (34-39). Output on 33 and input on 32 are both allowed. GPIO 25/26 are also DAC pins; used digitally here, which is fine.
* **3.3 V logic**: the HX711's DOUT swings to its own supply voltage. Powering the HX711 from 5 V would put 5 V on GPIO 32. That is why it runs from 3V3.
* **Resolution at 3.3 V**: a typical 1 mV/V cell gives about 3.3 mV full scale at 3.3 V excitation, which is roughly a quarter of the HX711 range at gain 128. On a 5 or 10 kg cell that is hundreds of thousands of counts per kilogram, far more resolution than a bin needs; the limit is mechanical (mounting, rocking, drift), not the amplifier.
* **Timing**: if SCK is held HIGH for about 60 µs or more the HX711 powers down. The library reads with interrupts protected on the ESP32; do not add your own code that toggles SCK. Default output rate is 10 samples per second (a RATE pin or jumper can select 80); the sketch waits up to 200 ms per sample, which suits both.
* **Settling**: the HX711 needs about 400 ms after power-up before its first sample. The sketch waits for it in `setup()`.
* **Wi-Fi noise**: transmit bursts can ripple the 3.3 V rail and make the weight jitter. The telemetry example reads the sensors first and sends afterwards; if jitter appears, add the optional capacitors close to the HX711 and keep the load cell cable away from the antenna.
* **Never read the ultrasonic echo with an analog pin**: GPIO 25/26 are on ADC2, which is unavailable while Wi-Fi is on. This design reads them digitally, so it is unaffected.

### 3.6 Electrical precautions

* Do all wiring with the USB and the supply **unplugged**.
* Power the ESP32 from **one** source at a time: either the USB socket or VIN, never both (the USB host and the supply would fight).
* Never feed 5 V to any ESP32 GPIO. Check the divider with a multimeter before connecting ECHO to GPIO 26 for the first time.
* Keep every GND common, including the supply's.
* Do not power the HX711 from 5 V (3.5 above) or the HC-SR04 from 3V3 (unless it is a 3.3 V model).
* Keep wires short; twist or keep the four load cell wires together; route them away from the HC-SR04 trigger line.
* Protect against moisture: a bin interior is damp. Use a box with cable glands; keep the breadboard out of any liquid. A breadboard is for the first tests only; for anything permanent, use soldered joints or screw terminals.
* Static: touch a grounded metal object before handling the ESP32 and HX711.

## 4. Mechanical arrangement

### 4.1 Ultrasonic sensor

* Mount it **under the lid, facing straight down**, centred, and at least a few centimetres away from the walls (its beam is a cone of roughly 15°).
* Nothing may be closer than **about 2-5 cm** to the sensor face (blind zone). Define "100 % full" at a distance of at least 8 cm below it.
* Soft or angled waste scatters the echo. Expect fill percentage accuracy of about ±10 %, not ±1 %. The sketch takes the median of 5 pings to reduce noise.

### 4.2 Load cell (single bar cell, Z arrangement)

```
   platform board ─────────────────────────────────────────   <- the bin stands on this, centred over the FREE end
                    │ spacer B (top of the free end only)
        fixed end ══════════ load cell ══════════ free end
   spacer A (under the fixed end only) │                         <- free end hangs clear above the base
   base board ─────────────────────────────────────────────   <- stands on the floor on rubber feet
```

* The fixed end is screwed to the **base** through spacer A. The free end carries the **platform** through spacer B. The cell must not touch the base at the free end, and the platform must not touch the cell at the fixed end.
* Follow the **arrow** printed on the load cell: it marks the direction of the force.
* Use screws of the right length so they do not bottom out in the strain-gauge area; do not over-tighten. Use thread locker or lock nuts only if the manufacturer allows it.
* Wire exit: leave a loose loop so the cable never carries the load.
* **Small cells (1-10 kg aluminium bars) are fragile**: they often have M4 or M5 holes, so check the hole size and screw length against your actual part rather than the kit's screws. Use a **thin, light platform** (for example 3-5 mm plywood or acrylic) so that it does not eat the rating.
* **Overload stop**: fit a bolt or block so the platform can move only about 1-2 mm downward before it rests on the base. A hand pressing on the bin or a bag dropped into it then cannot exceed the rating.
* Centre the bin over the free end. An off-centre or leaning bin changes the reading; check this during calibration (section 7.1).

### 4.3 Load cell capacity: 5 kg or 10 kg (not decided yet)

The final capacity is chosen when the part is bought. **Do not assume it anywhere**: the sketch has a saved `rated <kg>` setting (command in 7.1), and until it is entered it uses the smaller candidate, 5 kg, as a safe placeholder and marks every reading `RATED_UNSET`.

The rating applies to the **whole load**: platform + bin + waste. `tare` removes the platform and bin from the *displayed* weight, but not from what the cell has to carry.

| | 5 kg cell | 10 kg cell |
|---|---|---|
| Example: platform 0.5 kg + small bin 1.0 kg (**weigh yours**) | 1.5 kg of the rating used | 1.5 kg used |
| Left for waste (rating minus platform and bin) | about **3.5 kg** | about **8.5 kg** |
| `NEAR_OVERLOAD` flag at 90 % of the rating | 4.5 kg total (3.0 kg waste) | 9.0 kg total (7.5 kg waste) |
| `OVERLOAD` flag (reading not used) above 100 % | 5.0 kg total | 10.0 kg total |
| Calibration weight (20-80 % of the rating, and weight + platform + bin must stay below the rating) | about 1-3 kg | about 2-6 kg |
| Weight dead band (0.2 % of the rating) | 10 g | 20 g |
| `UNSTABLE` when samples differ by more than 1 % of the rating | 50 g | 100 g |
| Realistic accuracy of a single bar cell under a bin (about ±1 % of the rating) | about ±50 g | about ±100 g |

Consequences:

* A **5 kg cell only suits a small, light bin and platform**. If your bin and platform weigh 2-3 kg together, half of the rating is already gone: use the 10 kg cell, or a lighter bin. `tarekg` prints a warning when the platform and bin take more than half the rating.
* The percentage shown to the public still comes from the **ultrasonic fill level**; weight is secondary information (and the overload safeguard).
* The whole "bin" is a demonstration scale model: a few kilograms of waste, not a municipal bin. Tell Vaishnavi so the dashboard does not promise 60 kg (HARDWARE_INTEGRATION.md).
* Avoid shock loads (do not drop bags onto the platform) and never lean on it. Excess load can permanently damage the cell. Keep the mechanical overload stop (4.2).
* A single cell under a bin is the simplest possible scale: expect about ±1 % of the rating at best, more if the bin rocks.

## 5. Assembly steps

1. Check every part against section 2; read the load cell's wiring diagram and the HC-SR04 model marking.
2. Install the Arduino IDE and board package (section 6) and **upload the unmodified sketch to the bare ESP32 first**. If `help` answers in the serial monitor the board, cable and driver work.
3. Unplug USB. Build the ECHO divider on the breadboard (3.2). Plug in power and **measure about 3.3 V at the junction while the HC-SR04 is connected** (it pings, so the voltage pulses; with a multimeter set to DC it will show an average, so mainly check that nothing exceeds 3.3 V).
4. Wire the HC-SR04 only (the first six rows of 3.1). Test it alone (section 8, step B).
5. Solder the load cell wires and any headers. Wire the HX711 and the load cell (the HX711 and load cell rows of 3.1). Test it alone with the cell lying loose on the table (step C).
6. Mount the load cell (4.2) and the platform; put the empty bin on it.
7. Mount the HC-SR04 under the lid, facing down; route the cable; close the lid.
8. Calibrate (section 7), then run the checklist (section 9).
9. Only after that does telemetry become relevant (HARDWARE_INTEGRATION.md).

## 6. Arduino IDE, board package and libraries

1. Install **Arduino IDE 2.x** from arduino.cc (Windows, macOS or Linux).
2. If the board does not appear as a serial port, install the USB-UART driver for the chip printed on the DevKit: **CP2102** (Silicon Labs) or **CH340/CH341**.
3. Open *File > Preferences* and add this URL to *Additional boards manager URLs*:
   `https://espressif.github.io/arduino-esp32/package_esp32_index.json`
4. *Tools > Board > Boards Manager*, search **esp32**, install **"esp32 by Espressif Systems"**. Note the version you install; if a new version breaks the build, install the previous one.
5. *Tools > Board > esp32 >* **ESP32 Dev Module** (this is the right choice for DevKit V1).
6. *Sketch > Include Library > Manage Libraries*, search **HX711** and install **"HX711" by Bogdan Necula (bogde)**. `WiFi`, `HTTPClient`, `WiFiClientSecure`, `Preferences` and `time` come with the board package; nothing else is required.
7. *File > Open* `hardware/esp32_sensor_test/esp32_sensor_test.ino` (keep the other files in that folder: `config.h`, `bin_math.h`, `telemetry.h`, `secrets.example.h`).
8. Plug in the board with the data cable. *Tools > Port*: choose the new port (on Windows `COMx`; on macOS `/dev/cu.usbserial-…`; on Linux `/dev/ttyUSB0`, you may need to add your user to the `dialout` group).
9. Press **Verify** (tick). **This is the first real compilation of this code**; report or fix any error.
10. Press **Upload**. If it hangs on "Connecting…", hold the board's **BOOT** button until the upload starts. If it fails at high speed, set *Tools > Upload Speed* to 115200.
11. Open *Tools > Serial Monitor*, set **115200 baud** and line ending **Newline**. You should see the banner and a reading every second.

Command-line alternative (if you prefer `arduino-cli`): install the `esp32:esp32` core and the HX711 library, then
`arduino-cli compile --fqbn esp32:esp32:esp32 hardware/esp32_sensor_test`.

Optional PC unit test of the arithmetic (needs any C++ compiler): `g++ -std=c++11 -Wall -Wextra -o test_bin_math hardware/tests/test_bin_math.cpp && ./test_bin_math`.

## 7. Calibration

Calibration values are stored in the ESP32's flash (type **`save`**) and survive power cycles. `show` prints them, `reset` erases them.
Until you calibrate, the sketch reports **no weight** (it will not invent one) and flags fill percentage as using placeholders.

### 7.1 Load cell (works for a 5 kg or a 10 kg cell)

Let the electronics run for about 10 minutes first (warm-up drift). The commands below accept any capacity; the examples show 5 kg and 10 kg.

1. **Enter the capacity printed on the load cell first**: **`rated 5`** or **`rated 10`**. The sketch then scales its dead band, instability and overload checks to that capacity, and `cal` refuses a weight the cell cannot carry. Until you do this every reading carries `[RATED_UNSET]`.
2. **Weigh the platform plus the empty bin** on a kitchen scale and enter it: **`tarekg 1.5`** (your value). It counts against the rating in the overload check. `tarekg` warns if this is more than half the rating.
3. Put the empty bin on the platform, centred. This weight becomes the zero. Type **`tare`** (averages 16 samples).
4. Put a **known weight** on the platform, centred: about 20-80 % of the rating, **and** (weight + platform + bin) must stay below the rating. 5 kg cell: about 1-3 kg. 10 kg cell: about 2-6 kg. Type **`cal 2.0`** (the real value in kg).
   `cal` refuses a weight that, with the platform and bin, exceeds the rating; it warns when the weight is under 10 % of the rating (rough scale factor); it refuses a weight that moves the reading by under 2000 counts (wiring or mounting problem).
5. **Verify with other weights**: a second and third known weight, compared with `weight=`. Accept about **±1 % of the rating** (5 kg cell: ±50 g, 10 kg cell: ±100 g). If it is worse, check the mounting (4.2) before recalibrating.
6. **Position test**: move the same weight around the platform; the reading should change by less than about 2 % of the weight. A larger change means the bin or platform rocks or touches something.
7. **Overload check**: do not test it with real overload. Instead set `tarekg` temporarily higher than expected and confirm that `NEAR_OVERLOAD` appears, then put the right value back.
8. Type **`save`**.
9. After emptying the bin or after any re-seating, `tare` again (and `save`). The scale factor stays valid. If you swap the load cell for the other capacity, run `rated`, `tarekg`, `tare` and `cal` again.

### 7.2 Empty and full distances

1. With the bin **empty** and the lid in its final position, measure from the sensor face to the inside bottom with a tape measure. Type **`empty`** (the sketch measures it) or **`empty 58.5`** (your tape value).
2. Decide what "100 % full" means for this bin (for example, the waste surface 10 cm below the lid). Hold a **flat board or box** at exactly that depth, centred under the sensor, and type **`full`** (or `full 10`). It must be smaller than `empty` by at least 5 cm and not under about 5 cm.
3. Check halfway: put the board at the middle depth; `fill=` should read about 50 %.
4. Type **`save`**.

### 7.3 What the numbers mean

```
fill % = (empty_cm - distance_cm) / (empty_cm - full_cm) × 100, limited to 0..100
weight_kg = (raw - tare_offset) / counts_per_kg
distance_cm = echo_time × speed_of_sound / 2          (speed corrected for TEMPERATURE_C in config.h)
```

Temperature changes the speed of sound by about 0.18 % per °C. Set `TEMPERATURE_C` in `config.h` for an outdoor bin if you need better than a few percent.

## 8. Testing each sensor independently

The sketch works with either sensor missing; a missing sensor is reported, never waited for forever.

| Step | Do | Expected |
|---|---|---|
| A. ESP32 alone | Upload the sketch with nothing connected, open the monitor | Banner appears; every second a line with `[DIST_TIMEOUT …]` and `[HX711_TIMEOUT …]`; the sketch keeps running; `help` answers |
| B. HC-SR04 alone | Wire only the ultrasonic part (with divider). Aim it at a wall, then check 10, 20 and 50 cm with a tape | `dist=` within about ±1 cm; 5/5 pings; covering it very close (< 2 cm) or pointing at nothing gives `DIST_TIMEOUT` or `DIST_FEW_PINGS` |
| B2. Unplug the HC-SR04 echo | | `DIST_TIMEOUT`, no hang; the HX711 side keeps working |
| C. HX711 alone (load cell lying on the table) | `test` shows raw samples. Press the free end gently | raw changes smoothly by a few thousand counts and returns; no `SATURATED` |
| C2. Unplug SCK or DT | | `HX711_TIMEOUT`, no hang, the distance side keeps working |
| C3. Disconnect a signal wire | | typically `SATURATED` or wildly changing raw values |
| D. Both together | Normal operation | both flags clear (after calibration) |
| E. `test` command | Slow verbose reading of both sensors | 5 pings and 5 raw samples listed |

## 9. Sensor testing checklist

Copy this list into your notes and tick it as you go. Nothing is ticked yet because nothing has been assembled.

- [ ] Parts match section 2; HC-SR04 model (5 V or 3.3 V) and load cell diagram recorded
- [ ] Arduino IDE, esp32 core and HX711 library installed (versions noted)
- [ ] **Sketch compiles (Verify)**; errors fixed and committed
- [ ] ESP32 alone: banner and `help` work
- [ ] Divider measured at about 3.3 V
- [ ] HC-SR04 reads 10, 20, 50 cm within ±1 cm
- [ ] HC-SR04 disconnected: timeout reported, no hang
- [ ] HX711 raw reacts to pressing the cell
- [ ] HX711 disconnected: timeout reported, no hang
- [ ] Load cell capacity (5 or 10 kg) read from the part and entered with `rated`; platform + bin weighed and entered with `tarekg`; mounting-hole size matched
- [ ] Mechanical overload stop fitted
- [ ] Load cell polarity correct (positive weight when loaded) or A+/A- swapped and noted
- [ ] `tare` and `cal` done with a verified known weight; second and third weight within about ±1 %
- [ ] Position test within about 2 %
- [ ] `empty` and `full` set; 50 % check passed
- [ ] `save` done and values survive a power cycle (`show`)
- [ ] 1 hour soak: no resets, no drift beyond about 0.2 kg at no load
- [ ] Unit test `test_bin_math` compiled and passed on a PC
- [ ] Results written into section 1 of this file

## 10. Troubleshooting

| Symptom | Likely cause | What to do |
|---|---|---|
| No serial port appears | charge-only USB cable; missing CP2102/CH340 driver | try another cable; install the driver |
| Upload hangs at "Connecting…" | board not in download mode | hold **BOOT** while uploading; lower upload speed |
| Garbage characters in the monitor | wrong baud rate | set 115200 |
| Commands do nothing | line ending not Newline | set *Newline* in the monitor |
| `DIST_TIMEOUT` always | VCC/GND missing; TRIG or ECHO on the wrong pin; ECHO divider open; HC-SR04P powered at 5 V or divider on a 3.3 V part | check 3.1; measure 5 V at VCC; swap sensor |
| Distance jumps around | soft or angled waste, sensor near a wall, vibration | median already used; re-aim; move sensor to the centre |
| Distance always about 3 cm or constant | something inside the blind zone or lid reflection | move the sensor, check clearance |
| `HX711_TIMEOUT` | HX711 not powered, DOUT/SCK swapped, wrong pins | check 3V3, GND, GPIO 32 (DT) and 33 (SCK) |
| `HX711_SATURATED` | load cell open or an excitation/signal wire swapped | re-check against the load cell diagram |
| Weight negative when loaded | A+ and A- swapped | swap them, or accept the negative scale `cal` stores |
| Weight changes with bin position | bin rocks, platform touches the base, cable pulls | fix mounting (4.2) |
| Weight drifts slowly | temperature, loose screws, cable tension | warm up, tighten, re-tare |
| Weight jitters when Wi-Fi is active | supply ripple | add the optional capacitors, keep cables away, power from a better supply |
| `RATED_UNSET` on every line | capacity never entered | `rated 5` or `rated 10`, then `save` |
| `NEAR_OVERLOAD` / `OVERLOAD` | platform + bin + waste is near or over the rating; `tarekg` too high or too low | remove weight; weigh platform and bin again; consider the 10 kg cell |
| `cal` says kg + platform/bin exceeds the rating | calibration weight too heavy for this cell | use a lighter weight (4.3 table) |
| `UNSTABLE` flag | vibration, wind, moving the bin | wait, shelter, check mounting |
| `BEYOND_EMPTY` flag | sensor tilted, lid open, or `empty` set too small | re-aim, re-measure `empty` |
| ESP32 resets randomly | weak 5 V supply or cable | use a 1 A supply and a short, thick cable |
| Fill % stuck at 0 or 100 | `empty`/`full` still placeholders or wrong | redo 7.2 |

## 11. Files

| File | Purpose |
|---|---|
| `hardware/esp32_sensor_test/esp32_sensor_test.ino` | the standalone test sketch (serial monitor only) |
| `hardware/esp32_sensor_test/config.h` | pins, intervals, thresholds as fractions of the rated capacity, ENABLE_TELEMETRY switch (0 by default) |
| `hardware/esp32_sensor_test/bin_math.h` | pure arithmetic, unit-testable on a PC |
| `hardware/esp32_sensor_test/telemetry.h` | optional Wi-Fi/HTTP example, off by default, dry run by default |
| `hardware/esp32_sensor_test/secrets.example.h` | template for `secrets.h` (git-ignored) |
| `hardware/tests/test_bin_math.cpp` | PC unit test (not yet run) |
| `hardware/.gitignore` | keeps `secrets.h` out of git |
| `hardware/esp32_dual_bin/` | the two-bin sketch (`esp32_dual_bin.ino`, `config.h`, `dual_core.h`, `telemetry.h`, `bin_math.h` copy, `secrets.example.h`); section 12 |
| `hardware/tests/test_dual_core.cpp` | PC unit test of the two-bin decisions (not yet run) |

## 12. Two bins on one ESP32 (dual-bin firmware `hardware/esp32_dual_bin/`)

Luzain approved building the two-bin variant (design: [DUAL_BIN_FIRMWARE_DESIGN.md](DUAL_BIN_FIRMWARE_DESIGN.md)). **One bin stays the default**; the single-bin sketch in
`hardware/esp32_sensor_test/` is **unchanged** (a test pins its files byte for byte), so a rollback is just flashing it again. Everything in this section is **compiled but not
physically tested**; the status table in section 1 applies to it as well.

### 12.1 Status of the dual-bin pieces

| Item | Status |
|---|---|
| `hardware/esp32_dual_bin/` sketch, `dual_core.h`, `telemetry.h`, `config.h` | **Re-compiled 2026-12-23 from clean output folders** (arduino-cli 1.6.1, board package esp32:esp32 4.0.0, library HX711 0.7.0 (bogde), `--warnings all`, exit 0, no warnings). **Re-compiled again after the reading-identity change** (each reading carries a `reading_id`, see HARDWARE_INTEGRATION.md section 3): default build 352662 bytes (26 % of flash, 24940 bytes of RAM); with `ENABLE_TELEMETRY 1` and `TELEMETRY_DRY_RUN 1`: 1009122 bytes (76 %), 55820 bytes of RAM (17 %). The dry-run binary has its send path optimised away, so the **live** variants were compiled too (`TELEMETRY_DRY_RUN 0` with `TELEMETRY_ALLOW_PLAIN_HTTP` and with `TELEMETRY_ROOT_CA`, placeholder keys, compile only): 1131537 and 1131661 bytes (86 %), exit 0, 0 warnings. The single-bin sketch (349242 bytes) is unchanged. The default and dry-run binaries contain no `bdk_`, no URL, no `X-Device-Key`, no `api/telemetry` path and no placeholder SSID (checked by scanning the built images again after the identity change); the `reading_id` format text is in every dual build because the serial printout uses the same payload builder, but no id is offered unless telemetry is enabled. **Not flashed, not run** |
| `hardware/tests/test_dual_core.cpp` (PC unit test of the decisions) | **Compiled and run, all checks pass** (zig c++ 0.17.1, `-std=c++11` and `-std=c++17`, `-Wall -Wextra -Wpedantic`, no warnings; a deliberately broken ping guard makes it fail). 2026-12-23: it found and now guards a **real bug**: after 24.8 days of uptime (`millis()` above 2^31) the telemetry queue would stop sending until `millis()` wrapped at 49.7 days. Fixed in `dual_core.h` (`PayloadQueue::deferred`, `pickBinToSend`); the old formula fails the new tests. A 400-step scripted outage shows bin B delivering every reading while bin A fails, recovers and is then revoked (401: dropped, not retried) |
| `hardware/tests/emit_payloads.cpp` + `backend/tests/test_smartbins_firmware_emitted.py` | **Run, passes** | compiles the real `dual_core.h` payload builder, prints the payload for 10 sensor situations (both signals on a 5 kg and a 10 kg bin, device time, ultrasonic failed, load cell failed, both failed = nothing sent, small negative = 0.00, clearly negative = null, edge values) and posts each to the real backend routes with the right key |
| `backend/tests/test_smartbins_dual_firmware.py` | **Runs and passes.** It reads the firmware sources, runs a Python mirror of the decision rules and feeds the result to the real backend code (fake database). It proves the two sides agree on paper; it does not prove the firmware compiles |
| GPIO 27, 34, 35, 16 for bin B | **Proposed**; confirm on the actual board (a compile-time check already refuses duplicate, strapping, flash and serial pins and output on an input-only pin) |
| Wiring, dividers, mounting, power, crosstalk, timing | **NOT tested**; nothing has been assembled |
| Wi-Fi, HTTP, keys, the 403 mismatch, key revocation | **NOT tested against any server** (`ENABLE_TELEMETRY` 0, `TELEMETRY_DRY_RUN` 1 by default) |

**The ordered, tick-box version of everything in sections 12.2 to 12.11 (parts, voltage protection, exact wiring, mounting, upload, calibration, failure tests, Wi-Fi and telemetry tests, expected readings, troubleshooting) is [HARDWARE_ASSEMBLY_CHECKLIST.md](HARDWARE_ASSEMBLY_CHECKLIST.md).** Nothing in it has been done on hardware.

### 12.2 Quantities for two bins

| Part | Qty | Part | Qty |
|---|---|---|---|
| ESP32 DevKit V1 | 1 | Bin with a lid for the sensor | 2 |
| HC-SR04 (5 V type) | 2 | Load cell mounting plates | 4 |
| HX711 module | 2 | Spacers 5-10 mm (2 per cell) | 4 |
| Full-bridge 4-wire load cell, **5 kg or 10 kg, chosen per bin** | 2 | Mounting screws and nuts | 2 sets |
| 1 kΩ resistor (ECHO divider, upper) | 2 | Overload stop (bolt or block) | 2 |
| 2 kΩ resistor (ECHO divider, lower) | 2 | Larger breadboard (830 points) or two | 1 |
| Jumper wires (about 24 used) | 1 kit | USB data cable | 1 |
| 5 V supply, at least 1 A (2 A gives margin) | 1 | Optional 100 nF + 10 µF at each HX711 | 2 pairs |

If the HC-SR04 modules are the 3.3 V type (HC-SR04P), connect ECHO directly and omit the divider resistors; both sensors must then be the same type.

### 12.3 Wiring (bin A keeps the single-bin pins; bin B is purely additive)

| From | To | Note |
|---|---|---|
| ESP32 VIN (5 V) | HC-SR04 A VCC and HC-SR04 B VCC | 5 V sensors |
| ESP32 3V3 | HX711 A VCC and HX711 B VCC | 3.3 V so DOUT swings to 3.3 V |
| ESP32 GND | common rail: both HC-SR04 GND, both HX711 GND, both dividers' 2 kΩ | one common ground |
| GPIO 25 | HC-SR04 A TRIG | |
| HC-SR04 A ECHO | divider A: 1 kΩ in series, 2 kΩ to GND; the junction goes to **GPIO 26** | about 3.3 V |
| GPIO 27 | HC-SR04 B TRIG | |
| HC-SR04 B ECHO | divider B: its **own** 1 kΩ and 2 kΩ; the junction goes to **GPIO 34** (input-only pin) | about 3.3 V |
| HX711 A DT / SCK | GPIO 32 / GPIO 33 | |
| HX711 B DT / SCK | **GPIO 35** (input-only) / **GPIO 16** | each HX711 has its own clock and data line: never share them |
| Load cell A, B: E+ E- A+ A- | HX711 A, B: E+ E- A+ A- | the load cell manufacturer's diagram wins (3.4); channel B inputs of each HX711 stay open |

```
 HC-SR04 A ECHO ──[ 1 kΩ ]──┬── GPIO 26          HC-SR04 B ECHO ──[ 1 kΩ ]──┬── GPIO 34
                            [ 2 kΩ ]                                         [ 2 kΩ ]
                             GND                                              GND
```

* **Two separate dividers.** Never join the two ECHO lines or share a divider: the sensors would drive each other. Measure each junction (about 3.3 V) with the sensor pinging **before** it is connected to the board.
* TRIG is driven at 3.3 V, which the HC-SR04 accepts (3.2). Pins avoided on purpose: 0, 2, 12, 15 (boot), 6-11 (flash), 1 and 3 (serial), 14, 36 and 39.
* Power on paper: about 0.6 A worst case (Wi-Fi peaks dominate), so a 1 A supply is enough and 2 A gives margin. **Not measured.**

### 12.4 Mechanical arrangement and safe load-cell mounting for two bins

* Each bin has its **own** platform, load cell, spacers and overload stop, built exactly as in 4.2. Never put both bins on one cell, and never let one platform rest on the other bin.
* Point each ultrasonic sensor at **its own bin** and keep the two beams from crossing: bins side by side are fine, a sensor facing the other bin's sensor is not.
* Weigh platform + bin for **each** bin and enter it (`a tarekg`, `b tarekg`): the rating applies to platform + bin + waste (4.3). A bin whose platform and bin take more than half of a 5 kg rating should use the 10 kg cell.
* Avoid shock loads and leaning on either platform; keep each overload stop (4.2) set.

### 12.5 Configurable 5 kg or 10 kg, per bin

Each bin's load cell is **5 kg or 10 kg and they may differ**. Enter each rating once: `a rated 5`, `b rated 10`, then `save`. Until a bin's rating is entered the firmware sends **no weight** for that bin
(the fill level still goes), because every threshold in this section is a share of the rating. The backend registers the same value as `rated_kg` for that bin.

### 12.6 Build and upload (compile and host test were run 2026-12-23; upload was not)

```
arduino-cli core update-index
arduino-cli core install esp32:esp32
arduino-cli lib install HX711
arduino-cli compile --fqbn esp32:esp32:esp32 hardware/esp32_dual_bin          # compiled OK 2026-12-20 (copy secrets.example.h to secrets.h first if the folder has none)
arduino-cli upload  --fqbn esp32:esp32:esp32 -p COM3 hardware/esp32_dual_bin   # your port; PENDING
```

PC check of the decision code (any C++11 compiler): `g++ -std=c++11 -Wall -Wextra -o test_dual_core hardware/tests/test_dual_core.cpp && ./test_dual_core` (**run 2026-12-23 with zig c++, passes**; ends with "all checks passed").
Compiled with arduino-cli 1.6.1, board package esp32:esp32 4.0.0, library HX711 0.7.0 (bogde). The core was installed from `https://espressif.github.io/arduino-esp32/package_esp32_index.json` (`arduino-cli core update-index --additional-urls ...`). Telemetry additionally needs `secrets.h` copied from `secrets.example.h`, with **two different** device keys (one per bin); see [HARDWARE_INTEGRATION.md](HARDWARE_INTEGRATION.md) section 8.

### 12.7 Serial commands, calibration and saved data (per bin)

Every command names its bin, so a calibration can never go to the wrong bin: `a tare`, `b cal 2.0`, `b rated 10`, `a empty`, `a full`, `a interval 30`, `a show`, `all show`, `save` (both bins), `a save`, `b reset`, `help`.
A command without `a` or `b` is refused and nothing changes. `all` works only for `show`, `save`, `raw` and `interval` (it never calibrates both bins at once). Calibrate one bin at a time, with the other bin's platform empty and still, following section 7.
Bin A is saved in the flash namespace `bin0` and bin B in `bin1`; changing one never changes the other. Bin A with no values of its own **reads once** the single-bin sketch's namespace `bintest` (read-only; type `a save` to keep it), and `bintest` is never written or erased, so flashing the single-bin sketch back finds its calibration.

### 12.8 What the firmware sends and when it stays silent

| Situation | What is sent for that bin |
|---|---|
| Both sensors good and calibrated | weight, fill and distance |
| Ultrasonic fails (no echo, too few pings, beyond empty) | **weight only**: `fill_level_percent` and `distance_cm` are `null` |
| Load cell fails (HX711 silent, saturated, overload, negative weight) | **fill only**: `weight_kg` is `null` |
| Distances still placeholders (`empty`/`full` not measured) | no fill; weight only |
| Not tared, no scale factor, or rating not entered | no weight; fill only |
| Nothing usable | **no payload** (the backend would answer 422 `NO_MEASUREMENT`) |
| Weight a little below zero (under 2 % of the rating) | sent as `0.00`; a clearly negative weight is withheld (the backend accepts 0 and above only) |

Unlike the single-bin sketch, nothing is sent from an uncalibrated sensor: the backend turns a weight or fill level at the collection threshold into an automatic collection request.
One bin's failure never stops the other: each bin has its own flags, health, queue, key and retry clock, and a sensor silent for 3 cycles is probed only every 5 s, doubling up to 60 s, so it cannot slow the other bin.

### 12.9 Sequential pinging

A single `PingGuard` is the only code that decides when a ping may start: one ping in the air at a time, 60 ms between pings of one sensor, **at least 100 ms of silence between bin A's last ping and bin B's first**.
A cycle is ping A (5 pings), ping B (5 pings), then both load cells: about 2.6 s when healthy, so the measurement interval is 3 s (a compile-time check refuses less). The telemetry interval is per bin and unchanged (30 s).

### 12.10 Two-bin test checklist (all **NOT RUN**; bench tests need hardware; T1 is done, see 12.1)

| # | Check | Pass when |
|---|---|---|
| T1 | `arduino-cli compile` of the dual sketch; record versions | no errors |
| T2 | Wire only bin A and use `a ...` commands | behaves like the single-bin sketch |
| T3 | Add bin B; measure both divider junctions while the sensors ping | about 3.3 V, never 5 V on a GPIO |
| T4 | GPIO 27, 34, 35 and 16 on the real board | as designed |
| T5 | Cover sensor A, then B, while the other reads a still target | the other reading does not move beyond its normal noise |
| T6 | Log ping timestamps | never two pings in flight; gaps at least 60 ms and 100 ms |
| T7 | Calibrate A, then B (5 and 10 kg cells if available) | each within about 1 % of its rating; A's calibration does not change B's |
| T8 | Power-cycle | both calibrations return; `bintest` unchanged |
| T9 | Unplug the HC-SR04 of one bin, then its load cell | that bin keeps sending the other signal; the other bin is unaffected |
| T10 | Dry run with telemetry on | two JSON payloads, each with its own `bin_id` |
| T11 | Real send to **test** bins with **test** keys | two bins appear with independent values |
| T12 | Send B's reading with A's key (test setup only) | 403 `BIN_MISMATCH` |
| T13 | Revoke B's key | B reports 401 and stops; A continues |
| T14 | Wi-Fi outage of 2 minutes | queues deliver afterwards (readings older than 4 minutes are dropped) |

### 12.11 Bring-up and demonstration procedure (written 2026-12-23; **nothing in it has been done on hardware**)

Do the steps in order and stop at the first step that fails. Write the result of each step in the checklist (12.10); do not mark one done that you did not do.

**A. Before power**
1. Check each load cell against its manufacturer's diagram (3.4), then wire both HX711 boards. Wire the two HC-SR04 with their **own** 1 kΩ + 2 kΩ dividers (12.3).
2. With the ESP32 **unplugged**, power the HC-SR04 from 5 V and measure each divider junction while the sensor pings: about 3.3 V, never above 3.6 V. Only then connect it to GPIO 26 / 34.
3. Mount the load cell so only the platform load passes through it (4.2, 12.4). Keep the two bins' platforms mechanically separate.

**B. Upload (the default build sends nothing)**
```
arduino-cli compile --fqbn esp32:esp32:esp32 hardware/esp32_dual_bin
arduino-cli upload  --fqbn esp32:esp32:esp32 -p <your COM port> hardware/esp32_dual_bin
arduino-cli monitor -p <your COM port> -c baudrate=115200
```
`ENABLE_TELEMETRY` is `0` and no `secrets.h` is needed: the board only prints readings. The default binary contains no Wi-Fi or HTTP call (checked with `nm`).

**C. Sensors, one bin at a time (type `help` to list commands)**
1. Bin A only plugged in: `a show`. The ultrasonic distance should move when you move a hand 20-100 cm in front of it; the raw HX711 value (`a raw`) should change when you press the platform.
2. Calibrate bin A with the **other bin's platform empty and still**: `a rated 5` (or `10`, the cell you bought), empty platform: `a tare`; put a known mass on it, for example 1.000 kg from a kitchen scale: `a cal 1.0`; measure the empty distance with a ruler: put the bin lid sensor at its mounting height, `a empty`; fill to the level that counts as 100 % and `a full`; then `a save`.
3. Check: with the known mass the weight should read within about 1 % of the cell's rating (5 kg cell: within 0.05 kg); remove it: back to 0.00 (a little below zero is normal and is sent as 0.00).
4. Repeat 1-3 for `b ...`. Then check that touching bin B's platform does not change bin A's reading, and that `a show` still shows A's calibration (checklist T5, T7).
5. Power-cycle: both calibrations must come back (T8). Covering one HC-SR04 must not change the other bin's readings.
6. Failure tests (T9): unplug bin B's HC-SR04: B keeps showing weight only, A is unaffected. Plug it in and unplug B's load cell: B shows fill only. Unplug both: B sends nothing, A is unaffected.

**D. Telemetry, first as a dry run, then against a local TEST backend only**
1. Register two **test** bins on your **local** backend (never the shared project): `IND-001` (`rated_kg` 5 or 10 to match) and `IND-002`, then issue one key for each (`POST /api/smart-bins/{bin_id}/devices`); the key is shown once. Use **two different** keys.
2. Copy `secrets.example.h` to `secrets.h` (git-ignored): Wi-Fi, `TELEMETRY_URL` of the machine running the backend, the two keys. Never commit it and never paste keys into chat.
3. Set `ENABLE_TELEMETRY 1`, keep `TELEMETRY_DRY_RUN 1`, upload, and read the serial output: two JSON lines, each with its own `bin_id`, matching the shapes in 12.8 (T10).
4. Only then set `TELEMETRY_DRY_RUN 0`. A plain `http://` URL on a lab network additionally needs `TELEMETRY_ALLOW_PLAIN_HTTP`; a public HTTPS host needs `TELEMETRY_ROOT_CA`. Upload again: both bins appear in the municipal dashboard with independent values (T11).
5. Failure tests: swap the keys in `secrets.h` (a reading with the other bin's key is refused, 403 `BIN_MISMATCH`, T12); revoke bin B's key (B logs 401 and stops, A continues, T13); switch the router off for 2 minutes (both queues deliver afterwards, T14).

**E. Dual-bin demonstration (10 minutes, after C and D passed once in private)**
1. Show the two bins side by side with their `IND-001` / `IND-002` labels and say what each sensor measures (ultrasonic = how full, load cell = how heavy).
2. Dashboard, Smart Bins: both rows show LIVE values. Put a 1 kg mass in bin A: its weight moves, bin B's does not. Cover bin B's ultrasonic sensor: B's fill changes, A's does not.
3. Raise bin A's fill to 75 % (WARNING) and then 90 % (CRITICAL; it clears again below 70 %): an alert appears and the collection threshold (90 % of fill, or of `capacity_kg` for weight) opens a collection cycle. The request is sent to the fleet service only when the dispatch integration is deliberately enabled on a test setup (`BIN_FLEET_URL`); with it off, say so: the cycle is recorded and shown, nothing is sent.
4. Unplug bin B's load cell on camera: B keeps reporting fill, the dashboard shows weight "No data" for B, bin A is unaffected. Unplug bin B's power or Wi-Fi for longer than 3 reporting intervals: bin B turns OFFLINE with an alert, bin A stays online.
5. Close with what is **not** proven: long-term accuracy, temperature drift, outdoor ultrasonic range and waterproofing, a power measurement.
