"""Request and response models. Response models also act as a filter: fields not
listed here are never sent to the client."""
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.constants import ComplaintStatus, IncidentStatus, Priority


class _Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


# ---------- users ----------
class ProfileOut(BaseModel):
    id: str
    email: str | None = None
    full_name: str
    phone: str | None = None
    ward: str | None = None
    role: str
    is_incident_officer: bool = False
    created_at: str


class ProfileUpdate(_Input):
    """`role` is deliberately absent; extra="forbid" rejects attempts to send it."""

    full_name: str | None = Field(None, min_length=2, max_length=120)
    phone: str | None = Field(None, pattern=r"^$|^\+?[0-9 \-]{7,15}$")
    ward: str | None = Field(None, max_length=120)


# ---------- complaints ----------
class ComplaintSummary(BaseModel):
    id: str
    tracking_id: str
    category: str
    description: str
    address: str
    area: str | None = None
    latitude: float
    longitude: float
    status: str
    created_at: str
    updated_at: str


class Citizen(BaseModel):
    full_name: str | None = None
    phone: str | None = None


class AdminComplaintSummary(ComplaintSummary):
    priority: str
    bin_id: str | None = None
    citizen: Citizen | None = None


class ComplaintPage(BaseModel):
    items: list[AdminComplaintSummary]
    total: int


class ImageOut(BaseModel):
    id: str
    url: str | None = None


class HistoryOut(BaseModel):
    id: int
    event_type: str = "STATUS_CHANGE"
    old_status: str | None = None
    new_status: str | None = None
    note: str | None = None
    is_internal: bool = False
    created_at: str


class ComplaintDetail(ComplaintSummary):
    bin_id: str | None = None
    rejection_reason: str | None = None
    duplicate_of_tracking_id: str | None = None
    resolution_notes: str | None = None
    resolved_at: str | None = None
    collection: dict[str, Any] | None = None  # truck info, only after dispatch approval
    images: list[ImageOut] = []
    history: list[HistoryOut] = []
    # ---- filled in for admins only ----
    priority: str | None = None
    citizen: Citizen | None = None
    dispatch: dict[str, Any] | None = None
    bin_info: dict[str, Any] | None = None


class ComplaintCreated(BaseModel):
    id: str
    tracking_id: str
    status: str
    created_at: str


class ComplaintStats(BaseModel):
    total: int
    pending: int
    under_review: int
    in_progress: int
    resolved: int
    closed_without_action: int


class ComplaintUpdate(_Input):
    status: ComplaintStatus | None = None
    priority: Priority | None = None
    bin_id: str | None = Field(None, max_length=40)
    internal_note: str | None = Field(None, min_length=1, max_length=1000)
    resolution_notes: str | None = Field(None, max_length=1000)

    @model_validator(mode="after")
    def something_to_change(self):
        if not self.model_dump(exclude_none=True):
            raise ValueError("Nothing to update")
        return self


class VerifyRequest(_Input):
    decision: str = Field(pattern="^(VERIFIED|REJECTED|DUPLICATE)$")
    note: str | None = Field(None, max_length=1000)
    duplicate_of: str | None = Field(None, max_length=40, description="Tracking ID, e.g. BLR-CMP-1001")

    @model_validator(mode="after")
    def required_fields(self):
        if self.decision == "REJECTED" and not self.note:
            raise ValueError("A reason (note) is required when rejecting")
        if self.decision == "DUPLICATE" and not self.duplicate_of:
            raise ValueError("duplicate_of is required when marking as duplicate")
        return self


class CollectionStatusUpdate(_Input):
    """Sent by Member 2's dispatch service."""

    source_id: str
    request_id: str
    status: str = Field(pattern="^(IN_PROGRESS|COLLECTED)$")
    notes: str | None = Field(None, max_length=1000)


# ---------- incidents ----------
class IncidentCreated(BaseModel):
    id: str
    tracking_id: str
    status: str
    created_at: str


class IncidentSummary(BaseModel):
    id: str
    tracking_id: str
    category: str
    address: str
    area: str | None = None
    status: str
    immediate_danger: bool
    created_at: str
    updated_at: str


class IncidentDetail(IncidentSummary):
    description: str
    latitude: float
    longitude: float
    history: list[HistoryOut] = []
    referral_reference: str | None = None
    # ---- filled in for incident officers only ----
    reporter: Citizen | None = None
    evidence_url: str | None = None
    referral: dict[str, Any] | None = None


class IncidentStatusUpdate(_Input):
    status: IncidentStatus
    note: str = Field(min_length=3, max_length=1000)
    note_visible_to_reporter: bool = False


class ReferralRequest(_Input):
    police_station: str = Field(min_length=3, max_length=200)
    summary: str = Field(min_length=10, max_length=2000)


# ---------- notifications ----------
class NotificationOut(BaseModel):
    id: str
    title: str
    message: str
    link: str | None = None
    is_read: bool
    created_at: str


class NotificationPage(BaseModel):
    items: list[NotificationOut]
    unread_count: int


class NotificationUpdate(_Input):
    is_read: bool
