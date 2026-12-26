"""The hourly complaint / incident limit under simultaneous requests (Member 3).

The routers count first (a cheap early refusal), then insert. Requests that arrive together can all pass that count, so the routers count AGAIN
after the insert and withdraw the row that went over (app/services/rate_limit.py). These tests make the race happen DETERMINISTICALLY: a hook stores a competing submission of the same citizen
in the gap between the count and the insert, exactly what a parallel request does.
Real parallel connections are tested in tests/realpg/test_rate_limit_concurrency.py (opt-in)."""
import pytest

from app.config import get_settings
from app.services import rate_limit
from tests import fake_supabase
from tests.conftest import PNG, auth, complaint_form, submit_complaint, submit_incident

FORM_FILE = {"image": ("photo.png", PNG, "image/png")}


def race_before_insert(db, table, make_rows):
    """Run `make_rows(db)` once, just before the next insert into `table`: the requests that passed the count at the same time and got there first."""
    original = db.table

    def table_(name):
        query = original(name)
        if name == table and make_rows is not None:
            insert = query.insert

            def hooked(payload):
                db.table = original                      # one time only
                for row in make_rows(db):
                    fake_supabase._Query(db, table).insert(row).execute()
                return insert(payload)
            query.insert = hooked
        return query
    db.table = table_


def competing_complaints(user, n):
    return lambda db: [{"citizen_id": db.tokens[user], "category": "ROAD_DUMPING", "description": "a parallel request", "address": "x road",
                        "latitude": 12.97, "longitude": 77.64, "priority": "MEDIUM"} for _ in range(n)]


def competing_incidents(user, n):
    return lambda db: [{"reporter_id": db.tokens[user], "category": "SUSPICIOUS_OBJECT", "description": "a parallel request", "address": "x road",
                        "latitude": 12.97, "longitude": 77.59, "immediate_danger": False} for _ in range(n)]


def mine(db, table, column, who="asha"):
    return [r for r in db.rows(table) if r[column] == db.tokens[who]]


# ================================================================ complaints
def test_the_boundary_is_unchanged_exactly_the_limit_is_allowed_and_one_more_is_refused(client, db, monkeypatch):
    monkeypatch.setattr(get_settings(), "complaints_per_hour", 3)
    for _ in range(3):
        submit_complaint(client)
    assert client.post("/api/complaints", headers=auth("asha"), data=complaint_form()).status_code == 429
    assert len(mine(db, "complaints", "citizen_id")) == 3


def test_a_request_that_lost_the_race_is_refused_and_its_row_withdrawn(client, db, monkeypatch):
    monkeypatch.setattr(get_settings(), "complaints_per_hour", 3)
    submit_complaint(client)
    submit_complaint(client)                                              # 2 of 3 used; the count at the start of the next request sees 2
    race_before_insert(db, "complaints", competing_complaints("asha", 1))   # ... but a parallel request stored the third one meanwhile
    announced = len(db.rows("notifications"))
    response = client.post("/api/complaints", headers=auth("asha"), data=complaint_form(), files=FORM_FILE)
    assert response.status_code == 429
    assert len(mine(db, "complaints", "citizen_id")) == 3, "the limit was exceeded"
    assert not db.files, "the uploaded photo of the refused submission was left behind"
    assert len(db.rows("notifications")) == announced, "a refused submission was announced"


def test_nothing_else_is_written_for_a_withdrawn_complaint(client, db, monkeypatch):
    monkeypatch.setattr(get_settings(), "complaints_per_hour", 1)
    race_before_insert(db, "complaints", competing_complaints("asha", 1))
    history, notes, images = len(db.rows("complaint_history")), len(db.rows("notifications")), len(db.rows("complaint_images"))
    assert client.post("/api/complaints", headers=auth("asha"), data=complaint_form(), files=FORM_FILE).status_code == 429
    assert (len(db.rows("complaint_history")), len(db.rows("notifications")), len(db.rows("complaint_images"))) == (history, notes, images)


def test_only_the_racing_citizens_own_rows_count(client, db, monkeypatch):
    monkeypatch.setattr(get_settings(), "complaints_per_hour", 2)
    submit_complaint(client, "bala")
    submit_complaint(client, "bala")                                       # bala is at the limit; asha must be unaffected
    race_before_insert(db, "complaints", competing_complaints("bala", 3))
    assert client.post("/api/complaints", headers=auth("asha"), data=complaint_form()).status_code == 201
    assert len(mine(db, "complaints", "citizen_id", "asha")) == 1


def test_a_burst_of_competitors_can_never_leave_more_than_the_limit(client, db, monkeypatch):
    monkeypatch.setattr(get_settings(), "complaints_per_hour", 4)
    race_before_insert(db, "complaints", competing_complaints("asha", 9))
    assert client.post("/api/complaints", headers=auth("asha"), data=complaint_form()).status_code == 429
    # the nine competitors are rows that other (here: simulated) requests stored; each would withdraw itself on its own count. The request under test
    # removed ONLY its own row:
    assert len(mine(db, "complaints", "citizen_id")) == 9


def test_if_the_recount_fails_the_stored_complaint_is_kept_not_refused(client, db, monkeypatch):
    monkeypatch.setattr(get_settings(), "complaints_per_hour", 1)
    race_before_insert(db, "complaints", competing_complaints("asha", 1))
    monkeypatch.setattr(rate_limit, "one_hour_ago", lambda: (_ for _ in ()).throw(RuntimeError("database hiccup")))
    response = client.post("/api/complaints", headers=auth("asha"), data=complaint_form())
    assert response.status_code == 201 and len(mine(db, "complaints", "citizen_id")) == 2          # exceeded by one, but never a refusal for a stored report


def test_if_the_withdrawal_fails_the_stored_complaint_is_kept_not_refused(client, db, monkeypatch):
    monkeypatch.setattr(get_settings(), "complaints_per_hour", 1)
    race_before_insert(db, "complaints", competing_complaints("asha", 1))
    monkeypatch.setattr(fake_supabase._Query, "delete", lambda self: (_ for _ in ()).throw(RuntimeError("database hiccup")))
    response = client.post("/api/complaints", headers=auth("asha"), data=complaint_form(), files=FORM_FILE)
    assert response.status_code == 201 and len(db.files) == 1, "the report exists, so its photo and its acknowledgement must too"


def test_the_withdrawn_row_is_not_counted_against_the_next_attempt(client, db, monkeypatch):
    monkeypatch.setattr(get_settings(), "complaints_per_hour", 2)
    submit_complaint(client)
    race_before_insert(db, "complaints", competing_complaints("asha", 1))
    assert client.post("/api/complaints", headers=auth("asha"), data=complaint_form()).status_code == 429
    assert len(mine(db, "complaints", "citizen_id")) == 2
    assert client.post("/api/complaints", headers=auth("asha"), data=complaint_form()).status_code == 429      # genuinely at the limit now (2 of 2)


# ================================================================ incidents
def test_incident_boundary_is_unchanged(client, db, monkeypatch):
    monkeypatch.setattr(get_settings(), "incidents_per_hour", 2)
    submit_incident(client)
    submit_incident(client)
    assert client.post("/api/incidents", headers=auth("asha"), data={"category": "SUSPICIOUS_OBJECT", "description": "Unattended sealed box near the bins",
                                                                     "address": "Market Road", "latitude": "12.97", "longitude": "77.59"}).status_code == 429


def test_an_incident_that_lost_the_race_is_refused_with_its_evidence_removed(client, db, monkeypatch):
    monkeypatch.setattr(get_settings(), "incidents_per_hour", 2)
    submit_incident(client)
    race_before_insert(db, "incidents", competing_incidents("asha", 1))
    history, notes = len(db.rows("incident_history")), len(db.rows("notifications"))
    form = {"category": "SUSPICIOUS_OBJECT", "description": "Unattended sealed box near the bins", "address": "Market Road", "latitude": "12.97", "longitude": "77.59"}
    response = client.post("/api/incidents", headers=auth("asha"), data=form, files={"evidence": ("e.png", PNG, "image/png")})
    assert response.status_code == 429 and "112" in response.json()["detail"]
    assert len(mine(db, "incidents", "reporter_id")) == 2 and not db.files
    assert (len(db.rows("incident_history")), len(db.rows("notifications"))) == (history, notes), "no history, audit or officer alert for a refused report"


def test_an_incident_is_kept_when_the_withdrawal_fails(client, db, monkeypatch):
    monkeypatch.setattr(get_settings(), "incidents_per_hour", 1)
    race_before_insert(db, "incidents", competing_incidents("asha", 1))
    monkeypatch.setattr(fake_supabase._Query, "delete", lambda self: (_ for _ in ()).throw(RuntimeError("database hiccup")))
    form = {"category": "SUSPICIOUS_OBJECT", "description": "Unattended sealed box near the bins", "address": "Market Road", "latitude": "12.97", "longitude": "77.59"}
    assert client.post("/api/incidents", headers=auth("asha"), data=form).status_code == 201


# ================================================================ the helper on its own
def test_exceeded_after_insert_counts_strictly_more_than_the_limit(db):
    user = db.tokens["asha"]
    for n in range(3):
        db.table("complaints").insert({"citizen_id": user}).execute()
    assert rate_limit.exceeded_after_insert(db, "complaints", "citizen_id", user, 3) is False       # 3 rows, limit 3: the third was allowed
    assert rate_limit.exceeded_after_insert(db, "complaints", "citizen_id", user, 2) is True
    assert rate_limit.exceeded_after_insert(db, "complaints", "citizen_id", db.tokens["bala"], 0) is False
