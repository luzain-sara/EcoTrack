# Browser checks (reproducible, test-only)

> This README, `run.mjs` and `lib/` are **byte-identical on the Member 1 and Member 3 branches** so they merge without conflict. `member1/` exists on
> the Member 1 branch (19 checks), `member3/` on the Member 3 branch (37 checks): **19 + 37 = 56 checks** in total. On one branch you can run that branch's
> suite; to reproduce all 56, run each suite on its own branch (see "Reproducing all 56").

## What this is, and what it is not

A real browser (headless Chrome) drives the **real React frontend** against the **real FastAPI backend**, so layout, routing, forms, polling and error
states are exercised end to end. Two things are **deliberately stubbed**, and every file that does so says so at the top:

| Stubbed | By what | Why |
|---|---|---|
| **Sign-in** (Supabase Auth) | `member*/supabase_stub.js` replaces `src/lib/supabase` at build time. The "access token" is just a user name (`admin`, `asha`, ...). | so no real account, token or Supabase project is involved |
| **Database** (and, for Member 3, file storage) | `backend/tests/bins_fakes.py` / `backend/tests/fake_supabase.py`: an in-memory fake. Authentication in the backend is the same token table. | so no real data is read or written |
| The fleet and bin services | not configured | their screens show their honest "unavailable" state |

So these checks prove the **user interface and the API contract**. They do **not** prove Supabase Auth, row-level security, PostgREST, real storage or
the hosted deployment: those are in the hosted verification steps (`docs/HOSTED_VERIFICATION_CHECKLIST.md` on the Member 1 branch, `docs/INTEGRATION_GUIDE.md` on the Member 3 branch), which have not been run. All data is fictional.

## Run it

```
cd frontend
npm install                         # once
node tests/browser/run.mjs member1  # or member3     (also: npm run test:browser -- member1)
```

Needs: Node 22+ (global `WebSocket`), Python with the backend's requirements (`pip install -r backend/requirements.txt`), and Chrome, Chromium or Edge.
Optional environment: `CHROME_PATH` (browser executable), `PYTHON` (interpreter; default: `venv`/`.venv` in the repo, else `python`), `HARNESS_VERBOSE=1`
(show the server logs). Ports are chosen free at random, so it never collides with your own dev servers. A run takes about 2.5 minutes for Member 1
(it waits through real polling intervals and a "service died" scenario) and one to two minutes for Member 3. It exits 0 only if every check passes **and**
the number of checks equals the expected one (19 / 37), so a check that silently stops running fails the run.

## What `run.mjs` starts (and stops again, by process tree)

1. `member*/server.py`: the backend on `127.0.0.1:<free port>`.
2. Vite on `127.0.0.1:<free port>` with `lib/vite.harness.config.mjs` (not your normal `vite.config.js`).
3. Headless Chrome with a throw-away profile; then `member*/e2e.mjs` drives it and prints one `PASS`/`FAIL` line per check.

## Safety: why it cannot touch production or a shared Supabase project

* **No credentials are in these files**, and none are needed. Users are names; the "token" is the name.
* The runner removes `SUPABASE_*`, service-role, dispatch, bin and integration variables from the environment of everything it starts.
* The backend harness runs in an empty working directory **and** points the settings at a non-existent `.env` (the app normally reads `backend/.env`, which on
  a developer machine holds real keys; the first version of this harness did read it, which is why this is explicit now). It then refuses to start if a
  Supabase URL or key is nevertheless configured, overrides `get_db` with the in-memory fake, and replaces the functions that would create a real Supabase
  client with ones that raise.
* The frontend build replaces `src/lib/supabase` by the stub, does not read any `.env` file (`envDir` is an empty folder), forces `VITE_SUPABASE_*` empty,
  and the Vite config aborts unless the API URL is `http://127.0.0.1:<port>`.
* Chrome is started with `--host-resolver-rules="MAP * ~NOTFOUND , EXCLUDE 127.0.0.1"`: **every host except 127.0.0.1 is unresolvable for the page**
  (so no Supabase, Vercel, map tiles or fonts; the checks do not depend on them). `e2e.mjs` refuses to run against a non-loopback address.
* Every server binds `127.0.0.1` only. The runner stops only the processes it started and deletes its temporary folders.

These guards were each tried and refuse: a non-loopback base URL (exit 2), a non-loopback API URL in the Vite config (error), a real `backend/.env`
(ignored), `SUPABASE_URL`/key in the environment (removed; the app then sees empty values), and a call to the real client factory (raises).

## The 56 checks

**Member 1 (19), `member1/e2e.mjs`**: open alerts are listed (3) and the offline one is labelled; resolving the offline alert is saved by the server and is
**not reopened** by later polls while the bin stays silent (episode rule); the count drops to 2; the silent bin still shows OFFLINE; a manually resolved
critical alert is not raised again while the bin stays full; resolutions survive a reload; the Smart Bins table (5 rows, LIVE label), search ("uls" -> 2,
"zzz" -> "No matching bins found"), offline / never-reported indicators; the city map renders Leaflet markers and offers the Offline and No data filters;
all nine sidebar buttons navigate (heading and `aria-current` follow); analytics reads the live service; the complaints and trucks sections show honest
states (never invented rows); when the service dies the page keeps the last bins and warns they may be out of date; no uncaught exceptions in the run.

**Member 3 (37), `member3/e2e.mjs`**: citizen home; a too-short description is refused in the form; a text file renamed `.png` is refused by the server with a
message; a real PNG complaint is accepted with a tracking id; the tracking page shows status and history; another citizen sees "not found"; the admin
lists, opens, starts review and verifies it; the citizen sees the new status and has the three notifications; Reject stays disabled without a reason;
incident report accepted; another citizen cannot open it; an ordinary admin cannot open the incident list; the officer can, moves it to under review, and the
reporter sees the status but not the officer's private note; a session the server rejects (401) returns the user to `/login` with "Your session has ended",
ended locally once, and the notice shows only once; and 13 page loads at 390 px (citizen, admin, officer) with no horizontal overflow and no console errors.

## Reproducing all 56

```
git checkout feature/member1-backend && (cd frontend && npm install && node tests/browser/run.mjs member1)   # 19
git checkout rach-m3                  && (cd frontend && npm install && node tests/browser/run.mjs member3)   # 37
```

The Member 3 checks depend on the Member 3 branch's front end (the "session ended" handling), and the Member 1 checks on the Member 1 dashboard, so each
suite runs on its own branch; after the two branches are merged both suites run on the merged branch.

## Troubleshooting

* `No Chrome/Chromium/Edge found`: set `CHROME_PATH`. * `timed out waiting for ...`: run with `HARNESS_VERBOSE=1`. * The Member 3 suite needs the
  backend's `tests/fake_supabase.py`; the Member 1 suite needs `tests/bins_fakes.py` (both are in the repository's `backend/tests/`).
