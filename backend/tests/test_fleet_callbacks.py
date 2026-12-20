"""Phase 3 callback delivery: bounded retries, compare-and-clear, strict payload, no secrets in logs."""
import logging
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.fleet.integration.member3 import build_collection_status
from app.fleet.services import callbacks
from app.fleet.services.callbacks import backoff_seconds, classify, configured_sender, deliver_pending
from app.fleet.settings import FleetSettings
from app.schemas import CollectionStatusUpdate            # Member 3's REAL model (read-only import)
from tests.fleet_helpers import ScriptedDatabase

NOW = datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc)


def settings(**kw):
    return FleetSettings(_env_file=None, collection_status_url="http://m3.invalid/api/integrations/collection-status", **kw)


def queued(db, pending="IN_PROGRESS", attempts=0, public_id="DR-5001", age_s=3600):
    row = {"id": str(uuid.uuid4()), "public_id": public_id, "source_id": "11111111-1111-4111-8111-111111111111",
           "callback_pending": pending, "callback_attempts": attempts, "updated_at": (NOW - timedelta(seconds=age_s)).isoformat()}
    db.rows("fleet_collection_requests").append(row)
    return row


class Recorder:
    """A fake Member 3 endpoint: records payloads and answers with scripted statuses."""
    def __init__(self, *statuses):
        self.statuses, self.payloads = list(statuses), []

    def __call__(self, payload):
        self.payloads.append(payload)
        status = self.statuses.pop(0) if self.statuses else 200
        if isinstance(status, Exception):
            raise status
        return status


@pytest.fixture
def db():
    d = ScriptedDatabase()
    d.script("fleet_ack_callback", {"ok": True, "updated": True})
    d.script("fleet_callback_giveup", {"ok": True, "updated": True})
    return d


def acks(db):
    return [(p["p_sent"], p["p_delivered"]) for n, p in db.calls if n == "fleet_ack_callback"]


# ----------------------------------------------------------------------------- classification and backoff
@pytest.mark.parametrize("status,outcome", [(200, "DELIVERED"), (204, "DELIVERED"), (409, "RETRY"), (401, "RETRY"), (503, "RETRY"),
                                            (500, "RETRY"), (429, "RETRY"), (404, "PERMANENT"), (422, "PERMANENT"), (400, "PERMANENT"),
                                            (403, "PERMANENT")])
def test_http_status_classification(status, outcome):
    assert classify(status) == outcome


def test_409_is_retryable_never_delivered():
    assert classify(409) == "RETRY"


def test_backoff_grows_and_is_capped():
    assert [backoff_seconds(n) for n in (0, 1, 2, 3, 10)] == [5, 10, 20, 40, 300]


# ----------------------------------------------------------------------------- delivery
def test_delivered_callback_is_acknowledged_by_compare_and_clear(db):
    row = queued(db, "COLLECTED")
    send = Recorder(200)
    result = deliver_pending(db, send, settings(), now=NOW)
    assert result["delivered"] == 1 and acks(db) == [("COLLECTED", True)]
    assert db.last("fleet_ack_callback")["p_sent"] == "COLLECTED" and db.last("fleet_ack_callback")["p_request"] == row["id"]
    assert send.payloads == [{"source_id": row["source_id"], "request_id": "DR-5001", "status": "COLLECTED",
                              "notes": "The waste has been collected."}]


@pytest.mark.parametrize("pending", ["IN_PROGRESS", "COLLECTED"])
def test_payload_is_exactly_what_member_3s_real_model_accepts(db, pending):
    queued(db, pending)
    send = Recorder()
    deliver_pending(db, send, settings(), now=NOW)
    model = CollectionStatusUpdate.model_validate(send.payloads[0])      # extra="forbid": any extra key would raise
    assert model.status == pending and set(send.payloads[0]) == {"source_id", "request_id", "status", "notes"}


def test_409_counts_an_attempt_and_the_state_stays_queued(db):
    queued(db, "IN_PROGRESS")
    result = deliver_pending(db, Recorder(409), settings(), now=NOW)
    assert result["retry"] == 1 and result["delivered"] == 0 and acks(db) == [("IN_PROGRESS", False)]


@pytest.mark.parametrize("failure", [TimeoutError("slow"), ConnectionError("refused"), 500, 503, 401])
def test_failures_are_retried_not_dropped(db, failure):
    queued(db)
    result = deliver_pending(db, Recorder(failure), settings(), now=NOW)
    assert result["retry"] == 1 and acks(db) == [("IN_PROGRESS", False)]
    assert not [n for n, _ in db.calls if n == "fleet_callback_giveup"]


@pytest.mark.parametrize("status", [404, 422])
def test_a_rejection_that_can_never_succeed_is_parked_at_once(db, status, caplog):
    queued(db)
    with caplog.at_level(logging.ERROR, logger="fleet.callbacks"):
        result = deliver_pending(db, Recorder(status), settings(), now=NOW)
    assert result["parked"] == 1 and not acks(db)
    assert db.last("fleet_callback_giveup")["p_sent"] == "IN_PROGRESS"
    assert "contract bug" in caplog.text


def test_attempts_are_bounded(db):
    queued(db, attempts=7)                                            # one more allowed (max 8): it fails -> parked
    result = deliver_pending(db, Recorder(503), settings(callback_max_attempts=8), now=NOW)
    assert result["retry"] == 1 and result["parked"] == 1 and db.last("fleet_callback_giveup")["p_code"] == "MAX_ATTEMPTS"
    assert acks(db) == [], "the last failure parks in ONE call: no separate count first (a requeue could slip in between)"


def test_an_earlier_failure_is_counted_not_parked(db):
    queued(db, attempts=6)
    result = deliver_pending(db, Recorder(503), settings(callback_max_attempts=8), now=NOW)
    assert result["retry"] == 1 and result["parked"] == 0 and acks(db) == [("IN_PROGRESS", False)]
    assert not [n for n, _ in db.calls if n == "fleet_callback_giveup"]


def test_parked_rows_are_never_picked_up_again(db):
    queued(db, attempts=1000)
    send = Recorder()
    assert deliver_pending(db, send, settings(), now=NOW)["attempted"] == 0 and send.payloads == []


def test_backoff_is_respected_until_forced(db):
    queued(db, attempts=2, age_s=5)                                   # needs 20 s, only 5 s have passed
    send = Recorder()
    assert deliver_pending(db, send, settings(), now=NOW)["attempted"] == 0
    assert deliver_pending(db, send, settings(), now=NOW, ignore_backoff=True)["attempted"] == 1


def test_the_latest_state_is_what_is_sent(db):
    """COLLECTED overwrote IN_PROGRESS in the database: only COLLECTED is ever sent for this request."""
    queued(db, "COLLECTED")
    send = Recorder()
    deliver_pending(db, send, settings(), now=NOW)
    assert [p["status"] for p in send.payloads] == ["COLLECTED"]


def test_each_request_is_sent_independently_and_ordering_is_oldest_first(db):
    queued(db, "IN_PROGRESS", public_id="DR-1", age_s=900)
    queued(db, "COLLECTED", public_id="DR-2", age_s=100)
    send = Recorder(503, 200)
    result = deliver_pending(db, send, settings(), now=NOW)
    assert [p["request_id"] for p in send.payloads] == ["DR-1", "DR-2"]
    assert (result["retry"], result["delivered"]) == (1, 1)            # one failure never blocks the others


def test_empty_url_disables_delivery_and_loses_nothing(db):
    queued(db)
    assert configured_sender(FleetSettings(_env_file=None, collection_status_url=""), "key") is None
    assert deliver_pending(db, None, FleetSettings(_env_file=None)) == {"configured": False, "attempted": 0, "delivered": 0, "retry": 0, "parked": 0}
    assert db.calls == []


def test_the_integration_key_is_sent_as_a_header_and_never_logged(monkeypatch, caplog):
    seen = {}

    class R:
        status_code = 200

    def fake_post(url, json=None, headers=None, timeout=None):
        seen.update(url=url, headers=headers, timeout=timeout)
        return R()

    monkeypatch.setattr(callbacks.httpx, "post", fake_post)
    with caplog.at_level(logging.DEBUG):
        send = configured_sender(settings(), "SECRET-VALUE-123")
        assert send({"x": 1}) == 200
    assert seen["headers"] == {"X-Integration-Key": "SECRET-VALUE-123"} and seen["timeout"] == 5.0
    assert "SECRET-VALUE-123" not in caplog.text


def test_templated_notes_never_carry_driver_text_or_truck_details():
    for status in ("IN_PROGRESS", "COLLECTED"):
        body = build_collection_status("s", "DR-1", status)
        assert body["notes"] in ("Collection is in progress.", "The waste has been collected.")
    with pytest.raises(ValueError):
        build_collection_status("s", "DR-1", "CANCELLED")


def test_background_delivery_is_a_noop_unless_configured(monkeypatch):
    from app.fleet.settings import get_fleet_settings
    monkeypatch.setattr(get_fleet_settings(), "collection_status_url", "")
    callbacks.deliver_in_background()          # must not touch the database (no get_db override => would fail)
