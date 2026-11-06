"""Operational endpoints (spec item 1.3).

GET /health   - unauthenticated liveness/readiness: database reachable,
                open WebSocket connections, edge-node status. Returns 503
                when the database is unreachable so a supervisor can act on
                the status code alone. Exposes counts only, nothing about
                users or plates.
GET /metrics  - super_admin only: plate reads in the last hour, decision
                distribution, mean blacklist-match latency, queue lengths.
"""
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from sqlalchemy import func, text
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.core.rbac import require_roles
from app.core.realtime import hub
from app.domains.cameras.router import HEARTBEAT_STALE_SECONDS
from app.models.blacklist import BlacklistMatch
from app.models.cameras import Camera
from app.models.enums import PanelStatus, QueueStatus, UserRole
from app.models.organization import AppUser
from app.models.plate_reads import PlateRead
from app.models.review_panel import ReviewPanel
from app.models.sync import SyncQueue

router = APIRouter(tags=["ops"])


@router.get("/health")
def health(db: Session = Depends(get_db)):
    edge = "unknown"
    try:
        db.execute(text("SELECT 1"))
        database = "ok"
        # edge status = the freshest heartbeat over active cameras (spec 2.3)
        latest = db.query(func.max(Camera.last_heartbeat_at)).filter(Camera.is_active.is_(True)).scalar()
        if latest is not None:
            latest = latest if latest.tzinfo else latest.replace(tzinfo=timezone.utc)
            age = (datetime.now(timezone.utc) - latest).total_seconds()
            edge = "online" if age <= HEARTBEAT_STALE_SECONDS else "stale"
    except Exception:  # noqa: BLE001 - any failure means "not reachable"
        database = "unreachable"
    body = {
        "status": "ok" if database == "ok" else "degraded",
        "app": settings.app_name,
        "database": database,
        "websocket_connections": hub.connection_count,
        # from POST /edge/heartbeat: online | stale | unknown (never reported)
        "edge": edge,
    }
    return JSONResponse(body, status_code=200 if database == "ok" else 503)


@router.get("/metrics")
def metrics(
    db: Session = Depends(get_db),
    current_user: AppUser = Depends(require_roles(UserRole.SUPER_ADMIN)),
):
    since = datetime.now(timezone.utc) - timedelta(hours=1)
    reads_last_hour = db.query(func.count(PlateRead.plate_read_id)).filter(PlateRead.created_at >= since).scalar()

    decisions = {
        (path.value if path is not None else "panel_or_none"): count
        for path, count in db.query(PlateRead.decision_path, func.count(PlateRead.plate_read_id))
        .group_by(PlateRead.decision_path).all()
    }
    read_status = {
        status.value: count
        for status, count in db.query(PlateRead.read_status, func.count(PlateRead.plate_read_id))
        .group_by(PlateRead.read_status).all()
    }
    avg_latency = db.query(func.avg(BlacklistMatch.match_latency_ms)).scalar()
    open_panels = db.query(func.count(ReviewPanel.panel_id)).filter(ReviewPanel.status == PanelStatus.OPEN).scalar()
    sync_pending = db.query(func.count(SyncQueue.queue_id)).filter(SyncQueue.sync_status == QueueStatus.QUEUED).scalar()

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "plate_reads_last_hour": reads_last_hour,
        "plate_reads_total": sum(read_status.values()),
        "decision_path_distribution": decisions,
        "read_status_distribution": read_status,
        "blacklist_match_latency_ms_avg": round(float(avg_latency), 1) if avg_latency is not None else None,
        "queues": {"open_review_panels": open_panels, "sync_queue_pending": sync_pending},
        "websocket_connections": hub.connection_count,
    }
