"""CAPTCHA solving is limited to the sites the caller names: how they are read, and the manifest they are written to."""

from __future__ import annotations

import copy
import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from pydantic import SecretStr

from tests.providers import local_browser_helpers
from tests.providers.captcha_extension_helpers import (
    CAPSOLVER,
    KEY,
    MANIFEST,
    SITES_VARIABLE,
    contents,
    extension,
    no_solver_environment,
    root,
)
from tests.providers.local_browser_helpers import FakeProcess
from web_router import CaptchaSolver, WebRouter
from web_router._environment import environment
from web_router.exceptions import ConfigurationError
from web_router.mcp.messages import error_text
from web_router.providers import _local_captcha, local
from web_router.providers._captcha_extension import ResolvedSolver, resolve_solver, stage_extension

__all__ = ["extension", "no_solver_environment", "root"]

launch = local_browser_helpers.launch

pytestmark = pytest.mark.usefixtures("no_solver_environment")


def _sites(extension: Path, sites: Any = ()) -> tuple[str, ...]:
    settings = {"api_key": KEY, "sites": sites, "extension_path": extension}
    return resolve_solver(CaptchaSolver.model_validate(settings)).sites


# -- Which sites are named ---------------------------------------------------


@pytest.mark.parametrize(
    ("named", "read"),
    [
        ("example.com", "example.com"),
        (" Shop.Example.COM. ", "shop.example.com"),
        ("*.Example.com", "*.example.com"),
        ("localhost", "localhost"),
        ("my_app.internal", "my_app.internal"),
        ("127.0.0.1", "127.0.0.1"),
        ("::1", "[::1]"),
        ("[2001:DB8:0::1]", "[2001:db8::1]"),
        ("b\u00fccher.example", "xn--bcher-kva.example"),
        ("*.fa\u00df.de", "*.xn--fa-hia.de"),
    ],
)
def test_a_site_is_read_as_chrome_spells_it(named: str, read: str, extension: Path) -> None:
    assert _sites(extension, [named]) == (read,)


@pytest.mark.parametrize(
    "entry",
    [
        "https://example.com",
        "//example.com",
        "example.com/login",
        "example.com:8443",
        "[::1]:8443",
        "user@example.com",
        "*",
        "*.",
        "*.com",
        "*.localhost",
        "*.*.com",
        "*.127.0.0.1",
        "*.[::1]",
        "shop.*.com",
        "*example.com",
        "<all_urls>",
        "example..com",
        ".example.com",
        "exa mple.com",
        "example.com\nother.com",
        "127.1",
        "1.2.3.4.5",
        "0x7f000001",
        "fe80::1%eth0",
        "\uff0a.com",
        "example.com\uff0flogin",
        "fa\u00df_.example",
    ],
)
@pytest.mark.parametrize("given", ["in code", "in the environment"])
def test_an_entry_that_is_no_host_is_refused_by_its_place(
    given: str, entry: str, extension: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(SITES_VARIABLE, f"good.example,{entry}")
    sites = ["good.example", entry] if given == "in code" else ()
    source = "captcha_solver.sites" if given == "in code" else SITES_VARIABLE
    with pytest.raises(ConfigurationError) as raised:
        _sites(extension, sites)

    assert str(raised.value).startswith(f"Entry 2 of {source} is not a site")


@pytest.mark.parametrize("blank", ["", " "])
def test_a_blank_entry_is_refused_in_a_list_and_left_out_of_a_string(blank: str, extension: Path) -> None:
    with pytest.raises(ConfigurationError, match="Entry 2"):
        _sites(extension, ["example.com", blank])
    assert _sites(extension, f"example.com,{blank}") == ("example.com",)


def test_a_password_in_an_entry_is_not_repeated(extension: Path) -> None:
    with pytest.raises(ConfigurationError) as raised:
        _sites(extension, ["https://user:site-password@example.com"])
    assert "site-password" not in str(raised.value)


def test_an_international_name_is_refused_when_it_cannot_be_converted(
    extension: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(sys.modules, "idna", None)
    with pytest.raises(ConfigurationError, match="Entry 1"):
        _sites(extension, ["b\u00fccher.example"])


@pytest.mark.parametrize("sites", ["example.com", "example.com, *.example.org"])
def test_a_string_is_read_as_a_comma_separated_list(sites: str, extension: Path) -> None:
    assert _sites(extension, sites) == tuple(each.strip() for each in sites.split(","))


def test_sites_in_code_win_over_the_environment(extension: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(SITES_VARIABLE, "one.example, two.example,one.example")
    assert _sites(extension, ["code.example"]) == ("code.example",)
    for unset in ((), "", " "):
        assert _sites(extension, unset) == ("one.example", "two.example")


def test_the_variable_is_not_read_when_the_environment_is_off(extension: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(SITES_VARIABLE, "example.com")
    with environment(False), pytest.raises(ConfigurationError, match="none is named"):
        _sites(extension)


@pytest.mark.parametrize("sites", [(), ["https://example.com"]], ids=["none", "not a host"])
def test_without_a_site_nothing_is_requested_copied_or_started(
    sites: Any, launch: Any, extension: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    done: list[str] = []
    monkeypatch.setattr(_local_captcha.httpx, "post", lambda *args, **kwargs: done.append("requested"))
    monkeypatch.setattr(local.tempfile, "mkdtemp", lambda **kwargs: done.append("copied"))
    before = contents(extension)
    config = {"local": {"captcha_solver": {"api_key": KEY, "sites": sites, "extension_path": extension}}}
    with WebRouter(provider_config=config) as router, pytest.raises(ConfigurationError):
        router.open_browser("local", solve_captchas=True)
    assert done == [] and FakeProcess.instances == [] and contents(extension) == before


def test_a_missing_site_is_reported_before_the_extension_is_looked_for(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError, match="none is named"):
        _sites(tmp_path / "nowhere")


def test_the_refusal_names_both_settings_and_an_mcp_client_only_the_variable(extension: Path) -> None:
    with pytest.raises(ConfigurationError) as raised:
        _sites(extension)
    assert SITES_VARIABLE in str(raised.value) and "{'captcha_solver': {'sites': [...]}}" in str(raised.value)
    shown = error_text(raised.value)
    assert SITES_VARIABLE in shown and "provider_config" not in shown and "load_env" not in shown
    with environment(False):
        assert SITES_VARIABLE not in error_text(raised.value)


# -- What the staged manifest opens, and to whom -----------------------------


def _staged(extension: Path, root: Path, manifest: dict[str, Any], *sites: str) -> dict[str, Any]:
    (extension / "manifest.json").write_text(json.dumps(manifest))
    solver = ResolvedSolver(CAPSOLVER, SecretStr(KEY), sites or ("example.com",), extension)
    staged: dict[str, Any] = json.loads((stage_extension(solver, extension, root) / "manifest.json").read_text())
    return staged


def test_scripts_and_files_for_every_site_are_limited_to_the_named_ones_and_the_rest_dropped(
    extension: Path, root: Path
) -> None:
    manifest = {**MANIFEST, "optional_host_permissions": ["<all_urls>"]}
    staged = _staged(extension, root, manifest, "example.com", "*.example.org", "[::1]")

    named = ["*://example.com/*", "*://*.example.org/*", "*://[::1]/*"]
    expected: dict[str, Any] = copy.deepcopy(MANIFEST)
    for_every_site = [MANIFEST["content_scripts"][0], MANIFEST["content_scripts"][3]]
    expected["content_scripts"] = [{**script, "matches": named} for script in for_every_site]
    expected["web_accessible_resources"][0]["matches"] = named
    expected["host_permissions"] = [*named, "*://api.capsolver.com/*"]
    assert staged == expected


@pytest.mark.parametrize("every", ["<all_urls>", "*://*/*", "http://*/*", "https://*/captcha/*"])
def test_each_way_to_say_every_site_is_limited(every: str, extension: Path, root: Path) -> None:
    manifest: dict[str, Any] = copy.deepcopy(MANIFEST)
    manifest["content_scripts"][0]["matches"] = ["*://*.hcaptcha.com/*", every]
    manifest["web_accessible_resources"][0]["matches"] = [every]
    assert every not in json.dumps(_staged(extension, root, manifest))


def test_a_file_open_only_to_another_site_is_open_to_none(extension: Path, root: Path) -> None:
    manifest: dict[str, Any] = copy.deepcopy(MANIFEST)
    narrow = {"resources": ["frame.html"], "matches": ["https://*.hcaptcha.com/*"]}
    manifest["web_accessible_resources"].append(narrow)
    assert [files["resources"] for files in _staged(extension, root, manifest)["web_accessible_resources"]] == [["*"]]


def _with(field: str, value: Any) -> Callable[[dict[str, Any]], None]:
    return lambda manifest: manifest.__setitem__(field, value)


def _matching(field: str, matches: Any) -> Callable[[dict[str, Any]], None]:
    return lambda manifest: manifest[field][-1].__setitem__("matches", matches)


UNCLEAR: dict[str, Callable[[dict[str, Any]], None]] = {
    "no scripts": lambda manifest: manifest.pop("content_scripts"),
    "no script for every site": lambda manifest: manifest.update(content_scripts=manifest["content_scripts"][1:3]),
    "scripts of another shape": _with("content_scripts", {"matches": ["<all_urls>"]}),
    "a script with no sites": lambda manifest: manifest["content_scripts"][-1].pop("matches"),
    "a script with an empty list": _matching("content_scripts", []),
    "a script for a whole top-level domain": _matching("content_scripts", ["*://*.com/*"]),
    "a script for every local file": _matching("content_scripts", ["file:///*"]),
    "a script for something unknown": _matching("content_scripts", ["*://*:*/*"]),
    "no list of open files": lambda manifest: manifest.pop("web_accessible_resources"),
    "open files as a plain list": _with("web_accessible_resources", ["*"]),
    "open files for a whole top-level domain": _matching("web_accessible_resources", ["*://*.com/*"]),
    "open files with no sites": lambda manifest: manifest["web_accessible_resources"][0].pop("matches"),
    "an older kind of extension": _with("manifest_version", 2),
    "messages from other pages": _with("externally_connectable", {"matches": ["*://*.example.net/*"]}),
    "a debugger for any page": _with("permissions", ["storage", "debugger"]),
    "scripts it can add later": _with("permissions", ["storage", "scripting"]),
    "scripts it can ask to add later": _with("optional_permissions", ["userScripts"]),
}


@pytest.mark.parametrize("change", UNCLEAR.values(), ids=UNCLEAR.keys())
def test_a_manifest_that_may_open_the_key_to_other_sites_is_refused(
    change: Callable[[dict[str, Any]], None], extension: Path, root: Path
) -> None:
    manifest: dict[str, Any] = copy.deepcopy(MANIFEST)
    change(manifest)
    with pytest.raises(ConfigurationError, match=r"unsupported extension layout.*manifest\.json"):
        _staged(extension, root, manifest)
    assert contents(root) == {}
