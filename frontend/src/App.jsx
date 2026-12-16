import { BrowserRouter, Link, Navigate, Route, Routes } from 'react-router-dom'
import Layout from './components/Layout'
import ProtectedRoute from './components/ProtectedRoute'
import { Alert, Empty } from './components/ui'
import AuthProvider from './context/AuthProvider'
import { useAuth } from './context/auth'
import { isConfigured } from './lib/supabase'
import ComplaintReview from './pages/admin/ComplaintReview'
import ComplaintReviewDetail from './pages/admin/ComplaintReviewDetail'
import IncidentReview from './pages/admin/IncidentReview'
import IncidentReviewDetail from './pages/admin/IncidentReviewDetail'
import Login from './pages/auth/Login'
import Register from './pages/auth/Register'
import ComplaintDetail from './pages/citizen/ComplaintDetail'
import Dashboard from './pages/citizen/Dashboard'
import IncidentDetail from './pages/citizen/IncidentDetail'
import MyComplaints from './pages/citizen/MyComplaints'
import MyIncidents from './pages/citizen/MyIncidents'
import NewComplaint from './pages/citizen/NewComplaint'
import ReportIncident from './pages/citizen/ReportIncident'
import Notifications from './pages/Notifications'
import Profile from './pages/Profile'

/** "/" shows something different for each role. */
function Home() {
  const { profile } = useAuth()
  if (profile.role === 'admin') return <Navigate to="/admin/complaints" replace />
  if (profile.role === 'driver') {
    return <Empty>You are signed in as a driver. The driver portal is part of the truck dispatch module.</Empty>
  }
  return <Dashboard />
}

export default function App() {
  if (!isConfigured) {
    return (
      <div className="mx-auto max-w-md p-6">
        <Alert>
          The app is not configured. Copy <code>frontend/.env.example</code> to <code>frontend/.env</code>,
          fill in your Supabase URL and anon key, then restart <code>npm run dev</code>.
        </Alert>
      </div>
    )
  }

  return (
    <AuthProvider>
      <BrowserRouter>
        <Routes>
          <Route path="/login" element={<Login />} />
          <Route path="/register" element={<Register />} />

          {/* any logged-in user */}
          <Route element={<ProtectedRoute />}>
            <Route element={<Layout />}>
              <Route path="/" element={<Home />} />
              <Route path="/notifications" element={<Notifications />} />
              <Route path="/profile" element={<Profile />} />
              <Route path="*" element={<Empty>Page not found. <Link className="link" to="/">Go home</Link></Empty>} />

              <Route element={<ProtectedRoute roles={['citizen']} />}>
                <Route path="/complaints" element={<MyComplaints />} />
                <Route path="/complaints/new" element={<NewComplaint />} />
                <Route path="/complaints/:id" element={<ComplaintDetail />} />
                <Route path="/incidents" element={<MyIncidents />} />
                <Route path="/incidents/new" element={<ReportIncident />} />
                <Route path="/incidents/:id" element={<IncidentDetail />} />
              </Route>

              <Route element={<ProtectedRoute roles={['admin']} />}>
                <Route path="/admin/complaints" element={<ComplaintReview />} />
                <Route path="/admin/complaints/:id" element={<ComplaintReviewDetail />} />
              </Route>

              <Route element={<ProtectedRoute roles={['admin']} officerOnly />}>
                <Route path="/admin/incidents" element={<IncidentReview />} />
                <Route path="/admin/incidents/:id" element={<IncidentReviewDetail />} />
              </Route>
            </Route>
          </Route>
        </Routes>
      </BrowserRouter>
    </AuthProvider>
  )
}
