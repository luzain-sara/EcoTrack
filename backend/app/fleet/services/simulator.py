"""Deterministic GPS simulator (DEMO_MODE only). Pure movement maths; the router does the I/O.

Same inputs always give the same output: a truck walks in a straight line toward its target at a fixed
number of metres per tick (no randomness), so a demo can be replayed. Positions are Bengaluru depots
keyed by the truck's home area, so a truck with no GPS yet appears in a sensible place.
"""
import math
from dataclasses import dataclass

from app.fleet.services.routing import EARTH_RADIUS_KM, haversine_km

# (latitude, longitude) of each demo area; the same coordinates as the demo seed (docs/member2/PRD.md)
DEPOTS: dict[str, tuple[float, float]] = {
    "indiranagar": (12.9719, 77.6412),
    "ulsoor": (12.9805, 77.6340),
    "domlur": (12.9609, 77.6387),
}
DEFAULT_DEPOT = (12.9716, 77.5946)        # central Bengaluru

DEFAULT_STEP_M = 250
MIN_STEP_M, MAX_STEP_M = 50, 2000
MAX_TRUCKS_PER_TICK = 20


def depot_for(home_area: str | None) -> tuple[float, float]:
    return DEPOTS.get((home_area or "").strip().lower(), DEFAULT_DEPOT)


def distance_m(a: tuple[float, float], b: tuple[float, float]) -> float:
    return haversine_km(a[0], a[1], b[0], b[1]) * 1000


@dataclass(frozen=True)
class Move:
    latitude: float
    longitude: float
    moved_m: float
    remaining_m: float
    arrived: bool


def step_towards(position: tuple[float, float], target: tuple[float, float], step_m: float) -> Move:
    """Advance up to `step_m` metres in a straight line; snap to the target when it is within one step."""
    remaining = distance_m(position, target)
    if remaining <= step_m:
        return Move(target[0], target[1], round(remaining, 1), 0.0, True)
    fraction = step_m / remaining
    lat = position[0] + (target[0] - position[0]) * fraction
    lon = position[1] + (target[1] - position[1]) * fraction
    return Move(round(lat, 6), round(lon, 6), float(step_m), round(remaining - step_m, 1), False)


def metres_per_degree_lat() -> float:
    return math.pi * EARTH_RADIUS_KM * 1000 / 180
