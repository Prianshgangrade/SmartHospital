"""Post-deploy gateway smoke checks (01 section 6.3 stage 10: pytest -m e2e -k smoke)."""
from __future__ import annotations

import os

import httpx
import pytest


@pytest.mark.e2e
def test_e2e_smoke_gateway_login_and_catalog():
    gw = os.environ.get("GATEWAY_URL")
    pw = os.environ.get("SEED_PASSWORD")
    if not gw:
        pytest.skip("GATEWAY_URL not set")

    base = gw.rstrip("/")
    oid = httpx.get(f"{base}/identity/.well-known/openid-configuration", timeout=10)
    assert oid.status_code == 200 and "jwks_uri" in oid.json()

    if not pw:
        pytest.skip("SEED_PASSWORD not set for smoke login")
    tok_resp = httpx.post(
        f"{base}/identity/v1/auth/login",
        json={"username": "receptionist1", "password": pw},
        timeout=10,
    )
    assert tok_resp.status_code == 200
    token = tok_resp.json()["access_token"]
    hdr = {"Authorization": f"Bearer {token}"}

    docs = httpx.get(f"{base}/doctor-staff/v1/doctors", headers=hdr, timeout=10)
    assert docs.status_code == 200 and docs.json().get("items")

    slots = httpx.get(f"{base}/appointment/v1/appointments/slots", headers=hdr, timeout=10)
    assert slots.status_code == 200
