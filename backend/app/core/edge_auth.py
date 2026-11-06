"""Edge-node authentication (X-Edge-Key), shared by every edge endpoint:
plate-read ingest, heartbeat, and the later incident/violation/sync ingest.

Constant-time comparison (hmac.compare_digest) so the key cannot be guessed
byte by byte from response timing. An empty server key means ingest is
disabled: 503, never "open".
"""
import hmac

from fastapi import Header, HTTPException, status

from app.core.config import settings


def require_edge_key(x_edge_key: str | None = Header(default=None)) -> None:
    if not settings.edge_api_key:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE,
                            "Edge ingest is disabled: EDGE_API_KEY is not configured on the server")
    if x_edge_key is None or not hmac.compare_digest(x_edge_key.encode(), settings.edge_api_key.encode()):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid edge key")
