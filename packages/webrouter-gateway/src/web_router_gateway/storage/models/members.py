"""``member_key``: the credential with which a team member manages their own keys, and the terms it was issued on.

A membership has one row, found by the credential's public ``kid`` and holding only ``sha256(secret)``. Issuing
again replaces the kid, the secret and the terms. A revoked row stays: the member's keys still spend against its
budget, whose windows live in ``budget_windows`` under :func:`member_budget_id`.
"""

from __future__ import annotations

import hashlib

from sqlalchemy import BigInteger, Column, DateTime, ForeignKey, Integer, String, Table, UniqueConstraint

from web_router_gateway.storage.models.base import metadata
from web_router_gateway.storage.models.keys import HASH, KID, NAME

member_key = Table(
    "member_key",
    metadata,
    Column("kid", String(KID), primary_key=True),
    Column("secret_hash", String(HASH), nullable=False),
    Column("team", String(NAME), ForeignKey("team.id"), nullable=False),
    Column("member", String(NAME), nullable=False),
    Column("max_keys", Integer, nullable=False),
    Column("period", String(8), nullable=False),
    Column("limit_micros", BigInteger, nullable=False),
    Column("expires_at", DateTime(timezone=True), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("revoked_at", DateTime(timezone=True), nullable=True),
    UniqueConstraint("team", "member"),
)


def member_budget_id(team: str, member: str, period: str) -> str:
    """The ``budget_windows.budget_id`` of the budget a member's keys share for ``period``.

    It names the membership and not the credential, so a new secret never resets the spend. The two names together
    can be longer than the column, so they are hashed; a team id never holds the NUL between them.
    """
    membership = hashlib.sha256(f"{team}\0{member}".encode()).hexdigest()
    return f"member:{membership}:{period}"
