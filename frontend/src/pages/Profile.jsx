import { useState } from 'react'
import { Alert, PageTitle } from '../components/ui'
import { useAuth } from '../context/auth'
import { api, errorMessage } from '../lib/api'
import { AREAS, formatDate, label } from '../lib/constants'

export default function Profile() {
  const { profile, setProfile } = useAuth()
  const [form, setForm] = useState({
    full_name: profile.full_name, phone: profile.phone ?? '', ward: profile.ward ?? '',
  })
  const [result, setResult] = useState({ type: 'success', text: '' })
  const [busy, setBusy] = useState(false)

  async function handleSubmit(event) {
    event.preventDefault()
    setBusy(true)
    setResult({ type: 'success', text: '' })
    try {
      const { data } = await api.patch('/users/me', form)
      setProfile(data)
      setResult({ type: 'success', text: 'Profile saved.' })
    } catch (failure) {
      setResult({ type: 'error', text: errorMessage(failure) })
    }
    setBusy(false)
  }

  const input = (name) => ({
    id: name, className: 'input', value: form[name],
    onChange: (e) => setForm({ ...form, [name]: e.target.value }),
  })

  return (
    <div className="mx-auto max-w-md">
      <PageTitle title="My profile" />
      <form className="card space-y-3" onSubmit={handleSubmit}>
        <p className="text-sm text-slate-500">
          {profile.email} · {label(profile.role.toUpperCase())} · joined {formatDate(profile.created_at)}
        </p>
        <div>
          <label className="label" htmlFor="full_name">Full name</label>
          <input {...input('full_name')} required minLength={2} maxLength={120} />
        </div>
        <div>
          <label className="label" htmlFor="phone">Phone</label>
          <input {...input('phone')} type="tel" pattern="\+?[0-9 \-]{7,15}" />
        </div>
        <div>
          <label className="label" htmlFor="ward">Area / ward</label>
          <input {...input('ward')} list="profile-areas" maxLength={120} />
          <datalist id="profile-areas">{AREAS.map((a) => <option key={a} value={a} />)}</datalist>
        </div>
        <Alert type={result.type}>{result.text}</Alert>
        <button className="btn-primary w-full" disabled={busy}>{busy ? 'Saving…' : 'Save changes'}</button>
      </form>
    </div>
  )
}
