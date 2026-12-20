"""Command-line GPS simulator: walks trucks along a straight route and posts their position.

Uses the GPS integration key (FLEET_GPS_KEY from backend/.env) against /api/fleet/trucks/{code}/location. That key
can ONLY ingest GPS. Nothing is sent unless you pass --send, so the default run just prints the plan.

    python -m scripts.simulate_gps --route DM-001:12.9719,77.6412>12.9784,77.6408                # dry run
    python -m scripts.simulate_gps --route DM-001:12.9719,77.6412>12.9784,77.6408 --send --interval 5
    options: --api http://localhost:8000  --step-m 250  --ticks 0 (0 = until arrival + 3 heartbeats)

Deterministic: the same route and step always produce the same points. Stops on Ctrl+C.
"""
import argparse
import json
import re
import sys
import time
import urllib.error
import urllib.request

from app.fleet.services.simulator import DEFAULT_STEP_M, MAX_STEP_M, MIN_STEP_M, step_towards

ROUTE_RE = re.compile(r"^([A-Z0-9-]{2,20}):(-?\d+(?:\.\d+)?),(-?\d+(?:\.\d+)?)>(-?\d+(?:\.\d+)?),(-?\d+(?:\.\d+)?)$")
HEARTBEATS_AFTER_ARRIVAL = 3


def parse_route(text: str) -> dict:
    match = ROUTE_RE.match(text)
    if not match:
        raise ValueError(f"bad route {text!r}; expected CODE:lat,lon>lat,lon")
    code, *numbers = match.groups()
    a, b, c, d = map(float, numbers)
    if not (abs(a) <= 90 and abs(c) <= 90 and abs(b) <= 180 and abs(d) <= 180):
        raise ValueError("coordinates out of range")
    return {"truck": code, "start": (a, b), "end": (c, d)}


def points(route: dict, step_m: int, max_ticks: int = 0):
    """Yield the positions a truck reports, one per tick; then a few heartbeats at the destination."""
    position, tick, arrived_ticks = route["start"], 0, 0
    while True:
        move = step_towards(position, route["end"], step_m)
        position = (move.latitude, move.longitude)
        tick += 1
        yield tick, position, move.arrived
        arrived_ticks += 1 if move.arrived else 0
        if (max_ticks and tick >= max_ticks) or arrived_ticks > HEARTBEATS_AFTER_ARRIVAL:
            return


def post(api: str, key: str, code: str, position) -> str:
    body = json.dumps({"latitude": position[0], "longitude": position[1], "source": "SIMULATOR"}).encode()
    request = urllib.request.Request(f"{api.rstrip('/')}/api/fleet/trucks/{code}/location", data=body, method="POST",
                                     headers={"Content-Type": "application/json", "X-Integration-Key": key})
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return json.loads(response.read().decode()).get("reason") or "accepted"
    except urllib.error.HTTPError as error:
        return f"HTTP {error.code}"
    except OSError as error:
        return f"unreachable ({type(error).__name__})"


def main(argv=None, sender=post, sleep=time.sleep, say=print) -> int:
    parser = argparse.ArgumentParser(description="Simulate truck GPS along a straight route")
    parser.add_argument("--route", action="append", required=True, help="CODE:lat,lon>lat,lon (repeatable)")
    parser.add_argument("--api", default="http://localhost:8000")
    parser.add_argument("--step-m", type=int, default=DEFAULT_STEP_M)
    parser.add_argument("--interval", type=float, default=5.0)
    parser.add_argument("--ticks", type=int, default=0)
    parser.add_argument("--send", action="store_true", help="actually post to the API (default: print only)")
    args = parser.parse_args(argv)
    if not MIN_STEP_M <= args.step_m <= MAX_STEP_M:
        parser.error(f"--step-m must be {MIN_STEP_M}-{MAX_STEP_M}")
    try:
        routes = [parse_route(r) for r in args.route]
    except ValueError as error:
        parser.error(str(error))
    key = ""
    if args.send:
        from app.fleet.settings import get_fleet_settings
        key = get_fleet_settings().fleet_gps_key
        if not key:
            say("FLEET_GPS_KEY is not set in backend/.env; nothing was sent.")
            return 1
    streams = [(r, points(r, args.step_m, args.ticks)) for r in routes]
    try:
        while streams:
            for route, stream in list(streams):
                step = next(stream, None)
                if step is None:
                    streams.remove((route, stream))
                    continue
                tick, position, arrived = step
                outcome = sender(args.api, key, route["truck"], position) if args.send else "not sent (dry run)"
                say(f"{route['truck']} tick {tick}: {position[0]:.6f},{position[1]:.6f}{' (at destination)' if arrived else ''} -> {outcome}")
            if streams and args.send:
                sleep(args.interval)
    except KeyboardInterrupt:
        say("stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
