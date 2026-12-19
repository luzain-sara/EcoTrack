# Supabase setup (one shared team project)

All three modules use **one** Supabase project. One person creates it and invites the others
(Organization → Team). Do not create a second project per module.

> Status (2026-12-19): the migration **has been applied to the shared EcoTrack project**
> (`urhrlenxavrdiwkkrecv`) and the Member 3 module was tested against it — see "Checks" at the bottom
> and [MEMBER3_PLAN.md](MEMBER3_PLAN.md). The project was empty beforehand. The migration is
> idempotent, so you never need to run it again unless it changes.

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
These settings are **shared by all three modules** — agree any change with the team first.
- Authentication → Sign In / Providers → **Email** enabled. *(already on)*
- For a classroom demo, **Confirm email** is off so new accounts can log in immediately.
  **Currently OFF** in the shared project, as set by Luzain for the classroom demonstration
  (`https://<ref>.supabase.co/auth/v1/settings` shows `"mailer_autoconfirm": true`, checked
  2026-12-19). If it is switched back on, the app shows "check your email" and a live demo needs a
  real inbox; Supabase's built-in mail sender also allows only a few emails per hour. Turn it back
  on (and re-verify registration) before any real use.
- Authentication → URL Configuration → Site URL `http://localhost:5173`; add your Vercel URL to
  Redirect URLs after deploying.
- Sign-up rejects addresses on domains that cannot receive mail (`@example.com`, `@x.test` ...).
  For fictional test accounts use the admin API instead (see step 6).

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

**Fictional test accounts** (accounts that do not need a real mailbox): create them with the admin
API from the `backend` folder; they are pre-confirmed and still get a `citizen` profile from the
trigger. Never commit the password.

Start `python` in the `backend` folder (venv active) and paste:

```python
from app.db import get_db
get_db().auth.admin.create_user({"email": "m3test.citizen1@example.com", "password": "<choose one>",
                                 "email_confirm": True, "user_metadata": {"full_name": "M3 Test Citizen1"}})
```

The accounts used for the 2026-12-19 run were `m3test.{citizen1,citizen2,admin,officer,driver}@example.com`.
They are test data: delete them from Authentication → Users (the profile rows go with them) before
going live.

## 7. Checks on the real project
Done on 2026-12-19:
- [x] A new account gets a `citizen` profile with role `citizen`, even if the sign-up data says `admin`.
- [x] Submit a complaint with a photo; the photo appears on the complaint page (signed link, bucket stays private).
- [x] A second citizen cannot open the first citizen's complaint, photo or incident (404).
- [x] The notification badge updates without reloading (Realtime) — about 1 second.
- [x] Database → Advisors → Security shows **0 errors**. Remaining warnings, all accepted:
  - `is_admin()` / `is_incident_officer()` callable by signed-in users — required by the RLS policies;
    they only answer "is the caller an admin?".
  - Leaked password protection disabled — only available on the Pro plan.
  - (`handle_new_user()` was flagged too; the migration now revokes its EXECUTE rights.)
- [x] Register a citizen through the sign-up form (2026-12-19, *Confirm email* off). Result: the
  account is created in Auth already confirmed, the trigger creates a `citizen` profile, the app opens
  the citizen dashboard immediately, and logout and login again both work. A sign-up that smuggles
  `role: admin` / `is_incident_officer: true` into its metadata still gets `citizen` / `false`; direct
  profile writes with the browser key return 403 and `PATCH /users/me` with `role` returns 422.
  Details in [MEMBER3_PLAN.md](MEMBER3_PLAN.md). The test accounts were deleted afterwards.

To re-run the automated checks against the real project (backend running on port 8000, test accounts
created, `E2E_PASSWORD` set to their shared password): `python -m scripts.e2e_real_supabase`. It
creates fictional complaints/incidents and is limited by the per-hour spam limits, so run it at most
once per hour or clear the test rows first.
