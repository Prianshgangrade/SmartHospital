"""Identity endpoints id1-id9 (02 section 1.1)."""
from __future__ import annotations

import json
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from common import auth, config, metrics
from common import logging as shlog
from common.audit import write_audit
from common.db import get_session, utcnow
from common.errors import (
    AuthInvalidError,
    ConflictError,
    NotFoundError,
    RuleViolationError,
    ValidationAppError,
)
from common.ids import new_id
from common.pagination import PageParams, paginate

from . import logic
from .models import ServiceClient, User
from .schemas import LoginIn, TokenIn, UserCreateIn, UserUpdateIn

router = APIRouter()
log = shlog.get_logger("identity")


def iso(dt: datetime | None) -> str | None:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ") if dt else None


def user_out(u: User) -> dict:
    return {"sub": u.sub, "username": u.username, "display_name": u.display_name, "role": u.role,
            "patient_id": u.patient_id, "doctor_id": u.doctor_id, "active": bool(u.active),
            "created_at": iso(u.created_at), "last_login_at": iso(u.last_login_at)}


def user_brief(u: User) -> dict:
    return {k: user_out(u)[k] for k in ("sub", "username", "display_name", "role", "patient_id", "doctor_id")}


def _ip(request: Request) -> str | None:
    return request.client.host if request.client else None


@router.post("/v1/auth/login")
def login(body: LoginIn, request: Request, session: Session = Depends(get_session)):
    u = session.scalars(select(User).where(User.username_key == body.username.strip().lower())).first()
    ok = bool(u and u.active and logic.verify_password(body.password, u.password_hash))
    if not ok:
        write_audit(session, None, "deny", ("session", None), purpose="security_admin", outcome="failure",
                    source_ip=_ip(request))
        session.commit()
        metrics.record_auth_failure("bad_credentials")
        log.warning("auth.login.failed", reason="bad_credentials", status=401, audit=True)
        raise AuthInvalidError("invalid credentials")
    u.last_login_at = utcnow()
    token = auth.issue_token(u.role, u.sub, patient_id=u.patient_id, doctor_id=u.doctor_id)
    ttl = int(config.get_float("ACCESS_TOKEN_TTL_MIN", 30) * 60)

    class _Actor:
        sub, role, via_agent = u.sub, u.role, None
    write_audit(session, _Actor, "write", ("session", u.sub), purpose="security_admin", source_ip=_ip(request))
    session.commit()
    log.info("auth.login.succeeded", user_role=u.role, status=200, audit=True)
    return {"access_token": token, "token_type": "Bearer", "expires_in": ttl, "role": u.role, "user": user_brief(u)}


@router.get("/v1/auth/me")
def me(user: auth.User = Depends(auth.current_user), session: Session = Depends(get_session)):
    row = session.get(User, user.sub)
    exp = user.claims.get("exp")
    return {"sub": user.sub, "role": user.role, "patient_id": user.patient_id, "doctor_id": user.doctor_id,
            "scope": user.scopes if user.role == "service" else [],
            "username": row.username if row else None, "display_name": row.display_name if row else None,
            "permissions": sorted(auth.PERMISSIONS.get(user.role, set())),
            "token_expires_at": datetime.fromtimestamp(exp, UTC).strftime("%Y-%m-%dT%H:%M:%SZ") if exp else None}


@router.get("/v1/roles")
def roles(user: auth.User = Depends(auth.current_user)):
    items = [{"role": r, "description": logic.ROLE_DESCRIPTIONS[r], "permissions": logic.role_permissions(r)}
             for r in auth.ROLES]
    return {"items": items}


@router.post("/v1/auth/token")
def service_token(body: TokenIn, request: Request, session: Session = Depends(get_session)):
    c = session.get(ServiceClient, body.client_id)
    if not c or not c.active or not logic.verify_password(body.client_secret, c.secret_hash):
        write_audit(session, None, "deny", ("service_token", body.client_id[:64]), purpose="security_admin",
                    outcome="failure", source_ip=_ip(request))
        session.commit()
        metrics.record_auth_failure("bad_credentials")
        log.warning("auth.token.rejected", reason="bad_credentials", status=401, audit=True)
        raise AuthInvalidError("invalid client credentials")
    allowed = json.loads(c.allowed_scopes_json or "[]")
    granted, bad = logic.resolve_scopes(allowed, body.scope)
    if bad:
        raise ValidationAppError("scope not allowed", [{"field": "scope", "issue": f"not allowed: {s}"} for s in bad])
    ttl_min = config.get_float("SERVICE_TOKEN_TTL_MIN", 10)
    token = auth.issue_token("service", f"svc:{c.client_id}", scope=granted, ttl_min=ttl_min)

    class _Actor:
        sub, role, via_agent = f"svc:{c.client_id}", "service", None
    write_audit(session, _Actor, "write", ("service_token", c.client_id), purpose="security_admin",
                source_ip=_ip(request))
    session.commit()
    log.info("auth.token.issued", user_role="service", status=200, audit=True)
    return {"access_token": token, "token_type": "Bearer", "expires_in": int(ttl_min * 60),
            "scope": " ".join(granted)}


@router.get("/.well-known/jwks.json")
def jwks():
    return JSONResponse({"keys": [auth.public_jwk()]}, headers={"Cache-Control": "public, max-age=300"})


@router.get("/.well-known/openid-configuration")
def openid_configuration():
    return {"issuer": auth.issuer(),
            "jwks_uri": config.get("JWT_PUBLIC_KEY_URL", "http://localhost:8101/.well-known/jwks.json"),
            "id_token_signing_alg_values_supported": ["RS256"], "response_types_supported": ["token"],
            "subject_types_supported": ["public"]}


@router.post("/v1/users", status_code=201)
def create_user(body: UserCreateIn, request: Request, session: Session = Depends(get_session),
                admin: auth.User = Depends(auth.require_permission("admin:manage"))):
    if body.role not in logic.USER_ROLES:
        raise ValidationAppError("invalid role", [{"field": "role", "issue": "not a user role"}])
    if not logic.check_binding(body.role, body.patient_id, body.doctor_id):
        raise RuleViolationError("binding does not match role")
    key = body.username.strip().lower()
    if session.scalars(select(User).where(User.username_key == key)).first():
        raise ConflictError("username exists")
    now = utcnow()
    u = User(sub=new_id("U"), username=body.username.strip(), username_key=key, display_name=body.display_name,
             role=body.role, password_hash=logic.hash_password(body.password), patient_id=body.patient_id,
             doctor_id=body.doctor_id, active=True, created_at=now, updated_at=now)
    session.add(u)
    write_audit(session, admin, "write", ("user", u.sub), purpose="security_admin", source_ip=_ip(request))
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        raise ConflictError("username exists")
    log.info("user.created", user_role=u.role, status=201)
    return user_out(u)


@router.get("/v1/users")
def list_users(request: Request, params: PageParams = Depends(), role: str | None = None, active: bool | None = None,
               q: str | None = None, session: Session = Depends(get_session),
               admin: auth.User = Depends(auth.require_permission("admin:manage"))):
    stmt = select(User)
    if role:
        stmt = stmt.where(User.role == role)
    if active is not None:
        stmt = stmt.where(User.active == active)
    if q:
        stmt = stmt.where(User.username_key.like(q.strip().lower() + "%"))
    stmt = stmt.order_by(User.username_key, User.sub)
    out = paginate(session, stmt, params, user_out)
    write_audit(session, admin, "read", "user", purpose="security_admin", source_ip=_ip(request))
    session.commit()
    return out


@router.put("/v1/users/{sub}")
def update_user(sub: str, body: UserUpdateIn, request: Request, session: Session = Depends(get_session),
                admin: auth.User = Depends(auth.require_permission("admin:manage"))):
    u = session.get(User, sub)
    if not u:
        raise NotFoundError("user not found")
    if body.display_name is not None:
        u.display_name = body.display_name
    if body.active is not None:
        u.active = body.active
    if body.password is not None:
        u.password_hash = logic.hash_password(body.password)
    u.updated_at = utcnow()
    write_audit(session, admin, "write", ("user", u.sub), purpose="security_admin", source_ip=_ip(request))
    session.commit()
    return user_out(u)
