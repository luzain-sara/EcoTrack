"""Allowed values. Keep in sync with the CHECK constraints in the SQL migration
and with frontend/src/lib/constants.js."""
from typing import Literal

ComplaintCategory = Literal[
    "OVERFLOWING_BIN", "UNCOLLECTED_GARBAGE", "MISSED_COLLECTION",
    "ILLEGAL_DUMPING", "ROAD_DUMPING", "HAZARDOUS_WASTE", "OTHER",
]
ComplaintStatus = Literal[
    "SUBMITTED", "UNDER_REVIEW", "VERIFIED", "ASSIGNED",
    "IN_PROGRESS", "RESOLVED", "REJECTED", "DUPLICATE",
]
Priority = Literal["LOW", "MEDIUM", "HIGH"]
IncidentCategory = Literal[
    "SUSPICIOUS_OBJECT", "POSSIBLE_HUMAN_REMAINS", "BIOMEDICAL_WASTE",
    "CHEMICAL_HAZARD", "OTHER",
]
IncidentStatus = Literal["SUBMITTED", "UNDER_REVIEW", "REFERRED", "CLOSED", "REJECTED"]

# current status -> statuses it may move to
COMPLAINT_TRANSITIONS: dict[str, set[str]] = {
    "SUBMITTED": {"UNDER_REVIEW", "VERIFIED", "REJECTED", "DUPLICATE"},
    "UNDER_REVIEW": {"VERIFIED", "REJECTED", "DUPLICATE"},
    "VERIFIED": {"ASSIGNED", "REJECTED", "DUPLICATE"},  # ASSIGNED only via dispatch approval
    # ASSIGNED may be rejected / marked duplicate ONLY through the verify endpoint, which first has
    # Member 2 cancel the request and release the truck's reserved capacity (M3-R3). Once the truck is
    # collecting (IN_PROGRESS) or the waste is collected there is deliberately no way out but RESOLVED:
    # cancelling a collection that is under way needs a business rule nobody has agreed yet.
    "ASSIGNED": {"IN_PROGRESS", "REJECTED", "DUPLICATE"},
    "IN_PROGRESS": {"RESOLVED"},
    "RESOLVED": set(),
    "REJECTED": set(),
    "DUPLICATE": set(),
}

# REFERRED is only reachable through the referral endpoint
INCIDENT_TRANSITIONS: dict[str, set[str]] = {
    "SUBMITTED": {"UNDER_REVIEW"},
    "UNDER_REVIEW": {"REFERRED", "CLOSED", "REJECTED"},
    "REFERRED": {"CLOSED"},
    "CLOSED": set(),
    "REJECTED": set(),
}

SIMULATION_DISCLAIMER = (
    "SIMULATED referral - college prototype. No FIR has been filed, no police "
    "case has been registered and no police system has been contacted."
)
