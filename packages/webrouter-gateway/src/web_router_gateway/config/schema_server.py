"""Infrastructure sections of gateway.yaml: listeners, client addresses, the database and logs."""

from __future__ import annotations

import ipaddress
from typing import Annotated, Literal

from pydantic import Field, field_validator, model_validator

from web_router_gateway.config.base import NotBool, Section
from web_router_gateway.config.refs import SecretRef
from web_router_gateway.constants import MSG_BAD_PROXY, MSG_FORWARDED_NEEDS_PROXIES, MSG_SHARED_LISTENER, MSG_TRUST_ALL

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
            try:
                network = ipaddress.ip_network(proxy, strict=False)
            except ValueError:
                raise ValueError(MSG_BAD_PROXY.format(proxy=proxy)) from None
            if network.prefixlen == 0:
                raise ValueError(MSG_TRUST_ALL.format(proxy=proxy))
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

    @model_validator(mode="after")
    def _admin_has_its_own_port(self) -> Server:
        # One socket would serve both planes, and the data port would reach the admin routes.
        if self.data.port == self.admin.port:
            raise ValueError(MSG_SHARED_LISTENER.format(port=self.data.port))
        return self


class Database(Section):
    """``None`` keeps the default, SQLite in the data folder."""

    url: SecretRef | None = None


class Logging(Section):
    level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
