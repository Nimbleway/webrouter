"""The one :class:`MetaData` every domain's tables join, with names the migrations can rely on."""

from __future__ import annotations

from sqlalchemy import MetaData

# Named constraints let a later migration drop or alter one by name on both SQLite and PostgreSQL.
NAMING = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

metadata = MetaData(naming_convention=NAMING)
