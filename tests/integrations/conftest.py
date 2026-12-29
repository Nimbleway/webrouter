"""Backends named ``named`` for the integration tests that pick a backend by name."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from tests.conftest import FakeAnswerProvider, FakeExtractProvider, FakeProvider
from web_router.registry import (
    register_extract_provider,
    register_provider,
    unregister_extract_provider,
    unregister_provider,
)
from web_router.registry_answer import register_answer_provider, unregister_answer_provider


class Named(FakeProvider):
    name = "named"


class NamedExtract(FakeExtractProvider):
    name = "named"


class NamedAnswer(FakeAnswerProvider):
    name = "named"


@pytest.fixture
def named_backends() -> Iterator[None]:
    """Registers ``named`` as a search, extract and answer backend for one test."""
    register_provider("named", Named)
    register_extract_provider("named", NamedExtract)
    register_answer_provider("named", NamedAnswer)
    yield
    unregister_provider("named")
    unregister_extract_provider("named")
    unregister_answer_provider("named")
