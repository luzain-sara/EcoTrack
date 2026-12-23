// Host-side unit test for esp32_dual_bin/dual_core.h (no ESP32, no Arduino needed).
// Build and run on a PC with any C++11 compiler, from the repository root:
//   g++ -std=c++11 -Wall -Wextra -o test_dual_core hardware/tests/test_dual_core.cpp && ./test_dual_core
// STATUS: compiled and run 2026-12-20 with zig c++ 0.17.1 (-std=c++11 and -std=c++17, -Wall -Wextra, no warnings): all checks passed. Host test only: it says nothing about real sensors.
// The same behaviours are mirrored and checked against the real backend in backend/tests/test_smartbins_dual_firmware.py.
#include <cstdio>
#include <cstdlib>
#include <cmath>
#include <cstring>
#include <string>
#include "../esp32_dual_bin/dual_core.h"

static int failures = 0;
#define CHECK(cond) do { if (!(cond)) { std::printf("FAIL line %d: %s\n", __LINE__, #cond); failures++; } } while (0)
#define STREQ(a, b) do { std::string _a = (a), _b = (b); if (_a != _b) { std::printf("FAIL line %d: \"%s\" != \"%s\"\n", __LINE__, _a.c_str(), _b.c_str()); failures++; } } while (0)

using namespace dualbin;

static Calibration calibrated(float rated = 5.0f) {
  Calibration c; resetCalibration(&c, 30);
  c.tared = true; c.countsPerKg = 1000.0f; c.emptySet = true; c.fullSet = true; c.ratedSet = true; c.ratedKg = rated;
  return c;
}
static Reading good() {
  Reading r; clearReading(&r);
  r.distanceCm = 14.0f; r.validPings = 5; r.fillPct = 88.4615f; r.rawOk = true; r.weightKg = 3.21f;
  return r;
}

int main() {
  // ---- two bins, two sets of pins, none shared (also enforced by static_assert in config.h)
  CHECK(NUM_BINS == 2);
  CHECK(PIN_A_TRIG != PIN_B_TRIG && PIN_A_ECHO != PIN_B_ECHO && PIN_A_HX_DOUT != PIN_B_HX_DOUT && PIN_A_HX_SCK != PIN_B_HX_SCK);
  CHECK(popcount64(PIN_MASK) == 8);
  CHECK(READ_INTERVAL_MS >= 3000);

  // ---- weight-only and fill-only (the two signals are judged separately)
  { Calibration c = calibrated(); Reading r = good();
    CHECK(fillUsable(r, c) && weightUsable(r, c) && anyUsable(r, c)); }
  { Calibration c = calibrated(); Reading r = good();                          // ultrasonic failed: weight only
    r.distanceCm = NAN; r.fillPct = NAN; r.flags |= F_DIST_TIMEOUT | F_DIST_FEW;
    CHECK(!fillUsable(r, c) && weightUsable(r, c));
    char out[200]; CHECK(buildPayload(out, sizeof out, "IND-001", r, c, nullptr));
    STREQ(out, "{\"bin_id\":\"IND-001\",\"weight_kg\":3.21,\"fill_level_percent\":null,\"distance_cm\":null,\"timestamp\":null}"); }
  { Calibration c = calibrated(); Reading r = good();                          // load cell failed: fill only
    r.rawOk = false; r.weightKg = NAN; r.flags |= F_HX_TIMEOUT;
    CHECK(fillUsable(r, c) && !weightUsable(r, c));
    char out[200]; CHECK(buildPayload(out, sizeof out, "IND-002", r, c, nullptr));
    STREQ(out, "{\"bin_id\":\"IND-002\",\"weight_kg\":null,\"fill_level_percent\":88,\"distance_cm\":14.0,\"timestamp\":null}"); }
  { Calibration c = calibrated(); Reading r = good();                          // both failed: nothing is built
    r.distanceCm = NAN; r.fillPct = NAN; r.rawOk = false; r.weightKg = NAN;
    char out[200] = "x"; CHECK(!buildPayload(out, sizeof out, "IND-001", r, c, nullptr)); CHECK(out[0] == 'x'); }
  { Calibration c = calibrated(); Reading r = good();                          // timestamp passes through only when the clock is set
    char out[200]; CHECK(buildPayload(out, sizeof out, "IND-001", r, c, "2026-12-20T10:15:30Z"));
    CHECK(std::strstr(out, "\"timestamp\":\"2026-12-20T10:15:30Z\"") != nullptr); }

  // ---- nothing is sent from an uncalibrated sensor
  { Calibration c = calibrated(); c.emptySet = false; Reading r = good(); CHECK(!fillUsable(r, c) && weightUsable(r, c)); }
  { Calibration c = calibrated(); c.tared = false;   Reading r = good(); CHECK(fillUsable(r, c) && !weightUsable(r, c)); }
  { Calibration c = calibrated(); c.ratedSet = false; Reading r = good(); CHECK(!weightUsable(r, c)); }
  { Calibration c = calibrated(); Reading r = good(); r.flags |= F_BEYOND_EMPTY; CHECK(!fillUsable(r, c) && weightUsable(r, c)); }
  { Calibration c = calibrated(); Reading r = good(); r.flags |= F_OVERLOAD;     CHECK(fillUsable(r, c) && !weightUsable(r, c)); }
  { Calibration c = calibrated(); Reading r = good(); r.flags |= F_HX_SATURATED; CHECK(!weightUsable(r, c)); }
  { Calibration c = calibrated(); Reading r = good(); r.flags |= F_DIST_BACKOFF | F_HX_BACKOFF; CHECK(!fillUsable(r, c) && !weightUsable(r, c)); }

  // ---- the backend accepts weights of 0 and above only
  { uint16_t f = 0; CHECK(settleWeight(-0.04f, 5.0f, &f) == 0.0f && f == 0); }          // noise under the 2 % band: 0
  { uint16_t f = 0; float w = settleWeight(-0.5f, 5.0f, &f); CHECK(w < 0.0f && (f & F_W_NEGATIVE)); }
  { uint16_t f = 0; CHECK(settleWeight(1.25f, 10.0f, &f) == 1.25f && f == 0); }
  { uint16_t f = 0; CHECK(std::isnan(settleWeight(NAN, 5.0f, &f)) && f == 0); }
  { Calibration c = calibrated(); Reading r = good(); r.weightKg = -0.5f; r.flags |= F_W_NEGATIVE; CHECK(!weightUsable(r, c)); }

  // ---- ping guard: never two pings in the air, gaps respected, wrap-safe
  { PingGuard g;
    CHECK(g.mayPing(1000, 0));                                    // the very first ping may start at once
    CHECK(g.begin(1000, 0)); CHECK(!g.mayPing(1000, 1) && g.inFlight());   // one ping in the air: nothing else may start
    g.end(1030);
    CHECK(g.waitMs(1030, 0) == PING_GAP_MS && g.waitMs(1060, 0) == PING_GAP_MS - 30);   // same sensor: 60 ms
    CHECK(g.waitMs(1030, 1) == BIN_SWITCH_GAP_MS);                                      // the other bin: 100 ms of silence
    CHECK(!g.mayPing(1129, 1) && g.mayPing(1130, 1));
    CHECK(g.begin(1130, 1) && g.violations() == 0);
    g.end(1160);
    CHECK(g.mayPing(1220, 1) && !g.mayPing(1219, 1));
    CHECK(!g.begin(1161, 1) && g.violations() == 1); }                                   // a ping started too early is counted
  { PingGuard g; g.begin(0xFFFFFFF0u, 0); g.end(0xFFFFFFFAu);                                // millis() wraps
    CHECK(!g.mayPing(0xFFFFFFFFu, 0) && g.mayPing(0x00000040u, 0)); }
  { // a whole cycle driven the way the sketch does it: A x5, then B x5; no violation, no overlap, and each gap respected
    PingGuard g; uint32_t t = 0; int last = -1; uint32_t lastEnd = 0; bool ok = true;
    for (int bin = 0; bin < 2; bin++) for (int k = 0; k < PINGS_PER_READING; k++) {
      t += g.waitMs(t, bin);
      if (last >= 0) { const uint32_t need = (bin == last) ? PING_GAP_MS : BIN_SWITCH_GAP_MS; if (t - lastEnd < need) ok = false; }
      if (!g.begin(t, bin)) ok = false;
      t += 30; g.end(t); last = bin; lastEnd = t;
    }
    CHECK(ok && g.violations() == 0 && g.pings() == 10); }

  // ---- a silent sensor is probed less and less often, and recovers at once
  { SensorHealth h; h.reset();
    CHECK(sensorMayRun(h, 0));
    sensorRecord(&h, false, 0); sensorRecord(&h, false, 0); CHECK(sensorMayRun(h, 0) && h.failures == 2);
    sensorRecord(&h, false, 1000);                                   // third silent cycle: now backing off
    CHECK(!sensorMayRun(h, 1000) && !sensorMayRun(h, 1000 + PROBE_BASE_MS - 1) && sensorMayRun(h, 1000 + PROBE_BASE_MS));
    CHECK(probeDelayMs(PROBE_AFTER_FAILURES) == PROBE_BASE_MS && probeDelayMs(PROBE_AFTER_FAILURES + 1) == 2 * PROBE_BASE_MS);
    CHECK(probeDelayMs(250) == PROBE_MAX_MS && probeDelayMs(0) == 0 && probeDelayMs(PROBE_AFTER_FAILURES - 1) == 0);
    sensorRecord(&h, true, 5000); CHECK(h.failures == 0 && sensorMayRun(h, 5000)); }

  // ---- one queue per bin: a full or stuck queue of one bin cannot touch the other
  { PayloadQueue a, b; a.clear(); b.clear();
    for (int i = 0; i < QUEUE_LEN + 3; i++) { char p[40]; std::snprintf(p, sizeof p, "{\"n\":%d}", i); CHECK(a.push(p, 1000 + i)); }
    CHECK(a.count == QUEUE_LEN && a.droppedOldest == 3 && b.count == 0);
    STREQ(a.front(), "{\"n\":3}");                                            // the three oldest were dropped
    CHECK(b.push("{\"bin\":\"B\"}", 2000)); STREQ(b.front(), "{\"bin\":\"B\"}"); CHECK(a.count == QUEUE_LEN);   // bin B's queue is its own
    CHECK(!a.push("", 0) && !a.push(nullptr, 0));
    std::string big(PAYLOAD_MAX, 'x'); CHECK(!a.push(big.c_str(), 0)); }
  { PayloadQueue q; q.clear(); q.push("old", 0); q.push("new", 200000);
    q.expire(250000, QUEUE_MAX_AGE_MS);                                        // "old" is 250 s old: gone; "new" is 50 s old: kept
    CHECK(q.count == 1 && q.droppedExpired == 1); STREQ(q.front(), "new"); }
  { PayloadQueue q; q.clear(); q.push("p", 0);
    CHECK(q.mayTrySend(0));
    for (int i = 1; i < SEND_MAX_ATTEMPTS; i++) { CHECK(!q.failedAttempt(1000)); CHECK(!q.mayTrySend(1000)); }   // retry delay grows
    CHECK(q.count == 1);
    CHECK(q.failedAttempt(1000) && q.count == 0 && q.droppedAttempts == 1); }                                     // the last attempt drops it
  { CHECK(sendRetryDelayMs(1) == SEND_RETRY_MIN_MS && sendRetryDelayMs(2) == 2 * SEND_RETRY_MIN_MS && sendRetryDelayMs(200) == SEND_RETRY_MAX_MS); }

  // ---- uptime beyond 2^31 ms (24.8 days): a queue that may send "now" must still send (regression: nextSendMs == 0 used to stall it)
  { const uint32_t late[] = {2147483648u, 3000000000u, 4000000000u, 0xFFFFFFF0u};
    for (uint32_t t : late) {
      PayloadQueue q; q.clear(); q.push("p", t);
      CHECK(q.mayTrySend(t));                                          // fresh queue, never failed
      q.push("q", t); q.pop(); CHECK(q.mayTrySend(t));                 // after a successful send
      q.failedAttempt(t); CHECK(!q.mayTrySend(t) && !q.mayTrySend(t + SEND_RETRY_MIN_MS - 1) && q.mayTrySend(t + SEND_RETRY_MIN_MS));   // retry delay still honoured, wrap-safe
      q.clear(); q.push("old", t - 250000u); q.push("new", t); q.expire(t, QUEUE_MAX_AGE_MS); CHECK(q.count == 1 && q.mayTrySend(t));   // after an expiry
      q.deferSend(t, 5000); CHECK(!q.mayTrySend(t + 4999) && q.mayTrySend(t + 5000));
    } }

  // ---- two queues, one radio: the round robin never lets one bin hold the other back
  { PayloadQueue qs[2]; qs[0].clear(); qs[1].clear();
    CHECK(pickBinToSend(qs, 2, 0, 1000) == -1);                        // nothing queued
    qs[1].push("b", 1000); CHECK(pickBinToSend(qs, 2, 0, 1000) == 1);  // only bin B has something: B goes first even when A is "next"
    qs[0].push("a", 1000); CHECK(pickBinToSend(qs, 2, 0, 1000) == 0 && pickBinToSend(qs, 2, 1, 1000) == 1);
    qs[0].failedAttempt(1000);                                         // bin A waits for its retry delay ...
    CHECK(pickBinToSend(qs, 2, 0, 1001) == 1);                         // ... and bin B is served at once
    qs[1].pop(); CHECK(pickBinToSend(qs, 2, 0, 1001) == -1 && pickBinToSend(qs, 2, 0, 1000 + SEND_RETRY_MIN_MS) == 0); }

  // ---- a whole outage / revocation timeline, driven exactly as telemetry::tick() drives the queues (no Arduino, a scripted server)
  { PayloadQueue qs[2]; qs[0].clear(); qs[1].clear();
    int nextBin = 0; uint32_t t = 100000; int sentA = 0, sentB = 0, droppedA = 0;
    int serverA = 503, serverB = 200;                                  // bin A's key is failing at first, bin B's server is fine
    for (int step = 0; step < 400; step++) {
      t += 1000;
      if (step % 5 == 0) { qs[0].push("{\"bin\":\"A\"}", t); qs[1].push("{\"bin\":\"B\"}", t); }
      if (step == 150) serverA = 200;                                  // bin A recovers
      if (step == 250) serverA = 401;                                  // later bin A's key is revoked
      for (int i = 0; i < 2; i++) qs[i].expire(t, QUEUE_MAX_AGE_MS);
      const int bin = pickBinToSend(qs, 2, nextBin, t);
      if (bin < 0) continue;
      nextBin = (bin + 1) % 2;
      const int code = bin == 0 ? serverA : serverB;
      const SendOutcome o = classifyHttp(code);
      if (o == SendOutcome::SENT) { qs[bin].pop(); (bin == 0 ? sentA : sentB)++; }
      else if (o != SendOutcome::RETRY) { qs[bin].pop(); if (bin == 0) droppedA++; }
      else qs[bin].failedAttempt(t);
    }
    CHECK(sentB == 80);                                                // every one of bin B's 80 readings arrived, whatever happened to bin A
    CHECK(sentA > 0 && droppedA > 0);                                  // bin A delivered after recovering and dropped (not retried) after the 401
    CHECK(qs[0].count <= QUEUE_LEN && qs[1].count == 0); }

  // ---- HTTP answers: what is retried and what is dropped
  CHECK(classifyHttp(200) == SendOutcome::SENT && classifyHttp(201) == SendOutcome::SENT);
  CHECK(classifyHttp(401) == SendOutcome::DROP_KEY_REJECTED && classifyHttp(403) == SendOutcome::DROP_WRONG_BIN);
  CHECK(classifyHttp(422) == SendOutcome::DROP_REJECTED && classifyHttp(413) == SendOutcome::DROP_REJECTED);
  CHECK(classifyHttp(408) == SendOutcome::RETRY && classifyHttp(429) == SendOutcome::RETRY && classifyHttp(500) == SendOutcome::RETRY && classifyHttp(503) == SendOutcome::RETRY);
  CHECK(classifyHttp(-1) == SendOutcome::RETRY && classifyHttp(-11) == SendOutcome::RETRY);

  // ---- configuration checks
  CHECK(keyProblem("REPLACE_ME") != nullptr && keyProblem("") != nullptr && keyProblem(nullptr) != nullptr);
  CHECK(keyProblem("eyJhbGciOi.payload.sig") != nullptr && keyProblem("not_a_key") != nullptr);
  CHECK(keyProblem("bdk_fixture") == nullptr);
  CHECK(keysProblem("bdk_same", "bdk_same") != nullptr && keysProblem("bdk_a", "bdk_b") == nullptr);
  CHECK(endpointProblem("https://REPLACE_ME/api/telemetry/readings", true, false, false) != nullptr);
  CHECK(endpointProblem("https://bins.example.org/api/other", true, false, false) != nullptr);
  CHECK(endpointProblem("https://bins.example.org/api/telemetry/readings", false, false, false) != nullptr);   // https needs a CA
  CHECK(endpointProblem("https://bins.example.org/api/telemetry/readings", true, false, false) == nullptr);
  CHECK(endpointProblem("http://192.168.1.5/api/telemetry/readings", false, false, false) != nullptr);        // plain http refused
  CHECK(endpointProblem("http://192.168.1.5/api/telemetry/readings", false, false, true) == nullptr);

  // ---- serial commands always name their bin
  { char l[] = "a tare"; Command c; CHECK(parseCommand(l, &c) == ParseResult::OK && c.selector == SEL_A && !std::strcmp(c.name, "tare") && !c.hasArg); }
  { char l[] = "B CAL 2.0"; Command c; CHECK(parseCommand(l, &c) == ParseResult::OK && c.selector == SEL_B && !std::strcmp(c.name, "cal") && c.hasArg && !std::strcmp(c.arg, "2.0")); }
  { char l[] = "b rated 10"; Command c; CHECK(parseCommand(l, &c) == ParseResult::OK && c.selector == SEL_B && !std::strcmp(c.arg, "10")); }
  { char l[] = "all show"; Command c; CHECK(parseCommand(l, &c) == ParseResult::OK && c.selector == SEL_ALL); }
  { char l[] = "save"; Command c; CHECK(parseCommand(l, &c) == ParseResult::OK && c.selector == SEL_ALL && !std::strcmp(c.name, "save")); }
  { char l[] = "help"; Command c; CHECK(parseCommand(l, &c) == ParseResult::OK && !std::strcmp(c.name, "help")); }
  { char l[] = "tare"; Command c; CHECK(parseCommand(l, &c) == ParseResult::NEEDS_BIN); }                        // no bin: refused
  { char l[] = "cal 2.0"; Command c; CHECK(parseCommand(l, &c) == ParseResult::NEEDS_BIN); }
  { char l[] = "reset"; Command c; CHECK(parseCommand(l, &c) == ParseResult::NEEDS_BIN); }
  { char l[] = "all tare"; Command c; CHECK(parseCommand(l, &c) == ParseResult::ONE_BIN_ONLY); }                // never calibrates both at once
  { char l[] = "all cal 2"; Command c; CHECK(parseCommand(l, &c) == ParseResult::ONE_BIN_ONLY); }
  { char l[] = "all reset"; Command c; CHECK(parseCommand(l, &c) == ParseResult::ONE_BIN_ONLY); }
  { char l[] = "a"; Command c; CHECK(parseCommand(l, &c) == ParseResult::UNKNOWN); }
  { char l[] = "a frobnicate"; Command c; CHECK(parseCommand(l, &c) == ParseResult::UNKNOWN); }
  { char l[] = "c tare"; Command c; CHECK(parseCommand(l, &c) == ParseResult::UNKNOWN); }
  { char l[] = "   "; Command c; CHECK(parseCommand(l, &c) == ParseResult::EMPTY); }

  // ---- reading identity: what makes a retry recognisable without a clock
  { // nothing changes while telemetry is off: no id is offered and the payload is the old one, byte for byte
    ReadingIdentity ids; char rid[24]; CHECK(!ids.peek(0, rid, sizeof rid));
    Calibration c = calibrated(); Reading r = good();
    char before[PAYLOAD_MAX], after[PAYLOAD_MAX];
    CHECK(buildPayload(before, sizeof before, "IND-001", r, c, nullptr));
    CHECK(buildPayload(after, sizeof after, "IND-001", r, c, nullptr, nullptr));
    STREQ(before, after);
    STREQ(before, "{\"bin_id\":\"IND-001\",\"weight_kg\":3.21,\"fill_level_percent\":88,\"distance_cm\":14.0,\"timestamp\":null}");
    CHECK(strstr(before, "reading_id") == nullptr); }
  { // the identity is "<nonce>-<n>", per bin, and only commit() uses a number
    ReadingIdentity ids; ids.begin(0x9f3a51c2u); char a[24], b[24], a2[24];
    CHECK(ids.peek(0, a, sizeof a)); STREQ(a, "9f3a51c2-1");
    CHECK(ids.peek(0, a2, sizeof a2)); STREQ(a2, "9f3a51c2-1");                 // peeking twice does not use the number
    ids.commit(0);
    CHECK(ids.peek(0, a, sizeof a)); STREQ(a, "9f3a51c2-2");
    CHECK(ids.peek(1, b, sizeof b)); STREQ(b, "9f3a51c2-1");                    // bin B counts on its own
    ids.commit(1); ids.commit(1); ids.commit(1);
    CHECK(ids.peek(1, b, sizeof b)); STREQ(b, "9f3a51c2-4");
    CHECK(ids.peek(0, a, sizeof a)); STREQ(a, "9f3a51c2-2");                    // and bin A did not move
    CHECK(!ids.peek(2, a, sizeof a) && !ids.peek(-1, a, sizeof a));             // only the two bins exist
    char tiny[8]; CHECK(!ids.peek(0, tiny, sizeof tiny)); }                      // a buffer that is too small is refused, never truncated
  { // a restart or an erased flash gets a new nonce, so an old identity can never come back
    ReadingIdentity boot1, boot2; boot1.begin(0x11111111u); boot2.begin(0x22222222u);
    for (int i = 0; i < 5; i++) boot1.commit(0);
    char a[24], b[24]; boot1.peek(0, a, sizeof a); boot2.peek(0, b, sizeof b);
    STREQ(a, "11111111-6"); STREQ(b, "22222222-1");
    boot1.begin(0x33333333u); boot1.peek(0, a, sizeof a); STREQ(a, "33333333-1"); }
  { // the identity rides INSIDE the payload, which the queue stores once: every retry re-sends exactly the same bytes
    ReadingIdentity ids; ids.begin(0xdeadbeefu); Calibration c = calibrated(); Reading r = good();
    char rid[24], payload[PAYLOAD_MAX];
    CHECK(ids.peek(0, rid, sizeof rid)); CHECK(buildPayload(payload, sizeof payload, "IND-001", r, c, nullptr, rid)); ids.commit(0);
    CHECK(strstr(payload, "\"reading_id\":\"deadbeef-1\"") != nullptr);
    STREQ(payload, "{\"bin_id\":\"IND-001\",\"weight_kg\":3.21,\"fill_level_percent\":88,\"distance_cm\":14.0,\"timestamp\":null,\"reading_id\":\"deadbeef-1\"}");
    PayloadQueue q; q.clear(); CHECK(q.push(payload, 1000));
    std::string first = q.slot[q.head];
    for (uint32_t t = 2000; t < 200000; t += 7000) {                         // many failed attempts and retries
      if (q.mayTrySend(t)) { q.failedAttempt(t); }
      CHECK(first == q.slot[q.head]);                                        // the stored text never changes
    }
    // the next reading of the same bin is a NEW identity; a reading that could not be built used none
    Reading none; clearReading(&none); char skipped[PAYLOAD_MAX];
    CHECK(ids.peek(0, rid, sizeof rid)); CHECK(!buildPayload(skipped, sizeof skipped, "IND-001", none, c, nullptr, rid));
    CHECK(ids.peek(0, rid, sizeof rid)); STREQ(rid, "deadbeef-2"); }
  { // the longest payload there can be still fits the queue slot with an identity (40 character bin id, 22 character time, big numbers)
    ReadingIdentity ids; ids.begin(0xffffffffu); for (int i = 0; i < 100; i++) ids.commit(0);
    ids.seq[0] = 4294967294u;                                               // last numbers of a 32 bit counter
    char rid[24]; CHECK(ids.peek(0, rid, sizeof rid)); STREQ(rid, "ffffffff-4294967295");
    Calibration c = calibrated(1000.0f); Reading r = good(); r.weightKg = 999.99f;
    std::string longBin(40, 'A'); char payload[PAYLOAD_MAX];
    CHECK(buildPayload(payload, sizeof payload, longBin.c_str(), r, c, "2026-12-20T10:15:30.123Z", rid));
    CHECK(strlen(payload) < PAYLOAD_MAX - 1); }

  if (failures == 0) std::printf("test_dual_core: all checks passed\n");
  else std::printf("test_dual_core: %d FAILED\n", failures);
  return failures == 0 ? 0 : 1;
}
