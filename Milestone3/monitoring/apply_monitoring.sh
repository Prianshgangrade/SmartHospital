#!/usr/bin/env bash
# Apply the monitoring pack to Azure (idempotent). Usage:
#   monitoring/apply_monitoring.sh [--dry-run] [diag|group|alerts|avail|workbooks|queries|budget|all]
# --dry-run prints the az commands with placeholder values and makes NO az call and needs no .env.
# Real run: loads .env then .env.generated (later wins), then runs monitoring/apply.py. Prints names only.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="$ROOT/.venv/Scripts/python.exe"
[ -x "$PY" ] || PY="$ROOT/.venv/bin/python"
[ -x "$PY" ] || PY="python"
DRY=""; STEPS=()
for a in "$@"; do
  case "$a" in
    --dry-run) DRY="--dry-run" ;;
    -h|--help) sed -n '2,6p' "$0"; exit 0 ;;
    *) STEPS+=("$a") ;;
  esac
done
if [ -z "$DRY" ]; then
  for f in "$ROOT/.env" "$ROOT/.env.generated"; do
    if [ -f "$f" ]; then set -a; . "$f"; set +a; fi
  done
fi
cd "$ROOT"
exec "$PY" monitoring/apply.py ${DRY} "${STEPS[@]:-all}"
