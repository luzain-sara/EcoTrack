"""Adapter for Member 2's truck dispatch service.

Member 3 does NOT choose trucks. We send the verified complaint to Member 2 and
show what comes back. Until Member 2's API exists (DISPATCH_API_URL empty), the
MOCK client below returns a fixed sample truck, clearly flagged is_mock=True.

Proposed contract (see docs/API.md):
  POST {url}/api/dispatch/requests                -> {request_id, status, recommended_truck}
  POST {url}/api/dispatch/requests/{id}/approve   -> {request_id, status}
"""
from urllib.parse import quote

import httpx
from fastapi import HTTPException

from app.config import get_settings


class MockDispatchClient:
    is_mock = True

    def request_recommendation(self, payload: dict) -> dict:
        return {
            "request_id": f"MOCK-{payload['reference']}",
            "status": "PENDING_APPROVAL",
            "recommended_truck": {
                "truck_id": "MOCK-TRK-01",
                "registration": "KA-01-MOCK-0001",
                "driver_name": "Sample Driver",
                "distance_km": 2.0,
                "available_capacity_kg": 800,
                "eta_minutes": 15,
            },
        }

    def approve(self, request_id: str) -> dict:
        return {"request_id": request_id, "status": "APPROVED"}


class HttpDispatchClient:
    is_mock = False

    def __init__(self, base_url: str, api_key: str):
        self.base_url = base_url.rstrip("/")
        self.headers = {"X-Integration-Key": api_key} if api_key else {}

    def _post(self, path: str, json: dict | None = None) -> dict:
        try:
            response = httpx.post(f"{self.base_url}{path}", json=json, headers=self.headers, timeout=15)
            response.raise_for_status()
            return response.json()
        except (httpx.HTTPError, ValueError):
            raise HTTPException(502, "The truck dispatch service did not respond correctly")

    def request_recommendation(self, payload: dict) -> dict:
        result = self._post("/api/dispatch/requests", payload)
        if not result.get("request_id"):
            raise HTTPException(502, "The truck dispatch service returned no request_id")
        return result

    def approve(self, request_id: str) -> dict:
        return self._post(f"/api/dispatch/requests/{quote(request_id, safe='')}/approve")


def get_dispatch_client():
    settings = get_settings()
    if settings.dispatch_api_url:
        return HttpDispatchClient(settings.dispatch_api_url, settings.dispatch_api_key)
    return MockDispatchClient()
