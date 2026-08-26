"""3-person independent review panel (AD-3.5).

Scaffolding: router is registered and reachable, but carries no business
logic yet (per the agreed scaffolding scope).
"""
from fastapi import APIRouter

router = APIRouter(prefix="/review_panel", tags=["review_panel"])
