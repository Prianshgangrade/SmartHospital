"""End-to-end tests through GATEWAY_URL (marked @pytest.mark.e2e)."""
from __future__ import annotations

import os

import pytest

from tools.shcli import Hospital


@pytest.mark.e2e
def test_E2E_gateway_login_and_doctor_slots():
    if not os.environ.get("GATEWAY_URL"):
        pytest.skip("GATEWAY_URL not set")
    h = Hospital()
    tok = h.login("receptionist1")
    assert tok
    r = h.call("receptionist1", "GET", "doctor_staff", "/v1/doctors")
    assert r.status_code == 200 and r.json()["items"]
