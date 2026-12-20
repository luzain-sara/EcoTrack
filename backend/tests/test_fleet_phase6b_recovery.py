"""Phase 6B corrective pass (migration 007), the PYTHON half: routing, authorisation, argument shaping and error mapping of
  * POST /api/dispatch/callbacks/{request_id}/requeue   (staff recovery of a parked callback, Opus review I2)
  * the approve route for a source key vs staff           (quote rule of fleet_approve_quoted, Opus review I1)
  * the truck-code format                                  (must start with a letter or digit)
The database is a ScriptedDatabase: rpc results are scripted and every call is checked against the parameter names in
migrations 003/004/006/007. The SQL logic itself (compare-and-set, parked threshold, consistency, version advance, key rule,
constraint) is proven on a real Postgres engine in supabase/tests/fleet_withdraw.test.mjs and fleet_recovery.test.mjs."""
import re
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from pydantic import TypeAdapter, ValidationError

from app.fleet import rpc
from app.fleet.schemas import TruckCode
from app.fleet.services.callbacks import deliver_pending
from app.fleet.settings import FleetSettings, get_fleet_settings
from tests.conftest import auth
from tests.fleet_helpers import ScriptedDatabase, pg_error
from tests.test_fleet_operations_api import GPS_KEY, M1_KEY, M3_KEY, client, key, sdb  # noqa: F401  (fixtures)

NOW = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
MIGRATION_007 = (Path(__file__).resolve().parents[2] / "supabase" / "migrations" / "007_member2_quote_guard_and_callback_recovery.sql").read_text(encoding="utf-8")
URL = "/api/dispatch/callbacks/DR-5001/requeue"
BODY = {"status": "COLLECTED", "reason": "Member 3 deployed the receiver fix"}


def parked(sdb, pending="COLLECTED", attempts=1000):
    row = {"id": str(uuid.uuid4()), "public_id": "DR-5001", "source_id": "c-1", "source_type": "CITIZEN_COMPLAINT",
           "callback_pending": pending, "callback_attempts": attempts, "updated_at": NOW.isoformat()}
    sdb.rows("fleet_collection_requests").append(row)
    return row


def requeued(sdb, row):
    """Scripted stand-in for fleet_callback_requeue (the real function is in 007 and tested on Postgres)."""
    def fn(p):
        assert p["p_request"] == row["id"]
        row["callback_attempts"] = 0
        return {"ok": True, "requeued": True, "status": row["callback_pending"], "previous_attempts": 1000}
    sdb.script("fleet_callback_requeue", fn)


# ===================================================================== permissions
@pytest.mark.parametrize("headers", [{}, key(M3_KEY), key(M1_KEY), key(GPS_KEY), key("wrong"), key("")])
def test_an_integration_key_or_nothing_cannot_requeue(client, sdb, headers):
    parked(sdb)
    response = client.post(URL, json=BODY, headers=headers)
    assert response.status_code == 401, response.text            # the route needs a Bearer token; a key is not one
    assert not [n for n, _ in sdb.calls if n == "fleet_callback_requeue"]


@pytest.mark.parametrize("who", ["asha", "driver"])
def test_a_citizen_or_a_driver_cannot_requeue(client, sdb, who):
    row = parked(sdb)
    assert client.post(URL, json=BODY, headers=auth(who)).status_code == 403
    assert not [n for n, _ in sdb.calls if n == "fleet_callback_requeue"] and row["callback_attempts"] == 1000


def test_a_key_never_upgrades_a_citizen_token(client, sdb):
    """A key AND a citizen token: the token decides (403), the key never upgrades it."""
    parked(sdb)
    assert client.post(URL, json=BODY, headers={**auth("asha"), **key(M3_KEY)}).status_code == 403
    assert not [n for n, _ in sdb.calls if n == "fleet_callback_requeue"]


# ===================================================================== the happy path and exact arguments
def test_staff_requeue_passes_exactly_what_the_sql_expects_and_never_sends_anything(client, sdb):
    row = parked(sdb)
    requeued(sdb, row)
    response = client.post(URL, json=BODY, headers=auth("admin"))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["request_id"] == "DR-5001" and body["status"] == "COLLECTED" and body["requeued"] is True
    assert body["previous_attempts"] == 1000 and body["configured"] is False                     # no COLLECTION_STATUS_URL: nothing will be sent yet
    sent = sdb.last("fleet_callback_requeue")
    assert sent == {"p_request": row["id"], "p_expected": "COLLECTED", "p_max_attempts": get_fleet_settings().callback_max_attempts,
                    "p_reason": BODY["reason"], "p_actor": sdb.tokens["admin"]}
    assert [n for n, _ in sdb.calls] == ["fleet_callback_requeue"]                                # no delivery, no other write from this route
    assert row["callback_pending"] == "COLLECTED"                                                 # the pending status is never edited


def test_the_requeued_callback_is_delivered_exactly_once_by_the_normal_pass(client, sdb):
    """parked -> staff requeue -> the next outbox pass sends it (backoff, limit and parking apply as before)."""
    row = parked(sdb, attempts=1000)
    sdb.script("fleet_ack_callback", lambda p: row.update(callback_pending=None) or {"ok": True, "updated": True})
    sdb.script("fleet_callback_giveup", {"ok": True, "updated": True})
    sent = []
    cfg = FleetSettings(_env_file=None, collection_status_url="http://m3.invalid/x")

    def accept(payload):
        sent.append(payload)
        return 200

    for ignore_backoff in (False, True):                                                          # a parked row is invisible to every pass
        assert deliver_pending(sdb, accept, cfg, now=NOW + timedelta(days=1), ignore_backoff=ignore_backoff)["attempted"] == 0
    assert sent == []

    requeued(sdb, row)
    assert client.post(URL, json=BODY, headers=auth("admin")).status_code == 200
    result = deliver_pending(sdb, accept, cfg, now=NOW)
    assert result["attempted"] == 1 and result["delivered"] == 1 and len(sent) == 1
    assert sent[0]["status"] == "COLLECTED" and sent[0]["request_id"] == "DR-5001"
    assert deliver_pending(sdb, accept, cfg, now=NOW)["attempted"] == 0 and len(sent) == 1       # delivered: nothing more is sent


def test_a_requeue_that_fails_again_is_parked_again_after_the_normal_number_of_tries(client, sdb):
    """Requeueing does not bypass the retry safeguards: 8 more attempts, then parked again."""
    row = parked(sdb, pending="IN_PROGRESS")
    requeued(sdb, row)
    client.post(URL, json={**BODY, "status": "IN_PROGRESS"}, headers=auth("admin"))
    cfg = FleetSettings(_env_file=None, collection_status_url="http://m3.invalid/x")
    sdb.script("fleet_ack_callback", lambda p: row.update(callback_attempts=row["callback_attempts"] + 1) or {"ok": True, "updated": True})
    sdb.script("fleet_callback_giveup", lambda p: row.update(callback_attempts=1000) or {"ok": True, "updated": True})
    sends, clock = [], NOW
    while row["callback_attempts"] < 1000 and len(sends) < 50:
        deliver_pending(sdb, lambda payload: sends.append(payload) or 409, cfg, now=clock)      # Member 3 still answers COMPLAINT_NOT_ASSIGNED
        clock += timedelta(seconds=60)
    assert len(sends) == cfg.callback_max_attempts and row["callback_attempts"] == 1000


# ===================================================================== validation and error mapping
@pytest.mark.parametrize("body", [{}, {"status": "COLLECTED"}, {"reason": "x"}, {"status": "SENT", "reason": "x"},
                                  {"status": "collected", "reason": "x"}, {"status": "COLLECTED", "reason": ""},
                                  {"status": "COLLECTED", "reason": "x" * 201}, {**BODY, "attempts": 0}, {**BODY, "callback_attempts": 0}])
def test_the_body_is_strict(client, sdb, body):
    parked(sdb)
    assert client.post(URL, json=body, headers=auth("admin")).status_code == 422
    assert not [n for n, _ in sdb.calls if n == "fleet_callback_requeue"]


def test_an_unknown_request_is_404_before_any_rpc(client, sdb):
    assert client.post("/api/dispatch/callbacks/DR-9999/requeue", json=BODY, headers=auth("admin")).status_code == 404
    assert sdb.calls == []


@pytest.mark.parametrize("code", ["CALLBACK_NOT_PENDING", "CALLBACK_CHANGED", "CALLBACK_NOT_PARKED", "CALLBACK_NOT_REQUEUEABLE"])
def test_the_refusals_are_409_with_their_own_code_and_extra(client, sdb, code):
    parked(sdb)
    sdb.script("fleet_callback_requeue", {"ok": False, "code": code, "message": "x", "extra": {"status": "IN_PROGRESS"}})
    response = client.post(URL, json=BODY, headers=auth("admin"))
    assert response.status_code == 409 and response.json()["code"] == code and response.json()["extra"] == {"status": "IN_PROGRESS"}
    assert set(response.json()) == {"detail", "code", "extra"}


def test_without_migration_007_the_route_fails_closed(client, sdb):
    parked(sdb)
    sdb.script("fleet_callback_requeue", pg_error("PGRST202", "Could not find the function"))
    response = client.post(URL, json=BODY, headers=auth("admin"))
    assert response.status_code == 503 and response.json()["code"] == "MIGRATION_REQUIRED"
    assert "secret table detail" not in response.text


# ===================================================================== approve: source key vs staff (the rule itself is SQL)
def request_row(sdb, **kw):
    row = {"id": str(uuid.uuid4()), "public_id": "DR-5001", "source_type": "CITIZEN_COMPLAINT", "source_id": "c-1", **kw}
    sdb.rows("fleet_collection_requests").append(row)
    return row


def test_a_key_and_staff_call_the_same_function_with_their_own_actor_kind(client, sdb):
    request_row(sdb)
    answer = {"ok": False, "code": "STALE_RECOMMENDATION", "message": "x", "extra": {"current_version": 4}}
    sdb.script("fleet_approve_quoted", answer)
    by_key = client.post("/api/dispatch/requests/DR-5001/approve", json={"truck_id": "TR-002", "recommendation_version": 1}, headers=key(M3_KEY))
    assert by_key.status_code == 409 and by_key.json()["code"] == "STALE_RECOMMENDATION" and by_key.json()["extra"] == {"current_version": 4}
    sent = sdb.last("fleet_approve_quoted")
    assert sent["p_actor_kind"] == "INTEGRATION" and sent["p_actor"] is None and sent["p_truck_code"] == "TR-002" and sent["p_expected_version"] == 1

    client.post("/api/dispatch/requests/DR-5001/approve", json={"truck_id": "TR-002"}, headers=auth("admin"))
    sent = sdb.last("fleet_approve_quoted")
    assert sent["p_actor_kind"] == "USER" and sent["p_actor"] == sdb.tokens["admin"] and sent["p_truck_code"] == "TR-002"
    assert sent["p_expected_version"] is None, "an administrator needs no version to pick an explicit truck"


# ===================================================================== truck-code format
@pytest.mark.parametrize("bad", ["-AB", "--", "-1-2", "A", "a1", "TR 1", "A" * 21, "TR_1", "TR.1"])
def test_a_truck_code_must_start_with_a_letter_or_digit(client, sdb, bad):
    response = client.post("/api/fleet/trucks", headers=auth("admin"), json={"truck_id": bad, "registration": "KA-01-1000", "max_capacity_kg": 800})
    assert response.status_code == 422 and sdb.calls == []
    with pytest.raises(ValidationError):
        TypeAdapter(TruckCode).validate_python(bad)


@pytest.mark.parametrize("good", ["TR-001", "DM-001", "A1", "9-9", "ZMA-3F2A1B", "A" * 20, "TR--1", "TR-"])
def test_ordinary_truck_codes_are_still_accepted(good):
    assert TypeAdapter(TruckCode).validate_python(good) == good


def test_python_and_sql_use_the_same_truck_code_rule():
    sql = re.search(r"check \(truck_code ~ '([^']+)'\)", MIGRATION_007).group(1)
    assert sql == TruckCode.__metadata__[0].metadata[0].pattern == r"^[A-Z0-9][A-Z0-9-]{1,19}$"
    assert re.search(r"truck_code !~ '([^']+)'", MIGRATION_007).group(1) == sql           # the pre-flight checks the same rule


# ===================================================================== static contract with migration 007
def test_the_new_rpc_wrapper_matches_the_sql_signature_and_its_codes_have_statuses():
    from tests.fleet_helpers import sql_signatures
    assert sql_signatures()["fleet_callback_requeue"] == rpc.PARAMS["fleet_callback_requeue"]
    codes = set(re.findall(r"fleet_fail\('([A-Z_]+)'", MIGRATION_007))
    assert codes and codes <= set(rpc.CODE_STATUS), sorted(codes - set(rpc.CODE_STATUS))


def test_007_is_backend_only_re_runnable_and_has_no_dynamic_sql_or_security_definer():
    body = re.sub(r"--.*", "", MIGRATION_007)
    assert "security definer" not in body.lower() and "execute '" not in body.lower()
    assert body.lower().count("execute format(") == 2                                      # the same two privilege statements as 003/004/006
    assert "p.proname like 'fleet\\_%'" in MIGRATION_007 and "to service_role" in MIGRATION_007 and "from public, anon, authenticated" in MIGRATION_007
    assert "create or replace function public.fleet_approve_quoted(" in MIGRATION_007       # the ONLY earlier function it replaces
    others = re.findall(r"create or replace function public\.(\w+)", MIGRATION_007)
    assert others == ["fleet_approve_quoted"], others
    for name in re.findall(r"^create (?:function|trigger) (?:public\.)?(\w+)", MIGRATION_007, flags=re.M):
        assert re.search(rf"drop (?:function|trigger) if exists (?:public\.)?{name}\b", MIGRATION_007), f"{name} must be dropped first (re-runnable)"
