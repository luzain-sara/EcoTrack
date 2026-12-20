import { useState } from 'react'
import { Alert, Fact } from '../ui'
import { useAction } from '../../lib/fleetAction'
import { fleetApi } from '../../lib/fleetApi'
import { formatKg, hadCancelledAssignment, isActiveAssignment, isQueued, needsRefresh, sinceText, staffMayCancel } from '../../lib/fleetFormat'
import { PriorityBadge, RequestStatusBadge, SourceLabel } from './FleetBits'
import RecommendationPanel from './RecommendationPanel'

const COMPLAINT_HINT = 'This request came from a citizen complaint. Its first approval normally comes from the complaint review page; '
  + 'staff can approve here only after an earlier truck assignment was cancelled. The server decides.'

/**
 * One request: facts, the ranked trucks (only after the officer asks for them: refreshing a
 * recommendation is a server-side write), approval, and cancellation. Parent passes key={request_id}
 * so a ranking never carries over to another request.
 */
export default function RequestDetail({ request, assignments, onChanged, onShowTruck, now }) {
  const [recommendation, setRecommendation] = useState(null)
  const [done, setDone] = useState('')
  const [notice, setNotice] = useState('')
  const [cancelling, setCancelling] = useState(false)
  const [reason, setReason] = useState('')
  const recommend = useAction()
  const cancel = useAction()

  const queued = isQueued(request)
  const active = assignments.find((a) => a.request?.request_id === request.request_id && isActiveAssignment(a))
  const complaint = request.source === 'CITIZEN_COMPLAINT'
  const hint = complaint && !hadCancelledAssignment(request.request_id, assignments) ? COMPLAINT_HINT : ''

  async function getRecommendation() {
    setDone('')
    setNotice('')
    const result = await recommend.run(() => fleetApi.recommend(request.request_id))
    if (result.ok) setRecommendation(result.value)
    else if (needsRefresh(result.error)) { setRecommendation(null); onChanged() }
  }

  function stale(message) { setRecommendation(null); setNotice(`${message} The ranking was cleared; get a fresh recommendation to continue.`); onChanged() }

  async function confirmCancel() {
    const result = await cancel.run(() => fleetApi.cancelRequest(request.request_id, reason.trim()))
    if (result.ok) { setCancelling(false); setReason(''); setRecommendation(null); setDone(`Request cancelled. ${formatKg(result.value.released_kg)} released.`); onChanged() }
    else if (needsRefresh(result.error)) { setRecommendation(null); onChanged() }
  }

  return (
    <div className="space-y-3" id="request-detail">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="text-base font-bold">{request.request_id}</h3>
        <span className="flex flex-wrap gap-2"><RequestStatusBadge status={request.status} /><PriorityBadge priority={request.priority} /></span>
      </div>
      <dl className="grid grid-cols-2 gap-3 sm:grid-cols-3">
        <Fact name="Source"><SourceLabel source={request.source} /></Fact>
        <Fact name="Reference">{request.reference || '—'}</Fact>
        <Fact name="Estimated waste">{formatKg(request.estimated_quantity_kg)}</Fact>
        <Fact name="Category">{request.category?.replaceAll('_', ' ').toLowerCase()}</Fact>
        <Fact name="Area">{request.area || '—'}</Fact>
        <Fact name="Created">{sinceText(request.created_at, now)}</Fact>
      </dl>
      {request.address && <p className="text-sm text-slate-600">{request.address}</p>}

      {done && <Alert type="success">{done}</Alert>}
      {notice && <Alert type="warning">{notice}</Alert>}

      {!queued && (
        <Alert type="info">
          {active
            ? <>Assigned to <strong>{active.truck_id}</strong> ({active.status.toLowerCase().replaceAll('_', ' ')}), {formatKg(active.reserved_kg)} reserved. Manage it under “Assignments”.</>
            : <>This request is {request.status.toLowerCase().replaceAll('_', ' ')}; no further dispatch action is available.</>}
        </Alert>
      )}

      {queued && (
        <div className="space-y-3">
          <div className="flex flex-wrap items-center gap-2">
            <button type="button" className="btn-primary" disabled={recommend.busy} onClick={getRecommendation}>
              {recommend.busy ? 'Checking trucks…' : recommendation ? 'Refresh recommendation' : 'Get recommendation'}
            </button>
            <p className="text-xs text-slate-500">Ranks trucks against live capacity and GPS. Nothing is reserved until you approve.</p>
          </div>
          <Alert>{recommend.error}</Alert>
          {recommendation && (
            <RecommendationPanel request={request} recommendation={recommendation} hint={hint}
              onApproved={(result) => { setRecommendation(null); setNotice(''); setDone(`Approved: ${result.truck_id} now has ${formatKg(result.reserved_kg)} reserved for ${result.request_id}.`); onChanged() }}
              onStale={stale} onShowTruck={onShowTruck} now={now} />
          )}
          {!recommendation && hint && <Alert type="info">{hint}</Alert>}

          {staffMayCancel(request) ? (
            cancelling ? (
              <div role="alertdialog" aria-label="Confirm cancellation" className="space-y-2 rounded-lg border-2 border-red-600 p-3">
                <label className="label" htmlFor="cancel-request-reason">Why is this request being cancelled?</label>
                <input id="cancel-request-reason" className="input" value={reason} maxLength={500} onChange={(e) => setReason(e.target.value)} />
                <div className="flex gap-2">
                  <button type="button" className="btn-danger" disabled={cancel.busy || !reason.trim()} onClick={confirmCancel}>
                    {cancel.busy ? 'Cancelling…' : 'Cancel this request'}
                  </button>
                  <button type="button" className="btn-secondary" onClick={() => { setCancelling(false); cancel.clear() }}>Keep it</button>
                </div>
              </div>
            ) : (
              <button type="button" className="btn-secondary" onClick={() => setCancelling(true)}>Cancel request…</button>
            )
          ) : (
            <p className="text-xs text-slate-500">Citizen complaints are cancelled from the complaint review page.</p>
          )}
          <Alert>{cancel.error}</Alert>
        </div>
      )}
    </div>
  )
}
