// Stand-in for the Supabase client in API tests: only hands out a fake session token.
export const isConfigured = true
export const supabase = { auth: { getSession: async () => ({ data: { session: { access_token: 'test-token' } } }) } }
