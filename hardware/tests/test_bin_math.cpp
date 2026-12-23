// Host-side unit test for esp32_sensor_test/bin_math.h (no ESP32, no Arduino needed).
// Build and run on a PC with any C++11 compiler:
//   g++ -std=c++11 -Wall -Wextra -o test_bin_math tests/test_bin_math.cpp && ./test_bin_math
// STATUS: written 2026-12-20 on a machine without a C++ compiler, so it has NOT been compiled or run yet.
// The expected numbers were calculated independently in Python.
#include <cstdio>
#include <cstdlib>
#include <cmath>
#include <string>
#include "../esp32_sensor_test/bin_math.h"

static int failures = 0;
#define CHECK(cond) do { if (!(cond)) { std::printf("FAIL line %d: %s\n", __LINE__, #cond); failures++; } } while (0)
#define NEAR(a, b, tol) do { double _a = (a), _b = (b); if (!(std::fabs(_a - _b) <= (tol))) { std::printf("FAIL line %d: %s = %g, expected %g\n", __LINE__, #a, _a, _b); failures++; } } while (0)

int main() {
  using namespace binmath;

  // speed of sound and echo conversion (round trip)
  NEAR(speedOfSoundMs(25.0f), 346.45, 0.01);
  NEAR(echoUsToCm(1000, 25.0f), 17.3225, 0.001);
  NEAR(echoUsToCm(1000, 0.0f), 16.565, 0.001);
  NEAR(echoUsToCm(3500, 25.0f), 60.6288, 0.001);
  CHECK(std::isnan(echoUsToCm(0, 25.0f)));                 // timeout

  // validity window of the HC-SR04
  CHECK(distanceValid(2.0f, 2.0f, 400.0f) && distanceValid(400.0f, 2.0f, 400.0f));
  CHECK(!distanceValid(1.9f, 2.0f, 400.0f) && !distanceValid(400.1f, 2.0f, 400.0f) && !distanceValid(NAN, 2.0f, 400.0f));

  // median of the usable values only
  { float v[5] = {14.0f, 14.2f, NAN, 300.0f, 13.8f}; float m;
    CHECK(medianOfValid(v, 5, 2.0f, 400.0f, &m) == 4); NEAR(m, 14.1, 0.001); }          // 13.8 14.0 14.2 300 -> (14.0+14.2)/2
  { float v[5] = {14.0f, 90.0f, 14.2f, 1.0f, 13.8f}; float m;
    CHECK(medianOfValid(v, 5, 2.0f, 400.0f, &m) == 4); NEAR(m, 14.1, 0.001); }          // 1.0 is inside the blind zone: ignored; 13.8 14 14.2 90
  { float v[3] = {NAN, NAN, NAN}; float m = 1.0f;
    CHECK(medianOfValid(v, 3, 2.0f, 400.0f, &m) == 0 && std::isnan(m)); }
  { float v[3] = {20.0f, 10.0f, 30.0f}; float m;
    CHECK(medianOfValid(v, 3, 2.0f, 400.0f, &m) == 3); NEAR(m, 20.0, 1e-6); }

  // fill percentage: 0 % at empty, 100 % at full, clamped
  NEAR(fillPercent(14.0f, 60.0f, 8.0f), 88.4615, 0.001);
  NEAR(fillPercent(60.0f, 60.0f, 8.0f), 0.0, 1e-6);
  NEAR(fillPercent(8.0f, 60.0f, 8.0f), 100.0, 1e-6);
  NEAR(fillPercent(5.0f, 60.0f, 8.0f), 100.0, 1e-6);       // closer than "full": clamped
  NEAR(fillPercent(70.0f, 60.0f, 8.0f), 0.0, 1e-6);        // farther than "empty": clamped
  CHECK(std::isnan(fillPercent(NAN, 60.0f, 8.0f)));
  CHECK(std::isnan(fillPercent(30.0f, 8.0f, 60.0f)));      // empty must be larger than full
  CHECK(beyondEmpty(70.0f, 60.0f, 8.0f) && !beyondEmpty(66.0f, 60.0f, 8.0f) && !beyondEmpty(NAN, 60.0f, 8.0f));

  // level names (proposed thresholds 75 / 90)
  CHECK(std::string(levelName(68.0f, 75.0f, 90.0f)) == "NORMAL");
  CHECK(std::string(levelName(76.0f, 75.0f, 90.0f)) == "WARNING");
  CHECK(std::string(levelName(91.0f, 75.0f, 90.0f)) == "CRITICAL");
  CHECK(std::string(levelName(90.0f, 75.0f, 90.0f)) == "CRITICAL");
  CHECK(std::string(levelName(NAN, 75.0f, 90.0f)) == "UNKNOWN");

  // load cell
  CHECK(rawSaturated(8388607L) && rawSaturated(-8388608L) && !rawSaturated(8388606L) && !rawSaturated(0));
  { long offset = 100000; float scale = countsPerKgFromKnownWeight(offset + 20000.0, offset, 20.0f); NEAR(scale, 1000.0, 1e-3);
    NEAR(weightKg(offset + 12500.0, offset, scale, 0.05f), 12.5, 1e-3);
    NEAR(weightKg(offset + 20.0, offset, scale, 0.05f), 0.0, 1e-9);                     // inside the dead band
    NEAR(weightKg(offset - 3000.0, offset, scale, 0.05f), -3.0, 1e-3); }                 // a negative weight is reported, not hidden
  { float inverted = countsPerKgFromKnownWeight(100000 - 20000.0, 100000, 20.0f); NEAR(inverted, -1000.0, 1e-3);   // A+/A- swapped
    NEAR(weightKg(100000 - 12500.0, 100000, inverted, 0.05f), 12.5, 1e-3); }             // still correct
  CHECK(std::isnan(countsPerKgFromKnownWeight(1.0, 0, 0.0f)) && std::isnan(countsPerKgFromKnownWeight(1.0, 0, -1.0f)));
  CHECK(std::isnan(weightKg(1000.0, 0, 0.0f, 0.05f)));                                    // not calibrated: no invented number

  // load as a fraction of the rating (5 kg and 10 kg candidates): platform + bin count against it
  NEAR(loadFractionOfRated(3.0f, 1.5f, 5.0f), 0.9, 1e-6);      // 4.5 of 5 kg: near overload
  NEAR(loadFractionOfRated(3.6f, 1.5f, 5.0f), 1.02, 1e-6);     // 5.1 of 5 kg: overload
  NEAR(loadFractionOfRated(3.0f, 1.5f, 10.0f), 0.45, 1e-6);    // the same load on a 10 kg cell
  CHECK(std::isnan(loadFractionOfRated(NAN, 1.5f, 5.0f)) && std::isnan(loadFractionOfRated(1.0f, 0.5f, 0.0f)));
  // a dead band that scales with the rating: 0.2 % of 5 kg = 10 g, of 10 kg = 20 g
  { float scale = 1000.0f; long off = 100000;
    NEAR(weightKg(off + 5.0, off, scale, 0.002f * 5.0f), 0.0, 1e-9);        // 5 g: hidden on a 5 kg cell
    NEAR(weightKg(off + 15.0, off, scale, 0.002f * 5.0f), 0.015, 1e-4);     // 15 g: shown
    NEAR(weightKg(off + 15.0, off, scale, 0.002f * 10.0f), 0.0, 1e-9); }    // 15 g: hidden on a 10 kg cell

  if (failures == 0) std::printf("all bin_math tests passed\n");
  return failures == 0 ? 0 : 1;
}
