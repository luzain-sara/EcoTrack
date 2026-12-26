# hardware/

Standalone test firmware for the EcoTrack smart bin (ESP32 DevKit V1 + HC-SR04 + HX711 + 5 kg or 10 kg load cell, capacity decided at purchase). Bin id `IND-001` (proposed).

* **Start here:** [docs/HARDWARE_SETUP.md](../docs/HARDWARE_SETUP.md) (parts, wiring, Arduino setup, calibration, troubleshooting, checklist).
* **Data contract and open questions for Member 1:** [docs/HARDWARE_INTEGRATION.md](../docs/HARDWARE_INTEGRATION.md).
* `esp32_sensor_test/`: the Arduino sketch. Serial monitor only; Wi-Fi/HTTP code is off by default and not connected to any endpoint.
* `tests/test_bin_math.cpp`: PC unit test of the arithmetic.
* `esp32_dual_bin/`: the **two-bin** variant (one ESP32, two HC-SR04, two HX711, two 5 kg or 10 kg load cells; bin ids `IND-001` and `IND-002`). Approved by Luzain; the single-bin sketch above is unchanged. See [docs/HARDWARE_SETUP.md](../docs/HARDWARE_SETUP.md) section 12.
* `tests/test_dual_core.cpp`: PC unit test of the two-bin decisions (run, passes; covers uptime above 2^31 and a scripted outage). `tests/emit_payloads.cpp`: prints the payloads the real firmware code builds, posted to the backend by `backend/tests/test_smartbins_firmware_emitted.py`.
* Step-by-step bring-up (upload, calibration, physical tests, demo): [docs/HARDWARE_SETUP.md](../docs/HARDWARE_SETUP.md) section 12.11.

**Status:** written before the hardware arrived. The dual-bin sketch (and the single-bin sketch) **compile** for `esp32:esp32:esp32` with arduino-cli 1.6.1, board package esp32:esp32 4.0.0, library HX711 0.7.0 (bogde); the host tests build and pass (re-checked 2026-12-23). **Neither has been flashed or physically tested.**
Never put Wi-Fi passwords or keys in tracked files: copy `secrets.example.h` to `secrets.h` (git-ignored) only if you enable telemetry.
