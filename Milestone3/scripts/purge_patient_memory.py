"""Purge stored long-term preference memory for a patient on consent withdrawal (D22 / group 48).

Usage:
    python scripts/purge_patient_memory.py --patient-id P-1001 [--dry-run]
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agents.orchestrator.memory import PatientPreference  # noqa: E402
from common.db import make_engine, make_session_factory, session_scope  # noqa: E402


def purge(patient_id: str, session_factory=None) -> int:
    sf = session_factory or make_session_factory(make_engine("orchestrator"))
    with session_scope(sf) as s:
        row = s.get(PatientPreference, patient_id)
        if row is None:
            return 0
        s.delete(row)
        return 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Delete a patient's preference memory row.")
    ap.add_argument("--patient-id", required=True, help="Patient ID whose preference row should be purged.")
    ap.add_argument("--dry-run", action="store_true", help="Report without modifying the DB.")
    args = ap.parse_args(argv)
    if args.dry_run:
        print(f"DRY RUN: would delete PatientPreference row for {args.patient_id}")
        return 0
    deleted = purge(args.patient_id)
    print(f"Purged {deleted} PatientPreference row(s) for {args.patient_id}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
