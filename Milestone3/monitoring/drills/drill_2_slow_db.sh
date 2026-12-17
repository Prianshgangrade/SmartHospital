#!/usr/bin/env bash
# DRL-002 (local): hold an exclusive lock on the appointment SQLite db so bookings stall. Usage: drill_2_slow_db.sh [seconds]
# (On Postgres use the pg_sleep trigger of 07 section 11.2.) Run a booking loop in another shell while it holds.
set -euo pipefail
D="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; PY="$D/../../.venv/Scripts/python.exe"
exec "$PY" "$D/local_drill.py" hold-db appointment "${1:-60}"
