"""Access helper: role list OR service scope list (any one)."""
from __future__ import annotations

from fastapi import Depends, Request

from common.auth import User, _deny, current_user


def access(roles: tuple[str, ...] = (), scopes: tuple[str, ...] = ()):
    def dep(request: Request, user: User = Depends(current_user)) -> User:
        if user.role == "service":
            if any(s in user.scopes for s in scopes):
                return user
            _deny(request, user, "forbidden_scope", "scope")
        if user.role in roles:
            return user
        _deny(request, user, "forbidden_role", "role")
        return user
    return dep


def iso(dt) -> str | None:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ") if dt else None
