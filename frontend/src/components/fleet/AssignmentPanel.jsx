import { useState } from 'react'
import { Alert, Empty } from '../ui'
import { useAction } from '../../lib/fleetAction'
import { fleetApi } from '../../lib/fleetApi'
import { ASSIGNMENT_STATUSES } from '../../lib/fleetConstants'
import { formatKg, isActiveAssignment, labelOf, needsRefresh, sinceText } from '../../lib/fleetFormat'
import { Pill } from './FleetBits'
import RecommendationPanel from './RecommendationPanel'

const TONE = { ASSIGNED: 'violet', ACCEPTED: 'sky', EN_ROUTE: 'sky', ARRIVED: 'sky', COMPLETED: 'emerald', CANCELLED: 'slate', DECLINED: 'amber' }

function AssignmentRow({ assignment, onCancelled, onStale, now }) {
  const [asking, setAsking] = useState(false)
  const [reason, setReason] = useState('')
  const action = useAction()
  const request = assignment.request

  async function confirm() {
    const result = await action.run(() => fleetApi.cancelAssignment(assignment.id, reason.trim()))
    if (result.ok) { setAsking(false); setReason(''); onCancelled(assignment, result.value) } else if (needsRefresh(result.error)) { setAsking(false); onStale() }
  }

  return (
    <li className="space-y-2 rounded-lg border border-slate-200 bg-white p-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="font-semibold">{request?.request_id ?? 'Unknown request'} → {assignment.truck_id}</span>
        <Pill tone={TONE[assignment.status]}>{labelOf(ASSIGNMENT_STATUSES, assignment.status)}</Pill>
      </div>
      <p className="text-xs text-slate-600">
        {formatKg(assignment.reserved_kg)} reserved · assigned {sinceText(assignment.assigned_at, now)}
        {request?.area ? ` · ${request.area}` : ''}
      </p>
      {isActiveAssignment(assignment) && !asking && (
        <button type="button" className="btn-secondary !px-3 !py-1.5" onClick={() => setAsking(true)}>Cancel assignment…</button>
      )}
      {asking && (
        <div role="alertdialog" aria-label="Confirm assignment cancellation" className="space-y-2 rounded-lg border-2 border-red-600 p-3">
          <p className="text-sm">Cancelling releases {formatKg(assignment.reserved_kg)} on {assignment.truck_id} and sends the request back to the queue. Nothing is re-assigned automatically.</p>
          <label className="label" htmlFor={`cancel-${assignment.id}`}>Reason</label>
          <input id={`cancel-${assignment.id}`} className="input" maxLength={500} value={reason} onChange={(e) => setReason(e.target.value)} />
          <div className="flex gap-2">
            <button type="button" className="btn-danger" disabled={action.busy || !reason.trim()} onClick={confirm}>{action.busy ? 'Cancelling…' : 'Cancel assignment'}</button>
            <button type="button" className="btn-secondary" onClick={() => { setAsking(false); action.clear() }}>Keep it</button>
          </div>
        </div>
      )}
      <Alert>{action.error}</Alert>
    </li>
  )
}

/** Active assignments with cancellation, the follow-up reassignment suggestion, and recent history. */
export default function AssignmentPanel({ assignments, onChanged, onShowTruck, now }) {
  const [outcome, setOutcome] = useState(null)   // { requestId, released, suggestion }
  const active = assignments.filter(isActiveAssignment)
  const history = assignments.filter((a) => !isActiveAssignment(a)).slice(0, 20)

  function cancelled(assignment, result) {
    setOutcome({ assignment, released: result.released_kg, suggestion: result.reassignment_suggestion })
    onChanged()
  }

  return (
    <div className="space-y-3">
      {outcome && (
        <div className="space-y-2 rounded-lg border border-sky-300 bg-sky-50 p-3">
          <p role="status" className="text-sm">
            Assignment cancelled: {formatKg(outcome.released)} released on {outcome.assignment.truck_id}.
            {outcome.suggestion
              ? ` ${outcome.assignment.request?.request_id} is back in the queue. Suggested replacement below (nothing is reserved until you approve).`
              : ' No suggestion is available; open the request in the queue to get a recommendation.'}
          </p>
          {outcome.note && <Alert type="warning">{outcome.note} The suggestion was cleared; open the request in the queue for a fresh recommendation.</Alert>}
          {outcome.suggestion && (
            <RecommendationPanel request={{ request_id: outcome.suggestion.request_id }} recommendation={outcome.suggestion}
              onApproved={() => { setOutcome(null); onChanged() }} onStale={(message) => { setOutcome((o) => ({ ...o, suggestion: null, note: message })); onChanged() }}
              onShowTruck={onShowTruck} now={now} />
          )}
          <button type="button" className="btn-secondary !px-3 !py-1.5" onClick={() => setOutcome(null)}>Dismiss</button>
        </div>
      )}
      {active.length === 0
        ? <Empty>No active assignments.</Empty>
        : <ul className="space-y-2" aria-label="Active assignments">
            {active.map((a) => <AssignmentRow key={a.id} assignment={a} onCancelled={cancelled} onStale={onChanged} now={now} />)}
          </ul>}
      {history.length > 0 && (
        <details className="rounded-lg border border-slate-200 p-3">
          <summary className="cursor-pointer text-sm font-semibold text-slate-700">Recent history ({history.length})</summary>
          <ul className="mt-2 space-y-1 text-sm" aria-label="Assignment history">
            {history.map((a) => (
              <li key={a.id} className="flex flex-wrap items-center gap-2">
                <span className="font-medium">{a.request?.request_id ?? '—'} → {a.truck_id}</span>
                <Pill tone={TONE[a.status]}>{labelOf(ASSIGNMENT_STATUSES, a.status)}</Pill>
                {a.actual_kg != null && <span className="text-xs text-slate-600">collected {formatKg(a.actual_kg)}{a.leftover_kg ? `, leftover ${formatKg(a.leftover_kg)}` : ''}</span>}
              </li>
            ))}
          </ul>
        </details>
      )}
    </div>
  )
}
