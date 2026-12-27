"""Infrastructure sections of gateway.yaml: listeners, client addresses, the database and logs."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field, field_validator, model_validator

from web_router_gateway.config.base import NotBool, Section
from web_router_gateway.config.networks import checked_network
from web_router_gateway.config.refs import SecretRef
from web_router_gateway.constants import MSG_FORWARDED_NEEDS_PROXIES, MSG_TRUST_ALL

Port = Annotated[int, NotBool, Field(ge=1, le=65535)]


# Loopback until the operator says otherwise: the first run must not publish anything.
class DataListener(Section):
    host: str = Field(default="127.0.0.1", min_length=1)
    port: Port = 4000


class AdminListener(DataListener):
    port: Port = 4001


class ClientIp(Section):
    """How a request's client address is found: the socket peer, or a trusted proxy's X-Forwarded-For."""

    mode: Literal["direct", "forwarded"] = "direct"
    trusted_proxies: tuple[str, ...] = ()

    @field_validator("trusted_proxies")
    @classmethod
    def _proxies_are_networks(cls, proxies: tuple[str, ...]) -> tuple[str, ...]:
        for proxy in proxies:
            checked_network(proxy, MSG_TRUST_ALL)  # converted first: ::ffff:0:0/96 is every IPv4 address
        return proxies

    @model_validator(mode="after")
    def _forwarded_names_its_proxies(self) -> ClientIp:
        if self.mode == "forwarded" and not self.trusted_proxies:
            raise ValueError(MSG_FORWARDED_NEEDS_PROXIES)
        return self


class Server(Section):
    data: DataListener = DataListener()
    admin: AdminListener = AdminListener()
    client_ip: ClientIp = ClientIp()


class Database(Section):
    """``None`` keeps the default, SQLite in the data folder."""

    url: SecretRef | None = None


class Secrets(Section):
    """The key that encrypts the credentials the database holds."""

    master_key: SecretRef | None = None
    previous_master_key: SecretRef | None = None
    """The key being rotated away from: it still opens what it encrypted, and encrypts nothing new once rotated."""


class Logging(Section):
    level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
