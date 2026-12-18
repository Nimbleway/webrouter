"""How a standalone run is judged: each rule that always holds, and what counts as a break against the baseline."""

from __future__ import annotations

import copy
import zipfile
from pathlib import Path
from typing import Any

import pytest

from tests.standalone.compare import against_baseline, invariants, project
from tests.standalone.envs import wheel_facts

VENV = "/tmp/run/base"
ENVIRONMENT = {
    "forbidden_distributions": [],
    "gateway_importable": False,
    "net_guard": True,
    "web_router_file": f"{VENV}/web_router",
}
KEYLESS = {"search": ["nimble"], "extract": ["jina"]}
ANSWERED = {"search": ["standalone", ["https://example.com/"]], "fallback": "standalone"}


def _observed() -> dict[str, Any]:
    return {
        "wheel": {
            "packages": ["web_router"],
            "entry_points": ["webrouter"],
            "requires": ["httpx"],
            "extras": {"mcp": ["mcp"]},
        },
        "venvs": {"base": VENV, "mcp": VENV},
        "direct": {
            "environment": dict(ENVIRONMENT),
            "sync": {**ANSWERED, "failure": "AllProvidersFailedError"},
            "async": dict(ANSWERED),
            "keyless": dict(KEYLESS),
            "framework_imports": {"web_router.integrations.openai": "ok"},
            "forbidden_modules": [],
        },
        "api": {"WebRouter": ["method:search", "method:search.query"]},
        "cli": {"refused": {"ok": True, "error": "ProviderNotFoundError"}},
        "mcp": {
            "environment": dict(ENVIRONMENT),
            "mcp": {"tools": ["search"], "budget_status_error": False, "keyless": dict(KEYLESS)},
        },
        "network": [],
        "state": [],
    }


def test_a_clean_run_passes() -> None:
    observed = _observed()
    assert invariants(observed) == []
    assert against_baseline(project(observed), observed) == ([], [])


@pytest.mark.parametrize(
    ("path", "value", "expected"),
    [
        (("wheel", "requires"), ["httpx", "sqlalchemy"], "wheel declares sqlalchemy"),
        (("wheel", "packages"), ["web_router", "web_router_gateway"], "wheel ships web_router_gateway"),
        (("direct", "environment", "forbidden_distributions"), ["webrouter-gateway"], "server distribution"),
        (("mcp", "environment", "gateway_importable"), True, "importable"),
        (("direct", "environment", "web_router_file"), "/repo/src/web_router", "not the clean venv"),
        (("direct", "environment", "web_router_file"), f"{VENV}2/web_router", "not the clean venv"),
        (("mcp", "environment", "net_guard"), False, "network guard is not loaded"),
        (("mcp", "mcp", "keyless"), {"search": [], "extract": ["jina"]}, "other keyless chains"),
        (("direct", "forbidden_modules"), ["sqlite3"], "loaded sqlite3"),
        (("direct", "async", "fallback"), "broken", "async direct calls"),
        (("direct", "keyless", "search"), [], "no keyless search chain"),
        (("network",), ["12 connect ('1.2.3.4', 443)"], "network attempt"),
        (("state",), [".cache/web-router/db.sqlite"], "state written"),
        (("cli", "refused", "ok"), False, "CLI refused failed"),
        (("mcp", "mcp", "budget_status_error"), True, "budget_status"),
    ],
)
def test_each_invariant_fails_its_run(path: tuple[str, ...], value: Any, expected: str) -> None:
    observed = _observed()
    target = observed
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    assert any(expected in problem for problem in invariants(observed))


def _changed(edit: Any) -> tuple[list[str], list[str]]:
    observed = _observed()
    baseline = copy.deepcopy(project(observed))
    edit(observed)
    return against_baseline(baseline, observed)


def test_a_lost_parameter_fails_and_a_new_one_is_a_note() -> None:
    failures, notes = _changed(lambda o: o["api"].update(WebRouter=["method:search", "method:search.timeout"]))
    assert failures == ["public API WebRouter: method:search.query removed"]
    assert notes == ["public API WebRouter: method:search.timeout added"]


def test_a_lost_public_name_fails() -> None:
    failures, _ = _changed(lambda o: o["api"].clear())
    assert failures == ["public API: WebRouter removed"]


def test_a_new_base_dependency_fails_but_a_new_mcp_tool_does_not() -> None:
    def edit(observed: dict[str, Any]) -> None:
        observed["wheel"]["requires"].append("requests")
        observed["mcp"]["mcp"]["tools"].append("answer")

    failures, notes = _changed(edit)
    assert failures == ["base dependency: requests added"]
    assert notes == ["MCP tool: answer added"]


@pytest.mark.parametrize(
    ("edit", "expected"),
    [
        (lambda o: o["wheel"]["entry_points"].clear(), "entry point: webrouter removed"),
        (lambda o: o["mcp"]["mcp"]["tools"].clear(), "MCP tool: search removed"),
        (lambda o: o["wheel"]["extras"].clear(), "extra: mcp removed"),
    ],
)
def test_a_removed_entry_point_tool_or_extra_fails(edit: Any, expected: str) -> None:
    assert _changed(edit) == ([expected], [])


def test_a_dependency_dropped_from_an_extra_is_a_note() -> None:
    assert _changed(lambda o: o["wheel"]["extras"]["mcp"].clear()) == ([], ["extra mcp: mcp removed"])


def test_a_changed_framework_import_fails() -> None:
    failures, _ = _changed(lambda o: o["direct"]["framework_imports"].update({"web_router.integrations.openai": "x"}))
    assert [failure.split(":")[0] for failure in failures] == ["framework_imports changed"]


def test_a_changed_error_type_fails() -> None:
    failures, _ = _changed(lambda o: o["direct"]["sync"].update(failure="ProviderError"))
    assert len(failures) == 1
    assert failures[0].startswith("errors changed:")
    assert "-> {'direct': 'ProviderError'" in failures[0]


def test_wheel_facts_split_base_and_extra_requirements(tmp_path: Path) -> None:
    wheel = tmp_path / "webrouter-1.0-py3-none-any.whl"
    metadata = (
        "Name: webrouter\nRequires-Dist: httpx>=0.27\nRequires-Dist: Typing_Extensions>=4.10\n"
        "Provides-Extra: answer\nRequires-Dist: pywin32>=311; sys_platform == 'win32' and extra == \"extract\"\n"
    )
    with zipfile.ZipFile(wheel, "w") as archive:
        archive.writestr("web_router/__init__.py", "")
        archive.writestr("webrouter-1.0.dist-info/METADATA", metadata)
        archive.writestr(
            "webrouter-1.0.dist-info/entry_points.txt", "[console_scripts]\nwebrouter = web_router.cli:main\n"
        )
    assert wheel_facts(wheel) == {
        "packages": ["web_router"],
        "entry_points": ["webrouter"],
        "requires": ["httpx", "typing-extensions"],
        "extras": {"answer": [], "extract": ["pywin32"]},
    }
