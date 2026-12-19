"""Member 2 module: fleet, GPS tracking, capacity-aware dispatch, driver portal.

Phase 1 = foundation only (settings, errors, contract models, auth dependencies,
Member 3 adapters, health route). Business routes are NOT registered yet:
they are added phase by phase, and an unregistered route is a 404 rather than
a fake success. See docs/member2/IMPLEMENTATION_PLAN.md.

The only integration point with the shared app is `register(app)`, called
once from app/main.py.
"""
from fastapi import FastAPI

from app.fleet.errors import FleetError, fleet_error_handler
from app.fleet.routers import health


def register(app: FastAPI) -> None:
    # Only FleetError is handled here. A global RequestValidationError handler
    # would change the 422 shape Member 3's clients already depend on.
    app.add_exception_handler(FleetError, fleet_error_handler)
    app.include_router(health.router, prefix="/api")
