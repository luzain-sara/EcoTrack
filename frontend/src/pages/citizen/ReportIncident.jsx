import { useState } from 'react'
import { Link } from 'react-router-dom'
import LocationFields from '../../components/LocationFields'
import PhotoInput from '../../components/PhotoInput'
import { Alert, PageTitle } from '../../components/ui'
import { api, errorMessage } from '../../lib/api'
import { INCIDENT_CATEGORIES } from '../../lib/constants'

const EMPTY = { category: '', description: '', latitude: '', longitude: '', address: '', area: '' }

function EmergencyNotice({ urgent }) {
  return (
    <div role="alert" className={`rounded-lg border-2 p-3 text-sm ${urgent ? 'border-red-700 bg-red-700 text-white' : 'border-red-300 bg-red-50 text-red-900'}`}>
      <p className="font-bold">Do not touch, move or open suspicious material. Keep others away.</p>
      <p>
        If there is immediate danger, call <a className="font-bold underline" href="tel:112">112</a> (emergency)
        or <a className="font-bold underline" href="tel:100">100</a> (police) now. Do not wait for this form.
      </p>
    </div>
  )
}

export default function ReportIncident() {
  const [values, setValues] = useState(EMPTY)
  const [danger, setDanger] = useState(false)
  const [evidence, setEvidence] = useState(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [created, setCreated] = useState(null)

  const change = (patch) => setValues((old) => ({ ...old, ...patch }))

  async function handleSubmit(event) {
    event.preventDefault()
    setError('')
    if (values.description.trim().length < 10) return setError('Please describe what you saw in at least 10 characters.')
    setBusy(true)
    const form = new FormData()
    Object.entries(values).forEach(([key, value]) => value !== '' && form.append(key, value))
    form.append('immediate_danger', danger)
    if (evidence) form.append('evidence', evidence)
    try {
      const { data } = await api.post('/incidents', form)
      setCreated(data)
      window.dispatchEvent(new Event('notifications-changed'))
      window.scrollTo(0, 0)
    } catch (failure) {
      setError(errorMessage(failure))
    }
    setBusy(false)
  }

  if (created) {
    return (
      <div className="mx-auto max-w-md space-y-3">
        <EmergencyNotice urgent={danger} />
        <div className="card space-y-3 text-center">
          <h1 className="text-xl font-bold">Report received</h1>
          <p className="text-2xl font-bold tracking-wide text-emerald-700">{created.tracking_id}</p>
          <p className="text-sm text-slate-600">
            An authorised municipal officer will review it. This app has <strong>not</strong> contacted the police
            and has not filed an FIR.
          </p>
          <Link className="btn-primary w-full" to={`/incidents/${created.id}`}>Track this report</Link>
        </div>
      </div>
    )
  }

  return (
    <div className="mx-auto max-w-xl space-y-3">
      <PageTitle title="Report a serious incident" subtitle="Seen only by you and authorised municipal officers" />
      <EmergencyNotice urgent={danger} />
      <Alert type="info">
        This is a college prototype. It is not connected to the police and does not file an FIR.
      </Alert>
      <form className="card space-y-4" onSubmit={handleSubmit}>
        <label className="flex items-start gap-2 text-sm font-medium">
          <input type="checkbox" className="mt-1 h-4 w-4" checked={danger} onChange={(e) => setDanger(e.target.checked)} />
          There is immediate danger to people
        </label>
        <div>
          <label className="label" htmlFor="category">What is it? *</label>
          <select id="category" className="input" required value={values.category}
            onChange={(e) => change({ category: e.target.value })}>
            <option value="">Choose…</option>
            {Object.entries(INCIDENT_CATEGORIES).map(([value, text]) => <option key={value} value={value}>{text}</option>)}
          </select>
        </div>
        <div>
          <label className="label" htmlFor="description">Description *</label>
          <textarea id="description" className="input min-h-28" required minLength={10} maxLength={2000}
            placeholder="Describe only what you can see from a safe distance."
            value={values.description} onChange={(e) => change({ description: e.target.value })} />
        </div>
        <LocationFields values={values} onChange={change} />
        <PhotoInput label="Photo (optional - only if safe, from a distance)" file={evidence} onChange={setEvidence} />
        <Alert>{error}</Alert>
        <button className="btn-danger w-full" disabled={busy}>{busy ? 'Sending…' : 'Submit incident report'}</button>
      </form>
    </div>
  )
}
