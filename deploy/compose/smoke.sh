#!/usr/bin/env bash
# The acceptance run for this deployment, on a throwaway Compose project: start from nothing, check
# TLS, check that nothing public reaches the admin listener, restart on the same volumes, and check
# the image holds what a local install of the locked wheels holds. KEEP=1 leaves the project running.
set -euo pipefail
cd "$(dirname "$0")"

: "${WEB_ROUTER_GATEWAY_MASTER_KEY:?set a throwaway key for this run: WEB_ROUTER_GATEWAY_MASTER_KEY=\$(openssl rand -base64 32) ./smoke.sh}"
# Fixed, never taken from the caller: `down -v` below must never reach a real deployment's project,
# and the build must never overwrite its image tag. COMPOSE_FILE also keeps an override file from adding
# a real deployment's volumes to this project.
export COMPOSE_PROJECT_NAME=webrouter-gateway-smoke
export COMPOSE_FILE=compose.yaml
export WEB_ROUTER_GATEWAY_IMAGE=webrouter-gateway:smoke
export WEB_ROUTER_GATEWAY_DOMAIN=localhost
export WEB_ROUTER_GATEWAY_HTTP_PORT=8080
export WEB_ROUTER_GATEWAY_HTTPS_PORT=8443
base="https://localhost:${WEB_ROUTER_GATEWAY_HTTPS_PORT}"
image="$WEB_ROUTER_GATEWAY_IMAGE"
ready='{"status": "ready"}'  # the body /readyz sends once the Gateway serves
work="$(mktemp -d)"
chmod 755 "$work"  # the image reads it as its own user; it holds no secret, only the CA cert and file lists

compose() { docker compose --profile check "$@"; }
cleanup() {
  [[ "${KEEP:-0}" == 1 ]] || compose down -v --remove-orphans >/dev/null 2>&1 || true
  rm -rf "$work"
}
trap cleanup EXIT
fail() { echo "FAIL: $*" >&2; exit 1; }
pass() { echo "ok: $*"; }
fetch() { curl -sS --max-time 5 -o /dev/null -w '%{http_code}' "$@" || true; }
unreachable() { ! "$@" >/dev/null 2>&1; }

./init-secrets.sh >/dev/null
compose build --quiet gateway
compose down -v --remove-orphans >/dev/null 2>&1 || true

# 1. From nothing: migrate creates the schema, then the Gateway and Caddy become healthy.
compose up -d --wait --quiet-pull
compose logs migrate | grep -c "migrated .* to schema version" >/dev/null || fail "migrate did not create the schema"
# A malformed master key stops `up` with code 2 before it opens the database, and is never printed.
# The time limit makes an `up` that accepts the key and serves fail here instead of hanging the run.
bad_key=not-a-master-key code=0
limit() {  # SIGTERM after $1 seconds: the docker CLI ignores SIGALRM
  local seconds=$1 pid timer code=0
  shift
  "$@" & pid=$!
  { sleep "$seconds"; kill "$pid"; } >/dev/null 2>&1 & timer=$!
  wait "$pid" || code=$?
  kill "$timer" 2>/dev/null || true
  return "$code"
}
out="$(limit 60 docker compose run --rm --no-deps -T -e WEB_ROUTER_GATEWAY_MASTER_KEY="$bad_key" gateway up 2>&1)" ||
  code=$?
[[ $code == 2 && $out == *"must be 32 random"* && $out != *"$bad_key"* ]] || fail "up accepted a malformed key"
pass "fresh start: migrate created the schema, every service is healthy, a malformed key is refused"

# 2. TLS: Caddy's local CA signs localhost; without that CA the certificate is refused.
compose cp caddy:/data/caddy/pki/authorities/local/root.crt "$work/root.crt" >/dev/null
[[ "$(curl -sS --cacert "$work/root.crt" "$base/readyz")" == "$ready" ]] || fail "readyz over HTTPS"
unreachable curl -sS --max-time 5 "$base/readyz" || fail "an untrusted certificate was accepted"
[[ "$(fetch "http://localhost:${WEB_ROUTER_GATEWAY_HTTP_PORT}/readyz")" == 308 ]] || fail "HTTP is not redirected"
pass "TLS: verified against Caddy's CA, refused without it, HTTP redirects to HTTPS"

# 3. Admin isolation, from the public side, from Caddy's own network, and from a second host.
[[ "$(fetch --cacert "$work/root.crt" "$base/admin/v1")" == 404 ]] || fail "Caddy proxied an admin path"
[[ "$(fetch --cacert "$work/root.crt" -X POST "$base/v1/search")" == 401 ]] || fail "a REST call without a key"
compose exec -T caddy wget -q -T 3 -O /dev/null http://gateway:4000/healthz || fail "Caddy cannot reach data"
unreachable compose exec -T caddy wget -q -T 3 -O /dev/null http://gateway:4001/healthz ||
  fail "the admin listener is reachable from the edge network"
compose exec -T outside sh -c 'cat > /tmp/root.crt' < "$work/root.crt"
outside() { compose exec -T outside curl -sS --max-time 5 "$@"; }
[[ "$(outside --cacert /tmp/root.crt --connect-to localhost:443:caddy:443 https://localhost/readyz)" \
  == "$ready" ]] || fail "the second host cannot reach the data routes"
unreachable outside http://gateway:4001/healthz || fail "the second host reached the admin listener"
unreachable outside http://gateway:4000/healthz || fail "the second host bypassed Caddy"
admin_probe="import urllib.request as u; print(u.urlopen('http://127.0.0.1:4001/readyz').read().decode())"
[[ "$(compose exec -T gateway python -c "$admin_probe")" == "$ready" ]] ||
  fail "the admin listener does not answer on the container's loopback"
pass "admin: 404 through Caddy, refused from edge and a second host, on loopback; REST without a key: 401"

# 4. Restart on the same volumes: the schema is kept and nothing is migrated again.
compose down >/dev/null 2>&1
compose up -d --wait
compose logs migrate | grep -c "already at schema version" >/dev/null || fail "the schema did not survive the restart"
[[ "$(curl -sS --cacert "$work/root.crt" "$base/readyz")" == "$ready" ]] || fail "readyz after restart"
pass "restart: schema and certificate authority kept, ready again"

# 5. The image installs exactly the locked distributions, and the Gateway wheel built here byte for byte
#    (the files the installer writes itself, such as the console script, aside).
in_image() { docker run -i --rm -v "$work:/work:ro" --entrypoint python "$image" -; }
in_image > "$work/image.txt" <<'PY'
import importlib.metadata as m
names = (f"{d.name.lower().replace('_', '-')}=={d.version}" for d in m.distributions())
print("\n".join(sorted(names)))
PY
# The lockfile's lines for this package, with each marker evaluated on the image's own platform.
(cd ../.. && uv export --frozen --no-dev --package webrouter-gateway --no-hashes --no-header \
  --no-annotate --no-emit-workspace) > "$work/export.txt"
in_image > "$work/locked.txt" <<'PY'
from packaging.requirements import Requirement
reqs = [Requirement(line) for line in open("/work/export.txt").read().splitlines() if line.strip()]
kept = (f"{r.name.lower().replace('_', '-')}{r.specifier}" for r in reqs if not r.marker or r.marker.evaluate())
print("\n".join(sorted(kept)))
PY
grep -vE '^webrouter(-gateway)?==' "$work/image.txt" | diff - "$work/locked.txt" || fail "image and lockfile differ"
(cd ../.. && uv build --quiet --package webrouter-gateway --wheel -o "$work/dist")
unzip -p "$work"/dist/webrouter_gateway-*.whl '*.dist-info/RECORD' | grep -v '/RECORD,' | sort > "$work/wheel.txt"
echo 'import importlib.metadata as m; print(m.distribution("webrouter-gateway").read_text("RECORD"))' | in_image |
  grep -vE '^\.\./|/(RECORD|INSTALLER|REQUESTED|direct_url\.json|uv_build\.json|uv_cache\.json),|^$' | sort > "$work/installed.txt"
diff "$work/wheel.txt" "$work/installed.txt" || fail "the image's Gateway files differ from the wheel built here"
pass "image: $(wc -l < "$work/locked.txt" | tr -d ' ') locked dependencies, Gateway files identical to the local wheel"
