"""In-process real-time hub: pushes events to connected dashboards over
WebSocket (AD-2.3 - the officer never searches manually, alerts are pushed).

Each connection is registered with its user's role and zone, and every
event declares which roles may receive it, so RBAC applies to the push
channel exactly as it does to the REST endpoints. Ingest runs in FastAPI's
threadpool (sync endpoint), so publishing hops onto the event loop with
run_coroutine_threadsafe.

Single-process by design (one uvicorn worker on the local server, AD-8.2).
"""
import asyncio
import json
from dataclasses import dataclass

from fastapi import WebSocket

from app.models.enums import UserRole


@dataclass(eq=False)
class _Conn:
    ws: WebSocket
    user_id: int
    role: UserRole
    zone_id: int | None


class RealtimeHub:
    def __init__(self) -> None:
        self._conns: set[_Conn] = set()
        self._loop: asyncio.AbstractEventLoop | None = None

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    async def connect(self, ws: WebSocket, user_id: int, role: UserRole, zone_id: int | None) -> _Conn:
        await ws.accept()
        if self._loop is None:
            self._loop = asyncio.get_running_loop()
        c = _Conn(ws, user_id, role, zone_id)
        self._conns.add(c)
        return c

    def disconnect(self, c: _Conn) -> None:
        self._conns.discard(c)

    @property
    def connection_count(self) -> int:
        return len(self._conns)

    async def _send_all(self, event: dict, roles: set[UserRole], zone_id: int | None) -> int:
        text = json.dumps(event, ensure_ascii=False, default=str)
        sent = 0
        for c in list(self._conns):
            if c.role not in roles:
                continue
            # AD-1.2: a traffic officer only sees their own zone
            if c.role == UserRole.TRAFFIC_OFFICER and zone_id is not None and c.zone_id not in (None, zone_id):
                continue
            try:
                await c.ws.send_text(text)
                sent += 1
            except Exception:
                self._conns.discard(c)
        return sent

    def publish(self, event: dict, roles: set[UserRole], zone_id: int | None = None, timeout: float = 2.0) -> int:
        """Thread-safe publish from sync code. Returns how many sockets got it."""
        if self._loop is None or not self._conns:
            return 0
        fut = asyncio.run_coroutine_threadsafe(self._send_all(event, roles, zone_id), self._loop)
        try:
            return fut.result(timeout=timeout)
        except Exception:
            return 0


hub = RealtimeHub()
