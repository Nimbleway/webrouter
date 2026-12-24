"""What both routers share for live data: which backend serves it, and the request it is sent."""

from __future__ import annotations

import threading
from collections.abc import Mapping
from typing import Any

from web_router._environment import environment
from web_router._validation import refused_as_parameter
from web_router.providers.base import LiveDataProvider
from web_router.registry import create_live_data_provider
from web_router.types import ExtractFormat, Provider, provider_name
from web_router.types_live_data import LiveDataRequest


class _LiveDataLookup:
    """What both routers share for live data: which backend serves it, and the request it is sent."""

    use_environment: bool
    _providers_lock: threading.Lock
    _live_data_instances: dict[str, LiveDataProvider]

    def _config_for(self, key: str) -> dict[str, Any]:
        raise NotImplementedError

    def get_live_data_provider(self, name: str | Provider | LiveDataProvider) -> LiveDataProvider:
        """Return the named live data provider, constructing and caching it on first use.

        The live data counterpart of :meth:`~web_router.WebRouter.get_provider`,
        with the same ownership rule -- but no default: a source's name belongs
        to one vendor, so the backend is named here, by the caller or by the
        :class:`~web_router.LiveDataSource` it passed.
        """
        if isinstance(name, LiveDataProvider):
            return name

        key = provider_name(name)
        with self._providers_lock, environment(self.use_environment):
            if key not in self._live_data_instances:
                self._live_data_instances[key] = create_live_data_provider(key, **self._config_for(key))
            return self._live_data_instances[key]

    @staticmethod
    @refused_as_parameter(LiveDataRequest)
    def _live_data_request(
        source: str,
        inputs: Mapping[str, Any] | None,
        format: ExtractFormat | None,
        provider_options: dict[str, Any] | None,
    ) -> LiveDataRequest:
        return LiveDataRequest(
            source=source, inputs=dict(inputs or {}), format=format, provider_options=provider_options or {}
        )
