"""The policy hooks the MCP server's environment turns on: Bay, when ``BAY_URL`` or ``BAY_API_KEY`` is set.

``WEB_ROUTER_MCP_HOOK_URL`` turns on :class:`~web_router.hooks_http.HttpHook`, asked after any other.
"""

from __future__ import annotations

import functools

from web_router._environment import env_value, environment
from web_router.constants_bay import BAY_CALLER_MCP, ENV_BAY_API_KEY, ENV_BAY_URL
from web_router.constants_http_hook import ENV_MCP_HOOK_TOKEN, ENV_MCP_HOOK_URL, MSG_HOOK_TOKEN_ALONE
from web_router.constants_mcp_env import ENV_MCP_POLICY_FAIL_OPEN, MCP_POLICY_FAIL_OPEN_ON
from web_router.exceptions import ConfigurationError
from web_router.hooks import PolicyHook
from web_router.hooks_bay import BayHook
from web_router.hooks_http import HttpHook
from web_router.mcp.env_policy import switch

HOOK_SECRETS = (ENV_BAY_API_KEY, ENV_MCP_HOOK_TOKEN)
"""The variables holding a hook's key: masked in everything the model reads, like a backend's."""


@functools.cache
def configured_hooks() -> tuple[PolicyHook, ...]:
    """The hooks every served tool call runs through; none when no hook is configured.

    Raises:
        ConfigurationError: for a hook configured wrongly, such as a service's key without its URL, or a
            ``WEB_ROUTER_MCP_POLICY_FAIL_OPEN`` other than ``on`` or ``off``.
    """
    with environment(True):  # the server's own settings, whichever router the call runs on
        bay = env_value(ENV_BAY_URL) or env_value(ENV_BAY_API_KEY)
        url, token = env_value(ENV_MCP_HOOK_URL), env_value(ENV_MCP_HOOK_TOKEN)
        if token and not url:
            raise ConfigurationError(MSG_HOOK_TOKEN_ALONE)
        if not bay and not url:
            return ()
        fail_open = switch(ENV_MCP_POLICY_FAIL_OPEN) == MCP_POLICY_FAIL_OPEN_ON
        hooks: list[PolicyHook] = [BayHook.from_env(dict(BAY_CALLER_MCP), fail_open=fail_open)] if bay else []
        if url:
            hooks.append(HttpHook(url, token=token, fail_open=fail_open))
        return tuple(hooks)
