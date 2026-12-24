"""Where the downloaded extension is kept on each platform."""

from __future__ import annotations

from pathlib import Path

import pytest

from web_router._environment import environment
from web_router.providers import _captcha_download


@pytest.mark.parametrize(
    ("platform", "variable", "value", "expected"),
    [
        ("darwin", "XDG_CACHE_HOME", "/elsewhere", "~/Library/Caches"),
        ("linux", "XDG_CACHE_HOME", "", "~/.cache"),
        ("linux", "XDG_CACHE_HOME", "relative", "~/.cache"),
        ("linux", "XDG_CACHE_HOME", "/elsewhere", "/elsewhere"),
    ],
)
def test_the_cache_is_the_users_own(
    platform: str, variable: str, value: str, expected: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(_captcha_download.sys, "platform", platform)
    monkeypatch.setenv(variable, value)
    assert _captcha_download._cache() == Path(expected).expanduser() / "web-router" / "extensions"


def test_the_variable_is_not_read_when_the_environment_is_not(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_captcha_download.sys, "platform", "linux")
    monkeypatch.setenv("XDG_CACHE_HOME", "/elsewhere")
    with environment(False):
        assert _captcha_download._cache() == Path("~/.cache/web-router/extensions").expanduser()
