"""Per-request context shared by the middleware, the audit helper and the
error handlers.

The middleware stores the request id and the client IP in context
variables, so write_audit_log() can fill audit_log.ip_address for every
event without each endpoint having to pass the Request object down.
"""
from contextvars import ContextVar

request_id_var: ContextVar[str | None] = ContextVar("request_id", default=None)
client_ip_var: ContextVar[str | None] = ContextVar("client_ip", default=None)


def current_request_id() -> str | None:
    return request_id_var.get()


def current_client_ip() -> str | None:
    return client_ip_var.get()
