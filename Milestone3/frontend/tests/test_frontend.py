"""Tests for basic web frontend UI and same-origin API reverse proxy."""
from __future__ import annotations

import json

import httpx
from fastapi.testclient import TestClient

from frontend.app import build_app


def test_frontend_static_pages_and_health():
    app = build_app()
    c = TestClient(app)

    h = c.get("/health")
    assert h.status_code == 200 and h.json() == {"status": "ok", "service": "frontend"}
    r = c.get("/ready")
    assert r.status_code == 200 and r.json()["status"] == "ready"
    svcs = c.get("/api/services")
    assert svcs.status_code == 200 and "orchestrator" in svcs.json()["services"]

    page = c.get("/")
    assert page.status_code == 200 and "CityCare Smart Hospital" in page.text
    assert c.get("/static/app.js").status_code == 200
    assert c.get("/static/styles.css").status_code == 200


def test_frontend_proxy_forwards_headers_and_handles_errors():
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append({
            "method": request.method,
            "url": str(request.url),
            "auth": request.headers.get("authorization"),
            "idem": request.headers.get("idempotency-key"),
        })
        return httpx.Response(
            200,
            content=json.dumps({"ok": True}).encode(),
            headers={"content-type": "application/json", "x-correlation-id": "c-proxy-1"},
        )

    app = build_app(transport=httpx.MockTransport(handler))
    c = TestClient(app)

    miss = c.get("/api/does-not-exist/health")
    assert miss.status_code == 404

    resp = c.post(
        "/api/orchestrator/v1/chat",
        json={"message": "hi"},
        headers={"Authorization": "Bearer test-jwt", "Idempotency-Key": "k-1"},
    )
    assert resp.status_code == 200 and resp.json() == {"ok": True}
    assert resp.headers.get("x-correlation-id") == "c-proxy-1"
    assert len(seen) == 1
    assert seen[0]["url"].endswith("/v1/chat")
    assert seen[0]["auth"] == "Bearer test-jwt"
    assert seen[0]["idem"] == "k-1"
