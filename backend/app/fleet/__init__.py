"""Member 2 module: fleet, GPS tracking, capacity-aware dispatch, driver portal.

Phase 1 = foundation. Phase 2 = fleet / dispatch / driver routes backed by the transactional SQL
functions of migration 003 (rpc.py). Recommendation, callback delivery and simulator come in later
phases; an unregistered route is a 404 rather than a fake success. See docs/member2/IMPLEMENTATION_PLAN.md.

The only integration point with the shared app is `register(app)`, called
once from app/main.py.
"""
from fastapi import FastAPI

from app.fleet.errors import FleetError, fleet_error_handler
from app.fleet.routers import dispatch, driver, fleet, health


def register(app: FastAPI) -> None:
    # Only FleetError is handled here. A global RequestValidationError handler
    # would change the 422 shape Member 3's clients already depend on.
    app.add_exception_handler(FleetError, fleet_error_handler)
    for router in (health.router, fleet.router, dispatch.router, driver.router):
        app.include_router(router, prefix="/api")
