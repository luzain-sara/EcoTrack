import { Navigate, Outlet, useLocation } from 'react-router-dom'
import { useAuth } from '../context/auth'
import { Alert, Spinner } from './ui'

/**
 * Hides pages from the wrong users. This is for convenience only - the real
 * protection is in the backend, which checks the role on every request.
 */
export default function ProtectedRoute({ roles, officerOnly = false }) {
  const { session, profile, profileError, loading, retry, logout } = useAuth()
  const location = useLocation()

  if (loading) return <Spinner />
  if (!session) return <Navigate to="/login" replace state={{ from: location.pathname }} />
  if (!profile) {
    return (
      <div className="mx-auto max-w-md space-y-3 p-6">
        <Alert>Could not load your account. {profileError}</Alert>
        <div className="flex gap-2">
          <button type="button" className="btn-primary" onClick={retry}>Try again</button>
          <button type="button" className="btn-secondary" onClick={logout}>Log out</button>
        </div>
      </div>
    )
  }
  if ((roles && !roles.includes(profile.role)) || (officerOnly && !profile.is_incident_officer)) {
    return (
      <div className="mx-auto max-w-md p-6">
        <Alert type="warning">You do not have permission to open this page.</Alert>
      </div>
    )
  }
  return <Outlet />
}
