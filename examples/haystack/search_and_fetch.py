# /// script
# requires-python = ">=3.11"
# dependencies = ["webrouter-haystack==1.0.0", "haystack-ai==3.5.0"]
# ///
"""Search the web and fetch the result pages in one Haystack pipeline, with no LLM and no API key."""

import sys

from haystack import Pipeline
from haystack.core.errors import PipelineRuntimeError
from haystack_integrations.components.fetchers.webrouter import WebRouterFetcher
from haystack_integrations.components.websearch.webrouter import WebRouterWebSearch

from web_router import WebRouterError

QUERY = "What is new in Python 3.14?"
PREVIEW_CHARS = 300


def main() -> None:
    pipeline = Pipeline()
    pipeline.add_component("search", WebRouterWebSearch(top_k=3))
    pipeline.add_component("fetch", WebRouterFetcher())
    pipeline.connect("search.links", "fetch.urls")

    try:
        result = pipeline.run({"search": {"query": QUERY}})
    except PipelineRuntimeError as error:
        if not isinstance(error.__cause__, WebRouterError):
            raise
        sys.exit(f"No page could be searched or fetched:\n{error}")

    for document in result["fetch"]["documents"]:
        print(document.meta["title"])
        print(f"Source: {document.meta['url']} ({len(document.content)} characters)")
        print(f"{document.content[:PREVIEW_CHARS]}\n")
    for failure in result["fetch"]["meta"]["failures"]:
        print(f"Could not fetch {failure['url']}: {failure['error']}")


if __name__ == "__main__":
    main()
