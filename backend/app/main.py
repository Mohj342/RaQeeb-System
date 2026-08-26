"""RaQeeb API entrypoint.

Scaffolding stage: every ERD domain has a registered (empty) router and all
ORM models are importable, so the shape of the system is real even though no
business logic exists yet.
"""
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.core.config import settings
from app.domains.audit.router import router as audit_router
from app.domains.auth.router import router as auth_router
from app.domains.blacklist.router import router as blacklist_router
from app.domains.cameras.router import router as cameras_router
from app.domains.detections.router import router as detections_router
from app.domains.emergency_response.adapters.registry import (
    load_default_adapters,
    registered_channels,
)
from app.domains.emergency_response.router import router as emergency_router
from app.domains.incidents.router import router as incidents_router
from app.domains.plate_reads.router import router as plate_reads_router
from app.domains.review_panel.router import router as review_panel_router
from app.domains.sync.router import router as sync_router
from app.domains.violations.router import router as violations_router


@asynccontextmanager
async def lifespan(app: FastAPI):
    # AD-7.3 - adapters are registered once, then resolved by data lookup
    load_default_adapters()
    yield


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
):
    app.include_router(r, prefix=settings.api_v1_prefix)


@app.get("/health", tags=["meta"])
def health():
    return {"status": "ok", "app": settings.app_name}


@app.get("/meta/channels", tags=["meta"])
def channels():
    """Which notification adapters are registered (AD-7.2 / AD-7.3)."""
    return {"registered_channels": registered_channels()}
