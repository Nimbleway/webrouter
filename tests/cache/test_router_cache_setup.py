"""The store a router's ``cache=`` or ``WEB_ROUTER_CACHE`` names: opened, refused, and closed by whoever built it."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from tests.cache._routers import Q
from web_router import AsyncWebRouter, ConfigurationError, WebRouter
from web_router.cache import AsyncMemoryCacheStore, MemoryCacheStore, RedisCacheStore


def test_the_developers_own_cache_never_reaches_a_test(fake_provider: Any) -> None:
    with WebRouter("fake") as router:
        assert router._cache is None


@pytest.mark.parametrize(
    "router_type, store",
    [(AsyncWebRouter, MemoryCacheStore), (WebRouter, AsyncMemoryCacheStore)],
)
def test_a_store_of_the_wrong_kind_is_refused_when_the_router_is_built(router_type: Any, store: Any) -> None:
    with pytest.raises(ConfigurationError, match="cache store"):
        router_type(cache=store())


def test_the_environment_names_a_cache_and_cache_none_wins(
    fake_provider: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    monkeypatch.setenv("WEB_ROUTER_CACHE", str(tmp_path / "cache.db"))

    with WebRouter("fake") as router:
        assert router._cache is not None and router._cache_owned
        router.search(Q)
    assert (tmp_path / "cache.db").exists()
    with WebRouter("fake", cache=None) as router:
        assert router._cache is None
    with WebRouter("fake", use_environment=False) as router:
        assert router._cache is None


@pytest.mark.parametrize("use_environment", [True, False])
@pytest.mark.parametrize(
    ("router_type", "store"), [(WebRouter, "RedisCacheStore"), (AsyncWebRouter, "AsyncRedisCacheStore")]
)
@pytest.mark.parametrize("scheme", ["redis", " Rediss"])
def test_a_redis_url_in_code_is_refused_naming_the_store_to_pass(
    router_type: Any, store: str, use_environment: bool, scheme: str
) -> None:
    with pytest.raises(ConfigurationError) as caught:
        router_type(cache=f"{scheme}://user:hunter2@localhost:6379/0", use_environment=use_environment)

    assert str(caught.value) == f"cache= takes no Redis URL: pass cache={store}(url) instead."


def test_the_environment_takes_a_redis_url_in_any_case(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    pytest.importorskip("redis")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("WEB_ROUTER_CACHE", "REDIS://user:Hunter2@localhost:6379/0")

    with WebRouter() as router:
        assert isinstance(router._cache.cache_store, RedisCacheStore)  # type: ignore[union-attr]
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("router_type", [WebRouter, AsyncWebRouter])
@pytest.mark.parametrize("named_by", ["WEB_ROUTER_CACHE", "cache="])
@pytest.mark.parametrize("url", ["postgres://user:hunter2@localhost/cache", "Redis:/user:hunter2@localhost/0"])
def test_a_url_that_names_no_store_is_refused_and_makes_no_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, router_type: Any, named_by: str, url: str
) -> None:
    monkeypatch.chdir(tmp_path)
    if named_by == "WEB_ROUTER_CACHE":
        monkeypatch.setenv("WEB_ROUTER_CACHE", url)

    with pytest.raises(ConfigurationError, match="not by another URL") as caught:
        router_type(**({} if named_by == "WEB_ROUTER_CACHE" else {"cache": url}))

    assert "hunter2" not in str(caught.value) and list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("router_type", [WebRouter, AsyncWebRouter])
def test_a_bad_redis_url_is_refused_without_showing_its_password(
    monkeypatch: pytest.MonkeyPatch, router_type: Any
) -> None:
    pytest.importorskip("redis")
    monkeypatch.setenv("WEB_ROUTER_CACHE", "redis://user:hunter2/x@localhost:6379/0")  # an unescaped slash

    with pytest.raises(ConfigurationError, match="WEB_ROUTER_CACHE") as caught:
        router_type()

    assert "hunter2" not in str(caught.value) and caught.value.__suppress_context__


@pytest.mark.parametrize("router_type", [WebRouter, AsyncWebRouter])
@pytest.mark.parametrize("named_by", ["WEB_ROUTER_CACHE", "cache="])
@pytest.mark.parametrize("bad", ["a folder", "not a database", "under a file"])
def test_a_cache_file_that_cannot_be_opened_is_a_configuration_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, router_type: Any, named_by: str, bad: str
) -> None:
    (tmp_path / "text").write_text("not a database " * 100)
    path = str({"a folder": tmp_path, "not a database": tmp_path / "text", "under a file": tmp_path / "text/c"}[bad])
    if named_by == "WEB_ROUTER_CACHE":
        monkeypatch.setenv("WEB_ROUTER_CACHE", path)

    with pytest.raises(ConfigurationError, match=named_by):
        router_type(**({} if named_by == "WEB_ROUTER_CACHE" else {"cache": path}))


def test_a_store_passed_in_stays_open_and_one_built_from_a_name_is_closed(fake_provider: Any, tmp_path: Any) -> None:
    store = MemoryCacheStore()
    with WebRouter("fake", cache=store) as router:
        router.search(Q)
    assert store.size_bytes > 0

    with WebRouter("fake", cache=str(tmp_path / "c.db")) as router:
        sqlite = router._cache.cache_store  # type: ignore[union-attr]
    with pytest.raises(Exception, match="closed"):
        sqlite._db.execute("SELECT 1")


def _closes(monkeypatch: pytest.MonkeyPatch, kind: str) -> list[str]:
    import web_router.cache as cache

    closed: list[str] = []
    store = getattr(cache, kind)
    name = "aclose" if kind.startswith("Async") else "close"
    original = getattr(store, name)

    if name == "aclose":

        async def aclose(self: Any) -> None:
            closed.append(kind)
            await original(self)

        monkeypatch.setattr(store, name, aclose)
    else:

        def close(self: Any) -> None:
            closed.append(kind)
            original(self)

        monkeypatch.setattr(store, name, close)
    return closed


async def test_the_async_router_closes_a_store_it_built(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    closed = _closes(monkeypatch, "AsyncSqliteCacheStore")

    async with AsyncWebRouter(cache=str(tmp_path / "c.db")):
        pass

    assert closed == ["AsyncSqliteCacheStore"]


@pytest.mark.parametrize(
    "kwargs",
    [{"router": "no-such-router"}, {"provider_config": {"exa": {"async_client": object()}}}],
)
def test_a_router_that_fails_to_build_closes_the_store_it_built(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any, kwargs: dict[str, Any]
) -> None:
    closed = _closes(monkeypatch, "SqliteCacheStore")

    with pytest.raises(Exception):  # noqa: B017 -- each refusal raises its own error
        WebRouter(cache=str(tmp_path / "c.db"), **kwargs)

    assert closed == ["SqliteCacheStore"]


async def test_an_async_router_that_fails_to_build_raises_its_own_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    closed = _closes(monkeypatch, "SqliteCacheStore")  # the async store closes through the sync one it wraps
    with pytest.raises(ConfigurationError) as caught:
        AsyncWebRouter(cache=str(tmp_path / "c.db"), router="no-such-router")

    assert "no-such-router" in str(caught.value)
    assert closed == ["SqliteCacheStore"]
