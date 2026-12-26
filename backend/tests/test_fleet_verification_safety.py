"""Local negative controls for WRITE harnesses. No hosted credentials, fixtures or HTTP calls."""
import importlib
import json
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit
import urllib.error

import pytest

from scripts import verification_safety as safe

SCRIPTS = ("demo_verify", "m3_contract_check", "fleet_browser_smoke", "fleet_driver_smoke")


@pytest.mark.parametrize("name", SCRIPTS)
def test_import_and_missing_opt_in_are_inert(name, monkeypatch):
    monkeypatch.setattr(safe, "open_no_redirect", lambda *a, **k: pytest.fail("network attempted"))
    monkeypatch.setattr(Path, "read_text", lambda *a, **k: pytest.fail("configuration read"))
    module = importlib.import_module("scripts." + name)
    assert module.main([]) == 2


@pytest.mark.parametrize("name", SCRIPTS)
@pytest.mark.parametrize("fault", ["child", "cleanup", "invariant", "exception", "unverified_cleanup"])
def test_actual_entrypoint_cannot_report_success_after_failure(name, fault, monkeypatch, capsys):
    module = importlib.import_module("scripts." + name)
    def execute(run):
        run.completed_cleanup = fault != "unverified_cleanup"
        if fault == "child":
            run.child(SimpleNamespace(returncode=1, stdout="SECRET", stderr="SECRET"))
        elif fault == "cleanup":
            raise safe.VerificationError("SECRET")
        elif fault == "invariant":
            run.invariant(200, b'[{"problem":"load"}]')
        elif fault == "exception":
            raise RuntimeError("SECRET")
    monkeypatch.setattr(module, "_execute", execute)
    assert module.main(["--i-understand-this-writes-fixtures"]) == 1
    assert "SECRET" not in capsys.readouterr().out


@pytest.mark.parametrize("name", SCRIPTS)
def test_entrypoint_can_succeed_only_after_verified_cleanup(name, monkeypatch):
    module = importlib.import_module("scripts." + name)
    monkeypatch.setattr(module, "_execute", lambda run: setattr(run, "completed_cleanup", True))
    assert module.main(["--i-understand-this-writes-fixtures"]) == 0


@pytest.mark.parametrize("name", ["fleet_browser_smoke", "fleet_driver_smoke"])
@pytest.mark.parametrize("ok", [True, False])
def test_actual_js_final_exit_reflects_failed_checks(name, ok):
    path = Path(__file__).resolve().parents[1] / "scripts" / (name + ".mjs")
    code = path.read_text(encoding="utf8").split("ws.close();")[-1]
    result = subprocess.run(["node", "-e", "const results=" + json.dumps([["local", ok]]) + ";" + code], capture_output=True)
    assert result.returncode == (0 if ok else 1)


def configs():
    backend = {"SUPABASE_URL": safe.PROJECT_URL, "SUPABASE_SERVICE_ROLE_KEY": "private"}
    backend.update({k: k for k in ("DISPATCH_API_KEY", "INTEGRATION_API_KEY", "FLEET_MEMBER1_KEY", "FLEET_GPS_KEY", "BIN_API_KEY")})
    return backend, {"VITE_SUPABASE_URL": safe.PROJECT_URL, "VITE_SUPABASE_ANON_KEY": "public"}


@pytest.mark.parametrize("key", safe.URL_KEYS)
def test_every_integration_url_blocks_preflight(key, monkeypatch):
    backend, frontend = configs()
    monkeypatch.setenv(key, "https://enabled.invalid")
    with pytest.raises(safe.VerificationError, match="disabled"):
        safe.preflight_config(backend, frontend)


def test_wrong_project_duplicate_keys_and_frontend_override_block(monkeypatch):
    backend, frontend = configs()
    safe.preflight_config(backend, frontend)
    with pytest.raises(safe.VerificationError):
        safe.preflight_config({**backend, "SUPABASE_URL": "https://other.invalid"}, frontend)
    with pytest.raises(safe.VerificationError):
        safe.preflight_config({**backend, "BIN_API_KEY": backend["DISPATCH_API_KEY"]}, frontend)
    monkeypatch.setenv("VITE_SUPABASE_URL", "https://other.invalid")
    with pytest.raises(safe.VerificationError, match="frontend"):
        safe.preflight_config(backend, frontend)


def test_frontend_cannot_target_an_unowned_api(monkeypatch):
    backend, frontend = configs()
    monkeypatch.setenv("VITE_API_URL", "https://foreign.invalid")
    with pytest.raises(safe.VerificationError, match="owned local API"):
        safe.preflight_config(backend, frontend)


@pytest.mark.parametrize("name", SCRIPTS)
def test_optimized_python_refuses_before_configuration_or_network(name):
    path = Path(__file__).resolve().parents[1] / "scripts" / (name + ".py")
    result = subprocess.run([sys.executable, "-I", "-O", str(path), "--i-understand-this-writes-fixtures"], capture_output=True)
    assert result.returncode == 2
    assert b"optimization" in result.stdout


@pytest.mark.parametrize("base", ["http://remote.invalid", "https://user:pass@remote.invalid", "https://remote.invalid/?secret=x", "https://remote.invalid/api"])
def test_unsafe_credential_destinations_are_rejected(base):
    with pytest.raises(safe.VerificationError):
        safe.validate_base(base)


def test_redirect_is_never_followed_and_unknown_transport_error_is_redacted(monkeypatch, capsys):
    assert safe.NoRedirect().redirect_request(None, None, 302, "", {}, "https://foreign.invalid") is None
    calls = []
    def redirect(*args, **kwargs):
        calls.append(args)
        raise urllib.error.HTTPError("https://same.invalid", 302, "SECRET", {}, None)
    monkeypatch.setattr(safe, "open_no_redirect", redirect)
    run = safe.VerificationRun()
    assert run.finish(lambda: run.transport("https://same.invalid", "SECRET", "/rest/v1/table")) == 1
    assert len(calls) == 1 and "SECRET" not in capsys.readouterr().out


@pytest.fixture
def manifest_dir():
    base = Path(__file__).resolve().parents[2] / "venv"
    with tempfile.TemporaryDirectory(prefix="verification-tests-", dir=base) as directory:
        result = Path(directory)
        assert result.resolve().is_relative_to(base.resolve())
        yield result


def test_manifest_is_written_before_uncertain_write_and_contains_no_credentials(manifest_dir, monkeypatch):
    run = safe.VerificationRun(manifest_dir / "manifest.json")
    def fail(request, **kwargs):
        manifest = json.loads(run.manifest.read_text())
        assert manifest["intents"][0]["identity"] == {"source_id": "P-AABBCC-bin", "source": "SMART_BIN"}
        raise OSError("SECRET")
    monkeypatch.setattr(safe, "open_no_redirect", fail)
    with pytest.raises(safe.VerificationError):
        run.transport("https://same.invalid", "SECRET", "/api/dispatch/requests", "POST",
                      {"source_id": "P-AABBCC-bin", "source": "SMART_BIN", "password": "SECRET"})
    assert "SECRET" not in run.manifest.read_text()


def test_interrupted_manifest_replace_preserves_previous_valid_journal(manifest_dir, monkeypatch):
    path = manifest_dir / "manifest.json"
    safe.save_manifest(path, {"intents": ["first"], "cleanup_complete": False})
    def fail_replace(*args):
        raise OSError("interrupted replacement")
    monkeypatch.setattr(Path, "replace", fail_replace)
    with pytest.raises(OSError):
        safe.save_manifest(path, {"intents": ["first", "second"], "cleanup_complete": False})
    assert json.loads(path.read_text()) == {"intents": ["first"], "cleanup_complete": False}


class Response:
    headers = {}
    def __init__(self, status, body):
        self.status, self.body = status, body
    def __enter__(self):
        return self
    def __exit__(self, *args):
        pass
    def read(self):
        return json.dumps(self.body).encode()


@pytest.mark.parametrize("method", ["POST", "PATCH"])
def test_ignored_database_write_failure_still_fails_run(method, monkeypatch):
    monkeypatch.setattr(safe, "open_no_redirect", lambda *a, **k: Response(500, {"error": "SECRET"}))
    run = safe.VerificationRun()
    run.completed_cleanup = True
    assert run.finish(lambda: run.transport("https://same.invalid", "private", "/rest/v1/profiles", method, {})) == 1


def test_existing_auth_account_is_not_claimed_or_written(monkeypatch):
    calls = []
    def opener(request, **kwargs):
        calls.append(request.method)
        first = "page=1&" in request.full_url
        return Response(200, {"users": [{"id": "foreign", "email": "own-AABBCC@example.invalid"}] if first else []})
    monkeypatch.setattr(safe, "open_no_redirect", opener)
    run = safe.VerificationRun()
    with pytest.raises(safe.VerificationError, match="already exists"):
        run.transport("https://same.invalid", "private", "/auth/v1/admin/users", "POST", {"email": "own-AABBCC@example.invalid"})
    assert run.intents == [] and calls == ["GET"]


def test_lost_auth_create_response_is_reconciled_by_exact_email(manifest_dir, monkeypatch):
    run, inventory = safe.VerificationRun(manifest_dir / "manifest.json"), Inventory()
    users = [{"id": "foreign", "email": "foreign@example.invalid"}]
    email = "own-AABBCC@example.invalid"
    def opener(request, **kwargs):
        if request.method == "GET":
            return Response(200, {"users": list(users) if "page=1&" in request.full_url else []})
        assert json.loads(run.manifest.read_text())["intents"][0]["identity"] == {"email": email}
        users.append({"id": "own", "email": email})
        raise OSError("lost response after commit")
    monkeypatch.setattr(safe, "open_no_redirect", opener)
    with pytest.raises(safe.VerificationError):
        run.transport("https://same.invalid", "private", "/auth/v1/admin/users", "POST", {"email": email, "password": "SECRET"})
    def request(path, method="GET"):
        if path.startswith("/auth/"):
            if "?page=" in path:
                return 200, json.dumps({"users": users if "page=1&" in path else []}).encode()
            uid = path.rsplit("/", 1)[1]
            found = next((u for u in users if u["id"] == uid), None)
            if method == "DELETE":
                assert uid == "own"
                users.remove(found)
                return 204, b""
            return (200, json.dumps(found).encode()) if found else (404, b"{}")
        return inventory(path, method)
    cleanup(run, request)
    assert run.completed_cleanup and users == [{"id": "foreign", "email": "foreign@example.invalid"}]
    assert "SECRET" not in run.manifest.read_text()


def test_pagination_reads_past_short_server_pages_and_errors_fail_closed():
    calls = []
    def request(path):
        offset = int(parse_qs(urlsplit(path).query)["offset"][0])
        calls.append(offset)
        return 200, json.dumps([{"id": offset}] if offset < 3 else []).encode()
    assert len(safe.list_rows(request, "/rest/v1/table?select=id")) == 3
    assert calls == [0, 1, 2, 3]
    with pytest.raises(safe.VerificationError):
        safe.list_rows(lambda path: (503, b"[]"), "/rest/v1/table")


class Inventory:
    """Small stateful REST transport; unexpected writes are observable, not stubbed success."""
    def __init__(self, *, foreign_assignment=False, fail_delete=False, residual=False):
        self.rows = {
            "fleet_collection_requests": [
                {"id": "root", "source_id": "P-AABBCC-bin", "reference": "P-AABBCC-bin-C1", "parent_request_id": None},
                {"id": "child", "source_id": "assistance", "reference": None, "parent_request_id": "root"},
                {"id": "deep", "source_id": "leftover", "reference": None, "parent_request_id": "child"},
                {"id": "seed", "source_id": "SEED", "reference": None, "parent_request_id": None}],
            "fleet_trucks": [{"id": "truck", "truck_code": "Z-AABBCC"}, {"id": "seed-truck", "truck_code": "TR-001"}],
            "fleet_assignments": [{"id": "asg", "request_id": "root", "truck_id": "seed-truck" if foreign_assignment else "truck"}],
            "fleet_assistance_requests": [], "fleet_truck_locations": [], "audit_logs": [], "profiles": []}
        self.deletes, self.fail_delete, self.residual = [], fail_delete, residual

    def __call__(self, path, method="GET"):
        assert path.startswith("/rest/v1/")
        parsed = urlsplit(path)
        table, query = parsed.path.split("/")[-1], parse_qs(parsed.query)
        def matches(row):
            for key, values in query.items():
                value = values[0]
                if key in {"select", "order", "limit", "offset"}:
                    continue
                if value.startswith("eq.") and row.get(key) != value[3:]:
                    return False
                if value.startswith("like.") and not str(row.get(key) or "").startswith(value[5:].rstrip("*")):
                    return False
                if value.startswith("in.(") and row.get(key) not in value[4:-1].split(","):
                    return False
            return True
        found = [r for r in self.rows[table] if matches(r)]
        if method == "DELETE":
            self.deletes.append(path)
            if self.fail_delete:
                return 500, b"{}"
            if not (self.residual and table == "fleet_collection_requests"):
                self.rows[table] = [r for r in self.rows[table] if not matches(r)]
            return 204, b""
        offset = int(query.get("offset", [0])[0])
        # Intentional max_rows=1 exercises every inventory's pagination.
        return 200, json.dumps(found[offset:offset + 1]).encode()


def cleanup(run, inventory):
    safe.cleanup_fixtures(run, inventory, tag="AABBCC", source_prefix="P-AABBCC-", truck_codes=["Z-AABBCC"])


def test_recursive_cleanup_removes_every_own_descendant_and_preserves_seed():
    run, inventory = safe.VerificationRun(), Inventory()
    cleanup(run, inventory)
    assert run.completed_cleanup
    assert [r["id"] for r in inventory.rows["fleet_collection_requests"]] == ["seed"]
    assert [r["truck_code"] for r in inventory.rows["fleet_trucks"]] == ["TR-001"]


@pytest.mark.parametrize("fault", ["foreign_assignment", "fail_delete", "residual"])
def test_cleanup_negative_controls_never_pass(fault):
    run, inventory = safe.VerificationRun(), Inventory(**{fault: True})
    assert run.finish(lambda: cleanup(run, inventory)) == 1
    assert not run.completed_cleanup
    if fault == "foreign_assignment":
        assert inventory.deletes == []  # never corrupt a foreign truck's reservation


def test_foreign_request_on_fixture_truck_refuses_deletion():
    run, inventory = safe.VerificationRun(), Inventory()
    inventory.rows["fleet_assignments"][0]["request_id"] = "seed"
    with pytest.raises(safe.VerificationError, match="foreign request"):
        cleanup(run, inventory)
    assert inventory.deletes == [] and not run.completed_cleanup


def test_seed_snapshot_paginates_and_detects_missing_or_changed_business_rows():
    tables = {"fleet_trucks": [{"id": str(i), "current_load_kg": 10, "updated_at": "a", "last_gps_at": "a"} for i in range(3)],
              "fleet_collection_requests": [{"id": str(i)} for i in range(4)],
              "fleet_assignments": [{"id": str(i)} for i in range(3)]}
    def request(path):
        parsed = urlsplit(path)
        offset = int(parse_qs(parsed.query)["offset"][0])
        return 200, json.dumps(tables[parsed.path.rsplit("/", 1)[1]][offset:offset + 1]).encode()
    before = safe.seed_snapshot(request)
    tables["fleet_trucks"][0]["last_gps_at"] = "b"
    assert safe.seed_snapshot(request) == before
    tables["fleet_trucks"][0]["current_load_kg"] = 11
    assert safe.seed_snapshot(request) != before
    tables["fleet_assignments"].pop()
    with pytest.raises(safe.VerificationError, match="incomplete"):
        safe.seed_snapshot(request)


def test_foreign_auth_id_and_cleanup_namespace_are_rejected_before_account_delete():
    run, inventory = safe.VerificationRun(), Inventory()
    deleted_users = []
    def request(path, method="GET"):
        if path.startswith("/auth/"):
            if method == "DELETE":
                deleted_users.append(path)
            return 200, b'{"id":"foreign","email":"foreign@example.invalid"}'
        return inventory(path, method)
    with pytest.raises(safe.VerificationError, match="ownership"):
        safe.cleanup_fixtures(run, request, tag="AABBCC", source_prefix="P-AABBCC-", truck_codes=["Z-AABBCC"], users=["foreign"])
    assert deleted_users == []
    with pytest.raises(safe.VerificationError, match="ownership"):
        safe.cleanup_fixtures(run, inventory, tag="AABBCC", source_prefix="SEED-", truck_codes=[])


def test_active_writers_and_workers_block_cleanup():
    processes = [SimpleNamespace(poll=lambda: None), SimpleNamespace(poll=lambda: 0)]
    attempts = []
    with pytest.raises(safe.VerificationError, match="writers"):
        safe.stop_writers(processes, lambda p: attempts.append(p))
    assert attempts == processes
    with pytest.raises(safe.VerificationError, match="worker"):
        safe.require_stopped_workers([SimpleNamespace(is_alive=lambda: True)])


def test_an_occupied_port_is_not_reused():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        with pytest.raises(safe.VerificationError, match="occupied"):
            safe.require_free_ports([listener.getsockname()[1]])
        # An exited launcher is insufficient evidence that its descendant stopped.
        with pytest.raises(safe.VerificationError, match="occupied"):
            safe.stop_writers([SimpleNamespace(poll=lambda: 0)], lambda process: None,
                              ports=[listener.getsockname()[1]])


def test_missing_schema_guards_and_preexisting_fixture_namespace_stop_before_writes():
    with pytest.raises(safe.VerificationError, match="RPCs absent"):
        safe.require_fleet_schema(lambda path: (200, b'{"paths":{}}'))
    inventory = Inventory()
    with pytest.raises(safe.VerificationError, match="already exists"):
        safe.require_empty_namespace(inventory, "P-AABBCC-", ["Z-AABBCC"])
    assert inventory.deletes == []


class C010:
    """Sequential HTTP stand-in: verifies verdicts/cleanup, never claims transaction overlap."""
    def __init__(self, fault=None):
        self.rows, self.calls, self.fault, self.injected = [], [], fault, False

    def call(self, base, key, method, path, body=None):
        self.calls.append((method, path))
        if method == "GET":
            query = parse_qs(urlsplit(path).query)
            rows = [r for r in self.rows if r["source_id"] == query["source_id"][0]]
            offset = int(query.get("offset", [0])[0])
            return 200, [dict(r) for r in rows[offset:offset + 1]]
        if path.endswith("/cancel"):
            rid = path.split("/")[-2]
            row = next(r for r in self.rows if r["request_id"] == rid)
            row["status"] = "CANCELLED"
            if self.fault == "cancel" and row["source_id"].endswith("-d") and not self.injected:
                self.injected = True
                return 500, {}
            return 200, dict(row)
        source, reference, kg = body["source_id"], body.get("reference"), body.get("estimated_quantity_kg")
        if not isinstance(reference, str) or not reference.startswith(source + "-C") or not reference[len(source)+2:].isascii() or not reference[len(source)+2:].isdigit() or len(reference[len(source)+2:]) > 9 or kg is None or not .01 <= kg <= 2000:
            return 422, {}
        if self.fault == "create" and source.endswith("-d") and reference.endswith("-C2") and not self.injected:
            self.injected = True
            return 500, {}
        for row in self.rows:
            if row["source_id"] == source and row["reference"] == reference:
                return 200, {**row, "is_new": False}
        for row in self.rows:
            if row["source_id"] == source and row["status"] not in ("COLLECTED", "CANCELLED"):
                return 409, {"code": "ACTIVE_REQUEST_EXISTS", "extra": {"request_id": row["request_id"]}}
        row = {"source_id": source, "reference": reference, "estimated_quantity_kg": kg, "status": "OPEN", "request_id": "DR-" + str(5001 + len(self.rows))}
        self.rows.append(row)
        return 201, {**row, "is_new": True}


@pytest.mark.parametrize("fault,expected", [(None, 0), ("create", 1), ("cancel", 1)])
@pytest.mark.parametrize("create_first", [False, True])
def test_c010_race_response_negative_controls(fault, expected, create_first, manifest_dir, monkeypatch):
    module = importlib.import_module("scripts.m2_010_concurrency_check")
    model = C010(fault)
    monkeypatch.setattr(module, "__file__", str(manifest_dir / "scripts/tool.py"))
    monkeypatch.setattr(module, "call", model.call)
    def ordered_race(base, key, jobs):
        indexes = list(range(len(jobs)))
        if create_first:
            indexes.reverse()
        results = {}
        for i in indexes:
            results[i] = model.call(base, key, *jobs[i])
        return [results[i] for i in range(len(jobs))]
    monkeypatch.setattr(module, "race", ordered_race)
    monkeypatch.setenv("FLEET_MEMBER1_KEY", "local-test-key")
    assert module.main(["--base-url", "http://localhost:8000", "--callers", "3", "--i-understand-this-writes-fixtures"]) == expected
    assert all(r["status"] == "CANCELLED" for r in model.rows)
    if fault:
        assert model.injected


def test_c010_collision_is_never_cancelled(manifest_dir, monkeypatch):
    module = importlib.import_module("scripts.m2_010_concurrency_check")
    model = C010()
    model.rows.append({"source_id": "ZZ-C010-abcdef-a", "request_id": "DR-foreign", "status": "OPEN"})
    monkeypatch.setattr(module.secrets, "token_hex", lambda size: "abcdef")
    monkeypatch.setattr(module, "__file__", str(manifest_dir / "scripts/tool.py"))
    monkeypatch.setattr(module, "call", model.call)
    monkeypatch.setenv("FLEET_MEMBER1_KEY", "local-test-key")
    assert module.main(["--base-url", "http://localhost:8000", "--i-understand-this-writes-fixtures"]) == 1
    assert all(method == "GET" for method, path in model.calls)
    assert model.rows[0]["status"] == "OPEN"


def capped_auth_page(users, request_url):
    page = int(request_url.split("page=")[1].split("&")[0])
    return users[page - 1:page]                      # server caps every page at 1 row

def test_auth_preflight_reads_past_short_pages(monkeypatch):
    users = [{"id": "a", "email": "other@example.invalid"}, {"id": "b", "email": "own-AABBCC@example.invalid"}]
    posted = []
    def opener(request, **kw):
        if request.method == "GET":
            return Response(200, {"users": capped_auth_page(users, request.full_url)})
        posted.append(1); return Response(200, {"id": "new"})
    monkeypatch.setattr(safe, "open_no_redirect", opener)
    with pytest.raises(safe.VerificationError, match="already exists"):
        safe.VerificationRun().transport("https://same.invalid", "k", "/auth/v1/admin/users", "POST", {"email": "own-AABBCC@example.invalid"})
    assert posted == []

def test_cleanup_finds_lost_account_past_short_pages():
    run, inv = safe.VerificationRun(), Inventory()
    email = "own-AABBCC@example.invalid"
    run.intents.append({"path": "/auth/v1/admin/users", "identity": {"email": email}})
    users = [{"id": "a", "email": "other@example.invalid"}, {"id": "own", "email": email}]
    def request(path, method="GET"):
        if path.startswith("/auth/"):
            if "?page=" in path:
                return 200, json.dumps({"users": capped_auth_page(users, path)}).encode()
            uid = path.rsplit("/", 1)[1]
            found = next((u for u in users if u["id"] == uid), None)
            if method == "DELETE":
                users.remove(found); return 204, b""
            return (200, json.dumps(found).encode()) if found else (404, b"{}")
        return inv(path, method)
    safe.cleanup_fixtures(run, request, tag="AABBCC", source_prefix="P-AABBCC-", truck_codes=["Z-AABBCC"])
    assert [u["id"] for u in users] == ["a"], "lost-response account leaked while cleanup reported complete"

@pytest.mark.parametrize("family,address", [(socket.AF_INET6, "::1"), (socket.AF_INET, "0.0.0.0")])
def test_foreign_listener_on_other_address_is_seen(family, address):
    with socket.socket(family) as listener:
        listener.bind((address, 0)); listener.listen()
        with pytest.raises(safe.VerificationError, match="occupied"):
            safe.require_free_ports([listener.getsockname()[1]])
