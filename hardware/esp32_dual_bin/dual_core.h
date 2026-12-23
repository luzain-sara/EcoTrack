// dual_core.h - the decisions of the two-bin firmware, with NO Arduino calls, so they can be unit-tested on a PC
// (hardware/tests/test_dual_core.cpp). Everything that needs a pin, a clock or the network lives in the .ino / telemetry.h.
// STATUS: PROPOSED. Written without a compiler available; see docs/HARDWARE_SETUP.md for what has been checked.
//
// What is in here:
//   * the per-bin calibration and reading records and the flags a reading can carry;
//   * which signal of a reading may be sent (weight-only when the ultrasonic fails, fill-only when the load cell fails);
//   * the JSON payload (the same contract as the single-bin sketch: docs/SMART_BIN_BACKEND.md);
//   * the ping guard (never two pings in the air, a gap between pings and a longer gap between the two bins);
//   * the per-sensor health / back-off, the per-bin telemetry queue and the HTTP outcome classification;
//   * the serial command parser that REFUSES a command that does not name its bin.
#pragma once
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include "config.h"
#include "bin_math.h"

namespace dualbin {

// ------------------------------------------------------------------ flags (same meaning as the single-bin sketch, plus two)
constexpr uint16_t F_DIST_TIMEOUT = 1 << 0;   // no echo from any ping: sensor unplugged, nothing in range, or ECHO wiring wrong
constexpr uint16_t F_DIST_FEW     = 1 << 1;   // fewer than MIN_VALID_PINGS usable pings
constexpr uint16_t F_HX_TIMEOUT   = 1 << 2;   // HX711 never became ready: unplugged or SCK/DOUT wrong
constexpr uint16_t F_HX_SATURATED = 1 << 3;   // HX711 reading stuck at its limit: load cell wires wrong or open
constexpr uint16_t F_HX_UNSTABLE  = 1 << 4;   // samples disagree by more than UNSTABLE_FRACTION_OF_RATED of the rating
constexpr uint16_t F_W_UNCAL      = 1 << 5;   // no tare or no scale factor yet: weight is not reported
constexpr uint16_t F_D_UNCAL      = 1 << 6;   // empty/full distances are still the placeholders: fill is not reported
constexpr uint16_t F_W_NEGATIVE   = 1 << 7;   // weight clearly below zero: re-tare, or the load cell is wired the other way round
constexpr uint16_t F_BEYOND_EMPTY = 1 << 8;   // farther than an empty bin can be
constexpr uint16_t F_RATED_UNSET  = 1 << 9;   // load cell capacity (5 or 10 kg) has not been entered: weight is not reported
constexpr uint16_t F_NEAR_OVERLOAD = 1 << 10; // waste + platform + bin is close to the load cell rating
constexpr uint16_t F_OVERLOAD     = 1 << 11;  // waste + platform + bin exceeds the rating: weight not sent, remove weight
constexpr uint16_t F_DIST_BACKOFF = 1 << 12;  // the ultrasonic sensor has been silent for several cycles: it is only probed now and then
constexpr uint16_t F_HX_BACKOFF   = 1 << 13;  // the HX711 has been silent for several cycles: it is only probed now and then

struct Calibration {
  long     offset;          // raw counts with the empty bin on the platform (tare)
  float    countsPerKg;     // raw counts per kilogram; 0 = not calibrated
  float    emptyCm;         // sensor face to the bottom of the empty bin
  float    fullCm;          // sensor face to the surface at 100 %
  bool     tared;
  bool     emptySet;
  bool     fullSet;
  float    ratedKg;         // load cell capacity of THIS bin (5 or 10)
  bool     ratedSet;
  float    platformBinKg;   // platform + bin on a kitchen scale; counts against the rating
  uint32_t reportIntervalS; // seconds between payloads for THIS bin
};

struct Reading {
  float    distanceCm;      // NAN = no valid distance
  int      validPings;
  float    fillPct;         // NAN = unknown
  bool     rawOk;
  double   rawMean;
  long     rawSpread;
  float    weightKg;        // NAN = unknown / not calibrated; never negative once set (see settleWeight)
  uint16_t flags;
};

inline void resetCalibration(Calibration* c, uint32_t defaultIntervalS) {
  c->offset = 0; c->countsPerKg = 0.0f;
  c->emptyCm = DEFAULT_EMPTY_DISTANCE_CM; c->fullCm = DEFAULT_FULL_DISTANCE_CM;
  c->tared = false; c->emptySet = false; c->fullSet = false;
  c->ratedKg = LOAD_CELL_RATED_KG_DEFAULT; c->ratedSet = false;
  c->platformBinKg = 0.0f; c->reportIntervalS = defaultIntervalS;
}

inline void clearReading(Reading* r) {
  r->distanceCm = NAN; r->validPings = 0; r->fillPct = NAN;
  r->rawOk = false; r->rawMean = 0.0; r->rawSpread = 0; r->weightKg = NAN; r->flags = 0;
}

inline bool distanceCalibrated(const Calibration& c) { return c.emptySet && c.fullSet; }
inline bool weightCalibrated(const Calibration& c) { return c.tared && c.countsPerKg != 0.0f; }

// ------------------------------------------------------------------ the two signals are judged SEPARATELY
// A bin whose ultrasonic sensor fails still reports its weight, and a bin whose load cell fails still reports its fill level.
// Nothing is sent from an uncalibrated sensor: the backend turns a fill or weight at the collection threshold into a collection request.
inline bool fillUsable(const Reading& r, const Calibration& c) {
  return distanceCalibrated(c) && !isnan(r.distanceCm) && !isnan(r.fillPct) && !(r.flags & (F_BEYOND_EMPTY | F_DIST_BACKOFF));
}
inline bool weightUsable(const Reading& r, const Calibration& c) {
  return weightCalibrated(c) && c.ratedSet && r.rawOk && !isnan(r.weightKg) && r.weightKg >= 0.0f &&
         !(r.flags & (F_HX_SATURATED | F_OVERLOAD | F_W_NEGATIVE | F_HX_BACKOFF));
}
inline bool anyUsable(const Reading& r, const Calibration& c) { return fillUsable(r, c) || weightUsable(r, c); }

// The backend accepts weights of 0 and above only. Noise a little below zero is reported as 0; a weight clearly below zero is a
// fault (the tare is wrong or the load cell is wired the other way round) and is flagged, so no weight is sent for it.
inline float settleWeight(float weightKg, float ratedKg, uint16_t* flags) {
  if (isnan(weightKg)) return weightKg;
  if (weightKg >= 0.0f) return weightKg;
  if (weightKg >= -NEGATIVE_NOISE_FRACTION_OF_RATED * ratedKg) return 0.0f;
  *flags |= F_W_NEGATIVE;
  return weightKg;
}

// ------------------------------------------------------------------ payload (the single-bin contract, per bin)
inline void fmtOrNull(char* out, size_t cap, float v, int decimals) {
  if (isnan(v)) snprintf(out, cap, "null");
  else snprintf(out, cap, "%.*f", decimals, (double)v);
}

// Builds the telemetry JSON for ONE bin. `isoUtc` is nullptr while the device clock is not set (the backend then uses the receive time).
// Returns false and writes nothing when neither signal is usable, so an empty or invented reading is never sent.
// An unusable signal is sent as null, so the backend never mistakes it for a measurement; the distance travels with the fill level only.
// `readingId` (optional, nullptr = omitted) is the identity of THIS reading, made once by ReadingIdentity below and carried inside the queued payload, so
// every retry of a lost answer sends exactly the same bytes and the backend can recognise the repeat even when the clock was never set.
inline bool buildPayload(char* out, size_t cap, const char* binId, const Reading& r, const Calibration& c, const char* isoUtc,
                         const char* readingId = nullptr) {
  const bool sendFill = fillUsable(r, c), sendWeight = weightUsable(r, c);
  if (!sendFill && !sendWeight) return false;
  char w[16], f[16], d[16], ts[32];
  fmtOrNull(w, sizeof w, sendWeight ? r.weightKg : NAN, 2);
  fmtOrNull(f, sizeof f, sendFill ? roundf(r.fillPct) : NAN, 0);
  fmtOrNull(d, sizeof d, sendFill ? r.distanceCm : NAN, 1);
  if (isoUtc && isoUtc[0]) snprintf(ts, sizeof ts, "\"%s\"", isoUtc); else snprintf(ts, sizeof ts, "null");
  char rid[48];
  if (readingId && readingId[0]) snprintf(rid, sizeof rid, ",\"reading_id\":\"%s\"", readingId); else rid[0] = '\0';
  int n = snprintf(out, cap,
                   "{\"bin_id\":\"%s\",\"weight_kg\":%s,\"fill_level_percent\":%s,\"distance_cm\":%s,\"timestamp\":%s%s}",
                   binId, w, f, d, ts, rid);
  if (n < 0 || (size_t)n >= cap) { if (cap > 0) out[0] = '\0'; return false; }
  return true;
}

// ------------------------------------------------------------------ reading identity (retry de-duplication without a clock)
// Each reading gets "<boot nonce, 8 hex digits>-<sequence of that bin, decimal>", for example "9f3a51c2-17".
//   * The sequence is per bin, so the two bins never share an identity space (the backend also scopes it by bin).
//   * The nonce is random per boot, so a restart, a power cut, or an erased flash can never repeat an earlier identity (2^-32 chance of
//     meeting an old nonce) and nothing has to be saved to flash: no wear, no state to lose.
//   * peek() formats the NEXT identity without using it; commit() uses it. A reading that could not be built (no usable signal) therefore
//     does not burn a number, and a retry never asks for a new one: it re-sends the already queued payload.
// Until begin() is called (telemetry is off) peek() returns false and the payload is the same as before this field existed.
constexpr int ID_BINS = 2;
struct ReadingIdentity {
  uint32_t nonce;
  uint32_t seq[ID_BINS];
  bool     ready;
  ReadingIdentity() { reset(); }
  void reset() { nonce = 0; ready = false; for (int i = 0; i < ID_BINS; i++) seq[i] = 0; }
  void begin(uint32_t bootNonce) { reset(); nonce = bootNonce; ready = true; }
  bool peek(int bin, char* out, size_t cap) const {
    if (!ready || bin < 0 || bin >= ID_BINS || !out || cap < 21) return false;
    const int n = snprintf(out, cap, "%08lx-%lu", (unsigned long)nonce, (unsigned long)(seq[bin] + 1));
    return n > 0 && (size_t)n < cap;
  }
  void commit(int bin) { if (ready && bin >= 0 && bin < ID_BINS) seq[bin]++; }
};

// ------------------------------------------------------------------ ping guard: the ONLY place that decides when a ping may start
// One ping in the air at a time; PING_GAP_MS between pings of one sensor; BIN_SWITCH_GAP_MS between the last ping of one bin and the
// first of the other. All time arithmetic is wrap-safe (millis() overflows after about 49 days).
class PingGuard {
 public:
  PingGuard() { reset(); }
  void reset() { haveLast_ = false; inFlight_ = false; lastBin_ = -1; lastEndMs_ = 0; violations_ = 0; pings_ = 0; }
  // 0 when a ping of `bin` may start now, otherwise the milliseconds to wait.
  uint32_t waitMs(uint32_t nowMs, int bin) const {
    if (inFlight_) return PING_GAP_MS;
    if (!haveLast_) return 0;
    const uint32_t need = (bin == lastBin_) ? PING_GAP_MS : BIN_SWITCH_GAP_MS;
    const uint32_t elapsed = nowMs - lastEndMs_;
    return elapsed >= need ? 0 : need - elapsed;
  }
  bool mayPing(uint32_t nowMs, int bin) const { return !inFlight_ && waitMs(nowMs, bin) == 0; }
  // Call at the start of a ping. Returns false (and counts a violation) when the rules were not respected; the firmware waits first, so it never is.
  bool begin(uint32_t nowMs, int bin) {
    const bool ok = mayPing(nowMs, bin);
    if (!ok) violations_++;
    inFlight_ = true; lastBin_ = bin; pings_++;
    return ok;
  }
  void end(uint32_t nowMs) { inFlight_ = false; haveLast_ = true; lastEndMs_ = nowMs; }
  uint32_t violations() const { return violations_; }
  uint32_t pings() const { return pings_; }
  bool inFlight() const { return inFlight_; }
 private:
  bool haveLast_, inFlight_;
  int lastBin_;
  uint32_t lastEndMs_, violations_, pings_;
};

// ------------------------------------------------------------------ sensor health: a silent sensor is probed less and less often
struct SensorHealth {
  uint8_t  failures;       // consecutive silent cycles
  uint32_t nextTryMs;
  void reset() { failures = 0; nextTryMs = 0; }
};

inline uint32_t probeDelayMs(uint8_t failures) {
  if (failures < PROBE_AFTER_FAILURES) return 0;
  uint32_t d = PROBE_BASE_MS;
  for (uint8_t i = PROBE_AFTER_FAILURES; i < failures && d < PROBE_MAX_MS; i++) d *= 2;
  return d > PROBE_MAX_MS ? PROBE_MAX_MS : d;
}
inline bool sensorMayRun(const SensorHealth& h, uint32_t nowMs) {
  return h.failures < PROBE_AFTER_FAILURES || (int32_t)(nowMs - h.nextTryMs) >= 0;
}
// `answered` = the sensor delivered something (an echo, an HX711 sample), even if it was not usable.
inline void sensorRecord(SensorHealth* h, bool answered, uint32_t nowMs) {
  if (answered) { h->failures = 0; h->nextTryMs = 0; return; }
  if (h->failures < 255) h->failures++;
  h->nextTryMs = nowMs + probeDelayMs(h->failures);
}

// ------------------------------------------------------------------ one telemetry queue PER BIN
constexpr size_t PAYLOAD_MAX = 200;
constexpr int    QUEUE_LEN   = 10;           // unsent readings kept per bin; the oldest is dropped first

struct PayloadQueue {
  char     slot[QUEUE_LEN][PAYLOAD_MAX];
  uint32_t enqueuedMs[QUEUE_LEN];
  uint8_t  attempts[QUEUE_LEN];
  int      head, count;
  uint32_t droppedOldest, droppedExpired, droppedAttempts;
  uint8_t  sendFailures;                     // consecutive failed attempts of the head, drives the retry delay
  uint32_t nextSendMs;                       // only meaningful while `deferred` is true
  bool     deferred;                         // false = may send now. NEVER encode "now" as nextSendMs == 0: (int32_t)(millis() - 0) turns negative after 24.8 days of uptime and would stall the queue until millis() wraps

  void clear() { head = 0; count = 0; droppedOldest = droppedExpired = droppedAttempts = 0; sendFailures = 0; nextSendMs = 0; deferred = false; }
  bool empty() const { return count == 0; }
  bool push(const char* payload, uint32_t nowMs) {
    const size_t n = payload ? strlen(payload) : 0;
    if (n == 0 || n >= PAYLOAD_MAX) return false;
    if (count == QUEUE_LEN) { head = (head + 1) % QUEUE_LEN; count--; droppedOldest++; }
    const int tail = (head + count) % QUEUE_LEN;
    memcpy(slot[tail], payload, n + 1);
    enqueuedMs[tail] = nowMs; attempts[tail] = 0;
    count++;
    return true;
  }
  const char* front() const { return count > 0 ? slot[head] : nullptr; }
  void pop() { if (count > 0) { head = (head + 1) % QUEUE_LEN; count--; sendFailures = 0; nextSendMs = 0; deferred = false; } }
  // Drops the readings that are too old to be useful (their device time would be refused or their meaning stale).
  void expire(uint32_t nowMs, uint32_t maxAgeMs) {
    while (count > 0 && (uint32_t)(nowMs - enqueuedMs[head]) > maxAgeMs) { head = (head + 1) % QUEUE_LEN; count--; droppedExpired++; sendFailures = 0; nextSendMs = 0; deferred = false; }
  }
  bool mayTrySend(uint32_t nowMs) const { return count > 0 && (!deferred || (int32_t)(nowMs - nextSendMs) >= 0); }
  // Do not try again before `delayMs` from now (wrap-safe, see `deferred`).
  void deferSend(uint32_t nowMs, uint32_t delayMs) { nextSendMs = nowMs + delayMs; deferred = true; }
  // After a failed attempt of the head: count it, schedule the next try, and drop the reading when its attempts are used up.
  // Returns true when the reading was dropped.
  bool failedAttempt(uint32_t nowMs);
};

inline uint32_t sendRetryDelayMs(uint8_t failures) {
  uint32_t d = SEND_RETRY_MIN_MS;
  for (uint8_t i = 1; i < failures && d < SEND_RETRY_MAX_MS; i++) d *= 2;
  return d > SEND_RETRY_MAX_MS ? SEND_RETRY_MAX_MS : d;
}

inline bool PayloadQueue::failedAttempt(uint32_t nowMs) {
  if (count == 0) return false;
  if (attempts[head] < 255) attempts[head]++;
  if (sendFailures < 255) sendFailures++;
  deferSend(nowMs, sendRetryDelayMs(sendFailures));
  if (attempts[head] >= SEND_MAX_ATTEMPTS) { droppedAttempts++; pop(); return true; }
  return false;
}

// Round robin: the first bin at or after `start` whose queue has something to send and may try now; -1 when none. A bin that is
// waiting for its retry delay (or has nothing queued) is skipped, so one bin's trouble never makes the other bin wait.
inline int pickBinToSend(const PayloadQueue* queues, int n, int start, uint32_t nowMs) {
  for (int k = 0; k < n; k++) {
    const int candidate = (start + k) % n;
    if (queues[candidate].mayTrySend(nowMs)) return candidate;
  }
  return -1;
}

enum class SendOutcome : uint8_t { SENT, RETRY, DROP_KEY_REJECTED, DROP_WRONG_BIN, DROP_REJECTED };

// 401 = key missing/wrong/REVOKED, 403 = the key belongs to another bin (BIN_MISMATCH) or the bin is deactivated, other 4xx = the reading
// itself is refused. Retrying any of those can never succeed. Network failures (negative codes), 408, 429 and 5xx are retried.
inline SendOutcome classifyHttp(int code) {
  if (code >= 200 && code < 300) return SendOutcome::SENT;
  if (code == 401) return SendOutcome::DROP_KEY_REJECTED;
  if (code == 403) return SendOutcome::DROP_WRONG_BIN;
  if (code >= 400 && code < 500 && code != 408 && code != 429) return SendOutcome::DROP_REJECTED;
  return SendOutcome::RETRY;
}

// ------------------------------------------------------------------ what may be configured (pure string checks; nullptr = fine)
inline bool contains(const char* s, const char* needle) { return s && strstr(s, needle) != nullptr; }

inline const char* keyProblem(const char* key) {
  if (!key || !key[0] || contains(key, "REPLACE_ME")) return "no device key configured";
  if (strncmp(key, "eyJ", 3) == 0) return "the device key looks like a JWT / Supabase key: never put those on a device";
  if (strncmp(key, "bdk_", 4) != 0) return "the device key must be the one issued by the backend (it starts with bdk_)";
  return nullptr;
}

inline const char* endpointProblem(const char* url, bool haveRootCa, bool allowInsecureTls, bool allowPlainHttp) {
  if (!url || !url[0] || contains(url, "REPLACE_ME")) return "TELEMETRY_URL is still the placeholder: put your backend's address in secrets.h";
  if (!contains(url, "/api/telemetry/readings")) return "TELEMETRY_URL must end with /api/telemetry/readings (the only endpoint a device key works on)";
  const bool https = strncmp(url, "https://", 8) == 0, http = strncmp(url, "http://", 7) == 0;
  if (!https && !http) return "TELEMETRY_URL must start with https:// (or http:// with the lab switch)";
  if (https && !haveRootCa && !allowInsecureTls) return "https needs TELEMETRY_ROOT_CA (or the lab-only TELEMETRY_ALLOW_INSECURE_TLS)";
  if (http && !allowPlainHttp) return "plain http:// is refused (the device key would travel unencrypted); lab only: TELEMETRY_ALLOW_PLAIN_HTTP";
  return nullptr;
}

// Two bins with the SAME key is a copy-and-paste mistake: the server would answer 403 BIN_MISMATCH for one of them.
inline const char* keysProblem(const char* keyA, const char* keyB) {
  if (keyA && keyB && keyA[0] && strcmp(keyA, keyB) == 0) return "bin A and bin B use the same device key: each bin needs its own key (a key is valid for one bin only)";
  return nullptr;
}

// ------------------------------------------------------------------ serial commands: every command names its bin
constexpr uint8_t SEL_A = 1, SEL_B = 2, SEL_ALL = 3;
enum class ParseResult : uint8_t { OK, EMPTY, NEEDS_BIN, ONE_BIN_ONLY, UNKNOWN };

struct Command {
  uint8_t selector;     // SEL_A, SEL_B or SEL_ALL
  char    name[12];
  char    arg[20];
  bool    hasArg;
};

inline bool isBinCommand(const char* n) {
  return !strcmp(n, "show") || !strcmp(n, "rated") || !strcmp(n, "tarekg") || !strcmp(n, "interval") || !strcmp(n, "tare") || !strcmp(n, "cal") ||
         !strcmp(n, "empty") || !strcmp(n, "full") || !strcmp(n, "save") || !strcmp(n, "reset") || !strcmp(n, "raw") || !strcmp(n, "test");
}
// What `all` may do: it never calibrates, resets or measures a single platform.
inline bool allowedForAll(const char* n) { return !strcmp(n, "show") || !strcmp(n, "save") || !strcmp(n, "raw") || !strcmp(n, "interval"); }

inline void lowerInPlace(char* s) { for (; *s; ++s) if (*s >= 'A' && *s <= 'Z') *s = (char)(*s + 32); }

// Splits "b cal 2.0" into selector, name and argument. `line` is modified. `save` and `help` need no bin (`save` saves both).
inline ParseResult parseCommand(char* line, Command* out) {
  out->selector = 0; out->name[0] = '\0'; out->arg[0] = '\0'; out->hasArg = false;
  lowerInPlace(line);
  char* tok[3] = {nullptr, nullptr, nullptr};
  int n = 0;
  char* p = line;
  while (*p && n < 3) {
    while (*p == ' ' || *p == '\t') p++;
    if (!*p) break;
    tok[n++] = p;
    while (*p && *p != ' ' && *p != '\t') p++;
    if (*p) { *p = '\0'; p++; }
  }
  if (n == 0) return ParseResult::EMPTY;
  const char* first = tok[0];
  int nameIdx;
  if (!strcmp(first, "a")) { out->selector = SEL_A; nameIdx = 1; }
  else if (!strcmp(first, "b")) { out->selector = SEL_B; nameIdx = 1; }
  else if (!strcmp(first, "all")) { out->selector = SEL_ALL; nameIdx = 1; }
  else if (!strcmp(first, "help")) { snprintf(out->name, sizeof out->name, "help"); return ParseResult::OK; }
  else if (!strcmp(first, "save")) { out->selector = SEL_ALL; snprintf(out->name, sizeof out->name, "save"); return ParseResult::OK; }
  else return isBinCommand(first) ? ParseResult::NEEDS_BIN : ParseResult::UNKNOWN;
  if (nameIdx >= n) return ParseResult::UNKNOWN;                 // "a" on its own
  const char* name = tok[nameIdx];
  if (strlen(name) >= sizeof out->name || !isBinCommand(name)) return ParseResult::UNKNOWN;
  if (out->selector == SEL_ALL && !allowedForAll(name)) return ParseResult::ONE_BIN_ONLY;
  snprintf(out->name, sizeof out->name, "%s", name);
  if (nameIdx + 1 < n) {
    if (strlen(tok[nameIdx + 1]) >= sizeof out->arg) return ParseResult::UNKNOWN;
    snprintf(out->arg, sizeof out->arg, "%s", tok[nameIdx + 1]);
    out->hasArg = true;
  }
  return ParseResult::OK;
}

}  // namespace dualbin
