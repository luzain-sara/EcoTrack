"""Pydantic contract models for the fleet module (docs/member2/API_CONTRACT.md).

Conventions: weights are float kg rounded to 2 dp (JSON numbers, not strings);
timestamps are timezone-aware, normalised to UTC and serialised with a trailing Z.
Phase 1 defines the shapes only; endpoints using them are added in later phases.
"""
from datetime import datetime
from typing import Annotated

from pydantic import (computed_field, AfterValidator, AwareDatetime, BaseModel, ConfigDict, Field,
                      field_validator, model_validator)

from app.fleet.constants import (MAX_ESTIMATE_KG, MIN_ESTIMATE_KG, SERIOUS_INCIDENT_CATEGORIES, WASTE_CATEGORIES,
                                 Activity, AssignmentStatus, AssistanceKind, ExternalSource, Freshness, GpsSource,
                                 Priority, RequestStatus, RoutingMethod, TruckStatus, WasteType)
from app.fleet.domain import available_capacity_kg, capacity_violations, to_utc

Kg = Annotated[float, AfterValidator(lambda v: round(v, 2))]
UtcDatetime = Annotated[AwareDatetime, AfterValidator(to_utc)]
Latitude = Annotated[float, Field(ge=-90, le=90)]
Longitude = Annotated[float, Field(ge=-180, le=180)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class _Out(BaseModel):
    """Responses: consumers must ignore unknown fields (additive-only contract)."""
    model_config = ConfigDict(str_strip_whitespace=True)


# ------------------------------------------------------------------ requests in
class DispatchRequestCreate(BaseModel):
    """POST /api/dispatch/requests. Member 3's current payload is valid as-is [VERIFIED].

    Unknown fields are ignored (callers may add fields); the idempotency key is
    (source, source_id)."""
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    source: ExternalSource
    source_id: str = Field(min_length=1, max_length=64)
    reference: str | None = Field(None, max_length=64)
    latitude: Latitude
    longitude: Longitude
    category: str
    priority: Priority = "MEDIUM"
    estimated_quantity_kg: float | None = Field(None, ge=MIN_ESTIMATE_KG, le=MAX_ESTIMATE_KG)   # additive, optional; floor = what numeric(9,2) can store
    area: str | None = Field(None, max_length=120)
    address: str | None = Field(None, max_length=300)

    @field_validator("estimated_quantity_kg")
    @classmethod
    def stored_precision(cls, value: float | None) -> float | None:
        """Round to the 2 decimals the column stores BEFORE the call, so a repeat with `180.126` equals the stored `180.13`
        (003 compares the raw parameter with the rounded column: an unrounded repeat looked like a change every time)."""
        return None if value is None else round(value, 2)

    @field_validator("category")
    @classmethod
    def category_must_be_waste(cls, value: str) -> str:
        if value in SERIOUS_INCIDENT_CATEGORIES:
            raise ValueError("SERIOUS_INCIDENT_NOT_DISPATCHABLE: serious incidents are never dispatched as waste")
        if value not in WASTE_CATEGORIES:
            raise ValueError(f"category must be one of {sorted(WASTE_CATEGORIES)}")
        return value

    @property
    def idempotency_key(self) -> tuple[str, str]:
        return (self.source, self.source_id)


class ApproveBody(_Strict):
    """Optional body of POST .../approve (Member 3 sends none)."""
    truck_id: str | None = Field(None, max_length=20)
    approved_by: str | None = Field(None, max_length=120)   # caller-asserted when the call uses a key
    recommendation_version: int | None = Field(None, ge=0)   # optional guard against approving a stale quote


class RequeueBody(_Strict):
    """POST /api/dispatch/callbacks/{request_id}/requeue (staff). `status` is the parked callback the operator saw."""
    status: Annotated[str, Field(pattern="^(IN_PROGRESS|COLLECTED)$")]
    reason: str = Field(min_length=1, max_length=200)


class CancelBody(_Strict):
    reason: str = Field(min_length=1, max_length=500)
    cancelled_by: str | None = Field(None, max_length=120)


class GpsUpdate(_Strict):
    latitude: Latitude
    longitude: Longitude
    recorded_at: UtcDatetime | None = None      # default: server time
    source: GpsSource = "API"


# ------------------------------------------------------------------ responses out
class RejectionReason(_Out):
    code: str
    message: str


class RejectedTruck(_Out):
    truck_id: str
    reasons: list[RejectionReason]


class RecommendedTruck(_Out):
    """EXACTLY the fields Member 3 reads and stores [VERIFIED services/dispatch.py, admin_complaints.py].
    Kept slim on purpose: Member 3 stores this whole object, and shows registration and
    eta_minutes to citizens once assigned."""
    truck_id: str
    registration: str
    driver_name: str | None = None
    distance_km: float
    available_capacity_kg: Kg
    eta_minutes: int


class Candidate(_Out):
    rank: int
    truck_id: str
    registration: str
    driver_name: str | None = None
    distance_km: float
    eta_minutes: float
    available_capacity_kg: Kg
    available_after_kg: Kg
    score: float
    reasons: list[str]


class DispatchRequestResponse(_Out):
    request_id: str                                   # DR-5001: stable for the life of the request
    status: RequestStatus
    is_new: bool
    recommended_truck: RecommendedTruck | None        # null = no truck available (HTTP 200, not an error)
    estimated_quantity_kg: Kg
    estimated_quantity_source: str
    candidates: list[Candidate] = []
    rejected: list[RejectedTruck] = []
    routing_method: RoutingMethod | None = None       # None when no recommendation was computed (assigned/in-progress)
    routing_fallback_reason: str | None = None
    recommendation_version: int = 0
    recommended_at: UtcDatetime | None = None


class AssignmentOut(_Out):
    id: str
    truck_id: str
    status: AssignmentStatus
    reserved_kg: Kg


class LocationOut(_Out):
    latitude: Latitude
    longitude: Longitude
    recorded_at: UtcDatetime
    age_seconds: int
    freshness: Freshness
    source: GpsSource


class GpsResult(_Out):
    accepted: bool
    freshness: Freshness | None = None
    reason: str | None = None
    last_recorded_at: UtcDatetime | None = None


class TruckOut(_Out):
    truck_id: str
    registration: str
    status: TruckStatus
    activity: Activity = "IDLE"
    max_capacity_kg: Kg
    current_load_kg: Kg
    reserved_kg: Kg
    waste_types: list[WasteType] = ["GENERAL"]
    home_area: str | None = None
    location: LocationOut | None = None
    active_assignments: int = 0
    driver_id: str | None = None
    driver_name: str | None = None
    last_gps_at: UtcDatetime | None = None

    @model_validator(mode="after")
    def capacity_invariant(self):
        problems = capacity_violations(self.max_capacity_kg, self.current_load_kg, self.reserved_kg)
        if problems:
            raise ValueError("; ".join(problems))
        return self

    @computed_field  # serialized, as API_CONTRACT promises
    @property
    def available_capacity_kg(self) -> float:
        return available_capacity_kg(self.max_capacity_kg, self.current_load_kg, self.reserved_kg)

    @computed_field  # serialized, as API_CONTRACT promises
    @property
    def utilization_pct(self) -> float:
        return round(100 * self.current_load_kg / self.max_capacity_kg, 1)

    @computed_field  # serialized, as API_CONTRACT promises
    @property
    def committed_pct(self) -> float:
        return round(100 * (self.current_load_kg + self.reserved_kg) / self.max_capacity_kg, 1)


# ------------------------------------------------------------------ outbound to Member 3
class CollectionStatusPayload(_Strict):
    """What we send to Member 3's POST /api/integrations/collection-status.

    Frozen to their CollectionStatusUpdate (extra="forbid", notes <= 1000). Their service
    copies `notes` into citizen-visible text, so it is always a fixed template, never
    driver text or dispatch internals."""
    source_id: str
    request_id: str
    status: Annotated[str, Field(pattern="^(IN_PROGRESS|COLLECTED)$")]
    notes: str | None = Field(None, max_length=1000)


def utc_iso(value: datetime) -> str:
    """Serialise like the API does (UTC, trailing Z)."""
    return to_utc(value).isoformat().replace("+00:00", "Z")


# ------------------------------------------------------------------ Phase 2 request bodies
# Starts with a letter or digit: Member 3 reads truck codes with ^[A-Za-z0-9][A-Za-z0-9_.-]{0,31}$ (same rule as migration 007's CHECK)
TruckCode = Annotated[str, Field(pattern=r"^[A-Z0-9][A-Z0-9-]{1,19}$")]


class TruckCreate(_Strict):
    truck_id: TruckCode
    registration: str = Field(min_length=3, max_length=20)
    max_capacity_kg: float = Field(gt=0, le=100000)
    waste_types: list[WasteType] = Field(default_factory=lambda: ["GENERAL"], min_length=1)
    home_area: str | None = Field(None, max_length=120)


class TruckPatch(_Strict):
    """Only these fields can change. reserved_kg / current_load_kg / GPS are impossible here
    (extra='forbid'); load has its own endpoint and reservations only move through assignments."""
    status: TruckStatus | None = None
    max_capacity_kg: float | None = Field(None, gt=0, le=100000)
    waste_types: list[WasteType] | None = Field(None, min_length=1)
    home_area: str | None = Field(None, max_length=120)
    registration: str | None = Field(None, min_length=3, max_length=20)
    driver_id: str | None = None
    cancel_assignments: bool = False


class LoadAdjustment(_Strict):
    new_load_kg: float = Field(ge=0, le=100000)
    reason: str = Field(min_length=1, max_length=200)


class CompleteBody(_Strict):
    actual_kg: float = Field(ge=MIN_ESTIMATE_KG, le=100000)     # numeric(9,2): below 0.01 would be stored as 0.00
    leftover_kg: float = Field(0, ge=0, le=5000)                # below 0.005 rounds to 0 (no leftover child), never to a failing 0.00 child

    @field_validator("actual_kg", "leftover_kg")
    @classmethod
    def stored_precision(cls, value: float) -> float:
        return round(value, 2)


class DeclineBody(_Strict):
    reason: str | None = Field(None, max_length=200)


class AssistanceBody(_Strict):
    assignment_id: str
    kind: AssistanceKind
    estimated_extra_kg: float | None = Field(None, ge=MIN_ESTIMATE_KG, le=5000)
    note: str | None = Field(None, max_length=500)

    @field_validator("estimated_extra_kg")
    @classmethod
    def stored_precision(cls, value: float | None) -> float | None:
        return None if value is None else round(value, 2)
