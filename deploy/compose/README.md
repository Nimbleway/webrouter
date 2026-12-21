# WebRouter Gateway on one VM, with Docker Compose

The self-hosted Gateway behind HTTPS, with PostgreSQL, on a single host. In development: the Gateway
serves no routes yet: the health probes, REST, MCP and admin routes come in later releases, and the checks here use the probes.

```
internet ──443──▶ caddy ──edge──▶ gateway :4000 (data)        ──db──▶ postgres
                  (TLS)                    127.0.0.1:4001 (admin, inside the container only)
```

| Service | What it does |
| --- | --- |
| `caddy` | Terminates HTTPS and proxies the data routes (`/v1`, `/mcp`, `/healthz`, `/readyz`) to the Gateway. The only service with published ports. Every other path gets a 404. |
| `migrate` | Runs `webrouter-gateway migrate` and exits. The Gateway starts only after it succeeds. |
| `gateway` | Runs `webrouter-gateway up`. The data listener takes plain HTTP from Caddy alone. The admin listener binds the container's own loopback, so no network reaches it. |
| `postgres` | PostgreSQL 17 on an internal network with no route out. Compose uses PostgreSQL even on one host, so capacity can be added later without moving data. |

## Run it

From this folder, with Docker and Compose v2.24 or later:

```bash
./init-secrets.sh
docker compose up -d --wait
curl https://localhost/readyz --cacert <(docker compose exec caddy cat /data/caddy/pki/authorities/local/root.crt)
```

`init-secrets.sh` writes the PostgreSQL password and the Gateway's database URL into `secrets/`. It runs
once and keeps an existing password, because the database volume was created with it. Back `secrets/` up
apart from the volumes. The Gateway reads the URL from a file (`database.url: file:/run/secrets/database_url`),
so the password is never in the environment or the logs.

For a real host, point a DNS name at it and set that name. Caddy then gets a certificate from Let's
Encrypt on first start, and needs ports 80 and 443 open:

```bash
WEB_ROUTER_GATEWAY_DOMAIN=webrouter.example.com docker compose up -d --wait
```

With the default, `localhost`, Caddy signs the certificate with its own local CA. `WEB_ROUTER_GATEWAY_HTTP_PORT`
and `WEB_ROUTER_GATEWAY_HTTPS_PORT` change the published ports.

## Configure it

- `gateway.yaml` is mounted read-only. What it sets cannot be changed at runtime, so it can stay in git.
  Add credentials, lanes and teams there (see [the Gateway README](../../packages/webrouter-gateway/README.md)).
- Vendor keys go in `gateway.env`, one `NAME=value` per line, and gateway.yaml refers to them as
  `env:NAME`. That file and `secrets/` are in `.gitignore`. The image holds no key.
- Durable state lives in named volumes: `postgres-data`, `gateway-data` (the Gateway's data folder) and
  `caddy-data` (certificates and Caddy's CA). `docker compose down` keeps them. `down -v` deletes them.
- The Gateway trusts forwarded client addresses from Caddy's fixed address (`172.31.240.2` on the `edge`
  network) and nowhere else, and Caddy replaces any `X-Forwarded-For` a client sends. If that subnet clashes
  with one of yours, change it in `compose.yaml` and `gateway.yaml` together.

## Reach the admin listener

It listens only inside the Gateway's container. Reach it from the host:

```bash
docker compose exec gateway python -c "import urllib.request as u; print(u.urlopen('http://127.0.0.1:4001/readyz').read())"
```

From another machine, open an SSH session to the host first. The admin port is never published.

## Call it from a second host

Any machine that resolves the domain reaches the data routes through Caddy and nothing else:

```bash
curl https://webrouter.example.com/readyz         # {"status":"ready"}
curl -o /dev/null -w '%{http_code}\n' https://webrouter.example.com/admin/v1   # 404
nc -vz webrouter.example.com 4001                  # fails: port 4001 is not published
```

## Check it

`./smoke.sh` runs the whole check on a throwaway project (ports 8080 and 8443) and removes it afterwards:
a start from empty volumes, TLS verified against Caddy's CA and refused without it, the admin listener
unreachable through Caddy, from the edge network and from a second container on the public network,
a restart that keeps the schema, and an image that holds exactly the locked dependencies and the same
Gateway files as a wheel built locally with `uv build --package webrouter-gateway`. `KEEP=1 ./smoke.sh`
leaves the project running. It uses the same fixed `edge` subnet as the real stack, so stop a running
deployment on the same host before running it.

## Build the image

```bash
docker build -f packages/webrouter-gateway/Dockerfile -t webrouter-gateway:local .   # from the repository root
```

`docker compose build` does the same. The image runs as uid 10001, holds no browser, and installs both
wheels from `uv.lock`. Set `WEB_ROUTER_GATEWAY_IMAGE` to run another tag.
