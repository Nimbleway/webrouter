from __future__ import annotations

import importlib

import pytest
from pydantic import BaseModel

import web_router.constants
from web_router.constants import _described
from web_router.mcp.env_credentials import OPTIONAL_KEYS


class _Undocumented(BaseModel):
    query: str


def test_an_mcp_argument_without_a_description_fails_instead_of_publishing_null() -> None:
    with pytest.raises(ValueError, match=r"_Undocumented\.query"):
        _described(_Undocumented, "query")


@pytest.mark.parametrize(
    ("home", "name"),
    [
        ("constants_jina", "JINA_BASE_URL"),
        ("constants_jina", "JINA_EXTRACT_FORMATS"),
        ("constants_brightdata", "BRIGHTDATA_BASE_URL"),
        ("constants_brightdata", "BRIGHTDATA_EXTRACT_FORMATS"),
        ("constants_oxylabs", "OXYLABS_BASE_URL"),
        ("constants_oxylabs", "OXYLABS_EXTRACT_FORMATS"),
    ],
)
def test_a_moved_constant_is_still_importable_from_its_old_home(home: str, name: str) -> None:
    assert getattr(web_router.constants, name) is getattr(importlib.import_module(f"web_router.{home}"), name)


def test_optional_keys_is_still_importable() -> None:
    assert OPTIONAL_KEYS == ("JINA_API_KEY",)
