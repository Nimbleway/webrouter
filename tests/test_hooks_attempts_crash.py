"""A hook that dies with a ``BaseException`` refuses the call, even failing open: only a check that ran out of time
gives no decision."""

from __future__ import annotations

import asyncio

import pytest

from tests.routing_helpers import Ranker
from tests.test_hooks_attempts import NoClosed, Sent, sent
from web_router import GovernanceUnavailable, PolicyUnavailableError, WebRouter
from web_router.hooks import PolicyCall

__all__ = ["sent"]  # the shared fixture

DEATHS = [pytest.param(SystemExit, id="system-exit"), pytest.param(asyncio.CancelledError, id="cancelled")]


class Dies(NoClosed):
    """Fails open, and dies with ``death`` on every check, or only on a ``plan()`` prompt's when ``prompts_only``."""

    def __init__(self, death: type[BaseException], *, prompts_only: bool = False) -> None:
        super().__init__(fail_open=True)
        self.death, self.prompts_only = death, prompts_only

    async def before_call(self, call: PolicyCall) -> None:
        if "prompt" in call.data or not self.prompts_only:
            raise self.death


@pytest.mark.parametrize("death", DEATHS)
def test_a_hook_that_dies_on_an_attempt_refuses_it_failing_open(
    sent: Sent, death: type[BaseException], caplog: pytest.LogCaptureFixture
) -> None:
    with WebRouter("open", hooks=[Dies(death)]) as router, pytest.raises(GovernanceUnavailable, match=death.__name__):
        router.search("q")
    assert sent.to == []
    assert "so the call goes through" not in caplog.text


@pytest.mark.parametrize("death", DEATHS)
def test_a_hook_that_dies_on_a_prompt_refuses_the_plan_failing_open(
    fake_extract_provider: object, death: type[BaseException]
) -> None:
    ranker = Ranker("fake")
    config = {"auto": {"chain": ["fake"]}, "fake": {}}
    hook = Dies(death, prompts_only=True)
    with (
        WebRouter(provider_config=config, router=ranker, hooks=[hook]) as router,
        pytest.raises(PolicyUnavailableError, match=death.__name__),
    ):
        router.plan("read https://example.com/a", tool="extract")
    assert ranker.seen == []
