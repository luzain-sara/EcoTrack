"""Member 2 module: fleet, GPS tracking, capacity-aware dispatch, driver portal.

Phase 1 = foundation. Phase 2 = fleet / dispatch / driver routes backed by the transactional SQL
functions of migration 003 (rpc.py). Phase 3 = recommendation and callbacks. Phase 5 adds the driver
portal reads and the DEMO_MODE-only GPS simulator. An unregistered route is a 404, never a fake success.
See docs/member2/IMPLEMENTATION_PLAN.md.

The only integration point with the shared app is `register(app)`, called
once from app/main.py.
"""
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.fleet.errors import FleetError, fleet_error_handler
from app.fleet.routers import dispatch, driver, fleet, health, simulator


def register(app: FastAPI) -> None:
    # Only FleetError is handled here. A global RequestValidationError handler
    # would change the 422 shape Member 3's clients already depend on.
    app.add_exception_handler(FleetError, fleet_error_handler)
    for router in (health.router, fleet.router, dispatch.router, driver.router, simulator.router):
        app.include_router(router, prefix="/api")
    _install_retry_scheduler(app)


def _install_retry_scheduler(app: FastAPI) -> None:
    """Phase 6A: automatic callback retries (>= 60 s apart) started with the app and stopped with it. Wraps the app's
    lifespan instead of editing main.py. It does nothing while COLLECTION_STATUS_URL is empty."""
    from app.fleet.services import callbacks

    inner = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        application.state.callback_retry_task = callbacks.start_retry_scheduler()
        try:
            async with inner(application) as state:
                yield state
        finally:
            await callbacks.stop_retry_scheduler(application.state.callback_retry_task)

    app.router.lifespan_context = lifespan
