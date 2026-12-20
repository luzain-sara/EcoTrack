from fastapi import APIRouter

router = APIRouter(tags=["fleet"])


@router.get("/fleet/health")
def fleet_health():
    """Readiness of the fleet module. Unauthenticated, touches no database, reveals no configuration."""
    return {"module": "fleet", "status": "ok", "stage": "operations"}
