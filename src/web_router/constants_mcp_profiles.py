"""Operator-controlled aliases for saved local browser profiles."""

ENV_MCP_BROWSER_PROFILE_ALIASES = "WEB_ROUTER_MCP_BROWSER_PROFILE_ALIASES"
PROFILE_ALIAS = "profile_alias"
MSG_PROFILE_ALIAS_CONFIG = (
    f"{ENV_MCP_BROWSER_PROFILE_ALIASES} must be a JSON object mapping unique aliases to local profile names."
)
MSG_PROFILE_ALIAS_UNKNOWN = "Choose a configured browser profile alias from browser_open's tool schema."
MSG_PROFILE_ALIAS_PROVIDER = "A saved browser profile alias requires provider='local' or an omitted provider."

MSG_PROFILE_ALIAS_REMOTE = "Saved browser profile aliases are only available over local stdio."

MSG_PROFILE_ALIAS_DESCRIPTION = "A server-approved saved local Chromium profile. Omit provider or use local."
