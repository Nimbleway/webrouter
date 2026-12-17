"""Which published webrouter versions a webrouter-ddrm release is tried with, and which versions may be released."""

from __future__ import annotations

from email.message import Message
from typing import Any
from urllib.error import HTTPError

import pytest

from scripts.data_driven_release_check import accepting, pypi

LIVE, YANKED = [{"yanked": False}], [{"yanked": True}]


def _pypi(*published: str) -> Any:
    needs = {
        "0.18.0": ["httpx>=0.27"],
        "0.19.0": ["webrouter-ddrm<1,>=0.2.0"],
        "0.20.0": ["webrouter-ddrm<1,>=0.2.0"],
        "0.21.0": ["webrouter-ddrm<1,>=0.2.0"],
        "1.0.0": ["webrouter-ddrm<2,>=1.0.0"],
        "1.1.0": None,
        "1.2.0": ["webrouter-ddrm<2,>=1.0.0; extra == 'data-driven'"],
    }
    answers: dict[str, Any] = {f"webrouter/{v}": {"info": {"requires_dist": r}} for v, r in needs.items()}
    answers["webrouter"] = {"releases": {v: YANKED if v == "0.20.0" else LIVE for v in needs}}
    answers["webrouter-ddrm"] = {"releases": dict.fromkeys(published, LIVE)}
    return answers.__getitem__


@pytest.mark.parametrize("spelling", ["WebRouter_DDRM", "webrouter.ddrm", "webrouter-ddrm"])
def test_a_requirement_spelled_another_way_still_counts(spelling: str) -> None:
    answers: dict[str, Any] = {
        "webrouter-ddrm": {"releases": {"0.2.0": LIVE}},
        "webrouter": {"releases": {"0.19.0": LIVE}},
        "webrouter/0.19.0": {"info": {"requires_dist": [f"{spelling}<1,>=0.2.0"]}},
    }
    assert accepting("0.3.0", answers.__getitem__) == ["0.19.0"]


@pytest.mark.parametrize(("version", "want"), [("0.3.0", ["0.19.0", "0.21.0"]), ("1.0.0", ["1.0.0", "1.2.0"])])
def test_every_published_webrouter_that_would_install_it_is_tried(version: str, want: list[str]) -> None:
    assert accepting(version, _pypi("0.2.0")) == want


def test_the_first_release_needs_nothing_published() -> None:
    assert accepting("0.2.0", _pypi()) == ["0.19.0", "0.21.0"]


@pytest.mark.parametrize("version", ["0.2.0", "0.9.0", "0.10.0"])
def test_a_version_not_above_every_published_one_is_refused(version: str) -> None:
    with pytest.raises(ValueError, match=r"not above 0\.10\.0"):
        accepting(version, _pypi("0.2.0", "0.10.0"))


def test_a_pre_release_on_pypi_does_not_block_a_lower_release() -> None:
    assert accepting("0.3.0", _pypi("0.2.0", "1.0.0rc1")) == ["0.19.0", "0.21.0"]


def _refuse(code: int, monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(url: str, timeout: float) -> Any:
        raise HTTPError(url, code, "", Message(), None)

    monkeypatch.setattr("scripts.data_driven_release_check.urlopen", refuse)


def test_a_package_pypi_does_not_have_yet_has_no_releases(monkeypatch: pytest.MonkeyPatch) -> None:
    _refuse(404, monkeypatch)
    assert pypi("webrouter-ddrm") == {"releases": {}}


@pytest.mark.parametrize(("path", "code"), [("webrouter-ddrm", 500), ("webrouter", 404), ("webrouter/0.19.0", 404)])
def test_any_other_refusal_from_pypi_stops_the_release(path: str, code: int, monkeypatch: pytest.MonkeyPatch) -> None:
    _refuse(code, monkeypatch)
    with pytest.raises(HTTPError):
        pypi(path)
