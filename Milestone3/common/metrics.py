"""All sh.* instruments (07 section 2.3). Safe with no exporter; never raises on bad dims (drops + logs)."""
from __future__ import annotations

import threading
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

from opentelemetry import metrics as otel_metrics

from common import logging as shlog

_SVC_DIMS = None  # free-form (validated by key only)


@dataclass(frozen=True)
class MetricSpec:
    name: str
    kind: str  # counter | histogram | gauge
    unit: str
    dims: tuple = field(default_factory=tuple)


def _s(name, kind, unit, *dims):
    return MetricSpec(name, kind, unit, tuple(dims))


_SPECS = [
    _s("sh.appointments.booked", "counter", "1", "channel", "department"),
    _s("sh.appointments.noshow", "counter", "1", "department"),
    _s("sh.opd.wait_ms", "histogram", "ms", "department"),
    _s("sh.lab.turnaround_ms", "histogram", "ms", "test_group"),
    _s("sh.lab.critical_alerts", "counter", "1", "status"),
    _s("sh.prescriptions.issued", "counter", "1"),
    _s("sh.pharmacy.stock_low", "counter", "1", "category"),
    _s("sh.beds.occupancy_ratio", "gauge", "1", "ward"),
    _s("sh.invoices.generated", "counter", "1", "type"),
    _s("sh.events.published", "counter", "1", "event_type", "service"),
    _s("sh.events.consumed", "counter", "1", "event_type", "service"),
    _s("sh.events.dead_lettered", "counter", "1", "event_type", "service"),
    _s("sh.events.latency_ms", "histogram", "ms", "event_type"),
    _s("sh.agent.runs", "counter", "1", "agent", "status"),
    _s("sh.agent.duration_ms", "histogram", "ms", "agent"),
    _s("sh.agent.guardrail_blocks", "counter", "1", "agent", "rule"),
    _s("sh.agent.approvals", "counter", "1", "agent", "outcome"),
    _s("sh.agent.approval_wait_ms", "histogram", "ms", "agent"),
    _s("sh.llm.tokens", "counter", "1", "deployment", "kind", "agent"),
    _s("sh.llm.errors", "counter", "1", "code"),
    _s("sh.auth.failures", "counter", "1", "reason", "service"),
    _s("sh.outbox.pending", "gauge", "1", "service"),
    _s("sh.outbox.oldest_age_s", "gauge", "s", "service"),
    _s("sh.events.duplicates", "counter", "1", "event_type", "service"),
    _s("sh.events.oldest_age_s", "gauge", "s", "topic", "subscription"),
    _s("sh.failed_work.open", "gauge", "1", "service", "kind"),
    _s("sh.agent.approvals_pending", "gauge", "1", "agent"),
    _s("sh.lab.critical_ack_ms", "histogram", "ms"),
]
METRICS: dict[str, MetricSpec] = {m.name: m for m in _SPECS}

# constants: M_APPOINTMENTS_BOOKED = 'sh.appointments.booked' ...
for _m in _SPECS:
    globals()["M_" + _m.name[3:].replace(".", "_").upper()] = _m.name

DIM_VALUES: dict[str, frozenset[str]] = {
    "channel": frozenset({"agent", "portal", "reception"}),
    "test_group": frozenset({"hematology", "biochemistry", "lipids", "thyroid", "coagulation", "other", "mixed"}),
    "status": None,  # type: ignore[dict-item]
    "category": frozenset({"analgesic", "antibiotic", "cardiovascular", "antidiabetic", "gastrointestinal",
                           "respiratory", "other"}),
    "ward": frozenset({"general", "icu", "paediatric", "maternity", "emergency", "private"}),
    "type": frozenset({"opd", "ipd"}),
    "outcome": frozenset({"approved", "rejected", "expired"}),
    "reason": frozenset({"invalid_token", "expired_token", "forbidden_role", "forbidden_scope", "bad_credentials",
                         "missing_gateway_key"}),
    "rule": frozenset({"red_flag", "diagnosis_language", "pii_leak", "injection", "tool_not_allowed", "role_denied",
                       "confirmation_missing", "ungrounded", "token_budget", "scope_violation", "role_not_allowed",
                       "rate_limit", "missing_confirmation", "treatment_advice"}),
}
DIM_VALUES = {k: v for k, v in DIM_VALUES.items() if v is not None}

_lock = threading.Lock()
_TOTALS: dict[tuple, float] = {}
_OBS: dict[tuple, list[float]] = {}
_instr: dict[str, object] = {}
_gauges: dict[str, Callable] = {}


def _check(name: str, dims: dict) -> bool:
    spec = METRICS.get(name)
    if spec is None:
        shlog.get_logger("metrics").warning("metric.rejected", status="unknown_metric")
        return False
    for k, v in dims.items():
        if k not in spec.dims:
            shlog.get_logger("metrics").warning("metric.rejected", status="bad_dim")
            return False
        allowed = DIM_VALUES.get(k)
        if allowed is not None and str(v) not in allowed and not (spec.name == "sh.lab.critical_alerts"):
            shlog.get_logger("metrics").warning("metric.rejected", status="bad_dim_value")
            return False
    return True


def _instrument(spec: MetricSpec):
    ins = _instr.get(spec.name)
    if ins is None:
        meter = otel_metrics.get_meter("smarthospital")
        if spec.kind == "counter":
            ins = meter.create_counter(spec.name, unit=spec.unit)
        elif spec.kind == "histogram":
            ins = meter.create_histogram(spec.name, unit=spec.unit)
        else:
            return None
        _instr[spec.name] = ins
    return ins


def add(name: str, value: float = 1, **dims: str) -> None:
    if not _check(name, dims):
        return
    key = (name, tuple(sorted((k, str(v)) for k, v in dims.items())))
    with _lock:
        _TOTALS[key] = _TOTALS.get(key, 0) + value
    try:
        _instrument(METRICS[name]).add(value, {k: str(v) for k, v in dims.items()})  # type: ignore[union-attr]
    except Exception:
        pass


def observe(name: str, value: float, **dims: str) -> None:
    if not _check(name, dims):
        return
    key = (name, tuple(sorted((k, str(v)) for k, v in dims.items())))
    with _lock:
        _OBS.setdefault(key, []).append(value)
    try:
        _instrument(METRICS[name]).record(value, {k: str(v) for k, v in dims.items()})  # type: ignore[union-attr]
    except Exception:
        pass


def register_gauge(name: str, callback: Callable[[], Iterable[tuple[float, dict[str, str]]]]) -> None:
    spec = METRICS.get(name)
    if spec is None or spec.kind != "gauge" or name in _gauges:
        return
    _gauges[name] = callback

    def _cb(options):  # pragma: no cover - exporter path
        from opentelemetry.metrics import Observation
        try:
            return [Observation(v, d) for v, d in callback()]
        except Exception:
            return []
    try:
        otel_metrics.get_meter("smarthospital").create_observable_gauge(name, callbacks=[_cb], unit=spec.unit)
    except Exception:
        pass


def channel_for(appointment_channel: str) -> str:
    return {"patient": "portal", "reception": "reception", "agent": "agent", "portal": "portal"}.get(
        appointment_channel, "portal")


def get_total(name: str, **dims: str) -> float:
    """Test helper: sum of counter values whose dims include the given dims."""
    want = {(k, str(v)) for k, v in dims.items()}
    with _lock:
        return sum(v for (n, d), v in _TOTALS.items() if n == name and want <= set(d))


def get_observations(name: str, **dims: str) -> list[float]:
    want = {(k, str(v)) for k, v in dims.items()}
    with _lock:
        return [x for (n, d), xs in _OBS.items() if n == name and want <= set(d) for x in xs]


def reset_totals() -> None:
    with _lock:
        _TOTALS.clear()
        _OBS.clear()


# convenience recorders
def record_booking(channel: str, department: str) -> None:
    add("sh.appointments.booked", 1, channel=channel_for(channel), department=department)


def record_noshow(department: str) -> None:
    add("sh.appointments.noshow", 1, department=department)


def record_opd_wait(department: str, wait_ms: float) -> None:
    observe("sh.opd.wait_ms", wait_ms, department=department)


def record_auth_failure(reason: str, service: str | None = None) -> None:
    from common import config
    add("sh.auth.failures", 1, reason=reason, service=service or config.service_name())
