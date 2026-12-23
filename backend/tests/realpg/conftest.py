"""Shared by every real-PostgreSQL test module (identical on the Member 1 and Member 3 branches).

EVERYTHING in this folder is skipped unless REALPG_DSN is set (by supabase/tests/realpg/run.mjs) and psycopg is installed, so the normal `pytest` run is
unaffected, and nothing here can ever reach a hosted project: the adapter refuses any host that is not a loopback address."""
import os

import pytest

DSN = os.environ.get("REALPG_DSN")


@pytest.fixture(scope="session")
def pg_dsn():
    if not DSN:
        pytest.skip("REALPG_DSN is not set: run `node run.mjs` in supabase/tests/realpg (it starts a throwaway local PostgreSQL)")
    pytest.importorskip("psycopg", reason='pip install "psycopg[binary]" to run the real-PostgreSQL tests')
    from tests.realpg.pg_adapter import assert_loopback
    assert_loopback(DSN)
    return DSN
