// config.h (DUAL BIN) - every value you may need to change lives here (or is saved from the serial monitor, per bin).
// STATUS: hardware-test configuration for ONE ESP32 reading TWO bins. COMPILED for esp32:esp32:esp32 (2026-12-20, arduino-cli 1.6.1, board package esp32:esp32 4.0.0, library HX711 0.7.0 (bogde)) but NOT flashed and NOT yet run on real hardware.
// The single-bin sketch in ../esp32_sensor_test/ is untouched; flash it again to go back to one bin.
#pragma once
#include <stdint.h>

#define FIRMWARE_VERSION "0.2.0-dual-bin"

// ---------------------------------------------------------------- identity
// Two physical bins, two backend registrations, two device keys (keys live in secrets.h, never here).
// Each id must equal the id registered in the backend (POST /api/smart-bins); a device key is valid for ONE bin only.
#define BIN_ID_A "IND-001"
#define BIN_ID_B "IND-002"

// ---------------------------------------------------------------- pins (see docs/HARDWARE_SETUP.md, "Two bins on one ESP32")
// Bin A keeps the single-bin pins, so a board wired for one bin stays correct and bin B is purely additive.
constexpr uint8_t PIN_A_TRIG    = 25;   // output -> HC-SR04 A TRIG
constexpr uint8_t PIN_A_ECHO    = 26;   // input  <- HC-SR04 A ECHO THROUGH divider A (1k + 2k). Never directly: ECHO is 5 V
constexpr uint8_t PIN_A_HX_DOUT = 32;   // input  <- HX711 A DT
constexpr uint8_t PIN_A_HX_SCK  = 33;   // output -> HX711 A SCK
constexpr uint8_t PIN_B_TRIG    = 27;   // output -> HC-SR04 B TRIG
constexpr uint8_t PIN_B_ECHO    = 34;   // input-only pin <- HC-SR04 B ECHO THROUGH divider B (its own 1k + 2k)
constexpr uint8_t PIN_B_HX_DOUT = 35;   // input-only pin <- HX711 B DT
constexpr uint8_t PIN_B_HX_SCK  = 16;   // output -> HX711 B SCK

constexpr int NUM_BINS = 2;

// Compile-time guards: eight different pins, outputs only where the pin can drive, no strapping / flash / serial pins.
constexpr bool pinCanOutput(int p) { return p == 13 || p == 16 || p == 17 || p == 18 || p == 19 || p == 21 || p == 22 || p == 23 || p == 25 || p == 26 || p == 27 || p == 32 || p == 33; }
constexpr bool pinCanInput(int p)  { return pinCanOutput(p) || p == 34 || p == 35 || p == 36 || p == 39; }
constexpr int  popcount64(uint64_t v) { return v == 0 ? 0 : (int)(v & 1) + popcount64(v >> 1); }
constexpr uint64_t pinBit(int p) { return (uint64_t)1 << p; }
constexpr uint64_t PIN_MASK = pinBit(PIN_A_TRIG) | pinBit(PIN_A_ECHO) | pinBit(PIN_A_HX_DOUT) | pinBit(PIN_A_HX_SCK) | pinBit(PIN_B_TRIG) | pinBit(PIN_B_ECHO) | pinBit(PIN_B_HX_DOUT) | pinBit(PIN_B_HX_SCK);
static_assert(popcount64(PIN_MASK) == 8, "the eight signal pins must all be different: two bins never share a line");
static_assert(pinCanOutput(PIN_A_TRIG) && pinCanOutput(PIN_A_HX_SCK) && pinCanOutput(PIN_B_TRIG) && pinCanOutput(PIN_B_HX_SCK), "TRIG and SCK must be output-capable pins (GPIO 34-39 are input-only)");
static_assert(pinCanInput(PIN_A_ECHO) && pinCanInput(PIN_A_HX_DOUT) && pinCanInput(PIN_B_ECHO) && pinCanInput(PIN_B_HX_DOUT), "ECHO and DOUT must be input-capable pins");

// ---------------------------------------------------------------- ultrasonic (HC-SR04)
constexpr float    TEMPERATURE_C       = 25.0f;     // speed of sound correction; 1 degree C is about 0.18 % of distance
constexpr uint32_t ECHO_TIMEOUT_US     = 30000;     // 30 ms = about 5 m; a missing sensor can never block longer than this
constexpr float    MIN_VALID_CM        = 2.0f;      // HC-SR04 blind zone
constexpr float    MAX_VALID_CM        = 400.0f;
constexpr int      PINGS_PER_READING   = 5;         // median of this many pings (max 15)
constexpr int      MIN_VALID_PINGS     = 3;         // fewer usable pings than this = no distance
constexpr uint32_t PING_GAP_MS         = 60;        // between two pings of the SAME sensor
constexpr uint32_t BIN_SWITCH_GAP_MS   = 100;       // silence between the last ping of one bin and the first of the other (echoes fade)
constexpr float    BEYOND_EMPTY_TOL_CM = 8.0f;

// Placeholders until you measure YOUR bins and save with `a empty` / `a full` (and the same for b).
constexpr float DEFAULT_EMPTY_DISTANCE_CM = 60.0f;
constexpr float DEFAULT_FULL_DISTANCE_CM  = 8.0f;
constexpr float MIN_EMPTY_FULL_SPAN_CM    = 5.0f;

// ---------------------------------------------------------------- load cells (HX711 x2, channel A, gain 128)
constexpr uint32_t HX_READY_TIMEOUT_MS = 200;
constexpr int      HX_SAMPLES          = 8;
constexpr int      TARE_SAMPLES        = 16;
constexpr int      CAL_SAMPLES         = 16;
// Each bin's load cell is 5 kg OR 10 kg (they may differ). Nothing below assumes which: `a rated 5` / `b rated 10`, saved per bin.
constexpr float    LOAD_CELL_RATED_KG_DEFAULT = 5.0f;   // placeholder only; a bin whose rating was never entered sends NO weight
constexpr float    MIN_RATED_KG        = 5.0f;
constexpr float    MAX_RATED_KG        = 10.0f;
constexpr float    NEAR_OVERLOAD_FRACTION      = 0.90f;
constexpr float    MIN_CAL_FRACTION_OF_RATED   = 0.10f;
constexpr float    DEADBAND_FRACTION_OF_RATED  = 0.002f;
constexpr float    NEGATIVE_NOISE_FRACTION_OF_RATED = 0.02f; // a weight this far below zero (or less) is noise: reported as 0; further below = fault, no weight
constexpr float    UNSTABLE_FRACTION_OF_RATED  = 0.01f;
constexpr float    MIN_CAL_COUNTS      = 2000.0f;

// ---------------------------------------------------------------- scheduling and recovery
// One measurement cycle = ping A, wait, ping B, read HX711 A, read HX711 B: about 2.6 s with both bins healthy.
constexpr uint32_t READ_INTERVAL_MS    = 3000;      // never below 3 s for two bins (the cycle itself takes about 2.6 s)
static_assert(READ_INTERVAL_MS >= 3000, "two bins need a display/measurement interval of at least 3 s");
constexpr uint32_t REPORT_INTERVAL_MS  = 30000;     // DEFAULT telemetry interval PER BIN: change with `a interval <s>` / `b interval <s>` + save
constexpr uint32_t MIN_REPORT_INTERVAL_S = 5;       // the backend registry accepts 5..3600 s (report_interval_seconds)
constexpr uint32_t MAX_REPORT_INTERVAL_S = 3600;
constexpr float    LEVEL_WARNING_PCT   = 75.0f;     // local display only: the BACKEND decides levels, alerts and collection requests
constexpr float    LEVEL_CRITICAL_PCT  = 90.0f;

// A sensor that answers nothing is probed less and less often, so a dead sensor on one bin cannot slow the other bin down.
constexpr uint8_t  PROBE_AFTER_FAILURES = 3;        // this many silent cycles in a row, then back off
constexpr uint32_t PROBE_BASE_MS        = 5000;
constexpr uint32_t PROBE_MAX_MS         = 60000;

// ---------------------------------------------------------------- network telemetry (OFF by default)
// 0 = the sketch never touches Wi-Fi or HTTP (the default and the right setting for the first hardware tests).
// 1 = include telemetry.h. Even then nothing is sent while TELEMETRY_DRY_RUN is 1, and nothing is ever sent until
//     secrets.h holds an endpoint and TWO device keys (one per bin) that an official issued.
#define ENABLE_TELEMETRY 0
#define TELEMETRY_DRY_RUN 1

constexpr uint32_t QUEUE_MAX_AGE_MS     = 240000;   // a reading older than this is dropped unsent (the backend ignores device times more than 5 min off)
constexpr uint8_t  SEND_MAX_ATTEMPTS    = 20;       // per reading, then it is dropped
constexpr uint32_t SEND_RETRY_MIN_MS    = 2000;     // per bin, doubling after each failed attempt
constexpr uint32_t SEND_RETRY_MAX_MS    = 30000;
constexpr uint32_t WIFI_RETRY_MIN_MS    = 5000;
constexpr uint32_t WIFI_RETRY_MAX_MS    = 60000;
constexpr uint16_t HTTP_TIMEOUT_MS      = 5000;
