"""``virtual_key`` and ``admin_key``: one table per plane, so a key can never open the other listener.

Each row is found by its public ``kid`` and holds only ``sha256(secret)``. During a rotation's grace
period the previous hash still opens it. A virtual key belongs to exactly one team; an admin key
carries its actor and space-separated scopes. A virtual key may list the address ranges it
accepts calls from. One a member made with their own credential names them in ``issued_by``.
"""

from __future__ import annotations

from sqlalchemy import Column, DateTime, Index, String, Table, Text

from web_router_gateway.storage.models.base import metadata

KID = 12
HASH = 64  # sha256, hex
NAME = 128


def _common() -> list[Column[object]]:
    return [
        Column("kid", String(KID), primary_key=True),
        Column("secret_hash", String(HASH), nullable=False),
        Column("previous_hash", String(HASH), nullable=True),
        Column("grace_until", DateTime(timezone=True), nullable=True),
        Column("expires_at", DateTime(timezone=True), nullable=True),
        Column("created_at", DateTime(timezone=True), nullable=False),
    ]


virtual_key = Table(
    "virtual_key",
    metadata,
    *_common(),
    Column("team", String(NAME), nullable=False),
    Column("owner", String(NAME), nullable=True),
    Column("alias", String(NAME), nullable=True),
    Column("disabled_at", DateTime(timezone=True), nullable=True),
    Column("deleted_at", DateTime(timezone=True), nullable=True),  # soft delete: the kid stays taken
    Column("allowed_cidrs", Text, nullable=True),  # space-separated ranges; NULL lets any address in
    Column("service_account", String(63), nullable=True),  # in this key's team; NULL for a person's key
    Column("issued_by", String(NAME), nullable=True),  # the member who made it; NULL for a key an admin made
    # A key's name is unique in its team, so the admin can address it by name.
    Index("uq_virtual_key_team_alias", "team", "alias", unique=True),
)

admin_key = Table(
    "admin_key",
    metadata,
    *_common(),
    Column("actor", String(NAME), nullable=False),
    Column("scopes", Text, nullable=False, server_default=""),
    Column("revoked_at", DateTime(timezone=True), nullable=True),
)
