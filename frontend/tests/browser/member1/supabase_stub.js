// STUB of src/lib/supabase.js for the browser harness. THERE IS NO SUPABASE HERE: no network call, no real session, no credentials.
// It reports a permanent signed-in official whose "access token" is simply the user name the harness backend knows ('admin').
// Add ?as=<name> to a URL to act as another name for the rest of the tab's life.
const user = { id: 'harness-admin', email: 'admin@example.com' }
const asParam = new URLSearchParams(location.search).get('as')
if (asParam) sessionStorage.setItem('harnessToken', asParam)
const session = { access_token: sessionStorage.getItem('harnessToken') || 'admin', user }
export const isConfigured = true
export const supabase = { auth: {
  getSession: async () => ({ data: { session } }),
  onAuthStateChange: () => ({ data: { subscription: { unsubscribe() {} } } }),
  signOut: async () => ({}),
} }
const chain = { on() { return chain }, subscribe() { return chain } }
supabase.channel = () => chain
supabase.removeChannel = () => {}
