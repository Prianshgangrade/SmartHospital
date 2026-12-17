#!/usr/bin/env bash
# Fault-injection drills for the Docker Compose stack on the VM (run ON the VM, in ~/smarthospital-milestone3).
# The scripts in monitoring/drills/*.sh target the native Windows stack and do not work against containers;
# this is their docker-compose equivalent. Every step prints UTC timestamps for the drill report.
#
#   bash scripts/vm_drills.sh 1 inject|restore     DRL-001 stop lab-service            -> ServiceDown (1m)
#   bash scripts/vm_drills.sh 2 inject [seconds]   DRL-002 lock appointments table     -> HighHttp5xxRate (2m) / latency panel
#   bash scripts/vm_drills.sh 3 inject|restore     DRL-003 wrong CHAT_DEPLOYMENT       -> sh_llm_errors_total panel (no alert rule)
#   bash scripts/vm_drills.sh 4 inject [count]     DRL-004 forged tokens               -> AuthFailureSpike (immediate)
#   bash scripts/vm_drills.sh 5 inject             DRL-005 malformed event             -> DeadLetteredEvents (1m)
set -euo pipefail
DC="docker compose -f docker-compose.vm.yml"
ts() { date -u +%Y-%m-%dT%H:%M:%SZ; }
AGENTS="concierge-agent triage-agent clinical-docs-agent lab-results-agent pharmacy-safety-agent billing-insurance-agent operations-agent orchestrator"
drill="${1:-}"; action="${2:-}"

case "$drill:$action" in
  1:inject)  echo "INJECT_AT $(ts)"; $DC stop lab-service ;;
  1:restore) $DC start lab-service; echo "RESTORE_AT $(ts)" ;;

  2:inject)
    secs="${3:-150}"
    echo "INJECT_AT $(ts)  (appointments table locked for ${secs}s; keep scripts/vm_traffic.py running)"
    $DC exec -T postgres psql -U "${PG_ADMIN_USER:-postgres}" -d appointment \
      -c "BEGIN; LOCK TABLE appointments IN ACCESS EXCLUSIVE MODE; SELECT pg_sleep(${secs}); COMMIT;"
    echo "RESTORE_AT $(ts)" ;;

  3:inject)
    echo "INJECT_AT $(ts)"
    CHAT_DEPLOYMENT=wrong-deployment $DC up -d --no-deps --force-recreate $AGENTS
    echo "now send chat messages (vm_traffic.py); each should return the friendly error, not a 500" ;;
  3:restore)
    $DC up -d --no-deps --force-recreate $AGENTS; echo "RESTORE_AT $(ts)" ;;

  4:inject)
    echo "INJECT_AT $(ts)"
    n="${3:-30}"; fake="eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiJVLWZvcmdlZCIsInJvbGUiOiJhZG1pbmlzdHJhdG9yIn0.forged"
    for i in $(seq 1 "$n"); do
      curl -s -o /dev/null -w "%{http_code} " -H "Authorization: Bearer ${fake}${i}" http://localhost:8104/v1/appointments/A-1
    done; echo; echo "expect only 401/403 above" ;;

  5:inject)
    echo "INJECT_AT $(ts)"
    $DC exec -T lab-service python - <<'PY'
import json, uuid
from common.events.bus import LocalBus
mid = "evt-malformed-" + uuid.uuid4().hex[:8]
body = json.dumps({"event_id": mid, "event_type": "LabResultReady", "schema_version": "x", "data": "not-an-object"})
LocalBus().publish_raw("lab-events", body, message_id=mid, subject="LabResultReady")
print("published malformed message", mid)
PY
    ;;
  *) sed -n 2,12p "$0"; exit 2 ;;
esac
