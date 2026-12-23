# Real-PostgreSQL concurrency tests (opt-in)

> This README, the runner, the adapter and the shared fixtures are **byte-identical on the Member 1 and Member 3 branches** so they merge without conflict.
> `test_ingest_concurrency.py` (smart bins) exists on the Member 1 branch, `test_rate_limit_concurrency.py` (complaints and incidents) on the Member 3
> branch; run on one branch, you get that branch's tests.

The normal tests run on in-memory fakes (backend) or on PGlite, a Postgres that has **one connection** (SQL tests). Neither can show what happens when
two requests, or two backend workers, touch the same rows at the same moment. This folder runs the backend's **real code** against a **real PostgreSQL 17
server started on your own machine**, with many threads that each hold their own database connection.

It is **opt-in and separate from `npm test`**: it needs a ~100 MB download once, and a few seconds per run.

## Run it

```
cd supabase/tests/realpg
npm install                      # embedded-postgres (a real PostgreSQL build) and pg
pip install "psycopg[binary]"    # into the same Python the backend tests use (once)
node run.mjs                     # starts the server, applies the migrations, runs the tests, stops and deletes the server
node run.mjs -- -k reading_id    # anything after -- goes to pytest
```

Environment (all optional): `PYTHON` (interpreter; default: `venv`/`.venv` in the repo, else `python`), `REALPG_PORT` (default 54329),
`REALPG_PYLIBS` (an extra folder for Python packages, e.g. where psycopg was installed with `pip install --target`), `REALPG_PROPOSALS=0`
(do not apply the proposal SQL: shows what happens if `BIN_READING_ID_STORAGE` is switched on before the column exists: HTTP 502).

Without `REALPG_DSN` (that is: when you simply run `pytest`) these tests are **skipped**, with the reason printed. Nothing here runs in CI by accident.

## What it does, in order

1. Starts a throwaway PostgreSQL in a temporary folder, listening on **127.0.0.1 only**, with a random one-time password.
2. Applies `supabase_stub.sql` (stand-ins for the Supabase built-ins) and every migration this branch has, in the project's planned order
   (001-004, 006, 007, 005, 008, 009, 011), then the **proposal** `docs/proposals/smart_bin_reading_identity.proposal.sql` (it is a proposal, not a
   migration; it is applied only to this throwaway server).
3. Runs `backend/tests/realpg/` with `REALPG_DSN` pointing at that server. The Python adapter (`pg_adapter.py`) implements the query-builder
   methods the backend uses (`table().select/insert/update/delete/eq/is_/in_/order/range/count`) on psycopg, **one autocommit connection per thread**
   (each statement is its own transaction, like PostgREST). The routers, ingestion, cycles, alerts and rate limits are the real ones, unchanged.
4. Stops the server and deletes its folder, also on Ctrl-C or failure.

## Safety

* It cannot reach Supabase: `run.mjs` removes every `SUPABASE_*` variable from the test process, hands the tests only the loopback DSN, and the
  adapter refuses any host that is not `127.0.0.1`, `localhost` or `::1`. Nothing is read from `.env`, nothing is sent anywhere.
* It never touches another PostgreSQL on your machine: it uses its own port and folder, and stops only the server it started. (If a PostgreSQL
  service already listens on 5432 it is left alone.)
* All data is invented (`IND-001`, `Test bin`, device keys generated on the spot).
* The harness never applies anything to a hosted project, and the proposal SQL is not a migration.

## What is proven: smart bins (`backend/tests/realpg/test_ingest_concurrency.py`, Member 1 branch)

| Test | Proves, with 12 simultaneous requests x 8 rounds |
|---|---|
| identical retries with a `reading_id` | exactly **one** stored, one `201` and eleven `200 duplicate`, no 5xx |
| the same burst without the id (control) | **12 stored**: the defect that exists today without the id, so the control is honest |
| identical retries with a device time | one stored (migration 008's index) |
| same id string on two bins at once | both bins keep their reading (the index is per bin) |
| shuffled device times, level and alarm unchanged | the stored "latest" time never goes backwards (fails if the `last_reading_at` condition in `ingest._apply` is removed: checked) |
| simultaneous threshold crossings | exactly **one** open collection cycle, one request reports `created`, none reports `error` |
| simultaneous level crossings | exactly one OPEN alert per (bin, type); alerts reported opened == alerts that exist |
| the cross-worker device limit | measured, not assumed: see below |

**Device rate limit, measured** (limit 5 a minute, 12 simultaneous readings, in-process limiter off to stand in for several workers; three runs of
8 rounds each): the number stored above the limit per round was 0-3 (means 1.1, 0.2, 0.4). It is a check-then-insert, so requests that pass the check
together all store; the overshoot is bounded by the number in flight and is **not** corrected, because this is an abuse limit, not a billing or
safety limit, and a few extra readings a minute change nothing. The test asserts the bound.

## What is proven: complaints and incidents (`backend/tests/realpg/test_rate_limit_concurrency.py`, Member 3 branch)

The hourly limit (10 complaints, 5 incident reports per citizen) used to be "count, then insert", so simultaneous requests could all pass the count. The
routers now also re-count after the insert and withdraw the row that went over (`backend/app/services/rate_limit.py`, no schema change). Sign-in and file
storage are **stubbed** in this test (a token table and an in-memory bucket); the database, the real routers and the real rate-limit code are not.

| Test | Proves (12 simultaneous requests from one citizen, limit 3, 8 rounds) |
|---|---|
| control: recount switched off | the old behaviour on a real database: **more than the limit are stored** (the defect) |
| complaints with the recount | never more than the limit stored; every `201` has its row, its history and its notification; every `429` left nothing behind |
| incidents with the recount | the same for incident reports, including their evidence file |
| another citizen at the same time | is not affected by the first citizen's burst |

**Measured** (three runs of 8 rounds, limit 3, 12 simultaneous requests): without the recount up to **5** complaints were stored (limit 3) in 11 of 24
rounds; with it the count was **never above 3**, and in about one round in five it was 2 or even 1.

**The price of the fix** (see the test output, "measured"): when many requests race at the edge, *more* of them than strictly necessary can be
refused (each saw the others' rows and withdrew itself), so a burst may store fewer than the limit. A citizen who is refused simply tries again;
sending 12 at the same instant is not normal use. The limit is never exceeded.

## What it does NOT prove

* **PostgREST is not in the loop.** The adapter replaces it, so URL parsing, JWT roles and row-level security (the service role bypasses RLS in
  production) are not exercised, and a translation bug in the adapter would be invisible. The SQL it runs is simple and parameterised.
* It is **threads in one Python process**, not several uvicorn workers or several machines. The database side is identical (separate connections,
  separate transactions); the in-process Python lock of the limiter is deliberately bypassed in the limit test.
* No network latency, no Supabase connection pooler, no hosted-project settings. Supabase Auth and Storage are stubbed in the Member 3 tests.
* Hosted behaviour is still checked by the hosted verification steps (`docs/HOSTED_VERIFICATION_CHECKLIST.md` on the Member 1 branch, `docs/INTEGRATION_GUIDE.md` on the Member 3 branch), which have not been run.

## Troubleshooting

* `port ... in use`: set `REALPG_PORT`. * `psycopg not installed` / tests skipped: `pip install "psycopg[binary]"` or set `REALPG_PYLIBS`.
* A `SYNCHRONOUS TERMINATION NOTICE` line at the end comes from the embedded-postgres package and is harmless (the server was already stopped).
* A leftover server after a hard kill: it lives in a folder named `ecotrack-realpg-*` in your temp directory and listens on the port above; stop that
  `postgres` process (check the port first) and delete the folder.
