#!/usr/bin/env bash
# The acceptance run for compose.browser.yaml, on a throwaway Compose project: from inside a worker, try
# the ways out that must be closed, and the one that must be open. It uses the same fixed addresses as a
# real deployment, so stop that first. KEEP=1 leaves the project running.
set -euo pipefail
cd "$(dirname "$0")"

: "${WEB_ROUTER_GATEWAY_MASTER_KEY:?set a throwaway key for this run: WEB_ROUTER_GATEWAY_MASTER_KEY=\$(openssl rand -base64 32) ./browser-check.sh}"
# Fixed, never taken from the caller, for the reasons smoke.sh gives.
export COMPOSE_PROJECT_NAME=webrouter-gateway-browser-check
export COMPOSE_FILE=compose.yaml:compose.browser.yaml:browser-check/compose.yaml
export WEB_ROUTER_GATEWAY_IMAGE=webrouter-gateway:browser-check
export WEB_ROUTER_BROWSER_WORKER_IMAGE=webrouter-browser-worker:browser-check
export WEB_ROUTER_BROWSER_HOST_ADDRESS=1.0.0.1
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
docker compose build --quiet gateway browser-worker-1  # one build for each image
docker compose up -d --wait --quiet-pull
# A listener on the host, for datagrams: a worker's must not arrive, and the Gateway's must.
docker run -d --rm --name "$COMPOSE_PROJECT_NAME-host" --network host --entrypoint python "$WEB_ROUTER_GATEWAY_IMAGE" -uc "
import socket
listener = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
listener.bind(('0.0.0.0', $host_port))
while True:
    print(listener.recv(100))" >/dev/null

host="$(docker network inspect bridge --format '{{(index .IPAM.Config 0).Gateway}}'):$host_port"
gateway="$(address gateway browser-1)"
no_route="\"$(address gateway edge):4000\", \"$(address postgres db):5432\", \"$(address browser-worker-2 browser-2):9443\""
closed="\"$gateway:4000\", \"$gateway:4001\", \"browser-egress:9810\""
docker compose exec -T browser-worker-1 \
  python - "{\"no_route\": [$no_route], \"closed\": [$closed], \"host\": [\"$host\"]}" < browser-check/probe.py

docker compose exec -T gateway python -c "
import socket
socket.socket(socket.AF_INET, socket.SOCK_DGRAM).sendto(b'from-gateway', ('${host%:*}', $host_port))"
sleep 1
arrived="$(docker logs "$COMPOSE_PROJECT_NAME-host")"
[[ $arrived == *from-gateway* ]] || { echo "FAIL: the listener on the host does not work" >&2; exit 1; }
[[ $arrived != *from-worker* ]] || { echo "FAIL: a worker's datagram reached the host" >&2; exit 1; }
[[ $(docker compose logs browser-check-site) != *from-worker* ]] \
  || { echo "FAIL: the proxy passed a worker's datagram on" >&2; exit 1; }
echo "ok: a worker's datagram reaches neither the host nor a site"

docker compose exec -T gateway python - < browser-check/session.py
decisions="$(docker compose logs --no-log-prefix browser-egress | grep '"allow":' || true)"
for way in frame fetch redirect socket navigation; do
  asked="$(grep "\"$way.private.example.com" <<<"$decisions" || true)"
  [[ -n $asked && $asked != *'"allow":true'* ]] || { echo "FAIL: the proxy refuses a page's $way" >&2; exit 1; }
done
echo "ok: the proxy refused each of the page's requests to a private name"
