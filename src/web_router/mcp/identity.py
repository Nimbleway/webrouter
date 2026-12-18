"""Who is calling the MCP server, and which of its tools that caller may see and run.

A server shared by many clients cannot tie who is calling to a session: a stateless deployment keeps none,
and one client's requests may reach any replica. So the caller, a :class:`Principal`, is resolved from each
request on its own, and every tool listing and call is cut to the tools that principal may use. stdio has
one caller, :data:`LOCAL`, allowed every tool the server serves.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass

from web_router.constants import MCP_MSG_UNKNOWN_TOOL
from web_router.constants_mcp_identity import MCP_PRINCIPAL_CONTEXT, MCP_PRINCIPAL_LOCAL


@dataclass(frozen=True)
class Principal:
    """One caller: an id that names what is theirs, and the tools they may use, or ``None`` for every one served.

    The id keys everything the server keeps for a caller between requests -- handles, browser sessions,
    budget -- so two callers never share one. ``tools`` narrows what the server serves; it never widens it.
    """

    id: str
    tools: frozenset[str] | None = None

    def allows(self, tool: str) -> bool:
        """Whether this caller may see and run ``tool``."""
        return self.tools is None or tool in self.tools

    def check(self, tool: str, served: Collection[str]) -> None:
        """Refuse ``tool`` unless this caller may use it and the server serves it, as a tool the server lacks.

        The same words either way, naming only the caller's own tools, so a caller cannot learn which tools others
        are given. A caller allowed every tool is left to the server's own refusal, unchanged.

        Raises:
            ValueError: for a tool this caller may not use.
        """
        if not self.allows(tool) or (self.tools is not None and tool not in served):
            visible = ", ".join(sorted(name for name in served if self.allows(name)))
            raise ValueError(MCP_MSG_UNKNOWN_TOOL.format(name=tool, tools=visible))


LOCAL = Principal(MCP_PRINCIPAL_LOCAL)
"""stdio's one caller, allowed every tool served."""

_SERVING: ContextVar[Principal] = ContextVar(MCP_PRINCIPAL_CONTEXT, default=LOCAL)


@contextmanager
def serving(principal: Principal) -> Iterator[None]:
    """Run the block for ``principal``: a tool that runs others, or reports what is served, reads it from here."""
    token = _SERVING.set(principal)
    try:
        yield
    finally:
        _SERVING.reset(token)


def usable(names: Iterable[str]) -> list[str]:
    """``names``, in their order, cut to the tools the caller being served may use; every one under stdio."""
    caller = _SERVING.get()
    return [name for name in names if caller.allows(name)]


PrincipalResolver = Callable[[Mapping[str, str]], "Principal | None"]
"""Resolves the caller from one HTTP request's headers, or ``None`` for a request that names no known caller.

Called on every request, never once per session, so the answer may change between two calls of one client --
a revoked key is refused on its next request -- and any replica given the same resolver gives the same answer.
Synchronous, as it runs before the request is read: a resolver that looks callers up remotely caches them.
"""
