import { useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import MapView from '../../components/MapView'
import Timeline from '../../components/Timeline'
import { Alert, Fact, Loaded, PageTitle, StatusBadge } from '../../components/ui'
import { useLoad } from '../../hooks/useLoad'
import { api, errorMessage } from '../../lib/api'
import { INCIDENT_CATEGORIES, formatDate, label } from '../../lib/constants'

// Mirrors INCIDENT_TRANSITIONS in the backend (REFERRED has its own form)
const NEXT = { SUBMITTED: ['UNDER_REVIEW'], UNDER_REVIEW: ['CLOSED', 'REJECTED'], REFERRED: ['CLOSED'] }

function download(filename, content) {
  const link = document.createElement('a')
  link.href = URL.createObjectURL(new Blob([content], { type: 'text/plain' }))
  link.download = filename
  link.click()
  URL.revokeObjectURL(link.href)
}

function StatusForm({ incident, busy, run }) {
  const [note, setNote] = useState('')
  const [visible, setVisible] = useState(false)

  const change = (status) => run(
    () => api.patch(`/incidents/${incident.id}/status`, { status, note, note_visible_to_reporter: visible }),
    () => setNote(''))

  return (
    <div className="card space-y-2">
      <h2 className="font-bold">Update status</h2>
      <textarea className="input" aria-label="Officer note" placeholder="Officer note (required)" maxLength={1000}
        value={note} onChange={(e) => setNote(e.target.value)} />
      <label className="flex items-center gap-2 text-sm">
        <input type="checkbox" checked={visible} onChange={(e) => setVisible(e.target.checked)} />
        Show this note to the reporter
      </label>
      <div className="flex flex-wrap gap-2">
        {NEXT[incident.status].map((status) => (
          <button key={status} type="button" className={status === 'REJECTED' ? 'btn-danger' : 'btn-primary'}
            disabled={busy || note.trim().length < 3} onClick={() => change(status)}>
            {status === 'UNDER_REVIEW' ? 'Start review' : `Mark ${label(status).toLowerCase()}`}
          </button>
        ))}
      </div>
    </div>
  )
}

function ReferralForm({ incident, busy, run }) {
  const [station, setStation] = useState('')
  const [summary, setSummary] = useState('')

  function submit(event) {
    event.preventDefault()
    run(() => api.post(`/incidents/${incident.id}/referral`, { police_station: station, summary }))
  }

  return (
    <form className="card space-y-2" onSubmit={submit}>
      <h2 className="font-bold">Record a police referral (SIMULATED)</h2>
      <Alert type="warning">
        Prototype only. This creates a record in our database. Nothing is sent to the police and no FIR is filed.
      </Alert>
      <input className="input" aria-label="Police station" placeholder="Police station" required minLength={3} maxLength={200}
        value={station} onChange={(e) => setStation(e.target.value)} />
      <textarea className="input min-h-24" aria-label="Referral summary" placeholder="Summary of the facts" required
        minLength={10} maxLength={2000} value={summary} onChange={(e) => setSummary(e.target.value)} />
      <button className="btn-danger" disabled={busy}>Create simulated referral</button>
    </form>
  )
}

export default function IncidentReviewDetail() {
  const { id } = useParams()
  const state = useLoad(`/incidents/${id}`)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  async function run(request, done) {
    setBusy(true)
    setError('')
    try {
      const { data } = await request()
      state.setData(data)
      done?.()
    } catch (failure) {
      setError(errorMessage(failure))
    }
    setBusy(false)
  }

  async function exportSummary() {
    setError('')
    try {
      const { data } = await api.get(`/incidents/${id}/summary`)
      download(data.filename, data.content)
    } catch (failure) {
      setError(errorMessage(failure))
    }
  }

  return (
    <div className="space-y-3">
      <Link className="link text-sm" to="/admin/incidents">← All incidents</Link>
      <Loaded state={state}>
        {(i) => (
          <>
            <PageTitle title={i.tracking_id} subtitle={INCIDENT_CATEGORIES[i.category]}>
              <div className="flex items-center gap-2">
                <StatusBadge status={i.status} />
                <button type="button" className="btn-secondary" onClick={exportSummary}>Export summary</button>
              </div>
            </PageTitle>
            {i.immediate_danger && <Alert>The reporter said there is immediate danger to people.</Alert>}
            <Alert>{error}</Alert>
            <div className="grid items-start gap-3 lg:grid-cols-2">
              <div className="card space-y-3">
                <dl className="grid gap-3 sm:grid-cols-2">
                  <Fact name="Reporter">{i.reporter?.full_name || '—'}</Fact>
                  <Fact name="Phone">{i.reporter?.phone || '—'}</Fact>
                  <Fact name="Reported">{formatDate(i.created_at)}</Fact>
                  <Fact name="Location">{i.address}{i.area ? `, ${i.area}` : ''}</Fact>
                </dl>
                <Fact name="Description">{i.description}</Fact>
                {i.evidence_url && (
                  <details>
                    <summary className="cursor-pointer text-sm font-semibold">Show evidence photo (may be distressing)</summary>
                    <img src={i.evidence_url} alt="Submitted evidence" className="mt-2 max-h-96 rounded-lg border" />
                  </details>
                )}
                <MapView latitude={i.latitude} longitude={i.longitude} />
              </div>
              <div className="space-y-3">
                {i.referral && (
                  <div className="card space-y-2">
                    <h2 className="font-bold">Simulated referral {i.referral.reference_number}</h2>
                    <Alert type="warning">{i.referral.disclaimer}</Alert>
                    <Fact name="Police station (recorded)">{i.referral.police_station}</Fact>
                    <Fact name="Summary">{i.referral.summary}</Fact>
                  </div>
                )}
                {i.status === 'UNDER_REVIEW' && <ReferralForm incident={i} busy={busy} run={run} />}
                {NEXT[i.status] && <StatusForm key={i.status} incident={i} busy={busy} run={run} />}
                <div className="card">
                  <h2 className="mb-3 font-bold">History</h2>
                  <Timeline entries={i.history} />
                </div>
              </div>
            </div>
          </>
        )}
      </Loaded>
    </div>
  )
}
