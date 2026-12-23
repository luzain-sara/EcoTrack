"""The ESP32 sketch and the backend must agree. No compiler is available here, so these tests READ the firmware sources and check
them against the server's contract. They prove the two sides match on paper; they do not prove the firmware compiles or works on a board."""
import json
import re
from pathlib import Path

import pytest

from app.smartbins import clock
from app.smartbins.schemas import BinFields
from app.smartbins.validation import FIELDS, validate
from tests.bins_fakes import ADMIN, api, bdb, issue_key, register_bin, send, tick  # noqa: F401

HARDWARE = Path(__file__).resolve().parents[2] / "hardware"
SKETCH = HARDWARE / "esp32_sensor_test"
INO = (SKETCH / "esp32_sensor_test.ino").read_text(encoding="utf-8")
CONFIG = (SKETCH / "config.h").read_text(encoding="utf-8")
TELEMETRY = (SKETCH / "telemetry.h").read_text(encoding="utf-8")
SECRETS_EXAMPLE = (SKETCH / "secrets.example.h").read_text(encoding="utf-8")


def payload_format() -> str:
    match = re.search(r'snprintf\(out, cap,\s*"(\{.*?\})",', INO, re.S)
    assert match, "buildPayload's snprintf format not found"
    return match.group(1).replace('\\"', '"')


def render(weight="3.21", fill="65", distance="14.0", stamp="null", bin_id="IND-001") -> dict:
    """What the firmware prints for the given values, parsed as JSON."""
    parts, values = payload_format().split("%s"), [bin_id, weight, fill, distance, stamp]   # the C format has five %s, in this order
    assert len(parts) == 6
    return json.loads("".join(part + (values[i] if i < 5 else "") for i, part in enumerate(parts)))


def test_the_sketch_sends_exactly_the_fields_the_server_accepts():
    # the single-bin sketch (hash-pinned, never changed) sends five fields; the server also accepts an OPTIONAL sixth, reading_id, that only the two-bin
    # firmware sends (tests/test_smartbins_dual_firmware.py). Old clients simply do not send it.
    assert set(render()) == FIELDS - {"reading_id"} == {"bin_id", "weight_kg", "fill_level_percent", "distance_cm", "timestamp"}


@pytest.mark.parametrize("values", [
    dict(), dict(weight="null"), dict(fill="null"), dict(distance="null"), dict(weight="0.00", fill="0"), dict(weight="-0.00", fill="-0"),
    dict(weight="4.99", fill="100", distance="2.0"), dict(stamp='"2026-12-20T10:15:30Z"')])
def test_every_payload_shape_the_firmware_can_print_passes_server_validation(values):
    body = render(**values)
    reading = validate(body, {"rated_kg": 5, "bin_id": "IND-001"}, now=clock.parse("2026-12-20T10:15:40Z"), tolerance_seconds=300)
    assert reading.bin_id == "IND-001"


def test_the_printed_payload_is_accepted_end_to_end_with_a_real_key(api, bdb, tick):
    register_bin(api)
    key = issue_key(api)
    stamp = tick.moment.strftime("%Y-%m-%dT%H:%M:%SZ")
    body = render(stamp=f'"{stamp}"')
    assert send(api, key, body).status_code == 201


def test_the_firmware_refuses_a_payload_longer_than_its_queue_slot_and_the_server_limit_is_bigger():
    slot = int(re.search(r"PAYLOAD_MAX\s*=\s*(\d+)", TELEMETRY).group(1))
    from app.smartbins.settings import BinSettings
    assert slot >= len(json.dumps(render(weight="12345.67", fill="100", distance="400.0", stamp='"2026-12-20T10:15:30Z"'), separators=(",", ":")))
    assert BinSettings().bin_max_body_bytes > slot > 100


def test_the_endpoint_the_example_points_at_and_its_header_are_the_servers():
    assert "/api/telemetry/readings" in SECRETS_EXAMPLE and 'TELEMETRY_AUTH_HEADER "X-Device-Key"' in SECRETS_EXAMPLE
    assert "/api/telemetry/readings" in TELEMETRY and "bdk_" in TELEMETRY
    from app.smartbins.routers import device_router
    assert any(route.path == "/telemetry/readings" and "POST" in route.methods for route in device_router.routes)


def test_the_reporting_interval_limits_match_the_registry():
    low, high = (int(re.search(rf"{name}\s*=\s*(\d+)", CONFIG).group(1)) for name in ("MIN_REPORT_INTERVAL_S", "MAX_REPORT_INTERVAL_S"))
    field = BinFields.model_fields["report_interval_seconds"]
    limits = {type(m).__name__: getattr(m, "ge", None) or getattr(m, "le", None) for m in field.metadata}
    assert (low, high) == (5, 3600) and limits == {"Ge": 5, "Le": 3600}
    assert "interval" in INO and 'prefs.putUInt("interval"' in INO and "cal.reportIntervalS * 1000UL" in INO


def test_the_load_cell_is_5_or_10_kg_only_and_the_default_bin_id_is_valid():
    assert re.search(r"MIN_RATED_KG\s*=\s*5\.0f", CONFIG) and re.search(r"MAX_RATED_KG\s*=\s*10\.0f", CONFIG)
    bin_id = re.search(r'#define BIN_ID "([^"]+)"', CONFIG).group(1)
    from app.smartbins.domain import normalise_bin_id
    assert normalise_bin_id(bin_id) == bin_id == "IND-001"
    assert "50 kg" not in INO + CONFIG + TELEMETRY


def test_telemetry_is_off_and_dry_run_by_default():
    assert re.search(r"#define ENABLE_TELEMETRY 0\b", CONFIG) and re.search(r"#define TELEMETRY_DRY_RUN 1\b", CONFIG)


def test_no_credential_is_in_the_firmware_tree():
    for path in HARDWARE.rglob("*"):
        if not path.is_file() or path.suffix not in {".h", ".ino", ".cpp", ".md", ".gitignore", ""}:
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        assert not re.search(r"bdk_[A-Za-z0-9_-]{20,}", text), path
        assert "service_role" not in text.lower() or path.name in {"README.md"} or "never" in text.lower(), path
        assert not re.search(r"eyJ[A-Za-z0-9_-]{10,}\.", text), f"JWT-looking string in {path}"
    assert 'REPLACE_ME' in SECRETS_EXAMPLE and "YOUR_WIFI_PASSWORD" in SECRETS_EXAMPLE
    ignore = (HARDWARE / ".gitignore").read_text()
    assert "secrets.h" in ignore and not (SKETCH / "secrets.h").exists()


def test_the_sketch_never_names_another_servers_secret():
    sources = INO + CONFIG + SECRETS_EXAMPLE
    for forbidden in ("BIN_API_KEY", "INTEGRATION_API_KEY", "DISPATCH_API_KEY", "FLEET_MEMBER1_KEY", "FLEET_GPS_KEY", "SUPABASE_SERVICE_ROLE_KEY"):
        assert forbidden not in sources, forbidden
