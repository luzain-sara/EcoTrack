// config.h - every value you may need to change lives here (or is saved from the serial monitor).
// STATUS: hardware-test configuration. NOT compiled and NOT yet run on real hardware.
#pragma once
#include <stdint.h>

#define FIRMWARE_VERSION "0.1.0-hardware-test"

// ---------------------------------------------------------------- identity
// Proposed physical bin id (matches Member 1's sample ids such as IND-001; fits Member 3's complaints.bin_id and
// Member 2's source_id limits). Vaishnavi still has to confirm the registry.
#define BIN_ID "IND-001"      // must equal the bin id registered in the backend (POST /api/smart-bins); a key is valid for ONE bin only

// ---------------------------------------------------------------- pins (see docs/HARDWARE_SETUP.md)
constexpr uint8_t PIN_TRIG    = 25;   // ESP32 output -> HC-SR04 TRIG (3.3 V is enough to trigger it)
constexpr uint8_t PIN_ECHO    = 26;   // ESP32 input  <- HC-SR04 ECHO THROUGH the 1k/2k divider (never directly: ECHO is 5 V)
constexpr uint8_t PIN_HX_DOUT = 32;   // HX711 DOUT -> ESP32 input
constexpr uint8_t PIN_HX_SCK  = 33;   // ESP32 output -> HX711 SCK

// ---------------------------------------------------------------- ultrasonic (HC-SR04)
constexpr float    TEMPERATURE_C       = 25.0f;     // speed of sound correction; 1 degree C is about 0.18 % of distance
constexpr uint32_t ECHO_TIMEOUT_US     = 30000;     // 30 ms = about 5 m; the sensor itself reaches about 4 m
constexpr float    MIN_VALID_CM        = 2.0f;      // HC-SR04 blind zone: nearer readings are not trustworthy
constexpr float    MAX_VALID_CM        = 400.0f;
constexpr int      PINGS_PER_READING   = 5;         // median of this many pings (max 15)
constexpr int      MIN_VALID_PINGS     = 3;         // fewer usable pings than this = the reading is rejected
constexpr uint32_t PING_GAP_MS         = 60;        // HC-SR04 needs about 60 ms between pings
constexpr float    BEYOND_EMPTY_TOL_CM = 8.0f;      // farther than "empty" + this = suspicious (sensor tilted / lid open)

// Placeholders until you measure YOUR bin and save with the `empty` and `full` commands.
constexpr float DEFAULT_EMPTY_DISTANCE_CM = 60.0f;  // sensor face to the bottom of the EMPTY bin
constexpr float DEFAULT_FULL_DISTANCE_CM  = 8.0f;   // sensor face to the surface when the bin counts as 100 % full
constexpr float MIN_EMPTY_FULL_SPAN_CM    = 5.0f;   // `empty` must exceed `full` by at least this

// ---------------------------------------------------------------- load cell (HX711, channel A, gain 128)
constexpr uint32_t HX_READY_TIMEOUT_MS = 200;       // per sample; the HX711 delivers 10 samples/s at its default rate
constexpr int      HX_SAMPLES          = 8;         // averaged per reading
constexpr int      TARE_SAMPLES        = 16;
constexpr int      CAL_SAMPLES         = 16;
// RATED CAPACITY IS NOT DECIDED: the load cell will be 5 kg OR 10 kg, chosen when it is bought. Nothing below assumes which.
// The real value is entered once from the serial monitor (`rated 5` or `rated 10`) and saved in flash; until then the sketch
// uses the smaller candidate as a placeholder (the safe direction) and flags every reading RATED_UNSET.
constexpr float    LOAD_CELL_RATED_KG_DEFAULT = 5.0f;   // placeholder only
constexpr float    MIN_RATED_KG        = 5.0f;          // `rated` accepts values in this range: the agreed cell is 5 kg or 10 kg
constexpr float    MAX_RATED_KG        = 10.0f;
constexpr float    NEAR_OVERLOAD_FRACTION      = 0.90f; // (waste + platform + bin) at or above this share of the rating = NEAR_OVERLOAD
constexpr float    MIN_CAL_FRACTION_OF_RATED   = 0.10f; // a calibration weight below this share of the rating gives a poor scale factor (warning)
constexpr float    DEADBAND_FRACTION_OF_RATED  = 0.002f; // |weight| below 0.2 % of the rating prints as 0.00 (5 kg: 10 g, 10 kg: 20 g)
constexpr float    UNSTABLE_FRACTION_OF_RATED  = 0.01f;  // sample spread above 1 % of the rating = "unstable" (5 kg: 50 g, 10 kg: 100 g)
constexpr float    MIN_CAL_COUNTS      = 2000.0f;   // a calibration weight must move the reading by at least this

// ---------------------------------------------------------------- reporting
constexpr uint32_t READ_INTERVAL_MS    = 1000;      // how often the serial monitor shows a reading
constexpr uint32_t REPORT_INTERVAL_MS  = 30000;     // DEFAULT telemetry interval: one payload per 30 s. Change it without reflashing: `interval <seconds>` + `save`
constexpr uint32_t MIN_REPORT_INTERVAL_S = 5;       // the backend registry accepts 5..3600 s (report_interval_seconds); keep the registry value equal to this one,
constexpr uint32_t MAX_REPORT_INTERVAL_S = 3600;    // the bin is marked OFFLINE after offline_after_seconds (default 3 x 30 s) without a report
constexpr float    LEVEL_WARNING_PCT   = 75.0f;     // local display only: the BACKEND decides warning / critical / alerts (defaults 75 / 90, clear 70, per bin)
constexpr float    LEVEL_CRITICAL_PCT  = 90.0f;

// ---------------------------------------------------------------- network telemetry (OFF by default)
// 0 = the sketch never touches Wi-Fi or HTTP (the default and the right setting for the first hardware tests).
// 1 = include telemetry.h. Even then nothing is sent while TELEMETRY_DRY_RUN is 1, and nothing is ever sent
//     until secrets.h holds an endpoint and a device key that Vaishnavi has approved.
#define ENABLE_TELEMETRY 0
#define TELEMETRY_DRY_RUN 1
