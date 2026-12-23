// secrets.example.h - copy this file to `secrets.h` (same folder) ONLY when you enable telemetry.
// secrets.h is git-ignored. Never commit real values. Never put a Supabase service-role key (or any Supabase key) here:
// a device key must be a limited, per-device secret issued by the ingestion API (Member 1's backend).
#pragma once

#define WIFI_SSID     "YOUR_WIFI_NAME"
#define WIFI_PASSWORD "YOUR_WIFI_PASSWORD"

// The backend's telemetry endpoint. Replace REPLACE_ME with YOUR server's address; the path is fixed. https:// needs TELEMETRY_ROOT_CA below.
// Example (after you replace the host):  "https://bins.example.org/api/telemetry/readings"
#define TELEMETRY_URL "https://REPLACE_ME/api/telemetry/readings"

// The per-device key: an official issues it ONCE with  POST /api/smart-bins/IND-001/devices  (admin login). It starts with bdk_,
// belongs to that one bin, is stored on the server only as a hash, and can be revoked at any time. It is NOT a Supabase key.
#define TELEMETRY_AUTH_HEADER "X-Device-Key"
#define TELEMETRY_DEVICE_KEY  "REPLACE_ME"

#define NTP_SERVER "pool.ntp.org"

// HTTPS (recommended): paste the server's ROOT CA certificate (PEM) here.
// #define TELEMETRY_ROOT_CA "-----BEGIN CERTIFICATE-----\n...\n-----END CERTIFICATE-----\n"
// Lab-only escape hatches. They are off unless you uncomment them deliberately:
// #define TELEMETRY_ALLOW_INSECURE_TLS   // https without checking the certificate
// #define TELEMETRY_ALLOW_PLAIN_HTTP     // http:// (the device key travels unencrypted)
