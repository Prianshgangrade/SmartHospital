#!/usr/bin/env bash
# Sync non-secret URLs and check required Key Vault secret names without printing secret values.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
# shellcheck source=../infra/lib.sh
source "$ROOT_DIR/infra/lib.sh"

for arg in "$@"; do
  case "$arg" in
    --dry-run) DRY=1 ;;
  esac
done

load_env_file "$ENV_FILE"
load_env_file "$GEN_FILE"
export DRY

SECRETS=(
  "appinsights-cs"
  "pg-admin-password"
  "jwt-private-key"
  "gateway-shared-key"
  "patient-ref-hmac-key"
)

if [ -n "$DRY" ]; then
  for name in "${SECRETS[@]}"; do
    say "+ check Key Vault secret $name (redacted)"
  done
  exit 0
fi

require_env AZ_KEYVAULT_NAME
for name in "${SECRETS[@]}"; do
  if kv_has "$name"; then
    say "  secret present: $name"
  else
    warn "secret missing in Key Vault $AZ_KEYVAULT_NAME: $name"
  fi
done
