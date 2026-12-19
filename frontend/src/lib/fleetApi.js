// Fleet / dispatch API client. Reuses Member 3's axios instance (base URL, auth header).
// Only the health call exists in Phase 1; business calls are added with their endpoints.
//
// JSDoc contracts (full detail: docs/member2/API_CONTRACT.md)
// @typedef {{ latitude:number, longitude:number, recorded_at:string, age_seconds:number,
//             freshness:'FRESH'|'STALE'|'NO_FIX', source:string }} FleetLocation
// @typedef {{ truck_id:string, registration:string, status:string, activity:string,
//             max_capacity_kg:number, current_load_kg:number, reserved_kg:number,
//             available_capacity_kg:number, utilization_pct:number, committed_pct:number,
//             location:FleetLocation|null }} FleetTruck
// @typedef {{ detail:string, code?:string, extra?:object }} FleetError
import { api, errorMessage } from './api'
import { ERROR_HINTS } from './fleetConstants'

export const fleetApi = {
  /** Readiness of the fleet module (public). */
  health: () => api.get('/fleet/health').then((response) => response.data),
}

/** Readable text for an error from the fleet API, preferring a known code's hint. */
export function fleetErrorMessage(error) {
  const code = error?.response?.data?.code
  return (code && ERROR_HINTS[code]) || errorMessage(error)
}
