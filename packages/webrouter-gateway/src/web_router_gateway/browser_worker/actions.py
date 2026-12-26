"""What the Gateway may ask of a worker's session: the body of each request."""

from __future__ import annotations

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from web_router.types_page import PageFormat, PageLoadState, Viewport
from web_router_gateway.browser_worker.constants import LONGEST_SECONDS

Seconds = Annotated[float, Field(gt=0, le=LONGEST_SECONDS)]


class OpenSession(BaseModel):
    """Starts the browser. ``timeout`` is how long the session may live, and always set: nothing else ends it."""

    model_config = ConfigDict(extra="forbid")

    timeout: Seconds
    viewport: Viewport | None = None


class Action(BaseModel):
    """One page action. Its fields are the arguments of the handle's method."""

    model_config = ConfigDict(extra="forbid")


class Goto(Action):
    url: str
    wait_until: PageLoadState | None = None
    timeout: Seconds | None = None


class Snapshot(Action):
    max_chars: int | None = None
    timeout: Seconds | None = None


class Click(Action):
    ref: str | None = None
    selector: str | None = None
    timeout: Seconds | None = None


class Type(Action):
    text: str = Field(repr=False)
    ref: str | None = None
    selector: str | None = None
    submit: bool = False
    timeout: Seconds | None = None


class Press(Action):
    key: str


class TakeScreenshot(Action):
    full_page: bool = False
    timeout: Seconds | None = None


class Read(Action):
    format: PageFormat = "text"
    timeout: Seconds | None = None


ACTIONS: dict[str, type[Action]] = {
    "goto": Goto,
    "snapshot": Snapshot,
    "click": Click,
    "type": Type,
    "press": Press,
    "screenshot": TakeScreenshot,
    "read": Read,
}
"""Each action by the name of the handle's method that runs it."""
