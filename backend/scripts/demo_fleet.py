"""Repeatable demo setup for the driver portal: dedicated driver accounts + their own trucks + fresh GPS.

Creates NEW things only. It never touches existing accounts, the seed trucks TR-001..003 or the seed requests.
Everything it makes is recognisable: accounts `demo-<prefix>-driver-N@example.com` (marked `user_metadata.demo_fleet`)
and trucks `<PREFIX>-00N` (default prefix DM). An account or truck that already exists but was NOT made by this tool
(no marker / different registration) is reported and left completely alone.

Needs the service-role key (backend/.env), so only someone with server access can run it. From the backend folder:

    python -m scripts.demo_fleet plan                 # default: show what would happen, change nothing
    python -m scripts.demo_fleet apply                # create accounts, trucks, links and a first GPS point
    python -m scripts.demo_fleet gps                  # refresh GPS for the demo trucks (heartbeat)
    python -m scripts.demo_fleet remove               # delete the demo trucks/accounts if unused, else set trucks OFFLINE
    options: --prefix DM  --count 3  --rotate-passwords (apply only: reset the password of demo accounts this tool created)

Passwords are generated, written to backend/.env.demo.local (git-ignored) and never printed.
GPS goes stale after 2 minutes: run `gps` again, use the dashboard simulator (DEMO_MODE=true) or scripts/simulate_gps.py.
"""
import argparse
import re
import secrets
import sys
from pathlib import Path

from app.fleet import rpc
from app.fleet.errors import FleetError
from app.fleet.services.simulator import depot_for

CREDENTIALS = Path(__file__).resolve().parents[1] / ".env.demo.local"
PREFIX_RE = re.compile(r"^[A-Z]{2,6}$")
AREAS = ("Indiranagar", "Ulsoor", "Domlur")
CAPACITIES = (500, 500, 300)
LOADS = (100, 200, 50)
SEED_CODES = {"TR-001", "TR-002", "TR-003"}


def plan(prefix: str, count: int) -> list[dict]:
    """The accounts and trucks this tool is allowed to manage. Pure: no database, no randomness."""
    if not PREFIX_RE.match(prefix):
        raise ValueError("prefix must be 2-6 capital letters")
    if prefix == "TR":
        raise ValueError("TR is reserved for the seed trucks")
    if not 1 <= count <= 9:
        raise ValueError("count must be between 1 and 9")
    items = []
    for n in range(1, count + 1):
        i = (n - 1) % len(AREAS)
        items.append({
            "n": n, "prefix": prefix, "email": f"demo-{prefix.lower()}-driver-{n}@example.com", "name": f"Demo Driver {n}",
            "truck": f"{prefix}-{n:03d}", "registration": f"KA01{prefix}{n:04d}", "area": AREAS[i],
            "capacity": CAPACITIES[i], "load": LOADS[i], "position": depot_for(AREAS[i]),
        })
    assert not {p["truck"] for p in items} & SEED_CODES      # the seed trucks can never be in the plan
    return items


def find_user(db, email: str):
    page = 1
    while True:
        users = db.auth.admin.list_users(page=page, per_page=100)
        for user in users:
            if (user.email or "").lower() == email.lower():
                return user
        if len(users) < 100:
            return None
        page += 1


def is_ours(user, item) -> bool:
    """Only accounts this tool created carry the marker; anything else with the same email is somebody else's."""
    return ((getattr(user, "user_metadata", None) or {}).get("demo_fleet")) == item["prefix"]


def read_credentials() -> dict[str, str]:
    if not CREDENTIALS.exists():
        return {}
    return dict(line.split("=", 1) for line in CREDENTIALS.read_text(encoding="utf-8").splitlines() if "=" in line)


def write_credentials(values: dict[str, str]) -> None:
    CREDENTIALS.write_text("".join(f"{k}={v}\n" for k, v in sorted(values.items())), encoding="utf-8")


def apply(db, items: list[dict], rotate: bool, say=print) -> None:
    creds = read_credentials()
    for item in items:
        user, key = find_user(db, item["email"]), f"DEMO_{item['prefix']}_DRIVER_{item['n']}"
        if user is not None and not is_ours(user, item):
            say(f"SKIPPED {item['email']}: the account exists but was not created by this tool; nothing about it or its truck was changed")
            continue
        if user is None:
            password = secrets.token_urlsafe(16)
            created = db.auth.admin.create_user({"email": item["email"], "password": password, "email_confirm": True,
                                                 "user_metadata": {"full_name": item["name"], "demo_fleet": item["prefix"]}})
            user = created.user
            creds[f"{key}_EMAIL"], creds[f"{key}_PASSWORD"] = item["email"], password
            say(f"created account {item['email']}")
        elif rotate:
            password = secrets.token_urlsafe(16)
            db.auth.admin.update_user_by_id(user.id, {"password": password})
            creds[f"{key}_EMAIL"], creds[f"{key}_PASSWORD"] = item["email"], password
            say(f"rotated the password of {item['email']}")
        else:
            say(f"account {item['email']} already exists (left unchanged)")
            if f"{key}_PASSWORD" not in creds:
                say("  its password is not in .env.demo.local; re-run apply with --rotate-passwords to set a new one")
        db.table("profiles").update({"role": "driver"}).eq("id", user.id).execute()      # only for accounts made above
        try:
            rpc.call(db, "fleet_create_truck", truck_code=item["truck"], registration=item["registration"],
                     max_capacity_kg=item["capacity"], waste_types=["GENERAL"], home_area=item["area"], actor=None)
            rpc.call(db, "fleet_adjust_load", truck_code=item["truck"], new_load_kg=item["load"], reason="demo setup",
                     actor=None, actor_kind="USER", driver_id=None)
            say(f"created truck {item['truck']} ({item['capacity']} kg, {item['load']} kg loaded)")
        except FleetError as error:
            if error.code != "DUPLICATE_TRUCK":
                raise
            existing = db.table("fleet_trucks").select("registration, driver_id").eq("truck_code", item["truck"]).execute().data or [{}]
            if existing[0].get("registration") != item["registration"] or existing[0].get("driver_id") not in (None, user.id):
                say(f"SKIPPED truck {item['truck']}: it exists and was not created by this tool; left unchanged")
                continue
            say(f"truck {item['truck']} already exists (left unchanged)")
        try:
            rpc.call(db, "fleet_update_truck", truck_code=item["truck"], changes={"driver_id": user.id},
                     cancel_assignments=False, actor=None)
        except FleetError as error:
            say(f"  could not link {item['truck']}: {error.code}")
    write_credentials(creds)
    gps(db, items, say)
    say(f"login details for the demo drivers are in {CREDENTIALS.name} (not printed)")


def gps(db, items: list[dict], say=print) -> None:
    for item in items:
        rows = db.table("fleet_trucks").select("last_lat, last_lon").eq("truck_code", item["truck"]).execute().data or []
        if not rows:
            say(f"truck {item['truck']} does not exist; run apply first")
            continue
        lat, lon = (rows[0]["last_lat"], rows[0]["last_lon"]) if rows[0].get("last_lat") is not None else item["position"]
        result = rpc.call(db, "fleet_record_gps", truck_code=item["truck"], lat=lat, lon=lon, recorded_at=None,
                          source="SIMULATOR", future_tolerance_s=60)
        say(f"GPS for {item['truck']}: {'accepted' if result.get('accepted') else result.get('reason', 'rejected')}")


def remove(db, items: list[dict], say=print) -> None:
    for item in items:
        rows = db.table("fleet_trucks").select("id, registration").eq("truck_code", item["truck"]).execute().data or []
        if rows and rows[0].get("registration") != item["registration"]:
            say(f"SKIPPED truck {item['truck']}: not created by this tool")
            rows = []
        if rows:
            used = db.table("fleet_assignments").select("id").eq("truck_id", rows[0]["id"]).limit(1).execute().data
            if used:
                rpc.call(db, "fleet_update_truck", truck_code=item["truck"], changes={"status": "OFFLINE"},
                         cancel_assignments=True, actor=None)
                say(f"{item['truck']} has history: set OFFLINE and kept (history is never deleted)")
            else:
                tid = rows[0]["id"]
                db.table("fleet_truck_locations").delete().eq("truck_id", tid).execute()
                db.table("audit_logs").delete().eq("entity_type", "truck").eq("entity_id", item["truck"]).execute()
                db.table("fleet_trucks").delete().eq("id", tid).execute()
                say(f"deleted truck {item['truck']}")
        user = find_user(db, item["email"])
        if user is not None and not is_ours(user, item):
            say(f"SKIPPED account {item['email']}: not created by this tool")
        elif user is not None and not rows_with_history(db, user.id):
            db.table("audit_logs").delete().eq("actor_id", user.id).execute()
            db.auth.admin.delete_user(user.id)
            say(f"deleted account {item['email']}")
    creds = {k: v for k, v in read_credentials().items() if not k.startswith(f"DEMO_{items[0]['prefix']}_DRIVER_")}
    if creds:
        write_credentials(creds)
    elif CREDENTIALS.exists():
        CREDENTIALS.unlink()


def rows_with_history(db, user_id: str) -> bool:
    return bool(db.table("fleet_assistance_requests").select("id").eq("driver_id", user_id).limit(1).execute().data)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Demo drivers, trucks and GPS for the fleet module")
    parser.add_argument("command", choices=["plan", "apply", "gps", "remove"], nargs="?", default="plan")
    parser.add_argument("--prefix", default="DM")
    parser.add_argument("--count", type=int, default=3)
    parser.add_argument("--rotate-passwords", action="store_true")
    args = parser.parse_args(argv)
    try:
        items = plan(args.prefix, args.count)
    except ValueError as error:
        parser.error(str(error))
    if args.command == "plan":
        for i in items:
            print(f"{i['email']}  ->  truck {i['truck']} ({i['area']}, {i['capacity']} kg, {i['load']} kg loaded), GPS at {i['position']}")
        print("Nothing was changed. Use `apply` to create these.")
        return 0
    from app.db import get_db
    db = get_db()
    {"apply": lambda: apply(db, items, args.rotate_passwords), "gps": lambda: gps(db, items), "remove": lambda: remove(db, items)}[args.command]()
    return 0


if __name__ == "__main__":
    sys.exit(main())
