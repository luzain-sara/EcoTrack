import { useState } from 'react'
import { Link, Navigate, useLocation } from 'react-router-dom'
import { Alert } from '../../components/ui'
import { useAuth } from '../../context/auth'
import { SESSION_ENDED_MESSAGE, takeSessionEndedNotice } from '../../lib/session'
import { supabase } from '../../lib/supabase'
import AuthShell from './AuthShell'

export default function Login() {
  const { session } = useAuth()
  const location = useLocation()
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState(() => (takeSessionEndedNotice() ? SESSION_ENDED_MESSAGE : ''))
  const [busy, setBusy] = useState(false)

  if (session) return <Navigate to={location.state?.from || '/'} replace />

  async function handleSubmit(event) {
    event.preventDefault()
    setBusy(true)
    setError('')
    const { error: failure } = await supabase.auth.signInWithPassword({ email: email.trim(), password })
    if (failure) setError(failure.message)
    setBusy(false)
  }

  return (
    <AuthShell title="Log in">
      <form className="space-y-3" onSubmit={handleSubmit}>
        <Alert>{error}</Alert>
        <div>
          <label className="label" htmlFor="email">Email</label>
          <input id="email" className="input" type="email" autoComplete="email" required
            value={email} onChange={(e) => setEmail(e.target.value)} />
        </div>
        <div>
          <label className="label" htmlFor="password">Password</label>
          <input id="password" className="input" type="password" autoComplete="current-password" required
            value={password} onChange={(e) => setPassword(e.target.value)} />
        </div>
        <button className="btn-primary w-full" disabled={busy}>{busy ? 'Logging in…' : 'Log in'}</button>
      </form>
      <p className="text-center text-sm">New here? <Link className="link" to="/register">Create a citizen account</Link></p>
    </AuthShell>
  )
}
