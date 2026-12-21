"""An ``admit`` hook's outcomes: a ``Deny`` stops the call, and a hook that fails or answers anything else fails closed.

Offline: the fake Exa fails first, so ``auto`` falls through to Tavily; the index backends answer a stub transport.
"""

from __future__ import annotations

from collections.abc import Callable

import pytest

from tests._search_index_fakes import Sent, search_with, sent_fixture  # noqa: F401
from tests.attempts_helpers import CHAIN, fake_backends
from web_router import AsyncWebRouter, GovernanceUnavailable, GovernanceViolation, WebRouter
from web_router.routing import Attempt, AttemptResult, Deny, attempt_hooks


def _deny(provider: str) -> Callable[[Attempt], bool | Deny]:
    def admit(attempt: Attempt) -> bool | Deny:
        return Deny("not for this key") if attempt.provider == provider else True

    return admit


def test_a_denial_stops_the_chain_before_the_next_backend(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = fake_backends(monkeypatch, 500)
    results: list[AttemptResult] = []
    with attempt_hooks(admit=_deny("tavily"), on_result=results.append), pytest.raises(GovernanceViolation) as caught:
        WebRouter(provider_config=CHAIN).search("q")
    assert calls.tavily == [] and len(calls.exa) == 1
    assert caught.value.code == "governance_violation" and "search:tavily: not for this key" in str(caught.value)
    assert [(r.provider, r.error) for r in results] == [("exa", "500")], "the denied attempt was never sent"


def test_a_denial_of_the_first_member_sends_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = fake_backends(monkeypatch)
    with attempt_hooks(admit=_deny("exa")), pytest.raises(GovernanceViolation):
        WebRouter(provider_config=CHAIN).search("q")
    assert calls.exa == [] and calls.tavily == []


def test_a_denied_named_backend_raises_the_violation(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = fake_backends(monkeypatch)
    with attempt_hooks(admit=_deny("tavily")), pytest.raises(GovernanceViolation):
        WebRouter(provider_config=CHAIN).search("q", provider="tavily")
    assert calls.tavily == []


@pytest.mark.parametrize("decision", [None, 1, "yes", Deny], ids=["none", "truthy", "text", "class"])
def test_anything_but_a_bool_or_a_deny_fails_closed(monkeypatch: pytest.MonkeyPatch, decision: object) -> None:
    calls = fake_backends(monkeypatch)
    with attempt_hooks(admit=lambda attempt: decision), pytest.raises(GovernanceUnavailable) as caught:  # type: ignore[arg-type,return-value]
        WebRouter(provider_config=CHAIN).search("q")
    assert calls.exa == [] and calls.tavily == []
    assert caught.value.code == "governance_unavailable"


def test_a_hook_that_raises_fails_closed_without_its_message(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = fake_backends(monkeypatch)

    def broken(attempt: Attempt) -> bool:
        raise RuntimeError("policy store at 10.0.0.5 is down")

    with attempt_hooks(admit=broken), pytest.raises(GovernanceUnavailable) as caught:
        WebRouter(provider_config=CHAIN).search("q")
    assert calls.exa == [] and isinstance(caught.value.__cause__, RuntimeError)
    assert "RuntimeError" in str(caught.value) and "10.0.0.5" not in str(caught.value)


def test_a_violation_the_hook_raises_itself_is_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_backends(monkeypatch)

    def strict(attempt: Attempt) -> bool:
        raise GovernanceViolation("blocked upstream")

    with attempt_hooks(admit=strict), pytest.raises(GovernanceViolation, match="blocked upstream"):
        WebRouter(provider_config=CHAIN).search("q")


def test_an_indexed_search_it_denies_makes_no_general_web_request(sent: Sent) -> None:
    sent.failing = {"exa"}
    with attempt_hooks(admit=_deny("tavily")), pytest.raises(GovernanceViolation):
        search_with(chain=["exa", "tavily", "nimble"], index="news")
    assert sent.names == ["exa"]


async def test_the_async_call_stops_the_same_way(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = fake_backends(monkeypatch, 500)
    async with AsyncWebRouter(provider_config=CHAIN) as router:
        with attempt_hooks(admit=_deny("tavily")), pytest.raises(GovernanceViolation):
            await router.search("q")
        with attempt_hooks(admit=lambda attempt: None), pytest.raises(GovernanceUnavailable):  # type: ignore[arg-type,return-value]
            await router.search("q")
    assert calls.tavily == [] and len(calls.exa) == 1
