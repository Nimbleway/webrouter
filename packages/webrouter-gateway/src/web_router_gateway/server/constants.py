"""Exit codes and messages of the Gateway's listeners."""

from __future__ import annotations

EXIT_LISTENER = 1

# How long a stop, or a second one, waits for open requests before cancelling them.
GRACEFUL_SHUTDOWN_SECONDS = 10
CUT_OFF_SETTLE_SECONDS = 10
"""How long ``up`` waits, once its listeners stop, for each cut-off call to settle or give back its hold."""
RECOVERY_INTERVAL_SECONDS = 60
"""How often ``up`` charges the budget holds a crashed call left behind, after its first pass at startup."""
KEEP_ALIVE_SECONDS = 620
"""How long an idle connection stays open. A proxy in front must drop its own sooner, or it may send a request
on one the Gateway is closing and answer 502; 620 is above the 600 seconds of Google Cloud's load balancers."""

UP_HELP = (
    "Serve the data and admin listeners. SQLite is migrated under its process lock first; "
    "PostgreSQL must already be migrated with `migrate`."
)
MSG_PUBLIC_BIND = (
    "{field} binds {host}, which is not loopback, and server.client_ip.mode is direct: "
    "put the Gateway behind a TLS proxy and set server.client_ip to forwarded with that proxy's address, "
    "or bind 127.0.0.1"
)
MSG_ADMIN_BIND = (
    "server.admin binds {host}, which is not loopback: the admin listener serves loopback only, "
    "so reach it over SSH or from inside its container"
)
MSG_CANNOT_BIND = "cannot listen for {field} on {host}:{port}: {reason}"
MSG_SAME_SOCKET = (
    "server.data ({data}) and server.admin ({admin}) would share a socket; give the admin listener its own port"
)
MSG_UNSET_VARIABLE = (
    "warning: {name} is not set or is empty, so every call that leases a credential set holding credential "
    "{owner} fails until up restarts with it set"
)
MSG_UNSET_PROFILE_VARIABLE = (
    "warning: {name} is not set or is empty, so routing profile {owner} cannot run until up restarts with it set"
)
MSG_SERVING = "serving data on {data} and admin on {admin}, schema version {version}"
