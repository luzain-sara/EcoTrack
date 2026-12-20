"""Hard eligibility filters (BR-05). Pure: no I/O, `now` is injected.

The reason codes are EXACTLY the ones fleet_approve_assignment (SQL) returns, so a candidate that
passes here but fails at approval time (capacity taken in between) fails with a code the UI already
knows. tests/fleet_vectors.json is run through BOTH this module and the SQL function.
"""
from dataclasses import dataclass
from datetime import datetime

from app.fleet.domain import available_capacity_kg, gps_freshness


@dataclass(frozen=True)
class TruckFacts:
    code: str
    registration: str
    status: str
    max_capacity_kg: float
    current_load_kg: float
    reserved_kg: float
    waste_types: tuple[str, ...]
    lat: float | None
    lon: float | None
    gps_at: datetime | None
    driver_id: str | None
    driver_name: str | None
    driver_is_driver: bool          # the linked profile exists AND has role 'driver' (E6)
    active_assignments: int
    has_active_for_request: bool = False

    @property
    def available_kg(self) -> float:
        return available_capacity_kg(self.max_capacity_kg, self.current_load_kg, self.reserved_kg)


@dataclass(frozen=True)
class Reason:
    code: str
    message: str


def required_waste_type(category: str) -> str:
    return "HAZARDOUS" if category == "HAZARDOUS_WASTE" else "GENERAL"


def evaluate(truck: TruckFacts, *, category: str, required_kg: float, now: datetime,
             stale_after_seconds: int, max_active: int) -> list[Reason]:
    """Every rule that fails (empty list = eligible). E1..E7 of BR-05."""
    out: list[Reason] = []
    if truck.status != "ACTIVE":                                                        # E1
        out.append(Reason("TRUCK_NOT_ACTIVE", f"Truck status is {truck.status}"))
    freshness = gps_freshness(truck.gps_at, None, now, stale_after_seconds)             # E2
    if freshness != "FRESH" or truck.lat is None or truck.lon is None:
        out.append(Reason("GPS_NOT_FRESH", "No GPS position has been received" if freshness == "NO_FIX"
                          else f"GPS position is older than {stale_after_seconds} seconds"))
    if not (truck.driver_id and truck.driver_is_driver):                                # E6
        out.append(Reason("NO_DRIVER", "No driver is linked to this truck"))
    if required_waste_type(category) not in truck.waste_types:                          # E5
        out.append(Reason("WASTE_TYPE_MISMATCH", "Truck cannot carry this waste type"))
    if truck.active_assignments >= max_active:                                          # E4
        out.append(Reason("TOO_MANY_ASSIGNMENTS", "Truck already has the maximum number of active tasks"))
    if required_kg > truck.max_capacity_kg:                                             # E3
        out.append(Reason("EXCEEDS_MAX_CAPACITY",
                          f"Needs {required_kg:g} kg but the truck holds at most {truck.max_capacity_kg:g} kg; split the job"))
    elif truck.available_kg < required_kg:
        out.append(Reason("INSUFFICIENT_CAPACITY",
                          f"Needs {required_kg:g} kg but only {truck.available_kg:g} kg free "
                          f"({truck.max_capacity_kg:g} max − {truck.current_load_kg:g} load − {truck.reserved_kg:g} reserved)"))
    if truck.has_active_for_request:                                                    # E7
        out.append(Reason("ALREADY_ASSIGNED_TO_REQUEST", "This truck already has an active assignment for the request"))
    return out
