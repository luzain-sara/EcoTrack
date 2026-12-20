"""Domain values shared by schemas, services and tests. Keep in sync with the CHECK
constraints in supabase/migrations/002_member2_fleet_dispatch.sql (tests compare them)."""
from typing import Literal

TruckStatus = Literal["ACTIVE", "UNAVAILABLE", "OFFLINE", "MAINTENANCE"]
Freshness = Literal["FRESH", "STALE", "NO_FIX"]
GpsSource = Literal["SIMULATOR", "DRIVER_PHONE", "API"]
WasteType = Literal["GENERAL", "HAZARDOUS"]

# Sources other modules may send. DRIVER_ASSISTANCE is created internally only.
ExternalSource = Literal["SMART_BIN", "CITIZEN_COMPLAINT"]
RequestSource = Literal["SMART_BIN", "CITIZEN_COMPLAINT", "DRIVER_ASSISTANCE"]
RequestStatus = Literal["OPEN", "PENDING_APPROVAL", "NO_TRUCK_AVAILABLE", "ASSIGNED",
                        "IN_PROGRESS", "COLLECTED", "CANCELLED"]
AssignmentStatus = Literal["ASSIGNED", "ACCEPTED", "EN_ROUTE", "ARRIVED",
                           "COMPLETED", "CANCELLED", "DECLINED"]
Priority = Literal["LOW", "MEDIUM", "HIGH"]
AssistanceKind = Literal["EXTRA_WASTE", "TRUCK_FULL", "BREAKDOWN", "OTHER"]
Activity = Literal["IDLE", "EN_ROUTE", "AT_SITE"]            # derived, never stored
RoutingMethod = Literal["ROAD_OSRM", "STRAIGHT_LINE_ESTIMATE"]

# Same values as Member 3's ComplaintCategory (app.constants) - a test checks this stays true.
WASTE_CATEGORIES = frozenset({
    "OVERFLOWING_BIN", "UNCOLLECTED_GARBAGE", "MISSED_COLLECTION",
    "ILLEGAL_DUMPING", "ROAD_DUMPING", "HAZARDOUS_WASTE", "OTHER",
})
# Member 3's IncidentCategory minus OTHER (which is also a waste category): never dispatchable.
SERIOUS_INCIDENT_CATEGORIES = frozenset({
    "SUSPICIOUS_OBJECT", "POSSIBLE_HUMAN_REMAINS", "BIOMEDICAL_WASTE", "CHEMICAL_HAZARD",
})

ACTIVE_ASSIGNMENT_STATUSES = frozenset({"ASSIGNED", "ACCEPTED", "EN_ROUTE", "ARRIVED"})
TERMINAL_ASSIGNMENT_STATUSES = frozenset({"COMPLETED", "CANCELLED", "DECLINED"})

# Statuses Member 3's callback accepts (CollectionStatusUpdate). Do not extend without them.
CALLBACK_STATUSES = frozenset({"IN_PROGRESS", "COLLECTED"})

# BR-08: used only when the caller sends no estimate (kg)
CATEGORY_DEFAULT_KG: dict[str, float] = {
    "OVERFLOWING_BIN": 120, "UNCOLLECTED_GARBAGE": 150, "MISSED_COLLECTION": 200,
    "ILLEGAL_DUMPING": 250, "ROAD_DUMPING": 200, "HAZARDOUS_WASTE": 100, "OTHER": 100,
}
MIN_ESTIMATE_KG = 0.01      # the smallest weight numeric(9,2) can store; anything below rounds to 0.00 and the table CHECK (> 0) would fire
MAX_ESTIMATE_KG = 2000
