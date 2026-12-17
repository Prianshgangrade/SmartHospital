"""JWT RS256 verification + role/permission/scope dependencies + token issuing helpers (02 section 0.7 / 13)."""
from __future__ import annotations

import time
import uuid
from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import jwt
from fastapi import Depends, Request

from common import config, metrics
from common import logging as shlog
from common.errors import AuthInvalidError, ForbiddenError

ROLES = ["patient", "receptionist", "doctor", "nurse", "lab_technician", "pharmacist", "billing_officer",
         "administrator", "sre", "service"]
_ALIASES = {"P": "patient", "R": "receptionist", "DR": "doctor", "N": "nurse", "LT": "lab_technician",
            "PH": "pharmacist", "BO": "billing_officer", "AD": "administrator", "SR": "sre", "SV": "service"}

PERMISSIONS: dict[str, set[str]] = {
    "patient": {"patient:R", "patient:W", "appt:R", "appt:W", "emr:Rsum", "lab:Rrel", "bill:R", "catalog:R"},
    "receptionist": {"patient:R", "patient:W", "appt:R", "appt:W", "bed:R", "catalog:R"},
    "doctor": {"patient:R", "appt:R", "appt:progress", "emr:R", "emr:W", "emr:A", "lab:R", "lab:order", "lab:ack",
               "pharm:R", "pharm:rx", "bed:R", "catalog:R"},
    "nurse": {"patient:R", "appt:R", "appt:progress", "emr:R", "emr:Wvitals", "lab:R", "pharm:R", "bed:R",
              "bed:W", "catalog:R"},
    "lab_technician": {"patient:Rmin", "lab:R", "lab:W", "catalog:R"},
    "pharmacist": {"patient:Rmin", "emr:Rrx", "pharm:R", "pharm:W", "pharm:A", "catalog:R"},
    "billing_officer": {"patient:Rmin", "patient:Rins", "appt:R", "bill:R", "bill:W", "bill:A", "catalog:R"},
    "administrator": {"patient:Rmin", "appt:R", "pharm:R", "bill:R", "bed:R", "bed:W", "tele:R", "catalog:R",
                      "admin:manage", "audit:R", "failwork:M"},
    "sre": {"tele:R", "failwork:M"},
    "service": {"catalog:R"},  # service tokens may read the non-sensitive catalog (doctors, slots, departments)
}
OWN_ONLY_ROLE = "patient"  # patient permissions apply to own records only


@dataclass
class User:
    sub: str
    role: str
    patient_id: str | None = None
    doctor_id: str | None = None
    scopes: list[str] = field(default_factory=list)
    jti: str | None = None
    claims: dict = field(default_factory=dict)
    via_agent: str | None = None
    token: str | None = None

    @property
    def is_service(self) -> bool:
        return self.role == "service"


current_token_var: ContextVar[str | None] = ContextVar("current_token", default=None)

_keys: dict[str, Any] = {"public": None, "private": None, "kid": "local-1", "url_cache": (0.0, None)}


# ---- keys ---------------------------------------------------------------
def configure_keys(public_pem: str | None = None, private_pem: str | None = None, kid: str | None = None) -> None:
    if public_pem is not None:
        _keys["public"] = public_pem
    if private_pem is not None:
        _keys["private"] = private_pem
    if kid:
        _keys["kid"] = kid


def reset_keys() -> None:
    _keys.update(public=None, private=None, url_cache=(0.0, None))


def _key_dir() -> Path:
    return config.WORK_DIR / "keys"


def get_private_key(generate: bool = False) -> str | None:
    if _keys["private"]:
        return _keys["private"]
    pem = config.get("JWT_PRIVATE_KEY_PEM")
    if pem:
        _keys["private"] = pem.replace("\\n", "\n")
        return _keys["private"]
    p = _key_dir() / "jwt_private.pem"
    if p.exists():
        _keys["private"] = p.read_text()
        return _keys["private"]
    if generate:
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        k = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        priv = k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                               serialization.NoEncryption()).decode()
        pub = k.public_key().public_bytes(serialization.Encoding.PEM,
                                          serialization.PublicFormat.SubjectPublicKeyInfo).decode()
        _key_dir().mkdir(parents=True, exist_ok=True)
        try:
            (_key_dir() / "jwt_private.pem").write_text(priv)
            (_key_dir() / "jwt_public.pem").write_text(pub)
        except OSError:
            pass
        _keys["private"], _keys["public"] = priv, pub
        return priv
    return None


def _public_from_private(priv: str) -> str:
    from cryptography.hazmat.primitives import serialization
    k = serialization.load_pem_private_key(priv.encode(), password=None)
    return k.public_key().public_bytes(serialization.Encoding.PEM,
                                       serialization.PublicFormat.SubjectPublicKeyInfo).decode()


def get_public_key() -> str:
    if _keys["public"]:
        return _keys["public"]
    pem = config.get("JWT_PUBLIC_KEY_PEM")
    if pem:
        _keys["public"] = pem.replace("\\n", "\n")
        return _keys["public"]
    p = _key_dir() / "jwt_public.pem"
    if p.exists():
        _keys["public"] = p.read_text()
        return _keys["public"]
    url = config.get("JWT_PUBLIC_KEY_URL")
    if url:
        ts, cached = _keys["url_cache"]
        if cached and time.time() - ts < 300:
            return cached
        import httpx
        r = httpx.get(url, timeout=5)
        r.raise_for_status()
        txt = r.text
        if txt.lstrip().startswith("{"):  # JWKS
            import json
            jwk = json.loads(txt)["keys"][0]
            txt = jwt.algorithms.RSAAlgorithm.from_jwk(json.dumps(jwk)).public_bytes(  # type: ignore[union-attr]
                *_pem_enc()).decode()
        _keys["url_cache"] = (time.time(), txt)
        return txt
    priv = get_private_key()
    if priv:
        _keys["public"] = _public_from_private(priv)
        return _keys["public"]
    raise AuthInvalidError("no public key configured")


def _pem_enc():
    from cryptography.hazmat.primitives import serialization
    return serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo


def public_jwk() -> dict:
    """JWKS entry for identity's /.well-known/jwks.json."""
    import json
    pub = get_public_key()
    from cryptography.hazmat.primitives import serialization
    key = serialization.load_pem_public_key(pub.encode())
    d = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key))
    d.update(kid=_keys["kid"], use="sig", alg="RS256")
    return d


# ---- issue / verify -------------------------------------------------------
def issuer() -> str:
    return config.get("JWT_ISSUER", "smarthospital-identity")


def audience() -> str:
    return config.get("JWT_AUDIENCE", "smarthospital-api")


def issue_token(role: str, sub: str, patient_id: str | None = None, doctor_id: str | None = None,
                scope: str | list[str] | None = None, ttl_min: float | None = None,
                private_key_pem: str | None = None, extra: dict | None = None, expires_in_s: float | None = None) -> str:
    priv = private_key_pem or get_private_key(generate=True)
    now = int(time.time())
    ttl_s = expires_in_s if expires_in_s is not None else 60 * (ttl_min if ttl_min is not None else (
        config.get_float("SERVICE_TOKEN_TTL_MIN", 10) if role == "service" else config.get_float(
            "ACCESS_TOKEN_TTL_MIN", 30)))
    claims: dict[str, Any] = {"iss": issuer(), "aud": audience(), "sub": sub, "role": role, "iat": now,
                              "exp": int(now + ttl_s), "jti": uuid.uuid4().hex}
    if patient_id:
        claims["patient_id"] = patient_id
    if doctor_id:
        claims["doctor_id"] = doctor_id
    if scope:
        claims["scope"] = scope if isinstance(scope, str) else " ".join(scope)
    claims.update(extra or {})
    return jwt.encode(claims, priv, algorithm="RS256", headers={"kid": _keys["kid"]})


def _fail(reason: str, msg: str):
    metrics.record_auth_failure(reason)
    shlog.get_logger("auth").warning("access.denied", status=401, rule=reason)
    raise AuthInvalidError(msg)


def decode_token(token: str) -> User:
    try:
        claims = jwt.decode(token, get_public_key(), algorithms=["RS256"], issuer=issuer(), audience=audience(),
                            leeway=30, options={"require": ["exp", "sub", "iss", "aud"]})
    except jwt.ExpiredSignatureError:
        _fail("expired_token", "token expired")
    except AuthInvalidError:
        raise
    except Exception:
        _fail("invalid_token", "invalid token")
    role = _ALIASES.get(claims.get("role"), claims.get("role"))
    return User(sub=claims["sub"], role=role, patient_id=claims.get("patient_id"),
                doctor_id=claims.get("doctor_id"), scopes=str(claims.get("scope") or "").split(),
                jti=claims.get("jti"), claims=claims, token=token)


def current_user(request: Request) -> User:
    h = request.headers.get("authorization", "")
    if not h.lower().startswith("bearer ") or len(h) < 10:
        _fail("invalid_token", "missing bearer token")
    user = decode_token(h[7:].strip())
    user.via_agent = request.headers.get("x-via-agent")
    current_token_var.set(user.token)
    shlog.user_role_var.set(user.role)
    request.state.user = user
    return user


def optional_user(request: Request) -> User | None:
    return current_user(request) if request.headers.get("authorization") else None


def _deny(request: Request, user: User, reason: str, rule: str) -> None:
    metrics.record_auth_failure(reason)
    shlog.get_logger("auth").warning("access.denied", user_role=user.role, status=403, rule=reason,
                                     operation=f"{request.method} {request.scope.get('route').path if request.scope.get('route') else request.url.path}")
    sf = getattr(request.app.state, "session_factory", None)
    if sf is not None:
        try:
            from common.audit import write_audit
            from common.pseudonym import patient_ref
            s = sf()
            try:
                write_audit(s, user, "deny", request.url.path, purpose=None,
                            patient_ref=patient_ref(user.patient_id), outcome="failure")
                s.commit()
            finally:
                s.close()
        except Exception:
            pass
    raise ForbiddenError("access denied")


def require_role(*roles: str) -> Callable:
    allowed = {_ALIASES.get(r, r) for r in roles}

    def dep(request: Request, user: User = Depends(current_user)) -> User:
        if user.role not in allowed:
            _deny(request, user, "forbidden_role", "role")
        return user
    return dep


def has_permission(user: User, code: str) -> bool:
    return code in PERMISSIONS.get(user.role, set())


def require_permission(*codes: str) -> Callable:
    """Any one of the codes grants access (deny by default). Patient role: caller must still apply patient_scope()."""
    def dep(request: Request, user: User = Depends(current_user)) -> User:
        if not any(has_permission(user, c) for c in codes):
            _deny(request, user, "forbidden_role", "permission")
        return user
    return dep


def require_scope(*scopes: str, roles: tuple[str, ...] = ()) -> Callable:
    """Service token holding ALL scopes, or (optionally) a human token in `roles`."""
    def dep(request: Request, user: User = Depends(current_user)) -> User:
        if user.role == "service":
            if all(s in user.scopes for s in scopes):
                return user
            _deny(request, user, "forbidden_scope", "scope")
        if user.role in roles:
            return user
        _deny(request, user, "forbidden_role", "role")
        return user
    return dep


def patient_scope(user: User, patient_id: str | None) -> None:
    """Role patient may only touch its own patient_id; everyone else passes (role checks done elsewhere)."""
    if user.role == "patient" and (not patient_id or user.patient_id != patient_id):
        metrics.record_auth_failure("forbidden_scope")
        shlog.get_logger("auth").warning("access.denied", user_role=user.role, status=403, rule="forbidden_scope")
        raise ForbiddenError("access denied")


# ---- optional gateway key (D34) -------------------------------------------
def gateway_key_expected() -> str | None:
    k = config.get("GATEWAY_KEY")
    if k:
        return k
    if config.get_bool("ENFORCE_GATEWAY_KEY", False):
        return config.get("GATEWAY_SHARED_KEY")
    return None


GATEWAY_EXEMPT = ("/health", "/ready", "/metrics", "/.well-known/")
