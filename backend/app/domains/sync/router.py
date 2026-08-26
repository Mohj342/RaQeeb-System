"""Offline-first edge sync queue (AD-8.1).

Scaffolding: router is registered and reachable, but carries no business
logic yet (per the agreed scaffolding scope).
"""
from fastapi import APIRouter

router = APIRouter(prefix="/sync", tags=["sync"])
