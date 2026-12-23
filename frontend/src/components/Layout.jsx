import { useCallback, useEffect, useState } from 'react'
import { Link, NavLink, Outlet, useLocation } from 'react-router-dom'
import { useAuth } from '../context/auth'
import { api } from '../lib/api'
import { supabase } from '../lib/supabase'

function linksFor(profile) {
  if (profile.role === 'citizen') {
    return [['/', 'Dashboard'], ['/complaints/new', 'Report'], ['/complaints', 'My complaints'],
      ['/incidents', 'Incidents']]
  }
  if (profile.role === 'admin') {
    const links = [['/admin/complaints', 'Complaint review'], ['/fleet', 'Fleet'], ['/municipal', 'Municipal']]
    if (profile.is_incident_officer) links.push(['/admin/incidents', 'Serious incidents'])
    return links
  }
  if (profile.role === 'driver') return [['/', 'Home'], ['/driver', 'Driver portal']]
  return [['/', 'Home']]
}

/** Unread count: updated by Supabase Realtime, with polling as a fallback. */
function useUnreadCount(userId) {
  const [count, setCount] = useState(0)
  const { pathname } = useLocation()

  const refresh = useCallback(() => {
    api.get('/notifications', { params: { unread: true } })
      .then(({ data }) => setCount(data.unread_count))
      .catch(() => {}) // the badge is not worth an error message
  }, [])

  useEffect(refresh, [refresh, pathname])

  useEffect(() => {
    const timer = setInterval(refresh, 30000)
    window.addEventListener('notifications-changed', refresh)
    const channel = supabase
      // unique name: React may run this effect twice before the old channel is gone
      .channel(`notifications-${userId}-${Math.random().toString(36).slice(2)}`)
      .on('postgres_changes',
        { event: 'INSERT', schema: 'public', table: 'notifications', filter: `user_id=eq.${userId}` },
        refresh)
      .subscribe()
    return () => {
      clearInterval(timer)
      window.removeEventListener('notifications-changed', refresh)
      supabase.removeChannel(channel)
    }
  }, [userId, refresh])

  return count
}

export default function Layout() {
  const { profile, logout } = useAuth()
  const unread = useUnreadCount(profile.id)
  // the municipal dashboard has its own sidebar and wide tables: give it the full width under the same header
  const wide = useLocation().pathname.startsWith('/municipal')

  async function handleLogout() {
    await logout()
    // full reload, so the next person does not inherit this user's page or data
    window.location.assign('/login')
  }

  const navClass = ({ isActive }) =>
    `whitespace-nowrap rounded-lg px-3 py-2 text-sm font-medium ${isActive ? 'bg-emerald-100 text-emerald-900' : 'text-slate-600 hover:bg-slate-100'}`

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      <header className="sticky top-0 z-10 border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-5xl items-center justify-between gap-2 px-4 py-3">
          <Link to="/" className="text-lg font-bold text-emerald-700">SmartWaste</Link>
          <div className="flex items-center gap-1 sm:gap-3">
            <Link to="/notifications" className="relative rounded-lg p-2 hover:bg-slate-100"
              aria-label={`Notifications, ${unread} unread`}>
              🔔
              {unread > 0 && (
                <span className="absolute -right-0.5 -top-0.5 min-w-5 rounded-full bg-red-600 px-1 text-center text-xs font-bold text-white">
                  {unread > 99 ? '99+' : unread}
                </span>
              )}
            </Link>
            <Link to="/profile" className="max-w-24 truncate rounded-lg p-2 text-sm font-medium hover:bg-slate-100 min-[360px]:max-w-32 sm:max-w-48">
              {profile.full_name || 'My profile'}
            </Link>
            <button type="button" className="btn-secondary !px-3 !py-1.5" onClick={handleLogout}>Log out</button>
          </div>
        </div>
        <nav aria-label="Main" className="mx-auto flex max-w-5xl flex-wrap gap-1 px-3 pb-2">
          {linksFor(profile).map(([to, text]) => (
            <NavLink key={to} to={to} end className={navClass}>{text}</NavLink>
          ))}
        </nav>
      </header>
      <main className={wide ? 'w-full' : 'mx-auto max-w-5xl px-4 py-5'}>
        <Outlet />
      </main>
      <footer className="px-4 pb-6 text-center text-xs text-slate-400">
        Academic prototype. Not an official BBMP or police service.
      </footer>
    </div>
  )
}
