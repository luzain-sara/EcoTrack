"""The payloads the REAL firmware code produces (hardware/tests/emit_payloads.cpp, compiled here) are accepted by the REAL backend routes.

test_smartbins_dual_firmware.py checks a Python mirror of the firmware; this file closes that gap for the part that matters on the wire: the bytes.
It needs a C++ compiler (g++, clang++, c++ or `zig c++`) and is SKIPPED when there is none (nothing is faked in that case)."""
import json
import os
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import pytest

from tests.bins_fakes import ADMIN, api, bdb, bin_row, issue_key, register_bin, send, tick  # noqa: F401

HARDWARE = Path(__file__).resolve().parents[2] / "hardware"


def _compiler():
    for name in ("g++", "clang++", "c++"):
        found = shutil.which(name)
        if found:
            return [found]
    for candidate in (os.environ.get("ZIG"), shutil.which("zig")):
        if candidate and Path(candidate).exists():
            return [candidate, "c++"]
    return None


@pytest.fixture(scope="module")
def emitted(tmp_path_factory):
    compiler = _compiler()
    if compiler is None:
        pytest.skip("no C++ compiler available (set ZIG=<path to zig> or install g++); the firmware's own output was not checked")
    exe = tmp_path_factory.mktemp("emit") / ("emit_payloads.exe" if os.name == "nt" else "emit_payloads")
    build = subprocess.run([*compiler, "-std=c++11", "-Wall", "-Wextra", "-o", str(exe), str(HARDWARE / "tests" / "emit_payloads.cpp")], capture_output=True, text=True)
    assert build.returncode == 0, build.stderr
    run = subprocess.run([str(exe)], capture_output=True, text=True, check=True)
    rows = {}
    for line in run.stdout.splitlines():
        scenario, bin_id, payload = line.split("\t")
        rows[scenario] = (bin_id, None if payload == "-" else payload)
    return rows


@pytest.fixture
def two_bins(api, bdb, tick):
    tick.moment = datetime(2026, 12, 20, 10, 15, 40, tzinfo=timezone.utc)          # near the device time the emitter prints
    register_bin(api, "IND-001", rated_kg=5)
    register_bin(api, "IND-002", label="Second bin", rated_kg=10, area="Indiranagar")
    return {"IND-001": issue_key(api, "IND-001"), "IND-002": issue_key(api, "IND-002")}


def post(api, keys, bin_id, payload):
    return api.post("/api/telemetry/readings", headers={"X-Device-Key": keys[bin_id], "Content-Type": "application/json"}, content=payload.encode())


def test_every_payload_the_firmware_builds_is_accepted_byte_for_byte(api, bdb, two_bins, emitted):
    sent = 0
    for scenario, (bin_id, payload) in emitted.items():
        if payload is None:
            continue
        response = post(api, two_bins, bin_id, payload)
        assert response.status_code == 201, f"{scenario}: {response.status_code} {response.text}"
        sent += 1
    # the five identity scenarios use the same bin/number on purpose (A#1 and B#1 share an id string): with the repeat protection OFF (the default)
    # nothing is refused, with it ON they must still all be stored because the id is scoped by bin and the boot nonce differs after a restart
    assert sent == len([p for _, p in emitted.values() if p is not None]) and len(bdb.rows("smart_bin_readings")) == sent and sent >= 14


def test_when_nothing_is_usable_the_firmware_sends_nothing(emitted):
    assert emitted["both_failed_nothing_sent"][1] is None


def test_weight_only_and_fill_only_are_stored_as_exactly_that(api, bdb, two_bins, emitted):
    for scenario in ("ultrasonic_failed_weight_only", "load_cell_failed_fill_only"):
        bin_id, payload = emitted[scenario]
        assert post(api, two_bins, bin_id, payload).status_code == 201
    a, b = bin_row(bdb, "IND-001"), bin_row(bdb, "IND-002")
    assert float(a["last_weight_kg"]) == 3.2 and a["last_fill_percent"] is None and a["last_distance_cm"] is None
    assert b["last_fill_percent"] == 88 and b["last_weight_kg"] is None
    view = api.get("/api/smart-bins/IND-001", headers=ADMIN).json()
    assert view["weight_kg"] == 3.2 and view["fill_level_percent"] is None and view["online"] is True


def test_the_two_bins_stay_apart_and_each_key_only_writes_its_own_bin(api, bdb, two_bins, emitted):
    assert post(api, two_bins, *emitted["both_signals_bin_a"]).status_code == 201
    assert post(api, two_bins, *emitted["both_signals_bin_b_ten_kg"]).status_code == 201
    assert bin_row(bdb, "IND-001")["last_fill_percent"] == 88 and bin_row(bdb, "IND-002")["last_fill_percent"] == 42
    before = len(bdb.rows("smart_bin_readings"))
    # bin B's reading with bin A's key is validated against bin A first (a 10 kg-scale reading exceeds A's 5 kg rating -> 422),
    # so the exact code depends on the values; the invariant is that it is refused and stores nothing
    swapped = api.post("/api/telemetry/readings", headers={"X-Device-Key": two_bins["IND-001"]}, content=emitted["both_signals_bin_b_ten_kg"][1].encode())
    assert swapped.status_code in (403, 422), swapped.text
    assert len(bdb.rows("smart_bin_readings")) == before
    # a reading that is plausible for both bins is refused with BIN_MISMATCH specifically
    plausible = json.dumps({"bin_id": "IND-002", "weight_kg": 1.0, "fill_level_percent": 10, "distance_cm": 90.0, "timestamp": None})
    mismatch = api.post("/api/telemetry/readings", headers={"X-Device-Key": two_bins["IND-001"], "Content-Type": "application/json"}, content=plausible.encode())
    assert mismatch.status_code == 403 and mismatch.json()["code"] == "BIN_MISMATCH"
    assert len(bdb.rows("smart_bin_readings")) == before


def test_the_device_time_is_used_when_valid_and_the_retried_reading_is_a_duplicate(api, bdb, two_bins, emitted):
    bin_id, payload = emitted["with_device_time"]
    first = post(api, two_bins, bin_id, payload)
    assert first.status_code == 201 and first.json().get("timestamp_ignored") is None
    again = post(api, two_bins, bin_id, payload)                              # the device retries after a lost answer
    assert again.status_code == 200 and again.json()["status"] == "duplicate"
    assert len(bdb.rows("smart_bin_readings")) == 1


def test_noise_below_zero_is_a_valid_zero_and_a_clearly_negative_weight_is_never_sent(api, bdb, two_bins, emitted):
    assert json.loads(emitted["tiny_negative_noise_is_zero"][1])["weight_kg"] == 0.0
    assert json.loads(emitted["clearly_negative_weight_not_sent_fill_is"][1])["weight_kg"] is None
    for scenario in ("tiny_negative_noise_is_zero", "clearly_negative_weight_not_sent_fill_is", "full_bin_empty_weight_edge_values", "max_distance_near_rating"):
        assert post(api, two_bins, *emitted[scenario]).status_code == 201, scenario
