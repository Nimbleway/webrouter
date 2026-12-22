"""The event store tests run on the same migrated SQLite and PostgreSQL ledgers as the accounting invariants."""

from tests.gateway.accounting.conftest import store

__all__ = ["store"]
