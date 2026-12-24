"""No refusal repeats a name from gateway.yaml or the caller, so a secret pasted into one is never echoed."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from tests.gateway.providers.conftest import REMOTE_URL, gateway_config
from web_router_gateway.providers import CredentialError, CredentialResolver, Route
from web_router_gateway.providers.routers import check_key

PASTED = "sk-live-pasted"
"""A secret an operator or a caller pasted where a name belongs."""
ENV = "SK_LIVE_PASTED"


def _resolve(tmp_path: Path, environ: dict[str, str], set_id: str = "main", **overrides: Any) -> None:
    CredentialResolver(gateway_config(tmp_path, lanes=[], **overrides), environ).resolve(set_id)


def _set(*credentials: dict[str, Any]) -> dict[str, Any]:
    return {
        "credentials": list(credentials),
        "credential_sets": [{"id": "main", "members": [credential["id"] for credential in credentials]}],
    }


CASES = {
    "unknown set": {"set_id": PASTED},
    "unset variable": _set({"id": PASTED, "vendor": "exa", "values": {"api_key": f"env:{ENV}"}}),
    "unreadable file": _set({"id": PASTED, "vendor": "exa", "values": {"api_key": f"file:/no/{PASTED}"}}),
    "unknown vendor": _set({"id": "odd", "vendor": PASTED, "values": {"api_key": "env:GW_EXA"}}),
    "unknown value": _set({"id": "dd", "vendor": "datadog", "values": {PASTED: "env:GW_DATADOG_API"}}),
    "vendor twice": _set(
        {"id": PASTED, "vendor": "exa", "values": {"api_key": "env:GW_EXA"}},
        {"id": f"{PASTED}-2", "vendor": "exa", "values": {"api_key": "env:GW_EXA"}},
    ),
}


@pytest.mark.parametrize("overrides", CASES.values(), ids=CASES.keys())
def test_a_credential_refusal_repeats_no_name(tmp_path: Path, environ: dict[str, str], overrides: Any) -> None:
    with pytest.raises(CredentialError) as raised:
        _resolve(tmp_path, environ, **overrides)

    assert "pasted" not in str(raised.value).lower()


@pytest.mark.parametrize(
    ("route", "profiles"),
    [
        (Route("main", lane=PASTED), []),
        (Route("main", profile=PASTED), []),
        (
            Route("main", profile=PASTED),
            [{"id": PASTED, "router": "remote", "options": {"url": REMOTE_URL}, "secret": "env:GW_ROUTER_KEY"}],
        ),
    ],
)
def test_a_route_refusal_repeats_no_name(tmp_path: Path, route: Route, profiles: list[dict[str, str]]) -> None:
    config = gateway_config(tmp_path, routing={"profiles": profiles})

    with pytest.raises(CredentialError) as raised:
        check_key(config, route)

    assert "pasted" not in str(raised.value).lower()
