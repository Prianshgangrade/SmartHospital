"""Sync REST facade used by the orchestrator: consent check (pt6), encounter lookup (em2), execute step (em23, lb7, ph3,
bl14), notifications (nt1). The bearer is always the token handed in (user JWT, approver JWT or service token)."""
from __future__ import annotations

import uuid
from typing import Any

import httpx

from common import config
from common.errors import AppError, DepTimeoutError, DepUnavailableError

PORTS = {"PATIENT": 8102, "EMR": 8105, "LAB": 8106, "PHARMACY": 8107, "BILLING": 8108, "NOTIFICATION": 8110}


class Rest:
    def __init__(self, urls: dict[str, str] | None = None, transport: Any = None, timeout: float | None = None):
        self.urls = urls or {}
        self.transport = transport
        self.timeout = timeout or config.get_float("HTTP_TIMEOUT_SEC", 5)

    def base(self, key: str) -> str:
        return (self.urls.get(key) or config.get(f"{key}_URL") or f"http://localhost:{PORTS[key]}").rstrip("/")

    def request(self, method: str, key: str, path: str, token: str | None, *, json: dict | None = None,
                params: dict | None = None, idem: str | None = None, extra: dict | None = None) -> dict:
        h = {"X-Via-Agent": "orchestrator", "X-Correlation-Id": (extra or {}).get("X-Correlation-Id", "c-orchestrator")}
        if token:
            h["Authorization"] = f"Bearer {token}"
        if idem:
            h["Idempotency-Key"] = idem if len(idem) <= 64 else str(uuid.uuid5(uuid.NAMESPACE_URL, idem))
        h.update(extra or {})
        try:
            with httpx.Client(transport=self.transport, timeout=self.timeout) as c:
                r = c.request(method, self.base(key) + path, json=json, params=params, headers=h)
        except httpx.TimeoutException as e:
            raise DepTimeoutError("backing service timed out") from e
        except httpx.HTTPError as e:
            raise DepUnavailableError("backing service unreachable") from e
        if r.status_code >= 400:
            err: dict = {}
            try:
                err = (r.json() or {}).get("error") or {}
            except ValueError:
                pass
            raise AppError(err.get("message") or "backing service error",
                           err.get("details") if isinstance(err.get("details"), (dict, list)) else None,
                           code=err.get("code") or ("DEP_UNAVAILABLE" if r.status_code >= 500 else "INTERNAL_ERROR"),
                           status=r.status_code)
        try:
            return r.json() if r.content else {}
        except ValueError:
            return {}

    # ---- helpers
    def ai_consent(self, patient_id: str, token: str | None) -> bool | None:
        """True/False from pt6; None when the patient service cannot be reached (caller decides)."""
        try:
            d = self.request("GET", "PATIENT", f"/v1/patients/{patient_id}/consent", token)
        except AppError as e:
            if e.code in ("DEP_UNAVAILABLE", "DEP_TIMEOUT"):
                return None
            if e.code == "NOT_FOUND":
                return True
            return None
        v = d.get("ai_assistance")
        return True if v is None else bool(v)

    def encounter_for_admission(self, admission_id: str, token: str | None) -> str | None:
        d = self.request("GET", "EMR", "/v1/encounters", token, params={"admission_id": admission_id})
        items = d.get("items", []) if isinstance(d, dict) else d
        for e in items:
            if e.get("type") in (None, "ipd"):
                return e.get("encounter_id")
        return None

    def notify(self, token: str | None, body: dict, key: str) -> dict:
        return self.request("POST", "NOTIFICATION", "/v1/notifications", token, json=body, idem=key)


def service_token(scopes: list[str]) -> str | None:
    try:
        from common import auth
        return auth.issue_token("service", "orchestrator", scope=scopes)
    except Exception:  # noqa: BLE001
        return None
