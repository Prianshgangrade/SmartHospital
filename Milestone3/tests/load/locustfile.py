"""Locust load test for Smart Hospital Platform booking & check-in flows (TST-008)."""
from __future__ import annotations

import os
import random
import uuid
from datetime import date, timedelta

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


DEPT = os.environ.get("LOAD_DEPT", "DEP-0002")  # Dermatology (data/fixtures.json DEPT_DERM)


def slot_params() -> dict:
    today = date.today()
    return {"department_id": DEPT, "from": today.isoformat(), "to": (today + timedelta(days=7)).isoformat(), "limit": 20}


class HospitalUser(HttpUser):
    wait_time = between(0.5, 1.5)

    def on_start(self):
        pwd = os.environ.get("SEED_PASSWORD", "Local-Dev-Passw0rd!")
        r = self.client.post(f"{API}/identity/v1/auth/login", json={"username": "receptionist1", "password": pwd})
        self.token = r.json()["access_token"] if r.status_code == 200 else ""
        self.headers = {"Authorization": f"Bearer {self.token}"}

    @task(3)
    def search_slots(self):
        self.client.get(f"{API}/appointment/v1/appointments/slots", params=slot_params(), headers=self.headers, name="GET slots")

    @task(1)
    def book_slot(self):
        r = self.client.get(f"{API}/appointment/v1/appointments/slots", params=slot_params(), headers=self.headers, name="GET slots")
        items = r.json().get("items", []) if r.status_code == 200 else []
        if items:
            # 409 = slot already taken by another virtual user: the double-booking guard working, not a failure
            with self.client.post(
                f"{API}/appointment/v1/appointments",
                json={"patient_id": "P-1026", "slot_id": random.choice(items)["slot_id"], "reason": "load_test"},
                headers={**self.headers, "Idempotency-Key": str(uuid.uuid4())},
                name="POST book",
                catch_response=True,
            ) as resp:
                if resp.status_code in (201, 409):
                    resp.success()
