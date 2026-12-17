"""ServiceClient: httpx with timeout, retry/backoff (idempotent calls), circuit breaker, header forwarding."""
from __future__ import annotations

import time
from typing import Any

import httpx

from common import auth, config, metrics
from common import logging as shlog
from common.errors import AppError, DepTimeoutError, DepUnavailableError
from common.telemetry import inject_headers


class ServiceClient:
    """c = ServiceClient('http://localhost:8102', name='patient-service', scopes=['patient:contact:read'])
    c.get('/v1/patients/P1') -> parsed JSON (dict/list/None for 204). Raises AppError subclasses carrying the
    downstream error code (4xx) or DepUnavailableError/DepTimeoutError (5xx/network). Use .request() for the raw Response."""

    def __init__(self, base_url: str, name: str = "downstream", timeout: float | None = None,
                 retries: int | None = None, cb_threshold: int | None = None, cb_reset: float | None = None,
                 scopes: list[str] | None = None, transport: Any = None, agent_name: str | None = None):
        self.base_url = base_url.rstrip("/")
        self.name = name
        self.timeout = timeout or config.get_float("HTTP_TIMEOUT_SEC", 5)
        self.retries = retries if retries is not None else config.get_int("HTTP_RETRIES", 2)
        self.cb_threshold = cb_threshold or config.get_int("CB_FAILURE_THRESHOLD", 5)
        self.cb_reset = cb_reset or config.get_float("CB_RESET_SEC", 30)
        self.scopes = scopes or []
        self.agent_name = agent_name
        self._client = httpx.Client(base_url=self.base_url, timeout=self.timeout, transport=transport)
        self._fails = 0
        self._opened_at = 0.0

    def _headers(self, token: str | None, extra: dict | None) -> dict:
        h: dict[str, str] = {}
        tok = token or auth.current_token_var.get()
        if not tok:  # no user token in context: local service token (needs the local private key)
            try:
                tok = auth.issue_token("service", config.service_name(), scope=self.scopes)
            except Exception:
                tok = None
        if tok:
            h["Authorization"] = f"Bearer {tok}"
        gk = config.get("GATEWAY_KEY") or config.get("GATEWAY_SHARED_KEY")
        if gk and config.get_bool("ENFORCE_GATEWAY_KEY", False):
            h["X-Gateway-Key"] = gk
        if self.agent_name:
            h["X-Agent-Name"] = self.agent_name
        inject_headers(h)
        h.update(extra or {})
        return h

    def _check_circuit(self) -> None:
        if self._fails >= self.cb_threshold:
            if time.time() - self._opened_at < self.cb_reset:
                metrics.record_circuit_open(self.name)
                shlog.get_logger("http").warning("circuit.open", status="open")
                raise DepUnavailableError(f"{self.name} circuit open")
            self._fails = self.cb_threshold - 1  # half-open: one probe

    def _fail(self) -> None:
        self._fails += 1
        if self._fails >= self.cb_threshold:
            self._opened_at = time.time()
            metrics.record_circuit_open(self.name)

    def request(self, method: str, path: str, *, json: Any = None, params: dict | None = None,
                headers: dict | None = None, token: str | None = None, idempotent: bool | None = None) -> httpx.Response:
        self._check_circuit()
        hdrs = self._headers(token, headers)
        can_retry = idempotent if idempotent is not None else (
            method.upper() in ("GET", "HEAD", "PUT", "DELETE") or "Idempotency-Key" in hdrs)
        attempts = 1 + (self.retries if can_retry else 0)
        last: Exception | None = None
        for i in range(attempts):
            t0 = time.perf_counter()
            try:
                r = self._client.request(method, path, json=json, params=params, headers=hdrs)
            except httpx.TimeoutException:
                metrics.record_dependency_call(self.name, None, ok=False, duration_ms=(time.perf_counter() - t0) * 1000.0)
                last = DepTimeoutError(f"{self.name} timeout")
            except httpx.TransportError:
                metrics.record_dependency_call(self.name, None, ok=False, duration_ms=(time.perf_counter() - t0) * 1000.0)
                last = DepUnavailableError(f"{self.name} unreachable")
            else:
                dur = (time.perf_counter() - t0) * 1000.0
                if r.status_code in (502, 503, 504) and i < attempts - 1:
                    metrics.record_dependency_call(self.name, r.status_code, ok=False, duration_ms=dur)
                    last = DepUnavailableError(f"{self.name} unavailable")
                else:
                    if r.status_code >= 500:
                        metrics.record_dependency_call(self.name, r.status_code, ok=False, duration_ms=dur)
                        self._fail()
                        if r.status_code == 504:
                            raise DepTimeoutError(f"{self.name} timeout")
                        raise DepUnavailableError(f"{self.name} unavailable")
                    metrics.record_dependency_call(self.name, r.status_code, ok=True, duration_ms=dur)
                    self._fails = 0
                    return r
            if i < attempts - 1:
                time.sleep(0.2 * (2 ** i))
        self._fail()
        raise last  # type: ignore[misc]

    def _data(self, r: httpx.Response) -> Any:
        if r.status_code >= 400:
            try:
                e = r.json()["error"]
                raise AppError(e.get("message", ""), e.get("details"), code=e.get("code"), status=r.status_code)
            except (KeyError, ValueError, TypeError):
                raise AppError("downstream error", code="INTERNAL_ERROR", status=r.status_code)
        if r.status_code == 204 or not r.content:
            return None
        return r.json()

    def get(self, path: str, **kw: Any) -> Any: return self._data(self.request("GET", path, **kw))
    def post(self, path: str, **kw: Any) -> Any: return self._data(self.request("POST", path, **kw))
    def put(self, path: str, **kw: Any) -> Any: return self._data(self.request("PUT", path, **kw))
    def patch(self, path: str, **kw: Any) -> Any: return self._data(self.request("PATCH", path, **kw))
    def delete(self, path: str, **kw: Any) -> Any: return self._data(self.request("DELETE", path, **kw))

    def close(self) -> None:
        self._client.close()
