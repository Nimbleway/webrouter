"""The MCP server itself: the tools, one resource, over stdio.

Built on the SDK's low-level :class:`~mcp.server.Server` rather than FastMCP, because the input schemas are not
knowable until the server starts: the ``provider`` enum is generated from the backends this machine is configured
for, which is the difference between offering a model a choice it can make and offering it fourteen names that will
throw.

The handlers are ordinary functions taking the session's
:class:`~web_router.mcp.tools.WebRouterTools`, so a test drives them directly
-- there is nothing here that needs a subprocess to exercise.

The server is also the owner of every browser session a model opened, so
:func:`serve` runs the idle reaper beside the protocol loop and, however the
loop ends -- the client closing stdin, a signal, a crash -- releases every
session before the process exits.

Because the schemas are generated from what is configured, ``load_env``
changes them, so the server advertises ``tools.listChanged`` and sends
``notifications/tools/list_changed`` after a load that configured a backend.
That reaches a client on the handshake protocol versions every client speaks
today; on the 2026-07-28 wire such notifications ride a
``subscriptions/listen`` stream this server does not serve, and the SDK drops
them, so a client there sees the new schemas when it next lists the tools.
"""

from __future__ import annotations

import base64
import json
from collections.abc import Callable, Mapping
from functools import partial
from typing import Any

import anyio
from mcp.server import NotificationOptions, Server, ServerRequestContext
from mcp.server.stdio import stdio_server
from mcp_types import (
    CallToolRequestParams,
    CallToolResult,
    ContentBlock,
    ImageContent,
    ListResourcesResult,
    ListToolsResult,
    PaginatedRequestParams,
    ReadResourceRequestParams,
    ReadResourceResult,
    TextContent,
)

from web_router._version import __version__
from web_router.constants import MCP_MIME_PNG, MCP_SERVER_NAME
from web_router.mcp.browser_profiles import configured_profiles, require_local_stdio
from web_router.mcp.caller_view import as_read, instructions, listed_tools
from web_router.mcp.env import EnvSources
from web_router.mcp.hooks import ToolChecks
from web_router.mcp.identity import LOCAL, Principal, serving
from web_router.mcp.masking import mask_configured, masking_too, render_masked
from web_router.mcp.messages import failure_result
from web_router.mcp.resources import list_resource_templates, list_resources, read_resource
from web_router.mcp.routing_config import McpRouting
from web_router.mcp.shutdown import exit_on_signal, shutdown
from web_router.mcp.tools import WebRouterTools
from web_router.mcp.untrusted import tool_output
from web_router.mcp.vendor_tools import renamed_tool, with_renamed_note

ToolsFor = Callable[[ServerRequestContext[object]], "tuple[WebRouterTools, Principal]"]  # per request, not session


def list_tools(tools: WebRouterTools, principal: Principal = LOCAL) -> ListToolsResult:
    """The tool list, generated against what this install is configured for, cut to what ``principal`` may use."""
    return ListToolsResult(tools=[tool for tool in listed_tools(tools) if principal.allows(tool.name)])


async def call_tool(
    tools: WebRouterTools, name: str, arguments: Mapping[str, Any], principal: Principal = LOCAL
) -> CallToolResult:
    """Run one tool, reporting a failure as a tool error rather than a transport one.

    A missing key or an unmappable parameter is something the model can act on, so it comes back as content the
    model reads, not as a JSON-RPC error it never sees. A caller's keys, given in code, are masked, and the
    environment is read only as their router reads it: errors for a caller name only the caller's own configuration.
    """
    name, renamed_note = renamed_tool(name)
    with masking_too(tools.router._config, tools.router._vendor_credentials), as_read(tools):
        checks = ToolChecks(tools, name, arguments)
        try:
            principal.check(name, tools.served)
            await checks.before()
            with serving(principal):  # what a tool runs through others, such as web_run, is cut to the caller's tools
                payload = with_renamed_note(await tools.call(name, arguments), renamed_note)
        except Exception as exc:
            # Any failure, a bug's too: its text can quote a key, so every one goes through error_text's masking.
            return with_renamed_note(await checks.failed(exc), renamed_note)
        output = tool_output(name, payload)
        page = None if output.text is None else mask_configured(output.text)
        try:
            text, page = await checks.after(render_masked(output.payload), page, str(output.payload.get("handle", "")))
        except Exception as exc:  # a hook's own failure too: a tool error, masked, never a transport one
            return with_renamed_note(failure_result(exc), renamed_note)
        content: list[ContentBlock] = [TextContent(text=text)]
        if page is not None:
            content.append(TextContent(text=page))
        if output.png is not None:
            content.append(ImageContent(data=base64.b64encode(output.png).decode("ascii"), mime_type=MCP_MIME_PNG))
    # The same object as the first text block, for a client reading structured results: what the model read.
    return CallToolResult(content=content, structured_content=json.loads(text))


def build_server(tools: WebRouterTools, *, remote: bool = False, tools_for: ToolsFor | None = None) -> Server[object]:
    """Wire the handlers onto a low-level server; ``remote`` when served over HTTP, ``tools_for`` to pick each
    request's tools and caller. The instructions are ``tools``': the SDK sends one set, before any caller is known."""
    require_local_stdio(tools.browser_profiles, remote)
    bound: ToolsFor = tools_for or (lambda context: (tools, LOCAL))

    async def on_list_tools(
        context: ServerRequestContext[object],
        params: PaginatedRequestParams | None,
    ) -> ListToolsResult:
        return list_tools(*bound(context))

    async def on_call_tool(
        context: ServerRequestContext[object],
        params: CallToolRequestParams,
    ) -> CallToolResult:
        served, principal = bound(context)
        result = await call_tool(served, params.name, params.arguments or {}, principal)
        if served.tools_changed():
            await context.session.send_tool_list_changed()
        return result

    async def on_list_resources(
        context: ServerRequestContext[object],
        params: PaginatedRequestParams | None,
    ) -> ListResourcesResult:
        return list_resources()

    async def on_read_resource(
        context: ServerRequestContext[object],
        params: ReadResourceRequestParams,
    ) -> ReadResourceResult:
        served, principal = bound(context)
        with serving(principal):
            return read_resource(served, params.uri)

    return Server(
        MCP_SERVER_NAME,
        version=__version__,
        instructions=instructions(tools, remote=remote),
        on_list_tools=on_list_tools,
        on_call_tool=on_call_tool,
        on_list_resources=on_list_resources,
        on_list_resource_templates=lambda context, params: list_resource_templates(),
        on_read_resource=on_read_resource,
    )


async def serve(
    tools: WebRouterTools | None = None,
    *,
    env: EnvSources | None = None,
    routing: McpRouting | None = None,
    browser_profiles: Mapping[str, str] | None = None,
) -> None:
    """Serve one stdio session, then release every browser session and close every provider it built.

    The protocol loop ends when the client closes stdin, and the release then
    runs shielded from any cancellation and bounded by
    :data:`~web_router.constants.MCP_BROWSER_SHUTDOWN_TIMEOUT`. A signal in
    :data:`~web_router.constants.MCP_SHUTDOWN_SIGNALS` runs the same release
    and then exits the process -- see :func:`exit_on_signal`.

    ``env`` is what the entry point's startup lookup found, and ``routing`` the router it read before that
    lookup, for the tools this builds when ``tools`` is not given.
    """
    tools = tools if tools is not None else WebRouterTools(env=env, routing=routing, browser_profiles=browser_profiles)
    try:
        async with anyio.create_task_group() as group:
            group.start_soon(tools.browsers.run_reaper)
            group.start_soon(exit_on_signal, tools)
            async with stdio_server() as (read_stream, write_stream):
                server = build_server(tools)
                # `load_env` changes what the schemas offer, so the client is told to list them again.
                options = server.create_initialization_options(NotificationOptions(tools_changed=True))
                await server.run(read_stream, write_stream, options)
            group.cancel_scope.cancel()
    finally:
        await shutdown(tools)


def main() -> None:
    """Load this machine's provider credentials, then run the stdio server until the client closes the pipe.

    With the ``load_env`` tool, the one place outside the tests and the
    benchmark scripts that reads a dotfile -- see :mod:`web_router.mcp.env`
    for where it looks and what it takes. A variable already exported wins,
    and finding no file is a no-op, so a server with no key anywhere starts on
    the keyless tier.
    """
    anyio.run(
        partial(
            serve,
            browser_profiles=configured_profiles(),
            routing=McpRouting.from_environ(),
            env=EnvSources.at_startup(),
        )
    )
