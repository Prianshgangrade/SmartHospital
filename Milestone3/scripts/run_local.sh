#!/usr/bin/env bash
# Local-native runner: scripts/run_local.sh [start|stop|status|seed|restart] [component ...]
# Starts uvicorn per component with the repo venv python, logs in .work/logs/<key>.log, pids in .work/pids/<key>.pid.
# Only stops processes it started (pid files). SQLite + local event bus under .work/ (see common.config).
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT" || exit 1
PY="$ROOT/.venv/Scripts/python.exe"
[ -x "$PY" ] || PY="$ROOT/.venv/bin/python"
mkdir -p .work/logs .work/pids
export PYTHONPATH="$ROOT"
export ENV_NAME="${ENV_NAME:-local}" EVENT_BUS="${EVENT_BUS:-local}" ENFORCE_GATEWAY_KEY="${ENFORCE_GATEWAY_KEY:-false}"
export PYTHONIOENCODING=utf-8

# key|module|port
SERVICES="identity|services.identity.app.main|8101
patient|services.patient.app.main|8102
doctor_staff|services.doctor_staff.app.main|8103
appointment|services.appointment.app.main|8104
emr|services.emr.app.main|8105
lab|services.lab.app.main|8106
pharmacy|services.pharmacy.app.main|8107
billing|services.billing.app.main|8108
bed_ward|services.bed_ward.app.main|8109
notification|services.notification.app.main|8110"
# optional components: started only when the module file exists
OPTIONAL="orchestrator|agents.orchestrator.main|8300
mcp_appointment|mcp_servers.appointment_mcp.server|8201
mcp_patient_lite|mcp_servers.patient_lite_mcp.server|8202
mcp_emr_read|mcp_servers.emr_read_mcp.server|8203
mcp_lab|mcp_servers.lab_mcp.server|8204
mcp_pharmacy|mcp_servers.pharmacy_mcp.server|8205
mcp_billing|mcp_servers.billing_mcp.server|8206
mcp_operations_metrics|mcp_servers.operations_metrics_mcp.server|8207
concierge|agents.concierge.a2a_server|8301
triage|agents.triage.a2a_server|8302
clinical_docs|agents.clinical_docs.a2a_server|8303
lab_results|agents.lab_results.a2a_server|8304
pharmacy_safety|agents.pharmacy_safety.a2a_server|8305
billing_insurance|agents.billing_insurance.a2a_server|8306
operations|agents.operations.a2a_server|8307
frontend|frontend.app|8080"
SEED_ORDER="identity patient doctor_staff appointment emr lab pharmacy billing bed_ward notification"

mod_exists() { [ -f "$ROOT/$(echo "$1" | tr . /).py" ]; }
healthy() { curl -s -m 2 -o /dev/null -w "%{http_code}" "http://localhost:$1/health" 2>/dev/null | grep -q '^200$'; }
alive() { local f=".work/pids/$1.pid"; [ -f "$f" ] && kill -0 "$(cat "$f")" 2>/dev/null; }

components() { # prints key|module|port for everything runnable
  echo "$SERVICES"
  echo "$OPTIONAL" | while IFS='|' read -r k m p; do mod_exists "$m" && echo "$k|$m|$p"; done
}

want() { # $1 key ; honours component args
  [ -z "$FILTER" ] && return 0
  for w in $FILTER; do [ "$w" = "$1" ] && return 0; done
  return 1
}

start_one() {
  local key="$1" mod="$2" port="$3"
  if healthy "$port"; then echo "  $key: already up on :$port (not started by us, left alone)"; return 0; fi
  if alive "$key"; then echo "  $key: pid $(cat .work/pids/$key.pid) running, waiting"; return 0; fi
  local svcname; svcname="$(echo "$key" | tr _ -)"
  case "$key" in
    identity|patient|doctor_staff|appointment|emr|lab|pharmacy|billing|bed_ward|notification) svcname="$svcname-service";;
  esac
  SERVICE_NAME="$svcname" PORT="$port" nohup "$PY" -m uvicorn "$mod:app" --host 127.0.0.1 --port "$port" \
    >".work/logs/$key.log" 2>&1 &
  echo $! > ".work/pids/$key.pid"
  echo "  $key: started pid $! on :$port"
}

cmd_start() {
  echo "starting components..."
  local list; list="$(components)"
  # identity first and alone (others fetch keys/tokens from it)
  echo "$list" | while IFS='|' read -r k m p; do want "$k" && [ "$k" = identity ] && start_one "$k" "$m" "$p"; done
  for i in $(seq 1 30); do healthy 8101 && break; sleep 1; done
  echo "$list" | while IFS='|' read -r k m p; do want "$k" && [ "$k" != identity ] && start_one "$k" "$m" "$p"; done
  local bad=0
  echo "waiting for /health (max 60 s)..."
  while IFS='|' read -r k m p; do
    want "$k" || continue
    ok=0
    for i in $(seq 1 60); do
      if healthy "$p"; then ok=1; break; fi
      alive "$k" || break
      sleep 1
    done
    if [ $ok = 1 ]; then echo "  UP    $k :$p"; else echo "  DOWN  $k :$p (see .work/logs/$k.log)"; bad=1; fi
  done <<< "$list"
  return $bad
}

cmd_stop() {
  for f in .work/pids/*.pid; do
    [ -f "$f" ] || continue
    k="$(basename "$f" .pid)"
    want "$k" || continue
    pid="$(cat "$f")"
    if kill -0 "$pid" 2>/dev/null; then
      win="$(cat /proc/$pid/winpid 2>/dev/null)"
      kill "$pid" 2>/dev/null
      [ -n "$win" ] && taskkill //PID "$win" //T //F >/dev/null 2>&1
      echo "  stopped $k (pid $pid)"
      for i in 1 2 3 4 5 6 7 8 9 10; do kill -0 "$pid" 2>/dev/null || break; sleep 0.5; done
    else
      echo "  $k: not running (stale pid file removed)"
    fi
    rm -f "$f"
  done
}

cmd_status() {
  printf "%-24s %-6s %-8s %s\n" COMPONENT PORT HEALTH PIDFILE
  while IFS='|' read -r k m p; do
    if healthy "$p"; then h=UP; else h=down; fi
    pf="-"; alive "$k" && pf="pid $(cat .work/pids/$k.pid)"
    printf "%-24s %-6s %-8s %s\n" "$k" "$p" "$h" "$pf"
  done <<< "$(components)"
}

cmd_seed() { "$PY" scripts/seed_all.py "$@"; }

ACTION="${1:-status}"; shift || true
FILTER="$*"
case "$ACTION" in
  start) cmd_start ;;
  stop) cmd_stop ;;
  restart) cmd_stop; sleep 2; cmd_start ;;
  status) cmd_status ;;
  seed) cmd_seed $FILTER ;;
  *) echo "usage: $0 [start|stop|restart|status|seed] [component ...]"; exit 2 ;;
esac
