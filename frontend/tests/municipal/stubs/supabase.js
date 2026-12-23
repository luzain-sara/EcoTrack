// The real axios instance asks Supabase for the session to attach the token: give it a fixed fake one.
export const supabase = { auth: { getSession: async () => ({ data: { session: { access_token: 'test-admin-token' } } }) } }
export const isConfigured = true
