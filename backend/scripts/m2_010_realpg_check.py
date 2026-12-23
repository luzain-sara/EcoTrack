r"""Migration 010 deterministic multi-connection checks on a private, temporary PostgreSQL.

Uses installed PostgreSQL binaries and Python's standard library only. Never connects to an
existing server, reads .env, or runs seeds. A new loopback-only cluster is stopped in finally.
Usage: venv\Scripts\python backend/scripts/m2_010_realpg_check.py --pg-bin <PostgreSQL/bin>
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import tempfile
import time
import uuid

ROOT = Path(__file__).resolve().parents[2]
CHAIN = ("001_member3_citizen_portal", "002_member2_fleet_dispatch", "003_member2_fleet_operations",
         "004_member2_dispatch_engine", "006_member2_cancel_guard", "007_member2_quote_guard_and_callback_recovery",
         "005_member3_dispatch_sync", "008_member1_smart_bins", "009_member1_smart_bin_dispatch",
         "010_member2_smart_bin_request_identity")
FLAGS = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0


def lit(value):
    if value is None:
        return "null"
    if isinstance(value, (int, float)):
        return str(value)
    return "'" + str(value).replace("'", "''") + "'"


def rpc(name, *values):
    return f"select public.{name}({','.join(map(lit, values))});"


def create(bin_id, cycle=1, kg=3.4):
    return rpc("fleet_create_request", "SMART_BIN", bin_id, f"{bin_id}-C{cycle}", 12, 77,
               None, None, "OVERFLOWING_BIN", "HIGH", kg, "PROVIDED", "INTEGRATION")


class Session:
    def __init__(self, command, env):
        self.errors = tempfile.TemporaryFile(mode="w+", encoding="utf8")
        self.process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=self.errors, text=True, encoding="utf8", env=env,
                                        creationflags=FLAGS)
        self.execute("set statement_timeout='15s'; set lock_timeout='10s';")
        self.pid = int(self.execute("select pg_backend_pid();")[0])

    def execute(self, sql):
        marker = "END_" + uuid.uuid4().hex
        self.process.stdin.write(sql + "\n\\echo " + marker + "\n")
        self.process.stdin.flush()
        lines = []
        while True:
            line = self.process.stdout.readline()
            if not line:
                self.errors.seek(0)
                raise RuntimeError(self.errors.read())
            line = line.rstrip("\n")
            if line == marker:
                return lines
            if line:
                lines.append(line)

    def value(self, sql):
        return json.loads(self.execute(sql)[-1])

    def ok(self, sql):
        result = self.value(sql)
        assert result.get("ok"), result
        return result

    def close(self):
        if self.process.poll() is None:
            try:
                self.process.stdin.write("\\q\n")
                self.process.stdin.flush()
                self.process.wait(timeout=5)
            except (OSError, subprocess.TimeoutExpired):
                self.process.kill()
                self.process.wait()
        self.errors.close()


def run_checks(a, b, observer, monitor):
    a.execute("reset role;")
    driver = a.execute("insert into auth.users(email) values ('realpg-driver@example.invalid') returning id;")[-1]
    a.execute(f"update profiles set role='driver' where id={lit(driver)};"
              f"insert into fleet_trucks(truck_code,registration,max_capacity_kg,driver_id,status,last_lat,last_lon,last_gps_at) "
              f"values ('TR-PG','PG-LOCAL',2000,{lit(driver)},'ACTIVE',12,77,now());")
    a.execute("set role service_role;")
    pool = ThreadPoolExecutor(max_workers=2)
    waits = 0

    def blocked(future, waiter, blocker):
        nonlocal waits
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if future.done():
                raise AssertionError(f"Expected lock wait; operation already returned: {future.result()}")
            # PostgreSQL can queue a third row-lock caller behind the second
            # waiter, so accept an observed dependency through that waiter too.
            result = monitor.execute(
                f"select {blocker.pid}=any(pg_blocking_pids({waiter.pid})) or exists "
                f"(select 1 from unnest(pg_blocking_pids({waiter.pid})) p(pid) "
                f"where {blocker.pid}=any(pg_blocking_pids(p.pid)));")
            if result == ["t"]:
                waits += 1
                return
            time.sleep(0.02)
        raise AssertionError("No database lock wait observed")

    def invariants(label):
        assert observer.execute("select count(*) from fleet_check_invariants();") == ["0"]
        assert observer.execute("select count(*) from (select source_id from fleet_collection_requests "
                                "where source_type='SMART_BIN' and status not in ('COLLECTED','CANCELLED') "
                                "group by source_id having count(*)>1) s;") == ["0"]
        assert observer.execute("select count(*) from fleet_collection_requests child "
                                "join fleet_collection_requests parent on parent.id=child.parent_request_id "
                                "join fleet_collection_requests live on live.source_type='SMART_BIN' "
                                "and live.source_id=parent.source_id and live.id<>parent.id "
                                "where parent.source_type='SMART_BIN' and child.status not in ('COLLECTED','CANCELLED') "
                                "and live.status not in ('COLLECTED','CANCELLED');") == ["0"]
        print("PASS", label, flush=True)

    def arrived(request_id):
        result = a.ok(rpc("fleet_approve_assignment", request_id, "TR-PG", None, "USER", "officer", 120, 3))
        assignment = result["assignment"]["id"]
        for status in ("EN_ROUTE", "ARRIVED"):
            a.ok(rpc("fleet_transition_assignment", assignment, status, None, "USER", driver, None))
        return assignment

    def complete(assignment, leftover=0):
        return rpc("fleet_complete_assignment", assignment, 1, leftover, None, "USER", driver)

    def assist(assignment):
        return rpc("fleet_create_assistance", assignment, driver, "EXTRA_WASTE", 2, "local concurrency")

    def terminal(root, status="COLLECTED"):
        a.execute(f"update fleet_collection_requests set status={lit(status)} where id={lit(root['id'])};")

    try:
        # The first transaction holds its advisory lock after the RPC returns; the second
        # must wait inside the real function. Observed pg_blocking_pids proves overlap.
        for suffix, cycle in (("same", 1), ("different", 2)):
            bin_id = "PG-" + suffix
            a.execute("begin;")
            first = a.ok(create(bin_id))
            pending = pool.submit(b.value, create(bin_id, cycle))
            blocked(pending, b, a)
            a.execute("commit;")
            second = pending.result(timeout=15)
            if cycle == 1:
                assert second["request"]["id"] == first["request"]["id"] and not second["is_new"], second
            else:
                assert second["code"] == "ACTIVE_REQUEST_EXISTS", second
                assert second["extra"]["request_id"] == first["request"]["request_id"]
            invariants(suffix + "-reference simultaneous creates (observed advisory wait)")

        # Completion winner creates the leftover atomically before the next create resumes.
        root = a.ok(create("PG-complete"))["request"]
        assignment = arrived(root["id"])
        a.execute("begin;")
        done = a.ok(complete(assignment, 1.5))
        pending = pool.submit(b.value, create("PG-complete", 2))
        blocked(pending, b, a)
        a.execute("commit;")
        result = pending.result(timeout=15)
        assert result["code"] == "FOLLOW_UP_OPEN" and result["extra"]["reason"] == "OPEN_FOLLOW_UP", result
        invariants("create versus parent completion with leftover (observed row wait)")

        # Root lock held by leftover completion; the create locks no live root and
        # must still SEE the committed open child. It may conservatively refuse.
        child = done["leftover_request"]
        assignment = arrived(child["id"])
        a.execute("begin;")
        a.ok(complete(assignment))
        result = b.value(create("PG-complete", 2))
        assert result["code"] == "FOLLOW_UP_OPEN", result
        a.execute("commit;")
        assert b.ok(create("PG-complete", 2))["is_new"]
        invariants("create versus leftover completion (overlapping transactions; safe refusal then retry)")

        root = a.ok(create("PG-cancel"))["request"]
        done = a.ok(complete(arrived(root["id"]), 1.5))
        a.execute("begin;")
        a.ok(rpc("fleet_cancel_request", done["leftover_request"]["id"], "local", None, "USER"))
        result = b.value(create("PG-cancel", 2))
        assert result["code"] == "FOLLOW_UP_OPEN", result
        a.execute("commit;")
        assert b.ok(create("PG-cancel", 2))["is_new"]
        invariants("create versus leftover cancellation (safe refusal then retry)")

        # Hold the request before completion, so assistance peeks ACTIVE and waits.
        # Its second assignment read must reject the now COMPLETED assignment.
        root = a.ok(create("PG-assist-late"))["request"]
        assignment = arrived(root["id"])
        a.execute(f"begin; select id from fleet_collection_requests where id={lit(root['id'])} for update;")
        pending = pool.submit(b.value, assist(assignment))
        blocked(pending, b, a)
        a.ok(complete(assignment))
        a.execute("commit;")
        # A next-cycle create may win before assistance resumes; either ordering must reject it.
        next_cycle = observer.ok(create("PG-assist-late", 2))
        assert pending.result(timeout=15)["code"] == "INVALID_TRANSITION"
        assert next_cycle["is_new"]
        invariants("assistance versus completion and subsequent cycle (observed request wait)")

        # Reverse winner: assistance owns the root; completion and create both wait.
        root = a.ok(create("PG-assist-first"))["request"]
        assignment = arrived(root["id"])
        a.execute("begin;")
        a.ok(assist(assignment))
        pending_done = pool.submit(b.value, complete(assignment))
        blocked(pending_done, b, a)
        pending_create = pool.submit(observer.value, create("PG-assist-first", 2))
        blocked(pending_create, observer, a)
        a.execute("commit;")
        assert pending_done.result(timeout=15)["ok"]
        result = pending_create.result(timeout=15)
        assert result["code"] in ("FOLLOW_UP_OPEN", "ACTIVE_REQUEST_EXISTS"), result
        assert observer.value(create("PG-assist-first", 2))["code"] == "FOLLOW_UP_OPEN"
        invariants("assistance wins versus completion and next cycle (three connections)")

        # Stale assignment after cancellation/reapproval: request state is eligible again,
        # so only the assignment's under-lock re-read prevents attaching the child.
        root = a.ok(create("PG-reapprove"))["request"]
        assignment = arrived(root["id"])
        a.execute(f"begin; select id from fleet_collection_requests where id={lit(root['id'])} for update;")
        pending = pool.submit(b.value, assist(assignment))
        blocked(pending, b, a)
        a.ok(rpc("fleet_cancel_assignment", assignment, "local", None, "USER"))
        arrived(root["id"])
        a.execute("commit;")
        assert pending.result(timeout=15)["code"] == "INVALID_TRANSITION"
        invariants("assistance versus cancel/reapprove rejects stale assignment")

        for old_status in ("COLLECTED", "CANCELLED"):
            bin_id = "PG-history-" + old_status
            old = a.ok(create(bin_id))["request"]
            terminal(old, old_status)
            a.execute("begin;")
            newer = a.ok(create(bin_id, 2))["request"]
            pending = pool.submit(b.value, create(bin_id, 1, 9))
            blocked(pending, b, a)
            a.execute("commit;")
            replay = pending.result(timeout=15)
            assert replay["request"]["id"] == old["id"] and replay["request"]["status"] == old_status
            assert replay["request"]["estimated_kg"] == 3.4 and not replay["is_new"]
            assert newer["id"] != old["id"]
            invariants("historical " + old_status + " replay while newer cycle is live")
        print(f"RESULT: 10 scenarios passed; {waits} lock waits observed; all capacity checks empty", flush=True)
    finally:
        # Release held transactions even if a failed assertion interrupts a race.
        a.execute("rollback;")
        pool.shutdown(wait=True, cancel_futures=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pg-bin", type=Path, required=True)
    parser.add_argument("--mutate-unlocked-assistance", action="store_true",
                        help="Negative control: restore 003 assistance in the private cluster; the race must fail")
    args = parser.parse_args()
    pg_bin = args.pg_bin.resolve()
    for name in ("initdb", "pg_ctl", "psql"):
        if not (pg_bin / (name + (".exe" if os.name == "nt" else ""))).is_file():
            parser.error(f"missing PostgreSQL binary: {name}")
    # Never inherit a DSN, credentials, startup script or connection-service config.
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("PG", "SUPABASE_"))}
    env["PGCLIENTENCODING"] = "UTF8"
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    with tempfile.TemporaryDirectory(prefix="ecotrack-m2-010-") as temp:
        data, log = Path(temp) / "data", Path(temp) / "server.log"
        def run(name, *params):
            # pg_ctl's detached child may inherit pipe handles on Windows. A file
            # avoids waiting for EOF from the long-running server after pg_ctl exits.
            with tempfile.TemporaryFile(mode="w+", encoding="utf8") as output:
                result = subprocess.run([str(pg_bin / name), *map(str, params)], env=env,
                                        stdout=output, stderr=output, text=True, creationflags=FLAGS, timeout=45)
                if result.returncode:
                    output.seek(0)
                    detail = log.read_text(encoding="utf8", errors="replace") if log.exists() else ""
                    raise RuntimeError(output.read() + detail)
            return result
        sessions = []
        started = False
        try:
            run("initdb", "-D", data, "-U", "ecotrack_test", "--auth-local=trust", "--auth-host=trust", "--no-locale", "-E", "UTF8")
            run("pg_ctl", "-D", data, "-l", log, "-w", "start", "-o", f"-h 127.0.0.1 -p {port} -F")
            started = True
            command = [str(pg_bin / "psql"), "-X", "-qAt", "-v", "ON_ERROR_STOP=1", "-h", "127.0.0.1",
                       "-p", str(port), "-U", "ecotrack_test", "-d", "postgres"]
            sessions = [Session(command, env) for _ in range(4)]
            admin = sessions[0]
            print("server:", admin.execute("select version();")[0].split(",")[0], flush=True)
            admin.execute((ROOT / "supabase/tests/supabase_stub.sql").read_text(encoding="utf8"))
            for migration in CHAIN:
                if migration.startswith("010_"):
                    proposal = (ROOT / "docs/member2/MIGRATION_010_PROPOSAL.md").read_text(encoding="utf8")
                    preflight = proposal.split("```sql\n", 1)[1].split("```", 1)[0]
                    assert len(admin.execute(preflight)) == 4, "Unexpected empty-database preflight results"
                    print("PASS all 12 documented preflight queries on pre-010 chain", flush=True)
                admin.execute((ROOT / "supabase/migrations" / (migration + ".sql")).read_text(encoding="utf8"))
            if args.mutate_unlocked_assistance:
                original = (ROOT / "supabase/migrations/003_member2_fleet_operations.sql").read_text(encoding="utf8")
                function = re.search(r"create function public\.fleet_create_assistance\(.*?end \$\$;", original, re.S).group(0)
                admin.execute(function.replace("create function", "create or replace function", 1))
                print("NEGATIVE CONTROL: restored unlocked 003 assistance in PRIVATE cluster only", flush=True)
            # The tests run functions as the actual backend role; the local superuser
            # is used only for fixture setup, observation and migration application.
            for session in sessions:
                session.execute("set role service_role;")
            run_checks(*sessions)
        finally:
            for session in sessions:
                session.close()
            if started:
                run("pg_ctl", "-D", data, "-m", "immediate", "-w", "stop")
                print("Stopped private cluster; temporary files removed on exit", flush=True)


if __name__ == "__main__":
    main()
