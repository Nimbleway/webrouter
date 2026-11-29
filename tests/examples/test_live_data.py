"""examples/live_data.py: which vendor it picks, and that only Nimble runs a source, no network."""

from __future__ import annotations

import sys
from collections.abc import Iterator
from types import ModuleType
from typing import Any

import pytest

from tests.examples.helpers import load_example
from tests.live_data_env_helpers import clear_live_data_credentials


@pytest.fixture
def example() -> Iterator[ModuleType]:
    try:
        yield load_example("live_data")
    finally:
        sys.modules.pop("live_data", None)


@pytest.mark.parametrize(
    ("configured", "picked"),
    [(["apify", "nimble"], "nimble"), (["apify", "oxylabs"], "apify"), ([], None)],
)
def test_nimble_is_picked_first_then_any_other_vendor(
    example: ModuleType, configured: list[str], picked: str | None
) -> None:
    assert example.vendor(configured) == picked


def test_no_live_data_key_says_what_to_set(example: ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    clear_live_data_credentials(monkeypatch)
    with pytest.raises(SystemExit, match="NIMBLE_API_KEY"):
        example.main()


def test_another_vendor_lists_and_describes_on_itself_but_runs_nothing(
    example: ModuleType,
    fake_live_data_provider: Any,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # Off Nimble the first source can be any third-party scraper billed per result, so the example stops short of it.
    monkeypatch.setattr(fake_live_data_provider, "_run", lambda self, request: pytest.fail("ran a source off Nimble"))
    example.main("fake")
    out = capsys.readouterr().out
    assert "fake holds 2 sources" in out
    assert "books_pdp: what books_pdp extracts" in out
