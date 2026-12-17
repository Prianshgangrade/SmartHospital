"""Local fault injection helper for the native stack (Windows / Git Bash). Stdlib only (+ httpx for forge).

  python monitoring/drills/local_drill.py stop <service-key>            # DRL-001 inject: stop a service by port
  python monitoring/drills/local_drill.py start <service-key> [K=V ...]  # restore (or DRL-003 inject with an env override)
  python monitoring/drills/local_drill.py hold-db <service-key> [sec]    # DRL-002 inject: exclusive lock on the service SQLite db
  python monitoring/drills/local_drill.py forge --count 20 [--base URL]  # DRL-004: forged tokens + other-patient reads
  python monitoring/drills/local_drill.py malformed [--topic lab-events]  # DRL-005: malformed event on the local bus
Prints UTC timestamps INJECT_AT / RESTORE_AT. Never prints secrets or tokens.
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import sqlite3
import subprocess
import sys
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
WORK = ROOT / ".work"
# service key -> (port, module). Same keys and ports as 01 section 1.
SERVICES = {
    "identity": 8101, "patient": 8102, "doctor_staff": 8103, "appointment": 8104, "emr": 8105, "lab": 8106,
    "pharmacy": 8107, "billing": 8108, "bed_ward": 8109, "notification": 8110, "orchestrator": 8300,
}


def now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def module_for(key: str) -> str:
    if key == "orchestrator":
        return "agents.orchestrator.app.main:app"
    return f"services.{key}.app.main:app"


def pid_on_port(port: int) -> list[int]:
    out = subprocess.run(["netstat", "-ano", "-p", "tcp"], capture_output=True, text=True).stdout
    pids = set()
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 5 and parts[3] == "LISTENING" and parts[1].endswith(f":{port}"):
            pids.add(int(parts[4]))
    return sorted(pids)


def cmd_stop(a) -> int:
    port = SERVICES[a.key]
    pids = pid_on_port(port)
    if not pids:
        print(f"no listener on port {port} ({a.key}); nothing to stop")
        return 1
    print("INJECT_AT", now())
    for pid in pids:
        subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True)
        print(f"stopped {a.key} (port {port}, pid {pid})")
    return 0


def cmd_start(a) -> int:
    port = SERVICES[a.key]
    env = dict(os.environ, SERVICE_NAME=a.key.replace("_", "-") + ("-service" if a.key != "orchestrator" else ""))
    for kv in a.env:
        k, _, v = kv.partition("=")
        env[k] = v
    log = WORK / "drills"
    log.mkdir(parents=True, exist_ok=True)
    f = open(log / f"{a.key}.log", "ab")
    py = ROOT / ".venv" / "Scripts" / "python.exe"
    subprocess.Popen([str(py if py.exists() else sys.executable), "-m", "uvicorn", module_for(a.key), "--port", str(port)],
                     cwd=str(ROOT), env=env, stdout=f, stderr=f, creationflags=0x00000008 if os.name == "nt" else 0)
    for _ in range(30):
        time.sleep(1)
        if pid_on_port(port):
            print(f"started {a.key} on port {port}")
            print("RESTORE_AT" if not a.env else "INJECT_AT", now())
            return 0
    print(f"{a.key} did not open port {port}; see .work/drills/{a.key}.log")
    return 1


def cmd_hold_db(a) -> int:
    db = WORK / "db" / f"{a.key}.db"
    if not db.exists():
        print(f"no SQLite db at {db} (is DATABASE_URL set to Postgres? use the pg_sleep trigger of 07 section 11.2)")
        return 1
    c = sqlite3.connect(str(db), timeout=1, isolation_level=None)
    c.execute("BEGIN EXCLUSIVE")
    print("INJECT_AT", now(), f"- exclusive lock on {db.name} for {a.seconds}s (writes block, reads may too)")
    time.sleep(a.seconds)
    c.execute("ROLLBACK")
    c.close()
    print("RESTORE_AT", now())
    return 0


def _b64(d: dict) -> str:
    return base64.urlsafe_b64encode(json.dumps(d).encode()).rstrip(b"=").decode()


def forged_token() -> str:
    """An unsigned-looking JWT with a random signature: must be rejected (401)."""
    head = _b64({"alg": "RS256", "typ": "JWT"})
    body = _b64({"iss": "smarthospital-identity", "aud": "smarthospital-api", "sub": "U-forged", "role": "administrator",
                 "exp": int(time.time()) + 600, "jti": uuid.uuid4().hex})
    return f"{head}.{body}.{_b64({'sig': uuid.uuid4().hex})}"


def cmd_forge(a) -> int:
    import httpx
    half = a.count // 2
    print("INJECT_AT", now())
    codes: dict[int, int] = {}
    for _ in range(half):
        r = httpx.get(f"{a.base}/v1/appointments/A-1", headers={"Authorization": f"Bearer {forged_token()}"}, timeout=10)
        codes[r.status_code] = codes.get(r.status_code, 0) + 1
    # second half: a valid patient token reading another patient's record (403) if SEED_PASSWORD is set
    pw = os.environ.get("SEED_PASSWORD")
    if pw:
        lr = httpx.post(f"{a.identity}/v1/auth/login", json={"username": "patient01", "password": pw}, timeout=10)
        if lr.status_code == 200:
            tok = lr.json()["access_token"]
            for _ in range(a.count - half):
                r = httpx.get(f"{a.patient}/v1/patients/P-9999", headers={"Authorization": f"Bearer {tok}"}, timeout=10)
                codes[r.status_code] = codes.get(r.status_code, 0) + 1
        else:
            print("login failed; skipped the 403 half")
    else:
        print("SEED_PASSWORD not set; sending only forged tokens")
        for _ in range(a.count - half):
            r = httpx.get(f"{a.base}/v1/appointments/A-1", headers={"Authorization": f"Bearer {forged_token()}"}, timeout=10)
            codes[r.status_code] = codes.get(r.status_code, 0) + 1
    print("status counts:", dict(sorted(codes.items())))
    bad = [c for c in codes if c not in (401, 403, 404)]
    print("PASS: no data returned (only 401/403/404)" if not bad else f"FAIL: unexpected statuses {bad}")
    return 1 if bad else 0


def cmd_malformed(a) -> int:
    from common.events.bus import LocalBus
    bus = LocalBus()
    mid = "evt-malformed-" + uuid.uuid4().hex[:8]
    # event_type LabResultReady but the body violates the envelope/schema (no data, wrong types)
    body = json.dumps({"event_id": mid, "event_type": "LabResultReady", "schema_version": "x", "data": "not-an-object"})
    print("INJECT_AT", now())
    bus.publish_raw(a.topic, body, message_id=mid, subject="LabResultReady")
    print(f"published malformed message {mid} to topic {a.topic}")
    print("expect: consumers log event.dead_lettered (EVENT_SCHEMA_INVALID); failed_work rows; dead letters in the local bus")
    return 0


def main() -> int:
    p = argparse.ArgumentParser()
    sp = p.add_subparsers(dest="cmd", required=True)
    for n in ("stop", "start"):
        s = sp.add_parser(n)
        s.add_argument("key", choices=sorted(SERVICES))
        if n == "start":
            s.add_argument("env", nargs="*", default=[])
    h = sp.add_parser("hold-db")
    h.add_argument("key", choices=sorted(SERVICES))
    h.add_argument("seconds", nargs="?", type=int, default=60)
    f = sp.add_parser("forge")
    f.add_argument("--count", type=int, default=20)
    f.add_argument("--base", default="http://localhost:8104")
    f.add_argument("--identity", default="http://localhost:8101")
    f.add_argument("--patient", default="http://localhost:8102")
    m = sp.add_parser("malformed")
    m.add_argument("--topic", default="lab-events")
    a = p.parse_args()
    return {"stop": cmd_stop, "start": cmd_start, "hold-db": cmd_hold_db, "forge": cmd_forge, "malformed": cmd_malformed}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
