# WebRouter Gateway on one VM, with Docker Compose

The self-hosted Gateway behind HTTPS, with PostgreSQL, on a single host. The Gateway is in development.
Its data listener serves the REST API under `/v1` and MCP at `/mcp` to callers with a virtual key, and the
health probes. Its admin listener serves the key API and metrics.

```
internet ──443──▶ caddy ──edge──▶ gateway :4000 (data)        ──db──▶ postgres
                  (TLS)                    127.0.0.1:4001 (admin, inside the container only)
```

| Service | What it does |
| --- | --- |
| `caddy` | Terminates HTTPS and proxies the data routes (`/v1`, `/mcp`, `/healthz`, `/readyz`) to the Gateway. The only service with published ports. Every other path gets a 404. |
| `migrate` | Runs `webrouter-gateway migrate` and exits. The Gateway starts only after it succeeds. |
| `gateway` | Runs `webrouter-gateway up`. The data listener takes plain HTTP from Caddy alone, and listens on the `edge` network only. The admin listener binds the container's own loopback, so no network reaches it. |
| `postgres` | PostgreSQL 17 on an internal network with no route out. Compose uses PostgreSQL even on one host, so capacity can be added later without moving data. |

## Run it

From this folder, with Docker and Compose v2.24 or later:

```bash
./init-secrets.sh
export WEB_ROUTER_GATEWAY_MASTER_KEY='<your master key>'
docker compose up -d --wait
docker compose exec -T caddy cat /data/caddy/pki/authorities/local/root.crt > root.crt
curl https://localhost/readyz --cacert root.crt
```

`init-secrets.sh` writes the PostgreSQL password and the Gateway's database URL into `secrets/`. It runs
once and keeps an existing password, because the database volume was created with it. Back `secrets/` up
apart from the volumes. If it is lost, restore it from that backup: a new password does not open the
existing database volume. The Gateway reads the URL from a file (`database.url: file:/run/secrets/database_url`),
so the password is never in the environment or the logs.

The Gateway also needs a master key: 32 random bytes in base64. Create it once with
`openssl rand -base64 32`, and keep it in your secret manager, apart from `secrets/` and the volumes.
Export it in every shell that runs `docker compose`. Compose also reads it from a `.env` file in this
folder, and with neither, it stops and names the variable. With a malformed key, `up` exits with code 2
before it opens the database, so the Gateway never becomes healthy and Docker keeps restarting it, and
`docker compose logs gateway` names the problem. The Gateway never creates or replaces the key. Once
it encrypts credentials, the Gateway refuses any other key: to change it, follow the rotation steps under
[Configure it](#configure-it).

These steps run the project `webrouter-gateway` with the image tag `webrouter-gateway:local`. Compose
builds that tag when it is missing, and `--build` replaces it. Set `COMPOSE_PROJECT_NAME` and
`WEB_ROUTER_GATEWAY_IMAGE` to use others. Only one such stack runs on a host at a time: the `edge`
network has the fixed subnet 172.31.240.0/29, and a second one cannot take it.

For a real host, point a DNS name at it and set that name. Caddy then gets a certificate from Let's
Encrypt on first start, and needs ports 80 and 443 open:

```bash
export WEB_ROUTER_GATEWAY_DOMAIN=webrouter.example.com
docker compose up -d --wait
```

Export it in every shell that runs `docker compose`, or put it in the `.env` file. Without it, the next
`up` recreates Caddy for `localhost`. With the default, `localhost`, Caddy signs the certificate with its
own local CA. `WEB_ROUTER_GATEWAY_HTTP_PORT` and `WEB_ROUTER_GATEWAY_HTTPS_PORT` change the published
ports. Caddy's redirect from HTTP always points at port 443, so with another HTTPS port, give clients
the `https://` address and its port.

## Make a first call

A fresh stack holds no vendor key. Until `gateway.yaml` defines a credential set, a search with a valid
virtual key gets a 503 `credentials_unavailable`. These steps make one search through Exa, which bills it
to your Exa key:

1. Add the key to `gateway.env` in this folder, as one line: `EXA_API_KEY=<your Exa key>`.
2. Add a credential and a credential set to `gateway.yaml`:

   ```yaml
   credentials:
     - { id: exa-main, vendor: exa, values: { api_key: env:EXA_API_KEY } }
   credential_sets:
     - { id: default, members: [exa-main] }
   ```

3. Load both files: `docker compose up -d --wait`.
4. Create a virtual key that may spend at most $1 a day. The command prints it once:
   `docker compose exec -T gateway webrouter-gateway admin keys create first-key --limit 1 --period day`.
   Spend is counted only against a budget, so `keys usage` shows none for a key without one.
5. Call `/v1/search` with that key and the `root.crt` saved above:

   ```bash
   curl https://localhost/v1/search --cacert root.crt \
     -H "Authorization: Bearer <the virtual key>" -H 'content-type: application/json' -d '{"query": "hello"}'
   ```

   With your own domain, call its `https://` address instead and leave out `--cacert`: its certificate
   comes from Let's Encrypt.
6. See what the key spent: `docker compose exec -T gateway webrouter-gateway admin keys usage first-key`.

With Exa as the only backend, an extract call needs `"format": "text"` or `"vendor": "exa"`. Exa
returns page text, not markdown, and without either the call gets a 422 `no_backend_configured`.

## Configure it

- `gateway.yaml` is mounted read-only. What it sets cannot be changed at runtime, so it can stay in git.
  Add credentials, lanes and teams there (see [the Gateway README](../../packages/webrouter-gateway/README.md)).
  After an edit to `gateway.yaml` alone, run `docker compose restart gateway`: `up -d` does not restart
  it for a changed file.
- For a new `stored: true` credential, store its value before that restart:
  `docker compose run --rm -T gateway set-credential exa-main api_key < key.txt`. Then run
  `docker compose run --rm -T gateway check-credentials`. While the database holds no stored credential
  at all, a missing value makes the Gateway exit and restart again and again. Once it holds one, a
  missing value still lets the Gateway start, and calls through a credential set that holds it fail.
  `run` needs a free address on the small `edge` network. If it fails with "no available IPv4
  addresses", stop another container on that network, or the Gateway, and run it again.
- Vendor keys go in `gateway.env`, one `NAME=value` per line, and gateway.yaml refers to them as
  `env:NAME`. That file and `secrets/` are in `.gitignore`. The image holds no key.
- Run `chmod 600 gateway.env`, and the same on `.env` if you create one. With a usual umask, other users
  on the host can read a new file, unlike `secrets/`. Compose still reads them as you.
- After a change to `gateway.env`, run `docker compose up -d --wait`. It recreates the Gateway, which
  reads both files again. `restart` keeps the old container, so it never sees the new key.
- To [rotate the master key](../../packages/webrouter-gateway/README.md#rotate-the-master-key), use variables,
  not the `file:` references shown there: no master key is mounted under `/run/secrets`. Add the old key to
  `gateway.env` as `OLD_MASTER_KEY=<your old master key>`, and this to `gateway.yaml`:

  ```yaml
  secrets:
    previous_master_key: env:OLD_MASTER_KEY
  ```

  Set `WEB_ROUTER_GATEWAY_MASTER_KEY` to the new key wherever you set it now, and run
  `docker compose up -d --wait`. Then run `docker compose exec -T gateway webrouter-gateway rotate-master-key`.
  After the wait described there, remove both additions, run
  `docker compose run --rm -T gateway check-credentials`, then `docker compose up -d --wait` again.
- Durable state lives in named volumes: `postgres-data` and `caddy-data` (certificates and Caddy's
  CA). `docker compose down` keeps them. `down -v` deletes them.
- The Gateway trusts forwarded client addresses from Caddy's fixed address (`172.31.240.2` on the `edge`
  network) and nowhere else, and Caddy replaces any `X-Forwarded-For` a client sends. If that subnet clashes
  with one of yours, change it in `compose.yaml` and `gateway.yaml` together.
- Caddy sets no read, write or response timeout, so it waits for a call as long as the Gateway does. A
  load balancer or proxy in front of Caddy must wait longer than a call can last; see
  [Proxies in front](../../packages/webrouter-gateway/README.md#proxies-in-front) in the Gateway's README.

## Local browsers

Browser workers are an optional second file: see [BROWSERS.md](BROWSERS.md).

## Back up and restore

Back up the database with `pg_dump`, to a folder outside this checkout:

```bash
mkdir -p ~/backups
(umask 077 && docker compose exec -T postgres pg_dump -U gateway -Fc gateway > ~/backups/gateway.dump)
```

The `umask 077` makes the dump readable only by you. The parentheses keep it from changing your shell's
umask.

The dump holds the hashed keys, budgets, spend records, the domains each call reached and the stored
credentials. The credentials stay encrypted with the master key, but treat the dump as sensitive.
`*.dump` is in `.gitignore`, so a dump written here is not committed by accident.

To restore, use a stack with the same `secrets/` and master key, and an empty database volume:

```bash
docker compose up -d --wait postgres
docker compose exec -T postgres pg_restore -U gateway -d gateway --clean --if-exists < ~/backups/gateway.dump
docker compose up -d --wait
```

## Upgrade

1. Back up the database, as above.
2. Pull the new version: `git pull --autostash`. It sets your edits to files such as `gateway.yaml` aside, then
   puts them back. A plain `git pull` stops when the new version changes a file you edited.
   If it prints `Applying autostash resulted in conflicts`, fix that before step 3. `git status` lists each
   file in conflict as `both modified`. In each, keep the settings you want and delete the `<<<<<<<`, `=======`
   and `>>>>>>>` lines. Run `git restore --staged <file>` for each file. Then run `git stash drop` once, to
   delete the spare copy of your edits.
   If you committed your edits, use `git pull --rebase --autostash`. On a conflict, delete the same lines, then
   run `git add <file>` for each file and `git rebase --continue`.
3. Rebuild and restart: `docker compose up -d --build --wait`. Without `--build`, Compose keeps running
   the image it built before, with no error. `migrate` brings the schema up to date before the Gateway
   starts.

## Reach the admin listener

It listens only inside the Gateway's container. Reach it from the host:

```bash
docker compose exec gateway python -c "import urllib.request as u; print(u.urlopen('http://127.0.0.1:4001/readyz').read())"
```

From another machine, open an SSH session to the host first. The admin port is never published.

## Call it from a second host

Any machine that resolves the domain reaches the data routes through Caddy and nothing else:

```bash
curl https://webrouter.example.com/readyz         # {"status": "ready"}
curl -o /dev/null -w '%{http_code}\n' https://webrouter.example.com/admin/v1   # 404
nc -vz webrouter.example.com 4001                  # fails: port 4001 is not published
```

## Check it

`WEB_ROUTER_GATEWAY_MASTER_KEY=$(openssl rand -base64 32) ./smoke.sh` needs `curl` on the host. It runs
five checks on a throwaway project (ports 8080 and 8443) with a throwaway key, then removes it:

1. A start from empty volumes: `migrate` creates the schema and every service becomes healthy. `up`
   refuses a malformed master key with code 2.
2. TLS: verified against Caddy's CA, refused without it, and HTTP redirects to HTTPS.
3. The admin listener: unreachable through Caddy, from the edge network and from a second container.
   A REST call through Caddy without a virtual key gets a 401.
4. A restart on the same volumes keeps the schema.
5. The image holds exactly the locked dependencies, and the same Gateway files as a local
   `uv build --package webrouter-gateway` wheel.

The run always uses the project `webrouter-gateway-smoke`, the image tag `webrouter-gateway:smoke` and
`compose.yaml` alone, whatever the shell exports or an override file adds. So it never removes a real
deployment's volumes or replaces its image. It needs `uv` and `unzip` on the host and leaves the
`webrouter-gateway:smoke` image behind. It fails when `gateway.yaml` has a `stored: true` credential,
because its new database holds none.
`KEEP=1 ./smoke.sh` leaves the project running. It uses the same fixed `edge` subnet as the real stack, so stop a running
deployment on the same host before running it.

## Build the image

```bash
docker build -f packages/webrouter-gateway/Dockerfile -t webrouter-gateway:local .   # from the repository root
```

`docker compose build` does the same, but Compose reads the whole file first, so
`WEB_ROUTER_GATEWAY_MASTER_KEY` must be set, as above. The image runs as uid 10001, holds no browser, and installs both
wheels from `uv.lock`. Set `WEB_ROUTER_GATEWAY_IMAGE` to run another tag. To build this image alone, name
`migrate`, the service that builds it: `docker compose build gateway` builds nothing.
