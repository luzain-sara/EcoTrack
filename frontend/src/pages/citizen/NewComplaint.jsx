import { useState } from 'react'
import { Link } from 'react-router-dom'
import LocationFields from '../../components/LocationFields'
import PhotoInput from '../../components/PhotoInput'
import { Alert, PageTitle } from '../../components/ui'
import { api, errorMessage } from '../../lib/api'
import { CATEGORIES } from '../../lib/constants'

const EMPTY = { category: '', description: '', latitude: '', longitude: '', address: '', area: '', bin_id: '' }

export default function NewComplaint() {
  const [values, setValues] = useState(EMPTY)
  const [image, setImage] = useState(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [created, setCreated] = useState(null)

  const change = (patch) => setValues((old) => ({ ...old, ...patch }))

  async function handleSubmit(event) {
    event.preventDefault()
    setError('')
    if (values.description.trim().length < 10) return setError('Please describe the problem in at least 10 characters.')
    setBusy(true)
    const form = new FormData()
    Object.entries(values).forEach(([key, value]) => {
      if (key === 'bin_id' && values.category !== 'OVERFLOWING_BIN') return
      if (value !== '') form.append(key, value)
    })
    if (image) form.append('image', image)
    try {
      const { data } = await api.post('/complaints', form)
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
      <div className="card mx-auto max-w-md space-y-3 text-center">
        <p className="text-4xl">✅</p>
        <h1 className="text-xl font-bold">Complaint submitted</h1>
        <p className="text-sm text-slate-600">Your tracking ID is</p>
        <p className="text-2xl font-bold tracking-wide text-emerald-700">{created.tracking_id}</p>
        <Link className="btn-primary w-full" to={`/complaints/${created.id}`}>Track this complaint</Link>
        <button type="button" className="btn-secondary w-full"
          onClick={() => { setValues(EMPTY); setImage(null); setCreated(null) }}>
          Report another
        </button>
      </div>
    )
  }

  return (
    <div className="mx-auto max-w-xl">
      <PageTitle title="Report an issue" subtitle="Fields marked * are required" />
      <Alert type="info">
        Found something suspicious or possible human remains?{' '}
        <Link className="link" to="/incidents/new">Use the serious incident form</Link> instead.
      </Alert>
      <form className="card mt-3 space-y-4" onSubmit={handleSubmit}>
        <div>
          <label className="label" htmlFor="category">Category *</label>
          <select id="category" className="input" required value={values.category}
            onChange={(e) => change({ category: e.target.value })}>
            <option value="">Choose…</option>
            {Object.entries(CATEGORIES).map(([value, text]) => <option key={value} value={value}>{text}</option>)}
          </select>
        </div>
        {values.category === 'OVERFLOWING_BIN' && (
          <div>
            <label className="label" htmlFor="bin_id">Bin ID (if printed on the bin)</label>
            <input id="bin_id" className="input" maxLength={40} placeholder="e.g. BIN-001"
              value={values.bin_id} onChange={(e) => change({ bin_id: e.target.value })} />
          </div>
        )}
        <div>
          <label className="label" htmlFor="description">Description *</label>
          <textarea id="description" className="input min-h-28" required minLength={10} maxLength={2000}
            placeholder="What is the problem? How long has it been there?"
            value={values.description} onChange={(e) => change({ description: e.target.value })} />
          <p className="text-right text-xs text-slate-400">{values.description.length}/2000</p>
        </div>
        <LocationFields values={values} onChange={change} />
        <PhotoInput label="Photo (optional)" file={image} onChange={setImage} />
        <Alert>{error}</Alert>
        <button className="btn-primary w-full" disabled={busy}>{busy ? 'Submitting…' : 'Submit complaint'}</button>
      </form>
    </div>
  )
}
