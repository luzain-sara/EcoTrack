import { useState } from 'react'
import { Link, Navigate } from 'react-router-dom'
import { Alert } from '../../components/ui'
import { useAuth } from '../../context/auth'
import { supabase } from '../../lib/supabase'
import AuthShell from './AuthShell'

const FIELDS = [
  ['full_name', 'Full name', { type: 'text', autoComplete: 'name', required: true, minLength: 2, maxLength: 120 }],
  ['phone', 'Phone (optional)', { type: 'tel', autoComplete: 'tel', pattern: '\\+?[0-9 \\-]{7,15}' }],
  ['email', 'Email', { type: 'email', autoComplete: 'email', required: true }],
  ['password', 'Password (at least 8 characters)', { type: 'password', autoComplete: 'new-password', required: true, minLength: 8 }],
  ['confirm', 'Confirm password', { type: 'password', autoComplete: 'new-password', required: true }],
]

export default function Register() {
  const { session } = useAuth()
  const [form, setForm] = useState({ full_name: '', phone: '', email: '', password: '', confirm: '' })
  const [error, setError] = useState('')
  const [sent, setSent] = useState(false)
  const [busy, setBusy] = useState(false)

  if (session) return <Navigate to="/" replace />

  async function handleSubmit(event) {
    event.preventDefault()
    setError('')
    if (form.password !== form.confirm) return setError('The two passwords do not match.')
    setBusy(true)
    // No role is sent: the database makes every new account a citizen
    const { data, error: failure } = await supabase.auth.signUp({
      email: form.email.trim(),
      password: form.password,
      options: {
        data: { full_name: form.full_name.trim(), phone: form.phone.trim() || null },
        emailRedirectTo: window.location.origin,
      },
    })
    setBusy(false)
    if (failure) return setError(failure.message)
    if (!data.session) setSent(true) // email confirmation is switched on in Supabase
  }

  if (sent) {
    return (
      <AuthShell title="Check your email">
        <Alert type="success">We sent a confirmation link to {form.email}. Open it, then log in.</Alert>
        <Link className="btn-primary w-full" to="/login">Go to log in</Link>
      </AuthShell>
    )
  }

  return (
    <AuthShell title="Create a citizen account">
      <form className="space-y-3" onSubmit={handleSubmit}>
        <Alert>{error}</Alert>
        {FIELDS.map(([name, text, props]) => (
          <div key={name}>
            <label className="label" htmlFor={name}>{text}</label>
            <input id={name} className="input" {...props} value={form[name]}
              onChange={(e) => setForm({ ...form, [name]: e.target.value })} />
          </div>
        ))}
        <button className="btn-primary w-full" disabled={busy}>{busy ? 'Creating account…' : 'Register'}</button>
      </form>
      <p className="text-center text-sm">Already registered? <Link className="link" to="/login">Log in</Link></p>
    </AuthShell>
  )
}
