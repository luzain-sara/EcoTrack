// Prints the payloads the REAL dual-bin firmware code (esp32_dual_bin/dual_core.h, buildPayload) produces for a set of situations, one JSON per
// line as "<scenario>\t<bin id>\t<payload>". backend/tests/test_smartbins_firmware_emitted.py compiles this and posts every line to the real backend,
// so the contract is checked against the firmware's own output rather than a re-implementation of it.
//   g++ -std=c++11 -o emit_payloads hardware/tests/emit_payloads.cpp && ./emit_payloads
#include <cstdio>
#include <cmath>
#include "../esp32_dual_bin/dual_core.h"

using namespace dualbin;

static Calibration calibrated(float rated) {
  Calibration c; resetCalibration(&c, 30);
  c.tared = true; c.countsPerKg = 1000.0f; c.emptySet = true; c.fullSet = true; c.ratedSet = true; c.ratedKg = rated;
  return c;
}
static Reading reading(float dist, float fill, float weight) {
  Reading r; clearReading(&r);
  r.distanceCm = dist; r.validPings = 5; r.fillPct = fill; r.rawOk = !std::isnan(weight); r.weightKg = weight;
  return r;
}
static void emit(const char* scenario, const char* bin, const Reading& r, const Calibration& c, const char* iso, const char* readingId = nullptr) {
  char out[PAYLOAD_MAX];
  if (buildPayload(out, sizeof out, bin, r, c, iso, readingId)) std::printf("%s\t%s\t%s\n", scenario, bin, out);
  else std::printf("%s\t%s\t-\n", scenario, bin);          // nothing is sent
}

int main() {
  const Calibration five = calibrated(5.0f), ten = calibrated(10.0f);
  emit("both_signals_bin_a", "IND-001", reading(14.0f, 88.4615f, 3.21f), five, nullptr);
  emit("both_signals_bin_b_ten_kg", "IND-002", reading(30.0f, 42.0f, 6.5f), ten, nullptr);
  emit("with_device_time", "IND-001", reading(20.0f, 60.0f, 1.0f), five, "2026-12-20T10:15:30Z");
  { Reading r = reading(14.0f, 88.0f, 3.2f); r.distanceCm = NAN; r.fillPct = NAN; r.flags |= F_DIST_TIMEOUT; emit("ultrasonic_failed_weight_only", "IND-001", r, five, nullptr); }
  { Reading r = reading(14.0f, 88.0f, NAN); r.flags |= F_HX_TIMEOUT; emit("load_cell_failed_fill_only", "IND-002", r, five, nullptr); }
  { Reading r = reading(NAN, NAN, NAN); emit("both_failed_nothing_sent", "IND-001", r, five, nullptr); }
  { uint16_t f = 0; float w = settleWeight(-0.04f, 5.0f, &f); Reading r = reading(50.0f, 10.0f, w); r.flags = f; emit("tiny_negative_noise_is_zero", "IND-001", r, five, nullptr); }
  { uint16_t f = 0; float w = settleWeight(-0.5f, 5.0f, &f); Reading r = reading(50.0f, 10.0f, w); r.flags = f; emit("clearly_negative_weight_not_sent_fill_is", "IND-001", r, five, nullptr); }
  { Reading r = reading(2.0f, 100.0f, 0.0f); emit("full_bin_empty_weight_edge_values", "IND-001", r, five, nullptr); }
  { Reading r = reading(400.0f, 0.0f, 4.99f); emit("max_distance_near_rating", "IND-002", r, ten, nullptr); }
  // ---- reading identity (telemetry enabled): the same bytes are what every retry of that reading sends
  { ReadingIdentity boot; boot.begin(0x9f3a51c2u); char id[24];
    boot.peek(0, id, sizeof id); emit("id_bin_a_first", "IND-001", reading(14.0f, 88.4615f, 3.21f), five, nullptr, id); boot.commit(0);
    boot.peek(0, id, sizeof id); emit("id_bin_a_second", "IND-001", reading(15.0f, 86.0f, 3.1f), five, nullptr, id); boot.commit(0);
    boot.peek(1, id, sizeof id); emit("id_bin_b_first", "IND-002", reading(30.0f, 42.0f, 6.5f), ten, nullptr, id); boot.commit(1);
    boot.peek(0, id, sizeof id); emit("id_and_device_time", "IND-001", reading(20.0f, 60.0f, 1.0f), five, "2026-12-20T10:15:35Z", id);
    ReadingIdentity reboot; reboot.begin(0x51c0ffeeu);                      // the board restarted: a new nonce, the numbers start again at 1
    reboot.peek(0, id, sizeof id); emit("id_bin_a_after_restart", "IND-001", reading(14.0f, 88.4615f, 3.21f), five, nullptr, id); }
  return 0;
}
