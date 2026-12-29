"""The Gateway's :class:`~web_router_gateway.providers.RouterPool` under the isolation contract.

The contract hands a pool plain keys and a router factory; the Gateway's pool reads its keys through a resolver.
:class:`GatewayPool` stands a resolver over the contract's keys, so a rotation is what it is in production: the
set's secrets change, the pool reads them, and the version goes up.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Generic, TypeVar

from tests.gateway.isolation.pool import Keys, RouterFactory
from web_router import WebRouter
from web_router_gateway.providers import LoopCloser, Route, RouterPool

R = TypeVar("R")


@dataclass(frozen=True)
class _Resolved:
    fingerprint: str = field(repr=False)
    keys: Keys = field(repr=False)


class GatewayPool(Generic[R]):
    """The contract's :class:`~tests.gateway.isolation.pool.RouterPool`, served by the Gateway's pool."""

    def __init__(self, credentials: Mapping[str, Keys], factory: RouterFactory[R]) -> None:
        self._keys = {name: dict(keys) for name, keys in credentials.items()}
        self._closer = LoopCloser()
        self.pool: RouterPool[R, _Resolved] = RouterPool(self._resolve, self._build(factory), self._retire)

    @contextmanager
    def lease(self, credential_set: str) -> Iterator[R]:
        with self.pool.lease(Route(credential_set)) as router:
            yield router

    def rotate(self, credential_set: str, keys: Keys) -> threading.Event:
        self._keys[credential_set] = dict(keys)
        return self.pool.refresh(credential_set)

    def _resolve(self, credential_set: str) -> _Resolved:
        keys = self._keys[credential_set]
        return _Resolved(repr(sorted(keys.items())), keys)

    @staticmethod
    def _build(factory: RouterFactory[R]) -> Any:
        return lambda _key, resolved: factory(resolved.keys)

    def _retire(self, router: Any) -> None:
        if isinstance(router, WebRouter):
            router.close()
        else:
            self._closer(router)
