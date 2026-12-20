"""The adapter to Member 2: how every kind of failure is classified, what is safe to show, and that
keys never leak. Uses httpx.MockTransport (MOCK of their service; their real routes are exercised in
tests/integration_member2)."""
import json
import logging

import httpx
import pytest

from app.services.dispatch import (AUTH, BUSINESS, CONTRACT, NETWORK, TIMEOUT, UPSTREAM, DispatchError,
                                   HttpDispatchClient, MockDispatchClient, interpret_recommendation)

DISPATCH_KEY = "dispatch-secret-key-123"
CALLBACK_KEY = "callback-secret-key-456"


def client_for(handler, key=DISPATCH_KEY):
    return HttpDispatchClient("https://fleet.invalid/", key, timeout=3,
                              http=httpx.Client(transport=httpx.MockTransport(handler)))


def reply(status, body):
    return lambda request: httpx.Response(status, json=body)


def failure_of(call) -> DispatchError:
    with pytest.raises(DispatchError) as caught:
        call()
    return caught.value


# ---------------------------------------------------------------- business errors keep their meaning
@pytest.mark.parametrize("code,fragment", [
    ("INSUFFICIENT_CAPACITY", "enough free capacity"),
    ("TRUCK_NOT_ELIGIBLE", "can no longer take this job"),
    ("STALE_RECOMMENDATION", "changed after you opened"),
    ("NO_RECOMMENDATION", "no recommended truck"),
    ("ALREADY_ASSIGNED", "already assigned this request to a different truck"),
    ("REQUEST_ALREADY_COLLECTED", "already collected"),
])
def test_business_refusals_are_preserved_not_flattened_to_502(code, fragment):
    error = failure_of(lambda: client_for(reply(409, {"detail": "x", "code": code})).approve("DR-1"))
    assert (error.kind, error.code, error.http_status) == (BUSINESS, code, 409)
    assert fragment in error.message
    assert error.body()["code"] == code and error.body()["detail"] == error.message


def test_capacity_numbers_from_extra_reach_the_officer():
    body = {"detail": "Truck TR-001 has 50 kg free", "code": "INSUFFICIENT_CAPACITY",
            "extra": {"available_kg": 50, "required_kg": 180, "secret": "do not show"}}
    error = failure_of(lambda: client_for(reply(409, body)).approve("DR-1"))
    assert "needs 180 kg, 50 kg free" in error.message
    assert error.extra == {"available_kg": 50, "required_kg": 180}          # whitelist: 'secret' is dropped
    assert error.invalidates_recommendation and not error.retryable


def test_busy_signals_are_retryable_and_keep_the_recommendation():
    error = failure_of(lambda: client_for(reply(409, {"detail": "busy", "code": "TRY_AGAIN"})).approve("DR-1"))
    assert error.retryable and not error.invalidates_recommendation


def test_an_unknown_business_code_shows_their_sentence_cleaned_and_truncated():
    body = {"detail": "Line one\x00\x1b[31m\n\n" + "x" * 500, "code": "SOMETHING_NEW"}
    error = failure_of(lambda: client_for(reply(409, body)).approve("DR-1"))
    assert error.kind == BUSINESS and error.code == "SOMETHING_NEW"
    assert "\x00" not in error.message and "\n" not in error.message and len(error.message) <= 200


def test_a_code_that_does_not_look_like_a_code_is_not_trusted():
    error = failure_of(lambda: client_for(reply(409, {"detail": "boom", "code": "<script>alert(1)</script>"})).approve("DR-1"))
    assert error.kind == CONTRACT and "script" not in json.dumps(error.body())


# ---------------------------------------------------------------- failures that are not business errors
def test_server_errors_are_upstream_uncertain_for_writes_and_never_echo_their_text():
    body = {"detail": "psycopg2.OperationalError: password=hunter2 host=db.internal", "code": "DATABASE_ERROR"}
    error = failure_of(lambda: client_for(reply(503, body)).approve("DR-1"))
    assert (error.kind, error.http_status, error.uncertain, error.retryable) == (UPSTREAM, 502, True, True)
    assert "hunter2" not in json.dumps(error.body()) and "psycopg2" not in json.dumps(error.body())
    assert "may or may not have gone through" in error.message


def test_a_read_is_never_reported_as_uncertain():
    error = failure_of(lambda: client_for(reply(500, {})).get_status("DR-1"))
    assert error.kind == UPSTREAM and error.uncertain is False


def test_read_timeout_is_a_504_with_an_uncertain_outcome_and_is_not_auto_retried():
    calls = []

    def handler(request):
        calls.append(request)
        raise httpx.ReadTimeout("slow", request=request)

    error = failure_of(lambda: client_for(handler).cancel("DR-1", "r"))
    assert (error.kind, error.code, error.http_status) == (TIMEOUT, "DISPATCH_TIMEOUT", 504)
    assert error.uncertain and error.retryable
    assert len(calls) == 1                      # a slow answer is not repeated behind the officer's back


def test_connection_failure_is_retried_once_then_reported_as_unreachable():
    calls = []

    def handler(request):
        calls.append(1)
        raise httpx.ConnectError("refused", request=request)

    error = failure_of(lambda: client_for(handler).approve("DR-1"))
    assert (error.kind, error.code, error.http_status) == (NETWORK, "DISPATCH_UNREACHABLE", 502)
    assert error.uncertain is False and error.retryable        # it never reached them
    assert len(calls) == 2


def test_one_dropped_connection_is_absorbed_by_the_automatic_retry():
    state = {"n": 0}

    def handler(request):
        state["n"] += 1
        if state["n"] == 1:
            raise httpx.ConnectTimeout("no route", request=request)
        return httpx.Response(200, json={"request_id": "DR-1", "status": "ASSIGNED"})

    assert client_for(handler).approve("DR-1")["status"] == "ASSIGNED"
    assert state["n"] == 2


def test_a_connection_dropped_after_sending_is_uncertain():
    def handler(request):
        raise httpx.RemoteProtocolError("server disconnected", request=request)

    error = failure_of(lambda: client_for(handler).cancel("DR-1", "r"))
    assert error.kind == NETWORK and error.uncertain


@pytest.mark.parametrize("response", [
    httpx.Response(200, text="<html>Bad gateway</html>"),
    httpx.Response(200, json=["not", "an", "object"]),
    httpx.Response(200, json=None),
])
def test_a_success_status_with_an_unusable_body_is_an_upstream_failure(response):
    error = failure_of(lambda: client_for(lambda request: response).approve("DR-1"))
    assert error.kind == UPSTREAM and error.uncertain


def test_an_answer_with_no_request_id_is_rejected():
    error = failure_of(lambda: client_for(reply(200, {"status": "OPEN"})).request_recommendation({}))
    assert error.code == "DISPATCH_NO_REQUEST_ID"


# ---------------------------------------------------------------- setup problems are not the officer's
@pytest.mark.parametrize("status,body", [
    (401, {"detail": "Missing or invalid integration key", "code": "INVALID_INTEGRATION_KEY"}),
    (503, {"detail": "No integration key is configured", "code": "NOT_CONFIGURED"}),
    (403, {"detail": "no", "code": "SOURCE_NOT_ALLOWED"}),
])
def test_key_and_setup_problems_are_a_setup_message_without_details(status, body):
    error = failure_of(lambda: client_for(reply(status, body)).approve("DR-1"))
    assert (error.kind, error.code, error.retryable) == (AUTH, "DISPATCH_AUTH_ERROR", False)
    assert "administrator" in error.message


@pytest.mark.parametrize("status,body", [
    (422, {"detail": [{"loc": ["body", "latitude"], "msg": "bad", "type": "x"}]}),     # FastAPI shape: no code
    (400, {"detail": "bad request"}),
    (404, {"detail": "Not Found"}),                                                      # wrong base URL
])
def test_a_request_they_call_invalid_is_a_contract_problem_not_retryable(status, body):
    error = failure_of(lambda: client_for(reply(status, body)).request_recommendation({"x": 1}))
    assert (error.kind, error.code, error.retryable) == (CONTRACT, "DISPATCH_CONTRACT_ERROR", False)


def test_no_key_configured_here_means_nothing_is_sent():
    sent = []
    error = failure_of(lambda: client_for(lambda r: sent.append(r) or httpx.Response(200, json={}), key="").approve("DR-1"))
    assert error.kind == AUTH and sent == []


# ---------------------------------------------------------------- what is sent
def test_every_call_carries_only_the_dispatch_key_and_the_agreed_body():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={"request_id": "DR 5/1", "status": "ASSIGNED"})

    api = client_for(handler)
    api.request_recommendation({"source": "CITIZEN_COMPLAINT", "source_id": "c1", "reference": "R"})
    api.approve("DR 5/1", truck_id="TR-002", recommendation_version=4)
    api.approve("DR 5/1")
    api.cancel("DR 5/1", "Complaint rejected by the municipal officer")
    api.get_status("DR 5/1")
    assert all(r.headers["x-integration-key"] == DISPATCH_KEY for r in seen)
    assert all(CALLBACK_KEY not in str(r.headers) for r in seen)
    paths = [(r.method, r.url.raw_path.decode()) for r in seen]
    assert paths == [("POST", "/api/dispatch/requests"), ("POST", "/api/dispatch/requests/DR%205%2F1/approve"),
                     ("POST", "/api/dispatch/requests/DR%205%2F1/approve"), ("POST", "/api/dispatch/requests/DR%205%2F1/cancel"),
                     ("GET", "/api/dispatch/requests/DR%205%2F1")]
    bodies = [json.loads(r.content) if r.content else None for r in seen]
    assert bodies[1] == {"truck_id": "TR-002", "recommendation_version": 4}
    assert bodies[2] is None                                        # nothing to pin: a body-less approve, as before
    assert bodies[3] == {"reason": "Complaint rejected by the municipal officer"}


def test_keys_and_upstream_secrets_never_reach_logs_or_error_bodies(caplog):
    caplog.set_level(logging.DEBUG)

    def handler(request):
        if request.url.path.endswith("approve"):
            raise httpx.ReadTimeout("slow", request=request)
        return httpx.Response(500, json={"detail": f"internal {DISPATCH_KEY} {CALLBACK_KEY}", "code": "DATABASE_ERROR"})

    api = client_for(handler)
    errors = [failure_of(lambda: api.approve("DR-1")), failure_of(lambda: api.cancel("DR-1", "r"))]
    text = caplog.text + json.dumps([e.body() for e in errors])
    assert DISPATCH_KEY not in text and CALLBACK_KEY not in text
    ours = " ".join(r.getMessage() for r in caplog.records if r.name == "dispatch")
    assert "DR-1" not in ours and "{id}" in ours                    # our own log lines scrub ids from the path


# ---------------------------------------------------------------- reading a recommendation
def test_recommendation_with_a_truck():
    out = interpret_recommendation({"request_id": "DR-9", "status": "PENDING_APPROVAL", "recommendation_version": 3,
                                    "recommended_truck": {"truck_id": "TR-002", "registration": "KA"}})
    assert (out["outcome"], out["version"], out["request_id"]) == ("RECOMMENDED", 3, "DR-9")


def test_an_already_assigned_request_never_yields_a_version_to_send():
    """Member 2 reports version 0 for a request it did not recompute; sending 0 would be refused as stale."""
    out = interpret_recommendation({"request_id": "DR-9", "status": "ASSIGNED", "recommendation_version": 0,
                                    "recommended_truck": {"truck_id": "TR-002"}})
    assert out["outcome"] == "RECOMMENDED" and out["version"] is None and "already shows" in out["message"]


def test_no_eligible_truck_explains_why_in_plain_words():
    out = interpret_recommendation({"request_id": "DR-9", "status": "NO_TRUCK_AVAILABLE", "recommended_truck": None, "rejected": [
        {"truck_id": "TR-001", "reasons": [{"code": "INSUFFICIENT_CAPACITY", "message": "Needs 180 kg but only 50 kg free"}]},
        {"truck_id": "TR-002", "reasons": [{"code": "INSUFFICIENT_CAPACITY", "message": "Needs 180 kg but only 20 kg free"}]},
        {"truck_id": "TR-003", "reasons": [{"code": "TRUCK_NOT_ACTIVE", "message": "In maintenance"}, {"code": "<bad>", "message": "x"}]}]})
    assert out["outcome"] == "NO_TRUCK_AVAILABLE" and out["truck"] is None
    assert "2 trucks with too little free capacity" in out["message"]
    assert "1 truck not on duty" in out["message"]
    assert [r["code"] for r in out["rejected"][2]["reasons"]] == ["TRUCK_NOT_ACTIVE"]       # the malformed code is dropped


def test_no_truck_and_nothing_to_explain_it_with():
    out = interpret_recommendation({"request_id": "DR-9", "status": "NO_TRUCK_AVAILABLE", "recommended_truck": None})
    assert out["outcome"] == "NO_TRUCK_AVAILABLE" and "no trucks to consider" in out["message"]


def test_a_missing_truck_with_another_status_is_an_unavailable_recommendation():
    out = interpret_recommendation({"request_id": "DR-9", "status": "OPEN", "recommended_truck": None})
    assert out["outcome"] == "UNAVAILABLE" and "not produced a truck recommendation" in out["message"]


def test_the_mock_client_supports_the_whole_contract():
    mock = MockDispatchClient()
    assert mock.is_mock and mock.request_recommendation({"reference": "R"})["request_id"] == "MOCK-R"
    assert mock.approve("MOCK-R", truck_id="MOCK-TRK-01", recommendation_version=1)["status"] == "APPROVED"
    assert mock.cancel("MOCK-R", "r")["status"] == "CANCELLED"
    assert mock.get_status("MOCK-R")["request_id"] == "MOCK-R"
