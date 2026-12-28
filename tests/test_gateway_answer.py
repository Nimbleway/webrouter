"""A Gateway's answer whose shape the response model looks into before pydantic can refuse it."""

from __future__ import annotations

import pytest

from web_router.client_gateway_answer import read_answer
from web_router.exceptions_gateway import GatewayError
from web_router.types_live_data import LiveDataResponse


def test_records_that_are_no_list_make_the_answer_unreadable() -> None:
    body = b'{"vendor": "nimble", "source": "pdp", "records": {"id": 1}}'
    with pytest.raises(GatewayError, match="may have been billed") as caught:
        read_answer(LiveDataResponse, "nimble", 200, {}, body)
    assert caught.value.code == "unreadable_answer"
