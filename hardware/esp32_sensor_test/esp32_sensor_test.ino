/*
  EcoTrack smart bin - STANDALONE hardware test sketch (ESP32 DevKit V1 + HC-SR04 + HX711 + 5 kg or 10 kg load cell)

  What it does: reads the ultrasonic distance and the load cell, converts them to fill % and kilograms, and prints
  them to the serial monitor. Calibration is done from the serial monitor and saved in the ESP32's flash.
  What it does NOT do: it does not connect to Wi-Fi or to any backend unless you switch on ENABLE_TELEMETRY in
  config.h (off by default), and even then it only prints (dry run) until an endpoint has been approved.

  STATUS (keep this honest):
    - Written 2026-12-20 before the hardware arrived.
    - NOT physically tested. See docs/HARDWARE_SETUP.md section 1 for exactly what has and has not been checked.

  Serial monitor: 115200 baud, line ending "Newline". Type `help`.
*/
#include <Arduino.h>
#include <HX711.h>          // library "HX711" by Bogdan Necula (bogde), install from the Library Manager
#include <Preferences.h>    // part of the ESP32 board package
#include <time.h>
#include <string.h>
#include <stdlib.h>
#include "config.h"
#include "bin_math.h"
#if ENABLE_TELEMETRY
#include "telemetry.h"
#endif

// ------------------------------------------------------------------ data
constexpr uint16_t F_DIST_TIMEOUT = 1 << 0;   // no echo from any ping: sensor unplugged, nothing in range, or ECHO wiring wrong
constexpr uint16_t F_DIST_FEW     = 1 << 1;   // fewer than MIN_VALID_PINGS usable pings
constexpr uint16_t F_HX_TIMEOUT   = 1 << 2;   // HX711 never became ready: unplugged or SCK/DOUT wrong
constexpr uint16_t F_HX_SATURATED = 1 << 3;   // HX711 reading stuck at its limit: load cell wires wrong or open
constexpr uint16_t F_HX_UNSTABLE  = 1 << 4;   // samples disagree by more than UNSTABLE_FRACTION_OF_RATED of the rating
constexpr uint16_t F_W_UNCAL      = 1 << 5;   // no tare or no scale factor yet: weight is not reported
constexpr uint16_t F_D_UNCAL      = 1 << 6;   // empty/full distances are still the placeholders
constexpr uint16_t F_W_NEGATIVE   = 1 << 7;   // weight below -0.5 kg: re-tare, or the load cell is wired the other way round
constexpr uint16_t F_BEYOND_EMPTY = 1 << 8;   // farther than an empty bin can be
constexpr uint16_t F_RATED_UNSET  = 1 << 9;   // load cell capacity (5 or 10 kg) has not been entered: run `rated <kg>`
constexpr uint16_t F_NEAR_OVERLOAD = 1 << 10; // waste + platform + bin is close to the load cell rating
constexpr uint16_t F_OVERLOAD     = 1 << 11;  // waste + platform + bin exceeds the rating: reading not sent, remove weight

struct Calibration {
  long  offset;        // raw counts with the empty bin on the platform (tare)
  float countsPerKg;   // raw counts per kilogram; 0 = not calibrated
  float emptyCm;       // sensor face to the bottom of the empty bin
  float fullCm;        // sensor face to the surface at 100 %
  bool  tared;
  bool  emptySet;
  bool  fullSet;
  float ratedKg;       // load cell capacity, entered with `rated <kg>` (5 or 10 kg: decided when the part is bought)
  bool  ratedSet;
  float platformBinKg; // weight of platform + bin on a kitchen scale (`tarekg`); counts against the rating
  uint32_t reportIntervalS; // seconds between payloads (`interval <s>`); the backend registry's report_interval_seconds should match
};

struct Reading {
  float    distanceCm;   // NAN = no valid distance
  int      validPings;
  float    fillPct;      // NAN = unknown
  bool     rawOk;
  double   rawMean;
  long     rawSpread;
  float    weightKg;     // NAN = unknown / not calibrated
  uint16_t flags;
};

static HX711       loadCell;
static Preferences prefs;
static Calibration cal;
static bool        showRaw = true;
static bool        haveReading = false;
static Reading     lastReading;
static uint32_t    lastReadMs = 0;
static uint32_t    lastReportMs = 0;

static const char* PREFS_NS = "bintest";

// ------------------------------------------------------------------ calibration storage
static void resetCalibrationInMemory() {
  cal.offset = 0;
  cal.countsPerKg = 0.0f;
  cal.emptyCm = DEFAULT_EMPTY_DISTANCE_CM;
  cal.fullCm = DEFAULT_FULL_DISTANCE_CM;
  cal.tared = false;
  cal.emptySet = false;
  cal.fullSet = false;
  cal.ratedKg = LOAD_CELL_RATED_KG_DEFAULT;
  cal.ratedSet = false;
  cal.platformBinKg = 0.0f;
  cal.reportIntervalS = REPORT_INTERVAL_MS / 1000;
}

static void loadCalibration() {
  resetCalibrationInMemory();
  if (!prefs.begin(PREFS_NS, true)) return;     // nothing saved yet
  cal.tared = prefs.getBool("tared", false);
  cal.offset = prefs.getLong("offset", 0);
  cal.countsPerKg = prefs.getFloat("scale", 0.0f);
  cal.emptySet = prefs.getBool("emptySet", false);
  cal.fullSet = prefs.getBool("fullSet", false);
  cal.emptyCm = prefs.getFloat("empty", DEFAULT_EMPTY_DISTANCE_CM);
  cal.fullCm = prefs.getFloat("full", DEFAULT_FULL_DISTANCE_CM);
  cal.ratedKg = prefs.getFloat("rated", LOAD_CELL_RATED_KG_DEFAULT);
  cal.ratedSet = prefs.getBool("ratedSet", false);
  cal.platformBinKg = prefs.getFloat("binKg", 0.0f);
  cal.reportIntervalS = prefs.getUInt("interval", REPORT_INTERVAL_MS / 1000);
  if (cal.reportIntervalS < MIN_REPORT_INTERVAL_S || cal.reportIntervalS > MAX_REPORT_INTERVAL_S) cal.reportIntervalS = REPORT_INTERVAL_MS / 1000;
  prefs.end();
}

static bool saveCalibration() {
  if (!prefs.begin(PREFS_NS, false)) return false;
  prefs.putBool("tared", cal.tared);
  prefs.putLong("offset", cal.offset);
  prefs.putFloat("scale", cal.countsPerKg);
  prefs.putBool("emptySet", cal.emptySet);
  prefs.putBool("fullSet", cal.fullSet);
  prefs.putFloat("empty", cal.emptyCm);
  prefs.putFloat("full", cal.fullCm);
  prefs.putFloat("rated", cal.ratedKg);
  prefs.putBool("ratedSet", cal.ratedSet);
  prefs.putFloat("binKg", cal.platformBinKg);
  prefs.putUInt("interval", cal.reportIntervalS);
  prefs.end();
  return true;
}

static bool weightIsCalibrated() { return cal.tared && cal.countsPerKg != 0.0f; }
static bool distanceIsCalibrated() { return cal.emptySet && cal.fullSet; }

// ------------------------------------------------------------------ HC-SR04
static float pingOnce() {
  digitalWrite(PIN_TRIG, LOW);
  delayMicroseconds(5);
  digitalWrite(PIN_TRIG, HIGH);
  delayMicroseconds(10);
  digitalWrite(PIN_TRIG, LOW);
  // pulseIn gives up after ECHO_TIMEOUT_US and returns 0, so a missing sensor can never block the sketch.
  unsigned long us = pulseIn(PIN_ECHO, HIGH, ECHO_TIMEOUT_US);
  return binmath::echoUsToCm((uint32_t)us, TEMPERATURE_C);
}

// Median of `pings` pings. `anyEcho` is true when at least one ping returned something (even out of range).
static void sampleDistance(int pings, float* medianCm, int* validCount, bool* anyEcho) {
  float v[binmath::MAX_SAMPLES];
  if (pings > binmath::MAX_SAMPLES) pings = binmath::MAX_SAMPLES;
  int echoes = 0;
  for (int i = 0; i < pings; i++) {
    v[i] = pingOnce();
    if (!isnan(v[i])) echoes++;
    delay(PING_GAP_MS);
    yield();
  }
  *validCount = binmath::medianOfValid(v, pings, MIN_VALID_CM, MAX_VALID_CM, medianCm);
  *anyEcho = echoes > 0;
}

// ------------------------------------------------------------------ HX711
// Average of up to n samples. Never waits longer than HX_READY_TIMEOUT_MS per sample, and gives up early when the
// chip does not answer at all (two timeouts in a row before any good sample), so a disconnected HX711 costs < 0.5 s.
static bool sampleRaw(int n, double* mean, long* spread, bool* saturated) {
  long mn = 0, mx = 0;
  double sum = 0.0;
  int got = 0, consecutiveTimeouts = 0;
  *saturated = false;
  for (int i = 0; i < n; i++) {
    if (!loadCell.wait_ready_timeout(HX_READY_TIMEOUT_MS)) {
      consecutiveTimeouts++;
      if (got == 0 && consecutiveTimeouts >= 2) break;
      continue;
    }
    consecutiveTimeouts = 0;
    long r = loadCell.read();
    if (binmath::rawSaturated(r)) { *saturated = true; continue; }
    if (got == 0) { mn = r; mx = r; } else { if (r < mn) mn = r; if (r > mx) mx = r; }
    sum += (double)r;
    got++;
    yield();
  }
  if (got < (n + 1) / 2) return false;
  *mean = sum / (double)got;
  *spread = mx - mn;
  return true;
}

// ------------------------------------------------------------------ one complete reading
static void takeReading(Reading* r) {
  r->distanceCm = NAN; r->validPings = 0; r->fillPct = NAN;
  r->rawOk = false; r->rawMean = 0.0; r->rawSpread = 0; r->weightKg = NAN; r->flags = 0;

  bool anyEcho = false;
  float median = NAN;
  sampleDistance(PINGS_PER_READING, &median, &r->validPings, &anyEcho);
  if (!anyEcho) r->flags |= F_DIST_TIMEOUT;
  if (r->validPings < MIN_VALID_PINGS) {
    r->flags |= F_DIST_FEW;
  } else {
    r->distanceCm = median;
    r->fillPct = binmath::fillPercent(median, cal.emptyCm, cal.fullCm);
    if (binmath::beyondEmpty(median, cal.emptyCm, BEYOND_EMPTY_TOL_CM)) r->flags |= F_BEYOND_EMPTY;
  }
  if (!distanceIsCalibrated()) r->flags |= F_D_UNCAL;

  bool saturated = false;
  r->rawOk = sampleRaw(HX_SAMPLES, &r->rawMean, &r->rawSpread, &saturated);
  if (saturated) r->flags |= F_HX_SATURATED;
  if (!r->rawOk) {
    if (!saturated) r->flags |= F_HX_TIMEOUT;
  } else if (!weightIsCalibrated()) {
    r->flags |= F_W_UNCAL;
  } else {
    r->weightKg = binmath::weightKg(r->rawMean, cal.offset, cal.countsPerKg, DEADBAND_FRACTION_OF_RATED * cal.ratedKg);
    float spreadKg = fabsf((float)r->rawSpread / cal.countsPerKg);
    if (spreadKg > UNSTABLE_FRACTION_OF_RATED * cal.ratedKg) r->flags |= F_HX_UNSTABLE;
    if (r->weightKg < -0.1f * cal.ratedKg) r->flags |= F_W_NEGATIVE;     // 10 % of the rating below zero: not just noise
    float load = binmath::loadFractionOfRated(r->weightKg, cal.platformBinKg, cal.ratedKg);
    if (!isnan(load) && load > 1.0f) r->flags |= F_OVERLOAD;
    else if (!isnan(load) && load >= NEAR_OVERLOAD_FRACTION) r->flags |= F_NEAR_OVERLOAD;
    if (!cal.ratedSet) r->flags |= F_RATED_UNSET;
  }
}

static bool readingUsable(const Reading& r) {
  return !isnan(r.distanceCm) && !isnan(r.fillPct) && !isnan(r.weightKg) && r.rawOk &&
         !(r.flags & (F_HX_SATURATED | F_BEYOND_EMPTY | F_OVERLOAD));
}

// ------------------------------------------------------------------ output
static void printFlags(uint16_t f) {
  if (!f) { Serial.print(" OK"); return; }
  if (f & F_DIST_TIMEOUT) Serial.print(" [DIST_TIMEOUT: no echo - check HC-SR04 power, TRIG/ECHO wiring and the divider]");
  if (f & F_DIST_FEW)     Serial.print(" [DIST_FEW_PINGS: too few usable echoes]");
  if (f & F_HX_TIMEOUT)   Serial.print(" [HX711_TIMEOUT: no data - check VCC, GND, DOUT(32), SCK(33)]");
  if (f & F_HX_SATURATED) Serial.print(" [HX711_SATURATED: input at its limit - check the four load cell wires on E+/E-/A+/A-]");
  if (f & F_HX_UNSTABLE)  Serial.print(" [UNSTABLE: samples disagree - vibration, loose wiring or moving load]");
  if (f & F_W_UNCAL)      Serial.print(" [WEIGHT_UNCALIBRATED: run `tare` then `cal <kg>`]");
  if (f & F_D_UNCAL)      Serial.print(" [DISTANCE_UNCALIBRATED: fill % uses placeholder empty/full values; run `empty` and `full`]");
  if (f & F_W_NEGATIVE)   Serial.print(" [NEGATIVE_WEIGHT: re-tare, or A+/A- are swapped]");
  if (f & F_BEYOND_EMPTY) Serial.print(" [BEYOND_EMPTY: farther than an empty bin - sensor tilted or lid open?]");
  if (f & F_RATED_UNSET)  Serial.print(" [RATED_UNSET: load cell capacity not entered - run `rated 5` or `rated 10`]");
  if (f & F_NEAR_OVERLOAD) Serial.print(" [NEAR_OVERLOAD: close to the load cell rating, remove weight]");
  if (f & F_OVERLOAD)     Serial.print(" [OVERLOAD: over the load cell rating - remove weight now; reading not usable]");
}

static void printReading(const Reading& r) {
  Serial.printf("[%lus] ", (unsigned long)(millis() / 1000UL));
  if (isnan(r.distanceCm)) Serial.print("dist=--- ");
  else Serial.printf("dist=%.1f cm (%d/%d pings) ", r.distanceCm, r.validPings, PINGS_PER_READING);
  if (isnan(r.fillPct)) Serial.print("fill=---  ");
  else Serial.printf("fill=%.0f%% %s  ", r.fillPct, binmath::levelName(r.fillPct, LEVEL_WARNING_PCT, LEVEL_CRITICAL_PCT));
  Serial.print("| ");
  if (showRaw) {
    if (r.rawOk) Serial.printf("raw=%.0f (spread %ld) ", r.rawMean, r.rawSpread);
    else Serial.print("raw=--- ");
  }
  if (isnan(r.weightKg)) Serial.print("weight=--- ");
  else Serial.printf("weight=%.2f kg ", r.weightKg);
  Serial.print("|");
  printFlags(r.flags);
  Serial.println();
}

static void printCalibration() {
  Serial.println("---- calibration ----");
  Serial.printf("tare offset : %ld counts (%s)\n", cal.offset, cal.tared ? "set" : "NOT set");
  if (cal.countsPerKg != 0.0f) Serial.printf("scale       : %.2f counts per kg\n", cal.countsPerKg);
  else Serial.println("scale       : NOT calibrated");
  Serial.printf("load cell   : %.1f kg rated (%s)\n", cal.ratedKg, cal.ratedSet ? "entered" : "PLACEHOLDER - run `rated 5` or `rated 10` once the part is chosen");
  Serial.printf("platform+bin: %.2f kg (%s)\n", cal.platformBinKg, cal.platformBinKg > 0.0f ? "entered" : "NOT entered - the overload check ignores it; weigh them and run `tarekg <kg>`");
  Serial.printf("empty bin   : %.1f cm (%s)\n", cal.emptyCm, cal.emptySet ? "measured" : "placeholder");
  Serial.printf("full bin    : %.1f cm (%s)\n", cal.fullCm, cal.fullSet ? "measured" : "placeholder");
  Serial.printf("report every: %lu s (the backend marks this bin offline after its offline_after_seconds without a report)\n", (unsigned long)cal.reportIntervalS);
  Serial.println("---------------------");
}

static void printHelp() {
  Serial.println("Commands (end with Enter; serial monitor line ending = Newline):");
  Serial.println("  help              this text");
  Serial.println("  show              print calibration values");
  Serial.println("  rated <kg>        load cell capacity written on the part (5 or 10): run this FIRST");
  Serial.println("  tarekg <kg>       weight of platform + bin on a kitchen scale (counts against the rating)");
  Serial.println("  tare              empty bin/platform in place -> store the zero point");
  Serial.println("  cal <kg>          known weight on the platform -> store counts-per-kg (e.g. cal 5.0)");
  Serial.println("  empty [cm]        empty bin -> store the empty distance (measures, or give cm by hand)");
  Serial.println("  full [cm]         bin at 100% -> store the full distance (measures, or give cm by hand)");
  Serial.println("  interval <s>      seconds between reports to the backend (5 to 3600, default 30); keep the registry's report_interval_seconds equal");
  Serial.println("  save              keep the values across power cycles");
  Serial.println("  reset             forget everything saved");
  Serial.println("  raw               show/hide the raw HX711 counts");
  Serial.println("  test              one slow verbose reading of both sensors");
}

// ------------------------------------------------------------------ payload (printed here; sent only by telemetry.h)
static void fmtOrNull(char* out, size_t cap, float v, int decimals) {
  if (isnan(v)) snprintf(out, cap, "null");
  else snprintf(out, cap, "%.*f", decimals, (double)v);
}

static bool isoNowUtc(char* out, size_t cap) {
  time_t now = time(nullptr);
  if (now < 1700000000) return false;           // clock not set (no NTP): never invent a time
  struct tm t;
  gmtime_r(&now, &t);
  strftime(out, cap, "%Y-%m-%dT%H:%M:%SZ", &t);
  return true;
}

// The telemetry contract (docs/SMART_BIN_BACKEND.md section 3, docs/HARDWARE_INTEGRATION.md): POST /api/telemetry/readings.
// timestamp is null while the device clock is not set; the backend then uses the time it received the reading.
static void buildPayload(char* out, size_t cap, const Reading& r) {
  char w[16], f[16], d[16], ts[32];
  fmtOrNull(w, sizeof w, r.weightKg, 2);
  fmtOrNull(f, sizeof f, isnan(r.fillPct) ? NAN : roundf(r.fillPct), 0);
  fmtOrNull(d, sizeof d, r.distanceCm, 1);
  char iso[24];
  if (isoNowUtc(iso, sizeof iso)) snprintf(ts, sizeof ts, "\"%s\"", iso); else snprintf(ts, sizeof ts, "null");
  snprintf(out, cap,
           "{\"bin_id\":\"%s\",\"weight_kg\":%s,\"fill_level_percent\":%s,\"distance_cm\":%s,\"timestamp\":%s}",
           BIN_ID, w, f, d, ts);
}

// ------------------------------------------------------------------ serial commands
static void cmdTare() {
  double mean; long spread; bool sat;
  Serial.println("Taring: keep the platform still and EMPTY (only the bin that will always stay on it)...");
  if (!sampleRaw(TARE_SAMPLES, &mean, &spread, &sat)) {
    Serial.println(sat ? "Tare failed: HX711 reading is saturated (check the load cell wiring)." : "Tare failed: HX711 does not answer (check wiring).");
    return;
  }
  cal.offset = lround(mean);
  cal.tared = true;
  Serial.printf("Tare set: offset=%ld counts (spread %ld). Type `save` to keep it.\n", cal.offset, spread);
  if (cal.countsPerKg != 0.0f) Serial.println("The existing scale factor was kept.");
}

static void cmdCal(const char* arg) {
  if (!cal.tared) { Serial.println("Run `tare` first (empty platform)."); return; }
  float kg = arg ? strtof(arg, nullptr) : 0.0f;
  if (!cal.ratedSet) Serial.printf("NOTE: the load cell capacity was never entered; using the placeholder %.1f kg. Run `rated <kg>` with the value printed on the part.\n", cal.ratedKg);
  if (!(kg > 0.0f) || kg + cal.platformBinKg > cal.ratedKg) {
    Serial.printf("Usage: cal <kg> with 0 < kg and kg + platform/bin (%.2f kg) <= the rating (%.1f kg). Example: cal 1.0\n", cal.platformBinKg, cal.ratedKg);
    return;
  }
  if (kg < MIN_CAL_FRACTION_OF_RATED * cal.ratedKg) Serial.printf("WARNING: %.3f kg is under %.0f%% of the rating; the scale factor will be rough. Use about 20-80%% of the rating (%.1f-%.1f kg).\n", kg, MIN_CAL_FRACTION_OF_RATED * 100.0f, 0.2f * cal.ratedKg, 0.8f * cal.ratedKg);
  double mean; long spread; bool sat;
  Serial.printf("Calibrating with %.3f kg: keep it still...\n", kg);
  if (!sampleRaw(CAL_SAMPLES, &mean, &spread, &sat)) {
    Serial.println(sat ? "Calibration failed: HX711 reading is saturated." : "Calibration failed: HX711 does not answer.");
    return;
  }
  float counts = (float)(mean - (double)cal.offset);
  if (fabsf(counts) < MIN_CAL_COUNTS) {
    Serial.printf("Calibration failed: the weight moved the reading by only %.0f counts (need >= %.0f). Is the weight really on the load cell, and the cell wired and mounted correctly?\n", counts, MIN_CAL_COUNTS);
    return;
  }
  float scale = binmath::countsPerKgFromKnownWeight(mean, cal.offset, kg);
  if (isnan(scale) || scale == 0.0f) { Serial.println("Calibration failed: invalid scale."); return; }
  cal.countsPerKg = scale;
  Serial.printf("Scale set: %.2f counts per kg (spread during calibration %ld counts = %.3f kg).\n", scale, spread, fabsf((float)spread / scale));
  if (scale < 0.0f) Serial.println("WARNING: the reading FELL when the weight was added: A+ and A- are probably swapped. It still works, but check your wiring against the load cell's own diagram.");
  Serial.println("Now check with a second, different known weight, then type `save`.");
}

static void cmdRated(const char* arg) {
  float kg = arg ? strtof(arg, nullptr) : 0.0f;
  if (!(kg >= MIN_RATED_KG && kg <= MAX_RATED_KG)) {
    Serial.printf("Usage: rated <kg> with %.0f <= kg <= %.0f, the capacity printed on the load cell. Example: rated 5   or   rated 10\n", MIN_RATED_KG, MAX_RATED_KG);
    return;
  }
  cal.ratedKg = kg;
  cal.ratedSet = true;
  if (cal.platformBinKg >= kg) Serial.println("WARNING: the platform + bin weight entered earlier is not below this rating. Re-enter it with `tarekg`.");
  Serial.printf("Load cell capacity set to %.1f kg. Nothing was recalibrated: re-run `tare` and `cal` if the part changed. Type `save` to keep it.\n", kg);
}

static void cmdInterval(const char* arg) {
  long s = arg ? strtol(arg, nullptr, 10) : 0;
  if (s < (long)MIN_REPORT_INTERVAL_S || s > (long)MAX_REPORT_INTERVAL_S) {
    Serial.printf("Usage: interval <seconds> with %lu <= seconds <= %lu. Example: interval 30\n", (unsigned long)MIN_REPORT_INTERVAL_S, (unsigned long)MAX_REPORT_INTERVAL_S);
    return;
  }
  cal.reportIntervalS = (uint32_t)s;
  Serial.printf("Reporting every %ld s. Type `save` to keep it. Set the same report_interval_seconds on the bin in the backend (PATCH /api/smart-bins/%s).\n", s, BIN_ID);
}

static void cmdTareKg(const char* arg) {
  float kg = arg ? strtof(arg, nullptr) : -1.0f;
  if (!(kg >= 0.0f) || kg >= cal.ratedKg) {
    Serial.printf("Usage: tarekg <kg> with 0 <= kg < the rating (%.1f kg): weigh the platform plus the empty bin on a kitchen scale.\n", cal.ratedKg);
    return;
  }
  cal.platformBinKg = kg;
  if (kg > 0.5f * cal.ratedKg) Serial.printf("WARNING: platform + bin use %.0f%% of the rating, leaving only %.2f kg for waste. A lighter bin or platform (or the larger cell) is advisable.\n", 100.0f * kg / cal.ratedKg, cal.ratedKg - kg);
  else Serial.printf("Platform + bin %.2f kg: about %.2f kg of the rating is left for waste. Type `save` to keep it.\n", kg, cal.ratedKg - kg);
}

static void cmdDistance(const char* arg, bool isEmpty) {
  float cm = NAN;
  if (arg && *arg) {
    cm = strtof(arg, nullptr);
    if (!binmath::distanceValid(cm, MIN_VALID_CM, MAX_VALID_CM)) { Serial.println("That distance is outside 2-400 cm."); return; }
  } else {
    int valid = 0; bool any = false;
    sampleDistance(9, &cm, &valid, &any);
    if (valid < 5) { Serial.printf("Measurement failed: only %d of 9 pings were usable (check the ultrasonic wiring and that nothing is within 2 cm).\n", valid); return; }
  }
  float newEmpty = isEmpty ? cm : cal.emptyCm;
  float newFull = isEmpty ? cal.fullCm : cm;
  bool otherSet = isEmpty ? cal.fullSet : cal.emptySet;
  if (otherSet && !(newEmpty >= newFull + MIN_EMPTY_FULL_SPAN_CM)) {
    Serial.printf("Rejected: the empty distance (%.1f cm) must be at least %.0f cm larger than the full distance (%.1f cm).\n", newEmpty, MIN_EMPTY_FULL_SPAN_CM, newFull);
    return;
  }
  if (isEmpty) { cal.emptyCm = cm; cal.emptySet = true; } else { cal.fullCm = cm; cal.fullSet = true; }
  Serial.printf("%s distance set to %.1f cm. Type `save` to keep it.\n", isEmpty ? "Empty" : "Full", cm);
}

static void cmdTest() {
  Serial.println("---- verbose test ----");
  for (int i = 0; i < 5; i++) {
    float cm = pingOnce();
    if (isnan(cm)) Serial.printf("ping %d: TIMEOUT (no echo within %lu us)\n", i + 1, (unsigned long)ECHO_TIMEOUT_US);
    else Serial.printf("ping %d: %.1f cm%s\n", i + 1, cm, binmath::distanceValid(cm, MIN_VALID_CM, MAX_VALID_CM) ? "" : "  (outside 2-400 cm, ignored)");
    delay(PING_GAP_MS);
  }
  for (int i = 0; i < 5; i++) {
    if (!loadCell.wait_ready_timeout(HX_READY_TIMEOUT_MS)) { Serial.printf("sample %d: HX711 TIMEOUT\n", i + 1); continue; }
    long r = loadCell.read();
    Serial.printf("sample %d: raw=%ld%s\n", i + 1, r, binmath::rawSaturated(r) ? "  (SATURATED)" : "");
  }
  Serial.println("----------------------");
}

static void handleCommand(char* line) {
  for (char* p = line; *p; ++p) if (*p >= 'A' && *p <= 'Z') *p = (char)(*p + 32);
  char* cmd = strtok(line, " \t");
  char* arg = strtok(nullptr, " \t");
  if (!cmd) return;
  if (!strcmp(cmd, "help")) printHelp();
  else if (!strcmp(cmd, "show")) printCalibration();
  else if (!strcmp(cmd, "rated")) cmdRated(arg);
  else if (!strcmp(cmd, "tarekg")) cmdTareKg(arg);
  else if (!strcmp(cmd, "interval")) cmdInterval(arg);
  else if (!strcmp(cmd, "tare")) cmdTare();
  else if (!strcmp(cmd, "cal")) cmdCal(arg);
  else if (!strcmp(cmd, "empty")) cmdDistance(arg, true);
  else if (!strcmp(cmd, "full")) cmdDistance(arg, false);
  else if (!strcmp(cmd, "save")) Serial.println(saveCalibration() ? "Saved to flash." : "Saving failed.");
  else if (!strcmp(cmd, "reset")) { prefs.begin(PREFS_NS, false); prefs.clear(); prefs.end(); resetCalibrationInMemory(); Serial.println("Saved calibration erased."); }
  else if (!strcmp(cmd, "raw")) { showRaw = !showRaw; Serial.printf("raw counts %s\n", showRaw ? "shown" : "hidden"); }
  else if (!strcmp(cmd, "test")) cmdTest();
  else Serial.printf("Unknown command `%s`. Type `help`.\n", cmd);
}

static void pollSerial() {
  static char buf[48];
  static size_t len = 0;
  while (Serial.available() > 0) {
    char c = (char)Serial.read();
    if (c == '\r') continue;
    if (c == '\n') {
      buf[len] = '\0';
      if (len > 0) handleCommand(buf);
      len = 0;
      continue;
    }
    if (len < sizeof(buf) - 1) buf[len++] = c; else len = 0;      // a runaway line is dropped
  }
}

// ------------------------------------------------------------------ Arduino entry points
void setup() {
  Serial.begin(115200);
  delay(400);
  Serial.println();
  Serial.println("EcoTrack smart bin - hardware test sketch " FIRMWARE_VERSION);
  Serial.println("STATUS: not physically tested yet. Bin id " BIN_ID ". Type `help` for commands.");
  pinMode(PIN_TRIG, OUTPUT);
  digitalWrite(PIN_TRIG, LOW);
  pinMode(PIN_ECHO, INPUT);
  loadCell.begin(PIN_HX_DOUT, PIN_HX_SCK);     // channel A, gain 128
  // The HX711 needs about 400 ms to settle after power-up; waiting here avoids a false "timeout" on the first reading.
  if (!loadCell.wait_ready_timeout(1000)) Serial.println("HX711 is not answering yet (not connected? check VCC/GND/DT/SCK). The sketch keeps running.");
  loadCalibration();
  printCalibration();
#if ENABLE_TELEMETRY
  telemetry::begin();
#else
  Serial.println("Telemetry: OFF (ENABLE_TELEMETRY is 0). Nothing is sent anywhere.");
#endif
  lastReportMs = millis();
}

void loop() {
  pollSerial();
  uint32_t now = millis();
  const char* toSend = nullptr;
  static char payload[160];

  if (now - lastReadMs >= READ_INTERVAL_MS) {
    lastReadMs = now;
    takeReading(&lastReading);
    haveReading = true;
    printReading(lastReading);
  }
  if (haveReading && (now - lastReportMs >= cal.reportIntervalS * 1000UL)) {
    lastReportMs = now;
    if (readingUsable(lastReading)) {
      buildPayload(payload, sizeof payload, lastReading);
      Serial.print("PAYLOAD (telemetry contract, "); Serial.print(ENABLE_TELEMETRY ? "queued for telemetry" : "printed only"); Serial.print("): ");
      Serial.println(payload);
      toSend = payload;
    } else {
      Serial.println("PAYLOAD skipped: the latest reading is not usable (see the flags above); nothing would be sent.");
    }
  }
#if ENABLE_TELEMETRY
  telemetry::tick(toSend);
#else
  (void)toSend;
#endif
  delay(5);
}
