"""Migration 010: REAL concurrency check of SMART_BIN request identity, over HTTP, against a RUNNING backend. LOCAL TOOL, NOT PART OF pytest/npm test.

WHY IT EXISTS. PGlite (the engine of supabase/tests) has ONE connection, so the lock ordering of migration 010 (per-bin advisory lock, then the
live row FOR UPDATE) is proven only by reasoning and by sequential simulations. This script fires genuinely simultaneous requests at a backend
whose database has migration 010 applied and checks the outcome. Run it ONLY when authorised, against a throwaway or approved database:

  * IT WRITES FIXTURES: bins named ZZ-C010-<tag> (SMART_BIN requests with cycle keys ZZ-C010-<tag>-C<n>). It cancels what it created and
    never deletes anything; the cancelled rows stay as history (an officer may purge them).
  * It sends ONLY to the base URL you pass explicitly, with the SMART_BIN integration key taken from the environment variable
    FLEET_MEMBER1_KEY (never printed, never accepted as an argument). It refuses to run without --i-understand-this-writes-fixtures.
  * It never touches seed requests, trucks or drivers, and never approves or assigns a truck.
  * Besides the ZZ-C010 request rows, every create also writes a recommendation (a quote on a truck, quoted_truck_id, through the normal route)
    and audit rows; those are the normal side effects of POST /api/dispatch/requests and stay as history.
  * https:// is required (the key is sent in a header); plain http:// is accepted only for localhost / 127.0.0.1. Redirects are NOT followed.

Run (PowerShell):
  $env:FLEET_MEMBER1_KEY = '<the key>'
  venv\\Scripts\\python -I backend\\scripts\\m2_010_concurrency_check.py --base-url https://<fleet-backend> --i-understand-this-writes-fixtures
Exit code 0 = every scenario held; 1 = a scenario failed (details printed); 2 = refused to run.

HOW TO READ A PASS. Every scenario would also pass if the database serialised the callers completely, and the script cannot show that the
transactions overlapped; a PASS therefore only says "no violation was observed in N tries", while a FAIL is a real defect. Repeat it a few times
(and with a higher --callers) before trusting it. The authoritative proof is the two-session protocol in docs/member2/RUNBOOK.md.

SCENARIOS (N simultaneous callers released by a barrier)
  S0 mandatory identity     10 malformed / missing reference or weight payloads -> 422 each, nothing written (no race involved)
  S1 same reference         N POSTs of ONE cycle key  -> exactly one request, exactly one is_new, everyone gets the same request_id
  S2 different references   N POSTs of N cycle keys   -> exactly one created, every other caller gets 409 ACTIVE_REQUEST_EXISTS naming the winner
  S3 replay storm           cancel it, then N POSTs of the cancelled key -> all answer the SAME request, status CANCELLED, no new request, never reopened
  S4 create vs cancel       POST the next cycle while cancelling the live one -> never two live requests; the cancelled request is never reopened
NOT AUTOMATED (needs real sessions and a driver): create vs fleet_complete_assignment with a leftover -> FOLLOW_UP_OPEN, and fleet_create_assistance vs
fleet_complete_assignment vs the next cycle's create. The multi-session SQL protocols are in docs/member2/RUNBOOK.md ("Migration 010 hosted verification").
"""
import argparse
import json
import os
import secrets
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

N = 8


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Never follow a redirect: urllib would forward the X-Integration-Key header to wherever it points."""

    def redirect_request(self, *args, **kwargs):
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


class ListFailed(RuntimeError):
    """A GET that must succeed did not: a verdict built on it would be vacuous, so the run stops and says so."""


def call(base: str, key: str, method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
    data = json.dumps(body).encode() if body is not None else None
    headers = {"X-Integration-Key": key}
    if data is not None:
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(base + path, data=data, headers=headers, method=method)
    try:
        with _OPENER.open(request, timeout=30) as response:
            return response.status, json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as error:
        try:
            return error.code, json.loads(error.read() or b"{}")
        except ValueError:
            return error.code, {}


def payload(bin_id: str, n: int, kg: float = 3.4) -> dict:
    return {"source": "SMART_BIN", "source_id": bin_id, "reference": f"{bin_id}-C{n}", "latitude": 12.9719, "longitude": 77.6412,
            "category": "OVERFLOWING_BIN", "priority": "MEDIUM", "estimated_quantity_kg": kg}


def race(base: str, key: str, jobs: list) -> list:
    """Run every (method, path, body) at the same instant; return [(status, body)] in job order."""
    barrier = threading.Barrier(len(jobs))

    def go(job):
        barrier.wait()
        return call(base, key, *job)
    with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        return list(pool.map(go, jobs))


def all_requests(base: str, key: str, bin_id: str) -> list[dict]:
    status, body = call(base, key, "GET", f"/api/dispatch/requests?source=SMART_BIN&source_id={bin_id}&limit=100")
    if status != 200 or not isinstance(body, list):
        raise ListFailed(f"listing the requests of {bin_id} answered {status}")
    return body


def live_requests(base: str, key: str, bin_id: str) -> list[dict]:
    return [i for i in all_requests(base, key, bin_id) if i.get("status") not in ("COLLECTED", "CANCELLED")]


def base_url_problem(base: str) -> str | None:
    parts = urllib.parse.urlsplit(base)
    if parts.scheme == "https" and parts.hostname:
        return None
    if parts.scheme == "http" and parts.hostname in ("localhost", "127.0.0.1", "::1"):
        return None
    return "the base URL must be https:// (http:// only for localhost)"


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--callers", type=int, default=N, help="simultaneous callers per race (2-32, default %d)" % N)
    parser.add_argument("--i-understand-this-writes-fixtures", action="store_true")
    args = parser.parse_args(argv)
    key = os.environ.get("FLEET_MEMBER1_KEY", "").strip()
    if not args.i_understand_this_writes_fixtures or not key:
        print("refused: pass --i-understand-this-writes-fixtures and set FLEET_MEMBER1_KEY in the environment (it is never printed)")
        return 2
    base = args.base_url.rstrip("/")
    problem = base_url_problem(base)
    if problem or not 2 <= args.callers <= 32:
        print("refused: " + (problem or "--callers must be between 2 and 32"))
        return 2
    n = args.callers
    print(f"target: {base}   fixtures: ZZ-C010-*   callers per race: {n}")
    tag, failures = secrets.token_hex(3), []
    bins = [f"ZZ-C010-{tag}-{suffix}" for suffix in "abcde"]

    def check(name: str, ok: bool, detail: str = "") -> None:
        print(("PASS " if ok else "FAIL ") + name + ("" if ok else f"  [{detail}]"))
        if not ok:
            failures.append(name)

    try:
        run_scenarios(base, key, tag, n, check)
    except (ListFailed, urllib.error.URLError, OSError) as error:           # a vacuous verdict is worse than none
        check("the run completed without a transport / listing error", False, f"{type(error).__name__}: {error}")
    finally:
        # cleanup ALWAYS runs: cancel what is still live (rows stay as history; nothing is deleted)
        leftovers, unreadable = [], []
        for bin_id in bins:
            try:
                for item in live_requests(base, key, bin_id):
                    call(base, key, "POST", f"/api/dispatch/requests/{item['request_id']}/cancel", {"reason": "m2_010 cleanup"})
                leftovers += live_requests(base, key, bin_id)
            except (ListFailed, urllib.error.URLError, OSError):
                unreadable.append(bin_id)
        check("cleanup: every fixture bin was read and no live fixture is left", not leftovers and not unreadable,
              f"live={len(leftovers)} unreadable={unreadable}")
    print("fixtures written: bins ZZ-C010-%s-a|b|c|d|e (all cancelled; rows are not deleted)" % tag)
    print("RESULT:", "FAILED %d" % len(failures) if failures else "NO VIOLATION OBSERVED (see HOW TO READ A PASS)")
    return 1 if failures else 0


def run_scenarios(base: str, key: str, tag: str, n: int, check) -> None:
    # S0 -------------------------------------------------------------------------------------------
    # the bins key MUST send its cycle key and an explicit weight (Phase 6C.2): each of these is refused with 422 BEFORE the database, so nothing is written
    b0 = f"ZZ-C010-{tag}-e"
    good = payload(b0, 1)
    for name, body in [("no reference", {k: v for k, v in good.items() if k != "reference"}), ("null reference", {**good, "reference": None}),
                       ("bare bin id as reference", {**good, "reference": b0}), ("another bin's key", {**good, "reference": f"{b0}x-C1"}),
                       ("lower-case key", {**good, "reference": f"{b0.lower()}-c1"}), ("10-digit cycle number", {**good, "reference": f"{b0}-C1234567890"}),
                       ("no weight", {k: v for k, v in good.items() if k != "estimated_quantity_kg"}), ("null weight", {**good, "estimated_quantity_kg": None}),
                       ("weight 0", {**good, "estimated_quantity_kg": 0}), ("weight 2000.01", {**good, "estimated_quantity_kg": 2000.01})]:
        status, _ = call(base, key, "POST", "/api/dispatch/requests", body)
        check(f"S0 {name} -> 422", status == 422, str(status))
    check("S0 nothing was written for the refused calls", len(all_requests(base, key, b0)) == 0)

    # S1 -------------------------------------------------------------------------------------------
    b1 = f"ZZ-C010-{tag}-a"
    results = race(base, key, [("POST", "/api/dispatch/requests", payload(b1, 1))] * n)
    ids = {body.get("request_id") for status, body in results if status in (200, 201)}
    news = [1 for status, body in results if status == 201 or body.get("is_new") is True]
    check("S1 every caller answered 200/201", all(s in (200, 201) for s, _ in results), str([s for s, _ in results]))
    check("S1 one request id for everybody", len(ids) == 1, str(ids))
    check("S1 exactly one is_new", len(news) == 1, str(len(news)))
    check("S1 one request for the bin", len(all_requests(base, key, b1)) == 1)

    # S2 -------------------------------------------------------------------------------------------
    b2 = f"ZZ-C010-{tag}-b"
    results = race(base, key, [("POST", "/api/dispatch/requests", payload(b2, i + 1)) for i in range(n)])
    won = [(s, b) for s, b in results if s in (200, 201)]
    lost = [(s, b) for s, b in results if s == 409]
    check("S2 exactly one cycle created", len(won) == 1, str([s for s, _ in results]))
    check("S2 every other caller got 409 ACTIVE_REQUEST_EXISTS", len(lost) == n - 1 and all(b.get("code") == "ACTIVE_REQUEST_EXISTS" for _, b in lost), str([b.get("code") for _, b in lost]))
    winner = won[0][1].get("request_id") if won else None
    check("S2 the losers name the winner, never adopt it", all((b.get("extra") or {}).get("request_id") == winner for _, b in lost))
    check("S2 one request for the bin", len(all_requests(base, key, b2)) == 1)

    # S3 -------------------------------------------------------------------------------------------
    b3 = f"ZZ-C010-{tag}-c"
    status, first = call(base, key, "POST", "/api/dispatch/requests", payload(b3, 1))
    rid = first.get("request_id")
    check("S3 setup: first cycle created", status == 201 and bool(rid), str(status))
    if rid:
        status, _ = call(base, key, "POST", f"/api/dispatch/requests/{rid}/cancel", {"reason": "m2_010 concurrency check"})
        check("S3 setup: cancelled", status == 200, str(status))
        results = race(base, key, [("POST", "/api/dispatch/requests", payload(b3, 1, 9.9))] * n)
        check("S3 every replay answered with the SAME cancelled request", all(s == 200 and b.get("request_id") == rid and b.get("status") == "CANCELLED" for s, b in results), str([(s, b.get("status")) for s, b in results]))
        rows = all_requests(base, key, b3)
        check("S3 nothing was created or reopened", len(rows) == 1 and rows[0].get("status") == "CANCELLED" and rows[0].get("estimated_quantity_kg") == 3.4)

    # S4 -------------------------------------------------------------------------------------------
    b4 = f"ZZ-C010-{tag}-d"
    status, first = call(base, key, "POST", "/api/dispatch/requests", payload(b4, 1))
    rid4 = first.get("request_id")
    if rid4:
        results = race(base, key, [("POST", f"/api/dispatch/requests/{rid4}/cancel", {"reason": "m2_010 race"}), ("POST", "/api/dispatch/requests", payload(b4, 2))])
        live = live_requests(base, key, b4)
        old = next((r for r in all_requests(base, key, b4) if r.get("request_id") == rid4), {})
        check("S4 never two live requests", len(live) <= 1, str(len(live)))
        check("S4 the cancelled request was not reopened", old.get("status") == "CANCELLED", str(old.get("status")))
    else:
        check("S4 setup: first cycle created", False, str(status))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
