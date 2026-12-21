"""EveryInfra's fixed-size actions describe their documented pagination inputs."""

import pytest

from web_router import WebRouter


@pytest.mark.parametrize(
    ("action", "page_size"),
    [
        ("twitter.replies", "up to 20 replies"),
        ("facebook.ads", "up to 20 ads per page and up to 200 ads in total"),
        ("youtube.search", "up to 10 videos"),
        ("linkedin.person_posts", "up to 10 posts"),
    ],
)
def test_fixed_size_pages(action: str, page_size: str) -> None:
    with WebRouter() as router:
        endpoint = router.data_api_endpoint(f"everyinfra.{action}")

    description = endpoint.params["params"].description.lower()
    assert "limit" not in description
    assert page_size in description
    assert "next_page_token" in description
    assert "as page_token" in description
