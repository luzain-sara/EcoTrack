import { ASSISTANCE_KINDS, ASSIGNMENT_STATUSES } from '../../../lib/fleetConstants'
import { formatKg, labelOf, sinceText } from '../../../lib/fleetFormat'
import { Pill } from '../FleetBits'

const TONE = { COMPLETED: 'emerald', CANCELLED: 'slate', DECLINED: 'amber' }

/** Finished, cancelled and declined jobs of this truck (newest first, as sent by the server). */
export function History({ items, now }) {
  if (items.length === 0) return <p className="text-sm text-slate-500">No finished jobs yet.</p>
  return (
    <ul className="space-y-2" aria-label="Job history">
      {items.map((t) => (
        <li key={t.id} className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-200 bg-white p-3 text-sm">
          <span>
            <span className="font-semibold">{t.request_id}</span>{' '}
            <span className="text-slate-500">{[t.area, t.category?.replaceAll('_', ' ').toLowerCase()].filter(Boolean).join(' · ')}</span>
            {t.actual_kg != null && <span className="block text-xs text-slate-600">Collected {formatKg(t.actual_kg)}{t.leftover_kg ? `, left behind ${formatKg(t.leftover_kg)}` : ''}</span>}
            {t.completed_at && <span className="block text-xs text-slate-500">{sinceText(t.completed_at, now)}</span>}
          </span>
          <Pill tone={TONE[t.status]}>{labelOf(ASSIGNMENT_STATUSES, t.status)}</Pill>
        </li>
      ))}
    </ul>
  )
}

/** Help requests this driver sent that are still open. */
export function OpenAssistance({ items, now }) {
  if (items.length === 0) return null
  return (
    <ul className="space-y-2" aria-label="Open help requests">
      {items.map((h) => (
        <li key={h.id} className="rounded-lg border border-amber-300 bg-amber-50 p-3 text-sm">
          <span className="font-semibold">{labelOf(ASSISTANCE_KINDS, h.kind)}</span>
          {h.estimated_extra_kg ? ` · about ${formatKg(h.estimated_extra_kg)} extra` : ''} · sent {sinceText(h.created_at, now)}
          {h.note && <span className="block text-slate-700">“{h.note}”</span>}
          {h.follow_up_created && <span className="block text-xs text-emerald-800">A follow-up collection was created for the extra waste.</span>}
        </li>
      ))}
    </ul>
  )
}
