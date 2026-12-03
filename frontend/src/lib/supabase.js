import { createClient } from '@supabase/supabase-js'

// Only the PUBLIC anon key is used in the browser. The service-role key lives in the backend only.
const supabaseUrl = import.meta.env.VITE_SUPABASE_URL
const supabaseAnonKey = import.meta.env.VITE_SUPABASE_ANON_KEY

if (!supabaseUrl || !supabaseAnonKey) {
  console.error('Missing VITE_SUPABASE_URL or VITE_SUPABASE_ANON_KEY. Copy frontend/.env.example to frontend/.env')
}

export const supabase = createClient(supabaseUrl ?? '', supabaseAnonKey ?? '')
