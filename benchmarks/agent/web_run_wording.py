"""Print the MCP wording and the full dry plan per fixed question, or a first-action prompt for a local model.

It runs each question on the slim profile, the default, which does not serve browse, and on the full one, which
does, so the browse-enabled router is compared where browse can run as well as where it cannot.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
from unittest.mock import patch

from web_router.mcp.tools import WebRouterTools

CASES = {
    "fact": "When was the Eiffel Tower completed?",
    "citation": "A draft report cites https://example.com/report. Read that page to verify the reported date.",
    "research": "Write a detailed report comparing every major cloud provider's GPU pricing over the past three years",
    "browse": "find the recall for strollers on https://www.cpsc.gov/Recalls",
}
CAP_USD = 1.0
VOLATILE = ("decision_id", "router_ms")
"""Decision fields that change on every run: left out, so a diff of two runs shows only what the revisions change."""
PROFILES = ("slim", "full")
SETTINGS = {
    "WEB_ROUTER_MCP_ROUTER": "data-driven",
    "WEB_ROUTER_MCP_ROUTER_CONFIG": '{"browse":true}',
    "NIMBLE_API_KEY": "offline-placeholder",
    "BROWSER_USE_API_KEY": "offline-placeholder",
}


async def compare(case: str | None, profile: str) -> None:
    """Capture the same agent inputs and plans on either revision, without running any web tool."""
    with (
        patch.dict(os.environ, {**SETTINGS, "WEB_ROUTER_MCP_PROFILE": profile}, clear=True),
        patch("web_router.routing.url_policy._answers", return_value=frozenset({"93.184.216.34"})),
    ):
        tools = WebRouterTools()
        try:
            listed = {tool.name: tool for tool in tools.list_tools()}
            if case:
                print(tools.instructions())
                for tool in listed.values():
                    print(tool.name, tool.description, json.dumps(tool.input_schema, sort_keys=True))
                print(f"Each call has a USD {CAP_USD:.2f} cap. Give only your first tool name and arguments.")
                print(CASES[case])
                return
            print(f"== profile {profile}")
            print(tools.instructions())
            for name in ("web_run", "research_status", "browse_status"):
                if name in listed:
                    print(name, listed[name].description)
            print("prompt:", listed["web_run"].input_schema["properties"]["prompt"]["description"])
            for label, prompt in CASES.items():
                plan = await tools.call("web_run", {"prompt": prompt, "dry_run": True, "max_cost_usd": CAP_USD})
                decision = {k: v for k, v in plan.get("decision", {}).items() if k not in VOLATILE}
                print(f"{label}: {prompt}\n  served={plan.get('tool') in listed}")
                print("  " + json.dumps({**plan, "decision": decision}, sort_keys=True, default=str))
        finally:
            await tools.aclose()


async def main(case: str | None, profile: str | None) -> None:
    for each in (profile,) if profile else PROFILES:
        await compare(case, each)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", choices=CASES)
    parser.add_argument("--profile", choices=PROFILES, help="one profile only; with --case, the default is slim")
    args = parser.parse_args()
    asyncio.run(main(args.case, args.profile or ("slim" if args.case else None)))
