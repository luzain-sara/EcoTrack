// telemetry.h (DUAL BIN) - OPTIONAL Wi-Fi + HTTP sender, compiled only when ENABLE_TELEMETRY is 1 in config.h.
// STATUS: written against the Member 1 backend contract (POST /api/telemetry/readings, header X-Device-Key; docs/SMART_BIN_BACKEND.md).
// Compiled with ENABLE_TELEMETRY 1 and TELEMETRY_DRY_RUN 1 (placeholder secrets), but NOT run on a real board. It is NOT connected to anything until you do these on purpose:
//   * put YOUR backend's URL and TWO device keys (one issued for bin A, one for bin B) in secrets.h (see secrets.example.h);
//   * with TELEMETRY_DRY_RUN = 1 (default) it prints what it WOULD send and never calls the HTTP client;
//   * it refuses to send to a placeholder URL, with a placeholder or shared key, with something that looks like a Supabase/JWT key,
//     over plain http:// or https:// without a certificate (unless a lab-only switch is set in secrets.h).
// Never put a Supabase service-role key (or any Supabase key) on the device.
//
// One Wi-Fi link, TWO independent queues. Each bin has its own queue, key, retry delay and error messages, so a revoked key or a refused reading
// of one bin never delays, drops or blocks the other bin's readings. One HTTP request is made per call to tick(), alternating between the bins.
#pragma once
#include <WiFi.h>
#include <HTTPClient.h>
#include <WiFiClientSecure.h>
#include <time.h>
#include <string.h>
#include "secrets.h"      // copy secrets.example.h to secrets.h first (git-ignored)
#include "dual_core.h"

namespace telemetry {

static dualbin::PayloadQueue queue_[NUM_BINS];
static uint32_t lastWifiAttemptMs_ = 0, wifiBackoffMs_ = WIFI_RETRY_MIN_MS;
static bool     wifiEverTried_ = false, ntpStarted_ = false;
static int      nextBin_ = 0;

static const char* keyFor(int bin) { return bin == 0 ? TELEMETRY_DEVICE_KEY_A : TELEMETRY_DEVICE_KEY_B; }
static const char* nameFor(int bin) { return bin == 0 ? "A" : "B"; }
static const char* idFor(int bin) { return bin == 0 ? BIN_ID_A : BIN_ID_B; }

// Reasons NOT to send for this bin, as text; nullptr when sending is allowed.
static const char* refusalReason(int bin) {
#if defined(TELEMETRY_ROOT_CA)
  const bool ca = true;
#else
  const bool ca = false;
#endif
#if defined(TELEMETRY_ALLOW_INSECURE_TLS)
  const bool insecure = true;
#else
  const bool insecure = false;
#endif
#if defined(TELEMETRY_ALLOW_PLAIN_HTTP)
  const bool plain = true;
#else
  const bool plain = false;
#endif
  const char* why = dualbin::endpointProblem(TELEMETRY_URL, ca, insecure, plain);
  if (why) return why;
  why = dualbin::keyProblem(keyFor(bin));
  if (why) return why;
  return dualbin::keysProblem(TELEMETRY_DEVICE_KEY_A, TELEMETRY_DEVICE_KEY_B);
}

// Returns the HTTP status, or a negative number when nothing could be sent.
static int postOne(const char* key, const char* body) {
  const char* url = TELEMETRY_URL;
  const bool https = strncmp(url, "https://", 8) == 0;
  WiFiClientSecure secure;
  WiFiClient plain;
  HTTPClient http;                                  // declared last: destroyed first
  bool began = false;
  if (https) {
#if defined(TELEMETRY_ROOT_CA)
    secure.setCACert(TELEMETRY_ROOT_CA);
#elif defined(TELEMETRY_ALLOW_INSECURE_TLS)
    secure.setInsecure();
#endif
    began = http.begin(secure, url);
  } else {
    began = http.begin(plain, url);
  }
  if (!began) return -1;
  http.setConnectTimeout(HTTP_TIMEOUT_MS);
  http.setTimeout(HTTP_TIMEOUT_MS);
  http.addHeader("Content-Type", "application/json");
  http.addHeader(TELEMETRY_AUTH_HEADER, key);
  const int code = http.POST((uint8_t*)body, strlen(body));
  http.end();
  return code;
}

static void begin() {
  for (int i = 0; i < NUM_BINS; i++) queue_[i].clear();
  WiFi.mode(WIFI_STA);
  Serial.println("Telemetry: ENABLED in config.h (two bins, two queues, two keys).");
  if (TELEMETRY_DRY_RUN) Serial.println("Telemetry: DRY RUN - payloads are printed, no HTTP request is ever made.");
  else for (int i = 0; i < NUM_BINS; i++) { const char* why = refusalReason(i); if (why) Serial.printf("Telemetry: bin %s will NOT send: %s\n", nameFor(i), why); }
}

// Queue one finished payload for bin `bin`. A full queue drops that bin's oldest reading only.
static void submit(int bin, const char* payload) {
  if (!payload || bin < 0 || bin >= NUM_BINS) return;
  queue_[bin].push(payload, millis());
}

__attribute__((unused)) static uint8_t pending(int bin) { return (uint8_t)queue_[bin].count; }

static void reportOutcome(int bin, dualbin::SendOutcome outcome, int code) {
  switch (outcome) {
    case dualbin::SendOutcome::DROP_KEY_REJECTED:
      Serial.printf("Telemetry bin %s: HTTP 401 - the device key is invalid or was revoked. Ask an official to issue a new key for %s; reading dropped. The other bin is not affected.\n", nameFor(bin), idFor(bin));
      break;
    case dualbin::SendOutcome::DROP_WRONG_BIN:
      Serial.printf("Telemetry bin %s: HTTP 403 - this key belongs to another bin, or %s is deactivated. Check BIN_ID_%s and TELEMETRY_DEVICE_KEY_%s (are the two keys swapped?); reading dropped.\n", nameFor(bin), idFor(bin), nameFor(bin), nameFor(bin));
      break;
    case dualbin::SendOutcome::DROP_REJECTED:
      Serial.printf("Telemetry bin %s: server rejected the reading (HTTP %d); dropped. Check the contract and the calibration.\n", nameFor(bin), code);
      break;
    default: break;
  }
}

// Call every loop(). Wi-Fi is (re)connected without waiting. At most ONE HTTP request per call, and never longer than one HTTP attempt
// (connect and read timeouts are HTTP_TIMEOUT_MS each).
static void tick() {
  const uint32_t now = millis();
  for (int i = 0; i < NUM_BINS; i++) queue_[i].expire(now, QUEUE_MAX_AGE_MS);

  if (WiFi.status() != WL_CONNECTED) {
    if (!wifiEverTried_ || now - lastWifiAttemptMs_ >= wifiBackoffMs_) {
      WiFi.begin(WIFI_SSID, WIFI_PASSWORD);        // non-blocking
      wifiEverTried_ = true;
      lastWifiAttemptMs_ = now;
      wifiBackoffMs_ = wifiBackoffMs_ * 2 > WIFI_RETRY_MAX_MS ? WIFI_RETRY_MAX_MS : wifiBackoffMs_ * 2;
      Serial.println("Telemetry: Wi-Fi not connected, retrying with backoff. Readings are kept per bin.");
    }
  } else {
    wifiBackoffMs_ = WIFI_RETRY_MIN_MS;
    if (!ntpStarted_) { configTime(0, 0, NTP_SERVER); ntpStarted_ = true; }    // timestamps become valid once NTP answers
  }

  // Pick the next bin (round robin) that has something to send and is allowed to try now.
  int bin = -1;
  for (int k = 0; k < NUM_BINS; k++) {
    const int candidate = (nextBin_ + k) % NUM_BINS;
    if (queue_[candidate].mayTrySend(now)) { bin = candidate; break; }
  }
  if (bin < 0) return;
  nextBin_ = (bin + 1) % NUM_BINS;
  dualbin::PayloadQueue& q = queue_[bin];

  if (TELEMETRY_DRY_RUN) {
    Serial.printf("Telemetry DRY RUN bin %s: would POST %s\n", nameFor(bin), q.front());
    q.pop();
    return;
  }
  const char* why = refusalReason(bin);
  if (why) {
    static uint32_t lastWarn[NUM_BINS] = {0, 0};
    if (lastWarn[bin] == 0 || now - lastWarn[bin] > 60000) { Serial.printf("Telemetry bin %s: not sending (%s)\n", nameFor(bin), why); lastWarn[bin] = now; }
    q.nextSendMs = now + 5000;                     // look again later; do not spin
    return;
  }
  if (WiFi.status() != WL_CONNECTED) return;      // keep the queue; retry after reconnecting

  const int code = postOne(keyFor(bin), q.front());
  const dualbin::SendOutcome outcome = dualbin::classifyHttp(code);
  if (outcome == dualbin::SendOutcome::SENT) { q.pop(); return; }
  if (outcome != dualbin::SendOutcome::RETRY) { reportOutcome(bin, outcome, code); q.pop(); return; }   // retrying the same bad request can never succeed
  const bool dropped = q.failedAttempt(now);
  Serial.printf("Telemetry bin %s: send failed (%d); %s (%d queued).\n", nameFor(bin), code, dropped ? "reading dropped after too many attempts" : "kept for retry", q.count);
}

}  // namespace telemetry
