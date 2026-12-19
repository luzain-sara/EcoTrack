import { useCallback, useEffect, useState } from 'react'
import { api, errorMessage } from '../lib/api'
import { supabase } from '../lib/supabase'
import { AuthContext } from './auth'

export default function AuthProvider({ children }) {
  const [session, setSession] = useState(undefined) // undefined = still checking
  const [loaded, setLoaded] = useState({ userId: null, profile: null, error: '' })
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    supabase.auth.getSession().then(({ data }) => setSession(data.session))
    const { data } = supabase.auth.onAuthStateChange((_event, next) => setSession(next))
    return () => data.subscription.unsubscribe()
  }, [])

  const userId = session?.user?.id ?? null

  // The role comes from our backend (database), never from the browser
  useEffect(() => {
    if (!userId) return
    let cancelled = false
    api.get('/users/me')
      .then(({ data }) => !cancelled && setLoaded({ userId, profile: data, error: '' }))
      .catch((error) => !cancelled && setLoaded({ userId, profile: null, error: errorMessage(error) }))
    return () => { cancelled = true }
  }, [userId, attempt])

  const current = userId && loaded.userId === userId
  const setProfile = useCallback(
    (profile) => setLoaded({ userId: profile.id, profile, error: '' }), [])

  const logout = useCallback(async () => {
    await supabase.auth.signOut()
    setLoaded({ userId: null, profile: null, error: '' })
  }, [])

  const value = {
    session,
    profile: current ? loaded.profile : null,
    profileError: current ? loaded.error : '',
    loading: session === undefined || Boolean(userId && !current),
    retry: () => { setLoaded({ userId: null, profile: null, error: '' }); setAttempt((n) => n + 1) },
    setProfile,
    logout,
  }
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
}
