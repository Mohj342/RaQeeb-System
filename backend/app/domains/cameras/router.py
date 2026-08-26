"""Cameras, model versions, threshold configs.

Scaffolding: router is registered and reachable, but carries no business
logic yet (per the agreed scaffolding scope).
"""
from fastapi import APIRouter

router = APIRouter(prefix="/cameras", tags=["cameras"])
