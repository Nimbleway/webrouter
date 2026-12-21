"""``webrouter-gateway migrate``: bring the database to this release's schema, then stop."""

from __future__ import annotations

import argparse
import sys

from web_router_gateway.config import load_config
from web_router_gateway.constants import PROG
from web_router_gateway.storage.errors import GatewayStoreError
from web_router_gateway.storage.store import open_store
from web_router_gateway.storage.url import describe

EXIT_STORE = 1
HELP = (
    "Create or upgrade the database schema, then exit. Safe to repeat; run it before starting a new "
    "release on PostgreSQL (a Helm hook or a Compose init service)."
)


def run_migrate(args: argparse.Namespace) -> int:
    loaded = load_config(args.config)
    try:
        with open_store(loaded.config, migrate_schema=True) as store:
            where = describe(store.url)
            version = store.state.schema_version
            if store.migrated:
                print(f"{PROG}: migrated {where} to schema version {version}")
            else:
                print(f"{PROG}: {where} is already at schema version {version}")
    except GatewayStoreError as exc:
        print(f"{PROG}: {exc}", file=sys.stderr)
        return EXIT_STORE
    return 0
