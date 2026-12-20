"""Deterministic ranking (BR-06). Pure.

score = eta_minutes + workload_penalty + tight_fit_penalty            (lower is better)
  workload_penalty = active_assignments x W(priority)   W = 1.5 HIGH / 3 MEDIUM / 6 LOW
  tight_fit_penalty = 2 when the truck would be left with strictly under 10 % of max capacity free
Scores are rounded to 2 dp BEFORE comparison; ties break on the lower truck code.
"""
from dataclasses import dataclass

WORKLOAD_PER_TASK = {"HIGH": 1.5, "MEDIUM": 3.0, "LOW": 6.0}
TIGHT_FIT_PENALTY = 2.0
TIGHT_FIT_FRACTION = 0.10


@dataclass(frozen=True)
class Scored:
    code: str
    registration: str
    driver_name: str | None
    distance_km: float
    eta_minutes: float
    available_kg: float
    available_after_kg: float
    active_assignments: int
    workload_penalty: float
    tight_fit_penalty: float
    score: float


def score_truck(*, code, registration, driver_name, distance_km, eta_minutes, available_kg, required_kg,
                max_capacity_kg, active_assignments, priority) -> Scored:
    eta = round(eta_minutes, 2)
    after = round(available_kg - required_kg, 2)
    workload = round(active_assignments * WORKLOAD_PER_TASK[priority], 2)
    tight = TIGHT_FIT_PENALTY if after < TIGHT_FIT_FRACTION * max_capacity_kg else 0.0
    return Scored(code, registration, driver_name, round(distance_km, 2), eta, available_kg, after,
                  active_assignments, workload, tight, round(eta + workload + tight, 2))


def rank(scored: list[Scored]) -> list[Scored]:
    return sorted(scored, key=lambda s: (s.score, s.code))


def explain(s: Scored, *, rank_no: int, required_kg: float, method: str) -> list[str]:
    """Templated sentences from structured numbers (never free text)."""
    how = "road estimate" if method == "ROAD_OSRM" else "straight-line estimate"
    lines = [f"{'Closest eligible truck' if rank_no == 1 else 'Eligible truck'}: about {round(s.eta_minutes)} min "
             f"({s.distance_km:.1f} km, {how})",
             f"Has {s.available_kg:g} kg free; this job needs {required_kg:g} kg, leaving {s.available_after_kg:g} kg"]
    if s.active_assignments:
        lines.append(f"Carries {s.active_assignments} other active task{'s' if s.active_assignments != 1 else ''} "
                     f"(+{s.workload_penalty:g} min workload penalty)")
    if s.tight_fit_penalty:
        lines.append(f"Would be left with under 10% free capacity (+{s.tight_fit_penalty:g} min penalty)")
    return lines
