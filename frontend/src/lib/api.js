import axios from 'axios'
import { endSessionOn401 } from './session'
import { supabase } from './supabase'

export const api = axios.create({
  baseURL: `${(import.meta.env.VITE_API_URL || 'http://localhost:8000').replace(/\/$/, '')}/api`,
  timeout: 60000, // free hosting can take a while to wake up
})

// Attach the logged-in user's token to every request
api.interceptors.request.use(async (config) => {
  const { data } = await supabase.auth.getSession()
  if (data.session) config.headers.Authorization = `Bearer ${data.session.access_token}`
  return config
})

// The server no longer accepts this login (signed out elsewhere, account removed): go back to the login page
// instead of leaving every screen showing an error. The caller still gets the original error.
api.interceptors.response.use(
  (response) => response,
  async (error) => {
    await endSessionOn401(error, supabase)
    return Promise.reject(error)
  },
)

const BAD_LINK = 'This link is not valid. Go back and open the item from your list.'

/** Turns any API error into a sentence that can be shown to the user. */
export function errorMessage(error) {
  const detail = error?.response?.data?.detail
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail)) {
    // A problem in the address (e.g. /complaints/abc) is not something the user typed in a form
    if (detail.some((item) => item.loc?.[0] === 'path')) return BAD_LINK
    return detail.map((item) => `${item.loc?.at(-1) ?? 'input'}: ${item.msg}`).join('. ')
  }
  if (error?.code === 'ERR_NETWORK') return 'Cannot reach the server. Check that the backend is running.'
  return error?.message || 'Something went wrong'
}
