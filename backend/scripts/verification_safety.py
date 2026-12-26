"""Shared safety for opt-in WRITE verification tools. No configuration or network work on import."""
import json
import os
from pathlib import Path
import re
import socket
import urllib.error
import urllib.parse
import urllib.request

PROJECT_URL = "https://urhrlenxavrdiwkkrecv.supabase.co"
URL_KEYS = ("DISPATCH_API_URL", "COLLECTION_STATUS_URL", "BIN_API_URL", "BIN_FLEET_URL")


class VerificationError(RuntimeError):
    pass


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def open_no_redirect(request, **kwargs):
    return urllib.request.build_opener(NoRedirect).open(request, **kwargs)


def validate_base(url):
    p = urllib.parse.urlsplit(url)
    if p.username or p.password or p.query or p.fragment or p.path not in ("", "/"):
        raise VerificationError("expected a base URL without credentials, query or path")
    if p.scheme != "https" and not (p.scheme == "http" and p.hostname in ("localhost", "127.0.0.1", "::1")):
        raise VerificationError("HTTPS required except on loopback")
    if not p.hostname:
        raise VerificationError("missing host")


def preflight_config(backend, frontend):
    if any(k in os.environ and os.environ[k] != frontend.get(k, "") for k in ("VITE_SUPABASE_URL", "VITE_SUPABASE_ANON_KEY")):
        raise VerificationError("frontend process and file configuration differ")
    api = os.environ.get("VITE_API_URL", frontend.get("VITE_API_URL")) or "http://localhost:8000"
    if api.rstrip("/") not in ("http://localhost:8000", "http://127.0.0.1:8000"):
        raise VerificationError("verification frontend must target the owned local API")
    if any(backend.get(k) or os.environ.get(k) for k in URL_KEYS):
        raise VerificationError("all integration URLs must be disabled")
    if backend.get("SUPABASE_URL", "").rstrip("/") != PROJECT_URL:
        raise VerificationError("unexpected Supabase project")
    if frontend.get("VITE_SUPABASE_URL", "").rstrip("/") != PROJECT_URL:
        raise VerificationError("frontend/backend project mismatch")
    names = ("DISPATCH_API_KEY", "INTEGRATION_API_KEY", "FLEET_MEMBER1_KEY", "FLEET_GPS_KEY", "BIN_API_KEY")
    keys = [backend.get(k) for k in names]
    if any(k in os.environ and os.environ[k] != backend.get(k, "") for k in (*names, "SUPABASE_URL", "SUPABASE_SERVICE_ROLE_KEY")):
        raise VerificationError("process and file configuration differ")
    if not all(keys) or len(set(keys)) != len(keys):
        raise VerificationError("scoped keys must be configured and distinct")
    if not backend.get("SUPABASE_SERVICE_ROLE_KEY") or not frontend.get("VITE_SUPABASE_ANON_KEY"):
        raise VerificationError("database credentials are missing")


def require_opt_in(argv):
    if not __debug__:
        raise VerificationError("verification must not run with Python optimization")
    argv = list(argv)
    flag = "--i-understand-this-writes-fixtures"
    if flag not in argv:
        raise VerificationError("explicit fixture-write flag required")
    argv.remove(flag)
    return argv


def require_free_ports(ports):
    # Hold all probes together so duplicates and IPv4 loopback listeners fail before process launch.
    # A listener on ::1 or a wildcard address does not make an IPv4 loopback bind fail on every platform: also try to connect.
    for port in ports:
        for family, address in ((socket.AF_INET, "127.0.0.1"), (socket.AF_INET6, "::1")):
            try:
                with socket.socket(family) as probe:
                    probe.settimeout(0.25)
                    listening = probe.connect_ex((address, port)) == 0
            except OSError:
                listening = False             # address family unavailable on this host
            if listening:
                raise VerificationError("a verification port is already occupied")
    sockets = []
    try:
        for port in ports:
            sock = socket.socket()
            sockets.append(sock)
            sock.bind(("127.0.0.1", port))
    except OSError:
        raise VerificationError("a verification port is already occupied") from None
    finally:
        for sock in sockets:
            sock.close()


def stop_writers(processes, stop, ports=()):
    failed = False
    for process in processes:
        try:
            stop(process)
            failed = failed or process.poll() is None
        except Exception:
            failed = True
    if failed:
        raise VerificationError("writers remain active; database cleanup refused")
    # A launcher can exit while its descendant still listens. Do not equate parent exit with shutdown.
    require_free_ports(ports)


def require_stopped_workers(workers):
    if any(worker.is_alive() for worker in workers):
        raise VerificationError("race worker still active; database cleanup refused")


def save_manifest(path, data):
    """Replace only after a complete, flushed write; preserve the last journal on interruption."""
    path = Path(path)
    temporary = path.with_name(path.name + ".tmp")
    with temporary.open("w", encoding="utf8") as output:
        json.dump(data, output, indent=2)
        output.flush()
        os.fsync(output.fileno())
    temporary.replace(path)


def auth_users(fetch):
    """Yield every auth account: read until an EMPTY page, also when the server caps pages below per_page."""
    for page in range(1, 1001):
        status, raw = fetch(f"/auth/v1/admin/users?page={page}&per_page=100")[:2]
        if status != 200:
            raise VerificationError("auth inventory unavailable")
        try:
            users = json.loads(raw).get("users")
        except (TypeError, ValueError, AttributeError):
            raise VerificationError("auth inventory malformed") from None
        if not isinstance(users, list) or any(not isinstance(u, dict) for u in users):
            raise VerificationError("auth inventory malformed")
        if not users:
            return
        yield from users
    raise VerificationError("auth inventory pagination limit")


class VerificationRun:
    def __init__(self, manifest=None):
        self.failures = []
        self.manifest = Path(manifest) if manifest else None
        self.intents = []
        self.completed_cleanup = False

    def check(self, label, passed):
        print(("PASS " if passed else "FAIL ") + label)
        if not passed:
            self.failures.append(label)
        return bool(passed)

    def child(self, result):
        self.check("browser subprocess exit", result.returncode == 0)
        # Browser output can contain payloads/credentials. The JS runner owns screenshots;
        # only its exit status is emitted here.

    def invariant(self, status, raw):
        try:
            good = status == 200 and json.loads(raw) == []
        except (TypeError, ValueError):
            good = False
        return self.check("database capacity invariants empty", good)

    def _save(self):
        if self.manifest:
            save_manifest(self.manifest, {"intents": self.intents, "cleanup_complete": self.completed_cleanup})

    def intent(self, path, method, body):
        if method != "POST" or not isinstance(body, dict):
            return
        # Store only exact fixture business identities, BEFORE the write; never passwords/tokens/keys.
        identity = {k: body[k] for k in ("email", "source", "source_id", "reference", "truck_id") if k in body}
        if identity and (path.endswith("/admin/users") or path.endswith("/dispatch/requests") or path.endswith("/fleet/trucks")):
            entry = {"path": path, "identity": identity}
            if entry not in self.intents:
                self.intents.append(entry)
                self._save()

    def transport(self, url, key, path, method="GET", body=None, extra=None):
        validate_base(url)
        if method == "POST" and path == "/auth/v1/admin/users":
            for user in auth_users(lambda page: self.transport(url, key, page)):
                if user.get("email") == body.get("email"):
                    raise VerificationError("fixture account already exists; no ownership claimed")
        self.intent(path, method, body)
        request = urllib.request.Request(url.rstrip("/") + path, data=json.dumps(body).encode() if body is not None else None,
            headers={"apikey": key, "Authorization": "Bearer " + key, "Content-Type": "application/json", **(extra or {})}, method=method)
        try:
            with open_no_redirect(request, timeout=30) as response:
                status, raw, headers = response.status, response.read(), dict(response.headers)
        except urllib.error.HTTPError as error:
            status, raw, headers = error.code, error.read(), dict(error.headers)
        except OSError:
            raise VerificationError("verification transport failed; inspect the fixture manifest") from None
        if 300 <= status < 400:
            raise VerificationError("redirect refused")
        if method == "DELETE":
            self.check("fixture delete accepted", 200 <= status < 300)
        elif method in ("POST", "PATCH") and not 200 <= status < 300:
            raise VerificationError("required database write or RPC failed")
        return status, raw, headers

    def finish(self, body):
        try:
            body()
        except (Exception, SystemExit) as error:
            # Do not render exceptions: upstream errors can contain credentials or raw user records.
            self.check("verification body completed (" + type(error).__name__ + ")", False)
        if not self.completed_cleanup:
            self.check("cleanup verified", False)
        return 1 if self.failures else 0


def list_rows(request, path):
    """Read until EMPTY, also when server max_rows is below the requested page size."""
    rows, offset = [], 0
    separator = "&" if "?" in path else "?"
    for _ in range(1000):
        status, raw = request(path + separator + f"order=id&limit=100&offset={offset}")[:2]
        if status != 200:
            raise VerificationError("fixture inventory could not be read")
        try:
            page = json.loads(raw)
        except (TypeError, ValueError):
            raise VerificationError("fixture inventory is malformed") from None
        if not isinstance(page, list) or any(not isinstance(r, dict) for r in page):
            raise VerificationError("fixture inventory is malformed")
        if not page:
            return rows
        rows.extend(page)
        offset += len(page)
    raise VerificationError("fixture inventory pagination limit exceeded")


def descendants(request, roots):
    seen, frontier = set(roots), set(roots)
    for _ in range(51):
        if not frontier:
            return sorted(seen)
        following = set()
        ids = sorted(frontier)
        for start in range(0, len(ids), 50):
            path = "/rest/v1/fleet_collection_requests?select=id&parent_request_id=in.(" + ",".join(ids[start:start + 50]) + ")"
            for row in list_rows(request, path):
                if not isinstance(row.get("id"), str):
                    raise VerificationError("child identity missing")
                if row["id"] not in seen:
                    seen.add(row["id"])
                    following.add(row["id"])
        frontier = following
    raise VerificationError("fixture descendant chain exceeds safe depth")


def cleanup_fixtures(run, request, *, tag, source_prefix, truck_codes=(), users=()):
    """Recover lost create responses by exact namespace, then remove descendants before roots.

    request is the script's service-role transport, not a raw SDK. All queries/statuses are checked.
    An incomplete inventory stops deletion rather than guessing at shared ownership.
    """
    if not re.fullmatch(r"[A-Fa-f0-9]{6,16}", tag):
        raise VerificationError("invalid cleanup namespace")
    if (not re.fullmatch(r"[A-Za-z0-9-]+-", source_prefix) or tag.lower() not in source_prefix.lower()
            or any(not re.fullmatch(r"[A-Z0-9-]+", code) or tag.lower() not in code.lower() for code in truck_codes)):
        raise VerificationError("cleanup ownership mismatch")
    def inventory(path):
        return list_rows(request, path)
    roots = inventory(f"/rest/v1/fleet_collection_requests?select=id&source_id=like.{source_prefix}*")
    # Some M3 fixtures use UUID source_id and a tagged reference instead.
    roots += inventory(f"/rest/v1/fleet_collection_requests?select=id&reference=like.{source_prefix}*")
    tids = []
    for code in truck_codes:
        tids += [r["id"] for r in inventory(f"/rest/v1/fleet_trucks?select=id&truck_code=eq.{code}")]
    ids = descendants(request, [r["id"] for r in roots])
    for tid in tids:
        assigned = inventory(f"/rest/v1/fleet_assignments?select=id,request_id&truck_id=eq.{tid}")
        if any(r["request_id"] not in ids for r in assigned):
            raise VerificationError("a foreign request was assigned to a fixture truck; manual recovery required")
    for start in range(0, len(ids), 50):
        chunk = ",".join(ids[start:start + 50])
        assignments = inventory(f"/rest/v1/fleet_assignments?select=id,truck_id&request_id=in.({chunk})")
        if any(a.get("truck_id") not in tids for a in assignments):
            raise VerificationError("fixture request reserved a foreign truck; use approved cancellation before cleanup")
    def delete(path):
        status = request(path, "DELETE")[0]
        if not 200 <= status < 300:
            raise VerificationError("fixture cleanup delete failed")
    for start in range(0, len(ids), 50):
        chunk = ",".join(ids[start:start + 50])
        aids = inventory(f"/rest/v1/fleet_assignments?select=id&request_id=in.({chunk})")
        for a in aids:
            delete(f"/rest/v1/fleet_assistance_requests?assignment_id=eq.{a['id']}")
        delete(f"/rest/v1/fleet_assignments?request_id=in.({chunk})")
        delete(f"/rest/v1/audit_logs?entity_type=eq.collection_request&entity_id=in.({chunk})")
    # All descendant identities were captured before any root could be orphaned.
    for start in range(0, len(ids), 50):
        delete("/rest/v1/fleet_collection_requests?id=in.(" + ",".join(ids[start:start + 50]) + ")")
    for tid in tids:
        delete(f"/rest/v1/fleet_truck_locations?truck_id=eq.{tid}")
        delete(f"/rest/v1/fleet_trucks?id=eq.{tid}")
    for code in truck_codes:
        delete(f"/rest/v1/audit_logs?entity_type=eq.truck&entity_id=eq.{code}")
    # Auth create can time out after committing. Reconcile exact recorded emails, never a broad user prefix.
    user_ids = set(users)
    emails = {i["identity"]["email"] for i in run.intents if "email" in i["identity"]}
    if any(tag.lower() not in email.lower() for email in emails):
        raise VerificationError("auth cleanup ownership mismatch")
    if emails:
        for user in auth_users(request):
            if user.get("email") in emails:
                user_ids.add(user["id"])
    for uid in sorted(user_ids):
        status, raw = request(f"/auth/v1/admin/users/{uid}")[:2]
        if status != 200:
            raise VerificationError("cannot verify account ownership before cleanup")
        user = json.loads(raw)
        if user.get("id") != uid or user.get("email") not in emails:
            raise VerificationError("account ownership mismatch")
        delete(f"/rest/v1/audit_logs?actor_id=eq.{uid}")
        delete(f"/auth/v1/admin/users/{uid}")
        if request(f"/auth/v1/admin/users/{uid}")[0] != 404:
            raise VerificationError("fixture auth account remains or could not be verified absent")
        if inventory(f"/rest/v1/profiles?select=id&id=eq.{uid}"):
            raise VerificationError("fixture profile remains")
    if inventory(f"/rest/v1/fleet_collection_requests?select=id&source_id=like.{source_prefix}*") or inventory(f"/rest/v1/fleet_collection_requests?select=id&reference=like.{source_prefix}*"):
        raise VerificationError("fixture roots remain")
    for rid in ids:
        if inventory(f"/rest/v1/fleet_collection_requests?select=id&id=eq.{rid}"):
            raise VerificationError("fixture descendant remains")
    for code in truck_codes:
        if inventory(f"/rest/v1/fleet_trucks?select=id&truck_code=eq.{code}"):
            raise VerificationError("fixture truck remains")
    run.completed_cleanup = True
    run._save()


def require_fleet_schema(request):
    status, raw = request("/rest/v1/")[:2]
    if status != 200:
        raise VerificationError("schema preflight unavailable")
    try:
        paths = json.loads(raw)["paths"]
    except (TypeError, ValueError, KeyError):
        raise VerificationError("schema preflight malformed") from None
    if not all("/rpc/" + name in paths for name in ("fleet_cancel_request_guarded", "fleet_callback_requeue", "fleet_create_assistance")):
        raise VerificationError("required fleet migration RPCs absent; no fixture writes allowed")


def require_empty_namespace(request, source_prefix, codes):
    for column in ("source_id", "reference"):
        if list_rows(request, f"/rest/v1/fleet_collection_requests?select=id&{column}=like.{source_prefix}*"):
            raise VerificationError("fixture namespace already exists")
    for code in codes:
        if list_rows(request, f"/rest/v1/fleet_trucks?select=id&truck_code=eq.{code}"):
            raise VerificationError("fixture truck already exists")


def seed_snapshot(request):
    """Compare the documented seed business rows; freshness timestamps are deliberately volatile."""
    paths = (
        "fleet_trucks?truck_code=in.(TR-001,TR-002,TR-003)",
        "fleet_collection_requests?public_id=in.(DR-4001,DR-4002,DR-4003,DR-4004)",
        "fleet_assignments?id=in.(f1ee7000-0000-4000-8000-000000000201,f1ee7000-0000-4000-8000-000000000202,f1ee7000-0000-4000-8000-000000000203)",
    )
    result = [list_rows(request, "/rest/v1/" + path + "&select=*") for path in paths]
    if [len(rows) for rows in result] != [3, 4, 3]:
        raise VerificationError("seed baseline inventory is incomplete")
    for row in result[0]:
        row.pop("last_gps_at", None)
    for rows in result:
        for row in rows:
            row.pop("updated_at", None)
    return result
