#!/usr/bin/env bash
# Allow current developer public IP through PostgreSQL Flexible Server firewall (D45).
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

AZ_RESOURCE_GROUP="${AZ_RESOURCE_GROUP:-rg-smarthospital}"
AZ_PG_NAME="${AZ_PG_NAME:-pg-smarthospital}"

if [ -n "$DRY" ]; then
  say "+ detect developer public IP and update firewall rule dev-ip on $AZ_PG_NAME"
  say "+ az postgres flexible-server firewall-rule create -g $AZ_RESOURCE_GROUP -n $AZ_PG_NAME --rule-name dev-ip --start-ip-address <my-ip> --end-ip-address <my-ip>"
  exit 0
fi

require_env AZ_RESOURCE_GROUP AZ_PG_NAME
IP="$(my_public_ip)"
[ -n "$IP" ] || die "Could not determine developer public IP"
azx postgres flexible-server firewall-rule create -g "$AZ_RESOURCE_GROUP" -n "$AZ_PG_NAME" \
  --rule-name dev-ip --start-ip-address "$IP" --end-ip-address "$IP" -o none
say "Updated firewall rule dev-ip on $AZ_PG_NAME"
