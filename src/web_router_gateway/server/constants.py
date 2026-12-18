"""Paths, exit codes and messages of the Gateway's listeners."""

from __future__ import annotations

HEALTH_PATH = "/healthz"
READY_PATH = "/readyz"

STATUS_OK = "ok"
STATUS_READY = "ready"
STATUS_STARTING = "starting"
STATUS_DRAINING = "draining"

EXIT_STORE = 1
EXIT_LISTENER = 1

UP_HELP = (
    "Serve the data and admin listeners. SQLite is migrated under its process lock first; "
    "PostgreSQL must already be migrated with `migrate`."
)
MSG_PUBLIC_BIND = (
    "{field} binds {host}, which is not loopback, and server.client_ip.mode is direct: "
    "put the Gateway behind a TLS proxy and set server.client_ip to forwarded with that proxy's address, "
    "or bind 127.0.0.1"
)
MSG_SAME_SOCKET = "server.data and server.admin both bind {host}:{port}; give the admin listener its own port"
MSG_SERVING = "serving data on {data} and admin on {admin}, schema version {version}"
