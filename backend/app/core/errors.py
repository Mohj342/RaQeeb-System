"""One error shape for every failure (spec item 1.3):

    {"detail": "<human message>", "code": "<stable machine code>",
     "request_id": "<id echoed in the X-Request-ID header>"}

`detail` is kept as the message key because the frontend already reads it
(frontend/src/lib/apiClient.js). Unexpected exceptions never leak their
text or traceback to the client: they are logged server-side with the
request id, and the client gets a generic 500 carrying that same id.
"""
import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.request_context import current_request_id

log = logging.getLogger("raqeeb.errors")

STATUS_CODES = {
    400: "bad_request",
    401: "unauthorized",
    403: "forbidden",
    404: "not_found",
    405: "method_not_allowed",
    409: "conflict",
    413: "payload_too_large",
    422: "validation_error",
    423: "locked",
    429: "too_many_requests",
    500: "internal_error",
    502: "bad_gateway",
    503: "service_unavailable",
}


def error_body(status_code: int, message: str, **extra) -> dict:
    return {
        "detail": message,
        "code": STATUS_CODES.get(status_code, f"http_{status_code}"),
        "request_id": current_request_id(),
        **extra,
    }


async def _http_exception(request: Request, exc: StarletteHTTPException):
    message = exc.detail if isinstance(exc.detail, str) else "Request failed"
    return JSONResponse(error_body(exc.status_code, message), status_code=exc.status_code,
                        headers=getattr(exc, "headers", None))


async def _validation_exception(request: Request, exc: RequestValidationError):
    # field locations and messages only - never echo the submitted values
    # back (they can contain passwords)
    errors = [{"loc": list(e.get("loc", [])), "msg": e.get("msg", "")} for e in exc.errors()]
    return JSONResponse(error_body(422, "Request validation failed", errors=errors), status_code=422)


def install_error_handlers(app: FastAPI) -> None:
    """HTTP and validation errors. Unexpected exceptions are turned into the
    generic 500 by RequestContextMiddleware (app.core.middleware), which sits
    inside Starlette's outermost error layer and still has the request id."""
    app.add_exception_handler(StarletteHTTPException, _http_exception)
    app.add_exception_handler(RequestValidationError, _validation_exception)
