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
