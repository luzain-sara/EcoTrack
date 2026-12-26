/*
  EcoTrack smart bins - DUAL BIN hardware sketch (ONE ESP32 DevKit V1 + 2 x HC-SR04 + 2 x HX711 + 2 x 5 kg or 10 kg load cell)

  What it does: for each of two bins it reads the ultrasonic distance and the load cell, converts them to fill % and kilograms, and
  prints them to the serial monitor. Calibration is done per bin from the serial monitor and saved per bin in the ESP32's flash.
  What it does NOT do: it does not connect to Wi-Fi or to any backend unless you switch on ENABLE_TELEMETRY in config.h (off by
  default), and even then it only prints (dry run) until two device keys and an endpoint have been configured on purpose.

  Two bins, one board:
    * bin A (BIN_ID_A) and bin B (BIN_ID_B) have their own pins, own calibration (namespaces bin0 / bin1), own rated capacity
      (5 or 10 kg each), own reporting interval, own telemetry queue and own device key;
    * the two ultrasonic sensors are pinged strictly one after the other (PingGuard), never at the same time;
    * if one sensor of a bin fails, the other signal of that bin is still sent (weight only / fill only), and the other bin is not
      affected; a silent sensor is probed less and less often so it cannot slow the other bin down;
    * the single-bin sketch in ../esp32_sensor_test is untouched. Its saved calibration (namespace "bintest") is READ ONCE into
      bin A if bin A has none of its own, and "bintest" is never written or erased here.

  STATUS (keep this honest):
    - Written 2026-12-20 before the hardware arrived and before a compiler was available.
    - compiled (arduino-cli 1.6.1, board package esp32:esp32 4.0.0, library HX711 0.7.0 (bogde)), NOT flashed, NOT physically tested. See docs/HARDWARE_SETUP.md ("Two bins on one ESP32") for exactly what has and has not been checked.

  Serial monitor: 115200 baud, line ending "Newline". Type `help`. Every command names its bin: `a tare`, `b cal 2.0`, `all show`.
*/
#include <Arduino.h>
#include <HX711.h>          // library "HX711" by Bogdan Necula (bogde), install from the Library Manager
#include <Preferences.h>    // part of the ESP32 board package
#include <time.h>
#include <string.h>
#include <stdlib.h>
#include "config.h"
#include "bin_math.h"
#include "dual_core.h"
#if ENABLE_TELEMETRY
#include "telemetry.h"
#endif

using namespace dualbin;

// ------------------------------------------------------------------ one record per bin
struct Channel {
  const char* name;       // "A" or "B"
  const char* binId;      // BIN_ID_A / BIN_ID_B
  const char* prefsNs;    // own flash namespace: "bin0" / "bin1"
  uint8_t     pinTrig, pinEcho, pinDout, pinSck;
  HX711       loadCell;
  Calibration cal;
  Reading     last;
  bool        haveReading;
  uint32_t    lastReportMs;
  SensorHealth distHealth, hxHealth;
};

static Channel     ch[NUM_BINS];
static PingGuard   pingGuard;                 // the single choke point for every ping of both sensors
static ReadingIdentity readingIds;            // identity of each reading (retry de-duplication); started only when telemetry is enabled
static Preferences prefs;
static bool        showRaw = true;
static bool        firstCycle = true;
static uint32_t    lastCycleMs = 0;

static const char* LEGACY_NS = "bintest"; // the single-bin sketch's namespace: read once, never written

static void initChannel(int i) {
  Channel& c = ch[i];
  c.name     = i == 0 ? "A" : "B";
  c.binId    = i == 0 ? BIN_ID_A : BIN_ID_B;
  c.prefsNs  = i == 0 ? "bin0" : "bin1";
  c.pinTrig  = i == 0 ? PIN_A_TRIG : PIN_B_TRIG;
  c.pinEcho  = i == 0 ? PIN_A_ECHO : PIN_B_ECHO;
  c.pinDout  = i == 0 ? PIN_A_HX_DOUT : PIN_B_HX_DOUT;
  c.pinSck   = i == 0 ? PIN_A_HX_SCK : PIN_B_HX_SCK;
  resetCalibration(&c.cal, REPORT_INTERVAL_MS / 1000);
  clearReading(&c.last);
  c.haveReading = false;
  c.lastReportMs = 0;
  c.distHealth.reset();
  c.hxHealth.reset();
}

// ------------------------------------------------------------------ calibration storage (per bin)
// Reads the keys of an ALREADY OPENED namespace into `cal`. The key names equal the single-bin sketch's, so "bintest" can be imported as is.
static void readCalibrationFrom(Calibration* cal) {
  cal->tared = prefs.getBool("tared", false);
  cal->offset = prefs.getLong("offset", 0);
  cal->countsPerKg = prefs.getFloat("scale", 0.0f);
  cal->emptySet = prefs.getBool("emptySet", false);
  cal->fullSet = prefs.getBool("fullSet", false);
  cal->emptyCm = prefs.getFloat("empty", DEFAULT_EMPTY_DISTANCE_CM);
  cal->fullCm = prefs.getFloat("full", DEFAULT_FULL_DISTANCE_CM);
  cal->ratedKg = prefs.getFloat("rated", LOAD_CELL_RATED_KG_DEFAULT);
  cal->ratedSet = prefs.getBool("ratedSet", false);
  cal->platformBinKg = prefs.getFloat("binKg", 0.0f);
  cal->reportIntervalS = prefs.getUInt("interval", REPORT_INTERVAL_MS / 1000);
  if (cal->reportIntervalS < MIN_REPORT_INTERVAL_S || cal->reportIntervalS > MAX_REPORT_INTERVAL_S) cal->reportIntervalS = REPORT_INTERVAL_MS / 1000;
}

static void loadCalibration(int i) {
  Channel& c = ch[i];
  resetCalibration(&c.cal, REPORT_INTERVAL_MS / 1000);
  if (prefs.begin(c.prefsNs, true)) {                       // read-only; false when this bin has never saved anything
    const bool saved = prefs.getBool("saved", false);
    if (saved) readCalibrationFrom(&c.cal);
    prefs.end();
    if (saved) return;
  }
  if (i == 0 && prefs.begin(LEGACY_NS, true)) {             // bin A only, read-only, and only while bin A has nothing of its own
    readCalibrationFrom(&c.cal);
    prefs.end();
    if (c.cal.tared || c.cal.emptySet || c.cal.fullSet || c.cal.ratedSet) Serial.println("Bin A: no calibration of its own yet, so the single-bin sketch's saved values (\"bintest\") were READ. They are not changed; type `a save` to keep them for bin A.");
  }
}

static bool saveCalibration(int i) {
  Channel& c = ch[i];
  if (!prefs.begin(c.prefsNs, false)) return false;
  prefs.putBool("saved", true);
  prefs.putBool("tared", c.cal.tared);
  prefs.putLong("offset", c.cal.offset);
  prefs.putFloat("scale", c.cal.countsPerKg);
  prefs.putBool("emptySet", c.cal.emptySet);
  prefs.putBool("fullSet", c.cal.fullSet);
  prefs.putFloat("empty", c.cal.emptyCm);
  prefs.putFloat("full", c.cal.fullCm);
  prefs.putFloat("rated", c.cal.ratedKg);
  prefs.putBool("ratedSet", c.cal.ratedSet);
  prefs.putFloat("binKg", c.cal.platformBinKg);
  prefs.putUInt("interval", c.cal.reportIntervalS);
  prefs.end();
  return true;
}

// ------------------------------------------------------------------ HC-SR04 (every ping goes through the guard)
static float pingOnce(Channel& c, int bin) {
  for (;;) {                                                 // wait until the guard allows a ping of this bin
    const uint32_t wait = pingGuard.waitMs(millis(), bin);
    if (wait == 0) break;
    delay(wait);
    yield();
  }
  pingGuard.begin(millis(), bin);
  digitalWrite(c.pinTrig, LOW);
  delayMicroseconds(5);
  digitalWrite(c.pinTrig, HIGH);
  delayMicroseconds(10);
  digitalWrite(c.pinTrig, LOW);
  // pulseIn gives up after ECHO_TIMEOUT_US and returns 0, so a missing sensor can never block the sketch.
  const unsigned long us = pulseIn(c.pinEcho, HIGH, ECHO_TIMEOUT_US);
  pingGuard.end(millis());
  return binmath::echoUsToCm((uint32_t)us, TEMPERATURE_C);
}

// Median of `pings` pings. `anyEcho` is true when at least one ping returned something (even out of range).
static void sampleDistance(Channel& c, int bin, int pings, float* medianCm, int* validCount, bool* anyEcho) {
  float v[binmath::MAX_SAMPLES];
  if (pings > binmath::MAX_SAMPLES) pings = binmath::MAX_SAMPLES;
  int echoes = 0;
  for (int i = 0; i < pings; i++) {
    v[i] = pingOnce(c, bin);
    if (!isnan(v[i])) echoes++;
    yield();
  }
  *validCount = binmath::medianOfValid(v, pings, MIN_VALID_CM, MAX_VALID_CM, medianCm);
  *anyEcho = echoes > 0;
}

// ------------------------------------------------------------------ HX711 (one chip per bin, own pins)
// Average of up to n samples. Never waits longer than HX_READY_TIMEOUT_MS per sample, and gives up early when the chip does not
// answer at all (two timeouts in a row before any good sample), so a disconnected HX711 costs < 0.5 s.
static bool sampleRaw(Channel& c, int n, double* mean, long* spread, bool* saturated) {
  long mn = 0, mx = 0;
  double sum = 0.0;
  int got = 0, consecutiveTimeouts = 0;
  *saturated = false;
  for (int i = 0; i < n; i++) {
    if (!c.loadCell.wait_ready_timeout(HX_READY_TIMEOUT_MS)) {
      consecutiveTimeouts++;
      if (got == 0 && consecutiveTimeouts >= 2) break;
      continue;
    }
    consecutiveTimeouts = 0;
    const long r = c.loadCell.read();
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

// ------------------------------------------------------------------ one measurement cycle for BOTH bins
// Order (docs/DUAL_BIN_FIRMWARE_DESIGN.md section 5): ping A, (guard: 100 ms silence), ping B, then HX711 A, HX711 B.
// Each bin's two signals are independent: a failure of one sensor sets only its own flags.
static void measureDistance(int i) {
  Channel& c = ch[i];
  Reading* r = &c.last;
  if (!sensorMayRun(c.distHealth, millis())) { r->flags |= F_DIST_BACKOFF; return; }   // silent for several cycles: only probed now and then
  bool anyEcho = false;
  float median = NAN;
  sampleDistance(c, i, PINGS_PER_READING, &median, &r->validPings, &anyEcho);
  sensorRecord(&c.distHealth, anyEcho, millis());
  if (!anyEcho) r->flags |= F_DIST_TIMEOUT;
  if (r->validPings < MIN_VALID_PINGS) {
    r->flags |= F_DIST_FEW;
  } else {
    r->distanceCm = median;
    r->fillPct = binmath::fillPercent(median, c.cal.emptyCm, c.cal.fullCm);
    if (binmath::beyondEmpty(median, c.cal.emptyCm, BEYOND_EMPTY_TOL_CM)) r->flags |= F_BEYOND_EMPTY;
  }
  if (!distanceCalibrated(c.cal)) r->flags |= F_D_UNCAL;
}

static void measureWeight(int i) {
  Channel& c = ch[i];
  Reading* r = &c.last;
  if (!sensorMayRun(c.hxHealth, millis())) { r->flags |= F_HX_BACKOFF; return; }
  bool saturated = false;
  r->rawOk = sampleRaw(c, HX_SAMPLES, &r->rawMean, &r->rawSpread, &saturated);
  sensorRecord(&c.hxHealth, r->rawOk || saturated, millis());   // a saturated chip still answers: it is a wiring fault, not silence
  if (saturated) r->flags |= F_HX_SATURATED;
  if (!r->rawOk) {
    if (!saturated) r->flags |= F_HX_TIMEOUT;
  } else if (!weightCalibrated(c.cal)) {
    r->flags |= F_W_UNCAL;
  } else {
    const float w = binmath::weightKg(r->rawMean, c.cal.offset, c.cal.countsPerKg, DEADBAND_FRACTION_OF_RATED * c.cal.ratedKg);
    const float spreadKg = fabsf((float)r->rawSpread / c.cal.countsPerKg);
    if (spreadKg > UNSTABLE_FRACTION_OF_RATED * c.cal.ratedKg) r->flags |= F_HX_UNSTABLE;
    r->weightKg = settleWeight(w, c.cal.ratedKg, &r->flags);       // never negative once settled; clearly negative = flagged, not sent
    const float load = binmath::loadFractionOfRated(r->weightKg, c.cal.platformBinKg, c.cal.ratedKg);
    if (!isnan(load) && load > 1.0f) r->flags |= F_OVERLOAD;
    else if (!isnan(load) && load >= NEAR_OVERLOAD_FRACTION) r->flags |= F_NEAR_OVERLOAD;
    if (!c.cal.ratedSet) r->flags |= F_RATED_UNSET;
  }
}

static void measureAll() {
  for (int i = 0; i < NUM_BINS; i++) clearReading(&ch[i].last);
  for (int i = 0; i < NUM_BINS; i++) measureDistance(i);       // sequential: the guard keeps the pings apart
  for (int i = 0; i < NUM_BINS; i++) measureWeight(i);
  for (int i = 0; i < NUM_BINS; i++) ch[i].haveReading = true;
}

// ------------------------------------------------------------------ output
static void printFlags(const Channel& c) {
  const uint16_t f = c.last.flags;
  if (!f) { Serial.print(" OK"); return; }
  if (f & F_DIST_TIMEOUT) Serial.printf(" [DIST_TIMEOUT: no echo - check HC-SR04 %s power, TRIG(%u)/ECHO(%u) wiring and the divider]", c.name, c.pinTrig, c.pinEcho);
  if (f & F_DIST_FEW)     Serial.print(" [DIST_FEW_PINGS: too few usable echoes]");
  if (f & F_DIST_BACKOFF) Serial.print(" [DIST_BACKOFF: the ultrasonic sensor was silent for several cycles; probed now and then. The weight is still sent]");
  if (f & F_HX_TIMEOUT)   Serial.printf(" [HX711_TIMEOUT: no data - check VCC, GND, DOUT(%u), SCK(%u)]", c.pinDout, c.pinSck);
  if (f & F_HX_BACKOFF)   Serial.print(" [HX711_BACKOFF: the load cell chip was silent for several cycles; probed now and then. The fill level is still sent]");
  if (f & F_HX_SATURATED) Serial.print(" [HX711_SATURATED: input at its limit - check the four load cell wires on E+/E-/A+/A-]");
  if (f & F_HX_UNSTABLE)  Serial.print(" [UNSTABLE: samples disagree - vibration, loose wiring or moving load]");
  if (f & F_W_UNCAL)      Serial.printf(" [WEIGHT_UNCALIBRATED: run `%s tare` then `%s cal <kg>`; no weight is sent]", c.name, c.name);
  if (f & F_D_UNCAL)      Serial.printf(" [DISTANCE_UNCALIBRATED: run `%s empty` and `%s full`; no fill level is sent]", c.name, c.name);
  if (f & F_W_NEGATIVE)   Serial.print(" [NEGATIVE_WEIGHT: re-tare, or A+/A- are swapped; no weight is sent]");
  if (f & F_BEYOND_EMPTY) Serial.print(" [BEYOND_EMPTY: farther than an empty bin - sensor tilted or lid open? no fill level is sent]");
  if (f & F_RATED_UNSET)  Serial.printf(" [RATED_UNSET: load cell capacity not entered - run `%s rated 5` or `%s rated 10`; no weight is sent]", c.name, c.name);
  if (f & F_NEAR_OVERLOAD) Serial.print(" [NEAR_OVERLOAD: close to the load cell rating, remove weight]");
  if (f & F_OVERLOAD)     Serial.print(" [OVERLOAD: over the load cell rating - remove weight now; no weight is sent]");
}

static void printReading(const Channel& c) {
  const Reading& r = c.last;
  Serial.printf("[%lus] %s %s ", (unsigned long)(millis() / 1000UL), c.name, c.binId);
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
  printFlags(c);
  Serial.println();
}

static void printCalibration(const Channel& c) {
  const Calibration& k = c.cal;
  Serial.printf("---- bin %s (%s) calibration ----\n", c.name, c.binId);
  Serial.printf("tare offset : %ld counts (%s)\n", k.offset, k.tared ? "set" : "NOT set");
  if (k.countsPerKg != 0.0f) Serial.printf("scale       : %.2f counts per kg\n", k.countsPerKg);
  else Serial.println("scale       : NOT calibrated");
  Serial.printf("load cell   : %.1f kg rated (%s)\n", k.ratedKg, k.ratedSet ? "entered" : "PLACEHOLDER - run `rated 5` or `rated 10` for this bin; no weight is sent until then");
  Serial.printf("platform+bin: %.2f kg (%s)\n", k.platformBinKg, k.platformBinKg > 0.0f ? "entered" : "NOT entered - the overload check ignores it; weigh them and run `tarekg <kg>`");
  Serial.printf("empty bin   : %.1f cm (%s)\n", k.emptyCm, k.emptySet ? "measured" : "placeholder - no fill level is sent until measured");
  Serial.printf("full bin    : %.1f cm (%s)\n", k.fullCm, k.fullSet ? "measured" : "placeholder - no fill level is sent until measured");
  Serial.printf("report every: %lu s (keep the backend's report_interval_seconds for %s equal)\n", (unsigned long)k.reportIntervalS, c.binId);
  Serial.printf("pins        : TRIG %u, ECHO %u, DOUT %u, SCK %u\n", c.pinTrig, c.pinEcho, c.pinDout, c.pinSck);
  Serial.printf("sensor state: ultrasonic %s, load cell %s\n", c.distHealth.failures >= PROBE_AFTER_FAILURES ? "SILENT (probed now and then)" : "ok", c.hxHealth.failures >= PROBE_AFTER_FAILURES ? "SILENT (probed now and then)" : "ok");
  Serial.println("---------------------");
}

static void printHelp() {
  Serial.println("Every command names its bin: `a ...` (bin A), `b ...` (bin B). `all` works for show, save, raw and interval only. Line ending = Newline.");
  Serial.println("  help              this text");
  Serial.println("  a|b show          print that bin's calibration and sensor state");
  Serial.println("  a|b rated <kg>    load cell capacity written on THAT bin's part (5 or 10): run this FIRST");
  Serial.println("  a|b tarekg <kg>   weight of platform + bin on a kitchen scale (counts against the rating)");
  Serial.println("  a|b tare          that bin's platform empty -> store the zero point");
  Serial.println("  a|b cal <kg>      known weight on that bin's platform -> store counts-per-kg (e.g. b cal 2.0)");
  Serial.println("  a|b empty [cm]    that bin empty -> store the empty distance (measures, or give cm by hand)");
  Serial.println("  a|b full [cm]     that bin at 100% -> store the full distance (measures, or give cm by hand)");
  Serial.println("  a|b interval <s>  seconds between reports of that bin (5 to 3600, default 30)");
  Serial.println("  save              keep both bins' values across power cycles (`a save` / `b save` for one bin)");
  Serial.println("  a|b reset         forget that bin's saved values (never touches the other bin or the single-bin sketch's data)");
  Serial.println("  a|b raw, all raw  show/hide the raw HX711 counts");
  Serial.println("  a|b test          one slow verbose reading of that bin's sensors");
}

// ------------------------------------------------------------------ payload (printed here; sent only by telemetry.h)
static bool isoNowUtc(char* out, size_t cap) {
  const time_t now = time(nullptr);
  if (now < 1700000000) return false;           // clock not set (no NTP): never invent a time
  struct tm t;
  gmtime_r(&now, &t);
  strftime(out, cap, "%Y-%m-%dT%H:%M:%SZ", &t);
  return true;
}

// ------------------------------------------------------------------ serial commands (per bin)
static void cmdTare(Channel& c) {
  double mean; long spread; bool sat;
  Serial.printf("Bin %s taring: keep its platform still and EMPTY (only the bin that will always stay on it)...\n", c.name);
  if (!sampleRaw(c, TARE_SAMPLES, &mean, &spread, &sat)) {
    Serial.println(sat ? "Tare failed: HX711 reading is saturated (check the load cell wiring)." : "Tare failed: HX711 does not answer (check wiring).");
    return;
  }
  c.cal.offset = lround(mean);
  c.cal.tared = true;
  Serial.printf("Bin %s tare set: offset=%ld counts (spread %ld). Type `save` to keep it.\n", c.name, c.cal.offset, spread);
  if (c.cal.countsPerKg != 0.0f) Serial.println("The existing scale factor was kept.");
}

static void cmdCal(Channel& c, const char* arg) {
  if (!c.cal.tared) { Serial.printf("Run `%s tare` first (empty platform).\n", c.name); return; }
  const float kg = arg ? strtof(arg, nullptr) : 0.0f;
  if (!c.cal.ratedSet) Serial.printf("NOTE: bin %s's load cell capacity was never entered; using the placeholder %.1f kg. Run `%s rated <kg>` with the value printed on the part.\n", c.name, c.cal.ratedKg, c.name);
  if (!(kg > 0.0f) || kg + c.cal.platformBinKg > c.cal.ratedKg) {
    Serial.printf("Usage: %s cal <kg> with 0 < kg and kg + platform/bin (%.2f kg) <= the rating (%.1f kg). Example: %s cal 1.0\n", c.name, c.cal.platformBinKg, c.cal.ratedKg, c.name);
    return;
  }
  if (kg < MIN_CAL_FRACTION_OF_RATED * c.cal.ratedKg) Serial.printf("WARNING: %.3f kg is under %.0f%% of the rating; the scale factor will be rough. Use about 20-80%% of the rating (%.1f-%.1f kg).\n", kg, MIN_CAL_FRACTION_OF_RATED * 100.0f, 0.2f * c.cal.ratedKg, 0.8f * c.cal.ratedKg);
  double mean; long spread; bool sat;
  Serial.printf("Bin %s calibrating with %.3f kg: keep it still...\n", c.name, kg);
  if (!sampleRaw(c, CAL_SAMPLES, &mean, &spread, &sat)) {
    Serial.println(sat ? "Calibration failed: HX711 reading is saturated." : "Calibration failed: HX711 does not answer.");
    return;
  }
  const float counts = (float)(mean - (double)c.cal.offset);
  if (fabsf(counts) < MIN_CAL_COUNTS) {
    Serial.printf("Calibration failed: the weight moved the reading by only %.0f counts (need >= %.0f). Is the weight really on bin %s's load cell, and the cell wired and mounted correctly?\n", counts, MIN_CAL_COUNTS, c.name);
    return;
  }
  const float scale = binmath::countsPerKgFromKnownWeight(mean, c.cal.offset, kg);
  if (isnan(scale) || scale == 0.0f) { Serial.println("Calibration failed: invalid scale."); return; }
  c.cal.countsPerKg = scale;
  Serial.printf("Bin %s scale set: %.2f counts per kg (spread during calibration %ld counts = %.3f kg).\n", c.name, scale, spread, fabsf((float)spread / scale));
  if (scale < 0.0f) Serial.println("WARNING: the reading FELL when the weight was added: A+ and A- are probably swapped. It still works, but check your wiring against the load cell's own diagram.");
  Serial.println("Now check with a second, different known weight, then type `save`.");
}

static void cmdRated(Channel& c, const char* arg) {
  const float kg = arg ? strtof(arg, nullptr) : 0.0f;
  if (!(kg >= MIN_RATED_KG && kg <= MAX_RATED_KG)) {
    Serial.printf("Usage: %s rated <kg> with %.0f <= kg <= %.0f, the capacity printed on bin %s's load cell. Example: %s rated 5   or   %s rated 10\n", c.name, MIN_RATED_KG, MAX_RATED_KG, c.name, c.name, c.name);
    return;
  }
  c.cal.ratedKg = kg;
  c.cal.ratedSet = true;
  if (c.cal.platformBinKg >= kg) Serial.println("WARNING: the platform + bin weight entered earlier is not below this rating. Re-enter it with `tarekg`.");
  Serial.printf("Bin %s load cell capacity set to %.1f kg. Nothing was recalibrated: re-run `%s tare` and `%s cal` if the part changed. Type `save` to keep it.\n", c.name, kg, c.name, c.name);
}

static void cmdInterval(Channel& c, const char* arg) {
  const long s = arg ? strtol(arg, nullptr, 10) : 0;
  if (s < (long)MIN_REPORT_INTERVAL_S || s > (long)MAX_REPORT_INTERVAL_S) {
    Serial.printf("Usage: %s interval <seconds> with %lu <= seconds <= %lu. Example: %s interval 30\n", c.name, (unsigned long)MIN_REPORT_INTERVAL_S, (unsigned long)MAX_REPORT_INTERVAL_S, c.name);
    return;
  }
  c.cal.reportIntervalS = (uint32_t)s;
  Serial.printf("Bin %s reports every %ld s. Type `save` to keep it. Set the same report_interval_seconds on %s in the backend (PATCH /api/smart-bins/%s).\n", c.name, s, c.binId, c.binId);
}

static void cmdTareKg(Channel& c, const char* arg) {
  const float kg = arg ? strtof(arg, nullptr) : -1.0f;
  if (!(kg >= 0.0f) || kg >= c.cal.ratedKg) {
    Serial.printf("Usage: %s tarekg <kg> with 0 <= kg < the rating (%.1f kg): weigh the platform plus the empty bin on a kitchen scale.\n", c.name, c.cal.ratedKg);
    return;
  }
  c.cal.platformBinKg = kg;
  if (kg > 0.5f * c.cal.ratedKg) Serial.printf("WARNING: platform + bin use %.0f%% of the rating, leaving only %.2f kg for waste. A lighter bin or platform (or the larger cell) is advisable.\n", 100.0f * kg / c.cal.ratedKg, c.cal.ratedKg - kg);
  else Serial.printf("Bin %s platform + bin %.2f kg: about %.2f kg of the rating is left for waste. Type `save` to keep it.\n", c.name, kg, c.cal.ratedKg - kg);
}

static void cmdDistance(Channel& c, int bin, const char* arg, bool isEmpty) {
  float cm = NAN;
  if (arg && *arg) {
    cm = strtof(arg, nullptr);
    if (!binmath::distanceValid(cm, MIN_VALID_CM, MAX_VALID_CM)) { Serial.println("That distance is outside 2-400 cm."); return; }
  } else {
    int valid = 0; bool any = false;
    sampleDistance(c, bin, 9, &cm, &valid, &any);
    if (valid < 5) { Serial.printf("Measurement failed: only %d of 9 pings were usable (check bin %s's ultrasonic wiring and that nothing is within 2 cm).\n", valid, c.name); return; }
  }
  const float newEmpty = isEmpty ? cm : c.cal.emptyCm;
  const float newFull = isEmpty ? c.cal.fullCm : cm;
  const bool otherSet = isEmpty ? c.cal.fullSet : c.cal.emptySet;
  if (otherSet && !(newEmpty >= newFull + MIN_EMPTY_FULL_SPAN_CM)) {
    Serial.printf("Rejected: the empty distance (%.1f cm) must be at least %.0f cm larger than the full distance (%.1f cm).\n", newEmpty, MIN_EMPTY_FULL_SPAN_CM, newFull);
    return;
  }
  if (isEmpty) { c.cal.emptyCm = cm; c.cal.emptySet = true; } else { c.cal.fullCm = cm; c.cal.fullSet = true; }
  Serial.printf("Bin %s %s distance set to %.1f cm. Type `save` to keep it.\n", c.name, isEmpty ? "empty" : "full", cm);
}

static void cmdTest(Channel& c, int bin) {
  Serial.printf("---- bin %s verbose test ----\n", c.name);
  for (int i = 0; i < 5; i++) {
    const float cm = pingOnce(c, bin);
    if (isnan(cm)) Serial.printf("ping %d: TIMEOUT (no echo within %lu us)\n", i + 1, (unsigned long)ECHO_TIMEOUT_US);
    else Serial.printf("ping %d: %.1f cm%s\n", i + 1, cm, binmath::distanceValid(cm, MIN_VALID_CM, MAX_VALID_CM) ? "" : "  (outside 2-400 cm, ignored)");
  }
  for (int i = 0; i < 5; i++) {
    if (!c.loadCell.wait_ready_timeout(HX_READY_TIMEOUT_MS)) { Serial.printf("sample %d: HX711 TIMEOUT\n", i + 1); continue; }
    const long r = c.loadCell.read();
    Serial.printf("sample %d: raw=%ld%s\n", i + 1, r, binmath::rawSaturated(r) ? "  (SATURATED)" : "");
  }
  Serial.println("----------------------");
}

static void runBinCommand(int i, const Command& cmd) {
  Channel& c = ch[i];
  const char* arg = cmd.hasArg ? cmd.arg : nullptr;
  if (!strcmp(cmd.name, "show")) printCalibration(c);
  else if (!strcmp(cmd.name, "rated")) cmdRated(c, arg);
  else if (!strcmp(cmd.name, "tarekg")) cmdTareKg(c, arg);
  else if (!strcmp(cmd.name, "interval")) cmdInterval(c, arg);
  else if (!strcmp(cmd.name, "tare")) cmdTare(c);
  else if (!strcmp(cmd.name, "cal")) cmdCal(c, arg);
  else if (!strcmp(cmd.name, "empty")) cmdDistance(c, i, arg, true);
  else if (!strcmp(cmd.name, "full")) cmdDistance(c, i, arg, false);
  else if (!strcmp(cmd.name, "save")) Serial.printf("Bin %s: %s\n", c.name, saveCalibration(i) ? "saved to flash." : "saving failed.");
  else if (!strcmp(cmd.name, "reset")) {
    if (prefs.begin(c.prefsNs, false)) { prefs.clear(); prefs.end(); }      // only THIS bin's namespace; "bintest" is never touched
    resetCalibration(&c.cal, REPORT_INTERVAL_MS / 1000);
    Serial.printf("Bin %s: saved calibration erased.\n", c.name);
  }
  else if (!strcmp(cmd.name, "raw")) { showRaw = !showRaw; Serial.printf("raw counts %s\n", showRaw ? "shown" : "hidden"); }
  else if (!strcmp(cmd.name, "test")) cmdTest(c, i);
}

static void handleLine(char* line) {
  Command cmd;
  switch (parseCommand(line, &cmd)) {
    case ParseResult::EMPTY: return;
    case ParseResult::NEEDS_BIN:
      Serial.println("Name the bin: `a <command>` or `b <command>` (for example `a tare`, `b cal 2.0`). Nothing was changed. Type `help`.");
      return;
    case ParseResult::ONE_BIN_ONLY:
      Serial.println("That command works on one bin at a time: use `a <command>` or `b <command>`. `all` is for show, save, raw and interval. Nothing was changed.");
      return;
    case ParseResult::UNKNOWN:
      Serial.println("Unknown command. Type `help`.");
      return;
    case ParseResult::OK: break;
  }
  if (!strcmp(cmd.name, "help")) { printHelp(); return; }
  for (int i = 0; i < NUM_BINS; i++) {
    if ((cmd.selector >> i) & 1) runBinCommand(i, cmd);
  }
}

static void pollSerial() {
  static char buf[48];
  static size_t len = 0;
  while (Serial.available() > 0) {
    const char c = (char)Serial.read();
    if (c == '\r') continue;
    if (c == '\n') {
      buf[len] = '\0';
      if (len > 0) handleLine(buf);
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
  Serial.println("EcoTrack smart bins - DUAL BIN sketch " FIRMWARE_VERSION);
  Serial.println("STATUS: compiled but not physically tested yet. Bins " BIN_ID_A " (A) and " BIN_ID_B " (B). Type `help` for commands.");
  for (int i = 0; i < NUM_BINS; i++) {
    initChannel(i);
    Channel& c = ch[i];
    pinMode(c.pinTrig, OUTPUT);
    digitalWrite(c.pinTrig, LOW);
    pinMode(c.pinEcho, INPUT);
    c.loadCell.begin(c.pinDout, c.pinSck);     // channel A of the HX711, gain 128
  }
  // The HX711 needs about 400 ms to settle after power-up; waiting here avoids a false "timeout" on the first reading.
  for (int i = 0; i < NUM_BINS; i++) {
    if (!ch[i].loadCell.wait_ready_timeout(1000)) Serial.printf("HX711 %s is not answering yet (not connected? check VCC/GND/DT/SCK). The sketch keeps running, and the other bin is not affected.\n", ch[i].name);
  }
  for (int i = 0; i < NUM_BINS; i++) { loadCalibration(i); printCalibration(ch[i]); }
#if ENABLE_TELEMETRY
  telemetry::begin();
  // Wi-Fi is on now, so the hardware random generator is fully seeded. A new nonce every boot: a restart or an erased flash can never repeat an old identity.
  readingIds.begin((uint32_t)esp_random() ^ (uint32_t)micros());
  Serial.printf("Telemetry: reading identity nonce %08lx (new at every boot; each reading is sent as <nonce>-<number>)\n", (unsigned long)readingIds.nonce);
#else
  Serial.println("Telemetry: OFF (ENABLE_TELEMETRY is 0). Nothing is sent anywhere.");
#endif
  for (int i = 0; i < NUM_BINS; i++) ch[i].lastReportMs = millis();
}

void loop() {
  pollSerial();
  const uint32_t now = millis();

  if (firstCycle || now - lastCycleMs >= READ_INTERVAL_MS) {
    firstCycle = false;
    lastCycleMs = now;
    measureAll();
    for (int i = 0; i < NUM_BINS; i++) printReading(ch[i]);
  }

  for (int i = 0; i < NUM_BINS; i++) {
    Channel& c = ch[i];
    if (!c.haveReading || now - c.lastReportMs < c.cal.reportIntervalS * 1000UL) continue;
    c.lastReportMs = now;
    char iso[24];
    char payload[PAYLOAD_MAX];
    char rid[24];
    const char* ridp = readingIds.peek(i, rid, sizeof rid) ? rid : nullptr;   // nullptr while telemetry is off: the payload is then exactly the old one
    if (buildPayload(payload, sizeof payload, c.binId, c.last, c.cal, isoNowUtc(iso, sizeof iso) ? iso : nullptr, ridp)) {
      if (ridp) readingIds.commit(i);                                           // used only now: a skipped reading does not burn a number
      Serial.printf("PAYLOAD bin %s (telemetry contract, %s): %s\n", c.name, ENABLE_TELEMETRY ? "queued for telemetry" : "printed only", payload);
#if ENABLE_TELEMETRY
      telemetry::submit(i, payload);
#endif
    } else {
      Serial.printf("PAYLOAD bin %s skipped: neither the weight nor the fill level of the latest reading is usable (see the flags above); nothing would be sent.\n", c.name);
    }
  }
#if ENABLE_TELEMETRY
  telemetry::tick();
#endif
  delay(5);
}
