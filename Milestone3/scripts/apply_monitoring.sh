#!/usr/bin/env bash
# Apply monitoring pack workbooks, queries, alerts, availability tests, and budget (D27).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
# shellcheck source=../infra/lib.sh
source "$ROOT_DIR/infra/lib.sh"

ARGS=()
for arg in "$@"; do
  case "$arg" in
    --dry-run) DRY=1; ARGS+=("--dry-run") ;;
    *) ARGS+=("$arg") ;;
  esac
done

load_env_file "$ENV_FILE"
load_env_file "$GEN_FILE"

PY="${PYTHON_BIN:-$ROOT_DIR/.venv/Scripts/python.exe}"
[ -x "$PY" ] || PY="$(command -v python3 || command -v python)"

cd "$ROOT_DIR"
exec "$PY" -m monitoring.apply "${ARGS[@]}"
