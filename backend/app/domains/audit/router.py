"""Append-only audit log (AD-1.6).

Scaffolding: router is registered and reachable, but carries no business
logic yet (per the agreed scaffolding scope).
"""
from fastapi import APIRouter

router = APIRouter(prefix="/audit", tags=["audit"])
