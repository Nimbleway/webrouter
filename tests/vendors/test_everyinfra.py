"""EveryInfra's X replies guidance describes the documented pagination inputs."""

from web_router import WebRouter


def test_x_replies_describes_fixed_size_pages() -> None:
    with WebRouter() as router:
        endpoint = router.data_api_endpoint("everyinfra.twitter.replies")

    description = endpoint.params["params"].description.lower()
    assert "limit" not in description
    assert "up to 20 replies" in description
    assert "next_page_token" in description
    assert "as page_token" in description
