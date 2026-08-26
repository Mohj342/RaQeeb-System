"""Authentication and RBAC (AD-1.1: 4 fixed roles, JWT).

Scaffolding: router is registered and reachable, but carries no business
logic yet (per the agreed scaffolding scope).
"""
from fastapi import APIRouter

router = APIRouter(prefix="/auth", tags=["auth"])
