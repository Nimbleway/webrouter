"""``web_run`` searching first: it runs a search where its router picks research, and researches when asked to by name.

Experimental and off by default. A research job takes a minute or more. After a search the agent has seen what is
missing, and can ask for the job itself.
"""

from __future__ import annotations

from typing import Final

ENV_MCP_SEARCH_FIRST: Final = "WEB_ROUTER_MCP_SEARCH_FIRST"
"""Whether ``web_run`` searches where its router picks research: ``on``, or ``off`` (the default)."""

MCP_SEARCH_FIRST_ON: Final = "on"
MCP_SEARCH_FIRST_OFF: Final = "off"

RESEARCH_PREFIX: Final = "Research:"
"""What a prompt starts with to be researched whatever the router would pick."""

MCP_MSG_SEARCHED_FIRST: Final = (
    f"This was a quick search. If it isn't enough, call `web_run` again and start the prompt with '{RESEARCH_PREFIX}'."
)
"""What the result says that came in place of a research job. Only there: the tool's description stays as it is."""

MCP_MSG_NO_RESEARCH: Final = "Not run as research: no research backend here can take this call within its limits."
"""What the result says when a prompt asked for research by name and no backend can run it."""
