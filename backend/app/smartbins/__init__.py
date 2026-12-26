"""Member 1 module: smart bin registry, sensor telemetry ingestion, online/offline detection, persistent collection alerts,
historical readings and analytics. Built (with the owner's permission) after Member 1's frontend; see docs/SMART_BIN_BACKEND.md.

The only integration point with the shared app is `register(app)`, called once from app/main.py. It mounts the device and
admin routes. It does NOT mount GET /api/bins/{bin_id}: that path belongs to Member 3's admin route in the main app, and the
real lookup runs in the separate service (service_app.py).
"""
from contextlib import asynccontextmanager

from fastapi import FastAPI


def register(app: FastAPI) -> None:
    from app.smartbins.collection_routes import router as collection_router
    from app.smartbins.errors import BinError, bin_error_handler
    from app.smartbins.routers import admin_router, device_router

    app.add_exception_handler(BinError, bin_error_handler)
    # collection_router first: its literal /smart-bins/collections path must not be matched as /smart-bins/{bin_id}
    for router in (device_router, collection_router, admin_router):
        app.include_router(router, prefix="/api")
    _install_schedulers(app)


def _install_schedulers(app: FastAPI) -> None:
    """Start the SMART_BIN send-and-poll pass with the app and stop it with the app (the same pattern as Member 2's callback retries: the
    app's lifespan is wrapped, main.py is not edited). The pass does nothing, not even a database read, while BIN_FLEET_URL is empty.
    The offline watcher (offline_watch.py) is started the same way; BIN_OFFLINE_SWEEP_SECONDS=0 turns it off."""
    from app.smartbins import dispatcher, offline_watch

    inner = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        application.state.smartbin_dispatch_task = dispatcher.start_scheduler()
        application.state.smartbin_offline_task = offline_watch.start_watcher()
        try:
            async with inner(application) as state:
                yield state
        finally:
            await dispatcher.stop_scheduler(application.state.smartbin_dispatch_task)
            await offline_watch.stop_watcher(application.state.smartbin_offline_task)

    app.router.lifespan_context = lifespan
