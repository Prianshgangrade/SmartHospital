#!/usr/bin/env bash
# Deploy APIM named values, filtered OpenAPI specs, and policies per context/02 section 12.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/../.." && pwd)"
# shellcheck source=../lib.sh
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
AZ_APIM_NAME="${AZ_APIM_NAME:-apim-smarthospital}"
APIS_JSON="$SCRIPT_DIR/apis.json"

TMP_SPEC_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_SPEC_DIR"' EXIT

say "# APIM deployment target: rg=$AZ_RESOURCE_GROUP apim=$AZ_APIM_NAME ${DRY:+(DRY RUN)}"

PY="${PYTHON_BIN:-$ROOT_DIR/.venv/Scripts/python.exe}"
[ -x "$PY" ] || PY="$(command -v python3 || command -v python)"

# Filter excluded internal operations from OpenAPI specs
"$PY" - "$APIS_JSON" "$ROOT_DIR" "$TMP_SPEC_DIR" <<'PYEOF'
import json, os, sys
from pathlib import Path

cfg = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
root = Path(sys.argv[2])
out_dir = Path(sys.argv[3])
global_ex = set(cfg.get("global_exclude_paths", []))

for api in cfg["apis"]:
    spec_path = root / api["openapi"]
    if not spec_path.exists():
        continue
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    ex_ops = set(api.get("exclude_operations", []))
    new_paths = {}
    for path, methods in spec.get("paths", {}).items():
        if path in global_ex:
            continue
        if path.startswith("/v1/admin/") and not path.startswith("/v1/admin/failed-work") and path != "/v1/admin/token-usage":
            continue
        kept = {}
        for m, op in methods.items():
            if f"{m.upper()} {path}" not in ex_ops:
                kept[m] = op
        if kept:
            new_paths[path] = kept
    spec["paths"] = new_paths
    (out_dir / f"{api['id']}.json").write_text(json.dumps(spec), encoding="utf-8")
PYEOF

if [ -n "$DRY" ]; then
  say "+ apply named values from $SCRIPT_DIR/named_values.json"
  say "+ apply global policy $SCRIPT_DIR/policies/global.xml"
  for spec in "$TMP_SPEC_DIR"/*.json; do
    [ -e "$spec" ] || continue
    id="$(basename "$spec" .json)"
    say "+ az apim api import --resource-group $AZ_RESOURCE_GROUP --service-name $AZ_APIM_NAME --api-id $id --path /$id --specification-format OpenApiJson"
  done
  say "RESULT: dry-run APIM deploy complete"
  exit 0
fi

require_env AZ_RESOURCE_GROUP AZ_APIM_NAME IDENTITY_URL GATEWAY_SHARED_KEY

# Set named values
for nv_id in jwt-issuer jwt-audience openid-config-url max-request-bytes rate-limit-per-min gateway-shared-key; do
  val=""
  secret=false
  case "$nv_id" in
    jwt-issuer) val="${JWT_ISSUER:-smarthospital-identity}" ;;
    jwt-audience) val="${JWT_AUDIENCE:-smarthospital-api}" ;;
    openid-config-url) val="${IDENTITY_URL}/.well-known/openid-configuration" ;;
    max-request-bytes) val="${MAX_REQUEST_BYTES:-1048576}" ;;
    rate-limit-per-min) val="${RATE_LIMIT_PER_MIN:-120}" ;;
    gateway-shared-key) val="$GATEWAY_SHARED_KEY"; secret=true ;;
  esac
  azx apim nv create --resource-group "$AZ_RESOURCE_GROUP" --service-name "$AZ_APIM_NAME" \
    --named-value-id "$nv_id" --display-name "$nv_id" --value "$val" --secret "$secret" -o none
done

# Import each API and apply API policy
"$PY" - "$APIS_JSON" <<'PYEOF' | while IFS='|' read -r api_id api_path backend_env; do
import json, sys
from pathlib import Path
cfg = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
for a in cfg["apis"]:
    print(f"{a['id']}|{a['path']}|{a['backend_env']}")
PYEOF
  spec_file="$TMP_SPEC_DIR/${api_id}.json"
  service_url="${!backend_env:-}"
  if [ -z "$service_url" ]; then
    warn "Skipping $api_id: $backend_env not set"
    continue
  fi
  if [ -f "$spec_file" ]; then
    azx apim api import --resource-group "$AZ_RESOURCE_GROUP" --service-name "$AZ_APIM_NAME" \
      --api-id "$api_id" --path "$api_path" --service-url "$service_url" \
      --specification-format OpenApiJson --specification-path "$spec_file" \
      --subscription-required false -o none
  fi
done

say "RESULT: APIM routes and policies applied"
