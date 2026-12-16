"""Which published webrouter versions a webrouter-ddrm release is tried with, and which versions may be released."""

from __future__ import annotations

from typing import Any

import pytest

from scripts.ddrm_release_check import accepting

LIVE, YANKED = [{"yanked": False}], [{"yanked": True}]


def _pypi(*published: str) -> Any:
    needs = {
        "0.18.0": ["httpx>=0.27"],
        "0.19.0": ["webrouter-ddrm<1,>=0.2.0"],
        "0.20.0": ["webrouter-ddrm<1,>=0.2.0"],
        "0.21.0": ["webrouter-ddrm<1,>=0.2.0"],
        "1.0.0": ["webrouter-ddrm<2,>=1.0.0"],
        "1.1.0": None,
    }
    answers: dict[str, Any] = {f"webrouter/{v}": {"info": {"requires_dist": r}} for v, r in needs.items()}
    answers["webrouter"] = {"releases": {v: YANKED if v == "0.20.0" else LIVE for v in needs}}
    answers["webrouter-ddrm"] = {"releases": dict.fromkeys(published, LIVE)}
    return answers.__getitem__


@pytest.mark.parametrize(("version", "want"), [("0.3.0", ["0.19.0", "0.21.0"]), ("1.0.0", ["1.0.0"])])
def test_every_published_webrouter_that_would_install_it_is_tried(version: str, want: list[str]) -> None:
    assert accepting(version, _pypi("0.2.0")) == want


def test_the_first_release_needs_nothing_published() -> None:
    assert accepting("0.2.0", _pypi()) == ["0.19.0", "0.21.0"]


@pytest.mark.parametrize("version", ["0.2.0", "0.9.0", "0.10.0"])
def test_a_version_not_above_every_published_one_is_refused(version: str) -> None:
    with pytest.raises(ValueError, match=r"not above 0\.10\.0"):
        accepting(version, _pypi("0.2.0", "0.10.0"))
