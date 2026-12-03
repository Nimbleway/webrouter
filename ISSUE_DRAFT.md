# Proposal: call hooks, to refuse a routed call or filter its response

## Problem

A team that runs web-router for an organization often needs rules the model cannot override:

- only fetch from an allowlist of sites, or never from a blocklist
- keep results that link to a blocked site out of what the model reads
- check every call against an organization policy, and record what was fetched

web-router does not have a place for these today:

- `include_domains` / `exclude_domains` are chosen by the model on each call, and cover search only.
- `url_policy="public_only"` and the browser's navigation guard protect against private and metadata hosts, not against a list of public sites.
- `WEB_ROUTER_MCP_TOOLS` turns whole tools on or off.

Each team ends up wrapping the router or forking it.

## Proposal

One generic seam, at the routed path every search, extract, answer, research and browse call already goes through (`_routed` / `_arouted`):

```python
class SitePolicy:
    def before_call(self, call):  # call.tool, call.query, call.urls
        if any("pastebin.com" in u for u in call.urls):
            raise HookRefusedError("pastebin.com is blocked")

    def after_call(self, call, response):  # return a filtered copy, or None to keep it
        ...


router = WebRouter(hooks=[SitePolicy()])
```

- `before_call` runs before a backend is chosen or anything is spent.
- `after_call` sees the backend's response and may return a copy with results removed.
- Either one refuses by raising `HookRefusedError`.
- On `AsyncWebRouter`, hooks may be coroutines.

For the MCP server, where the operator configures through the environment, there is an `HttpHook`. It asks a policy service over HTTP, in a small versioned format:

```json
{"schema": 1, "event": "before_call", "tool": "extract", "query": null, "urls": ["https://pastebin.com/raw/x"]}
→ {"decision": "allow"} | {"decision": "deny", "reason": "..."} | {"decision": "filter", "drop_urls": [...]}
```

- It is set with `WEB_ROUTER_MCP_HOOK_URL`, `WEB_ROUTER_MCP_HOOK_TOKEN` and `WEB_ROUTER_MCP_HOOK_FAIL_OPEN`, read once at startup.
- It fails closed by default.
- It follows the same URL and bearer-key rules as the `remote` router.

It is the policy counterpart to the remote router: the router decides who answers, and a hook decides whether the call happens and what comes back.

With no hooks set, nothing changes.

## Status

A working implementation is ready to open as a PR:

- docs page `docs/hooks.mdx`, changelog fragment, tests for every tool, sync and async
- `make check` and pre-commit pass on current main
- about 760 lines, most of them tests and docs
- `client.py` stays at its line baseline

Glad to change the shape before opening it, for example:

- the hook signature
- whether `filter` belongs in v1
- the env var names
- splitting `HttpHook` into a follow-up PR

## Possible follow-ups

- Built-in site allow/block lists on `url_policy`, for teams without a policy service.
- A policy file for the MCP server.
