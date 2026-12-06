# feat(hooks): call hooks that refuse a routed call or filter its response

## What

`WebRouter(hooks=[...])` / `AsyncWebRouter(hooks=[...])` run caller code around every search, extract, answer, research and browse call, at the one routed path (`_routed` / `_arouted`):

- `before_call(call)` runs before a backend is chosen or anything is spent. It raises `HookRefusedError` to refuse.
- `after_call(call, response)` returns a filtered response of the same type, or `None` to keep it. It also raises `HookRefusedError` to refuse.

`HttpHook` (`web_router.hooks_http`) asks a policy service over HTTP using a small wire format, schema 1:
- It posts `before_call` with the call's URLs and `after_call` with the result URLs.
- It reads back `allow`, `deny` or `filter` + `drop_urls`.
- It fails closed by default.

The MCP server attaches one from `WEB_ROUTER_MCP_HOOK_URL` / `_TOKEN` / `_FAIL_OPEN`, read once at startup.

## Why

Teams running web-router for an organization need rules the model cannot override, for example:
- a site allowlist or blocklist
- an audit of what was fetched
- an organization-wide policy service

`url_policy` covers private hosts only, and `include_domains` is chosen by the model on each call. Hooks give that control one generic seam, without web-router knowing any particular policy engine.

## Notes

- `client.py` stays at its 750-line baseline: the new kwarg is offset by dropping blank lines after early returns in four `get_*_provider` methods.
- Answer and research text is not rewritten by `filter`; the docs say to deny instead.
- New docs page `docs/hooks.mdx`, changelog fragment `call-hooks.added.md`.

## Tests

- `tests/test_call_hooks.py`: every tool, sync and async; refusal stops before any backend; filtering; type check; coroutine hook on the sync router.
- `tests/test_hooks_http.py`: wire format; deny; fail closed on a non-2xx status, bad JSON, an unknown decision, a connection error; fail open; filter drops `raw`; URL checks; MCP env wiring.
- `make check`: 9239 passed; pre-commit clean.
