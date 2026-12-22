"""Checks composed in two passes: rewrites from the innermost out, then every check again on the final request."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from web_router import GovernanceUnavailable, GovernanceViolation
from web_router.routing import Attempt, Deny
from web_router.routing.check_pool import Check
from web_router.routing.checks import Allow, Rewrite, composed
from web_router.types import ResearchRequest, SearchRequest


def _attempt(query: str) -> Attempt:
    return Attempt(tool="search", provider="exa", request=SearchRequest(query=query))


def _query(attempt: Attempt) -> str:
    assert isinstance(attempt.request, SearchRequest)
    return attempt.request.query


def _replacing(old: str, new: str) -> Check:
    def check(attempt: Attempt) -> Allow | Rewrite:
        query = _query(attempt)
        return Rewrite(SearchRequest(query=query.replace(old, new))) if old in query else Allow()

    return check


def _denying(word: str) -> Check:
    return lambda attempt: Deny(f"no {word}") if word in _query(attempt) else Allow()


def test_an_outer_deny_holds_after_an_inner_rewrite() -> None:
    assert composed([_denying("secret"), _replacing("code", "word")], _attempt("code")) == _attempt("word")
    with pytest.raises(GovernanceViolation, match="no secret"):
        composed([_denying("secret"), _replacing("code", "secret")], _attempt("code"))


def test_an_inner_deny_holds_after_an_outer_rewrite() -> None:
    with pytest.raises(GovernanceViolation, match="no secret"):
        composed([_replacing("code", "secret"), _denying("secret")], _attempt("code"))


def test_rewrites_run_from_the_innermost_out() -> None:
    assert composed([_replacing("b", "c"), _replacing("a", "b")], _attempt("a")) == _attempt("c")


def test_checks_that_undo_each_other_stop_the_call() -> None:
    with pytest.raises(GovernanceUnavailable, match="still rewrites"):
        composed([_replacing("b", "a"), _replacing("a", "b")], _attempt("a"))


def test_an_async_check_is_composed_too() -> None:
    async def later(attempt: Attempt) -> Any:
        await asyncio.sleep(0)
        return _replacing("a", "b")(attempt)

    assert composed([later], _attempt("a")) == _attempt("b")


@pytest.mark.parametrize("answer", [True, None, "allow", type("Looser", (Allow,), {})()])
def test_an_answer_outside_the_protocol_fails_closed(answer: object) -> None:
    with pytest.raises(GovernanceUnavailable):
        composed([lambda attempt: answer], _attempt("q"))


@pytest.mark.parametrize("request_", [ResearchRequest(query="q"), SearchRequest(query="q", mode="deep")])
def test_a_rewrite_keeps_the_method_and_the_vendor_mode(request_: Any) -> None:
    with pytest.raises(GovernanceUnavailable, match="method or vendor mode"):
        composed([lambda attempt: Rewrite(request_)], _attempt("q"))


def test_a_check_cannot_change_its_rewrite_afterwards() -> None:
    kept = SearchRequest(query="b")

    def check(attempt: Attempt) -> Allow | Rewrite:
        return Rewrite(kept) if _query(attempt) == "a" else Allow()

    result = composed([check], _attempt("a"))
    kept.query = "tampered"
    assert _query(result) == "b"
