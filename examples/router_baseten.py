"""A Base Labs decision model on Baseten as a router: the built-in ``router="systemone"`` on its ``baseten`` preset.

The router posts the prompt to Baseten's System One API with one ``choice``
question whose criteria are the candidates, each ``tool:provider`` described
by its method, estimated cost and p90 latency. The model answers with a
probability for every candidate; the router ranks them by it, and the ranking
becomes the decision's ``tools`` and ``providers``. It waits 1 s unless
``timeout_s`` says otherwise, and orders every tool but search unless
``route_tools`` says otherwise; ``plan()`` always asks it.

**This router sends each prompt to Baseten.**

The key is ``BASETEN_API_KEY``, your own; with none set this prints what to
set and exits. ``BASETEN_ROUTER_MODEL`` names another Base Labs model, as
Baseten spells it, such as ``decision-models/baseten-bison-latest``; unset,
the preset's model is used. Each plan bills one model call on Baseten.

Run it with::

    make setup   # in your webrouter clone: every extra
    uv run --env-file .env python examples/router_baseten.py
"""

from __future__ import annotations

import os

from web_router import WebRouter
from web_router.exceptions import ConfigurationError

MODEL_ENV = "BASETEN_ROUTER_MODEL"

PROMPTS = ("who won the 2022 world cup final", "compare the EU and US rules on AI training data")


def printable(text: str | None) -> str:
    """A server's words with control characters taken out, safe to print to a terminal."""
    return "".join(ch for ch in text or "" if ch.isprintable())


def main() -> None:
    config = {"preset": "baseten"}
    if model := os.environ.get(MODEL_ENV):
        config["model"] = model
    try:
        client = WebRouter(router="systemone", router_config=config)
    except ConfigurationError as exc:  # names the variable to set, never its value
        print(exc)
        return
    with client:
        for prompt in PROMPTS:
            plan = client.plan(prompt)
            backends = printable(", ".join(plan.providers.get(plan.tool, ()))) or "none"
            print(f"{prompt!r}\n  -> {printable(plan.tool)} on {backends}\n  ({printable(plan.decision.reason)})")


if __name__ == "__main__":
    main()
