// STUB of src/lib/supabase.js for the browser harness. THERE IS NO SUPABASE HERE: no network call, no real session, no credentials.
// The "access token" is simply the user name the harness backend knows (asha, bala, admin, officer, driver). Open a page with ?as=<name> to
// sign in as that name for the tab's lifetime; signOut really notifies the listeners, like Supabase does, so the app's redirect to /login runs.
let listeners = []
const params = new URLSearchParams(location.search)
if (params.get('as')) sessionStorage.setItem('harnessToken', params.get('as'))
const fromStore = () => { const t = sessionStorage.getItem('harnessToken'); return t ? { access_token: t, user: { id: 'u-' + t, email: t + '@example.com' } } : null }
let session = fromStore()
const emit = (event) => listeners.forEach((cb) => cb(event, session))
export const isConfigured = true
export const supabase = { auth: {
  getSession: async () => ({ data: { session } }),
  onAuthStateChange: (cb) => { listeners.push(cb); return { data: { subscription: { unsubscribe() { listeners = listeners.filter((x) => x !== cb) } } } } },
  signOut: async (opts) => { window.__signOutCalls = (window.__signOutCalls || 0) + 1; window.__signOutOpts = opts; sessionStorage.removeItem('harnessToken'); session = null; emit('SIGNED_OUT'); return { error: null } },
  signInWithPassword: async ({ email }) => { const t = email.split('@')[0]; sessionStorage.setItem('harnessToken', t); session = fromStore(); emit('SIGNED_IN'); return { error: null } },
  signUp: async () => ({ data: {}, error: null }),
} }
const chain = { on() { return chain }, subscribe() { return chain } }
supabase.channel = () => chain
supabase.removeChannel = () => {}
