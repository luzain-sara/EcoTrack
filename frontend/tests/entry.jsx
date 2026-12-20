/* oxlint-disable react/only-export-components -- test-only entry that re-exports helpers for the node tests */
import { renderToStaticMarkup } from 'react-dom/server'
import { prerender } from 'react-dom/static'
import { StaticRouter } from 'react-router-dom'
import { AppRoutes } from '../src/App'
import { AuthContext } from '../src/context/auth'

export { errorMessage } from '../src/lib/api'

function tree(path, profile) {
  const auth = {
    session: profile ? { user: { id: profile.id } } : null,
    profile, profileError: '', loading: false,
    retry() {}, logout() {}, setProfile() {},
  }
  return (
    <AuthContext.Provider value={auth}>
      <StaticRouter location={path}>
        <AppRoutes />
      </StaticRouter>
    </AuthContext.Provider>
  )
}

export function renderPage(path, profile) {
  return renderToStaticMarkup(tree(path, profile))
}

/** Like renderPage, but waits for lazily loaded pages (the /municipal dashboard and its map) to arrive. */
export async function renderPageAsync(path, profile) {
  const { prelude } = await prerender(tree(path, profile))
  // prerender separates neighbouring text with <!-- -->; renderToStaticMarkup does not, so strip it to keep the tests alike
  return (await new Response(prelude).text()).replaceAll('<!-- -->', '')
}

// test-only re-exports; this file is not part of the app bundle
export { REJECT_WARNING, autoCheckFoundSomething, canCheckFleet, canReject, cancellationNotice, dispatchPanel, dispatchProblem,
  shouldAutoCheck, singleFlight } from '../src/lib/dispatch'
