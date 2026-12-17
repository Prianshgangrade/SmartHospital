#!/usr/bin/env bash
# DRL-004 (local): send 20 requests with forged tokens / other patients' records; all must be 401/403. Usage: drill_4_forged_tokens.sh [count]
set -euo pipefail
D="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; PY="$D/../../.venv/Scripts/python.exe"
exec "$PY" "$D/local_drill.py" forge --count "${1:-20}"
