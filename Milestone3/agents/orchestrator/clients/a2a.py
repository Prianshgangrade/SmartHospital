"""AgentClient for AGENT_MODE=a2a (06 6.3): discovery cache + JSON-RPC 2.0 message/send + retries."""
from __future__ import annotations

import time
import uuid
from typing import Any

import httpx

from agents.base.a2a import AGENT_SPECS
from agents.base.models import AgentRequest, AgentResult
from common import config
from common.errors import DepTimeoutError, DepUnavailableError
from common.telemetry import inject_headers


class A2AClient:
    """Calls remote agent A2A servers (`A2A_<AGENT>_URL`), caching cards for 300s."""

    def __init__(self, urls: dict[str, str] | None = None, transports: dict[str, Any] | None = None,
                 clients: dict[str, Any] | None = None, timeout: float | None = None, retries: int | None = None):
        self.urls = urls or {}
        self.transports = transports or {}
        self.clients = clients or {}
        self.timeout = timeout or config.get_float("A2A_TIMEOUT_SEC", 60.0)
        self.retries = retries if retries is not None else config.get_int("A2A_RETRIES", 1)
        self._cards: dict[str, tuple[float, dict]] = {}

    def url_for(self, agent: str) -> str:
        meta = AGENT_SPECS[agent]
        u = self.urls.get(agent) or config.get(meta["env_url"]) or f"http://localhost:{meta['port']}"
        return u.rstrip("/")

    def _request(self, agent: str, method: str, path: str, **kw: Any) -> httpx.Response:
        if agent in self.clients:
            return self.clients[agent].request(method, path, **kw)
        ckw: dict[str, Any] = {"base_url": self.url_for(agent), "timeout": self.timeout}
        if agent in self.transports:
            ckw["transport"] = self.transports[agent]
        with httpx.Client(**ckw) as c:
            return c.request(method, path, **kw)

    def card(self, agent: str, *, force: bool = False) -> dict:
        ts, cached = self._cards.get(agent, (0.0, {}))
        if cached and not force and (time.time() - ts) < 300:
            return cached
        meta = AGENT_SPECS[agent]
        try:
            r = self._request(agent, "GET", "/.well-known/agent-card.json")
            if r.status_code != 200:
                raise DepUnavailableError(f"card fetch failed for {agent}")
            data = r.json()
        except httpx.TimeoutException as e:
            raise DepTimeoutError(f"card fetch timed out for {agent}") from e
        except httpx.HTTPError as e:
            raise DepUnavailableError(f"agent {agent} unreachable") from e
        if data.get("name") != meta["card_name"]:
            raise DepUnavailableError(f"unexpected card name for {agent}")
        skill_ids = {s.get("id") for s in data.get("skills") or []}
        if not set(meta["skills"]).issubset(skill_ids):
            raise DepUnavailableError(f"card skills incomplete for {agent}")
        self._cards[agent] = (time.time(), data)
        return data

    def available(self, agent: str) -> bool:
        try:
            self.card(agent)
            return True
        except Exception:  # noqa: BLE001
            return False

    def run(self, agent: str, request: AgentRequest, timeout: float | None = None) -> AgentResult:
        self.card(agent)
        payload = {
            "jsonrpc": "2.0",
            "id": uuid.uuid4().hex[:12],
            "method": "message/send",
            "params": {
                "message": {
                    "role": "user",
                    "parts": [{"kind": "data", "data": request.model_dump(mode="json")}],
                }
            },
        }
        headers = inject_headers({"X-Agent-Name": agent, "X-Correlation-Id": request.correlation_id})
        if request.caller.token:
            headers["Authorization"] = f"Bearer {request.caller.token}"
        last_err: Exception | None = None
        for attempt in range(self.retries + 1):
            try:
                req_kw: dict[str, Any] = {"json": payload, "headers": headers}
                if agent not in self.clients:
                    req_kw["timeout"] = timeout or self.timeout
                r = self._request(agent, "POST", "/a2a", **req_kw)
            except httpx.TimeoutException as e:
                last_err = DepTimeoutError(f"agent {agent} timed out")
                last_err.__cause__ = e
            except httpx.HTTPError as e:
                last_err = DepUnavailableError(f"agent {agent} unreachable")
                last_err.__cause__ = e
            else:
                if r.status_code >= 500:
                    last_err = DepUnavailableError(f"agent {agent} error {r.status_code}")
                elif r.status_code >= 400:
                    raise DepUnavailableError(f"agent {agent} rejected call ({r.status_code})")
                else:
                    body = r.json()
                    if "error" in body:
                        raise DepUnavailableError(f"agent {agent} rpc error: {body['error'].get('message')}")
                    arts = (body.get("result") or {}).get("artifacts") or []
                    for a in arts:
                        for p in a.get("parts") or []:
                            if isinstance(p, dict) and isinstance(p.get("data"), dict):
                                return AgentResult.model_validate(p["data"])
                    raise DepUnavailableError(f"agent {agent} missing agent_result artifact")
            if attempt < self.retries:
                time.sleep(0.2)
        raise last_err or DepUnavailableError(f"agent {agent} failed")
