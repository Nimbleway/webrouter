"""telemetry.scrape_tokens: references only, at most two, and none by default."""

from __future__ import annotations

from pathlib import Path

from sqlalchemy.engine import make_url

from tests.gateway.observability.conftest import Inner, call
from tests.gateway.package.conftest import WriteConfig, config_error, write_config
from web_router_gateway.config import load_config
from web_router_gateway.observability import observability, with_metrics, with_probes
from web_router_gateway.storage.engine import create_store_engine

__all__ = ["write_config"]


def test_no_scrape_token_by_default() -> None:
    assert load_config(environ={}).config.telemetry.scrape_tokens == ()


def test_scrape_tokens_are_references(write_config: WriteConfig) -> None:
    path = write_config("telemetry:\n  scrape_tokens: ['env:SCRAPE', 'file:/run/secrets/scrape']\n")
    assert load_config(path, environ={}).config.telemetry.scrape_tokens == ("env:SCRAPE", "file:/run/secrets/scrape")


def test_a_pasted_scrape_token_is_refused_without_being_repeated(write_config: WriteConfig) -> None:
    secret = "pasted-scrape-NEVER-PRINT"
    message = config_error(write_config, f"telemetry:\n  scrape_tokens: [{secret}]\n")
    assert "telemetry.scrape_tokens.0: must be a reference" in message
    assert secret not in message


def test_at_most_two_scrape_tokens(write_config: WriteConfig) -> None:
    message = config_error(write_config, "telemetry:\n  scrape_tokens: ['env:A', 'env:B', 'env:C']\n")
    assert "telemetry.scrape_tokens" in message


async def test_built_from_configuration(write_config: WriteConfig, tmp_path: Path) -> None:
    config = load_config(write_config("telemetry:\n  scrape_tokens: ['env:SCRAPE']\n"), environ={}).config
    engine = create_store_engine(make_url(f"sqlite:///{tmp_path / 'gateway.db'}"))
    engine.connect().close()
    try:
        built = observability(config, engine, engine.url, environ={"SCRAPE": "token-from-config"})
        app = with_metrics(with_probes(Inner(), built.readiness), built.endpoint)
        built.readiness.mark_ready()
        assert (await call(app, "/readyz")).json() == {"status": "ready"}
        scraped = await call(app, "/metrics", headers=(("Authorization", "Bearer token-from-config"),))
        assert 'webrouter_gateway_dependency_up{dependency="database"} 1' in scraped.body.decode()
    finally:
        engine.dispose()
