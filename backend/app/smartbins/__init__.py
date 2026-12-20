"""Member 1 module: smart bin registry, sensor telemetry ingestion, online/offline detection, persistent collection alerts,
historical readings and analytics. Built (with the owner's permission) after Member 1's frontend; see docs/SMART_BIN_BACKEND.md.

The only integration point with the shared app is `register(app)`, called once from app/main.py. It mounts the device and
admin routes. It does NOT mount GET /api/bins/{bin_id}: that path belongs to Member 3's admin route in the main app, and the
real lookup runs in the separate service (service_app.py).
"""
from fastapi import FastAPI


def register(app: FastAPI) -> None:
    from app.smartbins.errors import BinError, bin_error_handler
    from app.smartbins.routers import admin_router, device_router

    app.add_exception_handler(BinError, bin_error_handler)
    for router in (device_router, admin_router):
        app.include_router(router, prefix="/api")
