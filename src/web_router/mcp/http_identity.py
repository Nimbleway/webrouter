"""One stateless HTTP app serving many callers, each with tools, handles and browsers of their own.

:mod:`web_router.mcp.http_transport` serves one team behind one token, every client sharing one
:class:`~web_router.mcp.tools.WebRouterTools`. This serves callers who must not share: a proxy in front of
several replicas, say, where each caller holds their own keys and their own allowed tools.

- The caller is resolved from every HTTP request by a :data:`~web_router.mcp.identity.PrincipalResolver`;
  a request it names no caller for is answered 401 before the SDK sees it.
- The app is the SDK's stateless one: no session id, no ``initialize`` needed, so any replica built with the
  same resolver and factory answers any request -- listing the tools and every call that needs no handle.
- Each caller gets their own tools from the factory, built on their first request to a replica: their own
  router (so their own keys), budget, handle store and browser sessions. One caller's handle is unknown to
  another, and the tools they may not use are neither listed nor run.

SDK and design limits, by choice of a stateless app:

- Handles, research and browse jobs and browser sessions live in the replica that issued them. A follow-up
  that names one -- ``fetch_raw``, ``research_status``, ``browse_status``, every ``browser_*`` action -- must
  reach that replica: route a caller's requests to one replica (affinity) for those, or the handle is unknown.
- A stateless request has no channel back to the client, so the server cannot ask it anything; notifications
  ride the request's own response. The instructions are the ``template``'s, one set for every caller.
- ``load_env`` changes the whole process's keys, so the app refuses to start with it on.
- A caller's tools are kept until shutdown; a deployment with very many callers bounds them in its factory.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any

import anyio
from anyio.abc import TaskGroup
from mcp.server import ServerRequestContext
from mcp.server.transport_security import TransportSecuritySettings
from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Lifespan, Receive, Scope, Send

from web_router.constants import MCP_TOOL_LOAD_ENV
from web_router.constants_mcp_env import ENV_MCP_LOAD_ENV, MCP_LOAD_ENV_OFF
from web_router.constants_mcp_http import MCP_HTTP_CHALLENGE, MCP_HTTP_DEFAULT_HOST, MCP_HTTP_PATH
from web_router.constants_mcp_identity import (
    MCP_MSG_HTTP_NO_PRINCIPAL,
    MCP_MSG_PRINCIPAL_CLOSED,
    MCP_MSG_PRINCIPAL_LOAD_ENV,
    MCP_MSG_PRINCIPAL_MISSING,
    MCP_PRINCIPAL_SCOPE_KEY,
)
from web_router.exceptions import ConfigurationError
from web_router.mcp.browser_profiles import require_local_stdio
from web_router.mcp.identity import Principal, PrincipalResolver
from web_router.mcp.key_text import load_env_served
from web_router.mcp.server import build_server
from web_router.mcp.shutdown import shutdown
from web_router.mcp.tools import WebRouterTools


class PrincipalAuth:
    """ASGI middleware that resolves the caller of every HTTP request, answering 401 when it names none."""

    def __init__(self, app: ASGIApp, resolve: PrincipalResolver) -> None:
        self.app = app
        self._resolve = resolve

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        principal = self._resolve(Headers(scope=scope))
        if principal is None:
            response = JSONResponse({"error": MCP_MSG_HTTP_NO_PRINCIPAL}, status_code=401, headers=MCP_HTTP_CHALLENGE)
            await response(scope, receive, send)
            return
        # A copy, so a caller resolved for this request never lingers on a scope another request reuses.
        await self.app({**scope, MCP_PRINCIPAL_SCOPE_KEY: principal}, receive, send)


def principal_of(context: ServerRequestContext[object]) -> Principal:
    """The caller :class:`PrincipalAuth` resolved for the HTTP request ``context`` answers.

    Raises:
        ConfigurationError: when none was, so an app missing the middleware fails closed, never as a default caller.
    """
    request = context.request
    principal = getattr(request, "scope", {}).get(MCP_PRINCIPAL_SCOPE_KEY)
    if not isinstance(principal, Principal):
        raise ConfigurationError(MCP_MSG_PRINCIPAL_MISSING)
    return principal


def refuse_load_env(served: bool) -> None:
    """Refuse ``load_env``, which changes the keys of the whole process, not one caller's.

    Raises:
        ConfigurationError: when ``served``.
    """
    if served:
        raise ConfigurationError(MCP_MSG_PRINCIPAL_LOAD_ENV.format(env=ENV_MCP_LOAD_ENV, off=MCP_LOAD_ENV_OFF))


def refuse_shared_process_tools(tools: WebRouterTools) -> None:
    """Refuse tools that would act on the whole process for one caller: ``load_env``, or a local browser window.

    Raises:
        ConfigurationError: for ``load_env`` served, or a browser profile configured.
    """
    refuse_load_env(MCP_TOOL_LOAD_ENV in tools.served)
    require_local_stdio(tools.browser_profiles, True)


class PrincipalTools:
    """One :class:`WebRouterTools` per caller id, built by ``factory`` on that caller's first request."""

    def __init__(self, factory: Callable[[Principal], WebRouterTools]) -> None:
        self._factory = factory
        self._tools: dict[str, WebRouterTools] = {}
        self._refused: list[WebRouterTools] = []
        self._group: TaskGroup | None = None
        self._closed = False

    def tools_for(self, principal: Principal) -> WebRouterTools:
        """``principal``'s tools, built once; their idle-browser reaper runs while the app's lifespan does.

        Raises:
            ConfigurationError: once the pool is closed, or for tools :func:`refuse_shared_process_tools` refuses.
        """
        tools = self._tools.get(principal.id)
        if tools is None:
            if self._closed:
                raise ConfigurationError(MCP_MSG_PRINCIPAL_CLOSED)
            refuse_load_env(load_env_served())  # before the factory builds anything to release
            tools = self._factory(principal)
            try:
                refuse_shared_process_tools(tools)
            except ConfigurationError:
                self._refused.append(tools)  # released at shutdown with the rest
                raise
            self._tools[principal.id] = tools
            if self._group is not None:
                self._group.start_soon(tools.browsers.run_reaper)
        return tools

    def bound(self, context: ServerRequestContext[object]) -> tuple[WebRouterTools, Principal]:
        """The tools and caller one request is served with: :func:`~web_router.mcp.server.build_server`'s resolver."""
        principal = principal_of(context)
        return self.tools_for(principal), principal

    def releasing(self, lifespan: Lifespan[Any]) -> Lifespan[Any]:
        """``lifespan``, with every caller's reaper running inside it, then every caller's tools released."""

        @asynccontextmanager
        async def run(app: Any) -> AsyncIterator[None]:
            try:
                async with lifespan(app), anyio.create_task_group() as group:
                    self._group = group
                    for tools in self._tools.values():
                        group.start_soon(tools.browsers.run_reaper)
                    yield
                    group.cancel_scope.cancel()
            finally:
                self._group = None
                await self.aclose()

        return run

    async def aclose(self) -> None:
        """Release every caller's browser sessions and close every provider their routers built."""
        self._closed = True
        tools, self._tools, self._refused = [*self._tools.values(), *self._refused], {}, []
        async with anyio.create_task_group() as group:  # side by side, so one slow caller holds up no other
            for each in tools:
                group.start_soon(shutdown, each)


def build_stateless_app(
    pool: PrincipalTools,
    resolve: PrincipalResolver,
    *,
    template: WebRouterTools,
    host: str = MCP_HTTP_DEFAULT_HOST,
) -> ASGIApp:
    """The stateless streamable HTTP app at :data:`MCP_HTTP_PATH`, every request served for the caller it names.

    ``template`` supplies the instructions every caller reads; no call is served with it. The SDK's
    Host/Origin check is off: ``resolve`` is the guard, as the bearer token is for the shared server.

    Raises:
        ConfigurationError: for ``load_env`` served, or a local browser profile configured.
    """
    refuse_shared_process_tools(template)
    server = build_server(template, remote=True, tools_for=pool.bound)
    app = server.streamable_http_app(
        streamable_http_path=MCP_HTTP_PATH,
        stateless_http=True,
        host=host,
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )
    app.router.lifespan_context = pool.releasing(app.router.lifespan_context)
    return PrincipalAuth(app, resolve)
