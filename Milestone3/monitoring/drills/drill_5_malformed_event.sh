#!/usr/bin/env bash
# DRL-005 (local): publish a malformed LabResultReady to the local bus; consumers must dead-letter it. Usage: drill_5_malformed_event.sh [topic]
set -euo pipefail
D="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; PY="$D/../../.venv/Scripts/python.exe"
exec "$PY" "$D/local_drill.py" malformed --topic "${1:-lab-events}"
