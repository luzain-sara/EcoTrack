"""The SEPARATE bin service: `uvicorn app.smartbins.service_app:app --port 8100`, with BIN_API_URL=http://<host>:8100 on Member 3's side.

It serves GET /api/bins/{bin_id} for Member 3's complaint adapter (header X-Integration-Key = BIN_API_KEY) plus every other
Member 1 route, so the sensors and the dashboard can also be pointed at it. It must NOT be the same process as the main API,
whose admin route GET /api/bins/{bin_id} has the same path (that route reads THIS service; mounted together they would read themselves)."""
import logging

import httpx
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from postgrest.exceptions import APIError

from app.config import get_settings
from app.smartbins import register
from app.smartbins.routers import lookup_router

log = logging.getLogger("smartbins.service")


def create_app() -> FastAPI:
    app = FastAPI(title="SmartWaste bin service", description="Member 1: smart bin registry, telemetry and lookup", version="1.0.0")
    settings = get_settings()
    app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origin_list, allow_methods=["*"], allow_headers=["*"])

    @app.exception_handler(APIError)
    @app.exception_handler(httpx.HTTPError)
    def upstream_error(request: Request, error: Exception):
        log.error("Upstream error on %s %s: %s", request.method, request.url.path, error)
        return JSONResponse(status_code=502, content={"detail": "The database service returned an error"})

    register(app)
    app.include_router(lookup_router, prefix="/api")

    @app.get("/health")
    def health():
        return {"status": "healthy", "service": "bin-service"}

    return app


app = create_app()
