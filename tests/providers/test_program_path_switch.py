"""A router built with ``use_environment=False`` reads no program's path variable when called, sync or async."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from web_router import AsyncWebRouter, WebRouter
from web_router.constants import ENV_LOCAL_BROWSER_PATH, ENV_OBSCURA_PATH
from web_router.constants_lightpanda import ENV_LIGHTPANDA_PATH
from web_router.exceptions import ConfigurationError
from web_router.providers import _local_captcha, _local_find

MISSING = "/nonexistent/program"
CALLS: list[tuple[str, str, Callable[[Any], Any]]] = [
    ("local", ENV_LOCAL_BROWSER_PATH, lambda router: router.open_browser(provider="local")),
    ("lightpanda", ENV_LIGHTPANDA_PATH, lambda router: router.open_browser(provider="lightpanda")),
    ("obscura", ENV_OBSCURA_PATH, lambda router: router.extract("https://example.com", provider="obscura")),
]


@pytest.fixture(autouse=True)
def no_program(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """No program on ``PATH`` or where ``local`` looks for one; each variable names one that is not there."""
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setattr(_local_find, "_candidates", lambda: [])
    for _, variable, _ in CALLS:
        monkeypatch.setenv(variable, MISSING)


def _raised(call: Callable[[Any], Any], use_environment: bool, run_async: bool) -> str:
    with pytest.raises(ConfigurationError) as raised:
        if run_async:
            asyncio.run(call(AsyncWebRouter(use_environment=use_environment)))
        else:
            call(WebRouter(use_environment=use_environment))
    return str(raised.value)


@pytest.mark.parametrize("run_async", [False, True], ids=["sync", "async"])
@pytest.mark.parametrize(("provider", "variable", "call"), CALLS, ids=[provider for provider, *_ in CALLS])
def test_a_router_reading_no_environment_ignores_a_programs_path_variable_when_called(
    provider: str, variable: str, call: Callable[[Any], Any], run_async: bool
) -> None:
    shown = _raised(call, use_environment=False, run_async=run_async)

    assert MISSING not in shown and "found" in shown, shown


@pytest.mark.parametrize("run_async", [False, True], ids=["sync", "async"])
@pytest.mark.parametrize(("provider", "variable", "call"), CALLS, ids=[provider for provider, *_ in CALLS])
def test_a_router_reading_the_environment_still_uses_a_programs_path_variable(
    provider: str, variable: str, call: Callable[[Any], Any], run_async: bool
) -> None:
    shown = _raised(call, use_environment=True, run_async=run_async)

    assert MISSING in shown and variable in shown, shown


@pytest.mark.parametrize("use_environment", [False, True])
def test_a_captcha_session_reads_the_path_variable_under_the_same_switch(
    use_environment: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(_local_captcha, "check_key", lambda solver: None)
    monkeypatch.setattr(_local_find, "_chromium_candidates", lambda: iter(()))
    solver = {"api_key": "captcha-test-key", "sites": ["example.com"], "extension_path": tmp_path}
    config = {"local": {"captcha_solver": solver}}
    router = WebRouter(provider_config=config, use_environment=use_environment)
    with pytest.raises(ConfigurationError) as raised:
        router.open_browser("local", solve_captchas=True)
    assert (MISSING in str(raised.value)) is use_environment
