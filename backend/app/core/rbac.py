"""RBAC enforcement (docs/rbac_matrix.md), applied per-endpoint via FastAPI
dependency injection.

FastAPI has no per-route hook in real ASGI middleware (middleware runs
before routing resolves which endpoint - and therefore which roles apply -
so it cannot express "role X is required for THIS route"). The correct,
idiomatic FastAPI equivalent of endpoint-level RBAC middleware is a
dependency factory applied to each route via Depends(...), which is what
this module provides. It composes on top of app.core.deps.get_current_user
(JWT verification), so every endpoint using it gets both authentication and
authorization from one Depends call.
"""
from fastapi import Depends, HTTPException, status

from app.core.deps import get_current_user
from app.models.enums import UserRole
from app.models.organization import AppUser

ALL_ROLES: tuple[UserRole, ...] = tuple(UserRole)


def require_roles(*allowed_roles: UserRole):
    """Depends(require_roles(UserRole.MANAGER, UserRole.SUPER_ADMIN)) on a
    route - 403s any authenticated user whose role isn't in the list.
    require_roles(*ALL_ROLES) documents "every role, just needs to be
    authenticated" explicitly rather than by omission.
    """
    allowed = set(allowed_roles)

    def _dependency(current_user: AppUser = Depends(get_current_user)) -> AppUser:
        if current_user.role not in allowed:
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                f"Role '{current_user.role.value}' is not permitted for this action",
            )
        return current_user

    return _dependency
