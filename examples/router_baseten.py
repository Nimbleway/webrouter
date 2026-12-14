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

To score a model offline against the static order, route-eval replays :func:`route`
over the committed benchmark results, one model call per question::

    uv run --all-extras python benchmarks/providers/frozen.py join
    uv run --all-extras --env-file .env python benchmarks/providers/route_eval.py \
        --set tools-effort-60 --router examples/router_baseten.py:route \
        --joined benchmarks/providers/results/frozen-joined

The report's cost columns count the backends only: what Baseten bills for each
model call is not in them, so add it when you compare against the static order.
"""

from __future__ import annotations

import asyncio
import os
from dataclasses import replace

from web_router import RouteDecision, RouteRequest, WebRouter
from web_router.exceptions import ConfigurationError
from web_router.routing.decider_systemone import systemone_router

MODEL_ENV = "BASETEN_ROUTER_MODEL"

PROMPTS = ("who won the 2022 world cup final", "compare the EU and US rules on AI training data")


def printable(text: str | None) -> str:
    """A server's words with control characters taken out, safe to print to a terminal."""
    return "".join(ch for ch in text or "" if ch.isprintable())


def config() -> dict[str, str]:
    """The preset, and the model ``BASETEN_ROUTER_MODEL`` names, if any."""
    model = os.environ.get(MODEL_ENV)
    return {"preset": "baseten", **({"model": model} if model else {})}


def route(req: RouteRequest) -> RouteDecision:
    """The same router as a plain callable, which is what route-eval replays.

    route-eval asks with no deadline, so this keeps the router's own limit: a reply slower
    than ``plan()`` would wait for raises here, and scores as a router failure.
    """
    router = systemone_router(**config())
    return asyncio.run(router.aroute(replace(req, deadline_s=min(req.deadline_s, router.timeout_s))))


def main() -> None:
    try:
        client = WebRouter(router="systemone", router_config=config())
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
