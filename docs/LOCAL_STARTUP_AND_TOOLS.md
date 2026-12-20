# Local startup, and the tools needed for the firmware

Windows PowerShell, from the repository root. The repository's Python environment is `venv\` (Python 3.11). Nothing here deploys, applies a
migration, or turns on an integration URL.

## 1. Which Supabase project?

The backend needs a Supabase project to talk to. **Do not point a local run of this branch at the shared project** (`urhrlenxavrdiwkkrecv`):
migration 008 is not applied there, and Luzain coordinates what is applied to it. Use a personal development project, apply
`supabase/migrations/001`..`008` to it yourself (in the order 001, 002, 003, 004, 006, 007, 005, 008), and put its keys in the git-ignored files:

```powershell
copy backend\.env.example backend\.env        # then edit: SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY (backend only), CORS_ORIGINS
copy frontend\.env.example frontend\.env      # then edit: VITE_SUPABASE_URL, VITE_SUPABASE_ANON_KEY (public key only), VITE_API_URL
```

Never put the service-role key in `frontend\.env` or in firmware. `.env` and `secrets.h` are git-ignored; do not commit them. See
[SUPABASE_SETUP.md](SUPABASE_SETUP.md) for creating the project and the first admin account. Without a project you can still run all the
automated tests (section 5) and the frontend (the dashboard then shows its labelled demo bins).

## 2. Shared backend (main API, port 8000)

```powershell
.\venv\Scripts\Activate.ps1
cd backend
pip install -r requirements.txt               # first time only
uvicorn app.main:app --reload --port 8000     # http://localhost:8000/health
```

This serves the Member 3 routes, the Member 2 fleet routes **and** the Member 1 device and admin routes
(`/api/telemetry/readings`, `/api/smart-bins/...`). Leave `BIN_API_URL` and `BIN_API_KEY` empty: Member 3's complaint page keeps its
labelled mock bins. Check `http://localhost:8000/docs` for the routes.

**The Member 1 collection requests (new) are off by default.** `BIN_FLEET_URL` and `FLEET_MEMBER1_KEY` in `backend\.env` stay **empty** unless you are running the hosted-style checks against a **non-production** Member 2 instance on purpose
(for example `BIN_FLEET_URL=http://localhost:8001` for a second local fleet process): with them empty the dashboard still shows collection cycles, marked "Dispatch integration is switched off", and nothing is sent. The Member 1 backend now needs **migrations 008 and 009**
applied to whatever database you run it against; never apply them to the shared project yourself (Luzain coordinates). Never put the key in a tracked file; `backend\.env` is git-ignored.

## 3. Separate bin service (port 8100)

Only needed to test `GET /api/bins/{bin_id}` (the lookup Member 3's complaint page calls). It reads the same `backend\.env`. It must be a
different process from the main API, whose admin route has the same path.

```powershell
# second terminal
.\venv\Scripts\Activate.ps1
cd backend
# choose a long random value for the test; do not reuse a real secret
$env:BIN_API_KEY = "<random test value>"
uvicorn app.smartbins.service_app:app --port 8100     # http://localhost:8100/health  ->  {"status":"healthy","service":"bin-service"}
```

To make Member 3's complaint page use it, **in a local, throwaway backend only**, also set `BIN_API_URL=http://localhost:8100` and the same
`BIN_API_KEY` in that backend's environment before starting it. Never put these in the shared or hosted configuration until the bin service
is deployed and verified.

## 4. Frontend (port 5173)

```powershell
# third terminal
cd frontend
npm install            # first time only
npm run dev            # http://localhost:5173
```

Sign in as an administrator and open `http://localhost:5173/municipal`. Bins, map, alerts and analytics read `/api/smart-bins` on the
main API (`VITE_API_URL`). With no bins registered you see "No bins are registered yet"; if the API cannot be reached (or 008 is not
applied) you see the labelled demo bins and the error. Register a bin and issue a key as in [SMART_BIN_BACKEND.md](SMART_BIN_BACKEND.md)
(or steps 2-5 of [HOSTED_VERIFICATION_CHECKLIST.md](HOSTED_VERIFICATION_CHECKLIST.md), pointed at `http://localhost:8000`). Without hardware,
send readings by hand with `curl`/Invoke-RestMethod to `POST /api/telemetry/readings` using the issued key.

## 5. Automated tests (no Supabase, no network, no hardware)

```powershell
cd backend;            ..\venv\Scripts\python.exe -m pytest -q           # expect 1238 passed, 8 skipped (the collection, dispatch and dual-bin firmware tests are included)
cd supabase\tests;     npm install; npm test                              # PGlite, expect 476 passed (migrations 008 and 009 included)
cd frontend;           npm test; npm run lint; npm run build              # expect 248 passed
```

These are **LOCAL** results. They do not prove the hosted project or a device.

## 6. Tools needed to compile and upload the ESP32 firmware

The firmware has been compiled (see HARDWARE_SETUP.md section 1) but never uploaded or run. Full wiring and procedure are in
[HARDWARE_SETUP.md](HARDWARE_SETUP.md) sections 3, 6 and 7.

| Need | Detail |
|---|---|
| Hardware | ESP32 DevKit V1 (ESP-WROOM-32), HC-SR04 (5 V version, with the ECHO divider), HX711, one 5 kg or 10 kg full-bridge 4-wire load cell, breadboard, jumper wires, a **USB data cable** (a charge-only cable shows no port) |
| IDE | **Arduino IDE 2.x** (arduino.cc), or `arduino-cli` |
| Board package | **"esp32 by Espressif Systems"**, from `https://espressif.github.io/arduino-esp32/package_esp32_index.json`; board **ESP32 Dev Module** (`esp32:esp32:esp32`). Write down the version you install: it is not recorded anywhere yet |
| Library | **HX711** by Bogdan Necula (bogde) from the Library Manager. `WiFi`, `HTTPClient`, `WiFiClientSecure`, `Preferences` and `time` come with the board package |
| USB-UART driver | **CP2102** (Silicon Labs) or **CH340/CH341**, whichever chip is printed on the board, if no serial port appears |
| Serial monitor | 115200 baud, line ending Newline |
| Soldering | iron and solder for the load cell wires (unless the HX711 has screw terminals); a multimeter to confirm 3.3 V on the ECHO junction before connecting the board |
| Optional | `g++` to run the PC arithmetic test: `g++ -std=c++11 -Wall -Wextra -o test_bin_math hardware/tests/test_bin_math.cpp` (also never run yet) |
| Server side | the bin registered with the same id as `BIN_ID` in `config.h`, a device key issued for it, and the API host's root CA (for HTTPS) |

Command-line build (once the core and library are installed):
`arduino-cli compile --fqbn esp32:esp32:esp32 hardware/esp32_sensor_test`

**Two bins on one board** (`hardware/esp32_dual_bin/`, written, **never compiled**; parts and wiring in [HARDWARE_SETUP.md](HARDWARE_SETUP.md) section 12): one ESP32 DevKit V1, 2 HC-SR04 (5 V), 2 HX711, 2 load cells (5 kg or 10 kg each),
2 x 1 kΩ and 2 x 2 kΩ resistors (one divider per ECHO), 2 bins, 4 mounting plates, 4 spacers, 2 screw sets, 2 overload stops, a larger breadboard, a USB data cable and a 5 V supply of at least 1 A.
```
arduino-cli core update-index
arduino-cli core install esp32:esp32
arduino-cli lib install HX711
arduino-cli compile --fqbn esp32:esp32:esp32 hardware/esp32_dual_bin     # PENDING: expect to fix whatever the first compile reports
g++ -std=c++11 -Wall -Wextra -o test_dual_core hardware/tests/test_dual_core.cpp && ./test_dual_core    # optional PC test, PENDING
```
For telemetry copy `hardware/esp32_dual_bin/secrets.example.h` to `secrets.h` (git-ignored) and give **each bin its own device key**.

Steps, in order:

1. Install the IDE, driver, board package and library; open `hardware/esp32_sensor_test/esp32_sensor_test.ino`.
2. Copy `secrets.example.h` to `secrets.h` (git-ignored) **only when you are ready to send data**. Put in Wi-Fi, the telemetry URL
   (`https://<api-host>/api/telemetry/readings`), the **device key (`bdk_...`, never a Supabase key)** and the root CA.
3. **Verify** first (this is the first real compile; fix whatever it reports), then **Upload** (hold BOOT if it hangs on "Connecting...").
4. Calibrate over serial, then `save`: `rated 5` or `rated 10`, `tarekg`, `tare`, `cal <kg>`, `empty`, `full`, `interval 30`.
5. Leave `ENABLE_TELEMETRY 0` until the readings look right; then dry run (`ENABLE_TELEMETRY 1`, `TELEMETRY_DRY_RUN 1`) and compare the printed
   JSON with the contract; only then `TELEMETRY_DRY_RUN 0`.
