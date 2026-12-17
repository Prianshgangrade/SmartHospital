"""Run every services.<svc>.app.seed in order, then merge fixture files into data/fixtures.json.

Usage: python scripts/seed_all.py [svc ...]   (default: all). Idempotent (each seed is).
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ORDER = ["identity", "patient", "doctor_staff", "appointment", "emr", "lab", "pharmacy", "billing", "bed_ward",
         "notification"]


def main(argv: list[str]) -> int:
    which = argv or ORDER
    failed = []
    for svc in ORDER:
        if svc not in which:
            continue
        mod = f"services.{svc}.app.seed"
        if not (ROOT / "services" / svc / "app" / "seed.py").exists():
            print(f"[seed] {svc}: no seed module, skipped")
            continue
        r = subprocess.run([sys.executable, "-m", mod], cwd=ROOT, capture_output=True, text=True)
        tail = (r.stdout.strip().splitlines() or [""])[-1]
        if r.returncode == 0:
            print(f"[seed] {svc}: ok {tail}")
        else:
            failed.append(svc)
            print(f"[seed] {svc}: FAILED rc={r.returncode}\n{(r.stderr or r.stdout)[-600:]}")
    fx: dict = {}
    for p in sorted((ROOT / ".work" / "fixtures").glob("*.json")) + [ROOT / ".work" / "emr_fixtures.json"]:
        if p.exists():
            try:
                fx.update(json.loads(p.read_text(encoding="utf-8")))
            except ValueError:
                pass
    out = ROOT / "data" / "fixtures.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(fx, indent=1, sort_keys=True), encoding="ascii")
    print(f"[seed] data/fixtures.json: {len(fx)} keys; failed: {failed or 'none'}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
