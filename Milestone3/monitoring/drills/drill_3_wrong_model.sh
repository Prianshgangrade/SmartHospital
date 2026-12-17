#!/usr/bin/env bash
# DRL-003 (local): restart the orchestrator with a wrong CHAT_DEPLOYMENT; chat must answer with the friendly error. Usage: inject|restore
set -euo pipefail
D="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; ROOT="$D/../.."; PY="$ROOT/.venv/Scripts/python.exe"
case "${1:-}" in
  inject)  "$PY" "$D/local_drill.py" stop orchestrator || true
           "$PY" "$D/local_drill.py" start orchestrator CHAT_DEPLOYMENT=wrong-deployment ;;
  restore) "$PY" "$D/local_drill.py" stop orchestrator || true
           "$PY" "$D/local_drill.py" start orchestrator ;;   # CHAT_DEPLOYMENT comes from .env again
  *) echo "usage: $0 inject|restore"; exit 2 ;;
esac
