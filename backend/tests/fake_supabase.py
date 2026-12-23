"""A small in-memory stand-in for the parts of the Supabase client we use.

It lets the API tests run with no database. It does NOT test SQL, constraints or
Row Level Security - those are checked by supabase/tests against real Postgres.
"""
import itertools
import uuid
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from supabase_auth.errors import AuthApiError


class FakeDatabase:
    def __init__(self):
        self.tables: dict[str, list[dict]] = {}
        self.tokens: dict[str, str] = {}
        self.emails: dict[str, str] = {}
        self.files: dict[tuple[str, str], bytes] = {}
        self._serial = itertools.count(1)
        self._clock = datetime.now(timezone.utc) - timedelta(minutes=1)
        self.auth = _Auth(self)
        self.storage = _Storage(self)

    def table(self, name):
        return _Query(self, name)

    def rows(self, name):
        return self.tables.setdefault(name, [])

    def now(self):
        self._clock += timedelta(milliseconds=1)
        return self._clock.isoformat()

    def add_user(self, token, *, role="citizen", officer=False, name="Test User"):
        user_id = str(uuid.uuid4())
        self.tokens[token] = user_id
        self.emails[user_id] = f"{token}@example.com"
        self.rows("profiles").append({
            "id": user_id, "full_name": name, "phone": "9999999999", "ward": None,
            "role": role, "is_incident_officer": officer, "created_at": self.now(),
        })
        return user_id

    def defaults(self, table):
        number = next(self._serial)
        row = {"id": str(uuid.uuid4()), "created_at": self.now()}
        if table in {"complaint_history", "incident_history", "audit_logs"}:
            row["id"] = number
        if table == "complaints":
            row |= {"tracking_id": f"BLR-CMP-{1000 + number}", "status": "SUBMITTED", "priority": "MEDIUM",
                    "updated_at": row["created_at"], "bin_id": None, "area": None, "duplicate_of": None,
                    "dispatch_request_id": None, "assigned_truck_info": None, "assigned_at": None,
                    # migration 005 columns (the fake behaves like a database where it is applied)
                    "dispatch_meta": None, "dispatch_cancel_status": None, "dispatch_cancel_attempts": 0,
                    "dispatch_cancel_error": None, "dispatch_cancelled_at": None}
        if table == "incidents":
            row |= {"tracking_id": f"BLR-INC-{100 + number}", "status": "SUBMITTED",
                    "updated_at": row["created_at"], "evidence_path": None}
        if table == "police_referrals":
            row |= {"reference_number": f"SIM-REF-2026-{number:04d}", "status": "INITIATED"}
        if table == "notifications":
            row["is_read"] = False
        return row


class _Auth:
    def __init__(self, db):
        self.db = db

    def get_user(self, token):
        if token not in self.db.tokens:
            raise AuthApiError("invalid token", 401, "bad_jwt")
        user_id = self.db.tokens[token]
        return SimpleNamespace(user=SimpleNamespace(id=user_id, email=self.db.emails[user_id]))


class _Storage:
    def __init__(self, db):
        self.db = db

    def from_(self, bucket):
        files = self.db.files
        return SimpleNamespace(
            upload=lambda path, data, options=None: files.__setitem__((bucket, path), data),
            remove=lambda paths: [files.pop((bucket, p), None) for p in paths],
            create_signed_url=lambda path, seconds: {"signedURL": f"https://fake.local/{bucket}/{path}?token=x"},
        )


class _Query:
    def __init__(self, db, table):
        self.db, self.table_name = db, table
        self.filters, self.orders = [], []
        self.action, self.payload = "select", None
        self.columns, self.want_count = "*", False
        self.window = None

    def select(self, columns="*", count=None):
        self.columns, self.want_count = columns, count == "exact"
        return self

    def insert(self, payload):
        self.action, self.payload = "insert", payload
        return self

    def update(self, payload):
        self.action, self.payload = "update", payload
        return self

    def delete(self):
        self.action = "delete"
        return self

    def _filter(self, test):
        self.filters.append(test)
        return self

    def eq(self, column, value):
        return self._filter(lambda row: row.get(column) == value)

    def is_(self, column, value):
        """PostgREST `is`: only the null form is used (`.is_(col, "null")`)."""
        assert value == "null", "the fake only supports is_(column, 'null')"
        return self._filter(lambda row: row.get(column) is None)

    def in_(self, column, values):
        allowed = set(values)
        return self._filter(lambda row: row.get(column) in allowed)

    def gte(self, column, value):
        return self._filter(lambda row: row.get(column) >= value)

    def lt(self, column, value):
        return self._filter(lambda row: row.get(column) < value)

    def ilike(self, column, pattern):
        needle = pattern.strip("%").lower()
        return self._filter(lambda row: needle in (row.get(column) or "").lower())

    def order(self, column, desc=False):
        self.orders.append((column, desc))
        return self

    def limit(self, size):
        self.window = (0, size)
        return self

    def range(self, start, end):
        self.window = (start, end - start + 1)
        return self

    def execute(self):
        rows = self.db.rows(self.table_name)
        if self.action == "insert":
            row = {**self.db.defaults(self.table_name), **self.payload}
            rows.append(row)
            return SimpleNamespace(data=[deepcopy(row)], count=None)

        matched = [row for row in rows if all(test(row) for test in self.filters)]
        if self.action == "delete":
            for row in matched:
                rows.remove(row)
            return SimpleNamespace(data=deepcopy(matched), count=None)
        if self.action == "update":
            for row in matched:
                row.update(self.payload)
            return SimpleNamespace(data=deepcopy(matched), count=None)

        for column, desc in reversed(self.orders):
            matched.sort(key=lambda row: row[column], reverse=desc)
        total = len(matched)
        if self.window:
            start, size = self.window
            matched = matched[start:start + size]
        matched = deepcopy(matched)
        if "citizen:profiles" in self.columns:
            for row in matched:
                row["citizen"] = next(
                    (p for p in self.db.rows("profiles") if p["id"] == row["citizen_id"]), None)
        return SimpleNamespace(data=matched, count=total if self.want_count else None)
