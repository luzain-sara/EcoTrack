"""One error type for this module. Its JSON is {"detail": <plain string>, "code": <machine code>, ...extra}, the same shape
Member 3's integration routes use, so a client reading `detail` as a string keeps working."""
from fastapi import Request
from fastapi.responses import JSONResponse


class BinError(Exception):
    def __init__(self, status: int, code: str, detail: str, extra: dict | None = None, headers: dict | None = None):
        super().__init__(detail)
        self.status, self.code, self.detail, self.extra, self.headers = status, code, detail, extra or {}, headers or {}


def bin_error_handler(request: Request, error: BinError) -> JSONResponse:
    return JSONResponse(status_code=error.status, headers=error.headers,
                        content={"detail": error.detail, "code": error.code, **error.extra})
