# SmartWaste Frontend (React + Vite + Tailwind)

```powershell
cd frontend
npm install
copy .env.example .env      # then fill in real values (docs/SUPABASE_SETUP.md)
npm run dev                 # http://localhost:5173
```

- `npm run build` - production build
- `npm test` - renders every page with sample data and checks role restrictions
- `npm run lint`

## Deploy (Vercel)
Root directory `frontend`, framework Vite. Add `VITE_SUPABASE_URL`, `VITE_SUPABASE_ANON_KEY`
and `VITE_API_URL` (your Render URL). `vercel.json` already handles page refreshes.
