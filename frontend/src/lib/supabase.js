import { createClient } from '@supabase/supabase-js'

// Only the PUBLIC anon key is used in the browser. The service-role key lives in the backend only.
const supabaseUrl = import.meta.env.VITE_SUPABASE_URL
const supabaseAnonKey = import.meta.env.VITE_SUPABASE_ANON_KEY

export const isConfigured = Boolean(supabaseUrl && supabaseAnonKey)

// null when .env is missing; App shows setup instructions instead of crashing
export const supabase = isConfigured ? createClient(supabaseUrl, supabaseAnonKey) : null
