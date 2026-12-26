"""What a person does through a live view: mouse, wheel, keys, pasted text, and what is theirs to say of its tabs."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from web_router_gateway.browser_worker.constants import LONGEST_ANSWER

Position = Annotated[float, Field(ge=-100_000, le=100_000)]
Modifiers = Annotated[int, Field(ge=0, le=15)]
"""Chromium's own sum: 1 Alt, 2 Ctrl, 4 Meta, 8 Shift."""


class _Input(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class _ToTab(_Input):
    tab: int
    """The one the person saw as they did this, by the number the view told. It is not done to any other."""


class Mouse(_ToTab):
    type: Literal["mouse"]
    event: Literal["mouseMoved", "mousePressed", "mouseReleased"]
    x: Position
    y: Position
    button: Literal["none", "left", "middle", "right"] = "none"
    buttons: int = Field(0, ge=0, le=7)
    clicks: int = Field(0, ge=0, le=3)
    modifiers: Modifiers = 0

    def call(self) -> tuple[str, dict[str, Any]]:
        given = self.model_dump(include={"x", "y", "button", "buttons", "modifiers"})
        return "Input.dispatchMouseEvent", {**given, "type": self.event, "clickCount": self.clicks}


class Wheel(_ToTab):
    type: Literal["wheel"]
    x: Position
    y: Position
    dx: Position
    dy: Position
    modifiers: Modifiers = 0

    def call(self) -> tuple[str, dict[str, Any]]:
        given = self.model_dump(include={"x", "y", "modifiers"})
        return "Input.dispatchMouseEvent", {**given, "type": "mouseWheel", "deltaX": self.dx, "deltaY": self.dy}


class Key(_ToTab):
    type: Literal["key"]
    down: bool
    key: str = Field(max_length=32)
    code: str = Field(max_length=32)
    number: int = Field(ge=0, le=255)
    """The key's Windows virtual key code, which is what a page reads as ``keyCode``."""
    text: str = Field("", max_length=8)
    """What the key types, if anything."""
    modifiers: Modifiers = 0

    def call(self) -> tuple[str, dict[str, Any]]:
        given = {"key": self.key, "code": self.code, "windowsVirtualKeyCode": self.number, "modifiers": self.modifiers}
        if not self.down:
            return "Input.dispatchKeyEvent", {**given, "type": "keyUp"}
        if not self.text:
            return "Input.dispatchKeyEvent", {**given, "type": "rawKeyDown"}
        return "Input.dispatchKeyEvent", {**given, "type": "keyDown", "text": self.text, "unmodifiedText": self.text}


class Paste(_ToTab):
    type: Literal["paste"]
    text: str = Field(max_length=100_000)

    def call(self) -> tuple[str, dict[str, Any]]:
        return "Input.insertText", {"text": self.text}


class Answer(_Input):
    """What the person says to the page's dialog ``id``. Any other is left as it is."""

    type: Literal["answer"]
    id: int
    accept: bool
    text: str = Field("", max_length=LONGEST_ANSWER)


class CloseTab(_ToTab):
    type: Literal["close_tab"]


Input = Mouse | Wheel | Key | Paste | Answer | CloseTab
_INPUT: TypeAdapter[Input] = TypeAdapter(Annotated[Input, Field(discriminator="type")])


def read(message: str) -> Input:
    """What ``message`` says.

    Raises:
        ValidationError: if it says nothing a person could do. Its text quotes the message, which can hold a password.
    """
    return _INPUT.validate_json(message)
