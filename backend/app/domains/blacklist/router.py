"""Blacklist entries and composite-key matching (AD-2.1).

Scaffolding: router is registered and reachable, but carries no business
logic yet (per the agreed scaffolding scope).
"""
from fastapi import APIRouter

router = APIRouter(prefix="/blacklist", tags=["blacklist"])
