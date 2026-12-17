#!/usr/bin/env bash
# Deploy Docker Hub images onto the target VM using SSH + docker compose (VM_HOST / VM_USER / VM_PASSWORD).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
# shellcheck source=../infra/lib.sh
source "$ROOT_DIR/infra/lib.sh"

TAG="${IMAGE_TAG:-latest}"
REMOTE_DIR="${VM_APP_DIR:-smarthospital-milestone3}"

for arg in "$@"; do
  case "$arg" in
    --dry-run) DRY=1 ;;
    --tag=*) TAG="${arg#--tag=}" ;;
  esac
done

export DRY
load_env_file "$ENV_FILE"

if [ -n "$DRY" ]; then
  say "+ sync docker-compose.vm.yml, infra/postgres, monitoring/prometheus, monitoring/grafana to ${VM_USER:-vmuser}@${VM_HOST:-vmhost}:~/${REMOTE_DIR}"
  say "+ ssh ${VM_USER:-vmuser}@${VM_HOST:-vmhost}: docker login && pull && migrate (--seed) && up -d"
  exit 0
fi

require_env VM_HOST VM_USER VM_PASSWORD DOCKERHUB_USERNAME DOCKERHUB_TOKEN

export SSHPASS="$VM_PASSWORD"
SSH_OPTS=(-o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null)

sshpass -e ssh "${SSH_OPTS[@]}" "$VM_USER@$VM_HOST" \
  "mkdir -p ~/$REMOTE_DIR/infra/postgres ~/$REMOTE_DIR/monitoring/prometheus ~/$REMOTE_DIR/monitoring/grafana"

sshpass -e scp "${SSH_OPTS[@]}" "$ROOT_DIR/docker-compose.vm.yml" "$VM_USER@$VM_HOST:~/$REMOTE_DIR/docker-compose.vm.yml"
sshpass -e scp "${SSH_OPTS[@]}" "$ROOT_DIR/infra/postgres/init-dbs.sh" "$VM_USER@$VM_HOST:~/$REMOTE_DIR/infra/postgres/init-dbs.sh"
sshpass -e scp "${SSH_OPTS[@]}" "$ROOT_DIR/monitoring/prometheus/prometheus.yml" "$VM_USER@$VM_HOST:~/$REMOTE_DIR/monitoring/prometheus/prometheus.yml"
sshpass -e scp "${SSH_OPTS[@]}" "$ROOT_DIR/monitoring/prometheus/alerts.yml" "$VM_USER@$VM_HOST:~/$REMOTE_DIR/monitoring/prometheus/alerts.yml"
sshpass -e scp -r "${SSH_OPTS[@]}" "$ROOT_DIR/monitoring/grafana/provisioning" "$ROOT_DIR/monitoring/grafana/dashboards" "$VM_USER@$VM_HOST:~/$REMOTE_DIR/monitoring/grafana/"
if [ -f "$ROOT_DIR/.env.example" ]; then
  sshpass -e scp "${SSH_OPTS[@]}" "$ROOT_DIR/.env.example" "$VM_USER@$VM_HOST:~/$REMOTE_DIR/.env.example"
fi

ENV_OVR_FILE="$(mktemp)"
trap 'rm -f "$ENV_OVR_FILE"' EXIT
for k in LLM_MODE AOAI_ENDPOINT AOAI_API_KEY AOAI_API_VERSION CHAT_DEPLOYMENT EMBED_DEPLOYMENT \
         STORAGE_ACCOUNT_URL STORAGE_CONNECTION_STRING INVOICE_CONTAINER \
         BUS_BACKEND SERVICEBUS_NAMESPACE SERVICEBUS_CONNECTION_STRING \
         GRAFANA_ADMIN_USER GRAFANA_ADMIN_PASSWORD; do
  v="${!k:-}"
  if [ -n "$v" ]; then
    printf '%s=%s\n' "$k" "$v" >> "$ENV_OVR_FILE"
  fi
done
if [ -n "${AOAI_ENDPOINT:-}" ] && [ -z "${LLM_MODE:-}" ]; then
  printf 'LLM_MODE=real\n' >> "$ENV_OVR_FILE"
fi
if [ -s "$ENV_OVR_FILE" ]; then
  chmod 600 "$ENV_OVR_FILE"
  sshpass -e scp "${SSH_OPTS[@]}" "$ENV_OVR_FILE" "$VM_USER@$VM_HOST:~/$REMOTE_DIR/.env.ci_overrides"
fi

printf '%s\n' "$DOCKERHUB_TOKEN" | sshpass -e ssh "${SSH_OPTS[@]}" "$VM_USER@$VM_HOST" \
  "docker login -u '$DOCKERHUB_USERNAME' --password-stdin"

sshpass -e ssh "${SSH_OPTS[@]}" "$VM_USER@$VM_HOST" bash -s -- "$REMOTE_DIR" "$DOCKERHUB_USERNAME" "$TAG" <<'REMOTE_EOF'
set -euo pipefail
cd "$HOME/$1"
sed -i 's/\r$//' infra/postgres/init-dbs.sh
chmod +x infra/postgres/init-dbs.sh
if [ ! -f .env ] && [ -f .env.example ]; then
  cp .env.example .env
  sed -i 's/^BUS_BACKEND=.*/BUS_BACKEND=local/' .env
fi
if [ -f .env.ci_overrides ]; then
  touch .env
  while IFS= read -r line; do
    [ -z "$line" ] && continue
    key="${line%%=*}"
    grep -v "^${key}=" .env > .env.tmp || true
    printf '%s\n' "$line" >> .env.tmp
    mv .env.tmp .env
  done < .env.ci_overrides
  rm -f .env.ci_overrides
  chmod 600 .env
fi
export DOCKERHUB_USERNAME="$2"
export IMAGE_TAG="$3"
docker compose -f docker-compose.vm.yml pull
docker compose -f docker-compose.vm.yml up -d postgres
docker compose -f docker-compose.vm.yml run --rm migrate
docker compose -f docker-compose.vm.yml up -d --remove-orphans
for i in $(seq 1 30); do
  if curl -fsS http://127.0.0.1:8101/health >/dev/null \
    && curl -fsS http://127.0.0.1:8300/health >/dev/null \
    && curl -fsS http://127.0.0.1:8080/health >/dev/null \
    && curl -fsS http://127.0.0.1:9090/-/healthy >/dev/null \
    && curl -fsS http://127.0.0.1:3000/api/health >/dev/null; then
    echo "VM health checks passed (identity :8101, orchestrator :8300, frontend :8080, prometheus :9090, grafana :3000)"
    exit 0
  fi
  sleep 2
done
echo "ERROR: VM health checks timed out" >&2
exit 1
REMOTE_EOF
