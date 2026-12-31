"""How the Gateway routes a team's calls: paid decisions held on their own, before a decider is asked."""

from web_router_gateway.routing.priced import PRICED_ROUTER, Priced, deciding

__all__ = ["PRICED_ROUTER", "Priced", "deciding"]
