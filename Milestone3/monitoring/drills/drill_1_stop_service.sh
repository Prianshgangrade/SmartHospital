#!/usr/bin/env bash
# DRL-001 (local): stop lab-service, watch backlog on emr-events/lab-service, restore.  Usage: drill_1_stop_service.sh inject|restore
set -euo pipefail
D="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; ROOT="$D/../.."; PY="$ROOT/.venv/Scripts/python.exe"
case "${1:-}" in
  inject)  "$PY" "$D/local_drill.py" stop lab
           echo "now order a lab test (or run any flow that emits LabOrdered), then watch: .venv/Scripts/python.exe monitoring/drills/local_drill.py --help; backlog = pending rows of subscription lab-service in .work/bus.db" ;;
  restore) "$PY" "$D/local_drill.py" start lab
           echo "confirm the backlog drains (pending_count(lab-service) -> 0) and no event was lost" ;;
  *) echo "usage: $0 inject|restore"; exit 2 ;;
esac
