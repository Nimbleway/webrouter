"""What a live view takes as something a person did."""

from __future__ import annotations

import json
from typing import Any

import pytest
from pydantic import ValidationError

from web_router_gateway.browser_worker.inputs import read

MOUSE = {"type": "mouse", "tab": 1, "event": "mouseMoved", "x": 1, "y": 2}
WHEEL = {"type": "wheel", "tab": 1, "x": 1, "y": 2, "dx": 0, "dy": 3}
KEY = {"type": "key", "tab": 1, "down": True, "key": "a", "code": "KeyA", "number": 65}
PASTE = {"type": "paste", "tab": 1, "text": "a"}
ANSWER = {"type": "answer", "id": 1, "accept": True}
CLOSE = {"type": "close_tab", "tab": 1}


@pytest.mark.parametrize(
    "given",
    [MOUSE, WHEEL, KEY, {**PASTE, "text": "a" * 100_000}, ANSWER, {**ANSWER, "text": "a" * 10_000}, CLOSE],
)
def test_what_a_person_can_do_is_taken(given: dict[str, Any]) -> None:
    read(json.dumps(given))


@pytest.mark.parametrize(
    "given",
    [
        {**MOUSE, "x": 100_001},
        {**MOUSE, "y": float("nan")},
        {**MOUSE, "event": "mouseWheel"},
        {**MOUSE, "buttons": 8},
        {**MOUSE, "clicks": 4},
        {**WHEEL, "dy": -100_001},
        {**KEY, "modifiers": 16},
        {**KEY, "number": 256},
        {**KEY, "key": "a" * 33},
        {**KEY, "code": "a" * 33},
        {**KEY, "text": "a" * 9},
        {**KEY, "commands": ["paste"]},
        {**PASTE, "text": "a" * 100_001},
        {**ANSWER, "text": "a" * 10_001},
        {"type": "drag"},
        {"type": "close_tab"},
        {"type": "paste", "text": "a"},
    ],
)
def test_what_a_person_could_not_do_is_refused(given: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        read(json.dumps(given))
