import logging

import httpx
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from postgrest.exceptions import APIError
from storage3.exceptions import StorageApiError

from app.config import get_settings
from app.fleet import register as register_fleet
from app.smartbins import register as register_smartbins
from app.routers import admin_complaints, complaints, incidents, integrations, notifications, users

logger = logging.getLogger(__name__)
settings = get_settings()

app = FastAPI(
    title="SmartWaste API",
    description="City-wide intelligent waste management system",
    version="1.0.0",
)

# Allow the React frontend (Vite dev server / Vercel) to call this API from the browser.
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_methods=["*"],
    allow_headers=["*"],
)


# Database/storage failures become a clean 502 (with CORS headers) instead of a crash.
# The real error goes to the server log, not to the browser.
@app.exception_handler(APIError)
@app.exception_handler(StorageApiError)
@app.exception_handler(httpx.HTTPError)
def upstream_error(request: Request, error: Exception):
    logger.error("Upstream error on %s %s: %s", request.method, request.url.path, error)
    return JSONResponse(status_code=502, content={"detail": "The database service returned an error"})


# Each member adds their routers here
for module in (users, complaints, admin_complaints, incidents, notifications, integrations):
    app.include_router(module.router, prefix="/api")

# Member 2 (fleet / dispatch): one additive hook, see app/fleet/__init__.py
register_fleet(app)

# Member 1 (smart bins, telemetry, alerts): one additive hook, see app/smartbins/__init__.py.
# GET /api/bins/{bin_id} is NOT mounted here: it runs in the separate bin service (app/smartbins/service_app.py).
register_smartbins(app)


@app.get("/")
def home():
    return {"message": "SmartWaste Backend Running"}


@app.get("/health")
def health():
    return {"status": "healthy"}
