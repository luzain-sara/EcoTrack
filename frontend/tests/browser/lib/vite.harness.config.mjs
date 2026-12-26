// Vite config for the browser harness ONLY (never used by `npm run dev` or `npm run build`).
//  * every import of src/lib/supabase is replaced by the suite's STUB (no real Supabase client is ever created),
//  * .env files are NOT read (envDir is an empty folder), and VITE_SUPABASE_* are forced empty,
//  * the API URL is a loopback address chosen by run.mjs; anything else aborts the start.
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'
import { defineConfig } from 'vite'

const api = process.env.HARNESS_API
const stub = process.env.HARNESS_STUB
const port = Number(process.env.HARNESS_WEB_PORT)
if (!api || !/^http:\/\/127\.0\.0\.1:\d+$/.test(api)) throw new Error(`harness: HARNESS_API must be http://127.0.0.1:<port>, got ${JSON.stringify(api)}`)
if (!stub || !port) throw new Error('harness: HARNESS_STUB and HARNESS_WEB_PORT are required (start it through tests/browser/run.mjs)')

export default defineConfig({
  root: process.env.HARNESS_FRONTEND,
  envDir: process.env.HARNESS_EMPTY_ENV_DIR,
  plugins: [react(), tailwindcss(), { name: 'harness-stub-supabase', enforce: 'pre', resolveId(source) { if (/^(\.\.?\/)+(lib\/)?supabase$/.test(source)) return stub } }],
  server: { port, host: '127.0.0.1', strictPort: true },
  define: {
    'import.meta.env.VITE_API_URL': JSON.stringify(api),
    'import.meta.env.VITE_SUPABASE_URL': JSON.stringify(''),
    'import.meta.env.VITE_SUPABASE_ANON_KEY': JSON.stringify(''),
  },
})
