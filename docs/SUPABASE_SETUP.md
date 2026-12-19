# Supabase setup (one shared team project)

All three modules use **one** Supabase project. One person creates it and invites the others
(Organization → Team). Do not create a second project per module.

> Status: the migration has been tested on a throwaway Postgres (`supabase/tests`), **not yet on a
> real Supabase project**.

## 1. Create the project
supabase.com → New project. Choose a region near India (for example Mumbai or Singapore) and keep
the database password somewhere safe.

## 2. Check for tables a teammate already made
SQL Editor → run:

```sql
select table_name, column_name, data_type
from information_schema.columns where table_schema = 'public'
order by table_name, ordinal_position;
```

- Empty result: continue.
- A `profiles` table exists: the migration adds any missing columns. Check that its `id` is a `uuid`
  referencing `auth.users`, and that `role` uses the values `citizen`, `admin`, `driver`.
  It also **removes all direct browser access** except `select`, so tell the person who made it.
- `complaints`, `incidents` or `notifications` exist with other columns: stop and agree on one
  schema first.

## 3. Run the migration
SQL Editor → New query → paste all of
[`supabase/migrations/001_member3_citizen_portal.sql`](../supabase/migrations/001_member3_citizen_portal.sql)
→ Run. It is safe to run again.

It creates the tables, Row Level Security rules, two **private** storage buckets
(`complaint-images`, `incident-evidence`) and enables Realtime for notifications.

## 4. Authentication settings
- Authentication → Sign In / Providers → **Email** enabled.
- For a classroom demo, turn **Confirm email** off so new accounts can log in immediately.
  (If you leave it on, the app shows "check your email".)
- Authentication → URL Configuration → Site URL `http://localhost:5173`; add your Vercel URL to
  Redirect URLs after deploying.

## 5. Keys
Project Settings → API Keys:

| Value | Goes in | Safe in browser? |
|---|---|---|
| Project URL | `backend/.env` and `frontend/.env` | yes |
| anon / publishable key | `frontend/.env` → `VITE_SUPABASE_ANON_KEY` | yes |
| service_role / secret key | `backend/.env` → `SUPABASE_SERVICE_ROLE_KEY` | **never** |

## 6. Create the officer and driver accounts
Register them in the app like any citizen, then, from the `backend` folder with the venv active:

```powershell
python -m scripts.set_role officer@example.com admin --incident-officer
python -m scripts.set_role admin@example.com admin
python -m scripts.set_role driver@example.com driver
```

Log out and in again (or reload) to see the new role.

## 7. Checks to do once on the real project
- [ ] Register a citizen; a row appears in `profiles` with role `citizen`.
- [ ] Submit a complaint with a photo; the photo appears on the complaint page.
- [ ] A second citizen cannot open the first citizen's complaint link.
- [ ] The notification badge updates without reloading (Realtime).
- [ ] Database → Advisors → Security shows no errors.
