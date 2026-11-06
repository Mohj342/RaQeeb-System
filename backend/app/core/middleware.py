"""HTTP middleware for the whole API (spec item 1.3).

Written as a pure ASGI middleware (not BaseHTTPMiddleware) so that it can
count request-body bytes as they stream in and stop an oversized upload
early, and so streaming responses (the MJPEG proxy) pass through untouched.

Per request it:
  1. assigns a request id (reuses a sane incoming X-Request-ID, else new),
  2. records the client IP and the request id in context variables
     (read by write_audit_log and the error handlers),
  3. rejects bodies above the size limit with 413 (tighter limit on the
     edge ingest path),
  4. adds security headers and X-Request-ID to every response,
  5. writes one structured JSON log line.

Query strings are never logged: the WebSocket token and the stream ticket
travel in the query string.
"""
import json
import logging
import re
import time
import uuid

from app.core.config import settings
from app.core.request_context import client_ip_var, request_id_var

access_log = logging.getLogger("raqeeb.access")
error_log = logging.getLogger("raqeeb.errors")

_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._-]{8,64}$")

# The API only ever returns JSON, CSV, images and the MJPEG stream - it never
# serves an HTML page of its own, so the strictest policy applies. The
# interactive docs (/docs, /redoc) are the one exception: FastAPI's default
# pages load their assets from a CDN.
API_CSP = "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
DOCS_CSP = (
    "default-src 'self'; "
    "script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
    "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
    "img-src 'self' data: https://fastapi.tiangolo.com; "
    "frame-ancestors 'none'"
)
DOCS_PATHS = ("/docs", "/redoc", "/openapi.json")

SECURITY_HEADERS = [
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"no-referrer"),
    (b"cross-origin-opener-policy", b"same-origin"),
    (b"permissions-policy", b"camera=(), microphone=(), geolocation=()"),
]


def _limit_for(path: str) -> int:
    if path.endswith("/plate-reads/ingest"):
        return settings.max_ingest_body_bytes
    return settings.max_body_bytes


def _client_ip(scope) -> str | None:
    client = scope.get("client")
    return client[0] if client else None


def _json_error(status: int, code: str, message: str, request_id: str) -> bytes:
    return json.dumps({"detail": message, "code": code, "request_id": request_id}).encode()


class RequestContextMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return

        headers = {k.lower(): v for k, v in scope.get("headers", [])}
        incoming = headers.get(b"x-request-id", b"").decode("latin-1")
        request_id = incoming if _REQUEST_ID_RE.match(incoming) else uuid.uuid4().hex
        ip = _client_ip(scope)
        rid_token = request_id_var.set(request_id)
        ip_token = client_ip_var.set(ip)

        try:
            if scope["type"] == "websocket":
                await self.app(scope, receive, send)
                return
            await self._http(scope, receive, send, headers, request_id, ip)
        finally:
            request_id_var.reset(rid_token)
            client_ip_var.reset(ip_token)

    async def _http(self, scope, receive, send, headers, request_id, ip):
        path = scope.get("path", "")
        limit = _limit_for(path)
        started = time.perf_counter()
        status_holder = {"status": 500}

        csp = DOCS_CSP if path.startswith(DOCS_PATHS) else API_CSP
        extra = SECURITY_HEADERS + [
            (b"content-security-policy", csp.encode()),
            (b"x-request-id", request_id.encode()),
        ]

        async def send_wrapper(message):
            if message["type"] == "http.response.start":
                status_holder["started"] = True
                status_holder["status"] = message["status"]
                existing = {k.lower() for k, _ in message.get("headers", [])}
                message.setdefault("headers", [])
                message["headers"] = list(message["headers"]) + [
                    (k, v) for k, v in extra if k not in existing
                ]
            await send(message)

        async def reject_too_large():
            body = _json_error(413, "payload_too_large",
                               f"Request body exceeds the {limit}-byte limit", request_id)
            await send_wrapper({
                "type": "http.response.start", "status": 413,
                "headers": [(b"content-type", b"application/json"),
                            (b"content-length", str(len(body)).encode())],
            })
            await send_wrapper({"type": "http.response.body", "body": body})

        try:
            declared = headers.get(b"content-length")
            if declared is not None and declared.isdigit() and int(declared) > limit:
                await reject_too_large()
                return

            # Read the body up front (bounded by the limit, at most 1 MB by
            # default) and replay it to the app. Counting while the app
            # parses would not work: FastAPI turns any exception raised
            # during body parsing into a generic 400.
            chunks: list[bytes] = []
            received = 0
            more = True
            while more:
                message = await receive()
                if message["type"] == "http.disconnect":
                    return
                body = message.get("body", b"")
                received += len(body)
                if received > limit:
                    await reject_too_large()
                    return
                chunks.append(body)
                more = message.get("more_body", False)

            replayed = False

            async def receive_wrapper():
                nonlocal replayed
                if not replayed:
                    replayed = True
                    return {"type": "http.request", "body": b"".join(chunks), "more_body": False}
                return await receive()

            try:
                await self.app(scope, receive_wrapper, send_wrapper)
            except Exception as exc:  # noqa: BLE001 - last line of defence
                error_log.error(json.dumps({
                    "event": "unhandled_exception", "request_id": request_id,
                    "path": path, "error_type": type(exc).__name__,
                }), exc_info=exc)
                if status_holder.get("started"):
                    raise
                body = _json_error(500, "internal_error", "Internal server error", request_id)
                await send_wrapper({
                    "type": "http.response.start", "status": 500,
                    "headers": [(b"content-type", b"application/json"),
                                (b"content-length", str(len(body)).encode())],
                })
                await send_wrapper({"type": "http.response.body", "body": body})
        finally:
            access_log.info(json.dumps({
                "event": "http_request",
                "request_id": request_id,
                "method": scope.get("method"),
                "path": path,
                "status": status_holder["status"],
                "duration_ms": round((time.perf_counter() - started) * 1000, 1),
                "client_ip": ip,
            }))


class JsonLogFormatter(logging.Formatter):
    """One JSON object per line. A message that is already JSON (the access
    log) is embedded as-is; anything else becomes {"message": ...}."""

    def format(self, record: logging.LogRecord) -> str:
        msg = record.getMessage()
        try:
            payload = json.loads(msg)
            if not isinstance(payload, dict):
                payload = {"message": msg}
        except (ValueError, TypeError):
            payload = {"message": msg}
        base = {
            "ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S"),
            "level": record.levelname,
            "logger": record.name,
        }
        if record.exc_info:
            base["exc_type"] = record.exc_info[0].__name__ if record.exc_info[0] else None
        return json.dumps({**base, **payload}, ensure_ascii=False)


def setup_logging() -> None:
    """Attach the JSON formatter to the raqeeb.* loggers (idempotent)."""
    root = logging.getLogger("raqeeb")
    if any(getattr(h, "_raqeeb_json", False) for h in root.handlers):
        return
    handler = logging.StreamHandler()
    handler.setFormatter(JsonLogFormatter())
    handler._raqeeb_json = True  # type: ignore[attr-defined]
    root.addHandler(handler)
    root.setLevel(logging.INFO)
    root.propagate = False
