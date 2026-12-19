\# EcoTrack



\### Intelligent Urban Waste Management and Monitoring System



\## Overview



EcoTrack is an IoT-enabled smart waste management system designed to improve city-wide garbage monitoring, collection efficiency, and municipal resource allocation.



The project focuses on Bengaluru's municipal waste management requirements by connecting smart bins, garbage collection vehicles, municipal authorities, and citizens through a unified platform.



\## Planned Features



\- Real-time smart-bin monitoring.

\- Automatic garbage collection alerts.

\- Municipal administration dashboard.

\- GPS-based garbage truck tracking.

\- Capacity-aware intelligent truck allocation.

\- Dynamic truck reassignment and route planning.

\- Driver portal for collection assignments.

\- Citizen complaint reporting and tracking.

\- Serious-incident reporting and simulated police referral.



\## Proposed Technology Stack



| Component | Technology |

|---|---|

| Frontend | React.js, Vite, Tailwind CSS |

| Backend | Python, FastAPI |

| Database | Supabase PostgreSQL |

| Authentication | Supabase Auth |

| Maps | Leaflet.js, OpenStreetMap |

| Routing | OSRM |

| Hardware | ESP32, Load Cell, HX711 |

| Version Control | Git, GitHub |



\## Team Responsibilities



| Member | Module | Branch |

|---|---|---|

| Member 1 | Municipal Dashboard \& Smart Bin Monitoring | feature/municipal-dashboard |

| Member 2 | Intelligent Truck Allocation, GPS \& Driver Portal | feature/truck-dispatch |

| Member 3 | Citizen Portal \& Incident Management | rach-m3 |



Hardware development will be handled separately.



\## Branch Strategy



\- `main` — Default and stable branch.

\- `feature/municipal-dashboard` — Member 1 development.

\- `feature/truck-dispatch` — Member 2 development.

\- `rach-m3` — Member 3 development.



Individual modules will be developed in separate branches and integrated into main through pull requests.



\## Project Status



Under Development

### Member 3 module (branch `rach-m3`) — citizen portal, complaints, incidents

Tested against the shared Supabase project on 2026-12-19; details and limits in
[docs/MEMBER3_PLAN.md](docs/MEMBER3_PLAN.md). Member 1 / Member 2 integrations are **mock adapters**
labelled `MOCK DATA` until their APIs exist ([docs/API.md](docs/API.md)).

Run locally (Windows PowerShell, from the repository root; keys go in the git-ignored
`backend/.env` and `frontend/.env`, see [docs/SUPABASE_SETUP.md](docs/SUPABASE_SETUP.md)):

```powershell
.\venv\Scripts\Activate.ps1
cd backend; uvicorn app.main:app --port 8000        # http://localhost:8000/health
cd frontend; npm install; npm run dev               # http://localhost:5173  (second terminal)
```

Tests: `cd backend; pytest` · `cd frontend; npm test; npm run lint; npm run build` ·
`cd supabase/tests; npm test` · against the real project: `cd backend; python -m scripts.e2e_real_supabase`.



\## Disclaimer



EcoTrack is an academic mini-project prototype and is not officially affiliated with BBMP or any law enforcement agency.

---

## Running the Citizen Portal (Member 3)

One-time setup: follow [docs/SUPABASE_SETUP.md](docs/SUPABASE_SETUP.md). Then, in two terminals:

```powershell
# terminal 1 - API
.\venv\Scripts\Activate.ps1
cd backend
uvicorn app.main:app --reload --port 8000

# terminal 2 - web app (http://localhost:5173)
cd frontend
npm install
npm run dev
```

Tests: `pytest` in `backend`, and `npm test` in `frontend` and in `supabase/tests`.

More: [API and integration contracts](docs/API.md) · [Module plan and status](docs/MEMBER3_PLAN.md) ·
[Demo script](docs/DEMO_SCRIPT.md) · [Viva Q&A](docs/VIVA_QA.md) ·
[Guide for Members 1 and 2](docs/INTEGRATION_GUIDE.md)

Police referrals in this project are **simulated**. It does not file an FIR or contact the police.
