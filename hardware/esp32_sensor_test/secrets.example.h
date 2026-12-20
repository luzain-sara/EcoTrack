// secrets.example.h - copy this file to `secrets.h` (same folder) ONLY when you enable telemetry.
// secrets.h is git-ignored. Never commit real values. Never put a Supabase service-role key (or any Supabase key) here:
// a device key must be a limited, per-device secret issued by the ingestion API (Member 1's backend).
#pragma once

#define WIFI_SSID     "YOUR_WIFI_NAME"
#define WIFI_PASSWORD "YOUR_WIFI_PASSWORD"

// NOT APPROVED YET: the ingestion endpoint is Vaishnavi's decision. Leave REPLACE_ME until she confirms it.
#define TELEMETRY_URL "REPLACE_ME"

// PROPOSED, unconfirmed: header name and per-device key. Replace the key with the one the backend issues for IND-001.
#define TELEMETRY_AUTH_HEADER "X-Device-Key"
#define TELEMETRY_DEVICE_KEY  "REPLACE_ME"

#define NTP_SERVER "pool.ntp.org"

// HTTPS (recommended): paste the server's ROOT CA certificate (PEM) here.
// #define TELEMETRY_ROOT_CA "-----BEGIN CERTIFICATE-----\n...\n-----END CERTIFICATE-----\n"
// Lab-only escape hatches. They are off unless you uncomment them deliberately:
// #define TELEMETRY_ALLOW_INSECURE_TLS   // https without checking the certificate
// #define TELEMETRY_ALLOW_PLAIN_HTTP     // http:// (the device key travels unencrypted)
