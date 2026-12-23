"""The SMART_BIN client for Member 2's fleet service.

It reuses Member 3's HttpDispatchClient (app/services/dispatch.py) unchanged: the same X-Integration-Key header, the same transport-failure
classification (refused connection = not sent, timeout or 5xx = outcome UNCERTAIN), the same error interpretation. Only the calls
SMART_BIN needs are added here. Nothing in this module is a second dispatch engine: it creates, reads, lists and cancels a request,
and nothing else. It never calls /approve (approval is a person's decision in Member 2's dashboard) and never reserves capacity.

The key (FLEET_MEMBER1_KEY) is held by the client object and sent as a header. It is never logged, returned or stored.
"""
from urllib.parse import urlencode

import httpx

from app.services import dispatch
from app.services.dispatch import HttpDispatchClient, interpret_error
from app.smartbins.settings import get_bin_settings


class FleetClient(HttpDispatchClient):
    def list_requests(self, source_id: str) -> list[dict]:
        """GET /api/dispatch/requests?source=SMART_BIN&source_id=... : this key sees SMART_BIN requests only. Newest first."""
        if not self.headers:
            raise dispatch.DispatchError(dispatch.AUTH, "DISPATCH_AUTH_ERROR", dispatch._FAILURE_MESSAGES[dispatch.AUTH][1])
        query = urlencode({"source": "SMART_BIN", "source_id": source_id, "limit": 100})
        url = f"{self.base_url}/api/dispatch/requests?{query}"
        try:
            response = self._request("GET", url, None)
        except (httpx.ConnectError, httpx.ConnectTimeout):
            raise dispatch._failure(dispatch.NETWORK, write=False) from None
        except (httpx.ReadTimeout, httpx.WriteTimeout, httpx.PoolTimeout):
            raise dispatch._failure(dispatch.TIMEOUT, write=False) from None
        except httpx.HTTPError:
            raise dispatch._failure(dispatch.NETWORK, write=False, sent=True) from None
        try:
            body = response.json()
        except ValueError:
            body = None
        if 200 <= response.status_code < 300:
            items = body if isinstance(body, list) else (body.get("items") if isinstance(body, dict) else None)
            if not isinstance(items, list):
                raise dispatch._failure(dispatch.UPSTREAM, write=False, upstream_status=response.status_code)
            return [item for item in items if isinstance(item, dict)]
        raise interpret_error(response.status_code, body, write=False)


def get_fleet_client() -> FleetClient | None:
    """None while the integration is switched off (BIN_FLEET_URL empty). Tests replace this function with a fake."""
    cfg = get_bin_settings()
    if not cfg.bin_fleet_url.strip():
        return None
    return FleetClient(cfg.bin_fleet_url.strip(), cfg.fleet_member1_key.strip(), timeout=cfg.bin_dispatch_timeout_seconds)
