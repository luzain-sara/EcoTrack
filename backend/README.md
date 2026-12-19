# SmartWaste Backend (FastAPI)

## Run locally (Windows PowerShell, from the repository root)

```powershell
python -m venv venv                   # first time only
.\venv\Scripts\Activate.ps1
cd backend
pip install -r requirements-dev.txt
copy .env.example .env                # then fill in real values (docs/SUPABASE_SETUP.md)
uvicorn app.main:app --reload --port 8000
```

- Health check: http://localhost:8000/health
- Interactive API docs: http://localhost:8000/docs
- Tests (no database needed): `pytest`
- Make an admin / officer / driver: `python -m scripts.set_role <email> <role>`

## Deploy (Render)

- Root directory: `backend`
- Build command: `pip install -r requirements.txt`
- Start command: `uvicorn app.main:app --host 0.0.0.0 --port $PORT`
- Environment: everything in `.env.example`, plus `PYTHON_VERSION=3.14.6`.
  Set `CORS_ORIGINS` to your Vercel URL.
