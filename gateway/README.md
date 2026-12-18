# webrouter-gateway

A self-hosted gateway in front of [WebRouter](https://github.com/Nimbleway/webrouter): one REST and MCP
endpoint for a team, with its own keys, budgets and configuration, calling the vendors with the
operator's keys. It is in development: this release holds the package, the `webrouter-gateway` command,
the `gateway.yaml` loader and its storage, and `up` answers health probes only.

WebRouter itself does not need it. `pip install webrouter` stays the whole install for calling vendors
directly from your own code or agent, with no database, server or migration.

## Install

```bash
uvx webrouter-gateway --help
pip install webrouter-gateway
```

From a checkout of the WebRouter repository, `uv sync --all-packages` installs both packages, and
`uv build --package webrouter-gateway` builds this wheel.

## Run

`webrouter-gateway up` opens the database (SQLite is created and migrated under its process lock;
PostgreSQL must first be brought up to date with `webrouter-gateway migrate`), then serves two listeners:
data on `127.0.0.1:4000` and admin on `127.0.0.1:4001`. Each answers `GET /healthz` (the process is
alive) and `GET /readyz` (200 once the database is ready, 503 again from the moment it is asked to stop).
The admin listener binds loopback only. The data listener binds anything else only when
`server.client_ip` is in forwarded mode and names the TLS proxy in front of it. The Gateway does not
terminate TLS itself. Both ports are bound before either serves, so a taken port stops the command with
exit code 1. A stop waits up to 10 seconds for open requests; a second signal stops at once.

To run it on a VM behind HTTPS with PostgreSQL, see [deploy/compose](https://github.com/Nimbleway/webrouter/tree/main/deploy/compose). The
image is built from `gateway/Dockerfile`.

## Configuration

Everything is optional. With no file, the Gateway uses its defaults and the `WEB_ROUTER_GATEWAY_*`
variables below. A file named by `--config` or `WEB_ROUTER_GATEWAY_CONFIG` adds the rest:

```yaml
server:
  data:  { host: 127.0.0.1, port: 4000 }
  admin: { host: 127.0.0.1, port: 4001 }
  client_ip: { mode: direct, trusted_proxies: [] }
database:
  url: env:WEB_ROUTER_GATEWAY_DATABASE_URL
secrets:
  master_key: file:/run/secrets/master
credentials:
  - { id: tavily-main, vendor: tavily, values: { api_key: env:TAVILY_API_KEY } }
credential_sets:
  - { id: default, members: [tavily-main] }
```

- **Secrets are references, never values.** A database or Redis URL, the master key and every
  credential value is `env:NAME` (an environment variable) or `file:/absolute/path` (a file whose
  contents are the secret). A literal value there is refused, and an error never repeats it.
- **The file is locked.** What it sets cannot be changed from the admin API, the admin MCP server or
  the CLI, so a team can keep it in git. In `credentials`, `credential_sets`, `lanes` and `teams` each
  entry the file defines is locked by its id, so entries added at runtime can sit beside them. A key
  set to `null` counts as left out.
- **Unknown keys are errors**, as are duplicate keys, duplicate ids and references to ids the file
  does not define.

`webrouter-gateway export-config` prints the effective configuration, with secrets still as
references, or every problem it found, by where it is and why: never by the offending value.

| Variable | Sets |
| --- | --- |
| `WEB_ROUTER_GATEWAY_CONFIG` | Path to `gateway.yaml` |
| `WEB_ROUTER_GATEWAY_HOST`, `_PORT` | `server.data` |
| `WEB_ROUTER_GATEWAY_ADMIN_HOST`, `_ADMIN_PORT` | `server.admin` |
| `WEB_ROUTER_GATEWAY_PUBLIC_URL` | `server.public_url` |
| `WEB_ROUTER_GATEWAY_CLIENT_IP_MODE`, `_TRUSTED_PROXIES` | `server.client_ip` (proxies comma-separated) |
| `WEB_ROUTER_GATEWAY_DATA_DIR` | `data_dir` |
| `WEB_ROUTER_GATEWAY_LOG_LEVEL`, `_LOG_FORMAT` | `logging` |
| `WEB_ROUTER_GATEWAY_DATABASE_URL` | `database.url`, as a reference to the variable |
| `WEB_ROUTER_GATEWAY_REDIS_URL` | `redis.url`, as a reference to the variable |
| `WEB_ROUTER_GATEWAY_MASTER_KEY`, `_MASTER_KEY_FILE` | `secrets.master_key` (set one, not both) |

A variable fills only what the file leaves out. One that disagrees with the file is an error rather
than a silent override. The four secret variables are the exception: when the file already gives a
reference for that setting, the file's reference is used and the variable is ignored.

## Reuse boundary

The Gateway is a consumer of WebRouter, never a part of it:

- The library never imports `web_router_gateway`, and its wheel is built from `src/web_router` alone.
  A library release never waits for a Gateway release.
- The Gateway uses only WebRouter's public API: no module or name that starts with an underscore.
  When it needs something the library does not expose, the library gains a public, provider-neutral
  hook that changes nothing for a caller who does not use it.
- SQL, authentication, team policy, migrations and deployment settings stay in the Gateway.
- Neither package depends on a hosted service or a private package. The Gateway declares its server
  dependencies itself and pins one WebRouter minor.

`tests/gateway/package/test_boundary.py` checks the first two rules on every change.

## License

Apache-2.0, as WebRouter.
