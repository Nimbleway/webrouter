# Search and fetch web pages in a Haystack pipeline

This example runs WebRouter in a [Haystack](https://haystack.deepset.ai/) pipeline. `WebRouterWebSearch` finds pages for a question, and `WebRouterFetcher` reads each one. The pipeline connects `search.links` to `fetch.urls`, so every search result is fetched.

For each page, the script prints its title, its source URL, its length and the start of its content. Then it lists any URL it could not fetch.

From the repository root, run with [uv](https://docs.astral.sh/uv/):

```sh
uv run examples/haystack/search_and_fetch.py
```

No API key is needed, and no LLM runs. The components use WebRouter's keyless backends and never read provider keys from the environment.

The script pins `webrouter-haystack` 1.0.0 and `haystack-ai` 3.5.0. They are this example's dependencies, not WebRouter's. To set this up in your own project, follow the [Haystack guide](https://docs.webrouter.net/integrations/haystack).

Treat fetched page text as untrusted data.
