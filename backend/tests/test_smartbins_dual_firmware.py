"""The DUAL-BIN ESP32 sketch (hardware/esp32_dual_bin) and the backend must agree.

These tests are pure Python: they do not compile anything (the compile and the C++ host test are separate steps, see docs/HARDWARE_SETUP.md section 12). They do two
things, and nothing more:
  * READ the firmware sources and pin down the rules that matter (pins, ids, keys, namespaces, the per-signal usability rules, the payload format,
    the ping guard, what is retried) so a later edit cannot change them silently;
  * run a faithful Python MIRROR of the sketch's decision functions (dual_core.h) and feed what it would print into the REAL backend, to prove that
    the payloads of both bins, weight-only and fill-only included, are accepted, stored per bin and kept apart.
The mirror is checked against the C++ text by `test_the_mirror_matches_the_cpp_rules`, but a mirror is not the firmware: compilation and the host
test hardware/tests/test_dual_core.cpp are still PENDING (docs/HARDWARE_SETUP.md)."""
import hashlib
import json
import math
import re
from pathlib import Path

import pytest

from app.smartbins import clock, devices
from app.smartbins.domain import normalise_bin_id
from app.smartbins.validation import FIELDS, validate
from tests.bins_fakes import ADMIN, api, bdb, bin_row, issue_key, register_bin, send, tick  # noqa: F401

HARDWARE = Path(__file__).resolve().parents[2] / "hardware"
DUAL = HARDWARE / "esp32_dual_bin"
SINGLE = HARDWARE / "esp32_sensor_test"
INO = (DUAL / "esp32_dual_bin.ino").read_text(encoding="utf-8")
CONFIG = (DUAL / "config.h").read_text(encoding="utf-8")
CORE = (DUAL / "dual_core.h").read_text(encoding="utf-8")
TELEMETRY = (DUAL / "telemetry.h").read_text(encoding="utf-8")
SECRETS_EXAMPLE = (DUAL / "secrets.example.h").read_text(encoding="utf-8")
HOST_TEST = (HARDWARE / "tests" / "test_dual_core.cpp").read_text(encoding="utf-8")


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def const(name: str, text: str = CONFIG) -> float:
    match = re.search(rf"\b{name}\s*=\s*([0-9.]+)", text)
    assert match, name
    return float(match.group(1))


def body(name: str, text: str = CORE) -> str:
    """The text of one C++ function, whitespace-collapsed."""
    start = text.index(name)
    depth, i = 0, text.index("{", start)
    begin = i
    while True:
        depth += text[i] == "{"
        depth -= text[i] == "}"
        i += 1
        if depth == 0:
            break
    return re.sub(r"\s+", " ", text[begin:i])


# ---------------------------------------------------------------- the single-bin sketch is untouched
ORIGINAL_HASHES = {
    "esp32_sensor_test/bin_math.h": "5da63abba8696617df4629431a5d6dadc0390e339b9229fc00569f4182b7e4e7",
    "esp32_sensor_test/config.h": "434bec06987d3fbc355d867609aea78ad94af1f40412f9a8d0e3343682af3c10",
    "esp32_sensor_test/esp32_sensor_test.ino": "ecb01419eade4febefe842fc1941ec332b7e029d12ea805e056e8346a0ce12cb",
    "esp32_sensor_test/secrets.example.h": "8934d2b19d867594ad29e9d7657c4932fc744dcb49d2e19118f5f66af18bc87f",
    "esp32_sensor_test/telemetry.h": "c436c645a0b65cf0d61c496ae2617e2b962d988b2cd3fe6dc5847a6f7538d01b",
    "tests/test_bin_math.cpp": "3d24924cfdf6e80943dc34b7069fc21b46aa31441a915a4b14c0f77efc3b5c49",
}


@pytest.mark.parametrize("name,digest", sorted(ORIGINAL_HASHES.items()))
def test_the_single_bin_firmware_and_its_host_test_are_unchanged(name, digest):
    assert sha(HARDWARE / name) == digest, f"{name} was edited: the single-bin sketch must stay as it was (docs/DUAL_BIN_FIRMWARE_DESIGN.md)"


def test_the_arithmetic_header_is_an_identical_copy_so_the_two_sketches_cannot_drift():
    assert sha(DUAL / "bin_math.h") == sha(SINGLE / "bin_math.h")


def test_the_dual_folder_is_self_contained_and_has_no_secrets_file():
    names = {p.name for p in DUAL.iterdir()}
    assert names == {"bin_math.h", "config.h", "dual_core.h", "esp32_dual_bin.ino", "secrets.example.h", "telemetry.h"}, names
    assert not (DUAL / "secrets.h").exists()
    for text in (INO, CORE, TELEMETRY):
        for include in re.findall(r'#include\s+"([^"]+)"', text):
            # the Arduino IDE only sees files inside the sketch folder; secrets.h is the one file the user creates by copying secrets.example.h
            assert "/" not in include and ((DUAL / include).exists() or (include == "secrets.h" and (DUAL / "secrets.example.h").exists())), include


# ---------------------------------------------------------------- pins
PINS = {name: int(const(name)) for name in ("PIN_A_TRIG", "PIN_A_ECHO", "PIN_A_HX_DOUT", "PIN_A_HX_SCK", "PIN_B_TRIG", "PIN_B_ECHO", "PIN_B_HX_DOUT", "PIN_B_HX_SCK")}


def test_the_proposed_pins_are_the_design_documents_and_bin_a_keeps_the_single_bin_pins():
    assert PINS == {"PIN_A_TRIG": 25, "PIN_A_ECHO": 26, "PIN_A_HX_DOUT": 32, "PIN_A_HX_SCK": 33, "PIN_B_TRIG": 27, "PIN_B_ECHO": 34, "PIN_B_HX_DOUT": 35, "PIN_B_HX_SCK": 16}
    single = (SINGLE / "config.h").read_text(encoding="utf-8")
    assert [int(const(n, single)) for n in ("PIN_TRIG", "PIN_ECHO", "PIN_HX_DOUT", "PIN_HX_SCK")] == [PINS[k] for k in ("PIN_A_TRIG", "PIN_A_ECHO", "PIN_A_HX_DOUT", "PIN_A_HX_SCK")]


def test_eight_different_pins_none_of_them_a_strapping_flash_or_serial_pin():
    values = list(PINS.values())
    assert len(set(values)) == 8
    forbidden = {0, 1, 2, 3, 12, 14, 15, 6, 7, 8, 9, 10, 11}
    assert not forbidden & set(values)
    outputs = [PINS[k] for k in ("PIN_A_TRIG", "PIN_A_HX_SCK", "PIN_B_TRIG", "PIN_B_HX_SCK")]
    assert all(p < 34 for p in outputs), "GPIO 34-39 are input-only: TRIG and SCK can never be there"
    assert {PINS["PIN_B_ECHO"], PINS["PIN_B_HX_DOUT"]} == {34, 35}
    assert "popcount64(PIN_MASK) == 8" in CONFIG and "pinCanOutput(PIN_A_TRIG)" in CONFIG, "the compiler enforces the same rules"


def test_each_hx711_has_its_own_clock_and_data_line_and_each_ultrasonic_its_own_trigger_and_echo():
    assert PINS["PIN_A_HX_SCK"] != PINS["PIN_B_HX_SCK"] and PINS["PIN_A_HX_DOUT"] != PINS["PIN_B_HX_DOUT"]
    assert PINS["PIN_A_TRIG"] != PINS["PIN_B_TRIG"] and PINS["PIN_A_ECHO"] != PINS["PIN_B_ECHO"]
    assert "c.loadCell.begin(c.pinDout, c.pinSck)" in INO and "HX711       loadCell;" in INO, "one HX711 object per bin"
    assert "pinMode(c.pinEcho, INPUT)" in INO and "pinMode(c.pinTrig, OUTPUT)" in INO


# ---------------------------------------------------------------- separate ids, keys, namespaces, queues
def test_two_different_valid_bin_ids_and_a_per_bin_key_in_the_secrets_example():
    ids = re.findall(r'#define BIN_ID_([AB]) "([^"]+)"', CONFIG)
    assert [letter for letter, _ in ids] == ["A", "B"]
    a, b = (normalise_bin_id(value) for _, value in ids)
    assert a and b and a != b
    assert 'TELEMETRY_DEVICE_KEY_A "REPLACE_ME"' in SECRETS_EXAMPLE and 'TELEMETRY_DEVICE_KEY_B "REPLACE_ME"' in SECRETS_EXAMPLE
    assert "TELEMETRY_DEVICE_KEY " not in SECRETS_EXAMPLE, "there is no single shared key"
    assert 'TELEMETRY_AUTH_HEADER "X-Device-Key"' in SECRETS_EXAMPLE


def test_telemetry_keeps_one_queue_one_key_and_one_retry_clock_per_bin():
    assert "static dualbin::PayloadQueue queue_[NUM_BINS]" in TELEMETRY
    assert "bin == 0 ? TELEMETRY_DEVICE_KEY_A : TELEMETRY_DEVICE_KEY_B" in TELEMETRY
    assert "postOne(keyFor(bin), q.front())" in TELEMETRY, "a bin's payload is sent with that bin's key"
    assert "dualbin::keysProblem(TELEMETRY_DEVICE_KEY_A, TELEMETRY_DEVICE_KEY_B)" in TELEMETRY
    assert "q.failedAttempt(now)" in TELEMETRY and "dualbin::pickBinToSend(queue_, NUM_BINS, nextBin_, now)" in TELEMETRY, "round robin, one request per call"
    assert "const int candidate = (start + k) % n" in CORE and "mayTrySend(nowMs)" in body("inline int pickBinToSend", CORE)
    assert "telemetry::submit(i, payload)" in INO and "idFor(bin)" in TELEMETRY
    assert "X-Device-Key" not in INO and "TELEMETRY_DEVICE_KEY" not in INO, "the sketch itself never touches a key"


def test_one_bins_failure_is_handled_without_touching_the_other_bins_queue():
    tick = body("static void tick()", TELEMETRY)
    assert "const dualbin::SendOutcome outcome" in tick
    assert tick.count("q.pop()") >= 3 and "queue_[i].expire" in tick
    assert "queue_[bin ^ 1]" not in tick and "queue_[1 - bin]" not in tick, "no code reaches into the other bin's queue"
    assert "NOT affected" in TELEMETRY or "not affected" in TELEMETRY


def test_calibration_is_stored_per_bin_and_the_single_bin_namespace_is_only_ever_read():
    assert 'c.prefsNs  = i == 0 ? "bin0" : "bin1"' in INO
    assert INO.count("LEGACY_NS") == 2                         # the definition and the one read-only begin
    assert 'prefs.begin(LEGACY_NS, true)' in INO and "prefs.begin(LEGACY_NS, false)" not in INO
    assert "i == 0 && prefs.begin(LEGACY_NS, true)" in INO, "bin A only, and only when bin A has no calibration of its own"
    assert "if (prefs.begin(c.prefsNs, true))" in INO and 'prefs.getBool("saved", false)' in INO
    reset = body("else if (!strcmp(cmd.name, \"reset\"))", INO)
    assert "prefs.begin(c.prefsNs, false)" in reset and "LEGACY_NS" not in reset and 'prefs.begin("bintest"' not in reset, "reset erases one bin's namespace only"
    assert INO.count("prefs.clear()") == 1, "the only erase in the sketch is that one"


def test_save_and_load_use_the_same_keys_and_the_same_keys_as_the_single_bin_sketch():
    load = set(re.findall(r'prefs\.get\w+\("(\w+)"', body("static void readCalibrationFrom", INO)))
    save = set(re.findall(r'prefs\.put\w+\("(\w+)"', body("static bool saveCalibration", INO)))
    assert load and save - {"saved"} == load, (load, save)
    single = (SINGLE / "esp32_sensor_test.ino").read_text(encoding="utf-8")
    original = set(re.findall(r'prefs\.put\w+\("(\w+)"', single))
    assert load == original, "a calibration saved by the single-bin sketch is imported as is"
    assert 'prefs.putBool("saved", true)' in INO


def test_each_bin_has_its_own_calibration_rating_interval_and_health():
    channel = body("struct Channel", INO)
    for member in ("Calibration cal;", "Reading last;", "HX711 loadCell;", "SensorHealth distHealth, hxHealth;", "uint32_t lastReportMs;", "const char* binId;", "const char* prefsNs;"):
        assert member in channel, member
    assert "c.cal.ratedKg" in INO and not re.findall(r"(?<![\w.>])cal\.", INO), "the rating and every calibration value are per bin: no global `cal.`"
    assert "static Calibration cal" not in INO and "static HX711" not in INO and not re.search(r"static Reading\b(?!Identity)", INO)   # ReadingIdentity is shared on purpose: it holds one counter PER bin


def test_the_load_cell_is_5_or_10_kg_per_bin_and_never_50():
    assert const("MIN_RATED_KG") == 5.0 and const("MAX_RATED_KG") == 10.0
    assert "50 kg" not in INO + CONFIG + CORE + TELEMETRY
    assert "load cell   : %.1f kg rated" in INO and "rated 5" in INO and "rated 10" in INO


def test_telemetry_is_off_and_dry_run_by_default_and_the_rest_of_the_defaults_are_conservative():
    assert re.search(r"#define ENABLE_TELEMETRY 0\b", CONFIG) and re.search(r"#define TELEMETRY_DRY_RUN 1\b", CONFIG)
    assert "Telemetry: OFF" in INO
    assert const("READ_INTERVAL_MS") >= 3000, "two bins need a cycle interval of at least 3 s"
    assert const("BIN_SWITCH_GAP_MS") >= 100 and const("PING_GAP_MS") >= 60


def test_the_reporting_interval_limits_match_the_registry_for_both_bins():
    from app.smartbins.schemas import BinFields
    low, high = const("MIN_REPORT_INTERVAL_S"), const("MAX_REPORT_INTERVAL_S")
    limits = {type(m).__name__: getattr(m, "ge", None) or getattr(m, "le", None) for m in BinFields.model_fields["report_interval_seconds"].metadata}
    assert (low, high) == (5, 3600) and limits == {"Ge": 5, "Le": 3600}
    assert "c.cal.reportIntervalS * 1000UL" in INO and 'prefs.putUInt("interval"' in INO


# ---------------------------------------------------------------- the ping scheduler (the pings never overlap)
def test_every_ping_goes_through_the_guard_and_nothing_else_pings():
    assert INO.count("digitalWrite(c.pinTrig, HIGH)") == 1, "exactly one place raises TRIG"
    ping = body("static float pingOnce", INO)
    assert ping.index("pingGuard.waitMs(millis(), bin)") < ping.index("pingGuard.begin(millis(), bin)") < ping.index("digitalWrite(c.pinTrig, HIGH)") < ping.index("pingGuard.end(millis())")
    assert "pulseIn(c.pinEcho, HIGH, ECHO_TIMEOUT_US)" in ping, "a missing sensor can never block longer than the echo timeout"
    assert "static PingGuard   pingGuard;" in INO
    assert re.search(r"\bpulseIn\(", INO.replace("pulseIn(c.pinEcho, HIGH, ECHO_TIMEOUT_US)", "")) is None
    for forbidden in ("attachInterrupt", "xTaskCreate", "hw_timer", "timerBegin", "ledc"):
        assert forbidden not in INO + TELEMETRY, forbidden


def test_a_cycle_pings_bin_a_then_bin_b_then_reads_both_load_cells():
    cycle = body("static void measureAll", INO)
    assert cycle.index("measureDistance(i)") < cycle.index("measureWeight(i)"), "all pings first, load cells after"
    assert "for (int i = 0; i < NUM_BINS; i++) measureDistance(i)" in cycle and "for (int i = 0; i < NUM_BINS; i++) measureWeight(i)" in cycle


def pingguard_python(events):
    """A line-for-line Python copy of PingGuard, run over a scripted sequence to prove the numbers the C++ uses are enough."""
    ping_gap, switch_gap = int(const("PING_GAP_MS")), int(const("BIN_SWITCH_GAP_MS"))
    last_bin, last_end, in_flight, violations = None, 0, False, 0
    for kind, now, bin_ in events:
        if kind == "begin":
            need = 0 if last_bin is None else (ping_gap if bin_ == last_bin else switch_gap)
            violations += in_flight or (last_bin is not None and (now - last_end) % 2 ** 32 < need)
            in_flight, last_bin = True, bin_
        else:
            in_flight, last_end = False, now
    return violations


def test_the_guard_arithmetic_keeps_the_gaps_across_a_whole_cycle_and_a_clock_wrap():
    events, t = [], 0
    for bin_ in (0, 1):
        for _ in range(int(const("PINGS_PER_READING"))):
            if events:
                last_bin = events[-1][2]
                t += int(const("PING_GAP_MS")) if bin_ == last_bin else int(const("BIN_SWITCH_GAP_MS"))
            events += [("begin", t, bin_)]
            t += 30
            events += [("end", t, bin_)]
    assert pingguard_python(events) == 0
    # a cycle's duration: 10 pings of at most echo timeout + the gaps, below the 3 s interval
    worst = 10 * (const("ECHO_TIMEOUT_US") / 1000) + 8 * const("PING_GAP_MS") + const("BIN_SWITCH_GAP_MS")
    assert worst + 2 * 8 * 0.2 * 1000 <= 3000 + 2000, "a failing cycle is bounded; the healthy cycle is about 2.6 s"
    assert pingguard_python([("begin", 0, 0), ("end", 30, 0), ("begin", 60, 1)]) == 1, "a bin switch after only 30 ms is a violation"


# ---------------------------------------------------------------- the decision rules, pinned in the C++ text
def test_the_per_signal_usability_rules_are_exactly_these():
    assert body("inline bool fillUsable") == (
        "{ return distanceCalibrated(c) && !isnan(r.distanceCm) && !isnan(r.fillPct) && !(r.flags & (F_BEYOND_EMPTY | F_DIST_BACKOFF)); }")
    assert body("inline bool weightUsable") == (
        "{ return weightCalibrated(c) && c.ratedSet && r.rawOk && !isnan(r.weightKg) && r.weightKg >= 0.0f && "
        "!(r.flags & (F_HX_SATURATED | F_OVERLOAD | F_W_NEGATIVE | F_HX_BACKOFF)); }")
    assert body("inline bool anyUsable") == "{ return fillUsable(r, c) || weightUsable(r, c); }"
    assert "if (!sendFill && !sendWeight) return false;" in CORE, "an empty payload is never built"
    assert "sendWeight ? r.weightKg : NAN" in CORE and "sendFill ? roundf(r.fillPct) : NAN" in CORE and "sendFill ? r.distanceCm : NAN" in CORE


def test_a_failing_sensor_does_not_drop_the_other_signal_in_the_sketch():
    distance, weight = body("static void measureDistance", INO), body("static void measureWeight", INO)
    assert "r->weightKg" not in distance and "r->fillPct" not in weight and "r->distanceCm" not in weight, "the two measurements never overwrite each other"
    # the old single-bin rule (everything must be usable) is NOT what the dual sketch does
    assert "readingUsable" not in INO and "anyUsable" in CORE
    assert "const bool sendFill = fillUsable(r, c), sendWeight = weightUsable(r, c)" in CORE


def test_a_silent_sensor_backs_off_without_slowing_the_other_bin():
    assert "sensorMayRun(c.distHealth, millis())" in INO and "sensorMayRun(c.hxHealth, millis())" in INO
    assert "sensorRecord(&c.distHealth, anyEcho, millis())" in INO and "sensorRecord(&c.hxHealth, r->rawOk || saturated, millis())" in INO
    assert const("PROBE_AFTER_FAILURES") >= 2 and const("PROBE_MAX_MS") >= 30000
    assert "wait_ready_timeout(HX_READY_TIMEOUT_MS)" in INO and "if (got == 0 && consecutiveTimeouts >= 2) break;" in INO, "a dead HX711 costs under half a second"


def test_what_is_retried_and_what_is_dropped():
    classify = body("inline SendOutcome classifyHttp")
    assert "401" in classify and "403" in classify and "408" in classify and "429" in classify
    assert const("SEND_MAX_ATTEMPTS") <= 50 and const("QUEUE_MAX_AGE_MS") <= 300000, "retries and age are bounded; the backend ignores device times more than 5 min off"
    assert const("SEND_RETRY_MAX_MS") <= 60000 and const("WIFI_RETRY_MAX_MS") <= 120000
    assert "WiFi.begin(WIFI_SSID, WIFI_PASSWORD);        // non-blocking" in TELEMETRY


def test_every_command_names_its_bin_and_all_cannot_calibrate_both_bins():
    assert "return isBinCommand(first) ? ParseResult::NEEDS_BIN : ParseResult::UNKNOWN" in CORE
    assert body("inline bool allowedForAll") == '{ return !strcmp(n, "show") || !strcmp(n, "save") || !strcmp(n, "raw") || !strcmp(n, "interval"); }'
    for refused in ("tare", "cal", "reset", "rated", "empty", "full", "tarekg", "test"):
        assert f'!strcmp(n, "{refused}")' not in body("inline bool allowedForAll")
    assert "Nothing was changed" in INO


# ---------------------------------------------------------------- a Python mirror of dual_core.h, fed to the REAL backend
NEGATIVE_NOISE = const("NEGATIVE_NOISE_FRACTION_OF_RATED")


def settle_weight(weight, rated):
    """settleWeight(): the backend accepts weights of 0 and above only."""
    if weight is None or weight >= 0:
        return weight, False
    return (0.0, False) if weight >= -NEGATIVE_NOISE * rated else (weight, True)


def usable(reading, cal):
    """fillUsable() and weightUsable()"""
    fill = cal["empty_set"] and cal["full_set"] and reading.get("distance") is not None and reading.get("fill") is not None and not reading.get("beyond_empty")
    weight = (cal["tared"] and cal["scale"] != 0 and cal["rated_set"] and reading.get("raw_ok", True) and reading.get("weight") is not None
              and reading["weight"] >= 0 and not (reading.get("overload") or reading.get("saturated") or reading.get("negative")))
    return fill, weight


def build_payload(bin_id, reading, cal, iso=None, reading_id=None):
    """buildPayload(): what the sketch prints. None when nothing is usable. `reading_id` is appended last, and only when there is one."""
    fill, weight = usable(reading, cal)
    if not fill and not weight:
        return None
    text = {"w": f"{reading['weight']:.2f}" if weight else "null", "f": f"{round(reading['fill']):.0f}" if fill else "null", "d": f"{reading['distance']:.1f}" if fill else "null",
            "t": f'"{iso}"' if iso else "null"}
    rid = ',"reading_id":"%s"' % reading_id if reading_id else ""
    return json.loads('{"bin_id":"%s","weight_kg":%s,"fill_level_percent":%s,"distance_cm":%s,"timestamp":%s%s}' % (bin_id, text["w"], text["f"], text["d"], text["t"], rid))


def calibrated(rated=5.0, **overrides):
    return {"empty_set": True, "full_set": True, "tared": True, "scale": 1000.0, "rated_set": True, "rated": rated, **overrides}


GOOD = {"distance": 14.0, "fill": 88.4615, "weight": 3.21, "raw_ok": True}


def test_the_mirror_matches_the_cpp_rules():
    """The Python above is a copy of these C++ lines; if the C++ changes, this test fails and the mirror must be revisited."""
    assert re.search(r"fmtOrNull\(w, sizeof w, sendWeight \? r\.weightKg : NAN, 2\)", CORE) and "fmtOrNull(f, sizeof f, sendFill ? roundf(r.fillPct) : NAN, 0)" in CORE
    assert "fmtOrNull(d, sizeof d, sendFill ? r.distanceCm : NAN, 1)" in CORE
    assert '"{\\"bin_id\\":\\"%s\\",\\"weight_kg\\":%s,\\"fill_level_percent\\":%s,\\"distance_cm\\":%s,\\"timestamp\\":%s%s}"' in CORE
    assert '",\\"reading_id\\":\\"%s\\""' in CORE and "if (readingId && readingId[0])" in CORE          # the id is optional and always the LAST field
    assert "if (weightKg >= -NEGATIVE_NOISE_FRACTION_OF_RATED * ratedKg) return 0.0f;" in CORE
    assert 'if (isoUtc && isoUtc[0]) snprintf(ts, sizeof ts, "\\"%s\\"", isoUtc); else snprintf(ts, sizeof ts, "null");' in CORE


def test_the_payload_has_exactly_the_servers_fields_and_the_old_sketchs_order():
    payload = build_payload("IND-001", GOOD, calibrated(), "2026-12-20T10:15:30Z")
    assert list(payload) == ["bin_id", "weight_kg", "fill_level_percent", "distance_cm", "timestamp"] and set(payload) == FIELDS - {"reading_id"}
    with_id = build_payload("IND-001", GOOD, calibrated(), "2026-12-20T10:15:30Z", "9f3a51c2-17")
    assert list(with_id) == [*payload, "reading_id"] and set(with_id) == FIELDS and with_id["reading_id"] == "9f3a51c2-17"
    single = (SINGLE / "esp32_sensor_test.ino").read_text(encoding="utf-8")
    fmt = lambda text: re.search(r'snprintf\(out, cap,\s*"(\{.*?\})",', text, re.S).group(1)       # noqa: E731
    assert fmt(CORE) == fmt(single)[:-1] + "%s}", "the single-bin sketch's format string, byte for byte, plus one optional trailing %s for ,\"reading_id\":..."


def test_the_max_payload_fits_the_queue_slot_and_the_servers_limit():
    longest = build_payload("A" * 40, {"distance": 400.0, "fill": 100, "weight": 12345.67}, calibrated(), "2026-12-20T10:15:30Z")
    slot = int(re.search(r"PAYLOAD_MAX\s*=\s*(\d+)", CORE).group(1))
    assert len(json.dumps(longest, separators=(",", ":"))) < slot
    longest_id = build_payload("A" * 40, {"distance": 400.0, "fill": 100, "weight": 12345.67}, calibrated(), "2026-12-20T10:15:30Z", "ffffffff-4294967295")
    assert len(json.dumps(longest_id, separators=(",", ":"))) < slot, "even the longest identity must fit the queue slot"
    stack = re.search(r"char payload\[(\w+)\]", INO).group(1)
    stack = slot if stack == "PAYLOAD_MAX" else int(stack)
    assert len(json.dumps(build_payload("IND-002", GOOD, calibrated(), "2026-12-20T10:15:30Z", "9f3a51c2-17"), separators=(",", ":"))) < stack <= slot
    from app.smartbins.settings import BinSettings
    assert BinSettings().bin_max_body_bytes > slot


@pytest.fixture
def two_bins(api, bdb, tick):
    """Bin A on a 5 kg cell, bin B on a 10 kg cell, each with its own key."""
    register_bin(api, "IND-001", rated_kg=5, capacity_kg=4)
    register_bin(api, "IND-002", rated_kg=10, capacity_kg=8, latitude=12.9784, longitude=77.6408, label="CMH Road")
    return type("Two", (), {"api": api, "db": bdb, "tick": tick, "key_a": issue_key(api, "IND-001"), "key_b": issue_key(api, "IND-002")})


def stamp(tick):
    return tick.moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def test_both_bins_report_with_their_own_key_and_are_stored_apart(two_bins):
    a = send(two_bins.api, two_bins.key_a, build_payload("IND-001", {**GOOD, "weight": 3.2}, calibrated(5), stamp(two_bins.tick)))
    b = send(two_bins.api, two_bins.key_b, build_payload("IND-002", {**GOOD, "weight": 6.8, "fill": 40, "distance": 40.0}, calibrated(10), stamp(two_bins.tick)))
    assert a.status_code == 201 and b.status_code == 201
    assert float(bin_row(two_bins.db, "IND-001")["last_weight_kg"]) == 3.2 and float(bin_row(two_bins.db, "IND-002")["last_weight_kg"]) == 6.8
    assert bin_row(two_bins.db, "IND-001")["last_fill_percent"] == 88 and bin_row(two_bins.db, "IND-002")["last_fill_percent"] == 40


def test_a_load_cell_rated_10_kg_accepts_what_a_5_kg_cell_refuses():
    from app.smartbins import validation
    now = clock.parse("2026-12-20T10:15:40Z")
    heavy = build_payload("IND-002", {**GOOD, "weight": 6.8}, calibrated(10))
    assert validation.validate(heavy, {"rated_kg": 10, "bin_id": "IND-002"}, now=now, tolerance_seconds=300).weight_kg == 6.8
    with pytest.raises(Exception) as refused:
        validation.validate(heavy, {"rated_kg": 5, "bin_id": "IND-001"}, now=now, tolerance_seconds=300)
    assert "WEIGHT_ABOVE_RATING" in str(getattr(refused.value, "errors", "")) + str(refused.value) + repr(getattr(refused.value, "extra", ""))


def test_weight_only_when_the_ultrasonic_fails_is_accepted_and_does_not_invent_a_fill_level(two_bins):
    before = bin_row(two_bins.db, "IND-001").get("last_fill_at")
    payload = build_payload("IND-001", {"distance": None, "fill": None, "weight": 2.5, "raw_ok": True}, calibrated(5), stamp(two_bins.tick))
    assert payload["fill_level_percent"] is None and payload["distance_cm"] is None and payload["weight_kg"] == 2.5
    assert send(two_bins.api, two_bins.key_a, payload).status_code == 201
    row = bin_row(two_bins.db, "IND-001")
    assert float(row["last_weight_kg"]) == 2.5 and row.get("last_fill_at") == before and row["last_weight_at"] is not None


def test_fill_only_when_the_load_cell_fails_is_accepted_and_does_not_invent_a_weight(two_bins):
    payload = build_payload("IND-002", {"distance": 12.0, "fill": 92, "weight": None, "raw_ok": False}, calibrated(10), stamp(two_bins.tick))
    assert payload["weight_kg"] is None and payload["fill_level_percent"] == 92
    assert send(two_bins.api, two_bins.key_b, payload).status_code == 201
    row = bin_row(two_bins.db, "IND-002")
    assert row["last_fill_percent"] == 92 and row.get("last_weight_kg") is None and row.get("last_weight_at") is None and row["last_fill_at"] is not None


def test_nothing_is_sent_when_neither_signal_is_usable_and_the_server_would_refuse_it_anyway(two_bins):
    assert build_payload("IND-001", {"distance": None, "fill": None, "weight": None, "raw_ok": False}, calibrated()) is None
    empty = {"bin_id": "IND-001", "weight_kg": None, "fill_level_percent": None, "distance_cm": None, "timestamp": None}
    refused = send(two_bins.api, two_bins.key_a, empty)
    assert refused.status_code == 422 and "NO_MEASUREMENT" in refused.text


@pytest.mark.parametrize("cal,reading", [
    (calibrated(empty_set=False), GOOD),                                      # distances still placeholders: no fill
    (calibrated(tared=False), GOOD),                                          # not tared: no weight
    (calibrated(rated_set=False), GOOD),                                      # rating never entered: no weight
    (calibrated(), {**GOOD, "beyond_empty": True}),                           # sensor tilted: no fill
    (calibrated(), {**GOOD, "overload": True}),                               # over the rating: no weight
    (calibrated(), {**GOOD, "saturated": True})])                             # load cell wiring: no weight
def test_an_uncalibrated_or_faulty_signal_is_withheld_but_the_other_one_still_goes(cal, reading):
    payload = build_payload("IND-001", reading, cal)
    assert payload is not None
    fill, weight = usable(reading, cal)
    assert (payload["fill_level_percent"] is not None) == fill and (payload["weight_kg"] is not None) == weight
    assert fill != weight, "exactly one signal is withheld in each of these cases"


def test_a_slightly_negative_weight_is_reported_as_zero_and_a_clearly_negative_one_is_not_sent(two_bins):
    assert settle_weight(-0.04, 5.0) == (0.0, False) and settle_weight(-0.9, 5.0) == (-0.9, True)
    assert settle_weight(-0.15, 10.0) == (0.0, False) and settle_weight(-0.25, 10.0)[1] is True
    noisy = build_payload("IND-001", {**GOOD, "weight": settle_weight(-0.04, 5.0)[0]}, calibrated(), stamp(two_bins.tick))
    assert noisy["weight_kg"] == 0.0 and send(two_bins.api, two_bins.key_a, noisy).status_code == 201
    faulty = build_payload("IND-001", {**GOOD, "weight": -0.9, "negative": True}, calibrated(), stamp(two_bins.tick))
    assert faulty["weight_kg"] is None and faulty["fill_level_percent"] is not None, "the fill level of a bin with a miswired load cell still goes"
    assert send(two_bins.api, two_bins.key_a, {**faulty, "weight_kg": -0.9}).status_code == 422, "the server refuses what the sketch must never send"


def test_a_reading_sent_with_the_other_bins_key_is_refused_403_and_neither_bin_is_hurt(two_bins):
    swapped = send(two_bins.api, two_bins.key_a, build_payload("IND-002", GOOD, calibrated(10), stamp(two_bins.tick)))
    assert swapped.status_code == 403 and "BIN_MISMATCH" in swapped.text
    assert send(two_bins.api, two_bins.key_a, build_payload("IND-001", GOOD, calibrated(5), stamp(two_bins.tick))).status_code == 201
    assert send(two_bins.api, two_bins.key_b, build_payload("IND-002", GOOD, calibrated(10), stamp(two_bins.tick))).status_code == 201


def test_revoking_one_bins_key_stops_only_that_bin(two_bins):
    listed = two_bins.api.get("/api/smart-bins/IND-002/devices", headers=ADMIN).json()
    device = (listed["items"] if isinstance(listed, dict) else listed)[0]["id"]
    assert two_bins.api.delete(f"/api/smart-bins/IND-002/devices/{device}", headers=ADMIN).status_code == 200
    two_bins.tick.advance(30)
    assert send(two_bins.api, two_bins.key_b, build_payload("IND-002", GOOD, calibrated(10), stamp(two_bins.tick))).status_code == 401
    assert send(two_bins.api, two_bins.key_a, build_payload("IND-001", GOOD, calibrated(5), stamp(two_bins.tick))).status_code == 201
    assert two_bins.api.get("/api/smart-bins/IND-001", headers=ADMIN).status_code == 200


def test_the_two_bins_alert_and_go_offline_independently(two_bins):
    critical = build_payload("IND-001", {**GOOD, "fill": 96, "distance": 10.0}, calibrated(5), stamp(two_bins.tick))
    assert send(two_bins.api, two_bins.key_a, critical).status_code == 201
    assert send(two_bins.api, two_bins.key_b, build_payload("IND-002", {**GOOD, "fill": 20, "distance": 50.0, "weight": 1.0}, calibrated(10), stamp(two_bins.tick))).status_code == 201
    alerts = two_bins.api.get("/api/smart-bins/alerts", headers=ADMIN, params={"status": "OPEN"}).json()["items"]
    assert {a["bin_id"] for a in alerts} == {"IND-001"}, "bin B has no alert because of bin A"


# ---------------------------------------------------------------- credentials
def test_no_credential_is_in_the_dual_firmware_tree_and_secrets_stay_ignored():
    for path in DUAL.rglob("*"):
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        assert not re.search(r"bdk_[A-Za-z0-9_-]{20,}", text), path
        assert not re.search(r"eyJ[A-Za-z0-9_-]{10,}\.", text), f"JWT-looking string in {path}"
        assert not re.search(r"AKIA[0-9A-Z]{16}|sk-[A-Za-z0-9]{20,}", text), path
    assert "REPLACE_ME" in SECRETS_EXAMPLE and "YOUR_WIFI_PASSWORD" in SECRETS_EXAMPLE
    ignore = (HARDWARE / ".gitignore").read_text()
    assert "secrets.h" in ignore and "**/secrets.h" in ignore


def test_the_sketch_never_names_another_servers_secret():
    sources = INO + CONFIG + CORE + SECRETS_EXAMPLE + TELEMETRY
    for forbidden in ("BIN_API_KEY", "INTEGRATION_API_KEY", "DISPATCH_API_KEY", "FLEET_MEMBER1_KEY", "FLEET_GPS_KEY", "SUPABASE_SERVICE_ROLE_KEY", "service_role"):
        assert forbidden not in sources, forbidden


def test_the_host_test_exists_covers_the_new_rules_and_says_it_has_not_been_run():
    for needle in ("PingGuard", "weight-only", "fill-only", "PayloadQueue", "classifyHttp", "parseCommand", "ONE_BIN_ONLY", "NEEDS_BIN", "settleWeight", "keysProblem"):
        assert needle in HOST_TEST, needle
    assert "compiled and run" in HOST_TEST and "all checks passed" in HOST_TEST


def test_the_firmware_documents_that_it_is_not_compiled_or_tested():
    for text in (INO, CONFIG, CORE, TELEMETRY):
        assert re.search(r"NOT (yet )?(compiled|run|physically)|not compiled|Written without a compiler|NOT compiled", text, re.I), "an honest status line is missing"
