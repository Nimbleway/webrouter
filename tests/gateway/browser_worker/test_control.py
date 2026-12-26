"""Who may drive the page, and what becomes of the agent's actions when that changes."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any

import pytest

from tests.gateway.browser_worker.conftest import HERE, OTHER, FakeHandle, Worker
from web_router.mcp.navigation import NavigationGuard, NavigationPolicy
from web_router_gateway.browser_worker import control as control_module
from web_router_gateway.browser_worker.control import AgentNotInControl, Control, TakeoverRefused
from web_router_gateway.browser_worker.link import Link
from web_router_gateway.browser_worker.person import PersonGuard


@dataclass
class FakeLink:
    """Lists what it was asked. ``fails`` is what connecting a person raises."""

    page: Any = None
    asked: list[str] = field(default_factory=list)
    fails: Exception | None = None
    given: object = None
    """The page a person gets."""

    async def to_person(self) -> object:
        self.asked.append("person")
        if self.fails is not None:
            raise self.fails
        return self.given

    def __getattr__(self, name: str) -> Any:
        async def ask() -> None:
            self.asked.append(name)

        return ask


@pytest.fixture
def link(monkeypatch: pytest.MonkeyPatch) -> FakeLink:
    async def idle(page: object) -> None:
        if page == "stuck":
            await asyncio.Event().wait()
        if page == "broken":
            raise ValueError

    monkeypatch.setattr(control_module, "idle", idle)
    for name in ("FINISH_SECONDS", "REST_SECONDS", "HAND_BACK_SECONDS", "TAKEOVER_SECONDS"):
        monkeypatch.setattr(control_module, name, 0.05)
    return FakeLink()


@pytest.fixture
def control(link: FakeLink) -> Control:
    return Control(link)  # type: ignore[arg-type]


async def test_the_action_under_way_ends_first_and_the_one_behind_it_never_runs(
    control: Control, link: FakeLink
) -> None:
    gate, ran = asyncio.Event(), []

    async def action(name: str) -> str:
        ran.append(name)
        await gate.wait()
        return name

    first = asyncio.create_task(control.act(lambda _: action("first")))
    second = asyncio.create_task(control.act(lambda _: action("second")))
    await asyncio.sleep(0)
    taking = asyncio.create_task(control.take_over())
    await asyncio.sleep(0.01)
    assert link.asked == [], "the person waits for the action"
    gate.set()

    assert await first == "first"
    with pytest.raises(AgentNotInControl):
        await second
    await taking
    assert (ran, link.asked) == (["first"], ["person"])


async def test_an_action_that_does_not_end_in_time_is_cut_short_and_the_page_stopped(
    control: Control, link: FakeLink
) -> None:
    acting = asyncio.create_task(control.act(lambda _: asyncio.Event().wait()))
    await asyncio.sleep(0)

    await control.take_over()

    with pytest.raises(AgentNotInControl):
        await acting
    assert link.asked == ["stop", "person"]


async def test_a_caller_that_gives_up_ends_its_own_action(control: Control) -> None:
    acting = asyncio.create_task(control.act(lambda _: asyncio.Event().wait()))
    await asyncio.sleep(0)
    acting.cancel()

    with pytest.raises(asyncio.CancelledError):
        await acting
    assert await control.act(lambda _: asyncio.sleep(0, "next")) == "next"


async def test_the_agent_gets_nothing_done_until_it_has_the_page_again(control: Control, link: FakeLink) -> None:
    await control.hand_back()  # it has the page
    await control.take_over()
    await control.take_over()  # the person has it
    with pytest.raises(AgentNotInControl):
        await control.act(lambda _: asyncio.sleep(0))

    await control.hand_back()

    assert await control.act(lambda _: asyncio.sleep(0, "done")) == "done"
    assert link.asked == ["person", "to_agent"]


@pytest.mark.parametrize(
    ("page", "logged"),
    [("stuck", ""), ("broken", "checked, so it counts as not at rest: ValueError"), (None, "to a person: OSError")],
)
async def test_after_a_refused_takeover_nobody_has_the_page_and_either_can_get_it(
    control: Control, link: FakeLink, caplog: pytest.LogCaptureFixture, page: str | None, logged: str
) -> None:
    link.page, link.fails = page, None if page else OSError("no connection")
    with pytest.raises(TakeoverRefused):
        await control.take_over()
    assert logged in caplog.text and bool(logged) == bool(caplog.text)
    assert ("in idle" in caplog.text) == (page == "broken"), "where it was raised"
    with pytest.raises(AgentNotInControl):
        await control.act(lambda _: asyncio.sleep(0))
    link.page = link.fails = None

    await control.take_over()
    await control.hand_back()

    assert await control.act(lambda _: asyncio.sleep(0, "done")) == "done"


async def test_a_page_that_stops_answering_as_the_person_connects_is_not_given(
    control: Control, link: FakeLink
) -> None:
    link.given = "stuck"
    with pytest.raises(TakeoverRefused):
        await control.take_over()


async def test_a_frame_being_emptied_is_done_before_the_persons_connection_ends() -> None:
    done: list[str] = []

    async def goto(url: str) -> None:
        await asyncio.sleep(0.02)
        done.append(url)

    async def stop() -> None:
        done.append("disconnected")

    guard = PersonGuard(NavigationGuard(NavigationPolicy(allow_private=False)))
    guard._blank(SimpleNamespace(goto=goto))  # type: ignore[arg-type]
    link = Link(FakeHandle(), lambda: None)  # type: ignore[arg-type]
    link._person = (SimpleNamespace(stop=stop), guard)  # type: ignore[assignment]
    await link.release()

    assert done == ["about:blank", "disconnected"]


async def test_a_page_that_never_rests_is_emptied_before_the_agent_gets_it(control: Control, link: FakeLink) -> None:
    await control.take_over()
    link.page = "stuck"

    await control.hand_back()

    assert link.asked == ["person", "stop", "empty", "to_agent"]


async def test_a_refusal_names_its_reason_and_only_for_the_session_there_is(
    worker: Worker, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def refuse(_control: Control) -> None:
        _control._holder = None
        raise TakeoverRefused

    monkeypatch.setattr(Control, "take_over", refuse)
    await worker.start()

    takeover, action = await worker.post(f"{HERE}/takeover"), await worker.post(f"{HERE}/click", {"ref": "e1"})
    others = [(await worker.post(f"{OTHER}/{path}")).status_code for path in ("takeover", "handback")]
    back = await worker.post(f"{HERE}/handback")

    assert (takeover.status_code, takeover.json()["error"]["type"]) == (409, "TakeoverRefused")
    assert (action.status_code, action.json()["error"]["type"]) == (409, "AgentNotInControl")
    assert (others, back.status_code) == ([404, 404], 204)
    assert (await worker.post(f"{HERE}/click", {"ref": "e1"})).status_code == 200
