"""RaQeeb API entrypoint.

Scaffolding stage: every ERD domain has a registered (empty) router and all
ORM models are importable, so the shape of the system is real even though no
business logic exists yet.
"""
import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.core.config import settings, validate_startup
from app.core.errors import install_error_handlers
from app.core.middleware import RequestContextMiddleware, setup_logging
from app.core.realtime import hub
from app.domains.audit.router import router as audit_router
from app.domains.auth.router import router as auth_router
from app.domains.blacklist.router import router as blacklist_router
from app.domains.cameras.router import edge_router
from app.domains.cameras.router import router as cameras_router
from app.domains.detections.router import router as detections_router
from app.domains.emergency_response.adapters.registry import (
    load_default_adapters,
    registered_channels,
)
from app.domains.emergency_response.router import router as emergency_router
from app.domains.incidents.router import router as incidents_router
from app.domains.live.router import router as live_router
from app.domains.model_versions.router import router as model_versions_router
from app.domains.ops.router import router as ops_router
from app.domains.plate_reads.router import router as plate_reads_router
from app.domains.review_panel.router import router as review_panel_router
from app.domains.sync.router import router as sync_router
from app.domains.violations.router import router as violations_router
from app.domains.zones.router import router as zones_router


@asynccontextmanager
async def lifespan(app: FastAPI):
    # refuse to serve with an unsafe configuration (spec item 1.1)
    validate_startup(settings)
    setup_logging()
    # AD-7.3 - adapters are registered once, then resolved by data lookup
    load_default_adapters()
    # real-time push (WebSocket) publishes from worker threads onto this loop
    hub.bind_loop(asyncio.get_running_loop())
    background = []
    if settings.app_env != "test" and settings.panel_check_interval_seconds > 0:
        background.append(asyncio.create_task(_panel_timeout_loop()))
    yield
    for t in background:
        t.cancel()


async def _panel_timeout_loop():
    """Spec 3.2: periodically replace panel reviewers who missed the
    deadline. Runs the DB work in a worker thread with its own session; an
    error is logged and the loop continues."""
    import logging

    from app.core.database import SessionLocal
    from app.domains.plate_reads.service import replace_overdue_reviewers

    log = logging.getLogger("raqeeb.background")

    def run_once():
        db = SessionLocal()
        try:
            done = replace_overdue_reviewers(db)
            db.commit()
            return done
        finally:
            db.close()

    while True:
        await asyncio.sleep(settings.panel_check_interval_seconds)
        try:
            done = await asyncio.to_thread(run_once)
            if done:
                log.info('{"event": "panel_timeout_check", "results": %d}', len(done))
        except Exception as exc:  # noqa: BLE001 - keep the loop alive
            log.error('{"event": "panel_timeout_check_failed", "error_type": "%s"}', type(exc).__name__)


app = FastAPI(
    title=settings.app_name,
    version="0.1.0",
    description="Yemeni traffic & security monitoring - scaffolding stage",
    lifespan=lifespan,
)

for r in (
    auth_router,
    cameras_router,
    detections_router,
    plate_reads_router,
    blacklist_router,
    review_panel_router,
    violations_router,
    incidents_router,
    emergency_router,
    audit_router,
    sync_router,
    live_router,
    edge_router,
    zones_router,
    model_versions_router,
):
    app.include_router(r, prefix=settings.api_v1_prefix)

# /health and /metrics stay at the root (supervisors probe a fixed path)
app.include_router(ops_router)

install_error_handlers(app)

# Middleware order: the LAST one added is the outermost. RequestContext is
# outermost so CORS preflights also get the request id, the security
# headers and a log line.
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-Request-ID"],
    expose_headers=["X-Request-ID"],
)
app.add_middleware(RequestContextMiddleware)


@app.get("/meta/channels", tags=["meta"])
def channels():
    """Which notification adapters are registered (AD-7.2 / AD-7.3)."""
    return {"registered_channels": registered_channels()}
