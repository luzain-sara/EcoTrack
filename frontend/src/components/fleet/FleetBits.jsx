// Small presentational pieces shared by the fleet screens. Status is always text first,
// colour second, so nothing depends on seeing colour.
import { GPS_FRESHNESS, PRIORITIES, REQUEST_SOURCES, REQUEST_STATUSES, TRUCK_STATUSES } from '../../lib/fleetConstants'
import { capacitySegments, formatKg, freeKg, freshnessInfo, labelOf } from '../../lib/fleetFormat'

const TONES = {
  slate: 'bg-slate-100 text-slate-700',
  emerald: 'bg-emerald-100 text-emerald-800',
  amber: 'bg-amber-100 text-amber-900',
  red: 'bg-red-100 text-red-800',
  sky: 'bg-sky-100 text-sky-800',
  violet: 'bg-violet-100 text-violet-800',
}

export function Pill({ tone = 'slate', children, title }) {
  return (
    <span title={title} className={`inline-block shrink-0 whitespace-nowrap rounded-full px-2.5 py-1 text-xs font-semibold ${TONES[tone]}`}>
      {children}
    </span>
  )
}

const TRUCK_TONE = { ACTIVE: 'emerald', UNAVAILABLE: 'amber', OFFLINE: 'slate', MAINTENANCE: 'amber' }
const REQUEST_TONE = {
  OPEN: 'sky', PENDING_APPROVAL: 'amber', NO_TRUCK_AVAILABLE: 'red', ASSIGNED: 'violet',
  IN_PROGRESS: 'violet', COLLECTED: 'emerald', CANCELLED: 'slate',
}
const PRIORITY_TONE = { HIGH: 'red', MEDIUM: 'amber', LOW: 'slate' }

export const TruckStatusBadge = ({ status }) => <Pill tone={TRUCK_TONE[status]}>{labelOf(TRUCK_STATUSES, status)}</Pill>
export const RequestStatusBadge = ({ status }) => <Pill tone={REQUEST_TONE[status]}>{labelOf(REQUEST_STATUSES, status)}</Pill>
export const PriorityBadge = ({ priority }) => <Pill tone={PRIORITY_TONE[priority]}>{labelOf(PRIORITIES, priority)} priority</Pill>
export const SourceLabel = ({ source }) => <span>{labelOf(REQUEST_SOURCES, source)}</span>

/** "Live GPS · 12 s ago" / "Stale GPS · 5 min ago" / "No GPS". Uses the freshness the SERVER computed. */
export function FreshnessBadge({ location }) {
  const info = freshnessInfo(location)
  return (
    <Pill tone={info.tone} title={labelOf(GPS_FRESHNESS, info.key)}>
      {info.label}{info.key === 'NO_FIX' ? '' : ` · ${info.detail}`}
    </Pill>
  )
}

/** Loaded (dark), reserved/promised (striped amber), free (empty). Numbers are always printed too. */
export function CapacityBar({ truck, compact = false }) {
  const seg = capacitySegments(truck)
  const free = freeKg(truck)
  const summary = `${formatKg(truck.current_load_kg)} loaded, ${formatKg(truck.reserved_kg)} reserved, ${formatKg(free)} free of ${formatKg(truck.max_capacity_kg)}`
  return (
    <div>
      <div role="img" aria-label={summary} className="flex h-3 w-full overflow-hidden rounded-full border border-slate-300 bg-white">
        <div className="bg-slate-700" style={{ width: `${seg.loaded}%` }} />
        <div className="bg-amber-400"
          style={{ width: `${seg.reserved}%`, backgroundImage: 'repeating-linear-gradient(45deg, rgba(0,0,0,.25) 0 3px, transparent 3px 6px)' }} />
      </div>
      {!compact && (
        <p className="mt-1 text-xs text-slate-600">
          <span className="font-semibold text-slate-800">{formatKg(truck.current_load_kg)}</span> loaded ·{' '}
          <span className="font-semibold text-amber-800">{formatKg(truck.reserved_kg)}</span> reserved ·{' '}
          <span className="font-semibold text-emerald-800">{formatKg(free)}</span> free{' '}
          <span className="text-slate-400">of {formatKg(truck.max_capacity_kg)}</span>
        </p>
      )}
    </div>
  )
}

export function CapacityLegend() {
  return (
    <p className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-slate-600">
      <span className="inline-flex items-center gap-1"><span className="h-2.5 w-4 rounded-sm bg-slate-700" /> Loaded now</span>
      <span className="inline-flex items-center gap-1">
        <span className="h-2.5 w-4 rounded-sm bg-amber-400" style={{ backgroundImage: 'repeating-linear-gradient(45deg, rgba(0,0,0,.25) 0 3px, transparent 3px 6px)' }} /> Reserved for assignments
      </span>
      <span className="inline-flex items-center gap-1"><span className="h-2.5 w-4 rounded-sm border border-slate-300 bg-white" /> Free</span>
    </p>
  )
}

/** A section card with a heading; `id` lets the map scroll to it. */
export function Section({ id, title, hint, actions, children }) {
  return (
    <section id={id} aria-labelledby={id ? `${id}-title` : undefined} className="card space-y-3">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <h2 id={id ? `${id}-title` : undefined} className="text-lg font-bold text-slate-900">{title}</h2>
          {hint && <p className="text-sm text-slate-500">{hint}</p>}
        </div>
        {actions}
      </div>
      {children}
    </section>
  )
}
