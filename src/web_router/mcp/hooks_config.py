"""The policy hooks the MCP server's environment turns on: Bay, when ``BAY_URL`` or ``BAY_API_KEY`` is set."""

from __future__ import annotations

import functools

from web_router._environment import env_value, environment
from web_router.constants_bay import BAY_CALLER_MCP, ENV_BAY_API_KEY, ENV_BAY_URL
from web_router.constants_mcp_env import ENV_MCP_POLICY_FAIL_OPEN, MCP_POLICY_FAIL_OPEN_ON
from web_router.hooks import PolicyHook
from web_router.hooks_bay import BayHook
from web_router.mcp.env_policy import switch

HOOK_SECRETS = (ENV_BAY_API_KEY,)
"""The variables holding a hook's key: masked in everything the model reads, like a backend's."""


@functools.cache
def configured_hooks() -> tuple[PolicyHook, ...]:
    """The hooks every served tool call runs through; none when no hook is configured.

    Raises:
        ConfigurationError: for a hook configured wrongly, such as only one of its two variables set, or a
            ``WEB_ROUTER_MCP_POLICY_FAIL_OPEN`` other than ``on`` or ``off``.
    """
    with environment(True):  # the server's own settings, whichever router the call runs on
        if not env_value(ENV_BAY_URL) and not env_value(ENV_BAY_API_KEY):
            return ()
        fail_open = switch(ENV_MCP_POLICY_FAIL_OPEN) == MCP_POLICY_FAIL_OPEN_ON
        return (BayHook.from_env(dict(BAY_CALLER_MCP), fail_open=fail_open),)
