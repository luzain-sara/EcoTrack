// Pure-logic tests: capacity maths, formatting, and that the JS constants match the backend's.
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import * as C from '../../src/lib/fleetConstants.js'
import { ageText, availableKg, committedPct, formatKg, labelOf, utilizationPct } from '../../src/lib/fleetFormat.js'

const TR1 = { max_capacity_kg: 500, current_load_kg: 450, reserved_kg: 0 }
const TR2 = { max_capacity_kg: 500, current_load_kg: 200, reserved_kg: 100 }
const TR3 = { max_capacity_kg: 500, current_load_kg: 100, reserved_kg: 50 }

test('available capacity = max - load - reserved for the demo trucks', () => {
  assert.deepEqual([TR1, TR2, TR3].map(availableKg), [50, 200, 350])
})

test('utilization counts load only; committed counts load + reserved', () => {
  assert.equal(utilizationPct(TR2), 40)
  assert.equal(committedPct(TR2), 60)
  assert.equal(committedPct({ max_capacity_kg: 0, current_load_kg: 0, reserved_kg: 0 }), 0)
})

test('weights keep two decimals and never go negative from float noise', () => {
  assert.equal(availableKg({ max_capacity_kg: 500, current_load_kg: 100.1, reserved_kg: 0.2 }), 399.7)
  assert.equal(formatKg(180), '180 kg')
  assert.equal(formatKg(null), '—')
  assert.equal(formatKg('abc'), '—')
})

test('GPS age text', () => {
  assert.deepEqual([12, 59.6, 180, 7200, null].map(ageText), ['12 s ago', '60 s ago', '3 min ago', '2 h ago', 'never'])
})

test('unknown enum values are shown readably instead of crashing', () => {
  assert.equal(labelOf(C.TRUCK_STATUSES, 'ACTIVE'), 'Active')
  assert.equal(labelOf(C.TRUCK_STATUSES, 'SOME_NEW_STATE'), 'some new state')
})

// The backend is the source of truth for these lists.
const python = readFileSync(new URL('../../../backend/app/fleet/constants.py', import.meta.url), 'utf8')
const literal = (name) => {
  const match = python.match(new RegExp(`${name} = Literal\\[([^\\]]*)\\]`))
  assert.ok(match, `${name} not found in constants.py`)
  return [...match[1].matchAll(/"([A-Z_]+)"/g)].map((m) => m[1]).sort()
}

for (const [pyName, jsMap] of [
  ['TruckStatus', C.TRUCK_STATUSES], ['RequestStatus', C.REQUEST_STATUSES],
  ['AssignmentStatus', C.ASSIGNMENT_STATUSES], ['RequestSource', C.REQUEST_SOURCES],
  ['Freshness', C.GPS_FRESHNESS], ['Priority', C.PRIORITIES], ['RoutingMethod', C.ROUTING_METHODS], ['AssistanceKind', C.ASSISTANCE_KINDS],
]) {
  test(`${pyName} matches the backend constants`, () => {
    assert.deepEqual(Object.keys(jsMap).sort(), literal(pyName))
  })
}

test('polling intervals are sane', () => {
  assert.ok(C.POLL_MS.dashboard >= 2000 && C.POLL_MS.driver >= C.POLL_MS.dashboard)
})
