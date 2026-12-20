/* oxlint-disable react/only-export-components -- test-only entry that re-exports helpers for the node tests */
import { renderToStaticMarkup } from 'react-dom/server'
import { StaticRouter } from 'react-router-dom'
import { AppRoutes } from '../src/App'
import { AuthContext } from '../src/context/auth'

export { errorMessage } from '../src/lib/api'

export function renderPage(path, profile) {
  const auth = {
    session: profile ? { user: { id: profile.id } } : null,
    profile, profileError: '', loading: false,
    retry() {}, logout() {}, setProfile() {},
  }
  return renderToStaticMarkup(
    <AuthContext.Provider value={auth}>
      <StaticRouter location={path}>
        <AppRoutes />
      </StaticRouter>
    </AuthContext.Provider>,
  )
}

// test-only re-exports; this file is not part of the app bundle
export { REJECT_WARNING, autoCheckFoundSomething, canCheckFleet, canReject, cancellationNotice, dispatchPanel, dispatchProblem,
  shouldAutoCheck, singleFlight } from '../src/lib/dispatch'
