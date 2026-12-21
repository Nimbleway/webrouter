"""Data APIs: find an endpoint in the catalog and call it, with no key.

`find_data_api_endpoints()` searches the local catalog and calls nothing.
`call_data_api()` calls one endpoint on the vendor's own API and returns the
vendor's JSON untouched. PyPI's JSON API needs no key; most vendors need
yours, and the error names the variable to set.

Run it with::

    pip install webrouter
    python examples/data_api.py webrouter
"""

from __future__ import annotations

import sys

from web_router import WebRouter


def main() -> None:
    project = sys.argv[1] if len(sys.argv) > 1 else "webrouter"

    with WebRouter() as router:
        for endpoint in router.find_data_api_endpoints("pypi package metadata", limit=3):
            print(f"{endpoint.id}: {endpoint.summary}")
        response = router.call_data_api("pypi.project.get", {"project": project})

    info = response.data["info"]
    print(f"\n{info['name']} {info['version']}: {info['summary']}")


if __name__ == "__main__":
    main()
