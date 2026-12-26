"""Migration 010 (SMART_BIN request identity) at the API layer: how POST /api/dispatch/requests answers what the SQL decides.

The SQL itself runs on the real migrations in supabase/tests/fleet_smart_bin_010.test.mjs; here the Postgres function is SCRIPTED with the
answers that file proves, and the REAL route, key scoping, error serialisation and recommendation logic are exercised.
Contract for the sender (Member 1): see docs/member2/API_CONTRACT.md section 18."""
import re
import tempfile
from pathlib import Path

import pytest

from app.fleet import rpc
from tests.fleet_helpers import MIGRATION_010
from tests.test_fleet_operations_api import M1_KEY, _default_save_recommendation, client, key, request_json, sdb  # noqa: F401

SQL_010 = MIGRATION_010.read_text(encoding="utf8")
PAYLOAD = {"source": "SMART_BIN", "source_id": "IND-001", "reference": "IND-001-C1", "latitude": 12.9719, "longitude": 77.6412,
           "category": "OVERFLOWING_BIN", "priority": "HIGH", "estimated_quantity_kg": 3.4}


def post(client, **override):
    return client.post("/api/dispatch/requests", json={**PAYLOAD, **override}, headers=key(M1_KEY))


def fail(code, message="x", **extra):
    return {"ok": False, "code": code, "message": message, "extra": extra}


# ------------------------------------------------------------------ static contract with the SQL
def test_the_replaced_function_keeps_the_signature_the_backend_calls():
    args = re.search(r"create or replace function public\.fleet_create_request\((.*?)\)\s*returns", SQL_010, flags=re.S).group(1)
    assert tuple(re.findall(r"\b(p_\w+)\s", args)) == rpc.PARAMS["fleet_create_request"]


def test_every_business_code_of_010_has_an_http_status_and_the_blocked_ones_are_409():
    codes = set(re.findall(r"fleet_fail\('([A-Z_]+)'", SQL_010))
    assert {"FOLLOW_UP_OPEN", "ACTIVE_REQUEST_EXISTS", "REFERENCE_AMBIGUOUS", "VALIDATION_ERROR", "TRY_AGAIN"} <= codes
    assert codes <= set(rpc.CODE_STATUS), sorted(codes - set(rpc.CODE_STATUS))
    assert [rpc.CODE_STATUS[c] for c in ("FOLLOW_UP_OPEN", "ACTIVE_REQUEST_EXISTS", "REFERENCE_AMBIGUOUS")] == [409, 409, 409]


# ------------------------------------------------------------------ replay of history is a plain 200 answer
@pytest.mark.parametrize("state", ["COLLECTED", "CANCELLED"])
def test_a_replayed_finished_request_is_answered_200_with_its_own_status_and_computes_nothing(client, sdb, state):
    sdb.script("fleet_create_request", {"ok": True, "is_new": False, "reopened": False,
                                        "request": request_json(status=state, request_id="DR-5001", estimated_kg=3.4, estimated_kg_source="PROVIDED")})
    response = post(client)
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["request_id"], body["status"], body["is_new"]) == ("DR-5001", state, False)
    assert body["recommended_truck"] is None and body.get("recommendation_version") in (None, 0)
    assert "fleet_save_recommendation" not in [n for n, _ in sdb.calls]            # nothing recomputed, no quote, no version bump
    assert sdb.last("fleet_create_request")["p_reference"] == "IND-001-C1"


def test_the_reference_reaches_the_sql_unchanged_apart_from_the_models_own_edge_whitespace_strip(client, sdb):
    """The SQL compares exactly (no trimming, no case folding). In FRONT of it the request model (str_strip_whitespace, an existing setting for
    every string field) removes leading/trailing whitespace; nothing else is normalised: inner characters and leading zeros travel unchanged,
    and a reference that is not exactly the bin's key (case included) is refused with 422 for the bins key (see test_fleet_smart_bin_mandatory.py)."""
    sdb.script("fleet_create_request", {"ok": True, "is_new": True, "request": request_json()})
    assert post(client, reference="IND-001-C12").status_code == 201
    assert sdb.last("fleet_create_request")["p_reference"] == "IND-001-C12"
    assert post(client, reference="IND-001-C012").status_code == 201
    assert sdb.last("fleet_create_request")["p_reference"] == "IND-001-C012"           # leading zeros are NOT normalised
    assert post(client, reference="  IND-001-C1  ").status_code == 201
    assert sdb.last("fleet_create_request")["p_reference"] == "IND-001-C1"             # edge whitespace IS stripped by the model: the same cycle
    calls = len(sdb.calls)
    assert post(client, reference="ind-001-c12").status_code == 422                     # case is NOT folded: it is simply not this bin's key
    assert post(client, reference="x" * 65).status_code == 422                          # the API cap (64) holds in front of the SQL cap
    assert len(sdb.calls) == calls


# ------------------------------------------------------------------ the three new refusals
@pytest.mark.parametrize("code,extra", [
    ("FOLLOW_UP_OPEN", {"reason": "OPEN_FOLLOW_UP", "open_follow_ups": 1}),
    ("FOLLOW_UP_OPEN", {"reason": "CHAIN_TOO_DEEP", "open_follow_ups": 0}),
    ("FOLLOW_UP_OPEN", {"reason": "CHAIN_MALFORMED", "open_follow_ups": 0}),
    ("ACTIVE_REQUEST_EXISTS", {"request_id": "DR-5001", "status": "ASSIGNED", "reference": "IND-001-C1"}),
    ("REFERENCE_AMBIGUOUS", {"matches": 2}),
])
def test_the_refusals_are_409_with_their_code_and_extra_intact_and_never_a_500(client, sdb, code, extra):
    sdb.script("fleet_create_request", fail(code, "blocked", **extra))
    response = post(client, reference="IND-001-C2")
    assert response.status_code == 409, response.text
    body = response.json()
    assert body["code"] == code and body.get("extra") == extra
    assert "fleet_save_recommendation" not in [n for n, _ in sdb.calls]


def test_a_conflicting_cycle_never_receives_the_other_cycles_request_as_its_own(client, sdb):
    sdb.script("fleet_create_request", fail("ACTIVE_REQUEST_EXISTS", "other cycle", request_id="DR-5001", status="ASSIGNED", reference="IND-001-C1"))
    response = post(client, reference="IND-001-C2")
    assert response.status_code == 409
    body = response.json()
    assert "recommended_truck" not in body and "request_id" not in body and "is_new" not in body      # the other cycle's request is only in `extra`, as a conflict


# ------------------------------------------------------------------ the hosted concurrency script must be inert unless explicitly authorised
def test_the_concurrency_script_refuses_to_run_without_the_explicit_flag_or_the_key_and_sends_nothing(monkeypatch, capsys):
    import importlib.util
    from pathlib import Path
    path = Path(__file__).resolve().parents[1] / "scripts" / "m2_010_concurrency_check.py"
    spec = importlib.util.spec_from_file_location("m2_010_concurrency_check", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    sent = []
    monkeypatch.setattr(module, "call", lambda *a, **k: sent.append(a) or (200, {}))
    monkeypatch.delenv("FLEET_MEMBER1_KEY", raising=False)
    assert module.main(["--base-url", "https://example.invalid", "--i-understand-this-writes-fixtures"]) == 2          # no key
    monkeypatch.setenv("FLEET_MEMBER1_KEY", "k-not-printed")
    assert module.main(["--base-url", "https://example.invalid"]) == 2                                                  # no explicit opt-in
    assert sent == [] and "k-not-printed" not in capsys.readouterr().out


def _script():
    import importlib.util
    from pathlib import Path
    path = Path(__file__).resolve().parents[1] / "scripts" / "m2_010_concurrency_check.py"
    spec = importlib.util.spec_from_file_location("m2_010_concurrency_check", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_concurrency_script_refuses_cleartext_remote_urls_and_never_follows_redirects(monkeypatch):
    module = _script()
    sent = []
    monkeypatch.setattr(module, "call", lambda *a, **k: sent.append(a) or (200, {}))
    monkeypatch.setenv("FLEET_MEMBER1_KEY", "k-not-printed")
    assert module.main(["--base-url", "http://fleet.example.invalid", "--i-understand-this-writes-fixtures"]) == 2
    assert module.main(["--base-url", "https://example.invalid", "--callers", "1", "--i-understand-this-writes-fixtures"]) == 2
    assert sent == []
    assert module.base_url_problem("https://x.example") is None and module.base_url_problem("http://localhost:8000") is None
    assert module._NoRedirect().redirect_request(None, None, 302, "Found", {}, "https://elsewhere.example") is None   # the key header is never forwarded


def test_the_concurrency_script_never_reports_a_pass_when_a_listing_fails_and_still_runs_its_cleanup(monkeypatch, capsys):
    module = _script()
    calls = []

    def call(base, key, method, path, body=None):
        calls.append((method, path))
        if method == "GET":
            return 500, {}
        return 201, {"request_id": "DR-9", "is_new": True}
    monkeypatch.setattr(module, "call", call)
    monkeypatch.setattr(module, "race", lambda base, key, jobs: [(201, {"request_id": "DR-9", "is_new": True})] * len(jobs))
    monkeypatch.setenv("FLEET_MEMBER1_KEY", "k-not-printed")
    # The script journals its fixtures beside its own parent folder: keep this simulated run out of the repository.
    with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[2] / "venv") as journal:
        monkeypatch.setattr(module, "__file__", str(Path(journal) / "scripts" / "tool.py"))
        assert module.main(["--base-url", "https://example.invalid", "--i-understand-this-writes-fixtures"]) == 1
    out = capsys.readouterr().out
    assert "FAIL the run completed" in out and "FAIL cleanup" in out and "NO VIOLATION" not in out
    assert [c for c in calls if c[0] == "GET"], "the cleanup still tried to read every fixture bin"
