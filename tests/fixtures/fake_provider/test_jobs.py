"""The fake vendor's research and browse jobs: scripted lifecycles, each submit, poll and cancel on the books."""

from __future__ import annotations

import pytest
from tests.fixtures.fake_provider import FakeVendor, Step

from web_router import AsyncWebRouter, WebRouter
from web_router.exceptions import ProviderError


def test_research_runs_for_its_polls_then_completes(vendor: FakeVendor, router: WebRouter) -> None:
    vendor.script("vendor-a", "research.submit", Step.ok(0.1, polls=2))

    response = router.research("q", provider="vendor-a")

    assert (response.answer, response.request_id, response.cost_usd) == ("vendor-a researched q", "att-0001", 0.1)
    assert vendor.ledger.rows() == [
        ("vendor-a", "research.submit", "acct-a", "ok", 0.1),
        ("vendor-a", "research.poll", "acct-a", "ok", 0.0),
        ("vendor-a", "research.poll", "acct-a", "ok", 0.0),
    ]
    assert [call.subject for call in vendor.ledger.calls[1:]] == ["att-0001", "att-0001"]


async def test_browse_failure_is_reported_by_the_job(vendor: FakeVendor, arouter: AsyncWebRouter) -> None:
    vendor.script("vendor-b", "browse.submit", Step.ok(0.2, job_fails="the site said no"))

    with pytest.raises(ProviderError, match="the site said no"):
        await arouter.browse("buy it", provider="vendor-b")

    assert vendor.ledger.rows() == [("vendor-b", "browse.submit", "acct-b", "ok", 0.2)]


def test_lost_submission_leaves_a_charged_job_the_caller_cannot_name(vendor: FakeVendor, router: WebRouter) -> None:
    vendor.script("vendor-a", "research.submit", Step.lost(0.5, polls=3))

    with pytest.raises(ProviderError):
        router.research("q", provider="vendor-a")

    job = vendor.jobs["att-0001"]
    assert (job.provider, job.alias, job.polled, job.cancelled) == ("vendor-a", "acct-a", 0, False)
    assert vendor.ledger.charged() == 0.5


def test_a_poll_can_fail_and_a_job_can_be_cancelled(vendor: FakeVendor, router: WebRouter) -> None:
    vendor.script("vendor-a", "research.submit", Step.ok(polls=5))
    vendor.script("vendor-a", "research.poll", Step.disconnect())
    job = router.submit_research("q", provider="vendor-a")

    with pytest.raises(ProviderError):
        job.status()
    assert job.cancel() is True

    assert vendor.jobs[job.job_id].cancelled
    assert [(c.method, c.fate) for c in vendor.ledger.calls] == [
        ("research.submit", "ok"),
        ("research.poll", "disconnect"),
        ("research.cancel", "ok"),
    ]
