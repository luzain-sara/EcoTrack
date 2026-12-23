"""Test support for the fleet API tests (Member 2). NOT a database test.

`ScriptedDatabase` extends Member 3's in-memory FakeDatabase with:
  * `.in_()` on queries (PostgREST `in` filter), and
  * `.rpc()` which returns scripted jsonb results AND verifies the call against migrations 003/004/006/007:
    the function must exist and the parameter names must match its SQL signature exactly.
So every API test also checks the Python<->SQL contract. It does NOT execute SQL: the SQL itself
is covered by supabase/tests/fleet_ops.test.mjs on a real Postgres engine (PGlite).
"""
import re
from pathlib import Path
from types import SimpleNamespace

from postgrest.exceptions import APIError

from tests.fake_supabase import FakeDatabase, _Query

MIGRATIONS = Path(__file__).resolve().parents[2] / "supabase" / "migrations"
MIGRATION = MIGRATIONS / "003_member2_fleet_operations.sql"
MIGRATION_004 = MIGRATIONS / "004_member2_dispatch_engine.sql"
MIGRATION_006 = MIGRATIONS / "006_member2_cancel_guard.sql"
MIGRATION_007 = MIGRATIONS / "007_member2_quote_guard_and_callback_recovery.sql"
MIGRATION_010 = MIGRATIONS / "010_member2_smart_bin_request_identity.sql"


def sql_signatures() -> dict[str, tuple[str, ...]]:
    """{function: (param names)} parsed from `create function public.fleet_x(...)` in migrations 003/004/006/007."""
    text = "\n".join(m.read_text(encoding="utf8") for m in (MIGRATION, MIGRATION_004, MIGRATION_006, MIGRATION_007))
    out = {}
    for name, args in re.findall(r"create function public\.(fleet_\w+)\((.*?)\)\s*returns", text, flags=re.S):
        if not args.strip() or " " not in args.strip().split(",")[0] and "." in args:
            continue
        names = tuple(a.strip().split()[0] for a in re.split(r",\s*(?![^()]*\))", args) if a.strip())
        out[name] = names
    return out


class Seq(list):
    """Scripted results returned one per call (a plain list is returned as-is, e.g. query rows)."""


class _InQuery(_Query):
    def in_(self, column, values):
        allowed = set(values)
        return self._filter(lambda row: row.get(column) in allowed)


class ScriptedDatabase(FakeDatabase):
    def __init__(self):
        super().__init__()
        self.calls: list[tuple[str, dict]] = []
        self.results: dict[str, object] = {}
        self.signatures = sql_signatures()

    def table(self, name):
        return _InQuery(self, name)

    def script(self, function: str, result):
        """result: a dict or list (returned), a Seq (one item per call), an Exception (raised)
        or a callable(params)."""
        self.results[function] = result

    def last(self, function: str) -> dict:
        return [p for n, p in self.calls if n == function][-1]

    def rpc(self, name, params):
        assert name in self.signatures or name == "fleet_check_invariants", f"{name} does not exist in migrations 003/004/006/007"
        if name in self.signatures:
            assert tuple(params) == self.signatures[name], (
                f"{name}: parameter names {tuple(params)} do not match SQL {self.signatures[name]}")
        self.calls.append((name, params))

        def execute():
            result = self.results.get(name, {"ok": True})
            if isinstance(result, Seq):
                result = result.pop(0)
            if callable(result):
                result = result(params)
            if isinstance(result, Exception):
                raise result
            return SimpleNamespace(data=result)
        return SimpleNamespace(execute=execute)


def pg_error(code: str, message: str = "boom") -> APIError:
    return APIError({"code": code, "message": message, "details": "secret table detail", "hint": None})


def ok_truck(code="TR-001", **kw):
    return {"truck_id": code, "registration": "KA-01-1000", "status": "ACTIVE", "max_capacity_kg": 500,
            "current_load_kg": 100, "reserved_kg": 0, "available_capacity_kg": 400, "waste_types": ["GENERAL"],
            "home_area": None, "driver_id": None, "last_lat": None, "last_lon": None, "last_gps_at": None,
            "last_gps_source": None, **kw}
