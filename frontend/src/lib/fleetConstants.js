// Member 2 (fleet / dispatch). Keep in sync with backend/app/fleet/constants.py.

export const TRUCK_STATUSES = {
  ACTIVE: 'Active', UNAVAILABLE: 'Unavailable', OFFLINE: 'Offline', MAINTENANCE: 'Maintenance',
}

export const REQUEST_STATUSES = {
  OPEN: 'Open', PENDING_APPROVAL: 'Awaiting approval', NO_TRUCK_AVAILABLE: 'No truck available',
  ASSIGNED: 'Assigned', IN_PROGRESS: 'In progress', COLLECTED: 'Collected', CANCELLED: 'Cancelled',
}

export const ASSIGNMENT_STATUSES = {
  ASSIGNED: 'Assigned', ACCEPTED: 'Accepted', EN_ROUTE: 'En route', ARRIVED: 'Arrived',
  COMPLETED: 'Completed', CANCELLED: 'Cancelled', DECLINED: 'Declined',
}

export const REQUEST_SOURCES = {
  SMART_BIN: 'Smart bin', CITIZEN_COMPLAINT: 'Citizen complaint', DRIVER_ASSISTANCE: 'Driver assistance',
}

export const PRIORITIES = { LOW: 'Low', MEDIUM: 'Medium', HIGH: 'High' }

export const GPS_FRESHNESS = { FRESH: 'Live', STALE: 'Stale', NO_FIX: 'No GPS' }

export const ROUTING_METHODS = {
  ROAD_OSRM: 'Road estimate', STRAIGHT_LINE_ESTIMATE: 'Straight-line estimate',
}

export const ASSISTANCE_KINDS = {
  EXTRA_WASTE: 'More waste than expected', TRUCK_FULL: 'Truck is full',
  BREAKDOWN: 'Vehicle breakdown', OTHER: 'Something else',
}

// Driver-portal wording for codes whose dashboard wording would be wrong for a driver
export const DRIVER_HINTS = {
  ASSIGNMENT_NOT_FOUND: 'This job is no longer on your truck (the office may have changed it). Your list has been refreshed.',
  TRUCK_NOT_FOUND: 'No truck is linked to your account. Ask the office to link you to a truck.',
  INVALID_TRANSITION: 'That step is not possible any more: the job changed. Your list has been refreshed.',
  TIMESTAMP_IN_FUTURE: 'Your phone clock looks wrong, so the location was refused. Check the time on your phone.',
}

// How often pages refresh (polling; no realtime infrastructure)
export const POLL_MS = { dashboard: 5000, driver: 10000 }

// What a driver may do next from each assignment status. This only decides which buttons to SHOW;
// the server (fleet_transition_assignment) is the authority and answers 409 INVALID_TRANSITION otherwise.
// A test compares this table with the SQL.
export const DRIVER_ACTIONS = {
  ASSIGNED: ['accept', 'enRoute', 'decline'],
  ACCEPTED: ['enRoute', 'decline'],
  EN_ROUTE: ['arrive'],
  ARRIVED: ['complete'],
}
export const DRIVER_STEPS = ['ASSIGNED', 'ACCEPTED', 'EN_ROUTE', 'ARRIVED', 'COMPLETED']

// Statuses that put a request in the dispatcher's queue (a recommendation may be requested for these)
export const QUEUE_STATUSES = ['OPEN', 'PENDING_APPROVAL', 'NO_TRUCK_AVAILABLE']
// Assignment statuses that still hold capacity (a truck is committed to the request)
export const ACTIVE_ASSIGNMENT_STATUSES = ['ASSIGNED', 'ACCEPTED', 'EN_ROUTE', 'ARRIVED']
// Staff may cancel only these sources; complaints are cancelled by Member 3's module
export const STAFF_CANCELLABLE_SOURCES = ['SMART_BIN', 'DRIVER_ASSISTANCE']

// Error codes returned as { detail, code } by the fleet API (docs/member2/API_CONTRACT.md)
export const ERROR_HINTS = {
  INSUFFICIENT_CAPACITY: 'That truck no longer has enough free capacity. Refresh the recommendation.',
  TRUCK_NOT_ELIGIBLE: 'That truck is no longer eligible. Refresh the recommendation.',
  ALREADY_ASSIGNED: 'This request is already assigned to a truck.',
  LOAD_EXCEEDS_CAPACITY: 'That weight does not fit in the truck. Enter what fits and report the leftover.',
  INVALID_TRANSITION: 'That step is not allowed from the current status.',
  TRY_AGAIN: 'Another update was in progress. Please try again.',
  NO_RECOMMENDATION: 'There is no current recommendation for this request. Get a fresh recommendation first.',
  STALE_RECOMMENDATION: 'The recommendation changed after you loaded it. Review the fresh ranking below.',
  REQUEST_NOT_APPROVABLE: 'This request can no longer be approved or recommended; it has already moved on.',
  SOURCE_NOT_ALLOWED: 'Citizen complaints are cancelled from the complaint review page.',
  APPROVAL_VIA_SOURCE_REQUIRED:
    'Approve citizen complaints from the complaint review page. Staff can re-approve here only after an earlier truck assignment was cancelled.',
  CAPACITY_BELOW_COMMITMENTS: 'The truck is already carrying or promised more than that. Choose a larger capacity.',
  DRIVER_ALREADY_ASSIGNED: 'That driver is already linked to another truck.',
  DUPLICATE_TRUCK: 'A truck with that code or registration already exists.',
  NOT_A_DRIVER: 'That account is not a driver.',
  TIMESTAMP_IN_FUTURE: 'The device clock looks wrong, so the location was refused. Check the time on the device.',
}
