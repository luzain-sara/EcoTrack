"""A Supabase-client look-alike over a REAL PostgreSQL connection, for tests that need real concurrency.

WHAT THIS IS
  The backend only talks to the database through supabase-py's query builder (`db.table(x).select().eq()...execute()`). The in-memory fakes used by
  the normal tests run every request one after another inside one process, so they cannot show a race. This adapter implements the SAME builder
  methods the smart-bin and Member 3 code uses, but runs real SQL on a real PostgreSQL server, with ONE CONNECTION PER THREAD in autocommit mode
  (each statement is its own transaction, as in PostgREST). The REAL backend code (routers, ingestion, cycles, alerts, rate limits) runs on top
  of it unchanged. Unique indexes, check constraints, triggers and row locking are therefore the database's own.

WHAT THIS IS NOT
  * It is not PostgREST: the HTTP layer between the backend and Postgres is replaced by this translation (filters become parameterised SQL, rows come
    back as JSON so timestamps are ISO strings like PostgREST returns). Behaviour that only PostgREST has (its URL parsing, row-level security via
    JWT roles, schema cache) is NOT exercised. The service role bypasses RLS in the real deployment, and so does this connection (it is the owner).
  * It is not Supabase: no hosted project, no network, no shared data. It refuses any DSN that is not a loopback address.

SAFETY: connect() only accepts 127.0.0.1 / localhost / ::1.
"""
import re
import threading
from types import SimpleNamespace
from urllib.parse import urlparse

import psycopg
from postgrest.exceptions import APIError
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

_IDENT = re.compile(r"^[a-z_][a-z0-9_]*$")
_LOOPBACK = {"127.0.0.1", "localhost", "::1"}


def assert_loopback(dsn: str) -> None:
    host = urlparse(dsn).hostname
    if host not in _LOOPBACK:
        raise RuntimeError(f"refusing to connect to {host!r}: the real-PostgreSQL tests only ever use a throwaway server on this machine")


def _ident(name: str) -> str:
    if not _IDENT.match(name):
        raise ValueError(f"unsafe identifier {name!r}")
    return f'"{name}"'


def _columns(spec: str) -> str:
    spec = (spec or "*").strip()
    return "*" if spec == "*" else ", ".join(_ident(c.strip()) for c in spec.split(","))


def _value(v):
    return Jsonb(v) if isinstance(v, (dict, list)) else v


def _api_error(error: psycopg.Error) -> APIError:
    diag = getattr(error, "diag", None)
    return APIError({"message": (diag.message_primary if diag and diag.message_primary else str(error)), "code": getattr(error, "sqlstate", None) or "",
                     "details": (diag.message_detail or "") if diag else "", "hint": ""})


class PgDatabase:
    """Drop-in for the object `get_db()` returns (only `.table()` is provided; auth and storage are not needed for what is tested here)."""

    def __init__(self, dsn: str):
        assert_loopback(dsn)
        self.dsn = dsn
        self._local = threading.local()
        self._all: list = []
        self._guard = threading.Lock()
        self.statements = 0

    def connection(self):
        conn = getattr(self._local, "conn", None)
        if conn is None or conn.closed:
            conn = psycopg.connect(self.dsn, autocommit=True, row_factory=dict_row)
            self._local.conn = conn
            with self._guard:
                self._all.append(conn)
        return conn

    def close(self):
        with self._guard:
            for conn in self._all:
                try:
                    conn.close()
                except Exception:       # noqa: BLE001 - closing a connection must never hide a test result
                    pass
            self._all.clear()
        self._local = threading.local()

    def table(self, name: str):
        return PgQuery(self, name)

    def rows(self, name: str, where: str = "true", params=()):
        """Test helper (not part of the builder): all rows of a table as dicts."""
        with self.connection().cursor() as cur:
            cur.execute(f"select to_jsonb(t) as j from public.{_ident(name)} t where {where}", params)
            return [r["j"] for r in cur.fetchall()]

    def scalar(self, sql: str, params=()):
        with self.connection().cursor() as cur:
            cur.execute(sql, params)
            row = cur.fetchone()
            return next(iter(row.values())) if row else None

    def execute(self, sql: str, params=()):
        with self.connection().cursor() as cur:
            cur.execute(sql, params)


class PgQuery:
    def __init__(self, db: PgDatabase, table: str):
        self.db, self.table_name = db, table
        self.action, self.columns, self.count, self.payload = "select", "*", None, None
        self.where: list[str] = []
        self.params: list = []
        self.orders: list[str] = []
        self.limit_n, self.offset_n = None, 0

    # ---- verbs
    def select(self, columns="*", count=None):
        self.action, self.columns, self.count = "select", columns, count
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

    # ---- filters
    def _add(self, column, op, value):
        self.where.append(f"{_ident(column)} {op} %s")
        self.params.append(value)
        return self

    def eq(self, column, value):
        return self._add(column, "=", value)

    def neq(self, column, value):
        return self._add(column, "<>", value)

    def gt(self, column, value):
        return self._add(column, ">", value)

    def gte(self, column, value):
        return self._add(column, ">=", value)

    def lt(self, column, value):
        return self._add(column, "<", value)

    def lte(self, column, value):
        return self._add(column, "<=", value)

    def ilike(self, column, pattern):
        return self._add(column, "ilike", pattern)

    def in_(self, column, values):
        self.where.append(f"{_ident(column)} = any(%s)")
        self.params.append(list(values))
        return self

    def is_(self, column, value):
        word = {"null": "null", "true": "true", "false": "false"}[str(value).lower()]
        self.where.append(f"{_ident(column)} is {word}")
        return self

    def order(self, column, desc=False):
        self.orders.append(f"{_ident(column)} {'desc' if desc else 'asc'}")
        return self

    def limit(self, n):
        self.limit_n = int(n)
        return self

    def range(self, start, end):
        self.offset_n, self.limit_n = int(start), int(end) - int(start) + 1
        return self

    # ---- run
    def _where_sql(self):
        return (" where " + " and ".join(self.where)) if self.where else ""

    def execute(self):
        table = f"public.{_ident(self.table_name)}"
        conn = self.db.connection()
        self.db.statements += 1
        try:
            with conn.cursor() as cur:
                if self.action == "select":
                    sql = f"select to_jsonb(t) as j from (select {_columns(self.columns)} from {table}{self._where_sql()}"
                    if self.orders:
                        sql += " order by " + ", ".join(self.orders)
                    if self.limit_n is not None:
                        sql += f" limit {self.limit_n} offset {self.offset_n}"
                    cur.execute(sql + ") t", self.params)
                    data = [r["j"] for r in cur.fetchall()]
                    total = None
                    if self.count == "exact":
                        cur.execute(f"select count(*) as n from {table}{self._where_sql()}", self.params)
                        total = cur.fetchone()["n"]
                    return SimpleNamespace(data=data, count=total)
                if self.action == "insert":
                    rows = self.payload if isinstance(self.payload, list) else [self.payload]
                    out = []
                    for row in rows:
                        keys = list(row)
                        sql = f"insert into {table} ({', '.join(_ident(k) for k in keys)}) values ({', '.join(['%s'] * len(keys))}) returning to_jsonb({table}.*) as j"
                        cur.execute(sql, [_value(row[k]) for k in keys])
                        out.append(cur.fetchone()["j"])
                    return SimpleNamespace(data=out, count=None)
                if self.action == "update":
                    keys = list(self.payload)
                    sets = ", ".join(f"{_ident(k)} = %s" for k in keys)
                    cur.execute(f"update {table} set {sets}{self._where_sql()} returning to_jsonb({table}.*) as j", [_value(self.payload[k]) for k in keys] + self.params)
                    return SimpleNamespace(data=[r["j"] for r in cur.fetchall()], count=None)
                if self.action == "delete":
                    cur.execute(f"delete from {table}{self._where_sql()} returning to_jsonb({table}.*) as j", self.params)
                    return SimpleNamespace(data=[r["j"] for r in cur.fetchall()], count=None)
        except psycopg.Error as error:
            raise _api_error(error) from error
        raise ValueError(self.action)
