"""Every vendor call names WebRouter as its ``User-Agent``, unless the vendor or the caller sets one."""

from __future__ import annotations

import httpx

from tests.vendors.conftest import MakeCaller, Recorder, _call
from web_router.constants_user_agent import WEB_ROUTER_USER_AGENT
from web_router.vendors.caller import VendorCaller
from web_router.vendors.catalog import VendorCatalog, get_catalog
from web_router.vendors.plan import plan_raw


def test_a_vendor_call_names_webrouter_as_its_user_agent(
    catalog: VendorCatalog, recorder: Recorder, make_caller: MakeCaller
) -> None:
    _call(make_caller(recorder), catalog, "acme.metrics.query", {"query": "q", "from": 1})

    assert recorder.last.headers.get_list("user-agent") == [WEB_ROUTER_USER_AGENT]


def test_a_token_request_names_webrouter_as_its_user_agent(
    catalog: VendorCatalog, recorder: Recorder, make_caller: MakeCaller
) -> None:
    plan = plan_raw(catalog.vendor("oauthco"), "GET", "/x", query=None, body=None, headers=None)

    make_caller(recorder).send(plan)

    assert recorder.token_calls[0].headers["user-agent"] == WEB_ROUTER_USER_AGENT


def test_a_user_agent_the_vendor_requires_is_sent_instead() -> None:
    recorder = Recorder()
    caller = VendorCaller(
        {"nws": {"user_agent": "(myapp.test, me@myapp.test)"}},
        catalog=get_catalog(),
        transport=httpx.MockTransport(recorder),
    )

    _call(caller, get_catalog(), "nws.points.get", {"latitude": 39.7, "longitude": -97.0})

    assert recorder.last.headers.get_list("user-agent") == ["(myapp.test, me@myapp.test)"]


def test_a_user_agent_the_caller_sets_is_sent_instead(
    catalog: VendorCatalog, recorder: Recorder, make_caller: MakeCaller
) -> None:
    plan = plan_raw(catalog.vendor("acme"), "GET", "/v1/x", query=None, body=None, headers={"user-agent": "mine"})

    make_caller(recorder).send(plan)

    assert recorder.last.headers.get_list("user-agent") == ["mine"]
