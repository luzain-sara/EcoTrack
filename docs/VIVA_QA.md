# Member 3 — Viva questions and answers

Answers describe what the code in this repository actually does. File names are given so you can
open the code when asked "show me".

## A. Scope and design

**1. What is your part of the project?**
The citizen side and the safety side: sign-up and login, roles, complaint submission with photo and
GPS location, complaint tracking, the official's review screens, notifications, and serious-incident
reporting with a simulated police referral. I do not monitor bins (Member 1) and I do not choose or
move trucks (Member 2). I only *ask* Member 2 for a recommendation and show what comes back.

**2. Draw the architecture.**
React (Vite) in the browser → FastAPI → Supabase (Auth, Postgres, Storage). The browser talks to
Supabase directly for exactly two things: logging in, and a Realtime subscription to its own
notifications. Everything else goes browser → FastAPI → database.

**3. Why put FastAPI between the browser and the database? Supabase can be queried directly.**
Because business rules must run on a server we control: allowed status transitions, who may see
what, spam limits, photo checks, audit logging. With direct table access the browser could skip any
of them. Here the browser cannot even write: the migration revokes insert/update/delete from the
`anon` and `authenticated` roles. Only the backend, holding the service-role key, writes.

**4. If the backend uses the service-role key, which bypasses Row Level Security, why have RLS?**
Defence in depth. If someone ever copies the public key and calls the database directly, RLS and
the revoked grants still stop them. The tests prove it: `supabase/tests/migration.test.mjs` runs the
real SQL in PGlite and checks that a citizen cannot read another citizen's notification or write a
table, and `e2e_real_supabase.py` repeats those attempts against the real project.

**5. Where does the service-role key live? Could it reach the browser?**
Only in `backend/.env`, which is gitignored. The frontend has only the public (publishable) key in
`frontend/.env`. The frontend never imports the backend settings, and git history contains no key.

**6. Why `profiles` instead of a `users` table?**
Supabase already owns `auth.users` (emails, password hashes). We must not touch it, so `profiles`
holds our extra fields (name, phone, ward, role, `is_incident_officer`) with `id` referencing
`auth.users`. A trigger creates the profile row on sign-up.

## B. Authentication and roles

**7. How does login work end to end?**
`supabase.auth.signInWithPassword` in the browser returns a JWT. `lib/api.js` attaches it as a
Bearer token on every API call. `backend/app/auth.py` calls `db.auth.get_user(token)`, so Supabase
verifies the signature and expiry, then reads the user's role from `profiles`.

**8. Can a user make themselves an admin when signing up?**
No. The `handle_new_user` trigger always creates a `citizen` and ignores the sign-up metadata. We
tested this on the real project: a sign-up that sent `role: admin` still got a citizen profile.
Promotion happens only through `python -m scripts.set_role`, run by someone with the server key, and
it writes an audit-log row. Also, the profile update endpoint rejects any `role` field with 422.

**9. What are the roles?**
`citizen`, `admin` (BBMP official) and `driver` (screens belong to Member 2). Admins may also carry
`is_incident_officer`; only those can open serious incidents. It is a flag, not a fourth role,
so an ordinary official does not see sensitive reports.

**10. Where is the role enforced: frontend or backend?**
Both, but only the backend counts. `ProtectedRoute` hides pages and sends the user away so the
interface is tidy. `require_admin` and `require_officer` in `auth.py` are the real checks; a
citizen calling `/api/admin/complaints` with curl gets 403.

**11. Why does asking for someone else's complaint return 404, not 403?**
403 would confirm the record exists. A tracking ID is guessable (`BLR-CMP-1001`, `1002`…), so
we answer "not found" for anything that is not yours, and an attacker cannot enumerate records.

**12. Where is the token stored? Is that safe?**
supabase-js keeps the session in `localStorage`. That is the library default, and it means an XSS
bug could read it. React escapes output and we render no raw HTML, which reduces the risk. A
production system could move to httpOnly cookies. I list this as a known limitation.

**13. Email confirmation?**
For the classroom demo the shared project has "Confirm email" switched off, so a new citizen can log
in straight after registering. I tested that through the real form on 2026-12-19: account created,
citizen profile created by the trigger, dashboard opened, logout and login worked. With the setting
on, a new user would have to click the emailed link first; I have not tested that path with a real
inbox. My five older test accounts were made through the admin API because Supabase rejects fake domains.

## C. Complaints

**14. Walk me through a complaint from submission to resolution.**
`POST /api/complaints` (multipart) validates the fields, checks the photo, uploads it to the private
`complaint-images` bucket, inserts the row with a tracking ID `BLR-CMP-NNNN` from a database
sequence, writes a history row, and notifies the citizen. An official then moves it:
SUBMITTED → UNDER_REVIEW → VERIFIED → ASSIGNED → IN_PROGRESS → RESOLVED. REJECTED and DUPLICATE end it.

**15. How are illegal status jumps prevented?**
`COMPLAINT_TRANSITIONS` in `constants.py` is a table of allowed next states; anything else returns
409. `ASSIGNED` is not reachable from the status endpoint at all; it happens only when the official
approves a dispatch. Resolved, rejected and duplicate are terminal.

**16. Two officials click at the same time. What happens?**
The update is optimistic: `UPDATE … WHERE status = <the status I read>`. If another official already
changed it, zero rows match and the second one gets a conflict instead of overwriting.

**17. How do you validate a photo?**
Extension and the browser-supplied content type are not trusted. The backend reads the first bytes
(magic numbers) to recognise JPEG, PNG or WEBP, rejects anything else, and rejects files over
5 MB (413). The stored file name is generated by us, not by the user.

**18. How do citizens see the photo if the bucket is private?**
The backend creates a signed URL that expires after one hour and puts it in the response. Nobody can
guess a permanent public link.

**19. What stops someone flooding the system?**
A per-user limit counted from the database: 10 complaints and 5 incidents per hour, then 429.
Because it counts rows, it survives backend restarts. The weakness: it is per account, not per IP,
so a person with many accounts could bypass it. A real system would add IP-based limits at a proxy.

**20. How does the GPS feature work, and what if the user refuses?**
`LocationFields.jsx` calls `navigator.geolocation.getCurrentPosition` with a 15-second timeout. On
success it fills latitude and longitude and drops the pin; on denial or timeout it shows
"Could not read your location. Tap the map instead." and the citizen can still place a pin. The
server checks that coordinates are valid numbers. (Honest note: I tested the success path with a
simulated position and the failure path for real; a real phone has not been tried.)

**21. What is a "duplicate"?**
An official enters the tracking ID of the original; the backend looks it up, rejects an unknown ID
with a clear message, and records "Already reported as BLR-CMP-xxxx" in the history, which the
citizen sees.

**22. What are internal notes?**
History rows flagged `is_internal`. Citizens' history queries filter them out in the service layer;
the demo shows they never reach the reporter.

## D. Serious incidents

**23. Why are incidents separate from complaints?**
They are sensitive (suspicious objects, possible remains, chemical or biomedical hazards). Separate
tables and screens mean that trucks, ordinary officials and Members 1 and 2's code never touch them.
Only the reporter and incident officers can see an incident, and incident views are audit-logged.

**24. Is the police referral real?**
No, and the app says so everywhere. It creates a row in `police_referrals` with a reference like
`SIM-REF-2026-0001`; a database check constraint forces `is_simulated = true`, and every response
carries the disclaimer. Nothing is sent to any police system and no FIR is filed. The reporter does
not see the station or summary.

**25. What if a real emergency is reported through the app?**
The form says "In immediate danger call 112" (police 100) and an `immediate_danger` checkbox flags
the report for the officer. The app is not an emergency service and says so.

**26. How does the officer's private note differ from a public one?**
When updating status the officer chooses "Show this note to the reporter". If unticked, the note is
stored as staff-only history; the reporter's API response filters it out. A reporter also gets no
evidence link.

## E. Notifications and Realtime

**27. How do notifications arrive without a refresh?**
Each status change inserts a `notifications` row. The browser subscribes (Supabase Realtime,
`components/Layout.jsx`) to inserts on that table. RLS allows a user to read only their own rows,
and Realtime respects that, so each person only receives their own events. Measured delay on the real
project: about one second.

**28. Why can the browser read `notifications` directly when it can read nothing else?**
Realtime needs table read access. It is the single deliberate exception, protected by an RLS
policy `user_id = auth.uid()`. Writes still go only through the backend.

## F. Integration with other members

**29. How do you connect to Member 2 (truck dispatch)?**
Through an adapter, `services/dispatch.py`. If `DISPATCH_API_URL` is empty it uses
`MockDispatchClient` (fixed sample truck, labelled MOCK DATA). If set, `HttpDispatchClient` calls
Member 2's API. The endpoint contract is in `docs/API.md` and `docs/INTEGRATION_GUIDE.md`. Member 2
reports progress back to `POST /api/integrations/collection-status`.

**30. How is that callback protected?**
By a shared secret in the `X-Integration-Key` header, compared with `hmac.compare_digest` (constant
time). There are three different keys, one per direction, so leaking one does not open the others.
With no key configured the endpoint answers 503, so it is never open by accident.

**31. Why do you not pick the truck yourself?**
That is Member 2's responsibility (distance, capacity, availability). Mine is the citizen's report.
Doing both would duplicate work and create conflicting logic.

**32. Is your module integrated with the others today?**
Honestly, no. As of 2026-12-19 neither teammate has pushed code (`main` and `feature/truck-dispatch`
are still the initial commit). The connection points exist and are tested against mocks; the real
connection is two environment variables once their APIs exist.

## G. Testing and quality

**33. How did you test it?**
- 41 backend API tests using an in-memory fake Supabase.
- 30 frontend tests (page rendering, role guards, empty/404/bad-link messages, mobile nav).
- 22 database tests that run the real migration SQL in PGlite.
- 162 checks in `e2e_real_supabase.py` against the real Supabase project.
- Manual browser walk-through of every screen and button.
Total 254 automated checks, all passing, plus lint and a production build.

**34. The backend tests use a fake Supabase. Why trust them?**
Fake tests are fast but could hide real differences, which is why the real-project script exists.
It found a genuine issue the fake could not: the sign-up trigger function was callable by signed-in
users. I fixed it in the migration and added a regression test that fails on the old SQL.

**35. What did the real testing find?**
Besides that, it showed that Supabase rejects non-deliverable email domains, and that the project's
Confirm-email setting was on (it has since been switched off for the demo and registration re-tested).
Both are documented in `docs/SUPABASE_SETUP.md`.

## G2. Added 2026-12-23

**36. How do you know that every route is protected, including ones added later?**
`backend/tests/test_authorization_matrix.py` reads the application's own route list (its OpenAPI schema) and calls every operation with no token, a forged token, a citizen, a driver, an ordinary admin and an incident officer. Only the health routes answer without a login, only the listed citizen routes work for a citizen or a driver, and the officer-only incident routes refuse an ordinary admin. A route added without a check fails the test. I checked the test by removing the admin check from one route: it failed.

**37. What happens when a login stops being valid while the page is open?**
Supabase refreshes tokens and signs the browser out when that fails. If the server stops accepting the session earlier (signed out on another device, account removed) the API answers 401. The browser now ends its local session, the router sends the user to the login page, and the page says "Your session has ended. Please log in again." once. Only a 401 from a browser that holds a session does this. Checked with unit tests and in a real browser with a stand-in session; **not** against the real Supabase project, so whether "sign out everywhere" makes the server answer 401 at once is untested.

**38. Could someone get around the complaint limit by sending many requests at once?**
Not any more. The limit counts first and inserts, so simultaneous requests at the limit could all pass the check (shown on a local PostgreSQL: up to 5 stored against a limit of 3). Now, after inserting, the server counts again including the new row; if the count is over the limit it withdraws the new row and its photo and answers 429 before any history or notification is written. No migration was needed. The trade-off is that under simultaneous requests right at the limit a request can be refused although room remained (about one round in five in my test), and a tracking number can be skipped. If the recount itself fails, the submission is kept. Tested with deterministic tests (five fail if the recount is removed) and on a throwaway local PostgreSQL in threads; not through PostgREST, several processes, or hosted Supabase.

**39. Why does every request ask Supabase who you are?**
So that a signed-out or removed account stops working immediately, and the role is always read fresh from the database. The price is one Auth call and one profile query per request. Caching the token would be faster and would delay revocation; for this system I chose revocation.

**40. What if the truck only collects part of the waste?**
The fleet service keeps the original request as collected and creates a follow-up, and reports how many follow-ups are open or cancelled. The complaint then stays In progress instead of Resolved, the collection report is answered 409 (`COLLECTION_PARTIAL` or `COLLECTION_INCOMPLETE`), and the officer sees why. If the counts are missing or unreadable we refuse rather than assume zero. No truck is approved automatically. Tested against a fake and her real routes in process, not on the hosted project.

## H. Limitations — say these before the examiner does

- No database transactions: a status update and its history row are two separate calls. A crash
  between them could leave a missing history row. A Postgres function would fix this.
- Approving dispatch calls Member 2 first and then updates our status. If our update failed, the two
  systems could disagree.
- A complaint rejected after a truck was recommended does not cancel Member 2's pending request.
- Each API call makes two round trips to Supabase (verify token, read profile), so pages take roughly
  one to three seconds on the free plan. Caching the profile for a minute would help.
- `/docs` (Swagger) is publicly reachable; disable it in production. Uploads are fully received
  before the 5 MB check, so production needs a body-size limit at the proxy.
- Spam limits are per account. Leaked-password protection needs a paid Supabase plan.
- Bin and truck data are mocks until the other modules exist; real device GPS and real email sign-up
  were not tested.
