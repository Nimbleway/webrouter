"""The vendor each page ``auto`` merges is stored under, on both routers."""

from __future__ import annotations

import pytest

from tests.cache._routers import AUTO, PDF, A, B, Build, of
from web_router import (
    ExtractedDocument,
    ExtractResponse,
)
from web_router.constants_extract import MSG_EXTRACT_RAW_PDF

pytestmark = pytest.mark.filterwarnings("ignore:WebRouter:RuntimeWarning")  # the sync router, run by async tests


async def test_each_page_auto_merges_is_stored_under_the_vendor_that_read_it(members: None, build: Build) -> None:
    router = build("auto", router=AUTO, per_vendor=True)
    await of(router.extract([A, B, PDF]))
    again = await of(router.extract([A, B, PDF]))
    theirs = await of(router.extract(B, provider="second"))
    pinned = await of(router.extract(A, provider="second"))

    assert [page.cache.vendor for page in again.documents] == ["first", "second", "parser"]
    assert theirs.documents[0].cache.status == "hit"
    assert pinned.documents[0].cache.status == "miss" and pinned.documents[0].content.startswith("second")


async def test_a_page_auto_passed_over_never_names_the_vendor_of_the_one_it_kept(members: None, build: Build) -> None:
    router = build("auto", router=AUTO)
    first = router.get_extract_provider("auto")._member(0)
    junk = ExtractedDocument(url=A, content="%PDF-1.7", format="markdown", warnings=[MSG_EXTRACT_RAW_PDF])
    first._respond = lambda request, urls: ExtractResponse(provider="first", documents=[junk])
    live = await of(router.extract(A))
    hit = await of(router.extract(A))

    assert live.documents[0].content.startswith("second")
    assert (hit.documents[0].cache.status, hit.documents[0].cache.vendor) == ("hit", "second")


async def test_a_page_two_vendors_read_alike_names_the_one_auto_kept(members: None, build: Build) -> None:
    router = build("auto", router=AUTO)
    chain = router.get_extract_provider("auto")
    elsewhere = ExtractedDocument(url="https://elsewhere.test/", content="Another site. " * 9, format="markdown")
    for position, name in enumerate(("first", "second")):  # an off-site page is passed over while a member is left
        answer = ExtractResponse(provider=name, documents=[elsewhere])
        chain._member(position)._respond = lambda request, urls, answer=answer: answer
    await of(router.extract(A))
    hit = await of(router.extract(A))

    assert (hit.documents[0].cache.status, hit.documents[0].cache.vendor) == ("hit", "second")
