# Member 3 — Demonstration script

Length: about 10 minutes. Everything here was run against the real Supabase project during the
2026-12-19 review. Use **fictional data only**.

## Before you start (5 minutes, not on stage)
1. Backend: `cd backend`, then `..\venv\Scripts\activate`, then `uvicorn app.main:app --port 8000`.
2. Frontend: `cd frontend`, then `npm run dev` (http://localhost:5173).
3. Three browser windows (or one normal and two private windows) so you can stay logged in as
   three people at once:
   | Window | Account | Role |
   |---|---|---|
   | A | `m3test.citizen1@example.com` | citizen |
   | B | `m3test.admin@example.com` | BBMP official |
   | C | `m3test.officer@example.com` | incident officer |
   The shared test password is in your private notes (never put it in the repo or on a slide).
4. Warm up: click through each window once. Every request makes two round trips to Supabase, so the
   first load of a page can take 1–3 seconds. Do not narrate over a spinner; say "it is fetching
   from the real database".
5. Start with a clean database (0 complaints, 0 incidents) so the tracking IDs read
   `BLR-CMP-1001` and `BLR-INC-101`.
6. Have a JPEG or PNG photo of any rubbish pile ready (use a stock or your own photo, no faces).

## Part 1 — Citizen files a complaint (window A, 3 min)
| Step | What you do | What to say |
|---|---|---|
| 1 | Show the login page, sign in as citizen1 | "Login is Supabase Auth. Our code never sees or stores a password." |
| 2 | Dashboard: the tiles show zeros and "You have not reported anything yet." | "This is the empty state. The tiles come from `/complaints/my/stats`." |
| 3 | **+ Report a new issue** → category *Road dumping* | |
| 4 | Click **Use my current location** | "It uses the browser GPS. If the permission is denied or times out, the form tells the citizen to tap the map instead." Then tap the map to place the pin. |
| 5 | Type address and a description (10+ characters), attach the photo | "Photos are checked by their real file signature, not their extension, and limited to 5 MB." |
| 6 | Submit | A tracking ID such as `BLR-CMP-1001` appears. |
| 7 | Open the complaint | Timeline shows *Submitted*. The photo loads from a **signed URL**. "The bucket is private. The link expires in one hour." |

Optional 20-second validation moment: submit with a short description to show
"Description must be between 10 and 2000 characters", or attach a `.txt` file to show
"Please choose a JPEG, PNG or WEBP photo."

## Part 2 — Official reviews and dispatches (window B, 3 min)
| Step | What you do | What to say |
|---|---|---|
| 1 | Log in as admin. **Complaints** list | "Only officials get this page. A citizen who types the URL sees 'You do not have permission to open this page.'" |
| 2 | Open `BLR-CMP-1001`. Click **Verify**, set priority *High*, add an internal note | "The internal note is staff only; the citizen never receives it." |
| 3 | **Request truck recommendation** | The card carries a **MOCK DATA** badge. "Member 2's dispatch API is not connected yet. We only *ask* for a truck. Member 3 never chooses one." |
| 4 | **Approve dispatch** → status *Assigned* | "A complaint can reach Assigned only through this approval. The status endpoint refuses to set it directly." |
| 5 | **Mark collection in progress**, then **Mark resolved** with a resolution note | "In the final system Member 2's driver app will call our callback for these two steps. Here the official does it by hand." |

## Part 3 — Live notifications (windows A and B side by side, 1 min)
1. In window A keep the dashboard open. Do a status change in window B.
2. The bell badge in window A updates by itself within about a second, with no refresh.
3. Say: "This is a Supabase Realtime subscription on the `notifications` table. It is the only
   thing the browser reads directly, and Row Level Security lets each user see only their own rows."
4. Open Notifications in A, click **Mark all read**; the badge clears.

## Part 4 — Serious incident (windows A and C, 2 min)
1. Window A → **Report a serious incident** → *Biomedical waste*. Point at the red box: "In immediate danger
   call 112 / police 100" and the prototype disclaimer.
2. Submit. The incident ID is `BLR-INC-101`. Say: "Incidents are a separate table and separate
   screens. They are never shown to trucks or to ordinary officials."
3. Window C (officer) → **Incidents**. The page shows a notice: "Every time you open this information it is recorded in the audit log."
4. Open it, write a private note, **Start review**. Then fill the referral form and
   **Create simulated referral**. Point at the yellow banner: "Nothing is sent to the police. No FIR
   is filed. This only creates a record, `SIM-REF-2026-0001`."
5. Enter a note, tick **Show this note to the reporter**, **Mark closed**.
6. Back in window A: the reporter sees the status and the public note, but not the private note,
   the police station or the referral summary.
7. Optional: **Export summary** downloads `BLR-INC-101-summary.txt`.

## Part 5 — Access control (1 min)
Pick two of these:
- In window A (citizen) open `/admin/complaints`: blocked.
- In window B (ordinary admin) open `/admin/incidents`: blocked, because only incident officers may.
- Run the automated suite: `python backend/scripts/e2e_real_supabase.py` prints 162 PASS lines
  (it needs `E2E_PASSWORD`, and a clean database because of the spam limits).
- Show that the browser holds only the public key: in DevTools → Network, every data call goes to
  `localhost:8000/api/...`, none to `/rest/v1/complaints`.
- Run the generated permission check: `cd backend && python -m pytest tests/test_authorization_matrix.py -q`
  (88 cases: every route, with no token, a forged token, a citizen, a driver, an ordinary admin and an officer).
- Do **not** stage "session expired" live. The browser behaviour (a rejected login sends you to the login
  page with "Your session has ended") was checked with a stand-in session, not with the real Supabase project.
  If asked, say that and show `frontend/tests/session.test.mjs`.

## If something goes wrong on stage
| Symptom | Quick answer |
|---|---|
| Page shows "Cannot reach the server" | Backend is not running. Start it, click **Try again**. |
| GPS button says "Could not read your location" | Say it is the safe fallback and tap the map. It is not a bug. |
| Login says "Invalid login credentials" | Wrong account or password. The accounts are pre-created and confirmed. |
| 429 "too many" when filing | Spam limit: 10 complaints and 5 incidents per user per hour. Use the other citizen account. |
| Pages take 2–4 seconds | Two Supabase round trips per request on the free plan. Expected. |

## What to say if asked "is this connected to the other members?"
"Not yet. Members 1 and 2 have not pushed their modules. Their parts are mock adapters that are
labelled MOCK DATA on screen. The contracts are in `docs/API.md` and `docs/INTEGRATION_GUIDE.md`,
and switching to the real services needs only two environment variables."

**Update 2026-12-23:** both teammates have pushed since (`feature/truck-dispatch`, and Member 1's
backend on `feature/member1-backend`). The three modules were run together **locally only** (in process and
against fakes), with the integration URLs left empty. Nothing was run on the shared project: migrations
005 and 006 (the dispatch ones) are not applied there, so the real dispatch path is unproven end to end.
See `docs/MEMBER3_TRACEABILITY.md`.

**Update 2026-12-24:** Member 2's contract is finalized (migration 010) and partial collection is handled: a complaint with leftover work is not marked Resolved. This is verified locally only; nothing new has been applied to the shared project.

## Reset after the demo
Only do this while no teammate has rows in these tables (the project was empty on 2026-12-19).
Run it in the Supabase SQL editor. It keeps `profiles` and the login accounts.

```sql
delete from public.notifications;     delete from public.audit_logs;
delete from public.police_referrals;  delete from public.incident_history;
delete from public.incidents;         delete from public.complaint_history;
delete from public.complaint_images;  delete from public.complaints;
alter sequence public.complaint_tracking_seq restart with 1001;
alter sequence public.incident_tracking_seq  restart with 101;
alter sequence public.referral_seq           restart with 1;
```

Uploaded photos stay in the private buckets `complaint-images` and `incident-evidence`; empty
them from Dashboard → Storage if you want a fully clean project.
