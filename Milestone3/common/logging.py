"""JSON structured logs (07 section 4/13.2). Forbidden fields are dropped."""
from __future__ import annotations

import contextlib
import json
import logging as _logging
import re
import sys
import traceback
import uuid
from collections.abc import Iterator
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any

from common import config

FORBIDDEN_KEYS = frozenset(
    "name first_name last_name full_name phone mobile email address insurance_id policy_no note notes text "
    "message_text prompt response content value result_value dob password secret token authorization "
    "patient_id".split()
)
ALLOWED_FIELDS = frozenset(
    "ts level service event trace_id correlation_id patient_ref user_role operation duration_ms status "
    "error_code exception audit event_type event_id topic subscription attempt delivery_count agent run_id "
    "task_id tool rule dropped_fields after_hours deployment tokens_in tokens_out kind target via action outcome "
    "reason resource_type resource_id appointment_id encounter_id order_id result_id alert_id admission_id "
    "invoice_id notification_id department channel count actor_role source_ip".split()
)

correlation_id_var: ContextVar[str | None] = ContextVar("correlation_id", default=None)
patient_ref_var: ContextVar[str | None] = ContextVar("patient_ref", default=None)
user_role_var: ContextVar[str | None] = ContextVar("user_role", default=None)
operation_var: ContextVar[str | None] = ContextVar("operation", default=None)

_CID_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
_PHONE = re.compile(r"\+?\d[\d\s-]{8,}\d")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_BEARER = re.compile(r"Bearer\s+[A-Za-z0-9._-]+")
_SERVICE = "unknown-service"
_BOOT_CID = "c-boot" + uuid.uuid4().hex[:8]


def new_correlation_id() -> str:
    return "c-" + uuid.uuid4().hex[:12]


def set_correlation_id(value: str | None):
    if not value or not _CID_RE.match(value):
        value = new_correlation_id()
    return correlation_id_var.set(value)


def get_correlation_id() -> str:
    return correlation_id_var.get() or _BOOT_CID


def scrub(text: str) -> str:
    text = _BEARER.sub("Bearer [redacted]", text)
    text = _EMAIL.sub("[email]", text)
    return _PHONE.sub("[phone]", text)


def is_forbidden(key: str) -> bool:
    k = key.lower()
    return k in FORBIDDEN_KEYS or any(k.endswith("_" + f) for f in FORBIDDEN_KEYS)


def clean_fields(fields: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    kept: dict[str, Any] = {}
    dropped: list[str] = []
    for k, v in fields.items():
        if v is None:
            continue
        if is_forbidden(k) or k not in ALLOWED_FIELDS:
            dropped.append(k)
        else:
            kept[k] = v
    return kept, dropped


@contextlib.contextmanager
def bind(**fields: Any) -> Iterator[None]:
    toks = []
    for k, v in fields.items():
        var = {"patient_ref": patient_ref_var, "user_role": user_role_var, "operation": operation_var,
               "correlation_id": correlation_id_var}.get(k)
        if var is not None:
            toks.append((var, var.set(v)))
    try:
        yield
    finally:
        for var, t in reversed(toks):
            var.reset(t)


class JsonFormatter(_logging.Formatter):
    def format(self, record: _logging.LogRecord) -> str:
        fields = getattr(record, "sh_fields", None)
        if fields is None:  # foreign log record (uvicorn etc.)
            fields = {"event": record.getMessage()[:200]}
        try:
            from common.telemetry import current_trace_id
            trace_id = current_trace_id()
        except Exception:
            trace_id = "0" * 32
        rec: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, UTC).strftime("%Y-%m-%dT%H:%M:%S.")
            + f"{int(record.msecs):03d}Z",
            "level": record.levelname if record.levelname != "WARN" else "WARNING",
            "service": _SERVICE,
            "event": fields.pop("event", record.getMessage()),
            "trace_id": trace_id,
            "correlation_id": get_correlation_id(),
        }
        for var, key in ((patient_ref_var, "patient_ref"), (user_role_var, "user_role"),
                         (operation_var, "operation")):
            if var.get() and key not in fields:
                rec[key] = var.get()
        rec.update(fields)
        return json.dumps(rec, default=str, separators=(",", ":"))


class SHLogger:
    def __init__(self, name: str | None = None):
        self._log = _logging.getLogger("sh." + name if name else "sh")

    def _emit(self, level: int, event: str, **fields: Any) -> None:
        exc = fields.pop("exc", None)
        audit = fields.pop("audit", None)
        kept, dropped = clean_fields(fields)
        kept["event"] = event
        if audit:
            kept["audit"] = True
        if dropped:
            kept["dropped_fields"] = dropped
        if exc is not None:
            kept["exception"] = scrub(
                f"{type(exc).__name__}: {str(exc)[:200]}" + "".join(
                    f" | {f.filename.split('/')[-1].split(chr(92))[-1]}:{f.lineno}:{f.name}"
                    for f in traceback.extract_tb(exc.__traceback__)[-3:]
                )
            )
        self._log.log(level, event, extra={"sh_fields": kept})

    def debug(self, event: str, **f: Any) -> None: self._emit(_logging.DEBUG, event, **f)
    def info(self, event: str, **f: Any) -> None: self._emit(_logging.INFO, event, **f)
    def warning(self, event: str, **f: Any) -> None: self._emit(_logging.WARNING, event, **f)
    def error(self, event: str, **f: Any) -> None: self._emit(_logging.ERROR, event, **f)
    def critical(self, event: str, **f: Any) -> None: self._emit(_logging.CRITICAL, event, **f)

    def audit(self, event: str, **f: Any) -> None:
        self._emit(_logging.INFO, event, audit=True, **f)


def setup_logging(service_name: str, level: str | None = None) -> None:
    global _SERVICE
    _SERVICE = service_name
    config.set_service_name(service_name)
    root = _logging.getLogger("sh")
    root.setLevel((level or config.get("LOG_LEVEL", "INFO")).upper())
    root.propagate = False
    for h in list(root.handlers):
        if getattr(h, "_sh", False):
            root.removeHandler(h)
    h = _logging.StreamHandler(sys.stdout)
    h.setFormatter(JsonFormatter())
    h._sh = True  # type: ignore[attr-defined]
    root.addHandler(h)


def get_logger(name: str | None = None) -> SHLogger:
    return SHLogger(name)


def log_event(level: str, event: str, **fields: Any) -> None:
    getattr(get_logger(), level.lower())(event, **fields)
