"""What every probe reports about the environment it ran in: where web_router came from and what is installed.

The probes run inside the clean venv, never against the checkout, and print one JSON object on stdout.
"""

from __future__ import annotations

import _socket
import importlib.metadata
import importlib.util
import json
import os
import re
import socket
import sys
from typing import Any

# Gateway and server-side packages the standalone library must never need. Names are canonical (PEP 503).
FORBIDDEN_DISTRIBUTIONS = frozenset(
    {
        "webrouter-gateway",
        "web-router-gateway",
        "sqlalchemy",
        "alembic",
        "psycopg",
        "psycopg2",
        "psycopg2-binary",
        "asyncpg",
        "aiosqlite",
        "redis",
        "fastapi",
    }
)
NETGUARD = "_web_router_standalone_netguard"
# Modules whose import would mean Gateway code, a database or a server started in a direct call.
FORBIDDEN_MODULES = frozenset(
    {
        "web_router_gateway",
        "sqlite3",
        "sqlalchemy",
        "alembic",
        "psycopg",
        "psycopg2",
        "asyncpg",
        "aiosqlite",
        "redis",
        "fastapi",
        "uvicorn",
        "starlette",
    }
)


def canonical(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def environment() -> dict[str, Any]:
    """Where web_router was imported from, the installed distributions, and the Gateway's absence."""
    import web_router

    installed = sorted({canonical(dist.metadata["Name"]) for dist in importlib.metadata.distributions()})
    return {
        "python": sys.version.split()[0],
        "web_router_file": os.path.realpath(web_router.__file__),
        "web_router_version": web_router.__version__,
        "distributions": installed,
        "forbidden_distributions": sorted(FORBIDDEN_DISTRIBUTIONS.intersection(installed)),
        "gateway_importable": importlib.util.find_spec("web_router_gateway") is not None,
        "net_guard": NETGUARD in sys.modules and socket.socket.connect is not _socket.socket.connect,
    }


def loaded_forbidden_modules() -> list[str]:
    return sorted({name.split(".")[0] for name in sys.modules} & FORBIDDEN_MODULES)


def emit(report: dict[str, Any]) -> None:
    json.dump(report, sys.stdout, sort_keys=True)
    sys.stdout.write("\n")
