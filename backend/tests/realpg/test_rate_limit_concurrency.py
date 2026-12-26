"""Complaint and incident hourly limits under REAL concurrency (Member 3): one citizen, many simultaneous submissions, each on its own database connection.

STUBBED here, on purpose: Supabase Auth (a token -> user table; the users and profiles are real rows) and Supabase Storage (an in-memory bucket).
REAL here: the routers, the rate-limit code and every statement on the database."""
import threading
import os
import time
import uuid
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.services import rate_limit
from tests.realpg.support import simultaneously

THREADS, ROUNDS, LIMIT = 12, 8, 3
CLEAN = ("complaints", "incidents", "notifications", "audit_logs")


class PortalDatabase:
    """PgDatabase plus the two things the portal routers also ask the client for: auth.get_user() and storage.from_()."""

    def __init__(self, dsn):
        from tests.realpg.pg_adapter import PgDatabase
        self.pg = PgDatabase(dsn)
        self.files, self._lock, self.tokens = {}, threading.Lock(), {}
        self.auth = SimpleNamespace(get_user=self._get_user)
        self.storage = SimpleNamespace(from_=self._bucket)

    def __getattr__(self, name):                     # table(), rows(), scalar(), execute(), close() ...
        return getattr(self.pg, name)

    def _get_user(self, token):
        from supabase_auth.errors import AuthApiError
        if token not in self.tokens:
            raise AuthApiError("invalid token", 401, "bad_jwt")
        return SimpleNamespace(user=SimpleNamespace(id=self.tokens[token], email=f"{token}@example.test"))

    def _bucket(self, name):
        def upload(path, data, options=None):
            with self._lock:
                self.files[(name, path)] = data

        def remove(paths):
            with self._lock:
                for p in paths:
                    self.files.pop((name, p), None)
        return SimpleNamespace(upload=upload, remove=remove, create_signed_url=lambda p, s: {"signedURL": f"https://fake.local/{name}/{p}"})

    def add_citizen(self, token):
        user_id = str(uuid.uuid4())
        self.execute("insert into auth.users (id, email) values (%s, %s)", (user_id, f"{token}@example.test"))        # the real sign-up trigger creates the profile
        self.tokens[token] = user_id
        return user_id


@pytest.fixture
def portal(pg_dsn, monkeypatch):
    from app.db import get_db
    from app.main import app
    db = PortalDatabase(pg_dsn)
    db.execute("truncate public.complaints, public.incidents, public.notifications, public.audit_logs restart identity cascade")
    db.execute("delete from auth.users")
    db.add_citizen("asha")
    db.add_citizen("bala")
    settings = get_settings()
    monkeypatch.setattr(settings, "complaints_per_hour", LIMIT)
    monkeypatch.setattr(settings, "incidents_per_hour", LIMIT)
    monkeypatch.setattr(settings, "dispatch_api_url", "")
    monkeypatch.setattr(settings, "bin_api_url", "")
    app.dependency_overrides[get_db] = lambda: db
    yield db
    app.dependency_overrides.clear()
    db.pg.close()


COMPLAINT = {"category": "ROAD_DUMPING", "description": "Large pile of garbage on the footpath", "address": "12th Main Road", "latitude": "12.9719", "longitude": "77.6412"}
INCIDENT = {"category": "SUSPICIOUS_OBJECT", "description": "Unattended sealed box near the bins", "address": "Market Road", "latitude": "12.97", "longitude": "77.59"}
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64


def submit(path, form, who, files_name):
    def call():
        from app.main import app
        response = TestClient(app, raise_server_exceptions=False).post(
            path, headers={"Authorization": f"Bearer {who}"}, data=form, files={files_name: ("p.png", PNG, "image/png")})
        return response.status_code
    return call


def burst(path, form, who, files_name, n=THREADS):
    return simultaneously([submit(path, form, who, files_name) for _ in range(n)])


def stored(db, table, column, who):
    return db.pg.scalar(f"select count(*) as n from public.{table} where {column} = %s", (db.tokens[who],))


def check_consistency(db, results, table, column, history_table, history_fk, who="asha"):
    """Every request answered 201 has its row, its history and its acknowledgement; every refused one left nothing behind (rows, files, history)."""
    created, refused = results.count(201), results.count(429)
    assert created + refused == len(results), f"unexpected statuses: {sorted(set(results))}"
    assert stored(db, table, column, who) == created, "rows stored != requests answered 201"
    assert db.pg.scalar(f"select count(*) as n from public.{history_table} h join public.{table} t on t.id = h.{history_fk}") == created
    assert db.pg.scalar(f"select count(*) as n from public.{history_table} h where not exists (select 1 from public.{table} t where t.id = h.{history_fk})") == 0, "history of a withdrawn row"
    return created


class CountInsertRace:
    """Test-adapter coordination only: every early count finishes before any insert;
    every insert commits before any recount. SQL and production routes stay real."""
    def __init__(self, portal, monkeypatch):
        self.portal, self.patch = portal, monkeypatch.context()
        self.lock, self.local = threading.Lock(), threading.local()
        self.counts, self.inserts, self.recounts, self.errors = [], [], [], []
        self.committed = None
        self.first = threading.Barrier(THREADS)
        self.second = threading.Barrier(THREADS, action=self.capture_committed)
        self.fault = os.environ.get("ECOTRACK_TEST_RACE_FAULT", "")
        assert self.fault in ("", "transport", "sql", "setup")
        self.injected = False

    def capture_committed(self):
        self.committed = self.portal.pg.scalar("select count(*) from public.complaints")
        assert self.committed == THREADS, self.committed

    def __enter__(self):
        from tests.realpg.pg_adapter import PgQuery
        patch = self.patch.__enter__()
        original = PgQuery.execute
        def execute(query):
            if query.db is not self.portal.pg or query.table_name != "complaints":
                return original(query)
            counted = query.action == "select" and query.count == "exact"
            early = counted and not getattr(self.local, "counted", False)
            inserted = query.action == "insert"
            try:
                if inserted or (early and self.fault == "setup"):
                    with self.lock:
                        inject = bool(self.fault) and not self.injected
                        if inject:
                            self.injected = True
                    if inject:
                        if self.fault == "sql":
                            self.portal.pg.execute("select 1 / 0")
                        elif self.fault == "transport":
                            raise ConnectionError("injected transport failure")
                        else:
                            raise RuntimeError("injected setup failure")
                if counted and not early:
                    with self.lock:
                        self.recounts.append(time.monotonic())
                started = time.monotonic()
                result = original(query)
                if early:
                    self.local.counted = True
                    with self.lock:
                        self.counts.append((query.db.connection().info.backend_pid, result.count, time.monotonic()))
                    self.first.wait(timeout=10)
                elif inserted:
                    with self.lock:
                        self.inserts.append((started, time.monotonic()))
                    self.second.wait(timeout=10)
                return result
            except BaseException as error:
                with self.lock:
                    state = getattr(error, "sqlstate", None)
                    self.errors.append(type(error).__name__ + (":" + state if state else ""))
                self.first.abort()
                self.second.abort()
                raise
        patch.setattr(PgQuery, "execute", execute)
        return self

    def __exit__(self, *args):
        self.first.abort()
        self.second.abort()
        return self.patch.__exit__(*args)

    def assert_overlap(self, *, corrected):
        assert not self.errors, f"race coordination errors (never defect evidence): {self.errors}"
        assert len(self.counts) == len(self.inserts) == THREADS
        assert len({pid for pid, _, _ in self.counts}) == THREADS, "sessions did not overlap"
        assert all(count == 0 for _, count, _ in self.counts)
        assert max(ended for _, _, ended in self.counts) <= min(started for started, _ in self.inserts)
        assert self.committed == THREADS, "not all inserts were visible together"
        if corrected:
            assert len(self.recounts) == THREADS
            assert min(self.recounts) >= max(ended for _, ended in self.inserts)
        else:
            assert not self.recounts


def test_control__without_the_recount_a_burst_stores_more_than_the_limit(portal, monkeypatch, capsys):
    """The old behaviour on a real database. If this ever stops exceeding the limit the control proves nothing (and the tests below need rethinking)."""
    monkeypatch.setattr(rate_limit, "exceeded_after_insert", lambda *a, **k: False)
    seen = []
    for _ in range(ROUNDS):
        portal.execute("truncate public.complaints restart identity cascade")
        portal.files.clear()
        with CountInsertRace(portal, monkeypatch) as race:
            results = burst("/api/complaints", COMPLAINT, "asha", "image")
        race.assert_overlap(corrected=False)
        assert results == [201] * THREADS, f"unrelated request failure: {results}"
        created = check_consistency(portal, results, "complaints", "citizen_id", "complaint_history", "complaint_id")
        assert created == THREADS and len(portal.files) == created
        seen.append(stored(portal, "complaints", "citizen_id", "asha"))
    most = max(seen)
    with capsys.disabled():
        print(f"\n[measured] CONTROL (old behaviour): limit={LIMIT}, {THREADS} simultaneous requests: stored per round = {seen}")
        print(f"[coordinated] {ROUNDS} rounds: {THREADS} distinct PostgreSQL sessions counted zero before inserts; all {THREADS} inserts committed together")
    assert most > LIMIT, f"never exceeded the limit of {LIMIT} (most stored: {most}); the race did not happen"


def test_complaints_never_exceed_the_limit_and_every_acknowledged_one_is_complete(portal, capsys, monkeypatch):
    measured = {}
    # Natural scheduling first (the original coverage), then the forced worst-case interleaving used by the negative control.
    for schedule in ("natural", "coordinated"):
        counts = measured[schedule] = []
        for _ in range(ROUNDS):
            portal.pg.close()        # one connection per worker thread stays open: release them, or two sets of rounds exceed max_connections
            portal.execute("truncate public.complaints restart identity cascade")
            portal.files.clear()
            if schedule == "coordinated":
                with CountInsertRace(portal, monkeypatch) as race:
                    results = burst("/api/complaints", COMPLAINT, "asha", "image")
                race.assert_overlap(corrected=True)
            else:
                results = burst("/api/complaints", COMPLAINT, "asha", "image")
            created = check_consistency(portal, results, "complaints", "citizen_id", "complaint_history", "complaint_id")
            assert created <= LIMIT, f"{created} complaints stored with a limit of {LIMIT} ({schedule})"
            assert len(portal.files) == created, "a refused submission left its photo behind (or an accepted one lost it)"
            counts.append(created)
    with capsys.disabled():
        for schedule, counts in measured.items():
            print(f"\n[measured] complaints ({schedule}): limit={LIMIT}, {THREADS} simultaneous requests, {ROUNDS} rounds: stored per round = {counts} (never above the limit)")


def test_incident_reports_never_exceed_the_limit_and_every_acknowledged_one_is_complete(portal, capsys):
    counts = []
    for _ in range(ROUNDS):
        portal.execute("truncate public.incidents restart identity cascade")
        portal.files.clear()
        results = burst("/api/incidents", INCIDENT, "asha", "evidence")
        created = check_consistency(portal, results, "incidents", "reporter_id", "incident_history", "incident_id")
        assert created <= LIMIT, f"{created} incident reports stored with a limit of {LIMIT}"
        assert len(portal.files) == created, "a refused report left its evidence behind"
        counts.append(created)
    with capsys.disabled():
        print(f"\n[measured] incidents: limit={LIMIT}, {THREADS} simultaneous requests, {ROUNDS} rounds: stored per round = {counts} (never above the limit)")


def test_a_second_citizen_is_not_affected_by_the_first_ones_burst(portal):
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(burst, "/api/complaints", COMPLAINT, "asha", "image")
        second = pool.submit(burst, "/api/complaints", COMPLAINT, "bala", "image", 2)
        first.result()
        second_results = second.result()
    assert second_results == [201, 201], "bala's two submissions were refused because of asha's burst"
    assert stored(portal, "complaints", "citizen_id", "bala") == 2
    assert stored(portal, "complaints", "citizen_id", "asha") <= LIMIT


def test_the_limit_still_applies_normally_one_request_at_a_time(portal):
    codes = [submit("/api/complaints", COMPLAINT, "asha", "image")() for _ in range(LIMIT + 2)]
    assert codes == [201] * LIMIT + [429] * 2
    assert stored(portal, "complaints", "citizen_id", "asha") == LIMIT
