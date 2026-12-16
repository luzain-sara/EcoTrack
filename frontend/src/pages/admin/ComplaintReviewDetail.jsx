import { useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import MapView from '../../components/MapView'
import Timeline from '../../components/Timeline'
import { Alert, Fact, Loaded, MockBadge, PageTitle, StatusBadge } from '../../components/ui'
import { useLoad } from '../../hooks/useLoad'
import { api, errorMessage } from '../../lib/api'
import { CATEGORIES, formatDate, label } from '../../lib/constants'

/** Buttons shown depend on the status. The backend enforces the same rules. */
function Actions({ complaint, busy, run }) {
  const [note, setNote] = useState('')
  const [duplicateOf, setDuplicateOf] = useState('')
  const [internal, setInternal] = useState('')
  const [resolution, setResolution] = useState('')
  const { id, status, dispatch } = complaint
  const url = `/complaints/${id}`
  const open = status === 'SUBMITTED' || status === 'UNDER_REVIEW'
  const reviewable = open || status === 'VERIFIED'

  const verify = (decision) => run(
    () => api.post(`${url}/verify`, {
      decision,
      // the typed text is only for the action it was typed for
      note: decision === 'REJECTED' ? note : null,
      duplicate_of: decision === 'DUPLICATE' ? duplicateOf : null,
    }),
    () => { setNote(''); setDuplicateOf('') })
  const patch = (body, done) => run(() => api.patch(url, body), done)

  return (
    <div className="card space-y-4">
      <h2 className="font-bold">Actions</h2>

      <div className="flex flex-wrap gap-2">
        {status === 'SUBMITTED' && (
          <button type="button" className="btn-secondary" disabled={busy} onClick={() => patch({ status: 'UNDER_REVIEW' })}>
            Start review
          </button>
        )}
        {open && (
          <button type="button" className="btn-primary" disabled={busy} onClick={() => verify('VERIFIED')}>Verify</button>
        )}
      </div>

      {reviewable && (
        <details className="rounded-lg border p-3">
          <summary className="cursor-pointer text-sm font-semibold">Reject or mark as duplicate</summary>
          <div className="mt-3 space-y-2">
            <textarea className="input" aria-label="Reason shown to the citizen" placeholder="Reason shown to the citizen (required to reject)"
              maxLength={1000} value={note} onChange={(e) => setNote(e.target.value)} />
            <button type="button" className="btn-danger" disabled={busy || !note.trim()} onClick={() => verify('REJECTED')}>Reject</button>
            <div className="flex gap-2">
              <input className="input" aria-label="Original tracking ID" placeholder="Original ID, e.g. BLR-CMP-1001"
                value={duplicateOf} onChange={(e) => setDuplicateOf(e.target.value)} />
              <button type="button" className="btn-secondary shrink-0" disabled={busy || !duplicateOf.trim()}
                onClick={() => verify('DUPLICATE')}>Mark duplicate</button>
            </div>
          </div>
        </details>
      )}

      {status === 'VERIFIED' && (
        <div className="space-y-2 rounded-lg bg-sky-50 p-3">
          <p className="text-sm font-semibold">Garbage collection</p>
          {complaint.category === 'HAZARDOUS_WASTE' && (
            <Alert type="warning">Hazardous waste: confirm that a suitable crew is sent.</Alert>
          )}
          {!dispatch?.truck ? (
            <button type="button" className="btn-primary" disabled={busy} onClick={() => run(() => api.post(`${url}/dispatch`))}>
              Request truck recommendation
            </button>
          ) : (
            <button type="button" className="btn-primary" disabled={busy} onClick={() => run(() => api.post(`${url}/dispatch/approve`))}>
              Approve dispatch
            </button>
          )}
        </div>
      )}

      {status === 'ASSIGNED' && (
        <button type="button" className="btn-primary" disabled={busy} onClick={() => patch({ status: 'IN_PROGRESS' })}>
          Mark collection in progress
        </button>
      )}

      {status === 'IN_PROGRESS' && (
        <div className="space-y-2">
          <textarea className="input" aria-label="Resolution details" placeholder="Resolution details (shown to the citizen)"
            maxLength={1000} value={resolution} onChange={(e) => setResolution(e.target.value)} />
          <button type="button" className="btn-primary" disabled={busy}
            onClick={() => patch({ status: 'RESOLVED', resolution_notes: resolution || null })}>Mark resolved</button>
        </div>
      )}

      <div className="flex flex-wrap items-center gap-2">
        <label className="text-sm font-medium" htmlFor="priority">Priority</label>
        <select id="priority" className="input !w-auto" disabled={busy} value={complaint.priority}
          onChange={(e) => patch({ priority: e.target.value })}>
          {['LOW', 'MEDIUM', 'HIGH'].map((p) => <option key={p} value={p}>{label(p)}</option>)}
        </select>
      </div>

      <div className="space-y-2">
        <textarea className="input" aria-label="Internal note" placeholder="Internal note (staff only)" maxLength={1000}
          value={internal} onChange={(e) => setInternal(e.target.value)} />
        <button type="button" className="btn-secondary" disabled={busy || !internal.trim()}
          onClick={() => patch({ internal_note: internal }, () => setInternal(''))}>Add note</button>
      </div>
    </div>
  )
}

export default function ComplaintReviewDetail() {
  const { id } = useParams()
  const state = useLoad(`/complaints/${id}`)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  async function run(request, done) {
    setBusy(true)
    setError('')
    try {
      const { data } = await request()
      state.setData(data)
      done?.()
      window.dispatchEvent(new Event('notifications-changed'))
    } catch (failure) {
      setError(errorMessage(failure))
    }
    setBusy(false)
  }

  return (
    <div className="space-y-3">
      <Link className="link text-sm" to="/admin/complaints">← All complaints</Link>
      <Loaded state={state}>
        {(c) => (
          <>
            <PageTitle title={c.tracking_id} subtitle={CATEGORIES[c.category]}>
              <StatusBadge status={c.status} />
            </PageTitle>
            <Alert>{error}</Alert>
            <div className="grid items-start gap-3 lg:grid-cols-2">
              <div className="space-y-3">
                <div className="card space-y-3">
                  <dl className="grid gap-3 sm:grid-cols-2">
                    <Fact name="Citizen">{c.citizen?.full_name || '—'}</Fact>
                    <Fact name="Phone">{c.citizen?.phone || '—'}</Fact>
                    <Fact name="Submitted">{formatDate(c.created_at)}</Fact>
                    <Fact name="Location">{c.address}{c.area ? `, ${c.area}` : ''}</Fact>
                  </dl>
                  <Fact name="Description">{c.description}</Fact>
                  {c.images.length === 0 && <p className="text-sm text-slate-400">No photo attached.</p>}
                  {c.images.map((image) => image.url && (
                    <img key={image.id} src={image.url} alt="Citizen evidence" className="max-h-96 rounded-lg border" />
                  ))}
                  <MapView latitude={c.latitude} longitude={c.longitude} />
                </div>

                {c.bin_id && (
                  <div className="card space-y-2">
                    <h2 className="flex items-center gap-2 font-bold">
                      Bin {c.bin_id} {c.bin_info?.is_mock && <MockBadge />}
                    </h2>
                    {c.bin_info ? (
                      <dl className="grid grid-cols-3 gap-3">
                        <Fact name="Place">{c.bin_info.label ?? '—'}</Fact>
                        <Fact name="Fill level">{c.bin_info.fill_level_percent ?? '—'}%</Fact>
                        <Fact name="Weight">{c.bin_info.weight_kg ?? '—'} kg</Fact>
                      </dl>
                    ) : <p className="text-sm text-slate-500">No information found for this bin ID.</p>}
                  </div>
                )}
              </div>

              <div className="space-y-3">
                {c.dispatch?.truck && (
                  <div className="card space-y-2">
                    <h2 className="flex items-center gap-2 font-bold">
                      {c.dispatch.approved ? 'Dispatched truck' : 'Recommended truck'}
                      {c.dispatch.truck.is_mock && <MockBadge />}
                    </h2>
                    <dl className="grid grid-cols-2 gap-3 sm:grid-cols-3">
                      <Fact name="Truck">{c.dispatch.truck.registration ?? c.dispatch.truck.truck_id}</Fact>
                      <Fact name="Driver">{c.dispatch.truck.driver_name ?? '—'}</Fact>
                      <Fact name="Distance">{c.dispatch.truck.distance_km ?? '—'} km</Fact>
                      <Fact name="Free capacity">{c.dispatch.truck.available_capacity_kg ?? '—'} kg</Fact>
                      <Fact name="ETA">{c.dispatch.truck.eta_minutes ?? '—'} min</Fact>
                      <Fact name="Request">{c.dispatch.request_id}</Fact>
                    </dl>
                  </div>
                )}
                {!['RESOLVED', 'REJECTED', 'DUPLICATE'].includes(c.status) && (
                  <Actions complaint={c} busy={busy} run={run} />
                )}
                <div className="card">
                  <h2 className="mb-3 font-bold">History</h2>
                  <Timeline entries={c.history} />
                </div>
              </div>
            </div>
          </>
        )}
      </Loaded>
    </div>
  )
}
