// bin_math.h - the arithmetic of the smart bin, with NO Arduino calls, so it can be unit-tested on a PC
// (hardware/tests/test_bin_math.cpp). Everything that needs a pin or a clock lives in the .ino.
// STATUS: PROPOSED. Written without a compiler available; see docs/HARDWARE_SETUP.md for what has been checked.
#pragma once
#include <math.h>
#include <stdint.h>

namespace binmath {

constexpr int  MAX_SAMPLES = 15;
constexpr long HX711_MAX   = 8388607L;    // 24-bit two's complement limits: a reading AT a limit means "input out of range"
constexpr long HX711_MIN   = -8388608L;

// Speed of sound in air, m/s (linear approximation, good to 0.1 % between -10 and 40 degrees C).
inline float speedOfSoundMs(float tempC) { return 331.3f + 0.606f * tempC; }

// HC-SR04: the echo pulse is the ROUND TRIP, so distance = time * speed / 2. echoUs == 0 means "timed out".
inline float echoUsToCm(uint32_t echoUs, float tempC) {
  if (echoUs == 0) return NAN;
  return (float)echoUs * 1.0e-6f * speedOfSoundMs(tempC) * 100.0f * 0.5f;
}

inline bool distanceValid(float cm, float minCm, float maxCm) {
  return !isnan(cm) && cm >= minCm && cm <= maxCm;
}

// Median of the usable values in v[0..n-1]. Returns how many were usable (median = NAN when none).
inline int medianOfValid(const float* v, int n, float minCm, float maxCm, float* median) {
  float tmp[MAX_SAMPLES];
  int k = 0;
  if (n > MAX_SAMPLES) n = MAX_SAMPLES;
  for (int i = 0; i < n; i++) {
    if (distanceValid(v[i], minCm, maxCm)) tmp[k++] = v[i];
  }
  if (k == 0) { *median = NAN; return 0; }
  for (int i = 1; i < k; i++) {                  // insertion sort: k is tiny
    float x = tmp[i];
    int j = i - 1;
    while (j >= 0 && tmp[j] > x) { tmp[j + 1] = tmp[j]; j--; }
    tmp[j + 1] = x;
  }
  *median = (k % 2 == 1) ? tmp[k / 2] : 0.5f * (tmp[k / 2 - 1] + tmp[k / 2]);
  return k;
}

// 0 % at the "empty" distance, 100 % at the "full" distance, clamped. NAN when the input or the calibration is unusable.
inline float fillPercent(float distCm, float emptyCm, float fullCm) {
  if (isnan(distCm) || !(emptyCm > fullCm)) return NAN;
  float p = (emptyCm - distCm) / (emptyCm - fullCm) * 100.0f;
  if (p < 0.0f) p = 0.0f;
  if (p > 100.0f) p = 100.0f;
  return p;
}

// True when the surface is farther away than an empty bin can be (tilted sensor, open lid, sensor pointing out of the bin).
inline bool beyondEmpty(float distCm, float emptyCm, float tolCm) {
  return !isnan(distCm) && distCm > emptyCm + tolCm;
}

inline const char* levelName(float fillPct, float warnPct, float critPct) {
  if (isnan(fillPct)) return "UNKNOWN";
  if (fillPct >= critPct) return "CRITICAL";
  if (fillPct >= warnPct) return "WARNING";
  return "NORMAL";
}

// Total load as a fraction of the load cell's rating: (waste + platform + bin) / rated. The platform and the bin count
// against the rating even though `tare` removes them from the displayed weight. NAN when the rating is not positive.
inline float loadFractionOfRated(float weightKg, float platformAndBinKg, float ratedKg) {
  if (isnan(weightKg) || !(ratedKg > 0.0f)) return NAN;
  return (weightKg + platformAndBinKg) / ratedKg;
}

inline bool rawSaturated(long raw) { return raw >= HX711_MAX || raw <= HX711_MIN; }

// weight = (raw - offset) / countsPerKg. NAN until the scale factor is known. Tiny values print as exactly 0.
inline float weightKg(double rawMean, long offset, float countsPerKg, float deadbandKg) {
  if (isnan(countsPerKg) || countsPerKg == 0.0f) return NAN;
  double w = (rawMean - (double)offset) / (double)countsPerKg;
  if (fabs(w) < (double)deadbandKg) w = 0.0;
  return (float)w;
}

// Calibration: with a KNOWN weight on the platform, scale = (raw - offset) / knownKg. NAN when knownKg is not positive.
inline float countsPerKgFromKnownWeight(double rawWithWeight, long offset, float knownKg) {
  if (!(knownKg > 0.0f)) return NAN;
  return (float)((rawWithWeight - (double)offset) / (double)knownKg);
}

}  // namespace binmath
