"""The first admin key, minted over the local CLI: whoever can open the database is already trusted.

The admin listener needs a ``wra_`` key, and none exists on a fresh install, so the first one cannot
come over the network. The CLI writes it straight into the database and prints it once. While a
usable admin key exists, a second bootstrap is refused unless the operator asks to recover access.
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import Engine, or_, select

from web_router_gateway.admin.errors import AdminCode, AdminError
from web_router_gateway.auth import NewKey, create_admin_key
from web_router_gateway.storage.models import admin_key

DEFAULT_ACTOR = "operator"
MSG_EXISTS = (
    "an admin key already exists (key id {kid}); use it, or pass --recover to mint another "
    "if it is lost, then revoke the lost one"
)


def bootstrap(
    engine: Engine, *, actor: str = DEFAULT_ACTOR, recover: bool = False, now: datetime | None = None
) -> NewKey:
    """Mint an admin key; refused while a usable one exists, unless ``recover``."""
    existing = usable_admin_kid(engine, now)
    if existing is not None and not recover:
        raise AdminError(AdminCode.ADMIN_KEY_EXISTS, MSG_EXISTS.format(kid=existing))
    return create_admin_key(engine, actor=actor)


def usable_admin_kid(engine: Engine, now: datetime | None = None) -> str | None:
    """The kid of an admin key that is neither revoked nor expired, if any."""
    moment = (now or datetime.now(UTC)).astimezone(UTC)  # SQLite compares the stored UTC text
    query = (
        select(admin_key.c.kid)
        .where(admin_key.c.revoked_at.is_(None))
        .where(or_(admin_key.c.expires_at.is_(None), admin_key.c.expires_at > moment))
        .order_by(admin_key.c.created_at)
        .limit(1)
    )
    with engine.connect() as connection:
        kid = connection.execute(query).scalar_one_or_none()
    return None if kid is None else str(kid)
