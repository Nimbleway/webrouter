"""``team``, ``team_member`` and ``service_account``: who a virtual key's spend and access belong to.

A team is soft deleted, so its id stays taken: its old keys keep their names in it. A team set in
gateway.yaml gets its row the first time anything is written to it. Membership alone grants nothing:
an admin may issue a member a credential (``member_key``). A service account belongs to one team and
holds keys for it rather than for a named person; revoking it disables them.
"""

from __future__ import annotations

from sqlalchemy import Column, DateTime, ForeignKey, String, Table

from web_router_gateway.storage.models.base import metadata
from web_router_gateway.storage.models.keys import NAME

ACCOUNT = 63  # a service account's name follows the key-name rule

team = Table(
    "team",
    metadata,
    Column("id", String(NAME), primary_key=True),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("deleted_at", DateTime(timezone=True), nullable=True),
)

team_member = Table(
    "team_member",
    metadata,
    Column("team", String(NAME), ForeignKey("team.id"), primary_key=True),
    Column("member", String(NAME), primary_key=True),
    Column("created_at", DateTime(timezone=True), nullable=False),
)

service_account = Table(
    "service_account",
    metadata,
    Column("team", String(NAME), ForeignKey("team.id"), primary_key=True),
    Column("name", String(ACCOUNT), primary_key=True),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("revoked_at", DateTime(timezone=True), nullable=True),
)
