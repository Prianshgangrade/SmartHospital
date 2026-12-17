"""shcli: small console client for the Smart Hospital platform (direct service ports; gateway via GATEWAY_URL).

Examples:
  python -m tools.shcli login receptionist1
  python -m tools.shcli slots DOC_DERM_1
  python -m tools.shcli book patient1 <slot_id>
  python -m tools.shcli call receptionist1 GET appointment /v1/appointments --param patient_id=P-1011
  python -m tools.shcli chat patient1 "I need a skin doctor tomorrow morning"
Password = env SEED_PASSWORD (from .env via common.config) or the local dev default.
"""
from __future__ import annotations

import argparse
import json
import sys
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from common import config  # noqa: E402

PORTS = {"identity": 8101, "patient": 8102, "doctor_staff": 8103, "appointment": 8104, "emr": 8105, "lab": 8106,
         "pharmacy": 8107, "billing": 8108, "bed_ward": 8109, "notification": 8110, "orchestrator": 8300}
PREFIX = {"identity": "identity", "patient": "patient", "doctor_staff": "doctor-staff", "appointment": "appointment",
          "emr": "emr", "lab": "lab", "pharmacy": "pharmacy", "billing": "billing", "bed_ward": "bed-ward",
          "notification": "notification", "orchestrator": "orchestrator"}
DEFAULT_PASSWORD = "Local-Dev-Passw0rd!"


def password() -> str:
    return config.get("SEED_PASSWORD") or config.get("DEMO_PASSWORD") or DEFAULT_PASSWORD


def fixtures() -> dict[str, str]:
    p = ROOT / "data" / "fixtures.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def fx(key: str) -> str:
    return fixtures()[key]


def iso(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class Hospital:
    """Thin httpx client: login as persona, call any service. Tokens cached per username."""

    def __init__(self, timeout: float = 30.0):
        self.http = httpx.Client(timeout=timeout)
        self.tokens: dict[str, str] = {}
        self.gateway = config.get("GATEWAY_URL")

    def url(self, svc: str, path: str) -> str:
        if "/v1/" in path and not path.startswith("/v1"):  # undo Git Bash path mangling (C:/Program Files/Git/v1/..)
            path = path[path.index("/v1/"):]
        if self.gateway:
            return f"{self.gateway.rstrip('/')}/{PREFIX[svc]}{path}"
        return f"http://localhost:{PORTS[svc]}{path}"

    def login(self, username: str) -> str:
        if username not in self.tokens:
            r = self.http.post(self.url("identity", "/v1/auth/login"),
                               json={"username": username, "password": password()})
            r.raise_for_status()
            self.tokens[username] = r.json()["access_token"]
        return self.tokens[username]

    def call(self, who: str | None, method: str, svc: str, path: str, json_body: Any = None,
             params: dict | None = None, idem: bool | str = False, headers: dict | None = None) -> httpx.Response:
        h = dict(headers or {})
        if who:
            h["Authorization"] = "Bearer " + self.login(who)
        if idem:
            h["Idempotency-Key"] = idem if isinstance(idem, str) else str(uuid.uuid4())
        return self.http.request(method.upper(), self.url(svc, path), json=json_body, params=params, headers=h)

    # ---- helpers returning parsed json (raise AssertionError with body on unexpected status)
    def ok(self, r: httpx.Response, *codes: int) -> Any:
        want = codes or (200, 201, 202, 204)
        if r.status_code not in want:
            raise AssertionError(f"{r.request.method} {r.request.url.path} -> {r.status_code} {r.text[:400]}")
        return r.json() if r.content else None

    def free_slots(self, doctor_id: str, days_ahead: int = 1, who: str = "receptionist1") -> list[dict]:
        d = (datetime.now(UTC) + timedelta(days=days_ahead)).date().isoformat()
        r = self.call(who, "GET", "doctor_staff", f"/v1/doctors/{doctor_id}/slots",
                      params={"from": d, "to": d, "page_size": 100})
        if r.status_code != 200:
            r = self.call(who, "GET", "doctor_staff", "/v1/slots",
                          params={"doctor_id": doctor_id, "date": d, "page_size": 100})
        items = self.ok(r)["items"]
        return [s for s in items if str(s.get("status", "free")).lower() == "free"]

    def book(self, who: str, patient_id: str, slot_id: str, reason: str = "checkup", idem: str | None = None):
        return self.call(who, "POST", "appointment", "/v1/appointments",
                         {"patient_id": patient_id, "slot_id": slot_id, "reason": reason}, idem=idem or True)

    def wait_for(self, fn, timeout: float = 30.0, every: float = 1.0):
        import time
        end = time.time() + timeout
        last = None
        while time.time() < end:
            last = fn()
            if last:
                return last
            time.sleep(every)
        return last


def _pp(r: httpx.Response) -> None:
    print(r.status_code, r.reason_phrase)
    try:
        print(json.dumps(r.json(), indent=1)[:6000])
    except ValueError:
        print(r.text[:2000])


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="shcli")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def add(name, *args, **kw):
        p = sub.add_parser(name, **kw)
        for a in args:
            p.add_argument(a) if isinstance(a, str) else p.add_argument(*a[0], **a[1])
        return p

    add("login", "user")
    add("me", "user")
    c = add("call", "user", "method", "service", "path")
    c.add_argument("--json", default=None, help="request body as JSON text")
    c.add_argument("--param", action="append", default=[], help="k=v query parameter")
    c.add_argument("--idem", action="store_true")
    add("slots", "doctor_id", help="free slots tomorrow (fixture key or id)")
    add("book", "user", "slot_id").add_argument("--patient", default=None)
    add("checkin", "appointment_id")
    w = add("walkin", "patient", "doctor")
    w.set_defaults()
    add("encounter", "appointment_id")
    o = add("order-lab", "encounter_id", "tests", help="comma separated test codes")
    o.set_defaults()
    r = add("result", "order_id", "results", help="CODE=value,CODE=value")
    r.add_argument("--sample-type", default="blood")
    p = add("prescribe", "encounter_id", "drug_id", "dose_mg", "per_day", "days", "qty")
    p.add_argument("--drug-name", default="drug")
    d = add("dispense", "prescription_id")
    d.add_argument("--decision", default="approve")
    d.add_argument("--reason", default=None)
    add("invoice", "patient_id", "type").add_argument("--ref", default=None, help="encounter or admission id")
    add("admit", "patient_id", "bed_id")
    add("discharge", "admission_id")
    add("approvals", "user")
    ch = add("chat", "user", "message")
    ch.add_argument("--conversation", default=None)
    a = ap.parse_args(argv)

    h = Hospital()
    F = fixtures()

    def ref(x: str) -> str:
        return F.get(x, x)

    if a.cmd == "login":
        print(h.login(a.user))
    elif a.cmd == "me":
        _pp(h.call(a.user, "GET", "identity", "/v1/auth/me"))
    elif a.cmd == "call":
        params = dict(kv.split("=", 1) for kv in a.param)
        _pp(h.call(a.user, a.method, a.service, a.path, json.loads(a.json) if a.json else None, params, a.idem))
    elif a.cmd == "slots":
        for s in h.free_slots(ref(a.doctor_id)):
            print(s["slot_id"], s["start"], s["status"])
    elif a.cmd == "book":
        pid = ref(a.patient) if a.patient else (h.call(a.user, "GET", "identity", "/v1/auth/me").json()["patient_id"])
        _pp(h.book(a.user, pid, a.slot_id))
    elif a.cmd == "checkin":
        _pp(h.call("receptionist1", "POST", "appointment", f"/v1/appointments/{a.appointment_id}/checkin"))
    elif a.cmd == "walkin":
        doc = ref(a.doctor)
        dep = h.ok(h.call("receptionist1", "GET", "doctor_staff", f"/v1/doctors/{doc}"))["department_id"]
        _pp(h.call("receptionist1", "POST", "appointment", "/v1/appointments/walk-in",
                   {"patient_id": ref(a.patient), "department_id": dep, "doctor_id": doc}))
    elif a.cmd == "encounter":
        ap_ = h.ok(h.call("doctor1", "GET", "appointment", f"/v1/appointments/{a.appointment_id}"))
        _pp(h.call("doctor1", "POST", "emr", "/v1/encounters",
                   {"patient_id": ap_["patient_id"], "appointment_id": a.appointment_id}))
    elif a.cmd == "order-lab":
        _pp(h.call("doctor1", "POST", "emr", f"/v1/encounters/{a.encounter_id}/orders",
                   {"tests": a.tests.split(",")}))
    elif a.cmd == "result":
        h.call("labtech1", "POST", "lab", f"/v1/lab/orders/{a.order_id}/sample", {"sample_type": a.sample_type})
        res = [{"test_code": k, "value": float(v)} for k, v in (x.split("=") for x in a.results.split(","))]
        _pp(h.call("labtech1", "POST", "lab", f"/v1/lab/orders/{a.order_id}/results", {"results": res}, idem=True))
    elif a.cmd == "prescribe":
        _pp(h.call("doctor1", "POST", "emr", "/v1/prescriptions", {"encounter_id": a.encounter_id, "items": [{
            "drug_id": ref(a.drug_id), "drug_name": a.drug_name, "dose_mg": float(a.dose_mg),
            "frequency_per_day": int(a.per_day), "days": int(a.days), "quantity": int(a.qty)}]}))
    elif a.cmd == "dispense":
        v = {"decision": a.decision}
        if a.reason:
            v["reason"] = a.reason
        _pp(h.call("pharmacist1", "POST", "pharmacy", f"/v1/pharmacy/queue/{a.prescription_id}/verify", v))
        _pp(h.call("pharmacist1", "POST", "pharmacy", "/v1/dispense", {"prescription_id": a.prescription_id}, idem=True))
    elif a.cmd == "invoice":
        body = {"patient_id": ref(a.patient_id), "type": a.type}
        if a.ref:
            body["encounter_id" if a.type == "opd" else "admission_id"] = a.ref
        _pp(h.call("billing1", "POST", "billing", "/v1/invoices", body))
    elif a.cmd == "admit":
        _pp(h.call("nurse1", "POST", "bed_ward", "/v1/admissions",
                   {"patient_id": ref(a.patient_id), "bed_id": ref(a.bed_id)}))
    elif a.cmd == "discharge":
        _pp(h.call("nurse1", "POST", "bed_ward", f"/v1/admissions/{a.admission_id}/discharge", {}))
    elif a.cmd == "approvals":
        _pp(h.call(a.user, "GET", "orchestrator", "/v1/approvals"))
    elif a.cmd == "chat":
        _pp(h.call(a.user, "POST", "orchestrator", "/v1/chat",
                   {"conversation_id": a.conversation or str(uuid.uuid4()), "message": a.message}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
