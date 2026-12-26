// What to do when the API says the login is no longer valid (HTTP 401).
//
// Supabase refreshes tokens by itself and signs the browser out when the refresh fails. What it cannot know is that
// the server stopped accepting the session earlier (signed out on another device, account removed). Until now the
// page then showed an error on every request and the user stayed on it. Ending the local session sends them to the
// login page (ProtectedRoute does that when the session becomes null) with a one-line explanation.
// Kept free of imports so it can be tested without a browser.

export const SESSION_ENDED_KEY = 'session-ended'
export const SESSION_ENDED_MESSAGE = 'Your session has ended. Please log in again.'

let ending = null

function remember(storage) {
  try { storage?.setItem(SESSION_ENDED_KEY, '1') } catch { /* private mode: the redirect still happens */ }
}

/** Call with any failed API request. Does nothing unless it was a 401 for a browser that thinks it is logged in. */
export function endSessionOn401(error, client, storage = globalThis.sessionStorage) {
  if (error?.response?.status !== 401 || !client?.auth) return Promise.resolve(false)
  if (ending) return ending // several requests failing together end the session once
  ending = (async () => {
    try {
      const { data } = await client.auth.getSession()
      if (!data?.session) return false // not logged in: an ordinary 401, nothing to end
      remember(storage)
      await client.auth.signOut({ scope: 'local' }) // local only: the other devices are not our business here
      return true
    } catch {
      return false // the original error still reaches the caller
    } finally {
      ending = null
    }
  })()
  return ending
}

/** True once after a session was ended by endSessionOn401 (shown on the login page). */
export function takeSessionEndedNotice(storage = globalThis.sessionStorage) {
  try {
    const flagged = storage?.getItem(SESSION_ENDED_KEY) === '1'
    if (flagged) storage.removeItem(SESSION_ENDED_KEY)
    return flagged
  } catch {
    return false
  }
}
