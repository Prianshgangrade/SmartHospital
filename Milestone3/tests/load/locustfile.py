"""Locust load test for Smart Hospital Platform booking & check-in flows (TST-008)."""
from __future__ import annotations

import os
import uuid

try:
    from locust import HttpUser, between, task
except ImportError:  # allow importing without locust installed in CI unit test venv
    class HttpUser:  # type: ignore[no-redef]
        pass

    def between(_a, _b):  # type: ignore[no-redef]
        return None

    def task(fn):  # type: ignore[no-redef]
        return fn


API = os.environ.get("API_PREFIX", "")  # e.g. /api when going through the web portal proxy (:8080)


class HospitalUser(HttpUser):
    wait_time = between(0.5, 1.5)

    def on_start(self):
        pwd = os.environ.get("SEED_PASSWORD", "Local-Dev-Passw0rd!")
        r = self.client.post(f"{API}/identity/v1/auth/login", json={"username": "receptionist1", "password": pwd})
        self.token = r.json()["access_token"] if r.status_code == 200 else ""
        self.headers = {"Authorization": f"Bearer {self.token}"}

    @task(3)
    def search_slots(self):
        self.client.get(f"{API}/appointment/v1/appointments/slots", params={"department": "DERM"}, headers=self.headers)

    @task(1)
    def book_slot(self):
        r = self.client.get(f"{API}/appointment/v1/appointments/slots", params={"department": "DERM"}, headers=self.headers)
        items = r.json().get("items", []) if r.status_code == 200 else []
        if items:
            self.client.post(
                f"{API}/appointment/v1/appointments",
                json={"patient_id": "P-1026", "slot_id": items[0]["slot_id"], "reason": "load_test"},
                headers={**self.headers, "Idempotency-Key": str(uuid.uuid4())},
            )
