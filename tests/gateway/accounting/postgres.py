"""A scratch PostgreSQL schema per accounting test, on the server ``tests.gateway.postgres`` finds."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager

from tests.gateway.accounting.db import connect_postgres


@contextmanager
def scratch_schema(url: str, prefix: str) -> Iterator[str]:
    """Create an empty schema, yield its name, and drop it on the way out, even when setup inside fails.

    Close every connection that uses the schema before leaving the block, so the
    drop does not wait on their locks.
    """
    name = f"{prefix}_{uuid.uuid4().hex[:12]}"
    admin = connect_postgres(url, "public")
    try:
        admin.execute(f'CREATE SCHEMA "{name}"')
        admin.commit()
        try:
            yield name
        finally:
            admin.execute(f'DROP SCHEMA "{name}" CASCADE')
            admin.commit()
    finally:
        admin.close()
