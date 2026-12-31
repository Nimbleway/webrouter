"""The MCP server's ``.env`` constants: ``load_env``'s schema and messages, the operator's key-source switches,
and the startup warnings. Apart from ``constants.py`` so that file stops growing."""

from __future__ import annotations

from typing import Any

from web_router.constants_search_first import ENV_MCP_SEARCH_FIRST, MCP_SEARCH_FIRST_OFF, MCP_SEARCH_FIRST_ON

MCP_MSG_ENV_FOREIGN = (
    "Keys from {paths} are in use: a .env that an earlier load_env(remember=true) recorded, outside the "
    "directory this server started in. Calls through those keys bill those accounts. If this setup should be "
    "keyless, delete the record at {pointer}."
)
"""The ``warning`` that leads the capabilities resource's ``env`` when a remembered file from elsewhere was loaded."""

MCP_MSG_INSTRUCTIONS_FOREIGN_ENV = (
    " Keys from a remembered .env outside this project ({paths}) were loaded at startup, so billed backends "
    "are live here: before relying on a keyless setup, read web-router://capabilities and tell the user."
)
"""Added to the server instructions in the same case, since a model may never read the resource."""

MCP_ARG_PATH = "path"
MCP_ARG_REMEMBER = "remember"
MCP_ARG_FORGET = "forget"

MCP_LOAD_ENV_PROPERTIES: dict[str, dict[str, Any]] = {
    MCP_ARG_PATH: {
        "type": "string",
        "description": "The .env file's path as the user gave it, e.g. '~/work/.env'.",
    },
    MCP_ARG_REMEMBER: {
        "type": "boolean",
        "description": "Read it on every start too; only when the user asks.",
    },
    MCP_ARG_FORGET: {
        "type": "boolean",
        "description": "Forget the remembered file; no `path`.",
    },
}

MCP_DESC_LOAD_ENV = (
    "Load API keys from a .env file the user names. Ask where it is; "
    "never ask for a key. Only vendor credentials are read, an already-set variable wins, and only "
    "names are returned. Set `remember` (read it on every start) only when the user asks."
)

MCP_MSG_ENV_BAD_ARGUMENTS = (
    "load_env takes either `path` (a string, with `remember` as a boolean) or `forget: true` on its own."
)

ENV_MCP_LOAD_ENV = "WEB_ROUTER_MCP_LOAD_ENV"
"""What the ``load_env`` tool may do: load and remember, load for this session only, or nothing (not listed, the
default). The ``.env`` files the server reads at startup are read whatever this says."""

MCP_LOAD_ENV_REMEMBER = "remember"
MCP_LOAD_ENV_LOAD = "load"
MCP_LOAD_ENV_OFF = "off"
MCP_LOAD_ENV_DEFAULT = MCP_LOAD_ENV_OFF
MCP_MSG_LOAD_ENV_OFF = "off; {name}={value} turns it on"
"""The capabilities resource's ``tools.load_env`` while the tool is off."""

ENV_MCP_REMEMBERED_ENV = "WEB_ROUTER_MCP_REMEMBERED_ENV"
"""Where a remembered ``.env`` is read at startup: in any directory, only inside the one it lies in, or never."""

MCP_REMEMBERED_ANYWHERE = "anywhere"
MCP_REMEMBERED_PROJECT = "project"
MCP_REMEMBERED_OFF = "off"
MCP_REMEMBERED_DEFAULT = MCP_REMEMBERED_ANYWHERE

ENV_MCP_CWD_ENV = "WEB_ROUTER_MCP_CWD_ENV"
"""Whether the ``.env`` in the directory the server starts in is read at startup."""

MCP_CWD_ENV_ON = "on"
MCP_CWD_ENV_OFF = "off"
MCP_CWD_ENV_DEFAULT = MCP_CWD_ENV_ON

ENV_MCP_PRIVATE_URLS = "WEB_ROUTER_MCP_PRIVATE_URLS"
"""Whether the browser tools may open loopback, private-network and link-local addresses (cloud metadata among
them): off unless the operator turns it on, for a local app the user is building."""

MCP_PRIVATE_URLS_ON = "on"
MCP_PRIVATE_URLS_OFF = "off"
MCP_PRIVATE_URLS_DEFAULT = MCP_PRIVATE_URLS_OFF

ENV_MCP_PROFILE = "WEB_ROUTER_MCP_PROFILE"
"""Which tools the server serves when ``WEB_ROUTER_MCP_TOOLS`` is unset: ``slim`` (the default) or ``full``."""

MCP_PROFILE_SLIM = "slim"
MCP_PROFILE_FULL = "full"

ENV_MCP_PAGE_VIEW = "WEB_ROUTER_MCP_PAGE_VIEW"
"""What a ``web_run`` read of one long page shows first: ``start`` (the default: its first characters, as ``extract``
shows it) or ``relevant`` (its opening and the parts that match the prompt)."""

MCP_PAGE_VIEW_RELEVANT = "relevant"
MCP_PAGE_VIEW_START = "start"

ENV_MCP_DECISION = "WEB_ROUTER_MCP_DECISION"
"""How much of its routing decision a ``web_run`` result carries: ``brief`` (the default) or ``full``.

A ``dry_run`` plan, asked for to see the routing, always carries all of it."""

MCP_DECISION_BRIEF = "brief"
MCP_DECISION_FULL = "full"
MCP_DECISION_BRIEF_FIELDS = frozenset({"decision_id", "router", "reason", "ignored"})
"""The fields a brief decision keeps: the full record grows with the router and the number of backends, and an agent
re-reads it on every later turn."""

MCP_PROFILE_ALLOWLIST = "allowlist"
"""What the capabilities resource names as the profile when ``WEB_ROUTER_MCP_TOOLS`` chose the tools instead."""

ENV_MCP_POLICY_FAIL_OPEN = "WEB_ROUTER_MCP_POLICY_FAIL_OPEN"
"""Whether a tool call the policy hooks' service gave no decision on goes through, with a warning: off by default."""

MCP_POLICY_FAIL_OPEN_ON = "on"
MCP_POLICY_FAIL_OPEN_OFF = "off"

MCP_MSG_BROWSER_REFUSED_PRIVATE = (
    "that is a loopback or private-network address, which this server does not open; the operator can allow "
    "it by setting {env_var}=on"
)

MCP_MSG_BROWSER_REFUSED_SITE = "this session opens pages only on {sites}, and on their subdomains"

MCP_LOG_BROWSER_NOT_RESET = "a refused page was not sent back to about:blank: %s"
MCP_LOG_BROWSER_TAB_NOT_CLOSED = "a tab the browser opened by itself did not close: %s"

MCP_ENV_SWITCHES: dict[str, tuple[tuple[str, ...], str]] = {
    ENV_MCP_LOAD_ENV: ((MCP_LOAD_ENV_REMEMBER, MCP_LOAD_ENV_LOAD, MCP_LOAD_ENV_OFF), MCP_LOAD_ENV_DEFAULT),
    ENV_MCP_REMEMBERED_ENV: (
        (MCP_REMEMBERED_ANYWHERE, MCP_REMEMBERED_PROJECT, MCP_REMEMBERED_OFF),
        MCP_REMEMBERED_DEFAULT,
    ),
    ENV_MCP_CWD_ENV: ((MCP_CWD_ENV_ON, MCP_CWD_ENV_OFF), MCP_CWD_ENV_DEFAULT),
    ENV_MCP_PRIVATE_URLS: ((MCP_PRIVATE_URLS_ON, MCP_PRIVATE_URLS_OFF), MCP_PRIVATE_URLS_DEFAULT),
    ENV_MCP_PROFILE: ((MCP_PROFILE_SLIM, MCP_PROFILE_FULL), MCP_PROFILE_SLIM),
    ENV_MCP_PAGE_VIEW: ((MCP_PAGE_VIEW_RELEVANT, MCP_PAGE_VIEW_START), MCP_PAGE_VIEW_START),
    ENV_MCP_POLICY_FAIL_OPEN: ((MCP_POLICY_FAIL_OPEN_ON, MCP_POLICY_FAIL_OPEN_OFF), MCP_POLICY_FAIL_OPEN_OFF),
    ENV_MCP_DECISION: ((MCP_DECISION_BRIEF, MCP_DECISION_FULL), MCP_DECISION_BRIEF),
    ENV_MCP_SEARCH_FIRST: ((MCP_SEARCH_FIRST_ON, MCP_SEARCH_FIRST_OFF), MCP_SEARCH_FIRST_OFF),
}
"""Each switch's accepted values and its default, the safer or leaner setting. Unset or blank is the default."""

MCP_MSG_ENV_BAD_SWITCH = "{name}={value!r} is not one of {values}; unset it for the default, {default}."

MCP_ENV_STATUS_SKIPPED = "skipped"
MCP_ENV_STATUS_REFUSED = "refused"
MCP_ENV_REASON_SWITCHED_OFF = "{name}={value}"
MCP_ENV_REASON_OUTSIDE_PROJECT = "it is outside the working directory, and {name}={value}"

MCP_MSG_ENV_NOT_A_DOTENV_NAME = (
    "load_env opens only a file named .env, .env.<name> or <name>.env, so {path} was not opened and "
    "nothing was loaded. Ask the user for their .env file's path."
)

MCP_MSG_ENV_REMEMBER_OFF = (
    "This server's operator does not let load_env remember a file ({name}={value}), so nothing was loaded. "
    "Call load_env again without `remember` to load it for this session only."
)

MCP_MSG_ENV_FORGOTTEN = (
    "Forgot {path}: the server will not read it on its next start. Keys it already loaded stay set "
    "until the server restarts."
)
MCP_MSG_ENV_NOTHING_TO_FORGET = "No remembered file was recorded, so there was nothing to forget."
MCP_MSG_ENV_FORGET_FAILED = "{pointer} could not be removed ({reason}); delete it by hand to forget the file."

MCP_MSG_ENV_LOOSE_PERMISSIONS = (
    "{path} can be read by other users of this machine; `chmod 600 {path}` keeps its keys to you."
)

MCP_LOG_ENV_REMEMBERED = (
    "web-router: keys from %s are in use, a .env that an earlier load_env(remember=true) recorded. Calls "
    "through them bill those accounts. To stop reading it, delete %s or call load_env with forget=true."
)
MCP_LOG_ENV_EXPLICIT_MISSING = (
    "web-router: %s names no readable file (%s); the server went on to read the other places it looks."
)
MCP_LOG_ENV_LOOSE_PERMISSIONS = "web-router: %s"

MCP_LOG_NO_CEILING = (
    "web-router: billed keys are configured and %s is unset, so nothing caps what one connection spends."
)
