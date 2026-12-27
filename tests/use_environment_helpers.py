"""What the ``use_environment`` tests share: every backend variable set, or none, and the key passed in code."""

from __future__ import annotations

import pytest

from web_router.constants import (
    ANSWER_ENV_BY_PROVIDER,
    BROWSE_ENV_BY_PROVIDER,
    BROWSER_ENV_BY_PROVIDER,
    ENV_AGENTCORE_GATEWAY_URL,
    ENV_BY_PROVIDER,
    EXTRACT_ENV_BY_PROVIDER,
    PROVIDER_EXA,
    RESEARCH_ENV_BY_PROVIDER,
)
from web_router.constants_captcha import SOLVER_EXTENSIONS
from web_router.constants_litellm import LITELLM_SEARCH_SETTINGS_BY_PROVIDER
from web_router.constants_live_data import LIVE_DATA_CREDENTIAL_SETS
from web_router.constants_search_settings import SEARCH_SETTINGS_BY_PROVIDER

_TABLES = (ANSWER_ENV_BY_PROVIDER, BROWSE_ENV_BY_PROVIDER, BROWSER_ENV_BY_PROVIDER, EXTRACT_ENV_BY_PROVIDER)
EVERY_VARIABLE = sorted(
    {var for table in (*_TABLES, RESEARCH_ENV_BY_PROVIDER) for names in table.values() for var in names}
    | {var for var in ENV_BY_PROVIDER.values() if var}
    | {var for names in LITELLM_SEARCH_SETTINGS_BY_PROVIDER.values() for var in names}
    | {var for sets in LIVE_DATA_CREDENTIAL_SETS.values() for names in sets for var in names}
    | {var for solver in SOLVER_EXTENSIONS.values() for var in (solver.env_key, solver.env_path)}
    | {ENV_AGENTCORE_GATEWAY_URL}
)
"""Every variable a backend reads its key or setting from."""

EVERY_SEARCH_KEY = [var for var in ENV_BY_PROVIDER.values() if var] + [
    v for vs in SEARCH_SETTINGS_BY_PROVIDER.values() for v in vs
]
"""Every variable a search backend reads its key or setting from."""

SEARCH_SETTINGS = {"OXYLABS_USERNAME": "user"}
"""The setting Oxylabs search needs beside its key."""

ENV_KEY = "key-from-the-environment"
MINE = {PROVIDER_EXA: {"api_key": "key-passed-in-code"}}
"""The ``provider_config`` the tests pass: one backend keyed in code."""


def every_key_set(monkeypatch: pytest.MonkeyPatch) -> None:
    """The launch profile's environment: a value in every backend variable."""
    for var in EVERY_VARIABLE:
        monkeypatch.setenv(var, ENV_KEY if "URL" not in var and "BASE" not in var else "https://gateway.example.com")


def no_key_set(monkeypatch: pytest.MonkeyPatch) -> None:
    """An environment holding no backend variable at all."""
    for var in EVERY_VARIABLE:
        monkeypatch.delenv(var, raising=False)


def search_settings_set(monkeypatch: pytest.MonkeyPatch) -> None:
    """The setting Oxylabs search needs beside its key, set."""
    for var, value in SEARCH_SETTINGS.items():
        monkeypatch.setenv(var, value)
