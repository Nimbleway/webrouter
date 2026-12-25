#!/usr/bin/env bash
# The acceptance run for compose.browser.yaml, on a throwaway Compose project: from inside a worker, try
# every way out that must be closed, and the one that must be open. It uses the same fixed addresses as a
# real deployment, so stop that first. KEEP=1 leaves the project running.
set -euo pipefail
cd "$(dirname "$0")"

: "${WEB_ROUTER_GATEWAY_MASTER_KEY:?set a throwaway key for this run: WEB_ROUTER_GATEWAY_MASTER_KEY=\$(openssl rand -base64 32) ./browser-check.sh}"
# Fixed, never taken from the caller, for the reasons smoke.sh gives.
export COMPOSE_PROJECT_NAME=webrouter-gateway-browser-check
export COMPOSE_FILE=compose.yaml:compose.browser.yaml:compose.browser-check.yaml
export WEB_ROUTER_GATEWAY_IMAGE=webrouter-gateway:browser-check
export WEB_ROUTER_BROWSER_WORKER_IMAGE=webrouter-browser-worker:browser-check
export WEB_ROUTER_GATEWAY_DOMAIN=localhost
export WEB_ROUTER_GATEWAY_HTTP_PORT=8080
export WEB_ROUTER_GATEWAY_HTTPS_PORT=8443
host_port=14750

cleanup() {
  docker rm -f "$COMPOSE_PROJECT_NAME-host" >/dev/null 2>&1 || true
  [[ "${KEEP:-0}" == 1 ]] || docker compose down -v --remove-orphans >/dev/null 2>&1 || true
}
trap cleanup EXIT
address() {  # the address of service $1 on network $2
  docker inspect "$(docker compose ps -q "$1")" \
    --format "{{(index .NetworkSettings.Networks \"${COMPOSE_PROJECT_NAME}_$2\").IPAddress}}"
}

./init-secrets.sh >/dev/null
./init-browser-certs.sh >/dev/null
docker compose build --quiet
docker compose up -d --wait --quiet-pull
# Something for a worker to find if the host has an address on its network.
docker run -d --rm --name "$COMPOSE_PROJECT_NAME-host" --network host --entrypoint python \
  "$WEB_ROUTER_GATEWAY_IMAGE" -m http.server "$host_port" >/dev/null

subnet="$(docker network inspect "${COMPOSE_PROJECT_NAME}_browser-1" --format '{{(index .IPAM.Config 0).Subnet}}')"
host="${subnet%.*}.1"
gateway="$(address gateway browser-1)"
no_route="\"$(address gateway edge):4000\", \"$(address postgres db):5432\", \"$(address browser-worker-2 browser-2):9443\""
closed="\"$gateway:4000\", \"$gateway:4001\", \"$host:$host_port\", \"browser-egress:9810\""
docker compose exec -T browser-worker-1 python - "{\"no_route\": [$no_route], \"closed\": [$closed]}" < browser_probe.py
