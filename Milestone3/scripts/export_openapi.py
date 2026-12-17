"""Export FastAPI OpenAPI specifications for the 10 services and orchestrator (01 section 8 / 02 section 12).

Usage:
    python scripts/export_openapi.py [--check]
"""
from __future__ import annotations

import argparse
import importlib
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

TARGETS: list[tuple[str, Path]] = [
    ("services.identity.app.main", ROOT / "services" / "identity" / "openapi.json"),
    ("services.patient.app.main", ROOT / "services" / "patient" / "openapi.json"),
    ("services.doctor_staff.app.main", ROOT / "services" / "doctor_staff" / "openapi.json"),
    ("services.appointment.app.main", ROOT / "services" / "appointment" / "openapi.json"),
    ("services.emr.app.main", ROOT / "services" / "emr" / "openapi.json"),
    ("services.lab.app.main", ROOT / "services" / "lab" / "openapi.json"),
    ("services.pharmacy.app.main", ROOT / "services" / "pharmacy" / "openapi.json"),
    ("services.billing.app.main", ROOT / "services" / "billing" / "openapi.json"),
    ("services.bed_ward.app.main", ROOT / "services" / "bed_ward" / "openapi.json"),
    ("services.notification.app.main", ROOT / "services" / "notification" / "openapi.json"),
    ("agents.orchestrator.main", ROOT / "agents" / "orchestrator" / "openapi.json"),
]


def export_all(*, check: bool = False) -> list[str]:
    os.environ.setdefault("ENV_NAME", "test")
    os.environ.setdefault("BUS_BACKEND", "memory")
    os.environ.setdefault("AGENT_MODE", "inprocess")
    mismatches: list[str] = []
    for mod_path, out_path in TARGETS:
        mod = importlib.import_module(mod_path)
        app = mod.app
        spec = app.openapi()
        rendered = json.dumps(spec, indent=2, sort_keys=True) + "\n"
        if check:
            if not out_path.exists() or out_path.read_text(encoding="utf-8") != rendered:
                mismatches.append(out_path.relative_to(ROOT).as_posix())
        else:
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(rendered, encoding="utf-8")
    return mismatches


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Export or verify OpenAPI JSON files for all HTTP components.")
    ap.add_argument("--check", action="store_true", help="Fail if any openapi.json is missing or stale.")
    args = ap.parse_args(argv)
    mismatches = export_all(check=args.check)
    if args.check:
        if mismatches:
            print("Stale/missing OpenAPI specs:", ", ".join(mismatches), file=sys.stderr)
            return 1
        print(f"Verified {len(TARGETS)} OpenAPI specifications up to date.")
        return 0
    print(f"Exported {len(TARGETS)} OpenAPI specifications.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
