// telemetry.h - OPTIONAL Wi-Fi + HTTP sender, compiled only when ENABLE_TELEMETRY is 1 in config.h.
// STATUS: written against the Member 1 backend contract (POST /api/telemetry/readings, header X-Device-Key; docs/SMART_BIN_BACKEND.md).
// NOT compiled and NOT run on a real board. It is NOT connected to anything until you do these on purpose:
//   * put YOUR backend's URL and a device key issued for THIS bin in secrets.h (see secrets.example.h); no host is configured here;
//   * with TELEMETRY_DRY_RUN = 1 (default) it prints what it WOULD send and never calls the HTTP client;
//   * it refuses to send to a placeholder URL, with a placeholder key, with something that looks like a Supabase/JWT key,
//     over plain http:// or https:// without a certificate (unless a lab-only switch is set in secrets.h).
// Never put a Supabase service-role key (or any Supabase key) on the device.
#pragma once
#include <WiFi.h>
#include <HTTPClient.h>
#include <WiFiClientSecure.h>
#include <time.h>
#include <string.h>
#include "secrets.h"      // copy secrets.example.h to secrets.h first (git-ignored)

namespace telemetry {

constexpr size_t   PAYLOAD_MAX   = 200;
constexpr int      QUEUE_LEN     = 10;      // unsent readings kept in RAM (about 5 minutes at 30 s); the oldest is dropped first
constexpr uint32_t WIFI_RETRY_MIN_MS = 5000;
constexpr uint32_t WIFI_RETRY_MAX_MS = 60000;
constexpr uint16_t HTTP_TIMEOUT_MS = 5000;

static char     queue_[QUEUE_LEN][PAYLOAD_MAX];
static int      head_ = 0, count_ = 0;
static uint32_t lastWifiAttemptMs_ = 0, wifiBackoffMs_ = WIFI_RETRY_MIN_MS;
static bool     wifiEverTried_ = false, ntpStarted_ = false;

static bool contains(const char* s, const char* needle) { return s && strstr(s, needle) != nullptr; }

// Reasons NOT to send, as text; nullptr when sending is allowed.
static const char* refusalReason() {
  const char* url = TELEMETRY_URL;
  const char* key = TELEMETRY_DEVICE_KEY;
  if (!url || !url[0] || contains(url, "REPLACE_ME")) return "TELEMETRY_URL is still the placeholder: put your backend's address in secrets.h";
  if (!key || !key[0] || contains(key, "REPLACE_ME")) return "no device key configured";
  if (!contains(url, "/api/telemetry/readings")) return "TELEMETRY_URL must end with /api/telemetry/readings (the only endpoint a device key works on)";
  if (strncmp(key, "bdk_", 4) != 0) return "the device key must be the one issued by the backend (it starts with bdk_)";
  if (strncmp(key, "eyJ", 3) == 0) return "the device key looks like a JWT / Supabase key: never put those on a device";
  bool https = strncmp(url, "https://", 8) == 0;
  bool http = strncmp(url, "http://", 7) == 0;
  if (!https && !http) return "TELEMETRY_URL must start with https:// (or http:// with the lab switch)";
#if !defined(TELEMETRY_ROOT_CA) && !defined(TELEMETRY_ALLOW_INSECURE_TLS)
  if (https) return "https needs TELEMETRY_ROOT_CA (or the lab-only TELEMETRY_ALLOW_INSECURE_TLS)";
#endif
#if !defined(TELEMETRY_ALLOW_PLAIN_HTTP)
  if (http) return "plain http:// is refused (the device key would travel unencrypted); lab only: TELEMETRY_ALLOW_PLAIN_HTTP";
#endif
  return nullptr;
}

static void enqueue(const char* payload) {
  size_t n = strlen(payload);
  if (n == 0 || n >= PAYLOAD_MAX) return;
  if (count_ == QUEUE_LEN) { head_ = (head_ + 1) % QUEUE_LEN; count_--; }   // drop the oldest
  int tail = (head_ + count_) % QUEUE_LEN;
  memcpy(queue_[tail], payload, n + 1);
  count_++;
}

static void popHead() { if (count_ > 0) { head_ = (head_ + 1) % QUEUE_LEN; count_--; } }

// Returns the HTTP status, or a negative number when nothing could be sent.
static int postOne(const char* body) {
  const char* url = TELEMETRY_URL;
  bool https = strncmp(url, "https://", 8) == 0;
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
  http.addHeader(TELEMETRY_AUTH_HEADER, TELEMETRY_DEVICE_KEY);
  int code = http.POST((uint8_t*)body, strlen(body));
  http.end();
  return code;
}

static void begin() {
  WiFi.mode(WIFI_STA);
  Serial.println("Telemetry: ENABLED in config.h.");
  const char* why = refusalReason();
  if (TELEMETRY_DRY_RUN) Serial.println("Telemetry: DRY RUN - payloads are printed, no HTTP request is ever made.");
  else if (why) Serial.printf("Telemetry: will NOT send: %s\n", why);
}

// Call every loop(). `newPayload` is a complete JSON string, or nullptr. Never blocks longer than one HTTP attempt
// (connect and read timeouts are 5 s each); Wi-Fi connection is started without waiting.
static void tick(const char* newPayload) {
  if (newPayload) enqueue(newPayload);
  uint32_t now = millis();

  if (WiFi.status() != WL_CONNECTED) {
    if (!wifiEverTried_ || now - lastWifiAttemptMs_ >= wifiBackoffMs_) {
      WiFi.begin(WIFI_SSID, WIFI_PASSWORD);        // non-blocking
      wifiEverTried_ = true;
      lastWifiAttemptMs_ = now;
      wifiBackoffMs_ = wifiBackoffMs_ * 2 > WIFI_RETRY_MAX_MS ? WIFI_RETRY_MAX_MS : wifiBackoffMs_ * 2;
      Serial.println("Telemetry: Wi-Fi not connected, retrying with backoff.");
    }
  } else {
    wifiBackoffMs_ = WIFI_RETRY_MIN_MS;
    if (!ntpStarted_) { configTime(0, 0, NTP_SERVER); ntpStarted_ = true; }    // timestamps become valid once NTP answers
  }

  if (count_ == 0) return;

  if (TELEMETRY_DRY_RUN) {
    Serial.printf("Telemetry DRY RUN: would POST %s\n", queue_[head_]);
    popHead();
    return;
  }
  const char* why = refusalReason();
  if (why) {
    static uint32_t lastWarn = 0;
    if (now - lastWarn > 60000 || lastWarn == 0) { Serial.printf("Telemetry: not sending (%s)\n", why); lastWarn = now; }
    return;
  }
  if (WiFi.status() != WL_CONNECTED) return;      // keep the queue; retry after reconnecting

  int code = postOne(queue_[head_]);
  if (code >= 200 && code < 300) {
    popHead();
  } else if (code >= 400 && code < 500 && code != 408 && code != 429) {
    // 401 = key missing/wrong/REVOKED, 403 = key belongs to another bin or the bin is deactivated, 413 = too large, 422 = the reading is invalid.
    if (code == 401) Serial.println("Telemetry: HTTP 401 - the device key is invalid or was revoked. Ask an official to issue a new key for this bin; reading dropped.");
    else if (code == 403) Serial.println("Telemetry: HTTP 403 - this key belongs to another bin, or the bin is deactivated. Check BIN_ID in config.h; reading dropped.");
    else Serial.printf("Telemetry: server rejected the reading (HTTP %d); dropped. Check the contract and the device key.\n", code);
    popHead();                                    // retrying the same bad request can never succeed
  } else {
    Serial.printf("Telemetry: send failed (%d); kept for retry (%d queued).\n", code, count_);
  }
}

}  // namespace telemetry
