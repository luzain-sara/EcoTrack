# SmartWaste Backend (FastAPI)

## Run locally (Windows PowerShell)

```powershell
cd EcoTrack
.\venv\Scripts\Activate.ps1          # the venv lives in the repo root (not committed)
cd backend
pip install -r requirements.txt
copy .env.example .env               # then fill in real values
uvicorn app.main:app --reload --port 8000
```

Open http://localhost:8000/docs for the interactive API docs.

## Deploy (Render)

- Root directory: `backend`
- Build command: `pip install -r requirements.txt`
- Start command: `uvicorn app.main:app --host 0.0.0.0 --port $PORT`
- Add the variables from `.env.example` in the Render dashboard.
