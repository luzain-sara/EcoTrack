"""Boundary adapters for Member 3 (complaints). The ONLY place that knows their field names.

Verified against origin/rach-m3:
  backend/app/services/dispatch.py        (what they send/expect for recommend + approve)
  backend/app/routers/admin_complaints.py (stores recommended_truck; reads it back)
  backend/app/routers/integrations.py     (callback handler)
  backend/app/schemas.py CollectionStatusUpdate (extra="forbid", notes <= 1000)
"""
from typing import Any

from app.fleet.constants import CALLBACK_STATUSES
from app.fleet.schemas import CollectionStatusPayload, RecommendedTruck

# Citizen-visible text: Member 3 copies `notes` into the citizen's notification.
# Fixed templates only - never driver text, truck codes, driver names or dispatch details.
CALLBACK_NOTES = {
    "IN_PROGRESS": "Collection is in progress.",
    "COLLECTED": "The waste has been collected.",
}


def build_collection_status(source_id: str, request_id: str, status: str) -> dict[str, Any]:
    """Payload for POST /api/integrations/collection-status (exactly four keys)."""
    if status not in CALLBACK_STATUSES:
        raise ValueError(f"Member 3 only accepts {sorted(CALLBACK_STATUSES)}, not {status!r}")
    payload = CollectionStatusPayload(source_id=source_id, request_id=request_id,
                                      status=status, notes=CALLBACK_NOTES[status])
    return payload.model_dump()


def to_member3_truck(candidate: dict[str, Any]) -> dict[str, Any]:
    """Reduce an internal candidate to the six fields Member 3 reads. Rounds eta to whole minutes."""
    return RecommendedTruck(
        truck_id=candidate["truck_id"],
        registration=candidate["registration"],
        driver_name=candidate.get("driver_name"),
        distance_km=round(candidate["distance_km"], 2),
        available_capacity_kg=candidate["available_capacity_kg"],
        eta_minutes=round(candidate["eta_minutes"]),
    ).model_dump()
