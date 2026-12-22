"""Data APIs: find an endpoint in the local catalog, then call it with no key.

Run it with::

    pip install webrouter
    python examples/data_api.py
"""

from __future__ import annotations

from web_router import WebRouter


def main() -> None:
    with WebRouter() as router:
        for endpoint in router.find_data_api_endpoints("pypi package metadata", limit=3):
            print(f"{endpoint.id}: {endpoint.summary}")  # the local catalog: nothing is called yet
        response = router.call_data_api("pypi.project.get", {"project": "webrouter"})

    info = response.data["info"]
    print(f"\n{info['name']} {info['version']}: {info['summary']}")


if __name__ == "__main__":
    main()
