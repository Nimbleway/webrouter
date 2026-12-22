"""``request_claim``: one row per idempotent paid call, written before any provider is called.

A row is scoped to the virtual key's ``kid`` (which survives a rotation), the operation and a hash
of the client's idempotency key, and that triple is unique, so two racing duplicates cannot both
insert. It keeps only metadata: an HMAC of the request, a lease, the original request ID and, once
done, the status code. The response body is never stored.
"""

from __future__ import annotations

from sqlalchemy import Column, DateTime, Index, Integer, String, Table, UniqueConstraint

from web_router_gateway.storage.models.base import metadata
from web_router_gateway.storage.models.keys import HASH, KID, NAME

REQUEST_ID = 32  # uuid4 hex
OPERATION = 32
HMAC_KEY_ID = 16
STATE = 16
CODE = 64

request_claim = Table(
    "request_claim",
    metadata,
    Column("request_id", String(REQUEST_ID), primary_key=True),
    Column("kid", String(KID), nullable=False),
    Column("team", String(NAME), nullable=False),
    Column("operation", String(OPERATION), nullable=False),
    Column("key_hash", String(HASH), nullable=False),
    Column("request_hmac", String(HASH), nullable=False),
    # Which HMAC key signed the request, so a claim made before a master-key rotation still verifies.
    Column("hmac_key_id", String(HMAC_KEY_ID), nullable=False),
    Column("state", String(STATE), nullable=False),
    Column("lease_until", DateTime(timezone=True), nullable=False),
    # Raised whenever another worker takes the claim over, so a stale holder cannot dispatch or finish it.
    Column("lease_token", Integer, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("completed_at", DateTime(timezone=True), nullable=True),
    Column("status_code", Integer, nullable=True),
    Column("error_code", String(CODE), nullable=True),
    # When a finished claim may go; an unresolved claim is never purged, whatever this says.
    Column("retain_until", DateTime(timezone=True), nullable=False),
    UniqueConstraint("kid", "operation", "key_hash", name="uq_request_claim_scope"),
    Index("ix_request_claim_retain_until", "retain_until"),
)
