"""Consistent error body for this module: {"detail": "...", "code": "SOME_CODE", "extra": {...}}.

`detail` is kept so Member 3's existing error handling keeps working.
"""
from typing import Any

from fastapi import Request
from fastapi.responses import JSONResponse


class FleetError(Exception):
    def __init__(self, status_code: int, code: str, detail: str, extra: dict[str, Any] | None = None):
        super().__init__(detail)
        self.status_code = status_code
        self.code = code
        self.detail = detail
        self.extra = extra


def fleet_error_handler(request: Request, error: FleetError) -> JSONResponse:
    body: dict[str, Any] = {"detail": error.detail, "code": error.code}
    if error.extra:
        body["extra"] = error.extra
    headers = {"WWW-Authenticate": "Bearer"} if error.status_code == 401 else None
    return JSONResponse(status_code=error.status_code, content=body, headers=headers)
