# Municipal dashboard integration (`/municipal`)

Member 1's dashboard (Vaishnavi, `feature/municipal-dashboard` @ `7d78353`) mounted in the shared app by Member 3
while she was unavailable. Her branch is untouched. This is a **local integration branch, not pushed, not merged**.

> On branch `feature/member1-backend` the bin sections are connected to the real bin backend (table below, and
> [SMART_BIN_BACKEND.md](SMART_BIN_BACKEND.md)); "Not done" and "Remaining for Vaishnavi" describe the state of the integration branch without it.

## What was done
- Route `/municipal`, **admin only** (`ProtectedRoute roles={['admin']}`), inside the shared `Layout` (header, bell, profile,
  log out and role navigation are unchanged; admins get one extra link, "Municipal"). `Layout` gives this one route the full
  page width. Citizens and drivers see "You do not have permission" and no data request is made.
- **Lazy-loaded**: `React.lazy` in `App.jsx`, so charts and icons are only fetched when an admin opens the page. The Leaflet map
  is a second lazy chunk (`MunicipalBinMap.jsx`), loaded only when City Map is opened, so nothing else imports Leaflet.
- **CSS scoped**: her `App.css` and her inline `<style>` string are wrapped, unchanged, in `.municipal-scope` (CSS nesting) in
  `pages/municipal/municipal.css`; a build check confirmed all 240 selectors, including her bare `table`/`th`/`td` rules, are
  prefixed. Integration-only overrides are in a marked third block of that file.
- The open section is in the address (`/municipal?section=trucks`), so refresh, back and links work.
- Her dependencies `lucide-react` and `recharts` were added; her `package.json`/lockfile were not copied.

## Data sources
| Section | Source |
|---|---|
| Citizen Complaints | **Real**: `GET /api/admin/complaints?limit=100` (admin JWT via the shared axios instance). Her local Start/Resolve buttons were replaced by a link to the real review page, because the real workflow (verify, dispatch, resolve) lives there. Failure shows an error with a retry, never invented complaints |
| Truck Overview | **Real**: `GET /api/fleet/trucks` (Member 2, polled every 15 s). The demo "Contact" and "Route" columns became Active jobs and GPS, because the fleet API deliberately exposes no driver phone and has no routes. Falls back to labelled demo trucks if the service is unreachable |
| Collection History | **Real**: `GET /api/fleet/assignments?limit=100`, completed jobs only (actual kg, truck, bin or complaint reference). Falls back to labelled demo records |
| Overview | "Active trucks" is real (trucks in ACTIVE status); everything else demo |
| Analytics | Charts demo; the "Complaint resolution" and "Fleet availability" rows are real (tagged LIVE) |
| Settings | Name and email start from the login; preferences are session-only |
| Smart Bins, City Map, Collection Alerts, Overview bin figures, Analytics fill history | **Real on `feature/member1-backend`**: `GET /api/smart-bins`, `/alerts?status=OPEN` and `RESOLVED` (polled every 15 s), `POST /api/smart-bins/alerts/{id}/resolve` (saved), `GET /api/smart-bins/analytics?days=` (see [SMART_BIN_BACKEND.md](SMART_BIN_BACKEND.md)). If the bin service is unreachable the page shows the labelled demonstration bins with the error, and never mixes real and demo bins. **On this integration branch (`integration/municipal-dashboard`) they are still demo.** |

Every section shows a LIVE / DEMO DATA / UNAVAILABLE label. The dashboard only reads; it never calls a fleet write endpoint.

## Not done, on purpose
Sensor ingestion / `GET /api/bins/{bin_id}` (Vaishnavi's, and it must be a separate service: our admin route has the same path),
migrations 005/006, anything on the shared Supabase project, merging to `main`, deploying.

## Remaining for Vaishnavi
Bin registry and sensor-ingestion API; then replace the demo bins in Smart Bins, City Map, Collection Alerts, the Overview
bin cards and the trend charts (each has a `// DEMONSTRATION DATA` marker in `MunicipalDashboard.jsx`); alert
resolution that persists; a bin capacity per bin (the physical bin's load cell is 5 kg or 10 kg, not the sample 60 kg);
a settings service if preferences should persist. Optionally: truck markers on the City Map from `/api/fleet/trucks`.

## Tests
`frontend/tests/municipal/render.test.mjs` (34: roles, shared shell, all nine sections, live/demo/error/empty/loading states),
`frontend/tests/municipal/api.test.mjs` (URLs, token, read-only, error handling, row mapping). Run with `npm test`.
