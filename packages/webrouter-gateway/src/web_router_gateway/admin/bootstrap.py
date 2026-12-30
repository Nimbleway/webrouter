"""The first admin key, minted over the local CLI: whoever can open the database is already trusted.

The admin listener needs a ``wra_`` key, and none exists on a fresh install, so the first one cannot
come over the network. The CLI writes it straight into the database and prints it once. While a
usable admin key exists, a second bootstrap is refused unless the operator asks to recover access;
a lost key is then revoked by its key id, for good.
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import Connection, Engine, or_, select, update

from web_router_gateway.admin.errors import AdminCode, AdminError
from web_router_gateway.admin.keys import MAX_OWNER
from web_router_gateway.auth import NewKey, Plane, create_admin_key, set_off
from web_router_gateway.storage.engine import transaction
from web_router_gateway.storage.models import META_ROW, admin_key, meta

DEFAULT_ACTOR = "operator"
MSG_LONG_ACTOR = f"an actor is at most {MAX_OWNER} characters"  # the actor column
MSG_EXISTS = "an admin key already exists (key id {kid}); use it, or pass --recover to mint another if it is lost"
MSG_NO_ADMIN_KEY = "no admin key has that key id"


def bootstrap(
    engine: Engine | Connection, *, actor: str = DEFAULT_ACTOR, recover: bool = False, now: datetime | None = None
) -> NewKey:
    """Mint an admin key; refused while a usable one exists, unless ``recover``."""
    if len(actor) > MAX_OWNER:
        raise AdminError(AdminCode.INVALID_REQUEST, MSG_LONG_ACTOR)
    with transaction(engine) as connection:
        # Bumping the meta row first locks it (PostgreSQL) or takes the write lock (SQLite), so two
        # bootstraps run one after the other and the second sees the first one's key.
        bump = meta.c.config_version + 1
        connection.execute(update(meta).where(meta.c.id == META_ROW).values(config_version=bump))
        existing = usable_admin_kids(connection, now)
        if existing and not recover:
            raise AdminError(AdminCode.ADMIN_KEY_EXISTS, MSG_EXISTS.format(kid=existing[0]))
        return create_admin_key(connection, actor=actor)


def revoke(engine: Engine | Connection, kid: str) -> None:
    """Revoke an admin key for good: it stops opening the admin listener within about a second."""
    if not set_off(engine, Plane.ADMIN, kid, off=True):
        raise AdminError(AdminCode.KEY_NOT_FOUND, MSG_NO_ADMIN_KEY)


def usable_admin_kids(connection: Connection, now: datetime | None = None) -> list[str]:
    """The kids of the admin keys that are neither revoked nor expired, oldest first."""
    moment = (now or datetime.now(UTC)).astimezone(UTC)  # SQLite compares the stored UTC text
    query = (
        select(admin_key.c.kid)
        .where(admin_key.c.revoked_at.is_(None))
        .where(or_(admin_key.c.expires_at.is_(None), admin_key.c.expires_at > moment))
        .order_by(admin_key.c.created_at)
    )
    return [str(kid) for kid in connection.execute(query).scalars()]
