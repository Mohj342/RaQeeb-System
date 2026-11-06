"""Live monitoring: real-time event socket + gated live video.

WS  /live/ws?token=<access JWT>
    Pushes plate reads (all roles, traffic officer zone-scoped) and
    blacklist-match alerts (security_officer + super_admin only - same rows
    as rbac_matrix "Receive blacklist-hit alerts"). Browsers cannot set
    headers on a WebSocket, hence the token in the query string; it is the
    same short-lived (15 min) access token.

POST /live/cameras/{id}/ticket
    rbac_matrix "View live tracking": security_officer, super_admin.
    Audited. Returns a 60-second, single-camera ticket, because an <img>
    tag cannot send an Authorization header.

GET /live/cameras/{id}/stream?ticket=...
    Proxies the edge node's annotated MJPEG stream (AD-8.2: video stays on
    the local network, the browser never talks to the edge directly).
"""
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, WebSocket, WebSocketDisconnect, status
from fastapi.responses import StreamingResponse
from jose import JWTError, jwt
from sqlalchemy.orm import Session

from app.core.audit import required_reason_body, write_audit_log
from app.core.config import settings
from app.core.database import get_db
from app.core.pagination import Page, page_params
from app.core.rbac import require_roles
from app.core.realtime import hub
from app.core.security import decode_access_token
from app.models.cameras import Camera
from app.models.enums import UserRole
from app.models.organization import AppUser

router = APIRouter(prefix="/live", tags=["live"])

LIVE_ROLES = (UserRole.SECURITY_OFFICER, UserRole.SUPER_ADMIN)


@router.websocket("/ws")
async def live_ws(websocket: WebSocket, token: str = Query(...)):
    payload = decode_access_token(token)
    if payload is None:
        await websocket.close(code=4401)
        return
    # resolve the user with a short-lived session (no session held open for
    # the lifetime of the socket)
    gen = websocket.app.dependency_overrides.get(get_db, get_db)()
    db = next(gen)
    try:
        user = db.get(AppUser, int(payload["sub"]))
        if user is None or not user.is_active:
            await websocket.close(code=4401)
            return
        role, zone_id, user_id = user.role, user.zone_id, user.user_id
    finally:
        try:
            next(gen)
        except StopIteration:
            pass

    conn = await hub.connect(websocket, user_id, role, zone_id)
    try:
        await websocket.send_json({"type": "hello", "role": role.value})
        while True:
            # keep-alive; the client may send "ping"
            msg = await websocket.receive_text()
            if msg == "ping":
                await websocket.send_json({"type": "pong"})
    except WebSocketDisconnect:
        pass
    finally:
        hub.disconnect(conn)


@router.get("/cameras")
def list_cameras(
    page: Page = Depends(page_params),
    db: Session = Depends(get_db),
    current_user: AppUser = Depends(require_roles(*LIVE_ROLES)),
):
    cams = page.apply(db.query(Camera).filter(Camera.is_active.is_(True)).order_by(Camera.camera_id)).all()
    return [{"camera_id": c.camera_id, "zone_id": c.zone_id} for c in cams]


@router.post("/cameras/{camera_id}/ticket")
def stream_ticket(
    camera_id: int,
    reason: str = Depends(required_reason_body),
    db: Session = Depends(get_db),
    current_user: AppUser = Depends(require_roles(*LIVE_ROLES)),
):
    cam = db.get(Camera, camera_id)
    if cam is None or not cam.is_active:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Camera not found")
    exp = datetime.now(timezone.utc) + timedelta(seconds=settings.stream_ticket_seconds)
    ticket = jwt.encode({"sub": str(current_user.user_id), "cam": camera_id, "type": "stream", "exp": exp},
                        settings.jwt_secret_key, algorithm=settings.jwt_algorithm)
    write_audit_log(db, current_user.user_id, "live_stream_open", target_table="camera", target_id=camera_id,
                    reason=reason)
    db.commit()
    return {"ticket": ticket, "expires_in": settings.stream_ticket_seconds,
            "url": f"{settings.api_v1_prefix}/live/cameras/{camera_id}/stream?ticket={ticket}"}


def _edge_stream(camera_id: int):
    url = f"{settings.edge_stream_base.rstrip('/')}/cameras/{camera_id}/stream.mjpg"
    try:
        upstream = urllib.request.urlopen(url, timeout=5)
    except (urllib.error.URLError, OSError) as e:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"Edge stream unavailable: {e}")
    ctype = upstream.headers.get("Content-Type", "multipart/x-mixed-replace; boundary=frame")

    def body():
        try:
            while True:
                chunk = upstream.read(16384)
                if not chunk:
                    break
                yield chunk
        finally:
            upstream.close()

    return body(), ctype


@router.get("/cameras/{camera_id}/stream")
def stream(camera_id: int, ticket: str = Query(...)):
    try:
        p = jwt.decode(ticket, settings.jwt_secret_key, algorithms=[settings.jwt_algorithm])
    except JWTError:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or expired stream ticket")
    if p.get("type") != "stream" or p.get("cam") != camera_id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Ticket is not valid for this camera")
    gen, ctype = _edge_stream(camera_id)
    return StreamingResponse(gen, media_type=ctype)
