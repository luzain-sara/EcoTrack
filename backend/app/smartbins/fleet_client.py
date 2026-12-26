"""The SMART_BIN client for Member 2's fleet service.

It reuses Member 3's HttpDispatchClient (app/services/dispatch.py) unchanged: the same X-Integration-Key header, the same transport-failure
classification (refused connection = not sent, timeout or 5xx = outcome UNCERTAIN), the same error interpretation. Only the calls
SMART_BIN needs are added here. Nothing in this module is a second dispatch engine: it creates, reads, lists and cancels a request,
and nothing else. It never calls /approve (approval is a person's decision in Member 2's dashboard) and never reserves capacity.

The key (FLEET_MEMBER1_KEY) is held by the client object and sent as a header. It is never logged, returned or stored.

LISTING (finalized contract, migration 010): GET /api/dispatch/requests answers a JSON ARRAY, `limit` 1-100, ordered newest first (created_at
desc, then id), with no total. Offsets are not a snapshot: a request created or finished between two pages can move an item from one page to
the next, so a caller must treat the pages as "everything seen so far", never as a consistent picture. list_requests therefore pages until
the fleet answers an EMPTY page, de-duplicates by request id, and fails (retryable) rather than return a partial history.
"""
from urllib.parse import urlencode

import httpx

from app.services import dispatch
from app.services.dispatch import HttpDispatchClient, interpret_error
from app.smartbins.settings import get_bin_settings

PAGE_SIZE = 100          # the fleet's maximum
MAX_PAGES = 30           # 3000 requests of ONE bin is not a real history; stop rather than loop (the lookup then fails safe, retryable)


class FleetClient(HttpDispatchClient):
    def _list_page(self, source_id: str, offset: int) -> list:
        if not self.headers:
            raise dispatch.DispatchError(dispatch.AUTH, "DISPATCH_AUTH_ERROR", dispatch._FAILURE_MESSAGES[dispatch.AUTH][1])
        query = urlencode({"source": "SMART_BIN", "source_id": source_id, "limit": PAGE_SIZE, "offset": offset})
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
            if not isinstance(body, list):                    # the finalized contract is an array; anything else is not this contract
                raise dispatch._failure(dispatch.UPSTREAM, write=False, upstream_status=response.status_code)
            return body
        raise interpret_error(response.status_code, body, write=False)

    def list_requests(self, source_id: str) -> list[dict]:
        """EVERY SMART_BIN request of this bin the fleet holds, newest first, read page by page until an empty page.

        An item that is not an object is dropped here (it cannot be read at all); an object is returned as it is and judged by the caller. A
        request id seen on two pages (the list moved between the calls) is returned once. More than MAX_PAGES pages raise a retryable error: a
        partial history must never be mistaken for the whole one."""
        found: list[dict] = []
        seen: set = set()
        offset = 0
        for _ in range(MAX_PAGES):
            page = self._list_page(source_id, offset)
            if not page:
                return found
            offset += len(page)
            for item in page:
                if not isinstance(item, dict):
                    continue
                rid = item.get("request_id")
                if isinstance(rid, str):
                    if rid in seen:
                        continue
                    seen.add(rid)
                found.append(item)
        raise dispatch.DispatchError(dispatch.UPSTREAM, "DISPATCH_LOOKUP_UNDECIDABLE", "the fleet's history of this bin is longer than can be read",
                                     retryable=True)


def get_fleet_client() -> FleetClient | None:
    """None while the integration is switched off (BIN_FLEET_URL empty). Tests replace this function with a fake."""
    cfg = get_bin_settings()
    if not cfg.bin_fleet_url.strip():
        return None
    return FleetClient(cfg.bin_fleet_url.strip(), cfg.fleet_member1_key.strip(), timeout=cfg.bin_dispatch_timeout_seconds)
