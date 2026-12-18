"""All sh.* instruments (07 section 2.3). Safe with no exporter; never raises on bad dims (drops + logs)."""
from __future__ import annotations

import threading
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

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


def register_gauge(
    name: str,
    callback: Callable[[], Iterable[tuple[float, dict[str, str]]]],
    *,
    replace: bool = False,
) -> None:
    spec = METRICS.get(name)
    if spec is None or spec.kind != "gauge" or (name in _gauges and not replace):
        return
    already = name in _gauges
    _gauges[name] = callback
    if already:
        return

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


_HTTP_TOTALS: dict[tuple[str, str, str], int] = {}
_HTTP_HIST: dict[tuple[str, str], list[float]] = {}
_DB_TOTALS: dict[tuple[str, str], int] = {}
_DB_HIST: dict[tuple[str,], list[float]] = {}
_DEP_TOTALS: dict[tuple[str, str, str], int] = {}
_DEP_HIST: dict[tuple[str, str], list[float]] = {}
_CB_OPEN_TOTALS: dict[tuple[str, str], int] = {}
_RAG_TOTALS: dict[tuple[str, str, str], int] = {}
_RAG_HIST: dict[tuple[str, str], list[float]] = {}
_HIST_BUCKETS = (50.0, 100.0, 250.0, 500.0, 800.0, 1500.0, 5000.0, 15000.0, 60000.0)


def _record_hist_locked(store: dict[Any, list[float]], key: tuple[Any, ...], value: float) -> None:
    vec = store.get(key)
    if vec is None:
        vec = [0.0] * (len(_HIST_BUCKETS) + 3)  # buckets..., +Inf, sum, count
        store[key] = vec
    v = max(0.0, float(value))
    for i, bound in enumerate(_HIST_BUCKETS):
        if v <= bound:
            vec[i] += 1.0
    vec[len(_HIST_BUCKETS)] += 1.0
    vec[len(_HIST_BUCKETS) + 1] += v
    vec[len(_HIST_BUCKETS) + 2] += 1.0


def record_http_request(method: str, status: int, duration_ms: float, service: str | None = None) -> None:
    from common import config
    svc = service or config.service_name()
    sclass = f"{int(status) // 100}xx"
    with _lock:
        k = (svc, method.upper(), sclass)
        _HTTP_TOTALS[k] = _HTTP_TOTALS.get(k, 0) + 1
        _record_hist_locked(_HTTP_HIST, (svc, method.upper()), duration_ms)


def record_db_query(duration_ms: float, service: str | None = None, *, ok: bool = True) -> None:
    from common import config
    svc = service or config.service_name()
    outcome = "ok" if ok else "error"
    with _lock:
        _DB_TOTALS[(svc, outcome)] = _DB_TOTALS.get((svc, outcome), 0) + 1
        _record_hist_locked(_DB_HIST, (svc,), duration_ms)


def record_dependency_call(target: str, status_code: int | None, *, ok: bool, duration_ms: float,
                           service: str | None = None) -> None:
    from common import config
    svc = service or config.service_name()
    outcome = "ok" if ok else (f"{int(status_code) // 100}xx" if status_code else "error")
    with _lock:
        _DEP_TOTALS[(svc, target, outcome)] = _DEP_TOTALS.get((svc, target, outcome), 0) + 1
        _record_hist_locked(_DEP_HIST, (svc, target), duration_ms)


def record_circuit_open(target: str, service: str | None = None) -> None:
    from common import config
    svc = service or config.service_name()
    with _lock:
        _CB_OPEN_TOTALS[(svc, target)] = _CB_OPEN_TOTALS.get((svc, target), 0) + 1


def record_rag_query(agent: str, *, empty: bool, latency_ms: float, service: str | None = None) -> None:
    from common import config
    svc = service or config.service_name()
    res = "empty" if empty else "hit"
    with _lock:
        _RAG_TOTALS[(svc, agent, res)] = _RAG_TOTALS.get((svc, agent, res), 0) + 1
        _record_hist_locked(_RAG_HIST, (svc, agent), latency_ms)


def _prom_name(name: str) -> str:
    return name.replace(".", "_")


def _fmt_labels(items: Iterable[tuple[str, str]]) -> str:
    parts = [f'{k}="{str(v).replace(chr(34), "")}"' for k, v in items if v is not None]
    return "{" + ",".join(parts) + "}" if parts else ""


def _emit_hist_block(lines: list[str], metric: str, help_text: str, label_names: tuple[str, ...],
                     data: dict[Any, list[float]]) -> None:
    if not data:
        return
    lines += [f"# HELP {metric} {help_text}", f"# TYPE {metric} histogram"]
    for key, vec in sorted(data.items()):
        base_dims = list(zip(label_names, key))
        for i, b in enumerate(_HIST_BUCKETS):
            lines.append(f"{metric}_bucket{_fmt_labels([*base_dims, ('le', str(int(b)))])} {int(vec[i])}")
        lines.append(f"{metric}_bucket{_fmt_labels([*base_dims, ('le', '+Inf')])} {int(vec[len(_HIST_BUCKETS)])}")
        lines.append(f"{metric}_sum{_fmt_labels(base_dims)} {vec[len(_HIST_BUCKETS) + 1]}")
        lines.append(f"{metric}_count{_fmt_labels(base_dims)} {int(vec[len(_HIST_BUCKETS) + 2])}")


def render_prometheus(service_name: str | None = None) -> str:
    from common import config
    svc = service_name or config.service_name()
    lines: list[str] = [
        "# HELP sh_process_up Smart Hospital service up indicator.",
        "# TYPE sh_process_up gauge",
        f'sh_process_up{{service="{svc}"}} 1',
    ]
    with _lock:
        http_totals = dict(_HTTP_TOTALS)
        http_hist = {k: list(v) for k, v in _HTTP_HIST.items()}
        db_totals = dict(_DB_TOTALS)
        db_hist = {k: list(v) for k, v in _DB_HIST.items()}
        dep_totals = dict(_DEP_TOTALS)
        dep_hist = {k: list(v) for k, v in _DEP_HIST.items()}
        cb_totals = dict(_CB_OPEN_TOTALS)
        rag_totals = dict(_RAG_TOTALS)
        rag_hist = {k: list(v) for k, v in _RAG_HIST.items()}
        totals = dict(_TOTALS)
        obs = {k: list(v) for k, v in _OBS.items()}
        gauges = dict(_gauges)

    if http_totals:
        lines += ["# HELP sh_http_requests_total HTTP requests handled.", "# TYPE sh_http_requests_total counter"]
        for (s, m, sc), val in sorted(http_totals.items()):
            lines.append(f"sh_http_requests_total{_fmt_labels([('service', s), ('method', m), ('status_class', sc)])} {val}")
    _emit_hist_block(lines, "sh_http_request_duration_ms", "HTTP request latency in ms.", ("service", "method"), http_hist)

    if db_totals:
        lines += ["# HELP sh_db_queries_total Database queries executed.", "# TYPE sh_db_queries_total counter"]
        for (s, out), val in sorted(db_totals.items()):
            lines.append(f"sh_db_queries_total{_fmt_labels([('service', s), ('outcome', out)])} {val}")
    _emit_hist_block(lines, "sh_db_query_duration_ms", "Database query duration in ms.", ("service",), db_hist)

    if dep_totals:
        lines += ["# HELP sh_dependency_requests_total Outbound HTTP dependency requests.", "# TYPE sh_dependency_requests_total counter"]
        for (s, tgt, out), val in sorted(dep_totals.items()):
            lines.append(f"sh_dependency_requests_total{_fmt_labels([('service', s), ('target', tgt), ('outcome', out)])} {val}")
    _emit_hist_block(lines, "sh_dependency_duration_ms", "Outbound HTTP dependency duration in ms.", ("service", "target"), dep_hist)

    if cb_totals:
        lines += ["# HELP sh_circuit_breaker_open_total Circuit breaker trips.", "# TYPE sh_circuit_breaker_open_total counter"]
        for (s, tgt), val in sorted(cb_totals.items()):
            lines.append(f"sh_circuit_breaker_open_total{_fmt_labels([('service', s), ('target', tgt)])} {val}")

    if rag_totals:
        lines += ["# HELP sh_rag_queries_total RAG retrieval requests.", "# TYPE sh_rag_queries_total counter"]
        for (s, ag, res), val in sorted(rag_totals.items()):
            lines.append(f"sh_rag_queries_total{_fmt_labels([('service', s), ('agent', ag), ('result', res)])} {val}")
    _emit_hist_block(lines, "sh_rag_duration_ms", "RAG retrieval duration in ms.", ("service", "agent"), rag_hist)

    emitted_headers: set[str] = set()
    for (name, dims), val in sorted(totals.items()):
        p = _prom_name(name) + "_total"
        if p not in emitted_headers:
            lines += [f"# TYPE {p} counter"]
            emitted_headers.add(p)
        lines.append(f"{p}{_fmt_labels([('service', svc), *[d for d in dims if d[0] != 'service']])} {val}")

    for (name, dims), vals in sorted(obs.items()):
        p = _prom_name(name)
        if p not in emitted_headers:
            lines += [f"# TYPE {p} histogram"]
            emitted_headers.add(p)
        base_dims = [("service", svc), *[d for d in dims if d[0] != "service"]]
        for b in _HIST_BUCKETS:
            cnt = sum(1 for x in vals if x <= b)
            lines.append(f"{p}_bucket{_fmt_labels([*base_dims, ('le', str(int(b)))])} {cnt}")
        lines.append(f"{p}_bucket{_fmt_labels([*base_dims, ('le', '+Inf')])} {len(vals)}")
        lines.append(f"{p}_sum{_fmt_labels(base_dims)} {sum(vals)}")
        lines.append(f"{p}_count{_fmt_labels(base_dims)} {len(vals)}")

    for name, cb in sorted(gauges.items()):
        p = _prom_name(name)
        if p not in emitted_headers:
            lines += [f"# TYPE {p} gauge"]
            emitted_headers.add(p)
        try:
            for val, d in cb():
                lines.append(f"{p}{_fmt_labels([('service', svc), *sorted(d.items())])} {val}")
        except Exception:  # noqa: S110
            pass

    return "\n".join(lines) + "\n"
