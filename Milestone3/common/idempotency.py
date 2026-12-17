"""Idempotency-Key helper (D25). Usage in an endpoint:
    key = require_idempotency_key(request)            # 400 if missing (mandatory endpoints)
    hit = idem_lookup(session, key, user.sub, 'POST', '/v1/appointments', body_dict)
    if hit: return JSONResponse(hit[1], status_code=hit[0], headers={'Idempotent-Replay': 'true'})
    ... business, then idem_store(session, key, user.sub, 'POST', route, body_dict, 201, response_dict); session.commit()
"""
from __future__ import annotations

import hashlib
import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from common.db import IdempotencyKey
from common.errors import IdempotencyKeyReusedError, ValidationAppError


def request_hash(payload: Any) -> str:
    return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()


def require_idempotency_key(request: Any, required: bool = True) -> str | None:
    k = request.headers.get("idempotency-key")
    if not k and required:
        raise ValidationAppError("Idempotency-Key header is required",
                                 [{"field": "Idempotency-Key", "issue": "missing"}])
    return k


def idem_lookup(session: Session, key: str | None, actor: str, method: str, route: str, payload: Any):
    if not key:
        return None
    row = session.scalars(select(IdempotencyKey).where(
        IdempotencyKey.key == key, IdempotencyKey.actor_sub == actor, IdempotencyKey.method == method,
        IdempotencyKey.route == route)).first()
    if row is None:
        return None
    if row.request_hash != request_hash(payload):
        raise IdempotencyKeyReusedError("Idempotency-Key reused with a different request")
    return row.status_code, json.loads(row.response_json)


def idem_store(session: Session, key: str | None, actor: str, method: str, route: str, payload: Any,
               status_code: int, response: Any) -> None:
    if not key:
        return
    session.add(IdempotencyKey(key=key, actor_sub=actor, method=method, route=route,
                               request_hash=request_hash(payload), status_code=status_code,
                               response_json=json.dumps(response, default=str)))
