"""A result holding half a character, which has no UTF-8 form, can still be sent."""

from __future__ import annotations

import pytest

from web_router.mcp.messages import output_result
from web_router.mcp.shaping import ToolOutput


@pytest.mark.parametrize(("end", "sent"), [("\ud83c", "?"), ("\U0001f389", "\U0001f389")], ids=["half", "whole"])
def test_half_a_character_is_replaced_in_every_part_of_a_result(end: str, sent: str) -> None:
    result = output_result(ToolOutput(payload={"title": f"title {end}"}, text=f"tree {end}"))
    assert result.structured_content == {"title": f"title {sent}"}
    assert [block.model_dump()["text"] for block in result.content] == [f'{{"title":"title {sent}"}}', f"tree {sent}"]
    assert result.model_dump_json()
