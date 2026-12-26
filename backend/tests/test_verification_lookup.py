"""What counts as a usable fleet record for a collection callback, and how long we wait for it (2026-12-25).

Parsing: a record with any malformed or self-contradicting field is refused (409, retried); nothing changes. Lookup: ONE attempt per callback
delivery, 3 s to connect, a hard 10 s overall, shown here against real local sockets (with shortened limits where the test would be slow).
"""
import json
import socket
import ssl
import threading
import time

import httpx
import pytest

from app.main import app
from app.services.dispatch import (DispatchError, HttpDispatchClient, fleet_record_problems, get_dispatch_client, interpret_fleet_status)
from tests.test_completion_verification import STATES, Tampered, complaint_in, resolved_once, snapshot
from tests.test_dispatch_flow import assigned, callback, row, status_of

FLAT = ("truck_id", "assignment_status")
DONE = {"status": "COMPLETED", "truck_id": "TR-002"}


@pytest.fixture
def fleet():
    fake = Tampered()
    app.dependency_overrides[get_dispatch_client] = lambda: fake
    return fake


# ---------------------------------------------------------------- malformed or contradictory records
BAD = [
    ({"assignment": "COMPLETED"}, ()), ({"assignment": []}, ()), ({"assignment": True}, ()), ({"assignment": None}, ()),
    ({"assignment": {"status": 5, "truck_id": "TR-002"}}, ()), ({"assignment": {"status": "INVALID", "truck_id": "TR-002"}}, ()),
    ({"assignment": {"status": "COMPLETED", "truck_id": "TR-002\n"}}, FLAT), ({"assignment": {"status": "COMPLETED", "truck_id": 2}}, ()),
    ({"assignment": {"status": "COMPLETED", "truck_id": "TR-003"}}, ()),            # another truck than the flat one
    ({"assignment": {"status": "ARRIVED", "truck_id": "TR-002"}}, ()),              # another status than the flat one
    ({"assignment": {"status": None, "truck_id": "TR-002"}}, ()),
    ({"assignment": DONE, "truck_id": None}, ()), ({"assignment": DONE, "assignment_status": None}, ()),
    ({"assignment_status": ""}, ()), ({"assignment_status": "completed"}, ()), ({"assignment_status": "COMPLETED\n"}, ()),
    ({"assignment_status": 1}, ()),
    *[({"truck_id": value}, ()) for value in (" TR-002", "TR-002 ", "tr-002", "TR_002", "-TR-002", "T", "T" * 21, 2, ["TR-002"], "")],
    *[({"cancelled_at": value}, ()) for value in (True, False, 0, "", "yesterday", {}, "2026-13-01T00:00:00Z", "2026-12-20T10:00:00",
                                                  "2026-12-20", "2026-12-20T10:00:00Z\n")],
]


@pytest.mark.parametrize("change, drop", BAD)
def test_a_malformed_or_contradictory_record_is_refused_and_changes_nothing(client, db, fleet, change, drop):
    cid = assigned(client)
    fleet.collect(row(db, cid)["dispatch_request_id"])
    fleet.change, fleet.drop = change, drop
    before, stored = snapshot(db, cid), dict(row(db, cid))
    response = callback(client, db, cid, "COLLECTED", notes="done")
    assert response.status_code == 409 and response.json()["code"] == "FLEET_STATUS_UNAVAILABLE", response.text
    assert snapshot(db, cid) == before
    assert (row(db, cid)["dispatch_request_id"], row(db, cid)["assigned_truck_id"]) == (stored["dispatch_request_id"], stored["assigned_truck_id"])
    fleet.change, fleet.drop = {}, ()                            # the retry, once the record is sound
    assert callback(client, db, cid, "COLLECTED").status_code == 200 and status_of(db, cid) == "RESOLVED"


@pytest.mark.parametrize("state", STATES)
@pytest.mark.parametrize("change, drop", [
    ({}, ()),                                                    # canonical flat record (what Member 2 sends)
    ({"cancelled_at": None}, ()),
    ({"assignment": DONE}, FLAT),                                # legacy: nested only
    ({"assignment": DONE}, ()),                                  # told twice, identically
    ({"assignment": DONE}, ("truck_id",)),                       # each field from wherever it is
    ({"assignment": {"status": "COMPLETED"}}, ()),
])
def test_supported_record_shapes_still_resolve_once(client, db, fleet, state, change, drop):
    cid = complaint_in(client, db, fleet, state)
    fleet.collect(row(db, cid)["dispatch_request_id"])
    fleet.change, fleet.drop = change, drop
    for _ in range(2):                                           # a repeated delivery is acknowledged
        assert callback(client, db, cid, "COLLECTED").status_code == 200
    resolved_once(db, cid)


@pytest.mark.parametrize("change, drop", [({}, FLAT), ({"assignment": None, "truck_id": None, "assignment_status": None}, ())])
def test_a_record_that_names_no_assignment_does_not_resolve(client, db, fleet, change, drop):
    cid = assigned(client)
    fleet.collect(row(db, cid)["dispatch_request_id"])
    fleet.change, fleet.drop = change, drop
    before = snapshot(db, cid)
    assert callback(client, db, cid, "COLLECTED").status_code == 409 and snapshot(db, cid) == before


def test_parser_keeps_sound_values_and_names_the_bad_fields():
    for stamp in ("2026-12-20T10:00:00Z", "2026-12-20T10:00:00+00:00", "2026-12-20T10:00:00.123456+05:30"):
        assert fleet_record_problems({"cancelled_at": stamp}) == [] and interpret_fleet_status({"cancelled_at": stamp})["cancelled_at"] == stamp
    assert fleet_record_problems({"assignment": None, "truck_id": None, "assignment_status": None}) == []
    assert fleet_record_problems({"assignment_status": "INVALID", "assignment": DONE}) == ["assignment_status"]
    assert interpret_fleet_status({"assignment_status": "INVALID", "assignment": DONE})["assignment_status"] is None
    assert fleet_record_problems({"truck_id": "TR-002", "assignment": {"truck_id": "TR-003"}}) == ["truck_id"]
    junk = {"assignment": "x", "assignment_status": "EN_ROUTE", "truck_id": "TR-002"}
    assert fleet_record_problems(junk) == ["assignment"] and interpret_fleet_status(junk)["underway"] is True
    assert fleet_record_problems(None) == ["body"]


# ---------------------------------------------------------------- the bounded lookup
@pytest.fixture(scope="module")
def network_tls_context():
    # Same verified SSL configuration as HTTPX. Prepare it outside the deliberately
    # sub-second network tests; Windows certificate loading is synchronous work.
    from httpx._config import create_ssl_context
    started = time.monotonic()
    context = create_ssl_context()
    assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname
    return context, time.monotonic() - started


@pytest.fixture
def prepared_network_tls(monkeypatch, network_tls_context, record_property):
    context, elapsed = network_tls_context
    record_property("tls_preparation_seconds", elapsed)
    original = httpx.AsyncClient
    def real_client(*args, **kwargs):
        assert "verify" not in kwargs
        started = time.monotonic()
        client = original(*args, verify=context, **kwargs)
        record_property("prepared_client_seconds", time.monotonic() - started)
        return client
    # Real AsyncClient, real transport, real sockets and real clocks. No method or
    # deadline is replaced; unscaled production-policy tests below do not use this fixture.
    monkeypatch.setattr(httpx, "AsyncClient", real_client)


class Server:
    """A real listening socket: `mode` is ok | silent | slow_headers | slow_body."""

    def __init__(self, mode="ok", body=None):
        self.mode, self.body, self.connections, self.stop = mode, body or {}, 0, threading.Event()
        self.socket = socket.create_server(("127.0.0.1", 0))
        self.url = f"http://127.0.0.1:{self.socket.getsockname()[1]}"
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
        while not self.stop.is_set():
            try:
                connection, _ = self.socket.accept()
            except OSError:
                return
            self.connections += 1
            threading.Thread(target=self._serve, args=(connection,), daemon=True).start()

    def _serve(self, connection):
        with connection:
            try:
                connection.recv(65536)
                payload = json.dumps(self.body).encode()
                head = f"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {len(payload)}\r\nConnection: close\r\n\r\n".encode()
                if self.mode == "ok":
                    connection.sendall(head + payload)
                elif self.mode == "silent":
                    self.stop.wait(30)
                else:
                    if self.mode == "slow_body":
                        connection.sendall(head)
                    for byte in (head if self.mode == "slow_headers" else payload + b" " * 100):
                        if self.stop.wait(0.2):                  # each chunk arrives well inside any per-read timeout
                            return
                        connection.sendall(bytes([byte]))
            except OSError:
                pass

    def close(self):
        self.stop.set()
        self.socket.close()


@pytest.fixture
def server():
    made = []
    yield lambda *args, **kwargs: made.append(Server(*args, **kwargs)) or made[-1]
    for one in made:
        one.close()


def lookup(url, deadline=1.0, connect=0.5):
    fleet_client = HttpDispatchClient(url, "key")
    fleet_client.verification_deadline, fleet_client.verification_connect_timeout = deadline, connect
    return fleet_client


def timed_failure(fleet_client):
    started = time.monotonic()
    with pytest.raises(DispatchError) as caught:
        fleet_client.get_status_for_verification("DR-1")
    return caught.value, time.monotonic() - started


def test_the_shipped_policy():
    fleet_client = HttpDispatchClient("http://fleet", "key")
    assert (fleet_client.verification_connect_timeout, fleet_client.verification_deadline) == (3.0, 10.0)
    assert fleet_client.timeout == httpx.Timeout(15, connect=5.0)                  # every other call is as it was


@pytest.mark.parametrize("mode", ["silent", "slow_headers", "slow_body"])
def test_the_overall_deadline_is_enforced(server, mode, prepared_network_tls):
    fake = server(mode, {"status": "COLLECTED"})
    error, took = timed_failure(lookup(fake.url))
    assert (error.kind, error.retryable, error.uncertain) == ("TIMEOUT", True, False)
    assert 0.9 <= took < 2.0, took
    assert fake.connections == 1


def test_a_hung_name_lookup_is_cut_off_by_the_connect_timeout_and_by_the_deadline(monkeypatch, prepared_network_tls):
    real = socket.getaddrinfo
    for connect, deadline in ((0.5, 5.0), (5.0, 0.5)):
        entered, release, finished = threading.Event(), threading.Event(), threading.Event()
        def blocked_dns(host, *args, **kwargs):
            if host not in ("fleet.invalid", b"fleet.invalid"):
                return real(host, *args, **kwargs)
            entered.set()
            try:
                assert release.wait(5), "DNS fixture was not released"
                raise socket.gaierror(socket.EAI_NONAME, "controlled resolver released")
            finally:
                finished.set()
        monkeypatch.setattr(socket, "getaddrinfo", blocked_dns)
        try:
            error, took = timed_failure(lookup("http://fleet.invalid", deadline=deadline, connect=connect))
            assert entered.is_set() and not finished.is_set()
            assert error.kind == "TIMEOUT" and 0.4 <= took < 1.5, took
        finally:
            release.set()
            assert finished.wait(1), "resolver worker did not stop"


def test_a_sound_answer_is_returned(server, prepared_network_tls):
    fake = server("ok", {"status": "COLLECTED"})
    assert lookup(fake.url).get_status_for_verification("DR-1") == {"status": "COLLECTED"} and fake.connections == 1


def test_only_the_verification_read_gives_up_after_one_attempt():
    calls = []

    def refuse(request):
        calls.append(request.method)
        raise httpx.ConnectError("refused", request=request)

    fleet_client = HttpDispatchClient("http://fleet", "key", http=httpx.Client(transport=httpx.MockTransport(refuse)))
    for call, attempts in ((lambda: fleet_client.get_status_for_verification("DR-1"), 1), (lambda: fleet_client.get_status("DR-1"), 2),
                           (lambda: fleet_client.cancel("DR-1", "x"), 2), (lambda: fleet_client.approve("DR-1"), 2)):
        calls.clear()
        with pytest.raises(DispatchError) as caught:
            call()
        assert caught.value.kind == "NETWORK" and len(calls) == attempts


@pytest.mark.parametrize("state", STATES)
def test_an_expired_lookup_changes_nothing_and_the_redelivery_resolves(client, db, fleet, server, state, prepared_network_tls):
    cid = complaint_in(client, db, fleet, state)
    rid = row(db, cid)["dispatch_request_id"]
    fake = server("slow_body", {"request_id": rid, "source": "CITIZEN_COMPLAINT", "source_id": cid, "status": "COLLECTED",
                                "truck_id": "TR-002", "assignment_status": "COMPLETED", "cancelled_at": None,
                                "open_follow_ups": 0, "cancelled_follow_ups": 0})
    app.dependency_overrides[get_dispatch_client] = lambda: lookup(fake.url)
    before = snapshot(db, cid)
    response = callback(client, db, cid, "COLLECTED", notes="done")
    assert response.status_code == 409 and response.json()["code"] == "FLEET_STATUS_UNAVAILABLE", response.text
    assert snapshot(db, cid) == before and fake.connections == 1
    time.sleep(1.0)                                              # nothing arrives late and gets applied
    assert snapshot(db, cid) == before
    fake.mode = "ok"
    assert callback(client, db, cid, "COLLECTED").status_code == 200 and fake.connections == 2
    resolved_once(db, cid)


def test_the_truck_refresh_of_an_in_progress_report_uses_the_same_bound(client, db, fleet, server, prepared_network_tls):
    cid = assigned(client)
    fake = server("silent")
    app.dependency_overrides[get_dispatch_client] = lambda: lookup(fake.url)
    started = time.monotonic()
    assert callback(client, db, cid, "IN_PROGRESS").status_code == 200           # as before: the refresh is best effort
    assert time.monotonic() - started < 2.5 and fake.connections == 1


def test_unscaled_production_policy_returns_a_real_answer_including_ssl_setup(server, record_property):
    fake = server("ok", {"status": "COLLECTED"})
    dispatcher = HttpDispatchClient(fake.url, "key")
    started = time.monotonic()
    assert dispatcher.get_status_for_verification("DR-1") == {"status": "COLLECTED"}
    took = time.monotonic() - started
    record_property("production_healthy_seconds", took)
    assert took < 10 and fake.connections == 1
    assert (dispatcher.verification_connect_timeout, dispatcher.verification_deadline) == (3, 10)


def test_unscaled_production_deadline_cancels_a_real_trickling_body(server, record_property):
    fake = server("slow_body", {"status": "COLLECTED", "padding": "x" * 200})
    dispatcher = HttpDispatchClient(fake.url, "key")
    error, took = timed_failure(dispatcher)
    record_property("production_deadline_seconds", took)
    assert (error.kind, error.retryable, error.uncertain) == ("TIMEOUT", True, False)
    assert 9.9 <= took < 11, took
    assert fake.connections == 1
