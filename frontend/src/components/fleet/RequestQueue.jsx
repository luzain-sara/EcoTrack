import { Empty } from '../ui'
import { formatKg, isQueued, sinceText, sortQueue } from '../../lib/fleetFormat'
import { PriorityBadge, RequestStatusBadge, SourceLabel } from './FleetBits'

function Row({ request, selected, onSelect, now }) {
  return (
    <li>
      <button type="button" aria-pressed={selected} onClick={() => onSelect(request.request_id)}
        className={`w-full rounded-lg border p-3 text-left transition ${selected ? 'border-emerald-600 bg-emerald-50' : 'border-slate-200 bg-white hover:bg-slate-50'}`}>
        <span className="flex flex-wrap items-center justify-between gap-2">
          <span className="font-semibold">{request.request_id}{request.reference ? ` · ${request.reference}` : ''}</span>
          <RequestStatusBadge status={request.status} />
        </span>
        <span className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-slate-600">
          <PriorityBadge priority={request.priority} />
          <span><SourceLabel source={request.source} /></span>
          <span>{formatKg(request.estimated_quantity_kg)}</span>
          <span>{request.area || request.address || 'No area given'}</span>
          <span>{sinceText(request.created_at, now)}</span>
        </span>
      </button>
    </li>
  )
}

/** Open requests (priority, then oldest first) with the rest of the history folded away. */
export default function RequestQueue({ requests, selectedId, onSelect, now }) {
  const queued = sortQueue(requests.filter(isQueued))
  const others = requests.filter((r) => !isQueued(r))
  return (
    <div className="space-y-3">
      {queued.length === 0
        ? <Empty>No requests are waiting for a truck.</Empty>
        : <ul className="space-y-2" aria-label="Requests waiting for a truck">{queued.map((r) => <Row key={r.request_id} request={r} selected={r.request_id === selectedId} onSelect={onSelect} now={now} />)}</ul>}
      {others.length > 0 && (
        <details className="rounded-lg border border-slate-200 p-3">
          <summary className="cursor-pointer text-sm font-semibold text-slate-700">Assigned, in progress and closed ({others.length})</summary>
          <ul className="mt-2 space-y-2" aria-label="Other requests">
            {others.map((r) => <Row key={r.request_id} request={r} selected={r.request_id === selectedId} onSelect={onSelect} now={now} />)}
          </ul>
        </details>
      )}
      {requests.length >= 100 && <p className="text-xs text-slate-500">Showing the 100 most recent requests.</p>}
    </div>
  )
}
