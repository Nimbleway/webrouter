"""``vendor_credential`` and ``master_key_check``: vendor secrets as ciphertext, and proof of which key opens them."""

from __future__ import annotations

from sqlalchemy import CheckConstraint, Column, DateTime, Integer, LargeBinary, String, Table

from web_router_gateway.storage.models.base import metadata
from web_router_gateway.storage.models.keys import NAME

KEY_CHECK_ROW = 1

vendor_credential = Table(
    "vendor_credential",
    metadata,
    Column("id", String(NAME), primary_key=True),  # the credential's id in gateway.yaml
    Column("wrapped_key", LargeBinary, nullable=False),
    Column("ciphertext", LargeBinary, nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
)

master_key_check = Table(
    "master_key_check",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=False),
    Column("sealed", LargeBinary, nullable=False),
    CheckConstraint(f"id = {KEY_CHECK_ROW}", name="single_row"),
)
