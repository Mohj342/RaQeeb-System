"""CRNN dual-head plate reads + confidence-aware escalation.

Scaffolding: router is registered and reachable, but carries no business
logic yet (per the agreed scaffolding scope).
"""
from fastapi import APIRouter

router = APIRouter(prefix="/plate_reads", tags=["plate_reads"])
