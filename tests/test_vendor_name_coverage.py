"""Every method and error with a ``provider`` name has the ``vendor`` one, and either reaches the same backend."""

from __future__ import annotations

import inspect
import json
from pathlib import Path
from typing import Any, get_type_hints

import pytest

import web_router
from tests.test_evals import FakeJudge
from web_router import (
    AnswerResponse,
    AsyncBrowserHandle,
    AsyncWebRouter,
    BenchmarkRun,
    BrowseJob,
    BrowseResponse,
    BrowserHandle,
    BrowserSession,
    ExtractBenchmarkRun,
    ExtractResponse,
    LiveDataResponse,
    LiveDataSource,
    LiveDataSourcePage,
    ResearchJob,
    ResearchResponse,
    WebRouter,
    WebRouterError,
)
from web_router.cli import run
from web_router.evals.datasets import Dataset, Question
from web_router.evals.types import EvaluationRow, ProviderScore
from web_router.exceptions_reattach import ReattachUnsupportedError
from web_router.spend import SpendEntry, SpendLog
from web_router.types import SearchRequest

ROUTERS = [WebRouter, AsyncWebRouter]


METHODS_WITH_A_VENDOR = [
    name
    for name, method in inspect.getmembers(WebRouter, inspect.isfunction)
    if not name.startswith("_") and {"provider", "names"} & set(inspect.signature(method).parameters)
]


@pytest.mark.parametrize("router_cls", ROUTERS)
@pytest.mark.parametrize("name", METHODS_WITH_A_VENDOR)
async def test_every_method_reads_both_names(router_cls: type, name: str) -> None:
    """A method that dropped ``vendor`` would call it unexpected, not a second name for ``provider``."""
    method = getattr(router_cls(), name)
    required = [
        p
        for p in inspect.signature(method).parameters.values()
        if p.default is p.empty and p.kind is p.POSITIONAL_OR_KEYWORD
    ]
    with pytest.raises(TypeError, match="not both"):
        result = method(*["q" for _ in required], vendor="exa", provider="tavily")
        if inspect.isawaitable(result):
            await result


def test_every_error_with_a_provider_names_its_vendor() -> None:
    for error in (getattr(web_router, name) for name in web_router.__all__):
        if not (isinstance(error, type) and issubclass(error, WebRouterError)):
            continue
        if "self.provider =" in inspect.getsource(error):
            assert hasattr(error, "vendor"), error.__name__
    assert ReattachUnsupportedError("exa", "job", "why").vendor == "exa"


CALLS: list[tuple[str, tuple[Any, ...]]] = [
    ("live_data_sources", ()),
    ("live_data_source", ("a-source",)),
    ("reattach_research", ("job", "q")),
    ("reattach_browse", ("job", "task")),
    ("estimate", (SearchRequest(query="q"),)),
    ("search", ("q",)),
]


@pytest.mark.parametrize(("method", "args"), CALLS)
@pytest.mark.parametrize("name", ["vendor", "provider"])
def test_either_name_reaches_the_backend_it_names(method: str, args: tuple[Any, ...], name: str) -> None:
    with WebRouter() as router, pytest.raises(WebRouterError, match="no-such-vendor"):
        getattr(router, method)(*args, **{name: "no-such-vendor"})


@pytest.mark.parametrize("method", ["reattach_research", "reattach_browse"])
def test_reattaching_needs_the_vendor_the_run_started_on(method: str) -> None:
    with WebRouter() as router, pytest.raises(TypeError, match="vendor="):
        getattr(router, method)("job", "q")


def test_what_a_call_returns_names_its_vendor() -> None:
    returned = [ResearchJob, BrowseJob, BrowserHandle, AsyncBrowserHandle, LiveDataSource, LiveDataSourcePage]
    for kind in [*returned, BenchmarkRun, ExtractBenchmarkRun]:
        assert hasattr(kind, "vendor"), kind.__name__
    source = LiveDataSource(provider="nimble", name="a-source")
    assert source.vendor == "nimble"
    assert "vendor" not in source.model_dump()


@pytest.mark.parametrize("name", ["vendor", "provider"])
def test_an_empty_name_is_not_an_estimate_on_auto(name: str) -> None:
    with WebRouter() as router, pytest.raises(WebRouterError, match="Unknown"):
        router.estimate(SearchRequest(query="q"), **{name: ""})


@pytest.mark.parametrize("router", ROUTERS)
@pytest.mark.parametrize("method", ["open_browser", "reattach_research", "reattach_browse"])
def test_a_methods_annotations_are_readable_at_run_time(router: type, method: str) -> None:
    assert "return" in get_type_hints(getattr(router, method))


def test_spend_lines_and_report_rows_name_the_vendor_that_served(tmp_path: Path, fake_provider: Any) -> None:
    router = WebRouter("fake")
    log = router.log_spend(tmp_path / "spend.jsonl")
    assert isinstance(log, SpendLog)
    router.search("q")
    logged = log.entries()
    dataset = Dataset(name="one", questions=[Question(question="q", answer="a")])
    report = router.evaluate(dataset, providers=["fake"], judge=FakeJudge({"q": "a"}))

    produced = [*logged, *report.rows, *report.scores]

    assert [type(row) for row in produced] == [SpendEntry, EvaluationRow, ProviderScore]
    assert [row.vendor for row in produced] == ["fake"] * 3
    assert not any("vendor" in row.model_dump() for row in produced)


@pytest.mark.parametrize(
    "response",
    [
        AnswerResponse(provider="exa", query="q"),
        ExtractResponse(provider="exa"),
        ResearchResponse(provider="exa", query="q"),
        BrowseResponse(provider="exa", task="a task"),
        BrowserSession(provider="exa", session_id="one", cdp_url="ws://127.0.0.1:9222"),
        LiveDataResponse(provider="exa", source="a-source"),
    ],
    ids=lambda response: type(response).__name__,
)
def test_a_response_names_its_vendor(response: Any) -> None:
    assert response.vendor == response.provider == "exa"


def test_the_clis_vendor_flag_picks_the_backend(fake_provider: Any, capsys: pytest.CaptureFixture[str]) -> None:
    assert run(["search", "q", "--vendor", "fake"]) == 0
    assert json.loads(capsys.readouterr().out)["provider"] == "fake"


def test_the_vendor_flag_picks_the_live_data_backend(
    fake_live_data_provider: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run(["live-data", "sources", "--vendor", "fake"]) == 0
    assert json.loads(capsys.readouterr().out)["provider"] == "fake"
