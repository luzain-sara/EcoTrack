// Pure helpers for fleet screens (no React, no network) - unit tested with node --test.
// Capacity rule (BR-01): available = max - load - reserved.

const round2 = (value) => Math.round(value * 100) / 100

export function availableKg(truck) {
  return round2(truck.max_capacity_kg - truck.current_load_kg - truck.reserved_kg)
}

/** Share of the truck physically loaded, 0-100. */
export function utilizationPct(truck) {
  return truck.max_capacity_kg > 0 ? round1(100 * truck.current_load_kg / truck.max_capacity_kg) : 0
}

/** Share loaded or promised to assignments, 0-100. */
export function committedPct(truck) {
  return truck.max_capacity_kg > 0
    ? round1(100 * (truck.current_load_kg + truck.reserved_kg) / truck.max_capacity_kg) : 0
}

function round1(value) { return Math.round(value * 10) / 10 }

export function formatKg(value) {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return '—'
  return `${Number(value).toLocaleString('en-IN', { maximumFractionDigits: 2 })} kg`
}

/** "12 s ago", "3 min ago", "2 h ago". */
export function ageText(seconds) {
  if (seconds === null || seconds === undefined) return 'never'
  if (seconds < 60) return `${Math.max(0, Math.round(seconds))} s ago`
  if (seconds < 3600) return `${Math.round(seconds / 60)} min ago`
  return `${Math.round(seconds / 3600)} h ago`
}

export const labelOf = (map, key) => map[key] ?? String(key ?? '—').replaceAll('_', ' ').toLowerCase()
