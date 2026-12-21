"""What a call record and an attempt record accept, and what they refuse without showing the value."""

from __future__ import annotations

from typing import Any

import pytest

from web_router_gateway.storage.events import AttemptRecord, CallRecord


@pytest.mark.parametrize("uuid", ["8f14e45fceea167a5a36dedd4bea2543", "8f14e45f-ceea-167a-5a36-dedd4bea2543"])
def test_a_uuid_is_an_identifier(uuid: str) -> None:
    assert CallRecord(decision_id=uuid).decision_id == uuid


@pytest.mark.parametrize(
    "name",
    [
        "req_8f14e45f-ceea-467a-9a36-dedd4bea2543",
        "team-search-quality-evaluation-emea-prod-1",
        "Team-Search-Quality-Evaluation-EMEA-Prod-1",
        "searchqualityevaluation-emea-production-1",
    ],
)
def test_a_long_name_with_short_words_is_an_identifier(name: str) -> None:
    assert CallRecord(team_id=name).team_id == name


def test_a_refusal_states_the_digest_limit_the_check_applies() -> None:
    with pytest.raises(ValueError, match="no run of 40 letters and digits and no mixed-case token of 40 or more"):
        CallRecord(team_id="a" * 40)


@pytest.mark.parametrize(
    "digest",
    ["a" * 40, "h:" + "0f" * 20, "n4bQgYhMfWWaL-qgxVrQFaO_TxsrC4Is0V1sFbDwCgg", "sk-" + "Ab1" * 14],
)
def test_a_hash_or_token_is_not_an_identifier(digest: str) -> None:
    with pytest.raises(ValueError, match="decision_id"):
        CallRecord(decision_id=digest)


@pytest.mark.parametrize(
    ("changes", "field"),
    [
        ({"estimated_micros": -1}, "estimated_micros"),
        ({"total_ms": True}, "total_ms"),
        ({"total_ms": 1.5}, "total_ms"),
        ({"answered_position": -1}, "answered_position"),
        ({"method": 7}, "method"),
        ({"method": "Search"}, "method"),
        ({"domains": ("example.com", "example.com")}, "domains"),
        ({"domains": ("localhost",)}, "domain"),
        ({"domains": ("Example.com",)}, "domain"),
        ({"domains": ("user@example.com",)}, "domain"),
        ({"domains": ("example.com:8080",)}, "domain"),
        ({"domains": (None,)}, "domain"),
        ({"domains": ("192.168.0.1",)}, "domain"),
        ({"domains": ("0f" * 20 + ".example.com",)}, "domain"),
        ({"domains": ("n4bqgyhmfwwal-qgxvrqfao-txsrc4is0v1sfbdwcgg.example.com",)}, "domain"),
        ({"total_ms": 2**63}, "total_ms"),
        ({"attempts": ("tavily",)}, "attempts"),
    ],
)
def test_a_call_record_refuses_what_its_columns_cannot_hold(changes: dict[str, Any], field: str) -> None:
    with pytest.raises(ValueError, match=field):
        CallRecord(**changes)


@pytest.mark.parametrize(
    ("changes", "field"),
    [
        ({"provider": "tavily search"}, "provider"),
        ({"error_class": "timed out"}, "error_class"),
        ({"estimated_micros": -5}, "estimated_micros"),
        ({"error_class": "c" * 65}, "error_class"),
    ],
)
def test_an_attempt_record_refuses_free_text_and_negative_money(changes: dict[str, Any], field: str) -> None:
    values: dict[str, Any] = {"provider": "tavily", "outcome": "failed", **changes}
    with pytest.raises(ValueError, match=field):
        AttemptRecord(**values)
