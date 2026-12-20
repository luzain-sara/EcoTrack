import { Empty } from '../ui'
import { ASSISTANCE_KINDS } from '../../lib/fleetConstants'
import { formatKg, labelOf, sinceText } from '../../lib/fleetFormat'
import { Pill } from './FleetBits'

const TONE = { OPEN: 'amber', ACTIONED: 'emerald', DISMISSED: 'slate' }

/** Help requests raised by drivers. Read-only: the server has no action endpoint for them yet. */
export default function AssistancePanel({ items, assignments, now }) {
  if (items.length === 0) return <Empty>No drivers have asked for help.</Empty>
  const byAssignment = new Map(assignments.map((a) => [a.id, a]))
  return (
    <ul className="space-y-2" aria-label="Driver help requests">
      {items.map((item) => {
        const assignment = byAssignment.get(item.assignment_id)
        return (
          <li key={item.id} className="space-y-1 rounded-lg border border-slate-200 bg-white p-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="font-semibold">{labelOf(ASSISTANCE_KINDS, item.kind)}</span>
              <Pill tone={TONE[item.status]}>{item.status === 'OPEN' ? 'Open' : item.status === 'ACTIONED' ? 'Actioned' : 'Dismissed'}</Pill>
            </div>
            <p className="text-xs text-slate-600">
              {assignment ? `${assignment.truck_id} on ${assignment.request?.request_id ?? 'a request'}` : 'Assignment no longer listed'}
              {item.estimated_extra_kg ? ` · about ${formatKg(item.estimated_extra_kg)} extra` : ''} · {sinceText(item.created_at, now)}
            </p>
            {item.note && <p className="text-sm text-slate-700">“{item.note}”</p>}
            {item.spawned_request_id && <p className="text-xs text-emerald-800">A follow-up collection request was created for the extra waste. Find it in the queue.</p>}
          </li>
        )
      })}
    </ul>
  )
}
