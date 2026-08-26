"""Emergency response - sequential escalation + notification adapters.

Scaffolding: router is registered and reachable, but carries no business
logic yet. The adapter contract and registry ARE in place under adapters/
because AD-7.3 (no if/switch on channel type) is a structural rule that has
to exist before any sending code is written against it.
"""
from fastapi import APIRouter

router = APIRouter(prefix="/emergency-response", tags=["emergency_response"])
