"""Read-only lookup of a smart bin from Member 1's module.

This is NOT bin monitoring. It only fetches details of one bin so an official can
see them next to a complaint. Until Member 1's API exists (BIN_API_URL empty),
a small MOCK directory of sample bins is used, flagged is_mock=True.

Proposed contract: GET {url}/api/bins/{bin_id} ->
  {bin_id, label, area, latitude, longitude, fill_level_percent, weight_kg, last_updated}
"""
from urllib.parse import quote

import httpx

from app.config import get_settings

MOCK_BINS = {
    "BIN-001": {"label": "MG Road Metro (sample)", "area": "Shivaji Nagar", "latitude": 12.9755,
                "longitude": 77.6068, "fill_level_percent": 92, "weight_kg": 41},
    "BIN-002": {"label": "Jayanagar 4th Block (sample)", "area": "Jayanagar", "latitude": 12.9293,
                "longitude": 77.5825, "fill_level_percent": 55, "weight_kg": 23},
    "BIN-003": {"label": "Indiranagar 100 Ft Road (sample)", "area": "Indiranagar", "latitude": 12.9719,
                "longitude": 77.6412, "fill_level_percent": 78, "weight_kg": 34},
}


def get_bin(bin_id: str) -> dict | None:
    settings = get_settings()
    bin_id = bin_id.strip().upper()
    if settings.bin_api_url:
        try:
            headers = {"X-Integration-Key": settings.bin_api_key} if settings.bin_api_key else {}
            response = httpx.get(f"{settings.bin_api_url.rstrip('/')}/api/bins/{quote(bin_id, safe='')}",
                                 headers=headers, timeout=10)
            response.raise_for_status()
            return {**response.json(), "is_mock": False}
        except (httpx.HTTPError, ValueError, TypeError):
            return None  # bin details are optional; the complaint page must still load
    found = MOCK_BINS.get(bin_id)
    return {"bin_id": bin_id, **found, "is_mock": True} if found else None
