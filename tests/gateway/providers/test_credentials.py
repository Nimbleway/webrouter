"""The credential resolver reads only the references gateway.yaml registers, and fails a set closed on any gap."""

from __future__ import annotations

import json
import traceback
from pathlib import Path

import pytest

from tests.gateway.providers.conftest import SECRETS, gateway_config
from web_router.constants_vendors import VENDOR_ENV_CATALOG_DIR
from web_router.vendors.catalog import builtin_catalog
from web_router_gateway.config import GatewayConfig
from web_router_gateway.providers import CredentialError, CredentialResolver


def test_a_set_holds_its_references_and_nothing_else(config: GatewayConfig, environ: dict[str, str]) -> None:
    resolved = CredentialResolver(config, environ).resolve("main")

    assert resolved.backends == {"tavily": {"api_key": "test-tavily-1"}, "exa": {"api_key": "test-exa-1"}}
    # Tavily and Exa are data API vendors too, under the same name, so the key serves call_data_api as well.
    assert resolved.data_apis == {
        "tavily": {"api_key": "test-tavily-1"},
        "exa": {"api_key": "test-exa-1"},
        "datadog": {"api_key": "test-dd-api"},
    }
    assert resolved.held == {"tavily", "exa"}
    assert "poison" not in repr(vars(resolved))


def test_a_file_reference_is_read(config: GatewayConfig, environ: dict[str, str]) -> None:
    assert CredentialResolver(config, environ).resolve("bulk").backends == {"exa": {"api_key": "test-exa-bulk"}}


def test_no_secret_is_shown(config: GatewayConfig, environ: dict[str, str]) -> None:
    shown = repr(CredentialResolver(config, environ).resolve("main"))

    assert not [secret for secret in SECRETS.values() if secret in shown]


@pytest.mark.parametrize("missing", ["GW_EXA", "GW_DATADOG_API"])
def test_a_missing_secret_fails_the_set_closed(config: GatewayConfig, environ: dict[str, str], missing: str) -> None:
    environ[missing] = ""

    with pytest.raises(CredentialError, match="cannot be read") as raised:
        CredentialResolver(config, environ).resolve("main")
    assert not [secret for secret in SECRETS.values() if secret in str(raised.value)]
    assert raised.value.__cause__ is None


def test_a_byte_that_is_not_utf8_fails_only_its_own_set_and_is_not_shown(
    config: GatewayConfig, environ: dict[str, str]
) -> None:
    environ["GW_EXA"] = "Zq9\udce9Xw7"  # the byte 0xE9, as os.environ holds it
    resolver = CredentialResolver(config, environ)

    with pytest.raises(CredentialError, match="not UTF-8") as raised:
        resolver.resolve("main")
    shown = "".join(traceback.format_exception(raised.value)).lower()
    assert not [part for part in ("zq9", "xw7", "udce9", "xe9", "\u00e9") if part in shown]
    assert raised.value.__context__ is None  # a UnicodeEncodeError would carry the whole key
    assert resolver.resolve("bulk").backends == {"exa": {"api_key": "test-exa-bulk"}}


def test_an_unreadable_file_fails_the_set_closed(
    config: GatewayConfig, environ: dict[str, str], tmp_path: Path
) -> None:
    (tmp_path / "exa_bulk").unlink()

    with pytest.raises(CredentialError, match="cannot be read"):
        CredentialResolver(config, environ).resolve("bulk")


def test_an_unknown_set_is_refused(config: GatewayConfig, environ: dict[str, str]) -> None:
    with pytest.raises(CredentialError, match="set is not defined"):
        CredentialResolver(config, environ).resolve("nope")


def test_an_unknown_vendor_is_refused(tmp_path: Path, environ: dict[str, str]) -> None:
    config = gateway_config(
        tmp_path,
        credentials=[{"id": "odd", "vendor": "no-such-vendor", "values": {"api_key": "env:GW_EXA"}}],
        credential_sets=[{"id": "main", "members": ["odd"]}],
        lanes=[],
    )
    with pytest.raises(CredentialError, match="neither a backend nor a data API"):
        CredentialResolver(config, environ).resolve("main")


def test_a_data_api_value_it_does_not_take_is_refused(tmp_path: Path, environ: dict[str, str]) -> None:
    config = gateway_config(
        tmp_path,
        credentials=[{"id": "dd", "vendor": "datadog", "values": {"token": "env:GW_DATADOG_API"}}],
        credential_sets=[{"id": "main", "members": ["dd"]}],
        lanes=[],
    )
    with pytest.raises(CredentialError, match="datadog takes api_key, app_key"):
        CredentialResolver(config, environ).resolve("main")


def test_two_credentials_for_one_vendor_are_refused(tmp_path: Path, environ: dict[str, str]) -> None:
    config = gateway_config(tmp_path, credential_sets=[{"id": "main", "members": ["exa-main", "exa-bulk"]}], lanes=[])

    with pytest.raises(CredentialError, match="two credentials for one vendor"):
        CredentialResolver(config, environ).resolve("main")


def test_the_fingerprint_changes_exactly_when_a_secret_does(config: GatewayConfig, environ: dict[str, str]) -> None:
    resolver = CredentialResolver(config, environ)
    first = resolver.resolve("main").fingerprint

    assert resolver.resolve("main").fingerprint == first
    environ["GW_DATADOG_API"] = "test-dd-api-2"
    assert resolver.resolve("main").fingerprint != first
    assert "test-dd-api" not in first


def test_a_backend_key_need_not_be_a_data_api_value(tmp_path: Path, environ: dict[str, str]) -> None:
    apify = {"id": "apify", "vendor": "apify", "values": {"api_key": "env:GW_EXA"}}
    config = gateway_config(
        tmp_path, credentials=[apify], credential_sets=[{"id": "a", "members": ["apify"]}], lanes=[]
    )

    resolved = CredentialResolver(config, environ).resolve("a")

    assert resolved.backends == {"apify": {"api_key": "test-exa-1"}}
    assert resolved.data_apis == {}


def test_a_fingerprint_cannot_be_matched_outside_the_process(config: GatewayConfig, environ: dict[str, str]) -> None:
    one, two = CredentialResolver(config, environ), CredentialResolver(config, environ)

    assert one.resolve("main").fingerprint != two.resolve("main").fingerprint


def test_a_router_is_not_a_vendor(tmp_path: Path, environ: dict[str, str]) -> None:
    auto = {"id": "auto", "vendor": "auto", "values": {"api_key": "env:GW_EXA"}}
    config = gateway_config(tmp_path, credentials=[auto], credential_sets=[{"id": "a", "members": ["auto"]}], lanes=[])

    with pytest.raises(CredentialError, match="neither a backend"):
        CredentialResolver(config, environ).resolve("a")


def test_a_vendor_from_the_operators_own_catalog_resolves(
    tmp_path: Path, environ: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    acme = builtin_catalog().vendor("datadog").model_dump(by_alias=True, exclude_none=True)
    acme["vendor"] = "acme-metrics"
    for endpoint in acme["endpoints"]:
        endpoint["id"] = endpoint["id"].replace("datadog.", "acme-metrics.", 1)
    catalog = tmp_path / "catalog"
    catalog.mkdir()
    (catalog / "acme-metrics.json").write_text(json.dumps(acme))
    monkeypatch.setenv(VENDOR_ENV_CATALOG_DIR, str(catalog))
    config = gateway_config(
        tmp_path,
        credentials=[{"id": "acme", "vendor": "acme-metrics", "values": {"api_key": "env:GW_DATADOG_API"}}],
        credential_sets=[{"id": "main", "members": ["acme"]}],
    )

    assert CredentialResolver(config, environ).resolve("main").data_apis == {"acme-metrics": {"api_key": "test-dd-api"}}
