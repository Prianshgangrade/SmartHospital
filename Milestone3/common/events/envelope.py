"""Event envelope build/validate (03 section 1)."""
from __future__ import annotations

import json
import re
import uuid
from datetime import UTC, datetime
from typing import Any

from common import config
from common import logging as shlog
from common.errors import EventSchemaError
from common.events.topology import EVENT_TOPIC

REQUIRED = ["event_id", "event_type", "event_version", "occurred_at", "producer", "correlation_id", "traceparent",
            "patient_ref", "data"]
_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
_TS = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?Z$")
_TP = re.compile(r"^00-[0-9a-f]{32}-[0-9a-f]{16}-[0-9a-f]{2}$")
_CID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_PREF = re.compile(r"^p_[0-9a-f]{12}$")
_MAX_BYTES = 16 * 1024


def now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _fake_traceparent() -> str:
    return f"00-{uuid.uuid4().hex}-{uuid.uuid4().hex[:16]}-01"


def build_envelope(event_type: str, data: dict, producer: str | None = None, patient_ref: str | None = None,
                   correlation_id: str | None = None, event_version: int = 1, occurred_at: str | None = None,
                   traceparent: str | None = None, event_id: str | None = None) -> dict:
    from common.telemetry import current_traceparent
    cid = correlation_id
    if not cid:
        c = shlog.correlation_id_var.get()
        cid = c if c else shlog.new_correlation_id()
    return {
        "event_id": event_id or str(uuid.uuid4()), "event_type": event_type, "event_version": event_version,
        "occurred_at": occurred_at or now_iso(), "producer": producer or config.service_name(),
        "correlation_id": cid, "traceparent": traceparent or current_traceparent() or _fake_traceparent(),
        "patient_ref": patient_ref, "data": data,
    }


def _schema_for(event_type: str, version: int) -> dict | None:
    d = config.REPO_ROOT / "events" / "schemas"
    for n in (f"{event_type}.v{version}.json", f"{event_type}.json"):
        p = d / n
        if p.exists():
            try:
                return json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                return None
    return None


def validate_envelope(env: Any, check_payload_schema: bool | None = None) -> dict:
    """Raises EventSchemaError. Returns env. Payload JSON-schema check only if EVENT_VALIDATE_SCHEMAS=true."""
    if not isinstance(env, dict):
        raise EventSchemaError("envelope is not an object")
    missing = [k for k in REQUIRED if k not in env]
    if missing:
        raise EventSchemaError("missing envelope fields", missing)
    checks = [("event_id", _UUID), ("occurred_at", _TS), ("traceparent", _TP), ("correlation_id", _CID)]
    for k, rx in checks:
        if not isinstance(env[k], str) or not rx.match(env[k]):
            raise EventSchemaError(f"bad envelope field {k}")
    if not isinstance(env["event_version"], int) or env["event_version"] < 1:
        raise EventSchemaError("bad event_version")
    if env["event_type"] not in EVENT_TOPIC:
        raise EventSchemaError("unknown event_type")
    if not isinstance(env["producer"], str) or not env["producer"]:
        raise EventSchemaError("bad producer")
    pr = env["patient_ref"]
    if pr is not None and not (isinstance(pr, str) and _PREF.match(pr)):
        raise EventSchemaError("bad patient_ref")
    if not isinstance(env["data"], dict):
        raise EventSchemaError("data must be an object")
    if len(json.dumps(env, default=str)) > _MAX_BYTES:
        raise EventSchemaError("envelope too large")
    if check_payload_schema is None:
        check_payload_schema = config.get_bool("EVENT_VALIDATE_SCHEMAS", False)
    if check_payload_schema:
        schema = _schema_for(env["event_type"], env["event_version"])
        if schema:
            import jsonschema
            try:
                jsonschema.validate(env, schema)
            except jsonschema.ValidationError as e:
                raise EventSchemaError("schema violation: " + e.message[:80])
    return env
